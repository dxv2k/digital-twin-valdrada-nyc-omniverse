---
title: Omniverse status and open risks
kind: explanation
---

# Omniverse status and open risks

The Omniverse renderer (`renderer/`, Isaac Sim 4.5 / Kit 106.5) is built through milestone M4, with M5 and M6 partly built. Below, per milestone: the checks that ran, their numbers, what failed and what was never run. Numbers from different scenes are not ranked against each other.

| Milestone | Result | Section |
|---|---|---|
| M0 link, load, three planes | 9/9 (8/9 with the core's ground fill) | [M0](#m0-link-load-and-three-planes) |
| M1 vehicles and walkers | vehicles 3 of 4 acceptance items, walkers 12/12 | [M1](#m1-vehicles-partly-met-walkers-passed) |
| M2 instance ids and labels | 30/31 | [M2 to M6](#m2-to-m6-what-is-built) |
| M3 environment | 47 passed, 0 failed, 3 skipped | [M3](#m3-presets-exposure-and-what-is-not-guarded) |
| M4 whole city, opt-in `--stream` | built, 5 of 13 probes failing | [M2 to M6](#m2-to-m6-what-is-built) |
| M5 launcher, conformance matrix, dev session | partly built | [M2 to M6](#m2-to-m6-what-is-built) |
| M6 options: path tracing, guides, trains, run clip | built, rain undrawn | [M2 to M6](#m2-to-m6-what-is-built) |

| Where the evidence is | Files |
|---|---|
| milestone definitions | section 8.2 of `docs/specs/omniverse-renderer-proposal.md` |
| milestone results | `docs/reports/README_M0.md`, `docs/reports/README_M1.md`, `docs/reports/README_M1_walkers.md`, `docs/reports/README_M2.md`, `docs/reports/README_M3.md`, `docs/reports/README_conformance.md` |
| dev-session runs | `docs/reports/README_dev_session.md` |
| spikes | the four reports `docs/reports/s1_report.md` to `docs/reports/s4_report.md` (scripts in `renderer/experiments/spikes/`) |
| gate logs (both folders are gitignored) | `out/kitgate/` (table: `RESULTS.md`), `out/spikes/actors_parity/` |

## Three kinds of evidence

| Kind | Meaning |
|---|---|
| Cold start, quiet GPU | A Kit run that began with a fresh process while nothing else used the GPU. This is the accepted evidence. Every such run dates from 2026-12-10 or earlier code. |
| Dev session | The persistent Kit of [Iterate with the dev-kit session](/how-to/iterate-with-the-dev-kit-session). Functional evidence only. The final code (2026-12-11) was measured here, on a healthy renderer and a GPU that other jobs shared. |
| Host | A `usd-core` check with no Kit. |

The RTX 3090 is shared with other work, so the owner skipped the final cold-start re-runs and accepted the earlier quiet-GPU results. [Evidence on the final code](#evidence-on-the-final-code) lists which result is which.

## Where one tick spends its time

```mermaid
flowchart LR
  T["world.tick()<br/>216 ms p50, 334 ms p95"]
  A["core step, state build,<br/>transport, renderer applies state<br/>109 ms p50, 173 ms p95"]
  B["capture<br/>100.5 ms p50"]
  B1["orchestrator.step<br/>79.4 ms"]
  B2["frustum cull<br/>1.5 ms"]
  B3["annotator read<br/>4.2 ms"]
  B4["plane conversion<br/>9.1 ms"]
  T --> A --> B
  B --> B1
  B --> B2
  B --> B3
  B --> B4
```

M1 vehicle run: 634 vehicles and 520 walkers, 200 ticks. The 109 ms covers the core's step, building the state, the transport and the renderer applying it. The network hop alone was not measured. The owner accepted the 334 ms p95 (below).

## M0: link, load and three planes

M0 passed 9 of 9 checks on 2026-12-03 with the renderer's own ground labels: hello, `render.load`, `world.wait_until_loaded`, 100 synchronous ticks, and RGB, depth and semantic planes at 1280 x 720. Tick p50 was 176 ms and p95 221 ms (bar: 250 ms). No actors were drawn. Semantic shares: road 49.8 %, building 32.5 %, vegetation 8.2 %, sidewalk 7.2 %.

The same check with the core's ground fill (2026-12-04) passed 8 of 9. The class and depth checks passed; the plane gained gutter, plaza and footpath (road 46.89 %, sidewalk 7.57 %, gutter 2.03 %, plaza 0.84 %, footpath 0.01 %). The failing check was the tick budget: p50 1,276 ms, p95 2,806 ms, with the fill costing 1,504 ms for 530,740 pixels on the first tick and the first tick at 28,180 ms. The core's fill was charged to a synchronous tick that had no budget for it.

M0 also produced a failure that took time to find: every capture came back empty. Kit's semantic instance mapping numbers each semantic instance with a uint16 uid and stops at 65,533. The 24-tile stage needs 137,774 uids. The node logged an overflow, produced no label map, and every annotator returned empty buffers. Releasing the `roof_structure` labels (90,406 uids) in the session layer brought the stage to 47,368 uids and the captures back. A synthetic 70,000-instance stage reproduced the symptom; changing the camera, the product or the step arguments did not. See [Fix empty semantic captures](/how-to/fix-empty-semantic-captures).

## M1: vehicles partly met, walkers passed

The vehicle pool draws the core's road users on pooled prims with body poses, wheel spin, paint, lamp state, semantic labels and a frustum cull.

| M1 vehicle acceptance item | Result |
|---|---|
| frames delivered | 200 of 200 |
| depth geometry of the driven taxi | within 0.5 m on 94.0 % of not-occluded ticks (158 of 168); met |
| wheels | 85.63 rad turned over 217 steps; met |
| prim pool | 816-832 slots, no leak, `stale_paint = 0`, no repaints; pool write 7.65 ms p50 / 19.62 ms p95 against a 10 ms bar; met |
| tick | p50 216 ms, p95 334 ms against a 250 ms p95 bar; not met, accepted by the owner on 2026-12-04 |

| M1 vehicle run: the rest of the check | Result |
|---|---|
| checks passed | 9 of the check's 11 |
| failed: p95 bar | 334 ms against 250 ms (accepted by the owner, above) |
| failed: paint/recycle probe's pixel comparison | the pool invariants it watches held: same-colour reuse kept its prim, a new colour took a different prim, `stale = 0`, `repaints = 0`. The sampled body patches sat in deep shade, so pixel magnitudes could not separate them. The probe is an extra check, not one of the four acceptance items |
| informational: 5 px blob identity | the taxi's projected centre was within 5 px on 54.5 % of ticks (median error 4.63 px). The measure conflates occlusion, merging and queued cars. Instance labels, served since M2, separate them, but this run predates them |

The 120 m core region the run asked for did not apply: the run exported the misspelt `VALDADA_RENDER_RADIUS`, which the core ignores, so the 300 m default held. The actor set stayed at 634, and the 60-tick p95 of 287 ms is not comparable with the 200-tick run.

| M1 walker run (220 synchronous ticks, 150+ live walkers, vehicles on) | Result |
|---|---|
| Kit checks | 12 of 12 passed; every tick delivered RGB, semantic and depth |
| stationary API walker's projected centre on a `pedestrian` pixel | 220 of 220 ticks |
| its depth within 0.6 m | 220 of 220 ticks, median -0.142 m |
| pedestrians' share of the frame | 0.567 % |
| memory | RSS stayed at 16,414.72 MiB; GPU memory rose 0.72 % |
| tick | p50 184.2 ms, p95 185.8 ms; the scene and camera differ from the vehicle run, so these ticks do not show an improvement of the vehicle p95 |

## The spikes

| Spike | Question | Result | Consequence |
|---|---|---|---|
| S1 | synchronous capture loop | passed with AA off, `rt_subframes = 2`: total p50 123.9 ms / p95 131.1 ms, no lag for prim transforms or a camera pose, projection RMS 0.336 px, ghost ratio 0.022. A second render product in one `step()` cost +396 to +522 ms; pausing a product (`set_updates_enabled(False)`) starved its annotators permanently; switching a product's camera returned one stale frame | one product, never paused, camera groups served in sequence |
| S2 | segmentation of point-instanced objects | failed on the export as it stood. Trees, lamps and hydrants labelled at 99-100 % of their pixels; rooftop clutter at 0 % because its prototypes were abstract `class` prims, which RTX never draws. The fix (`def` instead of `class`) is in `tile_to_usd.py`. The same roof geometry as `def` labelled at 91-95 % against depth ground truth; the fixed layout itself was composed, not rendered, so that figure is an extrapolation | point-instanced trees cannot be told apart by instance id (ids identify the prototype's mesh part), so road users are never point instances |
| S3 | per-tick pose throughput | failed the 10 ms criterion: the stable direct-Fabric `_localMatrix` path took 14.0 ms p50 for 2,650 sets; the layout that animates wheels needs 4,500 sets, extrapolated at about 12 ms for 500 vehicles. The fast `XFormPrim` warp path (1.51 ms) deadlocks on a bare `app.update()` and a 1,000-tick loop SIGSEGVs in `rep.orchestrator.step`. The stable path's 1,000-tick leak check passed (RSS +0.44 %, GPU +0.65 %). Wheel steer was never exercised on the marker probe and the real-tyre pixel test was inconclusive | stable path shipped; steering visibility is inferred from the transform path |
| S4 | live walker skinning | passed: Fabric joint arrays 2.03 ms p50 / 2.32 ms p95 for 150 walkers against 15 ms; pose matched the sampled phase on the semantic plane in both write orders and both write paths; 600 ticks, no leak. Plain USD cost 15.32 ms | Fabric arrays shipped. The depth annotator returned the previous capture in the S4 rig (see depth lag below) |

## M2 to M6: what is built

| Milestone | Built | Limits and failures |
|---|---|---|
| M2 instance segmentation and boxes (`docs/reports/README_M2.md`) | The hello advertises all five outputs (`capture.SERVED`, passed by `kit_host`). `instance` and `labels` come from the cached render product that serves RGB, depth and semantic, with `code = id * 3,635,641 mod 2^24`. | Only pool actor roots get per-instance ids; static scenery is class 0. Amodal fields are off unless the host runs `--amodal-cuboid`. 30 of 31 checks pass. The failing one is the +30 ms cost target: +102.7 ms at p95 after the pose-change work; +116 ms at p50 and +766.8 ms at p95 in the final cold-start run (the p95 of 8 ticks is one spike with an unisolated cause) (`out/kitgate/S1_m2.log`) |
| M3 environment (`docs/reports/README_M3.md`) | Four presets, one dome per preset, a sun and a moon, ACES tone mapping, per-camera auto or manual exposure with a meter, night emission from `env.night` (4,498 emissive window material slots, 64 street lamps, 12 vehicle beam lights). A replay's look is applied as far as RTX raster allows (`sun`, `film`, `fog`/`aerial`/`atmosphere` as extinction-only distance fog); every key is recorded as applied, approximated, equivalent or unsupported in the capture's timing block | Rain is parsed and not drawn. Details below |
| M4 whole city, opt-in `--stream` | `out/usd_full/`: 3,532 near tiles and 261 far tiles, 31,068 files, 10.1 GB (Hugging Face `visionq-anon-2026/valdrada-nyc`, folder `usd-city/`). `run_omniverse.py --stream` loads and unloads tile payloads in a ring around every camera, swaps far cells and night variants, and reports real pending counts, so `world.wait_until_loaded()` works. City-wide building metadata: 1,085,937 buildings, 99.56 % footprint match. Measured on Kit on 2026-12-13 (commit `2b5e61d`) | See the M4 table below; the full table is on [How the whole city loads in Omniverse](/explanation/omniverse-streaming) |
| M5 product | one-command launcher `run_omniverse.py`, `get_renderer_info()` and `wait_for_renderer()` in the Python API, an API conformance matrix (`docs/reports/README_conformance.md`), a persistent dev session | no packaged release, no WebRTC viewing path, no CI smoke test |
| M6 options | path-traced RGB, albedo and normal guides, render-GPU choice, trains, vehicle boxes, lamps, vehicle glass, the walker run clip and height rule, the walker stand-in (sections below) | rain undrawn by decision. Signal lens bytes are received but lenses are not lit. Missing or approximated: articulated-bus bend, livery materials, per-slot metal/grime/roughness, seated poses, bags, umbrellas, outfit bits. No train model is exported, so trains draw as boxes |

M4 is opt-in: the default scene is the static 24-tile block, and that block is the reference for the parity gates in this page, which were measured on it and not in stream mode.

| M4 measurement | Value |
|---|---|
| places driven | seven places in all five boroughs, twice around; 14 consecutive teleports; every capture drawn; pedestrians and an API vehicle drawn at each place; two cameras in one tick; night; `get_building_at` resolving everywhere |
| depth error at 31 km from the origin | 0.4 to 1.4 mm |
| streamed against static, at Harlem | classes agree on 98.9 to 100 %, depth within 0.045 m |
| pedestrian pool | fixed 240 slots (an unbounded pool filled the GPU after about 6 teleports) |
| per teleport, `wait_until_loaded` plus the first capture, with `--park` (default) | 66 to 100 s over the 13 teleports after the first; the first teleport took 137.6 s plus 14.0 s (`e2e_fix2.log`) |
| the same before `--park` | 124 to 214 s plus 34 to 86 s (`e2e_run10_walkers_fixedpool.log`) |
| cold start, launcher start to `renderer: ready`, stream mode | about 8 minutes (owner's measurement; see [Cold start](#cold-start-numbers)) |
| named probes in `probes_final3.log` | 5 of 13 marked failing against the bars printed there: time to a drawn tile 18.6 s against 5 s; colour difference to the block 2.2 to 2.4 / 255 against 1.4; three memory and stall probes |
| 1,000-tick leak probe | passes: RSS +0.86 %, GPU +1.29 % |
| static scenery labels | class only |

### Fixed: instance and labels empty after a camera pose change

The 2026-12-08 conformance re-run found frames with 0 label rows after the camera pose changed. The cached uid-to-prim table in `capture.py` stayed stale while the frustum cull changed instance numbering. The table is now rebuilt once on unmapped uid pixels, with a re-step if all are unmapped. On Kit: 0 of 30 captures complete before, 60 of 60 after; `intersection_120_amsterdam.py` had 11 of 15 empty frames before and none after. A uid that is mapped but points at the wrong prim would not be caught (none seen in 24 diagnostic captures). The same work cut a second camera group at another pose from 6.6 s to 0.5 s per tick (union frustum cull); a cut to a never-drawn region still pays about 10 s once.

## Outputs, protocol and operations

Measured on Kit (RTX 3090, 1280 x 720 unless stated) in the cold-start `check_outputs_parity.py` run on a quiet GPU that passed 97/97 (`out/kitgate/P3_outputs_parity.log`, run with `--aa off`; `out/spikes/outputs_parity/results.json`).

| Topic | Behaviour and measurement |
|---|---|
| bad captures | A capture without a camera, with a `pos` or `quat` that is not finite numbers of the right length, or with a zero quaternion answers `bad_request`; an unknown output answers `unsupported_output`; the next capture is served |
| depth range | `depth_max` is `min(far, 1000)` (`far` 20000 gives 1000, `far` 500 gives 500); the semantic sky is class 0 at a depth of at least 0.999 x `depth_max` |
| timing block | `render_ms`, `readback_ms`, `renders`, `rgb_ms`, `depth_ms`, `semantic_ms`, `albedo_ms`, `normal_ms`, `total_ms` |
| path tracing | `render_mode="pathtrace"` with `samples_per_pixel`. RGB at 8 spp took 324.6 ms in total, against 170.9 ms for the raster rgb + depth + semantic capture of the same view. RMS error against a 512-spp denoised reference: 67.7 at 1 spp, 21.0 at 64 spp (denoiser off); the denoiser at 4 spp lowers it from 56.2 to 17.4. Kit adds at most 32 samples per frame, so `spp` is split evenly over `ceil(spp / 32)` frames (33 renders as 2 x 17). The other planes of that capture stay raster |
| guides | `albedo` and `normal` are served although not announced: 27,713 distinct albedo colours on the test view; world-space unit normals (a straight-down camera reads (128, 255, 127) at yaw 0 and 90); 17.3 ms (albedo) and 37.3 ms (normal) in a four-plane capture. Kit's albedo AOV is half resolution, upsampled by nearest neighbour |
| warm frames | a first capture is a cut (16 warm frames, 18 renders); the same pose renders 2 frames; `warm` 5 renders 6. `burst` is accepted and changes nothing |
| load report | `render.loaded` carries Kit's file-loading count: 0 at attach in a session with nothing loading, and `world.wait_until_loaded()` before any tick returned in 0.37 s. Kit 106.5 has no shader-compile counter, so the first capture can still take 47 s to 3 min after the count reads 0 |
| `--quality low \| medium \| high \| cinematic` | writes a table of RTX settings (AO, global illumination, reflections, texture ceiling, subframes) and reads it back; `high` is Kit's own state and writes nothing. Only `high` ran on Kit; the effect of the others on image and tick time is unmeasured |
| `--gpu N` | selects the render GPU; index 0 ran |
| launcher | three cold launcher runs, command to renderer attached: `READY in 9:31`, `9:36`, `12:45` (`docs/how-to/run-omniverse-renderer.md`) |
| captures above 4096 | a side above 4096 is rendered as tiles of at most 4096 and stitched, so a non-RGB sensor can ask for up to 8192 per axis. 1920 x 1080 to 6144 squared all answered; 8192 squared came back as 4 tiles in 15.9 s of capture time (22.3 s wall) |
| tiled against direct | against a direct 2048 squared capture of the same view, depth differs by 0.007 % at p99 and the semantic plane agrees on 99.993 % |
| GPU memory guard | before tiling, one product at 6144 squared ran the 24 GiB GPU out of memory and killed Kit. Under foreign GPU load the guard refuses products that no longer fit; a dev-session Kit reloaded 17 times died in a tile the guard had approved |

## Actors: lamps, trains, walkers, glass and boxes

These were rebuilt after the outputs work. The Kit figures come from the dev session on a healthy renderer (`out/spikes/actors_parity/FINAL.md`, 2026-12-11, reloaded 10 to 11 times, probe median luma 83-95 against 97 at the cold start, never degraded). They show that the code path works; they are not cold-start acceptance evidence. The host checks pass on the final code: `check_actors_parity_host.py` 49/49, `check_walkers_pool_host.py` 20/20, `check_walkers_run_host.py` 24/24, and `check_pools_host.py` 15/15 on its second run (the first read 9/15 under a load average of about 37, with missing `render.state` ticks; the cause was not investigated beyond the clean second pass).

| Part | Behaviour and measurement |
|---|---|
| lamps | One merged `LampLens` mesh per vehicle, so a lamp change is one USD write per vehicle. By day and by night, brake, tail, both blinkers and head lamps reach 50 % and 90 % of the change in 0 ticks, on and off, on 3 police cars (8 of 8 checks); the colours are right; blinker and siren match the state clock on 27/27 ticks per car and phase. The lamp phase costs 4.48 ms p50 for 92 vehicles toggling every lamp every tick, against 0.28 ms steady and 17.00 ms for per-role meshes |
| stuck night lens | An earlier run saw one car in three keep a static lens after a stage-wide re-sync. On the final code and a healthy renderer no car stayed static in any of three lens variants (`baseline`, `unique_offset`, `attr_set`): 36 car-cycles of day/night alternation over three cars reusing `/Sim/Vehicles/V102-V104`, lens change on a brake toggle 158 / 173.2 / 188 (min / median / max), with a gate a black renderer cannot pass. `baseline` stays the default. [INFERENCE] The earlier sighting was the dev session's black-raster defect; the old runs were not repeated to confirm it |
| trains | rigid boxes of 15.5 x 2.6 x 3.6 m (no model exported), class 0, no label rows. Coverage 1.000 for each of 3 cars (17,503 / 5,517 / 1,988 visible pixels); 4/4 checks |
| vehicle boxes and glass | A kind without a prototype is drawn as a labelled box of the hello's size. Vehicle glass is one opaque dark glossy material, with the glass over lamp lenses cut out so lamps show; a glass piece whose lamp-near area exceeds 1 m^2 counts as a window (this fixed the box truck, whose `Lamps/Head` mesh holds a 2.77 m^2 sheet behind the windshield). The cabin-marker test shows the marker through 0 of 28,570 windshield pixels of the override glass and through 27,069 (94.7 %) of the prototype's own. A box drawn for the kind `mercedes` is labelled as a car (5,050 px; instance mask against projected box IoU 0.94) |
| walkers | Height targets 1.77 m male, 1.65 m female, 1.22 m child, scale clamped to 0.7-1.1; measured on Kit: female 1.62 m, male 1.75 m, child 1.17 m. A walker above 2.6 m/s plays the run clip `s_rushed_run` (retargeted from the 100STYLE `Rushed_FR` take, 23 frames at 30 fps, natural speed 2.795 m/s) for all 49 bodies; the renderer log showed `s_rushed_run` at 3.4 m/s and `s_neutral_walk` at 1.4 m/s. A walker whose body layer is missing is a 0.42 x 1.72 m cylinder, labelled like a body: it measured 1.56 x 0.45 m at 13.8 m against 1.72 x 0.42 m expected, inside the check's tolerance |

Anti-aliasing changes how fast a lamp change shows, because Kit's DLSS-family modes smear a change over many frames. The default is therefore FXAA (`kit_host --aa fxaa`). Lag is in ticks, on the day measurement; "never" is not within 8 ticks. The final run measured `fxaa` at night as well: 0/0.

| `--aa` | lag 50 % on/off | lag 90 % on/off | still-frame noise (mean, pixels above 60) |
|---|---|---|---|
| `fxaa` (default) | 0/0 | 0/0 | 0.418/255, 598 px |
| `off` | 0/0 | 0/0 | 0.386/255, 280 px |
| `taa` | 0/0 | 2/1 | 0.535/255, 900 px |
| `dlss` (Kit's former default) | 2/never | 7/never | 0.720/255, 1443 px |
| `dlss` with a history reset | 0/0 | 4/never | 4.945/255, 40,729 px |
| `dlaa` | 1/never | 5/never | 0.443/255, 41 px |

## M3: presets, exposure and what is not guarded

The original run measured the four presets on one fixed avenue view (three API vehicles, a parked truck, 1280 x 720, AA off), with `dome_k` golden 0.7 and dusk 0.55:

| Preset | Median Y | Mean Y | Metered EV | Key error (luma) |
|---|---:|---:|---:|---:|
| day | 39.3 | 63.4 | +0.540 | +1.1 |
| golden | 35.0 | 51.5 | -1.476 | +1.8 |
| dusk | 24.2 | 35.3 | -1.500 (floor) | +1.3 |
| night | 15.6 | 30.7 | -0.350 | +0.4 |

The median ordering passes at gaps of 4.4 / 10.6 / 8.6, and every key is within 8 luma of `255 * key`. The meter's update replayed from the recorded EV/median series gives 0.000 EV error; a 24-tick trace shows no sustained 2-cycle; the first frame after a cut is at the final EV (1.66). A +1 EV / -1 EV test gives 2.0x / 0.47x. Night emission passes as an A/B: windows are 6.0 % of building pixels at Y >= 150, lamps lift the frame mean 19.7 to 32.8 and the pavement by 27.3 luma, and the nearest vehicle's beam adds 16.4 luma 9 m ahead.

The dome scalar `dome_k` was then fitted on four views (the avenue, an aerial, `weather_time`, avenue from above) to 0.25 (golden) and 0.18 (dusk) (`docs/reports/README_M3.md` sections 8.1 and 9.3). On the dev session `weather_time` dusk at `dome_k` 0.30 read -1.43 EV, 0.07 from the -1.5 floor, which failed the no-pinned-EV bar. The metered value was right for that low camera, which sees mostly dusk sky, so the scalar was refitted. Dusk metered EV on the four views:

| dusk `dome_k` | avenue | aerial | weather_time | avenue from above | closest to -1.5 |
|---|---|---|---|---|---|
| 0.30 | -0.85 | -0.66 | -1.43 | -0.36 | 0.07 (fails the 0.2 bar) |
| 0.24 | -0.63 | -0.43 | -1.24 | -0.08 | 0.26 |
| 0.18 (shipped) | -0.30 | -0.25 | -1.06 | +0.18 | 0.44 |

At 0.18 no metered EV is within 0.2 EV of a clamp, every median is within 2.5 luma of its key, and dusk stays below golden on all four views.

| M3 cost (`docs/reports/README_M3.md`) | p50 / max |
|---|---|
| preset switch | 133 / 149 ms (budget 250; the original 100 ms bar fails because Kit resyncs 4,498 changed shader prims) |
| emission switch | 121 / 137 ms |
| per-capture lamp and beam update | 2.2 / 2.7 ms |
| meter | 1.5 / 2.1 ms (budget 3) |
| M3 tick, all outputs, preset-switch ticks included | 1,006 ms p50 / 1,147 ms p95 |
| walkers regression with emission on | 12/12 at 199.0 / 201.0 ms p50 / p95 (emission off: 189.3 / 190.6 ms) |

| `check_m3.py` run | Passed / failed / skipped |
|---|---|
| original acceptance run | 33 / 0 / 3 (the skips are the two nested regressions and the tick-versus-M2 line, run separately as `check_m2.py` 30/31 and `check_m1_walkers.py` 12/12) |
| with the four-view and replay-look checks added | 45 / 1 / 3 |
| final cold-start runs, node module `sharp` available | 44 / 2 / 3. The two failures, the mean-luma ordering and the multiview no-pinned-EV bar, are closed (last item below) |
| final cold-start runs, without `sharp` | 37 / 3 / 0 (the replay stage cannot run) |
| final code, 2026-12-11, repaired dev session, `--no-regressions`, FXAA default | 47 / 0 / 3 (51 checks) |
| first run of that same code | 46 / 1 / 3: one replay-look row (`film.Grain`, 0.0033 added against 0.0081 calibrated) failed, then passed in the next run and in three replay-only runs; the cause is unknown |

Not covered by the checks:

- `dome_k` is a fitted constant. Golden 0.25 and dusk 0.18 were fitted on four views, not derived from an independent measurement. Lenox eye level was not covered (this host's core cannot load its tiles). A view outside the fit has not been measured.
- Live motion and several night cameras. The M3 check uses dt = 0 and one camera. Lamp and beam selection thrashes between cameras more than 10 m apart, and `RESELECT_M` is per layer, not per camera.
- Settling. The first 10 to 60 captures after a light or preset change settle through RTX history. The check waits 10 warm and 12 measured captures. No `env_settling` flag exists for a script to read.
- Exposure after a cut. The renderer does 4 warm passes on a cut; a large exposure error may not have converged on the first delivered frame. `exposure_cut` and `exposure_warm_passes` expose it.
- Replay look overrides.
  - Applied: `sun`, `film.Expo` and `Sat`. The other film keys become a fitted colour correction, a vignette and grain. `fog`, `aerial` and `atmosphere` become extinction-only distance fog.
  - Not reproduced: fog in-scatter, volumetric fog, `atmosphere.mie_g`, `multi_scattering`, `ground_albedo`, a real-time sky light. Far geometry therefore darkens where a hazier look would blend it toward the sky colour (about 14 % at 600 m at the take's density).
  - Measured with `replay.mjs --attach` against a synthetic take (no real takes exist on this host): grade 4.64/255 against 8.41/255 ungraded, vignette profile mean error 0.049, grain 0.0114 against 0.0081 calibrated (about 40 % low), fog opacity error 0.007-0.021, and 26 of 26 keys recorded with 6 unsupported.
  - A real take was not replayed.
- Unknown-preset fallback, `--no-env`, manual exposure outside day, path-trace groups and long-run memory. The walkers configuration failed twice at its first render with host swap exhausted and passed afterwards with no code change; the cause is unproven.
- Vehicle lens refresh was measured on 3 police cars in the dev session, not as a cold start. The beams are real lights and refresh.
- The uid table is unchanged: M3 adds 4,498 emissive material switches and no new semantic instances. The 65,533 ceiling and the `roof_structure` release still govern labelling at scale.
- Closed on 2026-12-11: the mean-luma ordering and the multiview no-pinned-EV bar.
  - Before: the check "luma ordering (mean, gaps >= 2)" read night above dusk by 1.9, and the multiview bar failed at `weather_time` dusk (-1.30 to -1.43 against the -1.5 clamp).
  - Cause: single-variable captures on Kit (`docs/reports/README_M3.md` section 9) found no calibration error. Street and vehicle lamp lenses move the night mean by 0 and +0.4, and FXAA reads 2.3 below `--aa off`. Most of the remaining +5 was a dev-session defect: a reload deleted six rtx keys, so the meter raised night exposure by 0.38 EV (the repaired session reads night 35.4, not 38.7). What is left is real emission: 10 % of night's pixels are lit windows and lamp-lit surfaces, so dusk and night full-frame means are tied.
  - Now: the check orders day > golden > dusk on the full-frame mean and dusk > night on the mean of pixels below Y = 100 (gap 6.1, bar 2), next to the median ordering. The no-pin bar passes after the dusk refit.
- The night dome had its channels swapped. `export/sky_presets.py` passed RGB to `cv2.imwrite`, so Kit saw a bluish horizon instead of the warm glow. The writer now flips the channels and the EXR was regenerated (mean 0.02, median 0.0176). No rendered frame with the corrected dome was inspected for horizon colour.

## Open risks

| Risk | State | What is measured or open |
|---|---|---|
| Tick p95 | accepted at 334 ms by the owner | The tail is the core's step, the state build, the transport and the renderer applying it (173 ms p95) plus the capture (about 100 ms p50). A second full-rate sensor group would add hundreds of milliseconds and nothing shares one render across groups. A frame-rate figure is measured on the target camera and scene, not taken from M1 |
| Depth lag | resolved on the API path, open in the S4 rig | The S4 rig's `distance_to_image_plane` returned the previous capture while RGB and semantic were current. `check_step0.py` then teleported an actor between ticks through the Python API and found depth, semantic and RGB all from the tick's own capture at subframes 1 and 2, with a failing negative control |
| Lamps after first draw | closed in the dev session | With one merged lens mesh per vehicle bound to the vehicle's own material, and FXAA, a lamp change reaches the image on the next capture (3 of 3 cars, 0 ticks, no stuck lens in 36 car-cycles). Not proven on a cold start, with other vehicle kinds, or for signal lenses (not lit) |
| Environment fitted on four views | open | The scalars were accepted on one avenue view and refitted on four. Nothing measured for a moving camera, a high camera beyond the aerial view, Lenox eye level or several night cameras |
| Settling after `set_weather` or a light change | open | RTX history means a capture right after the call can record a transitional frame. The preset switch costs about 133 ms, inside one tick |
| Far-camera ground fill | open | The core's fill cost follows the number of distinct 5 cm cells of its cache lattice, not pixels. Bench of 2026-12-05: 72.5 ms warm at a 3 m top-down view, 6,043 ms at 25 m, 8,305 ms at 80 m. A close semantic camera is fine; a high or far one cannot meet a synchronous budget with the fill on. Mitigations: close semantic cameras, `ground_classes: "renderer"` |
| Whole-city scale and the uid table | built, limits open | 3,532 near tiles (925.9 km^2) and 261 far tiles are exported (31,068 files, 10.1 GB binary `.usdc`) and streamed. A labelled instance per building still does not fit Kit's 65,533-uid table; unloading a tile gives no entries back. Stream mode budgets resident tiles and recreates the render product at 44,000 entries (about 3 s). The "100 km^2" cap sometimes quoted is the bounding-box limit of NVIDIA's Aerial Omniverse Digital Twin GIS pipeline (25 km^2 recommended, 100 km^2 hard), not a Kit, RTX or USD limit. Open items are in the M4 table |
| Cold start | open | A new Kit process can spend minutes compiling PSO/MDL shaders before its first frame; several hundred percent CPU with 0 % GPU is not a hang. The budget was 5 to 10 minutes. Each measured number, with where it starts and ends, is in [Cold start numbers](#cold-start-numbers). One Kit process at a time is an operational rule on this machine because concurrent runs distorted measurements |
| GPU memory on a shared card | open | Kit holds 6.5-7 GiB with the stage idle and 14.2 GiB after a 4096 squared product. The capture guard checks free memory before creating a product and refuses with `internal` one that does not fit. It sees only memory in use at that moment, gives no credit for memory Kit keeps after a 4K capture, and cannot see another process allocating. With 3 to 8 Blender jobs on the card (14-19 GiB) Kit died of `ERROR_OUT_OF_DEVICE_MEMORY` twice. Run the renderer on a GPU nothing else uses |
| One sensor group per capture | open | Two products in one step cost +396 to +522 ms and pausing a product breaks its annotators, so groups are served one after another, each paying its own render and, when the size changes, a warm-up |
| Build-specific Fabric and USD behaviour | open | The `XFormPrim` deadlock and SIGSEGV, PointInstancer instances not drawn under the fast delegate, inline-wheel local matrices ignored, annotator starvation after pausing a product, the depth annotator's frame offset and the 65,533-uid table are Kit 106.5 / Isaac Sim 4.5 findings. A move to Isaac Sim 5.x needs S1, S3 and S4 repeated |
| Licensing | handled in the renderer | The live pool draws Rocketbox bodies (MIT) and 100STYLE clips (CC BY 4.0) only; the CARLA peds24 bodies carry MetaHuman-derived terms that forbid building datasets from them. `out/usd/scene.usda` still references the recorded `/Sim` stage, whose pedestrians are peds24 bodies; the renderer releases that reference at open (`scene.release_recorded_sim`). An export that leaves it composed still contains them |
| S2 fixed layout | open | The exporter fix is in place, but the exact layout was not rendered; the 91-95 % roof result comes from the same geometry as plain references. A short re-run would close it |

### Cold start numbers

| Number | Starts at | Ends at | Scene | Source |
|---|---|---|---|---|
| about 7.3 min | the render product is created | the first rendered frame (cold PSO compile) | S3 bare stage | `docs/reports/s3_report.md` |
| about 13 min | not stated in the README | the first render of the block, with a cold `omni-cache` | 24-tile block | `docs/reports/README_M0.md` |
| 9:31, 9:36, 12:45 | the `run_omniverse.py` command | the renderer attached to the core | 24-tile block, three launcher runs | `how-to/run-omniverse-renderer.md` |
| 536 to 723 s | stage open begins | stage open ends (four runs) | 24-tile block | `how-to/run-omniverse-renderer.md` |
| 648 s and 1,216 s | dev-session start | stage open and warm-up render done, inside Kit | 24-tile block, shared GPU | `docs/reports/README_dev_session.md` |
| 14.4 min | launcher start with `--clean-shm` | launcher exit 0 | 24-tile block, shared GPU | `out/kitgate/RESULTS.md` |
| about 8 min | launcher start | `renderer: ready`, before the first teleport | whole city, `--stream` | owner's measurement |

## The owner's decisions

| Date | Decision |
|---|---|
| 2026-12-04 | Accepts the M1 vehicle tick p95 of 334 ms. This is the one tick-budget waiver in the record |
| 2026-12-07 | ACES tone mapping (no AgX LUT); rain stays undrawn; weather is what the core sends; four presets from a fixed sun table; exposure by a meter; night emission is real light. The env and emission switch budgets were raised to 250 ms and the meter bar to 3 ms after measurement; those are accepted costs, not passed original bars |
| 2026-12-10 | Streaming put out of scope; **reversed 2026-12-13**: whole-city coverage is in scope and was built (see [How the whole city loads in Omniverse](/explanation/omniverse-streaming)). The tile-based design stands; there are no cell, chunk or landmark levels |
| 2026-12-11 | Final cold-start acceptance re-runs skipped because the GPU is shared. The earlier quiet-GPU results are the accepted evidence: `check_outputs_parity.py` 97/97 (including the tiled 8192 squared capture), `check_m2.py` 30/31, `check_pose_change.py` 14/14 |

Working assumptions that stand until the owner answers: dataset generation is a use case (so Rocketbox and procedural walkers only, and deterministic labels); the 24-tile block plus the far skyline is the default and the parity reference; headless Docker on the host network is the product path and the desktop window an artist tool; one GPU and one renderer; Isaac Sim 4.5 until the MVP is accepted, with the spikes re-run before a move; ground classes come from the core by default, with `--renderer-ground-labels` as the opt-out. The Python package is `spatialtwin` 0.3.0 with `valdrada` as a deprecated alias, and the product name stays Valdrada.

The renderer releases the recorded `/Sim` playback at open, so a live capture contains only pool-drawn actors and never mixes the recorded peds24 crowd with the live Rocketbox pool.

## Evidence on the final code

| Kind | What it covers | When and on what |
|---|---|---|
| Cold start, quiet GPU (accepted) | `check_outputs_parity.py` 97/97 (`--aa off`, including 8192 squared in 4 tiles); `check_m2.py` 30/31; `check_pose_change.py` 14/14 (tick p50 0.91 s; 13/14 on the shared GPU, only the 1.5 s tick bar at 1.55 s); the replay-look stage of `check_m3.py` (10/10 with `sharp`); the size ladder up to 8192 squared | 2026-12-10, earlier code (before FXAA became the default, the glass cap, the final lamps and the dusk refit) |
| Dev session, final code (functional) | `check_m3.py` 47 / 0 / 3; the shipped ordering bars alone 3/3; `conformance_api.py --no-large` 34 PASS / 0 FAIL / 2 UNSUPPORTED / 1 SKIPPED; all 22 `PythonAPI/examples` scripts; the actor sections (lamps day and night, boxes, trains, walkers, run clip, glass, lamp cost, stuck lens) | 2026-12-11, a session whose health probe was `ok`, GPU shared with Blender jobs (3 to 21 GiB) |
| Host (no Kit) | `check_env_host.py` 46/46, `check_ops_host.py` 43/43, `check_outputs_host.py` 126/126, `check_pools_host.py` 15/15, `check_walkers_pool_host.py` 20/20, `check_walkers_run_host.py` 24/24, `check_actors_parity_host.py` 49/49, `test_kit_session.py` 65 tests | the final code; env, ops, outputs and kit-session counts were last run before the closing edits, the actor counts after |

None of the dev-session results is a cold start. Details of the dev-session runs (`out/kitgate/RESULTS.md`, `out/kitgate/F/`, `out/kitgate/M3Close/`):

- `conformance_api.py --no-large`: 34 PASS / 0 FAIL / 2 UNSUPPORTED (expected) / 1 SKIPPED of 37 rows. The skipped row is the 4000 x 2200 / 8192 x 8192 capture, above the owner's 1920 x 1080 cap on the shared GPU. The weather rows pass: aerial preset luma median 38 / 32 / 23 / 16, mean of Y < 100 37.3 / 34.0 / 29.8 / 24.4, +1 EV 1.87x, -1 EV 0.48x. An earlier run on a session after two reloads read 30 PASS / 4 FAIL with luma 0.0; it measured the black-raster defect, not the harness, and is void.
- Examples: all 22 `PythonAPI/examples` scripts exit 0. `tutorials/segmentation.py` first hit a 600 s timeout under 100 % GPU load and passed on a longer limit.
- `check_m3.py`, shipped replacement bars run alone: median 39.4 / 33.6 / 22.8 / 16.3; full-frame mean 62.5 / 49.7 / 35.9; dusk 30.2 > night 24.1 on the mean of pixels below Y = 100. Lamp A/B: +29.4 luma on the pavement, +4.3 on the road, beams +14.8 / +6.8 / +3.0.
- Void runs: every Kit run made on a dev session in the black-raster state, namely the first conformance run, the first `check_m3` lamp A/B, the lampstick runs and the night-mean A/B's first attempts. The `check_m3` night mean of 38.9 measured then was about 3.3 too high for the same reason.

Never run as a cold start on the final code, or not run at all:

| Not run | Why |
|---|---|
| any cold-start (own-container) run of the final code | skipped by owner decision because the GPU is shared; a Kit cold start takes 10 to 13 minutes and foreign Blender load killed Kit with `ERROR_OUT_OF_DEVICE_MEMORY` about ten times in the final gate batches |
| the full `check_m3.py` end to end with the shipped dusk-versus-night bar | the 47 / 0 / 3 run used the first version of the bar; the shipped bar (dusk > night only, gap >= 2) ran alone on the same data and passes. A full run takes about 50 minutes of Kit |
| output planes, exposure and `check_m2.py` capture cost with FXAA as default | those checks run with `--aa off` and last ran as cold starts before FXAA became the default |
| timing bars on a quiet GPU with the final code: the +30 ms instance cost, the 1.5 s tick bar of `check_pose_change.py`, the 3 s three-group tick bar of `conformance_api.py` | they move with GPU load (tick p50 read 0.91 s quiet and 1.55 s beside Blender jobs) |
| the large-capture row of `conformance_api.py` and the size ladder on the final code | accepted from the quiet cold start of 2026-12-10; the row is above the 1920 x 1080 cap on the shared GPU |
| a replay of a real take; two Kit renderers on one core; the `--quality` tiers' effect; the `lampaa` section of `check_actors_parity.py` | no takes exist on this host, no two-renderer scenario was built, no one measured the tiers, the section was not part of the closing run |
| the cold-start `--quality-flag` A/B path of `kit_host.py` | it runs the same delete of six RTX keys that blacked out the dev session's reloads; neither changed nor tested |
| the night dome's horizon colour | the channel swap in `sky_presets.py` is fixed and the dome regenerated; no rendered frame was inspected |

## What would change this status

| Change | Effect |
|---|---|
| a cheaper instance-segmentation source (not a re-export) | closes the M2 cost target (+102.7 ms p95 in one run, +116 ms p50 in the final run, against +30 ms) |
| a cold-start run of the final code | turns the dev-session results into acceptance evidence |
| a measurement of the `--quality` tiers | says what they do |
| a replay of a real take | replaces the synthetic one |
| a held-out second view; a moving-camera night run | turns the `dome_k` fit and preset ordering into an independent result; covers lamp and beam selection |
| a re-run of S2's fixed layout | replaces the last extrapolation (the 91-95 % roof figure) |
| a move to Isaac Sim 5.x | S1, S3 and S4 must be repeated before any number here is reused |

The measured figures are collected in [Measurements](/reference/measurements); the code map is in [Omniverse client modules](/reference/omniverse-client); the design reasons are in [Why the Omniverse backend is built this way](/explanation/omniverse-design), and the label consequences are in [Ground truth](/explanation/ground-truth).
