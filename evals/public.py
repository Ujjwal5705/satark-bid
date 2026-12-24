"""Public documents: python -m evals.public --set cord|funsd

Shows whether the trust method works outside tenders, on CORD v2 receipts and
FUNSD scanned forms. Weights and threshold are the ones set on tender packets.
Rules in this file were written with the validation and training parts only.
"""

import argparse
import json
import random
import re
import time
import unicodedata
import zipfile
from pathlib import Path

from evals import metrics
from satark.client import CacheMiss, ModelError, PatramClient, load_env
from satark.engine import THRESHOLD
from satark.general import General, amount, amounts_in, figures, no_answer, value_of
from satark.pdf import BadFile, load
from satark.reader import Reader
from satark.schema import distance

RAW = Path("data/raw")
CORD_FILES = {"test": RAW / "cord/test.parquet", "dev": RAW / "cord/validation.parquet"}
FUNSD_FILE = RAW / "funsd/dataset.zip"
FUNSD_PARTS = {"test": "testing_data", "dev": "training_data"}
SOURCES = {
    "cord": "CORD v2 comes from https://huggingface.co/datasets/naver-clova-ix/cord-v2",
    "funsd": "FUNSD comes from https://guillaumejaume.github.io/FUNSD/ (non commercial, research only, never commit it)",
}

CORD_FIELDS = {
    # annotation path: how we ask for it
    "total.total_price": "Total amount to pay",
    "sub_total.subtotal_price": "Subtotal",
    "sub_total.tax_price": "Tax amount",
    "total.cashprice": "Cash received from the customer",
    "total.changeprice": "Change given back",
}
SEED = 5
MOST_ANSWERS, MOST_BLANKS = 5, 3
ALIKE = 0.9
SIGNED = re.compile(r"\b(by|sign\w*)\b", re.I)
BOX = re.compile("[\u2610\u2611\u2612\uf700-\uf7ff]")


# CORD v2 receipts

def cord_gold(parse):
    """A list with one gold per field, None where the receipt cannot be graded.

    A field that is not annotated may still be printed on the receipt, so it
    is asked for and left out of the score.
    """
    out = []
    for path in CORD_FIELDS:
        group, name = path.split(".")
        part = parse.get(group)
        raw = part.get(name) if isinstance(part, dict) else None
        value = amount(raw) if isinstance(raw, str) else None
        out.append(None if value is None else {"kind": "answer", "value": value, "printed": raw, "name": path})
    # 33 validation receipts have a total but no subtotal annotation, and none of them prints a subtotal
    sub = parse.get("sub_total", {})
    if out[0] and isinstance(sub, dict) and "subtotal_price" not in sub:
        out[1] = {"kind": "missing", "value": None, "name": "sub_total.subtotal_price"}
    return out


def receipt_sums(found):
    """What must add up on a receipt, checked on the validation part.

    Cash minus change is the total in 53 of 55 receipts. Tax is often already
    inside the prices, so subtotal plus tax can confirm but never contradict.
    """
    total, sub, tax, cash, change = found
    if None not in (total.value, cash.value, change.value):
        paid = abs(cash.value - change.value - total.value) < 0.01
        for f in (total, cash, change):
            if paid:
                # x - 0 = x says nothing about cash, a card payment prints the same
                if f is not cash or change.value:
                    f.support("arithmetic")
            else:
                f.doubt("cash minus change does not equal the total")
    if None not in (total.value, sub.value, tax.value) and abs(sub.value + tax.value - total.value) < 0.01:
        for f in (total, sub, tax):
            f.support("arithmetic")
    # A receipt without a subtotal gets its total twice, in both reads. The total itself is no copy, 0 is
    # often printed twice, and a printed change line says that cash equal to the total was paid exactly.
    for f in (sub, tax, cash, change):
        if f.value and "arithmetic" not in f.evidence and not (f is cash and change.value is not None) \
                and any(g is not f and g.value == f.value for g in found):
            f.doubt("the same figure is the answer to two questions")


def read_cord(path, split):
    import pyarrow.parquet as pq

    table = pq.read_table(path, columns=["image", "ground_truth"])
    out = []
    for i, text in enumerate(table["ground_truth"].to_pylist()):
        out.append({"id": f"cord_{split}_{i:03}", "fields": [(q, "amount") for q in CORD_FIELDS.values()],
                    "gold": cord_gold(json.loads(text)["gt_parse"]), "check": receipt_sums,
                    "image": lambda i=i: table["image"][i].as_py()["bytes"]})
    return out


# FUNSD forms

def squash(text):
    """Letters and digits only. Spacing and punctuation in FUNSD are uneven."""
    return "".join(c for c in unicodedata.normalize("NFKC", str(text)).casefold() if c.isalnum())


