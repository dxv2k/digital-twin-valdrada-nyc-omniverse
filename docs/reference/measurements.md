---
title: Measurements
kind: reference
---

# Measurements

Numbers measured on the Omniverse renderer, the core and the acceptance checks. Each row states its condition and the
file that records it; where it states none, these defaults apply: one RTX 3090 24 GB, Kit 106.5 / Isaac Sim 4.5.0 in
`valdrada-omniverse:4.5.0`, 1280 × 720 captures, AA off and DLSS 0, one Kit process at a time. The reports named
`README_M*.md`, `s1_report.md` to `s4_report.md` and the census reports are in `docs/reports/`; the `check_*.py` files are in
`renderer/tests/`; the spike scripts are in `renderer/experiments/spikes/`.

```mermaid
sequenceDiagram
  participant S as script or check
  participant C as core
  participant R as Kit
  S->>C: world.tick
  C->>C: one step: traffic, walkers, signals, trains
  C->>R: render.state and render.capture
  R->>R: annotators, one orchestrator step
  R-->>C: planes plus renderer timing
  C-->>S: frame and timing
```

::: info Conditions
The rows were measured on different stages and at different settings: a synthetic spike stage, one tile, the 24-tile
block, 150 walkers, 634 vehicles. A `world.tick` row times the whole call: the core's simulation step, the state build,
the transport, the renderer's capture and the reply. A capture row times only the renderer's loop, from request to
reply.
:::

## Environment

| Item | Value |
|---|---|
| GPU | RTX 3090 24 GB |
| CPU / RAM | Xeon for the S1 rows (`docs/reports/s1_report.md`), Ryzen 5 2600 for the S3 rows (`docs/reports/s3_report.md`); the M0 to M3 and S4 reports do not name the CPU; 62 GB RAM |
| Kit | Isaac Sim 4.5.0, Kit 106.5, `omni.replicator.core-1.11.35`, `omni.syntheticdata-0.6.10`, `usdrt 7.5.1` |
| image | `valdrada-omniverse:4.5.0` |
| stage | 24-tile Harlem block around W 120th St & Amsterdam Ave unless the row names a spike stage or one tile |

## Tick latency

| Run | Condition | Ticks | p50 | p95 | Date / source |
|---|---|---:|---:|---:|---|
| M0, renderer-labelled ground | 24 tiles, rgb + depth + semantic, `rt_subframes 2`, no actors | 100 | 176 ms | 221 ms | 2026-12-03, `check_m0.py`, `docs/reports/README_M0.md`, proposal §12 |
| M0 + core ground fill | same scene, vehicles drawn, core fills ground, depth added to every semantic capture | 100 | 1,276 ms | 2,806 ms | 2026-12-04, `docs/reports/README_M0.md` |
| M1 vehicles | one group, `rt_subframes 1`, AA off, 634 live / 467 parked, frustum cull on | 200 | 216 ms | 334 ms | 2026-12-04, `docs/reports/README_M1.md` |
| M1 walkers | 150 ambient + one API walker, vehicles also on | 220 | 184.2 ms | 185.8 ms | 2026-12-04, `docs/reports/README_M1_walkers.md` |
| M3 environment | four presets, three API vehicles + parked truck, one fixed avenue view, rgb+semantic+depth, includes preset-switch ticks | 88 | 1,006 ms | 1,147 ms | 2026-12-07, `check_m3.py`, `docs/reports/README_M3.md` |
| M3 walkers | 150 ambient + one API walker, emission on | 220 | 199.0 ms | 201.0 ms | 2026-12-07, `check_m1_walkers.py`, `docs/reports/README_M3.md` |
| M3 walkers, emission off | same scene, `--no-night-emission` (earlier session) | 220 | 189.3 ms | 190.6 ms | `docs/reports/README_M3.md` §5.2 |
| S1 capture loop | spike stage, 300 vehicle refs, one product, AA off, `rt_subframes 2` | 100 | 123.9 ms | 131.1 ms | `docs/reports/s1_report.md` §2 |
| S3 write loop | 2,650 Fabric Sets + step + RGB readback, no core | 1,000 | 94.7 ms | 97.8 ms | `docs/reports/s3_report.md` §9.2 |
| S4 walker loop | 150 walkers, small stage, joint writes + step + readback | 600 | 105.6 ms | 113.9 ms | `docs/reports/s4_report.md` §4 |

