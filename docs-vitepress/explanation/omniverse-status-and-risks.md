---
title: Omniverse status and open risks
kind: explanation
---

# Omniverse status and open risks

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

The Omniverse backend is partly built and measured. This page separates what passed, what passed only under a
condition, what the owner accepted as a deviation, and what does not exist yet. The milestone definitions are in
section 8.2 of `docs-vitepress/specs/omniverse-renderer-proposal.md`; the evidence is in
`tools/usd/omniverse/valdrada_omni/README_M0.md`, `README_M1.md`, `README_M1_walkers.md`, `README_M2.md`,
`README_M3.md`, `README_conformance.md`, `tools/usd/omniverse/README_dev_session.md` and the four spike reports in
`tools/usd/omniverse/spikes/`. The gate logs are in `out/kitgate/` (table: `RESULTS.md`) and
`out/spikes/actors_parity/NOTES.md`; both directories are gitignored. Numbers from different scenes are not ranked
against each other; a row is useful for the cost or behaviour it isolates.

Every figure names where it was measured, with one of three labels. A **cold start on a quiet GPU** is a Kit run that
began with a fresh process while nothing else used the GPU; it is the accepted evidence, and every such run dates from
2026-12-10 or earlier code. The **dev session** is the persistent Kit of
[Iterate with the dev-kit session](/how-to/iterate-with-the-dev-kit-session): functional evidence only. The final code
(2026-12-11) was measured in it, on a healthy renderer and a GPU that other jobs shared. **Host** means a `usd-core`
check with no Kit. The RTX 3090 is shared with other work, so the owner skipped the final cold-start re-runs and accepted
the earlier quiet-GPU results; [Evidence on the final code](#evidence-on-the-final-code) lists which result is which
and what was never run as a cold start on the final code.

![Milestones M0 to M4 and spikes S1 to S4 with pass, partial and open status](/diagrams/exB-status-board.svg)

*The status board as drawn at the M3 acceptance, with its M4 box updated on 2026-12-13 for the whole-city work, which is
in [What is built and what is not](#what-is-built-and-what-is-not) and in [How the whole city loads in Omniverse](/explanation/omniverse-streaming). The sections below carry the later results; M2 and M3 are still amber for the same residuals. Green is a pass, amber is
partial, grey is open. Read the two different M1 verdicts: walkers passed 12/12, while vehicles passed 3 of 4
acceptance items and 9 of 11 checks — the owner accepted its 334 ms p95 on 2026-12-04, which is a budget waiver, not a
pass. S3 is amber for a scope reason: the synthetic 500-vehicle layout missed the 10 ms criterion, while the shipping
pool's p50 is 7.65 ms. M2 and M3 are amber for measured residuals (instance cost; fitted dome scalar and no rain), not
for missing capability.*

## M0: link, load and three planes

M0 passed 9 of 9 checks on 2026-12-03 with the renderer's own ground labels: hello, `render.load`,
`world.wait_until_loaded`, 100 synchronous ticks, and RGB, depth and semantic planes at 1280 × 720. Tick p50 was 176 ms
and p95 221 ms, inside the milestone's 250 ms bar. No actors were drawn; at M0 (pre-M2) instance and labels were not
served. The semantic shares were road 49.8 %, building 32.5 %, vegetation 8.2 % and sidewalk 7.2 %.

The same check with the core's ground fill on 2026-12-04 passed 8 of 9. Every frame arrived and the class and depth
assertions passed, and the plane gained gutter, plaza and footpath; road fell to 46.89 %, sidewalk rose to 7.57 %,
gutter appeared at 2.03 %, plaza at 0.84 % and footpath at 0.01 %. The failing check was the tick budget: p50 1,276 ms,
p95 2,806 ms, with the fill costing 1,504 ms for 530,740 pixels on the first tick and the first tick at 28,180 ms. That
is not a renderer regression; it is the core's fill being charged to a synchronous tick that was never budgeted for it.

M0 also produced the project's most misleading failure, and fixing it was part of the milestone. Every capture came
back empty. The cause was Kit's semantic instance mapping: it numbers every semantic instance with a uint16 uid and
stops at 65,533, while the 24-tile stage needed 137,774. The node logged an overflow, produced no label map, and every
annotator returned empty buffers. Releasing the `roof_structure` labels in the session layer brought the stage to
47,368 instances and the captures back. A synthetic 70,000-instance stage reproduced the symptom; changing the camera,
the product or the step arguments did not.

## M1 vehicles: partly met

The vehicle half draws the core's road users from pooled prims, with body poses, wheel spin, paint, lamp state,
semantics and a frustum cull. Against the four M1 acceptance items, three were met and one was not.

The met items: 200 of 200 frames delivered; the depth geometry of the driven taxi was within 0.5 m on 94.0 % of
not-occluded ticks; wheels turned 85.63 rad over 217 steps; the prim pool stayed at 816–832 slots with no leak,
`stale_paint = 0` and no repaints; and the pool apply was 7.65 ms p50 / 19.62 ms p95 against a 10 ms bar. The tick was
p50 216 ms and p95 334 ms against the milestone's 250 ms p95 bar.

The run passed 9 of the check's 11 checks. The two failures were the p95 bar and the paint/recycle probe's pixel
comparison. The pool invariants the probe watches held (a same-colour reuse kept its prim, a new colour took a
different prim, `stale = 0`, `repaints = 0`); the sampled body patches sat in deep shade, so the pixel magnitudes
could not separate them. That probe is an extra check, not one of the four M1 acceptance items.

The owner accepted 334 ms on 2026-12-04. That is a decision about the budget, not a claim that the bar was met: the
core and transport tail (173 ms p95) plus the capture tail push the tick over, and the cheapest ghost-free settings
were already in use. A 120 m core region was requested, but the run exported the misspelt `VALDADA_RENDER_RADIUS`,
which the core ignores, so the 300 m default applied; the actor set stayed at 634 and the 60-tick p95 (287 ms) is not
comparable with the 200-tick run.

The literal 5 px blob-identity measure is informational, not an assertion: the driven taxi's projected centre was
within 5 px on 54.5 % of ticks, median error 4.63 px. That measure is the distance from the projected centre to the
nearest car-class blob, which conflates occlusion, merging and the junction's queued cars; instance labels, served since
M2, are what separate the taxi from another car, but this M1 run predates them. The depth-plane geometry check is the
defensible measure for the M1 result.
Against the four M1 acceptance items, appearance/geometry, wheels and no-leak are met and the tick budget is not
(accepted by the owner); M1 is therefore partly met.

## M1 walkers: pass

The walker half passed 12 of 12 Kit checks over 220 synchronous ticks with 150+ live walkers and the vehicles also on.
Every tick delivered RGB, semantic and depth; the stationary API walker's projected body centre was on a `pedestrian`
semantic pixel 220/220 times; the depth at that pixel matched its view-axis distance within 0.6 m 220/220 times, median
−0.142 m; pedestrian share was 0.567 % of the frame; RSS stayed flat at 16,414.72 MiB; GPU rose 0.72 %; and the tick was
p50 184.2 ms / p95 185.8 ms, under the owner's accepted 334 ms.

That tick figure is not a contradiction of the M1 vehicle run. The walker run's scene, camera and actor mix differ, and
its capture used the walker pool's own settings; it is evidence that the walker path fits the accepted budget, not that
the vehicle run's p95 improved.

## The spikes

S1, the synchronous capture loop, passed at its chosen setting: AA off, `rt_subframes = 2`, total p50 123.9 ms / p95
131.1 ms, no lag for prim transforms or a camera pose on the same prim, projection RMS 0.336 px, ghost ratio 0.022. It
failed several things that shaped the client. A second render product in one `step()` cost +396 to +522 ms, the
proposed idle-product pause (`set_updates_enabled(False)`) starved the annotators permanently, and switching a
product's camera relationship returned one stale frame. The implementation therefore keeps one product, never pauses
it, and serves groups sequentially.

S2, point-instancer segmentation, failed on the export as it stood and passed for trees, lamps and hydrants at 99–100 %
of their pixels. Rooftop clutter was 0 % because its prototypes were abstract `class` prims that RTX never draws;
changing them to `def` is the one-line exporter fix now in `tile_to_usd.py`. The same roof geometry as `def` labels at
91–95 % against depth ground truth, but the fixed layout E was built and composed, not rendered, so that number is an
extrapolation. S2 also established that point-instanced trees cannot be told apart by instance id: the ids identify the
prototype's mesh part, not the tree. Per-object identity needs per-instance prims, which is a reason the road users are
never point instances.

::: warning
One figure on this page is an extrapolation rather than a measurement: the 91–95 % roof-class result for the fixed
layout (composed but not rendered). It is flagged where it appears and is not a measured result.
:::

S3, per-tick pose throughput, failed its 10 ms criterion. The stable direct-Fabric `_localMatrix` path cost 14.0 ms p50
for 2,650 Sets; the layout that actually animates wheels needs 4,500 Sets, extrapolated at ~12 ms at 500 vehicles. The
fast `XFormPrim` warp path (1.51 ms) is unusable because a bare `app.update()` after it deadlocks and a 1,000-tick loop
SIGSEGVs in `rep.orchestrator.step`. A 1,000-tick leak check on the stable path passed: RSS +0.44 %, GPU +0.65 %, prim
counts constant. Wheel steer was never exercised on the marker probe, and the real tyre's spin/steer pixel test was
inconclusive, so steering visibility is only inferred from the transform path.

S4, live walker skinning, passed. Fabric joint arrays cost 2.03 ms p50 / 2.32 ms p95 for 150 walkers against a 15 ms
bar; the pose matched the sampled phase on the semantic plane, same frame, in both write orders and both write paths;
and 600 ticks showed no leak. Plain USD cost 15.32 ms and is not the shipping path. S4 also found the depth annotator
returning the previous capture in its rig, which is now a known caveat rather than a skinning defect.

## What is built and what is not

M2, instance segmentation and bounding boxes, is built (`README_M2.md`). The hello advertises all five outputs
(`capture.SERVED`, passed by `kit_host`), and `instance` and `labels` are produced from the same cached render product
as RGB, depth and semantic, with `code = id × 3,635,641 mod 2^24`. The scope limit is identity: only pool actor roots
get per-instance ids, so static scenery is class 0, and amodal fields are off unless the host runs `--amodal-cuboid`.
The acceptance run passed 30 of 31 checks; the one failure is the +30 ms cost target (+102.7 ms at p95 in the run after
the pose-change work; +116 ms at p50 and +766.8 ms at p95 in the final cold-start run on a quiet GPU, where the p95 of
8 ticks is one spike with an unisolated cause; `README_M2.md`, `out/kitgate/S1_m2.log`).

::: tip Fixed: instance/labels empty after a camera pose change
The 2026-12-08 conformance re-run (F1) found frames with 0 label rows after the camera pose changed. Cause: the cached
uid-to-prim table in `capture.py` stayed stale while the frustum cull changed instance numbering. Fix: rebuild the table
once on unmapped uid pixels and re-step if all are unmapped. Measured on Kit: 0 of 30 captures complete before, 60 of 60
after; `intersection_120_amsterdam.py` 11 of 15 empty frames before, none after. Residual risk: a uid that is mapped but
points at the wrong prim would not be caught (none seen in 24 diagnostic captures).
The same work cut the cost of a second camera group at another pose from 6.6 s to 0.5 s per tick (union frustum cull).
A cut to a never-drawn region still pays about 10 s once.
:::

M3, environment, is built and measured (`README_M3.md`). The client applies the four presets from Unreal's sun table,
one dome per preset, a sun and a moon, ACES, per-camera auto/manual exposure with Unreal's meter, and night emission
from `env.night` (4,498 emissive window material slots, 64 street lamps, 12 vehicle beam lights). It also applies a
replay's look as far as RTX raster allows: `sun`, `film` (exposure, saturation, a fitted colour correction, vignette
and grain) and `fog`/`aerial`/`atmosphere` as distance fog, extinction only. Every key is recorded as applied,
approximated, equivalent or unsupported, with a reason, and the capture's timing block carries the list. Rain is
parsed and not drawn. The original acceptance run is **33 passed / 0 failed / 3 skipped**; the three skips are the two
nested regressions and the tick-vs-M2 line, run separately as **check_m2.py 30/31** and **check_m1_walkers.py 12/12**.
The run with the four-view and replay-look checks added was **45 passed / 1 failed / 3 skipped (50 checks)**. The final
cold-start runs of `check_m3.py` read **44 passed / 2 failed / 3 skipped** with the node module `sharp` available
(37 / 3 / 0 without it, where the replay stage cannot run and is now skipped with a reason); those two failures, the
mean-luma ordering and the multiview no-pinned-EV bar, are closed (below). On the final code (2026-12-11, repaired dev
session, `--no-regressions`, FXAA default) `check_m3.py` reads **47 passed / 0 failed / 3 skipped (51 checks)**; the skips
are the two nested regressions and the tick-vs-M2 line. A first run of the same code read 46 / 1 / 3: one replay-look row
(`film.Grain`, 0.0033 added against 0.0081 calibrated) failed, then passed in the next run and in three replay-only runs;
its cause is unknown and it is not attributed to GPU contention. The unguarded edges are listed in the next sections.

M4, whole-city streaming, is built and was measured on Kit on 2026-12-13 (commit `2b5e61d`), after the owner reversed the
2026-12-10 decision that had put it out of scope. It is opt-in: the default scene is still the static 24-tile block, and
that block is the reference for the parity gates above, which were measured on it and not in stream mode. What exists: the whole-city USD export of all 3,532 near tiles and
261 far tiles (`out/usd_full/`, 31,068 files, 10.1 GB, on Hugging Face as `visionq-anon-2026/valdrada-nyc-usd-full`), a
renderer mode `run_omniverse.py --stream` that loads and unloads tile payloads in a ring around every camera, swaps far
cells and night variants, and reports real pending counts so `world.wait_until_loaded()` works, and city-wide building
metadata (1,085,937 buildings, 99.56 % footprint match). Measured: seven places in all five boroughs twice around, 14
consecutive teleports, every capture drawn, pedestrians and an API vehicle drawn at each place, two cameras in one tick, night, and
`get_building_at` resolving everywhere; depth error 0.4 to 1.4 mm at 31 km from the origin; streamed and static
classes agree on 98.9 to 100 % and depth within 0.045 m at Harlem. What is still limited: pedestrians come from a fixed pool of 240 slots (an unbounded pool filled the GPU after about
six teleports), static scenery has class labels only, a fresh teleport takes about 1 to 1.5 minutes to the first drawn frame with actors drawn (67 to 97 s over 14 teleports since `--park`,
against 124 to 214 s plus a 35 to 85 s first capture before it) and a cold start about 8 minutes, and five of the thirteen named probes in
`probes_final3.log` are marked failing against the bars printed in the log (time to a drawn tile 18.6 s against 5 s, colour
difference to the block 2.2 to 2.4/255 against 1.4, and three memory and stall probes); the 1,000-tick leak probe now passes
(RSS +0.86 %, GPU +1.29 %). The table, the numbers and the evidence are in
[How the whole city loads in Omniverse](/explanation/omniverse-streaming). M5, product hardening, is partly built: a one-command
launcher (`run_omniverse.py`), the Python API's `get_renderer_info()` and `wait_for_renderer()`, an API conformance
matrix (`README_conformance.md`) and a persistent dev session for iterating on the renderer code exist, but there is no
packaged release, no WebRTC viewing path and no CI smoke test. Of M6's options, path-traced RGB, albedo and normal, a
render-GPU choice, trains, vehicle boxes, lamps, vehicle glass, the walker run clip and height rule and the walker
stand-in are now built (the next two sections); rain stays undrawn by decision. Signal bytes are received but lenses
are not lit; articulated-bus bend, livery materials, per-slot metal/grime/roughness, seated walker poses, bags,
umbrellas and outfit bits are missing or approximated, and no train model is exported, so trains draw as boxes.

## Outputs, protocol and operations

Measured on Kit (RTX 3090, 1280 × 720 unless stated) in the cold-start `check_outputs_parity.py` run on a quiet GPU
that passed 97/97 (`out/kitgate/P3_outputs_parity.log`; the check runs with `--aa off`; results in
`out/spikes/outputs_parity/results.json`), unless another source is named:

- **Capture contract.** A capture without a camera, with a `pos` or `quat` that is not finite numbers of the right
  length, or with a zero quaternion answers `bad_request`; an unknown output answers `unsupported_output`; the next
  capture is served. `depth_max` is `min(far, 1000)` (`far` 20000 gives 1000, `far` 500 gives 500) and the semantic sky is
  class 0 at a depth of at least 0.999 × `depth_max`. The timing block carries Unreal's keys (`render_ms`,
  `readback_ms`, `renders`, `rgb_ms`, `depth_ms`, `semantic_ms`, `albedo_ms`, `normal_ms`, `total_ms`).
