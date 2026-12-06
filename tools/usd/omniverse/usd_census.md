# USD stage census — prims, APIs and semantic labels

Read-only census of `out/usd/scene.usda` (the 24-tile block composed by `tools/usd/compose_scene.py`), run with plain usd-core; no Kit, GPU or Docker was used and no exported layer was modified. Regenerate with:

```sh
cd /tmp
~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/usd_census.py
```

## Headline

* **99,008 prims** in 18 prim types; **20,875 meshes** with **19,610,549 points** and **16,461,032 triangles**; **1,006 PointInstancers** holding **118,978 instances**; **17,124 materials** and **55,601 shaders**.
* The stage needs **137,774** semantic uids (18,796 labelled prims + 118,978 PointInstancer instances). The uint16 table stops at **65,533**, so the as-exported stage overflows; the live host releases `roof_structure` to reach **47,368**, then the ground classes to reach **45,845**. Actor pools are budgeted at 1,000.
* **21 of the 37 class-table rows** are labelled in the exported stage; the table's actor classes (car, bus, truck, pedestrian) arrive only from the live pools, and 8 rows never occur in this scene.
* No prim is authored `instanceable`, so there are no native USD instances; the repeating geometry is carried by PointInstancer prototypes and by layer references.

## 1. Prim types

| type | prims | first prim |
|---|---:|---|
| `Shader` | 55,601 | `/World/Tiles/T0_n7/Furniture/Prototypes/Hydrant_V0/Looks/body/PreviewSurface` |
| `Mesh` | 20,875 | `/World/Tiles/T0_n7/Buildings/B0000` |
| `Material` | 17,124 | `/World/Tiles/T0_n7/Furniture/Prototypes/Hydrant_V0/Looks/body` |
| `Xform` | 1,781 | `/World` |
| `Scope` | 1,628 | `/World/Tiles/T0_n7/Furniture/Prototypes/Hydrant_V0/Looks` |
| `PointInstancer` | 1,006 | `/World/Tiles/T0_n7/Furniture/BikeRack` |
| `GeomSubset` | 281 | `/Sim/Pedestrians/P640/Body/Body/L080_c0` |
| `def` | 236 | `/World/Tiles/T0_n6/Furniture/Prototypes/Dumpster_V0/Looks` |
| `Cube` | 134 | `/World/Tiles/T0_n6/_Prototypes/P_AC/Geo` |
| `Cylinder` | 92 | `/World/Tiles/T0_n6/_Prototypes/P_Chimney/Geo` |
| `SkelRoot` | 60 | `/Sim/Pedestrians/P640/Body` |
| `Skeleton` | 60 | `/Sim/Pedestrians/P640/Body/Skel` |
| `SkelAnimation` | 60 | `/Sim/Pedestrians/P640/Body/Skel/Anim` |
| `Sphere` | 44 | `/Sim/Signals/S000` |
| `Cone` | 23 | `/World/Tiles/T0_n6/_Prototypes/P_Tank/Cap` |
| `Camera` | 1 | `/Cam` |
| `DistantLight` | 1 | `/Sun` |
| `DomeLight` | 1 | `/Sky` |

## 2. Geometry, looks and instances

| measure | value |
|---|---:|
| meshes | 20,875 |
| mesh points | 19,610,549 |
| mesh faces | 15,415,670 |
| mesh triangles | 16,461,032 |
| BasisCurves | 0 |
| BasisCurves points | 0 |
| PointInstancers | 1,006 |
| PointInstancer instances | 118,978 |
| Material prims | 17,124 |
| Shader prims | 55,601 |
| instanceable prims | 0 |
| native USD instances (`IsInstance`) | 0 |

Image assets under `out/usd`: **1,400 files, 445.9 MB** (exr 1, jpg 694, png 705).

## 3. Prim hierarchy (depth 4, descendant counts)

