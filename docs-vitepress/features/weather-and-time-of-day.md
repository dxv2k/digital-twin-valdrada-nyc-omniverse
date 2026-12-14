---
title: Weather and time of day
kind: feature
---

# Weather and time of day

`world.set_weather(WeatherParameters(time_of_day, rain))` sends two values to the core: `time_of_day`, one of `day`,
`golden`, `dusk`, `night`, and `rain`, a number from 0 to 1. The core stores them and sends them to the renderer with every
`render.state`; the Omniverse renderer (`tools/usd/omniverse/valdrada_omni/env.py` and `night.py`) turns `time_of_day`
into a sun, a sky dome, an exposure and night lights. It parses `rain` and does not draw it.

```mermaid
flowchart LR
  A["world.set_weather(WeatherParameters)"] --> B["bridge.js world.set_weather: check the name, clamp rain 0..1"]
  B --> C["core state: sky.mode, night factor (NIGHT_OF), rain"]
  C --> D["render.state env: time_of_day, night, rain, clock"]
  D --> E["env.py: preset row, sun, dome, exposure"]
  D --> F["night.py: window emission, 64 lamps, 12 beams"]
```

![The four presets on one avenue, rendered by Omniverse](/img/m3/m3-presets-2x2.jpg)

*`check_m3.py`, 2026-12-07 (`out/usd/scene.usda`, 1280 × 720, AA off): one camera at `day` (top left),
`golden`, `dusk` and `night` (bottom right). Night is not black: auto exposure at −0.35 EV lifts the street. These frames
were rendered before the dome refit (`dome_k` golden 0.7, dusk 0.55; shipped 0.25 and 0.18), so the shipped golden and
dusk dome fill is darker.*

## The calls

| Call | What it does |
|---|---|
| `WeatherParameters(time_of_day="day", rain=0.0)` | a value object with two attributes; `rain` becomes a `float`; the constructor validates nothing |
| `World.set_weather(w)` | sends both fields in one `world.set_weather` request; returns `None` |
| `World.get_weather()` | returns a new `WeatherParameters` with what the core holds |
| `WeatherParameters.Day`, `.Golden`, `.Dusk`, `.Night` | `rain=0.0` |
| `WeatherParameters.RainyDay`, `.RainyNight` | `day` / `night` with `rain=0.8` |
| `serve.mjs --time day\|golden\|dusk\|night` | the value before any client calls `set_weather`; default `day` |

What the core does with a request (`world.set_weather` in `sim/api/bridge.js`):

1. If `time_of_day` is given and is not exactly `day`, `golden`, `dusk` or `night` (case-sensitive), it answers
   `SpatialTwinError('bad_weather')` and changes nothing.
2. Otherwise it sets `sky.mode` and the night factor: `day` 0, `golden` 0.05, `dusk` 0.55, `night` 1
   (`NIGHT_OF` in `core/sim/world.mjs`).
3. It clamps `rain` to 0..1 and stores it.
4. It answers `{time_of_day, rain}`.

The core has no sun, sky or exposure table: it keeps the name, the night factor and the rain value, and the renderer
chooses sun, sky, exposure and lights from them. With no renderer attached, `get_weather()` is the only thing that changes. With one attached, the
change shows in the next frame it draws, which on a synchronous client means after the next `world.tick()`.
`--time` is not validated: an unknown name is stored as given, its night factor is 0, and the renderer falls back to
the `day` preset.

`render.state` carries `env = {time_of_day, night, rain, clock}`; `clock` is the simulation clock that water, fountains,
boats and trains read. In the renderer the preset row chosen by `time_of_day` sets sun, dome and exposure (`PRESETS` in
`env.py`); the night factor `night` drives the window, lamp and beam emission (`night.py`). `WeatherParameters` has no
cloud, wind, fog, sun-angle or puddle field. Fog, atmosphere, aerial, film, sun and `skylight_realtime` exist only in
the `env` block of a replayed take.

```python
import spatialtwin
from spatialtwin import WeatherParameters

with spatialtwin.Client("127.0.0.1", 2000) as client:
    world = client.get_world()
    original = world.get_weather()

    world.set_weather(WeatherParameters("night", rain=0.8))
    for _ in range(60):              # 3 simulated seconds at 0.05 s: lights and image history settle
        world.tick()
    print(world.get_weather())       # WeatherParameters(time_of_day='night', rain=0.8)

    world.set_weather(original)
```

For several looks in one run, start at `day` and call `set_weather` between conditions, as
`PythonAPI/examples/data_collection/weather_time.py` does (60 settle ticks after each change). For one look, pass
`--time` to the core:

