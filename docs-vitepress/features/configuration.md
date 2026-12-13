---
title: "Configuration: flags and environment"
kind: feature
---

# Configuration: flags and environment

Configuration is the set of choices you make before a process starts: which port the API listens on, where the city
starts, what time of day and crowd detail the world builds with, which stage the Omniverse renderer opens, and how the
container is launched. The settings live in the processes that read them — the headless core (`tools/core/serve.mjs`
plus the modules under `core/`), the Omniverse renderer (`kit_host.py` and `scene.py`), the launcher
(`run_omniverse.py`) and the Docker/check scripts — and each process reads only its own. There is no single
configuration file: the command line is the interface and environment variables are a fallback where the code reads
them.

![Four columns showing where the core, renderer, Docker and check settings live](/diagrams/feat-configuration-map.svg)

*The configuration surfaces, with the flags and environment variables each reads. Read a column to know what a process
accepts. The red band at the bottom is the rule that matters most: the Node side spells its prefix `VALDRADA_` and the
Omniverse tools spell theirs `VALDADA_`. The exhaustive flag and variable tables are in
[Command lines and environment](/reference/cli-and-env).*

![The Isaac Sim GUI viewing mode with the exported scene](/img/feat/configuration-gui.jpg)

*A real host screenshot of the viewing mode: Isaac Sim 4.5 with `out/usd/scene.usda` open (the title bar names the
path), the Stage panel showing `World` and its tiles. The settings behind this window are `DISPLAY`,
`VALDRADA_SCENE`, the repository mount and `VALDRADA_KIT_DIR`; the viewport statistics are Kit's own, not an API
measurement.*

## General features

### A flag beats the environment, which beats the default

Every process parses its flags first. A flag that is present is used verbatim; the environment is consulted only for a
flag that is absent; and a default in the parser covers both. Both `--name value` and `--name=value` work, except that a
URL must use the `=` form, because Chromium treats a bare URL argument as the page to open.

```bash
VALDADA_SCENE=out/usd/district.usda \
  python3 tools/usd/omniverse/run_omniverse.py --port 2020 --timeout 600   # scene from env, port and timeout from flags
```

Nothing reads a configuration file.

### Environment fallback is per process, not global

- **The core has no fallback for its own flags.** `serve.mjs` parses `--port`, `--seed` and the rest from the command
  line only. The modules it imports read `VALDRADA_*` variables separately, at import time: `VALDRADA_RENDER_RADIUS`,
  `VALDRADA_TILES`, `VALDRADA_GROUND_CLASSES`, `VALDRADA_CAPTURE_TIMEOUT_MS` and the rest. `VALDRADA_PORT` therefore
  does nothing to the core.
- **The Omniverse tools read the one-R variables.** `VALDADA_SCENE`, `VALDADA_REPO`, `VALDADA_RENDERER_GROUND_LABELS`,
  `VALDADA_INSTANCE_LABEL_BUDGET`, the debug-only `VALDADA_DEBUG_STALE_DEPTH` and the opt-in
  `VALDRADA_EXPOSURE_API=1` (the unregistered per-camera exposure schema; the global tonemap path is the default).
  A flag wins where both exist.
- **The Docker scripts read shell variables.** `run.sh`, `entrypoint.sh` and `docker-compose.yml` expand names such as
  `VALDRADA_SCENE`, `VALDRADA_SKY`, `VALDRADA_CMD`, `VALDRADA_KIT_DIR` and `DISPLAY` before the container starts; they
  do not forward the core's numeric settings.

### Booleans are strict, and not strict in the same way

The core has presence flags (`--verbose`, `--no-walkers`) and no boolean environment variables. The Omniverse tools'
own boolean variables accept `1`, `true`, `yes` or `on`. When in doubt, pass the flag.

### Where each component reads its settings

The five most-used settings per surface are below; every flag and default is in
[Command lines and environment](/reference/cli-and-env).

**Headless core** (`tools/core/serve.mjs`; flags only, modules read `VALDRADA_*`):

