import hashlib
import logging
import os
import socket
import struct
import time
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import pikepdf
import pypdfium2 as pdfium
from celery import Celery
from PIL import Image, ImageDraw, ImageFont

from db import Extraction, Page, Region, Review, Session, Source, Story, root
from extract import detect

broker = os.getenv("CELERY_BROKER_URL")
app = Celery("press", broker=broker)
app.conf.update(
    task_default_queue="security.validate",
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={"confirm_publish": True},
)
LIMIT = 10_000_000


class Rejected(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def scan(data):
    with socket.create_connection(
        (os.getenv("CLAMD_HOST", "localhost"), 3310), timeout=30
    ) as sock:
        sock.sendall(b"zINSTREAM\0")
        for i in range(0, len(data), 65536):
            chunk = data[i : i + 65536]
            sock.sendall(struct.pack(">I", len(chunk)) + chunk)
        sock.sendall(bytes(4))
        reply = b""
        while len(reply) < 2048 and not reply.endswith(b"\0"):
            chunk = sock.recv(2048)
            if not chunk:
                break
            reply += chunk
        if b" FOUND" in reply:
            raise Rejected("Scanner blocked this document")
        if reply != b"stream: OK\0":
            raise OSError("Incomplete scan")


blocked = set(
    "/JS /JavaScript /Launch /OpenAction /AA /AcroForm /EmbeddedFiles /EmbeddedFile /RichMedia /XFA /EF /GoToR /SubmitForm".split()
)


def check(obj, depth=0):
    if depth > 48:
        raise Rejected("PDF structure too deep")
    if isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
        if blocked.intersection(obj.keys()) or str(obj.get("/S", "")) in blocked:
            raise Rejected("Unsupported active PDF content")
        children = [v for _, v in obj.items()]
    elif isinstance(obj, pikepdf.Array):
        children = obj
    else:
        return
    for child in children:
        if isinstance(child, pikepdf.Object) and not child.is_indirect:
            check(child, depth + 1)


def validate(data):
    if not data.startswith(b"%PDF-") or len(data) > LIMIT:
        raise Rejected("Invalid PDF")
    scan(data)
    try:
        with pikepdf.open(BytesIO(data), attempt_recovery=False) as pdf:
            if (
                pdf.is_encrypted
                or not 1 <= len(pdf.pages) <= 100
                or pdf.check_pdf_syntax()
            ):
                raise Rejected("Encrypted, damaged or unsupported page count")
            for obj in pdf.objects:
                check(obj)
    except pikepdf.PdfError as exc:
        raise Rejected("Cannot read PDF") from exc


def render(db, source, data):
    folder = root / source.id
    with TemporaryDirectory(dir=root) as temp:
        stage = Path(temp)
        (stage / "original.pdf").write_bytes(data)
        with pdfium.PdfDocument(data) as pdf:
            source.count = len(pdf)
            for i in range(len(pdf)):
                page = pdf[i]
                w, h = page.get_size()
                if not (1 <= w <= 5000 and 1 <= h <= 5000):
                    raise Rejected("Unsupported page dimensions")
                img = (
                    page.render(scale=min(2, 2600 / max(w, h))).to_pil().convert("RGB")
                )
                page.close()
                path = stage / f"{i + 1}.png"
                img.save(path)
                db.add(
                    Page(
                        source=source.id,
                        position=i + 1,
                        width=img.width,
                        height=img.height,
                        checksum=digest(path.read_bytes()),
                    )
                )
                img.thumbnail((240, 320))
                img.save(stage / f"{i + 1}.webp")
        stage.rename(folder)
    source.status = "review"
    db.commit()


@app.task(acks_late=True, soft_time_limit=240, time_limit=270)
def process(key):
    with Session() as db:
        if (
            not db.query(Source)
            .filter_by(id=key, status="queued")
            .update({"status": "scanning"})
        ):
            return
        db.commit()
        source = db.get(Source, key)
        path = root / (source.id + ".bin")
        try:
            data = path.read_bytes()
            if digest(data) != source.checksum:
                raise Rejected("Upload changed")
            validate(data)
            render(db, source, data)
        except Rejected as exc:
            db.rollback()
            source.status = "rejected"
            source.error = str(exc)
            db.commit()
        except Exception:
            db.rollback()
            source.status = "blocked"
            source.error = "Scan or processing unavailable"
            db.commit()
            raise
        if source.status in ("review", "rejected"):
            path.unlink(missing_ok=True)
        if source.status == "review":
            schedule(key)


def schedule(key):
    """Resume incomplete pages without touching completed reviews."""
    with Session() as db:
        row = db.get(Source, key, with_for_update=True)
        if not row or row.status not in ("ready", "review"):
            return
        for page in range(1, row.count + 1):
            job = db.get(Extraction, (key, page))
            if job and (
                job.state in ("done", "empty")
                or (job.state != "failed" and job.updated > time.time() - 900)
            ):
                continue
            if not job:
                job = Extraction(source=key, page=page)
                db.add(job)
            job.state = "queued"
            job.updated = time.time()
            db.commit()
            try:
                if broker:
                    extract_page.apply_async(
                        args=[key, page], queue="ocr.extract", retry=False
                    )
                else:
                    extract_page(key, page)
            except Exception:
                logging.exception("Could not schedule page %s", page)
                db.query(Extraction).filter_by(
                    source=key, page=page, state="queued"
                ).update({"state": "failed"})
                db.commit()


@app.task(acks_late=True, soft_time_limit=150, time_limit=180)
def extract_page(key, page):
    with Session() as db:
        claim = time.time()
        if (
            not db.query(Extraction)
            .filter_by(source=key, page=page, state="queued")
            .update({"state": "running", "updated": claim})
        ):
            return
        db.commit()
        try:
            source = db.get(Source, key)
            if source.status not in ("ready", "review"):
                return
            path = root / source.id / f"{page}.png"
            if digest(path.read_bytes()) != db.get(Page, (key, page)).checksum:
                raise ValueError("Page checksum mismatch")
            proposals = detect(path, source.publication)
            if (
                not db.query(Extraction)
                .filter_by(source=key, page=page, state="running", updated=claim)
                .update({"state": "done" if proposals else "empty"})
            ):
                return
            if db.get(Source, key, populate_existing=True).status not in (
                "ready",
                "review",
            ):
                return
            for proposal in proposals:
                story = Story(
                    source=key,
                    headline=proposal["headline"],
                    category=proposal["category"],
                )
                db.add(story)
                db.flush()
                db.add(
                    Region(
                        story=story.id,
                        source=key,
                        sequence=0,
                        page=page,
                        **{k: proposal[k] for k in ("x", "y", "w", "h")},
                    )
                )
                db.add(
                    Review(
                        story=story.id,
                        body=proposal["body"],
                        prediction={**proposal, "page": page},
                    )
                )
            db.commit()
        except Exception:
            db.rollback()
            db.query(Extraction).filter_by(source=key, page=page, updated=claim).update(
                {"state": "failed"}
            )
            db.commit()
            raise


def sample():
    pages = []
    for n, title in enumerate(
        ["Farmers bring new life to the river", "A new route through the valley"], 1
    ):
        image = Image.new("RGB", (1040, 1320), "#fffdf5")
        draw = ImageDraw.Draw(image)

        def label(x, y, string, size):
            draw.text(
                (x, y), string, font=ImageFont.load_default(size=size), fill="#202520"
            )

        label(40, 30, "The Valley Post", 82)
        label(810, 82, f"LOCAL  /  0{n}", 22)
        draw.line((40, 146, 1000, 146), "black", 5)
        label(40, 175, title, 54)
        draw.rectangle((40, 270, 1000, 685), "#bed7d0")
        draw.ellipse((710, 300, 850, 440), "#ffe4a4")
        for i, c in enumerate(["#759890", "#426960", "#234842"]):
            draw.polygon(
                [
                    (40, 425 + i * 85),
                    (285, 335 + 105 * i),
                    (640, 505 + 55 * i),
                    (1000, 365 + 94 * i),
                    (1000, 685),
                    (40, 685),
                ],
                c,
            )
        label(
            40,
            710,
            "FIELD NOTES    /    THE VALLEY POST                                     THURSDAY, 31 DECEMBER 2026",
            18,
        )
        import textwrap

        for col, (heading, story) in enumerate(
            [
                (
                    "The first rains",
                    "The first rains arrived early this year. Along the river, growers opened the channels that connect their fields. Water reached the far bank just before sunset. For three seasons the stream had run dry by noon. This week the children found small fish under the bridge.",
                ),
                (
                    "Along the bank",
                    "A group of neighbours met every Sunday to clear weeds and repair the stone walls. Their work began near the old mill and slowly moved upstream. By the end of June, the footpath beside the water was open again for the first time in years.",
                ),
                (
                    "Looking ahead",
                    "The next step is a walking route between the school and the village market. Residents have drawn a map and marked the places where new trees will shelter people from the heat. Work on the first section begins on Monday.",
                ),
            ]
        ):
            x = 40 + col * 326
            label(x, 780, heading, 32)
            for j, line in enumerate(textwrap.wrap(story, 26)):
                label(x, 850 + 28 * j, line, 21)
        pages.append(image)
    buf = BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:])
    return buf.getvalue()
