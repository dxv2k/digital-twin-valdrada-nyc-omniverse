"""The World interface (spec 9.1): the physical city. Stub in stage 0, Isaac Sim later.

The kernel never imports this package. Actors command their own drone through `set_velocity_setpoint`
and read their own navigation solution through `own_state`. Only the evaluator and the fault injector
may call `true_states`.

Arrays, not lists of tuples, cross this interface (10,000 drones): the spec's
`radar_detections() -> list[(position, radial_velocity, tower_id)]` is returned as three parallel arrays.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

import numpy as np


class World(ABC):
    @abstractmethod
    def reset(self, seed: int) -> None:
        """Removes every drone and restarts the random streams (wind, radar) from `seed`."""

    @abstractmethod
    def spawn(self, drone_id: int, position: Sequence[float]) -> None:
        """Adds a drone at rest at `position` (x, y, z) metres. `drone_id` is any int not in use."""

    @abstractmethod
    def set_velocity_setpoint(self, drone_id: int, v_xyz: Sequence[float]) -> None:
        """Commanded velocity [m/s]. The drone's velocity follows it with lag, acceleration and speed limits."""

    @abstractmethod
    def step(self, dt: float) -> None:
        """Advances every drone by `dt` seconds. Vectorised: no per-drone Python loop."""

    @abstractmethod
    def true_states(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Ground truth, evaluator only: (ids int64 (N,), positions float64 (N, 3), velocities float64 (N, 3)).
        Views or copies valid until the next `step`, `spawn` or `remove`."""

    @abstractmethod
    def radar_detections(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """One radar scan, called once per tick by the runner:
        (positions float64 (M, 3), radial_velocity float64 (M,), tower_id int64 (M,)).
        One row per (tower, object) detection; an object seen by several towers appears several times."""

    @abstractmethod
    def remove(self, drone_id: int) -> None:
        """Takes the drone out of the world."""

    # ---- additions to the spec's interface (docs/spatialos/DESIGN.md W1) ---------------------------
    @abstractmethod
    def own_state(self, drone_id: int) -> tuple[float, float, float, float, float, float]:
        """The drone's own navigation solution (x, y, z, vx, vy, vz) as plain floats: what the actor
        reports with report(SELF). Stage 0 returns the truth as of the last `step`."""

    @abstractmethod
    def has(self, drone_id: int) -> bool:
        """True while the drone is in the world."""

    @abstractmethod
    def towers(self) -> list[tuple[int, tuple[float, float, float], float]]:
        """Radar towers as (tower_id, (x, y, z), range_m), registered in the kernel as /city/sensors/<id>."""
