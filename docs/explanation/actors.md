---
title: Actors
kind: explanation
---

# Actors

An actor is a vehicle, walker, train car, parked car or signal that the core simulates and the renderer draws. The core
keeps each actor's id, kind and pose; every tick `core/api/render.mjs` packs the moving ones into a fixed-size binary
frame block and sends it to the renderer as `render.state`. Static facts (kind, paint, outfit) go once, in the
`actors.add` list of the same message.

```mermaid
sequenceDiagram
  participant S as Python script
  participant B as sim/api/bridge.js
  participant M as sim/sim traffic.js and peds.js
  participant H as core/api/render.mjs
  participant K as Omniverse kit_host.py
  S->>B: world.spawn_actor(blueprint, transform)
  B->>M: add a car or walker to its pool
  B-->>S: actor with id 100, 101, ...
  loop every tick
    M->>M: move cars and walkers
    H->>M: read poses within 300 m of each camera
    H->>K: render.state (actors.add, actors.remove, frame block)
    K->>K: VehiclePool and WalkerPool write prim poses
  end
```

## Kinds of actor

| Actor | Created by | Id | Sent to the renderer as | Script can control it |
|---|---|---|---|---|
| Ambient vehicle | `traffic.js` fills the loaded streets up to a target count | from 1,000,000 (render hub) | 52-byte vehicle record every tick | no |
| API vehicle | `world.spawn_actor('vehicle.*', ...)` | from 100 (`nextId` in `bridge.js`) | the same record | yes: autopilot, manual control, transform |
| Ambient walker | `peds.js` on the sidewalk graph | from 1,000,000 | 44-byte walker record every tick | no |
| API walker | `world.spawn_actor('walker.*', ...)` | from 100 | the same record | yes: `WalkerControl`, `WalkerAIController` |
| Parked car | `parked` records of the loaded tiles | from 1,000,000 | one `actors.add` entry, within 350 m of a camera; never in the frame block | no |
| Signal | signalised junctions of the loaded tiles | from 1,000,000 | one state byte per junction in the frame block | no |
| Train car | timetable runs in `sim/sim/trains.js` | from 1,000,000 | 72-byte record, within 600 m of a camera | no |

An ambient actor appears in labels with `actor_id: 0`: its instance id and class are valid, but there is no API object to
call. A recorded take numbers its own actors from 1 (`TrackRecorder.nextId` in `core/tracks/recorder.mjs`); the id ranges
let `render.mjs` tell an API actor from its own population (`id < 1000000` means API). Spawning fails with `pool_full`
when a vehicle kind's pool or the walker pool has no free slot; each vehicle kind has a fixed size (`cap` in `sim/sim/fleet24.js`,
for example 120 for `taxi2`, 30 for `taxi`).

![A yellow taxi seen from behind on a city street, with walkers on the sidewalks](/img/exB/actors-taxi.jpg)

*Omniverse showcase run 2026-12-05 (`renderer/tests/acceptance/showcase.py`, view 5): 9 m behind a spawned `vehicle.taxi2` on
autopilot. The API taxi and the ambient cars use the same record.*

## Vehicle record (52 bytes)

| Offset | Field | Type | How the core computes it |
|---|---|---|---|
| 0 | id | u32 | |
| 4 | x, y, z | 3 x f32 | metres, tile frame (x east, y up, z south) |
| 16 | quaternion x, y, z, w | 4 x f32 | body orientation |
| 32 | speed | f32 | m/s |
| 36 | wheel spin | f32 | distance travelled divided by the hub radius, wrapped |
| 40 | steering angle | f32 | from yaw rate and wheelbase |
| 44 | bend | f32 | angle of the rear body about an articulated bus's turntable |
| 48 | lamps | u8 | headlamps and tail lamps on when night > 0.35; brake; left and right blinker; siren (police, ambulance and fire kinds, for a seeded 18 % of them) |
| 49 | flags | u8 | bit 0: the car is in a kerbside parking stop (`_parkT > 0`); bit 1: bus (`bus` or an `mta*` kind) |
| 50 | kind | u16 | index into the hello's vehicle kinds |

The lamp byte says which lamps are on, not the blink phase; the renderer flashes blinkers and sirens itself. Paint is a
function of the actor's seed and kind palette; a parked car's seed is its world position, so a parking space has the same
colour on every run. `VehiclePool` in `valdrada_omni/pools.py` creates a prim per active id and writes pose, wheels,
lamps and paint from each frame block.

Motion is kinematic. An ambient vehicle follows the lane graph with a car-following model, chooses turns at junctions,
obeys [the signal cycle](/explanation/conversion/traffic-signals) and yields to pedestrians. A scripted vehicle starts
manual and still; `set_autopilot(True)` snaps it to the nearest lane and hands it to the same model, optionally with a
route. Manual control sets throttle, steer and brake on a kinematic body. A vehicle spawned with `role_name='hero'` or
`physics='arcade'` gets a `CarBody` (`sim/game/control.js`, attached in `sim/api/bridge.js`): arcade car dynamics with
collisions against kerbs, buildings, furniture and cars. No other vehicle has tyre forces or collisions.

The vehicle class in labels comes from the kind name (`classify_vehicle` in `pools.py`, the same rule as `vehClass` in
`bridge.js`): `bus` and `minibus` are `bus`; names matching `sprinter`, `ambulance`, `vwvan`, `van`, `truck`, `firetruck`,
`carlacola` or `cybertruck` are `truck`; everything else, including the MTA bus kinds `mtaxd60` and `mtalfsa`, is `car`.

