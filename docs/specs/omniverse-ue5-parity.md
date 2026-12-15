# Omniverse ↔ Unreal Engine 5 renderer parity (final state 2026-12-11)

> **Change note 2026-12-11 (final state).** The actor rows (16, 20, 21, 24, 27, 68, 69) were rebuilt after the 2026-12-10
> round: vehicle boxes for kinds without a prototype, lamps by one merged lens mesh per vehicle, trains, the walker height
> rule, a run clip, the capsule stand-in and opaque vehicle glass. Tiled captures above 4096 (rows 2, 41) now have a Kit
> run: the cold-start `check_outputs_parity.py` passed 97/97 on a quiet GPU, including 8192² in 4 tiles. The default
> anti-aliasing is FXAA (row 20). On the final code `check_m3.py` reads 47 passed / 0 failed / 3 skipped (row 42; the two
> earlier failures are closed), `conformance_api.py --no-large` 34 PASS / 0 FAIL / 2 UNSUPPORTED / 1 SKIPPED, Unreal's
> `e2e_api.py` and `e2e_check.py` pass unchanged, all 22 `PythonAPI/examples` exit 0, and the actor sections pass with no
> stuck night lens in 36 car-cycles: all **dev-session** runs on a shared GPU, not cold starts. The final cold-start
> acceptance re-runs were **not made** because the RTX 3090 is shared with other work (§15 lists what was never run as a
> cold start); the earlier quiet-GPU results stand as the accepted evidence. **Update 2026-12-13:** the owner reversed the
> 2026-12-10 decision that put streaming out of scope, and whole-city coverage was built as the opt-in `--stream` mode
> (commit `2b5e61d`). Rows 7, 48–53 and 57 are now **PARTIAL** (stream mode, opt-in); rows 54 and 56 stay
> **DIFFERENT-BY-DESIGN** because Omniverse streams tiles, not cells, chunks or landmark packages; row 55 is not a streaming
> row. The default scene and the parity gates above are still the 24-tile block; stream mode was run on Kit at seven
> places (`out/spikes/stream/`), and the parity gates were measured on the block, not in stream mode. The Python
> package is `spatialtwin` (`valdrada` stays as a deprecated alias; the product is still Valdrada, §14.5). Nothing was
> compared against a running Unreal; Unreal rows are read from the plugin source.

**Where each number was measured.** Rows name their source with one of three labels. *Cold, quiet GPU* is a cold-start
Kit run on a GPU that nothing else used; it is the accepted evidence. *Dev session* is the persistent Kit of
`renderer/kit_session.py` (`docs/reports/README_dev_session.md`): the code path and the stage state
match a cold start, but caches and allocator state are warm and the GPU was shared, so it is functional evidence only.
*Host* is a `usd-core`/numpy check with no Kit. A dev-session run is valid only on a session whose health probe is `ok`:
every run on a session in the black-raster state (before the 2026-12-11 fix, `docs/reports/README_dev_session.md`)
is void. The logs are in `out/kitgate/` (gate table `RESULTS.md`) and
`out/spikes/actors_parity/NOTES.md` and `FINAL.md`; both directories are gitignored.

A feature-by-feature comparison of the two renderer clients of `valdrada.render/0`, written from the Python API user's
point of view: what a script using `sensor.camera.*`, `world.get_semantic_classes()`, `world.wait_until_loaded()` and
`world.set_weather()` observes. The reference client is the Unreal plugin
`ue_client/ValdradaUE/Plugins/ValdradaRender/Source/ValdradaRender` (release line 0.7, docs `docs/ue-client.md`); the
candidate is `renderer/valdrada_omni` (docs `docs/reports/README_M0.md`, `docs/reports/README_M1.md`, `docs/reports/README_M1_walkers.md`,
`docs/reports/README_M2.md`, `docs/reports/README_M3.md`, `docs/reports/README_conformance.md`; checks `check_m1.py`, `check_step0.py`, `check_m2.py`,
`check_m3.py`, `check_outputs_parity.py`, `check_actors_parity.py`;
`docs/explanation/omniverse-status-and-risks.md`). The core hub (`core/api/render.mjs`) is the same for both
and is cited only where its routing or defaults make a difference. Citations of `OV/*` files name the symbol that holds
the behaviour, because line numbers drift.

Earlier revisions, for the record: 2026-12-06b corrected rows 6, 15, 20–21, 24, 26–27, 32, 40–42 and 52, added rows
64–72, the reference-free test set (§11) and the owner decisions (§14). 2026-12-06c (M2 part 1) made the hello serve
`rgb`, `semantic`, `instance`, `depth` and `labels` from one render product; its instance-cost figure (+124.9 ms) has
since been re-measured (§9 P1). 2026-12-07d (M3) moved rows 10, 38, 42–44, 46 and 67 from **MISSING** to **PARTIAL**; its
`check_m3.py` result (33 passed / 0 failed / 3 skipped) and `check_env_host.py` 24/24 were the figures at that revision
and are superseded by §9 P2 (`check_m3.py` 47 passed / 0 failed / 3 skipped on the final code, 2026-12-11; `check_env_host.py` 46/46). 2026-12-10
(parity round 2) updated the outputs, protocol, operations and replay-look rows.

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
- `OV/capture.py` = `renderer/valdrada_omni/capture.py`, and likewise `scene.py`, `kit_host.py`,
  `pools.py`, `walkers.py` → `walker_pool.py`, `writers.py`, `actors.py`, `client.py`, `protocol.py`, `link.py`
- `core/render.mjs` = `core/api/render.mjs`

---

## 1. Handshake and declarations

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 1 | `render.hello` `outputs` | `rgb`, `depth` always; `semantic` if the material loaded; `instance` + `labels` if the id material loaded (`UEClient.cpp:213-217`) | fixed `rgb`, `semantic`, `instance`, `depth`, `labels`; the Kit host passes `outputs=list(SERVED)` (`OV/capture.py`; `OV/kit_host.py`) and all five come from one render product (`docs/reports/README_M2.md`) | **PARITY** | Every documented camera group is served; a hypothetical unserved output still fails visibly with `needs_renderer` (`World.tick`, wheel 0.2.0). `amodal` is declared separately (row 4) | — | M2 |
| 2 | `max_size` | declares `3840 × 2160` (`UEClient.cpp:218-219`) but accepts captures up to `8192 × 8192` (`UECapture.cpp:28-29`) | declares `3840 × 2160` (`protocol.DEFAULT_MAX_SIZE`) and accepts each side up to `8192` (`protocol.ACCEPT_MAX_SIZE`, applied by `Capturer._clamp_size`). A side above 4096 is rendered as equal tiles of at most 4096 per side (`TILE_MAX_SIDE`, `tile_grid`, `Capturer._capture_tiled`), each with its part of the film window, and stitched: depth, semantic, albedo, normal and instance planes are pasted exactly and the labels are computed on the stitched instance plane. A tiled capture that asks for `rgb` answers `bad_request`; a GPU-headroom guard (`gpu_headroom_error`, `Capturer._check_gpu_headroom`) answers `internal` when one 4096² tile cannot be allocated | **PARITY** | Non-RGB sensors up to 8192² are accepted on both clients, and RGB is forced to the server's `--res` on both (`bridge.js:356`). **Run on Kit (cold start, quiet GPU, `check_outputs_parity.py` 97/97, `out/kitgate/P3_outputs_parity.log`, 2026-12-10):** 1920×1080, 3840×2160, 4096², 5120² and 6144² all answered (9.7–14.7 s wall each, the first capture at each size creating its product); 8192² answered in 4 tiles of 4096² in 15.9 s of capture time (22.3 s wall) with 9.8 GiB of GPU memory in use; against a direct 2048² capture of the same view the depth of the 4×4 block means differs by 0.007 % at p99 and semantic agrees on 99.993 % of blocks; along the vertical and horizontal tile borders the depth p99 is 0.067 % and 0.000 % and semantic agreement 99.837 % and 100.000 %. The sign of the vertical aperture offset (`TILE_V_OFFSET_SIGN = -1`) is confirmed: 1280×720 rendered as four 640×360 tiles equals the untiled capture (depth within 0.5 % on 99.74 % of pixels on the avenue view and 99.63 % on a top-down view; a flipped sign would swap the tile rows). **There is no real tile seam:** at 4096², the difference band along the tile borders is as large between two untiled captures as between tiled and untiled (normal band 1.795 against a render-to-render floor of 1.470 and a neighbouring ring of 1.815, 8-bit levels; albedo 6.92 against 4.18 and 6.59; depth within 0.5 % on 97.9 % of the band against 98.4 % untiled-against-untiled), because the band holds the image centre's edges, whose pixels change between renders (RTX frame noise). Earlier runs: A2 (95/97) failed two seam checks under the first criterion, which had no render-to-render control; S2 (90/92) and S1b (91/97) ran beside other GPU jobs, where the guard refused tile products and the idle-release check was not logged in time. Measured before tiling (`Capturer` constants `GPU_MIB_PER_MPX`, `GPU_ANNOTATOR_MIB_PER_MPX`, RTX 3090): one product costs 10,271 MiB at 1920×1080, 12,410 at 3840×2160 and 15,976 at 4096²; 6144² as one product ran out of device memory and killed Kit. The guard is an estimate (450 MiB per megapixel plus 96 for the instance annotator and 48 for each guide; measured 72.5 and 42.2) and sees only memory in use when it runs: under 15.7 GiB of foreign GPU use it refused products that no longer fit (`conformance_sizes.py` delivered 4 of 11 sizes in that shared-GPU run), and one dev-session Kit that had been reloaded 17 times died with `ERROR_OUT_OF_DEVICE_MEMORY` in an 8192² tile the guard had approved. Cold-start runs on a quiet GPU did not fail | — | M2 |
| 3 | `tier` / quality | `--quality low / medium / high / cinematic` applies `Data/tiers.json` console variables (`UEClient.cpp:77-78,129-176`) | `--quality low / medium / high / cinematic` (default `high`) writes one table of RTX settings per tier (AO, indirect diffuse, reflections, texture mip ceiling and streaming budget, `rt_subframes` 1/2/2/4; `QUALITY_SETTINGS`) and reads them back (`apply_quality`); `high` is Kit 106.5's own state and **writes nothing** (Kit has AO, indirect diffuse and reflections on and `maxMipCount` 15; its sample, bounce and streaming-budget keys are unset, and writing the table's numbers for them lowered the night frame's raw median by 0.15 EV, `docs/reports/README_M3.md` §8.4); the hello's `tier` is that value; `--quality-flag` re-applies a tier from a file for A/B runs without changing the hello | **PARTIAL** | Both clients have the same four tier names and `--quality` has an effect on both. The Omniverse table is our own choice of RTX keys that follows the direction of Unreal's tiers (low and medium switch off AO, GI and reflections), not Unreal's values, and **its effect on the image or the tick time has not been measured**: no artifact holds an A/B run. Covered: the write and readback (`check_ops_host.py` 43/43, host) and Kit sessions at the default `high`, which writes nothing. Kit 106.5 has no render-target scale, so Unreal's resolution budget has no counterpart. The hello's tier also selects the core's streaming parameters (`core/api/render.mjs:488-489`; row 72) | S (measure) | M6 |
| 4 | `amodal` declaration | `true` only when the id material exists (`UEClient.cpp:221`) | `false` by default (`render.hello` in `docs/reports/README_M2.md`; `OV/kit_host.py`); `true` only with `--amodal-cuboid` (`OV/kit_host.py`), which adds projected-cuboid fields (`OV/labels.py`) | **PARTIAL** | A default Omniverse host accepts an `amodal` request but emits no `amodal_bbox`/`occlusion` (documented default); the opt-in is a geometric approximation, not UE's scene-hidden second pass. The exact semantics remain owner decision 3 | M | M2 |
| 5 | `ground_classes` | field not sent; the core's default for `renderer: "unreal"` is fill (`core/render.mjs:53-62`) | field absent by default, so the core fills for `renderer: "omniverse"` too (`core/render.mjs:53-62`); opt-out sends `"renderer"` (`OV/scene.py`) | **PARTIAL** | Ground classes are comparable by default; only Omniverse can hand ground labelling back | — | — |
| 6 | hello answer tables | consumes classes, `vehicle_kinds`, `train_kinds`, env, view and load (`UEClient.cpp:250-296`) | consumes `classes` for the label block and `vehicle_kinds`/`walker_variants` for sizes (`OV/kit_host.py`; `OV/client.py`); applies the hello's `env` through `EnvApplier.apply` before the first draw (`OV/kit_host.py`); parses `view`, `train_kinds` and `load` into `HelloResult` (`OV/protocol.py`), keeps `view` and `train_kinds` on the host and logs them (`OV/kit_host.py`); the load set is answered by `on_load` (row 12) | **PARTIAL** | Kinds, variants, the label class table, the initial environment and the load set come from the hello. The `view` is stored and logged but not applied (no window; row 11, by design). `train_kinds` is handed to the vehicle pool (`OV/kit_host.py`); what the pool does with it is actor work and is not recorded here | S | M2 |

