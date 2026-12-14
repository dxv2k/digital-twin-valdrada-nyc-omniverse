---
title: Actor track format
kind: reference
---

# Actor track format (ATRK v1)

`tracks.atrk` holds a take's moving vehicles, walkers and train cars, one fixed-layout record block per frame, so a renderer can draw the take without running the simulation. `core/tracks/recorder.mjs` (`TrackRecorder`) captures each frame from the running world and builds the header; `core/tracks/format.mjs` writes and reads the file (`writeTracks`, `readTracks`, `frameBlock`); `tools/core/replay.mjs` reads a take and sends each frame block to a renderer as a `render.state` blob; `tools/core/read_tracks.py` reads it with the Python standard library; `docs-vitepress/specs/actor-tracks.md` is the format's specification. On this branch no tool records a take to a file: `core/api/render.mjs` uses the recorder live to build the `render.state` blobs, and the only `writeTracks` call is the synthetic take that `check_m3.py` writes. The readers and `tools/core/tracks_qa.mjs` consume files made elsewhere.

![ATRK v1: the file layout, the frame block and the three record layouts](/diagrams/exB-atrk-layout.svg)

```mermaid
flowchart LR
  M["u32 magic 0x4B525441"] --> V["u32 version 1"]
  V --> H["u32 header length H, padding included"]
  H --> J["H bytes UTF-8 JSON header, spaces to a multiple of 4"]
  J --> N["u32 frame count N"]
  N --> O["u32 × N: byte offset of each frame block"]
  O --> B["N frame blocks"]
```

```mermaid
flowchart TD
  C["u16 vehicle count V, walker count P, signal count S, train car count C"] --> A["V × 52 B vehicle records"]
  A --> W["P × 44 B walker records"]
  W --> S["S signal bytes, padded to a multiple of 4"]
  S --> T["C × 72 B train car records"]
```

## Coordinates and units

| Concept | Convention |
|---|---|
| frame | metres, x east, y up, z south (north is −z); origin at 40.7831 N, 73.9712 W |
| rotations | quaternions `(x, y, z, w)` in that frame |
| vehicle model | faces **+z**, left side at +x, footprint origin on the ground, wheels on y = 0 |
| walker model | faces +z at yaw 0; yaw is CCW seen from above (about +y) |
| train car model | faces **+x** at yaw 0 |
| time | frame `i` is at `header.simTime[i]`; frame 0 is the take's first frame; the recorder's default step is 1/30 s (`TrackRecorder` `dt`) |
| Unreal units | position `(x, z, y) * 100` cm, rotation `(-qx, -qz, -qy, qw)`; only an export helper, `tools/core/read_tracks.py to_ue`: no Unreal client reads these files on this branch |

## File layout

| Offset | Type | Content |
|---|---|---|
| 0 | u32 | magic `0x4B525441` (`'ATRK'` bytes in file order) |
| 4 | u32 | version, 1 |
| 8 | u32 | header length H in bytes, including padding |
| 12 | H bytes | UTF-8 JSON header, padded with spaces to a multiple of 4 |
| 12 + H | u32 | frame count N |
| 16 + H | u32 × N | byte offset of each frame block from the start of the file |
| … | | N frame blocks, in order |

The header length written at offset 8 includes the padding, so the reader can skip the header and spaces as one block; `JSON.parse` ignores the trailing spaces. Each offset points at the first u16 of its block, the vehicle count V.

## Frame block

| Type | Content |
|---|---|
| u16 × 4 | vehicle count V, walker count P, signal count S, train car count C |
| V × 52 bytes | vehicle records |
| P × 44 bytes | walker records |
| S bytes, padded to a multiple of 4 | one state byte per signal of `header.signals.list`, in that order |
| C × 72 bytes | train car records |

## Vehicle record (52 bytes)

| Offset | Type | Field | Meaning |
|---|---|---|---|
| 0 | u32 | `id` | actor id, stable for the take; the header's `actors` entry names it |
| 4 | f32 × 3 | `x, y, z` | body origin: ground centre of the model, metres |
| 16 | f32 × 4 | `qx, qy, qz, qw` | body rotation: yaw plus the model's small pitch under braking and roll in turns |
| 32 | f32 | `v` | forward speed of the traffic model, m/s (clamped at 0) |
| 36 | f32 | `spin` | wheel rotation angle, radians: distance / hub radius, wrapped |
| 40 | f32 | `steer` | front wheel steering angle, radians, + left; from yaw rate and wheelbase |
| 44 | f32 | `bend` | articulated bus: rear body angle about the turntable, radians, + left; 0 otherwise |
| 48 | u8 | `lamps` | bits: 0 head, 1 tail, 2 brake, 3 left blinker, 4 right blinker, 5 siren |
| 49 | u8 | `flags` | bit 0 double-parked (standing in the kerb lane), bit 1 bus |
| 50 | u16 | `kind` | index into `header.vehicleKinds`; 65535 when the kind is unknown |

