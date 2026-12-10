#!/usr/bin/env python3
"""Tutorial 2: rgb, semantic and depth from one camera pose, and a pixel count of road and building.

The core and the renderer are already running (started in tutorial 1). From the checkout root (REPO is its path):

    uv run --with-editable "$REPO/PythonAPI" --with numpy python \
        "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_labels_depth.py"

Three cameras share one pose and one field of view, so the core asks the renderer for one capture with three planes:
the beauty frame, a class id per pixel and a metric depth. The script writes `<out>/rgb.png`,
`<out>/semantic.png` (class palette), `<out>/depth.png` (16-bit millimetres) and `<out>/depth_colour.png`
(a colour map of the same depths), and prints how many pixels are `road` and `building`.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))

import spatialtwin  # noqa: E402
from spatialtwin.png import write_png  # noqa: E402

OUT = REPO / "out/tutorial-labels-depth"

def turbo(x):
    """Turbo colour map for x in [0, 1] -> uint8 RGB (Anton Mikhailov's fit, Apache-2.0, as in PythonAPI/examples)."""
    x = np.clip(x, 0.0, 1.0)
    r = 0.13572138 + x * (4.61539260 + x * (-42.66032258 + x * (132.13108234 + x * (-152.94239396 + x * 59.28637943))))
    g = 0.09140261 + x * (2.19418839 + x * (4.84296658 + x * (-14.18503333 + x * (4.27729857 + x * 2.82956604))))
    b = 0.10667330 + x * (12.64194608 + x * (-60.58204836 + x * (110.36276771 + x * (-89.90310912 + x * 27.34824973))))
    return (np.clip(np.stack([r, g, b], -1), 0, 1) * 255 + 0.5).astype(np.uint8)

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2000, help="the address run_omniverse.py printed")
    args = ap.parse_args()
    started = time.time()
    out = OUT.resolve()
    out.mkdir(parents=True, exist_ok=True)

    client = spatialtwin.Client(args.host, args.port, timeout=30.0)
    client.set_timeout(900.0)
    client.wait_for_renderer(timeout=900.0, progress=print)
    world = client.get_world()

    m = world.get_map()
    here = m.geolocation_to_location(40.80955, -73.95905)          # W 120th St & Amsterdam Ave
    junction = m.get_junctions(center=here, radius=60)[0]
    j = junction.location
    pose = spatialtwin.Transform(spatialtwin.Location(j.x - 30.0, j.y - 30.0, j.z + 18.0),
                              spatialtwin.Rotation(pitch=-20.0, yaw=45.0))
    world.get_spectator().set_transform(pose)
    world.wait_until_loaded(timeout=15.0)       # prompt once the renderer has settled; a fresh one is busy until its first capture

    lib = world.get_blueprint_library()
    latest, sensors = {}, []
    for kind in ("rgb", "semantic_segmentation", "depth"):
        bp = lib.find("sensor.camera." + kind)
        bp.set_attribute("fov", 75.0)
        cam = world.spawn_actor(bp, pose)
        cam.listen(lambda data, kind=kind: latest.__setitem__(kind, data))
        sensors.append(cam)

    for _ in range(10):
        frame = world.tick()
        rgb, sem, depth = (latest.get(k) for k in ("rgb", "semantic_segmentation", "depth"))
        if rgb and sem and depth and rgb.frame == sem.frame == depth.frame == frame:
            break
    else:
        for cam in sensors:
            cam.destroy()
        raise SystemExit("no complete rgb+semantic+depth capture arrived; is the Omniverse renderer attached?")

    rgb.save_to_disk(str(out / "rgb.png"))
    sem.save_to_disk(str(out / "semantic.png"))                  # the server's class palette
    depth.save_to_disk(str(out / "depth.png"))                   # 16-bit millimetres, clipped at 65.535 m
    d = depth.to_numpy()
    sky = d >= depth.depth_max
    near, far = 2.0, depth.depth_max
    x = (np.log(np.clip(d, near, far)) - np.log(near)) / (np.log(far) - np.log(near))
    vis = turbo(1.0 - 0.9 * x)                                   # near red, far blue
    vis[sky] = (18, 22, 30)
    write_png(str(out / "depth_colour.png"), depth.width, depth.height, np.ascontiguousarray(vis).tobytes(), 3)

    names = {int(c["id"]): str(c["name"]) for c in sem.classes}
    ids = sem.to_numpy()
    total = ids.size
    print(f"frame      : {frame}; rgb, semantic and depth all on frame {rgb.frame}", flush=True)
    print(f"image      : {rgb.width}x{rgb.height}, fov {rgb.fov:g}", flush=True)
    for name in ("road", "building"):
        class_id = next(cid for cid, n in names.items() if n == name)
        pixels = int((ids == class_id).sum())
        print(f"{name:<11}: {pixels:8d} pixels {100.0 * pixels / total:5.1f} % of the frame", flush=True)
    percentiles = np.percentile(d[~sky], [5, 50, 95]) if (~sky).any() else [0, 0, 0]
    print(f"depth      : 5th / 50th / 95th percentile {percentiles[0]:.1f} / {percentiles[1]:.1f} / "
          f"{percentiles[2]:.1f} m; sky {100.0 * sky.mean():.1f} %", flush=True)
    for cam in sensors:
        cam.destroy()
    print(f"wrote      : {out}/rgb.png, semantic.png, depth.png, depth_colour.png", flush=True)
    print(f"done       : in {time.time() - started:.1f} s", flush=True)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