Acceptance tallies: M0 baseline **9/9**, M0 with core ground fill **8/9**, M1 vehicles **9/11**, M1 walkers **12/12**,
M2 **30/31**, M3 **33 passed / 0 failed / 3 skipped** (the three skipped are the two nested regressions and
the tick-vs-M2 line, run separately). Checks run without Kit, on the host CPU: M1 vehicles **15/15**, M1 walkers
**20/20**, M3 env **24/24**. The failed M0 check is the 250 ms p95 bar; the two failed M1 checks are the 250 ms p95 bar and
the paint probe's pixel comparison; the failed M2 check is the +30 ms instance-cost target (+124.9 ms p95 in the 2026-12-08 re-measure, +102.7 ms p95 in the final run, `docs/reports/README_M2.md`).

The M0 ground-fill row includes the fill: **1,504 ms for 530,740 filled pixels** on the first tick; the first tick was
28,180 ms (its first capture step 14.5 s). After warm-up the renderer's capture was 157 ms (step 140 ms). The check's
250 ms p95 bar fails in that configuration (8/9 checks pass; frame, class and depth assertions pass).

M1 vehicles: the check's 250 ms p95 bar fails at 334 ms; the owner accepted 334 ms on 2026-12-04.

| Run | Ticks | Tick p50 | Tick p95 | Live vehicles | State block |
|---|---:|---:|---:|---:|---:|
| M1, the 200-tick run | 200 | 216 ms | 334 ms | 634 | 31.1 KiB |
| same scene, 60 ticks; a smaller region was requested but the check exported a misspelt variable, so the 300 m default applied | 60 | 219 ms | 287 ms | 634 | 31.4 KiB |

The 60-tick run is not comparable with the 200-tick one.

## M3 environment

Preset metrics from `check_m3.py` (2026-12-07, container `m3fin2`, core port 2220, full `out/usd/scene.usda`, one fixed
avenue view with three API vehicles and a parked truck, 1280 × 720, AA off, `rt_subframes 2`). Percentiles are true;
the first M3 run passed 0.5/0.95 to `np.percentile` and is superseded.

