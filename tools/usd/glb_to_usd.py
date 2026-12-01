#!/usr/bin/env python3
"""The fleet's GLB bodies (client/public/models/fleet24) -> OpenUSD prototype layers + PNG textures.

    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow --with meshoptimizer \
        python tools/usd/glb_to_usd.py --npz out/usd/sim/sim_recording.npz

Reads the blueprints actually present in the recorded sim, maps each to the GLB the client draws (client/src/sim/
fleet24.js KIND24, VH36_FILE, VH36_BASE), and writes one prototype layer per source GLB to out/usd/models/<name>.usda
plus out/usd/models/models.json for tools/usd/sim_to_usd.py.

The fleet24 GLBs are glTF 2.0 with EXT_meshopt_compression (decoded through the `meshoptimizer` Python wheel) and
KHR_texture_basisu UASTC KTX2 images (decoded through three.js's vendored Basis transcoder by
tools/usd/ktx2_to_rgba.mjs; Kit 106.5 cannot read KTX2). Images are downscaled to <= 1024 px and written as PNG under
out/usd/models/textures/.

Model frame -> USD: the GLBs are authored +Z forward, +Y up, origin at the footprint centre on the ground (fleet24.js).
Each layer's vertices are baked so the length lies along +X with the front at +X, the footprint centre at (0, 0) and
the wheels on y=0, matching the sim's xformOp:rotateY convention (local +X forward). Front/back is read from the
`_LAMP` roles (1 head, 4 tail) and cross-checked against `_WHEEL` (1/2 front, 3/4 rear); the result is recorded in
models.json. LOD0 is used when it is <= --max-tris (150k), otherwise LOD1 by node name.

Differences from the client's shaded look, by design of the target format: UsdPreviewSurface only, one material per
glTF material; the client's clearcoat, dirt, snow, wheel spin, lamp masks and runtime-decoded NYPD/TLC liveries have
no equivalent and are not reproduced. Paint materials are recorded in models.json so sim_to_usd.py can bind a
per-actor UsdPreviewSurface tinted by the actor's recorded colour (a UsdUVTexture `scale` multiply when the paint
atlas exists, a constant diffuseColor otherwise), mirroring fleet24.js's `diffuseColor.rgb *= vCol`.
"""
import argparse
import base64
import ctypes
import hashlib
import io
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import time

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FLEET = os.path.join(REPO, "client", "public", "models", "fleet24")
KTX2_JS = os.path.join(REPO, "tools", "usd", "ktx2_to_rgba.mjs")

# client/src/sim/fleet24.js: KIND24 + VH36_FILE / VH36_BASE (a derived kind draws its base's GLB)
MODEL_FOR_KIND = {
    "taxi": "taxi",
    "taxi2": "lincoln",            # KIND24.taxi2.base = 'lincoln' (deriveKind: Camry-sized MKZ body + TLC look)
    "lincoln": "lincoln",
    "suv": "suv",
    "charger": "charger",
    "impala": "impala",
    "mercedes": "mercedes",
    "mini": "mini",
    "van": "van",
    "boxtruck": "boxtruck",
    "police": "police",
    "ambulance": "ambulance",
    "minibus": "minibus",
    "firetruck": "firetruck",
    "model3": "model3",
    "auditt": "auditt",
    "mustang": "mustang",
    "mtaxd60": "mtaxd60",
    "mtalfsa": "mtalfsa",
    "mtalfsal": "mtalfsal",
    "mtaxd40": "mtaxd40",
    "mtalfs": "mtalfs",
    "taxinv200": "taxinv200",
    "nypd": "police",              # VH36_BASE.nypd = 'police' (the NYPD livery is a runtime decal)
    "uspsllv": "uspsllv",
    "uspsngdv": "uspsngdv",
    "dsny": "dsny",
    "schoolbus": "schoolbus",
    "stepvan": "van",              # VH36_BASE.stepvan = 'van'
    "cargovan": "van",             # VH36_BASE.cargovan = 'van'
    "boxtruck26": "boxtruck26_vh36",   # VH36_FILE.boxtruck26 = 'boxtruck26_vh36'
    "foodtruck": "foodtruck",
    "icecream": "icecream",
}
DERIVED = {"taxi2": "lincoln", "stepvan": "van", "cargovan": "van", "nypd": "police"}

# geometry classes of glTF materials (fleet24.js runtimeMaterial / makeTexture classify)
PAINT = re.compile(r"(^|[:/_])paint($|[:/_.])|_paint$|:paint$", re.I)
GLASS = re.compile(r"glass", re.I)
LAMP = re.compile(r"(^|[:/_.])(lamp|lens|siren|lampinner)($|[:/_.])", re.I)

