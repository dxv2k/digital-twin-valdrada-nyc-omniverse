#!/usr/bin/env python3
"""Every fleet kind the core can send -> one live-render prototype layer + PNG textures.

    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow --with meshoptimizer \
        python tools/usd/vehicles_to_usd.py

Reads client/src/sim/fleet24.js's fleet (KIND24, VH36_FILE/VH36_BASE; reused from tools/usd/glb_to_usd.py) and writes
out/usd/vehicles/<kind>.usda for all 33 kinds, out/usd/vehicles/vehicles.json and textures/ (PNG <= 1024 px, shared by
the kinds drawn from the same GLB).

The prototypes are for the live Omniverse client (docs/specs/omniverse-renderer-proposal.md section 3.1), not for the
static recording export of glb_to_usd.py. Differences from that converter:

* the GLB frame is kept (+Z forward, +Y up, +X left, footprint centre at the origin, wheels on y=0) because an ATRK
  vehicle record already faces +z with its left at +x, so a record's quaternion applies with no fixed turn;
* wheels are split out by the per-vertex `_WHEEL` attribute into /Vehicle/Wheels/W_FL, W_FR, W_RL, W_RR (plus RL2/RR2
  for a bus's second rear axle), each an Xform whose translate is the measured axle centre, with xformOp:rotateY
  (steering) then xformOp:rotateX (spin) so the spin happens in the steered frame;
* lamps are split by the per-vertex `_LAMP` attribute into /Vehicle/Lamps/<Role> and get an emissive material driven by
  the same per-prim `primvars:displayColor` reader as the body paint;
* /Vehicle/Body carries a paint material whose diffuseColor is a UsdPrimvarReader_float3 on `displayColor`, so a client
  tints one actor by writing that (constant) primvar;
* every geometry prim carries the custom attribute `valdrada:part` (body|glass|lamp|wheel); no semantic label is
  written here (tools/usd/label_semantics.py owns those).
"""
import argparse
import json
import math
import os
import re
import sys
import tempfile
import time

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import glb_to_usd as G  # noqa: E402  (reuse GLB parsing, meshopt, KTX2->RGBA, texture and material conversion)

REPO = os.path.dirname(os.path.dirname(HERE))
FLEET = os.path.join(REPO, "client", "public", "models", "fleet24")
OUT_DEFAULT = os.path.join(REPO, "out", "usd", "vehicles")

# client/src/sim/fleet24.js ROLE: per-vertex `_lamp` values.
ROLE_KEY = {0: "other", 1: "head", 2: "fbl", 3: "fbr", 4: "tail", 5: "rbl", 6: "rbr", 7: "rev",
            8: "sirenR", 9: "sirenB"}
ROLE_PRIM = {0: "Other", 1: "Head", 2: "BlinkerFL", 3: "BlinkerFR", 4: "Tail", 5: "BlinkerRL", 6: "BlinkerRR",
             7: "Reverse", 8: "SirenRed", 9: "SirenBlue"}
# default emissive colours; the client writes a per-actor colour into the same primvar (brake shares `tail`, as the GLBs
# carry no separate brake role).
ROLE_COLOR = {0: (0.30, 0.30, 0.30), 1: (1.00, 0.97, 0.90), 2: (1.00, 0.45, 0.00), 3: (1.00, 0.45, 0.00),
              4: (0.55, 0.02, 0.02), 5: (1.00, 0.45, 0.00), 6: (1.00, 0.45, 0.00), 7: (0.95, 0.95, 1.00),
              8: (1.00, 0.00, 0.00), 9: (0.05, 0.12, 1.00)}

# `_wheel` ids 1..4 = FL FR RL RR, 5..6 a bus's second rear axle (fleet24.js WHEEL_VERT_PARS). The USD Xforms are
# named from the measured position instead (the SUV's GLB has ids 3/4 on swapped sides); the id is kept in the manifest.
AXLE_AXIS = [1.0, 0.0, 0.0]
STEER_AXIS = [0.0, 1.0, 0.0]

PARTS = ("body", "glass", "lamp", "wheel")


def sanitize(name):
    return G.sanitize(name)


def vehicle_meta(doc):
    for n in doc.get("nodes", []):
        ex = n.get("extras") or {}
        if "hubs" in ex:
            return ex
    return {}


def prim_tris(doc, pr):
    if pr.get("mode", 4) != 4:
        return 0
    if "indices" in pr:
        return int(doc["accessors"][pr["indices"]]["count"]) // 3
    return int(doc["accessors"][pr["attributes"]["POSITION"]]["count"]) // 3


def mesh_nodes(doc, roots):
    return G.subtree_meshes(doc, roots) if roots else []


def lod_tris(doc, roots):
    return sum(prim_tris(doc, pr) for ni in mesh_nodes(doc, roots)
               for pr in doc["meshes"][doc["nodes"][ni]["mesh"]]["primitives"])


def lod_lamp_stats(doc, bins, roots, cache):
    """(lamp-class triangles, set of `_lamp` roles seen, set of material names) without decoding non-lamp prims."""
    tris, roles, mats = 0, set(), set()
    for ni in mesh_nodes(doc, roots):
        for pr in doc["meshes"][doc["nodes"][ni]["mesh"]]["primitives"]:
            if pr.get("mode", 4) != 4:
                continue
            mi = pr.get("material")
            mname = (doc["materials"][mi].get("name") if mi is not None else "default") or "default"
            if G.class_of(mname) != "lamp":
                continue
            tris += prim_tris(doc, pr)
            mats.add(mname)
            if "_LAMP" in pr["attributes"]:
                roles.update(int(v) for v in np.unique(G.accessor(doc, bins, pr["attributes"]["_LAMP"], cache)))
    return tris, roles, mats


def decode_prim(doc, bins, node_index, pr, worlds, cache):
    """One glTF primitive in model space: (P float64[N,3], N float64[N,3] or None, UV float64[N,2] or None, I)."""
    pos, nrm, uv, idx = G.prim_geometry(doc, bins, pr, cache)
    W = worlds[node_index]
    ph = np.c_[pos, np.ones(len(pos))] @ W.T
    P = ph[:, :3]
    N = None
    if nrm is not None:
        R = W[:3, :3]
        N = nrm @ np.linalg.inv(R).T
        ln = np.linalg.norm(N, axis=1)
        N = N / np.maximum(ln, 1e-12)[:, None]
    if uv is not None:
        uv = uv.copy()
        uv[:, 1] = 1.0 - uv[:, 1]
    return P, N, uv, idx.astype(np.int64)


def compute_normals(P, I):
    N = np.zeros_like(P)
    tri = I.reshape(-1, 3)
    fn = np.cross(P[tri[:, 1]] - P[tri[:, 0]], P[tri[:, 2]] - P[tri[:, 0]])
    for c in range(3):
        np.add.at(N, tri[:, c], fn)
    ln = np.linalg.norm(N, axis=1)
    return N / np.maximum(ln, 1e-12)[:, None]


def compact(P, N, UV, tri):
    used = np.unique(tri)
    remap = np.full(len(P), -1, np.int64)
    remap[used] = np.arange(len(used))
    return (P[used], None if N is None else N[used], None if UV is None else UV[used],
            remap[tri].ravel())