![The four presets on one avenue view, rendered at runtime from the core's env](/img/m3/m3-presets-2x2.jpg)

| Preset | Median Y | Mean Y | Metered EV | Key error (luma) |
|---|---:|---:|---:|---:|
| day | 39.3 | 63.4 | +0.540 | +1.1 |
| golden | 35.0 | 51.5 | −1.476 | +1.8 |
| dusk | 24.2 | 35.3 | −1.500 (min clamp) | +1.3 |
| night | 15.6 | 30.7 | −0.350 | +0.4 |

The same view on the final code (dev session, 2026-12-11, FXAA, `dome_k` golden 0.25 and dusk 0.18,
`check_m3.py --luma-only`):

| Preset | Median Y | Full-frame mean Y | Mean Y of pixels below 100 |
|---|---:|---:|---:|
| day | 39.4 | 62.5 | — |
| golden | 33.6 | 49.7 | — |
| dusk | 22.8 | 35.9 | 30.2 |
| night | 16.3 | 37.3 | 24.1 |

Night's lit windows and lamps lift its full-frame mean above dusk's, so night is not ordered by that mean. The metered
dusk EV on the `weather_time` view is −1.06 (−1.43 at `dome_k` 0.30). Source: `out/kitgate/M3Close/`, `docs/reports/README_M3.md` §9.
The first table is the original `dome_k` 0.7 / 0.55 run with AA off.

| Measurement | Value | Condition / source |
|---|---:|---|
| meter step (histogram + median) | p50 1.5 ms / p95 2.1 ms | 1280 × 720, stride-4 sample; budget 3 ms; `docs/reports/README_M3.md` §5.1 |
| preset switch | p50 133 ms / max 149 ms | 4,498 changed shader prims; budget 250 ms (the 100 ms bar fails) |
| emission switch | p50 121 ms / p95 137 ms | budget 250 ms |
| night overlay append | 1.5 s | stage open, once |
| lamp/beam update per capture | p50 2.2 / p95 2.7 ms | night, one camera; budget 20 ms |
| meter replay error | 0.000 EV | recorded EV/median series; convergence < 0.25 EV |
| 24-tick EV trace | last 12 EVs range 0.000, 0 direction flips | no sustained 2-cycle |
| camera-cut first delivered EV | 1.66 = final 1.66 | 3 warm passes on this cut |
| +1 EV / −1 EV | 2.0× / 0.47× | day, manual |
| auto exposure, lit / dark camera | EV +0.50 / +1.66 | day |
| night readability | p05 1.2, p50 15.6, p95 106.6, p99 177.8; fraction ≥ 40 = 0.269, ≥ 180 = 0.0084 | fixed view |
| rainy vs dry frame difference | 0.65 mean vs 0.83 same-view noise floor | night, manual exposure; rain undrawn |
| lamp A/B frame mean | off 19.7 → lamps 32.8 | fixed exposure, luma plane |
| pavement within 14 m of a lamp | +27.3 luma | lamps on vs off |
| road within 8 m of a lamp | +4.0 luma | asphalt albedo ≈ 0.05 |
| nearest vehicle beam, 9 m ahead | +16.4 luma (taxi), +7.0 (Lincoln), +3.2 (Mini) | bar 3 on the nearest vehicle |
| window pixels at night | 6.0 % of building pixels at Y ≥ 150 | lamps/beams off frame |

`check_env_host.py` (run on the host with `usd-core` and a stub `carb`, no Kit) passed **24/24** at the M3 run and passes **46/46** on the final code (the replay look added the rest). The 24 covered: sun strength conversion (`sunk` 2.5 to 945.5 lux), direction kept when omitted,
look precedence and re-application on a preset change, `film.Expo`, omitted fields keeping previous values, no-op
detection, moon at 45°, the dome scalar, edit-target restoration after an exception, stable lamp slots, lights-off
writing nothing, and the beam origin from the bbox. It was not run against a real replay in Kit.

## Where an M1 vehicle tick goes

200 measured ticks after 20 warm-up; `rt_subframes 1`, AA off, full stage.

| Segment | p50 | p95 | Source |
|---|---:|---:|---|
| Capture total | 100.5 ms | — | `docs/reports/README_M1.md` |
| — `rep.orchestrator.step` | 79.4 ms | — | `docs/reports/README_M1.md` |
| — frustum cull | 1.5 ms | — | `docs/reports/README_M1.md` |
| — annotator read | 4.2 ms | — | `docs/reports/README_M1.md` |
| — plane conversion | 9.1 ms | — | `docs/reports/README_M1.md` |
| Core / transport / state | 109 ms | 173 ms | `docs/reports/README_M1.md` |
| Vehicle pool apply (`m1state`) | 7.65 ms | 19.62 ms | `docs/reports/README_M1.md` |
| — writer | 3.55 ms | — | `docs/reports/README_M1.md` |
| — change filter | 0.53 ms | — | `docs/reports/README_M1.md` |
| — pose gather | 0.28 ms | — | `docs/reports/README_M1.md` |
| ATRK state block | 31.1 KiB | — | `docs/reports/README_M1.md` |
| Drawn / culled | 33 / 585 | — | `docs/reports/README_M1.md` |
| Poses changed / skipped | 24 / 10 of 33 drawn | — | `docs/reports/README_M1.md`, 1 mm / 0.01° gate |
| Pool prims | 816–832 slots | — | `docs/reports/README_M1.md`, no leak |

Walker run split: walker `on_state` **23.5 / 23.9 ms** (p50 / p95) for 150+ live walkers, vehicle pose 2.8 ms, capture
total 117.1 ms (step 97.2, read 3.7, convert 8.2), first tick 15.5 s, then 220–250 ms (`docs/reports/README_M1_walkers.md`).

```mermaid
xychart-beta
  title "M1 vehicle tick: p50 per segment (ms)"
  x-axis ["rep.orchestrator.step", "frustum cull", "annotator read", "plane conversion", "core, transport, state"]
  y-axis "ms" 0 --> 120
  bar [79.4, 1.5, 4.2, 9.1, 109]
```

The first four bars are parts of the 100.5 ms capture total; the core, transport and state segment is outside it.

## Capture and render costs

S1 measured the renderer's own loop at 1280 × 720 with RGB + depth + semantic, 100 ticks per configuration.

| Setting | Step p50 | Total p50 | Total p95 | Note |
|---|---:|---:|---:|---|
| AA off, `k = 0` | 62.5 ms | 115.9 ms | 160.2 ms | p95 outliers, ghosting |
| AA off, `k = 1` | 58.9 ms | 111.7 ms | 152.3 ms | ghost 0.15–0.28 |
| AA off, `k = 2` | 69.8 ms | 123.9 ms | 131.1 ms | chosen; ghost 0.022 |
| AA off, `k = 4` | 106.0 ms | 159.9 ms | 171.7 ms | ghost 0.006, over budget |
| Kit TAA, `k = 2` | 83.6 ms | 138.4 ms | 143.7 ms | ghost 0.516, visible smear |
| Kit TAA, `k = 4` | 118.2 ms | 172.6 ms | 178.6 ms | still smears |

```mermaid
xychart-beta
  title "S1 capture loop: total per tick (ms), bar p50, line p95"
  x-axis ["AA off k=0", "AA off k=1", "AA off k=2", "AA off k=4", "TAA k=2", "TAA k=4"]
  y-axis "ms" 0 --> 200
  bar [115.9, 111.7, 123.9, 159.9, 138.4, 172.6]
  line [160.2, 152.3, 131.1, 171.7, 143.7, 178.6]
```

| Measurement | Value | Condition / source |
|---|---:|---|
| cost per extra subframe | ~18 ms | S1 §2 |
| AA off saving | 8–18 ms of step time | S1 §2 |
| DLSS `execMode` 1 / 2 cost | +28 / +60 ms per step | S1 §2 |
| reprojection RMS | 0.334–0.357 px | 9 camera-facing probes, 900 samples per config, S1 §5 |
| reprojection p95 | 0.51–0.54 px | edge quantisation of the probe, S1 §5 |
| reprojection bias | −0.014 … +0.000 px | S1 §5 |
| reprojection max | 0.6–1.45 px | S1 §5 |
| ghost mean, TAA `k=2` | 0.516 | teleporting 3 m cube, S1 §4 |
| ghost mean, AA off `k=2` | 0.022 | same |
| instance-plane readback | 4.4 → 19.5 ms `get_data`, +1.4 ms conversion | adding `instance_id_segmentation` to the product at `k=1`, S1 §8 |

### Second product, first captures and memory

| Measurement | Value | Source |
|---|---:|---|
| first capture on a new render product | 1.260 s | S1 §2 |
| second product's first capture | 0.551 s | S1 §2 |
| product creation | 6.4 ms first, 20.1 ms second | S1 §2 |
| GPU memory before any product | 3,276 MiB (device 4,191 MiB) | S1 §2 |
| first product (rgb + depth + semantic) | +447 MiB | S1 §2 |
| second product | +284 MiB | S1 §2 |
| two products in one `step()`, `k=1` | 516.7 / 643.2 ms p50 total (two runs); step 443.2 / 562.7 ms | S1 §8 |
| two products toggled with `set_updates_enabled(False)` | annotators empty for all 100 ticks; one product stayed empty | S1 §8 |
| `SimulationApp` headless start | 9.6–15.4 s | S1 §2 |
| open one tile + trees + furniture + 300 vehicle refs | 428–478 s | S1 §2 |
| S3 anonymous stage build, 5,904 prims | 61.5 s | S3 §4 |
| M0 cold PSO / MDL compile | ~13 min with a cold `omni-cache` | `docs/reports/README_M0.md` |

## Pose write costs

S3: 500 vehicles × 5 prims + 150 walkers (2,650 written prims), per-tick p50/p95, 100 ticks.

| Method | Sets/tick | p50 | p95 | Usable |
|---|---:|---:|---:|---|
| plain USD `Sdf.ChangeBlock` | 5,300 | 128.19 ms | 137.99 ms | same-frame, ~13× over a 10 ms bar |
| Fabric `_localMatrix` | 2,650 | 13.57 ms | 14.43 ms | stable, hierarchy-preserving |
| Fabric `_worldPosition` + `_worldOrientation` | 5,300 | 14.13 ms | 15.99 ms | stable, absolute |
| `XFormPrim.set_world_poses(usd=False)` (warp) | 6 launches | 1.51 ms | 1.79 ms | not usable: bare `app.update()` deadlocks, long `rep.orchestrator.step` loops SIGSEGV |
| PointInstancer arrays | 14 | 1.10 ms | 1.40 ms | instances not drawn under the fast delegate |
| Fabric Sets + PointInstancer | 1,308 | 4.70 ms | 5.14 ms | time passes, PI wheels invisible |

| Measurement | Value | Condition / source |
|---|---:|---|
| shipping vehicle pool, Kit | 7.65 ms p50 / 19.62 ms p95 | 634 live, 33 drawn, Fabric, docs/reports/README_M1.md |
| vehicle pool, plain USD on the host | 7.75 ms p50 / 13.48 ms p95 | 490 vehicles, docs/reports/README_M1.md summary |
| vehicle pool, phase split on the host | gather 0.28 + filter 0.25 + writer 6.38 + lamps 0.30 ms | 197 states, docs/reports/README_M1.md |
| first Fabric attach | 377–461 ms for 633 prims | docs/reports/README_M1.md; 101 ms on 5 attaches amortised |
| 4500-Set wheel layout extrapolation | ~12 ms | 500 cars × 9 Sets, S3 §2 |
| 400 in-radius vehicles extrapolation | ~9.6 ms | same layout |
| per-attribute write, plain USD, run on the host | 91,582 writes over 200 ticks | docs/reports/README_M1.md host check |

## Walker skinning

S4: 150 walkers, small in-memory stage, 60 paired ON/OFF ticks per method.

| Method | Joint write p50 / p95 | Tick ON / OFF p50 | Added p50 / p95 |
|---|---:|---:|---:|
| Fabric `usdrt` arrays | 2.03 / 2.32 ms | 104.7 / 110.9 ms | −6.8 / −3.0 ms |
| plain USD arrays | 15.32 / 16.61 ms | 97.2 / 91.6 ms | +7.3 / +38.3 ms |

| Measurement | Value | Condition / source |
|---|---:|---|
| per-array Fabric cost | ~6.8 µs | 2.03 ms / 300 arrays, S4 §2 |
| same-frame pose IoU at phase 0.375 | 0.670 vs 0.451 for 0.625 | semantic plane, S4 §3 |
| same-frame pose IoU at phase 0.625 | 0.705 vs 0.452 for 0.375 | semantic plane, S4 §3 |
| semantic pixels differing between the two poses | 2,476 | S4 §3 |
| root-joint 1.5 m lift, crowd mask | 69,654 → 69,848 px; centroid 360.8 → 354.3 px; IoU 0.906 | S4 §3 |
| Fabric joint arrays, 150 walkers | 2.03 / 2.32 ms | inside the 15 ms added-cost bar, S4 §2 |
| walker pool, plain USD on the host, 534 walkers | 122.34 ms p50 / 162.79 ms p95 | `docs/reports/README_M1_walkers.md`, 530 ambient target |
| walker pool, phase split on the host | ~1,640 USD attribute writes per tick, two 66-element `Vt` arrays per walker | `docs/reports/README_M1_walkers.md` |

Full-scene walker check (`check_m1_walkers.py`, 2026-12-04, 20 warm-up + 220 measured ticks, 150 ambient + one API
walker, 12/12 checks):

| Measurement | Value |
|---|---:|
| ticks with rgb + semantic + depth | 220 / 220 |
| API walker's centre on a `pedestrian` pixel | 220 / 220 |
| depth at that pixel within 0.6 m | 220 / 220, median error −0.142 m |
| ambient pedestrian semantic share | 0.567 % of the image (car 0.00 %) |
| walker slots / active | 20–157, measured window 156–157 |
| RSS over 220 ticks | 16,414.72 → 16,414.72 MiB (+0.00 %) |
| GPU over 220 ticks | 8,938 → 9,002 MiB (+0.72 %) |
| `world.tick` | p50 184.2 / p95 185.8 ms |
| walker `on_state` | p50 23.5 / p95 23.9 ms |
| warm-up first tick | 15.5 s |

Walker pool check on the host (`check_walkers_pool_host.py`, 2026-12-04, 100 ticks, 530 ambient, 20/20 checks): 534 live walkers, 534
slots, 300 requests for a variant the pool does not hold substituted (0 drawn), pose error max 0.006 cm, yaw max 0.000°, one joint bit-equal
to `pose_at` (`dot 1.0`), stride 1.162 m vs expected 1.162 m (0.0 % over 6.03 cycles), lowest skinned point within
0.1 cm of the record's ground, root scale error 6.7e-16, 4,900 procedural skins over all 49 bodies (counts 76–122, no
substitution).

