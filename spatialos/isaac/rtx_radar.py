"""RTX radars on the scenario's towers (spec M5): they replace the stub radar of those towers.

Isaac Sim 4.5 / omni.sensors.nv.radar 2.6.1. Its shipped profiles are car radars that look ahead (150 x 20 degrees to
90 m), so a profile for a tower is written from `isaac.rtx_radar` of the config, and one tower carries several of them
side by side. What they return is a point cloud of everything that reflects: the city as well as the drones. A return
that lies at the known map (a static voxel or the ground) is dropped, the rest is clustered on a grid (spec: 5 m).

The radar sees motion between two rendered frames, and the simulation moves the drones in steps of 0.1 s: `sweep`
renders a few frames that carry the drones along their velocity up to the present position. Its answer comes some frames
later, so only the last frame with returns is used and a sweep must be longer than that delay. The timeline keeps playing
between sweeps (a pause empties the radar); time still passes only when the caller steps Isaac Sim.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from spatialos.isaac.bridge import FRAME_S

PROFILE = "Spatialos"
ANNOTATOR = "RtxSensorCpuIsaacComputeRTXRadarPointCloud"
# motion BVH: the Doppler of an RTX radar needs it, and it must be set when the application starts
APP_SETTINGS = {"/renderer/raytracingMotion/enabled": True,
                "/renderer/raytracingMotion/enableHydraEngineMasking": True,
                "/renderer/raytracingMotion/enabledForHydraEngines": "'0,1,2,3,4'"}


def write_profile(radar_cfg, name: str) -> None:
    """The tower profile beside the shipped ones: the plugin reads no other folder."""
    import omni.kit.app

    manager = omni.kit.app.get_app().get_extension_manager()
    ext = next(e for e in manager.get_extensions() if e["id"].startswith("omni.sensors.nv.common"))
    folder = Path(ext["path"]) / "data/radar/wpm_dmat_approx"
    profile = json.loads((folder / "Example.json").read_text())
    profile["name"] = name
    scan = dict(profile["profile"]["ScanCfgs"][0])
    scan.update(radar_cfg["profile"])
    profile["profile"]["TraceTreeDepth"] = int(radar_cfg["bounces"])
    profile["profile"]["ScanCfgs"] = [scan]
    (folder / f"{name}.json").write_text(json.dumps(profile, indent=1))


def detections(points: np.ndarray, radial: np.ndarray, static: np.ndarray, grid, clear_m: float, cell_m: float,
               ground_m: float) -> tuple[np.ndarray, np.ndarray]:
    """Returns (positions, radial velocities) of the clusters of returns that are not the known map. `clear_m`: a return
    this close to a static voxel is the building's."""
    if not len(points):
        return np.empty((0, 3)), np.empty(0)
    keep = points[:, 2] > ground_m
    size = np.array(grid.size_m)
    keep &= ((points >= 0.0) & (points < size)).all(axis=1)
    points, radial = points[keep], radial[keep]
    near = np.zeros(len(points), bool)
    for dx in (-clear_m, 0.0, clear_m):
        for dy in (-clear_m, 0.0, clear_m):
            for dz in (-clear_m, 0.0):
                i = np.clip(grid.voxels_of(points + (dx, dy, dz)), 0, np.array(grid.shape) - 1)
                near |= static[i[:, 0], i[:, 1], i[:, 2]]
    points, radial = points[~near], radial[~near]
    if not len(points):
        return np.empty((0, 3)), np.empty(0)
    _, group = np.unique(np.floor(points / cell_m).astype(np.int64), axis=0, return_inverse=True)
    group = group.reshape(-1)
    n = np.bincount(group)
    return (np.column_stack([np.bincount(group, points[:, k]) / n for k in range(3)]), np.bincount(group, radial) / n)


class RtxRadars:
    def __init__(self, city, cfg, grid, static: np.ndarray, towers) -> None:
        """towers: [(tower id, (x, y, z), range)] that carry RTX radars."""
        import omni.kit.commands
        import omni.replicator.core as rep
        import omni.timeline
        from pxr import Gf

        r = cfg["isaac"]["rtx_radar"]
        self.city, self.grid, self.static = city, grid, static
        self.frames, self.cell = int(r["frames"]), float(r["cluster_m"])
        self.clear, self.ground = float(r["clutter_m"]), float(cfg["separation"]["ground_exclusion_m"])
        self.ids = np.array([t[0] for t in towers])
        profile = r.get("name", PROFILE)
        write_profile(r, profile)
        self.on_returns = None                            # called with every frame's raw returns (grid metres) when set
        self._prims = []
        self.units = []                                   # (tower id, position, rotation radar -> grid, annotator)
        sectors = int(r["sectors"])
        for tower_id, at, _ in towers:
            for k in range(sectors):
                yaw = 2.0 * math.pi * k / sectors
                axes = np.array([(math.cos(yaw), math.sin(yaw), 0.0), (-math.sin(yaw), math.cos(yaw), 0.0), (0.0, 0.0, 1.0)])
                m = Gf.Matrix3d(*city.frame.vector(axes).reshape(-1).tolist())        # rows: the radar's x, y, z
                _, sensor = omni.kit.commands.execute(
                    "IsaacSensorCreateRtxRadar", path=f"/Spatialos/Radar_{tower_id}_{k}", parent=None, config=profile,
                    translation=Gf.Vec3d(*city.frame.point(at).tolist()), orientation=m.ExtractRotation().GetQuat())
                product = rep.create.render_product(sensor.GetPath().pathString, resolution=[1, 1])
                cloud = rep.AnnotatorRegistry.get_annotator(ANNOTATOR)
                cloud.attach([product.path])
                self.units.append((tower_id, np.asarray(at, float), axes, cloud))
                self._prims.append((sensor.GetPath(), product))
        self.timeline = omni.timeline.get_timeline_interface()
        self.timeline.play()

    def sweep(self, show) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """show(seconds before now) places the drones. Detections as World.radar_detections."""
        clouds = [[] for _ in self.units]
        for i in range(self.frames):
            show((self.frames - 1 - i) * FRAME_S)
            self.city.app.update()
            for k, (_, at, axes, cloud) in enumerate(self.units):
                data = cloud.get_data()
                p = np.asarray(data["data"], float).reshape(-1, 3)
                if self.on_returns:
                    self.on_returns(p @ axes + at)
                if len(p):
                    clouds[k].append(np.column_stack([p, np.asarray(data["info"]["radialVelocity"], float).reshape(-1)[:len(p)]]))
        out = []
        for tower_id in self.ids:
            rows = [np.column_stack([c[:, :3] @ axes + at, c[:, 3]])
                    for (t, at, axes, _), parts in zip(self.units, clouds) if t == tower_id for c in parts[-1:]]
            if not rows:
                continue
            rows = np.concatenate(rows)
            pos, radial = detections(rows[:, :3], rows[:, 3], self.static, self.grid, self.clear, self.cell, self.ground)
            out.append((pos, radial, np.full(len(pos), tower_id, dtype=np.int64)))
        if not out:
            return np.empty((0, 3)), np.empty(0), np.empty(0, dtype=np.int64)
        return tuple(np.concatenate(c) for c in zip(*out))

    def close(self) -> None:
        """For probes with one radar: Isaac Sim 4.5 crashes when the annotators of several are detached."""
        self.timeline.stop()
        for (_, _, _, cloud), (path, product) in zip(self.units, self._prims):
            cloud.detach()
            product.destroy()
            self.city.stage.RemovePrim(path)
        self.units = []