```bash
node tools/core/serve.mjs --port 2000 --time dusk
```

Wire protocol (the Python methods are thin wrappers; see [the wire protocol](/reference/wire-protocol)):

| Method | Params | Returns |
|---|---|---|
| `world.set_weather` | `time_of_day?`, `rain?` | `{time_of_day, rain}` |
| `world.get_weather` | none | `{time_of_day, rain}` |

Rain changes appearance only where a renderer draws it. It does not change tyre grip, following distance, walker
speed or signal timing, and the Omniverse renderer does not draw it: no wet road, no particles, no cloud change.

## The four presets

Each preset is a row of `PRESETS` in `env.py`.

| Preset | Night factor | Sun elevation / azimuth | Sun | Sun lux | Dome texture | `dome_k` | Dome brightness | Base EV `log2(Expo)` | Meter key | Metered EV clamp |
|---|---:|---|---|---:|---|---:|---:|---:|---:|---|
| `day` | 0.00 | 42° / 128° | visible, colour (1.00, 0.97, 0.93) | 945.6 | `partly_cloudy_clamped.exr` | 1.0 | 1500 | 0.0000 | 0.15 | −2 … +3 |
| `golden` | 0.05 | 15° / 205° | visible, warm (1.00, 0.86, 0.70) | 941.0 | `golden_clamped.exr` | 0.25 | 375 | 0.3120 | 0.13 | −2 … +2.5 |
| `dusk` | 0.55 | −3° / 262° | moon only | 0 | `dusk_clamped.exr` | 0.18 | 270 | 0.4854 | 0.09 | −1.5 … +2 |
| `night` | 1.00 | −14° / 280° | moon only | 0 | `night_glow.exr` | 1.0 | 1500 | 0.6344 | 0.06 | −1 … +1.5 |

The sun is visible above −1° elevation. Sun illuminance is `136 × 3.4 × sqrt(sin(elevation)) × sunk` lux (`sunk` is 2.5
at `day`, 4.0 at `golden`); the moon is a fixed 5.44. There is no sunrise animation and no per-degree sun control;
a fifth look means a new row in `PRESETS`. The dome brightness is `1500 × dome_k`.

`dome_k` for golden and dusk is a fitted scalar, not a physical value: at the old 0.7 / 0.55, golden sat within 0.1 EV of
its −2 floor and dusk on its −1.5 floor at two of four views; at 0.25 / 0.18 no metered EV is within 0.2 EV of a clamp,
and dusk stays darker than golden on every view. A view outside those four is not measured.

## Omniverse environment: what is applied

`EnvApplier` (`env.py`) writes a preset to the sun (`DistantLight`), the dome and the RTX settings when `time_of_day`,
`night`, `rain` or the replay look changes; identical states write nothing. A switch costs p50 133 ms / max 149 ms
(`check_m3.py`, the acceptance check of milestone 3, the environment) and p50 139 / max 186 ms (2026-12-09), dominated by
Kit re-syncing 4,498 shader prims.

### Night emission

`night.py` applies the night factor `N` in three ways:

| Light | Count | Source | Rule |
|---|---|---|---|
| Windows | 4,498 emissive facade and storefront materials | prebuilt overlay layer | scale `0.4 × N`: 0 / 0.02 / 0.22 / 0.4 for the four presets |
| Street lamps | 64 `SphereLight`s | the 64 lamp heads nearest the camera out of a 2,728-head manifest; re-picked after a 10 m move or 0.25 s | off below `N` 0.06, so golden has none |
| Vehicle beams | 12 `DiskLight`s, 28° half-angle cone, range 180 m | nearest visible vehicles whose lamp mask has the head bit | off below `N` 0.35 |

`--no-night-emission` turns all three off. The table is for the default 24-tile stage. With `--stream` there is no
overlay and no lamp pool: each resident tile loads its own `_night` payload (windows and lamps baked at `N` = 1), and
only the 12 vehicle beams remain.

![Night with all street lamps off, then only the 64 lamps on](/img/m3/m3-night-lamps-ab.jpg)

*`check_m3.py` (2026-12-07), luma plane only. Left: windows on, lamps off. Right: lamps on. The lamps lift the frame
mean from 19.7 to 32.8 and pavement within 14 m by +27.3 luma; the road within 8 m gains +4.0 because asphalt albedo is
about 0.05.*

![Night crop around three API vehicles, gamma-lifted](/img/m3/m3-night-beams.jpg)

