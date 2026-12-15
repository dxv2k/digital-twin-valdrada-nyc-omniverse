"""Night emission for the live Kit stage (M3 Part B).

The stage keeps an emissive overlay layer appended to the session layer's sublayers (one UsdUVTexture per
facade/storefront material, `inputs:scale` is the preset switch), a 64-SphereLight street-lamp pool selected by
distance to the capture camera, and a 12-DiskLight (ShapingAPI cone) vehicle-beam pool. Everything is written into
that overlay layer (Sdf-level default-value writes for the hot paths, `self._edit()` for the rest), so the committed
`out/usd` layers stay untouched and the stage's edit target is never left on it. Mask atlases and the lamp manifest are built host-side by `python export/night_windows.py masks ...`
and `python -m valdrada_omni.night manifest ...`.

Semantics (docs/specs/omniverse-m3-env-spec.md 5.5, docs/reports/m3_night_design.md 6): `N` is the `env.night` value the core
sent; windows scale = WINDOW_GAIN × N; lamps are off below `LAMPS_ON = 0.06` and beams below `BEAM_ON = 0.35`,
otherwise candela × gain × N (Kit radiance per browser candela, calibrated by the light-transport probes in
docs/reports/README_M3.md). The lamp lens materials get N × their constant colour (23 writes). The light prims are authored
once at open (zero intensity) into the overlay layer; intensity writes into that same layer refresh.
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np

LAMPS_ON = 0.06
CL_N = 64
BEAM_N = 12
LAMP_GAIN = 500.0          # Kit sphere radiance (nits) per browser candela (docs/reports/README_M3.md 2b: probes 1-2, 4)
BEAM_CD = 3600.0           # the browser/UE headlamp candela
BEAM_GAIN = 2000.0         # Kit disk radiance per browser candela (the cone is narrower, the road grazing)
LAMP_RADIUS = 0.35
BEAM_RADIUS = 0.3
BEAM_CONE_DEG = 28.0       # USD cone angle is the half-angle; the browser's low beam spreads about +-25 deg
BEAM_SOFTNESS = 0.45
WINDOW_GAIN = 0.4          # mask radiance scalar (spec open unknown 5); with LAMP_GAIN keeps night mean < dusk mean
BEAM_RANGE_M = 180.0
RESELECT_M = 10.0          # spec 5.5: reselect lamps/beams only after the camera moved this far ...
RESELECT_S = 0.25          # ... or this long ago (a stable slot assignment makes an unchanged pick cost nothing)
BEAM_FRONT_DEFAULT = 2.2   # beam origin ahead of the footprint origin when the kind has no bbox
BEAM_HEIGHT_DEFAULT = 0.7
BEAM_ON = 0.35                 # the core lights HEAD|TAIL (headlamps) at night > 0.35
LAMP_HEAD = 1                  # writers.LAMP_HEAD: the vehicle's head-lamp bit in the ATRK lamp mask
LENS_COLOR = (0.8, 0.555, 0.281)
FIXTURES = (("led3000", 245.0, (1.0, 0.720, 0.466)),
            ("led4000", 275.0, (1.0, 0.842, 0.753)),
            ("hps2000", 185.0, (1.0, 0.485, 0.176)))


def _nw():
    root = Path(__file__).resolve().parents[2] / "export"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import night_windows  # noqa: PLC0415
    return night_windows


def window_curve(n: float) -> float:
    """Window radiance scale as a function of the core's night value: linear in N (the spec's single scalar)."""
    return float(n)


def fixture_index(x: float, z: float) -> int:
    v = math.sin(x * 12.9898 + z * 78.233 + 5.13 * 37.719) * 43758.5453
    r = v - math.floor(v)
    return 0 if r < 0.62 else 1 if r < 0.88 else 2


# ---------------------------------------------------------------- host: mask + manifest
def build_lamp_manifest(stage, repo: Path) -> list[dict]:
    """World lamp heads (and fixture) from the composed stage's furniture PointInstancers."""
    from pxr import Usd, UsdGeom

    off = (0.0, 9.07, 2.40)          # night_windows.lamp_head_offset()
    tiles = stage.GetPrimAtPath("/World/Tiles")
    out = []
    if not tiles:
        return out
    for tile in tiles.GetChildren():
        furn = tile.GetChild("Furniture")
        if not furn:
            continue
        for inst in furn.GetChildren():
            if not inst.IsA(UsdGeom.PointInstancer) or not inst.GetName().startswith("Lamp"):
                continue
            pos = inst.GetAttribute("positions").Get()
            ori = inst.GetAttribute("orientations").Get()
            ids = inst.GetAttribute("ids").Get() or []
            xf = UsdGeom.Xformable(inst).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
            for i, p in enumerate(pos or []):
                q = ori[i] if ori and i < len(ori) else None
                yaw = 0.0
                if q is not None:
                    im = q.GetImaginary()
                    real = q.GetReal()
                    yaw = math.atan2(2.0 * (real * im[1] + im[0] * im[2]),
                                     1.0 - 2.0 * (im[1] ** 2 + im[0] ** 2))
                cy, sy = math.cos(yaw), math.sin(yaw)
                local = (float(p[0]) + off[0] * cy + off[2] * sy, float(p[1]) + off[1],
                         float(p[2]) - off[0] * sy + off[2] * cy)
                w = xf.Transform(local)
                fi = fixture_index(float(p[0]), float(p[2]))
                out.append({"pos": [round(w[0], 3), round(w[1], 3), round(w[2], 3)],
                            "fixture": fi, "cd": FIXTURES[fi][1],
                            "tile": tile.GetName(), "id": int(ids[i]) if i < len(ids) else i + 1})
    return out


def save_manifest(repo: Path, log=print) -> dict:
    from pxr import Usd
    stage = Usd.Stage.Open(str(Path(repo) / "out/usd/scene.usda"))
    lamps = build_lamp_manifest(stage, Path(repo))
    out = Path(repo) / "out/usd/night/lamps.json"
    out.write_text(json.dumps({"lamps": lamps}, indent=0) + "\n")
    log(f"night      : {len(lamps)} lamp heads -> {out}")
    return {"lamps": len(lamps), "file": str(out)}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("manifest",))
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    a = ap.parse_args(argv)
    if a.cmd == "manifest":
        save_manifest(Path(a.repo))
    return 0


# ---------------------------------------------------------------- Kit
class NightLayer:
    """Session-layer emissive overlay + lamp/beam pools for one live stage."""

    def __init__(self, stage, repo: Path, *, log=print, enabled: bool = True, lights_flag: str | None = None,
                 stream: bool = False):
        self.stage = stage
        self.lights_flag = Path(lights_flag) if lights_flag else None
        self.repo = Path(repo)
        self.log = log
        self.enabled = bool(enabled)
        self.stream = bool(stream)     # --stream: no 24-tile overlay or lamp manifest, only the vehicle-beam pool
        self.night = 0.0
        self.scale_attrs = []
        self.lens_attrs = []
        self.lamps = []
        self._lamp_pos = np.zeros((0, 3))
        self.slots = []          # 64 lamp slots
        self.beams = []          # 12 beam slots
        self.last_lamp_pick: list[int] = []
        self.last_beam_pick: list[int] = []
        self._last_light_key = None
        self.scale_specs = None
        self.slot_specs = []
        self.beam_specs = []
        self._slot_lamp: list[int] = []
        self._slot_cd: list[float] = []
        self._slot_vehicle: list = []
        self._beam_pose: list = []
        self._beam_cd: list[float] = []
        self._lamps_lit = False
        self._beams_lit = False
        self._sel_cam = None
        self._sel_t = 0.0
        self._last_n = None
        self._last_light_n = None
        self.light_ms_hist: list[float] = []
        self._beam_diag_done = False
        self.beam_kind = "spots"
        self.overlay_layer = None
        self.author_ms = 0.0
        self.switch_ms = 0.0
        self.light_ms = 0.0
        self.switch_count = 0
        self.emissive_count = 0
        if self.enabled:
            self.author()

    # ---- author once ------------------------------------------------------
    def author(self) -> None:
        from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade

        if self.stream:
            # The whole-city tiles carry their own night: the `<key>_night` payload brings the emissive windows and the
            # lamp lights baked at N=1 (city_full_to_usd.py), so there is no overlay, no scale/lens attrs and no 64-slot
            # lamp pool (lamps.json lists the Harlem block only). The 12 vehicle beams live under /Lights as before.
            t0 = time.perf_counter()
            self.scale_attrs, self.lens_attrs, self.lamps = [], [], []
            self._lamp_pos = np.zeros((0, 3))
            self._ensure_lights()
            self._cache_specs()
            self._slot_lamp, self._slot_cd = [], []
            self._slot_vehicle = [None] * len(self.beams)
            self._beam_pose = [None] * len(self.beams)
            self._beam_cd = [-1.0] * len(self.beams)
            self.author_ms = (time.perf_counter() - t0) * 1000.0
            self.log(f"night      : --stream: tiles carry their night payload; {BEAM_N} vehicle-beam lights in "
                     f"{self.author_ms:.0f} ms")
            return
        nw = _nw()
        t0 = time.perf_counter()
        tex = self.repo / "out" / "usd" / "night" / "tex"
        overlay = self.repo / "out" / "usd" / "night" / "block_night.usda"
        if overlay.exists():
            # prebuilt session sublayer (strategy B): one layer append instead of 4,498 runtime authorings
            paths = self.stage.GetSessionLayer().subLayerPaths
            if str(overlay) not in list(paths):
                paths.insert(0, str(overlay))
            self.overlay_layer = Sdf.Layer.Find(str(overlay)) or Sdf.Layer.FindOrOpen(str(overlay))
            self.log(f"night      : session sublayer {overlay} ({overlay.stat().st_size / 1e6:.1f} MB) appended")
            self.emissive_count = 4498
        else:
            mats = []
            for prim in self.stage.Traverse():
                if prim.GetName() == "Looks":
                    mats.extend(nw.material_sets(self.stage, str(prim.GetPath())))
            with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
                for path, name, key in mats:
                    mask = tex / nw.mask_name(key)
                    if not mask.exists():
                        continue
                    nw.author_emissive_over(self.stage, path, str(mask), (0.0, 0.0, 0.0, 1.0))
            self.emissive_count = len(mats)
        self.scale_attrs = []
        self.lens_attrs = []
        for prim in self.stage.Traverse():
            name = prim.GetName()
            if name == "Emissive":
                sh = UsdShade.Shader(prim)
                a = sh.GetInput("scale").GetAttr()
                if a:
                    self.scale_attrs.append(a)
            elif (name == "PreviewSurface" and str(prim.GetPath()).endswith("/Looks/lamp/PreviewSurface")):
                sh = UsdShade.Shader(prim)
                a = sh.GetInput("emissiveColor").GetAttr()
                if a:
                    self.lens_attrs.append(a)

        manifest = self.repo / "out" / "usd" / "night" / "lamps.json"
        try:
            self.lamps = json.loads(manifest.read_text()).get("lamps") or []
        except (OSError, ValueError):
            self.lamps = []
        self._lamp_pos = np.array([l["pos"] for l in self.lamps], np.float64).reshape(-1, 3)
        self._ensure_lights()
        self._cache_specs()
        self._slot_lamp = [-1] * len(self.slots)
        self._slot_cd = [-1.0] * len(self.slots)
        self._slot_vehicle = [None] * len(self.beams)
        self._beam_pose = [None] * len(self.beams)
        self._beam_cd = [-1.0] * len(self.beams)
        self.author_ms = (time.perf_counter() - t0) * 1000.0
        self.log(f"night      : {self.emissive_count} emissive materials, {len(self.scale_attrs)} scale attrs, "
                 f"{len(self.lens_attrs)} lamp lens materials, {len(self.lamps)} lamp heads, "
                 f"{CL_N}+{BEAM_N} light prims in {self.author_ms:.0f} ms")

    def _lights_allowed(self) -> tuple[bool, bool]:
        """A/B control channel (`--night-lights-flag PATH`): (lamps allowed, beams allowed).

        The file's text selects what stays on: `0` none, `l` the street lamps, `b` the vehicle beams, anything else
        (`1`, `lb`, an absent or unreadable file) both. Read at every capture; production runs pass no flag.
        """
        if self.lights_flag is None:
            return True, True
        try:
            text = self.lights_flag.read_text().strip().lower()
        except OSError:
            return True, True
        if text == "0":
            return False, False
        if text in ("l", "b"):
            return text == "l", text == "b"
        return True, True

    def _edit(self):
        """The layer the lights live in: the prebuilt overlay when there is one, else the session layer."""
        from pxr import Usd
        layer = self.overlay_layer if self.overlay_layer is not None else self.stage.GetSessionLayer()
        return Usd.EditContext(self.stage, layer)

    def _ensure_lights(self) -> None:
        """Street-lamp SphereLights and vehicle-beam DiskLights (ShapingAPI cone) under /Lights, authored once.

        They exist from stage open at zero intensity (probe 1: a light authored at 0 and later driven to 1e7 lights
        the scene in both the session and the overlay layer, so zero-authored lights are in RTX's light list).
        Existing prims of a prebuilt overlay are reused and have their attributes re-set from the constants here.
        """
        from pxr import Gf, Sdf, UsdGeom, UsdLux

        stage = self.stage
        with self._edit():
            UsdGeom.Xform.Define(stage, "/Lights")
            for i in range(0 if self.stream else CL_N):
                path = f"/Lights/Lamp_{i:02d}"
                light = UsdLux.SphereLight.Define(stage, path)
                light.CreateRadiusAttr(LAMP_RADIUS)
                light.CreateTreatAsPointAttr(False)
                light.CreateColorAttr(Gf.Vec3f(*FIXTURES[0][2]))
                light.CreateIntensityAttr(0.0)
                prim = light.GetPrim()
                if not prim.GetAttribute("xformOp:translate"):
                    UsdGeom.Xformable(light).AddTranslateOp().Set(Gf.Vec3d(0, 0, 0))
                self.slots.append(prim)
            for i in range(BEAM_N):
                path = f"/Lights/Beam_{i:02d}"
                light = UsdLux.DiskLight.Define(stage, path)
                prim = light.GetPrim()
                UsdLux.ShapingAPI.Apply(prim)
                light.CreateRadiusAttr(BEAM_RADIUS)
                light.CreateColorAttr(Gf.Vec3f(1.0, 0.95, 0.88))
                light.CreateIntensityAttr(0.0)
                shaping = UsdLux.ShapingAPI(prim)
                shaping.CreateShapingConeAngleAttr(BEAM_CONE_DEG)
                shaping.CreateShapingConeSoftnessAttr(BEAM_SOFTNESS)
                if not prim.GetAttribute("xformOp:translate"):
                    xf = UsdGeom.Xformable(light)
                    xf.AddTranslateOp().Set(Gf.Vec3d(0, 0, 0))
                    xf.AddOrientOp().Set(Gf.Quatf(1, 0, 0, 0))
                self.beams.append(prim)
        self.beam_kind = "disks"

    # ---- Sdf-level writes ---------------------------------------------------
    def _layer(self):
        return self.overlay_layer if self.overlay_layer is not None else self.stage.GetSessionLayer()

    def _spec(self, prim, name: str):
        """The attribute spec in the light/overlay layer (None when that layer has no spec for it)."""
        return self._layer().GetAttributeAtPath(prim.GetPath().AppendProperty(name))

    def _cache_specs(self) -> None:
        layer = self._layer()
        self.scale_specs = [layer.GetAttributeAtPath(a.GetPath()) for a in self.scale_attrs]
        if any(sp is None for sp in self.scale_specs):          # not in the overlay layer: USD-level writes instead
            self.scale_specs = None
        self.slot_specs = [{k: self._spec(p, k) for k in ("inputs:intensity", "inputs:color", "xformOp:translate")}
                           for p in self.slots]
        self.beam_specs = [{k: self._spec(p, k) for k in ("inputs:intensity", "xformOp:translate", "xformOp:orient")}
                           for p in self.beams]

    # ---- preset switch ----------------------------------------------------
    def apply_night(self, night: float) -> None:
        """One preset/night change: window scales, lamp lens colours, and the lights' on/off state."""
        from pxr import Gf, Sdf
        t0 = time.perf_counter()
        n = max(0.0, min(1.0, float(night)))
        self.night = n
        on = n >= LAMPS_ON
        gain = WINDOW_GAIN * window_curve(n)
        value = Gf.Vec4f(gain, gain, gain, 1.0)
        if self.scale_specs is not None:
            with Sdf.ChangeBlock():
                for sp in self.scale_specs:
                    sp.default = value
        else:
            with self._edit():
                for a in self.scale_attrs:
                    a.Set(value)
        if not on:
            self._zero_lamps()
        if n < BEAM_ON:
            self._zero_beams()
        lens = [Gf.Vec3f(*(v * n for v in LENS_COLOR)) if on else Gf.Vec3f(0, 0, 0)] * len(self.lens_attrs)
        with self._edit():                                      # explicit layer: never the stage's default target
            for a, v in zip(self.lens_attrs, lens):
                a.Set(v)
        self._last_n = n
        self.light_ms = (time.perf_counter() - t0) * 1000.0
        self.switch_ms = self.light_ms
        self.switch_count += 1
        self.log(f"night      : N={n:.2f} windows scale on {len(self.scale_attrs)} materials, "
                 f"{len(self.lens_attrs)} lamp lenses, lights {'on' if on else 'off'} in {self.light_ms:.1f} ms")

    def _write(self, sp, prim, name, value) -> None:
        if sp is not None:
            sp.default = value
        else:
            with self._edit():
                prim.GetAttribute(name).Set(value)

    def _zero_lamps(self) -> None:
        from pxr import Sdf
        if not self._lamps_lit:
            return
        with Sdf.ChangeBlock():
            for prim, sp in zip(self.slots, self.slot_specs):
                self._write(sp["inputs:intensity"], prim, "inputs:intensity", 0.0)
        self._lamps_lit = False
        self._slot_lamp = [-1] * len(self.slots)
        self._slot_cd = [-1.0] * len(self.slots)

    def _zero_beams(self) -> None:
        from pxr import Sdf
        if not self._beams_lit:
            return
        with Sdf.ChangeBlock():
            for prim, sp in zip(self.beams, self.beam_specs):
                self._write(sp["inputs:intensity"], prim, "inputs:intensity", 0.0)
        self._beams_lit = False
        self._slot_vehicle = [None] * len(self.beams)
        self._beam_pose = [None] * len(self.beams)
        self._beam_cd = [-1.0] * len(self.beams)

    # ---- per-capture light selection -------------------------------------
    def update_lights(self, camera: dict | None, pool=None) -> None:
        """Place the lamps and beams for this capture; keep lights in their slots while they stay selected.

        The 64 nearest lamps / 12 nearest HEAD-lit vehicles are re-picked only when the camera moved more than
        `RESELECT_M` or `RESELECT_S` seconds passed; a lamp that stays picked keeps its slot and is not rewritten, so a
        steady view costs only the beams' pose comparison and a daytime capture costs nothing.
        """
        if not self.enabled:
            return
        from pxr import Gf, Sdf
        t0 = time.perf_counter()
        lamps_ok, beams_ok = self._lights_allowed()
        lamps_on = self.night >= LAMPS_ON and lamps_ok and bool(self.lamps)
        beams_on = self.night >= LAMPS_ON and beams_ok and self.night >= BEAM_ON and pool is not None
        if not lamps_on:
            self._zero_lamps()
        if not beams_on:
            self._zero_beams()
        if not (lamps_on or beams_on):
            self.light_ms = (time.perf_counter() - t0) * 1000.0
            return
        cam = np.asarray((camera or {}).get("pos") or (0.0, 0.0, 0.0), np.float64)
        now = time.monotonic()
        moved = self._sel_cam is None or float(np.linalg.norm(cam - self._sel_cam)) > RESELECT_M
        due = moved or (now - self._sel_t) >= RESELECT_S
        changed_n = self._last_light_n != self.night
        placed = writes = 0
        with Sdf.ChangeBlock():
            if lamps_on and (due or changed_n or not self._lamps_lit):
                if due or not self._lamps_lit:
                    d = self._lamp_pos - cam
                    dist = np.einsum("ij,ij->i", d, d)
                    want = np.argpartition(dist, min(CL_N, len(dist)) - 1)[:CL_N].tolist()
                    wantset = set(want)
                    free = [i for i, li in enumerate(self._slot_lamp) if li not in wantset]
                    have = set(li for li in self._slot_lamp if li in wantset)
                    for li in want:
                        if li in have:
                            continue
                        slot = free.pop()
                        self._slot_lamp[slot] = li
                        lamp = self.lamps[li]
                        sp, prim = self.slot_specs[slot], self.slots[slot]
                        self._write(sp["xformOp:translate"], prim, "xformOp:translate", Gf.Vec3d(*lamp["pos"]))
                        self._write(sp["inputs:color"], prim, "inputs:color", Gf.Vec3f(*FIXTURES[lamp["fixture"]][2]))
                        self._slot_cd[slot] = -1.0
                        writes += 1
                for slot, li in enumerate(self._slot_lamp):
                    if li < 0:
                        continue
                    inten = self.lamps[li]["cd"] * LAMP_GAIN * self.night
                    if self._slot_cd[slot] != inten:
                        self._slot_cd[slot] = inten
                        self._write(self.slot_specs[slot]["inputs:intensity"], self.slots[slot], "inputs:intensity",
                                    float(inten))
                        writes += 1
                    placed += 1
                self.last_lamp_pick = [li for li in self._slot_lamp if li >= 0]
                self._lamps_lit = True
            if beams_on:
                cand = []
                for aid in pool.active_actor_ids():
                    pose = pool.pose_for(aid)
                    if not pose or not pose.get("visible") or not pose.get("pos"):
                        continue
                    lamps_mask = int(pose.get("lamps", -1))
                    if lamps_mask <= 0 or not (lamps_mask & LAMP_HEAD):
                        continue            # the core lights HEAD on the vehicles whose lamps are on at night
                    p = pose["pos"]
                    dd = (p[0] - cam[0]) ** 2 + (p[1] - cam[1]) ** 2 + (p[2] - cam[2]) ** 2
                    if dd <= BEAM_RANGE_M * BEAM_RANGE_M:
                        cand.append((dd, aid, pose))
                cand.sort(key=lambda c: c[0])
                chosen = {c[1]: c for c in cand[:BEAM_N]}
                for slot, aid in enumerate(self._slot_vehicle):
                    if aid is not None and aid not in chosen:
                        self._write(self.beam_specs[slot]["inputs:intensity"], self.beams[slot], "inputs:intensity", 0.0)
                        self._slot_vehicle[slot] = None
                        self._beam_pose[slot] = None
                        self._beam_cd[slot] = -1.0
                held = set(a for a in self._slot_vehicle if a is not None)
                free = [i for i, a in enumerate(self._slot_vehicle) if a is None]
                for aid, (dd, _, pose) in chosen.items():
                    if aid in held:
                        slot = self._slot_vehicle.index(aid)
                    else:
                        slot = free.pop(0)
                        self._slot_vehicle[slot] = aid
                        self._beam_pose[slot] = None
                    origin, rot = self._beam_pose_for(pool, pose)
                    key = (tuple(round(v, 3) for v in origin), tuple(round(v, 4) for v in rot))
                    sp, prim = self.beam_specs[slot], self.beams[slot]
                    if self._beam_pose[slot] != key:
                        self._beam_pose[slot] = key
                        self._write(sp["xformOp:translate"], prim, "xformOp:translate", Gf.Vec3d(*origin))
                        self._write(sp["xformOp:orient"], prim, "xformOp:orient", Gf.Quatf(rot[0], Gf.Vec3f(*rot[1:])))
                        writes += 1
                    inten = float(BEAM_CD * BEAM_GAIN * self.night)
                    if self._beam_cd[slot] != inten:
                        self._beam_cd[slot] = inten
                        self._write(sp["inputs:intensity"], prim, "inputs:intensity", inten)
                        writes += 1
                self._beams_lit = True
                picked = [c[1] for c in cand[:BEAM_N]]
        if due:
            self._sel_cam, self._sel_t = cam, now
        self._last_light_n = self.night
        self.light_ms = (time.perf_counter() - t0) * 1000.0
        self.light_ms_hist.append(self.light_ms)
        if len(self.light_ms_hist) > 2000:
            del self.light_ms_hist[:-2000]
        if beams_on:
            key = (len(picked), lamps_on, beams_ok)
            if picked != self.last_beam_pick or key != self._last_light_key:
                self._last_light_key = key
                self.log(f"night      : lights lamps={'on' if lamps_on else 'off'} ({placed} placed) "
                         f"beams={len(picked)} vehicles {picked[:6]}")
            self.last_beam_pick = picked
            if picked and not self._beam_diag_done:
                self._beam_diag_done = True
                self._log_beam_diag(self.beams[self._slot_vehicle.index(picked[0])])

    def _beam_pose_for(self, pool, pose):
        """Beam disk origin (front bumper, headlamp height from the kind's bbox) and its orientation quaternion."""
        from pxr import Gf
        quat = pose.get("quat") or (0.0, 0.0, 0.0, 1.0)
        q = Gf.Quatd(float(quat[3]), Gf.Vec3d(float(quat[0]), float(quat[1]), float(quat[2])))
        fwd = Gf.Matrix4d().SetRotate(q).TransformDir(Gf.Vec3d(0, 0, 1))
        fwd = fwd / (fwd.GetLength() or 1.0)
        front, height = BEAM_FRONT_DEFAULT, BEAM_HEIGHT_DEFAULT
        bbox = ((getattr(pool, "kind_entries", None) or {}).get(pose.get("kind")) or {}).get("bbox") or {}
        if bbox.get("max") is not None and bbox.get("min") is not None:
            front = float(bbox["max"][2]) + 0.05
            height = min(0.85, max(0.45, 0.55 * float(bbox["max"][1])))
        p = pose["pos"]
        origin = Gf.Vec3d(float(p[0]), float(p[1]), float(p[2])) + fwd * front + Gf.Vec3d(0, height, 0)
        direction = (fwd + Gf.Vec3d(0, -math.tan(math.radians(1.2)), 0)).GetNormalized()
        rot = Gf.Rotation(Gf.Vec3d(0, 0, -1), direction).GetQuat()
        im = rot.GetImaginary()
        return (origin[0], origin[1], origin[2]), (rot.GetReal(), im[0], im[1], im[2])

    def _log_beam_diag(self, prim) -> None:
        """One line of read-back for the first beam: composed world position, beam axis, cone and intensity."""
        from pxr import Usd, UsdGeom
        m = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        pos = m.ExtractTranslation()
        axis = m.TransformDir(__import__("pxr").Gf.Vec3d(0, 0, -1))
        self.log(f"night      : beam0 world pos ({pos[0]:.1f}, {pos[1]:.2f}, {pos[2]:.1f}) axis ({axis[0]:.3f}, {axis[1]:.3f}, "
                 f"{axis[2]:.3f}) intensity {prim.GetAttribute('inputs:intensity').Get()} cone "
                 f"{prim.GetAttribute('inputs:shaping:cone:angle').Get()} vis {UsdGeom.Imageable(prim).ComputeVisibility()}")

    def report(self) -> dict:
        return {"night": self.night, "emissive": len(self.scale_attrs), "lamp_lenses": len(self.lens_attrs),
                "lamps_in_view": len(self.last_lamp_pick), "lamp_heads": len(self.lamps),
                "beams": sum(1 for b in self.beams if (b.GetAttribute("inputs:intensity").Get() or 0) > 0),
                "author_ms": round(self.author_ms, 1), "switch_ms": round(self.switch_ms, 2),
                "light_ms": round(self.light_ms, 2), "switches": self.switch_count}


if __name__ == "__main__":
    sys.exit(main())
