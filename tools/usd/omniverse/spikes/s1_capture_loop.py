"""Spike S1 (docs-vitepress/specs/omniverse-renderer-proposal.md section 8.1): synchronous Replicator capture loop, headless.

Run inside the Isaac Sim 4.5 container (repo mounted at /workspace/valdrada), from the repo root:

    docker run --rm --name s1spike --runtime nvidia --ipc host --pid host --shm-size 8g \
      -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \
      -v "$PWD":/workspace/valdrada -v valdrada-omniverse_omni-cache:/opt/ov \
      --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \
      /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/spikes/s1_capture_loop.py

(`--pid host` lets nvidia-smi attribute GPU memory to this process.) Writes out/spikes/s1/results.json, a log, and sample
frames. What it does: one tile (2_-6 + trees + furniture) under /World/Tiles/T2_n6, the sun and a Kit-created dome with the
sky EXR, 300 referenced vehicle prototypes under /Sim/Vehicles moved every tick in one Sdf.ChangeBlock, a camera moved
every tick, a magenta marker cube teleported every tick (frame identity and ghosting) and nine camera-facing probe quads
(projection check against K). Per rt_subframes and anti-aliasing mode it times 100 ticks of: apply state, step, readback,
conversion. Then a second render product (both rendered by one step, and toggled one after the other), camera cuts,
an aperture check and an rgb-only output set.
"""
import argparse
import inspect
import json
import os
import random
import subprocess
import sys
import time
import traceback
import xml.etree.ElementTree as ET

ap = argparse.ArgumentParser()
ap.add_argument("--repo", default="/workspace/valdrada")
ap.add_argument("--out", default=None, help="default <repo>/out/spikes/s1")
ap.add_argument("--ticks", type=int, default=100)
ap.add_argument("--warm", type=int, default=5, help="unmeasured ticks after each configuration change")
ap.add_argument("--subframes", default="0,1,2,4")
ap.add_argument("--aa", default="default,0", help="anti-aliasing modes for /rtx/post/aa/op; 'default' keeps Kit's")
ap.add_argument("--vehicles", type=int, default=300)
ap.add_argument("--no-scene", action="store_true", help="skip the tile (debug)")
ap.add_argument("--quick", action="store_true", help="debug: few ticks, one configuration")
ap.add_argument("--only", default="all", help="'dlss' runs the DLSS/AA label comparison only")
ap.add_argument("--skip-sweep", action="store_true", help="skip the rt_subframes/AA timing sweep (already measured)")
ap.add_argument("--start-delay", type=float, default=0.0)
args = ap.parse_args()
if args.quick:
    args.ticks, args.warm, args.subframes, args.aa = 10, 2, "1", "default"

if args.start_delay > 0:
    time.sleep(args.start_delay)

OUT = args.out or os.path.join(args.repo, "out/spikes/s1")
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "s1_log.txt"), "w")


def log(*a):
    s = " ".join(str(x) for x in a)
    print("[s1]", s, flush=True)
    LOG.write(s + "\n")
    LOG.flush()


import faulthandler  # noqa: E402

HANG = open(os.path.join(OUT, "s1_hang.txt"), "w")
faulthandler.dump_traceback_later(180, repeat=True, file=HANG)  # any hang shows its stack in s1_hang.txt


T_PROC0 = time.perf_counter()
from isaacsim import SimulationApp  # noqa: E402

# create_new_stage=False: with True (the default) the headless SimulationApp hangs in its viewport wait before returning
log("starting SimulationApp")
simulation_app = SimulationApp({"headless": True, "width": 1280, "height": 720, "create_new_stage": False})
T_APP = time.perf_counter() - T_PROC0
log("SimulationApp ready after %.1f s" % T_APP)

import carb.settings  # noqa: E402
import numpy as np  # noqa: E402
import omni.kit.app  # noqa: E402
import omni.kit.commands  # noqa: E402
import omni.replicator.core as rep  # noqa: E402
import omni.usd  # noqa: E402
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade, Vt  # noqa: E402

OUT = args.out or os.path.join(args.repo, "out/spikes/s1")
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "s1_log.txt"), "a")
RES = {"argv": sys.argv, "startup_s": {"simulation_app": T_APP}}
W, H = 1280, 720


def save():
    with open(os.path.join(OUT, "results.json"), "w") as f:
        json.dump(RES, f, indent=1, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o))


try:
    from PIL import Image
except Exception:  # noqa: BLE001
    Image = None

app = omni.kit.app.get_app()
cs = carb.settings.get_settings()
ctx = omni.usd.get_context()

# ---------------------------------------------------------------- settings / API facts
SETTINGS = ["/rtx/post/aa/op", "/rtx/post/dlss/execMode", "/app/asyncRendering", "/app/asyncRenderingLowLatency",
            "/omni/replicator/asyncRendering", "/omni/replicator/RTSubframes", "/omni/replicator/captureOnPlay",
            "/rtx/rendermode", "/rtx/materialDb/syncLoads", "/rtx/hydra/materialSyncLoads", "/omni.kit.plugin/syncUsdLoads",
            "/rtx/post/motionblur/enabled", "/rtx/post/tonemap/op", "/rtx-transient/resourcemanager/texturestreaming/async",
            "/app/renderer/skipWhileMinimized", "/app/hydraEngine/waitIdle", "/exts/omni.replicator.core/RTSubframes"]
RES["settings_at_start"] = {k: cs.get(k) for k in SETTINGS}
api = {}
for name in ("step", "step_async", "wait_until_complete", "set_capture_on_play", "run_until_complete"):
    fn = getattr(rep.orchestrator, name, None)
    try:
        api["rep.orchestrator." + name] = str(inspect.signature(fn)) if fn else None
    except Exception as e:  # noqa: BLE001
        api["rep.orchestrator." + name] = "uninspectable: %r" % e
try:
    api["rep.create.render_product"] = str(inspect.signature(rep.create.render_product))
except Exception as e:  # noqa: BLE001
    api["rep.create.render_product"] = repr(e)
try:
    api["replicator_version"] = omni.kit.app.get_app().get_extension_manager().get_enabled_extension_id("omni.replicator.core")
except Exception as e:  # noqa: BLE001
    api["replicator_version"] = repr(e)
RES["api"] = api
log("api", json.dumps(api, indent=1))
log("settings", RES["settings_at_start"])
try:
    rep.orchestrator.set_capture_on_play(False)
    RES["capture_on_play_off"] = "rep.orchestrator.set_capture_on_play(False)"
except Exception as e:  # noqa: BLE001
    cs.set("/omni/replicator/captureOnPlay", False)
    RES["capture_on_play_off"] = "setting /omni/replicator/captureOnPlay (set_capture_on_play failed: %r)" % e


def gpu_mem():
    """Own process GPU memory (MiB) and the device total, from nvidia-smi's XML (needs --pid host)."""
    try:
        x = subprocess.run(["nvidia-smi", "-q", "-x"], capture_output=True, text=True, timeout=30).stdout
        g = ET.fromstring(x).find("gpu")
        used = int(g.find("fb_memory_usage/used").text.split()[0])
        mine = None
        for p in g.findall("processes/process_info"):
            if int(p.find("pid").text) == os.getpid():
                mine = int(p.find("used_memory").text.split()[0])
        return {"device_used_mib": used, "process_mib": mine}
    except Exception as e:  # noqa: BLE001
        return {"error": repr(e)}


