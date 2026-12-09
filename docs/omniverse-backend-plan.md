# Omniverse backend: plan, risks and open questions

This page is the delivery plan for the Omniverse renderer client: the architecture is in [Omniverse backend](omniverse-backend.md),
the existing one-way export in [Valdrada in NVIDIA Omniverse](omniverse.md), and the design source is
[The full proposal](omniverse-proposal.md).
Milestones M0, M1, M2 part 1 and M3 are built: link/RGB, road users, visible instance segmentation, labels, bounding boxes and 3D pose (M2 `check_m2.py` 30/31; amodal semantics still open, off by default), and the four environment presets with per-camera exposure and night emission (M3 `check_m3.py` 33 passed / 0 failed / 3 skipped; `README_M3.md`). Streaming (M4) and later milestones are not built; spikes S1 to S4 have results. Every effort figure is an estimate with the uncertainty stated, and no milestone starts before the
spikes that gate it have a result.

Evidence tags follow the proposal: **[R]** read in this repository, **[M]** measured earlier on the RTX 3090 (24 GB) and
62 GB RAM machine, **[N]** NVIDIA documentation or NVIDIA-staffed threads, **[I]** inference to be confirmed by a spike.

The MVP is the 24-tile Harlem block (512 m tiles, static), vehicles and walkers in it, rgb, depth, semantic, instance and
labels at 1280 x 720 in synchronous mode, day and night presets, headless in Docker, accepted against the Unreal client's
output for the same views.

## Phases and dependencies

```mermaid
flowchart LR
  S1["S1 sync capture"] --> M0["M0 link and RGB<br/>2-3 wk"]
  S2["S2 instancer labels"] --> M0
  S3["S3 pose throughput"] --> M0
  S4["S4 walker skinning"] --> M0
  S5["S5 tile streaming"] --> M0
  S6["S6 per-actor primvars"] --> M0
  S7["S7 night"] --> M0
  M0 --> M1["M1 road users<br/>3-5 wk"]
  M0 --> M2["M2 labels<br/>3-5 wk"]
  M1 --> M3["M3 environment<br/>2-3 wk"]
  M2 --> M3
  M3 --> MVP["MVP = M0-M3<br/>8-13 wk, high uncertainty"]
  MVP --> M4["M4 streaming<br/>4-6 wk + ~1 day compute"]
  M4 --> M5["M5 hardening<br/>2-3 wk"]
  M5 --> M6["M6 options<br/>4-10 wk"]
```

The spikes run first, about 2 engineer-weeks together for one senior engineer, and every one of them can change a later
milestone: S2 gates M2 (labels), S3, S4 and S6 gate M1's actor detail, S7 gates M3 (night), S5 gates M4 (streaming).
M1 and M2 are independent of each other and both feed M3. M6 is a menu, not a committed phase: each option is priced and
accepted per feature.

## Performance target

The plan's tick budget at 1280 x 720, RGB + depth + semantic, synchronous on an RTX 3090 [I]:

| Step | Estimate |
|---|---|
| apply state (300 actors, wheels, walkers) | 5-20 ms in USD Python; 2-5 ms with Fabric |
| render with `rt_subframes` 1-3 (the viewport ran at 50-60 fps [M], about 15 ms a frame) | 30-60 ms |
| annotator readback to numpy (4 planes, about 15 MB) | 5-15 ms |
| conversion, labels, socket | 5-15 ms |
| **total** | **about 50-110 ms (9-20 ticks/s)** |

Baseline to beat: Unreal measured 0.14 to 0.26 s a tick for RGB + depth at 1280 x 720 after a 2.4 s first tick (RTX 6000
Ada, low tier) [R: `docs/ue-client.md`]. Each further sensor group adds its own render there; Omniverse reads all planes
of one RTX frame, which is the client's main advantage [I].

Determinism: labels and depth should be bit-identical between two runs of the same script; RGB will not be (stochastic
sampling and denoisers) [I]. The acceptance states an RGB tolerance (PSNR), not identity.

## Milestones

