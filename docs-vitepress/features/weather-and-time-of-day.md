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
project's page renderer, not Valdrada's Omniverse client; the Omniverse gap is shown below the fold.*

## General features

**`WeatherParameters(time_of_day="day", rain=0.0)`**
The whole weather control surface. It is a plain Python value object with two attributes and no validation in the
constructor; the server validates `time_of_day` when `set_weather` is called. `rain` is converted to `float`.

**`time_of_day`**
A string, one of `day`, `golden`, `dusk` or `night`. Default `"day"`. The comparison is exact and case-sensitive. An
unknown value makes `set_weather` raise `ValdradaError('bad_weather')` and leaves the previous weather in force. Each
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
necessarily what a particular renderer draws: Omniverse, for example, reports the new time of day but still draws its
single daylight stage (M3).

**Night factor**
A derived scalar, not a separate API field: `day` 0, `golden` 0.05, `dusk` 0.55, `night` 1. The browser renderer uses
it for lit windows and lamp heads and applies the preset's own exposure; the Unreal client writes it into
`MPC_r1c.Night`, which drives lit windows, lamp heads and headlamps. It is also the `env.night` number a renderer receives.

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
entire public weather API. Extra look fields (`fog`, `atmosphere`, `aerial`, `film`, `sun`) exist only in the render
protocol's replayed-take `env` block; the Unreal client applies them, the Omniverse client does not.

## The four presets, and rain

### Day, golden, dusk and night

The preset table is fixed in `client/src/world/sky.js`; the Unreal client uses the same elevations and azimuths and
its own exposure scale (the `exposure` column below is the page preset; Unreal rescales it). The numbers below are the
ones a script can reason about.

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
import valdrada
from valdrada import WeatherParameters

with valdrada.Client("127.0.0.1", 2000) as client:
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
| Omniverse `valdrada_omni` | **not applied (M3)** | **not drawn (M3)** | one daylight static stage; `set_weather` changes the core's answer, not the image |
| Headless core, no renderer | stored only | stored only | no pixels; useful for checking the decision and driving a renderer later |

The Omniverse row is the honest gap. `kit_host.py` logs the hello's `time_of_day`, `night` and `rain`, and
`actors.py` stores the state's `env`, but nothing writes the sun, sky, exposure or materials. The four presets, night
emission and the moon/cloud extras are M3 work; the parity table records them as **MISSING**.

![Weather decisions and what each renderer applies](/diagrams/feat-weather-and-time-of-day-backends.svg)

*The whole path of one call: the two fields, the core's validation and `env`, and the three renderer answers. The
green row applies both time and rain, the orange row applies the four presets but not rain, and the red row stores the
values without applying either. The preset table at the bottom is the data behind `sky.apply`.*

![A daylight frame from our Omniverse client](/img/feat/weather-and-time-of-day-omniverse-day.jpg)

*`out/showcase/rgb_1.png`, view 1 of the 2026-12-05 showcase run (core port 2012, Omniverse Kit, 1280 × 720). Look at
the hard daylight shadows and the blue sky: this is the only look the Omniverse client serves today. A script can call
`world.set_weather(time_of_day="night")` against this backend and `get_weather()` will answer `night`, but this image
will not change. That is the M3 gap, not a script error.*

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
from valdrada import WeatherParameters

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

**Pixels did not change on Omniverse.** Expected until M3. Check `renderer.log` for the hello line
`env time_of_day=... night=... rain=...`; `kit_host.py` logs it and then does not use it. Do not spend time on the
script.

**Rain is missing on Unreal.** Also expected: the Unreal client applies the time-of-day presets and night materials,
but it does not draw rain (`docs/ue-client.md`). Rain is a browser-renderer feature today.

**Streets are still wet after `rain=0`.** Wetness is damped, not switched. Tick the world; a synchronous client that
stops calling `tick()` stops drying. `weather_time.py` uses 200 extra ticks after restoring the weather.

**`bad_weather`.** The name was not exactly `day`, `golden`, `dusk` or `night`. The constructor accepts any string;
the error comes from `set_weather`. The previous weather stays in force.

**A dark or broken first frame after `--time`.** The startup flag is not validated. If the page receives an unknown
name, its sky has no preset for it. Use one of the four documented strings, or set the condition with
`set_weather()` after connecting.

**The image is dark but not night.** Check which preset is actually reported, then the renderer's exposure path: the
Unreal client uses the preset's exposure and the browser renderer meters the frame. On Omniverse the exposure request
is parsed and ignored, so this is another M3 symptom rather than a weather setting.

## Limits and availability

### What is served

| Capability | Browser three.js | Unreal 5 | Omniverse | Headless core |
|---|---|---|---|---|
| Four time-of-day presets | yes | yes | no (M3) | stores the name |
| Night windows/lamp heads | yes | yes | no (M3) | night factor only |
| Rain particles / wet streets | yes | no | no | stores the scalar |
| Fog, atmosphere, aerial, film from a take | page look | yes | no | pass-through |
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

::: warning The Omniverse gap is a product gap
`set_weather()` is a one-line call that silently does nothing visible on Omniverse. If a dataset tier depends on
dusk or night, it cannot be produced on that backend until M3; check the renderer's look before recording.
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
- [Omniverse status and risks](/explanation/omniverse-status-and-risks) for the M3 gap and its acceptance.
- [How to capture RGB, semantic and depth](/how-to/capture-rgb-semantic-depth) for the capture loop that a weather
  change must be followed by.
