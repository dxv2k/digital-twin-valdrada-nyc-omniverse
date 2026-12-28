"""Data figures of the deck and the report.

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
SCENARIO_NAME = {"s_small": "S", "s1k": "M", "s10k": "L"}
NAMES = tuple(SCENARIO_NAME[s] for s in SCENARIOS)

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
    ax.set_xticks(ticks, NAMES)
    ax.tick_params(axis="x", length=0, pad=13)
    ax.set_ylabel("losses of separation\nper 1,000 flight-hours")
    top_legend(fig, [
        Patch(color=CONDITION["A"], label="A direct"),
        Patch(color=CONDITION["B"], label="B layers"),
        Patch(color=CONDITION["C"], label="C avoidance"),
        Line2D([], [], ls="", marker="s", ms=4, color=BLUE, label="D with reservations"),
        Line2D([], [], ls="", marker="D", ms=4, color=BLUE, mfc="white", label="E both"),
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
        ax.set_yticks(y, [f"{c}, {a} airborne" for c, _, a in picks])
        ax.set_ylim(2.55, -0.55)
        ax.set_title(f"scenario {SCENARIO_NAME[scenario]}", loc="left", pad=2)
        ax.tick_params(axis="y", length=0)
        ax.grid(axis="x")
    axes[1].set_xlim(0, 9500)
    axes[1].xaxis.set_major_formatter(FuncFormatter(thousands))
    axes[1].set_xlabel("losses of separation per 1,000 flight-hours")
    save(fig, "matched")


def appendix_rows():
    """The appendix has one table and no `##` heading above it."""
    path = REPORTS / "appendix-variations.md"
    rows = [[c.strip() for c in line.strip("|").split("|")]
            for line in path.read_text().splitlines() if line.startswith("|")]
    if len(rows) < 3:
        raise SystemExit(f"{path.name}: no table")
    return [dict(zip(rows[0], row, strict=True)) for row in rows[2:]]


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
    ax.set_yticks(y, [f"{size}, {place}" for size in "SML" for place in ("synthetic", "New York", "New York, high")])
    ax.tick_params(axis="y", length=0)
    ax.set_ylim(y[-1] + 0.55, -0.55)
    ax.set_xlim(0, 100)
    ax.set_xlabel("rejected requests of D (%)")
    top_legend(fig, [
        Patch(color=BLUE, label="above a landing site"),
        Patch(facecolor=SOFT, edgecolor=INK, hatch="////", linewidth=0, label="cruise layer"),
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
    panels = (("losses of\nseparation", ("intrusions",)), ("collisions", ("collisions_pair", "collisions_static")),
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
        ax.set_xticks([0, 1], ["notified", "not\nnotified"], fontsize=7)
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


ROUND1 = json.loads((DATA / "round1.json").read_text())


def rq2():
    """Losses and collisions per 1,000 flight-hours, with nominal 95 % Poisson intervals; labels: counts."""
    cases = (("D_none", "no fault"), ("D_hovers", "lost link, hovers"), ("D_lands", "lost link, lands"),
             ("D_rogue", "unknown object"))
    y = np.arange(4.0)
    names = [f"{name}\n{ROUND1[c]['runs']} runs, {ROUND1[c]['total']['flight_hours']:,.0f} h" for c, name in cases]
    fig, axes = figure(160, 45, 1, 3, sharey=True)
    fig.get_layout_engine().set(wspace=0.09)
    for ax, key, title in zip(axes, ("intrusions", "collisions_static", "collisions_pair"),
                              ("losses of separation", "collisions with buildings", "collisions between drones")):
        for yi, (case, _) in zip(y, cases):
            r = ROUND1[case]
            count, hours = r["total"][key], r["total"]["flight_hours"]
            hit = sum(x[key] > 0 for x in r["rows"])
            rate, lo, hi = (1000 * v / hours for v in (count, *r["poisson95"][key]))
            show("rq2", key, case, f"{count} in {hours:.0f} h: {rate:.2f} [{lo:.2f}, {hi:.2f}], {hit} runs")
            ax.plot([lo, hi], [yi, yi], color=BLUE, lw=2, solid_capstyle="butt")
            ax.plot(rate, yi, "o", color=BLUE, ms=4.5, clip_on=False, zorder=3)
            ax.annotate(f"{count} in {hit} run{'s' if hit > 1 else ''}" if count else "0", (1.0, yi),
                        xycoords=("axes fraction", "data"), ha="right", va="center", fontsize=8.5)
        ax.set_xlim(0, 36)
        ax.set_xticks([0, 10, 20])
        ax.set_title(title, fontsize=8.5, loc="left", pad=3)
        ax.set_xlabel("per 1,000 flight-hours", fontsize=8.5)
        ax.grid(axis="x")
        ax.tick_params(axis="y", length=0)
    axes[0].set_yticks(y, names, fontsize=8.5)
    axes[0].set_ylim(y[-1] + 0.6, -0.6)
    save(fig, "rq2")


def rq3():
    """Computing time per time step against the number of airborne drones."""
    fig, ax = figure(96, 56)
    line = ("time_S", "time_M", "time_L")
    fault = (("time_M_hovers", INK), ("time_M_lands", COLOUR["cAdapt"]))

    def value(case, key):
        rows = [r[key] for r in ROUND1[case]["rows"]]
        return max(rows) if key.endswith("max") else sum(rows) / len(rows)

    for name, key, marker, style in (("median", "tick_ms_median", "o", "-"), ("99th percentile", "tick_ms_p99", "s", "--"),
                                     ("maximum", "tick_ms_max", "^", ":")):
        x, v = [value(c, "mean_airborne") for c in line], [value(c, key) for c in line]
        show("rq3", name, list(zip(x, v)))
        ax.plot(x, v, ls=style, marker=marker, ms=4.5, lw=1.1, color=BLUE, label=name)
        for c, colour in fault:
            show("rq3", name, c, value(c, "mean_airborne"), value(c, key))
            ax.plot(value(c, "mean_airborne"), value(c, key), ls="", marker=marker, ms=5, mfc="white", mec=colour)
    ax.axhline(1000, color=INK, lw=0.9, dashes=(5, 2))
    ax.annotate("time limit", (0.02, 1000), (0, 2), xycoords=("axes fraction", "data"),
                textcoords="offset points", fontsize=8, va="bottom")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(15, 1100)
    ax.set_ylim(1, 4000)
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_major_formatter(FuncFormatter(thousands))
        axis.set_minor_locator(NullLocator())
    ax.set_xticks([20, 50, 100, 200, 500, 1000])
    ax.grid(axis="y")
    for c, name in zip(line, "SML"):
        ax.annotate(name, (value(c, "mean_airborne"), value(c, "tick_ms_median")), (4, -3), textcoords="offset points",
                    ha="left", va="top" if name != "S" else "center", fontsize=8.5, color=BLUE)
    ax.set_xlabel("mean number of airborne drones", fontsize=8)
    ax.set_ylabel("computing time per time step (ms)", fontsize=8)
    handles, _ = ax.get_legend_handles_labels()
    handles += [Line2D([], [], ls="", marker="o", ms=5, mfc="white", mec=colour, label=name)
                for name, (_, colour) in zip(("M, lost link, hovers", "M, lost link, lands"), fault)]
    top_legend(fig, handles, 3)
    save(fig, "rq3")


def rq4():
    """Share of the flights served under condition D: scenarios, and variations of scenario M."""
    rows = appendix_rows()
    bars = [(f"{SCENARIO_NAME[s]}", num(result("D", s)["Flights completed"]) / num(result("D", s)["Flights spawned"]),
             result("D", s)["Mean airborne"]) for s in SCENARIOS]
    spawned = num(result("D", "s1k")["Flights spawned"])
    for name, variation in (("M, low city", "`city.height_max_m=30`: buildings below every cruise layer"),
                            ("M, time margin of 2 steps", "`lib.t_buf=2` (default 5 ticks)"),
                            ("M, both changes", "`city.height_max_m=30` and `lib.t_buf=2`")):
        r = find(rows, Scenario="s1k", Condition="D", Variation=variation)
        bars.append((name, num(r["Flights completed"]) / spawned, r["Mean airborne"]))
    fig, ax = figure(96, 50)
    y = np.array([0, 1, 2, 3.4, 4.4, 5.4])
    ax.barh(y, [100] * 6, 0.68, color="white", edgecolor=SOFT, linewidth=0.8)
    ax.barh(y, [100 * b[1] for b in bars], 0.68, color=BLUE)
    for yi, (name, share, airborne) in zip(y, bars):
        show("rq4", name, f"{100 * share:.1f} %", airborne)
        ax.annotate(f"{100 * share:.0f} %, {airborne} airborne", (100 * share, yi), (3, 0), textcoords="offset points",
                    va="center", fontsize=8)
    ax.set_yticks(y, [b[0] for b in bars], fontsize=8)
    ax.set_ylim(6.0, -0.6)
    ax.set_xlim(0, 100)
    ax.set_xlabel("served flights (% of the demand)", fontsize=8)
    ax.tick_params(axis="y", length=0)
    save(fig, "rq4")


for make in (safety, matched, refusals, heights, wind, rq2, rq3, rq4):
    make()
