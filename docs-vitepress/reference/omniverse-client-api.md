---
title: "Omniverse renderer internals (valdrada_omni)"
kind: reference
---

# Omniverse renderer internals (`valdrada_omni`)

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

::: tip To get frames from Python, use `spatialtwin`
This page documents the renderer process (`valdrada_omni`), which your scripts never import. To get RGB, depth and
semantic frames from Omniverse in a Python script, use the `spatialtwin` package and follow [Connect Python to the
Omniverse renderer](/how-to/run-omniverse-renderer).
:::

`tools/usd/omniverse/valdrada_omni/` is the renderer client for the `omniverse` backend. It speaks
`valdrada.render/0` on a TCP socket, decodes the core's actor state, draws it into an OpenUSD stage, and answers camera
captures with rgba8, class, instance and depth planes and a labels block. The wire messages are in
[Render protocol](/reference/render-protocol); the framing is in [Wire protocol](/reference/wire-protocol). The module
roster and host entry points are in [Omniverse client modules](/reference/omniverse-client); why the client is split
this way is in [Architecture with Isaac Sim, Kit and Replicator](/explanation/omniverse-architecture).

Package version: `valdrada_omni 0.1.0` (`protocol.VERSION`, `valdrada_omni.__version__`).

::: warning Import boundary
`link.py`, `protocol.py`, `actors.py` and `client.py` import neither `omni`, `isaacsim`, `pxr` nor `usd`; they run on
the host with the standard library and numpy. `capture.py`, `scene.py`, `env.py` and `night.py` import `pxr`/`omni`/`carb` lazily inside
their functions; `labels.py` is numpy and stdlib only. `pools.py`, `writers.py`, `walker_pool.py` and
`walker_writers.py` import `pxr` at module level; `kit_host.py` imports `isaacsim` in `main()`. The package cannot be
imported in full on a host without usd-core.
:::

## Package modules

| Module | Imports | Public surface |
|---|---|---|
| `__init__.py` | — | re-exports the transport/state names in `__all__`; `__version__` |
| `link.py` | stdlib | `KIND_JSON`, `KIND_BLOB`, `MAX_FRAME`, `SOCKET_BUFFER`; `Message`; `Link` |
| `protocol.py` | numpy | message constants, five dataclasses, param builders, plane codecs, parsers |
| `actors.py` | numpy | ATRK dtypes and `FrameBlock`, `parse_frame_block`, `ActorDiff`, `ActorTable`, frame/signal helpers |
| `client.py` | numpy | `CaptureReply`, `SolidCapture`, `RendererClient` |
| `capture.py` | numpy; `omni`/`pxr` lazily | `SERVED`, `GUIDES`, `tile_grid`, `gpu_headroom_error`, `load_class_table`, `Capturer` |
| `labels.py` | numpy | `Actor`, `LabelState`, `heading`, label constants |
| `scene.py` | stdlib; `pxr`/`omni` lazily | stage path helpers, `open_stage`, label-budget and look functions |
| `env.py` | numpy; `pxr`/`carb` lazily | M3 preset table, `EnvState`, `EnvApplier`, `ExposureController`, meter helpers |
| `night.py` | numpy; `pxr` lazily | M3 night overlay, lamp/beam manifest and selection |
| `kit_host.py` | numpy; `isaacsim`/`omni` lazily | `Host`, `parse_args`, `main` |
| `pools.py` | numpy, pxr | `classify_vehicle`, `CullPolicy`, `VehiclePool`, fleet tables |
| `writers.py` | numpy, pxr | `PoseWriter`, `UsdWriter`, `FabricWriter`, lamp/wheel constants, `kind_asset` |
| `walker_pool.py` | numpy, pxr | `pose_at`, `procedural_body_index`, `WalkerPool` |
| `walker_writers.py` | numpy, pxr | `SkelWriter`, `UsdSkelWriter`, `FabricSkelWriter`, `UsdSkelAnimation` |
| `rigid.py` | numpy, pxr | `RigidDrawer`: pooled boxes, cylinders and models drawn from a pose array (train cars, vehicle boxes, walker stand-ins) |
| `trains.py` | numpy, pxr | `TrainPool`: the frame block's train cars as rigid prims; `BOX_DIMS`, `BOX_LIFT`, `BOX_COLOR` |
| `__main__.py` | — | `main(argv=None)`; the host-only stub entry point |
| `dev_session.py`, `kit_dev.py` | stdlib; `omni` lazily | the persistent dev renderer: the in-Kit reload/attach side and the checks' helper (`kit_dev.install`); see the dev-kit session how-to |
| `kit_parity_host.py` | as `kit_host.py` | the Kit renderer of `check_actors_parity.py`: `kit_host.main` with controlled inputs (lamp bytes, train cars, a kind with no prototype, a walker with no body) from environment variables and a control file; not used outside that check |
| `conformance_api.py` | `spatialtwin` (PythonAPI) | 37-surface API harness: `unit`, `code_of`, `record`, `exercise`, `drain`, `timing_errors`, `main` |
| `conformance_sizes.py` | `spatialtwin` (PythonAPI) | `image_size` ladder 640×360 to 8192×8192: delivered frame or per-sensor error row, GPU MiB, `sizes.json` |

`__init__.__all__` exports: `API_IDS_BELOW`, `ActorDiff`, `ActorTable`, `CaptureReply`, `CaptureRequest`, `ErrorReply`,
`FrameBlock`, `HelloResult`, `Link`, `LoadSet`, `Message`, `RendererClient`, `SolidCapture`, `StateEvent`,
`api_to_tile`, `build_result`, `decode_signal`, `hello_params`, `loaded_params`, `parse_capture`, `parse_error`,
`parse_hello`, `parse_load`, `parse_state`, `quat_yaw`, `result_params`, `signal_names`, `tile_to_api`, `__version__`.
`__init__` does **not** import the Kit-side modules.

## Threads

| Thread | Created by | Runs | May touch |
|---|---|---|---|
| link reader | `Link.start()`; daemon, name `valdrada-link` | `Link._reader`: connect/retry, read frames, enqueue `Message` | socket, inbox queue, pending-capture set; never the `ActorTable`, a handler, USD or Kit |
| dispatch | `RendererClient.start()`; daemon, name `valdrada-renderer` | `RendererClient._loop`: take the connection edge, send hello, poll, `dispatch` | `ActorTable`, handlers, all client stats |
| caller / Kit main | `RendererClient.pump()` in `kit_host.py` | drains the same inbox and calls `dispatch` on the calling thread | everything, including `pxr`, Replicator and Fabric |
| Kit main (host) | `kit_host.main` | stage edits, pools, capture, `writer.sync()`, idle `simulation_app.update()` | stage, pools, writers, label snapshot |

| Invariant | Meaning |
|---|---|
| one handler thread | `start()` mode runs every handler on the dispatch thread, never on the Kit main thread; `pump()` mode runs them on the caller's thread |
| reader isolation | the link reader never decodes state, calls a handler or touches a stage; `RendererClient` owns the table |
| serialised sends | `Link.send` holds `_send_lock` across the JSON frame and its blobs, so a capture result may be sent from any thread without interleaving |
| one log sink | `RendererClient` wraps the supplied `log` in a lock: the reader and dispatch thread both log |
| pending set | capture ids are noted in `Link`, not the client, so `stop()` can answer them from any thread |
| stage confinement | only the dispatch/pump thread edits USD; `Host.on_state` opens a `Usd.EditContext`, closes it, then calls `writer.sync()` |

## Lifecycle

![Renderer client message lifecycle: hello on every connection edge, hello result, load answered by loaded, state to the table, capture to the handler and result back, renderer_exiting at shutdown](/diagrams/api-omni-lifecycle.svg)

*What to notice: the hello is sent from `take_connected_edge()`, so every reconnect re-announces the renderer; `render.loaded` echoes the load set's `seq`; a capture is answered even when its handler raises.*

| Direction | Message | Client action | Answer |
|---|---|---|---|
| renderer → core | `render.hello` | `RendererClient.send_hello()` on every fresh connection edge | core `result` with protocol, API version, class table, kinds, variants, env, view, `load` |
| core → renderer | hello `result` | `parse_hello`; `table.set_kinds`; `on_hello`; hello's `load` applied with `count=False` | `render.loaded` with `pending: 0` |
| core → renderer | `render.load` | `parse_load`; `on_load(load)` | `render.loaded`; `pending`/`resident` from the handler, else 0 and cell/chunk/tile counts |
| core → renderer | `render.state` | `parse_state`; `table.apply_state`; append to `state_events`; `on_state(table)` | none |
| core → renderer | `render.capture` | `parse_capture`; note pending; `on_capture(request)`, or `SolidCapture` when it returns `None` | `render.result` with params and blobs; `internal` on a handler exception |
| core → renderer | error object | `parse_error`; `last_error`; `on_error(err)`; stats `error` | none |
| renderer → core | `render.result` | sent from `_on_capture` | core `result` ack (counted as `ack`) |
| `stop()` | — | set stop event; `Link.cancel_pending()`; join dispatch; close socket | one `render.result` per pending capture, `error.code = "renderer_exiting"` |

`start()` returns the client; `stop()` returns the number of captures answered `renderer_exiting`; `close` is an alias of
`stop`; `with RendererClient(...) as client:` calls `start()` and `stop()`.

## `valdrada_omni.link`

| Constant | Value | Meaning |
|---|---|---|
| `KIND_JSON` | `1` | frame kind for a UTF-8 JSON payload |
| `KIND_BLOB` | `2` | frame kind for a binary blob |
| `MAX_FRAME` | `1 GiB` | largest accepted frame, header included; a larger length is a `ConnectionError` |
| `SOCKET_BUFFER` | `8 MiB` | requested `SO_RCVBUF`/`SO_SNDBUF`; a refusal is ignored |

Frame: `[u32 big-endian N][u8 kind][N-1 bytes payload]`. A JSON object with `blobs: n` is followed by `n` blob
frames. The reader drops a non-JSON or non-object frame; an announced non-blob frame raises `ConnectionError` and
reconnects.

### `Message`

| Field | Type | Meaning |
|---|---|---|
| `json` | `dict` | the decoded JSON object |
| `blobs` | `list[bytes]` | the blobs that followed, in order |

`__slots__ = ("json", "blobs")`. `repr` shows `event`, else `method`, else `"reply"` for an object with `result`.

### `Link`

| Member | Signature | Returns / type | Meaning |
|---|---|---|---|
| `__init__` | `(host="127.0.0.1", port=2000, *, connect_timeout=5.0, retry_seconds=1.0, log=None)` | `Link` | one socket to the core; `retry_seconds` is the sleep after a failed connect or a lost connection |
| `start` | `()` | `Link` | starts the daemon reader; idempotent while a thread exists |
| `close` | `()` | `None` | stops the reader, shuts the socket down, joins up to 5 s, discards queued messages |
| `connected` | property | `bool` | whether a socket is currently installed |
| `take_connected_edge` | `()` | `bool` | true once after each successful connect; the caller re-sends `render.hello` |
| `poll` | `(timeout=0.0)` | `Message \| None` | next completed message; `0`/`None` is non-blocking, a positive value waits that long |
| `send` | `(msg: dict, blobs=())` | `bool` | frames and sends one message; adds `blobs: n`; `False` if serialisation or the socket fails |
| `note_pending` | `(capture: int, waiting: bool)` | `None` | adds/removes a capture id from the pending set |
| `cancel_pending` | `()` | `int` | sends `render.result` with `renderer_exiting` for every pending id and returns how many |

`send` uses `json.dumps(..., separators=(",", ":"), allow_nan=False)`; a `TypeError`/`ValueError` is logged and returns
`False`, never raised. The reader reconnects for `EOFError`, `OSError` or `ConnectionError`; connect failures retry
forever while `start()` is active. Pending ids are not cleared by a disconnect; they leave the set when answered or by
`cancel_pending()`.

## `valdrada_omni.protocol`

### Constants

| Constant | Value | Meaning |
|---|---|---|
| `RENDER_PROTOCOL` | `"valdrada.render/0"` | protocol name sent in the hello |
| `RENDERER` | `"omniverse"` | renderer name sent in the hello |
| `VERSION` | `"valdrada_omni 0.1.0"` | version string sent in the hello |
| `METHOD_HELLO` / `METHOD_LOADED` / `METHOD_RESULT` | `render.hello` / `render.loaded` / `render.result` | methods the renderer sends |
| `EVENT_STATE` / `EVENT_LOAD` / `EVENT_CAPTURE` | `render.state` / `render.load` / `render.capture` | events the core sends |
| `OUTPUTS` | `("rgb", "semantic", "instance", "depth", "labels")` | all five protocol outputs |
| `OUT_FORMAT` | `{"rgb": "rgba8", "semantic": "class_u8", "instance": "instance_rgba8", "depth": "depth_f32", "labels": "labels"}` | output → format name |
| `ID_MUL` | `3_635_641` | label id → instance code multiplier (`segRender.js`) |
| `ID_INV` | `5_029_001` | instance code → label id multiplier |
| `ID_MOD` | `1 << 24` | code modulus |
| `DEFAULT_MAX_SIZE` | `(3840, 2160)` | default hello `max_size`; the capture path accepts `1..ACCEPT_MAX_SIZE` |
| `ACCEPT_MAX_SIZE` | `8192` | largest capture side, clamped |
| `MAX_SPP` | `4096` | largest path-tracer sample count, clamped |
| `GUIDE_OUTPUTS` | `("albedo", "normal")` | denoiser guides: served, never announced |

### `LoadSet`

| Field | Type / default | Meaning |
|---|---|---|
| `frame` | `int = 0` | frame the load set was built at |
| `seq` | `int \| None = None` | load-set sequence; `render.loaded` must echo it or the core ignores the answer |
| `centre` | `tuple = ()` | the first camera's position, metres |
| `tier` | `str \| None` | tier name |
| `cells` | `list[str]` | resident cells |
| `cells_missing` | `list[str]` | cells the core could not bake |
| `chunks` | `list[str]` | resident chunks |
| `fading` | `list` | `[chunk, opacity, ttl]` rows |
| `landmarks` | `list` | landmark rows |
| `tiles` | `list[str]` | near-ring tiles |
| `cameras` | `list[tuple[float, float]]` | x and z of every camera of the load set, metres; present only when the hello sent `load_cameras` (`--stream`), else empty |
| `raw` | `dict` | the original params, excluded from `repr`/comparison |

### `StateEvent`

| Field | Type / default | Meaning |
|---|---|---|
| `frame` | `int = 0` | simulation frame |
| `timestamp` | `float = 0.0` | simulation time, seconds |
| `dt` | `float = 0.0` | step, seconds |
| `env` | `dict` | `time_of_day`, `night` (0–1), `rain` (0–1), `clock` (s) |
| `view` | `dict` | `pos` (m, renderer frame), `quat` (xyzw), `fov_y_deg`, `aspect` |
| `adds` | `list[dict]` | static actor records first seen this tick |
| `removes` | `list[int]` | ids that left |
| `signals` | `list[dict] \| None` | junction list, sent when it changes |
| `blobs` | `list[bytes]` | `blobs[0]` is one ATRK v1 frame block |
| `raw` | `dict` | original params |

### `CaptureRequest`

| Field | Type / default | Meaning |
|---|---|---|
| `capture` | `int = 0` | capture id; echoed in `render.result` |
| `frame` | `int = 0` | frame the group was captured at |
| `timestamp` | `float = 0.0` | simulation time, seconds |
| `primary` | `bool = False` | this group is the tick's own view |
| `sensors` | `list[int]` | sensor ids in the group |
| `outputs` | `list[str]` | outputs requested, in blob order after `labels` is removed |
| `width`, `height` | `int = 0` | pixels |
| `fov` | `float = 90.0` | horizontal fov, degrees |
| `transform` | `dict` | group pose in the API frame (x east, y north, z up) |
| `camera` | `dict` | `pos` (m), `quat` (xyzw), `fov_y_deg`, `aspect`, `near`, `far`; renderer frame |
| `amodal` | `int = 0` | how many largest rows also get amodal fields |
| `min_pixels` | `int = 30` | smallest row area, pixels |
| `exposure` | `dict = {"mode": "auto", "compensation": 0}` | RGB exposure request |
| `mode` | `str \| None` | `"pathtrace"` for a path-traced RGB camera; anything else is raster |
| `spp` | `int = 1` | path-tracer samples per pixel, clamped to 1–4096 |
| `denoise` | `bool = True` | the path tracer's denoiser on the last sample |
| `warm` | `int \| None` | frames before the one read; `None` = 16 after a cut, else 1 |
| `burst` | `bool = False` | warm frames in one tick; this renderer always renders them in one call |
| `raw` | `dict` | original params |

