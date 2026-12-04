#!/usr/bin/env python3
"""Spike S4: live walker skinning in Kit 106.5 (Isaac Sim 4.5), headless.

Question (proposal section 8.1): 150 Rocketbox `UsdSkel` walkers whose 66-joint poses are written every tick, for
**<= 15 ms a tick added** (the joint writes plus the render/skin update), with the rendered pose matching the sampled
clip phase and appearing in the same frame.

Stage: a small in-memory stage (ground + sun + one 1280x720 camera + the 49-layer reference pool), not the full static
scene. The full scene only adds fixed load/render cost that cancels in the ON/OFF difference, and S3 measured the
small stage 5x faster to build; the M1-style check (`check_m1_walkers.py`) is the full-scene run.

One probe walker stands 16 m from the camera; 149 more fill a grid behind it. Poses come from `clips.npz` with the
exact rule `out/usd/walkers/README.md` publishes (own clip clock, hips scaled to the body, root lowered by the ground
track). Per method:

  * `usd`   - `UsdSkelWriter.set_skel`: one `Sdf.ChangeBlock` + `Vt.QuatfArray/Vec3fArray` overrides on the session
              layer (the host-check path, now measured in Kit).
  * `usdrt` - direct USDRT/Fabric `UsdSkel.Animation.CreateRotationsAttr/CreateTranslationsAttr` Sets, the S3
              direct-Fabric recipe applied to joint arrays (no USD write, no warp).

Measurements: paired per-tick total (write + `rep.orchestrator.step(rt_subframes=2)` + rgb readback) for ON and OFF
ticks; write-only p50/p95; phase match by CPU-skinned silhouette IoU (canonical `UsdSkel` skinning on a reference
stage) of two known phases; same-frame by writing A -> one step -> capture, then B -> one step -> capture; a 600-tick
leak series (RSS, GPU MiB, USD/Fabric prim counts, tick-time drift). PNGs go to `out/spikes/s4/`.

Run inside the container (repo mounted at /workspace/valdrada):

  docker run --rm --name s4spike --runtime nvidia --ipc host --shm-size 8g \\
    -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \\
    -v "$PWD":/workspace/valdrada -v valdrada-omniverse_omni-cache:/opt/ov \\
    --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \\
    /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/spikes/s4_walker_skinning.py
"""
from __future__ import annotations

import argparse
import faulthandler
import json
import math
import platform
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

try:  # a hung Kit update cannot be interrupted from Python; SIGUSR1 dumps every thread's Python stack
    faulthandler.register(signal.SIGUSR1, all_threads=True)
except Exception:  # noqa: BLE001
    pass

T0 = time.time()


def log(*a):
    print("[s4 %7.1fs]" % (time.time() - T0), *a, flush=True)


HERE = Path(__file__).resolve()
ROOT = HERE.parents[4]
DEFAULT_OUT = ROOT / "out" / "spikes" / "s4"
sys.path.insert(0, str(HERE.parents[1]))            # tools/usd/omniverse: import valdrada_omni

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--walkers", type=int, default=150)
ap.add_argument("--ticks", type=int, default=60, help="paired ON/OFF ticks per write method")
ap.add_argument("--leak-ticks", type=int, default=600)
ap.add_argument("--phase-trials", type=int, default=2, help="A->B same-frame trials per method")
ap.add_argument("--out", default=str(DEFAULT_OUT))
ap.add_argument("--quick", action="store_true", help="8 walkers, few ticks, short leak: exercises every path")
ap.add_argument("--no-render", action="store_true", help="write-only benchmark (no render product)")
ap.add_argument("--skip-cost", action="store_true")
ap.add_argument("--skip-phase", action="store_true")
ap.add_argument("--skip-leak", action="store_true")
ap.add_argument("--probe-api", action="store_true", help="log the Fabric prim/attribute inventory and exit after one frame")
ap.add_argument("--delegate", choices=("omni", "fsd", "usd"), default="omni",
                help="omni = the M1 fast scene delegate (default); fsd = Fabric Scene Delegate; usd = no Fabric delegate")
ap.add_argument("--extreme", action="store_true",
                help="prove whether the renderer deforms at all: lift the probe's root joint 1.5 m and compare masks")
ap.add_argument("--lag-test", action="store_true",
                help="write 4 known phases, one step each, and classify which phase each capture shows (lag probe)")
args = ap.parse_args()

if args.quick:
    args.walkers = min(args.walkers, 8)
    args.ticks = min(args.ticks, 8)
    args.leak_ticks = min(args.leak_ticks, 20)
    args.phase_trials = min(args.phase_trials, 1)

OUT = Path(args.out)
OUT.mkdir(parents=True, exist_ok=True)
WALKERS = max(2, int(args.walkers))
RES = (1280, 720)
FOCAL = 24.0
HAP = 20.955                       # S1: RTX 4.5 horizontal aperture; fx = focal * W / HAP
PROBE_POS = (0.0, 0.0, 10.0)
CAM_EYE = (0.0, 3.0, 26.0)
CAM_AT = (0.0, 1.0, -6.0)
PROBE_BODY = "RB_Female_Adult_17"
WALK_CLIP = "s_neutral_walk"
PHASE_A, PHASE_B = 0.375, 0.625   # lowest expected silhouette IoU of the clip (0.52)
STEP_KW = {"pause_timeline": True, "delta_time": 0.0}
SEM_API = "SemanticsAPI:Semantics"

