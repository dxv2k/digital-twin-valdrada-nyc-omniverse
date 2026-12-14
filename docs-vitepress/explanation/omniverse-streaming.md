---
title: How the whole city loads in Omniverse
kind: explanation
---

# How the whole city loads in Omniverse

`run_omniverse.py --stream` opens the whole-city master stage `out/usd_full/scene_full.usda` with every tile payload
unloaded. While the stage runs, `valdrada_omni/stream.py` loads and unloads 512 m tile payloads around the cameras the core
reports. Without `--stream` the renderer opens the fixed 24-tile Harlem block, which is the default and the reference for the
parity gates ([Omniverse status and open risks](/explanation/omniverse-status-and-risks)). How to get the data is in
[Get the whole-city USD export](/how-to/get-the-whole-city-usd); how to start the run is in
[Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer).

```mermaid
sequenceDiagram
  participant P as Python script
  participant C as core (render.mjs)
  participant K as kit_host.py
  participant T as TileStream (stream.py)
  participant U as scene_full.usda in Kit
  P->>C: spectator.set_transform / spawn camera
  C->>K: render.load (cameras x, z)
  K->>T: cameras
  loop each main-loop pass
    T->>U: Usd.Stage.LoadAndUnload (2 in, 4 out)
    K->>U: simulation_app.update()
  end
  K->>C: render.loaded (pending, resident)
  C-->>P: wait_until_loaded returns when pending is 0
  C->>K: render.capture
  K->>T: gate: hold until the 3 x 3 tiles round the camera are in
  K->>C: images and labels
```

