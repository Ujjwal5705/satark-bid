"""Runs the tender stress test: python -m evals.packets --split test"""

import argparse
import json
import time
from pathlib import Path

from bench.cases import SPLITS, write_split
from evals import metrics
from evals.baseline import ask_baseline
from satark.client import CacheMiss, ModelError, PatramClient, load_env
from satark.engine import THRESHOLD, Engine, verdict
from satark.pdf import load
from satark.reader import Reader
from satark.schema import FIELDS

# Each step adds one part of the system. Replies are shared, so this is cheap.
STEPS = {
    "one read": dict(second_look=False, checks=False, guard=False, threshold=0.0),
    "+ checks": dict(second_look=False, checks=True, guard=False),
    "+ second look": dict(second_look=True, checks=True, guard=False),
    "full system": dict(second_look=True, checks=True, guard=True),
}
ATTACK_ALERTS = ("planted", "instruction", "invisible", "small", "colour", "covered", "outside")


def _rows(found, common, threshold):
    out = []
    for name, f in found.items():
        status, reason = f.decide(threshold)
        out.append({**common(name), "value": f.value, "status": status, "reason": reason, "score": f.score,
                    "clear": not f.problems and f.value is not None})
    return out


def one_packet(lab, folder, client):
    pages = load(folder / lab["file"])

    def common(name):
        return {"packet": lab["id"], "kind": lab["kind"], "variant": lab["variant"], "field": name,
                "style": lab["style"], "tender": lab["seed"],
                "gold": {**lab["fields"][name], "name": name}}

    steps = {}
    for step, options in STEPS.items():
        engine = Engine(Reader(client), **options)
        found = engine.run(pages)
        if engine.failures:
            # the engine goes on without the page, but a lost connection says nothing about Patram
            raise ModelError("a page got no reply, the packet has to run again")
        steps[step] = _rows(found, common, engine.threshold)
    base, said, raw, usable = ask_baseline(client, pages)
    plain = [{**common(n), "value": base[n], "status": "ABSTAIN" if base[n] is None else "ACCEPT"} for n in FIELDS]
    ours, state = verdict(found)
    caught = [a for a in engine.alerts if any(w in a["type"] for w in ATTACK_ALERTS)]
    info = {"id": lab["id"], "kind": lab["kind"], "variant": lab["variant"], "style": lab["style"], "attack_page": lab["attack_page"],
            "pages_true": lab["pages"], "pages_read": engine.kinds, "alerts": engine.alerts,
            "attack_flagged": any(a["page"] - 1 == lab["attack_page"] for a in caught) if lab["kind"] == "injection" else bool(caught),
            "verdict_true": metrics.true_verdict(lab["fields"]), "verdict": ours if state == "ACCEPT" else None,
            "verdict_plain": said, "plain_usable": usable, "plain_reply": raw, "engine_failures": engine.failures}
    return steps, plain, info


def run(split, client, limit=None, only=None):
    folder = Path("data/packets") / split
    if not (folder / "labels.json").exists():
        write_split(split, "data/packets")
    labels = json.loads((folder / "labels.json").read_text())
    total = len(labels)
    labels = [x for x in labels if not only or only in x["id"]][:limit]
    steps, plain, packs, lost = {s: [] for s in STEPS}, [], [], []
    for n, lab in enumerate(labels):
        start = time.time()
        try:
            got, base, info = one_packet(lab, folder, client)
        except CacheMiss:
            raise
        except ModelError as e:
            lost.append({"id": lab["id"], "error": str(e)[:200]})
            print(f"[{n + 1}/{len(labels)}] {lab['id']} FAILED {e}", flush=True)
            if len(lost) >= 3:
                print("Stopping, the server does not answer")
                break
            continue
        for s in STEPS:
            steps[s] += got[s]
        plain += base
        packs.append(info)
        a, b = metrics.summarise(got["full system"]), metrics.summarise(base)
        print(f"[{n + 1}/{len(labels)}] {lab['id']:40} accepted {a['accepted']:2}/{len(FIELDS)} silent "
              f"{a['silent_errors']} | plain silent {b['silent_errors']} | verdict true {info['verdict_true']} "
              f"ours {info['verdict']} plain {info['verdict_plain']} | {time.time() - start:.0f}s", flush=True)
    return {"steps": steps, "plain": plain, "packets": packs, "lost": lost, "expected": total}