- **Path tracing.** `render_mode="pathtrace"` with `samples_per_pixel` reaches the renderer through the Python API. A
  path-traced RGB capture at 8 spp took 324.6 ms in total, against 170.9 ms for the raster rgb + depth + semantic
  capture of the same view in that run. The RMS error against a 512-spp denoised reference falls from 67.7 at 1 spp to
  21.0 at 64 spp with the denoiser off, and the denoiser at 4 spp lowers it from 56.2 to 17.4. A Kit frame adds at most
  32 samples and `spp` is spread evenly over `ceil(spp / 32)` frames (33 renders 2 × 17), the other planes of that
  capture stay raster, and no frame was compared with Unreal's path tracer.
- **Guides.** `albedo` and `normal` are served although not announced: 27,713 distinct albedo colours on the test view,
  unit normals that are world-space (a straight-down camera reads (128, 255, 127) at yaw 0 and 90), and a cost of 17.3 ms
  (albedo) and 37.3 ms (normal) in a four-plane capture. Kit's albedo AOV is half resolution and is upsampled by nearest
  neighbour; it is not shown to equal Unreal's base colour.
- **Warm frames.** `warm` is honoured: a first capture is a cut (16 warm frames, 18 renders), the same pose renders 2
  frames, and `warm` 5 renders 6. `burst` is accepted and changes nothing.
