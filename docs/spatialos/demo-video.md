# Demo video

`tools/demo_video/` renders a 98 s video (1920×1080, 30 fps) of the PoC from real runs: positions, claimed voxels, signals and actor states are what the simulation had at that moment. Only the drones are drawn enlarged. Output goes to `out/demo/` (not in git).

Needed: the finished runs in `runs/main/` (`spatialos.sweep`), an NVIDIA GPU with EGL, `ffmpeg`.

```bash
# 1. repeat three stored runs with a recorder (about 1 min each)
uv run python -m tools.demo_video.trace s_small_B_1 s_small_D_1
uv run python -m tools.demo_video.trace --ticks 1170 1235 s_small_D_lost_link_1

# 2. render: out/demo/spatialos-demo.mp4
uv run --with moderngl==5.12.0 python -m tools.demo_video.render
#    single frames, at video times in seconds: out/demo/preview_*.png
uv run --with moderngl==5.12.0 python -m tools.demo_video.render --still 20 84
```

| File | Job |
|---|---|
| `trace.py` | Repeats a run from its stored `config.yaml` and writes `trace.npz`. Fails unless `metrics` and `events.jsonl` equal the stored run; the comparison is in `compare.json`. |
| `data.py` | Reads traces, event logs, `metrics.json`, `report.md`, `WORKLOG.md`. |
| `gl.py` | 3D: city, drones, translucent voxels (moderngl, off-screen). |
| `hud.py` | 2D: counters, labels (Pillow). |
| `render.py` | The seven scenes, encoding. The GPU is chosen by name (`GPU`). |

Checks: `out/demo/numbers.json` lists every number of the totals and end card with its source; `out/demo/frames.jsonl` has the counters shown on every frame.

| Scene | Run | Simulation time | Speed |
|---|---|---|---|
| Title, city | city of `s_small`, seed 1 | – | – |
| Without claims | `s_small_B_1` | 600–640 s | 2× |
| With claims | `s_small_D_1` | 600–640 s | 2× |
| Side by side | both | 640–760 s, then the totals of the whole run | 10× |
| Lost link | `s_small_D_lost_link_1` | 1178–1228 s | 2× |
| End card | `report.md`, `WORKLOG.md` | – | – |

Counters start at 600 s, the start of the measured window (1178 s in the lost-link scene). A drone that collides flies on: the simulation counts collisions and does not remove drones.

## The film in our NYC city: 10,000 delivery drones (v3)

`out/film/spatialos-nyc.mp4`, 1920 × 1080, 30 fps, daylight. Four scenarios, one chapter each, each with its own run of the kernel. Every chapter opens straight down over the whole city, goes down to one place, and comes back up to the result for the city.

New against v2: the pictures come from the running Valdrada simulation (cars, traffic lights, people), the drones and stations are actors of that simulation at true size, and claims are drawn as the voxels the kernel holds.

```mermaid
flowchart LR
  R["runs/film/*<br/>kernel run: positions, claims, events"] -->|"drones and stations at second t"| L["tools/demo_video/live.py"]
  L -->|"world.set_props, world.tick(dt)<br/>same step for cars, people, drones"| C["Valdrada core<br/>traffic, signals, walkers"]
  C -->|"render.state"| K["Valdrada renderer<br/>valdrada_omni in Isaac Sim"]
  K -->|"picture + depth"| L
  L --> F["film.py: voxels, labels, panels"]
  R --> F
```

### Storyboard

Camera: `T` straight down over the 10 × 10 km, `Z` one eased move down, `C` close and still, `F` flies along with one drone at a fixed distance, `P` one eased move back up. `×` is the speed of drones, cars and people together. Close pictures run at 1×, nothing stands still. Exact seconds: `out/film/shots.json`.

