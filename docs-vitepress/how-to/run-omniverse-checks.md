---
title: How to run the Omniverse checks
kind: how-to
---

# How to run the Omniverse checks

Goal: run an acceptance check of the Omniverse renderer, read its `RESULT:` line, and find its PNGs and logs. Steps: 1 prepare, 2 run a Kit check, 3 run a check that needs no Kit, 4 clean up after an interrupted check, 5 read a failure, 6 find the output.

The scripts in `tools/usd/omniverse/valdrada_omni/check_*.py` are the acceptance tests of the Omniverse renderer. A Kit check starts a core with `node tools/core/serve.mjs`, starts the renderer in a Docker container, drives the core through the real Python API, asserts on the frames, writes PNGs and logs under `out/spikes/`, and stops what it started. The `*_host.py` checks and a few others run without Kit: they need no GPU and no Docker image.

```mermaid
flowchart LR
  K["Kit check<br/>check_m0.py, check_m1.py ..."] --> C["core<br/>node tools/core/serve.mjs"]
  K --> D["renderer container<br/>valdrada-omniverse:4.5.0"]
  C <-->|"render.* messages"| D
  K -->|"spatialtwin API"| C
  K --> O["out/spikes/NAME/<br/>PNGs, core.log, renderer.log"]
  H["check without Kit<br/>check_*_host.py, check_against_core.py"] --> C2["core + stub renderer<br/>or an in-memory usd-core stage"]
```

## 1. Prerequisites

- For Kit checks: the Docker image `valdrada-omniverse:4.5.0`. Without it a check stops with `FATAL: docker image valdrada-omniverse:4.5.0 not found (build tools/usd/omniverse/docker)`.
- `node` and `docker` on `PATH`, `npm install` done, and the exports of [Export the city to USD](/how-to/export-usd) (or the downloaded ones).
- A free port: each check has its own default (table below); `--port` changes it.
- No other Kit container running and no dev-session Kit (`kit_session.py stop`, see [Iterate with the dev-kit session](/how-to/iterate-with-the-dev-kit-session)). A check waits up to 2,400 s for a free slot and logs `waiting: Kit container(s) running: ...`.
- A GPU that nothing else uses. The capture guard refuses a render product that no longer fits in free memory, Kit can die of `ERROR_OUT_OF_DEVICE_MEMORY` beside other GPU jobs, and timing bars move with the load: the three-group tick of `check_pose_change.py` read 0.91 s on a quiet GPU and 1.55 s beside other GPU jobs. A timing failure on a shared GPU is not a regression until it repeats on a quiet one.

Run every check with `uv run` and the script's path under your checkout (`export REPO=/path/to/valdrada`). If `uv` aborts with an I/O error, see [Fix port and uv errors](/how-to/fix-port-and-uv-errors). Each check prints `[PASS]` or `[FAIL]` per assertion and ends with `RESULT: all N checks passed` or `RESULT: <n> of N checks FAILED`.

## 2. Run a Kit check

| Script | Default port | Container | What it asserts |
|---|---|---|---|
| `check_m0.py` | 2012 | `m0host` | 100 synchronous ticks at 1280 x 720 with one RGB, one semantic and one depth camera: every tick delivers all three frames, RGB is not black or constant, the semantic plane contains `building`, `road` and `sidewalk`, depth is finite and in range, tick p95 is reported against 250 ms |
| `check_m1.py` | 2012 | `m1host` | 200 ticks after 20 warm-up with a spawned taxi on autopilot: no prim leak, no stale paint, wheels turn, depth at the taxi's projected centre within 0.5 m on at least 90 % of unoccluded ticks, pool write p50 against 10 ms, tick p95 against 250 ms |
| `check_m1_walkers.py` | 2013 | `m1walkers` | 220 ticks with 150 ambient walkers and one API walker: pool prim count equals live walkers, walkers are drawn, the API walker is at its projected position and depth, no prim or memory leak |
| `check_m2.py` | 2080 | `p1a` | instance and label sensors on the real core, a baseline without them, the three PythonAPI tutorials |
| `check_m3.py` | 2220 | `m3fin2` | four presets, per-camera exposure, night emission, more views, a synthetic replay through `tools/core/replay.mjs`, then `check_m2.py` (port 2080, container `p2a`) and `check_m1_walkers.py` |
| `check_outputs_parity.py` | 2350 (proxy 2351) | `paroutputs` | error codes through a protocol proxy, guides, `depth_max` and the sky rule, warm frames, path tracing, image sizes up to 6144 x 6144 and 8192 x 8192 in tiles |
| `check_pose_change.py` | 2090 | `pc1` | labels after a camera pose change; three capture groups at three poses |
| `check_actors_parity.py` | 2340 | `paractors` | sections `lamps,trains,boxes,walkers,glass,glassev,lampcost` |
| `check_step0.py` | 2060 | `step0` | depth is the tick's own render on every teleport (with `--negative-control`, a deliberately stale depth must be reported as lagging), and the first capture after a spawn already contains the new actor |