- **Load report.** `render.loaded` carries Kit's file-loading count. In one Kit session with nothing loading it read 0 at
  attach and `world.wait_until_loaded()` before any tick returned in 0.37 s. Kit 106.5 exposes no shader-compile counter,
  so the first capture can still take 47 s to 3 min after the report reads 0.
- **Operations.** `--quality low | medium | high | cinematic` writes a table of RTX settings (AO, global illumination,
  reflections, texture ceiling, subframes) and reads it back; `high` is Kit's own state and writes nothing. Only the
  default `high` ran on Kit, so the effect of the others on the image and the tick time is **unmeasured**: no artifact
  holds an A/B run. `--gpu N` selects the render GPU (index 0 ran). The launcher starts the core and the renderer; three
  cold launcher runs read `READY in 9:31`, `9:36` and `12:45`
  (`docs-vitepress/how-to/run-omniverse-renderer.md`).
- **Tiled captures above 4096.** A side above 4096 is rendered as tiles of at most 4096 and stitched, so a non-RGB sensor
  can ask for up to 8192 per axis. This ran on Kit: 1920 × 1080 to 6144² all answered, and 8192² came back in 4 tiles
  of 4096² in 15.9 s of capture time (22.3 s wall). Against a direct 2048² capture of the same view the depth differs by
  0.007 % at p99 and the semantic plane agrees on 99.993 %. The vertical aperture offset sign the code assumes is
  confirmed (a 1280 × 720 frame rendered as four 640 × 360 tiles equals the untiled frame), and there is no real tile
  seam: the difference along the tile borders is as large between two untiled captures as between tiled and untiled,
  because the band holds the image centre's edges, whose pixels change between renders. Before tiling, one product at
  6144² ran the 24 GiB GPU out of memory and killed Kit. Under foreign GPU load the guard refuses products that no
  longer fit, and a dev-session Kit that had been reloaded 17 times died in a tile the guard had approved; the cold
  start on a quiet GPU did not fail.

