---
title: How to run the Omniverse renderer
kind: how-to
---

# How to run the Omniverse renderer

Goal: the ordinary Valdrada Python API returns real RGB, depth and semantic frames from Omniverse. One command starts
everything; your script uses one address. The renderer draws the live vehicles and walkers from the core's state; it
does not replay the recorded take.

## What runs where

```mermaid
flowchart LR
  S["<b>your script</b><br/>import spatialtwin<br/>(Python API)"]
  C["<b>core</b> (node)<br/>simulates the city<br/>draws nothing"]
  K["<b>renderer</b> (Docker: Isaac Sim 4.5 / Kit)<br/>draws the frames"]
  S -- "Valdrada API · 127.0.0.1:2000" --> C
  K -- "valdrada.render/0 · the same port" --> C
```

*Three processes, one TCP port.* The core listens on one port (default 2000). Your script and the renderer are both
clients of that port: the script asks for a camera, the core hands the renderer the camera's pose and the live actors,
the renderer sends the pixels back. **Your script never talks to Omniverse, and the renderer never needs its own
port.** The renderer attaches last: Kit opens the whole city stage first, so for the first minutes the core is up and
`sensor.listen` has nobody to answer it.

## The path

Run steps 1 and 5 from the repository root. A script needs `numpy` only for the depth PNG, and `spatialtwin` on its path
(step 4 shows how).

1. **Start the core and the renderer with one command.**

   ```bash
   tools/usd/omniverse/run_omniverse.py            # --port N for another port; --status / --stop later
   ```

   It starts the core, starts the container, follows Kit's start-up (`[mm:ss] stage : open after …`) and exits 0 when
   the core lists the renderer. It prints the address:

   ```text
   [0:10] core: ready on 127.0.0.1:2000 (log /tmp/valdrada-omniverse/core-2000.log)
   renderer: starting container valdrada-omni-renderer (shader cache warm)
   [0:22] SimulationApp ready in 10.7 s
   [0:22] stage      : opening /workspace/valdrada/out/usd/scene.usda (0.0 MB)
   [1:12] still starting (Kit is loading the stage; no news is normal): …
   …
   [12:25] stage      : open after 723.1 s (…)
   [12:43] renderer   : ready, attaching to 127.0.0.1:2000 (outputs rgb, semantic, instance, depth, labels)
   renderer: omniverse valdrada_omni 0.1.0; outputs rgb, …; max image 3840x2160; GPU NVIDIA GeForce RTX 3090; tier high

   READY in 12:45. Use this address in your script (the only one):
       client = spatialtwin.Client("127.0.0.1", 2000)
   ```

   The command returns and leaves both processes running in the background. Run it again any time: while they run
   it just prints the address.

2. **Connect and wait for the renderer.** The first two lines of every script:

   ```python
   import spatialtwin

   client = spatialtwin.Client("127.0.0.1", 2000)
   print(client.wait_for_renderer(timeout=900))   # omniverse valdrada_omni 0.1.0 on <GPU> at 127.0.0.1:2000: serves rgb, semantic, instance, depth, labels, up to 3840x2160
   ```

   After step 1 this returns at once. In a script that starts before the renderer is up (a notebook, a CI job) it blocks
   until Kit attaches, or raises `SpatialTwinError('needs_renderer', …)` that says what to start. `client.get_renderer_info()`
   never waits and returns `name` (`omniverse`, `unreal` or `none`), `gpu`, `outputs` and `max_size`.

