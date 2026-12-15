#!/usr/bin/env python3
"""Spike S3: per-tick pose write throughput for a Valdrada renderer inside Isaac Sim 4.5.

Measures, headless at 1280x720, how long it takes to write 500 vehicles x 5 prims (body + 4 wheels with steer and
spin) and 150 walkers (one prim each) - 2650 written prims per tick - for:

  1. usd_changeblock   plain USD: xformOp:translate + xformOp:orient inside one Sdf.ChangeBlock per tick
  2. fabric_usdrt      USDRT/Fabric: _worldPosition + _worldOrientation through usdrt.Rt.Xformable
  3. fabric_primview   isaacsim.core.prims.XFormPrim.set_world_poses(usd=False) (warp kernels -> Fabric)
  4. point_instancer   UsdGeom.PointInstancer positions/orientations arrays
                       (bodies 1 instancer, wheels 4 instancers of 500, walkers 1 instancer)
  5. combo_fabric_pi   Fabric bodies + walkers (direct attribute Set) + PointInstancer wheels
  5b. combo_view_pi    XFormPrim bodies + walkers (warp) + PointInstancer wheels  <- expected best

Each method writes the same numpy pose arrays; pose generation is untimed, every numpy->Gf/Vt conversion is inside the
timer. Then, for each method, a labelled marker is moved left/right through that method and ONE
rep.orchestrator.step(rt_subframes=2) is rendered; the semantic and rgb planes are checked for the marker at the new
position (same-frame test) and at the old one (lag test). A leak check runs the best combination for --leak-ticks with
a render step and an rgb readback per tick, recording RSS, GPU memory and the USD prim count. Finally the real
out/usd/vehicles/<kind>.usda prototype is referenced 50 times (instanceable) and moved with the best method; depth
probes verify that the instanceable references follow.

Writes out/spikes/s3/s3_results.json and a few PNGs. The stage is anonymous (never saved).

Run from the repository root (container image valdrada-omniverse:4.5.0):

  docker run --rm --runtime nvidia --ipc host --shm-size 8g \
    -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
    -v "$PWD":/workspace/valdrada -v valdrada-omniverse_omni-cache:/opt/ov \
    --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
    /opt/isaac/bin/python /workspace/valdrada/renderer/experiments/spikes/s3_pose_throughput.py

Use --quick for a small smoke run (20 vehicles) that exercises every code path.
"""
import argparse
import faulthandler
import json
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
    print("[s3 %7.1fs]" % (time.time() - T0), *a, flush=True)


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT = ROOT / "out" / "spikes" / "s3"

ap = argparse.ArgumentParser()
ap.add_argument("--ticks", type=int, default=100, help="timed ticks per write method")
ap.add_argument("--leak-ticks", type=int, default=1000)
ap.add_argument("--leak-method", default="",
                help="run only the leak check with this write method (skips the per-method benchmarks)")
ap.add_argument("--real-count", type=int, default=50, help="real prototype references under /Sim/Vehicles")
ap.add_argument("--real-kinds", default="mini,taxi,suv,van,boxtruck",
                help="comma-separated out/usd/vehicles kinds, dealt round-robin over the real references")
ap.add_argument("--real-layout", default="both", choices=["noninstanceable", "instanceable", "both"],
                help="real-pool layout under test; 'both' builds both pools and tests the instanceable one too")
ap.add_argument("--real-ticks", type=int, default=100, help="timed ticks for the real prototype write path")
ap.add_argument("--real-timing-only", action="store_true",
                help="real pool: build, time the write paths and probe instance-proxy edits, then exit (no render)")
ap.add_argument("--try-combo-view-pi", action="store_true",
                help="run the XFormPrim+PointInstancer combo (SIGSEGVs in Kit 106.5 without a sync; see docs/reports/s3_report.md)")
ap.add_argument("--visibility-trials", type=int, default=4)
ap.add_argument("--out", default=str(DEFAULT_OUT))
ap.add_argument("--skip", default="", help="comma-separated method names to skip")
ap.add_argument("--quick", action="store_true", help="20 vehicles / 10 walkers / 3 ticks: API smoke run")
ap.add_argument("--no-render", action="store_true", help="write benchmark only (no product, no visibility, no leak render)")
ap.add_argument("--no-leak", action="store_true")
ap.add_argument("--no-visibility", action="store_true")
ap.add_argument("--no-real", action="store_true")
ap.add_argument("--only-real", action="store_true", help="build the real prototype pool and run only the real phase")
ap.add_argument("--probe", default="",
                help="run one crash-isolation case, write s3_probe_<case>.json and exit: view_only, pi_only, "
                     "view_only_update, pi_only_update, localmatrix_update, localmatrix_warp_update, "
                     "view_usd_scalar_update, view_pi_noupdate, pi_view_noupdate, view_pi_update, pi_update_view, "
                     "view_pi_update_after, view_pi_once, view_pi_render, fabric_pi_then_view_pi, "
                     "late_prim_view_pi, sequence_view_pi, instance_proxy_write")
ap.add_argument("--probe-ticks", type=int, default=60)
ap.add_argument("--probe-render", action="store_true", help="probe with a render product and a render step per tick")
args = ap.parse_args()

if args.quick:
    args.ticks = min(args.ticks, 3)
    args.leak_ticks = min(args.leak_ticks, 5)
    args.real_count = min(args.real_count, 3)
    args.visibility_trials = min(args.visibility_trials, 2)
    args.real_ticks = min(args.real_ticks, 3)
if args.no_render:
    args.no_visibility = True
    args.no_leak = True
if args.probe:
    args.no_leak = True
    args.no_visibility = True
    args.no_real = True
    if not args.probe_render:
        args.no_render = True
    if args.probe_render:
        args.no_render = False
if args.only_real:
    args.no_leak = True
    args.no_visibility = True
    args.skip = ",".join(filter(None, [args.skip,
        "usd_changeblock,fabric_localmatrix,fabric_usdrt,fabric_primview,point_instancer,combo_fabric_pi,"
        "combo_view_pi"]))
if args.leak_method:
    args.skip = ",".join(filter(None, [args.skip,
        "usd_changeblock,fabric_localmatrix,fabric_usdrt,fabric_primview,point_instancer,combo_fabric_pi,"
        "combo_view_pi"]))
if args.probe_render and args.no_render:
    args.no_render = False

OUT = Path(args.out)
OUT.mkdir(parents=True, exist_ok=True)
SKIP = {s.strip() for s in args.skip.split(",") if s.strip()}

def save_results():
    """Write the current results after each phase, so a later SIGSEGV/hang still leaves the measured data."""
    try:
        with open(OUT / "s3_results.json", "w") as f:
            json.dump(results, f, indent=1)
    except Exception:  # noqa: BLE001
        pass

# Scene constants ---------------------------------------------------------------------------------------------------
NVEH = 20 if args.quick else 500
WALKERS = 10 if args.quick else 150
COLS, ROWS = (5 if args.quick else 25), (4 if args.quick else 20)
SPACING = 8.0
NVEH_PRIMS = NVEH * 5
NWRITE = NVEH_PRIMS + WALKERS

# wheel order: 0/1 = front (z +0.95), 2/3 = rear; x is left (+). y = axle height, body origin on the ground.
WHEEL_OFFSETS_NP = [[1.4, 0.46, 0.95], [1.4, 0.46, -0.95], [-1.4, 0.46, 0.95], [-1.4, 0.46, -0.95]]

RES = (1280, 720)
CAM_EYE = (0.0, 120.0, 160.0)
CAM_AT = (0.0, 0.0, -20.0)
FOCAL = 18.4
HAP = 20.955  # S1: RTX 4.5 uses horizontalAperture + render aspect; fy = fx (square pixels)

# marker positions per pool (distinct rows so the three markers never overlap in the frame)
MARKERS = {
    "usd": ((-50.0, 20.0, 0.0), (50.0, 20.0, 0.0), "building"),
    "fabric": ((-50.0, 20.0, -30.0), (50.0, 20.0, -30.0), "scaffold"),
    "pi": ((-50.0, 20.0, -60.0), (50.0, 20.0, -60.0), "bridge"),
}
MARKER_SIZE = 8.0

# Start Kit ---------------------------------------------------------------------------------------------------------
from isaacsim import SimulationApp  # noqa: E402

# create_new_stage=False is required headless (S3/S1, Kit 106.5): the default True loops in _wait_for_viewport forever.
# The fast scene delegate (omni.hydra.usdrt_delegate) is the Kit 106.5 renderer path that consumes Fabric; Isaac Sim's
# own isaacsim.exp.full.fabric.kit selects it with omnihydra.useFastSceneDelegate=true. Without it the USD scene
# delegate renders from USD and a Fabric-only write would not be visible.
app = SimulationApp(
    {"headless": True, "width": RES[0], "height": RES[1], "create_new_stage": False,
     "extra_args": ["--/omnihydra/useFastSceneDelegate=true"]}
)
log("SimulationApp up")

import carb.settings  # noqa: E402
import numpy as np  # noqa: E402
import omni.kit.app  # noqa: E402
import omni.usd  # noqa: E402
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade, Vt  # noqa: E402

settings = carb.settings.get_settings()
SETTINGS_SEEN = {}
for key in (
    "/app/useFabricSceneDelegate",
    "/omnihydra/useFastSceneDelegate",
    "/rtx/post/aa/op",
    "/rtx/post/dlss/execMode",
):
    try:
        SETTINGS_SEEN[key] = settings.get(key)
    except Exception as exc:  # noqa: BLE001
        SETTINGS_SEEN[key] = "error: %s" % exc
log("settings", SETTINGS_SEEN)
# S1: AA off + rt_subframes=2 is the only clean+fast capture config; the AA mode does not change labels but TAA smears.
settings.set("/rtx/post/aa/op", 0)
settings.set("/rtx/post/dlss/execMode", 0)

# usdrt / Fabric ----------------------------------------------------------------------------------------------------
UGf = URt = USdf = UUsd = None
usdrt_error = None
try:
    import usdrt  # noqa: F401
    from usdrt import Gf as UGf  # noqa: E402
    from usdrt import Rt as URt  # noqa: E402
    from usdrt import Sdf as USdf  # noqa: E402
    from usdrt import Usd as UUsd  # noqa: E402
except Exception as exc:  # noqa: BLE001
    usdrt_error = "import: %r" % (exc,)
    try:
        em = omni.kit.app.get_app().get_extension_manager()
        for ext in ("usdrt.scenegraph", "omni.fabric.commands", "omni.hydra.usdrt_delegate"):
            try:
                em.set_extension_enabled_immediate(ext, True)
            except Exception as exc2:  # noqa: BLE001
                log("could not enable", ext, repr(exc2))
        import usdrt  # noqa: F401
        from usdrt import Gf as UGf  # noqa: E402
        from usdrt import Rt as URt  # noqa: E402
        from usdrt import Sdf as USdf  # noqa: E402
        from usdrt import Usd as UUsd  # noqa: E402
        usdrt_error = None
    except Exception as exc2:  # noqa: BLE001
        usdrt_error = "import+enable: %r / %r" % (exc, exc2)
FABRIC = usdrt_error is None
log("usdrt", "ok" if FABRIC else usdrt_error)

# Stage -------------------------------------------------------------------------------------------------------------
ctx = omni.usd.get_context()
stage = ctx.get_stage()
if stage is None:
    stage = ctx.new_stage()
stage_id = ctx.get_stage_id()
UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
UsdGeom.SetStageMetersPerUnit(stage, 1.0)
log("stage", stage.GetRootLayer().identifier, "stage_id", stage_id)

UsdGeom.Xform.Define(stage, "/World")

# Semantics: label_semantics.py owns the class table; copy its authoring (the schema is not in usd-core).
SEM_API = "SemanticsAPI:Semantics"


def _ensure_api(prim, api):
    spec = prim.GetStage().GetRootLayer().GetPrimAtPath(prim.GetPath())
    if spec is None:
        return
    op = spec.GetInfo("apiSchemas") if spec.HasInfo("apiSchemas") else Sdf.TokenListOp()
    items = [str(x) for x in list(op.prependedItems) + list(op.explicitItems) + list(op.appendedItems)]
    if api in items:
        return
    op.prependedItems = [str(x) for x in op.prependedItems] + [api]
    spec.SetInfo("apiSchemas", op)


def add_sem(prim, cls):
    _ensure_api(prim, SEM_API)
    for suffix, val in (("semanticType", "class"), ("semanticData", cls)):
        name = "semantic:Semantics:params:" + suffix
        attr = prim.GetAttribute(name)
        if attr is not None and attr.GetTypeName() == Sdf.ValueTypeNames.String and attr.Get() == val:
            continue
        if attr is not None:
            prim.RemoveProperty(name)
        prim.CreateAttribute(name, Sdf.ValueTypeNames.String).Set(val)


def make_material(path, color, roughness=0.8, metallic=0.0, emissive=None):
    """UsdPreviewSurface (S1 rendered and labelled this pattern; OmniPBR failed to resolve its MDL in the base app)."""
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    sh.CreateIdAttr("UsdPreviewSurface")
    sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
    sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
    sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
    if emissive is not None:
        sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emissive))
    mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
    return mat


def bind(prim, mat):
    UsdShade.MaterialBindingAPI.Apply(prim).Bind(mat)


ground_mat = make_material("/World/Looks/Ground", (0.20, 0.20, 0.21), roughness=0.9)
marker_mat = make_material("/World/Looks/Marker", (0.0, 1.0, 0.0), emissive=(0.0, 1.0, 0.0))
body_mat = make_material("/World/Looks/Body", (0.15, 0.25, 0.75), roughness=0.5)
wheel_mat = make_material("/World/Looks/Wheel", (0.03, 0.03, 0.03), roughness=0.8)
walker_mat = make_material("/World/Looks/Walker", (0.9, 0.45, 0.05), roughness=0.7)
spin_probe_mat = make_material("/World/Looks/SpinProbe", (0.0, 1.0, 0.0), roughness=0.5,
                               emissive=(0.0, 1.0, 0.0))

ground = UsdGeom.Cube.Define(stage, "/World/Ground")
ground.GetSizeAttr().Set(1.0)
gxf = UsdGeom.Xformable(ground)
gxf.AddTranslateOp().Set(Gf.Vec3d(0.0, -0.1, 0.0))
gxf.AddScaleOp().Set(Gf.Vec3f(800.0, 0.2, 800.0))
bind(ground.GetPrim(), ground_mat)

sun = UsdLux.DistantLight.Define(stage, "/World/Sun")
sun.GetIntensityAttr().Set(3.0)
sun.GetAngleAttr().Set(1.0)
sun.GetColorAttr().Set(Gf.Vec3f(1.0, 0.95, 0.88))
UsdGeom.Xformable(sun.GetPrim()).AddRotateXYZOp().Set(Gf.Vec3f(-45.0, 0.0, -30.0))

cam = UsdGeom.Camera.Define(stage, "/World/Cam")
cam.GetFocalLengthAttr().Set(FOCAL)
cam.GetClippingRangeAttr().Set(Gf.Vec2f(0.5, 5000.0))
cam.GetFocusDistanceAttr().Set(300.0)
cam.GetFStopAttr().Set(8.0)
CAM_XFORM = cam.AddTransformOp()
CAM_XFORM.Set(Gf.Matrix4d().SetLookAt(Gf.Vec3d(*CAM_EYE), Gf.Vec3d(*CAM_AT), Gf.Vec3d(0, 1, 0)).GetInverse())


# Camera projection (matches S1's measured pinhole: fx = focal * W / horizontalAperture, fy = fx) ---------------
def _cam_basis(eye_arg=None, at_arg=None):
    eye = np.array(CAM_EYE if eye_arg is None else eye_arg, dtype=np.float64)
    at = np.array(CAM_AT if at_arg is None else at_arg, dtype=np.float64)
    f = at - eye
    f /= np.linalg.norm(f)
    up = np.array([0.0, 1.0, 0.0])
    r = np.cross(f, up)
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    return eye, f, r, u