## Actors: lamps, trains, walkers, glass and boxes

These were rebuilt after the outputs work. The Kit figures come from the **dev session** on a healthy renderer
(`out/spikes/actors_parity/FINAL.md`, 2026-12-11, reloaded 10 to 11 times, probe median luma 83–95 against 97 at the cold
start, never degraded): they show that the code path works and are not cold-start acceptance evidence. The host checks
pass on the final code (`check_actors_parity_host.py` 49/49, `check_walkers_pool_host.py` 20/20,
`check_walkers_run_host.py` 24/24, and `check_pools_host.py` 15/15 on its second run: the first run read 9/15 under a
machine load average of about 37, with missing `render.state` ticks and empty pose samples, and the cause was not
investigated beyond the clean second pass).

- **Lamps.** Each vehicle has one merged `LampLens` mesh, so a lamp change is one USD write per vehicle instead of one
  per role. By day **and by night**, brake, tail, both blinkers and head lamps reach 50 % and 90 % of the change in 0
  ticks, on and off, on 3 police cars (8 of 8 checks), the colours are right (red, amber, white, siren red/blue), and the
  blinker and siren match the state clock on 27/27 ticks per car and phase. The earlier delay came from Kit's own
  DLSS-family anti-aliasing, which smears a change for many frames, so the default is now FXAA (`kit_host --aa fxaa`).
  The lamp phase costs 4.48 ms p50 for 92 vehicles toggling every lamp every tick (4.09 ms in the earlier run), against
  0.28 ms steady and 17.00 ms for the per-role meshes.

  | `--aa` | lag 50 % on/off | lag 90 % on/off | still-frame noise (mean, pixels above 60) |
  |---|---|---|---|
  | `fxaa` (default, op 2) | 0/0 | 0/0 | 0.418/255, 598 px |
  | `off` (op 0) | 0/0 | 0/0 | 0.386/255, 280 px |
  | `taa` (op 1) | 0/0 | 2/1 | 0.535/255, 900 px |
  | `dlss` (op 3, Kit's former default) | 2/never | 7/never | 0.720/255, 1443 px |
  | `dlss` with a history reset | 0/0 | 4/never | 4.945/255, 40,729 px |
  | `dlaa` (op 4) | 1/never | 5/never | 0.443/255, 41 px |

  Lag is in ticks; “never” is not within 8 ticks. The table is the day measurement; the final run measured the default
  (`fxaa`) at night as well: 0/0.
- **The stuck night lens is closed.** An earlier run saw one car in three keep a static lens after a stage-wide re-sync
  (the night sublayer, or a lamp-mode switch). On the final code and a healthy renderer no car stayed static in any of
  three lens variants (`baseline`, `unique_offset`, `attr_set`): 36 car-cycles of day/night alternation over three
  police cars reusing `/Sim/Vehicles/V102–V104`, lens change on a brake toggle 158 / 173.2 / 188 (min / median / max),
  with a gate that a black renderer cannot pass (every lens mask has pixels and the whole frame changes when the lamps
  toggle). `baseline` stays the default. [INFERENCE] The earlier sighting was the dev session's black-raster defect, since
  those runs were on a session reloaded more than once; the old runs were not repeated to confirm it. The night colour
  test was loosened after its first run (the night grade pushes amber toward yellow and blue toward white) and passed
  in the final run.
- **Trains.** Train cars are drawn as rigid boxes of 15.5 × 2.6 × 3.6 m (no model is exported), class 0, no label rows,
  as in Unreal. The coverage check gave 1.000 for each of 3 cars (17,503 / 5,517 / 1,988 visible pixels); 4/4 checks.
- **Vehicle boxes and glass.** A kind without a prototype is drawn as a labelled box of the hello's size. Vehicle glass is
  one opaque dark glossy material, as in Unreal, with the glass over lamp lenses cut out so the lamps show; a glass piece
  whose lamp-near area exceeds 1 m² counts as a window. The cap fixed the box truck, whose `Lamps/Head` mesh holds a
  2.77 m² sheet behind the windshield and had made 2.83 m² of its windshield a cutout. An A/B on the M3 avenue view
  measured the same metered exposure with the override and with the prototype's own glass (0.375 EV and 0.375 EV). On
  the final code the cabin-marker test shows the marker through 0 of 28,570 windshield pixels of the override glass and
  through 27,069 (94.7 %) of the prototype's own, and a box drawn for the kind `mercedes` is labelled with its actor id as
  a car (5,050 px; instance mask against the projected box IoU 0.94).
- **Walkers.** Bodies use Unreal's height rule (target 1.77 m male, 1.65 m female, 1.22 m child; scale clamped to
  0.7–1.1); on Kit the heights read female 1.62 m, male 1.75 m and child 1.17 m (the bottom of the child's band, target
  1.22 m), and male > female > child. A walker above 2.6 m/s plays the run clip `s_rushed_run`, retargeted from the
  100STYLE `Rushed_FR` take (23 frames at 30 fps, natural speed 2.795 m/s) for all 49 Rocketbox bodies; 2.6 m/s and
  below walks (the renderer log showed `s_rushed_run` at 3.4 m/s and `s_neutral_walk` at 1.4 m/s). A walker whose body
  layer is missing is drawn as a 0.42 × 1.72 m cylinder, labelled and keyed like a body: it measured 1.56 × 0.45 m at
  13.8 m against 1.72 × 0.42 m expected, inside the check's tolerance (the 1.56 is the visible part at that distance).
  All of these ran on Kit in the dev session.

