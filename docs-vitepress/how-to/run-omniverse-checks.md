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
- No other Kit container running. A check waits for a free slot for up to 2,400 s and logs
  `waiting: Kit container(s) running: …`; run one Kit process at a time.

Run every check from `/tmp` (or any directory outside `/media/ubuntu_data`) and pass the script's absolute path:
`uv` aborts inside the tree. See [Fix port and uv errors](/how-to/fix-port-and-uv-errors).

## 1. M0: link, load and the three planes

```bash
cd /tmp
uv run --no-config --no-project --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_m0.py
```

100 synchronous ticks at 1280 × 720 with one RGB, one semantic and one depth camera: the renderer attaches, the world
loads, every tick delivers all three frames, RGB is not black or constant, the semantic plane contains `building`,
`road` and `sidewalk`, depth is finite and in range, and tick p95 is reported against 250 ms. It writes
`out/spikes/m0/rgb.png`, `semantic.png` and `depth.png`.

A shorter, single-tile run skips the full stage's warm-up, when the spike fixture is present
(`out/spikes/m0/tile_2_-6.usda` is generated, not shipped by the export):

```bash
uv run --no-config --no-project --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_m0.py \
  --scene out/spikes/m0/tile_2_-6.usda --ticks 20
```

The printed tail is either `RESULT: all 9 checks passed` or `RESULT: <n> of 9 checks FAILED`. The report's
renderer-labelled run printed all nine; on the current default the core's ground fill costs about 1.5 s on the first
tick and fails the p95 check while the frame, class and depth checks still pass.

## 2. M1 vehicles

```bash
uv run --no-config --no-project --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_m1.py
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
uv run --no-config --no-project --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_m1_walkers.py
```

220 ticks with 150 ambient walkers and one stationary API walker. It checks the walker pool's prim count against the
live walkers, that ambient pedestrians are drawn, that the API walker appears at its projected position and at the
right depth, that no prims or memory leak over the run, and that the renderer logged a state per core state. It passes
`--renderer-ground-labels`, and its tail is `RESULT: 12 of 12 checks passed`. Use `--walkers N` to change the crowd.

## 4. Kit-free checks

These start a real core and a stub renderer, so they need no image and no GPU:

```bash
# transport and state against the real core (20 ticks)
uv run --no-config --no-project --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_against_core.py

# vehicle pool on a host usd-core stage (15 checks)
uv run --no-config --no-project --with usd-core --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_pools_host.py

# walker pool on a host usd-core stage (20 checks)
uv run --no-config --no-project --with usd-core --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_walkers_pool_host.py

# the core's ground-class fill, 10 hello cases plus a disabled run
uv run --no-config --no-project --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_ground_classes.py
```

`check_ground_classes.py` is the fast way to test ground-class behaviour after a change: it synthesises the semantic
and depth planes and reads them back through the API. It prints a summary table ending in `N/M checks passed`, and
`--skip-disabled` skips the extra core run with `VALDRADA_GROUND_CLASSES=0`.

The host pool checks print `RESULT: all 15 checks passed` and `RESULT: all 20 checks passed` on a good tree.

## 5. If a check is interrupted

The checks clean up their own container and core in a `finally`. If you kill one, remove what it left:

```bash
docker ps --format '{{.Names}}' | grep -E '^(m0host|m1host|m1walkers)$'
docker rm -f m0host m1host m1walkers
pgrep -af "tools/core/serve.mjs"
```

Then free the port it held, or pass its `--port` to the next run.

## 6. Where the results are

- M0 writes `out/spikes/m0/`.
- M1 vehicles write `out/spikes/m1/`.
- M1 walkers write `out/spikes/m1_walkers/`.

Each holds `core.log`, `renderer.log` and the sample PNGs. The renderer log is the first place to look when a check
fails mid-run: it carries the stage open, the semantic budget, the ground-label release and the per-capture lines.

The measured numbers these runs produce are collected in [Measurements](/reference/measurements); why the bars are
where they are is [Omniverse status and risks](/explanation/omniverse-status-and-risks).