def space_is_empty(question, form):
    """No sign that the answer to this question is there but was not linked.

    Found on training forms: the missed answer is loose text to the right or
    directly below, the label is only the first half of a longer one, or the
    field holds a signature, which FUNSD often does not annotate. Of 48 chosen
    blanks then looked at on training forms, 44 were blank and 4 were filled.
    """
    if SIGNED.search(question["text"]):
        return False
    x0, y0, x1, y1 = question["box"]
    high = y1 - y0
    right, below = [], []
    for e in form:
        a0, b0, a1, b1 = e["box"]
        if e is question or not e["text"].strip():
            continue
        if a0 >= x1 - 2 and min(b1, y1) - max(b0, y0) > min(high, b1 - b0) / 2:
            if a0 - x1 < high / 2:
                return False
            right.append((a0, e["label"]))
        elif b0 >= y1 - 2 and b0 - y1 <= 2 * high and min(a1, x1) > max(a0, x0):
            below.append((b0, e["label"]))
    return not any(near and min(near)[1] in ("answer", "other") for near in (right, below))


def form_questions(form):
    """(answerable, blank) questions of one annotated form, top to bottom.

    Only labels that appear once are used, otherwise the question is ambiguous.
    A tick box is an option and not a field, so its label is left out.
    """
    by_id = {e["id"]: e for e in form}
    labels = [squash(e["text"]) for e in form]
    answerable, blank = [], []
    for e in sorted(form, key=lambda e: (e["box"][1], e["box"][0])):
        label = squash(e["text"])
        if e["label"] != "question" or len(label) < 3 or labels.count(label) > 1 or BOX.search(e["text"]):
            continue
        linked = [by_id[i] for pair in e["linking"] for i in pair if i != e["id"] and i in by_id]
        answers = [x for x in linked if x["label"] == "answer"]
        if len(answers) == 1 and squash(answers[0]["text"]):
            answerable.append((e, answers[0]["text"]))
        elif all(x["label"] == "header" for x in linked) and space_is_empty(e, form):
            # a label linked to another label or to loose text is often a signature
            blank.append(e)
    return answerable, blank


def choose(form, name):
    """A few questions per form with a fixed seed, in reading order."""
    answerable, blank = form_questions(form)
    rng = random.Random(f"{SEED}:{name}")
    picked = [(e, {"kind": "answer", "value": text, "name": "answer"})
              for e, text in rng.sample(answerable, min(MOST_ANSWERS, len(answerable)))]
    picked += [(e, {"kind": "missing", "value": None, "name": "blank"})
               for e in rng.sample(blank, min(MOST_BLANKS, len(blank)))]
    # an annotated N/A reads as no answer. It is still asked, so recorded prompts stay valid.
    picked = [(e, None if g["kind"] == "answer" and no_answer(g["value"]) else g) for e, g in picked]
    return sorted(picked, key=lambda x: (x[0]["box"][1], x[0]["box"][0]))


def read_funsd(path, split):
    archive, out = zipfile.ZipFile(path), []
    folder = f"dataset/{FUNSD_PARTS[split]}/"
    for entry in sorted(archive.namelist()):
        # this prefix also leaves out the __MACOSX copies
        if not (entry.startswith(folder + "annotations/") and entry.endswith(".json")):
            continue
        name = Path(entry).stem
        picked = choose(json.loads(archive.read(entry))["form"], name)
        out.append({"id": f"funsd_{split}_{name}", "fields": [(e["text"], "text") for e, _ in picked],
                    "gold": [g for _, g in picked], "check": None,
                    "image": lambda name=name: archive.read(f"{folder}images/{name}.png")})
    return out


# grading

def right(gold, value):
    """Does the value match the annotation. For a blank field nothing does."""
    if gold["kind"] == "missing" or value is None:
        return False
    if not isinstance(gold["value"], str):
        return value == gold["value"]
    a, b = squash(gold["value"]), squash(value)
    if a == b:
        return True
    if any(c.isdigit() for c in a + b):
        return False
    return 1 - distance(a, b) / max(len(a), len(b)) >= ALIKE


def marks_differ(gold, value):
    """Graded right, but a decimal point, slash or sign is not as annotated.

    Punctuation in FUNSD is too uneven to call this wrong, yet $1250 for $12.50
    would pass as right, so these answers are counted and listed.
    """
    return right(gold, value) and isinstance(gold["value"], str) and figures(gold["value"]) != figures(value)


def letters_differ(gold, value):
    """Graded right only because a small slip in the letters is forgiven."""
    return right(gold, value) and isinstance(gold["value"], str) and squash(gold["value"]) != squash(value)