## M3: what passed and what is not guarded

The original run measured the four presets on one fixed avenue view (three API vehicles, a parked truck, 1280 × 720, AA
off), with `dome_k` golden 0.7 and dusk 0.55; the later re-fit follows the table's discussion:

| Preset | Median Y | Mean Y | Metered EV | Key error (luma) |
|---|---:|---:|---:|---:|
| day | 39.3 | 63.4 | +0.540 | +1.1 |
| golden | 35.0 | 51.5 | −1.476 | +1.8 |
| dusk | 24.2 | 35.3 | −1.500 (floor) | +1.3 |
| night | 15.6 | 30.7 | −0.350 | +0.4 |

The ordering passes at gaps of 4.4 / 10.6 / 8.6 (median) and every key is within 8 luma of `255·key`. The meter's own
update, replayed from the recorded EV/median series, gives 0.000 EV error; a 24-tick trace shows no sustained 2-cycle;
the first delivered frame after a cut is at the final EV (1.66). The +1 EV / −1 EV test gives 2.0× / 0.47×. Night
emission passes as an A/B: windows 6.0 % of building pixels at Y ≥ 150, lamps lift the frame mean 19.7 → 32.8 and the
pavement +27.3 luma, and the nearest vehicle's beam adds +16.4 luma 9 m ahead.

The `dome_k` re-fit (golden 0.7 → 0.25, dusk 0.55 → 0.30 → 0.18, `README_M3.md` §8.1 and §9.3) was measured on four views: this avenue,
an aerial, `weather_time` and avenue from above (Lenox eye level was excluded because this host's core cannot load its
tiles). Median luma before → after the first re-fit (dusk 0.30), with the metered EV after in brackets:

| View | Golden | Dusk |
|---|---|---|
| avenue | 35.0 → 32.8 (−0.39) | 24.2 (on its −1.5 floor) → 23.4 (−0.81) |
| aerial | 35.4 → 34.0 (−0.41) | 22.4 → 23.7 (−0.59) |
| weather_time | 34.2 → 34.4 (−0.72) | 33.8 (on the floor) → 24.1 (−1.28) |
| avenue from above | 33.8 → 35.5 (−0.34) | 23.8 → 22.9 (−0.47) |

On the clean dev session the same four views read `weather_time` dusk at −1.43 with `dome_k` 0.30, only 0.07 EV from the
−1.5 floor, so the no-pinned-EV bar failed. The metered value was correct for that low camera, which sees mostly the dusk
sky, so the dome scalar was refit rather than the margin moved. Dusk metered EV on the four views (README_M3.md §9.3):

| dusk `dome_k` | avenue | aerial | weather_time | avenue from above | closest to −1.5 |
|---|---|---|---|---|---|
| 0.30 | −0.85 | −0.66 | −1.43 | −0.36 | 0.07 (fails the 0.2 bar) |
| 0.24 | −0.63 | −0.43 | −1.24 | −0.08 | 0.26 |
| **0.18** (shipped) | −0.30 | −0.25 | −1.06 | +0.18 | 0.44 |

At 0.18 no metered EV is within 0.2 EV of a clamp (closest 0.44), every median is within 2.5 luma of its key, and dusk
stays below golden on all four views.

Cost: the preset switch is **p50 133 ms / max 149 ms** (budget 250; the original 100 ms bar fails because Kit resyncs
4,498 changed shader prims), the emission switch 121 / 137 ms, the per-capture lamp/beam update 2.2 / 2.7 ms, and the
meter 1.5 / 2.1 ms (budget 3). The M3 tick is p50 1,006 / p95 1,147 ms with all outputs and the preset-switch ticks
included. The walkers regression with emission on is 12/12 at p50 199.0 / p95 201.0 ms; the earlier emission-off
control was 189.3 / 190.6 ms, so emission costs about 10 ms there.

**Not-guarded list.**

- **`dome_k` is a fitted constant.** Golden 0.25 and dusk 0.18 were fitted on four views, not transferred from an
  independent measurement, and Lenox eye level was not covered. After the re-fit dusk is no longer pinned to its floor
  (EV −0.30 at the check avenue, −1.06 at the worst view), so the ordering at those views is less constructed than
  before, but a view that was not used for the fit has not been measured.
- **No live-motion or multi-camera night coverage.** The M3 check uses dt = 0 and one camera. Lamp/beam selection
  thrashes between cameras more than 10 m apart, and `RESELECT_M` is per layer, not per camera. The walkers regression
  covers its own configuration, not the M3 view.
- **Vehicle lens refresh.** The lens follows its lamp bit on the next capture by day and by night (see Actors above; 0 ticks
  of lag, no stuck lens in 36 day/night car-cycles). The beams are real lights and refresh. This is measured on 3 police
  cars in the dev session, not as a cold start.
- **The first 10–60 captures after a light or preset change settle through RTX history.** The check always waits 10
  warm + 12 measured captures; there is no `env_settling` flag a script could read.
- **4 warm passes on a cut, not Unreal's 16.** A large exposure error after a cut may not be fully converged on the
  first delivered frame; `exposure_cut` and `exposure_warm_passes` expose it.