*`out/spikes/m3/night_rgb.png`, cropped and gamma-lifted 0.5. The bright patches on the road ahead of the taxi, the
Lincoln and the Mini are the beams: gain 9 m ahead +16.4 / +7.0 / +3.2 luma. There is no beams-off frame in the run.*

### Exposure

```mermaid
flowchart LR
  A["previous capture's RGB readback"] --> B["luma histogram of every 4th pixel, median M"]
  B --> C["step = clamp(log2(key / M), -2, 2); zero if abs(step) < 0.1"]
  C --> D["metered EV, clamped to the preset's EV range"]
  D --> E["camera EV = preset base + metered EV + compensation + calibration"]
  E --> F["/rtx/post/tonemap/exposureTime written before the capture's step"]
```

Each capture group meters the previous capture's RGB. Kit 106.5 does not register a per-camera exposure schema, so the
global tonemap value is written before each capture; captures are serialised, so it acts per camera. The gain is 1.0
(a larger gain made the meter oscillate on a 2-cycle in the probe). A camera cut (a move above 3 m or a turn above 10°)
runs up to four extra step, read and meter passes before delivery. The capture's timing block reports `exposure_ev`,
`exposure_camera_ev`, `exposure_preset`, `exposure_mode`, `exposure_compensation`, `exposure_median`,
`exposure_meter_ms`, `exposure_samples`, `exposure_next_ev` and `exposure_path`. The meter costs p50 1.5 / p95 2.1 ms.

| Step | Formula |
|---|---|
| Median luma | `luma8 = (54R + 183G + 19B) >> 8` on every 4th pixel of the previous capture; `M = max(1, median) / 255` |
| Step toward the key | `step = clamp(1.0 · log2(key / M), −2, +2)`; `0` when `abs(step) < 0.1` |
| Clamp | `EV = clamp(EV + step, ev_min, ev_max)`, kept per capture group |
| Camera EV | `camera_ev = base_ev + (auto ? EV : 0) + compensation + K`, with `K = 0.0` (`EXPOSURE_K`); `manual` mode drops only the metered `EV` term |
| Write | `exposureTime = 0.02 · 2^camera_ev` to `/rtx/post/tonemap/exposureTime`, before the capture's step |

### The replay look: what each key becomes

