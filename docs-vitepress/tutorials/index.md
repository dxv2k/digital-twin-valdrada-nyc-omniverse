---
title: Tutorials
kind: tutorial
---

# Tutorials

Three lessons take you from a checkout with no simulator running to a recorded sequence of rgb and semantic frames of
New York City. You drive everything from Python: the cameras, the vehicle, the ticks and the files. No script in these
tutorials imports Omniverse; the renderer is a separate process that the first tutorial starts once.

Do them in order. They share one simulator session.

| Tutorial | You will produce | Measured here |
|---|---|---|
| [Your first frame](/tutorials/first-frame) | the core and the renderer running; one 1280 × 720 rgb PNG of W 120th St & Amsterdam Ave | 11 s for the script on a warm renderer (47 s to 3 min more for the renderer's first capture, once), after a 9 s core boot and a 9 min 31 s launcher run |
| [See labels and depth](/tutorials/labels-and-depth) | a semantic PNG, a depth PNG and a colour-mapped depth PNG of the same frame, plus road and building pixel counts | 8 s |
| [Drive a taxi and record data](/tutorials/drive-and-record) | an autopilot taxi followed by a camera; 20 rgb and 20 semantic frames in two folders; everything stopped | 105 s |

The measured column is from one session on an RTX 3090 with the renderer's cache volume warm. Wall clock for the
three script runs, `uv` start-up included, was 11.6 s, 7.7 s and 105.0 s. The first boot after a cold cache is
slower; most of the renderer's time is opening the USD stage, not connecting.

## What you need

- Linux x86-64, an NVIDIA GPU and Docker with the NVIDIA runtime. The block with Kit held about 24 GB resident in the
  measured session; give the machine 32 GB.
- The repository with its Node dependencies (the core is Node), `uv` on `PATH`, and Python 3.8 or newer.
- The USD export: `out/usd/scene.usda` and the prototype tables under `out/usd/vehicles/` and `out/usd/walkers/`.
  [Export the city to USD](/how-to/export-usd) builds them.
- The container image `valdrada-omniverse:4.5.0`. [Install and start the simulator](/how-to/install-and-start) covers
  the toolchain and the image.

Only one Kit process at a time; the first tutorial checks for stray containers before it starts its own.

## How the three fit together

[Your first frame](/tutorials/first-frame) is the only one that starts processes: one command,
`tools/usd/omniverse/run_omniverse.py`, starts the core and the Kit container (three processes with your script, one port,
2000). It ends with both still running. [See labels and depth](/tutorials/labels-and-depth) and
[Drive a taxi and record data](/tutorials/drive-and-record) assume that session and add only a script; the last
tutorial stops them with `tools/usd/omniverse/run_omniverse.py --stop`. If you stop early, that is the one command to run.

Every frame comes from the same Python API, whether the renderer behind it is Omniverse or another client that speaks
the [render protocol](/reference/render-protocol). [Render a frame in Omniverse](/tutorials/omniverse-frame) is a
standalone variant: it starts and stops its own session, and its one script writes an rgb and a semantic PNG of the
same frame. The three tutorials above use the startup as a given and spend their time on the API.