### `HelloResult`

| Field | Type / default | Meaning |
|---|---|---|
| `protocol` | `str` | protocol name |
| `api_version` | `str` | core API version |
| `geo_origin` | `dict` | `lat`, `lon` of the world origin |
| `frame`, `timestamp` | `int`, `float` | the core's clock at the hello |
| `classes` | `list[dict]` | segmentation table rows `id`, `name`, `rgb`, `isthing` |
| `vehicle_kinds` | `list[dict]` | per kind index: `kind`, `size` `[w, h, l]` m, `wheelbase` m, `hubs` (wheel centres/radii), `articulated` (pivot/tow) or null, `palette` |
| `walker_variants` | `list[dict]` | crowd variants: `index`, `body`, `age`, `build`, `height`, `weight`, … |
| `train_kinds` | `list[str]` | train car kinds (`r62a`, `m7a`, `m8` today) |
| `env`, `view` | `dict` | initial environment and view |
| `load` | `LoadSet \| None` | the hello's current load set |
| `formats` | `dict` | output → format name |
| `raw` | `dict` | original result object |

### `ErrorReply`

| Field | Type / default | Meaning |
|---|---|---|
| `id` | `int \| None` | request id the error answers |
| `code` | `str = "internal"` | protocol error code |
| `message` | `str \| None` | human-readable text |

### Message builders

| Function | Signature | Returns | Meaning |
|---|---|---|---|
| `hello_params` | `(outputs=OUTPUTS, *, renderer=RENDERER, version=VERSION, max_size=DEFAULT_MAX_SIZE, tier="high", amodal=True, gpu=None)` | `dict` | hello params; `max_size` is cast to two ints; `gpu` is the name of the GPU Kit renders on, read by the host (`capture.gpu_name`, the `--gpu` index; the first NVIDIA GPU by default) and left out when none can be named; `protocol` reads no device state |
| `loaded_params` | `(frame, seq=None, pending=0, resident=None)` | `dict` | adds `seq` only when not `None`, `resident` only when not `None` |
| `result_params` | `(capture, frame, width, height, outputs, *, labels=None, depth_max=None, timing=None)` | `dict` | always has `labels`, `depth_max`, `timing` keys |
| `error_result_params` | `(capture, code, message=None, frame=None)` | `dict` | `{"capture", ["frame"], "error": {"code", ["message"]}}` |
| `build_result` | `(request, planes, *, labels=None, depth_max=None, timing=None)` | `(dict, list[bytes])` | blobs in `request.outputs` order, `labels` excluded; `KeyError` when a requested plane is absent |

`build_result` accepts a `CaptureRequest` or a raw mapping; a plane may be `bytes`, `bytearray`, `memoryview`, or any
object convertible with `bytes()`.

### Plane codecs

| Function | Accepted input | Output | Raises |
|---|---|---|---|
| `rgba8(pixels)` | H×W×4 `uint8` | H×W×4 bytes, rows top to bottom | `ValueError` |
| `class_u8(classes)` | H×W `uint8` | H×W bytes | `ValueError` |
| `depth_f32(depth_m)` | 2-D numeric array; cast to little-endian float32 | H×W×4 bytes, metres along the view axis | `ValueError` if not 2-D |
| `code_for_id(instance_id)` | id or array | `uint32` array, `id * 3_635_641 mod 2^24` | none |
| `id_for_code(code)` | code or array | `uint32` array, `code * 5_029_001 mod 2^24` | none |
| `instance_rgba8(codes, shape=None)` | H×W `uint32` codes, or any shape with `shape` | H×W×4 bytes; `r` low byte, `g` middle, `b` high, `a = 255` | `ValueError` without a 2-D code array or explicit shape |
| `instance_rgba8_from_ids(instance_ids, shape=None)` | label ids | the same packing after `code_for_id` | as above |

### Parsers

| Function | Input | Returns | Notes |
|---|---|---|---|
| `parse_load(msg)` | `Message` or mapping | `LoadSet` | missing lists become empty |
| `parse_state(msg)` | `Message` or mapping | `StateEvent` | `actors.add`/`actors.remove`; `signals` only for a list/tuple |
| `parse_capture(msg)` | `Message` or mapping | `CaptureRequest` | `exposure` defaults to auto/0 |
| `parse_hello(msg)` | `Message` or mapping | `HelloResult` | unwraps a `result` object; parses a nested `load` |
| `parse_error(msg)` | `Message` or mapping | `ErrorReply \| None` | `None` when there is no `error` object |
| `is_event(msg, name=None)` | `Message` or mapping | `bool` | optional exact event name |
| `is_hello_result(msg)` | `Message` or mapping | `bool` | a `result` mapping containing `protocol` |
| `class_names(hello)` | `HelloResult`, `Message`, mapping | `dict[int, str]` | skips class rows without `id` |

## `valdrada_omni.actors`

Frame: metres; `x` east, `y` up, `z` south (north is `-z`). This is the tile frame and the capture camera frame; no
axis swap is applied on the Kit side.

| Constant | Value | Meaning |
|---|---|---|
| `VEHICLE_BYTES` / `WALKER_BYTES` / `TRAIN_BYTES` | `52` / `44` / `72` | record sizes asserted against the dtypes |
| `API_IDS_BELOW` | `1_000_000` | ids below this are API-spawned; labels key them `api<id>` |
| `SIGNAL_NAMES` | `("red", "amber", "green")` | signal state names |
| `VEHICLE_DTYPE`, `WALKER_DTYPE`, `TRAIN_DTYPE` | numpy structured dtypes, little-endian | field layouts below |

### Vehicle record, 52 bytes

| Offset | Field | Type | Meaning |
|---:|---|---|---|
| 0 | `id` | `<u4` | actor id |
| 4 | `x`, `y`, `z` | `<f4` ×3 | body origin: ground centre of the model, metres |
| 16 | `qx`, `qy`, `qz`, `qw` | `<f4` ×4 | body rotation (yaw plus model pitch/roll) |
| 32 | `v` | `<f4` | speed along the path, m/s |
| 36 | `spin` | `<f4` | absolute wrapped wheel angle, radians |
| 40 | `steer` | `<f4` | front wheel steer, radians, + left |
| 44 | `bend` | `<f4` | articulated rear-body angle, radians; not drawn |
| 48 | `lamps` | `u1` | bit 0 head, 1 tail, 2 brake, 3 left blinker, 4 right blinker, 5 siren |
| 49 | `flags` | `u1` | bit 0 double-parked, bit 1 bus |
| 50 | `kind` | `<u2` | index into `hello.vehicle_kinds` |

### Walker record, 44 bytes

| Offset | Field | Type | Meaning |
|---:|---|---|---|
| 0 | `id` | `<u4` | actor id |
| 4 | `x`, `y`, `z` | `<f4` ×3 | feet on the pavement, metres |
| 16 | `yaw` | `<f4` | heading about +y; 0 faces +z |
| 20 | `v` | `<f4` | ground speed, m/s |
| 24 | `phase` | `<f4` | gait phase, fraction `[0, 1)` |
| 28 | `hz` | `<f4` | walk cycles per second |
| 32 | `sxz` | `<f4` | body scale across (build) |
| 36 | `sy` | `<f4` | body scale in height |
| 40 | `amp` | `u1` | 0 standing … 255 walking |
| 41 | `pose` | `u1` | 0 standing/walking; a seated pose id otherwise |
| 42 | `pace` | `<u2` | walk-rate factor × 10 000 |

### Train record, 72 bytes

| Offset | Field | Type | Meaning |
|---:|---|---|---|
| 0 | `id` | `<u4` | car id |
| 4 | `x`, `y`, `z` | `<f4` ×3 | car body centre at rail height |
| 16 | `yaw` | `<f4` | heading about +y; model faces +x at yaw 0 |
| 20 | `ta_x`, `ta_y`, `ta_z`, `ta_yaw` | `<f4` ×4 | leading truck pose |
| 36 | `tb_x`, `tb_y`, `tb_z`, `tb_yaw` | `<f4` ×4 | trailing truck pose |
| 52 | `roll` | `<f4` | wrapped wheel angle, radians |
| 56 | `doors` | `<f4` | door opening, 0–1 |
| 60 | `v` | `<f4` | speed, m/s |
| 64 | `lamps` | `u1` | front white / front red / rear white / rear red bits |
| 65 | `kind` | `u1` | index into `hello.train_kinds` |
| 66 | `flags` | `u1` | reversed, last car, in station, end of drawn track |
| 67 | `side` | `i1` | platform side, `+1` or `-1` |
| 68 | `num`, `dest` | `u1` ×2 | car-number and destination decal indices |
| 70 | `reserved` | `<u2` | — |

### `FrameBlock`

| Member | Type | Meaning |
|---|---|---|
| `vehicles`, `walkers`, `trains` | structured `np.ndarray` | read-only views into the blob |
| `signal_bytes` | `np.ndarray` (`uint8`) | one state byte per signalised junction |
| `empty()` | classmethod → `FrameBlock` | four empty arrays |
| `counts` | property → `dict` | `vehicles`, `walkers`, `signals`, `trains` |
| `vehicle_ids`, `walker_ids`, `train_ids` | property → `np.ndarray` | id columns |
| `vehicle_positions`, `vehicle_quats` | property → `(N,3)`, `(N,4)` | pose arrays, tile frame |
| `vehicle_yaws` | property → `(N,)` | heading about +y, radians |
| `walker_positions` | property → `(N,3)` | feet positions |
| `walker_amp` | property → `(N,)` float | `amp / 255`, 0 standing, 1 walking |
| `walker_pace` | property → `(N,)` float | `pace / 10000` |
| `signal_states()` | → `list[tuple[int, int]]` | `(north-south, east-west)` states, 0 red / 1 amber / 2 green |
| `__len__()` | → `int` | vehicles + walkers + trains; signals excluded |

`parse_frame_block(blob)` reads the 8-byte header as four little-endian `u16` counts (`nv`, `nw`, `ns`, `nt`), then the
records in order, with the signal bytes padded to a 4-byte boundary. `ValueError` for fewer than 8 bytes or a short
block; extra trailing bytes are ignored.

| Helper | Signature | Returns | Meaning |
|---|---|---|---|
| `api_to_tile` | `(x, y, z)` | `(x, z, -y)` | API frame (x east, y north, z up) → tile frame |
| `tile_to_api` | `(x, y, z)` | `(x, -z, y)` | tile frame → API frame |
| `decode_signal` | `(byte)` | `(ns, ew)` | bits 0–1 north-south, bits 2–3 east-west, each 0–2 |
| `signal_names` | `(byte)` | `(ns_name, ew_name)` | names, clamping a value above 2 to `green` |
| `quat_yaw` | `(qx, qy, qz, qw)` | `float` | heading about +y, radians; model faces +z at yaw 0 |

### `ActorDiff`

| Field | Type / default | Meaning |
|---|---|---|
| `frame` | `int = 0` | state frame |
| `timestamp`, `dt` | `float = 0.0` | seconds |
| `adds` | `list[dict]` | add records that created a new static entry |
| `removes` | `list[int]` | ids that had a static entry and were removed |
| `moved` | `list[int]` | union of the three moved lists |
| `moved_vehicles`, `moved_walkers`, `moved_trains` | `list[int]` | ids whose pose changed by more than `1e-6` in any component |
| `env`, `view` | `dict` | the state's environment and view |
| `block` | `FrameBlock \| None` | the frame block applied |
| `counts` | property → `dict` | `block.counts`, or `{}` |

### `ActorTable`

| Attribute | Type | Meaning |
|---|---|---|
| `static` | `dict[int, dict]` | id → add record (type, kind name, paint, variant, parked pose, …), merged on re-send |
| `latest` | `dict[int, dict]` | id → static fields merged with the newest frame row |
| `block` | `FrameBlock` | newest frame block |
| `diff` | `ActorDiff \| None` | newest diff |
| `env`, `view` | `dict` | newest environment and view |
| `signal_list` | `list[dict]` | newest junction list |
| `vehicle_kinds` | `list[dict]` | hello table with an added `index` |
| `vehicles`, `walkers`, `trains` | property → `np.ndarray` | the block's structured arrays |
| `counts` | property → `dict` | block counts plus `static` and `parked` |

| Method | Signature | Returns | Meaning |
|---|---|---|---|
| `set_kinds` | `(vehicle_kinds)` | `None` | copies the hello table and adds `index` = position |
| `kind_entry` | `(kind_index)` | `dict \| None` | hello row for an index |
| `kind_name` | `(kind_index)` | `str \| None` | `entry["kind"]`, the prototype key |
| `vehicle_kind_names` | `()` | `list[str \| None]` | one name per vehicle row |
| `walker_variants` | `()` | `list[int \| None]` | variant from each walker's add record |
| `by_id` | `(actor_id)` | `dict \| None` | the merged `latest` record |
| `ids` | `()` | `list[int]` | sorted `latest` keys |
| `signal_states` | `()` | `list[dict]` | per junction `ns`, `ew`, `ns_name`, `ew_name`, plus `id`/`key`/`x`/`z` when the signal list has them |
| `add` | `(records)` | `list[dict]` | applies records; returns only newly added static entries |
| `remove` | `(ids)` | `list[int]` | ids actually removed |
| `apply_frame` | `(block)` | `ActorDiff` | updates poses and `latest`; computes moved lists |
| `apply_state` | `(state)` | `ActorDiff` | adds, removes, signals, env/view, `parse_frame_block(blobs[0])`, then `apply_frame` |

A frame-only vehicle or walker (one with no add record) gets `{"id", "type": "vehicle"}` or
`{"id", "type": "walker"}`, plus `"api": True` below `API_IDS_BELOW`; a frame-only train gets
`{"id", "type": "train"}` without `api`. `_row_dict` maps a block row's `kind` to `kind_index`; the name is resolved
from the hello table and stored as `kind`.

![Render state call graph: parse_state, ActorTable add/remove and frame block, ActorDiff, vehicle and walker pools, pose and skeleton writers, and the capture-time label snapshot](/diagrams/api-omni-state-flow.svg)

*What to notice: the state path and the capture path meet at the label snapshot; the pools consume the diff, the writers only write, and no USD edit happens on the reader thread.*

### Add records

The core sends static add records on the tick an id is first seen. The table lists the fields the client reads; other
fields are preserved in `static`/`latest`.

| Type | Fields | Meaning |
|---|---|---|
| moving vehicle (`type: "vehicle"`) | `id`, `kind`, `seed`, `color`, `col`, `metal`, `grime`, `rough`, `f0`, `f1`, `api?` | `col` linear RGB; `metal`/`grime`/`rough` paint finish; `api` marks an API-spawned id |
| parked vehicle (`type: "parked"`) | `id`, `kind`, `kind_index`, `x`, `y`, `z`, `q`, `seed`, `col`, `metal`, `grime`, `rough` | static pose and paint; no frame row |
| walker (`type: "walker"`) | `id`, `variant`, `outfit`, `bagTone`, `umbTone`, `color`, `col`, `speed`, `phase0`, `f0`, `f1`, `api?` | `variant` is a crowd skin in `[0, 1)`; `outfit` bits 4 backpack, 8 bag |
| train car (`type: "train"`) | `id`, `key`, `service`, `run`, `car`, `kind`, `num`, `dest`, `f0`, `f1` | consist identity; the frame block carries the pose |

## `valdrada_omni.client`

### `CaptureReply`

| Field | Type / default | Meaning |
|---|---|---|
| `params` | `dict` | `render.result` params |
| `blobs` | `list[bytes]` | planes in `outputs` order, labels excluded |

### `SolidCapture`