CT = {5120: np.dtype("i1"), 5121: np.dtype("u1"), 5122: np.dtype("<i2"),
      5123: np.dtype("<u2"), 5125: np.dtype("<u4"), 5126: np.dtype("<f4")}
NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
NORM_DIV = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}


def sanitize(name):
    s = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in str(name))
    return s.strip("_") or "m"


def read_glb(path):
    raw = open(path, "rb").read()
    magic, version, length = struct.unpack_from("<III", raw, 0)
    if magic != 0x46546C67:
        raise SystemExit(f"{path}: not a GLB")
    doc, bins, off = None, [], 12
    while off < len(raw):
        clen, ctype = struct.unpack_from("<II", raw, off)
        off += 8
        chunk = raw[off:off + clen]
        if ctype == 0x4E4F534A:
            doc = json.loads(chunk.decode("utf-8"))
        elif ctype == 0x004E4942:
            bins.append(chunk)
        off += clen
    if doc is None:
        raise SystemExit(f"{path}: no JSON chunk")
    return doc, bins


def view_bytes(doc, bins, bvi):
    """Decoded bytes of one glTF bufferView (meshopt EXT_meshopt_compression included)."""
    bv = doc["bufferViews"][bvi]
    ext = (bv.get("extensions") or {}).get("EXT_meshopt_compression")
    if not ext:
        src = bins[bv.get("buffer", 0)]
        o = bv.get("byteOffset", 0)
        return src[o:o + bv["byteLength"]]
    import meshoptimizer as mo
    from meshoptimizer.decoder import lib as mo_lib
    src = bins[ext["buffer"]][ext["byteOffset"]:ext["byteOffset"] + ext["byteLength"]]
    if ext["mode"] == "ATTRIBUTES":
        # meshoptimizer's Python raw-dtype mode under-allocates; the float32 mode allocates correctly, then re-view.
        arr = mo.decode_vertex_buffer(ext["count"], ext["byteStride"], src)
        raw = arr.view(np.uint8)
        filt = ext.get("filter", "NONE")
        if filt != "NONE":
            fn = {"OCTAHEDRAL": mo.decode_filter_oct, "QUATERNION": mo.decode_filter_quat,
                  "EXPONENTIAL": mo.decode_filter_exp}[filt]
            raw = fn(raw.reshape(-1), ext["count"], ext["byteStride"]).view(np.uint8).reshape(-1, ext["byteStride"])
        return raw.tobytes()
    # INDICES / TRIANGLES both call meshopt_decodeIndexBuffer; the wrapper's uint32 destination is wrong for 2-byte
    # indices, so call the C function with an exactly sized byte buffer.
    isz, n = ext["byteStride"], ext["count"]
    dst = np.zeros(n * isz, np.uint8)
    s = np.frombuffer(src, np.uint8)
    rc = mo_lib.meshopt_decodeIndexBuffer(
        dst.ctypes.data_as(ctypes.c_void_p), n, isz,
        s.ctypes.data_as(ctypes.POINTER(ctypes.c_ubyte)), len(s))
    if rc:
        raise RuntimeError(f"meshopt index decode failed ({rc}) in bufferView {bvi}")
    return dst.tobytes()


def accessor(doc, bins, ai, cache):
    if ai in cache:
        return cache[ai]
    a = doc["accessors"][ai]
    dt = CT[a["componentType"]]
    nc = NC[a["type"]]
    raw = view_bytes(doc, bins, a["bufferView"])
    bv = doc["bufferViews"][a["bufferView"]]
    elem = nc * dt.itemsize
    stride = bv.get("byteStride") or elem
    off = a.get("byteOffset", 0)
    if stride == elem:
        arr = np.frombuffer(raw, dtype=dt, count=a["count"] * nc, offset=off).reshape(a["count"], nc)
    else:
        arr = np.ndarray((a["count"], nc), dtype=dt, buffer=raw, offset=off, strides=(stride, dt.itemsize))
    arr = np.array(arr)
    if a.get("normalized"):
        arr = arr.astype(np.float32) / NORM_DIV[a["componentType"]]
    cache[ai] = arr
    return arr


def node_matrix(n):
    if "matrix" in n:
        return np.array(n["matrix"], dtype=np.float64).reshape(4, 4).T
    t = np.array(n.get("translation", [0, 0, 0]), dtype=np.float64)
    s = np.array(n.get("scale", [1, 1, 1]), dtype=np.float64)
    q = n.get("rotation", [0, 0, 0, 1])
    x, y, z, w = (float(v) for v in q)
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    M = np.eye(4)
    M[:3, :3] = R * s
    M[:3, 3] = t
    return M


