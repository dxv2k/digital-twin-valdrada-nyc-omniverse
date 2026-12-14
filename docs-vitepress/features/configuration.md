---
title: "Configuration: flags and environment"
kind: feature
---

# Configuration: flags and environment

Each program is configured when it starts, by command-line flags and a few environment variables: the core
(`tools/core/serve.mjs`, plus modules under `core/` and `sim/` that read `VALDRADA_*` variables), the renderer
(`tools/usd/omniverse/valdrada_omni/kit_host.py`), the launcher (`tools/usd/omniverse/run_omniverse.py`) and the Docker
scripts in `tools/usd/omniverse/docker/`. There is no configuration file. Things you can change while running (step
size, weather, crowd size) go through the Python API.

```mermaid
flowchart LR
  U["you"] -- "--port --seed --start-lat --start-lon --scene --stream --no-actors, and flags after a double dash" --> L["run_omniverse.py"]
  L -- "node serve.mjs --port --host 127.0.0.1 --start-lat --start-lon --seed --idle-fps 0<br/>+ your environment" --> C["core"]
  L -- "docker run kit_host.py --host --port --scene --stream --no-actors + flags after --" --> K["renderer (container)"]
  U -- "other core flags, VALDRADA_* variables" --> C2["serve.mjs started by hand"]
  U -- "VALDADA_* variables, only for a hand-started kit_host.py or docker compose" --> K2["kit_host.py"]
```

![The Isaac Sim GUI viewing mode with the exported scene](/img/feat/configuration-gui.jpg)

*Viewing mode (`tools/usd/omniverse/docker/run.sh`): Isaac Sim 4.5 with `out/usd/scene.usda` open. Its settings are
`DISPLAY`, `VALDRADA_SCENE`, the repository mount and `VALDRADA_KIT_DIR`.*

## Precedence and spelling

| Rule | Detail |
|---|---|
| Order | a flag beats an environment variable, and an environment variable beats the built-in default, where the code reads both: `kit_host.py --scene` over `$VALDADA_SCENE`, `--repo` over `$VALDADA_REPO` |
| Flag syntax | `--name value` and `--name=value` both work in `serve.mjs` |
| Two prefixes | the core spells its prefix `VALDRADA_` (two R), the renderer tools `VALDADA_` (one R). A name under the wrong prefix is ignored without a warning: one M1 run set `VALDADA_RENDER_RADIUS=120`, the core reads `VALDRADA_RENDER_RADIUS`, so it used its 300 m default (`README_M1.md`) |
| No fallback | `serve.mjs` has no environment fallback for its flags; `VALDRADA_PORT` does nothing |
| Booleans | the core's are exact strings (`VALDRADA_GROUND_CLASSES=0` disables the fill, `VALDRADA_TILE_CACHE_WRITE=1` writes the tile cache); the renderer's accept `1`, `true`, `yes` or `on` |
| When read | at process start; a later `export` does not reach a running process |
| Launcher | `run_omniverse.py` starts the core with your environment but passes no `VALDADA_*` variable into the container; use its flags, or flags after `--` |

## Core: `tools/core/serve.mjs`

| Flag | Default | Effect |
|---|---|---|
| `--port` | 2000 | API port. A failed listen exits with code 2 |
| `--host` | 127.0.0.1 | interface; `0.0.0.0` exposes an API with no authentication |
| `--start-lat`, `--start-lon` | 40.80955, −73.95905 | the spectator's start point (W 120th St & Amsterdam Ave) |
| `--seed` | 1 | the simulation's random stream |
| `--time` | `day` | `day`, `golden`, `dusk`, `night` at start |
| `--res` | 1280x720 | size of RGB captures and the default size of the other cameras |
| `--quality` | `high` | `medium` adds crowd detail distances `crowdlod=15,45` |
| `--pedestrians` | `photoreal` | `procedural` switches the walker blueprints (`crowd=0`) |
| `--idle-fps` | 0 | frames of `dt = 0` per second between ticks; 0 steps only on request |
| `--verbose`, `--log FILE` | off | request log; append log lines to FILE |