```bash
uv run --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_m0.py"
uv run --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_m1.py"
uv run --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_m1_walkers.py"
uv run --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_m2.py"
uv run --with numpy --with pillow python "$REPO/tools/usd/omniverse/valdrada_omni/check_m3.py" --node-path /path/to/node_modules
uv run --with numpy --with pillow python "$REPO/tools/usd/omniverse/valdrada_omni/check_outputs_parity.py"
uv run --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_pose_change.py"
uv run --with numpy --with pillow --with usd-core python "$REPO/tools/usd/omniverse/valdrada_omni/check_actors_parity.py"
```

Each Kit check waits for the core's world build (`--core-timeout`, default 900 s) and for the renderer's `render.hello` (`--renderer-timeout`, default 3600 s; a cold start takes minutes) before its first frame.

### Options

| Check | Option | Effect |
|---|---|---|
| `check_m0.py` | `--ticks N`, `--scene PATH` | fewer ticks; another stage. A single-tile stage skips the full stage's warm-up, if you have one: `--scene out/spikes/m0/tile_2_-6.usda --ticks 20` (that file is generated by a spike, not by the export) |
| `check_m1.py` | `--ticks N`, `--warmup N` | measured ticks; unmeasured ticks that absorb first-sight prim creation and shader compiles |
| `check_m1.py` | `--ground-labels core` | measure with the core's ground fill; `renderer` is the default ([Choose where ground classes come from](/how-to/choose-ground-class-source)) |
| `check_m1.py` | `--subframes 1` | Replicator subframes per capture; the default is 2 |
| every Kit check | `--renderer-arg FLAG` | passes one extra `kit_host.py` flag; repeatable |
| `check_m1_walkers.py` | `--walkers N` | size of the ambient crowd |
| `check_m3.py` | `--no-replay-look`, `--no-multiview`, `--no-regressions` | skip the replay stage, the extra views, the nested `check_m2.py` and `check_m1_walkers.py` runs |
| `check_m3.py` | `--node-path DIR` or `$VALDRADA_NODE_PATH` | a `node_modules` that has `sharp`; without `sharp` the replay stage is skipped with a reason instead of failing |
| `check_outputs_parity.py` | `--skip-sizes` | skip the size ladder and the 8192 x 8192 section |
| `check_actors_parity.py` | `--sections lamps,trains`, `--stub`, `--no-scene` | run some sections; run the pools on an in-memory stage without Kit; render against an empty stage for a faster start |

