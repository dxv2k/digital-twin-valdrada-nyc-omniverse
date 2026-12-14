#!/usr/bin/env python3
"""Tutorial 1: one rgb frame of W 120th St & Amsterdam Ave, through the Python API only.

The tutorial starts the core and the renderer first (`docker compose up -d`, or `./start`). Then, from the checkout root (REPO is its path):

    uv run --with-editable "$REPO/PythonAPI" --with numpy python \
        "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_first_frame.py" [--port 2000]

It connects to the core (default port 2000, the launcher's), waits for the renderer to attach, moves the spectator over the
junction, spawns one `sensor.camera.rgb`, ticks until that camera delivers the frame, waits for the tiles round it and
writes `<out>/rgb.png`.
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

OUT = REPO / "out/tutorial-first-frame"

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2000, help="the core port (PORT of docker compose, 2000 by default)")
    args = ap.parse_args()
    started = time.time()
    out = OUT.resolve()
    out.mkdir(parents=True, exist_ok=True)

    client = spatialtwin.Client(args.host, args.port, timeout=30.0)
    client.set_timeout(900.0)                    # Kit's first capture compiles its materials: minutes, once
    renderer = client.wait_for_renderer(timeout=900.0, progress=print)   # returns at once when Kit has attached
    world = client.get_world()
    print(f"connected  : core {client.get_server_version()}; renderer {renderer.name} ({', '.join(renderer.outputs)})", flush=True)

    m = world.get_map()
    here = m.geolocation_to_location(40.80955, -73.95905)          # W 120th St & Amsterdam Ave
    junction = m.get_junctions(center=here, radius=60)[0]
    j = junction.location
    pose = spatialtwin.Transform(spatialtwin.Location(j.x - 30.0, j.y - 30.0, j.z + 18.0),
                              spatialtwin.Rotation(pitch=-20.0, yaw=45.0))
    world.get_spectator().set_transform(pose)                      # the tiles stream around the camera

    camera = world.spawn_actor(world.get_blueprint_library().find("sensor.camera.rgb"), pose)
    images = []
    camera.listen(images.append)
    for _ in range(10):                                            # Kit's first capture sets up its product
        frame = world.tick()
        if images and images[-1].frame == frame:
            break
    if not images:
        raise SystemExit("no rgb capture arrived; is the Omniverse renderer attached to this core?")
    # Only now wait for the tiles: a renderer that has not captured yet can report itself busy, so waiting before the first
    # tick would run the whole timeout; after it, this returns promptly. Then take the frame we keep.
    loaded = world.wait_until_loaded(timeout=60.0)
    print(f"loaded     : {loaded.get('loaded')} around junction {junction.id}", flush=True)
    world.tick()
    image = images[-1]
    path = image.save_to_disk(str(out / "rgb.png"))
    camera.destroy()

    print(f"frame      : {image.frame}; {image.width}x{image.height}", flush=True)
    print(f"wrote      : {path}", flush=True)
    print(f"done       : in {time.time() - started:.1f} s", flush=True)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