| Flag | Default | Why you change it |
|---|---|---|
| `--port` | `2000` | API port; a failed listen exits with code 2 |
| `--host` | `127.0.0.1` | Bind interface; `0.0.0.0` exposes an unauthenticated API |
| `--start-lat`, `--start-lon` | `40.80955`, `-73.95905` | Initial spectator position |
| `--seed` | `1` | Reproducibility: the same requests give the same world |
| `--idle-fps` | `0` | Frames of `dt = 0` per second; 0 steps only on request |
| `--time` | `day` | `day`, `golden`, `dusk` or `night` |
| `--quality` | `high` | `medium` adds crowd LOD distances |

**Omniverse renderer** (`kit_host.py`; `VALDADA_` fallbacks for scene, repo, ground labels, label budget and the
debug depth switch):

| Flag | Default | Why you change it |
|---|---|---|
| `--quality` | `high` | `low`/`medium`/`high`/`cinematic`: RTX tier and the hello's `tier` |
| `--gpu` | unset | Index of the render GPU (`SimulationApp` `active_gpu`) |
| `--scene` | `$VALDADA_SCENE` or `out/usd/scene.usda` | Stage to open |
| `--repo` | `$VALDADA_REPO` or the file's repository | Repository root for assets |
| `--stream` | off | Load the whole city's tiles round the cameras instead of the static block |
| `--no-actors` | off | M0 behaviour: static stage only, no pools |
| `--renderer-ground-labels` | off | Keep the export's ground classes; the core fills nothing |
| `--subframes` | the tier's (1/2/2/4) | Replicator subframes per capture |
| `--no-env` | off | Restore the M0–M2 static sun/dome and no exposure hook |
| `--env-report PATH` | off | Write the effective environment (latest + history) as JSON |
| `--no-night-emission` | off | Disable windows, street lamps and vehicle beams for an A/B |
| `--exposure-k EV` | `0.0` | Add a calibration EV to the exposure scale |
| `--aa MODE` | `fxaa` | `fxaa`, `off`, `taa`, `dlss` or `dlaa`; FXAA shows a lamp change on the next frame |
| `--quality-flag FILE` | unset | A file naming a tier, re-applied when it changes (A/B control) |
| `--glass` / `--no-glass` | on | Opaque dark vehicle glass; `--no-glass` keeps the prototypes' own glass |
| `--default-aerial` / `--no-default-aerial` | on | The default aerial-perspective fog before a take sets a look |
| `--cull-union` / `--no-cull-union` | on | Cull against this and the previous frame's cameras |
| `--pt-warmup` | off | Render one path-traced frame at start so the first path-traced capture is not slow |
| `--dev-session DIR` | unset | Make the renderer reloadable by `kit_session.py` |

**Omniverse launcher** (`tools/usd/omniverse/run_omniverse.py`; starts the core and the renderer container; flags after
`--` go to `kit_host.py`):

