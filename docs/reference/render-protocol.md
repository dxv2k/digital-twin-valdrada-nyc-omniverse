---
title: Render protocol
kind: reference
---

# Render protocol (`valdrada.render/0`)

The messages the core and a renderer exchange on the API's TCP port. The core simulates and answers the Python API; a
renderer attaches to it, receives the actor and camera poses of every step, draws the cameras that ask for an image, and
returns the planes as blobs. `core/api/render.mjs` is the core side, `sim/api/bridge.js` groups the sensors and sends
each group's capture, and `renderer/valdrada_omni/protocol.py` with `capture.py` is the Omniverse side.

| | Core | Renderer |
|---|---|---|
| keeps | the simulation, the clock, the actor table, the API, the load set | the USD stage, materials, the frame, TAA history, culls, LODs |
| per step | steps, sends `render.load` when the set changes and `render.state`, sends one `render.capture` per sensor group | draws the pose it is sent, returns the planes |
| never | loads a mesh or draws | creates, moves or reclassifies an actor; runs a simulation step |

One core serves any number of Python clients. One renderer serves a sensor group: the attached renderer that announces
the most of the group's outputs (`serving()` in `core/api/render.mjs`). An output that renderer does not
announce fails `needs_renderer` for the group even when another attached renderer announces it; the core never splits
one capture across renderers. A second renderer may serve other groups.

```mermaid
sequenceDiagram
  participant R as Renderer
  participant C as Core
  participant P as Python client
  R->>C: render.hello
  C-->>R: render.load (first set, sent while handling the hello)
  C-->>R: hello answer (class table, kinds, the same load set)
  R->>C: render.loaded
  P->>C: world.tick
  C-->>R: render.state (+ ATRK frame block)
  C-->>R: render.capture (one per sensor group)
  R->>C: render.result (+ planes)
  C-->>P: sensor events
  C-->>P: world.tick answer
```

## Transport

