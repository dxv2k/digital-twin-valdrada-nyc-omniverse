---
title: Environment, materials and labels
kind: explanation
---

# Environment, materials and labels

The core sends the renderer a four-value environment object with every `render.state`, and the renderer turns it into a
sun, a sky dome, an exposure and night lighting on the open USD stage. Every drawable prim of the stage also carries a
class name written by `export/label_semantics.py`, and the renderer turns those names into the class plane of a
semantic capture. This page covers both.

## Environment

```mermaid
flowchart LR
  S["script<br/>world.set_weather(time_of_day, rain)"] --> C["core<br/>sky.apply() sets mode and night"]
  C -- "render.state env:<br/>time_of_day, night, rain, clock" --> E["env.py EnvApplier"]
  E --> L["/Sun, /Moon, /Env dome<br/>session layer"]
  E --> N["night.py<br/>window emission, 64 lamps, 12 beams"]
  E --> X["ExposureController<br/>per capture"]
```

`world.set_weather(time_of_day=..., rain=...)` accepts `day`, `golden`, `dusk` or `night` and rain from 0 to 1
(`sim/api/bridge.js`). The core keeps `{ time_of_day, night, rain, clock }`: the night factor is fixed per preset
(`NIGHT_OF` in `core/sim/world.mjs`: 0, 0.05, 0.55, 1) and `clock` is the simulation time in seconds. It sends no sun
vector, sky image, exposure or fog value.

`EnvApplier.apply()` (`renderer/valdrada_omni/env.py`) runs on the hello and on every state, before the actors
are drawn. It compares the new preset with the old one and writes only what changed. Per preset it writes:

| Preset | Night factor | Sun elevation / azimuth | Sun intensity (lux) | Dome texture | Dome intensity | Base EV | Meter key | EV range |
|---|---:|---|---:|---|---:|---:|---:|---|
| day | 0 | 42° / 128° | 945.6 | `partly_cloudy_clamped.exr` | 1500 | 0 | 0.15 | −2 to 3 |
| golden | 0.05 | 15° / 205° | 941.0 | `golden_clamped.exr` | 375 | 0.31 | 0.13 | −2 to 2.5 |
| dusk | 0.55 | −3° / 262° | sun off, moon on | `dusk_clamped.exr` | 270 | 0.49 | 0.09 | −1.5 to 2 |
| night | 1 | −14° / 280° | sun off, moon 5.44 | `night_glow.exr` | 1500 | 0.63 | 0.06 | −1 to 1.5 |

Sun intensity is `136 × 3.4 × sqrt(sin(elevation)) × sunk` with `sunk` 2.5, 4, 1, 1; the sun is active only above −1°
elevation, and below it the moon takes over at 45° elevation opposite the sun's azimuth. The four domes are
equirectangular EXR files in `out/usd/sky/`, built by `export/sky_presets.py`. The day dome comes from
`kloofendal_48d_partly_cloudy_puresky.hdr` resized to 2048 × 1024 by `export/hdr_to_exr.py`, with every value clamped
to 20 because the sun disc reaches about 75,000 and the stage has its own sun. A missing texture falls back to a plain
dome of intensity 2.0 and a log line.

Changing preset costs about 133 ms at the median (149 ms maximum), because Kit re-syncs the 4,498 shader prims behind
the night overlay (`docs/reports/README_M3.md`). An unchanged state writes nothing.

