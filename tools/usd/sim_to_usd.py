#!/usr/bin/env python3
"""The headless simulation's traffic and pedestrians around W 120th St & Amsterdam Ave -> one OpenUSD stage.

    # 1. the headless core (no page, no GPU, no window), the Python API on port 2011
    node tools/core/serve.mjs --port 2011 --host 127.0.0.1 \
        --start-lat 40.80955 --start-lon -73.95905 --seed 1 --idle-fps 0

    # 2. this script
    uv run --no-config --no-project --with usd-core --with numpy --with pillow --with meshoptimizer \
        python tools/usd/sim_to_usd.py

    # rebuild the stage from the recording alone (no core, no re-simulation)
    uv run --no-config --no-project --with usd-core --with numpy --with pillow --with meshoptimizer \
        python tools/usd/sim_to_usd.py --from-npz out/usd/sim/sim_recording.npz

Writes out/usd/sim/sim.usda and (live path only) out/usd/sim/sim_recording.npz.

Frame. The API speaks ENU metres from the project origin (client/src/shared/geo.js LAT0/LON0): x east, y north,
z up, yaw degrees counter-clockwise from east (PythonAPI/spatialtwin/geometry.py). The shared tile frame is metres,
x east, y up, z south (geo.js project()). The mapping is a coordinate permutation with no offset or scale:

    x_shared =  x_api          (east)
    y_shared =  z_api          (up)
    z_shared = -y_api          (south)

and a heading yaw becomes xformOp:rotateY = yaw degrees, because R_y(yaw) maps local +x to
(cos yaw, 0, -sin yaw), which is the API forward vector (cos yaw, sin yaw, 0) carried into the shared frame.
The vertical is absolute (tile terrain/road heights and the API's ground z agree to millimetres at this tile).

Actor proxies. Each actor is an Xform with xformOp:translate and xformOp:rotateY time samples at every tick (20 Hz).
A vehicle's Xform also carries xformOp:scale and references the shared prototype under /Sim/Prototypes (that subtree
is invisible), which references the fleet model layer written by tools/usd/glb_to_usd.py (../models/<model>.usda:
Y-up metres, length along +X, front +X, footprint centre on the ground). The uniform scale is the recorded bbox
length / the model's length; width and height are checked against the recorded bbox. Paint materials are rebound per
actor to a UsdPreviewSurface tinted by the spawner colour (client palettes kept for 'taxi': TLC yellow, and 'livery':
white), with the paint atlas multiplied through UsdUVTexture scale where the model has one.
Pedestrians: /Sim/Pedestrians/P<id> keeps the same translate/rotateY samples and holds Body, a reference to the
walker blueprint's UsdSkel prototype (tools/usd/peds_to_usd.py: walker.pedestrian.NNNN = the crowd's variant NNNN,
its body, outfit layers, height and walk style as client/src/sim/crowd.js picks them; ../models/peds/<variant>.usda).
Its SkelAnimation takes value clips (walk / idle loops of that body, ../models/peds/anim/): the walk clip plays at the
crowd's speed-matched rate from the recorded speed, a walker under 0.15 m/s stands in its idle clip, and each walker
starts at its own phase.
Signals: the headless core exposes the 40 s phase clock per approach axis (world.get_traffic_light_state), not
per-signal heads or lens positions, so one sphere per (signalized junction, axis) sits at the junction location and
its displayColor is the API's state each tick.

Simplifications: no wheel spin/steering, clearcoat, dirt, snow, lamp masks or the client's runtime NYPD/TLC liveries;
no pitch/roll (the API's are the road grade, centimetres); vehicle bodies use LOD0 when it is <= 150k triangles, else
LOD1 (all layers keep their glTF textures, downscaled to <= 1024); signals share the one global cycle.

Stalls. The core recycles its own traffic when a car stands 40 s where no camera sees it (traffic.js OV32/VF36), but
API actors are exempt from that watchdog, so a car that dies at a junction (car.dead on a fragment, or no continuation
picked) stands there for good and queues its lane. This script applies the same policy to its own actors: a vehicle
under 0.15 m/s for more than --recycle-after seconds (21 s, longer than the 20 s red phase) and with no road user
within 6 m ahead is re-placed on a free spawn point 25 m from every other actor (set_transform + set_autopilot).
Each such event is a jump in its time samples and is recorded in sim_recording.npz (tele_tick / tele_actor).
"""
import argparse
import hashlib
import json
import math
import os
import random
import struct
import sys
import time

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

import peds_to_usd  # tools/usd, this script's directory

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "PythonAPI"))   # as PythonAPI/examples/quickstart.py does
try:                                    # --from-npz needs no API/core: the recording already carries the sim
    import spatialtwin  # noqa: E402
    from spatialtwin import Location, Rotation, Transform  # noqa: E402
except Exception:                       # the live path below checks for None with a clear message
    spatialtwin = None
    Location = Rotation = Transform = None

# client/src/shared/geo.js
LAT0, LON0 = 40.7831, -73.9712
M_PER_DEG_LAT = 111132.0
M_PER_DEG_LON = 111320.0 * math.cos((LAT0 * math.pi) / 180.0)
TILE = 512.0

MAGIC = 0x43544C31
NUM_TYPES = {"Float32Array": "<f4", "Uint8Array": "u1", "Uint32Array": "<u4",
             "Int16Array": "<i2", "Uint16Array": "<u2"}
ROAD_DTYPE = np.dtype([
    ("start", "<u4"), ("len", "<u2"), ("rclass", "u1"), ("oneway", "i1"),
    ("width", "<f4"), ("lanes", "u1"), ("park", "u1"), ("level", "u1"),
    ("speed", "u1"), ("nameIdx", "<u2"), ("mouthA", "u1"), ("mouthB", "u1"),
    ("segId", "<u4"),
])

