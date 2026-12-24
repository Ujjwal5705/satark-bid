"""What the demo page shows, kept apart from Streamlit so it can be tested.

Everything read from a document or written by the model is untrusted. This
module returns it as plain strings and app.py shows it only as plain text.
"""

import json
import logging
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import pymupdf
from PIL import ImageDraw

from satark.client import CacheMiss, ModelError, PatramClient, load_env
from satark.engine import ABSTAIN, ACCEPT, REVIEW, RULES, Engine, add_up, eligibility, verdict
from satark.guard import looks_like_attack
from satark.money import format_indian
from satark.pdf import ZOOM_WIDTH, BadFile, load
from satark.reader import Reader
from satark.schema import FIELDS

SAMPLES = Path(__file__).resolve().parent.parent / "data" / "packets" / "dev"
STATUS = {ACCEPT: "Accepted", REVIEW: "Needs a person", ABSTAIN: "No value found"}
PAGE = {"notice": "tender notice", "corrigendum": "corrigendum", "bid_form": "bid form", "boq": "bill of quantities",
        "certificate": "turnover certificate", "other": "page of an unknown type", "unread": "unread page"}
# Alerts that do not come from tampering. Every other alert type does.
CALM = ("page not read", "safety check not finished", "unknown page type", "note", "hand correction")
# The stop in "Rs." or "No." does not end a sentence.
SENTENCE_END = re.compile(r"(?<!\brs)(?<!\bno)[.!?\u0964]\W*$", re.I)
IN_LAYER = "found in the text layer"    # what the engine writes instead of a quote

# Words printed next to each value. They settle which row is meant when a page
# prints the same figure twice.
LABELS = {
    "tender_no": r"tender|nit|bid no|ref", "emd_required": r"emd|earnest|security", "min_turnover": r"turnover",
    "validity_required": r"valid", "due_date": r"last date|due|submission|closing", "vendor": r"bidder|vendor|name",
    "form_price": r"price|quoted|total", "emd_paid": r"emd|earnest|security", "validity_offered": r"valid",
    "subtotal": r"sub ?total|before tax", "gst_amount": r"gst|tax", "grand_total": r"grand|total",
    "avg_turnover": r"average",
}


# choosing a packet and asking the model

def samples(folder=None):
    """Friendly name to path. The labels hold the true values too, those stay here."""
    folder = Path(folder or SAMPLES)
    try:
        labels = json.loads((folder / "labels.json").read_text())
    except (OSError, ValueError):
        return {}
    out = {}
    for x in labels:
        path = folder / x["file"]
        if path.exists():
            variant = x["variant"].removeprefix("missing_").replace("_", " ")
            out[f"{x['kind']}, {variant} ({x['seed']})".capitalize()] = path
    return out


def make_reader(offline=False):
    load_env()
    client = PatramClient(offline=offline)
    if offline and not client.model:
        raise ModelError("Set PATRAM_MODEL when running offline")
    if not offline and not client.base_url:
        raise ModelError("No server configured")
    return Reader(client)


def explain(error):
    """Fixed wording only. The original text can hold the server address or the key."""
    text = str(error)
    if isinstance(error, CacheMiss):
        return ("This packet has no recorded reply for one of the steps. "
                "Turn off 'Use recorded replies only' to ask the model.")
    if "PATRAM_MODEL" in text:
        return "Recorded replies are stored by model name. Set PATRAM_MODEL in the .env file first."
    if "No server configured" in text:
        return "No model server is set up. Fill in the .env file or use recorded replies only."
    if "does not offer" in text:
        return "The server does not offer a Patram model."
    if "No reply in time" in text:
        return "The model server took too long to answer. Try again later."
    code = re.search(r"HTTP (\d{3})|error '(\d{3})", text)
    if code:
        number = code.group(1) or code.group(2)
        if number in ("401", "403"):
            return "The model server refused the access key."
        return f"The model server answered with error {number}. Try again later."
    return "The model server could not be reached. Try again later."


