---
title: USD scene layout
kind: reference
---

# USD scene layout

The OpenUSD export the Omniverse renderer opens: `out/usd/scene.usda` (the 24-tile Harlem block) and
`out/usd_full/scene_full.usda` (the whole city, opened with `--stream`). The static layers are written by `tools/usd/*.py`;
the live actor pools are written by `tools/usd/omniverse/valdrada_omni/pools.py` and `walker_pool.py`; `scene.py` opens
the stage and edits it in the session layer only.

```mermaid
flowchart TD
  S["out/usd/scene.usda<br/>/World /Sim /Cam /Sun /Sky"]
  C["city/city.usda<br/>one prim per tile"]
  T["city/key.usda<br/>/Tile"]
  TR["trees/key.usda<br/>/Trees"]
  F["furn/key.usda<br/>/Furniture"]
  FA["far/file.usda<br/>/Far"]
  SM["sim/sim.usda<br/>recorded take"]
  V["vehicles/kind.usda<br/>/Vehicle"]
  W["walkers/body.usda<br/>/Walker"]
  P["pools.py, walker_pool.py<br/>/Sim/Vehicles, /Sim/Walkers"]
  S -->|"references"| C
  C -->|"payload, one per tile"| T
  S -->|"over, one per tile"| TR
  S -->|"over, one per tile"| F
  S -->|"translate + reference"| FA
  S -->|"reference"| SM
  P -->|"reference, one per prim"| V
  P -->|"reference, one per prim"| W
```

## Stage frame

| Property | Value |
|---|---|
| units | metres (`metersPerUnit = 1`) |
| up axis | Y (`upAxis = "Y"`) |
| axes | x east, y up, z south (north is −z) |
| time | 20 time codes per second (`timeCodesPerSecond = 20`, `framesPerSecond = 20`); `scene.usda` spans 0–1199 |
| tile size | 512 m |
| far tile size | 2,048 m |
| tile naming | `/World/Tiles/T<key>`, where every negative component of the key is written `n<abs>` because a USD identifier cannot contain `-` (`2_-6` → `T2_n6`) |

The stage frame is the render protocol's camera frame: a USD camera looks down local −Z with +Y up.

## Layers

| Path | Root prim | Contents |
|---|---|---|
| `out/usd/scene.usda` | `/World`, `/Sim` | the composed root stage |
| `out/usd/city/city.usda` | `/World/Tiles` | the tile master: one prim per tile, payloading its layer |
| `out/usd/city/<tx>_<tz>.usda` | `/Tile` | one tile: buildings, roads, ground, furniture, roof clutter, looks |
| `out/usd/trees/<tx>_<tz>.usda` | `/Trees` | tree point instancers and prototypes, tile-local |
| `out/usd/furn/<tx>_<tz>.usda` | `/Furniture` | street-furniture point instancers and prototypes, tile-local |
| `out/usd/far/<...>.usda` | `/Far` | far walls, roofs, terrain and water |
| `out/usd/sim/sim.usda` | `/Sim` | a recorded core run: vehicles, pedestrians, signals, prototypes |
| `out/usd/models/` | — | vehicle model layers converted from glTF |
| `out/usd/models/peds/` | — | 42 CARLA peds24 UsdSkel layers and their clip layers under `peds/anim/` |
| `out/usd/vehicles/` | `/Vehicle` | the fleet's 33 live-renderer prototypes |
| `out/usd/walkers/` | `/Walker` | 49 Rocketbox UsdSkel prototypes and the clip bank (`clips.npz`) |
| `out/usd/sky/` | — | four clamped sky EXRs (day `partly_cloudy_clamped.exr`, `golden_clamped.exr`, `dusk_clamped.exr`, `night_glow.exr`) plus a `{stem}.json` azimuth sidecar each |
| `out/usd/night/` | — | gitignored build output of the night emission: `block_night.usda` (4,498 emissive window/facade shaders), `lamps.json` (2,728 lamp heads), `tex/` (107 mask atlases), and `block/block.usda`, the block master layer that `night_windows.py block` writes (empty on this checkout) |
| `out/usd/drone/drone.usda` | `/Drone` | the drone model written by `tools/usd/drone_to_usd.py`; `load_drone.py` loads it into the session layer |
| `out/usd/textures/` | — | shared tile textures |
| `out/usd/preview/` | — | preview scripts and PNGs, not stage content |

