"""IsaacWorld (spec M5): the drones of the simulation inside the Isaac Sim city.

Motion, wind and own state are StubWorld's: the same code with the same random streams. What is new is the scene. Once
per kernel tick the positions go to one point instancer and Isaac Sim is stepped a fixed number of frames, and only then
are the sensors read. The runner asks for the radar once per tick, after the last substep (spec 10), so that call is the
lockstep point; Isaac Sim never advances on its own.

Radar: the stub radar of stage 0 (`isaac.radar: stub`). docs/spatialos/nyc.md says what the RTX radar test showed.
"""
from __future__ import annotations

import numpy as np

from spatialos.world.stub import StubWorld


class IsaacWorld(StubWorld):
    def __init__(self, cfg, grid, static, city) -> None:
        """`city`: an opened bridge.KitCity of the same scenario."""
        from spatialos.isaac.bridge import DRONES, Instancer, drone_mesh
        from spatialos.isaac.overlay import DRONE_RGB, FLYING

        self.city = city
        self._frames = int(cfg["isaac"]["frames_per_tick"])
        self._scale = float(cfg["isaac"]["drone_scale"])
        self._default_color = FLYING
        self.colors = None                    # called with the ids when set: colour index per drone
        self.instancer = Instancer(city, DRONES, DRONE_RGB, drone_mesh(), emissive=float(cfg["isaac"]["drone_emissive"]))
        self.pushes = 0
        super().__init__(cfg, grid, static)

    def push(self) -> None:
        """The current true positions into the scene."""
        ids, pos, vel = self.true_states()
        color = np.full(len(ids), self._default_color) if self.colors is None else self.colors(ids)
        self.instancer.set(pos, np.arctan2(vel[:, 1], vel[:, 0]), color, self._scale)
        self.pushes += 1

    def radar_detections(self):
        self.push()
        self.city.frames(self._frames)
        return super().radar_detections()
