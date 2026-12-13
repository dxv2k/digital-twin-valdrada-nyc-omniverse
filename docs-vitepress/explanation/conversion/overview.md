---
title: "Conversion: from Valdrada to USD — overview"
kind: explanation
---

# From compiled Valdrada to OpenUSD

::: info Unreal and browser comparisons are historical
The Unreal Engine 5 and three.js browser clients are not part of this branch. Where this page names them, it is comparing
an inherited design or a recorded measurement, not describing a client you can start; [Rendering clients and the
alternatives](/explanation/rendering-clients) explains why they were removed.
:::

This page is the map of the conversion: what the original system stores, what Unreal does with it, what our exporters
write, and which parts of an Omniverse frame are baked content rather than conversion. The pages after it take one subject each —
coordinates, tiles, assets, traffic signals, actors, environment and labels — and the reference carries the exhaustive
mappings.

::: tip We do not convert from Unreal
Nothing in this path reads a `.uasset`, a cooked Unreal package, an Unreal level or a frame rendered by the UE5 client.
The UE5 client and the Omniverse path are two consumers of the *same* compiled Valdrada sources: the tile banks
`data/tiles/*.bin`, the GLB model banks `data/models/*`, the JPEG textures the simulation loads, and the
core's actor state over `valdrada.render/0`. The UE5 toolchain turns those into its own assets and cell tables; our
exporters turn them into OpenUSD layers under `out/usd/`. Neither renderer is an input to the other.
:::

