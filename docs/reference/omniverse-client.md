---
title: Omniverse client modules
kind: reference
---

# Omniverse client modules

`renderer/valdrada_omni/` is the renderer half of Valdrada: a Python program that connects to the core's TCP port, decodes each `render.state`, draws the actors on an OpenUSD stage inside Isaac Sim 4.5, and renders the camera captures. `kit_host.py` runs it inside Kit; `client.py` runs the message loop; `capture.py` renders a `render.capture` and returns the image planes.

```mermaid
flowchart LR
  C["core :2000<br/>render.load, render.state, render.capture"]
  L["link.py<br/>length-prefixed frames, reader thread"]
  R["client.py RendererClient.pump"]
  H["kit_host.py Host"]
  T["actors.py ActorTable"]
  P["VehiclePool, TrainPool, WalkerPool"]
  W["UsdWriter / FabricWriter<br/>Skel writers"]
  S["Kit stage<br/>out/usd/scene.usda"]
  K["capture.py Capturer"]
  C -- "render.state + ATRK blob" --> L
  L --> R
  R -- "on_load, on_state" --> H
  H --> T
  T --> P
  P --> W
  W --> S
  R -- "on_capture" --> H
  H --> K
  K -- "render.result + planes" --> C
```

`link.py`, `protocol.py`, `actors.py` and `client.py` import neither `omni`, `isaacsim`, `pxr` nor `usd`; the Kit and USD modules import them. The protocol is `valdrada.render/0`; its messages are in [Render protocol](/reference/render-protocol). In `--stream` mode the stage the diagram calls `scene.usda` is `out/usd_full/scene_full.usda`, opened with nothing loaded.

## Handshake and message loop

```mermaid
sequenceDiagram
  participant C as core
  participant R as RendererClient
  participant H as Host (kit_host.py)
  R->>C: render.hello (protocol, renderer, outputs, max_size, tier, amodal)
  C-->>R: hello result (classes, vehicle_kinds, walker_variants, optional load)
  C->>R: render.load (tiles, cells, chunks, seq)
  R->>H: on_load(load)
  H-->>R: {pending, resident}
  R->>C: render.loaded (frame, seq, pending, resident)
  C->>R: render.state + ATRK blob
  R->>H: on_state(table)
  C->>R: render.capture (camera, outputs, size)
  R->>H: on_capture(request)
  H-->>R: CaptureReply (params, plane blobs)
  R->>C: render.result + plane blobs
```

`RendererClient` takes a dict or an object with any of the handlers `on_hello(hello)`, `on_load(load)`, `on_state(table)`, `on_capture(request)` and `on_error(err)`. `Host.on_load` returns `{"pending": n, "resident": {...}}`, which becomes the `render.loaded` answer; a handler may instead return a bare pending count, and with no handler the client answers `pending` 0 with the load set's own counts. Every (re)connection of the link sets a flag that makes the client send `render.hello` again.

## Package modules

The table lists each module's purpose and its entry points. The classes of the message loop have their own tables below; the remaining public names of each module (constants, small helpers) are in its source.