The sky and night folders are build output, not exported tile content. `sky_presets.py` writes the four EXRs and
their sidecars; `python tools/usd/night_windows.py block --tiles out/usd/city --out out/usd/night` writes the overlay and
its atlases; `python -m valdrada_omni.night manifest --repo <repo>` writes `lamps.json` from the composed furniture
PointInstancers. The live client appends `block_night.usda` as a session sublayer at open and drives its window scales and
`/Lights` prims from the core's `env.night`; the base tile layers are not edited. The `/Lights` prims in the overlay are
overwritten from the constants in `night.py` at open, so only the materials need the build step.

### `scene.usda`

| Prim | Type | Composition |
|---|---|---|
| `/World` | Xform | references `./city/city.usda` |
| `/World/Tiles/T<key>/Trees` | over | references `./trees/<key>.usda`, inheriting the tile origin |
| `/World/Tiles/T<key>/Furniture` | over | references `./furn/<key>.usda`, inheriting the tile origin |
| `/World/Far/F<tx>_<tz>` | Xform | translate to the far tile origin; references `./far/<file>.usda`; a negative component is written `n<abs>` (`-1_-1` → `Fn1_n1`) |
| `/Sim` | Xform | references `./sim/sim.usda` |
| `/Cam` | Camera | 18 mm focal length, clipping 0.5–20,000 m |
| `/Sun` | DistantLight | intensity 3.0, exposure 8.3, angle 1.2, rotated (−50, 30, 0) |
| `/Sky` | DomeLight | intensity 600; Kit's RTX renderer ignores it and `load_scene.py setup_look` creates the real dome at `/Env` |

### `city.usda` and a tile layer

Each `/World/Tiles/T<key>` prim carries exactly one transform — the tile origin translate `(originX, 0, originZ)` — and
payloads `./<key>.usda` by relative path. The tile layer's default prim `/Tile` is identity, so the origin composes
once. The prim's custom data: `tile`, `originX`, `originZ`, `tileLayer`, `triangleCount`, `groundMode`.
`city.usda`'s `customLayerData` lists the tile keys, missing tiles, centre latitude/longitude and world position, radius,
tile size and the stage frame.

A tile layer:

| Prim | Contents |
|---|---|
| `/Tile` | Xform, default prim, identity |
| `/Tile/Buildings/B####`, `/Tile/Buildings/B####_Store` | building walls and storefront bands |
| `/Tile/Buildings/Roof_<membrane>` | one mesh per roof membrane (`silver`, `epdm`, `gravel`, `tar`, `pavers`, `slate`) |
| `/Tile/Roads/R####` | road ribbons |
| `/Tile/Ground/Terrain` | measured terrain |
| `/Tile/Ground/Asphalt`, `Sidewalk`, `Curb`, `PaintWhite`, `PaintYellow`, `Grass` | ground triangle soups |
| `/Tile/RoofClutter/I_*` | one PointInstancer per rooftop class (`I_AC` air conditioners, `I_Bulkhead`, `I_Chimney`, `I_Skylight`, `I_Solar` panels, `I_Tank` water tanks, `I_Vent`) |
| `/Tile/_Prototypes/P_*` | roof-clutter prototypes |
| `/Tile/Furniture` | an empty Xform: the export runs with `--no-furniture`, and the furniture lives in the `furn/` layers |
| `/Tile/Looks/` | materials: `G_*` ground, `W_*`, `S_*`, `R_*` and `C_*` materials, and paint |

Trees and furniture layers hold `/Trees/<prototype>` or `/Furniture/<kind>` PointInstancers and their
`/Trees/Prototypes/*`, `/Furniture/Prototypes/*` prims; the prototype prims are `def` Xforms referencing model layers,
which is what lets RTX draw and label them.

## Prim types

`tools/usd/omniverse/usd_census.py` counts 99,008 prims in 18 types on the composed stage (`out/usd/scene.usda`;
`tools/usd/omniverse/usd_census.md`):