## Geometry and label checks

M1 vehicles, 200 measured ticks:

| Check | Result |
|---|---|
| depth at the projected box centre within 0.5 m | 158 / 168 not-occluded ticks = 94.0 % (bar 90 %) |
| depth error | median 0.200 m, p95 0.508 m, max 0.607 m |
| occluded ticks | 32, all by `vegetation` |
| blob centroid within 5 px (informational, not asserted) | 109 / 200 = 54.5 %; median 4.63 px, p95 14.14 px |
| projected centre inside its own blob | 74 % |
| ghost between consecutive ticks, AA off `k=1` | median 0.00 %, p95 0.13 %, max 19.4 % of the taxi area |
| wheel rotation read-back | 85.63 rad over 217 changing steps; 24.3 m travel |
| max steer | 0.600 rad |
| paint probe | same-colour respawn reused one prim path; different colours used different prims; `stale=0`, `repaints=0`; pixel comparison failed (bodily patches 15–26 levels in deep shade) |

The literal M1 5 px blob-centroid item is not met (54.5 %); the depth-geometry form is met at 94.0 %. The report treats
the blob number as informational until M2 instance labels exist.

Cross-cutting measured limitations:

| Measurement | Result | Source |
|---|---|---|
| depth-annotator frame | the S4 rig returned the previous capture through `distance_to_image_plane` while rgb/semantic were current; pose checks use the semantic plane. The effect on the API depth plane was not tested. | `docs/reports/s4_report.md` §3 |
| lamp re-tint after first draw | a primvar re-tint of a drawn prim did not refresh in RTX in S3's trials (1–2 frames); the first-draw lamp state is correct, later changes have no measured refresh path | `docs/reports/README_M1.md` |

