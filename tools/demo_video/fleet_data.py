"""Reads a run of the two-tier fleet (`trace.npz`, `fleet.jsonl`, `config.yaml`, `metrics.json`; DESIGN.md 10.6):
positions, claimed routes and the counters of any moment of the film.

Times are seconds of the simulation; an event of tick k has happened at k * tick_s.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from spatialos.config import load_config

SMALL, BIG = 0, 1
TIERS = ("small", "big")
WAREHOUSE, SUBSTATION = 0, 1
WAYS = ("layer", "around", "divert", "back")
_WAIT_ENDS = ("granted", "departed", "landed", "amended")      # what ends a drone's waiting for the weather
# counter -> the event kind it counts; `parcels` counters add the event's parcels
_EVENTS = {"registered": "registered", "requests": "request", "refused": "refused", "departed": "departed",
           "landed": "landed", "docked": "dock", "charges": "charging", "charged": "charged"}
_PARCELS = {"delivered": "delivered", "stocked": "stocked"}
# columns of `claims`
_ID, _DRONE, _GRANTED, _CLEARED, _VA, _VB, _PA, _PB, _DEPART, _ARRIVE = range(10)


class FleetTrace:
    def __init__(self, folder) -> None:
        self.folder = Path(folder)
        cfg = load_config(self.folder / "config.yaml")
        self.tick_s = float(cfg.time.tick_s)
        self.voxel = np.array(cfg.grid.voxel_size_m, float)
        self.bays = (int(cfg.fleet.warehouses.bays), int(cfg.fleet.substations.bays))
        self._start_stock = (0, int(cfg.fleet.substations.stock))
        self.metrics = json.loads((self.folder / "metrics.json").read_text())
        with np.load(self.folder / "trace.npz") as z:
            self.t, self.off, self._drone, self._pos = (z[k] for k in ("t", "off", "drone", "pos"))
            self.drones, self.serials, self.stations, self.pads, self.houses = (
                z[k] for k in ("drones", "serials", "stations", "pads", "houses"))
            self.claims, self.volumes, self.points, stock = (z[k] for k in ("claims", "volumes", "points", "stock"))
        self.cls = self.drones[:, 0].astype(np.int8)          # by drone number
        with open(self.folder / "fleet.jsonl") as f:
            self.events = [json.loads(line) for line in f]
        self._index_events()
        self._index_claims(stock)
        self._index_headings()

    # ---- prepared once
    def _index_events(self) -> None:
        times = {(name, tier): [] for name in [*_EVENTS, *_PARCELS, "granted_first", "granted_offered",
                                                "granted_waited", *(f"amended_{w}" for w in WAYS)] for tier in (SMALL, BIG)}
        parcels = {key: [] for key in times if key[0] in _PARCELS}
        counter_of = {kind: name for name, kind in (_EVENTS | _PARCELS).items()}
        waits = {SMALL: ([], []), BIG: ([], [])}              # start and end of every wait
        waiting: dict[int, float] = {}
        # a new claim for a flight in the air (amended, after a hold) is not a flight cleared from the ground
        regrants = {e["new"] for e in self.events if e["kind"] == "amended"}
        regrants |= {e["claim"] for e in self.events if e["kind"] == "request" and e["from"] == "hold"}
        self._of_drone: dict[int, list] = {}
        cls = self.cls.tolist()
        for e in self.events:
            kind, d, s = e["kind"], e["drone"], e["t"] * self.tick_s
            self._of_drone.setdefault(d, []).append(e)
            tier = cls[d]
            if kind in _WAIT_ENDS and d in waiting:
                waits[tier][0].append(waiting.pop(d))
                waits[tier][1].append(s)
            if kind == "waits":
                waiting.setdefault(d, s)
                continue
            if kind == "granted":
                if e["claim"] in regrants:
                    continue
                name = "granted_waited" if e["waited"] else "granted_first" if e["tries"] == 1 else "granted_offered"
            elif kind == "amended":
                name = f"amended_{e['way']}"
            else:
                name = counter_of.get(kind)
                if name is None:
                    continue
            times[name, tier].append(s)
            if name in _PARCELS:
                parcels[name, tier].append(e["parcels"])
        for d, start in waiting.items():
            waits[cls[d]][0].append(start)
            waits[cls[d]][1].append(np.inf)
        self._times = {k: np.sort(np.array(v, float)) for k, v in times.items()}
        self._sums = {}
        for key, v in parcels.items():
            order = np.argsort(np.array(times[key], float), kind="stable")
            self._sums[key] = np.concatenate([[0], np.cumsum(np.array(v, np.int64)[order])])
        self._waits = {k: (np.sort(np.array(a, float)), np.sort(np.array(b, float))) for k, (a, b) in waits.items()}

    def _index_claims(self, stock: np.ndarray) -> None:
        c = self.claims = self.claims.reshape(-1, 10).astype(np.int64)
        self._granted = c[:, _GRANTED] * self.tick_s
        self._cleared = np.where(c[:, _CLEARED] < 0, np.inf, c[:, _CLEARED] * self.tick_s)
        self._row_of = {cid: i for i, cid in enumerate(c[:, _ID].tolist())}
        # the pad a route starts and ends on (-1: a roof)
        column = lambda xyz: [tuple(v) for v in np.floor(xyz[:, :2] / self.voxel[:2]).astype(int).tolist()]
        pad_at = {key: i for i, key in enumerate(column(self.pads[:, 2:4]))}
        ends, first = column(self.points), column(self.volumes[:, :2] * self.voxel[:2] + 0.5 * self.voxel[:2])
        pad = lambda rows: np.array([pad_at.get(key, -1) for key in rows], int)
        # a claim without points only keeps a pad under a drone that stands on it
        self._keeps = c[:, _PA] == c[:, _PB]
        self._pad_from = pad(first[va] if keep else ends[a]
                             for va, a, keep in zip(c[:, _VA].tolist(), c[:, _PA].tolist(), self._keeps.tolist()))
        self._pad_to = pad((-1, -1) if keep else ends[b - 1]
                           for b, keep in zip(c[:, _PB].tolist(), self._keeps.tolist()))
        stock = stock.reshape(-1, 5)
        self._stock = {}
        for s in np.unique(stock[:, 1]).tolist():
            rows = stock[stock[:, 1] == s]
            rows = rows[np.argsort(rows[:, 0], kind="stable")]
            self._stock[int(s)] = (rows[:, 0] * self.tick_s, rows)

    def _index_headings(self) -> None:
        """Heading per trace row: of the last horizontal movement, before the first one that of the first."""
        n = len(self.drones)
        self._head = np.full(len(self._drone), np.nan, np.float32)
        for order in (range(len(self.t)), range(len(self.t) - 1, -1, -1)):
            last, at = np.full(n, np.nan, np.float32), np.full((n, 2), np.nan, np.float32)
            forward = order.step > 0
            for k in order:
                rows = slice(self.off[k], self.off[k + 1])
                d, xy = self._drone[rows], self._pos[rows, :2]
                step = (xy - at[d]) if forward else (at[d] - xy)
                moved = np.abs(step).sum(axis=1) > 0.2               # nan (not seen before) compares False
                last[d[moved]] = np.arctan2(step[moved, 1], step[moved, 0])
                at[d] = xy
                head = self._head[rows]
                self._head[rows] = np.where(np.isnan(head), last[d], head)
        np.nan_to_num(self._head, copy=False)

    def place(self, name: str) -> np.ndarray:
        """(x, y, z) of the pad or roof an event names as `/city/pads/<n>`: rows of `pads`, then of `houses`.
        (A request made while holding in the air says from "hold", which is no place.)"""
        n = int(name.rsplit("/", 1)[1])
        return self.pads[n, 2:5] if n < len(self.pads) else self.houses[n - len(self.pads), :3]

    # ---- positions
    def _sample(self, t: float) -> tuple[int, float]:
        k = int(np.clip(np.searchsorted(self.t, t, side="right") - 1, 0, len(self.t) - 1))
        if k + 1 == len(self.t):
            return k, 0.0
        return k, float(np.clip((t - self.t[k]) / (self.t[k + 1] - self.t[k]), 0.0, 1.0))

    def _between(self, k: int, w: float):
        """Drones of sample k with their position a part `w` of the way to sample k + 1."""
        a = slice(self.off[k], self.off[k + 1])
        drones, pos = self._drone[a], self._pos[a]
        if w > 0:
            b = slice(self.off[k + 1], self.off[k + 2])
            row = np.full(len(self.drones), -1)
            row[self._drone[b]] = np.arange(b.start, b.stop)
            j = row[drones]
            pos = np.where(j[:, None] >= 0, pos + w * (self._pos[j] - pos), pos).astype(np.float32)
        return drones, pos

    def at(self, t: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(drone numbers (N,), positions (N, 3) metres, headings (N,) radians from +x) of the drones in the trace."""
        k, w = self._sample(t)
        drones, pos = self._between(k, w)
        return drones, pos, self._head[self.off[k]:self.off[k + 1]]

    def trail(self, t: float, seconds: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The way flown in the last `seconds`: (segments (S, 2, 3), drone number (S,), age (S,) 0 now .. 1 oldest).
        Drones that stand still have none."""
        k, w = self._sample(t)
        first = max(int(np.searchsorted(self.t, t - seconds, side="left")), 0)
        steps = [self._between(j, 0.0) for j in range(first, k + 1)]
        times = self.t[first:k + 1].tolist()
        if w > 0:
            steps.append(self._between(k, w))
            times.append(t)
        row = np.full(len(self.drones), -1)
        segments, drones, ages = [], [], []
        for (da, pa), (db, pb), tb in zip(steps, steps[1:], times[1:]):
            row[:] = -1
            row[db] = np.arange(len(db))
            j = row[da]
            keep = j >= 0
            seg = np.stack([pa[keep], pb[j[keep]]], axis=1)
            moved = np.abs(seg[:, 1] - seg[:, 0]).sum(axis=1) > 0.05
            segments.append(seg[moved])
            drones.append(da[keep][moved])
            ages.append(np.full(int(moved.sum()), min(max((t - tb) / seconds, 0.0), 1.0), np.float32))
        if not segments:
            return np.empty((0, 2, 3), np.float32), np.empty(0, self._drone.dtype), np.empty(0, np.float32)
        return np.concatenate(segments), np.concatenate(drones), np.concatenate(ages)

    # ---- claims. A `claim` below is a row of `claims`; events name claim ids (`claim_row`).
    def claim_row(self, claim_id: int) -> int:
        return self._row_of[claim_id]

    def claim_drone(self, claim: int) -> int:
        return int(self.claims[claim, _DRONE])

    def claim_times(self, claim: int) -> tuple[float, float, float, float]:
        """(granted, departure, arrival, cleared; inf while not cleared) in seconds."""
        c = self.claims[claim]
        return (float(self._granted[claim]), c[_DEPART] * self.tick_s, c[_ARRIVE] * self.tick_s,
                float(self._cleared[claim]))

    def claims_at(self, t: float) -> np.ndarray:
        """Claims granted and not cleared at t."""
        return np.nonzero((self._granted <= t) & (self._cleared > t))[0]

    def route_points(self, claim: int) -> np.ndarray:
        """Corners (K, 3) of the route in metres; none for a claim that only keeps a pad."""
        return self.points[self.claims[claim, _PA]:self.claims[claim, _PB]]

    def cells(self, claim: int, t: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The voxels still claimed at t, in the order in which the drone gets them: indices (N, 3), which of them are
        the drone's at this moment, and the seconds at which each one becomes its."""
        v = self.volumes[self.claims[claim, _VA]:self.claims[claim, _VB]]
        tick = t / self.tick_s
        v = v[v[:, 4] > tick]
        v = v[np.argsort(v[:, 3], kind="stable")]
        return v[:, :3], v[:, 3] <= tick, v[:, 3] * self.tick_s

    # ---- numbers
    def counters(self, t: float) -> dict:
        """{"small" | "big" | "all": {name: int}}. Since the start: registered, requests; flights cleared from the
        ground: granted_first (at the first request), granted_offered (at a slot offered after a refusal),
        granted_waited (after a time with no slot or no way); refused, departed, landed, delivered and stocked
        (parcels), amended_layer / _around / _divert / _back. At this moment: airborne, charging, queued (docked,
        no bay yet), waiting (for the weather)."""
        out = {}
        for tier, name in enumerate(TIERS):
            n = {key: int(np.searchsorted(times, t, side="right"))
                 for (key, k), times in self._times.items() if k == tier}
            for key in _PARCELS:
                n[key] = int(self._sums[key, tier][n[key]])
            n["airborne"] = n["departed"] - n["landed"]
            n["charging"] = n["charges"] - n["charged"]
            n["queued"] = n.pop("docked") - n.pop("charges")
            starts, ends = self._waits[tier]
            n["waiting"] = int(np.searchsorted(starts, t, side="right") - np.searchsorted(ends, t, side="right"))
            del n["charged"]
            out[name] = n
        out["all"] = {key: out["small"][key] + out["big"][key] for key in out["small"]}
        return out

    def station_state(self, station: int, t: float) -> dict:
        """Station = row of `stations`. {"kind", "pads": "free" | "claimed" (a granted route ends there) | "occupied",
        in the order of `pad_rows`, "roles" (0 big, 1 departure, 2 arrival), "pad_rows", "taken", "bays", "queue",
        "stock"}."""
        rows = np.nonzero(self.pads[:, 0] == station)[0]
        state = np.zeros(len(self.pads) + 1, np.int8)            # the last one takes the ends on roofs (-1)
        live = self.claims_at(t)
        arrived = self.claims[live, _ARRIVE] * self.tick_s <= t
        state[self._pad_to[live][~arrived]] = 1
        state[self._pad_to[live][arrived]] = 2
        state[self._pad_from[live][self._keeps[live] | (self.claims[live, _DEPART] * self.tick_s > t)]] = 2
        kind = int(self.stations[station, 0])
        times, stock = self._stock.get(station, (np.empty(0), None))
        i = int(np.searchsorted(times, t, side="right")) - 1
        parcels, taken, queue = (self._start_stock[kind], 0, 0) if i < 0 else stock[i, 2:5].tolist()
        return {"kind": kind, "pads": [("free", "claimed", "occupied")[s] for s in state[rows].tolist()],
                "roles": self.pads[rows, 1].astype(int).tolist(), "pad_rows": rows.tolist(), "taken": int(taken),
                "bays": self.bays[kind], "queue": int(queue), "stock": int(parcels)}

    def story(self, drone: int, t0: float = 0.0, t1: float = np.inf) -> list[dict]:
        """Its events with t0 <= time < t1 as in `fleet.jsonl`, plus "s", the time in seconds."""
        return [e | {"s": e["t"] * self.tick_s} for e in self._of_drone.get(drone, ())
                if t0 <= e["t"] * self.tick_s < t1]

    def verify(self, times) -> None:
        """Counts `fleet.jsonl` again, event by event, and fails if `counters` differs at any of `times`."""
        with open(self.folder / "fleet.jsonl") as f:
            events = sorted((json.loads(line) for line in f), key=lambda e: e["t"])
        names = ("registered", "requests", "granted_first", "granted_offered", "granted_waited", "refused", "departed", "landed",
                 "delivered", "stocked", *(f"amended_{w}" for w in WAYS))
        total = [dict.fromkeys(names, 0) for _ in TIERS]
        airborne, charging, docked, waiting = [set(), set()], [set(), set()], [set(), set()], [set(), set()]
        regrants = {e["new"] for e in events if e["kind"] == "amended"}
        regrants |= {e["claim"] for e in events if e["kind"] == "request" and e["from"] == "hold"}
        i = 0
        for t in sorted(float(t) for t in times):
            while i < len(events) and events[i]["t"] * self.tick_s <= t:
                e = events[i]
                i += 1
                kind, d = e["kind"], e["drone"]
                tier = int(self.cls[d])
                n = total[tier]
                if kind in _WAIT_ENDS:
                    waiting[tier].discard(d)
                if kind == "registered":
                    n["registered"] += 1
                elif kind == "request":
                    n["requests"] += 1
                elif kind == "refused":
                    n["refused"] += 1
                elif kind == "granted":
                    if e["claim"] not in regrants:
                        how = "waited" if e["waited"] else "first" if e["tries"] == 1 else "offered"
                        n[f"granted_{how}"] += 1
                elif kind == "departed":
                    n["departed"] += 1
                    airborne[tier].add(d)
                elif kind == "landed":
                    n["landed"] += 1
                    airborne[tier].remove(d)
                elif kind in ("delivered", "stocked"):
                    n[kind] += e["parcels"]
                elif kind == "amended":
                    n[f"amended_{e['way']}"] += 1
                elif kind == "waits":
                    waiting[tier].add(d)
                elif kind == "dock":
                    docked[tier].add(d)
                elif kind == "charging":
                    docked[tier].remove(d)
                    charging[tier].add(d)
                elif kind == "charged":
                    charging[tier].remove(d)
            got = self.counters(t)
            for tier, name in enumerate(TIERS):
                want = total[tier] | {"airborne": len(airborne[tier]), "charging": len(charging[tier]),
                                      "queued": len(docked[tier]), "waiting": len(waiting[tier])}
                if got[name] != want:
                    diff = {k: (got[name].get(k), v) for k, v in want.items() if got[name].get(k) != v}
                    raise AssertionError(f"counters({t}) {name}: (counters, files) {diff}")