| Type | Prims | Type | Prims |
|---|---:|---|---:|
| `Shader` | 55,601 | `GeomSubset` | 281 |
| `Mesh` | 20,875 | untyped `def` | 236 |
| `Material` | 17,124 | `Cube` | 134 |
| `Xform` | 1,781 | `Cylinder` | 92 |
| `Scope` | 1,628 | `SkelRoot` / `Skeleton` / `SkelAnimation` | 60 each |
| `PointInstancer` | 1,006 | `Sphere` | 44 |
| `Cone` | 23 | `Camera` / `DistantLight` / `DomeLight` | 1 each |

The 20,875 meshes hold 16,461,032 triangles; the 1,006 PointInstancers hold 118,978 instances. No prim is authored
`instanceable` and no native USD instance exists, so repeating trees and furniture are instances of prototypes rather
than prims. The live actor prims the pools create at run time are not in this table; they are in the sections below.

## Semantic labels

Static layers are labelled by `tools/usd/label_semantics.py` with the Omniverse SemanticsAPI. One instance is named
`Semantics` and carries the protocol class; roofs get a second instance named `Roof`.

```usda
prepend apiSchemas = ["SemanticsAPI:Semantics"]
custom string semantic:Semantics:params:semanticType = "class"
custom string semantic:Semantics:params:semanticData = "building"

prepend apiSchemas = ["SemanticsAPI:Roof"]
custom string semantic:Roof:params:semanticType = "roof"
custom string semantic:Roof:params:semanticData = "rooftop" | "rooftop_equipment"
```

| Prim | `Semantics` class |
|---|---|
| `/Tile/Buildings/B####`, `B####_Store`, `Roof_*` | `building` |
| `/Tile/Roads/R####`, `/Tile/Ground/Asphalt` | `road` |
| `/Tile/Ground/Sidewalk` | `sidewalk` |
| `/Tile/Ground/Curb` | `curb` |
| `/Tile/Ground/PaintWhite` | `road_marking` |
| `/Tile/Ground/PaintYellow` | `lane_marking_yellow` |
| `/Tile/Ground/Grass` | `grass` |
| `/Tile/Ground/Terrain` | `terrain` |
| `/Tile/RoofClutter/I_*` and their prototypes | `roof_structure` |
| `/Trees/*`, `/Trees/Prototypes/*` | `vegetation` |
| `/Furniture/*` | by kind (`traffic_signal`, `pedestrian_signal`, `street_sign`, `street_light`, `hydrant`, `bus_shelter`, `subway_entrance`, `scaffold`, `building_appurtenance`, `street_furniture`) |
| far `Walls`, `Roofs` / `Terrain` / `Water` | `building` / `terrain` / `water` |

The stage needs 137,774 semantic uids and Kit's uint16 table stops at 65,533. `scene.fit_semantic_budget()` counts the
instances per class, releases the largest classes that do not fit by removing their `SemanticsAPI` in the session layer,
and on the 24-tile block releases `roof_structure` (90,406 instances), leaving 47,368 (`valdrada_omni/README_M0.md`).
`scene.release_ground_labels()` then removes the labels of
`/World/Tiles/T*/Ground/{Asphalt,Sidewalk,Grass,Terrain}` and `/World/Tiles/T*/Roads/R*` so the core can fill those
pixels; `Curb`, `PaintWhite` and `PaintYellow` keep their classes. Both are session-layer edits only; the
exported files are unchanged. With `VALDADA_RENDERER_GROUND_LABELS=1` or `--renderer-ground-labels`, neither release
happens and the hello says `ground_classes: "renderer"`.

## Recorded simulation (`out/usd/sim/sim.usda`)

| Prim | Contents |
|---|---|
| `/Sim/Vehicles/V<id>` | an actor proxy: `xformOp:translate` and `xformOp:rotateY` time samples every tick, optional `xformOp:scale`; custom `actorId`, `blueprint`, `kind`, `vehicleKind`, `paintPalette`, `modelScale` |
| `/Sim/Pedestrians/P<id>` | the same transform samples plus `Body`, a UsdSkel reference to the walker blueprint; gait clips as value clips |
| `/Sim/Signals/S###` | one sphere (radius 0.32 m) per signalized junction and axis, `displayColor` sampled per tick, custom `junction`, `axis`, `state` |
| `/Sim/Prototypes/Vehicle_*` | invisible prototype cubes and references used by the proxies |

