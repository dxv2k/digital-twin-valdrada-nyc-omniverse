# Spatial OS on our NYC city

Stage 1 and M5 of `poc-spec-v0.1.md`: the kernel PoC on our USD city, and Isaac Sim as its world. Results: `reports/nyc.md` (all runs: `reports/nyc-runs.md`). The kernel, the library, the actors and the evaluator are those of the PoC, unchanged.

```mermaid
flowchart LR
  U["USD city<br/>out/usd_full/scene_full.usda"] -->|"voxelize_usd.py<br/>CPU, usd-core"| N["configs/nyc/*.npz<br/>occ, origin, voxel_size"]
  N --> R["spatialos.run / sweep<br/>StubWorld"]
  N --> I["spatialos.isaac.run_isaac<br/>IsaacWorld"]
  U -->|"tiles as payloads"| I
  R --> T["reports/nyc.md"]
  I --> T
  R -->|trace| F["tools/demo_video/film.py"]
  U --> F
```

## From USD to voxels

`uv run python -m spatialos.isaac.voxelize_usd --scenario nyc_s1k` reads the stage named in `city.usd` (`configs/defaults.yaml`) and writes the scenario's `city.static_occupancy` file.

| Step | Rule |
|---|---|
| Frame | ENU metres of the stage: x east, y north, z up (stage X, −Z, Y; `metersPerUnit` and the up axis are read from the stage). `origin` = the grid's south-west ground corner in that frame. |
| Ground | z = 0 is 3.52 m of the stage, the height of the sidewalks. The ground of the export is flat in all three areas. |
| Solid | Meshes and point instances under `/Buildings/` and `/RoofClutter/` (tanks, bulkheads). Each triangle is clipped to the 20 × 20 m cells it touches; the highest point left is the height of the cell, and every voxel up to it is static. |
| Pads | Open ground only: the whole cell is land, no building over any part of it, no tree within 8 m of its centre; at least 100 m apart (spec); chosen at random by the run's seed. Not on roofs: the kernel and the stage 0 world know a drone as landed only in the ground layer. |
| Radar towers | As the spec: a 600 m square grid, 500 m range. No site was looked for in the real city. |

| Area | Where | Why |
|---|---|---|
| `nyc_small` 1 × 1 km | 48th Street to Central Park, 40.7597–40.7687 N, 73.9854–73.9736 W | 40 pads do not fit on open ground around Times Square (34 to 37 do); this is the nearest square to the east where they fit |
| `nyc_s1k` 4 × 4 km | Times Square in the centre | the area asked for |
| `nyc_s10k` 10 × 10 km | Manhattan below 96th Street, Long Island City, Williamsburg, 40.7112–40.8011 N, 74.0187–73.9000 W | the largest grid of the spec. A larger square loses routes to the claim limit: a straight route of more than about 12.8 km needs over 4,096 volumes |

New Jersey is not in the export: 26 % of `nyc_s10k` and 18 % of `nyc_s1k` is water or has no data. No pad is placed there.

## Two altitude variants

| | Cruise layers | World height | Radar height |
|---|---|---|---|
| `nyc_small`, `nyc_s1k`, `nyc_s10k` | 45 / 65 / 85 / 105 m, as the spec | 120 m | 30 m |
| `…_high` (configuration only, not the spec's layers) | 405 / 425 / 445 / 465 m | 480 m | 235 m |

The planner of the PoC flies straight lines at one height. At the spec's heights 95 % of the trips have no free line in any layer, so the runs say little about the kernel. The high variant uses the lowest of the tested heights at which fewer than 5 % of the trips of `nyc_s1k` have none (table in `reports/nyc.md`). The radar stands half way up so that its 500 m range covers everything from the ground to the top layer.

## Isaac Sim as the city

`tools/isaac.sh` runs a module of this repository in the image `valdrada-omniverse:4.5.0` (`renderer/docker`), one at a time.

```bash
tools/isaac.sh -m spatialos.isaac.run_isaac --scenario nyc_small_high --condition E --seed 1 2 3 --out runs/m5/nyc_small_high_E
tools/isaac.sh -m spatialos.isaac.run_isaac --scenario nyc_small_high --bench 1000 5000 10000 --out runs/m5/bench
tools/isaac.sh -m spatialos.isaac.run_isaac --scenario nyc_s1k_high --out runs/m5/s1k_pictures --ticks 720 --pictures 600 720
```

| Part | What it does |
|---|---|
| `isaac/bridge.py` | Starts Isaac Sim, opens the city with nothing loaded, loads the tiles around the grid, camera, pictures. All drones are one `PointInstancer`: a tick is one write of four arrays, whatever their number. |
| `isaac/isaac_world.py` | `IsaacWorld` = `StubWorld` motion, wind and radar plus the scene. Once per tick, after the last substep: positions to the instancer, N Kit frames, then the sensors. Kit never advances by itself. |
| `isaac/overlay.py` | Drone colour by actor state; at most 5,000 claimed voxels nearest to the camera. |
| `isaac/rtx_radar.py` | `isaac.radar=rtx`: RTX radars on the first towers instead of their stub radar. |

| Verified in Isaac Sim 4.5 (Kit 106.5) | Result |
|---|---|
| Fastest supported way to move many instances | `PointInstancer` arrays through USD, default scene delegate. The fast Fabric delegate does not draw instancer instances (`docs/reports/s3_report.md`) |
| Kit's own viewport | Must be switched off: it renders the city a second time and made a frame take 1.8 s |
| Start-up time | Kit writes compiled shaders into its package folder inside the container, so every start compiled them again (12 to 17 min). `tools/isaac.sh` keeps them in the volume `spatialos-kit-cache`: 25 s without tiles, about 1 min with 25 tiles |
| RTX radar | `IsaacSensorCreateRtxRadar` with `RtxSensorCpuIsaacComputeRTXRadarPointCloud`; motion BVH must be set at start (`/renderer/raytracingMotion/enabled`). It measures Doppler from the motion between two frames, so the drones are moved along their velocity over 8 frames per tick. The answer comes some frames late: with 3 frames per tick the kernel got no detection at all |
| Kit's clock | Follows the wall clock by default. `bridge.py` sets a fixed step of 1/60 s per frame |
| Its profiles | JSON files inside the extension `omni.sensors.nv.common`, read from nowhere else: `rtx_radar.py` writes its own beside them at start. The shipped ones drop echoes as weak as a drone's (`RcsTuningCoefficients`, `CfarMinVal`) |

### Which radar is used

| `isaac.radar` | Use |
|---|---|
| `stub` (default) | Every result in `reports/nyc.md` unless it says otherwise. The acceptance test needs it |
| `stub_los` | The spec's fallback: the stub radar with a line-of-sight test against the voxels of the city. As fast as `stub` |
| `rtx` | An experiment, not a sensor to rely on. One tower sees a third as many drones as its stub radar; four towers take 9 s per tick and report 22 objects with no drone in the air. Runs without the camera's picture: beside a camera the RTX radars return nothing |

`tools/rtx_radar_probe.py` repeats the test of the profiles. Numbers: `reports/nyc.md`, Radar.
