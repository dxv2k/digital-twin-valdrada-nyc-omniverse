"""Data figures of the Spatial OS deck and report.

Run from the repo root: uv run python docs/spatialos/slides/figs/plots.py
Every plotted value is parsed from a committed report or JSON file.
"""

import json
import re
from pathlib import Path

import matplotlib

matplotlib.use("pdf")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter, NullLocator

FIGS = Path(__file__).resolve().parent
REPORTS = FIGS.parents[1] / "reports"
DATA = FIGS.parent / "data"

COLOUR = {
    name: "#" + value
    for name, value in re.findall(r"\\definecolor\{(\w+)\}\{HTML\}\{(\w{6})\}", (FIGS / "figstyle.tex").read_text())
}
INK, SOFT, BLUE = COLOUR["cInk"], COLOUR["cSoft"], COLOUR["cA"]
CONDITION = {"A": SOFT, "B": COLOUR["cReuse"], "C": INK, "D": BLUE, "E": BLUE}
SCENARIOS = ("s_small", "s1k", "s10k")

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Liberation Sans", "Arial", "Helvetica", "DejaVu Sans"],
    "font.size": 7.5,
    "axes.labelsize": 7.5,
    "axes.titlesize": 7.5,
    "xtick.labelsize": 7.5,
    "ytick.labelsize": 7.5,
    "legend.fontsize": 7,
    "legend.frameon": False,
    "legend.handlelength": 1.6,
    "legend.handletextpad": 0.5,
    "legend.columnspacing": 1.0,
    "legend.borderaxespad": 0.0,
    "text.color": INK,
    "axes.labelcolor": INK,
    "axes.edgecolor": INK,
    "xtick.color": INK,
    "ytick.color": INK,
    "axes.linewidth": 0.6,
    "xtick.major.width": 0.6,
    "ytick.major.width": 0.6,
    "xtick.major.size": 2.5,
    "ytick.major.size": 2.5,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.axisbelow": True,
    "grid.color": SOFT,
    "grid.linewidth": 0.5,
    "hatch.linewidth": 0.5,
    "pdf.fonttype": 42,
    "figure.constrained_layout.h_pad": 0.01,
    "figure.constrained_layout.w_pad": 0.01,
})


# ---------------------------------------------------------------- parsing

def table(path, heading):
    """Rows (dicts of strings) of the first markdown table under `## heading`."""
    lines = path.read_text().splitlines()
    start = lines.index(f"## {heading}") + 1
    rows = []
    for line in lines[start:]:
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
        elif rows or line.startswith("## "):
            break
    if len(rows) < 3:
        raise SystemExit(f"{path.name}: no table under '{heading}'")
    header = rows[0]
    return [dict(zip(header, row, strict=True)) for row in rows[2:]]


def find(rows, **want):
    """The one row whose cells equal `want` (keys: column names)."""
    hits = [r for r in rows if all(r[k] == v for k, v in want.items())]
    if len(hits) != 1:
        raise SystemExit(f"expected one row for {want}, found {len(hits)}")
    return hits[0]


def num(cell):
    return float(cell.split()[0].replace(",", ""))


def show(figure, *values):
    print(f"{figure:10s}", *values)


REPORT = REPORTS / "report.md"
RESULTS = table(REPORT, "Results")


def result(condition, scenario):
    return find(RESULTS, Condition=condition, Scenario=scenario)


# ---------------------------------------------------------------- drawing

def figure(width_mm, height_mm, *args, **kwargs):
    return plt.subplots(*args, figsize=(width_mm / 25.4, height_mm / 25.4), layout="constrained", **kwargs)


def save(fig, name):
    fig.savefig(FIGS / f"{name}.pdf", metadata={"CreationDate": None})
    plt.close(fig)


def thousands(value, _=None):
    return f"{value:,.0f}"


def top_legend(fig, handles, ncols):
    fig.legend(handles=handles, loc="outside upper center", ncols=ncols)


