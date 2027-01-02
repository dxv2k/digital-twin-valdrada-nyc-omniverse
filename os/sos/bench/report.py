"""os/reports/uav.md and its plot from the runs in os/runs/final (sweep.py).

    uv run python -m sos.bench.report [--runs DIR] [--out DIR]

Every row of a table names the runs it is the mean of; the last table has the numbers of every single run.
Runs of the experiments (uav.py) that have no result are listed, never filled in.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import NamedTuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import yaml  # noqa: E402

from sos.bench import uav  # noqa: E402

DASH = "–"


class Run(NamedTuple):
    job: uav.Job
    proc: dict                  # proc.json
    v: dict                     # the numbers of the report, one per name; None: not in this run


def mean_of(values) -> float | None:
    return float(np.mean(values)) if len(values) else None


def p90_of(values) -> float | None:
    return float(np.percentile(values, 90)) if len(values) else None


def load(job: uav.Job, path: Path) -> Run:
    result = json.loads((path / "metrics.json").read_text())
    proc = json.loads((path / "proc.json").read_text())
    bench = json.loads((path / "bench.json").read_text())
    cfg = yaml.safe_load((path / "config.yaml").read_text())
    t0 = float(cfg["scenario"]["warmup_s"])
    t1 = t0 + float(cfg["scenario"]["measure_s"])
    tick_s = float(cfg["time"]["tick_s"])
    vendors = int(cfg["actor"]["n_operators"])
    m, wall, own = result["metrics"], result["wall"], result.get("os")

    # trips that took off or were given up inside the measured window; those without a route never waited
    departed, given_up = [], []                                 # (vendor, wait in s)
    for fid, spawn, depart, end, reason in bench["flights"]:
        if reason == "no_route":
            continue
        resolved, into = (depart, departed) if depart is not None else (end, given_up)
        if resolved is not None and t0 <= resolved < t1:
            into.append((fid % vendors, resolved - spawn))
    wait_departed = [w for _, w in departed]
    wait_given_up = [w for _, w in given_up]
    shares, vendor_waits = [], []
    for vendor in range(vendors):
        took = [w for v, w in departed if v == vendor]
        lost = [w for v, w in given_up if v == vendor]
        if took or lost:
            shares.append(100.0 * len(took) / (len(took) + len(lost)))
            vendor_waits.append(float(np.mean(took + lost)))

    # wall time of a whole step of the loop: world, evaluator, actors, kernel
    with open(path / "timeline.csv", newline="") as f:
        step_ms = np.array([
            1e3 * sum(float(row[k]) for k in ("tick_wall_s", "world_wall_s", "eval_wall_s", "actors_wall_s"))
            for row in csv.DictReader(f) if t0 <= int(row["tick"]) * tick_s < t1])

    granted = []
    if own is not None:
        with open(path / "syscalls.jsonl") as f:
            for line in f:
                if not line.startswith('{"id"'):
                    continue
                c = json.loads(line)
                if (c["kind"], c["op"], c["status"]) == ("space", "reserve", 0) and t0 <= c["created_step"] * tick_s < t1:
                    granted.append((c["end_step"] - c["created_step"]) * tick_s)

    arrived = sum(reason == "arrived" for *_, reason in bench["flights"])
    v = {
        "asked": m["flights_spawned"],
        "completed": m["flights_completed"],
        "completed_asked": 100.0 * m["flights_completed"] / m["flights_spawned"],
        "per_hour": m["completed_per_hour"],
        "abandoned": len(given_up),
        "no_route": m["end_reasons"].get("no_route", 0),
        "los": m["intrusions"],
        "collisions": m["collisions"],
        "airborne": m["mean_airborne"],
        "wait_dep": mean_of(wait_departed),
        "wait_dep_p90": p90_of(wait_departed),
        "wait_gave": mean_of(wait_given_up),
        "wait_all_p90": p90_of(wait_departed + wait_given_up),
        "share_spread": max(shares) - min(shares) if shares else None,
        "wait_spread": max(vendor_waits) - min(vendor_waits) if vendor_waits else None,
        "calls_trip": bench["reserve_calls"] / arrived if arrived else None,
        "reserve_calls": bench["reserve_calls"],
        "ms_decision": wall.get("ms_per_decision"),
        "checkins": None if own is None else own["checkins"],
        "decisions": m["claims_decided"],
        "decisions_s": m["claims_decided"] / (step_ms.sum() / 1e3),
        "sharing": None if own is None else own.get("granted_sharing"),
        # the kernel decides at most claims_per_tick reservations in one step: was that the limit all along?
        "capped": m["claims_decided"] >= 0.99 * int(cfg["kernel"]["claims_per_tick"]) * (t1 - t0) / tick_s,
        "grant_mean": mean_of(granted),
        "grant_p90": p90_of(granted),
        "step_med": float(np.median(step_ms)),
        "step_p99": float(np.percentile(step_ms, 99)),
        "total_s": wall["wall_s"],
        "rss_gb": proc["max_rss_gb"],
        "load": 0.5 * (proc["load_start"] + proc["load_end"]),
    }
    return Run(job, proc, v)


# ---- tables

def fmt(x, digits: int) -> str:
    return DASH if x is None else f"{x:,.{digits}f}"


def mean(runs: list[Run], key: str) -> float | None:
    return mean_of([r.v[key] for r in runs if r.v[key] is not None])


def cell(runs: list[Run], key: str, digits: int, spread: bool) -> str:
    """The mean over the seeds; `spread`: with the smallest and largest value behind it."""
    values = [r.v[key] for r in runs if r.v[key] is not None]
    text = fmt(mean_of(values), digits)
    if spread and len(values) > 1:
        text += f" ({fmt(min(values), digits)}{DASH}{fmt(max(values), digits)})"
    return text


def table(head: list[str], rows: list[list[str]]) -> str:
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
                      *("| " + " | ".join(row) + " |" for row in rows)]) + "\n"


def source(runs: list[Run]) -> str:
    j = runs[0].job
    if len(runs) == 1:
        return f"`{j.name}`"
    return f"`{j.scenario}_{j.arm}_{{{','.join(str(r.job.seed) for r in runs)}}}`"


# (title, name, digits, with the spread over seeds)
HEAD = (("trips completed", "completed", 0, True), ("completed / asked (%)", "completed_asked", 1, False),
        ("wait of departed, mean (s)", "wait_dep", 1, True), ("p90 (s)", "wait_dep_p90", 1, False),
        ("abandoned", "abandoned", 0, False), ("wait of abandoned (s)", "wait_gave", 1, False),
        ("reservation calls per completed trip", "calls_trip", 1, False),
        ("decisions per wall second", "decisions_s", 1, False),
        ("vendor spread, departed share (points)", "share_spread", 1, False),
        ("vendor spread, mean wait (s)", "wait_spread", 1, False), ("losses of separation", "los", 0, False))
RQ1 = (("trips asked", "asked", 0, False), ("completed", "completed", 0, True),
       ("completed / asked (%)", "completed_asked", 1, False), ("abandoned", "abandoned", 0, False),
       ("no route", "no_route", 0, False), ("losses of separation", "los", 0, False),
       ("collisions", "collisions", 0, False), ("mean airborne", "airborne", 0, False))
WAITS = (("departed, mean wait (s)", "wait_dep", 1, True), ("departed, p90 (s)", "wait_dep_p90", 1, False),
         ("abandoned", "abandoned", 0, False), ("abandoned, mean wait (s)", "wait_gave", 1, False),
         ("departed and abandoned, p90 (s)", "wait_all_p90", 1, False),
         ("vendor spread, departed share (points)", "share_spread", 1, False),
         ("vendor spread, mean wait (s)", "wait_spread", 1, False))
TABLE6 = (("overall execution time (s, wall)", "total_s", 0, False),
          ("agent waiting time avg (s)", "wait_dep", 1, False), ("agent waiting time p90 (s)", "wait_dep_p90", 1, False),
          ("request→grant avg (s)", "grant_mean", 1, False), ("request→grant p90 (s)", "grant_p90", 1, False),
          ("trips per hour", "per_hour", 0, False), ("reservation decisions", "decisions", 0, False),
          ("decisions per wall second", "decisions_s", 1, False),
          ("reservation calls per completed trip", "calls_trip", 1, False),
          ("space-queue time per decision (ms)", "ms_decision", 2, False),
          ("check-ins (whole run)", "checkins", 0, False),
          ("step wall median (ms)", "step_med", 1, False), ("step wall p99 (ms)", "step_p99", 1, False))
MUX = (("trips asked", "asked", 0, False), ("completed", "completed", 0, True),
       ("completed / asked (%)", "completed_asked", 1, False), ("trips per hour", "per_hour", 0, False),
       ("abandoned", "abandoned", 0, False), ("losses of separation", "los", 0, False),
       ("collisions", "collisions", 0, False), ("departed, mean wait (s)", "wait_dep", 1, False),
       ("p90 (s)", "wait_dep_p90", 1, False), ("mean airborne", "airborne", 0, False),
       ("reservations that share", "sharing", 0, False))
SCALE = (("mean airborne reached", "airborne", 0, False), ("trips completed", "completed", 0, False),
         ("abandoned", "abandoned", 0, False), ("losses of separation", "los", 0, False),
         ("departed, mean wait (s)", "wait_dep", 1, False), ("reservation calls per completed trip", "calls_trip", 1, False),
         ("decisions per wall second", "decisions_s", 1, False), ("step wall median (ms)", "step_med", 1, False),
         ("step wall p99 (ms)", "step_p99", 1, False), ("total wall (s)", "total_s", 0, False),
         ("peak memory (GB)", "rss_gb", 1, False), ("host load", "load", 0, False))
PER_RUN = (("asked", "asked", 0), ("completed", "completed", 0), ("abandoned", "abandoned", 0), ("LoS", "los", 0),
           ("coll.", "collisions", 0), ("wait departed", "wait_dep", 1), ("p90", "wait_dep_p90", 1),
           ("wait abandoned", "wait_gave", 1), ("reserve calls", "reserve_calls", 0), ("decisions", "decisions", 0),
           ("trips/h", "per_hour", 0), ("step med ms", "step_med", 1), ("step p99 ms", "step_p99", 1),
           ("total s", "total_s", 0), ("load", "load", 0))


class Results:
    def __init__(self, runs_dir: Path) -> None:
        self.runs: dict[str, Run] = {}
        self.missing: list[tuple[uav.Job, str]] = []
        for job in uav.jobs(list(uav.EXPERIMENTS)):
            path = runs_dir / job.name
            proc = json.loads((path / "proc.json").read_text()) if (path / "proc.json").exists() else None
            if proc and proc["exit"] == 0 and (path / "metrics.json").exists():
                self.runs[job.name] = load(job, path)
            elif proc is None:
                self.missing.append((job, "not run"))
            elif proc["wall_s"] >= proc["timeout_s"]:
                self.missing.append((job, f"stopped after {proc['wall_s']:.0f} s (limit {proc['timeout_s']:.0f} s)"))
            else:
                self.missing.append((job, f"exit {proc['exit']} after {proc['wall_s']:.0f} s, see run.log"))

    def of(self, scenario: str, arm: str) -> list[Run]:
        return sorted((r for r in self.runs.values() if (r.job.scenario, r.job.arm) == (scenario, arm)),
                      key=lambda r: r.job.seed)

    def table(self, scenarios, arms, columns, arm_title: str = "arm", names: dict[str, str] | None = None) -> str:
        rows = []
        for scenario in scenarios:
            for arm in arms:
                runs = self.of(scenario, arm)
                if runs:
                    rows.append([scenario, (names or {}).get(arm, uav.ARMS[arm].label),
                                 *(cell(runs, k, d, s) for _, k, d, s in columns), source(runs)])
        if not rows:
            return "No finished run.\n"
        return table(["scenario", arm_title, *(t for t, *_ in columns), "runs"], rows)

    def per_seed(self, scenario: str, key: str, digits: int) -> str:
        """fifo minus D-600, seed by seed (same city, pads and trips)."""
        patient = {r.job.seed: r.v[key] for r in self.of(scenario, "D600")}
        parts = []
        for r in self.of(scenario, "fifo"):
            a, b = r.v[key], patient.get(r.job.seed)
            if a is not None and b is not None:
                parts.append(f"{a - b:+,.{digits}f}")
        return ", ".join(parts)


def plot_scale(res: Results, path: Path) -> bool:
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    drawn = False
    for arm, marker in (("D600", "s"), ("fifo", "o")):
        pts = [(n, res.of(f"scale_{n}", arm)) for n in uav.SCALE]
        pts = [(n, runs) for n, runs in pts if runs]
        if not pts:
            continue
        drawn = True
        x = [n for n, _ in pts]
        label = "OS fifo" if arm == "fifo" else "D-600"
        line, = axes[0].plot(x, [mean(r, "step_med") for _, r in pts], marker=marker, label=f"{label}, median")
        axes[0].plot(x, [mean(r, "step_p99") for _, r in pts], marker=marker, ls="--", color=line.get_color(),
                     label=f"{label}, p99")
        axes[1].plot(x, [mean(r, "wait_dep") for _, r in pts], marker=marker, label=label)
    axes[0].set(xscale="log", yscale="log", xlabel="UAVs (airborne target)", ylabel="wall time per step (ms)")
    axes[1].set(xscale="log", xlabel="UAVs (airborne target)", ylabel="mean wait of departed trips (s)")
    for ax in axes:
        ax.set_xticks(uav.SCALE, [f"{n:,}" for n in uav.SCALE])
        ax.minorticks_off()
        ax.grid(alpha=0.3)
        if drawn:
            ax.legend(fontsize=8)
    fig.tight_layout()
    if drawn:
        fig.savefig(path, dpi=140)
    plt.close(fig)
    return drawn


def headline(res: Results, scenarios) -> str:
    """The equal-patience comparison, OS fifo against D-600, in the words and numbers of the runs."""
    rows, gaps, longer, capped = [], [], [], []
    for scenario in scenarios:
        a, b = res.of(scenario, "fifo"), res.of(scenario, "D600")
        if not (a and b):
            continue
        # only the seeds both arms have
        seeds = {r.job.seed for r in a} & {r.job.seed for r in b}
        a, b = ([r for r in runs if r.job.seed in seeds] for runs in (a, b))
        trips = mean(a, "completed"), mean(b, "completed")
        gaps.append(100.0 * (trips[0] / trips[1] - 1.0))
        longer.append(mean(a, "wait_dep") - mean(b, "wait_dep"))
        capped += [f"`{r.job.name}`" for r in b if r.v["capped"]]

        def pair(key: str, digits: int) -> str:
            return f"{fmt(mean(a, key), digits)} / {fmt(mean(b, key), digits)}"

        rows.append([scenario, str(len(seeds)), pair("completed", 0), f"{gaps[-1]:+.1f} %", pair("calls_trip", 1),
                     pair("decisions", 0), pair("decisions_s", 1), pair("step_med", 1), pair("wait_dep", 1),
                     pair("wait_dep_p90", 1), f"{source(a)}, {source(b)}"])
    if not rows:
        return ""
    return "\n".join([
        "## Result: with equal patience, the same trips for far fewer reservation calls\n",
        "Against the fair baseline (D-600: reject and retry for 600 s) the queue of the OS completes about as many trips: "
        f"the difference is between {min(gaps):+.1f} % and {max(gaps):+.1f} %. The gain over today's proof of concept "
        "(D, which gives up within seconds) is patience, not the queue. What the OS wins is the cost of getting there: "
        "reservation calls per completed trip, the decisions the kernel has to make (one OS decision costs more than "
        "one refusal, there are just far fewer) and with them the wall time of a step. Measured window: 1,800 s "
        "after 600 s of warm-up (reservation calls per completed trip: whole run).\n",
        f"The OS does not shorten the wait: its departed trips wait {min(longer):+.1f} to {max(longer):+.1f} s "
        "compared with D-600 (mean over seeds).\n",
        *([f"In {', '.join(capped)} the kernel was at its limit of decisions per step (`kernel.claims_per_tick`) "
           "through the whole window: the retries of D-600 waited for the kernel as well.\n"] if capped else []),
        table(["scenario", "seeds", "trips completed, OS fifo / D-600", "difference",
               "reservation calls per completed trip", "reservation decisions (window)", "decisions per wall second",
               "step wall median (ms)", "departed, mean wait (s)", "departed, p90 (s)", "runs"], rows)])


def report(runs_dir: Path, out_dir: Path) -> str:
    res = Results(runs_dir)
    main, mux, scale = (uav.EXPERIMENTS[e] for e in ("main", "multiplex", "scale"))
    os_arms = [a for a in main.arms if uav.ARMS[a].policy != "none"]
    loads = [r.v["load"] for r in res.runs.values()]
    codes = sorted({c for r in res.runs.values() for c in (r.proc["code"], r.proc["code_end"])})
    out = ["# UAV traffic: the Spatial OS against no OS (RQ1 to RQ3)\n",
           "Generated by `uv run python -m sos.bench.report` from `os/runs/final/`; runs made by "
           "`uv run python -m sos.bench.sweep --jobs 4`. Do not edit.\n"]
    version = (f"All runs are of code `{codes[0]}` (`uav.code_hash`, in each `proc.json`)." if len(codes) == 1 else
               f"**The runs are of several code versions: {', '.join(codes)}.** Do not compare them." if codes else "")
    out.append(headline(res, main.scenarios))
    out += ["## How to read the numbers\n",
            f"- {len(res.runs)} finished runs. {version} A number is the mean over the seeds of the runs named in its "
            "row, in brackets the smallest and largest seed; every single run is in the last table. Traffic, safety "
            "and wait numbers are of the measured window (after warm-up).\n"
            "- B: no reservations. D: today's proof of concept, which asks at most 8 times with doubling delays and so "
            "gives a refused trip up within seconds. D-600: the same refusals, but the actor asks again for the "
            "earliest departure for 600 s, as long as the OS keeps a request. D-600 is the fair baseline. OS: the "
            "request waits in the space queue.\n"
            "- *Wait*: from the trip being asked to take-off (departed) or to being given up (abandoned). The two are "
            "never mixed, and trips with no route around the buildings are in neither.\n"
            "- *Reservation calls per completed trip* counts every claim call of the actors over the whole run, "
            "refused ones included. *Decisions* are the kernel's grants and refusals in the measured window; "
            "check-ins and queries are not decisions. *Space-queue time per decision* is all work on the space queue, "
            "searches in vain included.\n"
            "- *Vendor spread*: trips are dealt to 4 fleet operators in turn; largest minus smallest value among them.\n"
            "- In the OS runs only the storage manager is mounted (and the context manager under `rr_slice`). Memory, "
            "device and access managers are not; `simulate` is not built. `fifo` is not strict: a later request that "
            "fits may start before an earlier one that does not.\n"
            + (f"- Wall times were measured on a shared host with {next(iter(res.runs.values())).proc['cpus']} CPUs at "
               f"a load of {min(loads):.0f} to {max(loads):.0f}; they are noisy and high. Traffic and safety numbers do "
               "not depend on the load (no wall-time budget per step).\n" if loads else "")]

    out += ["## The queue against retry with the same patience\n",
            res.table(main.scenarios, ("D600", "fifo"), HEAD)]
    for scenario in main.scenarios:
        if res.per_seed(scenario, "completed", 0):
            out.append(f"- {scenario}, OS fifo minus D-600, seed by seed: trips completed "
                       f"{res.per_seed(scenario, 'completed', 0)}; mean wait of departed trips "
                       f"{res.per_seed(scenario, 'wait_dep', 1)} s.")
    out.append("")

    out += ["## RQ1 effectiveness: every arm\n", res.table(main.scenarios, main.arms, RQ1),
            "### Waits and fairness between vendors\n", res.table(main.scenarios, main.arms, WAITS)]
    out += ["## RQ2 efficiency (laid out as AIOS Table 6, with our columns)\n",
            "AIOS Table 6 has strategy, overall execution time, agent waiting time average and p90. Its NONE is "
            "D-600 and D here. *Overall execution time* is the wall time of the simulation loop over a fixed simulated "
            "horizon, not the time to finish a fixed set of tasks; waiting time is that of departed trips.\n",
            res.table(main.scenarios, ("D", "D600", *os_arms), TABLE6)]

    out += ["## RQ2 multiplexing: one height, heights by direction, shared cells\n",
            "Heights by direction: four cruise layers by heading. One height: everybody on layer 10 (z 100 to 110 m, "
            "above every building of the synthetic city, which is the best case for one height). Shared cells: heights "
            "by direction, and up to two UAVs of different vendors may have one cell at one time if both cross it in "
            "level flight (`os.shared_cells`).\n",
            res.table(mux.scenarios, ("fifo1h", "fifo", "shared"), MUX, "multiplexing (OS fifo)",
                      {"fifo1h": "one height", "fifo": "heights by direction", "shared": "shared cells"})]
    for scenario in mux.scenarios:
        a, b = res.of(scenario, "fifo1h"), res.of(scenario, "fifo")
        if a and b:
            out.append(f"- {scenario}: the arrival rate follows from the mean trip duration, so the arms are not asked "
                       f"for the same number of trips. By completed / asked, one height gives "
                       f"{mean(a, 'completed_asked'):.1f} % and heights by direction {mean(b, 'completed_asked'):.1f} %.")
    out.append("")

    out += ["## RQ3 scalability\n",
            "One area (10 × 10 km, 2,500 pads), traffic grows; warm-up 600 s, **measured 600 s** (the other scenarios "
            "measure 1800 s), one seed. The scenario name is the airborne number asked for; read it with the number "
            "reached.\n",
            res.table(scale.scenarios, scale.arms, SCALE)]
    if plot_scale(res, out_dir / "uav_scale.png"):
        out.append("![wall time per step and mean wait against UAVs](uav_scale.png)\n")

    low = [res.of("nyc_s1k", arm) for arm in ("D600", "fifo")]
    if all(low):
        share = [100.0 * r[0].v["no_route"] / r[0].v["asked"] for r in low]
        out += ["## Note: NYC with the spec's altitude layers (nyc_s1k)\n",
                f"Not used for any claim: {min(share):.0f} % of the trips have no way around the buildings on the four "
                f"cruise layers (`{low[0][0].job.name}`, `{low[1][0].job.name}`; completed {low[0][0].v['completed']} "
                f"and {low[1][0].v['completed']} of {low[0][0].v['asked']}).\n"]

    out += ["## What did not finish or was not run\n"]
    seeds: dict[tuple[str, str, str], list[int]] = {}
    for j, why in res.missing:
        seeds.setdefault((j.scenario, j.arm, why), []).append(j.seed)
    lines = [f"- `{scenario}_{arm}` seed {', '.join(map(str, s))}: {why}" for (scenario, arm, why), s in seeds.items()]
    out.append("\n".join(lines) + "\n" if lines else "Every run of the experiments finished.\n")

    out += ["## Every run\n"]
    out.append(table(["run", *(t for t, _, _ in PER_RUN)],
                     [[f"`{r.job.name}`", *(fmt(r.v[k], d) for _, k, d in PER_RUN)] for r in res.runs.values()]))
    return "\n".join(out)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m sos.bench.report")
    p.add_argument("--runs", type=Path, default=uav.RUNS)
    p.add_argument("--out", type=Path, default=uav.REPORTS)
    args = p.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "uav.md").write_text(report(args.runs, args.out))
    print(args.out / "uav.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
