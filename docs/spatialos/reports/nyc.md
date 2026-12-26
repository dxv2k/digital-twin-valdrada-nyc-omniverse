# Spatial OS on our NYC city: results

Method and commands: [`../nyc.md`](../nyc.md). Every metric of every run: [`nyc-runs.md`](nyc-runs.md). `s_small`, `s1k`, `s10k` are the synthetic city of the PoC, `nyc_…` our USD city with the spec's altitude layers, `nyc_…_high` the same with the layers moved over the roofs (configuration only). Means over seeds 1, 2, 3.

- **Claims keep drones apart in Midtown as they did in the synthetic city.** No intrusion and no collision in any fault-free run with claims (D, E).
- **At the spec's 45 to 105 m Midtown is closed to straight lines.** 95 % of the trips at 1 and 4 km, 64 % at 10 km, find buildings in all four layers.
- **Over the roofs (405 to 465 m) the routes are free, and the pad columns become the limit:** most refused requests conflict in a pad column first at 1 and 4 km.
- **Isaac Sim gives the same run bit for bit**, and 10,000 drones cost it little more than none.

## City

| Scenario | Area (ENU metres of the stage) | Grid | Static voxels | Share | Ground cells under a building | Highest building (m) | Land | Pad cells |
|---|---|---|---:|---:|---:|---:|---:|---:|
| nyc_small | x -1,200 to -200, y -2,600 to -1,600 | 50 × 50 × 12 | 18,031 | 60.1 % | 77.6 % | 473 | 100.0 % | 520 |
| nyc_small_high | x -1,200 to -200, y -2,600 to -1,600 | 50 × 50 × 48 | 24,906 | 20.8 % | 77.6 % | 473 | 100.0 % | 520 |
| nyc_s1k | x -3,200 to 800, y -4,800 to -800 | 200 × 200 × 12 | 177,367 | 37.0 % | 66.7 % | 473 | 81.5 % | 5,508 |
| nyc_s1k_high | x -3,200 to 800, y -4,800 to -800 | 200 × 200 × 48 | 209,951 | 10.9 % | 66.7 % | 473 | 81.5 % | 5,508 |
| nyc_s10k | x -4,000 to 6,000, y -8,000 to 2,000 | 500 × 500 × 12 | 498,642 | 16.6 % | 53.8 % | 473 | 74.2 % | 46,020 |
| nyc_s10k_high | x -4,000 to 6,000, y -8,000 to 2,000 | 500 × 500 × 48 | 538,248 | 4.5 % | 53.8 % | 473 | 74.2 % | 46,020 |

![nyc_small: the USD city from above beside its voxels](nyc_map_small.jpg)

![nyc_s1k: the USD city from above beside its voxels](nyc_map_s1k.jpg)

## Height of the cruise layers

600 random trips of `nyc_s1k`, seed 1; the four layers are 20 m apart.

| Lowest to highest cruise layer (m) | Trips without a route |
|---|---:|
| 45 to 105 | 95.0 % |
| 105 to 165 | 88.5 % |
| 165 to 225 | 68.2 % |
| 205 to 265 | 45.2 % |
| 245 to 305 | 38.2 % |
| 285 to 345 | 19.8 % |
| 325 to 385 | 19.7 % |
| 365 to 425 | 16.8 % |
| 405 to 465 | 4.3 % |

## Synthetic city and NYC

A direct, random layer; B layers by heading; C with the reactive layer; D with claims; E with both. "In buildings" counts drones entering a building: only A flies without looking at them. A trip over the roofs takes two to three times as long, so fewer flights give the same traffic.

