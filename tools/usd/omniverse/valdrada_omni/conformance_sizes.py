#!/usr/bin/env python3
"""image_size ladder against a live core + Omniverse renderer: what a semantic camera does at 640x360 ... the declared
`max_size` (3840x2160) and above it, up to Unreal's 8192x8192 (a side above 4096 is rendered in tiles of at most 4096 and
stitched). Run it LAST in a session: the big products are the requests that can exhaust GPU memory. Prints one line per
size: frame delivered (with its plane size) or the core's per-sensor error row (code and message), then a summary line;
exit 0 when every size delivered a plane of exactly the requested size, 1 otherwise.

    python conformance_sizes.py [--host 127.0.0.1] [--port 2050] [--out DIR]
"""
import argparse
import json
import os
import queue
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "PythonAPI"))

import numpy as np  # noqa: E402
import spatialtwin  # noqa: E402
from spatialtwin import Location, Rotation, Transform  # noqa: E402

SIZES = [(640, 360), (960, 540), (1920, 1080), (3840, 2160), (3841, 2160), (3840, 2161), (4000, 2200),
         (4096, 4096), (5120, 5120), (6144, 6144), (8192, 8192)]


def gpu_mib():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.strip().splitlines()[0]
        return int(out)
    except Exception:                                          # noqa: BLE001
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2050)
    ap.add_argument("--out", default=os.path.join(REPO, "out", "spikes", "conformance2", "sizes"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    client = spatialtwin.Client(a.host, a.port)
    client.set_timeout(600.0)
    world = client.get_world()
    settings0 = world.get_settings()
    world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
    m = world.get_map()
    here = m.geolocation_to_location(40.80955, -73.95905)
    pose = Transform(here + Location(-18, -18, 24), Rotation(pitch=-28, yaw=45))
    world.get_spectator().set_transform(pose)
    world.wait_until_loaded()
    lib = world.get_blueprint_library()
    rows = []
    for w, h in SIZES:
        bp = lib.find("sensor.camera.semantic_segmentation")
        bp.set_attribute("image_size_x", w)
        bp.set_attribute("image_size_y", h)
        cam = world.spawn_actor(bp, pose)
        q = queue.Queue()
        cam.listen(q.put)
        t0 = time.time()
        err, frames = None, []
        for _ in range(3):
            try:
                world.tick()
            except spatialtwin.SpatialTwinError as exc:
                err = f"tick raised {exc.code}: {exc}"
                break
            while True:
                try:
                    frames.append(q.get_nowait())
                except queue.Empty:
                    break
            rows_err = [r for r in ((world.last_tick or {}).get("timing") or {}).get("sensors") or [] if r.get("error")]
            if rows_err:
                err = f"row error {rows_err[0].get('error')}: {(rows_err[0].get('message') or '')[:200]}"
            if frames:
                break
        dt = time.time() - t0
        got = frames[-1] if frames else None
        rec = {"size": [w, h], "seconds": round(dt, 2), "frame": bool(got), "gpu_mib": gpu_mib(), "error": err}
        if got is not None:
            rec["plane"] = [got.width, got.height, len(got.raw_data)]
            rec["ids"] = [int(np.frombuffer(bytes(got.raw_data), np.uint8).min()),
                          int(np.frombuffer(bytes(got.raw_data), np.uint8).max())]
        rows.append(rec)
        print(json.dumps(rec), flush=True)
        cam.destroy()
        world.tick()
    world.apply_settings(settings0)
    json.dump(rows, open(os.path.join(a.out, "sizes.json"), "w"), indent=1)
    bad = [r["size"] for r in rows if not r["frame"] or r["error"] or r.get("plane", [0, 0])[:2] != r["size"]]
    print(f"sizes delivered at the requested size: {len(rows) - len(bad)} of {len(rows)}; not delivered: {bad}", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
