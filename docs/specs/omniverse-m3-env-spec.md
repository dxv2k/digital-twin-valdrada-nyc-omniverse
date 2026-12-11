# Omniverse M3 environment contract

Status: implementation contract for milestone M3 ("environment") of the Omniverse renderer client
(`tools/usd/omniverse/valdrada_omni/`). Owner decisions of 2026-12-07 are binding: **ACES** tone mapping
(no AgX LUT), **rain stays undrawn**, weather is whatever the core sends, the four presets are
`day | golden | dusk | night` and are computed from the core's `env` with Unreal's sun table, one sky
dome per preset, night emission (lit windows, street lamps, vehicle headlamps nearest the camera) and
per-camera exposure that ports Unreal's metering (EV toward the day's key from the previous RGB
readback, clamped; auto/manual/compensation).

This document is derived from code. Where a Kit setting name or a unit conversion could not be
verified without a running Kit 106.5, it is marked **[INFERENCE]** and carries the verification step
that closes it (normally `check_m3`, section 7).

Implementation status (2026-12-11): built and measured on Kit (`README_M3.md`). `check_m3.py` reads 47 passed / 0 failed /
3 skipped on the final code (a dev-session run, not a cold start; the cold runs of 2026-12-10 read 44 / 2 / 3). Where this
contract and the shipped values differ, the shipped values win: the dome scalars are golden 0.25 and dusk 0.18 (section 5.3
and 5.7), the mean-luma ordering of check 2 is the median ordering plus a full-frame mean for the sunlit presets and a
Y < 100 mean for dusk > night (section 7.2), and a replay's `fog`, `aerial` and `atmosphere` are applied as extinction
rather than logged and ignored (section 8, item 7; `README_M3.md` 8.3). The numbered unknowns in section 8 are the design-time
list; their measured answers are in `README_M3.md`.

Source paths are abbreviated as in `docs/specs/omniverse-ue5-parity.md`:

- `core/render.mjs` = `core/api/render.mjs`
- `UEClient.cpp` = `ue_client/ValdradaUE/Plugins/ValdradaRender/Source/ValdradaRender/Private/ValdradaClient.cpp`
- `UECapture.cpp` = `.../Private/ValdradaCapture.cpp`
- `OV/…` = `tools/usd/omniverse/valdrada_omni/…`

The authoritative documents this spec implements are `docs/specs/omniverse-renderer-proposal.md`
sections 8.2/M3 (line 370) and 6 (line 311), `docs/specs/omniverse-ue5-parity.md` rows 10, 42-47, 64, 67,
and `docs-vitepress/explanation/conversion/environment-and-labels.md`.

---

## 1. The core's `env` object

### 1.1 Fields

The core builds one small object per state and sends it verbatim. There is no sun vector, sky texture,
exposure, fog, cloud or wetness in it ([env], `core/render.mjs:349-351`):

```js
function env() {
  return { time_of_day: sky.mode, night: W.ENV.night ? +W.ENV.night.value.toFixed(4) : 0,
           rain: weather.rain || 0, clock: +W.ENV.time.value.toFixed(6) };
}
```

| field | type | range / values | default | source | notes |
|---|---|---|---|---|---|
| `time_of_day` | string enum | `day`, `golden`, `dusk`, `night` | `day` (`--time day`, `tools/core/serve.mjs:27`; page `sky.apply('day')`, `client/src/world/sky.js:554`) | `sky.mode` | The preset **name only**. It carries no sun, colour or exposure. |
| `night` | number | `0 … 1`; the four presets send exactly `0 / 0.05 / 0.55 / 1` (`core/sim/world.mjs:24`, `core/api/session.mjs:100`) | `0` when the page has no `ENV.night`; the core session is created with `NIGHT_OF[time]` (`core/api/session.mjs:69`) | `W.ENV.night.value`, rounded to 4 dp | The single scalar for night emission (windows, lamps, headlamps). It is **independent of `time_of_day`**: the page's HDRI path can set it from an HDRI's luminance while the preset name stays (`client/src/world/sky.js:391`). Renderers must use the value sent, never derive it from the name. |
| `rain` | number | `0 … 1` | `0` | `weather.rain`: in the core session this is the stub `{rain: 0, set}` (`core/api/session.mjs:101`) written by the same bridge handler; the page's own copy is `GFX.rain` (`client/src/world/weather.js:31`) | Set only through the `world.set_weather` API (section 1.4). Owner decision: **not drawn** on Omniverse (section 6). |
| `clock` | number | seconds, `>= 0`, unbounded; rounded 6 dp | `0` | `W.ENV.time.value`, advanced by `dt` every step (`core/sim/world.mjs:62,76`) | Shared shader clock for water/boats/fountains. No renderer evaluates it today (`docs/specs/omniverse-ue5-parity.md` row 47); M3 ignores it. |

Rounding means a `night` change smaller than `1e-4` is invisible (the same quantisation Unreal uses
before applying, `UEClient.cpp:421`).

### 1.2 Where and when it is sent

- **Handshake answer**: `render.hello` → `result.env` (`core/render.mjs:495`). This is the first env a
  renderer sees; a replay also repeats its extra look fields (section 1.6) in every state.
- **Every state**: `render.state` carries `env: env()` (`core/render.mjs:390`). States are sent after
  every step; dt = 0 frames (idle, `world.wait_until_loaded`) are coalesced to at most one per
  `IDLE_STATE_MS = 100` ms (`core/render.mjs:29,374-375`).
- **Capture messages do not carry env** (`core/render.mjs:449`). A renderer therefore applies env on
  hello and on every state, independently of when it captures.
- The protocol's own description is `docs/specs/render-protocol.md:65,78-80`.

### 1.3 The four presets (core/page values)

The preset rows live in the browser (`client/src/world/sky.js:58-129`); the core mirrors only the night
factor (`core/sim/world.mjs:24`):

| preset | `night` | page `expo` | page fog | page `env` (IBL) | sun key (`sun` multiplier) |
|---|---|---|---|---|---|
| `day` | 0 | 0.62 | `0xcfd8e2`, 0.000095 | 0.14 | 2.5 |
| `golden` | 0.05 | 0.76 | `0xe2b98e`, 0.00013 | 0.20 | 4.0 |
| `dusk` | 0.55 | 0.74 | `0x39394e`, 0.00014 | 0.16 | 1.0 |
| `night` | 1.0 | 0.95 | `0x07090f`, 0.00012 | 0.08 | 1.0 |

Elevation/azimuth are in section 2.3. The page's `expo` is **not** the Unreal exposure: Unreal uses
`phys_light.json`'s exposure (`1.0 / 1.2414 / 1.4 / 1.5523`) because its film curve differs
(`docs-vitepress/explanation/conversion/environment-and-labels.md:39`,
`client/tools/ar34/export/phys_light.json`). Kit uses the Unreal table (section 5).

### 1.4 `world.set_weather` (the only env setter)

Client-side API handler (`client/src/api/bridge.js:1188-1193`):

```js
'world.set_weather': (p) => {
  if (p.time_of_day) { need(['day','golden','dusk','night'].includes(p.time_of_day), 'bad_weather', ...); sky.apply(p.time_of_day); }
  if (p.rain !== undefined && weather) { rainSet = clamp(+p.rain, 0, 1); weather.set(rainSet); }
  return { time_of_day: sky.mode, rain: rainSet };
},
'world.get_weather': () => ({ time_of_day: sky.mode, rain: rainSet }),
```

Rules that renderers observe through `env`:

- An unknown `time_of_day` is rejected with code `bad_weather`; nothing changes. Missing
  `time_of_day` leaves the preset alone; missing `rain` leaves rain alone.
- `rain` is coerced with `+v` and clamped to `0..1`; `NaN` is not filtered (a note for tests, not a
  renderer rule).
- Setting `time_of_day` changes the preset, which changes `night` to the preset's value; rain is a
  separate value and is preserved. There is no combined weather state, no wetness and no cloud value
  in the API.