## 2. Messages and lifecycle

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 7 | `render.load` | resolves cells, `cells_missing`, chunks, fading, landmarks to block levels, cell tables and far packages; streams in/out with a city manifest (`UEStreaming.cpp:101-289`) | default: answers every load set with Kit's own status: `pending` is the files still loading plus a bounded streaming flag, with a `resident` block (row 12); it opens no new geography because the 24-tile stage is already open (`OV/kit_host.py`). Opt-in `--stream`: the hello's `load_cameras` makes the core add the cameras' x/z to `render.load` (`core/api/render.mjs`), and the client turns them into tile payloads to load and unload (`valdrada_omni/stream.py`); the cell, chunk and landmark lists are not used | **PARTIAL** (stream mode, opt-in) | In stream mode a camera that moves gets new geography after minutes for a fresh place; in the default scene it sees the same block. Reversed 2026-12-13: streaming had been out of scope by owner decision (§14.1) | — | — |
| 8 | `render.state` | decodes adds/removes, env, view and the ATRK block; draws vehicles, walkers, trains (`UEActors.cpp:306-475`); train cars are drawn without a class or id copy (`UEActors.cpp:430-454`) | decodes adds/removes, signals, env, view and the block (`OV/actors.py`); draws vehicles (`VehiclePool`), walkers (`WalkerPool`) and train cars (`TrainPool`), not signal lenses (`OV/pools.py`, `OV/walker_pool.py`, `OV/trains.py`) | **PARITY** (state) | Road-user poses, ids and kinds arrive identically; what is drawn differs in the details of rows 16–27 and 68–69, and signal lenses are not lit on either client (row 25) | — | — |
| 9 | `render.capture` | accepts `rgb`, `depth`, `semantic`, `instance`, `labels`, and unofficial `albedo`/`normal` (`UECapture.cpp:50-56`) | accepts the five documented outputs and the unannounced `albedo`/`normal` (`capture.SERVED`, `capture.GUIDES`); only an unknown output rejects the whole capture, with `unsupported_output` (`Capturer.__call__`; measured in section B of `check_outputs_parity.py`, `out/kitgate/P3_outputs_parity.log`) | **PARITY** | Every documented API camera is served, separately or in a mixed group, and so are UE's unannounced denoiser guides. The guides' content differs (row 37) | — | M2 |
| 10 | `env` application | four time-of-day presets, sun, night MPC, fog, atmosphere, aerial, film, skylight (`UEClient.cpp:391-547`) | the hello and every state apply the preset (sun, moon, one dome per preset, base EV) and `night` emission (`OV/env.py`). A replay's look goes through `_apply_look` (`OV/env.py`): `sun` (×136 to Kit lux, direction kept when omitted) and `film.Expo`/`Sat` directly; `film.Con/Blk/Wht/Hi/Warm/TintG` as a per-channel fit of the page's grade to `/rtx/post/colorcorr`; `Vig` and `Grain` as the `/rtx/post/tvNoise` vignette and grain (`OV/env.py`); `fog`, `aerial` and `atmosphere` as `/rtx/fog` distance fog, extinction only (`OV/env.py`); `skylight_realtime=false` as equivalent and `true` as unsupported (`OV/env.py`). Every key ends in a recorded state (applied, approximated, equivalent or unsupported, with a reason), carried in each capture's timing block as `env_look_applied` and `env_look_unsupported` (`OV/env.py`). `rain` is parsed, not drawn | **PARTIAL** | `world.set_weather(time_of_day=...)` changes the image and the exposure fields, and a replay's sun, exposure, grade, vignette, grain and fog extinction are reproduced approximately. Not reproducible on RTX raster (`docs/reports/README_M3.md` §8): fog in-scatter and volumetric fog, `atmosphere.mie_g`, `multi_scattering` and `ground_albedo`, and a real-time sky-light capture; rain stays undrawn on both clients. Measured on Kit with a **synthetic** take (no real take exists on this host): grade, mean absolute difference between Kit and the page's formula 4.64/255 against 8.41/255 ungraded (frame noise 3.29); vignette profile mean error 0.049; grain added std 0.0114 against 0.0081 calibrated, so the calibration is about 40 % low; fog opacity error 0.007 (density 0.0025) and 0.021 (density 0.01 with atmosphere) (`docs/reports/README_M3.md` §8.2–8.4) | M | M3 |
| 11 | `view` application | moves the server-window camera (`UEClient.cpp:435-446`) | ignored (no window; no reference in the client) | **DIFFERENT-BY-DESIGN** | No API-visible effect; the view is not a sensor | — | — |
| 12 | `render.loaded` / pending | counts pending levels, cell tables, PSOs and shader jobs; reports real `pending` and `resident {levels, cells, levels_pending, cells_pending, compiling}` (`UEStreaming.cpp:354-407`) | `pending` is `compiling` = the files Kit is still loading (textures, MDL, sublayers, from `get_stage_loading_status`) plus Kit's streaming-busy flag, the latter counted only after this renderer has received a capture and for 2 s after it (`kit_host.kit_load_status`, `Host.load_report`, `Host.on_load`); `Host.refresh_load` re-sends `render.loaded` while the count is above 0. Host check `check_ops_host.py` 43/43 (assets 2 → pending 2; streaming alone → 0 before any capture). One Kit session, attached at `pending 0`: `world.wait_until_loaded()` with no prior tick returned in 0.37 s | **PARTIAL** | `world.wait_until_loaded()` waits for Kit's file loads instead of always answering 0. Kit 106.5 exposes no PSO or shader-compile counter, so a pipeline compile is not counted and a first capture can still take 47 s to 3 min (row 62). The streaming flag was removed from the attach-time count after it held `pending 1` for about 95 s on a renderer that had not captured yet; that Kit session had no file loads in flight, so a long real asset load is covered only by the host check | M | M5 |
| 13 | Async and sync modes | no mode branch; draws the latest state and answers each capture | same (`OV/client.py`) | **PARITY** | Both behave the same under `world.apply_settings(synchronous_mode=...)` | — | — |
| 14 | Capture timeout / exit | no client-side timeout; core enforces 180 s (`core/render.mjs:24`); pending captures answered `renderer_exiting` on exit (`UELink.cpp:238-268`) | same core timeout; `renderer_exiting` from `link.cancel_pending` (`OV/link.py`) | **PARITY** | Same failure code and no silent hang on shutdown | — | — |
| 15 | Error codes | `bad_request` for a capture without a camera, `unsupported_output`, `internal`, `renderer_exiting` (`UECapture.cpp:36,54,402-420`) | a capture without a camera block, a `pos` or `quat` that is not 3 or 4 finite numbers, a zero quaternion or a projection that cannot render raises `BadRequest` (`parse_camera`) and is answered `bad_request`; an unknown output is `unsupported_output` (`Capturer.__call__`); anything else the renderer fails at, a GPU out-of-memory refusal included, is `internal` (`RendererClient._on_capture`; `Capturer._check_gpu_headroom`); `renderer_exiting` from `link.cancel_pending`. Measured on Kit through a protocol proxy (cold start, quiet GPU, section B of `check_outputs_parity.py`, `out/kitgate/P3_outputs_parity.log`): two captures without a camera, a short `pos`, a NaN, a zero `quat` and a missing `quat` all answered `bad_request`, an unknown output `unsupported_output`, and the next capture was served | **PARITY** | A malformed capture reports the same code on both clients and no longer renders from the origin. Message wording differs; Unreal's codes were read from source, not captured | — | M2 |
| 66 | `render.loaded` resident detail | levels, cells, levels_pending, cells_pending, compiling (`UEStreaming.cpp:395-401`) | `levels` (the stage's tile prims), `cells`, `chunks`, `levels_pending`, `cells_pending`, `compiling`, `tiles` and, while Kit reports one, a `status` message (`OV/kit_host.py`). `levels_pending` and `cells_pending` are constant 0 in the default scene (the stage is static and has no cell tables); with `--stream` they count the tiles still to load or hide and the key set adds `far`, `night`, `buildings`, `uids`; `compiling` is row 12's count. Kit log of the one Kit session: `resident levels 24 cells 0 levels_pending 0 cells_pending 0 compiling 0` | **PARTIAL** | The key set matches Unreal's, so a loader can read it. Two of the five numbers are constants and `compiling` has no shader part, so a loader still cannot tell a shader-bound wait from an idle renderer | S | M5 |

## 3. Actors

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 16 | Vehicle bodies, all fleet kinds | instanced meshes per kind from `/Game/Client/Fleet`, box fallback per kind, every hello kind registered (`UEActors.cpp:157-278,375-384`) | USD prototypes under `out/usd/vehicles`; a kind the hello lists but no prototype layer exists for is drawn as a box of the hello's `size` (width, height, length; Unreal's default 1.9 × 1.5 × 4.6 m without one), footprint origin and +Z forward, painted with the add record's colour (grey `BOX_COLOR` without one) and labelled like any vehicle of the kind; it is never skipped (`VehiclePool`, `BOX_DEFAULT_SIZE`, `rigid.RigidDrawer.define_box`) | **PARITY** | A kind without a prototype is a box on both clients. Evidence on the final code: host (`check_actors_parity_host.py` 49/49, `check_pools_host.py` 15/15) and Kit **dev session** (2026-12-11, healthy renderer; not a cold start): the `boxes` section of `check_actors_parity.py` (`--no-proto-kind`, kind `mercedes`) passes 2/2, a label row with the actor id, class car, 5,050 px, instance mask against the projected API box IoU 0.94, semantic car 100.0 % (`out/spikes/actors_parity/FINAL.md`, `box_vehicle.png`) | — | — |
| 17 | Wheel spin | each wheel its own instanced mesh, rotated by the record's `spin` (`UEActors.cpp:348-372`) | per-wheel Fabric/USD transform, `spin` written as an absolute angle (`VehiclePool`; `UsdWriter`, `FabricWriter`) | **PARITY** | Wheels turn in both; measured host evidence in `docs/reports/README_M1.md` ("Measured") and 85.63 rad of wheel turn over 217 Kit steps (`docs/reports/README_M1.md`) | — | — |
| 18 | Steering | front pair steered by `steer` (`UEActors.cpp:348-372`) | front pair `W_FL`/`W_FR` steered, rotateY then rotateX (`OV/writers.py`) | **PARITY** | Same front-wheel steering, same radian convention | — | — |
| 19 | Articulated bus `bend` | record field is parsed but never used; buses are rigid (no `bend` reference in the plugin) | documented as not drawn; prototypes merge body, bellows and rear (`OV/pools.py`) | **PARITY** (shared gap) | Articulated buses bend in neither renderer; API path planning may assume they do. Shared gap: not parity work (row 25 note; §8 rank 12) | M | M6 |
| 20 | Lamps: head, tail, brake, blinkers | lamp byte in the instance custom data; `M_client_lamp` lights the per-vertex role; blinkers flash on material time (`UEActors.cpp:93-94,243-252`) | one merged `LampLens` mesh per vehicle holds every role's lens faces (a copy of a per-kind spec, bound to the vehicle's own lamp material; the per-role lens meshes are hidden) with `displayColor` uniform and indexed face → role, so a lamp change is **one USD write per vehicle**, made only when the flashed byte changed; the blinker and siren flash on the pool's state clock (`UsdWriter(lamp_mode="merged")`; `"roles"`, one write per changed role mesh, is the measured alternative, `docs/reports/README_M1.md`) | **PARTIAL** | **By day a lamp change reaches the image on the next capture** (dev session, `check_actors_parity.py` section `lamps`, 3 police cars, merged lens, `out/spikes/actors_parity/NOTES.md`): brake, tail, both blinkers and head reach 50 % and 90 % of the steady change in 0 ticks, on and off, and the flashing blinker and siren match the state clock on 27/27 ticks per car. That needed the default anti-aliasing to change from Kit's own (DLSS-family, op 3, a lamp change off never settled within 8 ticks) to **FXAA** (`kit_host --aa fxaa`); lag in ticks at 50 % / 90 % of the change, on / off, and still-frame noise (mean in 0–255, pixels above 60): `fxaa` 0/0, 0/0, 0.418, 598 px; `off` 0/0, 0/0, 0.386, 280 px; `taa` (op 1) 0/0, 2/1, 0.535, 900 px; `dlss` (op 3, the former default) 2/never, 7/never, 0.720, 1443 px; `dlss` with a history reset 0/0, 4/never, 4.945, 40,729 px; `dlaa` (op 4) 1/never, 5/never, 0.443, 41 px (“never” = not within 8 ticks). **By night too, on the final code** (dev session, same section, `lamps_night.json`): the same 0 / 0 ticks of lag for every role on all 3 cars (8 of 8 checks, day 4 and night 4), steady on 0.98–1.01 and off 0.01–0.10, colours right (brake and tail red, blinkers amber, head white, siren red and blue; the night grade moves amber toward yellow and blue toward white, so the night hue test is saturation-tolerant and passed). **The stuck night lens is closed:** an earlier run saw one car in three keep a static lens after a stage-wide re-sync; on a healthy renderer none of 36 car-cycles (3 police cars, 12 day/night cycles for each of the lens variants `baseline`, `unique_offset` and `attr_set`, each reusing `/Sim/Vehicles/V102–V104`) kept a static lens (lens change on a brake toggle 158 / 173.2 / 188 min / median / max, with a gate that every lens mask has pixels and the whole frame changes when the lamps toggle), so `baseline` stays the default. [INFERENCE] The earlier sighting was the dev session's black-raster defect (§13 item 17); the old runs were not repeated to confirm it. Cost, 92 frame-block vehicles toggling every lamp every tick (lamp phase p50, dev session, shared GPU): merged lens 4.48 ms in the final run (4.09 ms in the earlier one; 92 USD writes; 0.28 ms steady), per-role meshes 17.00 ms (523 writes) | M | M6 |
| 21 | Sirens | siren bit in the lamp byte, red/blue on the material clock | siren bit expanded to red/blue phase bits at 2.3 Hz (`VehiclePool`; the phase bits `LAMP_SIREN_RED` / `LAMP_SIREN_BLUE` of the writers), written through the same merged lens | **PARTIAL** | Same phase logic; the siren follows the state clock on 27/27 ticks per car, red / blue 14 / 13 ticks each, by day and by night (row 20, dev session, final code) | M | M6 |
| 22 | Per-actor paint / livery | kind models only; the add record's `col`/`metal`/`grime`/`rough` are not applied (no `col` handling in `UEActors.cpp`) | constant `displayColor` from `col`, paint buckets avoid stale reuse; `metal`/`grime`/`rough` stored but not rendered; livery kinds painted white (`OV/pools.py`) | **DIFFERENT-BY-DESIGN** (Omni ahead) | Omniverse vehicles vary per actor; UE shows each kind's baked paint. Neither renders metal/grime/rough | S | M6 |
| 23 | Parked vehicles | add record carries the pose; instanced like moving cars (`UEActors.cpp:403-412`) | add record pose, same pool (`OV/pools.py`) | **PARITY** | Same parked cars, same ids | — | — |
| 24 | Trains | modelled cars per `train_kinds`; rigid, no doors/signs; box fallback (`UEActors.cpp:280-303,430-454`); the drawn cars get **no class and no id copy** (`UEActors.cpp:448-449,482-483`; header `:5-6` says "train cars boxes") | the frame block's train records are drawn by `TrainPool` (`OV/trains.py`; `VehiclePool.trains`): rigid cars, no doors, signs or bogies; the kind index selects the hello's `train_kinds`; a kind with a model layer in `out/usd/trains` draws it, **any other kind a box of 15.5 × 2.6 × 3.6 m** centred 1.8 m above the car's origin (Unreal's fallback; no train model is exported, so every kind draws the box today); the reversed car of a married pair is turned half a turn; the cars carry **no class and no instance id**: class 0 in the semantic plane, no label row | **PARITY** | Train pixels exist on both clients, unlabelled on both, so a camera on the elevated line sees a train. A train is not a new class. Kit evidence (**dev session**, `check_actors_parity.py` trains section, 4/4): the occluder-aware coverage check gives 1.000 for each of 3 cars (17,503 / 5,517 / 1,988 visible pixels), `out/spikes/actors_parity/NOTES.md`; host evidence in `check_pools_host.py` | — | — |
| 25 | Signal heads / lenses | signal bytes are read only to skip them; lenses are not lit (`UEActors.cpp:430`) | bytes decoded and `signal_states()` exposed (`OV/actors.py`) but no prim is driven | **PARITY** (shared gap) | Traffic lights show the static export state in both; the runtime cycle is invisible. Shared gap: out of P4 (§8 rank 12) | S | M6 |
| 26 | Pedestrian bodies | default `--pedestrians photoreal` is the peds24 crowd (`Tools/make_crowd.py:10-23`; `docs/ue-client.md:102`); those bodies carry MetaHuman-derived terms that forbid dataset use (`LICENSING.md`; status page, “Licensing”); `--pedestrians procedural` is the alternative | Rocketbox rb27 bodies, one per variant, substitution rules (`WalkerPool`, `walker_pool.py` header); no peds24 body is drawn | **DIFFERENT-BY-DESIGN** | The fair parity target is UE `--pedestrians procedural` vs Rocketbox, not UE's default photoreal crowd. Matching the default is legally impossible, and UE's own default datasets are suspect (owner decision 2) | — | — |
| 27 | Walker animation | clip chosen by amp/speed, own clip clock, phase seed; rate matched to speed; a run clip above 2.6 m/s where the body has one; target heights by gender/child (`UECrowd.cpp:133-219`) | 66-joint clip sampled per tick, own clip clock seeded by `phase`, amp blends to idle (`WalkerPool`); **a run clip above 2.6 m/s** (`RUN_SPEED`): `s_rushed_run`, kind `run`, 23 frames at 30 fps, natural speed 2.795 m/s, retargeted from the 100STYLE `Rushed_FR` take (CC BY 4.0) and the `runClip` of every one of the 49 Rocketbox bodies, children included, so an adult and a child walker above 2.6 m/s play it and exactly 2.6 m/s or less walks; **Unreal's height rule**: a uniform scale `K = clamp(target × (0.96 + 0.08 × hash(seed, 3)) / body height, 0.7, 1.1)` with target 1.77 m (male), 1.65 m (female) and 1.22 m (child) (`TARGET_H`); the record's `sxz`/`sy` size only the capsule stand-in (row 69) | **PARTIAL** | Gait timing is close but not identical and feet may slide differently (foot slide of the run about 2.5 m/s against about 1.35 for the rushed walk; the ground track pins the lowest sole to y = 0 each frame, so the run has no airborne bounce; a child's playback rate clamps at about 2.1× at 3.4 m/s). The run and the height rule are host-tested (`check_walkers_pool_host.py` 20/20, `check_walkers_run_host.py` 24/24, `check_actors_parity_host.py` 49/49) and ran on Kit in the dev session (the `walkers` section: heights and stand-in 3/3, run clip 1/1): `kit_host.py` logs the clip a walker plays only in the renderer log, so the run is shown by that log and not by a pose measurement: on Kit (dev session, final code) a walker at 3.4 m/s played `s_rushed_run` and one at 1.4 m/s `s_neutral_walk`; the heights measured female 1.62 m (target 1.65), male 1.75 m (1.77) and child 1.17 m (1.22, the bottom of its band). Unreal's table has 35 of 37 CARLA variants with a run clip (the two gen3 children have none); the Omniverse export has one for all 49 bodies | S | M6 |
| 28 | Walker outfit, bags, umbrellas, seated pose | outfit/bag bits not drawn; seated `pose` byte ignored (`UECrowd.cpp:133-219`) | same: clip/scale only, no props or seated pose (`OV/walker_pool.py`) | **PARITY** (shared gap) | API walkers with backpacks/phones/umbrellas look unencumbered in both. Shared gap: out of P4 | S | M6 |
| 29 | Street props and furniture | static props come with the streamed block/far levels; no dynamic props in `render.state` | static props are USD point instancers in the tiles; no dynamic props | **PARITY** (static only) | Furniture is static in both; no moving props exist in the protocol | — | — |
| 68 | Fleet glass material | model glass slots replaced by `M_client_glass` (opaque, dark, glossy), because the model glass showed cabins through the roofs (`UEClient.cpp:101`; `UEActors.cpp:229-236`) | every prototype's `Glass/*` meshes are re-bound to one opaque, dark, glossy material (base colour 0.012 / 0.015 / 0.018, roughness 0.04, `GLASS_MATERIAL`; `--no-glass` keeps the prototypes' own translucent glass as an A/B control). The glass faces that lie over a lamp lens (the lamp covers of police, taxi, mini, box truck, ...) are cut out through a `LampCovers` material subset, or the opaque glass would hide the lamps; a connected glass piece whose lamp-near area exceeds `LAMP_COVER_WINDOW_M2` = 1 m² is a window, not a cover (the largest real cover on the fleet is the fire truck's 0.66 m² light bar; the box truck's `Lamps/Head` mesh holds a 2.77 m² sheet behind the windshield, which had made 2.83 m² of its windshield a cutout) | **PARTIAL** | Roofs no longer show cabins: on the final code (dev session, 2026-12-11, `lincoln` against `taxi2`, cabin-marker test) 0 of 28,570 windshield pixels showed the cabin through the override glass and 27,069 (94.7 %) through the prototype's own glass (the earlier quiet run read 0 and 26,870). Where Unreal draws a dark glass over the lamp, Omniverse cuts the cover out and shows the lens directly. The cover test before the window cap darkened `check_m3`'s view by about 0.22 EV; **dev session** A/B on the M3 avenue view after the cap: override against the prototype's own glass 0.375 EV against 0.375 EV, lit mask 720,316 against 721,378 px (repeat 721,868 against 722,064); on the final code the same A/B (`glassev`) reads an EV difference of 0.0 between override and own glass (repeat floor 0.000) and a lit-mask difference of −581 / −344 px against a floor of 578 px on 731,929 px, inside the check's max(1 %, 2 × floor) bar, and `check_m3.py` reads 47 passed / 0 failed / 3 skipped (row 42) | S | M6 |
| 69 | Capsule walkers that still get labels | `--pedestrians procedural` with no crowd table draws capsules, labelled class 23 and given id copies (`UEClient.cpp:103`; `UEActors.cpp:470-479`) | a walker whose Rocketbox layer is missing, or whose variant resolves to no body, is drawn as Unreal's stand-in: an upright cylinder 0.42 m × 1.72 m scaled by the record's `sxz` / `sy`, feet at the record's point, labelled class `pedestrian` and keyed like a body (`ped:api<id>`), written by `rigid.RigidDrawer`, with no skeleton (`WalkerPool._add_capsule`, `CAPSULE_DIAMETER`, `CAPSULE_HEIGHT`) | **PARITY** | A missing body layer no longer makes a walker invisible: it is a labelled cylinder, as in Unreal. Host (`check_walkers_pool_host.py` 20/20, `check_actors_parity_host.py` 49/49) and Kit dev session on the final code: class `pedestrian` plus the actor id row, 4,467 px, semantic pedestrian 100 %; it measured 1.56 × 0.45 m at 13.8 m against 1.72 × 0.42 m expected (the 1.56 is the visible part at that distance; the check's tolerance passes) | — | — |
| 70 | Label-row details | label ids are session-sequential and stable per key (`UEActors.cpp:116-119,363-368`); walker rows are `0.55 × 1.75 × 0.4 m` (`UEActors.cpp:424-425`); parked vehicles carry `moving=false` (`UEActors.cpp:408-409`); wheel prims carry the vehicle's code (`UEActors.cpp:348-359`); non-API keys are `veh:<kind>:<id>` and `ped:<id>` | same conventions: sequential label per key, walker dims fixed, parked `moving=false`, sub-parts (wheels, skeleton) resolve to the actor root, API keys `veh:<kind>:api<id>` / `ped:api<id>` (`OV/labels.py`; `docs/reports/README_M2.md` "Label ids and keys"); row class/area/bbox checks and pose 6/6 in `check_m2.py` | **PARITY** | Label rows match UE's keys, boxes and `moving` flags; a dataset keyed by `actor_id`/`key` reads the same fields on both backends | — | M2 |

