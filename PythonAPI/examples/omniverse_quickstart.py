"""Omniverse quickstart: connect, wait for the renderer, save one RGB, depth and semantic frame.

First start the core and the Omniverse renderer with ONE command (from the Valdrada checkout; the first start takes ~10-13 min):

    tools/usd/omniverse/run_omniverse.py             # prints the address this script uses, e.g. 127.0.0.1:2000

Then run it from anywhere (the script finds the package in its own checkout; `uv run --with-editable "$REPO/PythonAPI"` gives
the same package to a script of your own):
    uv run --with-editable "$REPO/PythonAPI" --with numpy python "$REPO/PythonAPI/examples/omniverse_quickstart.py" [--port 2000]

It writes rgb.png, depth.png (16-bit millimetres) and semantic.png (class colours) to --out (default _out/omniverse). The same script
works unchanged with the Unreal renderer: only the process you start before it differs.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))   # run from a source checkout
import spatialtwin  # noqa: E402
from spatialtwin import Location, Rotation, Transform  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--host", default="127.0.0.1")
ap.add_argument("--port", type=int, default=2000, help="the address run_omniverse.py printed")
ap.add_argument("--out", default="_out/omniverse")
a = ap.parse_args()

# 1. Connect to the CORE (the one process the API talks to). Your script never talks to Omniverse directly: the renderer
#    is a second client of the same core, and the core hands it every camera's pose.
client = spatialtwin.Client(a.host, a.port)
client.set_timeout(900)                           # the first frame builds Kit's render product: slow, once

# 2. The core is up before its renderer: Kit opens the whole city first (minutes) and attaches last. Block until it has.
#    Without this line the first camera fails with needs_renderer. `progress=print` shows a note every 15 s.
renderer = client.wait_for_renderer(timeout=900, progress=print)
print(renderer)                                   # e.g. "omniverse valdrada_omni 0.1.0 on <GPU> at 127.0.0.1:2000: serves rgb, depth, semantic"

# 3. Fixed 20 Hz steps: the world only moves when we call world.tick().
world = client.get_world()
world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

# 4. Find the junction at W 120th St & Amsterdam Ave and put the spectator 18 m above and 42 m south-west of it: the city
#    streams in around the spectator.
m = world.get_map()
j = m.get_junctions(center=m.geolocation_to_location(40.80955, -73.95905), radius=60)[0].location
pose = Transform(Location(j.x - 30, j.y - 30, j.z + 18), Rotation(pitch=-20, yaw=45))
world.get_spectator().set_transform(pose)

# 5. Three cameras at one pose = ONE render pass with three planes (rgb, class ids, metric depth).
frames, cams = {}, []
for kind in ("rgb", "semantic_segmentation", "depth"):
    cam = world.spawn_actor(world.get_blueprint_library().find("sensor.camera." + kind), pose)
    cam.listen(lambda data, kind=kind: frames.__setitem__(kind, data))   # called on a reader thread when the frame arrives
    cams.append(cam)

# 6. tick() returns once every listening camera has been served for that step. Kit's FIRST capture compiles its materials and
#    creates the render product (1-3 min, once; later frames take ~0.2 s), so tick until all three planes arrived.
print("rendering the first frame (the slowest one)...")
for _ in range(10):
    frame = world.tick()
    if len(frames) == 3 and all(f.frame == frame for f in frames.values()):
        break
else:
    raise SystemExit("no complete rgb + semantic + depth frame arrived: see client.get_renderer_info().outputs")

# 7. Now that the renderer is warm, wait until the tiles round the camera are in, and take the frame we keep.
print("loaded:", world.wait_until_loaded(timeout=60))
world.tick()

# 8. Save them. Depth .png needs numpy; use .pfm for exact floats without it.
os.makedirs(a.out, exist_ok=True)
frames["rgb"].save_to_disk(os.path.join(a.out, "rgb.png"))
frames["depth"].save_to_disk(os.path.join(a.out, "depth.png"))
frames["semantic_segmentation"].save_to_disk(os.path.join(a.out, "semantic.png"))
print(f"wrote rgb.png, depth.png, semantic.png ({frames['rgb'].width}x{frames['rgb'].height}) to {os.path.abspath(a.out)}")

for cam in cams:
    cam.destroy()
client.close()
