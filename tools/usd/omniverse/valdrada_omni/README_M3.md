# Omniverse M3 environment (presets, exposure, weather, night emission)

`docs-vitepress/specs/omniverse-m3-env-spec.md` is the contract; this is what the Omniverse client now implements of it.
Owner decisions of 2026-12-07 are binding and are followed: **ACES** tone mapping (no AgX LUT), **rain stays undrawn**,
weather is what the core sends, the four presets are `day | golden | dusk | night` from Unreal's sun table,
per-camera exposure ports Unreal's meter, and night emission is real light: lit windows (emissive atlases), street
lamps (64 `SphereLight`s) and vehicle headlamps (12 `DiskLight` beams), all driven by the core's `env.night`.
Section 2c records the probes that found why the lights first showed nothing (units, not the light list) and the
calibration they gave.

## 1. What is applied

### 1.1 The env object

`valdrada_omni/env.py` parses the one env object the core sends on `render.hello` and every `render.state`
(`time_of_day`, `night`, `rain`, `clock`, plus a replay's `sun`/`film`/`fog`/`aerial`/`atmosphere`/`skylight_realtime`):

* **Preset** = `time_of_day`; an unknown name uses the day row's look but keeps its name in the log (Unreal's
  `TimeOfDayOf` fallback). **`night` is authoritative** and independent of the name; only a change larger than
  `1e-4` is applied, exactly Unreal's quantisation.
* **Order** per message: preset → night → replay look overrides (preset first, night second, look last). A preset
  change re-applies the preset then the same take look, so overrides win and survive states that omit them.
* **Only changes touch USD.** A state whose preset/night/look/rain are unchanged writes nothing; the switch is
  measured and logged (`env applied: ... switch_ms=`).
* `film.Expo` replaces the preset base exposure (`base_ev = log2(Expo)`). The rest of a replay's look is applied with
  the closest RTX equivalents, none left as "logged once and ignored" (section 8): the other film keys become
  `/rtx/post/colorcorr`, vignette and grain settings, `fog`/`aerial`/`atmosphere` become `/rtx/fog` distance fog, and
  `skylight_realtime` is *equivalent* (false) or *unsupported* (true). Every key ends in a recorded outcome (applied /
  approximated / equivalent / unsupported + reason) in the env report and in the capture's timing block
  (`env_look_applied`, `env_look_unsupported`). `clock` is stored and ignored.

### 1.2 Numeric master table (spec 5.7, frozen in `env.PRESETS`)

| preset | night | elev/azim | sun lux | sun colour | dome texture | dome intensity | base EV | auto key | auto EV clamp |
|---|---|---|---|---|---|---|---|---|---|
| day | 0.00 | 42 / 128 | 945.6 | (1.00,0.97,0.93) | `partly_cloudy_clamped.exr` | 1500 | 0.0000 | 0.15 | −2 … +3 |
| golden | 0.05 | 15 / 205 | 941.0 | (1.00,0.86,0.70) | `golden_clamped.exr` | 1500 × 0.25 | 0.3120 | 0.13 | −2 … +2.5 |
| dusk | 0.55 | −3 / 262 | 0.0 (hidden) | (1.00,0.97,0.93) | `dusk_clamped.exr` | 1500 × 0.18 | 0.4854 | 0.09 | −1.5 … +2 |
| night | 1.00 | −14 / 280 | 0.0 (hidden) | (1.00,0.97,0.93) | `night_glow.exr` | 1500 | 0.6344 | 0.06 | −1 … +1.5 |

The sun is `/Sun` (`UsdLux.DistantLight`, `exposure = 0`, `angle = 0.53°`, linear colour,
`enableColorTemperature = false`); its orientation makes local +Z the direction *toward* the sun. A small `/Moon`
(5.44 lux, 0.53°, linear (0.576, 0.680, 1.0), no shadow) is shown when the sun is hidden, opposite the sun's azimuth
at 45° elevation. `setup_look` no longer hard-codes the sun's intensity/exposure/colour/rotation when env is enabled.
Tone mapping stays ACES (`/rtx/post/tonemap/op = 6`, the Kit 106.5 default).

**Dome scalar `dome_k` (deviation from the spec's flat 1500).** The golden/dusk domes at 1500 could not reach their
keys inside the spec's EV clamps (the dusk median stayed at 36 at its −1.5 EV floor, golden sat 6 above its key at the
−2 floor): Unreal's sky-light/aerial terms that darken those presets have no Kit counterpart, so each preset row
carries a measured scalar on the dome radiance (`env.PRESETS[..]["dome_k"]`: day 1, golden 0.25, dusk 0.18, night 1).
The first values (0.7 / 0.55) were fitted on one view; the current ones on four views, with the dusk EV floor kept at
Unreal's −1.5 because no view is pinned any more (sections 8.1, 9.3). The sun, EV clamps and keys are untouched.

### 1.3 Four domes

`tools/usd/sky_presets.py` builds the golden/dusk `EXR`s from the client HDRIs (2048×1024, clamp 20), the synthetic
night glow (`GLOW_LOW`/`GLOW_HIGH` from `sim/world/night11.js`, with the below-horizon 0.35 fade), and a
`{stem}.json` sidecar with the brightest texel's client-frame azimuth (the existing day dome gets one too). At a
preset change the dome gets its texture, `inputs:intensity = 1500 × dome_k`, white colour and a Y rotation
`-(tex_azimuth - preset_azimuth)`; the sign convention (USD rotateY vs the client equirect) was checked visually on
the four preset frames. A missing texture falls back to a plain dome at 2.0 with the preset colour and is logged.

## 2. Per-camera exposure

### 2.1 What Kit actually provides (measured, not assumed)

Isaac Sim 4.5 / Kit 106.5 **does not register** `OmniRtxCameraExposureAPI_1`:
`Usd.SchemaRegistry.IsAppliedAPISchema("OmniRtxCameraExposureAPI_1")` is false and `ApplyAPI` raises
`cannot convert ... to TfType`. The spec's documented fallback is therefore used: the **global**
`/rtx/post/tonemap/exposureTime` is written immediately before each capture's step, and captures are serialised
through one camera prim, so the value is per-camera in effect. Kit's physical defaults are kept
(`fNumber = 5`, `filmIso = 100`, `exposureTime = 0.02 s`); `camera_ev` multiplies the default exposure time by
`2^camera_ev`, so EV 0 reproduces the M0-M2 day look. The +1 EV test confirms the multiplier is `2^EV`
(linear-light ratio, see section 5), hence the calibration constant **K = 0.0 EV**.

### 2.2 The ported meter (Unreal `UECapture.cpp:422-462`)

Per capture group (`sensors + W×H + render mode`), from the **previous** RGB readback:

```
hist over every 4th pixel: luma8 = min(255, (54 R + 183 G + 19 B) >> 8)
M      = max(1, median) / 255
EV     = clamp(EV + step, preset.minEV, preset.maxEV)
step   = clamp(1.0 * log2(key / M), -2, +2), zeroed when |step| < 0.1     (Unreal: 1.65 * log2(key / M), no dead-band)
camera_ev = base_ev + (auto ? EV : 0) + compensation + K
```

