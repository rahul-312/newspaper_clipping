import threading
import time
from contextlib import asynccontextmanager
from datetime import date
from io import BytesIO
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.orm.exc import StaleDataError

import processing as jobs
from db import Base, Extraction, Region, Review, Session, Source, Story, engine, root


@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(engine)
    yield


app = FastAPI(lifespan=lifespan)
origins = ["http://localhost:3000", "http://127.0.0.1:3000"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def guard(request: Request, call_next):
    from fastapi.responses import Response

    if request.method != "GET" and request.headers.get("origin") not in [
        None,
        *origins,
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ]:
        return Response(status_code=403)
    return await call_next(request)


def session():
    with Session() as db:
        yield db


DB = Annotated[Session, Depends(session)]
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]
lock = threading.Lock()


class Item(BaseModel):
    publication: Title
    edition: Title
    issued: date
    filename: Title
    size: int = Field(gt=0, le=jobs.LIMIT)


class Box(BaseModel):
    source: str
    page: int = Field(ge=1)
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    w: float = Field(gt=0, le=1)
    h: float = Field(gt=0, le=1)


class Draft(BaseModel):
    headline: Title
    category: Title
    body: str = Field(default="", max_length=100000)
    regions: list[Box] = Field(min_length=1, max_length=100)


@app.get("/sources")
def catalog(db: DB):
    return db.query(Source).order_by(Source.expires.desc()).all()


@app.post("/sample")
def demo(db: DB, background: BackgroundTasks):
    background.add_task(jobs.schedule, "sample")
    with lock:
        if existing := db.get(Source, "sample"):
            return existing
        data = jobs.sample()
        row = Source(
            id="sample",
            publication="The Valley Post",
            edition="Local",
            issued="2026-12-31",
            expires=time.time(),
            checksum=jobs.digest(data),
        )
        db.add(row)
        db.flush()
        jobs.render(db, row, data)
        row.status = "ready"
        db.commit()
        return row


@app.post("/upload-batches")
def reserve(items: Annotated[list[Item], Field(min_length=1, max_length=20)], db: DB):
    if any(not item.filename.lower().endswith(".pdf") for item in items):
        raise HTTPException(415, "Select PDF files only")
    with lock:
        if engine.dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(17241)"))
        now = time.time()
        db.query(Source).filter(
            Source.status == "reserved", Source.expires <= now
        ).update({"status": "expired"})
        active = (
            db.query(Source)
            .filter(Source.status.in_(["reserved", "receiving", "queued", "scanning"]))
            .count()
        )
        if active + len(items) > 20:
            raise HTTPException(429, "At most 20 active uploads")
        rows = [
            Source(
                publication=i.publication,
                edition=i.edition,
                issued=str(i.issued),
                expires=now + 900,
            )
            for i in items
        ]
        db.add_all(rows)
        db.commit()
        return rows


def dispatch(db, row):
    row.status = "queued"
    row.error = None
    db.commit()
    try:
        if not jobs.broker:
            raise RuntimeError()
        jobs.process.apply_async(args=[row.id], retry=False)
    except Exception:
        row.status = "blocked"
        row.error = "Worker queue unavailable. Retry after starting RabbitMQ."
        db.commit()
    return row


@app.put("/uploads/{key}", status_code=202)
async def upload(key: str, request: Request, db: DB):
    if (
        not db.query(Source)
        .filter(
            Source.id == key, Source.status == "reserved", Source.expires > time.time()
        )
        .update({"status": "receiving"})
    ):
        raise HTTPException(409, "Invalid, expired or used slot")
    db.commit()
    row = db.get(Source, key)
    data = bytearray()
    try:
        async for chunk in request.stream():
            if len(data) + len(chunk) > jobs.LIMIT:
                raise HTTPException(413, "Maximum 10 MB per file")
            data.extend(chunk)
        if not data.startswith(b"%PDF-"):
            raise HTTPException(415, "Missing PDF signature")
        with (root / (row.id + ".bin")).open("xb") as f:
            f.write(data)
        row.checksum = jobs.digest(data)
    except BaseException:
        row.status = "rejected"
        db.commit()
        raise
    return dispatch(db, row)


@app.post("/sources/{key}/{action}")
def decide(key: str, action: str, db: DB):
    if action not in ("retry", "accept", "reject"):
        raise HTTPException(404)
    row = db.get(Source, key, with_for_update=True)
    if not row or row.status != ("blocked" if action == "retry" else "review"):
        raise HTTPException(409, "Invalid state")
    if action == "retry":
        return dispatch(db, row)
    row.status = "ready" if action == "accept" else "rejected"
    db.commit()
    return row


@app.get("/sources/{key}/pages/{page}")
def image(key: str, page: int, db: DB, thumb: bool = False):
    row = db.get(Source, key)
    if not row or row.status not in ("review", "ready") or not 1 <= page <= row.count:
        raise HTTPException(404)
    return FileResponse(root / row.id / f"{page}.{'webp' if thumb else 'png'}")


@app.post("/stories/{key}")
def save(key: str, draft: Draft, db: DB):
    story = create_story(key, draft, db)
    db.commit()
    return story


def validate_draft(key, draft, db):
    row = db.get(Source, key)
    if not row or row.status != "ready":
        raise HTTPException(409, "Confirm newspaper first")
    if any(
        r.source != key or r.page > row.count or r.x + r.w > 1 or r.y + r.h > 1
        for r in draft.regions
    ):
        raise HTTPException(422, "Invalid source, page or region")


