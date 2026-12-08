---
title: Omniverse client modules
kind: reference
---

# Omniverse client modules

`tools/usd/omniverse/valdrada_omni/` holds the Omniverse renderer client: a Kit-free transport and state half
(`link.py`, `protocol.py`, `actors.py`, `client.py`), the Kit-side stage, environment, night layer, capture and pool code, and the acceptance and
host checks. `tools/usd/omniverse/` also holds the Docker image, the GUI scene script and the spikes. The client speaks
`valdrada.render/0`; the messages are in [Render protocol](/reference/render-protocol).

## Package modules

| Module | Purpose | Public API |
|---|---|---|
| `__init__.py` | package marker; transport and state half without Kit or USD | — |
| `link.py` | socket framing, reader thread, reconnect with a fresh-connection edge, serialised sends, pending-capture bookkeeping | `Message`; `Link(host="127.0.0.1", port=2000, *, connect_timeout=5.0, retry_seconds=1.0, log=None)` with `start()`, `close()`, `connected`, `take_connected_edge()`, `poll(timeout=0.0)`, `send(msg, blobs=())`, `note_pending(capture, waiting)`, `cancel_pending()` |
| `protocol.py` | message constants, param builders, plane encoders and parsers; instance codec | `OUTPUTS`, `RENDERER`, `VERSION`, `DEFAULT_MAX_SIZE`, `ID_MUL`, `ID_INV`, `ID_MOD`; dataclasses `LoadSet`, `StateEvent`, `CaptureRequest`, `HelloResult`, `ErrorReply`; `hello_params`, `loaded_params`, `result_params`, `error_result_params`, `build_result`; `rgba8`, `class_u8`, `depth_f32`, `instance_rgba8`, `instance_rgba8_from_ids`, `code_for_id`, `id_for_code`; `parse_load`, `parse_state`, `parse_capture`, `parse_hello`, `parse_error`, `is_event`, `is_hello_result`, `class_names` |
| `actors.py` | ATRK frame-block decoder and actor table; API↔tile conversion | `parse_frame_block(blob)`, `FrameBlock` (`empty()`, `counts`, `vehicle_ids`, `vehicle_positions`, `vehicle_quats`, `vehicle_yaws`, `walker_ids`, `walker_positions`, `walker_amp`, `walker_pace`, `train_ids`, `signal_states()`); `ActorDiff`; `ActorTable` (`vehicles`, `walkers`, `trains`, `counts`, `set_kinds`, `kind_entry`, `kind_name`, `vehicle_kind_names`, `walker_variants`, `by_id`, `ids`, `signal_states`, `add`, `remove`, `apply_frame`, `apply_state`); `api_to_tile`, `tile_to_api`, `decode_signal`, `signal_names`, `quat_yaw` |
| `client.py` | the dispatch loop: hello, load answer, state decode, capture answer; stub capture | `CaptureReply`, `SolidCapture`, `RendererClient(host="127.0.0.1", port=2000, handlers=None, *, outputs=OUTPUTS, renderer=RENDERER, version=VERSION, max_size=DEFAULT_MAX_SIZE, tier="high", amodal=True, log=None)` with `start()`, `stop()`, `pump(max_messages=64, timeout=0.0)`, `send()`, `send_hello()`, `dispatch()`, `running`, `table`, `hello`, `last_load`, `last_error`, `stats`, `state_events`, `capture_times` |
| `env.py` | **new in M3**: preset table, env state/applier, replay look, per-camera exposure controller and meter | `PRESET_ORDER`, `PRESETS`, `SUN_SCALE`, `SUN_ANGLE_DEG`, `DOME_INTENSITY`, `MOON_*`, `BASE_EXPOSURE_TIME`, `WARM_PASSES`, `CUT_M`, `CUT_DEG`, `EXPOSURE_K`; `EnvState` (`from_mapping`, `name`); `preset_row`, `sun_tosun`, `sun_lux`, `sun_visible`, `sun_color`, `night_scale`, `dome_intensity`, `dome_file`, `dome_sidecar`, `dome_rotation`, `luma_histogram`, `hist_median`, `meter_ev`; `EnvApplier(stage, repo, *, log, report_path)` with `apply(env, source)` and `report()`; `ExposureController(applier, *, log, k)` with `attach`, `prepare`, `meter`, `report` |
| `night.py` | **new in M3**: night overlay and real lights from `env.night` | `NightLayer(stage, repo, *, log, enabled, lights_flag)` with `author()`, `apply_night(n)`, `update_lights(camera, pool)`, `report()`; `build_lamp_manifest`, `save_manifest`, `main` (`python -m valdrada_omni.night manifest`); constants `LAMPS_ON`, `CL_N`, `BEAM_N`, `LAMP_GAIN`, `BEAM_CD`, `BEAM_GAIN`, `WINDOW_GAIN`, `BEAM_CONE_DEG`, `BEAM_RANGE_M`, `RESELECT_M`, `RESELECT_S` |
| `capture.py` | camera, render product and Replicator annotators for one capture | `load_class_table(path)`; `Capturer(*, log=print, rt_subframes=2, class_table=..., camera_path=..., max_size=...)` with `attach_stage(stage)`, `pose_from_scene_camera(path="/Cam")`, `warmup(width, height)` and `__call__(request) -> CaptureReply` |
| `scene.py` | open `out/usd/scene.usda`, wait for loads, look, session-layer edits | `repo_root(explicit)`, `scene_path(repo, explicit)`, `sky_path(repo)`, `open_stage(ctx, simulation_app, path, *, log=print, timeout=1800)`, `release_recorded_sim(stage)`, `class_label(prim)`, `inherited_class_label(prim)`, `semantic_instances(stage)`, `renderer_ground_labels()`, `release_ground_labels(stage)`, `hello_with_renderer_ground_labels(client)`, `fit_semantic_budget(stage)`, `setup_look(stage)` |
| `kit_host.py` | the Kit process: `SimulationApp`, stage open, look, warm-up, `RendererClient` in `pump()` mode, pools, shutdown | `Host` (`on_hello`, `on_load`, `on_state`, `on_capture`, `on_error`), `parse_args(argv)`, `main(argv)` |
| `pools.py` | vehicle pools: one prim per live vehicle, per-(kind, paint) freelist, wheel/lamp/paint writes | `classify_vehicle(kind)`, `CullPolicy`, `VehiclePool(stage, writer, vehicles_manifest_path="out/usd/vehicles/vehicles.json", kind_names=None, *, prototype_dir=None, semantic_classes_path=..., root_path="/Sim/Vehicles", instanceable=False, flash=True, batch=4, cull=None, log=None)` with `set_kinds`, `prototype_for`, `kind_name`, `class_for_kind`, `active_count`, `slot_count`, `active_paths`, `pose_for`, `is_visible`, `path_for`, `kind_for`, `class_for`, `key_for`, `kind_counts`, `slot_kind_counts`, `bucket_counts`, `bucket_slot_counts`, `live_count`, `on_state`, `update`, `take_paint_events` |
| `writers.py` | vehicle pose writers | `PoseWriter` (`create_vehicle`, `remove`, `set_vehicle_poses`, `set_displaycolor`, `set_lamps`, `set_visible_many`, `flush`); `UsdWriter(stage, prototype_dir, *, instanceable=False, lamp_off_scale=0.04, log=None)`; `FabricWriter(stage, prototype_dir, *, stage_id=None, lamp_off_scale=0.04, log=None)`; `kind_asset(kind)` |
| `walker_pool.py` | walker pools: one SkelRoot per live walker, per-body freelist, clip clock and pose sampling | `pose_at(clip, phase)`, `procedural_body_index(variant, actor_id, n)`, `WalkerPool(stage, writer, walkers_dir="out/usd/walkers", clips=None, *, variant_table=None, semantic_classes_path=..., root_path="/Sim/Walkers", cull=None, log=None)` with `set_variants`, `variant_index_for`, `body_for_variant`, `body_entry`, `layers_used`, `active_count`, `slot_count`, `active_paths`, `path_for`, `body_for`, `scale_for`, `gait_for`, `key_for`, `live_count` |
| `walker_writers.py` | skeleton writers | `SkelWriter` (`create_walker`, `remove`, `set_root_poses`, `set_walker_scales`, `set_skel`, `set_visible_many`, `flush`); `UsdSkelWriter(stage, walkers_dir, *, log=None)`; `FabricSkelWriter(stage, walkers_dir, *, stage_id=None, log=None)`; `UsdSkelAnimation(prim)` |