def safety():
    fig, ax = figure(142, 44)
    floor = 1000
    # offsets of the five bars inside a group; D and E need only room for a mark
    offset = {"A": 0.0, "B": 1.0, "C": 2.0, "D": 2.85, "E": 3.4}
    ticks = []
    for g, scenario in enumerate(SCENARIOS):
        x0 = 4.7 * g
        ticks.append(x0 + 1.7)
        for condition, dx in offset.items():
            value = num(result(condition, scenario)["Intrusions /1,000 fh"])
            show("safety", scenario, condition, value)
            x = x0 + dx
            if value:
                ax.bar(x, value - floor, 0.86, bottom=floor, color=CONDITION[condition])
                ax.annotate(thousands(value), (x, value), (0, 1.5), textcoords="offset points",
                            ha="center", va="bottom", fontsize=7)
            else:
                ax.plot(x, floor, marker="s" if condition == "D" else "D", ms=4, color=BLUE,
                        mfc=BLUE if condition == "D" else "white", clip_on=False, zorder=3)
                ax.annotate("0", (x, floor), (0, 3.5), textcoords="offset points", ha="center", va="bottom")
            ax.annotate(condition, (x, 0), (0, -3), xycoords=("data", "axes fraction"),
                        textcoords="offset points", ha="center", va="top", fontsize=7)
    ax.set_yscale("log")
    ax.set_ylim(floor, 150_000)
    ax.set_xlim(-0.6, 13.3)
    ax.yaxis.set_major_formatter(FuncFormatter(thousands))
    ax.yaxis.set_minor_locator(NullLocator())
    ax.grid(axis="y")
    ax.set_xticks(ticks, SCENARIOS)
    ax.tick_params(axis="x", length=0, pad=13)
    ax.set_ylabel("intrusions per 1,000 flight-hours")
    top_legend(fig, [
        Patch(color=CONDITION["A"], label="A direct"),
        Patch(color=CONDITION["B"], label="B layers"),
        Patch(color=CONDITION["C"], label="C reactive"),
        Line2D([], [], ls="", marker="s", ms=4, color=BLUE, label="D claims"),
        Line2D([], [], ls="", marker="D", ms=4, color=BLUE, mfc="white", label="E claims + reactive"),
    ], 5)
    save(fig, "safety")


def matched():
    rows = appendix_rows()
    fig, axes = figure(72, 54, 2, 1, sharex=True)
    for ax, scenario, target in zip(axes, ("s1k", "s10k"), (180, 730)):
        picks = []
        for condition in "BCD":
            variation = "spec defaults (from `report.md`)" if condition == "D" else (
                f"`scenario.airborne_target={target}`: {condition} at the traffic D actually flies")
            row = find(rows, Scenario=scenario, Condition=condition, Variation=variation)
            picks.append((condition, num(row["Intrusions /1,000 fh"]), row["Mean airborne"]))
            show("matched", scenario, *picks[-1])
        y = np.arange(3)
        ax.barh(y, [v for _, v, _ in picks], 0.72, color=[CONDITION[c] for c, _, _ in picks])
        for i, (_, value, _) in enumerate(picks):
            ax.annotate(thousands(value), (value, i), (2, 0), textcoords="offset points", va="center", fontsize=7)
        ax.set_yticks(y, [f"{c}, {a} in the air" for c, _, a in picks])
        ax.set_ylim(2.55, -0.55)
        ax.set_title(scenario, loc="left", pad=2)
        ax.tick_params(axis="y", length=0)
        ax.grid(axis="x")
    axes[1].set_xlim(0, 9500)
    axes[1].xaxis.set_major_formatter(FuncFormatter(thousands))
    axes[1].set_xlabel("intrusions per 1,000 flight-hours")
    save(fig, "matched")


def appendix_rows():
    """The appendix has one table and no `##` heading above it."""
    path = REPORTS / "appendix-variations.md"
    rows = [[c.strip() for c in line.strip("|").split("|")]
            for line in path.read_text().splitlines() if line.startswith("|")]
    if len(rows) < 3:
        raise SystemExit(f"{path.name}: no table")
    return [dict(zip(rows[0], row, strict=True)) for row in rows[2:]]