| Milestone | Content | Acceptance (automated where possible) | Effort (estimate) |
|---|---|---|---|
| **M0** link and RGB | package skeleton, link, hello, load of the static block with `pending` 0, state parsing, one RGB group, headless container on the host network | `spatialtwin.Client(...)` and `world.wait_until_loaded()` return; a spawned vehicle with an RGB camera; 100 `world.tick()` calls return frames; p95 tick <= 250 ms | 2-3 wk [I] |
| **M1** road users | vehicle pools for every kind (reconverted prototypes, wheels, steering, bend, paint, lamps), parked vehicles, walkers per the gait options | an API vehicle on autopilot appears where `actor.get_transform` says (reprojected centre within 5 px); wheels turn; 200 ticks with traffic without a leak in prim count | 3-5 wk [I] |
| **M2** labels | `label_semantics.py` to the class table, the S2 fix, ground per Q7 (a hub change if G2), semantic, depth, instance, labels, amodal | same pose in Omniverse and Unreal: class histogram L1 distance <= 0.10 and road, sidewalk, building, sky, vegetation, car shares within 3 points; depth of a known ground pixel within 2 cm; the spawned vehicle's label row has key `veh:<kind>:api<id>`, bbox IoU >= 0.8 against its projected box; labels bit-identical over two runs | 3-5 wk [I] |
| **M3** environment | four times of day, night emission, exposure modes | the four presets render; auto exposure converges within 10 ticks; night street readable | 2-3 wk [I] · **built** (`README_M3.md`) |
| **MVP = M0-M3** | the block, its road users, all five outputs, day and night, headless | the M0-M3 tests above | **8-13 wk [I], high uncertainty on S2 and S4** |
| **M4** streaming | `tiles` in the hub, payload streaming with hysteresis, whole-city batch conversion (parallel, `.usdc`), far tiles everywhere | drive 5 km across the city at 10 m/s in sync mode with captures every tick: no missing tile in view, RAM stays under 40 GB | 4-6 wk [I] + about 1 day compute |
| **M5** product hardening | headless + WebRTC viewing, packaging, attributions, CI smoke test against a recorded take (`tools/core/replay.mjs` speaks the core side [R]) | a clean machine runs the release; smoke test green | 2-3 wk [I] |
| **M6** options | cells/chunks converter, signal lenses, trains, rain, path-traced RGB, albedo and normal, multi-GPU | per feature | 4-10 wk [I] |

Effort totals do not add across rows: M0-M3 overlap and the MVP range is the proposal's, not a sum. The uncertainty is
concentrated in S2 (can point instancers be segmented at all) and S4 (can 150 walkers be skinned live from Python).

## Spikes

One senior engineer, about 2 weeks together. A spike that misses its pass criterion selects the fallback in the risk
table; it does not silently enter a milestone.

| Spike | What to measure | Pass criterion | Result |
|---|---|---|---|
| **S1** sync capture loop | headless `SimulationApp`, one render product 1280 x 720, rgb + depth + semantic; 300 moving Xforms written per tick; p50/p95 per `rt_subframes` 0-4; frame identity; camera projection against the labels' `K` | p95 <= 150 ms with no lag at a subframe count without visible ghosting; reprojection error <= 0.5 px | **Pass at `aa op` 0, `rt_subframes` 2** (measured: p95 131 ms, no lag for prim and camera-pose writes, reprojection RMS 0.34 px); a second render product costs +400 to +520 ms (fail); the first frame after a camera-relationship switch lags; `tools/usd/omniverse/spikes/s1_report.md` |
| **S2** instancer segmentation | one tile's trees, furniture and roof clutter under the three layouts of the proposal's section 4.2 | at least 95 % of their pixels carry the right class; load time and RAM of the fallback measured | **Pass after one fix** (measured: 99 to 100 % of pixels carry the right class once the roof-equipment prototypes are `def`, not abstract `class`, which RTX never draws; fix applied); `tools/usd/omniverse/spikes/s2_report.md` |
| **S3** pose throughput | 500 vehicles x 5 prims: USD `ChangeBlock` versus USDRT/Fabric | <= 10 ms a tick, poses visible in the same frame | **Partly passed**: batched `XFormPrim` 1.5 ms p50 and a PointInstancer write 1.1 ms p50 with poses in the same frame; Fabric plus PointInstancer combination 4.7 ms p50; plain USD writes far over budget (about 70 us per set); a view plus PointInstancer combination crashed (SIGSEGV); leak check and real-prototype run not completed; `tools/usd/omniverse/spikes/s3_report.md` |
| **S4** walker skinning | 150 Rocketbox `UsdSkel` walkers, joints written per tick (66 joints a body) | <= 15 ms a tick added (writes + render); pose matches the sampled phase | pending |
| **S5** tile streaming | load and unload one tile payload during rendering, `.usda` versus `.usdc` (a crate version USD 22.11 reads), worker-thread pre-open | tile visible and textured <= 5 s; main-thread stall <= 0.5 s | pending |
| **S6** per-actor primvars | paint and lamp masks through primvars on instanceable vehicle prototypes in RTX | colours and emission differ per instance | pending |
| **S7** night | 2,000 lamp lights in the block at 720p | >= 20 fps and acceptable noise at 2 subframes | pending |

