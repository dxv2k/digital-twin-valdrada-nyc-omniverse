#!/usr/bin/env python3
"""One Valdrada tile (.bin) -> one plain-text OpenUSD (.usda) stage.

    uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python tools/usd/tile_to_usd.py --tile 2_-6 --out out/usd/

Geometry is tile-local metres (x east, z south, y up), written under the layer's
defaultPrim /Tile with NO origin translate: the master stage (city_to_usd.py)
payloads this file on /World/Tiles/T<tx>_<tz> and supplies the origin there, so the
origin is applied exactly once. Materials live in the tile layer and reference the
shared jpg folder (<out_dir>/../textures by default) by relative asset path.

Sections read: bldg, bldgXZ, bholes, roads, roadVerts, furn, terrain, plus the
ground triangle soups asphalt, sidewalk, curb, paintW, paintY, grass.

Textured surfaces (see usd_tex.py for the client citations):
  * ground/terrain/road ribbons carry `primvars:st` as a planar world-metre map
    (u = (x+ox)/tile, v = -(z+oz)/tile; the negated v keeps the tangent frame
    right-handed against +Y) with UsdPreviewSurface albedo + normal (+ roughness)
    textures at the client's tiling: asphalt 6.25 m, grass/terrain 4.55 m,
    granite kerb 2.94 m; the sidewalk is a generated 4x4 panel of 5 ft flags
    (6.096 m) mapped on the street grid (u along MG_A, v along -MG_B). Lane
    paint stays a flat colour.
  * building walls map into a generated facade ATLAS (usd_tex.facade_layout):
    K bays x (2 ground + 2 mid + 1 top) floors + a parapet band, three maps
    (albedo, normal, roughness/metallic). u = -(perimeter metres / the face's
    bay width + the building's bay phase) / K (bay count rounded per ring so no
    window clips at a corner; negated so dP/du x dP/dv is the outward normal);
    v maps the wall zone by zone: the bottom <= 2 floors into the ground rows
    (street grime, splash, grade line), the shaft in 2-floor chunks into the
    mid rows from the building's floor phase, the last floor into the top row
    (roofline soot, lime, streaks), the parapet into the band (coping soot), so
    a wall is one quad per zone per edge and the texture clamps in v. The
    albedo is neutral around usd_tex.WALL_LIN, times the building colour
    through the texture node's scale: the client's chain fac8Palette
    (assemble.js:643-716) x (0.92 + 0.16 colorVar) (materials.js:1296) then
    pow(1.22) * 0.88 (materials.js:3341), a cool cast neutralised (wall_tint).
    Each building picks one of 3 atlas variants (sash scheme, dressing states,
    weathering strength) and a bay/floor phase from a hash of (tile, building
    id); storefronts (the _Store band mesh at storeH) pick one of 2 shop colour
    variants and a shop phase; curtain walls (styles 3/11) take the client's
    reflectivity family (F0, tint, roughness) instead of a tint. Edges flagged
    in the record's `blind` bitmask (party walls) sample the atlas's plain
    strip at a constant u: masonry, no windows, no extra mesh or material.
  * roofs follow the client's roof system (assemble.js:2440-2700): a flat roof
    takes the FAC8 membrane (silver coat / grey EPDM / gravel / tar / pavers,
    sedum for roofKind bit 7) at the shader's own albedo x a shared weathering
    detail map, a parapet (the wall lifted 0.62-1.67 m, fac8Parapet heights)
    with a 45 mm-proud coping band; roofKind shape 1/2/3 on a rectangular
    footprint gets a slate/copper hip over its OBB; styles 1/4/5/8 at 14-46 m
    get the client's 10-19 % slate mansard (convex footprints). All roofs of a
    tile with one membrane are ONE mesh (/Tile/Buildings/Roof_<membrane>); the
    per-building attributes sit on the wall mesh (or the _Store mesh). Flat
    roofs carry rooftop plant from shared prototypes, one PointInstancer per
    class under /Tile/RoofClutter (stair bulkheads, water tanks on dunnage,
    packaged units and split condensers, soil vents, flues, skylights, tilted
    solar panels), placed with a seeded RNG per building at the client roof
    engine's densities.
  * furniture keeps its flat per-kind colours (omitted with --no-furniture).

Simplifications: courtyards (bholes) are cut through roof AND floor and get no
rooftop plant; the parapet is the facade lifted (no inner skin); the coping and
pitched roofs share the roof mesh's single material; furniture is one cube/
cylinder/cone prototype per kind; road ribbons are kept for their road records;
windows are baked (normal-mapped reveal, no parallax interior, no lit-window
emission); the wall's grain is the mid-distance strength (the client's is
distance-shaped); the client's 14 m street-grime gradient is compressed onto the
two ground floors; floors are equalised per wall (height / floorH rounded).
"""
import argparse
import json
import math
import os
import struct
import sys
import zlib

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

import usd_tex

SRGB_Q_Y = 24        # building tint luma bucket, sRGB 0..255 units
SRGB_Q_C = 10        # building tint chroma (Cb, Cr) bucket, sRGB units
WF_LADDER = (1.8, 2.4, 3.0, 3.6, 4.2, 4.8)
SF_LADDER = (2.4, 3.0, 3.6, 4.2, 4.8, 5.4)

MAGIC = 0x43544C31
TILE_SIZE = 512.0
TILE_ROOT = "/Tile"   # tile-layer defaultPrim; identity, the master supplies the origin

# section -> (Usd prim name, linear rgb, roughness). All are 9-float triangle soups.
GROUND_SECTIONS = (
    ("asphalt", "Asphalt", (0.022, 0.022, 0.024), 0.92),
    ("sidewalk", "Sidewalk", (0.300, 0.298, 0.285), 0.88),
    ("curb", "Curb", (0.220, 0.218, 0.210), 0.90),
    ("paintW", "PaintWhite", (0.720, 0.720, 0.700), 0.70),
    ("paintY", "PaintYellow", (0.580, 0.420, 0.060), 0.70),
    ("grass", "Grass", (0.050, 0.110, 0.033), 0.95),
)
TERRAIN_RGB = (0.045, 0.050, 0.038)
STRUCTURAL_SECTIONS = {"bldg", "bldgXZ", "bholes", "roads", "roadVerts", "furn", "terrain"}

# client/src/shared/geo.js
LAT0 = 40.7831
LON0 = -73.9712
M_PER_DEG_LAT = 111132.0
M_PER_DEG_LON = 111320.0 * math.cos((LAT0 * math.pi) / 180.0)

NUM_TYPES = {
    "Float32Array": "<f4",
    "Uint8Array": "u1",
    "Uint32Array": "<u4",
    "Int16Array": "<i2",
    "Uint16Array": "<u2",
}

BLDG_DTYPE = np.dtype([
    ("start", "<u4"), ("len", "<u2"), ("landmarkId", "<i2"),
    ("baseY", "<f4"), ("height", "<f4"),
    ("floors", "u1"), ("style", "u1"),
    ("r", "u1"), ("g", "u1"), ("b", "u1"),
    ("roofKind", "u1"), ("flags", "u1"), ("lit", "u1"),
    ("floorH", "<f4"), ("winW", "<f4"), ("storeH", "<f4"), ("blind", "<u4"),
    ("area", "<u2"), ("colorVar", "u1"), ("frontIdx", "u1"),
])
HOLE_DTYPE = np.dtype([("b", "<u4"), ("start", "<u4"), ("len", "<u2"), ("flags", "u1"), ("area4", "u1")])
ROAD_DTYPE = np.dtype([
    ("start", "<u4"), ("len", "<u2"), ("rclass", "u1"), ("oneway", "i1"),
    ("width", "<f4"), ("lanes", "u1"), ("park", "u1"), ("level", "u1"),
    ("speed", "u1"), ("nameIdx", "<u2"), ("mouthA", "u1"), ("mouthB", "u1"),
    ("segId", "<u4"),
])
FURN_DTYPE = np.dtype([
    ("k", "u1"), ("p0", "u1"), ("p1", "u1"), ("p2", "u1"),
    ("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("rot", "<f4"),
])

FURN_NAMES = {
    1: "Tree", 2: "LampCobra", 3: "LampCrook", 4: "Hydrant", 5: "SignalMast",
    6: "SignalPed", 7: "StreetSign", 8: "Litter", 9: "Mailbox", 10: "BusShelter",
    11: "SubwayEntrance", 12: "LinkNYC", 13: "Newsstand", 14: "Scaffold",
    15: "Bench", 16: "Awning", 17: "BikeRack", 18: "Phone", 19: "Planter",
    20: "Stoop", 21: "FireEscape", 22: "WaterTower", 23: "RoofAC",
    24: "RoofBulkhead", 25: "ChimneyPot", 26: "Standpipe", 27: "Cone",
    28: "Flag", 29: "Marquee", 30: "ChurchTower", 31: "CrossingBeacon",
    32: "ParkingMeter", 33: "Pier", 34: "ReliefPlaque", 35: "SubwaySign",
    36: "Postbox", 37: "Cone2", 38: "Barrier",
}

# kind -> (shape, x extent, y extent, z extent, linear rgb)
# Boxy street furniture is a cube, poles/cones/hydrants/trees are cylinders or cones.
# p0/p1 are ignored except that kind 21's height uses p0 floors * p1 floorH/20 when set.
FURN_PROTO = {
    1: ("cyl", 4.0, 6.0, 4.0, (0.055, 0.16, 0.045)),
    2: ("cyl", 0.28, 8.5, 0.28, (0.055, 0.055, 0.06)),
    3: ("cyl", 0.28, 7.0, 0.28, (0.055, 0.055, 0.06)),
    4: ("cyl", 0.36, 0.8, 0.36, (0.42, 0.02, 0.012)),
    5: ("cyl", 0.30, 5.5, 0.30, (0.05, 0.05, 0.055)),
    6: ("cyl", 0.16, 3.0, 0.16, (0.05, 0.05, 0.055)),
    7: ("cyl", 0.08, 3.4, 0.08, (0.05, 0.05, 0.055)),
    8: ("cyl", 0.55, 0.85, 0.55, (0.035, 0.05, 0.03)),
    9: ("cube", 0.65, 1.15, 0.5, (0.03, 0.09, 0.16)),
    10: ("cube", 4.4, 2.6, 1.6, (0.055, 0.06, 0.065)),
    11: ("cube", 2.2, 2.6, 3.0, (0.06, 0.06, 0.06)),
    12: ("cube", 0.45, 2.9, 1.05, (0.04, 0.04, 0.045)),
    13: ("cube", 2.6, 2.5, 2.0, (0.08, 0.07, 0.055)),
    14: ("cube", 6.0, 4.0, 2.2, (0.06, 0.06, 0.06)),
    15: ("cube", 1.9, 0.9, 0.65, (0.09, 0.055, 0.025)),
    16: ("cube", 4.0, 0.3, 1.5, (0.12, 0.025, 0.02)),
    17: ("cube", 1.6, 0.9, 0.15, (0.05, 0.05, 0.055)),
    18: ("cube", 0.8, 2.2, 0.6, (0.03, 0.06, 0.12)),
    19: ("cube", 1.3, 0.85, 1.3, (0.06, 0.09, 0.05)),
    20: ("cube", 2.0, 1.25, 1.5, (0.16, 0.11, 0.075)),
    21: ("cube", 3.4, 7.0, 0.8, (0.035, 0.035, 0.035)),
    22: ("cyl", 3.2, 5.0, 3.2, (0.09, 0.045, 0.022)),
    23: ("cube", 1.6, 1.1, 1.6, (0.13, 0.13, 0.13)),
    24: ("cube", 2.6, 2.4, 2.2, (0.14, 0.12, 0.10)),
    25: ("cyl", 0.4, 0.9, 0.4, (0.14, 0.07, 0.035)),
    26: ("cyl", 0.16, 1.0, 0.16, (0.12, 0.10, 0.09)),
    27: ("cone", 0.55, 0.75, 0.55, (0.75, 0.12, 0.01)),
    28: ("cyl", 0.10, 5.0, 0.10, (0.15, 0.15, 0.15)),
    29: ("cube", 3.2, 0.8, 1.2, (0.10, 0.03, 0.03)),
    30: ("cube", 3.2, 14.0, 3.2, (0.16, 0.14, 0.10)),
    31: ("cyl", 0.24, 3.0, 0.24, (0.05, 0.05, 0.055)),
    32: ("cyl", 0.16, 1.4, 0.16, (0.05, 0.05, 0.055)),
    33: ("cyl", 1.2, 8.0, 1.2, (0.10, 0.10, 0.10)),
    34: ("cube", 0.9, 1.2, 0.2, (0.15, 0.13, 0.09)),
    35: ("cyl", 0.2, 2.6, 0.2, (0.05, 0.12, 0.05)),
    36: ("cyl", 0.45, 1.3, 0.45, (0.35, 0.03, 0.02)),
    37: ("cyl", 0.45, 0.8, 0.45, (0.65, 0.16, 0.01)),
    38: ("cube", 2.0, 1.0, 0.5, (0.7, 0.25, 0.02)),
}


# --------------------------------------------------------------------------- tile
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
        sections[s["name"]] = np.frombuffer(
            raw, dtype=dt, count=s["length"], offset=base + s["offset"]).copy()
    return header, sections


# --------------------------------------------------------------- triangulation
EPS = 1e-9


def poly_area(ring):
    a = 0.0
    for i in range(len(ring)):
        x1, z1 = ring[i]
        x2, z2 = ring[(i + 1) % len(ring)]
        a += x1 * z2 - x2 * z1
    return 0.5 * a


def clean_ring(ring, want_ccw):
    out = []
    for p in ring:
        p = (float(p[0]), float(p[1]))
        if not out or abs(p[0] - out[-1][0]) > 1e-6 or abs(p[1] - out[-1][1]) > 1e-6:
            out.append(p)
    while len(out) > 1 and abs(out[0][0] - out[-1][0]) < 1e-6 and abs(out[0][1] - out[-1][1]) < 1e-6:
        out.pop()
    if len(out) < 3:
        return None
    if abs(poly_area(out)) < 1e-6:
        return None
    if (poly_area(out) > 0.0) != want_ccw:
        out.reverse()
    return out


def cross2(a, b, c):
    return (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_seg(a, b, p):
    return (min(a[0], b[0]) - 1e-9 <= p[0] <= max(a[0], b[0]) + 1e-9 and
            min(a[1], b[1]) - 1e-9 <= p[1] <= max(a[1], b[1]) + 1e-9)


def segs_intersect(a, b, c, d):
    """True when ab and cd meet anywhere except at a shared endpoint."""
    if ((abs(a[0] - c[0]) < 1e-9 and abs(a[1] - c[1]) < 1e-9) or
            (abs(a[0] - d[0]) < 1e-9 and abs(a[1] - d[1]) < 1e-9) or
            (abs(b[0] - c[0]) < 1e-9 and abs(b[1] - c[1]) < 1e-9) or
            (abs(b[0] - d[0]) < 1e-9 and abs(b[1] - d[1]) < 1e-9)):
        return False
    o1, o2 = _orient(a, b, c), _orient(a, b, d)
    o3, o4 = _orient(c, d, a), _orient(c, d, b)
    if ((o1 > EPS) != (o2 > EPS)) and ((o3 > EPS) != (o4 > EPS)):
        return True
    if abs(o1) <= EPS and _on_seg(a, b, c):
        return True
    if abs(o2) <= EPS and _on_seg(a, b, d):
        return True
    if abs(o3) <= EPS and _on_seg(c, d, a):
        return True
    if abs(o4) <= EPS and _on_seg(c, d, b):
        return True
    return False


def in_triangle(p, a, b, c):
    return (_orient(a, b, p) > EPS and _orient(b, c, p) > EPS and
            _orient(c, a, p) > EPS)


def earclip(poly):
    pts = list(poly)
    idx = list(range(len(pts)))
    tris = []
    guard = 0
    while len(idx) > 3 and guard < 8 * len(pts) + 32:
        guard += 1
        n = len(idx)
        clipped = False
        for k in range(n):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % n]
            a, b, c = pts[i0], pts[i1], pts[i2]
            if cross2(a, b, c) <= EPS:
                continue
            bad = False
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                q = pts[j]
                if ((abs(q[0] - a[0]) < 1e-9 and abs(q[1] - a[1]) < 1e-9) or
                        (abs(q[0] - b[0]) < 1e-9 and abs(q[1] - b[1]) < 1e-9) or
                        (abs(q[0] - c[0]) < 1e-9 and abs(q[1] - c[1]) < 1e-9)):
                    continue
                if in_triangle(q, a, b, c):
                    bad = True
                    break
            if bad:
                continue
            # the new diagonal a-c must stay inside the (slitted) polygon
            for e in range(n):
                j0, j1 = idx[e], idx[(e + 1) % n]
                if j0 in (i0, i1, i2) or j1 in (i0, i1, i2):
                    continue
                if segs_intersect(a, c, pts[j0], pts[j1]):
                    bad = True
                    break
            if bad:
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            clipped = True
            break
        if clipped:
            continue
        # drop a degenerate / collinear vertex, else clip the sharpest remaining one
        dropped = False
        for k in range(n):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % n]
            if abs(cross2(pts[i0], pts[i1], pts[i2])) <= EPS:
                idx.pop(k)
                dropped = True
                break
        if dropped:
            continue
        k = max(range(n), key=lambda q: cross2(
            pts[idx[q - 1]], pts[idx[q]], pts[idx[(q + 1) % n]]))
        if cross2(pts[idx[k - 1]], pts[idx[k]], pts[idx[(k + 1) % n]]) <= EPS:
            break
        tris.append((idx[k - 1], idx[k], idx[(k + 1) % n]))
        idx.pop(k)
    if len(idx) == 3 and abs(cross2(pts[idx[0]], pts[idx[1]], pts[idx[2]])) > EPS:
        tris.append(tuple(idx))
    return [(pts[i], pts[j], pts[k]) for i, j, k in tris]


