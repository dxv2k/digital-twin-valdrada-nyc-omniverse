---
title: How to run the Omniverse checks
kind: how-to
---

# How to run the Omniverse checks

The checks are the acceptance evidence for the Omniverse backend. The Kit checks start their own core and renderer
container, drive the real Python API, assert on the frames, write PNGs under `out/spikes/`, and stop what they started.
The host checks need no GPU.

![Table of seven checks with the script, what it proves and the latest pass tally](/diagrams/howto-hb-checks-overview.svg)

*The check map. Kit rows start a core and a container; host rows use a stub renderer or a host `usd-core` stage. A tally
is the latest recorded run, not a promise: M0 scores 9/9 with the renderer's own ground labels but 8/9 on the core-fill
default, and M1 vehicles passes 9/11 with its 334 ms p95 accepted by the owner.*

## Before you start

- The image `valdrada-omniverse:4.5.0`, or the Kit checks stop with
  `FATAL: docker image valdrada-omniverse:4.5.0 not found (build tools/usd/omniverse/docker)`.
- `node` and `docker` on `PATH`, and the exports from [Export the city to USD](/how-to/export-usd).
- Ports free: the checks default to 2012 (M0, M1, against-core), 2013 (walkers), 2014 (vehicle pool), 2015 (ground
  classes) and 2016 (walker pool).
- No other Kit container running, and no dev-session Kit (`kit_session.py stop`; see [Iterate with the dev-kit
  session](/how-to/iterate-with-the-dev-kit-session)). A check waits for a free slot for up to 2,400 s and logs
  `waiting: Kit container(s) running: …`; run one Kit process at a time.
- A GPU that nothing else uses. The capture guard refuses a render product that no longer fits in the free memory, Kit
  can die of `ERROR_OUT_OF_DEVICE_MEMORY` beside other GPU jobs, and timing bars move with the load (the three-group tick
  of `check_pose_change.py` read 0.91 s on a quiet GPU and 1.55 s beside Blender jobs). A timing failure on a shared GPU
  is not a regression until it repeats on a quiet one.

Run the checks with `uv run`, from any directory, with `$REPO` set to your checkout (`export REPO=/path/to/valdrada`)
and the script's path under it. If `uv` aborts with an I/O error, see [Fix port and uv errors](/how-to/fix-port-and-uv-errors).

## 1. M0: link, load and the three planes

```bash
uv run --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_m0.py"
```

100 synchronous ticks at 1280 × 720 with one RGB, one semantic and one depth camera: the renderer attaches, the world
loads, every tick delivers all three frames, RGB is not black or constant, the semantic plane contains `building`,
`road` and `sidewalk`, depth is finite and in range, and tick p95 is reported against 250 ms. It writes
`out/spikes/m0/rgb.png`, `semantic.png` and `depth.png`.

A shorter, single-tile run skips the full stage's warm-up, when the spike fixture is present
(`out/spikes/m0/tile_2_-6.usda` is generated, not shipped by the export):

```bash
uv run --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_m0.py" \
  --scene out/spikes/m0/tile_2_-6.usda --ticks 20
```

The printed tail is either `RESULT: all 9 checks passed` or `RESULT: <n> of 9 checks FAILED`. The report's
renderer-labelled run printed all nine; on the current default the core's ground fill costs about 1.5 s on the first
tick and fails the p95 check while the frame, class and depth checks still pass.

## 2. M1 vehicles

```bash
uv run --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_m1.py"
```

200 measured ticks after 20 warm-up, one sensor group, a spawned taxi on autopilot: no prim leak, no stale paint,
wheels turning, depth at the projected taxi centre within 0.5 m on at least 90 % of not-occluded ticks, the pool write
p50 against the 10 ms bar, and tick p95 against 250 ms. It has 11 checks; the last full run passed 9, failing the p95
bar (334 ms, accepted by the owner) and the paint/recycle RGB probe.

Useful variations:

- `--ticks 100` for a shorter run.
- `--ground-labels core` to measure with the core's ground fill (`renderer` is the default and isolates the vehicle
  budget); see [Choose where ground classes come from](/how-to/choose-ground-class-source).