def node_worlds(doc):
    worlds = {}
    parents = {}
    for i, n in enumerate(doc.get("nodes", [])):
        for c in n.get("children", []):
            parents[c] = i

    def walk(i, M):
        n = doc["nodes"][i]
        W = M @ node_matrix(n)
        worlds[i] = W
        for c in n.get("children", []):
            walk(c, W)

    scenes = doc.get("scenes")
    roots = scenes[doc.get("scene", 0)]["nodes"] if scenes else [i for i in range(len(doc.get("nodes", []))) if i not in parents]
    for r in roots:
        walk(r, np.eye(4))
    return worlds


def select_lod(doc, token):
    """Topmost nodes whose name carries the LOD token ('LOD0' or '_L0_'-style), as subtrees."""
    alt = token.replace("LOD", "L") if token.startswith("LOD") else token
    pat = re.compile(r"(?:^|[^A-Z0-9])(?:" + token + "|" + alt + r")(?:[^0-9]|$)", re.I)
    worlds = node_worlds(doc)
    parents = {c: i for i, n in enumerate(doc.get("nodes", [])) for c in n.get("children", [])}
    hits = [i for i, n in enumerate(doc.get("nodes", []))
            if pat.search(n.get("name") or "")]
    out = []
    for i in hits:
        if not _ancestor_selected(parents.get(i), hits, parents):
            out.append(i)
    return out or None, worlds


def _ancestor_selected(i, hits, parents):
    while i is not None:
        if i in hits:
            return True
        i = parents.get(i)
    return False


def subtree_meshes(doc, roots):
    order, seen = [], set()

    def rec(i):
        if i in seen:
            return
        seen.add(i)
        n = doc["nodes"][i]
        if n.get("mesh") is not None:
            order.append(i)
        for c in n.get("children", []):
            rec(c)

    for r in roots:
        rec(r)
    return order


def mesh_tris(doc, mi):
    return sum(doc["accessors"][pr["indices"]]["count"] // 3 if "indices" in pr else
               doc["accessors"][pr["attributes"]["POSITION"]]["count"] // 3
               for pr in doc["meshes"][mi]["primitives"] if pr.get("mode", 4) == 4)


def prim_geometry(doc, bins, pr, cache):
    pos = accessor(doc, bins, pr["attributes"]["POSITION"], cache).astype(np.float64)
    nrm = accessor(doc, bins, pr["attributes"]["NORMAL"], cache).astype(np.float64) \
        if "NORMAL" in pr["attributes"] else None
    uv = accessor(doc, bins, pr["attributes"]["TEXCOORD_0"], cache).astype(np.float64) \
        if "TEXCOORD_0" in pr["attributes"] else None
    if "indices" in pr:
        idx = accessor(doc, bins, pr["indices"], cache).ravel().astype(np.int64)
    else:
        idx = np.arange(len(pos), dtype=np.int64)
    return pos, nrm, uv, idx


def gather(doc, bins, mesh_nodes, worlds, cache):
    """[(material index, positions, normals, uvs, indices)] in world space."""
    out = []
    for ni in mesh_nodes:
        n = doc["nodes"][ni]
        W = worlds[ni]
        R = W[:3, :3]
        for pr in doc["meshes"][n["mesh"]]["primitives"]:
            if pr.get("mode", 4) != 4:
                continue
            pos, nrm, uv, idx = prim_geometry(doc, bins, pr, cache)
            ph = np.c_[pos, np.ones(len(pos))] @ W.T
            P = ph[:, :3]
            N = None
            if nrm is not None:
                N = nrm @ np.linalg.inv(R).T
                ln = np.linalg.norm(N, axis=1)
                N = N / np.maximum(ln, 1e-12)[:, None]
            out.append({"mat": pr.get("material"), "P": P, "N": N, "UV": uv, "I": idx})
    return out


