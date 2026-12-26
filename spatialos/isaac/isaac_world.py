"""IsaacWorld (spec M5): the drones of the simulation inside the Isaac Sim city.

Motion, wind and own state are StubWorld's: the same code with the same random streams. What is new is the scene. Once
per kernel tick the positions go to one point instancer and Isaac Sim is stepped a fixed number of frames, and only then
are the sensors read. The runner asks for the radar once per tick, after the last substep (spec 10), so that call is the
lockstep point; Isaac Sim never advances on its own.

Radar (`isaac.radar`): `stub` is the radar of stage 0. With `rtx` the first towers carry RTX radars (rtx_radar.py) in
its place; the stub radar still runs for the other towers, so its random stream does not depend on the choice.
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
        self.rtx = None
        if cfg["isaac"]["radar"] == "rtx":
            from spatialos.isaac.rtx_radar import RtxRadars

            self.rtx = RtxRadars(city, cfg, grid, static, self.towers()[:int(cfg["isaac"]["rtx_radar"]["towers"])])

    def push(self, ago_s: float = 0.0) -> None:
        """The true positions into the scene: now, or `ago_s` earlier along the present velocities."""
        ids, pos, vel = self.true_states()
        if ago_s:
            pos = pos - vel * ago_s
        color = np.full(len(ids), self._default_color) if self.colors is None else self.colors(ids)
        self.instancer.set(pos, np.arctan2(vel[:, 1], vel[:, 0]), color, self._scale)
        self.pushes += 1

    def radar_detections(self):
        stub = super().radar_detections()
        if self.rtx is None:
            self.push()
            self.city.frames(self._frames)
            return stub
        others = ~np.isin(stub[2], self.rtx.ids)
        return tuple(np.concatenate([a[others], b]) for a, b in zip(stub, self.rtx.sweep(self.push)))
