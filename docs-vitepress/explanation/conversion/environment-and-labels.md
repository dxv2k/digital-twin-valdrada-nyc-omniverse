---
title: Environment, materials and labels
kind: explanation
---

# Environment, materials and labels

Two conversions in this pipeline are global rather than per-object, and both are easy to mistake for details. The
**environment** is a handful of numbers — time of day, night factor, rain, clock — that the original client turns into a
sky, a sun, an exposure and a set of night materials. The **labels** are a class name attached to every drawable prim, so
that a semantic capture can turn pixels back into the 37-class table. The Omniverse path exports one fixed look and a
carefully budgeted set of labels; the live client applies neither the environment it receives nor a per-tick label
change. This page explains why, and exactly what survives.

## The original environment

The browser's environment is a table of four presets plus weather. The current day row, after the lighting rounds, is
`elev 42°, azim 128°, expo 0.62, night 0, env 0.14, sun 2.5`; golden is `15°, 205°, 0.76, 0.05, 0.20, 4.0`; dusk is
`−3°, 262°, 0.74, 0.55, 0.16, 1.0`; night is `−14°, 280°, 0.95, 1, 0.08, 1.0`
(`client/src/world/sky.js:84-129`). A row also carries the fog colour and density (`fog`, `fogD`), the urban bounce
(`bnc`), `skyGain`, and the night ambient terms; `env` is `scene.environmentIntensity`, the sky-only image-based light,
and `night` is the factor that lights windows, street lamps and headlamps. The browser's sun direction is the same
spherical construction as Unreal's, with the key described above. Fog colour and density, cloud cover,
wind, rain and snow are separate fields in the same table and the weather module. Rain is 46,000 camera-wrapped streak
quads and snow 30,000 flakes (`client/src/world/weather.js:31,168-260`).

The Unreal launcher exposes `--time day|golden|dusk|night` as the initial preset (`docs/ue-client.md:99`). The API
exposes only two of these knobs: `world.set_weather(time_of_day=..., rain=...)`, with the four preset names and
rain clamped to 0–1 (`client/src/api/bridge.js:1188-1193`). The core keeps a small env object —
`{ time_of_day, night, rain, clock }` — and sends it in the hello and in every `render.state`
(`core/api/render.mjs:349-351`). It never sends a sun vector, a sky texture, an exposure or a fog setting. Everything
else is the renderer's interpretation, which is why the same API call can produce a different image on each client.

## How the Unreal client handles it

Unreal is the client that uses the env. `ValdradaClient.cpp` here abbreviates
`ue_client/ValdradaUE/Plugins/ValdradaRender/Source/ValdradaRender/Private/ValdradaClient.cpp`. It carries its own
four-row table with the same elevations and azimuths and the
same sun-key multipliers, but its own exposure values (`1.0`, `1.2414`, `1.4`, `1.5523`), because its film curve is not
the browser's (`ValdradaClient.cpp:42-55`). `ApplyEnv` computes the sun direction as
`(cos el · sin az, sin el, −cos el · cos az)`, points the light the other way, and swaps to a moon below −1°; it scales
the intensity by `3.4 · √sin(el) · SunK`, warms the colour at golden, sets the film MID's `Expo`, recaptures the sky
light and writes the night factor into `MPC_r1c.Night`, where the city materials read lit windows and lamps
(`ValdradaClient.cpp:391-433`).

The static rig is built once in `SetupEnvironment`: a directional sun with atmosphere-lighting, a shadowless moon, a
`SkyAtmosphere`, a volumetric cloud actor with a simple cloud material, a real-time captured `SkyLight`, and a post
process volume with manual exposure, no motion blur/grain/vignette/flares, Lumen quality overrides and the
`M_bx_film` grade (`ValdradaClient.cpp:303-380`). A replayed take can add `sun`, `film`, `fog`, `atmosphere`,
`aerial` and `skylight_realtime` blocks, which `ApplyEnvLook` applies over the preset
(`ValdradaClient.cpp:448-547`). Rain is not drawn; the plugin never reads the field
(`docs/specs/omniverse-ue5-parity.md:154`, pre-M2 document).

## What the Omniverse export carries