- The RGB camera blueprint carries the exposure attributes (`client/src/api/bridge.js:103,357-360`),
  not the world: `exposure_mode` (`auto` default, or `manual`) and `exposure_compensation` (EV,
  default 0). They reach a renderer only in a `render.capture` message (`client/src/api/bridge.js:789`,
  `core/render.mjs:449`).

### 1.5 Ordering and override rules

For the live core the rule is trivial: **there is nothing to override**. `env` has no sun, exposure,
dome, fog or cloud field. A renderer owns all look parameters and derives them from `time_of_day`,
`night` and `rain`.

For a replay (`tools/core/replay.mjs`, section 1.6) Unreal defines the ordering, and Kit must match it:

1. **Preset first.** On a `time_of_day` change, the preset repositions/colours the sun, hides or shows
   it, sets the preset base exposure and night, recaptures the sky and re-seats the emission factor
   (`UEClient.cpp:399-429`).
2. **Night second**, if `|night - last| > 1e-4`; it is applied even when the preset did not change
   (`UEClient.cpp:421-429`).
3. **Look overrides last.** `env.sun`, `env.film`, `env.fog`, `env.aerial`, `env.atmosphere` and
   `env.skylight_realtime` are serialised into a key; the block is applied only when the key changed
   **or** the preset changed (force) (`UEClient.cpp:430,448-459`). They therefore win over the preset.
   An empty look block returns immediately, so overrides persist across states that omit them.
4. A `film.Expo` override replaces the preset's base exposure (`UEClient.cpp:485`) and survives until
   the next preset change (which resets it at line 416).
5. **Manual exposure does not override the preset base.** Per-camera `exposure.mode = manual` sets the
   metered EV to 0 only (`EV = (auto ? K.EV : 0) + compensation`, `UECapture.cpp:435`); the preset's
   base exposure still multiplies the result (`Expo = PresetExpo * 2^EV`, line 436). Compensation is
   added in both modes.

The replay sender puts the look block in **every** state (`tools/core/replay.mjs:288-294,379`), so in
practice a preset change re-applies the preset and then the same take look over it, and repeated states
with an unchanged look are no-ops.

### 1.6 Replay-only env extras

`tools/core/replay.mjs:95-118` harvests a take's light and sends it in the hello (and every state):

| field | type | source / default | Unreal meaning |
|---|---|---|---|
| `sun` | object | `{ dir: [x,y,z] (toward the sun, core frame), intensity: number, color: [r,g,b] (linear) }`; `intensity` = the take's directional lights summed, default 3; `color` = `0.5 + 0.5*c` of the harvested sun colour | overrides preset sun direction/intensity/colour; visibility from `dir[1]` (`UEClient.cpp:464-473`) |
| `film` | object | `{ Expo, Sat, Con, Blk, Wht, Hi, Warm, TintG, Vig, Grain }`, `Expo` = `phys_light.json` exposure for the time of day | scalar parameters of the film material; `Expo` replaces the preset base (`UEClient.cpp:477-488`) |
| `fog` | object | only with `--fog`: `{ density, falloff, max_opacity, cutoff_m, inscatter: [r,g,b], volumetric: bool, vol_distance_m }` (defaults density 0.0025, falloff 0.12, max_opacity 0.45, cutoff 12000, vol 350) | exponential height fog (`UEClient.cpp:489-517`) |
| `aerial` | object | `{ scale, start_km }` (1.0, 6.0) | aerial-perspective distance scale and start depth (`UEClient.cpp:527-532`) |
| `atmosphere` | object | optional with `--atmo`: `{ rayleigh, mie, mie_absorption, mie_g, multi_scattering, ground_albedo: [r,g,b] }` | scales against the engine defaults (`UEClient.cpp:533-546`) |
| `skylight_realtime` | bool | `false` with `--sky-once` | whether the sky light capture is real-time (`UEClient.cpp:518-526`) |

`clock` stays the only time field; replay overrides it per frame (`tools/core/replay.mjs:379`).

### 1.7 What the core never sends

No sun direction, no sky texture/dome, no exposure or EV, no tone-mapping curve, no fog, no clouds, no
wetness, no street-lamp or window state. Lamp bytes for vehicles are actor data (ATRK), not env
(`core/tracks/recorder.mjs:11,86-93`). Omni's material/lamp update must be derived from `night`.

---

## 2. Unreal's handling (reference semantics)

### 2.1 Actors it builds at startup

`SetupEnvironment` (`UEClient.cpp:298-390`) creates:

- **Sun**: movable `ADirectionalLight`, atmosphere sun light, shadows, `LightSourceAngle = 0.53°`,
  cloud shadows 0.8/1.0, shadows on clouds (`UEClient.cpp:302-316`).
- **Moon**: movable directional, atmosphere sun index 1, no shadows, intensity 0.04, colour
  `FColor(200,215,255)`, fixed direction `Valdrada::Dir(-0.35,-0.6,0.72)`, hidden by default
  (`UEClient.cpp:317-330`). It is shown when the sun is below the horizon (`UEClient.cpp:415,470`).
- **SkyAtmosphere** with aerial-perspective scale 0.25 (`UEClient.cpp:331-333`).
- **VolumetricCloud** with `m_SimpleVolumetricCloud_Inst` (`UEClient.cpp:334-337`).
- **SkyLight**: movable, `SLS_CapturedScene`, real-time capture, lower hemisphere not black, intensity
  1 (`UEClient.cpp:338-347`).
- **Film post-process volume**: manual exposure (no UE eye adaptation), exposure bias 0, physical
  camera exposure off, no motion blur/grain/vignette/flares, local-exposure contrast 1, Lumen final
  gather/scene detail/scene lighting/reflection quality 2, max trace distance 20000, Lumen reflections
  (`UEClient.cpp:349-383`). `M_bx_film` is blended at weight 1 with `Expo = 1`; the material replaces
  UE's tonemapper (the page's AgX at its exposure) — Kit's equivalent is ACES (owner decision).
- `MPC_r1c` is loaded for the night factor (`UEClient.cpp:384`), and a synthetic `env` of
  `{time_of_day: "day", night: 0}` is applied once (`UEClient.cpp:385-388`).

### 2.2 `ApplyEnv`

`UEClient.cpp:391-433`. It reads `time_of_day` and `night`, then:

- on a preset change (`Tod != TimeOfDay`):
  - `T = TimeOfDayOf(Tod)`; direction, intensity, colour, visibility from the table (section 2.3);
  - `PresetExpo = T.Expo` and `M_bx_film.Expo = PresetExpo`;
  - `RecaptureSky()`;
  - logs `time of day %s: sun %.0f / %.0f deg`.
- if `|night - NightValue| > 1e-4`: writes `MPC_r1c.Night` (lit windows, lamps, headlamps)
  (`UEClient.cpp:421-429`).
- always ends with `ApplyEnvLook(Env, Tod != LastLookTod)` and stores `LastLookTod`
  (`UEClient.cpp:430-431`).

An unknown `time_of_day` moves the sun to the **day** row (`TimeOfDayOf` falls back to
`TimesOfDay[0]`, `UEClient.cpp:51-55`) while keeping the unknown string and applying the sent `night`.

### 2.3 Sun table (exact)

`UEClient.cpp:44-49`:

```cpp
struct FTimeOfDay { const TCHAR* Name; double Elev, Azim, SunK, Expo; };
const FTimeOfDay TimesOfDay[] = {
  { TEXT("day"),    42, 128, 2.5, 1.0    },
  { TEXT("golden"), 15, 205, 4.0, 1.2414 },
  { TEXT("dusk"),   -3, 262, 1.0, 1.4    },
  { TEXT("night"), -14, 280, 1.0, 1.5523 },
};
```

Derived quantities (computed here; the formulas are lines 401-415):

- `el = radians(Elev)`, `az = radians(Azim)`
- `ToSun = (cos el * sin az, sin el, -cos el * cos az)` — direction **toward** the sun in the core/page
  frame. The light travels `-ToSun`.