## Top risks

| Risk | Evidence | Mitigation | Fallback |
|---|---|---|---|
| Sync capture misses p95 or shows one-frame lag or ghosting | S1 [I] | per-group render products kept and switched off when idle; `rt_subframes` 1-3; `rep.orchestrator.step` waits for rendering [N] | no accepted fallback in sync mode: cut outputs and subframes and record the achieved p95 as the acceptance [I] |
| Point-instanced trees, furniture and roof clutter are not segmented | S2; the repo's mask test did not segment rooftop equipment [M] | label prototype prims in place (not through `instanceable` references), prototypes under the instancer, filter the annotator to type `class` | per-instance `instanceable` Xform references instead of a `PointInstancer`; measure the RAM and load-time cost |
| Per-tick USD writes exceed the tick budget | S3; up to about 2,000 transforms a tick at the 300 m render radius [I] | one `Sdf.ChangeBlock` per tick, wheels as `rotateX`/`rotateY` ops, pools instead of prim churn | write world matrices through USDRT/Fabric (the Fabric Scene Delegate and `IFabricHierarchy`, Kit 106) [N] |
| Live walker skinning is too slow or cannot be driven from Python | S4; Kit users report difficulty driving joints from Python [N] | one `SkelAnimation` per slot, 66-joint clips preloaded, numpy sampling of `phase` | rate-matched playback as Unreal does; then phase-binned pose prototypes (8-16 bins); capsules for labels-only runs |
| A tile payload load stalls the render loop | S5 [R],[I]; `.usda` is 11 MB and parses on the main thread | `Sdf.Layer.FindOrOpen` on a worker thread first, binary `.usdc`, unload only past one ring of hysteresis | the MVP loads all 24 tiles at start; streaming can slip to M4 without blocking the MVP |
| Whole-city RAM or GPU memory limits coverage | the loaded block held about 24 GB with Kit, 4.8-6.4 GiB of GPU memory [M/R] | a ring of at most 5 x 5 tiles per camera; hysteresis before unload; far tiles everywhere | a smaller ring: the High tier's 9 x 9 cell grid (1,152 m) fits a 3 x 3 tile ring |
| Night with about 2,000 lamps is too slow or too noisy | S7 [I] | lamp lights only in the prototypes, headlamp spots for the nearest vehicles | emissive-only night: facade window mask and lamp materials, no per-lamp lights [I] |
| MetaHuman walkers cannot be used for data work | Epic's MetaHuman terms [R: `LICENSING.md`] | draw only Rocketbox `rb27` (MIT); check its props and clips use no `peds24` assets | not a preference: `peds24` bodies must be masked out of data sessions [I] |

## Core changes the plan needs

All four are small and additive; none changes the framing or the existing Unreal client.

1. **`tiles` in `render.load`.** The hub does not send the spec's `tiles` field today [R]; its streamer already knows the
   near ring, so the core can stay the one that decides coverage [R: `streamer.mjs`].
2. **`groundClasses` for any renderer that asks.** Today the pass runs only for `renderer === 'unreal'` [R]; a hello field
   such as `ground_classes: true` would give G2 (parity with Unreal) to Omniverse too [R: `render.mjs` `capture`].
3. **Optional `coverage` in the hello** (the tile keys), so the core can tell a Python user the camera is outside the
   converted block.
4. **Route sensor groups by renderer** for several renderers: `serving()` sends every capture to the one renderer with the
   most matching outputs [R], so a second Omniverse instance (another GPU) would sit idle.

## Who owns the hard parts

| Part | Spikes and milestones | Why it is hard | Owner |
|---|---|---|---|
| Capture loop and synchronous semantics | S1, M0 | render exactly when the state for that frame is in; no lag; projection must match the labels' `K` | senior engineer or a strong model |
| Labelling correctness | S2, M2 | instancer segmentation, instance-id mapping, amodal boxes, the ground decision | senior engineer |
| Walker animation | S4, M1 | live `UsdSkel`, 66 joints from Python, phase-accurate gait | senior engineer |
| Tile streaming | S5, M4 | payload loads without stalls, crate versions, hysteresis | senior engineer |
| Everything else | M1, M2, M3, M5 | prototype reconversion, the class table, environment presets, the container, packaging: mechanical once the four above are settled | any engineer |

## Licensing and data constraints

