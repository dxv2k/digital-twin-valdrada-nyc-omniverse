---
title: Actors
kind: explanation
---

# Actors

Every tick the core packs the pose of each vehicle, walker and train car into a fixed-size binary record
(`core/tracks/format.mjs`) and sends it to the Omniverse renderer as the blob of a `render.state` message. The renderer
(`renderer/valdrada_omni/`) decodes the records and writes them onto pooled USD prims. This page lists the
fields of each record, what the core computes before it writes them, and what each pool does with them.

```mermaid
flowchart LR
  W["core simulation<br/>traffic.js · peds.js · trains.js"] --> R["TrackRecorder.capture()<br/>core/tracks/recorder.mjs"]
  R --> F["frameBlock()<br/>core/tracks/format.mjs"]
  F -- "render.state + blob" --> A["ActorTable<br/>actors.py"]
  A --> V["VehiclePool<br/>/Sim/Vehicles/V‹id›"]
  A --> P["WalkerPool<br/>/Sim/Walkers/W‹id›"]
  A --> T["TrainPool<br/>/Sim/Trains"]
  V --> X["FabricWriter (writers.py)<br/>pose, wheels, lamps"]
  P --> Y["FabricSkelWriter (walker_writers.py)<br/>66 joints"]
```

`core/api/render.mjs` calls `TrackRecorder.capture(dt)` after every simulation step, takes the one frame it produced, and
sends it to every attached renderer. A take recorded to an `ATRK` file uses the same `frameBlock()` bytes, one block per
frame.

## The frame block

One block is an 8-byte header of four little-endian `u16` counts (vehicles V, walkers P, signal bytes S, train cars C),
then the rows in that order. Each count is a `u16`, so a block holds at most 65,535 rows of each kind.

| Section | Size | Content |
|---|---|---|
| header | 8 B | V, P, S, C |
| vehicles | V × 52 B | see below |
| walkers | P × 44 B | see below |
| signals | S bytes, padded to a multiple of 4 | one colour byte per signalised junction |
| train cars | C × 72 B | see below |

A take written to an `ATRK` file wraps the same blocks (`writeTracks()` in `core/tracks/format.mjs`); the blob of a
`render.state` is one block without any file header:

| Offset | Size | Field |
|---:|---:|---|
| 0 | 4 | magic `u32 0x4B525441` (`ATRK`) |
| 4 | 4 | version, `u32` = 1 |
| 8 | 4 | H, the header length in bytes |
| 12 | H | JSON header (the take, the actor table, the static actors, the signal list, the camera per frame), padded with spaces to a multiple of 4 |
| 12 + H | 4 | frame count N, `u32` |
| 16 + H | 4 × N | offset table, `u32` absolute file offsets |
| after the table | | N frame blocks, in order |

### Vehicle record (52 bytes)

| Offset | Field | Meaning |
|---:|---|---|
| 0 | `id` (u32) | actor id, stable while the actor exists |
| 4 | `x, y, z` (3 × f32) | body origin: centre of the footprint on the ground, metres in the tile frame |
| 16 | `qx, qy, qz, qw` (4 × f32) | body rotation from the model's world matrix |
| 32 | `v` | speed along the path, m/s |
| 36 | `spin` | wheel angle, radians, wrapped to one turn |
| 40 | `steer` | front-wheel angle, radians, positive left |
| 44 | `bend` | angle of an articulated bus's rear body about its turntable, radians |
| 48 | `lamps` (u8) | bit 1 head, 2 tail, 4 brake, 8 left blinker, 16 right blinker, 32 siren |
| 49 | `flags` (u8) | bit 0 double-parked, bit 1 bus |
| 50 | `kind` (u16) | index into the hello's `vehicle_kinds` list (65535 = unknown kind) |

### Walker record (44 bytes)

