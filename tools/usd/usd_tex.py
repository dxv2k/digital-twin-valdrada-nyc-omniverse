#!/usr/bin/env python3
"""Textures + UsdPreviewSurface materials shared by the Valdrada USD writers.

Kit 106.5 reads JPEG/PNG only (no KTX2) and the USD here must stay plain text for
an older Kit (no UsdPhysics/UsdSkel; only UsdPreviewSurface, UsdUVTexture,
UsdPrimvarReader_float2 and UsdTransform2d). This module

  * converts the subset of client/public/textures/*.jpg the city needs into
    out/usd/textures/ (downscaled to <= 1024 px, one copy per texture shared by
    every tile) and records each texture's linear mean;
  * generates facade ATLASES, three maps each: albedo (sRGB), tangent-space
    normal (raw, OpenGL +Y = +v) and roughness/metallic (raw, R = roughness,
    G = metallic). An atlas is K bays x (2 ground + 2 mid + 1 top) floors plus
    a 1.8 m parapet band; tile_to_usd maps each wall zone by zone into it, so
    the client's height-keyed weathering lands on the right storeys and the
    per-window dressing states vary window to window (see facade_layout).
    The wall keeps only the client's TAMED photo grain (materials.js:2640-2666)
    around a neutral linear WALL_LIN; the building colour is the texture
    node's `scale` = tint / WALL_LIN. Openings, sashes, sills, AC units, signs
    are authored in ABSOLUTE linear albedo (the client's own constants run
    through its pow(1.22)*0.88 calibration) and divided by the family's median
    tint, so a typical wall of the family gets the client's glass/sash values;
  * authors the material networks: albedo (sRGB detail * linear tint via
    `scale`), normal (raw, scale 2 / bias -1), roughness/metallic (raw, r/g
    outputs), the curtain-wall glass families (specular workflow, F0 and tint
    per family), the client's roof membranes with a weathering detail map, and
    the ground (planar maps; a generated 5 ft flag sidewalk).

Where a number comes from the client it is cited:

  ground texture + tiling   client/src/world/materials.js:6320-6405
                            (asphalt uv = xz*0.16, grass uv = xz*0.22; mean-
                             preserving multiply gdet at materials.js:3686)
  sidewalk flags/joints     client/src/world/materials.js:4402-4455, 5354-5400
  wall family per style     client/src/world/materials.js:2608-2624
  window opening fractions  client/src/world/materials.js:1598-1614
  wall family tile metres   client/src/world/materials.js:2615-2623
  window dressing / glass   client/src/world/materials.js:2158-2283
  sash colours / replaced   client/src/world/materials.js:2366-2398
  reveal depth REC          client/src/world/materials.js:2090 (0.15 m, glass 0.045)
  reveal / AC / punch       client/src/world/materials.js:2459-2573
  weathering                client/src/world/materials.js:2585-2591, 2881-3032, 3340
  keystone / brackets       client/src/world/materials.js:3098-3116
  curtain-wall families     client/src/world/materials.js:1306-1323, 2474-2497
  storefront / fascia       client/src/world/materials.js:1731-1818, 1955-1990,
                            client/src/city/fasciaAtlas.js:76-85 (sign palette)
  value calibration         client/src/world/materials.js:3341 (pow 1.22 * 0.88)
"""
import json
import os
import zlib

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, UsdShade

MANIFEST_VERSION = 5
TEXTURE_MAX = 1024
SOURCE_DIR = "client/public/textures"
OUT_DIR = "out/usd/textures"

# name -> (file, is colour). Every source is a 4096x4096 (ground) or 1024x1024
# (wall) JPEG; the *_rgh sets are greyscale (r == g == b), so the red channel is
# the roughness the client reads (materials.js:6341 aTex(t_asR).x).
SOURCE_TEXTURES = {
    "asphalt_col": ("asphalt_col.jpg", True),
    "asphalt_nrm": ("asphalt_nrm.jpg", False),
    "asphalt_rgh": ("asphalt_rgh.jpg", False),
    "concrete_col": ("concrete_col.jpg", True),
    "concrete_nrm": ("concrete_nrm.jpg", False),
    "cgranite_col": ("cgranite_col.jpg", True),
    "cgranite_nrm": ("cgranite_nrm.jpg", False),
    "cgranite_rgh": ("cgranite_rgh.jpg", False),
    "grass_col": ("grass_col.jpg", True),
    "grass_nrm": ("grass_nrm.jpg", False),
    "wall_redbrick": ("wall_redbrick.jpg", True),
    "wall_brownbrick": ("wall_brownbrick.jpg", True),
    "wall_whitebrick": ("wall_whitebrick.jpg", True),
    "wall_stone": ("wall_stone.jpg", True),
    "wall_plaster": ("wall_plaster.jpg", True),
}
SOURCE_QUALITY = {"sRGB": 88, "raw": 90}
# NYC sidewalk: 5 ft (1.524 m) flags, expansion joint every 4th flag
# (materials.js:4404-4439); the generated sidewalk maps hold one 4x4 panel.
FLAG_M = 1.524
SIDEWALK_TILE = 4.0 * FLAG_M
# the Manhattan street grid in world xz (materials.js:3666-3667): MG_A runs
# with the cross-town streets, MG_B with the avenues
MG_A = (0.8744, 0.4853)
MG_B = (-0.4853, 0.8744)

# Ground / terrain materials. `tile` is the texture repeat in metres, straight
# from the client's world-space uv scales (materials.js:6321, 6339, 6380).
# `rgb` is the calibrated linear tone the flat-colour stage already used; the
# texture is divided by its own linear mean and multiplied into it (gdet).
GROUND = {
    "Asphalt": dict(tex="asphalt_col", nrm="asphalt_nrm", rgh="asphalt_rgh",
                    tile=1.0 / 0.16, rgb=(0.022, 0.022, 0.024), rough=0.92),
    # generated flag pattern on the street grid (grid=True: tile_to_usd rotates
    # the planar uv onto MG_A/MG_B); the tone is the calibrated walk value,
    # nudged warm: the client's concrete is "R > G > B by a wide margin"
    # (materials.js:5358-5363), never the blue-slate the sky turns it into
    "Sidewalk": dict(tex="sidewalk_col", nrm="sidewalk_nrm", rgh="sidewalk_rgh",
                     tile=SIDEWALK_TILE, rgb=(0.310, 0.298, 0.276), rough=0.88,
                     grid=True),
    # granite kerb (materials.js:5502 "granite/bluestone kerb")
    "Curb": dict(tex="cgranite_col", nrm="cgranite_nrm", rgh="cgranite_rgh",
                 tile=1.0 / 0.34, rgb=(0.220, 0.218, 0.210), rough=0.80),
    "Grass": dict(tex="grass_col", nrm="grass_nrm", rgh=None,
                  tile=1.0 / 0.22, rgb=(0.050, 0.110, 0.033), rough=0.95),
    "Terrain": dict(tex="grass_col", nrm="grass_nrm", rgh=None,
                    tile=1.0 / 0.22, rgb=(0.045, 0.050, 0.038), rough=0.95),
}
# Roof membranes: the client's own linear albedos, straight out of the facade/
# roof shader's membrane branches (materials.js:1464-1500). These are FINAL
# linear colours -- that branch is not run through the wall's pow(1.22)*0.88
# calibration -- so silver sits at 0.54, not at the old 0.04 slab.
#   silver  materials.js:1474 rSil 0.5-0.585, mixed about its mid 0.5425
#   tar     materials.js:1486 0.085-0.12
#   gravel  materials.js:1489 0.28-0.39
#   pavers  materials.js:1461 0.42-0.52
#   epdm    materials.js:1500 0.24-0.30 (grey EPDM, shader kindR >= 0.85)
#   sedum   materials.js:1446 g1/g2/g3 planted roof (roofKind bit 7)
#   slate   materials.js:1434 mansard / roofKind 3 courses (0.14-0.24)
#   copper  materials.js:1409 CR24 verdigris patina
ROOF = dict(tile=4.55)      # gravel/ballast repeat, only used for roof UVs
ROOF_MEMBRANES = {
    "silver": dict(rgb=(0.5425, 0.535, 0.5075), rough=0.64),
    "tar":    dict(rgb=(0.102, 0.100, 0.104), rough=0.70),
    "gravel": dict(rgb=(0.335, 0.310, 0.272), rough=0.98),
    "pavers": dict(rgb=(0.470, 0.4525, 0.424), rough=0.90),
    "epdm":   dict(rgb=(0.265, 0.270, 0.2775), rough=0.85),
    "sedum":  dict(rgb=(0.280, 0.300, 0.145), rough=0.97),
    "slate":  dict(rgb=(0.170, 0.180, 0.200), rough=0.75),
    "copper": dict(rgb=(0.200, 0.300, 0.260), rough=0.78),
}

# style -> wall family, exactly the branch chain at materials.js:2610-2624
# (the tile facade shader's Poly Haven wall tiles), with the same tile metres.
WALL_TILE = {
    "redbrick": 2.6,
    "brownbrick": 2.4,
    "whitebrick": 2.4,
    "stone": 3.4,
    "plaster": 3.0,
    "glass": 3.0,      # synthetic (no photo): curtain-wall panel
    "siding": 2.4,     # synthetic: FRAME_HOUSE vinyl lap
    "panel": 3.0,      # synthetic: CONDO_NEW panel / thin brick
}
WALL_TEXTURE = {
    "redbrick": "wall_redbrick",
    "brownbrick": "wall_brownbrick",
    "whitebrick": "wall_whitebrick",
    "stone": "wall_stone",
    "plaster": "wall_plaster",
}
# The client's per-family wall mean in LINEAR light, exactly the wallM constants
# at materials.js:2612-2622. The photo detail is divided by this (never by the
# texture's own mean), so the photo cannot amplify a dark channel.
WALL_REF = {
    "redbrick":   (0.126, 0.048, 0.017),
    "brownbrick": (0.500, 0.308, 0.158),
    "whitebrick": (0.304, 0.253, 0.184),
    "stone":      (0.571, 0.386, 0.221),
    "plaster":    (0.057, 0.063, 0.072),
}
# Every facade detail map holds the plain wall at this LINEAR value; the
# material's albedo `scale` is tint / WALL_LIN, so the wall lands exactly on the
# building's client-palette colour. (The v4 maps stored 0.65 as an sRGB code,
# i.e. 0.386 linear, but divided by 0.65: every wall rendered at 0.59x tint.)
WALL_LIN = 0.40
# Openings, sashes and signs are authored in absolute linear albedo and divided
# by the family's median tint (luminance x the luminance-normalised channel
# ratio), measured with tile_to_usd.building_tint over the 5,845 records of the
# 24-tile Harlem set, so on a typical wall of the family they come out at the
# client's own values whatever the wall colour.
FAMILY_TINT_RATIO = {
    "redbrick":   (1.27, 0.94, 0.80),
    "brownbrick": (1.27, 0.937, 0.831),
    "whitebrick": (1.032, 0.994, 0.967),
    "stone":      (1.241, 0.949, 0.791),
    "plaster":    (1.061, 0.992, 0.904),
}
FAMILY_TINT_LUM = {
    "redbrick": 0.324, "brownbrick": 0.338, "whitebrick": 0.460,
    "stone": 0.320, "plaster": 0.452, "glass": 0.209, "siding": 0.40,
    "panel": 0.40,
}
LUMA = np.array([0.2126, 0.7152, 0.0722])