# vehicle paints handed to the spawner (r, g, b bytes): a mixed fleet, not one default grey
PAINTS = [(232, 232, 226), (27, 29, 33), (109, 115, 122), (20, 35, 59), (122, 21, 18), (42, 58, 42),
          (176, 178, 182), (61, 72, 96), (128, 96, 58), (88, 30, 42), (222, 216, 200), (34, 96, 102),
          (150, 150, 148), (198, 130, 20)]
SIGNAL_RGB = {"red": (0.82, 0.02, 0.02), "amber": (0.85, 0.42, 0.01), "green": (0.03, 0.62, 0.10)}
SIGNAL_CODE = {"red": 0, "yellow": 1, "green": 2}   # the API spells the amber phase "yellow"
SIGNAL_NAME = ("red", "amber", "green")   # USD proxy colours: the API's yellow is drawn amber

# client/src/sim/fleet24.js KIND24.palette: paintFor ignores the recorded colour for 'taxi' (TLC yellow) and
# 'livery' (white; the atlas carries the livery); the other palettes seed the NYC paint bag from it. The recording
# carries no seed, so those keep the recorded colour directly.
PALETTE = {
    "taxi": "taxi", "taxi2": "taxi", "lincoln": "black", "suv": "car", "charger": "car", "impala": "car",
    "mercedes": "car", "mini": "car", "van": "van", "boxtruck": "truck", "police": "livery",
    "ambulance": "livery", "minibus": "truck", "firetruck": "livery", "model3": "car", "auditt": "car",
    "mustang": "car", "mtaxd60": "livery", "mtalfsa": "livery", "mtalfsal": "livery", "mtaxd40": "livery",
    "mtalfs": "livery", "taxinv200": "livery", "nypd": "livery", "uspsllv": "livery", "uspsngdv": "livery",
    "dsny": "livery", "schoolbus": "livery", "stepvan": "truck", "cargovan": "van",
    "boxtruck26": "truck", "foodtruck": "livery", "icecream": "livery",
}
TAXI_YELLOW_LIN = (0.8879, 0.4735, 0.00152)   # 0xf2b705 sRGB -> linear, as THREE.Color(...) stores it


def api_to_shared(x, y, z):
    """API ENU metres -> shared tile frame (x east, y up, z south)."""
    return x, z, -y


