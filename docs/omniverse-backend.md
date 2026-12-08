# Omniverse as a renderer backend

!!! note "Status: M0 and M1 done; M2 labels part 1 done"
    Omniverse today displays the USD export described in [Valdrada in NVIDIA Omniverse](omniverse.md), and the renderer client serves rgb, semantic, depth, instance and labels captures on the 24-tile Harlem block. M0 (link, RGB), M1 (road users), M2 part 1 (visible instance segmentation, labels, bounding boxes and 3D pose; amodal off by default) and M3 (four environment presets, per-camera exposure, night windows/lamps/beams; rain still undrawn) pass their checks. Streaming (M4) is not started. The backend is designed ([full proposal](omniverse-proposal.md)) and planned in phases M0 to M6; see the status table at the end of this page.

This page describes the planned backend: a renderer client of the core, like the [Unreal Engine 5 client](ue-client.md), that answers the Python API's cameras from NVIDIA Omniverse (Isaac Sim 4.5, Kit 106.5, RTX). The simulation, the actors, the map and the API stay in the core; Omniverse draws the core's state and returns images. Performance numbers below are the proposal's estimates unless the plan page or the proposal's status section marks them as measured (M0 capture ticks and spikes S1 to S3 were measured).

## Architecture

The client is **one Python program running inside Kit**, in Isaac Sim's standalone `SimulationApp` mode, headless in the container. It is not a process outside Kit driving it: Kit exposes no out-of-process scene API fast enough for per-tick transforms. Proposed layout is `tools/usd/omniverse/valdrada_omni/`, with `link.py` (framing, reader thread), `client.py` (dispatch), `actors.py` (pools, ATRK parsing with `numpy.frombuffer`), `walkers.py`, `capture.py`, `env.py` and `stream.py`; `__main__.py` is the headless app and `extension.py` the optional interactive window.

The **link thread** connects to the core's port, retrying every second, parses `[u32 big-endian length][u8 kind][payload]` frames (kind 1 JSON, kind 2 blob) into a queue, and sends under a lock so any thread may answer. USD and Kit calls stay on the **main thread** only; the reader thread never touches the stage. Every (re)connection sends `render.hello` again, and a shutdown answers pending captures with `renderer_exiting`, as the Unreal plugin does.

The **main loop** drains the queue, applies actor adds and removes to pools, writes the tick's poses in one `Sdf.ChangeBlock` (wheels as rotation ops), then answers each capture. It renders the named camera from the last applied state and reads the planes back; a capture that cannot be served gets `unsupported_output` instead.

```mermaid
flowchart LR
    core["Core: simulation, API, render hub"]
    proto["valdrada.render/0 over TCP"]
    omni["Omniverse client: Python in Kit"]
    rep["Replicator annotators on render products"]
    rr["render.result: planes and labels"]
    py["Python client: valdrada package"]

    core -->|"render.hello, render.load, render.state + ATRK blob, render.capture"| proto
    proto --> omni
    omni -->|"pooled prims, camera, one render per group"| rep
    rep -->|"rgb, depth, semantic, instance planes"| rr
    rr -->|"render.result + blobs over the same socket"| core
    core -->|"sensor events for the capture's sensors"| py
```

A synchronous tick is ordered by the core: state first, then the captures due at that tick, primary group first.

```mermaid
sequenceDiagram
    autonumber
    participant py as Python client
    participant core as Core
    participant omni as Omniverse client

    py->>core: world.tick()
    core->>core: step the simulation
    core->>omni: render.state frame N + ATRK blob
    core->>omni: render.capture capture 33, primary, rgb + depth + semantic
    omni->>omni: apply adds and removes, write poses in one Sdf.ChangeBlock
    omni->>omni: step the group's render product, rt_subframes = k
    omni->>omni: read annotators, convert planes and labels
    omni-->>core: render.result capture 33 + blobs
    core-->>py: sensor events, then the tick answer
```

Render products are created once per group key (width, height, fov) and kept; idle ones stop updating with `render_product.hydra_texture.set_updates_enabled(False)`, because a render product renders on every app update otherwise. Each keeps its own temporal history, as the protocol asks of an RGB group. `rep.orchestrator.step(...)` with `rt_subframes=k` settles temporal accumulation and moving objects; there is no timeline in the live client, so every value is written at the default time code. The camera is a `UsdGeom.Camera` per group using the capture's `pos` and `quat` unchanged: the tiles' frame (metres, x east, y up, z south) is the stage's frame, and both three.js and USD cameras look down their local -Z.