The exported stage has one sun and one dome. `compose_scene.py` defines `/Sun` as a `DistantLight` at intensity 3,
exposure 8.3, angle 1.2°, rotated `(−50, 30, 0)`, and `/Sky` as a `DomeLight` at intensity 600 that Kit's RTX renderer
ignores (`tools/usd/compose_scene.py:54-56`). The sky image is produced separately: `hdr_to_exr.py` reads the client's
Poly Haven `kloofendal_48d_partly_cloudy_puresky.hdr`, resizes it to 2048 × 1024, applies a hard
`np.minimum(image, 20)` — the sun disc reaches about 75,000, and the scene has a separate sun — and writes a 6.7 MB
EXR (`tools/usd/hdr_to_exr.py:21-29`). This is a clamp over every HDR value, not a masked sun-disc edit; it is why the
dome carries sky colour but no sun energy.

The live client's `setup_look` is the only place the look is authored, and it runs once before the first state:

- it deactivates `/Sky`;
- it creates `/Env` as a `DomeLight` of intensity 1500, colour `(1.0, 0.93, 0.82)`, with the EXR as a latlong texture;
- it overwrites the sun's intensity to 3, exposure 8.3, angle 1.2° and colour `(1.0, 0.92, 0.80)` — the rotation stays
  the one `compose_scene.py` authored;
- it sets ACES tonemapping, ambient occlusion at a 150 m ray length, fog off, anti-aliasing off, DLSS off, and disables
  the viewport's render product.

All of that is `tools/usd/omniverse/valdrada_omni/scene.py:499-567`. There is no later call that changes it.

Materials are the other half of the look, and the export's material set is deliberately static. The 24-tile stage has
17,124 `Material` prims and 55,601 `Shader` prims, almost all `UsdPreviewSurface` graphs with baked sRGB textures; the
glTF clearcoat, sheen, transmission and anisotropy channels are dropped, as are the client's dirt and snow layers
(`tools/usd/omniverse/usd_census.md:25-35`; [Asset translation](/explanation/conversion/assets)). The whole stage is
99,008 prims and 16,461,032 triangles, with 1,400 image files (445.9 MB) under `out/usd`
(`usd_census.md:6-35`). The night look of the
browser is not a texture but material parameters driven by `ENV.night`/`MPC_r1c.Night`; the exported graphs have no
parameter for it, which is why the live client's night factor cannot light a window even if it were applied. The only
material state the live client changes is the actors' paint and lamp `displayColor`, and that is a per-actor write, not
an environment parameter.

The env object is still parsed. `ActorTable.apply_state` stores `state.env` (`actors.py:384-389`), and the host prints
the hello's `time_of_day`, `night` and `rain` once (`kit_host.py:93-95`). Nothing applies it. The consequence is exact
and worth stating without hedging: **day, golden, dusk, night and rain do not change the stage's look**. It has one sky,
one fixed sun, one ACES grade and no night material layer, so the night factor cannot light a window and the rain value
cannot create a particle. The one env-derived value that can reach pixels is the core's own lamp byte: the recorder sets
head and tail lamps above a night factor of 0.35, so an actor that spawns under a night preset can arrive with its lamps
on. That is an actor state, not a stage light, and it is subject to the live client's first-draw lamp behaviour. The pre-M2 parity document records this as M3 work, not as a bug: the environment is "parsed and
stored, never applied" (`docs/specs/omniverse-ue5-parity.md:96`, pre-M2 document).

![Six browser environments of the same corner](/img/conv/live-browser-weather.jpg)

*`docs/assets/guide/weather.jpg`, the browser client's six weather/time-of-day panels of one intersection: clear day,
golden hour, dusk, overcast wet dusk, daytime rain and night rain. Notice the changing sky colour, shadow length,
lit windows, wet road and umbrellas. These are six different images from one scene because the browser applies the
preset and the weather; the Omniverse stage below has no equivalent switch.*

![The one static look in the live Omniverse client](/img/conv/live-om-sky.jpg)

*`out/showcase/rgb_2.png` from the 2026-12-05 showcase run (`valdrada_omni/showcase.py`, view 2): an eye-level sidewalk
view with a blue, lightly cumulus sky and a shaded right side. This is the exported dome and the fixed sun. No API
time-of-day or rain value changes it; the image is a day frame because the stage was built as a day frame.*

![The exported environment pipeline](/diagrams/conv-env-pipeline.svg)