| Constructor parameter | Default | Meaning |
|---|---|---|
| `rgb` | `(24, 32, 48, 255)` | RGBA value of the solid rgb plane |
| `class_id` | `3` | class id of the semantic plane |
| `instance_code` | `0` | instance code packed into the instance plane |
| `depth` | `50.0` | depth value, metres |
| `depth_max` | `20000.0` | `depth_max` in the result |
| `log` | `None` | unused sink |

`__call__(request)` returns a `CaptureReply` with one synthetic plane per non-`labels` output, cached per
`(output, width, height)`, and a labels block with an empty `instances`/`classes` list and a camera K computed from the
request's `camera.fov_y_deg`. An output outside `OUT_FORMAT` produces `error_result_params(..., "unsupported_output")`.
`timing` is `{"synthetic": True}`.

### `RendererClient`

| Parameter | Default | Meaning |
|---|---|---|
| `host`, `port` | `"127.0.0.1"`, `2000` | core renderer address |
| `handlers` | `None` | mapping or object with any of the five handlers below; `None` means every event uses the defaults |
| `outputs` | `protocol.OUTPUTS` | announced outputs, and the blob order |
| `renderer` | `"omniverse"` | hello renderer name |
| `version` | `VERSION` | hello version |
| `max_size` | `(3840, 2160)` | hello maximum capture size |
| `tier` | `"high"` | hello tier |
| `amodal` | `True` | hello amodal flag; capture-side amodal is `Capturer.amodal_enabled` |
| `log` | `None` | sink; default prints with `flush=True` |
| `gpu` | `None` | the hello's `gpu`: the name of the GPU Kit renders on (omitted when `None`) |
| `load_cameras` | `False` | the hello's `load_cameras`: every `render.load` also carries the cameras' x and z (`LoadSet.cameras`); `kit_host.py --stream` sets it |
| `coalesce_states` | `False` | `pump()` hands the `on_state` handler one state per run of queued states (every state still updates the table); `--stream` turns it on, because while `world.wait_until_loaded` waits the core sends a state every 100 ms and the tile chunks run between pump calls |

