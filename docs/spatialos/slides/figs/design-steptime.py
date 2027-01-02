"""Computing time of the kernel per time step against UAVs airborne: figs/design-steptime.pdf of the deck design.tex.

Run from the repo root: uv run python docs/spatialos/slides/figs/design-steptime.py
Input: runs/main/<scenario>_<condition>_<seed>/timeline.csv, the runs of reports/report.md (not in git, so
`build.sh design` uses the committed PDF). Same rows as reports/tick_time_vs_airborne.png, with the terms of the slides.
"""
import csv
from pathlib import Path

import matplotlib

matplotlib.use("pdf")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter

# colours of figstyle.tex; plots.py is not imported because it draws every figure of the other decks
FIGS = Path(__file__).resolve().parent
INK, REUSE = "#202124", "#5F6368"
SCENARIO_NAME = {"s_small": "S", "s1k": "M", "s10k": "L"}
RUNS = FIGS.parents[3] / "runs/main"
COLOURS = {"A": "#9AA0A6", "B": "#C98A00", "C": "#2F6DB5", "D": "#2A8C6E", "E": "#B3261E"}
MARKERS = {"s_small": "o", "s1k": "^", "s10k": "s"}
plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": ["Liberation Sans", "Arial", "Helvetica", "DejaVu Sans"],
                     "font.size": 8, "axes.spines.top": False, "axes.spines.right": False, "axes.linewidth": 0.6,
                     "legend.frameon": False, "legend.handletextpad": 0.2, "legend.columnspacing": 0.8})
STRIDE = 12   # every 12th time step, and the slowest of each run


def timeline(path: Path) -> tuple[np.ndarray, np.ndarray]:
    with open(path, newline="") as f:
        rows = [(float(r["airborne"]), 1000.0 * float(r["tick_wall_s"])) for r in csv.DictReader(f)]
    data = np.array(rows)
    keep = np.union1d(np.arange(0, len(data), STRIDE), data[:, 1].argmax())
    return data[keep, 0], data[keep, 1]


def main() -> None:
    fig, ax = plt.subplots(figsize=(96 / 25.4, 50 / 25.4))
    for scenario, marker in MARKERS.items():
        for condition, colour in COLOURS.items():
            for seed in (1, 2, 3):
                x, y = timeline(RUNS / f"{scenario}_{condition}_{seed}" / "timeline.csv")
                ax.scatter(x, y, s=5, marker=marker, color=colour, alpha=0.6, linewidths=0, rasterized=True)
    ax.axhline(1000.0, color=INK, linestyle="--", linewidth=0.8)
    ax.text(11900, 1200, "real time: 1 s", ha="right", va="bottom")
    ax.text(1000, 500, "D, E: with reservations", va="center")
    ax.text(2700, 130, "A, B, C: without reservations", va="center")
    ax.set_yscale("log")
    ax.set_ylim(0.1, 4000)
    ax.set_xlim(-150, 12000)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.10g}"))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.set_xlabel("UAVs airborne")
    ax.set_ylabel("Computing time per step (ms)")
    dot = {"linestyle": "none", "markersize": 4, "markeredgewidth": 0}
    handles = [Line2D([], [], marker="o", color=c, label=n, **dot) for n, c in COLOURS.items()]
    handles += [Line2D([], [], marker=m, color=REUSE, label=f"scenario {SCENARIO_NAME[s]}", **dot)
                for s, m in MARKERS.items()]
    ax.legend(handles=handles, loc="lower right", ncol=2, fontsize=7.5)
    fig.savefig(FIGS / "design-steptime.pdf", dpi=400, bbox_inches="tight", pad_inches=0.01)


if __name__ == "__main__":
    main()