| Offset | Field | Meaning |
|---:|---|---|
| 0 | `id` | actor id |
| 4 | `x, y, z` | feet position, metres, tile frame |
| 16 | `yaw` | heading, radians; 0 faces +z |
| 20 | `v` | speed, m/s |
| 24 | `phase` | gait phase, fraction of one core gait cycle (1.43 m of walking) |
| 28 | `hz` | gait cycles per second |
| 32 | `sxz`, 36 `sy` | body scale across and along the height |
| 40 | `amp` (u8) | gait amplitude, 0 to 255 stands for 0 to 1; above 0.5 the walker walks |
| 41 | `pose` (u8) | pose bits (seated and similar) |
| 42 | `pace` (u16) | rate multiplier × 10,000 |

### Train-car record (72 bytes)

`id`, body position and `yaw`, two truck poses (`ta`, `tb`: x, y, z, yaw each), `roll`, `doors`, `v`, `lamps`, `kind`
(0 `r62a`, 1 `m7a`, 2 `m8`), `flags` (bit 0 reversed car, bit 1 last car, bit 2 enclosed, bit 3 clipped near),
`side` (door side, −1 or 1), `num` (car number) and `dest` (destination).

## Static data in `actors.add`

Values that do not change are not in the block. They arrive once, in the `actors.add` list of the `render.state` that
first contains the actor:

| Actor | Fields |
|---|---|
| vehicle | `kind`, `seed`, linear paint colour `col`, and `metal`, `grime`, `rough` from the kind's paint function |
| walker | `variant` (skin fraction), `outfit` bits, `bagTone`, `umbTone`, `color`, `col`, `speed`, `phase0` |
| parked vehicle | type `parked`, `kind`, pose `x, y, z, q`, `seed` and paint. It has no row in the block |

A parked vehicle's `seed` is its world position rounded to 0.1 m, so the same kerb gets the same paint on every run
(`core/api/render.mjs`, `updateStatic`). When an actor leaves, its id arrives in `actors.remove`.

Ids: an actor made through the API keeps the id the API gave it (below 1,000,000). The core numbers its own ambient
actors from 1,000,000. The renderer uses this boundary to write `api<id>` into the label key of an API actor
(`API_IDS_BELOW` in `actors.py`).

## What the core computes

The renderer receives angles and lamp bits, not raw motion. `TrackRecorder._vehState()` computes them from the model's
world matrix of two consecutive ticks:

| Value | Rule |
|---|---|
| `spin` | previous spin + distance moved / hub radius of the kind, modulo 2π |
| `steer` | `atan(wheelbase × yaw rate / speed)`, clamped to ±0.6 rad, smoothed by `dt × 5`; unchanged below 0.5 m/s |
| brake lamp | on for 0.5 s after a deceleration above 1.4 m/s² or while speed is under 0.4 m/s |
| blinker | left or right for 1.2 s after `steer` passes ±0.12 rad |
| head and tail lamps | on when the night factor is above 0.35 |
| siren | on for police, nypd, ambulance and firetruck kinds whose `seed` is under 0.18 |
| `bend` | angle between the tractor's heading and the towed rear axle, clamped to ±0.75 rad; the rear axle is held at the kind's `tow` distance from the turntable |

A jump of more than 4 m between ticks (a teleport) resets the vehicle's state.

## Vehicles in the renderer

`ActorTable` (`actors.py`) merges each `actors.add` record with the block's row for that id and resolves `kind`
through the hello's `vehicle_kinds`. `VehiclePool` (`pools.py`) then draws each vehicle on a prim
`/Sim/Vehicles/V<id>` that references the kind's prototype `out/usd/vehicles/<kind>.usda` (33 prototypes). A kind with no
prototype layer is drawn as a box of the size in the hello.

1. A prim belongs to a bucket (kind, paint colour). A new bucket creates 4 hidden prims at once.
2. `actors.add` shows a free prim of the actor's bucket and binds it to the actor; `actors.remove` hides it and returns
   it to the bucket. Prims are hidden with `visibility`, not deleted, because creating prims makes Kit re-sync the stage.
