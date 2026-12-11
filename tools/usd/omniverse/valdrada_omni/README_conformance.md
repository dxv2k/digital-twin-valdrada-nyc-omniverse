# Omniverse renderer: API conformance and gate status (final, 2026-12-11)

This file replaces the 2026-12-10 gate table (which still listed Unreal's `e2e_api.py` / `e2e_check.py` and the examples as "not run on the
final code") and the 2026-12-08 conformance run (31 PASS / 3 FAIL / 3 UNSUPPORTED, F1 to F13 since fixed or re-classified). The authoritative
table is the top of `out/kitgate/RESULTS.md`; `out/kitgate/RESULTS_F.md` is generated from the logs in `out/kitgate/F/`. Both directories are gitignored.

## What was measured where

* **Cold start, quiet GPU (2026-12-10, code before the FXAA default, final glass and lamps and the dusk refit): the accepted evidence.**
  `check_outputs_parity` 97/97 (`--aa off`, 8192x8192 in 4 tiles), `check_m2` 30/31, `check_pose_change` 14/14, the replay-look stage 10/10, the size ladder.
* **Dev session, final code, 2026-12-11 (a persistent Kit whose health probe was `ok`; the GPU shared with Blender jobs): functional evidence, not acceptance.**
  Everything in the "Final gate" and "Per-surface" tables below: `conformance_api`, Unreal's `e2e_api` / `e2e_check`, the 22 examples, `check_m3`.
* **Void:** every Kit run made on a dev session after its second reload before commit 547b98b (the raster RGB was black; `README_dev_session.md`): the first
  conformance run of this round (30 PASS / 4 FAIL, luma 0.0), the first `check_m3` lamp A/B and the first night-mean A/Bs.
* **Never run as a cold start on the final code:** any of the dev-session rows; the full `check_m3` with the shipped dusk-versus-night bar (see below);
  the timing bars on a quiet GPU.

The RTX 3090 was shared with the owner's other project (3 to 8 concurrent Blender GPU jobs, 3 to 21 GiB, 96 to 100 % utilisation). Kit died of
`ERROR_OUT_OF_DEVICE_MEMORY` about ten times in the final gate batches and the capture GPU guard refused products that no longer fit; every such death was retried
after a restart, and a refusal is quoted as a guard line, not counted as a client defect. The owner kept the Blender jobs and accepted the quiet-GPU runs for
everything GPU-heavy.

## Final gate (final code, dev session, 2026-12-11)

| Gate | Result | Numbers | Log (`out/kitgate/`) |
|---|---|---|---|
| Unreal `e2e_api.py` labels, unchanged, port 2470 | **PASS** (all rows) | instance frames 60 of 60, 358 label rows, 0 missing / 0 area mismatches, taxi named in 60 of 60, road 26.7 % / sidewalk 7.8 %, a path-traced frame, walker labelled and dressed | `F/e2e_api_labels.log` |
| Unreal `e2e_api.py` actors / wheels / lamps | **PASS** (all rows) | 22 vehicles + 24 walkers spawned, 18 and 21 moved, 32 API actors in the labels; taxi wheel hub share 0.968 / 0.976; taxi / SUV headlamps lit (8,570 / 17,697 px at 4x median) | `F/e2e_api_{actors,wheels,lamps}.log` |
| Unreal `e2e_check.py` | **PASS** (exit 0) | 72 files, 50 ticks, mean tick 7.83 s | `F/e2e_check.log` |
| `PythonAPI/examples` (22 scripts, incl. `find_buildings`, `t_*`, `d_*`) | **22 / 22 exit 0** | `first_frame.py` gained `--host` / `--port` for this run (defaults unchanged); `tutorials/segmentation.py` first hit a 600 s timeout under 100 % GPU load and passed on a longer limit | `F/ex_*.log` |
| `conformance_api.py --no-large` | **34 PASS / 0 FAIL / 2 UNSUPPORTED (expected) / 1 SKIPPED** of 37 | table below; the skipped row is the 4000x2200 / 8192x8192 capture, above the owner's 1920x1080 cap on the shared GPU | `M3Close/conformance_api_final.log`, `M3Close/conf_matrix/` |
| `check_m3.py` full (`--aa fxaa`, node `sharp`, multiview and replay-look, `--no-regressions`) | **47 passed / 0 failed / 3 skipped** (51 checks), run 2; run 1 of the same code read 46 / 1 / 3 | median 39.3 / 35.7 / 22.9 / 16.3; mean of Y < 100 35.3 / 32.0 / 30.2 / 24.1; closest EV to a clamp 0.44 (dusk `dome_k` 0.18); lamp A/B pavement +29.4, road +4.3, beams +14.8 / +6.8 / +3.0; replay look 10/10. Run 1's one failure, `replay_look: film.Grain` (0.0033 added vs 0.0081 calibrated), did not reproduce (replay stage alone 3 / 3, run 2 at 0.0115); cause unknown, not attributed to GPU load. The 3 skips are the two nested regressions and the tick-vs-M2 line | `M3Close/check_m3_final_run1.log`, `check_m3_final2.log` |
| `check_m3.py` shipped ordering bars alone (`--luma-only --night-ab`) | 3 / 3 PASS | median 39.4 / 33.6 / 22.8 / 16.3; full-frame mean 62.5 / 49.7 / 35.9; dusk 30.2 > night 24.1 on Y < 100 (gap 6.1). Run 2 used an earlier version of the last bar (all pairs, gap >= 1.5); no full run with the shipped bar | `M3Close/check_m3_final_bar.log` |
| Actors (`check_actors_parity.py`, rows 16, 20, 21, 24, 27, 68, 69) | pass (21/21) | lamps day and night 8/8 with 0 ticks of lag, no static lens in 36 car-cycles, trains 4/4, boxes 2/2, walkers 3/3, run clip 1/1, glass 2/2, lamp cost 4.48 ms p50 | `out/spikes/actors_parity/FINAL.md` |

## Per-surface table (`conformance_api.py --no-large`, final run, 1280x720)

| # | Surface | Result | Evidence |
|---|---|---|---|
| 1 | Client | PASS | core 0.1.0, client 0.3.0, renderer omniverse serving rgb, semantic, instance, depth, labels |
| 2 | World settings (apply/get) | PASS | synchronous, dt 0.05 |
| 3 | Map queries | PASS | junction arms 4, 33 spawn points, surface asphalt, walk route 87.3 m / 9 points |
| 4 | wait_until_loaded | PASS | loaded, 23 tiles |
| 5 | World.tick | PASS | frame advances by one |
| 6 | get_snapshot | PASS | frame, time and 20 actors |
| 7 | spawn_actor / Actor | PASS | alive, bbox, velocity, `set_transform` |
| 8 | Vehicle.apply_control | PASS | 3.38 m/s after 24 ticks |
| 9 | Vehicle.set_autopilot | PASS | 3.42 m in 200 ticks, 6.93 m/s |
| 10 | Walker.apply_control | PASS | 1.68 m in 24 ticks |
| 11 | WalkerAIController | PASS | route of 7 points, state `walking` |
| 12 | sensor.camera.rgb | PASS | 1280x720, 3,686,400 bytes |
| 13 | sensor.camera.depth | PASS | `depth_max` 1000 m, sky 0.0 % |
| 14 | semantic segmentation (+ image_size, sensor_tick) | PASS | 640x360, 3 frames in 12 ticks at `sensor_tick` 0.2, 37 classes |
| 15 | instance segmentation | PASS | 7 rows, 100.00 % of nonzero pixels in a row, wrong-area 0 |
| 16 | bounding boxes | PASS | 7 rows, 37 classes |
| 17 | bounding boxes (amodal) | UNSUPPORTED (expected) | `hello` amodal false, the documented default; `--amodal-cuboid` opts in |
| 18 | set_weather API round trip | PASS | night then restored day |
| 19 | instance decode + ObjectLabel fields | PASS | id = code x 5029001 mod 2^24 equals `instance_ids()` |
| 20 | labels after the camera moved (single group) | PASS | parked actor row kept at every pose |
| 21 | labels with three capture groups in one tick | PASS | no empty rows on any tick; tick seconds 7.68 / 1.12 / 1.37 / 2.45 (first tick excluded from the 3 s bar) |
| 22 | set_weather presets, auto exposure | PASS | median luma 38 / 32 / 23 / 16, mean of Y < 100 37.3 / 34.0 / 29.8 / 24.4 (shipped bars) |
| 23 | set_weather presets, manual exposure | PASS | median 42 / 42 / 23 / 14, mean 60.8 / 64.8 / 43.3 / 31.8 |
| 24 | set_weather rain | UNSUPPORTED (expected) | rain parsed, not drawn by decision (mean abs diff 0.93, frame noise ~1) |
| 25 | set_weather bad time_of_day | PASS | `bad_weather` |
| 26 | exposure_compensation +1 EV ~ 2x | PASS | linear +1 EV 1.87x, -1 EV 0.48x |
| 27 | exposure_mode auto vs manual (night) | PASS | median 15.0 auto vs 14.0 manual, manual range 0.00 |
| 28 | camera attribute fov | PASS | bbox ratio 1.735 (pinhole 1.732) |
| 29 | camera attribute min_pixels | PASS | no row under 4000 px kept |
| 30 | render_mode / samples_per_pixel | PASS | path-traced 256 spp vs raster, mean abs diff 6.43; forwarded to the renderer |
| 31 | depth_max / sky value | PASS | 1000 m with renderer far 20000; float32 (720, 1280) |
| 32 | start_take / stop_take | PASS | 59 camera and body rows in 2.00 s |
| 33 | World.tick timing (sync) | PASS | rgb p50 332 ms, p95 339 ms |
| 34 | large captures (4000x2200, 8192x8192) | SKIPPED | `--no-large`: above the 1920x1080 cap on the shared GPU; `conformance_sizes.py` and the quiet `check_outputs_parity` run cover it |
| 35 | needs_renderer (no renderer attached) | PASS | second core with no renderer |
| 36 | asynchronous mode | PASS | `tick()` raises `not_synchronous`; 30 rgb frames in 12 s, timestamps monotonic |
| 37 | wait_until_loaded outside the stage block | PASS | Times Square, 5.5 s, frame saved |

## Superseded runs (kept so the numbers are not mistaken for current ones)

| Run | Result | Why superseded |
|---|---|---|
| 2026-12-08, earlier client | 31 PASS / 3 FAIL / 3 UNSUPPORTED | before the pose-change fix and the `render_mode` forwarding |
| cold start, GPU shared, 2026-12-10 | 32 PASS / 3 FAIL / 2 UNSUPPORTED | the three-group tick time (3.2 to 3.8 s vs 3 s; the criterion now excludes the first tick), the large-capture row (guard refusal under foreign load) and the async row after it |
| dev session, 2026-12-10 | 27 PASS / 2 UNSUPPORTED, then Kit died (OOM in the 8192x8192 tile) | the row's capture; `--no-large` now skips it |
| dev session after two reloads, 2026-12-11 | 30 PASS / 4 FAIL, luma 0.0 | measured the black-raster session defect, not the harness (fixed in 547b98b) |
| `F/` batch, 2026-12-11 | 32 PASS / 3 FAIL | the large row wedged Kit; the async and outside-block FAILs followed from the dead renderer |

## What changed in the client since the 2026-12-08 run

* **F1 (labels empty after a pose change)** is fixed: matrix row 20 "labels after the
  camera moved" and `check_pose_change` (14/14) pass; row 21 (three groups) keeps every row on every tick
  (`instance_unknown_px` 0 to 2981 of 113,614). Its only criterion is the tick time (the first tick excluded, see the three-group bullet below).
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
* **`check_m3` mean-luma ordering** (closed 2026-12-11): the `high` tier no longer writes the table's RTX values, the night dome's channel swap in
  `sky_presets.py` is fixed and the EXR regenerated, and the dusk `dome_k` was refit 0.30 -> 0.18. The cold runs of 2026-12-10 read 37/3/0 and
  44/2/3 (mean ordering and the no-pinned-EV bar). On the final code the check reads 47 passed / 0 failed / 3 skipped: the ordering is the median ordering
  (39.3 / 35.7 / 22.9 / 16.3), a full-frame mean for day > golden > dusk and dusk > night on the mean of the pixels below Y = 100, because night's lit
  windows and lamps make its full-frame mean equal to dusk's (`README_M3.md` section 9). `conformance_api` uses the same bars.
* **`check_m3`'s replay stage** needs the node module `sharp` (resolved from `tools/assets` or `NODE_PATH`): without it the stage is now
  SKIPPED with that reason instead of failing five runs; `--node-path` / `$VALDRADA_NODE_PATH` supply it.
* **Harness**: every check fails fast when its core dies (an external `pkill -f serve.mjs` once left a check waiting for 50 minutes);
  checks honour `VALDRADA_KIT_DEV=1` (`kit_dev.install`, persistent renderer) and their `--aa` choices follow `kit_host`
  (`off|taa|fxaa|dlss|dlaa`, kit_host's default is now `fxaa`; the checks keep `off`).

## Not verified (state plainly)

* **No cold start of the final code.** The final gate is a dev-session run on a shared GPU (owner decision: no more cold starts). It shows the code path works on
  a healthy renderer; it does not show that a cold start works.
* **The full `check_m3` with the shipped dusk-versus-night bar** was not run end to end (about 50 minutes of Kit); the 47 / 0 / 3 run used the earlier all-pairs
  Y < 100 bar, and the shipped bar passed 3 / 3 alone on the same data.
* **The single `film.Grain` failure** of run 1 has no known cause.
* **Timing bars on a quiet GPU with the final code** (`check_m2` +30 ms, `check_pose_change` 1.5 s, the three-group 3 s): the 30/31 and 14/14 are from the
  2026-12-10 03:27 to 04:04 UTC quiet runs; final-code timings move with the foreign load (tick p50 0.91 s quiet, 1.55 s beside Blender jobs).
* **The large-capture row** of `conformance_api` (4000x2200 and 8192x8192) is SKIPPED on the final code; large sizes are accepted from `check_outputs_parity`
  97/97 (cold, quiet GPU, `--aa off`, before the FXAA default).
* **Unreal itself was never run.** `e2e_api.py` and `e2e_check.py` are Python-API gates pointed at the Omniverse client; no Unreal capture exists to compare.
* The dev-session Kit accumulates GPU memory over reloads and OOM'd earlier than a cold start; its numbers are functional evidence only.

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
