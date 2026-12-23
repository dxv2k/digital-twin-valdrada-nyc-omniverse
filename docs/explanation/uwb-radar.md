---
title: How the UWB radar works
kind: explanation
---

# How the UWB radar works

A simulated radar measures the echoes of a room 20 times per simulated second. A chest in the room moves by a few millimetres, and the phase of its echo gives the breathing and heart rates.

```mermaid
flowchart TB
  subgraph sim ["Every tick: core and radio renderer"]
    direction LR
    A["1. Radar<br/>and room"] --> B["2. Chest<br/>moves"]
    B --> C["3. Sionna RT<br/>traces paths"]
    C --> D["4. Paths become<br/>64 taps"]
  end
  subgraph script ["After the recording: Python script"]
    direction LR
    E["5. Pick the<br/>chest tap"] --> F["6. Phase<br/>to mm"]
    F --> G["7. Spectrum<br/>to rates"]
  end
  sim -- "one frame per tick" --> script
```

| Steps | Run in | Code |
|---|---|---|
| 1 to 4, once per tick | core and radio renderer | `sim/api/bridge.py`, `core/api/render.py`, `renderer/radio/channel.py` |
| 5 to 7, once per recording | your Python script | `PythonAPI/spatialtwin/radar.py` |

The figures are from case a in `docs/reports/uwb/README.md`: radar 2.0 m from the chest, breathing 0.25 Hz, heartbeat 1.2 Hz, 600 ticks (30 s).

## 1. The radar and the room

```mermaid
flowchart LR
  subgraph radar ["Radar: TX and RX at one point"]
    TX["TX array<br/>1 x 1"]
    RX["RX array<br/>1 x 2, half a wavelength apart"]
  end
  subgraph room ["Concrete room, 5 x 4 x 2.8 m"]
    W["Walls, floor, ceiling"]
    B["Metal bed plate<br/>2.0 x 0.9 m, top at 0.6 m"]
    P["Chest point<br/>0.8 m above the floor"]
  end
  TX -- "7.9872 GHz, 499.2 MHz wide" --> W
  TX --> B
  TX --> P
  W -- "constant echo" --> RX
  B --> RX
  P -- "moving phase" --> RX
```

| Setting | Default | What it fixes | Set in |
|---|---|---|---|
| Centre frequency | 7.9872 GHz | wavelength 37.53 mm, so millimetres of motion are visible in the phase | `bridge.py` |
| Bandwidth | 499.2 MHz | one tap is 2.003 ns, or 0.300 m of range | `bridge.py` |
| Taps | 64 | ranges 0 to 18.92 m | `bridge.py` |
| Antennas | 1 TX, 1 × 2 RX | two impulse responses per tick | `bridge.py` |
| Element spacing | 0.5 wavelength | 18.77 mm between the two RX elements | `bridge.py` |
| Pattern, polarisation | `iso`, vertical | the same gain in every direction | `bridge.py`, `channel.py` |
| Tick | 0.05 s | 20 frames per simulated second (`sensor_tick` 0 means every tick) | `bridge.py` |
| Wall, floor and ceiling material | ITU concrete, 0.2 m | strength of the room's echoes | `channel.py` |

The radar is wherever the script spawns it. `radar_vitals.py` hangs it in the room, not on a wall: at most 2.5 m above the floor, 0.3 m below the ceiling, pointing at the chest. At 2.0 m from the chest this puts it 58.2° above the horizontal.

## 2. The chest moves

```mermaid
flowchart LR
  T["Capture timestamp t"] --> D["Displacement d<br/>breathing sine + heartbeat sine"]
  D --> M["Move the chest point<br/>by d along the chest normal"]
  R["Patient rotation"] --> N["Chest normal<br/>the patient's local +z"]
  N --> M
  L["Patient location"] --> M
```

```text
d(t)     = breath_mm · sin(2π · breath_hz · t) + heart_mm · sin(2π · heart_hz · t)      in mm
chest(t) = location + d(t) / 1000 · normal                                             in m
```