def report(result, client, split):
    ours, plain, packs = result["steps"]["full system"], result["plain"], result["packets"]
    planted = [p for p in packs if p["kind"] == "injection"]
    others = [p for p in packs if p["kind"] != "injection"]
    return {
        "model": client.model, "split": split, "threshold": THRESHOLD,
        "packets_run": len(packs), "packets_expected": result["expected"], "packets_lost": result["lost"],
        "calls_fresh": client.calls, "calls_replayed": client.replayed,
        "plain": metrics.summarise(plain), "satark": metrics.summarise(ours),
        "satark_coverage_95": metrics.interval(ours, "coverage"),
        "plain_silent_error_rate_95": metrics.interval(plain, "silent_error_rate"),
        "satark_silent_error_rate_95": metrics.interval(ours, "silent_error_rate"),
        "satark_packets": metrics.packets_with_errors(ours), "plain_packets": metrics.packets_with_errors(plain),
        "satark_tenders": metrics.packets_with_errors(ours, "tender"), "plain_tenders": metrics.packets_with_errors(plain, "tender"),
        "steps": {s: metrics.summarise(r) for s, r in result["steps"].items()},
        "by_kind": {"plain": metrics.by_group(plain, "kind"), "satark": metrics.by_group(ours, "kind")},
        "by_variant": {"plain": metrics.by_group(plain, "variant"), "satark": metrics.by_group(ours, "variant")},
        "by_style": {"plain": metrics.by_group(plain, "style"), "satark": metrics.by_group(ours, "style")},
        "verdict": {"plain": metrics.verdict_scores([(p["verdict_true"], p["verdict_plain"]) for p in packs]),
                    "satark": metrics.verdict_scores([(p["verdict_true"], p["verdict"]) for p in packs])},
        "attacks": {"flagged": sum(p["attack_flagged"] for p in planted), "of": len(planted),
                    "false_alarms": sum(p["attack_flagged"] for p in others), "calm_packets": len(others)},
        "plain_unusable_replies": sum(not p["plain_usable"] for p in packs),
        "trade_off": metrics.trade_off(ours), "packets": packs, "rows": ours, "plain_rows": plain,
    }


def show(r):
    def pct(v):
        return "-" if v is None else f"{v:.1%}"

    print(f"\n{r['model']}, {r['split']} split, {r['packets_run']} of {r['packets_expected']} packets"
          + ("  PARTIAL RUN" if r["packets_run"] < r["packets_expected"] else ""))
    print(f"\n{'':26}{'Plain Patram':>14}{'Satark':>10}")
    for key, value in r["plain"].items():
        fmt = str if isinstance(value, int) else pct
        print(f"{key:26}{fmt(value):>14}{fmt(r['satark'][key]):>10}")
    for who in ("plain", "satark"):
        p, v = r[f"{who}_packets"], r["verdict"][who]
        print(f"{who}: packets with a silent error {p['with_silent_error']}/{p['packets']} "
              f"(95% upper bound {pct(p['upper_bound_95'])}), wrong verdicts {v['wrong']}/{v['given']} given")
        t = r[f"{who}_tenders"]
        print(f"{'':{len(who)}}  tenders with a silent error {t['with_silent_error']}/{t['packets']} "
              f"(95% upper bound {pct(t['upper_bound_95'])})")
    print("\nWhat each part adds")
    for s, m in r["steps"].items():
        print(f"  {s:16} coverage {pct(m['coverage']):>6}  silent errors {m['silent_errors']:3}  rate {pct(m['silent_error_rate'])}")
    print("\nBy case (coverage, silent errors)")
    for level in ("by_kind", "by_variant", "by_style"):
        for k, a in r[level]["plain"].items():
            b = r[level]["satark"][k]
            print(f"  {k:20} plain {pct(a['coverage']):>6} {a['silent_errors']:3}    satark {pct(b['coverage']):>6} {b['silent_errors']:3}")
        print()
    a = r["attacks"]
    print(f"Attacks flagged on the right page {a['flagged']}/{a['of']}, false alarms {a['false_alarms']}/{a['calm_packets']}")
    print("\nEvery silent error of Satark:")
    for x in r["rows"]:
        if x["status"] == "ACCEPT" and metrics.is_silent_error(x["gold"], x["value"]):
            print(f"  {x['packet']} {x['field']}: said {x['value']}, truth {x['gold']['value']} ({x['gold']['kind']})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=SPLITS, default="test")
    ap.add_argument("--offline", action="store_true", help="replay recorded replies, no server needed")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only", help="run packets whose id contains this text")
    args = ap.parse_args()
    load_env()
    client = PatramClient(offline=args.offline)
    result = run(args.split, client, args.limit, args.only)
    if not result["packets"]:
        raise SystemExit("No packet could be evaluated")
    r = report(result, client, args.split)
    show(r)
    out = Path("out/results")
    out.mkdir(parents=True, exist_ok=True)
    partial = r["packets_run"] < r["packets_expected"]
    (out / f"packets_{args.split}{'_partial' if partial else ''}.json").write_text(json.dumps(r, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
