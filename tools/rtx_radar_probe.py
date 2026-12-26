"""Does the RTX radar of Isaac Sim 4.5 see our drones? One radar on a tower, a row of drones flying across its axis at
known distances, everything else empty. Prints the returns near each drone. docs/spatialos/nyc.md has the result.

    ISAAC_ARGS= tools/isaac.sh -m tools.rtx_radar_probe
"""
from __future__ import annotations

import json

import numpy as np

SETTINGS = {"/renderer/raytracingMotion/enabled": True,            # motion BVH: the radar needs it for Doppler
            "/renderer/raytracingMotion/enableHydraEngineMasking": True,
            "/renderer/raytracingMotion/enabledForHydraEngines": "'0,1,2,3,4'"}


def probe(app, stage, frame, instancer, config: str, distances, scale: float, frames: int = 40) -> dict:
    """Radar at the frame's origin + 100 m looking east (+x)."""
    import omni.kit.commands
    import omni.replicator.core as rep
    import omni.timeline
    from pxr import Gf

    at = np.array([0.0, 0.0, 100.0])
    p = frame.point(at)
    _, sensor = omni.kit.commands.execute("IsaacSensorCreateRtxRadar", path="/ProbeRadar", parent=None, config=config,
                                          translation=Gf.Vec3d(*map(float, p)), orientation=Gf.Quatd(1, 0, 0, 0))
    product = rep.create.render_product(sensor.GetPath().pathString, resolution=[1, 1])
    cloud = rep.AnnotatorRegistry.get_annotator("RtxSensorCpuIsaacComputeRTXRadarPointCloud")
    cloud.attach([product.path])
    timeline = omni.timeline.get_timeline_interface()
    timeline.play()
    d = np.asarray(distances, float)
    seen = np.zeros(len(d), int)
    returns, sample = [], None
    for i in range(frames):
        pos = np.column_stack([d + 10.0 * i / 60.0, np.linspace(-0.05, 0.05, len(d)) * d, np.full(len(d), 100.0)])
        instancer.set(pos, np.zeros(len(d)), np.zeros(len(d), int), scale)
        app.update()
        data = cloud.get_data()
        info = data["info"]
        r = np.asarray(info["radialDistance"], float).reshape(-1)
        returns.append(len(r))
        if len(r):
            sample = {k: np.asarray(info[k], float).reshape(-1)[:5].round(3).tolist() for k in ("radialDistance", "azimuth", "elevation", "radialVelocity", "rcs")}
            true = np.linalg.norm(pos - at, axis=1)
            seen += (np.abs(r[None] - true[:, None]) < 5.0).any(axis=1)
    timeline.stop()
    cloud.detach()
    product.destroy()
    stage.RemovePrim(sensor.GetPath())
    return {"config": config, "drone_scale": scale, "frames": frames, "returns_per_frame_max": max(returns),
            "frames_with_returns": sum(n > 0 for n in returns), "distance_m": d.tolist(),
            "frames_seen": seen.tolist(), "sample": sample}