## Messages

| Message | Direction | What the Omniverse client does |
|---|---|---|
| `render.hello` | to core | Announces `renderer: "omniverse"`, the `outputs` it serves (`rgb`, `depth`, `semantic`, `instance`, `labels`), `max_size`, `tier` and `amodal: true`; repeated on every reconnect |
| `render.load` / `render.loaded` | both | Resolves the load set to 512 m tiles, loads and unloads payloads with hysteresis, and answers `render.loaded {frame, seq, pending, resident}` whenever `pending` changes; the echoed `seq` must match or the core ignores it |
| `render.state` + 1 blob | to client | Processes `actors.add` / `actors.remove` (static fields, parked vehicles, `api: true` on API actors) and `signals`, then the ATRK v1 frame block; in asynchronous mode applies every add and remove but only the newest block's poses |
| `render.capture` | to client | Renders the last applied state from the named camera, with `exposure`, `amodal` and `min_pixels`; answers one `render.result` with the planes in `outputs` order, or `{"error": {"code": "unsupported_output"}}` |
| `render.result` + blobs | to core | Carries `capture`, `frame`, `width`, `height`, `outputs`, `labels`, `depth_max` and `timing`; the core turns labels into the protocol's API form and emits one `sensor` event per sensor |

The hub sends the first state right after the hello and an idle state at most every 100 ms on `dt` 0 frames; a capture times out after 180 s, so the client answers an error before that. In the MVP one client serves the core, and its sensor groups are rendered one after another, the primary first; the protocol allows a second renderer for other groups.

## Outputs

One RTX render per capture serves all five outputs: Replicator's annotators read render variables of the same frame, so labels and depth cost little beyond the beauty frame. Unreal needs several scene captures for the same set.

| Output | Replicator annotator | Conversion to the protocol's blob |
|---|---|---|
| `rgb` | `rgb` (uint8 H × W × 4) | `rgba8`, alpha 255, with the capture's exposure and tone mapping applied |
| `depth` | `distance_to_image_plane` (float32 metres along the optical axis) | `depth_f32` little-endian, rows top to bottom; no hit or beyond `far` becomes `depth_max = min(far, cap)`, reported in params |
| `semantic` | `semantic_segmentation`, `colorize: False`, `semanticTypes: ["class"]` (uint32 ids plus `idToLabels`) | `class_u8`: the annotator's label name mapped through the hello's class table; `BACKGROUND` with depth at `depth_max` becomes 1 (sky), `UNLABELLED` becomes 0 |
| `instance` | `instance_id_segmentation`, `colorize: False` (uint32 per drawn prim plus an id-to-prim-path map) | `instance_rgba8`: prim path prefix to road user, `code = (label × 3635641) mod 2^24` written as r, g, b; everything else 0. The API decodes with 5029001 |
| `labels` | computed from the instance plane; optional `bounding_box_2d_loose` and `_tight` | No blob. Rows `id, code, class_id, class, key, bbox, area, truncated`, `pose {pos, yaw, dims, speed_mps, moving, kind}`, and Unreal's camera block; `min_pixels` filter, largest first |

Amodal boxes (`amodal` > 0) come from Replicator's loose 2-D box, which covers an entity whatever occludes it, and the tight box's `occlusionRatio`. That is a truer amodal box than Unreal's, whose occlusion ignores other road users: a documented difference, not a bug. It needs each road user to be one semantic entity, its root prim labelled. Albedo and normal (Unreal's denoiser guides) map to Replicator's `DiffuseAlbedo` and `normals` annotators, both after the MVP.

## The core's state in USD

Creating or deleting prims makes Kit resync the scene; hiding, showing and moving existing prims is cheap. Each kind therefore has a pool of pre-built actor prims under a session-layer `/Valdrada/Actors`, made visible and bound to an id on `actors.add`, hidden on `actors.remove`, and grown in batches on `dt` 0 frames. Unreal uses slots the same way.