_CAM = _cam_basis()
CAMERA_AT = list(CAM_EYE)  # current eye, for the report

def set_camera(eye, at):
    """Move /World/Cam and the projection basis together (the real-prototype phase uses a close-up)."""
    global _CAM, CAMERA_AT
    eye = np.asarray(eye, dtype=np.float64)
    at = np.asarray(at, dtype=np.float64)
    CAM_XFORM.Set(Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*at), Gf.Vec3d(0, 1, 0)).GetInverse())
    _CAM = _cam_basis(eye, at)
    CAMERA_AT = [float(x) for x in eye]
    cam.GetFocusDistanceAttr().Set(float(np.linalg.norm(at - eye)))
FX = FOCAL * RES[0] / HAP


def project(p):
    eye, f, r, u = _CAM
    d = np.asarray(p, dtype=np.float64) - eye
    z = float(d @ f)
    return (RES[0] / 2.0 + FX * float(d @ r) / z, RES[1] / 2.0 - FX * float(d @ u) / z, z)


# Pools -------------------------------------------------------------------------------------------------------------
U_BODY_OPS, U_WHEEL_OPS, U_WALK_OPS, U_MARKER = [], [], [], None
U_PATHS = []          # body, wheel, walker prim paths in the same order as U_*_OPS
F_PATHS = []          # every written Fabric prim path (bodies, wheels, walkers)
F_BODY_PATHS, F_WHEEL_PATHS, F_WALK_PATHS = [], [], []
PI = {}
REAL_PATHS = []
REAL_VEHICLES = []      # non-instanceable /Sim/Vehicles/V<i>: path, kind, wheel paths, wheel pivots
REAL_I_VEHICLES = []    # instanceable     /SimI/Vehicles/V<i>
REAL_WHEEL_PATHS = []
REAL_WHEEL_ATTRS = {}
REAL_BODY_ATTRS = {}
REAL_I_BODY_ATTRS = {}
REAL_WHEEL_VIEW = None
REAL_PIVOTS = {}
REAL_PROTO_PRIM_COUNT = {}
PRIM_COUNT_AT = {}


def build_usd_pool():
    """Hierarchy: body Xform (written, origin on the ground) + Geo cube child at y=1; 4 wheel cubes as children.
    Wheels get local translate/orient (the old spike wrote world values into local ops and the body transform was
    applied twice)."""
    global U_MARKER
    UsdGeom.Xform.Define(stage, "/World/U")
    UsdGeom.Xform.Define(stage, "/World/U/Bodies")
    UsdGeom.Xform.Define(stage, "/World/U/Walkers")
    for i in range(NVEH):
        bp = "/World/U/Bodies/B%04d" % i
        body = UsdGeom.Xform.Define(stage, bp)
        U_PATHS.append(bp)
        xf = UsdGeom.Xformable(body)
        U_BODY_OPS.append((xf.AddTranslateOp(), xf.AddOrientOp(precision=UsdGeom.XformOp.PrecisionFloat)))
        geo = UsdGeom.Cube.Define(stage, bp + "/Geo")
        geo.GetSizeAttr().Set(2.0)
        UsdGeom.Xformable(geo).AddTranslateOp().Set(Gf.Vec3d(0.0, 1.0, 0.0))
        bind(body.GetPrim(), body_mat)
        add_sem(body.GetPrim(), "car")
        for w in range(4):
            cube = UsdGeom.Cube.Define(stage, bp + "/W%d" % w)
            cube.GetSizeAttr().Set(0.72)
            U_PATHS.append(bp + "/W%d" % w)
            wxf = UsdGeom.Xformable(cube)
            U_WHEEL_OPS.append((wxf.AddTranslateOp(), wxf.AddOrientOp(precision=UsdGeom.XformOp.PrecisionFloat)))
            bind(cube.GetPrim(), wheel_mat)
            add_sem(cube.GetPrim(), "car")
    for j in range(WALKERS):
        cap = UsdGeom.Capsule.Define(stage, "/World/U/Walkers/P%04d" % j)
        cap.GetRadiusAttr().Set(0.3)
        cap.GetHeightAttr().Set(1.6)
        cap.GetAxisAttr().Set(UsdGeom.Tokens.y)
        U_PATHS.append("/World/U/Walkers/P%04d" % j)
        xf = UsdGeom.Xformable(cap)
        U_WALK_OPS.append((xf.AddTranslateOp(), xf.AddOrientOp(precision=UsdGeom.XformOp.PrecisionFloat)))
        bind(cap.GetPrim(), walker_mat)
        add_sem(cap.GetPrim(), "pedestrian")
    m = UsdGeom.Cube.Define(stage, "/World/U/Marker")
    m.GetSizeAttr().Set(MARKER_SIZE)
    bind(m.GetPrim(), marker_mat)
    add_sem(m.GetPrim(), MARKERS["usd"][2])
    xf = UsdGeom.Xformable(m)
    U_MARKER = (xf.AddTranslateOp(), xf.AddOrientOp(precision=UsdGeom.XformOp.PrecisionFloat))
    log("built /World/U:", len(U_BODY_OPS), "bodies,", len(U_WHEEL_OPS), "wheels,", len(U_WALK_OPS), "walkers")


def build_fabric_pool():
    """Flat prims (no parent transform): Fabric world-attribute writes do not propagate to children, so the geometry
    that moves must be the written prim. A body proxy cube is centred at the prim origin (world y=1)."""
    UsdGeom.Xform.Define(stage, "/World/F")
    for grp in ("Bodies", "Wheels", "Walkers"):
        UsdGeom.Xform.Define(stage, "/World/F/" + grp)
    for i in range(NVEH):
        p = "/World/F/Bodies/B%04d" % i
        c = UsdGeom.Cube.Define(stage, p)
        c.GetSizeAttr().Set(2.0)
        bind(c.GetPrim(), body_mat)
        add_sem(c.GetPrim(), "car")
        F_BODY_PATHS.append(p)
    for i in range(NVEH):
        for w in range(4):
            p = "/World/F/Wheels/W%04d_%d" % (i, w)
            c = UsdGeom.Cube.Define(stage, p)
            c.GetSizeAttr().Set(0.72)
            bind(c.GetPrim(), wheel_mat)
            add_sem(c.GetPrim(), "car")
            F_WHEEL_PATHS.append(p)
    for j in range(WALKERS):
        p = "/World/F/Walkers/P%04d" % j
        cap = UsdGeom.Capsule.Define(stage, p)
        cap.GetRadiusAttr().Set(0.3)
        cap.GetHeightAttr().Set(1.6)
        cap.GetAxisAttr().Set(UsdGeom.Tokens.y)
        bind(cap.GetPrim(), walker_mat)
        add_sem(cap.GetPrim(), "pedestrian")
        F_WALK_PATHS.append(p)
    m = UsdGeom.Cube.Define(stage, "/World/F/Marker")
    m.GetSizeAttr().Set(MARKER_SIZE)
    bind(m.GetPrim(), marker_mat)
    add_sem(m.GetPrim(), MARKERS["fabric"][2])
    F_PATHS[:] = F_BODY_PATHS + F_WHEEL_PATHS + F_WALK_PATHS
    log("built /World/F:", len(F_BODY_PATHS), "bodies,", len(F_WHEEL_PATHS), "wheels,", len(F_WALK_PATHS), "walkers")


def build_pi_pool():
    """PointInstancer pool. Bodies + walkers + 4 wheel instancers of NVEH each. Prototypes are `def` (S2: `class`
    prototypes are not drawn at all) and invisible so they are not drawn outside the instances."""
    UsdGeom.Xform.Define(stage, "/World/P")
    UsdGeom.Xform.Define(stage, "/World/P/Protos")

    # Prototypes must be Xform roots with the geometry as a child: a Cube/Capsule prim used directly as a prototype
    # did not draw in the first run (marker invisible), and a prototype with visibility=invisible was not drawn under
    # OmniHydra either. The project's own tree export uses visible `def` Xform prototypes outside the instancer.
    proto_body = UsdGeom.Xform.Define(stage, "/World/P/Protos/Body")
    cube = UsdGeom.Cube.Define(stage, "/World/P/Protos/Body/Cube")
    cube.GetSizeAttr().Set(2.0)
    UsdGeom.Xformable(cube).AddTranslateOp().Set(Gf.Vec3d(0.0, 1.0, 0.0))
    bind(cube.GetPrim(), body_mat)
    add_sem(proto_body.GetPrim(), "car")

    proto_wheel = UsdGeom.Xform.Define(stage, "/World/P/Protos/Wheel")
    wcube = UsdGeom.Cube.Define(stage, "/World/P/Protos/Wheel/Cube")
    wcube.GetSizeAttr().Set(0.72)
    bind(wcube.GetPrim(), wheel_mat)
    add_sem(proto_wheel.GetPrim(), "car")

    proto_walk = UsdGeom.Xform.Define(stage, "/World/P/Protos/Walker")
    wcap = UsdGeom.Capsule.Define(stage, "/World/P/Protos/Walker/Capsule")
    wcap.GetRadiusAttr().Set(0.3)
    wcap.GetHeightAttr().Set(1.6)
    wcap.GetAxisAttr().Set(UsdGeom.Tokens.y)
    bind(wcap.GetPrim(), walker_mat)
    add_sem(proto_walk.GetPrim(), "pedestrian")

    proto_marker = UsdGeom.Xform.Define(stage, "/World/P/Protos/Marker")
    mcube = UsdGeom.Cube.Define(stage, "/World/P/Protos/Marker/Cube")
    mcube.GetSizeAttr().Set(MARKER_SIZE)
    bind(mcube.GetPrim(), marker_mat)
    add_sem(proto_marker.GetPrim(), MARKERS["pi"][2])

    def make(name, proto, n, semantic):
        pi = UsdGeom.PointInstancer.Define(stage, "/World/P/" + name)
        pi.GetPrototypesRel().AddTarget(proto.GetPath())
        pi.GetProtoIndicesAttr().Set([0] * n)
        add_sem(pi.GetPrim(), semantic)
        return pi

    PI["bodies"] = make("Bodies", proto_body.GetPrim(), NVEH, "car")
    PI["wheels"] = [make("Wheels%d" % k, proto_wheel.GetPrim(), NVEH, "car") for k in range(4)]
    PI["walkers"] = make("Walkers", proto_walk.GetPrim(), WALKERS, "pedestrian")
    PI["marker"] = make("Marker", proto_marker.GetPrim(), 1, MARKERS["pi"][2])
    log("built /World/P: 1 body, 4 wheel, 1 walker, 1 marker instancer; instances",
        NVEH + 4 * NVEH + WALKERS + 1)


WHEEL_NAMES = ("W_FL", "W_FR", "W_RL", "W_RR")

def load_kind_pivots(kind):
    """Read the four wheel Xform pivots (body frame, ATRK +Z forward) and the prototype prim count."""
    if kind in REAL_PIVOTS:
        return REAL_PIVOTS[kind]
    path = ROOT / "out" / "usd" / "vehicles" / ("%s.usda" % kind)
    if not path.exists():
        raise RuntimeError("vehicle prototype missing: %s" % path)
    ps = Usd.Stage.Open(str(path), Usd.Stage.LoadNone)
    root = ps.GetDefaultPrim()
    wheels = ps.GetPrimAtPath(root.GetPath().AppendChild("Wheels"))
    pivots = []
    for name in WHEEL_NAMES:
        prim = wheels.GetChild(name)
        if not prim:
            raise RuntimeError("%s has no /Vehicle/Wheels/%s" % (path, name))
        attr = prim.GetAttribute("xformOp:translate")
        t = attr.Get() if attr and attr.HasAuthoredValue() else Gf.Vec3d(0, 0, 0)
        pivots.append((name, np.array([float(t[0]), float(t[1]), float(t[2])], dtype=np.float64)))
    REAL_PIVOTS[kind] = pivots
    REAL_PROTO_PRIM_COUNT[kind] = sum(1 for _ in ps.Traverse())
    log("real prototype", kind, "pivots", [name + ":" + np.array2string(p, precision=3) for name, p in pivots],
        "prims", REAL_PROTO_PRIM_COUNT[kind])
    return pivots

def build_real_pool():
    """Real prototypes under /Sim (non-instanceable) and /SimI (instanceable), ground-origin ATRK frame."""
    kinds = [k.strip() for k in args.real_kinds.split(",") if k.strip()]
    if not kinds:
        return
    for kind in kinds:
        try:
            load_kind_pivots(kind)
        except Exception as exc:  # noqa: BLE001
            log("real prototype unusable, dropping kind", kind, repr(exc))
    kinds = [k for k in kinds if k in REAL_PIVOTS]
    if not kinds:
        return
    UsdGeom.Xform.Define(stage, "/Sim")
    UsdGeom.Xform.Define(stage, "/Sim/Vehicles")
    for i in range(args.real_count):
        kind = kinds[i % len(kinds)]
        p = "/Sim/Vehicles/V%03d" % i
        x = UsdGeom.Xform.Define(stage, p)
        x.GetPrim().GetReferences().AddReference(str(ROOT / "out" / "usd" / "vehicles" / ("%s.usda" % kind)))
        x.GetPrim().SetInstanceable(False)
        wheels = [(p + "/Wheels/" + name, piv) for name, piv in REAL_PIVOTS[kind]]
        REAL_VEHICLES.append({"path": p, "kind": kind, "wheels": wheels})
        REAL_PATHS.append(p)
        REAL_WHEEL_PATHS.extend([w for w, _ in wheels])
        if i == 0:
            # Emissive marker riding the front-left wheel Xform: if the wheel _localMatrix is honoured by the
            # render delegate, a spin/steer moves this marker; if it is ignored, the marker never moves.
            probe = UsdGeom.Cube.Define(stage, p + "/Wheels/W_FL/SpinProbe")
            probe.GetSizeAttr().Set(0.22)
            UsdGeom.Xformable(probe).AddTranslateOp().Set(Gf.Vec3d(0.0, 0.34, 0.30))
            bind(probe.GetPrim(), spin_probe_mat)
    UsdGeom.Imageable(stage.GetPrimAtPath("/Sim")).MakeInvisible()
    log("built /Sim:", len(REAL_VEHICLES), "non-instanceable refs,", len(REAL_WHEEL_PATHS), "wheel prims, kinds",
        sorted({v["kind"] for v in REAL_VEHICLES}))

    if args.real_layout in ("instanceable", "both"):
        UsdGeom.Xform.Define(stage, "/SimI")
        UsdGeom.Xform.Define(stage, "/SimI/Vehicles")
        for i in range(args.real_count):
            kind = kinds[i % len(kinds)]
            p = "/SimI/Vehicles/V%03d" % i
            x = UsdGeom.Xform.Define(stage, p)
            x.GetPrim().GetReferences().AddReference(str(ROOT / "out" / "usd" / "vehicles" / ("%s.usda" % kind)))
            x.GetPrim().SetInstanceable(True)
            REAL_I_VEHICLES.append({"path": p, "kind": kind})
        UsdGeom.Imageable(stage.GetPrimAtPath("/SimI")).MakeInvisible()
        log("built /SimI:", len(REAL_I_VEHICLES), "instanceable refs, kinds",
            sorted({v["kind"] for v in REAL_I_VEHICLES}))


log("building stage")
build_usd_pool()
build_fabric_pool()
build_pi_pool()
build_real_pool()


def prim_count():
    return sum(1 for _ in stage.Traverse())


PRIM_COUNT_AT["built"] = prim_count()
log("stage prims", PRIM_COUNT_AT["built"])

