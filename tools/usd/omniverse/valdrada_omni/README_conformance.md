# Omniverse renderer: API conformance and gate status (2026-12-10 re-run)

This file **replaces** the 2026-12-08 conformance run (its F1 to F13 findings were fixed or re-classified; the matrix then
read 31 PASS / 3 FAIL / 3 UNSUPPORTED). What follows is what was run on the working tree of 2026-12-10 (the uncommitted
parity work after commit `f7b571c`), what passed, and what could **not** be re-measured and why. Raw logs and a per-gate
table are in `out/kitgate/` (gitignored): `RESULTS.md` is the table, the logs are named in it.

## The one thing to know about this run

The RTX 3090 was **shared with the owner's other project**: from about 14:00 UTC on, 3 to 8 concurrent `blender -b ... --device GPU`
jobs (2 to 7 GiB each, 14 to 19 GiB together, GPU utilisation 96 to 100 %) ran beside Kit, outside the Kit lock. Consequences, all
seen in the logs:

* the capture GPU guard (`capture.py`) correctly refused products that did not fit (`free 3609 MiB`, `-387 MiB available`),
  including 960x540 once Kit held its own pooled memory after a 4K capture;
* with 15.7 GiB foreign, Kit itself died of `ERROR_OUT_OF_DEVICE_MEMORY` (`Fatal Python error: Segmentation fault` in
  `orchestrator.step`, 20:29:58 UTC, `Dev2/`), once during a 4096x4096 tile product and once at 720p;
* timing bars drifted (`check_pose_change` tick p50 1.55 s against 0.91 s on a quiet GPU; the three-group tick 3.2 to 5.0 s).

The owner's decision was to keep the Blender jobs and to accept the quiet-GPU runs for everything GPU-heavy. A failure
caused by a refused product or a Kit OOM under that load is therefore **not** reported as a client defect below.

## Gate table (final)

| Gate | Result | Numbers | Evidence |
|---|---|---|---|
| Host checks (env, pools, walkers, walkers_pool, cull, against_core, unsupported, ops, outputs) | pass | env 46/46, pools 15/15, walkers_pool 20/20, against_core 11/11, unsupported 39/39, ops 43/43, outputs 126/126 | `out/kitgate/host_*.log` (ops/outputs/env re-run 2026-12-10 after the last edits) |
| `PythonAPI/tests` live | pass | 60 ran, 3 skipped, OK (30.7 to 44 s) | `D/live_tests.log`, `Dev/live_tests.log`, `Dev2/live_tests.log` |
| `check_outputs_parity` (cold start, quiet GPU) | **97/97** | 8192x8192 in 4 tiles of 4096² in 12 to 14 s; vs a direct 2048² capture depth p99 0.007 %, semantic 99.993 %; no tile seam (see below) | `P3_outputs_parity.log` (08:18 UTC) |
| `check_m2` (cold start, quiet GPU) | 30/31 | only the +30 ms p95 instance-cost bar: capture total p50 179 -> 296 ms, p95 203 -> 970 ms | `S1_m2.log` |
| `check_pose_change` (cold start, quiet GPU) | 14/14 | tick p50 0.91 s | `S1_pose_change.log` |
| `check_pose_change` (cold start, GPU shared) | 13/14 | the timing bar only: p50 1.55 s; attributed to the Blender load | `D/pose_change.log` |
| `check_m3` (cold start) | 37 pass / 3 fail (default node path); 44 / 2 fail / 3 skip with `sharp` available | luma-mean ordering and the no-pinned-EV multiview bar fail; see below | `S2_m3.log`, `C1_m3_noaerial.log` |
| `conformance_api` (dev session, 720p) | 27 PASS / 2 UNSUPPORTED(expected) before Kit died; 8 later rows failed from the OOM | rows 1 to 31 incl. labels after a pose change, depth, take, tick timing | `Dev2/conformance_api.log` |
| `conformance_api` (cold start, GPU shared) | 32 PASS / 3 FAIL / 2 UNSUPPORTED | the 3: three-group tick time (3.2 to 3.8 s, bar 3 s), large captures (guard refusal), async (no rgb delivered after the refusal) | `D/conformance_api.log` |
| `conformance_sizes`, large / tiled sizes | accepted from `P3` (97/97: 1920x1080 to 6144x6144 and 8192x8192 deliver) | not re-run on a quiet GPU | `P3_outputs_parity.log` |
| Unreal `e2e_api.py`, `e2e_check.py` (unchanged) | **not run on the final code** | the sessions in which they started had no usable renderer (GPU OOM) | `D/e2e_api_*.log` (invalid) |
| every `PythonAPI/examples/**` script, `find_buildings.py` exit codes | **not run on the final code** | same | |
| take replay (`replay.mjs --attach`) | accepted from `C1` (10 of 10 replay-look checks pass: 8 frames in each of 5 runs, 26/26 keys, grade 4.63 /255 against 8.36 ungraded) | the cold-start D session never reached it | `C1_m3_noaerial.log` |

## What changed in the client since the 2026-12-08 run