3. The paint is written once, before the prim's first draw, as the constant `primvars:displayColor` of the `Body` mesh.
   Changing the colour of a prim that was already drawn does not refresh in RTX (spike S3,
   `docs/reports/s3_report.md`), so a prim never changes colour: this is why buckets exist.
   A kind with a baked livery (MTA, USPS, school bus, NYPD and others) binds its livery material when the paint is white.
   `metal`, `grime` and `rough` are stored as `valdrada:metal`, `valdrada:grime` and `valdrada:rough` on the prim
   and are not used by any material.
4. Each tick the pool gathers the rows by id, compares position, rotation and wheel angles with what it last wrote, and
   sends only prims that moved by more than 1 mm or 0.01° to the writer (`POSE_EPS_M`, `POSE_EPS_RAD`). A queued or
   parked car costs nothing after its first write.
5. The body gets the record's quaternion unchanged: the prototypes keep the glTF frame (+Y up, +Z forward), which is the
   frame of the record (`out/usd/vehicles/README.md`).
6. Wheels are Xforms `W_FL`, `W_FR`, `W_RL`, `W_RR` (a bus has `W_RL2`, `W_RR2`). Steer turns the front pair about
   y, spin turns all wheels about x. The Fabric writer writes the body's `_localMatrix` and each wheel's world position
   and orientation, 9 Fabric attribute sets for a four-wheel car.
7. Lamps are emissive lens meshes whose `displayColor` is scaled per role: head 7/6, brake 1, tail 1.6/6, blinkers 1
   and sirens 9/6 of the lens colour, off at 4 %. Blinkers flash at 1.5 Hz and sirens alternate red and blue at 2.3 Hz,
   computed from the state timestamp (`writers.py`).
8. `bend` is not drawn. An articulated bus keeps one merged body; the prototype manifest has the turntable pivot and
   `tow` for a later split (`pools.py`, header comment).
