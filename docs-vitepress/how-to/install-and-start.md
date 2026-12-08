---
title: How to install and start the simulator
kind: how-to
---

# How to install and start the simulator

Goal: a server listening on `127.0.0.1:2000` with the city loaded, and a Python client that can query it. This page
gets you there on Windows from the release and on Linux from a source checkout. For a first image after this, go to
[How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).

![What runs where after the start recipe: the start command, the server process with the core API on port 2000, the Python client, the three readiness checks and the first frame](/diagrams/howto-install-start.svg)

*What runs where: one server process owns the API and the renderer; the Python client is a separate process. The three
checks in the middle are the gate between "the process is up" and "the simulator is usable".*

## 1. Start the server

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

### Linux source checkout

The release has no Linux executable. The same Electron server runs from a checkout with the release's `Content/`
downloaded from the dataset.

```bash
git clone https://github.com/mkturkcan/valdrada.git
cd valdrada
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
and exits immediately.

### A Linux server without a display

Add Chromium's headless platform and the Vulkan backend; the GPU still renders.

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
package; `numpy` is optional but needed for `to_numpy()`, `instance_ids()`, `mask()` and the drawing helpers.

```bash
pip install PythonAPI/dist/valdrada-0.2.1-py3-none-any.whl numpy   # release
pip install -e PythonAPI numpy                                    # source checkout
```

## 3. Check that the server is ready

```bash
python -c "import valdrada; print(valdrada.Client('127.0.0.1', 2000).get_server_info()['gpu'])"
```

The answer must name a real GPU. If it contains `SwiftShader`, Chromium fell back to software rendering: a smoke test
works, data collection does not.

Then connect and read something the core owns:

```python
import valdrada

world = valdrada.Client("127.0.0.1", 2000).get_world()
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

::: warning A busy port looks like a broken server
`ERROR cannot listen on 127.0.0.1:2000` means another process holds the port, not that the city failed to load.
Pick another port or stop the old server; see [How to fix port and uv errors](/how-to/fix-port-and-uv-errors).
:::
