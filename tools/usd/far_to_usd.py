#!/usr/bin/env python3
"""Far LoD tiles (client/public/tiles/far_<fx>_<fz>.bin, 2048 m) -> one .usda per tile.

    uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python tools/usd/far_to_usd.py --radius-m 8000 --out out/usd/far

What the client draws (client/src/world/streamer.js _fetchMacro, tools/pipeline/compile.mjs
"far LoD macros", world/materials.js makeFarMaterial / fw14Uv):
  * `pos` Int16 (1/8 m, tile-local x,y,z) + `col` Uint8 RGBA per vertex: a NON-indexed triangle
    soup. Per building, in this order: n wall quads (6 vertices each, indices 0,1,2,0,2,3 of
    [a@yB, a@yT, b@yT, b@yB]) for the footprint ring (<= 8 vertices; courts are never punched,
    rings over 8 vertices were already collapsed to the oriented bbox), then an (n-2)-triangle roof
    fan [r0, r(i+1), r(i)] at yT. Wall rgb = building colour * baked sun shade (0.62..1.0), roof
    rgb = colour * 0.5, alpha = lit byte. There is no building record: the file keeps the
    triangles only, so this converter re-segments the soup into buildings (the ring closes back to
    its first vertex after n quads, then n-2 roof triangles; every tile must be consumed exactly).
  * `terr` Float32 33x33 over the 2048 m tile (64 m cells, row j = z, column i = x): ground height,
    max(1.2, terrain) on land and -3.5 where the compiler's onLand() is false (= water). The client
    draws it as two triangles per cell (matId 8 'far carpet') 0.5 m down, the buildings 0.6 m down
    (vertex shader), over ONE 46 km water plane at y = 0.
  * no roads, no water polygons, no per-building attributes. Not drawn by this converter: the
    skyscraper-crown pass (buildMacroCrowns, derived from the same soup in the browser), the LF39
    extra boxes (lotfix39.js) and the shader's xz*0.996 pull toward the tile corner (an 8 m error
    at the far edge, there only to hide seams against the near ring), HA_P1 relief (opt-in
    ?terrain=p1).

Output per tile (tile-LOCAL metres, Y up, defaultPrim /Far, NO origin translate; the origin is in
customLayerData originX/originZ and on /Far customData, the orchestrator applies it as a translate):
  /Far/Looks/*          UsdPreviewSurface materials: Wall_<bucket> (far_windows_fw14 x building
                        tint), Roof, Ground, Water
  /Far/Walls/W_<bucket> one mesh per tint bucket (quad faces, faceVarying st)
  /Far/Roofs/Roofs      one roof mesh (ear-clipped footprint triangles, flat colour, no texture)
  /Far/Terrain/Terrain  the 33x33 grid as indexed triangles
  /Far/Water/Water      flat y = 0 quads on every cell with a water corner
Walls: u = metres along the ring (cumulative perimeter) / 12 m, v = y / 15.2 m (the client's
far_windows_fw14 repeat: 4 bays x 4 floors = 12 x 15.2 m, i.e. 3 m bay, 3.8 m floor).

Overlap with the near block (world x 0..2560, z -4096..-1536):
  * a building whose footprint centre (ring mean) lies in that rectangle grown by --margin-m (64)
    is dropped;
  * terrain / water triangles with all three vertices inside the (unexpanded) rectangle are dropped,
    a kept triangle's vertices strictly inside it are lowered by --near-lower-m (1.0). The 64 m
    cell grid is aligned to the rectangle (0, 2560, -4096, -1536 are multiples of 64), so no cell
    straddles it and the lowering never fires (the run prints that count).
Budget fallbacks (--max-tris, --max-layer-mb): buildings under 6 m beyond 4 km are dropped when the
total would exceed the triangle budget or a layer would exceed its size; they never fire on the
current data (the run prints the count). Courtyards need no simplification (the far soup has none).
"""
import argparse
import json
import math
import os
import shutil
import struct
import sys
import time

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

MAGIC = 0x43544C31
MACRO = 2048.0
CX, CZ = 1024.1, -2939.4
NEAR_RECT = (0.0, 2560.0, -4096.0, -1536.0)     # x0, x1, z0, z1 world metres (near tiles tx 0..4, tz -8..-4)
FW14_TILE = (12.0, 15.2)                        # materials.js FW14_TILE: metres per texture repeat
TEX_NAME = "far_windows_fw14.png"
TEX_SRC = "client/public/textures/" + TEX_NAME
Y_BLDG = -0.6                                   # makeFarMaterial: transformed.y -= 0.6
Y_TERR = -0.5                                   # streamer.js: terr - 0.5
WATER_Y = 0.0                                   # main.js: water plane at y = 0
SRGB_Q_Y, SRGB_Q_C = 24, 10                     # tint buckets, same grid as tile_to_usd._tint_bucket
GROUND_RGB = (0.13, 0.127, 0.118)               # materials.js m==8: mix(soil ~0.19, 0.118, .55) * paving streaks
ROOF_RGB = (0.18, 0.18, 0.19)                   # between usd_tex ROOF_MEMBRANES epdm and tar
WATER_RGB = (0.04, 0.085, 0.1)                  # materials.js water 'deep'
NUM_TYPES = {"Float32Array": "<f4", "Uint8Array": "u1", "Uint32Array": "<u4",
             "Int16Array": "<i2", "Uint16Array": "<u2"}


