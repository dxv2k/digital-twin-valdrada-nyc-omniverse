---
title: Your first frame
kind: tutorial
---

# Your first frame

You will start the simulation core and the headless Omniverse renderer with one command, then run one short Python
script that asks for an rgb camera over W 120th St & Amsterdam Ave and saves the frame it returns. At the end you open
`rgb.png` and see the intersection.

The script imports `spatialtwin` and nothing else: the camera, the pose and the file all come from the Python API. The
renderer is started once, here, and the next two tutorials use the same session.

## What runs where

```mermaid
flowchart LR
  S["<b>your script</b><br/>import spatialtwin"]
  C["<b>core</b> (node)<br/>simulates, draws nothing"]
  K["<b>renderer</b> (Docker: Isaac Sim 4.5)<br/>draws"]
  S -- "Valdrada API · 127.0.0.1:2000" --> C
  K -- "valdrada.render/0 · the same port" --> C
```

Three processes and one port. The launcher in step 2 starts the core and the renderer; the script in step 3 is the
third process. The script never talks to Omniverse: it asks the core for a camera and the core has the renderer draw
it. The renderer attaches last, after Kit has opened the city, which is why step 2 takes minutes and step 3 takes
seconds.

## 1. Check what you have

In a terminal, at the top of the checkout:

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

The three files are the USD export (see [Export the city to USD](/how-to/export-usd)); the image is the renderer's
toolchain. This tutorial needs an NVIDIA GPU, the Docker NVIDIA runtime, and about 32 GB of RAM. [Install and start the
simulator](/how-to/install-and-start) covers missing pieces. The launcher in the next step checks all of it again and
tells you what is missing, so this step is only a quick look.

## 2. Start the core and the renderer

