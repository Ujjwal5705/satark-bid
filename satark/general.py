"""The same trust method for one page of any kind.

The tender engine knows its page types and rules. Here the caller only names
the fields. What stays the same is how trust is earned: one read is never
enough, a disagreement is settled by a close-up of single rows or sent to a
person, and arithmetic counts when the caller knows a rule. Weights, blur limit,
threshold and decision come from satark/engine.py. They were set on tender
packets and must not be changed to suit another kind of document.
"""

import re
import unicodedata
from decimal import Decimal

from satark.engine import BLUR_LIMIT, THRESHOLD, Finding, _flat
from satark.schema import is_missing, normalise, same, tidy

KINDS = ("text", "amount")

READ = (
    "Read this page and find the value given for each item.\n{items}\n"
    "Write one line per item as number | value, with the item numbers above. Copy each value exactly as it appears. "
    "If a value is blank, unreadable or not on the page, write NOT FOUND. No other text.")
# Other words, reversed order and the zoomed image, for the same reason as in reader.py
AGAIN = (
    "Go through this page once more, item by item. What is filled in or printed for each of these?\n{items}\n"
    "Answer on separate lines as number | value and keep the numbering of this list. Copy letters and digits one by one. "
    "Write NOT FOUND where nothing is filled in, where you cannot read it, or where the page has no such item. No other text.")

MOST_ROWS = 40
# Fewer characters than this turn up on any page by chance
SHORTEST = 3