def rss_gb():
    try:
        for line in open("/proc/self/status"):
            if line.startswith("VmRSS"):
                return round(int(line.split()[1]) / 1e6, 2)
    except Exception:  # noqa: BLE001
        return None


def updates(n):
    for _ in range(n):
        simulation_app.update()


# ---------------------------------------------------------------- stage
t = time.perf_counter()
log("new_stage")
ctx.new_stage()
updates(2)
stage = ctx.get_stage()
log("stage created", stage)
UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
UsdGeom.SetStageMetersPerUnit(stage, 1.0)
UsdGeom.Xform.Define(stage, "/World")
stage.SetDefaultPrim(stage.GetPrimAtPath("/World"))
USD = os.path.join(args.repo, "out/usd")
if not args.no_scene:
    tile = UsdGeom.Xform.Define(stage, "/World/Tiles/T2_n6")
    tile.AddTranslateOp().Set(Gf.Vec3d(1024, 0, -3072))
    tile.GetPrim().GetReferences().AddReference(os.path.join(USD, "city/2_-6.usda"))
    for name, sub in (("Trees", "trees"), ("Furniture", "furn")):
        p = stage.OverridePrim("/World/Tiles/T2_n6/" + name)
        p.GetReferences().AddReference(os.path.join(USD, sub, "2_-6.usda"))
    log("tile authored")

# lights as load_scene.py setup_look: sun from scene.usda, dome created by Kit with the sky EXR
sun = UsdLux.DistantLight.Define(stage, "/Sun")
sun.AddRotateXYZOp().Set(Gf.Vec3f(-50, 30, 0))
sun.CreateIntensityAttr(3.0)
sun.CreateExposureAttr(8.3)
sun.CreateAngleAttr(1.2)
sun.CreateColorAttr(Gf.Vec3f(1.0, 0.92, 0.80))
omni.kit.commands.execute("CreatePrim", prim_type="DomeLight", prim_path="/Env", attributes={"inputs:intensity": 1500.0})
dome = UsdLux.DomeLight(stage.GetPrimAtPath("/Env"))
SKY = os.path.join(USD, "sky/partly_cloudy_clamped.exr")
if os.path.exists(SKY):
    dome.GetTextureFileAttr().Set(Sdf.AssetPath(SKY))
    dome.GetTextureFormatAttr().Set("latlong")
dome.GetColorAttr().Set(Gf.Vec3f(1.0, 0.93, 0.82))
cs.set("/rtx/post/tonemap/op", 6)
cs.set("/rtx/ambientOcclusion/enabled", True)
cs.set("/rtx/ambientOcclusion/rayLength", 150.0)
cs.set("/rtx/fog/enabled", False)


log("importing semantics utils")
from isaacsim.core.utils.semantics import add_update_semantics  # noqa: E402


def set_class(prim, label):
    add_update_semantics(prim, label, type_label="class")


log("semantics utils imported")


def material(path, rgb, emissive=None):
    m = UsdShade.Material.Define(stage, path)
    s = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    s.CreateIdAttr("UsdPreviewSurface")
    s.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*rgb))
    s.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.8)
    if emissive:
        s.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emissive))
    m.CreateSurfaceOutput().ConnectToSource(s.ConnectableAPI(), "surface")
    return m


def bind(prim, m):
    UsdShade.MaterialBindingAPI.Apply(prim).Bind(m)


LANE_X = None

# vehicles: prototypes referenced (instanceable) under /Sim/Vehicles/V<i>, translate + rotateY ops
models = sorted(f for f in os.listdir(os.path.join(USD, "models")) if f.endswith(".usda"))
veh_t, veh_r = [], []
UsdGeom.Scope.Define(stage, "/Sim")
for i in range(args.vehicles):
    x = UsdGeom.Xform.Define(stage, "/Sim/Vehicles/V%d" % i)
    x.GetPrim().GetReferences().AddReference(os.path.join(USD, "models", models[i % len(models)]))
    x.GetPrim().SetInstanceable(True)
    veh_t.append(x.AddTranslateOp().GetAttr())
    veh_r.append(x.AddRotateYOp().GetAttr())
    set_class(x.GetPrim(), "car")
    if i % 50 == 0:
        log("vehicles", i, round(time.perf_counter() - t, 1))
RES["vehicle_models"] = models
log("vehicles authored", len(models))

# cameras: fov_y 55 deg, square pixels, apertures consistent with 1280 x 720
FOV_Y = 55.0
H_AP = 20.955
V_AP = H_AP * H / W
FOCAL = V_AP / 2 / np.tan(np.radians(FOV_Y) / 2)
FX, FY, CX, CY = W * FOCAL / H_AP, H * FOCAL / V_AP, W / 2, H / 2
cams = {}
for name in ("Cam1", "Cam2"):
    c = UsdGeom.Camera.Define(stage, "/Sim/" + name)
    c.CreateFocalLengthAttr(FOCAL)
    c.CreateHorizontalApertureAttr(H_AP)
    c.CreateVerticalApertureAttr(V_AP)
    c.CreateHorizontalApertureOffsetAttr(0.0)
    c.CreateVerticalApertureOffsetAttr(0.0)
    c.CreateClippingRangeAttr(Gf.Vec2f(0.1, 5000))
    c.CreateProjectionAttr("perspective")
    cams[name] = {"cam": c, "xf": c.AddTransformOp().GetAttr()}
RES["camera"] = {"fov_y_deg": FOV_Y, "focal": FOCAL, "h_aperture": H_AP, "v_aperture": V_AP,
                 "K": [[FX, 0, CX], [0, FY, CY], [0, 0, 1]], "pixel_convention": "pixel (i, j) covers [i, i+1); centre i+0.5"}

# markers: 3 m magenta emissive cubes, one per camera, teleported every tick
mag = material("/Sim/Looks/Magenta", (1, 0, 1), emissive=(1, 0, 1))
grey = material("/Sim/Looks/Grey", (0.5, 0.5, 0.5))
markers = {}
for name, cls in (("Marker1", "marker"), ("Marker2", "marker2")):
    cube = UsdGeom.Cube.Define(stage, "/Sim/" + name)
    cube.CreateSizeAttr(3.0)
    bind(cube.GetPrim(), mag)
    set_class(cube.GetPrim(), cls)
    markers[name] = cube.AddTranslateOp().GetAttr()