*Notice that the browser's four presets become one four-field message, which Unreal expands back into a sky, a sun,
a grade and a night material parameter, while Omniverse stores the message and builds its look once from constants. The
right-hand column is the reason a `set_weather` call is a no-op on Omniverse today.*

## The label source

The project's class table is 37 rows in the browser's semantic renderer,
`client/src/perception/segRender.js:56-94`: `unlabeled` 0 through `rail_track` 36, each with a name, an RGB and an
`isthing` flag. The same table is served to renderers in the protocol's hello. `label_semantics.py` parses those rows
from the JavaScript, validates that the ids are exactly 0..36 with no duplicate names, and writes them verbatim to
`tools/usd/omniverse/semantic_classes.json` (`tools/usd/label_semantics.py:120-160`). The JSON is the table the live
client reads for actor classes and for the class id of a label pixel; the stage's own labels are authored as strings.

The authoring mechanism is the Omniverse `SemanticsAPI` instance `Semantics`:

```text
prepend apiSchemas = ["SemanticsAPI:Semantics"]
custom string semantic:Semantics:params:semanticType = "class"
custom string semantic:Semantics:params:semanticData = "<class name>"
```

usd-core does not ship the schema, so the API list op and the two attributes are authored directly
(`label_semantics.py:163-215`). Rooftop prims also get a second instance named `Roof` with type `roof` and data
`rooftop` or `rooftop_equipment`, which keeps the existing rooftop-highlight tooling alive. The pass is idempotent: it
only authors differing values, removes stale instances from prims that no longer map, and does not save an unchanged
layer.

## The mapping rules

The mapping is a pure function of the prim path, the prim's kind name and its zone. It is deliberately a port of the
browser's own rules (`segRender.js` `MATID_CLASS` and `POOL_EXACT`), not an interpretation of what a prim looks like.

**City layer.** `/Tile/Buildings/B####` and `B####_Store` → `building`; `Roof_*` → `building` plus the `Roof`
instance `rooftop`; `/Tile/Roads/R####` → `road`; `/Tile/Ground/Asphalt` → `road`, `Sidewalk` → `sidewalk`, `Curb` →
`curb`, `PaintWhite` → `road_marking`, `PaintYellow` → `lane_marking_yellow`, `Grass` → `grass`, `Terrain` → `terrain`;
`/Tile/RoofClutter/I_*` and every prototype it draws → `roof_structure` plus `rooftop_equipment`; `/Tile/_Prototypes/*`
→ `roof_structure` (`label_semantics.py:246-285`). Unmatched children are reported, not guessed.

**Trees and furniture.** Every tree instancer and prototype → `vegetation`. Furniture is classed by the part of its name
before the first underscore (`label_semantics.py:303-321`):

| furniture kind | class | furniture kind | class |
|---|---|---|---|
| `signalmast` | `traffic_signal` | `signalped` | `pedestrian_signal` |
| `lampcobra` | `street_light` | `hydrant` | `hydrant` |
| `streetsign`, `signpole` | `street_sign` | `busshelter`, `foodcart` | `bus_shelter` |
| `subwayentrance` | `subway_entrance` | `scaffold`, `viaductpier` | `scaffold` |
| `awning`, `stoop`, `fireescape`, `standpipe` | `building_appurtenance` | bench, bikerack, cone, dumpster, linknyc, litter, mailbox, newsbox | `street_furniture` |

**Far ring.** `/Far/Walls/*` and `/Far/Roofs/*` → `building`; `/Far/Terrain/*` → `terrain`; `/Far/Water/*` →
`water` (`label_semantics.py:323-330`).

**Coverage.** Every drawable prim (a Gprim or a PointInstancer) is classified as labelled on itself, covered by a
labelled ancestor, or a gap; the pass prints the gaps by path pattern and the ancestors that cover the rest
(`label_semantics.py:349-390`). Labelling a PointInstancer labels every instance it draws, which is exactly what the
uid table charges for.

The measured result on the 24-tile stage is 18,796 labelled prims, 118,978 PointInstancer instances and 21 of the 37
classes present. The largest carriers are:

| class | labelled prims | instances | uids |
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

