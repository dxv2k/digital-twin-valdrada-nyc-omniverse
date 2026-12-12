#!/usr/bin/env python3
"""Valdrada street/park trees -> OpenUSD point instancers, one layer per tile.

    uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python tools/usd/trees_to_usd.py --center-lat 40.80955 \
            --center-lon -73.95905 --radius-tiles 2

Writes, under out/usd/trees (--out):
  models/<id>.usda         one prototype per client tree form: bark mesh + alpha-card
                           leaf mesh, UsdPreviewSurface materials
  textures/leaf_<F>.png    the client's per-form leaf-card atlas, RGBA (alpha cutout)
  textures/bark_<key>.jpg  the client's bark scans, max side 1024
  <tx>_<tz>.usda           defaultPrim /Trees (identity, TILE-LOCAL metres). One
                           PointInstancer per prototype, prototypes referenced from
                           ./models/, instances from the tile's `furn` FURN.TREE
                           records after the client's own tree fixes
  trees.json               tile -> instance counts and the prototype table

TREE RECORDS
The tile `furn` section holds 20-byte records (u8 kind, 3 u8 params, f32 x/y/z, f32
rot); kind 1 is FURN.TREE. x/z are tile-local metres and y is ABSOLUTE (the
compiler's pavement datum: `terrain` + 0.28 m in all 24 tiles of the block). There is
no trees section in the tile: the client's whole street/park canopy comes from these
furniture records plus the runtime fixes below (public/data/*.json). The client's
runtime fixes are reproduced with the rules of client/src/world/assemble.js
treeFixes():

  * client/public/data/tree_forestry.json -- NYC Parks' current inventory inside its
    boxes: a census tree (p2 bit 0) takes the class/dbh of the nearest inventory point
    within 0.5 m, then within 5 m; an unmatched compiled street tree is dropped (felled
    since 2015); an inventory point with no tree within 3 m that stands on sidewalk is
    added in its own tile.
  * client/public/data/tree_overlay.json -- remove / move / set / add rows, each matched
    to the nearest live street tree within 1.5 m in world metres.
  * client/public/data/tree_species_extra.json -- a class-0 census street tree whose
    tile could not name it takes the class of the extra record within 0.35 m (tsxAt).

A tree whose final point falls inside a solid building footprint (outer ring minus the
`bholes` light courts) is dropped, as the client's placeGuard does.

PLACEMENT
client/src/world/assemble.js, TC13/FD14:
  * form (species) from furnitureKit.js TREE_FORM_MIX at the record's world (x, z); the
    young form for a census sapling (p2 & 1 and dbh <= 4 in);
  * height/spread allometry from dbh (inches, +4 in of growth), TREE_ARCH envelope,
    the planted-median and rear-yard caps;
  * instance transform translate (x, ground y, z), rotate about +Y, scale
    (sW, sH * jitter, sW) -- the client's claim() transform.

PROTOTYPES
The client's BX tree asset set (public/models/bxtrees, w1 LOD: limbs to the
secondaries, 1800 leaf cards, 11.7-15.2k triangles), i.e. the per-species trees the
client swaps in with ?bxtrees=1. The ginkgo (class 4), absent from that set, comes from
the trees25 bake (public/models/trees25, pool treeG, 2.2k tris) with its leaf-atlas cell.
No conifer form exists in these tiles' records.

Only UsdPreviewSurface / UsdUVTexture / UsdPrimvarReader_float2 materials are authored,
textures are png/jpg <= 1024, and every layer is plain-text .usda (Kit 106.5's USD is
older than this build's usd-core).
"""
import argparse
import gzip
import json
import math
import os
import struct
import sys

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

# ---------------------------------------------------------------- project frame
# client/src/shared/geo.js / tools/usd/tile_to_usd.py: metres, x east, y up, z south
LAT0, LON0 = 40.7831, -73.9712
M_PER_DEG_LAT = 111132.0
M_PER_DEG_LON = 111320.0 * math.cos((LAT0 * math.pi) / 180.0)
TILE_SIZE = 512.0
TREE_KIND = 1            # FURN.TREE, client/src/shared/geo.js
PAVEMENT = 0.28          # the compiler's pavement datum over `terrain`

# ---------------------------------------------------------------- species tables
# client/src/city/furnitureKit.js TC13: mature canopy envelope at instance scale 1
TREE_ARCH = {"A": (12.6, 10.8), "B": (10.6, 9.2), "C": (8.0, 6.0)}
# TREE_SPECIES (s stature, w spread, arch); index = census species class p0
TREE_SPECIES = [
    (1.00, 1.00, "A"),  # 0 other
    (1.15, 1.15, "A"),  # 1 London plane
    (1.00, 1.05, "B"),  # 2 honeylocust
    (0.85, 1.10, "B"),  # 3 Callery pear
    (1.00, 0.72, "C"),  # 4 ginkgo (columnar)
    (1.08, 1.12, "A"),  # 5 pin oak
    (1.00, 0.95, "A"),  # 6 littleleaf linden
    (0.95, 1.02, "A"),  # 7 maple
    (0.80, 0.85, "B"),  # 8 cherry
    (1.00, 1.00, "A"),  # 9 sophora
    (1.00, 1.00, "A"),  # 10 zelkova
    (1.00, 1.00, "A"),  # 11 ash
    (1.08, 1.10, "A"),  # 12 elm
]
# TREE_FORM_MIX: census class -> weighted client tree forms
TREE_FORM_MIX = {
    0: (("Z", 0.32), ("S", 0.25), ("M", 0.15), ("W", 0.20), ("X", 0.08)),
    1: (("P", 1.0),), 2: (("H", 1.0),), 3: (("R", 1.0),), 4: (("G", 1.0),),
    5: (("Q", 1.0),), 6: (("L", 1.0),),
    7: (("M", 0.93), ("X", 0.07)),
    8: (("Y", 0.80), ("X", 0.20)),
    9: (("S", 1.0),), 10: (("Z", 1.0),), 11: (("S", 1.0),), 12: (("Z", 1.0),),
}
FORM_VARIANTS = {"P": 2, "H": 2}                     # TREE_FORMS[id].variants
FORM_YOUNG = {"P", "H", "R", "Q", "M", "L", "Z"}     # forms with a young sub-form
BXT_ID = {"P": ("P_m", "P_m2"), "H": ("H_m", "H_m2"), "Q": ("Q_m",),
          "Z": ("Z_m",), "R": ("R_m",), "L": ("L_m",), "M": ("M_m",),
          "S": ("S_m",), "Y": ("Y_m",), "X": ("X_m",), "W": ("W_m",)}