| State (docs/specs/actor-tracks.md) | USD | Per tick |
|---|---|---|
| vehicle record, 52 bytes | `Veh/<kind>/S<slot>` Xform referencing the kind's prototype (fleet24 GLB, body, wheels split by `_WHEEL` 1-6 at the hello's `hubs`, rear body split at `articulated`) | Body matrix from x, y, z, q; wheels spin about the axle, front pair steered by `steer`; rear body by `bend`; lamps by `lamps` |
| parked vehicle (`actors.add` `type: parked`) | Same vehicle pools, static pose | None; paint from `col, metal, grime, rough` |
| walker record, 44 bytes | `Ped/<body>/S<slot>` SkelRoot from `peds_to_usd.py` prototypes, scale `sxz`, `sy` | Feet position and yaw; gait from `phase`, `hz`, `amp`, `pace` |
| signal byte per junction (`signals`) | The tile furniture's signal heads (`signalMast` Head variant) | Lens states, after the MVP; Unreal does not light them either |
| train car record, 72 bytes | A box of the kind's size in the MVP, as Unreal; the page's car models later | Body, trucks, doors |

Model frames need care: an ATRK vehicle faces +z with its left at +x, while `glb_to_usd.py` baked models to face +X for `sim_to_usd.py`'s fixed turn. The live client must reconvert prototypes in the GLB's own frame (+Z forward) so the record's quaternion applies without a turn, and must split wheels and lamps that today's converter merges or drops. Only 17 of the fleet's 33 models were converted (those in the recording); the client needs every `vehicle_kinds` entry.

Ids and instance keys follow the core: `veh:<kind>:api<id>` and `ped:api<id>` for API actors (`api: true`, ids below 1,000,000), the core's own id otherwise. Labels are numbered per session in key order, and `code = (label × 3635641) mod 2^24`. Classes: buses 20, vans and trucks 21, other vehicles 19, walkers 23. Each road user is its own prim subtree, so Replicator's per-prim ids map straight to a slot; point instancers appear only in static content.

## Semantic classes

The class table is the core's 37 `CLASS_ROWS` (0 unlabeled and 1 sky through 36 rail_track). Labels go on as `semanticType "class"` with `semanticData` set to the class **name**, so the client builds its id-to-class LUT from the hello's `classes` rather than from hard-coded ids. `tools/usd/label_semantics.py` is extended from its current `rooftop` / `building` / `rooftop_equipment` names to this table; the extra names move to a second semantic type (`part`) for the highlight script, and the annotator filters to type `class`. Exactly one level of each subtree is labelled: nested labels may be merged into a combined label, which would break the name lookup.

| Source in the export | Class |
|---|---|
| `/Tile/Buildings/B####`, `B####_Store`, `Roof_*` | 2 building (Cityscapes counts roofs as building) |
| `/Tile/RoofClutter/I_*` instancers and prototypes | 34 roof_structure |
| `/Tile/Ground/Asphalt`, `/Tile/Roads/R####` | 3 road, or left to the core (below) |
| `/Tile/Ground/Sidewalk`, `Curb`, `Grass`, `Terrain` | 4, 5, 16, 15 |
| `/Tile/Ground/PaintWhite`, `PaintYellow` | 6 road_marking, 8 lane_marking_yellow |
| Tile furniture instancers and `furniture_to_usd.py` kinds | 24 to 33 by pool name, as `segRender.js` `POOL_EXACT` classes them; the rest 29 street_furniture |
| Tree instancers (trunk and crown) | 17 vegetation |
| Far tiles: walls and roofs / terrain / water | 2 / 15 / 18 |
| Road users | 19 to 23 per kind; train cars 0 until a class is decided |
| Sky (no geometry) | 1, from `BACKGROUND` plus depth at `depth_max` |

Point instancers are the critical risk: Replicator did not segment the rooftop-equipment instancers in the repo's test, although both the instancers and their prototypes were labelled, and NVIDIA's tracker has a confirmed case of labels on point-instanced prototypes being ignored with instanceable references. Trees (about 10,000 in the block) and all street furniture are point instancers, so this decides whether vegetation and furniture classes can be labelled at all. Spike S2 tries labels on prototypes in place, prototypes under the instancer, then per-instance instanceable Xforms instead of a PointInstancer.

