"""Counts what matters for Track 3.

A silent error is an accepted answer that a careful officer would not have let
through: a wrong value, a value for something that is not in the packet, or a
value the packet itself contradicts.
"""

import math
import random
from collections import defaultdict

from satark.engine import RULES
from satark.schema import FIELDS, same


def is_silent_error(gold, value):
    if gold["kind"] in ("conflict", "missing"):
        return True
    return not (value == gold["value"] or same(value, gold["value"], FIELDS[gold["name"]][1]))


def summarise(rows):
    """rows: dicts with gold, value, status."""
    accepted = [r for r in rows if r["status"] == "ACCEPT"]
    wrong = [r for r in accepted if is_silent_error(r["gold"], r["value"])]
    good = [r for r in rows if r["gold"]["kind"] == "answer"]
    good_accepted = [r for r in good if r["status"] == "ACCEPT"]
    absent = [r for r in rows if r["gold"]["kind"] == "missing"]
    return {
        "answers": len(rows),
        "accepted": len(accepted),
        "coverage": _ratio(len(accepted), len(rows)),
        "silent_errors": len(wrong),
        "silent_error_rate": _ratio(len(wrong), len(accepted)),
        # the same errors by what the packet really holds
        "wrong_value": sum(r["gold"]["kind"] in ("answer", "obscured") for r in wrong),
        "not_in_packet": sum(r["gold"]["kind"] == "missing" for r in wrong),
        "contradicted": sum(r["gold"]["kind"] == "conflict" for r in wrong),
        "coverage_of_answerable": _ratio(len(good_accepted), len(good)),
        "sent_to_person": _ratio(sum(r["status"] == "REVIEW" for r in rows), len(rows)),
        "abstained_when_missing": _ratio(sum(r["status"] == "ABSTAIN" for r in absent), len(absent)),
    }


def _ratio(a, b):
    return round(a / b, 4) if b else None


def by_group(rows, key):
    groups = defaultdict(list)
    for r in rows:
        groups[r[key]].append(r)
    return {k: summarise(v) for k, v in groups.items()}


def interval(rows, name, rounds=1000, seed=0):
    """95% bootstrap interval. Whole packets are resampled, not single fields,
    because errors inside one packet are related."""
    packs = defaultdict(list)
    for r in rows:
        packs[r["packet"]].append(r)
    packs, rng, values = list(packs.values()), random.Random(seed), []
    for _ in range(rounds):
        sample = [r for p in rng.choices(packs, k=len(packs)) for r in p]
        v = summarise(sample)[name]
        if v is not None:
            values.append(v)
    values.sort()
    return [values[int(0.025 * len(values))], values[int(0.975 * len(values)) - 1]] if values else None


def packets_with_errors(rows, unit="packet"):
    """Count packets with a silent error and give an exact 95% upper bound.

    With unit="tender" all packets made from one tender count once, because
    damaged copies of the same tender are not independent.

    The bootstrap says [0, 0] when nothing went wrong, which would claim a
    certainty that a small test set cannot give.
    """
    packs = defaultdict(bool)
    for r in rows:
        packs[r[unit]] |= r["status"] == "ACCEPT" and is_silent_error(r["gold"], r["value"])
    n, k = len(packs), sum(packs.values())
    low, high = k / n, 1.0
    for _ in range(50):
        p = (low + high) / 2
        chance = sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))
        low, high = (p, high) if chance > 0.025 else (low, p)
    return {"packets": n, "with_silent_error": k, "upper_bound_95": round(high, 4)}


def true_verdict(fields):
    """YES, NO, or None when the packet itself cannot settle it."""
    results = []
    for _, have, need in RULES:
        a, b = fields[have], fields[need]
        usable = all(x["kind"] in ("answer", "obscured") for x in (a, b))
        results.append(a["value"] >= b["value"] if usable else None)
    if False in results:
        return "NO"
    return None if None in results else "YES"


def verdict_scores(pairs):
    """pairs: (truth, said). A verdict on an undecidable packet is an error."""
    given = [(t, s) for t, s in pairs if s]
    wrong = [1 for t, s in given if s != t]
    return {"packets": len(pairs), "given": len(given), "wrong": len(wrong), "wrong_rate": _ratio(len(wrong), len(given))}


def trade_off(rows):
    """Accept every undisputed field above each score and see what slips by."""
    out = []
    for t in sorted({r["score"] for r in rows if r["score"] > 0}):
        cut = [{**r, "status": "ACCEPT" if r["clear"] and r["score"] >= t else "REVIEW"} for r in rows]
        s = summarise(cut)
        out.append({"threshold": t, "coverage": s["coverage"], "silent_error_rate": s["silent_error_rate"],
                    "silent_errors": s["silent_errors"]})
    return out