## Walker record (44 bytes)

| Offset | Field | Type | Meaning |
|---|---|---|---|
| 0 | id | u32 | |
| 4 | x, y, z | 3 x f32 | metres, tile frame |
| 16 | yaw | f32 | |
| 20 | speed | f32 | m/s, measured from the last position |
| 24 | phase | f32 | gait cycle fraction, 0 to 1 |
| 28 | hz | f32 | walk cycles per second |
| 32 | sxz, sy | 2 x f32 | body scale |
| 40 | amp | u8 | gait amplitude, 0 to 255 |
| 41 | pose | u8 | seated pose id, 0 when walking |
| 42 | pace | u16 | walk-rate factor times 10,000 |

The core holds no skeleton. `core/sim/rig.mjs` keeps what a renderer needs to animate a walker: the phase is
`t * rate + offset` radians with `rate = 4.4 * speed * pace`, which is one cycle per 1.43 m walked at pace 1. A walker
slowed behind another has `pace < 1`; when pace changes, the offset shifts so the phase does not jump.

The Omniverse renderer uses `phase` only to seed a clock per pool slot (`WalkerPool` in `valdrada_omni/walker_pool.py`).
Each state advances that clock by `dt * clip.fps * rate * pace` for a walk clip (an idle clip omits `pace`), with
`rate = clamp(v / (clip.speed * gait), 0.5, 2.3)` from the clip's own stride, and samples the clip at
`(clock % frames) / frames`. Using the core's phase directly made the feet slide.

![The record phase seeds a per-slot clip clock in the Omniverse renderer](/diagrams/exB-walker-clock.svg)

*The core's cycle is fixed to the ground (one per 1.43 m); the renderer's clip clock runs at the clip's own stride.*

![Walkers approaching on a sidewalk at pedestrian height](/img/exB/actors-sidewalk.jpg)

*Omniverse showcase run 2026-12-05 (view 2): four API walkers and the ambient crowd, 1.65 m above the west sidewalk.*

An API walker adds static fields to `actors.add`: `variant`, outfit mask, bag and umbrella tones, outerwear colour, speed
and `phase0`. It can be driven with a direction and speed (`WalkerControl`) or by a `WalkerAIController` that walks the
loaded sidewalk graph with crossing links. A walker driven off the footway is reported to the traffic model
(`traffic._crossers`), which stops cars for it.

## Walker bodies and licences

`render.hello` lists 86 walker variants: the 37 CARLA-converted outfits first, then the 49 Rocketbox bodies. CARLA bodies
carry Epic MetaHuman terms that forbid building datasets from them, so `WalkerPool` never draws one. It maps a CARLA
variant to a gender and age bucket in the Rocketbox manifest (`manifest.substitutions`) and takes a body from that
bucket; an empty bucket falls back to a modulo over the 49 bodies. The procedural walker blueprint maps its variant
uniformly over all 49 bodies, so no draw uses the substitution. Only 100STYLE clips are exported; child clips map to the
neutral walk and idle pair. Licences: Rocketbox bodies MIT, clips CC BY 4.0
([Licensing and data](/reference/licensing-and-data)). `serve.mjs --pedestrians procedural` removes the photoreal bank
from the simulation as well.

## Trains and signals

Train cars are timetable runs on the simulation clock (`sim/sim/trains.js`), phased per take. A 72-byte record holds the
car's body pose, two truck poses, wheel roll, door opening, speed, lamps, kind (`r62a`, `m7a`, `m8`), flags, door side,
car number and destination. Signals are one state byte per junction ([Traffic signals](/explanation/conversion/traffic-signals)).

## The frame block

```mermaid
flowchart LR
  subgraph FB["frame block, little-endian, also the blob of render.state"]
    C["counts<br/>4 x u16: V, P, S, C"] --> V["V x 52 bytes<br/>vehicles"]
    V --> P["P x 44 bytes<br/>walkers"]
    P --> SG["S bytes, padded to 4<br/>signals"]
    SG --> TR["C x 72 bytes<br/>train cars"]
  end
  FB --> LIVE["live: render.state to the renderer"]
  FB --> TAKE["take file: ATRK header + one block per frame"]
```

A take (`core/tracks/format.mjs`, `ATRK` v1) is a JSON header (seed, step, cameras per frame, vehicle kinds, signal list,
parked cars, per-actor static records with first and last frame `f0`, `f1`) followed by an offset table and one frame block
per frame. The live stream and the recorder use the same `frameBlock()` function. Counts are u16, so a block holds at
most 65,535 of each record type. Field layout and offsets: [Actor tracks](/reference/actor-tracks).

Coordinates in the block are the tile frame (x east, y up, z south). The API uses x east, y north, z up; the conversion is
in `bridge.js` and, on the renderer side, `api_to_tile` / `tile_to_api` in `valdrada_omni/actors.py`.

## What the record does not carry

The block carries identity, kind and pose. Pixel boxes and occlusion ratios come from the renderer's instance pass, so
they depend on the renderer. A renderer that cannot serve the instance output returns an error for that sensor group.
A label under the camera's `min_pixels` is left out. A fully hidden actor still exists in the core's tables but has
no label because no pixel shows it. Class rules and label fields: [Ground truth](/explanation/ground-truth),
[Instance codes](/reference/instance-codes).

## Related

- [Actor tracks](/reference/actor-tracks): byte layout of the records.
- [The Python API actors reference](/reference/python-api/actors): spawn and control calls.
- [How to spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle), [How to control walkers](/how-to/control-walkers).
