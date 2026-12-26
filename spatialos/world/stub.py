"""Stage 0 world: point-mass drones in numpy arrays plus a stub radar (spec 9.2, DESIGN.md W1-W5)."""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from spatialos.config import rng_stream
from spatialos.grid import Grid
from spatialos.world.base import World

_INITIAL_CAPACITY = 64


def _norm(a: np.ndarray) -> np.ndarray:
    return np.sqrt(np.einsum("ij,ij->i", a, a))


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

        self.reset(int(cfg["seed"]))

    # ---- pool ----------------------------------------------------------------------------------------
    def reset(self, seed: int) -> None:
        self._wind_rng = rng_stream(seed, "wind")
        self._radar_rng = rng_stream(seed, "radar")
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
        self._state[row] = (x, y, max(z, 0.0), 0.0, 0.0, 0.0)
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
            for a in (self._ids, self._state, self._v, self._sp, self._wind, self._bias):
                a[row] = a[last]
            self._row[moved] = row
            self._id_list[row] = moved
            if cached is not None:
                self._cache[row] = cached
        self._n = last

    def has(self, drone_id: int) -> bool:
        return drone_id in self._row

    # ---- commands and motion -------------------------------------------------------------------------
    def set_velocity_setpoint(self, drone_id: int, v_xyz: Sequence[float]) -> None:
        i = 3 * self._row[drone_id]
        sp = self._sp_view
        sp[i], sp[i + 1], sp[i + 2] = v_xyz

    def set_bias(self, drone_id: int, v_xyz: Sequence[float]) -> None:
        """Constant velocity added to the drone's motion (fault injection only)."""
        self._bias[self._row[drone_id]] = v_xyz

    def step(self, dt: float) -> None:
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
        # a drone resting on the ground and not climbing stays where it is: wind, bias and horizontal
        # setpoints act on airborne drones only (a drone waiting on its pad must not drift off it)
        resting = np.nonzero((pos[:, 2] <= 0.0) & (ground_v[:, 2] <= 0.0))[0]
        if resting.size:
            ground_v[resting] = 0.0
            v[resting] = 0.0
        pos += ground_v * dt

        grounded = np.nonzero(pos[:, 2] <= 0.0)[0]
        if grounded.size:
            pos[grounded, 2] = 0.0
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