def scanline_triangulate(outer, holes):
    """Vertical-slab triangulation of a polygon with holes (even-odd parity).

    Chosen over ear clipping only for buildings that have courtyards: the bridge
    slits an ear-clipper needs are fragile on the two-hole footprints, while the
    slab decomposition is exact and always watertight in area.
    """
    rings = [outer] + holes
    edges = []
    xs = set()
    for ring in rings:
        n = len(ring)
        for i in range(n):
            p, q = ring[i], ring[(i + 1) % n]
            xs.add(round(p[0], 7))
            if abs(q[0] - p[0]) > 1e-9:
                edges.append((p, q))
    xs = sorted(xs)
    tris = []
    for xa, xb in zip(xs, xs[1:]):
        if xb - xa < 1e-9:
            continue
        xm = (xa + xb) * 0.5
        active = [e for e in edges if min(e[0][0], e[1][0]) < xm < max(e[0][0], e[1][0])]
        if len(active) < 2:
            continue
        left, right = [], []
        for p, q in active:
            inv = 1.0 / (q[0] - p[0])
            left.append((p[1] + (xa - p[0]) * (q[1] - p[1]) * inv, p, q))
            right.append((p[1] + (xb - p[0]) * (q[1] - p[1]) * inv, p, q))
        left.sort(key=lambda r: r[0])
        right.sort(key=lambda r: r[0])
        for k in range(0, len(left) - 1, 2):
            za0, za1 = left[k][0], left[k + 1][0]
            zb0, zb1 = right[k][0], right[k + 1][0]
            if abs(za1 - za0) < 1e-9 and abs(zb1 - zb0) < 1e-9:
                continue
            A, B = (xa, za0), (xb, zb0)
            C, D = (xb, zb1), (xa, za1)
            tris.append((A, B, C))
            tris.append((A, C, D))
    return tris


def triangulate(outer, holes):
    """Outer ring CCW, holes CW -> list of (a,b,c) CCW triangles in (x,z)."""
    o = clean_ring(outer, True)
    if o is None:
        return []
    hs = []
    for h in holes:
        c = clean_ring(h, False)
        if c is not None:
            hs.append(c)
    if hs:
        tris = scanline_triangulate(o, hs)
        if tris:
            return [t for t in tris if abs(poly_area(list(t))) > 1e-7]
    return [t for t in earclip(o) if abs(poly_area(list(t))) > 1e-7]


# ------------------------------------------------------------------------- USD
def srgb_to_linear(c):
    c = min(1.0, max(0.0, c))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def linear_to_srgb8(c):
    c = min(1.0, max(0.0, float(c)))
    s = c * 12.92 if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055
    return int(round(min(1.0, max(0.0, s)) * 255.0))


def _tint_bucket(rgb):
    """Linear tint -> (luma, Cb, Cr) bucket on the sRGB bytes.

    Quantising R, G and B independently (the old 32-step grid) moves a pale
    tan wall to olive or mauve: each channel snaps to a different bucket edge.
    A luma/chroma grid keeps a neutral wall neutral and a brick wall on its hue:
    luma steps of SRGB_Q_Y, chroma steps of SRGB_Q_C sRGB units (49 buckets over
    the 5,845 Harlem records).
    """
    r, g, b = (linear_to_srgb8(v) for v in rgb)
    y = 0.299 * r + 0.587 * g + 0.114 * b
    return (int(round(y / SRGB_Q_Y)), int(round((b - y) / SRGB_Q_C)),
            int(round((r - y) / SRGB_Q_C)))


def quantise_tint(rgb):
    """Linear tint -> the material's shared tint (the bucket centre, linear)."""
    qy, qb, qr = _tint_bucket(rgb)
    y, cb, cr = qy * SRGB_Q_Y, qb * SRGB_Q_C, qr * SRGB_Q_C
    r = y + cr
    b = y + cb
    g = (y - 0.299 * r - 0.114 * b) / 0.587
    return tuple(srgb_to_linear(max(0.0, min(255.0, v)) / 255.0) for v in (r, g, b))


def quantise_tint_hex(rgb):
    qy, qb, qr = _tint_bucket(rgb)
    sg = lambda v: ("m" if v < 0 else "p") + str(abs(v))
    return f"y{qy}{sg(qb)}{sg(qr)}"


def nearest(ladder, v):
    return min(ladder, key=lambda x: abs(x - v))

# ------------------------------------------------------- client wall palette
# The client palettises every building record before it ever reaches the facade
# shader: assemble.js:643-716 `fac8Palette` (FAC8, on by default). It caps the
# in-family (brick hue 8-46 deg) saturation at 0.30 down to 0.08 as the wall
# lightens, sends every out-of-family hue to a cool grey (S <= 0.05), gives glass
# S <= 0.16 / L 0.55 and painted cladding S <= 0.22 / L 0.94. The shader then
# multiplies by (0.92 + 0.16 * cvar) (materials.js:1296) and ends the windowed
# branch with `pow(albedo, 1.22) * 0.88` (materials.js:3341). Reproducing that
# chain is the whole colour fix: the old writer used srgb_to_linear(record/255),
# which alone lifts HSV S from the palette's <= 0.30 to ~0.61, and then divided
# the texture by its own tiny channel means, amplifying blue by up to 60x.
STYLE_GLASS = (3, 11)
STYLE_CLAD = (14, 15)
FAC8_MEMB = {
    "walkup": (0.36, 0.58, 0.78, 0.92, 1.0),
    "office": (0.16, 0.38, 0.62, 0.74, 1.0),
    "heavy":  (0.14, 0.36, 0.66, 0.92, 1.0),
    "newbuild": (0.62, 0.78, 0.88, 0.94, 1.0),
    "frame":  (0.46, 0.64, 0.84, 0.94, 1.0),
}
FAC8_MEMB_ID = (1, 0, 3, 2, 4)      # silver, hash-mix, gravel, tar, pavers


def _clamp01(v):
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


def _rgb_hsl(rgb):
    r, g, b = (v / 255.0 for v in rgb)
    mx, mn = max(r, g, b), min(r, g, b)
    d = mx - mn
    h = 0.0
    if d > 1e-6:
        h = (((g - b) / d + (6.0 if g < b else 0.0)) if mx == r else
             ((b - r) / d + 2.0) if mx == g else ((r - g) / d + 4.0)) * 60.0
    l = (mx + mn) * 0.5
    s = d / (1.0 - abs(2.0 * l - 1.0)) if d > 1e-6 else 0.0
    return h, s, l


def _hsl_rgb(h, s, l):
    c = (1.0 - abs(2.0 * l - 1.0)) * s
    hp = h / 60.0
    x = c * (1.0 - abs((hp % 2.0) - 1.0))
    if hp < 1.0:
        rr, gg, bb = c, x, 0.0
    elif hp < 2.0:
        rr, gg, bb = x, c, 0.0
    elif hp < 3.0:
        rr, gg, bb = 0.0, c, x
    elif hp < 4.0:
        rr, gg, bb = 0.0, x, c
    elif hp < 5.0:
        rr, gg, bb = x, 0.0, c
    else:
        rr, gg, bb = c, 0.0, x
    m = l - c * 0.5
    return [max(0, min(255, int(round(v * 255.0)))) for v in (rr + m, gg + m, bb + m)]


def palette_rgb(rec):
    """client/src/world/assemble.js:643-716 fac8Palette, on the record bytes."""
    b = [int(rec["r"]), int(rec["g"]), int(rec["b"])]
    h, s, l = _rgb_hsl(b)
    style = int(rec["style"])
    if style in STYLE_GLASS:
        s = min(s, 0.16)
        l *= 0.55
        return _hsl_rgb(h, s, l)
    if style in STYLE_CLAD:
        s = min(s, 0.22)
        l *= 0.94
        if l > 0.52:
            l = 0.52 + (l - 0.52) * 0.60
        return _hsl_rgb(h, s, l)
    if not (8.0 <= h <= 46.0):
        s = min(s, 0.05)
        h = 214.0 if (h > 46.0 and h < 330.0) else 18.0
    else:
        s = min(s, 0.30 - 0.22 * _clamp01((l - 0.30) / 0.45))
    l *= 0.94
    if l > 0.52:
        l = 0.52 + (l - 0.52) * 0.60
    return _hsl_rgb(h, s, l)


def building_tint(rec):
    """Palette + the client's cvar brightness + the shader's value calibration.

    Returns the LINEAR albedo the client's windowed wall branch averages to:
    `pow(palette/255 * (0.92 + 0.16*cvar), 1.22) * 0.88` (materials.js:1296,
    3341). The facade texture is a neutral detail map around 0.65, so the
    material's scale = tint/0.65 reproduces this tone without amplifying any
    texture channel.
    """
    pal = palette_rgb(rec)
    cv = float(rec["colorVar"]) / 255.0
    k = 0.92 + 0.16 * cv
    return tuple((min(1.0, (c / 255.0) * k)) ** 1.22 * 0.88 for c in pal)