## 4. Outputs

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 30 | `rgb` / `rgba8` | final-colour LDR capture through Lumen + film look (`UECapture.cpp:117-145,295-330`) | Replicator `rgb`, alpha forced 255 (`OV/capture.py`); `mode: "pathtrace"` swaps in the RTX path tracer for this plane (row 40) | **PARTIAL** | Both return W×H×4; the images are different renderers (Lumen vs RTX) and cannot be pixel-compared without a UE reference | M (look) | M3 |
| 31 | `depth` / `depth_f32` | `SCS_SceneDepth`, metres along the view axis, `depth_max = min(far, 1000 m)` (`UECapture.cpp:263-285`; `ValdradaClient.h:51`) | `distance_to_image_plane`; no hit, non-finite and beyond-limit values become `depth_max = min(far, 1000)` (`OV/capture.py`), and the result reports that `depth_max` (`OV/capture.py`). Measured on Kit: `far` 20000 gives `depth_max` 1000 and `far` 500 gives 500 (`out/spikes/outputs_parity/results.json`). `check_step0.py` proves the API path's depth is the tick's own capture (teleport test, subframes 1 and 2), not one capture late | **PARITY** (rule) | Depth and semantic agree on moving actors (same-frame proven), and both clients clamp and report `depth_max` the same way, so the sky share and the far-horizon fill extent follow the same rule. **Unreal's depth values were never compared with Omniverse's** (§12): the two depth buffers can still differ per pixel | — | M2 |
| 32 | `semantic` / `class_u8` | stencil per component through `M_client_semantic`; class 0 **and depth ≥ 0.999 × depth_max** → 1 sky; ground filled by the core (`UECapture.cpp:361-379`; `core/render.mjs:53-62`) | Replicator semantic ids → label name → class id; class 0 (`BACKGROUND`, `UNLABELLED`) **and depth ≥ 0.999 × `depth_max`** → 1 sky, Unreal's rule with `depth_max = min(far, 1000)` (`OV/capture.py`); ground labels are released in the session layer and filled by the core (row 55) | **PARTIAL** | The sky rule is now Unreal's (Kit: sky share 9.53 % at `far` 20000 and 9.56 % at `far` 500 on one view in `results.json`; no Unreal number). What still differs: Omniverse loses `roof_structure` (uid budget) and keeps curb and paint classes that UE leaves to the fill (row 55), so class histograms differ at roofs, kerbs and markings | M | M2 |
| 33 | `instance` / `instance_rgba8` | per-road-user id copies, visible code per pixel, depth-tested (`UECapture.cpp:174-198,468-520`) | `instance_id_segmentation_fast` on the same render product, read from Replicator's raw uint32 plane through the annotator cache (0.8 ms p50; 364.7 ms via `get_data()`); visible uid → nearest actor root → session label, encoded `code = label × 3,635,641 mod 2^24`, static scenery code 0 (`OV/capture.py`; `OV/labels.py`; `docs/reports/README_M2.md`) | **PARITY** | Object-level datasets can be generated: plane code round-trip 9/9, static class-only 99.94 %, determinism 99.9986 %. The plane is the visible z-buffer result, but there is one product and no UE-style id-copy pass | — | M2 |
| 34 | `labels`: visible boxes, area, truncated, key | visible box/area, `min_pixels`, largest first, key `veh:<kind>:api<id>` / `ped:api<id>` (`UECapture.cpp:522-570`); block also carries `camera`, `classes`, `instance_encoding` and `counts.unlabeled_id_px` (`UECapture.cpp:575-617`) | emitted from the same plane: full `camera`, `classes`, `instance_encoding`, `counts`, rows with `id, code, class_id, class, key, bbox, area, truncated`; `min_pixels` and largest-first (`OV/labels.py`); `bounding_boxes.py` and `segmentation.py` run unmodified (`docs/reports/README_M2.md`) | **PARTIAL** | `sensor.camera.bounding_boxes` and the label tutorials work; `check_m2.py` passed 30/31 (only the cost target fails). `counts.unlabeled_id_px` has a different meaning (only unmapped uids; static scenery is code 0 and not counted, README_M2 deviation 3), and amodal fields are absent unless opted in (row 35) | — | M2 |
| 35 | Amodal box, area, occlusion | the instance capture draws the road users' copies **with the scene hidden**; a copy's own pixels among road users are the amodal box, so road users still occlude each other (`UECapture.cpp:174-198,466-468,544-555`) | off by default (`hello "amodal": false`; no amodal fields). `kit_host.py --amodal-cuboid` opts into a **projected-cuboid** approximation — pool pose plus kind/body box, not a second occluder-free pass (`OV/labels.py`; `docs/reports/README_M2.md` "Amodal") | **PARTIAL** | No amodal/occlusion data by default. The opt-in can over- or under-estimate and is not UE semantics (road users still occlude in UE; this ignores actual occluders). The exact semantics remain owner decision 3 | M | M2 |
| 36 | 3D pose in label rows | `pose {pos, yaw, dims, speed_mps, moving, kind}` in the renderer frame (`UECapture.cpp:557-570`) | same fields from the pool pose and the hello kind's size; walker dims `0.55 × 1.75 × 0.4 m`, parked `moving=false` (`OV/labels.py`); `check_m2.py` pose matched the API transform 6/6 | **PARITY** | Projection and tracking checks have 3D rows; no interpolation or second pose source is needed | — | M2 |
| 37 | `albedo`, `normal` guides | served although not announced: base colour and world normals encoded `0.5+0.5n` (`UECapture.cpp:160-173,330-360`) | served although not announced, from the same render product: Replicator's `DiffuseAlbedo` and `normals` AOVs attached lazily on the first capture that asks (`Capturer._ensure_guide_annotators`); normals are world normals encoded `0.5+0.5n`, alpha 255 (`capture.normal_plane`). Measured on Kit (cold start, quiet GPU, section C of `check_outputs_parity.py`, `out/kitgate/P3_outputs_parity.log` and `out/spikes/outputs_parity/results.json`): albedo 27,713 distinct colours, every normal a unit vector (30.5 % facing up, 63.6 % sideways), and a straight-down camera reads (128, 255, 127) on the ground at yaw 0 and at yaw 90, so the normals are world-space; guide cost in one four-plane capture 17.3 ms (albedo) and 37.3 ms (normal), and 42.2 MiB of GPU memory per megapixel per guide | **PARTIAL** | The guides exist on both clients. Kit delivers the albedo AOV at half the product's resolution and the renderer resamples it by nearest neighbour (`capture.albedo_plane`), so albedo detail is half-resolution. `DiffuseAlbedo` is not shown to equal UE's base colour, and the external-denoise workflow (`oidn_worker.py`) has not been run on Omniverse guides | S (check) | M6 |
| 38 | Exposure: auto/manual/EV | per-camera film MID, metered median luma toward the time-of-day key, clamps, compensation (`UECapture.cpp:69-76,432-462`) | `ExposureController` ports the meter per capture group from the previous RGB readback; manual keeps `base_ev + compensation`; Kit 106.5 lacks `OmniRtxCameraExposureAPI_1`, so the global `/rtx/post/tonemap/exposureTime` is written before each step and captures serialise through one camera (`OV/env.py`; `docs/reports/README_M3.md` §2.2). Deviations: gain 1.0 + ±0.1 EV dead-band (Unreal 1.65), 4 warm passes on a cut (`OV/env.py`; Unreal 16) | **PARTIAL** | `exposure_mode`/`exposure_compensation` now work and `exposure_ev`/`exposure_camera_ev` are reported. A second simultaneous group would contend for the one global value; a large cut error may not be fully converged on the first delivered frame | M | M3 |
| 39 | Sensor groups and camera switches | camera cache keyed by sensors + size + mode, own temporal history; a cut pre-renders 16 frames (`UECapture.cpp:57-89,91-210`) | one cached product per size, recreated (with a warm-up) when size changes; no per-group history (`OV/capture.py`); the five served outputs share that product, so a mixed `rgb + instance + labels` group now works without a second product | **PARTIAL** | Several groups per tick work but pay serial renders; a second full-rate product still costs +396–522 ms (S1). The old mixed-group `needs_renderer` no longer occurs for documented cameras | L | M2 |
| 40 | Render modes: Lumen vs path trace, `spp`, denoise | `mode:"pathtrace"`, `spp` 1–4096, denoiser, warm/burst; 3 bounces (`UECapture.cpp:61-67,83-84,129-137,212-256`) | `mode`, `spp` and `denoise` are parsed (`protocol.CaptureRequest`); a `pathtrace` RGB capture switches Kit to `/rtx/rendermode = PathTracing` for its RGB step and back, with `spp` clamped to 1..4096, `maxBounces` 3, the OptiX denoiser set by `denoise` and a fresh accumulation per capture (`Capturer._pathtrace_rgb`, `_enter_pathtrace`, `_leave_pathtrace`); every other plane of that capture stays a raster pass at the same pose, as Unreal's guides do. A Kit frame adds at most 32 samples and the samples are spread evenly over `ceil(spp / 32)` frames, so the rendered count is `spp` rounded up to a multiple of the frame count (`pt_spp_split`: 33 renders 2 × 17 = 34, 64 renders 2 × 32; `spp_rendered` in the timing block). Measured on Kit (cold start, quiet GPU, `check_outputs_parity.py` sections A and F, `out/kitgate/P3_outputs_parity.log`, RTX 3090): an API path-traced RGB capture at `spp` 8, 1280×720, took 324.6 ms in total (render 278.5 ms), against 170.9 ms for the raster rgb + depth + semantic capture of the same view; at 640×360 `pt_step_ms` is 109.0 / 99.4 / 184.6 / 491.4 ms at `spp` 1 / 4 / 16 / 64 and 3,719.9 ms for the 512-spp reference; RMS error against that reference falls with spp (1: 67.7, 4: 56.2, 16: 48.0, 64: 21.0, denoiser off) and the denoiser at spp 4 lowers it from 56.2 to 17.4; the raster look returns afterwards | **PARTIAL** | `render_mode="pathtrace"` with `samples_per_pixel` now gives a path-traced frame on both clients and is reachable from the Python API (row 63). Remaining differences: a different path tracer and denoiser (RTX with OptiX; Unreal's denoiser is cpu, gpu or rdg, row 71) so different pixels, `spp` rounded up to whole frames of at most 32 samples, and `burst` means nothing here (row 65). Not measured: noise or bias against Unreal's path tracer (no Unreal run) | S (compare) | M6 |
| 41 | Large capture sizes | clamps 1..8192 and renders (`UECapture.cpp:28-29`) | clamps each side to 1..8192 (`Capturer._clamp_size`) and renders non-RGB planes above 4096 in tiles (row 2) | **PARITY** | See row 2: accepted on both clients and run on Kit (8192² in 4 tiles, 97/97 on a cold start with a quiet GPU); a side above 8192 is clamped to 8192 and the result reports it (an 8192×16 request answers an 8192×16 product). RGB is forced to the server's `--res` on both (`bridge.js:356`) | — | M2 |
| 64 | `timing` block keys | `depth_ms`, `exposure_ev`, `render_ms`, `readback_ms`, `convert_ms`, `renders`, `rgb_ms`, `semantic_ms`, `albedo_ms`, `normal_ms`, `instance_ms`, `instance_px`, `instance_unknown_px`, `total_ms` (`UECapture.cpp:262-321,397,575-620`) | Unreal's key set is present: `render_ms`, `readback_ms`, `rgb_ms`, `renders`, `depth_ms`, `semantic_ms`, `albedo_ms`, `normal_ms`, `convert_ms`, `instance_ms`, `instance_px`, `instance_unknown_px`, `exposure_ev` and `total_ms` (`OV/capture.py`; tiled captures `OV/capture.py`; `OV/env.py`), and the Kit result `results.json` carries them. Omniverse-only extras: `step_ms`, `read_ms`, `read_ms_by`, `subframes`, `first`, `fov_y_deg`, `aspect`, `focal_mm`, `near`, `far`, `pose_ms`, `prepare_ms`, `warm_ms`, `render_mode`, `cut`, `warm_frames`, `warm_steps`, `burst`, `labels_ms`, `instance_map_rebuilds`, the path-trace block (`spp`, `spp_rendered`, `pt_ms`, ...), the exposure block (`exposure_camera_ev`, `exposure_preset`, `exposure_mode`, `exposure_compensation`, `exposure_median`, `exposure_meter_ms`, `exposure_samples`, `exposure_next_ev`, `exposure_path`, `exposure_cut`, `exposure_warm_passes`) and the replay-look keys (`env_look_applied`, `env_look_unsupported`, `env_fog_opacity_600m`) | **PARITY** (keys) | A dashboard that reads Unreal's keys finds them. The values are not like-for-like: `render_ms` here is a Replicator step plus warm steps, `exposure_ev` excludes the preset base as in Unreal, a plane's `*_ms` is readback and conversion, and a key appears only when the capture served that output | — | M2 |
| 65 | `warm`, `burst`, `denoise` | request fields; a cut (> 3 m or > 10°) renders 16 warm frames, otherwise 1 (`UECapture.cpp:77-87`; `ValdradaClient.h:48-49`); `burst` renders them in one tick; the path tracer warms `spp-1` and denoises the last (`UECapture.cpp:83-89,212-256`) | `warm` is parsed (`OV/protocol.py`) and honoured: 16 frames after a cut (new camera, > 3 m or > 10°) and 1 otherwise, or the request's value (`OV/capture.py`); a Replicator step renders `rt_subframes` (2) frames, so the extra steps are computed from the frame count (`OV/capture.py`). Measured on Kit (`results.json` "warm"): a first capture is a cut (`warm_frames` 16, 6 extra steps, 18 renders), the same pose is not (1 frame, 0 steps, 2 renders), a 4 m move and a 12° turn are cuts, `warm` 5 gives 2 steps and 6 renders, `warm` 0 gives 2 renders. `denoise` acts on the path tracer only (row 40). `burst` is parsed and echoed; the warm frames are always rendered inside the one capture call (`OV/protocol.py`; `OV/capture.py`). Separately, up to 4 exposure meter passes run on an exposure cut (`OV/env.py`) | **PARITY** (request fields) | A replay's `warm`, `burst` and `denoise` are accepted with Unreal's defaults and cut rule. Frame counts are rounded to whole steps (16 warm frames render 18 frames), `burst` can change nothing, and the exposure meter warms with 4 passes against Unreal's 16 | — | M2 |

