# Omniverse ↔ Unreal Engine 5 renderer parity (2026-12-06)

A feature-by-feature comparison of the two renderer clients of `valdrada.render/0`, written from the Python API user's
point of view: what a script using `sensor.camera.*`, `world.get_semantic_classes()`, `world.wait_until_loaded()` and
`world.set_weather()` observes. The reference client is the Unreal plugin
`ue_client/ValdradaUE/Plugins/ValdradaRender/Source/ValdradaRender` (release line 0.7, docs `docs/ue-client.md`); the
candidate is `tools/usd/omniverse/valdrada_omni` (M0/M1/M2 part 1, docs `README_M0.md`, `README_M1.md`,
`README_M1_walkers.md`, `README_M2.md`; checks `check_m1.py`, `check_step0.py`, `check_m2.py`;
`docs-vitepress/explanation/omniverse-status-and-risks.md`). The core hub (`core/api/render.mjs`) is the same for both
and is cited only where its routing or defaults make a difference.

Revision 2026-12-06b: corrected rows 6, 15, 20–21, 24, 26–27, 32, 40–42 and 52; added rows 64–72 for UE capabilities
the first matrix omitted; replaced the package file lists, dependencies and effort arithmetic; replaced the order of
work; added the reference-free test set (§11) and the owner decisions (§14). Nothing here was run against Unreal; every
change was checked against the cited source.