* **F1 (labels empty after a pose change)** is fixed: matrix row 20 "labels after the
  camera moved" and `check_pose_change` (14/14) pass; row 21 (three groups) keeps every row on every tick
  (`instance_unknown_px` 0 to 2981 of 113,614). Its only remaining criterion is the tick time (see below).
* **`render_mode` / `samples_per_pixel`** are forwarded to the path tracer (the row passes; it was UNSUPPORTED).
* **Capture sizes**: the hello declares 3840x2160 as before, a capture may ask for up to 8192 a side (Unreal clamps to 8192); a side above
  4096 is rendered in tiles of at most 4096 and stitched (`capture._capture_tiled`). `conformance_api` row "large captures" and
  `conformance_sizes` now demand delivery (the old "refused per axis" expectation is gone).
* **GPU guard**: per-GPU (`--gpu`), per-annotator (instance 96, albedo/normal 48 MiB per Mpx on top of 450), a path-tracer margin
  and a no-`nvidia-smi` rule; a refusal is answered `internal` and Kit is never asked to allocate.
* **The three-group row** no longer counts the first tick (product creation and cuts, 9 to 13 s) against the 3 s bar: the median of
  the remaining ticks is the bar.
* **Tile seams**: none. 4096² untiled against 2x2 tiles of 2048²: the difference band along the tile borders is no larger than the
  render-to-render floor (two untiled captures) nor than the ring 8 to 40 px beside it (normal band 1.60 against floor 1.77 and 0.43
  elsewhere; albedo 5.08 against 4.94; depth within 0.5 % for 98.1 % of the band against 97.9 % untiled-vs-untiled). The band contains the image
  centre's edges, whose pixels change between renders.
* **`check_m3` mean-luma ordering**: the `high` tier no longer writes the table's RTX values (Kit's own are unset or differ), the
  night dome's channel swap in `sky_presets.py` is fixed and the EXR regenerated. Result on the final code: the median ordering passes
  (39.4 / 33.5 / 23.8 / 15.1); the **mean** ordering (dusk > night by 2) failed in 3 runs with vehicle glass bound (day 59.1 / golden
  48.3 / dusk 32.9 / night 33.4; metered day EV 0.32 against 0.55 before) and passed with `--no-glass` (63.2 / 51.2 / 36.7 / 33.5, day EV
  0.61). The glass binding (agent Lamps3's `pools.py`) was brightening the day frame's lit surfaces; the fix of the lamp-cover
  detection landed afterwards and was **not re-measured on Kit** (the GPU contention above).
* **`check_m3`'s replay stage** needs the node module `sharp` (resolved from `tools/assets` or `NODE_PATH`): without it the stage is now
  SKIPPED with that reason instead of failing five runs; `--node-path` / `$VALDRADA_NODE_PATH` supply it.
* **Harness**: every check fails fast when its core dies (an external `pkill -f serve.mjs` once left a check waiting for 50 minutes);
  checks honour `VALDRADA_KIT_DEV=1` (`kit_dev.install`, persistent renderer) and their `--aa` choices follow `kit_host`
  (`off|taa|fxaa|dlss|dlaa`, kit_host's default is now `fxaa`; the checks keep `off`).

## Not verified (state plainly)

* Unreal's `e2e_api.py` / `e2e_check.py`, the 21 example runs and `find_buildings.py` exit codes were not re-run on the final code.
  The 2026-12-08 run passed all of them against the earlier client (20 of 20 exit 0 after harness fixes); the client changed
  since (guard, tiling, path-tracer forward, FXAA default, glass).
* `check_m3` on the final code after the glass fix and the FXAA default; the mean-luma ordering is open until it is.
* Any timing bar (`check_m2` +30 ms, `check_pose_change` 1.5 s, the three-group 3 s) on the final code and a quiet GPU; the 30/31 and
  14/14 above are from the 2026-12-10 03:27 to 04:04 UTC quiet runs.
* The dev-session Kit (`valdrada-kit-dev`) accumulates GPU memory over reloads and OOM'd earlier than a cold start; its numbers are
  functional evidence only, never acceptance.

## Re-run

```bash
cd /tmp                       # uv fails below /media/ubuntu_data
# Kit + core in one command (launcher): flock /tmp/valdrada-kit.lock is the one Kit slot; use /usr/bin/flock
/usr/bin/flock /tmp/valdrada-kit.lock python3 <repo>/tools/usd/omniverse/run_omniverse.py --port 2409
~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python -u <repo>/tools/usd/omniverse/valdrada_omni/conformance_api.py \
    --port 2409 --no-renderer-port 2405 --hello-out out/kitgate/hello.json --out out/kitgate/matrix   # a second core on 2405 without a renderer
~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python -u <repo>/tools/usd/omniverse/valdrada_omni/conformance_sizes.py --port 2409
VALDRADA_TEST_PORT=2409 python -m unittest discover -s <repo>/PythonAPI/tests -v
<repo>/tools/usd/omniverse/run_omniverse.py --stop
```
