#!/usr/bin/env python3
"""Tutorial 1: one rgb frame of W 120th St & Amsterdam Ave, through the Python API only.

The tutorial starts the core and the renderer first. Then, from /tmp (uv fails on the checkout's .venv symlink):

    uv run --no-config --no-project --with numpy python \
        /path/to/valdrada/tools/usd/omniverse/valdrada_omni/tutorial_first_frame.py

It connects to the core on port 2020, moves the spectator over the junction so its tiles stream in, spawns one
`sensor.camera.rgb`, ticks until that camera delivers the frame, and writes `<out>/rgb.png`.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))

import valdrada  # noqa: E402

PORT = 2020
OUT = REPO / "out/tutorial-first-frame"

def main() -> int:
    started = time.time()
    out = OUT.resolve()
    out.mkdir(parents=True, exist_ok=True)

    client = valdrada.Client("127.0.0.1", PORT, timeout=30.0)
    client.set_timeout(900.0)                    # a first Kit capture can take tens of seconds
    world = client.get_world()
    renderers = [r.get("renderer") for r in client.get_server_info().get("renderer") or []]
    print(f"connected  : core {client.get_server_version()}; renderers {renderers}", flush=True)

    m = world.get_map()
    here = m.geolocation_to_location(40.80955, -73.95905)          # W 120th St & Amsterdam Ave
    junction = m.get_junctions(center=here, radius=60)[0]
    j = junction.location
    pose = valdrada.Transform(valdrada.Location(j.x - 30.0, j.y - 30.0, j.z + 18.0),
                              valdrada.Rotation(pitch=-20.0, yaw=45.0))
    world.get_spectator().set_transform(pose)                      # the tiles stream around the camera
    loaded = world.wait_until_loaded(timeout=300.0)
    print(f"loaded     : {loaded.get('loaded')} around junction {junction.id}", flush=True)

    camera = world.spawn_actor(world.get_blueprint_library().find("sensor.camera.rgb"), pose)
    images = []
    camera.listen(images.append)
    for _ in range(10):                                            # Kit's first capture sets up its product
        frame = world.tick()
        if images and images[-1].frame == frame:
            break
    if not images:
        raise SystemExit("no rgb capture arrived; is the Omniverse renderer attached to this core?")
    image = images[-1]
    path = image.save_to_disk(str(out / "rgb.png"))
    camera.destroy()

    print(f"frame      : {image.frame}; {image.width}x{image.height}", flush=True)
    print(f"wrote      : {path}", flush=True)
    print(f"done       : in {time.time() - started:.1f} s", flush=True)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