All flags: [Command lines and environment](/reference/cli-and-env#omniverse-checks).

![Street-level M1 frame with a white crosshair on a yellow taxi under a tree](/img/howto/hb-check-projected.jpg)

*`out/spikes/m1/rgb_projected.png` from `check_m1.py`. The white crosshair is the taxi's projected centre; the check reads depth there and compares it with the taxi's distance. The taxi is partly under the tree, so occluded ticks are excluded from the 90 % bar.*

Recorded pass tallies, dates and logs of these checks are in [Omniverse status and risks](/explanation/omniverse-status-and-risks#evidence-on-the-final-code). A run against a dev session whose status is `degraded` is void.

## 3. Run the checks that need no Kit

These need no GPU and no Docker image. The ones marked "core" start a real core and attach a stub renderer; the others use an in-memory `usd-core` stage.

| Script | Needs | What it asserts |
|---|---|---|
| `check_against_core.py` (port 2012) | core | transport and state against the real core over 20 ticks: `render.state` carries the spawned taxi's pose, `render.capture` carries the camera |
| `check_pools_host.py` (port 2014) | core, `usd-core` | the vehicle pool on an in-memory stage against a real core: prim counts, taxi pose within 1 cm, wheel steer and spin |
| `check_walkers_pool_host.py` (port 2016) | core, `usd-core` | the walker pool with 530 ambient walkers and one API walker |
| `check_env_host.py` | `usd-core`, stub `carb` | environment presets and the night layer |
| `check_ops_host.py` | core, `usd-core` | quality tiers, operation flags and routing between several renderers |
| `check_outputs_host.py` (port 2350) | core | capture parsing, tile grid, frustum, stitching, error codes |
| `check_actors_parity_host.py` | `usd-core` | boxes, trains, lamps, glass, walker height rule |
| `check_walkers_run_host.py` | `usd-core`, `out/usd/walkers/` | the walker run clip |
| `check_ground_classes.py` (port 2015) | core | the core's ground-class fill from a synthetic semantic and depth plane; `--skip-disabled` skips the second run with `VALDRADA_GROUND_CLASSES=0` |

```bash
uv run --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_against_core.py"
uv run --with usd-core --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_pools_host.py"
uv run --with usd-core --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_walkers_pool_host.py"
uv run --with usd-core --with numpy --with pillow python "$REPO/tools/usd/omniverse/valdrada_omni/check_env_host.py"
uv run --with numpy --with usd-core python "$REPO/tools/usd/omniverse/valdrada_omni/check_ops_host.py"
uv run --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_outputs_host.py"
uv run --with usd-core --with numpy --with pillow python "$REPO/tools/usd/omniverse/valdrada_omni/check_actors_parity_host.py"
uv run --with usd-core --with numpy --with pillow python "$REPO/tools/usd/omniverse/valdrada_omni/check_walkers_run_host.py"
uv run --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_ground_classes.py"
```

`check_ground_classes.py` is the fast test after changing ground-class behaviour; it ends with a table and `N/M checks passed`. `check_stream_host.py`, `check_cull_union_host.py`, `check_walkers_host.py` and `check_unsupported_outputs.py` follow the same pattern for the streaming ring, the culling union, the walker layers and the `needs_renderer` error.

## 4. If a check is interrupted

A check removes its container and core in a `finally`. If you killed one, remove what it left, then free the port or pass another `--port`:

```bash
docker ps --format '{{.Names}}' | grep -E '^(m0host|m1host|m1walkers|p1a|p2a|m3fin2|paroutputs|pc1|paractors|step0)$'
docker rm -f m0host m1host m1walkers p1a p2a m3fin2 paroutputs pc1 paractors step0
pgrep -af "tools/core/serve.mjs"
```

## 5. If a check fails

| Symptom | Cause and fix |
|---|---|
| `FATAL: docker image ... not found` | Build the image from `tools/usd/omniverse/docker`. |
| The log repeats `waiting: Kit container(s) running` | Another Kit container or a dev session is running; stop it. |
| Kit exits with `ERROR_OUT_OF_DEVICE_MEMORY` | Another GPU job holds memory; stop it and rerun. |
| Only a timing bar fails | Rerun on a quiet GPU before treating it as a regression. |
| A capture is empty or a class is missing | Read `out/spikes/<name>/renderer.log`: it has the stage open, the semantic budget, the ground-label release and the per-capture lines. |

## 6. Where the output is

| Check | Folder under `out/spikes/` |
|---|---|
| M0 | `m0/` |
| M1 vehicles | `m1/` |
| M1 walkers | `m1_walkers/` |
| M2 | `m2_labels/` |
| M3 | PNGs in `m3/`, report in `m3_env/report.json` |
| outputs parity | `outputs_parity/` (`results.json`, guide and path-trace PNGs) |
| pose change | `pose_change/` |
| actors parity | `actors_parity/` (`actors_parity_stub/` with `--stub`) |
| step 0 | `step0/` |

Most folders hold `core.log`, `renderer.log` and the sample PNGs. The measured numbers these runs produce are collected in [Measurements](/reference/measurements); why the bars are where they are is [Omniverse status and risks](/explanation/omniverse-status-and-risks).