```text
/World  (91,847)
  /World/Tiles  (54,812)
    T0_n7  (200)
    T0_n6  (1,106)
    T0_n5  (2,206)
    T0_n4  (2,726)
    T1_n8  (820)
    T1_n7  (1,427)
    T1_n6  (1,530)
    T1_n5  (1,878)
    T1_n4  (2,825)
    T2_n8  (2,015)
    T2_n7  (2,182)
    T2_n6  (2,485)
    T2_n5  (2,976)
    T2_n4  (1,754)
    T3_n8  (1,460)
    T3_n7  (2,545)
    T3_n6  (3,284)
    T3_n5  (3,244)
    T3_n4  (1,721)
    T4_n8  (4,196)
    T4_n7  (3,314)
    T4_n6  (3,597)
    T4_n5  (2,626)
    T4_n4  (2,694)
    [all tiles]/Looks  (28,682)
    [all tiles]/Furniture  (10,347)
    [all tiles]/Buildings  (7,408)
    [all tiles]/Trees  (6,004)
    [all tiles]/Roads  (1,428)
    [all tiles]/_Prototypes  (406)
    [all tiles]/Ground  (165)
    [all tiles]/RoofClutter  (157)
  /World/Far  (37,034)   44 tile nodes, e.g. F0_0
    [all F*]/Looks  (29,372)
    [all F*]/Walls  (7,277)
    [all F*]/Terrain  (44)
    [all F*]/Roofs  (43)
    [all F*]/Water  (33)
  /Sim  (7,158)
    Materials  (117)
    Pedestrians  (2,771)
    Prototypes  (763)
    Signals  (45)
    Vehicles  (3,461)
/Cam  (1)
/Sun  (1)
/Sky  (1)
```

Tile-level groups, summed over the 24 tiles (a group is a child of a `/World/Tiles/T<tx>_n<tz>` prim):

| group | prims |
|---|---:|
| `Looks` | 28,682 |
| `Furniture` | 10,347 |
| `Buildings` | 7,408 |
| `Trees` | 6,004 |
| `Roads` | 1,428 |
| `_Prototypes` | 406 |
| `Ground` | 165 |
| `RoofClutter` | 157 |

Far-ring groups, summed over its 44 tile nodes:

| group | prims |
|---|---:|
| `Looks` | 29,372 |
| `Walls` | 7,277 |
| `Terrain` | 44 |
| `Roofs` | 43 |
| `Water` | 33 |

## 4. Custom attributes and schema APIs

| attribute | prims | prim types | example |
|---|---:|---|---|
| `semantic:Roof:params:semanticData` | 467 | `def`×157, `PointInstancer`×157, `Mesh`×153 | `/World/Tiles/T0_n7/Buildings/Roof_pavers` |
| `semantic:Roof:params:semanticType` | 467 | `def`×157, `PointInstancer`×157, `Mesh`×153 | `/World/Tiles/T0_n7/Buildings/Roof_pavers` |
| `semantic:Semantics:params:semanticData` | 18,796 | `Mesh`×16398, `Xform`×1235, `PointInstancer`×1006, `def`×157 | `/World/Tiles/T0_n7/Buildings/B0000` |
| `semantic:Semantics:params:semanticType` | 18,796 | `Mesh`×16398, `Xform`×1235, `PointInstancer`×1006, `def`×157 | `/World/Tiles/T0_n7/Buildings/B0000` |

No `valdrada:*` attribute exists in the exported stage: that namespace belongs to the live pools. `VehiclePool` authors `valdrada:key`, `valdrada:metal`, `valdrada:grime` and `valdrada:rough` on each `/Sim/Vehicles/V*` root in the session layer, and the vehicle prototype geometry carries `valdrada:part` (`body`, `glass`, `lamp`, `wheel`); `WalkerPool` authors `valdrada:key` on each `/Sim/Walkers/*` root. `scene.release_recorded_sim()` means the recorded take's own custom attributes (`actorId`, `blueprint`, `kind`, `vehicleKind`, `paintPalette`, `modelScale`) are not in the live stage either.