## 5. Environment

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 42 | Time of day / sun | four presets with elevation/azimuth/key/exposure; repositioned sun and moon (`UEClient.cpp:42-55,391-433`) | four rows in `env.PRESETS` (Unreal's table, Kit lux via `SUN_SCALE=136`); `/Sun` repositioned, hidden below −1° with a 5.44-lux moon opposite; per-preset dome texture/intensity (`env.EnvApplier.apply`; `docs/reports/README_M3.md` §1.2). `dome_k` was re-fitted on four views (the check's avenue, an aerial, `weather_time`, avenue from above): golden 0.7 → 0.25, dusk 0.55 → 0.30 → 0.18 (`env.PRESETS`; `docs/reports/README_M3.md` §8.1 and §9.3) | **PARTIAL** | Day/golden/dusk/night change the image. At dusk `dome_k` 0.30 the clean dev session read `weather_time` dusk at −1.43 against the −1.5 floor (0.07 EV, so the multiview no-pinned-EV bar failed); at the shipped 0.18 it reads −1.06 and no metered EV is within 0.2 EV of a clamp on any of the four views (closest 0.44), every median is within 2.5 luma of its key, and dusk stays below golden on all four. The scalars are still constants fitted on those four views, and Lenox eye level was excluded (this host's core cannot load its tiles). **`check_m3.py` on the final code: 47 passed / 0 failed / 3 skipped** (51 checks, dev session 2026-12-11, `--aa fxaa`, node `sharp`, multiview and replay-look, `--no-regressions`; the skips are the two nested regressions and the tick-vs-M2 line); a first run of the same code read 46 / 1 / 3, one replay-look row (`film.Grain`, 0.0033 added against 0.0081 calibrated) that did not reproduce (the replay stage alone passed 3 of 3, the second full run passed at 0.0115) and whose cause is unknown. The earlier cold-start runs (2026-12-10, logs in `out/kitgate/`) read 37 passed / 3 failed without `sharp` and 44 / 2 / 3 with it: the mean-luma ordering (day 59.1, golden 48.3, dusk 32.9, night 33.4) and the no-pinned-EV bar. Both are closed (`docs/reports/README_M3.md` §8.4 and §9): the `high` tier's RTX writes (a defect already fixed) and the vehicle-glass cover cutout (fixed by the 1 m² window cap, row 68) had lowered the metered EV, and the night mean was then raised again by the dev session's black-raster reload defect (+0.38 EV, §13 item 17); on a clean run dusk's and night's full-frame means are tied (35.4–35.8 against 35.4–35.5) because 10–11 % of night's pixels are lit windows and lamp-lit surfaces, so a full-frame gap bar measured emission, not darkness. The bar is now the median ordering (gaps ≥ 3: 39.3 / 35.7 / 22.9 / 16.3), a full-frame mean for day > golden > dusk (gaps ≥ 2) and dusk > night on the mean of the pixels below Y = 100 (gap ≥ 2: 30.2 against 24.1, repeat noise ≤ 0.5). The run above used the first version of that last bar (the Y < 100 mean across all four presets, gap ≥ 1.5); the shipped bar ran alone on Kit (`--luma-only`) and passes 3 of 3, but no full `check_m3.py` has run with it end to end. All are dev-session runs, not cold starts (§15) | M | M3 |
| 43 | Sky, atmosphere, clouds | `SkyAtmosphere`, volumetric cloud actor, captured sky light, aerial perspective (`UEClient.cpp:298-347`) | four clamped EXR domes built by `sky_presets.py` (day, golden, dusk, synthetic night glow) with azimuth sidecars; ACES, AO on; Unreal's default aerial perspective (scale 0.25, start 0.1 km) is on from the start as `/rtx/fog` extinction: 0.3 % opacity at 600 m and 0.8 % on the sky (`env.PRESETS`, `env.EnvApplier`; `docs/reports/README_M3.md` §1.3, §8.3) | **PARTIAL** | Each preset has its own sky, the dome rotates to the preset azimuth and a take's fog/aerial/atmosphere extinction is applied. Not reproducible on RTX raster (`docs/reports/README_M3.md` §8.3, §8.5): atmosphere scattering (the sky is a fixed texture), dynamic or volumetric clouds, cloud shadows (no cheap moving sun gobo on a distant light) and fog in-scatter, so far geometry darkens where Unreal hazes toward the sky colour (about 14 % at 600 m at the take's density). The night dome was written channel-swapped by `export/sky_presets.py` (RGB data into `cv2.imwrite`, so Kit saw a bluish horizon instead of the warm glow); the writer now flips the channels and the EXR was regenerated on 2026-12-10 (mean 0.02, median 0.0176, `out/usd/sky/night_glow.*`). A frame with the corrected dome was not inspected for horizon colour | M | M3 |
| 44 | Night emission and lamps | `MPC_r1c.Night` drives lit windows, lamp heads and headlamps (`UEClient.cpp:424-429`; `docs/ue-client.md:156`) | `NightLayer` appends `out/usd/night/block_night.usda` (4,498 emissive material slots), switches 23 lamp-lens materials, and drives 64 `SphereLight` street lamps and 12 28° `DiskLight` beams from `env.night` (`night.py`; `docs/reports/README_M3.md` §2b). Gains are Kit calibrations (`LAMP_GAIN=500`, `BEAM_GAIN=2000`, `WINDOW_GAIN=0.4`) | **PARTIAL** | Night runs have lit windows, real street lights and headlamps. The beams are a uniform cone, not the browser's photometric low beam; the vehicle lens changes with its lamp bit on the next capture, by day and by night (row 20; the earlier static night lens is closed); on the final code the lamp A/B reads +29.4 luma on the pavement within 14 m, +4.3 on the road and +14.8 / +6.8 / +3.0 for the beams (dev session); the lamp/beam pick is per layer and thrashes between far cameras | L | M3 |
| 45 | Rain | not drawn (docs `ue-client.md:157`) | not drawn | **PARITY** (shared gap) | `rain` changes nothing in either renderer | — | — |
| 46 | Fog / atmosphere from a replayed take | `env.fog`, `env.atmosphere`, `env.aerial`, `env.film`, `env.sun` applied (`UEClient.cpp:448-547`) | see row 10: `sun`, the `film` grade, vignette, grain and the fog/aerial/atmosphere extinction are applied (`OV/env.py`); `fog.inscatter`, `fog.volumetric`, `fog.vol_distance_m`, `atmosphere.mie_g`, `atmosphere.multi_scattering` and `atmosphere.ground_albedo` are reported unsupported with a reason. `check_env_host.py` 46/46 host-side; `check_m3.py --replay-look` (10 checks) on Kit ran the real `core/replay.mjs --attach` against a **synthetic** take: 26 of 26 keys recorded, 6 unsupported | **PARTIAL** | A replay's sun, base exposure, grade, vignette, grain and fog extinction survive; its in-scatter haze and atmosphere phase do not (far geometry darkens instead of hazing). Fog opacity error against the extinction model: 0.007 mean over 30–600 m at density 0.0025, 0.021 at 0.01 with atmosphere; the plan over-states the sky's dimming (measured 0.066 and 0.146 against planned 0.295 and 0.450). A take's aerial of scale 1 starting at 6 km is reported as applying nowhere because the block ends near 3 km. No real take exists on this host (`/data0` is absent), so no real replay was compared with Unreal | M | M3 |
| 47 | `env.clock` (water, fountains, boats) | no clock evaluation in the plugin | no clock evaluation | **PARITY** (shared gap) | Static water/boats in both; the protocol says the renderer evaluates them | L | M6 |
| 67 | Env extras: real-time skylight, moon, clouds with shadows, Lumen quality | `skylight_realtime`, a moon directional light, volumetric clouds with `bCastCloudShadows`, and Lumen final-gather/scene/reflection quality overrides (`UEClient.cpp:304-336,366-380,512-519`) | a 5.44-lux shadowless moon when the sun is hidden (`OV/env.py`); four domes; `skylight_realtime=false` is reported equivalent (the dome is static) and `true` unsupported (`OV/env.py`); no volumetric clouds, no cloud shadows, no Lumen settings (RTX raster) | **PARTIAL** | The moon and the four skies exist. `skylight_realtime=true`, cloud shadows, volumetric clouds and Lumen final-gather/scene/reflection quality have no Omniverse equivalent and are recorded as not reproducible (`docs/reports/README_M3.md` §8.5); the tier table (row 3) is the nearest quality control and is not a Lumen mapping | — | M3 |

## 6. World content and coverage

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 48 | Terrain and ground meshes | near cell tables + far `GB_` ground packages, classes by mesh/package (`UEStreaming.cpp:154-289`) | default: 24 static USD tiles with Terrain/Asphalt/Sidewalk/Grass, far ring (`OV/scene.py`; scene layout doc); opt-in `--stream`: the same tile content for every near tile of the city, loaded as payloads round the cameras (`stream.py`, `out/usd_full/`) | **PARTIAL** (stream mode, opt-in) | Same kinds of surface; the whole city is covered in stream mode, measured at seven places on Kit (2026-12-13, `out/spikes/stream/`); the parity gates were measured on the block, not in stream mode. Streamed against the static block at Harlem: classes 98.9–100 %, depth within 0.045 m | — | — |
| 49 | Buildings and streets | streamed 1 km block levels + cell tables, far shells, classes per component (`UEStreaming.cpp:1-20,101-289`) | static USD tiles, labelled prims (`scene layout doc`); the building prims also carry name/use/BIN/BBL attributes and the merged roof meshes a per-face `primvars:valdrada:buildingId` (`docs/data/building-metadata.md:198-199`), read back with usd-core only: no renderer or label path reads them yet and no Kit read was run. The whole-city export carries `valdrada:bin` on 99.56 % and `valdrada:bbl` on 99.99 % of its buildings | **PARTIAL** (stream mode, opt-in) | Same visual content; in stream mode new tiles load as the camera moves (minutes for a fresh teleport). Static scenery has class labels only, so building identity comes through `get_building_at` / `get_buildings`, as on Unreal | — | — |
| 50 | Trees / vegetation | streamed with the block/far levels; class 17 from mesh names (`UEStreaming.cpp:418-452`) | tile point instancers (inside each tile payload in stream mode); S2 measured 99–100 % correct tree pixels | **PARTIAL** (stream mode, opt-in) | Distribution is close; the instancer layout and LOD differ. Whole-city coverage in stream mode only | — | — |
| 51 | Street furniture | streamed levels; per-kind classes from `classes.json` | tile point instancers (inside each tile payload in stream mode); per-kind classes; class-only labels on the whole-city export | **PARTIAL** (stream mode, opt-in) | Same classes; rooftop clutter (34) is class 0 on the block (uid budget). Whole-city coverage in stream mode only | — | — |
| 52 | Far skyline | far chunks `L3..L6`, `B_`, `W_` packages; the far set changes with the camera and fades in (`UEStreaming.cpp:131-289`) | default: static far tiles under `/World/Far` (`OV/scene.py`; README_M0); stream mode: far tiles within 8 km of a camera, split into 512 m cells, a cell hidden exactly while its near tile is loaded (`stream.py`) | **PARTIAL** (stream mode, opt-in) | Both show a far ring that follows the camera in stream mode; Omniverse swaps near and far by payload with no cross-fade, and the default scene's ring is fixed | — | — |
| 53 | Water | far `W_` chunks classed 18 (`UEStreaming.cpp:268-275`) | far `Water` prims classed water; no boats/fountains (row 47) | **PARTIAL** (stream mode, opt-in) | Static water both; no animated water (shared gap, row 47). Coverage of the whole city in stream mode only | — | — |
| 54 | Landmarks and bridges | `LM_`, `LMB_`, `LMBR_` packages chosen per load set (`UEStreaming.cpp:166-289`) | only whatever the tile payloads contain; no landmark manifest | **DIFFERENT-BY-DESIGN** (tiles, not packages) | Cells, chunks and landmark packages are not planned; a landmark is drawn as far as the tile export reproduces it | — | — |
| 55 | Ground classes (road, gutter, bus lane, sidewalk, plaza, footpath, grass, terrain) | ground meshes unlabelled, core fills from the simulation surface; markings read as road; no curb/marking class (`core/render.mjs:34-52`; protocol §11) | ground labels released in the session layer, core fills; **Curb, PaintWhite, PaintYellow keep their own classes** (`OV/scene.py`) | **DIFFERENT-BY-DESIGN** (Omni ahead) | Omniverse can produce curb and marking classes that UE cannot; the class histogram will differ at kerbs and paint | M (fill cost) | M2 |
| 56 | Cell/chunk streaming | full `render.load` implementation with levels, cell tables, fading and hysteresis (`UEStreaming.cpp:101-407`) | default: static stage, `render.load` answers pending and resident from Kit's status and loads nothing (`OV/kit_host.py`); opt-in `--stream`: tile payload streaming from the cameras the core sends (`load_cameras`), ring, caps, far-cell swap, night variants, real `pending` (`valdrada_omni/stream.py`, `stream_usd.py`) | **DIFFERENT-BY-DESIGN** (tiles, not cells and chunks; opt-in) | Omniverse streams 512 m tiles, not cells and chunks, and has no fading. Measured on Kit at seven places (14 consecutive teleports, `out/spikes/stream/e2e_run10_walkers_fixedpool.log`); five of thirteen named probes in `probes_final3.log` are marked failing against their bars (time to a drawn tile, colour difference to the block, stall per tile, GPU after unload, the uid table); the 1,000-tick leak probe passes, and a fresh teleport takes minutes (124–214 s with actors drawn) | — | — |
| 57 | World extent | five boroughs: 1 km blocks/128 m cells near, 1–8 km chunks far (docs `ue-client.md:152`) | default: 24-tile Harlem block + far ring (README_M0 "Coverage"; `docs/explanation/omniverse-status-and-risks.md`); opt-in `--stream`: the five boroughs, 3,532 near tiles and 261 far tiles (`out/usd_full/`, 10.1 GB) | **PARTIAL** (stream mode, opt-in) | Seven places in all five boroughs were driven twice around. Open limits: a fixed pedestrian pool of 240 slots, class-only static labels, minutes per teleport, about 8 minutes cold start | — | — |
| 58 | Interiors | no evidence the plugin draws interiors; streamed content is building shells/storefront bands | no evidence the USD export draws interiors; tiles carry storefront bands | **UNKNOWN** | Neither can be relied on for indoor cameras | ? | — |

## 7. Runtime and performance

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 59 | Tick time, 1280×720 | measured 0.14–0.26 s per tick after a 2.4–2.5 s first tick, RGB + depth, low tier (`docs/ue-client.md:88`) | M0: p50 176 ms / p95 221 ms RGB+depth+semantic with renderer ground labels; with the core fill p50 1,276 ms / p95 2,806 ms; M1 vehicles p50 216 / p95 334 ms; walkers p50 184.2 / p95 185.8 ms (status page, "M0" to "M1 walkers"; all measured on the 2026-12-03/04 quiet-GPU runs) | **PARTIAL** | Different scenes, quality and GPU (UE measured on an RTX 6000 Ada 48 GB; Omniverse on an RTX 3090 24 GB): no like-for-like number. The Omniverse tail is acceptable for close cameras and **not** for high/far semantic cameras with the fill on | M (profiling) | M5 |
| 60 | Ground-fill cost scaling | not measured separately for UE; same core fill applies | measured 72.5 ms at 3 m top-down, 6,043 ms at 25 m, 8,305 ms at 80 m (status page, "Far-camera ground fill cost") | **PARTIAL** | A high semantic camera can miss a synchronous budget on Omniverse (and, by the same core path, on UE; UE numbers are absent) | M | M2 |
| 61 | Memory | renderer 13.1 GB RAM with two places; GPU 14.4 GiB low / 17.8 GiB high (`docs/ue-client.md:19-21`) | RSS flat at 16,414.72 MiB, GPU +0.72 % over the walker run (status page, "M1 walkers"); GPU memory in use on the quiet card between 8.3 and 11.5 GiB around 1920×1080 and 3840×2160 captures and 14.2 GiB after a 4096² capture (`out/kitgate/P3_outputs_parity.log`); the Kit process alone held 6.5–7.0 GiB with the stage idle and RSS 18.1–18.7 GB (`docs/reports/README_dev_session.md`) | **PARTIAL** | Same order of magnitude on different GPUs and scenes; no same-scene measurement | M | M4 |
| 62 | Cold start / first frame | renderer attaches ~15 s after launch; first tick 2.4–2.5 s (`docs/ue-client.md:86-88`) | first render can take minutes on a cold PSO/MDL cache (~7.3 min S3, ~13 min M0); warm runs 1.26 s first capture (README_M0; status page "Cold start"). Through the launcher `renderer/run_omniverse.py` three cold runs read `READY in 9:31`, `9:36` and `12:45`, the first capture then took 47 s, 59 s and 3:06 (`docs/how-to/run-omniverse-renderer.md`, “Expected timings”). Inside Kit a cold start took 648–1216 s on the dev-session measurements (stage open 509 s), and one launcher cold start with `--clean-shm` on a shared GPU took 14.4 min (`out/kitgate/RESULTS.md`) | **PARTIAL** | Operational: Omniverse needs a warm cache for interactive use, and the launcher makes the wait visible but does not shorten it. For code iteration the dev session replaces the cold start with a 10–14 s reload (`docs/reports/README_dev_session.md`) | M | M5 |
| 63 | `render_mode` reachability | protocol supports it; the API advertises it | protocol parser supports it, and the API copies `render_mode`/`samples_per_pixel` onto the spawned RGB sensor (`sim/api/bridge.js:362-364`) and sends them as the capture's `mode`/`spp` (`bridge.js:793-795`; `core/api/render.mjs:450-452`) | **PARITY** | Setting `render_mode="pathtrace"` reaches both clients through the Python API; each answers with its own path tracer (row 40). Earlier the attribute was dropped at spawn on every backend | — | — |

---

## 7.1 Additional rows: UE capabilities missing from the first matrix

Rows 64–70 are inserted in the feature tables above. The two runtime/ops rows are listed here because neither belongs
to a feature table:

| # | Observable feature | Unreal 5 (evidence) | Omniverse (evidence) | Status | Effect on the API user | Effort | M |
|---|---|---|---|---|---|---|---|
| 71 | Operations flags | `--offscreen` / `-ValdradaNoView`, `--gpu N`, `--renderer-only --core-host`, `-ValdradaDenoiser=cpu, gpu or rdg`, streaming CVars raised for loads, PSO precache boosted (`docs/ue-client.md:93-108`; `UEClient.cpp:59-110`) | always headless; `--host/--port` point at a core; `--gpu N` sets Kit's `/renderer/activeGpu` (`kit_host.configure_rtx`) and the hello names the GPU (`protocol.hello_params`, `capture.gpu_name`); `--quality` (row 3); `--pt-warmup` renders one path-traced frame at start so the first path-traced capture does not pay the shader compile inside the core's 180 s timeout; `--dev-session DIR` keeps the renderer reloadable (`docs/reports/README_dev_session.md`); the launcher `renderer/run_omniverse.py` starts the core and the renderer container, with `--attach` for a renderer only, `--status`, `--stop`, `--scene`, `--no-actors`, `--seed`, `--timeout`, `--force`, `--clean-shm`, and Kit flags after `--` (`run_omniverse.build_parser`); no denoiser flag (the path tracer's denoiser is a per-capture field, row 40), no streaming CVars or PSO precache (static stage) | **PARTIAL** | Deployment is closer to Unreal's: pick a GPU, attach a renderer alone, one command for core plus renderer. Still missing: a choice of denoiser (OptiX only) and the streaming/PSO knobs. `--gpu 0` was exercised on Kit; other indexes were not | S | M5 |
| 72 | Hub tier and multi-renderer serving | the hello's `tier` selects the core's streaming parameters, not only quality (`core/render.mjs:321-330,488-489`); `serving()` routes each group to the renderer serving the most outputs, so several renderers can attach to one core (`core/render.mjs:409-416`) | the hello's `tier` is `--quality` (`kit_host.parse_args`) and reaches the core. Two renderer clients attached to one real core were tested with synthetic renderers and no Kit: each hello's tier arrives, `serving()` sends a group to the renderer serving the most of its outputs or to the only one that serves it, and a tie stays on the first without splitting the capture (`check_ops_host.py`, 43/43, host). Never run with two Kit renderers (one Kit process at a time on this GPU) | **PARTIAL** | The tier now steers the load set; multi-renderer routing is covered by a synthetic test only | S | M6 |

---

## 8. The gaps ranked by impact on dataset users

Impact is scored for someone generating training/evaluation data through the Python API (not for a viewer): 5 = blocks
a whole dataset family, 1 = cosmetic or edge case.

| rank | gap | impact | why |
|---|---|---|---|
| 1 | Instance-label residuals: exact amodal semantics and the instance-plane cost (rows 33, 35) | **3** | Visible instance, boxes, keys and 3D pose are delivered (M2 part 1), so object-level datasets can now be generated. What remains is UE-exact amodal/occlusion (off by default; the opt-in is a projected cuboid) and the instance cost against the +30 ms target: +102.7 ms at p95 in the F1/F2 run (`docs/reports/README_M2.md`), and +116 ms at p50 and +766.8 ms at p95 on the final cold, quiet-GPU run (`out/kitgate/S1_m2.log`; the p95 of 8 ticks is one spike whose cause was not isolated). It limits throughput, not correctness |
| 2 | Environment residuals that RTX raster cannot reproduce (rows 10, 42–44, 46, 67) | **2** (was 3, earlier 5) | M3 closed the main gap (four presets, per-camera exposure, night windows, 64 street lamps and 12 beams). Since 2026-12-10 a replay's sun, exposure, grade, vignette, grain and fog extinction are also applied, and `dome_k` is fitted on four views instead of one. What remains is not reproducible on RTX raster: fog in-scatter, atmosphere scattering, dynamic clouds and cloud shadows, real-time sky light, Lumen knobs, and rain (a shared gap). Both `check_m3.py` failures of the cold runs (the mean-luma ordering and the multiview no-pinned-EV bar) are closed on the final code: 47 passed / 0 failed / 3 skipped (dev session; row 42). The dusk `dome_k` is 0.18 after a refit, and the ordering bar compares dusk and night on the pixels below Y = 100 because night's lit windows and lamps make its full-frame mean equal to dusk's |
| 3 | Streaming and coverage beyond 24 tiles (rows 7, 48–54, 56, 57) | **built as an opt-in mode (2026-12-13)** | The owner's 2026-12-10 decision that streaming and whole-city coverage are not planned was reversed. `run_omniverse.py --stream` loads tile payloads of the whole-city export round the cameras; seven places in all five boroughs were driven on Kit. Still limited: a fixed pedestrian pool, class-only static labels, minutes per fresh teleport, and five of thirteen probes marked failing against their bars in `probes_final3.log`. The pending/resident report (rows 12, 66) is a separate report-quality gap: it follows Kit's file loads and, in stream mode, the tiles still to load, but cannot count shader compiles |
| 4 | Ground-fill cost and semantic parity at kerbs and roofs (rows 32, 55, 60) | **4** | A high or far semantic camera costs seconds per tick with the fill (row 60, unchanged); the class histogram differs from UE at curb/paint and at roofs (rows 32, 55). Both limit dataset throughput and label comparability. The `depth_max` and sky-rule difference is closed (rows 31, 32) |
| 5 | Trains (row 24) and unlit signals (row 25) | **closed** for trains, **1–2** for signals | Trains are drawn as class 0 with no label rows, as in Unreal (row 24). Signal lenses stay a shared gap (rank 12) |
| 6 | Walker body distribution differs (rows 26, 69) | **4** | Rocketbox vs UE's default photoreal crowd is a distribution shift between backends, and the MetaHuman terms mean it cannot be fixed by copying UE's bodies. It must be a stated product decision; the fair target is UE `--pedestrians procedural`, whose capsule fallback Omniverse now has too (row 69) |
| 7 | Path-trace and guide residuals: a different path tracer, half-resolution albedo, no Unreal comparison (rows 37, 40) | **2** (was 3) | Path-traced RGB, `spp`, denoise and the albedo/normal guides now exist on Omniverse and are reachable from the Python API (rows 37, 40, 63). What remains is that the images are not Unreal's: RTX with OptiX against Unreal's tracer and denoiser, `spp` rounded up to whole frames of at most 32 samples, albedo at half resolution, and no measurement of noise or bias against Unreal |
| 7b | Glass look (row 68) | **2** (was 3) | Opaque dark glass is applied as in Unreal; the remaining difference is that lamp covers are cut out so the lens is seen directly, and the final glass code leaves `check_m3.py` at 47 passed / 0 failed and the glass exposure A/B at 0.0 EV (dev session) |
| 8 | Lamp state at night (rows 20–21) | **closed** (was 3, then 2) | Lamps reach the image on the next capture by day and by night (dev session, final code: 0 ticks of lag for brake, tail, both blinkers and head on 3 cars, colours right, flashing blinker and siren on the state clock 27/27). The one-car-in-three static night lens was not reproduced on a healthy renderer in 36 day/night car-cycles; [INFERENCE] it was the dev session's black-raster defect. Not run as a cold start |
| 9 | Depth precision/far limit beyond 1000 m (row 31) | **closed 2026-12-10** | The one-frame-late risk was resolved earlier (`check_step0.py`), and `depth_max = min(far, 1000)` is now the rule on both clients (Kit: `far` 20000 gives 1000). Per-pixel depth agreement with Unreal was never measured (§12) |
| 10 | Protocol edges still open: launcher and denoiser knobs (row 71) | **1–2** (was 2) | Size acceptance up to 8192² is closed: it ran on Kit (rows 2, 41). Error codes, `warm` and the timing keys (rows 15, 64, 65) were measured on Kit and are closed. The false `amodal` declaration and mixed-output error reporting were fixed earlier (rows 1, 4, 9, 39). What remains is the missing denoiser choice and streaming/PSO knobs |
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
| **P1 Object identity** | M2 | `capture.py`, new `labels.py`, `kit_host.py`, `client.py` (hello), `protocol.py`, `pools.py` + `walker_pool.py` (per-slot label/code fields; shared with P4, one owner), core files `sim/api/bridge.js` + `core/api/render.mjs` (core owner), new `check_m2.py` | **yes (serial with P2/P3)** | P4a (host tests; Kit lamp spike shares the GPU), P5 harness | 1, 2, 4, 6 (class LUT; env/view/trains remain P2/P3/P4), 9, 15, 31–36, 39, 41, 55 (fill cost), 60, 64, 65, 70 |
| **P2 Environment and exposure** | M3 | new `env.py`, `scene.py` (look becomes a preset function), `capture.py` (per-capture exposure/metering; shared with P1), `kit_host.py` (post-capture hook; shared with P1), exporter night layer **outside** `valdrada_omni`, new `check_m3.py` | **yes (after P1 and P4's lamp fix)** | P4b, P5 | 10, 38, 42–44, 46, 67 |
| **P3 Streaming and coverage — built as an opt-in mode 2026-12-13 (§14.1 reversed)** | M4 | new `stream.py` (city index, tile payload load/unload, hysteresis), `scene.py` (`fit_semantic_budget`, `release_ground_labels`, `release_recorded_sim` rerun on every tile load), `kit_host.py` (stage open; P1 owns), new `check_m4.py`, export tooling | **yes (after P1; not after P2)** | P4, P5 | rows 7, 48–53, 57 (PARTIAL), 12, 66 (real `pending` in stream mode); 54, 56 differ by design |
| **P4 Actor fidelity** | M6 subset | `pools.py`, `writers.py`, `walker_pool.py`, `walker_writers.py`, new `trains.py`, new `signals.py`, extended host checks | host `usd-core`; **lamp-refresh spike and pixel checks need Kit** (GPU flock) | P1–P3, P5 | 16, 20–22, 24, 27, 68, 69 |
| **P5 Parity harness and API conformance** | M5 | extend existing `conformance_api.py`; new `check_parity.py`; run UE's `Tools/e2e_api.py`, `e2e_check.py` unchanged and `e2e_compare.py` offline; docs under `docs/`; no renderer code | **live gate needs Kit** (GPU flock) | P1–P4 | proves rows 29–32, 35, 37, 40, 59–64, 71, 72; closes none (verification layer) |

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

P3 was out of scope by owner decision (§14.1) until the reversal of 2026-12-13, when it was built as the opt-in `--stream` mode; the effort figures below are the earlier estimate. Without P3 the five minima sum to **190 engineer-days** (262 − 72). P1b, P2 and
P4 are now in code (§9 P1, P2 and P4 status, §3 rows); the tiled captures ran on Kit (rows 2, 41). What remains is the
instance-cost bar and the amodal decision; P5's live gate on the final code passed in a dev session (§11 (a), §15) and
has not been run as a cold start.

### P1 — Object identity (the critical package)

**Status (2026-12-06, M2 part 1, commits `4fedf25` and `b97536e`).** P1a is implemented and measured: the hello serves
all five outputs, the instance plane/labels/full block/3D pose are delivered, and `check_m2.py` passed **30/31** (the
only failure is the +30 ms cost target). The three unmodified tutorials (`bounding_boxes.py`, `segmentation.py`,
`record_dataset.py`) pass. Remaining P1a work is a decision and two open bars, not missing plumbing:

- **Amodal decision (owner decision 3).** Off by default (`hello "amodal": false`); `--amodal-cuboid` opts into a
  projected-cuboid approximation. Neither choice reproduces UE's scene-hidden second pass.
- **Instance cost target.** The +30 ms target is not met on any run. The F1/F2 run (`docs/reports/README_M2.md`, “Correction”) gives
  **+102.7 ms at p95** (baseline p95 123.6 ms, with instance 226.3 ms); the earlier +124.9 ms and the first figures
  (92.2 → 208.3 ms) were percentile-bug or pre-emission values. The final cold, quiet-GPU run (`out/kitgate/S1_m2.log`,
  2026-12-10) gives capture total p50 179.4 → 295.8 ms (+116 ms) and p95 203.4 → 970.2 ms (+766.8 ms; the p95 of 8
  measured ticks is effectively their maximum, one tick spiked and its cause was not isolated), plane decode and labels
  p50 46.9 ms, reads 1–3 ms. The fast readout is not the cost; the instance AOV pass and plane conversion are. No
  readout path closes it; a cheaper instance source (e.g. an actor-only id pass) is the lever.
- **Object-box IoU expectation.** The 0.8 bar in acceptance 1 below was measured against an independently projected
  kind/body cuboid and found false (0.61 taxi, 0.54 walker — the mesh is smaller than the box). `check_m2.py` now uses
  IoU ≥ 0.5 plus containment and ≥95 % back-projection (2/2 unoccluded passed). The parity bar needs the owner/test
  owner's sign-off on that replacement.

**P1b status (2026-12-11).** The protocol edges are in code and measured on Kit on a cold start with a quiet GPU
(`check_outputs_parity.py` 97/97, `out/kitgate/P3_outputs_parity.log`; the results are in
`out/spikes/outputs_parity/results.json`): `depth_max = min(far, 1000)` and Unreal's sky rule (rows 31, 32),
`bad_request` for a malformed or missing camera (row 15), Unreal's timing keys (row 64), `warm` and the cut rule (row 65),
the albedo and normal guides (row 37), path tracing (row 40), captures above 4096 in tiles up to 8192² (rows 2, 41) and
the hello class table. The ground-fill envelope (row 60) is unchanged.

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
   IoU bar is superseded by the measured 0.61/0.54, see the P1 status above and `docs/reports/README_M2.md`;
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
   *Status 2026-12-11:* `depth_max`, `bad_request` and the 8192 ceiling are in code and were measured on Kit. A request
   above 8192 is clamped to 8192 as Unreal's is (`Capturer._clamp_size`), not rejected, and the result reports the size;
   the tiled render above 4096 ran on Kit (8192² in 4 tiles, rows 2, 41).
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

**Status (2026-12-11).** Implemented and measured on Kit (`docs/reports/README_M3.md`): the four presets, a dome per preset, the moon,
ACES, per-camera exposure, night emission and, since 2026-12-10, the replay look (`docs/reports/README_M3.md` §8). `check_m3.py` on Kit
(final code, repaired dev session, `--no-regressions`) is 47 passed, 0 failed, 3 skipped with `sharp` on `NODE_PATH`. The two
earlier failures are closed: acceptance 1's mean-luma ordering is now the median ordering plus a full-frame mean for the
sunlit presets and a dusk > night mean over the non-emissive pixels (Y < 100), because night's lit windows and lamps make its
full-frame mean equal to dusk's (`docs/reports/README_M3.md` §9), and the multiview no-pinned-EV bar passes after the dusk dome scalar was
refit from 0.30 to 0.18 (row 42, §15). Acceptance 7: the moon exists; `skylight_realtime=true`, volumetric clouds, cloud shadows and the Lumen knobs are
not reproducible on RTX raster (rows 43, 67). Acceptance 6 still has no Unreal reference.

### P3 — Streaming and coverage

**Reversed 2026-12-13 (was: out of scope by owner decision, §14.1, recorded 2026-12-10).** The owner reversed the
decision and whole-city coverage was built as the opt-in `--stream` mode (see
`docs/explanation/omniverse-streaming.md`). The text below is the record of what was scoped; it is not what
was built: the renderer streams 512 m tile payloads from the cameras the core sends, not cells, chunks or landmarks, and
its checks are `check_stream_host.py`, `check_stream_e2e.py` and the probes in `out/spikes/stream/`, not a `check_m4.py`.

**Step 0 (before code): labelling-strategy spike and uid census.** The 24-tile stage needs 137,774 semantic
instances; Kit's uint16 table stops at 65,533 (`docs/reports/README_M0.md`, “Coverage”; status page, “M0”). Releasing `roof_structure`
(90,406 uids) leaves 39,971 tile uids (47,368 with the far ring), about 1,665 per tile, so roughly 33 tiles fit
[INFERENCE]; one camera's ring, or two distant cameras, overflows and an overflow blanks **every** output, RGB
included. Pick a strategy — per-instancer labels, merged clutter or stage split — and prove the biggest load set plus
full actor pools fits under 60k uids with no released classes. Do not start loading tiles before this spike.
**Scope is an owner decision** (decision 1): the status page records “the tile export as sufficient, with no cell,
chunk or landmark parity with Unreal” (“The owner's decisions”).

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

**Status (2026-12-11).** Built (§3 rows 16, 20, 21, 24, 27, 68, 69): box fallback for kinds without a prototype, trains as
class 0 with no label rows, lamps by a merged lens, opaque glass with lamp covers and a 1 m² window cap, the walker height
rule, a run clip above 2.6 m/s and the capsule stand-in. Acceptance 1 is met on the host (`check_actors_parity_host.py`
49/49, `check_pools_host.py` 15/15, `check_walkers_pool_host.py` 20/20, `check_walkers_run_host.py` 24/24). On Kit
(dev session on the final code, healthy renderer, not acceptance evidence): lamps pass on 3 of 3 cars by day and by
night (8/8, 0 ticks of lag), no stuck lens in 36 day/night car-cycles, the flashing blinker and siren match the state
clock on 27/27 ticks, boxes 2/2, trains 4/4, walkers 3/3 with the run clip 1/1, the glass cabin-marker test and the
glass exposure A/B pass (2/2), lamp cost 4.48 ms p50 (`out/spikes/actors_parity/FINAL.md`). Not run: a cold-start run of
these sections and the `lampaa` section. Signal lenses and the other shared gaps stay out of P4.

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
   the three label tutorials pass. Remaining P1a: the amodal decision, the +30 ms cost target (+102.7 ms at p95 in the F1/F2
   run), and sign-off on the IoU ≥ 0.5 replacement.
3. **In parallel, sharing GPU time — P4a. Built (2026-12-11, §9 P4 status).** Trains (class 0, no label rows), boxes for
   unknown kinds, glass, the capsule fallback, lamps by a merged lens and the walker run clip and height rule. The Kit
   evidence is the dev session's only (functional; healthy renderer); lamps pass by day and by night. Shared gaps (rows 19, 25, 28) are out of scope.
4. **P1b protocol/depth/ground/timing — done (2026-12-10, Kit run on a quiet GPU).** Hello class table,
   `bad_request`, depth and sky rule, size and error codes, timing and warm fields and the tiled captures are measured on
   Kit; the ground-fill cost (row 60) is unchanged. This can overlap P1a's tail.
5. **P2 environment — done (M3 plus the replay look, 2026-12-10).** The AgX LUT question is closed by the owner's ACES
   decision (§14.4); the remaining differences are the not-reproducible items in rows 43 and 67 and the mean-luma
   check, now replaced and passing (row 42).
6. **P3 streaming — built as an opt-in mode on 2026-12-13 (owner reversal of §14.1).** `stream.py`, `stream_usd.py` and
   the whole-city export exist; rows 7, 48–53 and 57 are PARTIAL, rows 54 and 56 differ by design (tiles, not cells,
   chunks or landmarks). `check_m4.py` as scoped below does not exist; the stream mode's own evidence is in
   `out/spikes/stream/`.
7. **Final run of tests (a)–(g)** and P5's live gate.

Remaining for one engineer: the amodal decision and the instance-cost bar, and a cold-start run of the final code (the
Kit evidence for the actors, the Unreal gates and the examples is dev-session only, §15). The earlier figure of about 52 weeks at the minima counted P3 (72 of the 262 minimum days) and
P1b/P2/P4 as unbuilt; both counts are out of date.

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
  exist (M2 part 1), and on the final code (dev session, 2026-12-11, core on 2470) all four groups **pass unchanged**:
  labels 60 of 60 instance frames, 358 label rows with 0 missing and 0 area mismatches, the API taxi named in 60 of 60
  frames, road 26.7 % / sidewalk 7.8 %, a path-traced frame and a dressed walker labelled; actors 22 vehicles and 24 walkers
  spawned, 18 and 21 moved, 32 API actors in the labels; wheels hub share 0.968 / 0.976; lamps taxi and SUV headlamps lit
  (8,570 and 17,697 px at four times the median). An earlier pass of the labels group read 43 of 60 instance frames because
  the capture guard refused 17 frames under foreign GPU load (and sessions in which it started had no usable renderer);
  those logs (`out/kitgate/D/`, `Dev2/`) are invalid and the quoted run is the clean one (`out/kitgate/F/`). Rows 33–36/70 were the
  label gap and are closed (row 69: a walker with no body layer is drawn as a capsule). `amodal=4` on a default host
  delivers visible rows with no amodal fields, which is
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
- Optionally compare with the in-repo three.js build (`server/main.js`, `sim/perception/segRender.js`), the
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
2. **Lamp refresh — resolved, by day and by night.** The earlier "spawn-time lamp" observation was largely Kit's own
   DLSS-family anti-aliasing smearing a change that was written correctly: with FXAA or AA off, and one merged lens mesh
   per vehicle, a lamp change reaches the image on the next capture (row 20, dev session). The one-car-in-three static
   night lens seen once is not reproduced on a healthy renderer (36 car-cycles; item 17).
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
   This was P3's step 0. The whole-city export answers it with class-only labels on static scenery and a render-product
   recycle at 44,000 table entries in stream mode (`docs/explanation/omniverse-streaming.md`).
10. **`render_mode` through the Python API — resolved.** `spawnSensor()` copies `render_mode` and `samples_per_pixel`
    (`sim/api/bridge.js:362-364`) and both clients receive them (rows 40, 63).
11. **Tiled captures above 4096 on Kit — resolved.** They ran on a cold start with a quiet GPU: the vertical aperture
    offset sign is confirmed, there is no seam beyond RTX frame noise, and 2048² against 8192² agrees (rows 2, 41). Open:
    the GPU guard is an estimate (450 MiB per megapixel plus per-annotator terms, `Capturer._check_gpu_headroom`) that
    sees only memory in use when it runs; under foreign GPU load it refused products that no longer fit, and a long-lived
    dev-session Kit died in a tile the guard had approved.
12. **Effect of the `--quality` tiers.** The settings are written and read back; their effect on the image and the tick
    time was not measured (row 3).
13. **Shader-compile visibility.** Kit 106.5 exposes no PSO or shader-compile counter (`OV/kit_host.py`), so
    `compiling` counts files and a bounded streaming window only; a long real asset load is covered by the host check
    only (rows 12, 66).
14. **Replay look against a real take and against Unreal.** Measured only with a synthetic take (no takes exist under
    `/data0` on this host). In-scatter, atmosphere phase, clouds and cloud shadows are not reproducible; the grain
    calibration is about 40 % low and the fog plan over-states the sky's dimming (rows 10, 43, 46).
15. **Night mean-luma ordering and the pinned EV — closed (2026-12-11).** On the final code the full-frame night mean ties
    dusk's (35.4 against 35.4-35.8). Single-variable Kit captures (`docs/reports/README_M3.md` §9) show no calibration error: lamp lenses
    +0.0 / +0.4, FXAA 2.3 below `--aa off`; the larger earlier gap (38.7-38.9) came from a dev-session reload defect that
    raised the night exposure by 0.38 EV. The rest is legitimate emission, so the bar became median ordering, a full-frame
    mean for day > golden > dusk and a dusk > night mean over the pixels below Y = 100 (gap 6.1 against 2). The no-pin bar
    passes after the dusk `dome_k` refit 0.30 → 0.18 (weather_time dusk −1.43 → −1.06). `check_m3.py` reads 47 passed / 0
    failed / 3 skipped.
16. **Value agreement with Unreal.** Depth values, albedo against base colour, path-traced noise and bias, and timing
    values were compared only as code rules, never as captures (rows 31, 37, 40, 64; §12).
17. **Lens stuck at night on a reused car — closed (2026-12-11).** An earlier run saw one car in three keep a static lens
    after a stage-wide re-sync. On the final code and a healthy renderer none of 36 day/night car-cycles did, in any of the
    three lens variants (row 20). [INFERENCE] The sighting came from the dev session's black-raster defect, since those
    runs were on a session reloaded more than once; the old runs were not repeated to confirm it, and the per-role mesh
    path was not tested.
18. **Planes, exposure and outputs parity on FXAA.** The default anti-aliasing changed from Kit's own to FXAA after
    `check_outputs_parity.py` (run with `--aa off`, its default) and `check_m2.py` last ran; the semantic, depth and
    exposure planes were not re-measured with FXAA as a check, nor the capture cost at 1280×720 and 1920×1080 (§15).
    The FXAA runs of `check_m3.py`, `conformance_api.py` and the Unreal gates passed, which covers labels, the semantic
    ground classes and the exposure meter, but not the outputs-parity bars.

---

## 14. Decisions needed from the owner

1. **P3 scope — recorded 2026-12-10 as "streaming stays out", reversed 2026-12-13.** The original decision was that the
   tile export is sufficient, with no cell, chunk or landmark parity with Unreal
   (`docs/explanation/omniverse-status-and-risks.md`, "The owner's decisions"), and that streaming and
   whole-city coverage were not planned; rows 7, 48–54, 56 and 57 were classed DIFFERENT-BY-DESIGN (coverage tier). The
   owner reversed it: whole-city coverage in Omniverse is in scope and was built as the opt-in `--stream` mode (tile
   payloads, not cells and chunks). Rows 7, 48–53 and 57 are now **PARTIAL** (stream mode, opt-in); rows 54 and 56 stay
   **DIFFERENT-BY-DESIGN** because no cell, chunk or landmark parity is planned. Row 55 (ground classes) is not a
   streaming row and keeps its own classification; rows 12 and 66 (the pending/resident report) stay open as
   report-quality rows, with a real `pending` in stream mode.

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
   Omniverse client (`docs/explanation/omniverse-status-and-risks.md`, "The owner's decisions"), so the UE
   comparison is a documented look delta and P2's acceptance 2 and 6 do not depend on AgX.

5. **SDK name — decided, recorded 2026-12-10.** The Python package is `spatialtwin` (0.3.0). `import valdrada` still works
   as a deprecated alias, the product name stays Valdrada, and the wire protocol keeps its name `valdrada.render/0`
   (`OV/protocol.py`). This matrix names the API package `spatialtwin`.

---

## 15. Evidence status on the final code (2026-12-11)

**Owner decision.** Final cold-start acceptance re-runs were skipped because the RTX 3090 is shared with other work.
From about 14:00 UTC on 2026-12-10, 3 to 8 concurrent GPU Blender jobs (14–19 GiB together, 96–100 % utilisation) ran
beside Kit outside the Kit lock. Under that load Kit died of `ERROR_OUT_OF_DEVICE_MEMORY` about ten times in the final
gate batches (the first at 14:40 UTC in the dev session, others under up to 21 GiB of foreign use) and the capture guard
refused products that no longer fit. A failure caused by a refused product or by that out-of-memory is not counted as a
client defect. The earlier quiet-GPU cold-start results are the accepted evidence for everything GPU-heavy. The final
code was exercised in a persistent dev-session Kit instead; this section says which result is which and what was never
run as a cold start. The gate table is the top of `out/kitgate/RESULTS.md`; `out/kitgate/RESULTS_F.md` is generated from the
logs in `out/kitgate/F/`.

**Accepted from earlier quiet-GPU cold starts (2026-12-10, code before FXAA became the default).**

| gate | result | log (`out/kitgate/`) |
|---|---|---|
| `check_outputs_parity.py` (`--aa off`) | 97/97; 8192² in 4 tiles; no real seam | `P3_outputs_parity.log` (08:18–08:41 UTC) |
| `check_m2.py` | 30/31; the +30 ms p95 bar fails | `S1_m2.log` |
| `check_pose_change.py` | 14/14, tick p50 0.91 s | `S1_pose_change.log` |
| `check_m3.py --replay-look` with `sharp` | 10/10 replay-look checks, 26/26 keys | `C1_m3_noaerial.log` |
| `conformance_sizes.py` | all sizes up to 8192² deliver | accepted from `P3_outputs_parity.log` |

**Passed on the final code, host only (no Kit):** `check_env_host.py` 46/46, `check_ops_host.py` 43/43,
`check_outputs_host.py` 126/126, `check_pools_host.py` 15/15 (its first run read 9/15 under a machine load average of
about 37, with missing `render.state` ticks and empty pose samples; the cause was not investigated beyond the clean second
pass), `check_walkers_pool_host.py` 20/20, `check_walkers_run_host.py` 24/24, `check_actors_parity_host.py` 49/49,
`test_kit_session.py` 65 tests, and the against-core, unsupported-output, walker and cull host checks
(`out/kitgate/RESULTS.md`; `out/spikes/actors_parity/FINAL.md`). The env, ops, outputs and kit-session counts were last run
before the closing edits.

**Passed on Kit, dev session, final code, healthy renderer (2026-12-11; functional evidence, not acceptance).** The session's
health probe was `ok` throughout (probe median luma 83–95 against 97 at the cold start); the GPU was shared with Blender jobs.

| gate | result |
|---|---|
| `check_m3.py` (`--aa fxaa`, node `sharp`, multiview and replay-look, `--no-regressions`) | **47 passed / 0 failed / 3 skipped** (51 checks); a first run of the same code read 46 / 1 / 3 (one `film.Grain` replay row, cause unknown, not reproduced) |
| the shipped ordering bars alone (`--luma-only --night-ab`) | 3 of 3 pass: median 39.4 / 33.6 / 22.8 / 16.3; full-frame mean 62.5 / 49.7 / 35.9; dusk 30.2 > night 24.1 on the mean of Y < 100 |
| `conformance_api.py --no-large` | **34 PASS / 0 FAIL / 2 UNSUPPORTED (expected) / 1 SKIPPED** (37 surfaces); preset luma median 38 / 32 / 23 / 16, +1 EV 1.87×, −1 EV 0.48× |
| Unreal `e2e_api.py` (labels, actors, wheels, lamps) and `e2e_check.py`, unchanged | all rows pass: instance frames 60 of 60, 358 label rows with 0 missing and 0 area mismatches, 32 API actors in the labels, taxi wheel hub share 0.968 / 0.976, taxi and SUV headlamps lit; `e2e_check.py` exit 0, 72 files, mean tick 7.83 s |
| `PythonAPI/examples` (22 scripts, including `find_buildings.py` and the tutorials; `first_frame.py` gained `--host` / `--port` for this run, defaults unchanged) | 22 / 22 exit 0 |
| `check_actors_parity.py` (rows 16, 20, 21, 24, 27, 68, 69) | boxes 2/2, lamps day and night 8/8 (0 ticks of lag), flashing blinker and siren on the state clock 27/27, lamp cost 4.48 ms p50, trains 4/4, walkers 3/3, run clip 1/1, glass cabin marker and glass exposure A/B 2/2, `lampstick` no static lens in 36 car-cycles |
| `PythonAPI/tests` live | OK, 60 ran, 3 skipped (three sessions, 2026-12-10) |
| dusk `dome_k` refit | 0.30 → 0.18; `weather_time` dusk EV −1.43 / −1.24 / −1.06 at 0.30 / 0.24 / 0.18, closest EV to a clamp 0.44 |

**Void runs.** Every Kit run made on a dev session in the black-raster state is void: the first conformance run (30 PASS /
4 FAIL, luma 0.0), the first `check_m3` lamp A/B, the lamp-stick runs that saw "no change", and the first attempts of the
night-mean A/B; the `check_m3` night mean of 38.9 measured then was about 3.3 too high for the same reason (`docs/reports/README_M3.md`
§9.1). The session now refuses to run in that state (exit 5).

**Never run as a cold start on the final code, or not run at all — and why that is still true.**

- **Any cold-start (own-container) run of the final code.** Skipped by owner decision because the GPU is shared; a cold
  start takes 10 to 13 minutes and foreign Blender load repeatedly killed Kit. Everything in the dev-session table above is
  therefore functional evidence.
- **The full `check_m3.py` end to end with the shipped dusk-versus-night bar.** The 47 / 0 / 3 run used the first version
  of that bar (the Y < 100 mean ordered across all four presets, gap ≥ 1.5, which the same data passes); the shipped bar
  (dusk > night only, gap ≥ 2) ran alone and passes. A full run takes about 50 minutes of Kit.
- **`check_outputs_parity.py`, the exposure and plane checks and `check_m2.py`'s capture cost with FXAA as the default.** The
  checks run with `--aa off` and last ran as cold starts before FXAA became the default.
- **The timing bars on a quiet GPU with the final code:** the `check_m2.py` +30 ms bar, the `check_pose_change.py` 1.5 s tick
  bar and the `conformance_api.py` three-group 3 s bar. The 30/31 and 14/14 above are from the quiet runs of 2026-12-10
  03:27–04:04 UTC; the final-code timings move with the foreign load (tick p50 0.91 s quiet, 1.55 s beside Blender jobs).
- **The large-capture row of `conformance_api.py` (4000×2200 and 8192×8192) on the final code.** It is above the owner's
  1920×1080 cap on the shared GPU and is reported SKIPPED; the sizes are accepted from the quiet run above.
- **The `lampaa` section of `check_actors_parity.py`, the per-role lamp mesh path, and a cold-start run of the actor
  sections.** The closing run did not include them.
- **A replay of a real take, two Kit renderers on one core, and the effect of the `--quality` tiers.** No takes exist on this
  host, no two-renderer scenario was built, and no Kit A/B measured the tiers (row 3).
- **The cold-start `--quality-flag` A/B path of `kit_host.py`** (`high`, another tier, `high` on a live renderer) runs the same
  delete of six RTX keys that blacked out the dev session's reloads; it was neither changed nor tested.
- **The cause of the single `film.Grain` failure** of the first final `check_m3.py` run (0.0033 added against 0.0081
  calibrated, bar 0.5–2×) is not known; it did not reproduce and is not attributed to GPU contention.
- **The reload fix that clears the old host's frames** was verified on two reloads, not through the full ten-reload loop; the
  black-raster fix was verified with a cold start plus five reloads (`docs/reports/README_dev_session.md`).
- **Value agreement with Unreal** (depth values, albedo, path-traced noise, timing) was never compared as captures; no Unreal
  was run (§12, §13 item 16).
