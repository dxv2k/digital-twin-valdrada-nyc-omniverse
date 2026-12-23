---
title: Your first radar reading
kind: tutorial
---

# Your first radar reading

You start the core and the radio renderer, run a script that puts a breathing patient in front of a simulated UWB
(ultra-wideband) radar and reads the breathing and heart rates from the radar signal, and draw the radio paths in the
room.

```mermaid
flowchart LR
  S["radar_vitals.py on the host<br/>import spatialtwin"] -->|"API, 127.0.0.1:2000"| C
  subgraph DC["docker compose --profile radio (host network)"]
    C["core<br/>moves the chest, draws nothing"]
    R["radio<br/>Sionna RT on the NVIDIA GPU"]
  end
  C -->|"capture"| R
  R -->|"channel impulse response"| C
  V["radio.visualize<br/>one-off container, CPU"] --> P["_out/viz/room.png"]
```

## Prerequisites

| You need | Note |
|---|---|
| Linux, an NVIDIA GPU, Docker with the Compose plugin and the NVIDIA Container Toolkit | |
| [`uv`](https://docs.astral.sh/uv/) | runs the script on the host |
| A checkout of this repository with the compiled city in `data/` | `./fetch core` and `./fetch buildings`, see the README's quick start |
| TCP port 2000 free on `127.0.0.1` | the core listens there |
| The two images | `docker compose up` builds a missing one. `valdrada-core:py312` took about 15 s with `python:3.12-slim` already pulled; the build time of `valdrada-radio:sionna-2.2.1` (900 MB) is unmeasured |

The times on this page were measured on an RTX 3090 and a 12-thread CPU. The CPU was busy with other work (load average
above 40) while the script and the drawing ran.

## 1. Choose the GPU

From the top of the checkout:

```bash
cd /path/to/valdrada
export REPO="$PWD"
nvidia-smi --query-gpu=index,name --format=csv
```

```text
index, name
0, NVIDIA GeForce RTX 2070
1, NVIDIA GeForce RTX 3090
```

Set `RADIO_GPU` to the index of the GPU that the radio renderer should use. With one GPU it is `0`.

```bash
export RADIO_GPU=1
```

## 2. Start the core and the radio renderer

```bash
docker compose --profile radio up -d core radio
```

About 40 s. The radio renderer starts after the core has loaded the city.

```text
 Container valdrada-core-1  Creating
 Container valdrada-core-1  Created
 Container valdrada-radio-1  Creating
 Container valdrada-radio-1  Created
 Container valdrada-core-1  Starting
 Container valdrada-core-1  Started
 Container valdrada-core-1  Waiting
 Container valdrada-core-1  Healthy
 Container valdrada-radio-1  Starting
 Container valdrada-radio-1  Started
```

```bash
docker compose --profile radio logs radio
```

The last line says that the renderer is attached. If it is not there yet, run the command again.

```text
radio-1  | radio: 127.0.0.1:2000, outputs cir, room origin (0.0, 0.0, 0.0); Ctrl-C stops
radio-1  | link: connected to the core at 127.0.0.1:2000
radio-1  | renderer: render.hello -> 127.0.0.1:2000 (cir; tier high)
radio-1  | renderer: attached to the core: valdrada.render/0, API 0.1.0, 37 classes, 23 vehicle kinds, 86 walker variants
```

## 3. Read the breathing and heart rates

```bash
uv run --with-editable "$REPO/PythonAPI" --with numpy python "$REPO/PythonAPI/examples/radar_vitals.py"
```

About 3 minutes. The table comes at the end; nothing is printed while the 600 ticks run.

```text
   Building spatialtwin @ file:///path/to/valdrada/PythonAPI
      Built spatialtwin @ file:///path/to/valdrada/PythonAPI
Installed 2 packages in 78ms
waiting for sionna to attach to 127.0.0.1:2000 (0 s of 300 s)
sionna radio 0.1.0 sionna-rt 2.2.1 at 127.0.0.1:2000: serves cir, up to 3840x2160

case    | rr true |  rr est | rr err | hr true |  hr est | hr err | tick mean ms | tick p95 ms | solve mean ms
--------|---------|---------|--------|---------|---------|--------|--------------|-------------|--------------
2 m     |   15.00 |   15.00 |  +0.00 |   72.00 |   72.00 |  +0.00 |        271.3 |       381.6 |          84.1
rates per minute; 600 frames at 20 Hz; first tick 5626 ms, not in the statistics
```

Your reading is **15 breaths per minute** (`rr est`) and **72 heartbeats per minute** (`hr est`). The `true` columns
are what the patient was set to. The three millisecond columns depend on your machine.

```mermaid
flowchart LR
  A["spawn static.patient<br/>chest 0.8 m high<br/>breathes 0.25 Hz, heart 1.2 Hz"] --> B["spawn sensor.radar.uwb<br/>2 m from the chest"]
  B --> C["world.tick() 600 times<br/>30 s of simulated time"]
  C --> D["vitals(frames)<br/>chest motion from the echo's phase"]
  D --> E["rates per minute:<br/>0.25 × 60 = 15<br/>1.2 × 60 = 72"]
```

## 4. Draw the radio paths

```bash
mkdir -p _out/viz
docker run --rm -v "$PWD:/workspace/valdrada:ro" -v "$PWD/_out/viz:/out" -w /workspace/valdrada/renderer \
  valdrada-radio:sionna-2.2.1 python -m radio.visualize room --out /out/room.png
```

It draws on the CPU and took 2 min 18 s here.

```text
scene load     0.20 s  test room
paths         11.81 s  110 paths
radio map     27.63 s  100 x 80 cells of 0.05 m, 7964 reached, path gain -59.2 / -56.5 / -53.5 dB (5 / 50 / 95 %)
render        94.62 s  1600 x 1000, 128 spp
total        134.25 s  llvm_ad_mono_polarized
/out/room.png
```

Open `_out/viz/room.png`:

![The test room seen from above without its ceiling: white radio paths run from the blue radar point to the walls, the floor and the green chest target; the floor plane is coloured by path gain](/img/tutorials/first-radar-reading/room.png)

| In the picture | Is |
|---|---|
| Blue dot | the radar, where the script of step 3 put it |
| Green box | the patient's chest |
| White lines (grey below the coloured plane) | the 110 radio paths: to the chest and back, and the echoes of the room |
| Colours, scale on the right | path gain in dB on a plane at chest height |

The file belongs to `root`, because the container wrote it.

## 5. Stop

```bash
docker compose --profile radio down
```

About 4 s.

```text
 Container valdrada-radio-1  Stopping
 Container valdrada-radio-1  Stopped
 Container valdrada-radio-1  Removing
 Container valdrada-radio-1  Removed
 Container valdrada-core-1  Stopping
 Container valdrada-core-1  Stopped
 Container valdrada-core-1  Removing
 Container valdrada-core-1  Removed
```

## Next

| To | Read |
|---|---|
| Change the distance or the rates, save the frames and plot them | [How to run the radio renderer](/how-to/run-the-radio-renderer) |
| Draw a saved capture, Munich or a New York City tile | [How to render rays and radio maps](/how-to/render-rays-and-radio-maps) |
| Understand how a radar sees breathing | [How the UWB radar works](/explanation/uwb-radar) |
| Look up attributes and formats | [UWB radar reference](/reference/uwb-radar) |