One nuance does not contradict that: a few Unreal *code rules* were ported, not its data. `pools.py`'s
`classify_vehicle`/`KIND_CLASS` mirrors the UE `VehicleClass` rule (and `segRender.js`'s rule), and `link.py`
reimplements the framing and reconnect behaviour of `FValdradaLink`; both are source-level behaviours applied to the
shared compiled records, not assets copied from Unreal.

That distinction matters because the two outputs look different for reasons that are not conversion loss. Unreal's
city is a bake of 128 m cells into kit instances, made once by `tools/ue/city_build.py`; its renderer then streams
block levels and cell tables. Our city is a set of USD layers with analytic facade materials and per-building meshes,
made by `tools/usd/*.py`, plus a live client that writes the core's actors into that stage. Both start from the same
records and end in a real-time renderer; the intermediate formats are simply different answers to "what does this
renderer want to draw".

## The inputs both paths share

| Source | Form | Who reads it |
|---|---|---|
| `data/tiles/t_<tx>_<tz>.bin` | CTL1: magic, JSON header, typed-array sections; one 512 m tile | the simulation, the UE cell bake, `city_to_usd.py` |
| `data/tiles/manifest.json` | the tile keys and file names | every loader |
| `data/models/fleet24/*.glb` | glTF 2.0, `EXT_meshopt_compression`, KTX2 textures | the browser fleet, the UE content build, `glb_to_usd.py` |
| `data/models/peds24/` | the licensed walker bank | the browser crowd, the UE crowd, `peds_to_usd.py` |
| `data/textures/*.jpg` | ground and wall photographs | the browser materials, `usd_tex.py` |
| the core's `render.state` | ATRK v1 frame blocks: 52-byte vehicles, 44-byte walkers, one signal byte per junction, 72-byte train cars | every renderer, including `valdrada_omni/actors.py` |

The tile banks are themselves compiled from public records; [the world model](/explanation/world-model) explains that
compile. For conversion the important point is that the tile is already a *rendering* product: it holds building
footprints, floors, styles, roof decisions, ground triangles, road polylines and furniture placements, not source GIS.

![The browser client's first frame at W 120th St and Amsterdam Ave](/img/conv/overview-browser.jpg)

*The original browser render of the junction, source `docs-vitepress/assets/guide/first_frame.jpg` (the quickstart's
`first_frame.py`). Notice the brick and stone facades, the green sidewalk shed on the right, the four crosswalks and
the rooftop water tank. These are the facts the tile records and the client's shaders reconstruct.*

## The pipeline

![Sources, the UE5 branch, the exporters, out/usd and the live client](/diagrams/conv-overview-pipeline.svg)

*What to notice: the two branches leave the same source box and never touch each other. The UE5 boxes are not upstream
of `tools/usd`, and `out/usd` is not upstream of Unreal. The dashed input into the live client is the only per-tick
data in the picture.*

The left-to-right order is not a build order — the exporters can run in any order except that `label_semantics.py` runs
after the layers it labels, and `compose_scene.py` runs after the layers it references. The measured cost is about
15 minutes for the whole export on a CPU-only host, with no Kit, GPU or Docker; the near-tile step alone is about
12 minutes and writes the largest single set of layers (258.4 MB).

| Stage | Tool | Output | Measured |
|---|---|---|---|
| sky | `hdr_to_exr.py` | `out/usd/sky/partly_cloudy_clamped.exr` | 6.4 MB |
| near tiles | `city_to_usd.py` | `out/usd/city/city.usda` + 24 tile layers | 258.4 MB, 12 min |
| trees | `trees_to_usd.py` | `out/usd/trees/` | 44.1 MB |
| street furniture | `furniture_to_usd.py` | `out/usd/furn/` | 4.7 MB |
| far skyline | `far_to_usd.py --radius-m 8000` | `out/usd/far/` | 180.8 MB |
| labels | `label_semantics.py` | SemanticsAPI attributes in the layers above | edits in place |
| recorded take | `sim_to_usd.py` + `glb_to_usd.py` | `out/usd/sim/`, `out/usd/models/` | 19.8 + 385.4 MB |
| live prototypes | `vehicles_to_usd.py`, `walkers_to_usd.py` | `out/usd/vehicles/`, `out/usd/walkers/` | 226.3 + 289.2 MB |
| compose | `compose_scene.py` | `out/usd/scene.usda` | 18 KB stage, 1.5 GB total |

The composed stage is **99,008 prims**, **20,875 meshes**, **16,461,032 triangles**, **1,006 PointInstancers** with
**118,978 instances**, **17,124 materials** and **55,601 shaders** (the read-only census in
`tools/usd/omniverse/usd_census.md`). The tile layers alone account for 2,234,242 triangles; the rest is the far ring,
the tree/furniture overlays, and the recorded simulation. Only 24 of the near ring's 25 positions exist: tile `0_-8` is
not in the compiled city, and `city_to_usd.py` records it as missing rather than inventing it.

## Exported once, written live

![Three layers: disk, session layer and per-tick writes](/diagrams/conv-overview-writes.svg)

*What to notice: the disk column has no arrow into the session column labelled "edit" — the live client opens those
layers, it does not rewrite them. Everything it adds lives in an in-memory session layer, and the only values that
change every tick are actor poses, wheel angles, lamp colours and walker joints.*

The split follows from the sizes. Static content is ~16.5 million triangles and ~55.6 thousand shaders: it is baked
once and cached. Actor state is a few kilobytes per tick: it is written as opinions over small prototype references.
`scene.py` opens the composed stage, waits for Kit's file loader to go idle, then makes these session-layer changes:

- **It releases the recorded take.** `scene.usda` prepends a reference to `sim/sim.usda` on `/Sim`, a recorded 60 s run
  with per-frame time samples. The live pools draw their own vehicles and walkers into `/Sim/Vehicles` and
  `/Sim/Walkers`; leaving the recording composed would draw two bodies at the same paths. `release_recorded_sim()`
  authors an explicit empty `references` list op on `/Sim`, which is stronger than the root layer's prepend. The
  recorded prims leave the composition and `/Sim` stays as an empty Xform for the pools.
- **It releases labels the uid table cannot hold.** SyntheticData numbers every semantic instance in a `uint16` space
  that stops at 65,533. The as-exported stage needs 137,774 uids (18,796 labelled prims plus 118,978 PointInstancer
  instances). Releasing `roof_structure` brings it to 47,368; releasing the ground meshes that the core re-classes
  brings it to 45,845. The removals are session-layer opinions; the exported files stay labelled.
- **It creates the look.** Kit ignores the usd-core dome light, so the host creates its own `/Env` dome with the sky
  EXR, sets the `/Sun` values and the RTX settings (ACES, DLSS off, and FXAA by default; the M0 to M2 milestones ran with AA off).
- **It writes the actors.** `pools.py` creates one Xform per pooled vehicle and `walker_pool.py` one SkelRoot per pooled
  walker, then `writers.py` writes translate/orient (or a Fabric local matrix), wheel spin/steer and lamp colours each
  tick. A removed actor is hidden, not deleted, so its prim can be reused.

The page [Why the Omniverse backend is built this way](/explanation/omniverse-design) gives the reasons; the measured
costs are in [Omniverse status and open risks](/explanation/omniverse-status-and-risks). For conversion the consequence
is simple: **re-running an exporter changes the static stage, but never touches a live session**, and restarting the
client is required because labels and the reference override are read when the stage opens.

![The same block as a Kit render](/img/conv/overview-omni-aerial.jpg)

*The Omniverse result over the block, source `/media/ubuntu_data/self-project/omniverse/new_aerial.png` (a Kit GUI
capture; the avenue, its crosswalks and the park edge are visible). The image does not record its camera pose, so this
is the same block rather than a matched view. Compare the facade window rhythm with the browser frame above: the proportions survive, while the storefronts, the shed and the rooftop tank are not visible at this height.
The roofs read empty because this capture predates the current rooftop point instancers; the checked-in tile layers do
contain them (see [tile translation](/explanation/conversion/tiles)).*

## What "conversion" does and does not promise

The promise is geometric and semantic, not photometric. A building's footprint, height, base and floor count survive;
its wall family, palette, roof membrane and storefront band survive as material choices. A road's centreline and width
survive as a ribbon with the client's asphalt map. What does not survive is everything the browser does per pixel at
run time: the shader's distance-shaped grime, parallax window reveals, lit windows, per-building roof clutter geometry,
the dresser's parts, and the interactive look controls. Those are *approximations*, not bugs, and the subject pages say
where each one stops.

Four hard limits are worth stating before the detail:

1. **The default Omniverse scene is one static block, and the whole city is a separate export.** There is no cell or
   chunk streaming: the default stage is the 24 near tiles plus the far ring, and a camera outside the block sees only
   the far skyline. The whole city is exported by `city_full_to_usd.py` into `out/usd_full/` (3,532 near tiles and 261
   far tiles, one payload per tile, far tiles split into 4,176 cells of 512 m, class-only labels on static scenery, 10.1
   GB) and loaded as tile payloads by the opt-in `--stream` mode; see
   [How the whole city loads in Omniverse](/explanation/omniverse-streaming) and
   [Export the city to USD](/how-to/export-usd#_9-export-the-whole-city-optional).
2. **Signals are state, not lenses.** The recorded export draws one sphere per signalised junction and approach axis
   (the core exposes the phase clock, not head geometry); the live client parses the signal bytes but does not light
   lenses. Traffic signal meshes in the street-furniture layers are point instances, not stateful heads.
3. **Per-instance identity does not exist for PointInstancers.** A semantic label on an instancer labels the
   prototype and its whole instance list; SyntheticData cannot give each tree or hydrant its own instance id. That is
   why road users are per-actor prims and scenery is not.
4. **The environment is a runtime layer, not a second export.** Since M3 the live client applies the core's four
   presets: it repositions the sun, swaps one of four clamped EXRs, aligns the dome, sets the base exposure, meters each
   camera, and drives lit windows, 64 street lamps and 12 vehicle beams from `env.night`. The stage itself is not
   rebuilt, rain is parsed and not drawn, and the base materials stay the static export's. The whole-city export is the
   one place where night is also a file: each tile payload has a `_night` composite with the emission baked in, which
   the stream mode swaps in when the weather turns to night.

## How a conversion is checked

Conversion is checked by reconciliation, not by matching images. Every exporter records what it read and what it wrote
or dropped: `city_to_usd.py` prints a per-tile line, `far_to_usd.py` writes `far.json`, and `sim_to_usd.py` prints its
counts and writes its NPZ. `tools/usd/omniverse/usd_census.py` then opens the composed `out/usd/scene.usda` with plain usd-core
and recounts the result without Kit, a GPU or a browser: prims by type, mesh points, faces and triangles, PointInstancer
instances, materials and shaders, semantic instances per class and per source layer, and the as-exported uid demand —
137,774 uids, which the live host releases to 45,845 before adding its actor budget. Its hierarchy section reports
descendant counts per tile prim, so a mismatch can be localised to one `T2_n6` instead of being read as a stage-wide
total.

The counts are the contract. Near tile `2_-6` reads 1,551,624 bytes, 254 building records and 1,510 furniture records,
and the census counts 2,485 descendants under `T2_n6`; far tile `2_2` keeps 5,606 buildings and 76,452 triangles across
221 meshes. A source section dropped silently, a duplicated placement or a skipped building moves one of those numbers.
What the check does not prove is appearance: a count survives a wrong texture, a mirrored UV or a missing normal. That
is why the subject pages carry the converter's own loss notes and the browser or Kit captures beside the census.

## Where the detail lives

- [Coordinate frames and units](/explanation/conversion/coordinate-frames) — every frame, the one permutation between
  the API and the tile frame, the Unreal reflection, winding and UV signs, carried through one junction numerically.
- [Tile translation](/explanation/conversion/tiles) — the CTL1 container and its records, triangulation, walls,
  storefronts, roofs, ground, roads, furniture, clutter, atlases, merging and the measured losses.
- [Asset translation](/explanation/conversion/assets) — GLB fleet and pedestrian banks, textures, prototype layers.
- [Traffic signals](/explanation/conversion/traffic-signals), [Actors](/explanation/conversion/actors) and
  [Environment, materials and labels](/explanation/conversion/environment-and-labels) — the remaining subjects.
- [Conversion tables](/reference/conversion-tables) — the exhaustive field, prim and class mappings, kept out of these
  pages so the argument stays readable.
- [USD scene layout](/reference/usd-scene-layout) — the reference description of the layers and prim types.

::: warning What this page could not verify
The export sizes and counts are file sizes on disk and a usd-core census, not GPU-resident memory. The 15-minute export
time is the how-to guide's measured figure, not a benchmark of every machine. The Kit capture above is one run and its
source folder does not record the exact exporter revision; its missing rooftop plant is treated as a capture-age
difference, not as a measurement of the current export.
:::
