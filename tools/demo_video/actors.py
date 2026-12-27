"""The drones and stations of a run as props of the Valdrada simulation: which model stands where at second t.

A drone in the air or on a pad is where the run has it. In its station the run only knows that it charges, waits or is at
home: here it gets a place for that (a charger bay, a slot of the rack) and a cart takes it there. Everything is true size.
Rows are those of `World.set_props`: [id, model, x, y, z, yaw, pitch, roll, spin], metres of the simulation (east, north,
up) and degrees.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from functools import cached_property
from pathlib import Path

import numpy as np

from tools.demo_video.fleet_data import BIG, SMALL, WAREHOUSE, FleetTrace
from tools.demo_video.render import REPO
from tools.demo_video.roofs import legs_on_roof

ROOFS = REPO / "out/film/roofs.npy"      # written by roofs.py

CART_S = 9.0                 # a ride between pad, charger and rack
LIFT_S = 4.0                 # a cargo drone comes up through its pad from the hall below, and goes down again
LIFT_M = 3.0
TILT = 0.6                   # degrees nose down per m/s
NEAR_ROOF_M = 700.0          # landing tables are placed on the roofs this near to the camera's target
PARKED_M = 600.0             # drones in a station farther from the camera than this are smaller than two pixels
FIRST_STATION, FIRST_ROOF, FIRST_CART = 100_000, 200_000, 400_000      # prop ids; a drone's id is its number


class Actors:
    def __init__(self, tr: FleetTrace, origin_m, models: Path) -> None:
        self.tr, self.origin, self.models = tr, np.asarray(origin_m, float), models
        self.info = json.loads((models / "models.json").read_text())
        self.surface = float(self.info["pad_small"]["surface_height"])
        n = len(tr.stations)
        pads = [tr.pads[tr.pads[:, 0] == s] for s in range(n)]
        self.layout = [Station(p, int(tr.stations[s, 0]), self.info) for s, p in enumerate(pads)]
        self.home = tr.drones[:, 1].astype(int)
        slot = np.zeros(len(tr.drones), int)
        for s in range(n):
            d = np.nonzero((self.home == s) & (np.arange(len(slot)) > 0))[0]
            slot[d] = np.arange(len(d))
        self.slot = slot

    # ---- models that do not move
    def write_stations(self) -> None:
        """One USD per different station layout, made of the single models."""
        for st in {s.name: s for s in self.layout}.values():
            (self.models / f"{st.name}.usda").write_text(st.usda())

    @cached_property
    def standing(self) -> list[list]:
        # a station's file has the axes of the stage: x east, z south
        return [self._row(FIRST_STATION + s, st.name, (*st.middle, 0.0), -90.0) for s, st in enumerate(self.layout)]

    def roofs(self, target) -> list[list]:
        h = self.tr.houses
        near = np.nonzero((np.hypot(h[:, 0] - target[0], h[:, 1] - target[1]) < NEAR_ROOF_M) & (self.legs >= 3))[0]
        return [self._row(FIRST_ROOF + i, "pad_roof", h[i, :3], 0.0) for i in near.tolist()]

    @cached_property
    def legs(self) -> np.ndarray:
        """Per home: the legs of its landing table that stand on the roof, 0 to 4."""
        return legs_on_roof(self.tr.houses, ROOFS)

    # ---- drones
    def at(self, t: float, eye, target, reach: float, most: int = 140) -> list[list]:
        """Every prop of the moment: the stations, the roofs around `target`, and the `most` drones nearest to the
        camera within `reach` metres."""
        drones, pos, head = self.tr.at(t)
        before, after = self._velocity(t, drones, pos)
        rows = []
        far = np.linalg.norm(pos - np.asarray(eye), axis=1)
        for i in np.argsort(far)[:most].tolist():
            if far[i] > reach:
                break
            rows.append(self._flying(int(drones[i]), pos[i], float(head[i]), before[i], after[i], t))
        gone = set(drones.tolist())
        for s, st in enumerate(self.layout):
            if np.linalg.norm(np.array([*st.middle, 0.0]) - eye) < PARKED_M:
                rows += self._parked(s, t, gone)
        return self.standing + self.roofs(target) + rows

    def _velocity(self, t: float, drones, pos) -> tuple[np.ndarray, np.ndarray]:
        """Metres per second over the last and the next half second; 0 where the drone is not in the trace."""
        out = []
        for dt in (-0.5, 0.5):
            d, p, _ = self.tr.at(max(t + dt, 0.0))
            row = np.full(len(self.tr.drones), -1)
            row[d] = np.arange(len(d))
            j = row[drones]
            out.append(np.where((j >= 0)[:, None], (p[j] - pos) / dt, 0.0) if len(d) else np.zeros_like(pos))
        return out[0], out[1]

    def _flying(self, d: int, p, head: float, before, after, t: float) -> list:
        v = 0.5 * (before + after)
        big = self.tr.cls[d] == BIG
        moving = np.abs(before).max() > 0.3 or np.abs(after).max() > 0.3
        speed = float(np.hypot(v[0], v[1]))
        # a pad's platform is 15 cm high; the run has its pads on the ground
        z = p[2] + self.surface * np.clip(1.0 - p[2] / 6.0, 0.0, 1.0)
        turn = np.arctan2(v[1], v[0]) if speed > 0.5 else head
        model = "drone_cargo" if big else "drone_small_parcel" if self.loaded(d, t) else "drone_small"
        return self._row(d, model, (p[0], p[1], z), np.degrees(turn), -TILT * speed if speed > 0.5 else 0.0, spin=moving)

    @cached_property
    def _out(self) -> dict[int, np.ndarray]:
        """drone -> (departure from its station, delivery) times of its trips."""
        out = defaultdict(list)
        left: dict[int, float] = {}
        for e in self.tr.events:
            if e["kind"] == "departed" and int(e["at"].rsplit("/", 1)[1]) < len(self.tr.pads):
                left[e["drone"]] = e["t"] * self.tr.tick_s
            elif e["kind"] == "delivered":
                out[e["drone"]].append((left[e["drone"]], e["t"] * self.tr.tick_s))
        for d, t in left.items():                      # on its way at the end of the run
            if self.tr.cls[d] == SMALL and (d not in out or out[d][-1][0] < t):
                out[d].append((t, np.inf))
        return {d: np.array(v) for d, v in out.items()}

    def loaded(self, d: int, t: float) -> bool:
        trips = self._out.get(d)
        return trips is not None and bool(((trips[:, 0] - CART_S - 1.0 <= t) & (t < trips[:, 1])).any())

    # ---- drones in their station
    @cached_property
    def _stays(self) -> dict[int, list[tuple]]:
        """station -> (from, to, drone, place, place before) of every stay between two flights: a place is ("pad", n),
        ("bay", n) or ("home", slot). The bays are given out in the order of the charging events, lowest free one first."""
        tr, tick = self.tr, self.tr.tick_s
        stays = defaultdict(list)
        free: dict[int, list[int]] = {s: list(range(len(st.bays))) for s, st in enumerate(self.layout)}
        here = {d: (-np.inf, int(self.home[d]), ("home", int(self.slot[d])), None) for d in range(1, len(tr.drones))}

        def move(d: int, t: float, station: int | None, place) -> None:
            """The drone leaves where it is and goes to `place`; None: it is in the trace from now on."""
            was = None
            if d in here:
                t0, s, old, older = here.pop(d)
                t = max(t, t0)
                if t > t0:
                    stays[s].append((t0, t, d, old, older))
                was = old if t > t0 or older is None else older
            if station is not None:
                here[d] = (t, station, place, was)

        for e in tr.events:
            d, t, kind = e["drone"], e["t"] * tick, e["kind"]
            if kind in ("departed", "landed"):
                pad = int(e["at"].rsplit("/", 1)[1])
                if pad >= len(tr.pads):
                    continue
                s = int(tr.pads[pad, 0])
                if kind == "landed":
                    move(d, self._vanishes(d, t), s, ("pad", pad))
                else:
                    first = self._appears(d, t)
                    move(d, first - self._ride(d), s, ("pad", pad))
                    move(d, first, None, None)
            elif kind == "dock":
                move(d, t, e["station"], ("home", int(self.slot[d])))
            elif kind == "charging":
                move(d, t, e["station"], ("bay", free[e["station"]].pop(0)))
            elif kind == "charged":
                s, bay = here[d][1], here[d][2][1]
                free[s] = sorted([*free[s], bay])
                move(d, t, s, ("home", int(self.slot[d])))
        for d, (t0, s, place, was) in here.items():
            stays[s].append((t0, np.inf, d, place, was))
        return dict(stays)

    def _ride(self, d: int) -> float:
        return LIFT_S if self.tr.cls[d] == BIG else CART_S

    @cached_property
    def _seen(self) -> dict[int, np.ndarray]:
        """drone -> the recorded times at which it is in the trace."""
        order = np.argsort(self.tr._drone, kind="stable")
        times = np.repeat(self.tr.t, np.diff(self.tr.off))[order]
        ids = self.tr._drone[order]
        cut = np.nonzero(np.diff(ids))[0] + 1
        return {int(i[0]): v for i, v in zip(np.split(ids, cut), np.split(times, cut)) if len(i)}

    def _appears(self, d: int, t: float) -> float:
        """The first recorded moment of the presence in which the drone departs at t."""
        s = self._seen[d]
        i = min(int(np.searchsorted(s, t)), len(s) - 1)
        while i > 0 and s[i] - s[i - 1] < 1.0:
            i -= 1
        return float(s[i])

    def _vanishes(self, d: int, t: float) -> float:
        s = self._seen[d]
        i = min(int(np.searchsorted(s, t)), len(s) - 1)
        while i + 1 < len(s) and s[i + 1] - s[i] < 1.0:
            i += 1
        return float(s[i])

    def _parked(self, station: int, t: float, gone: set) -> list[list]:
        rows = []
        st = self.layout[station]
        for t0, t1, d, place, was in self._stays.get(station, ()):
            if not t0 <= t < t1 or d in gone:
                continue
            big = self.tr.cls[d] == BIG
            at, yaw = st.place(place, self.tr)
            w = float(np.clip((t - t0) / min(self._ride(d), t1 - t0), 0.0, 1.0)) if was is not None else 1.0
            if big and "home" in (place[0], was and was[0]):        # at home it is in the hall below the pads
                pad, up = (place, w) if place[0] == "pad" else (was, 1.0 - w)
                if pad is not None and pad[0] == "pad" and 0.0 < up:
                    at, yaw = st.place(pad, self.tr)
                    rows.append(self._row(d, "drone_cargo", (*at[:2], at[2] - LIFT_M * (1.0 - up)), yaw))
                continue
            if w < 1.0:
                start, yaw0 = st.place(was, self.tr)
                p, step = _along(np.array([start, st.gate(start), st.gate(at), at]), w * w * (3.0 - 2.0 * w))
                cart = "cart_big" if big else "cart_small"
                yaw = np.degrees(np.arctan2(step[1], step[0])) if np.abs(step[:2]).sum() > 1e-6 else yaw0
                rows.append(self._row(FIRST_CART + d, cart, (*p[:2], 0.0), yaw))
                at = (*p[:2], float(self.info[cart]["deck_height"]))
            model = "drone_cargo" if big else "drone_small_parked" if place[0] == "home" and w >= 1.0 else \
                "drone_small_parcel" if self.loaded(d, t) else "drone_small"
            rows.append(self._row(d, model, at, yaw))
        return rows

    def _row(self, prop: int, model: str, p, yaw: float, pitch: float = 0.0, spin: bool = False) -> list:
        x, y, z = (np.asarray(p, float) + self.origin).tolist()
        return [int(prop), model, round(x, 4), round(y, 4), round(z, 4), round(float(yaw), 3), round(float(pitch), 3), 0.0, int(spin)]


def _along(way: np.ndarray, w: float) -> tuple[np.ndarray, np.ndarray]:
    leg = np.linalg.norm(np.diff(way, axis=0), axis=1)
    reach = np.concatenate([[0.0], np.cumsum(leg)])
    s = w * reach[-1]
    k = int(np.clip(np.searchsorted(reach, s, side="right") - 1, 0, len(leg) - 1))
    step = way[k + 1] - way[k]
    return way[k] + step * (s - reach[k]) / max(leg[k], 1e-9), step


class Station:
    """Where the models of a station stand: its pads are 3 rows of 5; the chargers are between the first two rows,
    the rack of the small drones (or the second row of chargers of a warehouse) between the last two."""

    def __init__(self, pads: np.ndarray, kind: int, info: dict) -> None:
        xy = pads[:, 2:4]
        self.surface = float(info["pad_small"]["surface_height"])
        lo, hi = xy.min(axis=0), xy.max(axis=0)
        self.middle = (lo + hi) / 2
        self.long = int(hi[1] - lo[1] > hi[0] - lo[0])           # the axis of the long side
        self.half = (hi - lo) / 2 + 10.0
        u, v = np.eye(2)[self.long], np.eye(2)[1 - self.long]
        self.u, self.v = u, v
        # models have their long side along their own x; east is 0 degrees and a model looks along its z
        self.yaw = 90.0 if self.long == 0 else 180.0
        warehouse = kind == WAREHOUSE
        side = 10.0                                               # half way between two rows of pads
        self.parts = [("pad_big" if role == 0 else "pad_small", *(p - self.middle), self.yaw) for role, p in zip(pads[:, 1], xy)]
        self.bays, self.slots = [], []
        model = "charger_big" if warehouse else "charger_small"
        for k in ((-side, side) if warehouse else (-side,)):
            self.parts.append((model, *(k * v), self.yaw))
            self.bays += [self._world(k * v, b) for b in info[model]["bays"]]
        if not warehouse:
            self.parts.append(("rack_small", *(side * v), self.yaw))
            self.slots = [self._world(side * v, b) for b in info["rack_small"]["slots"]]
            self.out = info["rack_small"]["slot_yaw_deg"]
        self.parts.append(("shelter", *(-side * v + 32.0 * u), self.yaw))
        self.parts.append(("cartons", *(-side * v - 14.0 * u), self.yaw))
        self.parts.append(("cartons", *(-side * v - 17.0 * u), self.yaw))
        a, b = self.half @ np.abs(u), self.half @ np.abs(v)
        for k in np.arange(-a + 5.0, a, 10.0):
            for end in (-1, 1):
                if abs(k) > 6.0 or end > 0:                       # a gate in the middle of one long side
                    self.parts.append(("fence_10m", *(k * u + end * (b - 0.5) * v), self.yaw))
        for k in np.arange(-b + 5.0, b, 10.0):
            for end in (-1, 1):
                self.parts.append(("fence_10m", *(k * v + end * (a - 0.5) * u), self.yaw + 90.0))
        key = [kind, self.long, pads[:, 1].astype(int).tolist(), (xy - self.middle).tolist()]
        self.name = f"station_{'warehouse' if warehouse else 'sub'}_{hashlib.sha1(json.dumps(key).encode()).hexdigest()[:8]}"

    def _world(self, at, model_xyz) -> np.ndarray:
        """A point of a model that stands at `at` (metres from the middle, turned by the station's yaw), grid metres."""
        x, y, z = model_xyz
        a = np.radians(self.yaw)
        forward, left = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
        return np.array([*(self.middle + at + z * forward + x * left), y])

    def place(self, place, tr) -> tuple[tuple, float]:
        what, n = place
        if what == "pad":
            return (*tr.pads[n, 2:4], self.surface), self.yaw
        if what == "bay":
            return tuple(self.bays[n]), self.yaw
        if not self.slots:                                        # a warehouse has no rack
            return (*self.middle, 0.0), self.yaw
        return tuple(self.slots[n]), self.yaw + self.out[n]

    def gate(self, p) -> tuple:
        """The point of the lane along the long side that is nearest to p: carts do not drive through a charger."""
        d = np.asarray(p[:2]) - self.middle
        k = float(d @ self.v)
        lane = np.sign(k) * 5.0 if abs(k) > 1e-6 else 5.0
        q = self.middle + (d @ self.u) * self.u + lane * self.v
        return (*q, p[2])

    def usda(self) -> str:
        rows = []
        for i, (model, x, y, yaw) in enumerate(self.parts):
            # stage frame: x east, y up, z south; a model's own z axis is turned to `yaw` degrees from east to north
            rows.append(f'''    def Xform "P{i}" (prepend references = @./{model}.usda@)
    {{
        double3 xformOp:translate = ({x:.3f}, 0, {-y:.3f})
        double xformOp:rotateY = {yaw + 90.0:.3f}
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:rotateY"]
    }}
''')
        return ('#usda 1.0\n(\n    defaultPrim = "Station"\n    metersPerUnit = 1\n    upAxis = "Y"\n)\n\ndef Xform "Station"\n{\n'
                + "".join(rows) + "}\n")