| Environment variable | Default | Effect |
|---|---|---|
| `VALDRADA_RENDER_RADIUS` | 300 | metres around each camera within which actors are sent to renderers |
| `VALDRADA_CAPTURE_TIMEOUT_MS` | 180000 | wait for one `render.result`; a path-traced capture adds `spp × 1000` ms |
| `VALDRADA_GROUND_CLASSES` | on | `0` turns the core's ground fill off for every renderer |
| `VALDRADA_TILES` | `data/tiles` | the compiled tile set |
| `VALDRADA_TILE_CACHE`, `VALDRADA_TILE_CACHE_WRITE` | unset | folder of cached tile answers; `1` writes each tile the core builds |
| `VALDRADA_CELLCACHE` | `/data0/projectnyc_aux/cellcache` | folder with `index.json` (baked 128 m cells) and `lod16/index.json` (LOD chunks and landmarks) that the core reads to build the `render.load` sets (`core/api/render.mjs`). This path does not exist on this machine (no `/data0`); a missing file gives an empty chunk index and no cells, and the core still runs |

Other unprefixed variables (`TERRAIN_*`, `HHP_P2`, …) select ground-building options in the tile code and are not
listed here. The startup log line `world ready in X s` confirms the core is up.

## Launcher: `tools/usd/omniverse/run_omniverse.py`

Starts the core, then the renderer container, and waits until the renderer is attached. Flags after `--` go to
`kit_host.py`.

| Flag | Default | Effect |
|---|---|---|
| `--port N` | 2000 | the core's API port, the address your script uses |
| `--attach` | off | start only the renderer, against a core already running on `--port` |
| `--status`, `--stop` | off | show what is running; stop what this script started |
| `--scene FILE` | `out/usd/scene.usda` | a stage inside the repository |
| `--stream` | off | open `out/usd_full/scene_full.usda` and load 512 m tile payloads around the cameras |
| `--no-actors` | off | draw no vehicles or walkers |
| `--seed N` | 1 | the core's seed |
| `--start-lat`, `--start-lon` | W 120th St & Amsterdam Ave | the core's start; refused when the core is already running |
| `--timeout S` | 1800 | give up waiting for the renderer after S seconds |
| `--force` | off | skip the GPU-memory check |
| `--clean-shm` | off | delete `/dev/shm/sem.carbonite-sharedmemory` when no Kit can be proven to hold it |

The launcher starts the core with only `--port`, `--host`, `--start-lat`, `--start-lon`, `--seed` and `--idle-fps 0`. To
use `--time`, `--quality`, `--res` or `--pedestrians`, start `serve.mjs` yourself and run the launcher with `--attach`.

## Renderer: `kit_host.py`

| Flag | Default | Effect |
|---|---|---|
| `--host`, `--port` | 127.0.0.1, 2000 | the core to attach to |
| `--quality` | `high` | `low`, `medium`, `high`, `cinematic`: RTX settings and the `tier` in `render.hello` |
| `--gpu` | first GPU | render GPU index |
| `--scene`, `--repo` | `$VALDADA_SCENE`, `$VALDADA_REPO`, else the repository's `out/usd/scene.usda` | stage to open; repository root |
| `--stream` | off | whole-city mode with tile payloads loaded around every camera |
| `--no-actors`, `--no-walkers` | off | draw no actors; draw vehicles but no walkers |
| `--renderer-ground-labels` | off | keep the export's ground classes; the core fills nothing ([Ground classes](/features/ground-classes)) |
| `--subframes` | the tier's (1, 2, 2, 4 for low to cinematic) | Replicator subframes per capture |
| `--aa` | `fxaa` | `off`, `fxaa`, `taa`, `dlss`, `dlaa` |
| `--no-env` | off | no time-of-day look, night lights or per-camera exposure |
| `--exposure-k EV` | 0.0 | extra exposure compensation in EV |
| `--pt-warmup` | off | render one path-traced frame at start so the first path-traced capture is not slow |
| `--width`, `--height` | 1280, 720 | size of the Kit window and warm-up product; each capture carries its own size |

The full list (stream limits, culling, glass, aerial fog, night lights, dev session) is in
[Command lines and environment](/reference/cli-and-env).

Renderer environment variables: `VALDADA_SCENE`, `VALDADA_REPO`, `VALDADA_RENDERER_GROUND_LABELS`,
`VALDADA_INSTANCE_LABEL_BUDGET` (`full`, `instancers`, `static`), `VALDADA_DEBUG_STALE_DEPTH`, and
`VALDRADA_EXPOSURE_API=1` (per-camera exposure attributes instead of the global tone mapping).
The root `docker-compose.yml`'s renderer service sets `VALDADA_CORE_HOST` and `VALDADA_CORE_PORT` (from `PORT`), and its entrypoint reads `STREAM` and `RENDERER_ARGS`.