`link.py`, `protocol.py`, `actors.py` and `client.py` import neither `omni`, `isaacsim`, `pxr` nor `usd`; the Kit and USD
modules import them. Handlers may be a dict or an object with any of `on_hello(hello)`, `on_load(load) -> pending`,
`on_state(table)`, `on_capture(request)`, `on_error(err)`.

## Annotators and the labels block

`capture.py` attaches four annotators to the one cached render product. Init parameters and the read path:

| Annotator | Init parameters | Read |
|---|---|---|
| `rgb` | none | RGBA uint8 |
| `distance_to_image_plane` | none | float32 metres along the view axis |
| `semantic_segmentation` | `{"colorize": false, "semanticTypes": ["class"]}` (plus `"valdrada_key"` with `--label-source semantic`) | uint32 semantic id per pixel; `idToLabels` maps id → a dict whose `class` key is the label name |
| `instance_id_segmentation_fast` | `{"colorize": false}` | uint32 synthetic-data uid per pixel; `idToLabels` maps uid → prim path; attached on the first `instance` or `labels` capture |

The three sensor annotators attach to the product at creation; the instance annotator attaches on first use. The
instance readout reads the node's raw uint32 buffer through `AnnotatorCache` (1.2 ms) instead of calling `get_data()`,
and caches the uid → prim-path table keyed on the label-state generation and the node's `inputs:sdIMMinInstanceIndex` /
`inputs:sdIMNumInstances`. The map and pixels are verified against `get_data()` on the first capture; on a mismatch the
fast path falls back permanently. `get_data()` rebuilt a 205,427-entry dict on every capture and cost 370.8 ms p50.

