# Omniverse ↔ Unreal Engine 5 renderer parity (2026-12-10)

> **Change note 2026-12-10 (parity round 2).** The Omniverse client gained outputs, protocol, operations and replay-look
> features since revision 2026-12-07d. Rows 2, 3, 6, 9, 10, 12, 15, 31, 32, 37, 40, 41, 42, 43, 46, 62, 63, 64, 65, 66, 67, 71
> and 72 were re-read against the working tree and updated. Rows 1, 4, 30, 33–36, 38, 39 and 70 only had their line
> citations refreshed (the code moved). Rows 7 and 48–54, 56, 57 are now **DIFFERENT-BY-DESIGN** (coverage tier) because
> streaming is out of scope by owner decision, not open work (§14.1); row 55 is not a streaming row and is unchanged. The
> actor rows (16–29, 68, 69) were **not touched**: actor work is still in progress. The Python package is `spatialtwin`
> (`valdrada` stays as a deprecated alias; the product is still Valdrada, §14.5). Every Omniverse number below was measured
> on Omniverse only (RTX 3090, Kit 106.5), nothing against a running Unreal. **Tiled captures above 4096 (rows 2, 41) are
> host-tested only and have not run on Kit.** Several of the changes are in the working tree and not yet committed
> (`capture.py`, `kit_host.py`, `client.py`, `protocol.py`, `client/src/api/bridge.js`).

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
| 1 | `render.hello` `outputs` | `rgb`, `depth` always; `semantic` if the material loaded; `instance` + `labels` if the id material loaded (`UEClient.cpp:213-217`) | fixed `rgb`, `semantic`, `instance`, `depth`, `labels`; the Kit host passes `outputs=list(SERVED)` (`OV/capture.py:42`; `OV/kit_host.py:50,816-817`) and all five come from one render product (`README_M2.md`) | **PARITY** | Every documented camera group is served; a hypothetical unserved output still fails visibly with `needs_renderer` (`World.tick`, wheel 0.2.0). `amodal` is declared separately (row 4) | — | M2 |
| 2 | `max_size` | declares `3840 × 2160` (`UEClient.cpp:218-219`) but accepts captures up to `8192 × 8192` (`UECapture.cpp:28-29`) | declares `3840 × 2160` (`OV/protocol.py:39`) and accepts each side up to `8192` (`OV/protocol.py:40`; `OV/capture.py:383-386`). A side above 4096 is rendered as equal tiles of at most 4096 per side, each with its part of the film window, and stitched: depth, semantic, albedo, normal and instance planes are pasted exactly and the labels are computed on the stitched instance plane (`OV/capture.py:233-280,908-1046`). A tiled capture that asks for `rgb` answers `bad_request` (`OV/capture.py:915-917`); a GPU-headroom guard answers `internal` when one 4096² tile cannot be allocated (`OV/capture.py:73-78,218-230,448-456`) | **PARTIAL** | Non-RGB sensors up to 8192² are accepted on both clients. **The tiled path has not run on Kit**: it is host-tested only (`check_outputs_host.py`, 116/116 per the implementer's report, I did not rerun it: tile cover, frustum math, a synthetic end-to-end stitch). The sign of the vertical aperture offset (`TILE_V_OFFSET_SIGN = -1`, `OV/capture.py:234`) follows USD's `GfCamera` and is untested in RTX; the Kit checks for seams and for 2048² against 8192² (`check_outputs_parity.py` sections G and I) are written, not run (`results.json` "sizes" is empty). Measured on Kit before tiling (code comment `OV/capture.py:73-77`, RTX 3090): one product costs 10,271 MiB at 1920×1080, 12,410 at 3840×2160 and 15,976 at 4096²; 6144² as one product ran out of device memory and killed Kit. RGB above 4096 is not served; the API cannot ask for it because `bridge.js:356` forces RGB to the server's `--res` | S (Kit run) | M2 |
| 3 | `tier` / quality | `--quality low / medium / high / cinematic` applies `Data/tiers.json` console variables (`UEClient.cpp:77-78,129-176`) | `--quality low / medium / high / cinematic` (default `high`) writes one table of RTX settings per tier (AO, indirect diffuse, reflections, texture mip ceiling and streaming budget, `rt_subframes` 1/2/2/4) and reads them back (`OV/kit_host.py:61-112,627-630,731`); the hello's `tier` is that value (`OV/kit_host.py:816-817`); `--quality-flag` re-applies a tier from a file for A/B runs without changing the hello (`OV/kit_host.py:633-635,857-862`) | **PARTIAL** | Both clients have the same four tier names and `--quality` has an effect on both. The Omniverse table is our own choice of RTX keys that follows the direction of Unreal's tiers (low and medium switch off AO, GI and reflections), not Unreal's values, and **its effect on the image or the tick time has not been measured**: only the write and readback are covered (`check_ops_host.py` 39/39, host-only, and one Kit session at the default `high`). Kit 106.5 has no render-target scale, so Unreal's resolution budget has no counterpart (`OV/kit_host.py:58-60`). The hello's tier also selects the core's streaming parameters (`core/api/render.mjs:488-489`; row 72) | S (measure) | M6 |
| 4 | `amodal` declaration | `true` only when the id material exists (`UEClient.cpp:221`) | `false` by default (`render.hello` in `README_M2.md`; `OV/kit_host.py:816-817`); `true` only with `--amodal-cuboid` (`OV/kit_host.py:670-671`), which adds projected-cuboid fields (`OV/labels.py:483-484,513-521,533-560`) | **PARTIAL** | A default Omniverse host accepts an `amodal` request but emits no `amodal_bbox`/`occlusion` (documented default); the opt-in is a geometric approximation, not UE's scene-hidden second pass. The exact semantics remain owner decision 3 | M | M2 |
| 5 | `ground_classes` | field not sent; the core's default for `renderer: "unreal"` is fill (`core/render.mjs:53-62`) | field absent by default, so the core fills for `renderer: "omniverse"` too (`core/render.mjs:53-62`); opt-out sends `"renderer"` (`OV/scene.py:327-345`) | **PARTIAL** | Ground classes are comparable by default; only Omniverse can hand ground labelling back | — | — |
| 6 | hello answer tables | consumes classes, `vehicle_kinds`, `train_kinds`, env, view and load (`UEClient.cpp:250-296`) | consumes `classes` for the label block and `vehicle_kinds`/`walker_variants` for sizes (`OV/kit_host.py:221-248`; `OV/client.py:255-265`); applies the hello's `env` through `EnvApplier.apply` before the first draw (`OV/kit_host.py:233-237`); parses `view`, `train_kinds` and `load` into `HelloResult` (`OV/protocol.py:107-122`), keeps `view` and `train_kinds` on the host and logs them (`OV/kit_host.py:219-220,249-250`); the load set is answered by `on_load` (row 12) | **PARTIAL** | Kinds, variants, the label class table, the initial environment and the load set come from the hello. The `view` is stored and logged but not applied (no window; row 11, by design). `train_kinds` is handed to the vehicle pool (`OV/kit_host.py:241`); what the pool does with it is actor work and is not recorded here | S | M2 |

## 2. Messages and lifecycle

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 7 | `render.load` | resolves cells, `cells_missing`, chunks, fading, landmarks to block levels, cell tables and far packages; streams in/out with a city manifest (`UEStreaming.cpp:101-289`) | answers every load set with Kit's own status: `pending` is the files still loading plus a bounded streaming flag, with a `resident` block (row 12); it opens no new geography because the 24-tile stage is already open (`OV/kit_host.py:256-306`) | **DIFFERENT-BY-DESIGN** (coverage tier) | Omniverse never loads new geography; a camera that moves sees the same block. Streaming is out of scope by owner decision (§14.1), not open work | — | — |
| 8 | `render.state` | decodes adds/removes, env, view and the ATRK block; draws vehicles, walkers, trains (`UEActors.cpp:306-475`); train cars are drawn without a class or id copy (`UEActors.cpp:430-454`) | decodes adds/removes, signals, env, view and the block (`OV/actors.py:284-403`); draws vehicles and walkers, not trains/signals (`OV/pools.py:381`; `OV/walker_pool.py:411`) | **PARITY** (state) | Road-user poses, ids and kinds arrive identically; what is drawn differs (rows 24–25) | — | — |
| 9 | `render.capture` | accepts `rgb`, `depth`, `semantic`, `instance`, `labels`, and unofficial `albedo`/`normal` (`UECapture.cpp:50-56`) | accepts the five documented outputs and the unannounced `albedo`/`normal` (`OV/capture.py:42-44`); only an unknown output rejects the whole capture, with `unsupported_output` (`OV/capture.py:1057-1061`; Kit log `out/spikes/outputs_parity/renderer.log:2259`) | **PARITY** | Every documented API camera is served, separately or in a mixed group, and so are UE's unannounced denoiser guides. The guides' content differs (row 37) | — | M2 |
| 10 | `env` application | four time-of-day presets, sun, night MPC, fog, atmosphere, aerial, film, skylight (`UEClient.cpp:391-547`) | the hello and every state apply the preset (sun, moon, one dome per preset, base EV) and `night` emission (`OV/env.py:548-660`). A replay's look goes through `_apply_look` (`OV/env.py:662-706`): `sun` (×136 to Kit lux, direction kept when omitted) and `film.Expo`/`Sat` directly; `film.Con/Blk/Wht/Hi/Warm/TintG` as a per-channel fit of the page's grade to `/rtx/post/colorcorr`; `Vig` and `Grain` as the `/rtx/post/tvNoise` vignette and grain (`OV/env.py:735-776`); `fog`, `aerial` and `atmosphere` as `/rtx/fog` distance fog, extinction only (`OV/env.py:385-417,778-836`); `skylight_realtime=false` as equivalent and `true` as unsupported (`OV/env.py:696-701`). Every key ends in a recorded state (applied, approximated, equivalent or unsupported, with a reason), carried in each capture's timing block as `env_look_applied` and `env_look_unsupported` (`OV/env.py:847-851,1000-1002`). `rain` is parsed, not drawn | **PARTIAL** | `world.set_weather(time_of_day=...)` changes the image and the exposure fields, and a replay's sun, exposure, grade, vignette, grain and fog extinction are reproduced approximately. Not reproducible on RTX raster (`README_M3.md` §8): fog in-scatter and volumetric fog, `atmosphere.mie_g`, `multi_scattering` and `ground_albedo`, and a real-time sky-light capture; rain stays undrawn on both clients. Measured on Kit with a **synthetic** take (no real take exists on this host): grade, mean absolute difference between Kit and the page's formula 4.64/255 against 8.41/255 ungraded (frame noise 3.29); vignette profile mean error 0.049; grain added std 0.0114 against 0.0081 calibrated, so the calibration is about 40 % low; fog opacity error 0.007 (density 0.0025) and 0.021 (density 0.01 with atmosphere) (`README_M3.md` §8.2–8.4) | M | M3 |
| 11 | `view` application | moves the server-window camera (`UEClient.cpp:435-446`) | ignored (no window; no reference in the client) | **DIFFERENT-BY-DESIGN** | No API-visible effect; the view is not a sensor | — | — |
| 12 | `render.loaded` / pending | counts pending levels, cell tables, PSOs and shader jobs; reports real `pending` and `resident {levels, cells, levels_pending, cells_pending, compiling}` (`UEStreaming.cpp:354-407`) | `pending` is `compiling` = the files Kit is still loading (textures, MDL, sublayers, from `get_stage_loading_status`) plus Kit's streaming-busy flag, the latter counted only after this renderer has received a capture and for 2 s after it; `refresh_load` re-sends `render.loaded` while the count is above 0 (`OV/kit_host.py:126-153,283-327`; `OV/client.py:295-307`). Host check `check_ops_host.py` 39/39 (assets 2 → pending 2; streaming alone → 0 before any capture). One Kit session, attached at `pending 0`: `world.wait_until_loaded()` with no prior tick returned in 0.37 s | **PARTIAL** | `world.wait_until_loaded()` waits for Kit's file loads instead of always answering 0. Kit 106.5 exposes no PSO or shader-compile counter (`OV/kit_host.py:131`), so a pipeline compile is not counted and a first capture can still take 47 s to 3 min (row 62). The streaming flag was removed from the attach-time count after it held `pending 1` for about 95 s on a renderer that had not captured yet; that Kit session had no file loads in flight, so a long real asset load is covered only by the host check | M | M5 |
| 13 | Async and sync modes | no mode branch; draws the latest state and answers each capture | same (`OV/client.py:180-202,300-340`) | **PARITY** | Both behave the same under `world.apply_settings(synchronous_mode=...)` | — | — |
| 14 | Capture timeout / exit | no client-side timeout; core enforces 180 s (`core/render.mjs:24`); pending captures answered `renderer_exiting` on exit (`UELink.cpp:238-268`) | same core timeout; `renderer_exiting` from `link.cancel_pending` (`OV/link.py:270-280`) | **PARITY** | Same failure code and no silent hang on shutdown | — | — |
| 15 | Error codes | `bad_request` for a capture without a camera, `unsupported_output`, `internal`, `renderer_exiting` (`UECapture.cpp:36,54,402-420`) | a capture without a camera block, a `pos` or `quat` that is not 3 or 4 finite numbers, a zero quaternion or a projection that cannot render raises `BadRequest` and is answered `bad_request` (`OV/capture.py:81-126,904-906,1053-1056`); an unknown output is `unsupported_output` (`OV/capture.py:1057-1061`); anything else the renderer fails at, a GPU out-of-memory refusal included, is `internal` (`OV/client.py:336-338`; `OV/capture.py:448-456`); `renderer_exiting` from `link.cancel_pending` (`OV/link.py:270-280`). Measured on Kit through a protocol proxy: two captures without a camera, a short `pos`, a NaN, a zero `quat` and a missing `quat` all answered `bad_request`, an unknown output `unsupported_output`, and the next capture was served (`out/spikes/outputs_parity/renderer.log:2247-2259`) | **PARITY** | A malformed capture reports the same code on both clients and no longer renders from the origin. Message wording differs; Unreal's codes were read from source, not captured | — | M2 |
| 66 | `render.loaded` resident detail | levels, cells, levels_pending, cells_pending, compiling (`UEStreaming.cpp:395-401`) | `levels` (the stage's tile prims), `cells`, `chunks`, `levels_pending`, `cells_pending`, `compiling`, `tiles` and, while Kit reports one, a `status` message (`OV/kit_host.py:156-167,300-306`). `levels_pending` and `cells_pending` are constant 0 (the stage is static and has no cell tables); `compiling` is row 12's count. Kit log of the one Kit session: `resident levels 24 cells 0 levels_pending 0 cells_pending 0 compiling 0` | **PARTIAL** | The key set matches Unreal's, so a loader can read it. Two of the five numbers are constants and `compiling` has no shader part, so a loader still cannot tell a shader-bound wait from an idle renderer | S | M5 |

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
| 70 | Label-row details | label ids are session-sequential and stable per key (`UEActors.cpp:116-119,363-368`); walker rows are `0.55 × 1.75 × 0.4 m` (`UEActors.cpp:424-425`); parked vehicles carry `moving=false` (`UEActors.cpp:408-409`); wheel prims carry the vehicle's code (`UEActors.cpp:348-359`); non-API keys are `veh:<kind>:<id>` and `ped:<id>` | same conventions: sequential label per key, walker dims fixed, parked `moving=false`, sub-parts (wheels, skeleton) resolve to the actor root, API keys `veh:<kind>:api<id>` / `ped:api<id>` (`OV/labels.py:295-362,502-509`; `README_M2.md` "Label ids and keys"); row class/area/bbox checks and pose 6/6 in `check_m2.py` | **PARITY** | Label rows match UE's keys, boxes and `moving` flags; a dataset keyed by `actor_id`/`key` reads the same fields on both backends | — | M2 |

## 4. Outputs

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 30 | `rgb` / `rgba8` | final-colour LDR capture through Lumen + film look (`UECapture.cpp:117-145,295-330`) | Replicator `rgb`, alpha forced 255 (`OV/capture.py:831-838,1228-1229`); `mode: "pathtrace"` swaps in the RTX path tracer for this plane (row 40) | **PARTIAL** | Both return W×H×4; the images are different renderers (Lumen vs RTX) and cannot be pixel-compared without a UE reference | M (look) | M3 |
| 31 | `depth` / `depth_f32` | `SCS_SceneDepth`, metres along the view axis, `depth_max = min(far, 1000 m)` (`UECapture.cpp:263-285`; `ValdradaClient.h:51`) | `distance_to_image_plane`; no hit, non-finite and beyond-limit values become `depth_max = min(far, 1000)` (`OV/capture.py:58,156-165,1124`), and the result reports that `depth_max` (`OV/capture.py:1297-1298`). Measured on Kit: `far` 20000 gives `depth_max` 1000 and `far` 500 gives 500 (`out/spikes/outputs_parity/results.json`). `check_step0.py` proves the API path's depth is the tick's own capture (teleport test, subframes 1 and 2), not one capture late | **PARITY** (rule) | Depth and semantic agree on moving actors (same-frame proven), and both clients clamp and report `depth_max` the same way, so the sky share and the far-horizon fill extent follow the same rule. **Unreal's depth values were never compared with Omniverse's** (§12): the two depth buffers can still differ per pixel | — | M2 |
| 32 | `semantic` / `class_u8` | stencil per component through `M_client_semantic`; class 0 **and depth ≥ 0.999 × depth_max** → 1 sky; ground filled by the core (`UECapture.cpp:361-379`; `core/render.mjs:53-62`) | Replicator semantic ids → label name → class id; class 0 (`BACKGROUND`, `UNLABELLED`) **and depth ≥ 0.999 × `depth_max`** → 1 sky, Unreal's rule with `depth_max = min(far, 1000)` (`OV/capture.py:59,168-183`); ground labels are released in the session layer and filled by the core (row 55) | **PARTIAL** | The sky rule is now Unreal's (Kit: sky share 9.53 % at `far` 20000 and 9.56 % at `far` 500 on one view in `results.json`; no Unreal number). What still differs: Omniverse loses `roof_structure` (uid budget) and keeps curb and paint classes that UE leaves to the fill (row 55), so class histograms differ at roofs, kerbs and markings | M | M2 |
| 33 | `instance` / `instance_rgba8` | per-road-user id copies, visible code per pixel, depth-tested (`UECapture.cpp:174-198,468-520`) | `instance_id_segmentation_fast` on the same render product, read from Replicator's raw uint32 plane through the annotator cache (0.8 ms p50; 364.7 ms via `get_data()`); visible uid → nearest actor root → session label, encoded `code = label × 3,635,641 mod 2^24`, static scenery code 0 (`OV/capture.py:626-680,753-797,1186-1204`; `OV/labels.py:390-423`; `README_M2.md`) | **PARITY** | Object-level datasets can be generated: plane code round-trip 9/9, static class-only 99.94 %, determinism 99.9986 %. The plane is the visible z-buffer result, but there is one product and no UE-style id-copy pass | — | M2 |
| 34 | `labels`: visible boxes, area, truncated, key | visible box/area, `min_pixels`, largest first, key `veh:<kind>:api<id>` / `ped:api<id>` (`UECapture.cpp:522-570`); block also carries `camera`, `classes`, `instance_encoding` and `counts.unlabeled_id_px` (`UECapture.cpp:575-617`) | emitted from the same plane: full `camera`, `classes`, `instance_encoding`, `counts`, rows with `id, code, class_id, class, key, bbox, area, truncated`; `min_pixels` and largest-first (`OV/labels.py:460-531`); `bounding_boxes.py` and `segmentation.py` run unmodified (`README_M2.md`) | **PARTIAL** | `sensor.camera.bounding_boxes` and the label tutorials work; `check_m2.py` passed 30/31 (only the cost target fails). `counts.unlabeled_id_px` has a different meaning (only unmapped uids; static scenery is code 0 and not counted, README_M2 deviation 3), and amodal fields are absent unless opted in (row 35) | — | M2 |
| 35 | Amodal box, area, occlusion | the instance capture draws the road users' copies **with the scene hidden**; a copy's own pixels among road users are the amodal box, so road users still occlude each other (`UECapture.cpp:174-198,466-468,544-555`) | off by default (`hello "amodal": false`; no amodal fields). `kit_host.py --amodal-cuboid` opts into a **projected-cuboid** approximation — pool pose plus kind/body box, not a second occluder-free pass (`OV/labels.py:483-484,513-521,533-560`; `README_M2.md` "Amodal") | **PARTIAL** | No amodal/occlusion data by default. The opt-in can over- or under-estimate and is not UE semantics (road users still occlude in UE; this ignores actual occluders). The exact semantics remain owner decision 3 | M | M2 |
| 36 | 3D pose in label rows | `pose {pos, yaw, dims, speed_mps, moving, kind}` in the renderer frame (`UECapture.cpp:557-570`) | same fields from the pool pose and the hello kind's size; walker dims `0.55 × 1.75 × 0.4 m`, parked `moving=false` (`OV/labels.py:502-509`); `check_m2.py` pose matched the API transform 6/6 | **PARITY** | Projection and tracking checks have 3D rows; no interpolation or second pose source is needed | — | M2 |
| 37 | `albedo`, `normal` guides | served although not announced: base colour and world normals encoded `0.5+0.5n` (`UECapture.cpp:160-173,330-360`) | served although not announced, from the same render product: Replicator's `DiffuseAlbedo` and `normals` AOVs attached lazily on the first capture that asks (`OV/capture.py:17-19,42-45,429-446,1170-1178,1238-1241`); normals are world normals encoded `0.5+0.5n`, alpha 255 (`OV/capture.py:283-294`). Measured on Kit (`results.json`): albedo 27,993 distinct colours, every normal a unit vector, and a straight-down camera reads (128, 255, 127) on the ground at yaw 0 and at yaw 90, so the normals are world-space; guide cost 13.7 ms (albedo) and 30.9 ms (normal) | **PARTIAL** | The guides exist on both clients. Kit delivers the albedo AOV at half the product's resolution and the renderer resamples it by nearest neighbour (`OV/capture.py:185-196`), so albedo detail is half-resolution. `DiffuseAlbedo` is not shown to equal UE's base colour, and the external-denoise workflow (`oidn_worker.py`) has not been run on Omniverse guides | S (check) | M6 |
| 38 | Exposure: auto/manual/EV | per-camera film MID, metered median luma toward the time-of-day key, clamps, compensation (`UECapture.cpp:69-76,432-462`) | `ExposureController` ports the meter per capture group from the previous RGB readback; manual keeps `base_ev + compensation`; Kit 106.5 lacks `OmniRtxCameraExposureAPI_1`, so the global `/rtx/post/tonemap/exposureTime` is written before each step and captures serialise through one camera (`OV/env.py:904-1040`; `README_M3.md` §2.2). Deviations: gain 1.0 + ±0.1 EV dead-band (Unreal 1.65), 4 warm passes on a cut (`OV/env.py:65`; Unreal 16) | **PARTIAL** | `exposure_mode`/`exposure_compensation` now work and `exposure_ev`/`exposure_camera_ev` are reported. A second simultaneous group would contend for the one global value; a large cut error may not be fully converged on the first delivered frame | M | M3 |
| 39 | Sensor groups and camera switches | camera cache keyed by sensors + size + mode, own temporal history; a cut pre-renders 16 frames (`UECapture.cpp:57-89,91-210`) | one cached product per size, recreated (with a warm-up) when size changes; no per-group history (`OV/capture.py:388-409,458-480,549-575`); the five served outputs share that product, so a mixed `rgb + instance + labels` group now works without a second product | **PARTIAL** | Several groups per tick work but pay serial renders; a second full-rate product still costs +396–522 ms (S1). The old mixed-group `needs_renderer` no longer occurs for documented cameras | L | M2 |
| 40 | Render modes: Lumen vs path trace, `spp`, denoise | `mode:"pathtrace"`, `spp` 1–4096, denoiser, warm/burst; 3 bounces (`UECapture.cpp:61-67,83-84,129-137,212-256`) | `mode`, `spp` and `denoise` are parsed (`OV/protocol.py:99-101,372-374`); a `pathtrace` RGB capture switches Kit to `/rtx/rendermode = PathTracing` for its RGB step and back, with `spp` clamped to 1..4096, `maxBounces` 3, the OptiX denoiser set by `denoise` and a fresh accumulation per capture (`OV/capture.py:64-71,147-153,841-901,1066,1214-1221`); every other plane of that capture stays a raster pass at the same pose, as Unreal's guides do. Samples render in Kit frames of at most 32, so the rendered count is `spp` rounded up (`spp_rendered` in the timing block). Measured on Kit (`out/spikes/outputs_parity/results.json`, RTX 3090, 1280×720): an API path-traced RGB capture at `spp` 8 took 333.9 ms in total (render 319.1 ms), against 145 ms for the raster rgb + depth + semantic capture of the same view; RMS error against a 512-spp denoised reference falls with spp (1: 67.7, 4: 56.2, 16: 48.0, 64: 21.0, denoiser off) and the denoiser at spp 4 lowers it from 56.2 to 17.4; the raster look returns afterwards | **PARTIAL** | `render_mode="pathtrace"` with `samples_per_pixel` now gives a path-traced frame on both clients and is reachable from the Python API (row 63). Remaining differences: a different path tracer and denoiser (RTX with OptiX; Unreal's denoiser is cpu, gpu or rdg, row 71) so different pixels, `spp` rounded up to whole 32-sample frames, and `burst` means nothing here (row 65). Not measured: noise or bias against Unreal's path tracer (no Unreal run) | S (compare) | M6 |
| 41 | Large capture sizes | clamps 1..8192 and renders (`UECapture.cpp:28-29`) | clamps each side to 1..8192 (`OV/capture.py:383-386`) and renders non-RGB planes above 4096 in tiles (row 2) | **PARTIAL** | See row 2: accepted on both clients, but the tiled render is host-tested only and has not run on Kit. RGB is forced to the server's `--res` on both (`bridge.js:356`) | S (Kit run) | M2 |
| 64 | `timing` block keys | `depth_ms`, `exposure_ev`, `render_ms`, `readback_ms`, `convert_ms`, `renders`, `rgb_ms`, `semantic_ms`, `albedo_ms`, `normal_ms`, `instance_ms`, `instance_px`, `instance_unknown_px`, `total_ms` (`UECapture.cpp:262-321,397,575-620`) | Unreal's key set is present: `render_ms`, `readback_ms`, `rgb_ms`, `renders`, `depth_ms`, `semantic_ms`, `albedo_ms`, `normal_ms`, `convert_ms`, `instance_ms`, `instance_px`, `instance_unknown_px`, `exposure_ev` and `total_ms` (`OV/capture.py:1253-1298`; tiled captures `OV/capture.py:1025-1040`; `OV/env.py:994-996`), and the Kit result `results.json` carries them. Omniverse-only extras: `step_ms`, `read_ms`, `read_ms_by`, `subframes`, `first`, `fov_y_deg`, `aspect`, `focal_mm`, `near`, `far`, `pose_ms`, `prepare_ms`, `warm_ms`, `render_mode`, `cut`, `warm_frames`, `warm_steps`, `burst`, `labels_ms`, `instance_map_rebuilds`, the path-trace block (`spp`, `spp_rendered`, `pt_ms`, ...), the exposure block (`exposure_camera_ev`, `exposure_preset`, `exposure_mode`, `exposure_compensation`, `exposure_median`, `exposure_meter_ms`, `exposure_samples`, `exposure_next_ev`, `exposure_path`, `exposure_cut`, `exposure_warm_passes`) and the replay-look keys (`env_look_applied`, `env_look_unsupported`, `env_fog_opacity_600m`) | **PARITY** (keys) | A dashboard that reads Unreal's keys finds them. The values are not like-for-like: `render_ms` here is a Replicator step plus warm steps, `exposure_ev` excludes the preset base as in Unreal, a plane's `*_ms` is readback and conversion, and a key appears only when the capture served that output | — | M2 |
| 65 | `warm`, `burst`, `denoise` | request fields; a cut (> 3 m or > 10°) renders 16 warm frames, otherwise 1 (`UECapture.cpp:77-87`; `ValdradaClient.h:48-49`); `burst` renders them in one tick; the path tracer warms `spp-1` and denoises the last (`UECapture.cpp:83-89,212-256`) | `warm` is parsed (`OV/protocol.py:355,374`) and honoured: 16 frames after a cut (new camera, > 3 m or > 10°) and 1 otherwise, or the request's value (`OV/capture.py:60-63,129-136,1112-1121`); a Replicator step renders `rt_subframes` (2) frames, so the extra steps are computed from the frame count (`OV/capture.py:139-144`). Measured on Kit (`results.json` "warm"): a first capture is a cut (`warm_frames` 16, 6 extra steps, 18 renders), the same pose is not (1 frame, 0 steps, 2 renders), a 4 m move and a 12° turn are cuts, `warm` 5 gives 2 steps and 6 renders, `warm` 0 gives 2 renders. `denoise` acts on the path tracer only (row 40). `burst` is parsed and echoed; the warm frames are always rendered inside the one capture call (`OV/protocol.py:102`; `OV/capture.py:1274`). Separately, up to 4 exposure meter passes run on an exposure cut (`OV/env.py:65`) | **PARITY** (request fields) | A replay's `warm`, `burst` and `denoise` are accepted with Unreal's defaults and cut rule. Frame counts are rounded to whole steps (16 warm frames render 18 frames), `burst` can change nothing, and the exposure meter warms with 4 passes against Unreal's 16 | — | M2 |

## 5. Environment

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 42 | Time of day / sun | four presets with elevation/azimuth/key/exposure; repositioned sun and moon (`UEClient.cpp:42-55,391-433`) | four rows in `env.PRESETS` (Unreal's table, Kit lux via `SUN_SCALE=136`); `/Sun` repositioned, hidden below −1° with a 5.44-lux moon opposite; per-preset dome texture/intensity (`OV/env.py:36-58,614-660`; `README_M3.md` §1.2). `dome_k` was re-fitted on four views (the check's avenue, an aerial, `weather_time`, avenue from above): golden 0.7 → 0.25, dusk 0.55 → 0.30 (`OV/env.py:43,46`; `README_M3.md` §8.1) | **PARTIAL** | Day/golden/dusk/night change the image. After the re-fit no metered EV is within 0.2 EV of a clamp on any of the four views (closest: `weather_time` dusk at −1.28 against the −1.5 floor), every median is within 2.5 luma of its key, and dusk stays below golden on all four (before, `weather_time` had dusk 33.8 against golden 34.2). The scalars are still constants fitted on those four views, not transferred ones, and Lenox eye level was excluded (this host's core cannot load its tiles). `check_m3.py` on Kit is 45 passed / 1 failed / 3 skipped; the one failure is the mean-luma ordering (day 63.4, golden 49.1, dusk 35.3, night 35.0: the night mean is 35.0 against 30.9 in the earlier run with the same median; cause unverified, no control run) | M | M3 |
| 43 | Sky, atmosphere, clouds | `SkyAtmosphere`, volumetric cloud actor, captured sky light, aerial perspective (`UEClient.cpp:298-347`) | four clamped EXR domes built by `sky_presets.py` (day, golden, dusk, synthetic night glow) with azimuth sidecars; ACES, AO on; Unreal's default aerial perspective (scale 0.25, start 0.1 km) is on from the start as `/rtx/fog` extinction: 0.3 % opacity at 600 m and 0.8 % on the sky (`OV/env.py:36-50,208-209,614-660`; `README_M3.md` §1.3, §8.3) | **PARTIAL** | Each preset has its own sky, the dome rotates to the preset azimuth and a take's fog/aerial/atmosphere extinction is applied. Not reproducible on RTX raster (`README_M3.md` §8.3, §8.5): atmosphere scattering (the sky is a fixed texture), dynamic or volumetric clouds, cloud shadows (no cheap moving sun gobo on a distant light) and fog in-scatter, so far geometry darkens where Unreal hazes toward the sky colour (about 14 % at 600 m at the take's density). Open defect recorded in `README_M3.md` §8.5 and not fixed or verified here: `tools/usd/sky_presets.py` writes the night dome through `cv2.imwrite` (`sky_presets.py:88-95`) in RGB order, so Kit sees a bluish horizon instead of the warm glow | M | M3 |
| 44 | Night emission and lamps | `MPC_r1c.Night` drives lit windows, lamp heads and headlamps (`UEClient.cpp:424-429`; `docs/ue-client.md:156`) | `NightLayer` appends `out/usd/night/block_night.usda` (4,498 emissive material slots), switches 23 lamp-lens materials, and drives 64 `SphereLight` street lamps and 12 28° `DiskLight` beams from `env.night` (`OV/night.py`; `README_M3.md` §2b). Gains are Kit calibrations (`LAMP_GAIN=500`, `BEAM_GAIN=2000`, `WINDOW_GAIN=0.4`) | **PARTIAL** | Night runs now have lit windows, real street lights and headlamps. The beams are a uniform cone, not the browser's photometric low beam; the vehicle lens refresh after first draw is unmeasured; the lamp/beam pick is per layer and thrashes between far cameras | L | M3 |
| 45 | Rain | not drawn (docs `ue-client.md:157`) | not drawn | **PARITY** (shared gap) | `rain` changes nothing in either renderer | — | — |
| 46 | Fog / atmosphere from a replayed take | `env.fog`, `env.atmosphere`, `env.aerial`, `env.film`, `env.sun` applied (`UEClient.cpp:448-547`) | see row 10: `sun`, the `film` grade, vignette, grain and the fog/aerial/atmosphere extinction are applied (`OV/env.py:662-836`); `fog.inscatter`, `fog.volumetric`, `fog.vol_distance_m`, `atmosphere.mie_g`, `atmosphere.multi_scattering` and `atmosphere.ground_albedo` are reported unsupported with a reason. `check_env_host.py` 46/46 host-side; `check_m3.py --replay-look` (10 checks) on Kit ran the real `tools/core/replay.mjs --attach` against a **synthetic** take: 26 of 26 keys recorded, 6 unsupported | **PARTIAL** | A replay's sun, base exposure, grade, vignette, grain and fog extinction survive; its in-scatter haze and atmosphere phase do not (far geometry darkens instead of hazing). Fog opacity error against the extinction model: 0.007 mean over 30–600 m at density 0.0025, 0.021 at 0.01 with atmosphere; the plan over-states the sky's dimming (measured 0.066 and 0.146 against planned 0.295 and 0.450). A take's aerial of scale 1 starting at 6 km is reported as applying nowhere because the block ends near 3 km. No real take exists on this host (`/data0` is absent), so no real replay was compared with Unreal | M | M3 |
| 47 | `env.clock` (water, fountains, boats) | no clock evaluation in the plugin | no clock evaluation | **PARITY** (shared gap) | Static water/boats in both; the protocol says the renderer evaluates them | L | M6 |
| 67 | Env extras: real-time skylight, moon, clouds with shadows, Lumen quality | `skylight_realtime`, a moon directional light, volumetric clouds with `bCastCloudShadows`, and Lumen final-gather/scene/reflection quality overrides (`UEClient.cpp:304-336,366-380,512-519`) | a 5.44-lux shadowless moon when the sun is hidden (`OV/env.py:56-58,614-660`); four domes; `skylight_realtime=false` is reported equivalent (the dome is static) and `true` unsupported (`OV/env.py:696-701`); no volumetric clouds, no cloud shadows, no Lumen settings (RTX raster) | **PARTIAL** | The moon and the four skies exist. `skylight_realtime=true`, cloud shadows, volumetric clouds and Lumen final-gather/scene/reflection quality have no Omniverse equivalent and are recorded as not reproducible (`README_M3.md` §8.5); the tier table (row 3) is the nearest quality control and is not a Lumen mapping | — | M3 |

## 6. World content and coverage

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 48 | Terrain and ground meshes | near cell tables + far `GB_` ground packages, classes by mesh/package (`UEStreaming.cpp:154-289`) | 24 static USD tiles with Terrain/Asphalt/Sidewalk/Grass, far ring (`OV/scene.py:1-22`; scene layout doc) | **DIFFERENT-BY-DESIGN** (coverage tier) | Same kinds of surface inside the block; different coverage outside. Out of scope by decision (§14.1) | — | — |
| 49 | Buildings and streets | streamed 1 km block levels + cell tables, far shells, classes per component (`UEStreaming.cpp:1-20,101-289`) | static USD tiles, labelled prims (`scene layout doc`); the building prims also carry name/use/BIN/BBL attributes and the merged roof meshes a per-face `primvars:valdrada:buildingId` (`docs-vitepress/data/building-metadata.md:198-199`), read back with usd-core only: no renderer or label path reads them yet and no Kit read was run | **DIFFERENT-BY-DESIGN** (coverage tier) | Same visual content for the Harlem block; no new blocks as the camera moves. Out of scope by decision (§14.1) | — | — |
| 50 | Trees / vegetation | streamed with the block/far levels; class 17 from mesh names (`UEStreaming.cpp:418-452`) | tile point instancers; S2 measured 99–100 % correct tree pixels | **DIFFERENT-BY-DESIGN** (coverage tier) | Distribution is close; the instancer layout and LOD differ. Coverage out of scope by decision (§14.1) | — | — |
| 51 | Street furniture | streamed levels; per-kind classes from `classes.json` | tile point instancers; per-kind classes; rooftop clutter released | **DIFFERENT-BY-DESIGN** (coverage tier) | Same classes; rooftop clutter (34) is class 0 on Omniverse (uid budget). Coverage out of scope by decision (§14.1) | — | — |
| 52 | Far skyline | far chunks `L3..L6`, `B_`, `W_` packages; the far set changes with the camera and fades in (`UEStreaming.cpp:131-289`) | static far tiles under `/World/Far` (`OV/scene.py`; README_M0) | **DIFFERENT-BY-DESIGN** (coverage tier) | Both show a far ring, but UE's ring follows the camera and cross-fades; Omniverse's is fixed, so a route beyond the block sees the wrong skyline. Out of scope by decision (§14.1) | — | — |
| 53 | Water | far `W_` chunks classed 18 (`UEStreaming.cpp:268-275`) | far `Water` prims classed water; no boats/fountains (row 47) | **DIFFERENT-BY-DESIGN** (coverage tier) | Static water both; no animated water (shared gap, row 47). Coverage out of scope by decision (§14.1) | — | — |
| 54 | Landmarks and bridges | `LM_`, `LMB_`, `LMBR_` packages chosen per load set (`UEStreaming.cpp:166-289`) | only whatever the fixed 24-tile stage contains; no landmark manifest | **DIFFERENT-BY-DESIGN** (coverage tier) | A camera aimed at a landmark outside the block sees nothing near on Omniverse. Out of scope by decision (§14.1) | — | — |
| 55 | Ground classes (road, gutter, bus lane, sidewalk, plaza, footpath, grass, terrain) | ground meshes unlabelled, core fills from the simulation surface; markings read as road; no curb/marking class (`core/render.mjs:34-52`; protocol §11) | ground labels released in the session layer, core fills; **Curb, PaintWhite, PaintYellow keep their own classes** (`OV/scene.py:244-325`) | **DIFFERENT-BY-DESIGN** (Omni ahead) | Omniverse can produce curb and marking classes that UE cannot; the class histogram will differ at kerbs and paint | M (fill cost) | M2 |
| 56 | Cell/chunk streaming | full `render.load` implementation with levels, cell tables, fading and hysteresis (`UEStreaming.cpp:101-407`) | static stage; `render.load` answers pending and resident from Kit's status and loads nothing (`OV/kit_host.py:256-306`) | **DIFFERENT-BY-DESIGN** (coverage tier) | No cities beyond the block; no drive-through datasets. Out of scope by decision (§14.1) | — | — |
| 57 | World extent | five boroughs: 1 km blocks/128 m cells near, 1–8 km chunks far (docs `ue-client.md:152`) | 24-tile Harlem block + far ring (README_M0 "Coverage"; `docs-vitepress/explanation/omniverse-status-and-risks.md`) | **DIFFERENT-BY-DESIGN** (coverage tier) | Omniverse is a block-scale tier; routes that leave it lose near geometry. Out of scope by decision (§14.1) | — | — |
| 58 | Interiors | no evidence the plugin draws interiors; streamed content is building shells/storefront bands | no evidence the USD export draws interiors; tiles carry storefront bands | **UNKNOWN** | Neither can be relied on for indoor cameras | ? | — |

## 7. Runtime and performance

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 59 | Tick time, 1280×720 | measured 0.14–0.26 s per tick after a 2.4–2.5 s first tick, RGB + depth, low tier (`docs/ue-client.md:88`) | M0: p50 176 ms / p95 221 ms RGB+depth+semantic with renderer ground labels; with the core fill p50 1,276 ms / p95 2,806 ms; M1 vehicles p50 216 / p95 334 ms; walkers p50 184.2 / p95 185.8 ms (status doc:18-69) | **PARTIAL** | Different scenes, quality and GPU (UE measured on an RTX 6000 Ada 48 GB; Omniverse on an RTX 3090 24 GB): no like-for-like number. The Omniverse tail is acceptable for close cameras and **not** for high/far semantic cameras with the fill on | M (profiling) | M5 |
| 60 | Ground-fill cost scaling | not measured separately for UE; same core fill applies | measured 72.5 ms at 3 m top-down, 6,043 ms at 25 m, 8,305 ms at 80 m (status doc "Far-camera ground fill cost") | **PARTIAL** | A high semantic camera can miss a synchronous budget on Omniverse (and, by the same core path, on UE; UE numbers are absent) | M | M2 |
| 61 | Memory | renderer 13.1 GB RAM with two places; GPU 14.4 GiB low / 17.8 GiB high (`docs/ue-client.md:19-21`) | RSS flat at 16,414.72 MiB, GPU +0.72 % over the walker run (status doc:69) | **PARTIAL** | Same order of magnitude on different GPUs and scenes; no same-scene measurement | M | M4 |
| 62 | Cold start / first frame | renderer attaches ~15 s after launch; first tick 2.4–2.5 s (`docs/ue-client.md:86-88`) | first render can take minutes on a cold PSO/MDL cache (~7.3 min S3, ~13 min M0); warm runs 1.26 s first capture (README_M0; status doc "Cold start"). Through the launcher `tools/usd/omniverse/run_omniverse.py` one recorded session read `READY in 9:31` (stage open 535.7 s), first tick of the quickstart 47 s, **command to first frame 631 s (10:31)**; two earlier runs read `READY in 9:36` and `12:45`, and the first capture took 3:06 in one session (`docs-vitepress/how-to/run-omniverse-renderer.md` "Expected timings") | **PARTIAL** | Operational: Omniverse needs a warm cache for interactive use, and the launcher makes the wait visible but does not shorten it | M | M5 |
| 63 | `render_mode` reachability | protocol supports it; the API advertises it | protocol parser supports it, and the API now copies `render_mode`/`samples_per_pixel` onto the spawned RGB sensor (`client/src/api/bridge.js:362-364`, working tree, not yet committed) and sends them as the capture's `mode`/`spp` (`bridge.js:793-795`; `core/api/render.mjs:450-452`) | **PARITY** | Setting `render_mode="pathtrace"` reaches both clients through the Python API; each answers with its own path tracer (row 40). Before this change the attribute was dropped at spawn on every backend | — | — |

---

## 7.1 Additional rows: UE capabilities missing from the first matrix

Rows 64–70 are inserted in the feature tables above. The two runtime/ops rows are listed here because neither belongs
to a feature table:

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 71 | Operations flags | `--offscreen` / `-ValdradaNoView`, `--gpu N`, `--renderer-only --core-host`, `-ValdradaDenoiser=cpu, gpu or rdg`, streaming CVars raised for loads, PSO precache boosted (`docs/ue-client.md:93-108`; `UEClient.cpp:59-110`) | always headless; `--host/--port` point at a core; `--gpu N` sets Kit's `/renderer/activeGpu` (`OV/kit_host.py:631-632,709-710`) and the hello names the GPU (`OV/protocol.py:138-171`); `--quality` (row 3); the launcher `tools/usd/omniverse/run_omniverse.py` starts the core and the renderer container, with `--attach` for a renderer only, `--status`, `--stop`, `--timeout`, `--force`, and Kit flags after `--` (`run_omniverse.py:34,693-709`); no denoiser flag (the path tracer's denoiser is a per-capture field, row 40), no streaming CVars or PSO precache (static stage) | **PARTIAL** | Deployment is closer to Unreal's: pick a GPU, attach a renderer alone, one command for core plus renderer. Still missing: a choice of denoiser (OptiX only) and the streaming/PSO knobs. `--gpu 0` was exercised in one Kit session; other indexes were not | S | M5 |
| 72 | Hub tier and multi-renderer serving | the hello's `tier` selects the core's streaming parameters, not only quality (`core/render.mjs:321-330,488-489`); `serving()` routes each group to the renderer serving the most outputs, so several renderers can attach to one core (`core/render.mjs:409-416`) | the hello's `tier` is `--quality` (`OV/kit_host.py:816-817`) and reaches the core. Two renderer clients attached to one real core were tested with synthetic renderers and no Kit: each hello's tier arrives, `serving()` sends a group to the renderer serving the most of its outputs or to the only one that serves it, and a tie stays on the first without splitting the capture (`check_ops_host.py`, 39/39). Never run with two Kit renderers (one Kit process at a time on this GPU) | **PARTIAL** | The tier now steers the load set; multi-renderer routing is covered by a synthetic test only | S | M6 |

---

## 8. The gaps ranked by impact on dataset users

Impact is scored for someone generating training/evaluation data through the Python API (not for a viewer): 5 = blocks
a whole dataset family, 1 = cosmetic or edge case.

| rank | gap | impact | why |
|---|---|---|---|
| 1 | Instance-label residuals: exact amodal semantics and the instance-plane cost (rows 33, 35) | **3** | Visible instance, boxes, keys and 3D pose are delivered (M2 part 1), so object-level datasets can now be generated. What remains is UE-exact amodal/occlusion (off by default; the opt-in is a projected cuboid) and the measured +124.9 ms (true p95) instance cost, which is 4.2× the +30 ms target and limits throughput but not correctness |
| 2 | Environment residuals that RTX raster cannot reproduce (rows 10, 42–44, 46, 67) | **2** (was 3, earlier 5) | M3 closed the main gap (four presets, per-camera exposure, night windows, 64 street lamps and 12 beams). Since 2026-12-10 a replay's sun, exposure, grade, vignette, grain and fog extinction are also applied, and `dome_k` is fitted on four views instead of one. What remains is not reproducible on RTX raster: fog in-scatter, atmosphere scattering, dynamic clouds and cloud shadows, real-time sky light, Lumen knobs, and rain (a shared gap). One open check: the mean-luma ordering fails on Kit (day 63.4, golden 49.1, dusk 35.3, night 35.0; cause unverified, row 42) |
| 3 | Streaming and coverage beyond 24 tiles (rows 7, 48–54, 56, 57) | **decided out of scope** | Owner decision (§14.1): streaming and whole-city coverage are not planned, so these rows are a coverage-tier difference, not open work. A route that leaves the block still loses near geometry. The pending/resident report (rows 12, 66) is a separate report-quality gap: it now follows Kit's file loads but cannot count shader compiles |
| 4 | Ground-fill cost and semantic parity at kerbs and roofs (rows 32, 55, 60) | **4** | A high or far semantic camera costs seconds per tick with the fill (row 60, unchanged); the class histogram differs from UE at curb/paint and at roofs (rows 32, 55). Both limit dataset throughput and label comparability. The `depth_max` and sky-rule difference is closed (rows 31, 32) |
| 5 | No trains (row 24) and unlit signals (row 25) | **4** | Missing actor classes and missing state changes; a camera on the elevated line or at a junction is visibly wrong. Signals are a shared gap; trains are Omniverse-only |
| 6 | Walker body distribution differs (rows 26, 69) | **4** | Rocketbox vs UE's default photoreal crowd is a distribution shift between backends, and the MetaHuman terms mean it cannot be fixed by copying UE's bodies. It must be a stated product decision; the fair target is UE `--pedestrians procedural` plus capsule fallback |
| 7 | Path-trace and guide residuals: a different path tracer, half-resolution albedo, no Unreal comparison (rows 37, 40) | **2** (was 3) | Path-traced RGB, `spp`, denoise and the albedo/normal guides now exist on Omniverse and are reachable from the Python API (rows 37, 40, 63). What remains is that the images are not Unreal's: RTX with OptiX against Unreal's tracer and denoiser, `spp` rounded up to 32-sample frames, albedo at half resolution, and no measurement of noise or bias against Unreal |
| 7b | Glass look (row 68) | **3** | Unchanged from the earlier ranking: appearance-only |
| 8 | Lamp state after first draw (rows 20–21) | **3** | A recycled pooled car can keep a stale lamp state for its whole life; brake/blinker labels in RGB are wrong even when geometry is right, and a siren may never flash |
| 9 | Depth precision/far limit beyond 1000 m (row 31) | **closed 2026-12-10** | The one-frame-late risk was resolved earlier (`check_step0.py`), and `depth_max = min(far, 1000)` is now the rule on both clients (Kit: `far` 20000 gives 1000). Per-pixel depth agreement with Unreal was never measured (§12) |
| 10 | Protocol edges still open: tiled captures above 4096 not yet run on Kit, launcher and denoiser knobs (rows 2, 41, 71) | **2** | Size acceptance up to 8192² is in code but host-tested only. Error codes, `warm` and the timing keys (rows 15, 64, 65) were measured on Kit and are closed. The false `amodal` declaration and mixed-output error reporting were fixed earlier (rows 1, 4, 9, 39) |
| 11 | `tier`/quality control effect unmeasured and multi-renderer serving host-tested only (rows 3, 72) | **1–2** (was 2) | `--quality` now selects a tier on Omniverse and reaches the core's load parameters, but its effect on the image and tick time has not been measured, and routing between two renderers was only tested with synthetic ones |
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
| **P3 Streaming and coverage — out of scope by owner decision (§14.1)** | M4 | new `stream.py` (city index, tile payload load/unload, hysteresis), `scene.py` (`fit_semantic_budget`, `release_ground_labels`, `release_recorded_sim` rerun on every tile load), `kit_host.py` (stage open; P1 owns), new `check_m4.py`, export tooling | **yes (after P1; not after P2)** | P4, P5 | none planned; it would have closed 7, 12, 48–52, 54, 56, 57, 61, 66 |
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

P3 is out of scope by owner decision (§14.1). Without P3 the five minima sum to **190 engineer-days** (262 − 72). P1b and P2
are now largely in code (§9 P1 and P2 status), so the remaining row-sum work is P4 (not recorded here), P5 and the Kit
validation of the tiled captures.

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

**P1b status (2026-12-10).** The protocol edges are in code and, except the tiled path, measured on Kit
(`out/spikes/outputs_parity/`): `depth_max = min(far, 1000)` and Unreal's sky rule (rows 31, 32), `bad_request` for a
malformed or missing camera (row 15), Unreal's timing keys (row 64), `warm` and the cut rule (row 65), the albedo and
normal guides (row 37), path tracing (row 40) and the hello class table. Open: captures above 4096 are tiled but have not
run on Kit (rows 2, 41), and the ground-fill envelope (row 60) is unchanged.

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
   *Status 2026-12-10:* `depth_max`, `bad_request` and the 8192 ceiling are in code. A request above 8192 is clamped to
   8192 as Unreal's is (`OV/capture.py:383-386`), not rejected; the tiled render above 4096 has not run on Kit.
9. `timing` exposes `exposure_ev` (when RGB) and a per-plane split compatible with row 64; `warm` and `burst` are
   honoured (16 frames on a cut, 1 otherwise; all in one tick for a burst), and `denoise` is accepted and either
   applied to the path tracer or explicitly documented as a no-op for raster.
   *Status 2026-12-10:* `exposure_ev`, the per-plane split and `warm` were measured on Kit (rows 64, 65). `burst` is
   echoed and changes nothing; `denoise` acts on the path tracer only (row 40).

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

**Status (2026-12-10).** Implemented and measured on Kit (`README_M3.md`): the four presets, a dome per preset, the moon,
ACES, per-camera exposure, night emission and, since 2026-12-10, the replay look (`README_M3.md` §8). `check_m3.py` on Kit
is 45 passed, 1 failed, 3 skipped (50 checks); the failure is acceptance 1's mean-luma ordering (night mean 35.0 against
dusk 35.3, cause unverified). Acceptance 7: the moon exists; `skylight_realtime=true`, volumetric clouds, cloud shadows and
the Lumen knobs are not reproducible on RTX raster (rows 43, 67). Acceptance 6 still has no Unreal reference.

### P3 — Streaming and coverage

**Out of scope by owner decision (§14.1, recorded 2026-12-10).** Streaming, cell, chunk and landmark parity and whole-city
coverage are not planned. The text below is kept as the record of what was scoped, not as open work. Rows 7, 48–54, 56
and 57 are classed DIFFERENT-BY-DESIGN (coverage tier).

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
4. **P1b protocol/depth/ground/timing — in code (2026-12-10); the Kit run of tiled captures is open.** Hello class table,
   `bad_request`, depth and sky rule, size and error codes, timing and warm fields are measured on Kit except the tiled
   path; the ground-fill cost (row 60) is unchanged. This can overlap P1a's tail.
5. **P2 environment — done (M3 plus the replay look, 2026-12-10).** The AgX LUT question is closed by the owner's ACES
   decision (§14.4); the remaining differences are the not-reproducible items in rows 43 and 67 and the failing mean-luma
   check (row 42).
6. **P3 streaming — out of scope by owner decision (§14.1).** Not planned; rows 7, 48–54, 56, 57 are coverage-tier
   differences.
7. **Final run of tests (a)–(g)** and P5's live gate.

Remaining for one engineer: the Kit run of the tiled captures (rows 2, 41), P1a's amodal decision and instance-cost bar,
P5's live gate, and P4 (not recorded here). The earlier figure of about 52 weeks at the minima counted P3 (72 of the 262
minimum days) and P1b/P2 as unbuilt; both counts are out of date.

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
   This was P3's step 0; P3 is out of scope by decision (§14.1), so the question matters only if that scope changes.