Revision 2026-12-06c (M2 part 1, commits `4fedf25` and `b97536e`): the Omniverse hello now serves `rgb`, `semantic`,
`instance`, `depth` and `labels` from one render product; instance, labels, visible boxes and 3D pose are delivered
(rows 1, 9, 31, 33–36, 39, 64, 70 and the P1 status). `amodal` is `false` by default; the measured numbers are
`README_M2.md` (`check_m2.py` 30/31, +124.9 ms true p95 instance cost, 0.8 ms fast readout) and `check_step0.py` (depth is the
tick's own capture).

Revision 2026-12-07d (M3 environment, `README_M3.md`): the Omniverse client applies the four presets from Unreal's sun
table, one dome per preset, the moon, ACES, per-camera auto/manual exposure and night emission (4,498 window material
slots, 64 street lamps, 12 vehicle beams). Rows 10, 38, 42–44, 46 and 67 move from **MISSING** to **PARTIAL**; rows 6 and 64 keep **PARTIAL**
with the M3 evidence added; rain stays **PARITY** as a shared gap, and the two new facts are that `dome_k` was fitted on one view and that fog,
aerial, atmosphere and the non-`Expo` film keys are logged and ignored. The evidence is `check_m3.py` **33 passed / 0
failed / 3 skipped**, `check_env_host.py` **24/24**, and the regression runs `check_m2.py` 30/31 and
`check_m1_walkers.py` 12/12. Rows are still not compared against a running Unreal; only the Omniverse side was measured.

Status vocabulary:

| status | meaning |
|---|---|
| **PARITY** | the API user sees the same behaviour (or the same documented absence) from both clients |
| **PARTIAL** | the feature exists on both sides but differs in a way the user can observe |
| **MISSING** | the Omniverse client does not serve it |
| **DIFFERENT-BY-DESIGN** | a deliberate, documented difference (headless, licensing, ground ownership, coverage tier) |
| **UNKNOWN** | the repository has no evidence either way |

Effort is engineering effort to close the gap **on the Omniverse side**, not to change Unreal: **S** ≤ 3 engineer-days,
**M** 4–10, **L** 11–30. Milestones are section 8.2 of `docs/specs/omniverse-renderer-proposal.md`: M2 labels, M3
environment, M4 streaming, M5 hardening, M6 options.

Paths are abbreviated in the tables:

- `UEClient.cpp` = `ue_client/ValdradaUE/Plugins/ValdradaRender/Source/ValdradaRender/Private/ValdradaClient.cpp`
- `UECapture.cpp` = `.../Private/ValdradaCapture.cpp`; `UEActors.cpp`, `UEStreaming.cpp`, `UECrowd.cpp`, `UELink.cpp`
- `OV/capture.py` = `tools/usd/omniverse/valdrada_omni/capture.py`, and likewise `scene.py`, `kit_host.py`,
  `pools.py`, `walkers.py` → `walker_pool.py`, `writers.py`, `actors.py`, `client.py`, `protocol.py`, `link.py`
- `core/render.mjs` = `core/api/render.mjs`

---

## 1. Handshake and declarations

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 1 | `render.hello` `outputs` | `rgb`, `depth` always; `semantic` if the material loaded; `instance` + `labels` if the id material loaded (`UEClient.cpp:213-217`) | fixed `rgb`, `semantic`, `instance`, `depth`, `labels`; the Kit host passes `outputs=list(SERVED)` (`OV/capture.py:30`; `OV/kit_host.py:48,526`) and all five come from one render product (`README_M2.md`) | **PARITY** | Every documented camera group is served; a hypothetical unserved output still fails visibly with `needs_renderer` (`World.tick`, wheel 0.2.0). `amodal` is declared separately (row 4) | — | M2 |
| 2 | `max_size` | declares `3840 × 2160` (`UEClient.cpp:218-219`) but accepts captures up to `8192 × 8192` (`UECapture.cpp:28-29`) | declares `3840 × 2160` (`OV/protocol.py:38,134-135`) and **enforces** it: a larger capture raises with an error (`OV/capture.py:118-119`) | **PARTIAL** | A non-RGB sensor asking for > 4K works on UE and errors on Omniverse. RGB is forced to the server's `--res` on both paths (`bridge.js:356`), so the 8192 ceiling is only reachable by depth/semantic/instance | S | M2 |
| 3 | `tier` / quality | `--quality low / medium / high / cinematic` applies `Data/tiers.json` console variables (`UEClient.cpp:77-78,129-176`) | hello always says `high` (`OV/client.py:111,119`); no CLI tier in `kit_host.py:331-368`; the core's load manager is unused by the static stage | **PARTIAL** | `--quality` has a visible effect only on UE; the hello's tier also selects the core's streaming parameters (row 72), so an Omniverse client always asks for the `high` load set | M | M6 |
| 4 | `amodal` declaration | `true` only when the id material exists (`UEClient.cpp:221`) | `false` by default (`render.hello` in `README_M2.md`; `OV/kit_host.py:526-527`); `true` only with `--amodal-cuboid`, which adds projected-cuboid fields (`OV/labels.py:482-559`) | **PARTIAL** | A default Omniverse host accepts an `amodal` request but emits no `amodal_bbox`/`occlusion` (documented default); the opt-in is a geometric approximation, not UE's scene-hidden second pass. The exact semantics remain owner decision 3 | M | M2 |
| 5 | `ground_classes` | field not sent; the core's default for `renderer: "unreal"` is fill (`core/render.mjs:53-62`) | field absent by default, so the core fills for `renderer: "omniverse"` too (`core/render.mjs:53-62`); opt-out sends `"renderer"` (`OV/scene.py:327-345`) | **PARTIAL** | Ground classes are comparable by default; only Omniverse can hand ground labelling back | — | — |
| 6 | hello answer tables | consumes classes, `vehicle_kinds`, `train_kinds`, env, view and load (`UEClient.cpp:250-296`) | consumes `classes` for the label block and `vehicle_kinds`/`walker_variants` for sizes (`OV/kit_host.py:103-105`; `OV/client.py:245-268`); parses env/view/load into `HelloResult` (`OV/protocol.py:326-347`) and since M3 applies the hello's `env` through `EnvApplier.apply` before the first draw (`OV/env.py`); `train_kinds` unused | **PARTIAL** | Kinds, variants, the label class table and the initial environment now come from the hello; the view and trains are still ignored | S | M2 |

## 2. Messages and lifecycle

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 7 | `render.load` | resolves cells, `cells_missing`, chunks, fading, landmarks to block levels, cell tables and far packages; streams in/out with a city manifest (`UEStreaming.cpp:101-289`) | logs the set and answers `pending: 0`; the 24-tile stage is already open (`OV/kit_host.py:98-104`) | **PARTIAL** | Omniverse never loads new geography; a camera that moves sees the same block (rows 56–57) | L | M4 |
| 8 | `render.state` | decodes adds/removes, env, view and the ATRK block; draws vehicles, walkers, trains (`UEActors.cpp:306-475`); train cars are drawn without a class or id copy (`UEActors.cpp:430-454`) | decodes adds/removes, signals, env, view and the block (`OV/actors.py:284-403`); draws vehicles and walkers, not trains/signals (`OV/pools.py:381`; `OV/walker_pool.py:411`) | **PARITY** (state) | Road-user poses, ids and kinds arrive identically; what is drawn differs (rows 24–25) | — | — |
| 9 | `render.capture` | accepts `rgb`, `depth`, `semantic`, `instance`, `labels`, and unofficial `albedo`/`normal` (`UECapture.cpp:50-56`) | accepts all five documented outputs (`rgb`, `semantic`, `instance`, `depth`, `labels`); only an unknown output rejects the whole capture (`OV/capture.py:30,493-497`). Albedo/normal are absent (row 37) | **PARITY** | Every documented API camera is served, separately or in a mixed group; only UE's unannounced denoiser guides have no counterpart | — | M2 |
| 10 | `env` application | four time-of-day presets, sun, night MPC, fog, atmosphere, aerial, film, skylight (`UEClient.cpp:391-547`) | applied from the hello and every state (`OV/env.py`): preset sun/dome/base EV, `night` emission hook, replay `sun` and `film.Expo`; `fog`/`aerial`/`atmosphere`/`skylight_realtime` and non-`Expo` film keys are logged once and ignored (`OV/env.py:412-445`); `rain` parsed, not drawn | **PARTIAL** | `world.set_weather(time_of_day=...)` now changes the Omniverse image and the capture's exposure fields. A replay's full look is not reproducible (only `sun`/`film.Expo`), and rain stays undrawn | M | M3 |
| 11 | `view` application | moves the server-window camera (`UEClient.cpp:435-446`) | ignored (no window; no reference in the client) | **DIFFERENT-BY-DESIGN** | No API-visible effect; the view is not a sensor | — | — |
| 12 | `render.loaded` / pending | counts pending levels, cell tables, PSOs and shader jobs; reports real `pending` and `resident {levels, cells, levels_pending, cells_pending, compiling}` (`UEStreaming.cpp:354-407`) | reports `pending: 0` and `resident {tiles: "static scene.usda", cells, chunks}` (`OV/kit_host.py:98-104`; `OV/client.py:280-292`) | **PARTIAL** | `world.wait_until_loaded()` returns truthfully but never reflects texture, PSO or MDL compilation in Omniverse | M | M4 |
| 13 | Async and sync modes | no mode branch; draws the latest state and answers each capture | same (`OV/client.py:180-202,300-340`) | **PARITY** | Both behave the same under `world.apply_settings(synchronous_mode=...)` | — | — |
| 14 | Capture timeout / exit | no client-side timeout; core enforces 180 s (`core/render.mjs:24`); pending captures answered `renderer_exiting` on exit (`UELink.cpp:238-268`) | same core timeout; `renderer_exiting` from `link.cancel_pending` (`OV/link.py:270-280`) | **PARITY** | Same failure code and no silent hang on shutdown | — | — |
| 15 | Error codes | `bad_request` for a capture without a camera, `unsupported_output`, `internal`, `renderer_exiting` (`UECapture.cpp:36,54,402-420`) | no `bad_request`: a missing camera block defaults to the origin and renders (`OV/capture.py:191-196`); a malformed camera raises `ValueError`, which the client reports as `internal` (`OV/client.py:302-310`); `unsupported_output`, `internal`, `renderer_exiting` | **PARTIAL** | A malformed capture reports a different code on Omniverse, and a capture with no camera silently renders from the origin instead of failing | S | M2 |
| 66 | `render.loaded` resident detail | levels, cells, levels_pending, cells_pending, compiling (`UEStreaming.cpp:395-401`) | `tiles`, `cells`, `chunks` only, all from the static stage (`OV/kit_host.py:98-104`) | **PARTIAL** | A loader cannot tell whether a load is texture-bound, layer-bound or shader-bound; P3's acceptance cannot be measured until this block is real | S | M4 |

## 3. Actors

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 16 | Vehicle bodies, all fleet kinds | instanced meshes per kind from `/Game/Client/Fleet`, box fallback per kind, every hello kind registered (`UEActors.cpp:157-278,375-384`) | USD prototypes under `out/usd/vehicles`; a kind without a prototype is skipped, not boxed (`OV/pools.py:239-260,391-394`) | **PARTIAL** | A kind with a missing prototype is invisible on Omniverse, a box on UE | S | M6 |
| 17 | Wheel spin | each wheel its own instanced mesh, rotated by the record's `spin` (`UEActors.cpp:348-372`) | per-wheel Fabric/USD transform, `spin` written as an absolute angle (`OV/pools.py:560-599`; `OV/writers.py:315-360`) | **PARITY** | Wheels turn in both; measured host evidence `README_M1.md:240-260` | — | — |
| 18 | Steering | front pair steered by `steer` (`UEActors.cpp:348-372`) | front pair `W_FL`/`W_FR` steered, rotateY then rotateX (`OV/writers.py:340-360`) | **PARITY** | Same front-wheel steering, same radian convention | — | — |
| 19 | Articulated bus `bend` | record field is parsed but never used; buses are rigid (no `bend` reference in the plugin) | documented as not drawn; prototypes merge body, bellows and rear (`OV/pools.py:25-28`) | **PARITY** (shared gap) | Articulated buses bend in neither renderer; API path planning may assume they do. Shared gap: not parity work (row 25 note; §8 rank 12) | M | M6 |
| 20 | Lamps: head, tail, brake, blinkers | lamp byte in the instance custom data; `M_client_lamp` lights the per-vertex role; blinkers flash on material time (`UEActors.cpp:93-94,243-252`) | lamp mask written per slot; blinkers/sirens flash on the state clock (`OV/pools.py:690-705`; `OV/writers.py:368-380`) | **PARTIAL** | On Omniverse a lamp **change after the prim's first draw has no measured refresh path**; lamp state is effectively spawn-time (`docs-vitepress/explanation/omniverse-status-and-risks.md:141-144`). With lamps frozen, blinkers and brake lamps can keep their first state for the actor's life | M | M6 |
| 21 | Sirens | siren bit in the lamp byte, red/blue on the material clock | siren bit expanded to red/blue phase bits at 2.3 Hz (`OV/pools.py:690-705`) | **PARTIAL** | Same phase logic, but the same first-draw freeze: a siren that starts after the car is drawn may never flash. The earlier "same visual intent" overstates it | M | M6 |
| 22 | Per-actor paint / livery | kind models only; the add record's `col`/`metal`/`grime`/`rough` are not applied (no `col` handling in `UEActors.cpp`) | constant `displayColor` from `col`, paint buckets avoid stale reuse; `metal`/`grime`/`rough` stored but not rendered; livery kinds painted white (`OV/pools.py:14-18,143-149,395-421`) | **DIFFERENT-BY-DESIGN** (Omni ahead) | Omniverse vehicles vary per actor; UE shows each kind's baked paint. Neither renders metal/grime/rough | S | M6 |
| 23 | Parked vehicles | add record carries the pose; instanced like moving cars (`UEActors.cpp:403-412`) | add record pose, same pool (`OV/pools.py:376-425`) | **PARITY** | Same parked cars, same ids | — | — |
| 24 | Trains | modelled cars per `train_kinds`; rigid, no doors/signs; box fallback (`UEActors.cpp:280-303,430-454`); the drawn cars get **no class and no id copy** (`UEActors.cpp:448-449,482-483`; header `:5-6` says "train cars boxes") | parsed for block size (`OV/actors.py:151-174`) but **not drawn**; `VehiclePool` skips train records (`OV/pools.py:381`), `WalkerPool` too (`OV/walker_pool.py:411`) | **MISSING** | No train pixels or labels on Omniverse; a camera on the elevated line sees empty track. Closing it is class 0, no label rows, same as UE — not a new train class | M | M6 |
| 25 | Signal heads / lenses | signal bytes are read only to skip them; lenses are not lit (`UEActors.cpp:430`) | bytes decoded and `signal_states()` exposed (`OV/actors.py:69-77,149-150`) but no prim is driven | **PARITY** (shared gap) | Traffic lights show the static export state in both; the runtime cycle is invisible. Shared gap: out of P4 (§8 rank 12) | S | M6 |
| 26 | Pedestrian bodies | default `--pedestrians photoreal` is the peds24 crowd (`Tools/make_crowd.py:10-23`; `docs/ue-client.md:102`); those bodies carry MetaHuman-derived terms that forbid dataset use (`LICENSING.md:19,45-63`; status doc `:173-175`); `--pedestrians procedural` is the alternative | Rocketbox rb27 bodies, one per variant, substitution rules (`OV/walker_pool.py:1-50,160-320`); no peds24 body is drawn | **DIFFERENT-BY-DESIGN** | The fair parity target is UE `--pedestrians procedural` vs Rocketbox, not UE's default photoreal crowd. Matching the default is legally impossible, and UE's own default datasets are suspect (owner decision 2) | — | — |
| 27 | Walker animation | clip chosen by amp/speed, own clip clock, phase seed; rate matched to speed; a run clip above 2.6 m/s where the body has one; target heights by gender/child (`UECrowd.cpp:133-219`) | 66-joint clip sampled per tick, own clip clock seeded by `phase`, amp blends to idle (`OV/walker_pool.py:35-45,571-650`); walk and idle only; the record's `sy` scales the body | **PARTIAL** | Gait timing is close but not identical; feet may slide differently; Omniverse has no run clip and no gender/child target-height rule; measured pass of the walker Kit check | M | M6 |
| 28 | Walker outfit, bags, umbrellas, seated pose | outfit/bag bits not drawn; seated `pose` byte ignored (`UECrowd.cpp:133-219`) | same: clip/scale only, no props or seated pose (`OV/walker_pool.py:571-650`) | **PARITY** (shared gap) | API walkers with backpacks/phones/umbrellas look unencumbered in both. Shared gap: out of P4 | S | M6 |
| 29 | Street props and furniture | static props come with the streamed block/far levels; no dynamic props in `render.state` | static props are USD point instancers in the tiles; no dynamic props | **PARITY** (static only) | Furniture is static in both; no moving props exist in the protocol | — | — |
| 68 | Fleet glass material | model glass slots replaced by `M_client_glass` (opaque, dark, glossy), because the model glass showed cabins through the roofs (`UEClient.cpp:101`; `UEActors.cpp:229-236`) | the exported prototype's own glass/`Detail` meshes are drawn (`OV/writers.py:403`); no glass override exists | **PARTIAL** | Omniverse can show a cabin through a roof where UE draws opaque glass; a dataset's vehicle appearance differs at windows | S | M6 |
| 69 | Capsule walkers that still get labels | `--pedestrians procedural` with no crowd table draws capsules, labelled class 23 and given id copies (`UEClient.cpp:103`; `UEActors.cpp:470-479`) | a walker whose body layer is missing is skipped entirely (`OV/walker_pool.py:168-170`); no capsule fallback | **MISSING** | A missing Rocketbox layer makes the walker invisible on Omniverse; UE still shows and labels a capsule | S | M6 |
| 70 | Label-row details | label ids are session-sequential and stable per key (`UEActors.cpp:116-119,363-368`); walker rows are `0.55 × 1.75 × 0.4 m` (`UEActors.cpp:424-425`); parked vehicles carry `moving=false` (`UEActors.cpp:408-409`); wheel prims carry the vehicle's code (`UEActors.cpp:348-359`); non-API keys are `veh:<kind>:<id>` and `ped:<id>` | same conventions: sequential label per key, walker dims fixed, parked `moving=false`, sub-parts (wheels, skeleton) resolve to the actor root, API keys `veh:<kind>:api<id>` / `ped:api<id>` (`OV/labels.py:411-505`; `README_M2.md` "Label ids and keys"); row class/area/bbox checks and pose 6/6 in `check_m2.py` | **PARITY** | Label rows match UE's keys, boxes and `moving` flags; a dataset keyed by `actor_id`/`key` reads the same fields on both backends | — | M2 |

## 4. Outputs

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 30 | `rgb` / `rgba8` | final-colour LDR capture through Lumen + film look (`UECapture.cpp:117-145,295-330`) | Replicator `rgb`, alpha forced 255 (`OV/capture.py:285-291,304`) | **PARTIAL** | Both return W×H×4; the images are different renderers (Lumen vs RTX) and cannot be pixel-compared without a UE reference | M (look) | M3 |
| 31 | `depth` / `depth_f32` | `SCS_SceneDepth`, metres along the view axis, `depth_max = min(far, 1000 m)` (`UECapture.cpp:263-285`; `ValdradaClient.h:51`) | `distance_to_image_plane`, non-finite/≥far → `depth_max = far` (20000 by default) (`OV/capture.py:292-307,313`); `check_step0.py` proves the API path's depth is the tick's own capture (teleport test, subframes 1 and 2), not one capture late | **PARTIAL** | Depth and semantic agree on moving actors (same-frame proven); values differ beyond 1000 m, so sky share and far-horizon fill extent still differ from UE | M | M2 |
| 32 | `semantic` / `class_u8` | stencil per component through `M_client_semantic`; class 0 **and depth ≥ 0.999 × depth_max** → 1 sky; ground filled by the core (`UECapture.cpp:361-379`; `core/render.mjs:53-62`) | Replicator semantic ids → label name → class id; `BACKGROUND` → 1 sky, then `BACKGROUND` over geometry → 0 (`OV/capture.py:220-244`) | **PARTIAL** | Not the same sky rule: UE's sky is depth-based at `min(far, 1000)`, Omniverse's is label-based at `far` (20000). Class 0/background pixels over geometry are handled differently, so sky share and class histograms differ. Omniverse also loses `roof_structure` (uid budget) and keeps curb/paint that UE leaves to the fill (row 55) | M | M2 |
| 33 | `instance` / `instance_rgba8` | per-road-user id copies, visible code per pixel, depth-tested (`UECapture.cpp:174-198,468-520`) | `instance_id_segmentation_fast` on the same render product, read from Replicator's raw uint32 plane through the annotator cache (0.8 ms p50; 364.7 ms via `get_data()`); visible uid → nearest actor root → session label, encoded `code = label × 3,635,641 mod 2^24`, static scenery code 0 (`OV/capture.py:145-158,308-346`; `OV/labels.py:411-528`; `README_M2.md`) | **PARITY** | Object-level datasets can be generated: plane code round-trip 9/9, static class-only 99.94 %, determinism 99.9986 %. The plane is the visible z-buffer result, but there is one product and no UE-style id-copy pass | — | M2 |
| 34 | `labels`: visible boxes, area, truncated, key | visible box/area, `min_pixels`, largest first, key `veh:<kind>:api<id>` / `ped:api<id>` (`UECapture.cpp:522-570`); block also carries `camera`, `classes`, `instance_encoding` and `counts.unlabeled_id_px` (`UECapture.cpp:575-617`) | emitted from the same plane: full `camera`, `classes`, `instance_encoding`, `counts`, rows with `id, code, class_id, class, key, bbox, area, truncated`; `min_pixels` and largest-first (`OV/labels.py:455-530`); `bounding_boxes.py` and `segmentation.py` run unmodified (`README_M2.md`) | **PARTIAL** | `sensor.camera.bounding_boxes` and the label tutorials work; `check_m2.py` passed 30/31 (only the cost target fails). `counts.unlabeled_id_px` has a different meaning (only unmapped uids; static scenery is code 0 and not counted, README_M2 deviation 3), and amodal fields are absent unless opted in (row 35) | — | M2 |
| 35 | Amodal box, area, occlusion | the instance capture draws the road users' copies **with the scene hidden**; a copy's own pixels among road users are the amodal box, so road users still occlude each other (`UECapture.cpp:174-198,466-468,544-555`) | off by default (`hello "amodal": false`; no amodal fields). `kit_host.py --amodal-cuboid` opts into a **projected-cuboid** approximation — pool pose plus kind/body box, not a second occluder-free pass (`OV/labels.py:482-559`; `README_M2.md` "Amodal") | **PARTIAL** | No amodal/occlusion data by default. The opt-in can over- or under-estimate and is not UE semantics (road users still occlude in UE; this ignores actual occluders). The exact semantics remain owner decision 3 | M | M2 |
| 36 | 3D pose in label rows | `pose {pos, yaw, dims, speed_mps, moving, kind}` in the renderer frame (`UECapture.cpp:557-570`) | same fields from the pool pose and the hello kind's size; walker dims `0.55 × 1.75 × 0.4 m`, parked `moving=false` (`OV/labels.py:494-505`); `check_m2.py` pose matched the API transform 6/6 | **PARITY** | Projection and tracking checks have 3D rows; no interpolation or second pose source is needed | — | M2 |
| 37 | `albedo`, `normal` guides | served although not announced: base colour and world normals encoded `0.5+0.5n` (`UECapture.cpp:160-173,330-360`) | not served | **MISSING** | The external-denoise workflow (`oidn_worker.py`) is UE-only | S | M6 |
| 38 | Exposure: auto/manual/EV | per-camera film MID, metered median luma toward the time-of-day key, clamps, compensation (`UECapture.cpp:69-76,432-462`) | `ExposureController` ports the meter per capture group from the previous RGB readback; manual keeps `base_ev + compensation`; Kit 106.5 lacks `OmniRtxCameraExposureAPI_1`, so the global `/rtx/post/tonemap/exposureTime` is written before each step and captures serialise through one camera (`OV/env.py:495-625`; `README_M3.md` §2.2). Deviations: gain 1.0 + ±0.1 EV dead-band (Unreal 1.65), 4 warm passes on a cut (Unreal 16) | **PARTIAL** | `exposure_mode`/`exposure_compensation` now work and `exposure_ev`/`exposure_camera_ev` are reported. A second simultaneous group would contend for the one global value; a large cut error may not be fully converged on the first delivered frame | M | M3 |
| 39 | Sensor groups and camera switches | camera cache keyed by sensors + size + mode, own temporal history; a cut pre-renders 16 frames (`UECapture.cpp:57-89,91-210`) | one cached product per size, recreated (with a warm-up) when size changes; no per-group history (`OV/capture.py:94-120,260-267`); the five served outputs share that product, so a mixed `rgb + instance + labels` group now works without a second product | **PARTIAL** | Several groups per tick work but pay serial renders; a second full-rate product still costs +396–522 ms (S1). The old mixed-group `needs_renderer` no longer occurs for documented cameras | L | M2 |
| 40 | Render modes: Lumen vs path trace, `spp`, denoise | `mode:"pathtrace"`, `spp` 1–4096, denoiser, warm/burst; 3 bounces (`UECapture.cpp:61-67,83-84,129-137,212-256`) | `mode`/`spp` parsed and ignored (`OV/protocol.py:93-94,321`); RGB is raster only | **MISSING** | `render_mode="pathtrace"` gives a path-traced frame on UE and the raster frame on Omniverse (when the API actually forwards it; see row 63). Kit's RTX PathTracing mode is built in but unused here, so this is M with a spike, not L [INFERENCE] | M | M6 |
| 41 | Large capture sizes | clamps 1..8192 and renders (`UECapture.cpp:28-29`) | enforces the declared `max_size` and errors above it (`OV/capture.py:118-119`) | **PARTIAL** | See row 2; 4K+ dataset captures for non-RGB sensors are UE-only today. RGB is forced to the server's `--res` on both (`bridge.js:356`) | S | M2 |
| 64 | `timing` block keys | `depth_ms`, `exposure_ev`, `render_ms`, `readback_ms`, `convert_ms`, `renders`, `rgb_ms`, `semantic_ms`, `albedo_ms`, `normal_ms`, `instance_ms`, `instance_px`, `instance_unknown_px`, `total_ms` (`UECapture.cpp:262-321,397,575-620`) | `step_ms`, `read_ms`, `read_ms_by`, `convert_ms`, `subframes`, `first`, `fov_y_deg`, `aspect`, `focal_mm`, `near`, `far`, `instance_ms`, `labels_ms`, `instance_px`, `instance_unknown_px`, plus the M3 exposure fields `exposure_ev`, `exposure_camera_ev`, `exposure_preset`, `exposure_mode`, `exposure_compensation`, `exposure_median`, `exposure_meter_ms`, `exposure_samples`, `exposure_next_ev`, `exposure_path`, `exposure_cut`, `exposure_warm_passes` (`OV/capture.py`; `OV/env.py`); no `renders`, no `total_ms`, no `depth_ms` | **PARTIAL** | Label work is separable, the read split per plane is present and the exposure state is readable. Dashboards still cannot read a render count or a total; `exposure_ev` here excludes the preset base, as in Unreal | S | M2 |
| 65 | `warm`, `burst`, `denoise` | request fields; a cut (> 3 m or > 10°) renders 16 warm frames, otherwise 1 (`UECapture.cpp:77-87`; `ValdradaClient.h:48-49`); `burst` renders them in one tick; the path tracer warms `spp-1` and denoises the last (`UECapture.cpp:83-89,212-256`) | fixed `rt_subframes=2` per capture and one throw-away step on a new product (`OV/capture.py:123-140,200-215`); request fields are not parsed (`OV/protocol.py:300-320`); M3 adds up to 4 internal step+read+meter passes on an exposure cut (`OV/env.py:555-571`) | **PARTIAL** | A cut warms the exposure meter, but not the render's 16-frame temporal history, and a replay still cannot ask for a burst or a denoise decision | S | M2 |

## 5. Environment

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 42 | Time of day / sun | four presets with elevation/azimuth/key/exposure; repositioned sun and moon (`UEClient.cpp:42-55,391-433`) | four rows in `env.PRESETS` (Unreal's table, Kit lux via `SUN_SCALE=136`); `/Sun` repositioned, hidden below −1° with a 5.44-lux moon opposite; per-preset dome texture/intensity (`OV/env.py`; `README_M3.md` §1.2). `dome_k` golden 0.7 / dusk 0.55 was fitted on the one check view | **PARTIAL** | Day/golden/dusk/night now change the image. The fitted dome scalar and the fact that dusk sits on its −1.5 EV floor mean the ordering is partly constructed, not an independent prediction | M | M3 |
| 43 | Sky, atmosphere, clouds | `SkyAtmosphere`, volumetric cloud actor, captured sky light, aerial perspective (`UEClient.cpp:298-347`) | four clamped EXR domes built by `sky_presets.py` (day, golden, dusk, synthetic night glow) with azimuth sidecars; ACES, AO on, fog off (`OV/env.py`; `README_M3.md` §1.3) | **PARTIAL** | Each preset now has its own sky and the dome rotates to the preset azimuth. There is no atmosphere model, no dynamic cloud actor, no cloud shadows and no aerial perspective | M | M3 |
| 44 | Night emission and lamps | `MPC_r1c.Night` drives lit windows, lamp heads and headlamps (`UEClient.cpp:424-429`; `docs/ue-client.md:156`) | `NightLayer` appends `out/usd/night/block_night.usda` (4,498 emissive material slots), switches 23 lamp-lens materials, and drives 64 `SphereLight` street lamps and 12 28° `DiskLight` beams from `env.night` (`OV/night.py`; `README_M3.md` §2b). Gains are Kit calibrations (`LAMP_GAIN=500`, `BEAM_GAIN=2000`, `WINDOW_GAIN=0.4`) | **PARTIAL** | Night runs now have lit windows, real street lights and headlamps. The beams are a uniform cone, not the browser's photometric low beam; the vehicle lens refresh after first draw is unmeasured; the lamp/beam pick is per layer and thrashes between far cameras | L | M3 |
| 45 | Rain | not drawn (docs `ue-client.md:157`) | not drawn | **PARITY** (shared gap) | `rain` changes nothing in either renderer | — | — |
| 46 | Fog / atmosphere from a replayed take | `env.fog`, `env.atmosphere`, `env.aerial`, `env.film`, `env.sun` applied (`UEClient.cpp:448-547`) | `env.sun` (×136 to Kit lux, direction kept when omitted) and `film.Expo` (`base_ev=log2(Expo)`) are applied; `fog`, `aerial`, `atmosphere`, `skylight_realtime` and the other film keys are logged once and ignored (`OV/env.py:412-445`; `check_env_host.py` 24/24 host-side) | **PARTIAL** | A replay's sun and base exposure survive on Omniverse; its fog, aerial perspective, atmosphere and film grade do not. The host check was not run against a real replay in Kit | M | M3 |
| 47 | `env.clock` (water, fountains, boats) | no clock evaluation in the plugin | no clock evaluation | **PARITY** (shared gap) | Static water/boats in both; the protocol says the renderer evaluates them | L | M6 |
| 67 | Env extras: real-time skylight, moon, clouds with shadows, Lumen quality | `skylight_realtime`, a moon directional light, volumetric clouds with `bCastCloudShadows`, and Lumen final-gather/scene/reflection quality overrides (`UEClient.cpp:304-336,366-380,512-519`) | a 5.44-lux shadowless moon when the sun is hidden (`OV/env.py`); four domes; no volumetric clouds, no cloud shadows, no real-time skylight capture, no Lumen settings (RTX raster) | **PARTIAL** | The moon and the four skies now exist. `skylight_realtime` and the cloud/Lumen knobs still have no Omniverse equivalent | M | M3 |

## 6. World content and coverage

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 48 | Terrain and ground meshes | near cell tables + far `GB_` ground packages, classes by mesh/package (`UEStreaming.cpp:154-289`) | 24 static USD tiles with Terrain/Asphalt/Sidewalk/Grass, far ring (`OV/scene.py:1-22`; scene layout doc) | **PARTIAL** | Same kinds of surface inside the block; different coverage outside | M | M4 |
| 49 | Buildings and streets | streamed 1 km block levels + cell tables, far shells, classes per component (`UEStreaming.cpp:1-20,101-289`) | static USD tiles, labelled prims (`scene layout doc`) | **PARTIAL** | Same visual content for the Harlem block; no new blocks as the camera moves | M | M4 |
| 50 | Trees / vegetation | streamed with the block/far levels; class 17 from mesh names (`UEStreaming.cpp:418-452`) | tile point instancers; S2 measured 99–100 % correct tree pixels | **PARTIAL** | Distribution is close; the instancer layout and LOD differ | S | M4 |
| 51 | Street furniture | streamed levels; per-kind classes from `classes.json` | tile point instancers; per-kind classes; rooftop clutter released | **PARTIAL** | Same classes; rooftop clutter (34) is class 0 on Omniverse (uid budget) | S | M4 |
| 52 | Far skyline | far chunks `L3..L6`, `B_`, `W_` packages; the far set changes with the camera and fades in (`UEStreaming.cpp:131-289`) | static far tiles under `/World/Far` (`OV/scene.py`; README_M0) | **PARTIAL** | Both show a far ring, but UE's ring follows the camera and cross-fades; Omniverse's is fixed, so a route beyond the block sees the wrong skyline | S | M4 |
| 53 | Water | far `W_` chunks classed 18 (`UEStreaming.cpp:268-275`) | far `Water` prims classed water; no boats/fountains (row 47) | **PARTIAL** | Static water both; no animated water | M | M6 |
| 54 | Landmarks and bridges | `LM_`, `LMB_`, `LMBR_` packages chosen per load set (`UEStreaming.cpp:166-289`) | only whatever the fixed 24-tile stage contains; no landmark manifest | **MISSING** (outside the block) | A camera aimed at a landmark outside the block sees nothing near on Omniverse | L | M4 |
| 55 | Ground classes (road, gutter, bus lane, sidewalk, plaza, footpath, grass, terrain) | ground meshes unlabelled, core fills from the simulation surface; markings read as road; no curb/marking class (`core/render.mjs:34-52`; protocol §11) | ground labels released in the session layer, core fills; **Curb, PaintWhite, PaintYellow keep their own classes** (`OV/scene.py:244-325`) | **DIFFERENT-BY-DESIGN** (Omni ahead) | Omniverse can produce curb and marking classes that UE cannot; the class histogram will differ at kerbs and paint | M (fill cost) | M2 |
| 56 | Cell/chunk streaming | full `render.load` implementation with levels, cell tables, fading and hysteresis (`UEStreaming.cpp:101-407`) | static stage; `render.load` ignored (`OV/kit_host.py:98-104`) | **MISSING** | No cities beyond the block; no drive-through datasets | L | M4 |
| 57 | World extent | five boroughs: 1 km blocks/128 m cells near, 1–8 km chunks far (docs `ue-client.md:152`) | 24-tile Harlem block + far ring (README_M0 "Coverage"; `docs-vitepress/.../omniverse-status-and-risks.md:121-122`) | **PARTIAL** | Omniverse is a block-scale tier; routes that leave it lose near geometry | L | M4 |
| 58 | Interiors | no evidence the plugin draws interiors; streamed content is building shells/storefront bands | no evidence the USD export draws interiors; tiles carry storefront bands | **UNKNOWN** | Neither can be relied on for indoor cameras | ? | — |

## 7. Runtime and performance

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 59 | Tick time, 1280×720 | measured 0.14–0.26 s per tick after a 2.4–2.5 s first tick, RGB + depth, low tier (`docs/ue-client.md:88`) | M0: p50 176 ms / p95 221 ms RGB+depth+semantic with renderer ground labels; with the core fill p50 1,276 ms / p95 2,806 ms; M1 vehicles p50 216 / p95 334 ms; walkers p50 184.2 / p95 185.8 ms (status doc:18-69) | **PARTIAL** | Different scenes, quality and GPU (UE measured on an RTX 6000 Ada 48 GB; Omniverse on an RTX 3090 24 GB): no like-for-like number. The Omniverse tail is acceptable for close cameras and **not** for high/far semantic cameras with the fill on | M (profiling) | M5 |
| 60 | Ground-fill cost scaling | not measured separately for UE; same core fill applies | measured 72.5 ms at 3 m top-down, 6,043 ms at 25 m, 8,305 ms at 80 m (status doc "Far-camera ground fill cost") | **PARTIAL** | A high semantic camera can miss a synchronous budget on Omniverse (and, by the same core path, on UE; UE numbers are absent) | M | M2 |
| 61 | Memory | renderer 13.1 GB RAM with two places; GPU 14.4 GiB low / 17.8 GiB high (`docs/ue-client.md:19-21`) | RSS flat at 16,414.72 MiB, GPU +0.72 % over the walker run (status doc:69) | **PARTIAL** | Same order of magnitude on different GPUs and scenes; no same-scene measurement | M | M4 |
| 62 | Cold start / first frame | renderer attaches ~15 s after launch; first tick 2.4–2.5 s (`docs/ue-client.md:86-88`) | first render can take minutes on a cold PSO/MDL cache (~7.3 min S3, ~13 min M0); warm runs 1.26 s first capture (README_M0; status doc "Cold start") | **PARTIAL** | Operational: Omniverse needs a warm cache for interactive use | M | M5 |
| 63 | `render_mode` reachability | protocol supports it; the API advertises it | protocol parser supports it; the API currently never copies `render_mode` onto the spawned sensor (`docs-vitepress/reference/python-api/sensors.md` warning; `bridge.js:346-360`) | **PARITY** (API bug, both) | Setting `render_mode` has no effect on either client **through the Python API today**; UE still supports replay-side pathtrace | — | — |

---

## 7.1 Additional rows: UE capabilities missing from the first matrix

Rows 64–70 are inserted in the feature tables above. The two runtime/ops rows are listed here because neither belongs
to a feature table:

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 71 | Operations flags | `--offscreen` / `-ValdradaNoView`, `--gpu N`, `--renderer-only --core-host`, `-ValdradaDenoiser=cpu, gpu or rdg`, streaming CVars raised for loads, PSO precache boosted (`docs/ue-client.md:93-108`; `UEClient.cpp:59-110`) | always headless (`kit_host.py:331-368`); `--host/--port` point at a core; no `--gpu`, no denoiser, no streaming CVars or PSO precache (static stage) | **PARTIAL** | Deployment differs: UE can be pointed at a GPU and run renderer-only; Omniverse's launch surface is a Python host with no equivalent knobs. Not a dataset gap, but an ops-parity gap | S | M5 |
| 72 | Hub tier and multi-renderer serving | the hello's `tier` selects the core's streaming parameters, not only quality (`core/render.mjs:321-330,462-466`); `serving()` routes each group to the renderer serving the most outputs, so several renderers can attach to one core (`core/render.mjs:409-416`) | hello always `high` (`OV/client.py:111,119`); one renderer, one static stage; the serving path is never exercised with two | **PARTIAL** | No throughput/load-set tuning from the Omniverse side, and multi-renderer routing (e.g. a label renderer plus a raster renderer) is untested | S | M6 |

---

## 8. The gaps ranked by impact on dataset users

Impact is scored for someone generating training/evaluation data through the Python API (not for a viewer): 5 = blocks
a whole dataset family, 1 = cosmetic or edge case.

| rank | gap | impact | why |
|---|---|---|---|
| 1 | Instance-label residuals: exact amodal semantics and the instance-plane cost (rows 33, 35) | **3** | Visible instance, boxes, keys and 3D pose are delivered (M2 part 1), so object-level datasets can now be generated. What remains is UE-exact amodal/occlusion (off by default; the opt-in is a projected cuboid) and the measured +124.9 ms (true p95) instance cost, which is 4.2× the +30 ms target and limits throughput but not correctness |
| 2 | Environment residuals after M3: fitted dome scalar, no rain/clouds/fog, partial replay look (rows 10, 42–44, 46, 67) | **3** (was 5) | M3 closed the main gap: the four presets, per-camera exposure, night windows, 64 street lamps and 12 beams now work and pass 33 checks. What remains is a dome scalar fitted on one view (dusk on its EV floor), no rain, no dynamic clouds/atmosphere, and a replay look limited to `sun`/`film.Expo`. It limits look fidelity and domain randomisation beyond four discrete presets, not the existence of a night tier |
| 3 | No streaming / coverage beyond 24 tiles (rows 7, 12, 56–57, 66) | **5** | Routes and scenario datasets need the city to follow the camera. A fixed block limits data to one neighbourhood. Without real `resident` detail, even the current load report cannot be trusted |
| 4 | Ground-fill cost and semantic parity at kerbs (rows 32, 55, 60) | **4** | A high or far semantic camera costs seconds per tick with the fill; the class histogram differs from UE at curb/paint. Both limit dataset throughput and label comparability. The depth_max difference (row 31/32) also changes sky share |
| 5 | No trains (row 24) and unlit signals (row 25) | **4** | Missing actor classes and missing state changes; a camera on the elevated line or at a junction is visibly wrong. Signals are a shared gap; trains are Omniverse-only |
| 6 | Walker body distribution differs (rows 26, 69) | **4** | Rocketbox vs UE's default photoreal crowd is a distribution shift between backends, and the MetaHuman terms mean it cannot be fixed by copying UE's bodies. It must be a stated product decision; the fair target is UE `--pedestrians procedural` plus capsule fallback |
| 7 | No path trace / `spp` / `albedo` / `normal`; glass look (rows 37, 40, 68) | **3** | Cinematic RGB and external-denoise pipelines are UE-only; not needed for ordinary sensor datasets. Glass is appearance-only |
| 8 | Lamp state after first draw (rows 20–21) | **3** | A recycled pooled car can keep a stale lamp state for its whole life; brake/blinker labels in RGB are wrong even when geometry is right, and a siren may never flash |
| 9 | Depth precision/far limit beyond 1000 m (row 31) | **2** | The one-frame-late risk is resolved: `check_step0.py` proves depth is the tick's own capture on the API path. What remains is UE's `depth_max = min(far, 1000)` versus Omniverse's `far` (20000 m), which changes sky share and far-horizon fill but not actor alignment |
| 10 | Protocol edges: size limit, error codes, `exposure_ev`/warm keys (rows 2, 15, 41, 64–65, 71) | **2** | Conformance issues: scripts behave differently per backend, and a >4K or malformed request reports the wrong thing. Cheap to fix but not dataset-blocking. The false `amodal` declaration and mixed-output error reporting are fixed (rows 1, 4, 9, 39) |
| 11 | No `tier`/quality control and no multi-renderer serving (rows 3, 72) | **2** | One quality level only; matters for throughput tuning and mixed-renderer routing, not correctness |
| 12 | Shared gaps: rigid articulated buses, unlit signal lenses, no rain, static water/boats, no props/seated walkers (rows 19, 25, 28, 45, 47, 53) | **1–2** | Present in both backends; closing them is product scope (M6), not parity work |

---

## 9. Five work packages

The Kit/GPU packages must never run two Kit processes at once: concurrent runs distorted every measurement (status doc,
"Cold start"), and the 24 GB GPU is shared. Share it with a `flock` lock, as `e2e_threejs.sh:13-15` does, instead of
serializing all development. P1 owns `kit_host.py` and `capture.py`; P2/P3 reach them through hooks P1 lands once
(hello, post-state and pre-capture). File ownership below resolves the overlaps the first plan missed.

| package | milestone | files it owns / creates | Kit + GPU? | parallel with | closes rows |
|---|---|---|---|---|---|
| **P1 Object identity** | M2 | `capture.py`, new `labels.py`, `kit_host.py`, `client.py` (hello), `protocol.py`, `pools.py` + `walker_pool.py` (per-slot label/code fields; shared with P4, one owner), core files `client/src/api/bridge.js` + `core/api/render.mjs` (core owner), new `check_m2.py` | **yes (serial with P2/P3)** | P4a (host tests; Kit lamp spike shares the GPU), P5 harness | 1, 2, 4, 6 (class LUT; env/view/trains remain P2/P3/P4), 9, 15, 31–36, 39, 41, 55 (fill cost), 60, 64, 65, 70 |
| **P2 Environment and exposure** | M3 | new `env.py`, `scene.py` (look becomes a preset function), `capture.py` (per-capture exposure/metering; shared with P1), `kit_host.py` (post-capture hook; shared with P1), exporter night layer **outside** `valdrada_omni`, new `check_m3.py` | **yes (after P1 and P4's lamp fix)** | P4b, P5 | 10, 38, 42–44, 46, 67 |
| **P3 Streaming and coverage** | M4 | new `stream.py` (city index, tile payload load/unload, hysteresis), `scene.py` (`fit_semantic_budget`, `release_ground_labels`, `release_recorded_sim` rerun on every tile load), `kit_host.py` (stage open; P1 owns), new `check_m4.py`, export tooling | **yes (after P1; not after P2)** | P4, P5 | 7, 12, 48–52, 54, 56, 57, 61, 66 |
| **P4 Actor fidelity** | M6 subset | `pools.py`, `writers.py`, `walker_pool.py`, `walker_writers.py`, new `trains.py`, new `signals.py`, extended host checks | host `usd-core`; **lamp-refresh spike and pixel checks need Kit** (GPU flock) | P1–P3, P5 | 16, 20–22, 24, 27, 68, 69 |
| **P5 Parity harness and API conformance** | M5 | extend existing `conformance_api.py`; new `check_parity.py`; run UE's `Tools/e2e_api.py`, `e2e_check.py` unchanged and `e2e_compare.py` offline; docs under `docs-vitepress/`; no renderer code | **live gate needs Kit** (GPU flock) | P1–P4 | proves rows 29–32, 35, 37, 40, 59–64, 71, 72; closes none (verification layer) |

### Effort arithmetic

The doc's own rows use S ≤ 3, M 4–10, L 11–30 engineer-days. Summing the rows each package closes:

| package | rows summed | row-sum (min–max days) | estimate |
|---|---|---|---|
| P1 | 1, 2, 4, 6, 9, 15, 31–36, 39, 41, 55, 60, 64, 65, 70 | **102–227** | P1a label pipeline (33–36, 39, 70 + bridge) ≈ 8–10 weeks; P1b protocol/depth/ground/timing (the rest) ≈ 12–14 weeks; **≈ 20–24 weeks total** |
| P2 | 10, 38, 42–44, 46, 67 | **49–130** | **≈ 10–12 weeks** if the four presets share one sun/sky path; the exporter night layer is additional |
| P3 | 7, 12, 48–52, 54, 56, 57, 61, 66 | **72–172** | **≈ 14+ weeks**, plus exporting 3,532 near tiles (~29 h of conversion, ~15–45 GB depending on format) and the uid strategy spike |
| P4 | 16, 20–22, 24, 27, 68, 69 | **28–52** | **≈ 5.5–10.5 weeks**; the lamp-refresh spike is the schedule risk |
| P5 | no gap rows (verification) | L = 11–30 | **≈ 2–4 weeks** for tests (a)–(g) and the harness |

The five minima sum to **262 engineer-days (≈ 52 weeks)** for one engineer; the earlier plan claimed 11–15 weeks, so
it was low by roughly 3.5–4.8×. The maxima sum to 611 days, but many rows share one implementation; use the minima as
the estimate and the maxima as contingency. P4/P5 running alongside P1–P3 reduces the calendar, not the row sum.

### P1 — Object identity (the critical package)

**Status (2026-12-06, M2 part 1, commits `4fedf25` and `b97536e`).** P1a is implemented and measured: the hello serves
all five outputs, the instance plane/labels/full block/3D pose are delivered, and `check_m2.py` passed **30/31** (the
only failure is the +30 ms cost target). The three unmodified tutorials (`bounding_boxes.py`, `segmentation.py`,
`record_dataset.py`) pass. Remaining P1a work is a decision and two open bars, not missing plumbing:

- **Amodal decision (owner decision 3).** Off by default (`hello "amodal": false`); `--amodal-cuboid` opts into a
  projected-cuboid approximation. Neither choice reproduces UE's scene-hidden second pass.
- **Instance cost target.** The +30 ms target is not met: capture total p50 92.2 → 208.3 ms (**+125 ms**, true p95), with the
  fast readout at 0.8 ms and the rest in the instance AOV pass (+78 ms step) and plane conversion (+32.7 ms). No
  readout path closes it; a cheaper instance source (e.g. an actor-only id pass) is the lever.
- **Object-box IoU expectation.** The 0.8 bar in acceptance 1 below was measured against an independently projected
  kind/body cuboid and found false (0.61 taxi, 0.54 walker — the mesh is smaller than the box). `check_m2.py` now uses
  IoU ≥ 0.5 plus containment and ≥95 % back-projection (2/2 unoccluded passed). The parity bar needs the owner/test
  owner's sign-off on that replacement.

P1b (no-camera `bad_request`, 4K/error codes, `depth_max`, ground-fill envelope, timing/warm) remains except for the
hello class table, which M2 part 1 now consumes.

**Step 0: depth frame identity — done, the annotator is current.** `check_step0.py` teleports an actor between ticks and
finds depth, semantic and RGB all from the tick's own capture, with `--subframes 1` and `2` and a failing negative
control. The instance plane therefore needs no one-capture-late workaround.

**Build.** Add the Replicator `instance_id_segmentation` annotator to the same render product; map each drawn prim path
to the pool slot's `{key, class, label, code}` (the data is already authored: `pools.py:_author_identity`,
`walker_pool.py:_author_identity`). Compute labels as `UECapture.cpp:468-630` does: visible pixels, `min_pixels`,
largest first, `truncated` at the frame edge, pose and `moving` from the state record. **Resolve amodal first** (owner
decision 3): either replicate UE (scene hidden; road users still occlude each other; second product at +396–522 ms) or
use Replicator loose/tight boxes and document that they count every occluder. Emit the **full** labels block:
`camera {pos, quat, yaw, pitch, roll, fov_y_deg, aspect, near, far, K, lonlat}`, `classes`,
`instance_encoding {mul, inv, mod}`, `counts {instances, unlabeled_id_px}` and `frame`; each row gets `id`, `code`,
`class_id`, `class`, `key`, `bbox`, `area`, `truncated`, `amodal_bbox`, `amodal_area`, `occlusion`, and
`pose {pos, yaw, dims, speed_mps, moving, kind}`. Use session-sequential label ids stable per key; walker dims are
`0.55 × 1.75 × 0.4`; parked vehicles are `moving=false`; wheel prims carry the vehicle's code. Keys are
`veh:<kind>:api<id>` / `ped:api<id>` for API actors and `veh:<kind>:<id>` / `ped:<id>` otherwise. Build the class LUT
from the **hello's** `classes` (row 6), not the local `semantic_classes.json`. Set `depth_max = min(far, 1000)` and
make a capture without a camera return `bad_request` (row 15). Announce only the outputs actually served and set
`amodal` from the measurement path. Do not reject an entire group because one output is unsupported: split it or
return the supported planes and the protocol error only for the missing ones. This needs `bridge.js` and
`core/render.mjs` (core owner) so a mixed group fails visibly instead of dropping the label sensor.

**Acceptance.**

1. `check_m2.py` (Kit, real core): spawn a taxi with `sensor.camera.instance_segmentation` and
   `sensor.camera.bounding_boxes` (separate groups, `amodal=5`); every nonzero instance code decodes to a label id that
   exists in the result; the taxi's row has key `veh:<kind>:api<id>`; bbox against the projected 3D box passes the
   three-part rule (IoU ≥ 0.5, visible box inside the cuboid ±2 px, ≥95 % back-projection inside it) — the original 0.8
   IoU bar is superseded by the measured 0.61/0.54, see the P1 status above and `README_M2.md`;
   `amodal_bbox ⊇ bbox` and `occlusion = 1 − area/amodal_area` only when `--amodal-cuboid` is on (off by default); the
   camera block has `K`, `lonlat`, `near`, `far`; `classes`, `instance_encoding` and `counts.unlabeled_id_px` are
   present.
2. Labels are bit-identical across two runs of the same script (no stochastic label path).
3. A mixed `rgb + instance` group returns both planes; if an output is still unserved, the sensor must fail visibly
   (`needs_renderer` or `unsupported_output`), never silently.
4. `quickstart.py`, the bounding-boxes tutorial and the instance tutorial run to the end and print rows with the
   documented keys, types and shapes.
5. Same-view comparison: class histogram L1 distance ≤ 0.10 and road/sidewalk/building/sky/vegetation/car shares within
   3 points of a UE reference **when one exists**; until then compare against a committed golden frame from the
   three.js/core renderer and record the difference as a baseline.
6. A 30 m and an 80 m semantic camera are profiled: the ground-fill cost is reported, and the package either meets the
   accepted tick budget or documents the camera envelope (the fill is core-side; this test is the gate).
7. Frame-exact depth: teleport an actor between ticks; depth, semantic and instance agree on the tick, or the
   instance-only path is used and documented.
8. `depth_max == min(far, 1000)`; a capture with no camera returns `bad_request`; a >4K non-RGB request is rendered
   up to 8192×8192 as UE does (the declared `max_size` may stay 3840×2160), and a request above 8192 fails
   `bad_request` (not `internal` and not `unsupported_output`).
9. `timing` exposes `exposure_ev` (when RGB) and a per-plane split compatible with row 64; `warm` and `burst` are
   honoured (16 frames on a cut, 1 otherwise; all in one tick for a burst), and `denoise` is accepted and either
   applied to the path tracer or explicitly documented as a no-op for raster.

### P2 — Environment and exposure

**Build.** `env.py`: four presets derived from `UEClient.cpp:42-55` (sun direction/intensity/colour), a Kit dome swap
per preset (day/golden/dusk/night EXRs or a procedural sky), night emission driving facade/window/lamp materials, a fog
volume for `env.fog`, and exposure applied per capture: `exposure_mode` manual = the preset exposure; auto = median-luma
metering toward the preset key with the same ±2 EV/frame step and clamps as `UECapture.cpp:432-462`. Wire from the
hello/state env and from the capture request. `scene.setup_look` becomes `apply_preset("day")` without changing the
stage-open contract. **Dependencies:** P1's hooks, P4's lamp-refresh fix for night headlamps, and an exporter change
outside `valdrada_omni` for the night layer (row 44) — the materials currently have no night parameter. The look is a
**separate decision** (owner decision 4): UE uses AgX (`M_bx_film`, `UEClient.cpp:338-346`), Omniverse uses ACES
(`scene.py:446`); Kit has no AgX tonemapper, so an AgX LUT or post shader is required [INFERENCE]. Do not make P2's
acceptance depend on ACES and AgX producing the same numbers.

**Acceptance.**

1. `check_m3.py`: the same camera at the four presets produces four distinguishable images (mean luma and colour
   temperature order day > golden > dusk > night; night window/headlamp pixels above a threshold).
2. Auto exposure converges within 10 ticks on a cut (`exposure_ev` series monotonic and bounded); manual compensation of
   +1 EV raises mean luma by a factor ≈ 2^1.0 (under the chosen look, asserted with a tolerance) and is monotonic.
3. Two consecutive runs at the same preset and manual exposure differ by less than an agreed RGB tolerance (PSNR ≥ 35
   dB) — exposure must be deterministic.
4. Night does not lose the semantic/depth planes: class histogram and depth statistics stay within the day baseline's
   tolerance for the same view.
5. `world.set_weather(time_of_day=...)` at runtime switches the render without a restart; the change is visible on the
   next tick. Night headlamps follow P4's refresh path; without it this test is expected to fail.
6. Histogram/RGB comparison against a UE reference per preset once a UE capture exists; otherwise a golden image and a
   documented look delta. If the owner chooses AgX, the delta is not expected to close by tuning ACES.
7. `skylight_realtime`, moon, clouds and the exporter night layer behave as documented, or are explicitly out of scope.

### P3 — Streaming and coverage

**Step 0 (before code): labelling-strategy spike and uid census.** The 24-tile stage needs 137,774 semantic
instances; Kit's uint16 table stops at 65,533 (`README_M0.md:123`; status doc `:30,187`). Releasing `roof_structure`
(90,406 uids) leaves 39,971 tile uids (47,368 with the far ring), about 1,665 per tile, so roughly 33 tiles fit
[INFERENCE]; one camera's ring, or two distant cameras, overflows and an overflow blanks **every** output, RGB
included. Pick a strategy — per-instancer labels, merged clutter or stage split — and prove the biggest load set plus
full actor pools fits under 60k uids with no released classes. Do not start loading tiles before this spike.
**Scope is an owner decision** (decision 1): the status doc records "the tile export as sufficient, with no cell,
chunk or landmark parity with Unreal" (`:191-192`).

**Build.** `stream.py`: resolve `render.load` cells/chunks/landmarks to USD tile/far payloads (the export's 512 m tiles
and the far ring), `Sdf.Layer.FindOrOpen` off the main thread, load/unload with one ring of hysteresis, count
textures, layers **and MDL/shader compiles** in `pending` so `world.wait_until_loaded` is honest, and answer
`render.loaded` with the echoed `seq` and the row-66 `resident` detail. The static-block shortcut disappears; the
24-tile block becomes the first load set. `fit_semantic_budget`, `release_ground_labels` and `release_recorded_sim`
must rerun on every tile load, so P3 edits `scene.py` (the first plan said it would not) and replaces the stage open in
`kit_host.py` (P1 owns the file; coordinate one owner). New tiles trigger MDL compiles that can take minutes, against
the core's 180 s capture timeout (`core/render.mjs:24`); `pending` must include them.

**Acceptance.**

1. `check_m4.py`: drive 5 km at 10 m/s in synchronous mode with an RGB capture every tick; no frame shows a hole where
   a loaded tile should be; `world.wait_until_loaded()` returns after each stop.
2. Tile count and RSS stay bounded over the route (target < 40 GB host RAM; report the peak); unload happens only after
   the hysteresis ring.
3. A camera outside the initial block sees the new neighbourhood within 10 s, with `pending` non-zero until the
   payload is in and MDL compiles counted.
4. A stale `render.loaded` (old `seq`) is ignored; the reported `resident` counts match the stage's loaded payloads and
   include `levels_pending`, `cells_pending`, `compiling`.
5. Coverage comparison against UE on the same route: both have near geometry for every camera (pixel equality is not
   required).
6. Labels survive load/unload: an actor labelled before a tile load still has the same key/class/code after it.
7. The uid spike's budget holds on the largest load set with the full actor pools; no released class in the output.

### P4 — Actor fidelity

**Build.** Trains: a `TrainPool` analogous to `VehiclePool` using converted car prototypes if built, else the box
fallback UE uses (there is no `out/usd/trains` yet), 72-byte rows, married-pair reversal, no doors. Draw trains with
**class 0 and no label rows**, exactly as UE (`UEActors.cpp:430-454`); do not invent a train class. Signal lenses: a
`SignalPool` that finds the tile signal heads and drives the lens materials from the decoded state bytes and junction
list. Articulated bend and the other shared gaps (rows 19, 25, 28) are **out of P4**. Lamps: solve the post-first-draw
refresh (per-slot material variant or a shader parameter keyed by prim, or prove a Fabric re-tint path); add siren
red/blue. Paint: keep per-actor `col`; add per-slot `metal`/`grime`/`rough` and livery binding. Glass: adopt the
`M_client_glass` treatment (opaque, dark, glossy) or document the difference. Capsules: when a Rocketbox layer is
missing, draw and label a capsule instead of skipping the walker. Unknown kinds: box fallback. Host tests use
`usd-core`; the lamp-refresh spike and the pixel spot-checks **need Kit** and take the GPU through the shared flock.

**Acceptance.**

1. `check_pools_host.py` extended: every train id has an active prim of the right kind and pose; a reversed married pair
   faces the other way; a train car has **no** label row and class 0; a signal byte change changes the four lens states;
   lamp mask bits map to the documented roles; `stale_paint = 0`, no slot leak; a missing body draws the capsule.
2. `check_m1.py` spot checks (Kit): a train is visible and **unlabelled** (class 0); a lit signal head changes over a
   red→green cycle; a braking car's tail lamps are visibly brighter than a coasting one.
3. No regression: all existing M1 vehicle/walker checks still pass (15/15 and 12/12).
4. Glass and capsule checks are recorded as intentional appearance differences, not silent failures.

### P5 — Parity harness and API conformance

**Build.** Do not duplicate the tools that exist. Extend `conformance_api.py` with tests (a)/(b) and the schema
assertions; add `check_parity.py` only for multi-renderer metrics (class histogram L1, per-class shares, depth
percentiles, instance-code agreement, label IoU by key, RGB PSNR/SSIM) plus a JSON manifest of scene, camera, weather
and tick. **Run UE's `Tools/e2e_api.py` and `Tools/e2e_check.py` unchanged against the Omniverse core port** (see §11);
use `e2e_compare.py` offline for side-by-side depth and images. A UE reference is a recorded manifest + planes produced
on a UE host; until one exists, the harness records the Omniverse side and marks the comparison `unverified`. The live
gate needs Kit/GPU, so take the shared flock; it is not host-only.

**Acceptance.**

1. The harness runs green against the Omniverse client alone and produces a reproducible manifest (same inputs → same
   depth/semantic/labels hashes; RGB within the stated tolerance).
2. Every example (`quickstart.py`, `intersection_120_amsterdam.py`, `generate_traffic.py`, `benchmark.py`) and every
   camera tutorial runs to completion or fails with a documented code — never a hang or a silent black frame.
3. `benchmark.py` output is recorded next to the UE figure in `docs/api/python_api.md` (Performance), with the scene
   stated.
4. A UE reference manifest, when supplied, yields the proposal's M2 bar: class histogram L1 ≤ 0.10, key classes within
   3 points, known-ground depth within 2 cm, label IoU ≥ 0.8, labels bit-identical over two runs.
5. `e2e_api.py` (all groups, or one `--only` value per run: labels, actors, wheels, lamps) and
   `e2e_check.py --only w125` run unchanged against the Omniverse core port; failures are recorded against rows, not
   skipped.
6. `conformance_api.py` reports `UNSUPPORTED(expected)` only for an output the renderer does not serve (when
   `World.tick` raises the documented `needs_renderer` naming that sensor) or for amodal fields on a default host
   (`hello amodal:false`, no fields; the opt-in is `--amodal-cuboid`); a returned tick, a frame, or a silent no-frame
   where a plane/row is expected is a FAIL.

---

## 10. Recommended order (corrected)

1. **Days 0–3 — tests (a)/(b), the GPU lock and the two measurements that gate everything.** Extend
   `conformance_api.py` with the protocol schema and the e2e runners; add the `flock` GPU lock; run the frame-exact
   depth test; run the per-tile uid census. Put the four owner decisions (§14) in front of the owner now. **The depth
   test is done (`check_step0.py`: current); the instance/box conformance surfaces now pass.**
2. **P1a labels — done (M2 part 1, 2026-12-06).** `instance_id_segmentation_fast`, the full labels block and row
   details, the `bridge.js`/`render.mjs` silent-skip fix and the hello class table are in; `check_m2.py` is 30/31 and
   the three label tutorials pass. Remaining P1a: the amodal decision, the +30 ms cost target (+125 ms (true p95) measured),
   and sign-off on the IoU ≥ 0.5 replacement.
3. **In parallel, sharing GPU time — P4a.** The lamp-refresh Kit spike, trains (class 0, no label rows), boxes for
   unknown kinds, glass and capsule fallback. Shared gaps (rows 19, 25, 28) are out of scope.
4. **P1b protocol/depth/ground/timing — 12–14 weeks.** Hello class table, no-camera `bad_request`, size/error codes,
   ground fill cost, timing/warm fields. This can overlap P1a's tail.
5. **P2 environment — 10–12 weeks, after P4a's lamp fix and the exporter night layer.** Include the AgX LUT decision; do not
   block on ACES parity.
6. **P3 streaming — 14+ weeks, only after the uid spike, the owner's scope answer and P1.** Exporting the 3,532 tiles
   (~29 h, ~15–45 GB) is part of the package, not an afterthought.
7. **Final run of tests (a)–(g)** and P5's live gate.

If only one engineer is available: P5 scaffold (2–4 weeks) → P4a (3 weeks, host work; lamp spike takes the GPU once) →
P1a (done, M2 part 1) → P1b (12–14 weeks) → P2 (10–12 weeks) → P3 (14+ weeks), with P4b's pixel checks alongside
P1/P2. That is about 52 weeks at the minima, not the 11–15 weeks the first plan implied. P1a's remaining decision and
cost bar (see its status) run alongside P1b.

---

## 11. Reference-free parity test set

These tests need **no Unreal reference**: they compare the Omniverse client to the protocol, the core's own ground
truth, and UE's own API-level gates. Passing them proves conformance, not appearance parity with Lumen.

### (a) UE's own gate, run unchanged

UE's `Tools/e2e_api.py` and `Tools/e2e_check.py` are Python-API tests, not UE-internal scripts. Point them at the core
that has the Omniverse client attached; no UE is involved.

- **`e2e_api.py`** — `python3 ue_client/ValdradaUE/Tools/e2e_api.py --host 127.0.0.1 --port <core port> --out <dir>
  [--frames 60] [--actor-frames 200] [--only labels] [--core-log <core.log>]` (one group per `--only` value:
  `labels`, `actors`, `wheels`, or `lamps`). It imports
  `PythonAPI/spatialtwin` from the source checkout, waits up to 900 s for `get_server_info().renderer`, sets a 20 Hz
  synchronous world, and runs four groups: **labels** at W 120th St & Amsterdam (taxi on autopilot; RGB, semantic,
  instance, depth and bounding-box cameras at 1280×720, `amodal=4`; a second instance camera at 960×540; checks every
  row in its instance plane, row area inside its box, the API taxi named in the back camera's labels, road/sidewalk
  shares; a "path-traced" RGB frame—it only asserts mean > 10, so a raster frame satisfies it), **actors** at Lenox &
  125th (12+ vehicles, 12+ walkers with controllers, API ids in labels), **wheels** (hub discs in the taxi's own
  pixels), **lamps** (night, 6 m ahead; headlamps four times the car's median brightness). It needs P1 labels, P4
  lamps/wheels, and the core's ground fill; it does **not** need P3 if both scenes are inside the block. P1 labels now
  exist (M2 part 1), so the labels group is expected to reach its assertions, but it has **not been rerun** since
  M2 part 1. It still fails on rows 20–21 (lamps); rows 33–36/70 were the label gap and are closed (row 69 fails only
  when a body layer is missing). `amodal=4` on a default host delivers visible rows with no amodal fields, which is
  the documented default, not a failure of this gate.
- **`e2e_check.py`** — `python3 ue_client/ValdradaUE/Tools/e2e_check.py --host 127.0.0.1 --port <core port> --out <dir>
  [--frames 50] [--time day|golden|dusk|night] [--only w125,tsq]`. It needs the renderer attached, `get_map()` surface
  heights at W 125th/Apollo and Times Square, and spawns RGB/depth/semantic cameras at 1280×720; it writes images and
  tick times and asserts no image content. W 125th is inside the 24-tile block; Times Square is ~5.9 km away and
  outside it [INFERENCE from the coordinates and block extent], so `tsq` renders the far ring until P3. Run `w125`
  for the parity bar now and record `tsq` as a P3 dependency rather than skipping the test.
- **`e2e_compare.py`** — offline: `python3 ue_client/ValdradaUE/Tools/e2e_compare.py <run A> <run B> --out <dir>`. It
  needs two completed `e2e_check.py` directories (`rgb_*.png`, `depth_*.npy`, `semantic_segmentation_*.png`), numpy
  and PIL; it writes a side-by-side sheet and a depth median-absolute-difference over pixels both see within 200 m. It
  is not a live gate and cannot compare against UE until a UE run exists; use the three.js run as run B meanwhile.

### (b) Protocol schema, field by field

Compare the Omniverse hello/result to the UE source, not to a UE capture: `outputs`; the labels block keys
`frame`, `camera {pos, quat, yaw, pitch, roll, fov_y_deg, aspect, near, far, K, lonlat}`, `instances`, `classes`,
`instance_encoding {mul, inv, mod}`, `counts {instances, unlabeled_id_px}`; row keys and fields; error codes (`no camera
→ bad_request`, `unsupported_output`, `internal`, `renderer_exiting`); `depth_max == min(far, 1000)` when depth is
served and `null` otherwise; `timing` keys; `warm`/`burst`/`denoise` presence. A field that UE sends and Omniverse does
not is a schema failure even if no user reads it yet.

### (c) Geometry self-consistency

- Back-project instance pixels with `K` and the camera pose: at least 95 % fall inside the row's pose cuboid ±0.1 m.
- The 2D `bbox` lies inside the pose projected with `K` (allow one pixel of rounding).
- Ground depth matches the core's `surfaceInfoAt` within 2 cm.
- Teleport test: move an actor between ticks; depth and semantic must come from the same tick. This is the gate before
  any dataset run (row 31).

### (d) Instance ↔ semantic

- At least 99 % of instance pixels carry the row's `class_id`.
- Each row's `area` equals the count of its code in the instance plane.
- `occlusion == 1 − area/amodal_area`; when `amodal` is off, no amodal fields are emitted.
- Every nonzero code decodes to a label id present in the result (`code × 5,029,001 mod 2^24`).

### (e) Histogram bands

- For the same scripted view, road + sidewalk and sky shares match the core's own fill on the depth plane; sky is
  measured against `depth_max`.
- Optionally compare with the in-repo three.js build (`server/main.js`, `client/src/perception/segRender.js`), the
  algorithm UE's labels were ported from.

### (f) Determinism

- Labels, depth and semantic hashes are identical over two runs of the same script.
- RGB PSNR ≥ 40 dB over the same two runs (or the agreed tolerance if a stochastic denoiser is on).

### (g) Ordering and envelope

- Mean luma day > golden > dusk > night for the same camera.
- +1 EV gives about 2× mean luma (under the chosen look; assert with a tolerance).
- Below the horizon, fewer than 0.5 % of pixels hit `depth_max` along a route.
- Tick p95 is reported with `ground_ms` broken out, on the stated scene and GPU.

---

## 12. What cannot be compared without running Unreal

Unreal is **not runnable here**: the repository holds the plugin source (`ue_client/ValdradaUE`) but no engine and no
installed client. The documented release path is a 35.3 GB download or a ~197 GB source build plus an RTX GPU
(`docs/ue-client.md` "System requirements", "Download and verify"; `docs/unreal.md` "Get Unreal Engine 5.8"). No
`ValdradaUE.sh`, packaged renderer or `renderer/Content` exists in the tree.

There is also **no stored UE API capture** to diff against:

- `out/` contains only Omniverse evidence: `out/spikes/m0` (rgb/semantic/depth PNGs, logs), `out/spikes/m1`
  (rgb/semantic/depth, ghost/projection samples), `out/spikes/m1_walkers`, and spikes S1–S4. There is no `out/ue`.
- `docs/assets/guide/unreal_frame.jpg` is a UE 5.8 **Movie Render Queue take** of `t7ArchSoffit` (`docs/unreal.md`
  "Render the take"), not a `valdrada.render/0` camera, not the same scene or camera, and it carries no labels.
- `docs/assets/tutorials/*.jpg` are tutorial stills with no captured manifest; none is a UE API capture with labels.

Therefore these rows are code/doc comparisons only until a UE host produces a reference:

- exact RGB appearance (Lumen GI, TSR/AA, film look, tonemapper) and any PSNR/SSIM target;
- per-pixel semantic boundaries, vegetation/roof/curb edges, and the true class histogram distance;
- instance-plane and label-row agreement (code assignment, bbox, amodal, occlusion, 3D pose), depth precision; the
  Omniverse-side self-consistency now passes `check_m2.py`/`check_step0.py`, but agreement with UE's code assignments,
  boxes and depth values still needs a UE capture;
- night look, fog/atmosphere, path-traced frames, `albedo`/`normal` correctness;
- tick time, memory, cold start and streaming latency on the same scene and camera;
- whether the shipped 0.7.1 behaviour matches the source read here (the plugin's own version string still says
  `ValdradaRender 0.2`, `UEClient.cpp:212`).

What **can** be compared now, and is compared above: declared outputs and fields, message handling, actor classes drawn,
ground-class ownership, environment fields applied, protocol error paths, and the code-level algorithms for labels,
exposure and streaming.

---

## 13. Unknowns

1. **Depth frame identity — resolved on the API path.** S4 saw `distance_to_image_plane` return the previous capture
   while rgb/semantic were current; `check_step0.py` now teleports an actor between ticks and finds depth, semantic and
   RGB from the tick's own capture (subframes 1 and 2, with a failing negative control). Row 31's remaining difference
   is the far limit, not lag. What is still unverified is UE-vs-Omniverse depth value agreement.
2. **Lamp refresh.** The documented "spawn-time lamp" behaviour is a Kit 106.5/Fabric observation; whether a per-slot
   material or a different write path fixes it is unmeasured (status doc, "Lamps after first draw"). P4a must spike it
   before P2 can claim night headlamps.
3. **UE release/source drift.** The comparison uses the plugin source. The shipped release is 0.7.1; the source says
   0.2. A release may have fixes the source lacks, or vice versa.
4. **UE semantic fill cost.** UE also relies on the core's ground fill, but no UE measurement separates the fill from
   its 0.14–0.26 s tick. The cross-backend tick comparison in row 59 is therefore not like-for-like.
5. **Interiors.** Neither code path shows interior geometry; whether the USD export or the UE city build contains
   interiors was not established. Row 58 stays UNKNOWN.
6. **Second sensor group.** Omniverse has one render product per size and pays a warm-up on recreation; S1 measured a
   second product at +396–522 ms. No design exists for several full-rate groups, so "parity for multi-camera scripts"
   cannot be promised (row 39).
7. **Isaac Sim 5.x.** Every Omniverse finding is Kit 106.5 / Isaac Sim 4.5. The plan is to stay on 4.5 until the MVP is
   accepted; a move requires re-running S1/S3/S4, and may change the depth, lamp and annotator behaviours above.
8. **Walker licensing.** UE's default photoreal crowd is peds24/MetaHuman-derived (owner decision 2). The fair parity
   target is UE `--pedestrians procedural` vs Rocketbox; whether UE's shipped datasets are affected is a legal/product
   question, not an engineering one.
9. **Whole-city labelling.** Kit's 65,533 semantic-instance table forces `roof_structure` to be released on 24 tiles;
   a whole-city stage needs a labelling strategy (stage split, merged clutter or a wider table) that does not exist.
   This is P3's step 0.
10. **`render_mode` through the Python API.** The protocol and UE support it, but `spawnSensor()` currently drops the
    attribute (`docs-vitepress/reference/python-api/sensors.md` warning), so the API-visible parity claim is "both do not
    apply it" — a bug to fix in the core/client, outside this matrix.

---

## 14. Decisions needed from the owner

1. **P3 scope.** The status doc records the owner's earlier decision that the tile export is sufficient, with **no
   cell, chunk or landmark parity** with Unreal
   (`docs-vitepress/explanation/omniverse-status-and-risks.md:191-192`). P3 as scoped above closes
   rows 7, 12, 48–52, 54, 56–57 and 66 and is worth ~14+ weeks plus the tile export. Confirm that scope, or explicitly
   re-scope P3 to the static block and drop those rows from the M4 commitment. Do this before the uid spike, because a
   stage split and a tile-only stage need different labelling budgets.

2. **Walker licence and parity target.** UE's default `--pedestrians photoreal` crowd is the peds24 set
   (`make_crowd.py:10-23`; `docs/ue-client.md:102`), and those bodies carry MetaHuman-derived terms that forbid use in
   datasets (`LICENSING.md:19,45-63`; status doc `:173-175`). Matching UE's default bodies is therefore impossible.
   Accept the parity target as **UE `--pedestrians procedural` (or capsules) vs Rocketbox**, and confirm the policy for
   UE's own default datasets, which may already be affected. This changes row 26 from an appearance gap to a stated
   product decision.

3. **Amodal semantics.** UE hides the scene and draws only road-user copies: road users still occlude each other
   (`UECapture.cpp:466-468`). The M2 part 1 implementation currently ships option (c) — visible boxes, `amodal: false`,
   no amodal fields — and keeps a **projected kind/body cuboid** behind `--amodal-cuboid`, which is neither UE's
   occluder-free pass nor Replicator's all-occluder boxes. Exact UE behaviour needs a second render product with scene
   geometry hidden, measured at +396–522 ms per extra product (S1; status doc). Choose: (a) UE semantics, accept the
   second product cost; (b) all-occluder semantics, documented; or (c) keep visible-only boxes. This gates every
   amodal/occlusion dataset claim, not the visible labels already delivered.

4. **AgX look vs ACES.** UE applies an AgX film look (`M_bx_film`, `UEClient.cpp:338-346`); Omniverse applies ACES
   (`scene.py:446`). Kit has no AgX tonemapper [INFERENCE], so AgX needs a LUT or post shader. Choose whether
   appearance parity requires AgX (and fund the LUT/post work) or ACES is the accepted Omniverse look (and the UE
   comparison is documented as a look delta). This gates P2's acceptance 2 and 6.