| Handler | Signature | Return | Called on |
|---|---|---|---|
| `on_hello` | `(hello: HelloResult)` | any | dispatch thread / pump caller, after `table.set_kinds` and before the hello's load answer |
| `on_load` | `(load: LoadSet)` | `int \| Mapping \| None` | on a `render.load` event only (not the hello's load); mapping may carry `pending` and `resident` |
| `on_state` | `(table: ActorTable)` | any | after `table.apply_state` |
| `on_capture` | `(request: CaptureRequest)` | `CaptureReply \| (params, blobs) \| Mapping \| object with .params \| None` | on a capture; `None` runs `SolidCapture` |
| `on_error` | `(err: ErrorReply)` | any | on an error object |

| Member | Signature | Returns | Meaning |
|---|---|---|---|
| `start` | `()` | `RendererClient` | starts the link reader and the dispatch thread |
| `stop` | `()` | `int` | stops dispatch, answers pending captures `renderer_exiting`, closes the link; returns the count |
| `close` | alias of `stop` | `int` | — |
| `running` | property | `bool` | stop event not set |
| `pump` | `(max_messages=64, timeout=0.0)` | `int` | sends hello on an edge, dispatches up to the limit on the caller's thread, returns how many; the first poll uses `timeout`, later polls are non-blocking |
| `send` | `(method, params, blobs=())` | `bool` | sends with a fresh client request id |
| `send_hello` | `()` | `bool` | sends `render.hello` with the constructor's fields |
| `dispatch` | `(msg: Message)` | `None` | routes one message (table below) |
| `format_stats` | `()` | `str` | one line of message counters |
| `link` | attribute | `Link` | transport |
| `table` | attribute | `ActorTable` | decoded state |
| `hello` | attribute | `HelloResult \| None` | newest hello |
| `last_load` | attribute | `LoadSet \| None` | newest load set |
| `last_error` | attribute | `ErrorReply \| None` | newest error |
| `stats` | attribute | `dict[str, int]` | counters |
| `state_events` | attribute | `list[tuple[float, StateEvent]]` | monotonic receive time and event, capped at 1024 |
| `capture_times` | attribute | `list[dict]` | one record per answered capture, capped at 2048 |
| `stub` | attribute | `SolidCapture` | fallback handler |

| `dispatch` input | Action |
|---|---|
| an `event` equal to `render.state` / `render.load` / `render.capture` | `_on_state` / `_on_load` / `_on_capture` |
| any other `event` | `stats["other"] += 1` |
| an `error` object | `stats["error"] += 1`; `last_error`; log; `on_error` |
| a `result` with `protocol` | `parse_hello`; `table.set_kinds`; `stats["hello"] += 1`; `on_hello`; apply hello load |
| any other `result` | `stats["ack"] += 1` |
| anything else | `stats["other"] += 1` |

`stats` keys: `hello`, `load`, `state`, `capture`, `result`, `error`, `ack`, `other`, `exiting`.

`capture_times` record fields: `capture`, `frame`, `outputs` (list), `width`, `height`, `primary`, `ms` (wall time
around the handler and send), `blobs` (count), `bytes` (sum of blob lengths), `sent` (bool), `error` (the result's
`error.code` or `None`).

A handler exception in `_on_capture` is logged and answered as `error.code = "internal"`; it does not propagate. An
exception in any other handler propagates out of `dispatch`, so `pump` raises to its caller while `_loop` catches it,
counts `error` and keeps the thread alive. `RendererClient` is not restartable after `stop()` without a new instance
(the stop event stays set).

## `valdrada_omni.capture`

| Constant | Value | Meaning |
|---|---|---|
| `SERVED` | `("rgb", "semantic", "instance", "depth", "labels")` | outputs the hello announces |
| `GUIDES` | `("albedo", "normal")` | denoiser guides served without being announced (`protocol.GUIDE_OUTPUTS`) |
| `GUIDE_ANNOTATORS` | `{"albedo": "DiffuseAlbedo", "normal": "normals"}` | the Replicator AOV behind each guide |
| `CLASSES_JSON` | `tools/usd/omniverse/semantic_classes.json` | the 37-class protocol table |
| `H_APERTURE` | `20.955` mm | horizontal film aperture used for the focal length |
| `DEFAULT_SIZE` | `(1280, 720)` | warm-up size |
| `DEFAULT_NEAR` / `DEFAULT_FAR` | `0.1` / `20000.0` m | camera clipping defaults |
| `DEPTH_MAX_M` | `1000.0` m | `depth_max = min(far, DEPTH_MAX_M)` |
| `TILE_MAX_SIDE` | `4096` px | a capture with a side above this is tiled |
| `GPU_MIB_PER_MPX` / `GPU_RESERVE_MIB` | `450.0` / `1024.0` | the GPU-headroom estimate of a product's own cost (rgb, depth, semantic) per megapixel and the reserve |
| `GPU_ANNOTATOR_MIB_PER_MPX` | `{"instance": 96.0, "albedo": 48.0, "normal": 48.0}` | what each further annotator costs per megapixel (measured 80.3 / 42.2 / 42.2 MiB/Mpx on the RTX 3090, plus a margin) |
| `GPU_PT_MIB_PER_MPX` / `GPU_PT_RESERVE_MIB` | `150.0` / `1024.0` | free memory a path-traced capture needs: its accumulation and denoiser buffers per megapixel (an estimate) plus a fixed part |
| `GPU_UNKNOWN_MAX_PX` | `3840 * 2160` | without a readable `nvidia-smi` a product above this is refused |
| `PT_BOUNCES` / `PT_SPP_PER_FRAME` | `3` / `32` | path-tracer bounces and samples one Kit frame adds |
| `WARM_ON_CUT` / `WARM_DEFAULT` | `16` / `1` | warm frames after a cut and otherwise |
| `CUT_DISTANCE_M` / `CUT_ANGLE_DEG` | `3.0` / `10.0` | what makes a capture a cut |
| `STALE_DEPTH_ENV` | `"VALDADA_DEBUG_STALE_DEPTH"` | debug switch for the negative control |

### `load_class_table(path=CLASSES_JSON)`

Returns `(by_id, by_name)`: `dict[int, str]` and `dict[str, int]`. `ValueError` when the file has no id `0`; the file
read raises `FileNotFoundError`/`OSError`.

### `Capturer`

`Capturer` is not thread-safe: `attach_stage`, `warmup`, `settle` and `__call__` all touch Kit/Replicator/USD and run on
the Kit main thread.

| Parameter | Default | Meaning |
|---|---|---|
| `log` | `print` | log sink |
| `rt_subframes` | `2` | Replicator subframes per step |
| `class_table` | `CLASSES_JSON` | class-name table |
| `camera_path` | `"/Valdrada/Sensors/CaptureCam"` | the one camera prim, authored on the session layer |
| `label_source` | `"instance"` | `"instance"` = `instance_id_segmentation_fast`; `"semantic"` = the experimental class + `valdrada_key` path |
| `amodal_enabled` | `False` | enables the projected-cuboid amodal fields when the capture asks for `amodal > 0` |
| `instance_readout` | `"fast"` | `"fast"` = raw uint32 plane + cached uid map; `"legacy"` = Replicator `get_data()` |

| Attribute | Type | Meaning |
|---|---|---|
| `by_id`, `by_name` | `dict` | class table, replaceable from the hello |
| `sky_id` / `unlabelled_id` | `int` | `by_name["sky"]` (default 1) / `0` |
| `stage`, `camera`, `xform_attr` | USD objects | set by `attach_stage` |
| `rp`, `rp_path` | render product | the one cached product |
| `annotators` | `dict[str, Annotator]` | `rgb`, `depth`, `semantic`; `instance`, `albedo` and `normal` are attached lazily, on the first capture that asks |
| `labels` | `LabelState` | label state and the per-capture label work |
| `width`, `height` | `int` | current product size |
| `new_product` | `bool` | the next capture must warm the new product |
| `warmup_ms`, `first_capture_ms` | `float \| None` | timings |
| `captures` | `int` | answered captures |
| `stale_depth_debug` | `bool` | `VALDADA_DEBUG_STALE_DEPTH` is on |
| `instance_readout` | `str` | may fall back to `"legacy"` for the session |
| `label_source` | `str` | `"instance"` or `"semantic"` |

| Method | Signature | Returns | Meaning |
|---|---|---|---|
| `attach_stage` | `(stage)` | `None` | defines the perspective camera on the session layer, clipping `(0.1, 20000)`, and caches its transform op |
| `pose_from_scene_camera` | `(path="/Cam")` | `bool` | copies the scene camera's local-to-world transform, focal length, apertures and clipping; `False` when the prim is absent or not a camera |
| `warmup` | `(width=1280, height=720)` | `float` | creates the product if needed, renders one throw-away step, stores `warmup_ms`, returns it |
| `settle` | `(width, height)` | `float` | validates the size, creates the product if needed, renders one step; if the product is new, that step is its warm-up (`new_product` cleared) |
| `__call__` | `(request: CaptureRequest)` | `CaptureReply` | the capture handler (flow below) |

| Annotator | Attached | Init params | Read |
|---|---|---|---|
| `rgb` | with the product | — | RGBA array |
| `distance_to_image_plane` | with the product | — | float32 depth, metres along the view axis |
| `semantic_segmentation` | with the product | `{"colorize": False, "semanticTypes": ["class"]}`; adds `"valdrada_key"` when `label_source="semantic"` | id array + `idToLabels` names |
| `instance_id_segmentation_fast` | lazily, first `instance`/`labels` capture, `label_source="instance"` | `{"colorize": False}` | uid array + uid → prim path |
| `DiffuseAlbedo` | lazily, first capture that asks for `albedo` | — | diffuse albedo, half the product's resolution in Kit 106.5, nearest-neighbour upsampled to the plane |
| `normals` | lazily, first capture that asks for `normal` | — | world normals, encoded `0.5 + 0.5 n` |

`_ensure_product` reuses the product while the size matches; a size change detaches and destroys the old product, then
creates the new one. A product renders on every Kit app update, so the host throttles idle updates rather than disabling
the product.

Capture flow:

![Capture call graph: request, host cull/settle, one product, four annotators, class and instance conversion, label rows, build_result](/diagrams/api-omni-capture-flow.svg)

*What to notice: one `rep.orchestrator.step` per capture feeds every annotator; labels are arithmetic over the instance plane, not a second render; the depth plane uses `min(far, 1000 m)` as `depth_max`.*

| Stage | Behaviour |
|---|---|
| camera check | a missing or malformed camera block is raised as `BadRequest` and answered `bad_request` (`capture.py:83-124,1056`) |
| output check | any requested output outside `SERVED + GUIDES` returns `unsupported_output` naming it, with no planes |
| size | each side is clamped to `1..8192`; a non-RGB side above 4096 goes to `_capture_tiled` (an `rgb` request there answers `bad_request`) |
| GPU guard | free memory is read from the GPU Kit renders on (`--gpu`). A product of a new size first releases the current one, then must fit: 450 MiB/megapixel plus 96 (instance) / 48 (albedo) / 48 (normal) per annotator it carries, minus a 1 GiB reserve; annotators added to an existing product are costed alone. A path-traced capture also needs 150 MiB/megapixel + 1 GiB free. A refusal is answered `internal` and Kit is never asked to allocate; without a readable `nvidia-smi` a product above 3840x2160 is refused. A tile (at most 4096x4096) is the largest product ever created |
| product | `_ensure_product(width, height)`; a new product gets one warm-up step in `__call__` |
| instance annotator | attached when `instance` or `labels` is requested and `label_source == "instance"` |
| pose | `camera.pos`/`quat` applied as-is; `focal = (H_APERTURE/2) / (tan(fov_y/2) · aspect)`; vertical aperture `H_APERTURE/aspect`; offsets 0; clipping `near`/`far` |
| step | `rep.orchestrator.step(rt_subframes=self.rt_subframes, pause_timeline=True, delta_time=0.0)` |
| read | `_read`: rgb, depth, semantic, plus instance; an empty plane triggers up to two re-steps; after that `RuntimeError` |
| retry | `__call__` retries the step/read/convert sequence up to three times; the last exception is raised |
| rgb | shape must be `(height, width, ≥4)`; alpha forced to 255; `protocol.rgba8` |
| depth | `float32`, reshaped to the product; non-finite or `≥ min(far, 1000)` becomes `depth_max`; `protocol.depth_f32` |
| semantic | `class_plane`: label name → class id, then class 0 with depth `≥ 0.999 × depth_max` becomes the `sky` id; `protocol.class_u8` |
| guides | `albedo_plane` (`rgba8`, half-resolution AOV upsampled) and `normal_plane` (`rgba8`, `0.5 + 0.5 n`) |
| instance | `LabelState.instance_ids` or `instance_ids_from_semantic`; `protocol.instance_rgba8_from_ids` |
| labels | `LabelState.labels_block` only when `labels` is requested; `labels` params otherwise `None` |
| result | `protocol.build_result(request, planes, labels=labels, depth_max=min(far, 1000) if depth was asked, timing=msg)` |

Class mapping in `class_plane`: the semantic `idToLabels` value's `class` (or the value itself) is split at the first
comma; a known name maps through `by_name`; `BACKGROUND` / `UNLABELLED`, an empty name or an unknown name maps to `0`;
then Unreal's sky rule turns class 0 with depth `≥ 0.999 × depth_max` into the table's `sky` id (`capture.py:168-182`).

Instance readout, `label_source="instance"`:

| Mode | Read | Map | Verification / fallback |
|---|---|---|---|
| `fast` (default) | `AnnotatorCache.get_data(..., "cpu", do_copy=False)`; the first `uint32` plane of the right size, else a `uint8×4` view, else a float plane, else a `ctypes` wrap of `outputs:dataPtr` with strides | `outputs:ids`/`outputs:labels` token arrays, cached until `LabelState.generation`, `inputs:sdIMMinInstanceIndex` or `inputs:sdIMNumInstances` changes | on the first capture the buffer and a sample of uids are compared with `get_data()`; a mismatch raises, is caught, logs, and switches `instance_readout` to `legacy` for the session |
| `legacy` | `annotator.get_data()` | Replicator's per-capture `info.idToLabels` | none |

`_read_instance_fast` raising is non-fatal: `_read_instance` logs and calls `get_data()` that capture.

| Timing key | Unit | Present when | Meaning |
|---|---|---|---|
| `step_ms` | ms | always | `rep.orchestrator.step` |
| `read_ms` | ms | always | all annotator reads |
| `read_ms_by` | `dict[str, float]` | single-product capture | per-annotator read, 2 decimals |
| `convert_ms` | ms | always | plane conversion, instance mapping and label rows included |
| `subframes` | int | always | `rt_subframes` |
| `first` | bool | always | first capture on a new product |
| `renders` | int | always | frames drawn for this capture: warm and read steps × `rt_subframes`, or the path tracer's frames |
| `cut` | bool | raster, single-product capture | camera never seen, moved > 3 m or turned > 10° |
| `warm_frames`, `warm_steps` | int | raster, single-product capture | frames requested before the read; throw-away steps they cost |
| `burst` | bool | raster, single-product capture | the request's flag, echoed (the warm frames always run inside the call) |
| `render_mode` | str | always | `"raster"` or `"pathtrace"` |
| `pose_ms`, `prepare_ms`, `warm_ms` | ms | single-product capture | pose write, exposure preparation, warm frames |
| `fov_y_deg`, `aspect`, `focal_mm`, `near`, `far` | — | always | the pose actually applied |
| `render_ms`, `readback_ms`, `rgb_ms` | ms | `rgb` | RGB render, readback, total (render + readback + convert + meter) |
| `depth_ms`, `semantic_ms`, `albedo_ms`, `normal_ms` | ms | that output | per-plane read and conversion |
| `instance_ms`, `labels_ms` | ms | `instance` or `labels` | instance plane mapping; label block |
| `instance_map_rebuilds`, `instance_px`, `instance_unknown_px`, `instance_map_stale` | count / px / bool | `instance` or `labels` | uid-map rebuilds, nonzero label pixels, unmapped pixels, a repaired stale map |
| `spp`, `spp_rendered`, `spp_per_frame`, `pt_frames` | int | `pathtrace` | requested samples, samples rendered (whole 32-sample frames), samples per frame, frames |
| `denoise`, `pt_ms`, `pt_step_ms`, `pt_read_ms` | bool / ms | `pathtrace` | the denoiser, total, step and read |
| `tiled`, `tiles`, `tile_size` | bool / int / `[w, h]` | tiled capture | the capture was tiled, how many products, the tile size |
| `exposure_ev`, `exposure_camera_ev`, `exposure_preset`, `exposure_mode`, `exposure_compensation` | — | single-product capture, env on | metered term + compensation, total applied EV, preset, mode, compensation |
| `exposure_cut`, `exposure_warm_passes` | bool / int | a camera cut | the meter was warmed, and how many passes ran |
| `exposure_apply_ms`, `exposure_path` | ms / str | env on | write cost; `global` or the schema path |
| `exposure_median`, `exposure_meter_ms`, `exposure_samples`, `exposure_next_ev` | — | `rgb`, single product, env on | the meter's median, cost, pixel count and the EV it will use next |
| `env_look_applied`, `env_look_unsupported` | `list[str]` | a replay look is present, single product | the keys applied/approximated/equivalent, and each unsupported key with its reason |
| `env_fog_opacity_600m` | float | a fog plan is active, single product | the planned opacity at 600 m |
| `night_light_ms` | ms | night emission on | the light refresh cost |
| `depth_stale` | bool | debug | a stale depth plane was served |
| `total_ms` | ms | always | the whole capture |

Errors: `BadRequest` (a `ValueError`) for a camera block that is missing, not 3/4 finite numbers, a zero quaternion,
a fov outside `(0, 180)`, a non-positive aspect or `0 < near < far` violated, answered `bad_request`; `RuntimeError`
when the GPU guard refuses a product, the instance annotator has no product, a frame's planes stay empty, or a requested
instance plane is missing (answered `internal`); `KeyError`/`FileNotFoundError` from the class table; `omni`/`pxr`
import errors when called outside Kit.

## `valdrada_omni.labels`

| Constant | Value | Meaning |
|---|---|---|
| `VEHICLE_DEFAULT_DIMS` | `(1.9, 1.5, 4.6)` m | fallback `(width_x, height_y, length_z)` |
| `WALKER_DIMS` | `(0.55, 1.75, 0.4)` m | fixed pedestrian box |
| `WALKER_CLASS` | `"pedestrian"` | walker class name |
| `GEO_LAT0`, `GEO_LON0` | `40.7831`, `-73.9712` | world origin for the labels' `lonlat` |
| `MLAT` / `MLON` | `111132.0` / `111320·cos(GEO_LAT0)` | metres per degree |

### `Actor`

| Field | Type | Meaning |
|---|---|---|
| `actor_id` | `int` | the core's actor id |
| `key` | `str` | `veh:<kind>:api<id>`, `veh:<kind>:<id>`, `ped:api<id>` or `ped:<id>` |
| `label` | `int` | session label id, allocated sequentially by key from 1 |
| `class_id` | `int` | protocol class id |
| `class_name` | `str` | class name |
| `kind` | `str` | prototype kind, or `walker` |
| `pos` | `(x, y, z)` | tile frame, metres |
| `quat` | `(x, y, z, w)` | tile frame |
| `dims` | `(width_x, height_y, length_z)` | metres |
| `speed` | `float` | m/s |
| `moving` | `bool` | not a parked vehicle; for a walker, `amp > 0` |
| `root` | `str` | prim path of the pool root |

`heading(qx, qy, qz, qw)` returns `atan2(2(qx·qz + qw·qy), 1 − 2(qx² + qy²))`: the three.js heading used in the label
`pose.yaw`, not the ATRK yaw.

### `LabelState`

`LabelState` has no locks; `update` and `labels_block` run on the Kit main thread (the host refreshes it at capture
time).

| Attribute | Type | Meaning |
|---|---|---|
| `classes`, `class_by_name`, `class_by_id` | `list`/`dict` | hello class table |
| `kind_sizes` | `dict[str, tuple]` | hello vehicle-kind sizes |
| `actors` | `dict[int, Actor]` | newest snapshot by actor id |
| `by_label` | `dict[int, Actor]` | newest snapshot by label id |
| `roots` | `dict[str, Actor]` | newest snapshot by root prim path |
| `last_stats` | `dict` | per-capture counters |
| `amodal_enabled` | `bool` | from `Capturer` |
| `generation` | `int` | bumped when the sorted root set changes (and by `invalidate_instance_map`) |
| `_labels`, `_next_label` | `dict[str, int]`, `int` | session label allocation, first label 1 |

| Method | Signature | Returns | Meaning |
|---|---|---|---|
| `configure` | `(hello)` | `None` | copies the class table and kind sizes |
| `update` | `(vehicles, walkers, table)` | `None` | rebuilds `actors`/`roots`/`by_label` from the pools' active ids and `table.latest` |
| `invalidate_instance_map` | `()` | `None` | forces the cached uid → prim-path map to be rebuilt |
| `instance_ids` | `(raw, info, width, height)` | `(ids H×W uint32, unmapped_px)` | uid plane → label ids through the nearest actor root |
| `instance_ids_from_semantic` | `(raw, info, width, height)` | `(ids, 0)` | the experimental `valdrada_key` path |
| `labels_block` | `(request, ids, width, height)` | `dict` | the labels block for one capture |

`update` requires each pool actor to have a kind/body, a pose and `x`, `y`, `z` in `table.latest`; a vehicle's quat
comes from `qx…qw` or a `q` list; a walker's quat is built from the record yaw as `R_y(yaw)`. Vehicle dimensions come
from `kind_sizes` or the pool's `kind_entries`; a walker always uses `WALKER_DIMS`. The snapshot does not read pool draw
state, only the state record, so labels and the rendered actor agree on the same tick's record.

`instance_ids` maps each uid present in the frame, not the whole stage: uid ≤ 0 → 0; a uid with no `idToLabels` entry
counts as unmapped; a uid whose label value carries one or more prim paths resolves to the actor whose root is that
path or an ancestor (wheels and sub-parts inherit); any other uid → 0. `idToLabels` keys may be strings or integers; a
value may be a string, a JSON string, or a mapping.

`last_stats` keys: `unmapped_uid_px`, `instance_px`, `mapped_static_px` from `instance_ids`; `rows`, `row_px`,
`instance_px` from `labels_block`.

### Labels block

| Key | Type | Meaning |
|---|---|---|
| `frame` | `int` | capture frame |
| `camera` | `dict` | table below |
| `instances` | `list[dict]` | rows, sorted by descending `area` |
| `classes` | `list[dict]` | copy of the hello class table |
| `instance_encoding` | `dict` | `{"mul": ID_MUL, "inv": ID_INV, "mod": ID_MOD}` |
| `counts` | `dict` | `instances`, `unlabeled_id_px` |

| Camera key | Type | Meaning |
|---|---|---|
| `pos` | `[x, y, z]` | metres, renderer frame, 3 decimals |
| `quat` | `[x, y, z, w]` | 6 decimals |
| `yaw`, `pitch`, `roll` | `float` | Euler angles, radians, 5 decimals |
| `fov_y_deg` | `float` | vertical fov |
| `aspect` | `float` | width/height, 6 decimals |
| `near`, `far` | `float` | metres |
| `K` | `3×3` | `[[fy, 0, cx], [0, fy, cy], [0, 0, 1]]`, `fy = height / (2 tan(fov_y/2))` |
| `lonlat` | `[lon, lat]` | from `x`/`z` and the origin constants, 7 decimals |

| Instance key | Type | Meaning |
|---|---|---|
| `id` | `int` | session label id |
| `code` | `int` | `code_for_id(id)` |
| `class_id` / `class` | `int` / `str` | protocol class |
| `key` | `str` | pool key |
| `bbox` | `[x, y, w, h]` | visible pixel bbox, integers |
| `area` | `int` | visible pixels |
| `truncated` | `bool` | bbox touches any image border |
| `pose` | `dict` | `pos`, `yaw` (heading), `dims`, `speed_mps`, `moving`, `kind` |
| `amodal_bbox` | `[x, y, w, h]` | only when measured |
| `amodal_area` | `int` | only when measured |
| `occlusion` | `float` | `1 − area/amodal_area`, 4 decimals; only when measured |

A row is emitted only when its label resolves to an actor and its area is at least `max(1, request.min_pixels or 0)`.
`amodal` is measured only when `self.amodal_enabled` and the request asks for a positive count; it applies to the first
`amodal` rows in descending-area order. `amodal_bbox` is the union of the visible bbox and the projection of the actor's
3D cuboid (centre `pos.y + height/2`, the quat, and `dims`); `amodal_area` is the larger of the visible area and the
pixel-centre count inside the projected cuboid's convex hull, clipped to the image; `occlusion` is never negative.

## `valdrada_omni.scene`

| Constant | Value | Meaning |
|---|---|---|
| `SCENE_REL` / `SKY_REL` | `out/usd/scene.usda` / `out/usd/sky/partly_cloudy_clamped.exr` | default stage and sky, relative to the repo |
| `REPO` | `Path(__file__).parents[4]` | inferred repository root |
| `SIM_PATH` | `"/Sim"` | the live actor root |
| `RECORDED_CONTAINERS` | `("Vehicles", "Pedestrians", "Signals", "Prototypes", "Trains", "Boats")` | recorded take containers released from `/Sim` |
| `SEMANTIC_UID_LIMIT` / `SEMANTIC_UID_RESERVE` | `0xFFFD` / `4096` | SyntheticData's uint16 uid ceiling and headroom |
| `GROUND_TILES` | `"/World/Tiles"` | tile root |
| `GROUND_RELEASE` | `("Asphalt", "Sidewalk", "Grass", "Terrain")` | ground classes released |
| `GROUND_KEEP` | `("Curb", "PaintWhite", "PaintYellow")` | ground classes kept |
| `GROUND_LABELS_ENV` | `"VALDADA_RENDERER_GROUND_LABELS"` | opt-out variable |
| `INSTANCE_BUDGET_ENV` | `"VALDADA_INSTANCE_LABEL_BUDGET"` | budget variable |
| `INSTANCE_BUDGET_LEVELS` | `("full", "instancers", "static")` | scenery label budgets |

| Function | Signature | Returns | Meaning |
|---|---|---|---|
| `repo_root` | `(explicit=None)` | `Path` | `--repo`, else `$VALDADA_REPO`, else the inferred repo |
| `scene_path` | `(repo, explicit=None)` | `Path` | `--scene`, else `$VALDADA_SCENE`, else `<repo>/out/usd/scene.usda` |
| `sky_path` | `(repo)` | `Path` | `<repo>/out/usd/sky/partly_cloudy_clamped.exr` |
| `open_stage` | `(ctx, simulation_app, path, *, log=print, timeout=1800)` | `pxr.Usd.Stage` | `new_stage()`, open the path, pump `update()` until both loaders are quiet for 20 updates and at least 5 s, then `release_recorded_sim`; `RuntimeError` if the open or the stage fails |
| `release_recorded_sim` | `(stage, *, log=print)` | `dict` | clears `/Sim`'s recorded reference in the session layer; also `RuntimeError` if a recorded container survives |
| `class_label` | `(prim)` | `str \| None` | the prim's own `semantic:*:params:semanticType == "class"` label |
| `inherited_class_label` | `(prim)` | `str \| None` | the nearest ancestor's class label |
| `semantic_instances` | `(stage)` | `(counts, carriers)` | class name → uid count, including a labelled PointInstancer's proto indices |
| `renderer_ground_labels` | `()` | `bool` | env or `--renderer-ground-labels` in `sys.argv` |
| `release_ground_labels` | `(stage, *, log=print)` | `dict` | removes ground labels in the session layer unless the renderer keeps them |
| `instance_label_budget` | `()` | `str` | env, else `--instance-label-budget` / `=value`, else `"full"` |
| `release_instance_labels` | `(stage, level="full", *, log=print)` | `dict` | releases tree/furniture instancer labels (`instancers`) or every class outside `/Sim` (`static`) |
| `hello_with_renderer_ground_labels` | `(client)` | `None` | replaces `client.send_hello` with one that adds `ground_classes: "renderer"` |
| `fit_semantic_budget` | `(stage, *, limit=SEMANTIC_UID_LIMIT, reserve=SEMANTIC_UID_RESERVE, ground=True, log=print)` | `dict` | releases the biggest classes until the uid estimate fits `limit − reserve`; deactivates carriers whose label will not clear; then `release_ground_labels` |
| `setup_look` | `(stage, *, repo=None, log=print, env=False)` | `dict` | Kit sky dome, sun, ACES/AO/no-AA/no-DLSS settings, viewport updates off, Replicator capture-on-play off; with `env=True` it stops hard-coding the sun rotation/intensity/colour and the dome colour |

| Return | Keys |
|---|---|
| `release_recorded_sim` | `recorded` (`{container: child count}`), `cleared` (bool), `removed` (paths) |
| `release_ground_labels` | `mode` (`"core"` or `"renderer"`), `prims`, `labels` (`{class: count}`), `stuck` (first 20 paths) |
| `release_instance_labels` | `level`, `prims`, `labels`, `stuck`, `uids_before`, `uids_after` |
| `fit_semantic_budget` | `total`, `limit`, `budget`, `released` (`{class: {prims, instances, deactivated}}`), `estimate`, `ground_labels` |
| `setup_look` | `sky` (path or `None`), `sun` (path, when present), `settings` (the RTX keys set) |

`setup_look` sets `/rtx/post/tonemap/op = 6` (ACES), ambient occlusion on with a 150 m ray and fog off; it does not write the
anti-aliasing or DLSS keys, which `kit_host.configure_rtx` owns. A missing sky EXR logs and leaves a plain dome at
intensity 2.0; a missing `/Sun` is logged and skipped.

## `valdrada_omni.env`

M3 environment application and the per-camera exposure meter. The dataclasses and tables are plain Python + numpy and
import without Kit; `EnvApplier` and `ExposureController` import `pxr`/`carb` inside their methods.

| Constant | Value | Meaning |
|---|---|---|
| `PRESET_ORDER` | `("day", "golden", "dusk", "night")` | preset names in the core's enum |
| `PRESETS` | four dict rows | `night`, `elev`, `azim`, `sunk`, `expo`, `key`, `ev_min`, `ev_max`, `dome`, `dome_k`, `fallback` |
| `SUN_SCALE` | `136.0` | Kit lux per Unreal key unit, anchored at the M0–M2 945.5-lux look |
| `SUN_ANGLE_DEG` | `0.53` | Unreal's `LightSourceAngle` |
| `DOME_INTENSITY` | `1500.0` | base dome intensity; each row scales it by `dome_k` |
| `MOON_INTENSITY` / `MOON_COLOR` / `MOON_ANGLE_DEG` | `5.44` / `(0.576, 0.680, 1.0)` / `0.53` | inferred moon values (spec §5.6) |
| `BASE_EXPOSURE_TIME` | `0.02` s | Kit 106.5 default `/rtx/post/tonemap/exposureTime` |
| `WARM_PASSES` / `CUT_M` / `CUT_DEG` | `4` / `3.0` / `10.0` | cut = move > 3 m or turn > 10°; Unreal uses 16 warm frames |
| `EXPOSURE_K` | `0.0` | additive EV calibration (the +1 EV test) |
| `DOME_ROTATION_SIGN` | `-1.0` | USD rotateY vs the client equirect convention |

| Symbol | Signature / fields | Meaning |
|---|---|---|
| `EnvState` | `time_of_day`, `night`, `rain`, `clock`, `look`; `from_mapping(env)`, `preset` | normalised env; an unknown name keeps its string but uses the day row |
| `preset_row(name)` | → row | day fallback |
| `sun_tosun(row)` | → `(x, y, z)` | unit vector toward the sun, core frame |
| `sun_lux(row)` | → float | `3.4·√sin(elev)·SunK·136` |
| `sun_visible(row)` | → bool | `elev > -1` |
| `sun_color(name, row)` | → RGB | golden warm, others neutral |
| `night_scale(night)` | → float | browser lamp scale, `(n-0.35)/0.65` clamped |
| `dome_intensity(row)` | → float | `1500 × dome_k` |
| `dome_file(repo, row)` / `dome_sidecar(repo, row)` / `dome_rotation(repo, name, row)` | → `Path` / dict / degrees | per-preset EXR, azimuth sidecar, Y rotation |
| `luma_histogram(rgb)` | → `(hist, samples)` | every 4th pixel, `(54R+183G+19B)>>8`, uint16 |
| `hist_median(hist)` | → int 0–255 | histogram median |
| `meter_ev(rgb, *, ev, key, ev_min, ev_max)` | → dict | `ev`, `prev_ev`, `step`, `median`, `M`, `samples`, `hist`, `meter_ms` |

`EnvApplier(stage, repo, *, log=print, report_path=None, enabled=True)`:

| Method | Effect |
|---|---|
| `apply(env, source="state")` | apply preset → night → replay look; writes only changes; returns the env report |
| `report(changed=..., source=...)` | the `valdrada.env/1` dict: preset, night, rain, clock, sun, dome, base EV, look, scales, timings, `look_status`, `fog`, `grade` |
| `look_status` | `dict[str, {"state", "detail"}]`: every replay-look key ends as `applied`, `approximated`, `equivalent` or `unsupported`, with the reason; the per-key table is on [Weather and time of day](/features/weather-and-time-of-day#the-replay-look-what-each-key-becomes) |
| `look_block()` | `{"env_look_applied": [...], "env_look_unsupported": [...]}` for the capture's timing block |
| `set_camera_height(h)` | re-plans the fog when a capture's camera moved vertically by 2 m or more |
| `_write_report()` | atomically writes latest + a 200-entry history to `--env-report` |

`ExposureController(applier, *, log=print, k=EXPOSURE_K)`:

| Method | Effect |
|---|---|
| `attach(stage, camera_path)` | keeps Kit's f/5, ISO 100, 0.02 s; selects `OmniRtxCameraExposureAPI_1` only with `VALDRADA_EXPOSURE_API=1`, else `global` |
| `prepare(request)` | applies the group's camera EV before the step; returns `exposure_cut`, `exposure_ev`, `exposure_camera_ev`, `exposure_preset`, `exposure_mode`, `exposure_compensation`, `exposure_apply_ms`, `exposure_path` |
| `meter(rgb, request)` | updates the group's EV from the just-read RGB in auto mode; returns `median`, `samples`, `meter_ms`, `next_ev` |
| `report()` | path, base time, K and per-group EV/captures/median |

## `valdrada_omni.night`

`NightLayer(stage, repo, *, log=print, enabled=True, lights_flag=None)` appends the prebuilt overlay
`out/usd/night/block_night.usda` (4,498 emissive material slots), authors 64 `SphereLight` and 12 `DiskLight` prims at
zero intensity, and drives them from `env.night`.

| Constant | Value | Meaning |
|---|---|---|
| `LAMPS_ON` / `BEAM_ON` | `0.06` / `0.35` | lamp and beam thresholds; windows always follow `N` |
| `CL_N` / `BEAM_N` | `64` / `12` | light slots |
| `LAMP_GAIN` / `BEAM_GAIN` | `500` / `2000` | Kit radiance per browser candela (measured calibration) |
| `BEAM_CD` | `3600` | browser/UE headlamp candela |
| `WINDOW_GAIN` | `0.4` | window emissive scale at `N = 1` |
| `BEAM_CONE_DEG` / `BEAM_SOFTNESS` / `BEAM_RANGE_M` | `28` / `0.45` / `180` | half-angle, shaping softness, nearest-vehicle range |
| `RESELECT_M` / `RESELECT_S` | `10.0` / `0.25` | reselect the lamp/beam pick after this move or interval |
| `FIXTURES` | three rows | led3000 / led4000 / hps2000 candela and colour |

| Method | Effect |
|---|---|
| `author()` | appends the overlay, authors the light slots, caches the scale/lens attribute specs |
| `apply_night(night)` | one window/lamp-lens/lights switch from `env.night`; writes nothing when unchanged |
| `update_lights(camera, pool)` | per-capture nearest-64 lamp pick, nearest-12 beam pick with the HEAD bit, intensity/transform writes; measured p50 2.2 / p95 2.7 ms |
| `report()` | night, emissive count, lamp heads, beams, author/switch/light timings |

The manifest command builds the lamp list from the composed furniture PointInstancers:

```bash
python -m valdrada_omni.night manifest --repo <repo>
```

It writes `out/usd/night/lamps.json` (2,728 heads) and logs `night : <n> lamp heads -> <path>`.

## `valdrada_omni.kit_host`

| Constant | Value | Meaning |
|---|---|---|
| `SERVED` | `capture.SERVED` | five outputs announced by the host |
| `IDLE_UPDATE_S` | `0.2` s | minimum interval between idle `simulation_app.update()` calls |

### `Host`

| Parameter | Default | Meaning |
|---|---|---|
| `capturer` | required | the `Capturer` |
| `pool` | `None` | `VehiclePool` |
| `writer` | `None` | pose writer; defaults to `pool.writer` |
| `walkers` | `None` | `WalkerPool` |
| `log` | `_log` | sink prefixed `[m0]` |
| `state_every` | `100` | log every Nth state when counts do not change |
| `env`, `night` | `None` | the `EnvApplier` and `NightLayer`, when enabled |
| `cull_union` | `True` | cull against this and the previous frame's cameras (`CullHistory`) |
| `status_fn` | `None` | Kit's load-status probe (`kit_load_status` in the host, zeros in host checks) |
| `stage_levels` | `None` | the stage's tile-prim count underneath, for `resident.levels` |
| `streaming_grace_s` | `2.0` | how long a capture's streaming-busy flag counts as `compiling` |
| `stream`, `stream_update` | `None` | the `TileStream` of `--stream` and the `app.update` to pump between its chunks; `None` is the static block scene |
| `stream_gate_s` | `60.0` | longest a capture waits in `stream_gate`, seconds |
| `stream_table_recycle` | `0` | recreate the render product at this fill of Kit's semantic uid table; 0 never |

| Method | Signature | Returns | Meaning |
|---|---|---|---|
| `on_hello` | `(hello)` | `None` | replaces the capturer's class table and sky id, `pool.set_kinds`, `walkers.set_variants`, `labels.configure`; stores `hello.view` and `hello.train_kinds` and logs them |
| `on_load` | `(load)` | `dict` | `{"pending": compiling, "resident": {tiles, levels, cells, chunks, levels_pending, cells_pending, compiling, [status]}}` from Kit's asset/streaming status |
| `load_report` | `(load)` | `(int, dict)` | the same answer without the logging; `compiling` = files loading + a capture's fresh streaming. With a stream: `pending` = `compiling` + the tiles and far cells still to load or hide (+1 for a short settling window after a toggle), and `resident` also carries `far`, `night`, `buildings`, `uids` |
| `refresh_load` | `(client, min_interval=1.0)` | `bool` | re-sends `render.loaded` while `pending` holds (one report per interval) and at once when it reaches 0 |
| `stream_step` | `()` | `bool` | with a stream: one chunk of tile work (at most `--stream-loads` payloads in and `--stream-unloads` out, one `LoadAndUnload`); `True` when payloads were toggled, and the caller then pumps one `app.update()`. Recreates the render product first when the uid table is at `stream_table_recycle` entries |
| `stream_gate` | `(request)` | `float` | with a stream: pins the capture's camera and runs chunks, an `app.update()` between them, until the 3 × 3 tiles round it are in or `stream_gate_s` has passed; returns the milliseconds waited |
| `on_state` | `(table)` | `None` | with a pool, inside one `Usd.EditContext`: `pool.on_state(table)` then `walkers.on_state(table)`; outside it: `writer.sync()`, `walkers.writer.sync()`; without a pool it only records counts. Logs and sets `_labels_dirty` |
| `on_capture` | `(request)` | `CaptureReply` | `_on_capture`, with a full traceback logged before re-raising |
| `on_error` | `(err)` | `None` | logs the core error |

| Host attribute | Meaning |
|---|---|
| `hello` | newest `HelloResult` |
| `view`, `train_kinds` | the hello's view block and train kinds |
| `pending`, `resident`, `reported_pending` | the newest `render.loaded` answer |
| `states`, `loads` | event counts |
| `last_counts`, `last_table` | newest table summary and table |
| `update_ms` | per-state pool update time, ms |
| `probe_id`, `repaints`, `peak` | first API vehicle probed, repaint count, per-bucket high-water marks |
| `_labels_dirty` | initialized true and set by every state; the capture path refreshes `LabelState` when set |

`_on_capture` order: refresh labels when the capture asks `instance`/`labels`, `_labels_dirty` and a table exists →
`apply_cull(camera)` for vehicles and walkers inside a session edit context → `_settle_attach(request)` → `capturer(request)`
→ `writer.rendered()` and `walkers.writer.rendered()` → telemetry (`m1capture`, `m1sem`). `_settle_attach` asks each writer
`attach_pending()`; if any also reports `needs_render()`, it calls `capturer.settle(width, height)` and then
`writer.rendered()` on every writer, then `sync()` on the pending ones; it returns the elapsed milliseconds.

Host log prefixes and their key sets:

| Prefix | Keys |
|---|---|
| `m1begin` | `states`, `frame`, `adds`, `removes`, `active_before`, `slots_before` |
| `m1state` | `states`, `frame`, `ms`, `moved`, `pool_ms`, `bytes`, `pose_gather`, `pose_filter`, `pose_write`, `pose_slots`, `pose_lamps`, `pose_total`, `pose_changed`, `pose_skipped`, `pose_visible`, `adds`, `removes`, `active`, `slots`, `live`, `parked`, `writes`, `repaints`, `stale`, `peak_sum`, `expect_sum`, `attach`, `attach_ms`, `sync_ms`, `reuse_ok`, `fwrites`, `uwrites`, `pending`, `handles`, `fallbacks`, `drawn`, `culled`, `tris`, `taxi_id`, `taxi_visible` |
| `m1walkers` | `states`, `frame`, `ms`, `live`, `active`, `slots`, `walkers`, `adds`, `removes`, `creates`, `reuses`, `skipped`, `carla`, `writes`, `froot`, `fskel`, `uwrites`, `attach`, `attach_ms`, `sync_ms`, `missing`, `anim_usd`, `pending`, `drawn`, `culled` |
| `m1capture` | `frame`, `capture`, `total_ms`, `cull_ms`, `settle`, `step`, `read`, `convert`, `instance`, `labels`, `instance_px`, `ground_ms`, `subframes`, `drawn`, `culled`, `changed`, `tris`, `walkers_drawn`, `walkers_culled`, `walkers_changed` |
| `m1sem` | `frame`, `nonzero`, `car`, `pedestrian`, `classes`, `top` |
| `m1wheel` | `frame`, `id`, `path`, `q`, `p`, `spin`, `steer`, `rowpos`, `slotpos`, `bodypos`, `visible`; reads `FabricWriter.read_wheel_pose`, so it is Fabric-only |
| `m1add` / `m1paint` | `frame`, `actor`, `path`, `col` / `old`, `new` |
| `env applied` / `env` | `preset`, `sun`, `night`, `look`, `switch_ms`, `reason` / fallback and ignore notices |
| `night` | `N`, window material count, lamp lens count, lamps/beams on/off, timings, beam diagnostics |
| `exposure` | selected path (`global` or the schema), base exposure time, `K` |

### `parse_args(argv=None)`

| Flag | Default | Meaning |
|---|---|---|
| `--host`, `--port` | `127.0.0.1`, `2000` | core renderer address |
| `--quality` | `"high"` | the hello's `tier` and the RTX tier: `low`, `medium`, `high`, `cinematic`; `high` is Kit's own state and writes nothing |
| `--gpu` | `None` | render GPU index, passed to `SimulationApp` as `active_gpu` |
| `--quality-flag` | `None` | A/B file whose text names a tier; re-applied when it changes, hello `tier` unchanged |
| `--scene` | `None` | stage path; default `$VALDADA_SCENE` or `out/usd/scene.usda` |
| `--repo` | `None` | repo root; default `$VALDADA_REPO` or the file's repository |
| `--width`, `--height` | `1280`, `720` | `SimulationApp` window and warm-up product size |
| `--subframes` | `None` → the tier's 1/2/2/4 | Replicator `rt_subframes` per capture |
| `--aa` | `"fxaa"` | `/rtx/post/aa/op` through `AA_OPS`: `off` = 0, `taa` = 1, `fxaa` = 2, `dlss` = 3 (with Kit's limited-ops profile), `dlaa` = 4 |
| `--dlss` | `0` | `/rtx/post/dlss/execMode`: 0, 1 or 2 |
| `--state-every` | `100` | log every Nth unchanged state |
| `--load-timeout` | `300.0` s | stage load wait |
| `--no-scene` | off | empty stage, no tiles |
| `--no-actors` | off | no vehicle or walker pools (M0 drawing) |
| `--no-walkers` | off | vehicles but no walker pool |
| `--writer` | `"fabric"` | `fabric` or `usd` pose/skeleton writer |
| `--renderer-ground-labels` | off | hello `ground_classes: "renderer"`; keep the renderer's ground classes |
| `--label-source` | `"instance"` | `instance` or experimental `semantic` |
| `--instance-readout` | `"fast"` | `fast` or `legacy` |
| `--instance-label-budget` | `None` | `full`, `instancers` or `static`; `None` falls back to `scene.instance_label_budget()` |
| `--amodal-cuboid` | off | enables the projected-cuboid amodal rows and hello `amodal: true` |
| `--cull-union`, `--no-cull-union` | on | cull against this and the previous frame's cameras |
| `--cull-frustum`, `--no-cull-frustum` | on | frustum cull by default |
| `--cull-distance` | `0.0` m | hide beyond this distance; 0 off |
| `--cull-margin` | `0.0` m | extra metres on each frustum half-space |
| `--no-env` | off | M0–M2 behaviour: no preset/night/look application and no per-camera exposure |
| `--env-report` | `None` | JSON path for the effective environment (latest + history) |
| `--exposure-k` | `0.0` | additive EV calibration of Kit's exposure scale |
| `--no-night-emission` | off | no window emissive, street lamps or vehicle beams |
| `--night-lights-flag` | `None` | check-only A/B file: `0`, `l`, `b`, else both; windows stay |
| `--glass`, `--no-glass` | on | bind the vehicles' glass to the opaque dark glossy material; `--no-glass` keeps the prototypes' own glass (A/B control) |
| `--default-aerial`, `--no-default-aerial` | on | Unreal's default aerial perspective as RTX distance fog before a take sets a look |
| `--pt-warmup` | off | render one path-traced frame at start so its shaders compile before the first capture |
| `--dev-session` | `None` | directory the dev session polls for `kit_session.py` requests (see the dev-kit session how-to) |

`parse_args` returns the `argparse.Namespace`; `main` uses it.

::: tip Anti-aliasing is held for the session
`configure_rtx` writes `/rtx/post/aa/op` (and `/rtx/post/dlss/execMode`) right after `SimulationApp`, before the stage
opens. `scene.setup_look` does not write those keys. The host checks the value after the warm-up and before every
capture (`verify_aa`); if Kit changed it, the host logs `AA REVERTED`, writes it again and says whether it took. The
`--aa` flag is therefore the effective anti-aliasing of the session.
:::

`main` startup order: `faulthandler.enable()`; `SimulationApp({"headless": True, "width", "height",
"create_new_stage": False, "extra_args": ["--/omnihydra/useFastSceneDelegate=true"] unless --no-actors})` plus
`active_gpu` when `--gpu` is given; `configure_rtx` (the AA and DLSS keys, then `apply_quality(..., args.quality)` with its
readback); `open_scene` (the stage unless `--no-scene`, `fit_semantic_budget`, the optional instance budget); `build_host`
(`setup_look(env=not args.no_env)`; the optional `EnvApplier` and `NightLayer`, unless `--no-env` and, for the emission,
`--no-night-emission`; the optional `VehiclePool` + writer and `WalkerPool` + skeleton writer in session edit contexts;
`Capturer` with the `ExposureController`; `attach_stage`, `pose_from_scene_camera`, three updates,
`warmup(width, height)`; the `Host`); `connect_core` (`RendererClient` with `outputs=list(SERVED)`, `tier=args.quality`
and `amodal=bool(args.amodal_cuboid)`; optional hello override; `client.link.start()` after the warm-up, so the
attach-time loading answer is settled). A `pump(timeout=0.05)` loop then re-applies `--quality-flag` when that file
changes. On no message it calls `simulation_app.update()` at most every `IDLE_UPDATE_S`, then
`rendered()` on both writers; a 60 s stat line reports counts. SIGINT/SIGTERM set a stop event. Shutdown calls
`client.stop()`, arms a 15 s `os._exit(0)` watchdog, calls `simulation_app.close()` and exits with `os._exit(0)`. With
`--dev-session` the loop also serves the session's reload and attach requests between messages.

### `python -m valdrada_omni`

| Flag | Default | Meaning |
|---|---|---|
| `--host`, `--port` | `127.0.0.1`, `2000` | core address |
| `--tier` | `"high"` | one of `low`, `medium`, `high`, `cinematic` |
| `--outputs` | `rgb,semantic,instance,depth,labels` | comma-separated outputs |
| `--every` | `10.0` s | stat interval; 0 disables |

This entry runs `RendererClient` with `SolidCapture`, no Kit, and stops on SIGINT/SIGTERM.

### Environment variables

| Variable | Read by | Values | Meaning |
|---|---|---|---|
| `VALDADA_REPO` | `scene.repo_root` | path | repository root when `--repo` is absent |
| `VALDADA_SCENE` | `scene.scene_path` | path | stage when `--scene` is absent |
| `VALDADA_RENDERER_GROUND_LABELS` | `scene.renderer_ground_labels` | `1`, `true`, `yes`, `on` | keep the renderer's ground classes |
| `VALDADA_INSTANCE_LABEL_BUDGET` | `scene.instance_label_budget` | `full`, `instancers`, `static` | scenery label budget |
| `VALDADA_DEBUG_STALE_DEPTH` | `capture.Capturer` | `1`, `true`, `yes`, `on` | serve the previous capture's depth, for `check_step0 --negative-control` |
| `VALDRADA_EXPOSURE_API` | `env.ExposureController` | `1` | try `OmniRtxCameraExposureAPI_1`; anything else keeps the global tonemap path (default) |

The container also needs `OMNI_KIT_ACCEPT_EULA=YES` and, as root, `OMNI_KIT_ALLOW_ROOT=1`; the package does not read
either. `VALDRADA_GROUND_CLASSES=0` is the core's switch for its ground fill, not the client's.

## `valdrada_omni.pools`

| Constant | Value | Meaning |
|---|---|---|
| `FLEET_KINDS` | 33 kind names (`taxi` … `icecream`) | fleet prototype keys |
| `KIND_CLASS` | `{kind: "car" \| "bus" \| "truck"}` | kind → protocol class |
| `VEHICLE_TYPES` | `("vehicle", "parked")` | add-record types this pool draws |
| `SEMANTIC_INSTANCE` / `SEMANTIC_API` | `"Semantics"` / `"SemanticsAPI:Semantics"` | class semantic instance and API schema |
| `POSE_EPS_M` / `POSE_EPS_RAD` | `1e-3` m / `radians(0.01)` | write threshold for unchanged poses |
| `VEHICLES_JSON` / `SEMANTIC_CLASSES_JSON` | `out/usd/vehicles/vehicles.json` / `tools/usd/omniverse/semantic_classes.json` | default manifest and class table |
| `_BUS_KINDS` | `{"bus", "minibus"}` | literal bus kinds |
| `_TRUCK_RE` | `sprinter\|ambulance\|vwvan\|van\|truck\|firetruck\|carlacola\|cybertruck` | case-insensitive truck-name rule |
| `BOX_DEFAULT_SIZE` / `BOX_COLOR` | `(1.9, 1.5, 4.6)` m / `(0.55, 0.55, 0.57)` | the box drawn for a kind without a prototype layer when the hello gives no size; its grey when the add record has no paint |
| `GLASS_MATERIAL` | `/Sim/Looks/ClientGlass` | the shared opaque dark glossy glass (`GLASS_BASE_COLOR` 0.012 / 0.015 / 0.018, `GLASS_ROUGHNESS` 0.04) |
| `LAMP_COVER_M` / `LAMP_COVER_WINDOW_M2` | `0.08` m / `1.0` m² | a glass face within `LAMP_COVER_M` of a lamp lens point is a lamp cover; a connected glass piece whose covered area exceeds `LAMP_COVER_WINDOW_M2` is a window |

`classify_vehicle(kind)` returns `bus` for the literal bus/minibus kinds, `truck` for a truck-word match, else `car`.
`VehiclePool.class_for_kind` uses `KIND_CLASS` when the kind is in the fleet table, else the same rule.

### `CullPolicy`

| Field | Default | Meaning |
|---|---|---|
| `frustum` | `True` | hide a vehicle whose bounding sphere is entirely outside the capture frustum, expanded by its radius |
| `distance_m` | `0.0` | also hide when the whole sphere is farther than this from the camera; 0 off |
| `margin_m` | `0.0` | extra metres added to every half-space, beyond the sphere radius |

A hidden prim keeps its pose in the pool (not a writer call); showing it again writes the current pose first. The
pool's own state is unchanged. A slot with no pose or quaternion is treated as visible (fail open).

### `VehiclePool`

`VehiclePool` is not thread-safe; `on_state`/`update` and `apply_cull` run on the Kit main thread (the host wraps them
in a session `Usd.EditContext`).

| Parameter | Default | Meaning |
|---|---|---|
| `stage` | required | USD stage |
| `writer` | required | `PoseWriter` |
| `vehicles_manifest_path` | `out/usd/vehicles/vehicles.json` | prototype manifest; relative paths resolve against the repo |
| `kind_names` | `None` | hello `vehicle_kinds`, mapping ATRK kind index → name |
| `prototype_dir` | `None` | defaults to the manifest's directory |
| `semantic_classes_path` | `tools/usd/omniverse/semantic_classes.json` | class table |
| `root_path` | `"/Sim/Vehicles"` | pool root |
| `instanceable` | `False` | refused unless the writer declares `can_write_instanceable` |
| `flash` | `True` | blinkers/sirens flash on the simulation clock |
| `batch` | `4` | prims pre-created per `(kind, paint)` bucket |
| `cull` | `None` | `CullPolicy` |
| `log` | `None` | sink |
| `trains` | `True` | draw the frame block's train cars through a `TrainPool` (`self.trains`) |
| `trains_dir` | `None` | folder of train model layers (`out/usd/trains` by default) |
| `glass` | `True` | re-bind every prototype's `Glass/*` meshes to `GLASS_MATERIAL`, cutting out the lamp covers through a `LampCovers` subset |

| Method / property | Signature | Returns | Meaning |
|---|---|---|---|
| `set_kinds` | `(kind_names)` | `None` | accepts mapping rows or name strings; resolves prototypes |
| `set_train_kinds` | `(train_kinds)` | `None` | registers the hello's `train_kinds` with the train pool |
| `lamp_cover_faces` | `(kind)` | `dict` | `{glass mesh name: face indices}` of the lamp covers of a prototype (module function `lamp_cover_faces(root)` does the work) |
| `prototype_for` | `(kind)` | `Path \| None` | prototype layer, or `None` when missing |
| `kind_name` | `(index)` | `str \| None` | index → hello name |
| `class_for_kind` | `(kind)` | `str` | `car`/`bus`/`truck` |
| `active_count` | property | `int` | actors holding a prim |
| `slot_count` | property | `int` | allocated prims |
| `active_paths` | `()` | `list[str]` | active slot paths, sorted |
| `active_actor_ids` | `()` | `list[int]` | actor ids holding a prim (the label snapshot input) |
| `pose_for` | `(actor_id)` | `dict \| None` | `path`, `kind`, `pos`, `quat`, `wheels`, `visible` |
| `is_visible` | `(actor_id)` | `bool \| None` | last authored visibility |
| `path_for` / `kind_for` / `class_for` | `(actor_id)` | `str \| None` | slot path / kind / class |
| `key_for` | `(actor_id, kind)` | `str` | `veh:<kind>:api<id>` below 1,000,000, else `veh:<kind>:<id>` |
| `kind_counts` | `()` | `dict[str, int]` | active actors per kind |
| `slot_kind_counts` | `()` | `dict[str, int]` | allocated prims per kind |
| `bucket_counts` | `()` | `dict[tuple, int]` | active actors per `(kind, paint)` |
| `bucket_slot_counts` | `()` | `dict[tuple, int]` | allocated prims per `(kind, paint)` |
| `live_count` | static `(table)` | `int` | frame-block vehicles + parked |
| `on_state` | `(table)` | `dict` | `update(table, table.diff)`; the client-handler form |
| `update` | `(table, diff=None)` | `dict` | applies removes, adds, poses, wheels, lamps, paint; returns `last_counts` |
| `take_paint_events` | `()` | `list[dict]` | drains repaint events |
| `bounds_for_kind` | `(kind)` | `(centre, radius)` | prototype-frame bounding sphere from the manifest bbox or dims |
| `drawn_triangles` | `()` | `int` | manifest triangles of visible active slots |
| `apply_cull` | `(camera=None)` | `dict` | `{drawn, culled, changed}`; camera is the capture's `camera` block |

`update` requires an `ActorDiff` (`ValueError` otherwise). An add is skipped (`stats["skipped"]`) when it has no id or is
not a vehicle/parked type; walkers are another pool, and train cars come from the frame block through the train pool.
A kind with no prototype layer is drawn as a box of the hello's `size` (never skipped). A remove hides the prim
and returns the path to the `(kind, paint)` freelist. A new bucket creates `batch` prims: the first is returned, the
rest stay hidden until an actor takes them.

| `stats` key | Meaning |
|---|---|
| `updates`, `adds`, `removes` | calls and applied changes |
| `creates`, `reuses` | new prims and freelist hits |
| `lamp_writes`, `skipped` | lamp changes / skipped adds |
| `repaints`, `stale_paint` | bucket-invariant violations (kept as assertions) |
| `pose_rows`, `pose_changed`, `pose_skipped` | visible rows seen, written, skipped |
| `pose_ms` | writer call time, ms |

| `last_counts` key | Meaning |
|---|---|
| `live` | frame-block vehicles + parked |
| `active`, `slots` | actors / allocated prims |
| `vehicles`, `parked` | frame-block and parked counts |

| `last_pose` key | Meaning |
|---|---|
| `active`, `visible`, `changed`, `skipped` | row counts |
| `gather_ms`, `filter_ms`, `write_ms`, `slots_ms`, `lamps_ms`, `total_ms` | stage timings |

| `cull_stats` key | Meaning |
|---|---|
| `drawn`, `culled` | visible / hidden active prims |
| `culls` | cumulative cull calls |
| `hidden_total`, `changed` | currently hidden / flips this call |

| Paint event field | Meaning |
|---|---|
| `path`, `actor`, `old`, `new` | slot, actor id, old and new linear RGB |

Vehicle slot record (`_Slot`): `path`, `kind`, `actor_id`, `active`, `lamps` (last mask), `cls`, `paint` (last authored
linear RGB), `pos`, `quat` (xyzw), `wheels` (4 spin + 2 steer), `visible`, `written_pos`, `written_quat`,
`written_wheels`.

Authored identity: `valdrada:key`; semantic instance `Semantics` with `semanticType "class"` and `semanticData` = the
class name; `ValdradaKey` with `semanticType "valdrada_key"` and `semanticData` = the key; apiSchemas
`SemanticsAPI:Semantics`, `SemanticsAPI:ValdradaKey`; `valdrada:metal`/`grime`/`rough` floats when the record carries
them. Paint is the Body's `primvars:displayColor`; a livery kind whose paint is white binds the manifest's
`paint.liveryMaterial`, otherwise `paint.material` (default `/Vehicle/Materials/Paint`).

`instanceable=True` raises `ValueError` unless the writer has `can_write_instanceable`; no current writer does.

## `valdrada_omni.writers`

| Constant | Value | Meaning |
|---|---|---|
| `WHEEL_ORDER` | `("W_FL", "W_FR", "W_RL", "W_RR", "W_RL2", "W_RR2")` | wheel Xform names, front first |
| `FRONT_WHEELS` | `2` | entries of `wheel_steer` that steer |
| `LAMP_HEAD`, `LAMP_TAIL`, `LAMP_BRAKE`, `LAMP_BLINKL`, `LAMP_BLINKR`, `LAMP_SIREN` | `1, 2, 4, 8, 16, 32` | ATRK lamp byte bits |
| `LAMP_SIREN_RED`, `LAMP_SIREN_BLUE` | `1 << 6`, `1 << 7` | internal phase bits the pool adds |
| `LAMP_ROLES` | `Head`, `Tail`, `BlinkerFL/FR/RL/RR`, `SirenRed/Blue`, `Reverse`, `Other` | prototype lamp prims |
| `OFF_SCALE` | `0.04` | emissive scale of an off lamp |

### `PoseWriter`

Every method runs on the thread that owns the stage and is not thread-safe. `create_vehicle` is idempotent and rebinds
the reference when the kind changes.

| Method | Signature | Meaning |
|---|---|---|
| `create_vehicle` | `(path, proto_kind)` | create/re-activate a vehicle Xform referencing `<proto_kind>.usda` |
| `remove` | `(path)` | take the prim out of the drawn scene; the pool keeps the path |
| `set_vehicle_poses` | `(paths_or_indices, pos, quat, wheel_spin, wheel_steer)` | `pos` (N,3) m tile frame; `quat` (N,4) xyzw; spin (N,4) radians absolute, third axle repeats index 2; steer (N,2) radians + left |
| `set_displaycolor` | `(path, rgb)` | Body `primvars:displayColor`, linear RGB |
| `set_lamps` | `(path, mask)` | lamp byte (plus internal siren phase bits) |
| `flush` | `()` | close a batch; no-op for USD |

A pool also calls `set_visible_many(paths, visible) -> int` for the view cull (declared by both writers but not by the
abstract class), and the Kit host uses the optional `sync()`, `attach_pending()`, `needs_render()` and `rendered()`
methods when present. A custom writer used with `VehiclePool` must provide `set_visible_many`; without `sync` the host
simply skips the attach step.

### `UsdWriter(PoseWriter)`

| Parameter | Default | Meaning |
|---|---|---|
| `stage` | required | edit target is the current one (session layer in Kit) |
| `prototype_dir` | required | directory of `<kind>.usda` |
| `instanceable` | `False` | `ValueError` when true |
| `lamp_off_scale` | `0.04` | off-lamp emissive scale |
| `lamp_mode` | `"merged"` | `"merged"`: one `LampLens` mesh per vehicle, `displayColor` uniform and indexed face → role, one write per vehicle per lamp change; `"merged_flat"`: the same mesh with per-face values; `"roles"`: one write per changed role mesh (523 writes against 92 for 92 vehicles; lamp phase p50 17.00 ms against 4.09 ms on the dev session). `set_lamp_mode(mode)` switches it |
| `log` | `None` | sink |

| Member | Signature | Returns | Meaning |
|---|---|---|---|
| `prototype_asset` | `(proto_kind)` | `str` | prototype path; `FileNotFoundError` when missing |
| `create_vehicle` | `(path, proto_kind)` | `None` | defines/reuses the Xform, reference, visible; rebuilds handles |
| `remove` | `(path)` | `None` | makes the prim invisible (not deactivated) |
| `set_visible_many` | `(paths, visible)` | `int` | visibility only; returns how many changed |
| `handles` | `(path)` | `_Handles` | cached op/attribute handles (diagnostics) |
| `set_vehicle_poses` | as `PoseWriter` | `None` | one `Sdf.ChangeBlock`; skips unchanged; converts radians to degrees for `rotateX`/`rotateY` |
| `set_displaycolor` | `(path, rgb)` | `None` | no-op when the Body has no `displayColor` |
| `set_lamps` | `(path, mask)` | `None` | skips an unchanged mask; scales each role's prototype colour |
| `flush` | `()` | `None` | no-op |

`writes` counts attribute Sets. `can_write_instanceable = False`; `refresh_paint_on_reuse = True`. `set_vehicle_poses`
raises `ValueError` when the array lengths disagree with the path count and `KeyError` for a path never created.
Positions/quaternions are compared to the last written tuple; a quaternion is normalised when non-zero.

Lamp scale: brake `1.0` overrides tail; tail `1.6/6`; head `7/6`; blinkers `1.0`; sirens `9/6`; every other off/on role
is `off_scale` or `1.0`. `Reverse` has no ATRK bit and stays at `off_scale`. In `"merged"` mode the lens values array is
cached per kind and lamp byte and written only when the flashed byte changed.

### `FabricWriter(PoseWriter)`

| Parameter | Default | Meaning |
|---|---|---|
| `stage` | required | USD carrier stage |
| `prototype_dir` | required | prototype layers |
| `stage_id` | `None` | Fabric stage id; `None` reads `omni.usd`'s current stage id at attach |
| `lamp_off_scale` | `0.04` | passed to its inner `UsdWriter` |
| `log` | `None` | sink |

| Member | Signature | Returns | Meaning |
|---|---|---|---|
| `usd` | attribute | `UsdWriter` | identity, semantics, paint, lamps and visibility carrier |
| `writes` | property | `int` | USD writes + Fabric Sets |
| `create_vehicle` | `(path, proto_kind)` | `None` | USD create; a new path sets a pending attach; a known path is queued for rehydrate |
| `remove` | `(path)` | `None` | USD hide; removes the path from the active pose batch |
| `set_displaycolor`, `set_lamps` | — | `None` | delegated to the USD writer |
| `set_visible_many` | `(paths, visible)` | `int` | delegated; visibility only |
| `set_vehicle_poses` | as `PoseWriter` | `None` | records the newest pose; buffers the batch while Fabric has no handles |
| `sync` | `()` | `None` | after the host's edit context: if a new prim has been rendered, attach, replay buffered batches, replay the newest pose of every active prim |
| `attach_pending` | `()` | `bool` | a genuinely new prim waits for an attach |
| `needs_render` | `()` | `bool` | the pending prims have not yet been through one render |
| `rendered` | `()` | `None` | increments the render count; the host calls it after every step or idle update |
| `flush` | `()` | `None` | no-op; `sync` is the Fabric boundary |
| `read_body_matrix` | `(path)` | `4×4 list \| None` | body `_localMatrix`, row 3 is translation |
| `read_wheel_pose` | `(path, name="W_FL")` | `dict \| None` | `pos` and `quat` (xyzw) from `_worldPosition`/`_worldOrientation` |

Writer counters: `attach_count`, `attach_ms`, `sync_ms`, `missing_prims`, `reuse_ok`, `reuse_fallbacks`,
`_fabric_writes`. `can_write_instanceable = False`; `refresh_paint_on_reuse = True`.

Fabric body transform is one `_localMatrix` Set per vehicle; each wheel gets `_worldPosition` + `_worldOrientation`
composed in numpy from the body pose, the prototype pivot and local `Ry(steer) · Rx(spin)`. A body matrix is skipped when
the same tuple was last written; a batch still records the newest pose so an attach can replay it. The attach is
`usdrt.Usd.Stage.Attach(stage_id)`, only after `_renders > _dirty_at`; a missing prim sets `_pending_attach` for the next
tick.

`kind_asset(kind)` returns `"<kind>.usda"`.

## `valdrada_omni.walker_pool`

| Constant | Value | Meaning |
|---|---|---|
| `JOINTS` | `66` | joints per body |
| `HIPS_JOINT` / `ROOT_JOINT` | `1` / `0` | hips and root joint indices |
| `REF_HIPS` | `1.05008` m | crowd.js reference hip height |
| `WALK_AMP` | `0.5` | `amp > 0.5` means walking |
| `WALKERS_DIR` | `out/usd/walkers` | manifest, clips and body layers |
| `CROWD_MANIFEST` / `RB27_MANIFEST` | `data/models/peds24/manifest.json` and `.../rb27/manifest.json` | crowd weights and Rocketbox bodies |
| `SEMANTIC_CLASSES_JSON` | `tools/usd/omniverse/semantic_classes.json` | default class table |
| `TARGET_H` | `{"m": 1.77, "f": 1.65, "child": 1.22}` m | Unreal's target height by gender and age (`ValdradaCrowd.cpp`, `crowd.js` `TARGET_H`) |
| `SCALE_MIN` / `SCALE_MAX` | `0.7` / `1.1` | clamp of the uniform body scale `K = clamp(target × (0.96 + 0.08 × hash(seed, 3)) / body height, 0.7, 1.1)` |
| `RUN_SPEED` | `2.6` m/s | above it a walker that has a run clip plays it |
| `CAPSULE_BODY` | `"capsule"` | pool key of a walker drawn as the stand-in |
| `CAPSULE_DIAMETER` / `CAPSULE_HEIGHT` / `CAPSULE_COLOR` | `0.42` m / `1.72` m / `(0.78, 0.70, 0.62)` | Unreal's cylinder stand-in, scaled by the record's `sxz`/`sy` |

| Function | Signature | Returns | Meaning |
|---|---|---|---|
| `pose_at` | `(clip, phase)` | `(rot [66,4] float32, trans [66,3] float32, i0, i1, a)` | reference sampler; shortest-arc quaternion lerp, translation lerp; phase wraps |
| `procedural_body_index` | `(variant, actor_id, n)` | `int` | `int(_js_hash(int(variant·1e6), actor_id) · n) % n`, uniform over the bodies |

### `WalkerPool`

`WalkerPool` is not thread-safe; `on_state`/`update` and `apply_cull` run on the Kit main thread.

| Parameter | Default | Meaning |
|---|---|---|
| `stage` | required | USD stage |
| `writer` | required | `SkelWriter` |
| `walkers_dir` | `out/usd/walkers` | manifest, clips, layers |
| `clips` | `None` | `clips.npz` override |
| `variant_table` | `None` | hello `walker_variants` |
| `semantic_classes_path` | `tools/usd/omniverse/semantic_classes.json` | class table; `ValueError` without `pedestrian` |
| `root_path` | `"/Sim/Walkers"` | pool root |
| `cull` | `None` | `CullPolicy` |
| `log` | `None` | sink |

| Method / property | Signature | Returns | Meaning |
|---|---|---|---|
| `set_variants` | `(walker_variants)` | `None` | rebuilds the weighted skin → variant pool |
| `variant_index_for` | `(variant)` | `int \| None` | blueprint/index string, integer, float >1, or skin through the pool; `None` for a skin without a table |
| `body_for_variant` | `(variant, actor_id=0)` | `(entry, index, substituted)` | never returns a CARLA layer; procedural skins hash over the 49 bodies |
| `body_entry` | `(body)` | `dict \| None` | manifest `byBody` row |
| `layers_used` | `()` | `set[str]` | body layers referenced by slots |
| `active_count` / `slot_count` | property | `int` | actors / allocated prims |
| `active_paths` | `()` | `list[str]` | active paths, sorted |
| `active_actor_ids` | `()` | `list[int]` | label snapshot input |
| `pose_for` | `(actor_id)` | `dict \| None` | `path`, `body`, `pos`, `quat`, `scale`, `gait`, `visible` |
| `path_for` / `body_for` | `(actor_id)` | `str \| None` | slot path / body |
| `scale_for` | `(actor_id)` | `(sx, sy, sz) \| None` | last root scale: `(K, K, K)` for a body, `(sxz, sy, sxz)` for a stand-in |
| `gait_for` | `(actor_id)` | `dict \| None` | copy of the gait info |
| `key_for` | `(actor_id)` | `str` | `ped:api<id>` below 1,000,000, else `ped:<id>` |
| `live_count` | static `(table)` | `int` | frame-block walker rows |
| `body_counts` / `slot_body_counts` | `()` | `dict[str, int]` | active / allocated per body |
| `clip_arrays` | `(name)` | `dict \| None` | clip arrays and metadata |
| `on_state` | `(table)` | `dict` | `update(table, table.diff)` |
| `update` | `(table, diff=None)` | `dict` | applies removes, adds, root poses, scales and 66-joint poses; returns `last_counts` |
| `apply_cull` | `(camera=None)` | `dict` | `{drawn, culled, changed}`; sphere centre 0.9 m up, radius 1.0 m × height scale + margin |

`update` raises `ValueError` without a diff. Add records are only `type == "walker"`. A walker whose body layer is missing
(or whose variant resolves to no body) is drawn as the cylinder stand-in (`_add_capsule`, written by `RigidDrawer`,
labelled and keyed like a body, counted in `stats["capsules"]`); a CARLA substitution increments `carla_substituted`. A
reused slot restarts its clip clock. `last_counts` keys: `live`, `active`, `slots`, `walkers`.

| `stats` key | Meaning |
|---|---|
| `updates`, `adds`, `removes` | calls and changes |
| `creates`, `reuses` | new prims / freelist hits |
| `skipped`, `capsules` | adds skipped, and walkers drawn as the stand-in |
| `carla_substituted` | CARLA variant replaced by a Rocketbox body |
| `writes` | writer's counter at the last write |

Variant selection: with a hello table, a skin `v` indexes `variant_pool[min(len−1, floor(v·len))]`; without a table
(procedural blueprint), the skin is hashed with the actor id into `body_order`; a blueprint name
`walker.pedestrian.NNNN` uses `byBody`/`substitutions`; an index with no table falls back to `body_order[idx % 49]`.
Crowd weights come from `variants[].weight`, else police 1, child 2, heavy 4, other 10.

Walker slot record (`_Slot`): `path`, `body`, `actor_id`, `active`, `entry`, `scale` (`K, K, K`, or `sxz, sy, sxz` for a
stand-in), `capsule`, `clip_name`, `clip_time` (frames), `gait` (info dict), `pos`, `quat` (xyzw), `visible`.

Gait: `walking = amp > 0.5`; `gait = body.hipsH / 1.05008 · K`; walk clip minimises
`|log(max(0.2, v) / max(0.2, clip.speed · gait))|`; above `RUN_SPEED` a walker whose body has a run clip (`runClip`,
`s_rushed_run`, kind `run`) plays it; idle clip is
`cands[min(len−1, int(seed·7.13·len) % len)]`; the clip clock starts at `(phase·13.7 % 1)·frames`, resets to 0 for a
walk clip or `(variant·97.1 % 1)·frames` for an idle on a clip change, and advances
`clamp(dt, 0, 0.1)·fps·rate·(pace if walk else 1)`, with `rate = clamp(v/(clip.speed·gait), 0.5, 2.3)`. Pose blend is
`nlerp(idle, walk, amp)`; the hips translation is scaled by `body.hipsH / clip.hipsH`; the root joint is
`(0, −ground, 0)` with the clip's interpolated per-body ground; invalid joints keep the layer rest.

Gait info keys: `body`, `variant`, `clip`, `kind`, `phase`, `walking`, `amp`, `pace`, `speed`, `rate`, `gait`, `sxz`,
`sy`, `scale`, `clip_time`, `clip_frames`, `clip_fps`, `w`, `hz`, `walk_clip`, `idle_clip`.

## `valdrada_omni.walker_writers`

| Constant | Value | Meaning |
|---|---|---|
| `JOINTS` | `66` | joints per skeleton pose |
| `QUAT_TOL` | `1e-6` | quaternion comparison tolerance |

### `SkelWriter`

| Method | Signature | Meaning |
|---|---|---|
| `create_walker` | `(path, body)` | create/re-activate a SkelRoot Xform referencing `<body>.usda`; idempotent, rebinds on a body change |
| `remove` | `(path)` | take the prim out of the drawn scene |
| `set_root_poses` | `(paths_or_indices, pos, quat)` | `pos` (N,3) m tile frame; `quat` (N,4) xyzw, `R_y(yaw − 90°)` |
| `set_walker_scales` | `(paths_or_indices, scales)` | `(N,)` uniform or `(N,3)`, the record's `(sxz, sy, sxz)` overriding the layer |
| `set_skel` | `(paths_or_indices, rotations, translations)` | rotations (N,66,4) float32 xyzw; translations (N,66,3) float32 m |
| `set_visible_many` | `(paths, visible)` | cull visibility; returns changed opinions |
| `flush` | `()` | close a batch |

The Kit host additionally calls `sync()`, `attach_pending()`, `needs_render()` and `rendered()` on a skeleton writer
when it implements them; `FabricSkelWriter` does, `UsdSkelWriter` does not.

### `UsdSkelWriter(SkelWriter)`

| Member | Signature | Returns | Meaning |
|---|---|---|---|
| `__init__` | `(stage, walkers_dir, *, log=None)` | — | plain USD with cached handles |
| `asset_for` | `(body)` | `str` | `<walkers_dir>/<body>.usda`; `FileNotFoundError` when absent |
| `create_walker` | `(path, body)` | `None` | untyped prim + reference; ops ordered `translate, orient, scale` |
| `remove` | `(path)` | `None` | invisible and deactivated (over opinions survive) |
| `set_root_poses` | as `SkelWriter` | `None` | one `ChangeBlock`; skips unchanged |
| `set_walker_scales` | as `SkelWriter` | `None` | one `ChangeBlock`; skips unchanged |
| `set_skel` | as `SkelWriter` | `None` | writes `/Anim` rotations/translations only when the array changed |
| `set_visible_many` | `(paths, visible)` | `int` | visibility only |
| `flush` | `()` | `None` | no-op |

`writes` counts attribute Sets; `layers_used` is the set of layer stems created. `ValueError` on array/path count
mismatch; `KeyError` for a path never created.

### `FabricSkelWriter(SkelWriter)`

| Parameter | Default | Meaning |
|---|---|---|
| `stage` | required | USD carrier stage |
| `walkers_dir` | required | body layers |
| `stage_id` | `None` | Fabric stage id; `None` reads the current one at attach |
| `log` | `None` | sink |

| Member | Signature | Returns | Meaning |
|---|---|---|---|
| `usd` | attribute | `UsdSkelWriter` | identity, semantics and USD fallback |
| `writes` | property | `int` | USD + Fabric writes |
| `create_walker` | `(path, body)` | `None` | USD create; new path sets a pending attach, known path queues rehydrate |
| `remove` | `(path)` | `None` | USD hide/deactivate; leaves the active record |
| `set_visible_many` | `(paths, visible)` | `int` | delegated to USD |
| `set_root_poses` | as `SkelWriter` | `None` | buffers the newest root pose |
| `set_walker_scales` | as `SkelWriter` | `None` | buffers the scale; writes USD once for prims without Fabric handles |
| `set_skel` | as `SkelWriter` | `None` | buffers the 66-joint arrays |
| `flush` | `()` | `None` | writes this tick's touched walkers: Fabric where attached, USD where not |
| `sync` | `()` | `None` | after the edit context: rehydrate, attach if a new prim has rendered, replay every active record |
| `attach_pending` | `()` | `bool` | no Fabric stage yet, or a pending/failed attach |
| `needs_render` | `()` | `bool` | pending attach needs one render first |
| `rendered` | `()` | `None` | increments the render count |
| `handles` | `(path)` | `_FabricSkelHandles \| None` | Fabric handles |
| `read_root_matrix` | `(path)` | `4×4 list \| None` | root `_localMatrix`, row-vector |

`stats` keys: `fabric_root`, `fabric_skel`, `usd_root`, `usd_skel`, `skipped`. Counters: `attach_count`, `attach_ms`,
`sync_ms`, `missing_prims`, `anim_usd`, `reuse_ok`, `reuse_fallbacks`, `_fabric_writes`. `can_write_instanceable = False`;
`refresh_paint_on_reuse = True`.

Root matrix order is `p' = p · S · R(q) · T` (USD `[translate, orient, scale]`); the scale is folded into the matrix.
Joint arrays are written through `usdrt.UsdSkel.Animation.CreateRotationsAttr()/CreateTranslationsAttr()` when present;
a walker whose root or `/Anim` is missing from Fabric falls back to `UsdSkelWriter` for that part, counted in
`missing_prims`/`anim_usd`. Before the first attach, `flush` authors through plain USD so the first drawn frame is the
real pose; `sync` then replays the newest record into Fabric.

## Checks

| Script | Needs | Proves | Main flags / defaults |
|---|---|---|---|
| `check_against_core.py` | host, real core | transport/state half end to end: hello, load events, `wait_until_loaded`, 20 ticks, spawned vehicle pose within 1 cm after API → tile conversion, capture camera/group fields, stub capture delivered to `listen` | `--port 2012`, `--ticks 20` |
| `check_pools_host.py` | host, usd-core, real core | `VehiclePool` + `UsdWriter` on an in-memory stage: active prims equal live vehicles, pool slots equal stage children, taxi pose, wheels, paint, prototypes, 200 ticks | `--port 2014`, `--ticks 200` |
| `check_walkers_host.py` | host, usd-core | every `out/usd/walkers` layer: 66 joints, 4-influence weights summing to 1, textures ≤1024, triangles <40,000, CPU skinning stride and feet within 5 cm | no core |
| `check_walkers_pool_host.py` | host, usd-core, real core | `WalkerPool` + `UsdSkelWriter`: 530 ambient + one API walker, 100 ticks; slots, gait, feet, no CARLA layer referenced | `--port 2016`, `--ticks 100` |
| `check_ground_classes.py` | host, real core | the core's ground fill against a synthetic semantic/depth renderer across ten hello cases (`renderer`, missing field, `core`, `renderer`) | `--port 2015`, `--skip-disabled` |
| `check_unsupported_outputs.py` | host, real core | a sensor whose renderer cannot serve its outputs makes `World.tick()` raise `needs_renderer` naming it, with no frame, hang or silent wait; transient errors stay in `last_tick` and raise only with `World.tick(raise_on_sensor_error=True)` | `--port 2061`, `--ready-timeout 240` |
| `check_m0.py` | Docker Kit, real core | M0: hello, load, rgb/depth/semantic 1280×720 captures, 100 synchronous ticks, PNG samples | `--port 2012`, `--ticks 100` |
| `check_m1.py` | Docker Kit, real core | M1 vehicles: pool, 200 measured ticks, paint/recycle probe, frustum cull, depth geometry, write budget | `--port 2012`, `--ticks 200`, `--warmup 20`, `--write-budget-ms 10` |
| `check_m1_walkers.py` | Docker Kit, real core | M1 walkers: 150 ambient + API walker, 220 measured ticks, projection, semantic presence, gait, feet | `--port 2013`, `--ticks 220`, `--walkers 150` |
| `check_m2.py` | Docker Kit, real core | M2: six API actors (three vehicles, three walkers), each label row's id/class/key, instance code at the projected centre, area/bbox agreement, ≥99 % instance pixels decoded | `--port 2080`, `--ticks 8`, `--warmup 6` |
| `check_step0.py` | Docker Kit, real core | depth frame identity across six teleports (a one-capture lag lands in a crop the previous taxi does not reach) and first-capture-after-spawn for a vehicle and a walker; `--negative-control` must report `depth=LAGS` with `VALDADA_DEBUG_STALE_DEPTH=1` | `--port 2060`, `--subframes 2`, `--teleports 6` |
| `spike_instance_cost.py` | Docker Kit | instance readout cost against the stage's labelled uid count; variants `full`/`instancers`/`static`; every readout path timed and compared | `--captures 20`, `--actors 12`, `--width 1280`, `--height 720` |
| `conformance_api.py` | running core + renderer; a second core with no renderer for one row | 37 Annex A.2, M3 and API-semantics surfaces once; `PASS`/`FAIL`/`UNSUPPORTED(expected)` (amodal off by default, rain undrawn); exits non-zero only on a real `FAIL`; writes PNGs, take/timing JSON and `matrix.json` to `--out` | `--host`, `--port 2050`, `--no-renderer-port 0`, `--out`, `--settle 30`, `--hello-out` |
| `conformance_sizes.py` | running core + renderer | `image_size` ladder, 11 sizes: 640×360, 960×540, 1920×1080, 3840×2160, 3841×2160, 3840×2161, 4000×2200, 4096², 5120², 6144² and 8192² (tiled above 4096); writes `sizes.json`; run it last (a new product can exhaust GPU memory) | `--host`, `--port 2050`, `--out` |
| `check_outputs_parity.py` | Docker Kit, real core | outputs, protocol and operations: error codes through a protocol proxy, guides, `depth_max`, warm frames, path tracing, the size ladder and 8192² tiling with seam controls; 97/97 on a cold start with a quiet GPU | `--port 2350`, `--sizes`, `--skip-sizes`, `--aa off` |
| `check_pose_change.py` | Docker Kit, real core (or `--attach`) | labels after a camera pose change and three capture groups at three poses; 14/14 on a cold start with a quiet GPU | `--port 2090`, `--ticks 12`, `--max-tick-s 1.5` |
| `check_actors_parity.py` | Docker Kit, real core (or `--stub`) | parity rows 16, 20, 21, 24, 27, 68, 69: lamps (day and night), the stuck-lens test `lampstick`, trains, boxes, walkers, glass, glass exposure, lamp cost | `--port 2340`, `--sections`, `--aa fxaa` |

The `check_m*` scripts start and stop the core and the renderer container themselves; the host checks start only the
core and use usd-core. `check_walkers_host.py` uses neither.

| Spike | Report | Question / what it proves |
|---|---|---|
| `spikes/s1_capture_loop.py` | `s1_report.md` | synchronous Replicator capture loop: timing by `rt_subframes` and AA, frame identity, projection error, a second render product, memory |
| `spikes/s2_instancer_segmentation.py` | `s2_report.md` | semantics and instance ids of point-instanced props across five authoring layouts, against a hide-the-prop depth ground truth |
| `spikes/s3_pose_throughput.py` | `s3_report.md` | 500 vehicles × 5 prims + 150 walkers per tick across plain USD, USDRT/Fabric, `XFormPrim` and `PointInstancer`; same-frame visibility, leaks, crash isolation |
| `spikes/s4_walker_skinning.py` | `s4_report.md` | 150 live `UsdSkel` walkers, 66 joints each, ≤15 ms per tick added, rendered pose matches the sampled clip and appears in the same frame |

### Conformance surfaces

`conformance_api.py` exercises these 37 surfaces; the assertion is what the script checks. `UNSUPPORTED(expected)`
marks the decided gaps: amodal fields on a default host and rain (parsed, not drawn). Everything else must PASS.

| # | Surface | Assertion |
|---:|---|---|
| 1 | `Client` | an attached `omniverse` renderer; its five outputs; client/server versions and resolution |
| 2 | `World settings (apply/get)` | `apply_settings(synchronous_mode=True, fixed_delta_seconds=0.05)` round-trips |
| 3 | `Map queries` | junction ≥3 arms, spawn points, waypoint, surface height, walk route |
| 4 | `wait_until_loaded` | returns a dict with `loaded: True` |
| 5 | `World.tick` | the snapshot frame advances by exactly one |
| 6 | `get_snapshot` | frame > 0 and timestamp > 0 |
| 7 | `spawn_actor / Actor` | spawn, bbox, velocity, `set_transform` round-trip, `is_alive` |
| 8 | `Vehicle.apply_control` | speed > 0.5 m/s after 24 ticks, `get_control().throttle > 0` |
| 9 | `Vehicle.set_autopilot` | displacement > 0.5 m after 200 ticks |
| 10 | `Walker.apply_control` | displacement > 0.3 m in 24 ticks |
| 11 | `WalkerAIController` | route > 1 point, state in `walking`/`arrived`/`idle` after 20 ticks |
| 12 | `sensor.camera.rgb` | 1280×720, 75° fov, 1280·720·4 bytes |
| 13 | `sensor.camera.depth` | 1280×720, `depth_max > 0`, finite pixels |
| 14 | `sensor.camera.semantic_segmentation` (+`image_size`, `sensor_tick`) | 640×360 from `image_size_x/y`, fov 70, `sensor_tick 0.2` → 3 frames in 12 ticks, ids inside the class table |
| 15 | `sensor.camera.instance_segmentation` | 1280×720 plane with rows, every row's id in the plane, its area equal to the plane count |
| 16 | `sensor.camera.bounding_boxes` | rows for the parked actor, every row a known class |
| 17 | `sensor.camera.bounding_boxes` (amodal) | default host has no amodal fields and no error: `UNSUPPORTED(expected)` |
| 18 | `set_weather` (API state round trip) | `night` round-trips and the previous weather is restored |
| 19 | `instance` decode + `ObjectLabel` fields | codec round-trip, row ids in the plane, alpha 255, box/area/extent/yaw/location, `amodal_bbox`/`occlusion` `None` when absent |
| 20 | labels after the camera moved between captures (single group) | rows keep the parked actor after a capture at another pose |
| 21 | labels with three capture groups in one tick | every tick keeps its label rows with three poses alive; the median tick after the first (product creation and cuts, 9–13 s) must stay under 3 s |
| 22 | `set_weather` presets (auto exposure) | median/mean luma ordering across day/golden/dusk/night at the test view |
| 23 | `set_weather` presets (manual exposure) | night darkest, frames differ, every frame reports `manual` and EV 0 |
| 24 | `set_weather` rain | parsed, round-trips, not drawn: `UNSUPPORTED(expected)` |
| 25 | `set_weather` bad `time_of_day` | raises `bad_weather` |
| 26 | `exposure_compensation` | +1 EV ≈ 2× linear luma, -1 EV ≈ 0.5×; timing reports the compensation |
| 27 | `exposure_mode` auto vs manual (night) | auto meters onto the key; manual reports EV 0 and holds still; the two report different modes |
| 28 | `camera attribute fov` | a parked car's box width follows the pinhole ratio between 90° and 60° |
| 29 | `camera attribute min_pixels` | a high `min_pixels` drops rows, none under the bar stays |
| 30 | `render_mode` / `samples_per_pixel` | a `render_mode="pathtrace"` camera reaches the renderer and its frame differs from the raster frame of the same pose |
| 31 | `depth_max` / sky value | sky pixels equal `depth_max` (`min(far, 1000 m)`), float32 |
| 32 | `start_take` / `stop_take` | rows at 30 fps round-trip; a second `stop_take` raises `no_take` |
| 33 | `World.tick` timing (sync) | p50/p95 with no sensors, with an rgb group, and with `sensor_tick` |
| 34 | large captures | 4000×2200 and 8192×8192 (tiled) semantic captures deliver a plane of the requested size with no error row next to an rgb camera in another group, the tick raises nothing and the renderer stays healthy |
| 35 | `needs_renderer` (no renderer attached) | on the `--no-renderer-port` core, `sensor.listen()` raises `needs_renderer` |
| 36 | asynchronous mode | `tick()` raises `not_synchronous`; the core free-runs and delivers frames on its own clock |
| 37 | `wait_until_loaded` outside the stage block | block scene: returns loaded, with the static block's far ring only (with `--stream` the ring is loaded instead) |

Harness functions in `conformance_api.py`:

| Function | Signature | Returns | Meaning |
|---|---|---|---|
| `unit` | `(yaw_deg)` | `spatialtwin.Location` | unit direction for a compass yaw |
| `code_of` | `(exc)` | `str` | `"[code] "` for an exception carrying a `.code`, else `""` |
| `record` | `(surface, status, detail, seconds)` | `None` | appends one result row and prints it |
| `exercise` | `(surface, fn)` | `None` | runs one surface, classifies PASS/FAIL/UNSUPPORTED(expected), records its duration |
| `drain` | `(q)` | `list` | non-blocking drain of a `queue.Queue` |
| `timing_errors` | `(world)` | `list[dict]` | `world.last_tick["timing"]["sensors"]` rows with an `error` |
| `main` | — | `int` | runs the 37 surfaces; 0 when there is no real FAIL |

The final run (2026-12-11, final code, a dev session on the shared GPU) is `conformance_api.py --no-large`: **34 PASS, 0 FAIL,
2 UNSUPPORTED(expected), 1 SKIPPED** of 37 (`--no-large` reports the 4000 × 2200 / 8192 × 8192 capture row as SKIPPED: it is above the 1920 × 1080 cap used
on the shared GPU). The weather rows pass (auto presets median 38 / 32 / 23 / 16, manual presets, +1 EV 1.87×, −1 EV 0.48×). Earlier runs are
superseded: a cold start with the GPU shared printed 32 PASS, 3 FAIL, 2 UNSUPPORTED (the three-group tick time, the large-capture row refused by the
capture guard, and the async row after it); a dev-session run before the reload fix printed 30 PASS, 4 FAIL on a black raster; the 2026-12-08 run
(31 PASS, 3 FAIL, 3 UNSUPPORTED) predates the pose-change fix and the `render_mode` forwarding.
`conformance_sizes.py` is the separate `image_size` ladder described in the checks table.

## Unverified

::: warning Not re-run in this environment
- The Kit-side behaviour in this page is read from source and from the recorded checks; it was not executed here (no
  Kit, GPU or container). The exact `AnnotatorCache.get_data` return shapes and the `ctypes` fallback are documented
  from `capture.py` and `README_M2.md`, not re-measured.
- The final 37-surface run is `conformance_api.py --no-large` in a dev session (34 PASS, 0 FAIL, 2 UNSUPPORTED(expected), 1 SKIPPED).
  It was not made as a cold start and not on a quiet GPU, and the large-capture row was skipped, so a quiet cold run of the final code was not made;
  the large sizes are accepted from the 2026-12-10 `check_outputs_parity.py` run.
- The core's exact `render.state` `env`/`view` keys are taken from the render protocol and `core/api/render.mjs`; the
  client copies them without validation, so a core addition appears in `raw` and `env`/`view` unchanged.
- **8192 × 8192 capture ran on Kit on a quiet GPU.** `check_outputs_parity.py` passed 97/97 (cold start,
  `out/kitgate/P3_outputs_parity.log`): 8192² in 4 tiles of 4096², depth and semantic against a direct 2048² capture
  within 0.007 % (p99) and 99.993 %, no real tile seam, and the vertical aperture-offset sign
  (`TILE_V_OFFSET_SIGN = -1`) confirmed. Runs on a GPU shared with other jobs hit the capture guard or Kit's own
  out-of-memory.
- **The `--quality` tiers are not measured.** `high` is Kit's own state and writes nothing; `low`, `medium` and
  `cinematic` are unit-tested for the write and the readback only. No artifact holds a Kit A/B run of their effect on the
  image or the tick time.
- **`--gpu` is untested as a device selector.** It reaches `SimulationApp.active_gpu`; the host has one GPU.
- **`compiling` is time-boxed.** Kit's streaming flag counts for at most 2 s after a capture and only with no file load
  in flight; under continuous heavy captures `pending` can reach 0 while streaming continues. Kit 106.5 exposes no
  shader/PSO compile counter, so a pipeline compile is not visible in `render.loaded`.
:::
