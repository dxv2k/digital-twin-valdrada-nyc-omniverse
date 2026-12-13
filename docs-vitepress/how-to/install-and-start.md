---
title: How to install and start the simulator
kind: how-to
---

# How to install and start the simulator

Goal: a server listening on `127.0.0.1:2000` with the city loaded and a renderer attached, and a Python client that can
query it. This page gets you there on Windows from the release and on Linux from a source checkout. For a first image
after this, go to [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).

## What runs where

There is one port, and the Python client uses it. What stands behind it depends on the platform:

```mermaid
flowchart LR
  S["<b>your script</b><br/>import spatialtwin"]
  subgraph Linux["Linux checkout: three processes"]
    C["<b>core</b> (node)<br/>simulates, draws nothing"]
    K["<b>renderer</b><br/>Omniverse (Docker) or Unreal"]
  end
  W["<b>Windows release</b><br/>Valdrada.exe: core and renderer in one process"]
  S -- "Valdrada API · 127.0.0.1:2000" --> C
  K -- "valdrada.render/0 · the same port" --> C
  S -. "same API, same port" .-> W
```

On Linux the *core* simulates and the *renderer* draws; the renderer is a second client of the core's port, and it
attaches last. On Windows both live in `Valdrada.exe`, so there is nothing to wait for. A script cannot tell the two
apart except through `client.get_renderer_info()`, which reports the Windows server's own renderer as `builtin`.

## The path