- `--subframes 1` for the capture cost the M1 measurements used.
- `--warmup 20` changes how many unmeasured ticks absorb first-sight prim creation and shader compiles.
- `--renderer-arg <flag>` passes one extra `kit_host.py` flag, repeatable.

![Street-level M1 frame with a white crosshair on a yellow taxi under a tree, ringed and labelled by this figure](/img/howto/hb-check-projected.jpg)

*What the depth assertion looks at: `out/spikes/m1/rgb_projected.png` from the M1 vehicle check. The white crosshair is
the taxi's projected centre; the check reads depth there and requires agreement within 0.5 m on at least 90 % of
unoccluded ticks. The taxi sits partly under the tree, so the occluded ticks are excluded — that is why the image is
kept with the run.*

## 3. M1 walkers

```bash
uv run --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_m1_walkers.py"
```

220 ticks with 150 ambient walkers and one stationary API walker. It checks the walker pool's prim count against the
live walkers, that ambient pedestrians are drawn, that the API walker appears at its projected position and at the
right depth, that no prims or memory leak over the run, and that the renderer logged a state per core state. It passes
`--renderer-ground-labels`, and its tail is `RESULT: 12 of 12 checks passed`. Use `--walkers N` to change the crowd.

## 4. M2, M3 and the parity checks

These are the Kit checks with the final evidence. Each starts its own core and container, prints `[PASS]`/`[FAIL]` per
check and a tail line, and takes a cold Kit start (9–13 min) before its first frame.

| Script | What it proves | Latest result (cold start on a quiet GPU, 2026-12-10, unless stated) |
|---|---|---|
| `check_m2.py` | instance and label sensors on the real client, a baseline without them, the three PythonAPI tutorials | 30/31; only the +30 ms capture-cost bar fails (p50 179.4 → 295.8 ms, p95 203.4 → 970.2 ms) |
| `check_m3.py` | four presets, per-camera exposure, night emission, three more views, a synthetic replay through `tools/core/replay.mjs`, then `check_m2.py` and `check_m1_walkers.py` | cold start: 44 passed / 2 failed / 3 skipped with `sharp` available (mean-luma ordering and no-pinned-EV bar); final code, dev session 2026-12-11 (`--no-regressions`): **47 passed / 0 failed / 3 skipped** (the two nested regressions and the tick-vs-M2 line are the skips) |
| `check_outputs_parity.py` | the error codes through a protocol proxy, the guides, `depth_max` and the sky rule, warm frames, path tracing, the size ladder to 6144², 8192² in tiles with seam controls | 97/97 |
| `check_pose_change.py` | labels after a camera pose change; three capture groups at three poses | 14/14, tick p50 0.91 s (13/14 beside Blender jobs: only the 1.5 s tick bar failed at 1.55 s) |
| `check_actors_parity.py` | vehicle lamps, trains, box fallback, walkers, glass, glass exposure and lamp cost | dev session, final code, 2026-12-11 (not a cold start): lamps day and night 8/8 on 3 cars (0 ticks of lag), no static lens in 36 car-cycles, boxes 2/2, trains 4/4, walkers 3/3 with the run clip 1/1, glass and glass exposure 2/2, lamp cost 4.48 ms p50 |

```bash
uv run --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_m2.py"
uv run --with numpy --with pillow python "$REPO/tools/usd/omniverse/valdrada_omni/check_m3.py" --node-path /path/to/node_modules
uv run --with numpy --with pillow python "$REPO/tools/usd/omniverse/valdrada_omni/check_outputs_parity.py"
uv run --with numpy python "$REPO/tools/usd/omniverse/valdrada_omni/check_pose_change.py"
uv run --with numpy --with pillow --with usd-core python "$REPO/tools/usd/omniverse/valdrada_omni/check_actors_parity.py"
```