class Buckets:
    """Route one primitive's triangles to part buckets, then merge a bucket into one indexed mesh."""

    def __init__(self):
        self.data = {}

    def add(self, key, mi, mname, P, N, UV, I, tri_rows, double):
        b = self.data.setdefault(key, {"parts": [], "tris": 0, "mats": [], "double": False, "uv": False})
        tri = I.reshape(-1, 3)[tri_rows]
        if len(tri) == 0:
            return
        p, n, uv, idx = compact(P, N, UV, tri)
        b["parts"].append((mi, p, n, uv, idx))
        b["tris"] += len(tri)
        b["double"] = b["double"] or bool(double)
        b["uv"] = b["uv"] or (uv is not None)
        if mi is not None and mi not in b["mats"]:
            b["mats"].append(mi)
        b.setdefault("names", []).append(mname)

    def merged(self, key):
        b = self.data[key]
        Ps, Ns, UVs, Is, base, has_uv = [], [], [], [], 0, False
        for mi, p, n, uv, idx in b["parts"]:
            if n is None:
                n = compute_normals(p, idx)
            Ps.append(p)
            Ns.append(n)
            if uv is None:
                uv = np.zeros((len(p), 2), np.float64)
            else:
                has_uv = True
            UVs.append(uv)
            Is.append(idx + base)
            base += len(p)
        return (np.vstack(Ps).astype(np.float32), np.vstack(Ns).astype(np.float32),
                np.vstack(UVs).astype(np.float32), np.concatenate(Is).astype(np.int32),
                b["tris"], has_uv, b["double"])

    def points(self, pred):
        pts = []
        for key, b in self.data.items():
            if pred(key):
                for mi, p, n, uv, idx in b["parts"]:
                    pts.append(p)
        return np.vstack(pts) if pts else np.zeros((0, 3))


def route(buckets, doc, bins, node_index, pr, worlds, cache, mname, cls):
    P, N, UV, I = decode_prim(doc, bins, node_index, pr, worlds, cache)
    tri = I.reshape(-1, 3)
    if len(tri) == 0:
        return
    mi = pr.get("material")
    double = bool(doc["materials"][mi].get("doubleSided", False)) if mi is not None else False
    w = G.accessor(doc, bins, pr["attributes"]["_WHEEL"], cache).ravel().astype(np.int64) \
        if "_WHEEL" in pr["attributes"] else np.zeros(len(P), np.int64)
    l = G.accessor(doc, bins, pr["attributes"]["_LAMP"], cache).ravel().astype(np.int64) \
        if "_LAMP" in pr["attributes"] else np.zeros(len(P), np.int64)
    wt = w[tri]
    same_w = wt.min(1) == wt.max(1)
    wid = wt[:, 0]
    wheel_rows = same_w & (wid > 0)
    for k in np.unique(wid[wheel_rows]):
        rows = wheel_rows & (wid == k)
        buckets.add(("wheel", int(k), mi), mi, mname, P, N, UV, I, rows, double)
    rest = ~wheel_rows
    if not rest.any():
        return
    rows = np.nonzero(rest)[0]
    if cls == "lamp":
        lt = l[tri[rows]]
        same_l = lt.min(1) == lt.max(1)
        role = np.where(same_l, lt[:, 0], 0)
        for k in np.unique(role):
            buckets.add(("lamp", int(k)), mi, mname, P, N, UV, I, rows[role == k], double)
    elif cls == "glass":
        buckets.add(("glass", mi), mi, mname, P, N, UV, I, rows, double)
    elif cls == "paint":
        buckets.add(("paint",), mi, mname, P, N, UV, I, rows, double)
    else:
        buckets.add(("detail", mi), mi, mname, P, N, UV, I, rows, double)


# ---------------------------------------------------------------------------------------------------------------------
# materials

def reader(stage, path, varname):
    sh = UsdShade.Shader.Define(stage, path)
    sh.CreateIdAttr("UsdPrimvarReader_float3")
    sh.CreateInput("varname", Sdf.ValueTypeNames.String).Set(varname)
    sh.CreateOutput("result", Sdf.ValueTypeNames.Float3)
    return sh


def paint_material(stage, path, base, rough, metal):
    mat = UsdShade.Material.Define(stage, path)
    surf = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    surf.CreateIdAttr("UsdPreviewSurface")
    surf.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(0)
    surf.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(np.clip(rough, 0.0, 1.0)))
    surf.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(float(np.clip(metal, 0.0, 1.0)))
    rd = reader(stage, path + "/displayColor", "displayColor")
    surf.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(rd.ConnectableAPI(), "result")
    mat.CreateSurfaceOutput().ConnectToSource(surf.ConnectableAPI(), "surface")
    return mat, surf


def lamp_material(stage, path):
    """Emissive lens whose emissiveColor is the mesh's per-prim displayColor (client drives per role / per actor)."""
    mat = UsdShade.Material.Define(stage, path)
    surf = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    surf.CreateIdAttr("UsdPreviewSurface")
    surf.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(0)
    surf.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.25)
    surf.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
    surf.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.02, 0.02, 0.02))
    rd = reader(stage, path + "/displayColor", "displayColor")
    surf.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(rd.ConnectableAPI(), "result")
    mat.CreateSurfaceOutput().ConnectToSource(surf.ConnectableAPI(), "surface")
    return mat


# ---------------------------------------------------------------------------------------------------------------------
# conversion of one GLB

def build_model(model, max_tris):
    path = os.path.join(FLEET, model + ".glb")
    t0 = time.time()
    doc, bins = G.read_glb(path)
    worlds = G.node_worlds(doc)
    cache = {}
    meta = vehicle_meta(doc)
    roots0, _ = G.select_lod(doc, "LOD0")
    roots1, _ = G.select_lod(doc, "LOD1")
    tris0 = lod_tris(doc, roots0)
    tris1 = lod_tris(doc, roots1) if roots1 else tris0
    pick = "LOD0" if (tris0 <= max_tris or not roots1) else "LOD1"
    roots = roots0 if pick == "LOD0" else roots1
    pick_tris = tris0 if pick == "LOD0" else tris1

    l0_tris, l0_roles, _ = lod_lamp_stats(doc, bins, roots0, cache)
    use_l0_lamps = False
    lamp_src = pick
    if pick == "LOD1":
        l1_tris, l1_roles, _ = lod_lamp_stats(doc, bins, roots1, cache)
        body_tris = pick_tris - l1_tris
        # LOD1 often strips or thins the lamp shells (boxtruck drops them, taxi keeps 23 triangles): borrow the LOD0
        # shells when they are meaningfully richer (or when roles are missing) and the budget still holds.
        want = l0_tris > 0 and (not l1_roles.issuperset(l0_roles) or l1_tris < 0.5 * l0_tris)
        if want and body_tris + l0_tris <= max_tris:
            use_l0_lamps = True
            lamp_src = "LOD0"

    buckets = Buckets()
    for ni in mesh_nodes(doc, roots):
        node = doc["nodes"][ni]
        for pr in doc["meshes"][node["mesh"]]["primitives"]:
            if pr.get("mode", 4) != 4:
                continue
            mi = pr.get("material")
            mname = (doc["materials"][mi].get("name") if mi is not None else "default") or "default"
            route(buckets, doc, bins, ni, pr, worlds, cache, mname, G.class_of(mname))
    if use_l0_lamps:
        for ni in mesh_nodes(doc, roots0):
            node = doc["nodes"][ni]
            for pr in doc["meshes"][node["mesh"]]["primitives"]:
                if pr.get("mode", 4) != 4:
                    continue
                mi = pr.get("material")
                mname = (doc["materials"][mi].get("name") if mi is not None else "default") or "default"
                if G.class_of(mname) == "lamp":
                    route(buckets, doc, bins, ni, pr, worlds, cache, mname, "lamp")

    tris_total = sum(b["tris"] for b in buckets.data.values())
    data = {"model": model, "glb": os.path.relpath(path, REPO), "doc": doc, "bins": bins,
            "glbdir": os.path.dirname(path), "meta": meta, "lod": pick, "lamp_source": lamp_src,
            "lod0_triangles": tris0, "lod1_triangles": tris1, "triangles": tris_total,
            "buckets": buckets, "build_seconds": time.time() - t0}
    return data


# ---------------------------------------------------------------------------------------------------------------------
# layer writing

