---
title: UWB radar
kind: reference
---

# UWB radar

`sensor.radar.uwb` captures channel impulse responses with the Sionna RT radio renderer (`renderer/radio`);
`static.patient` is a chest that moves with breathing and heartbeat. To run them, see
[How to run the radio renderer](/how-to/run-the-radio-renderer).

## `sensor.radar.uwb`

Tags `sensor`, `radar`. Outputs `cir`.

| Attribute | Default | Meaning |
|---|---|---|
| `frequency` | `7.9872e9` | Carrier, Hz (802.15.4z channel 9) |
| `bandwidth` | `499.2e6` | Hz; tap spacing is `1/bandwidth` |
| `tx_rows`, `tx_cols` | `1`, `1` | TX planar array; each clamped to 1–8 |
| `rx_rows`, `rx_cols` | `1`, `2` | RX planar array; each clamped to 1–8 |
| `spacing` | `0.5` | Element spacing, wavelengths |
| `pattern` | `"iso"` | `iso`, `dipole`, `hw_dipole` or `tr38901` |
| `taps` | `64` | Taps returned, `l = 0..taps-1`; clamped to 1–512 |
| `max_depth` | `3` | Reflections per path; clamped to 0–8 |
| `sensor_tick` | `0.0` | Seconds between frames; 0 means every tick |
| `role_name` | `""` | Actor role name |

The radar is monostatic: the TX and RX arrays are both at the sensor's transform. The boresight is the sensor's +x.

## `static.patient`

Tags `static`, `patient`; actor kind `static`. Not a physical body: the transform is stored as given, with no ground
snap.

| Attribute | Default | Meaning |
|---|---|---|
| `breath_hz` | `0.25` | Breathing frequency, Hz |
| `breath_mm` | `4.0` | Breathing chest displacement amplitude, mm |
| `heart_hz` | `1.2` | Heartbeat frequency, Hz |
| `heart_mm` | `0.3` | Heartbeat chest displacement amplitude, mm |
| `rcs` | `0.1` | Chest radar cross section, m² |

## Chest motion and frames

`d(t) = 1e-3 * (breath_mm * sin(2π * breath_hz * t) + heart_mm * sin(2π * heart_hz * t))`

`chest(t) = location + d(t) * normal`

| Term | Value |
|---|---|
| `d` | Displacement, metres |
| `t` | Simulation timestamp of the capture, seconds |
| `location` | The patient's location; the chest point |
| `normal` | The patient's local +z turned by its rotation; rotation zero is supine, normal up |
| World frame | Metres, x east, y north, z up; used on the wire and by the Sionna scene |
| Rotation | `{pitch, yaw, roll}` degrees: yaw counter-clockwise from east, pitch nose-up positive, roll right-side-down positive |
| Sionna orientation | `(radians(yaw), -radians(pitch), radians(roll))` |

## Test room

The radio renderer's default scene, centred in x and y on `origin` (the `--origin` flag, default world `0,0,0`).

| Object | Size | Position | Material |
|---|---|---|---|
| Room: walls, floor, ceiling | 5 m (x) × 4 m (y) × 2.8 m (z) | floor at z = 0 | ITU concrete |
| Bed plate | 2.0 m × 0.9 m | centred at the origin, z = 0.6 m | metal |

The patient chest position for this room is `origin + (0, 0, 0.8)`.

## Radio renderer command

`python -m radio`, run from `renderer/`.

| Flag | Default | Meaning |
|---|---|---|
| `--host` | `VALDADA_CORE_HOST`, else `127.0.0.1` | Core host |
| `--port` | `VALDADA_CORE_PORT`, else `2000` | Core port |
| `--origin` | `0,0,0` | Floor centre of the test room in the world frame, `x,y,z` metres |
| `--every` | `10` | Seconds between stat lines; 0 prints none |

## Capture routing

| Rule | Value |
|---|---|
| Sensor family | `radar` when the type id starts with `sensor.radar.`, else `camera`; part of the group key |
| Grouping | A radar never shares a capture with a camera, at the same mount included |
| Renderer choice | Each group goes to a renderer that serves its outputs: `cir` to the radio renderer, camera outputs to a camera renderer |
| Renderer announcement | `render.hello` with `renderer: "sionna"`, `outputs: ["cir"]` |

## Render protocol

Fields added to [`valdrada.render/0`](/reference/render-protocol).

### `render.state` patient record

Sent once in `actors.add`; the id is in `actors.remove` when the actor is destroyed. When the record changes, the core
sends the full record in `actors.add` again, with no remove, and the renderer merges it into the known id. `location`
and `rotation` are in the world (API) frame.

| Field | Type | Meaning |
|---|---|---|
| `id` | integer | Actor id |
| `type` | string | `"patient"` |
| `api` | boolean | `true` |
| `location` | `{x, y, z}` | Chest point, metres |
| `rotation` | `{pitch, yaw, roll}` | Degrees |
| `breath_hz`, `breath_mm`, `heart_hz`, `heart_mm`, `rcs` | number | The blueprint attributes |

### `render.capture` for a radar group

The camera fields stay: the `camera` block uses fov 90 and aspect 1, `width` is `taps`, `height` is `rx_ant * tx_ant`.

