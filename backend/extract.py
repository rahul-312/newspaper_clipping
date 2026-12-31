"""Local raster OCR and deterministic article proposals. No network inference."""

import re
import threading
from dataclasses import dataclass
from functools import lru_cache
from statistics import mean, median

from PIL import Image

VERSION = "ppocr-v3/layout-1"
KEYWORDS = {
    "Accident": "accident crash injured killed collision mishap",
    "Agriculture": "farm farmers farmer crops harvest farming growers irrigation fields agriculture",
    "Crime": "arrest police crime theft murder",
    "Politics": "election minister government parliament voter",
    "Education": "school students college exam education",
    "Health": "hospital health vaccine patients doctors",
    "Environment": "climate river environment floods pollution rains",
    "Business": "shares company economy banking business",
    "Sports": "match cricket team sports football tournament",
    "Infrastructure": "bridge route road highway infrastructure metro mill",
    "Advertisement": "classified advertisement subscribe discount sale",
}


def classify(title, body):
    tokens = re.findall(r"[a-z]+", ((title + " ") * 4 + body).lower())
    scores = {k: sum(tokens.count(w) for w in v.split()) for k, v in KEYWORDS.items()}
    return max(scores, key=scores.get) if any(scores.values()) else "Uncategorized"


@dataclass
class Line:
    left: int
    top: int
    right: int
    bottom: int
    text: str
    score: float

    @property
    def height(self):
        return self.bottom - self.top


def layout(lines, width, height, publication, pictures=()):
    """Assign body lines to the nearest preceding headline within its column."""
    if not lines:
        return []
    unit = median(l.height for l in lines)
    compact = lambda t: re.sub(r"\W", "", t.lower())
    mast = [
        l
        for l in lines
        if l.top < height * 0.12 and compact(l.text) == compact(publication)
    ]
    cutoff = max((l.bottom for l in mast), default=0)
    lines = sorted((l for l in lines if l.top >= cutoff), key=lambda l: (l.top, l.left))
    if not lines:
        return []
    heads = [l for l in lines if l.height >= 1.23 * unit and len(l.text) >= 4]
    if not heads:
        heads = [lines[0]]
    groups = [[l] for l in heads]
    for line in lines:
        if line in heads:
            continue

        def distance(h):
            dx = max(h.left - line.right, line.left - h.right, 0)
            return line.top - h.top + dx * 6 + abs(line.left - h.left) * 0.5

        eligible = [
            i
            for i, h in enumerate(heads)
            if h.top <= line.top + unit * 0.3
            and line.right > h.left - unit
            and line.left < h.right + unit
        ]
        if eligible:
            groups[min(eligible, key=lambda i: distance(heads[i]))].append(line)
        elif len(line.text) > 8:
            groups.append([line])
    # Coalesce runs without a recognized heading.
    anchors = []
    for group in groups:
        h = group[0]
        if h not in heads:
            prev = next(
                (
                    g
                    for g in reversed(anchors)
                    if abs(g[-1].left - h.left) < unit * 2
                    and 0 < h.top - g[-1].top < unit * 3
                ),
                None,
            )
            if prev:
                prev.append(h)
                continue
        anchors.append(group)
    for picture in pictures:
        eligible = [
            g
            for g in anchors
            if g[0].bottom <= picture.top + unit
            and g[0].left < picture.right
            and g[0].right > picture.left
        ]
        if eligible:
            max(eligible, key=lambda g: g[0].top).append(picture)
    results = []
    for group in anchors:
        head = group[0]
        pad = max(2, round(unit * 0.28))
        left = max(0, min(l.left for l in group) - pad)
        right = min(width, max(l.right for l in group) + pad)
        top = max(0, min(l.top for l in group) - pad)
        bottom = min(height, max(l.bottom for l in group) + pad)
        if left >= right or top >= bottom:
            continue
        # Read lines down each column, then move to the next column.
        columns = []
        for line in sorted((l for l in group[1:] if l.text), key=lambda l: l.left):
            if not columns or line.left - columns[-1][0].left > unit * 3:
                columns.append([])
            columns[-1].append(line)
        body = "\n".join(
            " ".join(l.text for l in sorted(col, key=lambda l: l.top))
            for col in columns
        )
        title = head.text.strip()[:160]
        results.append(
            dict(
                headline=title,
                body=body,
                category=classify(title, body),
                confidence=round(mean(l.score for l in group if l.text), 3),
                model=VERSION,
                x=left / width,
                y=top / height,
                w=right / width - left / width,
                h=bottom / height - top / height,
            )
        )
    return sorted(results, key=lambda r: (round(r["y"] * 30), r["x"]))


@lru_cache(maxsize=1)
def recognizer():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR()


inference_lock = threading.Lock()


def detect(path, publication):
    import cv2
    import numpy as np

    with Image.open(path) as image:
        image.thumbnail((1500, 1800))
        width, height = image.size
        pixels = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
    with inference_lock:
        output, _ = recognizer()(pixels)
    lines = []
    for points, words, score in output or []:
        xs, ys = zip(*points)
        if words.strip():
            lines.append(
                Line(
                    int(min(xs)),
                    int(min(ys)),
                    int(max(xs)),
                    int(max(ys)),
                    words.strip(),
                    float(score),
                )
            )
    # Include large continuous illustrations immediately beneath a headline.
    mask = cv2.threshold(
        cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY), 225, 255, cv2.THRESH_BINARY_INV
    )[1]
    pictures = []
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[
        0
    ]:
        x, y, w, h = cv2.boundingRect(contour)
        if (
            0.025 * width * height < w * h < 0.6 * width * height
            and cv2.contourArea(contour) > 0.65 * w * h
        ):
            pictures.append(Line(x, y, x + w, y + h, "", 0))
    return layout(lines, width, height, publication, pictures)
