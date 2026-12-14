---
title: How to install and start the simulator
kind: how-to
---

# How to install and start the simulator

Goal: a core (`tools/core/serve.mjs`) listening on `127.0.0.1:2000` with the city loaded, the Omniverse renderer attached
to it, and a Python client (`spatialtwin`) that can query both. For a first image after this, go to
[How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).

```mermaid
flowchart LR
  S["your script<br/>import spatialtwin"] -->|"API, 127.0.0.1:2000"| C["core (node)<br/>tools/core/serve.mjs<br/>simulates, draws nothing"]
  K["renderer (Docker)<br/>Isaac Sim 4.5 / Kit"] -->|"render protocol, same port"| C
  L["run_omniverse.py"] -->|"starts, then waits for render.hello"| C
  L -->|"docker run"| K
```

The core serves the API. The renderer connects to the core's port as a second client and attaches last, after Kit has opened
the stage. A script sees the difference only through `client.get_renderer_info()`, which reports `none` until a renderer has
attached. Without one the core answers the map, actors, traffic, signals, takes and building records; sensor calls fail with
`needs_renderer`.

## Before you start

| Need | Why |
|---|---|
| Linux x86-64, an NVIDIA GPU with at least 8 GiB free, Docker with the NVIDIA runtime | the renderer runs Isaac Sim 4.5 in a container |
| Node.js 20 or newer | the core is a Node process |
| Python 3.8 or newer | the `spatialtwin` package; `numpy` for `to_numpy()`, `instance_ids()`, `mask()`, the depth PNG and the drawing helpers |
| `out/usd/` and the image `valdrada-omniverse:4.5.0` | built once: [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer#_0-one-time-setup) (the USD export can be downloaded: [Get the prebuilt USD assets](/how-to/get-the-usd-assets)) |

## 1. Start the core and the renderer

```bash
git clone https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse.git && cd digital-twin-valdrada-nyc-omniverse
npm install
tools/usd/omniverse/run_omniverse.py            # prints the address your script uses
```

It ends with (the time varies):

```text
READY in 12:45. Use this address in your script (the only one):
    client = spatialtwin.Client("127.0.0.1", 2000)
```

`run_omniverse.py` starts the core (`node tools/core/serve.mjs --port 2000 --host 127.0.0.1 --start-lat 40.80955
--start-lon -73.95905 --seed 1 --idle-fps 0`), starts the renderer container, and exits 0 when the renderer has said hello to
the core. Both keep running in the background. The first start takes 9 to 13 minutes, nearly all of it Kit opening the
24-tile stage. The ordered steps, the log it prints, the exit-code-2 refusals, every flag and the whole-city mode
(`--stream`) are in [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer#_1-start-the-core-and-the-renderer).
Check with `tools/usd/omniverse/run_omniverse.py --status` (exit 0 when a renderer is attached); stop with
`tools/usd/omniverse/run_omniverse.py --stop`.

### Core only

Map queries, actor logic and CI need no GPU and no renderer:

```bash
npm install
node tools/core/serve.mjs --port 2000 --seed 1 --idle-fps 0
```

The log prints `world ready in <n> s` after about 10 s. `node tools/core/serve.mjs` flags: `--port`, `--host`,
`--start-lat`, `--start-lon`, `--time day|golden|dusk|night`, `--res WxH`, `--quality high|medium`,
`--pedestrians photoreal|procedural`, `--seed`, `--idle-fps`, `--verbose`, `--log FILE` (header of `tools/core/serve.mjs`;
the full list is in [Command lines and environment](/reference/cli-and-env)). The core reads the compiled tiles from
`data/tiles`, or from the folder named by the environment variable `VALDRADA_TILES`.

## 2. Install the Python client

`spatialtwin` is pure Python and is not on PyPI, so install it from the checkout:

```bash
pip install -e PythonAPI numpy
python -c "import spatialtwin; print(spatialtwin.__version__)"      # prints 0.3.0
```

To run one script without installing, let uv put the checkout's package on the path for that run:

```bash
export REPO=/path/to/checkout
uv run --with-editable "$REPO/PythonAPI" --with numpy python your_script.py
```

Since version 0.3.0 the package is `spatialtwin`. `import valdrada` still works and prints a `DeprecationWarning`;
[How to migrate to spatialtwin](/how-to/migrate-to-spatialtwin) has the rename and the upgrade steps.

## 3. Connect and wait for the renderer

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)        # the address run_omniverse.py printed
print(client.wait_for_renderer(timeout=900))          # blocks until a renderer has attached
print(client.get_server_info()["gpu"])
```

`wait_for_renderer` returns a `RendererInfo` that prints as:

```text
omniverse valdrada_omni 0.1.0 on NVIDIA GeForce RTX 3090 at 127.0.0.1:2000: serves rgb, semantic, instance, depth, labels, up to 3840x2160
```

`3840x2160` is the size the renderer announces; captures up to 8192 per axis are accepted, and a non-RGB side above 4096 is
tiled. Pass `name="omniverse"` to wait for that renderer, and `progress=print` to get a line at once and every 15 s while
waiting. If none attaches in time it raises `SpatialTwinError('needs_renderer', ...)` naming what to start for the address you
used. The GPU line must name a real GPU.

## 4. Check that the city is loaded

```python
world = client.get_world()
here = world.get_map().geolocation_to_location(40.80955, -73.95905)   # W 120th St & Amsterdam Ave
junctions = world.get_map().get_junctions(center=here, radius=60)
print(here, junctions[0] if junctions else "no junction loaded yet")
```

`get_world()` waits for the core's `server.status.ready` for up to 300 s. If the junction list is empty, the tiles around the
spectator have not loaded: call `world.wait_until_loaded()`.

![A loaded first frame: an elevated view of W 120th St and Amsterdam Ave with crosswalks, buildings, a white box truck and pedestrians](/img/howto/install-first-frame.jpg)

*`tutorial_frame.py` wrote this frame through the Python API against a headless core and the Omniverse renderer. It shows
that the tiles around the camera are loaded: the four zebra crossings and the white box truck are visible. Sky where
buildings should be means the tiles around the spectator have not loaded.*

## Expected timings

| Step | Time | Source |
|---|---|---|
| core: `world ready` in the log | about 10 s | `run_omniverse.py` messages |
| `run_omniverse.py` returns (renderer attached) | 9 to 13 min | [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer) |
| first frame after attach | 47 s to 3 min 6 s (three runs; Kit compiles materials), later frames about 0.2 s | the same page |

## When it fails

| Symptom | Cause | Fix |
|---|---|---|
| `ConnectionError: no Valdrada server on 127.0.0.1:2000` | nothing listens on that port, or the script uses another | start the core; `tools/usd/omniverse/run_omniverse.py --status` |
| `ERROR cannot listen on 127.0.0.1:2000` (core exits 2) | another process holds the port | use another `--port`, or stop the old server; [port and uv errors](/how-to/fix-port-and-uv-errors) |
| `needs_renderer: ... this server is the headless core ...` | the core is up, the renderer is not (yet) | `client.wait_for_renderer()`; start the renderer if it is not running |
| `needs_renderer` ... `no attached renderer serves any of ...` or `renderer 'omniverse' serves X but not Y` | the attached renderer does not announce that output | `client.get_renderer_info().outputs` |
| `get_world()` takes minutes | the core is still loading the city around the spectator | wait up to 300 s |
| `run_omniverse.py` exits 2 | a precondition failed (another Kit, busy GPU, port, missing exports) | its message names the fix; table in [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer) |
| the GPU line is missing or names no device | no GPU visible to the container | fix the driver or the NVIDIA runtime |
| the junction list is empty | tiles around the spectator have not loaded | `world.wait_until_loaded()` |

## Variations

- Another port: `run_omniverse.py --port N` (the core and the renderer use it), or `node tools/core/serve.mjs --port N`;
  pass the same port to `spatialtwin.Client`.
- A client on another machine: the API has no authentication and `run_omniverse.py` binds the core to `127.0.0.1`. Tunnel it
  with `ssh -N -L 2000:127.0.0.1:2000 user@host` instead of binding `--host 0.0.0.0`.
- Datasets or model tests: read [Licensing and data](/reference/licensing-and-data) first. The renderer draws the Rocketbox
  walkers (MIT); the CARLA pedestrian models carry Epic Games' MetaHuman terms, which forbid those uses.
- Another tile set for the core: set `VALDRADA_TILES`; see [Build the city from source](/how-to/build-from-source).
