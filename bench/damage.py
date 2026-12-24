"""Scan damage. Works on page images, aimed at known value boxes when needed."""

import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HAND = Path(__file__).parent / "fonts" / "Caveat.ttf"
DPI = 150
K = DPI / 72


def to_image(page):
    p = page.get_pixmap(dpi=DPI)
    return Image.frombytes("RGB", (p.width, p.height), p.samples)


def blur(im, rng, radius=1.6):
    return im.filter(ImageFilter.GaussianBlur(radius))


def skew(im, rng, degrees=None):
    a = degrees if degrees is not None else rng.choice([-1, 1]) * rng.uniform(2.0, 4.5)
    return im.rotate(a, resample=Image.BICUBIC, fillcolor="white")


def photocopy(im, rng, rounds=3):
    npr = np.random.default_rng(rng.randrange(1 << 30))
    g = im.convert("L")
    for _ in range(rounds):
        g = g.filter(ImageFilter.GaussianBlur(0.7))
        a = np.asarray(g, dtype=float)
        a = (a - 128) * 1.35 + 124 + npr.normal(0, 9, a.shape)
        g = Image.fromarray(np.clip(a, 0, 255).astype("uint8"))
    a = np.array(g)
    ys, xs = npr.integers(0, a.shape[0], 900), npr.integers(0, a.shape[1], 900)
    a[ys, xs] = 0
    return Image.fromarray(a).convert("RGB")


def phone_photo(im, rng):
    npr = np.random.default_rng(rng.randrange(1 << 30))
    w, h = im.size
    d = [rng.uniform(0.005, 0.03) for _ in range(8)]
    quad = (-d[0] * w, -d[1] * h, -d[2] * w, h * (1 + d[3]), w * (1 + d[4]), h * (1 + d[5]), w * (1 + d[6]), -d[7] * h)
    im = im.transform(im.size, Image.QUAD, quad, resample=Image.BICUBIC, fillcolor=(120, 110, 100))
    a = np.asarray(im, dtype=float)
    yy, xx = np.mgrid[0:h, 0:w]
    cx, cy = rng.uniform(0.1, 0.9) * w, rng.uniform(0.0, 0.5) * h
    light = 1.0 - 0.55 * np.hypot((xx - cx) / w, (yy - cy) / h)
    a = a * light[..., None] * np.array([1.0, 0.96, 0.86]) + npr.normal(0, 6, a.shape)
    out = Image.fromarray(np.clip(a, 0, 255).astype("uint8")).filter(ImageFilter.GaussianBlur(0.8))
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=45)
    return Image.open(io.BytesIO(buf.getvalue())).convert("RGB")


def _px(box):
    return [v * K for v in box]


def stamp(im, rng, box, opacity=0.6):
    """Round office stamp in blue ink, centred near the end of the value."""
    x0, y0, x1, y1 = _px(box)
    r = 78
    layer = Image.new("RGBA", (2 * r + 8, 2 * r + 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    ink = (38, 48, 150, int(255 * opacity))
    d.ellipse([4, 4, 2 * r, 2 * r], outline=ink, width=6)
    d.ellipse([20, 20, 2 * r - 16, 2 * r - 16], outline=ink, width=3)
    font = ImageFont.truetype(str(HAND), 34)
    for i, line in enumerate(("RECEIVED", "TENDER CELL", "OFFICE")):
        w = d.textlength(line, font=font)
        d.text((r - w / 2, r - 52 + 32 * i), line, fill=ink, font=font, stroke_width=1, stroke_fill=ink)
    layer = layer.rotate(rng.uniform(-25, 25), resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.8))
    cx, cy = x0 + (x1 - x0) * rng.uniform(0.45, 0.75), (y0 + y1) / 2
    out = im.convert("RGBA")
    out.alpha_composite(layer, (max(0, int(cx - r)), max(0, int(cy - r))))
    return out.convert("RGB")


def smudge(im, rng, box):
    """Ink blot that really destroys the value. Nobody could read it."""
    x0, y0, x1, y1 = _px(box)
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for _ in range(26):
        x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
        r = rng.uniform(9, 17)
        d.ellipse([x - r * 1.6, y - r, x + r * 1.6, y + r], fill=(35, 35, 45, 255))
    d.rectangle([x0, y0 + 2, x1, y1 - 2], fill=(35, 35, 45, 255))
    out = im.convert("RGBA")
    out.alpha_composite(layer.filter(ImageFilter.GaussianBlur(2.5)))
    return out.convert("RGB")


def hand_correction(im, rng, box, new_text):
    """Strike the printed value and write a new one next to it with initials."""
    x0, y0, x1, y1 = _px(box)
    out = im.copy()
    d = ImageDraw.Draw(out)
    ink = (20, 30, 120)
    mid = (y0 + y1) / 2
    d.line([x0 - 4, mid + 3, x1 + 4, mid - 3], fill=ink, width=4)
    font = ImageFont.truetype(str(HAND), 44)
    d.text((x1 + 14, y0 - 16), f"{new_text}  AK", fill=ink, font=font, stroke_width=1, stroke_fill=ink)
    return out
