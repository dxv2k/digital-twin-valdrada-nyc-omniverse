"""Reactive layer (spec 8.3, DESIGN A6): stop when another track is on a collision course.

The rule is one-sided on purpose: of two actors in conflict only the one with the higher id stops. An
unknown track counts as id 0, so every actor yields to it. There is no lateral manoeuvre.
"""
from __future__ import annotations

from spatialos.kernel.calls import NAME_TRACKS


class Reactive:
    """The rule's parameters, read once from the config and shared by all actors."""

    __slots__ = ("range_m", "range2", "lookahead", "d_h2", "d_v", "z_min", "tick_s")

    def __init__(self, cfg) -> None:
        self.range_m = float(cfg["actor"]["reactive_range_m"])
        self.range2 = self.range_m ** 2
        self.lookahead = float(cfg["actor"]["reactive_lookahead_s"])
        self.d_h2 = float(cfg["separation"]["d_h_m"]) ** 2
        self.d_v = float(cfg["separation"]["d_v_m"])
        self.z_min = float(cfg["separation"]["ground_exclusion_m"])
        self.tick_s = float(cfg["time"]["tick_s"])

    def must_stop(self, lib, x: float, y: float, z: float, velocities, now: int) -> bool:
        """True if the actor `lib`, at (x, y, z) in its step at `now`, is on a collision course with any of the
        given velocities (vx, vy, vz).

        A track is stamped with the `now` at which its observation was queued, like the actor's own reports.

        The velocities are those the actor is about to fly, not its current one: an actor that has stopped would
        otherwise see the conflict vanish, start again, and stop again. There is more than one because an actor
        behind its plan first catches up and then slows down to the planned velocity.
        """
        if z < self.z_min:
            return False
        r = self.range_m
        tracks = lib.read(NAME_TRACKS, (x - r, y - r, z - r, x + r, y + r, z + r))
        if not isinstance(tracks, list):
            return False
        me = lib.id
        z_min, range2, d_h2, d_v = self.z_min, self.range2, self.d_h2, self.d_v
        lookahead, tick_s = self.lookahead, self.tick_s
        for _, actor, tx, ty, tz, tvx, tvy, tvz, last in tracks:
            if actor >= me:
                continue                      # own track, or the other one yields
            age = (now - last) * tick_s
            tz += tvz * age
            if tz < z_min:
                continue                      # on a pad
            dx = tx + tvx * age - x
            dy = ty + tvy * age - y
            dz = tz - z
            if dx * dx + dy * dy + dz * dz > range2:
                continue
            for vx, vy, vz in velocities:
                wx, wy, wz = tvx - vx, tvy - vy, tvz - vz
                w2 = wx * wx + wy * wy + wz * wz
                tau = -(dx * wx + dy * wy + dz * wz) / w2 if w2 > 0.0 else 0.0
                tau = 0.0 if tau < 0.0 else lookahead if tau > lookahead else tau
                mx = dx + wx * tau
                my = dy + wy * tau
                if mx * mx + my * my < d_h2 and abs(dz + wz * tau) < d_v:
                    return True
        return False