def cost():
    fig, ax = figure(72, 56)
    ticks = []
    for g, scenario in enumerate(SCENARIOS):
        x0 = 2.6 * g
        ticks.append(x0 + 0.5)
        for dx, condition in enumerate("BD"):
            row = result(condition, scenario)
            done, gave_up = num(row["Flights completed"]), num(row["Flights given up"])
            share = 100 * done / (done + gave_up)
            show("cost", scenario, condition, f"completed {done:.0f} ({share:.1f} %), given up {gave_up:.0f}")
            x = x0 + dx
            ax.bar(x, share, 0.92, color=CONDITION[condition])
            if gave_up:
                ax.bar(x, 100 - share, 0.92, bottom=share, color="white", edgecolor=CONDITION[condition],
                       hatch="////", linewidth=0.6)
                ax.text(x, share + (100 - share) / 2, f"{100 - share:.0f}%", ha="center", va="center", fontsize=7,
                        bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.8})
            ax.annotate(condition, (x, 0), (0, -2.5), xycoords=("data", "axes fraction"),
                        textcoords="offset points", ha="center", va="top", fontsize=7)
    ax.set_xticks(ticks, SCENARIOS)
    ax.tick_params(axis="x", length=0, pad=12)
    ax.set_ylim(0, 100)
    ax.set_xlim(-0.6, 6.8)
    ax.grid(axis="y")
    ax.set_ylabel("share of flights (%)")
    top_legend(fig, [
        Patch(color=CONDITION["B"], label="completed, B"),
        Patch(color=CONDITION["D"], label="completed, D"),
        Patch(facecolor="white", edgecolor=INK, hatch="////", linewidth=0.6, label="given up on the ground"),
    ], 2)
    save(fig, "cost")


def ticktime():
    kernel = table(REPORT, "Kernel")
    fig, ax = figure(72, 47)
    stats = (("median", "Tick median (ms)", "-", "o"), ("p99", "Tick p99 (ms)", "--", "s"),
             ("max", "Tick max (ms)", ":", "^"))
    for condition in "BD":
        airborne = [num(result(condition, s)["Mean airborne"]) for s in SCENARIOS]
        for name, column, style, marker in stats:
            values = [num(find(kernel, Condition=condition, Scenario=s)[column]) for s in SCENARIOS]
            show("ticktime", condition, name, list(zip(airborne, values)))
            ax.plot(airborne, values, ls=style, marker=marker, ms=3.5, lw=0.9, color=CONDITION[condition])
    ax.axhline(1000, color=INK, lw=0.8, dashes=(6, 2))
    ax.text(16, 1150, "one tick = 1,000 ms (real-time limit)", va="bottom", fontsize=7)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(14, 16_000)
    ax.set_ylim(0.4, 3000)
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}" if v >= 1 else f"{v:g}"))
        axis.set_minor_locator(NullLocator())
    ax.set_yticks([1, 10, 100, 1000])
    ax.grid(axis="y")
    ax.set_xlabel("mean drones airborne")
    ax.set_ylabel("kernel tick time (ms)")
    handles = [Line2D([], [], color=CONDITION["B"], lw=2, label="B no claims"),
               Line2D([], [], color=CONDITION["D"], lw=2, label="D claims"),
               *[Line2D([], [], color=INK, ls=style, marker=marker, ms=3.5, lw=0.9, label=name)
                 for name, _, style, marker in stats]]
    top_legend(fig, handles, 3)
    save(fig, "ticktime")


