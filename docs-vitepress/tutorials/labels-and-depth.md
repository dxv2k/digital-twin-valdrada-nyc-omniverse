---
title: See labels and depth in Omniverse
kind: tutorial
---

# See labels and depth in Omniverse

`tutorial_labels_depth.py` spawns an rgb, a semantic and a depth camera at one pose, takes one capture that carries all
three planes, saves four PNGs and counts the `road` and `building` pixels from the class ids.

```mermaid
flowchart LR
  S["tutorial_labels_depth.py"]
  C["core"]
  K["Kit renderer"]
  S -- "spawn 3 cameras, same pose, fov 75" --> C
  S -- "world.tick()" --> C
  C -- "render.capture: one group, 3 outputs" --> K
  K -- "rgb, class ids, float32 depth" --> C
  C -- "3 images, same frame number" --> S
```

## Prerequisites

The core and the renderer from [Your first Omniverse frame](/tutorials/first-frame) are running.
`tools/usd/omniverse/run_omniverse.py --status` says so; if not, run `tools/usd/omniverse/run_omniverse.py` and wait for
`READY`. In a new terminal, `export REPO=/path/to/valdrada` first.

## 1. Run the script

```bash
uv run --with-editable "$REPO/PythonAPI" --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_labels_depth.py"
```

The script:

1. calls `client.wait_for_renderer()` (up to 900 s, printing a status line every 15 s), places the spectator over
   W 120th St & Amsterdam Ave (same pose as the first tutorial: 18 m up, pitch -20°, yaw 45°) and calls
   `world.wait_until_loaded(timeout=15)`;
2. spawns `sensor.camera.rgb`, `sensor.camera.semantic_segmentation` and `sensor.camera.depth` at that pose with
   `fov` 75, each with a `listen` callback;
3. ticks up to 10 times until the three images all carry the frame number `world.tick()` returned;
4. saves `rgb.png`, `semantic.png`, `depth.png` and `depth_colour.png` in `out/tutorial-labels-depth/`;
5. looks up the ids of `road` and `building` in `sem.classes` (the server's class table) and counts the pixels of
   `sem.to_numpy()` that equal each id.

```text
frame      : 6; rgb, semantic and depth all on frame 6
image      : 1280x720, fov 75
road       :   181784 pixels  19.7 % of the frame
building   :   429820 pixels  46.6 % of the frame
depth      : 5th / 50th / 95th percentile 19.3 / 33.4 / 100.6 m; sky 0.4 %
wrote      : /path/to/valdrada/out/tutorial-labels-depth/rgb.png, semantic.png, depth.png, depth_colour.png
done       : in 7.5 s
```

The frame number, the counts and the percentiles depend on the checkout. The counts are over 1280 × 720 = 921,600
pixels, so any image tool can reproduce them from `semantic.png`'s colours.

## 2. The files

| File | Contents |
|---|---|
| `rgb.png` | the beauty frame, 8-bit RGB |
| `semantic.png` | one palette colour per class id, from the server's class table |
| `depth.png` | 16-bit grey, millimetres, clipped at 65.535 m (farther pixels, including sky, are white) |
| `depth_colour.png` | the float32 depth, log-scaled between 2 m and `depth_max` (1000 m), turbo colour map, near red, far blue; pixels at `depth_max` (sky) dark navy |

![One capture split into rgb, semantic palette and depth, all on one frame number](/img/howto/capture-planes.png)

*A showcase capture at another pose, not this script's output: three planes from one sensor group. In the depth panel
bright is near.*

In `semantic.png`:

| Colour | Class |
|---|---|
| dark grey | `building` |
| muted purple | `road` |
| magenta | `sidewalk` |
| olive | `vegetation` |
| white | `road_marking`: crosswalks, lane lines, the turn arrow, `ONLY` |
| crimson | `pedestrian` |
| navy | vehicles |

The full table is [Semantic classes](/reference/semantic-classes). The ground classes the renderer does not label
itself come from the core ([Ground truth](/explanation/ground-truth)), so the image has no large black unlabelled
areas.

## 3. Depth values

Depth is the distance along the camera's view axis in metres, not the straight-line distance to the camera
(`DepthImage` in `PythonAPI/spatialtwin/sensor_data.py`). Pixels with no geometry hold `depth_max`, 1000 m. The
percentiles in the output skip those pixels (`sky`). The camera frame is x forward, y left, z up
([Sensors](/reference/python-api/sensors)). `PythonAPI/examples/tutorials/depth.py` turns the same plane into a point
cloud.

## 4. Class ids as numbers

`sem.to_numpy()` returns a 720 × 1280 `uint8` array of class ids. The script does not hard-code ids; it reads them from
`sem.classes`, a list of `{id, name, rgb, isthing}` for every class. `sem.save_to_disk(path, colorize=False)` writes
the ids as an 8-bit grey PNG instead of the palette.

## If it fails

| Symptom | Cause | Fix |
|---|---|---|
| `no complete rgb+semantic+depth capture arrived` | a renderer is attached, but the three images never shared a frame in 10 ticks | `run_omniverse.py --status`; run the script again |
| `needs_renderer` | no renderer attached within the 900 s of `wait_for_renderer`, or it detached later | wait for the launcher to print `READY`, then run again |
| script cannot connect to `127.0.0.1:2000` | the core was stopped, or runs on another port | start it again, or pass `--port N` to the script |
| `ModuleNotFoundError: numpy` | the script ran without `--with numpy` | use the command above |

## Next

[Drive a taxi and record data in Omniverse](/tutorials/drive-and-record) uses the same session to move a vehicle and
write a short rgb and semantic sequence.