| Field | Type | Meaning |
|---|---|---|
| `outputs` | string[] | `["cir"]` |
| `transform` | transform | Radar pose in the world frame |
| `radar.frequency` | number | Hz |
| `radar.bandwidth` | number | Hz |
| `radar.tx`, `radar.rx` | `[rows, cols]` | Array shapes |
| `radar.spacing` | number | Wavelengths |
| `radar.pattern` | string | Antenna pattern |
| `radar.taps` | integer | Taps to return |
| `radar.max_depth` | integer | Reflections per path |

### `render.result` for `cir`

One blob. Besides the usual `capture`, `frame`, `outputs`, `width` and `height`:

| Field | Type | Meaning |
|---|---|---|
| `cir.tau0` | number | Delay of tap 0, seconds; `0.0` unless delays were normalised |
| `cir.fc` | number | Carrier, Hz |
| `cir.bw` | number | Bandwidth, Hz |
| `cir.rx_ant`, `cir.tx_ant`, `cir.taps` | integer | Blob shape |
| `timing.solve_ms`, `timing.taps_ms` | number | Renderer milliseconds |

### Blob layout

| Property | Value |
|---|---|
| Format | `cir_c64` |
| Element | complex64 little-endian: interleaved float32 real, imaginary |
| Shape | `[rx_ant, tx_ant, taps]`, C order |
| Size | `rx_ant * tx_ant * taps * 8` bytes |
| Delay of tap `l` | `tau0 + l / bw`, absolute |
| Range of tap `l` | `c * (tau0 + l / bw) / 2` metres |

## Sensor event

| Field | Type | Meaning |
|---|---|---|
| `event` | string | `"sensor"` |
| `sensor` | integer | Sensor actor id |
| `type_id` | string | `"sensor.radar.uwb"` |
| `frame`, `timestamp` | integer, number | Tick frame and simulation time |
| `transform` | transform | Sensor pose |
| `format` | string | `"cir_c64"` |
| `width`, `height` | integer | `taps`, `rx_ant * tx_ant` |
| `cir` | object | `tau0`, `fc`, `bw`, `rx_ant`, `tx_ant`, `taps` |
| `truth` | object or `null` | From the patient nearest the radar; `null` when there is none |

| `truth` key | Meaning |
|---|---|
| `rr_bpm` | `60 * breath_hz`, breaths per minute |
| `hr_bpm` | `60 * heart_hz`, beats per minute |
| `patient` | Patient actor id |
| `range_m` | Radar to chest distance, metres |
| `displacement_mm` | `d(timestamp)`, mm |

## `RadarCIR`

The `SensorData` subclass for format `cir_c64`.

| Member | Type | Meaning |
|---|---|---|
| `to_numpy()` | complex64 `[rx_ant, tx_ant, taps]` | The impulse responses |
| `range_bins()` | float64 `[taps]` | Range of each tap, metres |
| `tau0`, `fc`, `bw` | float | Seconds, Hz, Hz |
| `rx_ant`, `tx_ant`, `taps` | int | Array shape |
| `truth` | dict or `None` | The event's `truth` |
| `save_to_disk(path)` | str | Writes the array as `.npy`, adding the suffix when missing; returns the path |

## `spatialtwin.radar`

| Function | Returns |
|---|---|
| `analyze(frames, *, fps=None, meta=None)` | dict with the keys below; raises `ValueError` for fewer than 3 frames, fewer than 10 s of frames (200 at 20 Hz) or any NaN or infinite sample |
| `vitals(frames)` | `{"rr_bpm", "hr_bpm"}`, the two keys of `analyze`; raises `ValueError` in the same cases |

`frames` is a list of `RadarCIR` in time order, or an ndarray `[T, rx, tx, taps]` given with the keywords
`meta={"fc", "bw", "tau0"}` and `fps`. For a list, `fps` defaults to the median timestamp step.

| `analyze` key | Value |
|---|---|
| `bin` | Selected range tap |
| `range_m` | Range of that tap, metres |
| `magnitude` | `[T, taps]` |
| `phase` | `[T]`, unwrapped, radians |
| `displacement_mm` | `[T]`, positive towards the radar, linear trend removed |
| `freqs_hz` | Frequencies of `spectrum`, Hz |
| `spectrum` | Magnitude spectrum of `displacement_mm` |
| `rr_bpm` | Estimated breaths per minute; `nan` when no peak is found |
| `hr_bpm` | Estimated heartbeats per minute; `nan` when no peak is found |
| `fps` | Frame rate used, Hz |

Accuracy target, for 30 s at 20 Hz with one still patient 1–3 m from the radar: `rr_bpm` within 1 per minute, `hr_bpm`
within 5 per minute. A heart rate equal to the second or third harmonic of the breathing rate cannot be measured.

## Errors

| Code | When |
|---|---|
| `needs_renderer` | No attached renderer serves `cir` |
| `renderer_timeout` | The renderer did not answer the capture in time |
| `unsupported_output` | The radio renderer's answer for any output other than `cir`; the core reports it as `needs_renderer` |
| `bad_attribute` | `sensor.radar.uwb`: `frequency`, `bandwidth` or `spacing` ≤ 0, or an unknown `pattern`. `static.patient`: `breath_hz`, `heart_hz` or `rcs` ≤ 0, or a negative `breath_mm` or `heart_mm`. Either: a non-finite value |

How `tick()` raises these codes is in [Errors](/reference/errors).