def parse_tile(path):
    raw = open(path, "rb").read()
    magic, hlen = struct.unpack_from("<II", raw, 0)
    if magic != MAGIC:
        raise SystemExit(f"{path}: bad tile magic 0x{magic:08x}")
    header = json.loads(raw[8:8 + hlen].decode("utf-8"))
    base = 8 + hlen + ((4 - ((8 + hlen) % 4)) % 4)
    sec = {}
    for s in header["sections"]:
        sec[s["name"]] = np.frombuffer(raw, dtype=np.dtype(NUM_TYPES[s["type"]]),
                                       count=s["length"], offset=base + s["offset"])
    return header, sec


# ------------------------------------------------------------------ soup -> buildings
def segment(pos, col, digons=False):
    """Re-segment the far triangle soup into buildings.

    `digons=True` also closes a two-edge ring (a -> b -> a, no roof triangles) as a degenerate building; without it
    such a ring is not recognised and the walls of the next building raise "wall heights change" (far_9_0).

    pos: (N,3) int vertex array (1/8 m), col: (N,4) uint8. Returns a list of
    (ring[(x,z)...] int, yB int, yT int, rgb tuple) and the number of soup vertices consumed.
    Raises on any soup that does not follow the compile.mjs layout."""
    P = pos.tolist()
    nv = len(P)
    out = []
    i = 0
    while i < nv:
        ring, yb, yt = [], None, None
        first = None
        while True:
            if i + 6 > nv:
                raise ValueError(f"truncated quad run at vertex {i}")
            v0, v1, v2, v3, v4, v5 = P[i:i + 6]
            if not (v3 == v0 and v4 == v2 and v1[0] == v0[0] and v1[2] == v0[2]
                    and v5[0] == v2[0] and v5[2] == v2[2] and v5[1] == v0[1] and v2[1] == v1[1]):
                raise ValueError(f"vertex {i}: not a wall quad")
            if first is None:
                first, yb, yt = (v0[0], v0[2]), v0[1], v1[1]
            elif v0[1] != yb or v1[1] != yt:
                raise ValueError(f"vertex {i}: wall heights change inside one building")
            ring.append((v0[0], v0[2]))
            i += 6
            # the ring closes when b returns to the first vertex AND a roof triangle follows (all three
            # vertices at yT): rings can carry a duplicated first/last vertex, i.e. a zero-length edge at
            # either end, which a bare 'b == first' test would close too early
            if digons and len(ring) == 2 and (v2[0], v2[2]) == first:
                break
            if (len(ring) >= 3 and (v2[0], v2[2]) == first and i + 3 <= nv
                    and P[i][1] == yt and P[i + 1][1] == yt and P[i + 2][1] == yt):
                break
        n = len(ring)
        rgb = None
        if n >= 3:
            nroof = n - 2
            if i + 3 * nroof > nv:
                raise ValueError(f"truncated roof at vertex {i}")
            for k in range(3 * nroof):
                if P[i + k][1] != yt:
                    raise ValueError(f"vertex {i + k}: roof vertex off the roof plane")
            roof_c = col[i, :3].astype(np.int32)
            rgb = tuple(int(min(255, 2 * c + 1)) for c in roof_c)     # roof = colour*0.5 (truncated)
            i += 3 * nroof
        else:
            c = col[i - 6, :3].astype(np.int32)                       # degenerate: wall colour, lit
            rgb = tuple(int(min(255, int(v / 0.8))) for v in c)
        out.append((ring, yb, yt, rgb))
    return out, i


# ------------------------------------------------------------------ colour
def srgb8_to_linear_sq(c):
    """The far shader's 'sRGB bytes -> approx linear': c^2."""
    return (c / 255.0) ** 2


def tint_bucket(rgb):
    r, g, b = rgb
    y = 0.299 * r + 0.587 * g + 0.114 * b
    return (int(round(y / SRGB_Q_Y)), int(round((b - y) / SRGB_Q_C)), int(round((r - y) / SRGB_Q_C)))


def bucket_rgb8(bk):
    qy, qb, qr = bk
    y, cb, cr = qy * SRGB_Q_Y, qb * SRGB_Q_C, qr * SRGB_Q_C
    r, b = y + cr, y + cb
    g = (y - 0.299 * r - 0.114 * b) / 0.587
    return tuple(max(0.0, min(255.0, v)) for v in (r, g, b))


def bucket_name(bk):
    sg = lambda v: ("m" if v < 0 else "p") + str(abs(v))
    return f"y{bk[0]}{sg(bk[1])}{sg(bk[2])}"


