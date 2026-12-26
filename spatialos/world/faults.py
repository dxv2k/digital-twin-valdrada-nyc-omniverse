"""Lost-link and drift fault injection (spec 9.3, DESIGN.md W7). The rogue is a separate driver."""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np


class FaultInjector:
    """Stepped once per tick by the runner, before the actors. The runner does not step an actor whose
    `link_lost(fid)` is true. A drone gets at most one fault of each kind.

    `events` lists every fault as (tick, "lost_link" | "drift", fid)."""

    def __init__(self, cfg, world, rng: np.random.Generator):
        self.world = world
        self.rng = rng
        self.events: list[tuple[int, str, int]] = []
        tick_s = float(cfg["time"]["tick_s"])
        lost = cfg["faults"]["lost_link"]
        drift = cfg["faults"]["drift"]
        hours_per_tick = tick_s / 3600.0
        self._p_lost = float(lost["rate_per_flight_hour"]) * hours_per_tick
        self._p_drift = float(drift["rate_per_flight_hour"]) * hours_per_tick
        self._coast_ticks = round(float(lost["coast_s"]) / tick_s)
        autoland = lost["autoland_after_s"]
        self._autoland_ticks = None if autoland is None else round(float(autoland) / tick_s)
        self._descent = -float(cfg["lib"]["column_speed"])
        vehicle = cfg["vehicle"]
        # from full speed to rest: braking at the limit, and three time constants of lag
        self._brake_ticks = math.ceil(
            (float(vehicle["v_max"]) / float(vehicle["accel_max"]) + 3.0 * float(vehicle["lag_tau_s"])) / tick_s)
        self._gain = float(cfg["actor"]["track_gain"])
        self._bias_mps = float(drift["bias_mps"])
        self._drift_ticks = round(float(drift["duration_s"]) / tick_s)

        self._now = 0
        self._lost: set[int] = set()
        self._drifted: set[int] = set()
        self._lost_active: dict[int, int] = {}   # fid -> tick the link was lost; until it leaves the world
        self._hover_at: dict[int, tuple[float, float, float]] = {}   # fid -> point a lost drone hovers at
        self._drift_active: dict[int, int] = {}  # fid -> tick the bias ends

    def link_lost(self, fid: int) -> bool:
        return fid in self._lost

    def force_lost_link(self, fid: int) -> None:
        if fid in self._lost:
            return
        self._lost.add(fid)
        self._lost_active[fid] = self._now
        self.events.append((self._now, "lost_link", fid))

    def force_drift(self, fid: int) -> None:
        if fid in self._drifted:
            return
        # Lateral (spec 9.3): across the drone's horizontal track, to a random side. A drone that is not moving
        # horizontally (in a column, hovering) has no track: any horizontal direction is lateral to it.
        side = 1.0 if self.rng.random() < 0.5 else -1.0
        angle = 2.0 * math.pi * self.rng.random()
        _, _, _, vx, vy, _ = self.world.own_state(fid)
        speed = math.hypot(vx, vy)
        if speed > 1.0:
            ux, uy = -vy / speed * side, vx / speed * side
        else:
            ux, uy = math.cos(angle), math.sin(angle)
        self.world.set_bias(fid, (self._bias_mps * ux, self._bias_mps * uy, 0.0))
        self._drifted.add(fid)
        self._drift_active[fid] = self._now + self._drift_ticks
        self.events.append((self._now, "drift", fid))

    def step(self, now: int, airborne_fids: Sequence[int]) -> None:
        self._now = now
        # One Bernoulli trial per airborne drone per tick; no draws while a rate is zero.
        for p, force in ((self._p_lost, self.force_lost_link), (self._p_drift, self.force_drift)):
            if p > 0.0:
                for i in np.nonzero(self.rng.random(len(airborne_fids)) < p)[0].tolist():
                    force(int(airborne_fids[i]))
        if self._drift_active:
            self._step_drift(now)
        if self._lost_active:
            self._step_lost(now)

    def _step_drift(self, now: int) -> None:
        for fid, end in list(self._drift_active.items()):
            if now >= end:
                if self.world.has(fid):
                    self.world.set_bias(fid, (0.0, 0.0, 0.0))
                del self._drift_active[fid]

    def _step_lost(self, now: int) -> None:
        """Coast on the last setpoint, then hover, then (if configured) descend and leave the world.

        To hover is to stay at a point: the vehicle's own position loop, which needs no link, holds it against
        the wind. A zero velocity setpoint alone would let the wind carry it over the city."""
        world = self.world
        coast, autoland, gain = self._coast_ticks, self._autoland_ticks, self._gain
        for fid, since in list(self._lost_active.items()):
            if not world.has(fid):
                self._forget(fid)
                continue
            hovering = now - since - coast
            if hovering < 0:
                continue
            x, y, z = world.own_state(fid)[:3]
            landing = autoland is not None and hovering >= autoland
            if landing and z <= 0.0:
                world.remove(fid)
                self._forget(fid)
                continue
            point = self._hover_at.get(fid)
            if point is None:
                if hovering < self._brake_ticks and not landing:
                    world.set_velocity_setpoint(fid, (0.0, 0.0, 0.0))
                    continue
                point = self._hover_at[fid] = (x, y, z)          # where it has come to rest
            world.set_velocity_setpoint(fid, (gain * (point[0] - x), gain * (point[1] - y),
                                              self._descent if landing else gain * (point[2] - z)))

    def _forget(self, fid: int) -> None:
        del self._lost_active[fid]
        self._hover_at.pop(fid, None)
