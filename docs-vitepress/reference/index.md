---
title: Reference
kind: reference
---

# Reference

Information-oriented pages: what the code exposes, with names, types, defaults and units. They do not teach a
workflow and do not argue a design; for those, see [Tutorials](/tutorials/) and [Explanation](/explanation/).

## Conventions used across this section

| Convention | Value |
|---|---|
| World frame | ENU metres from the project origin 40.7831 N, 73.9712 W: **x east, y north, z up** |
| Rotation | `Rotation(pitch, yaw, roll)` in degrees; yaw is counter-clockwise from east, pitch is nose-up positive, roll is right-side-down positive |
| Body frame | Actor and sensor offsets: **x forward, y left, z up**; an attached offset turns with the parent's yaw |
| Camera frame | A camera looks along its **+x**; image right is its **−y**, image down is its **−z** |
| Renderer frame | The three.js/page and USD frames are **x east, y up, z south** (north is −z); the Python API converts at its boundary |
| Length | metres (m) |
| Speed | metres per second (m/s); `Waypoint.speed_limit` is km/h |
| Time | seconds (s); tick and renderer timings in milliseconds (ms); `frame` is an integer counter, `timestamp` is simulated seconds |
| Angle | degrees unless a field name ends in `_rad`; take headings and quaternions are radians |
| Pixels | `[x, y, w, h]`, top-left origin, integer pixels |
| Image rows | Top to bottom in Python; the wire protocol specifies its own row order per plane |
| Types | `Optional[T]` means `T` or `None`; `List[T]` and `dict` are Python built-ins; a JSON result is written with its keys |
| Table columns | Data fields use **Name \| Type \| Default \| Meaning**; callables use **Name \| Signature \| Returns \| Meaning**. The default column is `—` when a member has none |
| Defaults | The value used when the argument is omitted; for wire attributes, the server's default when the key is absent |
| Errors | Python raises `SpatialTwinError` with `.code`; see [Errors](/reference/errors) |

## Pages

| Page | Covers |
|---|---|
| [Python API: Client and World](/reference/python-api/client-and-world) | `Client`, `World`, settings, weather, blueprints, snapshots, ambient traffic, takes |
| [Python API: Actors](/reference/python-api/actors) | `Actor`, `Vehicle`, `Walker`, `WalkerAIController`, `Spectator`, controls, `ActorList` |
| [Python API: Sensors](/reference/python-api/sensors) | `Sensor`, camera blueprints and attributes, `SensorData` subclasses, `ObjectLabel` |
| [Python API: Map](/reference/python-api/map) | `Map`, `Waypoint`, `Junction`, `JunctionArm`, `TrafficLightState`, geo conversions |
| [Python API: Utilities](/reference/python-api/utilities) | Geometry classes, `spatialtwin.util`, `spatialtwin.png` |
| [Command lines and environment](/reference/cli-and-env) | Flags and environment variables of the server, headless core, Omniverse tools and container |
| [Errors](/reference/errors) | Python exceptions, API codes, transport and renderer error codes |
| [Wire protocol](/reference/wire-protocol) | Framing, request/response shape, methods, sensor events |
| [Render protocol](/reference/render-protocol) | `render.hello` … `render.result`, planes and formats |
| [Actor track format](/reference/actor-tracks) | Take JSON layout and the fields it carries |
| [Semantic classes](/reference/semantic-classes) | The class table: ids, names, colours, thing/stuff |
| [Instance codes](/reference/instance-codes) | 24-bit instance encoding and decoding |
| [USD scene layout](/reference/usd-scene-layout) | Stage hierarchy, prim paths and units of the exported city |
| [Omniverse client modules](/reference/omniverse-client) | Modules, flags and message loop of `valdrada_omni` |
| [Measurements](/reference/measurements) | Measured timings and the conditions they were taken under |
| [Licensing and data](/reference/licensing-and-data) | Asset licences and dataset-use restrictions |
| [Glossary](/reference/glossary) | Terms used by the simulator and its renderers |
