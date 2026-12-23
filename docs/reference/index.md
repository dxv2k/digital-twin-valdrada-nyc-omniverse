---
title: Reference
kind: reference
---

# Reference

The lookup pages: names, types, defaults, units, file formats and message fields, checked against the code on this branch.
For procedures see [How-to guides](/how-to/); for how the machinery fits together see [Explanation](/explanation/).

```mermaid
flowchart LR
  S["your script<br/>PythonAPI/spatialtwin"] -- "API 0.1.0, TCP 2000" --> C["core<br/>core/serve.mjs"]
  R["Omniverse renderer<br/>renderer/valdrada_omni"] -- "valdrada.render/0, TCP 2000" --> C
  T["data/tiles, data/models"] --> C
  U["out/usd export"] --> R
```

The core answers the API and simulates the city; the renderer draws what the core sends and returns the pixels; your
script talks only to the core.

## Conventions used across this section

| Convention | Value |
|---|---|
| World frame | ENU metres from the project origin 40.7831 N, 73.9712 W: x east, y north, z up |
| Rotation | `Rotation(pitch, yaw, roll)` in degrees; yaw is counter-clockwise from east, pitch is nose-up positive, roll is right-side-down positive |
| Body frame | Actor and sensor offsets: x forward, y left, z up. A child's x and y offset is rotated by its parent's yaw and its z offset is added to the parent's z; its yaw adds to the parent's, while pitch and roll are used as given (`compose()` in `sim/api/bridge.js`) |
| Camera frame | A camera looks along its +x; image right is its −y, image down is its −z |
| Renderer frame | The render protocol and the USD stage use x east, y up, z south (north is −z); `sim/api/bridge.js` converts with `fromThree` / `toThree` |
| Length | metres (m) |
| Speed | metres per second (m/s); `Waypoint.speed_limit` is km/h (`roadmap.mjs` multiplies the edge speed by 3.6) |
| Time | seconds (s); tick and renderer timings in milliseconds (ms); `frame` is an integer counter, `timestamp` is simulated seconds |
| Angle | degrees unless a field name ends in `_rad`; take headings and quaternions are radians |
| Pixels | `[x, y, w, h]`, top-left origin, integer pixels |
| Image rows | Top to bottom, in Python and on the wire (`rgba8`, `class_u8`, `instance_rgba8`, `depth_f32`) |
| Types | `Optional[T]` means `T` or `None`; `List[T]` and `dict` are Python built-ins; a JSON result is written with its keys |
| Table columns | Data fields use Name \| Type \| Default \| Meaning; callables use Name \| Signature \| Returns \| Meaning, or Call \| What it does when the signature and the return type sit in the first cell. The default column is `—` when a member has none |
| Defaults | The value used when the argument is omitted; for wire attributes, the server's default when the key is absent |
| Errors | Python raises `SpatialTwinError` with `.code`; see [Errors](/reference/errors) |

## Pages

| Page | Covers |
|---|---|
| [Python API: Client and World](/reference/python-api/client-and-world) | `Client`, `World`, `ActorList`, settings, weather, blueprints, snapshots, ambient traffic, takes |
| [Python API: Actors](/reference/python-api/actors) | `Actor`, `Vehicle`, `Walker`, `WalkerAIController`, `Spectator`, `VehicleControl`, `WalkerControl` |
| [Python API: Sensors](/reference/python-api/sensors) | `Sensor`, camera blueprints and attributes, `SensorData` subclasses, `ObjectLabel` |
| [Python API: Map](/reference/python-api/map) | `Map`, `Waypoint`, `Junction`, `JunctionArm`, `TrafficLightState`, geo conversions |
| [Python API: Utilities](/reference/python-api/utilities) | Geometry classes, camera geometry and dataset writers in `spatialtwin.util`, `spatialtwin.png` |
| [Command lines and environment](/reference/cli-and-env) | Flags and environment variables of the server, headless core, Omniverse tools and container |
| [Errors](/reference/errors) | Python exceptions, API codes, transport and renderer error codes |
| [Wire protocol](/reference/wire-protocol) | Framing, request/response shape, methods, sensor events |
| [Render protocol](/reference/render-protocol) | `render.hello` … `render.result`, planes and formats |
| [Actor track format](/reference/actor-tracks) | ATRK layout: header, frame index, the 52/44/72-byte record blocks and their fields |
| [Semantic classes](/reference/semantic-classes) | The class table: ids, names, colours, thing/stuff, who writes each id |
| [Instance codes](/reference/instance-codes) | 24-bit instance encoding, label ids and decoding |
| [UWB radar](/reference/uwb-radar) | `sensor.radar.uwb`, `static.patient`, the `cir` capture, event and blob layout, `RadarCIR`, `spatialtwin.radar` |
| [USD scene layout](/reference/usd-scene-layout) | Stage hierarchy, prim paths and units of the exported city |
| [Omniverse client modules](/reference/omniverse-client) | Modules, flags and message loop of `valdrada_omni` |
| [Omniverse renderer internals](/reference/omniverse-client-api) | `kit_host.py`'s stage setup, pools, capture loop and checks |
| [API on the core and the renderer](/reference/api-per-backend) | Which calls the core answers itself and which need a renderer |
| [CARLA and Valdrada](/reference/carla-vs-valdrada) | CARLA's classes, methods and attributes beside the `spatialtwin` package |
| [Conversion tables](/reference/conversion-tables) | Each `export/*.py` exporter: inputs, outputs, flags and constants |
| [Measurements](/reference/measurements) | Measured timings and the conditions they were taken under |
| [Licensing and data](/reference/licensing-and-data) | Asset licences and dataset-use restrictions |
| [Glossary](/reference/glossary) | Terms used by the core, the package and the renderer |
