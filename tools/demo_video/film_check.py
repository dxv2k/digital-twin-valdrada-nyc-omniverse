"""Compares what the film shows with the run files, second by second."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from tools.demo_video.fleet_data import FleetTrace

RUNS = ("register", "request", "delivery", "wind", "wind_blind")


def recount(folder: Path) -> dict:
    """The event log of the fleet, sorted by time, and the class of every drone, without FleetTrace."""
    events = sorted((json.loads(line) for line in open(folder / "fleet.jsonl")), key=lambda e: e["t"])
    return {"events": events, "cls": np.load(folder / "trace.npz")["drones"][:, 0].astype(int)}


KIND = {"registered": "registered", "requests": "request", "refused": "refused", "landed": "landed"}
PARCELS = {"delivered": "delivered", "stocked": "stocked"}


def count(run: dict, key: str, t: float):
    """The value of a counter at time t from the event log; None for a key that is checked elsewhere."""
    tier, _, name = key.rpartition(".")
    want = {"small": 0, "big": 1}.get(tier)
    mine = lambda e: want is None or run["cls"][e["drone"]] == want
    past = [e for e in run["events"] if e["t"] <= t]
    if name in KIND:
        return sum(e["kind"] == KIND[name] and mine(e) for e in past)
    if name in PARCELS:
        return sum(e["parcels"] for e in past if e["kind"] == PARCELS[name] and mine(e))
    if name == "airborne":
        return sum((e["kind"] == "departed") - (e["kind"] == "landed") for e in past if mine(e))
    if name in ("granted", "granted_first", "granted_later"):
        again = {e["new"] for e in run["events"] if e["kind"] == "amended"}
        again |= {e["claim"] for e in run["events"] if e["kind"] == "request" and e["from"] == "hold"}
        clear = [e for e in past if e["kind"] == "granted" and mine(e) and e["claim"] not in again]
        first = sum(e["tries"] == 1 and not e["waited"] for e in clear)
        return {"granted": len(clear), "granted_first": first, "granted_later": len(clear) - first}[name]
    if tier == "amended":
        return sum(e["kind"] == "amended" and e["way"] == name for e in past)
    if name == "paths_changed":
        return sum(e["kind"] == "amended" for e in past)
    return None


def check(runs: Path, frames: Path) -> int:
    bad = 0
    traces = {}
    for name in RUNS:                                  # every counter of the overlay at every second of the run
        tr = traces[name] = FleetTrace(runs / name)
        tr.verify(np.arange(0.0, tr.t[-1] + 1.0))
        end, m = tr.counters(float("inf")), tr.metrics["fleet"]
        same = {
            "registered": ({k: end[k]["registered"] for k in ("small", "big")}, m["registered"]),
            "delivered": (end["small"]["delivered"], m["parcels_delivered"]),
        }
        for what, (shown, stored) in same.items():
            if shown != stored:
                bad += 1
                print(f"{name}: {what} {shown} in the film, {stored} in metrics.json")
    data = {name: recount(runs / name) for name in RUNS}
    n = values = 0
    for i, line in enumerate(open(frames)):
        if i % 30:                                     # every second of the film
            continue
        f = json.loads(line)
        n += 1
        for key, value in f["shown"].items():
            truth = count(data[f["run"]], key, f["t"])
            if truth is None:
                continue
            values += 1
            if truth != value:
                bad += 1
                print(f"{f['video_s']} s, {f['shot']}: {key} shown {value}, files {truth}")
    print(f"{len(RUNS)} runs verified second by second; {n} seconds of film, {values} numbers compared, {bad} different")
    return 1 if bad else 0