The full histogram, and the classes that never occur, are in `tools/usd/omniverse/usd_census.md:140-205`. The eight
rows that never appear in this scene include `crosswalk`, `bike_lane`, `detectable_warning`, `bicycle`, `bridge` and
`rail_track`; `bus_lane`, `gutter`, `plaza` and `footpath` can only come from the core's ground fill, and the four actor
classes (`car`, `bus`, `truck`, `pedestrian`) from the live pools.

## The uid budget

Kit's `SdStageSemanticInstanceMapping` allocates a semantic uid per labelled prim **and per instance of a labelled
PointInstancer**, in a uint16 space up to `0xFFFD` = 65,533. The exported stage needs 137,774 uids — 18,796 prims plus
118,978 instances — so an unfitted stage produces no label map at all and the product's annotator writes nothing. The
live host therefore releases labels, largest class first, until the stage fits
(`tools/usd/omniverse/valdrada_omni/scene.py:189-215,440-497`):

| state | uids | fits? |
|---|---:|---|
| as exported | 137,774 | no |
| `roof_structure` released | 47,368 | yes |
| tile ground labels also released | 45,845 | yes |
| actor pools added (800 vehicle + 200 walker roots) | 46,845 | yes |

The roof release drops 314 prims and 90,406 uids; a prim that resists `RemoveAPI` is deactivated so the table really
shrinks. The measured pass took 11.6 s for the whole stage (`README_M0.md:200-203`). The reserve is 4,096 uids below
the 65,533 limit, and the budget the host aims at is 61,437 (`scene.py:189-190`).

The ground release is a different decision, not an overflow fix. The export labels `/Tile/Ground/Asphalt`, `Sidewalk`,
`Grass`, `Terrain` and `/Tile/Roads/R*` with the renderer's own classes; the live host removes exactly those labels in
the session layer, 1,523 prims and 1,523 uids, so that the core can fill the ground from the simulation's surface query
(`scene.py:275-368`). `Curb`, `PaintWhite` and `PaintYellow` keep their labels because the core has no class for them.
The core's fill maps its finer surface kinds — asphalt, sidewalk, bus lane, gutter, brick, plaza, path, gravel, grass,
terrain — to ids 3, 4, 10, 11, 13, 14, 16 and 15 at a 0.3 m tolerance, using the semantic capture's depth plane. The
core's default for `renderer: "omniverse"` is to fill, so a hello that omits the field gets the fill; the opt-out flag
rewrites the hello with `ground_classes: "renderer"` and the core then fills nothing
(`core/api/render.mjs:45-65,97-245`; `scene.py:327-368`).

![The mapping rules and the uid budget](/diagrams/conv-env-labels.svg)

*Notice that the mapping is a small tree of path rules, while the budget is a bar chart dominated by one class. Releasing
`roof_structure` is what makes the stage usable; releasing the ground is what lets the simulation own the finer surface
classes. The actor pools add a thousand roots on top and still fit.*

## Actor labels and instance codes

The live pools label their own prims. A vehicle root gets `SemanticsAPI:Semantics` with the class name from the
kind-name rule — `bus` only for the literal `bus`/`minibus` kinds, `truck` for names containing the truck words, `car`
otherwise (`pools.py:52-72,485-513`) — plus `valdrada:key` and a second instance `ValdradaKey` whose data is
`veh:<kind>:api<id>` for an API actor or `veh:<kind>:<id>` for the core's own. A walker root gets `pedestrian` and
`ped:api<id>` / `ped:<id>` (`walker_pool.py:477-511`). The second instance costs no extra annotator or render pass, and it
gives every actor root a stable key for instance segmentation.

`labels.py` is the consumer of that identity, not a converter. It maps a Replicator instance uid to the prim path's
owning actor root (so a wheel or a jacket carries the vehicle's or walker's code), leaves static scenery as 0, allocates
label ids sequentially in first-seen order per session, and encodes the instance plane with
`code = id * 3,635,641 mod 2^24` (`tools/usd/omniverse/valdrada_omni/labels.py:1-30,364-418`). The labels block it
builds has the shape Unreal returns, including the camera, classes and counts. It **has been served since M2**: the live
client advertises all five outputs (`capture.py:30`; `kit_host.py:48,526`) and the instance plane and label rows are
produced from the same cached render product as RGB, depth and semantic (`README_M2.md`). Amodal is off by default —
no amodal fields are emitted — and is enabled only when the host runs `kit_host.py --amodal-cuboid`.

