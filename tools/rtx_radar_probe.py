"""Does an RTX radar of Isaac Sim 4.5 see our drones over the city? One radar 235 m over Central Park looks east at a
fan of drones at known distances; prints what each profile returns. docs/spatialos/nyc.md has the result.

    tools/isaac.sh -m tools.rtx_radar_probe
"""
from __future__ import annotations

import json

import numpy as np

from spatialos.config import load_config

AT = np.array([420.0, 985.0, 235.0])
DISTANCE = np.array([30.0, 60.0, 90.0, 130.0, 180.0, 240.0, 320.0, 420.0])
ANGLE = np.radians([-7.0, 5.0, -4.0, 3.0, -2.0, 6.0, -6.0, 1.0])       # apart, so that none hides another
HEIGHT = np.array([0.0, 10.0, 30.0, 60.0, 100.0, 150.0, 200.0, 220.0])      # above the radar
SPEED = 15.0
# changes to the first scan of the shipped profile "Example"
WIDE = {"MaxRangeM": 500, "RangeResM": 2.0, "MaxAzAngDeg": 45, "MaxElAngDeg": 60, "ElevMode": "FULL_EL", "BoreAzResDeg": 5.0,
        "BoreElResDeg": 5.0}
OPEN = {"CfarMinVal": 0.0, "RcsTuningCoefficients": [-60, 100.0, 0]}       # no floor for weak echoes: a drone is small
VARIANTS = {
    "shipped": {},
    "500 m, 90 x 120 degrees, 4 rays per degree": {**WIDE, "RaysPerDeg": 4.0},
    "the same, no floor": {**WIDE, **OPEN, "RaysPerDeg": 4.0},
    "the same, no floor, 8 rays per degree": {**WIDE, **OPEN, "RaysPerDeg": 8.0},
    "the same, no floor, 8 rays, 3 degree cells": {**WIDE, **OPEN, "RaysPerDeg": 8.0, "BoreAzResDeg": 3.0, "BoreElResDeg": 3.0},
}


def main() -> int:
    from spatialos.isaac import rtx_radar
    from spatialos.isaac.bridge import DRONES, Instancer, KitCity, drone_mesh, log
    from spatialos.isaac.overlay import DRONE_RGB
    from spatialos.world.city import load_or_generate_city

    base = load_config("nyc_small_high")
    city = KitCity(base, settings=rtx_radar.APP_SETTINGS)
    city.open()
    from spatialos.config import grid_of

    grid = grid_of(base)
    static = load_or_generate_city(base, grid, None)
    drones = Instancer(city, DRONES, DRONE_RGB, drone_mesh(), emissive=0.0)
    pos = AT + np.column_stack([DISTANCE * np.cos(ANGLE), DISTANCE * np.sin(ANGLE), HEIGHT])
    n = len(pos)
    for name, profile in VARIANTS.items():
        cfg = load_config("nyc_small_high", {"isaac": {"rtx_radar": {"towers": 1, "sectors": 1, "frames": 30}}})
        cfg["isaac"]["rtx_radar"]["profile"] = profile
        cfg["isaac"]["rtx_radar"]["name"] = "Probe" + str(list(VARIANTS).index(name))
        radars = rtx_radar.RtxRadars(city, cfg, grid, static, [(0, tuple(AT), 500.0)])
        raw = []
        radars.on_returns = lambda points: raw.append(points)
        show = lambda ago: drones.set(pos - np.array([0.0, SPEED, 0.0]) * ago, np.zeros(n), np.zeros(n, int), 1.0)
        found, _, _ = radars.sweep(show)
        counts = [len(p) for p in raw]
        points = np.concatenate(raw) if raw else np.empty((0, 3))
        near = [int((np.linalg.norm(points - p, axis=1) < 15.0).sum()) for p in pos] if len(points) else [0] * n
        error = [round(float(np.median(np.linalg.norm(points[np.linalg.norm(points - p, axis=1) < 40.0] - p, axis=1))), 1)
                 if len(points) and (np.linalg.norm(points - p, axis=1) < 40.0).any() else None for p in pos]
        log(json.dumps({"profile": name, "median_error_m_within_40_m": error, "returns_per_frame": round(float(np.mean(counts or [0])), 1), "after_clutter": len(found),
                        "returns_within_15_m_of_drone": dict(zip(DISTANCE.astype(int).tolist(), near))}))
        radars.close()
    city.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