# Initial poses -----------------------------------------------------------------------------------------------------
def quat_mul(a, b):
    aw, ax, ay, az = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    bw, bx, by, bz = b[..., 0], b[..., 1], b[..., 2], b[..., 3]
    return np.stack(
        [
            aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
        ],
        axis=-1,
    )


def quat_axis(angle, axis):
    a = np.asarray(angle, dtype=np.float64)
    v = np.zeros(a.shape + (4,), dtype=np.float64)
    v[..., 0] = np.cos(a * 0.5)
    v[..., 1 + axis] = np.sin(a * 0.5)
    return v


def make_poses(t):
    """Canonical world poses (ground frame) for one tick. World y of the body origin is 0 (the vehicle frame is on the
    ground); the wheel origin is at the axle (0.46 m); walkers are capsules centred at 0.8 m."""
    i = np.arange(NVEH, dtype=np.float64)
    col, row = i % COLS, i // COLS
    bx = (col - (COLS - 1) / 2.0) * SPACING
    bz = (row - (ROWS - 1) / 2.0) * SPACING
    yaw = 0.25 * np.sin(0.05 * t + 0.4 * i)
    px = bx + 2.0 * np.sin(0.03 * t + 0.2 * i)
    pz = bz + 1.0 * np.cos(0.04 * t + 0.3 * i)
    body_ground = np.stack([px, np.zeros(NVEH), pz], axis=1)
    body_q = quat_axis(yaw, 1).astype(np.float32)

    off = np.asarray(WHEEL_OFFSETS_NP, dtype=np.float64)
    c, s = np.cos(yaw)[:, None], np.sin(yaw)[:, None]
    ox, oy, oz = off[None, :, 0], off[None, :, 1], off[None, :, 2]
    wx = px[:, None] + c * ox + s * oz
    wz = pz[:, None] - s * ox + c * oz
    wheel_pos = np.stack([wx, np.broadcast_to(oy, (NVEH, 4)), wz], axis=-1).reshape(NVEH * 4, 3)

    wheel_k = np.arange(4)[None, :]
    spin = (0.8 * t + i[:, None] * 0.37 + wheel_k * 0.5).reshape(NVEH * 4)
    steer = np.where(wheel_k < 2, (0.4 * np.sin(0.07 * t + 0.3 * i))[:, None], 0.0).reshape(NVEH * 4)
    q_local = quat_mul(quat_axis(steer, 1), quat_axis(spin, 0))          # steer (Y) then spin (X), local
    q_wheel = quat_mul(np.repeat(body_q, 4, axis=0), q_local).astype(np.float32)
    q_local = q_local.astype(np.float32)

    j = np.arange(WALKERS, dtype=np.float64)
    walk_pos = np.stack(
        [((j % 15) - 7) * 16.0, np.full(WALKERS, 0.8), -110.0 - (j // 15) * 6.0], axis=1
    )
    walk_q = quat_axis(0.3 * np.sin(0.1 * t + 0.5 * j), 1).astype(np.float32)

    body_prim = body_ground + np.array([0.0, 1.0, 0.0])   # centre of the flat body cube proxy
    return {
        "body_ground": body_ground,
        "body_prim": body_prim,
        "body_q": body_q,
        "wheel_pos": wheel_pos,
        "wheel_q": q_wheel,
        "wheel_local": np.tile(off, (NVEH, 1)),
        "wheel_q_local": q_local,
        "walk_pos": walk_pos,
        "walk_q": walk_q,
    }


def summarize(times):
    if not times:
        return None
    a = np.asarray(times, dtype=np.float64)
    return {
        "n": len(times),
        "p50": float(np.percentile(a, 50)),
        "p95": float(np.percentile(a, 95)),
        "mean": float(a.mean()),
        "min": float(a.min()),
        "max": float(a.max()),
    }


# USD write path ----------------------------------------------------------------------------------------------------
def write_usd_marker(op, target):
    t_op, o_op = op
    with Sdf.ChangeBlock():
        t_op.Set(Gf.Vec3d(float(target[0]), float(target[1]), float(target[2])))
        o_op.Set(Gf.Quatf(1.0, 0.0, 0.0, 0.0))


def write_usd(pose):
    bp = pose["body_ground"].tolist()
    bq = pose["body_q"].tolist()
    wp = pose["wheel_local"].tolist()
    wq = pose["wheel_q_local"].tolist()
    pp = pose["walk_pos"].tolist()
    pq = pose["walk_q"].tolist()
    with Sdf.ChangeBlock():
        for (t_op, o_op), p, q in zip(U_BODY_OPS, bp, bq):
            t_op.Set(Gf.Vec3d(p[0], p[1], p[2]))
            o_op.Set(Gf.Quatf(q[0], q[1], q[2], q[3]))
        for (t_op, o_op), p, q in zip(U_WHEEL_OPS, wp, wq):
            t_op.Set(Gf.Vec3d(p[0], p[1], p[2]))
            o_op.Set(Gf.Quatf(q[0], q[1], q[2], q[3]))
        for (t_op, o_op), p, q in zip(U_WALK_OPS, pp, pq):
            t_op.Set(Gf.Vec3d(p[0], p[1], p[2]))
            o_op.Set(Gf.Quatf(q[0], q[1], q[2], q[3]))


# Fabric local-matrix path (OmniHydra _localMatrix: takes precedence over the USD local transform, participates in the
# transform hierarchy, one Matrix4d Set per prim; unlike _world* it moves descendants of a written root) ------------
U_LOCAL_ATTRS = {}
U_LOCAL_MARKER = None


def _rot_rows(q):
    """(N,4) wxyz -> (N,4,4) row-vector rotation matrices (the transpose of the column-vector convention)."""
    q = np.asarray(q, dtype=np.float64)
    w, x, y, z = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    m = np.zeros(q.shape[:-1] + (4, 4), dtype=np.float64)
    m[..., 0, 0] = 1 - 2 * (y * y + z * z)
    m[..., 0, 1] = 2 * (x * y + w * z)
    m[..., 0, 2] = 2 * (x * z - w * y)
    m[..., 1, 0] = 2 * (x * y - w * z)
    m[..., 1, 1] = 1 - 2 * (x * x + z * z)
    m[..., 1, 2] = 2 * (y * z + w * x)
    m[..., 2, 0] = 2 * (x * z + w * y)
    m[..., 2, 1] = 2 * (y * z - w * x)
    m[..., 2, 2] = 1 - 2 * (x * x + y * y)
    m[..., 3, 3] = 1.0
    return m


def _trans_rows(pos):
    pos = np.asarray(pos, dtype=np.float64)
    m = np.zeros(pos.shape[:-1] + (4, 4), dtype=np.float64)
    m[..., 0, 0] = m[..., 1, 1] = m[..., 2, 2] = m[..., 3, 3] = 1.0
    m[..., 3, :3] = pos
    return m


def prepare_localmatrix():
    global U_LOCAL_MARKER
    ustage = UUsd.Stage.Attach(ctx.get_stage_id())
    for p in U_PATHS + ["/World/U/Marker"]:
        prim = ustage.GetPrimAtPath(USdf.Path(p))
        if not prim.IsValid():
            raise RuntimeError("localMatrix prim invalid: %s" % p)
        xf = URt.Xformable(prim)
        attr = xf.CreateLocalMatrixAttr()  # OmniHydra _localMatrix: local-to-parent, participates in the hierarchy
        if p.endswith("/Marker"):
            U_LOCAL_MARKER = attr
        else:
            U_LOCAL_ATTRS[p] = attr
    log("localMatrix attrs prepared on", len(U_LOCAL_ATTRS), "prims")


def write_localmatrix(pose):
    bm = (_rot_rows(pose["body_q"]) @ _trans_rows(pose["body_ground"])).tolist()
    wm = (_rot_rows(pose["wheel_q_local"]) @ _trans_rows(pose["wheel_local"])).tolist()
    pm = (_rot_rows(pose["walk_q"]) @ _trans_rows(pose["walk_pos"])).tolist()
    for p, m in zip(U_PATHS, bm + wm + pm):
        U_LOCAL_ATTRS[p].Set(UGf.Matrix4d(*[x for row in m for x in row]))


def write_localmatrix_marker(target):
    m = _trans_rows(np.asarray([target], dtype=np.float64))[0]
    U_LOCAL_MARKER.Set(UGf.Matrix4d(*[float(x) for x in m.reshape(-1)]))


# Fabric write path -------------------------------------------------------------------------------------------------
F_ATTRS = {}  # path -> (pos attr, quat attr)
F_MARKER_ATTRS = None
LATE_PRIM_SEEN = None
FABRIC_SETUP_S = None


def prepare_fabric(paths):
    ustage = UUsd.Stage.Attach(ctx.get_stage_id())
    missing = 0
    for attempt in range(40):
        missing = 0
        for p in paths:
            if not ustage.GetPrimAtPath(USdf.Path(p)).IsValid():
                missing += 1
                break
        if missing == 0:
            break
        log("fabric prims not ready, attempt", attempt, "missing at least", missing)
        app.update()
        time.sleep(0.25)
    if missing:
        raise RuntimeError("fabric stage did not see the USD prims")
    for p in paths:
        prim = ustage.GetPrimAtPath(USdf.Path(p))
        xf = URt.Xformable(prim)
        xf.CreateWorldPositionAttr(UGf.Vec3d(0.0, 0.0, 0.0))
        xf.CreateWorldOrientationAttr(UGf.Quatf(1.0, 0.0, 0.0, 0.0))
        F_ATTRS[p] = (prim.GetAttribute("_worldPosition"), prim.GetAttribute("_worldOrientation"))
    return ustage



def quat_components(q):
    """Gf.Quatf/Quath are not reliably subscriptable; read real + imaginary. Returns (w,x,y,z) or None."""
    try:
        r = float(q.GetReal())
        im = q.GetImaginary()
        return np.array([r, float(im[0]), float(im[1]), float(im[2])], dtype=np.float64)
    except Exception:  # noqa: BLE001
        try:
            return np.array([float(q[i]) for i in range(4)], dtype=np.float64)
        except Exception:  # noqa: BLE001
            return None


def set_fabric(attrs, pos, quat):
    pa, qa = attrs
    pa.Set(UGf.Vec3d(float(pos[0]), float(pos[1]), float(pos[2])))
    qa.Set(UGf.Quatf(float(quat[0]), float(quat[1]), float(quat[2]), float(quat[3])))


def write_fabric(pose):
    bp = pose["body_prim"].tolist()
    bq = pose["body_q"].tolist()
    wp = pose["wheel_pos"].tolist()
    wq = pose["wheel_q"].tolist()
    pp = pose["walk_pos"].tolist()
    pq = pose["walk_q"].tolist()
    for p, pos, q in zip(F_BODY_PATHS, bp, bq):
        set_fabric(F_ATTRS[p], pos, q)
    for p, pos, q in zip(F_WHEEL_PATHS, wp, wq):
        set_fabric(F_ATTRS[p], pos, q)
    for p, pos, q in zip(F_WALK_PATHS, pp, pq):
        set_fabric(F_ATTRS[p], pos, q)


def write_fabric_bodies_walkers(pose):
    bp = pose["body_prim"].tolist()
    bq = pose["body_q"].tolist()
    pp = pose["walk_pos"].tolist()
    pq = pose["walk_q"].tolist()
    for p, pos, q in zip(F_BODY_PATHS, bp, bq):
        set_fabric(F_ATTRS[p], pos, q)
    for p, pos, q in zip(F_WALK_PATHS, pp, pq):
        set_fabric(F_ATTRS[p], pos, q)


# PointInstancer write path ----------------------------------------------------------------------------------------
FROMNUMPY = False
try:
    Vt.Vec3fArray.FromNumpy(np.zeros((1, 3), dtype=np.float32))
    Vt.QuathArray.FromNumpy(np.zeros((1, 4), dtype=np.float16))
    FROMNUMPY = True
except Exception:  # noqa: BLE001
    FROMNUMPY = False
log("Vt.*.FromNumpy available:", FROMNUMPY)


def arr_vec3f(a):
    a = np.ascontiguousarray(np.asarray(a, dtype=np.float32).reshape(-1, 3))
    if FROMNUMPY:
        return Vt.Vec3fArray.FromNumpy(a)
    return Vt.Vec3fArray([Gf.Vec3f(*row) for row in a.tolist()])


def arr_quatf(a):
    # UsdGeomPointInstancer.orientations is quath[] (half precision), not quatf[] (measured: Tf.ErrorException
    # "expected VtArray<GfQuath>, got VtArray<GfQuatf>"). Vt.QuathArray.FromNumpy expects the columns in
    # (x, y, z, w) order, not the USD quaternion (w, x, y, z); without the reorder every orientation is wrong
    # (measured: readback quat dot 0.0 and an instance that did not draw).
    a = np.asarray(a, dtype=np.float32).reshape(-1, 4)
    if FROMNUMPY:
        xyzw = np.ascontiguousarray(a[:, [1, 2, 3, 0]].astype(np.float16))
        return Vt.QuathArray.FromNumpy(xyzw)
    return Vt.QuathArray([Gf.Quath(row[0], row[1], row[2], row[3]) for row in a.tolist()])


def set_pi(pi, pos, quat):
    pi.GetPositionsAttr().Set(arr_vec3f(pos))
    pi.GetOrientationsAttr().Set(arr_quatf(quat))


def wheels_per_instancer(pose):
    p = pose["wheel_pos"].reshape(NVEH, 4, 3)
    q = pose["wheel_q"].reshape(NVEH, 4, 4)
    return [(p[:, k, :], q[:, k, :]) for k in range(4)]


def write_pi(pose):
    with Sdf.ChangeBlock():
        set_pi(PI["bodies"], pose["body_ground"], pose["body_q"])
        for k, (pos, quat) in enumerate(wheels_per_instancer(pose)):
            set_pi(PI["wheels"][k], pos, quat)
        set_pi(PI["walkers"], pose["walk_pos"], pose["walk_q"])


def write_pi_wheels(pose):
    with Sdf.ChangeBlock():
        for k, (pos, quat) in enumerate(wheels_per_instancer(pose)):
            set_pi(PI["wheels"][k], pos, quat)


def write_pi_marker(target):
    with Sdf.ChangeBlock():
        set_pi(PI["marker"], np.asarray([target], dtype=np.float32), np.asarray([[1.0, 0.0, 0.0, 0.0]]))


# XFormPrim views ---------------------------------------------------------------------------------------------------
VIEWS = {}
XFormPrim = None
try:
    em = omni.kit.app.get_app().get_extension_manager()
    for ext in ("isaacsim.core.simulation_manager", "isaacsim.core.prims"):
        try:
            if not em.is_extension_enabled(ext):
                em.set_extension_enabled_immediate(ext, True)
        except Exception as exc:  # noqa: BLE001
            log("could not enable", ext, repr(exc))
    from isaacsim.core.prims import XFormPrim  # noqa: E402
except Exception as exc:  # noqa: BLE001
    XFormPrim = None
    log("XFormPrim import failed", repr(exc))


def ensure_views():
    if VIEWS:
        return VIEWS
    if XFormPrim is None:
        raise RuntimeError("isaacsim.core.prims.XFormPrim unavailable")
    t = time.time()
    VIEWS["bodies"] = XFormPrim(F_BODY_PATHS, name="s3bodies", reset_xform_properties=False, usd=False)
    VIEWS["wheels"] = XFormPrim(F_WHEEL_PATHS, name="s3wheels", reset_xform_properties=False, usd=False)
    VIEWS["walkers"] = XFormPrim(F_WALK_PATHS, name="s3walkers", reset_xform_properties=False, usd=False)
    VIEWS["marker"] = XFormPrim(["/World/F/Marker"], name="s3marker", reset_xform_properties=False, usd=False)
    VIEWS["setup_s"] = time.time() - t
    log("XFormPrim views ready in %.1f s" % VIEWS["setup_s"])
    return VIEWS


def write_views(pose):
    v = VIEWS
    v["bodies"].set_world_poses(positions=pose["body_prim"].astype(np.float32),
                                orientations=pose["body_q"], usd=False)
    v["wheels"].set_world_poses(positions=pose["wheel_pos"].astype(np.float32),
                                orientations=pose["wheel_q"], usd=False)
    v["walkers"].set_world_poses(positions=pose["walk_pos"].astype(np.float32),
                                 orientations=pose["walk_q"], usd=False)


def write_views_combo(pose):
    v = VIEWS
    v["bodies"].set_world_poses(positions=pose["body_prim"].astype(np.float32),
                                orientations=pose["body_q"], usd=False)
    v["walkers"].set_world_poses(positions=pose["walk_pos"].astype(np.float32),
                                 orientations=pose["walk_q"], usd=False)
    write_pi_wheels(pose)


def write_combo_fabric(pose):
    write_fabric_bodies_walkers(pose)
    write_pi_wheels(pose)


# Fabric preparation (usdrt attach only sees prims that exist at attach time; also must run before the render product
# so the world-attribute prims are in the first render index) ------------------------------------------------------
if FABRIC:
    try:
        for _ in range(3):
            app.update()
        t = time.time()
        prepare_fabric(F_PATHS)
        ustage = UUsd.Stage.Attach(ctx.get_stage_id())
        mp = ustage.GetPrimAtPath(USdf.Path("/World/F/Marker"))
        mx = URt.Xformable(mp)
        mx.CreateWorldPositionAttr(UGf.Vec3d(*MARKERS["fabric"][0]))
        mx.CreateWorldOrientationAttr(UGf.Quatf(1.0, 0.0, 0.0, 0.0))
        F_MARKER_ATTRS = (mp.GetAttribute("_worldPosition"), mp.GetAttribute("_worldOrientation"))
        write_fabric(make_poses(0))
        # pitfall probe: does a prim created AFTER Usd.Stage.Attach reach the attached Fabric stage?
        late = UsdGeom.Cube.Define(stage, "/World/F/LatePrim")
        late.GetSizeAttr().Set(0.5)
        for _ in range(3):
            app.update()
        LATE_PRIM_SEEN = bool(UUsd.Stage.Attach(ctx.get_stage_id()).GetPrimAtPath(
            USdf.Path("/World/F/LatePrim")).IsValid())
        FABRIC_SETUP_S = time.time() - t
        log("fabric attrs prepared on", len(F_ATTRS), "prims in %.1f s; late prim seen:" %
            FABRIC_SETUP_S, LATE_PRIM_SEEN)
    except Exception as exc:  # noqa: BLE001
        FABRIC = False
        usdrt_error = repr(exc)
        log("fabric preparation FAILED", repr(exc))

# Real prototype warm-up is done inside the real phase: the reference materials compile on their first rendered
# frame (~7 min on a cold PSO cache on this box), and showing them during the synthetic benchmarks would only add
# render cost to the leak/tick series.

# Annotators / stepping ---------------------------------------------------------------------------------------------
RENDER = not args.no_render
rgb_annot = sem_annot = depth_annot = None
STEP_KW = {"pause_timeline": True, "delta_time": 0.0}

if RENDER:
    for _ in range(20):
        app.update()
    # initial state must be authored before the render product exists: the PointInstancer adapter drops an instancer
    # that has no positions attribute when the render index is first populated (measured: old run's warning).
    initial = make_poses(0)
    write_usd(initial)
    for k in range(4):
        set_pi(PI["wheels"][k], *wheels_per_instancer(initial)[k])
    set_pi(PI["bodies"], initial["body_ground"], initial["body_q"])
    set_pi(PI["walkers"], initial["walk_pos"], initial["walk_q"])
    set_pi(PI["marker"], np.asarray([MARKERS["pi"][0]], dtype=np.float32),
           np.asarray([[1.0, 0.0, 0.0, 0.0]]))
    write_usd_marker(U_MARKER, MARKERS["usd"][0])
    import omni.replicator.core as rep  # noqa: E402

    rep.orchestrator.set_capture_on_play(False)
    rp = rep.create.render_product("/World/Cam", RES)
    rgb_annot = rep.AnnotatorRegistry.get_annotator("rgb")
    rgb_annot.attach(rp)
    sem_annot = rep.AnnotatorRegistry.get_annotator(
        "semantic_segmentation", init_params={"colorize": False, "semanticTypes": ["class"]}
    )
    sem_annot.attach(rp)
    depth_annot = rep.AnnotatorRegistry.get_annotator("distance_to_image_plane")
    depth_annot.attach(rp)
    log("render product + rgb/semantic/depth annotators created")
else:
    for _ in range(5):
        app.update()
    log("--no-render: no render product")


def step0():
    if RENDER:
        rep.orchestrator.step(rt_subframes=0, **STEP_KW)


def step_frame():
    if RENDER:
        rep.orchestrator.step(rt_subframes=2, **STEP_KW)


def rgb_data():
    d = rgb_annot.get_data()
    return np.asarray(d.get("data") if isinstance(d, dict) else d)


def sem_data():
    d = sem_annot.get_data()
    return d


def depth_data():
    d = depth_annot.get_data()
    return np.asarray(d.get("data") if isinstance(d, dict) else d)


def sync(n=2):
    for _ in range(n):
        step0()


first_rgb = None
if RENDER:
    for k in range(120):
        step_frame()
        d = rgb_data()
        if d is not None and d.shape[:2] == (RES[1], RES[0]) and d.max() > 0:
            first_rgb = d
            log("render warm after", k + 1, "steps, shape", d.shape, "dtype", d.dtype)
            break
        if k % 10 == 0:
            log("warm step", k, "shape", None if d is None else d.shape)
    if first_rgb is None:
        log("WARNING render never produced non-empty data")
    else:
        try:
            from PIL import Image

            Image.fromarray(np.ascontiguousarray(first_rgb[..., :3])).save(str(OUT / "scene_first_frame.png"))
        except Exception as exc:  # noqa: BLE001
            log("png save failed", repr(exc))

# Crash-isolation probe: one case per process, because a SIGSEGV kills Kit with no Python traceback.
# Run with --probe <case> [--probe-render]; the log and s3_probe_<case>.json record the last completed step.
if args.probe:
    case = args.probe
    probe = {"case": case, "render": RENDER, "ticks_requested": args.probe_ticks,
             "quick": bool(args.quick), "vehicles": NVEH, "walkers": WALKERS, "steps": [], "crash": True}
    probe_path = OUT / ("s3_probe_%s%s.json" % (case, "_render" if RENDER else ""))
    probe["started"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    ensure_views()
    init = make_poses(0)
    write_usd(init)
    write_pi(init)
    probe["views_setup_s"] = VIEWS.get("setup_s")
    probe["fabric"] = bool(FABRIC)

    def upd():
        if RENDER:
            step_frame()
        else:
            app.update()

    def mark(label):
        probe["last"] = label
        probe["steps"].append([len(probe["steps"]), label, round(time.time() - T0, 3)])
        log("PROBE", case, label)
        with open(probe_path, "w") as f:
            json.dump(probe, f, indent=1)

    def combo(k):
        write_views(make_poses(k))
        write_pi_wheels(make_poses(k))

    def combo_pi_first(k):
        write_pi_wheels(make_poses(k))
        write_views(make_poses(k))

    log("PROBE start", case, "render", RENDER, "ticks", args.probe_ticks)
    try:
        if case == "view_only":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_views(make_poses(k))
                mark("tick %d after" % k)
        elif case == "pi_only":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_pi_wheels(make_poses(k))
                mark("tick %d after" % k)
        elif case == "view_only_update":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_views(make_poses(k))
                mark("tick %d after views" % k)
                upd()
                mark("tick %d after update" % k)
        elif case == "pi_only_update":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_pi_wheels(make_poses(k))
                mark("tick %d after pi" % k)
                upd()
                mark("tick %d after update" % k)
        elif case == "localmatrix_update":
            prepare_localmatrix()
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_localmatrix(make_poses(k))
                mark("tick %d after localmatrix" % k)
                upd()
                mark("tick %d after update" % k)
        elif case == "view_sync_update":
            import warp as wp
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_views(make_poses(k))
                mark("tick %d after views" % k)
                wp.synchronize()
                mark("tick %d after warp sync" % k)
                upd()
                mark("tick %d after update" % k)
        elif case == "view_pi_sync_update":
            import warp as wp
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_views(make_poses(k))
                wp.synchronize()
                mark("tick %d after views+sync" % k)
                write_pi_wheels(make_poses(k))
                wp.synchronize()
                mark("tick %d after pi+sync" % k)
                upd()
                mark("tick %d after update" % k)
        elif case == "pi_view_sync_update":
            import warp as wp
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_pi_wheels(make_poses(k))
                wp.synchronize()
                mark("tick %d after pi+sync" % k)
                write_views(make_poses(k))
                wp.synchronize()
                mark("tick %d after views+sync" % k)
                upd()
                mark("tick %d after update" % k)
        elif case == "localmatrix_warp_update":
            prepare_localmatrix()
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_localmatrix(make_poses(k))
                mark("tick %d after localmatrix" % k)
                write_views(make_poses(k))
                mark("tick %d after warp" % k)
                upd()
                mark("tick %d after update" % k)
        elif case == "view_usd_scalar_update":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_views(make_poses(k))
                mark("tick %d after warp" % k)
                q = Gf.Quatf(1.0, 0.0, 0.0, 0.0)
                for t_op, o_op in U_WHEEL_OPS[:80]:
                    o_op.Set(q)
                mark("tick %d after usd scalar" % k)
                upd()
                mark("tick %d after update" % k)
        elif case == "view_pi_noupdate":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                combo(k)
                mark("tick %d after" % k)
        elif case == "pi_view_noupdate":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                combo_pi_first(k)
                mark("tick %d after" % k)
        elif case == "view_pi_update":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_views(make_poses(k))
                mark("tick %d after views" % k)
                upd()
                mark("tick %d after views update" % k)
                write_pi_wheels(make_poses(k))
                mark("tick %d after pi" % k)
                upd()
                mark("tick %d after pi update" % k)
        elif case == "pi_update_view":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                write_pi_wheels(make_poses(k))
                mark("tick %d after pi" % k)
                upd()
                mark("tick %d after pi update" % k)
                write_views(make_poses(k))
                mark("tick %d after views" % k)
                upd()
                mark("tick %d after views update" % k)
        elif case == "view_pi_update_after":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                combo(k)
                mark("tick %d after writes" % k)
                upd()
                mark("tick %d after update" % k)
        elif case == "view_pi_once":
            mark("single combo before")
            combo(0)
            mark("single combo after")
            for k in range(3):
                upd()
                mark("update %d" % k)
        elif case == "view_pi_render":
            for k in range(args.probe_ticks):
                mark("tick %d before" % k)
                combo(k)
                mark("tick %d after writes" % k)
                upd()
                mark("tick %d after render step" % k)
        elif case == "fabric_pi_then_view_pi":
            for k in range(args.probe_ticks):
                mark("fabric tick %d before" % k)
                write_combo_fabric(make_poses(k))
                upd()
                mark("fabric tick %d after" % k)
            mark("fabric done, switching to view+pi")
            for k in range(args.probe_ticks):
                mark("combo tick %d before" % k)
                combo(k)
                upd()
                mark("combo tick %d after" % k)
        elif case == "sequence_view_pi":
            for k in range(args.probe_ticks):
                write_views(make_poses(k))
                upd()
            mark("views done")
            for k in range(args.probe_ticks):
                write_pi_wheels(make_poses(k))
                upd()
            mark("pi done")
            for k in range(args.probe_ticks):
                mark("combo tick %d before" % k)
                combo(k)
                upd()
                mark("combo tick %d after" % k)
        elif case == "late_prim_view_pi":
            cube = UsdGeom.Cube.Define(stage, "/World/F/LateProbe")
            cube.GetSizeAttr().Set(1.0)
            for _ in range(3):
                upd()
            mark("late prim created")
            try:
                late_view = XFormPrim(["/World/F/LateProbe"], name="s3late", reset_xform_properties=False, usd=False)
                probe["late_prim_view"] = True
                for k in range(args.probe_ticks):
                    mark("tick %d before" % k)
                    late_view.set_world_poses(
                        positions=np.array([[20.0, 2.0, -20.0]], dtype=np.float32),
                        orientations=np.array([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32), usd=False)
                    combo(k)
                    mark("tick %d after" % k)
                    upd()
            except Exception as exc:  # noqa: BLE001
                probe["late_prim_view"] = False
                probe["late_prim_error"] = repr(exc)
                log("late prim view failed", repr(exc))
        elif case == "instance_proxy_write":
            if not REAL_I_VEHICLES:
                raise RuntimeError("no instanceable real pool (need --real-layout instanceable|both)")
            wheel_path = "/SimI/Vehicles/V000/Wheels/W_FL"
            body_path = "/SimI/Vehicles/V000/Body"
            prim = stage.GetPrimAtPath(wheel_path)
            probe["wheel_is_instance_proxy"] = bool(prim and prim.IsInstanceProxy())
            try:
                prim.GetAttribute("xformOp:rotateX").Set(0.5)
                probe["usd_wheel_rotateX"] = "ok"
            except Exception as exc:  # noqa: BLE001
                probe["usd_wheel_rotateX_error"] = " ".join(str(exc).split())[:300]
            mark("usd wheel edit attempted")
            body = stage.GetPrimAtPath(body_path)
            probe["body_is_instance_proxy"] = bool(body and body.IsInstanceProxy())
            try:
                UsdGeom.PrimvarsAPI(body).GetPrimvar("displayColor").Set([Gf.Vec3f(0, 1, 0)])
                probe["usd_body_displayColor"] = "ok"
            except Exception as exc:  # noqa: BLE001
                probe["usd_body_displayColor_error"] = " ".join(str(exc).split())[:300]
            mark("usd body edit attempted")
            ustage = UUsd.Stage.Attach(ctx.get_stage_id())
            up = ustage.GetPrimAtPath(USdf.Path(wheel_path))
            probe["usdrt_wheel_prim_valid"] = bool(up.IsValid())
            mark("usdrt wheel prim looked up")
            xf = URt.Xformable(up)
            attr = xf.CreateLocalMatrixAttr()
            mark("usdrt wheel localMatrix created")
            ident = UGf.Matrix4d(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
            attr.Set(ident)
            mark("usdrt wheel localMatrix set")
        else:
            raise RuntimeError("unknown probe case: %s" % case)
        probe["crash"] = False
        probe["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        probe["elapsed_s"] = time.time() - T0
    finally:
        with open(probe_path, "w") as f:
            json.dump(probe, f, indent=1)
        log("PROBE wrote", probe_path, "crash", probe["crash"], "last", probe.get("last"))
    app.close()
    sys.exit(0)

# Visibility control ------------------------------------------------------------------------------------------------
VIS_ROOTS = {
    "U": ["/World/U"],
    "F": ["/World/F", "/World/F/Bodies", "/World/F/Wheels", "/World/F/Walkers", "/World/F/Marker"],
    "F_bodies": ["/World/F/Bodies"],
    "F_wheels": ["/World/F/Wheels"],
    "F_walkers": ["/World/F/Walkers"],
    "F_marker": ["/World/F/Marker"],
    "P": ["/World/P", "/World/P/Bodies", "/World/P/Wheels0", "/World/P/Wheels1", "/World/P/Wheels2",
          "/World/P/Wheels3", "/World/P/Walkers", "/World/P/Marker"],
    "P_bodies": ["/World/P/Bodies"],
    "P_wheels": ["/World/P/Wheels0", "/World/P/Wheels1", "/World/P/Wheels2", "/World/P/Wheels3"],
    "P_walkers": ["/World/P/Walkers"],
    "P_marker": ["/World/P/Marker"],
    "Sim": ["/Sim", "/Sim/Vehicles"],
    "SimI": ["/SimI", "/SimI/Vehicles"],
}
ALL_GROUPS = list(VIS_ROOTS)
# Every path visibility may have been authored on; hiding them clears stale overrides before a new isolation.
ALL_HIDE = sorted({p for paths in VIS_ROOTS.values() for p in paths} |
                  {"/World/U", "/World/F", "/World/P", "/World/Real", "/Sim", "/SimI", "/World/F/LateProbe"})


def set_visible(paths, visible):
    for path in paths:
        prim = stage.GetPrimAtPath(path)
        if prim:
            if visible:
                UsdGeom.Imageable(prim).MakeVisible()
            else:
                UsdGeom.Imageable(prim).MakeInvisible()


def _show_chain(path):
    """USD visibility is inherited; a visible child under an invisible ancestor is still hidden, so show every ancestor."""
    parts = path.strip("/").split("/")
    cur = ""
    for part in parts:
        cur += "/" + part
        prim = stage.GetPrimAtPath(cur)
        if prim:
            UsdGeom.Imageable(prim).MakeVisible()


def isolate(keys):
    set_visible(ALL_HIDE, False)
    for key in keys:
        for path in VIS_ROOTS[key]:
            _show_chain(path)
    sync(2)
    if RENDER:
        # the visibility edit wakes the fabric sync for these prims; write the initial poses of every shown pool again
        pass


# Marker detection --------------------------------------------------------------------------------------------------
def project_marker(p):
    return project(p)[:2]


def semantic_mask_for(sem, cls):
    if not sem:
        return None
    data = sem.get("data")
    info = sem.get("info") or {}
    id_to_label = info.get("idToLabels") or {}
    ids = []
    for k, v in id_to_label.items():
        name = v.get("class") if isinstance(v, dict) else None
        if name == cls:
            ids.append(int(k))
    if not ids:
        return np.zeros((RES[1], RES[0]), dtype=bool)
    return np.isin(np.asarray(data), np.asarray(ids, dtype=np.uint32))


def marker_stats(sem, rgb, cls):
    out = {"sem_area": 0, "sem_centroid": None, "rgb_area": 0, "rgb_centroid": None}
    if sem is not None:
        m = semantic_mask_for(sem, cls)
        if m is not None:
            ys, xs = np.nonzero(m)
            out["sem_area"] = int(len(xs))
            if len(xs):
                out["sem_centroid"] = [float(xs.mean()), float(ys.mean())]
    if rgb is not None:
        a = rgb
        r = a[..., 0].astype(np.int32)
        g = a[..., 1].astype(np.int32)
        b = a[..., 2].astype(np.int32)
        m = (g > 100) & (g > 1.5 * (r + b) / 2.0)
        ys, xs = np.nonzero(m)
        out["rgb_area"] = int(len(xs))
        if len(xs):
            out["rgb_centroid"] = [float(xs.mean()), float(ys.mean())]
    return out


def near(centroid, expected, tol=70.0):
    if centroid is None:
        return False
    return abs(centroid[0] - expected[0]) <= tol and abs(centroid[1] - expected[1]) <= tol


def read_frame():
    step_frame()
    return sem_data(), rgb_data()


def trial_marker(name, setter, left, right, cls):
    """Move the marker to the target through the method under test, render ONE frame, and check that the marker is
    found at the target (same frame) and not at the other position."""
    res = {"same_frame": 0, "lag1": 0, "never": 0, "ghost_at_old": 0, "samples": []}
    exp_l, exp_r = project_marker(left), project_marker(right)
    setter(left)
    for _ in range(3):
        step_frame()
    sem, rgb = sem_data(), rgb_data()
    res["settle"] = marker_stats(sem, rgb, cls)
    targets = [right, left] * (args.visibility_trials // 2 + 1)
    for idx, target in enumerate(targets[: args.visibility_trials]):
        want = "right" if target == right else "left"
        exp = exp_r if want == "right" else exp_l
        other = exp_l if want == "right" else exp_r
        setter(target)
        sem, rgb = read_frame()
        st = marker_stats(sem, rgb, cls)
        hit = near(st["sem_centroid"], exp) if st["sem_area"] > 0 else near(st["rgb_centroid"], exp)
        ghost = near(st["sem_centroid"], other) if st["sem_area"] > 0 else near(st["rgb_centroid"], other)
        entry = {"trial": idx, "want": want, "expected": [round(exp[0], 1), round(exp[1], 1)], **st}
        if hit:
            res["same_frame"] += 1
            entry["verdict"] = "same_frame"
        else:
            sem2, rgb2 = read_frame()
            st2 = marker_stats(sem2, rgb2, cls)
            hit2 = near(st2["sem_centroid"], exp) if st2["sem_area"] > 0 else near(st2["rgb_centroid"], exp)
            entry["verdict"] = "lag1" if hit2 else "never"
            entry["after_one_more"] = st2
            res["lag1" if hit2 else "never"] += 1
        if ghost:
            res["ghost_at_old"] += 1
        res["samples"].append(entry)
        save_results()
        log("visibility", name, "trial", idx, "want", want, "->", entry["verdict"],
            "sem", st["sem_area"], "rgb", st["rgb_area"],
            "semc", None if st["sem_centroid"] is None else [round(x, 1) for x in st["sem_centroid"]])
    try:
        from PIL import Image

        Image.fromarray(np.ascontiguousarray(rgb[..., :3])).save(str(OUT / ("marker_%s.png" % name)))
    except Exception as exc:  # noqa: BLE001
        log("png save failed", repr(exc))
    return res


# Benchmark ----------------------------------------------------------------------------------------------------------
results = {
    "spike": "S3",
    "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    "host": platform.node(),
    "python": sys.version.split()[0],
    "args": vars(args),
    "settings": SETTINGS_SEEN,
    "fabric": {"available": FABRIC, "error": usdrt_error},
    "scene": {
        "vehicles": NVEH,
        "vehicle_prims_written": NVEH_PRIMS,
        "walkers": WALKERS,
        "written_prims_per_tick": NWRITE,
        "body_proxy": "2 m cube (flat prim for Fabric; Xform+Geo child for USD)",
        "wheel_proxy": "0.72 m cube",
        "walker_proxy": "capsule r0.3 h1.6",
        "resolution": list(RES),
        "prim_count_built": PRIM_COUNT_AT["built"],
    },
    "methods": {},
    "visibility": {},
    "leak": None,
    "real": None,
}
if FABRIC:
    results["fabric"]["marker_attrs"] = F_MARKER_ATTRS is not None
    results["fabric"]["late_prim_after_attach_visible"] = LATE_PRIM_SEEN
    results["fabric"]["setup_s"] = FABRIC_SETUP_S


def time_method(name, fn, ticks, note=""):
    initial = make_poses(0)
    try:
        for k in range(2):  # unmeasured warm ticks
            fn(make_poses(k))
        times = []
        for k in range(ticks):
            pose = make_poses(k)
            t = time.perf_counter_ns()
            fn(pose)
            times.append((time.perf_counter_ns() - t) / 1e6)
        rec = {"write_ms": summarize(times), "prims_written": NWRITE, "note": note}
        results["methods"][name] = rec
        log(name, json.dumps(rec["write_ms"]))
        save_results()
        return rec
    except Exception as exc:  # noqa: BLE001
        results["methods"][name] = {"error": repr(exc)}
        log(name, "FAILED", repr(exc))
        return results["methods"][name]


def catchup():
    if not RENDER:
        return None
    t = time.perf_counter_ns()
    step0()
    return (time.perf_counter_ns() - t) / 1e6


# --- 1 USD -----------------------------------------------------------------------------------------------------------
if "usd_changeblock" not in SKIP:
    isolate(["U"])
    log("bench usd_changeblock")
    rec = time_method("usd_changeblock", write_usd, args.ticks, "translate+orient, one ChangeBlock, 5300 Sets")
    if "error" not in rec:
        rec["attr_sets_per_tick"] = 2 * NWRITE
        pose = make_poses(args.ticks - 1)
        b = UsdGeom.Xformable(stage.GetPrimAtPath("/World/U/Bodies/B0000")).ComputeLocalToWorldTransform(
            Usd.TimeCode.Default()
        )
        w = UsdGeom.Xformable(stage.GetPrimAtPath("/World/U/Bodies/B0000/W0")).ComputeLocalToWorldTransform(
            Usd.TimeCode.Default()
        )
        tb, tw = b.ExtractTranslation(), w.ExtractTranslation()
        rec["readback"] = {
            "body": [float(tb[0]), float(tb[1]), float(tb[2])],
            "body_error_m": float(np.linalg.norm(np.array(tb) - pose["body_ground"][0])),
            "wheel": [float(tw[0]), float(tw[1]), float(tw[2])],
            "wheel_error_m": float(np.linalg.norm(np.array(tw) - pose["wheel_pos"][0])),
        }
        log("usd readback", rec["readback"])
        rec["catchup_step_ms"] = catchup()
        log("usd catchup step ms", rec["catchup_step_ms"])
        if RENDER:
            results["visibility"]["usd_changeblock"] = trial_marker(
                "usd_changeblock", lambda t: write_usd_marker(U_MARKER, t),
                MARKERS["usd"][0], MARKERS["usd"][1], MARKERS["usd"][2]
            )

# --- 2 Fabric local matrix (Kit 106 IFabricHierarchy, one Matrix4d per prim) ----------------------------------------
if "fabric_localmatrix" not in SKIP and FABRIC:
    isolate(["U"])
    try:
        prepare_localmatrix()
        write_localmatrix(make_poses(0))
        log("bench fabric_localmatrix")
        rec = time_method("fabric_localmatrix", write_localmatrix, args.ticks,
                          "OmniHydra _localMatrix Set, 2650 Matrix4d Sets; local == world for this flat layout")
        if "error" not in rec:
            rec["attr_sets_per_tick"] = NWRITE
            pose = make_poses(args.ticks - 1)
            try:
                m = U_LOCAL_ATTRS[U_PATHS[0]].Get()
                t = m.ExtractTranslation()
                trans = [float(t[0]), float(t[1]), float(t[2])]
            except Exception:  # noqa: BLE001
                trans = None
            rec["readback"] = {
                "body": trans,
                "body_error_m": None if trans is None else
                float(np.linalg.norm(np.array(trans) - pose["body_ground"][0])),
            }
            log("localmatrix readback", rec["readback"])
            rec["catchup_step_ms"] = catchup()
            if RENDER:
                results["visibility"]["fabric_localmatrix"] = trial_marker(
                    "fabric_localmatrix", write_localmatrix_marker,
                    MARKERS["usd"][0], MARKERS["usd"][1], MARKERS["usd"][2]
                )
    except Exception as exc:  # noqa: BLE001
        results["methods"]["fabric_localmatrix"] = {"error": repr(exc)}
        log("fabric_localmatrix FAILED", repr(exc))

# --- 2 Fabric direct -------------------------------------------------------------------------------------------------
if "fabric_usdrt" not in SKIP and FABRIC:
    isolate(["F"])
    log("bench fabric_usdrt")
    rec = time_method("fabric_usdrt", write_fabric, args.ticks, "Rt.Xformable _worldPosition/_worldOrientation, 5300 Sets")
    if "error" not in rec:
        rec["attr_sets_per_tick"] = 2 * NWRITE
        pose = make_poses(args.ticks - 1)
        pa, qa = F_ATTRS[F_BODY_PATHS[0]]
        v, q = pa.Get(), qa.Get()
        pw, qw = F_ATTRS[F_WHEEL_PATHS[0]]
        vw = pw.Get()
        rec["readback"] = {
            "body": [float(v[0]), float(v[1]), float(v[2])],
            "body_error_m": float(np.linalg.norm(np.array([v[0], v[1], v[2]]) - pose["body_prim"][0])),
            "wheel": [float(vw[0]), float(vw[1]), float(vw[2])],
            "wheel_error_m": float(np.linalg.norm(np.array([vw[0], vw[1], vw[2]]) - pose["wheel_pos"][0])),
            "quat_abs_dot": float(abs(np.dot(quat_components(q), pose["body_q"][0])))
            if quat_components(q) is not None else None,
            "quat_raw": None if quat_components(q) is None else [float(x) for x in quat_components(q)],
            "usd_ground_truth_after_fabric_write": None,
        }
        ub = UsdGeom.Xformable(stage.GetPrimAtPath(F_BODY_PATHS[0])).ComputeLocalToWorldTransform(
            Usd.TimeCode.Default()
        )
        tu = ub.ExtractTranslation()
        rec["readback"]["usd_ground_truth_after_fabric_write"] = [float(tu[0]), float(tu[1]), float(tu[2])]
        log("fabric readback", rec["readback"])
        rec["catchup_step_ms"] = catchup()
        if RENDER:
            results["visibility"]["fabric_usdrt"] = trial_marker(
                "fabric_usdrt",
                lambda t: set_fabric(F_MARKER_ATTRS, t, np.array([1.0, 0.0, 0.0, 0.0])),
                MARKERS["fabric"][0], MARKERS["fabric"][1], MARKERS["fabric"][2]
            )

# --- 3 XFormPrim (batched warp -> Fabric) ---------------------------------------------------------------------------
if "fabric_primview" not in SKIP:
    isolate(["F"])
    try:
        ensure_views()
        log("bench fabric_primview")
        rec = time_method("fabric_primview", write_views, args.ticks,
                          "XFormPrim.set_world_poses(usd=False), 3 views / 6 warp launches")
        if "error" not in rec:
            rec["views"] = 3
            rec["setup_s"] = VIEWS.get("setup_s")
            pose = make_poses(args.ticks - 1)
            p, q = VIEWS["bodies"].get_world_poses(usd=False)
            err = float(np.linalg.norm(np.asarray(p[0], dtype=np.float64) - pose["body_prim"][0]))
            rec["readback"] = {"body": [float(x) for x in np.asarray(p[0])[:3]], "body_error_m": err,
                               "quat_abs_dot": float(abs(np.dot(np.asarray(q[0]), pose["body_q"][0])))}
            log("primview readback", rec["readback"])
            rec["catchup_step_ms"] = catchup()
            if RENDER:
                results["visibility"]["fabric_primview"] = trial_marker(
                    "fabric_primview",
                    lambda t: VIEWS["marker"].set_world_poses(
                        positions=np.asarray([t], dtype=np.float32),
                        orientations=np.asarray([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32), usd=False),
                    MARKERS["fabric"][0], MARKERS["fabric"][1], MARKERS["fabric"][2]
                )
    except Exception as exc:  # noqa: BLE001
        results["methods"]["fabric_primview"] = {"error": repr(exc)}
        log("fabric_primview FAILED", repr(exc))

# --- 4 PointInstancer -----------------------------------------------------------------------------------------------
if "point_instancer" not in SKIP:
    isolate(["P"])
    log("bench point_instancer")
    rec = time_method("point_instancer", write_pi, args.ticks, "7 instancers x positions+orientations = 14 Sets")
    if "error" not in rec:
        rec["instances"] = 1 + 4 + 1
        rec["attr_sets_per_tick"] = 14
        rec["fromnumpy"] = FROMNUMPY
        pose = make_poses(args.ticks - 1)
        back = PI["bodies"].GetPositionsAttr().Get()
        oref = PI["bodies"].GetOrientationsAttr().Get()
        first_p = np.array([back[0][0], back[0][1], back[0][2]], dtype=np.float64)
        first_q = quat_components(oref[0])
        if first_q is None:
            raise RuntimeError("could not read PointInstancer quath[0]")
        rec["readback"] = {
            "n": int(len(back)),
            "body": [float(x) for x in first_p],
            "body_error_m": float(np.linalg.norm(first_p - pose["body_ground"][0])),
            "quat_abs_dot": float(abs(np.dot(first_q, pose["body_q"][0]))),
        }
        log("pi readback", rec["readback"])
        rec["catchup_step_ms"] = catchup()
        if RENDER:
            results["visibility"]["point_instancer"] = trial_marker(
                "point_instancer", write_pi_marker,
                MARKERS["pi"][0], MARKERS["pi"][1], MARKERS["pi"][2]
            )

# --- 5 combinations -------------------------------------------------------------------------------------------------
if "combo_fabric_pi" not in SKIP and FABRIC:
    isolate(["F_bodies", "F_walkers", "F_marker", "P_wheels"])
    log("bench combo_fabric_pi")
    rec = time_method("combo_fabric_pi", write_combo_fabric, args.ticks,
                      "Fabric Set bodies+walkers (1300 Sets) + 4 PI wheel instancers (8 Sets)")
    if "error" not in rec:
        rec["attr_sets_per_tick"] = 2 * (NVEH + WALKERS) + 8
        rec["catchup_step_ms"] = catchup()

if "combo_view_pi" not in SKIP and args.try_combo_view_pi:
    isolate(["F_bodies", "F_walkers", "F_marker", "P_wheels"])
    try:
        ensure_views()
        log("bench combo_view_pi")
        rec = time_method("combo_view_pi", write_views_combo, args.ticks,
                          "XFormPrim bodies+walkers (4 warp launches) + 4 PI wheel instancers (8 Sets)")
        if "error" not in rec:
            rec["attr_sets_per_tick"] = 4 + 8
            pose = make_poses(args.ticks - 1)
            p, q = VIEWS["bodies"].get_world_poses(usd=False)
            rec["readback"] = {
                "body_error_m": float(np.linalg.norm(np.asarray(p[0], dtype=np.float64) - pose["body_prim"][0])),
                "wheel_positions_n": int(len(PI["wheels"][0].GetPositionsAttr().Get())),
            }
            rec["catchup_step_ms"] = catchup()
            if RENDER:
                results["visibility"]["combo_view_pi"] = trial_marker(
                    "combo_view_pi",
                    lambda t: VIEWS["marker"].set_world_poses(
                        positions=np.asarray([t], dtype=np.float32),
                        orientations=np.asarray([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32), usd=False),
                    MARKERS["fabric"][0], MARKERS["fabric"][1], MARKERS["fabric"][2]
                )
    except Exception as exc:  # noqa: BLE001
        results["methods"]["combo_view_pi"] = {"error": repr(exc)}
        log("combo_view_pi FAILED", repr(exc))

# Best method --------------------------------------------------------------------------------------------------------
best = None
cands = [(m["write_ms"]["p95"], n) for n, m in results["methods"].items()
         if isinstance(m, dict) and m.get("write_ms")]
cands.sort()
visible = {n for n, v in results["visibility"].items() if isinstance(v, dict) and v.get("same_frame", 0) > 0}
pi_ok = results["visibility"].get("point_instancer", {}).get("same_frame", 0) > 0
if RENDER and results["visibility"]:
    cands = [(p95, n) for p95, n in cands if n in visible]
    if not pi_ok:  # a combo's own marker only proves the Fabric half; require the PointInstancer check too
        cands = [(p95, n) for p95, n in cands if not n.endswith("_pi")]
results["point_instancer_visible"] = pi_ok
if cands:
    best = cands[0][1]
if args.leak_method:
    best = args.leak_method
results["best"] = best
results["visible_methods"] = sorted(visible)
log("best method by write p95 (visible only):", best, cands[:4])
save_results()


def writer_for(name):
    if name == "usd_changeblock":
        return write_usd
    if name == "fabric_localmatrix":
        return write_localmatrix
    if name == "fabric_usdrt":
        return write_fabric
    if name == "fabric_primview":
        return write_views
    if name == "point_instancer":
        return write_pi
    if name == "combo_fabric_pi":
        return write_combo_fabric
    if name == "combo_view_pi":
        return write_views_combo
    return None


def isolate_for(name):
    if name == "usd_changeblock":
        isolate(["U"])
    elif name == "fabric_localmatrix":
        isolate(["U"])
    elif name in ("fabric_usdrt", "fabric_primview"):
        isolate(["F"])
    elif name == "point_instancer":
        isolate(["P"])
    else:
        isolate(["F_bodies", "F_walkers", "F_marker", "P_wheels"])


# Leak check ---------------------------------------------------------------------------------------------------------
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
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        return float(out.stdout.strip().splitlines()[0])
    except Exception:  # noqa: BLE001
        return None


def fabric_prim_count():
    """Prims in the usdrt/Fabric stage attached to the Kit stage (the client's render-side prim inventory)."""
    if not FABRIC:
        return None
    try:
        ustage = UUsd.Stage.Attach(ctx.get_stage_id())
        return sum(1 for _ in ustage.Traverse())
    except Exception:  # noqa: BLE001
        return None


if not args.no_leak and best is not None:
    fn = writer_for(best)
    isolate_for(best)
    # a forced --leak-method skips that method's benchmark block, so its one-time Fabric/XFormPrim setup must run here
    if best == "fabric_localmatrix":
        prepare_localmatrix()
    elif best == "fabric_primview":
        ensure_views()
    leak_ticks = args.leak_ticks
    capped = None
    p50 = (results["methods"].get(best, {}).get("write_ms") or {}).get("p50", 0.0)
    if p50 > 20.0 and leak_ticks > 100:
        capped = "write p50 %.1f ms > 20 ms: %d ticks instead of %d" % (p50, 100, leak_ticks)
        leak_ticks = 100
    leak = {"method": best, "ticks_requested": args.leak_ticks, "ticks": leak_ticks, "capped": capped,
            "render": RENDER, "rss_mb": [], "prim_count": [], "fabric_prim_count": [], "gpu_mb": [],
            "write_ms": [], "tick_ms": [], "last_tick": 0}
    results["leak"] = leak
    log("leak check", best, leak_ticks, "ticks", capped or "")
    fn(make_poses(0))
    leak["rss_mb"].append([0, rss_mb()])
    leak["prim_count"].append([0, prim_count()])
    leak["fabric_prim_count"].append([0, fabric_prim_count()])
    leak["gpu_mb"].append([0, gpu_mb()])
    save_results()
    for k in range(leak_ticks):
        pose = make_poses(k)
        t = time.perf_counter_ns()
        fn(pose)
        leak["write_ms"].append((time.perf_counter_ns() - t) / 1e6)
        t_full = time.perf_counter_ns()
        if RENDER:
            step_frame()
            _ = rgb_data()
            if (k + 1) % 100 == 0:
                _ = sem_data()
        leak["tick_ms"].append((time.perf_counter_ns() - t_full) / 1e6)
        leak["last_tick"] = k + 1
        if (k + 1) % 10 == 0:
            save_results()
        if (k + 1) % 100 == 0:
            leak["rss_mb"].append([k + 1, rss_mb()])
            leak["prim_count"].append([k + 1, prim_count()])
            leak["fabric_prim_count"].append([k + 1, fabric_prim_count()])
            leak["gpu_mb"].append([k + 1, gpu_mb()])
            log("leak", k + 1, "rss", leak["rss_mb"][-1][1], "prims", leak["prim_count"][-1][1],
                "fabric prims", leak["fabric_prim_count"][-1][1], "gpu", leak["gpu_mb"][-1][1],
                "write p50", summarize(leak["write_ms"][-100:])["p50"],
                "tick p50", summarize(leak["tick_ms"][-100:])["p50"])
            save_results()
    leak["write_ms"] = summarize(leak["write_ms"])
    leak["tick_ms"] = summarize(leak["tick_ms"])

# Real prototypes: /Sim non-instanceable (wheel Xforms are real prims) and /SimI instanceable (instance proxies).
# -------------------------------------------------------------------------------------------------------------------
REAL_COLS = 10
REAL_SPACING = 7.0
REAL_Z0 = -20.0
REAL_ROW_SPACING = 8.0
REAL_WRITE = {"body_matrix_sets": 0, "wheel_poses": 0}

def real_grid_base(n):
    return np.array(
        [[((i % REAL_COLS) - (REAL_COLS - 1) / 2.0) * REAL_SPACING, 0.0,
          REAL_Z0 - (i // REAL_COLS) * REAL_ROW_SPACING] for i in range(n)], dtype=np.float64)

def qmul_scalar(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array([
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    ], dtype=np.float64)

def qaxis_scalar(angle, axis):
    v = np.zeros(4, dtype=np.float64)
    v[0] = np.cos(angle * 0.5)
    v[1 + axis] = np.sin(angle * 0.5)
    return v

def rot_y_local(v, yaw):
    c, s = float(np.cos(yaw)), float(np.sin(yaw))
    return np.array([c * v[0] + s * v[2], v[1], -s * v[0] + c * v[2]], dtype=np.float64)

def real_poses(t, spin_override=None, steer_override=None, body_override=None, special_vehicle=0):
    """World body + wheel poses for the real pools. The wheel local rotation matches the prototype's
    xformOpOrder translate, rotateY (steer), rotateX (spin). Pose generation is untimed. An override applies
    only to special_vehicle (the visibility fixture), so the other vehicles keep their normal motion."""
    n = len(REAL_VEHICLES)
    base = real_grid_base(n)
    if body_override is not None:
        base[body_override[0]] = body_override[1]
    yaw = 0.10 * np.sin(0.15 * np.arange(n) + 0.05 * t)
    body_pos = base.copy()
    body_q = np.stack([np.cos(yaw * 0.5), np.zeros(n), np.sin(yaw * 0.5), np.zeros(n)], axis=1)
    wheel_pos = np.zeros((n, 4, 3), dtype=np.float64)
    wheel_q = np.zeros((n, 4, 4), dtype=np.float64)
    wheel_mats = np.zeros((n * 4, 4, 4), dtype=np.float64)
    spin_rate = 3.0
    for i, v in enumerate(REAL_VEHICLES):
        for w, (name, pivot) in enumerate(v["wheels"]):
            front = name in ("W_FL", "W_FR")
            steer = (steer_override if (steer_override is not None and i == special_vehicle)
                     else 0.35 * np.sin(0.4 * i + 0.07 * t) if front else 0.0)
            spin = (spin_override if (spin_override is not None and i == special_vehicle)
                    else spin_rate * t + 0.3 * i + 0.4 * w)
            q_local = qmul_scalar(qaxis_scalar(steer, 1), qaxis_scalar(spin, 0))
            wheel_pos[i, w] = body_pos[i] + rot_y_local(pivot, yaw[i])
            wheel_q[i, w] = qmul_scalar(body_q[i], q_local)
            wheel_mats[i * 4 + w] = (_rot_rows(np.asarray([q_local])) @
                                     _trans_rows(np.asarray([pivot])))[0]
    mats = np.stack([(_rot_rows(np.asarray([body_q[i]])) @ _trans_rows(np.asarray([body_pos[i]])))[0]
                     for i in range(n)])
    return {"body_pos": body_pos, "body_q": body_q, "body_yaw": yaw, "body_mats": mats,
            "wheel_pos": wheel_pos.reshape(-1, 3), "wheel_q": wheel_q.reshape(-1, 4),
            "wheel_mats": wheel_mats, "wheel_pos_i": wheel_pos, "wheel_q_i": wheel_q}

def prepare_real_write():
    global REAL_WHEEL_VIEW
    if not FABRIC or not REAL_VEHICLES:
        return
    ustage = UUsd.Stage.Attach(ctx.get_stage_id())
    for v in REAL_VEHICLES:
        prim = ustage.GetPrimAtPath(USdf.Path(v["path"]))
        REAL_BODY_ATTRS[v["path"]] = URt.Xformable(prim).CreateLocalMatrixAttr()
    for p in REAL_WHEEL_PATHS:
        prim = ustage.GetPrimAtPath(USdf.Path(p))
        REAL_WHEEL_ATTRS[p] = URt.Xformable(prim).CreateLocalMatrixAttr()
    for v in REAL_I_VEHICLES:
        prim = ustage.GetPrimAtPath(USdf.Path(v["path"]))
        REAL_I_BODY_ATTRS[v["path"]] = URt.Xformable(prim).CreateLocalMatrixAttr()
    log("real write path prepared:", len(REAL_BODY_ATTRS), "body localMatrix attrs,", len(REAL_WHEEL_ATTRS),
        "wheel localMatrix attrs")

def ensure_hybrid_view():
    """Optional alternative: wheels through the batched warp view. Its per-tick app.update/step behaviour is
    measured separately; the real visibility phase uses the hierarchy-safe local-matrix path."""
    global REAL_WHEEL_VIEW
    if REAL_WHEEL_VIEW is None:
        REAL_WHEEL_VIEW = XFormPrim(REAL_WHEEL_PATHS, name="s3realwheels", reset_xform_properties=False,
                                    usd=False)
    return REAL_WHEEL_VIEW

def write_real(pose):
    """All-hierarchy path: body root and every wheel get one OmniHydra _localMatrix Set (no warp)."""
    flat_body = [float(x) for m in pose["body_mats"] for x in m.reshape(-1)]
    flat_wheel = [float(x) for m in pose["wheel_mats"] for x in m.reshape(-1)]
    off = 0
    for v in REAL_VEHICLES:
        REAL_BODY_ATTRS[v["path"]].Set(UGf.Matrix4d(*flat_body[off:off + 16]))
        off += 16
    off = 0
    for p in REAL_WHEEL_PATHS:
        REAL_WHEEL_ATTRS[p].Set(UGf.Matrix4d(*flat_wheel[off:off + 16]))
        off += 16
    REAL_WRITE["body_matrix_sets"] = len(REAL_VEHICLES)
    REAL_WRITE["wheel_matrix_sets"] = len(REAL_WHEEL_PATHS)

def write_real_hybrid(pose):
    """Body roots via _localMatrix, wheels via one batched XFormPrim world-pose write (warp)."""
    flat_body = [float(x) for m in pose["body_mats"] for x in m.reshape(-1)]
    off = 0
    for v in REAL_VEHICLES:
        REAL_BODY_ATTRS[v["path"]].Set(UGf.Matrix4d(*flat_body[off:off + 16]))
        off += 16
    ensure_hybrid_view().set_world_poses(positions=pose["wheel_pos"].astype(np.float32),
                                         orientations=pose["wheel_q"].astype(np.float32), usd=False)
    REAL_WRITE["body_matrix_sets"] = len(REAL_VEHICLES)
    REAL_WRITE["wheel_poses"] = len(REAL_WHEEL_PATHS)

def write_real_i_bodies(pose):
    for v, m in zip(REAL_I_VEHICLES, pose["body_mats"][: len(REAL_I_VEHICLES)]):
        REAL_I_BODY_ATTRS[v["path"]].Set(UGf.Matrix4d(*[float(x) for x in m.reshape(-1)]))

def time_real(fn, ticks, pool_count, wheel_count):
    for k in range(2):
        fn(real_poses(k))
    times = []
    for k in range(ticks):
        pose = real_poses(k)
        t = time.perf_counter_ns()
        fn(pose)
        times.append((time.perf_counter_ns() - t) / 1e6)
    rec = summarize(times)
    rec["body_matrix_sets"] = pool_count
    rec["wheel_world_poses"] = wheel_count
    return rec

def real_depth_probe(p, radius=2):
    px, py, ray_z = project(p)
    if not (0 <= px < RES[0] and 0 <= py < RES[1]):
        return {"at": [float(p[0]), float(p[1]), float(p[2])], "pixel": None, "ray_depth": ray_z,
                "depth_median": None, "vehicle_present": False}
    d = depth_data()
    x0, x1 = max(0, int(px) - radius), min(RES[0], int(px) + radius + 1)
    y0, y1 = max(0, int(py) - radius), min(RES[1], int(py) + radius + 1)
    patch = d[y0:y1, x0:x1]
    finite = patch[np.isfinite(patch)]
    got = float(np.median(finite)) if len(finite) else None
    return {"at": [float(p[0]), float(p[1]), float(p[2])],
            "pixel": [round(float(px), 1), round(float(py), 1)], "ray_depth": round(float(ray_z), 3),
            "depth_median": None if got is None else round(got, 3),
            "vehicle_present": bool(got is not None and abs(got - ray_z) < 1.5)}

def ground_depth_at(px, py):
    eye, f, r, u = _CAM
    x = (px - RES[0] / 2.0) / FX
    y = -(py - RES[1] / 2.0) / FX
    d = f + x * r + y * u
    if abs(d[1]) < 1e-6:
        return None
    t = -eye[1] / d[1]
    return t * float(d @ f)

def rgb_pixel_mean(rgb, px, py, half=6):
    x0, x1 = max(0, int(px) - half), min(RES[0], int(px) + half + 1)
    y0, y1 = max(0, int(py) - half), min(RES[1], int(py) + half + 1)
    patch = np.asarray(rgb[y0:y1, x0:x1, :3], dtype=np.float64)
    return [float(x) for x in patch.reshape(-1, 3).mean(axis=0)] if patch.size else None

def wheel_screen_mask(pose, half=42):
    m = np.zeros((RES[1], RES[0]), dtype=bool)
    for p in pose["wheel_pos"][: 4 * min(len(REAL_VEHICLES), 3)]:
        px, py, z = project(p)
        if z <= 0:
            continue
        x0, x1 = max(0, int(px) - half), min(RES[0], int(px) + half + 1)
        y0, y1 = max(0, int(py) - half), min(RES[1], int(py) + half + 1)
        m[y0:y1, x0:x1] = True
    return m

def quat_rotate(q, v):
    """Row-vector rotation of v by unit quaternion q (w, x, y, z)."""
    r = _rot_rows(np.asarray([q], dtype=np.float64))[0][:3, :3]
    return np.asarray(v, dtype=np.float64) @ r

def spin_probe_world(body_pos, yaw, pivot, spin, steer):
    q_local = qmul_scalar(qaxis_scalar(steer, 1), qaxis_scalar(spin, 0))
    local = quat_rotate(q_local, np.array([0.0, 0.34, 0.30])) + pivot
    return body_pos + rot_y_local(local, yaw)

def green_centroid(rgb):
    a = np.asarray(rgb[..., :3], dtype=np.int32)
    m = (a[..., 1] > 100) & (a[..., 1] > 1.5 * (a[..., 0] + a[..., 2]) / 2.0)
    ys, xs = np.nonzero(m)
    if not len(xs):
        return {"area": 0, "centroid": None}
    return {"area": int(len(xs)), "centroid": [float(xs.mean()), float(ys.mean())]}

if not args.no_real and REAL_VEHICLES and (RENDER or args.real_timing_only):
    log("real prototype phase:", len(REAL_VEHICLES), "refs", sorted({v["kind"] for v in REAL_VEHICLES}),
        "non-instanceable +", len(REAL_I_VEHICLES), "instanceable")
    real = {
        "count": len(REAL_VEHICLES),
        "kinds": sorted({v["kind"] for v in REAL_VEHICLES}),
        "proto_prim_count": REAL_PROTO_PRIM_COUNT,
        "noninstanceable": {"prims_in_stage": None, "prims_per_vehicle": None},
        "instanceable": {"prims_in_stage": None, "prims_per_vehicle": None},
        "write": {}, "instance_proxy_edits": {}, "visibility": {}, "paint": {},
        "write_path": "non-instanceable reference; body root and wheel Xforms via OmniHydra _localMatrix "
                      "(hierarchy-preserving, no warp)",
    }
    results["real"] = real
    try:
        # USD prim budget of the two layouts, before any pose write
        n_sim = sum(1 for p in stage.Traverse() if str(p.GetPath()).startswith("/Sim/"))
        n_simi = sum(1 for p in stage.Traverse() if str(p.GetPath()).startswith("/SimI/"))
        real["noninstanceable"]["prims_in_stage"] = n_sim
        real["noninstanceable"]["prims_per_vehicle"] = n_sim / max(1, len(REAL_VEHICLES))
        real["instanceable"]["prims_in_stage"] = n_simi
        real["instanceable"]["prims_per_vehicle"] = n_simi / max(1, len(REAL_I_VEHICLES))

        prepare_real_write()
        results["real"]["write"]["localmatrix"] = time_real(
            write_real, args.real_ticks, len(REAL_VEHICLES), len(REAL_WHEEL_PATHS))
        results["real"]["write"]["localmatrix"]["matrix_sets_per_tick"] = (
            len(REAL_VEHICLES) + len(REAL_WHEEL_PATHS))
        log("real write localmatrix", json.dumps(results["real"]["write"]["localmatrix"]))
        if REAL_WHEEL_PATHS:
            # alternative measured for time only: the warp view's per-tick stability is covered by the probes
            ensure_hybrid_view()
            results["real"]["write"]["hybrid_body_localmatrix_wheels_warp"] = time_real(
                write_real_hybrid, args.real_ticks, len(REAL_VEHICLES), len(REAL_WHEEL_PATHS))
            results["real"]["write"]["hybrid_body_localmatrix_wheels_warp"]["matrix_sets_per_tick"] = (
                len(REAL_VEHICLES))
            log("real write hybrid", json.dumps(
                results["real"]["write"]["hybrid_body_localmatrix_wheels_warp"]))
        if REAL_I_VEHICLES and FABRIC:
            results["real"]["write"]["instanceable_bodies_only"] = time_real(
                write_real_i_bodies, args.real_ticks, len(REAL_I_VEHICLES), 0)
            log("real write instanceable bodies only", json.dumps(
                results["real"]["write"]["instanceable_bodies_only"]))
        save_results()

        # Instance proxies are read-only: prove it in USD (and try the wheel Xform specifically).
        v0 = REAL_I_VEHICLES[0]
        wheel_path = "/SimI/Vehicles/V000/Wheels/W_FL"
        proxy_tests = {}
        try:
            prim = stage.GetPrimAtPath(wheel_path)
            proxy_tests["wheel_prim_is_instance_proxy"] = bool(prim and prim.IsInstanceProxy())
            attr = prim.GetAttribute("xformOp:rotateX") if prim else None
            if attr:
                attr.Set(0.5)
                proxy_tests["usd_wheel_rotateX_set"] = "ok"
            else:
                proxy_tests["usd_wheel_rotateX_set"] = "no attr"
        except Exception as exc:  # noqa: BLE001
            proxy_tests["usd_wheel_rotateX_set_error"] = " ".join(str(exc).split())[:400]
        try:
            body = stage.GetPrimAtPath(v0["path"] + "/Body")
            proxy_tests["body_prim_is_instance_proxy"] = bool(body and body.IsInstanceProxy())
            pv = UsdGeom.PrimvarsAPI(body).GetPrimvar("displayColor")
            pv.Set([Gf.Vec3f(0.0, 1.0, 0.0)])
            proxy_tests["usd_body_displayColor_set"] = "ok"
        except Exception as exc:  # noqa: BLE001
            proxy_tests["usd_body_displayColor_set_error"] = " ".join(str(exc).split())[:400]
        # root primvar is writable but the Body's own primvar (from the prototype) shadows it
        try:
            rootpv = UsdGeom.PrimvarsAPI(stage.GetPrimAtPath(v0["path"])).CreatePrimvar(
                "displayColor", Sdf.ValueTypeNames.Color3fArray, UsdGeom.Tokens.constant)
            rootpv.Set([Gf.Vec3f(0.0, 1.0, 0.0)])
            proxy_tests["root_displayColor_set"] = "ok"
            inherited = UsdGeom.PrimvarsAPI(stage.GetPrimAtPath(v0["path"] + "/Body")).FindPrimvarWithInheritance(
                "displayColor")
            proxy_tests["body_displayColor_after_root_tint"] = [float(x) for x in inherited.Get()[0]] \
                if inherited and inherited.Get() else None
        except Exception as exc:  # noqa: BLE001
            proxy_tests["root_displayColor_set_error"] = " ".join(str(exc).split())[:400]
        real["instance_proxy_edits"] = proxy_tests
        log("instance proxy edits", json.dumps(proxy_tests))
        save_results()
        if args.real_timing_only:
            log("real timing only: stopping before the render phase")
            app.close()
            sys.exit(0)

        # Show the non-instanceable pool and move the camera to a close-up of V000.
        isolate(["Sim"])
        base0 = real_grid_base(len(REAL_VEHICLES))
        body0 = base0[0].copy()
        eye0 = body0 + np.array([5.0, 2.4, 7.0])
        at0 = body0 + np.array([0.0, 0.7, 0.0])
        set_camera(eye0, at0)
        pose0 = real_poses(0)
        write_real(pose0)
        warm = 0
        first = None
        for k in range(400):
            step_frame()
            warm += 1
            d = rgb_data()
            if d is not None and d.shape[:2] == (RES[1], RES[0]) and d.max() > 0:
                first = k
                break
            if k % 10 == 0:
                log("real warm step", k, "shape", None if d is None else d.shape)
        real["warm_steps"] = warm
        log("real render warm after", warm, "steps")
        try:
            from PIL import Image
            Image.fromarray(np.ascontiguousarray(rgb_data()[..., :3])).save(str(OUT / "real_first_frame.png"))
        except Exception as exc:  # noqa: BLE001
            log("png save failed", repr(exc))

        # Fabric readback of the last write
        bm = REAL_BODY_ATTRS[REAL_VEHICLES[0]["path"]].Get()
        tt = bm.ExtractTranslation()
        errs = []
        for v, m in zip(REAL_VEHICLES, pose0["body_mats"]):
            t = REAL_BODY_ATTRS[v["path"]].Get().ExtractTranslation()
            errs.append(float(np.linalg.norm(np.array([t[0], t[1], t[2]]) - np.array([m[3, 0], m[3, 1], m[3, 2]]))))
        real["readback_body_max_error_m"] = max(errs)
        real["readback_body_mean_error_m"] = float(np.mean(errs))
        werr = []
        k = 0
        for v in REAL_VEHICLES:
            for name, pivot in v["wheels"]:
                t = REAL_WHEEL_ATTRS[REAL_WHEEL_PATHS[k]].Get().ExtractTranslation()
                werr.append(float(np.linalg.norm(np.array([t[0], t[1], t[2]]) - pivot)))
                k += 1
        real["readback_wheel_local_max_error_m"] = max(werr)
        log("real readback", {k: real[k] for k in
                              ("readback_body_max_error_m", "readback_wheel_local_max_error_m")
                              if k in real})

        # Same-frame body move (one render step after the write)
        new0 = body0 + np.array([4.0, 0.0, 0.0])
        poses_new = real_poses(0, body_override=(0, new0))
        write_real(poses_new)
        step_frame()
        at_new = real_depth_probe(np.array([new0[0], 0.8, new0[2]]))
        at_old = real_depth_probe(np.array([body0[0], 0.8, body0[2]]))
        gd_new = ground_depth_at(*(project(np.array([new0[0], 0.8, new0[2]]))[:2]))
        real["visibility"]["body_move"] = {
            "frames_after_write": 1, "at_new": at_new, "at_old": at_old,
            "ground_depth_at_new_pixel": None if gd_new is None else round(float(gd_new), 3),
            "same_frame": bool(at_new["vehicle_present"] and not at_old["vehicle_present"]),
        }
        log("real body move", json.dumps(real["visibility"]["body_move"]))
        save_results()

        # Wheel Xform control: an emissive marker riding W_FL. If the wheel's _localMatrix is honoured, spin/steer
        # moves it; if wheel transforms were ignored, the marker would never move.
        pivot0 = REAL_VEHICLES[0]["wheels"][0][1]
        yaw0 = float(real_poses(0)["body_yaw"][0])

        def spin_frame(spin, steer):
            write_real(real_poses(0, body_override=(0, body0), spin_override=spin, steer_override=steer))
            step_frame()
            return green_centroid(rgb_data())

        probe_res = {}
        for name, spin, steer in (("spin0", 0.0, 0.0), ("spin_pi", float(np.pi), 0.0),
                                  ("steer1", 0.0, 1.0)):
            c = spin_frame(spin, steer)
            e = project(spin_probe_world(body0, yaw0, pivot0, spin, steer))[:2]
            probe_res[name] = {
                "green": c,
                "expected": [round(float(e[0]), 1), round(float(e[1]), 1)],
                "near": bool(c["centroid"] is not None and abs(c["centroid"][0] - e[0]) < 50.0 and
                             abs(c["centroid"][1] - e[1]) < 50.0),
            }
            log("real wheel marker", name, json.dumps(probe_res[name]))
        probe_res["same_frame"] = bool(
            probe_res["spin0"]["near"] and probe_res["spin_pi"]["near"] and probe_res["steer1"]["near"] and
            (abs(probe_res["spin_pi"]["expected"][1] - probe_res["spin0"]["expected"][1]) > 40.0 or
             abs(probe_res["steer1"]["expected"][0] - probe_res["spin0"]["expected"][0]) > 40.0))
        real["visibility"]["wheel_spin_probe"] = probe_res
        save_results()

        # Which write path actually reaches the drawn wheel? Compare the marker centroid at spin 0 vs spin pi for
        # the four candidate paths on the same inline wheel prim (non-instanceable reference).
        wpath0 = REAL_VEHICLES[0]["wheels"][0][0]
        q_spin = qaxis_scalar(float(np.pi), 0)
        bodyq0 = real_poses(0)["body_q"][0]
        spin_world = body0 + rot_y_local(pivot0, yaw0)
        wheel_q_world = qmul_scalar(bodyq0, q_spin)
        wheel_methods = {"localmatrix": {"centroids": [probe_res["spin0"]["green"]["centroid"],
                                                       probe_res["spin_pi"]["green"]["centroid"]]}}
        try:
            attr = stage.GetPrimAtPath(wpath0).GetAttribute("xformOp:rotateX")
            attr.Set(0.0)
            step_frame()
            c0 = green_centroid(rgb_data())["centroid"]
            attr.Set(float(np.pi))
            step_frame()
            cpi = green_centroid(rgb_data())["centroid"]
            wheel_methods["usd_rotateX"] = {"centroids": [c0, cpi]}
            attr.Set(0.0)
        except Exception as exc:  # noqa: BLE001
            wheel_methods["usd_rotateX"] = {"error": " ".join(repr(exc).split())[:300]}
        try:
            ustage = UUsd.Stage.Attach(ctx.get_stage_id())
            prim = ustage.GetPrimAtPath(USdf.Path(wpath0))
            xf = URt.Xformable(prim)
            xf.CreateWorldPositionAttr(UGf.Vec3d(*[float(x) for x in spin_world]))
            xf.CreateWorldOrientationAttr(UGf.Quatf(*[float(x) for x in wheel_q_world]))
            step_frame()
            c0 = green_centroid(rgb_data())["centroid"]
            xf.CreateWorldOrientationAttr(UGf.Quatf(1.0, 0.0, 0.0, 0.0))
            step_frame()
            cpi = green_centroid(rgb_data())["centroid"]
            wheel_methods["fabric_world_attrs"] = {"centroids": [c0, cpi]}
        except Exception as exc:  # noqa: BLE001
            wheel_methods["fabric_world_attrs"] = {"error": " ".join(repr(exc).split())[:300]}
        try:
            wv = XFormPrim([wpath0], name="s3wheelone", reset_xform_properties=False, usd=False)
            wv.set_world_poses(positions=np.asarray([spin_world], dtype=np.float32),
                               orientations=np.asarray([wheel_q_world], dtype=np.float32), usd=False)
            step_frame()
            c0 = green_centroid(rgb_data())["centroid"]
            wv.set_world_poses(positions=np.asarray([spin_world], dtype=np.float32),
                               orientations=np.asarray([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32), usd=False)
            step_frame()
            cpi = green_centroid(rgb_data())["centroid"]
            wheel_methods["xformprim_world"] = {"centroids": [c0, cpi]}
        except Exception as exc:  # noqa: BLE001
            wheel_methods["xformprim_world"] = {"error": " ".join(repr(exc).split())[:300]}
        for name, rec in wheel_methods.items():
            if "centroids" in rec:
                c0, cpi = rec["centroids"]
                rec["marker_moved_px"] = None if (c0 is None or cpi is None) else round(
                    float(np.hypot(cpi[0] - c0[0], cpi[1] - c0[1])), 1)
        real["visibility"]["wheel_write_methods"] = wheel_methods
        log("real wheel write methods", json.dumps(wheel_methods))
        save_results()

        # Same-frame spin + steer: camera fixed, same body; only the wheel Xforms change.
        common = dict(body_override=(0, body0), spin_override=0.0, steer_override=0.0)
        write_real(real_poses(0, **common))
        step_frame()
        rgb_a = np.asarray(rgb_data()).copy()
        pose_a = real_poses(0, **common)
        mask = wheel_screen_mask(pose_a)
        write_real(real_poses(0, body_override=(0, body0), spin_override=float(np.pi),
                              steer_override=0.5))
        step_frame()
        rgb_b = np.asarray(rgb_data()).copy()
        pose_b = real_poses(0, body_override=(0, body0), spin_override=float(np.pi), steer_override=0.5)
        write_real(real_poses(0, **common))
        step_frame()
        rgb_c = np.asarray(rgb_data()).copy()
        # Per-pixel RGB is not deterministic (stochastic sampling/denoise), so compare the change against the
        # restore-to-identical-pose frame (a) <-> (c), which measures the frame noise at the same pixels.
        diff_ab = np.abs(rgb_a[..., :3].astype(np.int16) - rgb_b[..., :3].astype(np.int16)).max(axis=2)
        diff_ac = np.abs(rgb_a[..., :3].astype(np.int16) - rgb_c[..., :3].astype(np.int16)).max(axis=2)
        wheel_ab = float(diff_ab[mask].mean()) if mask.any() else 0.0
        wheel_ac = float(diff_ac[mask].mean()) if mask.any() else 0.0
        outside_ab = float(diff_ab[~mask].mean())
        outside_ac = float(diff_ac[~mask].mean())
        wheel_px = int(((diff_ab > 30) & mask).sum())
        body_px = int(((diff_ab > 30) & ~mask).sum())
        restore_px = int((diff_ac > 30).sum())
        real["visibility"]["wheel_spin_steer"] = {
            "frames_after_write": 1,
            "wheel_region_px": int(mask.sum()),
            "changed_px_gt30_in_wheel_region": wheel_px,
            "changed_px_gt30_outside_wheel_region": body_px,
            "changed_px_gt30_restore_baseline": restore_px,
            "mean_abs_diff_in_wheel_region": round(wheel_ab, 3),
            "mean_abs_diff_restore_in_wheel_region": round(wheel_ac, 3),
            "mean_abs_diff_outside_wheel_region": round(outside_ab, 3),
            "mean_abs_diff_restore_outside_wheel_region": round(outside_ac, 3),
            "wheel_signal_over_restore": round(wheel_ab - wheel_ac, 3),
            "spin_rad": float(np.pi), "steer_rad": 0.5,
            # same frame: the wheel region changes clearly more than the identical-pose noise floor
            "same_frame": bool(wheel_ab - wheel_ac > 5.0 and wheel_ab > 2.0 * max(wheel_ac, 1e-6)),
        }
        try:
            from PIL import Image
            Image.fromarray(np.ascontiguousarray(rgb_a[..., :3])).save(str(OUT / "real_wheels_before.png"))
            Image.fromarray(np.ascontiguousarray(rgb_b[..., :3])).save(str(OUT / "real_wheels_after.png"))
        except Exception as exc:  # noqa: BLE001
            log("png save failed", repr(exc))
        log("real wheel spin/steer", json.dumps(real["visibility"]["wheel_spin_steer"]))
        save_results()

        # Per-instance paint on the non-instanceable pool: author Body displayColor on two vehicles.
        # Hide all but the two test vehicles and place them side by side in front of the camera.
        test_paths = [REAL_VEHICLES[0]["path"], REAL_VEHICLES[1]["path"]]
        for v in REAL_VEHICLES:
            prim = stage.GetPrimAtPath(v["path"])
            if prim:
                if v["path"] in test_paths:
                    UsdGeom.Imageable(prim).MakeVisible()
                else:
                    UsdGeom.Imageable(prim).MakeInvisible()
        pa = np.array([-4.0, 0.0, 0.0])
        pb = np.array([4.0, 0.0, 0.0])
        paint_pose = real_poses(0, body_override=(0, pa))
        paint_pose["body_mats"][1] = (_rot_rows(np.asarray([paint_pose["body_q"][1]])) @
                                      _trans_rows(np.asarray([pb])))[0]
        paint_pose["body_pos"][1] = pb
        # wheels of the two hidden/visible vehicles are rewritten from their own body pose; place V001's wheels too
        v1 = REAL_VEHICLES[1]
        yaw1 = float(paint_pose["body_yaw"][1])
        q1 = qmul_scalar(qaxis_scalar(yaw1, 1), np.array([1.0, 0.0, 0.0, 0.0]))
        for w, (name, pivot) in enumerate(v1["wheels"]):
            paint_pose["wheel_pos"][4 + w] = pb + rot_y_local(pivot, yaw1)
            paint_pose["wheel_q"][4 + w] = qmul_scalar(q1, np.array([1.0, 0.0, 0.0, 0.0]))
        eye_p = np.array([0.0, 2.6, 13.0])
        set_camera(eye_p, np.array([0.0, 0.7, 0.0]))
        write_real(paint_pose)
        step_frame()
        # warm the close paint frame too
        for _ in range(2):
            step_frame()

        def body_pixel(pos):
            """Mean RGB at three body heights; the most saturated patch is the painted surface (glass/windows
            are unlit and would dilute a single sample)."""
            samples = {}
            for y in (0.5, 0.8, 1.1):
                px, py, z = project(np.array([pos[0], y, pos[2]]))
                samples["y%.1f" % y] = {"pixel": [round(float(px), 1), round(float(py), 1)],
                                        "rgb": rgb_pixel_mean(rgb_data(), px, py, half=8)}
            good = [s for s in samples.values() if s["rgb"]]
            best = max(good, key=lambda s: max(s["rgb"]) - min(s["rgb"])) if good else {"pixel": None,
                                                                                       "rgb": None}
            return {"pixel": best["pixel"], "rgb": best["rgb"], "samples": samples}

        body_prim = stage.GetPrimAtPath(test_paths[0] + "/Body")
        body_prim_b = stage.GetPrimAtPath(test_paths[1] + "/Body")
        paint_res = {"instanceable": False,
                     "colour_write": "primvars:displayColor on Body (non-instanceable reference)"}
        pv_a = UsdGeom.PrimvarsAPI(body_prim).GetPrimvar("displayColor")
        pv_b = UsdGeom.PrimvarsAPI(body_prim_b).GetPrimvar("displayColor")
        pv_a.Set([Gf.Vec3f(1.0, 0.0, 0.0)])
        pv_b.Set([Gf.Vec3f(0.0, 1.0, 0.0)])
        step_frame()
        paint_res["red_then_green"] = {"a": body_pixel(pa), "b": body_pixel(pb)}
        pv_a.Set([Gf.Vec3f(0.0, 1.0, 0.0)])
        pv_b.Set([Gf.Vec3f(1.0, 0.0, 0.0)])
        step_frame()
        paint_res["swapped"] = {"a": body_pixel(pa), "b": body_pixel(pb)}
        ra, rb = paint_res["red_then_green"]["a"]["rgb"], paint_res["red_then_green"]["b"]["rgb"]
        sa, sb = paint_res["swapped"]["a"]["rgb"], paint_res["swapped"]["b"]["rgb"]
        paint_res["first_application_same_frame"] = bool(
            ra and rb and ra[0] > ra[1] * 1.5 and rb[1] > rb[0] * 1.5)
        paint_res["repaint_applied_one_frame_later"] = bool(
            sa and sb and sa[1] > sa[0] * 1.5 and sb[0] > sb[1] * 1.5)
        if not paint_res["repaint_applied_one_frame_later"]:
            # second attempt through the raw attribute (not the cached Primvar object), then one more frame
            stage.GetPrimAtPath(test_paths[0] + "/Body").GetAttribute("primvars:displayColor").Set(
                Vt.Vec3fArray([Gf.Vec3f(0.0, 1.0, 0.0)]))
            stage.GetPrimAtPath(test_paths[1] + "/Body").GetAttribute("primvars:displayColor").Set(
                Vt.Vec3fArray([Gf.Vec3f(1.0, 0.0, 0.0)]))
            step_frame()
            paint_res["after_raw_attr_retry"] = {"a": body_pixel(pa), "b": body_pixel(pb)}
            ta, tb = (paint_res["after_raw_attr_retry"]["a"]["rgb"],
                      paint_res["after_raw_attr_retry"]["b"]["rgb"])
            paint_res["repaint_applied_after_retry"] = bool(
                ta and tb and ta[1] > ta[0] * 1.5 and tb[0] > tb[1] * 1.5)
        paint_res["same_frame"] = paint_res["first_application_same_frame"]
        try:
            from PIL import Image
            Image.fromarray(np.ascontiguousarray(rgb_data()[..., :3])).save(str(OUT / "real_paint_swapped.png"))
        except Exception as exc:  # noqa: BLE001
            log("png save failed", repr(exc))
        real["paint"]["noninstanceable"] = paint_res
        log("real paint", json.dumps(paint_res))
        save_results()

        # Instanceable pool: root tint is writable but the prototype's Body primvar shadows it; Body is read-only.
        if REAL_I_VEHICLES:
            isolate(["SimI"])
            ibase = real_grid_base(len(REAL_I_VEHICLES))
            ip = real_poses(0)
            # instance roots have local == world under /SimI/Vehicles
            ip["body_mats"] = ip["body_mats"][: len(REAL_I_VEHICLES)]
            write_real_i_bodies(ip)
            ipa, ipb = ibase[0].copy(), ibase[1].copy()
            ipa[0], ipb[0] = -4.0, 4.0
            ipa[2] = ipb[2] = 0.0
            m0 = (_rot_rows(np.asarray([ip["body_q"][0]])) @ _trans_rows(np.asarray([ipa])))[0]
            m1 = (_rot_rows(np.asarray([ip["body_q"][1]])) @ _trans_rows(np.asarray([ipb])))[0]
            REAL_I_BODY_ATTRS[REAL_I_VEHICLES[0]["path"]].Set(UGf.Matrix4d(*[float(x) for x in m0.reshape(-1)]))
            REAL_I_BODY_ATTRS[REAL_I_VEHICLES[1]["path"]].Set(UGf.Matrix4d(*[float(x) for x in m1.reshape(-1)]))
            set_camera(eye_p, np.array([0.0, 0.7, 0.0]))
            step_frame()
            for _ in range(2):
                step_frame()
            inst = {"instanceable": True,
                    "body_edit": "rejected (instance proxy)",
                    "colour_write": "only root primvar (allowed) - the prototype Body displayColor shadows it"}
            a_draw = {"pixel": [round(float(x), 1) for x in project(np.array([ipa[0], 0.8, 0.0]))[:2]],
                      "rgb": rgb_pixel_mean(rgb_data(), *project(np.array([ipa[0], 0.8, 0.0]))[:2], half=8)}
            b_draw = {"pixel": [round(float(x), 1) for x in project(np.array([ipb[0], 0.8, 0.0]))[:2]],
                      "rgb": rgb_pixel_mean(rgb_data(), *project(np.array([ipb[0], 0.8, 0.0]))[:2], half=8)}
            # root tint on V000 only; one frame later the drawn Body must be unchanged (default paint)
            rootpv = UsdGeom.PrimvarsAPI(stage.GetPrimAtPath(REAL_I_VEHICLES[0]["path"])).GetPrimvar("displayColor")
            if not rootpv:
                rootpv = UsdGeom.PrimvarsAPI(stage.GetPrimAtPath(REAL_I_VEHICLES[0]["path"])).CreatePrimvar(
                    "displayColor", Sdf.ValueTypeNames.Color3fArray, UsdGeom.Tokens.constant)
            rootpv.Set([Gf.Vec3f(0.0, 1.0, 0.0)])
            step_frame()
            a_tinted = {"pixel": a_draw["pixel"],
                        "rgb": rgb_pixel_mean(rgb_data(), *a_draw["pixel"], half=8)}
            inst["before_root_tint"] = {"a": a_draw, "b": b_draw}
            inst["after_root_tint"] = {"a": a_tinted, "b": b_draw}
            if a_draw["rgb"] and a_tinted["rgb"]:
                delta = [abs(x - y) for x, y in zip(a_draw["rgb"], a_tinted["rgb"])]
                inst["root_tint_effect_max_channel_delta"] = max(delta)
                inst["per_instance_colour"] = bool(max(delta) > 0.15)
            real["paint"]["instanceable"] = inst
            log("real paint instanceable", json.dumps(inst))
            save_results()
        # Stability of the alternative write path in the real layout: body _localMatrix + wheel warp, then a render
        # step per tick. The visual phases above use the all-localMatrix path, so a crash here cannot lose them.
        if not args.real_timing_only:
            isolate(["Sim"])
            hb = []
            for k in range(10):
                write_real_hybrid(real_poses(k))
                t = time.perf_counter_ns()
                step_frame()
                hb.append((time.perf_counter_ns() - t) / 1e6)
            real["hybrid_step_ticks"] = {"n": len(hb), "step_ms": summarize(hb)}
            log("real hybrid + step ticks", json.dumps(real["hybrid_step_ticks"]))
            save_results()
    except Exception as exc:  # noqa: BLE001
        real["error"] = " ".join(repr(exc).split())[:2000]
        real["traceback"] = traceback.format_exc()[-4000:]
        log("real prototype phase FAILED", real["traceback"])
        save_results()
    finally:
        # restore the aerial camera and the synthetic layout for any later phase
        set_camera(CAM_EYE, CAM_AT)
        set_visible(ALL_HIDE, False)
        isolate(["F"])

# Results -----------------------------------------------------------------------------------------------------------
try:
    import isaacsim

    results["isaacsim"] = getattr(isaacsim, "__version__", "unknown")
except Exception:  # noqa: BLE001
    pass
results["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
results["elapsed_s"] = time.time() - T0
with open(OUT / "s3_results.json", "w") as f:
    json.dump(results, f, indent=1)

log("RESULTS")
for name, m in results["methods"].items():
    log(name, json.dumps(m.get("write_ms") if isinstance(m, dict) else m))
for name, v in results["visibility"].items():
    log("visibility", name, json.dumps({k: v.get(k) for k in ("same_frame", "lag1", "never", "ghost_at_old")}))
if results["leak"]:
    log("leak", results["leak"].get("method"), "rss", results["leak"].get("rss_mb"),
        "prims", results["leak"].get("prim_count"))
if results["real"] and "error" not in results["real"]:
    log("real", results["real"].get("readback_max_error_m"), results["real"].get("semantic_car_pixels"),
        results["real"].get("moves"))
log("wrote", OUT / "s3_results.json", "elapsed", results["elapsed_s"])

app.close()
