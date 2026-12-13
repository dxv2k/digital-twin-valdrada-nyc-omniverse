---
title: Environment, materials and labels
kind: explanation
---

# Environment, materials and labels

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

Two conversions in this pipeline are global rather than per-object, and both are easy to mistake for details. The
**environment** is a handful of numbers — time of day, night factor, rain, clock — that the original client turns into a
sky, a sun, an exposure and a set of night materials. The **labels** are a class name attached to every drawable prim, so
that a semantic capture can turn pixels back into the 37-class table. The Omniverse path exports a base stage, a per-preset sky set and an overlay night layer, and its live client applies
the environment it receives since M3 (presets, exposure, night emission); rain is still not drawn. The label side stays
authored once. This page explains how that split works, and exactly what survives.

## The original environment

The browser's environment is a table of four presets plus weather. The current day row, after the lighting rounds, is
`elev 42°, azim 128°, expo 0.62, night 0, env 0.14, sun 2.5`; golden is `15°, 205°, 0.76, 0.05, 0.20, 4.0`; dusk is
`−3°, 262°, 0.74, 0.55, 0.16, 1.0`; night is `−14°, 280°, 0.95, 1, 0.08, 1.0`
(`sim/world/sky.js:84-129`). A row also carries the fog colour and density (`fog`, `fogD`), the urban bounce
(`bnc`), `skyGain`, and the night ambient terms; `env` is `scene.environmentIntensity`, the sky-only image-based light,
and `night` is the factor that lights windows, street lamps and headlamps. The browser's sun direction is the same
spherical construction as Unreal's, with the key described above. Fog colour and density, cloud cover,
wind, rain and snow are separate fields in the same table and the weather module. Rain is 46,000 camera-wrapped streak
quads and snow 30,000 flakes (`sim/world/weather.js:31,168-260`).

The Unreal launcher exposes `--time day|golden|dusk|night` as the initial preset (`docs/ue-client.md:99`). The API
exposes only two of these knobs: `world.set_weather(time_of_day=..., rain=...)`, with the four preset names and
rain clamped to 0–1 (`sim/api/bridge.js:1188-1193`). The core keeps a small env object —
`{ time_of_day, night, rain, clock }` — and sends it in the hello and in every `render.state`
(`core/api/render.mjs:349-351`). It never sends a sun vector, a sky texture, an exposure or a fog setting. Everything
else is the renderer's interpretation, which is why the same API call can produce a different image on each client.

## How the Unreal client handled it (removed; reference)

The Unreal client is not part of this branch; its plugin source went with it. It was the first client to apply the
whole env block, and the Omniverse mapping was derived from it. Its `ValdradaClient.cpp` carried its own four-row table with the same elevations and azimuths and the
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
(`docs-vitepress/specs/omniverse-ue5-parity.md:154`, pre-M2 document).

## What the Omniverse export carries

The exported stage has one sun and one `/Sky` dome prim. `compose_scene.py` defines `/Sun` as a `DistantLight` at intensity 3,
exposure 8.3, angle 1.2°, rotated `(−50, 30, 0)`, and `/Sky` as a `DomeLight` at intensity 600 that Kit's RTX renderer
ignores (`tools/usd/compose_scene.py:54-56`). The sky image is produced separately: `hdr_to_exr.py` reads the client's
Poly Haven `kloofendal_48d_partly_cloudy_puresky.hdr`, resizes it to 2048 × 1024, applies a hard
`np.minimum(image, 20)` — the sun disc reaches about 75,000, and the scene has a separate sun — and writes a 6.7 MB
EXR (`tools/usd/hdr_to_exr.py:21-29`). This is a clamp over every HDR value, not a masked sun-disc edit; it is why the
dome carries sky colour but no sun energy.

For M0–M2, the live client's `setup_look` is the only place the look is authored, and it runs once before the first state:

- it deactivates `/Sky`;
- it creates `/Env` as a `DomeLight` of intensity 1500, colour `(1.0, 0.93, 0.82)`, with the EXR as a latlong texture;
- it overwrites the sun's intensity to 3, exposure 8.3, angle 1.2° and colour `(1.0, 0.92, 0.80)` — the rotation stays
  the one `compose_scene.py` authored;