- **Replay look overrides are applied approximately, against a synthetic take.** `sun`, `film.Expo` and `Sat` are
  applied; the other film keys become a fitted colour correction, a vignette and grain; `fog`, `aerial` and `atmosphere`
  become extinction-only distance fog. Not reproducible: fog in-scatter, volumetric fog, `atmosphere.mie_g`,
  `multi_scattering`, `ground_albedo` and a real-time sky light, so far geometry darkens where Unreal hazes toward the
  sky colour (about 14 % at 600 m at the take's density). Measured with the real `replay.mjs --attach` against a
  **synthetic** take (no takes exist under `/data0` on this host): grade 4.64/255 against 8.41/255 ungraded, vignette
  profile mean error 0.049, grain 0.0114 against 0.0081 calibrated (about 40 % low), fog opacity error 0.007–0.021, and
  26 of 26 keys recorded with 6 unsupported. A real take was not replayed.
- **Unknown-preset fallback, `--no-env`, manual exposure outside day, pathtrace groups and long-run memory are not
  covered by the M3 check.** The uid/OOM note stands: the walkers configuration failed twice at the first render with
  host swap exhausted and passed afterwards without a code change; the cause is unproven.
- **The uid table is unchanged.** M3 adds 4,498 emissive material switches but no new semantic instances; the 65,533
  ceiling and the `roof_structure` release still govern labelling at scale.
- **AgX is a decision, not a gap.** The owner chose ACES for the Omniverse client, so the page's AgX look is not
  reproduced. Whole-city streaming is built and opt-in; its limits are in the M4 paragraph above.
- **The mean-luma ordering and the multiview no-pinned-EV bar are closed (2026-12-11).** The old check "luma ordering
  (mean, gaps ≥ 2)" read night above dusk by 1.9 and the multiview bar failed at `weather_time` dusk (−1.30 to −1.43
  against the −1.5 clamp). Single-variable captures on Kit (`README_M3.md` §9) found no calibration error: street and
  vehicle lamp lenses move the night mean by 0 and +0.4, FXAA reads 2.3 below `--aa off`, and most of the extra ~+5 was
  a dev-session defect (a reload deleted six rtx keys, so the meter raised the night exposure by 0.38 EV; the same code on
  the repaired session reads night 35.4, not 38.7). What is left is legitimate emission: 10 % of night's pixels are lit
  windows and lamp-lit surfaces, so dusk's and night's full-frame means are tied. The check therefore orders day >
  golden > dusk on the full-frame mean and dusk > night on the mean of the pixels below Y = 100 (gap 6.1 against a bar of
  2), next to the median ordering. The no-pin bar passes after refitting the dusk dome scalar from 0.30 to 0.18
  (weather_time dusk −1.43 → −1.06; the closest metered EV is 0.44 from a clamp).
- **The night dome was channel-swapped.** `tools/usd/sky_presets.py` wrote the night dome's glow into `cv2.imwrite` in
  RGB order, so Kit saw a bluish horizon instead of the warm glow. The writer now flips the channels and the EXR was
  regenerated (mean 0.02, median 0.0176); a rendered frame with the corrected dome was not inspected for horizon colour.

## Open risks

![Likelihood and impact of the open risks](/diagrams/exB-risk-matrix.svg)

*The register's original ten risks at a glance; the M3 section adds two environment-specific ones (the fitted look and
the 10–60-capture settling after a change). Likelihood is the chance the risk bites before the MVP is accepted; impact
is on a dataset or a product promise. Look at the top-right cell: far-camera ground fill and one-full-rate-group are
both near-certain and high impact, because either can break a synchronous tick. The depth-lag risk (1) is the one most
likely to produce a subtle dataset bug rather than a visible failure; licensing (9) is lower-likelihood only because
the live client releases the recorded `/Sim` stage.*

**The tick p95.** The owner accepted 334 ms, but the accepted figure is not a solved budget. The tail is the core and
transport plus the capture; the renderer's own capture was ~100 ms p50. A second full-rate sensor group would add
hundreds of milliseconds, and there is no design for sharing one render across groups. A frame-rate promise is therefore
measured on the target camera and scene, not extrapolated from M1.

**Depth lag: resolved on the API path, open in the S4 rig.** The S4 rig's `distance_to_image_plane` returned the
previous capture while RGB and semantic were current, in both write orders and both write paths. `check_step0.py` then
teleported an actor between ticks through the Python API and found depth, semantic and RGB all from the tick's own
capture at subframes 1 and 2, with a failing negative control, so a depth sensor is not one capture late. Depth values
were not compared with Unreal's.

**Lamps after first draw: closed.** The old finding was that a `displayColor` re-tint of an already drawn prim did not
refresh in S3's trials, so a lamp changing state after its actor was drawn had no refresh path. With one merged lens
mesh per vehicle bound to the vehicle's own material, and FXAA instead of Kit's DLSS-family default, a lamp change reaches
the image on the next capture, by day and by night (dev session, 3 of 3 cars, 0 ticks of lag, no stuck lens in 36
car-cycles). The street lamps and the 12 beam lights are separate real lights and refresh. What is not proven is the same
on a cold start, with other vehicle kinds, or for signal lenses (not lit in either client).

**The environment is fitted on four views.** The preset switch, the dome scalars and the meter's keys were accepted on
one avenue view and the dome scalars were then re-fitted on four. Nothing was measured for a moving camera, a high
camera beyond the aerial view, Lenox eye level or several night cameras; lamp/beam selection is per layer and thrashes
when cameras are far apart. The mean-luma ordering check is replaced by an emission-aware one (below). Treat the frames as a credible look, not a reproduction claim.

**A preset or light change settles over 10–60 captures.** RTX temporal history means the first seconds after a preset
or light change are not the steady image. There is no `env_settling` flag; a dataset script that captures immediately
after `set_weather` can record a transitional frame. The preset switch itself costs ~133 ms, which is inside one 0.9 s
tick but is not free.

**Far-camera ground fill cost.** The core's fill cost tracks the number of distinct 5 cm cells of its cache lattice,
not pixels. The
measured bench on 2026-12-05: 72.5 ms warm at a 3 m top-down view, 6,043 ms at 25 m and 8,305 ms at 80 m, with the 25 m
and 80 m views barely helped by the cache because almost every pixel is a new cell. A close semantic camera is fine; a
high or far one cannot meet a synchronous budget with the fill on. The available mitigations — close semantic cameras,
`ground_classes: "renderer"`, or a different data structure for the fill — are not a general fix today.

**Whole-city scale and the uid table.** The block is 24 tiles; the repository has 3,532 near tiles (925.9 km²) and 261
far tiles, and they are now exported to USD and streamed (`--stream`; see [How the whole city loads in Omniverse](/explanation/omniverse-streaming)).
The earlier estimates of ~38 GB of text, ~29 h of serial conversion and no labelling strategy were superseded by the
export itself: 31,068 files, 10.1 GB as binary `.usdc`, with class-only labels on static scenery. The label limit
did not go away: a labelled instance per building still does not fit Kit's 65,533-uid table, unloading a tile gives
no entries back, and stream mode handles it by budgeting the resident tiles and recreating the render product at
44,000 entries (about 3 s). The "100 km²" cap that these docs once attributed to NVIDIA is the bounding-box limit of
NVIDIA's Aerial Omniverse Digital Twin GIS pipeline (25 km² recommended, 100 km² hard), not a Kit, RTX or USD stage
limit. What stays open is in the M4 paragraph of "What is built and what is not": a fixed pedestrian pool, class-only static labels, teleports of minutes, and the probes marked failing.