BXTREES = "client/public/models/bxtrees"
TREES25 = "client/public/models/trees25"
FORESTRY = "client/public/data/tree_forestry.json"
OVERLAY = "client/public/data/tree_overlay.json"
SPECIES_EXTRA = "client/public/data/tree_species_extra.json"

# client/src/city/treeAtlas.js: 5x5 cells of 512 px, v up (cell row 0 = canvas bottom)
ATLAS_NC, ATLAS_CS = 5, 512
GINKGO_CELL = 7


def log(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------- tile reader
DT = {"Float32Array": "<f4", "Uint8Array": "u1", "Int8Array": "i1",
      "Uint16Array": "<u2", "Int16Array": "<i2", "Uint32Array": "<u4"}


def read_tile(path):
    with open(path, "rb") as f:
        raw = f.read()
    magic, hlen = struct.unpack_from("<II", raw, 0)
    if magic != 0x43544C31:
        raise SystemExit(f"{path}: not a Valdrada tile (magic {magic:#x})")
    head = json.loads(raw[8:8 + hlen])
    base = 8 + ((hlen + 3) // 4) * 4          # section offsets are 4-byte aligned
    sec = {}
    for s in head["sections"]:
        dt = DT.get(s["type"])
        if dt is None:
            raise SystemExit(f"{path}: unsupported section type {s['type']}")
        sec[s["name"]] = np.frombuffer(raw, dtype=dt, count=s["length"],
                                       offset=base + s["offset"])
    return head, sec


def terrain_sampler(sec, res):
    g = np.asarray(sec["terrain"], dtype=np.float64).reshape(res + 1, res + 1)

    def samp(x, z):
        fi = x / TILE_SIZE * res
        fj = z / TILE_SIZE * res
        i = min(res - 1, max(0, int(math.floor(fi))))
        j = min(res - 1, max(0, int(math.floor(fj))))
        u, v = fi - i, fj - j
        return (g[j, i] * (1 - u) + g[j, i + 1] * u) * (1 - v) + \
               (g[j + 1, i] * (1 - u) + g[j + 1, i + 1] * u) * v
    return samp


def sidewalk_tris(sec):
    """`sidewalk` is a 9-float triangle soup (tile-local metres)."""
    if "sidewalk" not in sec or sec["sidewalk"].size < 9:
        return None
    return np.asarray(sec["sidewalk"], dtype=np.float64).reshape(-1, 3, 3)


BLDG_DTYPE = np.dtype([
    ("start", "<u4"), ("len", "<u2"), ("landmarkId", "<i2"),
    ("baseY", "<f4"), ("height", "<f4"), ("floors", "u1"), ("style", "u1"),
    ("r", "u1"), ("g", "u1"), ("b", "u1"), ("roofKind", "u1"), ("flags", "u1"),
    ("lit", "u1"), ("floorH", "<f4"), ("winW", "<f4"), ("storeH", "<f4"),
    ("blind", "<u4"), ("area", "<u2"), ("colorVar", "u1"), ("frontIdx", "u1"),
])
HOLE_DTYPE = np.dtype([("b", "<u4"), ("start", "<u4"), ("len", "<u2"),
                       ("flags", "u1"), ("area4", "u1")])


def building_solids(sec):
    """Building footprints as (outer ring, [court holes]) in tile-local (x, z).

    tile format as tools/usd/tile_to_usd.py: rings are runs of (x, z) pairs in
    bldgXZ, a hole belongs to the building record index in `b`."""
    if "bldg" not in sec or "bldgXZ" not in sec:
        return []
    bldg = np.frombuffer(np.ascontiguousarray(sec["bldg"]), dtype=BLDG_DTYPE)
    xz = np.asarray(sec["bldgXZ"], dtype=np.float64)
    holes = {}
    if "bholes" in sec:
        hh = np.frombuffer(np.ascontiguousarray(sec["bholes"]), dtype=HOLE_DTYPE)
        for h in hh:
            s, ln = int(h["start"]), int(h["len"])
            if ln >= 3:
                holes.setdefault(int(h["b"]), []).append(
                    xz[2 * s:2 * (s + ln)].reshape(-1, 2))
    out = []
    for i, rec in enumerate(bldg):
        s, ln = int(rec["start"]), int(rec["len"])
        if ln < 3:
            continue
        ring = xz[2 * s:2 * (s + ln)].reshape(-1, 2)
        if ring.shape[1] != 2:
            continue
        out.append((ring, holes.get(i, [])))
    return out


def in_ring(x, z, ring):
    ins = False
    n = len(ring)
    for i in range(n):
        xi, zi = float(ring[i, 0]), float(ring[i, 1])
        xj, zj = float(ring[(i + 1) % n, 0]), float(ring[(i + 1) % n, 1])
        if (zi > z) != (zj > z) and x < (xj - xi) * (z - zi) / (zj - zi) + xi:
            ins = not ins
    return ins


def inside_building(x, z, solids):
    """True inside a solid footprint (outer ring, minus its light courts)."""
    for ring, holes in solids:
        lo = ring.min(axis=0)
        hi = ring.max(axis=0)
        if x < lo[0] or x > hi[0] or z < lo[1] or z > hi[1]:
            continue
        if not in_ring(x, z, ring):
            continue
        if any(in_ring(x, z, h) for h in holes):
            continue
        return True
    return False


def on_walk(tri, x, z, eps=0.02):
    if tri is None:
        return False
    mn = tri.min(axis=1)
    mx = tri.max(axis=1)
    m = (x >= mn[:, 0] - eps) & (x <= mx[:, 0] + eps) & \
        (z >= mn[:, 1] - eps) & (z <= mx[:, 1] + eps)
    for a, b, c in tri[m]:
        v0x, v0z = b[0] - a[0], b[1] - a[1]
        v1x, v1z = c[0] - a[0], c[1] - a[1]
        v2x, v2z = x - a[0], z - a[1]
        d = v0x * v1z - v1x * v0z
        if abs(d) < 1e-9:
            continue
        u = (v2x * v1z - v1x * v2z) / d
        v = (v0x * v2z - v2x * v0z) / d
        if u >= -eps and v >= -eps and u + v <= 1 + 2 * eps:
            return True
    return False


# ---------------------------------------------------------------- client fixes
def hash_frac(x, z, k):
    """client/src/city/furnitureKit.js _h25."""
    s = math.sin(x * (91.7 + k) + z * (47.3 - k * 0.37) + k * 13.1) * 43758.5453
    return s - math.floor(s)


def add_rot(x, z):
    return ((x * 12.9898 + z * 78.233) % 6.2832 + 6.2832) % 6.2832


def apply_fixes(recs, ox, oz, inv, boxes, rows, tri):
    """assemble.js treeFixes(): recs are dicts with world wx/wz, p0/p1/p2, rot, y.

    inv is tree_forestry.json's flat [x_dm, z_dm, class, dbh] for this tile.
    Returns (drop index set, edit dict, added record list).
    """
    drop, edit, add = set(), {}, []
    in_box = lambda x, z: any(x >= b[0] and x <= b[2] and z >= b[1] and z <= b[3]
                              for b in boxes)
    street, every = [], []
    for i, r in enumerate(recs):
        every.append((r["wx"], r["wz"]))
        if (r["p2"] & 1) and in_box(r["wx"], r["wz"]):
            street.append({"i": i, "x": r["wx"], "z": r["wz"], "m": -1})
    pts = [(inv[k] / 10.0, inv[k + 1] / 10.0) for k in range(0, len(inv), 4)]
    if pts:
        used = [False] * len(pts)
        for radius in (0.5, 5.0):
            pairs = []
            for s in street:
                if s["m"] >= 0:
                    continue
                for k, (ix, iz) in enumerate(pts):
                    if used[k]:
                        continue
                    dx, dz = ix - s["x"], iz - s["z"]
                    d = dx * dx + dz * dz
                    if d <= radius * radius:
                        pairs.append((d, s, k))
            pairs.sort(key=lambda t: t[0])
            for _, s, k in pairs:
                if s["m"] < 0 and not used[k]:
                    s["m"] = k
                    used[k] = True
        for s in street:
            if s["m"] < 0:
                drop.add(s["i"])
            else:
                edit.setdefault(s["i"], {}).update(
                    p0=int(inv[s["m"] * 4 + 2]), p1=int(inv[s["m"] * 4 + 3]))
        for k, (ix, iz) in enumerate(pts):
            if used[k]:
                continue
            # only the tile it stands in adds it, inside a forestry box, clear of
            # every compiled tree by 3 m, and on sidewalk (assemble.js treeFixes)
            if not (ox <= ix < ox + TILE_SIZE and oz <= iz < oz + TILE_SIZE):
                continue
            if not in_box(ix, iz):
                continue
            if any((x - ix) ** 2 + (z - iz) ** 2 < 9.0 for x, z in every):
                continue
            if not on_walk(tri, ix - ox, iz - oz):
                continue
            add.append({"wx": ix, "wz": iz, "p0": int(inv[k * 4 + 2]),
                        "p1": int(inv[k * 4 + 3]), "p2": 1, "rot": add_rot(ix, iz)})
    # tree_overlay rows, applied in file order to the live street trees
    live = [{"s": s} for s in street if s["i"] not in drop] + [{"a": a} for a in add]
    for r in rows:
        x, z = float(r["x"]), float(r["z"])
        if r["op"] == "add":
            add.append({"wx": x, "wz": z, "p0": int(r.get("cls", 0)),
                        "p1": int(r.get("dbh", 10)), "p2": 1, "rot": add_rot(x, z)})
            live.append({"a": add[-1]})
            continue
        best, bd = None, 1.5 * 1.5
        for t in live:
            if "s" in t:
                tx_, tz_ = t["s"]["x"], t["s"]["z"]
            else:
                tx_, tz_ = t["a"]["wx"], t["a"]["wz"]
            d = (tx_ - x) ** 2 + (tz_ - z) ** 2
            if d <= bd:
                bd, best = d, t
        if best is None:
            continue
        if r["op"] == "remove":
            if "s" in best:
                drop.add(best["s"]["i"])
            else:
                add.remove(best["a"])
            live.remove(best)
            continue
        e = edit.setdefault(best["s"]["i"], {}) if "s" in best else best["a"]
        if r["op"] == "move" and isinstance(r.get("to"), list) and len(r["to"]) == 2:
            if "s" in best:
                e["x"], e["z"] = float(r["to"][0]), float(r["to"][1])
            else:
                best["a"]["wx"], best["a"]["wz"] = float(r["to"][0]), float(r["to"][1])
        if "cls" in r:
            e["p0"] = int(r["cls"])
        if "dbh" in r:
            e["p1"] = int(r["dbh"])
    return drop, edit, add


# ---------------------------------------------------------------- client sizing
def instance_size(p0, wx, wz, dbh, p2):
    """assemble.js TC13/FD14 allometry.

    Returns (form, young, height_scale, spread_scale, jitter, variant, arch)."""
    mix = TREE_FORM_MIX.get(p0, TREE_FORM_MIX[0])
    u = hash_frac(wx, wz, 1)
    form = mix[0][0]
    for f, w in mix:
        form = f
        u -= w
        if u < 0:
            break
    young = bool((p2 & 1) and dbh <= 4 and form in FORM_YOUNG)
    if young:
        v = 0
    else:
        nv = FORM_VARIANTS.get(form, 1)
        v = min(nv - 1, int(hash_frac(wx, wz, 2) * nv))
    s_rel, w_rel, arch_id = TREE_SPECIES[p0] if 0 <= p0 < len(TREE_SPECIES) else TREE_SPECIES[0]
    arch_h, arch_w = TREE_ARCH[arch_id]
    dbh = max(4, dbh)
    jitter = 0.9 + ((wx * 13.7 + wz * 7.3) % 1.0) * 0.2
    dbh_n = dbh + 4 if (p2 & 1) else dbh
    hf = 0.46 + 0.80 * math.sqrt(dbh_n / 24.0)
    s_h = max(0.55, min(1.52, hf * s_rel))
    s_w = max(0.45, min(1.42, s_h * w_rel *
                        (0.80 + 0.40 * min(1.0, dbh_n / 26.0))))
    if p2 & 4:                                  # planted median / traffic island
        s_h = min(s_h, 7.2 / arch_h)
        s_w = min(s_w, 4.6 / arch_w, s_h * 1.1)
    elif p2 & 2:                                # rear-yard volunteer
        s_h = min(s_h, 1.12)
        s_w = min(s_w, 1.15)
    return form, young, s_h, s_w, jitter, v, arch_id


def bxt_id(form, v, young):
    if form == "G":
        return "G"
    if young:
        return form + "_y"
    ids = BXT_ID[form]
    return ids[min(v, len(ids) - 1)]


# ---------------------------------------------------------------- geometry
def normalize_proto(leaf, bark, target_h, target_w):
    """Squeeze a form onto its design box (bxtrees header H/W, the client's
    TREE_ARCH x hk/wk x variant envelope) so an instance scale of sH/sW means the
    client's envelope: height = H * sH * jitter, crown = W * sW."""
    lP, lN, lUV, lI = leaf
    bP, bN, bUV, bI = bark
    if not lP.size:
        return leaf, bark
    y0 = min(lP[:, 1].min(), bP[:, 1].min() if bP.size else lP[:, 1].min())
    y1 = max(lP[:, 1].max(), bP[:, 1].max() if bP.size else lP[:, 1].max())
    h = y1 - y0
    crown = float(max(np.ptp(lP[:, 0]), np.ptp(lP[:, 2])))
    if h <= 0 or crown <= 0:
        return leaf, bark
    sy, sxz = target_h / h, target_w / crown
    S = np.array([sxz, sy, sxz])
    inv = 1.0 / S

    def fixed(P, N):
        n = N * inv[None, :]
        ln = np.linalg.norm(n, axis=1, keepdims=True)
        ln[ln == 0] = 1.0
        return P * S, n / ln

    lP, lN = fixed(lP, lN)
    bP, bN = fixed(bP, bN)
    return (lP, lN, lUV, lI), (bP, bN, bUV, bI)


def read_bxt(path):
    """bxtrees web pack: gzip(u32 headerLen + JSON header + quantised arrays)."""
    with open(path, "rb") as f:
        buf = gzip.decompress(f.read())
    hl = struct.unpack_from("<I", buf, 0)[0]
    head = json.loads(buf[4:4 + hl].decode("utf-8"))
    base = 4 + hl
    tri8 = np.asarray((0, 2, 1, 0, 3, 2, 0, 4, 3, 0, 5, 4, 0, 6, 5, 0, 7, 6),
                      dtype=np.int64)

    def unpack(h, leaf):
        nv = h["nv"]
        lo = np.asarray(h["box"][0], dtype=np.float64)
        hi = np.asarray(h["box"][1], dtype=np.float64)
        q = np.frombuffer(buf, dtype="<i2", count=nv * 3,
                          offset=base + h["pos"][0]).reshape(nv, 3).astype(np.float64)
        P = lo[None, :] + ((q + 32768.0) / 65535.0) * (hi - lo)[None, :]
        N = np.frombuffer(buf, dtype="i1", count=nv * 3,
                          offset=base + h["nrm"][0]).reshape(nv, 3).astype(np.float64) / 127.0
        if leaf:
            UV = np.frombuffer(buf, dtype="<u2", count=nv * 2,
                               offset=base + h["uv"][0]).reshape(nv, 2).astype(np.float64) / 65535.0
            cards = h["cards"]
            I = tri8[None, :] + (np.arange(cards, dtype=np.int64) * 8)[:, None]
            return P, N, UV, I.reshape(-1, 3)
        UV = np.frombuffer(buf, dtype="<f4", count=nv * 2,
                           offset=base + h["uv"][0]).reshape(nv, 2).astype(np.float64)
        I = np.frombuffer(buf, dtype="<u4", count=h["ni"],
                          offset=base + h["idx"][0]).reshape(-1, 3).astype(np.int64)
        return P, N, UV, I

    return head, unpack(head["w1"]["leaf"], True), unpack(head["w1"]["bark"], False)


def read_trees25_pool(pool):
    """One pool of the trees25 bake: f32/i8/u8/u16 attributes at bin offsets."""
    idx = json.load(open(os.path.join(TREES25, "trees25.json")))
    with open(os.path.join(TREES25, "trees25.bin"), "rb") as f:
        B = f.read()
    P = idx["pools"][pool]
    dt = {"f32": "<f4", "i8": "i1", "u8": "u1", "u16": "<u2", "u32": "<u4"}

    def attr(a):
        off, count, comps, typ, norm = a
        arr = np.frombuffer(B, dtype=dt[typ], count=count * comps,
                            offset=off).reshape(count, comps)
        if norm and typ in ("i8", "u8"):
            arr = arr.astype(np.float64) / (127.0 if typ == "i8" else 255.0)
        return arr.astype(np.float64)

    def mesh(m):
        nv = m["attrs"]["position"][1]
        P_ = attr(m["attrs"]["position"])
        N_ = attr(m["attrs"]["normal"]) if "normal" in m["attrs"] else np.tile([0.0, 1.0, 0.0], (nv, 1))
        UV_ = attr(m["attrs"]["uv"]) if "uv" in m["attrs"] else np.zeros((nv, 2))
        off, count, typ = m["index"]
        I_ = np.frombuffer(B, dtype=dt[typ], count=count,
                           offset=off).reshape(-1, 3).astype(np.int64)
        return P_, N_, UV_, I_

    return idx, mesh(P["trunk0"]), mesh(P["leaves0"])


def atlas_cell_png(cell, path, max_px=1024):
    """Cut one 512 px leaf-atlas cell out of the trees25 atlas as PNG.

    Returns (u0, v0, du, dv) for the UV remap of that pool's leaf cards."""
    idx = json.load(open(os.path.join(TREES25, "trees25.json")))
    with open(os.path.join(TREES25, "trees25.bin"), "rb") as f:
        B = f.read()
    off, ln, _ = idx["atlas"]["gz"]
    raw = gzip.decompress(B[off:off + ln])
    n = ATLAS_NC * ATLAS_CS
    img = np.frombuffer(raw, dtype="u1", count=n * n * 4).reshape(n, n, 4)
    cx, cy = cell % ATLAS_NC, cell // ATLAS_NC
    x0, x1 = cx * ATLAS_CS, (cx + 1) * ATLAS_CS
    # v up: cell row cy = canvas row cy counted from the bottom
    y0, y1 = n - (cy + 1) * ATLAS_CS, n - cy * ATLAS_CS
    im = Image.fromarray(img[y0:y1, x0:x1], "RGBA")
    if max(im.size) > max_px:
        im = im.resize((max_px, max_px), Image.LANCZOS)
    im.save(path)
    e = 1.5 / n
    u0, u1 = cx / ATLAS_NC + e, (cx + 1) / ATLAS_NC - e
    v0, v1 = cy / ATLAS_NC + e, (cy + 1) / ATLAS_NC - e
    return u0, v0, u1 - u0, v1 - v0


# ---------------------------------------------------------------- textures
def write_leaf_png(src, dst):
    im = Image.open(src)
    if im.mode != "RGBA":
        im = im.convert("RGBA")
    if max(im.size) > 1024:
        s = 1024.0 / max(im.size)
        im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))),
                       Image.LANCZOS)
    im.save(dst)
    return os.path.getsize(dst)


