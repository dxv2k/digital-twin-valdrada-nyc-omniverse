"""Compares what the film shows with the run files, second by second."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from spatialos.config import load_config
from tools.demo_video.fleet_data import FleetTrace

RUNS = ("register", "request", "delivery", "wind", "wind_blind")


def recount(folder: Path) -> dict:
    """The event log of the fleet, sorted by time, and the class of every drone, without FleetTrace."""
    events = sorted((json.loads(line) for line in open(folder / "fleet.jsonl")), key=lambda e: e["t"])
    z = np.load(folder / "trace.npz")
    kernel = []
    with open(folder / "events.jsonl") as f:
        for line in f:
            if '"dock"' in line or '"undock"' in line:
                kernel.append(json.loads(line))
    return {"events": events, "cls": z["drones"][:, 0].astype(int), "home": z["drones"][:, 1].astype(int), "bays": kernel,
            "metrics": json.loads((folder / "metrics.json").read_text())["metrics"],
            "trace": (z["t"], z["off"], z["drone"], z["pos"]), "config": load_config(folder / "config.yaml")}


KIND = {"registered": "registered", "requests": "request", "refused": "refused", "landed": "landed"}
PARCELS = {"delivered": "delivered", "stocked": "stocked"}


def bays_of(run: dict, station: int) -> int:
    fleet = run["config"].fleet
    return int(fleet["warehouses" if station < int(fleet.warehouses.n) else "substations"].bays)


def bay_state(run: dict, station: int, t: float) -> tuple[int, int]:
    """(bays taken, drones in the queue) of a station from the kernel's own log of dock and undock calls."""
    bays = bays_of(run, station)
    n = 0
    for e in run["bays"]:
        if e["t"] <= t and e["detail"]["station"] == f"/city/stations/{station}":
            n += 1 if e["kind"] == "dock" else -1
    return min(n, bays), max(n - bays, 0)


def in_area(run: dict, t: float) -> tuple[int, int]:
    """(flying, standing) drones in the wind area at the recorded moment nearest to t."""
    times, off, drone, pos = run["trace"]
    k = int(np.abs(times - t).argmin())
    d, p = drone[off[k]:off[k + 1]], pos[off[k]:off[k + 1]]
    box = np.array(run["config"].fleet.weather.box_m)
    inside = set(d[((p >= box[:3]) & (p <= box[3:])).all(axis=1)].tolist())
    up = set()
    for e in run["events"]:
        if e["t"] > t:
            break
        if e["kind"] == "departed":
            up.add(e["drone"])
        elif e["kind"] == "landed":
            up.discard(e["drone"])
    return len(inside & up), len(inside - up)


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
    if name in ("charging", "queued"):
        n = {k: sum(e["kind"] == k and mine(e) for e in past) for k in ("dock", "charging", "charged")}
        return n["charging"] - n["charged"] if name == "charging" else n["dock"] - n["charging"]
    if tier.startswith("station"):
        station = int(tier.removeprefix("station"))
        if name == "stock":
            return None
        if name == "bays":
            return bays_of(run, station)
        return bay_state(run, station, t)[name == "queue"]
    if name in ("intrusions", "collisions"):
        return run["metrics"][name]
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
            if key in ("in_area_flying", "in_area_standing"):      # between two samples a drone may cross the edge
                truth = in_area(data[f["run"]], f["t"])[key == "in_area_standing"]
                truth = value if abs(truth - value) <= 1 else truth
            if truth is None:
                continue
            values += 1
            if truth != value:
                bad += 1
                print(f"{f['video_s']} s, {f['shot']}: {key} shown {value}, files {truth}")
    print(f"{len(RUNS)} runs verified second by second; {n} seconds of film, {values} numbers compared, {bad} different")
    return 1 if bad else 0
