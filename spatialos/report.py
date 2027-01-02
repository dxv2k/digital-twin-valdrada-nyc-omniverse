"""Markdown report and plots from a directory of runs (spec 9.6, 10; DESIGN.md 8, 9).

    python -m spatialos.report runs/ > report.md      [--plots-dir DIR] [--image-prefix PATH]

Reads <runs>/<run>/metrics.json and timeline.csv; writes intrusions_vs_condition.png and
tick_time_vs_airborne.png.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from pathlib import Path
from typing import Callable, NamedTuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import yaml  # noqa: E402

from spatialos.config import load_config  # noqa: E402

INTRUSIONS_PNG = "intrusions_vs_condition.png"
TICK_PNG = "tick_time_vs_airborne.png"
DASH = "–"
_SCENARIO_ORDER = {name: i for i, name in enumerate((
    "s_small", "nyc_small", "nyc_small_high", "s1k", "nyc_s1k", "nyc_s1k_high", "s10k", "nyc_s10k", "nyc_s10k_high"))}
AUTOLAND = "lost_link_autoland"
_FAULT_ORDER = {"lost_link": 0, AUTOLAND: 1, "drift": 2, "rogue": 3}
_MARKERS = ("o", "^", "s", "D", "v", "P", "X")


class Run(NamedTuple):
    path: Path
    scenario: str
    condition: str
    seed: int
    scheduler: str
    faults: str
    metrics: dict
    wall: dict


def load_runs(runs_dir: Path) -> tuple[list[Run], list[str]]:
    """(runs, names of run directories without a usable metrics.json), both in directory-name order."""
    runs, missing = [], []
    for path in sorted(p for p in runs_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        try:
            with open(path / "metrics.json", encoding="utf-8") as f:
                d = json.load(f)
            runs.append(Run(path, str(d["scenario"]), str(d["condition"]), int(d["seed"]), str(d["scheduler"]),
                            str(d["faults"]), dict(d["metrics"]), dict(d["wall"])))
        except (OSError, ValueError, KeyError, TypeError):
            missing.append(path.name)
    return runs, missing


def _scenario_key(name: str) -> tuple[int, str]:
    return (_SCENARIO_ORDER.get(name, len(_SCENARIO_ORDER)), name)


def _fault_key(name: str) -> tuple[int, str]:
    return (_FAULT_ORDER.get(name, len(_FAULT_ORDER)), name)


def _fault_label(name: str, runs: list[Run]) -> str:
    """The fault as the reader sees it: automatic landing after a lost link is not in the spec."""
    if AUTOLAND not in name.split("+"):
        return name
    waits = {_config(r).get("faults", {}).get("lost_link", {}).get("autoland_after_s") for r in runs}
    after = f" {waits.pop():g} s" if len(waits) == 1 and None not in waits else ""
    return name.replace(AUTOLAND, f"lost_link + autoland{after} (not in spec)")


# ---- number formats

def _num(decimals: int) -> Callable[[float], str]:
    def fmt(v: float) -> str:
        if v and abs(v) < 0.5 * 10.0 ** -decimals:
            return f"{v:.2g}"       # never show a non-zero value as zero
        return f"{v:,.{decimals}f}"
    return fmt


def _count(v: float) -> str:
    """A count, or a mean of counts over seeds."""
    return f"{v:,.0f}" if v == int(v) else _num(1)(v)


def _percent(v: float) -> str:
    return _num(1)(100.0 * v) + " %"


# ---- tables

def _mean(values: list[float]) -> float:
    return math.fsum(values) / len(values)


class Column(NamedTuple):
    title: str
    section: str                                    # "metrics" | "wall"
    key: str
    fmt: Callable[[float], str]
    agg: Callable[[list[float]], float] = _mean     # over seeds


RESULT_COLUMNS = (
    Column("Intrusions /1,000 fh", "metrics", "intrusions_per_1000fh", _num(2)),
    Column("Intrusions", "metrics", "intrusions", _count),
    Column("Collisions pair", "metrics", "collisions_pair", _count),
    Column("Collisions static", "metrics", "collisions_static", _count),
    Column("Delay mean (s)", "metrics", "delay_mean_s", _num(1)),
    Column("Delay p95 (s)", "metrics", "delay_p95_s", _num(1)),
    Column("Ground delay mean (s)", "metrics", "ground_delay_mean_s", _num(1)),
    Column("Flights spawned", "metrics", "flights_spawned", _num(0)),
    Column("Flights completed", "metrics", "flights_completed", _num(0)),
    Column("Flights given up", "metrics", "flights_rejected", _num(0)),
    Column("Completed /h", "metrics", "completed_per_hour", _num(0)),
    Column("Rejected ratio", "metrics", "rejected_ratio", _percent),
    Column("Hold cascades", "metrics", "hold_cascades", _count),
    Column("Non-conf. count", "metrics", "nonconformance_count", _count),
    Column("Non-conf. mean (ticks to recovery or contingency)", "metrics", "nonconformance_mean_ticks", _num(1)),
    Column("Time to clear mean (ticks)", "metrics", "time_to_clear_mean_ticks", _num(1)),
    Column("Mean airborne", "metrics", "mean_airborne", _num(0)),
    Column("Flight-hours", "metrics", "flight_hours", _num(1)),
)

KERNEL_COLUMNS = (
    Column("Tick median (ms)", "wall", "tick_ms_median", _num(2)),
    Column("Tick p99 (ms)", "wall", "tick_ms_p99", _num(2)),
    Column("Tick max (ms)", "wall", "tick_ms_max", _num(2), max),
    Column("Tick overruns", "wall", "tick_overruns", _count),
    Column("Decision median (µs)", "wall", "decision_us_median", _num(1)),
    Column("Decision p99 (µs)", "wall", "decision_us_p99", _num(1)),
    Column("Queue mean", "metrics", "queue_len_mean", _num(1)),
    Column("Queue max", "metrics", "queue_len_max", _count, max),
    Column("Peak intervals", "metrics", "peak_intervals", _count, max),
    Column("Peak actors", "metrics", "peak_actors", _count, max),
    Column("Peak claims", "metrics", "peak_claims", _count, max),
    Column("Peak tracks", "metrics", "peak_tracks", _count, max),
    Column("Real-time factor", "wall", "rtf", _num(2)),
)

FAULT_COLUMNS = (
    Column("Flights completed", "metrics", "flights_completed", _num(0)),
    Column("Intrusions", "metrics", "intrusions", _count),
    Column("Intrusions /1,000 fh", "metrics", "intrusions_per_1000fh", _num(2)),
    Column("Collisions pair", "metrics", "collisions_pair", _count),
    Column("Collisions static", "metrics", "collisions_static", _count),
    Column("Rogue collisions", "metrics", "collisions_rogue", _count),
    Column("Hold cascades", "metrics", "hold_cascades", _count),
    Column("Contingent", "metrics", "contingent_count", _count),
    Column("Time to clear mean (ticks)", "metrics", "time_to_clear_mean_ticks", _num(1)),
    Column("Time to clear max (ticks)", "metrics", "time_to_clear_max_ticks", _count, max),
    Column("Not cleared", "metrics", "not_cleared", _count),
    Column("Uncovered releases", "metrics", "uncovered_releases", _count),
)


def _values(runs: list[Run], section: str, key: str) -> list[float]:
    """The finite values of one metric over the runs; null and absent ones are left out."""
    out = []
    for r in runs:
        v = getattr(r, section).get(key)
        if v is not None and math.isfinite(v):
            out.append(v)
    return out


def _table(lead: list[str], rows: list[tuple[list[str], list[Run]]], columns: tuple[Column, ...]) -> list[str]:
    titles = [*lead, "n", *(c.title for c in columns)]
    lines = ["| " + " | ".join(titles) + " |",
             "|" + "---|" * len(lead) + "---:|" * (len(titles) - len(lead))]
    for labels, runs in rows:
        cells = [*labels, str(len(runs))]
        for c in columns:
            values = _values(runs, c.section, c.key)
            cells.append(c.fmt(c.agg(values)) if values else DASH)
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def _group(runs: list[Run], key: Callable[[Run], tuple]) -> dict[tuple, list[Run]]:
    groups: dict[tuple, list[Run]] = {}
    for r in runs:
        groups.setdefault(key(r), []).append(r)
    return groups


def _result_groups(runs: list[Run]) -> list[tuple[tuple[str, str, str], list[Run]]]:
    """Fault-free runs grouped by (scenario, condition, scheduler), in table order."""
    groups = _group([r for r in runs if r.faults == "none"], lambda r: (r.scenario, r.condition, r.scheduler))
    return sorted(groups.items(), key=lambda kv: (_scenario_key(kv[0][0]), kv[0][1], kv[0][2]))


def _seed_mean(runs: list[Run], section: str, key: str):
    values = _values(runs, section, key)
    return sum(values) / len(values) if values else None


def _traffic_notes(runs: list[Run]) -> list[str]:
    """One line per scenario: how much traffic the conditions with claims actually flew, against the ones
    without. Intrusion counts of D and E are not at the traffic level of A to C."""
    groups = {(s, c): g for (s, c, _), g in _result_groups(runs)}
    notes = []
    for scenario in sorted({s for s, _ in groups}, key=_scenario_key):
        free = next((groups[scenario, c] for c in "BCA" if (scenario, c) in groups), None)
        for condition in "DE":
            claimed = groups.get((scenario, condition))
            if free is None or claimed is None:
                continue
            spawned = _seed_mean(claimed, "metrics", "flights_spawned")
            given_up = _seed_mean(claimed, "metrics", "flights_rejected")
            share = _percent(given_up / spawned) if spawned and given_up is not None else DASH
            free_up = _seed_mean(free, "metrics", "flights_rejected")        # no route between the buildings
            free_share = f"{_percent(free_up / _seed_mean(free, 'metrics', 'flights_spawned'))}" if free_up else "none"
            notes.append(
                f"- `{scenario}` {condition}: {_num(0)(_seed_mean(claimed, 'metrics', 'mean_airborne'))} drones airborne "
                f"on average, {share} of the flights given up on the ground; without claims "
                f"({free[0].condition}): {_num(0)(_seed_mean(free, 'metrics', 'mean_airborne'))} airborne, {free_share} given up.")
    return notes


def _queued_runs(runs: list[Run]) -> list[str]:
    """Runs in which claim requests were left queued at the end of a tick (CLAIMS_PER_TICK or the wall-time
    CLAIM_BUDGET_S was reached). The wall-time budget makes such a run not reproducible bit for bit."""
    return [r.path.name for r in runs if (r.metrics.get("queue_len_max") or 0) > 0]


def markdown(runs: list[Run], missing: list[str], image_prefix: str) -> str:
    schedulers = sorted({r.scheduler for r in runs})
    # the scheduler gets its own column only when there is something to tell apart
    with_scheduler = len(schedulers) > 1
    lead = ["Condition", "Scenario", *(["Scheduler"] if with_scheduler else [])]

    def labels(scenario: str, condition: str, scheduler: str) -> list[str]:
        return [condition, scenario, *([scheduler] if with_scheduler else [])]

    def listed(values) -> str:
        return ", ".join(values) if values else DASH

    out = [
        "# Spatial OS proof of concept: results", "",
        f"- Runs: {len(runs)}",
        f"- Scenarios: {listed(sorted({r.scenario for r in runs}, key=_scenario_key))}",
        f"- Conditions: {listed(sorted({r.condition for r in runs}))}",
        f"- Seeds: {listed([str(s) for s in sorted({r.seed for r in runs})])}",
        f"- Scheduler: {listed(schedulers)}",
    ]
    if missing:
        out.append(f"- Missing runs (no readable metrics.json): {', '.join(missing)}")

    results = [(labels(*key), group) for key, group in _result_groups(runs)]
    out += ["", "## Results", "",
            "Fault-free runs, mean over the `n` seeds. A to E are the conditions of spec 9.5.", ""]
    out += _table(lead, results, RESULT_COLUMNS) if results else ["No fault-free runs."]
    notes = _traffic_notes(runs)
    if notes:
        out += ["", "Traffic actually flown. With claims (D, E) a flight that is refused all its departure slots "
                    "stays on the ground, so D and E are measured at lower traffic than A to C:", "", *notes]
    out += ["", "## Kernel", "",
            "Wall-clock timings and table sizes. Max and peak columns are the largest over seeds, "
            "the others are means.", ""]
    out += _table(lead, results, KERNEL_COLUMNS) if results else ["No fault-free runs."]
    queued = _queued_runs(runs)
    out += ["", "Runs that left claim requests queued at the end of a tick (the wall-time budget `CLAIM_BUDGET_S` "
                "or `CLAIMS_PER_TICK` was reached; such a run is not reproducible bit for bit): "
                + (", ".join(queued) if queued else "none") + "."]
    faults = _group([r for r in runs if r.faults != "none"],
                    lambda r: (r.faults, r.scenario, r.condition, r.scheduler))
    fault_rows = [
        ([_fault_label(fault, group), *labels(scenario, condition, scheduler)], group)
        for (fault, scenario, condition, scheduler), group in sorted(
            faults.items(), key=lambda kv: (_fault_key(kv[0][0]), _scenario_key(kv[0][1]), kv[0][2], kv[0][3]))
    ]
    out += ["", "## Faults", ""]
    out += _table(["Fault", *lead], fault_rows, FAULT_COLUMNS) if fault_rows else ["No fault runs."]

    link = (lambda name: f"{image_prefix.rstrip('/')}/{name}") if image_prefix else (lambda name: name)
    out += ["", "## Plots", "",
            f"![Intrusions per 1,000 flight-hours by condition]({link(INTRUSIONS_PNG)})", "",
            f"![Kernel tick time against airborne drones]({link(TICK_PNG)})", ""]
    return "\n".join(out)


# ---- plots

def _save(fig, ax, path: Path, empty: bool) -> None:
    if empty:
        ax.text(0.5, 0.5, "no data", transform=ax.transAxes, ha="center", va="center")
    fig.tight_layout()
    fig.savefig(path, dpi=100)
    plt.close(fig)


def plot_intrusions(runs: list[Run], path: Path) -> None:
    """Grouped bars: one group per scenario, one bar per condition; mean over seeds, min-max whiskers."""
    groups = dict(_result_groups(runs))
    series = sorted({(s, sch) for s, _, sch in groups}, key=lambda k: (_scenario_key(k[0]), k[1]))
    conditions = sorted({c for _, c, _ in groups})
    many_schedulers = len({sch for _, sch in series}) > 1
    fig, ax = plt.subplots(figsize=(12, 7))
    width = 0.8 / max(len(series), 1)
    means = []
    for i, (scenario, scheduler) in enumerate(series):
        xs, ys, low, high = [], [], [], []
        for j, condition in enumerate(conditions):
            values = _values(groups.get((scenario, condition, scheduler), []), "metrics", "intrusions_per_1000fh")
            if values:
                m = _mean(values)
                xs.append(j + (i - (len(series) - 1) / 2) * width)
                ys.append(m)
                low.append(max(m - min(values), 0.0))
                high.append(max(max(values) - m, 0.0))
        label = f"{scenario} ({scheduler})" if many_schedulers else scenario
        bars = ax.bar(xs, ys, width, yerr=[low, high], capsize=4, label=label)
        ax.bar_label(bars, labels=[_num(1)(y) for y in ys], padding=2, fontsize=9)     # zero bars stay visible
        means += ys
    positive = [m for m in means if m > 0]
    ylabel = "Intrusions per 1,000 flight-hours"
    if positive and max(positive) > 50 * min(positive):
        ax.set_yscale("symlog", linthresh=min(positive))
        ylabel += " (log scale)"
    ax.set_ylim(bottom=0)
    ax.margins(y=0.1)
    ax.set_xticks(range(len(conditions)), conditions)
    ax.set_xlabel("Condition")
    ax.set_ylabel(ylabel)
    ax.set_title("Intrusions by condition (mean over seeds, whiskers min to max)")
    if series:
        ax.legend(title="Scenario")
    _save(fig, ax, path, not means)


def _timeline(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """(airborne, tick_wall_s in ms) of every row of a timeline.csv; empty when the file is absent."""
    try:
        with open(path, newline="", encoding="utf-8") as f:
            rows = csv.reader(f)
            header = next(rows)
            a, t = header.index("airborne"), header.index("tick_wall_s")
            data = np.array([(float(r[a]), 1000.0 * float(r[t])) for r in rows], dtype=np.float64)
    except (OSError, StopIteration, ValueError, IndexError):
        return np.empty(0), np.empty(0)
    data = data.reshape(-1, 2)
    return data[:, 0], data[:, 1]


def _config(run: Run) -> dict:
    """The run's resolved config; empty if there is none that can be read."""
    try:
        with open(run.path / "config.yaml", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
    except (OSError, yaml.YAMLError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def _tick_s(run: Run, default: float) -> float:
    try:
        return float(_config(run)["time"]["tick_s"])
    except (KeyError, TypeError, ValueError):
        return default


def plot_tick_time(runs: list[Run], path: Path, default_tick_s: float, max_points: int) -> None:
    """Scatter of kernel tick time against airborne drones: colour = condition, marker = scenario.
    Fault-free runs only (as the results table): a fault run jams traffic and is a different regime."""
    data = [(r, *_timeline(r.path / "timeline.csv")) for r in runs if r.faults == "none"]
    data = [d for d in data if d[1].size]
    stride = max(1, math.ceil(sum(d[1].size for d in data) / max_points))
    conditions = sorted({r.condition for r, _, _ in data})
    scenarios = sorted({r.scenario for r, _, _ in data}, key=_scenario_key)
    colour = {c: f"C{'ABCDE'.find(c) % 10}" for c in conditions}
    marker = {s: _MARKERS[i % len(_MARKERS)] for i, s in enumerate(scenarios)}
    merged: dict[tuple[str, str], list[tuple[np.ndarray, np.ndarray]]] = {}
    for r, airborne, ms in data:
        # down-sampling must not lose the worst tick of a run
        keep = np.union1d(np.arange(0, ms.size, stride), ms.argmax())
        merged.setdefault((r.scenario, r.condition), []).append((airborne[keep], ms[keep]))

    fig, ax = plt.subplots(figsize=(12, 7))
    for (scenario, condition), parts in sorted(merged.items(), key=lambda kv: (_scenario_key(kv[0][0]), kv[0][1])):
        ax.scatter(np.concatenate([a for a, _ in parts]), np.concatenate([t for _, t in parts]), s=14, alpha=0.5,
                   color=colour[condition], marker=marker[scenario], linewidths=0, label=f"{scenario} {condition}")
    for tick_s in sorted({_tick_s(r, default_tick_s) for r, _, _ in data} or {default_tick_s}):
        ax.axhline(1000.0 * tick_s, color="black", linestyle="--", linewidth=1,
                   label=f"real time (tick = {tick_s:g} s)")
    ax.set_yscale("log")
    ax.set_xlabel("Airborne drones (count)")
    ax.set_ylabel("Kernel tick wall time (ms, log scale)")
    ax.set_title("Kernel tick time against airborne drones (fault-free runs, whole run incl. warm-up)")
    ax.legend(loc="center left", bbox_to_anchor=(1.01, 0.5))
    _save(fig, ax, path, not data)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m spatialos.report", description="Markdown report of a runs directory.")
    p.add_argument("runs", type=Path)
    p.add_argument("--plots-dir", type=Path, help="where the PNG files go (default: the runs directory)")
    p.add_argument("--image-prefix",
                   help="path of the plots as linked from the markdown (default: plots dir relative to here)")
    args = p.parse_args(argv)
    if not args.runs.is_dir():
        p.error(f"{args.runs} is not a directory")
    cfg = load_config()
    plots = args.plots_dir or args.runs
    runs, missing = load_runs(args.runs)
    if args.plots_dir:
        # a plots directory inside the runs directory is not a run
        missing = [m for m in missing if (args.runs / m).resolve() != plots.resolve()]
    plots.mkdir(parents=True, exist_ok=True)
    plot_intrusions(runs, plots / INTRUSIONS_PNG)
    plot_tick_time(runs, plots / TICK_PNG, float(cfg.time.tick_s), int(cfg.report.max_plot_points))
    prefix = args.image_prefix if args.image_prefix is not None else Path(os.path.relpath(plots)).as_posix()
    sys.stdout.write(markdown(runs, missing, "" if prefix == "." else prefix))
    return 0


if __name__ == "__main__":
    sys.exit(main())