- it sets ACES tonemapping, ambient occlusion at a 150 m ray length, fog off, DLSS off, and disables the viewport's render product. Anti-aliasing is
  set separately by `--aa`, whose default is now FXAA; the milestone measurements (M0 to M2) were taken with it off.

All of that is the M0–M2 path in `scene.py`. M3 changes the contract: with env enabled, `setup_look(..., env=)` stops
hard-coding the sun's rotation/intensity/colour and the dome colour, and `env.py` owns them from the core's state. The
stage now carries four clamped EXRs (`partly_cloudy_clamped.exr`, `golden_clamped.exr`, `dusk_clamped.exr`,
`night_glow.exr`, built by `tools/usd/sky_presets.py`) and a prebuilt night overlay. `EnvApplier.apply` runs on the
hello and every state, before the actor draw, and writes only changed values. A missing preset texture falls back to a
plain dome at intensity 2.0 with the preset colour and logs the fallback.

Materials are the other half of the look, and the export's material set is deliberately static. The 24-tile stage has
17,124 `Material` prims and 55,601 `Shader` prims, almost all `UsdPreviewSurface` graphs with baked sRGB textures; the
glTF clearcoat, sheen, transmission and anisotropy channels are dropped, as are the client's dirt and snow layers
(`tools/usd/omniverse/usd_census.md:25-35`; [Asset translation](/explanation/conversion/assets)). The whole stage is
99,008 prims and 16,461,032 triangles, with 1,400 image files (445.9 MB) under `out/usd`
(`usd_census.md:6-35`). The night look of the
browser is not a texture but material parameters driven by `ENV.night`/`MPC_r1c.Night`; the exported base graphs have
no parameter for it. M3 therefore does not rewrite those graphs: its night overlay feeds the emissive channel of 4,498
facade/storefront material slots through a separate sublayer. The actor paint and lamp `displayColor` remain a per-actor
write, not an environment parameter.

The env object is parsed into `EnvState` and applied. `EnvApplier` resolves the preset row, quantises `night` to
Unreal's `1e-4`, applies preset → night → replay look, and writes the sun, moon, dome, base exposure and night factor.
`night.py` drives three mechanisms from `env.night`: the overlay layer's 4,498 window emissive material slots, 64
`SphereLight` street lamps and 12 `DiskLight` vehicle beams. `ExposureController` writes the per-capture exposure and
meters the previous RGB readback. Rain is parsed (non-finite values become 0), recorded in the report and **not drawn**.
The env clock is stored and ignored.

The static export still supplies the base materials, and that has a consequence worth stating: the browser's night look
is material parameters driven by `ENV.night`/`MPC_r1c.Night`, so the exported base graphs alone have no night parameter.
M3 adds a separate overlay sublayer (`out/usd/night/block_night.usda`) that feeds the emissive channel per facade and
storefront material; the base stage is not rewritten. The overlay is gitignored build output and is rebuilt with
`night_windows.py`. The vehicle's own lens emissive still follows the ATRK `displayColor` path and keeps the first-draw
limitation; the separate beam lights do refresh.

![Six browser environments of the same corner](/img/conv/live-browser-weather.jpg)

*`docs-vitepress/assets/guide/weather.jpg`, the browser client's six weather/time-of-day panels of one intersection: clear day,
golden hour, dusk, overcast wet dusk, daytime rain and night rain. Notice the changing sky colour, shadow length,
lit windows, wet road and umbrellas. These are six different images from one scene because the browser applies the
preset and the weather; the Omniverse M3 client applies the four dry presets but still draws no rain.*

![The four Omniverse M3 presets](/img/m3/m3-presets-2x2.jpg)

*Produced by `check_m3.py` on the 2026-12-07 acceptance run (`m3fin2`, 1280 × 720, one fixed avenue view, before the dome refit to 0.25 and 0.18): day, golden,
dusk and night. The four presets are applied at runtime from the core's `env`; the dome, sun and night overlay change,
and the meter lifts or drops the exposure.*