def wall_tint(rgb):
    """The wall albedo the USD facade materials use: building_tint, with a
    cool cast neutralised.

    fac8Palette sends every out-of-family hue to a COOL grey (h 214, S <= 0.05,
    assemble.js:643-716); the client's own lighting rig warms it back, but under
    the RTX dome (a physically blue sky) such a pale wall renders grey-blue. A
    tint whose blue (or green) exceeds its red is clamped to its red: a neutral
    grey of nearly the same value. Warm walls are untouched.
    """
    r, g, b = (float(v) for v in rgb)
    if b > r:
        b = r
        g = min(g, r)
    return (r, g, b)


def hsv_sat(rgb):
    mx, mn = max(rgb), min(rgb)
    return 0.0 if mx <= 1e-9 else (mx - mn) / mx


def fac8_year(rec):
    """assemble.js:725-758 fac8Year (style + floor-to-floor era estimate)."""
    fh = float(rec["floorH"]) or 3.1
    style = int(rec["style"])
    return {
        0: 1901, 5: 1888, 6: 1897, 1: 1912 if fh > 3.3 else 1928,
        4: 1931, 8: 1914, 9: 1890, 7: 1922, 12: 1957,
        2: 1968 if fh < 2.85 else 1954, 10: 1972, 13: 2015,
        14: 1905, 15: 2012, 11: 2006,
    }.get(style, 1966 if fh > 3.2 else 1984)


def hash01(*vals):
    """Deterministic 0..1 hash of float keys (like the client's hash12)."""
    h = 0
    for v in vals:
        h = (h * 1000003 + int(round(float(v) * 1000.0))) & 0xFFFFFFFF
    h = (h ^ (h >> 13)) * 1274126177 & 0xFFFFFFFF
    return ((h ^ (h >> 16)) & 0xFFFF) / 65535.0


def fac8_membrane(rec):
    """assemble.js:792-805 fac8Membrane -> shader membrane id (1 silver, 0 hash
    mix, 3 gravel, 2 tar, 4 pavers)."""
    style = int(rec["style"])
    cut = (FAC8_MEMB["newbuild"] if style == 13 else
           FAC8_MEMB["office"] if style in (3, 11, 8, 4) else
           FAC8_MEMB["heavy"] if style in (7, 6) else FAC8_MEMB["walkup"])
    mh = (float(rec["colorVar"]) / 255.0 * 31.7) % 1.0
    for i in range(5):
        if mh < cut[i]:
            return FAC8_MEMB_ID[i]
    return 1


def roof_membrane(rec):
    """The roof surface the client's shader would draw, as usd_tex keys.

    roofKind bits 3-4 are the compiler's membrane field (assemble.js:2346), but
    the default FAC8 path re-rolls the membrane from colorVar (fac8Membrane),
    and bit 7 (128) is a real green roof, override. Id 0 ("hash mix") reaches
    the shader's own kindR lottery (materials.js:1358-1500): 0.34 silver,
    0.28 tar, 0.23 gravel, 0.15 grey EPDM.
    """
    rk = int(rec["roofKind"])
    if rk & 128:
        return "sedum"
    fm = fac8_membrane(rec)
    if fm == 0:
        k = hash01(float(rec["colorVar"]) / 255.0 * 253.0, 7.31)
        return "silver" if k < 0.34 else "tar" if k < 0.62 else "gravel" if k < 0.85 else "epdm"
    return {1: "silver", 2: "tar", 3: "gravel", 4: "pavers"}[fm]


def has_water_tank(rec):
    """ROOF real-data bit OR the client's pre-war mid-rise plumbing rule
    (assemble.js:2717-2726)."""
    rk = int(rec["roofKind"])
    if (rk >> 5) & 1:
        return True
    y = fac8_year(rec)
    return (y < 1961 and 17.0 < float(rec["height"]) < 60.0 and
            float(rec["area"]) > 170.0 and
            hash01(float(rec["colorVar"]) / 255.0 * 61.7) < 0.42)


def parapet_height(rec):
    """assemble.js:1352-1365 fac8Parapet height (tall walk-ups 0.95-1.67 m,
    everyone else 0.62-1.14 m, a big-box screen 1.15-1.75 m)."""
    style = int(rec["style"])
    tall = (float(rec["height"]) > 11.0 and
            style in (0, 1, 5, 6, 4))
    pv = (float(rec["colorVar"]) / 255.0 * 7.7) % 1.0
    if style == 13:
        return 1.15 + pv * 0.60
    return ((0.95 if tall else 0.62) + pv * (0.72 if tall else 0.52))


def parapet_thickness(rec):
    return 0.26 + ((float(rec["colorVar"]) / 255.0) * 3.1 % 1.0) * 0.16


def ring_obb(ring):
    """Minimum-area edge-aligned rectangle (the client's ringOBB). Returns
    (w, h, ang, cx, cz) with w >= h."""
    best = None
    n = len(ring)
    for i in range(n):
        x1, z1 = ring[i]
        x2, z2 = ring[(i + 1) % n]
        ang = math.atan2(z2 - z1, x2 - x1)
        c, s = math.cos(-ang), math.sin(-ang)
        minx = minz = 1e18
        maxx = maxz = -1e18
        for px, pz in ring:
            rx = px * c - pz * s
            rz = px * s + pz * c
            minx, maxx = min(minx, rx), max(maxx, rx)
            minz, maxz = min(minz, rz), max(maxz, rz)
        area = (maxx - minx) * (maxz - minz)
        if best is None or area < best[0]:
            best = (area, ang, minx, maxx, minz, maxz)
    _, ang, minx, maxx, minz, maxz = best
    c, s = math.cos(ang), math.sin(ang)
    cxr, czr = (minx + maxx) * 0.5, (minz + maxz) * 0.5
    w, h = maxx - minx, maxz - minz
    if h > w:
        w, h = h, w
        ang += math.pi / 2.0
    return w, h, ang, cxr * c - czr * s, cxr * s + czr * c


def ring_centroid(ring):
    a = 0.0
    cx = cz = 0.0
    n = len(ring)
    for i in range(n):
        x1, z1 = ring[i]
        x2, z2 = ring[(i + 1) % n]
        cr = x1 * z2 - x2 * z1
        a += cr
        cx += (x1 + x2) * cr
        cz += (z1 + z2) * cr
    if abs(a) < 1e-9:
        return (sum(p[0] for p in ring) / n, sum(p[1] for p in ring) / n)
    return (cx / (3.0 * a), cz / (3.0 * a))


def ring_offset(ring, d):
    """Offset a CCW ring outward by d metres (average of the adjacent edge
    normals; used for the coping's 45 mm overhang)."""
    n = len(ring)
    out = []
    for i in range(n):
        x0, z0 = ring[i - 1]
        x1, z1 = ring[i]
        x2, z2 = ring[(i + 1) % n]
        nx1, nz1 = z1 - z0, -(x1 - x0)
        nx2, nz2 = z2 - z1, -(x2 - x1)
        l1 = math.hypot(nx1, nz1) or 1.0
        l2 = math.hypot(nx2, nz2) or 1.0
        nx = nx1 / l1 + nx2 / l2
        nz = nz1 / l1 + nz2 / l2
        ln = math.hypot(nx, nz) or 1.0
        out.append((x1 + nx / ln * d, z1 + nz / ln * d))
    return out


def point_in_ring(x, z, ring):
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, zi = ring[i]
        xj, zj = ring[j]
        if (zi > z) != (zj > z) and x < ((xj - xi) * (z - zi) / (zj - zi) + xi):
            inside = not inside
        j = i
    return inside


def edge_clearance(x, z, ring):
    best = 1e18
    n = len(ring)
    for i in range(n):
        x1, z1 = ring[i]
        x2, z2 = ring[(i + 1) % n]
        dx, dz = x2 - x1, z2 - z1
        l2 = dx * dx + dz * dz
        t = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, ((x - x1) * dx + (z - z1) * dz) / l2))
        best = min(best, math.hypot(x - (x1 + t * dx), z - (z1 + t * dz)))
    return best


def inside_margin(x, z, ring, margin):
    return point_in_ring(x, z, ring) and edge_clearance(x, z, ring) >= margin


def _mulberry(seed):
    a = [int(seed) & 0xFFFFFFFF or 1]

    def rnd():
        a[0] = (a[0] + 0x6D2B79F5) & 0xFFFFFFFF
        t = (a[0] ^ (a[0] >> 15)) * (1 | a[0]) & 0xFFFFFFFF
        t = (t + ((t ^ (t >> 7)) * (61 | t) & 0xFFFFFFFF)) ^ t
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296.0
    return rnd


def material(stage, path, rgb, roughness=0.75):
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    sh.CreateIdAttr("UsdPreviewSurface")
    sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*rgb))
    sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(roughness))
    sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
    sh.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(0)
    mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
    return mat


def add_mesh(stage, path, points, counts, indices, normals, colors, mat, extent=None,
             st=None, st_interp=UsdGeom.Tokens.faceVarying):
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr(Vt.Vec3fArray(points))
    mesh.CreateFaceVertexCountsAttr(Vt.IntArray(counts))
    mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(indices))
    if normals:
        mesh.CreateNormalsAttr(Vt.Vec3fArray(normals))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)
    if colors:
        pv = UsdGeom.PrimvarsAPI(mesh.GetPrim()).CreatePrimvar(
            "displayColor", Sdf.ValueTypeNames.Color3fArray, UsdGeom.Tokens.vertex)
        pv.Set(Vt.Vec3fArray(colors))
    if st is not None:
        pv = UsdGeom.PrimvarsAPI(mesh.GetPrim()).CreatePrimvar(
            "st", Sdf.ValueTypeNames.TexCoord2fArray, st_interp)
        pv.Set(Vt.Vec2fArray([Gf.Vec2f(float(u), float(v)) for u, v in st]))
    if extent is not None:
        mesh.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(*extent[0]), Gf.Vec3f(*extent[1])]))
    mesh.CreateSubdivisionSchemeAttr().Set(UsdGeom.Tokens.none)
    if mat is not None:
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)
    return mesh

def add_terrain_mesh(stage, path, grid, res, mat, uv=None):
    """Mesh the `terrain` height grid (index j*(res+1)+i, i along +x, j along +z).

    `uv` is (tile_metres, origin_x, origin_z): planar world-metre mapping
    (u = (x+ox)/tile, v = -(z+oz)/tile) at vertex interpolation. The negated v
    keeps (dP/du x dP/dv) along +Y -- the surface normal -- so a normal map's
    tangent frame is not mirrored.

    Returns (triangle count, point count); (0, 0) if the grid is not (res+1)^2.
    No normals are authored: consumers derive geometric normals.
    """
    n = int(res) + 1
    if res < 1 or grid.size != n * n:
        return 0, 0
    g = np.asarray(grid, dtype=np.float64).reshape(n, n)
    xs = np.linspace(0.0, TILE_SIZE, n)
    pts = [Gf.Vec3f(float(xs[i]), float(g[j, i]), float(xs[j]))
           for j in range(n) for i in range(n)]
    counts, indices = [], []
    for j in range(res):
        for i in range(res):
            a = j * n + i
            b = a + 1
            c = a + n + 1
            d = a + n
            indices += [a, d, c, a, c, b]   # +Y up in the x-east / z-south frame
            counts += [3, 3]
    lo = (0.0, float(g.min()), 0.0)
    hi = (TILE_SIZE, float(g.max()), TILE_SIZE)
    st = None
    if uv is not None:
        tm, ox, oz = uv
        st = [((float(xs[i]) + ox) / tm, -(float(xs[j]) + oz) / tm)
              for j in range(n) for i in range(n)]
    add_mesh(stage, path, pts, counts, indices, None, None, mat, (lo, hi),
             st=st, st_interp=UsdGeom.Tokens.vertex)
    return res * res * 2, len(pts)

def add_soup_mesh(stage, path, arr, mat, uv=None, upright_uv=False, grid=False):
    """Flat 9-float triangle soup -> welded Mesh; returns (triangles, points).

    The emitters store every triangle +Y up in the x-east / z-south frame, so the
    stored winding is kept. No normals are authored (geometric normals suffice).
    `uv` is (tile_metres, origin_x, origin_z): planar world-metre UVs, authored
    faceVarying since the weld shares points between triangles. `upright_uv`
    switches a near-vertical triangle (|ny| < 0.5, e.g. a kerb face) to an
    (along-face, height) projection, the client's kerb treatment
    (materials.js:6344-6350), so its texels are not smeared into stripes.
    `grid` rotates the planar map onto the Manhattan street grid (u along
    MG_A, v along -MG_B, materials.js:3666; still +Y-handed), so the sidewalk
    flags and joints run with the streets as the client's gG frame does.
    """
    n = int(arr.size) // 9
    if n <= 0:
        return 0, 0
    tri = np.asarray(arr[:n * 9], dtype=np.float64).reshape(n, 3, 3)
    pts, pidx, indices = [], {}, []
    for t in tri:
        for x, y, z in t:
            k = (round(float(x), 4), round(float(y), 4), round(float(z), 4))
            i = pidx.get(k)
            if i is None:
                i = len(pts)
                pidx[k] = i
                pts.append(Gf.Vec3f(*k))
            indices.append(i)
    flat = tri.reshape(-1, 3)
    lo, hi = flat.min(axis=0), flat.max(axis=0)
    st = None
    if uv is not None:
        tm, ox, oz = uv
        st = []
        for t in tri:
            tn = np.cross(t[1] - t[0], t[2] - t[0])
            ln = float(np.linalg.norm(tn))
            up = abs(float(tn[1])) / ln if ln > 1e-12 else 1.0
            if upright_uv and up < 0.5:
                ax, off = (0, ox) if abs(float(tn[2])) >= abs(float(tn[0])) else (2, oz)
                for p in t:
                    st.append(((float(p[ax]) + off) / tm, float(p[1]) / tm))
            elif grid:
                (ax_, az_), (bx_, bz_) = usd_tex.MG_A, usd_tex.MG_B
                for p in t:
                    wx, wz = float(p[0]) + ox, float(p[2]) + oz
                    st.append(((wx * ax_ + wz * az_) / tm, -(wx * bx_ + wz * bz_) / tm))
            else:
                for p in t:
                    st.append(((float(p[0]) + ox) / tm, -(float(p[2]) + oz) / tm))
    add_mesh(stage, path, pts, [3] * n, indices, None, None, mat,
             ((float(lo[0]), float(lo[1]), float(lo[2])),
              (float(hi[0]), float(hi[1]), float(hi[2]))), st=st)
    return n, len(pts)