# ---- atlas layout (see facade_layout)
ZONE_G, ZONE_M, ZONE_T = 2, 2, 1       # ground / mid (repeating chunk) / top floors
ZONE_ROWS = ZONE_G + ZONE_M + ZONE_T
PARAPET_BAND = 1.8                     # metres of plain wall over the top floor
FACADE_PX = (1024, 1024)               # (width, height)
STORE_PX = (1024, 512)
STORE_K = 6                            # storefront atlas bays (2-3 shops)
FACADE_VARIANTS = 3
# per-building variant weights = the client's per-building sash split
# (materials.js:2366-2369: white 50 %, factory black 30 %, stained wood 20 %)
VARIANT_WEIGHTS = (0.5, 0.3, 0.2)
STORE_VARIANTS = 2
# texture floor heights: the wall maps one texture floor per real floor, so the
# texture's floor height only sets the window proportion (<= 0.3 m off)
FLOOR_TEX_LADDER = (2.4, 3.0, 3.6, 4.2, 4.8, 5.4)
BLIND_FX = 0.03        # bay-local u the blind (party-wall) faces sample, bay 0
PLAIN_FX = 0.07        # bay-0 strip kept window-free with a FLAT normal
GLASS_PANE_LIN = 0.10  # curtain-wall pane value in its pattern map
GLASS_PANE_ROUGH = 0.05
SASH = ((0.66, 0.65, 0.60), (0.085, 0.085, 0.095), (0.22, 0.15, 0.10))
REPLACED_SASH = ((0.80, 0.795, 0.775), (0.52, 0.53, 0.545), (0.16, 0.145, 0.125))
GLASS_TINTS = ((0.64, 0.73, 0.78), (0.75, 0.78, 0.69), (0.70, 0.74, 0.77))
AC_TINTS = ((1.04, 1.03, 1.0), (0.94, 0.92, 0.84), (0.66, 0.67, 0.70))
# client/src/city/fasciaAtlas.js:78-85 (ground, ink): dark saturated grounds
# with pale inks, then the internally-lit white light-boxes
SIGN_GROUND = (("#8f1a1a", "#f6ecd2"), ("#12305e", "#ffffff"), ("#175733", "#eafff2"),
               ("#1a1a1e", "#ffd94a"), ("#6b1050", "#ffffff"), ("#8a5410", "#1a1410"),
               ("#0d4a56", "#ffffff"), ("#5a0f0f", "#f0dca8"), ("#233a1c", "#f4f0dc"),
               ("#2b2f36", "#7fd8ff"), ("#a8300f", "#fff2d8"), ("#0f3a2a", "#ffe9a8"))
SIGN_LIGHTBOX = (("#f2efe6", "#a01818"), ("#f4f2ea", "#123a70"), ("#f0eee4", "#1a5c2c"),
                 ("#eeece2", "#1c1c20"))
BULKHEAD = ((0.12, 0.04, 0.035), (0.05, 0.09, 0.06), (0.06, 0.06, 0.065),
            (0.32, 0.30, 0.27), (0.20, 0.20, 0.21))
# curtain-wall reflectivity families, materials.js:1306-1323:
# (name, cumulative share, diffuse albedo, F0, plate roughness, reflection tint)
GLASS_FAMILIES = (
    ("bronze", 0.30, (0.036, 0.028, 0.021), 0.26, 0.055, (1.06, 0.95, 0.80)),
    ("bluegreen", 0.62, (0.030, 0.052, 0.055), 0.15, 0.045, (0.82, 0.98, 1.02)),
    ("silver", 0.84, (0.052, 0.056, 0.062), 0.10, 0.038, (0.97, 0.99, 1.02)),
    ("gold", 1.00, (0.062, 0.050, 0.030), 0.30, 0.060, (1.10, 0.98, 0.74)),
)
AC_FAMILIES = {"redbrick", "brownbrick", "whitebrick", "siding"}   # style < 2.5 || siding
OFFICE_FAMILIES = {"plaster"}                                     # venetians, no shades
STONE_DRESSED = {"brownbrick", "whitebrick", "stone"}             # materials.js:3101

# Opening fractions inside one bay x one floor cell, and the drawing kind.
# materials.js:1605-1614: residential 0.20-0.80 x 0.30-0.88; glass 0.05-0.95
# x 0.08-0.96; FRAME_HOUSE 0.30-0.70 x 0.28-0.80; CONDO_NEW 0.10-0.90 x
# 0.16-0.94. The family only splits where the shader's own numbers split.
FACADE = {
    "redbrick":   dict(x0=0.20, x1=0.80, y0=0.30, y1=0.88, kind="masonry"),
    "brownbrick": dict(x0=0.20, x1=0.80, y0=0.30, y1=0.88, kind="masonry"),
    "whitebrick": dict(x0=0.20, x1=0.80, y0=0.30, y1=0.88, kind="masonry"),
    "stone":      dict(x0=0.20, x1=0.80, y0=0.30, y1=0.88, kind="masonry"),
    "plaster":    dict(x0=0.20, x1=0.80, y0=0.30, y1=0.88, kind="masonry"),
    "glass":      dict(x0=0.04, x1=0.96, y0=0.06, y1=0.94, kind="glass"),
    "siding":     dict(x0=0.30, x1=0.70, y0=0.28, y1=0.80, kind="siding"),
    "panel":      dict(x0=0.10, x1=0.90, y0=0.16, y1=0.94, kind="panel"),
}

_STATE = {"tex_dir": None, "src_dir": None, "manifest": None}


# ------------------------------------------------------------------ utilities
def srgb_to_linear(c):
    c = min(1.0, max(0.0, float(c)))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_mean(rgb_srgb):
    """Mean of an (H,W,3) 0..1 sRGB image in linear light."""
    lin = np.where(rgb_srgb <= 0.04045, rgb_srgb / 12.92,
                   ((np.clip(rgb_srgb, 0, 1) + 0.055) / 1.055) ** 2.4)
    return [float(v) for v in lin.reshape(-1, 3).mean(axis=0)]


def rel_prefix(tile_dir, tex_dir):
    """Asset prefix from a tile layer's directory to the shared texture folder."""
    return os.path.relpath(tex_dir, tile_dir).replace(os.sep, "/")


# ------------------------------------------------------------------- manifest
def _manifest_path(tex_dir):
    return os.path.join(tex_dir, "manifest.json")


def _load_manifest(tex_dir):
    p = _manifest_path(tex_dir)
    if not os.path.isfile(p):
        return {"version": MANIFEST_VERSION, "textures": {}, "facades": {}}
    with open(p, "r", encoding="utf-8") as f:
        m = json.load(f)
    m.setdefault("textures", {})
    m.setdefault("facades", {})
    return m

def _drop_generated(tex_dir, m):
    """Remove every map an older manifest version generated.

    The facade maps changed meaning (v5: zone atlases with normal and
    roughness/metallic maps), so an older image is not a valid texture. The
    source jpgs are kept: configure() re-registers them from the same files;
    the generated ground/roof maps are regenerated.
    """
    recs = list(m.get("facades", {}).values())
    recs += [r for r in m.get("textures", {}).values() if r.get("generated")]
    for rec in recs:
        p = os.path.join(tex_dir, rec.get("file", ""))
        if rec.get("file") and os.path.isfile(p):
            os.remove(p)


def flush():
    """Write the texture manifest (means, sizes, bytes).

    With `_STATE["merge"]` set (the parallel batch exporter) the write is a locked read-merge-write: entries another
    process added since this one loaded the manifest are kept, so concurrent workers never drop each other's maps.
    """
    if not _STATE["manifest"] or not _STATE["tex_dir"]:
        return
    m = _STATE["manifest"]
    path = _manifest_path(_STATE["tex_dir"])
    lock = None
    if _STATE.get("merge"):
        import fcntl
        lock = open(path + ".lock", "w")
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                disk = json.load(f)
            if disk.get("version") == m.get("version"):
                for table in ("textures", "facades"):
                    for k, v in disk.get(table, {}).items():
                        m[table].setdefault(k, v)
    total = sum(e.get("bytes", 0) for e in m["textures"].values())
    total += sum(e.get("bytes", 0) for e in m["facades"].values())
    m["totalBytes"] = total
    m["source"] = os.path.abspath(_STATE["src_dir"]) if _STATE["src_dir"] else ""
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=1, sort_keys=True)
    os.replace(tmp, path)
    if lock is not None:
        lock.close()


def _set_manifest(tex_dir, m):
    _STATE["manifest"] = m
    _STATE["tex_dir"] = tex_dir


def configure(tex_dir=OUT_DIR, src_dir=SOURCE_DIR, log=print):
    """Point the module at one texture folder; converts any missing source jpg."""
    if _STATE["tex_dir"] == tex_dir and _STATE["manifest"] is not None:
        return _STATE["manifest"]
    os.makedirs(tex_dir, exist_ok=True)
    m = _load_manifest(tex_dir)
    if m.get("version") != MANIFEST_VERSION:
        _drop_generated(tex_dir, m)
        m = {"version": MANIFEST_VERSION, "textures": {}, "facades": {}}
    _set_manifest(tex_dir, m)
    _STATE["src_dir"] = src_dir
    made = 0
    for name, (fname, colour) in SOURCE_TEXTURES.items():
        dst = os.path.join(tex_dir, fname)
        rec = m["textures"].get(name)
        if os.path.isfile(dst) and rec and rec.get("file") == fname:
            continue
        src = os.path.join(src_dir, fname)
        if not os.path.isfile(src):
            raise SystemExit(f"usd_tex: missing source texture {src}")
        im = Image.open(src).convert("RGB")
        w, h = im.size
        sc = min(1.0, TEXTURE_MAX / max(w, h))
        if sc < 1.0:
            im = im.resize((max(1, int(round(w * sc))), max(1, int(round(h * sc)))),
                           Image.LANCZOS)
        space = "sRGB" if colour else "raw"
        # no optimize=True: libjpeg's optimiser pass aborts on some of the 4096px
        # normal maps in this environment ("broken data stream when writing")
        im.save(dst, "JPEG", quality=SOURCE_QUALITY[space],
                subsampling=2 if colour else 0)
        arr = np.asarray(im, dtype=np.float64) / 255.0
        m["textures"][name] = {
            "file": fname,
            "size": [int(im.size[0]), int(im.size[1])],
            "space": space,
            "bytes": os.path.getsize(dst),
            "meanLinear": _linear_mean(arr),
            "meanChannel": [float(v) for v in arr.reshape(-1, 3).mean(axis=0)],
        }
        made += 1
    if made:
        log(f"textures   : converted {made} source jpg -> {tex_dir}")
    made = _ensure_generated_ground(tex_dir, m)
    if made:
        log(f"textures   : generated {made} sidewalk/roof maps -> {tex_dir}")
    flush()
    return m


# ------------------------------------------------------------------- textures
_SRC_CACHE = {}


def source_array(name):
    """Downscaled source jpg as an (H,W,3) float 0..1 array (row 0 = image top)."""
    arr = _SRC_CACHE.get(name)
    if arr is not None:
        return arr
    rec = _STATE["manifest"]["textures"].get(name)
    if rec is None:
        raise SystemExit(f"usd_tex: texture {name} not converted")
    im = Image.open(os.path.join(_STATE["tex_dir"], rec["file"])).convert("RGB")
    arr = np.asarray(im, dtype=np.float64) / 255.0
    _SRC_CACHE[name] = arr
    return arr


def _sample_wrap(img, uu, vv):
    """Bilinear sample with repeating wrap; uu/vv are in texture repeats."""
    h, w = img.shape[:2]
    x = np.asarray(uu, dtype=np.float64) * w - 0.5
    y = np.asarray(vv, dtype=np.float64) * h - 0.5
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = (x - x0)[..., None]
    fy = (y - y0)[..., None]
    x0 %= w
    y0 %= h
    x1 = (x0 + 1) % w
    y1 = (y0 + 1) % h
    a = img[y0, x0]
    b = img[y0, x1]
    c = img[y1, x0]
    d = img[y1, x1]
    return (a * (1.0 - fx) + b * fx) * (1.0 - fy) + (c * (1.0 - fx) + d * fx) * fy