Applied API schemas (authored `apiSchemas` metadata):

| API schema | prims |
|---|---:|
| `NodeDefAPI` | 55,601 |
| `MaterialBindingAPI` | 21,405 |
| `SemanticsAPI:Semantics` | 18,796 |
| `SemanticsAPI:Roof` | 467 |
| `SkelBindingAPI` | 166 |
| `LightAPI` | 2 |

`SemanticsAPI` instances and their `semanticData` values:

| instance | prims | semanticData values | first prim |
|---|---:|---|---|
| `SemanticsAPI:Roof` | 467 | `rooftop_equipment`×314, `rooftop`×153 | `/World/Tiles/T0_n7/Buildings/Roof_pavers` |
| `SemanticsAPI:Semantics` | 18,796 | `building`×14,728, `road`×1,452, `vegetation`×920, `building_appurtenance`×379, `roof_structure`×314, `street_furniture`×278, `hydrant`×120, `traffic_signal`×92 | `/World/Tiles/T0_n7/Buildings/B0000` |

## 5. Semantic labels per class

`prims` counts prims carrying a class label; `PI instances` counts `protoIndices`; `uids` is their sum. The carrier column is the source layer: `city`, `trees`, `furn`, `far`, `sim`.

| class | source | labelled prims | PI instances | uids | carriers |
|---|---|---:|---:|---:|---|
| `roof_structure` | renderer | 314 | 90,092 | 90,406 | city 90,406 |
| `building` | renderer | 14,728 | 0 | 14,728 | city 7,408; far 7,320 |
| `vegetation` | renderer | 920 | 10,376 | 11,296 | trees 11,296 |
| `building_appurtenance` | renderer | 379 | 7,787 | 8,166 | furn 8,166 |
| `traffic_signal` | renderer | 92 | 2,964 | 3,056 | furn 3,056 |
| `street_light` | renderer | 46 | 2,728 | 2,774 | furn 2,774 |
| `street_furniture` | renderer | 278 | 1,574 | 1,852 | furn 1,852 |
| `street_sign` | renderer | 85 | 1,684 | 1,769 | furn 1,769 |
| `hydrant` | renderer | 120 | 1,355 | 1,475 | furn 1,475 |
| `road` | renderer->core | 1,452 | 0 | 1,452 | city 1,452 |
| `scaffold` | renderer | 46 | 176 | 222 | furn 222 |
| `bus_shelter` | renderer | 48 | 117 | 165 | furn 165 |
| `pedestrian_signal` | renderer | 40 | 70 | 110 | furn 110 |
| `subway_entrance` | renderer | 30 | 55 | 85 | furn 85 |
| `terrain` | renderer->core | 68 | 0 | 68 | city 24; far 44 |
| `water` | renderer | 33 | 0 | 33 | far 33 |
| `curb` | renderer | 24 | 0 | 24 | city 24 |
| `grass` | renderer->core | 24 | 0 | 24 | city 24 |
| `sidewalk` | renderer->core | 23 | 0 | 23 | city 23 |
| `road_marking` | renderer | 23 | 0 | 23 | city 23 |
| `lane_marking_yellow` | renderer | 23 | 0 | 23 | city 23 |
| **total** | | **18,796** | **118,978** | **137,774** | |

### Classes in the table that the exported stage does not label

| id | class | rgb | source | where it comes from |
|---:|---|---|---|---|
| 0 | `unlabeled` | (0, 0, 0) | never | never in this scene |
| 1 | `sky` | (70, 130, 180) | never | never in this scene |
| 7 | `crosswalk` | (0, 250, 250) | never | never in this scene |
| 9 | `bike_lane` | (0, 230, 60) | never | never in this scene |
| 10 | `bus_lane` | (180, 80, 20) | core | core ground fill |
| 11 | `gutter` | (60, 20, 190) | core | core ground fill |
| 12 | `detectable_warning` | (200, 140, 0) | never | never in this scene |
| 13 | `plaza` | (170, 150, 70) | core | core ground fill |
| 14 | `footpath` | (230, 200, 180) | core | core ground fill |
| 19 | `car` | (0, 0, 142) | pool | actor pools |
| 20 | `bus` | (0, 60, 100) | pool | actor pools |
| 21 | `truck` | (0, 0, 70) | pool | actor pools |
| 22 | `bicycle` | (119, 11, 32) | never | never in this scene |
| 23 | `pedestrian` | (220, 20, 60) | pool | actor pools |
| 35 | `bridge` | (20, 170, 120) | never | never in this scene |
| 36 | `rail_track` | (230, 150, 140) | never | never in this scene |