def refusals():
    rows = table(REPORTS / "nyc.md", "Refused requests by cause")
    scenarios = [name for size, synthetic, nyc in (("small", "s_small", "nyc_small"), ("1k", "s1k", "nyc_s1k"),
                                                   ("10k", "s10k", "nyc_s10k"))
                 for name in (synthetic, nyc, f"{nyc}_high")]
    fig, ax = figure(72, 56)
    y = np.array([i + 0.45 * (i // 3) for i in range(len(scenarios))])
    for yi, scenario in zip(y, scenarios):
        row = find(rows, Scenario=scenario, Condition="D")
        pad, cruise = num(row["First conflict in a pad column"]), num(row["in cruise space"])
        show("refusals", scenario, f"pad {pad} %, cruise {cruise} %")
        ax.barh(yi, pad, 0.82, color=BLUE)
        ax.barh(yi, cruise, 0.82, left=pad, color=SOFT, hatch="////", edgecolor=INK, linewidth=0)
        ax.text(2, yi, f"{pad:.0f}%", va="center", fontsize=7, color="white")
    ax.set_yticks(y, scenarios)
    ax.tick_params(axis="y", length=0)
    ax.set_ylim(y[-1] + 0.55, -0.55)
    ax.set_xlim(0, 100)
    ax.set_xlabel("refused requests of D (%)")
    top_legend(fig, [
        Patch(color=BLUE, label="pad column"),
        Patch(facecolor=SOFT, edgecolor=INK, hatch="////", linewidth=0, label="cruise space"),
    ], 2)
    save(fig, "refusals")


def heights():
    rows = table(REPORTS / "nyc.md", "Height of the cruise layers")
    low = [int(r["Lowest to highest cruise layer (m)"].split()[0]) for r in rows]
    share = [num(r["Trips without a route"]) for r in rows]
    show("heights", list(zip(low, share)))
    fig, ax = figure(72, 45)
    ax.plot(low, share, color=BLUE, marker="o", ms=3.5, lw=1.1)
    for height, note, xytext, ha, arrow in ((45, "45 m (spec)", (0, -26), "left", None),
                                            (405, "405 m (high variant)", (2, 30), "right",
                                             {"arrowstyle": "-", "lw": 0.5, "color": INK, "shrinkB": 5})):
        if height not in low:
            raise SystemExit(f"nyc.md: no cruise height {height} m")
        value = share[low.index(height)]
        ax.plot(height, value, marker="o", ms=7, mfc="none", mec=INK, ls="")
        ax.annotate(f"{note}\n{value:.1f}%", (height, value), xytext, textcoords="offset points",
                    ha=ha, va="top" if height == 45 else "bottom", fontsize=7, arrowprops=arrow)
    ax.set_xlim(25, 430)
    ax.set_ylim(0, 108)
    ax.set_yticks(range(0, 101, 20))
    ax.set_xticks(low[::2])
    ax.grid(axis="y")
    ax.set_xlabel("lowest cruise height (m)")
    ax.set_ylabel("trips without a straight route (%)")
    save(fig, "heights")


def wind():
    runs = [json.loads((DATA / f"film_wind{kind}_metrics.json").read_text())["metrics"] for kind in ("", "_blind")]
    for label, m in zip(("notice", "no notice"), runs):
        show("wind", label, {k: m[k] for k in ("intrusions", "collisions_pair", "collisions_static",
                                               "nonconformance_count")})
    fig, axes = figure(72, 50, 1, 3)
    panels = (("intrusions", ("intrusions",)), ("collisions", ("collisions_pair", "collisions_static")),
              ("non-conform.\nevents", ("nonconformance_count",)))
    for ax, (title, keys) in zip(axes, panels):
        total = np.zeros(2)
        for key in keys:
            values = np.array([m[key] for m in runs], float)
            hatched = key == "collisions_static"
            ax.bar([0, 1], values, 0.66, bottom=total, color="white" if hatched else BLUE,
                   edgecolor=BLUE, hatch="////" if hatched else None, linewidth=0.6)
            total += values
        for x, value in enumerate(total):
            ax.annotate(thousands(value), (x, value), (0, 1.5), textcoords="offset points",
                        ha="center", va="bottom", fontsize=7)
        ax.set_title(title, pad=4, fontsize=7.5, linespacing=1.0, y=1.0)
        ax.set_xticks([0, 1], ["notice", "no\nnotice"], fontsize=7)
        ax.tick_params(axis="x", length=0)
        ax.tick_params(axis="y", labelsize=7)
        ax.set_xlim(-0.55, 1.55)
        ax.set_ylim(0, total.max() * 1.15)
        ax.yaxis.set_major_formatter(FuncFormatter(thousands))
        ax.locator_params(axis="y", nbins=4)
        ax.grid(axis="y")
    top_legend(fig, [
        Patch(color=BLUE, label="collisions: drone pair"),
        Patch(facecolor="white", edgecolor=BLUE, hatch="////", linewidth=0.6, label="with a building"),
    ], 2)
    save(fig, "wind")


def faults():
    rows = table(REPORT, "Faults")
    kinds = (("lost_link", "lost_link"), ("lost_link + autoland 60 s (not in spec)", "lost_link +\nautoland"),
             ("drift", "drift"), ("rogue", "rogue"))
    cascades, completed = [], []
    for fault, _ in kinds:
        row = find(rows, Fault=fault, Condition="D", Scenario="s1k")
        cascades.append(num(row["Hold cascades"]))
        completed.append(num(row["Flights completed"]))
        show("faults", fault, f"hold cascades {cascades[-1]}, completed {completed[-1]:.0f}")
    fault_free = num(result("D", "s1k")["Flights completed"])
    show("faults", "fault-free completed", fault_free)

    fig, axes = figure(72, 46, 1, 2, sharey=True)
    y = np.arange(len(kinds))
    for ax, values, label, limit in ((axes[0], cascades, "hold cascades", 14_500),
                                     (axes[1], completed, "flights completed", 2600)):
        ax.barh(y, values, 0.66, color=BLUE)
        for i, value in enumerate(values):
            # the drift bar ends on the reference line: put its label inside the bar
            inside = label == "flights completed" and value == fault_free
            ax.annotate(thousands(value), (value, i), (-3 if inside else 2, 0), textcoords="offset points",
                        va="center", ha="right" if inside else "left", fontsize=7,
                        color="white" if inside else INK)
        ax.set_xlim(0, limit)
        ax.set_xlabel(label)
        ax.grid(axis="x")
        ax.tick_params(axis="x", labelsize=7)
        ax.tick_params(axis="y", length=0)
        ax.xaxis.set_major_formatter(FuncFormatter(thousands))
    axes[0].set_xticks([0, 5000, 10_000])
    axes[1].set_xticks([0, 1000, 2000])
    axes[0].set_yticks(y, [label for _, label in kinds])
    axes[0].set_ylim(len(kinds) - 0.45, -0.55)
    axes[1].axvline(fault_free, color=INK, lw=0.8, dashes=(4, 2))
    axes[1].set_title(f"fault-free: {thousands(fault_free)}", fontsize=7, pad=2)
    save(fig, "faults")


def traffic():
    """Flights completed at s1k: the cost of claims, and of claims under faults."""
    rows = table(REPORT, "Faults")
    bars = [("no claims (B)", num(result("B", "s1k")["Flights completed"]), CONDITION["B"]),
            ("claims (D), no fault", num(result("D", "s1k")["Flights completed"]), BLUE)]
    for fault, name in (("drift", "D, drift"), ("rogue", "D, unknown object"),
                        ("lost_link + autoland 60 s (not in spec)", "D, lost link, lands"),
                        ("lost_link", "D, lost link, hovers")):
        bars.append((name, num(find(rows, Fault=fault, Condition="D", Scenario="s1k")["Flights completed"]), BLUE))
    fig, ax = figure(84, 56)
    y = np.arange(len(bars))
    ax.barh(y, [v for _, v, _ in bars], 0.66, color=[c for _, _, c in bars])
    for i, (name, value, _) in enumerate(bars):
        show("traffic", name, value)
        ax.annotate(thousands(value), (value, i), (2, 0), textcoords="offset points", va="center", fontsize=8)
    ax.set_yticks(y, [name for name, _, _ in bars], fontsize=8)
    ax.set_ylim(len(bars) - 0.45, -0.55)
    ax.set_xlim(0, 10_500)
    ax.set_xticks([0, 2500, 5000, 7500, 10_000])
    ax.xaxis.set_major_formatter(FuncFormatter(thousands))
    ax.set_xlabel("flights completed per run, s1k, mean of three seeds")
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="x")
    save(fig, "traffic")


for make in (safety, matched, cost, ticktime, refusals, heights, wind, faults, traffic):
    make()
