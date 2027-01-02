# JuPedSim crowd at Times Square

People moved by JuPedSim 1.4.3 (collision-free speed model) walk on the sidewalks and the plaza of Times Square, wait for the city's traffic lights, and are drawn by the Omniverse renderer of the running city.

```mermaid
flowchart LR
  T["core tiles: sidewalk, plaza, crosswalks"] --> A["area.py<br/>one walkable polygon"]
  U["USD city: walls, poles, trees"] --> A
  C["17 daily counts"] --> D["demand.py<br/>trips per hour"]
  A --> D
  A --> S["sim.py<br/>JuPedSim"]
  D --> S
  F["fundamental.py<br/>time gap 0.4 s"] --> S
  S -->|"ATRK file, 10 Hz"| L["tools/demo_video/crowd_live.py"]
  L -->|"World.set_crowd every tick"| K["core: cars, lights"]
  K -->|"walker records"| R["Omniverse renderer"]
  S --> P["score.py<br/>attention score"]
```

![Stills of the film](reports/crowd_stills.jpg)

## Run it

```bash
R="uv run --group crowd python -m"
$R spatialos.crowd.fundamental                              # test 1: speed against density (about 17 min)
$R spatialos.crowd.area && $R spatialos.crowd.demand        # polygon, trips
$R spatialos.crowd.sim --out out/crowd/run1 --seed 1        # test 2: 15 + 20 simulated minutes in about 14
$R spatialos.crowd.sim --out out/crowd/run2 --seed 2
$R spatialos.crowd.check out/crowd/run1.atrk                # nobody in a wall or against the light?
$R spatialos.crowd.score --run out/crowd/run1.npz out/crowd/run2.npz      # test 3

# into Omniverse (one Kit at a time on this machine)
$R tools.demo_video.crowd_paving
LIVE_WALKERS=400 LIVE_ARGS="--stream-box -1750 2300 -750 4000 --stream-far-radius 4000" tools/live_city.sh start --lat 40.7580 --lon -73.9855
uv run --group crowd --with moderngl==5.12.0 --with-editable PythonAPI python -m tools.demo_video.crowd_live --tracks out/crowd/run1.atrk
tools/live_city.sh stop
uv run --group crowd --with moderngl==5.12.0 --with-editable PythonAPI python -m tools.demo_video.crowd_film --tracks out/crowd/run1.atrk --run out/crowd/run1 --slots 400
```

Needed, not in git: `data/tiles` and `out/usd_full` (`docs/how-to/export-usd.md`).

## Test 1: speed against density

![Walking speed against density](reports/crowd_speed_density.png)

| People per m² | Weidmann 1993, m/s | One way, time gap 0.4 s | Two-way, 0.4 s | One way, default 1.0 s | Two-way, default |
|---:|---:|---:|---:|---:|---:|
| 0.26 | 1.34 | 1.16 | 1.15 | 0.96 | 0.92 |
| 0.53 | 1.29 | 1.13 | 1.10 | 0.78 | 0.88 |
| 1.00 | 1.06 | 1.07 | 0.95 | 0.55 | 0.71 |
| 1.46 | 0.82 | 0.96 | 0.46 | 0.41 | 0.34 |
| 2.04 | 0.59 | 0.79 | 0.36 | 0.34 | 0.19 |
| 2.58 | 0.43 | 0.64 | 0.17 | 0.24 | 0.13 |
| 3.00 | 0.33 | 0.45 | 0.10 | 0.19 | 0.10 |

- Closed track, 2 seeds, 40 s measured after 40 s. Fitted time gap: **0.4 s**, mean error 0.16 m/s (default: 0.36).
- 0.4 and 0.5 s are equally good one way (0.159 and 0.160 m/s). With the two-way runs in the fit, 0.5 s would win by 0.01 m/s; they are left out because above about 1.2 people per m² two-way crowds jam in this model at every time gap.
- In a thin crowd people still walk 0.18 m/s too slowly: on a closed track they queue behind the slowest.

## Test 2: Times Square against the 17 counts