- `SunK`-scaled key `f = 3.4 * sqrt(max(sin el, 0)) * SunK` (UE lux).
- colour: golden `(1.0, 0.86, 0.70)`, every other preset `(1.0, 0.97, 0.93)` (linear); the atmosphere
  colours it further. No colour temperature is used: Unreal sets a linear colour and Kit sets
  `enableColorTemperature = false`, so the table is colour, not CCT.
- visible when `Elev > -1`; the moon takes over otherwise.

| preset | elev° | azim° | `ToSun` (x,y,z) | SunK | UE Expo | UE lux `f` | colour (linear) | visible |
|---|---|---|---|---|---|---|---|---|
| day | 42 | 128 | (0.5856, 0.6691, 0.4575) | 2.5 | 1.0 | 6.953 | (1.00, 0.97, 0.93) | yes |
| golden | 15 | 205 | (−0.4082, 0.2588, 0.8754) | 4.0 | 1.2414 | 6.919 | (1.00, 0.86, 0.70) | yes |
| dusk | −3 | 262 | (−0.9889, −0.0523, 0.1390) | 1.0 | 1.4 | 0.000 | (1.00, 0.97, 0.93) | no (moon) |
| night | −14 | 280 | (−0.9556, −0.2419, −0.1685) | 1.0 | 1.5523 | 0.000 | (1.00, 0.97, 0.93) | no (moon) |

`3.4*sqrt(sin el)*SunK` is the same formula the page uses for its key light
(`client/src/world/sky.js:613`); `SunK` is the page's `sun` multiplier (`sky.js:22`).

Sky, ambient and fog per preset, for the numeric table's completeness:

| preset | page `env` (IBL) | page hemi | page bounce `bnc` | page `skyGain` | page fog colour / density | UE sky light / atmosphere | UE fog |
|---|---|---|---|---|---|---|---|
| day | 0.14 | 0.80 | 1.5 | 0.55 | `0xcfd8e2` / 0.000095 | SkyLight 1.0; aerial 0.25 | none |
| golden | 0.20 | 0.60 | 0.9 | 0.7 | `0xe2b98e` / 0.00013 | SkyLight 1.0; aerial 0.25 | none |
| dusk | 0.16 | 0.48 | 1.0 | 0.9 | `0x39394e` / 0.00014 | SkyLight 1.0; aerial 0.25 | none |
| night | 0.08 | 0.22 | 0 | 1.0 | `0x07090f` / 0.00012 | SkyLight 1.0; aerial 0.25 | none |

(The page's hemi/bounce/fog are the browser rig, `sky.js:614-617,619-632,747-751`; Unreal has no
per-preset values for them — its atmosphere, cloud actor and sky light are constant and react to the
sun's position. Kit's equivalent is the per-preset dome of section 5.3.)

### 2.4 `ApplyEnvLook` (replay extras)

`UEClient.cpp:448-547`. Key/force logic is section 1.5. Fields:

| field | applied to | exact mapping |
|---|---|---|
| `sun.dir` | sun rotation | `Dir(-d)` (light travels the other way); moon visible if `d[1] < -0.02`, sun visible if `d[1] > -0.02` |
| `sun.intensity` | sun intensity | set directly (UE lux) |
| `sun.color` | sun colour | linear RGB, set directly |
| `film.*` | `FilmMID` and every camera's film MID | each key is a scalar parameter name; `Expo` also sets `PresetExpo`; resets each camera's `LastExpo` |
| `fog.density/falloff/max_opacity` | exponential height fog | set directly |
| `fog.cutoff_m` | fog cutoff | `m * 100` (UE cm) |
| `fog.inscatter` | inscattering luminance | linear RGB |
| `fog.volumetric`, `vol_distance_m` | volumetric fog | bool; distance `* 100`; start distance 0, scattering distribution 0.6, albedo 235, extinction 1 |
| `skylight_realtime` | sky light | `SetRealTimeCapture` + `RecaptureSky` |
| `aerial.scale`, `aerial.start_km` | sky atmosphere | aerial perspective view distance scale; start depth (km) |
| `atmosphere.rayleigh/mie/mie_absorption` | sky atmosphere | component default scale `* value` |
| `atmosphere.mie_g`, `multi_scattering` | sky atmosphere | anisotropy; multi-scattering factor |
| `atmosphere.ground_albedo` | sky atmosphere | linear RGB → `FColor` |

### 2.5 Night emission

`MPC_r1c.Night` is the only night input (`UEClient.cpp:421-429`). The city materials read it for lit
windows, lamp heads and headlamps (`docs-vitepress/explanation/conversion/environment-and-labels.md:42-44,80-84`).
Vehicles additionally carry the ATRK lamp byte into `M_client_lamp` as an instance float; the material
selects lamp roles (head, tail, brake, blinkers, siren) per vertex (`ValdradaActors.cpp:88,237-248`,
`UEClient.cpp:102`). Unreal draws every vehicle's lamp emission; it has no distance culling for it
(the nearest-camera rule in the browser applies to real lights, section 3.3).

### 2.6 Per-camera exposure and metering (exact algorithm)

Request (`UECapture.cpp:70-75`):

```cpp
if (C->TryGetObjectField(TEXT("exposure"), Ex)) {
  if ((*Ex)->TryGetStringField(TEXT("mode"), Mode)) J.bAutoExposure = Mode != TEXT("manual");
  if ((*Ex)->TryGetNumberField(TEXT("compensation"), Comp)) J.ExposureComp = float(Comp);
}
```

Default is `auto`, compensation 0 (`core/render.mjs:449`). Cameras are keyed by
`sensors + width x height + mode` (`UECapture.cpp:67`), so each sensor group owns its EV.

Applying (`UECapture.cpp:432-440`):

```
EV      = (auto ? K.EV : 0) + compensation
Expo    = PresetExpo * 2^EV
set M_bx_film.Expo = Expo     (skipped when unchanged)
```

Metering (`UECapture.cpp:442-462`), on the RGB just read (after the image is copied, line 316; after
each warm frame on a cut, lines 243-247):

```
sample every 4th pixel (I += 4)
luma8   = min(255, (54*R + 183*G + 19*B) >> 8)        // integer Rec.709 on sRGB bytes
hist[luma8]++
N       = number of sampled pixels
median  = the first bin where cumulative*2 >= N
M       = max(1, median) / 255
key     = KeyOf(TimeOfDay)                             // table below
step    = clamp(0.75 * 2.2 * log2(key.Median / M), -2, +2)   // 1.65 * log2(key/M)
K.EV    = clamp(K.EV + step, key.MinEV, key.MaxEV)
```

| preset | key median | min EV | max EV |
|---|---|---|---|
| day | 0.15 | −2.0 | +3.0 |
| golden | 0.13 | −2.0 | +2.5 |
| dusk | 0.09 | −1.5 | +2.0 |
| night | 0.06 | −1.0 | +1.5 |

(`UECapture.cpp:422-430`.) The source is the previous display-referred RGB readback (the target is
`SCS_FinalColorLDR`/sRGB, `UECapture.cpp:119-120`); no histogram of the HDR buffer and no engine eye
adaptation are used (manual exposure is forced on the post process, `UECapture.cpp:193-197`). The
initial `K.EV` is 0. On a cut (`>3 m` or `>10°`, `UECapture.cpp:78-79`) every warm frame is metered;
otherwise the last image's metering carries over. The timing block reports
`exposure_ev = (auto ? K.EV : 0) + compensation` (line 315) — **this excludes the preset base**.

### 2.7 Convergence

Writing `e = log2(key/M)` (the EV the image is short by), the update is
`e_{n+1} = e_n - clamp(1.65 e_n, -2, 2)`, i.e. a geometric decay of `0.65` per metered capture, with the
first step clamped to 2 EV. From a 3 EV error: `3 → 1 → -0.65 → 0.4225 → -0.2746 → 0.1785 → -0.1160 →
0.0754 → -0.0490` — within 0.05 EV on tick 8. This is the "auto exposure converges within 10 ticks"
acceptance criterion (section 7).