| # | Beat | s | Camera | Voxels and text | Cars and people | Models |
|---|---|---:|---|---|---|---|
| **0** | **Overview** | | | | | |
| 0.1 | Title | 4 | T | "Spatial OS" | – (a car is 0.3 pixel) | |
| 0.2 | Who is where | 9 | T | 8 warehouses, 96 sub-stations, 10,000 homes | – | |
| 0.3 | Two altitude bands | 12 | T to 15° | 45–105 m and 405–465 m; claimed voxels of all drones | – | |
| **1** | **Registration** | | | | | |
| 1.1 | Title card | 3 | T | | | |
| 1.2 | Down to one sub-station | 6 | Z | name of the station | the street beside it, from about 600 m down | whole station |
| 1.3 | The charging bay | 6 | C, 15 m away | "16 chargers", "100 drones live here" | street behind it | chargers, rack, shelter |
| 1.4 | One drone registers | 10 | C | `register`: serial, class, home; answer: id, height and wind limit, load | street behind it | small drone, rack |
| 1.5 | The fleet | 13 | P, T | stations fill: 9,600 small, 400 big | until about 600 m up | |
| **2** | **Asking for a path** | | | | | |
| 2.1 | Title card | 3 | T | | | |
| 2.2 | Down to the sub-station | 6 | Z | | street beside it | |
| 2.3 | Request, path, granted | 12 | C | `claim`: from, to, height, air blocks; its voxels appear along the way, then get their colour | street under the path | pad, small drone |
| 2.4 | A second drone is refused | 14 | C | red voxels = taken; next free slot; asked again, granted | street under the path | |
| 2.5 | Through its own voxels | 8 | F | the drone inside its claimed voxels; boxes behind it are given back | street under the drone | small drone, rotors turning |
| 2.6 | The city | 12 | P, T | all claims; granted at once, at the next free slot | | |
| **3** | **10,000 deliveries** | | | | | |
| 3.1 | Title card | 3 | T | | | |
| 3.2 | A cargo drone leaves the warehouse | 11 | Z, C | 30 parcels; column of voxels | street at the yard | cargo drone, big pads, cartons |
| 3.3 | Over the roofs | 9 | F | its voxels at 405 to 465 m | avenues far below | cargo drone |
| 3.4 | It lands at the sub-station | 9 | C | pads, chargers, queue, stock | street beside it | both drones: size against cars |
| 3.5 | Unloaded, small ones leave | 9 | C | +30 parcels | street beside it | chargers in use |
| 3.6 | The last mile over the street | 8 | F | small drone, 1 parcel | cars and people right below | small drone with parcel |
| 3.7 | On the roof | 8 | C | delivered | street beside the house | |
| 3.8 | Back up | 6 | P | | | |
| 3.9 | The whole run | 20 | T | 25 minutes; both tiers counted | – | |
| **4** | **High wind** | | | | | |
| 4.1 | Title card | 3 | T | | | |
| 4.2 | The notice | 10 | T | wind, time, area, limits; paths through it turn amber | – | |
| 4.3 | One drone changes its path | 15 | Z, C | `SIG_WEATHER`; old voxels inside the area red, the rest given back; new voxels granted | streets under the path | |
| 4.4 | In the street while it blows | 8 | C | the drone waits on its roof or lands at another station | cars and people go on | |
| 4.5 | All changed paths | 12 | C | paths by kind, then who still flies in the area | – (4.6 km away) | |
| 4.6 | The same wind, no notice | 8 | C | drones out of their voxels, red | – | |
| 4.7 | The city | 12 | P, T | paths changed, parcels, crashes with and without the notice | – | |
| **5** | **End card** | 8 | T | four numbers, `out/film/numbers.json` names the file of each | | |

Which station, drone and moment a scene shows is looked up in the run by a rule (`scenes.py`), so the film follows when the runs are made again.

### Make it again

```bash
uv run --with usd-core --with numpy python export/props_to_usd.py                 # models: out/props/
for r in register request delivery wind wind_blind; do uv run python -m spatialos.fleet.sim --scenario film_$r --seed 1 --out runs/film/$r; done
uv run --with usd-core --with moderngl==5.12.0 python -m tools.demo_video.roofs   # which homes have a roof under the table
tools/live_city.sh start --lat 40.7831 --lon -73.9712                             # core + Isaac Sim, 9 minutes
uv run --with moderngl==5.12.0 --with-editable PythonAPI python -m tools.demo_video.live
tools/live_city.sh stop
uv run --with moderngl==5.12.0 python -m tools.demo_video.film video
uv run --with moderngl==5.12.0 python -m tools.demo_video.film check
```

| Model (made in code, `export/props_to_usd.py`, no foreign asset) | Size, width × height × length |
|---|---|
| drone_small | 0.95 × 0.41 × 0.89 m |
| drone_cargo | 2.80 × 1.28 × 2.80 m |
| pad_small | 6.00 × 0.15 × 6.00 m |
| pad_big | 12.00 × 0.15 × 12.00 m |
| charger_small | 13.00 × 2.80 × 5.00 m |
| charger_big | 26.60 × 2.80 × 3.60 m |
| rack_small | 26.00 × 2.20 × 2.40 m |
| shelter | 6.00 × 3.00 × 3.00 m |
| pad_roof | 2.60 × 3.22 × 2.60 m |