def srgb_to_linear(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


# ------------------------------------------------------------------ tile roads (verification)
def parse_tile(path):
    raw = open(path, "rb").read()
    magic, hlen = struct.unpack_from("<II", raw, 0)
    if magic != MAGIC:
        raise SystemExit(f"{path}: bad tile magic 0x{magic:08x}")
    header = json.loads(raw[8:8 + hlen].decode("utf-8"))
    base = 8 + hlen + ((4 - ((8 + hlen) % 4)) % 4)
    sections = {}
    for s in header["sections"]:
        dt = np.dtype(NUM_TYPES[s["type"]])
        sections[s["name"]] = np.frombuffer(raw, dtype=dt, count=s["length"],
                                            offset=base + s["offset"]).copy()
    return header, sections


class RoadNet:
    """Road centrelines of the compiled tiles, in the shared frame: segments + carriageway widths."""

    def __init__(self, tiles_dir):
        self.dir = tiles_dir
        self.cache = {}

    def of_tile(self, ix, iz):
        key = (ix, iz)
        if key in self.cache:
            return self.cache[key]
        path = os.path.join(self.dir, f"t_{ix}_{iz}.bin")
        if not os.path.isfile(path):
            self.cache[key] = None
            return None
        header, S = parse_tile(path)
        ox, oz = (float(v) for v in header["origin"])
        rv = S["roadVerts"].reshape(-1, 3)
        roads = np.frombuffer(S["roads"].tobytes(), dtype=ROAD_DTYPE)
        polys = []
        for r in roads:
            start, ln = int(r["start"]), int(r["len"])
            v = rv[start:start + ln]
            if len(v) < 2:
                continue
            # tile local (x, y, z) -> shared: origin is (ox, oz) in the same frame
            xy = np.stack([v[:, 0] + ox, v[:, 2] + oz], axis=1)
            polys.append((xy, float(r["width"])))
        self.cache[key] = polys
        return polys

    def nearest(self, x, z, span=1, own_only=False):
        """(distance to the nearest road centreline, that road's width) round (x, z)."""
        ix, iz = int(math.floor(x / TILE)), int(math.floor(z / TILE))
        best = None
        steps = [0] if own_only else range(-span, span + 1)
        for dx in steps:
            for dz in steps:
                polys = self.of_tile(ix + dx, iz + dz)
                if not polys:
                    continue
                q = np.array([x, z], dtype=np.float64)
                for xy, width in polys:
                    a, b = xy[:-1], xy[1:]
                    ab = b - a
                    l2 = np.maximum((ab ** 2).sum(axis=1), 1e-9)
                    t = np.clip(((q - a) * ab).sum(axis=1) / l2, 0.0, 1.0)
                    p = a + ab * t[:, None]
                    d2 = ((p - q) ** 2).sum(axis=1)
                    k = int(np.argmin(d2))
                    d = math.sqrt(float(d2[k]))
                    if best is None or d < best[0]:
                        best = (d, width)
        return best


# ------------------------------------------------------------------ spawn
def spawn_traffic(world, m, lib, center, radius, n_vehicles, n_walkers, rng):
    veh_bps = [b.id for b in lib.filter("vehicle.*") if b.id not in ("vehicle.firetruck", "vehicle.ambulance")]
    walker_bps = [b.id for b in lib.filter("walker.pedestrian.*")]
    spawn_points = m.get_spawn_points(center=center, radius=radius, spacing=18)
    rng.shuffle(spawn_points)
    vehicles = []
    for sp in spawn_points:
        if len(vehicles) >= n_vehicles:
            break
        bp = lib.find(rng.choice(veh_bps))          # a fresh blueprint: set_attribute is per spawn
        r, g, b = PAINTS[len(vehicles) % len(PAINTS)]
        bp.set_attribute("color", f"{r},{g},{b}")
        v = world.try_spawn_actor(bp, sp)
        if v is None:
            continue
        v.set_autopilot(True)
        vehicles.append(v)
    print(f"vehicles   : {len(vehicles)} on autopilot "
          f"({len(set(v.type_id for v in vehicles))} blueprints)")

    corners = []
    junctions = m.get_junctions(center=center, radius=radius)
    for j in junctions:
        for arm in j.arms:
            for side in (-1, 1):
                h = math.radians(arm.heading + side * 45)
                corners.append(j.location + Location(14 * math.cos(h), 14 * math.sin(h), 0))
    walkers = []
    for _ in range(n_walkers):
        start = rng.choice(corners) + Location(rng.uniform(-2, 2), rng.uniform(-2, 2), 0)
        bp = lib.find(rng.choice(walker_bps))
        bp.set_attribute("outfit", rng.choice([1, 2, 4, 8, 16, 1 | 2, 2 | 4, 1 | 8]))
        w = world.try_spawn_actor(bp, Transform(start))
        if w is None:
            continue
        ai = world.spawn_actor(lib.find("controller.ai.walker"), Transform(), attach_to=w)
        ai.start()
        ai.set_max_speed(rng.uniform(1.1, 1.6))
        try:
            ai.go_to_location(rng.choice(corners))
        except spatialtwin.SpatialTwinError:
            pass
        walkers.append((w, ai))
    print(f"pedestrians: {len(walkers)} walking ({len(set(w.type_id for w, _ in walkers))} blueprints)")
    return vehicles, walkers, junctions, spawn_points


# ------------------------------------------------------------------ USD
def sanitize(name):
    return "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in name)


def add_cube(stage, path, translate, scale, color=None):
    c = UsdGeom.Cube.Define(stage, path)
    c.GetSizeAttr().Set(1.0)
    c.GetExtentAttr().Set([Gf.Vec3f(-0.5, -0.5, -0.5), Gf.Vec3f(0.5, 0.5, 0.5)])
    xf = UsdGeom.Xformable(c)
    xf.AddTranslateOp().Set(Gf.Vec3d(*translate))
    xf.AddScaleOp().Set(Gf.Vec3f(*scale))
    if color is not None:
        UsdGeom.Gprim(c).GetDisplayColorAttr().Set([Gf.Vec3f(*color)])
    return c


def load_model_manifest(path):
    if not path or not os.path.isfile(path):
        return None
    with open(path) as f:
        return json.load(f)


def paint_material(stage, path, info, tint):
    """UsdPreviewSurface for one actor's paint: constant diffuse, or the paint atlas with a UsdUVTexture scale
    multiply (fleet24.js does diffuseColor.rgb *= vCol, so a normalised atlas keeps its livery and takes the colour)."""
    m = UsdShade.Material.Define(stage, path)
    surf = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    surf.CreateIdAttr("UsdPreviewSurface")
    surf.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(0)
    surf.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.35)
    surf.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
    if info.get("diffuse"):
        tex = UsdShade.Shader.Define(stage, path + "/diffuse")
        tex.CreateIdAttr("UsdUVTexture")
        tex.CreateInput("file", Sdf.ValueTypeNames.Asset).Set("../models/" + info["diffuse"])
        tex.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB")
        tex.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
        tex.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
        tex.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(
            Gf.Vec4f(float(tint[0]), float(tint[1]), float(tint[2]), 1.0))
        st = UsdShade.Shader.Define(stage, path + "/st")
        st.CreateIdAttr("UsdPrimvarReader_float2")
        st.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")
        st.CreateOutput("result", Sdf.ValueTypeNames.Float2)
        tex.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(st.ConnectableAPI(), "result")
        tex.CreateOutput("rgb", Sdf.ValueTypeNames.Color3f)
        surf.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(tex.ConnectableAPI(), "rgb")
    else:
        surf.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(
            Gf.Vec3f(float(tint[0]), float(tint[1]), float(tint[2])))
    m.CreateSurfaceOutput().ConnectToSource(surf.ConnectableAPI(), "surface")
    return m