**Cold start.** A new Kit process can spend minutes compiling PSO/MDL shaders before its first frame: ~7.3 min in S3,
~13 min in M0 with a cold cache, against a documented 5–10 min budget. The process spins at several hundred percent CPU
with 0 % GPU, which is not a hang. Through the launcher three cold runs read `READY in 9:31`, `9:36` and `12:45`, and the
first capture took 47 s, 59 s and 3:06 (`docs-vitepress/how-to/run-omniverse-renderer.md`, "Expected timings"). The
dev session measured 648 s and 1,216 s inside Kit for two cold starts, and one launcher cold start on a shared GPU took
14.4 min. The `render.loaded` report does not count shader compiles, so it can read 0 before the first capture has paid
them. A warm cache helps, and one Kit process at a time is an operational rule on this machine because concurrent runs
distorted the measurements.

**GPU memory on a shared card.** A Kit process holds 6.5–7 GiB with the stage idle, and a capture product raises that
(14.2 GiB after a 4096² product). The capture guard checks free memory before it creates a product and refuses one that
does not fit with `internal`, instead of letting Kit die. It sees only memory in use at that moment, gives no credit for
memory Kit keeps after a 4K-or-larger capture, and cannot see another process allocating at the same time. With 3 to 8
Blender jobs on the card (14–19 GiB) Kit died of `ERROR_OUT_OF_DEVICE_MEMORY` twice and the guard refused products. Run
the renderer on a GPU that nothing else uses.

**One sensor group per capture.** Two products in one step cost +396 to +522 ms, and pausing a product breaks its
annotators. A tick with several full-rate groups is therefore not served. Sequential groups each pay their own render
and, if the size changes, a warm-up.

**Build-specific Fabric and USD behaviour.** `XFormPrim` deadlock/SIGSEGV, PointInstancer instances not drawn under the
fast delegate, inline-wheel local matrices ignored, annotator starvation after pausing a product, the depth annotator's
frame offset and the 65,533-uid table are Kit 106.5 / Isaac Sim 4.5 findings. They are documented so a move to Isaac Sim
5.x starts with a spike re-run, not an assumption that the workarounds are permanent.

**Licensing.** The live pool draws Rocketbox bodies (MIT) and 100STYLE clips (CC BY 4.0) only; CARLA peds24 bodies carry
MetaHuman-derived terms that forbid building datasets from them. The composed `scene.usda` still references the
recorded `/Sim` stage, whose pedestrians are peds24 bodies; the live client releases that reference at open
(`scene.release_recorded_sim`), but an export that leaves it composed still contains them. A dataset drawn from such a
stage would need that reference removed or `/Sim` hidden.

**S2's fixed layout was extrapolated.** The exporter fix is in place, but the exact fixed layout was not rendered in the
spike; the 91–95 % roof result comes from the same geometry as plain references, not from the shipped authoring. A
short re-run would close the gap.

## The owner's decisions

The owner accepted the M1 vehicle tick p95 of 334 ms on 2026-12-04; that is the one explicit tick-budget waiver in the
record. The M3 decisions of 2026-12-07 are also binding: **ACES** tone mapping (no AgX LUT), **rain stays undrawn**,
weather is exactly what the core sends, the four presets come from Unreal's sun table, exposure ports Unreal's meter,
and night emission is real light. The env/emission switch budgets were raised to 250 ms and the meter bar to 3 ms after
the true measurements; those are accepted measured costs, not passed original bars. The proposal's other recommended defaults, used by the plan until answered, are also the working assumptions:
treat dataset generation as a use case, so Rocketbox and procedural walkers only and labels should be deterministic;
the 24-tile block plus the far skyline for the MVP (the block remains the default and the parity reference; the whole city followed as an opt-in mode, see the M4 paragraph in "What is built and what is not"); headless Docker on the host
network as the product path and the desktop window as an artist tool; one GPU and one Omniverse renderer, with
multi-GPU routing deferred; stay on Isaac Sim 4.5 until the MVP is accepted and re-run the spikes before moving; ground
classes from the core by default, with `--renderer-ground-labels` as the opt-out; and the tile export as sufficient,
with no cell, chunk or landmark parity with Unreal.

The live client's release of the recorded `/Sim` playback is an engineering decision in the same spirit: the viewing
stage still plays the recording, but a live capture contains only pool-drawn actors, so a live frame never mixes the
recorded peds24 crowd with the live Rocketbox pool.

Recorded 2026-12-10, **reversed 2026-12-13**: streaming had been put out of scope, with cells, chunks, landmarks and
whole-city coverage not planned, and the 24-tile block plus the far ring as the coverage tier. The owner reversed that:
whole-city coverage in Omniverse is in scope and was built (see [How the whole city loads in Omniverse](/explanation/omniverse-streaming)).
What stands from the original line is the tile-based design: there is still no cell, chunk or landmark parity with
Unreal. The Python package is
`spatialtwin` (0.3.0) with `valdrada` as a deprecated alias, and the product name stays Valdrada.

Recorded 2026-12-11: **final cold-start acceptance re-runs are skipped because the GPU is shared** with other work. The
earlier quiet-GPU results are the accepted evidence: `check_outputs_parity.py` 97/97 (including the tiled 8192²
capture), `check_m2.py` 30/31, `check_pose_change.py` 14/14. The final code was exercised in the dev session instead
(next section).

## Evidence on the final code

**What was measured where.** There are three kinds of result, and none of the second kind is a cold start.

| Kind | What it covers | When and on what |
|---|---|---|
| **Cold start, quiet GPU** (accepted) | `check_outputs_parity.py` 97/97 (`--aa off`, including 8192² in 4 tiles), `check_m2.py` 30/31, `check_pose_change.py` 14/14 (tick p50 0.91 s; 13/14 on the shared GPU, only the 1.5 s tick bar at 1.55 s), the replay-look stage of `check_m3.py` (10/10 with `sharp`), the size ladder up to 8192² | 2026-12-10, earlier code (before FXAA became the default, the glass cap, the final lamps and the dusk refit) |
| **Dev session, final code** (functional) | `check_m3.py` 47 / 0 / 3; the shipped ordering bars alone 3/3; `conformance_api.py --no-large` 34 PASS / 0 FAIL / 2 UNSUPPORTED / 1 SKIPPED; Unreal's `e2e_api.py` and `e2e_check.py` unchanged; all 22 `PythonAPI/examples` scripts; the actor sections (lamps day and night, boxes, trains, walkers, run clip, glass, lamp cost, stuck-lens) | 2026-12-11, a session whose health probe was `ok`, GPU shared with Blender jobs (3 to 21 GiB) |
| **Host** (no Kit) | `check_env_host.py` 46/46, `check_ops_host.py` 43/43, `check_outputs_host.py` 126/126, `check_pools_host.py` 15/15, `check_walkers_pool_host.py` 20/20, `check_walkers_run_host.py` 24/24, `check_actors_parity_host.py` 49/49, `test_kit_session.py` 65 tests | the final code; the env, ops, outputs and kit-session counts were last run before the closing edits, the actor counts after |

