---
title: Render a frame in Omniverse
kind: tutorial
---

# Render a frame in Omniverse

This is the smallest standalone path to a frame from the Omniverse renderer. You start the core and the Kit container with
one command, run one script that asks for an rgb camera and a semantic camera at the same pose over W 120th St & Amsterdam
Ave, and open the two PNGs it writes. The last step stops everything, so nothing is left running.

If you want the three-lesson sequence that keeps one session alive from a first frame to a recorded dataset, start with
[Your first frame](/tutorials/first-frame) instead. It uses the same launcher.

```mermaid
flowchart LR
  S["<b>your script</b><br/>import spatialtwin"]
  C["<b>core</b> (node)<br/>simulates, draws nothing"]
  K["<b>renderer</b> (Docker: Isaac Sim 4.5)<br/>draws"]
  S -- "Valdrada API · 127.0.0.1:2000" --> C
  K -- "valdrada.render/0 · the same port" --> C
```

Three processes, one port. One terminal is enough: the launcher starts the core and the renderer in the background and
returns; the script is the third process.

## 1. Check what you have

At the top of the checkout:

```bash
cd /path/to/valdrada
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
resident on the test machine, so give it 32 GB. The launcher in the next step checks all of this again.

## 2. Start the core and the renderer

```bash
tools/usd/omniverse/run_omniverse.py
```

It starts the core on port 2000, starts the Kit container, shows Kit's progress and returns when the renderer has
attached, with `READY in …` and the address to use. The stage open dominates: 9 to 12 minutes, and the whole command 10 to 13
(see the timings in [How to run the Omniverse renderer](/how-to/run-omniverse-renderer)). Repeated silent stretches are
progress, not a hang. If it exits 2 or 1 it says why; [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) and the
tables in the how-to cover the causes. For another port, add `--port N` here and to the script.

## 3. Run the script

From `/tmp` (`uv` aborts inside this checkout because an ancestor `.venv` symlink is unreadable):

```bash
export REPO=/path/to/valdrada
cd /tmp
uv run --no-config --no-project --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_frame.py"
```

It connects, waits for the renderer (which has attached already), spawns one rgb camera and one semantic camera at the
same pose, ticks until both planes of the same frame arrive, and writes two PNGs:

```text
connected  : core 0.1.0 / client 0.3.0; renderers ['omniverse']
loaded     : True around junction 1022_-2910 at (1011.7, 2910.3, 3.4)
cameras    : rgb=104 semantic=105 at one pose (1280x720, fov 75)
tick 1     : frame 5; rgb frame 5, semantic frame 5
classes    : building 46.6%, road 19.7%, sidewalk 13.0%, vegetation 9.6%, road_marking 5.1%
wrote      : /media/ubuntu_data/self-project/valdrada/out/tutorial-frame/rgb.png (1280x720)
wrote      : /media/ubuntu_data/self-project/valdrada/out/tutorial-frame/semantic.png (1280x720)
done       : frame 5 in 8.9 s
```

The first tick is the slow one: Kit compiles its materials, creates the render product and reads back its first planes
(once: 47 s to 3 minutes; the 8.9 s above were measured on a renderer that had already made its first capture). The actor ids, frame number and class shares depend on your checkout; the shape of the output is
the same.

## 4. Look at the two images


Open `out/tutorial-frame/rgb.png` and `semantic.png` side by side.

`rgb.png` is an oblique aerial view 18 m up, looking along Amsterdam Avenue: black asphalt with four continental
crosswalks, a stop bar, a left-turn arrow and the word `ONLY` in the near lane; a double-yellow centre line; brick and
beige mid-rise blocks; street trees along both curbs; a white box truck past the junction and two pedestrians in red
near the trees.

`semantic.png` is the same frame with one class colour per pixel: dark grey `building` (46.6 %), muted purple `road`
(19.7 %), magenta `sidewalk` (13.0 %), olive `vegetation` (9.6 %) and white `road_marking` (5.1 %), with `sky` only at
the top edge and navy vehicle bodies. There are no large black unlabelled regions: the ground classes the renderer
released were filled by the core from the simulation's surface ([Choose where ground classes come
from](/how-to/choose-ground-class-source)). The palette is in [Semantic classes](/reference/semantic-classes).

## 5. Stop what you started

```bash
tools/usd/omniverse/run_omniverse.py --stop
```

It stops the container first (Kit gets up to 20 s, and its log is kept in `/tmp/valdrada-omniverse/renderer.log`), then the
core.

## What you did

You started a core and made Kit its renderer with one command, and captured an rgb frame and its semantic plane from one script that
imports only `spatialtwin`. Both PNGs are in `out/tutorial-frame/`, and the session is closed.

For the renderer's flags and lifecycle, read [How to run the Omniverse renderer](/how-to/run-omniverse-renderer); for
the design and its current limits, [Why the Omniverse backend is built this
way](/explanation/omniverse-design) and [Omniverse status and open risks](/explanation/omniverse-status-and-risks).