| Module | Purpose | Entry points |
|---|---|---|
| `__init__.py` | package marker and re-exports | `Link`, `Message`, `RendererClient`, `CaptureReply`, `SolidCapture`, `ActorTable`, `FrameBlock`, `parse_frame_block`, the protocol parsers and builders, `__version__` |
| `link.py` | socket framing, reader thread, reconnect, serialised sends, pending-capture bookkeeping | `Message`, `Link` |
| `protocol.py` | message constants, param builders, plane encoders and parsers, the instance codec | [Protocol constants](#protocol-constants), `hello_params`, `loaded_params`, `result_params`, `error_result_params`, `build_result`, `parse_load`, `parse_state`, `parse_capture`, `parse_hello`, `parse_error`, `rgba8`, `class_u8`, `depth_f32`, `instance_rgba8`, `code_for_id`, `id_for_code` |
| `actors.py` | ATRK frame-block decoder, actor table, API to tile conversion | `parse_frame_block(blob)`, `FrameBlock`, `ActorTable` (`apply_frame`, `apply_state`, `set_kinds`, `by_id`), `api_to_tile`, `tile_to_api`, `decode_signal` |
| `client.py` | the dispatch loop: hello, load answer, state decode, capture answer; stub capture | `RendererClient`, `CaptureReply`, `SolidCapture` |
| `env.py` | preset table, environment state and applier, per-camera exposure controller and meter | `EnvState`, `EnvApplier`, `ExposureController`, `PRESETS`, `PRESET_ORDER` |
| `night.py` | night overlay and real lights from `env.night` | `NightLayer` (`author`, `apply_night`, `update_lights`, `report`), `build_lamp_manifest`, `python -m valdrada_omni.night manifest` |
| `capture.py` | camera, render product and Replicator annotators for one capture | `Capturer`, `BadRequest`, `parse_camera`, `load_class_table` |
| `scene.py` | open the stage, wait for loads, look, session-layer edits | `open_stage`, `scene_path`, `setup_look`, `fit_semantic_budget`, `release_ground_labels`, `release_instance_labels`, `renderer_ground_labels`, `class_label` |
| `kit_host.py` | the Kit process: `SimulationApp`, stage open, look, warm-up, `RendererClient` in `pump()` mode, pools, shutdown | `Host`, `parse_args(argv)`, `main(argv)` |
| `pools.py` | vehicle pools: one prim per live vehicle, per-(kind, paint) freelist, wheel, lamp and paint writes | `VehiclePool`, `CullPolicy`, `classify_vehicle(kind)` |
| `trains.py` | train cars on rigid prims from the frame block's 72-byte records | `TrainPool` |
| `rigid.py` | plain-USD boxes, cylinders and model references at a pose | `RigidDrawer` |
| `writers.py` | vehicle pose writers | `PoseWriter`, `UsdWriter`, `FabricWriter`, `kind_asset(kind)` |
| `walker_pool.py` | walker pools: one SkelRoot per live walker, per-body freelist, clip clock and pose sampling | `WalkerPool`, `pose_at(clip, phase)`, `procedural_body_index(variant, actor_id, n)` |
| `walker_writers.py` | skeleton writers | `SkelWriter`, `UsdSkelWriter`, `FabricSkelWriter`, `UsdSkelAnimation` |
| `labels.py` | instance decode, label rows, camera block and amodal boxes | `LabelState` (`configure`, `update`, `labels_block`), `Actor`, `heading` |
| `stream.py` | pure Python: which 512 m near tiles and 2,048 m far cells the renderer holds for a set of cameras; the ring, caps, throttle, near/far swap and night variant rules | `TileStream(catalog, adapter, config=None, *, log=None)`, `TileCatalog.from_export(root)`, `StreamConfig`, `cameras_of(load)`, the ring and cap constants (`TILE`, `CELL`, `NEAR_R`, `MAX_TILES`, `MAX_FAR`, `UID_BUDGET`, ...) |
| `stream_usd.py` | the USD half of the stream: toggles the master stage's payload prims (`/World/Tiles/T<tx>_n<tz>`, `/World/Far/F<fx>_n<fz>`) with `Usd.Stage.LoadAndUnload`, the far cells' visibility and the per-tile session-layer edits | `StageTiles(stage, *, log=print, ground=True, far_cells_file=None)` with `apply(toggles)` |
| `dev_session.py` | the persistent dev renderer's in-Kit half: reload the package, re-attach to another core | used through `kit_host.py --dev-session` and `renderer/kit_session.py` |
| `kit_parity_host.py` | the Kit renderer of `renderer/tests/acceptance/check_actors_parity.py`: `kit_host.py` with the parity check's controlled inputs. It stays in the package because `kit_session.py --host-module` loads a host module by its package name | started by that check |

The acceptance checks, `kit_dev.py` (what every check honours to use the dev session instead of starting a container), the tests, `showcase.py` and the tutorials are not package modules: they are in `renderer/tests/` and `PythonAPI/examples/tutorials/`.

### `Link`

`Link(host="127.0.0.1", port=2000, *, connect_timeout=5.0, retry_seconds=1.0, log=None)`; `Message` is one complete message: its JSON object and the blobs that followed it.

| Member | Meaning |
|---|---|
| `start()` | start the reader thread; it connects and retries every `retry_seconds` |
| `close()` | stop the reader, close the socket, discard queued messages |
| `connected` | whether the socket is up |
| `take_connected_edge()` | `True` once after every (re)connection: the caller sends `render.hello` again |
| `poll(timeout=0.0)` | the next complete `Message`, or `None` within `timeout` (0 does not block) |
| `send(msg, blobs=())` | frame and send one JSON message and its blobs; `False` if the connection is down |
| `note_pending(capture, waiting)` | record that a capture is waiting for its answer |
| `cancel_pending()` | answer every waiting capture with `renderer_exiting`; returns how many |

### `RendererClient`

`RendererClient(host="127.0.0.1", port=2000, handlers=None, *, outputs=OUTPUTS, renderer=RENDERER, version=VERSION, max_size=DEFAULT_MAX_SIZE, tier="high", amodal=True, log=None, gpu=None, load_cameras=False, coalesce_states=False)`.

| Member | Meaning |
|---|---|
| `start()`, `stop()` | start the link's reader and the dispatch thread, or stop them, answer the core's waiting captures with `renderer_exiting` and close the socket; `stop()` returns how many were answered. Also a context manager |
| `pump(max_messages=64, timeout=0.0)` | dispatch up to `max_messages` queued messages on the calling thread (the Kit main loop's entry point); returns how many |
| `send(method, params, blobs=())`, `send_hello()` | send a request, or the hello with the constructor's outputs, size, tier and GPU name |
| `dispatch(msg)` | route one message to the matching handler |
| `report_loaded(pending=0, resident=None)` | send `render.loaded` for the latest load set with freshly measured counts, so `world.wait_until_loaded()` sees the real count fall to zero while a load still compiles |
| `format_stats()` | the counters as one log line |
| `running`, `table`, `hello`, `last_load`, `last_error`, `stats`, `state_events`, `capture_times` | the loop's state: the `ActorTable`, the hello result, the newest load set and error, message counters, the last 1,024 state events and the last 2,048 answered captures' timings |
| `coalesce_states`, `states_coalesced` | with `coalesce_states`, a run of queued `render.state` messages updates the table message by message but calls `on_state` once, with the run's net adds, removes and moved ids; `states_coalesced` counts the calls folded away |

### `Capturer`

`Capturer(*, log=print, rt_subframes=2, class_table=..., camera_path="/Valdrada/Sensors/CaptureCam", label_source="instance", amodal_enabled=False, instance_readout="fast", gpu_index=None, pt_warmup=False)`; calling it with a `CaptureRequest` returns a `CaptureReply`. A malformed request raises `BadRequest`, which the host answers as `bad_request`; `parse_camera(camera, width, height, fov_fallback=None)` is the validator.

| Member | Meaning |
|---|---|
| `attach_stage(stage)` | create the single camera prim on the session layer (the scene layers are read-only) |
| `pose_from_scene_camera(path="/Cam")` | pose the capture camera like the scene's own camera, so the warm-up renders the block |
| `warmup(width, height)` | create the render product once and render one throw-away frame, so the first capture does not pay the compile |
| `settle(width, height, tile_max_side=None)` | render one throw-away frame so newly created prims have been through a render before Fabric attaches them |
| `semantic_uid_count()` | Kit's semantic uid table fill, or `None` with no product |
| `recycle_product(why="")` | drop the render product so the next capture builds one with an empty uid table (a new product warms up in about 2.5 s) |
| `release_idle_tile_product(grace_s=5.0)` | drop the tile product, which holds about 16 GiB of GPU memory at 4096 x 4096 with its guides and is rendered by every idle update |

### Pose writers

| Class | Members | Meaning |
|---|---|---|
| `PoseWriter` (abstract) | `create_vehicle`, `remove`, `set_vehicle_poses`, `set_displaycolor`, `set_lamps`, `flush` | write poses, paint and lamp state onto the prims the pool created |
| `UsdWriter(stage, prototype_dir, *, instanceable=False, lamp_off_scale=OFF_SCALE, lamp_mode="merged", lens_variant="baseline", log=None)` | the above, plus `set_visible_many(paths, visible)`, `set_lens_variant`, `set_lamp_mode`, `read_lamp` | plain `pxr` USD: one `Sdf.ChangeBlock` per pose batch, cached attribute handles per prim; `remove` hides with `visibility` so the prim stays composed |
| `FabricWriter(stage, prototype_dir, *, stage_id=None, lamp_off_scale=OFF_SCALE, log=None)` | the above, plus `set_visible_many`, `writes`, `sync`, `attach_pending`, `needs_render`, `rendered`, `read_body_matrix`, `read_wheel_pose` | Fabric writes; the Kit host calls `sync()` to render one frame, then attach new prims and apply the buffered pose batch |

### Protocol constants

| Name | Value or meaning |
|---|---|
| `RENDER_PROTOCOL` | `"valdrada.render/0"` |
| `RENDERER`, `VERSION` | `"omniverse"`, `"valdrada_omni 0.1.0"` |
| `METHOD_HELLO`, `METHOD_LOADED`, `METHOD_RESULT` | `render.hello`, `render.loaded`, `render.result`: what the renderer sends |
| `EVENT_STATE`, `EVENT_LOAD`, `EVENT_CAPTURE` | `render.state`, `render.load`, `render.capture`: what the core sends |
| `OUTPUTS`, `OUT_FORMAT` | `rgb`, `semantic`, `instance`, `depth`, `labels`, and each plane's wire format |
| `DEFAULT_MAX_SIZE`, `ACCEPT_MAX_SIZE` | the hello declares 3840 x 2160; a capture may ask for up to 8192 per side |
| `GUIDE_OUTPUTS`, `GUIDE_FORMAT` | `albedo` and `normal`: denoiser guides, served on demand and never announced; both `rgba8` |
| `MAX_SPP` | 4096: the path tracer's samples per pixel limit |
| `ID_MUL`, `ID_INV`, `ID_MOD` | the instance codec: 3,635,641, 5,029,001 and 2^24 (see [Instance codes](/reference/instance-codes)) |

## Annotators and the labels block

`capture.py` attaches four annotators to one cached render product, plus two guide annotators on demand: `albedo` (`DiffuseAlbedo`) and `normal` (`normals`), which are served when a capture asks for them and never announced in the hello. Init parameters and the read path:

| Annotator | Init parameters | Read |
|---|---|---|
| `rgb` | none | RGBA uint8 |
| `distance_to_image_plane` | none | float32 metres along the view axis |
| `semantic_segmentation` | `{"colorize": false, "semanticTypes": ["class"]}` (plus `"valdrada_key"` with `--label-source semantic`) | uint32 semantic id per pixel; `idToLabels` maps id → a dict whose `class` key is the label name |
| `instance_id_segmentation_fast` | `{"colorize": false}` | uint32 synthetic-data uid per pixel; `idToLabels` maps uid → prim path; attached on the first `instance` or `labels` capture |

The three sensor annotators attach when the product is created; the instance annotator attaches on first use. The instance readout reads the node's raw uint32 buffer through `AnnotatorCache` (1.2 ms) instead of calling `get_data()`, and caches the uid → prim-path table keyed on the label-state generation and the node's `inputs:sdIMMinInstanceIndex` / `inputs:sdIMNumInstances`. The map and pixels are verified against `get_data()` on the first capture; on a mismatch the fast path falls back permanently. `get_data()` rebuilt a 205,427-entry dict on every capture and cost 370.8 ms p50 (both figures from `docs/reports/README_M2.md`).

`labels.py` builds the labels block (params of `render.result`): `frame`, `camera` (`pos`, `quat`, `yaw`, `pitch`, `roll`, `fov_y_deg`, `aspect`, `near`, `far`, `K`, `lonlat`), `instances`, `classes`, `instance_encoding {mul, inv, mod}` and `counts {instances, unlabeled_id_px}`. Rows are sorted by `area` descending and filtered by `min_pixels` (default 30); each row carries `id`, `code`, `class_id`, `class`, `key`, `bbox` as `[x, y, w, h]`, `area`, `truncated` and `pose {pos, yaw, dims, speed_mps, moving, kind}`. With amodal enabled, the first `amodal` rows also carry `amodal_bbox`, `amodal_area` and `occlusion`.

Keys are `veh:<kind>:api<id>` and `ped:api<id>` for API actors, `veh:<kind>:<id>` and `ped:<id>` otherwise. `sim/api/bridge.js` `labelActor()` parses the `api<id>` suffix back into `ObjectLabel.actor_id`.

![A showcase view rendered by the Omniverse client: W 120th St and Amsterdam Ave](/img/omni/showcase-view3-rgb.jpg)

![The same view's semantic plane, one class colour per pixel](/img/omni/showcase-view3-semantic.png)

*One showcase capture: the `rgb` plane and the `semantic` plane of the same product.*

## Host entry points

`python -m valdrada_omni` runs from `renderer/`, or with that directory on `PYTHONPATH`. The other commands run from the repository root.

| Command | What runs |
|---|---|
| `python -m valdrada_omni --host --port --tier --outputs --every` | `RendererClient` with `SolidCapture`, no Kit; prints message counts |
| `python PythonAPI/examples/tutorials/tutorial_frame.py --host --port --out --width --height --tries` | one rgb camera and one semantic camera, two PNGs (`out/tutorial-frame`) |
| `python PythonAPI/examples/tutorials/tutorial_first_frame.py [--port 2000]` | tutorial 1: moves the spectator over W 120th St and Amsterdam Ave, spawns one rgb camera, writes `rgb.png` |
| `python PythonAPI/examples/tutorials/tutorial_labels_depth.py` | tutorial 2: rgb, semantic and depth from one pose, and a pixel count of road and building |
| `python PythonAPI/examples/tutorials/tutorial_drive_record.py` | tutorial 3: a taxi on autopilot, a chase camera, 20 rgb and semantic frames on disk |
| `python renderer/tests/acceptance/showcase_client.py --host --port --out --width --height --fov --vehicles --walkers --warmup --between --taxi-ticks --load-timeout --api-walkers` | six views through the Python API; ordinary user script, no Kit |
| `python renderer/tests/acceptance/showcase.py --port --container --out --width --height --fov --vehicles --walkers --warmup --between --taxi-ticks --core-timeout --renderer-timeout --load-timeout --client-timeout --scene --build-only` | the full showcase: core, Kit container, client, HTML report |

`__main__.py` defaults: host `127.0.0.1`, port `2000`, tier `high`, all five outputs, a stat line every 10 s. `showcase.py` defaults: port 2012, container `showcase`, out `out/showcase`, 1280×720, fov 70, 60 vehicles, 120 walkers, 4 warm-up ticks, 10 ticks between views, 40 taxi ticks.

## Kit host flags

`kit_host.py` (`--help` prints the same):

| Flag | Default | Meaning |
|---|---|---|
| `--host`, `--port` | `127.0.0.1`, `2000` | the core's renderer address |
| `--quality` | `high` | hello tier and RTX tier: `low`, `medium`, `high`, `cinematic`; sets AO, GI, reflection samples, max mip and texture budget |
| `--gpu` | none | Kit's render GPU index (`/renderer/activeGpu`); none means the first GPU |
| `--quality-flag` | none | a file naming a tier, re-applied when it changes |
| `--scene` | `$VALDADA_SCENE` or `out/usd/scene.usda` | stage to open |
| `--repo` | `$VALDADA_REPO` or the file's repository | repo root |
| `--width`, `--height` | `1280`, `720` | `SimulationApp` window and warm-up product size |
| `--subframes` | the tier's (`1`, `2`, `2`, `4`) | Replicator `rt_subframes` per capture |
| `--aa` | `fxaa` | `/rtx/post/aa/op`: `off` 0, `taa` 1, `fxaa` 2, `dlss` 3, `dlaa` 4 |
| `--dlss` | `0` | `/rtx/post/dlss/execMode`; 1/2 cost more per step |
| `--state-every` | `100` | log every Nth state when counts hold |
| `--load-timeout` | `300` s | wait for the stage's file loads |
| `--no-scene` | off | debug: no stage (empty world) |
| `--no-actors` | off | draw neither vehicles nor walkers |
| `--no-walkers` | off | draw vehicles but not walkers |
| `--writer` | `fabric` | `fabric` or `usd` pose and skeleton writer |
| `--glass` / `--no-glass` | on | bind vehicle glass to the opaque dark glossy material; off keeps the prototypes' translucent glass |
| `--renderer-ground-labels` | off | keep the renderer's ground classes; hello says `ground_classes: "renderer"` |
| `--label-source` | `instance` | `instance` reads the uid plane; `semantic` reads class plus `valdrada_key` |
| `--instance-readout` | `fast` | `fast` raw uid plane and cached map; `legacy` Replicator `get_data()` |
| `--instance-label-budget` | `full` | `full`, `instancers` or `static`: how many static class labels the stage keeps |
| `--amodal-cuboid` | off | hello `amodal: true`, projected-cuboid amodal fields |
| `--cull-union` / `--no-cull-union` | on | cull against this and the previous frame's cameras |
| `--cull-frustum` / `--no-cull-frustum` | on | hide vehicles entirely outside the capture frustum |
| `--cull-distance` | `0` | also hide vehicles beyond this distance; 0 = off |
| `--cull-margin` | `0` | metres added to each frustum half-space |
| `--no-env` | off | no preset, night or look application and no per-camera exposure |
| `--env-report` | none | write the effective environment (latest + history) as JSON after every change |
| `--default-aerial` / `--no-default-aerial` | on | RTX distance fog (scale 0.25 from 100 m) before a take sets a look |
| `--exposure-k` | `0.0` | additive EV calibration of Kit's exposure scale |
| `--no-night-emission` | off | no window emissive, street lamps or vehicle beams (the A/B control) |
| `--night-lights-flag` | none | check-only file selecting `0` none, `l` lamps, `b` beams, else both; windows always stay |
| `--pt-warmup` | off | render one path-traced frame at start so its shaders compile before the core's first capture |
| `--stream` | off | whole-city mode: open the master stage (default `out/usd_full/scene_full.usda`) with nothing loaded and hold tile payloads round the cameras of the load set; the hello sends `load_cameras: true` (see [CLI and environment](/reference/cli-and-env) for every `--stream-*` flag) |
| `--stream-max-tiles`, `--stream-max-buildings`, `--stream-uid-budget` | `49`, `8000`, `36000` | caps on resident near tiles, their buildings and the semantic-table cost of the resident tiles |
| `--stream-loads`, `--stream-unloads` | `2`, `4` | payloads loaded and unloaded per chunk, one `app.update()` between chunks |
| `--stream-far-radius`, `--stream-far-hide-min-near` | `8000`, `1` | far cells shown within this many metres of a camera (0: none); a far cell is hidden exactly while its near tile is in (any value above 0), 0 never hides |
| `--stream-gate-s` | `60` | longest a capture waits for the 3 × 3 tiles round its camera |
| `--stream-table-recycle` | `44000` | recreate the render product when Kit's semantic uid table reaches this many entries (0: never) |
| `--stream-texture-budget` | `0` | share of GPU memory Kit's texture streaming may hold; 0 leaves Kit's value |
| `--stream-walker-slots` | `240` | the pedestrian pool's size under `--stream`, fixed (0: unbounded); at the cap a new walker takes a free slot of any body, or waits and is drawn when a slot frees up or when it is clearly nearer the view than the farthest drawn walker (API walkers are never left out) |
| `--park` / `--no-park` | on | `--stream`: hide a pooled vehicle or walker Fabric holds by parking it 5 km under the ground (a Fabric Set) instead of a USD visibility edit (about 45 ms of the next `app.update` each) |
| `--stream-ready-block` | off | `render.loaded` counts only the tiles within one tile of each camera (and the far cells), so `world.wait_until_loaded` returns when that block is in and the outer ring keeps loading behind it |
| `--dev-session` | none | poll a directory for `kit_session.py` requests (reload the package, re-attach to another core) |

## Checks

The scripts are in `renderer/tests/acceptance/` (the Kit checks) and `renderer/tests/unit/` (the checks that need no Kit).

| Script | What it does | Default port |
|---|---|---|
| `check_against_core.py` | host-only: real core, stub captures, 20 ticks, hello/load/state/capture and pose end to end | 2012 |
| `check_pools_host.py` | host-only: `VehiclePool` + `UsdWriter` on an in-memory stage, 200 ticks; prim/live equality, pose, wheels, slots, prototypes | 2014 |
| `check_walkers_host.py` | host-only: every `out/usd/walkers` layer; 66 joints, weights, textures, triangles, CPU skinning and feet | — |
| `check_walkers_pool_host.py` | host-only: `WalkerPool` + `UsdSkelWriter`, 530 ambient + one API walker, 100 ticks; slots, pose, gait, feet, no CARLA body | 2016 |
| `check_walkers_run_host.py` | host-only: the walker run clip above 2.6 m/s in the exported layers | — |
| `check_ground_classes.py` | host-only: the core's ground fill with a synthetic semantic/depth stub, ten hello cases | 2015 |
| `check_cull_union_host.py` | host-only: the cull's camera union (`CullHistory`, `_outside_all`) | — |
| `check_env_host.py` | host-only (usd-core + stub `carb`): preset order, look, night and exposure unit checks | — |
| `check_ops_host.py` | host-only: tier table, operation flags and the multi-renderer hub | 2370 |
| `check_outputs_host.py` | host-only: capture-output protocol, sizes, guides and error codes | 2350 |
| `check_stream_host.py` | host-only: `stream.py`, `stream_usd.py` and the Host wiring | 2397 |
| `check_actors_parity_host.py` | host-only: synthetic ATRK blocks through `ActorTable`, the three pools and the writers | — |
| `check_m0.py` | Kit container + real core: rgb, depth, semantic, 100 synchronous ticks, PNG samples | 2012 |
| `check_m1.py` | Kit container + real core: vehicle pool, 200 measured ticks, paint/recycle probe, cull, depth geometry | 2012 |
| `check_m1_walkers.py` | Kit container + real core: walker pool, 150 ambient + one API walker, 220 measured ticks | 2013 |
| `check_m2.py` | Kit container + real core: instance segmentation and labels, three tutorial runs | 2080 |
| `check_m3.py` | Kit container + real core: four presets, exposure, rain-undrawn, domes/switch, night windows/lamps/beams, meter cost, readability; optional nested regressions | 2220 |
| `check_pose_change.py` | Kit container + real core: instance labels at three camera poses | 2090 |
| `check_step0.py` | Kit container + real core: depth frame identity and first capture after a spawn | 2060 |
| `check_outputs_parity.py` | Kit container + real core: capture outputs against the documented sizes and formats | 2350 (renderer 2351) |
| `check_unsupported_outputs.py` | real core: a sensor whose renderer cannot serve its outputs fails with `needs_renderer` | 2061 |
| `check_actors_parity.py` | Kit container + real core: actor parity rows, measured pixels | 2340 |
| `check_stream_e2e.py` | Kit: the whole-city stream through the Python API (needs the GPU free) | 2000 |
| `conformance_api.py` | live core + renderer: one PASS/FAIL/UNSUPPORTED line per API call | 2050 |
| `conformance_sizes.py` | live core + renderer: `image_size` ladder from 640×360 to 8192×8192 | 2050 |

The `check_m*` and parity scripts start and stop the core and the renderer container themselves; `conformance_*` runs against a core and renderer already listening. The Kit checks need Docker and the `valdrada-omniverse:4.5.0` image; the host checks need only `node`, the repo's `node_modules` and the Python environment they create with `uv`. Each script's `--help` lists its own flags.

## Spikes

| Script | Report | Question |
|---|---|---|
| `renderer/experiments/spikes/s1_capture_loop.py` | `docs/reports/s1_report.md` | synchronous Replicator capture loop: timing by `rt_subframes` and AA, frame identity, re-projection error, second render product, memory |
| `renderer/experiments/spikes/s2_instancer_segmentation.py` | `docs/reports/s2_report.md` | semantic and instance segmentation of point-instanced props, five authoring layouts |
| `renderer/experiments/spikes/s3_pose_throughput.py` | `docs/reports/s3_report.md` | per-tick pose write throughput, same-frame visibility, leak, crash isolation |
| `renderer/experiments/spikes/s4_walker_skinning.py` | `docs/reports/s4_report.md` | live UsdSkel/Fabric joint writes, same-frame pose, leak |
| `renderer/experiments/spikes/stream_probes.py` | none (`run_stream_probes.sh` runs it behind the Kit lock) | the eight Kit probes of the whole-city tile stream, PASS or FAIL each |
| `renderer/experiments/spikes/compare_stream_static.py` | none (`capture` then `diff`) | the same camera through the streamed whole-city stage and the static 24-tile stage, over the Python API |

The spikes are self-contained scripts that start their own Kit container. The measurements are tabulated in [Measurements](/reference/measurements).

## Files in `renderer/`

The map of the folder is `renderer/README.md`. What a user or the running renderer needs is at the top; the rest is in two sub-folders.

| Path | Purpose |
|---|---|
| `renderer/run_omniverse.py` | start the core and the renderer container on one port; `--status`, `--stop`, `--attach`, `--stream` |
| `renderer/kit_session.py` | drive a persistent dev Kit container (`--dev-session`): reload the package, re-attach |
| `renderer/load_scene.py` | open the stage and set the look (sun, Kit dome with the sky EXR, ACES, AO, AA off) in the GUI window; run by `docker/entrypoint.sh` for the `omniverse` compose service |
| `renderer/semantic_classes.json` | the 37-class table, read by the core, `capture.py` and `walker_pool.py` |
| `renderer/docker/` | the `valdrada-omniverse:4.5.0` image and compose services (`renderer`, viewing service) |
| `renderer/valdrada_omni/` | the renderer package above |
| `renderer/tests/unit/` | the tests that run in seconds with no Docker, no Kit and no GPU: `test_run_omniverse.py`, `test_kit_session.py`, the `check_*_host.py` checks and the checks against the real core with a stub renderer |
| `renderer/tests/acceptance/` | the checks that start Kit or need a live renderer: `check_m0.py` .. `check_m3.py` and the other Kit checks, `kit_dev.py`, `showcase.py`, `conformance_*.py` |
| `renderer/scripts/` | scene inspection and host tools: `install.sh` and `launch.sh` (host install and GUI launch), `load_drone.py`, `highlight_roofs.py`, `semantic_mask.py` (live command channel scripts), `uid_census.py` and `usd_census.py` (read-only stage censuses, reports in `docs/reports/`) |
| `renderer/experiments/` | measurement spikes (`spikes/`) and the M3 light probes (`probes/`) |
| `docs/reports/` | the milestone, spike and census reports the pages cite |
| `export/sky_presets.py` | host builder for the four clamped dome EXRs and their azimuth sidecars |
| `export/night_windows.py` | host builder for the window mask atlases, the night overlay, lamp manifests and beam sizing |

## Environment variables

| Variable | Used by | Meaning |
|---|---|---|
| `VALDADA_REPO` | `scene.py`, scripts | repository root |
| `VALDADA_SCENE` | `scene.py`, `kit_host.py` | stage path |
| `VALDADA_RENDERER_GROUND_LABELS` | `scene.py`, `kit_host.py` | `1`/`true`/`yes`/`on`: keep the renderer's ground labels |
| `VALDADA_DEBUG_STALE_DEPTH` | `capture.py` | `1`/`true`/`yes`/`on`: serve the previous depth buffer for the negative control |
| `VALDRADA_EXPOSURE_API` | `env.ExposureController` | `1`: try `OmniRtxCameraExposureAPI_1` instead of the global tonemap path |
| `VALDRADA_GROUND_CLASSES` | core | `0`: disable the core's ground fill for every renderer |
| `VALDRADA_RENDER_RADIUS` | core | actor region radius in metres (default 300) |
| `VALDRADA_CAPTURE_TIMEOUT_MS` | core | capture answer timeout (default 180,000) |
| `VALDADA_INSTANCE_LABEL_BUDGET` | `scene.py`, `kit_host.py` | `full`, `instancers` or `static`: how many static class labels the stage keeps; `--instance-label-budget` wins |
| `VALDRADA_CELLCACHE` | core, `replay.mjs` | cell/chunk cache root; default `/data0/projectnyc_aux/cellcache` |
| `VALDRADA_TILES`, `VALDRADA_TILE_CACHE`, `VALDRADA_SKY` | core and tools | compiled tile set, cached laid tiles, sky EXR for `load_scene.py` |
| `VALDADA_CORE_HOST`, `VALDADA_CORE_PORT` | compose `renderer` service (the port comes from `PORT`) | core address |
| `OMNI_KIT_ACCEPT_EULA`, `OMNI_KIT_ALLOW_ROOT` | container | Kit startup |

The complete variable list is in [CLI and environment](/reference/cli-and-env).

## Related

- [Render protocol](/reference/render-protocol) — messages and formats.
- [USD scene layout](/reference/usd-scene-layout) — the stage the pools draw into.
- [How to run the Omniverse renderer](/how-to/run-omniverse-renderer) and [run the checks](/how-to/run-omniverse-checks).
- [Measurements](/reference/measurements) — the numbers from these runs.
- [Explanation: Omniverse status and risks](/explanation/omniverse-status-and-risks).