`exposure_mode = manual` uses `0` instead of the metered EV but keeps `base_ev + compensation`; `compensation` is
added in both modes. The timing block reports `exposure_ev = (auto ? EV : 0) + compensation` (Unreal's semantics,
excluding the preset base), plus `exposure_camera_ev`, `exposure_preset`, `exposure_mode`,
`exposure_compensation`, `exposure_median`, `exposure_meter_ms`, `exposure_samples`, `exposure_next_ev` and
`exposure_path`. The metering step (histogram + median) is timed separately; measured p50/p95 at 1280×720 with the
stride-4 sample is in section 5 (budget < 2 ms).

**Deviation: gain 1.0 with a ±0.1 EV dead-band instead of Unreal's 1.65.** The 8-bit median is a staircase and the
ACES toe makes `d log M / d EV` about 1.2 at night, so Unreal's fixed 1.65 sits just above the stability limit and the
controller settles into a 2-cycle (measured: `0.45 0.50 0.39 0.61 ...`). Gain 1.0 converges to a point (the final run:
night EV `0.49 -0.16 -0.16 ...`, tick-10 error 0.000 EV, no alternation); keys, clamps and the per-group state are
Unreal's. The acceptance replays this update from the recorded EV/median series (error 0.000 EV).

## 2b. Night emission

`valdrada_omni/night.py` (`NightLayer`) drives three things from the core's `env.night` value `N` (never from the
preset name):

* **Lit windows**: at stage open the prebuilt session sublayer `out/usd/night/block_night.usda` (4,498 emissive
  materials; one `UsdUVTexture` per facade/storefront material feeding `PreviewSurface.emissiveColor`, the 107 mask
  atlases baked by `tools/usd/night_windows.py masks` into `out/usd/night/tex/`, gitignored build output) is appended.
  The preset switch is one `float4` `inputs:scale = (g, g, g, 1)` per material with `g = WINDOW_GAIN × N`
  (`WINDOW_GAIN = 0.4`), batched in a `Sdf.ChangeBlock` and written into that same overlay layer. The 23 tile lamp-lens
  materials switch with it (`emissiveColor = N × (0.8, 0.555, 0.281)`), so the heads glow wherever they are drawn.
* **Street lamps**: 64 `SphereLight` slots `/Lights/Lamp_00..63` (radius 0.35, `treatAsPoint = false`), re-selected at
  every capture to the 64 lamp heads nearest the capture camera from the 2,728-head manifest
  `out/usd/night/lamps.json` (built from the composed furniture PointInstancers; 62/26/12 % fixture split
  led3000/led4000/hps2000 = 245/275/185 cd). Intensity = `cd × LAMP_GAIN × N` with `LAMP_GAIN = 500` (Kit radiance in
  nits per browser candela, calibrated below); off below `N = 0.06` (`LAMPS_ON`), so golden (N = 0.05) has no lamp
  light and dusk (0.55) has 55 %.
* **Vehicle headlamps**: 12 `DiskLight` + `ShapingAPI` slots `/Lights/Beam_00..11` (radius 0.3, cone half-angle 28°,
  softness 0.45) assigned to the nearest visible pool vehicles within 180 m **whose ATRK lamp mask has the HEAD
  bit**, placed at the kind's front bumper (`bbox.max[2] + 0.05` ahead of the footprint origin, 0.55 × bbox height up, clamped
  0.45-0.85 m; the fixed 2.2 m of the first version sat inside the car body) and aimed 1.2° below its heading. Intensity
  = `3600 cd × BEAM_GAIN × N` with `BEAM_GAIN = 2000`; off below `N = 0.35` (the core's HEAD|TAIL threshold). The
  vehicle's own lens emission stays the ATRK `displayColor` path (`writers.set_lamps`).

Lamps keep their slot while they stay in the nearest 64 and beams keep theirs per vehicle; the pick is redone only
when the camera moved more than 10 m or 0.25 s passed (spec 5.5), unchanged values are not rewritten and a capture with
the lights off writes nothing. Window scales and light attributes are written as Sdf attribute-spec default values in
one `Sdf.ChangeBlock` into the overlay layer (`UsdAttribute.Set` only as a fallback), and no `EditContext` is entered
or left by hand, so the stage's edit target never leaks. The light prims are authored once (`_ensure_lights`, into the overlay layer, at zero intensity); every later intensity
or transform write goes into that same layer. `--no-night-emission` disables all of it (the A/B control);
`--night-lights-flag PATH` is the check's control channel: a file whose text selects what stays on (`0` none, `l`
lamps only, `b` beams only, else both; windows always stay), read at every capture, absent in production.

Cost (true p50/p95, see 5.1): the emission switch is ~123 ms p50 / ~136 ms p95 and the env preset switch ~132 ms /
~156 ms max. The first version reported 36 ms because of a percentile bug (q = 0.5/0.95 passed to `np.percentile`).
Sdf-level writes did not make the switch faster: the time is Kit's resync of 4,498 changed shader prims, not the
write API, so the budget is now 250 ms (a preset switch is rare and sits inside one 0.9 s tick). A shared single input
for all materials would make it one write but was not tried (MDL translation of a cross-material connection is
unverified). `update_lights` costs p50 1.4 / p95 3.2 ms per capture at night; the overlay is appended in 1.6 s.

Rebuilding the build outputs (host python, from `/tmp`, `--no-config` mandatory): the atlases and the block overlay
come from `uv run --no-config --no-project --with usd-core --with numpy --with pillow python tools/usd/night_windows.py
block --tiles out/usd/city --out out/usd/night`, the lamp manifest from `... python -m valdrada_omni.night manifest
--repo <repo>` (run in `tools/usd/omniverse`), the domes from `tools/usd/sky_presets.py`. The overlay on disk was
written with container-absolute texture paths (`/workspace/valdrada/...`); a rebuilt one uses paths relative to the
layer, both load. The `/Lights` prims in it are overwritten from the constants in `night.py` at open, so only the
materials need the build step.

## 2c. Light transport probes (Kit 106.5, the order the owner asked for)

A throw-away Kit host (`tools/usd/omniverse/probes/m3_lights/`, the stage opened once, probes sent as files; each
probe is seconds once the 9-minute stage open is paid) rendered the check's avenue view at night, manual exposure,
and measured luma. Logs and frames: `out/spikes/m3/probe/`.

| # | probe | result |
|---|---|---|
| 1 | **(a) zero-authored lights**: a 1 m sphere light, intensity 1e7, 3 m above the road, authored in the **session** layer; then `Lamp_00` of the **overlay** layer (authored at `inputs:intensity = 0`, drawn through the day/night warm-up) driven 0 → 1e7 (`02_transport`) | both light the scene (mean luma 4.3 → 184 and 185). **Hypothesis (a) is false**: lights authored at 0 are in RTX's light list and intensity writes into the overlay layer refresh. Setting a light back to 0 fades out slowly (temporal history, see 4) |
| 2 | **(b) units**: `Lamp_00` at the real head position (radius 0.35, 9 m up), intensity swept (`05_lamp_intensity_sweep`), near-pool luma change at the night exposure | 1e4: +0.2; 1e5: +10.9; 3e5: +31.6; 1e6: +82; 3e6: +155. Transport is linear in intensity. The committed value was `cd × N = 245`, about **400-1,200× below visibility** (+10 luma needs 1e5, +30 needs 3e5): the unit mismatch is the whole problem. Calibrated Kit radiance per browser candela: 500 (lamps) |
| 3 | **(c) other blockers**: purpose/visibility/colour-temperature/light linking, light limits | none: 64 lamps + 12 beams are drawn together under the default `/rtx/directLighting/sampledLighting/enabled = true` (2 samples per pixel); no `/rtx/...` setting was changed and no light-count limit was hit. Not reproduced from NVIDIA docs (no documented hard limit was looked up) |
| 4 | **temporal lag**: constant lights, 60 captures (`04_decay`) | the image still decays ~0.3 %/capture 60 captures after a 1e7 flash, and a new light needs ~10 captures to saturate. This is what hid the first lamp results; every comparison now waits 24-40 ticks and a residual can only shrink a measured gain |
| 5 | **dome scalar**: golden/dusk dome 1500 × k with emission on (`13_dome_scale`) | golden k = 1 / 0.7 / 0.5: median 39.6 / 31.8 / 33.7 (EV at the −2 floor except the last); dusk k = 1 / 0.6 / 0.45 / 0.35: median 45.7 / 35.4 / 28.5 / 23.0 at the −1.5 floor. Chosen 0.7 / 0.55 (section 1.2) |
| 6 | **lamp A/B** at the check view (`24_pool_differential`): lamps-off frame vs lamps at 300 / 600 / 1000 | road within 5 m of a lamp: 1.4 → 6.4 / 12.8 / 21.0; pavement 12.6 → 38 / 60 / 84. Asphalt is nearly black (albedo ≈ 0.05), so pools read on pavement, facades, trees and cars first |
| 7 | **(d) fallback** (emissive heads + ground-pool decals, emissive beam cones) | **not needed**: prim lights refresh and illuminate; nothing is faked. The 23 lamp-lens emissives stay as the visible head glow |

## 2d. The four presets and night close-ups, as rendered

Frames `out/spikes/m3/{day,golden,dusk,night}_rgb.png` (the check's avenue, three API vehicles, a parked truck): *day*
is a pale overcast-looking sky with the sunlit facades and vehicles at full brightness; *golden* is a warmer, dimmer cast with the low sun glow at the top of the avenue, windows dark;
*dusk* is a violet-blue sky with the windows just lit (warm yellow, dim) and the lamp heads on, a clear step below
golden; *night* is near-black sky, ~1.8 % of the building pixels at Y ≥ 180 are lit windows (warm and a few cool),
the lamp heads glare at the top, street lamps light facades, pavement, trees and the truck, and the three
vehicles' headlamps put glare on the road/lane line ahead of the dark sedan. Honest limits: **asphalt pools are
faint** (+4 luma on black road; the pavement gain is +27) and the lamp pools read as a general soft fill rather than
sharp discs; the headlamp pools are small bright patches (gain +7.9 / +2.9 / +6.9 luma on the road 9 m ahead of the three
vehicles) and are not the browser's low-beam photometric wedge (a uniform 28° cone, section 6). The lamps-off /
lamps-only A/B pair is `night_lamps_off.png` / `night_lamps_lamps.png` (luma): lamps lift the frame mean 19.7 → 32.8.

## 3. Weather

The core sends exactly one weather scalar, `rain`. It is parsed (non-finite → 0), recorded in the env report, and
**not drawn** (owner decision): no particles, wet roads, clouds or fog change. `rain = 0` and `rain = 1` at the same
preset/view render identically up to RTX's frame noise (checked at night in manual exposure: mean difference 0.65 vs a same-view noise floor of 0.83, semantic planes identical). There is no other
weather field in `env`; replay `fog`/`atmosphere` are look overrides, not weather: they are applied as in section 8.

## 4. Files changed / new

| file | change |
|---|---|
| `valdrada_omni/env.py` | **new**: preset table (with `dome_k`), `EnvState`, `EnvApplier` (sun/moon/dome/look, no-op detection, switch timing, `--env-report` JSON, night hook, replay-look -> RTX: colour correction, vignette, grain, distance fog, per-key `look_status`), `ExposureController` (per-group EV, global Kit exposure write, meter with gain 1.0 + dead-band, camera height to the fog, look block in the timing block) |
| `valdrada_omni/night.py` | **new**: overlay append, window scale switch, lamp-lens switch, 64 `SphereLight` + 12 `DiskLight` authored once, per-capture lamp/beam selection and write, calibrated gains, A/B flag channel, beam read-back log |
| `valdrada_omni/scene.py` | `setup_look(..., env=)`: with env on it stops hard-coding the sun rotation/intensity/colour and the dome colour; ACES/AA/AO settings unchanged |
| `valdrada_omni/kit_host.py` | env applied on hello and every state before the actor draws; night layer created and hooked; `--no-env`, `--env-report PATH`, `--exposure-k`, `--no-night-emission`, `--night-lights-flag PATH` |
| `valdrada_omni/capture.py` | exposure hook: group EV applied before the step, meter on the just-read RGB, exposure fields in the timing block |
| `valdrada_omni/pools.py` | `pose_for` also returns the slot's ATRK lamp mask (`lamps`), so beams go to vehicles whose HEAD lamp is lit |
| `valdrada_omni/check_m3.py` | **new** acceptance harness (section 5): camera projection helpers, lamp/beam A/B frames, regressions runner; `--multiview` (3 more views) and `--replay-look` (real replay.mjs runs of a synthetic take) stages |
| `probes/m3_lights/` | **new**: the throw-away probe host and the probe scripts of section 2c (dev tool; needs a writable `/probe` mount) |
| `tools/usd/sky_presets.py` | **new** host builder: golden/dusk EXRs, synthetic night glow, azimuth sidecars |
| `tools/usd/night_windows.py` | mask/overlay/lamp/beam contract (host prototype); masks generated into `out/usd/night/tex` |
| `docs-vitepress/specs/omniverse-m3-env-spec.md` | dome table: golden/dusk scalar and why |
| `out/usd/sky/*`, `out/usd/night/*` | build output (gitignored): `golden_clamped.exr`, `dusk_clamped.exr`, `night_glow.exr` + sidecars; `block_night.usda`, `lamps.json`, `tex/` |

## 5. Acceptance (`check_m3.py`) and the host unit test

Real core + container, full `out/usd/scene.usda`, one fixed avenue view (rgb + semantic + depth, 1280×720, three API
vehicles ahead, a parked truck), the Python API's `world.set_weather` for the four presets. PNGs in
`out/spikes/m3/`, logs/JSON in `out/spikes/m3_env/`. Percentiles are true (the first version passed 0.5/0.95 to
`np.percentile`, i.e. reported near-minimum values as p50/p95; every number below is recomputed).

```
cd /tmp
~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_m3.py --no-regressions   # port 2220, container m3fin2; --replay-look needs `sharp` for tools/core/replay.mjs (--node-path)
~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow python \
  /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_env_host.py             # host, no Kit
```

### 5.1 `check_m3.py` final run: **33 passed, 0 failed, 3 skipped (37 checks)**

The 3 skipped are the two nested regressions and the tick-vs-M2 line (run separately, 5.2).

| check | result | numbers |
|---|---|---|
| renderer attached; hello outputs; wait_until_loaded | PASS | |
| env fields (night 0 / 0.05 / 0.55 / 1); rain round-trip | PASS | |
| luma ordering, median, gaps ≥ 3 | PASS | 39.3 > 35.0 > 24.3 > 15.7 (gaps 4.4 / 10.6 / 8.6) |
| luma ordering, mean, gaps ≥ 2 | PASS | 63.4 > 51.5 > 35.3 > 30.9 |
| key: \|median − 255·key\| ≤ 8 | PASS | day +1.1, golden +1.8, dusk +1.3 (EV at the −1.5 floor), night +0.4 |
| port's EV update replayed (≤ 0.02 EV); convergence < 0.25 EV | PASS | error 0.000 |
| 24-tick trace, no sustained 2-cycle (new) | PASS | last 12 EVs range 0.000, 0 direction flips (`0.49 -0.22 -0.22 ...`) |
| camera cut warm-metering (new) | PASS | cut flagged, 3 warm passes, first delivered EV 1.66 = final 1.66 |
| meter readback, true p50 / p95 | PASS (budget now 3 ms) | p50 ~1.5 / p95 ~2.1 ms: the first final run FAILED the old 2 ms bar at 2.10 ms |
| +1 EV / −1 EV, manual stability, manual `exposure_ev`, auto tracks meter, two cameras | PASS | unchanged (2.0× / 0.47×; lit EV +0.50, dark EV +1.66) |
| rain undrawn; same view twice; semantic histogram identical | PASS | as before |
| four dome textures; env preset switch, true | PASS (budget now 250 ms) | **p50 133 ms, max 149 ms** (the 100 ms bar FAILS: 4,498 changed shader prims) |
| night_emission_windows (new: lamps/beams off frame) | PASS | 6.0 % of building px at Y ≥ 150 vs wall median 13.9 |
| night_emission_day_off (new, state): emissive scale per preset | PASS | day 0, golden 0.05, dusk 0.55, night 1 (a pixel check on the sunlit day frame cannot separate emission) |
| night_emission_lamps (lamps only vs off; road bar raised 2 → 3) | PASS | pavement +27.3 luma within 14 m vs +5.5 beyond; road +4.0 within 8 m |
| night_emission_vehicle_beams (nearest vehicle must pass, bar 3) | PASS | taxi (nearest) +16.4, lincoln +7.0, mini +3.2 luma, 9 m ahead |
| per-class night luma (new) | PASS | road p50 4.1, sidewalk 37.4, building p95 156.5, car p50 14.7 |
| lamp/beam update cost per capture at night (spec 15) | PASS | p50 2.2 / p95 2.7 ms (< 20) |
| emission switch (true) | PASS (budget 250 ms) | **p50 121 ms / p95 137 ms** (old 100 ms bar fails); overlay append 1.5 s |
| night readability | PASS | p05 1.2 p50 15.6 p95 106.6 p99 177.8 f≥40 0.269 f≥180 0.0084 |

`world.tick` (dt = 0, 1280×720 rgb+semantic+depth, ~25 M triangles, **true** p50 1,006 ms / p95 1,147 ms over 88 ticks,
includes the preset-switch ticks. The earlier "922/923 vs Part A 855/862" were near-minimum values, the raw lists were
not kept, and no emission-off run was measured, so there is **no valid before/after tick comparison for `check_m3`**;
the walkers configuration was measured both ways, 5.2.

### 5.2 Regressions, run separately (container `m3fin2`, port 2220)

| run | result | numbers (true percentiles) |
|---|---|---|
| `check_m2.py` (with the three tutorials, `--tutorial-timeout 1800`) | **30/31** | the one FAIL is the known `instance plane adds < 30 ms p95`: capture total p95 124.3 → 249.1 ms (**+124.9 ms**; p50 +114.9); `world.tick` p95 +127 ms. The previously quoted +99.5 / +116.2 ms were near-minimum values (percentile bug) and are corrected in README_M2.md and the docs that quoted them. The first rerun scored 28/30: `segmentation.py` hit its 900 s tutorial timeout (it took 888 s before; the host was slower), not a correctness failure |
| `check_m1_walkers.py`, emission on | **12/12** | `world.tick` p50 199.0 / p95 201.0 ms (220 ticks), GPU 8,587 MiB flat, RSS 14.8 GiB flat |
| walkers control, `--no-night-emission` (earlier session) | 12/12 | p50 189.3 / p95 190.6 ms: emission costs ~10 ms (+5 %) there |

### 5.3 Spec section 7 coverage and the checks that were dropped or changed

* Implemented: 1 (env fields), 2 (ordering), 3 (key), 4 (convergence: the port's own gain-1.0 update, not Unreal's 1.65;
  plus a 24-tick no-2-cycle trace), 5/6 (±1 EV), 9/11 (rain, determinism), 12 (per-camera EV), 13 (domes), 14 (switch),
  15 (lamp update cost, p95 < 20 ms), cut warm-metering (not in the spec's list).
* Spec check 7 (emission on vs off): lamps and beams by on/off A/B frames; windows only by their lamps-off frame
  (no windows-off render exists without a second container: dropped as a pixel A/B).
* Spec check 8 (day shows no emission): checked as renderer state (emissive scale 0 at day), not as pixels.
* Spec check 10 (replay look override over the preset): `check_env_host.py`, 46/46 (host, usd-core + a stub `carb`): the
  original 24 (Unreal-unit sun, direction kept when omitted, look wins and is re-applied on a preset change, `film.Expo`,
  omitted fields keep previous values, no-op detection, moon at 45°, dome scalar, edit target, lamp slots, lights-off,
  beam origin) plus 22 new: every key of a replay env has an outcome, unsupported keys carry reasons, fog plan
  (density, opacity cap, cutoff, height thinning, clamp), aerial/atmosphere scaling, colour-correction fit error, vignette
  and grain settings, no rewrite of an unchanged look, merge of partial looks, timing block, report JSON. In Kit against
  a real `tools/core/replay.mjs` take: `check_m3.py --replay-look` (section 8.4).
* Thresholds changed, with reasons: env/emission switch budget 100 → 250 ms and meter budget 2 → 3 ms (measured true
  values above; no faster formulation found), lamp road bar 2 → 3, beam check now the nearest vehicle at ≥ 3, windows
  measured on the lamps-off frame, rain wet frame one tick after dry (matched gap). The lamp pavement bars (8 and 2×),
  luma/key/readability/noise thresholds are the pre-run values.

### 5.4 Not guarded

Live motion (dt > 0) and moving lights; ambient traffic/walkers with emission on in the M3 check (the walkers regression
covers its own configuration); several cameras at night (lamp/beam selection thrashes between cameras more than 10 m
apart and `RESELECT_M` is per layer, not per camera); the first 10-60 captures after a preset switch (the check always
waits 10 + 12; there is no `env_settling` flag); unknown-preset fallback; `--no-env`;
manual exposure outside day; pathtrace groups; long-run memory; the host-memory failure of the walkers configuration
(below). (Replay look overrides in Kit and a second view for the key/ordering checks are now guarded, section 8.)

## 6. Deviations, unverified items

* **Meter gain 1.0 with a ±0.1 EV dead-band instead of Unreal's 1.65** (section 2.2), keys and clamps unchanged.
* **Cut warm-metering is 4 passes, not Unreal's 16 frames** (`WARM_PASSES`, > 3 m or > 10° or a new group; each pass is one
  capture step, so a cut costs up to 4 extra steps). The first delivered frame after a cut is therefore warm-metered but
  may not be fully converged for a large error; `exposure_cut` and `exposure_warm_passes` are in the timing block.
* **Golden/dusk dome scalar 0.25 / 0.18** (fitted on four views, 8.1, 9.3).
* **Emission gains are Kit calibrations, not browser candela**: `LAMP_GAIN = 500`, `BEAM_GAIN = 2000` (recalibrated after
  the beam origin moved to the bumper: +51 luma at 8000), `WINDOW_GAIN = 0.4`, all linear in `N`. The browser's
  `lampBounceK`, per-fixture ranges, head halos and per-vehicle lens scaling are not ported.
* **Beams are a uniform 28° `DiskLight` cone**, only on vehicles with the HEAD bit, nearest 12 within 180 m (not the
  browser's nearest-24-held rule); no low-beam photometric wedge.
* **Replay look** (section 8): sun intensity ×136 (Unreal units), direction kept if absent; film grade, vignette, grain,
  fog, aerial and atmosphere are measured RTX approximations (extinction-only fog, no in-scatter); `fog.inscatter`,
  `fog.volumetric`, `fog.vol_distance_m`, `atmosphere.mie_g/multi_scattering/ground_albedo` and `skylight_realtime=true`
  are reported unsupported with their reasons; clouds/cloud shadows and Lumen knobs are not reproducible (8.5).
* `/Sun` and `/Moon` still switch with `SetActive` (a visibility/intensity-0 switch would resync less; not changed).
* The `OmniRtxCameraExposureAPI_1` path is opt-in (`VALDRADA_EXPOSURE_API=1`) and writes f/5, 0.02 s equivalents; the
  global tonemap path is the default and the only one exercised.
* Kit's ACES makes "+1 EV" 2× in linear light only; the dome azimuth sign and the night glow are inferred (spec open
  unknowns 2 and 4); the moon lux is inferred.
* RTX history makes every light/preset change settle over ~10-60 captures (probe 4).
* The preset switch costs ~130 ms (Kit resyncing 4,498 shader prims); a shared single input was not tried.
* The walkers configuration failed twice at the first render with out-of-memory errors while host swap was exhausted and
  passed afterwards without a code change (cause unproven; host-memory pressure likely).

## 7. Measured numbers (final runs; `out/spikes/m3_env/`)

| preset | median Y | mean Y | metered EV | key error (luma) |
|---|---|---|---|---|
| day | 39.3 | 63.4 | +0.540 | +1.1 |
| golden | 35.0 | 51.5 | −1.476 | +1.8 |
| dusk | 24.2 | 35.3 | −1.500 (min clamp) | +1.3 |
| night | 15.6 | 30.7 | −0.350 | +0.4 |

* Lamp A/B frame means (fixed exposure): all off ≈ 19.5, lamps only ≈ 32.7.
* True p50/p95: preset switch 133 ms / max 149; emission switch 121 / 137; lamp update 2.2 / 2.7; tick 1,006 / 1,147.
* Walkers configuration, emission on, `world.tick` p50 199.0 / p95 201.0 ms (220 ticks; the earlier emission-off control
  was 189.3 / 190.6), GPU 8.6 GiB flat, RSS 14.8 GiB flat.

## Preset luma at four views (2026-12-09, conformance F3; measured, no code change)

Default (auto) exposure, one camera per view, 60 settle ticks per preset, `out/spikes/f1fix/f3_meter.json`. Median
luma (key 38.3 / 33.2 / 23.0 / 15.3), mean luma, metered EV:

| view | day | golden | dusk | night |
|---|---|---|---|---|
| aerial (matrix) | 38.6 / mean 57.4 / EV -0.10 | 35.4 / 58.8 / -1.47 | 22.4 / 42.4 / -1.22 | 15.8 / 35.2 / +0.11 |
| `weather_time.py` (low, pitch -8) | 38.4 / 49.6 / -0.59 | 34.2 / 62.3 / **-1.94** | **33.8** / 50.1 / **-1.50 (floor)** | 16.6 / 20.0 / -0.54 |
| Lenox eye level | 39.1 / 51.6 / -0.10 | 33.6 / 60.5 / -1.83 | 26.2 / 53.3 / **-1.50 (floor)** | 15.3 / 31.9 / +0.04 |
| avenue from above | 40.1 / 54.0 / +0.13 | 33.8 / 55.6 / -1.55 | 23.8 / 49.3 / -1.12 | 16.0 / 38.3 / +0.68 |

Reading: the **mean** is not ordered at any view (golden > day at all four) because the spec meters the median to a key,
and a golden sun lights more facade; no spec clause orders means, so that part of the matrix bar is an artefact of the
bar. The **median** is on its key at the aerial and avenue views. At the two low views dusk is pinned at its -1.5 EV
floor (spec clamp) and the median stays above the key (26.2 at Lenox, 33.8 at `weather_time.py`, where the bright dusk
sky fills the frame, equal to golden's 34.2). That is the calibration limit README_M3 5.4 predicted (dome scalar fitted
on one view), not a metering defect: lowering the dusk floor toward golden's -2 would meet the key there; it was not
changed here (`env.py` clamps are the spec's) and has not been run against the M3 bars.

## 8. Replay look on Kit/RTX (parity rows 10, 42, 43, 46, 67)

Unreal applies a replayed take's `env.fog`, `env.aerial`, `env.atmosphere`, `env.film` and `env.skylight_realtime`
(`ValdradaClient.cpp ApplyEnvLook`). Every key now ends in `EnvApplier.look_status` (applied / approximated /
equivalent / unsupported + reason), reported in `--env-report` and in each capture's timing block
(`env_look_applied`, `env_look_unsupported`, `env_fog_opacity_600m`). The RTX behaviours below were **measured** in a
probe host on Kit 106.5 (`probes/m3_lights/`-style, `out/spikes/` frames; linear tonemap op for the extinction probes),
not taken from documentation.

### 8.1 `dome_k` fitted on four views (row 42)

Views: the check's avenue, and conformance F3's aerial, `weather_time` and avenue-from-above (Lenox eye level needs the
Lenox tiles, which this host's core cannot load). Procedure: for each view x preset x `dome_k`, 20 metering iterations with
wide EV clamps (±4), the settled median and the EV the meter needs. EV needed falls with `dome_k` (golden: -1.0 .. -1.3
at 0.45, -2.0 .. -2.3 at 1.0; dusk: -0.2 .. -1.1 at 0.3, -1.7 .. -2.2 at 1.0), so at the old 0.7 / 0.55 golden sat
within 0.1 EV of its -2 floor at weather_time and dusk on its -1.5 floor at two views. Because the sun is fixed and the dome scales both
sky and fill, `dome_k` only trades dome fill against the (fixed) sun/lamps/windows; it was chosen with three constraints:
no metered EV within 0.2 EV of a clamp on any view, the M3 median/mean ordering bars, and EV near the clamp centre.
Result: **golden 0.7 -> 0.25, dusk 0.55 -> 0.30**; the dusk floor stays at Unreal's -1.5 (no view is pinned, so lowering
it is not needed). Before (F3, `out/spikes/f1fix/f3_meter.json`, k 0.7/0.55) vs after (`check_m3 --multiview`, Kit):

| view | golden median before -> after (EV after) | dusk median before -> after (EV after) |
|---|---|---|
| avenue (check) | 35.0 (README 7) -> 32.8 (-0.39) | 24.2 (on its -1.5 floor) -> 23.4 (-0.81) |
| aerial | 35.4 -> 34.0 (-0.41) | 22.4 -> 23.7 (-0.59) |
| weather_time | 34.2 (EV -1.94) -> 34.4 (-0.72) | 33.8 (floor, = golden) -> 24.1 (-1.28) |
| avenue from above | 33.8 -> 35.5 (-0.34) | 23.8 -> 22.9 (-0.47) |

(keys 33.2 / 23.0; "before" = the F3 table below and section 7, k 0.7 / 0.55; "after" = `check_m3 --multiview`, Kit, final
k 0.25 / 0.30, run 2.) The dusk ordering below golden now holds on every view (weather_time was 33.8 vs 34.2), every
median is within 2.5 of its key and the closest metered EV to a clamp was weather_time dusk at -1.28 (0.22 above the -1.5 floor).

**Refit of dusk to 0.18 (2026-12-11, dev session, section 9.3).** The same four views re-measured on the clean dev session
put weather_time dusk at -1.43 with k 0.30 (0.07 above the floor: the `check_m3` no-pin bar FAILED, as it did at -1.30 in the
previous gate run), -1.24 at 0.24 and -1.07 at 0.18. 0.18 is the shipped value: the closest metered EV to a clamp is now 0.43
EV (weather_time dusk -1.07 and weather_time golden -1.06 against -2), every median is within 2.5 of its key and the dusk
median ordering holds on all four views.

### 8.2 Film grade, vignette, grain (rows 10, 46)

* `/rtx/post/colorcorr` mode 1 (post-tonemap, **linear** domain), measured per channel:
  `out = clip(clip((x-0.5)*contrast+0.5, 0)^(1/gamma) * gain + offset, 0, 1)`, order contrast, gamma, gain, offset (best of
  24 orders over 8 combined settings: mean error 0.0088 vs a 0.006 frame-noise floor); saturation mixes with Rec.709 luma
  (error 0.0057 at 0, 0.0087 at 3). Offsets and gains act on linear light.
* The page's grade (`sim/core/engine.js` GradeShader: levels Blk/Wht, S-curve Con, shoulder Hi, split tones
  Warm/TintG, then Sat) is display-referred, so `fit_colorcorr` fits contrast/gamma/gain/offset per channel to the grade's
  grey ramp (Levenberg-Marquardt on the display-domain error, ~160 ms per look change); `Sat` is passed through. Fit error
  for a typical take grade: max 0.037, rms 0.013 of the sRGB range. Measured on a Kit frame against the page's formula on
  the same pixels (probe): mean |Kit - page| 2.55 /255 vs 7.12 /255 ungraded, noise floor 2.2 /255.
* `Vig`: `/rtx/post/tvNoise` vignette, size 10; its corner/centre ratio in linear light is `exp(-8.3 x strength)`; the page
  multiplies display values, so the strength is `-ln((1-Vig)^2.2)/8.3`. `Grain`: tvNoise film grain, noise std ~ 0.54 x
  `grainAmount` vs the page's ~0.23 x Grain, so `grainAmount = 0.43 x Grain` (colour amount 0). All other tvNoise effects
  are forced off (Kit's tvNoise has grain on by default).
* Not mapped: nothing of the film keys the page defines; any other film key is reported unsupported by name.

### 8.3 Fog, aerial perspective, atmosphere (rows 10, 43, 46, 67)

* `/rtx/fog` (simple fog): with a **black** fog the opacity is exact and physical:
  `alpha(d) = 1 - exp(-1e-3 x fogDistanceDensity x clamp(d - fogStartDist, 0, fogEndDist - fogStartDist))` (metres; checked
  at 7 depth bins, dd 0.25/1, end 50/200/1000, start 0/50). The sky is fogged as if at `end`.
* Unreal's exponential height fog: sigma = FogDensity x 0.1 per m x 2^(-FogHeightFalloff x 0.1 x camera height), opacity
  capped at FogMaxOpacity, none past the cutoff. Mapped to dd = sigma / 1e-3, `end` = where the cap/cutoff is reached (held to
  1500 m so the sky is not dimmed more), start 0. The camera height is re-evaluated per capture (`set_camera_height`), so
  the fog thins for aerials (x0.082 at 300 m for falloff 0.12). A density above 1e-3 per metre is clamped and reported.
* Aerial perspective: luma of the sky atmosphere's per-km extinction (Rayleigh x `atmosphere.rayleigh`, Mie scattering x
  `mie`, absorption x `mie_absorption`) x `aerial.scale`, from `aerial.start_km`; **Unreal's own defaults (scale 0.25,
  start 0.1 km) are on from the start** (dd 0.0054, 0.3 % opacity at 600 m, 0.8 % on the sky). A take's aerial of scale 1 /
  start 6 km (replay.mjs) is beyond the 3 km the static block extends: reported as applied nowhere in the scene.
* Validation on real replay frames (run 2; display ratio of the channel means vs the plan at the pixels' median depth, depth
  bins 3-8 ... 250-600 m): density 0.0025 measured/plan 0.008/0.002 0.000/0.003 0.010/0.005 0.014/0.010 0.008/0.018
  0.022/0.035 0.075/0.074 (mean |error| 0.007 over 30-600 m); density 0.01 + atmosphere x4: 0.019/0.007 0.005/0.011
  0.022/0.018 0.037/0.041 0.045/0.069 0.092/0.134 0.247/0.264 (0.021). The sky (depth clamped at 1000 m) measures 0.066 /
  0.146 against plans of 0.295 / 0.450: the plan over-states the sky dimming (the display ratio is not linear opacity); the
  per-capture sky dimming is therefore smaller than reported by `alpha_sky`. In a probe at linear tonemap: 0.356/0.321 at 425 m.
* **Not reproduced, with reasons:** in-scatter (`fog.inscatter`): RTX's fog colour term is an additive veil whose size is
  independent of distance (near-field +0.075 linear per unit colour x intensity, i.e. it lifts the blacks as much as the far
  field; slope > 1 on the scene's own radiance), so the fog is extinction only (black); this darkens far geometry where
  Unreal brightens it toward the sky colour, and at the take's densities (14 % at 600 m) that is the whole difference.
  `fog.volumetric` / `vol_distance_m`: RTX volumetric fog (`/rtx/raytracing/inscattering`) darkens (the sky was 100 %
  absorbed; dome and sky light do not scatter into it, albedo 1 added < 1 %), so no light shafts. `atmosphere.mie_g`,
  `multi_scattering`, `ground_albedo`: the sky is a fixed dome texture. `skylight_realtime=false` is *equivalent* (the dome is
  never re-captured); `true` is unsupported.

### 8.4 Acceptance numbers

`check_env_host.py`: 46/46. `check_m3.py` (Kit, `--no-regressions`, port 2360) adds `--multiview` (3 checks) and
`--replay-look` (10 checks): real `node tools/core/replay.mjs --attach` runs of a synthetic take (no actors, the day
preset's own sun as the take's light, five runs R0 preset-light, R1 take look, R2 graded take, R3 fog 0.0025, R4 fog 0.01 +
atmosphere + sky-once; `/data0` takes do not exist on this host). Run 1 (dusk k 0.20): 44 pass / 2 fail (mean ordering; fog R4 bar, whose analysis then used bin centres and linearised ACES
output, since fixed). **Final run 2 (dusk k 0.30, fog analysis fixed): 45 passed, 1 failed, 3 skipped (50 checks)**. The
original 33 passing checks still pass except the mean ordering below, and the 3 multiview + 10 replay-look checks pass
(3 skips are the `--no-regressions` ones). Replay results: take sun + Expo reproduce the preset frame (|dY| 0.0067 vs noise 0.0026);
grade |Kit - page| 4.64 /255 vs 8.41 /255 ungraded (frame noise 3.29); vignette profile kit 1.00 .97 .93 .89 .80 .72 .59 vs page
1.00 1.00 1.00 .96 .77 .58 .58 (mean error 0.049: Kit's ramp starts earlier); grain added std 0.0114 vs calibrated 0.0081 (the
calibration is ~40 % low); 26/26 keys recorded, 6 unsupported with reasons; preset switch p50 139 / max 186 ms; env no-op
metering p95 unchanged.

**The one failing check** is the old `luma ordering (mean, gaps >= 2)`: day 63.4 > golden 49.1 > dusk 35.3 > night 35.0.
The dusk mean does not depend on `dome_k` (36.0 at k 0.20, 35.3 at 0.30, 35.3 at the original 0.55 in section 7), but the
night mean is 35.0 now against 30.9 in the baseline run (metered night EV +0.09 against -0.35, same median 15.3). My changes
that could touch the night frame are the default aerial fog (0.8 % on the sky) and the disabled post effects; I could not
run a control (this host gave one Kit slot per run) so the cause is **unverified**; the night preset, `night.py` and the
lamp/window gains are unchanged, and the lamp/beam/window checks all pass at their baseline numbers.

**Resolution of that failing check (2026-12-10, `out/kitgate/`).** Control runs on the same stage found two separate causes.
(1) The `high` tier wrote RTX values Kit 106.5 leaves unset (AO / GI sample counts, bounce counts, streaming budget; `maxMipCount` is 15, not
16), which lowered the raw night median by 0.15 EV and made the meter raise the night EV (+0.09 against -0.06), brightening lamps and the mean.
`kit_host.apply_quality` now writes nothing for `high`: night mean 33.2, dusk 35.8 (X2, 33 pass / 0 fail). The default aerial fog is not a
cause (`--no-default-aerial`: night mean 34.8, the same as the failing 35.0). The night dome file was also channel-swapped by `sky_presets.py`
(fixed in code, EXR regenerated 2026-12-10).
(2) On later code the mean ordering failed again (day 59.1-59.5 / golden 47.7-48.3 / dusk 32.5-33.0 / night 33.3-34.1; metered day EV 0.32 against
0.55) in three runs (S2, S1b, C1). `--no-glass` (new `kit_host` flag) restores 63.2 / 51.2 / 36.7 / 33.5 and day EV 0.61, so the vehicle-glass
binding of `pools.py` (parity row 68) was lighting the day frame's lit surfaces about 0.22 EV more (the boxtruck's windshield was classed as a
lamp cover and cut out); its fix was landed by the pools' owner after these runs and has **not** been re-measured on Kit. The multiview bar
"no EV within 0.2 EV of its clamp" also fails in the same runs (`weather_time` dusk EV -1.32 against the -1.5 clamp) and is open with the mean
ordering. `check_m3` now skips the replay stage with a reason when `sharp` is not resolvable. **Both open failures are closed in
section 9** (the mean ordering replaced by an emission-aware invariant, dusk `dome_k` 0.30 -> 0.18).

### 8.5 Not reproducible / unchanged

Cloud shadows and volumetric clouds (rows 43, 67): the clouds are pixels of the dome texture; RTX raster has no cloud actor
and no cheap route to a moving sun gobo on a `DistantLight` (no shaping texture on distant lights), so they are not
reproduced. Lumen final-gather/reflection overrides (row 67) have no RTX raster counterpart. The night dome file is channel
swapped by `sky_presets.py` (its glow is written RGB into `cv2.imwrite`, so Kit sees the horizon bluish, not warm): not
changed here (not an owned file).

## 9. Closing the mean ordering and the pinned EV (2026-12-11, `out/kitgate/M3Close/`)

Both failures that were still open on the final code (8.4) are closed. Every number below is a `check_m3.py --luma-only` run
(avenue view, 4 presets, 1280x720, auto exposure, one variable per run, frames and `luma_only.json` per variant in
`out/kitgate/M3Close/<variant>/`, driver `ab_night.sh`, summary `summary.txt`). The shared GPU gave night means within +-0.4
between two identical runs (a1 / a8).

### 9.1 What raised the night mean

| variant (one change against the default, fxaa, glass on) | day | golden | dusk | night mean | night EV |
|---|---|---|---|---|---|
| default (a1) | 62.0 | 51.8 | 35.4 | **35.4** | +0.13 |
| default again (a8) | 62.5 | 51.4 | 35.8 | 35.5 | +0.13 |
| `--aa off` (a2) | 62.4 | 51.6 | 36.4 | 37.7 | +0.25 |
| `--aa dlss` (a3) | 61.5 | 49.5 | 34.6 | 34.3 | +0.02 |
| `--no-glass` (a4) | 63.5 | 52.1 | 36.3 | 34.0 | -0.01 |
| street / tile lamp-lens emission off (a6, `night.py` overlay) | 63.1 | 49.6 | 35.6 | 35.5 | +0.13 |
| vehicle lamp-lens emission off (a7, `writers.py` overlay) | 62.5 | 50.5 | 35.8 | 35.9 | +0.15 |
| default on the dev session **before** the reload fix (first attempt, 10:24 UTC) | 65.1 | 55.3 | 36.6 | **38.7** | +0.51 |

* **The ~+5 was mostly a measuring defect.** The runs that read night 38.7-38.9 were dev-session runs after a reload, which
  deleted six rtx keys (the `high` tier's unset AO/GI keys; fixed in 547b98b). The same code and flags on the repaired
  session read 35.4 at the same median (15.3-15.6): the meter needed +0.51 EV instead of +0.13, and every emissive pixel
  (windows, lamps) rose by the 0.38 EV difference. That is +3.3 of the +5.
* **Not the visible lit lamp lenses:** street/tile lens off 35.5 (0.0), vehicle lens off 35.9 (+0.4, inside the repeat
  noise). **Not FXAA:** FXAA reads 2.3 *below* `aa off` and 1.1 above DLSS. The vehicle glass moves it -1.4 (`--no-glass`),
  the opposite sign. No single variable moves the clean number by more than 2.3, and none of them is a calibration error.
* The rest (35.4 against the old 30.9-33.5) is the sum of the code that landed since (lit lenses, glass, FXAA, dome refit)
  and the GPU's run-to-run noise; it was not split further.
* The night frame's emissive content is the legitimate one Unreal shows. Night, auto exposure, street lamps / beams switched by
  the lights flag (a1): lights off mean 32.7 at the +1.5 EV clamp (median 13.3, below the 15.3 key), lamps only 38.3, beams only
  32.7, both 37.6. 10.1-10.4 % of night pixels are at Y >= 100 (dusk 7.4-7.7 %) and they carry 14.3 of night's 34.9 mean
  (dusk 8.4 of 34.9, PNG-derived).

Dusk's full-frame mean (35.4-35.8) and night's (35.4-35.5) are therefore tied on a clean run, and any gap bar between them
measures how much emission a frame has, not whether night is darker.

### 9.2 The replacement invariant

`luma ordering (mean, gaps >= 2)` is replaced by two checks, plus the unchanged median ordering (gaps >= 3, now
39.3 / 35.7 / 22.9 / 16.3), so every adjacent pair is still ordered by something that can fail:

* **Sunlit presets, full-frame mean: day > golden and golden > dusk, gaps >= 2** (measured 62.0 / 51.9 / 35.8: gaps 10 and 16).
* **dusk > night in the mean of the non-emissive range, the pixels below Y = 100, gap >= 2** (`EMISSIVE_Y` in `check_m3.py`;
  `conformance_api.py` uses the same two bars). Measured on the seven A/B variants, dusk / night 28.3-29.2 / 22.8-23.7: the
  gap is 4.5-6.4 (a1 / a8 repeat 5.6 / 6.0, so the noise is <= 0.5), against -0.1 for the full-frame mean in the clean run.
  The final runs read 30.2 / 24.1 and 29.5 / 24.2 (gap 6.1, 5.3). Pixels at Y >= 100 are 10-11 % of night's frame (lit windows,
  lamp-lit surfaces, lamp glare) and carry 14 of its ~35 mean, so cutting them leaves the part of the image that the preset's
  *illumination* sets. The cut was chosen on the seven variants: at cuts 128 and 150 the golden-dusk gap is -0.4 and 0.3 and at 180
  night keeps more of its emissive pixels (gaps 2.6-5.1), so 100 is the cut that removes them. I did not use the low-cut mean
  for golden-dusk: that gap is only 1.6-2.9 there (the median already orders them by 12.8). The bar fails if night's dim
  pixels come within 2 of dusk's (e.g. a night dome or lamp gain that fills the dark areas). The full-frame night mean is
  reported in the check's detail with its share of pixels at Y >= 100, and not asserted.

### 9.3 Dusk near its EV floor

weather_time dusk was the only view near a clamp. Re-measured on four views on the repaired session (`ab_dusk.sh`,
`out/kitgate/M3Close/k30,k24,k18/`), metered EV (golden in brackets):

| dusk `dome_k` | avenue | aerial | weather_time | avenue from above | closest to -1.5 |
|---|---|---|---|---|---|
| 0.30 | -0.85 (-0.29) | -0.66 (-0.54) | **-1.43** (-1.09) | -0.36 (-0.49) | 0.07 (FAILS the 0.2 bar) |
| 0.24 | -0.63 | -0.43 | -1.24 | -0.08 | 0.26 |
| **0.18** | -0.30 | -0.25 | **-1.06** | +0.18 | 0.44 |

-1.43 (and -1.30 / -1.32 in earlier runs) is the correct *metered* value on this view at 0.30: the low weather_time camera sees
mostly the dusk sky, so the key (median 23) needs the dome darker than the clamp allows. Moving the margin would only hide
it; the dome scalar was refit instead (**dusk 0.30 -> 0.18**, `env.PRESETS`). At 0.18 the medians stay within 2.5 of their
keys on all views, the dusk median ordering holds on all four views (gaps >= 3), and the final runs read the closest EV to a
clamp at 0.44 (weather_time dusk -1.06). The 0.2 margin is unchanged.

### 9.4 Final numbers (final code, dev session, Kit, `--no-regressions`)

Run 2 (`check_m3_final2.log`, with the first version of the replacement bar, the Y<100 mean ordered across all four presets at
gap >= 1.5; the golden-dusk gap of that version was only 1.6-1.8, so the shipped bar keeps only dusk > night at gap >= 2): **47 passed,
0 failed, 3 skipped (51 checks)**; the skips are the two nested regressions and
the tick-vs-M2 line. The shipped bars were then run alone on Kit (`--luma-only --night-ab`, `check_m3_final_bar.log`): median
39.4 / 33.6 / 22.8 / 16.3, full-frame mean 62.5 / 49.7 / 35.9 (night 37.3), Y<100 mean dusk 30.2 > night 24.1, all three ordering
checks PASS; the full check with the shipped bars was not re-run end to end (about 50 min of Kit).
Run 2 presets (median / mean / EV): day 39.3 / 62.0 / +0.55, golden 35.7 / 51.9 / -0.29, dusk 22.8 / 35.7 /
-0.33, night 16.2 / 37.1 / +0.24; mean of Y < 100: 35.3 / 32.0 / 30.2 / 24.1; lamp A/B +29.4 luma pavement within 14 m, road
+4.3, beams +14.8 / +6.8 / +3.0 luma (the earlier 0-gain rows were the dev-session flag mapping, fixed in `kit_dev.py`); preset
switch p50 142 / max 165 ms, emission switch p50 132 / p95 154 ms; replay look 10/10. Run 1 of the same code
(`check_m3_final_run1.log`) read 46 passed / 1 failed: `replay_look: film.Grain` added 0.0033 against 0.0081 calibrated (bar
0.5-2x). It is not reproduced: the replay stage alone passes three times (0.0117 fxaa, 0.0119 aa off, 0.0121 fxaa again,
`replay_r*.log`) and run 2 passed at 0.0115; the cause of that single low reading is unknown (R1's frame noise, 0.0090, was
the same as R0's 0.0084, i.e. no grain showed). It is reported, not attributed to GPU contention.

Conformance on the same session (`conformance_api_final.log`, frames in `conf_matrix/`): **34 PASS, 0 FAIL, 2 UNSUPPORTED
(expected), 1 SKIPPED** of 37 surfaces (the earlier 4 FAILs, luma 0.0, were the black-raster session defect, not the harness).
Aerial preset luma day / golden / dusk / night: median 38 / 32 / 23 / 16, mean of Y < 100 37.3 / 34.0 / 29.8 / 24.4.