10. **`render_mode` through the Python API — resolved in the working tree (not committed).** `spawnSensor()` now copies
    `render_mode` and `samples_per_pixel` (`client/src/api/bridge.js:362-364`) and both clients receive them (rows 40, 63).
11. **Tiled captures above 4096 on Kit.** Host tests only. Open: RTX's handling of the vertical aperture offset sign
    (`OV/capture.py:234`), the seams, 2048² against 8192² agreement, and the real GPU headroom for a 4096² tile (the guard
    is an estimate of 450 MiB per megapixel, `OV/capture.py:77`). Rows 2, 41.
12. **Effect of the `--quality` tiers.** The settings are written and read back; their effect on the image and the tick
    time was not measured (row 3).
13. **Shader-compile visibility.** Kit 106.5 exposes no PSO or shader-compile counter (`OV/kit_host.py:131`), so
    `compiling` counts files and a bounded streaming window only; a long real asset load is covered by the host check
    only (rows 12, 66).
14. **Replay look against a real take and against Unreal.** Measured only with a synthetic take (no takes exist under
    `/data0` on this host). In-scatter, atmosphere phase, clouds and cloud shadows are not reproducible; the grain
    calibration is about 40 % low and the fog plan over-states the sky's dimming (rows 10, 43, 46).
15. **Night mean-luma ordering.** `check_m3.py` fails its mean ordering (night 35.0 against dusk 35.3; the night mean was
    30.9 and its metered EV −0.35 before, now +0.09 with the same median). The cause is unverified; `README_M3.md` §8.4
    names the default aerial fog and the disabled post effects as the changes that could touch the night frame, and no
    control run was made (row 42).