A renderer flashes blinkers and sirens itself; the lamp byte carries the state, not a phase. Brake shares the tail shells in the fleet prototypes.

## Walker record (44 bytes)

| Offset | Type | Field | Meaning |
|---|---|---|---|
| 0 | u32 | `id` | actor id |
| 4 | f32 × 3 | `x, y, z` | feet, on the pavement |
| 16 | f32 | `yaw` | heading, radians about +y; 0 faces +z |
| 20 | f32 | `v` | ground speed from the last frame, m/s; 0 on the first frame and when standing |
| 24 | f32 | `phase` | gait phase, fraction [0, 1) of the walk cycle |
| 28 | f32 | `hz` | walk cycles per second at this frame |
| 32 | f32 | `sxz` | body scale across (build) |
| 36 | f32 | `sy` | body scale in height |
| 40 | u8 | `amp` | 0 standing, 255 walking |
| 41 | u8 | `pose` | 0 standing or walking; a seated pose id otherwise (see below) |
| 42 | u16 | `pace` | walk-rate factor × 10000 |

The walk cycle comes from the headless rig, `core/sim/rig.mjs`: `phase(t) = t × rate + offset`, `rate = speed × 4.4` rad/s (one cycle per 1.43 m walked at any pace), `hz = rate / 2π`. `setPace(factor)` multiplies the base rate by the factor and moves the offset so the cycle does not jump; `pace` stores that factor, clamped to 6.5 before scaling by 10000. `amp` is written as `round(clamp(amp, 0, 1) * 255)` and read back divided by 255.

A seated walker's `pose` is the id `sim/sim/peds.js` `_seatPose` picked for its seat: 1 upright, 2 reclined, or one of the rig's table, bench or phone poses.

## Signal byte

| Bits | Meaning |
|---|---|
| 0–1 | north–south axis: 0 red, 1 amber, 2 green |
| 2–3 | east–west axis: 0 red, 1 amber, 2 green |

A car whose travel direction at the junction is mostly along x is served by east–west. `sim/sim/signals.js` runs a 40 s cycle on the simulation clock: north–south green 0–15 s, amber 15–18 s, all red 18–20 s, east–west green 20–35 s, amber 35–38 s, all red 38–40 s. Pedestrian heads show WALK for the crossings parallel to a green axis.

## Train car record (72 bytes)

| Offset | Type | Field | Meaning |
|---|---|---|---|
| 0 | u32 | `id` | car id (`header.actors`: service, run, car index) |
| 4 | f32 × 3 | `x, y, z` | car body centre at rail height |
| 16 | f32 | `yaw` | heading about +y; the model faces +x at yaw 0 |
| 20 | f32 × 4 | `ta` | leading truck centre `(x, y, z)` and yaw |
| 36 | f32 × 4 | `tb` | trailing truck centre and yaw |
| 52 | f32 | `roll` | wheel rotation angle, radians, wrapped |
| 56 | f32 | `doors` | door opening 0..1, on the `side` of the car |
| 60 | f32 | `v` | speed, m/s |
| 64 | u8 | `lamps` | bits: 0 front white, 1 front red, 2 rear white, 3 rear red (the +x end is the front) |
| 65 | u8 | `kind` | index into `header.trainKinds` (`r62a`, `m7a`, `m8`) |
| 66 | u8 | `flags` | bits: 0 reversed (second car of a married pair), 1 last car, 2 in the enclosed station, 3 near the end of the drawn track |
| 67 | i8 | `side` | local side facing the platform, +1 (+z) or −1 |
| 68 | u8 | `num` | car-number index (decals) |
| 69 | u8 | `dest` | destination-sign index |
| 70 | u16 | — | reserved, 0 |

## Header

`core/tracks/recorder.mjs` `header()` writes `format`, `version`, `coords`, `frames`, `simTime`, `camera`, `vehicleKinds`, `signals`, `trainKinds`, `trainCue`, `parked` and `actors`; any key the caller passes to `header(extra)` is merged into the same JSON object. No caller in this repository passes any (`render.mjs` and `tools/core/recorder_check.mjs` call it bare), so the keys marked "a take's producer" below are not written by anything here; a reader sees them only in a file made elsewhere.

