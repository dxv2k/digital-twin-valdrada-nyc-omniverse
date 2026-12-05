---
title: Drive a taxi and record data
kind: tutorial
---

# Drive a taxi and record data

With the simulator from [Your first frame](/tutorials/first-frame) still running, you will spawn a taxi, let the
traffic simulation drive it on a planned route, ride 6.5 m behind it with an rgb camera and a semantic camera, and
write 20 frames of each to disk. It is the same core and the same renderer as the first two tutorials; nothing new is
started until the last step, which stops the session.

## 1. Run the script

In the terminal where you ran the previous script:

```bash
cd /tmp
uv run --no-config --no-project --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_drive_record.py"
```

The script spawns `vehicle.taxi2` at a lane pose by W 120th St & Amsterdam Ave, gives it the route
`["straight", "right"]`, and attaches both cameras to it at `Location(-6.5, 0, 3.0)`, `Rotation(pitch=-12)`: 6.5 m
behind, 3 m up, looking slightly down. `sensor_tick` is 0.5 s, so the cameras capture every tenth 0.05 s step. Real
output, trimmed to every tenth tick and the summary:

```text
taxi       : Vehicle(id=104, type_id='vehicle.taxi2') at (1024.6, 2824.2)
tick 10    : frame 12, taxi at (1024.4, 2824.3), 0.9 m/s, 1/20 frames
tick 100   : frame 102, taxi at (1007.6, 2833.4), 5.7 m/s, 10/20 frames
tick 190   : frame 192, taxi at (998.2, 2838.5), 0.1 m/s, 19/20 frames
wrote      : 20 rgb frames to /media/ubuntu_data/self-project/valdrada/out/tutorial-drive-record/rgb and 20 semantic frames to /media/ubuntu_data/self-project/valdrada/out/tutorial-drive-record/semantic
taxi       : 0.9 m/s at the first sample, 0.1 m/s at the last
done       : 20 frames over 191 ticks in 114.7 s
```

The taxi accelerates from under 1 m/s to about 6 m/s, then slows to a near stop by the last frames; 191 ticks are
9.55 s of simulation and 20 captures. Each capture is a full Kit render from the moving camera's own pose, so the recording
costs about 5.7 s of wall time per frame here, much more than the single still frame in the first tutorial.

Files land as `rgb/000003.png` … `rgb/000193.png` and the same names under `semantic/`. The names are frame numbers,
so the sequence starts at `000003.png`, not `000001.png`.

## 2. Look at the frames

Open the last rgb frame, `out/tutorial-drive-record/rgb/000193.png`:

- The taxi is centred in the lower half, seen from behind: a yellow NYC cab body with a black roof and glass, a
  full-width red tail-light bar and dark bumper.
- Directly ahead, a black high-roof van is stopped at a white zebra crossing; pedestrians cross in front of it and
  walk on both sidewalks, and a large bare tree trunk stands at the right edge.
- The street runs to a signalled intersection with a tan brick block ahead, a grey concrete building on the right and
  trees on the left. Shadows are strong and the light is sunny.

Open `out/tutorial-drive-record/semantic/000193.png` for the same frame as classes. The taxi body is the blue `car`
class, the van ahead a darker navy `truck` class, pedestrians crimson, road purple, sidewalks magenta, buildings dark
grey and trees olive. The crosswalk and lane paint are white. There are no large black, unlabelled regions.

Compare `rgb/000003.png` with `rgb/000193.png`: the first is the view at the start of the run and the last after the
taxi has moved about 30 m. The whole block between them is in the sequence.

## 3. Stop what you started

Stop the renderer first, then the core. In the second terminal:

```bash
docker rm -f tuta
```

```text
tuta
```

The core terminal prints the detach:

```text
[core-api] renderer #1 (omniverse) detached
```

Then press `Ctrl-C` in the core terminal:

```text
[core-api] stopping
```

Both processes are gone. The frames stay in `out/tutorial-drive-record/`.

## What you did

You spawned an actor, handed it to the traffic simulation, attached a sensor rig to it, and recorded a short
sequence of rgb and semantic frames through the Python API alone. The same pattern scales to more cameras and longer
runs: see [Record a dataset](/how-to/record-a-dataset) for the file layout and a COCO file,
[Spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle) for manual control and routes, and
[Actors](/reference/python-api/actors) for the spawn and attachment rules.