| Place | Counted/h | Simulated/h, seed 1 | Error | Seed 2 | Error |
|---|---:|---:|---:|---:|---:|
| Broadway E, 48-49 | 582 | 660 | +13% | 612 | +5% |
| Broadway E, 47-48 | 1,324 | 1,230 | -7% | 1,311 | -1% |
| 7th Ave W, 47-48 | 1,000 | 1,101 | +10% | 1,131 | +13% |
| Broadway plaza, 46-47 | 2,176 | 1,887 | -13% | 1,848 | -15% |
| 7th Ave E, 46-47 | 815 | 951 | +17% | 906 | +11% |
| Broadway plaza, 45-46 | 1,620 | 2,019 | +25% | 1,899 | +17% |
| 7th Ave E, 45-46 | 1,512 | 1,404 | -7% | 1,377 | -9% |
| 7th Ave W, 44-45 | 1,129 | 1,506 | +33% | 1,425 | +26% |
| Broadway plaza, 44-45 | 1,983 | 1,692 | -15% | 1,686 | -15% |
| 7th Ave W, 43-44 | 1,604 | 1,416 | -12% | 1,302 | -19% |
| Broadway E, 43-44 | 2,344 | 2,439 | +4% | 2,280 | -3% |
| 8th Ave E, 42-43 | 1,443 | 1,293 | -10% | 1,395 | -3% |
| 42nd St N, 7th-8th | 1,343 | 1,359 | +1% | 1,302 | -3% |
| 42nd St S, 7th-8th | 1,471 | 1,251 | -15% | 1,386 | -6% |
| 7th Ave W, 42-43 | 2,292 | 2,502 | +9% | 2,265 | -1% |
| One Times Square W, 42-43 | 340 | 336 | -1% | 372 | +10% |
| Broadway E, 42-43 | 1,988 | 1,818 | -9% | 1,722 | -13% |

- Median error **10 %** (seed 1) and **10 %** (seed 2), over 20 simulated minutes. These are the counts the trips were fitted to.
- **Leave-one-out is the honest number: 43 %.** Fit on 16 places, predict the 17th. Guessing the average of the other 16 gives 28 %, the deck's distance rule 33 %. The trips reproduce the counts but do not predict a place that was not counted.
- 1,700 people at once, 12 ms per step of 0.05 s for JuPedSim, 17 ms with reading the positions, plus 18 ms every fourth step for routes and lights: 2.3 times faster than real time.
- 20 of 6,100 people were taken out after standing still for 60 s.
- Check of the track file: 1,014,969 positions, none outside the walkable ground; heading within 8° of the way walked in 95 %; 41 of 5,316 steps onto a crosswalk were against the light.
- Stress case, twice the hourly mean: 3,570 people at once, 24.6 ms per step for JuPedSim (twice the people, twice the time), median error 7 %, no standstill. A label, not a measured rush hour.