![The exposure loop that sets the preset's base exposure](/diagrams/m3-exposure-loop.svg)

*How the one env message becomes an image: the preset row supplies the base EV, key and clamps, and the capture loop
meters the previous frame toward the key. The full numeric table, the night A/B frames and the unguarded edges are on
[Weather and time of day](/features/weather-and-time-of-day#omniverse-m3-environment-what-is-applied).*

## The label source

The project's class table is 37 rows in the browser's semantic renderer,
`sim/perception/segRender.js:56-94`: `unlabeled` 0 through `rail_track` 36, each with a name, an RGB and an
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

- Rain and the env clock are stored and still not applied: no wet road, no particles, no water animation. Rain is an
  owner decision, not M3 work. A replay's `sun`, `film` grade, vignette and grain and its `fog`/`aerial`/`atmosphere` extinction are applied
  (README_M3 §8); fog in-scatter, volumetric fog, `atmosphere.mie_g`, `multi_scattering`, `ground_albedo` and
  `skylight_realtime` are reported unsupported with a reason, so a replay's full look is not reproducible.
- The night factor now lights 4,498 window material slots, 64 street lamps and 12 vehicle beams. The window overlay and
  the beams are real; a vehicle's own lens follows its lamp bit on the next capture, by day and by night (one merged lens mesh per vehicle, FXAA; measured on 3 cars in the dev session).
- The four presets, the moon, ACES and per-camera auto/manual exposure are applied. There are no dynamic clouds, no
  atmosphere model, no cloud shadows and no lens flare; the presets are four discrete points, not a time continuum.
- `dome_k` (golden 0.25, dusk 0.18; first 0.7 and 0.55 on the one checked view, where dusk sat on its EV floor) was
  fitted on four views, not on a held-out one. The look is credible, not a proven reproduction of Unreal's sky-light/aerial response.
- The `view` block is ignored by design: there is no window camera to move.
- The stage now has four skies, generated by `sky_presets.py` from the client HDRIs plus a synthetic night glow; the
  browser's HDRI library and analytic sky are still not converted as a live sky model.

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
No separate Kit run was made for the label statements on this page; the environment statements are backed by
`check_m3.py` and `README_M3.md` (47 passed / 0 failed / 3 skipped on the final code, a dev-session run; cold-start runs date from 2026-12-10). The uid counts and the 11.6 s release time are the repository's host and M0
measurements (`usd_census.md`, `uid_census.md`, `README_M0.md`), not a fresh measurement. Whether Kit allocates exactly
one uid per PointInstancer instance in a given build is the documented behaviour the budget relies on; the M0 overflow
is the evidence that it does. The visual statement "rooftop equipment renders as class 0 after the release" follows
from the release removing the label; it was not verified pixel-by-pixel here.
:::

## Why the base look is baked and the environment is a layer

The environment is a property of the **whole stage**, and the protocol carries it as four scalars plus optional replay
looks. The base materials and geometry are baked because a static USD stage cannot invent a weather system; the
variable part is a thin runtime layer. M3 makes that explicit: `env.py` writes the sun, moon, per-preset dome and
exposure; `night.py` writes an overlay of emissive window scales and 76 real lights. Nothing rebuilds the stage, and an
unchanged state writes nothing. The trade is a small fixed set of looks (four presets, no continuous time) that are
cheap to switch (~133 ms) and reproducible, against Unreal's continuous atmosphere and sky light.

Labels are the opposite. They are per prim, they are authored once, and the hard constraint is not authoring effort but
Kit's uid table. The converter therefore authors the full mapping and the live host releases what does not fit. That is
why a stage can be semantically correct in its layers and still lose classes in an image: the budget is a runtime
property, not an export property.

The two decisions meet in the dataset. A semantic capture from Omniverse today can be day, golden, dusk or night, with
per-camera exposure and night emission; it carries the actor classes and the core's ground classes, a released roof
class, and — since M2 — an instance plane and label rows for the pool's road users, with static scenery as class 0 and
no amodal fields unless `--amodal-cuboid` is on. That is enough for a class-only dataset, a road-user instance dataset
and a four-look time-of-day tier, with the M3 caveats above. It is still not enough for rain, dynamic clouds, a
continuous sun path or per-instance scenery identity.
