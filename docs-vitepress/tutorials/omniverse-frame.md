---
title: Render a frame in Omniverse
kind: tutorial
---

# Render a frame in Omniverse

This is the smallest standalone path to a frame from the Omniverse renderer. You start one core and one Kit container,
run one script that asks for an rgb camera and a semantic camera at the same pose over W 120th St & Amsterdam Ave, and
open the two PNGs it writes. The last step stops everything, so nothing is left running.

If you want the three-lesson sequence that keeps one session alive from a first frame to a recorded dataset, start with
[Your first frame](/tutorials/first-frame) instead.

Use three terminals: the core in the first, Kit in the second, the script in the third.

## 1. Check what you have

In the first terminal, at the top of the checkout:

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

The three files are the USD export; [Export the city to USD](/how-to/export-usd) builds them, and [Install and start
the simulator](/how-to/install-and-start) covers the image and the toolchain. The block with Kit held about 24 GB
resident on the test machine, so give it 32 GB.

## 2. Start the core on port 2030

The core simulates the city and answers the Python API. It draws nothing.

```bash
env -u DISPLAY node "$REPO/tools/core/serve.mjs" --port 2030 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

The city's layers compile, then the core prints its readiness. The tail is:

```text
[core-api] world: 17 tiles round (1024.1, -2939.4) in 6.1 s; 23 vehicle kinds, 86 walker variants
[api] Valdrada API 0.1.0 ready (host connected)
[core-api] ready: bridge.js API 0.1.0 on the headless core (seed 1, day, 1280x720)
[core-api] world ready in 8.0 s
```

Leave it running. Port 2030 avoids the default 2000 and the checks' 2012; if it is taken, see [Fix port and uv
errors](/how-to/fix-port-and-uv-errors).

## 3. Start the renderer

In the second terminal, export `REPO` again and start the Kit container named `tutb`, pointed at port 2030:

```bash
export REPO=/path/to/valdrada
docker run -d --name tutb --network host --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$REPO":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py \
  --host 127.0.0.1 --port 2030
```

```text
4eb022c29b12bd36c586562318b007485a86c006d51eca588dcd93a352452223
```

Follow its log with `docker logs -f tutb` and wait for the last line:

```text
[m0] renderer   : ready, attaching to 127.0.0.1:2030 (outputs rgb, depth, semantic)
```

A cold cache spends minutes opening `out/usd/scene.usda`: from `docker run` to that line took 9 minutes 12 seconds in
this run, 526.8 s of it opening the stage. Repeated `loader reports` lines are progress, not a hang. While it loads,
`nvidia-smi` lists an `/opt/isaac/bin/python` process holding several GiB of GPU memory (9.6 GiB in this run); the GPU
may sit idle while the stage is parsed. Run one Kit process at a time; [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes)
covers a stalled one.

The core terminal prints its side of the connection:

```text
[core-api] renderer #1: omniverse valdrada_omni 0.1.0 (rgb, depth, semantic; tier high)
```

## 4. Run the script

In the third terminal, from `/tmp` (`uv` aborts inside this checkout because an ancestor `.venv` symlink is
unreadable):

```bash
export REPO=/path/to/valdrada
cd /tmp
uv run --no-config --no-project --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_frame.py" --port 2030
```

It connects, spawns one rgb camera and one semantic camera at the same pose, ticks until both planes of the same frame
arrive, and writes two PNGs:

```text
connected  : core 0.1.0 / client 0.1.0; renderers ['omniverse']
loaded     : True around junction 1022_-2910 at (1011.7, 2910.3, 3.4)
cameras    : rgb=102 semantic=103 at one pose (1280x720, fov 75)
tick 1     : frame 2; rgb frame 2, semantic frame 2
classes    : building 46.6%, road 19.8%, sidewalk 13.0%, vegetation 9.6%, road_marking 5.1%
wrote      : /media/ubuntu_data/self-project/valdrada/out/tutorial-frame/rgb.png (1280x720)
wrote      : /media/ubuntu_data/self-project/valdrada/out/tutorial-frame/semantic.png (1280x720)
done       : frame 2 in 25.3 s
```

The first tick is the slow one: Kit creates the render product and reads back its first planes. The actor ids, frame
number and class shares depend on your checkout; the shape of the output is the same.

## 5. Look at the two images

Open `out/tutorial-frame/rgb.png` and `semantic.png` side by side.

`rgb.png` is an oblique aerial view 18 m up, looking along Amsterdam Avenue: black asphalt with four continental
crosswalks, a stop bar, a left-turn arrow and the word `ONLY` in the near lane; a double-yellow centre line; brick and
beige mid-rise blocks; street trees along both curbs; a white box truck past the junction and two pedestrians in red
near the trees.

`semantic.png` is the same frame with one class colour per pixel: dark grey `building` (46.6 %), muted purple `road`
(19.8 %), magenta `sidewalk` (13.0 %), olive `vegetation` (9.6 %) and white `road_marking` (5.1 %), with `sky` only at
the top edge and navy vehicle bodies. There are no large black unlabelled regions: the ground classes the renderer
released were filled by the core from the simulation's surface ([Choose where ground classes come
from](/how-to/choose-ground-class-source)). The palette is in [Semantic classes](/reference/semantic-classes).

## 6. Stop what you started

Stop the renderer first, then the core:

```bash
docker rm -f tutb
```

```text
tutb
```

The core terminal prints `[core-api] renderer #1 (omniverse) detached`, then stops when you press `Ctrl-C`.

## What you did

You started a core, made Kit its renderer, and captured an rgb frame and its semantic plane from one script that
imports only `valdrada`. Both PNGs are in `out/tutorial-frame/`, and the session is closed.

For the renderer's flags and lifecycle, read [How to run the Omniverse renderer](/how-to/run-omniverse-renderer); for
the design and its current limits, [Why the Omniverse backend is built this
way](/explanation/omniverse-design) and [Omniverse status and open risks](/explanation/omniverse-status-and-risks).