def plain_value(raw, kind):
    """The plain answer, read with more patience than our own.

    Plain Patram has no reviewer to pass an odd reply to. If a reply such as
    'Total 45,500' or '45, 500' holds exactly one amount, that is its answer.
    A reply that is still unclear is kept as text.
    """
    value = value_of(raw, kind)
    if value is not None or no_answer(raw):
        return value
    if kind == "amount":
        # a tax rate or the name PB1 is not a second amount
        raw_, raw = raw, re.sub(r"\d+(?:[.,]\d+)?\s*%|\bPB\s*1\b", " ", raw, flags=re.I)
        found = set(amounts_in(re.sub(r"(?<=\d)\s*([.,])\s*(?=\d{3}(?!\d))", r"\1", raw)))
        if len(found) == 1:
            return found.pop()
        raw = raw_
    return raw


def scored(rows):
    """Rows for evals/metrics.py, which compares tender fields. Our own match
    is already done, so it gets True as the truth and the match as the value."""
    return [{**r, "gold": {"kind": r["gold"]["kind"], "value": True, "name": "vendor"}, "value": r["right"]}
            for r in rows if r["gold"]]


def one_page(sample, reader):
    pages = load(sample["image"]())
    general = General(reader)
    found = general.run(pages[0], sample["fields"], sample["check"])
    ours, plain = [], []
    for (label, kind), gold, f, raw in zip(sample["fields"], sample["gold"], found, general.first):
        common = {"packet": sample["id"], "field": label, "gold": gold}
        status, reason = f.decide()
        ours.append({**common, "value": f.value, "printed": f.raw, "status": status, "reason": reason, "score": f.score,
                     "clear": not f.problems and f.value is not None, "right": bool(gold) and right(gold, f.value),
                     "marks_differ": bool(gold) and marks_differ(gold, f.value)})
        # the plain answer is the first read, an answer we cannot parse is still an answer
        value = plain_value(raw, kind)
        plain.append({**common, "value": value, "printed": raw, "status": "ABSTAIN" if value is None else "ACCEPT",
                      "right": bool(gold) and right(gold, value), "marks_differ": bool(gold) and marks_differ(gold, value),
                      "unparsed": kind == "amount" and isinstance(value, str)})
    return ours, plain


def run(samples, client, limit=None):
    """Pages where nothing can be graded are not sent to the model."""
    usable = [s for s in samples if any(s["gold"])]
    reader = Reader(client)
    ours, plain, done, lost = [], [], [], []
    todo = usable[:limit]
    for n, sample in enumerate(todo, 1):
        start = time.time()
        try:
            got, base = one_page(sample, reader)
        except CacheMiss:
            raise
        except (ModelError, BadFile) as e:
            lost.append({"id": sample["id"], "error": str(e)[:200]})
            print(f"[{n}/{len(todo)}] {sample['id']} FAILED {e}", flush=True)
            if len(lost) >= 3:
                print("Stopping, too many pages failed")
                break
            continue
        ours, plain = ours + got, plain + base
        done.append(sample["id"])
        a, b = metrics.summarise(scored(got)), metrics.summarise(scored(base))
        print(f"[{n}/{len(todo)}] {sample['id']:32} accepted {a['accepted']}/{a['answers']} silent {a['silent_errors']} "
              f"| plain silent {b['silent_errors']}/{b['accepted']} | {time.time() - start:.0f}s", flush=True)
    return {"ours": ours, "plain": plain, "done": done, "lost": lost, "expected": len(usable),
            "not_gradable": len(samples) - len(usable)}


def report(result, client, name, split):
    ours, plain = scored(result["ours"]), scored(result["plain"])

    def groups(rows):
        named = [{**r, "group": g["gold"]["name"]} for r, g in zip(scored(rows), (r for r in rows if r["gold"]))]
        return metrics.by_group(named, "group")

    def odd_marks(rows):
        return [r for r in rows if r["status"] == "ACCEPT" and r["marks_differ"]]

    def odd_letters(rows):
        return [r for r in rows if r["status"] == "ACCEPT" and r["gold"] and letters_differ(r["gold"], r["value"])]

    return {
        "model": client.model, "set": name, "split": split, "threshold": THRESHOLD,
        "pages_run": len(result["done"]), "pages_expected": result["expected"], "pages_lost": result["lost"],
        "pages_not_gradable": result["not_gradable"],
        "calls_fresh": client.calls, "calls_replayed": client.replayed,
        "plain": metrics.summarise(plain), "satark": metrics.summarise(ours),
        "satark_coverage_95": metrics.interval(ours, "coverage"),
        "plain_silent_error_rate_95": metrics.interval(plain, "silent_error_rate"),
        "satark_silent_error_rate_95": metrics.interval(ours, "silent_error_rate"),
        "satark_pages": metrics.packets_with_errors(ours), "plain_pages": metrics.packets_with_errors(plain),
        "by_field": {"plain": groups(result["plain"]), "satark": groups(result["ours"])},
        "accepted_without_annotation": sum(r["status"] == "ACCEPT" for r in result["ours"] if not r["gold"]),
        "plain_accepted_without_annotation": sum(r["status"] == "ACCEPT" for r in result["plain"] if not r["gold"]),
        "plain_unparsed_replies": sum(r["unparsed"] for r in result["plain"] if r["gold"]),
        "marks_differ": {"plain": odd_marks(result["plain"]), "satark": odd_marks(result["ours"])},
        "letters_differ": {"plain": odd_letters(result["plain"]), "satark": odd_letters(result["ours"])},
        "trade_off": metrics.trade_off(ours),
        "silent_errors": [r for r in result["ours"] if r["gold"] and r["status"] == "ACCEPT" and not r["right"]],
        "rows": result["ours"], "plain_rows": result["plain"],
    }