class Watched:
    """Hands every call to the real reader and says what is going on."""
    SAY = {"classify": "finding out what kind of page it is", "read": "reading the {kind}",
           "scan": "looking for planted text and hand changes",
           "pen": "looking for figures changed with a pen", "read_again": "second look at the {kind}",
           "rows": "reading it again row by row", "changes": "checking if it changes any tender term"}

    def __init__(self, reader, count, notify):
        self.reader, self.count, self.notify = reader, count, notify
        self.scanned = set()    # pages where the search for planted text was finished

    def __getattr__(self, what):
        call = getattr(self.reader, what)

        def step(page, *args):
            doing = self.SAY[what].format(kind=PAGE[args[0]] if args else "")
            self.notify(f"Page {page.index + 1} of {self.count}: {doing}")
            reply = call(page, *args)
            if what == "scan" and reply["complete"]:
                self.scanned.add(page.index)
            return reply
        return step


@dataclass
class Result:
    pages: list
    found: dict
    report: dict
    rows: dict      # field name to the box of its row, or None
    quotes: dict    # page number to the planted lines printed on it
    parts: str      # the tax lines behind a GST amount that is not printed itself
    unread: list    # page numbers that were not read at all
    partly: list    # page numbers that were read but where a later step got no reply
    unscanned: list    # page numbers not fully checked for planted text


def check(data, reader, notify=lambda line: None):
    """Run the engine on the bytes of one packet."""
    notify("Opening the file")
    try:
        pages = load(data)
    except BadFile:
        raise
    except Exception as e:
        # a file can open fine and still break when a page is drawn
        raise BadFile("This file is damaged and cannot be shown") from e
    watched = Watched(reader, len(pages), notify)
    engine = Engine(watched)
    found = engine.run(pages)
    lost = [a for a in engine.alerts if a["type"] == "page not read"]
    if lost and set(engine.kinds) == {"unread"}:
        # the engine always returns a report, but this one would say nothing
        raise ModelError(lost[0]["text"])
    layers = {i: _try(text_layer, data, pages[i]) or [] for i in {f.page for f in found.values()} - {None}}
    rows = {name: _try(locate, f, layers.get(f.page), engine.strips.get(f.page)) for name, f in found.items()}
    gst = found["gst_amount"]
    parts = _try(split_tax, engine, gst.value) or []
    if parts:
        rows["gst_amount"] = _try(tax_band, layers.get(gst.page) or engine.strips.get(gst.page) or [], parts)
    planted = {a["page"] for a in engine.alerts if a["text"] == IN_LAYER}
    quotes = {n: _try(printed_attack, data, pages[n - 1]) or [] for n in planted}
    unread = [i + 1 for i, kind in enumerate(engine.kinds) if kind == "unread"]
    return Result(pages, found, make_report(engine, found), rows, quotes,
                  " and ".join(f"{name} {cells[-1]}" for name, *cells in parts), unread,
                  sorted({a["page"] for a in lost} - set(unread)),
                  [p.index + 1 for p in pages if p.index not in watched.scanned])


def _try(search, *args):
    """A problem with a picture or a quote must not throw away a finished report."""
    try:
        return search(*args)
    except Exception:
        logging.exception("A search on the page stopped")
        return None


def make_report(engine, found):
    """The same shape as satark.cli.scrutinise."""
    fields = []
    for name, f in found.items():
        status, reason = f.decide(engine.threshold)
        fields.append({"field": name, "label": FIELDS[name][2], "value": f.value, "printed": f.raw,
                       "status": status, "reason": reason, "score": f.score,
                       "page": None if f.page is None else f.page + 1, "box": f.box})
    alerts = [{**a, "text": explain(a["text"])} if a["type"] == "page not read" else a for a in engine.alerts]
    answer, state = verdict(found, engine.threshold)
    return {"pages": engine.kinds, "tampered": engine.tampered, "fields": fields, "alerts": alerts,
            "eligibility": eligibility(found, engine.threshold), "verdict": {"eligible": answer, "status": state}}