| Key | Content |
|---|---|
| `format`, `version` | `"actor-tracks"`, 1 |
| `coords` | `frame: "world"`, `x: "east"`, `y: "up"`, `z: "south"`, `units: "m"`, `yawZero: "+z"`, `unreal: "UE = (x, z, y) * 100 cm"` |
| `shot`, `title`, `time`, `night` | a take's producer: the shot, its time of day, the night factor (lamps on above 0.35) |
| `seed`, `fps`, `dt`, `warm` | a take's producer: simulation seed, frame rate, step, warm-up steps before frame 0; `tools/core/tracks_qa.mjs` reads `dt`, `shot` and `seed` |
| `query` | a take's producer: the simulation flags the take ran with |
| `region` | a take's producer: `radius` (m) and `path` (points on the lens path); an actor is recorded while within the radius of a path point (train cars: radius + 300 m) |
| `made` | a take's producer: `by` (`core`), `git` (commit, `+dirty` if sources differ), `code` (hash of sim and core sources) |
| `frames`, `simTime` | frame count N and the simulation clock per frame |
| `camera` | `fields` (`x`, `y`, `z`, `qx`, `qy`, `qz`, `qw`, `fovV`) and `rows`, one row per frame |
| `vehicleKinds` | per kind: `kind`, `size` `[w, h, l]`, `wheelbase`, `hubs`, `articulated` or `null`, `palette` |
| `signals` | `cycle` (40 s), `axes` (bit layout), `list` of `{key, x, z}` |
| `trainKinds`, `trainCue` | train car kinds; the timetable shift per service |
| `parked` | parked vehicles near the path, static for the take: `id, kind, tile, x, y, z, q, seed, col, metal, grime, rough` |
| `actors` | per moving actor; see below |

`vehicleKinds` entry: `kind` string, `size` `[width, height, length]` m, `wheelbase` m, `hubs` wheel centres in the model frame and radii (ids 5–6 are a bus's rear axle), `articulated` `{pivot, tow}` or `null`, `palette`.

`actors` rows by type:

| Type | Fields |
|---|---|
| `vehicle` | `id, type: "vehicle", kind, seed, color, col, metal, grime, rough, f0, f1` |
| `walker` | `id, type: "walker", variant, outfit, bagTone, umbTone, color, col, speed, phase0, f0, f1` |
| `train` | `id, type: "train", key, service, run, car, kind, num, dest, f0, f1` |

For a walker, `col` is the outerwear colour, linear. For a vehicle `col` is the linear RGB base colour: taxi yellow for the `taxi` palette, (1, 1, 1) for a `livery` palette, which leaves the texture's own colours, and a seeded paint for the rest; `metal` the metallic flake, `grime` and `rough` the clear coat's dirt and roughness, all derived from the actor's `seed` and its storage colour. `outfit` bits: 4 backpack, 8 bag. `variant` is the crowd's skin fraction [0, 1); `f0`/`f1` are the first and last frames the actor is recorded on.

## Reading

| Environment | API |
|---|---|
| Node | `core/tracks/format.mjs` `readTracks(file)` → `{version, header, frames}`; `tools/core/tracks_qa.mjs` checks a take's plausibility from the file alone |
| Node | `tools/core/replay.mjs` reads a take and sends each frame block to a renderer, with no simulation |
| Python (standard library) | `tools/core/read_tracks.py` `read_tracks(file)`, `to_ue(...)`, `signal_states(byte)` |

`readTracks` returns each frame as `{veh, walk, sig, train}` with named fields; `sig` is a `Uint8Array`. The Python reader's `to_ue` converts a pose to Unreal's centimetre axes (an export helper); `read_tracks.py <file> --frame 0 --ue` prints one frame.

## As a state blob

`render.state` sends exactly one `frameBlock(F)` as its blob, with no file header. The block's counts are u16, so one block carries at most 65,535 vehicles, walkers or train cars; signal bytes are the only variable-length part and are padded to 4 bytes. The kind indices refer to the hello's `vehicle_kinds`; the signal bytes follow the junction list that `render.state` sent when it last changed (see [Render protocol](/reference/render-protocol)).

## Related

- [Actor tracks in the explanation](/explanation/actors) — why the format exists and how takes are used.
- [Render protocol](/reference/render-protocol) — the `render.state` message that carries a frame block.
- [USD scene layout](/reference/usd-scene-layout) — how records become prims.
