---
title: Tutorials
kind: tutorial
---

# Tutorials

Three tutorials take you from a checkout with nothing running to 20 recorded rgb and 20 semantic frames of a taxi
driving through Manhattan. The first starts the core and the Omniverse renderer with `renderer/run_omniverse.py`;
the other two add one Python script each to that running session. Every script imports only `spatialtwin`.

```mermaid
flowchart LR
  A["1. first-frame<br/>run_omniverse.py starts core + Kit<br/>rgb.png, semantic.png"]
  B["2. labels-and-depth<br/>rgb, semantic, depth from one capture<br/>4 PNGs, pixel counts"]
  C["3. drive-and-record<br/>autopilot taxi, chase cameras<br/>20 + 20 frames, then --stop"]
  A --> B --> C
```

| Tutorial | You produce | Wall time (RTX 3090, warm cache) |
|---|---|---|
| [Your first Omniverse frame](/tutorials/first-frame) | core and renderer running; a 1280 × 720 rgb PNG and a semantic PNG of W 120th St & Amsterdam Ave | launcher `READY in 9:31`, which includes the 9 s core start; script 11 s; the renderer's first capture adds 1 to 3 min once |
| [See labels and depth in Omniverse](/tutorials/labels-and-depth) | semantic, 16-bit depth and colour-mapped depth PNGs of one capture; road and building pixel counts | 8 s |
| [Drive a taxi and record data in Omniverse](/tutorials/drive-and-record) | an autopilot taxi followed by two cameras; 20 rgb and 20 semantic frames; everything stopped | 105 s |

The times are from one session. Script times include `uv` start-up (11.6 s, 7.7 s and 105.0 s). A cold shader cache makes
the first start slower; most of the launcher's time is Kit opening the USD stage.

## Prerequisites

| Need | Detail |
|---|---|
| Machine | Linux x86-64, NVIDIA GPU, Docker with the NVIDIA runtime, 32 GB of RAM (Kit held about 24 GB) |
| Software | Node 20 or newer (the core), `uv`, Python 3.8 or newer |
| USD export | `out/usd/scene.usda`, `out/usd/vehicles/`, `out/usd/walkers/` (about 15 minutes, once) |
| Renderer image | `valdrada-omniverse:4.5.0` (about 13 minutes to build, once) |

The export and the image are built by step 0 of
[Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer#_0-one-time-setup). Only one Kit runs at a
time; the launcher refuses to start while another one runs.

## Order

Do them in order. Only the first tutorial starts processes: `run_omniverse.py` starts the core and the Kit container,
which then listen on port 2000 until `renderer/run_omniverse.py --stop`, the last step of the third tutorial.
If you stop partway, run `--stop` to clean up.

## Radar

A fourth tutorial stands alone: it needs no Kit, no USD export and none of the three above. It uses port 2000 too, so
run it when the Omniverse tutorials are stopped.

```mermaid
flowchart LR
  U["docker compose --profile radio up -d core radio"] --> V["radar_vitals.py<br/>600 ticks, breathing and heart rate"]
  V --> W["radio.visualize room<br/>room.png"]
  W --> X["docker compose --profile radio down"]
```

| Tutorial | You produce | Wall time (RTX 3090, CPU under load) |
|---|---|---|
| [Your first radar reading](/tutorials/first-radar-reading) | 15 breaths and 72 heartbeats per minute read from a simulated UWB radar; a picture of the radio paths in the test room | start about 40 s; script 2 min 53 s; picture 2 min 18 s |
