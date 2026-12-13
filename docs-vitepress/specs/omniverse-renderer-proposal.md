# Omniverse as a renderer client (proposal, 2026-12-02)

A design proposal, not a spec: how NVIDIA Omniverse (Isaac Sim 4.5, Kit 106.5, RTX) becomes a renderer client of the
core's `valdrada.render/0` protocol (docs-vitepress/specs/render-protocol.md), the way the Unreal plugin is, so that the Python
API's cameras (rgb, semantic, instance, depth, boxes) can be served by Omniverse. Today Omniverse only shows an export
(docs/omniverse.md). Section 12 records what has been built and measured since (milestone M0 partly, spikes S1 to S3).

Evidence tags on claims: **[R]** read in this repository, **[M]** measured earlier on this machine (RTX 3090 24 GB, 62
GB RAM), **[N]** NVIDIA documentation, release material or NVIDIA-staffed issue threads, **[I]** my inference, to be
confirmed by the spikes of section 8.

## 0. Deliverable and scope

**The deliverable is the CARLA-modelled Valdrada Python API (`spatialtwin`, protocol `valdrada.render/0`) served by an
Omniverse / Isaac Sim client instead of the Unreal Engine 5 client.** The simulation, the actor table, `world.tick`,
`spawn_actor` and actor transforms, the map and the signals stay in the Node core; the Omniverse client is a renderer
that draws the core's state and answers the cameras (rgb, semantic, instance, depth, boxes). Python scripts do not change.

It is CARLA-*modelled*, not CARLA: no `carla` package, RPC or server is involved. What it does **not** cover, in short:
physics (vehicle dynamics, PhysX, wheel and tyre parameters: the core is kinematic), lidar, radar, IMU, GNSS, collision
and lane-invasion sensors, the Traffic Manager, traffic-light and sign actors, other maps and OpenDRIVE, batch commands
and the CARLA recorder, and at the MVP also path-traced RGB, rain, more than one full-rate sensor group per tick and the
CARLA-converted photoreal pedestrians. The full list with the reason for each, and how conformance is claimed, is
Annex A. Status as measured on 2026-12-03 (the transport, the headless host and rgb, depth and semantic captures run
against the real core on the Harlem block; no actors, instance or labels yet): section 12.

## 1. Recommendation in short

- Build the client as **one Python program running inside Kit** (Isaac Sim's standalone `SimulationApp` mode, headless
  in the container), not as an outside process that drives Kit: Kit exposes no out-of-process scene API fast enough for
  per-tick transforms [I]. It speaks the existing framing over a plain socket on a reader thread, writes the ATRK
  records onto pooled USD prims, and answers `render.capture` from Replicator annotators on a cached render product per
  sensor group, in the protocol's formats.
- Serve the five outputs from **one RTX render** per capture: Replicator's `rgb`, `distance_to_image_plane`,
  `semantic_segmentation` and `instance_id_segmentation` annotators read render variables of the same frame [N], so,
  unlike Unreal's several scene captures [R], labels cost little beyond the beauty frame [I].
- Keep the **tile export** as the content unit for the MVP (the 24-tile Harlem block, static) and add tile streaming
  later; the protocol's own units (128 m cells, L4 to L6 chunks) need the cell cache, which is not on this machine [R]
  and would need a glTF-to-USD converter of its own.
- Retire six risks with spikes first (section 8.1): the synchronous capture loop's latency and one-frame lag,
  segmentation of point-instanced trees and furniture, per-tick transform throughput, live walker skinning, tile payload
  streaming, and night lighting.
- MVP (about 8 to 13 engineer-weeks, section 8.2): the block, vehicles and walkers in it, rgb, depth, semantic, instance
  and labels at 1280 x 720 in synchronous mode, day and night presets, headless in Docker; acceptance against the
  Unreal client's output for the same views.

## 2. Architecture

### 2.1 Where the client lives

