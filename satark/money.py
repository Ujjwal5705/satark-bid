"""Rupee amounts as they appear on Indian paperwork.

Parsing is strict on purpose. If a string could mean two different amounts we
return None and let the caller send it to a person.
"""

import re
from decimal import Decimal, InvalidOperation

_SCALE = {
    "thousand": 1_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "cr": 10_000_000,
}

_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_VALUE = {w: i for i, w in enumerate(_ONES)}
_VALUE.update({w: 20 + 10 * i for i, w in enumerate(_TENS)})
_VALUE["fourty"] = 40

_INDIAN = re.compile(r"\d{1,2}(,\d{2})*,\d{3}")
_WESTERN = re.compile(r"\d{1,3}(,\d{3})+")
_PLAIN = re.compile(r"\d+")


def readings(text):
    """Every value that one printed amount can mean. Empty if it is no amount.

    A photocopy turns commas into dots. 6.33.000 can only be 6,33,000, but
    12.345 is either twelve thousand or a figure in crores with three decimals.
    """
    if text is None:
        return []
    s = str(text).strip().lower()
    s = re.sub(r"(rs\.?|inr|₹|rupees)", " ", s)
    s = s.replace("/-", " ").replace("only", " ").strip()
    values = [_value(s)]
    m = re.fullmatch(r"(\d{1,3}(?:[.,]\d{2,3})*[.,]\d{3})(\.\d{2})?", s)
    if m and "." in m.group(1) and not s.startswith("0."):
        whole, paise = m.group(1), m.group(2) or ""
        # one dot, and that before the last three digits, may be a decimal point
        point = whole.count(".") == 1 and whole[-4] == "." and not paise
        values = [_value(s) if point else None, _value(whole.replace(".", ",") + paise)]
    return [v for v in values if v is not None]


def parse_amount(text):
    """Return a Decimal for one rupee amount, or None if it is unclear."""
    values = readings(text)
    return values[0] if len(values) == 1 else None


def _value(s):
    m = re.fullmatch(r"([\d,]+)(\.\d+)?\s*([a-z]+)?\.?", s)
    if not m:
        return None
    whole, frac, unit = m.groups()
    if unit and unit not in _SCALE:
        return None
    if not any(p.fullmatch(whole) for p in (_INDIAN, _WESTERN, _PLAIN)):
        return None
    try:
        value = Decimal(whole.replace(",", "") + (frac or ""))
    except InvalidOperation:
        return None
    return value * _SCALE[unit] if unit else value


def format_indian(value):
    """1450000 becomes 14,50,000."""
    value = Decimal(value)
    sign = "-" if value < 0 else ""
    whole, _, frac = f"{abs(value):f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    out = sign + ",".join(groups + [tail])
    return f"{out}.{frac}" if frac.strip("0") else out


def _below_hundred(n):
    if n < 20:
        return _ONES[n]
    word = _TENS[n // 10 - 2]
    return word if n % 10 == 0 else f"{word} {_ONES[n % 10]}"


def amount_to_words(n):
    """Whole rupees to words, using lakh and crore."""
    n = int(n)
    if n == 0:
        return "Zero"
    parts = []
    for size, name in ((10_000_000, "crore"), (100_000, "lakh"), (1_000, "thousand"), (100, "hundred")):
        count, n = divmod(n, size)
        if count:
            words = amount_to_words(count).lower() if count >= 100 else _below_hundred(count)
            parts.append(f"{words} {name}")
    if n:
        parts.append(_below_hundred(n))
    return " ".join(parts).title()


def words_to_amount(text):
    """Read 'Rupees Fourteen Lakh Fifty Thousand Only' back as 1450000."""
    if not text:
        return None
    s = str(text).lower()
    paise = 0
    m = re.search(r"\bpaise\b", s)
    if m:
        before, after = s[:m.start()], s[m.end():]
        cut = re.search(r"\band\b(?!.*\band\b)", before)
        tail = after.replace("only", " ").strip(" .")
        if tail:
            rupees, part = re.sub(r"\band\s*$", "", before), tail
        elif cut:
            rupees, part = before[:cut.start()], before[cut.end():]
        else:
            return None
        paise = words_to_amount(part)
        if paise is None or paise >= 100:
            return None
        s = rupees
    tokens = [t for t in re.findall(r"[a-z]+", s) if t not in {"rupees", "rupee", "rs", "inr", "only", "and"}]
    if not tokens:
        return None
    total, current = 0, 0
    last_scale = None
    for t in tokens:
        if t in _VALUE:
            current += _VALUE[t]
        elif t == "hundred":
            current = (current or 1) * 100
        elif t in _SCALE:
            size = _SCALE[t]
            if size == 10_000_000 and last_scale != size:
                # "one thousand two hundred crore" scales everything read so far
                total, current, last_scale = ((total + current) or 1) * size, 0, size
                continue
            if last_scale is not None and size >= last_scale:
                return None
            total += (current or 1) * size
            current, last_scale = 0, size
        else:
            return None
    return Decimal(total + current) + Decimal(paise) / 100