results: dict = {"args": vars(args), "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "phases": {}}


def _json_default(o):
    if hasattr(o, "item"):
        return o.item()
    return str(o)

def save_results():
    try:
        tmp = OUT / "s4_results.json.tmp"
        with open(tmp, "w") as f:
            json.dump(results, f, indent=1, default=_json_default)
        tmp.replace(OUT / "s4_results.json")
    except Exception as exc:  # noqa: BLE001
        log("results save failed:", repr(exc))


def pct(values, q):
    a = sorted(float(v) for v in values)
    if not a:
        return None
    k = min(len(a) - 1, max(0, int(round((len(a) - 1) * q))))
    return a[k]


def summarize(values):
    if not values:
        return {"n": 0}
    return {"n": len(values), "p50": pct(values, 0.50), "p95": pct(values, 0.95),
            "mean": float(sum(values) / len(values)), "min": float(min(values)),
            "max": float(max(values))}


# Start Kit ---------------------------------------------------------------------------------------------------------
from isaacsim import SimulationApp  # noqa: E402

if args.no_render:
    extra = []
elif args.delegate == "omni":
    extra = ["--/omnihydra/useFastSceneDelegate=true"]
elif args.delegate == "fsd":
    extra = ["--/app/useFabricSceneDelegate=true", "--/omnihydra/useFastSceneDelegate=false"]
else:
    extra = ["--/app/useFabricSceneDelegate=false", "--/omnihydra/useFastSceneDelegate=false"]
app = SimulationApp({"headless": True, "width": RES[0], "height": RES[1], "create_new_stage": False,
                     "extra_args": extra})
log("SimulationApp up; extra_args", extra or "none")

import carb.settings  # noqa: E402
import numpy as np  # noqa: E402
import omni.kit.app  # noqa: E402
import omni.usd  # noqa: E402
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade, UsdSkel, Vt  # noqa: E402

settings = carb.settings.get_settings()
SETTINGS_SEEN = {}
for key in ("/app/useFabricSceneDelegate", "/omnihydra/useFastSceneDelegate", "/rtx/post/aa/op",
            "/rtx/post/dlss/execMode"):
    try:
        SETTINGS_SEEN[key] = settings.get(key)
    except Exception as exc:  # noqa: BLE001
        SETTINGS_SEEN[key] = "error: %s" % exc
log("settings", SETTINGS_SEEN)
if not args.no_render:
    settings.set("/rtx/post/aa/op", 0)
    settings.set("/rtx/post/dlss/execMode", 0)

# usdrt / Fabric ----------------------------------------------------------------------------------------------------
FABRIC = False
usdrt_error = None
UUsd = URt = USdf = UGf = UUsdSkel = UVt = None
try:
    from usdrt import Gf as UGf  # noqa: E402
    from usdrt import Rt as URt  # noqa: E402
    from usdrt import Sdf as USdf  # noqa: E402
    from usdrt import Usd as UUsd  # noqa: E402
    from usdrt import UsdSkel as UUsdSkel  # noqa: E402
    from usdrt import Vt as UVt  # noqa: E402
    FABRIC = True
except Exception as exc:  # noqa: BLE001
    usdrt_error = "import: %r" % (exc,)
    log("usdrt import failed:", repr(exc))
log("usdrt", "ok" if FABRIC else usdrt_error)

# Stage -------------------------------------------------------------------------------------------------------------
from valdrada_omni.walker_writers import UsdSkelWriter, _root_matrix  # noqa: E402

ctx = omni.usd.get_context()
stage = ctx.get_stage() or ctx.new_stage()
stage_id = ctx.get_stage_id()
UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
UsdGeom.SetStageMetersPerUnit(stage, 1.0)
UsdGeom.Xform.Define(stage, "/Sim")
UsdGeom.Xform.Define(stage, "/World")

WALKERS_DIR = ROOT / "out" / "usd" / "walkers"
with open(WALKERS_DIR / "manifest.json", encoding="utf-8") as f:
    manifest = json.load(f)
by_body = dict(manifest["byBody"])
bodies = [b for b, _ in sorted(by_body.items(), key=lambda kv: int(kv[1].get("variantIndex", 0)))]
z = np.load(str(WALKERS_DIR / "clips.npz"), allow_pickle=False)
clip_names = [str(s) for s in z["clip_names"]]
clip_index = {name: i for i, name in enumerate(clip_names)}
body_index = {str(b): i for i, b in enumerate(z["body_names"])}
clip_off = {name: int(z["clip_offsets"][i]) for i, name in enumerate(clip_names)}
clip_frames = {name: int(z["clip_frames"][i]) for i, name in enumerate(clip_names)}
clip_fps = {name: float(z["clip_fps"][i]) for i, name in enumerate(clip_names)}
clip_hips = {name: float(z["clip_hipsH"][i]) for i, name in enumerate(clip_names)}
HIPS, ROOT_J = int(z["hips_joint"]), int(z["root_joint"])
GROUND = z["ground"]

GROUND_MAT = None


def make_material(path, color, roughness=0.8, metallic=0.0):
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    sh.CreateIdAttr("UsdPreviewSurface")
    sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
    sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
    sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
    mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
    return mat


def ground_cube():
    mat = make_material("/World/Looks/Ground", (0.42, 0.42, 0.45), roughness=0.9)
    cube = UsdGeom.Cube.Define(stage, "/World/Ground")
    cube.GetSizeAttr().Set(1.0)
    xf = UsdGeom.Xformable(cube)
    xf.AddTranslateOp().Set(Gf.Vec3d(0.0, -0.1, -10.0))
    xf.AddScaleOp().Set(Gf.Vec3f(240.0, 0.2, 240.0))
    UsdShade.MaterialBindingAPI.Apply(cube.GetPrim()).Bind(mat)


def sun_light():
    dome = UsdLux.DomeLight.Define(stage, "/World/Dome")
    dome.GetIntensityAttr().Set(120.0)
    sun = UsdLux.DistantLight.Define(stage, "/World/Sun")
    sun.GetIntensityAttr().Set(3.0)
    sun.GetAngleAttr().Set(1.0)
    sun.GetColorAttr().Set(Gf.Vec3f(1.0, 0.95, 0.88))
    UsdGeom.Xformable(sun.GetPrim()).AddRotateXYZOp().Set(Gf.Vec3f(-45.0, 0.0, -30.0))


CAM_XFORM = None


def camera():
    global CAM_XFORM
    cam = UsdGeom.Camera.Define(stage, "/World/Cam")
    cam.GetFocalLengthAttr().Set(FOCAL)
    cam.GetClippingRangeAttr().Set(Gf.Vec2f(0.5, 5000.0))
    cam.GetFocusDistanceAttr().Set(float(np.linalg.norm(np.asarray(CAM_AT) - CAM_EYE)))
    cam.GetFStopAttr().Set(8.0)
    CAM_XFORM = cam.AddTransformOp()
    CAM_XFORM.Set(Gf.Matrix4d().SetLookAt(Gf.Vec3d(*CAM_EYE), Gf.Vec3d(*CAM_AT), Gf.Vec3d(0, 1, 0)).GetInverse())


def _basis():
    eye = np.asarray(CAM_EYE, dtype=np.float64)
    at = np.asarray(CAM_AT, dtype=np.float64)
    f = at - eye
    f /= np.linalg.norm(f)
    up = np.array([0.0, 1.0, 0.0])
    r = np.cross(f, up)
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    return eye, f, r, u


CAM_BASIS = _basis()
FX = FOCAL * RES[0] / HAP


def project(p):
    eye, f, r, u = CAM_BASIS
    d = np.asarray(p, dtype=np.float64) - eye
    z = float(d @ f)
    return (RES[0] / 2.0 + FX * float(d @ r) / z, RES[1] / 2.0 - FX * float(d @ u) / z, z)


def project_many(pts):
    eye, f, r, u = CAM_BASIS
    d = np.asarray(pts, dtype=np.float64) - eye
    z = d @ f
    x = RES[0] / 2.0 + FX * (d @ r) / z
    y = RES[1] / 2.0 - FX * (d @ u) / z
    return np.stack([x, y, z], axis=1)


def ensure_api(prim, api):
    layer = prim.GetStage().GetEditTarget().GetLayer()
    spec = layer.GetPrimAtPath(prim.GetPath()) or Sdf.CreatePrimInLayer(layer, prim.GetPath())
    if spec is None:
        return False
    op = spec.GetInfo("apiSchemas") if spec.HasInfo("apiSchemas") else Sdf.TokenListOp()
    names = [str(x) for x in list(op.prependedItems) + list(op.explicitItems) + list(op.appendedItems)]
    if api in names:
        return False
    op.prependedItems = [str(x) for x in op.prependedItems] + [api]
    spec.SetInfo("apiSchemas", op)
    return True


def add_semantics(path, key):
    prim = stage.GetPrimAtPath(path)
    ensure_api(prim, SEM_API)
    prim.CreateAttribute("semantic:Semantics:params:semanticType", Sdf.ValueTypeNames.String).Set("class")
    prim.CreateAttribute("semantic:Semantics:params:semanticData", Sdf.ValueTypeNames.String).Set("pedestrian")
    prim.CreateAttribute("valdrada:key", Sdf.ValueTypeNames.String).Set(key)


ground_cube()
sun_light()
camera()

# Walker pool -------------------------------------------------------------------------------------------------------
UsdGeom.Xform.Define(stage, "/Sim/Walkers")
writer = UsdSkelWriter(stage, WALKERS_DIR, log=log)

grid: list[tuple[float, float, float]] = []
cols = [-11.25, -9.0, -6.75, -4.5, -2.25, 2.25, 4.5, 6.75, 9.0, 11.25]
rows = 15
for r in range(rows):
    for c in cols:
        grid.append((c, 0.0, -2.0 - 2.6 * r))
walker_pos = np.asarray([PROBE_POS] + grid[: WALKERS - 1], dtype=np.float64)
walker_body = [PROBE_BODY] + [bodies[1 + (i % (len(bodies) - 1))] for i in range(WALKERS - 1)]
walker_paths = [f"/Sim/Walkers/W{i:04d}" for i in range(WALKERS)]
t_build0 = time.perf_counter()
for i, (path, body) in enumerate(zip(walker_paths, walker_body)):
    writer.create_walker(path, body)
    writer.set_walker_scales([path], [(1.0, 1.0, 1.0)])
    add_semantics(path, f"ped:spike{i}")
writer.set_root_poses(walker_paths, walker_pos, np.tile([0.0, 0.0, 0.0, 1.0], (WALKERS, 1)))
log(f"walkers built: {WALKERS} refs in {time.perf_counter() - t_build0:.1f} s")

# Poses -------------------------------------------------------------------------------------------------------------
clip_q = z["rotations"][clip_off[WALK_CLIP]: clip_off[WALK_CLIP] + clip_frames[WALK_CLIP]].astype(np.float64)
clip_t = z["translations"][clip_off[WALK_CLIP]: clip_off[WALK_CLIP] + clip_frames[WALK_CLIP]].astype(np.float64)
clip_valid = z["valid"][clip_off[WALK_CLIP]: clip_off[WALK_CLIP] + clip_frames[WALK_CLIP]]
CLIP_FRAMES = clip_frames[WALK_CLIP]
CLIP_FPS = clip_fps[WALK_CLIP]
PROBE_BI = body_index[PROBE_BODY]
PROBE_HIPS_H = float(by_body[PROBE_BODY]["hipsH"])
PROBE_CLIP_HIPS = clip_hips[WALK_CLIP]


def sample_phase(phase):
    """The README's sampler at a phase: returns (q float32 (66,4), t float32 (66,3), frame_index, ground m)."""
    F = CLIP_FRAMES
    s = (phase % 1.0) * F
    i0 = int(s) % F
    i1 = (i0 + 1) % F
    a = s - int(s)
    q0, q1 = clip_q[i0], clip_q[i1]
    if np.dot(q0.ravel(), q1.ravel()) < 0:
        q1 = -q1
    q = q0 + (q1 - q0) * a
    q /= np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    t = clip_t[i0] + (clip_t[i1] - clip_t[i0]) * a
    g = float(GROUND[PROBE_BI, clip_off[WALK_CLIP] + i0] * (1.0 - a)
              + GROUND[PROBE_BI, clip_off[WALK_CLIP] + i1] * a)
    return q.astype(np.float32), t.astype(np.float32), i0, g


def pose_arrays(phases):
    """(N,66,4) rotations, (N,66,3) translations for the README rule, the probe's body's height/ground."""
    n = len(phases)
    rot = np.zeros((n, 66, 4), np.float32)
    trans = np.zeros((n, 66, 3), np.float32)
    for i, ph in enumerate(phases):
        q, t, i0, g = sample_phase(ph)
        tt = t.copy()
        tt[HIPS] = t[HIPS] * (PROBE_HIPS_H / PROBE_CLIP_HIPS)
        tt[ROOT_J] = (0.0, -g, 0.0)
        rot[i] = q
        trans[i] = tt
    return rot, trans


phases = np.asarray([(i * 0.137) % 1.0 for i in range(WALKERS)], dtype=np.float64)
ADVANCE = 0.05 * CLIP_FPS / CLIP_FRAMES            # one 0.05 s state at rate 1, in phase
tick_i = 0


def next_pose():
    global tick_i
    ph = (phases + tick_i * ADVANCE) % 1.0
    tick_i += 1
    return pose_arrays(ph)


# Render product / annotators ---------------------------------------------------------------------------------------
RENDER = not args.no_render
rgb_annot = sem_annot = depth_annot = None
if RENDER:
    for _ in range(20):
        app.update()
    # initial pose must be authored before the render product exists
    r0, t0 = pose_arrays(phases)
    if args.extreme:
        qx, tx, _i0, gx = sample_phase(PHASE_A)
        r0[0] = qx
        t0[0] = tx
        t0[0][HIPS] = tx[HIPS] * (PROBE_HIPS_H / PROBE_CLIP_HIPS)
        t0[0][ROOT_J] = (0.0, 1.5 - gx, 0.0)          # the first draw itself gets a lifted probe
    writer.set_skel(walker_paths, r0, t0)
    import omni.replicator.core as rep  # noqa: E402

    rep.orchestrator.set_capture_on_play(False)
    rp = rep.create.render_product("/World/Cam", RES)
    rgb_annot = rep.AnnotatorRegistry.get_annotator("rgb")
    rgb_annot.attach(rp)
    sem_annot = rep.AnnotatorRegistry.get_annotator(
        "semantic_segmentation", init_params={"colorize": False, "semanticTypes": ["class"]})
    sem_annot.attach(rp)
    depth_annot = rep.AnnotatorRegistry.get_annotator("distance_to_image_plane")
    depth_annot.attach(rp)
    log("render product + rgb/semantic/depth annotators created")


def step_frame(subframes=2, kw=None):
    if RENDER:
        rep.orchestrator.step(rt_subframes=subframes, **(STEP_KW if kw is None else kw))


def rgb_data():
    d = rgb_annot.get_data()
    a = np.asarray(d.get("data") if isinstance(d, dict) else d)
    return a


def sem_data():
    return sem_annot.get_data()


def depth_data():
    d = depth_annot.get_data()
    return np.asarray(d.get("data") if isinstance(d, dict) else d)


if RENDER:
    first_rgb = None
    first_sem = None
    for k in range(120):
        step_frame()
        d = rgb_data()
        if d is not None and d.shape[:2] == (RES[1], RES[0]) and d.size and d.max() > 0:
            first_rgb = d
            first_sem = sem_data()
            log("render warm after", k + 1, "steps, shape", d.shape, d.dtype)
            break
        if k % 10 == 0:
            log("warm step", k, "shape", None if d is None else d.shape)
    if first_rgb is None:
        log("WARNING: render never produced non-empty data")
    try:
        from PIL import Image
        Image.fromarray(np.ascontiguousarray(first_rgb[..., :3])).save(str(OUT / "s4_first_frame.png"))
        log("saved", OUT / "s4_first_frame.png")
    except Exception as exc:  # noqa: BLE001
        log("png save failed", repr(exc))

# Fabric attach + the usdrt walker array attributes ----------------------------------------------------------------
USTAGE = None
FABRIC_ROT: list = []
FABRIC_TRANS: list = []
fabric_info: dict = {"available": False}


def fabric_attach():
    global USTAGE, FABRIC_ROT, FABRIC_TRANS
    USTAGE = UUsd.Stage.Attach(stage_id)
    FABRIC_ROT, FABRIC_TRANS = [], []
    invalid_anim = 0
    for path in walker_paths:
        prim = USTAGE.GetPrimAtPath(USdf.Path(path + "/Anim"))
        if prim is None or not prim.IsValid():
            invalid_anim += 1
            FABRIC_ROT.append(None)
            FABRIC_TRANS.append(None)
            continue
        anim = UUsdSkel.Animation(prim)
        FABRIC_ROT.append(anim.CreateRotationsAttr())
        FABRIC_TRANS.append(anim.CreateTranslationsAttr())
    roots = 0
    for i, path in enumerate(walker_paths):
        prim = USTAGE.GetPrimAtPath(USdf.Path(path))
        if prim is not None and prim.IsValid():
            # creating _localMatrix makes OmniHydra stop reading the USD translate/orient/scale: publish the same
            # root the USD prim already has (spike S4 fix; the real FabricSkelWriter does exactly this in _write_root)
            m = _root_matrix(walker_pos[i], (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0))
            URt.Xformable(prim).CreateLocalMatrixAttr().Set(UGf.Matrix4d(*[float(x) for x in m.reshape(-1)]))
            roots += 1
    fabric_info.update({"available": True, "anims": WALKERS - invalid_anim, "invalid_anim": invalid_anim,
                        "roots": roots, "usdrt_skel_module": hasattr(UUsdSkel, "Animation")})
    log(f"fabric attach: {WALKERS - invalid_anim}/{WALKERS} /Anim prims, {roots} roots, "
        f"invalid_anim {invalid_anim}")
    return invalid_anim == 0


def fabric_write(idx, rot_i, trans_i):
    a = FABRIC_ROT[idx]
    b = FABRIC_TRANS[idx]
    if a is None:
        return False
    ok = True
    try:
        ok &= bool(a.Set(UVt.QuatfArray(np.ascontiguousarray(rot_i, dtype=np.float32))))
    except Exception as exc:  # noqa: BLE001
        log("fabric rotations Set failed:", repr(exc))
        return False
    try:
        ok &= bool(b.Set(UVt.Vec3fArray(np.ascontiguousarray(trans_i, dtype=np.float32))))
    except Exception as exc:  # noqa: BLE001
        log("fabric translations Set failed:", repr(exc))
        return False
    return ok


def probe_api_inventory():
    """Log what the Fabric stage holds for one walker (helps when a path is unsupported)."""
    if not FABRIC:
        results["fabric_inventory"] = {"fabric": False, "error": usdrt_error}
        return
    try:
        if USTAGE is None:
            fabric_attach()
        path = walker_paths[0]
        prim = USTAGE.GetPrimAtPath(USdf.Path(path))
        anim = USTAGE.GetPrimAtPath(USdf.Path(path + "/Anim"))
        skel = USTAGE.GetPrimAtPath(USdf.Path(path + "/Skeleton"))
        body = USTAGE.GetPrimAtPath(USdf.Path(path + "/Body"))
        info = {
            "fabric": True,
            "root_valid": bool(prim is not None and prim.IsValid()),
            "root_type": str(prim.GetTypeName()) if prim is not None and prim.IsValid() else None,
            "anim_valid": bool(anim is not None and anim.IsValid()),
            "anim_attrs": [str(a.GetName()) for a in anim.GetAttributes()] if anim is not None and anim.IsValid() else [],
            "skeleton_valid": bool(skel is not None and skel.IsValid()),
            "body_valid": bool(body is not None and body.IsValid()),
            "rot_attr_type": str(FABRIC_ROT[0].GetTypeName()) if FABRIC_ROT and FABRIC_ROT[0] is not None else None,
            "trans_attr_type": str(FABRIC_TRANS[0].GetTypeName()) if FABRIC_TRANS and FABRIC_TRANS[0] is not None else None,
        }
        results["fabric_inventory"] = info
        log("fabric inventory:", json.dumps(info))
    except Exception as exc:  # noqa: BLE001
        results["fabric_inventory"] = {"fabric": True, "error": repr(exc)}
        log("fabric inventory failed:", repr(exc))


if FABRIC:
    fabric_attach()
    probe_api_inventory()
    # write the current pose through Fabric and render one frame through the fabric path
    if RENDER and not args.no_render:
        rr, tt = pose_arrays(phases)
        ok = sum(1 for i in range(WALKERS) if fabric_write(i, rr[i], tt[i]))
        log(f"fabric probe write: {ok}/{WALKERS} ok")
        step_frame()
        try:
            from PIL import Image
            Image.fromarray(np.ascontiguousarray(rgb_data()[..., :3])).save(str(OUT / "s4_fabric_probe.png"))
        except Exception as exc:  # noqa: BLE001
            log("png save failed", repr(exc))
if args.probe_api:
    save_results()
    log("--probe-api: done")
    raise SystemExit(0)

# Expected silhouettes (canonical UsdSkel skinning on a reference stage) --------------------------------------------
REF_STAGE = None
REF_WRITER = None
REF_POINTS = {}


def ref_skin(points_out):
    cache = UsdSkel.Cache()
    root = UsdSkel.Root(REF_STAGE.GetPrimAtPath("/Ref/P"))
    cache.Populate(root, Usd.TraverseInstanceProxies())
    for binding in cache.ComputeSkelBindings(root, Usd.TraverseInstanceProxies()):
        sq = cache.GetSkelQuery(binding.GetSkeleton())
        xf = sq.ComputeSkinningTransforms(0)
        for target in binding.GetSkinningTargets():
            prim = target.GetPrim()
            pts = Vt.Vec3fArray(UsdGeom.Mesh(prim).GetPointsAttr().Get(0))
            target.ComputeSkinnedPoints(xf, pts, 0)
            points_out[prim.GetName()] = np.array(pts, np.float64)


def build_expected(phase):
    """World-space skinned vertices of the probe at `phase` (canonical UsdSkel, plus the probe root translate)."""
    global REF_STAGE, REF_WRITER
    if REF_STAGE is None:
        REF_STAGE = Usd.Stage.CreateInMemory()
        REF_WRITER = UsdSkelWriter(REF_STAGE, WALKERS_DIR, log=lambda m: None)
        REF_WRITER.create_walker("/Ref/P", PROBE_BODY)
        REF_WRITER.set_walker_scales(["/Ref/P"], [(1.0, 1.0, 1.0)])
        REF_WRITER.set_root_poses(["/Ref/P"], [[0.0, 0.0, 0.0]], [[0.0, 0.0, 0.0, 1.0]])
    q, t, i0, g = sample_phase(phase)
    tt = t.copy()
    tt[HIPS] = t[HIPS] * (PROBE_HIPS_H / PROBE_CLIP_HIPS)
    tt[ROOT_J] = (0.0, -g, 0.0)
    REF_WRITER.set_skel(["/Ref/P"], q[None, ...], tt[None, ...])
    out = {}
    ref_skin(out)
    pts = out["Body"] + np.asarray(PROBE_POS)
    return pts, out


def splat_mask(proj, roi=None):
    """Expected silhouette as projected-skinned-vertex splats, dilated 2 px (fast; the mesh has ~18k vertices)."""
    mask = np.zeros((RES[1], RES[0]), dtype=bool)
    if roi is not None:
        x0, y0, x1, y1 = roi
    else:
        x0, y0, x1, y1 = 0, 0, RES[0], RES[1]
    u = np.round(proj[:, 0]).astype(np.int64)
    v = np.round(proj[:, 1]).astype(np.int64)
    ok = (proj[:, 2] > 0.1) & (u >= x0) & (u < x1) & (v >= y0) & (v < y1)
    mask[v[ok], u[ok]] = True
    return dilate(mask, 2)


def mask_from_points_world(pts, roi=None):
    proj = project_many(pts)
    return splat_mask(proj, roi=roi)


def depth_from_points_world(pts):
    """Expected view-axis depth per pixel (nearest projected vertex), plus its dilated mask."""
    proj = project_many(pts)
    dep = np.full((RES[1], RES[0]), np.inf, dtype=np.float64)
    u = np.round(proj[:, 0]).astype(np.int64)
    v = np.round(proj[:, 1]).astype(np.int64)
    ok = (proj[:, 2] > 0.1) & (u >= 0) & (u < RES[0]) & (v >= 0) & (v < RES[1])
    np.minimum.at(dep, (v[ok], u[ok]), proj[ok, 2])
    mask = dilate(np.isfinite(dep), 2)
    return mask, dep


def pedestrian_mask(sem):
    if not sem:
        return None
    data = sem.get("data")
    info = sem.get("info") or {}
    id_to_label = info.get("idToLabels") or {}
    ids = []
    for k, v in id_to_label.items():
        name = v.get("class") if isinstance(v, dict) else None
        if name == "pedestrian":
            ids.append(int(k))
    if not ids:
        return np.zeros((RES[1], RES[0]), dtype=bool)
    return np.isin(np.asarray(data), np.asarray(ids, dtype=np.uint32))


def iou(a, b):
    u = int(np.logical_or(a, b).sum())
    if u == 0:
        return 0.0
    return float(np.logical_and(a, b).sum()) / u


def dilate(mask, r):
    out = mask.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx == 0 and dy == 0:
                continue
            out |= np.roll(np.roll(mask, dy, axis=0), dx, axis=1)
    return out


def save_rgb_sem(tag, rgb, sem, exp_a=None, exp_b=None, extra=None):
    try:
        from PIL import Image
        Image.fromarray(np.ascontiguousarray(rgb[..., :3])).save(str(OUT / f"{tag}_rgb.png"))
        pm = pedestrian_mask(sem)
        if pm is not None:
            Image.fromarray((pm.astype(np.uint8) * 255)).save(str(OUT / f"{tag}_ped.png"))
            over = np.ascontiguousarray(rgb[..., :3]).copy()
            over[pm] = (0.35 * over[pm] + 0.65 * np.array([0, 255, 0])).astype(np.uint8)
            if extra is not None:
                over[extra] = (0.25 * over[extra] + 0.75 * np.array([255, 0, 255])).astype(np.uint8)
            Image.fromarray(over).save(str(OUT / f"{tag}_annotated.png"))
        if exp_a is not None:
            Image.fromarray((exp_a.astype(np.uint8) * 255)).save(str(OUT / f"{tag}_expectedA.png"))
        if exp_b is not None:
            Image.fromarray((exp_b.astype(np.uint8) * 255)).save(str(OUT / f"{tag}_expectedB.png"))
    except Exception as exc:  # noqa: BLE001
        log("png save failed", tag, repr(exc))


# Lag probe: two maximally different phases, one write + one capture per variant --------------------------------
if args.lag_test and RENDER:
    LA, LB = 0.375, 0.625
    pa, _ = build_expected(LA)
    pb, _ = build_expected(LB)
    ma = mask_from_points_world(pa)
    mb = mask_from_points_world(pb)
    region = dilate(ma | mb, 4)

    def _phase_pose(p):
        q, t, i0, g = sample_phase(p)
        tt = t.copy()
        tt[HIPS] = t[HIPS] * (PROBE_HIPS_H / PROBE_CLIP_HIPS)
        tt[ROOT_J] = (0.0, -g, 0.0)
        return q, tt

    def _write_probe_phase(p):
        q, tt = _phase_pose(p)
        fabric_write(0, q, tt)

    def _capture(step_fn):
        step_fn()
        pm = pedestrian_mask(sem_data())
        return (pm & region) if pm is not None else np.zeros_like(region)

    def _classify(m):
        ia, ib = iou(m, ma), iou(m, mb)
        return ("B" if ib > ia else "A"), round(float(ia), 3), round(float(ib), 3)

    def _n_steps(n):
        def run():
            for _ in range(n):
                step_frame(2, STEP_KW)
        return run

    variants = {f"steps{n}": _n_steps(n) for n in (1, 2, 3, 4, 5, 6)}
    lag = {"phases": {"A": LA, "B": LB}, "expected_iou_ab": round(float(iou(ma, mb)), 3), "variants": {}}
    for name, step_fn in variants.items():
        for _ in range(2):                       # settle on A
            _write_probe_phase(LA)
            step_fn()
        _write_probe_phase(LB)
        t0 = time.perf_counter()
        m = _capture(step_fn)
        ms = (time.perf_counter() - t0) * 1000.0
        matched, ia, ib = _classify(m)
        lag["variants"][name] = {"matched": matched, "iou_A": ia, "iou_B": ib,
                                "step_ms": round(ms, 1), "mask_area": int(m.sum())}
        log(f"lag {name}: matched {matched} (A {ia}, B {ib}), action {ms:.1f} ms, area {int(m.sum())}")
    results["lag"] = lag
    save_results()

METHODS = ["usd"] + (["usdrt"] if FABRIC and fabric_info.get("available") else [])

# Extreme-pose probe: does the renderer deform the mesh at all? -----------------------------------------------------
if args.extreme and RENDER:
    exp = {}

    def _capture_pair(tag):
        step_frame()
        return rgb_data(), sem_data()

    def _probe_mask(sem):
        pm = pedestrian_mask(sem)
        return pm if pm is not None else np.zeros((RES[1], RES[0]), bool)

    def _write_probe(method, lift):
        q, t, i0, g = sample_phase(PHASE_A)
        tt = t.copy()
        tt[HIPS] = t[HIPS] * (PROBE_HIPS_H / PROBE_CLIP_HIPS)
        tt[ROOT_J] = (0.0, float(lift) - g, 0.0)        # lift the whole skeleton by `lift` metres
        if method == "usd":
            writer.set_skel([walker_paths[0]], q[None, ...], tt[None, ...])
        else:
            fabric_write(0, q, tt)
        return True

    try:
        fm = pedestrian_mask(first_sem) if first_sem is not None else None
        if fm is not None and fm.any():
            ysf, xsf = np.nonzero(fm)
            log(f"extreme first-draw probe mask: area {int(fm.sum())} centroid "
                f"{float(xsf.mean()):.1f},{float(ysf.mean()):.1f}")
            exp["first_draw"] = {"area": int(fm.sum()),
                                 "centroid": [float(xsf.mean()), float(ysf.mean())]}
    except Exception as exc:  # noqa: BLE001
        log("first-draw mask failed:", repr(exc))
    for method in METHODS:
        _write_probe(method, 0.0)
        rgb0, sem0 = _capture_pair(f"extreme_{method}_normal")
        m0 = _probe_mask(sem0)
        _write_probe(method, 1.5)
        rgb1, sem1 = _capture_pair(f"extreme_{method}_lifted")
        m1 = _probe_mask(sem1)
        # compare only inside a band around the probe
        ys, xs = np.nonzero(m0)
        if len(xs):
            roi = (max(0, int(xs.min()) - 20), max(0, int(ys.min()) - 200),
                   min(RES[0], int(xs.max()) + 21), min(RES[1], int(ys.max()) + 21))
            band = np.zeros_like(m0)
            band[roi[1]:roi[3], roi[0]:roi[2]] = True
        else:
            band = np.ones_like(m0)
        inter = float(np.logical_and(m0, m1).sum())
        union = float(np.logical_or(m0, m1).sum())
        i = inter / union if union else 0.0
        c0 = np.array([xs.mean(), ys.mean()]) if len(xs) else np.array([np.nan, np.nan])
        ys1, xs1 = np.nonzero(m1)
        c1 = np.array([xs1.mean(), ys1.mean()]) if len(xs1) else np.array([np.nan, np.nan])
        means = {"area_normal": int(m0.sum()), "area_lifted": int(m1.sum()),
                 "iou": i, "centroid_normal": c0.tolist(), "centroid_lifted": c1.tolist(),
                 "centroid_dy_px": float(c1[1] - c0[1]) if len(xs) and len(xs1) else None}
        exp[method] = means
        log(f"extreme {method}: {json.dumps(means)}")
        save_rgb_sem(f"extreme_{method}_normal", rgb0, sem0)
        save_rgb_sem(f"extreme_{method}_lifted", rgb1, sem1)
    results["extreme"] = exp
    save_results()

# Cost benchmark ----------------------------------------------------------------------------------------------------
def rss_mb():
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return None


def gpu_mb():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5)
        return float(out.stdout.strip().splitlines()[0])
    except Exception:  # noqa: BLE001
        return None


