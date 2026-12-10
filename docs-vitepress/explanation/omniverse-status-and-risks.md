---
title: Omniverse status and open risks
kind: explanation
---

# Omniverse status and open risks

The Omniverse backend is partly built and measured. This page separates what passed, what passed only under a
condition, what the owner accepted as a deviation, and what does not exist yet. The milestone definitions are in
section 8.2 of `docs/specs/omniverse-renderer-proposal.md`; the evidence is in
`tools/usd/omniverse/valdrada_omni/README_M0.md`, `README_M1.md`, `README_M1_walkers.md`, `README_M2.md`,
`README_M3.md` and the four spike reports in
`tools/usd/omniverse/spikes/`. Numbers from different scenes are not ranked against each other; a row is useful for the
cost or behaviour it isolates.

![Milestones M0 to M4 and spikes S1 to S4 with pass, partial and open status](/diagrams/exB-status-board.svg)

*The status board updated to 2026-12-07. Green is a pass, amber is partial, grey is open. Read the two different M1
verdicts: walkers passed 12/12, while vehicles passed 3 of 4 acceptance items and 9 of 11 checks — the owner accepted
its 334 ms p95 on 2026-12-04, which is a budget waiver, not a pass. S3 is amber for a scope reason: the synthetic
500-vehicle layout missed the 10 ms criterion, while the shipping pool's p50 is 7.65 ms. M2 and M3 are amber for
measured residuals (instance cost; fitted dome scalar and no rain), not for missing capability.*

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
(`capture.py:30`; `kit_host.py:48,526`), and `instance` and `labels` are produced from the same cached render product
as RGB, depth and semantic, with `code = id × 3,635,641 mod 2^24`. The scope limit is identity: only pool actor roots
get per-instance ids, so static scenery is class 0, and amodal fields are off unless the host runs `--amodal-cuboid`.
The acceptance run passed 30 of 31 checks; the one failure is the +30 ms cost target.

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
from `env.night` (4,498 emissive window material slots, 64 street lamps, 12 vehicle beam lights). Since 2026-12-10 it
also applies a replay's look as far as RTX raster allows: `sun`, `film` (exposure, saturation, a fitted colour
correction, vignette and grain) and `fog`/`aerial`/`atmosphere` as distance fog, extinction only. Every key is recorded
as applied, approximated, equivalent or unsupported, with a reason, and the capture's timing block carries the list.
Rain is parsed and not drawn. The original acceptance run is **33 passed / 0 failed / 3 skipped**; the three skips are
the two nested regressions and the tick-vs-M2 line, run separately as **check_m2.py 30/31** and
**check_m1_walkers.py 12/12**. The 2026-12-10 run with the four-view and replay-look checks added is **45 passed /
1 failed / 3 skipped (50 checks)**; the failure is the mean-luma ordering, described below. The unguarded edges are
listed in the next sections.

M4, streaming, is out of scope by owner decision (recorded 2026-12-10), not open work. The stage is one static 24-tile
block; a camera outside it sees the far ring and nothing near. M5, product hardening, is partly built: a one-command
launcher (`run_omniverse.py`) and the Python API's `get_renderer_info()` and `wait_for_renderer()` exist, but there is
no packaged release, no WebRTC viewing path and no CI smoke test. Of M6's options, path-traced RGB, albedo and normal
and a render-GPU choice are now built (next section); rain stays undrawn by decision; signal lenses, trains and the
other actor items in the next sentence are unchanged by this update. Within the drawn content, trains are parsed for
state size but not drawn; signal bytes are received but lenses are not lit; articulated-bus bend, wheel-accurate
trains, livery materials, per-slot metal/grime/roughness, seated walker poses, bags, umbrellas and outfit bits are
missing or approximated.

## Outputs, protocol and operations (2026-12-10)

Measured on Kit (RTX 3090, 1280 × 720 unless stated), from `out/spikes/outputs_parity/results.json` and
`renderer.log` unless another source is named:

- **Capture contract.** A capture without a camera, with a `pos` or `quat` that is not finite numbers of the right
  length, or with a zero quaternion answers `bad_request`; an unknown output answers `unsupported_output`; the next
  capture is served. `depth_max` is `min(far, 1000)` (`far` 20000 gives 1000, `far` 500 gives 500) and the semantic sky is
  class 0 at a depth of at least 0.999 × `depth_max`. The timing block carries Unreal's keys (`render_ms`,
  `readback_ms`, `renders`, `rgb_ms`, `depth_ms`, `semantic_ms`, `albedo_ms`, `normal_ms`, `total_ms`).
- **Path tracing.** `render_mode="pathtrace"` with `samples_per_pixel` reaches the renderer through the Python API. A
  path-traced RGB capture at 8 spp took 334 ms in total, against
  145 ms for the raster rgb + depth + semantic capture of the same view. The RMS error against a 512-spp denoised
  reference falls from 67.7 at 1 spp to 21.0 at 64 spp with the denoiser off, and the denoiser at 4 spp lowers it from
  56.2 to 17.4. `spp` is rounded up to whole 32-sample frames, the other planes of that capture stay raster, and no
  frame was compared with Unreal's path tracer.
