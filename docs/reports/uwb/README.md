# UWB radar (Sionna RT): P0–P2 run, 2026-12-22

Setup: core `python core/serve.py --port 2017` on the host; radio renderer = compose service `radio`
(`valdrada-radio:sionna-2.2.1`, `RADIO_GPU=1` = RTX 3090, driver 555.42.06); script `PythonAPI/examples/radar_vitals.py`,
600 ticks at 20 Hz (30 s), one still patient in the default test room, `sensor.radar.uwb` defaults (7.9872 GHz,
499.2 MHz, 1 TX / 1x2 RX, 64 taps). No noise model: the channel is noiseless.

## End to end (core + radio renderer + `spatialtwin.radar.vitals`)

| case | breath / heart Hz | radar–chest | rr true / est (1/min) | hr true / est (1/min) | tick mean / p95 ms | Sionna solve mean ms | first tick ms |
|---|---|---|---|---|---|---|---|
| a | 0.25 / 1.2 | 2.0 m | 15.00 / 15.00 | 72.00 / 72.00 | 211.1 / 292.6 | 58.5 | 4473 (fresh container) |
| b | 0.20 / 1.05 | 1.2 m | 12.00 / 12.00 | 63.00 / 63.00 | 197.4 / 258.8 | 56.7 | 520 |
| c | 0.33 / 1.5 | 2.8 m | 19.80 / 19.80 | 90.00 / 90.00 | 202.7 / 256.5 | 60.7 | 486 |
| d | 0.30 / 1.1 | 1.5 m | 18.00 / 18.00 | 66.00 / 66.00 | 193.8 / 244.2 | 55.4 | 469 |

| measure | value |
|---|---|
| core tick, no sensors, radio renderer attached (100 ticks) | mean 108.9 ms, p95 179.3 ms |
| radio renderer GPU memory (`nvidia-smi --query-compute-apps`) | 1568–1572 MiB |
| no renderer serves `cir` | `sensor.listen` → `needs_renderer` |

## P0 spike (`renderer/experiments/uwb_p0_spike.py`, Sionna alone, RTX 3090)

| breath / heart Hz | distance | rr true / est | hr true / est | ms/step mean / p50 / p95 | peak GPU MiB |
|---|---|---|---|---|---|
| 0.25 / 1.2 | 2.0 m | 15 / 15.00 | 72 / 72.00 | 58.8 / 56.9 / 73.2 | 1568 |
| 0.25 / 1.2 | 1.0 m | 15 / 15.01 | 72 / 72.00 | 66.8 / 57.5 / 108.9 | 1568 |
| 0.25 / 1.2 | 3.0 m | 15 / 15.01 | 72 / 72.00 | 54.9 / 53.9 / 64.8 | 1568 |
| 0.30 / 1.5 | 2.0 m | 18 / 18.02 | 90 / 90.01 | 51.6 / 49.8 / 61.2 | 1568 |
| 0.20 / 1.0 | 1.5 m | 12 / 12.01 | 60 / 59.99 | 58.0 / 55.1 / 74.7 | 1568 |
| 0.40 / 1.7 | 2.5 m | 24 / 23.99 | 102 / 101.99 | 51.8 / 51.0 / 61.5 | 1568 |

## Figures

| figure | files |
|---|---|
| range × slow-time magnitude, chest tap marked | [a](case_a_range_time.png), [b](case_b_range_time.png), [c](case_c_range_time.png), [d](case_d_range_time.png) |
| chest displacement from the unwrapped phase over 30 s, true motion overlaid | [a](case_a_displacement.png), [b](case_b_displacement.png), [c](case_c_displacement.png), [d](case_d_displacement.png) |
| spectrum, estimated and true breathing and heart peaks, per case | [spectrum.png](spectrum.png) |
| terminal output of the end-to-end runs | [e2e_terminal.png](e2e_terminal.png) |

![case a range-time](case_a_range_time.png)
![case a displacement](case_a_displacement.png)
![spectrum](spectrum.png)
![terminal](e2e_terminal.png)

## Ray and radio-map renders (`python -m radio.visualize`, 2026-12-22)

In the `valdrada-radio:sionna-2.2.1` container, on the CPU (Mitsuba `llvm_ad_mono_polarized` for paths and map,
`llvm_ad_rgb` for the image): on NVIDIA driver 555.42.06 the CUDA visual render aborts the process (exit 134, OptiX rejects
the PTX `copysign` instruction), which is why an earlier scratch render wrote no PNG. 1600 × 1000 scene, 128 spp,
7.9872 GHz, line of sight + up to 3 specular reflections.

| figure | scene | paths | scene load s | paths s | radio map s | render s | total s |
|---|---|---|---|---|---|---|---|
| [room.png](viz/room.png) | UWB test room, radar case a, map at chest height (−65..−50 dB) | 110 | 0.10 | 6.57 | 7.95 | 37.60 | 52.22 |
| [room_capture_000200.png](viz/room_capture_000200.png) | same room from a capture saved by the running radio renderer (`--save-captures`, frame 200) | 110 | 0.10 | 7.22 | 9.27 | 43.53 | 60.12 |
| [munich.png](viz/munich.png) | Sionna `munich`, TX 1 m above a 26 m roof, RX in the square (−120..−60 dB) | 11 | 1.14 | 2.22 | 4.27 | 45.60 | 53.23 |
| [nyc_tile.png](viz/nyc_tile.png) | NYC tile `2_-6` (W 120th St & Amsterdam Ave), 108,328 triangles, `tile_to_mitsuba.py` export (1.4 s) | 26 | 0.15 | 2.48 | 6.74 | 47.92 | 57.30 |

The two room figures were re-rendered on 2026-12-23 with a corrected title (`max_depth` counts interactions, the chest
being one). Same paths and map; the re-renders took 164.6 s and 146.5 s in total while another container job ran on the
same CPU; the times in the table are from the first, unloaded run.

![room](viz/room.png)
![munich](viz/munich.png)
![nyc tile](viz/nyc_tile.png)