def usd_prim_count():
    return sum(1 for _ in stage.Traverse())


def fabric_prim_count():
    if USTAGE is None:
        return None
    try:
        return sum(1 for _ in USTAGE.Traverse())
    except Exception:  # noqa: BLE001
        return None


def write_usd_indices(idx):
    rot, trans = pose_arrays([(phases[i] + tick_i * ADVANCE) % 1.0 for i in idx])
    paths = [walker_paths[i] for i in idx]
    writer.set_skel(paths, rot, trans)


def benchmark(method):
    global tick_i
    tick_i = 0
    on_total, off_total, on_write, off_write = [], [], [], []
    fails = 0
    for k in range(args.ticks):
        # ON
        rot, trans = next_pose()
        tw0 = time.perf_counter()
        if method == "usd":
            writer.set_skel(walker_paths, rot, trans)
        else:
            bad = 0
            for i in range(WALKERS):
                if not fabric_write(i, rot[i], trans[i]):
                    bad += 1
            fails += bad
            if bad == WALKERS:
                log("fabric writes all failing; aborting benchmark")
                break
        tw1 = time.perf_counter()
        step_frame()
        rgb_data()
        tw2 = time.perf_counter()
        on_write.append((tw1 - tw0) * 1000.0)
        on_total.append((tw2 - tw0) * 1000.0)
        # OFF (no write at all)
        tf0 = time.perf_counter()
        step_frame()
        rgb_data()
        tf1 = time.perf_counter()
        off_write.append(0.0)
        off_total.append((tf1 - tf0) * 1000.0)
        if (k + 1) % 10 == 0:
            log(f"  {method}: {k + 1}/{args.ticks} on p50 {pct(on_total, .5):.1f} ms off p50 "
                f"{pct(off_total, .5):.1f} ms")
    n = min(len(on_total), len(off_total))
    added = [on_total[i] - off_total[i] for i in range(n)]
    out = {
        "method": method,
        "ticks": n,
        "write": summarize(on_write),
        "on_total": summarize(on_total),
        "off_total": summarize(off_total),
        "added_total": summarize(added),
        "added_p50": pct(added, 0.5),
        "added_p95": pct(added, 0.95),
        "fails": fails,
    }
    log(f"RESULT {method}: write p50 {out['write']['p50']:.2f} / p95 {out['write']['p95']:.2f} ms; "
        f"tick ON p50 {out['on_total']['p50']:.1f} / OFF p50 {out['off_total']['p50']:.1f}; "
        f"added p50 {out['added_p50']:.2f} / p95 {out['added_p95']:.2f} ms")
    return out