def show(r):
    def pct(v):
        return "-" if v is None else f"{v:.1%}"

    print(f"\n{r['model']}, {r['set']} {r['split']}, {r['pages_run']} of {r['pages_expected']} pages"
          + ("  PARTIAL RUN" if r["pages_run"] < r["pages_expected"] else ""))
    print(f"\n{'':26}{'Plain Patram':>14}{'Satark':>10}")
    for key, value in r["plain"].items():
        fmt = str if isinstance(value, int) else pct
        print(f"{key:26}{fmt(value):>14}{fmt(r['satark'][key]):>10}")
    for who in ("plain", "satark"):
        p = r[f"{who}_pages"]
        print(f"{who}: pages with a silent error {p['with_silent_error']}/{p['packets']} "
              f"(95% upper bound {pct(p['upper_bound_95'])})")
    print("\nBy field (coverage, silent errors)")
    for k, a in r["by_field"]["plain"].items():
        b = r["by_field"]["satark"][k]
        print(f"  {k:26} plain {pct(a['coverage']):>6} {a['silent_errors']:3}    satark {pct(b['coverage']):>6} {b['silent_errors']:3}")
    print("\nTrade off (threshold, coverage, silent error rate)")
    for t in r["trade_off"]:
        print(f"  {t['threshold']:.2f} {pct(t['coverage']):>6} {pct(t['silent_error_rate']):>6}")
    if r["accepted_without_annotation"] or r["plain_accepted_without_annotation"]:
        print(f"\nAccepted but not graded, no annotation: plain {r['plain_accepted_without_annotation']}, "
              f"satark {r['accepted_without_annotation']}")
    if r["plain_unparsed_replies"]:
        print(f"\nPlain replies that are not one clear amount, counted as errors: {r['plain_unparsed_replies']}")
    for who, rows in r["marks_differ"].items():
        if rows:
            print(f"\n{who}: {len(rows)} accepted and graded right, but a point, slash or sign differs from the annotation")
        for x in rows:
            print(f"  {x['packet']} {x['field']}: said {x['value']}, truth {x['gold']['value']}")
    for who, rows in r["letters_differ"].items():
        if rows:
            print(f"\n{who}: {len(rows)} accepted and graded right, but a letter differs from the annotation")
        for x in rows:
            print(f"  {x['packet']} {x['field']}: said {x['value']}, truth {x['gold']['value']}")
    print("\nEvery silent error of Satark:")
    for x in r["silent_errors"]:
        print(f"  {x['packet']} {x['field']}: said {x['value']}, truth {x['gold']['value']} ({x['gold']['kind']})")
    for x in r["pages_lost"]:
        print(f"Not evaluated: {x['id']} {x['error']}")


def read_set(name, split):
    path = CORD_FILES[split] if name == "cord" else FUNSD_FILE
    if not path.exists():
        raise SystemExit(f"{path} is missing. {SOURCES[name]}")
    return (read_cord if name == "cord" else read_funsd)(path, split)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="evals.public")
    ap.add_argument("--set", choices=("cord", "funsd"), required=True)
    ap.add_argument("--split", choices=("dev", "test"), default="test")
    ap.add_argument("--limit", type=int, help="only the first pages")
    ap.add_argument("--offline", action="store_true", help="replay recorded replies, no server needed")
    args = ap.parse_args(argv)
    samples = read_set(args.set, args.split)
    load_env()
    client = PatramClient(offline=args.offline)
    try:
        result = run(samples, client, args.limit)
    except CacheMiss as e:
        raise SystemExit(f"This run was never recorded: {e}") from e
    if not result["done"]:
        raise SystemExit("No page could be evaluated")
    r = report(result, client, args.set, args.split)
    show(r)
    out = Path("out/results")
    out.mkdir(parents=True, exist_ok=True)
    partial = r["pages_run"] < r["pages_expected"]
    (out / f"public_{args.set}_{args.split}{'_partial' if partial else ''}.json").write_text(
        json.dumps(r, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