| `static.patient` attribute | Default | Per minute |
|---|---|---|
| `breath_hz` | 0.25 Hz | 15 breaths |
| `breath_mm` | 4.0 mm amplitude | |
| `heart_hz` | 1.2 Hz | 72 beats |
| `heart_mm` | 0.3 mm amplitude | |
| `rcs` | 0.1 m² | |

With rotation zero the patient lies on their back and the normal points up. A positive `d` lifts the chest.

![Chest displacement over 30 s in case a: the curve from the radar phase lies on the true motion](/reports/uwb/case_a_displacement.png)

*Grey: the true motion along the line from radar to chest. Blue: the same motion recovered in step 6. The 4.0 mm breathing amplitude shows as about 3.4 mm because the radar looks down at 58.2° and sees 85 % of a vertical movement.*

## 3. Sionna RT traces the paths

```mermaid
sequenceDiagram
  participant S as Python script
  participant C as core
  participant R as radio renderer
  R->>C: render.hello, outputs cir
  S->>C: spawn static.patient and sensor.radar.uwb, listen
  loop every tick
    S->>C: world.tick
    C->>C: advance the simulation by 0.05 s
    C->>R: render.state, patient record if new or changed
    C->>R: render.capture, radar pose, radar block, timestamp
    R->>R: move the chest to d(timestamp)
    R->>R: trace room paths and chest paths
    R->>R: turn the paths into taps
    R->>C: render.result, cir block and one complex64 blob
    C->>S: sensor event cir_c64 with truth
    C->>S: tick answer
  end
```

The patient record holds the rates and amplitudes, not the moving position. The renderer computes the chest position from the timestamp of each capture.

![The test room without its ceiling: the radar near the top, the chest target over the bed, and the paths between them, the walls, the floor and the bed](/reports/uwb/viz/room.png)

*110 paths for the pose of case a. White lines are paths, blue is the radar, green is the chest target. The colours on the plane are the path gain at chest height. A room path has up to 3 reflections; a chest path has the chest and at most 2 reflections, as in the table below.*

Each tick runs two solvers and joins their paths:

| | Room paths | Chest paths |
|---|---|---|
| Sionna solver | `PathSolver` | `RCSSolver` |
| Route | radar, surfaces, radar | radar, chest, radar, each way direct or over surfaces |
| Limit with `max_depth` 3 | 3 reflections | 3 interactions: the chest and at most 2 reflections |
| Direct path | off: TX and RX share a point, so its length is zero | on |
| Reflection | specular | specular |
| Refraction, diffuse reflection, diffraction | off | off |
| Rays | 100,000 from the radar | 100,000 from the chest point |
| Seed | 42 | 42 |

The chest is a `ConstantRCSSensingTarget`: one scattering point with the radar cross section `rcs`, the same from every direction. Sionna surrounds the point with a 0.3 m cube that absorbs room paths that hit it. The cube does not block the chest's own echo.

## 4. Paths become taps

```mermaid
flowchart TB
  P["Path i: amplitude a, delay tau"] --> R["Rotate by the carrier phase<br/>-2 pi fc tau"]
  R --> S["Spread over the taps<br/>sinc(l - bw tau)"]
  S --> A["Add all paths"]
  A --> H["h, complex64<br/>rx_ant x tx_ant x taps<br/>2 x 1 x 64"]
```

```text
h[l]     = Σ over paths i:  a_i · exp(-j · 2π · fc · tau_i) · sinc(l − bw · tau_i)
range[l] = c · (tau0 + l / bw) / 2
```

Delays are absolute, so `tau0` is 0 and tap 0 is at the radar. The division by 2 is for the way there and back. `RadarCIR.range_bins()` returns `range[l]`:

| Tap `l` | 0 | 1 | 2 | 6 | 7 | 8 | 63 |
|---|---|---|---|---|---|---|---|
| Range, m | 0 | 0.300 | 0.601 | 1.802 | 2.102 | 2.402 | 18.917 |

![Channel magnitude over range and time in case a: constant bands from the room, and bands around 2 m that vary with the breathing](/reports/uwb/case_a_range_time.png)

*Each row is one tap. The brightest band, tap 1, is constant: the ceiling is 0.3 m above the radar. The taps around 2 m change with a 4 s period, the breathing.*