---

## 3. The browser client (reference where Unreal is silent)

### 3.1 Presets and the lighting rig

`client/src/world/sky.js:58-129, 550-760`:

- sun elevation/azimuth per preset with optional `GFX.sunElev/sunAzim` offsets (`sky.js:562-566`);
- `sunDir = (cos el sin az, sin el, -cos el cos az)` (`sky.js:573`);
- `trans = sqrt(max(sin el, 0))`; sun colour = `WARM(0xffb072) → COOL(0xfffcf7)` lerped by
  `clamp(trans*1.3 - sunWarmth - p.sunW)` (`sky.js:582-586`);
- key light intensity `3.4 * trans * sun` (`sky.js:613`);
- hemisphere colour/intensity day `0x9db9de / 0.80`, night `0x202a3c / 0.22`, golden `0x8aa9d8 / 0.6`,
  dusk preset default `0x9db9de / 0.48` (`sky.js:614-617`; only `day`/`golden` declare `hemi`);
- urban bounce `0.62 * trans * (1-night) * bnc` (`sky.js:619-632`);
- environment intensity `scene.environmentIntensity = env` per preset (`sky.js:760`);
- fog colour/density per preset (`sky.js:750-751`); exposure `renderer.toneMappingExposure = expo`
  (`sky.js:752`);
- night ambient: hemi gets `N11_SKYGLOW*nAmb`, bounce gets `N11_STREET*nAmb`, both divided by their
  colour's luminance, fog redirected to `nFog` (`sky.js:652-692`). Constants: `N11_STREET = 0.25`,
  `N11_SKYGLOW = 0.21` (`sky.js:231-232`); glow colours `GLOW_LOW (0.062,0.048,0.038)`,
  `GLOW_HIGH (0.0125,0.0135,0.0178)` (`client/src/world/night11.js:94-102`).

### 3.2 Tone mapping and auto exposure

Default is ACES `THREE.ACESFilmicToneMapping` with exposure 0.74 (`client/src/core/engine.js:1360-1361`,
`client/src/world/weather.js:71`); the saved graphics settings override it to AgX (`sky.js:142`). Owner
decision for Omniverse: **ACES, no AgX**.

The browser meter (not the port target, but the source of the "key of the day" idea) samples a 32×32
log-luma quad every 8th frame, sky-weighted:
`want = clamp(expoTarget / avg, min 0.70, max 1.35)`, `autoExpo += (want-autoExpo) * rate`
(`client/src/core/engine.js:1790,1824-1847`). Day-only AE35 uses floor 0.35, strength 1.0, rate 0.25
(`client/src/world/sky.js:44,720-724`); elsewhere floor 0.70, rate 0.06. Target
`GFX.autoExpoTarget = 0.20` scaled by the preset's `expoK` (`client/src/world/weather.js:329-331`).

### 3.3 Street lamps and vehicle headlamps

- Fixtures (`client/src/world/night11.js:55-61`): `led3000 0xffdcb6 / 245 cd / 56 m`,
  `led4000 0xffeddc / 275 cd / 60 m`, `hps2000 0xffb972 / 185 cd / 46 m`, park `acorn3000` 60 cd;
  split 62/26/12 % by `h2(x,z,5.13)` (`night11.js:55-89`). Head radiance `[3.40,2.60,1.55]`,
  halo `[0.100,0.070,0.042]` for the 3000 K row.
- The lit-material budget is the nearest `CL_N = 64` lamps (`client/src/world/cityLamps.js:35`); lamps
  switch on at `LAMPS_ON = 0.06` (`cityLamps.js:71`), intensity `cd * gain * night * weight`
  (`cityLamps.js:231,244`). The camera altitude drives `lampBounceK` from 0.9 (low) to 0.35 (high)
  (`cityLamps.js:170`).
- Headlamps: 12 real beams on the nearest cars, held while within the nearest 24 and 180 m
  (`client/src/sim/carlights.js:16-18,105-128`); the beam axis sits 1.2° below the horizon
  (`client/src/sim/headlamps.js:19-20`). Lamp lens emission itself is per-vehicle and not distance
  culled.

### 3.4 Lit windows (occupancy, colours)

`client/src/world/materials.js:2036-2065` (N11):

```
litN     = smoothstep(night, 0.15, 0.60)
litFrac  = residential ? mix(0.20, 0.44, litN) : mix(0.42, 0.56, litN)
lit      = step(1 - litFrac, id3)          // per-room hash
lightCol = warm  mix((1.0,0.72,0.27),(1.0,0.89,0.61), h)   for id2 < 0.88
           cool  mix((0.87,0.91,1.0),(0.62,0.71,1.0), h)   otherwise
room    *= 0.22*(1-night) + glowS*1.4 + 0.03
```

Lit fractions by preset: day 0.20/0.42 (but `night=0` so the emissive is off), golden same, dusk
0.4318/0.5552, night 0.44/0.56. `12 %` of rooms drift on/off over minutes (`materials.js:2054-2058`);
M3 bakes a static pattern (deterministic; noted in section 8).

### 3.5 Weather

`client/src/world/weather.js`:

- `rain` damps into `ENV.wet`, precipitation implies cloud cover, dims the sun and bounce, thickens the
  fog (`weather.js:237-292,329-350`). The core never sends wetness/cloud/fog; only `rain`.
- At night, the street bounce is reloaded with street lighting and stops dimming with the sun
  (`weather.js:305-318`). This is why Kit's night ambient must come from the dome/lamp lights, not a
  dimmed sun.

---

## 4. The Omniverse side today

### 4.1 `scene.setup_look` (one-shot, hard-coded)

`OV/scene.py:499-566`:

- `/Sky` is deactivated (usd-core dome ignored by RTX), and Kit creates `/Env` (`DomeLight`) with
  `inputs:intensity = 1500` (`scene.py:511-515`).
- The one sky EXR `out/usd/sky/partly_cloudy_clamped.exr` is set as a latlong texture
  (`scene.py:517-520`); if absent, a plain dome at intensity 2.0 (`scene.py:521-524`); dome colour
  `(1.0, 0.93, 0.82)` (`scene.py:525`).
- `/Sun` is overwritten: intensity 3.0, **exposure 8.3** (so effective `3 * 2^8.3 = 945.5`), angle
  1.2°, colour `(1.0, 0.92, 0.80)` (`scene.py:527-534`). Rotation is what `compose_scene.py` wrote,
  `RotateXYZ(-50, 30, 0)` (`tools/usd/compose_scene.py:54-55`).
- RTX settings: `/rtx/post/tonemap/op = 6` (ACES), AO on 150 m, fog off, `/rtx/post/aa/op = 0`,
  `/rtx/post/dlss/execMode = 0` (`scene.py:538-545`).
- It runs **once** at startup (`OV/kit_host.py:482`); nothing re-applies it per env.
- The sky EXR is built by `tools/usd/hdr_to_exr.py` from
  `client/public/textures/hdri/kloofendal_48d_partly_cloudy_puresky.hdr`, resized to 2048×1024 and
  hard-clamped at 20 (`hdr_to_exr.py:21-30`). Measured content of the current file: mean 0.373,
  median 0.244, p95 0.990, max 20.0 (host EXR read). Only this one file exists in `out/usd/sky/`.

### 4.2 `kit_host` and `actors`

- `kit_host.on_hello` logs `time_of_day`, `night`, `rain` and nothing else (`OV/kit_host.py:93-95`).
- `ActorTable.apply_state` stores `state.env` in `self.env` (`OV/actors.py:386-389`); the diff carries
  it (`actors.py:380`). No consumer.
- `kit_host.on_state` draws actors, walkers and labels (`OV/kit_host.py:118-140`); no env hook.
- Vehicle lamp bytes already reach `writers.set_lamps`: head 7/6, tail 1.6/6, brake 6/6, blinkers 6/6,
  off 0.04 of the prototype colour (`OV/writers.py:36-88`), written to the `/Lamps/<Role>`
  `primvars:displayColor` (`writers.py:277-282,368-378`). The core lights `HEAD|TAIL` when
  `night > 0.35` (`core/tracks/recorder.mjs:86-87`), so headlamps already follow the night factor for
  pooled actors; the static `/Sim/Vehicles/*` demo prims have no `/Lamps` subtree and never light.

### 4.3 `capture.py`

- One camera prim on the session layer (`OV/capture.py:102-113`); one render product per size
  (`capture.py:121-141`); `rt_subframes` steps (`capture.py:243`), warm-up on a new product
  (`capture.py:504-510`), pose written per capture (`capture.py:512`).
- No exposure hook anywhere: the camera prim is never given exposure attributes, and the timing block
  has no `exposure_ev` (`capture.py:580-586`; parity row 64).
- RGB is read as final LDR pixels (`capture.py:528`), which is the right source for Unreal's meter.

### 4.4 The existing night-emission prototype

`tools/usd/night_windows.py` (M3 host-side, no Kit) already implements the three pieces:

1. **Window atlas**: bakes `fac_<family>_<bay>_<floor>_em.jpg` (512 px, sRGB, RGB) with the browser's
   night occupancy 0.44/0.56 and warm/cool room colours (`night_windows.py:68-80,125-192`), then
   authors one `UsdUVTexture` `Emissive` node per facade material and connects it to
   `PreviewSurface.inputs:emissiveColor` (`night_windows.py:312-334`). The day/night switch is that
   texture's `inputs:scale`: `(0,0,0,0)` by day, `(N,N,N,1)` at night (`night_windows.py:13,643-661`).
   `set_night()` is one attribute write per material, measured in milliseconds
   (`night_windows.py:643-661`).
2. **Street lamps**: one `SphereLight` per luminaire at the lamp-head offset, fixture-split colour,
   candela as intensity, radius 0.35, `treatAsPoint = false`, plus
   `valdrada:nightIntensity` / `valdrada:fixture` / `valdrada:range` (`night_windows.py:481-522`).
3. **Vehicle lamps**: documented as the existing `displayColor` primvar path
   (`night_windows.py:24-28`), which `writers.py` already writes.

This module is the source of truth for the Kit implementation; M3 wires it into `valdrada_omni`
(section 5.5) instead of re-inventing it.

### 4.5 Gaps this milestone closes

Parity rows 10, 42-44, 46-47, 67, 64: env parsed but not applied; one static sun/dome; no night
material layer; no replay look fields; no exposure.

---

## 5. Mapping to Kit/RTX

### 5.1 Summary of prims and settings

| purpose | Kit object / carb setting | value source |
|---|---|---|
| sun | `/Sun` `UsdLux.DistantLight`: `inputs:intensity`, `inputs:exposure = 0`, `inputs:angle = 0.53`, `inputs:color`, `inputs:enableColorTemperature = false`, orient op | section 5.2 |
| moon (optional) | `/Moon` `DistantLight`: intensity 5.44, angle 0.53, colour linear (0.576, 0.680, 1.0), no shadow | section 5.6 |
| sky dome | `/Env` `UsdLux.DomeLight`: `inputs:intensity = 1500`, `inputs:texture:file`, `inputs:texture:format = "latlong"`, `inputs:color = (1,1,1)`, orient rotation | section 5.3 |
| tone map | `/rtx/post/tonemap/op = 6` (ACES), `/rtx/post/tonemap/enabled = true`, `/rtx/post/tonemap/whitepoint = 6500`, `/rtx/post/tonemap/filmIso = 100` | verified (section 5.4) |
| per-camera exposure | `OmniRtxCameraExposureAPI_1` on the capture camera; `exposure` (float EV), `exposure:fStop = 1.0`, `exposure:iso = 100.0`, `exposure:responsivity = 1.0`, `exposure:time = 1.0` | section 5.4 |
| anti-aliasing | `/rtx/post/aa/op = 0`, `/rtx/post/dlss/execMode = 0` | unchanged (`scene.py:543-544`) |
| AO | `/rtx/ambientOcclusion/enabled = true`, `rayLength = 150` | unchanged (`scene.py:540-541`) |
| fog | `/rtx/fog/enabled = false` (live core sends no fog; replay extras optional) | `scene.py:542` |
| ambient floor | `/rtx/sceneDb/ambientLightIntensity` **[INFERENCE]**, `/rtx/sceneDb/ambientLightColor` | section 5.6 |
| night emission switch | each facade material's `Emissive` `inputs:scale = (N,N,N,1)`; lamp pool `inputs:intensity` | section 5.5 |

### 5.2 Sun: exact values and orientation

Set `inputs:exposure = 0` and put the whole intensity in `inputs:intensity`, in lux. The scale is
chosen so the **day** preset reproduces today's effective 945.5 lux (`3.0 * 2^8.3`,
`scene.py:530-531`):

```
I_kit(preset) = 136.0 * 3.4 * sqrt(max(sin(el), 0)) * SunK      // 136.0 = 945.5 / 6.953
```

| preset | intensity (lux) | angle | colour (linear) | visibility |
|---|---|---|---|---|
| day | 945.6 | 0.53° | (1.00, 0.97, 0.93) | visible |
| golden | 941.0 | 0.53° | (1.00, 0.86, 0.70) | visible |
| dusk | 0.0 | 0.53° | (1.00, 0.97, 0.93) | hidden |
| night | 0.0 | 0.53° | (1.00, 0.97, 0.93) | hidden |

Orientation: the light travels along local `-Z`; make local `+Z = ToSun`:

```python
from pxr import Gf, UsdGeom
ToSun = Gf.Vec3d(cos(el)*sin(az), sin(el), -cos(el)*cos(az))
q = Gf.Rotation(Gf.Vec3d(0, 0, 1), ToSun).GetQuat()
xf = UsdGeom.Xformable(sun_prim)
xf.ClearXformOpOrder()
xf.AddOrientOp().Set(Gf.Quatf(q))
```

`ToSun` per preset is the table in section 2.3. This replaces the hard-coded
`RotateXYZ(-50, 30, 0)` from `compose_scene.py:55`; `setup_look` must stop overwriting the rotation.

### 5.3 Dome per preset

The Kit dome is a latlong environment light; the sun disc in the EXR is clamped at 20, so the sun's
energy is carried by the `DistantLight` (same convention as today).

| preset | texture file | exists in `out/usd/sky/`? | intensity | rotation |
|---|---|---|---|---|
| day | `partly_cloudy_clamped.exr` (kloofendal partly cloudy, 2048×1024, clamp 20) | **yes** | 1500 | align brightest texel to azim 128° |
| golden | `golden_clamped.exr` from `client/public/textures/hdri/belfast_sunset_puresky.hdr` | no — build it | 1500 × 0.25 (first 0.7) | align to azim 205° |
| dusk | `dusk_clamped.exr` from `qwantani_dusk_2_puresky.hdr` | no — build it | 1500 × 0.18 (first 0.55, then 0.30) | align to azim 262° |
| night | `night_glow.exr`, generated (below) | no — build it | 1500 | none (azimuth-uniform) |

Build commands (extend `tools/usd/hdr_to_exr.py`, whose current single-source form is
`hdr_to_exr.py:21-30`):

```
uv run --no-config --no-project --with "opencv-python-headless<5" --with numpy python tools/usd/hdr_to_exr.py \
  --src client/public/textures/hdri/belfast_sunset_puresky.hdr --out out/usd/sky/golden_clamped.exr --clamp 20
uv run --no-config --no-project --with "opencv-python-headless<5" --with numpy python tools/usd/hdr_to_exr.py \
  --src client/public/textures/hdri/qwantani_dusk_2_puresky.hdr --out out/usd/sky/dusk_clamped.exr --clamp 20
```

The golden and dusk intensity scalars (`dome_k` in `env.PRESETS`) are a measured calibration, not an
Unreal value. The contract started at golden 0.7 and dusk 0.55: with the table's spec EV clamps (golden −2…+2.5, dusk −1.5…+2) the unscaled domes left the dusk median
36 at its −1.5 EV floor (key 23) and level with golden, so the day > golden > dusk ordering and the dusk key could
not hold; Unreal's sky-light/aerial terms that darken those presets have no Kit equivalent (README_M3.md 1.3).
The shipped values are **golden 0.25 and dusk 0.18**, fitted on four views (README_M3.md 8.1 and 9.3): dusk went
0.55 → 0.30 → 0.18 because at 0.30 the low `weather_time` view metered −1.43, 0.07 EV from the −1.5 floor, so the
check "no metered EV within 0.2 EV of its clamp" failed; at 0.18 it meters −1.06 and the closest EV to a clamp on the
four views is 0.44.

The clamped sun disc in the photographed HDRIs remains a second, weak sun after conversion (value 20).
The current day dome already ships that way and is accepted; if golden/dusk show a visible double sun,
mask the disc (set the pixels within ~1.5° of its brightest texel to the surrounding sky radiance)
before clamping. This is a build-time refinement, not an M3 acceptance condition.

`night_glow.exr` is a synthetic 2048×1024 latlong (no HDRI): per texel direction with elevation
`e` (deg), `t = smoothstep(0, 25, e)`,
`radiance = lerp(GLOW_LOW, GLOW_HIGH, t)` in linear RGB with `GLOW_LOW = (0.062,0.048,0.038)`,
`GLOW_HIGH = (0.0125,0.0135,0.0178)` (`client/src/world/night11.js:94-102`); below the horizon
multiply by `1.0 - 0.65*smoothstep(0, -20, e)` (1 at the horizon, 0.35 at −20°, city reflectance fade). This reproduces the page's
N11 glow instead of a photographed moonlit sky.

The dome texture's brightest texel direction must be rotated to the preset azimuth so the warm horizon
sits under the sun. Compute the brightest texel at build time and write a sidecar
`{ "azimuth_deg": <a> }`; at setup set the dome's Y rotation to `preset_azim - a`. The mapping between
the client's equirect convention (`u = atan(z,x)/2π + 0.5`, `client/src/world/sky.js:356-358`) and
Kit's latlong convention is **[INFERENCE]**: verify once by rendering the day dome and checking the
bright horizon's azimuth; a constant offset applies to all four.

If a texture is missing, fall back to a plain dome at intensity 2.0 with the preset colour
(day `(1.0,0.93,0.82)`, golden `(1.0,0.86,0.70)`, dusk `(0.24,0.24,0.30)`, night `(0.05,0.04,0.04)`)
**[INFERENCE]**, and log it (the current behaviour, `scene.py:521-525`).

### 5.4 ACES and per-camera exposure