16. **Value agreement with Unreal.** Depth values, albedo against base colour, path-traced noise and bias, and timing
    values were compared only as code rules, never as captures (rows 31, 37, 40, 64; §12).

---

## 14. Decisions needed from the owner

1. **P3 scope — decided, recorded 2026-12-10: streaming stays out.** The owner's decision is that the tile export is
   sufficient, with no cell, chunk or landmark parity with Unreal
   (`docs-vitepress/explanation/omniverse-status-and-risks.md`, "The owner's decisions"), and that streaming and
   whole-city coverage are not planned. Rows 7, 48–54, 56 and 57 are therefore **DIFFERENT-BY-DESIGN** (coverage tier),
   not open work, and P3 is not in the plan. Row 55 (ground classes) is not a streaming row and keeps its own
   classification; rows 12 and 66 (the pending/resident report) stay open as report-quality rows.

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

4. **AgX look vs ACES — decided 2026-12-07: ACES.** UE applies an AgX film look (`M_bx_film`, `UEClient.cpp:338-346`);
   Omniverse applies ACES (`scene.py:446`) and Kit has no AgX tonemapper [INFERENCE]. The owner chose ACES for the
   Omniverse client (`docs-vitepress/explanation/omniverse-status-and-risks.md`, "The owner's decisions"), so the UE
   comparison is a documented look delta and P2's acceptance 2 and 6 do not depend on AgX.

5. **SDK name — decided, recorded 2026-12-10.** The Python package is `spatialtwin` (0.3.0). `import valdrada` still works
   as a deprecated alias, the product name stays Valdrada, and the wire protocol keeps its name `valdrada.render/0`
   (`OV/protocol.py:19`). This matrix names the API package `spatialtwin`.