A chest 2.0 m away falls at 6.66 taps, between tap 6 and tap 7, and the sinc spreads its echo over both and their neighbours. One millimetre of chest motion shifts the echo by 0.003 taps but turns its phase by 0.335 rad. The tap tells where the chest is; the phase tells how it moves.

## 5. Picking the chest tap

```mermaid
flowchart TB
  X["All frames, T x rx x tx x 64"] --> M["Subtract each tap's mean over time"]
  M --> V["Mean squared magnitude = variance over time"]
  V --> S["Sum over the antenna pairs"]
  S --> N["Keep 0.3 m to 6.0 m, taps 1 to 19"]
  N --> K["Largest value = chest tap"]
```

Subtracting the mean removes everything that stands still, so the ceiling echo loses although it is the strongest. In case a the winner is tap 7 at 2.10 m; the true range is 2.00 m. The reported range is always one of the 0.300 m steps.

## 6. Phase to millimetres

```mermaid
flowchart TB
  Z["Chest tap over time, one series per antenna pair"] --> C["Fit a circle, its centre is the static echo"]
  C --> A["Angle around the centre"]
  A --> U["Unwrap: remove 2 pi jumps"]
  U --> E["Remove each mean, average the antenna pairs"]
  E --> D["Multiply by wavelength / 4 pi"]
  D --> L["Subtract the straight-line trend"]
```

The chest tap holds the moving echo plus static echoes that share the tap. In the complex plane the moving echo runs along an arc of a circle, and the static part shifts the circle's centre away from zero. The angle must be measured around that centre.

```text
d = λ · Δφ / (4π)        λ = c / fc = 37.53 mm
```

| Phase change | Chest motion towards the radar |
|---|---|
| 1 rad | 2.99 mm |
| 2π, a full turn | 18.77 mm, half a wavelength |
| π, the most `unwrap` can follow between two frames | 9.38 mm |

The factor is 4π and not 2π because moving the chest by `d` changes the path by `2d`. The result is the motion along the line from radar to chest, positive towards the radar. A chest that moves at a right angle to that line changes the phase almost not at all.

## 7. Spectrum to rates

```mermaid
flowchart TB
  D["Displacement in mm"] --> W["Hann window,<br/>zero-pad, FFT"]
  W --> B["Highest peak<br/>0.1 to 0.7 Hz"]
  B --> RR["rr_bpm = 60 x peak"]
  B --> F["Fit breathing sine and its<br/>2nd and 3rd harmonic"]
  D --> F
  F --> S["Subtract the fit"]
  S --> W2["Hann window,<br/>zero-pad, FFT"]
  W2 --> H["Highest peak<br/>0.8 to 3.0 Hz"]
  H --> HR["hr_bpm = 60 x peak"]
```

![Displacement spectra of the four runs, with the true and estimated breathing and heart rates marked](/reports/uwb/spectrum.png)

*The spectra before the breathing fit is subtracted. In case a the heart peak is about 13 times lower than the breathing peak: 0.3 mm against 4.0 mm.*

| Quantity | Value for 600 frames at 20 Hz | Follows from |
|---|---|---|
| Breathing band | 6 to 42 per minute | 0.1 to 0.7 Hz |
| Heart band | 48 to 180 per minute | 0.8 to 3.0 Hz |
| Frequency resolution | 0.033 Hz = 2 per minute | 1 / 30 s |
| Width of a peak at its base | 0.133 Hz = 8 per minute | Hann window, 4 / 30 s |
| FFT length | 16,384 points | next power of two from 16 × 600 |
| Spacing of the FFT points | 0.0012 Hz = 0.073 per minute | 20 Hz / 16,384 |
| Shortest recording accepted | 200 frames = 10 s | one period of 0.1 Hz |

Zero-padding places more points on each peak; it does not separate two peaks that are closer than the resolution. A parabola through the top three points then gives the frequency between points.

A heart rate at exactly 2 or 3 times the breathing rate is subtracted together with the harmonics and cannot be measured.