## 6. Semantic uid budget

| state | uids | fits 65,533? |
|---|---:|:--:|
| as exported | 137,774 | **no** |
| `roof_structure` released (live host) | 47,368 | yes |
| also ground released (core fill) | 45,845 | yes |
| also actor pools (800 + 200 roots) | 46,845 | yes |

Ground release removes 1,523 prims / 1,523 uids: `road` 1,452, `terrain` 24, `grass` 24, `sidewalk` 23. Far-ring `terrain` (44 prims) stays labelled; the release only names tile `Ground/{Asphalt,Sidewalk,Grass,Terrain}` and `Roads/R*`.

## 7. Layers, files and textures

| path | files | USD layers | bytes |
|---|---:|---:|---:|
| `out/usd/scene.usda` | 1 | 1 | 18.0 KB |
| `out/usd/city` | 25 | 25 | 258.4 MB |
| `out/usd/trees` | 66 | 45 | 44.1 MB |
| `out/usd/furn` | 57 | 50 | 4.7 MB |
| `out/usd/far` | 47 | 45 | 180.8 MB |
| `out/usd/sim` | 2 | 1 | 19.8 MB |
| `out/usd/models` | 567 | 144 | 385.4 MB |
| `out/usd/vehicles` | 182 | 33 | 226.3 MB |
| `out/usd/walkers` | 378 | 49 | 289.2 MB |
| `out/usd/textures` | 477 | 0 | 77.4 MB |
| `out/usd/sky` | 1 | 0 | 6.4 MB |
| `out/usd/preview` | 4 | 0 | 2.7 MB |

Composition arcs, aggregated by source and destination directory:

| from | arc | to | count | target bytes |
|---|---|---|---:|---:|
| `city` | payload | `city` | 24 | 258.4 MB |
| `furn` | references | `furn/models` | 389 | 2.6 MB |
| `scene.usda` | references | `city` | 1 | 13.7 KB |
| `scene.usda` | references | `far` | 44 | 180.7 MB |
| `scene.usda` | references | `furn` | 24 | 1.8 MB |
| `scene.usda` | references | `sim` | 1 | 18.4 MB |
| `scene.usda` | references | `trees` | 24 | 1.3 MB |
| `sim` | references | `models` | 17 | 105.2 MB |
| `sim` | references | `models/peds` | 42 | 126.5 MB |
| `trees` | references | `trees/models` | 460 | 35.2 MB |

The tile layers payload rather than reference, so a tile's contents can be unloaded without removing its `/World/Tiles/T*` origin prim; the `Trees`/`Furniture` references are overlays on that same prim. `/Sim` references the recorded take, which the live host un-composes with an explicit empty `references` list in the session layer before the actor pools create their roots. The root stage does not reference `models/`, `vehicles/`, `walkers/` or `textures/` directly: `sim` references `models` and `models/peds`, the live pools reference `vehicles/` and `walkers/` at run time, and `textures/` is bound by material shader inputs.

## 8. What could not be verified

* No Kit run: uid allocation and the annotator's per-instance charge are quoted from the M0 measurements, not re-measured here.
* The actor-pool uid count is code-level (one labelled root per live vehicle/walker; 800 + 200 documented slots), not counted on a live stage.
* Texture bytes are file sizes on disk, not GPU-resident texture memory after Kit's compression.