![The four presets, one avenue view, rendered at runtime from the core's env](/img/m3/m3-presets-2x2.jpg)

*`check_m3.py` acceptance run of 2026-12-07 (1280 × 720): day, golden, dusk, night.*

### Night

`night.py` reads `env.night` (N) and writes three things into an overlay layer that is added to the session layer:

| Part | Count | What N does |
|---|---:|---|
| facade and storefront window emission | 4,498 material slots in `out/usd/night/block_night.usda` | scales the emissive texture scale by `0.4 × N` |
| street lamps | 64 `SphereLight`, picked by distance to the capture camera | intensity = candela × 500 × N, off below N = 0.06 |
| vehicle headlamp beams | 12 `DiskLight` cones on the nearest moving vehicles | intensity = 3600 cd × 2000 × N, off below N = 0.35 |

The lights are created once at zero intensity; later captures only write intensity and transform. The gains 500 and 2000
are calibrations to Kit's radiance units (`docs/reports/README_M3.md`, section 2). A vehicle's own lamp lenses follow its `lamps` byte
(see [Actors](/explanation/conversion/actors)). The overlay is build output: `export/night_windows.py` regenerates
it. The whole-city stage has no window overlay; its lamps are baked into the export.

### Exposure

`ExposureController` meters each capture group separately. Kit 106.5 has no per-camera exposure schema, so the controller
writes the global `/rtx/post/tonemap/exposureTime` immediately before each capture's render step; captures are
serialised through one camera, so the value acts per camera.

1. Before the step: camera EV = preset base EV + the group's metered EV + the request's `exposure.compensation`.
2. After the step: take the median luma of the RGB just read; step = `log2(key / median)`, clamped to ±2 EV and
   ignored below ±0.1; new EV = old EV + step, clamped to the preset's range.
3. After a camera cut (a move over 3 m or a turn over 10°), up to 4 extra render and meter passes run first.

`exposure.mode = "manual"` skips step 2.

### What is not drawn

| Input | Handling |
|---|---|
| `rain` | parsed, recorded in the report, not drawn: no wet road, no particles |
| `clock` | stored, not used |
| `view` block of a replay | ignored; there is no window camera |
| clouds, atmosphere model, lens flare | none; the four presets are fixed points, not a continuous time of day |

A replayed take can add `sun`, `film`, `fog`, `aerial`, `atmosphere` and `skylight_realtime` blocks to `env`. The film
grade, vignette, grain and distance fog are applied; fog in-scatter, volumetric fog, `atmosphere.mie_g`,
`multi_scattering`, `ground_albedo` and `skylight_realtime` are reported as unsupported in the env report
(`docs/reports/README_M3.md`, section 8). `dome_k` for golden (0.25) and dusk (0.18) was fitted on four views.

## Materials

The stage's materials are fixed at export time. The 24-tile stage has 17,124 `Material` prims and 55,601 `Shader` prims,
almost all `UsdPreviewSurface` networks with baked sRGB textures (`docs/reports/usd_census.md`). Glossy
clear-coat, sheen, transmission and anisotropy channels of the source glTF files are not exported. The night look is not
a material parameter of the base graphs, which is why the window emission is a separate overlay. Vehicle paint is
per actor, not per environment ([Actors](/explanation/conversion/actors)).

## Labels

```mermaid
flowchart LR
  J["semantic_classes.json<br/>37 classes"] --> A["label_semantics.py<br/>writes SemanticsAPI on prims"]
  A --> U["out/usd layers<br/>18,796 labelled prims"]
  U --> B["scene.py fit_semantic_budget()<br/>session layer: releases labels"]
  B --> K["Replicator annotators<br/>semantic + instance"]
  K --> Q["class_u8 plane + labels block"]
  Q --> G["core ground fill<br/>pixels still class 0"]
```

### The class table

`renderer/semantic_classes.json` is the only definition of the classes: 37 rows `id, name, rgb, isthing`,
`unlabeled` (0) to `rail_track` (36). The core serves it to renderers in `render.hello` and to scripts as
`world.get_semantic_classes()`; `label_semantics.py` and the renderer read the same file.

### Authoring

`label_semantics.py` runs over every layer under `out/usd/{city,trees,furn,far}` and writes the Omniverse
`SemanticsAPI` instance `Semantics` on each mapped prim. usd-core does not ship the schema, so the API list and the two
attributes are written directly:

```text
prepend apiSchemas = ["SemanticsAPI:Semantics"]
custom string semantic:Semantics:params:semanticType = "class"
custom string semantic:Semantics:params:semanticData = "<class name>"
```

Rooftop prims get a second instance `Roof` (type `roof`, data `rooftop` or `rooftop_equipment`) for
`highlight_roofs.py`. The script writes only values that differ, removes stale instances, and does not save an unchanged
layer.

| Prims | Class |
|---|---|
| `/Tile/Buildings/B####`, `B####_Store`, `Roof_*` | `building` |
| `/Tile/Roads/R####`, `/Tile/Ground/Asphalt` | `road` |
| `Ground/Sidewalk`, `Curb` | `sidewalk`, `curb` |
| `Ground/PaintWhite`, `PaintYellow` | `road_marking`, `lane_marking_yellow` |
| `Ground/Grass`, `Terrain` | `grass`, `terrain` |
| `/Tile/RoofClutter/I_*` and the prototypes they draw, `/Tile/_Prototypes/*` | `roof_structure` |
| every tree instancer and prototype | `vegetation` |
| `/Far/Walls/*`, `/Far/Roofs/*` | `building` |
| `/Far/Terrain/*`, `/Far/Water/*` | `terrain`, `water` |

Furniture takes its class from the kind name before the first underscore:

| Furniture kind | Class |
|---|---|
| `signalmast` | `traffic_signal` |
| `signalped` | `pedestrian_signal` |
| `lampcobra` | `street_light` |
| `hydrant` | `hydrant` |
| `streetsign`, `signpole` | `street_sign` |
| `busshelter`, `foodcart` | `bus_shelter` |
| `subwayentrance` | `subway_entrance` |
| `scaffold`, `viaductpier` | `scaffold` |
| `awning`, `stoop`, `fireescape`, `standpipe` | `building_appurtenance` |
| `bench`, `bikerack`, `cone2`, `dumpster`, `linknyc`, `litter`, `mailbox`, `newsbox` and any other | `street_furniture` |

Prims that match no rule are reported, not guessed. The script also counts every drawable prim as labelled itself,
covered by a labelled ancestor, or a gap, and prints the gaps.

Result on the 24-tile stage (`docs/reports/usd_census.md`): 18,796 labelled prims, 118,978 `PointInstancer` instances, 21 of the 37
classes present.

| Class | Labelled prims | Instances | uids |
|---|---:|---:|---:|
| `roof_structure` | 314 | 90,092 | 90,406 |
| `building` | 14,728 | 0 | 14,728 |
| `vegetation` | 920 | 10,376 | 11,296 |
| `building_appurtenance` | 379 | 7,787 | 8,166 |
| `traffic_signal` | 92 | 2,964 | 3,056 |
| `street_light` | 46 | 2,728 | 2,774 |
| `street_furniture` | 278 | 1,574 | 1,852 |
| `street_sign` | 85 | 1,684 | 1,769 |
| `hydrant` | 120 | 1,355 | 1,475 |
| `road` | 1,452 | 0 | 1,452 |
| `pedestrian_signal` | 40 | 70 | 110 |

Classes that do not occur in this stage: `crosswalk`, `bike_lane`, `detectable_warning`, `bicycle`, `bridge`, `rail_track`.
`bus_lane`, `gutter`, `plaza` and `footpath` come only from the core's ground fill; `car`, `bus`, `truck` and
`pedestrian` come only from the actor pools. The complete histogram is in `docs/reports/usd_census.md`.

### The uid budget

Kit's `SdStageSemanticInstanceMapping` gives every labelled prim, and every instance of a labelled `PointInstancer`, a
`uint16` uid, and stops at `0xFFFD` = 65,533. When the stage needs more, Kit produces no label map and the product's
annotators write nothing, so RGB, depth and semantic frames come back empty. The 24-tile stage needs 137,774 uids
(18,796 prims + 118,978 instances).

`scene.fit_semantic_budget()` (`valdrada_omni/scene.py`) runs at stage open and releases labels in the session layer,
largest class first, until the total is at most 65,533 − 4,096 = 61,437 (the 4,096 are reserved for actors and
probes). A label is released with `RemoveAPI`; a prim that resists is deactivated. The exported layers are not changed.

| State | uids | Fits 65,533 |
|---|---:|---|
| as exported | 137,774 | no |
| `roof_structure` released (314 prims) | 47,368 | yes |
| tile ground labels also released (1,523 prims) | 45,845 | yes |
| plus 800 vehicle and 200 walker pool roots | 46,845 | yes |

The release of `roof_structure` took 11.6 s on the whole stage (`docs/reports/README_M0.md`); rooftop AC and vent instances keep
their geometry and render as class 0.

Whole-city stages (`--stream`) use a different rule: `city_full_to_usd.py --label-policy class` (the default) writes one
class-only carrier per class per tile, and the renderer recreates the render product, which empties the table, when
it reaches 44,000 entries (`stream.py`, `TABLE_RECYCLE`). See [How the whole city loads in
Omniverse](/explanation/omniverse-streaming).

### Ground classes

The export labels `Ground/{Asphalt,Sidewalk,Grass,Terrain}` and `Roads/R*` with coarse classes. The renderer removes
exactly those labels in the session layer (1,523 prims: road 1,452, terrain 24, grass 24, sidewalk 23), so the core can
fill those pixels from the simulation's surface (`core/api/render.mjs`):

1. The renderer's hello does not set `ground_classes`, so the core's default for `omniverse` applies: fill. The core
   then asks for the depth plane with every semantic capture.
2. After the capture, each pixel still at class 0 is unprojected with the depth plane to a ground point.
3. The streamer's surface query returns the surface kind there. A pixel more than 0.3 m from that surface keeps class 0.
4. The kind is mapped to a class: asphalt 3 (`road`), sidewalk 4, busred 10 (`bus_lane`), gutter 11, brick and plaza 13
   (`plaza`), path and gravel 14 (`footpath`), grass 16, measured terrain 15.

`Curb`, `PaintWhite` and `PaintYellow` keep their labels because the surface query has no class for them.
`--renderer-ground-labels` (or `VALDADA_RENDERER_GROUND_LABELS=1`; the spelling `VALDADA`, not `VALDRADA`, is what `scene.py` reads) keeps the export's labels and sends
`ground_classes: "renderer"`; the core then fills nothing.

### Actor labels and instance codes

The pools label their own prims. A vehicle root gets class `bus` for the kinds named `bus` and `minibus`, `truck` for
names containing `sprinter`, `ambulance`, `van`, `truck`, `firetruck`, `carlacola` or `cybertruck`, and `car` for
everything else; a walker root gets `pedestrian`. A second instance `ValdradaKey` and the attribute `valdrada:key` hold
`veh:<kind>:api<id>` for an API vehicle, `veh:<kind>:<id>` for an ambient one, and `ped:api<id>` or `ped:<id>` for
walkers.

`labels.py` builds the instance plane from the `instance_id_segmentation_fast` annotator on the same render product as
RGB, depth and semantic:

1. The annotator returns one Kit instance uid per pixel and a uid → prim path map.
2. Each uid is resolved to the nearest ancestor that is an actor root, so a wheel or a jacket carries the vehicle's or
   walker's label. Static scenery and sky become 0.
3. Label ids are allocated one per actor in first-seen order, kept for the session by key.
4. The plane stores `code = id × 3,635,641 mod 2^24` as RGB; a reader recovers `id = code × 5,029,001 mod 2^24`.
5. The labels block has one row per visible actor: `id`, `code`, `class_id`, `class`, `key`, box, area, truncation.

Static scenery has class only and no per-object id. Amodal fields are off unless the host runs with `--amodal-cuboid`.

![The class plane of a semantic capture over the avenue](/img/conv/live-om-semantic.jpg)

*`out/spikes/m2_labels/segmentation/semantic.png`: flat class colours for the static scene from the stage's labels and
for actors from the pools.*

## What is lost

| Item | Effect |
|---|---|
| `roof_structure` released at run time | 90,406 uids of rooftop equipment render as class 0 |
| crosswalk, bike lane, detectable warning | not produced; the tile paint is one white marking and the core's surface kinds have no such class |
| per-object ids for scenery | none; labelled instancers would use up the uid table |
| labels are class names in USD, ids in JSON | a consumer with a different table disagrees with the core |
| rain, clouds, continuous sun path | not drawn |

::: warning Where the statements come from
The label statements on this page come from the repository's host measurements (`docs/reports/usd_census.md`, `docs/reports/uid_census.md`,
`docs/reports/README_M0.md`), not from a new Kit run. The environment statements come from `check_m3.py` and `docs/reports/README_M3.md`
(47 passed, 0 failed, 3 skipped on the final code).
:::
