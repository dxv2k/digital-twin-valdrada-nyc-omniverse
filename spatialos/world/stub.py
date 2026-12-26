"""Stage 0 world: point-mass drones in numpy arrays plus a stub radar (spec 9.2, DESIGN.md W1-W5, W8, W9)."""
from __future__ import annotations

import math
from typing import NamedTuple, Sequence

import numpy as np

from spatialos.config import rng_stream
from spatialos.grid import Grid
from spatialos.world.base import Floor, World

_INITIAL_CAPACITY = 64


def _norm(a: np.ndarray) -> np.ndarray:
    return np.sqrt(np.einsum("ij,ij->i", a, a))


class _Gust(NamedTuple):
    lo: np.ndarray    # box corners, metres
    hi: np.ndarray
    t0: float
    t1: float
    mean: np.ndarray  # horizontal velocity, m/s
    sigma: float
    tau: float


class StubWorld(World):
    """Live drones occupy rows `0 .. n-1` of the pool arrays; `_row` maps drone id -> row and removal
    moves the last row into the hole (swap-remove)."""

    def __init__(self, cfg, grid: Grid, static: np.ndarray | None = None):
        self.grid = grid
        self.static = static
        vehicle = cfg["vehicle"]
        self._v_max = float(vehicle["v_max"])
        self._accel_max = float(vehicle["accel_max"])
        self._lag_tau = float(vehicle["lag_tau_s"])
        world = cfg["world"]
        self._wind_sigma = float(world["wind_sigma"])
        self._wind_tau = float(world["wind_tau_s"])

        radar = world["radar"]
        self._spacing = float(radar["spacing_m"])
        self._tower_z = float(radar["height_m"])
        self._range = float(radar["range_m"])
        self._p_detect = float(radar["p_detect"])
        self._pos_sigma = float(radar["pos_sigma_m"])
        size_x, size_y, _ = grid.size_m
        self._towers_x, self._towers_y = (
            max(1, math.ceil((size - 0.5 * self._spacing) / self._spacing)) for size in (size_x, size_y)
        )
        # An object in cell k (width = spacing, tower at its centre) is at least (|k - j| - 0.5) spacings
        # from tower j, so only this many neighbouring cells on each side can be in range.
        reach = int(self._range / self._spacing + 0.5)
        offsets = np.arange(-reach, reach + 1)
        self._off_x = np.repeat(offsets, offsets.size)
        self._off_y = np.tile(offsets, offsets.size)

        self._floor: Floor | None = None
        self._gusts: list[_Gust] = []
        self.reset(int(cfg["seed"]))

    # ---- pool ----------------------------------------------------------------------------------------
    def reset(self, seed: int) -> None:
        self._wind_rng = rng_stream(seed, "wind")
        self._radar_rng = rng_stream(seed, "radar")
        self._gust_rng = rng_stream(seed, "gusts")
        self._t = 0.0
        self._n = 0
        self._row: dict[int, int] = {}
        self._id_list: list[int] = []
        self._cache: list[list[float]] | None = None  # state rows as plain floats, built on demand
        self._allocate(_INITIAL_CAPACITY)

    def _allocate(self, capacity: int) -> None:
        n = self._n
        arrays = {
            "_ids": np.zeros(capacity, np.int64),
            "_state": np.zeros((capacity, 6)),  # x, y, z, ground velocity (own + wind + bias)
            "_v": np.zeros((capacity, 3)),      # own (air) velocity
            "_sp": np.zeros((capacity, 3)),     # commanded velocity
            "_wind": np.zeros((capacity, 2)),
            "_bias": np.zeros((capacity, 3)),
            "_gust": np.zeros((capacity, len(self._gusts), 2)),         # turbulent part, per gust
            "_gusted": np.zeros((capacity, len(self._gusts)), bool),    # was inside at the last step
        }
        for name, new in arrays.items():
            if n:
                new[:n] = getattr(self, name)[:n]
            setattr(self, name, new)
        # Scalar stores through a memoryview are far cheaper than numpy indexing.
        self._sp_view = memoryview(self._sp.reshape(-1))

    def spawn(self, drone_id: int, position: Sequence[float]) -> None:
        if drone_id in self._row:
            raise ValueError(f"drone {drone_id} is already in the world")
        row = self._n
        if row == self._ids.size:
            self._allocate(2 * row)
        x, y, z = position
        self._ids[row] = drone_id
        floor = 0.0 if self._floor is None else float(self._floor.under(np.array([[x, y]], np.float64))[0])
        self._state[row] = (x, y, max(z, floor), 0.0, 0.0, 0.0)
        self._gusted[row] = False
        self._v[row] = 0.0
        self._sp[row] = 0.0
        self._bias[row] = 0.0
        self._wind[row] = self._wind_sigma * self._wind_rng.standard_normal(2) if self._wind_sigma else 0.0
        self._row[drone_id] = row
        self._id_list.append(drone_id)
        if self._cache is not None:
            self._cache.append(self._state[row].tolist())
        self._n = row + 1

    def remove(self, drone_id: int) -> None:
        row = self._row.pop(drone_id)
        last = self._n - 1
        moved = self._id_list.pop()
        cached = self._cache.pop() if self._cache is not None else None
        if row != last:
            for a in (self._ids, self._state, self._v, self._sp, self._wind, self._bias,
                      self._gust, self._gusted):
                a[row] = a[last]
            self._row[moved] = row
            self._id_list[row] = moved
            if cached is not None:
                self._cache[row] = cached
        self._n = last

    def has(self, drone_id: int) -> bool:
        return drone_id in self._row

    # ---- city and weather ----------------------------------------------------------------------------
    def set_landing(self, positions) -> None:
        """(P, 3) places to land on: the floor of their columns is their z (W8)."""
        self._floor = Floor(self.grid, positions)

    def add_gusts(self, box_m: Sequence[float], t0_s: float, t1_s: float, mean_xy: Sequence[float],
                  sigma: float, tau_s: float) -> None:
        """More wind for drones inside `box_m` = (x0, y0, z0, x1, y1, z1) during [t0_s, t1_s) since
        `reset`: `mean_xy` plus an Ornstein-Uhlenbeck velocity, std `sigma` per axis, correlation
        `tau_s` (W9)."""
        box = np.array(box_m, dtype=np.float64)
        self._gusts.append(_Gust(box[:3], box[3:], float(t0_s), float(t1_s),
                                 np.array(mean_xy, dtype=np.float64), float(sigma), float(tau_s)))
        capacity = self._ids.size
        self._gust = np.concatenate([self._gust, np.zeros((capacity, 1, 2))], axis=1)
        self._gusted = np.concatenate([self._gusted, np.zeros((capacity, 1), bool)], axis=1)

    def _blow(self, dt: float, t: float, pos: np.ndarray, ground_v: np.ndarray) -> None:
        for k, gust in enumerate(self._gusts):
            # judged at mid-step: the summed clock is never exactly on a boundary
            if not gust.t0 <= t + 0.5 * dt < gust.t1:
                continue
            x, y, z = pos[:, 0], pos[:, 1], pos[:, 2]
            (x0, y0, z0), (x1, y1, z1) = gust.lo, gust.hi
            inside = (x >= x0) & (x < x1) & (y >= y0) & (y < y1) & (z >= z0) & (z < z1)
            rows = np.nonzero(inside)[0]
            if rows.size:
                # a drone that just entered draws from the stationary distribution (no memory)
                decay = np.where(self._gusted[rows, k], math.exp(-dt / gust.tau), 0.0)[:, None]
                turbulence = decay * self._gust[rows, k]
                turbulence += gust.sigma * np.sqrt(1.0 - decay * decay) * self._gust_rng.standard_normal((rows.size, 2))
                self._gust[rows, k] = turbulence
                ground_v[rows, :2] += gust.mean + turbulence
            self._gusted[:len(pos), k] = inside

    # ---- commands and motion -------------------------------------------------------------------------
    def set_velocity_setpoint(self, drone_id: int, v_xyz: Sequence[float]) -> None:
        i = 3 * self._row[drone_id]
        sp = self._sp_view
        sp[i], sp[i + 1], sp[i + 2] = v_xyz

    def set_bias(self, drone_id: int, v_xyz: Sequence[float]) -> None:
        """Constant velocity added to the drone's motion (fault injection only)."""
        self._bias[self._row[drone_id]] = v_xyz

    def step(self, dt: float) -> None:
        t = self._t
        self._t = t + dt
        n = self._n
        if not n:
            return
        v = self._v[:n]
        sp = self._sp[:n]
        accel = sp * (self._v_max / np.maximum(_norm(sp), self._v_max))[:, None]
        accel -= v
        accel /= self._lag_tau
        accel *= (self._accel_max / np.maximum(_norm(accel), self._accel_max))[:, None]
        # min(): a step longer than the lag would overshoot the setpoint
        accel *= min(dt, self._lag_tau)
        v += accel

        pos = self._state[:n, :3]
        ground_v = self._state[:n, 3:]
        np.add(v, self._bias[:n], out=ground_v)
        if self._wind_sigma:
            decay = math.exp(-dt / self._wind_tau)
            wind = self._wind[:n]
            wind *= decay
            wind += self._wind_sigma * math.sqrt(1.0 - decay * decay) * self._wind_rng.standard_normal((n, 2))
            ground_v[:, :2] += wind
        if self._gusts:
            self._blow(dt, t, pos, ground_v)
        # a drone resting on the ground (or on a roof) and not climbing stays where it is: wind, bias and horizontal
        # setpoints act on airborne drones only (a drone waiting on its pad must not drift off it)
        floor = self._floor
        height = 0.0
        if floor is not None:
            z_before = pos[:, 2].copy()
            height = floor.landing(pos, z_before)
        resting = np.nonzero((pos[:, 2] <= height) & (ground_v[:, 2] <= 0.0))[0]
        if resting.size:
            ground_v[resting] = 0.0
            v[resting] = 0.0
        pos += ground_v * dt

        if floor is not None:
            height = floor.landing(pos, z_before)
        grounded = np.nonzero(pos[:, 2] <= height)[0]
        if grounded.size:
            pos[grounded, 2] = 0.0 if floor is None else height[grounded]
            v[grounded, 2] = np.maximum(v[grounded, 2], 0.0)
            ground_v[grounded, 2] = np.maximum(ground_v[grounded, 2], 0.0)
        self._cache = None

    # ---- observation ---------------------------------------------------------------------------------
    def own_state(self, drone_id: int) -> tuple[float, float, float, float, float, float]:
        cache = self._cache
        if cache is None:
            cache = self._cache = self._state[:self._n].tolist()
        return tuple(cache[self._row[drone_id]])

    def true_states(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        n = self._n
        return self._ids[:n], self._state[:n, :3], self._state[:n, 3:]

    def towers(self) -> list[tuple[int, tuple[float, float, float], float]]:
        s = self._spacing
        return [
            (jx * self._towers_y + jy, ((jx + 0.5) * s, (jy + 0.5) * s, self._tower_z), self._range)
            for jx in range(self._towers_x)
            for jy in range(self._towers_y)
        ]

    def radar_detections(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        state = self._state[:self._n]
        s = self._spacing
        x, y, z = state[:, 0], state[:, 1], state[:, 2]
        # (objects, candidate towers): the few towers around each object's cell, not all of them
        jx = np.floor(x / s).astype(np.int64)[:, None] + self._off_x
        jy = np.floor(y / s).astype(np.int64)[:, None] + self._off_y
        dx = x[:, None] - (jx + 0.5) * s
        dy = y[:, None] - (jy + 0.5) * s
        dz = z - self._tower_z
        d2 = dx * dx + dy * dy + (dz * dz)[:, None]
        in_range = (
            (d2 <= self._range * self._range)
            & (jx >= 0) & (jx < self._towers_x)
            & (jy >= 0) & (jy < self._towers_y)
        )
        obj, cand = np.nonzero(in_range)
        seen = self._radar_rng.random(obj.size) < self._p_detect
        obj, cand = obj[seen], cand[seen]

        positions = state[obj, :3]
        if self._pos_sigma:
            positions += self._pos_sigma * self._radar_rng.standard_normal((obj.size, 3))
        dist = np.sqrt(d2[obj, cand])
        radial = dx[obj, cand] * state[obj, 3]
        radial += dy[obj, cand] * state[obj, 4]
        radial += dz[obj] * state[obj, 5]
        radial /= np.where(dist > 0.0, dist, 1.0)
        tower_id = jx[obj, cand] * self._towers_y + jy[obj, cand]
        return positions, radial, tower_id
