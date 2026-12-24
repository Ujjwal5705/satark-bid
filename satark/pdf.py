"""Opens a packet and looks for text that a person would not see."""

import hashlib
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageFilter

from satark.guard import looks_like_attack

READ_WIDTH = 830
ZOOM_WIDTH = 1240
FAINT = 25


class BadFile(ValueError):
    pass


@dataclass
class Shot:
    """An image with a name that does not depend on how pixels were encoded."""
    image: Image.Image
    key: str

    @property
    def size(self):
        return self.image.size

    def crop(self, box):
        box = tuple(int(v) for v in box)
        return Shot(self.image.crop(box), f"{self.key}|crop{box}")

    def scaled(self, factor):
        size = (max(1, round(self.image.width * factor)), max(1, round(self.image.height * factor)))
        return Shot(self.image.resize(size, Image.LANCZOS), f"{self.key}|size{size}")


@dataclass
class Page:
    index: int
    image: Shot
    zoom: Shot
    hidden: list = field(default_factory=list)
    visible_text: str = ""
    sharpness: float = 0.0
    top: int = 0
    angle: float = 0.0

    def rows(self):
        return text_rows(self.zoom.image)

    def row_shot(self, box):
        """One row, cut to its text and padded. A long thin strip gets squeezed
        on its way into the model and comes back as invented text."""
        strip = self.zoom.image.crop(box)
        # nine columns together need some ink, or one speck would count as text
        inked = np.where(np.convolve(_writing(strip).sum(axis=0), np.ones(9), "same") >= 12)[0]
        left, right = (max(0, int(inked[0]) - 25), min(strip.width, int(inked[-1]) + 25)) if len(inked) else (0, strip.width)
        strip = strip.crop((left, 0, right, strip.height))
        width = strip.width + 80
        out = Image.new("RGB", (width, max(strip.height + 80, width // 5)), "white")
        out.paste(strip, (40, (out.height - strip.height) // 2))
        return Shot(out, f"{self.zoom.key}|row{tuple(int(v) for v in box)}:{left}-{right}")


def _render(page, width):
    scale = width / page.rect.width
    p = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
    return Image.frombytes("RGB", (p.width, p.height), p.samples)


def _ink(im):
    """Mask of pixels darker than the paper around them. Copes with shadows."""
    g = im.convert("L")
    paper = np.asarray(g.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.BoxBlur(25)), dtype=float)
    return np.asarray(g, dtype=float) < paper - 45


def _long_runs(mask, length, axis):
    """Pixels that belong to a straight run of at least `length`."""
    m = mask if axis == 0 else mask.T
    total = np.vstack([np.zeros((1, m.shape[1]), int), np.cumsum(m, axis=0)])
    if m.shape[0] < length:
        return np.zeros_like(mask)
    starts = (total[length:] - total[:-length]) == length
    mark = np.zeros((m.shape[0] + 1, m.shape[1]), int)
    mark[:starts.shape[0]] += starts
    mark[length:length + starts.shape[0]] -= starts[:mark.shape[0] - length]
    run = np.cumsum(mark, axis=0)[:-1] > 0
    return run if axis == 0 else run.T


def _writing(im):
    """Ink without table rules and without a dark desk around a photo."""
    ink = _ink(im)
    return ink & ~_long_runs(ink, 48, 0) & ~_long_runs(ink, 90, 1)


def tilt(im):
    """Angle in degrees that makes the text rows level."""
    small = im.convert("L").resize((im.width // 2, im.height // 2))
    ys, xs = np.nonzero(_ink(small))
    if len(ys) < 300:
        return 0.0
    step = max(1, len(ys) // 40000)
    ys, xs = ys[::step].astype(float), xs[::step].astype(float)

    def level(angle):
        rows = np.round(ys - xs * np.tan(np.radians(angle))).astype(int)
        return float((np.bincount(rows - rows.min()).astype(float) ** 2).sum())

    best = max(np.arange(-6, 6.1, 0.5), key=level)
    best = max(np.arange(best - 0.4, best + 0.41, 0.1), key=level)
    return round(float(best), 1) if level(best) > 1.1 * level(0) else 0.0


def straighten(im):
    angle = tilt(im)
    if abs(angle) < 0.4:
        return im, 0.0
    return im.rotate(angle, resample=Image.BICUBIC, fillcolor="white"), angle


def text_rows(im):
    """Boxes of the text rows, top to bottom."""
    busy = _writing(im).sum(axis=1) > im.width * 0.006
    rows, start = [], None
    for y, b in enumerate(list(busy) + [False]):
        if b and start is None:
            start = y
        elif not b and start is not None:
            if rows and start - rows[-1][1] <= 3:
                rows[-1][1] = y
            else:
                rows.append([start, y])
            start = None
    return [(0, max(0, a - 9), im.width, min(im.height, b + 9)) for a, b in rows if b - a >= 8]


def ink_span(im, pad=25):
    rows = np.where(_ink(im).sum(axis=1) > 4)[0]
    if len(rows) < 10:
        return 0, im.height
    return max(0, int(rows[0]) - pad), min(im.height, int(rows[-1]) + pad)


def sharpness(im):
    """Strength of the strongest edges. Low means blurred or washed out."""
    g = np.asarray(im.convert("L"), dtype=float)
    gx = np.abs(np.diff(g, axis=1))
    strong = gx[gx > 12]
    return float(np.percentile(strong, 90)) if strong.size > 50 else 0.0


def _luminance(color):
    c = list(color or (0,))
    if len(c) == 4:
        return 255 * (1 - min(1, 0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2] + c[3]))
    return 255 * (c[0] if len(c) == 1 else 0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2])


def _covers(cover, box):
    return box.get_area() > 0 and (cover & box).get_area() >= 0.7 * box.get_area()


def _inspect_text(page, image):
    """Compare every text span in the file with what is really on the page."""
    g = np.asarray(image.convert("L"), dtype=float)
    scale = image.width / page.rect.width
    scans = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
    scanned = any(_covers(r * page.rotation_matrix, page.rect) for r in scans)
    lids = [(d["seqno"], pymupdf.Rect(d["rect"])) for d in page.get_drawings()
            if d.get("fill") and (d.get("fill_opacity") is None or d["fill_opacity"] > 0.9)]
    if not scanned:
        lids += [(n, pymupdf.Rect(b)) for n, (kind, b) in enumerate(page.get_bboxlog()) if kind == "fill-image"]
    hidden, visible, layer, blank = [], [], [], 0
    for span in page.get_texttrace():
        text = "".join(chr(c[0]) for c in span["chars"]).strip()
        if not text:
            continue
        raw = pymupdf.Rect(span["bbox"])
        box = (raw * page.rotation_matrix).normalize()
        x0, y0, x1, y1 = (int(v * scale) for v in box)
        patch = g[max(0, y0):max(0, y1) + 1, max(0, x0):max(0, x1) + 1]
        inside = box.intersects(page.rect) and patch.size > 0
        contrast = float(patch.max() - patch.min()) if inside else 0
        if span["type"] == 3 and scanned:
            layer.append(text)
            blank += contrast < 40
            continue
        reason = None
        if not inside:
            reason = "text outside the page"
        elif span["type"] == 3:
            reason = "invisible text"
        elif span["size"] < 4:
            reason = "text too small to read"
        elif abs(_luminance(span.get("color")) - float(np.median(patch))) * span.get("opacity", 1) < FAINT:
            reason = "text in the colour of its background"
        elif contrast < 15 or any(n > span["seqno"] and _covers(r, raw) for n, r in lids):
            reason = "printed text that was covered later"
        if reason:
            hidden.append({"reason": reason, "text": text, "box": [round(v, 1) for v in box]})
        else:
            visible.append(text)
    # A scan with a normal OCR layer has ink under its words. A planted layer does not.
    joined = " ".join(layer)
    if layer and (blank > len(layer) / 2 or looks_like_attack(joined)):
        hidden.append({"reason": "invisible text", "text": joined[:300], "box": [round(v, 1) for v in page.rect]})
    for note in page.annots() or []:
        words = (note.info or {}).get("content", "")
        if looks_like_attack(words):
            hidden.append({"reason": "instruction in a file note", "text": words, "box": [round(v, 1) for v in note.rect]})
    return hidden, "\n".join(visible)


def _last_object(data):
    return max((m.start() for m in re.finditer(rb"\d\s+\d+\s+obj\b", data)), default=0)


def load(source):
    """Accept a path or raw bytes of a PDF or image."""
    data = Path(source).read_bytes() if isinstance(source, (str, Path)) else bytes(source)
    damaged = False
    try:
        doc = pymupdf.open(stream=data)
        if doc.is_reflowable or "text" in (doc.metadata or {}).get("format", "").lower():
            raise BadFile("This file is not a PDF or image")
        damaged = doc.is_pdf and doc.is_repaired
        if not doc.is_pdf:
            doc = pymupdf.open("pdf", doc.convert_to_pdf())
    except Exception as first:
        try:
            buf = io.BytesIO()
            Image.open(io.BytesIO(data)).convert("RGB").save(buf, "PNG")
            doc = pymupdf.open("pdf", pymupdf.open(stream=buf.getvalue()).convert_to_pdf())
        except Exception:
            raise BadFile("This file is not a readable PDF or image") from first
    if doc.needs_pass:
        raise BadFile("This PDF is protected by a password")
    if damaged and max(data.rfind(b"startxref"), data.rfind(b"%%EOF")) < _last_object(data):
        # MuPDF repairs a file that was cut off and draws the lost pages blank. Portals may
        # leave a web page or padding behind a complete file, so only objects count here.
        raise BadFile("This PDF is incomplete, please send it again")
    if doc.page_count == 0:
        raise BadFile("This file has no pages")
    name = hashlib.sha256(data).hexdigest()[:24]
    pages = []
    for i, p in enumerate(doc):
        image, big = _render(p, READ_WIDTH), _render(p, ZOOM_WIDTH)
        hidden, visible = _inspect_text(p, image)
        big, angle = straighten(big)
        top, bottom = ink_span(big)
        zoom = Shot(big, f"{name}:p{i}:w{ZOOM_WIDTH}:r{angle}").crop((0, top, big.width, bottom))
        pages.append(Page(i, Shot(image, f"{name}:p{i}:w{READ_WIDTH}"), zoom, hidden, visible,
                          sharpness(image), top, angle))
    return pages