if not args.skip_cost and RENDER:
    results["cost"] = {}
    for method in METHODS:
        results["cost"][method] = benchmark(method)
        save_results()

# Phase match + same frame -------------------------------------------------------------------------------------------
if not args.skip_phase and RENDER:
    exp_a_pts, _ = build_expected(PHASE_A)
    exp_b_pts, _ = build_expected(PHASE_B)
    exp_a = mask_from_points_world(exp_a_pts)
    exp_b = mask_from_points_world(exp_b_pts)
    exp_a_mask, exp_a_dep = depth_from_points_world(exp_a_pts)
    exp_b_mask, exp_b_dep = depth_from_points_world(exp_b_pts)
    union = exp_a_mask | exp_b_mask            # the two expected silhouettes (+2 px), no ground ring
    region = dilate(exp_a | exp_b, 25)
    ys, xs = np.nonzero(region)
    roi = [int(max(0, xs.min() - 8)), int(max(0, ys.min() - 8)),
           int(min(RES[0], xs.max() + 9)), int(min(RES[1], ys.max() + 9))] if len(xs) else None
    log(f"phase masks: A area {int(exp_a.sum())}, B area {int(exp_b.sum())}, IoU(A,B) {iou(exp_a, exp_b):.3f}, "
        f"union area {int(union.sum())}")
    results["phase"] = {"exp_area_a": int(exp_a.sum()), "exp_area_b": int(exp_b.sum()),
                        "exp_iou_ab": iou(exp_a, exp_b), "roi": roi, "methods": {}}

    def capture_now():
        step_frame()
        return rgb_data(), sem_data(), depth_data()

    def probe_write(method, phase):
        q, t, i0, g = sample_phase(phase)
        tt = t.copy()
        tt[HIPS] = t[HIPS] * (PROBE_HIPS_H / PROBE_CLIP_HIPS)
        tt[ROOT_J] = (0.0, -g, 0.0)
        if method == "usd":
            writer.set_skel([walker_paths[0]], q[None, ...], tt[None, ...])
        else:
            return fabric_write(0, q, tt)
        return True

    for method in METHODS:
        mres = {"trials": [], "same_frame": 0, "lag": 0, "unclear": 0}
        for trial in range(args.phase_trials):
            seq = [(PHASE_A, PHASE_B)] if trial % 2 == 0 else [(PHASE_B, PHASE_A)]
            exp_by_phase = {PHASE_A: (exp_a, exp_a_pts), PHASE_B: (exp_b, exp_b_pts)}
            for first, second in seq:
                probe_write(method, first)
                rgb1, sem1, dep1 = capture_now()
                probe_write(method, second)
                rgb2, sem2, dep2 = capture_now()
                pm1 = pedestrian_mask(sem1)
                pm2 = pedestrian_mask(sem2)
                ea, eb = exp_a, exp_b
                # The probe is the only walker closer than 22 m; the depth plane isolates it from the crowd and from
                # the semantic table, so the pose test does not depend on the label pass.
                d1, d2 = dep1, dep2
                m1 = (pm1 & union) if pm1 is not None else np.zeros_like(union)
                m2 = (pm2 & union) if pm2 is not None else np.zeros_like(union)
                ia_1 = iou(m1, ea & union)
                ib_1 = iou(m1, eb & union)
                ia_2 = iou(m2, ea & union)
                ib_2 = iou(m2, eb & union)
                # per capture: does it match its own written phase better?
                own1 = ia_1 if first == PHASE_A else ib_1
                other1 = ib_1 if first == PHASE_A else ia_1
                own2 = ib_2 if second == PHASE_B else ia_2
                other2 = ia_2 if second == PHASE_B else ib_2
                # semantic pixels found at all
                found = int(m1.sum()) > 30 and int(m2.sum()) > 30
                same = bool(found and own1 > other1 + 0.05 and own2 > other2 + 0.05)
                if same:
                    mres["same_frame"] += 1
                elif found and (other1 > own1 + 0.05 or other2 > own2 + 0.05):
                    mres["lag"] += 1
                else:
                    mres["unclear"] += 1
                def _derr(dep, mask, exp_mask, exp_dep):
                    sel = mask & exp_mask & np.isfinite(dep) & np.isfinite(exp_dep)
                    if not sel.any():
                        return None
                    return float(np.mean(np.abs(dep[sel] - exp_dep[sel])))

                derr1_own = _derr(d1, m1, exp_a_mask if first == PHASE_A else exp_b_mask,
                                  exp_a_dep if first == PHASE_A else exp_b_dep)
                derr1_other = _derr(d1, m1, exp_b_mask if first == PHASE_A else exp_a_mask,
                                    exp_b_dep if first == PHASE_A else exp_a_dep)
                derr2_own = _derr(d2, m2, exp_b_mask if second == PHASE_B else exp_a_mask,
                                  exp_b_dep if second == PHASE_B else exp_a_dep)
                derr2_other = _derr(d2, m2, exp_a_mask if second == PHASE_B else exp_b_mask,
                                    exp_a_dep if second == PHASE_B else exp_b_dep)
                mres["trials"].append({
                    "first": first, "second": second, "render_iou": iou(m1, m2),
                    "depth_err_own": [derr1_own, derr2_own],
                    "depth_err_other": [derr1_other, derr2_other],
                    "io_u_first_own": own1, "io_u_first_other": other1,
                    "io_u_second_own": own2, "io_u_second_other": other2,
                    "found": found, "same_frame": same,
                    "caps": {"area1": int(m1.sum()), "area2": int(m2.sum())},
                })
                save_rgb_sem(f"phase_{method}_{trial}_{first:.2f}_{second:.2f}", rgb1, sem1, exp_a, exp_b,
                             extra=union)
                save_rgb_sem(f"phase_{method}_{trial}_{first:.2f}_{second:.2f}_b", rgb2, sem2, exp_a, exp_b,
                             extra=union)
                log(f"  phase {method} trial {trial}: {first}->{second}; own1 {own1:.3f} other1 {other1:.3f}; "
                    f"own2 {own2:.3f} other2 {other2:.3f}; same_frame {same}")
        own = [min(t["io_u_first_own"], t["io_u_second_own"]) for t in mres["trials"]]
        mres["min_own_iou"] = min(own) if own else 0.0
        mres["max_render_iou"] = max((t["render_iou"] for t in mres["trials"]), default=0.0)
        mres["pass"] = bool(mres["same_frame"] >= 2 * args.phase_trials and not mres["lag"]
                            and mres["min_own_iou"] >= 0.50)
        results["phase"]["methods"][method] = mres
        save_results()

