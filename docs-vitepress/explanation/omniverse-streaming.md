---
title: How the whole city loads in Omniverse
kind: explanation
---

# How the whole city loads in Omniverse

The Omniverse renderer can now cover all of New York, not only the 24-tile Harlem block. It does it with a second
scene mode, `run_omniverse.py --stream`, that opens a master stage with nothing loaded and brings 512 m tile payloads
in and out around the cameras. This page explains how that works, compares it with the way the removed Unreal client
loaded the same city (kept as reference), and records what was measured on Kit and what is still limited. It is the explanation behind two how-tos:
[Get the whole-city USD export](/how-to/get-the-whole-city-usd) (the data) and
[Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer) (the run).

Status in one paragraph. Stream mode is **opt-in and newer than the block scene**. The 24-tile block stays the default,
is unchanged, and remains the reference for the parity gates (the checks of
[Omniverse status and open risks](/explanation/omniverse-status-and-risks)). Stream mode was driven end to end on Kit
across seven places in all five boroughs, with the evidence listed [below](#what-was-measured); its known limits are
listed [after that](#known-limits), and the main ones are that a fresh teleport takes one and a half to two minutes and that static scenery has class labels only. An earlier owner decision of 2026-12-10 that placed streaming out of scope was reversed on 2026-12-13.

## One decision, two ways to resolve it

The split that makes this possible is in the core. The renderer is told what to hold; it is never sent geometry.

1. **The core decides a load set per camera.** `core/streaming/stream.mjs` (`StreamManager`) runs inside the render hub
   (`core/api/render.mjs`), once per attached renderer, at the quality tier of that renderer's `render.hello`. It
   follows **every** camera of the tick: the view, the spectator when it is far from the view, and each listening sensor.
   The result is the `render.load` event (cells, chunks, landmarks, fading chunks), sent when it changes and before the
   step's `render.state`. See [Streaming and regions](/explanation/streaming) and the
   [render protocol](/reference/render-protocol#render-load).
2. **The renderer resolves the set to its own content.** What the set names is a world position; what a renderer loads
   for it is its own business, and the two clients have different content.

| | Unreal client (removed; reference) | Omniverse client (`--stream`) |
|---|---|---|
| What the core's set is turned into | pre-cooked levels, by name from a manifest | tile payloads of a USD master stage |
| Unit that streams | a 1,024 m block level (981 of them, up to 64 cells each), plus a 128 m kit table per cell (56,582 tables), plus quadtree far chunks L3 to L6 (1 km to 8 km; 1,576 chunks) | a 512 m near tile (3,532): city, trees and furniture in one payload, with a `_night` variant; far tiles of 2,048 m (261) split into 512 m cells |
| Reads the compiled 512 m `.bin` tiles | no: those feed the core and the USD export | no: it reads the USD export of them |
| What it is given | the set's cell keys and chunk keys (`cells`, `cells_missing`, `chunks`, `fading`, `landmarks`) | the cameras' x and z (`cameras`, asked for with `load_cameras` in the hello); the tiles are chosen from them, and the cell lists only feed the `cells_pending` count |
| Who owns the ring | the core's manager (grid per tier, keep ring, hysteresis, fades) | the renderer: the same radii as the core's simulation ring, applied by `stream.py` |
| Near and far | disjoint by construction: a far chunk is never drawn over a near block (a cut computed per load set) | disjoint by construction: a far cell is hidden exactly while its near tile is loaded |
| How content is built | baked once offline (first build 11 h 20 min on three GPUs), cooked into packages | exported once offline to `out/usd_full/` (10.1 GB), loaded as payloads at run time |
| Static labels | class only; instance ids for vehicles and pedestrians | class only on static scenery; instance ids for vehicles and pedestrians; buildings are identified through the metadata API |
| `pending` in `render.loaded` | levels and cell tables still queued, plus shader work | tiles still to load or hide, plus Kit's own file count |

The Unreal rows come from reading that client's `ValdradaStreaming.cpp`, `core/streaming/stream.mjs` and the Unreal build
notes; they were not re-measured for this page, and the client is not part of this branch. The Omniverse rows are the code in `tools/usd/omniverse/valdrada_omni/stream.py`,
`stream_usd.py` and `kit_host.py`.

On this repository's host the hub's cell cache does not exist, so the core's own set reduces to a grid of
`cells_missing` around each camera. The Omniverse client takes camera positions instead of cell keys, which is what a
tile renderer needs; the hub's `render.load` for a renderer that does not ask for them is unchanged.

## The flow

```mermaid
flowchart LR
  API["Python API<br/>set_transform, wait_until_loaded"] --> CORE["Core<br/>spectator + cameras"]
  CORE -->|"render.load<br/>cameras x, z"| HOST["Kit host<br/>stream.py"]
  HOST --> RING["Tile set<br/>ring, caps, far cells"]
  RING -->|"LoadAndUnload<br/>2 in, 4 out per update"| STAGE["scene_full.usda<br/>tile + far payloads"]
  STAGE --> KIT["Kit composes, RTX draws"]
  KIT -->|"pending, resident"| HOST
  HOST -->|"render.loaded"| CORE
  CORE -->|"wait_until_loaded returns<br/>when pending is 0"| API
  CAP["render.capture"] --> GATE["gate: 3x3 tiles round<br/>the capture camera<br/>(up to 60 s)"]
  GATE --> KIT
```

In words:

1. A script moves the spectator or adds a camera. The core's next `render.load` carries the camera positions. The core
   sends a new set when a camera crosses a 64 m cell, so a moving camera does not flood the renderer.
2. `kit_host.py` hands the cameras to `TileStream` (`stream.py`), which works out the near tiles and far tiles to hold.
3. Each main-loop pass toggles a small batch: at most 2 near payloads in and 4 out in one `Usd.Stage.LoadAndUnload`
   (far tiles load up to 8 at a time when no near tile is loading), then one
   `simulation_app.update()` so Kit composes and draws between batches. Nearest tiles load first; the farthest unload
   first.
4. `render.loaded` reports a real `pending` (tiles still to come plus Kit's file count), so
   `world.wait_until_loaded()` returns only when the ring is in.
5. A capture does not rely on that wait. The host pins the capture's camera and holds the capture until the 3 × 3 tiles
   round it are in (`--stream-gate-s`, 60 s by default), because the core itself never gates a capture on `pending`.

## What the renderer does with the set

**The ring.** A tile is wanted when its centre is within 1,000 m plus 0.7 tile (1,358 m) of any camera, and kept until
its centre is past 1,320 m plus 0.7 tile (1,678 m) of the nearest one. These are the radii of the core's own simulation
ring (`core/world/streamer.mjs`), so a camera sees the same neighbourhood the simulation loads. Around one camera that is
11 to 23 near tiles in the runs below (the count depends on where the camera is).

**Caps.** At most 49 near tiles, 8,000 buildings in them and a budget on Kit's semantic table (see below). The
3 × 3 tiles around a camera are exempt from the building and table caps, so a dense Midtown block is never cut next to
the camera; only the tile cap can cut it, and a cut shows as pending.

**Near and far.** The export splits each 2,048 m far tile into 512 m cells (`far_cells.json`). A far cell is hidden
exactly while its near tile is loaded (a visibility opinion in the session layer, written in the same batch as the near
load), and shown again when the tile leaves. Far content is shown within 8 km of a camera. The near tile and the far
cell are never drawn together, so the shells do not overlap the buildings.

**Night.** A night weather value switches every resident tile to its `_night` payload (emissive windows and lamp lights
baked in) and reloads it in place; the day variant comes back when the weather does.

**The label table.** Kit numbers every semantic instance of the stage in a table of 65,533 entries. Each tile that is
drawn takes entries, and unloading a tile gives none back. Left alone, the table would overflow after about 50 tile
loads and every plane, colour included, would come back empty. The export labels static scenery by class only, which
keeps a tile's cost small, and the host recreates the render product (an empty table) when the table reaches 44,000
entries, which costs about 3 s. The resident tiles are budgeted so that a fresh product's table fits with room to grow.
`--stream-uid-budget` and `--stream-table-recycle` set these numbers.

**What never streams.** The actor pools (`/Sim`), lights, environment, sun and camera prims live beside the tile prims
and are not touched by a load or unload, so vehicles keep their ids while the city under them changes.

## What was measured

Kit (Isaac Sim 4.5), RTX 3090 24 GB, 1280 × 720, 2026-12-13. Evidence is in `out/spikes/stream/` (gitignored, like the
other gate logs): `e2e_run10_walkers_fixedpool.log` (the final end-to-end run, pedestrians on through the fixed pool),
`e2e_v_noactors.log` (the same stack with no actors), `probes_final3.log` and `stream_probes.json` (the probes) and
`compare/` (streamed against the static block). Earlier runs, with pedestrians off, are `e2e_run7_2laps.log` and
`e2e_run8_actors.log`.

| Measure | Result | Evidence |
|---|---|---|
| Places visited | seven, twice around, 14 consecutive teleports, every capture drawn, pedestrians drawn and labelled at every place: Times Square, Lower Manhattan (Wall St), Downtown Brooklyn, St George (Staten Island), Flushing (Queens), Yankee Stadium (Bronx), then Harlem, the core's default start | `e2e_run10_walkers_fixedpool.log` |
| An API-spawned vehicle 12 m ahead | drawn at each of the seven places | `e2e_run10_walkers_fixedpool.log` |
| Two cameras in one tick (Lower Manhattan and Times Square, about 4 km apart) | every plane of both groups arrives, 87.5 s; both views are city | `e2e_run10_walkers_fixedpool.log` |
| Night at Times Square | passes: tiles reload as `_night`, the frame changes (mean 47 → 88) and is still city | `e2e_run10_walkers_fixedpool.log` |
| Building lookup | `get_building_at` resolves at all seven places | `e2e_run10_walkers_fixedpool.log` |
| A fresh teleport (`wait_until_loaded`) with actors drawn | 124 to 214 s over the 14 teleports | `e2e_run10_walkers_fixedpool.log` |
| The same with no actors | 65 to 75 s (the four places the run reached) | `e2e_v_noactors.log` |
| A nearby move | 28 to 30 s | earlier runs with an unbounded pedestrian pool: `e2e_run3.log`, `e2e_run4.log` |
| Renderer RAM | 13.9 to 15.2 GiB | `e2e_run10_walkers_fixedpool.log` |
| GPU memory | 10.2 GiB at the first place, 15.5 GiB after the 14 teleports (the second lap added 1.6 GiB) | `e2e_run10_walkers_fixedpool.log` |
| Depth error 31 km from the origin | 0.4 to 1.4 mm | `probes_final3.log` (probe M7) |
| Streamed against the static block, Harlem, four views | classes agree on 98.9 to 100 % of the pixels both draw; depth within 0.045 m | `compare/` |
| Cold start | about 8 minutes | the owner's runs; not re-derived from the logs for this page |

Two measures are not in that table because they are what the main loop does, not a result: the stage opens in about
6 s because nothing is loaded, and a capture waits in the gate (27 s at the far camera of the two-camera probe) until
its tiles are in. The stall behind the minutes per teleport is being worked on.

### What the probes marked as failing

`probes_final3.log` and `stream_probes.json` ran a set of named probes, each with the bar printed beside it. Eight passed
(RAM and GPU per tile, depth precision at ±31 km, two cameras, a dense-tile cap case, night, `/Sim` kept across rings, the
static reference frames, and the 1,000-tick leak probe M8: RSS +0.86 %, GPU +1.29 % against +1 % and +1.5 %). Five are
marked FAIL, and they are the honest edge of this work:

| Probe | Bar | Measured |
|---|---|---|
| M3 stall per tile | a batch of at most 0.5 s; a ring of 21 tiles in 30 s | a batch up to 0.74 s; 21 tiles in 58.4 s (54.2 s with the layers opened ahead on a worker thread) |
| M4 time to a drawn tile | 5 s per pair of tiles | 18.6 s to the first drawn block |
| M6 equivalence with the static block | classes at least 99 %, depth within 0.05 m, colour within 1.4/255 | classes 99.99 to 100 %, depth 0.000 m; colour 2.2 and 2.4/255 on two of four poses |
| M1 GPU memory after unload | within 5 % of before | 5,956 MiB after against 6,608 MiB before; the slope over six cycles was −8 MiB per cycle |
| M2 label table against load and unload | the table fill equals the cost of what was drawn; unload gives nothing back; a new product starts empty | the table rose with each ring and did not fall on unload, a new product started at 13,462 entries, and one recycle in three A↔B cycles kept all captures valid (0 failed); the log still marks the probe FAIL, and this page has not established why |

The M1 row means the probe could not show that memory *grows* per cycle.

## Known limits

- **Pedestrians come from a fixed pool of 240 slots** (`--stream-walker-slots`; 0 is an unbounded pool). Each slot is its
  own skinned mesh of about 11 MiB of GPU. At the cap a new walker takes a free slot of any body, or waits: it is drawn
  when a slot frees up, or when it is clearly nearer the view than the farthest drawn walker, which then waits in its
  place; a walker spawned through the API is never left out. A crowded view can still show fewer pedestrians than the core has. An
  unbounded pool filled the 24 GiB card in six teleports (23.2 GiB, then captures failed with a CUDA error). With the pool
  fixed, the 14-teleport run ended at 15.5 GiB.
- **Hiding an actor costs a stall unless it is parked.** A USD `visibility` or transform edit on a pooled vehicle or walker
  costs about 45 ms of the next `app.update` per prim (measured: 200 vehicles 9.3 s, 100 walkers 3.7 s; displayColor, material
  binds, lamp and Fabric writes cost nothing). A teleport edited about 2,000 prims and stalled one update for 30 to 90 s.
  With `--park` (default) the host moves a hidden prim 5 km under the ground with a Fabric Set and writes its pose again to
  show it. Fourteen teleports at seven places then take 17 to 45 s for `wait_until_loaded` and 38 to 62 s more for the first capture
  (67 to 97 s in all; the first capture builds a new render product, below), against 124 to 214 s and 35 to 85 s before. Evidence: `out/spikes/stream/probe_ops.log`, `e2e_fix2.log`.
- **The semantic uid table is recreated at every teleport.** Its counter (`outputs:numSemantics`) is only refreshed after a
  capture, so it reads stale during a teleport that adds ~25,000 entries; a 14-place run overflowed it at the third teleport
  (every capture empty, `Warp CUDA error 1`). The host now recreates the render product once 8 near tiles have been unloaded
  since the last one (`UNLOAD_RECYCLE`), and still retries a failed capture once on a new product, CUDA errors included.
- **Static scenery has class labels only.** There are no per-building instance ids in the semantic or instance planes;
  a building's identity comes through the metadata API (`get_building_at`, `get_buildings`). The USD building prims carry
  `bin` on 99.56 % and `bbl` on 99.99 %.
- **Teleports take minutes, not seconds.** Set `wait_until_loaded` a timeout of several minutes: a fresh place took
  124 to 214 s with actors drawn and 65 to 75 s without in the measured runs, a nearby move about 30 s. The stall is
  being worked on; `--stream-ready-block` returns earlier, at the cost of an outer ring that is still loading.
- **The label table is managed, not removed.** Unloading frees no entries, so the render product is recreated at 44,000
  entries (about 3 s). The setting is `--stream-table-recycle`.
- **A cold start takes about 8 minutes**, then the first teleport.
- **The long-run probe M8 passes now** (RSS +0.86 %, GPU +1.29 % over 1,000 ticks, against +1 % and +1.5 %); five
  other probes are still marked failing (above).
- **It is newer than the block scene.** The block run is the one the parity gates were measured on; stream mode has the
  seven-place runs above and the comparison with the block at Harlem; the parity gates were measured on the block. Rows of the parity
  matrix that were declared different by design are described in
  [Omniverse status and open risks](/explanation/omniverse-status-and-risks).
- **The public USD sets leave out the CARLA pedestrian bank** (Epic's MetaHuman terms forbid datasets built from it).
  Recorded traffic prims that name those walkers load empty; the Rocketbox pedestrians are unaffected.
- **Coverage is the near tiles' 925.9 km², streamed.** That is not a stage-size claim: the 100 km² figure that an earlier
  version of these docs gave for NVIDIA is the bounding-box cap of NVIDIA's Aerial Omniverse Digital Twin GIS pipeline
  (25 km² recommended, 100 km² hard), not a limit of Kit, RTX or USD.

## How to run it

You need the **complete** whole-city export (it can load any tile), the core's compiled tiles, the city-wide building
metadata for lookups, and the renderer image of
[Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer).

```bash
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full          # 10.1 GB, resumable
python3 tools/usd/fetch_usd.py --set full --check                                # sizes and counts
uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py       # 3,532 building shards
python3 tools/usd/omniverse/run_omniverse.py --stream --start-lat 40.758 --start-lon -73.9855
```

`--start-lat` and `--start-lon` place the core, and so the first ring, anywhere in the city; the launcher refuses them
against a core that is already running. Pedestrians are on by default through a pool of 240 slots (`--stream-walker-slots`,
0 for an unbounded pool, which filled the GPU after about six teleports; `--no-walkers` or `--no-actors`, passed after
`--`, turn them off). `--stream-ready-block` makes `wait_until_loaded` return when the 3 × 3 tiles round each camera are
in and lets the outer ring finish behind it. Then, from Python:

```python
import spatialtwin
client = spatialtwin.Client("127.0.0.1", 2000)
client.set_timeout(900.0)
client.wait_for_renderer(timeout=900.0)
world = client.get_world()
loc = world.get_map().geolocation_to_location(40.7075, -74.0113, 0.0)       # Wall St
world.get_spectator().set_transform(spatialtwin.Transform(
    spatialtwin.Location(loc.x, loc.y, loc.z + 40.0), spatialtwin.Rotation(pitch=-15.0)))
print(world.wait_until_loaded(timeout=300.0))   # minutes for a fresh place
```

Every `--stream*` flag, with its default, is in the [CLI and environment reference](/reference/cli-and-env). The
end-to-end check that produced the numbers above is `tools/usd/omniverse/spikes/run_stream_e2e.sh` (it starts and stops
the stack itself and takes the Kit lock); the probes are `tools/usd/omniverse/spikes/run_stream_probes.sh`.

## Related

- [Streaming and regions](/explanation/streaming): the three regions and the core's manager, which both clients share.
- [Get the whole-city USD export](/how-to/get-the-whole-city-usd): the data set, per district or whole.
- [Why the Omniverse backend is built this way](/explanation/omniverse-design): the tile export and the label limit.
- [Omniverse status and open risks](/explanation/omniverse-status-and-risks): the parity gates and what is still open.
- [Render protocol](/reference/render-protocol): `render.load`, `cameras`, `render.loaded`.