## Docker scripts

`run.sh` opens the viewing mode (a Kit window on your X display); `docker compose up -d` starts the core and the headless
renderer service. Their variables use the two prefixes in different services:

| Service | Variables |
|---|---|
| viewing (`run.sh`, `entrypoint.sh`) | `VALDRADA_SCENE`, `VALDRADA_SKY`, `VALDRADA_CMD`, `VALDRADA_KIT_DIR`, `DISPLAY` |
| headless renderer (`docker compose up -d`) | `PORT`, `STREAM`, `RENDERER_ARGS`, `CLEAN_SHM` (set in the shell or `.env`); inside the container `VALDADA_SCENE`, `VALDADA_REPO` (`/workspace/valdrada`), `VALDADA_CORE_HOST`, `VALDADA_CORE_PORT` |

`run.sh <scene>` accepts only a file inside the repository (`must be a file inside <repo>`) and exports `VALDRADA_SCENE`.
To point the headless service at another stage, pass `RENDERER_ARGS="--scene out/usd/other.usda"`. Details: [Command lines and
environment](/reference/cli-and-env#docker-helper-scripts).

## Changing settings while running

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()

world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
world.set_ambient_traffic(vehicles=120, walkers=80)
world.set_weather(spatialtwin.WeatherParameters(time_of_day="dusk", rain=0.0))
```

| Call | Detail |
|---|---|
| `apply_settings` | the server clamps the step to 0.001–0.5 s |
| `set_ambient_traffic` | background actors only (defaults 620 vehicles, 520 walkers); actors you spawned are never counted or removed |
| `set_weather` | `time_of_day` `day`, `golden`, `dusk` or `night` (anything else fails `bad_weather`), `rain` 0–1; the core passes it to the renderer in `render.state.env` |

To read what is in force: `client.get_server_info()` returns the map, frame, `synchronous_mode`, `fixed_delta_seconds`,
`resolution`, `geo_origin` and the attached renderer's `tier`, outputs and `max_size`; `world.get_settings()` returns the
two tick settings. Neither returns the command line.

## Settings that do not exist

- A map choice: the core always loads New York around the start coordinate.
- A per-sensor resolution flag: RGB cameras use the core's `--res`; other cameras use `image_size_x`/`image_size_y`.
- A time-of-day flag on the renderer: the core keeps the time of day and sends it in `render.state.env`. `--no-env`
  switches the renderer's application of it off.

## Debugging

| Symptom | Check |
|---|---|
| `ERROR cannot listen` and exit 2 | another process listens on `--port` ([Fix port and uv errors](/how-to/fix-port-and-uv-errors)) |
| Time of day does not change | the core's `--time` value; the renderer's `env applied` log line; `--no-env` |
| The render radius has no effect | the variable is `VALDRADA_RENDER_RADIUS`; check the renderer's `m1state` `bytes=` and the live actor count |
| The renderer opens the wrong stage | `--scene` and `VALDADA_SCENE`; `run_omniverse.py` takes `--scene` only |
| The renderer never attaches | the core log has no `renderer #N` line; check `--host`/`--port` and `VALDADA_CORE_HOST`/`PORT` |
| `run.sh` refuses the scene | the path must be a file inside the repository |
| Kit refuses to run as root | `OMNI_KIT_ALLOW_ROOT=1` (compose and the launcher set it; a manual `docker run` must) |
| Kit asks for the licence | `OMNI_KIT_ACCEPT_EULA=YES` (compose and the launcher set it) |
| A check exits before starting | the port is busy or another Kit container holds the slot; it prints the reason and the log tail |

Environment variables with a misspelt name are ignored silently, so copy names from this page or the reference.
A run with `--quality medium`, `--pedestrians procedural` or a different `VALDRADA_RENDER_RADIUS` is not comparable with the
published M0–M3 numbers; quote the conditions with the number.

## Related

- [Command lines and environment](/reference/cli-and-env): every flag and variable.
- [How to install and start the simulator](/how-to/install-and-start)
- [How to run the Omniverse renderer](/how-to/run-omniverse-renderer)
- [How to run the Omniverse checks](/how-to/run-omniverse-checks)
- [How to choose where ground classes come from](/how-to/choose-ground-class-source)
- [Diagnostics and timing](/features/diagnostics-and-timing)
- [Fix port and uv errors](/how-to/fix-port-and-uv-errors)