# Leak --------------------------------------------------------------------------------------------------------------
if not args.skip_leak and RENDER and METHODS:
    method = "usdrt" if "usdrt" in METHODS else "usd"
    log(f"leak: {args.leak_ticks} ticks, method {method}")
    samples = []
    block_times = []
    for k in range(args.leak_ticks):
        rot, trans = next_pose()
        t0 = time.perf_counter()
        if method == "usd":
            writer.set_skel(walker_paths, rot, trans)
        else:
            for i in range(WALKERS):
                fabric_write(i, rot[i], trans[i])
        step_frame()
        rgb_data()
        block_times.append((time.perf_counter() - t0) * 1000.0)
        if k % 100 == 0 or k == args.leak_ticks - 1:
            samples.append({"tick": k, "rss_mb": rss_mb(), "gpu_mb": gpu_mb(),
                            "usd_prims": usd_prim_count(), "fabric_prims": fabric_prim_count(),
                            "tick_p50_window": pct(block_times[-100:], 0.5)})
            log("leak sample", json.dumps(samples[-1]))
    results["leak"] = {"method": method, "ticks": args.leak_ticks, "samples": samples,
                       "tick_p50": pct(block_times, 0.5), "tick_p95": pct(block_times, 0.95)}

results["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
results["versions"] = {"python": platform.python_version(), "numpy": np.__version__,
                       "usd": str(Usd.GetVersion()), "settings": SETTINGS_SEEN,
                       "fabric": FABRIC, "usdrt_error": usdrt_error, "fabric_info": fabric_info}
save_results()
log("results saved to", OUT / "s4_results.json")