def _save_jpeg(arr_srgb, path, quality=90, subsampling=0):
    a = np.clip(np.asarray(arr_srgb) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    tmp = "%s.%d.tmp" % (path, os.getpid())      # atomic: parallel exporters may generate the same map
    Image.fromarray(a, "RGB").save(tmp, "JPEG", quality=quality, subsampling=subsampling)
    os.replace(tmp, path)


def _srgb_to_linear_arr(a):
    a = np.clip(a, 0.0, 1.0)
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb_arr(a):
    a = np.clip(a, 0.0, 1.0)
    return np.where(a <= 0.0031308, a * 12.92, 1.055 * (a ** (1.0 / 2.4)) - 0.055)


def _smooth(e0, e1, x):
    """GLSL smoothstep (e0 > e1 gives the falling edge, as in the client)."""
    t = np.clip((np.asarray(x, dtype=np.float64) - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _mix(a, b, t):
    a = np.asarray(a, dtype=np.float64)
    return a + (np.asarray(b, dtype=np.float64) - a) * t


def _cal(c):
    """The client's final value calibration, pow(albedo, 1.22) * 0.88
    (materials.js:3341): its shader constants are pre-calibration."""
    return np.power(np.clip(np.asarray(c, dtype=np.float64), 0.0, None), 1.22) * 0.88


def _hex_lin(c):
    c = c.lstrip("#")
    return np.array([srgb_to_linear(int(c[i:i + 2], 16) / 255.0) for i in (0, 2, 4)])


def _family_tint(family):
    r = np.array(FAMILY_TINT_RATIO.get(family, (1.0, 1.0, 1.0)), dtype=np.float64)
    return FAMILY_TINT_LUM.get(family, 0.35) * r


def _det(family, rgb):
    """Absolute linear albedo -> the family's detail-map value (see WALL_LIN)."""
    return np.asarray(rgb, dtype=np.float64) * (WALL_LIN / _family_tint(family))


def _seed(*parts):
    return zlib.crc32("|".join(str(p) for p in parts).encode()) & 0x7FFFFFFF


def _h(*vals):
    """Deterministic 0..1 hash of integer/float keys."""
    h = 0x811C9DC5
    for v in vals:
        h = ((h ^ (int(round(float(v) * 1000.0)) & 0xFFFFFFFF)) * 0x01000193) & 0xFFFFFFFF
        h ^= h >> 15
        h = (h * 0x2C1B3C6D) & 0xFFFFFFFF
        h ^= h >> 12
    return h / 4294967296.0


def _hgrid(seed, a, b):
    """Vectorised 0..1 hash of two integer grids."""
    a = np.asarray(a, dtype=np.uint64)
    b = np.asarray(b, dtype=np.uint64)
    m = np.uint64(0xFFFFFFFF)
    h = (np.uint64(seed & 0xFFFFFFFF) * np.uint64(0x9E3779B1) + a * np.uint64(0x85EBCA77)
         + b * np.uint64(0xC2B2AE3D)) & m
    h ^= h >> np.uint64(15)
    h = (h * np.uint64(0x2C1B3C6D)) & m
    h ^= h >> np.uint64(12)
    h = (h * np.uint64(0x297A2D39)) & m
    h ^= h >> np.uint64(15)
    return h.astype(np.float64) / 4294967296.0


class _PNoise:
    """Value noise periodic over (Lx, Ly) metres, so an atlas wraps seamlessly.

    The facade noise period in v is the mid zone (ZONE_M floors) and every zone
    samples it at its own atlas height: the ground zone's top row, the mid
    chunk's two ends and the top row's bottom all meet the same noise values.
    """

    def __init__(self, Lx, Ly, seed):
        self.Lx, self.Ly, self.seed = float(Lx), float(Ly), int(seed)
        self._lat = {}

    def value(self, X, Y, cx, cy, salt=0):
        nx = max(1, int(round(self.Lx / cx)))
        ny = max(1, int(round(self.Ly / cy)))
        key = (nx, ny, salt)
        lat = self._lat.get(key)
        if lat is None:
            lat = np.random.default_rng((self.seed, salt, nx, ny)).random((ny, nx))
            self._lat[key] = lat
        x = (np.asarray(X, dtype=np.float64) / self.Lx % 1.0) * nx
        y = (np.asarray(Y, dtype=np.float64) / self.Ly % 1.0) * ny
        x0 = np.floor(x).astype(np.int64)
        y0 = np.floor(y).astype(np.int64)
        fx = x - x0
        fy = y - y0
        fx = fx * fx * (3.0 - 2.0 * fx)
        fy = fy * fy * (3.0 - 2.0 * fy)
        x0 %= nx
        y0 %= ny
        x1 = (x0 + 1) % nx
        y1 = (y0 + 1) % ny
        a, b = lat[y0, x0], lat[y0, x1]
        c, d = lat[y1, x0], lat[y1, x1]
        return (a * (1.0 - fx) + b * fx) * (1.0 - fy) + (c * (1.0 - fx) + d * fx) * fy

    def fbm(self, X, Y, cx, cy, octaves=3, salt=0):
        s, amp, tot = 0.0, 0.5, 0.0
        for o in range(octaves):
            s = s + amp * self.value(X, Y, cx / 2 ** o, cy / 2 ** o, salt * 31 + o)
            tot += amp
            amp *= 0.5
        return s / tot


def _blur3(a):
    """[1 2 1]/4 separable blur, wrapping in x (the atlas repeats in u)."""
    a = (np.roll(a, 1, 1) + 2.0 * a + np.roll(a, -1, 1)) * 0.25
    p = np.pad(a, ((1, 1), (0, 0)), mode="edge")
    return (p[:-2] + 2.0 * p[1:-1] + p[2:]) * 0.25


def _normal_map(h, dx, dy, relief=None, flat_cols=0, max_slope=3.5):
    """Height field (metres, row 0 = v 0) -> tangent-space normal in 0..1.

    OpenGL convention: +X = +u, +Y = +v (up the wall), +Z out of the surface.
    The steps are blurred over ~2-3 px so a reveal reads as a bevel, then the
    unblurred fine relief (masonry grain) is added; slopes are capped so a
    0.15 m reveal over one texel cannot become a horizontal normal.
    """
    hb = _blur3(_blur3(h))
    if relief is not None:
        hb = hb + relief
    gx = (np.roll(hb, -1, 1) - np.roll(hb, 1, 1)) / (2.0 * dx)
    p = np.pad(hb, ((1, 1), (0, 0)), mode="edge")
    gy = (p[2:] - p[:-2]) / (2.0 * dy)
    nx, ny = -gx, -gy
    k = np.minimum(1.0, max_slope / np.maximum(np.hypot(nx, ny), 1e-9))
    n = np.stack([nx * k, ny * k, np.ones_like(nx)], axis=-1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    if flat_cols:
        n[:, :flat_cols] = (0.0, 0.0, 1.0)
    return n * 0.5 + 0.5


def facade_layout(bayw, floorh):
    """Atlas geometry, all v in 0..1 of the texture (v 0 = bottom row).

    u: K bays (K ~ 12 m / bay, 3..7) side by side; the walls wrap in u.
    v: rows 0-1 ground zone (floors at the bottom of a wall, with the street
    grime gradient), rows 2-3 mid zone (repeated in 2-floor chunks up the
    shaft), row 4 top floor (roofline soot, lime, run-off under the cornice),
    then PARAPET_BAND metres of plain wall whose top is the coping line.
    The texture clamps in v: nothing ever samples across a zone boundary.
    """
    K = int(min(7, max(3, round(12.0 / bayw))))
    Hm = ZONE_ROWS * floorh + PARAPET_BAND
    return dict(K=K, bay_w=bayw, floor_h=floorh, height_m=Hm,
                floor_v=floorh / Hm, v_mid=ZONE_G * floorh / Hm,
                v_top=(ZONE_G + ZONE_M) * floorh / Hm,
                v_par=ZONE_ROWS * floorh / Hm, par_v=PARAPET_BAND / Hm,
                blind_u=BLIND_FX / K, G=ZONE_G, M=ZONE_M)


def store_layout(bayw, storeh):
    return dict(K=STORE_K, bay_w=bayw, store_h=storeh, blind_u=BLIND_FX / STORE_K)


def pick_variant(h):
    """0..1 hash -> facade variant with the client's sash-scheme weights."""
    acc = 0.0
    for i, w in enumerate(VARIANT_WEIGHTS):
        acc += w
        if h < acc:
            return i
    return len(VARIANT_WEIGHTS) - 1


def glass_family(h):
    """0..1 hash -> one of the client's curtain-wall reflectivity families."""
    for fam in GLASS_FAMILIES:
        if h < fam[1]:
            return fam
    return GLASS_FAMILIES[-1]


def _wall_base(family, fxw, fyw, bayw, floorh, seed):
    """Plain wall in LINEAR light around WALL_LIN, plus its relief (metres).

    fxw (W,) is the bay-local u, fyw (H,) the floor-local v. Photo families
    replicate the client's tamed grain (materials.js:2640-2666): the photo
    divided by its family's constant linear mean (materials.js:2612-2622),
    luminance clamped 0.55..1.7 and raised to 0.42, hue clamped 0.86..1.16 and
    mixed 30 % for brick (0 % stone), applied at 55 %; channel means are then
    neutralised. A WHOLE number of photo tiles per bay and per floor keeps every
    bay and floor line seamless. The relief is the grain's luminance taken as a
    height field (mortar dark = recessed), +-3.5 mm.
    """
    H, W = len(fyw), len(fxw)
    kind = FACADE[family]["kind"]
    rng = np.random.default_rng(seed)
    if family in WALL_TEXTURE:
        src = source_array(WALL_TEXTURE[family])
        tile = WALL_TILE[family]
        ru = max(1.0, round(bayw / tile))
        rv = max(1.0, round(floorh / tile))
        uu = np.broadcast_to((fxw * ru)[None, :], (H, W))
        vv = np.broadcast_to((1.0 - fyw * rv)[:, None], (H, W))
        lin = _srgb_to_linear_arr(_sample_wrap(src, uu, vv))
        rat = lin / np.maximum(np.array(WALL_REF[family]), 0.01)
        lum = rat @ LUMA
        lumc = np.power(np.clip(lum, 0.55, 1.7), 0.42)
        hue = np.clip(rat / np.maximum(lum, 0.05)[..., None], 0.86, 1.16)
        mixk = 0.0 if family in ("stone", "plaster") else 0.30
        det = lumc[..., None] * (1.0 + (hue - 1.0) * mixk)
        det = 1.0 + (det - 1.0) * 0.55
        relief = (lumc - lumc.mean()) * 0.0075
    elif kind == "siding":
        laps = max(1.0, round(floorh / 0.20))      # whole laps per floor: no seam
        lap = (fyw * laps) % 1.0                   # 0 at a board's butt
        tone = np.where(lap < 0.06, 0.78, 0.97 + 0.03 * lap)
        det = np.broadcast_to(tone[:, None, None], (H, W, 3)) * \
            (1.0 + rng.normal(0.0, 0.015, (H, W)))[..., None]
        relief = np.broadcast_to(((1.0 - lap) * 0.012)[:, None], (H, W)).copy()
    else:                                          # panel: rainscreen joints every bay/floor
        ju = np.minimum(fxw, 1.0 - fxw) * bayw
        jv = np.minimum(fyw, 1.0 - fyw) * floorh
        joint = (ju[None, :] < 0.012) | (jv[:, None] < 0.012)
        tone = np.where(joint, 0.76, 1.0) * (1.0 + 0.03 * (fyw[:, None] - 0.5))
        det = np.broadcast_to(tone[..., None], (H, W, 3)) * \
            (1.0 + rng.normal(0.0, 0.01, (H, W)))[..., None]
        relief = np.where(joint, -0.008, 0.0)
    det = np.asarray(det, dtype=np.float64)
    ch = np.maximum(det.reshape(-1, 3).mean(axis=0), 1e-4)
    return det / ch * WALL_LIN, np.asarray(relief, dtype=np.float64)


def _facade_maps(family, bayw, floorh, variant):
    """One facade atlas: (albedo LINEAR detail, normal 0..1, roughness/metal).

    The normal and roughness/metallic maps are a function of the BUCKET only
    (window geometry, AC units, replaced sashes, sill/lintel jitter all use
    bucket-seeded hashes), so the three albedo variants share them. The
    variant changes what the client varies per building: the sash scheme,
    the dressing states (shades, curtains, venetians), room brightness, glass
    tint, the panel tones, and the weathering strength.
    """
    spec = FACADE[family]
    kind = spec["kind"]
    lay = facade_layout(bayw, floorh)
    K, Hm = lay["K"], lay["height_m"]
    Lx = K * bayw
    W, H = FACADE_PX
    xm = (np.arange(W) + 0.5) / W * Lx
    ym = (np.arange(H) + 0.5) / H * Hm
    bay = np.minimum((xm // bayw).astype(np.int64), K - 1)
    fx = xm / bayw - bay
    row = np.minimum((ym // floorh).astype(np.int64), ZONE_ROWS)
    X, Y = xm[None, :], ym[:, None]
    yy = np.broadcast_to(Y, (H, W))
    bseed = _seed("fac", family, bayw, floorh)
    vseed = _seed("facv", family, bayw, floorh, variant)
    ws = (1.0, 1.25, 0.8)[variant % 3]              # weathering strength
    Ly = ZONE_M * floorh
    nz = _PNoise(Lx, Ly, vseed)
    nb = _PNoise(Lx, Ly, bseed)
    wall, relief = _wall_base(family, fx, (ym / floorh) % 1.0, bayw, floorh, bseed)

    # ---- wall weathering (materials.js:2582-2591, 2998-3032) -------------
    Mw = np.ones((H, W))
    Mw *= 1.0 + (nz.fbm(X, Y, 5.0, 4.0, 3, 1) - 0.5) * 0.12 * ws       # slow patina
    Mw *= 1.0 + (nz.value(X, Y, 1.4, 1.4, 2) - 0.5) * 0.14              # mottle
    Mw *= 1.0 - _smooth(0.55, 0.9, nz.fbm(X, Y, 3.0, 2.5, 3, 3)) * 0.16 * ws   # stains
    prow = np.where(row < ZONE_G, 0, np.where(row < ZONE_G + ZONE_M, 1, 2))
    pan = _hgrid(vseed, prow[:, None], (bay // 2)[None, :])             # repointed 2x2 panels
    Mw *= 0.88 + 0.24 * pan
    phue = _hgrid(vseed + 11, prow[:, None], (bay // 2)[None, :])
    Cw = 1.0 + (np.array([1.11, 0.93, 0.86]) - 1.0) * (_smooth(0.74, 0.98, phue) * 0.20)[..., None]
    bedge = np.minimum(fx, 1.0 - fx)                                    # pier-line drips
    Mw *= 1.0 - _smooth(0.16, 0.02, bedge)[None, :] * (0.5 + 0.5 * nz.value(X, Y, bayw, Ly, 4)) * 0.10 * ws
    Mw *= 1.0 - _smooth(0.62, 0.92, nz.value(X, Y, 0.35, Ly, 5)) * 0.10 * ws   # rain streaks
    # ground zone: street grime 9 m + traffic film 14 m (materials.js:3340,
    # 2914-2917) compressed onto the two ground floors so they fade out at the
    # zone top, splash and efflorescence at the base and the hard grade line
    # (2955-2965)
    Hg = ZONE_G * floorh
    g = (row < ZONE_G)[:, None]
    street = 0.24 * (1.0 - _smooth(0.0, 0.9 * Hg, yy))
    soot = _smooth(Hg, 0.0, yy) * (0.55 + 0.45 * nz.fbm(X, Y, 3.0, 8.0, 2, 6)) * 0.17
    splash = _smooth(1.35, 0.02, yy) * (0.45 + 0.55 * nz.fbm(X, Y, 1.4, 0.9, 2, 7)) * 0.26
    grade = _smooth(0.16, 0.0, yy) * 0.34
    Mw = np.where(g, Mw * (1 - street * ws) * (1 - soot * ws) * (1 - splash * ws) * (1 - grade), Mw)
    bloom = np.where(g, _smooth(0.55, 0.93, nb.value(X, Y, 0.8, 0.45, 8))
                     * _smooth(1.05, 0.12, yy) * _smooth(0.02, 0.22, yy), 0.0)
    # top floor + parapet band: soot pooling under the coping (2918-2925), lime
    # run-off (2893-2899), streaks hanging from the roofline
    top_row = (row == ZONE_ROWS - 1)[:, None]
    band = (row == ZONE_ROWS)[:, None]
    d_roof = ZONE_ROWS * floorh - yy
    d_top = Hm - yy
    parN = 0.4 + 0.6 * nz.value(X, Y, 0.6, Ly, 9)
    stkc = _smooth(0.55, 0.95, nz.value(X, Y, 0.25, Ly, 10))
    Mw = np.where(top_row, Mw * (1 - _smooth(2.3, 0.0, d_roof) * parN * 0.10 * ws)
                  * (1 - stkc * _smooth(1.8, 0.0, d_roof) * 0.15 * ws), Mw)
    lime = np.where(top_row, _smooth(0.6, 0.95, nz.value(X, Y, 0.35, Ly, 11))
                    * _smooth(0.15, 0.4, d_roof) * _smooth(1.8, 0.6, d_roof) * 0.45 * ws, 0.0)
    Mw = np.where(band, Mw * (1 - _smooth(2.3, 0.4, d_top) * _smooth(-0.1, 0.3, d_top) * parN * 0.2 * ws)
                  * (1 - stkc * 0.10 * ws) * (1 - _smooth(0.16, 0.06, d_top) * 0.3), Mw)
    Mw *= 1.0 + np.random.default_rng(vseed).normal(0.0, 0.02, (H, W))   # per-texel
    col = wall * Cw * Mw[..., None]
    col = col + (col * 0.55 + _det(family, (0.125, 0.121, 0.112)) - col) * (bloom * 0.5)[..., None]
    col = col + (col * 1.3 + _det(family, (0.05, 0.05, 0.05)) - col) * lime[..., None]
    wall_w = col.copy()
    hgt = np.zeros((H, W))
    rough = 0.88 + (nb.value(X, Y, 0.5, 0.5, 12) - 0.5) * 0.06 + bloom * 0.06
    metal = np.zeros((H, W))

    # ---- openings, one cell = one bay x one floor ----------------------------
    x0f, x1f, y0f, y1f = spec["x0"], spec["x1"], spec["y0"], spec["y1"]
    rec_d = 0.15 if kind == "masonry" else 0.08          # materials.js:2090 REC
    resi = family not in OFFICE_FAMILIES
    ac_ok = family in AC_FAMILIES
    stoned = family in STONE_DRESSED
    sash_c = _cal(SASH[variant % 3])
    sill_abs = _det(family, _cal(np.array([0.5, 0.47, 0.42]) * 1.06))
    lumw = FAMILY_TINT_LUM.get(family, 0.35)
    key_abs = _det(family, _cal(np.array([1.03, 1.0, 0.93]) * (0.40 + lumw * 0.38)))
    n_ac = n_shade = n_win = n_rep = 0
    for r in range(ZONE_ROWS):
        r0, r1 = np.searchsorted(ym, [r * floorh, (r + 1) * floorh])
        py = ym[r0:r1] - r * floorh
        for b in range(K):
            c0, c1 = np.searchsorted(xm, [b * bayw, (b + 1) * bayw])
            px = xm[c0:c1] - b * bayw
            PX, PY = np.meshgrid(px, py)
            AX, AY = PX + b * bayw, PY + r * floorh          # atlas metres (noise)
            fxc = PX / bayw
            room = b // 2
            kb, kv = (bseed, b, r), (vseed, b, r)
            krb, krv = (bseed, room, r), (vseed, room, r)
            C = col[r0:r1, c0:c1]
            Wc = wall_w[r0:r1, c0:c1]
            Hh = hgt[r0:r1, c0:c1]
            Rr = rough[r0:r1, c0:c1]
            Mm = metal[r0:r1, c0:c1]
            # sill and lintel each move +-2 cm per opening (materials.js:1638)
            ox0, ox1 = x0f * bayw, x1f * bayw
            oy0 = y0f * floorh + (_h(*kb, 1) - 0.5) * 0.04
            oy1 = y1f * floorh + (_h(*kb, 2) - 0.5) * 0.04
            Wp, Hp = ox1 - ox0, oy1 - oy0
            inside = (PX > ox0) & (PX < ox1) & (PY > oy0) & (PY < oy1)
            outside = ~inside
            pu, pv = PX - ox0, PY - oy0
            fxn = np.clip(pu / Wp, 0.0, 1.0)
            fyn = np.clip(pv / Hp, 0.0, 1.0)
            # -- rain wash and drip ends under the sill (2885-2891, 2968-2979)
            below = oy0 - PY
            sprof = _smooth(x0f - 0.04, x0f + 0.16, fxc) * _smooth(x1f + 0.04, x1f - 0.16, fxc)
            wash = sprof * _smooth(1.15, 0.02, below) * (below > 0) * \
                (0.4 + 0.6 * nz.value(AX, AY, 0.4, 1.0, 13)) * 0.2
            endp = np.clip(_smooth(0.20, 0.05, np.abs(fxc - x0f - 0.055))
                           + _smooth(0.20, 0.05, np.abs(fxc - x1f + 0.055)), 0.0, 1.0)
            dripe = endp * _smooth(1.45, 0.0, below) * (below > -0.04) * \
                (0.35 + 0.65 * nz.value(AX, AY, 0.25, 1.0, 14)) * 0.26
            m = (1.0 - wash * ws) * (1.0 - dripe * ws)
            C[outside] = C[outside] * m[outside][:, None]
            # -- AC sleeve rust run, ~17 % of residential openings (2980-2996)
            if resi and r * floorh + oy0 > 3.0 and _h(*kv, 3) < 0.17:
                acr = _h(*kv, 4)
                acx = x0f + 0.20 + 0.34 * ((acr * 37.0) % 1.0)
                acw = 0.055 + 0.035 * ((acr * 91.0) % 1.0)
                rust = _smooth(acw + 0.05, acw - 0.03, np.abs(fxc - acx)) * \
                    _smooth(1.45, 0.0, below) * (below > 0) * \
                    (0.4 + 0.6 * nz.value(AX, AY, 0.15, 0.6, 15)) * 0.62 * outside
                C[...] = C + (C * np.array([0.86, 0.52, 0.34]) - C) * rust[..., None]
            # -- sill, its lip shadow, lintel / keystone / brackets (3098-3116)
            sill = (PY >= oy0 - 0.07) & (PY < oy0) & (PX >= ox0 - 0.03) & (PX <= ox1 + 0.03)
            sill_col = 0.5 * sill_abs + 0.5 * Wc * 1.2
            C[sill] = sill_col[sill]
            Hh[sill] = 0.045
            Rr[sill] = 0.78
            lip = (PY >= oy0 - 0.11) & (PY < oy0 - 0.07) & (PX >= ox0 - 0.03) & (PX <= ox1 + 0.03)
            C[lip] *= 0.62
            if stoned:
                lint = (PY > oy1) & (PY <= oy1 + 0.10) & (PX >= ox0 - 0.04) & (PX <= ox1 + 0.04)
                C[lint] = (0.5 * C + 0.5 * key_abs)[lint]
                Hh[lint] = 0.012
                Rr[lint] = 0.75
                kw = (0.05 + np.maximum(PY - oy1, 0.0) / floorh * 0.35) * bayw
                keym = (PY > oy1) & (PY < oy1 + min(0.14 * floorh, 0.45)) & \
                    (np.abs(PX - 0.5 * (ox0 + ox1)) < kw)
                C[keym] = key_abs * (0.94 + 0.12 * _h(*kv, 5))
                Hh[keym] = 0.025
                Rr[keym] = 0.72
                brk = ((np.abs(fxc - x0f - 0.09) < 0.035) | (np.abs(fxc - x1f + 0.09) < 0.035)) & \
                    (PY >= oy0 - 0.35) & (PY < oy0 - 0.07)
                C[brk] *= np.array([0.58, 0.56, 0.55])
                Hh[brk] = 0.05
            else:
                hd = (PY > oy1) & (PY <= oy1 + 0.05) & (PX >= ox0 - 0.02) & (PX <= ox1 + 0.02)
                C[hd] *= 0.82
                Hh[hd] = 0.01
            # -- the opening: room, dressing, dirty tinted glass (2158-2283)
            n_win += 1
            idr, id2, id3 = _h(*krv, 6), _h(*krv, 7), _h(*krv, 8)
            day = 0.08 + 0.26 * idr
            pane = np.broadcast_to(np.array([0.60, 0.56, 0.50]) * (day + 0.02) * 0.55,
                                   C.shape) * (1.0 - 0.15 * fyn)[..., None]
            if resi:
                cw = id2 ** 2 * 0.42                       # curtains from the sides
                curt = ((fxn < cw) | (fxn > 1.0 - cw)).astype(np.float64)
                fab = _mix((0.72, 0.68, 0.6), (0.5, 0.55, 0.52), id3) * (day * 1.6 + 0.02)
                pane = _mix(pane, fab * (0.93 + 0.07 * np.sin(fxn * 19.0))[..., None], curt[..., None])
                dress = 0.72 * _h(*krv, 9) + 0.28 * _h(*kv, 10)
                if dress < 0.42 * (1.0, 1.15, 0.8)[variant % 3]:   # roller shade
                    n_shade += 1
                    shh = float(np.clip(0.12 + 0.85 * (0.74 * _h(*krv, 11) + 0.26 * _h(*kv, 12)), 0.05, 0.99))
                    fys = fyn + (fxn - 0.5) * (_h(*kv, 13) * 2.0 - 1.0) * 0.07   # crooked hem
                    shm = _smooth(1.0 - shh - 0.01, 1.0 - shh + 0.01, fys)
                    shc = _mix((0.80, 0.76, 0.68), (0.60, 0.59, 0.55), id2) * (day * 1.9 + 0.02)
                    pane = _mix(pane, shc * (0.93 + 0.07 * np.sin(fxn * 19.0))[..., None], shm[..., None])
            else:
                dress = 0.72 * _h(*krv, 9) + 0.28 * _h(*kv, 10)
                if dress < 0.6:                            # office venetians
                    n_shade += 1
                    blh = float(np.clip(0.18 + 0.82 * (0.62 * _h(vseed, r, 14) + 0.24 * _h(*krv, 15)
                                                       + 0.14 * _h(*kv, 16)), 0.05, 1.0))
                    blm = _smooth(1.0 - blh - 0.01, 1.0 - blh + 0.01, fyn)
                    slat = ((fyn * 16.0) % 1.0 < 0.72).astype(np.float64)
                    blc = np.array([0.72, 0.73, 0.71]) * (0.55 + 0.45 * slat)[..., None] * (day * 1.7 + 0.02)
                    pane = _mix(pane, blc, blm[..., None])
            gt = GLASS_TINTS[int(_h(*kv, 17) * 3) % 3]
            gtint = _mix((0.71, 0.78, 0.75), gt, 0.55) * 0.86
            film = _mix((0.05, 0.06, 0.068), (0.105, 0.12, 0.128), nz.value(AX, AY, 0.3, 0.3, 18)[..., None])
            grime = 0.3 + 0.15 * nb.value(AX, AY, 0.5, 0.4, 19) + _smooth(0.25, 0.0, fyn) * 0.2
            pane = pane * gtint * (1.0 - grime[..., None]) + film * grime[..., None]
            pane = pane * (1.0 + (_h(*krv, 20) - 0.5) * 0.34 + (_h(vseed, r, 21) - 0.5) * 0.16
                           + (_h(*kv, 22) - 0.5) * 0.14)
            pane = pane * (1.0 + (_mix((1.07, 1.0, 0.92), (0.92, 0.99, 1.09), _h(*krv, 23)) - 1.0) * 0.4)
            pane = pane * (1.0 - 0.24 * _smooth(0.62, 0.98, fyn))[..., None]       # lintel recess
            pane = pane * np.where(PY > oy1 - 0.14 * floorh, 0.62, 1.0)[..., None]  # head shadow
            edge = ((fxc < x0f + 0.08) | (fxc > x1f - 0.08)).astype(np.float64)
            pane = pane * (1.0 - edge * 0.2)[..., None]
            pd = _det(family, _cal(pane))
            C[inside] = pd[inside]
            Hh[inside] = -rec_d
            prgh = 0.08 + 0.07 * nb.value(AX, AY, 0.4, 0.4, 24) + (_h(*kb, 25) - 0.5) * 0.06 \
                + _smooth(0.25, 0.0, fyn) * 0.05
            Rr[inside] = np.clip(prgh, 0.06, 0.2)[inside]
            Mm[inside] = 0.0
            # -- sash: perimeter stiles + meeting rail; replaced units (2360-2398)
            hr = _h(*kb, 27)
            rep = (_h(*krb, 26) < 0.12 and hr < 0.62) or hr < 0.022
            stile = 0.085 if rep else 0.055
            de = np.minimum(np.minimum(pu, Wp - pu), np.minimum(pv, Hp - pv))
            rail = np.abs(pv - (0.5 if rep else 0.53) * Hp) < (0.035 if rep else 0.025)
            sashm = inside & ((de < stile) | rail)
            if rep:
                n_rep += 1
                rc = _h(*kb, 28)
                ri = 0 if rc < 0.62 else 1 if rc < 0.86 else 2
                sc = _cal(REPLACED_SASH[ri])
                s_r, s_m = ((0.45, 0.0), (0.35, 0.7), (0.40, 0.5))[ri]
            else:
                sc = sash_c * (1.0 + (_h(*kv, 29) - 0.5) * 0.26)
                s_r, s_m = 0.38, 0.0
            C[sashm] = _det(family, sc)
            Hh[sashm] = -rec_d + 0.035
            Rr[sashm] = s_r
            Mm[sashm] = s_m
            # -- reveal faces seen head-on: jambs 0.66x, soffit 0.40x the wall,
            # the sill face lit stone (materials.js:2459-2473)
            jamb = inside & ((pu < 0.035) | (Wp - pu < 0.035))
            head = inside & (Hp - pv < 0.05)
            sillf = inside & (pv < 0.02)
            C[jamb] = (Wc * 0.66)[jamb]
            C[head] = (Wc * 0.40)[head]
            C[sillf] = (sill_col * 0.9)[sillf]
            rev = jamb | head | sillf
            Hh[rev] = -rec_d * 0.45
            Rr[rev] = 0.85
            Mm[rev] = 0.0
            # -- window AC unit: 26 % of cells, clustered by flat, hard against a
            # jamb, three colours (materials.js:2531-2573); above the first floor
            acr = 0.45 * _h(*kb, 30) + 0.55 * _h(*krb, 31)
            if ac_ok and r * floorh + oy0 > 3.2 and acr < 0.26:
                n_ac += 1
                acw2 = (0.10 + 0.05 * _h(*kb, 32)) * bayw
                acx = (ox0 + acw2 + 0.03 * bayw) if _h(*kb, 33) < 0.5 else (ox1 - acw2 - 0.03 * bayw)
                ach = 0.40 + 0.12 * _h(*kb, 34)
                acm = inside & (np.abs(PX - acx) < acw2) & (pv > 0.02) & (pv < 0.02 + ach)
                at = _h(*kb, 35)
                tint = AC_TINTS[0 if at < 0.5 else 1 if at < 0.78 else 2]
                slat = 0.82 + 0.26 * np.sin(PY / floorh * 92.0)
                acc = _det(family, _cal(np.array([0.60, 0.61, 0.60]) * tint * slat[..., None]))
                C[acm] = acc[acm]
                Hh[acm] = (0.25 + 0.004 * np.sin(PY / floorh * 92.0))[acm]
                Rr[acm] = 0.55
                Mm[acm] = 0.15

    # bay 0's plain strip: blind faces and cornice soffits sample it with a
    # constant u, so it carries the zone weathering but no window and no relief
    pc = max(2, int(round(PLAIN_FX * bayw / Lx * W)))
    col[:, :pc] = wall_w[:, :pc]
    hgt[:, :pc] = 0.0
    rough[:, :pc] = 0.88
    metal[:, :pc] = 0.0
    relief = np.where(hgt == 0.0, relief, 0.0)
    nrm = _normal_map(hgt, Lx / W, Hm / H, relief=relief, flat_cols=pc)
    rm = np.stack([np.clip(rough, 0.0, 1.0), np.clip(metal, 0.0, 1.0), np.zeros((H, W))], axis=-1)
    stats = dict(windows=n_win, shades=n_shade, ac=n_ac, replaced=n_rep,
                 wall_lin=[float(v) for v in wall_w[:, :pc].reshape(-1, 3).mean(axis=0)])
    return np.clip(col, 0.0, 1.0), nrm, rm, stats


def _glass_maps(bayw, floorh):
    """Curtain wall atlas (styles 3/11): a PATTERN around GLASS_PANE_LIN.

    The material rescales it to the building's reflectivity family albedo
    (materials.js:3284-3292 keeps the pattern as a relative modulation of
    famAlb): pane 1.0 with per-pane spread and office venetians, aluminium
    mullions at each bay edge with the fin's cast shadow (2474-2497), a
    spandrel band at each floor line (3206-3216; style 11's FD14 band), a
    mid-bay sub-mullion on wide bays, a spandrel panel over the parapet band.
    """
    lay = facade_layout(bayw, floorh)
    K, Hm = lay["K"], lay["height_m"]
    Lx = K * bayw
    W, H = FACADE_PX
    xm = (np.arange(W) + 0.5) / W * Lx
    ym = (np.arange(H) + 0.5) / H * Hm
    bay = np.minimum((xm // bayw).astype(np.int64), K - 1)
    fx = xm / bayw - bay
    row = np.minimum((ym // floorh).astype(np.int64), ZONE_ROWS)
    fy = np.where(row < ZONE_ROWS, ym / floorh - row, 0.5)
    bseed = _seed("gls", bayw, floorh)
    nb = _PNoise(Lx, ZONE_M * floorh, bseed)
    X, Y = xm[None, :], ym[:, None]
    pat = np.ones((H, W))
    hgt = np.full((H, W), -0.045)
    rough = np.full((H, W), GLASS_PANE_ROUGH)
    metal = np.zeros((H, W))
    for r in range(ZONE_ROWS):
        r0, r1 = np.searchsorted(ym, [r * floorh, (r + 1) * floorh])
        fyc = fy[r0:r1][:, None]
        for b in range(K):
            c0, c1 = np.searchsorted(xm, [b * bayw, (b + 1) * bayw])
            P = pat[r0:r1, c0:c1]
            P *= 1.0 + (_h(bseed, b, r, 1) - 0.5) * 0.2
            if _h(bseed, b // 2, r, 5) < 0.6:              # venetians, dropped per floor
                blh = 0.18 + 0.82 * (0.62 * _h(bseed, r, 2) + 0.24 * _h(bseed, b // 2, r, 3)
                                     + 0.14 * _h(bseed, b, r, 4))
                pv = np.clip((fyc - 0.22) / 0.73, 0.0, 1.0)
                blm = _smooth(1.0 - blh - 0.01, 1.0 - blh + 0.01, pv)
                slat = ((pv * 16.0) % 1.0 < 0.72)
                P[...] = _mix(P, 2.6 * (0.55 + 0.45 * slat), np.broadcast_to(blm, P.shape))
            rough[r0:r1, c0:c1] = GLASS_PANE_ROUGH * (0.8 + 0.4 * _h(bseed, b, r, 6))
    mw = min(0.045, 0.07 / bayw)
    mull = (fx < mw) | (fx > 1.0 - mw)
    cast = (fx >= mw) & (fx < mw + 0.03)
    sub = (bayw >= 2.6) & (np.abs(fx - 0.5) < 0.02 / bayw)
    span = (fy >= 0.05) & (fy < 0.22)
    trans = (fy < 0.05) | (fy > 0.97)
    bandr = row == ZONE_ROWS
    pat[:, cast] *= 0.78
    pat[span | bandr, :] = 2.4 * (1.0 + (nb.value(X, Y, 1.0, 0.5, 7) - 0.5) * 0.08)[span | bandr, :]
    hgt[span | bandr, :] = -0.02
    rough[span | bandr, :] = 0.40
    for m_, h_ in ((sub[None, :] & ~(span | bandr)[:, None], -0.01),
                   (trans[:, None] & ~bandr[:, None] & np.ones((1, W), bool), 0.0),
                   (np.broadcast_to(mull[None, :], (H, W)), 0.0)):
        pat[m_] = 2.0
        hgt[m_] = h_
        rough[m_] = 0.35
        metal[m_] = 0.85
    yy = np.broadcast_to(Y, (H, W))
    pat *= 1.0 - _smooth(ZONE_G * floorh, 0.0, yy) * 0.10 * (row < ZONE_G)[:, None]
    pat *= 1.0 + np.random.default_rng(bseed).normal(0.0, 0.015, (H, W))
    pc = max(2, int(round(PLAIN_FX * bayw / Lx * W)))
    col = np.repeat((pat * GLASS_PANE_LIN)[..., None], 3, axis=-1)
    nrm = _normal_map(hgt, Lx / W, Hm / H, flat_cols=pc)
    rm = np.stack([np.clip(rough, 0.0, 1.0), metal, np.zeros((H, W))], axis=-1)
    return np.clip(col, 0.0, 1.0), nrm, rm, dict(pane=GLASS_PANE_LIN)


def _glyphs(rng, n):
    """n pseudo-letters as 5x3 bitmaps (a filled stem keeps each one a glyph)."""
    g = rng.random((n, 5, 3)) < 0.5
    stem = rng.integers(0, 3, n)
    g[np.arange(n), :, stem] = True
    return g


def _store_maps(family, bayw, storeh, variant):
    """Storefront atlas: STORE_K bays x one storey, 2-3 shops.

    Per shop (materials.js:1731-1818, 1955-1990; fasciaAtlas.js): a sign band
    over the top 22 % (`band = storeH * 0.78`) in one of the client's 16
    ground/ink pairs with pseudo-lettering, the dark drip line under the
    fascia, glazed bays with a stocked interior seen through dirty glass, a
    door bay, transom bar and mullions, a painted bulkhead, roll-down grilles
    on ~22 % of bays (horizontal 5.9 cm slats, galvanised greys, the odd tag),
    masonry piers between shops, splash and grade grime at the pavement.
    Shop widths, door bays, grilles and frame/sign types are bucket-level (so
    the normal and roughness/metallic maps are shared); the colours are the
    variant's.
    """
    fam = "stone" if family == "glass" else family
    K = STORE_K
    Lx = K * bayw
    Hm = storeh
    W, H = STORE_PX
    xm = (np.arange(W) + 0.5) / W * Lx
    ym = (np.arange(H) + 0.5) / H * Hm
    bay = np.minimum((xm // bayw).astype(np.int64), K - 1)
    fx = xm / bayw - bay
    X, Y = xm[None, :], ym[:, None]
    yy = np.broadcast_to(Y, (H, W))
    V = (ym / Hm)[:, None]
    bseed = _seed("sf", family, bayw, storeh)
    vseed = _seed("sfv", family, bayw, storeh, variant)
    nz = _PNoise(Lx, Hm, vseed)
    wall, relief = _wall_base(fam, fx, (ym / storeh) % 1.0, bayw, storeh, bseed)
    wall = wall * (1.0 + (nz.value(X, Y, 1.4, 1.4, 2) - 0.5) * 0.14)[..., None]
    col = wall.copy()
    hgt = np.zeros((H, W))
    rough = np.full((H, W), 0.88)
    metal = np.zeros((H, W))
    parts = ((3, 3), (2, 2, 2), (2, 1, 3))[int(_h(bseed, 1) * 3) % 3]
    pier = 0.22
    b0 = 0
    for s, nbays in enumerate(parts):
        xa, xb = b0 * bayw, (b0 + nbays) * bayw
        c0, c1 = np.searchsorted(xm, [xa, xb])
        PX = xm[c0:c1][None, :]
        XS = X[:, c0:c1]
        C = col[:, c0:c1]
        Hh, Rr, Mm = hgt[:, c0:c1], rough[:, c0:c1], metal[:, c0:c1]
        inner = (PX > xa + pier) & (PX < xb - pier)
        innerV = np.broadcast_to(inner, (H, c1 - c0))
        # -- sign band: fascia frame + plate + lettering
        lb = _h(bseed, s, 3) < 0.25
        pal = SIGN_LIGHTBOX if lb else SIGN_GROUND
        gnd, ink = (_hex_lin(c) for c in pal[int(_h(vseed, s, 2) * len(pal)) % len(pal)])
        fascia = innerV & (V >= 0.80)
        plate = fascia & (V > 0.82) & (V < 0.975) & (PX > xa + pier + 0.05) & (PX < xb - pier - 0.05)
        C[fascia] = _det(fam, gnd * 0.55)
        C[plate] = _det(fam, gnd)
        Hh[fascia] = 0.06
        Hh[plate] = 0.10
        Rr[fascia] = 0.5
        Rr[plate] = 0.30 if lb else 0.52
        pw = (xb - xa) - 2 * pier - 0.10
        ph = 0.155 * Hm
        cap = 0.48 * ph
        gw, gs = 0.62 * cap, 0.22 * cap
        n = max(1, int(pw * (0.55 + 0.30 * _h(vseed, s, 4)) / (gw + gs)))
        tw = n * (gw + gs) - gs
        tx = PX - (0.5 * (xa + xb) - 0.5 * tw)
        ty = (V * Hm) - (0.8975 * Hm - 0.5 * cap)
        gi = np.floor(tx / (gw + gs)).astype(np.int64)
        lx = tx - gi * (gw + gs)
        okc = (gi >= 0) & (gi < n) & (lx < gw)
        oky = (ty >= 0) & (ty < cap)
        cc = np.clip((lx / gw * 3).astype(np.int64), 0, 2)
        rr = np.clip(4 - (ty / cap * 5).astype(np.int64), 0, 4)
        gl = _glyphs(np.random.default_rng(vseed + s), n)
        bit = gl[np.clip(gi, 0, n - 1), rr, cc] & okc & oky & plate
        C[bit] = _det(fam, ink)
        Hh[bit] = 0.105
        drip = innerV & (V >= 0.78) & (V < 0.80)
        C[drip] *= 0.45
        Hh[drip] = -0.02
        # -- frames: aluminium (30 %) or dark painted, per shop
        alu = _h(bseed, s, 5) < 0.3
        fcol = _cal((0.30, 0.31, 0.32)) if alu else \
            _cal((0.035, 0.03, 0.025) if _h(vseed, s, 9) < 0.6 else (0.014, 0.014, 0.016))
        f_r, f_m = (0.35, 0.8) if alu else (0.40, 0.3)
        bulk = _cal(BULKHEAD[int(_h(vseed, s, 6) * len(BULKHEAD)) % len(BULKHEAD)])
        door_bay = b0 + int(_h(bseed, s, 7) * nbays) % nbays
        for bb in range(b0, b0 + nbays):
            xc0, xc1 = bb * bayw, (bb + 1) * bayw
            inb = innerV & (PX >= xc0) & (PX < xc1)
            glaz = inb & (V > 0.14) & (V < 0.78)
            door = None
            if bb == door_bay:
                dcx = 0.5 * (max(xc0, xa + pier) + min(xc1, xb - pier))
                door = inb & (np.abs(PX - dcx) < 0.5) & (V < 0.70)
                glaz = glaz | door
            gate = _h(vseed, bb, 8)
            # interior: shop wall + stocked shelves (goods hash per row/col)
            shop_w = _mix((0.55, 0.52, 0.48), (0.66, 0.64, 0.6), gate)
            qy = np.clip((V - 0.14) / 0.64, 0.0, 0.999)
            qx = np.clip((PX - xc0) / bayw, 0.0, 0.999)
            g_row = np.broadcast_to(np.floor(qy * 5.0), inb.shape).astype(np.int64)
            g_col = np.broadcast_to(np.floor(qx * 12.0), inb.shape).astype(np.int64)
            goods = 0.20 + 0.34 * np.stack([_hgrid(vseed + bb * 3 + k, g_row, g_col) for k in range(3)], -1)
            goods = _mix(goods.mean(axis=-1, keepdims=True), goods, 0.55)
            shelf = np.broadcast_to(((qy * 5.0) % 1.0 > 0.82), inb.shape)[..., None]
            stocked = _mix(_mix(shop_w * 0.7, goods, 0.6), shop_w * 0.45, shelf)
            room = stocked * (0.22 + 0.03) * (1.0 - 0.3 * qy)[..., None]
            films = 0.12 + nz.value(XS, Y, 0.3, 0.5, 10) * 0.1
            glass = _mix(room * np.array([0.8, 0.83, 0.81]), np.array([0.08, 0.09, 0.095]), films[..., None])
            C[glaz] = _det(fam, _cal(glass))[glaz]
            Hh[glaz] = -0.10
            Rr[glaz] = (0.10 + films * 0.3)[glaz]
            Mm[glaz] = 0.0
            # bulkhead with its ledge
            bk = inb & (V <= 0.14)
            if door is not None:
                bk = bk & ~door
            C[bk] = _det(fam, bulk)
            Hh[bk] = 0.0
            Rr[bk] = 0.5
            ledge = bk & (V > 0.125)
            C[ledge] = _det(fam, bulk * 1.25)
            Hh[ledge] = 0.03
            # transom bar, mullions at the bay ends, frame round the glazing
            fr = (glaz & (V > 0.70) & (V < 0.725)) | \
                 (inb & (V > 0.13) & (V < 0.80) & ((np.abs(PX - xc0) < 0.03) | (np.abs(PX - xc1) < 0.03))) | \
                 (glaz & ((V < 0.155) | (V > 0.765)))
            if door is not None:
                dl = door & ((np.abs(PX - dcx) > 0.44) | (V > 0.68)
                             | (np.abs(PX - dcx) < 0.025)
                             | ((V * Hm > 0.98) & (V * Hm < 1.06)))
                fr = fr | dl
                Hh[door & ~dl] = -0.12
            C[fr] = _det(fam, fcol)
            Hh[fr] = -0.04
            Rr[fr] = f_r
            Mm[fr] = f_m
            # roll-down grille (bucket-level gate, ~22 % of bays)
            if _h(bseed, bb, 11) < 0.22:
                sh = inb & (V < 0.78)
                rib = (((V * Hm * 17.0) % 1.0) > 0.5).astype(np.float64)
                tone = 0.30 + 0.34 * _h(vseed, bb, 12)
                gc = np.array([tone, tone, tone]) if _h(vseed, bb, 13) < 0.62 else \
                    np.array([tone * 1.06, tone * 0.99, tone * 0.90])
                gcol = gc * (0.80 + 0.30 * rib)[..., None]
                gcol = gcol * (1.0 - 0.58 * _smooth(0.66, 0.76, V))[..., None]     # hood box shade
                if _h(vseed, bb, 14) < 0.34:                                      # a tag
                    tag = _smooth(0.55, 0.9, nz.value(XS, Y, 0.35, 0.3, 15 + bb))
                    gcol = _mix(gcol, np.array([0.12, 0.10, 0.16]), (tag * 0.55)[..., None])
                gcol = np.broadcast_to(gcol, C.shape)
                C[sh] = _det(fam, _cal(gcol))[sh]
                Hh[sh] = np.broadcast_to(-0.06 + 0.004 * rib, sh.shape)[sh]
                Rr[sh] = 0.5
                Mm[sh] = 0.75
        # drip streaks under the fascia onto the glass / grille (E10)
        stk = _smooth(0.55, 0.9, nz.value(XS, Y, 0.12, Hm, 16))
        dr = stk * _smooth(0.55, 0.78, V) * (V < 0.78) * innerV * 0.25
        C[...] = C * (1.0 - dr)[..., None]
        b0 += nbays
    # pavement contact: splash and the grade line (materials.js:2955-2965)
    splash = _smooth(1.35, 0.02, yy) * (0.45 + 0.55 * nz.fbm(X, Y, 1.4, 0.9, 2, 7)) * 0.26
    grade = _smooth(0.16, 0.0, yy) * 0.34
    col *= ((1.0 - splash) * (1.0 - grade) * (1.0 + np.random.default_rng(vseed).normal(0.0, 0.02, (H, W))))[..., None]
    pc = max(2, int(round(PLAIN_FX * bayw / Lx * W)))
    relief = np.where(hgt == 0.0, relief, 0.0)
    nrm = _normal_map(hgt, Lx / W, Hm / H, relief=relief, flat_cols=pc)
    rm = np.stack([np.clip(rough, 0.0, 1.0), np.clip(metal, 0.0, 1.0), np.zeros((H, W))], axis=-1)
    return np.clip(col, 0.0, 1.0), nrm, rm, dict(shops=len(parts))


def _roof_detail():
    """Neutral roof weathering detail (mean ~0.5 linear) for the membranes.

    The client paints its membranes procedurally (materials.js:1408-1500):
    soft weathering blotches, roll seams and granule noise; ROOF['tile'] is
    4.55 m, so five 0.91 m rolls repeat seamlessly.
    """
    W = H = 1024
    L = ROOF["tile"]
    xm = (np.arange(W) + 0.5) / W * L
    X, Y = xm[None, :], xm[:, None]
    nz = _PNoise(L, L, 4242)
    d = 1.0 + (nz.fbm(X, Y, 2.2, 2.2, 3, 1) - 0.5) * 0.22
    d = d * (1.0 - _smooth(0.6, 0.85, nz.fbm(X, Y, 1.2, 1.2, 3, 2)) * 0.12)
    seam = np.minimum((xm / 0.91) % 1.0, 1.0 - (xm / 0.91) % 1.0) * 0.91
    d = d * (1.0 - _smooth(0.03, 0.0, seam)[None, :] * 0.08)
    d = d * (1.0 + np.random.default_rng(7).normal(0.0, 0.04, (H, W)))
    return np.repeat(np.clip(d * 0.5, 0.0, 1.0)[..., None], 3, axis=-1)


def _sidewalk_maps():
    """One 4x4 panel of 5 ft flags (materials.js:4404-4455, 5354-5400).

    Each flag samples the concrete photo at its own random offset (the client's
    per-flag scan patch) and takes its own pour tone (0.925 + 0.13 slab) and
    warm/cool cast; ~7 % are fresh replacements. The tooled joints are 1 cm
    grit-packed grooves (x0.54) with a lighter trowelled bevel, the panel edge
    is the 20 ft bitumen expansion joint. Normal: grooves 6 mm deep, the
    edger's radius, and a small per-flag settle tilt, whiteout-blended over
    the concrete photo's own normal. Roughness 0.86 + 0.08 slab, joints 0.95.
    """
    W = H = 1024
    L = SIDEWALK_TILE
    xm = (np.arange(W) + 0.5) / W * L
    X = np.broadcast_to(xm[None, :], (H, W))
    Y = np.broadcast_to(xm[:, None], (H, W))
    fi = np.floor(X / FLAG_M).astype(np.int64)
    fj = np.floor(Y / FLAG_M).astype(np.int64)
    slab = _hgrid(31, fi, fj)
    ox, oy = _hgrid(37, fi, fj), _hgrid(41, fi, fj)
    src = source_array("concrete_col")
    srcn = source_array("concrete_nrm")
    ct = 1.0 / 0.34                                   # the photo's own repeat (m)
    # source row 0 is the image TOP: sample at -v so +v stays image-up and the
    # photo normal's green channel keeps meaning +v
    uu, vv = X / ct + ox, -(Y / ct + oy)
    photo = _srgb_to_linear_arr(_sample_wrap(src, uu, vv))
    photo = photo / np.maximum(photo.reshape(-1, 3).mean(axis=0), 1e-4)
    # the source is the leaf-littered dirty_concrete set the client retired
    # (materials.js:3693): keep its grain, not its soil blotches -- the same
    # luminance knee + hue clamp the facade grain uses
    lum = photo @ LUMA
    hue = np.clip(photo / np.maximum(lum, 0.05)[..., None], 0.92, 1.08)
    photo = np.power(np.clip(lum, 0.55, 1.6), 0.45)[..., None] * (1.0 + (hue - 1.0) * 0.3)
    photo = 1.0 + (photo - 1.0) * 0.7
    pn = _sample_wrap(srcn, uu, vv) * 2.0 - 1.0
    pn[..., :2] *= 0.6                                # the litter's relief, tamed too
    alb = photo * (0.925 + 0.13 * slab)[..., None]
    cast = _hgrid(43, fi, fj)[..., None]
    alb = alb * _mix((1.016, 0.998, 0.972), (0.978, 0.992, 1.018), cast)
    rep = _hgrid(47, fi, fj) < 0.07
    alb[rep] = alb[rep] * 1.18
    jx = np.minimum(X % FLAG_M, FLAG_M - X % FLAG_M)
    jy = np.minimum(Y % FLAG_M, FLAG_M - Y % FLAG_M)
    jm = np.minimum(jx, jy)
    joint = _smooth(0.009, 0.004, jm)
    bevel = _smooth(0.028, 0.011, jm) - joint
    alb = alb * (1.0 - joint * 0.46)[..., None] * (1.0 + np.maximum(bevel, 0.0) * 0.12)[..., None]
    ex = np.minimum(X, L - X)
    ey = np.minimum(Y, L - Y)
    ej = _smooth(0.016, 0.008, np.minimum(ex, ey))
    alb = _mix(alb, np.array([0.115, 0.104, 0.083]) / 0.30, (ej * 0.46)[..., None])
    hgt = -0.006 * _smooth(0.008, 0.002, jm) - 0.002 * _smooth(0.02, 0.008, jm)
    hgt = hgt + (_hgrid(53, fi, fj) - 0.5) * 0.02 * ((X % FLAG_M) / FLAG_M - 0.5) \
        + (_hgrid(59, fi, fj) - 0.5) * 0.02 * ((Y % FLAG_M) / FLAG_M - 0.5)
    n1 = _normal_map(hgt, L / W, L / H) * 2.0 - 1.0
    nb_ = np.stack([n1[..., 0] + pn[..., 0] * 0.6, n1[..., 1] + pn[..., 1] * 0.6,
                    n1[..., 2] * np.maximum(pn[..., 2], 0.2)], -1)
    nb_ /= np.linalg.norm(nb_, axis=-1, keepdims=True)
    rgh = np.clip(0.86 + 0.08 * slab + joint * 0.09, 0.0, 1.0)
    rgh = np.where(rep, 0.72, rgh)
    return alb, nb_ * 0.5 + 0.5, np.repeat(rgh[..., None], 3, axis=-1)


# ------------------------------------------------------------ registration
def _write_map(fname, arr, colour, table, key, role, quality=88):
    """Save one generated map (row 0 = v 0, so flipped to the image bottom:
    UsdUVTexture's st origin is the LOWER left) and register it."""
    tex_dir = _STATE["tex_dir"]
    path = os.path.join(tex_dir, fname)
    a = _linear_to_srgb_arr(arr) if colour else np.clip(arr, 0.0, 1.0)
    _save_jpeg(np.flipud(a), path, quality=quality, subsampling=0)
    flat = np.asarray(arr, dtype=np.float64).reshape(-1, 3)
    rec = {
        "file": fname,
        "size": [int(arr.shape[1]), int(arr.shape[0])],
        "space": "sRGB" if colour else "raw",
        "bytes": os.path.getsize(path),
        "meanLinear": [float(v) for v in flat.mean(axis=0)] if colour else None,
        "meanChannel": [float(v) for v in np.clip(a, 0, 1).reshape(-1, 3).mean(axis=0)],
        "key": key,
        "role": role,
        "generated": True,
    }
    _STATE["manifest"][table][fname if table == "facades" else key] = rec
    return rec


def _have(table, name):
    rec = _STATE["manifest"][table].get(name)
    return rec is not None and os.path.isfile(os.path.join(_STATE["tex_dir"], rec["file"]))


def _ensure_generated_ground(tex_dir, m):
    made = 0
    if not (_have("textures", "sidewalk_col") and _have("textures", "sidewalk_nrm")
            and _have("textures", "sidewalk_rgh")):
        alb, nrm, rgh = _sidewalk_maps()
        _write_map("sidewalk_col.jpg", alb / max(float(alb.max()), 1.0), True, "textures",
                   "sidewalk_col", "albedo", 90)
        _write_map("sidewalk_nrm.jpg", nrm, False, "textures", "sidewalk_nrm", "normal", 92)
        _write_map("sidewalk_rgh.jpg", rgh, False, "textures", "sidewalk_rgh", "rough", 90)
        made += 3
    if not _have("textures", "roof_detail"):
        _write_map("roof_detail.jpg", _roof_detail(), True, "textures", "roof_detail", "albedo", 88)
        made += 1
    return made


def _tag(family, bayw, h):
    return f"{family}_{int(round(bayw * 10))}_{int(round(h * 10))}"


def _ensure_set(prefix, tag, variant, maker, key):
    alb = f"{prefix}_{tag}_v{variant}.jpg"
    nrm = f"{prefix}_{tag}_nrm.jpg"
    rmf = f"{prefix}_{tag}_rm.jpg"
    need = [n for n in (alb, nrm, rmf) if not _have("facades", n)]
    if need:
        col, n_, rm, stats = maker()
        if alb in need:
            rec = _write_map(alb, col, True, "facades", key, "albedo", 88)
            rec["stats"] = stats
        if nrm in need:
            _write_map(nrm, n_, False, "facades", key, "normal", 90)
        if rmf in need:
            # one [1 2 1] pass: a hard 0.88 -> 0.08 step rings below 0 in JPEG
            rm = np.stack([_blur3(rm[..., 0]), _blur3(rm[..., 1]), rm[..., 2]], axis=-1)
            _write_map(rmf, rm, False, "facades", key, "roughMetal", 90)
    return alb, nrm, rmf


def facade_texture(family, bayw, floorh, variant=0):
    """Facade atlas for one (family, bay, texture floor) bucket and variant.

    Returns {file, nrm, rm, mean, layout, glass}: `mean` is the linear value
    the material divides the tint by (WALL_LIN; GLASS_PANE_LIN for glass).
    """
    family = family if family in FACADE else "stone"
    bayw = max(1.0, round(bayw * 10.0) / 10.0)
    floorh = max(2.0, round(floorh * 10.0) / 10.0)
    if family == "glass":
        alb, nrm, rmf = _ensure_set("gls", _tag("glass", bayw, floorh), 0,
                                    lambda: _glass_maps(bayw, floorh),
                                    f"glass|{bayw}|{floorh}")
        mean = GLASS_PANE_LIN
    else:
        variant = int(variant) % FACADE_VARIANTS
        alb, nrm, rmf = _ensure_set("fac", _tag(family, bayw, floorh), variant,
                                    lambda: _facade_maps(family, bayw, floorh, variant),
                                    f"{family}|{bayw}|{floorh}|v{variant}")
        mean = WALL_LIN
    return {"file": alb, "nrm": nrm, "rm": rmf, "mean": [mean] * 3,
            "layout": facade_layout(bayw, floorh), "glass": family == "glass"}


def storefront_texture(family, bayw, storeh, variant=0):
    family = family if family in FACADE else "stone"
    bayw = max(1.0, round(bayw * 10.0) / 10.0)
    storeh = max(1.5, round(storeh * 10.0) / 10.0)
    variant = int(variant) % STORE_VARIANTS
    alb, nrm, rmf = _ensure_set("sft", _tag(family, bayw, storeh), variant,
                                lambda: _store_maps(family, bayw, storeh, variant),
                                f"sf|{family}|{bayw}|{storeh}|v{variant}")
    return {"file": alb, "nrm": nrm, "rm": rmf, "mean": [WALL_LIN] * 3,
            "layout": store_layout(bayw, storeh), "glass": False}

def source_texture(name):
    """{file, mean, meanChannel, space} for a converted source jpg."""
    rec = _STATE["manifest"]["textures"][name]
    return {"file": rec["file"], "mean": rec["meanLinear"],
            "meanChannel": rec["meanChannel"], "space": rec["space"]}


def wall_family(style):
    """Building style -> (wall family, texture tile metres).

    The exact branch chain of the client's tile facade shader,
    client/src/world/materials.js:2610-2624. Styles 3/11 are glass curtain
    walls and 14/15 (FRAME_HOUSE / CONDO_NEW) fall through to the client's
    `else` (no photo tile), so those three are synthesised here.
    """
    style = int(style)
    if style == 0 or style == 7 or style == 12 or style == 13:
        return "redbrick", WALL_TILE["redbrick"]          # tenement / industrial / projects
    if style == 1:
        return "brownbrick", WALL_TILE["brownbrick"]      # prewar
    if style == 2:
        return "whitebrick", WALL_TILE["whitebrick"]      # postwar
    if style in (4, 5, 8, 9):
        return "stone", WALL_TILE["stone"]                # deco / rowhouse / civic / church
    if style in (6, 10):
        return "plaster", WALL_TILE["plaster"]            # cast iron / retail strip
    if style in (3, 11):
        return "glass", WALL_TILE["glass"]                # curtain wall
    if style == 14:
        return "siding", WALL_TILE["siding"]              # vinyl / aluminium lap
    return "panel", WALL_TILE["panel"]                    # condo, post-2000


# ------------------------------------------------------------------ materials
def _tex_node(stage, path, prefix, file, colour, scale=None, bias=None,
              wrap=True, wrap_t="repeat"):
    sh = UsdShade.Shader.Define(stage, path)
    sh.CreateIdAttr("UsdUVTexture")
    sh.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(
        Sdf.AssetPath(prefix.rstrip("/") + "/" + file))
    sh.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set(
        "sRGB" if colour else "raw")
    if wrap:
        sh.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
        sh.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set(wrap_t)
    if scale is not None:
        sh.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(
            Gf.Vec4f(*[float(v) for v in scale]))
    if bias is not None:
        sh.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set(
            Gf.Vec4f(*[float(v) for v in bias]))
    return sh


def _output(node, name, typ):
    """Declare a UsdUVTexture output as the scalar/triple type its consumer wants."""
    out = node.GetOutput(name)
    if not out or not out.GetAttr().IsValid():
        out = node.CreateOutput(name, typ)
    return out


def textured_material(stage, path, tint, tex, prefix, nrm=None, rgh=None,
                      rough=0.75):
    """UsdPreviewSurface with albedo (+ normal, + roughness) textures.

    `tint` is the linear colour the surface must keep on average and `tex` /
    `nrm` / `rgh` are the dicts this module returns (file + mean); the albe-
    do texture is multiplied by tint/mean through the node's scale input, which
    is the client's mean-preserving detail multiply (materials.js:3686).
    """
    mat = UsdShade.Material.Define(stage, path)
    ps = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    ps.CreateIdAttr("UsdPreviewSurface")
    ps.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
    ps.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(0)
    ps.CreateInput("ior", Sdf.ValueTypeNames.Float).Set(1.5)
    ps.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(1.0)
    if tex is not None:
        reader = UsdShade.Shader.Define(stage, path + "/St")
        reader.CreateIdAttr("UsdPrimvarReader_float2")
        # the spec types varname as a string (not a token): a token reads as a
        # type mismatch in strict shader-introspecting renderers
        reader.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")
        reader.CreateInput("fallback", Sdf.ValueTypeNames.Float2).Set(Gf.Vec2f(0.0, 0.0))
        mean = tex.get("mean") or [1.0, 1.0, 1.0]
        scale = [tint[i] / max(float(mean[i]), 1e-4) for i in range(3)] + [1.0]
        node = _tex_node(stage, path + "/Albedo", prefix, tex["file"], True,
                         scale=scale, bias=[0.0, 0.0, 0.0, 0.0])
        node.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(
            reader.ConnectableAPI(), "result")
        ps.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(
            _output(node, "rgb", Sdf.ValueTypeNames.Float3))
    else:
        ps.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(
            Gf.Vec3f(*[float(v) for v in tint]))
    if nrm is not None:
        node = _tex_node(stage, path + "/Normal", prefix, nrm["file"], False,
                         scale=[2.0, 2.0, 2.0, 1.0], bias=[-1.0, -1.0, -1.0, 0.0])
        node.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(
            reader.ConnectableAPI(), "result")
        ps.CreateInput("normal", Sdf.ValueTypeNames.Normal3f).ConnectToSource(
            _output(node, "rgb", Sdf.ValueTypeNames.Float3))
    if rgh is not None:
        mean = float(rgh["meanChannel"][0])
        node = _tex_node(stage, path + "/Rough", prefix, rgh["file"], False,
                         scale=[rough, rough, rough, 1.0],
                         bias=[rough * (1.0 - mean)] * 3 + [0.0])
        node.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(
            reader.ConnectableAPI(), "result")
        ps.CreateInput("roughness", Sdf.ValueTypeNames.Float).ConnectToSource(
            _output(node, "r", Sdf.ValueTypeNames.Float))
    else:
        ps.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(rough))
    mat.CreateSurfaceOutput().ConnectToSource(ps.ConnectableAPI(), "surface")
    return mat


def ground_material(stage, path, key, prefix):
    spec = GROUND[key]
    tex = source_texture(spec["tex"])
    nrm = source_texture(spec["nrm"]) if spec.get("nrm") else None
    rgh = source_texture(spec["rgh"]) if spec.get("rgh") else None
    return textured_material(stage, path, spec["rgb"], tex, prefix, nrm=nrm,
                             rgh=rgh, rough=spec["rough"])


def facade_material(stage, path, tint, tex, prefix, glass=None):
    """Facade / storefront / curtain-wall material over one atlas set.

    Albedo (sRGB, scale = tint / WALL_LIN, or famAlb / GLASS_PANE_LIN for a
    curtain wall), normal (raw, scale 2 / bias -1, OpenGL +Y = +v) and the
    roughness/metallic map (raw: `r` -> roughness, `g` -> metallic). The
    textures repeat in u and CLAMP in v (every wall face maps inside one atlas
    zone). Masonry is the metallic workflow at ior 1.5 (F0 0.04: dark glazing
    at roughness ~0.08-0.15 mirrors the dome; brick at ~0.88 stays matte).
    `glass` is a GLASS_FAMILIES entry: the specular workflow with the family's
    F0 x reflection tint as specularColor (materials.js:1306-1323), its plate
    roughness through the map's scale, and an ior giving the same F0 for a
    renderer that only honours the metallic workflow.
    """
    mat = UsdShade.Material.Define(stage, path)
    ps = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    ps.CreateIdAttr("UsdPreviewSurface")
    ps.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(1.0)
    reader = UsdShade.Shader.Define(stage, path + "/St")
    reader.CreateIdAttr("UsdPrimvarReader_float2")
    reader.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")
    reader.CreateInput("fallback", Sdf.ValueTypeNames.Float2).Set(Gf.Vec2f(0.0, 0.0))
    mean = tex["mean"]
    base = glass[2] if glass else tint
    scale = [base[i] / max(float(mean[i]), 1e-4) for i in range(3)] + [1.0]
    alb = _tex_node(stage, path + "/Albedo", prefix, tex["file"], True,
                    scale=scale, bias=[0.0, 0.0, 0.0, 0.0], wrap_t="clamp")
    nrm = _tex_node(stage, path + "/Normal", prefix, tex["nrm"], False,
                    scale=[2.0, 2.0, 2.0, 1.0], bias=[-1.0, -1.0, -1.0, 0.0], wrap_t="clamp")
    rs = (glass[4] / GLASS_PANE_ROUGH) if glass else 1.0
    rm = _tex_node(stage, path + "/RoughMetal", prefix, tex["rm"], False,
                   scale=[rs, 1.0, 1.0, 1.0], bias=[0.0, 0.0, 0.0, 0.0], wrap_t="clamp")
    for node in (alb, nrm, rm):
        node.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(
            reader.ConnectableAPI(), "result")
    ps.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(
        _output(alb, "rgb", Sdf.ValueTypeNames.Float3))
    ps.CreateInput("normal", Sdf.ValueTypeNames.Normal3f).ConnectToSource(
        _output(nrm, "rgb", Sdf.ValueTypeNames.Float3))
    ps.CreateInput("roughness", Sdf.ValueTypeNames.Float).ConnectToSource(
        _output(rm, "r", Sdf.ValueTypeNames.Float))
    ps.CreateInput("metallic", Sdf.ValueTypeNames.Float).ConnectToSource(
        _output(rm, "g", Sdf.ValueTypeNames.Float))
    if glass:
        f0 = float(glass[3])
        spec = [min(1.0, f0 * t) for t in glass[5]]
        ps.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(1)
        ps.CreateInput("specularColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*spec))
        ps.CreateInput("ior", Sdf.ValueTypeNames.Float).Set(
            float((1.0 + f0 ** 0.5) / (1.0 - f0 ** 0.5)))
    else:
        ps.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(0)
        ps.CreateInput("ior", Sdf.ValueTypeNames.Float).Set(1.5)
    mat.CreateSurfaceOutput().ConnectToSource(ps.ConnectableAPI(), "surface")
    return mat


def roof_material(stage, path, prefix, key):
    """One client roof membrane: its own linear albedo times a shared neutral
    weathering detail (blotches, 0.91 m roll seams, granules; the client's
    roof branch paints these procedurally, materials.js:1408-1500), planar uv
    at ROOF['tile']."""
    spec = ROOF_MEMBRANES[key]
    return textured_material(stage, path, spec["rgb"], source_texture("roof_detail"),
                             prefix, rough=spec["rough"])


def tile_metres(key):
    return GROUND[key]["tile"] if key in GROUND else ROOF["tile"]