## Ground fill

M0 full scene, 2026-12-04: 1,504 ms for 530,740 filled pixels on the first tick (spectator's 40 m oblique view). After
that run the fill cache landed.

`core/api/bench_ground_classes.mjs`, rerun 2026-12-05 on the same host, `--reps 2`, flat synthetic depth planes at
1280 × 720. The reference is the pre-cache implementation; both match pixel for pixel.

| View | Filled pixels | Core cold | Core warm p50 / p95 | Pre-cache cold | Pre-cache warm p50 / p95 | Differences |
|---|---:|---:|---:|---:|---:|---:|
| 3 m top-down | 921,600 | 181.2 ms | 65.7 / 65.7 ms | 1,031.3 ms | 967.5 / 967.5 ms | 0 |
| 25 m top-down | 921,600 | 6,084.7 ms | 5,934.2 / 5,934.2 ms | 5,930.3 ms | 5,793 / 5,793 ms | 0 |
| 80 m top-down | 858,051 | 8,210 ms | 8,510.5 / 8,510.5 ms | 8,168.6 ms | 8,338 / 8,338 ms | 0 |

The bench's world build was 6.9 s for 17 tiles. Filled counts the pixels whose class was 0 and got a ground class; the
top-down views are almost entirely ground, so nearly every pixel is filled. The 3 m view is the cached case; the 25 m
and 80 m views are not helped because almost every pixel is a new 5 cm cell.

| Measurement | Value | Source |
|---|---:|---|
| M0 ground field cost, 530,740 pixels | 1,504 ms | `docs/reports/README_M0.md` |
| bench 3 m, pre-cache vs core warm | 967.5 → 65.7 ms | 2026-12-05 bench |
| bench 25 m vs 80 m, core warm | 5,934.2 / 8,510.5 ms | 2026-12-05 bench |

## Semantic instance budget

M0/Kit stage accounting, `out/usd/scene.usda`:

| Measurement | Value | Source |
|---|---:|---|
| Kit's semantic uid table | 65,533 (`0xfffd`) | docs/reports/README_M0.md |
| full 24-tile stage instances | 137,774 (18,796 labelled prims + 118,978 PointInstancer instances) | docs/reports/README_M0.md |
| roof_structure | 90,406 instances (314 prims) | docs/reports/README_M0.md |
| after `fit_semantic_budget` | 47,368 instances | docs/reports/README_M0.md |
| ground label release | 1,523 prims: road 1,452, grass 24, terrain 24, sidewalk 23 | docs/reports/README_M0.md |
| full pass time | 11.6 s | docs/reports/README_M0.md |
| synthetic stage, 70,000 prims, all labelled | uid error (reproduces the empty capture) | docs/reports/README_M0.md |
| synthetic stage, 70,000 prims, 1,000 labelled | no uid error | docs/reports/README_M0.md |
| semantic filters set to `class: * & !roof_structure` | still overflows: uids allocated before filters | docs/reports/README_M0.md |
| M1 actors added | about 1,300 | performance-and-limits |

## Long-run stability

| Run | Duration | RSS | GPU | Prims / slots | Source |
|---|---:|---|---|---|---|
| S3 Fabric `_localMatrix` | 1,000 ticks | 14,037.8 → 14,099.0 MiB (+0.44 %); +0.004 % after tick 100 | 4,143 → 4,170 MiB (+0.65 %), then flat | 8,871 USD / 8,872 Fabric, constant | `docs/reports/s3_report.md` §9.2 |
| S4 Fabric joints | 600 ticks | 16,037.12 → 16,037.36 MiB (+0.002 %) | 5,758 MiB, samples 5,731–5,758 | 6,085 USD / 6,086 Fabric, constant | `docs/reports/s4_report.md` §4 |
| M1 vehicles | 200 measured ticks | not sampled per tick | not sampled | 816–832 slots, `stale=0`, `repaints=0` | docs/reports/README_M1.md |
| M1 walkers | 220 ticks | 16,414.72 → 16,414.72 MiB (+0.00 %) | 8,938 → 9,002 MiB (+0.72 %) | 20–157 slots, active max 157 | docs/reports/README_M1_walkers.md |

## Whole-city streaming (`--stream`)

Kit (Isaac Sim 4.5), RTX 3090 24 GB, 1280 × 720, 2026-12-13. Evidence in `out/spikes/stream/` (gitignored):
`e2e_fix2.log` (the final code, `--park` on, pedestrians and API vehicles drawn), `e2e_run10_walkers_fixedpool.log` and
`e2e_v_noactors.log` (older runs, before `--park`; run 10 had pedestrians on through a fixed pool of 240 slots),
`probes_final3.log`, `stream_probes.json` and `compare/`; earlier runs with pedestrians off are `e2e_run7_2laps.log` and
`e2e_run8_actors.log`. Everything else on this page describes the 24-tile block; these rows describe the opt-in stream
mode. The explanation and the limits are in [How the whole city loads in Omniverse](/explanation/omniverse-streaming).

| Item | Value | Source |
|---|---|---|
| Places and teleports | seven places twice around, 14 consecutive teleports, every capture drawn, pedestrians drawn and labelled at every place | `e2e_fix2.log` |
| `wait_until_loaded` after a fresh teleport, actors drawn, `--park` (default) | first place 137.6 s, then 17.1 to 45.3 s over the 13 later teleports; first capture 14.0 s at the first place, then 38.3 to 62.3 s | `e2e_fix2.log` |
| The same before `--park`, actors drawn | 123.8 to 214.0 s over the 14 teleports | `e2e_run10_walkers_fixedpool.log` |
| The same before `--park`, no actors | 65.2 to 74.9 s (four places) | `e2e_v_noactors.log` |
| Tiles in at the seven places (run 7) | 11 to 23 near, 41 to 64 far | `e2e_run7_2laps.log` |
| Renderer RAM | 12.95 to 16.05 GiB at the seven places (11.97 GiB at attach); before `--park` 13.93 to 15.23 GiB | `e2e_fix2.log`; `e2e_run10_walkers_fixedpool.log` |
| GPU memory | 10,125 MiB at the first place, 19,829 MiB after the 14 teleports (peak 19,838 MiB); before `--park` 10,217 to 15,543 MiB | `e2e_fix2.log`; `e2e_run10_walkers_fixedpool.log` |
| Stage open | 5.9 s (nothing is loaded) | `e2e_run7_2laps.log` |
| API vehicle 12 m ahead drawn | 14 of 14 | `e2e_fix2.log` |
| Two cameras in one tick (Lower Manhattan and Times Square) | both views city; 73.8 s (87.5 s before `--park`) | `e2e_fix2.log`; `e2e_run10_walkers_fixedpool.log` |
| Night at Times Square | tiles reload as `_night`; frame changes (mean 47 → 89), still city | `e2e_fix2.log` |
| Depth error at about 31 km from the origin (M7) | 0.0014, 0.0004 and 0.0009 m mean over three poses | `probes_final3.log` |
| Streamed against the static block at Harlem (M6) | class agreement 99.99 to 100 % on four poses, depth difference 0.000 m; colour difference 0.00, 0.00, 2.23, 2.40 /255 against a 1.4 bar | `stream_probes.json` |
| Streamed against the static block, four views (compare run) | classes 98.9 to 100 %, depth within 0.045 m | `compare/compare.json` |
| RAM and GPU per tile (M5) | 0.004 to 0.006 GiB RAM, 0.015 to 0.017 GiB GPU | `stream_probes.json` |
| 1,000-tick leak probe, 25 tiles in (M8) | RSS +0.86 %, GPU +1.29 % (bars +1 % and +1.5 %): passes | `probes_final3.log` |
| Stall per tile batch (M3) | up to 0.74 s a batch; a ring of 21 tiles in 58.4 s (54.2 s with the layers opened ahead) against bars of 0.5 s and 30 s | `stream_probes.json` |
| Time to a drawn tile (M4) | 18.6 s against a 5 s bar | `stream_probes.json` |
| Uid table (M2) | 12,299 empty, 26,667 after the first ring, unchanged after it unloaded, 13,462 in a new product; one recycle in three A↔B cycles, 0 failed captures | `stream_probes.json` |

Pedestrians were off in runs 7 and 8. With an unbounded pool the GPU reached 23.2 GiB after six teleports and captures
failed; the pool is now fixed at 240 slots (`--stream-walker-slots`).

## Rendering quality and segmentation (S2)

One tile `2_-6`, two 1280 × 720 cameras, five authoring layouts; reference masks from layout D (plain references) and a
depth ground truth.

| Layout | Roof clutter recall (29,058 px) | Trees recall (470,109 px) | Lamps recall (1,429 px) | Hydrants recall (199 px) |
|---|---:|---:|---:|---:|
| A — current export | 0.000 (not drawn) | 0.979 air / 0.998 street | 0.992 / 0.997 | 1.000 / 1.000 |
| B — prototypes under instancer | 0.000 | 0.0001 (nothing drawn) | 0.000 | 0.000 |
| C — native instancing | 0.010 (drawn, unlabelled) | 0.0155 air / 0.0076 street | 0.000 | 0.000 |
| D — plain references | 1.0 by definition | 1.0 | 1.0 | 1.0 |
| E — A with `def` prototypes | not rendered | — | — | — |

| Measurement | Value | Source |
|---|---:|---|
| D depth ground truth, roof / trees air / trees street | 0.948 precision 0.913; 0.987 / 0.987; 0.999 / 0.999 | docs/reports/s2_report.md §4 |
| frame time, two cameras, layouts A / B / C / D | 475 / 774 / 635 / 607 ms | docs/reports/s2_report.md §4 |
| stage open + load, A / B / C / D | 5.6 / 5.5 / 7.7 / 6.6 s | docs/reports/s2_report.md §4 |
| prims with proxies, A / C / D | 2,483 / 7,372 / 42,672 | docs/reports/s2_report.md §4 |
| tile USD size, A / C / D | 0.50 MB / 3.77 MB / 3.59 MB text; 66 KB / 0.82 MB / 0.82 MB crate | docs/reports/s2_report.md §4 |
| 24-tile block, A / C / D | ≈12 MB / ≈90 MB / ≈86 MB text; 1.6 / 20 / 20 MB crate | docs/reports/s2_report.md §4 |
| tree instance ids, layout A | 90 ids resolving to 24 distinct props (ids name the prototype part) | docs/reports/s2_report.md §4 |
| tree instance ids, layout C/D | 86/89 ids resolving to 37/36 distinct props (the instance prim is in the path) | docs/reports/s2_report.md §4 |

## M0 acceptance and semantic shares

2026-12-03 baseline (renderer-labelled ground): 9 of 9 checks; tick p50 176 ms, p95 221 ms; first-frame shares road
49.8 %, building 32.5 %, vegetation 8.2 %, sidewalk 7.2 % of 921,600 pixels.

2026-12-04 full-scene run with core ground fill: 8 of 9 checks (the 250 ms p95 bar fails); shares:

| Class | Shares | M0 baseline |
|---|---:|---:|
| road | 46.89 % | 49.8 % |
| building | 32.47 % | 32.5 % |
| vegetation | 8.14 % | 8.2 % |
| sidewalk | 7.57 % | 7.2 % |
| gutter | 2.03 % | — |
| curb | 1.15 % | — |
| plaza | 0.84 % | — |
| terrain | 0.25 % | — |
| footpath | 0.01 % | — |
| grass | 0.00 % | — |

## Asset and stage counts

| Item | Count | Source |
|---|---:|---|
| vehicle prototypes (`out/usd/vehicles/*.usda`) | 33 | `out/usd/vehicles/README.md` |
| Rocketbox walker layers (`out/usd/walkers/*.usda`) | 49 | `out/usd/walkers/NOTICE.md` |
| export tiles (`out/usd/city/*.usda` tile layers) | 24 | `out/usd/city/city.usda` customLayerData: `tileCount 24` |
| vehicle prototypes in the fleet manifest | 33 kinds, 1,587,891 triangles, 147 PNG textures, 69.4 MB | `out/usd/vehicles/README.md` |
| walker variants in the hello | 86 (37 peds24 outfits + 49 Rocketbox bodies) | docs/reports/README_M1_walkers.md |
| walker variants with the photoreal crowd | 86; procedural run: 1 blueprint | `core/api/session.mjs` |
| vehicle kinds in the M1 hello run | 23 | docs/reports/README_M1.md, check run on the host |
| semantic classes | 37 (18 things) | `renderer/semantic_classes.json` |
| out/usd size, city / vehicles / walkers | 270.9 MB / 237.3 MB / 303.2 MB (decimal, the byte counts of [Conversion tables](/reference/conversion-tables) §12) | `out/usd/` on this checkout |
| near tiles / far tiles in the compiled city | 3,532 / 261 | `data/tiles/t_*.bin`, `data/tiles/far_*.bin` |
| M0 tile prims per tile (measured stage) | 254 buildings, 222 materials, 564 trees | docs/reports/s1_report.md fixture |

## Related

- [Render protocol](/reference/render-protocol) — the settings named here.
- [Omniverse client modules](/reference/omniverse-client) — the code map; the checks are in [Omniverse client API](/reference/omniverse-client-api) and the flags in [CLI and environment](/reference/cli-and-env).
- [USD scene layout](/reference/usd-scene-layout) — the stage these runs open.
- [Explanation: Omniverse status and risks](/explanation/omniverse-status-and-risks).