def decode_ktx2(ktx_bytes, tmpdir, layer=0):
    fin = os.path.join(tmpdir, "in.ktx2")
    fout = os.path.join(tmpdir, "out.rgba")
    open(fin, "wb").write(ktx_bytes)
    res = subprocess.run(["node", KTX2_JS, "--in", fin, "--out", fout, "--layer", str(layer)],
                         capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ktx2 decode failed: {res.stderr.strip() or res.stdout.strip()}")
    meta = json.loads(res.stdout.strip().splitlines()[-1])
    raw = open(fout, "rb").read()
    if len(raw) != meta["width"] * meta["height"] * 4:
        raise RuntimeError(f"ktx2 raw size {len(raw)} != {meta['width']}x{meta['height']}x4")
    return np.frombuffer(raw, np.uint8).reshape(meta["height"], meta["width"], 4), meta


def image_bytes(doc, bins, image, glbdir):
    if "bufferView" in image:
        bv = doc["bufferViews"][image["bufferView"]]
        src = bins[bv.get("buffer", 0)]
        o = bv.get("byteOffset", 0)
        return src[o:o + bv["byteLength"]], image.get("mimeType", "")
    uri = image.get("uri", "")
    if uri.startswith("data:"):
        head, data = uri.split(",", 1)
        raw = base64.b64decode(data) if ";base64" in head else data.encode("latin-1")
        return raw, head.split(";")[0].replace("data:", "")
    return open(os.path.join(glbdir, uri), "rb").read(), ""


IMAGE_CACHE = {}


def load_image(doc, bins, image_index, glbdir, cache, texture_dir, tmpdir):
    """-> (relative png path or None, width, height, bytes written)."""
    if image_index in cache:
        return cache[image_index]
    img = doc["images"][image_index]
    raw, mime = image_bytes(doc, bins, img, glbdir)
    digest = hashlib.sha1(raw).hexdigest()[:10]
    if digest in IMAGE_CACHE:
        cache[image_index] = IMAGE_CACHE[digest]
        return IMAGE_CACHE[digest]
    if mime == "image/ktx2" or raw[:12] == b"\xabKTX 20\xbb\r\n\x1a\n":
        arr, meta = decode_ktx2(raw, tmpdir)
        im = Image.fromarray(arr, "RGBA")
        if not np.any(arr[:, :, 3] != 255):
            im = im.convert("RGB")
    else:
        im = Image.open(io.BytesIO(raw))
        im.load()
        meta = {"width": im.width, "height": im.height}
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if ("A" in im.getbands() or im.mode == "P") else "RGB")
    if max(im.size) > 1024:
        im = im.copy()
        im.thumbnail((1024, 1024), Image.LANCZOS)
    name = f"{sanitize(img.get('name') or 'tex')}_{digest}.png"
    path = os.path.join(texture_dir, name)
    if not os.path.exists(path):
        im.save(path, "PNG", optimize=True)
    size = os.path.getsize(path)
    val = (f"textures/{name}", im.width, im.height, size)
    IMAGE_CACHE[digest] = val
    cache[image_index] = val
    return val


def texture_image(doc, ti):
    tex = doc["textures"][ti]
    if tex.get("source") is not None:
        return tex["source"]
    for ext in (tex.get("extensions") or {}).values():
        if isinstance(ext, dict) and ext.get("source") is not None:
            return ext["source"]
    return None


def tex_info(doc, mat, key):
    if key in ("baseColorTexture", "metallicRoughnessTexture"):
        node = (mat.get("pbrMetallicRoughness") or {}).get(key)
    else:
        node = mat.get(key)
    if not node or "index" not in node:
        return None
    return {"image": texture_image(doc, node["index"]), "scale": node.get("scale", 1.0),
            "texCoord": node.get("texCoord", 0)}


def class_of(name):
    if PAINT.search(name or ""):
        return "paint"
    if GLASS.search(name or ""):
        return "glass"
    if LAMP.search(name or ""):
        return "lamp"
    return "detail"


