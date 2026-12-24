"""What we read from each page type and how each value is compared."""

import re
from datetime import datetime

from satark.money import parse_amount

FIELDS = {
    # name: (page type, value type, what it means)
    "tender_no": ("notice", "text", "Tender number"),
    "emd_required": ("notice", "money", "EMD required"),
    "min_turnover": ("notice", "money", "Minimum average turnover required"),
    "validity_required": ("notice", "days", "Bid validity required"),
    "due_date": ("notice", "date", "Last date for submission"),
    "vendor": ("bid_form", "text", "Bidder name"),
    "form_price": ("bid_form", "money", "Total price on bid form"),
    "emd_paid": ("bid_form", "money", "EMD submitted"),
    "validity_offered": ("bid_form", "days", "Validity offered"),
    "subtotal": ("boq", "money", "BOQ total before tax"),
    "gst_amount": ("boq", "money", "GST amount"),
    "grand_total": ("boq", "money", "BOQ grand total"),
    "avg_turnover": ("certificate", "money", "Average turnover certified"),
}

NOT_FOUND = re.compile(r"^\W*(not found|none|null|n/?a|nil|blank|unreadable|illegible|unclear|-*)\W*$", re.I)


def is_missing(raw):
    return raw is None or bool(NOT_FOUND.match(str(raw)))


def _date(raw):
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", str(raw).strip(" .*"))
    s = s.replace("/", "-").replace(".", "-").replace(",", "")
    for f in ("%d-%m-%Y", "%d-%m-%y", "%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    return None


def normalise(raw, kind):
    """Return a comparable value, or None when the text is not clearly one."""
    if is_missing(raw):
        return None
    s = str(raw).strip().strip("*`").strip()
    if kind == "money":
        v = parse_amount(s)
        return None if v is None else (int(v) if v == v.to_integral() else float(v))
    if kind == "days":
        m = re.fullmatch(r"(\d{1,3})(\s*\(.*\))?\s*(days?)?\.?", s, re.I)
        return int(m.group(1)) if m else None
    if kind == "date":
        return _date(s)
    if kind == "percent":
        m = re.fullmatch(r"@?\s*(\d{1,2}(\.\d+)?)\s*%?", s)
        return float(m.group(1)) if m else None
    return " ".join(s.split())


def same(a, b, kind="text"):
    if a is None or b is None:
        return False
    if kind == "text":
        def key(t):
            t = re.sub(r"\bpvt\b", "private", re.sub(r"\bltd\b", "limited", str(t).lower()))
            return re.sub(r"[^a-z0-9]", "", t)
        return key(a) == key(b)
    return a == b
