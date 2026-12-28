"""Pure reductions behind `metrics.json` (spec 9.6, DESIGN.md §8). No simulation state lives here.

The measured window is `t_start <= t < t_end`, in seconds (rule E3). A value that does not exist is None.
"""
from __future__ import annotations

import json
import math
import os
from collections import Counter
from typing import Iterable, Iterator, Mapping, Sequence

import numpy as np

from spatialos.kernel.calls import (ClaimState, EV_CLAIM_DECISION, EV_CLAIM_STATE, EV_HOLD, EV_SIGNAL,
                                    EV_UNCOVERED_RELEASE)
from spatialos.kernel.signals import SIG_REVOKE

_EPS = 1e-9   # absorbs float error in times that are exact multiples of the step
_NONCONFORMING = ClaimState.NONCONFORMING.name
_CONTINGENT = ClaimState.CONTINGENT.name
_CLEARED = ClaimState.CLEARED.name


def in_window(t: float, t_start: float, t_end: float) -> bool:
    return t_start - _EPS <= t < t_end - _EPS


def mean(values: Sequence[float]) -> float | None:
    """Arithmetic mean; `fsum` makes it independent of the order of the values."""
    return math.fsum(values) / len(values) if values else None


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linearly interpolated percentile, q in [0, 100]."""
    return float(np.percentile(np.asarray(values, dtype=np.float64), q)) if values else None


def ratio(num: float, den: float | None) -> float | None:
    return num / den if den else None


# ---- flights ----------------------------------------------------------------------------------------

def flight_stats(flights: Iterable, t_start: float, t_end: float, cruise_layers: Sequence[int]) -> dict:
    """Flight metrics from records with attributes `spawn, unimpeded, depart, arrive, end, code, reason, layer`
    (times in seconds, None when it did not happen).

    Spawns count by spawn time; everything else by arrival time, else end time (E3).
    """
    spawned = completed = rejected = other = 0
    delays: list[float] = []
    ground: list[float] = []
    layers = {int(iz): 0 for iz in cruise_layers}
    reasons: Counter = Counter()
    for f in flights:
        if f.spawn is not None and in_window(f.spawn, t_start, t_end):
            spawned += 1
        if f.end is not None and in_window(f.end, t_start, t_end):
            reasons[f.reason] += 1
            if f.code == 1:
                rejected += 1
            elif f.code != 0:
                other += 1
        done = f.arrive if f.arrive is not None else f.end
        if done is None or not in_window(done, t_start, t_end):
            continue
        if f.arrive is not None:
            completed += 1
            delays.append(f.arrive - f.spawn - f.unimpeded)
        if f.depart is not None:
            ground.append(f.depart - f.spawn)
        if f.layer in layers:
            layers[f.layer] += 1
    return {
        "flights_spawned": spawned,
        "flights_completed": completed,
        "flights_rejected": rejected,
        "flights_other": other,
        "delay_mean_s": mean(delays),
        "delay_p95_s": percentile(delays, 95),
        "ground_delay_mean_s": mean(ground),
        "ground_delay_p95_s": percentile(ground, 95),
        "cruise_layer_counts": {str(k): v for k, v in layers.items()},
        "end_reasons": {k: reasons[k] for k in sorted(reasons)},
    }


# ---- event log (rule E5) ------------------------------------------------------------------------------

def iter_events(source) -> Iterator[Mapping]:
    """`source` is the path of an `events.jsonl` file or an iterable of event dicts."""
    if isinstance(source, (str, os.PathLike)):
        with open(source) as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)
    else:
        yield from source


def reduce_events(events: Iterable[Mapping], tick_s: float, t_start: float, t_end: float) -> dict:
    """Claim, hold and conformance metrics from the event log, in log order.

    Single events count by their tick. An interval (non-conformance, contingency) belongs to the window
    in which it starts. Claim ids are reused after CLEARED, so intervals are closed as the log is read.
    The mean non-conformance duration covers only the intervals that ended.
    """
    decided = rejected = holds = cascades = uncovered = 0
    nonconforming = contingent = 0
    nc_open: dict[int, tuple[int, bool]] = {}   # claim -> (start tick, started in the window)
    ct_open: dict[int, tuple[int, bool]] = {}
    nc_ticks: list[int] = []
    clear_ticks: list[int] = []
    for ev in events:
        kind = ev["kind"]
        t = ev["t"]
        inside = in_window(t * tick_s, t_start, t_end)
        if kind == EV_CLAIM_STATE:
            claim, to = ev["claim"], ev["detail"]["to"]
            if to != _NONCONFORMING and claim in nc_open:
                start, counted = nc_open.pop(claim)
                if counted:
                    nc_ticks.append(t - start)
            if to == _NONCONFORMING and claim not in nc_open:
                nc_open[claim] = (t, inside)
                nonconforming += inside
            elif to == _CONTINGENT and claim not in ct_open:
                ct_open[claim] = (t, inside)
                contingent += inside
            elif to == _CLEARED and claim in ct_open:
                start, counted = ct_open.pop(claim)
                if counted:
                    clear_ticks.append(t - start)
        elif not inside:
            continue
        elif kind == EV_CLAIM_DECISION:
            decided += 1
            rejected += ev["detail"]["result"] < 0
        elif kind == EV_HOLD:
            holds += 1
        elif kind == EV_SIGNAL:
            detail = ev["detail"]
            cascades += detail["sig"] == SIG_REVOKE and detail["cause"] == "hold"
        elif kind == EV_UNCOVERED_RELEASE:
            uncovered += 1
    return {
        "claims_decided": decided,
        "claims_rejected": rejected,
        "rejected_ratio": ratio(rejected, decided),
        "holds": holds,
        "hold_cascades": cascades,
        "nonconformance_count": nonconforming,
        "nonconformance_mean_ticks": mean(nc_ticks),
        "contingent_count": contingent,
        "time_to_clear_mean_ticks": mean(clear_ticks),
        "time_to_clear_max_ticks": max(clear_ticks, default=None),
        "not_cleared": sum(counted for _, counted in ct_open.values()),
        "uncovered_releases": uncovered,
    }


# ---- timeline rows and wall timings ---------------------------------------------------------------

def table_stats(rows: Sequence[Mapping]) -> dict:
    """Peak table occupancy and queue length from `timeline.csv` rows."""
    out = {f"peak_{name}": max((int(r[name]) for r in rows), default=None)
           for name in ("intervals", "actors", "claims", "tracks")}
    queue = [int(r["queue_len"]) for r in rows]
    out["queue_len_mean"] = mean(queue)
    out["queue_len_max"] = max(queue, default=None)
    for name in ("offnominal", "contingent"):
        values = [int(r.get(name) or 0) for r in rows]
        out[f"{name}_mean"], out[f"{name}_max"] = mean(values), max(values, default=None)
    return out


def tick_stats(rows: Sequence[Mapping], tick_s: float) -> dict:
    """Kernel tick wall time in ms, and the number of ticks longer than `tick_s`."""
    walls = [float(r["tick_wall_s"]) for r in rows]
    ms = [w * 1e3 for w in walls]
    return {
        "tick_ms_median": percentile(ms, 50),
        "tick_ms_p99": percentile(ms, 99),
        "tick_ms_max": max(ms, default=None),
        "tick_overruns": sum(w > tick_s for w in walls),
    }


def decisions_in_window(decision_times: Sequence[float], all_rows: Sequence[Mapping],
                        window_rows: Sequence[Mapping]) -> Sequence[float]:
    """The decision times of the measured window. The kernel appends one time per decided request, in
    order, and each timeline row says how many were decided in its tick; when the two do not add up (a
    partial timeline) every decision time is used."""
    counts = [int(r.get("decided", 0)) for r in all_rows]
    if sum(counts) != len(decision_times) or not window_rows:
        return decision_times
    first_tick, last_tick = int(window_rows[0]["tick"]), int(window_rows[-1]["tick"])
    start = end = offset = 0
    for r, n in zip(all_rows, counts):
        tick = int(r["tick"])
        if tick < first_tick:
            start = offset + n
        if tick <= last_tick:
            end = offset + n
        offset += n
    return decision_times[start:end]


def decision_stats(decision_times: Sequence[float]) -> dict:
    """Claim decision time per request, in µs, from wall seconds."""
    us = np.asarray(decision_times, dtype=np.float64) * 1e6
    if not us.size:
        return {"decision_us_median": None, "decision_us_p99": None}
    median, p99 = np.percentile(us, (50, 99)).tolist()
    return {"decision_us_median": median, "decision_us_p99": p99}


def loop_stats(wall: Mapping) -> dict:
    """Real-time factor (`sim_s / wall_s`) and the loop's wall-time split."""
    out = {key: None if wall.get(key) is None else float(wall[key])
           for key in ("wall_s", "world_s", "eval_s", "actors_s", "kernel_s")}
    sim_s = wall.get("sim_s")
    out["rtf"] = None if sim_s is None else ratio(float(sim_s), out["wall_s"])
    return out
