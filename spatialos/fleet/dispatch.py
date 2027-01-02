"""The dispatcher: orders, stock, pads and charged drones -> flights (DESIGN 10.6).

It never decides about space, the kernel does. Its picture of the pads (`booked`) only serves to ask where the
answer is likely to be yes: a request for a pad that is known to be taken would be refused, thousands per tick.
"""
from __future__ import annotations

import json
from collections import Counter, deque
from math import ceil

import numpy as np

from spatialos.fleet.stations import ARRIVAL, DEPARTURE, SUBSTATION, WAREHOUSE, Layout
from spatialos.kernel.calls import NAME_PADS, NAME_STATIONS, NAME_WEATHER
from spatialos.lib.route import RoutePlanner

SMALL, BIG = 0, 1                                      # class numbers, as in trace.npz
CLASSES = ("small", "big")


class ClassSpec:
    """What the library knows of a drone class."""

    def __init__(self, cls: int, cfg, grid, static: np.ndarray) -> None:
        spec = cfg["fleet"]["classes"][CLASSES[cls]]
        self.cls = cls
        self.name = CLASSES[cls]
        self.payload = int(spec["payload"])
        self.max_wind = float(spec["max_wind_mps"])
        self.charge_ticks = ticks_of(cfg, spec["charge_s"])
        self.planner = RoutePlanner(grid, static, {**cfg["lib"], "cruise_speed": spec["cruise_speed"],
                                                   "column_speed": spec["column_speed"]}, layers=spec["layers"])


def ticks_of(cfg, seconds) -> int:
    return ceil(float(seconds) / float(cfg["time"]["tick_s"]))


