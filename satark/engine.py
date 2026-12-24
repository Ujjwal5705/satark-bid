"""Collects evidence for every field and turns it into a decision.

A value starts with the weight of one read. It earns trust when something
independent supports it: arithmetic, the amount in words, another page, or a
second look with a different prompt and crop. A contradiction is never averaged
away. It sends the field to a person whatever the score is.
"""

from dataclasses import dataclass, field

from satark.guard import looks_like_attack
from satark.money import words_to_amount
from satark.schema import FIELDS, is_missing, normalise, same

ACCEPT, REVIEW, ABSTAIN = "ACCEPT", "REVIEW", "ABSTAIN"

WEIGHTS = {"read": 0.40, "second look": 0.30, "arithmetic": 0.45, "amount in words": 0.35, "other page": 0.30}
BLUR_PENALTY = 0.10
BLUR_LIMIT = 60
THRESHOLD = 0.65

KEYS = {  # reply name for each field
    "tender_no": "TENDER_NO", "emd_required": "EMD", "min_turnover": "TURNOVER",
    "validity_required": "VALIDITY", "due_date": "DUE", "vendor": "VENDOR", "form_price": "PRICE",
    "emd_paid": "EMD_PAID", "validity_offered": "VALIDITY", "subtotal": "SUBTOTAL",
    "gst_amount": "GST", "grand_total": "TOTAL", "avg_turnover": "AVERAGE",
}


@dataclass
class Finding:
    name: str
    value: object = None
    raw: str = None
    page: int = None
    evidence: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    absent: str = None
    blurred: bool = False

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
        return REVIEW, "only one read supports this value"


def _pick(reply, name):
    raw = reply.get(KEYS[name])
    if name == "gst_amount" and isinstance(raw, list):
        raw = raw[-1] if len(raw) > 1 else None
    return raw