Ground classes have two routes. **G1** labels the tile's ground meshes directly: road, sidewalk, curb, paint and grass come from the split meshes, but gutter, bus lane, bike lane, plaza, footpath and detectable warning are not separate in the tile soups and read as road or sidewalk. **G2** leaves asphalt, sidewalk, grass and terrain unlabelled and lets the core fill them from its surfaces with the depth plane, as it does for Unreal; it needs a small hub change to run `groundClasses` for a renderer that asks. G2 is recommended for parity with Unreal; the client labels curb and paint.

## Streaming and coverage

The protocol's load set carries 128 m cells and L4 to L6 chunks, which come from the cell cache; that cache is absent on this machine, so every load set would be empty here, and no glTF-to-USD cell converter exists. The MVP therefore uses the export's unit, the 512 m tile, and the client resolves the load set to tiles itself.

| | Tiles (export, MVP) | Cells and chunks (protocol) |
|---|---|---|
| Source | `client/public/tiles/t_*.bin`, 3,532 near and 261 far tiles | `cell.glb` per 128 m cell, L4 to L6 chunk glbs |
| Converter | Exists: `city_to_usd.py`, `tile_to_usd.py`, `trees_to_usd.py`, `furniture_to_usd.py`, `far_to_usd.py` | New: glTF with meshopt and `EXT_mesh_gpu_instancing` to USD |
| Classes | Labelled after the fact | Carried in the package, exact parity with three.js and Unreal |
| On this machine | Yes | No (cell cache absent) |

The MVP loads the 24 tiles of the Harlem block at start, static, and reports `pending` 0 once; a camera outside the block draws far tiles and nothing near. The block is a 5 × 5 ring of 512 m tiles around W 120th St and Amsterdam Ave, less corner tile `0_-8`, which is not in the compiled city, plus the far skyline within 8 km. It held 4.8 to 6.4 GiB of GPU memory and about 24 GB of host RAM including Kit. One stage for the whole city is not attempted.

Whole-city cost is estimated from the 24-tile export:

| Item | Per unit | Whole city (estimate) |
|---|---|---|
| Near tile layers | ~10.8 MB of text a tile | ~38 GB as `.usda`; ~15 GB as `.usdc` |
| Trees and furniture layers | ~2 MB a tile | ~7 GB |
| Far tiles | ~3.8 MB a tile | ~1 GB |
| Conversion | ~0.5 min a tile, one process | ~29 h serial; ~4 h on 8 workers if RAM allows |

Phase 2 adds tile streaming, with `tiles` added to the hub's `render.load` so the core stays the one that decides; M4 streams the whole city with unload hysteresis and a tested RAM ceiling. Unload a tile only past one ring of hysteresis; textures load asynchronously in RTX, so `pending` stays above 0 until Kit reports the stage's assets loaded.

## Environment

`render.state.env` drives a small set of stage changes, applied only when a value changes.

| Field | Omniverse |
|---|---|
| `time_of_day` (`day`, `golden`, `dusk`, `night`) | Sun `DistantLight` direction and intensity from Unreal's elevation/azimuth table (42/128, 15/205, -3/262, -14/280), with key `3.4 sqrt(sin elevation) × SunK`; a Kit-created sky dome per preset with a Poly Haven HDRI, because a `DomeLight` written by `usd-core` is ignored by RTX |
| `night` (0 to 1) | Emission of lit windows, lamps and headlamps. The exported tiles carry no night parameter, so M3 appends an overlay whose emissive window masks are scaled on change; 64 nearby street-lamp `SphereLight`s and 12 vehicle beam `DiskLight`s are separate lights, and the lamp-lens materials switch with the factor |
| `rain` | Not drawn, as in Unreal; wet-ground material edits later, no rain streaks without custom work |
| `clock` | Blinkers and sirens flash on the client from the shared clock, as the protocol asks; water and fountains later |
| Capture `exposure` (`auto`, `manual`, `compensation`) | RTX tone mapping is global, so it is set per capture; Unreal's per-camera metering (EV toward the time of day's key, clamped) is ported for deterministic, per-camera results |

Lighting is a known risk in Kit 106.5: 2,000 lamp lights in the block at 720p is spike S7, and the many-light behaviour is not assumed.