class Dispatcher:
    def __init__(self, cfg, grid, layout: Layout, classes: list[ClassSpec], kernel, trace) -> None:
        fleet = cfg["fleet"]
        self.grid = grid
        self.layout = layout
        self.classes = classes
        self.kernel = kernel
        self.trace = trace
        self.t_buf = int(cfg["lib"]["t_buf"])
        self.drop = ticks_of(cfg, fleet["drop_s"])
        self.unload = ticks_of(cfg, fleet["unload_s"])
        self.load = ticks_of(cfg, fleet["load_s"])
        self.retry = ticks_of(cfg, fleet["retry_s"])
        self.max_delay = ticks_of(cfg, fleet["max_delay_s"])
        self.now = 0

        # places: pads first, then houses, numbered as in the kernel's /city/pads/<n>
        self.n_pads = len(layout.pads)
        self.xyz = [tuple(p) for p in layout.pads.tolist() + layout.houses.tolist()]
        self.pad_station = layout.pad_station.tolist()
        self.kind = layout.kind.tolist()
        n = len(self.kind)
        self.departures: list[list[int]] = [[] for _ in range(n)]
        self.arrivals: list[list[int]] = [[] for _ in range(n)]
        self.big_pads: list[list[int]] = [[] for _ in range(n)]
        for pad, (s, role) in enumerate(zip(self.pad_station, layout.pad_role.tolist())):
            {DEPARTURE: self.departures, ARRIVAL: self.arrivals}.get(role, self.big_pads)[s].append(pad)
        for s in range(n):
            if self.kind[s] == WAREHOUSE:              # all pads are big: one half to leave, one to come back
                pads = self.big_pads[s]
                self.departures[s], self.arrivals[s] = pads[:len(pads) // 2], pads[len(pads) // 2:]
        self.booked = [0] * self.n_pads                # first tick a departure can be planned after the claims known
        self.asking = [False] * self.n_pads            # a drone has a request for a departure from it

        # near[s]: the stations of the same kind, nearest first, itself included
        xy = layout.stations[:, :2]
        self.distance = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
        self.near = [[int(o) for o in np.argsort(self.distance[s], kind="stable") if self.kind[o] == self.kind[s]]
                     for s in range(n)]
        self.subs = [s for s in range(n) if self.kind[s] == SUBSTATION]
        self.warehouses = [s for s in range(n) if self.kind[s] == WAREHOUSE]
        big = classes[BIG].planner
        self.haul_time = {(w, s): big.unimpeded_time(layout.stations[w], layout.stations[s])
                          for w in self.warehouses for s in self.subs}

        self.base_stock = int(fleet["substations"]["stock"])
        self.stock = [0 if k == WAREHOUSE else self.base_stock for k in self.kind]
        self.incoming = [0] * n                        # parcels on big drones on their way
        self.bays = [(0, 0)] * n                       # taken bays, queue length
        self.idle: list[deque] = [deque() for _ in range(n)]
        self.open: list[deque[int]] = [deque() for _ in range(n)]
        rate, houses = float(fleet["orders_per_s"]) * float(cfg["time"]["tick_s"]), len(layout.houses)
        self.house_station = layout.house_station.tolist()
        self.order_tick = [0] * houses if rate == 0.0 else [int(o / rate) for o in range(houses)]
        self._next_order = 0
        self.shelved: dict[int, list[int]] = {}        # tick -> orders that are open again then

        self.active: dict[int, object] = {}            # drone number -> the drones to step every tick
        self.alarms: dict[int, list] = {}              # tick -> drones to wake
        self.notices: dict[int, dict] = {}             # the weather notices read so far that are not over
        self.notices_read = 0                          # their ids count from 1
        self.closed: list[list[tuple]] = [[], []]      # per class: [(box, t0, t1)], as RoutePlanner.amend takes it
        self.gusts = None                              # (box in metres, t0, t1): the wind itself, for the statistics

        self.log_rows: list[dict] = []
        self.counts: Counter = Counter()
        self.delays: list[int] = []
        self.airborne = [0, 0]
        self.airborne_max = [0, 0]
        for s in range(n):
            self._stock_row(s)

    # ---- records -----------------------------------------------------------------------------------------
    def log(self, kind: str, drone: int, **fields) -> None:
        self.log_rows.append({"t": self.now, "kind": kind, "drone": drone, **fields})

    def write_log(self, path) -> None:
        with open(path, "w") as f:
            f.writelines(json.dumps(row, separators=(",", ":")) + "\n" for row in self.log_rows)

    def _stock_row(self, s: int) -> None:
        if self.trace is not None:
            self.trace.stock(self.now, s, self.stock[s], *self.bays[s])

    def add_stock(self, s: int, parcels: int) -> None:
        self.stock[s] += parcels
        self._stock_row(s)

    def bays_changed(self, s: int, lib) -> int:
        """After dock, undock and SIG_SLOT. Returns the bays taken."""
        rec = lib.query(self.station_name(s))
        self.bays[s] = (rec["taken"], rec["queued"])
        self._stock_row(s)
        return rec["taken"]

    def flying(self, cls: int, change: int) -> None:
        self.airborne[cls] += change
        self.airborne_max[cls] = max(self.airborne_max[cls], self.airborne[cls])

    # ---- names and pads -------------------------------------------------------------------------------------
    @staticmethod
    def pad_name(place: int) -> str:
        return f"{NAME_PADS}{place}"

    @staticmethod
    def station_name(s: int) -> str:
        return f"{NAME_STATIONS}{s}"

    def stations_by_distance(self, like: int, point: tuple) -> list[int]:
        """The stations of the kind of `like`, nearest to `point` first."""
        xy = self.layout.stations
        d = np.hypot(xy[:, 0] - point[0], xy[:, 1] - point[1]).tolist()
        return sorted(self.near[like], key=d.__getitem__)

    def pads_to_leave(self, s: int) -> list[int]:
        """Departure pads worth asking for, the one that is free first first."""
        return sorted((p for p in self.departures[s] if not self.asking[p]), key=self.booked.__getitem__)

    def pads_to_reach(self, s: int, cls: int) -> list[int]:
        big = cls == BIG and self.kind[s] == SUBSTATION
        return sorted(self.big_pads[s] if big else self.arrivals[s], key=self.booked.__getitem__)

    def pad_end(self, route, place_xyz) -> int:
        """Until when `route` claims the voxel of its start or end place."""
        v = route.volumes
        ix, iy, iz = self.grid.voxel_of(*place_xyz)
        return int(v[(v[:, 0] == ix) & (v[:, 1] == iy) & (v[:, 2] == iz), 4].max(initial=self.now))

    def book(self, route, *places: int) -> None:
        for p in places:
            if p < self.n_pads:
                self.booked[p] = max(self.booked[p], self.pad_end(route, self.xyz[p]) + self.t_buf)

    # ---- drones that sleep -----------------------------------------------------------------------------------
    def wake_at(self, tick: int, drone) -> None:
        drone.wake_tick = tick
        self.alarms.setdefault(tick, []).append(drone)

    # ---- weather ----------------------------------------------------------------------------------------------
    def read_weather(self, lib) -> None:
        """Reads the notices that nobody of the fleet has read yet."""
        while isinstance(rec := lib.read(f"{NAME_WEATHER}{self.notices_read + 1}"), dict):
            self.notices_read += 1
            self.notices[self.notices_read] = rec
        self._set_closed()

    def _set_closed(self) -> None:
        for spec in self.classes:
            self.closed[spec.cls] = [(n["box"], n["t0"], n["t1"]) for n in self.notices.values()
                                     if spec.max_wind < n["wind"]]

    def notice_at(self, cls: int, voxel: tuple, t0: float, t1: float):
        """(notice id, its end) of a notice that closes `voxel` to the class in some tick of [t0, t1]; or None."""
        ix, iy, iz = voxel
        for nid, n in self.notices.items():
            x0, y0, z0, x1, y1, z1 = n["box"]
            if self.classes[cls].max_wind < n["wind"] and t0 < n["t1"] and t1 >= n["t0"] \
                    and x0 <= ix < x1 and y0 <= iy < y1 and z0 <= iz < z1:
                return nid, n["t1"]
        return None

    def closed_pad(self, cls: int, place: int, t0: float, t1: float):
        return self.notice_at(cls, self.grid.voxel_of(*self.xyz[place]), t0, t1) if self.notices else None

    def in_gusts(self, pos: tuple, tick: int) -> bool:
        if self.gusts is None:
            return False
        (x0, y0, z0, x1, y1, z1), t0, t1 = self.gusts
        return t0 <= tick < t1 and x0 <= pos[0] < x1 and y0 <= pos[1] < y1 and z0 <= pos[2] < z1

    # ---- once per tick -------------------------------------------------------------------------------------------
    def step(self, now: int) -> None:
        over = [nid for nid, n in self.notices.items() if n["t1"] <= now]
        for nid in over:
            del self.notices[nid]
        if over:
            self._set_closed()
        for order in self.shelved.pop(now, ()):
            self.open[self.house_station[order]].append(order)
        while self._next_order < len(self.order_tick) and self.order_tick[self._next_order] <= now:
            self.open[self.house_station[self._next_order]].append(self._next_order)
            self._next_order += 1
        self._send_small(now)
        self._send_big(now)

    def reopen(self, order: int, until: int) -> None:
        """The order goes to another drone, not before `until`."""
        if until > self.now:
            self.shelved.setdefault(until, []).append(order)
        else:
            self.open[self.house_station[order]].append(order)

    def _send_small(self, now: int) -> None:
        soonest = now + 1 + self.t_buf
        for s in self.subs:
            orders, drones = self.open[s], self.idle[s]
            if not orders or not drones or self.stock[s] <= 0:
                continue
            for pad in self.pads_to_leave(s):
                if self.booked[pad] > soonest or not drones or self.stock[s] <= 0:
                    break
                order = self._take_order(s, pad, soonest)
                if order is None:
                    break
                self.add_stock(s, -1)
                drones.popleft().deliver(order, pad, now)

    def _take_order(self, s: int, pad: int, depart: int):
        """The next open order whose roof (and this pad) no weather closes before the drone is there."""
        orders = self.open[s]
        while orders:
            order = orders.popleft()
            if not self.notices:
                return order
            place = self.n_pads + order
            way = self.classes[SMALL].planner.unimpeded_time(self.xyz[pad], self.xyz[place])
            shut = self.closed_pad(SMALL, place, depart, depart + way) or self.closed_pad(SMALL, pad, depart, depart)
            if shut is None:
                return order
            self.reopen(order, shut[1])
        return None

    def _send_big(self, now: int) -> None:
        """The sub-station that covers the smallest share of its orders comes first."""
        payload = self.classes[BIG].payload
        want = []
        for s in self.subs:
            cover = self.stock[s] + self.incoming[s]
            if cover - len(self.open[s]) <= self.base_stock - payload:
                want.append((cover / (len(self.open[s]) + 1), s))
        if not want:
            return
        ready = {}                                     # warehouse -> (ticks until a pad is free, pad)
        soonest = now + 1 + self.t_buf
        for w in self.warehouses:
            pads = self.pads_to_leave(w) if self.idle[w] else ()
            if pads:
                ready[w] = (max(self.booked[pads[0]] - soonest, 0), pads[0])
        for _, s in sorted(want):
            if not ready:
                return
            w = min(ready, key=lambda w: ready[w][0] + self.haul_time[w, s])
            wait, pad = ready[w]
            depart = soonest + self.load
            arrive = depart + self.haul_time[w, s]
            to = self.pads_to_reach(s, BIG)[0]
            if wait or self.booked[to] - self.t_buf > arrive or self.closed_pad(BIG, to, arrive, arrive + self.unload) \
                    or self.closed_pad(BIG, pad, now, depart):
                continue
            self.incoming[s] += payload
            self.idle[w].popleft().haul(s, pad, now)
            pads = self.pads_to_leave(w) if self.idle[w] else ()
            if pads:
                ready[w] = (max(self.booked[pads[0]] - soonest, 0), pads[0])
            else:
                del ready[w]