class Writer:
    def __init__(self, stage, path):
        self.stage = stage
        self.path = path

    def define_material(self, name, mat, doc, bins, glbdir, image_cache, texture_dir, tmpdir):
        """UsdPreviewSurface from a glTF material; returns (material path, info dict)."""
        p = self.path
        cls = class_of(name)
        pbr = mat.get("pbrMetallicRoughness") or {}
        base = list(pbr.get("baseColorFactor", [1, 1, 1, 1]))
        metal = float(pbr.get("metallicFactor", 1.0))
        rough = float(pbr.get("roughnessFactor", 1.0))
        alpha_mode = mat.get("alphaMode", "OPAQUE")
        opacity = None
        if cls == "glass":
            opacity = min(max(base[3], 0.05), 0.30)
            rough, metal = 0.06, 0.0
        elif alpha_mode == "BLEND":
            opacity = base[3]
        use_spec = int(mat.get("extensions", {}).get("KHR_materials_specular", {}).get("specularFactor", 1) < 0.5)

        mu = UsdShade.Material.Define(self.stage, p)
        surf = UsdShade.Shader.Define(self.stage, p + "/PreviewSurface")
        surf.CreateIdAttr("UsdPreviewSurface")
        surf.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(use_spec)
        surf.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(np.clip(rough, 0.0, 1.0)))
        surf.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(float(np.clip(metal, 0.0, 1.0)))
        if opacity is not None:
            surf.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(float(np.clip(opacity, 0.0, 1.0)))
        emis = mat.get("emissiveFactor", [0, 0, 0])
        strength = float(mat.get("extensions", {}).get("KHR_materials_emissive_strength", {})
                         .get("emissiveStrength", 1.0))
        if any(float(v) > 1e-4 for v in emis):
            surf.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(*(float(v) * strength for v in emis[:3])))
        elif cls == "lamp":
            surf.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.02, 0.02, 0.02))

        info = {"class": cls, "diffuse": None, "normal": None, "orm": None,
                "baseColorFactor": [float(v) for v in base[:3]], "roughness": rough, "metallic": metal}
        used_images = []

        def st_reader(suffix):
            s = UsdShade.Shader.Define(self.stage, f"{p}/st{suffix}")
            s.CreateIdAttr("UsdPrimvarReader_float2")
            s.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")
            s.CreateOutput("result", Sdf.ValueTypeNames.Float2)
            return s

        def tex_node(key, suffix, color_space, wrap):
            ti = tex_info(doc, mat, key)
            if not ti or ti["image"] is None:
                return None
            rel, w, h, nbytes = load_image(doc, bins, ti["image"], glbdir, image_cache, texture_dir, tmpdir)
            used_images.append((rel, w, h, nbytes))
            t = UsdShade.Shader.Define(self.stage, f"{p}/{suffix}")
            t.CreateIdAttr("UsdUVTexture")
            t.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(rel)
            t.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set(color_space)
            t.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set(wrap)
            t.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set(wrap)
            uv = st_reader("_" + suffix)
            t.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(uv.ConnectableAPI(), "result")
            return t

        bt = tex_node("baseColorTexture", "diffuse", "sRGB", "repeat")
        if bt:
            bt.CreateOutput("rgb", Sdf.ValueTypeNames.Color3f)
            surf.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(bt.ConnectableAPI(), "rgb")
            info["diffuse"] = used_images[-1][0]
            if opacity is not None:
                bt.CreateOutput("a", Sdf.ValueTypeNames.Float)
                surf.CreateInput("opacity", Sdf.ValueTypeNames.Float).ConnectToSource(bt.ConnectableAPI(), "a")
        else:
            plain = (1.0, 1.0, 1.0) if cls == "paint" else tuple(base[:3])
            surf.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*plain))

        nt = tex_node("normalTexture", "normal", "raw", "repeat")
        if nt:
            nt.CreateOutput("rgb", Sdf.ValueTypeNames.Color3f)
            surf.CreateInput("normal", Sdf.ValueTypeNames.Normal3f).ConnectToSource(nt.ConnectableAPI(), "rgb")
            info["normal"] = used_images[-1][0]
        orm = tex_node("metallicRoughnessTexture", "orm", "raw", "repeat")
        if orm:
            orm.CreateOutput("g", Sdf.ValueTypeNames.Float)
            orm.CreateOutput("b", Sdf.ValueTypeNames.Float)
            surf.CreateInput("roughness", Sdf.ValueTypeNames.Float).ConnectToSource(orm.ConnectableAPI(), "g")
            surf.CreateInput("metallic", Sdf.ValueTypeNames.Float).ConnectToSource(orm.ConnectableAPI(), "b")
            info["orm"] = used_images[-1][0]

        et = tex_node("emissiveTexture", "emissive", "sRGB", "repeat")
        if et:
            et.CreateOutput("rgb", Sdf.ValueTypeNames.Color3f)
            surf.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(et.ConnectableAPI(), "rgb")
            info["emissive"] = used_images[-1][0]

        mu.CreateSurfaceOutput().ConnectToSource(surf.ConnectableAPI(), "surface")
        info["path"] = p
        return mu, info