The framing of the [wire protocol](/reference/wire-protocol#transport) on the same port: one TCP connection,
`[u32 big-endian length N][u8 kind][N-1 bytes]`, kind 1 JSON, kind 2 binary. A JSON message with binary frames after it
carries `"blobs": n`; the core writes the count and the renderer reads `n` frames. On a connection whose first request
was not `render.hello`, every other `render.*` request is answered `not_a_renderer`.

The core sends three events, without `id`: `render.load`, `render.state`, `render.capture`. The renderer sends three
requests: `render.hello`, `render.loaded`, `render.result`.

## `render.hello`

The renderer's first request. It registers the client and asks for the static tables.

| Param | Type | Default | Meaning |
|---|---|---|---|
| `protocol` | string | — | if given, must be `valdrada.render/0`, else `bad_protocol` |
| `renderer` | string | `"unknown"` | client name; the core stores it and returns it in `server.info` and `get_renderer_info()` |
| `version` | string | — | the client's own version string, returned in the same renderer row |
| `outputs` | string[] | `["rgb"]` | subset of `rgb`, `semantic`, `instance`, `depth`, `labels`, `cir`; a capture is sent only to a renderer that announces what the group needs |
| `max_size` | `[w, h]` | — | largest capture the client accepts; a declaration, the core does not enforce it |
| `tier` | string | `"high"` | `low`, `medium`, `high` or `cinematic`; the core runs its streaming manager at this tier, and an unknown name falls back to `low` (`tierParams`, `core/streaming/stream.mjs`) |
| `amodal` | boolean | `false` | whether the client measures amodal boxes; the core stores it and does not use it. The Omniverse renderer sends `true` only with `--amodal-cuboid` |
| `gpu` | string | — | the GPU Kit renders on; the core stores it and returns it in the renderer row |
| `ground_classes` | string or boolean | — | `"core"`/`true`: the core fills unlabelled ground; `"renderer"`/`false`: it does not; see [Ground classes](#ground-classes) |
| `load_cameras` | boolean | `false` | `true`: every `render.load` also carries `cameras`; the Omniverse renderer sets it with `--stream` |

The answer is the static world plus the first load set:

| Field | Type | Meaning |
|---|---|---|
| `protocol` | string | `"valdrada.render/0"` |
| `api_version` | string | the core's API version (`0.1.0`) |
| `geo_origin` | `{lat, lon}` | the project origin (`40.7831`, `-73.9712`) |
| `frame`, `timestamp` | integer, number | the current API frame and simulation time |
| `classes` | array | the segmentation table: `{id, name, rgb, isthing}` per row; read from `renderer/semantic_classes.json` |
| `vehicle_kinds` | array | per kind index: `{kind, size, wheelbase, hubs, articulated, palette, base}` |
| `walker_variants` | array | the crowd's variants: `{index, body, id, age, build}` |
| `train_kinds` | string[] | `["r62a", "m7a", "m8"]` |
| `env` | object | `{time_of_day, night, rain, clock}` |
| `view` | object | `{pos, quat, fov_y_deg, aspect}`: the core's view camera in the renderer frame |
| `load` | object | the first `render.load` set |
| `formats` | object | output name → plane format: `rgb: rgba8`, `semantic: class_u8`, `instance: instance_rgba8`, `depth: depth_f32`, `labels: labels`, `cir: cir_c64` |

`vehicle_kinds[k]`: `kind` is the prototype key; `size` the `[width, height, length]` in metres; `wheelbase` and `hubs`
the wheel geometry (`{id, p: [x, y, z], r}` in the model frame; hubs with id 5 and above are the second axle of a
bus, `core/sim/fleet.mjs`); `articulated` `{pivot, tow}` or `null`; `palette` the paint family and `base` the kind it
repaints. The frame block's `kind` field indexes this array.

While handling the hello the core computes the first load set and sends `render.load`; the hello answer follows and
repeats that set in `load`. The first `render.state` follows on the next immediate. A second hello on the same
connection replaces the client's state, including its set of known actors.

## `render.load`

The streaming manager's set, sent whenever it changes, before that step's state. Each renderer has its own manager at
the tier its hello named. The manager keeps a square grid of 128 m cells round each camera (`cells`); a cell that is
not in the baked cell cache index (`cellcache/index.json`) is listed in `cells_missing` and is covered by the
coarser LOD chunks instead. Chunks come in levels L1 to L6, and a chunk is replaced by its children only once every
child is resident, so there is no hole. A chunk that enters or leaves the drawn set fades over a fixed time;
`fading` lists it with its alpha, and `mode` 0 is the incoming side, 1 the outgoing side. The renderer loads what the
set names, unloads the rest, and reports back with `render.loaded`.

| Field | Type | Meaning |
|---|---|---|
| `event` | string | `"render.load"` |
| `frame` | integer | the API frame when the set changed |
| `seq` | integer | the load's sequence number, counted up per load; `render.loaded` echoes it |
| `centre` | `[x, y, z]` | the view camera's position in the renderer frame |
| `tier` | string | the tier this manager runs at |
| `cells` | string[] | baked 128 m cells, keyed `"<cx>_<cz>"` |
| `cells_missing` | string[] | grid cells absent from the cell cache index; chunks cover them |
| `chunks` | string[] | resident LOD chunks, keyed `L<n>_<i>_<j>` |
| `fading` | array | `[key, alpha, mode]` for chunks leaving or entering |
| `landmarks` | string[] | landmark packages in the set |
| `cameras` | `[x, z][]` | only for a hello with `load_cameras: true`: the view camera, the spectator when it is more than 50 m away and every listening camera, metres in the renderer frame. The set is recomputed when one crosses a 64 m cell (`LOAD_CAM_Q`), so a tile renderer can ring tiles round them |

`render.loaded` is the renderer's answer:

| Param | Type | Default | Meaning |
|---|---|---|---|
| `frame` | integer | — | echo the load's frame; the core's idle check compares it |
| `seq` | integer | — | echo `render.load.seq`; an answer with another sequence is acknowledged `{ok: true, stale: true}` and ignored |
| `pending` | number | `0` | packages still in flight; a non-finite value counts as 0 |
| `resident` | object | `null` | bookkeeping; the core stores it without reading it. The Omniverse client in `--stream` mode sends `{tiles, levels, cells, chunks, levels_pending, cells_pending, compiling, far, night, buildings, uids}` (`kit_host.load_report`) |

Result: `{ok: true}` or `{ok: true, stale: true}`. A missing `frame` leaves the core's loaded frame unchanged, so
`world.wait_until_loaded` does not see the set as in. A missing `pending` counts as 0.

`world.wait_until_loaded` waits until every attached renderer has `loadedFrame >= loadFrame` and `pending === 0`
(`idle()` in `core/api/render.mjs`), and the core's own streamer is idle too. It returns after 10 consecutive frames
in which all of that holds and the tile count has not changed (`sim/api/bridge.js`, `core/api/session.mjs`).

## `render.state`

Sent after every step (a `world.tick`, a `world.wait_until_loaded` frame, an asynchronous frame). On `dt = 0` frames it
is sent at most every 100 ms (`IDLE_STATE_MS`).

| Field | Type | Meaning |
|---|---|---|
| `event` | string | `"render.state"` |
| `frame` | integer | the API frame counter **before** the step's increment; in asynchronous mode, the current frame |
| `timestamp` | number | simulation time before the step |
| `dt` | number | the step just performed; 0 on idle frames |
| `env` | object | `{time_of_day, night, rain, clock}` |
| `view` | object | `{pos, quat, fov_y_deg, aspect}` in the renderer frame |
| `actors` | object | `{add: [...], remove: [ids]}` |
| `signals` | array | `{id, key, x, z}` per junction whose state byte the block carries, in that order; sent when the list changes |
| `blobs` | integer | 1 |

`env.time_of_day` is `day`, `golden`, `dusk` or `night` (`NIGHT_OF` in `core/sim/world.mjs` sets `env.night` to 0,
0.05, 0.55 or 1). The Omniverse client scales window emission by `0.4 × night`, switches the street lamps on above 0.06
and the vehicle headlamp beams above 0.35 (`night.py`). `env.rain` is 0–1 from `world.set_weather`; the Omniverse client
stores it and changes no pixel for it. `env.clock` is `ENV.time` (`sim/world/materials.js`); the Omniverse client stores
and reports it, and no image depends on it.

The blob is one frame block of [Actor tracks](/reference/actor-tracks): four `u16` counts, then the records, little
endian (`core/tracks/format.mjs frameBlock`).

| Count | Records |
|---|---|
| vehicle count V | V × 52-byte vehicle records |
| walker count P | P × 44-byte walker records |
| signal count S | S state bytes, padded to a multiple of 4 |
| train car count C | C × 72-byte train records |

The poses are the post-step poses even though `frame` and `timestamp` name the counter before the increment: the core
sends the state from the step's post hook, after the actors moved. The region is 300 m round the view camera and every
listening camera (`VALDRADA_RENDER_RADIUS`); API actors keep their API ids, the recorder's own ids start at 1,000,000
(`API_IDS_BELOW`).

`actors.add` carries static fields only, once per actor this renderer has not seen. A patient is the exception: when its
record changes, the full record is in `actors.add` again, with no remove, and the renderer merges it into the known id.

| `type` | Fields |
|---|---|
| `vehicle` | `id, type, kind, seed, color, col, metal, grime, rough, f0, f1`, and `api: true` for an API actor |
| `parked` | `id, type, kind, kind_index, x, y, z, q, seed, col, metal, grime, rough` |
| `walker` | `id, type, variant, outfit, bagTone, umbTone, color, col, speed, phase0, f0, f1`, and `api: true` for an API actor |
| `train` | `id, type, key, service, run, car, kind, num, dest, f0, f1` |
| `patient` | `id, type, api, location, rotation, breath_hz, breath_mm, heart_hz, heart_mm, rcs`; `location` and `rotation` are in the API frame ([UWB radar](/reference/uwb-radar#render-state-patient-record)) |

`f0`/`f1` are a take's first and last frames; in a live session both are 0, because the recorder empties its frame list
after every step. A parked vehicle never appears in the frame block; its pose is in the add record. A removed actor is
deleted from the core's static records, so a re-entering actor arrives as a fresh add.

## `render.capture`

Sent once per group of due listening sensors; each group is one render, and the primary group goes first. Cameras group
by parent, relative transform, horizontal `fov` and image size. Radars group by parent, relative transform and radar
settings. A radar never shares a group with a camera.

| Field | Type | Meaning |
|---|---|---|
| `event` | string | `"render.capture"` |
| `frame` | integer | the tick's frame **after** the increment |
| `timestamp` | number | simulation time after the step |
| `capture` | integer | capture id, unique per core process; the result echoes it |
| `primary` | boolean | the group contains the primary sensor |
| `sensors` | integer[] | the group's sensor ids |
| `outputs` | string[] | what to return, in blob order: the union of the group's outputs filtered to the renderer's |
| `width`, `height` | integer | image size |
| `fov` | number | horizontal field of view, degrees |
| `transform` | transform | the group's pose in the API frame, attachments composed |
| `camera` | object | `{pos, quat, fov_y_deg, aspect, near, far}` in the renderer frame |
| `amodal` | integer | largest requested amodal count over the group |
| `min_pixels` | integer | smallest labelled area over the group |
| `exposure` | object | `{mode, compensation}` from the group's RGB camera; `mode` is `auto` or `manual` |
| `mode`, `spp` | string, integer | only when the group's RGB camera has `render_mode="pathtrace"`: `"pathtrace"` and samples per pixel (1–4096) |
| `radar` | object | only for a radar group: `{frequency, bandwidth, tx, rx, spacing, pattern, taps, max_depth}` ([UWB radar](/reference/uwb-radar#render-capture-for-a-radar-group)) |

`camera.fov_y_deg` is derived from `fov` at the image's aspect; `near` and `far` are the core camera's. The primary
sensor is the first listening RGB camera, else the first listening camera, else the first RGB camera. When no sensor is
primary, the core's `view` falls back to the spectator (`primarySensor()` in `sim/api/bridge.js`).

When the ground fill is active and the group asked for `semantic`, the core appends `depth` to `outputs` and later drops
that plane from the result unless the group asked for it (`dropDepth`).

## `render.result`

The renderer's answer to one capture: one request with the planes as blobs in `outputs` order, labels excluded.

| Param | Type | Default | Meaning |
|---|---|---|---|
| `capture` | integer | — | the capture id |
| `frame` | integer | — | the tick's frame; echoed for the renderer's own logs, the core does not read it |
| `width`, `height` | integer | — | image size |
| `outputs` | string[] | the capture's | the outputs actually returned, in blob order |
| `labels` | object | `null` | labels for `instance`/`labels` |
| `depth_max` | number | `null` | metres for pixels with no geometry |
| `timing` | object | `null` | free-form per-pass milliseconds |
| `cir` | object | — | for `cir`: `{tau0, fc, bw, rx_ant, tx_ant, taps}` |
| `error` | object | — | `{code, message}` instead of planes |

| Output | Blob | Layout |
|---|---|---|
| `rgb` | `rgba8` | `width * height * 4` bytes, rows top to bottom |
| `semantic` | `class_u8` | one class id per pixel |
| `instance` | `instance_rgba8` | `code = r + g*256 + b*65536`; id = `code * 5029001 mod 2^24`; 0 for background and stuff |
| `depth` | `depth_f32` | float32 little-endian per pixel, metres along the view axis |
| `labels` | none | `labels` in params |
| `cir` | `cir_c64` | complex64 little-endian, `[rx_ant, tx_ant, taps]`, `rx_ant * tx_ant * taps * 8` bytes |
| `albedo`, `normal` | `rgba8` | denoiser guides the Omniverse client accepts when asked (`capture.GUIDES`); it never announces them, so the core never requests them |

A renderer that cannot serve an output answers `{"error": {"code": "unsupported_output"}}` for that capture; the core
reports `needs_renderer` to the API for the sensors that needed it. A group the chosen renderer serves in part still
returns the outputs it serves: the core's capture result names the rest in `unserved`, delivers the served sensors, and
records one failure entry per unserved sensor (see Errors). An output another attached renderer announces but the chosen
renderer does not is still `unserved`. An unknown or already-finished capture id is answered
`{ok: false, reason: "no such capture"}` and ignored.

`labels` = `{camera, instances, classes}`; the core reads those three keys and drops any other key (`labelsOut` in
`sim/api/bridge.js`).

| Field | Meaning |
|---|---|
| `camera` | `{K, fov_y_deg, aspect, near, far, lonlat, pos, quat, yaw, pitch, roll}` |
| `instances` | one row per object: `{id, code, class_id, class, key, bbox, area, truncated, pose}`; `code` is the instance code of `id`; with `amodal > 0` also `amodal_bbox`, `amodal_area`, `occlusion` |
| `classes` | the class table rows |

`pose` is `{pos, yaw, dims}` in the renderer frame (`dims` = width, height, length) and is optional. The core converts
each row with `labelsOut`: `actor_id` is parsed from a key ending in `api<id>` when that id is still in the actor table,
else 0; `location` is `pose.pos` in ENU; `yaw` is degrees CCW from east; `extent` is `{x: dims[2]/2, y: dims[0]/2,
z: dims[1]/2}`; `sensor_transform` is added at the top level. The row's `key` convention is `veh:<kind>:api<id>` and
`ped:api<id>` for API actors, the core's own id otherwise.

`timing` is passed through into the API's `world.tick` timing. When the core fills ground classes it adds `ground_ms`
and `ground_px` to that object.

## Ground classes

Some renderers label by component (one stencil per component) and leave whole ground meshes unlabelled. The core can fill
class 0 from the simulation's surface map and the frame's depth.

| `ground_classes` | Effect |
|---|---|
| `"core"` or `true` | the core adds `depth` to every `semantic` capture and fills unlabelled pixels |
| `"renderer"` or `false` | no depth is added and nothing is filled |
| absent | `renderer: "unreal"` and `renderer: "omniverse"` opt in; every other name does not |
| another value | the core logs one warning and uses the renderer's default |

```mermaid
flowchart LR
  C["render.capture asks semantic"] --> D{"hello ground_classes fills?"}
  D -- "no" --> S["plane returned as drawn"]
  D -- "yes" --> A["core appends depth to outputs"]
  A --> F["groundClasses(): class 0 pixels within 0.3 m of a surface get a class"]
  F --> K{"group asked for depth?"}
  K -- "yes" --> R["semantic and depth returned"]
  K -- "no" --> X["depth dropped, depth_max null"]
```

The fill is disabled for every renderer by `VALDRADA_GROUND_CLASSES=0`. It also requires the renderer to announce `depth`
in its hello. It writes only pixels whose class is 0; any class the renderer returned survives. It reconstructs the
world point from `depth`, `camera.pos`, `camera.quat`, `camera.fov_y_deg`, `camera.aspect` and `depth_max`, and accepts a
surface within 0.3 m. The surface kinds map to classes as follows:

| Surface kind | Class |
|---|---|
| `asphalt` | 3 `road` |
| `sidewalk` | 4 `sidewalk` |
| `busred` | 10 `bus_lane` |
| `gutter` | 11 `gutter` |
| `brick`, `plaza` | 13 `plaza` |
| `path`, `gravel` | 14 `footpath` |
| `grass`, `grassU` | 16 `grass` |
| measured terrain off the streets | 15 `terrain` |

Painted markings are not in the surface and read as road. Near a tile edge the neighbouring tiles are asked, and at a
kerb the cell whose surface the pixel lies on wins. When the group did not ask for depth, the added plane is deleted from
the result and `depth_max` is nulled.

## Frames and numbering

| Message | Frame value | Pose time |
|---|---|---|
| `render.load` | current API frame when the set changed | — |
| `render.state` | frame before this step's increment | post-step poses |
| `render.capture` | frame after the increment | post-step |
| `render.result` | the capture's frame, echoed by the renderer | — |

The camera block and `transform` describe the same camera: `transform` in the API frame, `camera` in the renderer frame.
`toThree(l) = (x, z, -y)` and `fromThree(v) = (x, -z, y)` convert positions; `camQuat` converts orientation.

## Asynchronous mode

A 16 ms timer in the core steps the simulation by the real time elapsed since the last step, capped at 0.1 s of `dt`
per step, and sends one `render.state` per step. Sensors fire on their own `sensor_tick` clock. A renderer draws the
latest state; each capture carries the frame it was taken at.

## Errors

| Code | When | Seen by |
|---|---|---|
| `bad_protocol` | hello names another `valdrada.render/<n>` | the renderer's request |
| `not_a_renderer` | a render request before hello | the renderer's request |
| `unknown_method` | a `render.*` method the hub does not know | the renderer's request |
| `unsupported_output` | `render.result` carries an error for an output | the API capture as `needs_renderer` |
| `internal` | the hub raised an exception without a code while handling a render request | the renderer's request |
| another renderer `error.code` | any other error in `render.result` | passed through as the sensor call's code |
| `needs_renderer` | the chosen renderer does not announce the capture's outputs (or none is attached) | `world.tick()` of a client listening to the sensor by default, and `last_tick` |
| `renderer_timeout` | no result within 180 s, plus `spp` seconds for a path-traced capture | `last_tick`, and `world.tick(raise_on_sensor_error=True)` |
| `renderer_gone` | the renderer disconnected with captures pending, or between two sensor groups of one tick (the groups not yet sent fail the same way, not with `internal`) | every pending or unsent capture: `last_tick`, and `world.tick(raise_on_sensor_error=True)` |
| `renderer_exiting` | a renderer answers outstanding captures during shutdown | the capture that was pending: `last_tick`, and `world.tick(raise_on_sensor_error=True)` |

The capture timeout is `VALDRADA_CAPTURE_TIMEOUT_MS` (180,000 ms by default). A capture is served by the renderer that
announced the most of its outputs; if none matches, it rejects with `needs_renderer`, carrying `unserved` (the outputs
nothing served) and `available` (what the attached renderers do serve). Because captures happen inside a tick, the
failure is recorded in `timing.sensors` as one entry per affected sensor — `{sensors: [id], type_id, error, outputs,
renderer, available, message}` — and the sensors that were served still get their events. The Python API's
`world.tick()` raises `SpatialTwinError` for `needs_renderer` by default, after the served sensors have delivered;
`renderer_timeout`, `renderer_gone`, `renderer_exiting` and `internal` stay in `last_tick` and log one throttled warning
unless `world.tick(raise_on_sensor_error=True)` asks for every failure. `last_tick` keeps the whole answer. In
asynchronous mode there is no `tick()`: the core logs every failure and retries the sensor after `max(sensor_tick, 1)`
seconds, so a `sensor_tick` of 0.2 waits 1 s.

## Versions

A breaking change bumps `valdrada.render/<n>`, and the hello names the version both sides speak. The project's policy
is to add fields and not to repurpose one; nothing in the code enforces it. This page documents `valdrada.render/0`.

## Implementation map

| Part | Code |
|---|---|
| hub: hello, load, state, capture, result, ground fill | `core/api/render.mjs` |
| socket framing and blob assembly | `core/api/server.mjs` |
| sensor due, grouping, labels to API form | `sim/api/bridge.js` |
| frame-block writer | `core/tracks/format.mjs` (`frameBlock`) |
| records, static actor fields | `core/tracks/recorder.mjs` |
| load sets | `core/streaming/stream.mjs` |
| Omniverse client | `renderer/valdrada_omni/`; see [Omniverse client modules](/reference/omniverse-client) |

## Related

- [Actor track format](/reference/actor-tracks) — the state blob, byte by byte.
- [Semantic classes](/reference/semantic-classes), [Instance codes](/reference/instance-codes).
- [How to choose where ground classes come from](/how-to/choose-ground-class-source).
- [Explanation: rendering clients](/explanation/rendering-clients), [Omniverse design](/explanation/omniverse-design).