| Flag | Default | Why you change it |
|---|---|---|
| `--port N` | 2000 (a running container's own port) | The core's API port, the one address a script uses |
| `--attach` | off | Start only the renderer, against a core already running on `--port` |
| `--status`, `--stop` | off | Show what is running, or stop what this script started |
| `--scene FILE` | `out/usd/scene.usda` | A stage inside the repository |
| `--no-actors` | off | Draw no vehicles or walkers (skips their exports and pools) |
| `--seed N` | 1 | The core's random seed |
| `--timeout S` | 1800 | Give up waiting for the renderer after this many seconds |
| `--force` | off | Skip the GPU-memory check |
| `--clean-shm` | off | Delete `/dev/shm/sem.carbonite-sharedmemory` when no Kit can be proven to hold it |

The Docker helper scripts (`run.sh`, `entrypoint.sh`, `docker-compose.yml`) and the Kit checks are command recipes rather
than runtime settings; their arguments and defaults are in
[the reference](/reference/cli-and-env#docker-helper-scripts) and
[How to run the Omniverse checks](/how-to/run-omniverse-checks).

### How to inspect the settings in force

- **Ask the API.** `client.get_server_info()` returns the map, frame, `synchronous_mode`, `fixed_delta_seconds`,
  `resolution`, `geo_origin`, the renderer block and `sensors`; `world.get_settings()` returns the two tick settings.
  These report the server's state, not the command line that produced it.
- **Read the startup log.** The core prints `world ready in X s`. `kit_host.py` prints its `rtx`, `pool`, `walkers`
  and `capture` lines, including whether `--renderer-ground-labels` took effect.
- **Read the environment before launch.** `env | grep -E 'VALD?ADA_'` shows what a process will see. Because modules
  read at import, a later `export` is invisible to a running process.
- **Ask the renderer.** `get_server_info()["renderer"]` carries the attached client's `tier`, outputs and `max_size`;
  the hello is the renderer's own account of what it will draw.

## Notable options

### The two prefixes, one letter apart

::: warning VALDRADA_ is not VALDADA_
The Node core reads `VALDRADA_` (two R). The Omniverse tools read `VALDADA_` (one R). They are different prefixes,
not aliases: a name under the wrong prefix is silently ignored and the default applies. One M1 radius run used the
wrong R count for the core's radius, the core ignored it, and the 300 m default produced 634 actors and a 31.4 KiB
state block instead of the requested 120 m.
:::

The split exists because the Omniverse client is a separate package with its own convention, and the container kept
both spellings when it was added. It is visible in the compose file: the viewing service is configured with
`VALDRADA_SCENE`, while the renderer service reads `VALDADA_SCENE`. Setting one does not configure the other.
`run.sh <scene>` exports `VALDRADA_SCENE` for the viewing mode; to point the headless renderer service at another
stage, export `VALDADA_SCENE` as well.

::: info The renderer's repository variable is now consistent
The renderer service sets `VALDADA_REPO=/workspace/valdrada`, the name `scene.py` reads. That was fixed on
2026-12-06: before the fix the compose file set `VALDRADA_REPO`, which `scene.py` ignored, so it fell back to its own
repository path — identical in the container, so the shipped stage still opened, but a different mount would have been
ignored.
:::

### The world query is not a setting

The core builds a URL query for the simulation modules: `api=1`, `hud=0`, `clean=1`, `life=0`, the start position as
`x`/`z`/`y`, `time`, `pedtarget=520` and `lmwait=150`, with `crowdlod=15,45` for medium quality and `crowd=0` for
procedural pedestrians. The modules read it, and it is an internal seam, not a supported user interface; configure
through the flags instead.

## Other ways to set the same things

The Python API changes runtime world state that would otherwise be startup defaults. These calls do not alter the
process arguments:

```python
import spatialtwin

client = spatialtwin.Client("127.0.0.1", 2000)
world = client.get_world()

world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
world.set_ambient_traffic(vehicles=120, walkers=80)
world.set_weather(spatialtwin.WeatherParameters(time_of_day="dusk", rain=0.0))
```

`apply_settings` clamps the step to 0.001–0.5 s. `set_ambient_traffic` counts background actors only; API-spawned
actors are never counted or removed. `set_weather` rejects an unknown preset with `bad_weather`.

The raw protocol route is the same call: `world.apply_settings`, `world.set_ambient_traffic` and `world.set_weather`
are ordinary methods in the [wire protocol](/reference/wire-protocol); there is no separate settings endpoint.

### What has no flag

- **No map choice.** The core always loads NYC around the start coordinate. There is no `--map`.
- **No per-sensor resolution flag.** RGB cameras render at the core's view size; the camera blueprint's
  `image_size_x`/`image_size_y` set the other sensors' default size but RGB is overridden.
- **No time-of-day flag on the Omniverse renderer.** Time is part of the core's environment state and M3 applies it;
  a renderer-side `--time` would compete with the core's answer, so it does not exist. `--no-env` is the A/B control,
  not a preset selector.

## Debugging

| Symptom | Check | Evidence |
|---|---|---|
| `ERROR cannot listen` and exit 2 | `--port` | Another process owns the port; see [Fix port and uv errors](/how-to/fix-port-and-uv-errors) |
| Time of day does not change | `--time` value; on Omniverse, the `env applied` log and `--no-env` | The core publishes `day`, `golden`, `dusk`, `night`; Omniverse applies `env` since M3 (`env applied: preset=… switch_ms=…`) |
| Core ignores the render radius | `VALDRADA_RENDER_RADIUS`, not the one-R spelling | The renderer's `m1state` `bytes=` and the live actor count change; the core's tile count does not |
| Renderer opens the wrong stage | `VALDADA_SCENE` and `--scene` | The viewing entrypoint fails if its stage is missing; `kit_host.py` exits non-zero if the renderer's stage cannot be opened |
| Renderer cannot reach the core | `VALDADA_CORE_HOST` / `VALDADA_CORE_PORT`; host networking | The core log has no `renderer #N` line; the renderer log shows the failure and the process exits non-zero |
| `run.sh` refuses the scene | Path inside the repository | It prints `must be a file inside <repo>` |
| Kit refuses to run as root | `OMNI_KIT_ALLOW_ROOT=1` | Compose already sets it; a manual `docker run` must too |
| EULA prompt or exit | `OMNI_KIT_ACCEPT_EULA=YES` | Compose accepts on your behalf |
| Check exits before starting | Port busy or another Kit container holds the slot | The check prints the reason and the log tail |

## Limits and availability

| Surface | Core | Omniverse renderer |
|---|---|---|
| Flags | 7 core flags plus the renderer-side ones the core forwards | 20 plus the container's |
| Environment fallback | None for its own flags; modules read `VALDRADA_*` | Scene, repo, ground labels, label budget, debug depth (`VALDADA_*`); `VALDRADA_EXPOSURE_API` opts into the per-camera schema |
| Config file | None | None (Kit's `omniverse.toml` is paths only) |
| Runtime changes | Through the API | Through the API |

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| API port | `2000` | The launcher prints the one address |
| API host | `127.0.0.1` | Use `0.0.0.0` deliberately; there is no authentication |
| Start position | `40.80955, -73.95905` | W 120th St & Amsterdam Ave |
| Time of day | `day` | Passed to the core; Omniverse applies the core's `env` (M3) |
| Quality | `high` | The core's `--quality medium` adds crowd LOD distances; the renderer has its own `--quality` tier |
| Pedestrians | `photoreal` (Rocketbox in Omniverse) | `procedural` changes the blueprint set |
| Simulation seed | `1` | Core only |
| Render radius | `300 m` | `VALDRADA_RENDER_RADIUS` |
| Capture timeout | `180 s` | `VALDRADA_CAPTURE_TIMEOUT_MS`; path trace adds `spp × 1000` ms |
| Ground classes | Core fill | `--renderer-ground-labels` keeps Omniverse's own; `VALDRADA_GROUND_CLASSES=0` disables the core fill |

The remaining per-component defaults — capture size, AA, DLSS, pose writer, frustum cull, label budget, check ports,
the Docker image and the Kit command channel — are in the [reference tables](/reference/cli-and-env) and in
[Default conditions](/features/diagnostics-and-timing#default-conditions) for the measurement-sensitive ones.

### Warnings

- **A misspelt environment variable is silent.** No process warns about an unknown `VALDRADA_*`/`VALDADA_*` name; it
  simply uses its default. Prefer the flags, or copy a name from the reference.
- **Booleans are strict.** The core's are presence flags; the Omniverse tools accept `1`, `true`, `yes` or `on`.
- **`--scene` must be inside the repository for `run.sh`.** It maps the host path into `/workspace/valdrada`; an
  outside path is refused rather than silently mounted.
- **The Omniverse renderer's `--width`/`--height` are not capture sizes.** They size the SimulationApp and the warm-up
  product; each capture request carries its own width and height.
- **The checks own the machine while they run.** They refuse a busy port and wait for a free Kit slot; two Kit checks
  at once will serialise or fail. See [How to run the Omniverse checks](/how-to/run-omniverse-checks).
- **Defaults change the measurement.** A run with `--quality medium`, `--pedestrians procedural` or a different
  `VALDRADA_RENDER_RADIUS` is not comparable with the published M0–M3 numbers. Quote the conditions with the number.

## Related

- [Command lines and environment](/reference/cli-and-env) for the exhaustive per-tool tables.
- [How to install and start the simulator](/how-to/install-and-start) for the supported startup paths.
- [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) and
  [How to run the Omniverse checks](/how-to/run-omniverse-checks) for the commands in context.
- [How to choose where ground classes come from](/how-to/choose-ground-class-source) for the ground-labels switch.
- [Diagnostics and timing](/features/diagnostics-and-timing) for the logs and timing fields these settings affect.
- [Fix port and uv errors](/how-to/fix-port-and-uv-errors) for ports and environments.
