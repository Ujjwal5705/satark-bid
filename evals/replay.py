"""Repeats an evaluation from recorded replies, without a server.

    python -m evals.replay                 the final runs on the bf16 weights
    python -m evals.replay cord-test       one of them
    python -m evals.replay --folder recorded/4bit   the runs on the 4-bit version
    python -m evals.replay --save cord-test   make a recording after a live run

A recording holds the replies of Patram and the headline numbers of the run. The
replay does all other work again, from opening the files to the final count, and
says whether the numbers are the same.
"""

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from evals import packets, public
from satark.client import CacheMiss, PatramClient, load_env

FOLDER = Path("recorded/full")
RUNS = ("packets-dev", "packets-test", "cord-test", "funsd-test")


def evaluate(name, client):
    """Return (report, function that prints it)."""
    what, split = name.split("-")
    if what == "packets":
        return packets.report(packets.run(split, client), client, split), packets.show
    return public.report(public.run(public.read_set(what, split), client), client, what, split), public.show


def headline(report):
    """Everything that is printed, and one hash over the single answers."""
    single = ("rows", "plain_rows", "packets", "silent_errors", "marks_differ")
    numbers = {k: v for k, v in report.items() if k not in (*single, "calls_fresh", "calls_replayed")}
    answers = json.dumps({k: report[k] for k in single if k in report}, sort_keys=True)
    return json.loads(json.dumps({**numbers, "single answers": hashlib.sha256(answers.encode()).hexdigest()}))


def save(name, client, report, folder):
    unit = "packets" if "packets_run" in report else "pages"
    done, expected = report[f"{unit}_run"], report[f"{unit}_expected"]
    if done != expected:
        raise SystemExit(f"Only {done} of {expected} were evaluated, so this run is not recorded")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.jsonl"
    with path.open("w", encoding="utf-8") as out:
        out.write(json.dumps({"run": name, "model": client.model, "headline": headline(report)}) + "\n")
        for key in sorted(client.used):
            reply = json.loads((client.cache_dir / f"{key}.json").read_text())
            out.write(json.dumps({"id": key, **{k: reply[k] for k in ("text", "seconds", "truncated")}},
                                 ensure_ascii=False) + "\n")
    return path


def unpack(path, folder):
    """Return (client that only knows this recording, its headline numbers)."""
    first, *replies = path.read_text(encoding="utf-8").split("\n")
    first = json.loads(first)
    for line in filter(None, replies):
        reply = json.loads(line)
        (Path(folder) / f"{reply.pop('id')}.json").write_text(json.dumps(reply), encoding="utf-8")
    return PatramClient(model=first["model"], cache_dir=folder, offline=True), first["headline"]


def replay(name, folder):
    """Return True when the numbers are the same as in the recorded run."""
    with tempfile.TemporaryDirectory() as tmp:
        client, before = unpack(folder / f"{name}.jsonl", tmp)
        report, show = evaluate(name, client)
    show(report)
    now = headline(report)
    changed = [k for k in before if before[k] != now.get(k)]
    print(f"\n{name}: " + (f"DIFFERENT from the recorded run in {', '.join(changed)}" if changed
                           else "same numbers as the recorded run"))
    return not changed


def main(argv=None):
    ap = argparse.ArgumentParser(prog="evals.replay")
    ap.add_argument("run", nargs="*", help=f"one or more of {', '.join(RUNS)}")
    ap.add_argument("--save", action="store_true", help="record a finished run instead of repeating one")
    ap.add_argument("--folder", type=Path, default=FOLDER, help="where the recordings are (default %(default)s)")
    args = ap.parse_args(argv)
    unknown = [n for n in args.run if n not in RUNS]
    if unknown:
        raise SystemExit(f"Unknown run {unknown[0]}. Choose from {', '.join(RUNS)}")
    if args.save:
        load_env()
        for name in args.run:
            if name.startswith("funsd"):
                raise SystemExit("The replies on FUNSD repeat its text, and its licence does not let us share that")
            client = PatramClient(offline=True)
            report, _ = evaluate(name, client)
            print("Saved", save(name, client, report, args.folder))
        return
    names = args.run or [n for n in RUNS if (args.folder / f"{n}.jsonl").exists()]
    if not names:
        raise SystemExit(f"There are no recordings in {args.folder}")
    results = {}
    for name in names:
        if not (args.folder / f"{name}.jsonl").exists():
            raise SystemExit(f"There is no recording of {name}")
        print(f"\n=== {name}")
        try:
            results[name] = "same" if replay(name, args.folder) else "DIFFERENT"
        except CacheMiss as e:
            results[name] = f"DIFFERENT, {e}"
        except SystemExit as e:
            results[name] = f"skipped, {e}"
    print("\nSummary")
    for name, outcome in results.items():
        print(f"  {name:14} {outcome}")
    if any(o.startswith("DIFFERENT") or (args.run and o != "same") for o in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
