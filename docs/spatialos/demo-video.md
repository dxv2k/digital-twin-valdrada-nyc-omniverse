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

## The film in our NYC city: 10,000 delivery drones

`out/film/spatialos-nyc.mp4`, 1920 × 1080, 30 fps. Daylight. Four scenarios, one chapter each, each with its own run. Every chapter opens over the whole city, goes down to one drone, and comes back up to the result for the city.

### Storyboard

Camera: `T` straight down over the 10 × 10 km, `Z` one eased move down, `C` close and still, `P` one eased move back up. Nothing else moves the camera. `×` is simulation speed. Exact times, runs and ticks of the finished film: `out/film/shots.json`.

| # | Beat | About (s) | Camera | On screen | Run, tick |
|---|---|---:|---|---|---|
| **0** | **Overview** | **24** | | | |
| 0.1 | Title | 4 | T | "Spatial OS. 10,000 delivery drones over New York" | `delivery` 0 |
| 0.2 | Who is where | 10 | T | 8 warehouses, 100 sub-stations, 10,000 homes appear one kind after another, each with its label | `delivery` 0 |
| 0.3 | Two altitude bands | 10 | T to 35° | two sheets over the city: small drones 45–105 m, big drones 405–465 m | `delivery` 0 |
| **1** | **Registration** | **30** | | | |
| 1.1 | Title card | 3 | T | "1 Registration" | `register` 0 |
| 1.2 | To one sub-station | 5 | Z | name of the station | `register` 0 |
| 1.3 | One drone registers | 12 | C | panel: `register` with serial, class, home; answer: drone id, ceiling, wind limit, payload | `register`, tick of this drone |
| 1.4 | The fleet | 10 | P | stations light up as their drones register; counter to 9,600 small and 400 big | `register`, all |
| **2** | **Asking for a path** | **44** | | | |
| 2.1 | Title card | 3 | T | "2 Asking for a path" | `request` |
| 2.2 | To the drone | 5 | Z | state strip: registered | `request` |
| 2.3 | Request, tube, grant | 11 | C | panel: `claim` with from, to, number of voxels, time; the tube grows; answer: granted | `request` |
| 2.4 | A second drone is refused | 13 | C | the voxel that is taken, by whom; answer: busy; next free slot + n s; granted | `request` |
| 2.5 | The city | 12 | P | all granted routes; counters: granted at once, granted after an offered slot | `request` |
| **3** | **10,000 deliveries** | **68** | | | |
| 3.1 | Title card | 3 | T | "3 10,000 deliveries, two tiers" | `delivery` |
| 3.2 | Big drone leaves the warehouse | 13 | Z, C | 30 parcels; climbs over the roofs | `delivery` |
| 3.3 | Sub-station | 16 | C | station card: pads, chargers, queue, parcels; big drone lands, parcels +30, small ones leave | `delivery` |
| 3.4 | To one home | 14 | C | small drone lands on a roof: delivered | `delivery` |
| 3.5 | The city | 22 | P, T | the whole run in fast motion; both tiers counted | `delivery`, all |
| **4** | **High wind** | **56** | | | |
| 4.1 | Title card | 3 | T | "4 High wind" | `wind` |
| 4.2 | The notice | 11 | T | notice card; the area on the map; affected drones turn amber | `wind`, notice |
| 4.3 | New paths | 16 | Z | old path grey, new path blue or orange; label: around, other height, back, waits | `wind` |
| 4.4 | The area is empty | 8 | C | wind starts; drones inside: only those on roofs | `wind`, start |
| 4.5 | The same wind without a notice | 8 | C | drones blown out of their space, red | `wind_blind`, same ticks |
| 4.6 | The city | 10 | P | paths changed, intrusions | `wind`, all |
| **5** | **End card** | **8** | | four numbers | the `metrics.json` of the runs |

### Shown as it is, and what is not

| | |
|---|---|
| Positions, routes, claims, refusals, slots, stock, chargers, wind notice | from the files of the run, at that tick |
| Panels | the arguments and the answer of the logged call, in plain words |
| Drones | enlarged; the factor is on screen. From above a drone is a dot |
| Buildings, light | our USD city in Isaac Sim (RTX), midday |
| Small drones | straight lines at 45, 65, 85 or 105 m from a sub-station to roofs of 5 to 60 m; roofs without such a line are not served (86 % of them have one) |
| Big drones | over the roofs, 405 to 465 m. Flying between the towers of Midtown is an open decision (WORKLOG issue 26) |

### Make it

```bash
# 1. the five runs (runs/film/*, each with trace.npz and fleet.jsonl)
for s in register request delivery wind wind_blind; do uv run python -m spatialos.fleet.sim --scenario film_$s --seed 1 --out runs/film/$s; done
# 2. cameras of every picture: out/film/plan.npz
uv run --with moderngl==5.12.0 python -m tools.demo_video.film plan
# 3. Isaac Sim, RTX 3090: a picture for every different camera (still cameras need one)
tools/isaac.sh -m tools.demo_video.kit_frames out/film/plan.npz out/film/pictures
# 4. the film, or single frames
uv run --with moderngl==5.12.0 python -m tools.demo_video.film video [--still 20 84]
# 5. every counter of every second against the files
uv run --with moderngl==5.12.0 python -m tools.demo_video.film check
```
