"""Render the recorded full-search runs; censored points have no imputed metrics."""
import csv
from collections import defaultdict
from pathlib import Path
from statistics import median

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

ROOT = Path(__file__).resolve().parents[1]
METHODS = {"basic": ("Basic", "#242424", "o"), "phase2": ("Interval + pair pruning", "#bd4c00", "s"),
           "shared": ("Shared prefix", "#15698c", "^"), "combined": ("Combined", "#8061ac", "x")}


def main():
    groups = defaultdict(list)
    with (ROOT / "experiments/scaling.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            groups[row["method"], int(row["n"])].append(row)
    fig, axes = plt.subplots(1, 3, figsize=(12.5, 4.3))
    for index, (method, (label, color, marker)) in enumerate(METHODS.items()):
        for ax, field, title in zip(axes, ("pairs", "calls", "elapsed_ms"),
                                    ("Visited path pairs", "SMT checks", "Elapsed time (ms)")):
            xs, ys = [], []
            for n in range(9):
                completed = [r for r in groups[method, n] if r["status"] == "UNSAT"]
                if len(completed) == len(groups[method, n]) and completed:
                    xs.append(n + (index-1.5)*0.038)
                    ys.append(median(float(r[field]) for r in completed))
            ax.plot(xs, ys, marker=marker, color=color, label=label, linewidth=1.5, markersize=4)
            ax.set(title=title, xlabel="Independent common branches", yscale="log")
            ax.xaxis.set_major_locator(MaxNLocator(integer=True))
            ax.grid(alpha=.2)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=4, frameon=False)
    fig.text(.5, .015, "Median of completed trial groups. Groups with any timeout are omitted; see raw CSV for status.",
             ha="center", fontsize=9)
    fig.tight_layout(rect=(0, .07, 1, .88))
    fig.savefig(ROOT / "docs/scaling.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    main()
