---
title: Omniverse status and open risks
kind: explanation
---

# Omniverse status and open risks

The Omniverse backend is partly built and honestly measured. This page separates what passed, what passed only under a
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
Two figures on this page are extrapolations rather than measurements: the 91–95 % roof-class result for the fixed
layout (composed but not rendered) and the effect of the depth annotator's frame offset on the depth an API consumer
receives. They are flagged where they appear and are not measured results.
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
from `env.night` (4,498 emissive window material slots, 64 street lamps, 12 vehicle beam lights). Rain is parsed and not
drawn. The acceptance run is **33 passed / 0 failed / 3 skipped**; the three skips are the two nested regressions and
the tick-vs-M2 line, run separately as **check_m2.py 30/31** and **check_m1_walkers.py 12/12**. The unguarded edges are
listed in the next section.

M4, streaming, is not built. The stage is one static 24-tile block; a camera outside it sees the far ring and nothing
near. M5, product hardening, is not built: there is no packaged release, no WebRTC viewing path and no CI smoke test.
M6's options — cells and chunks, signal lenses, trains, rain, path-traced RGB, albedo and normal, multi-GPU — are not
built either. Within the drawn content, trains are parsed for state size but not drawn; signal bytes are received but
lenses are not lit; articulated-bus bend, wheel-accurate trains, livery materials, per-slot metal/grime/roughness,
seated walker poses, bags, umbrellas and outfit bits are missing or approximated.

## M3: what passed and what is not guarded

The four presets were measured on one fixed avenue view (three API vehicles, a parked truck, 1280 × 720, AA off):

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

Cost: the preset switch is **p50 133 ms / max 149 ms** (budget 250; the original 100 ms bar fails because Kit resyncs
4,498 changed shader prims), the emission switch 121 / 137 ms, the per-capture lamp/beam update 2.2 / 2.7 ms, and the
meter 1.5 / 2.1 ms (budget 3). The M3 tick is p50 1,006 / p95 1,147 ms with all outputs and the preset-switch ticks
included. The walkers regression with emission on is 12/12 at p50 199.0 / p95 201.0 ms; the earlier emission-off
control was 189.3 / 190.6 ms, so emission costs about 10 ms there.

**Honest not-guarded list.**

- **`dome_k` was fitted on the one check view.** Golden 0.7 and dusk 0.55 are measured scalars, not transferred
  constants. Dusk's meter sits on its −1.5 EV floor, so its key and the day > golden > dusk > night ordering pass by
  construction on that view, not as an independent prediction. A held-out second view would be the next check.
- **No live-motion or multi-camera night coverage.** The M3 check uses dt = 0 and one camera. Lamp/beam selection
  thrashes between cameras more than 10 m apart, and `RESELECT_M` is per layer, not per camera. The walkers regression
  covers its own configuration, not the M3 view.
- **Vehicle lens refresh is still first-draw-only.** The beams are real lights and refresh; the vehicle's own lens
  emissive uses the ATRK `displayColor` path and has no measured refresh after the actor is drawn.
- **The first 10–60 captures after a light or preset change settle through RTX history.** The check always waits 10
  warm + 12 measured captures; there is no `env_settling` flag a script could read.
- **4 warm passes on a cut, not Unreal's 16.** A large exposure error after a cut may not be fully converged on the
  first delivered frame; `exposure_cut` and `exposure_warm_passes` expose it.
- **Replay look overrides are only partly applied in Kit.** `sun` and `film.Expo` work; `fog`, `aerial`, `atmosphere`,
  `skylight_realtime` and the other film keys are logged once and ignored. The host check covers the ordering with a
  stub `carb`; it was not run against a real replay in Kit.
- **Unknown-preset fallback, `--no-env`, manual exposure outside day, pathtrace groups and long-run memory are not
  covered by the M3 check.** The uid/OOM note stands: the walkers configuration failed twice at the first render with
  host swap exhausted and passed afterwards without a code change; the cause is unproven.
- **The uid table is unchanged.** M3 adds 4,498 emissive material switches but no new semantic instances; the 65,533
  ceiling and the `roof_structure` release still govern labelling at scale.
- **Streaming (M4) and AgX are not done.** Streaming is the next milestone. AgX is a decision, not a gap: the owner
  chose ACES for the Omniverse client, so the page's AgX look is not reproduced.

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

**Depth may be one capture late.** The S4 rig's `distance_to_image_plane` returned the previous capture while RGB and
semantic were current, in both write orders and both write paths. The M1 vehicle depth check tolerates it at 0.5 m over
94 % of not-occluded ticks, but the effect on a Python API consumer's depth is not characterised, and a frame-exact
depth test reads depth one step later or uses the semantic plane. This is the most likely source of a subtle
dataset bug.

**Lamps after first draw.** First-draw lamp state is correct. A `displayColor` re-tint of an already drawn prim did not
refresh in S3's trials, and one attempt changed a neighbouring car to an unexplained dark red. Paint avoids the problem
by never reusing a slot across colours; lamps cannot, so a lamp changing state after its actor is drawn has no measured
refresh path. M3 does not close this: the 64 street lamps and 12 beam lights are separate real lights and do refresh,
but the vehicle's own lens emissive still follows `displayColor` and is effectively a spawn-time property. A dataset
that needs a headlamp to switch on while the car is visible has no proven path.

**The environment is fitted on one view.** The preset switch, the dome scalar and the meter's keys were accepted on one
fixed avenue view. Dusk is on its EV floor and the golden/dusk domes carry a scalar fitted to that view, so the
measured ordering is partly a construction. Nothing was measured for a second view, a moving camera, a high camera or
several night cameras; lamp/beam selection is per layer and thrashes when cameras are far apart. Treat the four frames
as a credible look, not a reproduction claim.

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
with 0 % GPU, which is not a hang. A warm cache helps, and one Kit process at a time is an operational rule on this
machine because concurrent runs distorted the measurements.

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

## What would change this status

M2 and M3 have landed: all five outputs are served, and the environment, exposure and night emission pass their
checks. The remaining known failures are the M2 instance-cost target (+124.9 ms true p95 against +30 ms) and the M1
vehicle p95 waiver. A cheaper instance-segmentation source, not a re-export, is the lever for the cost. A frame-exact
depth investigation would either retire or confirm the depth risk. A held-out second view would turn the M3 preset
ordering and `dome_k` from a fitted result into an independent one, and a moving-camera night run would cover the
lamp/beam selection. A re-run of S2's fixed layout would replace the last extrapolation. M4 streaming is the long pole
for a product tier beyond the block, and a move to Isaac Sim 5.x would need S1, S3 and S4 repeated before any of these
numbers can be reused.

The measured figures are collected in [Measurements](/reference/measurements); the code map is in
[Omniverse client modules](/reference/omniverse-client); the design reasons are in
[Why the Omniverse backend is built this way](/explanation/omniverse-design), and the label consequences are in
[Ground truth](/explanation/ground-truth).
