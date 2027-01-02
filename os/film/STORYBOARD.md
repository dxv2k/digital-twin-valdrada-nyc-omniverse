# Film of Spatial OS, storyboard

About 90 s, 1920 × 1080, 30 fps, daylight, no sound, no subtitles. Every picture is taken in the running Omniverse city
(Isaac Sim 4.5, `tools/live_city.sh`), every mark drawn over it comes from a recorded run at the same second.

Camera: one eased move per shot (zero speed and acceleration at both ends), no shake, no roll, at most 30° of turn per second
(`sos.omni.film` refuses to start above that); 0.5 s dissolves. UAVs in close shots are models at true size; from far away a dot marks each.
Words on screen: UAV, cell, time step, reservation. Cars and people always move at 1×; the clock shows the speed of the UAVs.

| # | Shot | s | Camera | In the picture | On screen | Data |
|---|---|---:|---|---|---|---|
| 1 | `title` | 4.5 | high over Midtown, slow push in | city, UAVs | "Spatial OS" | `os/runs/film/os_fifo` |
| **a** | **The loop** | **26** | | strip at the bottom: real world → sampler → OS with the twin inside → grants, the active part filled | | |
| 2 | `sample` | 8 | goes on, over the towers | every UAV, radar samples of the last time step, the cameras of Times Square | samples per time step, by source | `os_fifo` |
| 3 | `twin` | 9 | goes on | a line crosses the picture: behind it the same view from geometry only, with the UAVs as the OS knows them and the cells they hold for the next 15 s | UAVs tracked, cells reserved | `os_fifo` |
| 4 | `grant` | 9 | from one landing pad by the Hudson, back and up | one UAV asks, its cells are reserved, it takes off | the system call and its answer | `os_fifo`, UAV 2856 |
| **b** | **Many UAVs** | **37** | | | | |
| 5 | `without` | 9 | oblique over Midtown | UAVs without the OS; red where two come closer than 10 m (and 5 m in height) | losses of separation, UAVs in the air | `poc_B` |
| 6 | `with` | 9 | the same pictures, same seconds | same demand on the OS, cells of the next 15 s | losses of separation, UAVs in the air, UAVs waiting on their pads | `os_fifo` |
| 7 | `wait` | 12 | over Central Park, looking south | a request meets reservations and stays in the queue; they pass; it is granted and the UAV starts | time steps in the queue, cells still taken | `os_fifo`, UAV 2940 |
| 8 | `totals` | 7 | high | the whole run, four arms: no reservations; refused and gives up after 9 s; refused and asks again for 600 s; Spatial OS | losses, trips completed, trips abandoned, reservation calls per completed trip | `os/reports/uav.md`, `os/runs/final/nyc_s1k_high_{B,D,D600,fifo}_1` |
| **c** | **Human attention, One Times Square** | **21** | | | | |
| 9 | `crowd` | 9 | down Broadway, 24 m up | people of the synthetic JuPedSim crowd, views of the cameras | people, cameras | `os/runs/attention/film.npz`, `film.atrk` |
| 10 | `map` | 12 | straight down, still | people per m² in 10 m cells: real world above, twin below | error at the 13 places nobody measures, minute by minute | `film.npz` |
| **d** | `end` | 7 | high | – | four measured numbers | `os/reports/uav.md`, `os/reports/attention.md`; `out/os-film/numbers.json` names the file of each |

The error of shot 10 falls with the first samples and then stays about 30 %; the film does not say that every camera lowers it.
The crowd is synthetic and the cameras are simulated; the card says so.
With equal patience the OS completes as many trips as asking again. What it saves is reservation calls; the film says both.

Which UAV, pad and second a shot shows is looked up in the run by a rule in `scenes.py`, so the film follows when runs are repeated.

## Make it again

```bash
# 1. traces: repeat stored runs with the recorder; it fails when the metrics differ from the stored run
R=../spatialos-nyc/runs/all
PYTHONPATH=os uv run python -m sos.omni.trace --poc --config $R/nyc_s1k_high_B_1/config.yaml --out os/runs/film/poc_B
PYTHONPATH=os uv run python -m sos.omni.trace --poc --config $R/nyc_s1k_high_D_1/config.yaml --out os/runs/film/poc_D
PYTHONPATH=os uv run python -m sos.omni.trace --config os/runs/nyc_s1k_high_fifo_1/config.yaml --out os/runs/film/os_fifo
# 2. pictures: Isaac Sim on GPU 1 (19 GB of memory, 14 GB of GPU memory seen), one Kit on the host at a time
LIVE_WALKERS=300 LIVE_ARGS="--stream-box -4000 -1300 2200 6500" tools/live_city.sh start --lat 40.7600 --lon -73.9800
PYTHONPATH=os uv run --group crowd --with moderngl==5.12.0 --with-editable PythonAPI python -m sos.omni.stage --tracks os/runs/attention/film.atrk
tools/live_city.sh stop
# 3. film, numbers, contact sheets
PYTHONPATH=os uv run --group crowd --with moderngl==5.12.0 python -m sos.omni.film video
PYTHONPATH=os uv run --group crowd --with moderngl==5.12.0 python -m sos.omni.film patch --shots totals end   # only these shots again, when a report changed
PYTHONPATH=os uv run --group crowd --with moderngl==5.12.0 python -m sos.omni.film sheet
```

`data/tiles`, `data/models`, `data/textures`, `out/usd` and `out/usd_full` are links into the main checkout; `out/props` holds the models.