The labels block (params of `render.result`) carries `frame`, `camera` (`pos`, `quat`, `yaw`, `pitch`, `roll`,
`fov_y_deg`, `aspect`, `near`, `far`, `K`, `lonlat`), `instances`, `classes`, `instance_encoding {mul, inv, mod}` and
`counts {instances, unlabeled_id_px}`. Rows are sorted by `area` descending and filtered by `min_pixels` (default 30);
each row carries `id`, `code`, `class_id`, `class`, `key`, `bbox` as `[x, y, w, h]`, `area`, `truncated` and
`pose {pos, yaw, dims, speed_mps, moving, kind}`, with optional `amodal_bbox`, `amodal_area` and `occlusion`.

Keys are `veh:<kind>:api<id>` and `ped:api<id>` for API actors, `veh:<kind>:<id>` and `ped:<id>` otherwise. The page's
API half, `bridge.js`, parses the `api<id>` suffix back into `ObjectLabel.actor_id` (`labelActor()`).

## Host entry points

| Command | What runs |
|---|---|
| `python -m valdrada_omni --host --port --tier --outputs --every` | `RendererClient` with `SolidCapture`, no Kit; prints message counts |
| `python valdrada_omni/tutorial_frame.py --host --port --out --width --height --tries` | one rgb camera and one semantic camera, two PNGs (`out/tutorial-frame`) |
| `python valdrada_omni/showcase_client.py --host --port --out --width --height --fov --vehicles --walkers --warmup --between --taxi-ticks --load-timeout --api-walkers` | six views through the Python API; ordinary user script, no Kit |
| `python valdrada_omni/showcase.py --port --container --out --width --height --fov --vehicles --walkers --warmup --between --taxi-ticks --core-timeout --renderer-timeout --load-timeout --client-timeout --scene --build-only` | the full showcase: core, Kit container, client, HTML report |

`__main__.py`'s defaults: host `127.0.0.1`, port `2000`, tier `high`, all five outputs, a stat line every 10 s.
`showcase.py` defaults: port 2012, container `showcase`, out `out/showcase`, 1280×720, fov 70, 60 vehicles, 120 walkers,
4 warm-up ticks, 10 ticks between views, 40 taxi ticks.

## Kit host flags

`kit_host.py` (`--help` prints the same):

