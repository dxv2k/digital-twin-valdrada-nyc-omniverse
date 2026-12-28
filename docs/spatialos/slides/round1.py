"""Collects the runs of review round 1 into data/round1.json, the file the deck and the report read.

    uv run python docs/spatialos/slides/round1.py

Input: runs/round1 and runs/main (seeds 1 to 3); neither is in git. Each case
keeps one row per run. The totals carry exact (Garwood) 95 % Poisson limits for the mean count.
"""
from __future__ import annotations

import csv
import gzip
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NEW, MAIN = ROOT / "runs/round1", ROOT / "runs/main"
OUT = Path(__file__).resolve().parent / "data/round1.json"

CASES = {
    # case: directories, one per seed; the seeds that were finished when the runs were stopped
    "D_none": [MAIN / f"s1k_D_{s}" for s in (1, 2, 3)],
    "D_lands": [MAIN / f"s1k_D_lost_link_autoland_{s}" if s in (2, 3) else NEW / f"D_lands_{s}" for s in range(1, 21)],
    "D_hovers": [MAIN / f"s1k_D_lost_link_{s}" if s < 4 else NEW / f"D_hovers_{s}" for s in (1, 2, 3, 4, 6)],
    "D_rogue": [MAIN / f"s1k_D_rogue_{s}" for s in (1, 2, 3)],
    # computing time and queue, four runs at a time on the machine
    "time_S": [MAIN / f"s_small_D_{s}" for s in (1, 2, 3)],
    "time_M": [MAIN / f"s1k_D_{s}" for s in (1, 2, 3)],
    "time_L": [MAIN / f"s10k_D_{s}" for s in (1, 2, 3)],
    "time_M_lands": [MAIN / f"s1k_D_lost_link_autoland_{s}" for s in (1, 2, 3)],
    "time_M_hovers": [MAIN / f"s1k_D_lost_link_{s}" for s in (1, 2, 3)],
}
METRICS = ("flight_hours", "intrusions", "collisions_pair", "collisions_static", "collisions_rogue", "hold_cascades",
           "holds", "contingent_count", "not_cleared", "nonconformance_count", "flights_spawned", "flights_completed",
           "flights_rejected", "mean_airborne", "claims_decided", "claims_rejected", "offnominal_mean",
           "contingent_mean", "queue_len_max", "ground_delay_mean_s")
WALL = ("tick_ms_median", "tick_ms_p99", "tick_ms_max", "tick_overruns", "decision_us_median")
SUMS = ("flight_hours", "intrusions", "collisions_pair", "collisions_static", "collisions_static_lost",
        "collisions_rogue", "lost", "contingent_lost", "contingent_other", "volume_notifications",
        "holds", "holds_after_hold", "holds_after_volume", "hold_cascades")
TRIGGER_STEPS = 6       # a hold belongs to a notification at most this many time steps before it


def poisson_limits(n: int, tail: float = 0.025) -> tuple[float, float]:
    """The means for which n or more events, and n or fewer events, have the probability `tail`."""
    def solve(k: int, at_most: float) -> float:
        """The mean m with P(X <= k) = at_most; P falls with m."""
        lo, hi = 0.0, 10.0 * (k + 5)
        for _ in range(100):
            m = (lo + hi) / 2
            p = sum(math.exp(i * math.log(m) - m - math.lgamma(i + 1)) for i in range(k + 1))
            lo, hi = (m, hi) if p > at_most else (lo, m)
        return (lo + hi) / 2
    return (solve(n - 1, 1 - tail) if n else 0.0), solve(n, tail)


def events(d: Path):
    path = d / "events.jsonl"
    opened = open(path) if path.exists() else gzip.open(d / "events.jsonl.gz", "rt")
    with opened as f:
        for line in f:
            if '"to":"LOST"' in line or '"to":"CONTINGENT"' in line or '"kind":"track_new"' in line \
                    or '"kind":"hold"' in line or '"kind":"signal"' in line and '"cause":"child"' not in line:
                yield json.loads(line)


def count_events(d: Path) -> dict:
    """What the event log adds: faults, contingent flights, notifications, and what preceded each hold."""
    n = dict.fromkeys(("lost", "contingent_lost", "contingent_other", "volume_notifications", "objects",
                       "holds_after_hold", "holds_after_volume"), 0)
    last: dict[int, tuple[int, str]] = {}       # drone -> time step and cause of its last notification
    for e in events(d):
        t, kind, detail, measured = e["t"], e["kind"], e["detail"], 600 <= e["t"] < 2400
        if kind == "signal":
            cause = detail["cause"]
            if cause in ("hold", "contingency", "keepout"):
                last[e["actor"]] = (t, cause)
                n["volume_notifications"] += measured and cause != "hold"
        elif not measured:
            continue
        elif kind == "hold":
            when, cause = last.get(e["actor"], (-TRIGGER_STEPS - 1, ""))
            if t - when <= TRIGGER_STEPS:
                n["holds_after_hold" if cause == "hold" else "holds_after_volume"] += 1
        elif kind == "track_new":
            n["objects"] += 1
        elif detail["to"] == "LOST":
            n["lost"] += 1
        else:
            n["contingent_lost" if detail["reason"] == "actor_lost" else "contingent_other"] += 1
    return n


def row(d: Path, case: str) -> dict:
    data = json.loads((d / "metrics.json").read_text())
    m = data["metrics"]
    out = {"seed": data["seed"], **{k: m.get(k) for k in METRICS}, **{k: data["wall"][k] for k in WALL}}
    out["collisions_static_lost"] = data.get("collisions_static_lost")
    if case[0] == "D":
        out.update(count_events(d))
        if case != "D_rogue":       # there the new radar tracks are drones with a lost link, not objects
            out["objects"] = 0
    if case.startswith("time"):
        with open(d / "timeline.csv") as f:
            steps = [r for r in csv.DictReader(f) if 600 <= int(r["tick"]) < 2400]
        out.update(requests_per_step=sum(int(r["decided"]) for r in steps) / len(steps),
                   steps_with_queue=sum(int(r["queue_len"]) > 0 for r in steps))
    return out


def main() -> None:
    result = {}
    for case, dirs in CASES.items():
        have = [d for d in dirs if (d / "metrics.json").exists()]
        if len(have) < len(dirs):
            print(f"{case}: {len(have)} of {len(dirs)} runs")
        if not have:
            continue
        rows = [row(d, case) for d in have]
        total = {k: sum(r[k] for r in rows) for k in SUMS if all(r.get(k) is not None for r in rows)}
        limits = {k: poisson_limits(total[k]) for k in ("intrusions", "collisions_static", "collisions_pair")}
        result[case] = {"runs": len(rows), "total": total, "poisson95": limits, "rows": rows}
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    for case, r in result.items():
        t, n = r["total"], r["runs"]
        fh = t["flight_hours"]
        lo, hi = r["poisson95"]["intrusions"]
        done, spawned = (sum(x[k] for x in r["rows"]) / n for k in ("flights_completed", "flights_spawned"))
        print(f"{case:16s} n={n:2d} fh={fh:8.1f} LoS={t['intrusions']:4d} "
              f"({1000 * t['intrusions'] / fh:.2f} [{1000 * lo / fh:.2f}, {1000 * hi / fh:.2f}] /1000fh) "
              f"bld={t['collisions_static']} pair={t['collisions_pair']} "
              f"lost={t.get('lost')} cont={t.get('contingent_lost')}+{t.get('contingent_other')} "
              f"withdr={t['hold_cascades'] / n:.0f} done={done:.0f}/{spawned:.0f}")


if __name__ == "__main__":
    main()