def convert(name, glb_path, out_dir, max_tris, manifest_models):
    t0 = time.time()
    doc, bins = read_glb(glb_path)
    worlds = node_worlds(doc)
    lod0, _ = select_lod(doc, "LOD0")
    lod1, _ = select_lod(doc, "LOD1")
    if lod0 is None:
        lod0 = [r for r in (doc.get("scenes", [{}])[0].get("nodes", []) if doc.get("scenes") else
                            range(len(doc.get("nodes", []))))]
    nodes0 = subtree_meshes(doc, lod0)
    nodes1 = subtree_meshes(doc, lod1) if lod1 else nodes0
    tris0 = sum(mesh_tris(doc, doc["nodes"][i]["mesh"]) for i in nodes0)
    tris1 = sum(mesh_tris(doc, doc["nodes"][i]["mesh"]) for i in nodes1)
    if tris0 <= max_tris or not lod1:
        lod, mesh_nodes, tris, nodes_for_check = "LOD0", nodes0, tris0, nodes0
    else:
        lod, mesh_nodes, tris, nodes_for_check = "LOD1", nodes1, tris1, nodes0

    cache = {}
    # ---- facing: read the full LOD0's _LAMP / _WHEEL (LOD1 often keeps wheels but drops lamp shells)
    lamps, wheels = {}, {}
    for ni in nodes_for_check:
        n = doc["nodes"][ni]
        W = worlds[ni]
        for pr in doc["meshes"][n["mesh"]]["primitives"]:
            if pr.get("mode", 4) != 4:
                continue
            if "_LAMP" not in pr["attributes"] and "_WHEEL" not in pr["attributes"]:
                continue
            pos = accessor(doc, bins, pr["attributes"]["POSITION"], cache).astype(np.float64)
            ph = (np.c_[pos, np.ones(len(pos))] @ W.T)[:, :3]
            if "_LAMP" in pr["attributes"]:
                role = accessor(doc, bins, pr["attributes"]["_LAMP"], cache).ravel()
                for k in (1, 2, 3, 4, 5, 6):
                    m = role == k
                    if m.any():
                        lamps.setdefault(k, []).append(ph[m])
            if "_WHEEL" in pr["attributes"]:
                wh = accessor(doc, bins, pr["attributes"]["_WHEEL"], cache).ravel()
                for k in (1, 2, 3, 4, 5, 6, 7, 8):
                    m = wh == k
                    if m.any():
                        wheels.setdefault(k, []).append(ph[m])

    def zmean(k):
        pts = np.vstack(lamps[k]) if k in lamps else None
        return float(pts[:, 2].mean()) if pts is not None else None

    def wmean(k):
        pts = np.vstack(wheels[k]) if k in wheels else None
        return float(pts[:, 2].mean()) if pts is not None else None

    head_z = np.nanmean([zmean(k) for k in (1, 2, 3) if k in lamps]) if any(k in lamps for k in (1, 2, 3)) else None
    tail_z = np.nanmean([zmean(k) for k in (4, 5, 6) if k in lamps]) if any(k in lamps for k in (4, 5, 6)) else None
    front_w = np.nanmean([wmean(k) for k in (1, 2) if k in wheels]) if any(k in wheels for k in (1, 2)) else None
    rear_w = np.nanmean([wmean(k) for k in (3, 4) if k in wheels]) if any(k in wheels for k in (3, 4)) else None
    if head_z is not None and tail_z is not None and abs(head_z - tail_z) > 1e-3:
        source = "lamp"
        front_z = 1.0 if head_z > tail_z else -1.0
    elif front_w is not None and rear_w is not None and abs(front_w - rear_w) > 1e-3:
        source = "wheel"
        front_z = 1.0 if front_w > rear_w else -1.0
    else:
        source = "documented"
        front_z = 1.0
    facing = {"source": source, "head_lamp_z": head_z, "tail_lamp_z": tail_z,
              "front_wheel_z": front_w, "rear_wheel_z": rear_w, "front_sign_z": front_z}

    # ---- geometry in world space, then front -> +X
    geo = gather(doc, bins, mesh_nodes, worlds, cache)
    if not geo:
        raise SystemExit(f"{name}: no triangle geometry")
    P_all = np.vstack([g["P"] for g in geo])
    lo, hi = P_all.min(0), P_all.max(0)
    size = hi - lo
    # the authored frame is +Z forward; keep that unless the data says the long horizontal axis is X
    rot_y = {"Z+": 90.0, "Z-": -90.0, "X+": 0.0, "X-": 180.0}[
        ("Z" if size[2] >= size[0] * 1.1 else "X") + ("+" if front_z > 0 else "-")]
    th = math.radians(rot_y)
    R = np.array([[math.cos(th), 0, math.sin(th)], [0, 1, 0], [-math.sin(th), 0, math.cos(th)]])
    for g in geo:
        g["P"] = g["P"] @ R.T
        g["N"] = g["N"] @ R.T if g["N"] is not None else None
    P_all = np.vstack([g["P"] for g in geo])
    lo, hi = P_all.min(0), P_all.max(0)
    offset = np.array([-(lo[0] + hi[0]) / 2.0, -lo[1], -(lo[2] + hi[2]) / 2.0])
    for g in geo:
        g["P"] = g["P"] + offset
    lo, hi = P_all.min(0) + offset, P_all.max(0) + offset
    dims = {"length": float(hi[0] - lo[0]), "height": float(hi[1] - lo[1]), "width": float(hi[2] - lo[2])}
    facing["rotation_y_deg"] = rot_y
    facing["axis_after"] = "X" if dims["length"] >= dims["width"] else "Z"

    # ---- merge by material, group prims by glTF material index
    by_mat = {}
    for g in geo:
        by_mat.setdefault(g["mat"], []).append(g)

    stage = Usd.Stage.CreateNew(os.path.join(out_dir, name + ".usda"))
    stage.SetMetadata("metersPerUnit", 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    model = UsdGeom.Xform.Define(stage, "/Model")
    stage.SetDefaultPrim(model.GetPrim())
    UsdGeom.Xform.Define(stage, "/Model/Geo")
    UsdGeom.Scope.Define(stage, "/Model/Materials")
    root_cd = stage.GetRootLayer().customLayerData = {
        "source": f"tools/usd/glb_to_usd.py from client/public/models/fleet24/{os.path.basename(glb_path)}",
        "frame": "Y up, metres, length along +X, front +X, footprint centre at origin, wheels on y=0",
        "lod": lod, "triangles": tris, "facing": source,
    }

    image_cache = {}
    tmpdir = tempfile.mkdtemp(prefix="glb2usd_")
    mat_info = {}
    paint_prims = []
    try:
        used = list(by_mat.keys())
        name_of = {}
        for mi in used:
            if mi is None:
                mname = "default"
                mat = {"name": "default", "pbrMetallicRoughness": {"baseColorFactor": [0.7, 0.7, 0.7, 1]}}
            else:
                mat = doc["materials"][mi]
                mname = mat.get("name") or f"material_{mi}"
            pname = sanitize(mname)
            if pname in name_of.values():
                pname = f"{pname}_{mi}"
            name_of[mi] = pname
            w = Writer(stage, f"/Model/Materials/{pname}")
            mu, info = w.define_material(mname, mat, doc, bins, os.path.dirname(glb_path),
                                         image_cache, os.path.join(out_dir, "textures"), tmpdir)
            info["name"] = mname
            info["prim"] = "Geo/" + pname
            mat_info[mi] = info
            if info["class"] == "paint":
                paint_prims.append({"prim": "Geo/" + pname, "diffuse": info.get("diffuse"),
                                    "normal": info.get("normal")})
    finally:
        for f in os.listdir(tmpdir):
            try:
                os.unlink(os.path.join(tmpdir, f))
            except OSError:
                pass
        os.rmdir(tmpdir)

    for mi, prims in by_mat.items():
        pname = name_of[mi]
        geo_path = f"/Model/Geo/{pname}"
        pts, nrms, uvs, idxs, has_uv = [], [], [], [], False
        base = 0
        for g in prims:
            pts.append(g["P"].astype(np.float32))
            if g["N"] is not None:
                nrms.append(g["N"].astype(np.float32))
            else:
                nrms.append(np.zeros_like(g["P"], dtype=np.float32))
            if g["UV"] is not None:
                uv = g["UV"].astype(np.float32).copy()
                uv[:, 1] = 1.0 - uv[:, 1]
                uvs.append(uv)
                has_uv = True
            else:
                uvs.append(np.zeros((len(g["P"]), 2), np.float32))
            idxs.append(g["I"] + base)
            base += len(g["P"])
        P = np.vstack(pts)
        N = np.vstack(nrms)
        UV = np.vstack(uvs)
        I = np.concatenate(idxs).astype(np.int32)
        mesh = UsdGeom.Mesh.Define(stage, geo_path)
        mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(P))
        mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(N))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        if has_uv:
            pv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray,
                                                         UsdGeom.Tokens.vertex)
            pv.Set(Vt.Vec2fArray.FromNumpy(UV))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.full(len(I) // 3, 3, np.int32)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(I))
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        mn, mx = P.min(axis=0), P.max(axis=0)
        mesh.CreateExtentAttr([Gf.Vec3f(float(mn[0]), float(mn[1]), float(mn[2])),
                                Gf.Vec3f(float(mx[0]), float(mx[1]), float(mx[2]))])
        mesh.GetPrim().CreateAttribute("doubleSided", Sdf.ValueTypeNames.Bool).Set(
            bool((doc["materials"][mi].get("doubleSided", False) if mi is not None else False)))
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(UsdShade.Material(stage.GetPrimAtPath(
            f"/Model/Materials/{pname}")))

    stage.Save()
    stage = None
    nbytes = os.path.getsize(os.path.join(out_dir, name + ".usda"))
    entry = {
        "file": f"{name}.usda", "source": os.path.relpath(glb_path, REPO), "lod": lod, "triangles": tris,
        "lod0_triangles": tris0, "lod1_triangles": tris1, "dims": dims, "facing": facing,
        "paintPrims": paint_prims,
        "materials": {str(k): {"name": v["name"], "class": v["class"], "prim": v["prim"],
                               "diffuse": v.get("diffuse"), "normal": v.get("normal"),
                               "orm": v.get("orm")} for k, v in mat_info.items()},
        "layer_bytes": nbytes,
    }
    manifest_models[name] = entry
    print(f"  {name:16s} {lod} {tris:>7d} tris  {dims['length']:5.2f}x{dims['width']:5.2f}x{dims['height']:5.2f} m  "
          f"front={source}  layer {nbytes / 1e6:5.1f} MB  {time.time() - t0:4.1f} s")
    return entry


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--npz", default=os.path.join(REPO, "out", "usd", "sim", "sim_recording.npz"))
    ap.add_argument("--kinds", default="", help="comma-separated kind names (default: vehicle blueprints in --npz)")
    ap.add_argument("--out", default=os.path.join(REPO, "out", "usd", "models"))
    ap.add_argument("--max-tris", type=int, default=150000, help="prototype triangle budget (LOD0 else LOD1)")
    a = ap.parse_args()
    os.makedirs(os.path.join(a.out, "textures"), exist_ok=True)

    if a.kinds:
        kinds = [k.strip() for k in a.kinds.split(",") if k.strip()]
    else:
        rec = np.load(a.npz, allow_pickle=False)
        kinds = sorted({str(b).split(".", 1)[1] for b in rec["blueprint"] if str(b).startswith("vehicle.")})
    kinds_used = {}
    for k in kinds:
        if k not in MODEL_FOR_KIND:
            print(f"  ! {k}: no model mapping, fallback body")
            continue
        m = MODEL_FOR_KIND[k]
        if not os.path.exists(os.path.join(FLEET, m + ".glb")):
            print(f"  ! {k}: {m}.glb missing, fallback body")
            continue
        kinds_used[k] = {"model": m, "derived": DERIVED.get(k)}
    # convert once per distinct model
    made = {}
    for m in sorted({v["model"] for v in kinds_used.values()}):
        path = os.path.join(FLEET, m + ".glb")
        if not os.path.exists(path):
            continue
        made[m] = convert(m, path, a.out, a.max_tris, made)

    used = set()
    for m in made.values():
        for v in m["materials"].values():
            for key in ("diffuse", "normal", "orm"):
                if v.get(key):
                    used.add(os.path.basename(v[key]))
        for pp in m["paintPrims"]:
            if pp.get("diffuse"):
                used.add(os.path.basename(pp["diffuse"]))
    texdir = os.path.join(a.out, "textures")
    for f in os.listdir(texdir):
        if f.endswith(".png") and f not in used:
            os.unlink(os.path.join(texdir, f))
    tex_total = sum(f.stat().st_size for f in os.scandir(texdir) if f.is_file())
    manifest = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": "client/public/models/fleet24 (glTF 2.0 + EXT_meshopt_compression + KHR_texture_basisu)",
        "frame": "Y up, metres, length +X, front +X, footprint centre at origin, wheels on y=0",
        "max_tris": a.max_tris, "kinds": kinds_used, "models": made,
        "texture_bytes": tex_total,
        "texture_files": sorted(os.listdir(os.path.join(a.out, "textures"))),
    }
    with open(os.path.join(a.out, "models.json"), "w") as f:
        json.dump(manifest, f, indent=1)
    total_tris = sum(m["triangles"] for m in made.values())
    print(f"models     : {len(made)} prototype layers, {total_tris} triangles total, "
          f"{sum(m['layer_bytes'] for m in made.values()) / 1e6:.1f} MB usda")
    print(f"textures   : {len(manifest['texture_files'])} files, {tex_total / 1e6:.1f} MB")
    print(f"manifest   : {os.path.join(a.out, 'models.json')}")


if __name__ == "__main__":
    main()