| Flag | Default | Meaning |
|---|---|---|
| `--host`, `--port` | `127.0.0.1`, `2000` | the core's renderer address |
| `--scene` | `$VALDADA_SCENE` or `out/usd/scene.usda` | stage to open |
| `--repo` | `$VALDADA_REPO` or the file's repository | repo root |
| `--width`, `--height` | `1280`, `720` | `SimulationApp` window and warm-up product size |
| `--subframes` | `2` | Replicator `rt_subframes` per capture |
| `--aa` | `default` | `/rtx/post/aa/op`: `default` keeps Kit's TAA, `off` = 0, `taa` = 3 |
| `--dlss` | `0` | `/rtx/post/dlss/execMode`; 1/2 cost more per step |
| `--state-every` | `100` | log every Nth state when counts hold |
| `--load-timeout` | `300` s | wait for the stage's file loads |
| `--no-scene` | off | debug: no stage (empty world) |
| `--no-actors` | off | M0 behaviour: draw neither vehicles nor walkers |
| `--no-walkers` | off | draw vehicles but not walkers |
| `--writer` | `fabric` | `fabric` or `usd` pose writer |
| `--renderer-ground-labels` | off | keep the renderer's ground classes; hello says `ground_classes: "renderer"` |
| `--cull-frustum` / `--no-cull-frustum` | on | hide vehicles entirely outside the capture frustum |
| `--cull-distance` | `0` | also hide vehicles beyond this distance; 0 = off |
| `--cull-margin` | `0` | metres added to each frustum half-space |
| `--no-env` | off | M0–M2 behaviour: no preset/night/look application and no per-camera exposure |
| `--env-report` | none | write the effective environment (latest + history) as JSON after every change |
| `--exposure-k` | `0.0` | additive EV calibration of Kit's exposure scale |
| `--no-night-emission` | off | no window emissive, street lamps or vehicle beams (the A/B control) |
| `--night-lights-flag` | none | check-only file selecting `0` none, `l` lamps, `b` beams, else both; windows always stay |

## Checks

| Script | What it does | Default port |
|---|---|---|
| `check_against_core.py` | host-only: real core, stub captures, 20 ticks, hello/load/state/capture and pose end to end | 2012 |
| `check_pools_host.py` | host-only: `VehiclePool` + `UsdWriter` on an in-memory stage, 200 ticks; prim/live equality, pose, wheels, slots, prototypes | 2014 |
| `check_walkers_host.py` | host-only: every `out/usd/walkers` layer; 66 joints, weights, textures, triangles, CPU skinning and feet | — |
| `check_walkers_pool_host.py` | host-only: `WalkerPool` + `UsdSkelWriter`, 530 ambient + one API walker, 100 ticks; slots, pose, gait, feet, no CARLA body | 2016 |
| `check_ground_classes.py` | host-only: the core's ground fill with a synthetic semantic/depth stub, ten hello cases | 2015 |
| `check_m0.py` | Kit container + real core: rgb, depth, semantic, 100 synchronous ticks, PNG samples | 2012 |
| `check_m1.py` | Kit container + real core: vehicle pool, 200 measured ticks, paint/recycle probe, cull, depth geometry | 2012 |
| `check_m1_walkers.py` | Kit container + real core: walker pool, 150 ambient + one API walker, 220 measured ticks | 2013 |
| `check_m3.py` | Kit container + real core: four presets, exposure, rain-undrawn, domes/switch, night windows/lamps/beams, meter cost, readability; optional nested regressions | 2220 |
| `check_env_host.py` | host-only (usd-core + stub `carb`): preset/order/look unit checks without Kit | — |

Common check flags: `--port`, `--ticks`, `--container`, `--core-timeout`, `--renderer-timeout`, `--load-timeout`,
`--scene`, `--warmup`. `check_m0.py` adds `--ticks` (100); `check_m1.py` adds `--probe-attempts`, `--ground-labels
{renderer,core}`, `--frustum-cull`, `--cull-distance`, `--subframes`, `--aa`, `--dlss`, `--write-budget-ms`,
`--render-radius`, `--renderer-arg`; `check_m1_walkers.py` adds `--walkers` (150), `--warmup` (20), `--subframes`, `--aa`,
`--dlss`, `--render-radius`, `--renderer-arg`; `check_m3.py` adds `--ticks` (12 per preset), `--warmup` (10),
`--container` (`m3fin2`), `--regressions/--no-regressions`, `--regression-timeout`, `--renderer-arg`; `check_pools_host.py`
and `check_walkers_pool_host.py` add `--ready-timeout`; `check_ground_classes.py` adds `--skip-disabled`.