Other results on the final code were measured in a dev session on 2026-12-11 and are functional evidence, not cold starts:
`conformance_api.py --no-large` (the Python-API conformance matrix, run against a core with the renderer attached) read 34 PASS / 0 FAIL / 2 UNSUPPORTED (expected) / 1 SKIPPED of 37 surfaces,
Unreal's `e2e_api.py` (labels, actors, wheels, lamps) and `e2e_check.py` passed unchanged, and all 22 `PythonAPI/examples` scripts exited 0. A run on a dev
session whose status is `degraded` is void (see [Iterate with the dev-kit session](/how-to/iterate-with-the-dev-kit-session#a-degraded-session-is-refused)).
Not run as a cold start on the final code: all of the above, the full `check_m3.py` with the shipped dusk-versus-night bar, and the timing bars on a quiet GPU
([what was measured where](/explanation/omniverse-status-and-risks#evidence-on-the-final-code)).

`check_m3.py`'s replay stage needs the node module `sharp` (resolved from `tools/assets` or `--node-path` /
`$VALDRADA_NODE_PATH`); without it the stage is skipped with a reason instead of failing five runs.
`--no-replay-look`, `--no-multiview` and `--no-regressions` shorten it. `check_outputs_parity.py --skip-sizes` skips the
size ladder and the 8192² section. `check_actors_parity.py --stub` runs the pools against an in-memory stage without Kit
to test the script itself; `--sections lamps,trains` runs two sections. Flags are in [Command lines and
environment](/reference/cli-and-env#omniverse-checks).

## 5. Kit-free checks

These start a real core and a stub renderer, so they need no image and no GPU:

```bash
# transport and state against the real core (20 ticks)
uv run --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_against_core.py"

# vehicle pool on a host usd-core stage (15 checks)
uv run --with usd-core --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_pools_host.py"

# environment and night layer on a host usd-core stage with a stub carb (46 checks)
uv run --with usd-core --with numpy --with pillow python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_env_host.py"

# operation flags and multi-renderer routing against the real core (43 checks)
uv run --with numpy --with usd-core python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_ops_host.py"

# capture outputs: tile grid, frustum, stitch, error codes (126 checks)
uv run --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_outputs_host.py"

# actor parity: boxes, trains, lamps, glass, walker height rule, capsule (49 checks)
uv run --with usd-core --with numpy --with pillow python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_actors_parity_host.py"

# walker run clip (24 checks)
uv run --with usd-core --with numpy --with pillow python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_walkers_run_host.py"

# walker pool on a host usd-core stage (20 checks)
uv run --with usd-core --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_walkers_pool_host.py"

# the core's ground-class fill, 10 hello cases plus a disabled run
uv run --with numpy python \
  "$REPO/tools/usd/omniverse/valdrada_omni/check_ground_classes.py"
```

`check_ground_classes.py` is the fast way to test ground-class behaviour after a change: it synthesises the semantic
and depth planes and reads them back through the API. It prints a summary table ending in `N/M checks passed`, and
`--skip-disabled` skips the extra core run with `VALDRADA_GROUND_CLASSES=0`.

The host pool checks print `RESULT: all 15 checks passed` and `RESULT: all 20 checks passed` on a good tree.

## 6. If a check is interrupted

The checks clean up their own container and core in a `finally`. If you kill one, remove what it left:

```bash
docker ps --format '{{.Names}}' | grep -E '^(m0host|m1host|m1walkers)$'
docker rm -f m0host m1host m1walkers
pgrep -af "tools/core/serve.mjs"
```

Then free the port it held, or pass its `--port` to the next run.

## 7. Where the results are

- M0 writes `out/spikes/m0/`.
- M1 vehicles write `out/spikes/m1/`.
- M1 walkers write `out/spikes/m1_walkers/`.
- The outputs parity check writes `out/spikes/outputs_parity/` (`results.json`, the guide and path-trace PNGs); the
  actor parity check writes `out/spikes/actors_parity/`.

Each holds `core.log`, `renderer.log` and the sample PNGs. The renderer log is the first place to look when a check
fails mid-run: it carries the stage open, the semantic budget, the ground-label release and the per-capture lines.

The measured numbers these runs produce are collected in [Measurements](/reference/measurements); why the bars are
where they are is [Omniverse status and risks](/explanation/omniverse-status-and-risks).
