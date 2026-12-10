---
title: Drive a taxi and record data in Omniverse
kind: tutorial
---

# Drive a taxi and record data in Omniverse

With the simulator from [Your first Omniverse frame](/tutorials/first-frame) still running, you will spawn a taxi, let the
traffic simulation drive it on a planned route, ride 6.5 m behind it with an rgb camera and a semantic camera, and
write 20 frames of each to disk. It is the same core and the same renderer as the first two tutorials; nothing new is
started until the last step, which stops the session.

## 1. Run the script

In the same terminal, at the checkout root (`$REPO` is set in the first tutorial; in a new terminal run `export
REPO=/path/to/valdrada` first):

```bash
uv run --with-editable "$REPO/PythonAPI" --with numpy python \
    "$REPO/tools/usd/omniverse/valdrada_omni/tutorial_drive_record.py"
```

The script spawns `vehicle.taxi2` at a lane pose by W 120th St & Amsterdam Ave, gives it the route
`["straight", "right"]`, and attaches both cameras to it at `Location(-6.5, 0, 3.0)`, `Rotation(pitch=-12)`: 6.5 m
behind, 3 m up, looking slightly down. `sensor_tick` is 0.5 s, so the cameras capture every tenth 0.05 s step. Real
output, trimmed to every tenth tick and the summary:

```text
taxi       : Vehicle(id=109, type_id='vehicle.taxi2') at (1024.6, 2824.2)
tick 10    : frame 16, taxi at (1024.4, 2824.3), 0.9 m/s, 1/20 frames
tick 100   : frame 106, taxi at (1009.2, 2832.5), 3.5 m/s, 10/20 frames
tick 190   : frame 196, taxi at (1005.3, 2834.6), 0.0 m/s, 19/20 frames
wrote      : 20 rgb frames to /path/to/valdrada/out/tutorial-drive-record/rgb and 20 semantic frames to /path/to/valdrada/out/tutorial-drive-record/semantic
taxi       : 0.9 m/s at the first sample, 0.0 m/s at the last
done       : 20 frames over 191 ticks in 104.8 s
```

The taxi accelerates from under 1 m/s to about 5.6 m/s, then slows to a stop by the last frames; 191 ticks are
9.55 s of simulation and 20 captures. Each capture is a full Kit render from the moving camera's own pose, so the recording
costs about 5.2 s of wall time per frame here, much more than the single still frame in the first tutorial.

Files land as `rgb/000007.png` … `rgb/000197.png` and the same names under `semantic/`. The names are frame numbers, so
the sequence starts at the frame of the first capture (here `000007.png`), not `000001.png`; yours differ by a few frames
because the actor ids and the first frame depend on what ran before. A folder from an earlier run keeps its old files.

## 2. Look at the frames

Open the last rgb frame, here `out/tutorial-drive-record/rgb/000197.png`:

- The taxi is centred in the lower half, seen from behind and above: a yellow cab with a black rear window and a red
  tail-light bar.
- Ahead of it a blue SUV waits at a white zebra crossing with pedestrians on it; a second yellow cab is in the left
  lane, and a white van fills the right lane beside the taxi, with a pedestrian in a dark suit at its rear corner.
- The street runs to a signalled intersection with a tall brick block ahead, grey-violet blocks on both sides and
  street trees on the left and right. Shadows are hard and the light is sunny.

Open the same frame under `semantic/`. The vehicles are the blue and navy classes, pedestrians crimson, road purple,
sidewalks magenta, the lawn green and trees olive; the blue-violet strips along the kerbs are `gutter`, the core's ground
fill. Buildings and sky are the dark grey background; the crosswalk paint is white. There are no large black, unlabelled
regions.

Compare `rgb/000007.png` with `rgb/000197.png`: the first is the view at the start of the run and the last after the
taxi has moved about 22 m and stopped behind the queue. The whole block between them is in the sequence.

## 3. Stop what you started

One command stops the container (Kit gets up to 20 s; its log is kept in `$TMPDIR/valdrada-omniverse-<uid>/`, usually
`/tmp/valdrada-omniverse-1000/`) and then
the core:

```bash
tools/usd/omniverse/run_omniverse.py --stop
```

```text
stopping container valdrada-omni-renderer (Kit gets up to 20 s)
renderer log kept in /tmp/valdrada-omniverse-1000/renderer-20261210-113012.log
stopping the core on port 2000 (pid 1250084)
stopped.
```

The core's log shows the detach (`[core-api] renderer #… (omniverse) detached`) and `[core-api] stopping`.

Both processes are gone. The frames stay in `out/tutorial-drive-record/`.

## What you did

You spawned an actor, handed it to the traffic simulation, attached a sensor rig to it, and recorded a short
sequence of rgb and semantic frames through the Python API alone. The same pattern scales to more cameras and longer
runs: see [Record a dataset](/how-to/record-a-dataset) for the file layout and a COCO file,
[Spawn and drive a vehicle](/how-to/spawn-and-drive-vehicle) for manual control and routes, and
[Actors](/reference/python-api/actors) for the spawn and attachment rules.