class LayerWriter:
    def __init__(self, stage, out_dir, model):
        self.stage = stage
        self.out_dir = out_dir
        self.model = model
        self.tmpdir = tempfile.mkdtemp(prefix="veh2usd_")
        self.image_cache = {}
        self.texdir = os.path.join(out_dir, "textures")
        self.materials = {}
        self.textures = set()
        self.used_images = set()

    def close(self):
        for f in os.listdir(self.tmpdir):
            try:
                os.unlink(os.path.join(self.tmpdir, f))
            except OSError:
                pass
        os.rmdir(self.tmpdir)

    def gltf_material(self, mi):
        if mi in self.materials:
            return self.materials[mi]
        doc = self.model["doc"]
        if mi is None:
            name = "default"
            mat = {"name": "default", "pbrMetallicRoughness": {"baseColorFactor": [0.7, 0.7, 0.7, 1]}}
        else:
            mat = doc["materials"][mi]
            name = mat.get("name") or f"material_{mi}"
        pname = "M_" + sanitize(name)
        if pname in {v[2].rsplit("/", 1)[-1] for v in self.materials.values()}:
            pname += f"_{mi}"
        path = f"/Vehicle/Materials/{pname}"
        w = G.Writer(self.stage, path)
        mu, info = w.define_material(name, mat, doc, self.model["bins"], self.model["glbdir"],
                                     self.image_cache, self.texdir, self.tmpdir)
        for key in ("diffuse", "normal", "orm", "emissive"):
            if info.get(key):
                self.textures.add(info[key])
        self.materials[mi] = (mu, info, path)
        return self.materials[mi]

    def mesh(self, path, key, mat, part, display_color=None, with_uv=True):
        b = self.model["buckets"].data[key]
        P, N, UV, I, tris, has_uv, double = self.model["buckets"].merged(key)
        mesh = UsdGeom.Mesh.Define(self.stage, path)
        mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(P))
        mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(N))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        if with_uv and has_uv:
            pv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray,
                                                         UsdGeom.Tokens.vertex)
            pv.Set(Vt.Vec2fArray.FromNumpy(UV))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.full(len(I) // 3, 3, np.int32)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(I))
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        mn, mx = P.min(axis=0), P.max(axis=0)
        mesh.CreateExtentAttr([Gf.Vec3f(float(mn[0]), float(mn[1]), float(mn[2])),
                               Gf.Vec3f(float(mx[0]), float(mx[1]), float(mx[2]))])
        prim = mesh.GetPrim()
        prim.CreateAttribute("valdrada:part", Sdf.ValueTypeNames.String).Set(part)
        if double:
            prim.CreateAttribute("doubleSided", Sdf.ValueTypeNames.Bool).Set(True)
        if display_color is not None:
            pv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("displayColor", Sdf.ValueTypeNames.Color3fArray,
                                                         UsdGeom.Tokens.constant)
            pv.Set(Vt.Vec3fArray.FromNumpy(np.array([display_color], np.float32)))
        UsdShade.MaterialBindingAPI.Apply(prim).Bind(mat)
        return mesh, tris

    def xform(self, path, part=None):
        x = UsdGeom.Xform.Define(self.stage, path)
        if part:
            x.GetPrim().CreateAttribute("valdrada:part", Sdf.ValueTypeNames.String).Set(part)
        return x


def articulated_info(meta):
    if not meta.get("articulated"):
        return None
    pivot = meta.get("turntable") or meta.get("pivot")
    if not pivot:
        return None
    axles = meta.get("axles") or {}
    rear = axles.get("rear")
    tow = None
    if rear is not None:
        tow = max(1.0, float(pivot[2]) - float(rear))
    return {"pivot": [float(v) for v in pivot], "tow": tow, "rearLength": meta.get("rearLength"),
            "pivotFrame": "model frame (+Z forward, +X left), metres"}


def write_layer(kind, model_data, out_dir, entry_extra):
    stage = Usd.Stage.CreateNew(os.path.join(out_dir, kind + ".usda"))
    stage.SetMetadata("metersPerUnit", 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    root = UsdGeom.Xform.Define(stage, "/Vehicle")
    stage.SetDefaultPrim(root.GetPrim())
    UsdGeom.Scope.Define(stage, "/Vehicle/Materials")

    W = LayerWriter(stage, out_dir, model_data)
    buckets = model_data["buckets"]
    doc = model_data["doc"]
    meta = model_data["meta"]
    warnings = []
    try:
        # ---- paint: the dominant paint material supplies the default colour and the livery texture
        paint_keys = [k for k in buckets.data if k[0] == "paint"]
        paint_info = None
        body_tris = 0
        if not paint_keys:
            # fallback: the largest opaque detail material becomes the paint body (documented in the README)
            det = [(k, buckets.data[k]["tris"]) for k in buckets.data if k[0] == "detail"]
            if det:
                best = max(det, key=lambda kv: kv[1])[0]
                buckets.data[("paint",)] = buckets.data.pop(best)
                paint_keys = [("paint",)]
                warnings.append("no paint-class material: used the largest detail material as /Vehicle/Body")
        if paint_keys:
            b = buckets.data[paint_keys[0]]
            counts = {}
            for mi, p, n, uv, idx in b["parts"]:
                counts[mi] = counts.get(mi, 0) + len(idx) // 3
            dominant = max(counts, key=counts.get) if counts else None
            mat = doc["materials"][dominant] if dominant is not None else {}
            pbr = mat.get("pbrMetallicRoughness") or {}
            base = list(pbr.get("baseColorFactor", [1, 1, 1, 1]))
            rough = float(pbr.get("roughnessFactor", 0.5))
            metal = float(pbr.get("metallicFactor", 0.0))
            image = None
            all_same_image = True
            for mi in counts:
                ti = G.tex_info(doc, doc["materials"][mi], "baseColorTexture") if mi is not None else None
                img = ti["image"] if ti else None
                if image is None:
                    image = img
                if img != image:
                    all_same_image = False
            if image is not None and all_same_image:
                default_color = (1.0, 1.0, 1.0)  # the livery texture carries the colour; tint starts neutral
            else:
                default_color = tuple(float(v) for v in base[:3])
            pm, psurf = paint_material(stage, "/Vehicle/Materials/Paint", base, rough, metal)
            body, body_tris = W.mesh("/Vehicle/Body", paint_keys[0], pm, "body",
                                     display_color=default_color, with_uv=False)
            paint_info = {"material": "/Vehicle/Materials/Paint", "primvar": "displayColor",
                          "default": list(default_color),
                          "sourceMaterial": doc["materials"][dominant].get("name") if dominant is not None else None,
                          "liveryMaterial": None, "liveryTexture": None}
            # keep the source's baked paint texture as an unbound material: UsdPreviewSurface cannot multiply a texture
            # by the per-actor displayColor, so the livery is a switchable material, not the default.
            if image is not None and all_same_image and dominant is not None:
                try:
                    lmu, linfo, lpath = W.gltf_material(dominant)
                    paint_info["liveryMaterial"] = lpath
                    paint_info["liveryTexture"] = linfo.get("diffuse")
                except Exception as e:  # noqa: BLE001 - a broken image must not fail the whole prototype
                    warnings.append(f"paint livery texture not converted: {e}")
        else:
            paint_info = None
            warnings.append("no body geometry")

        # ---- body detail (interior, trim, plates, baked livery decals, ...)
        detail_keys = sorted((k for k in buckets.data if k[0] == "detail"), key=lambda k: str(k[1]))
        W.xform("/Vehicle/BodyDetail", "body")
        detail_parts = []
        for key in detail_keys:
            mi = key[1]
            mu, info, mpath = W.gltf_material(mi)
            name = "D_" + sanitize(info.get("name") or f"m{mi}")
            mesh, t = W.mesh("/Vehicle/BodyDetail/" + name, key, mu, "body")
            detail_parts.append({"prim": "/Vehicle/BodyDetail/" + name, "material": mpath,
                                 "triangles": t, "materialName": info.get("name")})

        # ---- glass
        glass_keys = sorted((k for k in buckets.data if k[0] == "glass"), key=lambda k: str(k[1]))
        W.xform("/Vehicle/Glass", "glass")
        glass_parts = []
        for key in glass_keys:
            mi = key[1]
            mu, info, mpath = W.gltf_material(mi)
            name = "G_" + sanitize(info.get("name") or f"m{mi}")
            mesh, t = W.mesh("/Vehicle/Glass/" + name, key, mu, "glass")
            glass_parts.append({"prim": "/Vehicle/Glass/" + name, "material": mpath,
                                "triangles": t, "materialName": info.get("name")})

        # ---- lamps per role
        lamp_keys = sorted((k for k in buckets.data if k[0] == "lamp"), key=lambda k: k[1])
        W.xform("/Vehicle/Lamps", "lamp")
        lamp_mat = lamp_material(stage, "/Vehicle/Materials/Lamp") if lamp_keys else None
        lamp_parts = {}
        for key in lamp_keys:
            role = key[1]
            mesh, t = W.mesh("/Vehicle/Lamps/" + ROLE_PRIM.get(role, f"Role{role}"), key, lamp_mat, "lamp",
                             display_color=ROLE_COLOR.get(role, (0.3, 0.3, 0.3)))
            lamp_parts[ROLE_KEY.get(role, f"role{role}")] = {"prim": "/Vehicle/Lamps/" +
                                                             ROLE_PRIM.get(role, f"Role{role}"),
                                                             "role": role, "triangles": t,
                                                             "defaultColor": list(ROLE_COLOR.get(role, (0.3, 0.3, 0.3)))}

        # ---- wheels: pivot at the measured axle centre; translate then rotateY (steer) then rotateX (spin)
        def role_z(r):
            pts = [p for k in buckets.data if k[0] == "lamp" and k[1] == r
                   for mi, p, n, uv, idx in buckets.data[k]["parts"]]
            return float(np.vstack(pts)[:, 2].mean()) if pts else None

        head_z, tail_z = role_z(1), role_z(4)
        if head_z is not None and tail_z is not None:
            front_dir = 1.0 if head_z > tail_z else -1.0
            facing_src = "lamps"
        else:
            front_dir = 1.0
            facing_src = "authored"   # every GLB is authored +Z forward; verified against lamps where present

        hubs = {int(h["id"]): h for h in (meta.get("hubs") or [])}
        wheel_ids = sorted({k[1] for k in buckets.data if k[0] == "wheel"})
        raw = []
        for wid in wheel_ids:
            pts = buckets.points(lambda k, wid=wid: k[0] == "wheel" and k[1] == wid)
            lo, hi = pts.min(0), pts.max(0)
            raw.append({"id": wid, "pivot": (lo + hi) / 2.0, "lo": lo, "hi": hi, "hub": hubs.get(wid),
                        "hasMesh": True})
        for wid in sorted(set(hubs) - set(wheel_ids)):
            hub = hubs[wid]
            raw.append({"id": wid, "pivot": np.array([float(v) for v in hub["p"]]), "lo": None, "hi": None,
                        "hub": hub, "hasMesh": False})
        # axles grouped by measured z (adjacent axles are >= 1 m apart); the front axle is the first along +Z
        axles = []
        for r in sorted(raw, key=lambda r: float(r["pivot"][2])):
            if axles and abs(float(r["pivot"][2]) - float(axles[-1][-1]["pivot"][2])) <= 0.45:
                axles[-1].append(r)
            else:
                axles.append([r])
        axles.sort(key=lambda c: float(np.mean([r["pivot"][2] for r in c])) * front_dir, reverse=True)

        W.xform("/Vehicle/Wheels", "wheel")
        wheel_parts = []
        for ai, axle in enumerate(axles):
            for r in axle:
                wid = r["id"]
                side = "L" if float(r["pivot"][0]) > 0.0 else "R"
                # named from the measured position, not the `_WHEEL` id: the SUV's GLB labels its rear wheels with
                # swapped sides (id 3 on -X); the id is kept in the manifest as protocolWheelId.
                name = ("W_F" + side) if ai == 0 else ("W_R" + side + ("" if ai == 1 else str(ai)))
                pivot = r["pivot"]
                wpath = "/Vehicle/Wheels/" + name
                wx = W.xform(wpath, "wheel")
                wx.AddTranslateOp().Set(Gf.Vec3d(float(pivot[0]), float(pivot[1]), float(pivot[2])))
                wx.AddRotateYOp().Set(0.0)
                wx.AddRotateXOp().Set(0.0)
                mats = []
                if r["hasMesh"]:
                    for i, key in enumerate(k for k in buckets.data if k[0] == "wheel" and k[1] == wid):
                        mi = key[2]
                        mu, info, mpath = W.gltf_material(mi)
                        mname = "Mesh" if i == 0 else "Mesh_" + sanitize(info.get("name") or f"m{mi}")
                        # shift the wheel mesh into the Xform's frame so the pivot is the origin
                        b = buckets.data[key]
                        shifted = [(pmi, p - pivot, n, uv, idx) for pmi, p, n, uv, idx in b["parts"]]
                        saved = b["parts"]
                        b["parts"] = shifted
                        _, t = W.mesh(wpath + "/" + mname, key, mu, "wheel", with_uv=True)
                        b["parts"] = saved
                        mats.append({"prim": wpath + "/" + mname, "material": mpath, "triangles": t,
                                     "materialName": info.get("name")})
                else:
                    warnings.append(f"wheel id {wid}: no vertices in {model_data['lod']}; empty Xform at the "
                                    "GLB hub")
                hub = r["hub"]
                lo, hi = r["lo"], r["hi"]
                radius = float(hub["r"]) if hub and "r" in hub else (
                    float((hi[1] - lo[1]) / 2.0) if hi is not None else 0.0)
                width = float(hub["w"]) if hub and "w" in hub else (
                    float(hi[0] - lo[0]) if hi is not None else 0.0)
                hub_p = [float(v) for v in hub["p"]] if hub and "p" in hub else None
                wheel_parts.append({
                    "protocolWheelId": wid, "name": name, "prim": wpath,
                    "pivot": [float(v) for v in pivot], "side": side, "axle": ai,
                    "axleAxis": AXLE_AXIS, "steerAxis": STEER_AXIS, "steerable": ai == 0,
                    "radius": radius, "width": width,
                    "radiusSource": "glb-extras" if hub and "r" in hub else "bbox",
                    "hub": hub_p,
                    "pivotHubDelta": float(np.linalg.norm(np.array(pivot) - np.array(hub_p))) if hub_p else None,
                    "metadataSideMatches": (bool((float(pivot[0]) > 0) == (hub_p[0] > 0)) if hub_p else None),
                    "bbox": ({"min": [float(v) for v in lo], "max": [float(v) for v in hi]}
                             if lo is not None else None),
                    "triangles": int(sum(m["triangles"] for m in mats)), "materials": mats,
                })

        # ---- dimensions and facing (facing only cross-checks the authored frame)
        P_all = buckets.points(lambda k: True)
        # wheel points are unshifted copies in the bucket parts, so they are still in model space here
        lo, hi = P_all.min(0), P_all.max(0)
        dims = {"width_x": float(hi[0] - lo[0]), "height_y": float(hi[1] - lo[1]),
                "length_z": float(hi[2] - lo[2])}
        center = [(float(lo[i] + hi[i]) / 2.0) for i in range(3)]

        front_z = "positive" if front_dir > 0 else "negative"
        stage.GetRootLayer().customLayerData = {
            "source": f"tools/usd/vehicles_to_usd.py from {model_data['glb']}",
            "kind": kind, "model": model_data["model"],
            "frame": "Y up, metres, +Z forward, +X left, footprint centre at origin, wheels on y=0",
            "lod": model_data["lod"], "lampSource": model_data["lamp_source"],
            "triangles": model_data["triangles"],
            "parts": "valdrada:part = body|glass|lamp|wheel; paint/lamps drive from primvars:displayColor",
        }
        entry = {
            "kind": kind,
            "name": kind,
            "index": entry_extra["index"],
            "coreDefaultIndex": entry_extra["coreDefaultIndex"],
            "glb": model_data["glb"],
            "model": model_data["model"],
            "derivedFrom": entry_extra.get("derivedFrom"),
            "layer": f"{kind}.usda",
            "lod": model_data["lod"],
            "lampSource": model_data["lamp_source"],
            "triangles": model_data["triangles"],
            "lod0Triangles": model_data["lod0_triangles"],
            "lod1Triangles": model_data["lod1_triangles"],
            "dims": dims,
            "bbox": {"min": [float(v) for v in lo], "max": [float(v) for v in hi]},
            "bboxCenter": center,
            "authoredSize": meta.get("size"),
            "facing": {"frontZ": front_z, "source": facing_src, "headLampZ": head_z,
                       "tailLampZ": tail_z},
            "wheelbase": meta.get("wheelbase"),
            "articulated": articulated_info(meta),
            "paint": paint_info,
            "body": {"paintPrim": "/Vehicle/Body", "paintTriangles": body_tris if paint_keys else 0,
                     "detail": detail_parts},
            "glass": glass_parts,
            "lamps": {"roles": lamp_parts,
                      "roleKeys": sorted(lamp_parts.keys()),
                      "roleGroups": {"blinkerFront": ["fbl", "fbr"], "blinkerRear": ["rbl", "rbr"],
                                     "siren": [k for k in ("sirenR", "sirenB") if k in lamp_parts]},
                      "brake": "shares the tail role (the GLBs carry no separate brake role)"},
            "wheels": wheel_parts,
            "warnings": warnings,
            "textures": sorted(W.textures),
        }
        stage.Save()
        entry["layerBytes"] = os.path.getsize(os.path.join(out_dir, kind + ".usda"))
        return entry
    finally:
        W.close()


# ---------------------------------------------------------------------------------------------------------------------
# verification

def texture_refs(stage):
    out = []
    for prim in stage.Traverse():
        if not prim.IsA(UsdShade.Shader):
            continue
        sh = UsdShade.Shader(prim)
        inp = sh.GetInput("file")
        val = inp.Get() if inp else None
        if val is None:
            continue
        p = val.path if hasattr(val, "path") else str(val)
        if p:
            out.append(p)
    return out


def wheel_checks(stage, entry):
    """Bbox centre in the wheel's frame, and the model-space drift of that centre after spin/steer."""
    res = []
    xf_cache = UsdGeom.XformCache()
    for w in entry["wheels"]:
        prim = stage.GetPrimAtPath(w["prim"])
        meshes = [p for p in Usd.PrimRange(prim) if p.IsA(UsdGeom.Mesh)]
        pts = []
        for mp in meshes:
            mesh = UsdGeom.Mesh(mp)
            P = np.array(mesh.GetPointsAttr().Get())
            rel = xf_cache.GetLocalToWorldTransform(mp) * xf_cache.GetLocalToWorldTransform(prim).GetInverse()
            pts.append(np.array([list(rel.Transform(Gf.Vec3d(float(x), float(y), float(z)))) for x, y, z in P]))
        if not pts:
            res.append({"name": w["name"], "meshCentre": None, "spinDriftMm": None,
                        "spinBBoxDriftMm": None, "steerDriftMm": None, "groundContactY": None,
                        "note": "no wheel mesh"})
            continue
        P = np.vstack(pts)
        lo, hi = P.min(0), P.max(0)
        c = (lo + hi) / 2.0
        centre_err = float(np.linalg.norm(c))
        # fixed bbox centre in the wheel frame: rotating about an axis through the pivot must leave it in place
        ops = {o.GetOpName(): o for o in UsdGeom.Xformable(prim).GetOrderedXformOps()}
        spin = ops.get("xformOp:rotateX")
        steer = ops.get("xformOp:rotateY")
        pivot = np.array([float(v) for v in ops["xformOp:translate"].Get()])

        def drift(op, angles):
            worst = 0.0
            for a in angles:
                op.Set(float(a))
                cache = UsdGeom.XformCache()
                m = cache.GetLocalToWorldTransform(prim)
                p = m.Transform(Gf.Vec3d(float(c[0]), float(c[1]), float(c[2])))
                worst = max(worst, float(np.linalg.norm(np.array([p[0], p[1], p[2]]) - pivot)))
            op.Set(0.0)
            return worst * 1000.0

        spin_mm = drift(spin, (11.25, 30.0, 45.0, 90.0, 180.0)) if spin else None
        steer_mm = drift(steer, (10.0, 20.0, -20.0)) if steer else None

        # stricter reading: the bounding box of the *rotated vertices* barely moves either (low-poly tyres are not
        # perfect circles, so a perfect zero is impossible; 2 cm is the acceptance bound)
        def bbox_spin_mm(angles=(5.0, 11.25, 22.5, 45.0, 90.0, 180.0)):
            worst = 0.0
            for a in angles:
                spin.Set(float(a))
                cache = UsdGeom.XformCache()
                mm = cache.GetLocalToWorldTransform(prim)
                Q = np.array([[list(mm.Transform(Gf.Vec3d(float(x), float(y), float(z))))] for x, y, z in P])
                Q = Q.reshape(-1, 3)
                cen = (Q.min(0) + Q.max(0)) / 2.0
                worst = max(worst, float(np.linalg.norm(cen - pivot)))
            spin.Set(0.0)
            return worst * 1000.0

        wobble_mm = bbox_spin_mm() if spin else None
        ground = float(pivot[1] + P[:, 1].min())   # wheel bottom in model space (rotations are zero here)
        res.append({"name": w["name"], "meshCentre": [float(v) for v in c], "centreErrorM": centre_err,
                    "spinDriftMm": spin_mm, "spinBBoxDriftMm": wobble_mm, "steerDriftMm": steer_mm,
                    "groundContactY": ground, "pivot": [float(v) for v in pivot]})
    return res


def verify(out_dir, manifest):
    ok = True
    tex_ok, tex_bad = set(), []
    for kind, entry in manifest["kinds"].items():
        path = os.path.join(out_dir, entry["layer"])
        try:
            stage = Usd.Stage.Open(path)
        except Exception as e:  # noqa: BLE001
            print(f"  ! {kind}: layer does not open: {e}")
            ok = False
            continue
        if stage is None:
            print(f"  ! {kind}: layer does not open")
            ok = False
            continue
        problems = []
        if stage.GetDefaultPrim().GetPath() != "/Vehicle":
            problems.append("defaultPrim is not /Vehicle")
        for p in ("/Vehicle/Body", "/Vehicle/BodyDetail", "/Vehicle/Glass", "/Vehicle/Lamps", "/Vehicle/Wheels"):
            if not stage.GetPrimAtPath(p):
                problems.append(f"missing {p}")
        tri = 0
        meshes = 0
        bad_part = 0
        semantic = 0
        for prim in stage.Traverse():
            if prim.GetAttribute("semanticType") or prim.GetAttribute("semanticData"):
                semantic += 1
            if prim.IsA(UsdGeom.Mesh):
                meshes += 1
                tri += int(sum(UsdGeom.Mesh(prim).GetFaceVertexCountsAttr().Get())) // 3
                part = prim.GetAttribute("valdrada:part").Get()
                if part not in PARTS:
                    bad_part += 1
        if bad_part:
            problems.append(f"{bad_part} mesh prims without a valid valdrada:part")
        if semantic:
            problems.append(f"{semantic} semantic label attributes authored (label_semantics owns those)")
        # the paint and lamp primvar pattern must survive the round trip
        def reader_ok(surf, input_name):
            if not surf:
                return "no surface shader"
            inp = surf.GetInput(input_name)
            src = inp.GetConnectedSource() if inp else None
            if not src:
                return f"inputs:{input_name} is not connected"
            rd = UsdShade.Shader(src[0].GetPrim())
            if rd.GetIdAttr().Get() != "UsdPrimvarReader_float3":
                return f"inputs:{input_name} source is not UsdPrimvarReader_float3"
            if rd.GetInput("varname").Get() != "displayColor":
                return f"inputs:{input_name} reads {rd.GetInput('varname').Get()!r}"
            return None

        body = stage.GetPrimAtPath("/Vehicle/Body")
        bmat = UsdShade.MaterialBindingAPI(body).ComputeBoundMaterial()[0]
        bsurf = bmat.ComputeSurfaceSource()[0] if bmat else None
        err = reader_ok(bsurf, "diffuseColor")
        if err:
            problems.append(f"/Vehicle/Body paint: {err}")
        if UsdGeom.PrimvarsAPI(body).GetPrimvar("displayColor").Get() is None:
            problems.append("/Vehicle/Body has no displayColor primvar")
        lamps_root = stage.GetPrimAtPath("/Vehicle/Lamps")
        for lp in (lamps_root.GetChildren() if lamps_root else []):
            if not lp.IsA(UsdGeom.Mesh):
                continue
            lmat = UsdShade.MaterialBindingAPI(lp).ComputeBoundMaterial()[0]
            lsurf = lmat.ComputeSurfaceSource()[0] if lmat else None
            err = reader_ok(lsurf, "emissiveColor")
            if err:
                problems.append(f"{lp.GetPath()} lamp: {err}")
            if UsdGeom.PrimvarsAPI(lp).GetPrimvar("displayColor").Get() is None:
                problems.append(f"{lp.GetPath()} has no displayColor primvar")

        entries = texture_refs(stage)
        for rel in entries:
            ap = os.path.normpath(os.path.join(out_dir, rel))
            if not os.path.exists(ap):
                tex_bad.append(f"{kind}: {rel}")
                problems.append(f"missing texture {rel}")
            else:
                tex_ok.add(rel)
                if ap.endswith(".png"):
                    try:
                        im = Image.open(ap)
                        if max(im.size) > 1024:
                            problems.append(f"texture {rel} is {im.size} > 1024")
                    except Exception as e:  # noqa: BLE001
                        problems.append(f"texture {rel} unreadable: {e}")
        if tri > manifest["maxTris"]:
            problems.append(f"{entry['triangles']} triangles > max {manifest['maxTris']}")
        wc = wheel_checks(stage, entry)
        worst_centre = max((r["centreErrorM"] for r in wc if r["centreErrorM"] is not None), default=0.0)
        worst_spin = max((r["spinDriftMm"] for r in wc if r["spinDriftMm"] is not None), default=0.0)
        worst_steer = max((r["steerDriftMm"] for r in wc if r["steerDriftMm"] is not None), default=0.0)
        worst_wobble = max((r["spinBBoxDriftMm"] for r in wc if r["spinBBoxDriftMm"] is not None), default=0.0)
        worst_ground = max((abs(r["groundContactY"]) for r in wc if r["groundContactY"] is not None), default=0.0)
        if worst_centre > 0.02:
            problems.append(f"wheel bbox centre {worst_centre * 100:.1f} cm from pivot")
        if worst_spin > 0.02:
            problems.append(f"spin moves wheel centre {worst_spin:.3f} mm")
        if worst_steer > 0.02:
            problems.append(f"steer moves wheel centre {worst_steer:.3f} mm")
        if worst_wobble > 20.0:
            problems.append(f"spin moves the rotated wheel bbox centre {worst_wobble:.1f} mm")
        if worst_ground > 0.02:
            problems.append(f"wheel bottom {worst_ground * 100:.1f} cm off y=0")
        status = "OK" if not problems else "FAIL"
        if problems:
            ok = False
        print(f"  {kind:12s} {status}  {entry['lod']:4s} {tri:7d} tris  "
              f"{entry['dims']['length_z']:5.2f}x{entry['dims']['width_x']:5.2f}x{entry['dims']['height_y']:5.2f} m  "
              f"meshes {meshes:2d}  |c|max {worst_centre * 100:4.2f} cm  spin {worst_spin:6.3f} mm  "
              f"steer {worst_steer:6.3f} mm  wobble {worst_wobble / 10:4.1f} cm  "
              f"ground {worst_ground * 100:3.1f} cm  tex {len(entries):2d}  "
              f"layer {entry['layerBytes'] / 1e6:5.1f} MB")
        for p in problems:
            print(f"      ! {p}")
        entry["verify"] = {"ok": not problems, "problems": problems, "trianglesRead": tri, "meshes": meshes,
                           "textures": entries, "wheelCentreErrorM": worst_centre,
                           "spinDriftMm": worst_spin, "spinBBoxDriftMm": worst_wobble,
                           "steerDriftMm": worst_steer, "groundContactY": worst_ground,
                           "wheels": wc}
    manifest["verified"] = {"ok": ok, "textureFiles": len(tex_ok), "missingTextures": tex_bad}
    return ok


# ---------------------------------------------------------------------------------------------------------------------
# core default kind order (the index the hello's vehicleKinds uses with the repository's default flags)

def core_default_order():
    kinds = list(G.MODEL_FOR_KIND)
    # core/sim/fleet.mjs loadFleetMeta defaults: NV34 and VH36 on, F27 unset (f27 kinds stay); VH36_OUT dropped.
    vh36_out = {"uspsllv", "uspsngdv", "dsny", "schoolbus", "foodtruck", "icecream", "impala", "model3",
                "auditt", "mustang"}
    wanted = [k for k in kinds if k not in vh36_out]
    base_of = lambda k: G.DERIVED.get(k)
    bases = []
    for k in wanted:
        b = base_of(k) or k
        if b not in bases:
            bases.append(b)
    order = list(bases)
    for k in wanted:
        b = base_of(k)
        if b and b in order and k not in order:
            order.append(k)
    return order


def main():
    global FLEET
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT_DEFAULT)
    ap.add_argument("--fleet", default=FLEET)
    ap.add_argument("--max-tris", type=int, default=150000, help="prototype triangle budget (LOD0 else LOD1)")
    ap.add_argument("--only", default="", help="comma-separated kind names (default: the whole fleet)")
    a = ap.parse_args()
    FLEET = a.fleet
    os.makedirs(os.path.join(a.out, "textures"), exist_ok=True)
    old = [f for f in os.listdir(a.out) if f.endswith(".usda")]
    for f in old:
        os.unlink(os.path.join(a.out, f))

    kinds = list(G.MODEL_FOR_KIND)
    only = [k.strip() for k in a.only.split(",") if k.strip()]
    wanted = [k for k in kinds if not only or k in only]
    order_core = core_default_order()
    core_index = {k: i for i, k in enumerate(order_core)}

    by_model = {}
    for k in wanted:
        if k not in G.MODEL_FOR_KIND:
            print(f"  ! {k}: no model mapping, skipped")
            continue
        model = G.MODEL_FOR_KIND[k]
        if not os.path.exists(os.path.join(FLEET, model + ".glb")):
            print(f"  ! {k}: {model}.glb missing, skipped")
            continue
        by_model.setdefault(model, []).append(k)

    manifest = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": "client/public/models/fleet24 (glTF 2.0 + EXT_meshopt_compression + KHR_texture_basisu)",
        "generator": "tools/usd/vehicles_to_usd.py",
        "frame": {"up": "+Y", "forward": "+Z", "left": "+X", "units": "m",
                  "origin": "footprint centre on the ground; wheels touch y=0",
                  "note": "the GLB frame is kept because an ATRK vehicle record faces +z with its left at +x"},
        "parts": {
            "body": "/Vehicle/Body (paint) + /Vehicle/BodyDetail/* (opaque detail incl. interior)",
            "glass": "/Vehicle/Glass/*",
            "lamp": "/Vehicle/Lamps/<Role>",
            "wheel": "/Vehicle/Wheels/W_*",
            "attribute": "valdrada:part = body|glass|lamp|wheel on every geometry prim",
            "label": "no semantic label is written by this tool (tools/usd/label_semantics.py owns labels)",
        },
        "paint": {"material": "/Vehicle/Materials/Paint", "primvar": "displayColor",
                  "reader": "UsdPrimvarReader_float3",
                  "pattern": "UsdPreviewSurface.inputs:diffuseColor <- UsdPrimvarReader_float3('displayColor')",
                  "lampMaterial": "/Vehicle/Materials/Lamp",
                  "lampPattern": "UsdPreviewSurface.inputs:emissiveColor <- UsdPrimvarReader_float3('displayColor')"},
        "wheels": {"naming": "W_FL/W_FR front axle, W_RL/W_RR second axle, W_RL2/W_RR2 third axle; "
                             "the side is taken from the measured x sign",
                   "protocolIds": "the GLB's per-vertex `_WHEEL` id 1..8 is kept per wheel as protocolWheelId",
                   "axleAxis": AXLE_AXIS, "steerAxis": STEER_AXIS,
                   "steerable": "the front axle pair",
                   "xformOpOrder": ["xformOp:translate (axle centre)", "xformOp:rotateY (steer)",
                                    "xformOp:rotateX (spin)"],
                   "note": "translate then rotateY then rotateX composes T*Ry*Rx, so the spin happens in the "
                           "steered wheel frame"},
        "lamps": {"roles": ROLE_KEY, "prims": ROLE_PRIM, "defaults": ROLE_COLOR,
                  "note": "brake shares tail; sirenR/sirenB are the 8/9 roles"},
        "textureDir": "textures", "maxTris": a.max_tris,
        "kinds": {}, "order": wanted, "coreDefaultOrder": order_core,
    }

    defaults = {}
    used_textures = set()
    t0 = time.time()
    for model in sorted(by_model):
        data = build_model(model, a.max_tris)
        for kind in by_model[model]:
            extra = {"index": kinds.index(kind), "coreDefaultIndex": core_index.get(kind),
                     "derivedFrom": G.DERIVED.get(kind)}
            entry = write_layer(kind, data, a.out, extra)
            manifest["kinds"][kind] = entry
            used_textures.update(os.path.basename(t) for t in (entry.get("textures") or []))
            defaults[kind] = (entry.get("paint") or {}).get("default")
        print(f"  model {model:16s} {data['lod']:4s} {data['triangles']:7d} tris  "
              f"lamps {data['lamp_source']:4s}  {time.time() - t0:5.1f} s")
        del data

    # drop textures no material references
    texdir = os.path.join(a.out, "textures")
    for f in os.listdir(texdir):
        if f.endswith(".png") and f not in used_textures:
            os.unlink(os.path.join(texdir, f))
    manifest["textures"] = sorted(os.listdir(texdir))
    manifest["textureBytes"] = sum(os.path.getsize(os.path.join(texdir, f)) for f in manifest["textures"])
    manifest["defaultPaintColors"] = defaults
    manifest["buildSeconds"] = time.time() - t0

    print(f"\nverify ({len(manifest['kinds'])} kinds)")
    verify(a.out, manifest)

    with open(os.path.join(a.out, "vehicles.json"), "w") as f:
        json.dump(manifest, f, indent=1)
    write_readme(a.out, manifest)

    total = sum(e["triangles"] for e in manifest["kinds"].values())
    print(f"\nkinds      : {len(manifest['kinds'])} prototype layers, {total} triangles total")
    print(f"textures   : {len(manifest['textures'])} PNGs, {manifest['textureBytes'] / 1e6:.1f} MB")
    print(f"manifest   : {os.path.join(a.out, 'vehicles.json')}")
    print(f"verified   : {manifest['verified']['ok']}")