One command, in the same terminal. It starts the core on port 2000 (the API's default; `--port N` for another), starts the Kit container, shows Kit's progress and
returns when the renderer has attached:

```bash
tools/usd/omniverse/run_omniverse.py
```

Real output, trimmed:

```text
core: starting on 127.0.0.1:2000 (the world takes about 10 s)
[0:09] core: ready on 127.0.0.1:2000 (log /tmp/valdrada-omniverse/core-2000.log)
renderer: starting container valdrada-omni-renderer (shader cache warm)
[0:20] SimulationApp ready in 9.8 s
[0:21] stage      : opening /workspace/valdrada/out/usd/scene.usda (0.0 MB)
[0:39] stage      : parsed in 19.0 s; waiting for file loads
[1:12] still starting (Kit is loading the stage; no news is normal): …
[9:16] stage      : open after 535.7 s (loader waited at least 5 s, 2 quiet updates; 516.7 s)
[9:21] semantic   : releasing roof_structure labels (314 prims, 90,406 instances) to fit the 65,533-uid table
[9:30] renderer   : ready, attaching to 127.0.0.1:2000 (outputs rgb, semantic, instance, depth, labels)
renderer: omniverse valdrada_omni 0.1.0; outputs rgb, semantic, instance, depth, labels; max image 3840x2160; GPU NVIDIA GeForce RTX 3090; tier high

READY in 9:31. Use this address in your script (the only one):
    client = spatialtwin.Client("127.0.0.1", 2000)
```

Kit opens `out/usd/scene.usda` and waits for its textures. Most of the wait is the stage: on a cold shader cache opening
it takes 9 to 12 minutes and the whole command 10 to 13 (`READY in 9:31` above; 9:36 and 12:45 in two other runs). The silent stretch in the
middle is normal (`still starting … no news is normal`); do not restart it. The command exits 0 and leaves the core and the
container running in the background. If it exits 2 or 1 it says why; the table at the end of this page has the usual
causes. `tools/usd/omniverse/run_omniverse.py --status` shows what is running at any time.

Kit also prints warnings (`omni.isaac.dynamic_control is deprecated`, USD skeleton warnings) into `docker logs
valdrada-omni-renderer`; they are noise. Only one Kit runs at a time. For the flags and the lifecycle in more detail, see
[Run the Omniverse renderer](/how-to/run-omniverse-renderer); [Render a frame in Omniverse](/tutorials/omniverse-frame)
is a standalone variant that captures rgb and semantic and stops the session.

## 3. Run the script

In the same terminal. `--with-editable` puts the `spatialtwin` package from your checkout on the path for this run (the same
line runs a script of your own, see below):

```bash
export REPO=/path/to/valdrada
uv run --with-editable "$REPO/PythonAPI" --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_first_frame.py"
```

The script connects, waits for the renderer (it has attached already), moves the spectator over the junction, spawns one rgb
camera at the same pose, ticks until that camera delivers a frame, waits for the tiles round it and writes
`out/tutorial-first-frame/rgb.png`:

```text
connected  : core 0.1.0; renderer omniverse (rgb, semantic, instance, depth, labels)
loaded     : True around junction 1022_-2910
frame      : 4; 1280x720
wrote      : /path/to/valdrada/out/tutorial-first-frame/rgb.png
done       : in 11.4 s
```

The very first capture of a fresh renderer is the slow one: Kit compiles its materials, creates a render product and reads
back its first planes. In the recorded session that cost 47 s (it was the quickstart's first tick; an earlier session took
3 minutes), so the 11.4 s above, run right after it, are the cost of a warm renderer. The script ticks before it waits for
the tiles on purpose: a renderer that has not captured yet can report itself busy, and waiting first would sit out the whole
timeout. Do not stop the script while it waits.

Your own scripts start with the same two lines the launcher's banner prints, after the import; the second one is what makes
a script safe to start before the renderer is up. Run such a script with the same `uv run --with-editable` line as above:

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
client.wait_for_renderer()     # blocks until Kit has attached; client.get_renderer_info() says what it serves
```

[`PythonAPI/examples/omniverse_quickstart.py`](https://github.com/mkturkcan/valdrada/blob/main/PythonAPI/examples/omniverse_quickstart.py)
is a commented 40-line script that does this and saves an rgb, a depth and a semantic frame.

## 4. Look at the frame

Open `out/tutorial-first-frame/rgb.png` (1280 × 720). This is the frame from the run above:

- An oblique aerial view, 18 m up and about 42 m south-west of the junction, looking north-east along Amsterdam Avenue.
- The near lane carries a white left-turn arrow and the word `ONLY`; a double yellow centre line runs up the avenue,
  with continental crosswalks across all four legs and a stop bar before the near one.
- Mid-rise brick, beige and mauve blocks line the avenue; street trees run along both curbs; the sky is a small grey-blue
  patch at the top between the buildings.
- Two pedestrians walk on the near-left sidewalk, one in a red top; the near lanes are empty of moving traffic.
- The light is soft and diffuse, with a broad shadow over the intersection.

Every pixel came from the Omniverse renderer at the pose the script asked for. The script never names Kit: it works
unchanged with any renderer that speaks the same protocol ([Rendering clients](/explanation/rendering-clients)).

## Expected timings

| Step | Time |
| --- | --- |
| Core ready | about 10 s |
| Kit attached (the launcher returns) | 10 to 13 min |
| Script, first frame | 11 s on a warm renderer; the renderer's first capture, once, costs 47 s to 3 min on top (Kit compiles its materials) |
| Later frames | about 0.2 s each |
| `--stop` | up to 20 s |

## If it does not work

| Symptom | Cause | Fix |
| --- | --- | --- |
| the launcher exits 2: `another Kit / Isaac Sim is running` | one Kit at a time | stop the one it names (`docker rm -f <name>`) |
| the launcher exits 2: `the GPU is busy` | under 8 GiB of GPU memory free | stop what `nvidia-smi` shows, or `--force` |
| the launcher exits 2: `port 2000 is taken` | another process holds it | `--port 2021` here, and `--port 2021` on each tutorial script |
| the launcher exits 2: `missing exports` | `out/usd/…` is not built | [Export the city to USD](/how-to/export-usd) |
| the launcher exits 1 and prints a cause | the container died before it attached | the cause line names the fix; [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) |
| the script raises `needs_renderer` … `No renderer is attached` | the script ran before Kit attached | wait for the launcher to return, or put `client.wait_for_renderer()` first |
| the script raises `no Valdrada server on 127.0.0.1:2000` | nothing runs on that port | `run_omniverse.py --status` |
| your own script raises `ModuleNotFoundError: No module named 'spatialtwin'` | the package is not on that Python's path | run it with `uv run --with-editable "$REPO/PythonAPI" --with numpy python your_script.py`, or `pip install -e PythonAPI` once |

## What you did

You started a core and attached one renderer with one command, then made the API produce a file: client, camera, pose,
tick and PNG, with no Omniverse import in the script.

Leave the core and the container running for the next tutorial: [See labels and depth](/tutorials/labels-and-depth).
It uses the same session. To stop everything now: `tools/usd/omniverse/run_omniverse.py --stop`.