def create_story(key, draft, db):
    validate_draft(key, draft, db)
    story = Story(source=key, headline=draft.headline, category=draft.category)
    db.add(story)
    db.flush()
    db.add_all(
        [
            Region(story=story.id, sequence=i, **box.model_dump())
            for i, box in enumerate(draft.regions)
        ]
    )
    db.add(Review(story=story.id, body=draft.body))
    return story


@app.get("/stories/{key}")
def drafts(key: str, db: DB):
    return stories(key, db, False)


@app.get("/approved/{key}")
def approved(key: str, db: DB):
    return stories(key, db, True)


def stories(key, db, published):
    source = db.get(Source, key)
    if not source or source.status != "ready":
        return []
    query = (
        db.query(Story, Review)
        .outerjoin(Review, Review.story == Story.id)
        .filter(Story.source == key)
    )
    if published:
        query = query.filter(Review.status == "approved")
    boxes = {}
    for region in db.query(Region).filter_by(source=key).order_by(Region.sequence):
        boxes.setdefault(region.story, []).append(region)
    rows = []
    for s, r in query:
        predicted = r.prediction if r else None
        rows.append(
            dict(
                id=s.id,
                headline=s.headline,
                category=s.category,
                regions=boxes[s.id],
                body=r.body if r else "",
                version=r.version if r else 0,
                status=r.status if r else "pending",
                confidence=predicted["confidence"] if predicted else None,
            )
        )
    return sorted(
        rows, key=lambda s: (s["regions"][0].page, s["regions"][0].y, s["regions"][0].x)
    )


@app.get("/extraction/{key}")
def progress(key: str, db: DB):
    row = db.get(Source, key)
    if not row or row.status not in ("review", "ready"):
        raise HTTPException(404)
    return {
        e.page: (
            "failed"
            if e.state in ("running", "queued") and e.updated < time.time() - 900
            else e.state
        )
        for e in db.query(Extraction).filter_by(source=key)
    }


@app.post("/extraction/{key}", status_code=202)
def resume(key: str, db: DB, background: BackgroundTasks):
    progress(key, db)
    background.add_task(jobs.schedule, key)
    return {"status": "scheduled"}


class Decision(Draft):
    version: int
    merge: list[str] = Field(default_factory=list, max_length=100)
    split: Draft | None = None


@app.post("/review/{key}/{story_id}/{action}")
def review(key: str, story_id: str, action: str, change: Decision, db: DB):
    if action not in ("approve", "reject", "save"):
        raise HTTPException(404)
    validate_draft(key, change, db)
    if action == "approve" and change.category in ("Uncategorized", "Advertisement"):
        raise HTTPException(422, "Choose a news category before approval")
    if action != "save" and (change.merge or change.split):
        raise HTTPException(422, "Save structural changes before approval")
    ids = {story_id, *change.merge}
    if len(ids) != 1 + len(change.merge):
        raise HTTPException(422, "Duplicate merge")
    records = {}
    for id in sorted(ids):
        s = db.get(Story, id, with_for_update=True)
        if not s or s.source != key:
            raise HTTPException(422, "Story belongs to another source")
        r = db.get(Review, id)
        if not r:
            r = Review(story=id, version=0, status="pending", body="", history=[])
            db.add(r)
        if r.status != "pending" or (id == story_id and r.version != change.version):
            raise HTTPException(409, "Story changed. Reload before reviewing.")
        records[id] = (s, r)
    story, r = records[story_id]
    before = [
        dict(page=b.page, x=b.x, y=b.y, w=b.w, h=b.h)
        for b in db.query(Region).filter_by(story=story_id).order_by(Region.sequence)
    ]
    event = dict(
        action=action,
        time=time.time(),
        headline=story.headline,
        category=story.category,
        body=r.body,
        regions=before,
        merged=change.merge,
    )
    if change.split:
        child = create_story(key, change.split, db)
        event["split"] = child.id
    for other in change.merge:
        related = records[other][1]
        related.status = "merged"
        related.history = [
            *related.history,
            dict(action="merged", into=story_id, time=time.time()),
        ]
    if action != "reject":
        story.headline, story.category, r.body = (
            change.headline,
            change.category,
            change.body,
        )
        db.query(Region).filter_by(story=story_id).delete()
        db.add_all(
            [
                Region(story=story_id, sequence=i, **box.model_dump())
                for i, box in enumerate(change.regions)
            ]
        )
    r.status = {"approve": "approved", "reject": "rejected", "save": "pending"}[action]
    r.history = [*r.history, event]
    try:
        db.commit()
    except StaleDataError:
        raise HTTPException(409, "Stale review")
    return {"status": r.status}


@app.get("/crop/{story_id}/{sequence}")
def crop(story_id: str, sequence: int, db: DB):
    region = db.get(Region, (story_id, sequence))
    if not region or db.get(Source, region.source).status != "ready":
        raise HTTPException(404)
    with Image.open(root / region.source / f"{region.page}.png") as img:
        x, y = int(region.x * img.width), int(region.y * img.height)
        right = max(x + 1, round((region.x + region.w) * img.width))
        bottom = max(y + 1, round((region.y + region.h) * img.height))
        out = BytesIO()
        piece = img.crop((x, y, right, bottom))
        piece.thumbnail((800, 900))
        piece.save(out, "PNG")
        return Response(
            out.getvalue(),
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )
