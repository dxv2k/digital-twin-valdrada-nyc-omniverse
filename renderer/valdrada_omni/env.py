"""M3 environment: the four presets of docs/specs/omniverse-m3-env-spec.md, applied to Kit/RTX, and the ported
Unreal exposure meter.

The core sends one small `env` object per state (`time_of_day`, `night`, `rain`, `clock`) and, for a replay, the
take-look overrides (`sun`, `film`, `fog`, `aerial`, `atmosphere`, `skylight_realtime`). Everything visual is derived
here from the numeric master table (section 5.7): the DistantLight's direction/colour/lux, the DomeLight's per-preset
texture and its azimuth alignment, the preset base exposure and the metering keys/clamps. `night` is authoritative for
Part B's night emission (this module records it and calls an optional hook; the emission itself is
export/night_windows.py wired by the night task).

A replay's look is applied with the closest RTX equivalents, each measured on Kit 106.5 (docs/reports/README_M3.md section 8):
`film` -> the exposure (Expo), `/rtx/post/colorcorr` (a per-channel fit of the page's grade + saturation) and the
`/rtx/post/tvNoise` vignette and grain; `fog`, `aerial`, `atmosphere` -> `/rtx/fog` distance fog (extinction only) at
the camera's height; `skylight_realtime` -> equivalent (false) or unsupported (true). Every key ends in
`EnvApplier.look_status` (applied / approximated / equivalent / unsupported + the reason), which the capture timing
block and the env report carry: nothing is logged once and dropped.

Only changes touch USD: a state whose preset/night/look are unchanged costs no attribute write. The switch cost is
measured on every real change (`apply_ms`, logged as `env switch_ms=`).

Runs inside Kit (pxr/carb imported lazily inside the Kit paths); the dataclasses, tables and the meter are plain
Python + numpy so the host-side checks can import them.
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# ---------------------------------------------------------------- the numeric master table (section 5.7)
PRESET_ORDER = ("day", "golden", "dusk", "night")
PRESETS = {
    "day":    {"night": 0.0, "elev": 42.0, "azim": 128.0, "sunk": 2.5, "expo": 1.0,
               "key": 0.15, "ev_min": -2.0, "ev_max": 3.0,
               "dome": "partly_cloudy_clamped.exr", "dome_k": 1.0, "fallback": (1.00, 0.93, 0.82)},
    "golden": {"night": 0.05, "elev": 15.0, "azim": 205.0, "sunk": 4.0, "expo": 1.2414,
               "key": 0.13, "ev_min": -2.0, "ev_max": 2.5,
               "dome": "golden_clamped.exr", "dome_k": 0.25, "fallback": (1.00, 0.86, 0.70)},
    "dusk":   {"night": 0.55, "elev": -3.0, "azim": 262.0, "sunk": 1.0, "expo": 1.4,
               "key": 0.09, "ev_min": -1.5, "ev_max": 2.0,
               "dome": "dusk_clamped.exr", "dome_k": 0.18, "fallback": (0.24, 0.24, 0.30)},
    "night":  {"night": 1.0, "elev": -14.0, "azim": 280.0, "sunk": 1.0, "expo": 1.5523,
               "key": 0.06, "ev_min": -1.0, "ev_max": 1.5,
               "dome": "night_glow.exr", "dome_k": 1.0, "fallback": (0.05, 0.04, 0.04)},
}
SUN_SCALE = 136.0            # Kit lux per Unreal key unit, anchored at the old 3.0 * 2^8.3 = 945.5 lux
SUN_ANGLE_DEG = 0.53         # Unreal's LightSourceAngle
DOME_INTENSITY = 1500.0      # base dome intensity; each preset row scales it by `dome_k` (docs/reports/README_M3.md section 1.3)
SUN_COLORS = {"golden": (1.00, 0.86, 0.70)}
SUN_COLOR_DEFAULT = (1.00, 0.97, 0.93)
MOON_INTENSITY = 5.44        # 0.04 * 136 (spec 5.6), [INFERENCE scale]
MOON_COLOR = (0.576, 0.680, 1.0)
MOON_ANGLE_DEG = 0.53

# Kit's fallback exposure path (the OmniRtxCameraExposureAPI_1 schema is not registered in Isaac Sim 4.5 / Kit 106.5;
# checked at setup). factor is proportional to /rtx/post/tonemap/exposureTime (Kit's defaults fNumber 5, filmIso 100 kept).
BASE_EXPOSURE_TIME = 0.02    # Kit 106.5 default /rtx/post/tonemap/exposureTime (measured); see docs/reports/README_M3.md
EXPOSURE_TIME_MIN = 1e-9
EXPOSURE_TIME_MAX = 2.0
WARM_PASSES = 4              # max step+read+meter passes after a camera cut (Unreal: WarmFramesOnCut = 16)
CUT_M = 3.0                  # Unreal ValdradaCapture.cpp:78-79: a cut is a move above 3 m or a turn above 10 deg
CUT_DEG = 10.0
EXPOSURE_K = 0.0             # additive EV calibration for Kit's exposure scale (+1 EV test, docs/reports/README_M3.md)
# The dome's bright texel azimuth -> Kit's latlong Y rotation. The [INFERENCE] convention was verified on the day
# dome (check_m3 dome azimuth probe): a positive USD rotateY moves the texture's u=0 edge from +X toward -Z, so the
# client azimuth of a texel advances with -rotation; hence rotation = tex_azim - preset_azim.
DOME_ROTATION_SIGN = -1.0



def _finite(value, default=0.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return float(default)
    return v if math.isfinite(v) else float(default)


def _pct_dict(values: list[float]) -> dict:
    if not values:
        return {"n": 0, "p50": None, "p95": None, "max": None}
    a = np.asarray(values, np.float64)
    return {"n": int(a.size), "p50": round(float(np.percentile(a, 50)), 4),
            "p95": round(float(np.percentile(a, 95)), 4), "max": round(float(a.max()), 4)}


def _base_ev(expo: float) -> float:
    return math.log2(expo) if expo and expo > 0 else 0.0


@dataclass
class EnvState:
    """The core's env object, normalised (unknown presets fall back to the day row but keep their name)."""

    time_of_day: str = "day"
    night: float = 0.0
    rain: float = 0.0
    clock: float = 0.0
    look: dict = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, env: dict | None) -> "EnvState":
        env = dict(env or {})
        name = str(env.get("time_of_day") or "day")
        night = env.get("night")
        look = {k: env[k] for k in ("sun", "film", "fog", "aerial", "atmosphere", "skylight_realtime")
                if env.get(k) is not None}
        return cls(time_of_day=name,
                   night=_finite(night, PRESETS.get(name, PRESETS["day"])["night"]),
                   rain=_finite(env.get("rain"), 0.0),
                   clock=_finite(env.get("clock"), 0.0),
                   look=look)

    @property
    def preset(self) -> str:
        return self.time_of_day if self.time_of_day in PRESETS else "day"


def preset_row(name: str) -> dict:
    return PRESETS.get(name, PRESETS["day"])


def sun_tosun(row: dict) -> tuple[float, float, float]:
    """(x, y, z) direction toward the sun, metre frame x east, y up, z south (section 2.3)."""
    el, az = math.radians(row["elev"]), math.radians(row["azim"])
    return (math.cos(el) * math.sin(az), math.sin(el), -math.cos(el) * math.cos(az))


def sun_lux(row: dict) -> float:
    el = math.radians(row["elev"])
    return SUN_SCALE * 3.4 * math.sqrt(max(math.sin(el), 0.0)) * row["sunk"]


def sun_visible(row: dict) -> bool:
    return row["elev"] > -1.0


def sun_color(name: str, row: dict) -> tuple[float, float, float]:
    return SUN_COLORS.get(name, SUN_COLOR_DEFAULT)


def night_scale(night: float) -> float:
    """The emissive/lamp scalar for this night value (Part B consumes it; recorded here)."""
    return max(0.0, min(1.0, night))


def dome_intensity(row: dict) -> float:
    """Dome radiance for a preset: the common base times the row's calibration gain (1.0 for day and night)."""
    return DOME_INTENSITY * float(row.get("dome_k", 1.0))


def dome_file(repo: Path, row: dict) -> Path:
    return Path(repo) / "out" / "usd" / "sky" / row["dome"]


_SIDECARS: dict[str, dict] = {}


def dome_sidecar(repo: Path, row: dict) -> dict:
    path = dome_file(repo, row).with_suffix(".json")
    key = str(path)
    if key not in _SIDECARS:
        try:
            _SIDECARS[key] = json.loads(path.read_text())
        except (OSError, ValueError):
            _SIDECARS[key] = {}
    return _SIDECARS[key]


def dome_rotation(repo: Path, name: str, row: dict) -> float:
    """Y rotation that puts the texture's brightest texel under the preset sun (section 5.3)."""
    az = dome_sidecar(repo, row).get("azimuth_deg")
    if az is None or name == "night":
        return 0.0
    return DOME_ROTATION_SIGN * (float(az) - float(row["azim"]))


def dome_fallback_color(row: dict) -> tuple[float, float, float]:
    return tuple(float(v) for v in row["fallback"])


# ---------------------------------------------------------------- replay look -> RTX (parity rows 10, 43, 46, 67)
# Unreal applies `env.film`, `env.fog`, `env.aerial`, `env.atmosphere` and `env.skylight_realtime` of a replayed take
# (the Unreal client's ValdradaClient.cpp ApplyEnvLook). Every key has an RTX equivalent below or an explicit reason in
# `EnvApplier.look_status`; the formulas are the behaviour *measured* on Kit 106.5 (docs/reports/README_M3.md section 8), not documented ones.
LUMA709 = np.array((0.2126, 0.7152, 0.0722))
FILM_DEFAULT = {"Sat": 1.0, "Con": 0.0, "Blk": 0.0, "Wht": 1.0, "Hi": 0.0, "Warm": 0.0, "TintG": 0.0}
# `/rtx/post/colorcorr` mode 1 (post-tonemap, linear domain), measured order per channel:
#   out = clip(clip((x - 0.5) * contrast + 0.5, 0) ** (1 / gamma) * gain + offset, 0, 1); saturation mixes with Rec.709 luma
COLORCORR_LO = np.array((0.0, 0.2, 0.0, -1.0))          # contrast, gamma, gain, offset (the settings' declared ranges)
COLORCORR_HI = np.array((10.0, 10.0, 10.0, 1.0))
# `/rtx/post/tvNoise` (vignette, film grain): measured corner/centre ratio of the vignette in LINEAR light is exp(-8.3 *
# strength) at size 10; the page multiplies DISPLAY values, so the linear corner ratio to match is (1 - Vig)^2.2. Film grain
# adds a display-domain noise of std ~ 0.54 * grainAmount; the page's grain has std ~ 0.23 * Grain (docs/reports/README_M3.md section 8.2).
VIG_SIZE = 10.0
VIG_STRENGTH_K = 8.3
DISPLAY_GAMMA = 2.2
GRAIN_AMOUNT_PER_PAGE = 0.43
# the sky atmosphere's defaults per km (Unreal SkyAtmosphereComponent), the aerial perspective's extinction
UE_RAYLEIGH_KM = (0.005802, 0.013558, 0.0331)
UE_MIE_SCATTER_KM = 0.003996
UE_MIE_ABSORB_KM = 0.00444
AERIAL_SCALE_DEFAULT = 0.25      # ValdradaClient.cpp SetupEnvironment: SetAerialPespectiveViewDistanceScale(0.25)
AERIAL_START_KM_DEFAULT = 0.1    # USkyAtmosphereComponent::AerialPerspectiveStartDepth default
# UE exponential height fog: FogDensity is x1e-3 per cm, FogHeightFalloff x1e-3 per cm (base 2): per metre x0.1 each
UE_FOG_PER_M = 0.1
UE_FALLOFF_PER_M = 0.1
FOG_HEIGHT_M = 0.0               # the fog actor is spawned at the world origin
# `/rtx/fog` (simple fog) distance extinction, measured with a black fog: alpha(d) = 1 - exp(-RTX_SIGMA_PER_DD * dd *
# clamp(d - start, 0, end - start)), dd = /rtx/fog/fogDistanceDensity in [0, 1], metres
RTX_SIGMA_PER_DD = 1.0e-3
AERIAL_SCENE_LIMIT_M = 3000.0    # an aerial starting beyond this has no geometry to act on in the 24-tile block


def _num(d: dict | None, key: str, default: float) -> float:
    try:
        v = float((d or {}).get(key, default))
    except (TypeError, ValueError):
        return float(default)
    return v if math.isfinite(v) else float(default)


def srgb_to_lin(u):
    u = np.asarray(u, np.float64)
    return np.where(u <= 0.04045, u / 12.92, ((u + 0.055) / 1.055) ** 2.4)


def lin_to_srgb(x):
    x = np.clip(np.asarray(x, np.float64), 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * x ** (1.0 / 2.4) - 0.055)


def _smoothstep(a: float, b: float, x):
    t = np.clip((np.asarray(x, np.float64) - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def web_grade(u, film: dict) -> np.ndarray:
    """The page's grade (sim/core/engine.js GradeShader, which M_bx_film ports) on display values `u` of a grey
    input; (3, N) display values. Saturation and the spatial terms (vignette, grain) are separate settings."""
    f = {**FILM_DEFAULT, **{k: float(v) for k, v in film.items() if k in FILM_DEFAULT}}
    u = np.asarray(u, np.float64)
    t = np.clip((u - f["Blk"]) / max(f["Wht"] - f["Blk"], 0.5), 0.0, 1.0)
    t = t + (t * t * (3.0 - 2.0 * t) - t) * f["Con"]
    t = t + f["Hi"] * _smoothstep(0.55, 1.0, t) * (1.0 - t) * 4.0
    shw = 1.0 - _smoothstep(0.10, 0.72, t)
    tint = f["TintG"] * (0.35 + t * 0.65)
    out = np.stack([t + f["Warm"] * shw - 0.55 * tint,
                    t + 0.45 * f["Warm"] * shw + tint,
                    t - 0.6 * f["Warm"] * shw - 0.4 * tint])
    out = out + np.array((0.005, 0.006, 0.01))[:, None] * (1.0 - LUMA709 @ out)
    return np.clip(out, 0.0, 1.0)


def web_grade_image(rgb01, film: dict, *, vignette: bool = True) -> np.ndarray:
    """The whole page grade (engine.js GradeShader without its sharpen/chromatic terms) on a display-referred HxWx3 image in
    0..1: the reference the Kit grade is measured against (check_m3, docs/reports/README_M3.md section 8.2)."""
    f = {**FILM_DEFAULT, **{k: float(v) for k, v in film.items() if k in FILM_DEFAULT or k == "Vig"}}
    c = np.asarray(rgb01, np.float64)
    c = np.clip((c - f["Blk"]) / max(f["Wht"] - f["Blk"], 0.5), 0.0, 1.0)
    c = c + (c * c * (3.0 - 2.0 * c) - c) * f["Con"]
    c = c + f["Hi"] * _smoothstep(0.55, 1.0, c) * (1.0 - c) * 4.0
    l0 = c @ LUMA709
    shw = (1.0 - _smoothstep(0.10, 0.72, l0))[..., None]
    c = c + np.array((f["Warm"], f["Warm"] * 0.45, -f["Warm"] * 0.6)) * shw
    c = c + np.array((-f["TintG"] * 0.55, f["TintG"], -f["TintG"] * 0.4)) * (0.35 + l0 * 0.65)[..., None]
    l = (c @ LUMA709)[..., None]
    c = l + f["Sat"] * (c - l)
    c = c + np.array((0.005, 0.006, 0.01)) * (1.0 - l)
    if vignette and f.get("Vig", 0.0) > 0.0:
        h, w = c.shape[:2]
        qy, qx = np.mgrid[0:h, 0:w]
        q2 = ((qx + 0.5) / w - 0.5) ** 2 + ((qy + 0.5) / h - 0.5) ** 2
        c = c * (1.0 - f["Vig"] * _smoothstep(0.35, 0.95, q2 * 2.6))[..., None]
    return np.clip(c, 0.0, 1.0)


def colorcorr_curve(x, p) -> np.ndarray:
    """The measured `/rtx/post/colorcorr` (mode 1) transfer for one channel; p = (contrast, gamma, gain, offset)."""
    con, gam, gain, off = p
    return np.clip(np.power(np.maximum((np.asarray(x, np.float64) - 0.5) * con + 0.5, 0.0), 1.0 / gam) * gain + off, 0.0, 1.0)


def _fit_channel(x: np.ndarray, target: np.ndarray) -> tuple[np.ndarray, float, float]:
    """Levenberg-Marquardt on the display-domain residual (the eye's metric), several starts, mild pull to identity."""
    tgt = lin_to_srgb(target)
    ident = np.array((1.0, 1.0, 1.0, 0.0))
    reg = 2e-3

    def resid(p):
        return np.concatenate([lin_to_srgb(colorcorr_curve(x, p)) - tgt, reg * (p - ident)])

    best = None
    for p0 in ((1.0, 1.0, 1.0, 0.0), (1.2, 1.0, 1.0, 0.0), (0.8, 1.2, 1.0, 0.0), (1.0, 1.0, 1.1, -0.02), (1.0, 1.0, 0.9, 0.02)):
        p = np.array(p0, np.float64)
        err = resid(p)
        lam = 1e-3
        for _ in range(100):
            jac = np.empty((err.size, 4))
            for k in range(4):
                q = p.copy()
                q[k] += 1e-6
                jac[:, k] = (resid(q) - err) / 1e-6
            step = -np.linalg.solve(jac.T @ jac + lam * np.eye(4), jac.T @ err)
            pn = np.clip(p + step, COLORCORR_LO, COLORCORR_HI)
            en = resid(pn)
            if (en ** 2).sum() < (err ** 2).sum():
                p, err, lam = pn, en, lam * 0.3
            else:
                lam *= 10.0
            if np.abs(step).max() < 1e-10 or lam > 1e12:
                break
        cost = float((err ** 2).sum())
        if best is None or cost < best[2]:
            best = (p, float(np.abs(err[:x.size]).max()), cost)
    return best[0], best[1], float(np.sqrt((best[2] / x.size)))


def fit_colorcorr(film: dict) -> dict:
    """RTX colour-correction parameters whose per-channel transfer approximates the page's grade (levels, S-curve,
    shoulder, warm and green-magenta split tones) on a grey ramp; saturation is the page's own. Returns the settings,
    the max and rms display error of the fit (0..1 of the sRGB range) and whether the grade is the identity."""
    f = {**FILM_DEFAULT, **{k: float(v) for k, v in film.items() if k in FILM_DEFAULT}}
    sat = max(0.0, f["Sat"])
    non_ident = any(abs(f[k] - FILM_DEFAULT[k]) > 1e-6 for k in ("Con", "Blk", "Wht", "Hi", "Warm", "TintG"))
    out = {"identity": not non_ident and abs(sat - 1.0) < 1e-6, "saturation": [sat] * 3,
           "contrast": [1.0] * 3, "gamma": [1.0] * 3, "gain": [1.0] * 3, "offset": [0.0] * 3, "max_err": 0.0, "rms_err": 0.0}
    if not non_ident:
        return out
    u = np.linspace(0.03, 0.97, 28)
    x = srgb_to_lin(u)
    tgt = srgb_to_lin(web_grade(u, f))
    for c in range(3):
        p, e_max, e_rms = _fit_channel(x, tgt[c])
        out["contrast"][c], out["gamma"][c], out["gain"][c], out["offset"][c] = (float(v) for v in p)
        out["max_err"] = max(out["max_err"], e_max)
        out["rms_err"] = max(out["rms_err"], e_rms)
    return out


def vignette_strength(vig: float) -> float:
    """tvNoise vignetting strength whose corner darkening equals the page's `Vig` (1 - Vig of the display value at the corner)."""
    corner = max(1.0 - min(max(vig, 0.0), 0.95), 1e-3) ** DISPLAY_GAMMA
    return float(min(2.0, max(0.0, -math.log(corner) / VIG_STRENGTH_K)))


def grain_amount(grain: float) -> float:
    return float(min(0.2, max(0.0, GRAIN_AMOUNT_PER_PAGE * grain)))


# The fog stops accumulating at `end`; Kit fogs the sky as if it were at `end`, so a long end dims the sky (measured: a
# black fog took 61 % off the sky at end = 1000, density 1). Capped here; see docs/reports/README_M3.md section 8.3.
FOG_END_MAX_M = 1500.0
# `/rtx/fog` fog colour. Black = extinction only: RTX's in-scatter term is an additive veil that lifts the blacks and
# the near field as much as the far one (measured, docs/reports/README_M3.md section 8.3), so no in-scatter is added.
FOG_COLOR = (0.0, 0.0, 0.0)


def aerial_sigma(aerial: dict | None, atmosphere: dict | None) -> tuple[float, float]:
    """(extinction per metre, start in metres) of Unreal's aerial perspective: the Rec.709 luma of the sky atmosphere's
    per-km extinction (Rayleigh + Mie scattering + Mie absorption, each scaled by the take's `atmosphere`) times the
    aerial view-distance scale; Unreal's defaults without an `aerial`/`atmosphere` object."""
    scale = max(0.0, _num(aerial, "scale", AERIAL_SCALE_DEFAULT))
    start_km = max(0.0, _num(aerial, "start_km", AERIAL_START_KM_DEFAULT))
    ray = max(0.0, _num(atmosphere, "rayleigh", 1.0))
    mie = max(0.0, _num(atmosphere, "mie", 1.0))
    absorb = max(0.0, _num(atmosphere, "mie_absorption", 1.0))
    ext = [UE_RAYLEIGH_KM[c] * ray + UE_MIE_SCATTER_KM * mie + UE_MIE_ABSORB_KM * absorb for c in range(3)]
    return float(LUMA709 @ np.array(ext)) / 1000.0 * scale, start_km * 1000.0


def fog_alpha(plan: dict, d: float) -> float:
    """Opacity of the RTX distance fog of `plan` at distance `d` m (the measured model)."""
    if not plan["enabled"]:
        return 0.0
    run = min(max(d - plan["start_m"], 0.0), max(plan["end_m"] - plan["start_m"], 0.0))
    return 1.0 - math.exp(-RTX_SIGMA_PER_DD * plan["dd"] * run)


def fog_plan(fog: dict | None, aerial: dict | None, atmosphere: dict | None, cam_h: float = 0.0) -> dict:
    """`/rtx/fog` distance-fog parameters for Unreal's exponential height fog (`fog`) plus aerial perspective.

    Unreal: extinction per metre sigma = FogDensity x 0.1 x 2^(-FogHeightFalloff x 0.1 x (camera height - fog height)),
    opacity 1 - exp(-sigma d) capped at FogMaxOpacity and none beyond FogCutoffDistance. Kit's simple fog is
    1 - exp(-1e-3 x dd x clamp(d - start, 0, end - start)) (measured), so dd = sigma / 1e-3 (at most 1: a take's fog
    denser than 1e-3 per metre is clamped, `clamped`) and `end` is where Unreal's opacity cap (or cutoff) is reached. The
    height falloff is taken at the camera's height (the camera is re-evaluated per capture), not along each ray."""
    sa, start_a = aerial_sigma(aerial, atmosphere)
    aerial_acts = sa > 0.0 and start_a < AERIAL_SCENE_LIMIT_M
    sf, cap = 0.0, FOG_END_MAX_M
    if fog:
        dens = max(0.0, _num(fog, "density", 0.02))
        fall = max(0.0, _num(fog, "falloff", 0.2))
        max_op = min(1.0, max(0.0, _num(fog, "max_opacity", 1.0)))
        cutoff = _num(fog, "cutoff_m", 0.0)
        sf = dens * UE_FOG_PER_M * 2.0 ** (-fall * UE_FALLOFF_PER_M * max(0.0, cam_h - FOG_HEIGHT_M))
        if sf > 0.0:
            if max_op < 1.0:
                cap = min(cap, -math.log(max(1.0 - max_op, 1e-6)) / sf)
            if cutoff > 0.0:
                cap = min(cap, cutoff)
    sigma = sf + (sa if aerial_acts else 0.0)
    start = 0.0 if sf > 0.0 else (start_a if aerial_acts else 0.0)
    end = max(start + 1.0, cap if sf > 0.0 else start + FOG_END_MAX_M)
    plan = {"enabled": sigma > 1e-9, "sigma_per_m": sigma, "sigma_fog": sf, "sigma_aerial": sa if aerial_acts else 0.0,
            "aerial_start_m": start_a, "aerial_in_scene": bool(aerial_acts),
            "dd": min(1.0, sigma / RTX_SIGMA_PER_DD), "clamped": sigma > RTX_SIGMA_PER_DD,
            "start_m": start, "end_m": min(end, 1.0e6), "cam_h": float(cam_h)}
    plan["alpha_100m"] = fog_alpha(plan, 100.0)
    plan["alpha_600m"] = fog_alpha(plan, 600.0)
    plan["alpha_sky"] = fog_alpha(plan, 1.0e9)
    return plan


# ---------------------------------------------------------------- the meter (Unreal UECapture.cpp:442-462)
def luma_histogram(rgb: np.ndarray) -> tuple[np.ndarray, int]:
    """Every 4th pixel, Rec.709 on sRGB bytes: luma8 = min(255, (54R + 183G + 19B) >> 8)."""
    flat = np.asarray(rgb)
    if flat.ndim != 3 or flat.shape[2] < 3:
        raise ValueError(f"meter needs HxWx(3|4) uint8, got {flat.shape}")
    sub = flat.reshape(-1, flat.shape[2])[::4, :3]
    # uint16 is enough: 54*255 + 183*255 + 19*255 = 65280 < 2^16 (measured 1.35 ms p50 at 1280x720, vs 4.7 ms for
    # a strided (N,3) cast)
    luma = (sub[:, 0].astype(np.uint16) * 54 + sub[:, 1].astype(np.uint16) * 183
            + sub[:, 2].astype(np.uint16) * 19) >> 8
    hist = np.bincount(luma.astype(np.intp), minlength=256)
    return hist, int(luma.size)


def hist_median(hist: np.ndarray) -> int:
    n = int(hist.sum())
    if n <= 0:
        return 0
    return int(np.searchsorted(np.cumsum(hist) * 2, n, side="left"))


def meter_ev(rgb: np.ndarray, *, ev: float, key: float, ev_min: float, ev_max: float) -> dict:
    """One Unreal meter update from the just-read display-referred RGB; returns the diagnostics."""
    t0 = time.perf_counter()
    hist, samples = luma_histogram(rgb)
    median = hist_median(hist)
    ms = (time.perf_counter() - t0) * 1000.0
    m = max(1, median) / 255.0
    step = 0.0
    if m > 0 and key > 0:
        # Omniverse-port deviation from Unreal's gain: the ACES toe makes d log M / d EV > 1 on the night staircase,
        # so the fixed 1.65 gain 2-cycles. Gain 1.0 with a +-0.1 EV dead-band keeps the same keys/clamps.
        step = min(2.0, max(-2.0, 1.0 * math.log2(key / m)))
        if abs(step) < 0.1:
            step = 0.0
    new_ev = min(ev_max, max(ev_min, ev + step))
    return {"ev": new_ev, "prev_ev": ev, "step": step, "median": median, "M": m, "samples": samples,
            "hist": hist, "meter_ms": ms}


# ---------------------------------------------------------------- the Kit applier
class EnvApplier:
    """Preset/night/look application to `/Sun`, `/Env` and the RTX settings; no writes when nothing changed."""

    def __init__(self, stage, repo: Path, *, log=print, report_path: str | os.PathLike | None = None,
                 enabled: bool = True, default_aerial: bool = True):
        self.stage = stage
        self.repo = Path(repo)
        self.log = log
        self.enabled = bool(enabled)
        self.report_path = Path(report_path) if report_path else None
        self.preset = None
        self.preset_name = None
        self.night = None
        self.rain = 0.0
        self.clock = 0.0
        self.base_ev = 0.0
        self.look: dict = {}
        self.look_key: str | None = None
        self.applies = 0
        self.switches = 0
        self.apply_ms = 0.0
        self.last_switch_ms = 0.0
        self.history: list[dict] = []
        self._sun_prim = None
        self._dome_prim = None
        self._moon_prim = None
        self._rtx_cache: dict = {}
        # Unreal keeps a key's last value until the take sets it again; without a take Unreal's default aerial perspective
        # acts (default_aerial=False seeds scale 0: no fog before a take sets one, the A/B control)
        self._look_merged: dict = {} if default_aerial else {"aerial": {"scale": 0.0}}
        self._film: dict = {}
        self.look_status: dict[str, dict] = {}
        self.fog_state: dict = {}
        self.grade: dict = {}
        self.cam_h = 0.0
        self._ignored_logged: set[str] = set()
        self._preset_changed = True
        self._noop_ms: list[float] = []
        self.night_hook = None        # Part B: callable(night) -> None
        self.emissive_scale = 0.0
        self._setup()
        if self.enabled:
            self._apply_static()

    # ------------------------------------------------------------ prims and one-time settings
    def _setup(self) -> None:
        self._sun_prim = self.stage.GetPrimAtPath("/Sun")
        self._dome_prim = self.stage.GetPrimAtPath("/Env")
        self._moon_prim = self.stage.GetPrimAtPath("/Moon")

    def _apply_static(self) -> None:
        import carb.settings
        from pxr import Usd, UsdLux

        cs = carb.settings.get_settings()
        cs.set("/rtx/post/tonemap/op", 6)                 # ACES (owner decision; no AgX; the 106.5 default is 6)
        # Kit's own auto exposure would fight the Python meter (it aims at /rtx/post/histogram/whiteScale);
        # the port owns exposure, so it is switched off explicitly.
        cs.set("/rtx/post/histogram/enabled", False)
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            if not self._dome_prim:
                self._dome_prim = UsdLux.DomeLight.Define(self.stage, "/Env").GetPrim()
            if not self._sun_prim:
                self._sun_prim = UsdLux.DistantLight.Define(self.stage, "/Sun").GetPrim()
                self.log("env        : created /Sun (the stage had none)")
        sun = UsdLux.DistantLight(self._sun_prim)
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            sun.GetExposureAttr().Set(0.0)
            sun.GetAngleAttr().Set(SUN_ANGLE_DEG)
            en = sun.GetEnableColorTemperatureAttr()
            if en:
                en.Set(False)
        # the moon (parity row 67): a small fill when the sun is below the horizon
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            if not self._moon_prim:
                self._moon_prim = UsdLux.DistantLight.Define(self.stage, "/Moon").GetPrim()
            moon = UsdLux.DistantLight(self._moon_prim)
            moon.GetIntensityAttr().Set(MOON_INTENSITY)
            moon.GetExposureAttr().Set(0.0)
            moon.GetAngleAttr().Set(MOON_ANGLE_DEG)
            moon.GetColorAttr().Set(MOON_COLOR)
            self._moon_prim.SetActive(False)
        self.log(f"env        : ACES op=6, Kit auto exposure off "
                 f"(/rtx/post/histogram/enabled={cs.get('/rtx/post/histogram/enabled')}), "
                 f"sun angle {SUN_ANGLE_DEG} deg, moon {MOON_INTENSITY} lux (hidden)")
        self._init_post()

    # ------------------------------------------------------------ public: one env message
    def apply(self, env: dict | None, *, source: str = "state") -> dict:
        """Apply one hello/state env; returns the report. Writes USD only when something changed."""
        t0 = time.perf_counter()
        env = dict(env or {})
        if self.preset is not None:                      # a state that omits a field keeps the previous value
            for key, prev in (("time_of_day", self.preset_name), ("night", self.night), ("rain", self.rain)):
                if env.get(key) is None:
                    env[key] = prev
        st = EnvState.from_mapping(env)
        first = self.preset is None
        preset_changed = first or st.preset != self.preset
        night_changed = first or abs(st.night - (self.night if self.night is not None else -1e9)) > 1e-4
        look_key = json.dumps(st.look, sort_keys=True) if st.look else None
        look_changed = bool(st.look) and (look_key != self.look_key)
        rain_changed = first or abs(st.rain - self.rain) > 1e-9
        changed = preset_changed or night_changed or look_changed or rain_changed

        night_hook_due = False
        self._preset_changed = preset_changed
        if preset_changed:
            t = time.perf_counter()
            self._apply_preset(st.preset, st.time_of_day)
            preset_ms = (time.perf_counter() - t) * 1000.0
            self.preset = st.preset
            self.preset_name = st.time_of_day
            self.base_ev = _base_ev(preset_row(st.preset)["expo"])
            night_hook_due = True
        if night_changed:
            self.night = st.night
            self.emissive_scale = night_scale(st.night)
            night_hook_due = True
        if night_hook_due and self.night_hook is not None:
            try:
                self.night_hook(self.night)
            except Exception as exc:                      # noqa: BLE001 - Part B must not break env
                self.log(f"env        : night hook failed ({exc!r})")
        if st.look:
            if look_changed or (preset_changed and self.look_key is not None):
                self._apply_look(st.look, force=preset_changed)
                self.look_key = look_key
                self.look = dict(st.look)
        self.rain = st.rain
        self.clock = st.clock
        self.applies += 1
        if changed:
            self.switches += 1
            self.last_switch_ms = (time.perf_counter() - t0) * 1000.0
        self.apply_ms = (time.perf_counter() - t0) * 1000.0
        if not changed:
            self._noop_ms.append(self.apply_ms)
            if len(self._noop_ms) > 500:
                del self._noop_ms[:-500]
        report = self.report(changed=changed, source=source)
        if changed:
            self.history.append(report)
            if len(self.history) > 500:
                del self.history[:-500]
            self._write_report()
            sun = report["sun"]
            self.log(f"env applied: preset={report['preset']} sun={sun['intensity']:.1f} "
                     f"on={str(sun['visible']).lower()} night={report['night']:.3f} rain={report['rain']:.3f} "
                     f"exposure={report['base_ev']:.4f} "
                     f"switch_ms={self.last_switch_ms:.2f}")
        return report

    # ------------------------------------------------------------ preset
    def _apply_preset(self, name: str, raw_name: str) -> None:
        from pxr import Gf, Usd, UsdGeom, UsdLux

        row = preset_row(name)
        if raw_name not in PRESETS:
            self.log(f"env        : unknown time_of_day {raw_name!r}; the day preset's look is used")
        tosun = sun_tosun(row)
        q = Gf.Rotation(Gf.Vec3d(0, 0, 1), Gf.Vec3d(*tosun)).GetQuat()
        rot = (Gf.Quatf(q.GetReal(), Gf.Vec3f(q.GetImaginary()[0], q.GetImaginary()[1], q.GetImaginary()[2])))
        visible = sun_visible(row)
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            sun = UsdLux.DistantLight(self._sun_prim)
            sun.GetIntensityAttr().Set(float(sun_lux(row)))
            sun.GetColorAttr().Set(Gf.Vec3f(*sun_color(name, row)))
            self._sun_prim.SetActive(visible)
            xf = UsdGeom.Xformable(self._sun_prim)
            xf.ClearXformOpOrder()
            xf.AddOrientOp(opSuffix="m3env").Set(rot)
            # the moon takes over below the horizon (spec 5.6): opposite the sun's azimuth at 45 deg
            h = math.hypot(tosun[0], tosun[2]) or 1.0           # opposite azimuth, exactly 45 deg elevation
            c45 = 0.70710678
            moon_dir = (-tosun[0] / h * c45, c45, -tosun[2] / h * c45)
            mq = Gf.Rotation(Gf.Vec3d(0, 0, 1), Gf.Vec3d(*moon_dir)).GetQuat()
            mx = UsdGeom.Xformable(self._moon_prim)
            mx.ClearXformOpOrder()
            mi = mq.GetImaginary()
            mx.AddOrientOp(opSuffix="m3env").Set(Gf.Quatf(mq.GetReal(), Gf.Vec3f(mi[0], mi[1], mi[2])))
            self._moon_prim.SetActive(not visible)
            # dome: preset texture (if built), aligned azimuth, constant intensity
            dome = UsdLux.DomeLight(self._dome_prim)
            path = dome_file(self.repo, row)
            if path.exists():
                dome.GetTextureFileAttr().Set(str(path))
                dome.GetTextureFormatAttr().Set("latlong")
                dome.GetIntensityAttr().Set(dome_intensity(row))
                dome.GetColorAttr().Set(Gf.Vec3f(1.0, 1.0, 1.0))
            else:
                self.log(f"env        : preset texture missing ({path}); plain dome at 2.0")
                dome.GetTextureFileAttr().Set("")
                dome.GetIntensityAttr().Set(2.0)
                dome.GetColorAttr().Set(Gf.Vec3f(*dome_fallback_color(row)))
            angle = dome_rotation(self.repo, name, row)
            dx = UsdGeom.Xformable(self._dome_prim)
            dx.ClearXformOpOrder()
            dx.AddRotateYOp(opSuffix="m3env").Set(float(angle))
        self._apply_fog_stack()

    # ------------------------------------------------------------ replay look overrides
    def _apply_look(self, look: dict, *, force: bool) -> None:
        from pxr import Gf, Usd, UsdGeom, UsdLux

        sun = look.get("sun") or {}
        if sun:
            # replay units are Unreal's: the sun intensity is multiplied by SUN_SCALE like the preset's (spec 5.8); a
            # look without `dir` keeps the current direction (Unreal does not move the sun)
            d = [float(v) for v in sun["dir"]] if sun.get("dir") else None
            with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
                light = UsdLux.DistantLight(self._sun_prim)
                if sun.get("intensity") is not None:
                    light.GetIntensityAttr().Set(float(sun["intensity"]) * SUN_SCALE)
                if sun.get("color") is not None:
                    c = sun["color"]
                    light.GetColorAttr().Set(Gf.Vec3f(float(c[0]), float(c[1]), float(c[2])))
                if d is not None:
                    n = math.sqrt(sum(v * v for v in d)) or 1.0
                    d = [v / n for v in d]
                    q = Gf.Rotation(Gf.Vec3d(0, 0, 1), Gf.Vec3d(*d)).GetQuat()
                    visible = d[1] > -0.02
                    self._sun_prim.SetActive(visible)
                    self._moon_prim.SetActive(not visible)
                    xf = UsdGeom.Xformable(self._sun_prim)
                    xf.ClearXformOpOrder()
                    xf.AddOrientOp(opSuffix="m3env").Set(
                        Gf.Quatf(q.GetReal(), Gf.Vec3f(q.GetImaginary()[0], q.GetImaginary()[1], q.GetImaginary()[2])))
        self._look_merged.update({k: v for k, v in look.items() if k != "sun"})
        status: dict[str, dict] = dict(self.look_status)
        film = look.get("film") or {}
        if film:
            self._film.update({k: v for k, v in film.items() if v is not None})
            self._apply_film(status)
        if any(look.get(k) is not None for k in ("fog", "aerial", "atmosphere")):
            self._apply_fog_stack(status=status, look=look)
        if "skylight_realtime" in look:
            rt = bool(look["skylight_realtime"])
            status["skylight_realtime"] = {
                "state": "unsupported" if rt else "equivalent",
                "detail": ("a real-time sky-light capture has no RTX equivalent: the dome is a static texture"
                           if rt else "the dome is a static texture and is never re-captured (Unreal: captured once)")}
        self.look_status = status
        for key, st in status.items():
            if st["state"] == "unsupported" and f"{key}:{st['detail']}" not in self._ignored_logged:
                self._ignored_logged.add(f"{key}:{st['detail']}")
                self.log(f"env        : replay env.{key} not reproducible on Kit/RTX: {st['detail']}")

    # ------------------------------------------------------------ RTX settings of the replay look
    def _rtx(self, key: str, value) -> None:
        """Write one carb setting only when it differs from what this applier wrote last."""
        import carb.settings

        if isinstance(value, (list, tuple, np.ndarray)):
            value = [float(v) for v in value]
        elif isinstance(value, bool):
            value = bool(value)
        elif isinstance(value, (int, float, np.floating)):
            value = float(value)
        if self._rtx_cache.get(key, "\0") == value:
            return
        carb.settings.get_settings().set(key, value)
        self._rtx_cache[key] = value

    def _init_post(self) -> None:
        """The post effects the look drives start disabled (Kit's tvNoise has film grain on by default)."""
        self._rtx("/rtx/post/colorcorr/enabled", False)
        self._rtx("/rtx/post/tvNoise/enabled", False)
        for flag in ("enableScanlines", "enableScrollBug", "enableGhostFlickering", "enableWaveDistortion",
                     "enableVerticalLines", "enableRandomSplotches", "enableVignetting", "enableVignettingFlickering",
                     "enableFilmGrain"):
            self._rtx(f"/rtx/post/tvNoise/{flag}", False)
        self._rtx("/rtx/fog/enabled", False)
        self._apply_fog_stack()

    def _apply_film(self, status: dict) -> None:
        f = self._film
        if f.get("Expo") is not None:
            self.base_ev = _base_ev(float(f["Expo"]))
        fit = fit_colorcorr(f)
        self.grade = fit
        if fit["identity"]:
            self._rtx("/rtx/post/colorcorr/enabled", False)
        else:
            self._rtx("/rtx/post/colorcorr/mode", 1)                # post-tonemap, linear domain
            for name in ("saturation", "contrast", "gamma", "gain", "offset"):
                self._rtx(f"/rtx/post/colorcorr/{name}", fit[name])
            self._rtx("/rtx/post/colorcorr/enabled", True)
        vig, grain = _num(f, "Vig", 0.0), _num(f, "Grain", 0.0)
        vig_on, grain_on = vig > 1e-3, grain > 1e-4
        self._rtx("/rtx/post/tvNoise/enableVignetting", vig_on)
        if vig_on:
            self._rtx("/rtx/post/tvNoise/vignettingSize", VIG_SIZE)
            self._rtx("/rtx/post/tvNoise/vignettingStrength", vignette_strength(vig))
        self._rtx("/rtx/post/tvNoise/enableFilmGrain", grain_on)
        if grain_on:
            self._rtx("/rtx/post/tvNoise/grainAmount", grain_amount(grain))
            self._rtx("/rtx/post/tvNoise/colorAmount", 0.0)
        self._rtx("/rtx/post/tvNoise/enabled", vig_on or grain_on)
        fit_note = f"max display error {fit['max_err']:.3f}, rms {fit['rms_err']:.3f} (0..1 of sRGB)"
        for key in f:
            if key == "Expo":
                status["film.Expo"] = {"state": "applied", "detail": f"base exposure log2({float(f[key]):.4g}) EV"}
            elif key == "Sat":
                status["film.Sat"] = {"state": "applied", "detail": "/rtx/post/colorcorr/saturation"}
            elif key in ("Con", "Blk", "Wht", "Hi", "Warm", "TintG"):
                status[f"film.{key}"] = {"state": "approximated",
                                         "detail": f"fitted colorcorr contrast/gamma/gain/offset per channel, {fit_note}"}
            elif key == "Vig":
                status["film.Vig"] = {"state": "approximated",
                                      "detail": f"/rtx/post/tvNoise vignette, strength {vignette_strength(vig):.4f}"}
            elif key == "Grain":
                status["film.Grain"] = {"state": "approximated",
                                        "detail": f"/rtx/post/tvNoise film grain, amount {grain_amount(grain):.4f}"}
            else:
                status[f"film.{key}"] = {"state": "unsupported",
                                         "detail": f"film.{key} is not a parameter of the page's grade (M_bx_film); no RTX setting"}

    def _apply_fog_stack(self, status: dict | None = None, look: dict | None = None) -> None:
        """`/rtx/fog` for the fog + aerial perspective + atmosphere of the (merged) look at the current camera height."""
        m = self._look_merged
        plan = fog_plan(m.get("fog"), m.get("aerial"), m.get("atmosphere"), self.cam_h)
        self.fog_state = plan
        self._rtx("/rtx/fog/enabled", plan["enabled"])
        if plan["enabled"]:
            self._rtx("/rtx/fog/fogColor", FOG_COLOR)
            self._rtx("/rtx/fog/fogColorIntensity", 1.0)
            self._rtx("/rtx/fog/fogHeightDensity", 0.0)
            self._rtx("/rtx/fog/fogStartDist", plan["start_m"])
            self._rtx("/rtx/fog/fogEndDist", plan["end_m"])
            self._rtx("/rtx/fog/fogDistanceDensity", plan["dd"])
        if status is None:
            return
        look = look or {}
        note = (f"opacity {plan['alpha_100m']:.4f} at 100 m, {plan['alpha_600m']:.4f} at 600 m, {plan['alpha_sky']:.4f} on "
                f"the sky (dd {plan['dd']:.4f}, start {plan['start_m']:.0f} m, end {plan['end_m']:.0f} m)")
        fog = look.get("fog")
        if fog:
            for key in fog:
                if key in ("density", "falloff", "max_opacity", "cutoff_m"):
                    status[f"fog.{key}"] = {"state": "approximated",
                                            "detail": "extinction of the exponential height fog as RTX distance fog at the "
                                                      f"camera's height; {note}" + ("; density clamped to RTX's 1e-3 per metre"
                                                                                      if plan["clamped"] else "")}
                elif key == "inscatter":
                    status["fog.inscatter"] = {"state": "unsupported",
                                               "detail": "RTX fog's in-scatter is an additive veil that lifts the blacks as much "
                                                         "near as far (measured); the fog is extinction only, no in-scatter colour"}
                elif key in ("volumetric", "vol_distance_m"):
                    status[f"fog.{key}"] = {"state": "unsupported",
                                            "detail": "RTX volumetric fog (/rtx/raytracing/inscattering) only darkens (the dome and "
                                                      "sky light do not scatter into it, measured), so no volumetric part"}
                else:
                    status[f"fog.{key}"] = {"state": "unsupported", "detail": f"fog.{key} is not a parameter the port knows"}
        if look.get("aerial") is not None:
            for key in look["aerial"]:
                if key in ("scale", "start_km"):
                    status[f"aerial.{key}"] = {
                        "state": "approximated",
                        "detail": (f"aerial extinction {plan['sigma_aerial']:.3e} per metre from the sky atmosphere's luma "
                                   f"extinction x scale, as RTX distance fog; {note}") if plan["aerial_in_scene"] else
                                  (f"starts at {plan['aerial_start_m']:.0f} m, beyond the {AERIAL_SCENE_LIMIT_M:.0f} m the "
                                   "static block extends: applied nowhere in the scene")}
                else:
                    status[f"aerial.{key}"] = {"state": "unsupported", "detail": f"aerial.{key} is not a parameter the port knows"}
        if look.get("atmosphere") is not None:
            for key in look["atmosphere"]:
                if key in ("rayleigh", "mie", "mie_absorption"):
                    status[f"atmosphere.{key}"] = {"state": "approximated",
                                                   "detail": "scales the aerial extinction (luma of the per-km coefficients)"}
                elif key in ("mie_g", "multi_scattering", "ground_albedo"):
                    status[f"atmosphere.{key}"] = {"state": "unsupported",
                                                   "detail": "the sky is a fixed dome texture: no phase function, multiple "
                                                             "scattering or planet albedo to change"}
                else:
                    status[f"atmosphere.{key}"] = {"state": "unsupported",
                                                   "detail": f"atmosphere.{key} is not a parameter the port knows"}

    def set_camera_height(self, h: float) -> None:
        """Unreal's fog thins with height at the camera; re-plan the fog when a capture's camera moved vertically."""
        h = float(h)
        if not math.isfinite(h) or abs(h - self.cam_h) < 2.0:
            return
        self.cam_h = h
        if (self._look_merged.get("fog") or {}):
            self._apply_fog_stack()

    def look_block(self) -> dict:
        """The capture timing block's view of the replay look: what Kit applied and what it could not reproduce."""
        applied = sorted(k for k, s in self.look_status.items() if s["state"] in ("applied", "approximated", "equivalent"))
        unsupported = sorted(f"{k}: {s['detail']}" for k, s in self.look_status.items() if s["state"] == "unsupported")
        return {"env_look_applied": applied, "env_look_unsupported": unsupported}

    # ------------------------------------------------------------ report
    def report(self, *, changed: bool, source: str = "state") -> dict:
        name = self.preset or "day"
        row = preset_row(name)
        tosun = sun_tosun(row)
        visible = sun_visible(row)
        sun_override = bool((self.look.get("sun") or {}))
        if sun_override:
            d = [float(v) for v in (self.look["sun"].get("dir") or (0.0, 1.0, 0.0))]
            n = math.sqrt(sum(v * v for v in d)) or 1.0
            tosun = tuple(v / n for v in d)
            visible = tosun[1] > -0.02
        path = dome_file(self.repo, row)
        return {
            "protocol": "valdrada.env/1", "source": source, "changed": bool(changed),
            "preset_changed": bool(self._preset_changed),
            "preset": name, "time_of_day": self.preset_name or name,
            "night": float(self.night if self.night is not None else row["night"]),
            "rain": float(self.rain), "clock": float(self.clock),
            "sun": {"visible": bool(visible), "intensity": float(sun_lux(row)), "override": sun_override,
                    "color": list((self.look.get("sun") or {}).get("color") or sun_color(name, row)),
                    "tosun": [round(v, 5) for v in tosun], "angle_deg": SUN_ANGLE_DEG,
                    "lux": (float(self.look["sun"]["intensity"]) * SUN_SCALE
                            if sun_override and self.look["sun"].get("intensity") is not None else float(sun_lux(row)))},
            "dome": {"file": str(path), "exists": path.exists(), "intensity": dome_intensity(row),
                     "rotation_deg": round(dome_rotation(self.repo, name, row), 3),
                     "tex_azimuth_deg": dome_sidecar(self.repo, row).get("azimuth_deg")},
            "base_ev": float(self.base_ev), "preset_expo": float(row["expo"]),
            "look": self.look, "emissive_scale": float(self.emissive_scale),
            "lamp_scale": float(night_scale(self.night if self.night is not None else 0.0)),
            "night_emission": "part_b", "apply_ms": round(self.apply_ms, 3),
            "noop_ms": _pct_dict(self._noop_ms), "switch_ms": round(self.last_switch_ms, 3),
            "applies": self.applies, "switches": self.switches,
            "look_status": self.look_status, "fog": self.fog_state,
            "grade": dict(self.grade),
        }

    def _write_report(self) -> None:
        if self.report_path is None:
            return
        try:
            self.report_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.report_path.with_suffix(self.report_path.suffix + ".tmp")
            tmp.write_text(json.dumps({"latest": self.history[-1] if self.history else None,
                                       "history": self.history[-200:]}, indent=1) + "\n")
            tmp.replace(self.report_path)
        except OSError as exc:
            self.log(f"env        : cannot write {self.report_path} ({exc})")


# ---------------------------------------------------------------- per-camera exposure
class ExposureController:
    """Unreal's per-camera meter and the Kit exposure write.

    The OmniRtxCameraExposureAPI_1 schema is not registered in Kit 106.5 (checked at setup), so the documented
    fallback is used: the global /rtx/post/tonemap/exposureTime is written immediately before each capture's step,
    and captures are serialised through one camera prim, so the global value is per-camera in effect. The multiplier
    is linear in exposureTime (default fNumber 5, filmIso 100 kept), calibrated by the +1 EV test.
    """

    def __init__(self, applier: EnvApplier | None, *, log=print, k: float = EXPOSURE_K):
        self.applier = applier
        self.log = log
        self.k = float(k)
        self.groups: dict[tuple, dict] = {}
        self.api = "unavailable"
        self.camera_path = None
        self.base_time = float(BASE_EXPOSURE_TIME)
        self.apply_ms = 0.0
        self.last = {}
        self._camera_prim = None
        self.warm_passes = int(WARM_PASSES)

    # ---- setup ------------------------------------------------------------
    def attach(self, stage, camera_path: str) -> None:
        from pxr import Usd

        self.camera_path = camera_path
        self._camera_prim = stage.GetPrimAtPath(camera_path)
        api = "OmniRtxCameraExposureAPI_1"
        try:
            if os.environ.get("VALDRADA_EXPOSURE_API") == "1" and Usd.SchemaRegistry.IsAppliedAPISchema(api):
                self._camera_prim.ApplyAPI(api)
                self.api = api
            else:
                self.api = "global"
        except Exception as exc:                          # noqa: BLE001 - global fallback is the supported path
            self.log(f"exposure   : {api} apply failed ({exc!r}); global tonemap fallback")
            self.api = "global"
        if self._camera_prim is None:
            self.api = "global"
        import carb.settings
        cs = carb.settings.get_settings()
        # Keep Kit's physical defaults (fNumber 5, filmIso 100, exposureTime 0.02): the EV multiplies the default
        # exposure time, so EV 0 reproduces the M0-M2 look.
        default = cs.get("/rtx/post/tonemap/exposureTime")
        try:
            default = float(default)
        except (TypeError, ValueError):
            default = None
        if default and default > 0:
            self.base_time = default
        self.log(f"exposure   : per-camera {self.api}; base exposureTime {self.base_time:.6g} s, K={self.k:+.3f} EV "
                 f"(OmniRtxCameraExposureAPI_1 registered: {self.api != 'global'})")

    # ---- per capture --------------------------------------------------------
    def _group(self, request) -> tuple[tuple, dict]:
        mode = str(getattr(request, "mode", None) or "raster")
        key = (tuple(int(s) for s in (request.sensors or ())), int(request.width), int(request.height), mode)
        return key, self.groups.setdefault(key, {"ev": 0.0, "captures": 0, "median": 0, "prev_ev": 0.0})

    def _is_cut(self, request, group: dict) -> bool:
        """Camera cut for this group (first capture, > CUT_M moved or > CUT_DEG turned since its last capture)."""
        cam = getattr(request, "camera", None) or {}
        pos, quat = cam.get("pos"), cam.get("quat")
        if pos is None or quat is None:
            return False
        pos = np.asarray(pos, np.float64)
        quat = np.asarray(quat, np.float64)
        prev = group.get("pose")
        group["pose"] = (pos, quat)
        if prev is None:
            return True
        dot = abs(float(np.dot(prev[1], quat)) / max(1e-12, float(np.linalg.norm(prev[1]) * np.linalg.norm(quat))))
        angle = math.degrees(2.0 * math.acos(min(1.0, dot)))
        return float(np.linalg.norm(prev[0] - pos)) > CUT_M or angle > CUT_DEG

    def prepare(self, request) -> dict:
        """Apply this capture group's camera EV before the step; returns the timing/EV block."""
        exp = getattr(request, "exposure", None) or {}
        mode = "manual" if str(exp.get("mode", "auto")).lower() == "manual" else "auto"
        comp = _finite(exp.get("compensation"), 0.0)
        key, group = self._group(request)
        base = float((self.applier.base_ev if self.applier is not None else 0.0))
        used = 0.0 if mode == "manual" else float(group["ev"])
        camera_ev = base + used + comp + self.k
        t0 = time.perf_counter()
        self._apply(camera_ev)
        self.apply_ms = (time.perf_counter() - t0) * 1000.0
        cut = self._is_cut(request, group)
        block = {"exposure_cut": bool(cut), "exposure_ev": round(used + comp, 4), "exposure_camera_ev": round(camera_ev, 4),
                 "exposure_preset": round(base, 4), "exposure_mode": mode,
                 "exposure_compensation": round(comp, 4), "exposure_apply_ms": round(self.apply_ms, 3),
                 "exposure_path": self.api}
        if self.applier is not None:
            cam = getattr(request, "camera", None) or {}
            if cam.get("pos") is not None:
                self.applier.set_camera_height(cam["pos"][1])
            if self.applier.look_status:
                block.update(self.applier.look_block())
            plan = self.applier.fog_state
            if plan.get("enabled"):
                block["env_fog_opacity_600m"] = round(plan["alpha_600m"], 5)
        self.last = block
        return block

    def _apply(self, camera_ev: float) -> None:
        import carb.settings
        cs = carb.settings.get_settings()
        if self.api != "global" and self._camera_prim is not None:
            from pxr import Usd
            with Usd.EditContext(self._camera_prim.GetStage(), self._camera_prim.GetStage().GetSessionLayer()):
                for attr, value in (("exposure", camera_ev), ("exposure:fStop", 5.0), ("exposure:iso", 100.0),
                                    ("exposure:responsivity", 1.0), ("exposure:time", self.base_time)):
                    self._camera_prim.GetAttribute(attr).Set(float(value))
            return
        t = self.base_time * (2.0 ** camera_ev)
        cs.set("/rtx/post/tonemap/exposureTime", float(min(EXPOSURE_TIME_MAX, max(EXPOSURE_TIME_MIN, t))))

    def meter(self, rgb: np.ndarray, request) -> dict:
        """Update the group's metered EV from the just-read RGB (auto only); returns diagnostics."""
        exp = getattr(request, "exposure", None) or {}
        mode = "manual" if str(exp.get("mode", "auto")).lower() == "manual" else "auto"
        key, group = self._group(request)
        preset = self.applier.preset if self.applier is not None else "day"
        row = preset_row(preset)
        out = meter_ev(rgb, ev=float(group["ev"]), key=float(row["key"]),
                       ev_min=float(row["ev_min"]), ev_max=float(row["ev_max"]))
        group["prev_ev"] = out["prev_ev"]
        group["median"] = out["median"]
        group["captures"] += 1
        if mode == "auto":
            group["ev"] = out["ev"]
        out["mode"] = mode
        out["preset"] = preset
        return out

    def report(self) -> dict:
        return {"path": self.api, "base_time": self.base_time, "k": self.k,
                "groups": {"|".join(str(v) for v in k): {"ev": round(g["ev"], 4), "captures": g["captures"],
                                                        "median": g["median"]}
                           for k, g in self.groups.items()}}