## Performance

Estimates only, 1280 × 720, RGB + depth + semantic, synchronous, RTX 3090 — nothing was measured inside Kit for the proposal.

| Step | Estimate |
|---|---|
| Apply state (300 actors, wheels, walkers) | 5 to 20 ms in USD Python; 2 to 5 ms with Fabric |
| Render with `rt_subframes` 1 to 3 | 30 to 60 ms (the exported viewport ran at 50 to 60 fps) |
| Annotator readback to numpy (4 planes, ~15 MB) | 5 to 15 ms |
| Conversion, labels, socket | 5 to 15 ms |
| **Total** | **~50 to 110 ms, or 9 to 20 ticks/s** |

The baseline to beat is Unreal's 0.14 to 0.26 s a tick for RGB + depth at 1280 × 720 (RTX 6000 Ada, low tier), after a 2.4 s first tick; each further sensor group there adds its own render. Labels and depth are expected to be bit-identical between runs of the same script; RGB will not be, so acceptance states an RGB tolerance (PSNR), not identity. Spike S1 measures tick p50/p95, whether the returned frame shows the tick's own poses, ghosting per subframe count, semantic edge noise, first-capture time and memory per render product before any of this is relied on.

## Differences from the Unreal client

The API, the simulation and the wire protocol are the same; what differs is what the renderer draws and how it is built.

| | Unreal Engine 5 client | Omniverse backend (planned) |
|---|---|---|
| Process model | Two processes: bundled core plus a UE5 application, driven from Python | One Python program inside Kit, headless in Docker, plus the core |
| Capture cost | Several scene captures per tick; each sensor group renders | One RTX render per capture serves rgb, depth, semantic, instance and labels |
| Amodal boxes | Occlusion ignores other road users | Replicator's loose box plus `occlusionRatio`, so other road users count |
| City unit | 1 km blocks of 128 m cells near cameras, far chunks of 1 to 8 km | 512 m tiles from the export for the MVP; cells only in a later phase |
| Ground classes | The core fills them from its surfaces | G2 recommended for parity; G1 labels the meshes, coarser |
| Pedestrians | The photoreal crowd's bodies | Rocketbox bodies by default (licensing), whatever the core runs |
| Trains | Modelled cars, rigid trucks and doors | Boxes of the kind's size in the MVP |
| Night | Windows and lamp heads glow; street lamps cast no light | Emissive windows and lamp heads, 64 nearby street-lamp lights and 12 vehicle beam lights (M3) |
| Rain and signals | Rain not drawn; one global signal cycle, lenses not lit | The same |
| Coverage | Whole city streamed | The 24-tile block static, then streaming in phase 2 |

## Licensing

- **MetaHuman**: the CARLA-converted photoreal walkers (`peds24`, 25 bodies) fall under Epic's MetaHuman terms: not to build or enhance a dataset, or to train or test models. The USD export already converted them. The Omniverse client draws only the Rocketbox set (`rb27`, MIT, its own textures) unless told otherwise, whatever the core runs; Rocketbox also serves the core's `--pedestrians procedural` mode, where the renderer picks bodies by `variant`.
- **Attributions on rendered output**: "© OpenStreetMap contributors" (ODbL produced work), "CARLA Simulator (carla.org), CC BY 4.0" where vehicles or walkers appear, plus 100STYLE (CC BY 4.0), the Rocketbox MIT notice and the two Sketchfab vehicles (CC BY 4.0).
- **NVIDIA**: Isaac Sim 4.5, its Kit SDK and RTX are NVIDIA-licensed; Isaac Sim 5.x sources are Apache 2.0 but still need the NVIDIA-licensed Kit components. Shipping the container or Kit to customers needs a legal read of NVIDIA's Isaac Sim additional software licence; the terms for redistribution were not reviewed in the proposal.

## Limits

