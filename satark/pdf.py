"""Opens a packet and looks for text that a person would not see."""

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image

READ_WIDTH = 830
ZOOM_WIDTH = 1240


@dataclass
class Page:
    index: int
    image: Image.Image
    zoom: Image.Image
    hidden: list = field(default_factory=list)
    visible_text: str = ""
    sharpness: float = 0.0


def _render(page, width):
    scale = width / page.rect.width
    p = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
    return Image.frombytes("RGB", (p.width, p.height), p.samples)


def crop_to_ink(im, pad=25):
    """Cut empty paper away so the model spends its tokens on the writing."""
    g = np.asarray(im.convert("L"), dtype=float)
    dark = g < np.median(g) * 0.6
    rows = np.where(dark.sum(axis=1) > 4)[0]
    if len(rows) < 10:
        return im
    top, bottom = max(0, rows[0] - pad), min(im.height, rows[-1] + pad)
    return im.crop((0, int(top), im.width, int(bottom)))


def sharpness(im):
    """Mean edge strength next to ink. Low means blurred or washed out."""
    g = np.asarray(im.convert("L"), dtype=float)
    gx = np.abs(np.diff(g, axis=1))
    strong = gx[gx > 12]
    return float(np.percentile(strong, 90)) if strong.size > 50 else 0.0


def _hidden_spans(page):
    hidden, visible = [], []
    for span in page.get_texttrace():
        text = "".join(chr(c[0]) for c in span["chars"]).strip()
        if not text:
            continue
        reason = None
        color = span.get("color") or (0,)
        if span["type"] == 3 or span.get("opacity", 1) < 0.1:
            reason = "invisible text"
        elif span["size"] < 4:
            reason = "text too small to read"
        elif min(color) > 0.93 and len(color) != 4:
            reason = "white text"
        elif not pymupdf.Rect(span["bbox"]).intersects(page.rect):
            reason = "text outside the page"
        if reason:
            hidden.append({"reason": reason, "text": text, "box": [round(v, 1) for v in span["bbox"]]})
        else:
            visible.append(text)
    return hidden, " ".join(visible)


def load(source):
    """Accept a path or raw bytes of a PDF or image."""
    if isinstance(source, (str, Path)):
        doc = pymupdf.open(source)
    else:
        doc = pymupdf.open(stream=source)
    if not doc.is_pdf:
        doc = pymupdf.open("pdf", doc.convert_to_pdf())
    pages = []
    for i, p in enumerate(doc):
        hidden, visible = _hidden_spans(p)
        image = _render(p, READ_WIDTH)
        pages.append(Page(i, image, crop_to_ink(_render(p, ZOOM_WIDTH)), hidden, visible, sharpness(image)))
    return pages