_AMOUNT = re.compile(r"(\d{1,3}([., ])\d{3}(?:\2\d{3})*|\d+)([.,]\d{2})?")
# The same amounts inside a longer text. No match may start or stop in the middle of a number.
_AMOUNTS = re.compile(r"(?<!\d)(?<!\d[.,])(?:" + _AMOUNT.pattern + r")(?![.,]?\d)")
_MARKS = str.maketrans({**dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212", "-"), "\u2044": "/"})
_LINE = re.compile(r"[\W_]*(?:(?:item|number|line|no)\b\.?\s*)?(\d{1,3})\b([^|]*)\|(.*)", re.I)
_LOOSE = re.compile(r"[\W_]*(\d{1,3})\s*[.):]\s+(.*)")


def amount(text):
    """Dot or comma may mark thousands. A last part of two digits is decimals.

    The sign is dropped because receipts print change with or without a minus.
    Rupees with lakh grouping belong to satark/money.py, not here.
    """
    s = unicodedata.normalize("NFKC", str(text or "")).lower()
    s = re.sub(r"rp\.?|idr\.?", " ", s)
    s = "".join(" " if unicodedata.category(c) == "Sc" else c for c in s)
    m = _AMOUNT.fullmatch(s.strip(" :=+-*.,/"))
    if not m:
        return None
    whole, _, cents = m.groups()
    return tidy(Decimal(re.sub(r"\D", "", whole) + (f".{cents[1:]}" if cents else "")))


def amounts_in(text):
    """Every amount in a text. '154 000' is one amount and not two."""
    return [amount(m.group()) for m in _AMOUNTS.finditer(unicodedata.normalize("NFKC", str(text)))]


def figures(text):
    """The digits with the marks that change their worth, which schema.same drops.

    12.50 is not 1250, 1/2 is not 12 and -150 is not 150. A comma before three
    digits only marks thousands, and one before a year only belongs to a date.
    """
    s = "".join(unicodedata.normalize("NFKC", str(text)).translate(_MARKS).split())
    s = re.sub(r"(?<=\d),(?=(?:\d{3}|(?:19|20)\d\d)(?!\d))", "", s)
    marks = re.findall(r"\d|(?<=\d)[.,/](?=\d)|(?:^|(?<=[-$\u00a3\u20ac(]))\.(?=\d)|[<>](?=\d)|(?<=[\d+])[+%]", s)
    return ("-" if re.match(r"\W*-\W*\d", s) else "") + "".join(marks)


def no_answer(raw):
    """A copied empty line or box says blank as well. Nothing without a letter
    or digit could be compared."""
    return is_missing(raw) or not _flat(raw)


def value_of(raw, kind):
    if no_answer(raw):
        return None
    if kind == "amount":
        return amount(raw)
    return normalise(raw, "text")


def _agree(a, b, kind):
    return same(a, b, "text") and figures(a) == figures(b) if kind == "text" else a == b


def _one_line(text):
    return " ".join(str(text).replace("|", " ").split())


def _without_label(value, label, kind):
    """Patram may repeat the item name before the value or instead of it.

    Before an amount a space is enough to tell them apart. In a text the same
    words may belong to the value.
    """
    head = _one_line(label).rstrip(" :.")
    if _flat(value) == _flat(label):
        return ""
    gap = r"(?:\s*[:|]\s*|\s+)" if kind == "amount" else r"\s*[:|]\s*"
    m = re.match(re.escape(head) + gap, value, re.I) if head else None
    return value[m.end():] if m else value


def _one_answer(pieces):
    """(text, torn) for all that was said about one item.

    Cells and lines are never joined with a space, because '2 | 500' would turn
    into 2 500. torn means that there is more than one answer, so that a person
    has to look even if both reads say the same.
    """
    cells = [" ".join(c.strip("* `").split()) for p in pieces for c in p.split("|")]
    cells = list(dict.fromkeys(c for c in cells if c and not all(unicodedata.category(x) == "Sc" for x in c)))
    real = [c for c in cells if not no_answer(c)]
    if real:
        return " / ".join(real), len(cells) > 1
    return (cells or [""])[0], False


def parse_numbered(text, fields, truncated=False):
    """'n | value' lines to one (text, torn) pair per field. The text is None without a reply."""
    lines = text.replace("```", "").splitlines()
    if truncated:
        # the last line may stop in the middle of a number
        lines = lines[:-1]
    piped = any(_LINE.match(x) for x in lines)
    out, last = [[] for _ in fields], None
    for line in lines:
        n = value = None
        m = (_LINE if piped else _LOOSE).match(line)
        if m:
            n, value = int(m.group(1)), m.groups()[-1]
            middle = m.group(2) if piped else ""
            if 1 <= n <= len(fields) and _flat(middle) not in ("", _flat(fields[n - 1][0])):
                n = None
        if n is None:
            line = line.strip()
            if last is None or not line:
                last = None
                continue
            said = out[last]
            if _flat(said[-1]) and is_missing(said[-1]):
                # words after NOT FOUND explain it, a figure contradicts it
                if amount(line.strip("|*` ")) is not None:
                    said.append(line)
            elif fields[last][1] == "text":
                # the rest of a value that runs over two lines
                said[-1] = f"{said[-1]} {line}"
            else:
                said.append(line)
            continue
        last = n - 1 if 1 <= n <= len(fields) else None
        if last is not None:
            out[last].append(_without_label(value.strip().strip("|*` "), *fields[last]))
    return [_one_answer(said) if said else (None, False) for said in out]


def _shows(text, value):
    """True if whole words of the row spell the value. '7' is not in '1975',
    '500' is not in '1,500' and '12.50' is not in '1250'."""
    words, goal = list(re.finditer(r"[^\W_]+", str(text))), _flat(value)
    for i, first in enumerate(words):
        run = ""
        for w in words[i:]:
            run += w.group().lower()
            if len(run) >= len(goal):
                break
        if run != goal:
            continue
        before, after = text[:first.start()], text[w.end():]
        if re.search(r"\d[.,/]$", before) or re.match(r"[.,/]\d", after):
            continue
        sign = re.search(r"(?<!\S)[^\w\s]+$", before)
        if figures((sign.group() if sign else "") + text[first.start():w.end()]
                   + re.match(r"[+%]*", after).group()) == figures(value):
            return True
    return False


def _unread(text):
    """A strip without a usable reply. It says nothing about what the row shows.
    A row of dashes was read, there is just nothing in it."""
    return not text.strip() or bool(re.search(r"\bunclear\b", text, re.I)) or bool(_flat(text) and is_missing(text))


class General:
    """Reads one page. A ModelError is left to the caller, because without
    that reply there is nothing to report about the page."""

    def __init__(self, reader, threshold=THRESHOLD):
        self.reader, self.threshold = reader, threshold

    def run(self, page, fields, check=None):
        """fields: (label, kind) pairs, kind is 'text' or 'amount'.

        check receives the list of findings in the same order. It may call
        support('arithmetic') or doubt(reason) on them.
        """
        fields = [(_one_line(label), kind) for label, kind in fields]
        if any(kind not in KINDS for _, kind in fields):
            raise ValueError(f"The value type must be one of {KINDS}")
        self.page, self.strips = page, None
        self.first = self.second = []
        if not fields:
            return []
        one = self._ask(READ, page.image, fields)
        two = self._ask(AGAIN, page.zoom, fields[::-1])[::-1]
        self.first, self.second = [raw for raw, _ in one], [raw for raw, _ in two]
        found = [self._compare(*x) for x in zip(fields, one, two)]
        if check:
            check(found)
        amounts = [f for f, (_, kind) in zip(found, fields) if kind == "amount" and f.value is not None]
        for f in amounts:
            if "arithmetic" not in f.evidence and any(g is not f and g.value == f.value for g in amounts):
                # a page without a subtotal gets its total twice, in both reads
                f.doubt("the same figure is the answer to two questions")
        for f, (_, kind) in zip(found, fields):
            if f.value is not None and not f.problems and f.score < self.threshold and "close-up" not in f.evidence:
                boxes = self._seen(f.value, kind)
                if boxes:
                    f.support("close-up")
                    f.box = boxes[0]
        return found

    def _ask(self, prompt, image, fields):
        items = "\n".join(f"{n}. {label}" for n, (label, _) in enumerate(fields, 1))
        r = self.reader.client.ask(prompt.format(items=items), [image], max(400, 50 * len(fields)))
        return parse_numbered(r.text, fields, r.truncated)

    def _compare(self, item, one, two):
        label, kind = item
        torn = one[1] or two[1]
        f = Finding(label, page=self.page.index, blurred=self.page.sharpness < BLUR_LIMIT)
        one, two = (None if no_answer(raw) else raw for raw, _ in (one, two))
        if one is None and two is None:
            f.absent = "blank or not readable on the page"
            return f
        a, b = value_of(one, kind), value_of(two, kind)
        f.value, f.raw = (b, two) if a is None else (a, one)
        f.support("read")
        if one is None or two is None:
            # a blank that gets filled in later is how invention looks
            f.doubt("only visible in one of two reads")
        elif torn:
            f.doubt("a read gives more than one answer")
        elif a is None or b is None:
            f.doubt(f"cannot interpret '{one if a is None else two}'")
        elif _agree(a, b, kind):
            f.support("second look")
        else:
            self._settle(f, b, two, kind)
        return f

    # close-up of single rows

    def _rows(self):
        """Rows as (box, text). A strip that covers a quarter of the page is
        not a close-up, so nothing is concluded from it. The close-up is only
        complete when every row of the page was read."""
        if self.strips is None:
            tall = self.page.zoom.size[1] / 4
            boxes = self.page.rows()
            self.complete = len(boxes) <= MOST_ROWS and all(b[3] - b[1] <= tall for b in boxes)
            self.strips = [r for r in self.reader.rows(self.page, MOST_ROWS) if r[0][3] - r[0][1] <= tall]
            self.complete = self.complete and not any(_unread(text) for _, text in self.strips)
        return self.strips

    def _seen(self, value, kind):
        """Boxes of the rows that show the value, None if it is too short to look for."""
        if len(_flat(value)) < SHORTEST:
            return None
        if kind == "text":
            return [box for box, text in self._rows() if _shows(text, value)]
        return [box for box, text in self._rows() if value in amounts_in(text)]

    def _settle(self, f, other, other_raw, kind):
        """Two reads differ. The close-up decides only if it shows exactly one.

        One value must be seen clearly. The other must not be there even as a
        part of something longer or across the end of a row.
        """
        why = "two reads of the same page disagree"
        a, b = _flat(f.value), _flat(other)
        if kind == "text":
            # Two versions of a handwritten note are both guesses. The close-up
            # is a third guess by the same model and would favour the simpler one.
            f.doubt(why)
            return
        if a in b or b in a:
            # One may be a cut off copy of the other, and a long value may wrap
            # over two rows, so the close-up would favour the shorter one. The
            # same digits with another decimal point end here as well.
            f.doubt(why)
            return
        mine, theirs = self._seen(f.value, kind), self._seen(other, kind)
        if None in (mine, theirs) or not self.complete:
            f.doubt(why)
            return
        printed = _flat("".join(text for _, text in self._rows()))
        if mine and b not in printed:
            f.support("close-up")
            f.box = mine[0]
        elif theirs and a not in printed:
            f.value, f.raw, f.box = other, other_raw, theirs[0]
            f.evidence = ["read", "close-up"]
        else:
            f.doubt(why)
