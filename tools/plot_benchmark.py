"""Plot held-out planner results emitted by vector-db bench-real."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from matplotlib import pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import PercentFormatter


def draw(
    source: Path, output: Path, title: str, target: float
) -> None:
    with source.open(encoding="utf-8", newline="") as records:
        rows = [
            row
            for row in csv.DictReader(line for line in records if not line.startswith("#"))
            if row["split"] == "evaluation"
        ]
    methods = {
        "exact"       : ("Exact", "#43516A"),
        "fixed_graph" : ("Fixed HNSW", "#B35A16"),
        "planner"     : ("Planner", "#007A70"),
    }
    figure, (latency, recall) = plt.subplots(2, 1, figsize=(8.6, 6.2), sharex=True)
    figure.suptitle(title, fontweight="bold", fontsize=16)
    ticks = sorted({int(row["requested_percent"]) for row in rows})
    for method, (label, color) in methods.items():
        series = sorted(
            (row for row in rows if row["method"] == method),
            key=lambda row: int(row["requested_percent"]),
        )
        if not series:
            raise ValueError(f"Missing evaluation rows for {method}.")
        x = [int(row["requested_percent"]) for row in series]
        emphasis = 2.3 if method == "planner" else 1.5
        for panel, values in (
            (latency, [float(row["p95_us"]) for row in series]),
            (recall, [float(row["recall_at_10"]) for row in series]),
        ):
            panel.plot(x, values, label=label, color=color, linewidth=emphasis)
            if method == "planner":
                for point, value, row in zip(x, values, series, strict=True):
                    marker = "D" if int(row["ef"]) > 0 else "s"
                    panel.scatter(point, value, marker=marker, color=color, s=35, zorder=4)

    recall.axhline(target, color="#746B79", linestyle=":", linewidth=1.3)
    recall.yaxis.set_major_formatter(PercentFormatter(1))
    recall.set_ylim(bottom=0, top=1.05)
    latency.set_ylim(bottom=0)
    latency.set_ylabel("p95 query latency (µs)")
    recall.set_ylabel("Mean recall@10")
    recall.set_xlabel("Corpus eligible for the query")
    recall.set_xscale("log")
    recall.set_xticks(ticks, [f"{percent}%" for percent in ticks])
    recall.minorticks_off()
    for axis in (latency, recall):
        axis.spines[["top", "right"]].set_visible(False)
        axis.grid(axis="y", color="#E2E5EB")
        axis.set_axisbelow(True)

    handles, labels = latency.get_legend_handles_labels()
    handles.extend([
        Line2D([], [], color="#007A70", marker="s", linestyle="none"),
        Line2D([], [], color="#007A70", marker="D", linestyle="none"),
        Line2D([], [], color="#746B79", linestyle=":"),
    ])
    labels.extend(["Planner chose exact", "Planner chose HNSW", f"{target:.0%} recall target"])
    figure.legend(handles, labels, loc="upper center", ncol=3, frameon=False,
                  bbox_to_anchor=(0.5, 0.94))
    figure.subplots_adjust(top=0.81, left=0.13, right=0.96, bottom=0.1, hspace=0.14)
    figure.savefig(output, dpi=180)
    plt.close(figure)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--title", default="Vector search on held-out queries")
    parser.add_argument("--target", type=float, default=0.95)
    args = parser.parse_args()
    if not 0 < args.target <= 1:
        parser.error("--target must be greater than 0 and at most 1")
    draw(args.source, args.output, args.title, args.target)


if __name__ == "__main__":
    main()