def write_bark_jpg(src, dst):
    im = Image.open(src).convert("RGB")
    if max(im.size) > 1024:
        s = 1024.0 / max(im.size)
        im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))),
                       Image.LANCZOS)
    im.save(dst, quality=88)
    return os.path.getsize(dst)


# ---------------------------------------------------------------- USD authoring
def preview_material(stage, path, tex_file, *, opacity=False, roughness=0.7):
    """UsdPreviewSurface <- UsdUVTexture <- UsdPrimvarReader_float2."""
    mat = UsdShade.Material.Define(stage, path)
    surf = UsdShade.Shader.Define(stage, path + "/Surface")
    surf.CreateIdAttr("UsdPreviewSurface")
    surf.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
    surf.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
    tex = UsdShade.Shader.Define(stage, path + "/Texture")
    tex.CreateIdAttr("UsdUVTexture")
    tex.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(tex_file))
    tex.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB")
    tex.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
    tex.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
    tex.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(1, 1, 1, 1))
    tex.CreateInput("fallback", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(1, 1, 1, 1))
    rgb = tex.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
    st = UsdShade.Shader.Define(stage, path + "/UVReader")
    st.CreateIdAttr("UsdPrimvarReader_float2")
    st.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")
    tex.CreateInput("st", Sdf.ValueTypeNames.TexCoord2f).ConnectToSource(
        st.CreateOutput("result", Sdf.ValueTypeNames.TexCoord2f))
    surf.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(rgb)
    if opacity:
        surf.CreateInput("opacityThreshold", Sdf.ValueTypeNames.Float).Set(0.5)
        surf.CreateInput("opacity", Sdf.ValueTypeNames.Float).ConnectToSource(
            tex.CreateOutput("a", Sdf.ValueTypeNames.Float))
    surf.CreateOutput("surface", Sdf.ValueTypeNames.Token)
    mat.CreateSurfaceOutput().ConnectToSource(surf.ConnectableAPI(), "surface")
    return mat


