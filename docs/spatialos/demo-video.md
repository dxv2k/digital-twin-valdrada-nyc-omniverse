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

![Stills in the order of the film](reports/nyc_film.jpg)

### Storyboard

Camera: `T` straight down over the 10 × 10 km, `Z` one eased move down, `C` close and still, `P` one eased move back up. A still camera does not move at all. `×` is simulation speed; panels are read while the clock runs slowly or stands. Exact seconds: `out/film/shots.json`.

| # | Beat | Film (s) | Camera | On screen | Run, simulation time (s) |
|---|---|---:|---|---|---|
| **0** | **Overview** | **0–26** | | | |
| 0.1 | Title | 4 | T | "Spatial OS" | – |
| 0.2 | Who is where | 10 | T | 8 warehouses, 100 sub-stations, 10,000 homes, one kind after another | `delivery` 0 |
| 0.3 | Two altitude bands | 12 | T to 15° | small drones 45–105 m, big drones over the roofs 405–465 m | `delivery` 400–424 |
| **1** | **Registration** | **26–58** | | | |
| 1.1 | Title card | 3 | T | | – |
| 1.2 | To one sub-station | 6 | Z | "Sub-station 44, home of one drone" | `register` 0–2 |
| 1.3 | One drone registers | 10 | C | `register`: serial, class, home. Answer: drone id, height and wind limit, load | `register` 2 |
| 1.4 | The fleet | 13 | P, T | stations fill as their drones register: 9,600 small and 400 big | `register` 2–51 |
| **2** | **Asking for a path** | **58–105** | | | |
| 2.1 | Title card | 3 | T | | – |
| 2.2 | To the sub-station | 5 | Z | | `request` 245–255 |
| 2.3 | Request, path, granted | 11 | C | `claim`: from, to, height, air blocks. The path as a tube. Granted | `request` 255–260 |
| 2.4 | A second drone is refused | 15 | C | the block that is taken and by whom; next free slot +11 s; asked again, granted | `request` 261–287 |
| 2.5 | The city | 13 | P, T | all paths; granted at once and at the next free slot | `request` 287–420 |
| **3** | **10,000 deliveries** | **105–185** | | | |
| 3.1 | Title card | 3 | T | | – |
| 3.2 | A big drone leaves the warehouse | 11 | Z, C | 30 parcels, straight up through its own tube | `delivery` 151–197 |
| 3.2b | Over the roofs | 9 | C | the whole way from warehouse to sub-station | `delivery` 215–520 |
| 3.3 | The sub-station | 16 | C | pads, chargers, queue, stock: 0 parcels, the big drone lands, +30, small ones leave | `delivery` 542–625 |
| 3.4 | The last mile | 13 | C | one small drone to one roof: delivered | `delivery` 691–784 |
| 3.5 | Back up | 6 | P | | `delivery` 784–840 |
| 3.6 | The whole run | 22 | T | 25 minutes in 19 s, both tiers counted | `delivery` 0–1,500 |
| **4** | **High wind** | **185–252** | | | |
| 4.1 | Title card | 3 | T | | – |
| 4.2 | The notice | 11 | T | wind, time, area, who may not fly there; drones with a path through it turn amber | `wind` 534–540 |
| 4.3 | One drone changes its path | 17 | Z, C | `SIG_WEATHER` to the drone; it claims a path around the wind; granted, old path given back | `wind` 540–581 |
| 4.4 | All changed paths, the wind arrives | 14 | C | 30 paths by kind; then who flies in the area | `wind` 560–636 |
| 4.5 | The same wind, no notice | 9 | C | drones blown out of their paths, red | `wind_blind` 596–641 |
| 4.6 | The city | 13 | P, T | paths changed, parcels, crashes with and without the notice | `wind` 636–1,200 |
| **5** | **End card** | **252–260** | T | four numbers, `out/film/numbers.json` names the file of each | |

Which station, drone and moment a scene shows is looked up in the run by a rule (`scenes.py`: `refusal`, `supply`, `changed_path`), so the film follows when the runs are made again.

![The old look at dusk and the daylight look](reports/nyc_film_day.jpg)

### Shown as it is, and what is not

| | |
|---|---|
| Positions, routes, claims, refusals, slots, stock, chargers, wind notice | from the files of the run, at that tick |
| Panels | arguments and answer from the event logs and the configuration of the run, in plain words |
| Drones | enlarged; the factor is on screen. From above a drone is a dot. In chapter 1 the drone is drawn on a pad: racks are not part of the simulated world |
| Buildings, light | our USD city in Isaac Sim (RTX), midday |
| Small drones | straight lines at 45, 65, 85 or 105 m from a sub-station to roofs of 5 to 60 m; roofs without such a line are not served (86 % of them have one) |
| Big drones | over the roofs, 405 to 465 m. Flying between the towers of Midtown is an open decision (WORKLOG issue 26) |

### Make it

```bash
# 1. the five runs (runs/film/*, each with trace.npz and fleet.jsonl)
for s in register request delivery wind wind_blind; do uv run python -m spatialos.fleet.sim --scenario film_$s --seed 1 --out runs/film/$s; done
# 2. cameras of every picture: out/film/plan.npz (add --draft to `video` to look at the overlay over a flat map first)
uv run --with moderngl==5.12.0 python -m tools.demo_video.film plan
# 3. Isaac Sim, RTX 3090: a picture for every different camera (still cameras need one): 1,177 pictures, 2.3 GB, 25 min
tools/isaac.sh -m tools.demo_video.kit_frames out/film/plan.npz out/film/pictures
# 4. the film, or single frames
uv run --with moderngl==5.12.0 python -m tools.demo_video.film video [--still 20 84]
# 5. every counter of every second against the files
uv run --with moderngl==5.12.0 python -m tools.demo_video.film check
```
