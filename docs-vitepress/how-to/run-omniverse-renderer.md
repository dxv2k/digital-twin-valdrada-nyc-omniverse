---
title: How to run the Omniverse renderer
kind: how-to
---

# How to run the Omniverse renderer

This starts the headless Isaac Sim client that answers the core's captures, so the ordinary Valdrada Python API on the
same port gets real RGB, depth and semantic frames from Omniverse. It draws the live vehicles and walkers from the
core's state; it does not replay the recorded take.

![Startup sequence in three lanes: Node core, Isaac Sim container and Python API, ending in render.hello and the first capture](/diagrams/howto-hb-renderer-startup.svg)

*What the two processes do before the first frame. The container opens the full stage first — `SimulationApp` 12.0 s,
parse 17.5 s, `stage open after 579.0 s` — then fits the semantic table, applies the look and warms a render product
(`warm-up step 13423 ms`) before `render.hello`. Timings are `out/spikes/m0/renderer.log` on a cold cache; the last line
is the one to wait for.*

## Before you start

- The image `valdrada-omniverse:4.5.0`, built once (see [Open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui)).
- Exports from [Export the city to USD](/how-to/export-usd): `out/usd/scene.usda`,
  `out/usd/vehicles/vehicles.json` and `out/usd/walkers/manifest.json`.
- Docker with the NVIDIA runtime. Run **one** Kit process at a time; the checks wait for a free slot because two or
  three make the machine unusable.
- The renderer container must share the core's network namespace, because the core listens on `127.0.0.1`.

## 1. Start the core

The core needs no display. Port 2000 is the API's default:

```bash
env -u DISPLAY node tools/core/serve.mjs --port 2000 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

Wait for `[core-api] world ready in … s` before starting Kit.

## 2. Start the renderer

In another terminal, with compose (host network, no display, repository read-only):

```bash
docker compose -f tools/usd/omniverse/docker/docker-compose.yml up renderer
```

For a core on another port, set the variable the compose file passes through:

```bash
VALDADA_CORE_PORT=2012 docker compose -f tools/usd/omniverse/docker/docker-compose.yml up renderer
```

Or run the container directly, which is also how you pass renderer flags. Run it from the repository root so `$PWD`
is the tree to mount:

```bash
docker run --rm --name omni-renderer --network host --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$PWD":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py \
  --host 127.0.0.1 --port 2000
```

## 3. Wait for the ready line

Kit opens the stage before it connects, so `render.hello` is truthful: the core never lists a renderer that cannot
draw. The log (`docker logs -f omni-renderer`) passes through, in this order:

```text
[m0] starting SimulationApp (headless 1280x720, create_new_stage=False, …)
[m0] SimulationApp ready in … s
[m0] rtx        : aa …, dlss execMode=0, rt_subframes=2
[m0] stage      : opening /workspace/valdrada/out/usd/scene.usda (… MB)
[m0] stage      : open after … s (loader waited at least 5 s, …)
[m0] sim        : released the recorded /Sim reference; …
[m0] semantic   : releasing roof_structure labels (…) to fit the 65,533-uid table
[m0] ground     : released grass …, road …, sidewalk …, terrain … on … ground prims …
[m0] look       : sun=… sky=… aa=0 dlss=0 tonemap=6
[m0] capture    : warm-up step … ms
[m0] renderer   : ready, attaching to 127.0.0.1:2000 (outputs rgb, depth, semantic)
```

The last line is the one to wait for. If the stage is missing, the log says
`(MISSING; run tools/usd/compose_scene.py first)` and Kit exits while opening it. On the core side the attach appears
as `renderer #<id>: omniverse … (rgb, depth, semantic; tier high)`.

The first start on a cold cache spends minutes compiling shaders; see [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes).

## 4. Read a frame through the Python API

From `/tmp` (or any directory outside `/media/ubuntu_data`):

```bash
cat > /tmp/omni_frame.py <<'PY'
import valdrada
from valdrada import Location, Rotation, Transform

client = valdrada.Client("127.0.0.1", 2000)
world = client.get_world()
world.apply_settings(valdrada.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))

eye = world.get_spectator().get_transform().location
cam = world.spawn_actor(
    world.get_blueprint_library().find("sensor.camera.rgb"),
    Transform(Location(eye.x, eye.y, eye.z), Rotation(pitch=-45)),
)
frames = []
cam.listen(lambda image: frames.append(image))
for _ in range(5):
    world.tick()
cam.stop()
image = frames[-1]
print("frames", len(frames), "size", image.width, image.height, "frame", image.frame)
image.save_to_disk("/tmp/omni_frame.png")
PY

PYTHONPATH=/media/ubuntu_data/self-project/valdrada/PythonAPI \
  uv run --no-config --no-project --with numpy python /tmp/omni_frame.py
```

It prints the frame count, the size and the last frame number, and writes the image. Swap the blueprint for
`sensor.camera.depth` or `sensor.camera.semantic_segmentation` to get the other two planes; the sensor details are in
[Capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).

![The same intersection as an RGB render above and its semantic segmentation below, with a colour legend](/img/howto/hb-render-rgb-semantic.jpg)

*One pose, two planes: `out/tutorial-frame/rgb.png` and `semantic.png`, captured through the Python API from the
headless renderer. The semantic is a class-colour image, not a shaded render — building grey, road purple, sidewalk
magenta, vegetation olive, sky blue, road markings white. The geometry must line up with the RGB: compare the crosswalk,
the `ONLY` arrow and the traffic lights. The blue-violet strips are `gutter`, added by the core's ground fill.*

## 5. Know what is served

Only `rgb`, `depth` and `semantic` are in the hello today. `instance`, `labels` and `bounding_boxes` answer
`needs_renderer` through the Python API until instance segmentation (M2) lands, and `albedo`/`normal` are refused.
[Omniverse status and risks](/explanation/omniverse-status-and-risks) lists what each milestone adds.

## 6. Adapt the run

- Another stage: `--scene /workspace/valdrada/out/usd/other.usda`, or
  `VALDADA_SCENE=/workspace/valdrada/out/usd/other.usda` with compose. The path must be inside the mounted repository.
- No road users (M0 behaviour, no pools and no Fabric writes): add `--no-actors`.
- Vehicles without walkers: add `--no-walkers`.
- Fallback pose writer if Fabric is suspect: `--writer usd`.
- Cheaper captures: `--subframes 1` (the M1 vehicle run used 1); the default is 2.
- Hide actors outside the capture camera: culling is on; `--cull-distance D` also drops vehicles farther than `D`
  metres, which is only honest when the camera cannot resolve them.
- Ground classes from the core or the renderer: [Choose where ground classes come
  from](/how-to/choose-ground-class-source).

::: warning `--aa` and `--dlss` have no effect in this build
`kit_host.py` applies the flags, then `scene.setup_look()` writes `/rtx/post/aa/op = 0` and
`/rtx/post/dlss/execMode = 0` unconditionally. Every run renders with AA and DLSS off; `--subframes` is the capture
knob that still takes effect.
:::

## 7. Stop it

`Ctrl-C` on the compose process, or `docker stop omni-renderer` for the direct run. `kit_host.py` answers waiting
captures with `renderer_exiting`, gives Kit 15 s to shut down and then exits hard. If the container survives, `docker rm
-f omni-renderer`. The core is a plain Node process: `Ctrl-C` in its terminal.
