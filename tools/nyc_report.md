# Spatial OS on our NYC city: results

Method and commands: [`../nyc.md`](../nyc.md). Every metric of every run: [`nyc-runs.md`](nyc-runs.md). `s_small`, `s1k`, `s10k` are the synthetic city of the PoC, `nyc_…` our USD city with the spec's altitude layers, `nyc_…_high` the same with the layers moved over the roofs (configuration only). Means over seeds 1, 2, 3.

- **Claims keep drones apart in Midtown as they did in the synthetic city.** No intrusion and no collision in any fault-free run with claims (D, E).
- **At the spec's 45 to 105 m Midtown is closed to straight lines.** 95 % of the trips at 1 and 4 km, 64 % at 10 km, find buildings in all four layers.
- **Over the roofs (405 to 465 m) the routes are free, and the pad columns become the limit:** most refused requests conflict in a pad column first at 1 and 4 km.
- **Isaac Sim gives the same run bit for bit**, and 10,000 drones cost it little more than none.

## City

{{city}}

![nyc_small: the USD city from above beside its voxels](nyc_map_small.jpg)

![nyc_s1k: the USD city from above beside its voxels](nyc_map_s1k.jpg)

## Height of the cruise layers

600 random trips of `nyc_s1k`, seed 1; the four layers are 20 m apart.

{{heights}}

## Synthetic city and NYC

A direct, random layer; B layers by heading; C with the reactive layer; D with claims; E with both. "In buildings" counts drones entering a building: only A flies without looking at them. A trip over the roofs takes two to three times as long, so fewer flights give the same traffic.

{{summary}}

## Cruise layer flown

Share of the departed flights, lowest layer first. The heading rule gives a flight its layer; it moves to the next one when a building is in the way.

{{layers}}

## Flights by how they ended

Measured window. "No free slot" = all 8 departure delays of the actor (up to 320 s) were refused.

{{ends}}

## Refused requests by cause

Requests refused by the kernel (`-EBUSY`) in the measured window, by the first conflicting voxel. A flight without a route never asks, so buildings do not appear here.

{{refusals}}

## IsaacWorld against StubWorld

`nyc_small_high`, condition E, 2,400 ticks, stub radar. Isaac Sim (Python 3.10, numpy 1.26) rendered one 1920 × 1080 picture per tick; the StubWorld runs are those of the sweep (Python 3.13, numpy 2).

{{match}}

## Frame rate

`nyc_small_high`, 25 near tiles and 37 far tiles, RTX 3090, 1920 × 1080, no other load. Every frame moves every drone.

{{fps}}

![nyc_s1k_high in Isaac Sim, tick 700: drones and the 5,000 claimed voxels nearest to the camera](nyc_isaac_s1k.jpg)

*`nyc_s1k_high`, condition E, tick 700, drawn by Isaac Sim during the run: drones (7.5 times their size) and the 5,000 claimed voxels nearest to the camera, bright where valid now.*

{{radar}}

## Demo video

![Side by side, video time 59 s](nyc_video_side.jpg)

`out/nyc-demo/spatialos-nyc.mp4` (not in git), 98 s, 1920 × 1080, 30 fps: [`../demo-video.md`](../demo-video.md). The airborne and given-up counters were compared with `timeline.csv` and `events.jsonl` at all 610 whole-second readings: no difference.
