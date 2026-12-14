---
title: Drive a taxi and record data in Omniverse
kind: tutorial
---

# Drive a taxi and record data in Omniverse

`tutorial_drive_record.py` spawns `vehicle.taxi2` on a lane near W 120th St & Amsterdam Ave, hands it to the core's
traffic simulation with `set_autopilot(True, route=["straight", "right"])`, attaches an rgb and a semantic camera 6.5 m
behind it, and writes 20 frames of each to `out/tutorial-drive-record/`.

```mermaid
sequenceDiagram
  participant S as script
  participant C as core
  participant K as Kit renderer
  S->>C: spawn_actor vehicle.taxi2 at a spawn point
  S->>C: taxi.set_autopilot(True, route)
  S->>C: spawn rgb + semantic cameras, attach_to taxi
  loop until 20 frames of each
    S->>C: world.tick() (0.05 s)
    C->>C: move traffic, move taxi, move attached cameras
    C->>K: render.state (poses every tick)
    C->>K: render.capture (every 10th tick)
    K-->>C: rgb + semantic images
    C-->>S: callbacks, save_to_disk(frame.png)
  end
  S->>C: destroy cameras and taxi
```

## Prerequisites

The core and the renderer from [Your first Omniverse frame](/tutorials/first-frame) are running
(`tools/usd/omniverse/run_omniverse.py --status`). In a new terminal, `export REPO=/path/to/valdrada` first.

## 1. Run the script

```bash
uv run --with-editable "$REPO/PythonAPI" --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_drive_record.py"
```

The script:

1. sets synchronous mode with a 0.05 s step (`WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)`), so
   the core advances only when the script calls `world.tick()`;
2. puts the spectator 30 m above W 120th St & Amsterdam Ave (the geolocation point, not the junction) and waits for the tiles (`wait_until_loaded`);
3. takes the first spawn point within 90 m of the junction (`map.get_spawn_points`) and spawns the taxi there;
4. gives the taxi the route `["straight", "right"]`: at the next two junctions it goes straight, then turns right;
5. spawns two cameras attached to the taxi at `Location(-6.5, 0, 3.0)`, `Rotation(pitch=-12)`: 6.5 m behind, 3 m up,
   tilted 12° down (x forward, y left, z up). Both have `fov` 90 and `sensor_tick` 0.5, so each captures every 0.5 s of
   simulation time, which is every tenth tick;
6. ticks until both cameras have delivered 20 images (at most 400 ticks). Each callback saves
   `rgb/<frame>.png` or `semantic/<frame>.png`, with the frame number in six digits;
7. destroys the cameras and the taxi.

Output, trimmed to every tenth tick and the summary:

```text
taxi       : Vehicle(id=109, type_id='vehicle.taxi2') at (1024.6, 2824.2)
tick 10    : frame 16, taxi at (1024.4, 2824.3), 0.9 m/s, 1/20 frames
tick 100   : frame 106, taxi at (1009.2, 2832.5), 3.5 m/s, 10/20 frames
tick 190   : frame 196, taxi at (1005.3, 2834.6), 0.0 m/s, 19/20 frames
wrote      : 20 rgb frames to /path/to/valdrada/out/tutorial-drive-record/rgb and 20 semantic frames to /path/to/valdrada/out/tutorial-drive-record/semantic
taxi       : 0.9 m/s at the first sample, 0.0 m/s at the last
done       : 20 frames over 191 ticks in 104.8 s
```

| Quantity | Value in this run |
|---|---|
| ticks | 191 (9.55 s of simulation) |
| captures per camera | 20 |
| wall time | 104.8 s for the whole run: `uv` start-up, 191 ticks and 20 captures per camera; ticks and captures were not timed separately |
| taxi speed | under 1 m/s at the start, about 5.6 m/s at the fastest, 0 at the end |

The files are `rgb/000007.png` … `rgb/000197.png` and the same names under `semantic/`. The names are
frame numbers, so the first file is the first capture's frame (here `000007`), not `000001`; your numbers differ by a
few frames. A folder from an earlier run keeps its old files.

## 2. Look at the frames

The last rgb frame, here `out/tutorial-drive-record/rgb/000197.png`, shows the taxi from behind and above, stopped
behind a queue at a crosswalk:

![A chase view behind the yellow taxi: a black van ahead at a crosswalk, a white van and a yellow cab beyond, brick blocks on both sides](/img/exA/tutorial-frame-193.jpg)

*Frame 000193 of an earlier run of this script.*

In the same frame under `semantic/`, vehicles are blue and navy, pedestrians crimson, road purple, sidewalk magenta,
grass green, trees olive and crosswalk paint white; the blue-violet strips along the kerbs are `gutter`, filled in by
the core. Compare `rgb/000007.png` (the start) with the last frame: the taxi moved about 22 m.

## 3. Stop the session

```bash
tools/usd/omniverse/run_omniverse.py --stop
```

```text
stopping container valdrada-omni-renderer (Kit gets up to 20 s)
renderer log kept in /tmp/valdrada-omniverse-1000/renderer-20261210-113012.log
stopping the core on port 2000 (pid 1250084)
stopped.
```

It stops the container, saves Kit's log under `$TMPDIR/valdrada-omniverse-<uid>/`, then stops the core. The frames stay
in `out/tutorial-drive-record/`.

## If it fails

| Symptom | Cause | Fix |
|---|---|---|
| `only N of 20 frames arrived` | the taxi or the renderer stalled within 400 ticks | `run_omniverse.py --status`; run again |
| `needs_renderer` | no renderer attached within the 900 s of `wait_for_renderer`, or it detached later | wait for the launcher to print `READY`, then run again |
| script cannot connect to `127.0.0.1:2000` | the core was stopped | `tools/usd/omniverse/run_omniverse.py` |

## Next

- [Record a dataset](/how-to/record-a-dataset): file layout and a COCO file.
- [Spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle): manual control and routes.
- [Actors](/reference/python-api/actors): spawn and attachment rules.