The core never sends geometry. `core/streaming/stream.mjs` (`StreamManager`) runs inside the render hub
(`core/api/render.mjs`) and emits `render.load` whenever a renderer's load set changes, before the step's
`render.state`. It follows every camera of the tick: the view, the spectator when it is far from the view, and each
listening sensor ([Streaming and regions](/explanation/streaming), [render protocol](/reference/render-protocol#render-load)).
With `--stream` this renderer's hello sets `load_cameras: true`, so `render.load` carries each camera's x and z (rounded
to 1e-4 m), re-sent when a camera crosses a 64 m cell. The cell lists in the set only feed the `cells_pending` count. The
default of `VALDRADA_CELLCACHE` is a development-machine path that does not exist here, so the core's set is a grid of
`cells_missing` around each camera.

1. `kit_host.py` hands the camera positions to `TileStream`, which works out the near and far tiles to hold.
2. Each main-loop pass toggles a small batch: at most 2 near payloads in and 4 out per `Usd.Stage.LoadAndUnload` (up to 8
   far tiles in when no near tile is loading), then one `simulation_app.update()` so Kit composes and draws between batches.
   The nearest tiles load first and the farthest unload first.
3. `render.loaded` reports `pending` (tiles still to load or hide, plus Kit's own file count), so `world.wait_until_loaded()`
   returns only when the ring is in.
4. A capture does not depend on that wait. `kit_host.py` pins the capture's camera and holds the capture until the 3 x 3 tiles
   around it are in, up to `--stream-gate-s` (60 s by default), because the core never gates a capture on `pending`.

## What the renderer does with the set

| Part | Rule | Source |
|---|---|---|
| Ring | A near tile is wanted when its centre is within 1,000 m + 0.7 tile (1,358 m) of any camera and kept until it is past 1,320 m + 0.7 tile (1,678 m) of the nearest one: the radii of the core's simulation ring, so a camera sees the neighbourhood the simulation loads. 11 to 23 near tiles around one camera in the runs below | `stream.py` (`NEAR_R`, `UNLOAD_R`, `MARGIN`), `core/world/streamer.mjs` |
| Caps | At most 49 near tiles and 8,000 buildings in them (`MAX_TILES`, `MAX_BUILDINGS`), plus a budget on Kit's label table (`--stream-uid-budget`, default 36,000 entries). The 3 x 3 tiles round a camera are exempt from the building and table caps; only the tile cap can cut them, and a cut shows as pending | `stream.py` |
| Far tiles | Each 2,048 m far tile is split into 512 m cells (`far_cells.json`). A far cell is hidden exactly while its near tile is loaded (a visibility opinion in the session layer, written in the same batch as the near load) and shown again when the tile leaves. Far content is shown within 8 km of a camera, so shells never overlap loaded buildings | `stream.py`, `stream_usd.py` |
| Night | A night weather value above 0.6 switches every resident tile to its `_night` payload (emissive windows and lamps) and reloads it in place; the day payload returns below 0.4 | `stream.py` (`NIGHT_ON`, `NIGHT_OFF`) |
| Label table | Kit numbers every semantic instance of the stage in a table of 65,533 entries. Each drawn tile takes entries and unloading gives none back, so the table overflows after about 50 tile loads and every plane comes back empty. The export labels static scenery by class only, to keep a tile's cost small, and `kit_host.py` recreates the render product (an empty table) when the table reaches 44,000 entries (`--stream-table-recycle`, about 3 s), and once 8 near tiles have been unloaded since the last recreation (`UNLOAD_RECYCLE`) | `stream.py`, `kit_host.py` |
| Actors | The pools under `/Sim`, lights, environment, sun and camera prims are not tile prims and are not touched by a load or unload, so vehicles keep their ids while the city changes | `kit_host.py` |

## What was measured

Kit (Isaac Sim 4.5), RTX 3090 24 GB, 1280 x 720, 2026-12-13. Logs are in `out/spikes/stream/` (gitignored):
`e2e_run10_walkers_fixedpool.log` (the end-to-end run before `--park`, pedestrians on through the fixed pool),
`e2e_fix2.log` (the same run with `--park`, the default), `e2e_v_noactors.log` (no actors), `probes_final3.log` and
`stream_probes.json` (probes), `compare/` (streamed against the static block).

| Measure | Result | Log |
|---|---|---|
| Places visited | seven, twice around, 14 consecutive teleports, every capture drawn, pedestrians drawn and labelled at every place: Times Square, Lower Manhattan (Wall St), Downtown Brooklyn, St George (Staten Island), Flushing (Queens), Yankee Stadium (Bronx), Harlem (the core's default start) | `e2e_run10_walkers_fixedpool.log` |
| API vehicle 12 m ahead | drawn at all seven places | same |
| Two cameras in one tick, about 4 km apart | every plane of both arrives, 87.5 s | same |
| Night at Times Square | tiles reload as `_night`; mean pixel value 47 to 88 | same |
| `get_building_at` | resolves at all seven places | same |
| `wait_until_loaded` after a fresh teleport, actors drawn, `--park` (default) | the first teleport 137.6 s, then 17.1 to 45.3 s over 13 teleports; the first tick followed after 14.0 s, then 38.3 to 62.3 s | `e2e_fix2.log` |
| The same before `--park` | 123.8 to 214.0 s over 14 teleports; first capture 34.0 to 85.8 s | `e2e_run10_walkers_fixedpool.log` |
| The same, no actors, before `--park` | 65 to 75 s (four places reached) | `e2e_v_noactors.log` |
| Nearby move | 28 to 30 s | `e2e_run3.log`, `e2e_run4.log` (unbounded pedestrian pool) |
| Renderer RAM | 13.9 to 15.2 GiB | `e2e_run10_walkers_fixedpool.log` |
| GPU memory | 10.2 GiB at the first place, 15.5 GiB after 14 teleports | same |
| Depth error 31 km from the origin | 0.4 to 1.4 mm | `probes_final3.log` (probe M7) |
| Streamed against the static block, Harlem, four views | classes agree on 98.9 to 100 % of the pixels both draw; depth within 0.045 m | `compare/` |
| Cold start, launcher start to `renderer: ready` in stream mode | about 8 minutes (owner's runs, not re-derived from the logs) | |

`probes_final3.log` and `stream_probes.json` run named probes with the bar printed beside each. Eight pass (RAM and GPU per
tile, depth at +-31 km, two cameras, a dense-tile cap case, night, `/Sim` kept across rings, the static reference frames,
and the 1,000-tick leak probe M8: RSS +0.86 %, GPU +1.29 % against +1 % and +1.5 %). Five are marked FAIL:

| Probe | Bar | Measured |
|---|---|---|
| M3 stall per tile | a batch of at most 0.5 s; a ring of 21 tiles in 30 s | a batch up to 0.74 s; 21 tiles in 58.4 s (54.2 s with the layers opened ahead on a worker thread) |
| M4 time to a drawn tile | 5 s per pair of tiles | 18.6 s to the first drawn block |
| M6 equivalence with the static block | classes at least 99 %, depth within 0.05 m, colour within 1.4/255 | classes 99.99 to 100 %, depth 0.000 m; colour 2.2 and 2.4/255 on two of four poses |
| M1 GPU memory after unload | within 5 % of before | 5,956 MiB after against 6,608 MiB before; the slope over six cycles was -8 MiB per cycle |
| M2 label table across load and unload | table fill equals the cost of what was drawn; unload gives nothing back; a new product starts empty | the table rose with each ring and did not fall on unload; a new product started at 13,462 entries; one recycle in three A to B cycles kept all captures valid (0 failed); the log still marks the probe FAIL, cause not established |

## Known limits

| Limit | Detail |
|---|---|
| Pedestrian pool | 240 fixed slots (`--stream-walker-slots`; 0 is unbounded). Each slot is a skinned mesh of about 11 MiB of GPU. At the cap a new walker takes a free slot or waits, and is drawn when a slot frees up or when it is clearly nearer the view than the farthest drawn walker; an API walker is never left out. A crowded view can show fewer pedestrians than the core has. An unbounded pool filled the 24 GiB card in six teleports (23.2 GiB, then CUDA errors); the fixed pool ended 14 teleports at 15.5 GiB |
| Hiding an actor | A USD `visibility` or transform edit on a pooled prim costs about 45 ms of the next `app.update` (measured: 200 vehicles 9.3 s, 100 walkers 3.7 s). A teleport edited about 2,000 prims and stalled one update for 30 to 90 s. With `--park` (default) `kit_host.py` moves a hidden prim 5 km under the ground with a Fabric Set and writes its pose again to show it. The 13 teleports after the first then took 17 to 45 s for `wait_until_loaded` plus 38 to 62 s for the first capture, against 124 to 214 s and 34 to 86 s before (`probe_ops.log`, `e2e_fix2.log`, `e2e_run10_walkers_fixedpool.log`) |
| Label table counter | `outputs:numSemantics` is only refreshed after a capture, so it reads stale during a teleport that adds about 25,000 entries; a 14-place run overflowed it at the third teleport (empty captures, `Warp CUDA error 1`). `kit_host.py` now recreates the render product after 8 near-tile unloads and retries a failed capture once on a new product |
| Static scenery labels | class only; no per-building instance ids in the semantic or instance planes. A building's identity comes from `get_building_at` and `get_buildings`; USD building prims carry `bin` on 99.56 % and `bbl` on 99.99 % |
| Teleport time | set `wait_until_loaded` a timeout of several minutes. `--stream-ready-block` returns when the 3 x 3 tiles round each camera are in and lets the outer ring finish behind it |
| Cold start | about 8 minutes from launcher start to `renderer: ready`, before the first teleport. The 24-tile block takes 9 to 13 minutes on the same measure ([Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer)) |
| Parity | the parity gates were measured on the block; stream mode has the seven-place runs and the Harlem comparison above |
| CARLA pedestrian bank | left out of the public USD sets (Epic's MetaHuman terms); recorded traffic prims that name those walkers load empty; the Rocketbox pedestrians are unaffected |
| Coverage | the near tiles cover 925.9 km^2 streamed; the 100 km^2 figure quoted for NVIDIA is the bounding-box cap of its Aerial Omniverse Digital Twin GIS pipeline, not a limit of Kit, RTX or USD |

## How to run it

You need the complete whole-city export, the compiled tiles for the core (`data/tiles`, 3.1 GB, step 2 of
[Build from source](/how-to/build-from-source#_2-download-the-city-banks)), the city-wide building metadata, and the
renderer image from [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer).

```bash
hf download mehmetkeremturkcan/valdrada --repo-type dataset --revision v0.7.1 --include "Content/tiles/*" --local-dir .cache/hf
mv .cache/hf/Content/tiles data/                                                   # the core's compiled tiles, 3.1 GB
uv run --with huggingface_hub python tools/usd/fetch_usd.py --set full          # 10.1 GB, resumable
python3 tools/usd/fetch_usd.py --set full --check                                # sizes and counts
uv run --with huggingface_hub python tools/metadata/fetch_building_meta.py       # 3,532 building shards
python3 tools/usd/omniverse/run_omniverse.py --stream --start-lat 40.758 --start-lon -73.9855
```

`--start-lat` and `--start-lon` place the core, and so the first ring, anywhere in the city; the launcher refuses them
against a core that is already running. Pedestrians are on by default through the 240-slot pool; `--no-walkers` or
`--no-actors`, passed after `--`, turn them off. Then, from Python:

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

Every `--stream*` flag with its default is in the [CLI and environment reference](/reference/cli-and-env). The end-to-end
check behind the numbers above is `tools/usd/omniverse/spikes/run_stream_e2e.sh` (it starts and stops the stack and
takes the Kit lock); the probes are `tools/usd/omniverse/spikes/run_stream_probes.sh`.

## Related

- [Streaming and regions](/explanation/streaming): the core's load-set manager.
- [Get the whole-city USD export](/how-to/get-the-whole-city-usd): the data set, per district or whole.
- [Why the Omniverse backend is built this way](/explanation/omniverse-design): the tile export and the label limit.
- [Omniverse status and open risks](/explanation/omniverse-status-and-risks): the parity gates and what is still open.
- [Render protocol](/reference/render-protocol): `render.load`, `cameras`, `render.loaded`.