| option | verdict |
|---|---|
| **A. Standalone Kit app**: `/opt/isaac/bin/python -m valdrada_omni` creating `SimulationApp({"headless": True, ...})`, owning the main loop (`simulation_app.update()`, `rep.orchestrator.step(...)`) | **recommended**. The loop is ours, so a capture is rendered exactly when the state for its frame is in; no asyncio coupling with Kit's own update loop; runs headless in the container (Isaac Sim documents this "standalone Python" workflow and headless mode [N]) |
| B. Kit extension (`omni.ext.IExt`, like `tools/usd/omniverse/load_scene.py` but packaged) on Kit's asyncio loop, `asyncio.open_connection` for the socket | for the interactive window (an artist watching a live session); share all modules with A, only the host loop differs |
| C. Separate process driving Kit (Nucleus live layers, Kit's remote script channel, the existing file-watch command channel) | rejected: no per-tick transform path, latency of seconds [I] |

Code layout proposal: `tools/usd/omniverse/valdrada_omni/` with `link.py` (framing, reader thread), `client.py` (the
message dispatch), `actors.py` (pools, ATRK parsing with `numpy.frombuffer` on structured dtypes), `walkers.py`,
`capture.py` (render products, annotators, planes, labels), `env.py`, `stream.py`; `__main__.py` for option A,
`extension.py` for B. Python 3.10, numpy, the standard library: what Kit ships [R: Dockerfile pins python3.10, Isaac
Sim's pip build].

### 2.2 Link and threading

Mirror `ValdradaLink` [R: ValdradaLink.h]: a reader thread connects (retrying every second), parses
`[u32 BE length][u8 kind][payload]` frames (kind 1 JSON, kind 2 blob; a JSON message with `blobs: n` is followed by n
blobs) into a queue; sends are serialised by a lock and may come from any thread; on every (re)connection the main loop
sends `render.hello` again. USD and Kit calls stay on the main thread only (USD stages are not safe for concurrent
writes [I]); the reader thread never touches the stage. Pending capture ids are tracked so a shutdown answers them with
`renderer_exiting`, as Unreal does [R: ValdradaClient.cpp EndPlay].

Container networking: the compose file uses the default bridge network and the core listens on 127.0.0.1:2000 [R], so
the renderer container needs `network_mode: host` (or the core on `--host 0.0.0.0`). The current entrypoint requires
`DISPLAY` [R]; the renderer service needs a headless entrypoint.

### 2.3 Messages

| message | the client's part (protocol section) |
|---|---|
| `-> render.hello` | `renderer: "omniverse"`, `outputs` it can serve, `max_size`, `tier`, `amodal: true` (section 2) |
| `<- hello result` | keep `classes` (id, name) to build the label table, `vehicle_kinds` (size, hubs, articulated), `walker_variants`, `train_kinds`; apply `env`, `view`, `load` [R: hub `hello`] |
| `<- render.load` | resolve to tiles (section 5); answer `render.loaded {frame, seq, pending, resident}` whenever pending changes; `seq` must be echoed or the answer is ignored [R: hub `loaded`] (sections 3, 10) |
| `<- render.state` + 1 blob | process `actors.add/remove` (static fields, parked vehicles, `api: true` on API actors), `signals` when sent, then the ATRK frame block (section 4); in asynchronous mode apply every add/remove but only the newest block's poses (section 7) |
| `<- render.capture` | render the last applied state from the named camera, answer `render.result` with the planes in `outputs` order, or `{"error": {"code": "unsupported_output"}}` (sections 5, 6, 8) |

The hub sends the first state right after the hello and an idle state at most every 100 ms on dt 0 frames [R:
render.mjs `IDLE_STATE_MS`, `setImmediate(afterStep(0))`]. A capture times out after 180 s [R].

### 2.4 The synchronous tick

```
core: step -> render.state(frame N, blob) -> render.capture(group 1, primary) ... -> waits for every render.result
omni: drain queue -> apply adds/removes -> write poses (one Sdf.ChangeBlock) -> per capture:
      enable that group's render product (others off) -> set camera prim, exposure -> rep.orchestrator.step(rt_subframes=k)
      -> get_data() from its annotators -> convert planes, labels -> render.result (+ blobs)
```

- Render products are created once per group key (width, height, fov) and kept; idle ones are switched off with
  `render_product.hydra_texture.set_updates_enabled(False)`, an API Isaac Sim 4.5's tutorials and forum threads use [N],
  because a render product renders on every app update otherwise [N]. Each render product keeps its own temporal
  history, which is what section 5 of the protocol asks of an RGB group [I].
- `rep.orchestrator.step(rt_subframes=k, ...)` renders k extra subframes so temporal accumulation and moving objects
  settle (Replicator documents it against ghosting and late material loads [N]; Isaac Sim 4.5's snippets call
  `step_async(rt_subframes=4)` [N]). Set `capture_on_play` off; there is no timeline in the live client: every value is
  written at the default time code [I].
- The camera: a `UsdGeom.Camera` per group with the capture's `camera.pos` and `camera.quat` used as they are, since
  the tiles' frame (x east, y up, z south, metres) is the USD stages' frame [R: scene.usda `upAxis = "Y"`,
  `metersPerUnit = 1`] and both three.js and USD cameras look down their local -Z [I]. Focal length and apertures from
  `fov_y_deg` and `aspect`; clipping from `near` / `far`. Spike S1 checks the projection against the labels' `K`.
- The groups of one tick are rendered one after the other; the primary group goes first, as the core sends it [R].

### 2.5 Outputs

| output | annotator [N] | conversion to the protocol's format (section 6) |
|---|---|---|
| `rgb` -> `rgba8` | `rgb` (uint8 H x W x 4; the repo's mask test returned (720, 1280, 4) [M]) | copy, alpha 255; tone mapping and exposure as section 6 |
| `depth` -> `depth_f32` | `distance_to_image_plane` (float32 metres along the optical axis, stage units = metres) | no hit (inf) or beyond `far` -> `depth_max` = min(far, cap); `depth_max` in params; little-endian float32 rows |
| `semantic` -> `class_u8` | `semantic_segmentation`, `colorize: False`, `semanticTypes: ["class"]` (uint32 ids + `idToLabels`) | LUT id -> class id by the label's name against the hello's `classes`; `BACKGROUND` with depth at `depth_max` -> 1 sky; `UNLABELLED` -> 0 (Unreal's sky rule, [R] Finish) |
| `instance` -> `instance_rgba8` | `instance_id_segmentation`, `colorize: False` (uint32 per drawn prim + id -> prim path) | prim path prefix -> road user -> code = (label x 3635641) mod 2^24, written as r, g, b (the inverse 5029001 is what the API decodes [R: segRender.js `ID_MUL`, `ID_INV`]); everything else 0 |
| `labels` (no blob) | computed from the instance plane; optional `bounding_box_2d_loose` and `_tight` | Unreal's rows [R: InstancesAndLabels]: `id, code, class_id, class, key, bbox, area, truncated`, `pose {pos, yaw, dims, speed_mps, moving, kind}` from the state's records; `camera` block (K, fov, lonlat ...) as Unreal computes it; `instance_encoding`; `min_pixels` filter, largest first |

- Amodal (`amodal` > 0): Replicator's loose 2-D box covers an entity whatever occludes it and the tight box carries an
  `occlusionRatio` [N: Replicator docs and an NVIDIA staff answer]. That is a truer amodal box than Unreal's, whose
  occlusion ignores other road users [R: render-protocol.md section 11]: a documented difference, not a bug. It needs
  each road user to be one semantic entity (its root prim labelled, section 3.5).
- The ground's classes: see section 4.3 (a decision between labelling the tile ground ourselves and enabling the core's
  `groundClasses` pass, which today runs only for `renderer: unreal` [R: render.mjs `capture`]).
- Albedo and normal (Unreal's extra outputs for an outside denoiser) map to Replicator's `DiffuseAlbedo` and `normals`
  annotators [N]; `mode: pathtrace` with `spp` maps to RTX's path-traced mode [I]. Both after the MVP.

## 3. The core's state in USD

### 3.1 Pools, not prims per actor

Creating or deleting prims makes Kit resync the scene; hiding, showing and moving existing prims is cheap [I]. So each
kind has a pool of pre-built actor prims under a session-layer `/Valdrada/Actors`, made visible and bound to an id on
`actors.add`, hidden on `actors.remove`, grown in batches on dt 0 frames. Unreal does the same with slots [R:
ValdradaActors.cpp].

| record (docs-vitepress/specs/actor-tracks.md) | USD | per tick |
|---|---|---|
| vehicle, 52 bytes | `Veh/<kind>/S<slot>` Xform referencing the kind's prototype (fleet24 GLB converted with body, wheels split by `_WHEEL` 1-6 at the `hubs` the hello sends, rear body split at the `articulated` pivot) | body matrix from x, y, z, q; wheels: spin about the axle, front pair steered by `steer`; rear body by `bend`; lamps by `lamps` |
| parked vehicle (`actors.add type: parked`) | same pools, static pose, paint from `col, metal, grime, rough` | none |
| walker, 44 bytes | `Ped/<body>/S<slot>` SkelRoot (peds_to_usd.py prototypes), scale `sxz`, `sy` | feet position, yaw; gait (3.3) |
| signal byte per junction in `signals` | the furniture signal heads of the tile (signalMast Head variant) | lens states (post-MVP; Unreal does not light them either [R]) |
| train car, 72 bytes | box of the kind's size in the MVP (as Unreal [R]); the page's car models later | body, trucks, doors |

Model frames: an ATRK vehicle faces +z with its left at +x [R]; glb_to_usd.py bakes models to face +X for sim_to_usd's
`rotateY` [R]. The live client should reconvert the prototypes in the GLB's own frame (+Z forward) so a record's
quaternion applies with no fixed turn. glb_to_usd.py merges wheels into the body and drops lamp masks [R]: both need
splitting (by the `_WHEEL` and `_LAMP` vertex attributes it already reads). Only 17 of 33 fleet models were converted
(those in the recording) [R]; the client needs all of `vehicle_kinds`.

### 3.2 Writing poses fast enough

About 100 to 400 road users fall within the hub's 300 m radius of the cameras [I; `VALDRADA_RENDER_RADIUS`, R], so a
tick writes up to about 2,000 transforms (body and wheels). Plan: one `Sdf.ChangeBlock` per tick writing
`xformOp:transform` defaults on the session layer, wheels as `rotateX`/`rotateY` ops. If that is too slow (spike S3),
write world matrices through USDRT / Fabric, which Kit 106 offers for exactly this (the Fabric Scene Delegate and
`IFabricHierarchy` [N]). Paint and lamp state per actor: prefer constant primvars on the actor root read by shared
materials (`UsdPrimvarReader` in the preview surfaces; spike S6), which also lets prototypes be `instanceable`; else
per-slot material copies as sim_to_usd.py does today [R], edited only when a slot's lamp byte changes. Blinkers and
sirens flash on the client from `env.clock`, as the protocol says [R].

### 3.3 Walker gait

The record carries `phase` (cycle fraction), `hz`, `amp` (standing / walking), `pace` and a seated `pose` [R]. The
export bakes each walker's clip timing into value clips ahead of time [R: peds_to_usd.py `plan_actor`], which a live
session cannot do. Options:

| option | per tick | cost and risk |
|---|---|---|
| **1. Live UsdSkel**: each slot its own `SkelAnimation`; the client samples the body's walk / idle clip (preloaded joint arrays, 66 joints) at `phase` and blends to idle on `amp`, writes `rotations` / `translations` | numpy sampling, one array write per walker | correct gait; skinning cost in Kit for 100+ characters unknown; Kit users report difficulty driving joints from Python [N: forum thread] -> spike S4 |
| 2. Rate-matched playback without phase sync (what Unreal does: clip at the crowd's rate [R: ValdradaCrowd.cpp]) | the same writes, clip time from an own clock | equal cost to 1; feet may slide against the core's phase; parity with Unreal |
| 3. Phase-binned pose prototypes: 8 to 16 pre-skinned poses per body, the slot switches its reference or PointInstancer `protoIndices` | an index per walker | no runtime skinning; memory x bins; point instances risk segmentation (4.2) |
| 4. Static pose / capsule stand-ins | none | labels-only runs (Unreal's `-ValdradaCapsules` precedent [R]) |

Recommendation: 1 (with 2 as a free fallback), 3 if S4 fails. Seated poses and props (bags, umbrellas) after the MVP.

### 3.4 Ids and instance labels

Each slot bound to an id records `{key, class_id, label, code, kind, dims}`. Keys as bridge.js and Unreal name them:
`veh:<kind>:api<id>` and `ped:api<id>` for API actors (`api: true` in the add record, ids below 1,000,000), the core's
id otherwise [R: render.mjs `API_IDS_BELOW`, ValdradaActors.cpp]. Labels are numbered per session in key order, code =
(label x 3635641) mod 2^24 [R]. Classes: buses 20, vans and trucks 21, other vehicles 19 (segRender.js
`classifyVehicle`), walkers 23 [R].

Instance segmentation works on road users because each is its own prim subtree: Replicator's instance id annotator
names the drawn prim path per id [N], which maps to the slot. Point instancers are only a problem for static content
(section 4.2); road users are never point instances in this design.

## 4. Semantic classes

### 4.1 The table and its USD sources

The 37 classes of `CLASS_ROWS` [R: segRender.js] (0 unlabeled, 1 sky, 2 building, 3 road, 4 sidewalk, 5 curb, 6
road_marking, 7 crosswalk, 8 lane_marking_yellow, 9 bike_lane, 10 bus_lane, 11 gutter, 12 detectable_warning, 13 plaza,
14 footpath, 15 terrain, 16 grass, 17 vegetation, 18 water, 19 car, 20 bus, 21 truck, 22 bicycle, 23 pedestrian, 24
traffic_signal, 25 pedestrian_signal, 26 street_sign, 27 street_light, 28 hydrant, 29 street_furniture, 30 bus_shelter,
31 subway_entrance, 32 scaffold, 33 building_appurtenance, 34 roof_structure, 35 bridge, 36 rail_track). The labels go
on as `semanticType "class"`, `semanticData` = the class **name**, so the LUT is built from the hello's table.

| source in the export [R] | class |
|---|---|
| `/Tile/Buildings/B####`, `B####_Store`, `Roof_*` (Cityscapes counts roofs as building) | 2 building |
| `/Tile/RoofClutter/I_*` instancers and prototypes | 34 roof_structure |
| `/Tile/Ground/Asphalt`, `/Tile/Roads/R####` | 3 road (or left to the core, 4.3) |
| `/Tile/Ground/Sidewalk`, `Curb`, `Grass`, `Terrain` | 4, 5, 16, 15 |
| `/Tile/Ground/PaintWhite`, `PaintYellow` | 6 road_marking (crosswalk bars are not split from other white paint in the tile soup), 8 |
| tile furniture instancers `/Tile/Furniture/K<kind>_<name>` and furniture_to_usd.py kinds | by segRender.js `POOL_EXACT` on the same pool names (`lampCobra` 27, `hydrant` 28, `signalMast` 24, `signalPed` 25, `streetSign`/`signPole` 26, `busShelter`/`newsstand`/`foodcart` 30, `subway` 31, `scaffold`/`viaductPier` 32, `awning`/`stoop`/`fireEscape`/`standpipe` 33, the rest 29) |
| trees_to_usd.py instancers (trunk and crown) | 17 vegetation |
| far tiles: walls and roofs / terrain / water | 2 / 15 / 18 |
| road users | 19 to 23 per kind (3.4); train cars: the table has no train class (36 rail_track is the track bed) [R], and how the page classes car bodies was not checked, so 0 until decided [I] |
| sky (no geometry) | 1, from `BACKGROUND` plus depth at `depth_max` |

`tools/usd/label_semantics.py` is extended to this table. Its current names `rooftop` and `rooftop_equipment` are not
in the class table [R]; keep them under a second semantic type (`part`) for `highlight_roofs.py`, and filter the
annotator to type `class`. Label exactly one level of each subtree: nested labels may be merged into one combined label
by Replicator [I], which would break the name lookup.

### 4.2 Point instancers (a critical risk)

Replicator did not segment the rooftop equipment instancers in the repo's test [M; docs/omniverse.md], although
label_semantics.py labelled both the instancers and their prototypes [R]. NVIDIA's tracker has a confirmed case where
labels on point-instanced prototypes are ignored when the asset is referenced as instanceable, with a workaround [N:
IsaacSim issue #256, 5.0]. Trees (about 10,000 in the block [R]) and all street furniture are point instancers [R], so
this decides whether vegetation and every furniture class can be labelled at all. Spike S2 tries, in order: labels on
the prototype prims in place (not through instanceable references); prototypes under the instancer; per-instance
`instanceable` Xform references instead of a PointInstancer (10k trees and a few thousand furniture prims a block are
within what Kit handles [I]). The last is the fallback that should work, at a memory and load-time cost to measure.

### 4.3 The ground

Two ways, one to choose (question Q7):

- **G1, label the tile's ground meshes** (4.1): road, sidewalk, curb, paint and grass come straight from the split
  meshes. Gutter, bus lane, bike lane, plaza, footpath and detectable warning are not separate in the tile soups [R:
  `GROUND_SECTIONS`], so they read as road or sidewalk.
- **G2, leave Asphalt, Sidewalk, Grass and Terrain unlabelled** and let the core fill them from its surfaces with the
  depth plane, as for Unreal (section 11 of the protocol: asphalt, gutter, busred, sidewalk, brick, plaza, path, gravel,
  grass kinds; within 0.3 m of the surface). This needs a two-line hub change: run `groundClasses` for a renderer that
  asks for it (a hello field such as `ground_classes: true`) instead of `renderer === 'unreal'` [R]. It gives the same
  ground classes as Unreal, which makes the histogram comparison of section 8 meaningful.

Recommendation: G2 for parity, with curb and paint labelled by the client (they are off the simulation's surface by
centimetres only where the kerb steps; the hub's kerb handling decides there [R]).

## 5. Streaming and coverage

### 5.1 What the protocol sends, and what this machine has

- `render.load` carries `cells` (128 m), `cells_missing`, `chunks` (`L<n>_<i>_<j>`), `fading` and `landmarks` [R: hub
  `updateLoad`]. The `tiles` field the spec describes (section 3) is **not sent** by the hub today [R].
- The cells and chunks come from the cell cache index (`VALDRADA_CELLCACHE`, default `/data0/projectnyc_aux/cellcache`);
  without it the manager has no cells and no chunks [R: `normalizeCells(null)`]. That folder does not exist on this
  machine [R], so here every load set would be empty.
- The export's unit is the 512 m tile (4 x 4 cells [R: cell-package.md section 1]), payloaded per tile from
  `city.usda` [R: city_to_usd.py], with trees and furniture as tile-local layers and far tiles of 2,048 m [R].

### 5.2 Units: tiles now, cells as an option

| | tiles (export) | cells and chunks (protocol) |
|---|---|---|
| source | `data/tiles/t_*.bin` (3,532 near, 261 far [R]) | `cell.glb` per 128 m cell with per-node `class` and per-vertex ground `_matId` [R: cell-package.md sections 3, 6]; L4-L6 chunk glbs |
| converter | exists (city/tile/trees/furniture/far_to_usd.py) | new: glTF (meshopt, `EXT_mesh_gpu_instancing`, material keys) to USD |
| classes | labelled after the fact (4.1) | carried in the package: exact parity with three.js and Unreal |
| on this machine | yes | no (cell cache absent) |

Recommendation: **tiles** for the MVP and phase 2, the client resolving a load set to tiles itself. Add `tiles` to the
hub's `render.load` (an additive field, allowed by section 8; the core's streamer already knows the near ring [R:
streamer.mjs]) so the core stays the one that decides. Revisit cells in phase 4 if the product ships the cell cache
(Unreal already depends on it [R: docs/ue-client-build.md]).

### 5.3 Loading and unloading tiles

`Usd.Stage.LoadAndUnload` on the `/World/Tiles/T<tx>_<tz>` payloads (the master is already payloaded [R]). Parsing an
11 MB `.usda` happens on the main thread; to keep the render loop alive, open the tile layer with `Sdf.Layer.FindOrOpen`
on a worker thread first so the payload load finds it in the layer registry [I], and write the layers as binary `.usdc`.
Kit 106.5's USD is older than the exporters' usd-core [R: docs/omniverse.md], so `.usdc` must be written in a crate
version USD 22.11 reads (usd-core's `USD_WRITE_NEW_USDC_FILES_AS_VERSION`, or converted inside Kit) [I]. Textures load
asynchronously in RTX: `pending` stays above 0 until Kit reports the stage's assets loaded [I], so
`world.wait_until_loaded` waits for textures. Unload a tile only past one ring of hysteresis.

### 5.4 Whole-city cost (estimates from the 24-tile export)

| item | per unit [M/R] | whole city [I] |
|---|---|---|
| near tile layers (text) | ~10.8 MB (259 MB / 24) | 3,532 tiles: ~38 GB text; ~15 GB as `.usdc` if the 0.38 ratio of `out/usd/2_-6` holds |
| trees + furniture layers | ~2 MB a tile | ~7 GB |
| far tiles | ~3.8 MB (180 MB / 47) | 261 tiles: ~1 GB |
| conversion time | ~0.5 min a tile, one process | ~29 h serial; ~4 h on 8 workers if RAM allows |
| GPU memory (loaded) | 4-6 GiB for the block + far ring | not the limit for a 3 x 3 to 5 x 5 ring |
| host RAM (loaded) | ~24 GB for the block incl. Kit | the limit: keep a ring of at most 5 x 5 tiles a camera; the High tier's 9 x 9 cell grid (1,152 m) fits a 3 x 3 tile ring |

One stage for the whole city was not attempted in this proposal; it cites a "100 km^2 cap of NVIDIA's own city pipeline", which is the bounding-box limit of NVIDIA's Aerial Omniverse Digital Twin GIS pipeline (25 km^2 recommended, 100 km^2 hard), not a Kit, RTX or USD stage limit. The whole city was later built as tile payloads (`docs-vitepress/explanation/omniverse-streaming.md`).

### 5.5 Scope

MVP: the 24 tiles loaded at start, static; `render.loaded` reports pending 0 once in; a camera outside the block draws
far tiles and nothing near. Add a hello field (`coverage`: the tile keys) so the core can tell a Python user the camera
is outside (additive). Phase 2: tile streaming over the whole city.

## 6. Environment

| `render.state.env` [R] | Omniverse |
|---|---|
| `time_of_day` (day, golden, dusk, night) | sun `DistantLight` direction and intensity from Unreal's table (elevation / azimuth 42/128, 15/205, -3/262, -14/280, key `3.4 sqrt(sin el) x SunK`) [R: ValdradaClient.cpp], the same formula for the direction; a Kit-created dome per time of day with a Poly Haven HDRI (a usd-core dome is ignored by RTX [R: load_scene.py]) |
| `night` (0..1) | emission of lit windows, lamps, headlamps; the tile facades have no night layer yet [R: docs/omniverse.md "not carried over"]: add an emissive window mask to the facade atlas and scale the facade materials' emission on change (rare: `set_weather`); lamp heads get lights in their prototypes; vehicle headlamps as spot lights for the nearest vehicles. RTX's many-light behaviour in 4.5 is spike S7 |
| `rain` | not drawn by Unreal either [R]; later: wet-ground material edits on change; no rain streaks in 4.5 without custom work [I] |
| `clock` | blinkers, sirens, (later) water and fountains |
| capture `exposure` {auto, manual, compensation} | RTX tone mapping settings are global [I], so set them per capture; port Unreal's per-camera metering (EV toward the time of day's key from the previous RGB readback, clamped) [R: ValdradaCapture.cpp `Meter`], which keeps it deterministic and per camera |

## 7. Performance and determinism

### 7.1 Expected tick (1280 x 720, RGB + depth + semantic, synchronous, RTX 3090) [I]

| step | estimate |
|---|---|
| apply state (300 actors, wheels, walkers) | 5-20 ms (USD Python); 2-5 ms with Fabric |
| render with `rt_subframes` 1-3 (the viewport ran at 50-60 fps [M]: ~15 ms a frame) | 30-60 ms |
| annotator readback to numpy (4 planes, ~15 MB) | 5-15 ms |
| conversion, labels, socket | 5-15 ms |
| **total** | **~50-110 ms (9-20 ticks/s)** |

Baseline to beat: Unreal measured 0.14 to 0.26 s a tick for RGB + depth at 1280 x 720 after a 2.4 s first tick (RTX
6000 Ada, low tier) [R: docs/ue-client.md]. Each further sensor group adds its own render.

### 7.2 Measure first (spike S1)

Tick time p50 / p95 per output set and per `rt_subframes`; whether the frame returned shows the poses written for that
tick (no one-frame lag, the classic Replicator pitfall [I]); ghosting of moving vehicles at each subframe count;
semantic edge noise (a 4.5 user reported noisy masks [N: forum 331525], likely anti-aliasing or upscaling, to rule out
by disabling DLSS for label runs); first-capture time; memory per render product.

### 7.3 Failure modes

| failure | mitigation |
|---|---|
| shader compile stalls on the first sight of a material (minutes cold [M: docs/omniverse.md]) | keep the `omni-cache` volume [R]; pre-warm every prototype material at start in a hidden pass; synchronous material loads for capture runs [I] |
| first annotator steps return empty buffers [M: semantic_mask.py loops for it] | warm each new render product with a few steps; report the first capture's time separately |
| async readback returns an older frame | `rep.orchestrator.step` waits for rendering [N]; verify frame identity in S1 |
| a capture longer than 180 s | answer with an error before the hub's timeout [R: `CAPTURE_TIMEOUT_MS`] |
| GPU device lost / Kit hang | an exit watch answering pending captures, as Unreal's `FValdradaExitWatch` [R] |
| texture streaming draws low mips in early frames | count textures in flight into `pending` (5.3) |

Determinism: labels and depth should be bit-identical between two runs of the same script; RGB will not be
(stochastic sampling, denoisers) [I]. State the RGB tolerance in the acceptance tests (PSNR), not identity.

## 8. Plan

### 8.1 Spikes first (about 2 weeks together, one senior engineer)

| spike | what to measure | pass |
|---|---|---|
| S1 sync capture loop | headless `SimulationApp`, one render product 1280 x 720, rgb + depth + semantic; 300 moving Xforms written per tick; p50/p95 per `rt_subframes` 0-4; frame identity; camera projection vs the labels' K | p95 <= 150 ms with no lag at a subframe count without visible ghosting; reprojection error <= 0.5 px |
| S2 instancer segmentation | one tile's trees, furniture and roof clutter under the three layouts of 4.2 | >= 95 % of their pixels carry the right class; load time and RAM of the fallback |
| S3 pose throughput | 500 vehicles x 5 prims: USD `ChangeBlock` vs USDRT/Fabric | <= 10 ms a tick, poses visible in the same frame |
| S4 walker skinning | 150 Rocketbox UsdSkel walkers, joints written per tick | <= 15 ms a tick added (writes + render); pose matches the sampled phase |
| S5 tile streaming | load/unload one tile payload during rendering, `.usda` vs `.usdc` (crate for USD 22.11), worker-thread pre-open | tile visible and textured <= 5 s; main-thread stall <= 0.5 s |
| S6 per-actor primvars | paint and lamp masks via primvars on instanceable vehicle prototypes in RTX | colours and emission differ per instance |
| S7 night | 2,000 lamp lights in the block at 720p | >= 20 fps and acceptable noise at 2 subframes |

### 8.2 Milestones

| milestone | content | acceptance (each automated where possible) | effort [I] |
|---|---|---|---|
| M0 link and RGB | package skeleton, link, hello, load (static block, pending 0), state parsing, one RGB group, headless container on the host network | `spatialtwin.Client(...)`, `world.wait_until_loaded()` returns; spawn a vehicle with an RGB camera; 100 `world.tick()` calls return frames; p95 tick <= 250 ms | 2-3 wk |
| M1 road users | vehicle pools for all kinds (reconverted prototypes, wheels, steering, bend, paint, lamps), parked vehicles, walkers per 3.3 | an API vehicle driven by autopilot appears where `actor.get_transform` says (reprojected centre within 5 px); wheels turn; 200 ticks with traffic without a leak in prim count | 3-5 wk |
| M2 labels | label_semantics.py to the class table, the instancer fix from S2, ground per Q7 (hub change if G2), semantic, depth, instance, labels, amodal | same pose in Omniverse and Unreal: class histogram L1 distance <= 0.10 and road, sidewalk, building, sky, vegetation, car shares within 3 points; depth of a known ground pixel within 2 cm; the spawned vehicle's label row has key `veh:<kind>:api<id>`, bbox IoU >= 0.8 against its projected box; labels bit-identical over two runs | 3-5 wk |
| M3 environment | four times of day, night emission, exposure modes | the four presets render; auto exposure converges within 10 ticks; night street readable | 2-3 wk |
| **MVP = M0-M3** | | | **8-13 wk (high uncertainty: S2, S4)** |
| M4 streaming | `tiles` in the hub, payload streaming with hysteresis, whole-city batch conversion (parallel, `.usdc`), far tiles everywhere | drive 5 km across the city at 10 m/s in sync mode with captures every tick: no missing tile in view, RAM stays under 40 GB | 4-6 wk + ~1 day compute |
| M5 product hardening | headless + WebRTC viewing, packaging, attributions, CI smoke test against a recorded take (tools/core/replay.mjs speaks the core side [R]) | a clean machine runs the release; smoke test green | 2-3 wk |
| M6 options | cells/chunks converter, signal lenses, trains, rain, path-traced RGB, albedo/normal, multi-GPU | per feature | 4-10 wk |

Who should own what: the capture loop and synchronous semantics (S1, M0), the labelling correctness (S2, M2: instance
mapping, amodal, the ground decision), walker animation (S4) and streaming (S5, M4) are the hard parts and should go
to a senior engineer or a strong model. Prototype reconversion, the class table mapping, environment presets and the
container work are mechanical once those are settled.

### 8.3 Core changes the plan needs (small, additive)

1. `tiles` in `render.load` (5.2). 2. `groundClasses` for any renderer that asks (4.3). 3. Optional `coverage` in the
hello (5.5). 4. For several renderers: route sensor groups by renderer, since `serving()` today sends every capture to
the one renderer with the most matching outputs [R], so a second Omniverse instance (another GPU) would sit idle.

## 9. Licensing, data and limits

- **MetaHuman**: the CARLA-converted photoreal walkers (`peds24`, all 25 bodies) fall under Epic's MetaHuman terms: not
  to build or enhance a dataset or to train or test models [R: LICENSING.md]. The USD export already converted them
  (`BP_Walker_*` prototypes in `out/usd/models/peds` [R]). The Omniverse client should draw only the Rocketbox set
  (`rb27`, MIT, its own textures [R: rb27/manifest.json `license`]) unless told otherwise, whatever the core runs. With
  `--pedestrians procedural` the core sends no walker variants [R: session.mjs] and the renderer picks bodies from its
  own pool by the record's `variant` [R: actor-tracks.md], so Rocketbox bodies serve that mode. Check that rb27's
  props and clips use no peds24 assets (the clips are 100STYLE, CC BY 4.0 [R]).
- **Attributions** on rendered output: "© OpenStreetMap contributors" (ODbL produced work), "CARLA Simulator
  (carla.org), CC BY 4.0" where vehicles or walkers appear, plus 100STYLE (CC BY 4.0), Rocketbox (MIT notice), the two
  Sketchfab vehicles (CC BY 4.0) [R: LICENSING.md].
- **NVIDIA**: Isaac Sim 4.5 and its Kit SDK and RTX are NVIDIA-licensed; the Isaac Sim 5.x sources are Apache 2.0 but
  still need the NVIDIA-licensed Kit components [N: IsaacSim LICENSE]. Shipping the container or Kit to customers needs
  a legal read of NVIDIA's Isaac Sim additional software licence [I].
- **What this backend cannot do**: physics stays the core's (kinematic traffic and walkers; no PhysX contact
  dynamics); the API's sensors are cameras only (rgb, semantic, instance, depth, boxes) plus the core's obstacle query
  [R: bridge.js]; Omniverse's lidar and radar are not reachable without a protocol addition; until the later phases:
  no rain, unlit signal lenses, box trains, no boats or fountains, seated walkers standing, coverage limited to the
  converted tiles, and ground classes no finer than the core's surfaces.

## 10. Questions whose answers change the plan

1. Which sensors and rates matter most (RGB only for visual checks, or every label every tick)? Labels decide M2's
   priority and the subframe count.
2. Is training or test data a use case? It fixes the walker set (Rocketbox only) and makes label determinism a hard
   requirement.
3. Scale: the Harlem block, a few districts, or the whole city? Whole-city coverage is M4 and a ~20 GB asset build.
4. Headless servers (Docker, no display, WebRTC to watch) or a desktop window? Server use drops option B and needs the
   host-network container.
5. One GPU or several, one or several Python clients and cameras per core? Several GPUs need the routing change 8.3.4.
6. Is Isaac Sim 4.5 fixed (driver 535 constraint [R: docs/omniverse.md]), or may we move to 5.x (newer Replicator,
   drivers 580+)? The design holds for both; APIs and bugs differ.
7. Ground classes: parity with Unreal (G2, a hub change) or the client's own mesh labels (G1)?
8. Must Omniverse match Unreal's look and content (cells, landmarks), or is it a separate product tier where the tile
   export is enough?

### Recommended defaults (2026-12-03, for owner approval; used by the plan until answered)

| # | recommended default | why |
|---|---|---|
| 1 | RGB, depth and semantic every tick from M0 (measured p95 221 ms); instance and labels from M2; one sensor group at full rate | the measured budget fits one group; a second product costs +400 ms |
| 2 | Treat dataset generation as a use case: Rocketbox and procedural walkers only, labels bit-identical across two runs | the MetaHuman terms forbid the CARLA-converted bodies for datasets; changing later costs more than deciding now |
| 3 | The 24-tile Harlem block plus the far skyline for the MVP; districts (M4) only after the MVP is accepted | whole-city is about 15 to 38 GB, about 29 h of conversion, and hits Kit's 65,533 semantic-instance limit |
| 4 | Headless Docker on the host network as the product path; the desktop window stays an artist tool | the M0 host already runs this way and the check is automatable |
| 5 | One GPU and one Omniverse renderer; multi-GPU routing deferred | a hub routing change for no MVP gain |
| 6 | Stay on Isaac Sim 4.5 (driver 535 and up) until the MVP is accepted; re-run the spikes before a move to 5.x | every measurement here is on 4.5; the 5.x drivers (580+) are a deployment constraint |
| 7 | Ground classes by the core, as for Unreal (G2: a two-line hub change), with the tile meshes' own labels as the fallback | class parity with Unreal is the acceptance test; the meshes are already labelled |
| 8 | The tile export is enough: no cell, chunk or landmark parity with Unreal | those need the cell cache, absent here, and a separate converter |

## 11. Not verified

- The proposal was written without running Kit; the spikes and milestone M0 have since run on this machine (section 12).
  Every Omniverse performance number not marked [M] is still an estimate, and S4 to S7 have not run.
- NVIDIA's Replicator reference pages were not reachable (HTTP 403/404 to the reader); annotator names and behaviours
  come from search extracts of NVIDIA's docs, an NVIDIA staff forum answer and the IsaacSim tracker, and from the repo's
  own mask test. Exact 4.5 signatures (`rep.orchestrator.step` arguments, `instance_id_segmentation` info keys, depth
  background value) must be checked in S1.
- Whether `.usdc` crate versions, USDRT/Fabric writes, UsdSkel live skinning, primvar-driven preview materials and many
  lights behave in Kit 106.5 as assumed: spikes S3-S7.
- The size of the hub's actor region in practice (actors per tick) and the cell cache content (absent here).
- NVIDIA's licence terms for redistribution: not reviewed.

## 12. Status at 2026-12-03 (measured)

Run on the 24-tile Harlem block, RTX 3090, headless Kit 106.5 in Docker, against the real core (`valdrada_omni/check_m0.py`):
hello, `render.load`, `world.wait_until_loaded` and 100 `world.tick()` calls with rgb, semantic and depth captures all work;
9 of 9 checks pass; tick p50 176 ms, p95 221 ms; semantic shares road 49.8 %, building 32.5 %, vegetation 8.2 %,
sidewalk 7.2 % for the first frame. At this date no actors were drawn (M1) and instance and labels were not served
(M2); both are now implemented, see the M2 part 1 paragraph below. Spikes: S1
passes (aa off, `rt_subframes` 2, p95 131 ms, projection RMS 0.34 px; a second render product costs +400 ms), S2 passes
after an exporter fix (the roof-equipment prototypes were abstract prims that RTX never draws), S3 partly passes (batched
`XFormPrim` 1.5 ms and PointInstancer 1.1 ms p50, Fabric plus PointInstancer 4.7 ms; plain USD writes are far over
budget), S4 to S7 not run. New finding: Kit's semantic tables hold 65,533 instances and the full scene has 137,774
(each point-instanced prop counts), so the host drops the roof-equipment labels at load; whole-city coverage must budget
labelled instances. Reports: `tools/usd/omniverse/spikes/` and `tools/usd/omniverse/valdrada_omni/README_M0.md`.

**M2 part 1 (2026-12-06, commits `4fedf25`, `b97536e`).** The Omniverse side is no longer missing instance and labels:
the hello serves `rgb`, `semantic`, `instance`, `depth` and `labels` from one render product, with `amodal: false` by
default. The visible instance plane, the full labels block, visible boxes and 3D pose are delivered; the instance readout
uses Replicator's annotator cache (`read_ms` p50 `instance=0.8`, was 364.7), and the three unmodified tutorials
(`bounding_boxes.py`, `segmentation.py`, `record_dataset.py`) pass. `check_m2.py` passed **30/31**; the only failure is
the +30 ms instance-cost target: capture total p50 92.2 → 208.3 ms (**+125 ms**, true p95), with ~1 ms readout and the rest the
instance AOV pass (+78 ms step) and plane conversion (+32.7 ms). Amodal remains off by default; `--amodal-cuboid` opts
into a projected-cuboid approximation, not UE's scene-hidden second pass. `check_step0.py` proves the API path's depth
is the tick's own capture. Full numbers: `tools/usd/omniverse/valdrada_omni/README_M2.md`.

**M3 environment (2026-12-07).** Built: four presets from Unreal's sun table, one clamped dome per preset plus a
5.44-lux moon, ACES, Unreal's per-camera meter (auto/manual/compensation), and night emission from `env.night` (4,498
window material slots, 64 street lamps, 12 vehicle beams). `check_m3.py` is **33 passed / 0 failed / 3 skipped**; the
skips are the separately run `check_m2.py` 30/31 and `check_m1_walkers.py` 12/12. Measured: preset medians
39.3 > 35.0 > 24.2 > 15.6; meter p50 1.5 ms; preset switch p50 133 ms; emission switch 121 ms. Deviations: `dome_k`
fitted on one view (golden 0.7, dusk 0.55), meter gain 1.0 with a ±0.1 EV dead-band (Unreal 1.65), 4 warm passes on a
cut (Unreal 16), beams a uniform 28° cone. Rain remains undrawn by owner decision; `fog`/`aerial`/`atmosphere` and
non-`Expo` film keys are logged and ignored. Full numbers: `tools/usd/omniverse/valdrada_omni/README_M3.md`.

## Annex A. The CARLA-modelled API on Omniverse: coverage, delta and conformance

Added 2026-12-03 because the repository had no single statement of which CARLA surfaces the Valdrada API keeps and which
it does not; section 0 refers here. It is a specification of the delta and of how conformance is claimed, not a second
design: the architecture stays section 2.

### A.1 What "CARLA-compatible" means here

The deliverable is the **Valdrada Python API** (`spatialtwin`, `PythonAPI/`, reference `docs/api/python_api.md`), which is
modelled on CARLA's `carla` package (same object model and verbs where the NYC simulator has them: `Client`, `World`,
`Map`, blueprints, `spawn_actor`, `Actor`, `Vehicle`, `Walker`, `Sensor.listen`, synchronous `world.tick`), and its wire
protocol (`docs/api/protocol.md`) with the renderer protocol `valdrada.render/0` behind it. It is **not** CARLA's `carla`
package, its RPC protocol or its server: a script written against `import carla` runs only if it stays inside the
surfaces below, with `spatialtwin` as the module and the Valdrada blueprint ids (`vehicle.taxi2`, `walker.pedestrian.NNNN`).
A third-party tool that imports `carla` directly (for example CARLA's ROS bridge or the Scenario Runner) is out of scope.

### A.2 Who serves what (the Omniverse client's part)

| API surface (docs/api/python_api.md) | served by | Omniverse client's part |
|---|---|---|
| `Client`, `World.tick`, `apply_settings`, synchronous mode, `get_snapshot`, `wait_until_loaded` | the Node core | answers `render.load` / `render.loaded` so `wait_until_loaded` returns; one capture per sensor group per tick inside the tick |
| `spawn_actor`, `Actor` (`get_transform`, `set_transform`, velocity, `destroy`), `Vehicle.apply_control`, `set_autopilot`, `Walker.apply_control`, `WalkerAIController`, blueprint library, `Spectator` | the core (simulation, traffic, signals, bodies) | draws every actor the core sends in `render.state` (M1); owns no simulation |
| `Map` (`get_spawn_points`, `get_waypoint`, `get_junctions`, `plan_walk_route`, `get_surface`, geolocation), `get_traffic_light_state` | the core | none |
| `set_weather` (`time_of_day`, `rain`), `set_ambient_traffic` | the core decides, the renderer draws | day, golden, dusk and night presets and night emission (M3); rain later |
| `sensor.camera.rgb` | the renderer | Replicator `rgb`, `rgba8` plane (M0, measured) |
| `sensor.camera.depth` | the renderer | `distance_to_image_plane`, `depth_f32` plus `depth_max` (M0, measured) |
| `sensor.camera.semantic_segmentation`, `world.get_semantic_classes` | the renderer (the core owns the 37-class table) | `semantic_segmentation` mapped to the table's ids (M0 for the classes labelled in the tiles; ground per Q7) |
| `sensor.camera.instance_segmentation`, `sensor.camera.bounding_boxes`, `ObjectLabel` (visible and amodal boxes, occlusion, 3D pose, `actor_id`) | the renderer, labels turned into API form by the core | `instance_id_segmentation_fast` plane, the full labels block and visible boxes/pose (M2 part 1, measured); amodal/occlusion only behind `kit_host.py --amodal-cuboid` and off by default |
| camera attributes `fov`, `image_size_*`, `sensor_tick`, `amodal`, `min_pixels`, `exposure_*` | the core (grouping, timing) | honours `fov`, size, `sensor_tick`, `min_pixels` and the `amodal` count where the renderer has amodal enabled; `amodal` fields are off by default (`--amodal-cuboid` opts in); exposure is M3. `render_mode=pathtrace` is not served (A.3) |
| `start_take` / `stop_take` (take recording) | the core | none (replay of takes through the client is M5) |
| `Vehicle.get_obstacle_ahead` (the obstacle query) | the core | none |

### A.3 CARLA surfaces this deliverable does NOT cover

**Not in the Valdrada API on any backend** (checked in `PythonAPI/spatialtwin` and `docs/api/python_api.md`; the names are
CARLA's):

| CARLA surface | status here |
|---|---|
| Lidar (`sensor.lidar.ray_cast`, semantic lidar), radar, IMU, GNSS, collision, lane-invasion, DVS, optical-flow and normals cameras | absent. The sensors are the five cameras listed above plus the obstacle query. Isaac Sim's RTX lidar and radar are not reachable without a protocol addition and a core request path |
| Vehicle physics: `VehiclePhysicsControl`, wheel and gear parameters, tyre friction, PhysX dynamics, `set_simulate_physics`, forces and torques | absent. Traffic and walkers are kinematic; `role_name=hero` with `physics=arcade` uses the play mode's simplified dynamics inside the core. Omniverse's PhysX is not used |
| Traffic Manager (`client.get_trafficmanager`, per-vehicle speed, lane-change and following parameters, hybrid mode) | absent. `Vehicle.set_autopilot(True, route=[...])` is the only traffic control |
| Traffic lights and signs as actors (`TrafficLight.set_state`, `freeze`, `get_group`) | absent. `world.get_traffic_light_state(heading)` reads one global 40 s cycle |
| `client.load_world`, other maps, OpenDRIVE import or export, map layers, level building and environment-object queries (`get_level_bbs`, `get_environment_objects`) | absent. One city; the map is queried through `Map` |
| `BatchCommand` / `apply_batch_sync`, the CARLA recorder and replayer (`start_recorder`), `world.on_tick`, `Sensor` events other than cameras | absent. The Valdrada equivalent of recording is `start_take` |
| Pedestrian bone control (`WalkerBoneControl`), actor lights (`VehicleLightState`), vehicle doors, procedural weather beyond `time_of_day` and `rain` (fog, wind, wetness, sun angle) | absent from the API; the state's lamp byte exists in the protocol and is drawn by the renderer (M1) |

**In the API but not served by the Omniverse client at the MVP** (served by the Unreal and three.js clients today, or
later phases):

| surface | Omniverse status |
|---|---|
| `render_mode=pathtrace`, `samples_per_pixel` | not served (RTX path tracing is a later option, M6); the capture answers with the raster frame as the three.js build does |
| UE-exact amodal boxes and occlusion | visible boxes are served since M2 part 1; UE's scene-hidden second pass is not. `--amodal-cuboid` adds a projected-cuboid approximation only (off by default) |
| rain, fog and per-lens signal heads, boats, fountains, wheel-accurate trains, sitting walkers | later phases or not planned (section 9) |
| more than one sensor group per tick at full rate | the second render product cost +400 to +520 ms in spike S1; a second group in the same tick is not served at full rate until the render path is changed (no design chosen yet) |
| photoreal pedestrians converted from CARLA | not drawn by this backend (MetaHuman terms, section 9); Rocketbox and procedural bodies only |

### A.4 How conformance is claimed

The claim "the Valdrada Python API runs on Omniverse" is made, per milestone, only when these pass against the real
core with the Omniverse client attached and no other renderer:

1. `PythonAPI/examples/quickstart.py` and `intersection_120_amsterdam.py` run to the end and write images (M1 for
   the vehicle-camera parts).
2. `generate_traffic.py` and `benchmark.py` run; the benchmark's per-step time is reported next to the Unreal numbers
   in `docs/api/python_api.md` (Performance).
3. The tutorials in `docs/tutorials/` for cameras, segmentation, depth, bounding boxes and controlling actors produce
   outputs of the documented shapes and dtypes (M2 for segmentation and boxes).
4. The acceptance tests of section 8.2 per milestone (histogram distance to Unreal, depth of a known pixel, label key and
   box overlap, determinism of labels across two runs).
5. Any API call the client cannot serve fails with the documented error (`needs_renderer`), never a hang or a silent
   black frame.

Status on 2026-12-03: items 1 to 3 are not yet run. The M0 part of item 4 has run (section 12). Absence in A.3 was checked by searching `PythonAPI/spatialtwin`, `docs/api/python_api.md` and `core/api` for the CARLA names.
