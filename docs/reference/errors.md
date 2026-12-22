---
title: Errors
kind: reference
---

# Errors

A failed request is answered with its `id` and an `error` object: a stable machine-readable `code` and a free-form `message`. The core produces the API codes in `core/api/server.mjs`, `core/api/session.mjs`, `core/api/buildings.mjs`, `core/api/roadmap.mjs` and `sim/api/bridge.js`; `core/api/render.mjs` produces the render-protocol codes; the Python package raises one exception class per transport or local failure.

```mermaid
flowchart TD
  Q["request frame: id, method, params"] --> J{"JSON parses?"}
  J -- "no" --> B["bad_json, with the id when readable"]
  J -- "yes" --> M{"string method?"}
  M -- "no" --> BR["bad_request"]
  M -- "yes" --> SP{"server.status or server.ping?"}
  SP -- "yes" --> A["answered at once, even while loading"]
  SP -- "no" --> Q2["queued until the world is ready"]
  Q2 --> S{"session.mjs routes"}
  S -- "render.*" --> HUB["render hub: unknown_method, not_a_renderer, ..."]
  S -- "map.get_buildings, map.get_road_segments" --> BM["bad_request, no_building_metadata"]
  S -- "sensor.listen, no renderer" --> NR["needs_renderer"]
  S -- "anything else" --> H["bridge.js handler: unknown_method, no_such_actor, ... or result"]
```

## Python exceptions

| Exception | Where | Carries | Meaning |
|---|---|---|---|
| `spatialtwin.SpatialTwinError` | Any API call; `Client.wait_for_renderer` on timeout (code `needs_renderer`) | `.code: str`, `.message: str`; `str(e)` is `"<code>: <message>"` | An error reported by the simulator. A `needs_renderer` error from a connection gets help text appended to `.message`: with no renderer attached, the block that says to start one (`run_omniverse.py --attach --port N`); with a renderer attached that lacks the output, `What the attached renderer serves: client.get_renderer_info().outputs.` |
| `spatialtwin.ConnectionClosed` | Transport | Subclass of `SpatialTwinError`; code `connection_closed` | The TCP connection died or was closed; pending calls receive it |
| `ConnectionError` | `Client(...)` | The last `OSError` as `__cause__` | No server answered on the host and port within the constructor timeout |
| `TimeoutError` | Any call, `Client.wait_until_ready` | — | No answer within the call's timeout (`"<method>: no answer from the simulator within N s"`), or the readiness deadline passed |
| `KeyError` | `BlueprintLibrary.find` | — | No blueprint with that id: `"no blueprint '<id>'"` |
| `ImportError` | numpy-backed methods | — | numpy is not installed: `"<method> needs numpy (pip install numpy)"`. `draw_boxes_rgb` imports numpy first, so it raises Python's own `ModuleNotFoundError: No module named 'numpy'` |
| `ValueError` | Transport request encoder; `spatialtwin.png.encode_png` | — | A non-finite float in a request, named in the message: `"map.get_surface: params.location.x is not a finite float (nan); NaN and Infinity cannot be sent"`. Nothing is sent and the call does not wait. Also an unsupported channel count or data length in `encode_png` |

`ValdradaError` and `BoundlessError` are aliases of `SpatialTwinError`, the former class names kept for older scripts.

## Error frame on the wire

A failed request is answered with the request's `id` and:

```json
{"id": 8, "error": {"code": "unknown_blueprint", "message": "unknown blueprint vehicle.tank"}}
```

The server does not close the connection for an API error. A frame length below 1 or above 1 GB destroys the socket instead of producing an error frame. Malformed JSON gets `bad_json`: the core echoes the request's `id` when the frame still contains a readable integer `id` (a non-standard `NaN`/`Infinity` token makes the frame unparseable but leaves the id legible), so the client gets the error instead of waiting for its timeout. The Python API refuses non-finite floats before sending, so its own calls never reach this path.

## API error codes

These are produced in `sim/api/bridge.js` (run by `core/api/session.mjs`), by `core/api/server.mjs`, by `core/api/session.mjs` itself (`needs_renderer`) and by `core/api/buildings.mjs` and `core/api/roadmap.mjs`.