Kit 106.5 is pre-OpenUSD-25.05, so the per-camera exposure schema is applied explicitly
(NVIDIA, *Cameras*, "Camera Exposure" — `OmniRtxCameraExposureAPI_1`; "camera exposure attributes
supersede those in Render Settings → Post-Processing → Tone Mapping and allow different exposures on
different cameras"):

```python
camera_prim.ApplyAPI("OmniRtxCameraExposureAPI_1")
for attr, value in (("exposure", ev), ("exposure:fStop", 1.0), ("exposure:iso", 100.0),
                    ("exposure:responsivity", 1.0), ("exposure:time", 1.0)):
    camera_prim.GetAttribute(attr).Set(value)
```

The API/Python camera attributes and their capture mapping:

| API attribute | type | default | capture field | Kit destination |
|---|---|---|---|---|
| `exposure_mode` | string `auto`/`manual` | `auto` | `exposure.mode` | selects whether `EV` is metered; manual pins EV 0 |
| `exposure_compensation` | float EV | 0 | `exposure.compensation` | added to every camera EV |
| `image_size_x/y`, `fov` | int / float | server res, 90 | width/height/fov | camera + render product |

If the schema is not registered in the Kit build (check once at setup), fall back to the global
`/rtx/post/tonemap/exposure` **[INFERENCE]** written immediately before each capture's step. Captures
are serialised through one camera prim, so the global value is still per-camera in effect; only the
cost (a tonemap-settings change per capture) differs.

The neutral physical terms (`fStop = 1`, `iso = 100`, `time = 1`, `responsivity = 1`) are chosen so the
remaining multiplier is `2^exposure` **[INFERENCE]**; the physical formula is assumed to be
`factor = responsivity * (iso/100) * time / fStop²`, which is 1 at these values. If Kit applies a
constant instead, calibrate one additive offset `K` (below) once and freeze it.

Mapping from Unreal (section 2.6):

```
base_ev   = log2(UE Expo)                     // 0.0000, 0.3120, 0.4854, 0.6344
camera_ev = base_ev + (auto ? EV : 0) + compensation + K     // K = 0, calibrated once
```

`EV` is the per-camera-group state updated by the ported meter (same table, same clamps, same step):

```
hist over every 4th pixel: luma8 = (54 R + 183 G + 19 B) >> 8
M = max(1, median) / 255
EV = clamp(EV + clamp(1.65 * log2(key / M), -2, 2), minEV, maxEV)
```

Meter the **just-read RGB** (after `_read`, `OV/capture.py:525-528`) if `"rgb" in outputs`, and apply
the new EV to that camera group's next capture. `exposure.mode == "manual"` sets `EV = 0` but keeps
`base_ev + compensation`. Store `EV` per capture-group key `sensors + WxH + mode`, exactly
`UECapture.cpp:67`. Report `timing.exposure_ev = (auto ? EV : 0) + compensation` (Unreal parity) and
add `timing.exposure_camera_ev`, `timing.exposure_preset = UE Expo`.

Tone mapping stays ACES (`op = 6`, already set at `scene.py:539`). `filmIso`, `whitepoint`, `enabled`
keys are verified from NVIDIA's Isaac capture example; `op = 6` is verified by the repo's own S1
results (`out/spikes/s1/results.json`, `"/rtx/post/tonemap/op": 6`). Do **not** add an AgX LUT.

Kit's built-in auto exposure must not fight the port: it is not enabled by any existing setting, and
the camera schema `OmniRtxCameraAutoExposureAPI_1` is not applied. The histogram carb keys are
**[INFERENCE]** — the UI labels are documented ("Auto Exposure", "Histogram Filter", "Adaptation
Speed", "White Point Scale", "Exposure Value Clamping", post-processing docs) but the 106.5 key strings
were not found in public docs; candidate names `/rtx/post/histogram/enabled`,
`/rtx/post/histogram/adaptationSpeed`, `/rtx/post/histogram/whitePointScale`,
`/rtx/post/histogram/minEV`, `/rtx/post/histogram/maxEV`. Verify by `carb.settings.get_settings()`
introspection in the container; if they differ, leave them alone (default off) and keep the Python
meter authoritative.

### 5.5 Night emission

Two independent pieces, both driven by `env.night = N`:

1. **Windows and storefronts** — use the `tools/usd/night_windows.py` atlas/overlay contract. At scene
   setup, sublayer (or session-author) the overlay built from `out/usd/scene.usda`, so every facade
   and storefront material has an `Emissive` shader. On a night change:
   `for attr in emissive_attrs(stage): attr.Set(Gf.Vec4f(N, N, N, 1.0))`
   (`night_windows.py:643-661`). At `N = 0` this is black (no cost to day); golden 0.05, dusk 0.55,
   night 1.0. The atlas already encodes 0.44/0.56 occupancy, warm/cool room colours and shade
   attenuation, aligned with the albedo UVs.
2. **Street lamps** — one pool of `CL_N = 64` `SphereLight`s, re-selected from the lamp-head manifest
   whenever the camera moves more than ~10 m or every 0.25 s (the browser's budget,
   `client/src/world/cityLamps.js:35,133-143`). Each selected light:
   `intensity = valdrada:nightIntensity * N` (fixture candela 245/275/185), `radius = 0.35`,
   `treatAsPoint = false`, colour linear from the fixture hex (`night11.js:55-61`). Dropped lights are
   set to intensity 0. Lamps are off when `N < 0.06` (`LAMPS_ON`, `cityLamps.js:71`).
   The manifest is produced by `night_windows.build_lights` (which already writes the prims and the
   `valdrada:*` attributes, `night_windows.py:481-522`); the pool may instead read its output
   `lights.usda` and only enable 64, whichever the implementation prefers.
3. **Vehicle lamps** — no new code for emission: the ATRK lamp byte already drives `/Lamps/<Role>`
   displayColor via `writers.py` (section 4.2). The core lights head+tail at `N > 0.35`, so they
   switch on with dusk and night. Unreal also draws every vehicle's lamp emission, so no distance
   culling is required for parity. If the owner's "nearest the camera" rule is also wanted as real
   beams, port the browser's HL24 pool: 12 shadowless spot lights, assigned to cars that stay within
   the nearest 24 and 180 m, re-ranked as the camera moves, a 75 m range, 0.72 rad outer cone / 0.35
   penumbra, decay 2, colour `0xfff2e0`, axis 1.2° below the horizon, at the lamp midpoint
   (`client/src/sim/carlights.js:16-18,105-128`; `client/src/sim/headlamps.js:19-20`). M3 acceptance
   does not test the beams; emission alone is the required night cue.

No material rebuild is needed on a night change; only the emissive `scale` and the lamp intensities.

### 5.6 Ambient, fog, moon

- **Ambient floor**: the dome is the ambient. Keep `/rtx/sceneDb/ambientLightIntensity = 0` unless the
  night check fails; then a floor up to 0.15 is allowed, with
  `/rtx/sceneDb/ambientLightColor` set to the night street mix (linear of `AMB_STREET_UP 0xffdcb6`
  and `AMB_HEMI_SKY 0x646c7c`, `client/src/world/night11.js:114-117`). Both keys are **[INFERENCE]**
  (the sibling `ambientLightColor` is documented; `ambientLightIntensity` is inferred).
- **Fog**: the live core sends none, so `/rtx/fog/enabled = false` stays. Replay `env.fog` is M3-lite:
  map `density` → `/rtx/fog/fogDensity`, `inscatter` → `/rtx/fog/fogColor`, `cutoff_m` → a distance
  fade; the exact 106.5 keys are **[INFERENCE]**. If they cannot be verified, log and ignore the block
  (acceptance does not depend on it), as parity row 46 notes.
- **Moon**: add `/Moon` for parity row 67: intensity `0.04 * 136 = 5.44` lux **[INFERENCE scale]**,
  angle 0.53°, linear colour from `FColor(200,215,255)` = (0.576, 0.680, 1.0), visible when the sun is
  hidden (dusk/night), no shadows. Its contribution is small; if a direction cannot be taken from
  Unreal's `Dir(-0.35,-0.6,0.72)` consistently, point it opposite the sun's azimuth at 45° elevation.
- **Clouds/sky atmosphere/Lumen**: no Kit equivalent is required by the owner decision. The dome
  texture carries the sky; no volumetric clouds, no sky atmosphere, no Lumen quality knobs. Parity
  row 67 stays PARTIAL by design; the acceptance does not test it.

### 5.7 Numeric master table (freeze these in code)

| preset | time_of_day | night | sun elev/azim | sun lux | sun colour | dome texture | dome intensity | base EV (`log2 Expo`) | auto key | auto EV clamp |
|---|---|---|---|---|---|---|---|---|---|---|
| day | `day` | 0.00 | 42 / 128 | 945.6 | (1.00,0.97,0.93) | `partly_cloudy_clamped.exr` | 1500 | 0.0000 | 0.15 | [−2, +3] |
| golden | `golden` | 0.05 | 15 / 205 | 941.0 | (1.00,0.86,0.70) | `golden_clamped.exr` | 1500 × 0.25 | 0.3120 | 0.13 | [−2, +2.5] |
| dusk | `dusk` | 0.55 | −3 / 262 | 0.0 | hidden | `dusk_clamped.exr` | 1500 × 0.18 | 0.4854 | 0.09 | [−1.5, +2] |
| night | `night` | 1.00 | −14 / 280 | 0.0 | hidden | `night_glow.exr` | 1500 | 0.6344 | 0.06 | [−1, +1.5] |

Derived per state (as implemented, README_M3.md 2b): window emissive scale = `WINDOW_GAIN (0.4) * night`; lamp
intensity = `cd * LAMP_GAIN (500) * night` (on at `>= 0.06`); beam intensity = `3600 * BEAM_GAIN * night` (on at
`>= 0.35`); dome intensity = `1500 * dome_k` (golden 0.25, dusk 0.18); camera EV = `base_ev + (auto ? EV : 0) +
compensation`. The gains are Kit calibrations of the browser's candela, not Unreal values.

### 5.8 Units

| quantity | Unreal | Kit | conversion |
|---|---|---|---|
| sun intensity | lux (UE directional light) | `DistantLight inputs:intensity` lux | `136.0 * 3.4*sqrt(sin el)*SunK`, anchored at the current 945.5 lux |
| sun size | `LightSourceAngle` 0.53° | `inputs:angle` degrees | 1:1 |
| sun colour | `FLinearColor` | `inputs:color` linear | 1:1, `enableColorTemperature=false` |
| film exposure | `M_bx_film.Expo` multiplier | camera `exposure` log2 | `log2(Expo) + EV + comp`; `2^exposure` multiplies radiance **[INFERENCE]** |
| sky/IBL | SkyLight capture + atmosphere | `DomeLight` texture | texture carries relative radiance; intensity 1500 is the scale |
| lamp intensity | material emissive (MPC night) | `SphereLight inputs:intensity` candela | fixture candela × night (browser units) |
| window emission | MPC night in the city material | emissive atlas × N | atlas colours are linear 0..1; scale N |

### 5.9 Implementation touch points

| file | change |
|---|---|
| `OV/scene.py:499-566` | split the one-shot look into (a) stage setup (dome prim, sun prim, ACES/AA/AO settings, night overlay load) and (b) `apply_env(env)`; stop hard-coding sun intensity/exposure/colour/rotation; parameterise the dome texture per preset |
| new `OV/env.py` (or `look.py`) | preset table (sections 2.3, 5.7), `apply_time_of_day`, `apply_night`, look overrides; owns the per-camera EV table |
| `OV/kit_host.py:93-95,482` | hold the envier and call `apply_env` on the hello and on every state before the actor draws; keep the log line |
| `OV/actors.py:386-389` | keep `state.env` (already stored); no change needed beyond passing it to the env module from `kit_host.on_state` |
| `OV/capture.py:102-113,121-141,512-528,580-586` | apply the camera exposure API before `_step`; meter the read RGB; add `exposure_ev` / `exposure_camera_ev` / `exposure_preset` to the timing block |
| `OV/writers.py` | no change: lamp emission already follows the ATRK byte |
| `tools/usd/hdr_to_exr.py`, `tools/usd/night_windows.py` | build the three missing dome textures and the night overlay/atlases (sections 5.3, 5.5); prebuild in the image, not per capture |
| `OV/check_m3.py` | new acceptance harness (section 7) |

Order inside one state: apply `time_of_day` (preset) → `night` → look overrides → draw actors. Metering
and exposure are per capture and independent of that order.

---

## 6. Weather subset to apply

The core sends exactly one weather scalar, `rain` (section 1.1); there is no wetness, cloud, fog,
snow or wind field in `env`. Therefore:

- **Apply**: `rain` is stored and logged, and nothing else. Owner decision: **rain stays undrawn**.
  No particles, no wet-road roughness, no cloud deck, no fog change, no lightning. A capture with
  `rain = 0` and `rain = 1` at the same preset and view must be identical (section 7).
- **Night**: the only visually applied weather-adjacent state is `night` (windows, lamps, headlamps).
- **Replay extras** (`env.fog`, `env.atmosphere`, `env.aerial`, `env.skylight_realtime`) are not
  weather from the core; they are take-look overrides (section 1.6). Kit applies none in M3 except a
  best-effort fog if the setting names are verified.
- This keeps parity with Unreal, which also does not draw rain
  (`docs/specs/omniverse-ue5-parity.md` row 45).

---

## 7. `check_m3` acceptance design

### 7.1 Harness

`tools/usd/omniverse/valdrada_omni/check_m3.py`, modelled on `check_m2.py` (`--port`, `--container`,
core and Kit started and stopped by the check). It drives the real Python API and the real core.

Fixed view: an RGB camera (`sensor.camera.rgb`, `--res`, fov 90) on Amsterdam Ave looking down the
avenue, with three vehicles spawned 10-30 m ahead (lamp bytes; they provide headlamps), at 1280×720.
For every preset, `world.set_weather(time_of_day=p)`, wait `--warmup` ticks (default 10, so the
meter has converged), then `--ticks` RGB captures (default 12) of the same view. Record for each capture: PNG bytes, `timing`, `env`, and the renderer's
`--env-report` JSON (effective preset, sun intensity/rotation, dome file, emissive scale count, lamp
count, per-camera EV).

`--env-report` is a required diagnostic: `kit_host` writes the effective environment after each env
change to a JSON path, so overrides can be checked without pixels.

### 7.2 Checks and thresholds

Constants live at the top of `check_m3.py`; the values below are the starting set, to be calibrated on
the first Kit run and then frozen.

| # | check | measurement | pass condition |
|---|---|---|---|
| 1 | env fields | hello + states | `time_of_day` in the four names, `night` matches the preset, `rain` 0, `clock >= 0`; after `set_weather(rain=0.4)` the next state's `rain` is 0.4 ± 1e-6 |
| 2 | luma ordering | mean and median of `Y = 0.2126R+0.7152G+0.0722B` over the last 3 frames of each preset | `median(day) > median(golden) > median(dusk) > median(night)`, each gap ≥ 3 luma (0-255). As shipped the mean is checked as full-frame mean for day > golden > dusk (gaps ≥ 2) and dusk > night on the mean of the pixels below Y = 100 (gap ≥ 2), not as a full-frame mean ordering of all four: night's lit windows and lamps make its full-frame mean equal to dusk's (README_M3.md 9.2) |
| 3 | auto key | median of the converged frame | `abs(median - 255*key) <= 8` for each preset (keys 0.15/0.13/0.09/0.06) |
| 4 | auto convergence | night capture series after switching from day | per tick, replay Unreal's update from the measured median `M_n` and recorded `exposure_ev`; predicted EV must match the next recorded EV within 0.02 EV; `abs(log2(median_n / median_inf)) <= 0.08` by tick 10 (`median_inf` = mean of ticks 11-13) |
| 5 | +1 EV ≈ 2× luma | day, manual mode, compensation 0 vs +1 (and −1) | mean of linearised sRGB luma over pixels with 8 ≤ Y ≤ 240: ratio(+1)/ratio(0) in [1.90, 2.10]; ratio(−1) in [0.45, 0.53]; no clipping outside the mask |
| 6 | night readability | night frame, converged | p05 ≥ 1; p50 in [8, 30]; p95 ≥ 40; p99 ≥ 90; fraction(Y ≥ 40) ≥ 0.10; fraction(Y ≥ 180) ≥ 0.002; `p95 - p05 >= 35` |
| 7 | emission is real | night with emission on vs off (`--no-night-emission` sets emissive scale 0 and lamp intensities 0) | on-image has ≥ 30 % more pixels with Y ≥ 100, and the off-image has fraction(Y ≥ 180) < 0.0005 and p95 lower by ≥ 5 |
| 8 | day has no emission | day on vs off | max abs pixel difference ≤ 1 |
| 9 | four domes | `--env-report` per preset | four distinct existing texture paths; day/golden/dusk/night each maps to the table in section 5.3 |
| 10 | preset override | replay-style hello carrying `env.sun {dir,intensity,color}` and `film {Expo: 2.0}` at `time_of_day=night`; then a state with `time_of_day=day` plus the same look | after night hello: sun intensity equals the override, colour equals the override; after day: preset sun intensity 945.6 is re-applied first, then the look makes it the override again; `film.Expo` overrides `base_ev` (`log2 2.0 = 1.0`); re-sending the identical env writes nothing (env-report unchanged) |
| 11 | manual vs auto | same view, `exposure_mode='manual'` then `'auto'`, compensation 0 and +1 | manual: image brightness changes only by the compensation (two identical manual captures differ by ≤ 1 LSB); auto: EV settles to the key; manual `exposure_ev` = compensation exactly |
| 12 | per-camera EV | two RGB cameras (a lit avenue and a dark canyon) captured in the same tick | their reported EV differs; after 10 ticks each median tracks its own key within 8 luma |
| 13 | rain undrawn | night, rain 0 vs 1 | max abs pixel difference ≤ 1 |
| 14 | determinism | same preset and view run twice | identical PNG bytes (or `max abs diff <= 1`) |
| 15 | switch cost | `--env-report` timings | night scale write on all emissive materials < 100 ms (the prototype measures this, `night_windows.py:643-661`); lamp pool reselect < 20 ms |

A check that cannot run because a required asset is missing (e.g. a preset EXR) fails with a named
reason; it must not silently pass.

### 7.3 Report

Write `out/spikes/m3_env/report.json` with: per-preset frames' mean/median/p05/p95/p99, fractions
above 40/100/180, the measured and predicted EV series, the `--env-report` dumps, and a
`{"checks": [{name, ok, detail}], "pass": bool}` block. Print one line per check and a summary line
(`N/M checks pass`) like `check_m2.py`.

---

## 8. Open unknowns and [INFERENCE] list

1. **Kit camera-exposure formula.** The documented attributes are `exposure`, `exposure:fStop`,
   `exposure:iso`, `exposure:responsivity`, `exposure:time` (NVIDIA *Cameras*), but the exact scale
   constant is not published. We set neutral physical terms and assume `factor = 2^exposure`. Verify
   with check 5 (+1 EV ≈ 2× luma); if it is off by a constant, fold it into `K` in section 5.4.
2. **Dome latlong orientation.** The client and Kit equirect conventions are not proven identical;
   align by brightest texel and verify once (check 9 plus a visual azimuth check), then freeze.
3. **Dome intensity per preset (1500).** The texture carries the preset's relative radiance; the value
   is anchored to today's day dome. If night/dusk miss their keys or readability, adjust with the
   acceptance table, not by changing the sun.
4. **Night glow texture.** The generated gradient reproduces the page's N11 radiance, but Kit's
   display transform differs from the page's; the first run may need a scalar on the gradient. This is
   the only place the owner's "dome per preset" is not a photographed sky.
5. **Window occupancy is static.** The atlas bakes the night 0.44/0.56 fractions once; the browser's
   12 % slow drift per room is not reproduced (a capture is static anyway).
6. **Histogram/ambient carb keys.** `/rtx/post/histogram/*` and `/rtx/sceneDb/ambientLightIntensity`
   are unverified 106.5 names (the UI labels and the sibling `ambientLightColor` are documented). They
   are not on the critical path: Kit auto exposure is off and the Python meter is authoritative.
7. **Fog mapping.** Replay `env.fog` has no verified Kit equivalent; M3 may log and ignore it (row 46
   remains PARTIAL). Do not block the milestone on it.
8. **Moon scale.** Unreal's 0.04 is in UE lux; `×136` is the same conversion as the sun but its
   direction frame (`Valdrada::Dir(-0.35,-0.6,0.72)`) is not documented. Optional; row 67 stays partial.
9. **Static `/Sim/Vehicles` demo prims** have no `/Lamps` subtree: only pooled/API actors show
   headlamps. This is existing M2 behaviour, not an env bug.
10. **`rain = NaN`** survives the bridge's `clamp` and reaches `env`; renderers should treat non-finite
    rain as 0 (undrawn anyway).