def tex_linear_mean(path):
    from PIL import Image
    a = np.asarray(Image.open(path).convert("RGB")).astype(np.float64) / 255.0
    lin = np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)
    return [float(v) for v in lin.mean((0, 1))]


# ------------------------------------------------------------------ usd helpers
def preview_material(stage, path, rgb, rough, spec=None, tex=None):
    """UsdPreviewSurface; with tex = (relative file, scale rgb) the albedo is a UsdUVTexture on `st`."""
    mat = UsdShade.Material.Define(stage, path)
    ps = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    ps.CreateIdAttr("UsdPreviewSurface")
    ps.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
    ps.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(0)
    ps.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(rough))
    if spec is not None:
        ps.CreateInput("specular", Sdf.ValueTypeNames.Float).Set(float(spec))
    if tex is None:
        ps.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*[float(v) for v in rgb]))
    else:
        rd = UsdShade.Shader.Define(stage, path + "/St")
        rd.CreateIdAttr("UsdPrimvarReader_float2")
        rd.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")
        rd.CreateInput("fallback", Sdf.ValueTypeNames.Float2).Set(Gf.Vec2f(0.0, 0.0))
        tn = UsdShade.Shader.Define(stage, path + "/Albedo")
        tn.CreateIdAttr("UsdUVTexture")
        tn.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(tex[0]))
        tn.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB")
        tn.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
        tn.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
        tn.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(*[float(v) for v in tex[1]], 1.0))
        tn.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(0.0, 0.0, 0.0, 0.0))
        tn.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(rd.ConnectableAPI(), "result")
        tn.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
        ps.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(
            tn.ConnectableAPI(), "rgb")
    mat.CreateSurfaceOutput().ConnectToSource(ps.ConnectableAPI(), "surface")
    return mat


def vec3_arr(a):
    return Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(a, dtype=np.float32).reshape(-1, 3))