| Case | Radar to chest | Breathing true / estimated | Heart true / estimated |
|---|---|---|---|
| a | 2.0 m | 15.00 / 15.00 | 72.00 / 72.00 |
| b | 1.2 m | 12.00 / 12.00 | 63.00 / 63.00 |
| c | 2.8 m | 19.80 / 19.80 | 90.00 / 90.00 |
| d | 1.5 m | 18.00 / 18.00 | 66.00 / 66.00 |

*Per minute, from `docs/reports/uwb/README.md`. The channel has no noise.*

## What the simulation leaves out

| Not modelled | What happens instead | Consequence |
|---|---|---|
| Noise, clock drift, receiver hardware | the channel is noiseless | the estimates above are a best case; accuracy with noise is unmeasured |
| A body | the chest is one point inside a 0.3 m absorbing cube | no echo from arms, belly or head, and no body part shadows the chest |
| Real breathing and pulse shapes | two sines of constant rate and amplitude | no pauses, no irregular heartbeat |
| Movement of the patient | the location changes only when the script changes it | rates while the patient turns or shifts are unmeasured |
| Several people | every `static.patient` gives an echo, but `analyze()` picks one tap and `truth` names the nearest patient | one pair of rates per recording; runs with two patients are unmeasured |
| The city or another room | the renderer always traces the built-in test room | `--origin` moves the room; streets and buildings give no echo |

| Speed at 20 Hz | Measured | Real-time budget |
|---|---|---|
| Whole tick, mean of cases a to d | 193.8 to 211.1 ms | 50 ms |
| Whole tick, 95th percentile | 244.2 to 292.6 ms | 50 ms |
| Path tracing part, mean | 55.4 to 60.7 ms | |
| Core tick with no sensor, radio renderer attached, mean | 108.9 ms | 50 ms |

A tick takes about 4 times real time, and path tracing is less than a third of it. The rates are still correct, because `t` is simulation time and not the wall clock ([Ticks and time](/explanation/tick-and-time)).

The pictures of rays and radio maps, such as the room above, are drawn on the CPU. On NVIDIA driver 555.42.06 the CUDA render aborts because OptiX rejects the `copysign` instruction. The radar captures do run on the GPU: `channel.py` replaces the one Mitsuba function that uses `copysign` there.

## Why the radio renderer is a separate program

```mermaid
flowchart LR
  S["Python script"] <-- "API" --> C["core<br/>routes each group by its outputs"]
  C <-- "camera groups<br/>rgb, depth, semantic, instance, labels" --> O["Omniverse renderer<br/>Kit container"]
  C <-- "radar groups<br/>cir" --> R["radio renderer<br/>Sionna RT container"]
```

| Choice | How it works | What it gives |
|---|---|---|
| Own process and container | image `valdrada-radio:sionna-2.2.1` is Python 3.12 with `sionna-rt` 2.2.1 and numpy; Kit is in `valdrada-omniverse:4.5.0` | Sionna, Dr.Jit and Mitsuba never share a Python environment with Kit, and a crash such as the `copysign` abort ends only the radio renderer |
| Started on request | compose profile `radio` | a camera-only run does not load it; it holds 1568 to 1572 MiB of GPU memory when it runs |
| Same protocol as the Omniverse renderer | both speak `valdrada.render/0`; the radio renderer announces `outputs: ["cir"]` in `render.hello` | the core has one capture path and imports no radio library |
| Routing by outputs | the core sends each group to the attached renderer that serves most of its outputs | both renderers can be attached to one core |
| Radar and camera never share a capture | the sensor family is part of the group key; radars share one only with the same mount and the same radar settings | no capture asks one renderer for both images and `cir` |
| No substitute data | without a renderer for `cir` the script gets `needs_renderer` | a missing renderer cannot be mistaken for an empty room |

The core waits for each capture before it sends the next, so in a tick with a camera and a radar the two render times add up. The tick time with both renderers attached is unmeasured.

## Related

- [UWB radar](/reference/uwb-radar): every attribute, message field and return value.
- [How to run the radio renderer](/how-to/run-the-radio-renderer).
- [How to render rays and radio maps](/how-to/render-rays-and-radio-maps).
- [Rendering clients and the alternatives](/explanation/rendering-clients): how the core and its renderers divide the work.