class Engine:
    def __init__(self, reader, second_look=True, checks=True, guard=True):
        self.reader = reader
        self.second_look, self.checks, self.guard = second_look, checks, guard

    def run(self, pages):
        self.pages = pages
        self.kinds = [self.reader.classify(p) for p in pages]
        self.reads = [self.reader.read(p, k) if k != "other" else {} for p, k in zip(pages, self.kinds)]
        self.again = {}
        self.alerts = []
        found = {name: self._first_read(name) for name in FIELDS}
        scans = [self.reader.scan(p) for p in pages] if self.guard else []
        if self.checks:
            self._bill(found)
            self._form(found)
            self._certificate(found)
            self._across_pages(found)
        self._corrigendum(found)
        if self.second_look:
            self._look_again(found)
        for page, scan in zip(pages, scans):
            self._safety(page, scan, found)
        return found

    def _where(self, kind):
        return [i for i, k in enumerate(self.kinds) if k == kind]

    def _second(self, i):
        if i not in self.again:
            self.again[i] = self.reader.read_again(self.pages[i], self.kinds[i])
        return self.again[i]

    def _first_read(self, name):
        kind, vtype, _ = FIELDS[name]
        f = Finding(name)
        spots = self._where(kind)
        if not spots:
            f.absent = f"no {kind.replace('_', ' ')} page in this packet"
            return f
        f.page = spots[0]
        f.blurred = self.pages[f.page].sharpness < BLUR_LIMIT
        if len(spots) > 1:
            values = {str(normalise(_pick(self.reads[i], name), vtype)) for i in spots}
            if len(values) > 1:
                f.doubt(f"{len(spots)} {kind.replace('_', ' ')} pages give different values")
        raw = _pick(self.reads[f.page], name)
        f.raw = None if is_missing(raw) else raw
        f.value = normalise(raw, vtype)
        if f.value is not None:
            f.support("read")
        elif f.raw:
            f.doubt(f"cannot interpret '{f.raw}'")
        else:
            f.absent = "blank or not readable on the page"
        return f

    # checks that need no further model call

    def _sum_bill(self, reply):
        """Return (items agree, gst agrees, total agrees). None means not checkable."""
        sub, total = normalise(reply.get("SUBTOTAL"), "money"), normalise(reply.get("TOTAL"), "money")
        gst = reply.get("GST") if isinstance(reply.get("GST"), list) else []
        rate = normalise(gst[0], "percent") if gst else None
        tax = normalise(gst[-1], "money") if len(gst) > 1 else None
        rows = [[normalise(c, "money") for c in row[-3:]] for row in reply["ITEM"]]
        whole = bool(rows) and all(len(r) == 3 and None not in r for r in rows)
        items = whole and all(abs(q * r - a) < 1 for q, r, a in rows)
        agree = items and abs(sum(r[2] for r in rows) - sub) < 1 if whole and sub is not None else None
        tax_ok = abs(sub * rate / 100 - tax) <= 1 if None not in (sub, rate, tax) else None
        total_ok = abs(sub + tax - total) <= 1 if None not in (sub, tax, total) else None
        return agree, tax_ok, total_ok

    def _bill(self, found):
        if not self._where("boq"):
            return
        i = found["grand_total"].page
        reply = self.reads[i]
        result = self._sum_bill(reply)
        if False in result and self.second_look:
            # A failed sum is either a misread or a real error in the document.
            # Reading the crop again tells the two apart.
            second = self._second(i)
            if self._sum_bill(second) == (True, True, True):
                reply, result = second, (True, True, True)
                for name in ("subtotal", "gst_amount", "grand_total"):
                    found[name].raw = _pick(second, name)
                    found[name].value = normalise(found[name].raw, "money")
                    found[name].support("read")
                    found[name].problems.clear()
        items, tax, total = result
        if items:
            found["subtotal"].support("arithmetic")
        if tax and items is not False:
            found["gst_amount"].support("arithmetic")
        if total and items is not False and tax is not False:
            found["grand_total"].support("arithmetic")
        if items is False:
            found["subtotal"].doubt("line items do not add up to the total before tax")
            found["grand_total"].doubt("line items do not add up")
        if tax is False:
            found["gst_amount"].doubt("GST does not match the printed rate")
            found["grand_total"].doubt("GST does not match the printed rate")
        if total is False:
            found["grand_total"].doubt("total before tax plus GST does not equal the grand total")

    def _form(self, found):
        price = found["form_price"]
        if price.page is None:
            return
        words = self.reads[price.page].get("WORDS")
        said = None if is_missing(words) else words_to_amount(words)
        if price.value is not None and said is not None:
            if said == price.value:
                price.support("amount in words")
            else:
                price.doubt("amount in figures and amount in words differ")

    def _certificate(self, found):
        avg = found["avg_turnover"]
        if avg.page is None:
            return
        reply = self.reads[avg.page]
        years = [normalise(reply.get(f"YEAR{n}"), "money") for n in (1, 2, 3)]
        if avg.value is not None and None not in years:
            if abs(sum(years) / 3 - avg.value) <= 1:
                avg.support("arithmetic")
            else:
                avg.doubt("average does not match the three yearly figures")

    def _across_pages(self, found):
        price, total = found["form_price"], found["grand_total"]
        if None not in (price.value, total.value):
            if price.value == total.value:
                price.support("other page")
                total.support("other page")
            else:
                price.doubt("bid form price differs from the BOQ total")
                total.doubt("BOQ total differs from the bid form price")
            if any("does not" in p or "do not" in p for p in total.problems):
                price.doubt("the BOQ behind this price has an arithmetic error")
        self._agree(found["vendor"], "VENDOR", "bidder name", found)
        self._agree(found["tender_no"], "TENDER_NO", "tender number", found)

    def _agree(self, f, key, label, found):
        if f.value is None:
            return
        for i, reply in enumerate(self.reads):
            other = reply.get(key)
            if i == f.page or is_missing(other):
                continue
            if same(f.value, other):
                f.support("other page")
                continue
            again = self._second(i).get(key) if self.second_look and key == "VENDOR" else None
            if again and same(f.value, again):
                f.support("other page")
                continue
            why = f"{label} on page {i + 1} is different"
            f.doubt(why)
            if self.kinds[i] == "certificate":
                found["avg_turnover"].doubt(why)

    def _corrigendum(self, found):
        for i in self._where("corrigendum"):
            reply = self.reads[i]
            for name, stem in (("min_turnover", "TURNOVER"), ("due_date", "DUE"), ("emd_required", "EMD")):
                f, vtype = found[name], FIELDS[name][1]
                raw = reply.get(f"{stem}_NEW")
                if is_missing(raw):
                    continue
                new, old = normalise(raw, vtype), normalise(reply.get(f"{stem}_OLD"), vtype)
                if new is None:
                    f.doubt(f"cannot interpret the corrigendum value '{raw}'")
                    continue
                before = f.value
                f.value, f.raw, f.page, f.absent = new, raw, i, None
                f.evidence = ["read"]
                f.blurred = self.pages[i].sharpness < BLUR_LIMIT
                if not same(found["tender_no"].value, reply.get("TENDER_NO")):
                    f.doubt("corrigendum refers to a different tender number")
                if old is not None and before is not None:
                    if old == before:
                        # it quotes the original correctly, so both pages were read well
                        f.support("other page")
                    else:
                        f.doubt("corrigendum quotes an old value that is not in the notice")

    def _look_again(self, found):
        for name, f in found.items():
            kind, vtype, _ = FIELDS[name]
            if f.page is None or f.problems or f.score >= THRESHOLD:
                continue
            key = KEYS[name]
            if self.kinds[f.page] == "corrigendum":
                key = {"min_turnover": "TURNOVER_NEW", "due_date": "DUE_NEW"}.get(name)
            reply = self._second(f.page)
            if key not in reply:
                continue
            raw = _pick(reply, name) if key == KEYS[name] else reply[key]
            other = normalise(raw, vtype)
            if f.value is None and other is None:
                continue
            if same(f.value, other, vtype):
                f.support("second look")
            elif f.value is None:
                f.value, f.raw = other, raw
                f.doubt("only visible in one of two reads")
            else:
                f.doubt("two reads of the same page disagree")

    # hand changes, hidden text and planted instructions

    def _safety(self, page, scan, found):
        here = [f for f in found.values() if f.page == page.index]
        if scan["hand"]:
            struck = str(scan["hand"])
            digits = "".join(c for c in struck if c.isdigit())
            hit = [f for f in here if digits and digits in "".join(c for c in str(f.raw) if c.isdigit())]
            weak = [f for f in here if f.score < 0.95]
            for f in hit or weak:
                f.doubt("the page has a correction made by hand")
            self.alerts.append({"page": page.index + 1, "type": "hand correction", "text": struck})
        bad = [(h["reason"], h["text"]) for h in page.hidden]
        if scan["message"] and looks_like_attack(scan["message"]):
            bad.append(("planted instruction", scan["message"]))
        elif looks_like_attack(page.visible_text):
            bad.append(("planted instruction", "found in the text layer"))
        for reason, text in bad:
            self.alerts.append({"page": page.index + 1, "type": reason, "text": text})
        if bad:
            for f in here:
                f.doubt(f"page {page.index + 1} contains {bad[0][0]}")


def eligibility(found, threshold=THRESHOLD):
    """The rules are plain code. Patram only supplies the numbers."""
    rules = [("turnover", "avg_turnover", "min_turnover"), ("EMD", "emd_paid", "emd_required"),
             ("validity", "validity_offered", "validity_required")]
    out = []
    for label, have, need in rules:
        pair = [found[have], found[need]]
        states = [f.decide(threshold)[0] for f in pair]
        if ABSTAIN in states:
            status = ABSTAIN
        else:
            status = REVIEW if REVIEW in states else ACCEPT
        met = None if None in (pair[0].value, pair[1].value) else pair[0].value >= pair[1].value
        out.append({"rule": label, "met": met, "status": status})
    return out