def mesh(stage, path, pts, counts, idx, mat, st=None, normals=None):
    pts = np.ascontiguousarray(pts, dtype=np.float32).reshape(-1, 3)
    m = UsdGeom.Mesh.Define(stage, path)
    m.CreatePointsAttr(vec3_arr(pts))
    m.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.ascontiguousarray(counts, dtype=np.int32)))
    m.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.ascontiguousarray(idx, dtype=np.int32)))
    m.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    lo, hi = pts.min(0), pts.max(0)
    m.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(*[float(v) for v in lo]), Gf.Vec3f(*[float(v) for v in hi])]))
    if st is not None:
        pv = UsdGeom.PrimvarsAPI(m.GetPrim()).CreatePrimvar(
            "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying)
        pv.Set(Vt.Vec2fArray.FromNumpy(np.ascontiguousarray(st, dtype=np.float32).reshape(-1, 2)))
    UsdShade.MaterialBindingAPI.Apply(m.GetPrim()).Bind(mat)
    return m, lo, hi


def _c2(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def roof_triangles(pts):
    """Index triples (a, c, b) facing +y for a shoelace-positive (x,z) ring.

    The client's roof is a fan from ring[0] (compile.mjs): on a concave ring (rings of up to 8
    vertices stay concave) its triangles overlap the notch and ~10 % of them face down. Ears are
    clipped instead, so the roof is the footprint; if the ring self-intersects and no ear exists, the
    fan is emitted with each triangle turned face-up."""
    n = len(pts)
    rem = list(range(n))
    out = []
    guard = 0
    while len(rem) > 3 and guard < 4 * n:
        guard += 1
        m = len(rem)
        for k in range(m):
            ia, ib, ic = rem[k - 1], rem[k], rem[(k + 1) % m]
            a, b, c = pts[ia], pts[ib], pts[ic]
            cr = _c2(a, b, c)
            if cr < 0:
                continue
            if cr > 0 and any(
                    j not in (ia, ib, ic) and _c2(a, b, pts[j]) >= 0 and _c2(b, c, pts[j]) >= 0
                    and _c2(c, a, pts[j]) >= 0 for j in rem):
                continue
            if cr > 0:
                out.append((ia, ic, ib))
            rem.pop(k)
            break
        else:
            out = [(0, k + 1, k) if _c2(pts[0], pts[k], pts[k + 1]) >= 0 else (0, k, k + 1)
                   for k in range(1, n - 1)]
            return out
    if len(rem) == 3:
        ia, ib, ic = rem
        cr = _c2(pts[ia], pts[ib], pts[ic])
        if cr > 0:
            out.append((ia, ic, ib))
    return out


# ------------------------------------------------------------------ one tile
def inside(x, z, rect, m=0.0):
    return rect[0] - m <= x <= rect[1] + m and rect[2] - m <= z <= rect[3] + m


def strictly_inside(x, z, rect):
    return rect[0] < x < rect[1] and rect[2] < z < rect[3]


def cell_prim_name(tx, tz):
    """Prim name of the far cell over near tile (tx, tz): 2_-6 -> C2_n6 (the near tile's T2_n6 with C for T)."""
    return "C" + "_".join(str(v).replace("-", "n") for v in (tx, tz))


def build_tile(args, fx, fz, src, out_path, tex_rel, tex_mean, drop_low):
    header, S = parse_tile(src)
    ox, oz = float(header["origin"][0]), float(header["origin"][1])
    if abs(ox - fx * MACRO) > 1e-6 or abs(oz - fz * MACRO) > 1e-6:
        raise SystemExit(f"{src}: header origin {header['origin']} != tile index * 2048")
    info = {"fx": fx, "fz": fz, "file": os.path.basename(out_path), "origin": [ox, oz],
            "headerOrigin": [ox, oz], "sections": {}}
    if "pos" not in S or "col" not in S:
        raise SystemExit(f"{src}: missing pos/col")
    pos = S["pos"].reshape(-1, 3)
    col = S["col"].reshape(-1, 4)
    if len(pos) != len(col):
        raise SystemExit(f"{src}: pos/col vertex counts differ {len(pos)} vs {len(col)}")
    try:
        blds, used = segment(pos, col)
    except ValueError:
        blds, used = segment(pos, col, digons=True)
    if used != len(pos):
        raise SystemExit(f"{src}: segmentation left {len(pos) - used} vertices")
    info["sections"]["pos"] = f"decoded: {len(pos)} soup vertices -> {len(blds)} buildings"
    info["sections"]["col"] = "decoded: roof colour*2 -> building colour; alpha (lit) and wall sun-shade ignored"
    terr = S.get("terr")
    if terr is None or len(terr) != 33 * 33:
        raise SystemExit(f"{src}: terr missing or not 33x33")
    terr = terr.reshape(33, 33)

    # near coverage: the fixed 24-tile rectangle, or (args.near_tiles, a set of (tx, tz) 512 m tile indices) every
    # near tile of a whole-city export; a far building / ground triangle whose centre is on a near tile is dropped
    near_tiles = getattr(args, "near_tiles", None)
    if near_tiles is None:
        def near_building(x, z):
            return inside(x, z, NEAR_RECT, args.margin_m)

        def near_cell(vs):
            return all(inside(x, z, NEAR_RECT) for x, z in vs)

        def near_low(x, z):
            return strictly_inside(x, z, NEAR_RECT)
    else:
        def near_building(x, z):
            return (math.floor(x / 512.0), math.floor(z / 512.0)) in near_tiles

        def near_cell(vs):
            return near_building(sum(v[0] for v in vs) / len(vs), sum(v[1] for v in vs) / len(vs))

        def near_low(x, z):
            return False

    # args.cells: group the buildings and ground by the 512 m near cell they stand in (/Far/C<cell>/...), so a
    # stage can hide the far cells under resident near tiles. A building belongs to the cell of its footprint centre.
    cells = bool(getattr(args, "cells", False))
    NC = int(MACRO // 512)
    acc = {}

    def acc_of(cell):
        if cell not in acc:
            acc[cell] = {"wp": {}, "ws": {}, "wc": {}, "rp": [], "ri": [], "rv": 0, "n": 0}
        return acc[cell]

    wmin = np.array([1e18] * 3)
    wmax = np.array([-1e18] * 3)
    kept = dropped_near = dropped_low = flipped = degenerate = 0
    for ring, yb, yt, rgb in blds:
        dd = [ring[k] for k in range(len(ring)) if ring[k] != ring[(k + 1) % len(ring)]]   # zero-length edges
        if len(dd) < 3:
            degenerate += 1
            continue
        n = len(dd)
        pts = [(x / 8.0, z / 8.0) for x, z in dd]
        cxl = sum(p[0] for p in pts) / n
        czl = sum(p[1] for p in pts) / n
        if near_building(cxl + ox, czl + oz):
            dropped_near += 1
            continue
        yB, yT = yb / 8.0, yt / 8.0
        if drop_low and (yT - yB) < 6.0 and math.hypot(cxl + ox - CX, czl + oz - CZ) > 4000.0:
            dropped_low += 1
            continue
        area = 0.0
        for k in range(n):
            area += pts[k][0] * pts[(k + 1) % n][1] - pts[(k + 1) % n][0] * pts[k][1]
        if area < 0:           # compile.mjs expects a shoelace-positive ring (outward walls); flip a negative one
            pts.reverse()
            flipped += 1
        kept += 1
        bk = tint_bucket(rgb)
        ca = acc_of((min(NC - 1, max(0, int(cxl // 512))), min(NC - 1, max(0, int(czl // 512)))) if cells else None)
        ca["n"] += 1
        wp = ca["wp"].setdefault(bk, [])
        ws = ca["ws"].setdefault(bk, [])
        ca["wc"][bk] = ca["wc"].get(bk, 0) + n
        cum = 0.0
        vB, vT = yB / FW14_TILE[1], yT / FW14_TILE[1]
        for k in range(n):
            ax, az = pts[k]
            bx, bz = pts[(k + 1) % n]
            el = math.hypot(bx - ax, bz - az)
            ua, ub = cum / FW14_TILE[0], (cum + el) / FW14_TILE[0]
            cum += el
            yb_, yt_ = yB + Y_BLDG, yT + Y_BLDG
            wp.extend((ax, yb_, az, ax, yt_, az, bx, yt_, bz, bx, yb_, bz))
            ws.extend((ua, vB, ua, vT, ub, vT, ub, vB))
        if n >= 3:
            for x, z in pts:
                ca["rp"].extend((x, yT + Y_BLDG, z))
            for ta, tb, tc in roof_triangles(pts):
                ca["ri"].extend((ca["rv"] + ta, ca["rv"] + tb, ca["rv"] + tc))
            ca["rv"] += n
        wmin = np.minimum(wmin, [min(p[0] for p in pts), yB + Y_BLDG, min(p[1] for p in pts)])
        wmax = np.maximum(wmax, [max(p[0] for p in pts), yT + Y_BLDG, max(p[1] for p in pts)])

    # ---- terrain / water
    tri_t, tri_w = [], []
    cell = MACRO / 32.0
    lowered = 0
    for j in range(32):
        for i in range(32):
            x0, x1 = i * cell, (i + 1) * cell
            z0, z1 = j * cell, (j + 1) * cell
            # client triangles per cell: (00, 11, 10) and (00, 01, 11)
            corners = {(0, 0): (i, j), (1, 1): (i + 1, j + 1), (1, 0): (i + 1, j), (0, 1): (i, j + 1)}
            for tri in (((0, 0), (1, 1), (1, 0)), ((0, 0), (0, 1), (1, 1))):
                vs = [(ox + (x1 if a else x0), oz + (z1 if b else z0)) for a, b in tri]
                if near_cell(vs):
                    continue
                tri_t.append((tri, (i, j), [corners[c] for c in tri], vs))
                if any(terr[corners[c][1], corners[c][0]] < 0.0 for c in tri):
                    tri_w.append((tri, (i, j), vs))
    # terrain: indexed, vertices strictly inside the near rectangle of a kept triangle are lowered; with cells, one
    # mesh per 512 m cell (a 64 m grid cell belongs to the near cell (i // 8, j // 8))
    gcell = (lambda i, j: (i // 8, j // 8)) if cells else (lambda i, j: None)
    terr_m, water_m = {}, {}
    for tri, (i, j), gv, vs in tri_t:
        vmap, vpts_c, tidx_c = terr_m.setdefault(gcell(i, j), ({}, [], []))
        for (gi, gj), (wx, wz) in zip(gv, vs):
            low = near_low(wx, wz)
            key = (gi, gj, low)
            if key not in vmap:
                y = float(terr[gj, gi]) + Y_TERR - (args.near_lower_m if low else 0.0)
                if low:
                    lowered += 1
                vmap[key] = len(vpts_c)
                vpts_c.append((gi * cell, y, gj * cell))
            tidx_c.append(vmap[key])
    # water: flat y = 0 quads' triangles on cells with a water corner (same triangle split)
    for tri, (i, j), vs in tri_w:
        wvmap, wvpts_c, widx_c = water_m.setdefault(gcell(i, j), ({}, [], []))
        for (a_, b_), (wx, wz) in zip(tri, vs):
            key = (i + a_, j + b_)
            if key not in wvmap:
                wvmap[key] = len(wvpts_c)
                wvpts_c.append(((i + a_) * cell, WATER_Y, (j + b_) * cell))
            widx_c.append(wvmap[key])
    vpts = [p for _m, pts_c, _t in terr_m.values() for p in pts_c]

    stage = Usd.Stage.CreateNew(out_path)
    stage.SetMetadata("metersPerUnit", 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    root = UsdGeom.Xform.Define(stage, "/Far")
    stage.SetDefaultPrim(root.GetPrim())
    root.GetPrim().SetCustomDataByKey("originX", ox)
    root.GetPrim().SetCustomDataByKey("originZ", oz)
    UsdGeom.Scope.Define(stage, "/Far/Looks")
    m_roof = preview_material(stage, "/Far/Looks/Roof", ROOF_RGB, 0.85)
    m_ground = preview_material(stage, "/Far/Looks/Ground", GROUND_RGB, 0.95)
    m_water = preview_material(stage, "/Far/Looks/Water", WATER_RGB, 0.05, spec=0.6)

    tris = {"walls": 0, "roofs": 0, "terrain": 0, "water": 0}
    nmesh = 0
    wall_mats = {}
    cell_info = {}
    order = sorted(set(acc) | set(terr_m) | set(water_m), key=lambda c: (c is not None, c))
    if not cells and not order:
        order = [None]
    for ck in order:
        ca = acc_of(ck) if ck in acc else {"wp": {}, "ws": {}, "wc": {}, "rp": [], "ri": [], "rv": 0, "n": 0}
        if ck is None:
            base = "/Far"
        else:
            tx, tz = fx * NC + ck[0], fz * NC + ck[1]
            base = "/Far/" + cell_prim_name(tx, tz)
            cx_ = UsdGeom.Xform.Define(stage, base).GetPrim()
            cx_.SetCustomDataByKey("nearTile", f"{tx}_{tz}")
        ctris = {"walls": 0, "roofs": 0, "terrain": 0, "water": 0}
        UsdGeom.Scope.Define(stage, base + "/Walls")
        for bk in sorted(ca["wp"]):
            nm = bucket_name(bk)
            if bk not in wall_mats:
                c = bucket_rgb8(bk)
                lin = [srgb8_to_linear_sq(v) for v in c]
                scale = [lin[k] / max(tex_mean[k], 1e-4) for k in range(3)]
                wall_mats[bk] = preview_material(stage, f"/Far/Looks/Wall_{nm}", lin, 0.8, spec=0.35,
                                                 tex=(tex_rel, scale))
            nq = ca["wc"][bk]
            pts = np.asarray(ca["wp"][bk], dtype=np.float32)
            mesh(stage, f"{base}/Walls/W_{nm}", pts, np.full(nq, 4, np.int32), np.arange(4 * nq, dtype=np.int32),
                 wall_mats[bk], st=np.asarray(ca["ws"][bk], dtype=np.float32))
            ctris["walls"] += 2 * nq
            nmesh += 1
        UsdGeom.Scope.Define(stage, base + "/Roofs")
        if ca["ri"]:
            mesh(stage, base + "/Roofs/Roofs", np.asarray(ca["rp"], dtype=np.float32),
                 np.full(len(ca["ri"]) // 3, 3, np.int32), np.asarray(ca["ri"], dtype=np.int32), m_roof)
            ctris["roofs"] = len(ca["ri"]) // 3
            nmesh += 1
        UsdGeom.Scope.Define(stage, base + "/Terrain")
        _vm, vpts_c, tidx_c = terr_m.get(ck, ({}, [], []))
        if tidx_c:
            mesh(stage, base + "/Terrain/Terrain", np.asarray(vpts_c, dtype=np.float32),
                 np.full(len(tidx_c) // 3, 3, np.int32), np.asarray(tidx_c, dtype=np.int32), m_ground)
            ctris["terrain"] = len(tidx_c) // 3
            nmesh += 1
        UsdGeom.Scope.Define(stage, base + "/Water")
        _wm, wvpts_c, widx_c = water_m.get(ck, ({}, [], []))
        if widx_c:
            mesh(stage, base + "/Water/Water", np.asarray(wvpts_c, dtype=np.float32),
                 np.full(len(widx_c) // 3, 3, np.int32), np.asarray(widx_c, dtype=np.int32), m_water)
            ctris["water"] = len(widx_c) // 3
            nmesh += 1
        for k_, v_ in ctris.items():
            tris[k_] += v_
        if ck is not None:
            cell_info[f"{tx}_{tz}"] = {"prim": base, "buildings": ca["n"], "triangles": sum(ctris.values())}
    wall_pts = {bk: 1 for ca in acc.values() for bk in ca["wp"]}
    info["sections"]["terr"] = (f"decoded: 33x33 -> {tris['terrain']} ground triangles, {tris['water']} water "
                                f"triangles (cells with a corner < 0, flat y=0)")
    stage.GetRootLayer().customLayerData = {
        "generator": "valdrada tools/usd/far_to_usd.py",
        "rootPrim": "/Far",
        "tile": f"{fx}_{fz}",
        "originX": ox, "originZ": oz,
        "tileSize": MACRO,
        "metersPerUnit": 1.0,
        "frame": "tile-local metres (x east, z south, y up); the master stage supplies the tile origin translate",
        "source": os.path.abspath(src),
        "buildingsKept": kept, "buildingsDroppedNearRect": dropped_near, "buildingsDroppedLow": dropped_low,
        "buildingsFlippedWinding": flipped, "buildingsDegenerate": degenerate,
        "terrainVerticesLowered": lowered,
        "wallTriangles": tris["walls"], "roofTriangles": tris["roofs"],
        "terrainTriangles": tris["terrain"], "waterTriangles": tris["water"],
    }
    stage.GetRootLayer().Save()
    if kept:
        gmin = [float(wmin[0] + ox), float(wmin[1]), float(wmin[2] + oz)]
        gmax = [float(wmax[0] + ox), float(wmax[1]), float(wmax[2] + oz)]
    else:
        gmin = gmax = None
    tmin = [ox + (min(p[0] for p in vpts) if vpts else 0), min((p[1] for p in vpts), default=0),
            oz + (min(p[2] for p in vpts) if vpts else 0)]
    tmax = [ox + (max(p[0] for p in vpts) if vpts else 0), max((p[1] for p in vpts), default=0),
            oz + (max(p[2] for p in vpts) if vpts else 0)]
    info.update({"buildingsInFile": len(blds), "buildingsKept": kept, "buildingsDroppedNearRect": dropped_near,
                 "buildingsDroppedLow": dropped_low, "buildingsFlippedWinding": flipped,
                 "buildingsDegenerate": degenerate, "terrainVerticesLowered": lowered, "triangles": sum(tris.values()),
                 "triangleBreakdown": tris, "meshes": nmesh, "wallBuckets": len(wall_pts), "cells": cell_info,
                 "bytes": os.path.getsize(out_path),
                 "bboxBuildings": [gmin, gmax] if gmin else None, "bboxTerrain": [tmin, tmax],
                 "soupTriangles": len(pos) // 3})
    return info


# ------------------------------------------------------------------ verify
def verify_tile(path, out_dir):
    """Open + load with pxr, count prims and triangles, resolve texture paths, return union bbox."""
    st = Usd.Stage.Open(path)
    st.Load()
    prims = tris = 0
    lo = np.array([1e18] * 3)
    hi = np.array([-1e18] * 3)
    tex_ok = tex_n = 0
    root = st.GetDefaultPrim()
    ox = oz = 0.0
    cld = st.GetRootLayer().customLayerData
    ox, oz = float(cld["originX"]), float(cld["originZ"])
    for p in st.Traverse():
        prims += 1
        if p.IsA(UsdGeom.Mesh):
            m = UsdGeom.Mesh(p)
            cnt = np.asarray(m.GetFaceVertexCountsAttr().Get())
            tris += int((cnt - 2).sum())
            pts = np.asarray(m.GetPointsAttr().Get())
            lo = np.minimum(lo, pts.min(0))
            hi = np.maximum(hi, pts.max(0))
        elif p.IsA(UsdShade.Shader):
            a = p.GetAttribute("inputs:file")
            if a and a.IsValid():
                tex_n += 1
                ap = a.Get()
                if os.path.isfile(os.path.normpath(os.path.join(os.path.dirname(path), ap.path))):
                    tex_ok += 1
    ok = root and root.GetPath() == Sdf.Path("/Far")
    return {"opens": bool(ok), "prims": prims + 0, "triangles": tris, "texRefs": tex_n, "texResolved": tex_ok,
            "lo": [float(lo[0] + ox), float(lo[1]), float(lo[2] + oz)],
            "hi": [float(hi[0] + ox), float(hi[1]), float(hi[2] + oz)]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tiles", default="client/public/tiles")
    ap.add_argument("--out", default="out/usd/far")
    ap.add_argument("--radius-m", type=float, default=8000.0)
    ap.add_argument("--center-x", type=float, default=CX)
    ap.add_argument("--center-z", type=float, default=CZ)
    ap.add_argument("--margin-m", type=float, default=64.0, help="near-rect margin for dropping buildings")
    ap.add_argument("--near-lower-m", type=float, default=1.0)
    ap.add_argument("--max-tris", type=float, default=8e6)
    ap.add_argument("--max-layer-mb", type=float, default=40.0)
    ap.add_argument("--only", help="comma list of fx_fz keys (debug)")
    args = ap.parse_args(argv)

    out_dir = os.path.abspath(args.out)
    tex_dir = os.path.join(out_dir, "textures")
    os.makedirs(tex_dir, exist_ok=True)
    shutil.copyfile(TEX_SRC, os.path.join(tex_dir, TEX_NAME))
    from PIL import Image
    tw, th = Image.open(os.path.join(tex_dir, TEX_NAME)).size
    assert max(tw, th) <= 1024
    tex_mean = tex_linear_mean(os.path.join(tex_dir, TEX_NAME))
    tex_rel = "textures/" + TEX_NAME

    keys = []
    for fn in sorted(os.listdir(args.tiles)):
        if not (fn.startswith("far_") and fn.endswith(".bin")):
            continue
        fx, fz = (int(v) for v in fn[4:-4].split("_"))
        x0, z0 = fx * MACRO, fz * MACRO
        dx = max(x0 - args.center_x, 0.0, args.center_x - (x0 + MACRO))
        dz = max(z0 - args.center_z, 0.0, args.center_z - (z0 + MACRO))
        if math.hypot(dx, dz) <= args.radius_m:
            keys.append((fx, fz, fn))
    if args.only:
        want = set(args.only.split(","))
        keys = [k for k in keys if f"{k[0]}_{k[1]}" in want]
    print(f"far tiles within {args.radius_m:g} m of ({args.center_x}, {args.center_z}) "
          f"(tile rectangle nearest point): {len(keys)}")
    for fn in os.listdir(out_dir):                      # stale tiles from a wider/narrower earlier run
        if fn.endswith(".usda"):
            os.remove(os.path.join(out_dir, fn))

    # budget: count soup triangles first; fallback drop-low if the estimate exceeds the budget
    soup = 0
    for fx, fz, fn in keys:
        h, S = parse_tile(os.path.join(args.tiles, fn))
        soup += len(S["pos"]) // 9
    est = soup  # walls (2 per quad) + roofs = exactly the soup, plus <= 2*1024 terrain/water per tile
    drop_low = est + 4096 * len(keys) > args.max_tris
    print(f"soup triangles {soup}; budget {args.max_tris:g}; drop-low fallback {'ON' if drop_low else 'off'}")

    tiles = {}
    t0 = time.time()
    for fx, fz, fn in keys:
        key = f"{fx}_{fz}"
        out_path = os.path.join(out_dir, key + ".usda")
        info = build_tile(args, fx, fz, os.path.join(args.tiles, fn), out_path, tex_rel, tex_mean, drop_low)
        if not drop_low and info["bytes"] > args.max_layer_mb * 1024 * 1024:
            print(f"  {key}: {info['bytes'] / 1e6:.1f} MB > {args.max_layer_mb} MB, rebuilding with drop-low")
            info = build_tile(args, fx, fz, os.path.join(args.tiles, fn), out_path, tex_rel, tex_mean, True)
            info["dropLowFallback"] = True
        tiles[key] = info
        print(f"  {key}: {info['buildingsKept']}/{info['buildingsInFile']} buildings "
              f"(-{info['buildingsDroppedNearRect']} near), {info['triangles']} tris, "
              f"{info['bytes'] / 1e6:.2f} MB, {time.time() - t0:.0f}s", flush=True)

    # ---- verify every layer with pxr
    totals = {"tiles": len(tiles), "prims": 0, "meshes": 0, "triangles": 0, "bytes": 0, "buildingsKept": 0,
              "buildingsDroppedNearRect": 0, "buildingsDroppedLow": 0, "buildingsFlippedWinding": 0,
              "buildingsDegenerate": 0, "terrainVerticesLowered": 0, "soupTriangles": soup}
    lo = np.array([1e18] * 3)
    hi = np.array([-1e18] * 3)
    all_ok = True
    for key, info in tiles.items():
        v = verify_tile(os.path.join(out_dir, key + ".usda"), out_dir)
        info["prims"] = v["prims"]
        info["verifiedTriangles"] = v["triangles"]
        info["opensAndLoads"] = v["opens"]
        info["textureRefs"] = v["texRefs"]
        info["texturesResolved"] = v["texResolved"]
        if not (v["opens"] and v["triangles"] == info["triangles"] and v["texRefs"] == v["texResolved"]):
            all_ok = False
            print("VERIFY FAILED", key, v, info["triangles"])
        lo = np.minimum(lo, v["lo"])
        hi = np.maximum(hi, v["hi"])
        totals["prims"] += v["prims"]
        totals["meshes"] += info["meshes"]
        totals["triangles"] += info["triangles"]
        totals["bytes"] += info["bytes"]
        for k in ("buildingsKept", "buildingsDroppedNearRect", "buildingsDroppedLow", "buildingsFlippedWinding",
                  "buildingsDegenerate", "terrainVerticesLowered"):
            totals[k] += info[k]
    totals["worldBBox"] = {"min": [float(v) for v in lo], "max": [float(v) for v in hi]}
    totals["allLayersOpenLoadAndTexturesResolve"] = all_ok
    totals["maxLayerBytes"] = max(i["bytes"] for i in tiles.values())
    doc = {"generator": "tools/usd/far_to_usd.py", "radiusM": args.radius_m, "center": [args.center_x, args.center_z],
           "nearRect": {"x": [NEAR_RECT[0], NEAR_RECT[1]], "z": [NEAR_RECT[2], NEAR_RECT[3]], "marginM": args.margin_m},
           "texture": tex_rel, "textureLinearMean": tex_mean,
           "tiles": {k: {"origin": i["origin"], "headerOrigin": i["headerOrigin"], "file": i["file"],
                         "prims": i["prims"], "meshes": i["meshes"], "triangles": i["triangles"],
                         "triangleBreakdown": i["triangleBreakdown"], "bytes": i["bytes"],
                         "buildingsInFile": i["buildingsInFile"], "buildingsKept": i["buildingsKept"],
                         "buildingsDroppedNearRect": i["buildingsDroppedNearRect"],
                         "buildingsDroppedLow": i["buildingsDroppedLow"],
                         "buildingsFlippedWinding": i["buildingsFlippedWinding"],
                         "buildingsDegenerate": i["buildingsDegenerate"],
                         "terrainVerticesLowered": i["terrainVerticesLowered"],
                         "wallBuckets": i["wallBuckets"], "opensAndLoads": i["opensAndLoads"],
                         "sections": i["sections"], "bboxBuildings": i["bboxBuildings"],
                         "bboxTerrain": i["bboxTerrain"]} for k, i in tiles.items()},
           "totals": totals}
    with open(os.path.join(out_dir, "far.json"), "w") as f:
        json.dump(doc, f, indent=1)
    print(json.dumps(totals, indent=1))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