| Code | Raised when |
|---|---|
| `bad_request` | The request has no string `method`; also an unknown key or a value of the wrong type in the parameters of `map.get_buildings` or `map.get_road_segments` |
| `bad_json` | The JSON frame cannot be parsed |
| `unknown_method` | No handler for the method name; also used by the render hub for an unknown `render.*` method |
| `unknown_blueprint` | A spawn names an unknown vehicle, walker, sensor or controller blueprint, or `world.spawn_actor` gets an unknown prefix |
| `bad_attribute` | A spawn gives `sensor.radar.uwb` a `frequency`, `bandwidth` or `spacing` ≤ 0 or an unknown `pattern`, or gives `static.patient` a `breath_hz`, `heart_hz` or `rcs` ≤ 0 or a negative `breath_mm` or `heart_mm`, or gives either a non-finite value ([UWB radar](/reference/uwb-radar)) |
| `no_such_actor` | The actor id is not in the API actor table |
| `wrong_actor_type` | The method needs a specific kind: `vehicle.apply_control`, `get_control`, `set_autopilot` and `get_obstacle_ahead` on a non-vehicle, `walker.apply_control` on a non-walker, `walker_ai.*` on a non-controller, `spectator.follow` or `start_take` on something that is not a vehicle or walker |
| `no_traffic` | A vehicle is spawned while the traffic simulation is not running |
| `no_walkers` | A walker is spawned while the pedestrian simulation is not running |
| `pool_full` | The vehicle kind's instance capacity is exhausted, or the walker pool has no free slot |
| `off_road` | `set_autopilot(True)` on a vehicle more than 12 m from a lane it may drive |
| `autopilot` | `apply_control` or `set_target_velocity` on a vehicle whose autopilot is enabled |
| `not_synchronous` | `world.tick()` while the world is in asynchronous mode |
| `no_take` | `stop_take()` with no recording in progress |
| `no_route` | `map.plan_walk_route` or `walker_ai.go_to_location` found no path over the loaded sidewalk graph |
| `no_such_waypoint` | `map.waypoint_next` names a waypoint whose road is not loaded |
| `no_building_metadata` | `map.get_buildings` needs building metadata that is not installed: the sidecar `index.json` is missing, or the shard of a named tile (or the tile holding `center` or `contains`) is |
| `bad_weather` | `set_weather` with a `time_of_day` other than `day`, `golden`, `dusk`, `night` |
| `needs_renderer` | A sensor needs pixels no attached renderer serves. `sensor.listen()` raises it when no renderer is attached; with a renderer attached that lacks an output, `world.tick()` raises it instead ([Sensor capture failures](#sensor-capture-failures)) |
| `connection_closed` | The client marks pending calls with this code when the reader thread ends |
| `internal` | Any unexpected exception; the message is the exception text |

## Renderer error codes

These belong to the core-to-renderer protocol (`core/api/render.mjs`, [Render protocol](/reference/render-protocol)). A renderer's `render.result` error is passed back through the core; `unsupported_output` becomes `needs_renderer` for the Python client.

| Code | Raised when |
|---|---|
| `needs_renderer` | No attached renderer serves any of the group's outputs, or the renderer chosen for the group does not announce one of them |
| `unsupported_output` | A renderer cannot serve one requested output in a capture |
| `bad_request` | The renderer rejects the capture as malformed. Omniverse answers this for a missing camera block, a `pos`/`quat` that is not 3 or 4 finite numbers, a zero-length quaternion, a `fov_y_deg` outside `(0, 180)`, a non-positive `aspect`, or `near`/`far` that is not `0 < near < far` (`capture.py` `parse_camera`). Omniverse also answers it for an `rgb` request on a tiled capture (a side above 4096). The core always fills a valid camera, so a Python sensor does not reach this code |
| `not_a_renderer` | A `render.*` request other than `render.hello` arrives on a connection that has not said hello |
| `bad_protocol` | `render.hello` names a protocol other than the core's `valdrada.render/0` |
| `renderer_timeout` | No `render.result` arrived within `VALDRADA_CAPTURE_TIMEOUT_MS` (default 180 s), plus `spp × 1000` ms for a path-trace capture |
| `renderer_exiting` | A renderer answered an outstanding capture while shutting down (`link.py` `cancel_pending()`); the core passes it through |
| `renderer_gone` | The renderer disconnected while a capture was pending, or between two sensor groups of one tick: every group the tick had not yet sent reports `renderer_gone` too (`core/api/render.mjs` `bye()` for pending captures, `sim/api/bridge.js` for the groups not yet sent) |
| `unknown_method` | Unknown `render.*` method |
| `internal` | Unexpected failure while handling a renderer message |

## Sensor capture failures

The core records one entry per affected sensor in `last_tick["timing"]["sensors"]`, and `World.tick()` raises `SpatialTwinError` by default only for `needs_renderer` on a sensor this client listens to. `needs_renderer` means the renderer chosen for the group does not announce the sensor's outputs; another attached renderer serving them does not help. The exception names the sensor, its missing outputs and the chosen renderer's outputs. Transient failures — `renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal` — do not raise by default: they stay in `last_tick["timing"]["sensors"]` and the core logs one warning per failure per 5 s. `World.tick(raise_on_sensor_error=True)` raises every one of them.

```mermaid
sequenceDiagram
  participant S as your script
  participant C as core sim/api/bridge.js
  participant R as renderer
  S->>C: world.tick()
  C->>R: render.capture(frame, outputs, camera)
  R-->>C: render.result with planes, or error
  C-->>S: frame, timing.sensors
  Note over S: needs_renderer raises, other codes stay in last_tick
```

The sensors the renderer did serve in that tick have already delivered when an exception is raised, so a mixed group is not lost. `last_tick["timing"]["sensors"]` carries one entry per failed sensor alongside the normal group timings:

| Key | Meaning |
|---|---|
| `sensors` | `[id]`, the failed sensor |
| `type_id` | its blueprint id |
| `error` | `needs_renderer`, `renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal` or the renderer's code |
| `outputs` | the outputs it needed and did not get |
| `renderer` | the renderer chosen for the group, or `null` when none serves any of it |
| `available` | what that renderer serves (`[]` when none is attached) |
| `message` | the human-readable reason |

A sensor that fails delivers no event for that frame. Stop or destroy it (`sensor.stop()`, `sensor.destroy()`) to keep ticking without it. In asynchronous mode there is no `tick()` to raise: the core logs every failure once per 5 s and the sensor retries after `max(sensor_tick, 1)` seconds (a `sensor_tick` of 0.2 waits 1 s), so it starts delivering again once a renderer that serves it attaches. `sensor.listen()` itself fails with `needs_renderer` when the core has no renderer at all; a core that loses its only renderer reports `needs_renderer` for every listening sensor on the next tick, RGB-only cameras included.

## Related

- [Wire protocol](/reference/wire-protocol) for request and response shape.
- [Render protocol](/reference/render-protocol) for `render.result` and its fields.
- [Python API: Sensors](/reference/python-api/sensors) for what a delivered event contains.