`scene.release_recorded_sim(stage)` writes an explicit empty `references` list op on `/Sim` in the session layer, which
outranks the root layer's `prepend references = @./sim/sim.usda@`. The recorded subtree with its time samples leaves the
composition while `/Sim` stays an empty Xform for the live pools. This runs before the pools create `/Sim/Vehicles` and
`/Sim/Walkers`. In `scene_full.usda` `/Sim` is a payload, not a reference; `--stream` mode clears it with
`scene.release_sim_payload`, an explicit empty payload list in the session layer.

## Live vehicle prims

`VehiclePool` draws one prim per live vehicle under `/Sim/Vehicles`, reused through a per-(kind, paint) freelist. A
prim's path keeps the id of the actor that created it; `V<id>_2`, `V<id>_3` … appear when a path is already taken
(`_unique_path` in `pools.py`).

```usda
/Sim/Vehicles/V<id>                         Xform; reference @out/usd/vehicles/<kind>.usda@
  xformOp:translate (double3)                every tick, tile metres
  xformOp:orient (quatd)                     every tick, the record quaternion
  apiSchemas += "SemanticsAPI:Semantics"
  semantic:Semantics:params:semanticType = "class"
  semantic:Semantics:params:semanticData = "car" | "bus" | "truck"
  valdrada:key = "veh:<kind>:api<id>" | "veh:<kind>:<id>"
  apiSchemas += "SemanticsAPI:ValdradaKey"
  semantic:ValdradaKey:params:semanticType = "valdrada_key"
  semantic:ValdradaKey:params:semanticData = the key above
  valdrada:metal, valdrada:grime, valdrada:rough   floats from the add record, when present
  /Body                                      primvars:displayColor = the add record's linear col
  /BodyDetail/<Mat>, /Glass/<Mat>, /Lamps/<Role>
  /Wheels/W_FL, W_FR, W_RL, W_RR[, W_RL2, W_RR2]
      xformOp:rotateY (steer, front pair), xformOp:rotateX (spin)
```

The prototype layer `out/usd/vehicles/<kind>.usda` has default prim `/Vehicle` with `/Vehicle/Body`,
`/Vehicle/BodyDetail/<Mat>`, `/Vehicle/Glass/<Mat>`, `/Vehicle/Lamps/<Role>` and `/Vehicle/Wheels/W_*`; every geometry
prim carries `valdrada:part = body | glass | lamp | wheel`. Lamp roles are `Head`, `Tail`, `BlinkerFL`, `BlinkerFR`,
`BlinkerRL`, `BlinkerRR`, `SirenRed`, `SirenBlue`, `Reverse`, `Other`; brake shares the tail shells. The prototype frame
is the ATRK vehicle frame: metres, +Y up, +Z forward, +X left, footprint on the ground, wheels on y = 0, so a record's
translation and quaternion apply with no fixed turn.

## Live walker prims

`WalkerPool` draws one prim per live walker under `/Sim/Walkers`, reused through a per-body freelist with paths
`W<id>`, `W<id>_2`, …

```usda
/Sim/Walkers/W<id>                          SkelRoot; reference @out/usd/walkers/<body>.usda@
  xformOpOrder = [translate, orient, scale]
  xformOp:translate (double3)                every tick, the record's feet position
  xformOp:orient (quatd)                     every tick, R_y(yaw - 90 deg)
  xformOp:scale (float3)                     every tick; (K, K, K) for a body, (sxz, sy, sxz) for a capsule stand-in
  apiSchemas += "SemanticsAPI:Semantics"
  semantic:Semantics:params:semanticType = "class"
  semantic:Semantics:params:semanticData = "pedestrian"
  valdrada:key = "ped:api<id>" | "ped:<id>"
  apiSchemas += "SemanticsAPI:ValdradaKey"
  semantic:ValdradaKey:params:semanticType = "valdrada_key"
  semantic:ValdradaKey:params:semanticData = the key above
  /Skeleton                                  66 joints, bind and rest transforms
  /Anim                                      rotations quatf[66], translations float3[66], every tick
  /Body, /Hair                               skinned meshes
```