Details of the dev-session runs (`out/kitgate/RESULTS.md`, `out/kitgate/F/`, `out/kitgate/M3Close/`):

- **Unreal gates, unchanged scripts, core on 2470, 1280 × 720.** `e2e_api.py` labels: instance frames 60 of 60, 358 label
  rows, 0 missing and 0 area mismatches, the taxi named in 60 of 60 frames, road 26.7 % / sidewalk 7.8 %, a path-traced
  frame. Actors: 22 vehicles and 24 walkers spawned, 18 and 21 moved, 32 API actors in the labels. Wheels: hub share
  0.968 / 0.976. Lamps: taxi and SUV headlamps lit (8,570 and 17,697 px at four times the median). `e2e_check.py` exit 0,
  72 files, 50 ticks, mean tick 7.83 s. An earlier pass of the labels group read 43 of 60 instance frames because the
  capture guard refused 17 frames under foreign GPU load; the clean pass is the one quoted.
- **Examples.** All 22 `PythonAPI/examples` scripts including `find_buildings.py` and the tutorials exit 0.
  `tutorials/segmentation.py` first hit a 600 s timeout under 100 % GPU load and passed on a longer limit.
- **`conformance_api.py --no-large`.** 34 PASS / 0 FAIL / 2 UNSUPPORTED (expected) / 1 SKIPPED of 37 surfaces. The skipped
  row is the 4000 × 2200 / 8192 × 8192 capture, above the owner's 1920 × 1080 cap on the shared GPU. The weather rows
  pass: aerial preset luma median 38 / 32 / 23 / 16, mean of Y < 100 37.3 / 34.0 / 29.8 / 24.4, +1 EV 1.87×, −1 EV 0.48×.
  An earlier run on a session after two reloads read 30 PASS / 4 FAIL with luma 0.0; it measured the black-raster defect,
  not the harness, and is void.
- **`check_m3.py`.** The shipped replacement bars ran alone: median 39.4 / 33.6 / 22.8 / 16.3; full-frame mean
  62.5 / 49.7 / 35.9; dusk 30.2 > night 24.1 on the mean of pixels below Y = 100. Lamp A/B: +29.4 luma on the pavement, +4.3
  on the road, beams +14.8 / +6.8 / +3.0.
- **Void runs.** Every Kit run made on a dev session in the black-raster state is void: the first conformance run, the
  first `check_m3` lamp A/B, the lampstick runs and the night-mean A/B's first attempts. The `check_m3` night mean of
  38.9 measured then was about 3.3 too high for the same reason.

**Never run as a cold start on the final code, or not run at all, and why that is still true:**

- **Any cold-start (own-container) run of the final code.** Skipped by owner decision because the GPU is shared; a Kit
  cold start takes 10 to 13 minutes and the foreign Blender load killed Kit with `ERROR_OUT_OF_DEVICE_MEMORY` about ten
  times in the final gate batches. The dev-session numbers above are functional, not acceptance, evidence.
- **The full `check_m3.py` end to end with the shipped dusk-versus-night bar.** The 47 / 0 / 3 run used the first version of
  the bar (the Y < 100 mean ordered across all four presets at gap ≥ 1.5); the shipped bar (dusk > night only, gap ≥ 2)
  ran alone on the same data and passes. A full run takes about 50 minutes of Kit.
- **The output planes, the exposure and `check_m2.py`'s capture cost with FXAA as the default.** Those checks run with
  `--aa off` and last ran as cold starts before FXAA became the default.
- **The timing bars on a quiet GPU with the final code:** the +30 ms instance cost, the 1.5 s tick bar of
  `check_pose_change.py` and the 3 s three-group tick bar of `conformance_api.py`. They move with the GPU load of the
  moment (the tick p50 read 0.91 s quiet and 1.55 s beside Blender jobs).
- **The large-capture row of `conformance_api.py` and the size ladder on the final code.** Accepted from the quiet cold
  start of 2026-12-10 (8192² in 4 tiles); the row is above the 1920 × 1080 cap on the shared GPU.
- **A replay of a real take, two Kit renderers on one core, the `--quality` tiers' effect, and the `lampaa` section of
  `check_actors_parity.py`.** No takes exist on this host, no two-renderer scenario was built, no one measured the tiers,
  and the section was not part of the closing run.
- **The cold-start `--quality-flag` A/B path of `kit_host.py`** (`high`, another tier, `high` on a live renderer) runs the
  same delete of six RTX keys that blacked out the dev session's reloads; it was neither changed nor tested.
- **The night dome's horizon colour.** The channel swap in `sky_presets.py` is fixed and the dome regenerated; no rendered
  frame was inspected for the horizon colour.

## What would change this status

M2 and M3 have landed: all five outputs are served, and the environment, exposure and night emission pass their
checks (47 passed / 0 failed / 3 skipped on the final code). The remaining known failures are the M2 instance-cost
target (+102.7 ms at p95 in one run, +116 ms at p50 in the final run, against +30 ms) and the M1 vehicle p95 waiver.
A cheaper instance-segmentation source, not a re-export, is the lever for the cost. A cold-start run of the final
code would turn the dev-session results into acceptance evidence; a measurement of the `--quality` tiers would say what
they do; and a replay of a real take would replace the synthetic one. A held-out second view would turn the `dome_k` fit
and the preset ordering from a fitted result into an independent one, and a moving-camera night run would cover the
lamp/beam selection. A re-run of S2's fixed layout would replace the last extrapolation. A move to Isaac Sim 5.x would
need S1, S3 and S4 repeated before any of these numbers can be reused.

The measured figures are collected in [Measurements](/reference/measurements); the code map is in
[Omniverse client modules](/reference/omniverse-client); the design reasons are in
[Why the Omniverse backend is built this way](/explanation/omniverse-design), and the label consequences are in
[Ground truth](/explanation/ground-truth).
