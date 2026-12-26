"""IsaacWorld (spec M5): the drones of the simulation inside the Isaac Sim city.

Motion, wind and own state are StubWorld's: the same code with the same random streams. What is new is the scene. Once
per kernel tick the positions go to one point instancer and Isaac Sim is stepped a fixed number of frames, and only then
are the sensors read. The runner asks for the radar once per tick, after the last substep (spec 10), so that call is the
lockstep point; Isaac Sim never advances on its own.

Radar (`isaac.radar`): `stub` is the radar of stage 0. `stub_los` drops its detections that have a building between tower
and drone (the voxels made from the scene). With `rtx` the first towers carry RTX radars (rtx_radar.py) in its place; the
stub radar still runs for the other towers. The stub's random stream does not depend on the choice.
"""
from __future__ import annotations

import numpy as np

from spatialos.world.stub import StubWorld


def in_sight(towers: np.ndarray, targets: np.ndarray, static: np.ndarray, grid, step_m: float) -> np.ndarray:
    """True where no static voxel lies between tower i and target i. Points every `step_m` along the line; the voxel
    column the tower stands in and the target's own voxel do not count."""
    delta = targets - towers
    dist = np.sqrt((delta * delta).sum(axis=1))
    clear = np.ones(len(towers), dtype=bool)
    own, last = grid.voxels_of(towers)[:, :2], grid.voxels_of(targets)
    top = np.array(grid.shape) - 1
    for s in np.arange(step_m, dist.max(initial=0.0), step_m):
        rows = np.nonzero(clear & (dist > s))[0]
        i = grid.voxels_of(towers[rows] + delta[rows] * (s / dist[rows])[:, None])
        counts = (i[:, :2] != own[rows]).any(axis=1) & (i != last[rows]).any(axis=1) & ((i >= 0) & (i <= top)).all(axis=1)
        rows, i = rows[counts], i[counts]
        clear[rows[static[i[:, 0], i[:, 1], i[:, 2]]]] = False
    return clear


def found(drones: np.ndarray, detections: np.ndarray, gate_m: float) -> tuple[int, int]:
    """(drones with a detection within the gate, detections with no drone within it): the kernel's association gate."""
    if not len(drones) or not len(detections):
        return 0, len(detections)
    near = ((drones[:, None] - detections[None]) ** 2).sum(axis=2) <= gate_m * gate_m
    return int(near.any(axis=1).sum()), int((~near.any(axis=0)).sum())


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
        self._los = cfg["isaac"]["radar"] == "stub_los"
        self._los_step = float(cfg["isaac"]["los_step_m"])
        self._tower_at = np.array([at for _, at, _ in self.towers()])
        self.rtx = None
        self.radar_log: list[tuple] = []      # per tick: drones in the air, then of the RTX and of the stub radar on the
        self._gate = float(cfg["kernel"]["assoc_gate_m"])                   # same towers: drones seen, false detections
        self._airborne_m = float(cfg["separation"]["ground_exclusion_m"])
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
            if not self._los:
                return stub
            sight = in_sight(self._tower_at[stub[2]], stub[0], self.static, self.grid, self._los_step)
            self.radar_log.append((len(sight), int(sight.sum())))
            return tuple(a[sight] for a in stub)
        rtx = self.rtx.sweep(self.push)
        ours = np.isin(stub[2], self.rtx.ids)
        pos = self.true_states()[1]
        pos = pos[pos[:, 2] >= self._airborne_m]
        self.radar_log.append((len(pos), *found(pos, rtx[0], self._gate), *found(pos, stub[0][ours], self._gate)))
        return tuple(np.concatenate([a[~ours], b]) for a, b in zip(stub, rtx))