- **Guides.** `albedo` and `normal` are served although not announced: 27,993 distinct albedo colours on the test view,
  unit normals that are world-space (a straight-down camera reads (128, 255, 127) at yaw 0 and 90). Kit's albedo AOV is
  half resolution and is upsampled by nearest neighbour; it is not shown to equal Unreal's base colour.
- **Warm frames.** `warm` is honoured: a first capture is a cut (16 warm frames, 18 renders), the same pose renders 2
  frames, and `warm` 5 renders 6. `burst` is accepted and changes nothing.
- **Load report.** `render.loaded` carries Kit's file-loading count. In one Kit session with nothing loading it read 0 at
  attach and `world.wait_until_loaded()` before any tick returned in 0.37 s. Kit 106.5 exposes no shader-compile counter,
  so the first capture can still take 47 s to 3 min after the report reads 0.
- **Operations.** `--quality low | medium | high | cinematic` writes a table of RTX settings (AO, global illumination,
  reflections, texture ceiling, subframes) and reads it back; only the default `high` ran on Kit, so the effect of the
  others on the image and the tick time is **unmeasured**. `--gpu N` selects the render GPU (index 0 ran). The launcher
  starts the core and the renderer; one recorded session took 10 min 31 s from the command to the first frame
  (`docs-vitepress/how-to/run-omniverse-renderer.md`).

Not run on Kit: **tiled captures above 4096.** A side above 4096 is rendered as tiles of at most 4096 and stitched, so a
non-RGB sensor can ask for up to 8192 per axis. The tiling is covered by host tests (tile cover, frustum geometry, a
synthetic end-to-end stitch); whether RTX honours the vertical aperture offset the way the code assumes, whether the seams
are invisible and whether 8192² fits the GPU are unverified. Before tiling, one product at 6144² ran the 24 GiB GPU out of
memory and killed Kit.

## M3: what passed and what is not guarded

The original run measured the four presets on one fixed avenue view (three API vehicles, a parked truck, 1280 × 720, AA
off), with `dome_k` golden 0.7 and dusk 0.55; the 2026-12-10 re-fit follows the table's discussion:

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

The `dome_k` re-fit (golden 0.7 → 0.25, dusk 0.55 → 0.30, `README_M3.md` §8.1) was measured on four views: this avenue,
an aerial, `weather_time` and avenue from above (Lenox eye level was excluded because this host's core cannot load its
tiles). Median luma before → after, with the metered EV after in brackets:

| View | Golden | Dusk |
|---|---|---|
| avenue | 35.0 → 32.8 (−0.39) | 24.2 (on its −1.5 floor) → 23.4 (−0.81) |
| aerial | 35.4 → 34.0 (−0.41) | 22.4 → 23.7 (−0.59) |
| weather_time | 34.2 → 34.4 (−0.72) | 33.8 (on the floor) → 24.1 (−1.28) |
| avenue from above | 33.8 → 35.5 (−0.34) | 23.8 → 22.9 (−0.47) |

No metered EV is within 0.2 EV of a clamp any more (closest: `weather_time` dusk at −1.28 against the −1.5 floor), every
median is within 2.5 luma of its key, and dusk stays below golden on all four views.

Cost: the preset switch is **p50 133 ms / max 149 ms** (budget 250; the original 100 ms bar fails because Kit resyncs
4,498 changed shader prims), the emission switch 121 / 137 ms, the per-capture lamp/beam update 2.2 / 2.7 ms, and the
meter 1.5 / 2.1 ms (budget 3). The M3 tick is p50 1,006 / p95 1,147 ms with all outputs and the preset-switch ticks
included. The walkers regression with emission on is 12/12 at p50 199.0 / p95 201.0 ms; the earlier emission-off
control was 189.3 / 190.6 ms, so emission costs about 10 ms there.

**Not-guarded list.**

- **`dome_k` is a fitted constant.** Golden 0.25 and dusk 0.30 were fitted on four views, not transferred from an
  independent measurement, and Lenox eye level was not covered. After the re-fit dusk is no longer pinned to its floor
  (EV −0.81 at the check view), so the ordering at those views is less constructed than before, but a view that was not
  used for the fit has not been measured.
- **No live-motion or multi-camera night coverage.** The M3 check uses dt = 0 and one camera. Lamp/beam selection
  thrashes between cameras more than 10 m apart, and `RESELECT_M` is per layer, not per camera. The walkers regression
  covers its own configuration, not the M3 view.
- **Vehicle lens refresh is still first-draw-only.** The beams are real lights and refresh; the vehicle's own lens
  emissive uses the ATRK `displayColor` path and has no measured refresh after the actor is drawn.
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
  reproduced. Streaming is out of scope by owner decision.
- **The mean-luma ordering check fails.** On the 2026-12-10 run the old check "luma ordering (mean, gaps ≥ 2)" read day
  63.4, golden 49.1, dusk 35.3, night 35.0. The dusk mean does not depend on `dome_k`; the night mean is 35.0 against
  30.9 in the baseline run, with a metered night EV of +0.09 against −0.35 and the same median. The night preset, `night.py`
  and the lamp and window gains are unchanged and every lamp, beam and window check passes at its baseline number, so the
  cause is **unverified** (no control run; the default aerial fog and the disabled post effects are the changes that could
  touch the night frame).