- **MetaHuman.** The CARLA-converted photoreal walkers (`peds24`, all 25 bodies) fall under Epic's MetaHuman terms: not to
  build or enhance a dataset, nor to train or test models [R: `LICENSING.md`]. The USD export already converted them
  (`BP_Walker_*` in `out/usd/models/peds`). The client draws only the Rocketbox set (`rb27`, MIT) unless told otherwise.
  With `--pedestrians procedural` the core sends no walker variants and the renderer picks bodies by the record's
  `variant` [R: `actor-tracks.md`]. Check that `rb27` props and clips use no `peds24` assets; the clips are 100STYLE,
  CC BY 4.0.
- **Attribution on rendered output.** "© OpenStreetMap contributors" (ODbL produced work), "CARLA Simulator (carla.org),
  CC BY 4.0" where vehicles or walkers appear, 100STYLE (CC BY 4.0), Rocketbox (MIT notice), the two Sketchfab vehicles
  (CC BY 4.0) [R: `LICENSING.md`]. M5 carries this into packaging.
- **NVIDIA.** Isaac Sim 4.5, its Kit SDK and RTX are NVIDIA-licensed; the Isaac Sim 5.x sources are Apache 2.0 but still
  need the NVIDIA-licensed Kit components [N: IsaacSim LICENSE]. Shipping the container or Kit to customers needs a legal
  read of NVIDIA's additional software licence [I].
- **Data.** The cell cache is absent on this machine [R], so the cell and chunk units cannot be served here. The MVP and
  M4 use the tile export (512 m tiles; 3,532 near and 261 far [R]); cells and chunks are M6.

## Questions for the product owner

The default assumption is used until an answer arrives; it is what the plan above prices.

| # | Question | Default assumption | What changes if it is wrong |
|---|---|---|---|
| Q1 | Which sensors and rates matter most: RGB only for visual checks, or every label every tick? | RGB plus all labels per tick | Labels set M2's priority and the subframe count |
| Q2 | Is training or test data a use case? | Dataset generation is possible, so Rocketbox-only walkers and deterministic labels | If not, the walker set widens and determinism relaxes; if yes, Q2 is a hard requirement |
| Q3 | Scale: the Harlem block, a few districts, or the whole city? | The 24-tile Harlem block first | Whole-city coverage is M4 and an about 20 GB asset build |
| Q4 | Headless servers (Docker, no display, WebRTC to watch) or a desktop window? | Headless Docker on the host network | Server use drops Kit-extension option B and needs `network_mode: host` (the core listens on 127.0.0.1) |
| Q5 | One GPU or several, one or several Python clients and cameras per core? | One GPU | Several GPUs need the routing change (core change 4) |
| Q6 | Is Isaac Sim 4.5 fixed (driver 535 constraint [R]), or may we move to 5.x (drivers 580+)? | 4.5 fixed | The design holds for both; APIs and bugs differ |
| Q7 | Ground classes: parity with Unreal (G2, a hub change) or the client's own mesh labels (G1)? | Through the core as for Unreal | G1 removes the hub change but loses gutter, bus lane, bike lane, plaza, footpath and detectable warning, which the tile soups do not split |
| Q8 | Must Omniverse match Unreal's look and content (cells, landmarks), or is it a separate product tier? | The tile export is enough for this tier | Full parity pulls the cell cache, a glTF-to-USD converter and M4 into the MVP |

## What was not verified

- Nothing was run in Kit for the proposal: the running container was left alone. Every Omniverse performance number on this
  page is an estimate except the measured facts tagged [M].
- NVIDIA's Replicator reference pages were not reachable (HTTP 403/404 to the reader). Annotator names and behaviours come
  from search extracts of NVIDIA's docs, an NVIDIA staff forum answer, the IsaacSim tracker and the repo's own mask test.
  Exact 4.5 signatures (`rep.orchestrator.step` arguments, `instance_id_segmentation` info keys, the depth background
  value) must be checked in S1.
- Whether `.usdc` crate versions, USDRT/Fabric writes, live `UsdSkel` skinning, primvar-driven preview materials and many
  lights behave in Kit 106.5 as assumed: S3-S7.
- The hub's actor region in practice (actors per tick) and the cell cache content were not measured; the cell cache does
  not exist on this machine.
- NVIDIA's licence terms for redistribution were not reviewed.
- Spike results S1 to S3 are recorded in the spike table above (measured on one RTX 3090, headless Kit 106.5 in Docker); S4 to S7 are `pending`. The spike reports are under `tools/usd/omniverse/spikes/`.