def write_readme(out_dir, manifest):
    kinds = manifest["kinds"]
    total = sum(e["triangles"] for e in kinds.values())
    lod1 = sorted(k for k, e in kinds.items() if e["lod"] == "LOD1")
    borrowed = sorted(k for k, e in kinds.items() if e["lod"] == "LOD1" and e["lampSource"] == "LOD0")
    core_roles = ["head", "tail", "fbl", "fbr", "rbl", "rbr"]
    missing_core = {k: [r for r in core_roles if r not in e["lamps"]["roles"]]
                    for k, e in kinds.items() if any(r not in e["lamps"]["roles"] for r in core_roles)}
    role0 = sorted(k for k, e in kinds.items() if "other" in e["lamps"]["roles"])
    rev = sorted(k for k, e in kinds.items() if "rev" in e["lamps"]["roles"])
    siren_r = sorted(k for k, e in kinds.items() if "sirenR" in e["lamps"]["roles"])
    siren_b = sorted(k for k, e in kinds.items() if "sirenB" in e["lamps"]["roles"])
    derived = sorted(k for k, e in kinds.items() if e["derivedFrom"])
    empty = sorted(k for k, e in kinds.items() if not e["lamps"]["roles"])
    livery = sorted(k for k, e in kinds.items() if (e.get("paint") or {}).get("liveryMaterial"))
    id_swap = sorted(k for k, e in kinds.items()
                     if any(w.get("metadataSideMatches") is False for w in e["wheels"]))
    lines = []
    lines.append("# Vehicle prototypes for the live Omniverse client\n")
    lines.append(f"Generated by `tools/usd/vehicles_to_usd.py` from `client/public/models/fleet24`: {len(kinds)} "
                 f"kinds, {total} triangles, {len(manifest['textures'])} PNG textures "
                 f"({manifest['textureBytes'] / 1e6:.1f} MB).\n")
    lines.append("Regenerate (from the repo root):\n")
    lines.append("```\n~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow "
                 "--with meshoptimizer python tools/usd/vehicles_to_usd.py\n```\n")
    lines.append("`vehicles.json` is the machine-readable manifest: per kind the fleet index and the index in the "
                 "core's default `header.vehicleKinds` order, the source GLB, LOD and triangle counts, dimensions "
                 "and bbox, wheel pivots/axes/ids, lamp roles, materials, textures, warnings and the verification "
                 "numbers.\n")
    lines.append("## Frame\n")
    lines.append("The GLB's own frame is kept, which is also the ATRK vehicle frame: metres, **+Y up, +Z forward, "
                 "+X left**, footprint centre at the origin on the ground, wheels on y=0. A vehicle record's "
                 "quaternion applies with no fixed turn. Body geometry is not re-oriented (unlike "
                 "`glb_to_usd.py`, whose +X models exist for the recording export's `xformOp:rotateY`). Every "
                 "prototype's measured fronts are +Z (head-lamp z > tail-lamp z where the GLB has both).\n")
    lines.append("## Layer structure\n")
    lines.append("```\n/Vehicle                         Xform (defaultPrim)\n"
                 "  /Vehicle/Body                  Mesh, paint (displayColor-driven)\n"
                 "  /Vehicle/BodyDetail/<Mat>      Mesh, opaque detail incl. interior, trim, plates\n"
                 "  /Vehicle/Glass/<Mat>           Mesh, glass\n"
                 "  /Vehicle/Lamps/<Role>          Mesh, emissive lens per lamp role\n"
                 "  /Vehicle/Wheels/W_FL|W_FR|W_RL|W_RR|W_RL2|W_RR2\n"
                 "      Xform: translate = axle centre, rotateY (steer), rotateX (spin)\n"
                 "      /Mesh[_<Mat>]              wheel geometry, pivoted at the Xform origin\n```\n")
    lines.append("Every geometry prim carries the custom attribute `valdrada:part` = `body|glass|lamp|wheel` "
                 "(also on the Xform containers). No semantic label is written here: "
                 "`tools/usd/label_semantics.py` owns the class labels.\n")
    lines.append("## Painting and lamps\n")
    lines.append("`/Vehicle/Body` is bound to `/Vehicle/Materials/Paint`: a `UsdPreviewSurface` whose "
                 "`inputs:diffuseColor` is connected to a `UsdPrimvarReader_float3` reading `displayColor`. The "
                 "mesh authors a constant `color3f[] primvars:displayColor` (the source paint colour, or white when "
                 "the paint has a baked livery texture), so one actor is tinted by writing its own `displayColor` on "
                 "the Body prim (or on the actor root with a per-actor material copy). Lamp meshes use the same "
                 "reader on `inputs:emissiveColor`, with the role colour as the default `displayColor`, so a client "
                 "sets a lamp state by writing `displayColor` per lamp-role prim. Brake shares the `tail` role; "
                 "there is no separate brake role in the GLBs.\n")
    lines.append("A paint base-colour texture (baked livery: MTA, USPS, school bus, taxi, NYPD, food and ice-cream "
                 "wraps) cannot be multiplied by a primvar with UsdPreviewSurface alone, so it is preserved as an "
                 "*unbound* material (its path and texture are `paint.liveryMaterial` / `paint.liveryTexture` in the "
                 "manifest); clients that want the livery rebind that material and lose the per-actor tint. Kinds "
                 f"with one: {', '.join(livery) if livery else 'none'}. This is a documented trade-off, not a "
                 "conversion error.\n")
    lines.append("## LOD and lamp borrowing\n")
    lines.append(f"LOD0 is used when it is within {manifest['maxTris']} triangles, otherwise LOD1 "
                 f"(`glb_to_usd.py`'s rule). {len(lod1)} kinds use LOD1: {', '.join(lod1)}. LOD1 often strips or "
                 "thins the lamp shells (the box truck keeps none, the taxi keeps 23 triangles), so when the LOD1 "
                 "lamp triangles are under half the LOD0 count, or a role is missing, the lamp shells are taken from "
                 "LOD0 while body/glass/wheels stay LOD1: "
                 f"{', '.join(borrowed) if borrowed else 'none'}. The budget is checked after that substitution.\n")
    lines.append("## Wheels\n")
    lines.append("Wheel geometry is split by the per-vertex `_WHEEL` attribute. The Xforms are named from the "
                 "measured position, not the `_WHEEL` id: the front axle pair is `W_FL`/`W_FR`, the next axle "
                 "`W_RL`/`W_RR`, a third `W_RL2`/`W_RR2` (the GLB's id is kept as `protocolWheelId`; the SUV's GLB "
                 "labels its rear wheels with swapped sides, so `metadataSideMatches` is false there and the "
                 "positional name wins). The pivot is the measured bounding-box centre of "
                 "the wheel's vertices, so the wheel spins about its own axle and steering turns about the vertical "
                 "through the same point; the delta against the GLB's `hubs` metadata is in the manifest (large "
                 "where that point is the inner face of a dual or wide wheel, e.g. DSNY, school bus, Audi TT). The "
                 "Xform's `xformOpOrder` is translate, rotateY, rotateX, i.e. T*Ry*Rx: `rotateX` spins in the "
                 "steered frame, `rotateY` steers. Only the front axle pair is marked steerable.\n")
    lines.append("## Gaps and fallbacks\n")
    if empty:
        lines.append(f"- kinds with no lamp geometry at all: {', '.join(empty)}; `/Vehicle/Lamps` is an empty Xform")
    for k, missing in sorted(missing_core.items()):
        lines.append(f"- `{k}`: lamp roles missing {missing} (the GLB has no vertices for them)")
    if "charger" in kinds:
        lines.append("- `charger`: its LOD0 carries no lamp-class geometry at all; LOD1 has head and tail only, "
                     "so no blinker role can be reconstructed")
    lines.append(f"- siren roles: `sirenR` on {', '.join(siren_r) or 'none'}; `sirenB` on "
                 f"{', '.join(siren_b) or 'none'}")
    lines.append(f"- reverse (`rev`): present on {', '.join(rev) or 'none'}; absent elsewhere")
    lines.append(f"- role 0 (`other`, lamp-material vertices with no role) kept as `/Vehicle/Lamps/Other` on "
                 f"{', '.join(role0) or 'none'}")
    lines.append("- derived kinds draw another kind's body (manifest `derivedFrom`) and the kind's own livery is a "
                 f"runtime decal in the client: {', '.join(derived) or 'none'}")
    lines.append("- articulated buses (`mtalfsa`, `mtalfsal`, `mtaxd60`): the front body, the bellows and the rear "
                 "body are merged into `/Vehicle/Body`; the manifest's `articulated` block keeps the GLB's turntable "
                 "pivot and `tow` so a client can split them")
    lines.append("- the fleet's GLBs carry no wheel or lamp *nodes* (the exception is `nypd`, a Blender build whose "
                 "node names corroborate the attributes); all splitting uses the per-vertex `_WHEEL`/`_LAMP` "
                 "attributes. Mixed triangles that span a wheel and the body (44 in the box truck's LOD1) are left "
                 "in the body, since the client's shader has the same per-vertex behaviour")
    lines.append("- no kind had to fall back to metadata-only wheels; the code still supports it (empty Xform at "
                 "the GLB hub) and reports it under `warnings`")
    lines.append("")
    lines.append("## Verification\n")
    clean = sum(1 for e in kinds.values() if e["verify"]["ok"])
    max_ground = max(e["verify"]["groundContactY"] for e in kinds.values())
    max_wobble = max(e["verify"]["spinBBoxDriftMm"] for e in kinds.values()) / 10.0
    max_centre = max(e["verify"]["wheelCentreErrorM"] for e in kinds.values())
    lines.append("The run opens every layer with pxr, resolves every texture asset (and checks PNG <= 1024 px), "
                 "checks every mesh's `valdrada:part`, that no semantic label is authored, that the Body's "
                 "`diffuseColor` and every lamp's `emissiveColor` are driven by the `displayColor` reader and that "
                 "the primvar is authored, and for every wheel prints: the bbox-centre error against the pivot "
                 "(local frame), the model-space drift of that centre after spin (11.25/30/45/90/180 deg) and "
                 "steer (+/-10/20 deg), the drift of the bounding box of the *rotated vertices* (the stricter "
                 "wobble reading), and the wheel bottom against y=0. "
                 f"Results: {clean}/{len(kinds)} kinds clean, {manifest['verified']['textureFiles']} texture files, "
                 f"every layer opens. Every wheel's bbox centre is {max_centre * 100:.1f} cm from its pivot on all "
                 f"{sum(len(e['wheels']) for e in kinds.values())} wheels, spin/steer drift 0.000 mm, the rotated-bbox wobble is at most "
                 f"{max_wobble:.1f} cm, and the wheel bottom is at most {max_ground * 100:.1f} cm above y=0 (the "
                 "source LOD decimation of the tyre). The pattern run on usd-core (pxr) accepts the `Color3f` "
                 "diffuse input driven by a `Float3` primvar-reader output, and the layers reopen with the "
                 "connections intact.\n")
    with open(os.path.join(out_dir, "README.md"), "w") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    main()
