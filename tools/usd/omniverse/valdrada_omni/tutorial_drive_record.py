#!/usr/bin/env python3
"""Tutorial 3: a taxi on autopilot, a chase camera, and 20 rgb + semantic frames on disk.

The core and the renderer are already running (started in tutorial 1). From the checkout root (REPO is its path):

    uv run --with-editable "$REPO/PythonAPI" --with numpy python \
        "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_drive_record.py"

The script spawns `vehicle.taxi2` at a lane pose by W 120th St & Amsterdam Ave and gives it an autopilot route. An rgb
camera and a semantic camera, both attached 6.5 m behind and 3 m above the taxi, take a capture every 0.5 s of
simulation. It records 20 frames and writes `<out>/rgb/<frame>.png` and `<out>/semantic/<frame>.png`.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))

import spatialtwin  # noqa: E402

OUT = REPO / "out/tutorial-drive-record"
FRAMES = 20

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2000, help="the address run_omniverse.py printed")
    args = ap.parse_args()
    started = time.time()
    out = OUT.resolve()
    for sub in ("rgb", "semantic"):
        (out / sub).mkdir(parents=True, exist_ok=True)

    client = spatialtwin.Client(args.host, args.port, timeout=30.0)
    client.set_timeout(900.0)
    client.wait_for_renderer(timeout=900.0, progress=print)
    world = client.get_world()
    world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

    m = world.get_map()
    here = m.geolocation_to_location(40.80955, -73.95905)          # W 120th St & Amsterdam Ave
    world.get_spectator().set_transform(spatialtwin.Transform(here + spatialtwin.Location(0, 0, 30)))
    world.wait_until_loaded(timeout=15.0)       # prompt once the renderer has settled; a fresh one is busy until its first capture
    junction = m.get_junctions(center=here, radius=60)[0]

    lib = world.get_blueprint_library()
    spawn = m.get_spawn_points(center=junction.location, radius=90)[0]
    taxi = world.spawn_actor(lib.find("vehicle.taxi2"), spawn)
    taxi.set_autopilot(True, route=["straight", "right"])
    print(f"taxi       : {taxi} at ({taxi.get_location().x:.1f}, {taxi.get_location().y:.1f})", flush=True)

    saved = {"rgb": 0, "semantic": 0}
    sensors = []
    for kind in ("rgb", "semantic_segmentation"):
        bp = lib.find("sensor.camera." + kind)
        bp.set_attribute("fov", 90.0)
        bp.set_attribute("sensor_tick", 0.5)                       # one capture every 0.5 s of simulation

        def save(data, kind=kind):
            folder = "rgb" if kind == "rgb" else "semantic"
            data.save_to_disk(str(out / folder / f"{data.frame:06d}.png"))
            saved[folder] += 1

        # 6.5 m behind and 3 m above the taxi, looking slightly down (x forward, y left, z up)
        cam = world.spawn_actor(bp, spatialtwin.Transform(spatialtwin.Location(-6.5, 0.0, 3.0),
                                                       spatialtwin.Rotation(pitch=-12.0)), attach_to=taxi)
        cam.listen(save)
        sensors.append(cam)

    speeds, ticks = [], 0
    while min(saved.values()) < FRAMES and ticks < 400:
        frame = world.tick()
        ticks += 1
        if ticks % 10 == 0:
            speeds.append(taxi.get_speed())
            print(f"tick {ticks:<3d}   : frame {frame}, taxi at ({taxi.get_location().x:.1f}, "
                  f"{taxi.get_location().y:.1f}), {taxi.get_speed():.1f} m/s, "
                  f"{min(saved.values())}/{FRAMES} frames", flush=True)

    for cam in sensors:
        cam.destroy()
    taxi.destroy()

    if min(saved.values()) < FRAMES:
        raise SystemExit(f"only {min(saved.values())} of {FRAMES} frames arrived")
    print(f"wrote      : {FRAMES} rgb frames to {out}/rgb and {FRAMES} semantic frames to {out}/semantic", flush=True)
    print(f"taxi       : {speeds[0]:.1f} m/s at the first sample, {speeds[-1]:.1f} m/s at the last", flush=True)
    print(f"done       : {FRAMES} frames over {ticks} ticks in {time.time() - started:.1f} s", flush=True)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
