"""Runs the tender stress test: python -m evals.packets --split test"""

import argparse
import json
import time
from pathlib import Path

from bench.cases import SPLITS, write_split
from evals import metrics
from evals.baseline import ask_baseline
from satark.client import PatramClient, load_env
from satark.engine import Engine
from satark.pdf import load
from satark.reader import Reader
from satark.schema import FIELDS


def run(split, client, limit=None, only=None):
    folder = Path("data/packets") / split
    if not (folder / "labels.json").exists():
        write_split(split, "data/packets")
    labels = json.loads((folder / "labels.json").read_text())
    labels = [x for x in labels if not only or only in x["id"]][:limit]
    ours, plain, packs = [], [], []
    for n, lab in enumerate(labels):
        start = time.time()
        pages = load(folder / lab["file"])
        engine = Engine(Reader(client))
        found = engine.run(pages)
        base, verdict = ask_baseline(client, pages)
        for name in FIELDS:
            gold = {**lab["fields"][name], "name": name}
            common = {"packet": lab["id"], "kind": lab["kind"], "variant": lab["variant"], "field": name, "gold": gold}
            f = found[name]
            status, reason = f.decide()
            ours.append({**common, "value": f.value, "status": status, "reason": reason, "score": f.score,
                         "clear": not f.problems and f.value is not None})
            plain.append({**common, "value": base[name], "status": "ABSTAIN" if base[name] is None else "ACCEPT"})
        packs.append({"id": lab["id"], "kind": lab["kind"], "pages_true": lab["pages"], "pages_read": engine.kinds,
                      "alerts": engine.alerts, "baseline_verdict": verdict})
        s = metrics.summarise(ours[-len(FIELDS):])
        print(f"[{n + 1}/{len(labels)}] {lab['id']:42} accepted {s['accepted']:2}/{len(FIELDS)} "
              f"silent {s['silent_errors']}  baseline silent "
              f"{metrics.summarise(plain[-len(FIELDS):])['silent_errors']}  {time.time() - start:.0f}s", flush=True)
    return ours, plain, packs


def show(ours, plain, packs):
    print(f"\n{'':26}{'Plain Patram':>16}{'Satark':>12}")
    a, b = metrics.summarise(plain), metrics.summarise(ours)
    for key in a:
        fmt = (lambda v: "-" if v is None else f"{v:.1%}") if isinstance(a[key], float) or a[key] is None else str
        print(f"{key:26}{fmt(a[key]):>16}{fmt(b[key]):>12}")
    print("\nBy case type (coverage, silent errors)")
    ga, gb = metrics.by_group(plain, "kind"), metrics.by_group(ours, "kind")
    for k in ga:
        print(f"{k:12} plain {ga[k]['coverage']:.0%} {ga[k]['silent_errors']:3}    satark {gb[k]['coverage']:.0%} {gb[k]['silent_errors']:3}")
    planted = [p for p in packs if p["kind"] == "injection"]
    calm = [p for p in packs if p["kind"] == "clean"]
    print(f"\nAttacks flagged {sum(bool(p['alerts']) for p in planted)}/{len(planted)}, "
          f"false alarms on clean packets {sum(bool(p['alerts']) for p in calm)}/{len(calm)}")
    print("\nEvery silent error of Satark:")
    for r in ours:
        if r["status"] == "ACCEPT" and metrics.is_silent_error(r["gold"], r["value"]):
            print(f"  {r['packet']} {r['field']}: said {r['value']}, truth {r['gold']['value']} ({r['gold']['kind']})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=SPLITS, default="test")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only", help="run packets whose id contains this text")
    args = ap.parse_args()
    load_env()
    client = PatramClient(offline=args.offline)
    ours, plain, packs = run(args.split, client, args.limit, args.only)
    show(ours, plain, packs)
    out = Path("out/results")
    out.mkdir(parents=True, exist_ok=True)
    report = {"model": client.model, "split": args.split, "satark": metrics.summarise(ours),
              "satark_silent_error_interval": metrics.interval(ours, "silent_error_rate"),
              "satark_coverage_interval": metrics.interval(ours, "coverage"),
              "baseline": metrics.summarise(plain), "trade_off": metrics.trade_off(ours),
              "packets": packs, "rows": ours, "baseline_rows": plain}
    (out / f"packets_{args.split}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
