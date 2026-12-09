#!/usr/bin/env python3
"""One frame through the headless Omniverse renderer: one rgb camera, one semantic camera, two PNGs.

This script starts nothing. The tutorial runs `tools/usd/omniverse/run_omniverse.py` (core + renderer) first, then:

    cd /tmp    # uv fails on the broken /media/ubuntu_data/.venv ancestor symlink from inside the repo
    uv run --no-config --no-project --with numpy python \\
        /path/to/valdrada/tools/usd/omniverse/valdrada_omni/tutorial_frame.py [--port 2000]

It imports only `valdrada`; nothing in it knows that an Omniverse Kit container is the renderer. It connects to the
core, asks for one `sensor.camera.rgb` and one `sensor.camera.semantic_segmentation` at the same pose (one sensor
group, one render), ticks until both planes for the same frame arrive, and writes `<out>/rgb.png` (RGBA -> RGB) and
`<out>/semantic.png` (class ids colourised with the server's class table).
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))          # as PythonAPI/examples/quickstart.py does

import valdrada  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2000, help="the address run_omniverse.py printed")
    ap.add_argument("--out", default=str(REPO / "out/tutorial-frame"))
    ap.add_argument("--width", type=int, default=1280, help="label camera width; rgb uses the core's resolution")
    ap.add_argument("--height", type=int, default=720, help="label camera height; rgb uses the core's resolution")
    ap.add_argument("--tries", type=int, default=10, help="ticks to wait for a complete rgb+semantic frame")
    args = ap.parse_args()

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()

    client = valdrada.Client(args.host, args.port, timeout=30.0)
    client.set_timeout(900.0)
    client.wait_for_renderer(timeout=900.0, progress=print)
    world = client.get_world()
    renderers = client.get_server_info().get("renderer") or []
    print(f"connected  : core {client.get_server_version()} / client {client.get_client_version()}; "
          f"renderers {[r.get('renderer') for r in renderers]}", flush=True)

    world.apply_settings(valdrada.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

    m = world.get_map()
    here = m.geolocation_to_location(40.80955, -73.95905)          # W 120th St & Amsterdam Ave
    junction = m.get_junctions(center=here, radius=60)[0]
    j = junction.location
    pose = valdrada.Transform(valdrada.Location(j.x - 30.0, j.y - 30.0, j.z + 18.0),
                              valdrada.Rotation(pitch=-20.0, yaw=45.0))
    world.get_spectator().set_transform(pose)                      # streams the tiles near the camera
    loaded = world.wait_until_loaded(timeout=15.0)   # prompt once the renderer has settled; a fresh one is busy until its first capture
    print(f"loaded     : {loaded.get('loaded')} around junction {junction.id} at "
          f"({j.x:.1f}, {j.y:.1f}, {j.z:.1f})", flush=True)

    latest: dict[int, object] = {}

    def on_image(data) -> None:
        latest[int(data.sensor_id)] = data

    lib = world.get_blueprint_library()
    sensors = []
    for type_id in ("sensor.camera.rgb", "sensor.camera.semantic_segmentation"):
        bp = lib.find(type_id)
        bp.set_attribute("image_size_x", args.width)
        bp.set_attribute("image_size_y", args.height)
        bp.set_attribute("fov", 75.0)
        sensor = world.spawn_actor(bp, pose)
        sensor.listen(on_image)
        sensors.append(sensor)
    rgb_id, sem_id = sensors[0].id, sensors[1].id
    print(f"cameras    : rgb={rgb_id} semantic={sem_id} at one pose "
          f"({args.width}x{args.height}, fov 75)", flush=True)

    rgb = sem = None
    for attempt in range(args.tries):
        frame = world.tick()
        rgb, sem = latest.get(rgb_id), latest.get(sem_id)
        print(f"tick {attempt + 1:<2d}    : frame {frame}; rgb frame {getattr(rgb, 'frame', None)}, "
              f"semantic frame {getattr(sem, 'frame', None)}", flush=True)
        if rgb is not None and sem is not None and rgb.frame == sem.frame == frame:
            break
    if rgb is None or sem is None or rgb.frame != sem.frame:
        raise SystemExit("no complete rgb+semantic capture arrived; is the Omniverse renderer attached to this core?")

    rgb_path = rgb.save_to_disk(str(out / "rgb.png"))
    sem_path = sem.save_to_disk(str(out / "semantic.png"))
    for sensor in sensors:
        sensor.destroy()

    names = {int(c["id"]): str(c["name"]) for c in sem.classes}
    total = max(1, len(sem.raw_data))
    top = ", ".join(f"{names.get(cid, cid)} {100.0 * count / total:.1f}%"
                    for cid, count in Counter(sem.raw_data).most_common(5))
    print(f"classes    : {top}", flush=True)

    print(f"wrote      : {rgb_path} ({rgb.width}x{rgb.height})", flush=True)
    print(f"wrote      : {sem_path} ({sem.width}x{sem.height})", flush=True)
    print(f"done       : frame {rgb.frame} in {time.time() - started:.1f} s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