Each `check_*` script starts and stops the core and, where used, the renderer container itself. The `check_m*` scripts
need Docker and the `valdrada-omniverse:4.5.0` image; the host checks need only `node`, the repo's `node_modules` and the
Python environment they create with `uv`.

## Spikes

| Script | Report | Question |
|---|---|---|
| `spikes/s1_capture_loop.py` | `s1_report.md` | synchronous Replicator capture loop: timing by `rt_subframes` and AA, frame identity, projection error, second render product, memory |
| `spikes/s2_instancer_segmentation.py` | `s2_report.md` | semantic and instance segmentation of point-instanced props, five authoring layouts |
| `spikes/s3_pose_throughput.py` | `s3_report.md` | per-tick pose write throughput, same-frame visibility, leak, crash isolation |
| `spikes/s4_walker_skinning.py` | `s4_report.md` | live UsdSkel/Fabric joint writes, same-frame pose, leak |

The spikes are self-contained scripts that start their own Kit container; they are not part of the host or check paths.
The measurements are tabulated in [Measurements](/reference/measurements).

## Top-level files

| Path | Purpose |
|---|---|
| `tools/usd/omniverse/load_scene.py` | open the stage and set the look (sun, Kit dome with the sky EXR, ACES, AO, AA off) in the GUI |
| `tools/usd/omniverse/semantic_mask.py` | semantic-mask helpers for the GUI workflow |
| `tools/usd/omniverse/highlight_roofs.py` | rooftop highlight tool reading the `Roof` semantics instance |
| `tools/usd/omniverse/semantic_classes.json` | the 37-class table, exported from `segRender.js` |
| `tools/usd/omniverse/install.sh`, `launch.sh` | image install and launch helpers |
| `tools/usd/omniverse/docker/` | the `valdrada-omniverse:4.5.0` image and compose services (`renderer`, viewing service) |
| `tools/usd/sky_presets.py` | host builder for the four clamped dome EXRs and their azimuth sidecars |
| `tools/usd/night_windows.py` | host builder/contract for the window mask atlases, the night overlay, lamp manifests and beam sizing |

## Environment variables

| Variable | Used by | Meaning |
|---|---|---|
| `VALDADA_REPO` | `scene.py`, scripts | repository root |
| `VALDADA_SCENE` | `scene.py`, `kit_host.py` | stage path |
| `VALDADA_RENDERER_GROUND_LABELS` | `scene.py`, `kit_host.py` | `1`/`true`/`yes`/`on`: keep the renderer's ground labels |
| `VALDADA_DEBUG_STALE_DEPTH` | `capture.py` | `1`/`true`/`yes`/`on`: serve the previous depth buffer for the negative control |
| `VALDRADA_EXPOSURE_API` | `env.ExposureController` | `1`: try `OmniRtxCameraExposureAPI_1` instead of the global tonemap path; opt-in, unregistered in Kit 106.5, not chased by the checks |
| `VALDRADA_GROUND_CLASSES` | core | `0`: disable the core's ground fill for every renderer |
| `VALDRADA_RENDER_RADIUS` | core | actor region radius in metres (default 300) |
| `VALDRADA_CAPTURE_TIMEOUT_MS` | core | capture answer timeout (default 180,000) |
| `VALDRADA_CELLCACHE` | core | cell/chunk cache root |
| `VALDADA_CORE_HOST`, `VALDADA_CORE_PORT` | compose `renderer` service | core address |
| `OMNI_KIT_ACCEPT_EULA`, `OMNI_KIT_ALLOW_ROOT` | container | Kit startup |

## Related

- [Render protocol](/reference/render-protocol) — messages and formats.
- [USD scene layout](/reference/usd-scene-layout) — the stage the pools draw into.
- [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) and [run the checks](/how-to/run-omniverse-checks).
- [Measurements](/reference/measurements) — the numbers from these runs.
- [Explanation: Omniverse status and risks](/explanation/omniverse-status-and-risks).