| Assumption | Value | Why |
|---|---|---|
| Hourly flow | daily / 24 | The Times Square Alliance publishes no hourly profile. Its [data page](https://www.timessquarenyc.org/business-community/market-research-data), weekly and monthly reports were read on 30 December 2026: daily totals only; [its counting vendor](https://www.mrisoftware.com/resources/times-square-alliance) says hourly data exists, for the Alliance |
| Number of trips | 243,870 / 24 per hour | the Alliance's daily visitors, November 2026 |
| Where from and to | 42 edges of the area, 43 subway entrances | no origin-destination data |
| Which trips | closest to a gravity prior (length scale 400 m) in relative entropy, 18 multipliers | the prior is a guess; nine settings of its length scale (200 to 1,500 m) and of the pull of a subway entrance (0.5 to 12 m of sidewalk) gave 42 to 56 % leave-one-out |
| A count | everybody who crosses the line from edge to edge of the sidewalk or plaza, both ways | the Alliance does not say |
| People who pass no counted place | left out | 6th Avenue and most side streets are emptier than in reality |

## Test 3: is a density map enough for the attention score?

Score of 54 patches (5 m) of the north wall of One Times Square, seconds of possible attention per hour. Rank correlation with JuPedSim over all patches, in brackets the mean within one height row (3 patches):

| Gaze half-angle, full width | (b) 17 counts only, no agents | (a) same trips, no agents | (0) no data: people spread evenly | JuPedSim, first half against second |
|---|---|---|---|---|
| 10°, 2° | 0.999 (1.00) | 1.000 (1.00) | 0.999 (1.00) | 1.000 (1.00) |
| 10°, 10° | 0.998 (0.89) | 1.000 (0.97) | 0.998 (0.89) | 1.000 (1.00) |
| 30°, 2° | 0.997 (0.58) | 0.995 (−0.33) | 0.997 (0.64) | 0.999 (0.82) |
| 30°, 10° | 0.998 (0.44) | 0.997 (−0.22) | 0.998 (0.50) | 0.999 (0.79) |

**Verdict: the density map (b) is enough for scoring this wall; JuPedSim is for pictures and flows only.** But the control (0), which knows nothing about people, passes the 0.8 limit as well. On this wall height decides the rank, so the test says little about crowd models. Side by side, within one height, no map follows JuPedSim reliably. The level differs too: (b) is off by 23 to 26 % per patch (median), (a) by 14 to 19 %, (0) by 14 to 18 %, mostly because people who wait at the kerb look longer.

## In Omniverse

`World.set_crowd(rows)`, rows `(id, x, y, z, yaw, speed)`, works like `World.set_props`: the client owns the people, the core sends them to the renderer as ordinary 44-byte walker records. The ambient walkers go to 0, the core's array of 700 is not used, cars stop for people of the crowd.

| Limit | Value |
|---|---|
| People in the core | no limit (1,500 in the test, 1,700 in the film) |
| People drawn as bodies | `LIVE_WALKERS`, nearest first. Measured on the RTX 3090 with 1 × 1.7 km of city: 400 use 13.7 GB, 700 use 17.9 GB; on the RTX 2070 240 use 7.2 GB |
| The plaza | the USD export paints it as asphalt. The film lays paving over it (`crowd_paving.py`, a prop): **a display layer, the export is not changed** |

Test: `uv run --no-project --with-requirements core/requirements.txt python renderer/tests/unit/check_crowd_host.py`.

## Cost

N people, T triangles of the polygon, Tp triangles to the next target, n raster cells, G gates, V = 4 route variants, S steps, F frames, P patches, L path length in cells, W drawn bodies.

| Pathway | Time, typical | Time, worst | Memory | From | Measured |
|---|---|---|---|---|---|
| JuPedSim | O(S·N·(k + Tp log Tp)), k neighbours within 3 m | O(S·N·(N + T²)) | O(N + T) | v1.4.3 `TacticalDecisionSystem.hpp:14-25`, `RoutingEngine.cpp:115-180`; called at `sim.py:194` | 12.1 ms per step at 1,700 people, 24.6 ms at 3,570, polygon of 5,499 corners. With far targets: 249 ms at 1,300, so `sim.py` `_steer` aims 4 m ahead |
| Routes and lights | O(N) per control | O(N²) when many arrive at once (`_arrive`) | O(V·G·n) next cells: 380 MB | `routes.py:92`, `sim.py:89`, `:138` | 17.5 ms, 5 times a second |
| Trips | O(V·G·n log n) fields + O(V·G²·L) paths + O(I·G²·17²) Newton steps | same | O(V·G·n) | `routes.py:100`, `demand.py:95`, `:116` | about 40 s, once |
| Density map (a) | O(V·G²·L) + O(P·cells in sight) | same | O(n) | `score.py` `map_a`, `scores` | once, no steps |
| Density map (b) | O(17·n) + O(P·cells in sight) | same | O(n) | `score.py` `map_b` | once, no steps |
| Into the core | O(F·N) | same | O(N) per frame | `bridge.py` `h_set_crowd`, `render.py` `_crowd` | 7.8 ms per frame for the rows and 3.2 ms for the block at 1,200 people; 31 and 13 ms at 4,800 |
| Into the bodies | O(F·(N log N + W·65 joints)) | same | O(W), 11 to 23 MB of GPU each | `walker_pool.py` `_rebalance`, `_write` | 65 ms per state for 240 bodies |

Data: 45 MB per minute at 1,700 people (44 bytes × people × 10 per second), 31 MB for 20 minutes at one sample per second. Nothing new is stored in the core; the track file is the core's own ATRK format.

## Weak places

| Case | What happens | What it would take |
|---|---|---|
| Dense two-way crowds (New Year's Eve, theatre exits) | jams above about 1.2 people per m², at a fifth to a half of the measured speed | another model: test JuPedSim's anticipation velocity model the same way |
| TKTS steps, people sitting or standing in groups | not modelled: everybody walks through; only the lights make people stand. For attention this matters most | the share of standing people from a camera |
| Cars | cars stop for people, people do not see cars; somebody may walk through a car that stands on a crosswalk | car footprints as obstacles, both in one loop |
| 42nd Street, south side | the city model's buildings cover the sidewalk; people step up to 1.2 m into the road there (34 places, 601 m²) | a fix of the building footprints |
| Subway entrances | their size is guessed: all attract alike | MTA entries per station |

| Alternative | Verdict |
|---|---|
| Density map without agents | **use it for the score** (test 3) |
| JuPedSim | **use it for film and flows**, up to about 1 person per m² |
| The core's own walkers | keep for traffic life; no counts behind them, at most 700 |
| `walker.apply_control` for each person | rejected: keeps the limit of 700 |
| `core/replay.py` | rejected: needs caches that are not on this machine, and has no live cars |