The layer's default prim is `/Walker` and its frame is Y-up metres, front +X, feet at y = 0. The pool's orientation
`R_y(yaw − 90°)` turns the +X model to the simulation's +Z at yaw 0. A body's drawn scale is a uniform `K` from the
height rule in `walker_pool.py`; the record's `sxz`/`sy` size only the 0.42 m × 1.72 m capsule that stands in for a
walker whose Rocketbox layer is missing. The 49 layers under `out/usd/walkers/` are Rocketbox bodies; CARLA peds24
bodies are never referenced by the pool.

## Attributes and API calls

| Attribute | Prim | Type | Meaning |
|---|---|---|---|
| `valdrada:key` | vehicle and walker root | string | instance key: `veh:<kind>:api<id>`, `veh:<kind>:<id>`, `ped:api<id>`, `ped:<id>` |
| `valdrada:metal`, `valdrada:grime`, `valdrada:rough` | vehicle root | float | paint parameters the shared material cannot take |
| `valdrada:part` | vehicle prototype geometry | string | `body`, `glass`, `lamp`, `wheel` |
| `semantic:Semantics:params:semanticType` | labelled prims and actor roots | string | always `class` |
| `semantic:Semantics:params:semanticData` | labelled prims and actor roots | string | the class name |
| `semantic:Roof:params:semanticType`, `semanticData` | roof prims | string | `roof` and the roof kind (`rooftop`, `rooftop_equipment`) |
| `semantic:ValdradaKey:params:semanticType`, `semanticData` | vehicle and walker root | string | `valdrada_key` and the instance key, so one semantic id per actor root (`pools.py`, `walker_pool.py`) |
| `actorId`, `blueprint`, `kind`, `vehicleKind`, `paintPalette`, `modelScale` | recorded `/Sim` proxies | int/string/float | the recording's identity and paint |

The `SemanticsAPI` is authored directly (`apiSchemas += "SemanticsAPI:<instance>"`) because usd-core does not ship the
schema. `scene.class_label(prim)` reads the authored `semantic:*:params:semanticType`/`semanticData` pair rather than
relying on resolved applied schemas; the capture requests `semanticTypes: ["class"]` so the `Roof` instance is not merged
into the class label.

## The whole-city master (`out/usd_full/`)

`tools/usd/city_full_to_usd.py` writes a different root stage for the whole city, `scene_full.usda` (and
`scene_full_night.usda`, the same with the night layers in each tile payload). It is opened with nothing loaded
(`UsdContextInitialLoadSet.LOAD_NONE`) and the renderer toggles its payloads (`stream_usd.py`):

| Prim | Content |
|---|---|
| `/World/Tiles/T<key>` | one per near tile (3,532): the origin translate, `customData tile`, and one payload, `tiles/<key>.usda` (city, trees and furniture) or `<key>_night.usda` (with the night emission and lamp lights). Every negative component is written `n<abs>` (`-47_58` → `Tn47_58`) |
| `/World/Far/F<key>` | one per far tile (261): `customData farTile` and one payload, `far/<key>.usdc`, whose children are the 512 m far cells that `far_cells.json` lists (4,176) |
| `/Sim`, `/Cam`, `/Sun`, `/Sky` | the recorded traffic take, the camera, the sun and the sky; `/Env` and the night `/Lights` are created in the live stage by `scene.setup_look` and `night.py`. None of them loads or unloads with a tile. `/Sim` is a payload here, so under `LOAD_NONE` it stays unloaded until `scene.release_sim_payload` clears the arc in the session layer; without that the pools' prims under it would not be drawn |

Static scenery is labelled by class only (`--label-policy class`): one carrier per class per tile, no semantic uid per
building or instance. `districts/<borough>_<NNN>.usda` and its `_night` sibling are separate openable stages of at most
36 tiles each (149 districts, `districts.json`). The stream mode and the numbers are in
[How the whole city loads in Omniverse](/explanation/omniverse-streaming); the files are in
[Get the whole-city USD export](/how-to/get-the-whole-city-usd).

## Related

- [How to export the city to USD](/how-to/export-usd) and [open it in the Omniverse GUI](/how-to/open-in-omniverse-gui).
- [Omniverse client modules](/reference/omniverse-client) — the pools and writers.
- [Measurements](/reference/measurements#semantic-instance-budget) — the uid budget and the release counts.
- [Explanation: Omniverse design](/explanation/omniverse-design).