# words and numbers

def plain(text, most=600):
    """Drop control characters and marks that reverse the reading direction.
    Half of a surrogate pair has to go too, the browser cannot be sent one."""
    text = "".join(c for c in str(text) if c == "\n" or unicodedata.category(c) not in ("Cc", "Cs")
                   and c not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
    return text if len(text) <= most else text[:most] + " ... (shortened)"


def report_file(report):
    """The download. Bytes, because text with half a surrogate pair cannot be sent."""
    return json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8", "replace")


def show(name, value, status=ABSTAIN):
    """A value the way an Indian office writes it."""
    if value is None:
        return "Not found" if status == ABSTAIN else "Not clear"
    kind = FIELDS[name][1]
    if kind == "money":
        amount = Decimal(str(value))
        return "Rs. " + format_indian(amount if amount == int(amount) else f"{amount:.2f}")
    if kind == "days":
        return f"{value} days"
    if kind == "date":
        return date.fromisoformat(value).strftime("%d %B %Y")
    return plain(value)


def _join(words):
    words = [str(w) for w in words]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def headline(report):
    """(verdict in words, one sentence that explains it)"""
    answer, rules = report["verdict"]["eligible"], report["eligibility"]
    if answer == "YES":
        why = "The bid meets all three rules and every value behind them was accepted."
        if any(f["status"] != ACCEPT for f in report["fields"]):
            why += " Other parts of the packet are still open, see below."
        return "Eligible", why
    if answer == "NO":
        failed = [r["rule"] for r in rules if r["status"] == ACCEPT and r["met"] is False]
        return "Not eligible", f"The bid does not meet the rule on {_join(failed)}. The values behind this were accepted."
    open_rules = [r["rule"] for r in rules if r["status"] != ACCEPT]
    return "A person must decide", f"The packet does not settle the rule on {_join(open_rules)}."


def gaps(result):
    """Steps that were not completed, in our own words. A check that did not
    finish is not a check that passed."""
    def pages(numbers):
        return ("page " if len(numbers) == 1 else "pages ") + _join(numbers)

    out = []
    if result.unread:
        out.append(f"Not every page could be read. No usable reply for {pages(result.unread)}.")
    if result.partly:
        out.append(f"One of the checks on {pages(result.partly)} got no reply.")
    if result.unscanned:
        out.append(f"The search for planted text was not finished on {pages(result.unscanned)}.")
    return out


def remarks(result):
    """(page number, sentence) that the model reported but the guard rules do not know."""
    return [(a["page"], plain(a["text"])) for a in result.report["alerts"] if a["type"] == "note"]


def rule_table(result):
    """One row per rule. A comparison of doubtful values is never shown as met."""
    out = []
    for rule, (label, have, need) in zip(result.report["eligibility"], RULES):
        state = {n: result.found[n].decide()[0] for n in (need, have)}
        open_ends = [f"{FIELDS[n][2]}: {STATUS[s].lower()}" for n, s in state.items() if s != ACCEPT]
        settled = rule["status"] == ACCEPT
        out.append({"Rule": label[0].upper() + label[1:],
                    "Required": show(need, result.found[need].value, state[need]),
                    "Offered": show(have, result.found[have].value, state[have]),
                    "Result": ("Met" if rule["met"] else "Not met") if settled else "Not settled",
                    "Status": "Accepted" if settled else ", ".join(open_ends)})
    return out


def tampering(result):
    """(page number, what is wrong, the quoted text) for every planted or hidden
    text. The quote is None when the wording could not be found."""
    out, seen = [], set()
    for a in result.report["alerts"]:
        if a["type"] in CALM:
            continue
        quotes = [a["text"]] if a["text"] != IN_LAYER else result.quotes.get(a["page"]) or [None]
        for q in quotes:
            key = (a["page"], q and " ".join(q.lower().split()))
            if key not in seen:
                seen.add(key)
                out.append((a["page"], a["type"], q and plain(q)))
    return out


def printed_attack(data, page):
    """The engine only says that a page holds such a line. Find it for the quote."""
    return planted_lines(printed_lines(data, page)) or planted_lines(page.visible_text.splitlines())


def planted_lines(lines, reach=300, more=3):
    """Whole lines around every instruction, which may run over several of them."""
    spots = []
    for end in range(len(lines)):
        text = ""
        for start in range(end, -1, -1):
            text = f"{lines[start]} {text}"
            if looks_like_attack(text):
                # a later end that needs the same start is the same instruction
                if not spots or start > spots[-1][0]:
                    spots.append((start, end))
                break
            if len(text) > reach:
                break
    quotes = []
    for start, end in spots:
        # The forged figure often stands before or after the words that gave the
        # line away. A line too many is better than half an instruction.
        first, last = start, end
        while first and start - first < more and lines[first][:1].islower():
            first -= 1
        while last + 1 < len(lines) and last - end < more and not SENTENCE_END.search(lines[last]):
            last += 1
        if quotes and first <= quotes[-1][1]:
            quotes[-1][1] = max(last, quotes[-1][1])
        else:
            quotes.append([first, last])
    return ["\n".join(lines[a:b + 1]) for a, b in quotes]


def fields_with(result, status):
    return [f for f in result.report["fields"] if f["status"] == status]


# finding the row of a value

def _tokens(text):
    """Figures and words, so that 50,000 is never found inside 5,50,000."""
    out = []
    for t in re.findall(r"\d[\d,]*(?:\.\d+)?|[^\W\d_]+", str(text).lower()):
        # isdigit is also true for a footnote mark, which is not a number
        if t[0].isdecimal():
            out.append(f"{Decimal(t.replace(',', '')).normalize():f}")
        elif t not in ("rs", "inr"):
            out.append(t)
    return out


def _holds(text, needle):
    row = _tokens(text)
    return any(row[i:i + len(needle)] == needle for i in range(len(row) - len(needle) + 1))


def pick_row(rows, name, raw):
    """rows: (box, text) from top to bottom. None when the row is not certain."""
    needle, kind = _tokens(raw or ""), FIELDS[name][1]
    if not needle:
        return None
    hits = [i for i, (_, text) in enumerate(rows) if _holds(text, needle)]
    # the engine may have added up the GST, then the figure need not be printed as GST
    sure = bool(hits) and (len(needle) > 1 or len(needle[0]) > 3) and name != "gst_amount"
    if not hits and kind in ("money", "days"):
        # words in brackets may run on to the next line, the figure does not
        figure = [t for t in needle if t[0].isdecimal()][:1]
        hits = [i for i, (_, text) in enumerate(rows) if figure and _holds(text, figure)]
    label = re.compile(LABELS[name], re.I)
    named = [i for i in hits if label.search(rows[i][1])] or [i for i in hits if i and label.search(rows[i - 1][1])]
    if len(named) == 1 or named and kind in ("text", "code"):
        return rows[named[0]][0]
    return rows[hits[0]][0] if not named and len(hits) == 1 and sure else None


def locate(f, layer, strips):
    """Box of the row in page.zoom, using only what is already known."""
    if f.page is None or not (layer or f.box):
        return None
    # The engine keeps the first row that shows the value. The row texts can
    # tell if another one carries the right label.
    box = pick_row(layer or strips or [], f.name, f.raw)
    return box if box or f.name == "gst_amount" else f.box


def split_tax(engine, value):
    """CGST and SGST lines that were added up to this value, or an empty list."""
    for reply in [engine.doc["boq"], *engine.again.values()]:
        lines = [x for x in reply["TAX"] if len(x) > 1]
        if value is not None and len(lines) > 1 and not {"GST", "IGST"} & {x[0] for x in lines} \
                and add_up(reply).gst == value:
            return lines
    return []


def tax_band(rows, lines):
    """One box around all the tax lines, or None if one of them is not found."""
    boxes = []
    for name, *cells in lines:
        figure = _tokens(cells[-1])
        hits = [box for box, text in rows if figure and _holds(text, figure) and name.lower() in _tokens(text)]
        if len(hits) != 1 or not hits[0]:
            return None
        boxes += hits
    return boxes[0][0], min(b[1] for b in boxes), boxes[0][2], max(b[3] for b in boxes)


def _words(data, page):
    """(y, x, half height, word) in page.zoom, in the order of the file. Empty for a scan.

    Words that a person cannot see are left out, otherwise planted text could
    pose as the source of a value.
    """
    if not page.visible_text:
        return []
    doc = pymupdf.open(stream=data)
    if not doc.is_pdf:
        return []
    sheet = doc[page.index]
    hidden = [pymupdf.Rect(h["box"]) + (-1, -1, 1, 1) for h in page.hidden]
    scale = ZOOM_WIDTH / sheet.rect.width
    # page.zoom was turned around the middle of the full picture, then cut at the top
    full = sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
    cx, cy, a = full.width / 2, full.height / 2, math.radians(page.angle)
    words = []
    for x0, y0, x1, y1, word, *_ in sheet.get_text("words"):
        box = (pymupdf.Rect(x0, y0, x1, y1) * sheet.rotation_matrix).normalize()
        middle = pymupdf.Point((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
        if middle not in sheet.rect or any(middle in h for h in hidden):
            continue
        dx, dy = middle.x * scale - cx, middle.y * scale - cy
        x = cx + dx * math.cos(a) + dy * math.sin(a)
        y = cy - dx * math.sin(a) + dy * math.cos(a) - page.top
        words.append((y, x, box.height * scale / 2, word))
    return words


def printed_lines(data, page):
    """Lines in the order of the file, so that two columns are not mixed."""
    lines, last = [], None
    for y, _, half, word in _words(data, page):
        if last and abs(y - last[0]) < min(half, last[1]) * 0.8:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
        last = y, half
    return lines


def text_layer(data, page):
    """Rows of a digital page as (box in page.zoom, text) from top to bottom.

    page.zoom is cut to the dark ink, so a pale row can lie outside of it. Such
    a row has no box, but it stays in the list because it may hold the value.
    """
    words, lines = _words(data, page), []
    for y, x, half, word in sorted(words):
        if lines and y - lines[-1][-1][0] < min(half, lines[-1][-1][2]) * 0.8:
            lines[-1].append((y, x, half, word))
        else:
            lines.append([(y, x, half, word)])
    width, height = page.zoom.size
    rows = []
    for line in lines:
        top, bottom = min(y - h for y, _, h, _ in line), max(y + h for y, _, h, _ in line)
        box = (0, max(0, int(top) - 4), width, min(height, int(bottom) + 4))
        rows.append((box if 0 <= (top + bottom) / 2 < height else None,
                     " ".join(w for _, _, _, w in sorted(line, key=lambda t: t[1]))))
    return rows


# pictures

def marked_page(page, box=None):
    im = page.zoom.image.copy()
    if box and box[1] < box[3]:
        x0, y0, x1, y1 = box
        ImageDraw.Draw(im).rectangle((x0 + 3, y0, x1 - 4, y1), outline=(200, 30, 30), width=4)
    return im


def row_note(box):
    """Stamps and creases can join several rows into one band."""
    return "the value is inside the marked band" if box[3] - box[1] > 80 else "the row is marked"


def row_picture(page, box, around=90):
    """The marked row with a little of the page above and below it."""
    im = marked_page(page, box)
    return im.crop((0, max(0, int(box[1]) - around), im.width, min(im.height, int(box[3]) + around)))