9. Glass meshes are re-bound to one opaque dark glossy material (`--no-glass` keeps the model's own), because the
   models' translucent glass showed the cabin through the roof.

![A taxi spawned through the API and drawn by the live renderer](/img/conv/live-om-taxi.jpg)

*`out/showcase/rgb_5.png`, showcase run of 2026-12-05 (`renderer/tests/acceptance/showcase.py`, view 5): 9 m behind a
`vehicle.taxi2` on autopilot.*

![A prototype's wheels in the S3 spike](/img/conv/live-om-wheels.jpg)

*`out/spikes/s3/completion3/real_wheels_after.png`: the S3 wheel check on one prototype. All 140 measured wheels have
their bounding-box centre at 0.0 cm from their pivot.*

Measured cost (`docs/reports/README_M1.md`): the pool apply was 7.65 ms at the median and 19.62 ms at the 95th percentile for 634
live vehicles, of which 33 were drawn and 585 culled by the frustum test, against a 10 ms budget.

## Walkers in the renderer

`WalkerPool` (`walker_pool.py`) draws each walker on `/Sim/Walkers/W<id>`, a `SkelRoot` that references one of 49
exported Rocketbox bodies (`out/usd/walkers/`) with a 66-joint skeleton.

1. Body: the hello lists 86 variants, 37 CARLA bodies then 49 Rocketbox bodies. CARLA bodies are not exported
   (their MetaHuman-derived parts forbid building datasets), so the pool maps every variant onto a Rocketbox body by
   gender and age bucket and `variant % bucket length`, and records each substitution. A walker whose layer is missing is
   drawn as a 0.42 m × 1.72 m cylinder scaled by `sxz` and `sy`.
2. Root pose: translate = `x, y, z`; rotation = `R_y(yaw − 90°)`, because the Rocketbox model faces +X while the core
   faces +z at yaw 0.
3. Scale: a uniform scale `K = clamp(target × (0.96 + 0.08 × hash) / bodyHeight, 0.7, 1.1)`, with target height 1.77 m
   (male), 1.65 m (female) or 1.22 m (child). `sxz` and `sy` are used only for the cylinder.
4. Clip: `amp > 0.5` selects a walk clip, otherwise an idle clip; the walk style comes from the walker's seed. Above 2.6 m/s
   a body with a run clip plays it.
5. Clip clock: each pool slot has its own clock. At first sight it is set to `(phase × 13.7 mod 1) × clip.frames`.
   Each state adds `dt × clip.fps × rate × pace`, where `rate = clamp(v / (clip.speed × gait), 0.5, 2.3)` and
   `gait = body.hipsH / 1.05008 × K`. The record's `phase` only seeds the clock: the core's gait is one cycle per 1.43 m,
   the clips have their own stride, and reading `phase` as clip time made the feet slide.
6. Pose: the sampled clip pose (rotations by shortest-arc nlerp, translations by lerp) is blended with the idle pose by
   `amp`, and the 66 joint rotations and translations are written as arrays by `FabricSkelWriter` (`walker_writers.py`).

![The core's phase seeds the renderer's clip clock](/diagrams/exB-walker-clock.svg)

*S4 measured the Fabric skeleton write at 2.03 ms at the median for 150 walkers (`docs/reports/s4_report.md`).*

Outfit, bag and umbrella values arrive in `actors.add` and the `pose` byte is in the record; the renderer draws none of them.

## Train cars in the renderer

`TrainPool` (`trains.py`), created inside `VehiclePool`, draws each car in the block on a rigid prim under
`/Sim/Trains`. The car faces +x at yaw 0, turned about y by `yaw` (plus a half turn when `flags` bit 0 is set). A kind
with a model layer `out/usd/trains/<kind>.usda` draws the model; no such layer is exported yet, so every car is a grey
box of 15.5 × 2.6 × 3.6 m (length × width × height) whose centre is 1.8 m above the car origin. The trucks, `roll`,
`doors`, signs and lamps of the record are not drawn. Train cars carry no class and no instance id: they render as class 0.

## Frames

![API metres to the tile frame, and the model forward axes](/diagrams/conv-actors-frame.svg)

*"Live client" in the picture is the live renderer's pools.*

The tile frame is x east, y up, z south, in metres. A record's pose is already in it, so no conversion happens between
the core and the pools.

## The recorded take

`export/sim_to_usd.py` is a separate path. It drives the core through the Python API for 1,200 ticks at 20 Hz
(`--ticks`), reads each actor's transform, speed, size and colour, and writes `out/usd/sim/sim.usda` and
`sim_recording.npz`. `out/usd/scene.usda` references `sim.usda` at `/Sim`. The stage has 100 vehicle Xforms
`/Sim/Vehicles/V<id>`, 60 pedestrian Xforms `/Sim/Pedestrians/P<id>`, 44 signal spheres, 21 invisible vehicle prototypes
and 50 paint materials, in 7,158 prims.

| Thing | What the recording stores |
|---|---|
| vehicle | `xformOp:translate` and `xformOp:rotateY` per tick (position to 1 mm, yaw to 2 decimals); no pitch or roll, wheel angles, lamps or flags |
| vehicle body | a reference to the prototype for the kind, scaled so its length equals the recorded size; a cube pair when the kind has no model |
| paint | one `UsdPreviewSurface` per actor with the recorded colour (taxis TLC yellow, livery kinds white) |
| walker | translate and rotateY per tick, a skinned body with a walk clip and an idle clip chosen from the speed, each walker at its own phase |
| trains and parked cars | not recorded; `/Sim/Trains` is empty |

The live renderer removes this take when it starts: `release_recorded_sim()` (`scene.py`) writes an empty
`references` list on `/Sim` in the session layer, so the recording does not draw under the pools' prims. The take
remains what you see when you open `scene.usda` in the Omniverse GUI without the core.

The take's walker bodies come from the `peds24` bank, which includes CARLA-derived bodies. A take that samples
`walker.pedestrian.0000` to `0036` draws a CARLA body, whose licence does not allow a released dataset
(`out/usd/walkers/README.md`). The live walker pool never draws one.

## What is not drawn

| Field | Live renderer |
|---|---|
| `bend` | not drawn; articulated buses are rigid |
| `outfit`, bag, umbrella tones, `pose` | not drawn |
| train trucks, doors, roll, lamps | not drawn |
| `metal`, `grime`, `rough` | stored on the prim, no material reads them |