1. **Start the server.** Windows release, or on Linux one command for the core plus the Omniverse renderer (below).
2. **Install the Python client.** `pip install -e PythonAPI numpy`.
3. **Connect and wait for the renderer.** `client.wait_for_renderer()`.
4. **Check the city is loaded.** The GPU line and the junction list.
5. **Ask for a frame.** [`omniverse_quickstart.py`](https://github.com/mkturkcan/valdrada/blob/main/PythonAPI/examples/omniverse_quickstart.py)
   or [Your first Omniverse frame](/tutorials/first-frame).

## 1. Start the server

### Linux: core and Omniverse renderer (one command)

```bash
git clone https://github.com/mkturkcan/valdrada.git && cd valdrada
tools/usd/omniverse/run_omniverse.py            # prints the one address your script uses
```

Before the first run, build the USD export (about 15 minutes) and the renderer image `valdrada-omniverse:4.5.0` (about
13 minutes, 17.8 GB); the commands are in step 0 of [Connect Python to the Omniverse
renderer](/how-to/run-omniverse-renderer#_0-one-time-setup). The launcher needs Docker with the NVIDIA runtime, the image
and the exports, checks them and says what is missing. The first start takes 9 to 13 minutes (Kit opens the 24-tile stage).
The full path, with every flag, is in that page, including the opt-in whole-city mode (`--stream`); stop it with `tools/usd/omniverse/run_omniverse.py --stop`.

### Windows release

Download the four 0.7.1 archives from the releases page and extract all of them into the same parent folder. Each
holds the folder `Valdrada_0.7.1_win64`; the tiles archive adds `Content/tiles/`, and the two terrain archives add
optional measured ground.

```bat
cd Valdrada_0.7.1_win64
Valdrada.exe --port 2000 --res 1280x720 --time day --pedestrians procedural
```

`StartServer.bat` runs the same server with no arguments and opens a window. `StartServer_Headless.bat` starts it
without one. The first start takes a minute or two to compile shaders; the log ends in
`world ready in … s (api 0.1.0)`.

### Linux: the Electron server from a checkout

The release has no Linux executable. The same Electron server runs from a checkout with the release's `Content/`
downloaded from the dataset.

```bash
(cd server && npm install)
ls server/node_modules/electron/dist/electron    # if missing:
# (cd server && node node_modules/electron/install.js)
pip install -U "huggingface_hub>=1.0"
hf download mehmetkeremturkcan/valdrada --repo-type dataset --revision v0.7.1 \
    --include "Content/*" --local-dir .
cd server
env -u ELECTRON_RUN_AS_NODE npx electron . --content ../Content
```

`env -u ELECTRON_RUN_AS_NODE` matters when your shell or editor exports that variable: Electron then behaves as Node
and exits immediately. On a server without a display add Chromium's headless platform and the Vulkan backend; the GPU
still renders:

```bash
cd server
nohup env -u ELECTRON_RUN_AS_NODE npx electron . --content ../Content --headless \
    --ozone-platform=headless --use-angle=vulkan --enable-features=Vulkan \
    --port 2000 --res 1280x720 --pedestrians procedural > server.log 2>&1 &
```

Wait for `listening on 127.0.0.1:2000` and then `world ready`. A `vkCreateInstance() failed: -7` line before that is
harmless if the GPU check in step 3 names your GPU.

## 2. Install the Python client

Use the wheel from the release folder, or the source tree if you have a checkout. Both install the same pure-Python
package; `numpy` is optional but needed for `to_numpy()`, `instance_ids()`, `mask()`, the depth PNG and the drawing helpers.
`spatialtwin` is not on PyPI, so `pip install spatialtwin` does not work.

```bash
pip install spatialtwin-0.3.0-py3-none-any.whl numpy              # the wheel from the release folder
pip install -e PythonAPI numpy                                    # source checkout
```

To run one script without installing anything, let uv put the checkout's package on the path for that run:

```bash
export REPO=/path/to/valdrada
uv run --with-editable "$REPO/PythonAPI" --with numpy python your_script.py
```

From 0.3.0 the package and the wheel are `spatialtwin`. `import valdrada` still works and prints a
`DeprecationWarning`; [How to migrate to spatialtwin](/how-to/migrate-to-spatialtwin) has the rename, what it leaves
alone, the upgrade steps for an installed `valdrada`, and the before/after.

## 3. Connect and wait for the renderer

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)        # the address run_omniverse.py printed
print(client.wait_for_renderer(timeout=900))       # blocks until a renderer has attached
print(client.get_server_info()["gpu"])
```

`wait_for_renderer` prints something like `omniverse valdrada_omni 0.1.0 on NVIDIA GeForce RTX 3090 at 127.0.0.1:2000:
serves rgb, semantic, instance, depth, labels, up to 3840x2160` — the maximum it *declares*; captures up to 8192 per
axis are accepted, and a non-RGB side above 4096 is tiled. Pass `name="omniverse"` or `name="unreal"` to wait for a particular one,
and `progress=print` to see a line at once and every 15 s while it waits. Against `Valdrada.exe` it returns at once with
the built-in renderer, and a `name=` there raises `needs_renderer` immediately instead of waiting. If none attaches in time
it raises `SpatialTwinError('needs_renderer', …)` that says what to start for the address you connected to. The GPU line
must name a real GPU; if it contains `SwiftShader`, Chromium fell back to software rendering: a smoke test works, data
collection does not.

## 4. Check that the city is loaded

```python
world = client.get_world()
here = world.get_map().geolocation_to_location(40.80955, -73.95905)   # W 120th St & Amsterdam Ave
junctions = world.get_map().get_junctions(center=here, radius=60)
print(here, junctions[0] if junctions else "no junction loaded yet")
```

`get_world()` waits for `server.status.ready`; up to 300 s on a cold start. If it returns and the junction list is
empty, the city around the spectator has not loaded: move the spectator and call `world.wait_until_loaded()`.

![A loaded first frame: an elevated view of W 120th St and Amsterdam Ave with crosswalks, buildings, a white box truck and pedestrians](/img/howto/install-first-frame.jpg)

*The frame the goal looks like. `tutorial_frame.py` wrote it through the Python API against a headless core and the
Omniverse renderer, not against the Windows release, but it is the same readiness test: the tiles around the camera are
loaded and the junction is present. Look for the four zebra crossings and the white box truck; a blank sky where
buildings should be means the tiles around the spectator have not streamed in.*

## Expected timings

| Step | Time |
| --- | --- |
| Windows release or Electron server, first start (shaders) | 1 to 2 min |
| Headless core, `world ready` | about 10 s |
| Omniverse renderer attached (`run_omniverse.py` returns) | 9 to 13 min |
| First camera frame after the Omniverse renderer attached | once about 1 to 3 min (Kit compiles its materials), then about 0.2 s per frame |

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `ConnectionError: no Valdrada server on 127.0.0.1:2000` | nothing listens on that port, or the script uses another | start the server; `tools/usd/omniverse/run_omniverse.py --status` |
| `ERROR cannot listen on 127.0.0.1:2000` | another process holds the port | another `--port`, or stop the old server; [port and uv errors](/how-to/fix-port-and-uv-errors) |
| `needs_renderer: … sensor data needs a renderer client; this server is the headless core …` and `No renderer is attached to the core at 127.0.0.1:2000` | the core is up, the renderer is not (yet) | `client.wait_for_renderer()`; start the renderer if it is not running; the message lists the command for the address you used |
| `needs_renderer` … `no attached renderer serves any of … (attached renderers serve …)` or `serves … but not …` | the attached renderer does not serve that plane | `client.get_renderer_info().outputs` |
| `get_world()` takes minutes | cold start: shaders (server) or the city (core) | wait; the timings above are the normal range |
| `run_omniverse.py` exits 2 | a known precondition failed (another Kit, busy GPU, port, exports) | its message names the fix; table in [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer) |
| the GPU line says `SwiftShader` | software rendering | fix the GPU/driver; frames from it are not usable for data |
| the junction list is empty | tiles around the spectator have not streamed in | `world.wait_until_loaded()` |

## Adapt it

- **Another port or interface.** Pass `--port`/`--host`, or set `VALDRADA_PORT`, `VALDRADA_HOST` and the other options
  as `VALDRADA_<OPTION>` environment variables. The full list is in
  [Command lines and environment](/reference/cli-and-env).
- **Clients on other machines.** The API has no authentication. Tunnel it (`ssh -N -L 2000:127.0.0.1:2000 user@host`)
  instead of exposing `--host 0.0.0.0`.
- **Frames for datasets or model tests.** Keep `--pedestrians procedural`: the photoreal walkers contain
  MetaHuman-derived components whose licence forbids those uses. See
  [Licensing and data](/reference/licensing-and-data).
- **No renderer at all.** For map queries, actor logic and CI, run the core with
  `node tools/core/serve.mjs --port 2000 --seed 1 --idle-fps 0`. Sensors answer `needs_renderer`; everything else
  works.
- **Editing the client.** Run the Vite dev server and pass `--dev-url=http://127.0.0.1:5219`; the `=` form is
  required. See [How to build from source](/how-to/build-from-source).