![The semantic pass from the M2 labels spike](/img/conv/live-om-semantic.jpg)

*`out/spikes/m2_labels/segmentation/semantic.png`, the M2 labels spike's semantic plane: flat class colours over the
avenue, with purple road, magenta sidewalk, grey buildings, olive vegetation, navy cars and orange signal poles. The
values come from the export's `Semantics` labels for the static scene and from the pools for the actors. No legend is
drawn; the class ids are the 37-row table.*

## What is lost, approximated or ignored

**Environment.**

- Time of day, night, rain and the env clock are stored and never applied on the live Omniverse client. The image is one
  fixed look. There is no exposure control from the API, no moon, no cloud shadows, no wet road and no rain particles.
  The night factor survives only through the core's actor lamp bits.
- The night factor cannot light windows or lamps because the exported materials have no night layer. The live
  client's vehicle lamps are a separate mechanism and do change at spawn, but their refresh after a first draw is
  unmeasured.
- Take replay env fields (`sun`, `film`, `fog`, `atmosphere`, `aerial`, `skylight_realtime`) are not read, so a
  replayed take's lighting cannot be reproduced on Omniverse.
- The `view` block is ignored by design: there is no window camera to move.
- The stage has one sky, chosen by the exporter from a Poly Haven HDR; the browser's HDRI library and analytic sky are
  not converted.

**Labels.**

- `roof_structure` is released at run time: 314 prims and 90,406 uids, including all rooftop AC and vent instances,
  render as class 0. The geometry stays; the label does not.
- The ground's renderer labels are released and re-filled by the core. That recovers gutter, bus lane, plaza and
  footpath, but not `crosswalk`, `bike_lane` or `detectable_warning`, which the core's surface kinds do not define.
  The tile paint soup is one white marking, not separate crosswalk bars.
- 21 of 37 classes occur in this stage. The rest are either actor classes (from the pools), ground classes (from the
  fill), or absent from the scene.
- The labels are per prim or per PointInstancer instance, so a labelled instancer's whole instance list consumes uids.
  That is the reason for the budget, and the reason a merged class-only export is proposed but not implemented
  (`tools/usd/omniverse/uid_census.md:1-60`).
- `labels.py`'s instance plane and label rows are served since M2; only pool actor roots receive codes, so static
  scenery is class 0. Amodal fields stay off unless the host runs `--amodal-cuboid`.
- The export's labels are authored as strings and class names, not ids; the id mapping is the JSON table. A consumer
  that uses a different table will disagree with the core.

::: warning Unverified
No Kit run was made for this page. The uid counts and the 11.6 s release time are the repository's host and M0
measurements (`usd_census.md`, `uid_census.md`, `README_M0.md`), not a fresh measurement. Whether Kit allocates exactly
one uid per PointInstancer instance in a given build is the documented behaviour the budget relies on; the M0 overflow
is the evidence that it does. The visual statement "rooftop equipment renders as class 0 after the release" follows
from the release removing the label; it was not verified pixel-by-pixel here.
:::

## Why the environment is baked and the labels are not

The environment is a property of the **whole stage** and the protocol carries it as four scalars. Baking a sky, a sun and
a grade into the export is the only thing a static USD stage can do without a renderer-side controller; applying four
scalars per tick would require a sky model, a sun rig, a material night layer and a post-process stack on the Omniverse
side, none of which the export contains. The trade is honest: one reproducible look, no weather variation.

Labels are the opposite. They are per prim, they are authored once, and the hard constraint is not authoring effort but
Kit's uid table. The converter therefore authors the full mapping and the live host releases what does not fit. That is
why a stage can be semantically correct in its layers and still lose classes in an image: the budget is a runtime
property, not an export property.

The two decisions meet in the dataset. A semantic capture from Omniverse today is a day-lit, single-sky image with the
actor classes and the core's ground classes, a released roof class, and — since M2 — an instance plane and label rows
for the pool's road users, with static scenery as class 0 and no amodal fields unless `--amodal-cuboid` is on. That is
enough for a class-only dataset and for a road-user instance dataset; it is not enough for a time-of-day dataset or
for per-instance scenery identity. Stating that plainly is more useful than calling the export "complete" because
every layer opened.