A replayed take's `env` comes from `tools/core/replay.mjs`, which adds the take's own look keys to the `{time_of_day, night, rain, clock}` block (`--atmo '<json>'` adds `atmosphere`, `--fog` adds `fog`; `--preset-light` leaves the take's look out). The core's `world.set_weather` never sends them. The block can carry film, fog, aerial, atmosphere, sun and sky-light settings. `EnvApplier.look_status`
records one state per key (written by `--env-report`, summarised in each capture's timing block as `env_look_applied` and
`env_look_unsupported`): applied (the setting takes the take's value), approximated (fitted or calibrated), equivalent
(the value asks for work this renderer does not need) or unsupported (no RTX counterpart).

| Key | Status | What Omniverse does | Measured on Kit 106.5 |
|---|---|---|---|
| `sun` | applied | `DistantLight` direction, illuminance and colour; the moon when the direction is below the horizon | applied before the look map, so not a `look_status` key; a take's own sun reproduces the preset frame, \|dY\| 0.0067 against frame noise 0.0026 |
| `film.Expo` | applied | base EV = `log2(Expo)` | — |
| `film.Sat` | applied | `/rtx/post/colorcorr/saturation` | saturation error 0.0057 at 0 and 0.0087 at 3 |
| `film.Con`, `film.Blk`, `film.Wht`, `film.Hi`, `film.Warm`, `film.TintG` | approximated | Levenberg-Marquardt fit of the take's display-referred grade onto per-channel `colorcorr` contrast, gamma, gain and offset, about 160 ms per look change | max display error 0.037, rms 0.013 of sRGB; on a real grade mean \|Kit − reference\| 4.64 /255 against 8.41 /255 ungraded |
| `film.Vig` | approximated | `/rtx/post/tvNoise` vignette, strength `-ln((1-Vig)^2.2)/8.3` | radial profile mean error 0.049 (Kit's ramp starts earlier) |
| `film.Grain` | approximated | tvNoise film grain, amount `0.43 × Grain`, colour amount 0 | noise std 0.0114 against the calibrated 0.0081 |
| `fog.density`, `fog.falloff`, `fog.max_opacity`, `fog.cutoff_m` | approximated | extinction only, as RTX distance fog at the camera's height: `alpha = 1 − exp(−1e−3 · dd · clamp(d − start, 0, end − start))`, re-evaluated per capture | mean \|alpha error\| 0.007 at density 0.0025 and 0.021 at 0.01 with atmosphere, over 30–600 m |
| `fog.inscatter` | unsupported | RTX fog's colour term is an additive veil that lifts blacks equally near and far, so the fog has no in-scatter colour | far geometry darkens where the take hazes toward the sky colour: about 14 % at 600 m at the take's density |
| `fog.volumetric`, `fog.vol_distance_m` | unsupported | RTX volumetric fog only darkens; the dome does not scatter into it, so there are no light shafts | — |
| `aerial.scale`, `aerial.start_km` | approximated | luma of the atmosphere's extinction × scale, as distance fog from `start_km`; the defaults (scale 0.25, start 0.1 km) are on from startup (`--default-aerial`) | an aerial of scale 1 starting at 6 km lies beyond the 3 km block and is applied nowhere in the scene |
| `atmosphere.rayleigh`, `atmosphere.mie`, `atmosphere.mie_absorption` | approximated | scale the aerial extinction | — |
| `atmosphere.mie_g`, `atmosphere.multi_scattering`, `atmosphere.ground_albedo` | unsupported | the sky is a fixed dome texture: no phase function, multiple scattering or ground albedo | — |
| `skylight_realtime: false` | equivalent | the dome is a static texture and is never re-captured | — |
| `skylight_realtime: true` | unsupported | there is no live sky-light capture to re-run | — |

An unsupported key is logged once per key-and-reason pair and appears in `env_look_unsupported`. Clouds are pixels of the
dome texture: there are no cloud shadows or volumetric clouds.

### Limits of the Omniverse look

- `dome_k` is a fit to four views (2026-12-09), not a physical model, and was not checked on a held-out view.
- Live motion and several night cameras are not covered; lamp and beam selection changes when cameras are more than
  10 m apart.
- The first 10 to 60 captures after a preset or light change settle through RTX temporal history; the checks wait for it.
- Vehicle lenses follow their lamp bit on the next capture (dev session, 3 of 3 cars, 0 ticks of lag).
- Tone mapping is ACES; AgX is not built. Rain is not drawn.
- With `--stream`, every resident tile switches to its `_night` variant when the weather turns to night (measured at Times
  Square).
- `check_m3.py` is the acceptance check for presets, exposure, night emission and the replay look. No end-to-end run of the full check with its final night-brightness bar (`Y < 100`) is recorded.

## Debugging

| Symptom | Cause | Action |
|---|---|---|
| `get_weather()` shows the old value | the call failed (`bad_weather`) or another client changed it | check the exception and the other clients |
| `bad_weather` | the name is not exactly `day`, `golden`, `dusk` or `night` | the constructor accepts any string; `set_weather` rejects it and keeps the previous weather |
| Pixels did not change | the renderer is not attached, `--no-env` is set, or the state is the same as before | the log line `env applied: ... switch_ms=` appears for every real change; `env        : disabled (--no-env)` means the flag is on |
| Image still changing after the call | RTX temporal history | tick 10 to 60 captures before recording |
| No rain | the renderer parses `rain` and does not draw it | none |
| First frame after `--time` looks like `day` | the name was not one of the four; the renderer falls back to `day` | use one of the four, or call `set_weather` after connecting |
| Image dark but not night | exposure | read the timing block: `exposure_preset` must be the requested name and `exposure_mode` `auto`; a `manual` camera keeps the preset base and adds only compensation |

## Limits

| Capability | Omniverse | Core, no renderer |
|---|---|---|
| Four presets | yes | stores the name and night factor |
| Night windows, lamps, beams | yes | night factor only |
| Rain | parsed, not drawn | stores the scalar |
| Fog, atmosphere, aerial, film from a take | RTX equivalents; six keys unsupported | passed through |
| Per-camera auto and manual exposure with compensation | yes | forwards the request |
| Per-degree sun, clouds, wind | no API | no API |

Defaults: `time_of_day` `"day"`, `rain` 0.0, night factor derived from the preset, `RainyDay` / `RainyNight` rain 0.8.

## Related

- [Python API: client and world](/reference/python-api/client-and-world): `WeatherParameters`, `WorldSettings` and the `env` timing fields.
- [Command lines and environment](/reference/cli-and-env): `--time`.
- [Render protocol](/reference/render-protocol): the `env` block a renderer receives.
- [The Omniverse renderer](/features/omniverse-renderer): the capture loop that a weather change must be followed by.
- [Omniverse status and risks](/explanation/omniverse-status-and-risks): the M3 acceptance and its open edges.
- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth).