- **No physics**: the core keeps the simulation; traffic and walkers are kinematic and there is no PhysX contact dynamics.
- **Cameras only**: the API's sensors are rgb, semantic, instance, depth and boxes, plus the core's obstacle query. Omniverse's lidar and radar are not reachable without a protocol addition.
- Until later phases: no rain, unlit signal lenses, box trains, no boats or fountains, seated walkers standing, coverage limited to converted tiles, and ground classes no finer than the core's surfaces.
- Labels on point-instanced trees and furniture depend on spike S2; if none of its layouts works, those classes are not served.
- Headless use needs the container on the host network (or the core bound to `0.0.0.0`) and a headless entrypoint; the current launch path requires `DISPLAY`.

## Status

Milestones from the proposal's plan; the last column is to be updated as work lands. Effort figures are the proposal's estimates.

| Milestone | Content | Done when | Estimate | Status |
|---|---|---|---|---|
| M0 link and RGB | Package skeleton, link, hello, static block load, state parsing, one RGB group, headless container | `world.wait_until_loaded()` returns; a spawned vehicle's RGB camera answers 100 ticks at p95 ≤ 250 ms | 2 to 3 wk | **done**: link, hello, load, state parsing and rgb, depth and semantic captures pass on the 24-tile block against the real core (`check_m0.py`, 9 of 9 checks; tick p50 176 ms, p95 221 ms); actors arrive in M1 |
| M1 road users | Vehicle pools for all kinds, wheels, steering, bend, paint, lamps, parked vehicles, walkers | API vehicle appears within 5 px of `get_transform`, wheels turn, 200 ticks without prim-count growth | 3 to 5 wk | **done**: `check_m1.py` all 15 checks pass, `check_m1_walkers.py` 12/12; vehicle projection, wheels/steering, pool and walker checks pass on the 24-tile block |
| M2 labels | Class table, instancer fix, ground decision, semantic, depth, instance, labels, amodal | Histogram L1 ≤ 0.10 against Unreal, known ground depth within 2 cm, bbox IoU ≥ 0.8, labels bit-identical | 3 to 5 wk | **partly done (part 1)**: the hello serves all five outputs; visible instance, labels, boxes and 3D pose pass (`check_m2.py` 30/31, three unmodified tutorials); amodal is off by default (`--amodal-cuboid` opt-in). Remaining: amodal semantics decision, +30 ms cost target (+125 ms (true p95) measured), IoU ≥ 0.8 replaced by the measured 0.61/0.54 three-part rule pending sign-off |
| M3 environment | Four times of day, night emission, exposure modes | Presets render; auto exposure converges within 10 ticks; night street readable | 2 to 3 wk | **done**: `check_m3.py` 33 passed / 0 failed / 3 skipped (the skips are the separately run regressions), four presets render, exposure converges with 0.000 EV replay error, night windows/lamps/beams pass A/B; `check_env_host.py` 24/24. Deviations: dome scalar fitted on one view, 4 warm passes, rain undrawn (`README_M3.md`) |
| **MVP = M0 to M3** | | | **8 to 13 wk, high uncertainty** | **done**: M0, M1, M2 part 1 and M3 are built and measured; the M1 vehicle p95 and M2 instance-cost waivers remain |
| M4 streaming | `tiles` in the hub, payload streaming with hysteresis, whole-city batch conversion, far tiles everywhere | 5 km drive with captures every tick, no missing tile, RAM under 40 GB | 4 to 6 wk plus about a day of compute | not started |
| M5 product hardening | Headless plus WebRTC viewing, packaging, attributions, CI smoke test against a recorded take | A clean machine runs the release; smoke test green | 2 to 3 wk | not started |
| M6 options | Cells and chunks converter, signal lenses, trains, rain, path-traced RGB, albedo and normal, multi-GPU | Per feature | 4 to 10 wk | not started |

## See also

- [Valdrada in NVIDIA Omniverse](omniverse.md): the export this backend will replace as a live client.
- [The Unreal Engine 5 client](ue-client.md): the reference renderer client and its measured baseline.
- [Omniverse backend plan](omniverse-backend-plan.md): how the milestones are being executed.
- [Render protocol (valdrada.render/0)](https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse/blob/main/docs/specs/render-protocol.md) and [actor tracks](https://github.com/dxv2k/digital-twin-valdrada-nyc-omniverse/blob/main/docs/specs/actor-tracks.md): the wire contract this client implements.
- [The design proposal](omniverse-proposal.md): every claim above, with its evidence tag, the CARLA coverage annex and the recommended defaults.
