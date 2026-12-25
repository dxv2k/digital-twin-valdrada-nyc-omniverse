"""Rogue objects (spec 9.3): fly a straight line across the world and never talk to the kernel."""
from __future__ import annotations

import math
from typing import Sequence

ROGUE_ID0 = 1_000_000_000      # world ids at or above this are rogues (DESIGN section 3)


class RogueDriver:
    """Drives world objects with ids >= ROGUE_ID0. Step it once per tick, before the actors."""

    def __init__(self, cfg, world, grid, rng, evaluator) -> None:
        rogue = cfg["faults"]["rogue"]
        self.world = world
        self.rng = rng
        self.evaluator = evaluator
        self.size = grid.size_m
        self.p_arrivals = float(rogue["rate_per_hour"]) * float(cfg["time"]["tick_s"]) / 3600.0
        self.speed = float(rogue["speed"])
        layers = grid.cruise_layers if rogue["layer"] is None else (int(rogue["layer"]),)
        self.heights = [grid.layer_center_z(iz) for iz in layers]
        self.active: list[int] = []
        self.next_id = ROGUE_ID0

    def step(self, now: int) -> None:
        world = self.world
        if self.active:
            wx, wy, wz = self.size
            staying = []
            for rid in self.active:
                x, y, z, vx, vy, vz = world.own_state(rid)
                # Gone once it is outside and still moving outward (it enters exactly on the edge).
                if ((x < 0.0 and vx <= 0.0) or (x > wx and vx >= 0.0) or (y < 0.0 and vy <= 0.0)
                        or (y > wy and vy >= 0.0) or z > wz):
                    world.remove(rid)
                else:
                    staying.append(rid)
            self.active = staying
        if self.p_arrivals > 0.0:
            for _ in range(int(self.rng.poisson(self.p_arrivals))):
                self._enter()

    def _enter(self) -> None:
        """A random point of the world edge, heading for a random point of one of the other three edges."""
        rng = self.rng
        side = int(rng.integers(4))
        other = (side + 1 + int(rng.integers(3))) % 4
        x0, y0 = self._edge_point(side, float(rng.random()))
        x1, y1 = self._edge_point(other, float(rng.random()))
        z = self.heights[int(rng.integers(len(self.heights)))]
        d = math.hypot(x1 - x0, y1 - y0) or 1.0
        self.spawn_now((x0, y0, z), (self.speed * (x1 - x0) / d, self.speed * (y1 - y0) / d, 0.0))

    def _edge_point(self, side: int, u: float) -> tuple[float, float]:
        wx, wy, _ = self.size
        return ((u * wx, 0.0), (wx, u * wy), (u * wx, wy), (0.0, u * wy))[side]

    def spawn_now(self, start_xyz: Sequence[float], velocity_xyz: Sequence[float]) -> int:
        rid = self.next_id
        self.next_id += 1
        self.evaluator.mark_rogue(rid)
        self.world.spawn(rid, start_xyz)
        self.world.set_velocity_setpoint(rid, velocity_xyz)
        self.active.append(rid)
        return rid