- **The night dome file may be channel-swapped.** `README_M3.md` §8.5 records that `tools/usd/sky_presets.py` writes the
  night dome's glow through `cv2.imwrite` in RGB order, so Kit would see a bluish horizon instead of the warm glow. It
  was not fixed and not verified here.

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

**Lamps after first draw.** First-draw lamp state is correct. A `displayColor` re-tint of an already drawn prim did not
refresh in S3's trials, and one attempt changed a neighbouring car to an unexplained dark red. Paint avoids the problem
by never reusing a slot across colours; lamps cannot, so a lamp changing state after its actor is drawn has no measured
refresh path. M3 does not close this: the 64 street lamps and 12 beam lights are separate real lights and do refresh,
but the vehicle's own lens emissive still follows `displayColor` and is effectively a spawn-time property. A dataset
that needs a headlamp to switch on while the car is visible has no proven path.

**The environment is fitted on four views.** The preset switch, the dome scalars and the meter's keys were accepted on
one avenue view and the dome scalars were then re-fitted on four. Nothing was measured for a moving camera, a high
camera beyond the aerial view, Lenox eye level or several night cameras; lamp/beam selection is per layer and thrashes
when cameras are far apart. The mean-luma ordering check fails, with an unverified cause. Treat the frames as a
credible look, not a reproduction claim.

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

**Whole-city scale and the uid table.** The block is 24 tiles. The repository has 3,532 near tiles and 261 far tiles;
the export estimate is ~38 GB of text (~15 GB as `.usdc`) plus ~7 GB of props, ~29 h of serial conversion, and a
labelled instance per building does not fit Kit's 65,533-uid table. NVIDIA's own city pipeline caps a scene at
100 km². Whole-city coverage needs M4 streaming and a labelling strategy (stage split, merged clutter or a wider table),
neither of which exists.

**Cold start.** A new Kit process can spend minutes compiling PSO/MDL shaders before its first frame: ~7.3 min in S3,
~13 min in M0 with a cold cache, against a documented 5–10 min budget. The process spins at several hundred percent CPU
with 0 % GPU, which is not a hang. Through the launcher one recorded session read `READY in 9:31` (stage open
535.7 s) and reached the first frame 631 s after the command; two earlier runs read `READY in 9:36` and `12:45`, and the
first capture took 3:06 in one session (`docs-vitepress/how-to/run-omniverse-renderer.md`, "Expected timings"). The
`render.loaded` report does not count shader compiles, so it can read 0 before the first capture has paid them. A warm
cache helps, and one Kit process at a time is an operational rule on this machine because concurrent runs distorted the
measurements.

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
the 24-tile block plus the far skyline for the MVP, with districts after acceptance; headless Docker on the host
network as the product path and the desktop window as an artist tool; one GPU and one Omniverse renderer, with
multi-GPU routing deferred; stay on Isaac Sim 4.5 until the MVP is accepted and re-run the spikes before moving; ground
classes from the core by default, with `--renderer-ground-labels` as the opt-out; and the tile export as sufficient,
with no cell, chunk or landmark parity with Unreal.

The live client's release of the recorded `/Sim` playback is an engineering decision in the same spirit: the viewing
stage still plays the recording, but a live capture contains only pool-drawn actors, so a live frame never mixes the
recorded peds24 crowd with the live Rocketbox pool.

Recorded 2026-12-10: **streaming stays out.** Cells, chunks, landmarks and whole-city coverage are not planned; M4 is out
of scope by decision, not open work, and the 24-tile block plus the far ring is the coverage tier. The Python package is
`spatialtwin` (0.3.0) with `valdrada` as a deprecated alias, and the product name stays Valdrada.

## What would change this status

M2 and M3 have landed: all five outputs are served, and the environment, exposure and night emission pass their
checks except the mean-luma ordering. The remaining known failures are the M2 instance-cost target (+124.9 ms true p95
against +30 ms), the M1 vehicle p95 waiver and the M3 mean-luma ordering. A cheaper instance-segmentation source, not a
re-export, is the lever for the cost. A run of the tiled captures on Kit would confirm or refute the 8192² claim, a
measurement of the `--quality` tiers would say what they do, and a replay of a real take would replace the synthetic
one. A held-out second view would turn the `dome_k` fit and the preset ordering from a fitted result into an independent
one, and a moving-camera night run would cover the lamp/beam selection. A re-run of S2's fixed layout would replace the
last extrapolation. A move to Isaac Sim 5.x would need S1, S3 and S4 repeated before any of these numbers can be reused.

The measured figures are collected in [Measurements](/reference/measurements); the code map is in
[Omniverse client modules](/reference/omniverse-client); the design reasons are in
[Why the Omniverse backend is built this way](/explanation/omniverse-design), and the label consequences are in
[Ground truth](/explanation/ground-truth).
