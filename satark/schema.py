"""What we read from each page type and how each value is compared."""

import re
import unicodedata
from datetime import datetime
from decimal import Decimal

from satark.money import parse_amount, words_to_amount

FIELDS = {
    # name: (page type, value type, what it means)
    "tender_no": ("notice", "code", "Tender number"),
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

_ABSENT = re.compile(
    r"^\W*(((the )?(value|field|amount|date|it) )?(is )?(not (found|visible|mentioned|provided|available|stated|"
    r"specified|readable|legible|applicable|on the page|present|given|printed)|none|null|n/?a|nil|blank|unreadable|"
    r"illegible|unclear)\b.*|-*)\W*$", re.I | re.S)


def is_missing(raw):
    return raw is None or bool(_ABSENT.match(str(raw)))


def _date(raw):
    s = re.sub(r"(\d) ?(st|nd|rd|th)\b", r"\1", str(raw).strip(" .*"), flags=re.I)
    # drop a closing time such as "up to 3:00 PM" or "15:00 hrs"
    s = re.sub(r"[\s,(]*(at|up ?to|by|before|till)?\s*\d{1,2}[:.]\d{2}\s*(am|pm|a\.m\.?|p\.m\.?|hrs?|hours|ist)?[\s.)]*$",
               "", s, flags=re.I) if re.search(r"\d{4}.*\d[:.]\d{2}", s) else s
    s = " ".join(s.replace("/", "-").replace(".", "-").replace(",", " ").split())
    for f in ("%d-%m-%Y", "%d-%m-%y", "%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%d-%b-%Y", "%d-%B-%Y"):
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    return None


def _money(s):
    s = re.sub(r"\s*(per annum|per year|p\.a\.?)\s*$", "", s, flags=re.I)
    m = re.fullmatch(r"(.*?)\s*\((.*)\)\s*", s)
    if m:
        # figures with words in brackets must say the same thing twice
        value, words = parse_amount(m.group(1)), words_to_amount(m.group(2))
        return value if value is not None and value == words else None
    return parse_amount(s)


def _days(s):
    m = re.fullmatch(r"(\d{1,3})\s*(\((.*?)\))?\s*((?:calendar )?days?)?\s*(\((.*?)\))?\s*((from|after)\b.*)?\.?", s, re.I)
    if not m:
        return None
    n = int(m.group(1))
    for extra in (m.group(3), m.group(6)):
        if extra:
            said = words_to_amount(re.sub(r"\bdays?\b", "", extra, flags=re.I))
            if said is not None and said != n:
                return None
    return n


def tidy(value):
    if value is None:
        return None
    value = Decimal(value)
    return int(value) if value == value.to_integral() else float(value)


def normalise(raw, kind):
    """Return a comparable value, or None when the text is not clearly one."""
    if is_missing(raw):
        return None
    s = str(raw).strip().strip("*`").strip()
    if kind == "money":
        return tidy(_money(s))
    if kind == "days":
        return _days(s)
    if kind == "date":
        return _date(s)
    if kind == "percent":
        m = re.fullmatch(r"@?\s*(\d{1,2}(\.\d+)?)\s*%?", s)
        return float(m.group(1)) if m else None
    if kind == "code":
        label = r"(?:(?:e-?tender|tender|nit|bid|notice|enquiry|ref(?:erence)?)\b[\s.]*)"
        s = re.sub(rf"^(?:{label}*(?:no|number)|{label}+id)\b[\s.:-]*", "", s, flags=re.I)
        s = re.sub(r"\s+(?:date|dated|dt)\b.*$", "", s, flags=re.I | re.S)
        return re.sub(r"\s+", "", s).upper() or None
    return " ".join(s.split())


def _letters(t):
    t = unicodedata.normalize("NFC", str(t)).lower()
    t = re.sub(r"^\s*m/s\.?\s*", "", t).replace("&", " and ")
    t = re.sub(r"\bpvt\b", "private", re.sub(r"\bltd\b", "limited", t))
    # marks are kept because Hindi vowels are marks
    return "".join(c for c in t if unicodedata.category(c)[0] in "LNM")


def same(a, b, kind="text"):
    if a is None or b is None:
        return False
    if kind == "text":
        a, b = _letters(a), _letters(b)
        return bool(a) and a == b
    return a == b


def distance(a, b):
    """Edit distance between two short strings."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def _latin(code):
    s = unicodedata.normalize("NFKC", str(code)).upper()
    return "".join(str(unicodedata.decimal(c)) if unicodedata.category(c) == "Nd" else c for c in s)


def bare_code(code):
    """Letters and digits of any script. Scans turn the slash into almost anything."""
    return "".join(c for c in _latin(code) if unicodedata.category(c)[0] in "LNM")


def _digits_moved(a, b):
    """1/12 and 11/2 hold the same digits. A slash that got lost is not enough."""
    a, b = (re.findall(r"\d+", _latin(x)) for x in (a, b))
    return len(a) == len(b) and a != b and "".join(a) == "".join(b)


def same_code(a, b):
    return bool(bare_code(a)) and bare_code(a) == bare_code(b) and not _digits_moved(a, b)


def near_code(a, b):
    """True if two tender numbers are equal or differ only by a slip in reading
    letters. Digits must match exactly, because two tenders of one office
    differ in digits.
    """
    digits = [re.sub(r"\D", "", _latin(x)) for x in (a, b)]
    return same_code(a, b) or (bool(digits[0]) and digits[0] == digits[1] and not _digits_moved(a, b)
                               and distance(bare_code(a), bare_code(b)) <= 2)
