"""Usage: python -m satark packet.pdf [--json report.json]"""

import argparse
import json
import sys
from pathlib import Path

from satark.client import ModelError, PatramClient, load_env
from satark.engine import THRESHOLD, Engine, eligibility
from satark.pdf import load
from satark.reader import Reader
from satark.schema import FIELDS


def scrutinise(source, client, threshold=THRESHOLD):
    engine = Engine(Reader(client))
    found = engine.run(load(source))
    fields = []
    for name, f in found.items():
        status, reason = f.decide(threshold)
        fields.append({"field": name, "label": FIELDS[name][2], "value": f.value, "printed": f.raw,
                       "status": status, "reason": reason, "score": f.score,
                       "page": None if f.page is None else f.page + 1})
    return {"pages": engine.kinds, "fields": fields, "eligibility": eligibility(found, threshold),
            "alerts": engine.alerts}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="satark", description="Scrutinise a tender packet with Patram 1.5")
    ap.add_argument("packet", help="PDF or image")
    ap.add_argument("--json", help="also write the full report here")
    ap.add_argument("--offline", action="store_true", help="only use recorded replies")
    args = ap.parse_args(argv)
    load_env()
    try:
        report = scrutinise(args.packet, PatramClient(offline=args.offline))
    except ModelError as e:
        sys.exit(f"Patram could not be reached: {e}")
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2, ensure_ascii=False))
    for a in report["alerts"]:
        print(f"ALERT page {a['page']}: {a['type']}: {a['text']}")
    for f in report["fields"]:
        page = f"p{f['page']}" if f["page"] else "-"
        print(f"{f['status']:8} {f['label']:34} {str(f['value'] if f['value'] is not None else '-'):38} {page:4} {f['reason']}")
    for r in report["eligibility"]:
        met = {True: "met", False: "NOT met", None: "unknown"}[r["met"]]
        print(f"{r['status']:8} rule: {r['rule']:28} {met}")


if __name__ == "__main__":
    main()