def write_usd(path, rec, proto_sizes, signals, models=None, peds=None):
    stage = Usd.Stage.CreateNew(path)
    stage.SetMetadata("metersPerUnit", 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    stage.SetTimeCodesPerSecond(20.0)
    stage.SetFramesPerSecond(20.0)
    stage.SetStartTimeCode(0)
    T = rec["pos"].shape[0]
    stage.SetEndTimeCode(T - 1)
    stage.GetRootLayer().customLayerData = {
        "source": "tools/usd/sim_to_usd.py (valdrada headless core)",
        "subject": "W 120th St & Amsterdam Ave: traffic, pedestrians, signals",
        "mapping": "world metres, x east, y up, z south; x_shared=x_api, y_shared=z_api, z_shared=-y_api; "
                   "rotateY = API yaw (deg CCW from east)",
        "sample_rate_hz": "20",
        "models": "tools/usd/glb_to_usd.py (client/public/models/fleet24 GLBs), /Sim/Prototypes",
    }

    sim = UsdGeom.Xform.Define(stage, "/Sim")
    stage.SetDefaultPrim(sim.GetPrim())
    for name in ("Vehicles", "Pedestrians", "Signals"):
        UsdGeom.Xform.Define(stage, f"/Sim/{name}")
    protos = UsdGeom.Xform.Define(stage, "/Sim/Prototypes")
    UsdGeom.Imageable(protos).MakeInvisible()
    mats_scope = UsdGeom.Scope.Define(stage, "/Sim/Materials")

    bps = [str(b) for b in rec["blueprint"]]
    kinds_of = [bp.split(".", 1)[1] if "." in bp else bp for bp in bps]
    veh_kinds = []
    for k, kind in zip(kinds_of, rec["kind"]):
        if str(kind) == "vehicle" and k not in veh_kinds:
            veh_kinds.append(k)
    m_models = (models or {}).get("models", {})
    m_kinds = (models or {}).get("kinds", {})

    # shared geometry: one referenced fleet model per vehicle kind; a box body+cabin where no model exists
    proto_of, model_of = {}, {}
    body_paths, cabin_paths = {}, {}
    for kind in veh_kinds:
        info = m_kinds.get(kind)
        entry = m_models.get(info["model"]) if info else None
        if entry:
            ppath = f"/Sim/Prototypes/Vehicle_{sanitize(kind)}"
            p = UsdGeom.Xform.Define(stage, ppath)
            p.GetPrim().GetReferences().AddReference(f"../models/{entry['file']}")
            prim = p.GetPrim()
            prim.CreateAttribute("model", Sdf.ValueTypeNames.String).Set(info["model"])
            prim.CreateAttribute("lod", Sdf.ValueTypeNames.String).Set(entry["lod"])
            prim.CreateAttribute("triangles", Sdf.ValueTypeNames.Int).Set(int(entry["triangles"]))
            proto_of[kind], model_of[kind] = ppath, info["model"]
        else:
            name = sanitize(kind)
            b = f"/Sim/Prototypes/Vehicle_{name}_Body"
            c = f"/Sim/Prototypes/Vehicle_{name}_Cabin"
            length, width, height = proto_sizes[kind]
            add_cube(stage, b, (0.0, 0.275 * height, 0.0), (length, 0.55 * height, width))
            add_cube(stage, c, (0.0, 0.775 * height, 0.0), (0.55 * length, 0.45 * height, 0.86 * width),
                     color=(0.045, 0.05, 0.058))
            body_paths[kind], cabin_paths[kind] = b, c
    if peds is not None:
        stage.GetRootLayer().customLayerData = dict(stage.GetRootLayer().customLayerData, pedestrians=(
            "tools/usd/peds_to_usd.py (client/public/models/peds24 UsdSkel prototypes + value-clip gait), "
            "../models/peds"))
    paint_mats = {}
    missing_paint = 0
    scale_stats = {}
    # ---------------------------------------------------------------- actors
    pos, yaw = rec["pos"], rec["yaw"]          # (T, N, 3) shared metres, (T, N) degrees
    for i in range(pos.shape[1]):
        aid, kind, bp_id = int(rec["ids"][i]), str(rec["kind"][i]), str(rec["blueprint"][i])
        if kind == "vehicle":
            path = f"/Sim/Vehicles/V{aid}"
            k = kinds_of[i]
            root = UsdGeom.Xform.Define(stage, path)
            xf = UsdGeom.Xformable(root)
            tr, ro = xf.AddTranslateOp(), xf.AddRotateYOp()
            prim = root.GetPrim()
            prim.CreateAttribute("blueprint", Sdf.ValueTypeNames.String).Set(bp_id)
            prim.CreateAttribute("actorId", Sdf.ValueTypeNames.Int).Set(aid)
            prim.CreateAttribute("kind", Sdf.ValueTypeNames.String).Set(kind)
            prim.CreateAttribute("vehicleKind", Sdf.ValueTypeNames.String).Set(k)
            recorded = tuple(float(v) for v in rec["color_lin"][i])
            palette = PALETTE.get(k, "car")
            color = TAXI_YELLOW_LIN if palette == "taxi" else ((1.0, 1.0, 1.0) if palette == "livery" else recorded)
            prim.CreateAttribute("paintPalette", Sdf.ValueTypeNames.String).Set(palette)
            if k in model_of:
                entry = m_models[model_of[k]]
                s = float(rec["size"][i][0]) / max(entry["dims"]["length"], 1e-6)
                root.GetPrim().GetReferences().AddInternalReference(Sdf.Path(proto_of[k]))
                xf.AddScaleOp().Set(Gf.Vec3f(s, s, s))
                prim.CreateAttribute("modelScale", Sdf.ValueTypeNames.Float).Set(s)
                st = scale_stats.setdefault(k, {"n": 0, "s": [], "werr": [], "herr": [], "model": model_of[k]})
                st["n"] += 1
                st["s"].append(s)
                st["werr"].append(abs(entry["dims"]["width"] * s - float(rec["size"][i][1])) /
                                  max(float(rec["size"][i][1]), 1e-6))
                st["herr"].append(abs(entry["dims"]["height"] * s - float(rec["size"][i][2])) /
                                  max(float(rec["size"][i][2]), 1e-6))
                for pi, pp in enumerate(entry.get("paintPrims", [])):
                    target = stage.GetPrimAtPath(f"{path}/{pp['prim']}")
                    if not target:
                        missing_paint += 1
                        continue
                    key = (model_of[k], pi, tuple(round(c, 5) for c in color))
                    mp = paint_mats.get(key)
                    if mp is None:
                        h = hashlib.md5(repr(key).encode()).hexdigest()[:10]
                        mp = paint_material(stage, f"/Sim/Materials/Paint_{h}", pp, color)
                        paint_mats[key] = mp
                    UsdShade.MaterialBindingAPI.Apply(target).Bind(mp)
            else:
                proto_b, proto_c = body_paths[k], cabin_paths[k]
                body = UsdGeom.Cube.Define(stage, f"{path}/Body")
                body.GetPrim().GetReferences().AddInternalReference(Sdf.Path(proto_b))
                UsdGeom.Gprim(body).GetDisplayColorAttr().Set([Gf.Vec3f(*color)])
                head = UsdGeom.Cube.Define(stage, f"{path}/Cabin")
                head.GetPrim().GetReferences().AddInternalReference(Sdf.Path(proto_c))
                UsdGeom.Gprim(head).GetDisplayColorAttr().Set([Gf.Vec3f(0.045, 0.05, 0.058)])
            for t in range(T):
                x, y, z = pos[t, i]
                tr.Set(Gf.Vec3d(round(float(x), 3), round(float(y), 3), round(float(z), 3)), t)
                ro.Set(round(float(yaw[t, i]), 2), t)
        else:
            path = f"/Sim/Pedestrians/P{aid}"
            root = UsdGeom.Xform.Define(stage, path)
            xf = UsdGeom.Xformable(root)
            tr, ro = xf.AddTranslateOp(), xf.AddRotateYOp()
            prim = root.GetPrim()
            prim.CreateAttribute("blueprint", Sdf.ValueTypeNames.String).Set(bp_id)
            prim.CreateAttribute("actorId", Sdf.ValueTypeNames.Int).Set(aid)
            prim.CreateAttribute("kind", Sdf.ValueTypeNames.String).Set(kind)
            vi, plan = peds["actors"][i]
            proto = peds["protos"][vi]
            prof = proto["profile"]
            prim.CreateAttribute("pedVariant", Sdf.ValueTypeNames.String).Set(prof["variant"]["name"])
            prim.CreateAttribute("pedBody", Sdf.ValueTypeNames.String).Set(prof["body"]["name"])
            prim.CreateAttribute("pedHeight", Sdf.ValueTypeNames.Float).Set(round(prof["height"], 3))
            prim.CreateAttribute("walkClip", Sdf.ValueTypeNames.String).Set(plan["walk"]["name"])
            prim.CreateAttribute("idleClip", Sdf.ValueTypeNames.String).Set(plan["idle"]["name"])
            for t in range(T):
                x, y, z = pos[t, i]
                tr.Set(Gf.Vec3d(round(float(x), 3), round(float(y), 3), round(float(z), 3)), t)
                ro.Set(round(float(yaw[t, i]), 2), t)
            peds_to_usd.author_actor(stage, path, proto["info"], plan)

    # ---------------------------------------------------------------- signals
    for k, s in enumerate(signals):
        path = f"/Sim/Signals/S{k:03d}"
        g = UsdGeom.Sphere.Define(stage, path)
        g.GetRadiusAttr().Set(0.32)
        UsdGeom.Xformable(g).AddTranslateOp().Set(Gf.Vec3d(s["x"], s["y"], s["z"]))
        col = UsdGeom.Gprim(g).GetDisplayColorAttr()
        prim = g.GetPrim()
        prim.CreateAttribute("junction", Sdf.ValueTypeNames.String).Set(s["junction"])
        prim.CreateAttribute("axis", Sdf.ValueTypeNames.String).Set(s["axis"])
        state = prim.CreateAttribute("state", Sdf.ValueTypeNames.String)
        for t, name in enumerate(s["states"]):
            col.Set([Gf.Vec3f(*SIGNAL_RGB[name])], t)
            state.Set(name, t)
    stage.Save()
    return stage, {"paint_materials": len(paint_mats), "missing_paint_prims": missing_paint,
                   "scale": scale_stats}


def orientation_report(rec):
    """Front (+X after glb_to_usd.py's normalisation, turned by rotateY) against the motion vector at speed."""
    pos, yaw, speed = rec["pos"], rec["yaw"], rec["speed"]
    kind = np.array(rec["kind"])
    T = pos.shape[0]
    tele = set()
    for t, aid in zip(rec.get("tele_tick", []), rec.get("tele_actor", [])):
        tele.add((int(t), int(aid)))
    rows = []
    for i in np.nonzero(kind == "vehicle")[0]:
        order = np.argsort(speed[:, i])[::-1]
        for t in order[:12]:
            t = int(t)
            if t <= 0 or t >= T - 1 or speed[t, i] < 3.0:
                continue
            aid = int(rec["ids"][i])
            if any((tt, aid) in tele for tt in (t - 1, t, t + 1)):
                continue
            d = pos[t + 1, i] - pos[t - 1, i]
            if math.hypot(d[0], d[2]) < 1e-4:
                continue
            bearing = math.degrees(math.atan2(-d[2], d[0]))
            err = (float(yaw[t, i]) - bearing + 180.0) % 360.0 - 180.0
            rows.append((float(speed[t, i]), aid, str(rec["blueprint"][i]), t, float(yaw[t, i]), bearing, err))
            break
    rows.sort(reverse=True)
    print("heading    : front (+X, rotateY) vs the motion vector at each car's fastest tick (central difference)")
    for sp, aid, bp, t, y, b, e in rows[:5]:
        print(f"  V{aid:<4d} {bp:22s} tick {t:4d} speed {sp:5.2f} m/s  yaw {y:8.2f}  motion {b:8.2f}  "
              f"front error {e:+6.2f} deg")
    if rows:
        errs = np.array([abs(r[6]) for r in rows])
        print(f"  {len(rows)} cars checked: mean |error| {errs.mean():.2f} deg, max {errs.max():.2f} deg, "
              f">5 deg on {int((errs > 5).sum())}")


def verify_stage(path):
    stage = Usd.Stage.Open(path)
    prims = list(stage.Traverse())
    in_scope = lambda p, s: str(p.GetPath().GetParentPath()) == s
    veh = [p for p in prims if in_scope(p, "/Sim/Vehicles")]
    ped = [p for p in prims if in_scope(p, "/Sim/Pedestrians")]
    print(f"USD open    : {path}")
    print(f"  time range: {stage.GetStartTimeCode()}..{stage.GetEndTimeCode()} at "
          f"{stage.GetTimeCodesPerSecond()} tc/s (fps {stage.GetFramesPerSecond()})")
    print(f"  prims     : {len(prims)} ({len(veh)} vehicle Xforms, {len(ped)} pedestrian Xforms)")
    for p in (veh + ped)[:2]:
        ops = UsdGeom.Xformable(p).GetOrderedXformOps()
        tr, ro = ops[0], ops[1]
        ts, rs = tr.GetTimeSamples(), ro.GetTimeSamples()
        print(f"  {p.GetPath()}: translate {ts[0]:.3f} -> {tr.Get(ts[0])}, {ts[-1]:.3f} -> {tr.Get(ts[-1])}; "
              f"rotateY {rs[0]:.3f} -> {ro.Get(rs[0]):.2f}, {rs[-1]:.3f} -> {ro.Get(rs[-1]):.2f}")
    return stage


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2011)
    ap.add_argument("--lat", type=float, default=40.80955)
    ap.add_argument("--lon", type=float, default=-73.95905)
    ap.add_argument("--radius", type=float, default=400.0)
    ap.add_argument("--vehicles", type=int, default=100)
    ap.add_argument("--walkers", type=int, default=60)
    ap.add_argument("--warmup", type=int, default=100, help="ticks before recording")
    ap.add_argument("--ticks", type=int, default=1200, help="recorded ticks (60 s at 20 Hz)")
    ap.add_argument("--dt", type=float, default=0.05)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=os.path.join(REPO, "out", "usd", "sim"))
    ap.add_argument("--tiles", default=os.path.join(REPO, "client", "public", "tiles"))
    ap.add_argument("--keep-ambient", action="store_true", help="keep the city's background traffic")
    ap.add_argument("--recycle-after", type=float, default=21.0,
                    help="seconds a car may stand with nothing ahead before it is re-placed (0: never)")
    ap.add_argument("--from-npz", default="",
                    help="rebuild the USD from a recorded sim_recording.npz instead of driving the core")
    ap.add_argument("--models", default=os.path.join(REPO, "out", "usd", "models", "models.json"),
                    help="glb_to_usd.py manifest; vehicle prototypes reference its layers")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    if a.from_npz:
        rec = np.load(a.from_npz, allow_pickle=False)
        T = rec["pos"].shape[0]
        proto_sizes = {}
        for bid, kind, size in zip(rec["blueprint"], rec["kind"], rec["size"]):
            if str(kind) == "vehicle":
                proto_sizes.setdefault(str(bid).split(".", 1)[1], tuple(float(v) for v in size))
        signals = []
        ns, ew = rec["sig_ns"], rec["sig_ew"]
        for (jid, xy) in zip(rec["sig_junction_id"], rec["sig_junction_api_xy"]):
            jx, jy, jz = api_to_shared(float(xy[0]), float(xy[1]), 0.0)
            for axis, codes, off in (("north_south", ns, -2.0), ("east_west", ew, 2.0)):
                signals.append({"junction": str(jid), "axis": axis,
                                "x": jx + off, "y": jy + 4.0, "z": jz + off,
                                "states": [SIGNAL_NAME[int(c)] for c in codes]})
        models = load_model_manifest(a.models)
        usd_path = os.path.join(a.out, "sim.usda")
        print(f"recording  : {a.from_npz} ({os.path.getsize(a.from_npz)} bytes), {T} ticks, "
              f"{rec['pos'].shape[1]} actors")
        print(f"models     : {a.models if models else 'none (box proxies)'}")
        peds = peds_to_usd.prepare(rec)
        print(f"walkers    : {len(peds['actors'])} -> {len(peds['protos'])} UsdSkel prototypes "
              f"(../models/peds, prepared in {peds['secs']:.1f} s)")
        stage, stats = write_usd(usd_path, rec, proto_sizes, signals, models, peds)
        print(f"USD        : {usd_path} ({os.path.getsize(usd_path)} bytes)")
        if models:
            made = models["models"]
            tex = models.get("texture_bytes", 0)
            print(f"prototypes : {len(made)} layers, {sum(m['triangles'] for m in made.values())} triangles, "
                  f"{sum(m['layer_bytes'] for m in made.values()) / 1e6:.1f} MB usda; "
                  f"textures {len(models.get('texture_files', []))} files, {tex / 1e6:.1f} MB")
            for name, m in sorted(made.items()):
                f = m["facing"]
                print(f"  {name:16s} {m['lod']} {m['triangles']:>7d} tris  len {m['dims']['length']:5.2f} "
                      f"wid {m['dims']['width']:5.2f} hgt {m['dims']['height']:4.2f} m  front={f['source']} "
                      f"(head z {f['head_lamp_z'] if f['head_lamp_z'] is None else round(f['head_lamp_z'], 2)}, "
                      f"tail z {f['tail_lamp_z'] if f['tail_lamp_z'] is None else round(f['tail_lamp_z'], 2)}, "
                      f"front wheel z {f['front_wheel_z'] if f['front_wheel_z'] is None else round(f['front_wheel_z'], 2)}, "
                      f"rear wheel z {f['rear_wheel_z'] if f['rear_wheel_z'] is None else round(f['rear_wheel_z'], 2)}) "
                      f"rotY {f['rotation_y_deg']:+.0f}")
        print(f"paint      : {stats['paint_materials']} per-colour materials, "
              f"{stats['missing_paint_prims']} paint prims unresolved")
        print("scaling    : uniform from recorded length; width/height sanity")
        for k, st in sorted(stats["scale"].items()):
            sv = np.array(st["s"])
            print(f"  {k:12s} -> {st['model']:16s} {st['n']:3d} cars  scale {sv.mean():.4f} "
                  f"[{sv.min():.4f},{sv.max():.4f}]  width err mean {np.mean(st['werr']) * 100:4.1f}% "
                  f"max {np.max(st['werr']) * 100:4.1f}%  height err max {np.max(st['herr']) * 100:4.1f}%")
        orientation_report(rec)
        verify_stage(usd_path)
        peds_to_usd.report(usd_path, rec, peds)
        return

    rng = random.Random(a.seed)

    client = spatialtwin.Client(a.host, a.port)
    client.set_timeout(300.0)
    world = client.get_world()
    print(f"core       : API {client.get_server_version()} / client {client.get_client_version()}")
    world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=a.dt))
    m = world.get_map()
    here = m.geolocation_to_location(a.lat, a.lon)
    back = m.transform_to_geolocation(here)
    sh = api_to_shared(here.x, here.y, here.z)
    print(f"origin     : geo_origin={m.geo_origin}  here={here}")
    print(f"geolocation: ({a.lat}, {a.lon}) -> API ({here.x:.3f}, {here.y:.3f}, {here.z:.3f}) -> "
          f"shared ({sh[0]:.3f}, {sh[1]:.3f}, {sh[2]:.3f})  (back {back.latitude:.6f}, {back.longitude:.6f})")
    print(f"tile       : {int(math.floor(sh[0] / TILE))}_{int(math.floor(sh[2] / TILE))} "
          f"(W 120th St & Amsterdam Ave -> tile 2_-6)")

    world.get_spectator().set_transform(Transform(here + Location(-60, -60, 55), Rotation(pitch=-35, yaw=45)))
    print(f"loading    : {world.wait_until_loaded()}")
    if not a.keep_ambient:
        print(f"ambient    : {world.set_ambient_traffic(vehicles=0, walkers=0)} (the page's own traffic emptied)")

    lib = world.get_blueprint_library()
    t0 = time.time()
    vehicles, walkers, junctions, spawn_points = spawn_traffic(world, m, lib, here, a.radius, a.vehicles, a.walkers, rng)
    actors = vehicles + [w for w, _ in walkers]
    controllers = [ai for _, ai in walkers]
    if not actors:
        raise SystemExit("nothing spawned; is the core up and the area loaded?")

    # static per-actor data: blueprint, bounding box, paint
    descs = {d.id: d for d in world.get_actors()}
    ids, kinds, bps, sizes, colors = [], [], [], [], []
    for act in actors:
        d = descs.get(act.id)
        bb = d.bounding_box
        kind = "vehicle" if act.type_id.startswith("vehicle.") else "walker"
        ids.append(act.id)
        kinds.append(kind)
        bps.append(act.type_id)
        # API extent (x forward, y left, z up) -> (length, width, height)
        sizes.append((2 * bb.extent.x, 2 * bb.extent.y, 2 * bb.extent.z))
        col = act.attributes.get("color") or ""
        if col:
            colors.append(tuple(int(float(v)) for v in col.split(",")))
        else:
            colors.append((0, 0, 0))
    proto_sizes = {}
    for bid, kind, size in zip(bps, kinds, sizes):
        if kind == "vehicle":
            proto_sizes.setdefault(bid, size)

    # short warm-up: the cars leave the spawn points, the walkers spread over the corners
    for _ in range(a.warmup):
        world.tick()
    print(f"warm-up    : {a.warmup} ticks ({a.warmup * a.dt:.2f} s); {len(actors)} actors addressed")

    signal_items = [j for j in junctions if j.signalized]
    n_ticks, N = a.ticks, len(ids)
    pos = np.zeros((n_ticks, N, 3), dtype=np.float32)
    yaw = np.zeros((n_ticks, N), dtype=np.float32)
    speed = np.zeros((n_ticks, N), dtype=np.float32)
    ns_code = np.zeros(n_ticks, dtype=np.uint8)
    ew_code = np.zeros(n_ticks, dtype=np.uint8)
    ns_left = np.zeros(n_ticks, dtype=np.float32)
    ew_left = np.zeros(n_ticks, dtype=np.float32)
    stamps = np.zeros(n_ticks, dtype=np.float32)
    frames = np.zeros(n_ticks, dtype=np.int64)

    veh_by_id = {v.id: v for v in vehicles}
    veh_idx = [k for k in range(N) if kinds[k] == "vehicle"]
    stall = np.zeros(N, dtype=np.float32)
    tele = []                                   # (tick, actor index, from, to)
    tw = time.time()
    for t in range(n_ticks):
        frames[t] = world.tick()
        snap = world.get_snapshot()
        stamps[t] = snap.timestamp
        for k in range(N):
            d = snap.find(ids[k])
            if d is None:
                continue
            loc, rot, vel = d["transform"]["location"], d["transform"]["rotation"], d["velocity"]
            x, y, z = api_to_shared(loc["x"], loc["y"], loc["z"])
            pos[t, k] = (x, y, z)
            yaw[t, k] = rot["yaw"]
            speed[t, k] = math.sqrt(vel["x"] ** 2 + vel["y"] ** 2 + vel["z"] ** 2)
        if a.recycle_after > 0:
            for k in veh_idx:
                if speed[t, k] >= 0.15:
                    stall[k] = 0.0
                    continue
                stall[k] += a.dt
                if stall[k] <= a.recycle_after:
                    continue
                v = veh_by_id[ids[k]]
                ob = v.get_obstacle_ahead(25.0, 2.2)
                if ob is not None and ob["distance"] <= 6.0:
                    continue                    # queued behind someone: let the queue drain
                here3 = pos[t, k]
                spot = None
                for _ in range(80):
                    cand = rng.choice(spawn_points)
                    cx, cy, cz = api_to_shared(cand.location.x, cand.location.y, cand.location.z)
                    if all(abs(cx - pos[t, j, 0]) > 25 or abs(cz - pos[t, j, 2]) > 25
                           for j in range(N) if j != k):
                        spot = (cand, cx, cy, cz)
                        break
                if spot is None:
                    continue
                cand, cx, cy, cz = spot
                v.set_transform(cand)
                v.set_autopilot(True)       # clears next/turn/dead and snaps to the lane at the new pose
                tv = v.get_transform()      # where it actually stands: the spawn point was 0.3 m over the ground
                nx, ny, nz = api_to_shared(tv.location.x, tv.location.y, tv.location.z)
                tele.append((t, k, tuple(float(q) for q in here3), (nx, ny, nz)))
                pos[t, k] = (nx, ny, nz)
                yaw[t, k] = tv.rotation.yaw
                speed[t, k] = 0.0
                stall[k] = 0.0
        lt = world.get_traffic_light_state(90.0)          # north-south approaches
        ns_code[t], ns_left[t] = SIGNAL_CODE[lt.state], lt.time_left
        lt = world.get_traffic_light_state(0.0)           # east-west approaches
        ew_code[t], ew_left[t] = SIGNAL_CODE[lt.state], lt.time_left
        if t % 200 == 0 or t == n_ticks - 1:
            print(f"  tick {t:4d}/{n_ticks} ({t * a.dt:5.1f} s sim, {time.time() - tw:5.1f} s wall)")
    print(f"recorded   : {n_ticks} ticks, {N} actors, {stamps[-1] - stamps[0]:.2f} s sim, "
          f"{time.time() - tw:.1f} s wall")

    # ---------------------------------------------------------------- verification
    net = RoadNet(a.tiles)
    cars0 = pos[0][np.array(kinds) == "vehicle"]
    in_tile = [(float(x), float(z)) for (x, y, z) in cars0
               if 1024.0 <= x < 1536.0 and -3072.0 <= z < -2560.0]
    d2 = [q for q in (net.nearest(x, z, own_only=True) for x, z in in_tile) if q]
    dall = [q for q in (net.nearest(x, z, span=1) for (x, y, z) in cars0) if q]
    if d2:
        print(f"road check : tile 2_-6: {len(d2)} first-tick vehicles inside; nearest road centreline "
              f"max {max(q[0] for q in d2):.2f} m, mean {sum(q[0] for q in d2) / len(d2):.2f} m; "
              f"max outside carriageway {max(q[0] - q[1] / 2 for q in d2):+.2f} m")
    if dall:
        print(f"             all tiles round the area: {len(dall)} vehicles; max "
              f"{max(q[0] for q in dall):.2f} m, max outside carriageway "
              f"{max(q[0] - q[1] / 2 for q in dall):+.2f} m")

    # heading vs motion, the sampled yaw against the next step's displacement
    dx, dz = pos[1:, :, 0] - pos[:-1, :, 0], pos[1:, :, 2] - pos[:-1, :, 2]
    step_speed = np.hypot(dx, dz) / a.dt
    moving = step_speed > 2.0
    if tele:                                    # a re-placement is a jump, not motion: leave it out of the heading test
        for t, k, _, _ in tele:
            moving[t - 1:t + 1, k] = False        # the step into and out of the jump
    if moving.any():
        hy = np.radians(yaw[:-1])
        hx, hz = np.cos(hy), -np.sin(hy)
        dot = np.clip((dx * hx + dz * hz) / np.maximum(np.hypot(dx, dz), 1e-9), -1, 1)
        err = np.degrees(np.arccos(dot))[moving]
        print(f"heading    : {int(moving.sum())} moving samples ({moving.mean() * 100:.1f}% of all), "
              f"motion vs rotateY yaw: mean {err.mean():.2f} deg, median {np.median(err):.2f}, "
              f"p99 {np.percentile(err, 99):.2f}, max {err.max():.2f}; >45 deg on {int((err > 45).sum())}, "
              f">90 deg on {int((err > 90).sum())} samples (single-tick lane-change / turn transients)")
    vmask = np.array(kinds) == "vehicle"
    print(f"speeds     : vehicles mean {speed[:, vmask].mean():.2f} max {speed[:, vmask].max():.2f} m/s; "
          f"pedestrians mean {speed[:, ~vmask].mean():.2f} max {speed[:, ~vmask].max():.2f} m/s")

    # ---------------------------------------------------------------- recording
    rec = {
        "ids": np.array(ids, dtype=np.int64),
        "kind": np.array(kinds),
        "blueprint": np.array(bps),
        "size": np.array(sizes, dtype=np.float32),
        "color_srgb": np.array(colors, dtype=np.uint8),
        "color_lin": np.array([[srgb_to_linear(c) for c in rgb] for rgb in colors], dtype=np.float32),
        "pos": pos, "yaw": yaw, "speed": speed,
        "time": stamps, "frame": frames,
        "sig_ns": ns_code, "sig_ns_left": ns_left, "sig_ew": ew_code, "sig_ew_left": ew_left,
        "sig_junction_id": np.array([j.id for j in signal_items]),
        "sig_junction_api_xy": np.array([[j.location.x, j.location.y] for j in signal_items], dtype=np.float32),
        "tele_tick": np.array([q[0] for q in tele], dtype=np.int64),
        "tele_actor": np.array([ids[q[1]] for q in tele], dtype=np.int64),
        "tele_from": np.array([q[2] for q in tele], dtype=np.float32).reshape(-1, 3),
        "tele_to": np.array([q[3] for q in tele], dtype=np.float32).reshape(-1, 3),
        "here_api": np.array([here.x, here.y, here.z], dtype=np.float32),
        "lat": np.float64(a.lat), "lon": np.float64(a.lon), "dt": np.float64(a.dt),
    }
    npz_path = os.path.join(a.out, "sim_recording.npz")
    np.savez_compressed(npz_path, **rec)
    print(f"stalls     : {len(tele)} vehicle re-placed after {a.recycle_after:.0f} s standing "
          f"(the core recycles only its own traffic, not API actors)")
    print(f"recording  : {npz_path} ({os.path.getsize(npz_path)} bytes)")

    # ---------------------------------------------------------------- USD
    signals = []
    for j in signal_items:
        jx, jy, jz = api_to_shared(j.location.x, j.location.y, j.location.z)
        for axis, codes in (("north_south", ns_code), ("east_west", ew_code)):
            off = 2.0 if axis == "east_west" else -2.0
            signals.append({
                "junction": j.id, "axis": axis,
                "x": jx + off, "y": jy + 4.0, "z": jz + off,
                "states": [SIGNAL_NAME[int(c)] for c in codes],
            })
    usd_path = os.path.join(a.out, "sim.usda")
    models = load_model_manifest(a.models)
    peds = peds_to_usd.prepare(rec)
    write_usd(usd_path, rec, proto_sizes, signals, models, peds)
    print(f"USD        : {usd_path} ({os.path.getsize(usd_path)} bytes)")
    verify_stage(usd_path)
    peds_to_usd.report(usd_path, rec, peds)
    print(f"total      : {time.time() - t0:.1f} s")
    for act in reversed(controllers + actors):
        try:
            act.destroy()
        except spatialtwin.SpatialTwinError:
            pass


if __name__ == "__main__":
    main()