| Scenario | Condition | Intrusions | /1,000 fh | Pair collisions | In buildings | Mean airborne | Flights spawned | Completed | Given up | Ground delay (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| s_small | A | 608 | 24,774 | 426 | 777 | 49.0 | 841 | 837 | 0 | 1 |
| s_small | B | 965 | 34,199 | 652 | 0 | 56.4 | 841 | 837 | 0 | 1 |
| s_small | C | 1,047 | 34,553 | 812 | 0 | 60.5 | 841 | 840 | 0 | 1 |
| s_small | D | 0 | 0 | 0 | 0 | 21.3 | 841 | 326 | 518 | 219 |
| s_small | E | 0 | 0 | 0 | 0 | 21.3 | 841 | 326 | 518 | 219 |
| nyc_small | A | 650 | 26,228 | 431 | 3,458 | 49.5 | 847 | 843 | 0 | 1 |
| nyc_small | B | 3.3 | 2,807 | 2.3 | 0 | 2.3 | 847 | 39 | 804 | 1 |
| nyc_small | C | 3.3 | 2,780 | 3 | 0 | 2.3 | 847 | 39 | 804 | 1 |
| nyc_small | D | 0 | 0 | 0 | 0 | 2.3 | 847 | 39 | 804 | 23.3 |
| nyc_small | E | 0 | 0 | 0 | 0 | 2.3 | 847 | 39 | 804 | 23.3 |
| nyc_small_high | A | 272 | 11,115 | 233 | 62 | 48.8 | 259 | 255 | 0 | 1 |
| nyc_small_high | B | 193 | 9,291 | 171 | 0 | 41.5 | 259 | 216 | 42 | 1 |
| nyc_small_high | C | 199 | 9,475 | 177 | 0 | 42.1 | 259 | 215 | 42 | 1 |
| nyc_small_high | D | 0 | 0 | 0 | 0 | 30.5 | 259 | 154 | 100 | 142 |
| nyc_small_high | E | 0 | 0 | 0 | 0 | 30.5 | 259 | 154 | 100 | 142 |
| s1k | A | 10,171 | 20,447 | 4,863 | 25,820 | 995 | 8,891 | 8,854 | 0 | 1 |
| s1k | B | 24,529 | 45,056 | 9,188 | 0 | 1,089 | 8,891 | 8,860 | 0 | 1 |
| s1k | C | 17,907 | 31,522 | 10,143 | 0 | 1,136 | 8,891 | 8,862 | 0 | 1 |
| s1k | D | 0 | 0 | 0 | 0 | 180 | 8,891 | 1,786 | 7,097 | 206 |
| s1k | E | 0 | 0 | 0 | 0 | 180 | 8,891 | 1,786 | 7,097 | 206 |
| nyc_s1k | A | 11,445 | 22,902 | 5,294 | 83,378 | 999 | 9,155 | 9,160 | 0 | 1 |
| nyc_s1k | B | 62.7 | 3,932 | 36.7 | 0 | 31.8 | 9,155 | 468 | 8,680 | 1 |
| nyc_s1k | C | 53 | 3,314 | 39.3 | 0 | 32.0 | 9,155 | 468 | 8,680 | 1 |
| nyc_s1k | D | 0 | 0 | 0 | 0 | 30.7 | 9,155 | 450 | 8,687 | 61.0 |
| nyc_s1k | E | 0 | 0 | 0 | 0 | 30.7 | 9,155 | 450 | 8,687 | 61.0 |
| nyc_s1k_high | A | 8,007 | 16,005 | 6,209 | 463 | 1,001 | 4,133 | 4,130 | 0 | 1 |
| nyc_s1k_high | B | 6,960 | 14,601 | 5,675 | 0 | 953 | 4,133 | 3,955 | 180 | 1 |
| nyc_s1k_high | C | 7,003 | 14,369 | 6,006 | 0 | 975 | 4,133 | 3,929 | 180 | 1 |
| nyc_s1k_high | D | 0 | 0 | 0 | 0 | 326 | 4,133 | 1,397 | 2,709 | 178 |
| nyc_s1k_high | E | 0 | 0 | 0 | 0 | 326 | 4,133 | 1,397 | 2,709 | 178 |
| s10k | A | 115,671 | 23,193 | 28,908 | 298,421 | 9,974 | 44,137 | 43,738 | 0 | 1 |
| s10k | B | 391,012 | 74,796 | 74,784 | 0 | 10,455 | 44,137 | 43,666 | 0 | 1 |
| s10k | C | 231,502 | 41,573 | 61,550 | 0 | 11,137 | 44,137 | 43,050 | 0 | 1 |
| s10k | D | 0 | 0 | 0 | 0 | 732 | 44,137 | 4,683 | 39,419 | 186 |
| s10k | E | 0 | 0 | 0 | 0 | 732 | 44,137 | 4,683 | 39,419 | 186 |
| nyc_s10k | A | 129,764 | 26,029 | 31,970 | 321,349 | 9,969 | 45,889 | 45,533 | 0 | 1 |
| nyc_s10k | B | 17,350 | 11,652 | 5,306 | 0 | 2,976 | 45,889 | 16,620 | 29,220 | 1 |
| nyc_s10k | C | 10,181 | 6,787 | 4,679 | 0 | 2,998 | 45,889 | 16,603 | 29,220 | 1 |
| nyc_s10k | D | 0 | 0 | 0 | 0 | 636 | 45,889 | 4,714 | 41,159 | 160 |
| nyc_s10k | E | 0 | 0 | 0 | 0 | 636 | 45,889 | 4,714 | 41,159 | 160 |
| nyc_s10k_high | A | 91,598 | 18,505 | 49,905 | 904 | 9,900 | 28,533 | 27,056 | 0 | 1 |
| nyc_s10k_high | B | 69,418 | 14,153 | 46,346 | 0 | 9,809 | 28,533 | 26,814 | 249 | 1 |
| nyc_s10k_high | C | 59,735 | 11,851 | 49,550 | 0 | 10,081 | 28,533 | 26,352 | 249 | 1 |
| nyc_s10k_high | D | 0 | 0 | 0 | 0 | 1,525 | 28,533 | 5,030 | 23,402 | 162 |
| nyc_s10k_high | E | 0 | 0 | 0 | 0 | 1,525 | 28,533 | 5,031 | 23,406 | 162 |

## Cruise layer flown

Share of the departed flights, lowest layer first. The heading rule gives a flight its layer; it moves to the next one when a building is in the way.

| Scenario | Condition | Cruise layers (m) | Flights departed | 1st layer | 2nd | 3rd | 4th |
|---|---|---|---:|---:|---:|---:|---:|
| s_small | B | 45 / 65 / 85 / 105 | 837 | 1.4 % | 5.4 % | 14.6 % | 78.5 % |
| s_small | D | 45 / 65 / 85 / 105 | 326 | 3.3 % | 10.7 % | 12.3 % | 73.7 % |
| nyc_small | B | 45 / 65 / 85 / 105 | 39 | 3.4 % | 31.6 % | 7.7 % | 57.3 % |
| nyc_small | D | 45 / 65 / 85 / 105 | 39 | 3.4 % | 31.6 % | 7.7 % | 57.3 % |
| nyc_small_high | B | 405 / 425 / 445 / 465 | 216 | 21.9 % | 19.0 % | 24.0 % | 35.1 % |
| nyc_small_high | D | 405 / 425 / 445 / 465 | 154 | 20.8 % | 21.3 % | 25.4 % | 32.5 % |
| s1k | B | 45 / 65 / 85 / 105 | 8,860 | 0.2 % | 0.8 % | 4.8 % | 94.2 % |
| s1k | D | 45 / 65 / 85 / 105 | 1,786 | 1.0 % | 3.7 % | 9.2 % | 86.1 % |
| nyc_s1k | B | 45 / 65 / 85 / 105 | 468 | 15.1 % | 7.2 % | 31.3 % | 46.4 % |
| nyc_s1k | D | 45 / 65 / 85 / 105 | 450 | 15.2 % | 7.2 % | 30.6 % | 46.9 % |
| nyc_s1k_high | B | 405 / 425 / 445 / 465 | 3,955 | 27.0 % | 17.0 % | 33.9 % | 22.0 % |
| nyc_s1k_high | D | 405 / 425 / 445 / 465 | 1,397 | 37.3 % | 11.6 % | 27.9 % | 23.2 % |
| s10k | B | 45 / 65 / 85 / 105 | 43,666 | 0.0 % | 0.1 % | 1.2 % | 98.6 % |
| s10k | D | 45 / 65 / 85 / 105 | 4,683 | 0.2 % | 1.3 % | 5.9 % | 92.5 % |
| nyc_s10k | B | 45 / 65 / 85 / 105 | 16,620 | 9.1 % | 22.6 % | 34.8 % | 33.5 % |
| nyc_s10k | D | 45 / 65 / 85 / 105 | 4,714 | 15.6 % | 22.8 % | 21.7 % | 39.9 % |
| nyc_s10k_high | B | 405 / 425 / 445 / 465 | 26,814 | 24.9 % | 23.0 % | 27.8 % | 24.3 % |
| nyc_s10k_high | D | 405 / 425 / 445 / 465 | 5,030 | 40.3 % | 10.1 % | 21.5 % | 28.2 % |

## Flights by how they ended

Measured window. "No free slot" = all 8 departure delays of the actor (up to 320 s) were refused.

| Scenario | Condition | Flights ended | Arrived | No route: buildings in every layer | No free slot in 8 tries | Other |
|---|---|---:|---:|---:|---:|---:|
| s_small | B | 838 | 100.0 % | 0.0 % | 0.0 % | – |
| s_small | D | 844 | 38.6 % | 0.0 % | 61.4 % | – |
| nyc_small | B | 843 | 4.6 % | 95.4 % | 0.0 % | – |
| nyc_small | D | 843 | 4.6 % | 95.4 % | 0.0 % | – |
| nyc_small_high | B | 258 | 83.7 % | 16.3 % | 0.0 % | – |
| nyc_small_high | D | 253 | 60.4 % | 16.6 % | 23.0 % | – |
| s1k | B | 8,858 | 100.0 % | 0.0 % | 0.0 % | – |
| s1k | D | 8,883 | 20.1 % | 0.0 % | 79.9 % | – |
| nyc_s1k | B | 9,148 | 5.1 % | 94.9 % | 0.0 % | – |
| nyc_s1k | D | 9,137 | 4.9 % | 95.0 % | 0.1 % | – |
| nyc_s1k_high | B | 4,135 | 95.6 % | 4.4 % | 0.0 % | – |
| nyc_s1k_high | D | 4,106 | 34.0 % | 4.4 % | 61.6 % | – |
| s10k | B | 43,665 | 100.0 % | 0.0 % | 0.0 % | – |
| s10k | D | 44,103 | 10.6 % | 0.0 % | 89.4 % | EINVAL 0.0 % |
| nyc_s10k | B | 45,836 | 36.3 % | 63.7 % | 0.0 % | – |
| nyc_s10k | D | 45,873 | 10.3 % | 63.7 % | 26.0 % | – |
| nyc_s10k_high | B | 27,052 | 99.1 % | 0.9 % | 0.0 % | – |
| nyc_s10k_high | D | 28,433 | 17.7 % | 0.9 % | 81.4 % | EINVAL 0.0 % |

## Refused requests by cause

Requests refused by the kernel (`-EBUSY`) in the measured window, by the first conflicting voxel. A flight without a route never asks, so buildings do not appear here.

| Scenario | Condition | Requests refused | First conflict in a pad column | in cruise space | Other error |
|---|---|---:|---:|---:|---:|
| s_small | D | 5,968 | 64.6 % | 35.4 % | – |
| nyc_small | D | 57 | 79.5 % | 20.5 % | – |
| nyc_small_high | D | 1,180 | 82.5 % | 17.5 % | – |
| s1k | D | 66,534 | 42.0 % | 58.0 % | – |
| nyc_s1k | D | 1,370 | 45.5 % | 54.5 % | – |
| nyc_s1k_high | D | 27,648 | 65.7 % | 34.3 % | – |
| s10k | D | 339,820 | 24.4 % | 75.6 % | – |
| nyc_s10k | D | 118,044 | 28.9 % | 71.1 % | – |
| nyc_s10k_high | D | 211,295 | 46.3 % | 53.7 % | – |

## IsaacWorld against StubWorld

`nyc_small_high`, condition E, 2,400 ticks, stub radar. Isaac Sim (Python 3.10, numpy 1.26) rendered one 1920 × 1080 picture per tick; the StubWorld runs are those of the sweep (Python 3.13, numpy 2).

| Metric | Seed 1: StubWorld | IsaacWorld | Seed 2: StubWorld | IsaacWorld | Seed 3: StubWorld | IsaacWorld |
|---|---:|---:|---:|---:|---:|---:|
| flights_spawned | 263 | 263 | 242 | 242 | 273 | 273 |
| flights_completed | 154 | 154 | 149 | 149 | 158 | 158 |
| flights_rejected | 104 | 104 | 91 | 91 | 106 | 106 |
| intrusions | 0 | 0 | 0 | 0 | 0 | 0 |
| collisions | 0 | 0 | 0 | 0 | 0 | 0 |
| delay_mean_s | 139.5725557 | 139.5725557 | 148.5072142 | 148.5072142 | 149.5262484 | 149.5262484 |
| delay_p95_s | 330.4278876 | 330.4278876 | 325.7589459 | 325.7589459 | 327.7938669 | 327.7938669 |
| ground_delay_mean_s | 134.9350649 | 134.9350649 | 145.0671141 | 145.0671141 | 145.1582278 | 145.1582278 |
| claims_decided | 1,345 | 1,345 | 1,221 | 1,221 | 1,449 | 1,449 |
| claims_rejected | 1,187 | 1,187 | 1,068 | 1,068 | 1,284 | 1,284 |
| holds | 0 | 0 | 0 | 0 | 0 | 0 |
| mean_airborne | 30.08788889 | 30.08788889 | 29.9795 | 29.9795 | 31.33877778 | 31.33877778 |
| peak_intervals | 11,410 | 11,410 | 12,182 | 12,182 | 11,437 | 11,437 |
| every metric equal | | yes | | yes | | yes |
| `events.jsonl` equal, byte for byte | | yes | | yes | | yes |

## Frame rate

`nyc_small_high`, 25 near tiles and 37 far tiles, RTX 3090, 1920 × 1080, no other load. Every frame moves every drone.

| Drones | Frames per second | Frame, median (ms) | Frame, 95 % (ms) | Write of all positions (ms) | Pictures read back per second |
|---:|---:|---:|---:|---:|---:|
| 0 | 15.6 | 64.1 | 68.5 | 0.7 | 3.0 |
| 1,000 | 14.6 | 68.7 | 76.8 | 1.3 | 2.9 |
| 5,000 | 14.1 | 70.7 | 78.8 | 2.2 | 2.9 |
| 10,000 | 13.8 | 72.6 | 81.2 | 3.2 | 2.8 |

![nyc_s1k_high in Isaac Sim, tick 700: drones and the 5,000 claimed voxels nearest to the camera](nyc_isaac_s1k.jpg)

*`nyc_s1k_high`, condition E, tick 700, drawn by Isaac Sim during the run: drones (7.5 times their size) and the 5,000 claimed voxels nearest to the camera, bright where valid now.*

## Radar

The runs above use the stub radar, as the acceptance test asks. The other two were tried on `nyc_small_high`, condition E.

| Radar | Result |
|---|---|
| Stub with a line-of-sight test (`isaac.radar=stub_los`), 3 whole runs | 64 % of the detections stay, the others have a building in the way. Metrics equal to those without the test: without faults the actors' own reports are enough |
| RTX radar (`isaac.radar=rtx`), 4 radars on one tower, 300 ticks | Sees 16 % of the airborne drones, the stub radar of the same tower 50 %. 0.0 detections a tick belong to no drone (stub: 1.2). 0.3 s of computing per tick |
| RTX radar, 16 radars on four towers, stopped after 10 ticks | 22 detections a tick with 0 drones in the air: ghosts. 9 s of computing per tick |

One RTX radar over Central Park, eight drones 30 to 420 m away and up to 220 m higher, 30 frames. Seen = a return within 15 m of the drone.

| Profile, in the order of the test | Drones seen (of 8) | Farthest (m) |
|---|---:|---:|
| shipped | 0 | – |
| 500 m, 90 x 120 degrees, 4 rays per degree | 0 | – |
| the same, no floor | 7 | 320 |
| the same, no floor, 8 rays per degree | 0 | – |
| the same, no floor, 8 rays, 3 degree cells | 8 | 420 |

The shipped profile is a car radar and drops echoes as weak as a 2 m drone's. In the test before this one the profile with 8 rays and 5 degree cells saw all 8 drones; here it returned nothing. The cause is not known.

## Demo video

![Side by side, video time 59 s](nyc_video_side.jpg)

`out/nyc-demo/spatialos-nyc.mp4` (not in git), 98 s, 1920 × 1080, 30 fps: [`../demo-video.md`](../demo-video.md). The airborne and given-up counters were compared with `timeline.csv` and `events.jsonl` at all 610 whole-second readings: no difference.
