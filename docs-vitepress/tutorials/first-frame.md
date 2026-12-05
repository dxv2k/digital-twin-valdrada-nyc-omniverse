---
title: Your first frame
kind: tutorial
---

# Your first frame

You will start the simulation core and the headless Omniverse renderer, then run one short Python script that asks
for an rgb camera over W 120th St & Amsterdam Ave and saves the frame it returns. At the end you open `rgb.png` and see
the intersection.

The script imports `valdrada` and nothing else: the camera, the pose and the file all come from the Python API. The
renderer is started once, here, and the next two tutorials use the same session.

## 1. Check what you have

In a terminal, at the top of the checkout:

```bash
cd /path/to/valdrada
export REPO=$(pwd)
ls out/usd/scene.usda out/usd/vehicles/vehicles.json out/usd/walkers/manifest.json
docker images --format '{{.Repository}}:{{.Tag}}' | grep valdrada-omniverse
uv --version
```

```text
out/usd/scene.usda
out/usd/vehicles/vehicles.json
out/usd/walkers/manifest.json
valdrada-omniverse:4.5.0
uv 0.13.5 (x86_64-unknown-linux-gnu)
```

The three files are the USD export (see [Export the city to USD](/how-to/export-usd)); the image is the renderer's
toolchain. This tutorial needs an NVIDIA GPU, the Docker NVIDIA runtime, and about 32 GB of RAM. [Install and start the
simulator](/how-to/install-and-start) covers missing pieces.

## 2. Start the core on port 2020

The core simulates the city and answers the Python API. It draws nothing. In this terminal:

```bash
env -u DISPLAY node "$REPO/tools/core/serve.mjs" --port 2020 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

The city's layers compile, then the core prints that it is ready. Real output, trimmed to the last lines:

```text
[core-api] world: 17 tiles round (1024.1, -2939.4) in 6.4 s; 23 vehicle kinds, 86 walker variants
[cp32l] ground-cover mask 1361x1998 in 557 ms
[api] Valdrada API 0.1.0 ready (host connected)
[core-api] ready: bridge.js API 0.1.0 on the headless core (seed 1, day, 1280x720)
[core-api] world ready in 7.7 s
```

Leave it running. Nothing moves until a client ticks it (`--idle-fps 0`).

## 3. Start the renderer

In a second terminal, make sure no Kit container is still running (only one Kit at a time):

```bash
docker ps --format '{{.Names}}' | grep -E 'valdrada|isaac|omni|kit|tuta' || echo "(no Kit container running)"
```

```text
(no Kit container running)
```

If a name is printed, stop it first: `docker rm -f <name>`. Then run the Kit container and point it at the core. Name
it `tuta`, so it is easy to find and stop:

```bash
export REPO=/path/to/valdrada
docker run -d --name tuta --network host --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$REPO":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py \
  --host 127.0.0.1 --port 2020
```

```text
4eb022c29b12bd36c586562318b007485a86c006d51eca588dcd93a352452223
```

Follow its log with `docker logs tuta`; add `-f` to keep following it (press `Ctrl-C` to leave the log, Kit keeps
running):

```bash
docker logs tuta
```

Kit boots, opens `out/usd/scene.usda`, and waits for its textures. Most of the wait is the stage: opening it took
482.7 s in this run, and from `docker run` to the last line below was 9 minutes 41 seconds. The last line is the one
to wait for:

```text
[m0] stage      : open after 482.7 s (loader waited at least 5 s, 2 quiet updates; 466.9 s)
[m0] capture    : warm-up step 9805 ms
[m0] renderer   : ready, attaching to 127.0.0.1:2020 (outputs rgb, depth, semantic)
```

The core terminal prints its side of the connection:

```text
[core-api] renderer #1: omniverse valdrada_omni 0.1.0 (rgb, depth, semantic; tier high)
```

Kit also prints warnings (`omni.isaac.dynamic_control is deprecated`, USD skeleton warnings); they are noise. Only one
Kit runs at a time. For the flags and the lifecycle in more detail, see
[Run the Omniverse renderer](/how-to/run-omniverse-renderer); [Render a frame in Omniverse](/tutorials/omniverse-frame)
is a standalone variant that captures rgb and semantic and stops the session.

## 4. Run the script

In a third terminal, from `/tmp` (`uv` aborts inside this checkout because an ancestor `.venv` symlink is
unreadable):

```bash
export REPO=/path/to/valdrada
cd /tmp
uv run --no-config --no-project --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_first_frame.py"
```

The script connects, moves the spectator over the junction so its tiles stream in, spawns one rgb camera at the same
pose, ticks until that camera delivers a frame, and writes `out/tutorial-first-frame/rgb.png`:

```text
connected  : core 0.1.0; renderers ['omniverse']
loaded     : True around junction 1022_-2910
frame      : 1; 1280x720
wrote      : /media/ubuntu_data/self-project/valdrada/out/tutorial-first-frame/rgb.png
done       : in 16.9 s
```

The first capture is the slow one: Kit creates a render product for the camera and reads back its first planes. The
17 seconds include connecting, streaming the tiles and that first frame.

## 5. Look at the frame

Open `out/tutorial-first-frame/rgb.png` (1280 × 720). This is the frame from the run above:

- An oblique aerial view, 18 m up and about 42 m south-west of the junction, looking north-east along Amsterdam Avenue.
- The near lane carries a white left-turn arrow and the word `ONLY`; a double yellow centre line runs up the avenue,
  with continental crosswalks across all four legs and a stop bar before the near one.
- Mid-rise brick, beige and mauve blocks line the avenue; street trees run along both curbs; the sky is a small pale
  patch at the top between the buildings.
- Two pedestrians walk on the near-left sidewalk, one in a red top; the near lanes are empty of moving traffic.
- The light is soft and diffuse, with a broad shadow over the intersection.

Every pixel came from the Omniverse renderer at the pose the script asked for. The script never names Kit: it works
unchanged with any renderer that speaks the same protocol ([Rendering clients](/explanation/rendering-clients)).

## What you did

You started a core and attached one renderer, then made the API produce a file: client, camera, pose, tick and PNG,
with no Omniverse import in the script.

Leave the core and the container running for the next tutorial: [See labels and depth](/tutorials/labels-and-depth).
It uses the same session. To stop everything now, use the two stop commands at the end of [Drive a taxi and record
data](/tutorials/drive-and-record).
