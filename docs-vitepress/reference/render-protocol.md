---
title: Render protocol
kind: reference
---

# Render protocol (`valdrada.render/0`)

The contract between the headless core and a renderer client. The core simulates and answers the Python API; a renderer
holds the city packages, draws the core's state and returns pixels, depth and labels, which the core hands to the API as
`sensor` events. `docs-vitepress/specs/render-protocol.md` is the specification; `core/api/render.mjs` is the hub and
`sim/api/bridge.js` the sensor-group code that feeds it.

| | Core | Renderer client |
|---|---|---|
| owns | simulation, clock, actor table, API, streaming decisions | packages, materials, frame, temporal history, culls, LODs |
| per tick | steps, sends load and state, requests captures | draws the state exactly, returns planes |
| never | loads a mesh or draws | creates, moves or reclassifies content; runs a simulation step |

One core serves any number of Python clients and one renderer per sensor group: the attached renderer that announces
the most of the group's outputs. Outputs that renderer does not announce are `needs_renderer` for the group even when
another attached renderer could serve them; the hub never splits a capture across renderers. A second renderer may
serve other groups. Until a renderer is attached for a group, the core answers its `sensor.listen` and captures with
`needs_renderer`.

## Transport

The framing of the [wire protocol](/reference/wire-protocol#transport) on the same port: one TCP connection,
`[u32 big-endian length N][u8 kind][N-1 bytes]`, kind 1 JSON, kind 2 binary. A message with binary frames after it
carries `"blobs": n`. The first request of a connection must be `render.hello`; any other `render.*` request before it
is answered `not_a_renderer`.

The core sends events without `id`: `render.load`, `render.state`, `render.capture`. The renderer sends requests:
`render.hello`, `render.loaded`, `render.result`.

```mermaid
sequenceDiagram
  participant R as Renderer
  participant C as Core
  participant P as Python client
  R->>C: render.hello
  C-->>R: render.load (first set, sent while handling hello)
  C-->>R: result (class/kind tables, same load set)
  R->>C: render.loaded
  P->>C: world.tick
  C-->>R: render.state (+ ATRK blob)
  C-->>R: render.capture
  R->>C: render.result (+ planes)
  C-->>P: sensor events
  C-->>P: world.tick result
```

## `render.hello`

The renderer's first request; it registers the client and asks for the static tables.

| Param | Type | Default | Meaning |
|---|---|---|---|
| `protocol` | string | — | if given, must be `valdrada.render/0`, else `bad_protocol` |
| `renderer` | string | `"unknown"` | client name, used in logs and for the `ground_classes` default |
| `version` | string | — | the client's own version, echoed in `server.info` |
| `outputs` | string[] | `["rgb"]` | subset of `rgb`, `semantic`, `instance`, `depth`, `labels`; the Unreal client also serves `albedo` and `normal` |
| `max_size` | `[w, h]` | — | largest capture the client accepts; a declaration, not enforced |
| `tier` | string | `"high"` | `low`, `medium`, `high` or `cinematic`; an unknown name uses the low preset |
| `amodal` | boolean | — | whether the client can measure amodal boxes; a declaration |
| `ground_classes` | string or boolean | — | `"core"`/`true`: the core fills unlabelled ground; `"renderer"`/`false`: it does not; see [Ground classes](#ground-classes) |
| `load_cameras` | boolean | `false` | `true`: every `render.load` also carries `cameras` (below); a tile renderer rings its tiles round them |

The answer is the static world plus the first load set:

| Field | Type | Meaning |
|---|---|---|
| `protocol` | string | `"valdrada.render/0"` |
| `api_version` | string | the core's API version |
| `geo_origin` | `{lat, lon}` | the project origin |
| `frame`, `timestamp` | integer, number | the current API frame and simulation time |
| `classes` | array | the segmentation table: `{id, name, rgb, isthing}`; see [Semantic classes](/reference/semantic-classes) |
| `vehicle_kinds` | array | per kind index: `{kind, size, wheelbase, hubs, articulated, palette, base}` |
| `walker_variants` | array | the crowd's variants: `{index, body, id, age, build}` |
| `train_kinds` | string[] | `["r62a", "m7a", "m8"]` |
| `env` | object | `{time_of_day, night, rain, clock}` |
| `view` | object | `{pos, quat, fov_y_deg, aspect}`; the core's view camera in the renderer frame |
| `load` | object | the first `render.load` set |
| `formats` | object | output name → plane format: `rgb: rgba8`, `semantic: class_u8`, `instance: instance_rgba8`, `depth: depth_f32`, `labels: labels` |

`vehicle_kinds[k]`: `kind` is the prototype key, `size` the `[width, height, length]` in metres, `wheelbase` and `hubs`
the wheel geometry (`{id, p: [x, y, z], r}` in the model frame; ids 1–4 are FL FR RL RR, 5–6 a bus's rear axle),
`articulated` `{pivot, tow}` or `null`, `palette` the paint family and `base` the kind it repaints. The frame block's
`kind` field indexes this array.

While handling the hello the hub computes the first load set and sends `render.load`; the hello answer follows and
repeats that set in its `load` field. The first `render.state` follows on the next immediate. A second hello on the same
connection replaces the client's state, including its known-actor set.

## `render.load`

The streaming manager's set, sent whenever it changes, before that step's state. Each renderer has its own manager at
the tier its hello asked for.

| Field | Type | Meaning |
|---|---|---|
| `event` | string | `"render.load"` |
| `frame` | integer | the API frame when the set changed |
| `seq` | integer | the load's sequence number; echoed by `render.loaded` |
| `centre` | `[x, y, z]` | the first camera's position in the renderer frame |
| `tier` | string | the tier this manager runs at |
| `cells` | string[] | baked 128 m cells, keyed `"<cx>_<cz>"` |
| `cells_missing` | string[] | grid cells the lane has not baked |
| `chunks` | string[] | resident LOD chunks, keyed `L<n>_<i>_<j>` |
| `fading` | array | `[key, alpha, mode]` for chunks leaving or entering |
| `landmarks` | string[] | landmark packages in the set |
| `cameras` | `[x, z][]` | only for a hello with `load_cameras: true`: the view, the spectator when it is elsewhere and every listening camera, metres in the renderer frame. A new set is sent when one crosses a 64 m cell, so a renderer can ring tiles round them |

`tiles` appears in `docs-vitepress/specs/render-protocol.md` as the page streamer's near ring, but the headless hub
(`core/api/render.mjs`) does not send it: its set is cells, chunks, landmarks. A client must treat the field as absent.
A tile renderer asks for `cameras` instead (hello `load_cameras`) and applies the core's ring itself (tile within
1,000 m + 0.7 tile, kept to 1,320 m + 0.7 tile, `core/world/streamer.mjs`); a renderer that does not ask gets exactly the
messages above.

`render.loaded` is the renderer's answer:

| Param | Type | Default | Meaning |
|---|---|---|---|
| `frame` | integer | — | echo the load's frame; the hub's idle check compares it |
| `seq` | integer | — | echo `render.load.seq`; an answer with another sequence is acknowledged `{ok: true, stale: true}` and ignored |
| `pending` | number | `0` | packages still in flight; a non-finite value counts as 0 |
| `resident` | object | `null` | bookkeeping, e.g. `{cells: 49, chunks: 212}`; the Omniverse client in `--stream` mode sends `{tiles, levels, cells, chunks, levels_pending, cells_pending, compiling, far, night, buildings, uids}` (near tiles in, far tiles in, tiles in their night variant, buildings and semantic-table cost of the resident tiles); the core only stores it |

Result: `{ok: true}` or `{ok: true, stale: true}`. A missing `frame` leaves the hub's loaded frame unchanged, so
`world.wait_until_loaded` does not see the set as in. A missing `pending` counts as 0.

`world.wait_until_loaded` requires every attached renderer's `loadedFrame >= loadFrame` and `pending === 0`.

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

`env.time_of_day` is `day`, `golden`, `dusk` or `night`; `env.night` is the shader's night factor (lamps on above
0.35); `env.rain` is 0–1 from `world.set_weather`; `env.clock` is the shared shader and closed-form clock
(`world/materials.js` `ENV.time`). `env.clock` drives the boats, fountains and water, which the renderer evaluates itself.

The blob is one frame block of [Actor tracks](/reference/actor-tracks): four `u16` counts then the records.

| Count | Records |
|---|---|
| vehicle count V | V × 52-byte vehicle records |
| walker count P | P × 44-byte walker records |
| signal count S | S state bytes, padded to a multiple of 4 |
| train car count C | C × 72-byte train records |

The poses are the **post-step** poses even though `frame` and `timestamp` name the counter before the increment: the
core sends the state from the step's post hook. The region is 300 m round the view and every listening camera
(`VALDRADA_RENDER_RADIUS`); API actors keep their API ids, the recorder's own ids start at 1,000,000.

`actors.add` carries static fields only, once per actor this renderer has not seen:

| `type` | Fields |
|---|---|
| `vehicle` | `id, type, kind, seed, color, col, metal, grime, rough, f0, f1`, and `api: true` for an API actor |
| `parked` | `id, type, kind, kind_index, x, y, z, q, seed, col, metal, grime, rough` |
| `walker` | `id, type, variant, outfit, bagTone, umbTone, color, col, speed, phase0, f0, f1`, and `api: true` for an API actor |
| `train` | `id, type, key, service, run, car, kind, num, dest, f0, f1` |

`f0`/`f1` are a take's first and last frames; in a live session both are 0 and the add/remove stream is authoritative.
A parked vehicle never appears in the frame block; its pose is in the add record. A removed actor is deleted from the
core's static records, so a re-entering actor arrives as a fresh add.

## `render.capture`

Sent when listening sensors are due. Sensors that share a parent, relative transform, horizontal fov and image size form
one group and one render. The primary group goes first.

| Field | Type | Meaning |
|---|---|---|
| `event` | string | `"render.capture"` |
| `frame` | integer | the tick's frame **after** the increment |
| `timestamp` | number | simulation time after the step |
| `capture` | integer | capture id, unique per core process; the result echoes it |
| `primary` | boolean | the group contains the primary sensor |
| `sensors` | integer[] | the group's sensor ids |
| `outputs` | string[] | what to return, in blob order; the union of the group's outputs filtered to the renderer's |
| `width`, `height` | integer | image size |
| `fov` | number | horizontal field of view, degrees |
| `transform` | transform | the group's pose in the API frame, attachments composed |
| `camera` | object | `{pos, quat, fov_y_deg, aspect, near, far}` in the renderer frame |
| `amodal` | integer | max requested amodal count over the group |
| `min_pixels` | integer | smallest labelled area over the group |
| `exposure` | object | `{mode, compensation}` from the group's RGB camera; `mode` is `auto` or `manual` |
| `mode`, `spp` | string, integer | only for a path-traced RGB camera: `"pathtrace"` and samples per pixel |

`camera.fov_y_deg` is derived from `fov` at the image's aspect; `near` and `far` are the core lens's. The primary
sensor is the first listening RGB camera, else the first listening camera, else the first RGB camera. Its RGB is the
tick's own frame; any other pose is a camera switch. When no sensor is primary, the core's `view` falls back to the
spectator.

When the ground fill is active and the group asked for `semantic`, the core appends `depth` to `outputs` and later drops
that plane from the result unless the group asked for it.

## `render.result`

The renderer's answer to one capture: one request with the planes as blobs in `outputs` order, labels excluded.

| Param | Type | Default | Meaning |
|---|---|---|---|
| `capture` | integer | — | the capture id |
| `frame` | integer | — | the tick's frame |
| `width`, `height` | integer | — | image size |
| `outputs` | string[] | the capture's | the outputs actually returned, in blob order |
| `labels` | object | `null` | labels for `instance`/`labels` |
| `depth_max` | number | `null` | metres for pixels with no geometry |
| `timing` | object | `null` | free-form per-pass milliseconds |
| `error` | object | — | `{code, message}` instead of planes |

| Output | Blob | Layout |
|---|---|---|
| `rgb` | `rgba8` | `width * height * 4` bytes, rows top to bottom |
| `semantic` | `class_u8` | one class id per pixel |
| `instance` | `instance_rgba8` | `code = r + g*256 + b*65536`; id = `code * 5029001 mod 2^24`; 0 for background and stuff |
| `depth` | `depth_f32` | float32 little-endian per pixel, metres along the view axis |
| `labels` | none | `labels` in params |
| `albedo`, `normal` | `rgba8` | served by the Unreal client only, as guides for an external denoiser; `normal` is `0.5 + 0.5 n` per channel |

A renderer that cannot serve an output answers `{"error": {"code": "unsupported_output"}}` for that capture; the core
reports `needs_renderer` to the API for the sensors that needed it. A group the chosen renderer serves in part still
returns the outputs it serves: the core's capture result names the rest in `unserved`, delivers the served sensors, and
records one failure entry per unserved sensor (see Errors). An output another attached renderer announces but the
chosen renderer does not is still `unserved`. An unknown or already-finished capture id is answered
`{ok: false, reason: "no such capture"}` and ignored.

`labels` = `{camera, instances, classes}`:

| Field | Meaning |
|---|---|
| `camera` | `{K, fov_y_deg, aspect, near, far, lonlat, pos, quat, yaw, pitch, roll}` |
| `instances` | one row per object: `{id, class_id, class, key, bbox, area, truncated, pose}`; with `amodal > 0` also `amodal_bbox`, `amodal_area`, `occlusion` |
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

The fill is disabled for every renderer by `VALDRADA_GROUND_CLASSES=0`. It also requires the renderer to announce `depth`
in its hello. It writes only pixels whose class is 0; any class the renderer returned survives. It reconstructs the world
point from `depth`, `camera.pos`, `camera.quat`, `camera.fov_y_deg`, `camera.aspect` and `depth_max`, and accepts a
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

The core free-runs on real time and sends `render.state` at its own rate; sensors fire on their own `sensor_tick` clock.
A renderer draws the latest state; each capture carries the frame it was taken at.

## Errors

| Code | When | Seen by |
|---|---|---|
| `bad_protocol` | hello names another `valdrada.render/<n>` | the renderer's request |
| `not_a_renderer` | a render request before hello | the renderer's request |
| `unknown_method` | a `render.*` method the hub does not know | the renderer's request |
| `unsupported_output` | `render.result` carries an error for an output | the API capture as `needs_renderer` |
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
unless `world.tick(raise_on_sensor_error=True)` asks for every failure. `last_tick` keeps the whole answer. A renderer
that serves every output records no such entry. In asynchronous mode there is no `tick()`: the core logs every failure
and retries the sensor after its `sensor_tick` or 1 s.

## Versions

Fields are added, never repurposed. A breaking change bumps `valdrada.render/<n>`, and the hello names the version both
sides speak. This page documents `valdrada.render/0`.

## Implementation map

| Part | Code |
|---|---|
| hub: hello, load, state, capture, result, ground fill | `core/api/render.mjs` |
| socket framing and blob assembly | `core/api/server.mjs` |
| sensor due, grouping, labels to API form | `sim/api/bridge.js` |
| frame-block writer | `core/tracks/format.mjs` (`frameBlock`) |
| records, static actor fields | `core/tracks/recorder.mjs` |
| load sets | `core/streaming/stream.mjs` |
| Omniverse client | `tools/usd/omniverse/valdrada_omni/`; see [Omniverse client modules](/reference/omniverse-client) |

## Related

- [Actor track format](/reference/actor-tracks) — the state blob, byte by byte.
- [Semantic classes](/reference/semantic-classes), [Instance codes](/reference/instance-codes).
- [How to choose where ground classes come from](/how-to/choose-ground-class-source).
- [Explanation: rendering clients](/explanation/rendering-clients), [Omniverse design](/explanation/omniverse-design).
