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
    /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/spikes/s3_pose_throughput.py

Use --quick for a small smoke run (20 vehicles) that exercises every code path.
"""
import argparse
import json
import platform
import subprocess
import sys
import time
from pathlib import Path

T0 = time.time()


def log(*a):
    print("[s3 %7.1fs]" % (time.time() - T0), *a, flush=True)


ROOT = Path(__file__).resolve().parents[4]
DEFAULT_OUT = ROOT / "out" / "spikes" / "s3"

ap = argparse.ArgumentParser()
ap.add_argument("--ticks", type=int, default=100, help="timed ticks per write method")
ap.add_argument("--leak-ticks", type=int, default=1000)
ap.add_argument("--real-count", type=int, default=50, help="instanceable references to the real vehicle prototype")
ap.add_argument("--real-kind", default="mini")
ap.add_argument("--try-combo-view-pi", action="store_true",
                help="run the XFormPrim+PointInstancer combo, which SIGSEGVs in Kit 106.5 (measured; see s3_report.md)")
ap.add_argument("--visibility-trials", type=int, default=4)
ap.add_argument("--out", default=str(DEFAULT_OUT))
ap.add_argument("--skip", default="", help="comma-separated method names to skip")
ap.add_argument("--quick", action="store_true", help="20 vehicles / 10 walkers / 3 ticks: API smoke run")
ap.add_argument("--no-render", action="store_true", help="write benchmark only (no product, no visibility, no leak render)")
ap.add_argument("--no-leak", action="store_true")
ap.add_argument("--no-visibility", action="store_true")
ap.add_argument("--no-real", action="store_true")
args = ap.parse_args()

if args.quick:
    args.ticks = min(args.ticks, 3)
    args.leak_ticks = min(args.leak_ticks, 5)
    args.real_count = min(args.real_count, 3)
    args.visibility_trials = min(args.visibility_trials, 2)
if args.no_render:
    args.no_visibility = True
    args.no_leak = True

OUT = Path(args.out)
OUT.mkdir(parents=True, exist_ok=True)
SKIP = {s.strip() for s in args.skip.split(",") if s.strip()}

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
cam.AddTransformOp().Set(
    Gf.Matrix4d().SetLookAt(Gf.Vec3d(*CAM_EYE), Gf.Vec3d(*CAM_AT), Gf.Vec3d(0, 1, 0)).GetInverse()
)


# Camera projection (matches S1's measured pinhole: fx = focal * W / horizontalAperture, fy = fx) ---------------
def _cam_basis():
    eye = np.array(CAM_EYE, dtype=np.float64)
    at = np.array(CAM_AT, dtype=np.float64)
    f = at - eye
    f /= np.linalg.norm(f)
    up = np.array([0.0, 1.0, 0.0])
    r = np.cross(f, up)
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    return eye, f, r, u


_CAM = _cam_basis()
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


def build_real_pool():
    """50 instanceable references to the real vehicle prototype (ground-origin ATRK frame)."""
    mini = ROOT / "out" / "usd" / "vehicles" / ("%s.usda" % args.real_kind)
    if not mini.exists():
        log("real prototype missing, skipping:", mini)
        return
    UsdGeom.Xform.Define(stage, "/World/Real")
    for i in range(args.real_count):
        p = "/World/Real/V%04d" % i
        x = UsdGeom.Xform.Define(stage, p)
        x.GetPrim().GetReferences().AddReference(str(mini))
        x.GetPrim().SetInstanceable(True)
        add_sem(x.GetPrim(), "car")
        REAL_PATHS.append(p)
    UsdGeom.Imageable(stage.GetPrimAtPath("/World/Real")).MakeInvisible()
    log("built /World/Real:", len(REAL_PATHS), "instanceable refs to", mini)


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

# Real reference warm-up: the mini prototype's textured materials are a separate PSO set; place the 50 refs and show
# them during the initial warm-up so the first sight of the real fleet does not pay a cold compile inside the probe.
if FABRIC and REAL_PATHS:
    try:
        _ustage = UUsd.Stage.Attach(ctx.get_stage_id())
        _cols = min(10, len(REAL_PATHS))
        for _i, _p in enumerate(REAL_PATHS):
            _prim = _ustage.GetPrimAtPath(USdf.Path(_p))
            _attr = URt.Xformable(_prim).CreateLocalMatrixAttr()
            _pos = np.array([((_i % _cols) - (_cols - 1) / 2.0) * 9.0, 0.0,
                             -60.0 - (_i // _cols) * 8.0], dtype=np.float64)
            _m = _trans_rows(np.asarray([_pos]))[0]
            _attr.Set(UGf.Matrix4d(*[float(x) for x in _m.reshape(-1)]))
        UsdGeom.Imageable(stage.GetPrimAtPath("/World/Real")).MakeVisible()
        log("real pool placed and shown for warm-up", len(REAL_PATHS))
    except Exception as exc:  # noqa: BLE001
        log("real warm-up placement failed", repr(exc))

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
    "Real": ["/World/Real"],
}
ALL_GROUPS = list(VIS_ROOTS)
# Every path visibility may have been authored on; hiding them clears stale overrides before a new isolation.
ALL_HIDE = sorted({p for paths in VIS_ROOTS.values() for p in paths} |
                  {"/World/U", "/World/F", "/World/P", "/World/Real"})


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
results["best"] = best
results["visible_methods"] = sorted(visible)
log("best method by write p95 (visible only):", best, cands[:4])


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


if not args.no_leak and best is not None:
    fn = writer_for(best)
    isolate_for(best)
    leak_ticks = args.leak_ticks
    capped = None
    p50 = results["methods"][best]["write_ms"]["p50"]
    if p50 > 20.0 and leak_ticks > 100:
        capped = "write p50 %.1f ms > 20 ms: %d ticks instead of %d" % (p50, 100, leak_ticks)
        leak_ticks = 100
    leak = {"method": best, "ticks_requested": args.leak_ticks, "ticks": leak_ticks, "capped": capped,
            "render": RENDER, "rss_mb": [], "prim_count": [], "gpu_mb": [], "write_ms": [], "tick_ms": []}
    results["leak"] = leak
    log("leak check", best, leak_ticks, "ticks", capped or "")
    fn(make_poses(0))
    leak["rss_mb"].append([0, rss_mb()])
    leak["prim_count"].append([0, prim_count()])
    leak["gpu_mb"].append([0, gpu_mb()])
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
        if (k + 1) % 100 == 0:
            leak["rss_mb"].append([k + 1, rss_mb()])
            leak["prim_count"].append([k + 1, prim_count()])
            leak["gpu_mb"].append([k + 1, gpu_mb()])
            log("leak", k + 1, "rss", leak["rss_mb"][-1][1], "prims", leak["prim_count"][-1][1],
                "write p50", summarize(leak["write_ms"][-100:])["p50"],
                "tick p50", summarize(leak["tick_ms"][-100:])["p50"])
    leak["write_ms"] = summarize(leak["write_ms"])
    leak["tick_ms"] = summarize(leak["tick_ms"])

# Real instanceable references ---------------------------------------------------------------------------------------
if not args.no_real and REAL_PATHS and best is not None and RENDER:
    log("real prototype check", args.real_kind, len(REAL_PATHS), "refs, method", best)
    try:
        isolate(["Real"])
        # An instanceable reference root has its meshes in descendants. _world* attributes do NOT propagate to
        # descendants (Kit 106 doc), so the hierarchy-correct write is omni:fabric:localMatrix (the root's parent
        # /World/Real is identity, so local == world here).
        ustage = UUsd.Stage.Attach(ctx.get_stage_id())
        real_attrs = {}
        for p in REAL_PATHS:
            prim = ustage.GetPrimAtPath(USdf.Path(p))
            real_attrs[p] = URt.Xformable(prim).CreateLocalMatrixAttr()  # OmniHydra _localMatrix (hierarchy)

        def set_local(path, pos, yaw=0.0):
            m = (_rot_rows(np.asarray([np.array([np.cos(yaw * 0.5), 0.0, np.sin(yaw * 0.5), 0.0])]))
                 @ _trans_rows(np.asarray([pos], dtype=np.float64)))[0]
            real_attrs[path].Set(UGf.Matrix4d(*[float(x) for x in m.reshape(-1)]))

        # 10 columns x 5 rows on the ground, z -60..-100 (in view), reference roots are ground-origin
        n = len(REAL_PATHS)
        cols = min(10, n)
        base = np.array(
            [[((i % cols) - (cols - 1) / 2.0) * 9.0, 0.0, -60.0 - (i // cols) * 8.0] for i in range(n)],
            dtype=np.float64,
        )
        for i, pos in enumerate(base):
            set_local(REAL_PATHS[i], pos)
        # first sight of the reference's materials compiles shaders; give it a few seconds before probing depth
        for _ in range(15):
            step_frame()

        def depth_at(p):
            px, py, z = project(p)
            if not (0 <= px < RES[0] and 0 <= py < RES[1]):
                return None, None, z
            d = depth_data()
            x0, x1 = max(0, int(px) - 2), min(RES[0], int(px) + 3)
            y0, y1 = max(0, int(py) - 2), min(RES[1], int(py) + 3)
            patch = d[y0:y1, x0:x1]
            finite = patch[np.isfinite(patch)]
            return (float(np.median(finite)) if len(finite) else None), (px, py), z

        def probe(p):
            got, px, rayz = depth_at(p)
            ground = None
            if got is not None:
                eye, f, r, u = _CAM
                x = (px[0] - RES[0] / 2.0) / FX
                y = -(px[1] - RES[1] / 2.0) / FX
                d = f + x * r + y * u
                d /= np.linalg.norm(d)
                ground = float(-eye[1] / d[1])
            return {"at": [float(p[0]), 0.0, float(p[2])], "pixel": [round(float(px[0]), 1), round(float(px[1]), 1)]
                    if px else None, "ray_depth": rayz, "depth_median": got, "ground_depth": ground,
                    "vehicle_present": (got is not None and abs(got - rayz) < 2.0),
                    "ground_present": (got is not None and ground is not None and abs(got - ground) < 2.0)}

        old = base[0].copy()
        new = np.array([0.0, 0.0, 0.0])  # 60 m from the old spot, outside the parked grid
        check = {"moves": [], "write_path": "OmniHydra _localMatrix on the reference root (hierarchy; _world* attrs do not move descendants)"}
        # read the local matrices back from Fabric and compare translations with the requested grid
        rerr = []
        for i, pos in enumerate(base):
            t = real_attrs[REAL_PATHS[i]].Get().ExtractTranslation()
            rerr.append(float(np.linalg.norm(np.array([t[0], t[1], t[2]]) - pos)))
        check["readback_max_error_m"] = max(rerr)
        check["readback_mean_error_m"] = float(np.mean(rerr))
        try:
            _t = UsdGeom.Xformable(stage.GetPrimAtPath(REAL_PATHS[0])).ComputeLocalToWorldTransform(
                Usd.TimeCode.Default()).ExtractTranslation()
            check["usd_ground_truth_v0"] = [float(_t[0]), float(_t[1]), float(_t[2])]
        except Exception as exc:  # noqa: BLE001
            check["usd_ground_truth_v0"] = "error: %r" % (exc,)
        # move vehicle 0 between two spots; retry the depth probe for up to 15 frames (first frame compiles shaders)
        for target in (old, new):
            set_local(REAL_PATHS[0], target)
            steps = 0
            res = None
            for _ in range(15):
                step_frame()
                steps += 1
                res = probe(np.array([target[0], 0.8, target[2]]))
                if res["vehicle_present"]:
                    break
            res["frames_after_write"] = steps
            res["other_spot"] = probe(np.array([(new if target is old else old)[0], 0.8,
                                                (new if target is old else old)[2]]))
            check["moves"].append(res)
            log("real move", res)
        # hierarchy pitfall: a _worldPosition on the reference root must NOT move its descendant meshes
        root = ustage.GetPrimAtPath(USdf.Path(REAL_PATHS[0]))
        rxf = URt.Xformable(root)
        rxf.CreateWorldPositionAttr(UGf.Vec3d(0.0, 0.0, 0.0))
        rxf.CreateWorldOrientationAttr(UGf.Quatf(1.0, 0.0, 0.0, 0.0))
        for _ in range(2):
            step_frame()
        at_world = probe(np.array([0.0, 0.8, 0.0]))
        at_local = probe(np.array([new[0], 0.8, new[2]]))
        check["world_attr_on_root_moves_descendants"] = bool(at_world["vehicle_present"])
        check["world_attr_probe_at_world_target"] = at_world
        check["world_attr_probe_at_local_target"] = at_local
        # semantic check: are labels on instanceable reference roots visible to Replicator? (S2 layout C says no)
        sem = sem_data()
        m = semantic_mask_for(sem, "car")
        check["semantic_car_pixels"] = int(m.sum()) if m is not None else None
        results["real"] = check
        log("real check", json.dumps({k: v for k, v in check.items() if k not in ("moves", "world_attr_probe_at_world_target", "world_attr_probe_at_local_target")}))
    except Exception as exc:  # noqa: BLE001
        results["real"] = {"error": repr(exc)}
        log("real check FAILED", repr(exc))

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
