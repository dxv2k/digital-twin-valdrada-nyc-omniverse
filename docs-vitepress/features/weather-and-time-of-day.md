---
title: Weather and time of day
kind: feature
---

# Weather and time of day

Weather is one value object and two methods on the `World`: `WeatherParameters(time_of_day, rain)` and
`World.set_weather()` / `World.get_weather()`. `time_of_day` selects one of four fixed lighting presets (`day`,
`golden`, `dusk`, `night`); `rain` is a single 0–1 scalar for wet streets and rain. The core owns the decision and
publishes it to renderers in the `env` block of `render.state` and the renderer hello. A script sets it once at
startup with the server's `--time` flag, or at any point with `world.set_weather()`.

![The six conditions weather_time.py captures](/img/feat/weather-and-time-of-day-presets.jpg)

*Produced by `PythonAPI/examples/data_collection/weather_time.py`: the same view of W 120th St and Amsterdam Ave at
day, golden hour, dusk, night, rain by day and rain by night, with 60 settle ticks after each change. Read left to
right, top row then bottom: look for the long warm shadows at golden hour, the lit windows and blue-grey sky at dusk,
the dark sky and window glow at night, then the wet sheen and umbrellas in the two rain panels. This is the original
project's page renderer, not Valdrada's Omniverse client; the Omniverse M3 captures are in
[Omniverse M3 environment: what is applied](#omniverse-m3-environment-what-is-applied).*

## General features

**`WeatherParameters(time_of_day="day", rain=0.0)`**
The whole weather control surface. It is a plain Python value object with two attributes and no validation in the
constructor; the server validates `time_of_day` when `set_weather` is called. `rain` is converted to `float`.

**`time_of_day`**
A string, one of `day`, `golden`, `dusk` or `night`. Default `"day"`. The comparison is exact and case-sensitive. An
unknown value makes `set_weather` raise `SpatialTwinError('bad_weather')` and leaves the previous weather in force. Each
name selects a preset with its own sun elevation and azimuth, exposure and night factor.

**`rain`**
A float from 0 (dry) to 1 (downpour). Default `0.0`. The server clamps it to 0–1. Rain is a visual parameter: it
darkens and wets surfaces and drives the rain particles in the browser renderer; it does not change tyre grip, traffic
behaviour or walker speed.

**Class presets**
Six ready-made instances: `WeatherParameters.Day`, `.Golden`, `.Dusk`, `.Night`, `.RainyDay` and `.RainyNight`.
The four dry presets carry `rain=0.0`; the two rainy presets are `day`/`night` with `rain=0.8`. They are ordinary
instances, so `WeatherParameters.RainyDay.rain` can be read or copied and changed.

**`World.set_weather(weather)`**
Applies both fields at once and returns `None`. The server validates the name, applies the preset (sun, sky, exposure,
night materials) and stores the rain value. On the page-backed server the change is visible on the next rendered
frame; on a synchronous client that means the next `world.tick()`. On the headless core it changes the reported weather
and the night factor the simulation carries, but there are no pixels to change.

**`World.get_weather()`**
Returns a fresh `WeatherParameters` describing the server's current answer. This is the effective state, not
necessarily what a particular renderer draws: the browser and Unreal apply the preset to their own rig, Omniverse
applies it from Unreal's sun table (M3), and a headless core only stores it.

**Night factor**
A derived scalar, not a separate API field: `day` 0, `golden` 0.05, `dusk` 0.55, `night` 1. The browser renderer uses
it for lit windows and lamp heads and applies the preset's own exposure; the Unreal client writes it into
`MPC_r1c.Night`, which drives lit windows, lamp heads and headlamps; Omniverse (M3) uses it for the window emissive
scale, 64 street lamps and 12 beam lights. It is the `env.night` number a renderer receives, and the value is
authoritative — a page can set it independently of the preset name.

**Renderer `env` block**
`render.state` and the renderer hello carry `{time_of_day, night, rain, clock}`. `clock` is the closed-form simulation
clock that water, fountains, boats and trains read. This is the contract between the core and a renderer; it is not
needed by a Python script.

**Startup time of day**
`--time day|golden|dusk|night` on both `server/main.js` and `tools/core/serve.mjs`, default `day`. The Electron server
also reads `VALDRADA_TIME` through its generic environment fallback. The flag sets the initial value only; a later
`set_weather` replaces it. No validation happens at startup, so use one of the four names.

**Rendered weather extras**
`WeatherParameters` has no cloud, wind, fog, sun-angle or puddle field. The four presets and the rain scalar are the
entire public weather API. Extra look fields (`fog`, `atmosphere`, `aerial`, `film`, `sun`, `skylight_realtime`) exist
only in the render protocol's replayed-take `env` block. The Unreal client applies all of them. The Omniverse client
applies them through the closest RTX equivalents and reports every key as applied, approximated, equivalent or
unsupported: in `EnvApplier.look_status`, in the `--env-report` JSON and in each capture's timing block as
`env_look_applied` / `env_look_unsupported`. The keys with no counterpart (six in the measured take, plus
`skylight_realtime: true`) are listed in
[The replay look: what each key becomes](#the-replay-look-what-each-key-becomes).

## The four presets, and rain

### Day, golden, dusk and night

The preset table is fixed in `client/src/world/sky.js`; the Unreal client uses the same elevations and azimuths and
its own exposure scale, and the Omniverse M3 client uses Unreal's table and dome per preset. The `exposure` column
below is the page preset; Unreal and Omniverse rescale it. The numbers below are the ones a script can reason about.

| Preset | Sun elevation | Sun azimuth | Exposure | Night factor | What changes |
|---|---:|---:|---:|---:|---|
| `day` | 42° | 128° | 0.62 | 0.00 | neutral daylight, blue sky, hard shadows |
| `golden` | 15° | 205° | 0.76 | 0.05 | low warm sun, long shadows, warm haze |
| `dusk` | −3° | 262° | 0.74 | 0.55 | sun below the horizon, lit windows, city glow |
| `night` | −14° | 280° | 0.95 | 1.00 | night sky, lit windows and lamp heads |

The presets are not interpolation points. There is no sunrise animation, no per-degree sun control and no way to
derive a new preset from Python; a fourth or fifth look means editing the page's preset table, not calling the API.

### Rain

Rain is one number. The browser renderer eases surface wetness toward it and shows the particle field; the streets
stay wet for a few simulated seconds after it returns to zero. The data-collection example therefore restores the
original weather and ticks another 200 steps before it exits.

```python
import spatialtwin
from spatialtwin import WeatherParameters

with spatialtwin.Client("127.0.0.1", 2000) as client:
    world = client.get_world()
    original = world.get_weather()

    world.set_weather(WeatherParameters("night", rain=0.8))
    for _ in range(60):              # 3 simulated seconds at 0.05 s: light, wetness and image history settle
        world.tick()
    print(world.get_weather())       # WeatherParameters(time_of_day='night', rain=0.8)

    world.set_weather(original)
    for _ in range(200):             # wet streets dry over simulated seconds, not instantly
        world.tick()
```

`set_weather` is not a blocking render call. On a page-backed server the image changes as the renderer draws the
next frames; on a synchronous client the next `tick()` is the first frame that can show it. On the headless core,
`get_weather()` is the only observable.

### What each backend does

The same call means different things depending on which renderer is attached. The core stores and publishes the
values; applying them is a renderer capability.

| Backend | `time_of_day` | `rain` | What you see |
|---|---|---|---|
| three.js / browser page | applied | applied | four lighting presets, night emission, wet streets, rain particles |
| Unreal 5 `ValdradaRender` | applied | **not drawn** | sun/moon, night MPC, exposure, fog and atmosphere from a replayed take; rain stays dry |
| Omniverse `valdrada_omni` | applied (M3) | **parsed, not drawn** | four presets from Unreal's sun table, per-preset dome, ACES, per-camera auto/manual exposure, lit windows, 64 street lamps and 12 vehicle beam lights; rain stays dry |
| Headless core, no renderer | stored only | stored only | no pixels; useful for checking the decision and driving a renderer later |

The Omniverse row was once a gap. M3 closed the presets and exposure on 2026-12-07, and the replay look
followed: `env.py` applies the preset, the night factor, a replay's `sun`, `film`, fog, aerial perspective, atmosphere
and `skylight_realtime` with the statuses in [the table below](#the-replay-look-what-each-key-becomes);
`night.py` drives the window emission, the street lamps and the vehicle beams from `env.night`. Rain is still parsed
and **not drawn** by owner decision — there is no wet road, no particle field and no cloud response. The parity table
records environment and exposure as **PARTIAL**, with the deviations listed under
[the M3 section below](#omniverse-m3-environment-what-is-applied).

![Weather decisions and what each renderer applies](/diagrams/feat-weather-and-time-of-day-backends.svg)

*The whole path of one call: the two fields, the core's validation and `env`, and the three renderer answers. The
green row applies both time and rain, the orange row applies the four presets but not rain, and the Omniverse row now
applies the presets while it parses rain without drawing it. The preset table at the bottom is the data behind
`sky.apply`.*

## Omniverse M3 environment: what is applied

The four presets are rendered from Unreal's sun table, not from the browser's exposure scale. Each one selects a sun
elevation and azimuth, a sun illuminance and colour, one clamped sky EXR, a dome intensity, a base EV and the
auto-exposure key and clamps.

![The four preset rows as env.PRESETS applies them](/diagrams/m3-presets.svg)

*The numeric master table behind the four frames below. Read the `dome × k` column: golden and dusk carry a fitted
scalar (0.25 and 0.18) because Unreal's sky-light and aerial terms have no Kit counterpart. The `base EV` column is
`log2(Expo)` from the Unreal film table, and `auto key` is the median-luma target the meter drives toward. The scalar
was fitted on four views (2026-12-09): at the old 0.7 / 0.55, golden sat within 0.1 EV of its −2 floor and dusk on its
−1.5 floor at two views; at 0.25 / 0.18 no metered EV is within 0.2 EV of a clamp, and dusk stays below golden on every
view (the weather_time view was 33.8 against golden 34.2 before the fit).*

![The same avenue at day, golden, dusk and night under the Omniverse M3 presets](/img/m3/m3-presets-2x2.jpg)

*Produced by `check_m3.py` on the 2026-12-07 acceptance run (container `m3fin2`, core port 2220, full `out/usd/scene.usda`,
one fixed avenue view with three API vehicles and a parked truck, 1280 × 720, AA off). The same camera and scene:
top-left `day`, top-right `golden`, bottom-left `dusk`, bottom-right `night`. The captions give the night factor and the
metered EV. Read the sky first, then the windows: dusk has warm windows and lamp heads on, night has them at full
strength. Notice that night is not a black frame — auto exposure rides at −0.35 EV and lifts the street, which is the
meter working, not the stage ignoring the preset. These frames were rendered before the dome refit (`dome_k` golden 0.7 and dusk 0.55); the shipped values are 0.25 and 0.18, which darkens the dome fill of the golden and dusk panels.*

### Night emission

Night emission is real light, not an emissive-only cheat. Lit windows are a prebuilt overlay of 4,498 emissive facade
and storefront materials. Street lamps are 64 `SphereLight`s assigned to the 64 lamp heads nearest
the camera from a 2,728-head manifest; the pick is redone only after a 10 m move or 0.25 s. Vehicle headlamps are 12 `DiskLight`s with a 28° half-angle cone, assigned to the
nearest visible vehicles whose ATRK lamp mask has the HEAD bit.

![Night with all street lamps off, then only the 64 lamps on](/img/m3/m3-night-lamps-ab.jpg)

*The same night view and fixed exposure, produced by `check_m3.py` (2026-12-07, `m3fin2`). Both panels are the luma
(Y) plane, so the comparison is brightness only. Left: windows and lamp heads on, all 64 street-lamp lights off.
Right: the same frame with the lamps on. Lamps lift the frame mean from 19.7 to 32.8 and the pavement within 14 m by
+27.3 luma; the road within 8 m gains only +4.0 because asphalt albedo is about 0.05. This is a soft fill on pavement,
facades, trees and cars, not a sharp disc under each head.*

![Night RGB crop around the three API vehicles, gamma-lifted](/img/m3/m3-night-beams.jpg)

*`out/spikes/m3/night_rgb.png`, cropped around the three API vehicles and gamma-lifted 0.5 for legibility — the same
pixels, not a second render. The small bright patches on the road ahead of the taxi, the Lincoln and the Mini are the
12 vehicle beam lights. The measured gain 9 m ahead is +16.4 / +7.0 / +3.2 luma (nearest vehicle must pass a bar of 3).
There is no beams-off frame in the run, so this is evidence of the beams' presence, not an A/B measurement of their
magnitude; the acceptance check measured that gain numerically.*

The night factor, not the preset name, drives emission: `night` 0 / 0.05 / 0.55 / 1 gives window gain
0 / 0.02 / 0.22 / 0.4, lamps off below 0.06 and beams off below 0.35. That is why golden has no lamp light and dusk has
55 %. `--no-night-emission` disables all three for an A/B control.

### Exposure

Every capture group meters the **previous** RGB readback, exactly as Unreal's meter does: a stride-4 luma histogram,
the median, a clamped step toward the preset key, then a camera EV made of the preset base plus the metered term, the
script's compensation and a zero calibration constant. Kit 106.5 does not register the per-camera exposure schema, so
the global `/rtx/post/tonemap/exposureTime` is written immediately before each capture's step; captures are serialised
through one camera, so it is per-camera in effect.

![The exposure metering loop](/diagrams/m3-exposure-loop.svg)

*A capture group's exposure cycle, with the exact formulas and the measured costs at the bottom. Read boxes 2 and 3:
the meter is a median of every fourth pixel, and the step is zeroed inside a ±0.1 EV dead-band. The orange line is the
one deliberate deviation from Unreal: gain 1.0 instead of 1.65, because Unreal's gain sits just above the stability
limit for an 8-bit median and produced a 2-cycle in the probe. Units, keys, clamps and the warm-pass rule are Unreal's.*

The timing block reports `exposure_ev` (the metered term plus compensation, excluding the preset base, as Unreal does),
`exposure_camera_ev`, `exposure_preset`, `exposure_mode`, `exposure_compensation`, `exposure_median`,
`exposure_meter_ms`, `exposure_samples`, `exposure_next_ev` and `exposure_path`. A camera cut (more than 3 m or 10°)
warms the meter with up to four extra step+read+pass cycles before delivery; Unreal uses 16.

### The replay look: what each key becomes

A replayed take's `env` can carry a whole Unreal look. Omniverse maps each key to an RTX setting or records why it
cannot; the state is per key in `EnvApplier.look_status` (`env.py`), which is what `--env-report` writes and what a
capture's timing block summarises. The states are **applied** (the setting takes the take's value), **approximated**
(fitted or calibrated), **equivalent** (the take's value asks for work this renderer does not need) and
**unsupported** (no RTX counterpart; the reason is recorded).

| Key | Status | What Omniverse does | Measured on Kit 106.5 |
|---|---|---|---|
| `sun` | applied | `DistantLight` direction, illuminance and colour; the moon when the direction is below the horizon | Applied before the look map, so it is not a `look_status` key. A take's own sun reproduces the preset frame, \|dY\| 0.0067 against frame noise 0.0026 |
| `film.Expo` | applied | base EV = `log2(Expo)` | — |
| `film.Sat` | applied | `/rtx/post/colorcorr/saturation` | saturation error 0.0057 at 0 and 0.0087 at 3 |
| `film.Con`, `film.Blk`, `film.Wht`, `film.Hi`, `film.Warm`, `film.TintG` | approximated | Levenberg-Marquardt fit of the page's display-referred grade onto per-channel `colorcorr` contrast, gamma, gain and offset, ~160 ms per look change | max display error 0.037, rms 0.013 of sRGB; on a real grade mean \|Kit − page\| 4.64 /255 against 8.41 /255 ungraded |
| `film.Vig` | approximated | `/rtx/post/tvNoise` vignette, strength `-ln((1-Vig)^2.2)/8.3` | radial profile mean error 0.049 (Kit's ramp starts earlier) |
| `film.Grain` | approximated | tvNoise film grain, amount `0.43 × Grain`, colour amount 0 | added noise std 0.0114 against the calibrated 0.0081 (the calibration is ~40 % low) |
| `fog.density`, `fog.falloff`, `fog.max_opacity`, `fog.cutoff_m` | approximated | extinction only, as RTX distance fog at the camera's height: `alpha = 1 − exp(−1e−3 · dd · clamp(d − start, 0, end − start))`; the density is re-evaluated per capture | mean \|alpha error\| 0.007 at density 0.0025 and 0.021 at density 0.01 with atmosphere, over 30–600 m |
| `fog.inscatter` | unsupported | RTX fog's colour term is an additive veil that lifts blacks as much near as far; the fog is extinction only, with no in-scatter colour | far geometry darkens where Unreal hazes toward the sky colour: about 14 % at 600 m at the take's density |
| `fog.volumetric`, `fog.vol_distance_m` | unsupported | RTX volumetric fog only darkens (the dome and sky light do not scatter into it), so there are no light shafts | — |
| `aerial.scale`, `aerial.start_km` | approximated | luma of the sky atmosphere's extinction × scale, as distance fog from `start_km`; Unreal's own defaults (scale 0.25, start 0.1 km) are on from startup | a take's aerial of scale 1 starting at 6 km lies beyond the 3 km static block and is reported as applied nowhere in the scene |
| `atmosphere.rayleigh`, `atmosphere.mie`, `atmosphere.mie_absorption` | approximated | scale the aerial extinction | — |
| `atmosphere.mie_g`, `atmosphere.multi_scattering`, `atmosphere.ground_albedo` | unsupported | the sky is a fixed dome texture: no phase function, multiple scattering or planet albedo to change | — |
| `skylight_realtime: false` | equivalent | the dome is a static texture and is never re-captured | — |
| `skylight_realtime: true` | unsupported | there is no live sky-light capture to re-run | — |

An unsupported key is logged once per key-and-reason pair, not once per capture, and appears in the capture's
`env_look_unsupported`; the applied, approximated and equivalent keys appear in `env_look_applied`. Cloud shadows and
volumetric clouds are not reproduced either: the clouds are pixels of the dome texture, and RTX raster has no cloud
actor and no cheap moving sun gobo on a distant light.

### What M3 does not claim

- `dome_k` is a fit, not a physical model: golden 0.25 and dusk 0.18 trade dome fill against the fixed sun, lamps and
  windows. It was fitted on four views (2026-12-09), not on a held-out one.
- Live motion, several night cameras and a held-out view are not covered. Lamp and beam selection thrashes
  between cameras more than 10 m apart.
- The first 10–60 captures after a preset or light change settle through RTX temporal history. The check always waits.
- The preset switch costs p50 133 ms / max 149 ms in the M3 run and p50 139 / max 186 ms in the 2026-12-09 replay-look
  run, dominated by Kit resyncing 4,498 changed shader prims; the budget was raised from 100 to 250 ms. The meter
  itself is p50 1.5 / p95 2.1 ms.
- Vehicle lenses follow their lamp bit on the next capture, by day and by night (dev session, 3 of 3 cars, FXAA default, 0 ticks of lag, no static lens in 36 day/night car-cycles). The beams are real lights
  and refresh.
- AgX tone mapping is not built; ACES was the owner's decision. Whole-city streaming (M4) is built as the opt-in `--stream` mode: it swaps every resident tile to a `_night` variant when the weather turns to night (measured at Times Square). Rain is not drawn.
- The 2026-12-07 M3 acceptance run is 33 passed / 0 failed / 3 skipped; the three skips are the nested regressions,
  run separately (`check_m2.py` 30/31, `check_m1_walkers.py` 12/12). The cold-start runs of 2026-12-10 (50 checks with the
  four-view and replay-look checks, `sharp` available) read 44 passed / 2 failed / 3 skipped: the mean-luma ordering
  (day 59.1, golden 48.3, dusk 32.9, night 33.4) and the no-pinned-EV bar at the `weather_time` view (dusk −1.32 against
  the −1.5 clamp). Both are closed on the final code, which reads **47 passed / 0 failed / 3 skipped** (51 checks, dev
  session, 2026-12-11, `--no-regressions`). The ordering is now the median ordering (39.4 / 33.6 / 22.8 / 16.3), a
  full-frame mean for day > golden > dusk and dusk > night on the mean of the pixels below Y = 100 (30.2 against 24.1),
  because night's lit windows and lamps make its full-frame mean equal dusk's (35.4 against 35.4–35.8 on a clean run);
  the no-pin bar passes after the dusk `dome_k` refit 0.30 → 0.18 (`weather_time` dusk −1.43 → −1.06, closest EV 0.44 from
  a clamp). The 47 / 0 / 3 run used the first version of the Y < 100 bar; the shipped bar ran alone and passes, and no
  full `check_m3.py` has run with it end to end. These are dev-session runs, not cold starts.

### Startup versus runtime

`--time` is for the first frame; `set_weather` is for the rest of the run. A dataset script that needs more than one
look should start at the default and switch between conditions with `set_weather`, as `weather_time.py` does. A
single-condition run can save the call and pass `--time`.

```bash
# initial condition, before any client connects
node tools/core/serve.mjs --port 2000 --time dusk
Valdrada.exe --port 2000 --time dusk          # the Electron server also accepts VALDRADA_TIME=dusk
```

## Other ways to reach it

### Python API

```python
from spatialtwin import WeatherParameters

world.set_weather(WeatherParameters.Night)
world.set_weather(WeatherParameters("golden", rain=0.0))
world.set_weather(WeatherParameters("day", rain=1.0))
print(world.get_weather())
```

### Wire protocol

| Method | Params | Returns |
|---|---|---|
| `world.set_weather` | `time_of_day?`, `rain?` | `{time_of_day, rain}` |
| `world.get_weather` | none | `{time_of_day, rain}` |

The wire method is what the Python wrapper calls; a non-Python client can send the same JSON frames. The core's
`set_weather` validates the name and clamps rain before answering. See
[the wire protocol](/reference/wire-protocol).

### Command line and environment

| Entry point | Flag / variable | Default | Scope |
|---|---|---|---|
| Electron server | `--time` / `VALDRADA_TIME` | `day` | initial condition |
| Headless core | `--time` | `day` | initial condition |
| Browser demo page | `?time=night&rain=0.8` | page default | demo-only URL override; the Electron `--time` is passed this way |

`serve.mjs` reads no `VALDRADA_*` variables itself; the Electron options do have environment fallbacks. The full list
is in [command lines and environment](/reference/cli-and-env).

## Debugging

**Start with `get_weather()`.** It tells you whether the core accepted the call. If it reports the old value, the call
did not reach the server (check the connection and `bad_weather`) or another client changed it after yours.

**Pixels did not change on Omniverse.** First check that the renderer attached with M3 code and that env was not
disabled: `renderer.log` has `env        : disabled (--no-env)` only when the flag was passed, and every real change logs
`env applied: ... switch_ms=`. A state whose preset, night and look are unchanged writes nothing, so two `set_weather`
calls with the same values correctly change nothing. Then wait: RTX temporal history settles a preset or light change
over roughly 10–60 captures, and the acceptance check always waits 10 warm captures + 12 measured ones.

**Rain is missing on Unreal.** Also expected: the Unreal client applies the time-of-day presets and night materials,
but it does not draw rain (`docs/ue-client.md`). Rain is a browser-renderer feature today.

**Streets are still wet after `rain=0`.** Wetness is damped, not switched. Tick the world; a synchronous client that
stops calling `tick()` stops drying. `weather_time.py` uses 200 extra ticks after restoring the weather.

**`bad_weather`.** The name was not exactly `day`, `golden`, `dusk` or `night`. The constructor accepts any string;
the error comes from `set_weather`. The previous weather stays in force.

**A dark or broken first frame after `--time`.** The startup flag is not validated. If the page receives an unknown
name, its sky has no preset for it. Use one of the four documented strings, or set the condition with
`set_weather()` after connecting.

**The image is dark but not night.** Check which preset is actually reported, then the renderer's exposure path. The
Unreal client uses the preset's exposure and the browser renderer meters the frame. On Omniverse, read the capture's
timing block: `exposure_preset` must be the requested name, `exposure_mode` must be `auto` for a metered frame, and
`exposure_camera_ev` is the total. A `manual` camera keeps the preset base and adds only compensation, so a manual
night camera with a large negative compensation is legitimately dark. If `exposure_preset` stays on the old name, the
state did not carry the change; see the `env applied` line.

## Limits and availability

### What is served

| Capability | Browser three.js | Unreal 5 | Omniverse | Headless core |
|---|---|---|---|---|
| Four time-of-day presets | yes | yes | yes (M3) | stores the name |
| Night windows/lamp heads | yes | yes | yes, plus 64 street lamps and 12 vehicle beams (M3) | night factor only |
| Rain particles / wet streets | yes | no | parsed, **not drawn** | stores the scalar |
| Fog, atmosphere, aerial, film from a take | page look | yes | applied with RTX equivalents; six keys unsupported (see below) | pass-through |
| Per-camera auto/manual exposure and compensation | page keeps its own exposure | yes | yes, with gain 1.0 and 4 warm passes (M3) | groups and forwards the request |
| Per-degree sun, clouds, wind | no API | no API | no API | no API |

### Default conditions

| Setting | Default | Notes |
|---|---|---|
| `time_of_day` | `"day"` | constructor default and server `--time` default |
| `rain` | `0.0` | clamped to 0–1 by the server |
| `night` factor | `0` | derived from the preset: 0, 0.05, 0.55, 1 |
| `RainyDay` / `RainyNight` rain | `0.8` | the two class presets |
| `weather_time.py` settle | 60 ticks | 3 simulated seconds at 0.05 s; example value, not an API default |
| Drying after rain | a few simulated seconds | browser wetness is damped; tick to advance it |
| Invalid `time_of_day` | `bad_weather` | exact, case-sensitive match |

### Warnings

::: warning Rain is visual only
`rain` does not change friction, following distance, walker speed or signal timing. A "rain" dataset differs in
appearance, not in the simulation's behaviour.
:::

::: warning Omniverse night is not a pixel match for the browser or Unreal
M3 applies the four presets and real night lights, but the dome scalar was fitted on one view, the beams are a uniform
28° cone rather than the browser's photometric wedge, and daylight/night ordering passes on that view by construction
for dusk. Check the renderer's `env applied` line and the captured frame before recording a tier that depends on
dusk/night; the look is credible, not a proven reproduction. Rain is parsed but not drawn on Omniverse or Unreal.
:::

::: warning Startup names are not validated
`--time` is passed through to the page. A typo can produce a frame without a sky preset. `set_weather()` validates,
but it runs later.
:::

## Where to go next

- [Python API: client and world](/reference/python-api/client-and-world) for `WeatherParameters`, `WorldSettings` and
  the `env` timing fields.
- [Command lines and environment](/reference/cli-and-env) for `--time` and `VALDRADA_*` variables.
- [The render protocol](/reference/render-protocol) for the `env` block a renderer receives.
- [Rendering clients](/explanation/rendering-clients) for which client owns which look.
- [Omniverse status and risks](/explanation/omniverse-status-and-risks) for the M3 acceptance and its unguarded edges.
- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth) for the capture loop that a weather
  change must be followed by.