# probes: 9 camera-facing quads (plane parallel to the image plane: the projection of the rectangle is exact)
# probes: unit camera-facing quads scaled per tick to ~40 x 25 px (PW = 0.058 m per metre of depth)
PW, PH = 1.0, 0.62
PROBE_M_PER_M = 0.058
probes = []
for j in range(9):
    m = UsdGeom.Mesh.Define(stage, "/Sim/Probes/P%d" % j)
    m.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(-PW / 2, -PH / 2, 0), Gf.Vec3f(PW / 2, -PH / 2, 0),
                                       Gf.Vec3f(PW / 2, PH / 2, 0), Gf.Vec3f(-PW / 2, PH / 2, 0)]))
    m.CreateFaceVertexCountsAttr([4])
    m.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    m.CreateDoubleSidedAttr(True)
    m.CreateExtentAttr([Gf.Vec3f(-PW / 2, -PH / 2, 0), Gf.Vec3f(PW / 2, PH / 2, 0)])
    bind(m.GetPrim(), grey)
    set_class(m.GetPrim(), "probe%d" % j)
    probes.append(m.AddTransformOp().GetAttr())

RES["startup_s"]["stage_authored"] = time.perf_counter() - t
t = time.perf_counter()
try:
    from isaacsim.core.utils.stage import is_stage_loading
except Exception:  # noqa: BLE001
    is_stage_loading = None
n = 0
while n < 3000:
    simulation_app.update()
    n += 1
    if n % 20 == 0:
        log("loading update", n, "loading=%s" % (is_stage_loading() if is_stage_loading else "?"))
    if n > 20 and (is_stage_loading is None or not is_stage_loading()):
        break
RES["startup_s"]["stage_loaded"] = time.perf_counter() - t
RES["startup_s"]["stage_loaded_updates"] = n
log("stage loaded after %d updates, %.1f s, rss %s GB" % (n, time.perf_counter() - t, rss_gb()))

# road centreline per local z (from the tile's Asphalt soup): the vehicle band follows the street
RES["tile_children"] = [c.GetName() for c in stage.GetPrimAtPath("/World/Tiles/T2_n6").GetChildren()]
try:
    a = stage.GetPrimAtPath("/World/Tiles/T2_n6/Ground/Asphalt").GetAttribute("points") if not args.no_scene else None
    if a and a.Get():
        P = np.array(a.Get())
        zs = np.arange(0.0, 513.0, 2.0)
        xc = np.full(len(zs), np.nan)
        for k, z0 in enumerate(zs):
            m = np.abs(P[:, 2] - z0) < 2.5
            if m.sum() >= 3:
                xc[k] = float(np.median(P[m, 0]))
        ok = np.isfinite(xc)
        if ok.any():
            idx = np.arange(len(zs))
            xc = np.interp(idx, idx[ok], xc[ok])
            xc = np.convolve(np.pad(xc, 4, mode="edge"), np.ones(9) / 9, "valid")
            LANE_X = xc
            RES["road_centerline_local_x"] = {"z_step": 2.0, "n": int(len(xc)),
                                              "min": round(float(xc.min()), 2), "max": round(float(xc.max()), 2),
                                              "median": round(float(np.median(xc)), 2)}
except Exception:  # noqa: BLE001
    log("road centreline failed: " + traceback.format_exc())
log("road centreline", RES.get("road_centerline_local_x"), "tile children", RES["tile_children"])


# the headless app still has a viewport with its own render product: stop it rendering
try:
    from omni.kit.viewport.utility import get_active_viewport
    vp = get_active_viewport()
    RES["viewport"] = {"exists": vp is not None, "render_product": getattr(vp, "render_product_path", None)}
    if vp is not None:
        vp.updates_enabled = False
        RES["viewport"]["updates_enabled_set_false"] = True
except Exception as e:  # noqa: BLE001
    RES["viewport"] = {"error": repr(e)}
updates(30)
RES["mem"] = {"before_rp": {**gpu_mem(), "rss_gb": rss_gb()}}
save()

# ---------------------------------------------------------------- poses
CLASS_NAMES = ["unlabeled", "sky", "building", "road", "sidewalk", "curb", "road_marking", "crosswalk",
               "lane_marking_yellow", "bike_lane", "bus_lane", "gutter", "detectable_warning", "plaza", "footpath",
               "terrain", "grass", "vegetation", "water", "car", "bus", "truck", "bicycle", "pedestrian",
               "traffic_signal", "pedestrian_signal", "street_sign", "street_light", "hydrant", "street_furniture",
               "bus_shelter", "subway_entrance", "scaffold", "building_appurtenance", "roof_structure", "bridge",
               "rail_track"]
CLASS_ID = {n: i for i, n in enumerate(CLASS_NAMES)}
CLASS_ID.update({"marker": 200, "marker2": 210, **{"probe%d" % j: 201 + j for j in range(9)}})


