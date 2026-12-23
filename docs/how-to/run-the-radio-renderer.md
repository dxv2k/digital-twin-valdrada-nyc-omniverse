---
title: How to run the radio renderer
kind: how-to
---

# How to run the radio renderer

Goal: run the core with the Sionna RT radio renderer, capture a simulated UWB radar on a patient, and compare the
estimated breathing and heart rates with the truth. Names, fields and formats are in [UWB radar](/reference/uwb-radar).

```mermaid
flowchart LR
  S["radar_vitals.py"] -- "API, TCP 2000" --> C["core"]
  C -- "render.capture" --> R["radio renderer<br/>Sionna RT"]
  R -- "render.result: cir" --> C
  C -- "sensor event: cir_c64 + truth" --> S
```

## Prerequisites

- A checkout of this repository, with the `spatialtwin` package installed.
- The compiled city and the building records in `data/`: `./fetch core` and `./fetch buildings`. The core does not
  start without them.
- An NVIDIA GPU.
- For Docker: Docker Compose and the NVIDIA Container Toolkit.
- For the host: the core's dependencies (`core/requirements.txt`) and `pip install sionna-rt==2.2.1`.

## 1. Start the core and the renderer

Use one of the two.

**Docker.** The `radio` service runs the image `valdrada-radio:sionna-2.2.1`.

```bash
docker compose --profile radio up -d core radio
docker compose --profile radio logs -f radio
```

**Host.** Start the core in one terminal:

```bash
python core/serve.py --port 2000 --host 127.0.0.1 --idle-fps 0
```

Start the renderer in a second one:

```bash
cd renderer
python -m radio --host 127.0.0.1 --port 2000
```

The renderer is attached once it has printed:

```text
radio: 127.0.0.1:2000, outputs cir, room origin (0.0, 0.0, 0.0); Ctrl-C stops
```

Optional: to pick a GPU, give its `nvidia-smi` index to the start command.

| Run | Command |
|---|---|
| Docker | `RADIO_GPU=<index> docker compose --profile radio up -d core radio` |
| Host, renderer terminal | `CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=<index> python -m radio --host 127.0.0.1 --port 2000` |

Without `CUDA_DEVICE_ORDER=PCI_BUS_ID`, CUDA numbers the devices fastest first, not in the `nvidia-smi` order.

## 2. Estimate the vital signs

From the repository root:

```bash
python PythonAPI/examples/radar_vitals.py --breath-hz 0.25 --heart-hz 1.2 --distance 2.0 --save _out/uwb/case.npz
```

`--distance` is the radar-to-chest distance in metres. `--save` writes the frames and the truth for the plots.

## 3. Plot the signal

```bash
python PythonAPI/examples/radar_plots.py _out/uwb/case.npz --out _out/uwb
```

It takes one or more `.npz` files and writes to `_out/uwb`:

| File | Content |
|---|---|
| `case_range_time.png` | Magnitude over range and time, the chest tap marked; one file per run |
| `case_displacement.png` | Chest motion from the phase of that tap over the true motion; one file per run |
| `spectrum.png` | Estimated and true rates on the spectrum, one panel per run |

## 4. Check that it worked

`radar_vitals.py` prints the estimated rates beside the truth. With the flags above, the truth is:

| Rate | Truth | Accuracy target (30 s at 20 Hz) |
|---|---|---|
| Breathing | 15 per minute | within 1 per minute |
| Heart | 72 per minute | within 5 per minute |

| Symptom | Cause |
|---|---|
| `needs_renderer` | no renderer serving `cir` is attached: check the renderer's log and port |
| `renderer_timeout` | the renderer did not answer a capture: check the renderer's log |

## 5. Stop

Docker:

```bash
docker compose --profile radio down
```

Host: press Ctrl-C in the renderer's terminal, then in the core's.