class Builder:
    def __init__(self, stage, root=TILE_ROOT, tex_prefix="../textures", key=""):
        self.stage = stage
        self.root = root
        self.tex_prefix = tex_prefix
        # per-building variation seed: (tile, building id) -> variant / phase
        self.tile_seed = zlib.crc32(key.encode()) % 100003
        self.mats = {}        # flat colour key -> Material
        self.pmats = {}       # material prim path -> Material
        self.roof_acc = {}    # membrane key -> merged roof geometry of the tile
        self.variant_counts = {}   # (family, variant) -> buildings
        self.no_attr = 0      # buildings with neither a wall nor a storefront mesh
        self.tris = 0
        self.tris_buildings = 0
        self.tris_roads = 0
        self.buildings = 0
        self.roads = 0
        self.furn = 0
        self.roof_mats = {}        # membrane key -> Material
        self.roof_counts = {}      # membrane / pitched key -> building count
        self.roof_items = {}       # prototype key -> [(x, y, z, yaw, scale)]
        self.roof_item_counts = {}
        self.cornices = 0
        self.uv_sample = None
        self.uv_meshes = 0
        self.meshes = 0
        self.origin = (0.0, 0.0)
        self.meta = {}             # building index -> its metadata row (building_meta_rows), written as valdrada:* attributes

    def colored_material(self, rgb):
        key = tuple(round(v * 24.0) / 24.0 for v in rgb)
        if key not in self.mats:
            path = self.root + "/Looks/C_" + "_".join(f"{int(round(v * 255)):02x}" for v in key)
            self.mats[key] = material(self.stage, path, key)
        return self.mats[key]

    # ---- textured materials, one per (atlas set, tint bucket) -----------------
    def wall_material(self, family, win_b, floor_b, tint, variant, gfam=None):
        """Facade material: zone atlas variant x the building's quantised tint;
        a curtain wall instead takes its reflectivity family (no tint)."""
        if gfam is not None:
            name = f"W_glass_{int(round(win_b * 10.0))}_{int(round(floor_b * 10.0))}_{gfam[0]}"
        else:
            tint = wall_tint(tint)
            name = (f"W_{family}_{int(round(win_b * 10.0))}_{int(round(floor_b * 10.0))}"
                    f"_v{variant}_{quantise_tint_hex(tint)}")
        path = f"{self.root}/Looks/{name}"
        mat = self.pmats.get(path)
        if mat is None:
            tex = usd_tex.facade_texture(family, win_b, floor_b, variant)
            mat = usd_tex.facade_material(self.stage, path, quantise_tint(tint), tex,
                                          self.tex_prefix, glass=gfam)
            self.pmats[path] = mat
        return mat

    def store_material(self, family, win_b, store_b, tint, variant):
        tint = wall_tint(tint)
        name = (f"S_{family}_{int(round(win_b * 10.0))}_{int(round(store_b * 10.0))}"
                f"_v{variant}_{quantise_tint_hex(tint)}")
        path = f"{self.root}/Looks/{name}"
        mat = self.pmats.get(path)
        if mat is None:
            tex = usd_tex.storefront_texture(family, win_b, store_b, variant)
            mat = usd_tex.facade_material(self.stage, path, quantise_tint(tint), tex,
                                          self.tex_prefix)
            self.pmats[path] = mat
        return mat

    def _add_roof(self, key, pts, counts, indices, normals, st, idx=-1):
        """Append one building's roof to the tile's merged mesh for its membrane
        (one roof mesh per membrane per tile instead of one per building: the
        prim budget goes to the facade materials' normal/roughness nodes). `bid`
        records the building index of every face (written as the uniform primvar
        primvars:valdrada:buildingId), so a roof hit resolves to /Tile/Buildings/B<idx>."""
        acc = self.roof_acc.setdefault(key, dict(pts=[], counts=[], idx=[], nrm=[], st=[], bid=[]))
        off = len(acc["pts"])
        acc["pts"].extend(pts)
        acc["counts"].extend(counts)
        acc["idx"].extend(i + off for i in indices)
        acc["nrm"].extend(normals)
        acc["st"].extend(st)
        acc["bid"].extend([int(idx)] * len(counts))

    def flush_roofs(self):
        for key in sorted(self.roof_acc):
            acc = self.roof_acc[key]
            p = np.array([[v[0], v[1], v[2]] for v in acc["pts"]], dtype=np.float64)
            lo, hi = p.min(axis=0), p.max(axis=0)
            mesh = add_mesh(self.stage, f"{self.root}/Buildings/Roof_{key}", acc["pts"], acc["counts"],
                            acc["idx"], acc["nrm"], None, self.roof_material(key),
                            (tuple(float(v) for v in lo), tuple(float(v) for v in hi)), st=acc["st"])
            UsdGeom.PrimvarsAPI(mesh.GetPrim()).CreatePrimvar(
                "valdrada:buildingId", Sdf.ValueTypeNames.IntArray, UsdGeom.Tokens.uniform).Set(Vt.IntArray(acc["bid"]))
            self.meshes += 1
            self.uv_meshes += 1
        self.roof_acc = {}

    def _planar_uv(self, x, z, tile):
        ox, oz = self.origin
        return ((x + ox) / tile, -(z + oz) / tile)

    def roof_material(self, key):
        """One shared roof membrane material per tile (client albedo values)."""
        mat = self.roof_mats.get(key)
        if mat is None:
            mat = usd_tex.roof_material(self.stage, f"{self.root}/Looks/R_{key}",
                                        self.tex_prefix, key)
            self.roof_mats[key] = mat
        return mat

    # ------------------------------------------------------------ roof clutter
    def _roof_item(self, key, x, z, y, yaw, scale):
        self.roof_items.setdefault(key, []).append((x, y, z, yaw, scale))

    def _place_items(self, key, ring, top, count, margin, seed, occ,
                     max_tries=60, foot=0.8, scale=1.0):
        """Rejection-sample `count` positions inside `ring` with an edge margin.

        Deterministic from `seed`; `occ` is this building's occupancy list of
        (x, z, radius) so the classes do not interpenetrate, and `foot` is the
        item's own footprint radius. Returns the number placed.
        """
        if count <= 0 or len(ring) < 3:
            return 0
        rng = _mulberry(seed)
        xs = [p[0] for p in ring]
        zs = [p[1] for p in ring]
        minx, maxx = min(xs) + margin, max(xs) - margin
        minz, maxz = min(zs) + margin, max(zs) - margin
        if minx >= maxx or minz >= maxz:
            return 0
        placed = 0
        for _ in range(max_tries):
            if placed >= count:
                break
            x = minx + (maxx - minx) * rng()
            z = minz + (maxz - minz) * rng()
            yaw = rng() * math.pi * 2.0
            if not inside_margin(x, z, ring, margin):
                continue
            bad = False
            for (ox, oz, orad) in occ:
                if (ox - x) ** 2 + (oz - z) ** 2 < (orad + foot) ** 2:
                    bad = True
                    break
            if bad:
                continue
            self._roof_item(key, x, z, top + 0.004, yaw, scale)
            occ.append((x, z, foot))
            placed += 1
        return placed

    def emit_clutter(self):
        """One PointInstancer per rooftop prototype class (shared prototypes)."""
        if not self.roof_items:
            return
        UsdGeom.Scope.Define(self.stage, self.root + "/_Prototypes")
        proto = {
            "Tank": self._proto_tank,
            "Bulkhead": self._proto_bulkhead,
            "AC": self._proto_box("AC", (1.40, 0.90, 1.10), (0.170, 0.172, 0.168), 0.55),
            "Vent": self._proto_cyl("Vent", 0.13, 0.90, (0.055, 0.055, 0.058)),
            "Skylight": self._proto_box("Skylight", (1.20, 0.34, 0.92), (0.045, 0.050, 0.060), 0.0),
            "Chimney": self._proto_cyl("Chimney", 0.36, 1.40, (0.115, 0.060, 0.035)),
            "Solar": self._proto_solar,
        }
        for key in sorted(self.roof_items):
            rows = self.roof_items[key]
            ppath = self._proto(key, proto)
            inst = UsdGeom.PointInstancer.Define(
                self.stage, f"{self.root}/RoofClutter/I_{key}")
            inst.CreatePositionsAttr(Vt.Vec3fArray(
                [Gf.Vec3f(float(x), float(y), float(z)) for x, y, z, _yaw, _s in rows]))
            quats = []
            for _x, _y, _z, yaw, _s in rows:
                a = yaw * 0.5
                quats.append(Gf.Quath(math.cos(a), 0.0, math.sin(a), 0.0))
            inst.CreateOrientationsAttr(Vt.QuathArray(quats))
            inst.CreateScalesAttr(Vt.Vec3fArray(
                [Gf.Vec3f(float(s), float(s), float(s)) for _x, _y, _z, _yaw, s in rows]))
            inst.CreateProtoIndicesAttr(Vt.IntArray([0] * len(rows)))
            inst.GetPrototypesRel().AddTarget(ppath)
            cp = inst.GetPrim()
            cp.CreateAttribute("clutterClass", Sdf.ValueTypeNames.String).Set(key)
            cp.CreateAttribute("instanceCount", Sdf.ValueTypeNames.Int).Set(len(rows))
            self.roof_item_counts[key] = len(rows)

    def _proto(self, key, makers):
        ppath = f"{self.root}/_Prototypes/P_{key}"
        if self.stage.GetPrimAtPath(ppath).IsValid():
            return ppath
        spec = self.stage.GetEditTarget().GetLayer().GetPrimAtPath(ppath)
        if spec is None:
            self.stage.DefinePrim(ppath)
            spec = self.stage.GetEditTarget().GetLayer().GetPrimAtPath(ppath)
        spec.specifier = Sdf.SpecifierDef   # RTX does not draw instances of an abstract (class) prototype (spike S2)
        makers[key](ppath)
        return ppath

    def _geo_material(self, path, rgb, rough=0.8):
        UsdShade.MaterialBindingAPI.Apply(
            self.stage.GetPrimAtPath(path)).Bind(self.colored_material(rgb))

    def _proto_box(self, name, size, rgb, rough):
        def make(ppath):
            g = UsdGeom.Cube.Define(self.stage, ppath + "/Geo")
            g.CreateSizeAttr().Set(1.0)
            xf = UsdGeom.Xformable(g)
            xf.AddTranslateOp().Set(Gf.Vec3d(0.0, size[1] * 0.5, 0.0))
            xf.AddScaleOp().Set(Gf.Vec3f(*size))
            UsdShade.MaterialBindingAPI.Apply(g.GetPrim()).Bind(self.colored_material(rgb))
        return make

    def _proto_cyl(self, name, radius, height, rgb, y0=0.0):
        def make(ppath):
            g = UsdGeom.Cylinder.Define(self.stage, ppath + "/Geo")
            g.CreateRadiusAttr().Set(radius)
            g.CreateHeightAttr().Set(height)
            g.CreateAxisAttr().Set(UsdGeom.Tokens.y)
            UsdGeom.Xformable(g).AddTranslateOp().Set(Gf.Vec3d(0.0, y0 + height * 0.5, 0.0))
            UsdShade.MaterialBindingAPI.Apply(g.GetPrim()).Bind(self.colored_material(rgb))
        return make

    def _proto_tank(self, ppath):
        """Wooden water tank on X-braced steel dunnage: 4 legs, staved body,
        conical cap (client's furnitureKit `waterTower` proportions)."""
        leg = UsdGeom.Cylinder.Define(self.stage, ppath + "/Legs")
        leg.CreateRadiusAttr().Set(0.085)
        leg.CreateHeightAttr().Set(2.40)
        leg.CreateAxisAttr().Set(UsdGeom.Tokens.y)
        UsdGeom.Xformable(leg).AddTranslateOp().Set(Gf.Vec3d(0.0, 1.20, 0.0))
        UsdShade.MaterialBindingAPI.Apply(leg.GetPrim()).Bind(
            self.colored_material((0.035, 0.035, 0.037)))
        # the four legs are one prototype prim: a thin cross-braced box reads as
        # the dunnage at any city distance and costs one prim, not four
        brace = UsdGeom.Cube.Define(self.stage, ppath + "/Brace")
        brace.CreateSizeAttr().Set(1.0)
        xf = UsdGeom.Xformable(brace)
        xf.AddTranslateOp().Set(Gf.Vec3d(0.0, 1.20, 0.0))
        xf.AddScaleOp().Set(Gf.Vec3f(2.30, 0.10, 2.30))
        UsdShade.MaterialBindingAPI.Apply(brace.GetPrim()).Bind(
            self.colored_material((0.035, 0.035, 0.037)))
        body = UsdGeom.Cylinder.Define(self.stage, ppath + "/Body")
        body.CreateRadiusAttr().Set(1.28)
        body.CreateHeightAttr().Set(3.00)
        body.CreateAxisAttr().Set(UsdGeom.Tokens.y)
        UsdGeom.Xformable(body).AddTranslateOp().Set(Gf.Vec3d(0.0, 3.90, 0.0))
        UsdShade.MaterialBindingAPI.Apply(body.GetPrim()).Bind(
            self.colored_material((0.090, 0.047, 0.024)))
        cap = UsdGeom.Cone.Define(self.stage, ppath + "/Cap")
        cap.CreateRadiusAttr().Set(1.42)
        cap.CreateHeightAttr().Set(1.10)
        cap.CreateAxisAttr().Set(UsdGeom.Tokens.y)
        UsdGeom.Xformable(cap).AddTranslateOp().Set(Gf.Vec3d(0.0, 5.95, 0.0))
        UsdShade.MaterialBindingAPI.Apply(cap.GetPrim()).Bind(
            self.colored_material((0.060, 0.045, 0.033)))

    def _proto_bulkhead(self, ppath):
        g = UsdGeom.Cube.Define(self.stage, ppath + "/Geo")
        g.CreateSizeAttr().Set(1.0)
        xf = UsdGeom.Xformable(g)
        xf.AddTranslateOp().Set(Gf.Vec3d(0.0, 1.20, 0.0))
        xf.AddScaleOp().Set(Gf.Vec3f(2.60, 2.40, 2.20))
        UsdShade.MaterialBindingAPI.Apply(g.GetPrim()).Bind(
            self.colored_material((0.230, 0.220, 0.200)))
        cap = UsdGeom.Cube.Define(self.stage, ppath + "/Cap")
        cap.CreateSizeAttr().Set(1.0)
        xf = UsdGeom.Xformable(cap)
        xf.AddTranslateOp().Set(Gf.Vec3d(0.0, 2.46, 0.0))
        xf.AddScaleOp().Set(Gf.Vec3f(2.78, 0.12, 2.38))
        UsdShade.MaterialBindingAPI.Apply(cap.GetPrim()).Bind(
            self.colored_material((0.075, 0.073, 0.070)))

    def _proto_solar(self, ppath):
        g = UsdGeom.Cube.Define(self.stage, ppath + "/Geo")
        g.CreateSizeAttr().Set(1.0)
        xf = UsdGeom.Xformable(g)
        xf.AddTranslateOp().Set(Gf.Vec3d(0.0, 0.55, 0.0))
        xf.AddRotateXOp().Set(-22.0)
        xf.AddScaleOp().Set(Gf.Vec3f(3.20, 0.07, 1.70))
        UsdShade.MaterialBindingAPI.Apply(g.GetPrim()).Bind(
            self.colored_material((0.020, 0.026, 0.045)))

    def building(self, idx, rec, outer, holes, tint):
        tris = triangulate(outer, holes)
        if not tris:
            return
        mesh_path = f"{self.root}/Buildings/B{idx:04d}"
        base = float(rec["baseY"])
        height = max(0.1, float(rec["height"]))
        top = base + height
        floor_h = max(0.6, float(rec["floorH"]))
        win_w = max(0.6, float(rec["winW"]))
        # client/src/world/assemble.js:1893 -- a storefront needs BF.STOREFRONT
        # (bit 8) AND a storey height; 1413 of the 1422 storeH>1 buildings in the
        # 5x5 km set carry the flag
        store_h = float(rec["storeH"]) if (int(rec["flags"]) & 8) else 0.0
        store_h = store_h if store_h > 1.0 else 0.0
        family, _wall_tile = usd_tex.wall_family(int(rec["style"]))
        win_b = nearest(WF_LADDER, win_w)
        floor_b = nearest(usd_tex.FLOOR_TEX_LADDER, floor_h)
        store_b = nearest(SF_LADDER, store_h) if store_h > 0.0 else 0.0
        roof_tile = usd_tex.ROOF["tile"]
        area = float(rec["area"])
        rk = int(rec["roofKind"])
        shape = rk & 7
        cv = float(rec["colorVar"]) / 255.0
        ring_c = clean_ring(outer, True)
        # per-building variation, seeded by (tile, building id): the facade
        # variant (weighted like the client's per-building sash scheme), the
        # building's phase inside the window atlas (a bay offset and a mid-floor
        # offset, so neighbours on one texture never show the same windows), the
        # storefront colour variant and shop phase. A curtain wall picks the
        # client's reflectivity family from colorVar (materials.js:1308).
        ts = self.tile_seed
        variant = usd_tex.pick_variant(hash01(ts, idx, 1.0))
        flay = usd_tex.facade_layout(win_b, floor_b)
        slay = usd_tex.store_layout(win_b, store_b or 3.0)
        phase_u = int(hash01(ts, idx, 2.0) * flay["K"]) % flay["K"]
        phase_v = int(hash01(ts, idx, 3.0) * usd_tex.ZONE_M) % usd_tex.ZONE_M
        s_variant = int(hash01(ts, idx, 4.0) * usd_tex.STORE_VARIANTS) % usd_tex.STORE_VARIANTS
        s_phase = int(hash01(ts, idx, 5.0) * usd_tex.STORE_K) % usd_tex.STORE_K
        gfam = usd_tex.glass_family(hash01(math.floor(cv * 233.0), 31.7)) \
            if family == "glass" else None
        vkey = (family, gfam[0] if gfam else f"v{variant}")
        self.variant_counts[vkey] = self.variant_counts.get(vkey, 0) + 1

        # ------------------------------------------------ roof system decision
        # Flat roofs take the client's membrane (roof_membrane). roofKind shape
        # 1/2/3 is the compiler's pitched roof (church / campus copper / slate
        # hip, assemble.js:2515-2600) and is gated on a footprint that fills its
        # OBB. The mansard is the one non-flat pre-war mid-block roof the client
        # draws (assemble.js:2536-2562): styles 1/4/5/8, 14-46 m, shape 0.
        pitched = None
        obb = ring_obb(ring_c) if ring_c and len(ring_c) >= 3 else None
        rectness = 0.0
        if obb:
            ow, oh = max(obb[0], 1e-6), max(obb[1], 1e-6)
            rectness = (poly_area([tuple(p) for p in ring_c]) / (ow * oh)) if not holes \
                else area / (ow * oh)
        if ring_c and not holes and shape in (1, 2, 3) and rectness > 0.78:
            pitched = dict(key="copper" if shape == 2 else "slate",
                           riseK=0.5 if shape == 3 else 0.3, obb=obb)
        mansard = None
        if not pitched and not holes and shape == 0 and int(rec["style"]) in (1, 4, 5, 8) \
                and 14.0 < height < 46.0 and rectness > 0.62:
            rate = 0.10 if int(rec["style"]) == 5 else 0.19
            # convex rings only: the 0.8 centroid inset of a notched footprint
            # crosses the notch and turns that slope face inside out
            def turn(a, b, c):           # sine of the turn at b (CCW positive)
                la = math.hypot(b[0] - a[0], b[1] - a[1])
                lb = math.hypot(c[0] - b[0], c[1] - b[1])
                return cross2(a, b, c) / max(la * lb, 1e-9)
            convex = all(turn(ring_c[i - 2], ring_c[i - 1], ring_c[i]) >= -0.08
                         for i in range(len(ring_c)))
            if convex and hash01(cv * 13.7) < rate:
                mansard = dict(key="slate", depth=2.3,
                               inner=None)
        if mansard:
            cx0, cz0 = ring_centroid(ring_c)
            mansard["inner"] = [(cx0 + (p[0] - cx0) * 0.8, cz0 + (p[1] - cz0) * 0.8)
                                for p in ring_c]
        parapet = (not pitched and not mansard and height > 3.2 and area > 26.0)
        ph = parapet_height(rec) if parapet else 0.0
        mn_d = mansard["depth"] if mansard else 0.0
        wall_top = top - mn_d if mansard else (top + ph if parapet else top)
        membrane = roof_membrane(rec)
        mat_key = ("copper" if pitched and pitched["key"] == "copper" else
                   "slate" if pitched or mansard else membrane)
        stat_key = ("hip_" + mat_key if pitched else
                    "mansard_slate" if mansard else membrane)
        self.roof_counts[stat_key] = self.roof_counts.get(stat_key, 0) + 1

        # ------------------------------------------------ roof + base slab (planar)
        rpts, rpidx = [], {}

        def PR(x, y, z):
            k = (round(x, 4), round(y, 4), round(z, 4))
            j = rpidx.get(k)
            if j is None:
                j = len(rpts)
                rpidx[k] = j
                rpts.append(Gf.Vec3f(x, y, z))
            return j

        rcounts, rindex, rnorm, rst = [], [], [], []
        nt = 0

        def roof_tri(pts, normal):
            """One triangle, pts = [(x, z), ...] wound for `normal` (see callers)."""
            nonlocal nt
            ids = [PR(p[0], p[1], p[2]) for p in
                   [(q[0], q[2], q[1]) for q in pts]]
            rcounts.append(3)
            rindex.extend(ids)
            rnorm.extend([Gf.Vec3f(*normal)] * 3)
            for q in pts:
                rst.append(self._planar_uv(q[0], q[1], roof_tile))
            nt += 1

        def roof_quad(pts, normal):
            nonlocal nt
            ids = [PR(p[0], p[1], p[2]) for p in pts]
            rcounts.extend([3, 3])
            rindex.extend([ids[0], ids[1], ids[2], ids[0], ids[2], ids[3]])
            rnorm.extend([Gf.Vec3f(*normal)] * 6)
            for p in (pts[0], pts[1], pts[2], pts[0], pts[2], pts[3]):
                rst.append(self._planar_uv(p[0], p[2], roof_tile))
            nt += 2

        # flat deck (or the mansard's inset crown)
        deck_tris = tris
        if mansard:
            deck_tris = triangulate(mansard["inner"], [])
            if not deck_tris:
                deck_tris = tris
        for a, b, c in deck_tris:
            # CCW in (x,z) has a -Y normal, so a,c,b is the up-facing deck
            roof_tri([(a[0], a[1], top), (c[0], c[1], top), (b[0], b[1], top)],
                     (0.0, 1.0, 0.0))
        # base slab
        for a, b, c in tris:
            roof_tri([(a[0], a[1], base), (b[0], b[1], base), (c[0], c[1], base)],
                     (0.0, -1.0, 0.0))

        roof_hi = top
        if mansard:
            inner = mansard["inner"]
            y_lo = top - mn_d
            for i in range(len(ring_c)):
                j = (i + 1) % len(ring_c)
                x1, z1 = ring_c[i]
                x2, z2 = ring_c[j]
                ix1, iz1 = inner[i]
                ix2, iz2 = inner[j]
                ex, ez = x2 - x1, z2 - z1
                el = math.hypot(ex, ez) or 1.0
                nx, nz = ez / el, -ex / el
                roof_quad([(x1, y_lo, z1), (ix1, top, iz1), (ix2, top, iz2), (x2, y_lo, z2)],
                          (nx * 0.72, 0.70, nz * 0.72))
            roof_hi = top
        if pitched:
            ow, ohd, ang, hcx, hcz = pitched["obb"]
            w, d = ow * 0.9, ohd * 0.9
            hw, hd = w * 0.5, d * 0.5
            ca, sa = math.cos(ang), math.sin(ang)
            rise = min(9.0 if pitched["riseK"] > 0.35 else 6.0,
                       max(1.8, min(w, d) * pitched["riseK"]))
            ridge_half = max(0.1, hw - hd)
            ridge_y = top + rise
            def rot(lx, lz):
                return (hcx + lx * ca - lz * sa, hcz + lx * sa + lz * ca)
            A1, A2 = rot(-hw, -hd), rot(hw, -hd)
            B1, B2 = rot(-hw, hd), rot(hw, hd)
            C1, C2 = rot(-ridge_half, 0.0), rot(ridge_half, 0.0)
            roof_quad([(A1[0], top, A1[1]), (C1[0], ridge_y, C1[1]),
                       (C2[0], ridge_y, C2[1]), (A2[0], top, A2[1])],
                      (sa, 0.75, -ca))
            roof_quad([(B2[0], top, B2[1]), (C2[0], ridge_y, C2[1]),
                       (C1[0], ridge_y, C1[1]), (B1[0], top, B1[1])],
                      (-sa, 0.75, ca))
            roof_tri([(A1[0], A1[1], top), (B1[0], B1[1], top), (C1[0], C1[1], ridge_y)],
                     (-ca, 0.60, -sa))
            roof_tri([(A2[0], A2[1], top), (C2[0], C2[1], ridge_y), (B2[0], B2[1], top)],
                     (ca, 0.60, sa))
            roof_hi = ridge_y

        # ------------------------------------------------ parapet + coping cap
        # The wall itself is lifted to top+ph; the cap is a 0.09 m stone band
        # standing 45 mm proud (assemble.js:1381-1401 COPING), and it takes the
        # roof membrane material so no extra material or mesh is needed.
        if parapet and ring_c:
            th = parapet_thickness(rec)
            cop = ring_offset(ring_c, 0.045)
            inner = ring_offset(ring_c, -th)
            cp_lo = top + ph - 0.02
            cp_hi = top + ph + 0.07
            n = len(ring_c)
            for i in range(n):
                j = (i + 1) % n
                ex, ez = cop[j][0] - cop[i][0], cop[j][1] - cop[i][1]
                el = math.hypot(ex, ez) or 1.0
                nx, nz = ez / el, -ex / el
                roof_quad([(cop[i][0], cp_lo, cop[i][1]), (cop[i][0], cp_hi, cop[i][1]),
                           (cop[j][0], cp_hi, cop[j][1]), (cop[j][0], cp_lo, cop[j][1])],
                          (nx, 0.0, nz))
                # the inner ring lies on the +left of a CCW edge, so outer_i,
                # inner_i, inner_j, outer_j is the up-facing winding
                roof_quad([(cop[i][0], cp_hi, cop[i][1]), (inner[i][0], cp_hi, inner[i][1]),
                           (inner[j][0], cp_hi, inner[j][1]), (cop[j][0], cp_hi, cop[j][1])],
                          (0.0, 1.0, 0.0))
            roof_hi = max(roof_hi, cp_hi)

        # ------------------------------------------- walls (zone-mapped atlas)
        # blind (party-wall) edges sample the atlas's plain bay-0 strip at a
        # constant u: masonry with the zone weathering, no windows, flat normal.
        blind_bits = int(rec["blind"])
        blind_map = {}
        if blind_bits and len(outer) >= 3:
            n0 = len(outer)
            for i in range(n0):
                a, b = outer[i], outer[(i + 1) % n0]
                key = tuple(sorted([(round(float(a[0]), 3), round(float(a[1]), 3)),
                                    (round(float(b[0]), 3), round(float(b[1]), 3))]))
                blind_map[key] = (blind_bits >> i) & 1

        wpts, wpidx = [], {}

        def PW(x, y, z):
            k = (round(x, 4), round(y, 4), round(z, 4))
            j = wpidx.get(k)
            if j is None:
                j = len(wpts)
                wpidx[k] = j
                wpts.append(Gf.Vec3f(x, y, z))
            return j

        wcounts, windex, wnorm, wst = [], [], [], []    # upper storeys
        scounts, sindex, snorm, sst = [], [], [], []    # storefront band
        spts, spidx = [], {}

        def PS(x, y, z):
            k = (round(x, 4), round(y, 4), round(z, 4))
            j = spidx.get(k)
            if j is None:
                j = len(spts)
                spidx[k] = j
                spts.append(Gf.Vec3f(x, y, z))
            return j

        def face(counts, indices, normals, st, ids, sts, normal):
            counts.append(len(ids))
            indices.extend(ids)
            normals.extend([Gf.Vec3f(*normal)] * len(ids))
            st.extend(sts)

        # v: each zone of the wall maps into its own atlas zone (texture clamps
        # in v, usd_tex.facade_layout): the bottom <= 2 floors into the ground
        # rows, the shaft in 2-floor chunks into the mid rows (starting at the
        # building's mid phase), the last floor into the top row, the parapet
        # into the band with its top on the coping line. The wall's floor count
        # is its height / floorH rounded, each floor stretched to fit.
        K = flay["K"]
        Hm = flay["height_m"]
        fv = flay["floor_v"]
        y0w = base + store_h
        floors_top = min(top, wall_top)
        spans = []                                   # (y_lo, y_hi, v_lo, v_hi)
        hf = floors_top - y0w
        if hf > 0.02:
            nfl = max(1, int(round(hf / floor_h)))
            f = hf / nfl
            if nfl == 1:
                spans.append((y0w, floors_top, 0.0, fv))
            else:
                g = min(usd_tex.ZONE_G, nfl - 1)
                spans.append((y0w, y0w + g * f, 0.0, g * fv))
                i, r = g, phase_v
                while i < nfl - 1:
                    take = min(usd_tex.ZONE_M - r, nfl - 1 - i)
                    spans.append((y0w + i * f, y0w + (i + take) * f,
                                  flay["v_mid"] + r * fv, flay["v_mid"] + (r + take) * fv))
                    i += take
                    r = 0
                spans.append((y0w + (nfl - 1) * f, floors_top, flay["v_top"], flay["v_top"] + fv))
        ylo_p = max(floors_top, y0w)
        if wall_top - ylo_p > 0.02:
            spans.append((ylo_p, wall_top, max(flay["v_par"], 1.0 - (wall_top - ylo_p) / Hm), 1.0))

        bay_w_outer = win_w
        for ring, hole in [(ring_c, False)] + \
                [(clean_ring(h, False), True) for h in holes if clean_ring(h, False)]:
            if ring is None:
                continue
            segs = []
            total = 0.0
            n = len(ring)
            for i in range(n):
                x1, z1 = ring[i]
                x2, z2 = ring[(i + 1) % n]
                dx, dz = x2 - x1, z2 - z1
                ln = math.hypot(dx, dz)
                if ln < 1e-4:
                    continue
                key = tuple(sorted([(round(float(x1), 3), round(float(z1), 3)),
                                    (round(float(x2), 3), round(float(z2), 3))]))
                segs.append((x1, z1, x2, z2, dx / ln, dz / ln, ln,
                             (not hole) and bool(blind_map.get(key, 0))))
                total += ln
            if not segs:
                continue
            # whole bays per face: one atlas bay == one bay, so no window clips
            bays = max(1, int(round(total / win_w)))
            bay_w = total / bays
            if not hole:
                bay_w_outer = bay_w
            s = 0.0
            for x1, z1, x2, z2, ux, uz, ln, is_blind in segs:
                # positive-area outer ring: outward = (dz, -dx); CW hole: into court
                nx, nz = uz, -ux
                # u in bay units along the ring, NEGATED: with +u along the ring
                # the uv frame was mirrored against the outward normal (dP/du x
                # dP/dv = -N), which flips a normal map's x and mirrors signs;
                # offset by the building's atlas phase, divided by the atlas width
                u0 = -(s / bay_w + phase_u) / K
                u1 = -((s + ln) / bay_w + phase_u) / K
                su0 = -(s / bay_w + s_phase) / usd_tex.STORE_K
                su1 = -((s + ln) / bay_w + s_phase) / usd_tex.STORE_K
                s += ln
                if is_blind:
                    u0 = u1 = flay["blind_u"]
                    su0 = su1 = slay["blind_u"]
                if store_h > 0.0:
                    ys = min(wall_top, base + store_h)
                    if ys - base > 0.02:
                        v1 = (ys - base) / store_h
                        face(scounts, sindex, snorm, sst,
                             [PS(x1, base, z1), PS(x1, ys, z1),
                              PS(x2, ys, z2), PS(x2, base, z2)],
                             [(su0, 0.0), (su0, v1), (su1, v1), (su1, 0.0)], (nx, 0.0, nz))
                        nt += 2
                for ylo, yhi, vlo, vhi in spans:
                    face(wcounts, windex, wnorm, wst,
                         [PW(x1, ylo, z1), PW(x1, yhi, z1), PW(x2, yhi, z2), PW(x2, ylo, z2)],
                         [(u0, vlo), (u0, vhi), (u1, vhi), (u1, vlo)], (nx, 0.0, nz))
                    nt += 2
                if spans and self.uv_sample is None and not is_blind and not hole:
                    # the no-stretch witness: one edge's u span vs its length,
                    # and the uv frame's handedness against the face normal
                    t = np.array([x2 - x1, 0.0, z2 - z1]) / (u1 - u0)
                    frame = float(np.dot(np.cross(t / np.linalg.norm(t), [0.0, 1.0, 0.0]),
                                         [nx, 0.0, nz]))
                    self.uv_sample = dict(
                        building=int(idx), family=family, edge_m=round(ln, 4),
                        u0=round(u0, 6), u1=round(u1, 6),
                        span_u=round((u0 - u1) * K, 6), bay_w=round(bay_w, 4),
                        atlas_bays=K, bays=bays, perimeter=round(total, 4),
                        floor_h=round(floor_h, 4), v_spans=len(spans),
                        v_top=round(spans[-1][3], 4), uv_frame=round(frame, 4),
                        variant=variant, phase_u=phase_u, phase_v=phase_v,
                        metres_per_u=round(ln / max(abs(u1 - u0), 1e-9), 6))

        # ------------------------------------------- 3D cornice band (street edges)
        # BF.CORNICE (flags bit 1) and the stone/deco/prewar recipes carry a
        # cornice (nycDress.js:173-205 RECIPES `cornice`); the client shades a
        # 1.15 m band under the roofline (materials.js:3337-3338). Here it is a
        # real projecting band just under the roof deck, on non-blind edges only,
        # merged into the wall mesh: its face maps the top of the atlas's
        # parapet band (coping soot) along the wall's own u, its soffit and top
        # the plain strip (flat normal) at constant uv.
        style_i = int(rec["style"])
        cornice = (not pitched and not mansard and ring_c and height > 6.0 and
                   ((int(rec["flags"]) & 2) or style_i in (1, 4, 8, 9)))
        if cornice:
            stone = style_i in (4, 8, 9)
            proj, band = (0.36, 0.62) if stone else (0.26, 0.46)
            c_hi = top
            c_lo = top - band
            outer_o = ring_offset(ring_c, proj)
            n = len(ring_c)
            sc = 0.0
            vb0 = max(flay["v_par"], 1.0 - band / Hm)
            bu = flay["blind_u"]
            for i in range(n):
                j = (i + 1) % n
                x1, z1 = ring_c[i]
                x2, z2 = ring_c[j]
                ln = math.hypot(x2 - x1, z2 - z1)
                cu0 = -(sc / bay_w_outer + phase_u) / K
                cu1 = -((sc + ln) / bay_w_outer + phase_u) / K
                sc += ln
                if ln < 0.3:
                    continue
                key = tuple(sorted([(round(float(x1), 3), round(float(z1), 3)),
                                    (round(float(x2), 3), round(float(z2), 3))]))
                if blind_map.get(key, 0):
                    continue
                nx, nz = (z2 - z1) / ln, -(x2 - x1) / ln
                (ox1, oz1), (ox2, oz2) = outer_o[i], outer_o[j]
                face(wcounts, windex, wnorm, wst,
                     [PW(ox1, c_lo, oz1), PW(ox1, c_hi, oz1), PW(ox2, c_hi, oz2), PW(ox2, c_lo, oz2)],
                     [(cu0, vb0), (cu0, 1.0), (cu1, 1.0), (cu1, vb0)], (nx, 0.0, nz))
                face(wcounts, windex, wnorm, wst,
                     [PW(x1, c_lo, z1), PW(ox1, c_lo, oz1), PW(ox2, c_lo, oz2), PW(x2, c_lo, z2)],
                     [(bu, vb0)] * 4, (0.0, -1.0, 0.0))
                face(wcounts, windex, wnorm, wst,
                     [PW(x1, c_hi, z1), PW(x2, c_hi, z2), PW(ox2, c_hi, oz2), PW(ox1, c_hi, oz1)],
                     [(bu, 1.0 - 0.05 / Hm)] * 4, (0.0, 1.0, 0.0))
                nt += 6
            self.cornices += 1

        def extent(pts, ylo, yhi):
            return ((float(min(p[0] for p in pts)), float(ylo), float(min(p[2] for p in pts))),
                    (float(max(p[0] for p in pts)), float(yhi), float(max(p[2] for p in pts))))

        prim = None
        if rcounts:
            self._add_roof(mat_key, rpts, rcounts, rindex, rnorm, rst, idx)
        if wcounts:
            prim = add_mesh(self.stage, mesh_path, wpts, wcounts, windex, wnorm, None,
                            self.wall_material(family, win_b, floor_b, tint, variant, gfam),
                            extent(wpts, base, wall_top), st=wst)
            self.meshes += 1
            self.uv_meshes += 1
        if scounts:
            sp = add_mesh(self.stage, mesh_path + "_Store", spts, scounts, sindex, snorm,
                          None, self.store_material(family, win_b, store_b, tint, s_variant),
                          extent(spts, base, wall_top), st=sst)
            prim = prim or sp
            self.meshes += 1
            self.uv_meshes += 1
        if prim is None:
            self.no_attr += 1
        cp = prim.GetPrim() if prim is not None else None
        for name, typ, val in (() if cp is None else (
                ("buildingId", Sdf.ValueTypeNames.Int, int(idx)),
                ("floors", Sdf.ValueTypeNames.Int, int(rec["floors"])),
                ("style", Sdf.ValueTypeNames.Int, int(rec["style"])),
                ("roofKind", Sdf.ValueTypeNames.Int, int(rec["roofKind"])),
                ("roofMembrane", Sdf.ValueTypeNames.String, stat_key),
                ("flags", Sdf.ValueTypeNames.Int, int(rec["flags"])),
                ("landmarkId", Sdf.ValueTypeNames.Int, int(rec["landmarkId"])),
                ("frontIdx", Sdf.ValueTypeNames.Int, int(rec["frontIdx"])),
                ("area", Sdf.ValueTypeNames.Float, float(rec["area"])),
                ("baseY", Sdf.ValueTypeNames.Float, base),
                ("height", Sdf.ValueTypeNames.Float, float(rec["height"])),
                ("courtyards", Sdf.ValueTypeNames.Int, len(holes)),
                ("wallFamily", Sdf.ValueTypeNames.String, family),
                ("floorH", Sdf.ValueTypeNames.Float, floor_h),
                ("winW", Sdf.ValueTypeNames.Float, win_w),
                ("storeH", Sdf.ValueTypeNames.Float, store_h),
                ("parapetH", Sdf.ValueTypeNames.Float, ph),
                ("facadeVariant", Sdf.ValueTypeNames.String,
                 gfam[0] if gfam else f"v{variant}"),
                ("atlasPhase", Sdf.ValueTypeNames.Int2, Gf.Vec2i(phase_u, phase_v)))):
            cp.CreateAttribute(name, typ).Set(val)
        row = self.meta.get(int(idx))
        if cp is not None and row is not None:
            # the building's identity from the sidecar (tools/metadata/build_building_meta.py); "" where the city has none
            for name, val in (("valdrada:name", row["name"]), ("valdrada:bldgclass", row["bldgclass"]),
                              ("valdrada:use", row["use"]), ("valdrada:bin", row["bin"]), ("valdrada:bbl", row["bbl"])):
                cp.CreateAttribute(name, Sdf.ValueTypeNames.String).Set(val or "")
        self.tris += nt
        self.tris_buildings += nt
        self.buildings += 1

        # ------------------------------------------------ rooftop clutter
        if ring_c and not pitched and not mansard and not holes and height > 4.0:
            self._roof_clutter(idx, rec, ring_c, top, area, obb)

    def _roof_clutter(self, idx, rec, ring, top, area, obb):
        """Deterministic rooftop programme (client roofEngine.js densities).

        One shared prototype class per kind, instanced per tile. Counts follow
        client/src/city/roofEngine.js: bulkhead + tank singletons, packaged
        units on commercial roofs, split condensers served/380 x era (5 at most
        on a small roof, 46 anywhere), soil vents area*floors/260 x 1.4 (2-26),
        a pre-1946 flue, skylights on industrial/big-box roofs, and the solar
        bit's panel array (roofKind bit 6).
        """
        cv = float(rec["colorVar"]) / 255.0
        style = int(rec["style"])
        floors = int(rec["floors"]) or max(1, int(round(float(rec["height"]) / 3.0)))
        year = fac8_year(rec)
        seed = (int(idx) * 2654435761 ^ int(cv * 16777216.0) ^ (int(rec["roofKind"]) << 9)) & 0xFFFFFFFF
        rng = _mulberry(seed)
        occ = []

        if area > 40.0:
            s = 0.90 + rng() * 0.24
            # margin = the 2.6 x 2.2 m box's half-diagonal plus a service gap,
            # so a 6 m rowhouse deck still takes its stair head
            self._place_items("Bulkhead", ring, top, 1, 1.15 * s + 0.35,
                              seed + 1, occ, foot=1.55 * s, scale=s)
        if has_water_tank(rec) and area > 120.0 and obb and min(obb[0], obb[1]) > 6.0:
            s = 0.85 + rng() * 0.40
            self._place_items("Tank", ring, top, 1, 2.70 * s, seed + 2, occ,
                              foot=1.60 * s, scale=s)
        # roofEngine.js:754-800 hvacBanks9: packaged rooftop units on commercial
        # roofs (served/760, 1-9), split condensers served/380 x era (x0.34 on
        # commercial), 5 at most on a small roof, 46 at most anywhere
        era = 2.35 if year < 1946 else 1.5 if year < 1975 else 1.0
        served = area * min(floors, 14)
        comm = style in (3, 4, 6, 7, 8, 9, 10, 11, 13)
        rtu = (min(9, max(1, int(round(served / 760.0)))) if comm else
               (1 if year >= 1972 and area > 320.0 else 0))
        rtu = min(rtu, max(1 if comm else 0, int(area // 190.0)))
        if rtu:
            self._place_items("AC", ring, top, rtu, 2.3, seed + 7, occ,
                              foot=1.95, scale=2.1)
        n_ac = min(46, max(1 if comm else 2,
                           int(round(served / 380.0 * era * (0.34 if comm else 1.0)))))
        if area < 185.0:
            n_ac = min(n_ac, 5)
        self._place_items("AC", ring, top, n_ac, 1.15, seed + 3, occ, foot=0.90,
                          max_tries=6 * n_ac + 20)
        # roofEngine.js:683 FD14 ventField: area*floors/260 x density (1.3-1.7
        # on a tenement), 2..26
        n_vent = min(26, max(2, int(round(area * min(floors, 8) / 260.0 * 1.4))))
        self._place_items("Vent", ring, top, n_vent, 0.80, seed + 4, occ, foot=0.45,
                          max_tries=6 * n_vent + 20)
        if year < 1946 and area > 80.0:
            self._place_items("Chimney", ring, top, 1 + int(rng() < 0.35), 0.85,
                              seed + 5, occ, foot=0.55)
        if style in (7, 13) or hash01(cv * 23.1) < 0.08:
            n_sky = 2 + int(rng() * 2.0) if style in (7, 13) else 1
            self._place_items("Skylight", ring, top, n_sky, 1.10, seed + 6, occ, foot=0.80)
        if (int(rec["roofKind"]) >> 6) & 1 and obb:
            ow, oh, ang, hcx, hcz = obb
            cols = max(1, min(3, int((ow - 3.0) / 3.7)))
            rows = max(1, min(3, int((oh - 3.0) / 2.2)))
            ca, sa = math.cos(ang), math.sin(ang)
            for r in range(rows):
                for c in range(cols):
                    lx = (c - (cols - 1) * 0.5) * 3.7
                    lz = (r - (rows - 1) * 0.5) * 2.2
                    x = hcx + lx * ca - lz * sa
                    z = hcz + lx * sa + lz * ca
                    if inside_margin(x, z, ring, 1.00):
                        self._roof_item("Solar", x, z, top + 0.004, ang, 1.0)

    def road(self, idx, rec, verts, name):
        if len(verts) < 2 or float(rec["width"]) <= 0:
            return
        w2 = float(rec["width"]) * 0.5
        tile = usd_tex.tile_metres("Asphalt")
        pts, counts, indices, normals, st = [], [], [], [], []
        for i in range(len(verts) - 1):
            x1, y1, z1 = (float(v) for v in verts[i])
            x2, y2, z2 = (float(v) for v in verts[i + 1])
            dx, dz = x2 - x1, z2 - z1
            ln = math.hypot(dx, dz)
            if ln < 1e-4:
                continue
            nx, nz = dz / ln, -dx / ln  # right of travel
            y1 += 0.02
            y2 += 0.02
            a = len(pts)
            pts += [Gf.Vec3f(x1 - nx * w2, y1, z1 - nz * w2),
                    Gf.Vec3f(x2 - nx * w2, y2, z2 - nz * w2),
                    Gf.Vec3f(x2 + nx * w2, y2, z2 + nz * w2),
                    Gf.Vec3f(x1 + nx * w2, y1, z1 + nz * w2)]
            st += [self._planar_uv(x1 - nx * w2, z1 - nz * w2, tile),
                   self._planar_uv(x2 - nx * w2, z2 - nz * w2, tile),
                   self._planar_uv(x2 + nx * w2, z2 + nz * w2, tile),
                   self._planar_uv(x1 + nx * w2, z1 + nz * w2, tile)]
            indices += [a, a + 1, a + 2, a, a + 2, a + 3]
            counts += [3, 3]
            normals += [Gf.Vec3f(0, 1, 0)] * 6
        if not counts:
            return
        fst = []
        for i in range(0, len(indices), 3):
            fst += [st[j] for j in indices[i:i + 3]]
        prim = add_mesh(self.stage, f"{self.root}/Roads/R{idx:04d}", pts, counts, indices,
                        normals, None, self._road_mat,
                        ((min(p[0] for p in pts), min(p[1] for p in pts), min(p[2] for p in pts)),
                         (max(p[0] for p in pts), max(p[1] for p in pts), max(p[2] for p in pts))),
                        st=fst)
        self.meshes += 1
        self.uv_meshes += 1
        cp = prim.GetPrim()
        cp.CreateAttribute("rclass", Sdf.ValueTypeNames.Int, int(rec["rclass"])).Set(int(rec["rclass"]))
        cp.CreateAttribute("oneway", Sdf.ValueTypeNames.Int).Set(int(rec["oneway"]))
        cp.CreateAttribute("lanes", Sdf.ValueTypeNames.Int).Set(int(rec["lanes"]))
        cp.CreateAttribute("width", Sdf.ValueTypeNames.Float).Set(float(rec["width"]))
        cp.CreateAttribute("segId", Sdf.ValueTypeNames.Int).Set(int(rec["segId"]))
        cp.CreateAttribute("roadName", Sdf.ValueTypeNames.String).Set(name or "")
        cp.CreateAttribute("level", Sdf.ValueTypeNames.Int).Set(int(rec["level"]))
        self.tris += len(counts)
        self.tris_roads += len(counts)
        self.roads += 1

    def furniture(self, recs):
        protos = UsdGeom.Scope.Define(self.stage, self.root + "/_Prototypes")
        by_kind = {}
        for r in recs:
            by_kind.setdefault(int(r["k"]), []).append(r)
        self.furn = len(recs)
        for kind in sorted(by_kind):
            rows = by_kind[kind]
            shape, sx, sy, sz, rgb = FURN_PROTO.get(
                kind, ("cube", 0.8, 1.0, 0.8, (0.35, 0.35, 0.35)))
            name = FURN_NAMES.get(kind, f"Kind{kind}")
            ppath = f"{self.root}/_Prototypes/P{kind:02d}_{name}"
            prim = self.stage.DefinePrim(ppath)
            # a class prim never draws itself; PointInstancer prototypes reference it
            spec = self.stage.GetEditTarget().GetLayer().GetPrimAtPath(ppath)
            spec.specifier = Sdf.SpecifierClass
            gpath = ppath + "/Geo"
            if shape == "cyl":
                g = UsdGeom.Cylinder.Define(self.stage, gpath)
                g.CreateRadiusAttr().Set(sx * 0.5)
                g.CreateHeightAttr().Set(sy)
                g.CreateAxisAttr().Set(UsdGeom.Tokens.y)
                xf = UsdGeom.Xformable(g)
                xf.AddTranslateOp().Set(Gf.Vec3d(0.0, sy * 0.5, 0.0))
            elif shape == "cone":
                g = UsdGeom.Cone.Define(self.stage, gpath)
                g.CreateRadiusAttr().Set(sx * 0.5)
                g.CreateHeightAttr().Set(sy)
                g.CreateAxisAttr().Set(UsdGeom.Tokens.y)
                xf = UsdGeom.Xformable(g)
                xf.AddTranslateOp().Set(Gf.Vec3d(0.0, sy * 0.5, 0.0))
            else:
                g = UsdGeom.Cube.Define(self.stage, gpath)
                g.CreateSizeAttr().Set(1.0)
                xf = UsdGeom.Xformable(g)
                xf.AddTranslateOp().Set(Gf.Vec3d(0.0, sy * 0.5, 0.0))
                xf.AddScaleOp().Set(Gf.Vec3f(sx, sy, sz))
            UsdShade.MaterialBindingAPI.Apply(g.GetPrim()).Bind(self.colored_material(rgb))
            inst = UsdGeom.PointInstancer.Define(
                self.stage, f"{self.root}/Furniture/K{kind:02d}_{name}")
            inst.CreatePositionsAttr(Vt.Vec3fArray(
                [Gf.Vec3f(float(r["x"]), float(r["y"]), float(r["z"])) for r in rows]))
            quats = []
            for r in rows:
                a = float(r["rot"]) * 0.5
                quats.append(Gf.Quath(math.cos(a), 0.0, math.sin(a), 0.0))
            inst.CreateOrientationsAttr(Vt.QuathArray(quats))
            inst.CreateProtoIndicesAttr(Vt.IntArray([0] * len(rows)))
            inst.GetPrototypesRel().AddTarget(ppath)
            cp = inst.GetPrim()
            cp.CreateAttribute("furnitureKind", Sdf.ValueTypeNames.Int).Set(kind)
            cp.CreateAttribute("instanceCount", Sdf.ValueTypeNames.Int).Set(len(rows))
            self.tris += 0  # implicit prototype geometry, not counted per instance

    _road_mat = None


BUILDING_META = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "client", "public", "data", "buildings_meta")


_SHARD_SCHEMA = {}


def _shard_schema(folder):
    """(field -> column, class table) of a shard folder, from its index.json (tools/metadata/build_building_meta.py)."""
    if folder not in _SHARD_SCHEMA:
        with open(os.path.join(folder, "index.json")) as f:
            doc = json.load(f)
        _SHARD_SCHEMA[folder] = ({k: i for i, k in enumerate(doc["fields"])}, doc.get("classes", {}))
    return _SHARD_SCHEMA[folder]


def building_meta_rows(path, key):
    """Building index -> {name, bldgclass, use, bin, bbl} for one tile from the per-tile building shards
    <path>/<tile key>.json ({tile, rows: [[...]]}, columns named by <path>/index.json); {} when there is no folder or no
    shard for the tile (the tile then carries no valdrada:* building identity)."""
    if not path or not os.path.isdir(path):
        return {}
    shard = os.path.join(path, key + ".json")
    if not os.path.isfile(shard):
        return {}
    f, classes = _shard_schema(path)
    with open(shard) as fh:
        rows = json.load(fh)["rows"]
    out = {}
    for r in rows:
        cls = r[f["bldgclass"]]
        out[int(r[f["index"]])] = {"name": r[f["name"]], "bldgclass": cls, "bin": r[f["bin"]], "bbl": r[f["bbl"]],
                                   "use": (classes.get(cls) or {}).get("use", "")}
    return out


def build(tile_path, out_dir, key, tex_dir=None, tex_src=None, log=None,
          furniture=True, building_meta=None, ext=".usda", stem=None):
    """Write one tile layer.

    `tex_dir` is the shared texture folder (default <out_dir>/textures);
    `tex_src` the client texture folder the jpgs are converted from.
    `furniture=False` omits the street-furniture point instancers (their shared
    prototypes too), for a pipeline where another writer supplies real models.
    `building_meta` is the building sidecar directory (default client/public/data/buildings_meta; "" for none): each
    building prim gets valdrada:name / bldgclass / use / bin / bbl string attributes from it.
    `ext` is the layer format (".usda" text, ".usdc" binary); `stem` the file name stem (default the tile key), so a
    batch driver can write to a temporary name in the same folder and rename it.
    """
    header, S = parse_tile(tile_path)
    origin = [float(v) for v in header["origin"]]
    for needed in ("bldg", "bldgXZ", "roads", "roadVerts", "furn", "terrain"):
        if needed not in S:
            raise SystemExit(f"{tile_path}: missing section {needed}")
    bldg = np.frombuffer(S["bldg"].tobytes(), dtype=BLDG_DTYPE)
    xz = S["bldgXZ"]
    holes = np.frombuffer(S["bholes"].tobytes(), dtype=HOLE_DTYPE) if "bholes" in S else np.zeros(0, HOLE_DTYPE)
    roads = np.frombuffer(S["roads"].tobytes(), dtype=ROAD_DTYPE)
    rv = S["roadVerts"]
    furn = np.frombuffer(S["furn"].tobytes(), dtype=FURN_DTYPE)
    terrain = S["terrain"]
    names = header.get("names") or []

    hole_map = {}
    for h in holes:
        ring = xz[2 * int(h["start"]):2 * (int(h["start"]) + int(h["len"]))].reshape(-1, 2)
        hole_map.setdefault(int(h["b"]), []).append(ring)

    os.makedirs(out_dir, exist_ok=True)
    usd_path = os.path.join(out_dir, (stem or key) + ext)
    stage = Usd.Stage.CreateNew(usd_path)
    stage.SetMetadata("metersPerUnit", 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    # Tile layer is tile-local: defaultPrim /Tile carries NO origin translate. The
    # master stage applies the origin once, on the prim that payloads this file.
    root = UsdGeom.Xform.Define(stage, TILE_ROOT)
    stage.SetDefaultPrim(root.GetPrim())
    root.GetPrim().SetCustomDataByKey("tile", key)
    root.GetPrim().SetCustomDataByKey("originX", origin[0])
    root.GetPrim().SetCustomDataByKey("originZ", origin[1])

    UsdGeom.Xform.Define(stage, TILE_ROOT + "/Buildings")
    UsdGeom.Xform.Define(stage, TILE_ROOT + "/Roads")
    UsdGeom.Xform.Define(stage, TILE_ROOT + "/Furniture")
    UsdGeom.Xform.Define(stage, TILE_ROOT + "/Ground")
    UsdGeom.Scope.Define(stage, TILE_ROOT + "/Looks")

    if tex_dir is None:
        tex_dir = os.path.join(out_dir, "textures")
    tex_dir = os.path.abspath(tex_dir)
    usd_tex.configure(tex_dir, tex_src or usd_tex.SOURCE_DIR, log=log or print)
    prefix = usd_tex.rel_prefix(os.path.abspath(out_dir), tex_dir)
    b = Builder(stage, tex_prefix=prefix, key=key)
    b.origin = (origin[0], origin[1])
    b.meta = building_meta_rows(BUILDING_META if building_meta is None else (building_meta or None), key)
    b._road_mat = usd_tex.ground_material(stage, TILE_ROOT + "/Looks/G_Asphalt", "Asphalt", prefix)
    terrain_mat = usd_tex.ground_material(stage, TILE_ROOT + "/Looks/G_Terrain", "Terrain", prefix)
    ground_mats = {}
    for name, label, rgb, rough in GROUND_SECTIONS:
        if label in usd_tex.GROUND:
            ground_mats[name] = usd_tex.ground_material(
                stage, f"{TILE_ROOT}/Looks/G_{label}", label, prefix)
        else:                                   # lane paint stays a flat colour
            ground_mats[name] = material(stage, f"{TILE_ROOT}/Looks/{label}", rgb, rough)

    # ---- real ground: terrain height grid, else the legacy flat quad
    ground_y = float(np.min(terrain))
    res = int(header.get("res") or 0)
    terrain_tris, terrain_pts = add_terrain_mesh(
        stage, TILE_ROOT + "/Ground/Terrain", terrain, res, terrain_mat,
        uv=(usd_tex.tile_metres("Terrain"), origin[0], origin[1]))
    if terrain_tris:
        ground_mode = f"terrain-grid {res + 1}x{res + 1}"
    else:
        ground_mode = "flat-quad fallback (terrain is not a (res+1)^2 grid)"
        ground_y -= 0.02
        gp = [Gf.Vec3f(0, ground_y, 0), Gf.Vec3f(0, ground_y, TILE_SIZE),
              Gf.Vec3f(TILE_SIZE, ground_y, TILE_SIZE), Gf.Vec3f(TILE_SIZE, ground_y, 0)]
        tm = usd_tex.tile_metres("Terrain")
        fp = ((0, 0), (0, TILE_SIZE), (TILE_SIZE, TILE_SIZE),
              (0, 0), (TILE_SIZE, TILE_SIZE), (TILE_SIZE, 0))
        add_mesh(stage, TILE_ROOT + "/Ground/Terrain", gp, [3, 3], [0, 2, 1, 0, 3, 2],
                 [Gf.Vec3f(0, -1, 0)] * 6, None, terrain_mat,
                 ((0, ground_y, 0), (TILE_SIZE, ground_y, TILE_SIZE)),
                 st=[((x + origin[0]) / tm, -(z + origin[1]) / tm) for x, z in fp])
        terrain_tris, terrain_pts = 2, 4

    # ---- ground triangle soups, each with its own UsdPreviewSurface material
    requested = {name for name, *_ in GROUND_SECTIONS}
    ground_counts, ground_points, skipped = {}, 0, []
    for name, label, _rgb, _rough in GROUND_SECTIONS:
        arr = S.get(name)
        if arr is None:
            skipped.append(f"{name}: section absent")
            continue
        if arr.size == 0:
            skipped.append(f"{name}: empty section")
            continue
        if arr.size % 9:
            skipped.append(f"{name}: {int(arr.size)} floats is not a 9-float triangle soup")
            continue
        uv = ((usd_tex.tile_metres(label), origin[0], origin[1])
              if label in usd_tex.GROUND else None)
        tris, verts = add_soup_mesh(
            stage, f"{TILE_ROOT}/Ground/{label}", arr, ground_mats[name], uv=uv,
            upright_uv=(name == "curb"),
            grid=bool(usd_tex.GROUND.get(label, {}).get("grid")))
        if uv is not None:
            b.uv_meshes += 1
        b.meshes += 1
        ground_counts[name] = tris
        ground_points += verts
    for name, arr in S.items():
        if name in STRUCTURAL_SECTIONS or name in requested:
            continue
        if arr.size == 0:
            skipped.append(f"{name}: empty section")
        else:
            skipped.append(f"{name}: {int(arr.size) // 9} tris, plain soup but outside the requested set")

    bad = 0
    for i, rec in enumerate(bldg):
        start, ln = int(rec["start"]), int(rec["len"])
        if ln < 3:
            continue
        outer = xz[2 * start:2 * (start + ln)].reshape(-1, 2)
        rgb = building_tint(rec)          # client fac8Palette + cvar + pow calibration
        before = b.buildings
        b.building(i, rec, outer, hole_map.get(i, []), rgb)
        if b.buildings == before:
            bad += 1
    b.flush_roofs()

    for i, rec in enumerate(roads):
        start, ln = int(rec["start"]), int(rec["len"])
        verts = rv[3 * start:3 * (start + ln)].reshape(-1, 3)
        ni = int(rec["nameIdx"])
        nm = names[ni] if 0 <= ni < len(names) else ""
        b.road(i, rec, verts, nm)

    if furniture:
        b.furniture(furn)
    else:
        b.furn = 0
    b.emit_clutter()

    ground_tris = terrain_tris + sum(ground_counts.values())
    total_tris = b.tris + terrain_tris + sum(ground_counts.values())

    lon = origin[0] / M_PER_DEG_LON + LON0
    lat = -origin[1] / M_PER_DEG_LAT + LAT0
    layer = stage.GetRootLayer()
    layer.customLayerData = {
        "tile": key,
        "originX": origin[0],
        "originZ": origin[1],
        "originLon": lon,
        "originLat": lat,
        "source": os.path.abspath(tile_path),
        "generator": "valdrada tools/usd/tile_to_usd.py",
        "metersPerUnit": 1.0,
        "upAxis": "Y",
        "rootPrim": TILE_ROOT,
        "frame": "tile-local metres (x east, z south, y up); the master stage supplies the tile origin translate",
        "buildings": b.buildings,
        "unbuildable": bad,
        "roads": b.roads,
        "furniture": b.furn,
        "triangles": total_tris,
        "buildingTriangles": b.tris_buildings,
        "roadTriangles": b.tris_roads,
        "terrainTriangles": terrain_tris,
        "groundTriangles": ground_tris,
        "groundMode": ground_mode,
        "groundY": ground_y,
        "skippedSections": Vt.StringArray(skipped),
        "materials": len(b.pmats) + len(b.mats) + len(b.roof_mats),
        "meshes": b.meshes,
        "uvMeshes": b.uv_meshes,
        "textures": tex_dir,
        "texturePrefix": prefix,
    }
    for name, tris in ground_counts.items():
        layer.customLayerData[name + "Triangles"] = tris
    for name, n in sorted(b.roof_counts.items()):
        layer.customLayerData["roof_" + name] = int(n)
    for name, n in sorted(b.roof_item_counts.items()):
        layer.customLayerData["clutter_" + name] = int(n)
    stage.Save()
    usd_tex.flush()

    bb = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
    rng = bb.ComputeWorldBound(stage.GetPrimAtPath(TILE_ROOT)).ComputeAlignedRange()
    lo, hi = rng.GetMin(), rng.GetMax()
    bbox_local = ((lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2]))
    root_identity = stage.GetPrimAtPath(TILE_ROOT).GetAttribute("xformOpOrder").Get() is None

    return {
        "key": key,
        "usd_path": usd_path,
        "header": header,
        "origin": origin,
        "buildings": b.buildings,
        "unbuildable": bad,
        "roads": b.roads,
        "furniture": b.furn,
        "triangles": total_tris,
        "building_triangles": b.tris_buildings,
        "road_triangles": b.tris_roads,
        "terrain_triangles": terrain_tris,
        "ground_triangles": ground_counts,
        "ground_points": ground_points + terrain_pts,
        "ground_mode": ground_mode,
        "ground_y": ground_y,
        "skipped_sections": skipped,
        "materials": len(b.pmats) + len(b.mats) + len(b.roof_mats),
        "meshes": b.meshes,
        "uv_meshes": b.uv_meshes,
        "uv_sample": b.uv_sample,
        "variant_counts": {"|".join(k): v for k, v in b.variant_counts.items()},
        "no_attr": b.no_attr,
        "roof_counts": dict(b.roof_counts),
        "cornices": b.cornices,
        "roof_item_counts": dict(b.roof_item_counts),
        "tex_dir": tex_dir,
        "tex_prefix": prefix,
        "prims": sum(1 for _ in stage.Traverse()),
        "bytes": os.path.getsize(usd_path),
        "bbox_local": bbox_local,
        "root_identity": root_identity,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tile", required=True, help="tile key, e.g. 2_-6")
    ap.add_argument("--out", default="out/usd", help="output directory")
    ap.add_argument("--textures", default=None,
                    help="shared texture folder (default <out>/textures)")
    ap.add_argument("--tiles", default="client/public/tiles", help="tile directory")
    ap.add_argument("--texture-src", default=usd_tex.SOURCE_DIR,
                    help="client texture folder the jpgs are converted from")
    ap.add_argument("--no-furniture", action="store_true",
                    help="omit the street-furniture point instancers and prototypes")
    ap.add_argument("--building-meta", default=None,
                    help="building metadata sidecar directory (default client/public/data/buildings_meta; '' for none)")
    a = ap.parse_args(argv)
    tile_path = os.path.join(a.tiles, f"t_{a.tile}.bin")
    if not os.path.isfile(tile_path):
        raise SystemExit(f"no such tile: {tile_path}")
    meta = BUILDING_META if a.building_meta is None else a.building_meta
    if meta and os.path.isfile(os.path.join(meta, "index.json")) and not os.path.isfile(os.path.join(meta, a.tile + ".json")):
        print(f"note: building metadata for tile {a.tile} is not installed ({meta}): its buildings get no valdrada:* identity; "
              "fetch it with tools/metadata/fetch_building_meta.py or build it with tools/metadata/build_building_meta.py",
              file=sys.stderr)
    st = build(tile_path, a.out, a.tile, tex_dir=a.textures, tex_src=a.texture_src,
               furniture=not a.no_furniture, building_meta=a.building_meta)
    print(f"tile        : {st['key']}  origin={st['header']['origin']}  res={st['header'].get('res')}")
    print(f"buildings   : {st['buildings']} (unbuildable: {st['unbuildable']})")
    print(f"roads       : {st['roads']}")
    print(f"furniture   : {st['furniture']}")
    print(f"ground      : {st['ground_mode']}")
    print(f"ground tris : {st['ground_triangles']}")
    print(f"skipped     : {st['skipped_sections']}")
    print(f"prims       : {st['prims']}")
    print(f"triangles   : {st['triangles']} (buildings {st['building_triangles']}, "
          f"roads {st['road_triangles']}, terrain {st['terrain_triangles']})")
    print(f"meshes      : {st['meshes']} ({st['uv_meshes']} with st)  materials {st['materials']}")
    print(f"roofs       : {st['roof_counts']}  cornices {st['cornices']}")
    print(f"roof clutter: {st['roof_item_counts']}")
    print(f"wall uv     : {st['uv_sample']}")
    print(f"textures    : {st['tex_dir']} referenced as {st['tex_prefix']}/<name>.jpg")
    print(f"root tile   : {TILE_ROOT} identity={st['root_identity']}")
    print(f"stage       : {st['usd_path']} ({st['bytes']} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