3. **Spawn a camera and tick.** [`PythonAPI/examples/omniverse_quickstart.py`](https://github.com/mkturkcan/valdrada/blob/main/PythonAPI/examples/omniverse_quickstart.py)
   is the whole thing in about 40 commented lines: it spawns three cameras at one pose and ticks once.

4. **Run it.** `$REPO` is your checkout. `--with-editable` puts the `spatialtwin` package on the path for this run, so the
   same line also runs a script of your own (one that starts with `import spatialtwin`); `pip install -e PythonAPI` once
   does the same for plain `python`:

   ```bash
   export REPO=/path/to/valdrada
   uv run --with-editable "$REPO/PythonAPI" --with numpy python "$REPO/PythonAPI/examples/omniverse_quickstart.py" --port 2000
   ```

   The first frame takes 47 s to 3 minutes (Kit compiles its materials on its first capture), the next ones about 0.2 s. It writes `rgb.png`, `depth.png` (16-bit millimetres) and `semantic.png` (class colours) to `_out/omniverse/`. Swap
   the blueprint for another `sensor.camera.*`; the sensor details are in
   [Capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).

5. **Stop everything.**

   ```bash
   tools/usd/omniverse/run_omniverse.py --stop
   ```

   It stops the container (Kit gets 20 s) and the core it started; a core you started yourself is left alone.

![The same intersection as an RGB render above and its semantic segmentation below, with a colour legend](/img/howto/hb-render-rgb-semantic.jpg)

*One pose, two planes, captured through the Python API from the headless renderer. The semantic is a class-colour image,
not a shaded render — building grey, road purple, sidewalk magenta, vegetation olive, sky blue, road markings white. The
geometry must line up with the RGB: compare the crosswalk, the `ONLY` arrow and the traffic lights. The blue-violet
strips are `gutter`, added by the core's ground fill.*

## Before you start

- The image `valdrada-omniverse:4.5.0`, built once (see [Open the city in the Omniverse GUI](/how-to/open-in-omniverse-gui)).
- Exports from [Export the city to USD](/how-to/export-usd): `out/usd/scene.usda`, `out/usd/vehicles/vehicles.json` and
  `out/usd/walkers/manifest.json` (`--no-actors` needs only the scene).
- Docker with the NVIDIA runtime, `node` 20 or newer, and about 8 GiB of free GPU memory.
- One Kit process at a time on the machine: two or three make it unusable. The launcher checks.
- Starting the container accepts NVIDIA's Omniverse licence agreement for you (`OMNI_KIT_ACCEPT_EULA=YES`).

## Expected timings

| Phase | Time |
| --- | --- |
| Core ready (`world ready`) | about 10 s |
| Kit `SimulationApp` ready | 11 to 12 s |
| Stage parsed | 17 to 20 s |
| Stage open (the city's USD; the silent phase) | 9 to 12 min (`stage open after 536 s`, `539 s`, `579 s` and `723 s` in four recorded runs) |
| Warm-up render, then `renderer: ready` | 10 to 15 s |
| **Command to the renderer attached** | **10 to 13 min** (`READY in 9:31`, `9:36` and `12:45` in the three runs recorded for this page) |
| First frame after that (Kit compiles its materials on the first capture) | once: 47 s to 3 min (59 s for the whole quickstart in the last run, 3:06 in an earlier one); then 8 to 12 s per script run and about 0.2 s per frame |
| `--stop` | up to 20 s, plus the log copy |

The stage open dominates and does not shrink much with a warm shader cache (the run above used an existing cache volume);
a new cache volume adds shader compilation on top, see [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes).

The default `--timeout` of the launcher is 30 minutes; the script's `wait_for_renderer(timeout=900)` is 15 minutes, and
`wait_for_renderer(progress=print)` prints a line at once and every 15 s while it waits.
Raise either if the machine is slower. Do not restart Kit while it is silent during the stage open: that is the long
phase, and a restart loses it.

![Startup sequence in three lanes: Node core, Isaac Sim container and Python API, ending in render.hello and the first capture](/diagrams/howto-hb-renderer-startup.svg)

*What the two background processes do before the first frame. The container opens the full stage first — `SimulationApp`
12.0 s, parse 17.5 s, `stage open after 579.0 s` — then fits the semantic table, applies the look and warms a render
product (`warm-up step 13423 ms`) before `render.hello`. Timings are `out/spikes/m0/renderer.log` on a cold cache; the last
line is the one to wait for.*

## The launcher says no

`run_omniverse.py` exits **2** with the fix before it starts anything when:

| Message starts | Cause | Fix |
| --- | --- | --- |
| `another Kit / Isaac Sim is running` | one Kit at a time; the message names the container or pid | stop it (`docker rm -f <name>`) or wait for it |
| `the GPU is busy: … MiB free` | less than 8 GiB free; the message lists the compute processes | stop them, or `--force` to try anyway |
| `port 2000 is taken by …` | something else holds the port | `--port 2010` (and use that port in the script) |
| `a Valdrada core already listens on …` | a core you started by hand is on the port | `--attach` starts only the renderer against it |
| `missing exports: …` | `out/usd/…` is not built | [Export the city to USD](/how-to/export-usd), or `--no-actors` |
| `the image valdrada-omniverse:4.5.0 does not exist` | the image was never built | the `docker compose … build` line in the message |
| `… is stale … could not be removed` | a killed Kit left `/dev/shm/sem.carbonite-sharedmemory` | `sudo rm -f /dev/shm/sem.carbonite-sharedmemory` (the launcher removes it itself when it can) |

Exit **1** means it started but got no renderer: the container died (the cause and the last 15 log lines are printed) or
`--timeout` ran out (the processes keep running; run the command again to keep waiting).

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `needs_renderer: … sensor data needs a renderer client; this server is the headless core …` followed by `No renderer is attached to the core at 127.0.0.1:2000` | the core is up, the renderer is not (yet); the address is the one of the connection that failed | `run_omniverse.py --status`; if the container is `running`, wait: `client.wait_for_renderer()` blocks until it attaches |
| `needs_renderer` … `no attached renderer serves any of instance, labels (attached renderers serve depth, rgb, semantic)` | a renderer is attached but serves none of the planes this sensor needs | `client.get_renderer_info().outputs`; use a plane it serves (see below) |
| `needs_renderer` … `renderer 'omniverse' serves depth, rgb, semantic but not instance, labels` | the renderer answered the capture of a group that mixed this sensor with others, but cannot draw this sensor's planes | the same: `client.get_renderer_info().outputs` |
| `ConnectionError: no Valdrada server on 127.0.0.1:2000` | the core is not running, or your script uses another port | `run_omniverse.py --status`; use the port the launcher printed |
| `wait_for_renderer` times out | Kit is still opening the stage (cold cache), or the container died | `docker logs -f valdrada-omni-renderer`; on a cold cache raise `timeout=` |
| the launcher prints `still starting … no news is normal` | Kit is opening the stage (the long, silent phase) | wait; [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) if it passes the timings above |
| the container exits at once | missing scene or exports, root-user guard, or a full GPU | the launcher prints the matching cause; the full list is [Fix Kit hangs or crashes](/how-to/fix-kit-hangs-or-crashes) |
| `world.tick()` takes minutes the first time | Kit compiles its materials and builds the render product on the first capture | normal, 47 s to 3 min once; set `client.set_timeout(900)` (the default 120 s can expire); later ticks take ~0.2 s |
| `world.wait_until_loaded()` returns `loaded: False` after its whole timeout | a renderer build that reports itself busy (`pending 1 (compiling 1)` in its log) until its first capture is done | tick once first, then `wait_until_loaded` (the scripts here do; it then returns in 0.1 s) |
| Ctrl-C on the launcher | the launcher stops following; nothing is stopped | `--status`, then `--stop` |

## Know what is served

`client.get_renderer_info().outputs` is the truth for the renderer that is attached: `rgb`, `depth` and `semantic` since
M0, `instance` and `labels` (the instance and bounding-box cameras) once the renderer announces them in its hello. A camera
that needs a plane that is not listed answers `needs_renderer` naming the plane, and `albedo`/`normal` are refused.
[Omniverse status and risks](/explanation/omniverse-status-and-risks) lists what each milestone adds. The Unreal renderer
attaches to the same port and the same script runs unchanged; see [Rendering clients](/explanation/rendering-clients).

## Adapt the run

Flags of the launcher: `--port N`, `--scene PATH` (a stage inside the repository), `--no-actors` (M0 behaviour: no pools, no
Fabric writes), `--attach` (renderer only, against a core that is already running), `--timeout S`, `--force`. Everything
after `--` goes to `kit_host.py`:

- Vehicles without walkers: `-- --no-walkers`.
- Fallback pose writer if Fabric is suspect: `-- --writer usd`.
- Cheaper captures: `-- --subframes 1` (the M1 vehicle run used 1); the default is 2.
- Hide actors outside the capture camera: culling is on; `-- --cull-distance D` also drops vehicles farther than `D`
  metres, which is only honest when the camera cannot resolve them.
- Ground classes from the core or the renderer: [Choose where ground classes come
  from](/how-to/choose-ground-class-source).

::: warning `--aa` and `--dlss` have no effect in this build
`kit_host.py` applies the flags, then `scene.setup_look()` writes `/rtx/post/aa/op = 0` and
`/rtx/post/dlss/execMode = 0` unconditionally. Every run renders with AA and DLSS off; `--subframes` is the capture
knob that still takes effect.
:::

## Without the launcher

The launcher runs exactly these two commands; use them when you need different Docker flags. The core, in one terminal:

```bash
env -u DISPLAY node tools/core/serve.mjs --port 2000 --host 127.0.0.1 \
    --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0
```

Wait for `[core-api] world ready in … s`. Then the renderer, from the repository root (host network, because the core
listens on `127.0.0.1`; `docker compose -f tools/usd/omniverse/docker/docker-compose.yml up renderer` is the compose
form, `VALDADA_CORE_PORT=2012` for another port):

```bash
docker run -d --name valdrada-omni-renderer --network host --runtime nvidia --ipc host --shm-size 8g \
  -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
  -v "$PWD":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \
  --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
  /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py \
  --host 127.0.0.1 --port 2000
```

`docker logs -f valdrada-omni-renderer` passes through these lines in order; the last one is the one to wait for:

```text
[m0] starting SimulationApp (headless 1280x720, create_new_stage=False, …)
[m0] SimulationApp ready in … s
[m0] stage      : opening /workspace/valdrada/out/usd/scene.usda (… MB)
[m0] stage      : open after … s (loader waited at least 5 s, …)
[m0] semantic   : releasing roof_structure labels (…) to fit the 65,533-uid table
[m0] ground     : released grass …, road …, sidewalk …, terrain … on … ground prims …
[m0] look       : sun=… sky=… aa=0 dlss=0 tonemap=6
[m0] capture    : warm-up step … ms
[m0] renderer   : ready, attaching to 127.0.0.1:2000 (outputs rgb, depth, semantic)
```

On the core side the attach appears as `renderer #<id>: omniverse … (rgb, depth, semantic; tier high)`. Stop with
`docker stop valdrada-omni-renderer` (`kit_host.py` answers waiting captures with `renderer_exiting`, gives Kit 15 s and
then exits hard; `docker rm -f` if it survives) and `Ctrl-C` in the core's terminal.
