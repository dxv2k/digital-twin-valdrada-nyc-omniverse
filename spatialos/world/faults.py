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
        self._descent = (0.0, 0.0, -float(cfg["lib"]["column_speed"]))
        self._bias_mps = float(drift["bias_mps"])
        self._drift_ticks = round(float(drift["duration_s"]) / tick_s)

        self._now = 0
        self._lost: set[int] = set()
        self._drifted: set[int] = set()
        self._lost_active: dict[int, int] = {}   # fid -> tick the link was lost; until nothing is left to do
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
        angle = 2.0 * math.pi * self.rng.random()
        self.world.set_bias(fid, (self._bias_mps * math.cos(angle), self._bias_mps * math.sin(angle), 0.0))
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
        """Coast on the last setpoint, then hover, then (if configured) descend and leave the world."""
        world = self.world
        coast, autoland = self._coast_ticks, self._autoland_ticks
        for fid, since in list(self._lost_active.items()):
            if not world.has(fid):
                del self._lost_active[fid]
                continue
            elapsed = now - since
            if elapsed < coast:
                continue
            if autoland is None:
                world.set_velocity_setpoint(fid, (0.0, 0.0, 0.0))
                del self._lost_active[fid]
            elif elapsed < coast + autoland:
                world.set_velocity_setpoint(fid, (0.0, 0.0, 0.0))
            elif world.own_state(fid)[2] <= 0.0:
                world.remove(fid)
                del self._lost_active[fid]
            else:
                world.set_velocity_setpoint(fid, self._descent)
