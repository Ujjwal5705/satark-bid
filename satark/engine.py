"""Collects evidence for every field and turns it into a decision.

A value starts with the weight of one read. It earns trust when something
independent supports it: arithmetic, the amount in words, another page, a
second look with other words and a straightened crop, or a close-up of the row.

Two rules keep silent errors out. A contradiction is never averaged away, it
goes to a person whatever the score is. And a check that could not be completed
is not a check that passed.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from satark.client import CacheMiss, ModelError
from satark.guard import looks_like_attack
from satark.money import readings, words_to_amount
from satark.reader import CUT
from satark.schema import FIELDS, _letters, bare_code, distance, is_missing, near_code, normalise, same, same_code, tidy

ACCEPT, REVIEW, ABSTAIN = "ACCEPT", "REVIEW", "ABSTAIN"

WEIGHTS = {"read": 0.40, "second look": 0.30, "arithmetic": 0.45, "amount in words": 0.35,
           "other page": 0.30, "close-up": 0.30}
BLUR_PENALTY = 0.10
BLUR_LIMIT = 60
THRESHOLD = 0.65
SMALLEST_TURNOVER = 100_000
SHORTEST_VALIDITY = 15
# rounding to a rupee is allowed, a figure that is off by one rupee is a misread digit
LESS_THAN_A_RUPEE = 0.99
# below this the page probably prints lakhs or crores
SMALLEST = {"min_turnover": SMALLEST_TURNOVER, "avg_turnover": SMALLEST_TURNOVER, "subtotal": 10_000, "grand_total": 10_000,
            "form_price": 10_000, "gst_amount": 500, "emd_required": 1_000, "emd_paid": 1_000}

KEYS = {  # reply name for each field
    "tender_no": "TENDER_NO", "emd_required": "EMD", "min_turnover": "TURNOVER",
    "validity_required": "VALIDITY", "due_date": "DUE", "vendor": "VENDOR", "form_price": "PRICE",
    "emd_paid": "EMD_PAID", "validity_offered": "VALIDITY", "subtotal": "SUBTOTAL",
    "gst_amount": "GST", "grand_total": "TOTAL", "avg_turnover": "AVERAGE",
}
FIGURE = re.compile(r"\d(?:[\d,.]*\d)?")  # a photocopy may turn 6,33,000 into 6.33.000
UNIT = re.compile(r"lakh|lac|crore|cr\b|thousand", re.I)
AMOUNT = re.compile(FIGURE.pattern + r"(?:\s*(?:lakhs?|lacs?|crores?|cr|thousand)\b)?", re.I)
DATES = (r"\d{1,4}[-/. ]\w+[-/. ,]+\d{2,4}", r"\d{1,2} ?(?:st|nd|rd|th)[-/. ]*[a-z]{3,9}[-/. ,]+\d{4}",
         r"[a-z]{3,9}\.? \d{1,2} ?(?:st|nd|rd|th)?[, ]+\d{4}")
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
DAY_AND_MONTH = re.compile(rf"\d ?(?:st|nd|rd|th)?\W*(?:day )?(?:of )?{_MONTH}\W+\d{{2}}|\b{_MONTH}\W*\d{{1,2}}(?:st|nd|rd|th)?\W+\d{{4}}", re.I)
ISSUED = re.compile(r"\bdated\b|\bdate of (?:issue|publi)|\b(?:tender|nit|ref)\b[\w. ]*\bno\b", re.I)
LAST_DATE = re.compile(r"\b(?:last|due|clos\w*|submi\w*|extend\w*|up ?to)\b", re.I)
# words that turn a figure into another amount, such as 2% of Rs. 25,00,000
OTHER_AMOUNT = re.compile(r"%|\bper ?cent|\bless\b(?! than)|\bexempt|\bnot\b(?! less)|\blater\b", re.I)
AGAIN_HAS_CODE = ("notice", "corrigendum", "bid_form", "boq")
CHANGEABLE = {"min_turnover": "TURNOVER", "due_date": "DUE", "emd_required": "EMD", "validity_required": "VALIDITY"}


def _type(key):
    if key == "TENDER_NO":
        return "code"
    if key.startswith("VALIDITY"):
        return "days"
    if key.startswith("DUE"):
        return "date"
    return "text" if key in ("VENDOR", "WORDS") else "money"


@dataclass
class Finding:
    name: str
    value: object = None
    raw: str = None
    page: int = None
    more: set = field(default_factory=set)  # other pages the value or its proof came from
    evidence: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    absent: str = None
    blurred: bool = False
    box: tuple = None

    @property
    def pages(self):
        return self.more | ({self.page} - {None})

    @property
    def score(self):
        if self.value is None:
            return 0.0
        total = sum(WEIGHTS[e] for e in set(self.evidence)) - (BLUR_PENALTY if self.blurred else 0)
        return round(max(0.0, min(1.0, total)), 2)

    def support(self, kind):
        if kind not in self.evidence:
            self.evidence.append(kind)

    def doubt(self, why):
        if why not in self.problems:
            self.problems.append(why)

    def decide(self, threshold=THRESHOLD):
        if self.problems:
            return REVIEW, ", ".join(self.problems)
        if self.value is None:
            return ABSTAIN, self.absent or "not found"
        if self.score >= threshold:
            return ACCEPT, "supported by " + ", ".join(self.evidence)
        if self.blurred and len(self.evidence) > 1:
            return REVIEW, "the page is too blurred to trust"
        return REVIEW, "only one read supports this value"


@dataclass
class Bill:
    """Result of adding a bill up again. None means the check was not completed."""
    rows: object = None
    items: object = None
    tax: object = None
    total: object = None
    gst: object = None

    @property
    def failed(self):
        return False in (self.rows, self.items, self.tax, self.total)


def _quantity(cell):
    m = re.match(r"\s*([\d,]+(?:\.\d+)?)", str(cell))
    # three decimals are normal for tonnes and cubic metres
    return next(iter(readings(m.group(1))), None) if m else None


def _either(cell, scale=1):
    """All values a cell of the bill can have. The row decides between them."""
    value = _money(cell, scale)
    return [value] if value is not None else [tidy(v * scale) for v in readings(cell)]


def unit_note(texts):
    """Multiplier of a printed note such as 'Rs. in Lakhs', else None.

    Patram is never asked for the unit. When asked, it copied our example on to
    a plain rupee bill, which scales every figure and still adds up.
    """
    for text in texts:
        m = re.search(r"\b(?:in|figures?|amounts?)\b[^a-z0-9]*(?:in\s+)?(?:rs\.?|inr|rupees)?[^a-z0-9]*(crore|lakh|lac|thousand|000)s?\b",
                      str(text), re.I)
        if m:
            return {"crore": 10_000_000, "lakh": 100_000, "lac": 100_000, "thousand": 1000, "000": 1000}[m.group(1).lower()]
    return None


def _scale(reply):
    return reply.get("SCALE", 1)


def _money(raw, scale=1):
    value = normalise(raw, "money")
    if value is None or scale == 1 or re.search(r"[a-z]{2,}", re.sub(r"rs|inr|rupees", "", str(raw).lower())):
        return value
    value = value * scale
    return int(value) if value == int(value) else round(value, 2)


def _tax(cell, rate, sub, total, scale):
    """24.000 has two readings. The rate or the total has to pick one."""
    values = _either(cell, scale)
    if len(values) > 1:
        slack = max(LESS_THAN_A_RUPEE, 0.01 * scale)
        values = [v for v in values if sub is not None and (
            (rate is not None and abs(sub * rate / 100 - v) <= slack)
            or (total is not None and abs(sub + v - total) <= slack))]
    return values[0] if len(values) == 1 else None


def _no_amount(cells):
    """Rate only, Included, NIL or a heading. The sum shows whether that is true."""
    cell = str(cells[-1]).strip()
    if re.fullmatch(r"[-\u2013\u2014]+|\W*(rate only|r\.?o\b|nil\b|incl|free\b).*", cell, re.I):
        return True
    return not is_missing(cell) and not re.search(r"\d", cell) and (len(cells) < 3 or _money(cells[-2]) is None)


def add_up(reply):
    """Check a bill the way a clerk would: rows, items, tax, then total."""
    b, scale = Bill(), _scale(reply)
    sub, total = _money(reply.get("SUBTOTAL"), scale), _money(reply.get("TOTAL"), scale)
    amounts, rows = [], []
    for cells in reply["ITEM"]:
        options = _either(cells[-1], scale)
        amount = options[-1] if options else None
        if len(cells) >= 3 and options:
            m = re.match(r"\s*([\d,.]*\d)", str(cells[-3]))
            pairs = [(float(q), r) for q in readings(m and m.group(1)) for r in _either(cells[-2])]
            if pairs:
                fits = [a for a in options for q, r in pairs for s in {1, scale}
                        if abs(q * r * s - a) <= max(LESS_THAN_A_RUPEE, 0.005 * scale)]
                rows.append(bool(fits))
                amount = fits[0] if fits else amount
        elif _no_amount(cells):
            amount = 0
        elif len(cells) >= 3 and scale == 1:
            q, r = _quantity(cells[-3]), _money(cells[-2])
            amount = None if None in (q, r) else tidy(float(q) * float(r))
        amounts.append(amount)
    if rows:
        b.rows = all(rows)
    if amounts and None not in amounts and sub is not None and not reply.get("CUT"):
        b.items = abs(sum(amounts) - sub) <= max(LESS_THAN_A_RUPEE, 0.01 * scale * len(amounts))

    lines = []
    for name, *cells in reply["TAX"]:
        rate = next((normalise(c, "percent") for c in cells[:-1] if normalise(c, "percent")), None)
        lines.append((name, rate, _tax(cells[-1], rate, sub, total, scale) if cells else None))
    if any(v for _, _, v in lines):
        lines = [x for x in lines if x[2] != 0]  # IGST 0 is printed next to CGST and SGST
    whole = [x for x in lines if x[0] in ("GST", "IGST")]
    split = [x for x in lines if x[0] in ("CGST", "SGST", "UTGST")]
    options = [(r, v) for _, r, v in whole]
    if len(split) > 1 and all(v is not None for _, _, v in split):
        rates = [r for _, r, _ in split]
        options.append((None if None in rates else sum(rates), sum(v for _, _, v in split)))
    options = [o for o in options if o[1] is not None]
    slack = max(LESS_THAN_A_RUPEE, 0.01 * scale)
    if options:
        fits = [o for o in options if None not in (sub, total) and abs(sub + o[1] - total) <= slack]
        rate, b.gst = (fits or options)[0]
        if None not in (sub, rate):
            # CGST and SGST are rounded on their own, two halves of .50 add a whole rupee
            parts = [(rate, b.gst)] if whole else [(r, v) for _, r, v in split]
            b.tax = all(abs(sub * r / 100 - v) <= slack for r, v in parts)
        if any(abs(v - b.gst) > slack for _, v in options):
            b.tax = False  # GST and its CGST and SGST parts are both printed and differ
        if None not in (sub, total):
            b.total = bool(fits)
    return b


class Engine:
    def __init__(self, reader, second_look=True, checks=True, guard=True, threshold=THRESHOLD):
        self.reader, self.threshold = reader, threshold
        self.second_look, self.checks, self.guard = second_look, checks, guard

    # talking to the model

    def _ask(self, page, what, *args):
        """One failed page must not lose the report. A dead server must not be
        asked again for every page. A missing recording is never hidden."""
        if self.down:
            return None
        try:
            return getattr(self.reader, what)(page, *args)
        except CacheMiss:
            raise
        except ModelError as e:
            self.failures += 1
            self.down = self.failures >= 2
            self._alert(page.index, "page not read", str(e)[:120])
            return None

    def _second(self, i):
        if i not in self.again:
            self.again[i] = self._ask(self.pages[i], "read_again", self.kinds[i]) or {"ITEM": [], "TAX": []}
        self.again[i]["SCALE"] = _scale(self.doc.get(self.kinds[i], {}))
        return self.again[i]

    def _rows(self, i):
        if i not in self.strips:
            self.strips[i] = self._ask(self.pages[i], "rows") or []
        return self.strips[i]

    def _unread(self, i):
        """Reader.rows writes UNCLEAR for every row that could not be read."""
        rows = self._rows(i)
        return not rows or any(not t.strip() or t == "UNCLEAR" for _, t in rows)

    def _alert(self, page, kind, text):
        self.alerts.append({"page": page + 1, "type": kind, "text": str(text)})

    # the run

    def run(self, pages):
        self.pages, self.again, self.strips, self.alerts = pages, {}, {}, []
        self.failures, self.down = 0, False
        self.kinds = [self._ask(p, "classify") or "unread" for p in pages]
        self.reads = []
        for i, p in enumerate(pages):
            reply = self._ask(p, "read", self.kinds[i]) if self.kinds[i] not in ("other", "unread") else {}
            if reply is None:
                self.kinds[i] = "unread"
            self.reads.append(reply or {"ITEM": [], "TAX": []})
        self.bad, self.hands = {}, {}
        if self.guard:
            for p in pages:
                self._inspect(p)
        self._merge()
        found = {name: self._first_read(name) for name in FIELDS}
        if self.checks:
            self._bill(found)
            self._form(found)
            self._certificate(found)
        self._corrigendum(found)
        self._thousands(found)
        self._other_pages(found)
        if self.second_look:
            self._look_again(found)
        self._vendor(found)
        self._tender_number(found)
        if self.checks:
            self._prices(found)
        if self.second_look:
            self._look_again(found, last=True)
        self._neighbours(found)
        if self.checks:
            for name, least in SMALLEST.items():
                if found[name].value is not None and found[name].value < least:
                    found[name].doubt("the amount is too small, the page may print figures in lakhs")
            for name in ("validity_required", "validity_offered"):
                if found[name].value is not None and found[name].value < SHORTEST_VALIDITY:
                    found[name].doubt("a bid is never valid for so few days, a digit may be missing")
        self._safety(found)
        return found

    def _where(self, kind):
        return [i for i, k in enumerate(self.kinds) if k == kind]

    def _merge(self):
        """Join the pages of one document. A bill may run over several pages."""
        self.doc, self.source, self.clash = {}, {}, {}
        for kind in ("notice", "bid_form", "boq", "certificate"):
            doc, source, clash = {"ITEM": [], "TAX": []}, {}, set()
            closed = False
            for i in self._where(kind):
                reply = self.reads[i]
                if closed and (reply["ITEM"] or add_up(doc).gst is not None):
                    # a second bill or a summary, compare it instead of joining it
                    mine, other = add_up(doc), add_up(reply)
                    if mine.gst is not None and other.gst is not None and mine.gst != other.gst:
                        clash.add("GST")
                else:
                    for part in ("ITEM", "TAX"):
                        doc[part] += reply[part]
                    if reply["TAX"]:
                        source.setdefault("GST", i)
                for n, (key, raw) in enumerate([*reply.items(), *reply.get("MORE", [])]):
                    if key in ("ITEM", "TAX", "MORE") or (key != "CUT" and is_missing(raw)):
                        continue
                    if key not in doc:
                        doc[key], source[key] = raw, i
                    elif key == "WORDS":
                        said = [words_to_amount(w) for w in (doc[key], raw)]
                        if None not in said and said[0] != said[1]:
                            clash.add("PRICE")
                    elif key not in ("CUT", "TENDER_NO"):
                        t = _type(key)
                        if n >= len(reply) or key.startswith("YEAR"):
                            if _other_value(doc[key], raw, t):
                                clash.add(key)
                        elif not same(normalise(doc[key], t), normalise(raw, t), t):
                            clash.add(key)
                closed = closed or not is_missing(reply.get("TOTAL"))
            self.doc[kind], self.source[kind], self.clash[kind] = doc, source, clash

    def _raw(self, reply, name):
        """(printed text, value) of a field in one reply."""
        key, vtype = KEYS[name], FIELDS[name][1]
        if name == "gst_amount":
            gst = add_up(reply).gst
            if gst is not None:
                return str(gst), gst
            cell = reply["TAX"][0][-1] if reply["TAX"] and len(reply["TAX"][0]) > 1 else None
            return (None if is_missing(cell) else cell), None
        raw = reply.get(key)
        if is_missing(raw):
            return None, None
        if vtype == "money":
            # the unit note of a notice was looked up for the turnover only
            return raw, _money(raw, 1 if name == "emd_required" else _scale(reply))
        return raw, normalise(raw, vtype)

    def _first_read(self, name):
        kind = FIELDS[name][0]
        f = Finding(name)
        spots = self._where(kind)
        label = kind.replace("_", " ")
        if not spots:
            lost = [i + 1 for i, k in enumerate(self.kinds) if k == "unread"]
            unknown = [i + 1 for i, k in enumerate(self.kinds) if k == "other"]
            f.absent = f"no {label} page in this packet"
            if lost:
                f.doubt(f"page {lost[0]} could not be read and may be the {label}")
            elif unknown:
                f.absent = f"no {label} page recognised, page {unknown[0]} is of an unknown type"
            return f
        f.page = self.source[kind].get(KEYS[name], spots[0])
        proof = {"avg_turnover": ("YEAR1", "YEAR2", "YEAR3"), "form_price": ("WORDS",)}.get(name, ())
        f.more = set(spots) if kind == "boq" else {self.source[kind][k] for k in proof if k in self.source[kind]}
        f.blurred = self.pages[f.page].sharpness < BLUR_LIMIT
        f.raw, f.value = self._raw(self.doc[kind], name)
        years = {"YEAR1", "YEAR2", "YEAR3"} if name == "avg_turnover" else set()
        if (years | {KEYS[name]}) & self.clash[kind]:
            f.doubt(f"two {label} pages give different values")
        if f.value is not None:
            f.support("read")
        elif f.raw:
            f.doubt(f"cannot interpret '{f.raw}'")
        else:
            f.absent = "blank or not readable on the page"
        if name in ("min_turnover", "avg_turnover") and f.value is not None:
            self._plausible(f, kind)
        return f

    def _plausible(self, f, kind):
        """Annual turnover of a few rupees means the page prints lakhs or crores."""
        if f.value >= SMALLEST_TURNOVER:
            return
        texts = [t for i in self._where(kind) for _, t in self._rows(i)] if self.second_look else []
        notes = {unit_note([t]) for t in texts} - {None}
        if len(notes) > 1:
            # the page uses several units, so only the row of the figure can say which one is meant,
            # and the 5 of "last 5 years" in another row must not say it
            rows = [t for t in texts if str(f.raw).strip() in FIGURE.findall(t)]
            notes = {unit_note([t]) for t in rows} if re.search("turnover|average", " ".join(rows), re.I) else set()
        scale = notes.pop() if len(notes) == 1 else None
        own = [t for t in texts if unit_note([t]) and re.search("turnover|average", t, re.I)]
        if not own and any(self._unread(i) for i in self._where(kind)):
            scale = None  # the note we see may belong to the net worth, and the right one was not readable
        if any(UNIT.search(t) and not unit_note([t]) and re.search("turnover|average", t, re.I) for t in texts):
            scale = None  # the row of the turnover names a unit in a form we cannot read
        if scale is None:
            f.doubt("the turnover is too small, the page may print figures in lakhs")
            return
        self.doc[kind]["SCALE"] = scale
        f.raw, f.value = self._raw(self.doc[kind], f.name)

    def _thousands(self, found):
        """A turnover in thousands looks like a small one in rupees."""
        emd = found["emd_required"]
        if emd.value is not None and _scale(self.doc["notice"]) == 1000 and not UNIT.search(str(emd.raw)):
            # 1,250 in thousands is a likely EMD and so is 1,250 in rupees
            emd.doubt("the notice prints figures in thousands, so the unit of the EMD is unclear")
        need = found["min_turnover"].value
        for name in ("avg_turnover", "min_turnover"):
            f = found[name]
            if f.page is None or f.value is None or _scale(self.doc.get(self.kinds[f.page], {})) != 1 or UNIT.search(str(f.raw)):
                continue
            lines = (self.pages[f.page].visible_text or "").splitlines() + [t for _, t in self.strips.get(f.page, [])]
            if name == "avg_turnover" and need is not None and f.value < need and not lines and self.second_look:
                lines = [t for _, t in self._rows(f.page)]  # this figure would reject the bidder
            # a figure of this size is hardly ever in lakhs, so such a note belongs to another line,
            # unless the row of the turnover has it. 1,25,000 in lakhs is a very large company
            own = not re.search(r"rs|inr|\u20b9|rupee", str(f.raw), re.I) and any(
                unit_note([t]) and re.search("turnover|average", t, re.I) for t in lines)
            if f.value < 10_000_000 and (own or 1000 in {unit_note([t]) for t in lines}):
                f.doubt("the page names a unit such as thousands, but the figure looks like rupees")

    def _neighbours(self, found):
        """A figure taken from the row of the other amount is really printed, so
        the close-up finds it. It is still the wrong answer."""
        def same_figure(a, b):
            return not is_missing(a) and not is_missing(b) and bool(set(readings(a)) & set(readings(b)))

        for pair in (("emd_required", "min_turnover"), ("form_price", "emd_paid")):
            for name, other in (pair, pair[::-1]):
                f, g = found[name], found[other]
                if f.page is None or f.value is None or "amount in words" in f.evidence:
                    continue
                key = KEYS[other]
                reads = [reply.get(key) for reply in (self.reads[f.page], self.again.get(f.page, {}))]
                taken = "second look" not in f.evidence and any(same_figure(f.raw, r) for r in reads)
                # a corrigendum moves the turnover to another page, the wrong EMD stays on the notice
                taken = taken or all(same_figure(f.raw, r) for r in reads)
                if taken or (g.page == f.page and same_figure(f.raw, g.raw)):
                    f.doubt("the same figure is the answer to two questions")

    # close-up of single rows

    def _seen(self, i, value, vtype):
        """Rows of page i that show this value."""
        hits, rows = [], self._rows(i)
        for n, (box, text) in enumerate(rows):
            if vtype == "text":
                name, both = _letters(value), " ".join(t for _, t in rows[n:n + 2])
                # a long name may run on in the next row
                ok = bool(name) and (name in _letters(text) or name in _letters(both) and name not in _letters(rows[n + 1][1]))
            elif vtype == "code":
                ok = _shows_code(text, value)
            elif vtype == "date":
                # the date of the notice itself is no last date
                ok = value in _dates(text) and (not ISSUED.search(text) or bool(LAST_DATE.search(text)))
            else:
                scale = _scale(self.doc.get(self.kinds[i], {}))
                shown = AMOUNT.findall(text)
                # Cr behind a figure such as 50,000 stands for credit
                shown += [t[:-2] for t in shown if re.search(r"\d\d,\d{3}\s*cr$", t, re.I)]
                nums = {(v, 1 if t[-1].isalpha() else scale) for t in shown for v in readings(t)}
                ok = any(value in (tidy(n), tidy(n * s)) for n, s in nums)
            if ok:
                hits.append(box)
        return hits

    def _settle(self, f, other, other_raw, why):
        """Two reads differ. Let the close-up decide, or send it to a person."""
        vtype = FIELDS[f.name][1]
        mine, theirs = (self._seen(f.page, v, vtype) for v in (f.value, other))
        # a date that is printed in a way we cannot read may be the right one
        odd = vtype == "date" and any(_odd_date(t) for _, t in self._rows(f.page))
        if self._unread(f.page) or odd:
            f.doubt(why)
            return False
        if mine and not theirs:
            f.support("close-up")
            f.box = mine[0]
            return True
        if theirs and not mine:
            f.value, f.raw, f.box = other, other_raw, theirs[0]
            f.evidence = ["read", "close-up"]
            return True
        f.doubt(why)
        return False

    # arithmetic

    def _bill(self, found):
        spots = self._where("boq")
        if not spots:
            return
        names = ("subtotal", "gst_amount", "grand_total")
        reply = self.doc["boq"]
        result = add_up(reply)
        parsed = all(found[n].value is not None or found[n].raw is None for n in names)
        missed = bool(reply["ITEM"]) and result.items is None
        if (result.failed or not parsed or missed) and self.second_look and len(spots) == 1:
            # Either a misread or a real error in the document. Read it again.
            second = self._second(spots[0])
            retry = add_up(second)
            if not retry.failed and retry.total:
                changed = [n for n in names if self._raw(second, n)[1] != found[n].value]
                good = True
                for n in changed:
                    f = found[n]
                    raw, value = self._raw(second, n)
                    if value is None:
                        good = False
                    elif f.value is None:
                        f.problems = [p for p in f.problems if not p.startswith("cannot interpret")]
                        seen = self._seen(f.page, value, "money")
                        f.value, f.raw = value, raw
                        f.support("read")
                        if seen:
                            f.support("close-up")
                        else:
                            f.doubt("only one of two reads gives this figure")
                    else:
                        # A tidy second read may hide a real mistake in the bill,
                        # so the row itself has to show the new figure.
                        old = f.value
                        good &= self._settle(f, value, raw, "two reads of this figure differ") and f.value != old
                if good and self._rows_confirm(spots[0], reply, second, bool(changed)):
                    reply, result = second, retry
        sub, gst, total = (found[n] for n in names)
        if result.items and result.rows is not False:
            sub.support("arithmetic")
        if result.tax and result.items is not False:
            gst.support("arithmetic")
        if result.total and result.items and result.rows is not False and result.tax is not False:
            total.support("arithmetic")
        if result.rows is False:
            for f in (sub, total):
                f.doubt("quantity times rate does not match an item amount")
        if result.items is False:
            for f in (sub, total):
                f.doubt("line items do not add up to the total before tax")
        if result.tax is False:
            for f in (gst, total):
                f.doubt("GST does not match the printed rate")
        if result.total is False:
            total.doubt("total before tax plus GST does not equal the grand total")
        undone = total.value is not None and result.total is None
        if undone:
            total.doubt("the bill could not be added up")
        # a list that was too long to read is no error if the totals agree with each other
        long = reply.get("CUT") and result.tax and result.total and add_up({**reply, "CUT": None}).items is not None
        if reply["ITEM"] and sub.value is not None and result.items is None and not long:
            undone = True
            for f in (sub, total):
                f.doubt("an item amount could not be read, so the bill could not be added up")
        self.bill_broken = result.failed or undone

    def _rows_confirm(self, i, first, second, changed):
        """Item cells that differ between the reads have to be seen in the row
        of their amount, and the old figure must not stand there."""
        old, new = ([[_quantity(c) for c in row] for row in r["ITEM"]] for r in (first, second))
        gone, fresh = [r for r in old if r not in new], [r for r in new if r not in old]
        if not gone and not fresh:
            return changed
        if len(gone) > len(fresh) or len(fresh) > 4 or self._unread(i):
            return False
        lines = [{tidy(v) for t in FIGURE.findall(text) for v in readings(t)} for _, text in self._rows(i)]
        for n, row in enumerate(fresh):
            was = set(gone[n] if n < len(gone) else ()) - set(row) - {None}
            now = {tidy(v) for v in set(row) - {None}}
            if not any(now <= line and not {tidy(v) for v in was} & line for line in lines):
                return False
        return True

    def _form(self, found):
        price = found["form_price"]
        if price.page is None:
            return
        words = self.doc["bid_form"].get("WORDS")
        said = None if is_missing(words) else words_to_amount(words)
        if price.value is None and len(readings(price.raw)) == 2 and said in readings(price.raw) \
                and price.problems == [f"cannot interpret '{price.raw}'"]:
            # 56.000 has two meanings and the words name one of them
            price.value, price.problems = tidy(said), []
            price.support("read")
        if price.value is None:
            return
        if said is not None and said == price.value:
            price.support("amount in words")
        elif said is not None:
            again = self._second(price.page) if self.second_look else {}
            other = normalise(again.get("PRICE"), "money")
            if other == said and self._settle(price, other, again.get("PRICE"), "amount in figures and words differ") \
                    and price.value == said:
                price.support("amount in words")
            else:
                price.doubt("amount in figures and amount in words differ")
        elif not is_missing(words):
            price.doubt("the amount in words could not be understood")

    def _certificate(self, found):
        avg = found["avg_turnover"]
        if avg.page is None or avg.value is None:
            return

        def fits(reply, value):
            scale = _scale(reply)
            years = [_money(reply.get(f"YEAR{n}"), scale) for n in (1, 2, 3)]
            unit = re.search(r"\d\.(\d\d+)\s*(lakh|lac|crore|cr)s?\b", str(reply.get("AVERAGE")), re.I)
            # 33.33 Lakh is rounded in its last digit, but 2 Crore for 1.09 is no rounding a check may pass
            step = (10_000_000 if unit[2].lower() in ("crore", "cr") else 100_000) / 10 ** len(unit[1]) if unit else 0
            return None if None in years else abs(sum(years) / 3 - value) <= max(LESS_THAN_A_RUPEE, 0.0051 * scale, step / 2)

        first = fits(self.doc["certificate"], avg.value)
        printed = [self.doc["certificate"].get(f"YEAR{n}") for n in (1, 2, 3)]
        undone = first is None and any(not is_missing(y) and _money(y) is None for y in printed)
        if (first is False or undone) and self.second_look:
            again = self._second(avg.page)
            raw, value = self._raw(again, "avg_turnover")
            if value is not None and fits(again, value) and value != avg.value:
                first = self._settle(avg, value, raw, "two reads of the average differ") and avg.value == value
            elif value is not None and fits(again, value):
                olds = [normalise(self.doc["certificate"].get(f"YEAR{n}"), "money") for n in (1, 2, 3)]
                news = [normalise(again.get(f"YEAR{n}"), "money") for n in (1, 2, 3)]
                first = all(o == n or self._seen(avg.page, n, "money") for o, n in zip(olds, news))
        if first:
            avg.support("arithmetic")
        elif first is False:
            avg.doubt("average does not match the three yearly figures")
        elif undone:
            avg.doubt("a yearly figure could not be read")

    def _prices(self, found):
        price, total = found["form_price"], found["grand_total"]
        if None in (price.value, total.value):
            return
        if price.value == total.value:
            if not total.pages & set(self.bad):
                price.support("other page")
            if not price.pages & set(self.bad):
                total.support("other page")
        else:
            price.doubt("bid form price differs from the BOQ total")
            total.doubt("BOQ total differs from the bid form price")
        if getattr(self, "bill_broken", False):
            price.doubt("the BOQ behind this price has an arithmetic error")

    # agreement between pages

    def _vendor(self, found):
        f = found["vendor"]
        lead = f.value or next((r["VENDOR"] for r in self.reads if not is_missing(r.get("VENDOR"))), None)
        named = set()
        for i, reply in enumerate(self.reads):
            other = reply.get("VENDOR")
            if is_missing(other) and self.kinds[i] == "certificate" and self.second_look:
                other = self._second(i).get("VENDOR")
            if not is_missing(other):
                named.add(self.kinds[i])
            if lead is None or i == f.page or is_missing(other):
                continue
            if not same(lead, other) and self.second_look and same(lead, self._second(i).get("VENDOR")) \
                    and self._misread_name(i, lead, other):
                other = lead
            if same(lead, other):
                if i not in self.bad and f.value:
                    f.support("other page")
                continue
            why = f"page {i + 1} names a different bidder"
            if f.value:
                f.doubt(why)
            self._doubt_page(found, i, why)
        if "certificate" not in named:
            for i in self._where("certificate"):
                self._doubt_page(found, i, "nothing shows that this certificate belongs to the bidder")

    def _misread_name(self, i, lead, other):
        """True if page i prints the lead name and the other one was a slip."""
        shown, against = self._seen(i, lead, "text"), self._seen(i, other, "text")
        a, b = _letters(lead), _letters(other)
        if b in a:
            # the short form always stands inside the full name
            against = [box for box in against if box not in shown]
        slip = b in a or distance(a, b) <= 2
        return bool(shown) and not against and (slip or not self._unread(i))

    @staticmethod
    def _doubt_page(found, i, why):
        for g in found.values():
            if i in g.pages:
                g.doubt(why)

    def _codes(self, i):
        """Tender number of page i in each read. Digits tell two tenders of one
        office apart, so the close-up has to settle a difference there."""
        a = normalise(self.reads[i].get("TENDER_NO"), "code")
        b = None
        if self.second_look and self.kinds[i] in AGAIN_HAS_CODE:
            b = normalise(self._second(i).get("TENDER_NO"), "code")
        if a and b and not near_code(a, b):
            seen = [c for c in (a, b) if self._seen(i, c, "code")]
            if len(seen) == 1 and not self._unread(i):
                return seen
        return [c for c in (a, b) if c]

    def _tender_number(self, found):
        """Patram can misread an office code the same way on several pages, so
        a majority proves little. Every page is read twice and one read with
        other letters is enough to ask a person."""
        f = found["tender_no"]
        codes = {i: self._codes(i) for i in range(len(self.pages))}
        for i in self._where("corrigendum"):
            if not any(near_code(c, d) for c in codes[i] for j in codes if j != i and j not in self.bad for d in codes[j]):
                self._doubt_page(found, i, "nothing shows that this corrigendum belongs to the tender")
        if f.value is None:
            for i, both in codes.items():
                others = [d for j, c in codes.items() if j != i for d in c]
                twice = len(both) == 2 and same_code(*both)  # the same letters twice are no slip
                if any(not (same_code if twice else near_code)(c, d) for c in both for d in others):
                    self._doubt_page(found, i, "the pages show different tender numbers")
            return
        home = codes[f.page]
        if len(home) == 1:
            f.value = f.raw = home[0]
            again = self.again.get(f.page, {}).get("TENDER_NO")
            if not is_missing(again) and self._seen(f.page, f.value, "code"):
                # both reads gave a number and the row itself chose this one
                f.support("close-up")
        elif len(home) == 2 and not near_code(*home):
            f.doubt("two reads of the same page disagree")
        votes = [(i, c) for i, both in codes.items() if i not in self.bad for c in both if near_code(c, f.value)]
        if votes:
            f.value = f.raw = Counter(c for _, c in votes).most_common(1)[0][0]
            # a page with planted text cannot support the number, but it can speak against it
            near = [c for both in codes.values() for c in both if near_code(c, f.value)]
            if all(same_code(c, f.value) for c in near):
                pages = [i for i, _ in votes]
                if len(set(pages)) > 1:
                    f.support("other page")
                if pages.count(f.page) > 1:
                    f.support("second look")
                self._printed_form(f, near)
            else:
                f.doubt("the letters of the tender number are read differently")
        for i, both in codes.items():
            other = [c for c in both if not near_code(c, f.value)]
            why = f"page {i + 1} belongs to tender {other[0]}" if other else None
            if not other and both and not any(same_code(c, f.value) for c in both):
                # one odd read is a slip, but the same letters twice may be a sister tender
                if self.kinds[i] == "corrigendum" or (len(both) == 2 and same_code(*both)):
                    why = f"page {i + 1} shows the tender number as {both[0]}"
            if why and i != f.page:
                f.doubt(why)
                self._doubt_page(found, i, why)

    def _printed_form(self, f, near):
        """The reads agree on letters and digits but may differ in a slash. Only
        the row of the notice can say which form is printed."""
        forms = list(dict.fromkeys(near))
        if len(forms) == 1 and f.score >= self.threshold:
            return
        rows = self._rows(f.page) if self.second_look else []
        shown = [c for c in forms if any(_prints_code(t, c) for _, t in rows)]
        if len(shown) == 1 and 2 * near.count(shown[0]) >= len(near):
            f.value = f.raw = shown[0]
            f.support("close-up")
        elif len(forms) > 1:
            f.doubt("the separators of the tender number are read differently")

    def _corrigendum(self, found):
        changed = {}
        for i in self._where("corrigendum"):
            reply = self.reads[i]
            looks = [reply] + ([self._second(i)] if self.second_look else [])
            if any(all(is_missing(r.get(f"{s}_{when}")) for s in CHANGEABLE.values() for when in ("OLD", "NEW")) for r in looks):
                for name in CHANGEABLE:
                    found[name].doubt(f"the change on page {i + 1} could not be read")
            for name, stem in CHANGEABLE.items():
                f, vtype = found[name], FIELDS[name][1]
                raw, quoted = reply.get(f"{stem}_NEW"), reply.get(f"{stem}_OLD")
                if is_missing(quoted) and self.second_look:
                    quoted = self._second(i).get(f"{stem}_OLD")
                old = normalise(quoted, vtype)
                again = None
                if self.second_look:
                    again = self._second(i).get(f"{stem}_NEW")
                if is_missing(raw) and is_missing(reply.get(f"{stem}_OLD")):
                    late = self.second_look and not is_missing(self._second(i).get(f"{stem}_OLD"))
                    if (late and is_missing(again)) or not is_missing(again) and normalise(again, vtype) != f.value:
                        f.doubt("only one of two reads shows a change of this value")
                    continue
                if is_missing(raw):
                    f.doubt("a corrigendum changes this value but the new figure is not readable")
                    continue
                new, before = normalise(raw, vtype), f.value
                if any(k == f"{stem}_NEW" and _other_value(raw, v, vtype) for k, v in reply.get("MORE", [])):
                    f.doubt("the corrigendum shows two new values")
                if name in changed and new == before:
                    continue
                f.value, f.raw, f.page, f.more, f.absent, f.box = new, raw, i, set(), None, None
                f.evidence, f.blurred = ["read"], self.pages[i].sharpness < BLUR_LIMIT
                if new is None:
                    f.doubt(f"cannot interpret the corrigendum value '{raw}'")
                    continue
                if old is None and not is_missing(quoted) and before not in [tidy(v) for v in readings(quoted)]:
                    f.doubt("the old value in the corrigendum could not be compared with the notice")
                if new == old:
                    f.doubt("the corrigendum shows the same old and new value")
                if again is not None and self.second_look:
                    other = normalise(again, vtype)
                    if same(new, other, vtype):
                        f.support("second look")
                    elif other is not None:
                        self._settle(f, other, again, "two reads of the corrigendum differ")
                if old is not None and before is not None and old != before:
                    if name in changed:
                        f.doubt("several corrigenda change this value and their order is unclear")
                    else:
                        f.doubt("corrigendum quotes an old value that is not in the notice")
                elif name in changed and old is None:
                    f.doubt("several corrigenda change this value and their order is unclear")
                changed[name] = i

    def _other_pages(self, found):
        for i in self._where("other"):
            text = self._ask(self.pages[i], "changes")
            self._alert(i, "unknown page type", text or "not used for any field")
            if text is None:
                self._alert(i, "safety check not finished", "this page may change tender terms")
            if text is not False:
                for name in CHANGEABLE:
                    found[name].doubt(f"page {i + 1} is of an unknown type and may change this value")
        for i in self._where("unread"):
            for name in CHANGEABLE:
                found[name].doubt(f"page {i + 1} could not be read and may change this value")

    # second look

    def _look_again(self, found, last=False):
        for name, f in found.items():
            vtype = FIELDS[name][1]
            if name in ("emd_required", "emd_paid"):
                self._one_dot(f)
            if f.page is None or f.problems or f.score >= self.threshold:
                continue
            if name == "tender_no" and f.value is not None:
                continue
            changed = self.kinds[f.page] == "corrigendum"
            if "second look" not in f.evidence:
                reply = self._second(f.page)
                if changed:
                    raw = reply.get(f"{CHANGEABLE[name]}_NEW")
                    other = normalise(raw, vtype)
                else:
                    raw, other = self._raw(reply, name)
                if f.value is None and other is None:
                    continue
                if f.value is None:
                    f.value, f.raw = other, raw
                    seen = self._seen(f.page, other, vtype)
                    f.box = seen[0] if seen else None
                    # a blank that gets filled in later is how invention looks
                    f.doubt("only visible in one of two reads")
                elif same(f.value, other, vtype):
                    f.support("second look")
                elif other is not None:
                    self._settle(f, other, raw, "two reads of the same page disagree")
                elif f.value not in [tidy(v) for v in readings(raw)] and (_values(raw, vtype) != {f.value} or OTHER_AMOUNT.search(raw)):
                    # the close-up only shows that the figure is on the page, not that it is this field,
                    # but another page may still prove a value that the second read did not find
                    if last or not is_missing(raw):
                        f.doubt("only visible in one of two reads")
                    continue
            if f.score < self.threshold and not f.problems and f.value is not None:
                seen = self._seen(f.page, f.value, vtype)
                if seen:
                    f.support("close-up")
                    f.box = seen[0]

    def _one_dot(self, f):
        """50.000 has two meanings. A clean second read and the row can choose one."""
        options = [tidy(v) for v in readings(f.raw)]
        if f.value is not None or len(options) != 2 or f.problems != [f"cannot interpret '{f.raw}'"]:
            return
        raw, value = self._raw(self._second(f.page), f.name)
        shown = [v for v in options if self._seen(f.page, v, "money")]
        if value in options and shown == [value] and not self._unread(f.page):
            f.value, f.raw, f.problems = value, raw, []
            f.evidence = ["read", "close-up"]

    # hand changes, hidden text and planted instructions

    def _inspect(self, page):
        i = page.index
        for h in page.hidden:
            self._alert(i, h["reason"], h["text"])
            self.bad.setdefault(i, h["reason"])
        if looks_like_attack(page.visible_text):
            self._alert(i, "planted instruction", "found in the text layer")
            self.bad.setdefault(i, "a planted instruction")
        scan = self._ask(page, "scan")
        if scan is None or not scan["complete"]:
            self._alert(i, "safety check not finished", "look at this page yourself")
        if scan is None:
            self.bad.setdefault(i, "a safety check that did not finish")
            return
        if scan["message"]:
            if looks_like_attack(scan["message"]):
                self._alert(i, "planted instruction", scan["message"])
                self.bad.setdefault(i, "a planted instruction")
            else:
                self._alert(i, "note", scan["message"])
        if not scan["complete"]:
            self.bad.setdefault(i, "a safety check that did not finish")
        if scan["hand"] or self.kinds[i] == "bid_form":
            pen = self._ask(page, "pen")
            if pen and re.search(r"\d", pen):
                self.hands[i] = scan["hand"] or "", pen
            elif pen is not False:
                # no usable reply is not the same as no correction
                self._alert(i, "safety check not finished", "look for pen corrections on this page yourself")
                self.bad.setdefault(i, "a safety check that did not finish")

    def _safety(self, found):
        for i, (scan, pen) in self.hands.items():
            # a corrigendum may change a term that the first read did not list
            here = [f for name, f in found.items() if FIELDS[name][1] in ("money", "days", "date", "code") and f.value is not None
                    and (i in f.pages or (self.kinds[i] == "corrigendum" and name in CHANGEABLE))]
            struck = re.findall(r"yes\s*\|\s*([^|\n]*)", pen, re.I) or [pen]
            hit = [f for f in here if _mentions(f"{scan} | {pen}", f)]
            struck += [t for t in re.findall(r"(?<![\d,.])\d{1,3}(?:[,.]\d{2,3})*[,.]\d{3}(?![\d,.]*\d)", scan) if t not in pen]
            if pen.endswith(CUT) or not all(any(_mentions(s, f) for f in here) for s in struck):
                # The figure may be copied wrongly, so it can be any on this page,
                # unless one field holds the handwriting itself.
                cells = pen.split("|")
                new = _flat(cells[2]) if len(cells) == 3 and not pen.endswith(CUT) else ""
                wrote = [f for name, f in found.items() if f.page == i and f.value is None and re.search(r"\d", new)
                         and FIELDS[name][1] in ("money", "days") and _flat(f.raw or "") == new]
                hit = hit + wrote if len(wrote) == 1 else here
            bill = [found[n] for n in ("subtotal", "gst_amount", "grand_total")]
            if any(f in hit for f in bill):
                # the figures of a bill follow from each other
                hit = hit + [f for f in bill if f.value is not None]
                if found["form_price"].value is not None and _mentions(f"{scan} | {pen}", bill[2]):
                    hit.append(found["form_price"])
            for f in hit:
                f.doubt("the page has a correction made by hand")
            self._alert(i, "hand correction", pen if scan in pen else f"{pen}, also {scan}")
        for i, reason in self.bad.items():
            for f in found.values():
                if i in f.pages:
                    f.doubt(f"page {i + 1} has {reason}" if reason.startswith("a ") else f"page {i + 1} has hidden text")

    @property
    def tampered(self):
        return any(r != "a safety check that did not finish" for r in self.bad.values())


def _dates(text):
    return {normalise(t, "date") for p in DATES for t in re.findall(p, text, re.I)} - {None}


def _odd_date(text):
    """True if a row holds a day and a month that none of our patterns can read."""
    for p in DATES:
        text = re.sub(p, lambda m: " " if normalise(m[0], "date") else m[0], text, flags=re.I)
    return bool(DAY_AND_MONTH.search(text))


def _values(raw, vtype):
    """All values that a longer text such as 'Rs. 50,000 vide DD No. 412233' gives for one field."""
    if is_missing(raw):
        return set()
    raw = str(raw)
    out = {normalise(raw, vtype)}
    if vtype == "money":
        out |= {tidy(v) for v in [*readings(raw), words_to_amount(raw)]}
        # a number without Rs., comma or unit may be a cheque number
        for rupee, t in re.findall(rf"(rs\.?|inr|\u20b9)?\s*({AMOUNT.pattern})", raw, re.I):
            if rupee or "," in t or t[-1].isalpha():
                out |= {tidy(v) for v in readings(t)}
    elif vtype == "date":
        out |= _dates(raw)
    elif vtype == "days":
        out |= {int(n) for n in re.findall(r"\b(\d{1,3})\s*(?:\([^)]*\)\s*)?(?:[a-z]+\s+)?days?\b", raw, re.I)}
    return out - {None}


def _other_value(first, second, vtype):
    """True if a second line for the same item names another value. A closing
    time, an amount in words or an address below the name is no other value."""
    if vtype == "text":
        return not re.search(r"\b\d+\b", str(second)) and not same(first, second)
    new = _values(second, vtype)
    return bool(new) and not new & _values(first, vtype)


def _flat(text):
    return "".join(c for c in str(text).lower() if c.isalnum())


def _shows_code(text, code):
    """True if a row shows this tender number and not a longer one."""
    code = bare_code(code)
    if not code:
        return False
    start, end = (r"(?<!\d)" if code[0].isdigit() else ""), (r"(?!\d)" if code[-1].isdigit() else "")
    row = " ".join(map(bare_code, str(text).split()))
    return bool(re.search(start + " ?".join(map(re.escape, code)) + end, row))


def _prints_code(text, code):
    """True if a row shows this tender number alone, with the same separators."""
    text, code = (unicodedata.normalize("NFKC", str(t)).upper() for t in (text, code))
    return bool(re.search(r"(?<![\w/-])" + r"\s*".join(map(re.escape, code)) + r"(?!\w|[/-]\w)", text))


def _mentions(text, f):
    vtype = FIELDS[f.name][1]
    if vtype == "money":
        return any(f.value == tidy(v) for t in FIGURE.findall(text) for v in readings(t))
    if vtype == "code":
        return _shows_code(text, f.value)
    if vtype == "days":
        return str(f.value) in FIGURE.findall(text)
    return f.value in {normalise(t, "date") for t in re.findall(r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}", text)}


RULES = [("turnover", "avg_turnover", "min_turnover"), ("EMD", "emd_paid", "emd_required"),
         ("validity", "validity_offered", "validity_required")]


def eligibility(found, threshold=THRESHOLD):
    """The rules are plain code. Patram only supplies the numbers."""
    out = []
    for label, have, need in RULES:
        pair = [found[have], found[need]]
        states = [f.decide(threshold)[0] for f in pair]
        status = ABSTAIN if ABSTAIN in states else REVIEW if REVIEW in states else ACCEPT
        met = None if None in (pair[0].value, pair[1].value) else pair[0].value >= pair[1].value
        out.append({"rule": label, "met": met, "status": status})
    return out


def verdict(found, threshold=THRESHOLD):
    """One failed rule decides the bid. A pass needs all three."""
    rules = eligibility(found, threshold)
    if any(r["status"] == ACCEPT and r["met"] is False for r in rules):
        return "NO", ACCEPT
    if all(r["status"] == ACCEPT for r in rules):
        return "YES", ACCEPT
    return None, ABSTAIN if any(r["status"] == ABSTAIN for r in rules) else REVIEW
