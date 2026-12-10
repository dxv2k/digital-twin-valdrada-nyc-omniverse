---
title: See labels and depth in Omniverse
kind: tutorial
---

# See labels and depth in Omniverse

With the simulator from [Your first Omniverse frame](/tutorials/first-frame) still running, you will put three cameras at one
pose and take one capture that carries three planes: the beauty frame, a semantic class for every pixel, and metric
depth. You will save four PNGs and count the road and building pixels yourself.

Nothing new is started in this tutorial. If the core and the renderer are not running (`tools/usd/omniverse/run_omniverse.py
--status` says), go back and do step 2 of the first tutorial: `tools/usd/omniverse/run_omniverse.py`.

## 1. Run the script

In the same terminal, at the checkout root (`$REPO` is set in the first tutorial; in a new terminal run `export
REPO=/path/to/valdrada` first):

```bash
uv run --with-editable "$REPO/PythonAPI" --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_labels_depth.py"
```

It spawns `sensor.camera.rgb`, `sensor.camera.semantic_segmentation` and `sensor.camera.depth` at the same pose and
field of view, so the core asks the renderer for one capture with three planes. It ticks until the core stamps all
three with one frame, writes the files, and counts two classes:

```text
frame      : 6; rgb, semantic and depth all on frame 6
image      : 1280x720, fov 75
road       :   181784 pixels  19.7 % of the frame
building   :   429820 pixels  46.6 % of the frame
depth      : 5th / 50th / 95th percentile 19.3 / 33.4 / 100.6 m; sky 0.4 %
wrote      : /path/to/valdrada/out/tutorial-labels-depth/rgb.png, semantic.png, depth.png, depth_colour.png
done       : in 7.5 s
```

The numbers are pixel counts over the 1280 × 720 frame: `road` covers a fifth of the view, `building` almost half.
The frame is the same junction and pose as the first tutorial, with a 75° lens instead of the rgb camera's default 90°
and the camera fixed at 18 m up.

## 2. Look at `semantic.png`

`semantic.png` uses the server's class palette: one colour per class, no textures. In this frame:

- Dark grey `building` fills the left and right thirds and the whole upper background.
- Muted purple `road` runs from the bottom edge through the intersection and up the avenue.
- Magenta `sidewalk` wraps all four corners; olive `vegetation` marks the street trees.
- White `road_marking` draws the crosswalks, lane lines, the left-turn arrow and the word `ONLY`.
- Crimson pedestrians stand on the near sidewalks; navy blobs are vehicles past the junction.
- `sky` is only a small blue patch at the top centre (0.3 % of the frame).

There are no large black, unlabelled regions. The ground classes the renderer does not label itself are filled by the
core from the simulation's surface ([Ground truth](/explanation/ground-truth)); the full table is in
[Semantic classes](/reference/semantic-classes).

## 3. Look at the depth

Two depth files come out of the same capture:

- `depth.png` is a 16-bit PNG in millimetres. It is exact up to 65.535 m and clips beyond, so distant buildings
  saturate to white.
- `depth_colour.png` is a colour map of the full float32 depth: near is red, far is blue, and pixels with no geometry
  (sky) are dark navy.

All three planes carry the same frame stamp. The Omniverse depth annotator has been measured to return the previous
capture's depth, but this rig is static, so the image is the one the camera asked for; a moving rig reads depth one
step later ([Ground truth](/explanation/ground-truth)).

In `depth_colour.png` the façades along both edges and the street in the lower half are orange, the avenue recedes
through yellow and green, and the only dark navy patch is the sky at the top centre. The percentiles in the output
say the same in numbers: half the image is closer than 33.5 m, and 5 % is farther than 101.3 m. The colour map uses
the full range up to the camera's `depth_max`, which is why the far end of the avenue still has a colour.

Depth is the distance along the camera's view axis, not the straight-line distance from the camera, and the camera
frame is the API's: x forward, y left, z up ([Sensors](/reference/python-api/sensors)). The script does not back-project the plane; the
depth example in `PythonAPI/examples/tutorials/depth.py` turns the same plane into a coloured point cloud.

## 4. Check the counts

The script reads `sem.to_numpy()` — the raw class id per pixel — and looks the ids of `road` and `building` up in
`world.get_semantic_classes()`, so the counts do not depend on a hard-coded table. It prints absolute pixel counts,
which you can reproduce with any image tool. The class ids are the server's table, not an image convention; the
semantic PNG keeps the palette, and `sem.save_to_disk(path, colorize=False)` writes the ids as a grey PNG instead.

## What you did

One pose, one capture, three planes: you now have a colour image, a class map and a depth map of the same instant, and
you know how to turn the class map into counts.

Next: [Drive a taxi and record data in Omniverse](/tutorials/drive-and-record) uses the same session to move a vehicle
and write a short rgb + semantic sequence.