def rot_y(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def rot_x(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def row_matrix(Rc, pos):
    M = np.eye(4)
    M[:3, :3] = Rc.T
    M[3, :3] = pos
    return M


def gf(M):
    return Gf.Matrix4d(*[float(v) for v in M.ravel()])


def cam_pose(name, g):
    """Camera row matrix for global tick g.

    Aerial over the tile (x 1024..1536, z -3072..-2560): Cam1 at 150 m looking north-down (pitch -40 deg) and
    drifting north at 0.5 m/tick, yaw jitter +/-6 deg; Cam2 at 130 m looking south-down from the other side. An
    aerial view keeps the markers and probes above the roofs, so no building can swallow the frame (a street-level
    camera drove inside buildings and produced single-surface frames).
    """
    rng = np.random.default_rng(1000 + g)
    if name == "Cam1":
        pos = np.array([1339.0, 150.0, -2560.0 - (0.5 * g) % 500])
        yaw = np.radians(rng.uniform(-6, 6))
        pitch = -40.0
    else:
        pos = np.array([1139.0, 130.0, -3060.0 + (0.5 * g) % 500])
        yaw = np.radians(180 + rng.uniform(-6, 6))
        pitch = -45.0
    Rc = rot_y(yaw) @ rot_x(np.radians(pitch))
    return row_matrix(Rc, pos), Rc, pos


def back_project(Rc, pos, u, v, d):
    pc = np.array([(u - CX) / FX * d, -(v - CY) / FY * d, -d])
    return Rc @ pc + pos


def project(M, pw, K=None):
    fx, fy, cx, cy = K or (FX, FY, CX, CY)
    pc = np.append(pw, 1.0) @ np.linalg.inv(M)
    if pc[2] > -0.05:
        return None
    return np.array([cx + fx * pc[0] / -pc[2], cy - fy * pc[1] / -pc[2]]), -pc[2]


HIST = {}  # global tick -> state written


def write_state(g):
    rng = np.random.default_rng(g)
    st = {"cam": {}, "marker": {}, "probes": []}
    with Sdf.ChangeBlock():
        for i in range(args.vehicles):
            lane = i % 6
            north = lane < 3
            s0 = (i // 6) * 10.0 + lane * 1.7
            z = -2565.0 - ((s0 + 1.0 * g) % 500) if north else -3065.0 + ((s0 + 1.0 * g) % 500)
            xc = float(np.median(LANE_X)) if LANE_X is not None else 315.0
            x = 1024.0 + xc + (lane - 2.5) * 2.2
            veh_t[i].Set(Gf.Vec3d(x, 3.24, z))
            veh_r[i].Set(float((90 if north else -90) + 3 * np.sin(0.3 * g + i)))
        for name, mk in (("Cam1", "Marker1"), ("Cam2", "Marker2")):
            M, Rc, pos = cam_pose(name, g)
            cams[name]["xf"].Set(gf(M))
            u, v, d = rng.uniform(0.35, 0.65) * W, rng.uniform(0.35, 0.65) * H, rng.uniform(40, 90)
            pw = back_project(Rc, pos, u, v, d)
            markers[mk].Set(Gf.Vec3d(*pw))
            st["cam"][name] = M
            st["marker"][mk] = pw
        M, Rc, pos = st["cam"]["Cam1"], *cam_pose("Cam1", g)[1:]
        for j in range(9):
            u = (0.2 + 0.3 * (j % 3)) * W + rng.uniform(-20, 20)
            v = (0.25 + 0.25 * (j // 3)) * H + rng.uniform(-20, 20)
            d = rng.uniform(40, 90)
            pw = back_project(Rc, pos, u, v, d)
            M = row_matrix(Rc, pw)
            M[:3, :3] *= PROBE_M_PER_M * d
            probes[j].Set(gf(M))
            st["probes"].append((u, v, d * PROBE_M_PER_M * PW, d))
    HIST[g] = st
    return st


# ---------------------------------------------------------------- render products and annotators
step_sig = inspect.signature(rep.orchestrator.step).parameters
STEP_KW = {}
if "delta_time" in step_sig:
    STEP_KW["delta_time"] = 0.0
if "pause_timeline" in step_sig:
    STEP_KW["pause_timeline"] = True
RES["step_kwargs_used"] = dict(STEP_KW)


def step(k):
    if k is None:
        rep.orchestrator.step(**STEP_KW)
    else:
        rep.orchestrator.step(rt_subframes=k, **STEP_KW)


def make_rp(cam):
    t0 = time.perf_counter()
    rp = rep.create.render_product(cam, (W, H))
    return rp, time.perf_counter() - t0


def annotators(rp, instance=False):
    a = {"rgb": rep.AnnotatorRegistry.get_annotator("rgb"),
         "depth": rep.AnnotatorRegistry.get_annotator("distance_to_image_plane")}
    try:
        a["semantic"] = rep.AnnotatorRegistry.get_annotator(
            "semantic_segmentation", init_params={"colorize": False, "semanticTypes": ["class"]})
        RES["semantic_init_params"] = {"colorize": False, "semanticTypes": ["class"]}
    except Exception as e:  # noqa: BLE001
        a["semantic"] = rep.AnnotatorRegistry.get_annotator("semantic_segmentation", init_params={"colorize": False})
        RES["semantic_init_params"] = {"colorize": False, "semanticTypes_error": repr(e)}
    if instance:
        a["instance"] = rep.AnnotatorRegistry.get_annotator("instance_id_segmentation", init_params={"colorize": False})
    for x in a.values():
        x.attach(rp)
    return a


def describe(d):
    """Shape / dtype / keys of an annotator return value (for the report)."""
    if isinstance(d, dict):
        out = {}
        for k, v in d.items():
            if k == "info" and isinstance(v, dict):
                out["info"] = {ik: (type(iv).__name__ if not hasattr(iv, "shape") else "%s %s" % (iv.shape, iv.dtype))
                               for ik, iv in v.items()}
                for ik in ("idToLabels", "idToSemantics"):
                    if ik in v:
                        out["info_" + ik + "_sample"] = dict(list(v[ik].items())[:12])
            else:
                out[k] = "%s %s" % (getattr(v, "shape", None), getattr(v, "dtype", type(v).__name__))
        return out
    return "%s %s" % (getattr(d, "shape", None), getattr(d, "dtype", type(d).__name__))


def valid(data):
    r = np.asarray(data["rgb"])
    return r.ndim == 3 and r.shape[0] == H and r.shape[1] == W and int(r[..., :3].max()) > 0


def read(a):
    return {k: v.get_data() for k, v in a.items()}


def names_all(info, key="idToLabels"):
    return {int(k): (v.get("class", "") if isinstance(v, dict) else str(v)) for k, v in info.get(key, {}).items()}


def lut_for(info, key="idToLabels"):
    lab = info.get(key, {})
    ids = [int(k) for k in lab]
    lut = np.zeros(max(ids + [0]) + 1, np.uint8)
    names = {}
    for k, v in lab.items():
        name = v.get("class", "") if isinstance(v, dict) else str(v)
        name = name.split(",")[0].strip()
        names[int(k)] = name
        if name == "BACKGROUND":
            lut[int(k)] = 1
        else:
            lut[int(k)] = min(255, CLASS_ID.get(name, 0))
    return lut, names


def convert(data, far=1000.0):
    """The protocol conversions: rgba8, depth_f32 (no hit -> far), class_u8."""
    out = {}
    if np.asarray(data["rgb"]).size == 0:
        return out, None
    rgb = np.ascontiguousarray(np.asarray(data["rgb"])[..., :4])
    rgb[..., 3] = 255
    out["rgba8"] = rgb.tobytes()
    d = np.asarray(data["depth"], dtype=np.float32)
    out["depth_f32"] = np.where(np.isfinite(d) & (d < far), d, np.float32(far)).astype("<f4").tobytes()
    sem = data["semantic"]
    lut, _ = lut_for(sem["info"])
    ids = np.asarray(sem["data"])
    ids = ids.reshape(H, W) if ids.size == H * W else ids
    cls = lut[np.minimum(ids, len(lut) - 1)]
    cls[(cls == 1) & ~(d < far)] = 1
    out["class_u8"] = cls.tobytes()
    if "instance" in data:
        out["instance_ids"] = np.asarray(data["instance"]["data"]).astype("<u4").tobytes()
    return out, cls


# ---------------------------------------------------------------- analysis (untimed)
def dilate(m, r):
    o = m.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            o |= np.roll(np.roll(m, dy, 0), dx, 1)
    return o


def centroid(mask):
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return np.array([xs.mean() + 0.5, ys.mean() + 0.5])


def lag_of(c, g, cam="Cam1", mk="Marker1"):
    """Which (camera lag a, object lag b) projection explains centroid c best."""
    if c is None:
        return None
    best = []
    for a in range(3):
        for b in range(3):
            if g - a not in HIST or g - b not in HIST:
                continue
            p = project(HIST[g - a]["cam"][cam], HIST[g - b]["marker"][mk])
            if p is None:
                continue
            best.append((float(np.linalg.norm(p[0] - c)), a, b))
    best.sort()
    if not best:
        return None
    d00 = [d for d, a, b in best if a == 0 and b == 0]
    return {"cam_lag": best[0][1], "obj_lag": best[0][2], "dist_px": best[0][0],
            "margin_px": best[1][0] - best[0][0] if len(best) > 1 else None,
            "d00_px": d00[0] if d00 else None}


def analyse(data, g, cam="Cam1", mk="Marker1", mkcls="marker", with_probes=True):
    r = {}
    sem = data["semantic"]
    ids = np.asarray(sem["data"]).reshape(H, W)
    lut, names = lut_for(sem["info"])
    cls = lut[np.minimum(ids, len(lut) - 1)]
    present = set(names.values())
    rgb = np.asarray(data["rgb"])[..., :3].astype(np.int16)
    mscore = np.minimum(rgb[..., 0], rgb[..., 2]) - rgb[..., 1]
    m_sem = cls == CLASS_ID[mkcls] if mkcls in present else np.zeros((H, W), bool)
    uc, cc = np.unique(cls, return_counts=True)
    r["largest_class_frac"] = round(float(cc.max() / cls.size), 3)
    r["n_classes"] = int(len(uc))
    r["ids_for_marker_class"] = [i for i, n in names.items() if n == mkcls]
    m_rgb = mscore > 90
    r["marker_px_sem"] = int(m_sem.sum())
    r["marker_px_rgb"] = int(m_rgb.sum())
    r["lag_sem"] = lag_of(centroid(m_sem), g, cam, mk)
    r["lag_rgb"] = lag_of(centroid(m_rgb), g, cam, mk)
    if "instance" in data:
        inst = np.asarray(data["instance"]["data"]).reshape(H, W)
        i2l = data["instance"]["info"].get("idToLabels", {})
        mids = [int(k) for k, v in i2l.items() if str(v).startswith("/Sim/" + mk)]
        r["lag_instance"] = lag_of(centroid(np.isin(inst, mids)), g, cam, mk) if mids else None
    if r["marker_px_sem"]:
        dm = dilate(m_sem, 3)
        r["ghost_strong_px"] = int((m_rgb & ~dm).sum())
        r["ghost_faint_px"] = int(((mscore > 30) & ~dm).sum())
        r["ghost_ratio"] = r["ghost_faint_px"] / r["marker_px_sem"]
        r["iou_rgb_sem"] = float((m_rgb & m_sem).sum() / max(1, (m_rgb | m_sem).sum()))
    if not with_probes:
        return r
    d = np.asarray(data["depth"]).reshape(H, W)
    errs, depth_state = [], []
    st, prev = HIST[g], HIST.get(g - 1)
    for j, (u, v, wm, dw) in enumerate(st["probes"]):
        name = "probe%d" % j
        if name not in present:
            continue
        m = cls == CLASS_ID[name]
        cnt = int(m.sum())
        exp = (FX * wm / dw) * (FY * 0.62 * wm / dw)  # wm: quad width in metres, dw: its depth along the optical axis
        ys, xs = np.nonzero(m)
        if cnt == 0 or cnt < 0.93 * exp or cnt > 1.07 * exp or xs.min() == 0 or ys.min() == 0 or xs.max() == W - 1 or ys.max() == H - 1:
            continue
        c = np.array([xs.mean() + 0.5, ys.mean() + 0.5])
        bb = np.array([(xs.min() + xs.max() + 1) / 2, (ys.min() + ys.max() + 1) / 2])
        errs.append([c[0] - u, c[1] - v, bb[0] - u, bb[1] - v, cnt / exp])
        core = np.zeros((H, W), bool)
        hw, hh = 0.3 * FX * wm / dw, 0.3 * FY * 0.62 * wm / dw
        core[int(v - hh):int(v + hh), int(u - hw):int(u + hw)] = True
        med = float(np.median(d[core]))
        tag = "cur" if abs(med - dw) < 0.05 else ("prev" if prev and abs(med - prev["probes"][j][3]) < 0.05 else "other")
        depth_state.append(tag)
        r.setdefault("probe_w_m", []).append(round(wm, 2))
    r["probe_err"] = errs
    r["probe_depth"] = depth_state
    return r


def summarise(rows):
    s = {}
    for key in ("apply_ms", "step_ms", "read_ms", "conv_ms", "total_ms"):
        v = np.array([x[key] for x in rows if key in x])
        if len(v):
            s[key] = {"p50": round(float(np.percentile(v, 50)), 2), "p95": round(float(np.percentile(v, 95)), 2),
                      "mean": round(float(v.mean()), 2), "max": round(float(v.max()), 2)}
    for lk in ("lag_sem", "lag_rgb", "lag_instance", "lag2_sem", "lag2_rgb"):
        hist = {}
        for x in rows:
            if lk not in x:
                continue
            L = x[lk]
            if L is None:
                key = "marker_not_found"
            elif L.get("d00_px") is not None and L["d00_px"] > 5.0:
                key = "LAG cam%d/obj%d" % (L["cam_lag"], L["obj_lag"])
            else:
                key = "no_lag"
            hist[key] = hist.get(key, 0) + 1
        if hist:
            s[lk] = hist
            dists = [x[lk]["dist_px"] for x in rows if x.get(lk)]
            s[lk + "_dist_px_p50"] = round(float(np.median(dists)), 2) if dists else None
            d00 = [x[lk]["d00_px"] for x in rows if x.get(lk) and x[lk].get("d00_px") is not None]
            if d00:
                s[lk + "_dist00_px"] = {"p50": round(float(np.median(d00)), 2), "max": round(float(np.max(d00)), 2)}
    g = [x["ghost_ratio"] for x in rows if "ghost_ratio" in x]
    if g:
        s["ghost_ratio"] = {"mean": round(float(np.mean(g)), 4), "p95": round(float(np.percentile(g, 95)), 4),
                            "max": round(float(np.max(g)), 4)}
        s["ghost_strong_px_mean"] = round(float(np.mean([x["ghost_strong_px"] for x in rows if "ghost_strong_px" in x])), 1)
        s["iou_rgb_sem_mean"] = round(float(np.mean([x["iou_rgb_sem"] for x in rows if "iou_rgb_sem" in x])), 4)
    e = np.array([p for x in rows for p in x.get("probe_err", [])])
    if len(e):
        cen = np.hypot(e[:, 0], e[:, 1])
        s["reproj"] = {"n": int(len(e)), "bias_px": [round(float(e[:, 0].mean()), 3), round(float(e[:, 1].mean()), 3)],
                       "rms_px": round(float(np.sqrt((cen ** 2).mean())), 3),
                       "p95_px": round(float(np.percentile(cen, 95)), 3), "max_px": round(float(cen.max()), 3),
                       "bbox_bias_px": [round(float(e[:, 2].mean()), 3), round(float(e[:, 3].mean()), 3)],
                       "area_ratio_mean": round(float(e[:, 4].mean()), 4)}
    dep = [t for x in rows for t in x.get("probe_depth", [])]
    if dep:
        s["probe_depth"] = {k: dep.count(k) for k in set(dep)}
    s["marker_found_sem"] = sum(1 for x in rows if x.get("marker_px_sem", 0) > 0)
    lc = [x["largest_class_frac"] for x in rows if "largest_class_frac" in x]
    if lc:
        s["largest_class_frac"] = {"mean": round(float(np.mean(lc)), 3), "max": round(float(np.max(lc)), 3)}
    s["probe_width_m"] = rows[0].get("probe_w_m") if rows and rows[0].get("probe_w_m") else None
    ex = {}
    for x in rows:
        for k2 in x:
            if k2.startswith("toggle_extra_steps_"):
                ex.setdefault(k2, []).append(x[k2])
    if ex:
        s["toggle_extra_steps"] = {k2: {"max": int(max(v)), "mean": round(float(np.mean(v)), 2)} for k2, v in ex.items()}
    emp = {}
    for x in rows:
        for k2 in x:
            if k2.startswith("empty_"):
                emp[k2] = emp.get(k2, 0) + 1
    if emp:
        s["empty_frames"] = emp
    s["n"] = len(rows)
    return s


def save_samples(tag, data):
    if np.asarray(data["rgb"]).size == 0:
        return
    rgb = np.asarray(data["rgb"])[..., :3]
    d = np.asarray(data["depth"]).reshape(H, W)
    ids = np.asarray(data["semantic"]["data"]).reshape(H, W)
    np.savez_compressed(os.path.join(OUT, tag + ".npz"), rgb=rgb, depth=d, semantic=ids,
                        id_to_labels=json.dumps(data["semantic"]["info"].get("idToLabels", {})))
    if Image is None:
        return
    Image.fromarray(np.ascontiguousarray(rgb).astype(np.uint8)).save(os.path.join(OUT, tag + "_rgb.png"))
    dv = np.clip(np.where(np.isfinite(d), d, 300.0) / 300.0, 0, 1)
    Image.fromarray((255 * (1 - dv)).astype(np.uint8)).save(os.path.join(OUT, tag + "_depth.png"))
    pal = np.random.default_rng(7).integers(40, 255, (int(ids.max()) + 1, 3)).astype(np.uint8)
    Image.fromarray(pal[ids]).save(os.path.join(OUT, tag + "_semantic.png"))


G = [0]  # global tick counter
AN = {"dead": False}  # set when analyse() raised, so later ticks keep measuring time without analysis


def run_tick(k, groups, analyse_groups=True, toggle=False):
    """groups: list of (name, rp, annotators, cam, marker, class). One state write, then render + read each group."""
    g = G[0]
    G[0] += 1
    row = {"g": g}
    t0 = time.perf_counter()
    write_state(g)
    t1 = time.perf_counter()
    datas, step_t, read_t, conv_t = [], 0.0, 0.0, 0.0
    if toggle:
        for i, (_, rp, a, *_r) in enumerate(groups):
            for j, (_, rp2, *_x) in enumerate(groups):
                rp2.hydra_texture.set_updates_enabled(i == j)
            step(k)  # one unmeasured step: a product whose updates were off needs a frame before it has data
            s0 = time.perf_counter()
            step(k)
            s1 = time.perf_counter()
            dt = read(a)
            extra = 0
            while np.asarray(dt.get("rgb", np.zeros(0))).size == 0 and extra < 8:
                step(k)
                dt = read(a)
                extra += 1
            row["toggle_extra_steps_g%d" % (i + 1)] = extra
            s2 = time.perf_counter()
            convert(dt)
            s3 = time.perf_counter()
            step_t += s1 - s0
            read_t += s2 - s1
            conv_t += s3 - s2
            datas.append(dt)
    else:
        s0 = time.perf_counter()
        step(k)
        s1 = time.perf_counter()
        datas = [read(a) for (_, _, a, *_r) in groups]
        s2 = time.perf_counter()
        for dt in datas:
            convert(dt)
        s3 = time.perf_counter()
        step_t, read_t, conv_t = s1 - s0, s2 - s1, s3 - s2
    row.update(apply_ms=1e3 * (t1 - t0), step_ms=1e3 * step_t, read_ms=1e3 * read_t, conv_ms=1e3 * conv_t,
               total_ms=1e3 * (t1 - t0 + step_t + read_t + conv_t))
    if analyse_groups and not AN["dead"]:
        try:
            for i, (gname, _, _, cam, mk, cls) in enumerate(groups):
                if np.asarray(datas[i].get("rgb", np.zeros(0))).size == 0:
                    row["empty_g%d" % (i + 1)] = 1
                    continue
                a = analyse(datas[i], g, cam, mk, cls, with_probes=(cam == "Cam1"))
                if i == 0:
                    row.update(a)
                else:
                    row.update({("lag2_" + k2[4:]) if k2.startswith("lag_") else "g2_" + k2: v for k2, v in a.items()})
        except Exception:  # one bad measurement must not lose a whole timing series
            AN["dead"] = True
            RES.setdefault("errors", {})["analyse"] = traceback.format_exc()
            log(traceback.format_exc())
    return row, datas


def run_config(tag, k, groups, ticks=None, toggle=False, sample=True):
    for _ in range(args.warm):
        run_tick(k, groups, analyse_groups=False, toggle=toggle)
    rows = []
    for i in range(ticks or args.ticks):
        row, datas = run_tick(k, groups, toggle=toggle)
        rows.append(row)
        if sample and i == min(50, (ticks or args.ticks) - 1):
            for gi, dt in enumerate(datas):
                if np.asarray(dt.get("rgb", np.zeros(0))).size:
                    save_samples("%s_g%d" % (tag, gi + 1), dt)
    s = summarise(rows)
    RES.setdefault("configs", {})[tag] = s
    RES.setdefault("raw", {})[tag] = [{k2: v for k2, v in r.items() if k2 in ("total_ms", "lag_sem", "lag_rgb")} for r in rows[:20]]
    save()
    log(tag, json.dumps(s))
    return s


def ensure_live(rp, a, k, cam, max_steps=15):
    """Step until the product returns pixels; if it does not, rebuild the render product and re-attach."""
    out = {"waited": 0, "recreated": False}
    for _ in range(max_steps):
        step(k)
        if np.asarray(read(a)["rgb"]).size:
            return out
        out["waited"] += 1
    try:
        for x in a.values():
            x.detach()
    except Exception:  # noqa: BLE001
        pass
    new = rep.create.render_product(cam, (W, H), force_new=True)
    for x in a.values():
        x.attach(new)
    out["recreated"] = True
    for _ in range(6):
        step(k)
        if np.asarray(read(a)["rgb"]).size:
            return out
    return out


def set_aa(mode):
    if mode != "default":
        cs.set("/rtx/post/aa/op", int(mode))
    return {k: cs.get(k) for k in ("/rtx/post/aa/op", "/rtx/post/dlss/execMode")}


# ---------------------------------------------------------------- main sequence
try:
    write_state(G[0])
    G[0] += 1
    rp1, t_create = make_rp("/Sim/Cam1")
    a1 = annotators(rp1)
    t0 = time.perf_counter()
    first = None
    for i in range(60):
        write_state(G[0])
        G[0] += 1
        step(1)
        d = read(a1)
        if valid(d):
            first = {"steps": i + 1, "s": time.perf_counter() - t0, "create_s": t_create}
            break
    RES["first_capture"] = first
    RES["mem"]["after_rp1"] = {**gpu_mem(), "rss_gb": rss_gb()}
    RES["annotator_returns"] = {k: describe(v) for k, v in d.items()}
    dep = np.asarray(d["depth"])
    RES["depth_background"] = {"min": float(np.nanmin(dep)), "max": float(np.nanmax(dep)),
                               "n_inf": int(np.isinf(dep).sum()), "n_nan": int(np.isnan(dep).sum()),
                               "n_zero": int((dep == 0).sum()), "max_finite": float(dep[np.isfinite(dep)].max())}
    save_samples("first_capture", d)
    log("first capture", first, RES["annotator_returns"], RES["depth_background"])
    save()

    def dlss_check():
        # the label effect of the DLSS / anti-aliasing settings at one fixed pose
        dl = {}
        import hashlib
        for aa, mode in ((3, 0), (3, 1), (3, 2), (0, 0), (0, 1), (0, 2)):
            cs.set("/rtx/post/aa/op", aa)
            cs.set("/rtx/post/dlss/execMode", mode)
            for _ in range(4):
                write_state(6000)
                step(2)
            t0 = time.perf_counter()
            for _ in range(6):
                write_state(6000)
                step(2)
            ms = 1e3 * (time.perf_counter() - t0) / 6
            dd = read(a1)
            if np.asarray(dd.get("rgb", np.zeros(0))).size == 0:
                cs.set("/rtx/post/aa/op", 3)
                cs.set("/rtx/post/dlss/execMode", 0)
                for _ in range(8):
                    step(2)
                dl["aa%d_dlss%d" % (aa, mode)] = {"step_ms_mean": round(ms, 1), "empty": 1,
                                                 "note": "no pixels returned with this setting; reverted"}
                continue
            lut, names = lut_for(dd["semantic"]["info"])
            ids = np.asarray(dd["semantic"]["data"]).reshape(H, W)
            cls = lut[np.minimum(ids, len(lut) - 1)]
            u, c = np.unique(cls, return_counts=True)
            ax = u[np.argsort(-c)][:6]
            dl["aa%d_dlss%d" % (aa, mode)] = {
                "step_ms_mean": round(ms, 1),
                "semantic_sha1": hashlib.sha1(np.ascontiguousarray(cls).tobytes()).hexdigest()[:16],
                "classes": {CLASS_NAMES[int(i)] if int(i) < len(CLASS_NAMES) else int(i): int(c[np.where(u == i)][0]) for i in ax},
                "depth_sha1": hashlib.sha1(np.ascontiguousarray(np.asarray(dd["depth"], dtype="<f4")).tobytes()).hexdigest()[:16],
                "rgb_mean": [round(float(v), 2) for v in np.asarray(dd["rgb"])[..., :3].mean(axis=(0, 1))],
                "settings": {k: cs.get(k) for k in ("/rtx/post/aa/op", "/rtx/post/dlss/execMode")},
            }
            if aa == 3 and mode == 0:
                save_samples("dlss_ref_aa3_dlss0", dd)
        RES["dlss_label_effect"] = dl
        cs.set("/rtx/post/aa/op", 3)
        cs.set("/rtx/post/dlss/execMode", 0)
        save()
        log("dlss", json.dumps(dl))
        raise SystemExit


    if args.only == "dlss":
        dlss_check()
        raise SystemExit

    # rt_subframes x anti-aliasing sweep (rgb + depth + semantic, one render product)
    G1 = [("g1", rp1, a1, "Cam1", "Marker1", "marker")]
    for aa in ([] if args.skip_sweep else args.aa.split(",")):
        RES.setdefault("aa_settings", {})[aa] = set_aa(aa)
        for k in [int(x) for x in args.subframes.split(",")]:
            try:
                run_config("aa%s_k%d" % (aa, k), k, G1)
            except Exception:  # noqa: BLE001
                RES.setdefault("errors", {})["aa%s_k%d" % (aa, k)] = traceback.format_exc()
                log(traceback.format_exc())
                save()
    if args.quick:
        raise SystemExit
    set_aa("default" if "default" in args.aa else args.aa.split(",")[0])

    # determinism / AA effect on labels: one fixed pose rendered twice per AA mode
    def fixed(k, aa):
        set_aa(aa)
        outs = []
        for _ in range(2):
            write_state(5000)
            for _ in range(3):
                step(k)
            outs.append(read(a1))
        return outs
    det = {}
    try:
        ref = {}
        for aa in ("3", "0"):
            o = fixed(2, aa)
            s0, s1 = (np.asarray(x["semantic"]["data"]).reshape(H, W) for x in o)
            d0, d1 = (np.asarray(x["depth"]) for x in o)
            r0, r1 = (np.asarray(x["rgb"])[..., :3].astype(np.float32) for x in o)
            mse = float(((r0 - r1) ** 2).mean())
            det["aa" + aa] = {"semantic_diff_px": int((s0 != s1).sum()),
                              "depth_max_abs_diff": float(np.nanmax(np.abs(np.where(np.isfinite(d0 + d1), d0 - d1, 0)))),
                              "rgb_psnr_db": float(10 * np.log10(255 ** 2 / mse)) if mse > 0 else "identical"}
            ref[aa] = o[0]
            save_samples("fixed_aa%s" % aa, o[0])
        sa = np.asarray(ref["3"]["semantic"]["data"]).reshape(H, W)
        sb = np.asarray(ref["0"]["semantic"]["data"]).reshape(H, W)
        luta, na = lut_for(ref["3"]["semantic"]["info"])
        lutb, nb = lut_for(ref["0"]["semantic"]["info"])
        ca = luta[np.minimum(sa, len(luta) - 1)]
        cb = lutb[np.minimum(sb, len(lutb) - 1)]
        det["semantic_aa3_vs_aa0_diff_frac"] = float((ca != cb).mean())
        det["semantic_aa3_vs_aa0_diff_px"] = int((ca != cb).sum())
        det["labels_seen"] = sorted(set(names_all(ref["3"]["semantic"]["info"]).values()))
    except Exception:  # noqa: BLE001
        det["error"] = traceback.format_exc()
    RES["determinism"] = det
    set_aa("default" if "default" in args.aa else args.aa.split(",")[0])
    save()
    log("determinism", det)

    # instance id annotator on render product 1
    K_MAIN = 1
    try:
        ai = rep.AnnotatorRegistry.get_annotator("instance_id_segmentation", init_params={"colorize": False})
        ai.attach(rp1)
        a1["instance"] = ai
        for _ in range(3):
            step(K_MAIN)
        di = ai.get_data()
        RES["annotator_returns"]["instance"] = describe(di)
        i2l = di["info"].get("idToLabels", {})
        RES["instance_sample"] = {"n_ids": len(i2l), "vehicle_paths": sorted(v for v in map(str, i2l.values()) if "/Vehicles/" in v)[:8],
                                  "marker": [v for v in map(str, i2l.values()) if "Marker" in v]}
        run_config("aadefault_k%d_instance" % K_MAIN, K_MAIN, G1, sample=False)
        if "instance" in a1:
            a1["instance"].detach()
            del a1["instance"]
    except Exception:  # noqa: BLE001
        RES.setdefault("errors", {})["instance"] = traceback.format_exc()
        log(traceback.format_exc())
    save()

    # second render product (another sensor group): first capture, memory, both in one step, toggled
    try:
        m_before = {**gpu_mem(), "rss_gb": rss_gb()}
        rp2, t2c = make_rp("/Sim/Cam2")
        a2 = annotators(rp2)
        t0 = time.perf_counter()
        first2 = None
        for i in range(60):
            write_state(G[0])
            G[0] += 1
            step(K_MAIN)
            d2 = read(a2)
            if valid(d2):
                first2 = {"steps": i + 1, "s": time.perf_counter() - t0, "create_s": t2c}
                break
        RES["first_capture_rp2"] = first2
        RES["mem"]["before_rp2"] = m_before
        RES["mem"]["after_rp2"] = {**gpu_mem(), "rss_gb": rss_gb()}
        G2 = G1 + [("g2", rp2, a2, "Cam2", "Marker2", "marker2")]
        for k in (1, 2):
            try:
                run_config("two_rp_one_step_k%d" % k, k, G2)
            except Exception:  # noqa: BLE001
                RES.setdefault("errors", {})["two_rp_one_step_k%d" % k] = traceback.format_exc()
                log(traceback.format_exc())
            try:
                run_config("two_rp_toggled_k%d" % k, k, G2, toggle=True, sample=False)
            except Exception:  # noqa: BLE001
                RES.setdefault("errors", {})["two_rp_toggled_k%d" % k] = traceback.format_exc()
                log(traceback.format_exc())
        # stale history: render product 2 off for 20 ticks, then one capture
        stale = []
        for _ in range(5):
            rp2.hydra_texture.set_updates_enabled(False)
            rp1.hydra_texture.set_updates_enabled(True)
            for _ in range(20):
                run_tick(K_MAIN, G1, analyse_groups=False)
            rp1.hydra_texture.set_updates_enabled(False)
            rp2.hydra_texture.set_updates_enabled(True)
            g = G[0]
            G[0] += 1
            s0 = time.perf_counter()
            write_state(g)
            step(K_MAIN)
            elapsed = 1e3 * (time.perf_counter() - s0)
            d2 = read(a2)
            a = analyse(d2, g, "Cam2", "Marker2", "marker2", with_probes=False) if np.asarray(d2.get("rgb", np.zeros(0))).size else {}
            stale.append({"first_step_after_20_off": a.get("lag_sem"), "ms": round(elapsed, 1),
                          "marker_px": a.get("marker_px_sem"), "empty": 0 if a else 1})
        RES["stale_rp2_after_20_ticks_off"] = stale
        rp1.hydra_texture.set_updates_enabled(True)
        rp2.hydra_texture.set_updates_enabled(False)
        RES["mem"]["rp2_disabled"] = {**gpu_mem(), "rss_gb": rss_gb()}
        run_config("rp2_disabled_k%d" % K_MAIN, K_MAIN, G1, sample=False)
        RES["recovery_after_toggle"] = ensure_live(rp1, a1, K_MAIN, "/Sim/Cam1")
        rp2.hydra_texture.set_updates_enabled(False)
        AN["dead"] = False
        RES["after_toggle_live"] = bool(np.asarray(read(a1)["rgb"]).size)
    except Exception:  # noqa: BLE001
        RES.setdefault("errors", {})["two_rp"] = traceback.format_exc()
        log(traceback.format_exc())
    save()

    # camera cut: render product 1's camera relationship switched between Cam1 and Cam2 every tick
    try:
        rel = stage.GetPrimAtPath(rp1.path).GetRelationship("camera")
        RES["rp1_prim"] = {"path": str(rp1.path), "camera_targets": [str(x) for x in rel.GetTargets()]}
        for k in (0, 1, 2, 4):
            rows = []
            for i in range(12):
                cam, mk, cls = (("Cam2", "Marker2", "marker2") if i % 2 else ("Cam1", "Marker1", "marker"))
                rel.SetTargets([Sdf.Path("/Sim/" + cam)])
                row, _ = run_tick(k, [("g1", rp1, a1, cam, mk, cls)])
                rows.append(row)
            s = summarise(rows)
            s["per_tick_lag"] = [("after_cut" if i % 2 == 0 else "steady") + ":" +
                                 ("none" if not r.get("lag_sem") or (r["lag_sem"].get("d00_px") or 0) <= 5 else "lag")
                                 for i, r in enumerate(rows)]
            s["per_tick_total_ms"] = [round(r["total_ms"], 1) for r in rows]
            RES.setdefault("camera_cut", {})["k%d" % k] = s
        rel.SetTargets([Sdf.Path("/Sim/Cam1")])
    except Exception:  # noqa: BLE001
        RES.setdefault("errors", {})["camera_cut"] = traceback.format_exc()
        log(traceback.format_exc())
    save()

    # aperture check: vertical aperture 4:3 while rendering 16:9 (does RTX use verticalAperture or the aspect?)
    try:
        cams["Cam1"]["cam"].GetVerticalApertureAttr().Set(H_AP * 0.75)
        rows = []
        for _ in range(3):
            step(K_MAIN)
        for _ in range(15):
            row, _ = run_tick(K_MAIN, G1)
            rows.append(row)
        RES["aperture_mismatch_4_3"] = summarise(rows)
        cams["Cam1"]["cam"].GetVerticalApertureAttr().Set(V_AP)
    except Exception:  # noqa: BLE001
        RES.setdefault("errors", {})["aperture"] = traceback.format_exc()
    save()

    try:
        dlss_check()
    except Exception:  # noqa: BLE001
        RES.setdefault("errors", {})["dlss"] = traceback.format_exc()
        log(traceback.format_exc())

    # output sets: rgb only
    try:
        for name in ("depth", "semantic", "instance"):
            if name in a1:
                a1[name].detach()
        argb = {"rgb": a1["rgb"]}

        def rgb_tick(k):
            g = G[0]
            G[0] += 1
            t0 = time.perf_counter()
            write_state(g)
            step(k)
            x = np.ascontiguousarray(np.asarray(argb["rgb"].get_data())[..., :4])
            x[..., 3] = 255
            return 1e3 * (time.perf_counter() - t0)
        for _ in range(args.warm):
            rgb_tick(K_MAIN)
        if not np.asarray(argb["rgb"].get_data()).size:
            e = ensure_live(rp1, {"rgb": argb["rgb"]}, K_MAIN, "/Sim/Cam1")
            RES["rgb_only_recovery"] = e
        v = np.array([rgb_tick(K_MAIN) for _ in range(args.ticks)])
        RES.setdefault("configs", {})["rgb_only_k%d" % K_MAIN] = {"total_ms": {"p50": round(float(np.percentile(v, 50)), 2),
                                                                             "p95": round(float(np.percentile(v, 95)), 2)}}
    except Exception:  # noqa: BLE001
        RES.setdefault("errors", {})["rgb_only"] = traceback.format_exc()
    RES["mem"]["end"] = {**gpu_mem(), "rss_gb": rss_gb()}
    RES["settings_at_end"] = {k: cs.get(k) for k in SETTINGS}
except SystemExit:
    pass
except Exception:  # noqa: BLE001
    RES.setdefault("errors", {})["main"] = traceback.format_exc()
    log(traceback.format_exc())
finally:
    save()
    try:  # files written by root in the container: hand them to the owner of the repo
        st = os.stat(args.repo)
        for f in os.listdir(OUT):
            os.chown(os.path.join(OUT, f), st.st_uid, st.st_gid)
        os.chown(OUT, st.st_uid, st.st_gid)
    except Exception:  # noqa: BLE001
        pass
    LOG.close()
    simulation_app.close()