def author_mesh(stage, path, P, N, UV, I, mat, *, double_sided=False):
    m = UsdGeom.Mesh.Define(stage, path)
    m.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(
        np.ascontiguousarray(P, dtype=np.float32)))
    m.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(
        np.ascontiguousarray(N, dtype=np.float32)))
    m.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
    m.CreateFaceVertexCountsAttr(Vt.IntArray([3] * len(I)))
    m.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(
        np.ascontiguousarray(I, dtype=np.int32).ravel()))
    pv = UsdGeom.PrimvarsAPI(m).CreatePrimvar(
        "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.vertex)
    pv.Set(Vt.Vec2fArray.FromNumpy(np.ascontiguousarray(UV, dtype=np.float32)))
    m.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(*P.min(axis=0).astype(float)),
                                      Gf.Vec3f(*P.max(axis=0).astype(float))]))
    m.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    m.CreateDoubleSidedAttr(bool(double_sided))
    UsdShade.MaterialBindingAPI.Apply(m.GetPrim()).Bind(mat)
    return m


def write_model(path, pid, form, source, leaf, bark, leaf_png, bark_jpg, census):
    """leaf/bark = (P, N, UV, I); leaf UVs must already be in the leaf texture."""
    stage = Usd.Stage.CreateNew(path)
    stage.SetMetadata("metersPerUnit", 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    root = UsdGeom.Xform.Define(stage, "/Tree")
    stage.SetDefaultPrim(root.GetPrim())
    UsdGeom.Scope.Define(stage, "/Tree/Materials")
    leaf_mat = preview_material(stage, "/Tree/Materials/Leaves",
                                "../textures/" + os.path.basename(leaf_png),
                                opacity=True, roughness=0.65)
    bark_mat = preview_material(stage, "/Tree/Materials/Bark",
                                "../textures/" + os.path.basename(bark_jpg),
                                roughness=0.92)
    lb = author_mesh(stage, "/Tree/Leaves", *leaf, leaf_mat, double_sided=True)
    bk = author_mesh(stage, "/Tree/Bark", *bark, bark_mat, double_sided=False)
    lb.GetPrim().SetCustomDataByKey("role", "leaves")
    bk.GetPrim().SetCustomDataByKey("role", "bark")
    allP = np.vstack([leaf[0], bark[0]])
    h = float(allP[:, 1].max() - allP[:, 1].min())
    crown = float(max(np.ptp(leaf[0][:, 0]), np.ptp(leaf[0][:, 2])))
    tris = int(len(leaf[3]) + len(bark[3]))
    prim = root.GetPrim()
    prim.SetCustomDataByKey("prototype", pid)
    prim.SetCustomDataByKey("clientForm", form)
    prim.SetCustomDataByKey("source", source)
    prim.SetCustomDataByKey("heightMetres", round(h, 3))
    prim.SetCustomDataByKey("crownWidthMetres", round(crown, 3))
    prim.SetCustomDataByKey("triangles", tris)
    stage.GetRootLayer().customLayerData = {
        "generator": "valdrada tools/usd/trees_to_usd.py",
        "prototype": pid,
        "clientForm": form,
        "censusClasses": Vt.StringArray([str(c) for c in sorted(census)]),
        "source": source,
        "heightMetres": round(h, 3),
        "crownWidthMetres": round(crown, 3),
        "triangles": tris,
        "textures": {"leaf": os.path.basename(leaf_png),
                     "bark": os.path.basename(bark_jpg)},
        "worldFrame": "metres, y up; base near y=0, crown axis +Y",
        "notes": "leaf cards are doubleSided with UsdPreviewSurface opacityThreshold "
                 "0.5 fed from the leaf atlas alpha; bark is a single-sided mesh",
    }
    stage.Save()
    return {"id": pid, "form": form, "source": source,
            "height": round(h, 3), "crown": round(crown, 3), "tris": tris,
            "leafTris": int(len(leaf[3])), "barkTris": int(len(bark[3])),
            "leafTex": leaf_png, "barkTex": bark_jpg}


def write_tile_layer(path, key, origin, inst):
    """inst: prototype id -> [(x, y, z, rot, sx, sy)] in tile-local metres."""
    stage = Usd.Stage.CreateNew(path)
    stage.SetMetadata("metersPerUnit", 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    root = UsdGeom.Xform.Define(stage, "/Trees")
    stage.SetDefaultPrim(root.GetPrim())
    UsdGeom.Xform.Define(stage, "/Trees/Prototypes")
    counts = {}
    for pid, rows in inst.items():
        if not rows:
            continue
        prim = UsdGeom.Xform.Define(stage, f"/Trees/Prototypes/{pid}")
        prim.GetPrim().GetReferences().AddReference(f"./models/{pid}.usda")
        pi = UsdGeom.PointInstancer.Define(stage, f"/Trees/{pid}")
        n = len(rows)
        pos = np.empty((n, 3), dtype=np.float32)
        scl = np.empty((n, 3), dtype=np.float32)
        quat = []
        for i, (x, y, z, rot, sx, sy) in enumerate(rows):
            pos[i] = (x, y, z)
            scl[i] = (sx, sy, sx)
            a = rot * 0.5
            quat.append(Gf.Quath(math.cos(a), 0.0, math.sin(a), 0.0))
        pi.CreatePositionsAttr(Vt.Vec3fArray.FromNumpy(pos))
        pi.CreateOrientationsAttr(Vt.QuathArray(quat))
        pi.CreateScalesAttr(Vt.Vec3fArray.FromNumpy(scl))
        pi.CreateProtoIndicesAttr(Vt.IntArray([0] * n))
        pi.CreatePrototypesRel().AddTarget(f"/Trees/Prototypes/{pid}")
        pi.GetPrim().SetCustomDataByKey("prototype", pid)
        pi.GetPrim().SetCustomDataByKey("count", n)
        counts[pid] = n
    stage.GetRootLayer().customLayerData = {
        "generator": "valdrada tools/usd/trees_to_usd.py",
        "tile": key,
        "originX": float(origin[0]),
        "originZ": float(origin[1]),
        "tileSize": TILE_SIZE,
        "coordinateFrame": "tile-local metres (the master applies the tile origin); y absolute",
        "instanceCount": int(sum(counts.values())),
        "prototypeCounts": counts,
        "prototypePattern": "/Trees/Prototypes/<id> references ./models/<id>.usda; "
                            "one PointInstancer /Trees/<id> per prototype",
        "worldFrame": "metres, x east, y up, z south; rotations about +Y",
    }
    stage.Save()
    return counts


# ---------------------------------------------------------------- tile loop
def tile_keys(args):
    cx = (args.center_lon - LON0) * M_PER_DEG_LON
    cz = -(args.center_lat - LAT0) * M_PER_DEG_LAT
    ctx = int(math.floor(cx / TILE_SIZE))
    ctz = int(math.floor(cz / TILE_SIZE))
    return [(tx, tz) for tx in range(ctx - args.radius_tiles, ctx + args.radius_tiles + 1)
            for tz in range(ctz - args.radius_tiles, ctz + args.radius_tiles + 1)], (ctx, ctz)


def tile_records(path, forestry, boxes, ov_rows, extra):
    head, sec = read_tile(path)
    ox, oz = float(head["origin"][0]), float(head["origin"][1])
    res = int(head.get("res", 128))
    samp = terrain_sampler(sec, res)
    tri = sidewalk_tris(sec)
    solids = building_solids(sec)
    recs = []
    if "furn" in sec:
        fur = np.asarray(sec["furn"], dtype=np.uint8).reshape(-1, 20)
        for r in fur:
            if r[0] != TREE_KIND:
                continue
            x, y, z, rot = struct.unpack_from("<ffff", r, 4)
            recs.append({"y": float(y), "rot": float(rot),
                         "wx": float(x) + ox, "wz": float(z) + oz,
                         "p0": int(r[1]), "p1": int(r[2]), "p2": int(r[3])})
    key = f"{int(round(ox / TILE_SIZE))}_{int(round(oz / TILE_SIZE))}"
    inv = [int(v) for v in (forestry["t"].get(key) or [])]
    drop, edit, add = apply_fixes(recs, ox, oz, inv, boxes, ov_rows.get(key, []), tri)
    out = []
    fallback = 0
    in_building = 0
    for i, r in enumerate(recs):
        if i in drop:
            continue
        e = edit.get(i, {})
        wx = float(e.get("x", r["wx"]))
        wz = float(e.get("z", r["wz"]))
        if inside_building(wx - ox, wz - oz, solids):
            in_building += 1          # the client's placeGuard drops these too
            continue
        if "x" in e:
            y = samp(wx - ox, wz - oz) + PAVEMENT
        else:
            y = r["y"]
            g = samp(wx - ox, wz - oz)
            if not (g - 0.6 <= y <= g + 3.0):
                y = g + PAVEMENT
                fallback += 1
        out.append({"x": wx - ox, "y": y, "z": wz - oz, "rot": r["rot"],
                    "wx": wx, "wz": wz, "p0": int(e.get("p0", r["p0"])),
                    "p1": int(e.get("p1", r["p1"])), "p2": r["p2"]})
    for a in add:
        if inside_building(a["wx"] - ox, a["wz"] - oz, solids):
            continue
        out.append({"x": a["wx"] - ox, "y": samp(a["wx"] - ox, a["wz"] - oz) + PAVEMENT,
                    "z": a["wz"] - oz, "rot": a["rot"], "wx": a["wx"], "wz": a["wz"],
                    "p0": a["p0"], "p1": a["p1"], "p2": a["p2"]})
    # TSX (AR34): a class-0 census street tree the tiles could not name takes the
    # class of the tree_species_extra record within 0.35 m (assemble.js tsxAt)
    n_extra = 0
    if extra:
        for r in out:
            if r["p0"] != 0 or not (r["p2"] & 1):
                continue
            X, Z = r["x"] * 10.0, r["z"] * 10.0
            best, bd = 0, 12.25
            for i in range(0, len(extra), 3):
                dx = extra[i] - X
                dz = extra[i + 1] - Z
                d = dx * dx + dz * dz
                if d < bd:
                    bd, best = d, extra[i + 2]
            if best:
                r["p0"] = best
                n_extra += 1
    return {"ox": ox, "oz": oz, "records": out, "dropped": len(drop),
            "added": len(add), "fallbackY": fallback, "fixed": len(edit),
            "speciesExtra": n_extra, "insideBuilding": in_building, "compiled": len(recs)}


def load_fixes():
    """The client's runtime tree fixes (inventory, overlay rows by tile, extra species), loaded once."""
    forestry = json.load(open(FORESTRY))
    overlay = json.load(open(OVERLAY))
    extra = json.load(open(SPECIES_EXTRA))
    ov_rows = {}
    for r in overlay["rows"]:
        k = f"{math.floor(float(r['x']) / TILE_SIZE)}_{math.floor(float(r['z']) / TILE_SIZE)}"
        ov_rows.setdefault(k, []).append(r)
    return {"forestry": forestry, "boxes": forestry["boxes"], "ov_rows": ov_rows, "extra": extra}


def tile_rows(path, key, fixes):
    """One tile's instances: (tile_records info, [(prototype id, record, width scale, height scale)])."""
    info = tile_records(path, fixes["forestry"], fixes["boxes"], fixes["ov_rows"], fixes["extra"].get(key) or [])
    if f"{int(round(info['ox'] / TILE_SIZE))}_{int(round(info['oz'] / TILE_SIZE))}" != key:
        raise SystemExit(f"{key}: header origin {info['ox']},{info['oz']} is not this tile")
    rows = []
    for r in info["records"]:
        form, young, s_h, s_w, jitter, v, arch = instance_size(
            r["p0"], r["wx"], r["wz"], r["p1"], r["p2"])
        rows.append((bxt_id(form, v, young), r, s_w, s_h * jitter))
    return info, rows


def write_proto(pid, out, census=()):
    """Write one tree prototype layer <out>/models/<pid>.usda and its leaf/bark textures; returns its metadata."""
    form = pid.split("_")[0]
    tex = os.path.join(out, "textures")
    os.makedirs(tex, exist_ok=True)
    os.makedirs(os.path.join(out, "models"), exist_ok=True)
    if pid == "G":
        _, trunk, leaves = read_trees25_pool("treeG")
        u0, v0, du, dv = atlas_cell_png(GINKGO_CELL, os.path.join(tex, "leaf_G.png"))
        uv = (leaves[2] - np.array([u0, v0])) / np.array([du, dv])
        leaf = (leaves[0], leaves[1], uv, leaves[3])
        bark = trunk
        head = {"bark": "oak", "F": "G", "H": 8.2425, "W": 6.1819}
        src = f"{TREES25}/trees25.bin pool treeG (leaf atlas cell 7)"
        leaf_png = os.path.join(tex, "leaf_G.png")
    else:
        head, leaf, bark = read_bxt(os.path.join(BXTREES, pid + ".bin"))
        src = f"{BXTREES}/{pid}.bin w1"
        leaf_png = os.path.join(tex, "leaf_" + head["F"] + ".png")
        write_leaf_png(os.path.join(BXTREES, head["F"] + "_leaf_col.webp"), leaf_png)
    leaf, bark = normalize_proto(leaf, bark, float(head["H"]), float(head["W"]))
    bark_jpg = os.path.join(tex, "bark_" + head["bark"] + ".jpg")
    if not os.path.isfile(bark_jpg):
        write_bark_jpg(os.path.join(BXTREES, "bark_" + head["bark"] + "_col.jpg"), bark_jpg)
    m = write_model(os.path.join(out, "models", pid + ".usda"), pid, head.get("F", form), src, leaf, bark,
                    leaf_png, bark_jpg, census)
    m["leafBytes"] = os.path.getsize(leaf_png)
    m["barkBytes"] = os.path.getsize(bark_jpg)
    log(f"model {pid}: {m['tris']} tris ({m['leafTris']} leaf + {m['barkTris']} bark), "
        f"h {m['height']} m crown {m['crown']} m, leaf {m['leafBytes']} B, bark {m['barkBytes']} B")
    return m


# ---------------------------------------------------------------- verify/report
def verify(out, tiles, proto_meta):
    print("\n== verification ==")
    prim_total = 0
    inst_total = 0
    instancers = 0
    bad = []
    sizes = {}
    for key, info in tiles.items():
        path = os.path.join(out, f"{key}.usda")
        sizes[key] = os.path.getsize(path)
        stage = Usd.Stage.Open(path)
        nprim = sum(1 for _ in stage.Traverse())
        n = 0
        for prim in stage.Traverse():
            if prim.IsA(UsdGeom.PointInstancer):
                instancers += 1
                n += int(len(UsdGeom.PointInstancer(prim).GetPositionsAttr().Get()))
        prim_total += nprim
        inst_total += n
        if n != info["count"]:
            bad.append(f"{key}: {n} instanced positions != {info['count']}")
        for pid in info["instances"]:
            p = stage.GetPrimAtPath(f"/Trees/Prototypes/{pid}")
            if not p or not p.GetChildren():
                bad.append(f"{key}: prototype {pid} did not compose")
        print(f"  {key}: opened, {nprim} prims, {n} instances in "
              f"{len(info['instances'])} PointInstancers, {sizes[key]} bytes")
    print(f"opened {len(tiles)}/{len(tiles)} tile layers; prims {prim_total}, "
          f"instances {inst_total}, PointInstancers {instancers}")
    for pid, m in proto_meta.items():
        path = os.path.join(out, "models", pid + ".usda")
        stage = Usd.Stage.Open(path)
        meshes = [p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh)]
        tris = sum(len(UsdGeom.Mesh(p).GetFaceVertexIndicesAttr().Get()) // 3
                   for p in meshes)
        if tris != m["tris"]:
            bad.append(f"{pid}: authored {tris} triangles != expected {m['tris']}")
        tex_ok = 0
        for p in stage.Traverse():
            if p.IsA(UsdShade.Shader) and p.GetAttribute("inputs:file"):
                ap = p.GetAttribute("inputs:file").Get()
                fp = os.path.normpath(os.path.join(os.path.dirname(path), ap.path))
                if os.path.isfile(fp):
                    tex_ok += 1
                else:
                    bad.append(f"{pid}: texture {ap.path} does not resolve ({fp})")
        if tex_ok != 2:
            bad.append(f"{pid}: {tex_ok} texture references, expected 2")
        print(f"  model {pid}: {len(meshes)} meshes, {tris} triangles, "
              f"{tex_ok} textures resolve")
    print(f"opened {len(proto_meta)} prototype layers")
    if bad:
        for b in bad:
            print("FAIL", b)
        raise SystemExit("verification failed")
    return inst_total, sizes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--center-lat", type=float, default=40.80955)
    ap.add_argument("--center-lon", type=float, default=-73.95905)
    ap.add_argument("--radius-tiles", type=int, default=2,
                    help="ring radius around the centre tile (2 -> 5x5)")
    ap.add_argument("--out", default="out/usd/trees", help="output directory")
    ap.add_argument("--tiles", default="client/public/tiles", help="tile directory")
    a = ap.parse_args(argv)

    keys, centre = tile_keys(a)
    os.makedirs(os.path.join(a.out, "models"), exist_ok=True)
    os.makedirs(os.path.join(a.out, "textures"), exist_ok=True)
    fixes = load_fixes()

    # ---- pass 1: records, fixes, prototype assignment
    tiles = {}
    usage = {}
    census = {}
    for tx, tz in keys:
        key = f"{tx}_{tz}"
        path = os.path.join(a.tiles, f"t_{key}.bin")
        if not os.path.isfile(path):
            log(f"skip {key}: no {path}")
            continue
        info, rows = tile_rows(path, key, fixes)
        for pid, r, _sw, _sy in rows:
            usage[pid] = usage.get(pid, 0) + 1
            census.setdefault(pid, set()).add(int(r["p0"]))
        tiles[key] = {"info": info, "rows": rows, "count": len(rows), "instances": {}}
        log(f"read {key}: {info['compiled']} compiled, {info['dropped']} dropped, "
            f"{info['insideBuilding']} inside a building, {info['added']} added, "
            f"{info['fixed']} class/dbh fixed, {info['speciesExtra']} named by "
            f"tree_species_extra, {info['fallbackY']} y fallbacks -> {len(rows)} instances")

    if not tiles:
        raise SystemExit("no tiles read")
    used = [p for p in sorted(usage) if usage[p] > 0]
    log(f"\n{len(used)} prototypes used: " +
        ", ".join(f"{p}({usage[p]})" for p in used))

    # ---- prototypes + textures
    proto_meta = {}
    for pid in used:
        m = write_proto(pid, a.out, census.get(pid, set()))
        proto_meta[pid] = m

    # ---- pass 2: instance layers
    heights, crowns = [], []
    total_inst = 0
    expanded = 0
    json_tiles = {}
    for key, t in tiles.items():
        per = {}
        for pid, r, s_w, s_y in t["rows"]:
            per.setdefault(pid, []).append((r["x"], r["y"], r["z"], r["rot"], s_w, s_y))
            m = proto_meta[pid]
            heights.append(m["height"] * s_y)
            crowns.append(m["crown"] * s_w)
            expanded += m["tris"]
        counts = write_tile_layer(os.path.join(a.out, key + ".usda"), key,
                                  (t["info"]["ox"], t["info"]["oz"]), per)
        t["instances"] = counts
        total_inst += sum(counts.values())
        json_tiles[key] = {
            "origin": [t["info"]["ox"], t["info"]["oz"]],
            "count": int(sum(counts.values())),
            "instances": counts,
            "compiledRecords": t["info"]["compiled"],
            "droppedByInventory": t["info"]["dropped"],
            "droppedInsideBuildings": t["info"]["insideBuilding"],
            "addedByInventoryOrOverlay": t["info"]["added"],
            "classDbhFixed": t["info"]["fixed"],
            "namedBySpeciesExtra": t["info"]["speciesExtra"],
            "yFallbacks": t["info"]["fallbackY"],
            "layer": key + ".usda",
        }

    # ---- trees.json
    man = {
        "generator": "valdrada tools/usd/trees_to_usd.py",
        "tileSize": TILE_SIZE,
        "centerTile": f"{centre[0]}_{centre[1]}",
        "radiusTiles": a.radius_tiles,
        "worldFrame": "metres, x east, y up, z south; tile layers are tile-local, "
                      "the master applies the tile origin",
        "recordSource": "tile `furn` section, 20-byte records kind 1 (FURN.TREE); "
                        "x/z tile-local, y absolute pavement height",
        "fixSources": [FORESTRY, OVERLAY, SPECIES_EXTRA],
        "species": "client/src/city/furnitureKit.js TREE_FORM_MIX: census class p0 -> "
                   "client tree form (young form for p2&1 with dbh <= 4 in)",
        "sizing": "client assemble.js TC13/FD14 allometry: height = prototype height * "
                  "sH * jitter, crown = prototype crown * sW; TREE_ARCH envelope A 12.6/10.8, "
                  "B 10.6/9.2, C 8.0/6.0",
        "prototypes": {pid: {"file": "models/" + pid + ".usda",
                             "clientForm": m["form"], "source": m["source"],
                             "triangles": m["tris"],
                             "heightMetres": m["height"],
                             "crownWidthMetres": m["crown"],
                             "censusClasses": sorted(census.get(pid, set())),
                             "leafTexture": os.path.relpath(m["leafTex"], a.out),
                             "barkTexture": os.path.relpath(m["barkTex"], a.out)}
                       for pid, m in proto_meta.items()},
        "prototypeOrder": used,
        "totals": {"instances": int(total_inst),
                   "prototypes": len(proto_meta),
                   "prototypeTriangles": int(sum(m["tris"] for m in proto_meta.values())),
                   "expandedTriangles": int(expanded)},
        "tiles": json_tiles,
    }
    with open(os.path.join(a.out, "trees.json"), "w") as f:
        json.dump(man, f, indent=1)
        f.write("\n")

    verify(a.out, json_tiles, proto_meta)

    # ---- report
    print("\n== trees ==")
    print(f"run: {' '.join(sys.argv)}")
    print(f"tiles {len(json_tiles)}, instances {total_inst}, prototypes {len(proto_meta)}")
    comp = sum(t["compiledRecords"] for t in json_tiles.values())
    drop = sum(t["droppedByInventory"] for t in json_tiles.values())
    inb = sum(t["droppedInsideBuildings"] for t in json_tiles.values())
    add = sum(t["addedByInventoryOrOverlay"] for t in json_tiles.values())
    fix = sum(t["classDbhFixed"] for t in json_tiles.values())
    sx = sum(t["namedBySpeciesExtra"] for t in json_tiles.values())
    print(f"compiled FURN.TREE records {comp}; inventory/overlay dropped {drop}, "
          f"inside-a-building dropped {inb}, added {add}, class/dbh fixed {fix}, "
          f"species named by tree_species_extra {sx} -> {total_inst} instances")
    per_count = {}
    for t in json_tiles.values():
        for pid, n in t["instances"].items():
            per_count[pid] = per_count.get(pid, 0) + n
    print("\nproto         form  classes        tris   leaf  bark   height  crown   "
          "instances  expandedTris")
    for pid in used:
        m = proto_meta[pid]
        cl = ",".join(str(c) for c in sorted(census.get(pid, set())))
        print(f"{pid:12s}  {m['form']:4s}  {cl:13s} {m['tris']:6d} {m['leafTris']:5d} "
              f"{m['barkTris']:5d}  {m['height']:6.2f} {m['crown']:6.2f}  "
              f"{per_count.get(pid, 0):9d}  {per_count.get(pid, 0) * m['tris']:13d}")
    print(f"total prototype triangles {sum(m['tris'] for m in proto_meta.values())}, "
          f"expanded {expanded}")
    h = np.asarray(heights)
    c = np.asarray(crowns)
    q = lambda v, p: float(np.percentile(v, p))
    print(f"\ninstanced tree height m: min {h.min():.2f}  p5 {q(h, 5):.2f}  "
          f"median {q(h, 50):.2f}  p95 {q(h, 95):.2f}  max {h.max():.2f}")
    print(f"instanced crown width m: min {c.min():.2f}  p5 {q(c, 5):.2f}  "
          f"median {q(c, 50):.2f}  p95 {q(c, 95):.2f}  max {c.max():.2f}")
    sizes = [os.path.getsize(os.path.join(a.out, k + ".usda")) for k in json_tiles]
    print(f"\ntile layer bytes: min {min(sizes)}, max {max(sizes)}, total {sum(sizes)}")
    texb = 0
    for fn in sorted(os.listdir(os.path.join(a.out, "textures"))):
        fp = os.path.join(a.out, "textures", fn)
        texb += os.path.getsize(fp)
        print(f"  texture {fn}: {os.path.getsize(fp)} bytes")
    print(f"texture bytes {texb}, trees.json "
          f"{os.path.getsize(os.path.join(a.out, 'trees.json'))} bytes")
    print(f"\nwrote {os.path.join(a.out, 'trees.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
