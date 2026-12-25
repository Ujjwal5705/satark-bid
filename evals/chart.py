"""Draws the results chart of the README and the write-up.

    python -m evals.chart [folder with the reports]

It reads the reports in out/results, so run the three evaluations first.
"""

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

RESULTS = Path("out/results")
TARGET = Path("docs/results.png")
SETS = (("packets_test", "Tender packets"), ("public_cord_test", "CORD v2 receipts"), ("public_funsd_test", "FUNSD forms"))
ORANGE, BLUE = "#f47230", "#257de0"
INK, SOFT, GRID = "#191919", "#666666", "#e4e4e4"
# where the name of each step sits next to its dot, in points
PLACES = {"one read": (9, 0), "+ checks": (0, 11), "+ second look": (22, 26), "full system": (18, 10)}


def load(folder=RESULTS):
    return {name: json.loads((Path(folder) / f"{name}.json").read_text(encoding="utf-8")) for name, _ in SETS}


def version(reports):
    """Which weights gave these numbers, taken from the reports themselves."""
    names = {"4-bit" if "4bit" in r["model"] else "bf16" for r in reports.values()}
    if len(names) > 1:
        raise SystemExit("These reports come from different versions of the model")
    return names.pop()


def plain_axes(ax, title):
    ax.set_title(title, loc="left", fontsize=10.5, color=INK, pad=24)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(length=0, labelsize=9, labelcolor=SOFT)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.yaxis.set_major_formatter(lambda v, _: f"{v:.0f}%")


def bars(ax, reports):
    plain_axes(ax, f"Wrong values among accepted answers, {version(reports)}")
    for who, colour, name, shift in (("plain", ORANGE, "Plain Patram", -0.16), ("satark", BLUE, "Satark", 0.16)):
        rates = [100 * reports[key][who]["silent_errors"] / reports[key][who]["accepted"] for key, _ in SETS]
        spots = [i + shift for i in range(len(SETS))]
        ax.bar(spots, rates, width=0.29, color=colour, label=name)
        for x, rate in zip(spots, rates):
            ax.annotate(f"{rate:.1f}%", (x, rate), (0, 3), textcoords="offset points", ha="center", fontsize=9, color=INK)
    ax.set_xticks(range(len(SETS)), [label for _, label in SETS])
    ax.set_ylim(0, 20)
    ax.set_yticks(range(0, 21, 5))
    ax.legend(loc="lower left", bbox_to_anchor=(-0.02, 1.0), ncols=2, frameon=False, fontsize=9, labelcolor=SOFT,
              handlelength=0.9, handleheight=0.9, borderaxespad=0.1)


def steps(ax, reports):
    report = reports["packets_test"]
    plain_axes(ax, f"Tender packets: errors against work for a person, {version(reports)}")
    dots = [("Plain Patram", report["plain"], ORANGE, (9, 0))]
    dots += [(name, step, BLUE, PLACES[name]) for name, step in report["steps"].items()]
    for name, step, colour, place in dots:
        spot = 100 * step["sent_to_person"], 100 * step["silent_error_rate"]
        ax.plot(*spot, "o", markersize=9, color=colour, markeredgecolor="white", markeredgewidth=1.5, clip_on=False, zorder=3)
        line = {"arrowstyle": "-", "color": SOFT, "linewidth": 0.7, "shrinkB": 5} if name in ("+ second look", "full system") else None
        ax.annotate(name[0].upper() + name[1:], spot, place, textcoords="offset points", fontsize=9, color=INK,
                    va="center", ha="center" if place[0] == 0 else "left", arrowprops=line)
    ax.set_xlim(-2, 62)
    ax.set_ylim(0, 10)
    ax.xaxis.set_major_formatter(lambda v, _: f"{v:.0f}%")
    ax.set_xlabel("Share of fields sent to a person", fontsize=9, color=SOFT)
    ax.text(0, 1.03, "Share of accepted values that are wrong", transform=ax.transAxes, fontsize=9, color=SOFT)


def main():
    reports = load(*sys.argv[1:2])
    plt.rcParams["font.family"] = ["Helvetica", "Arial", "DejaVu Sans"]
    fig, (left, right) = plt.subplots(1, 2, figsize=(10, 3.7), gridspec_kw={"wspace": 0.16})
    bars(left, reports)
    steps(right, reports)
    fig.savefig(TARGET, dpi=200, bbox_inches="tight", facecolor="white")
    print("Saved", TARGET)


if __name__ == "__main__":
    main()
