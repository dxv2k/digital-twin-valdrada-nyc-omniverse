#!/usr/bin/env python3
"""Whole city (every near tile of the manifest + every far tile) -> OpenUSD under out/usd_full/.

    cd /tmp && ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python -u /media/ubuntu_data/self-project/valdrada/tools/usd/city_full_to_usd.py [--workers 8] [--only 2_-6 ...]

The 24-tile exporters (city_to_usd / trees_to_usd / furniture_to_usd / night_windows / far_to_usd) run per tile in a
process pool and write BINARY layers (.usdc):

    city/<tx>_<tz>.usdc      tile geometry, tile-local metres (tile_to_usd.build, no street furniture), labelled
    trees/<tx>_<tz>.usdc     tree PointInstancers (trees_to_usd), labelled; models/ + textures/ shared
    furn/<tx>_<tz>.usdc      street-furniture PointInstancers (furniture_to_usd), labelled; models/ shared
                             (--label-policy class, the default: class-only labels, a few uids per tile; see there)
    night/<tx>_<tz>.usdc     emissive-window overlay over /Tile/Looks (night_windows); night/lights/<k>.usdc the lamps
    far/<fx>_<fz>.usdc       the 2048 m far skyline tiles, all 261, nothing cut out under the near tiles, labelled
    tiles/<k>.usda, <k>_night.usda   per-tile composite: references the layers above under one /Tile prim
    meta/<k>.json            per-tile stats and the semantic-uid count (the resume marker)
    textures/ sky/ models/ vehicles/ walkers/ sim/   shared assets, copied once from out/usd (never modified)

then writes the stages (also on their own with --stages-only):

    scene_full.usda          every near tile (ONE payload each: city + trees + furniture) and every far tile (one
                             payload each) at its world origin, plus /Sim, /Cam, /Sun, /Sky. Open it LOAD_NONE
                             (omni.usd UsdContextInitialLoadSet.LOAD_NONE / Usd.Stage.LoadNone) and toggle the
                             payloads. scene_full_night.usda is the same with the night layers in each tile payload
    districts/<borough>_<NNN>.usda (+ _night)   one openable stage per district: <= 36 tiles and <= --uid-budget
                             semantic uids (Kit labels at most 65,533 per stage), listed in districts.json

--building-meta-dir DIR / --meta-only: per-tile building metadata shards (<tile key>.json + index.json) are
joined while converting (default client/public/data/buildings_meta), or written later onto the existing city layers
without rebuilding any geometry.
Layers are .usdc crate 0.8.0 (USD_WRITE_NEW_USDC_FILES_AS_VERSION), which Isaac Sim 4.5's USD 22.11 reads.

Resumable: a tile is skipped when its meta and every layer exist and open. Layers are written under a temporary name
and renamed. progress.jsonl gets one row per finished tile. Failing tiles are reported and the run continues.
The output tree is never mixed with out/usd, which is only read.
"""
import argparse
import concurrent.futures as cf
from concurrent.futures.process import BrokenProcessPool
import contextlib
import datetime
import json
import math
import multiprocessing
import os
import re
import shutil
import sys
import time
from pathlib import Path
import traceback

# Isaac Sim 4.5 (Kit 106.5) embeds USD 22.11, which reads usdc crate files up to 0.8.0: never write a newer one
os.environ["USD_WRITE_NEW_USDC_FILES_AS_VERSION"] = "0.8.0"
MAX_CRATE = (0, 8, 0)

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)

TILES_DIR = os.path.join(REPO, "client", "public", "tiles")
SRC_USD = os.path.join(REPO, "out", "usd")
OUT = os.path.join(REPO, "out", "usd_full")
TEX_SRC = os.path.join("client", "public", "textures")      # cwd-relative, like the other writers
BUILDING_META_DIR = os.path.join(REPO, "client", "public", "data", "buildings_meta")
TILE = 512.0
FAR_TILE = 2048.0
LAT0, LON0 = 40.7831, -73.9712
M_PER_DEG_LAT = 111132.0
M_PER_DEG_LON = 111320.0 * math.cos(LAT0 * math.pi / 180.0)
KIT_UID_LIMIT = 65533
MAX_DISTRICT_TILES = 36
SHARED_COPIES = ("textures", "sky", "models", "vehicles", "walkers", "trees/models", "trees/textures", "furn/models",
                 "furn/textures", "far/textures", "night/tex")


# ------------------------------------------------------------------ keys, geometry, boroughs
def tkey(tx, tz):
    return f"{tx}_{tz}"


def split_key(key):
    a, b = key.split("_")
    return int(a), int(b)


def tile_rect(key, size=TILE):
    tx, tz = split_key(key)
    return tx * size, tz * size, (tx + 1) * size, (tz + 1) * size       # x0, z0, x1, z1 world metres


def xz_to_lonlat(x, z):
    return x / M_PER_DEG_LON + LON0, -z / M_PER_DEG_LAT + LAT0


def lonlat_to_xz(lon, lat):
    return (lon - LON0) * M_PER_DEG_LON, -(lat - LAT0) * M_PER_DEG_LAT


def lonlat_to_tile(lon, lat):
    x, z = lonlat_to_xz(lon, lat)
    return tkey(int(math.floor(x / TILE)), int(math.floor(z / TILE)))


def prim_name(key):
    """USD prim names cannot contain '-': 2_-6 -> T2_n6 (city_to_usd.prim_name)."""
    return "T" + "_".join(p.replace("-", "n") for p in key.split("_"))


# borough anchors (lon, lat): a tile belongs to the nearest anchor (Voronoi). Approximate, for district naming only.
BOROUGH_ANCHORS = {
    "manhattan": [(-74.012, 40.705), (-74.003, 40.722), (-73.995, 40.735), (-73.985, 40.748), (-73.980, 40.758),
                  (-73.972, 40.770), (-73.965, 40.780), (-73.955, 40.790), (-73.948, 40.804), (-73.940, 40.815),
                  (-73.933, 40.828), (-73.935, 40.845), (-73.930, 40.860), (-73.925, 40.870), (-73.954, 40.770),
                  (-73.965, 40.756), (-73.950, 40.762), (-74.017, 40.689), (-73.990, 40.720)],
    "bronx": [(-73.920, 40.810), (-73.905, 40.830), (-73.890, 40.850), (-73.880, 40.870), (-73.870, 40.890),
              (-73.860, 40.905), (-73.835, 40.850), (-73.825, 40.875), (-73.850, 40.830), (-73.900, 40.870)],
    "brooklyn": [(-73.990, 40.690), (-73.980, 40.670), (-73.960, 40.650), (-73.950, 40.620), (-73.960, 40.600),
                 (-73.990, 40.580), (-73.930, 40.585), (-73.920, 40.640), (-73.910, 40.670), (-73.940, 40.700),
                 (-73.950, 40.720), (-73.900, 40.680), (-73.880, 40.650), (-74.000, 40.650), (-74.020, 40.620),
                 (-74.030, 40.600), (-73.900, 40.620)],
    "queens": [(-73.930, 40.760), (-73.940, 40.745), (-73.910, 40.740), (-73.880, 40.750), (-73.850, 40.740),
               (-73.830, 40.750), (-73.800, 40.760), (-73.745, 40.760), (-73.900, 40.700), (-73.840, 40.720),
               (-73.830, 40.700), (-73.800, 40.700), (-73.770, 40.700), (-73.740, 40.690), (-73.840, 40.660),
               (-73.820, 40.600), (-73.870, 40.580), (-73.920, 40.565), (-73.780, 40.640), (-73.840, 40.790),
               (-73.780, 40.780), (-73.760, 40.730), (-73.820, 40.585)],
    "staten_island": [(-74.150, 40.580), (-74.120, 40.620), (-74.080, 40.600), (-74.100, 40.640), (-74.150, 40.620),
                      (-74.180, 40.550), (-74.200, 40.520), (-74.230, 40.510), (-74.130, 40.570), (-74.070, 40.580),
                      (-74.050, 40.600), (-74.160, 40.640), (-74.170, 40.600), (-74.190, 40.580), (-74.080, 40.630)],
    "outside": [(-74.030, 40.740), (-74.060, 40.720), (-74.110, 40.660), (-74.150, 40.700), (-74.080, 40.700),
                (-74.020, 40.770), (-73.970, 40.850), (-74.000, 40.820), (-73.700, 40.720), (-73.650, 40.700),
                (-73.700, 40.680), (-73.700, 40.620), (-73.850, 40.930), (-73.820, 40.910), (-73.880, 40.930),
                (-73.900, 40.940), (-74.200, 40.760), (-74.250, 40.640), (-74.100, 40.500)],
}
_ANCHORS = [(lonlat_to_xz(lon, lat), b) for b, pts in BOROUGH_ANCHORS.items() for lon, lat in pts]

# well-known places a district can be labelled with (metadata only)
LANDMARKS = [
    ("Midtown / Times Square", 40.7580, -73.9855), ("Lower Manhattan", 40.7075, -74.0089),
    ("Harlem", 40.8116, -73.9465), ("Central Park", 40.7829, -73.9654), ("Washington Heights", 40.8417, -73.9394),
    ("Greenwich Village", 40.7336, -73.9990), ("Upper East Side", 40.7736, -73.9566),
    ("Downtown Brooklyn", 40.6928, -73.9903), ("Williamsburg", 40.7081, -73.9571), ("Coney Island", 40.5755, -73.9707),
    ("Bay Ridge", 40.6264, -74.0299), ("Prospect Park", 40.6602, -73.9690), ("Long Island City", 40.7447, -73.9485),
    ("Astoria", 40.7644, -73.9235), ("Flushing", 40.7675, -73.8330), ("Jamaica", 40.7027, -73.7890),
    ("JFK Airport", 40.6413, -73.7781), ("Rockaway", 40.5830, -73.8200), ("Yankee Stadium", 40.8296, -73.9262),
    ("Fordham", 40.8610, -73.8900), ("Co-op City", 40.8740, -73.8280), ("St. George (Staten Island)", 40.6437, -74.0735),
    ("Great Kills (Staten Island)", 40.5540, -74.1500), ("Battery Park", 40.7033, -74.0170),
]


def borough_of(key):
    x0, z0, x1, z1 = tile_rect(key)
    cx, cz = (x0 + x1) / 2.0, (z0 + z1) / 2.0
    return min(_ANCHORS, key=lambda a: (a[0][0] - cx) ** 2 + (a[0][1] - cz) ** 2)[1]


def landmark_near(cx, cz, within_m=1500.0):
    best, bd = None, within_m
    for name, lat, lon in LANDMARKS:
        x, z = lonlat_to_xz(lon, lat)
        d = math.hypot(x - cx, z - cz)
        if d < bd:
            best, bd = name, d
    return best


# ------------------------------------------------------------------ paths and small io
class Layout:
    def __init__(self, root):
        self.root = root

    def p(self, *parts):
        return os.path.join(self.root, *parts)

    def layer(self, zone, key):
        return self.p(zone, key + ".usdc")

    def meta(self, key):
        return self.p("meta", key + ".json")


def write_json_atomic(path, doc):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def write_text_atomic(path, text):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def tmp_stem(key):
    return f".tmp{os.getpid()}_{key}"


def layer_opens(path):
    from pxr import Sdf
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return False
    try:
        return Sdf.Layer.FindOrOpen(path) is not None
    except Exception:
        return False


# ------------------------------------------------------------------ the per-tile worker
_W = {}                 # per-process state, filled by init_worker


def init_worker(out_root, near_keys, policy, meta_dir):
    """Import the writers once per process, point the shared state at out_root, load the per-run tables."""
    os.chdir(REPO)
    import numpy as np
    import far_to_usd
    import furniture_to_usd
    import label_semantics
    import night_windows
    import tile_to_usd
    import trees_to_usd
    import usd_tex

    lay = Layout(out_root)
    tex_dir = lay.p("textures")
    tile_to_usd.usd_tex.configure(tex_dir, usd_tex.SOURCE_DIR, log=lambda *a: None)
    usd_tex._STATE["merge"] = True                     # workers share one texture folder and manifest
    # near_tiles = empty set: nothing is cut out of the far tiles, so near and far can be swapped per cell
    far_args = argparse.Namespace(margin_m=64.0, near_lower_m=1.0, near_tiles=set(), cells=True)
    far_png = lay.p("far", "textures", far_to_usd.TEX_NAME)
    _W.update(
        np=np, lay=lay, tt=tile_to_usd, tr=trees_to_usd, fu=furniture_to_usd, nw=night_windows, ls=label_semantics,
        fr=far_to_usd, tex_dir=tex_dir, tex_src=usd_tex.SOURCE_DIR, fixes=trees_to_usd.load_fixes(),
        infos=furniture_to_usd.read_infos(lay.p("furn", "models")), variants=furniture_to_usd.kind_variants(),
        road_cache={}, policy=policy, meta_dir=meta_dir, far_args=far_args, far_tex_rel="textures/" + far_to_usd.TEX_NAME,
        far_tex_mean=far_to_usd.tex_linear_mean(far_png))


def city_class_labels(stage):
    """Class-only labels for a tile layer: one carrier per class (the Buildings and Roads containers, each ground
    mesh) instead of one per building / road; rooftop meshes keep their `Roof` tag; roof clutter is unlabelled."""
    ls = _W["ls"]
    d = {}
    for path, cls in (("/Tile/Buildings", "building"), ("/Tile/Roads", "road")):
        if stage.GetPrimAtPath(path):
            d[path] = (cls, None)
    buildings = stage.GetPrimAtPath("/Tile/Buildings")
    for c in buildings.GetChildren() if buildings else []:
        if c.GetName().startswith("Roof_"):
            d[str(c.GetPath())] = ("building", "rooftop")
    for name, cls in ls.GROUND_CLASS.items():
        if stage.GetPrimAtPath("/Tile/Ground/" + name):
            d["/Tile/Ground/" + name] = (cls, None)
    return d, []


def prototypes_only(classifier):
    """Class on the instancers' prototypes only: an instancer's instances are charged one uid each, so the
    PointInstancers stay unlabelled (and have no labelled ancestor)."""
    def wrapped(stage):
        d, unknown = classifier(stage)
        return {p: v for p, v in d.items() if "/Prototypes/" in p}, unknown
    return wrapped


def far_cell_labels(per_mesh):
    """Far labels per 512 m cell (/Far/C<cell>/{Walls,Roofs,Terrain,Water}): class-only on the containers, or (full
    policy) on every mesh inside them."""
    ls = _W["ls"]

    def classify(stage):
        d = {}
        root = stage.GetPrimAtPath("/Far")
        for cell in root.GetChildren() if root else []:
            if cell.GetName() == "Looks":
                continue
            for coll, cls in ls.FAR_COLLECTIONS.items():
                scope = cell.GetChild(coll)
                if not scope:
                    continue
                if per_mesh:
                    for m in scope.GetChildren():
                        d[str(m.GetPath())] = (cls, None)
                else:
                    d[str(scope.GetPath())] = (cls, None)
        return d, []
    return classify


def classifiers():
    ls = _W["ls"]
    if _W["policy"] == "class":
        return {"city": city_class_labels, "trees": prototypes_only(ls.tree_labels),
                "furn": prototypes_only(ls.furn_labels), "far": far_cell_labels(False)}
    return {"city": ls.city_labels, "trees": ls.tree_labels, "furn": ls.furn_labels, "far": far_cell_labels(True)}


def label_layer(path, classifier):
    """Write the semantic labels onto a freshly written layer; returns the semantic-uid count it costs a stage:
    one per labelled prim plus one per PointInstancer instance (the census rule, tools/usd/omniverse/uid_census.py)."""
    from pxr import Usd, UsdGeom
    ls = _W["ls"]
    stage = Usd.Stage.Open(path)
    desired, _unknown = classifier(stage)
    uids = 0
    for prim in stage.TraverseAll():
        p = str(prim.GetPath())
        if p in desired:
            ls.apply_label(prim, desired[p][0], desired[p][1])
            uids += 1
            if prim.IsA(UsdGeom.PointInstancer):
                idx = UsdGeom.PointInstancer(prim).GetProtoIndicesAttr().Get()
                uids += len(idx) if idx is not None else 0
    stage.GetRootLayer().Save()
    return uids


def road_segments_of(key):
    """World-space road segments of one tile (cached; neighbours of consecutive tiles recur)."""
    cache = _W["road_cache"]
    if key not in cache:
        path = os.path.join(TILES_DIR, f"t_{key}.bin")
        if not os.path.isfile(path):
            cache[key] = []
        else:
            hdr, secs = _W["fu"].parse_tile(path)
            cache[key] = _W["fu"].road_segments(hdr, secs)
        if len(cache) > 48:
            cache.pop(next(iter(cache)))
    return cache[key]


def composite_text(key, night):
    """The per-tile composite layer: /Tile references the city layer (plus the night overlay), with the trees,
    furniture (and night lamps) layers as children, so one payload per tile loads or unloads everything."""
    refs = f"@../city/{key}.usdc@"
    kids = [("Trees", f"@../trees/{key}.usdc@"), ("Furniture", f"@../furn/{key}.usdc@")]
    if night:
        refs += f", @../night/{key}.usdc@</Tile>"
        kids.append(("Lights", f"@../night/lights/{key}.usdc@</Lights>"))
    body = "\n".join(f'    def Xform "{n}" (\n        prepend references = {r}\n    )\n    {{\n    }}\n'
                     for n, r in kids)
    return ('#usda 1.0\n(\n    defaultPrim = "Tile"\n    metersPerUnit = 1\n    upAxis = "Y"\n)\n\n'
            f'def Xform "Tile" (\n    prepend references = [{refs}]\n)\n{{\n{body}}}\n')


def ensure_masks(night_dir, keys):
    """Emissive window atlases the tile's materials need (night_windows.ensure_masks, without its folder listing:
    other workers write into the same folder). Writes are atomic."""
    nw = _W["nw"]
    tex = os.path.join(night_dir, "tex")
    os.makedirs(tex, exist_ok=True)
    for key in sorted(keys):
        path = os.path.join(tex, nw.mask_name(key))
        if not os.path.exists(path):
            kind, fam, a, b = key
            arr, _ = (nw.facade_mask if kind == "fac" else nw.store_mask)(fam, a, b)
            nw.save_mask(path, arr)


def process_near(key):
    """Convert one near tile (city, trees, furniture, night, composites); returns the stats dict."""
    from pxr import Gf, Sdf, Usd, UsdGeom
    np, lay, tt, tr, fu, nw, ls = (_W[k] for k in ("np", "lay", "tt", "tr", "fu", "nw", "ls"))
    t0 = time.time()
    src = os.path.join(TILES_DIR, f"t_{key}.bin")
    if not os.path.isfile(src):
        raise FileNotFoundError(src)
    tmp = tmp_stem(key)
    made = []                                    # temp files to remove if anything fails
    final = {z: lay.layer(z, key) for z in ("city", "trees", "furn", "night")}
    final["lights"] = lay.p("night", "lights", key + ".usdc")
    try:
        # ---- city tile (no street furniture: furn/ carries it), labelled
        city_dir = lay.p("city")
        st = tt.build(src, city_dir, key, tex_dir=_W["tex_dir"], tex_src=_W["tex_src"], log=lambda *a: None,
                      furniture=False, ext=".usdc", stem=tmp, building_meta=_W["meta_dir"])
        made.append(st["usd_path"])
        uids_city = label_layer(st["usd_path"], classifiers()["city"])
        origin = st["origin"]
        if abs(origin[0] - split_key(key)[0] * TILE) > 1e-6 or abs(origin[1] - split_key(key)[1] * TILE) > 1e-6:
            raise RuntimeError(f"header origin {origin} is not tile {key} * {TILE}")

        # ---- trees
        info, rows = tr.tile_rows(src, key, _W["fixes"])
        per, census = {}, {}
        for pid, r, s_w, s_y in rows:
            per.setdefault(pid, []).append((r["x"], r["y"], r["z"], r["rot"], s_w, s_y))
            census.setdefault(pid, set()).add(int(r["p0"]))
        tpath = os.path.join(lay.p("trees"), f".tmp{os.getpid()}_{key}.usdc")
        made.append(tpath)
        counts = tr.write_tile_layer(tpath, key, (info["ox"], info["oz"]), per)
        uids_trees = label_layer(tpath, classifiers()["trees"])

        # ---- furniture (road segments of the 3x3 neighbourhood: signal arms aim at the road, also across the edge)
        hdr, secs = fu.parse_tile(src)
        recs = secs["furn"].view(fu.FURN_DTYPE) if "furn" in secs else np.zeros(0, fu.FURN_DTYPE)
        tx, tz = split_key(key)
        segs = []
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                segs += road_segments_of(tkey(tx + dx, tz + dz))
        pl = fu.Placement(_W["variants"])
        fu.place(recs, segs, pl, float(hdr["origin"][0]), float(hdr["origin"][1]))
        fpath = os.path.join(lay.p("furn"), f".tmp{os.getpid()}_{key}.usdc")
        made.append(fpath)
        n_furn, _prims = fu.write_tile(fpath, pl, _W["infos"])
        uids_furn = label_layer(fpath, classifiers()["furn"])

        # ---- night: emissive-window overlay (scale 1 = night on; night_windows.set_night switches it) + lamp lights
        city_stage = Usd.Stage.Open(st["usd_path"])
        mats = nw.material_sets(city_stage)
        ensure_masks(lay.p("night"), {k for (_p, _n, k) in mats})
        npath = os.path.join(lay.p("night"), f".tmp{os.getpid()}_{key}.usdc")
        made.append(npath)
        overlay = Sdf.Layer.CreateNew(npath)
        wrap = Sdf.Layer.CreateAnonymous(".usda")
        wrap.subLayerPaths = [st["usd_path"], npath]            # tile strongest, overlay the edit target
        comp = Usd.Stage.Open(wrap)
        with Usd.EditContext(comp, overlay):
            Sdf.CreatePrimInLayer(overlay, "/Tile").specifier = Sdf.SpecifierOver
            Sdf.CreatePrimInLayer(overlay, "/Tile/Looks").specifier = Sdf.SpecifierOver
            for path, _name, k in mats:
                Sdf.CreatePrimInLayer(overlay, path).specifier = Sdf.SpecifierOver
                tex, _ = os.path.splitext(nw.mask_name(k))
                nw.author_emissive_over(comp, path, f"./tex/{tex}.jpg", (1.0, 1.0, 1.0, 1.0))
        overlay.Save()
        del comp, wrap, overlay, city_stage
        lpath = os.path.join(lay.p("night", "lights"), f".tmp{os.getpid()}_{key}.usdc")
        made.append(lpath)
        n_lamps = nw.build_lights(fpath, lpath, night=1.0, tile=key, log=lambda *a: None,
                                  lamp_model=lay.p("furn", "models", "lampCobra.usda"))

        # ---- composites, then atomically publish every layer
        write_text_atomic(lay.p("tiles", key + ".usda"), composite_text(key, False))
        write_text_atomic(lay.p("tiles", key + "_night.usda"), composite_text(key, True))
        for tmpf, zone in ((st["usd_path"], "city"), (tpath, "trees"), (fpath, "furn"), (npath, "night"),
                           (lpath, "lights")):
            os.replace(tmpf, final[zone])
        made.clear()
        sizes = {z: os.path.getsize(p) for z, p in final.items()}
        meta = {
            "key": key, "status": "ok", "origin": origin, "borough": borough_of(key),
            "buildings": st["buildings"], "unbuildable": st["unbuildable"], "roads": st["roads"],
            "triangles": st["triangles"], "prims": st["prims"], "materials": st["materials"],
            "groundMode": st["ground_mode"], "bboxLocal": st["bbox_local"],
            "trees": int(sum(counts.values())), "treePrototypes": {p: int(n) for p, n in counts.items()},
            "treeCensus": {p: sorted(c) for p, c in census.items()},
            "furniture": int(n_furn), "lamps": int(n_lamps), "emissiveMaterials": len(mats),
            "metaBuildings": len(tt.building_meta_rows(_W["meta_dir"], key)),
            "labelPolicy": _W["policy"],
            "uids": {"city": uids_city, "trees": uids_trees, "furn": uids_furn,
                     "total": uids_city + uids_trees + uids_furn},
            "bytes": sizes, "bytesTotal": int(sum(sizes.values())),
            "seconds": round(time.time() - t0, 2),
        }
        write_json_atomic(lay.meta(key), meta)
        return meta
    finally:
        for f in made:
            with contextlib.suppress(OSError):
                os.remove(f)


def process_furn(key):
    """Re-runnable furniture-layer pass: rewrite furn/<key>.usdc with only the prototypes the tile uses (furniture_to_usd.write_tile),
    relabelled, and refresh the tile's meta (furniture, uids.furn/total, bytes). Nothing else of the tile is touched: the tile's
    composite stage references furn/<key>.usdc by name. `furnProtos: used` in the meta marks a done tile (resume)."""
    np, lay, fu, ls = (_W[k] for k in ("np", "lay", "fu", "ls"))
    t0 = time.time()
    with open(lay.meta(key)) as fh:
        meta = json.load(fh)
    src = os.path.join(TILES_DIR, f"t_{key}.bin")
    hdr, secs = fu.parse_tile(src)
    recs = secs["furn"].view(fu.FURN_DTYPE) if "furn" in secs else np.zeros(0, fu.FURN_DTYPE)
    tx, tz = split_key(key)
    segs = []
    for dx in (-1, 0, 1):
        for dz in (-1, 0, 1):
            segs += road_segments_of(tkey(tx + dx, tz + dz))
    pl = fu.Placement(_W["variants"])
    fu.place(recs, segs, pl, float(hdr["origin"][0]), float(hdr["origin"][1]))
    fpath = os.path.join(lay.p("furn"), f".tmp{os.getpid()}_{key}.usdc")
    try:
        n_furn, _prims = fu.write_tile(fpath, pl, _W["infos"])
        uids_furn = label_layer(fpath, classifiers()["furn"])
        os.replace(fpath, lay.layer("furn", key))
    finally:
        with contextlib.suppress(OSError):
            os.remove(fpath)
    meta["furniture"] = int(n_furn)
    meta["uids"]["furn"] = uids_furn
    meta["uids"]["total"] = meta["uids"]["city"] + meta["uids"]["trees"] + uids_furn
    meta["bytes"]["furn"] = os.path.getsize(lay.layer("furn", key))
    meta["bytesTotal"] = int(sum(meta["bytes"].values()))
    meta["furnProtos"] = "used"
    meta["seconds"] = round(time.time() - t0, 2)
    write_json_atomic(lay.meta(key), meta)
    return meta


def process_far(key):
    """Convert one 2048 m far tile, labelled; buildings and ground under any near tile are dropped."""
    lay, fr, ls = _W["lay"], _W["fr"], _W["ls"]
    t0 = time.time()
    fx, fz = split_key(key)
    src = os.path.join(TILES_DIR, f"far_{key}.bin")
    out = lay.p("far", f".tmp{os.getpid()}_{key}.usdc")
    final = lay.layer("far", key)
    try:
        info = fr.build_tile(_W["far_args"], fx, fz, src, out, _W["far_tex_rel"], _W["far_tex_mean"], False)
        uids = label_layer(out, classifiers()["far"])
        os.replace(out, final)
    finally:
        with contextlib.suppress(OSError):
            os.remove(out)
    meta = {"key": key, "kind": "far", "status": "ok", "farCut": "none", "farCells": True, "labelPolicy": _W["policy"],
            "cells": info["cells"], "origin": info["origin"],
            "triangles": info["triangles"], "buildings": info["buildingsKept"],
            "buildingsInFile": info["buildingsInFile"], "buildingsDroppedNear": info["buildingsDroppedNearRect"],
            "meshes": info["meshes"], "bboxBuildings": info["bboxBuildings"], "bboxTerrain": info["bboxTerrain"],
            "triangleBreakdown": info["triangleBreakdown"], "uids": {"total": uids},
            "bytes": os.path.getsize(final), "bytesTotal": os.path.getsize(final),
            "seconds": round(time.time() - t0, 2)}
    write_json_atomic(lay.p("meta", f"far_{key}.json"), meta)
    return meta


def process_meta(key):
    """Re-runnable metadata pass: write valdrada:name/bldgclass/use/bin/bbl from the shard folder onto the existing
    tile layer's building meshes (no geometry is rebuilt); the layer is rewritten under a temp name and renamed."""
    from pxr import Sdf, Usd
    lay, tt = _W["lay"], _W["tt"]
    t0 = time.time()
    rows = tt.building_meta_rows(_W["meta_dir"], key)
    path = lay.layer("city", key)
    stage = Usd.Stage.Open(path)
    names = ("valdrada:name", "valdrada:bldgclass", "valdrada:use", "valdrada:bin", "valdrada:bbl")
    for prim in stage.GetPrimAtPath("/Tile/Buildings").GetChildren():      # nothing stale survives a re-run
        for name in names:
            if prim.HasAttribute(name):
                prim.RemoveProperty(name)
    n = nbin = nbbl = 0
    for idx, row in rows.items():
        prim = stage.GetPrimAtPath(f"/Tile/Buildings/B{idx:04d}")
        if not prim:
            prim = stage.GetPrimAtPath(f"/Tile/Buildings/B{idx:04d}_Store")
        if not prim:
            continue
        for name, val in zip(names, (row["name"], row["bldgclass"], row["use"], row["bin"], row["bbl"])):
            prim.CreateAttribute(name, Sdf.ValueTypeNames.String).Set(val or "")
        n += 1
        nbin += bool(row["bin"])
        nbbl += bool(row["bbl"])
    tmp = lay.p("city", f".tmp{os.getpid()}_{key}.usdc")
    try:
        stage.GetRootLayer().Export(tmp)
        del stage
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)
    with open(lay.meta(key)) as fh:
        meta = json.load(fh)
    meta["metaBuildings"] = n
    meta["metaWithBin"] = nbin
    meta["metaWithBbl"] = nbbl
    meta["bytes"]["city"] = os.path.getsize(path)
    meta["bytesTotal"] = sum(meta["bytes"].values())
    write_json_atomic(lay.meta(key), meta)
    return dict(meta, seconds=round(time.time() - t0, 2))


def run_task(task):
    """Worker entry: ('near'|'far', key) -> result row. Never raises (a failing tile must not stop the run)."""
    kind, key = task
    t0 = time.time()
    try:
        with open(os.devnull, "w") as dn, contextlib.redirect_stdout(dn):
            meta = {"near": process_near, "far": process_far, "meta": process_meta, "furn": process_furn}[kind](key)
        return {"kind": kind, "key": key, "status": "ok", "seconds": meta["seconds"], "bytes": meta["bytesTotal"],
                "buildings": meta.get("buildings"), "uids": meta["uids"]["total"], "triangles": meta["triangles"],
                "metaBuildings": meta.get("metaBuildings"),
                "trees": meta.get("trees"), "furniture": meta.get("furniture"),
                "treePrototypes": meta.get("treePrototypes"), "treeCensus": meta.get("treeCensus")}
    except BaseException as e:                   # SystemExit from the writers included
        return {"kind": kind, "key": key, "status": "error", "seconds": round(time.time() - t0, 2),
                "error": f"{type(e).__name__}: {e}", "traceback": traceback.format_exc(limit=8)}


# ------------------------------------------------------------------ planning
def manifest_near():
    with open(os.path.join(TILES_DIR, "manifest.json")) as f:
        m = json.load(f)
    keys = sorted(m["tiles"], key=lambda k: split_key(k))
    return keys


def far_keys():
    out = []
    for fn in sorted(os.listdir(TILES_DIR)):
        mm = re.fullmatch(r"far_(-?\d+_-?\d+)\.bin", fn)
        if mm:
            out.append(mm.group(1))
    return sorted(out, key=split_key)


def rect_hits_bbox(rect, bbox):
    s, w, n, e = bbox
    xa, za = lonlat_to_xz(w, n)
    xb, zb = lonlat_to_xz(e, s)
    return rect[0] < xb and rect[2] > xa and rect[1] < zb and rect[3] > za


PILOT_LANDMARKS = [                              # (label, lat, lon)
    ("Midtown / Times Square", 40.7580, -73.9855), ("Midtown East", 40.7527, -73.9772),
    ("Lower Manhattan / Wall St", 40.7075, -74.0089), ("Battery Park (water edge)", 40.7033, -74.0170),
    ("Staten Island, St. George", 40.6437, -74.0735), ("Staten Island, Great Kills", 40.5540, -74.1500),
    ("Harlem (block centre)", 40.80955, -73.95905), ("Coney Island (water edge)", 40.5755, -73.9707),
    ("Rockaway (water edge)", 40.5830, -73.8200), ("Flushing", 40.7675, -73.8330),
]


def pilot_keys(all_keys, n=40):
    """n tiles spread over the five boroughs: landmark tiles first, then an even stride through each borough."""
    have = set(all_keys)
    chosen = []
    for _label, lat, lon in PILOT_LANDMARKS:
        k = lonlat_to_tile(lon, lat)
        if k in have and k not in chosen:
            chosen.append(k)
    by_b = {}
    for k in all_keys:
        by_b.setdefault(borough_of(k), []).append(k)
    boroughs = ["manhattan", "bronx", "brooklyn", "queens", "staten_island"]
    per = max(1, (n - len(chosen)) // len(boroughs))
    for b in boroughs:
        ks = by_b.get(b, [])
        step = max(1, len(ks) // per)
        for k in ks[::step][:per]:
            if k not in chosen:
                chosen.append(k)
    rest = [k for k in all_keys if k not in chosen]
    while len(chosen) < n and rest:
        chosen.append(rest.pop(len(rest) // 2))
    return chosen[:n]


def meta_ok(path, policy, far):
    """The meta (the resume marker) exists and was written by the same label policy (and far tiles uncut)."""
    try:
        with open(path) as fh:
            m = json.load(fh)
    except (OSError, ValueError):
        return False
    return m.get("labelPolicy") == policy and (not far or (m.get("farCut") == "none" and m.get("farCells") is True))


def is_done(lay, task, policy):
    kind, key = task
    if kind == "far":
        return meta_ok(lay.p("meta", f"far_{key}.json"), policy, True) and layer_opens(lay.layer("far", key))
    needed = [lay.layer(z, key) for z in ("city", "trees", "furn", "night")] + [lay.p("night", "lights", key + ".usdc")]
    needed += [lay.p("tiles", key + ".usda"), lay.p("tiles", key + "_night.usda"), lay.meta(key)]
    return (all(os.path.isfile(f) for f in needed) and all(layer_opens(f) for f in needed[:5])
            and meta_ok(lay.meta(key), policy, False))


# ------------------------------------------------------------------ shared assets
WRITABLE_SHARED = ("textures", "night/tex")      # workers add maps here, so they are never linked


def seed_shared(lay, log, shared_from=SRC_USD, link=False):
    """Copy the tile-independent assets from out/usd once (never modified there). link=True symlinks the read-only
    folders instead of copying them (tests)."""
    for rel in SHARED_COPIES:
        src, dst = os.path.join(shared_from, rel), lay.p(rel)
        if os.path.isdir(dst):
            continue
        if not os.path.isdir(src):
            raise SystemExit(f"shared assets missing: {src} (build out/usd first, see docs how-to/export-usd)")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if link and rel not in WRITABLE_SHARED:
            os.symlink(os.path.abspath(src), dst)
            log(f"shared     : linked {rel}")
            continue
        tmp = dst + ".copying"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(src, tmp)
        os.replace(tmp, dst)
        log(f"shared     : copied {rel}")
    sim_dst = lay.p("sim", "sim.usda")
    if not os.path.isfile(sim_dst):
        os.makedirs(lay.p("sim"), exist_ok=True)
        shutil.copyfile(os.path.join(shared_from, "sim", "sim.usda"), sim_dst + ".tmp")
        os.replace(sim_dst + ".tmp", sim_dst)
        log("shared     : copied sim/sim.usda")
    for sub in ("city", "trees", "furn", "night", "night/lights", "far", "tiles", "meta", "districts"):
        os.makedirs(lay.p(sub), exist_ok=True)
        for f in os.listdir(lay.p(sub)):                      # temp layers of an interrupted run
            if f.startswith(".tmp"):
                with contextlib.suppress(OSError):
                    os.remove(lay.p(sub, f))


def finalize_tree_models(lay, rows, log):
    """Every tree prototype a tile uses must exist; write any the seed (the 24-tile block) did not have."""
    used = set()
    for r in rows:
        used |= set((r.get("treePrototypes") or {}))
    for f in os.listdir(lay.p("meta")):
        if f.endswith(".json") and not f.startswith("far_"):
            with open(lay.p("meta", f)) as fh:
                used |= set(json.load(fh).get("treePrototypes", {}))
    tr = None
    for pid in sorted(used):
        if not os.path.isfile(lay.p("trees", "models", pid + ".usda")):
            if tr is None:
                os.chdir(REPO)
                import trees_to_usd as tr
            tr.write_proto(pid, lay.p("trees"))
            log(f"trees      : wrote missing prototype {pid}")


# ------------------------------------------------------------------ the pool
def run_pool(lay, tasks, workers, near_keys, policy, meta_dir, log, progress_path):
    """Run tasks in a spawn pool, at most 2*workers in flight; a crashed worker costs only its in-flight tiles
    (each is retried once in a fresh pool). Returns the result rows."""
    results = []
    attempts = {}
    queue = list(tasks)
    total = len(tasks)
    t_start = time.time()
    done_secs = 0.0
    ctx = multiprocessing.get_context("spawn")
    prog = open(progress_path, "a", buffering=1)

    def record(row):
        nonlocal done_secs
        results.append(row)
        out = {k: v for k, v in row.items() if k not in ("treeCensus", "treePrototypes")}
        out["t"] = datetime.datetime.now().isoformat(timespec="seconds")
        prog.write(json.dumps(out) + "\n")
        done_secs += row.get("seconds", 0.0)
        n = len(results)
        el = time.time() - t_start
        eta = el / n * (total - n)
        if row["status"] == "ok":
            log(f"[{n:5d}/{total}] ok    {row['kind']:4s} {row['key']:>8s} {row['seconds']:6.1f}s "
                f"{row['bytes'] / 1e6:7.2f} MB bldg={row.get('buildings')} uids={row.get('uids')}  eta {eta / 3600:.2f} h")
        else:
            log(f"[{n:5d}/{total}] FAIL  {row['kind']:4s} {row['key']:>8s} {row['error']}")

    while queue:
        pool = cf.ProcessPoolExecutor(max_workers=workers, mp_context=ctx, initializer=init_worker,
                                      initargs=(lay.root, near_keys, policy, meta_dir), max_tasks_per_child=250)
        inflight = {}
        broken = False
        try:
            while (queue or inflight) and not broken:
                while queue and len(inflight) < workers * 2:
                    t = queue.pop(0)
                    inflight[pool.submit(run_task, t)] = t
                finished, _ = cf.wait(inflight, return_when=cf.FIRST_COMPLETED)
                for fut in finished:
                    t = inflight.pop(fut)
                    try:
                        record(fut.result())
                    except BrokenProcessPool:
                        broken = True
                        inflight[fut] = t
                    except BaseException as e:
                        record({"kind": t[0], "key": t[1], "status": "error", "seconds": 0.0,
                                "error": f"{type(e).__name__}: {e}"})
        finally:
            pool.shutdown(wait=not broken, cancel_futures=True)
        if broken:
            log("pool      : a worker died; running its in-flight tiles one at a time to find the crasher")
            for fut, t in inflight.items():
                if fut.done() and not fut.cancelled() and fut.exception() is None:
                    record(fut.result())
                    continue
                single = cf.ProcessPoolExecutor(max_workers=1, mp_context=ctx, initializer=init_worker,
                                                initargs=(lay.root, near_keys, policy, meta_dir))
                try:
                    record(single.submit(run_task, t).result())
                except BrokenProcessPool:
                    record({"kind": t[0], "key": t[1], "status": "error", "seconds": 0.0,
                            "error": "the worker process died on this tile (crash)"})
                finally:
                    single.shutdown(wait=False, cancel_futures=True)
    prog.close()
    return results


# ------------------------------------------------------------------ stages
def load_metas(lay):
    near, far = {}, {}
    for f in sorted(os.listdir(lay.p("meta"))):
        if not f.endswith(".json"):
            continue
        with open(lay.p("meta", f)) as fh:
            m = json.load(fh)
        (far if m.get("kind") == "far" else near)[m["key"]] = m
    return near, far


def split_districts(keys, uids, budget, max_tiles):
    """Recursive bisection of a tile set along its longer side (cost-balanced) until a part has <= max_tiles tiles
    and <= budget uids. A single tile over budget stays alone (reported)."""
    def rec(ks):
        cost = sum(uids[k] for k in ks)
        if len(ks) <= 1 or (len(ks) <= max_tiles and cost <= budget):
            return [ks]
        xs = [split_key(k)[0] for k in ks]
        zs = [split_key(k)[1] for k in ks]
        axis = 0 if (max(xs) - min(xs)) >= (max(zs) - min(zs)) else 1
        ks = sorted(ks, key=lambda k: (split_key(k)[axis], split_key(k)[1 - axis]))
        half, acc, cut = cost / 2.0, 0, 1
        for i, k in enumerate(ks):
            acc += uids[k]
            if acc >= half:
                cut = i + 1
                break
        cut = min(max(cut, 1), len(ks) - 1)
        return rec(ks[:cut]) + rec(ks[cut:])
    return rec(sorted(keys, key=split_key))


def usda_value(v):
    """A customLayerData / customData value as usda text (str, bool, int, float, list of str)."""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(json.dumps(x, ensure_ascii=False) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)


def usda_dict(d, indent):
    pad = " " * indent
    kinds = {str: "string", bool: "bool", int: "int", float: "double", list: "string[]", tuple: "string[]"}
    lines = []
    for k, v in d.items():
        lines.append(f"{pad}    {kinds[type(v)]} {k} = {usda_value(v)}")
    return f"{pad}{{\n" + "\n".join(lines) + f"\n{pad}}}"


def write_stage(lay, path, tiles, far_tiles, origins, far_origins, night, with_sim, cam_xz, meta, hide_far=()):
    """Write one stage as usda text (authoring 3,500 prims through the Usd API recomposes on every edit and is slow):
    /World/Tiles/T.. payloads (origin translate), /World/Far/F.. payloads (+ `active = false` overs on the far cells in
    `hide_far`), /Sim, /Cam, /Sun, /Sky. The payload paths are relative to `path`'s folder."""
    from pxr import Gf
    rel = os.path.relpath(lay.root, os.path.dirname(path)).replace(os.sep, "/")
    suffix = "_night" if night else ""
    hide = {}
    for cp in hide_far:                                  # /World/Far/F<..>/C<..> -> {F<..>: [C<..>]}
        _w, _f, fname, cname = cp.strip("/").split("/")[0:4]
        hide.setdefault(fname, []).append(cname)

    def xf(name, ox, oz, payload, data):
        return (f'        def Xform "{name}" (\n            customData = {{\n                string {data[0]} = "{data[1]}"\n'
                f'            }}\n            prepend payload = @{payload}@\n        )\n        {{\n'
                f'            double3 xformOp:translate = ({ox!r}, 0, {oz!r})\n'
                f'            uniform token[] xformOpOrder = ["xformOp:translate"]\n')

    out = ['#usda 1.0\n(\n    customLayerData = ' + usda_dict(meta, 4).lstrip() + '\n    defaultPrim = "World"\n'
           '    endTimeCode = 1199\n    framesPerSecond = 20\n    metersPerUnit = 1\n    startTimeCode = 0\n'
           '    timeCodesPerSecond = 20\n    upAxis = "Y"\n)\n\ndef Xform "World"\n{\n    def Xform "Tiles"\n    {\n']
    for key in tiles:
        ox, oz = origins[key]
        out.append(xf(prim_name(key), ox, oz, f"{rel}/tiles/{key}{suffix}.usda", ("tile", key)) + "        }\n\n")
    out.append("    }\n")
    if far_tiles:
        out.append('\n    def Xform "Far"\n    {\n')
        for key in far_tiles:
            ox, oz = far_origins[key]
            fname = "F" + key.replace("-", "n")
            body = xf(fname, ox, oz, f"{rel}/far/{key}.usdc", ("farTile", key))
            for cname in sorted(hide.get(fname, [])):
                body += f'\n            over "{cname}" (\n                active = false\n            )\n            {{\n            }}\n'
            out.append(body + "        }\n\n")
        out.append("    }\n")
    out.append("}\n")
    if with_sim:
        out.append(f'\ndef Xform "Sim" (\n    prepend payload = @{rel}/sim/sim.usda@\n)\n{{\n}}\n')
    cx, cz = cam_xz
    m = Gf.Matrix4d().SetLookAt(Gf.Vec3d(cx - 300, 380, cz + 700), Gf.Vec3d(cx, 5, cz), Gf.Vec3d(0, 1, 0)).GetInverse()
    rows = ", ".join("(" + ", ".join(repr(m[i][j]) for j in range(4)) + ")" for i in range(4))
    out.append('\ndef Camera "Cam"\n{\n    float2 clippingRange = (0.5, 40000)\n    float focalLength = 18\n'
               f'    matrix4d xformOp:transform = ( {rows} )\n    uniform token[] xformOpOrder = ["xformOp:transform"]\n}}\n')
    out.append('\ndef DistantLight "Sun"\n{\n    float inputs:angle = 1.2\n    float inputs:exposure = 8.3\n'
               '    float inputs:intensity = 3\n    float3 xformOp:rotateXYZ = (-50, 30, 0)\n'
               '    uniform token[] xformOpOrder = ["xformOp:rotateXYZ"]\n}\n')
    out.append('\ndef DomeLight "Sky"\n{\n    float inputs:intensity = 600\n}\n')   # Kit's host builds the real dome
    write_text_atomic(path, "".join(out))


def check_crate_versions(lay):
    """Crate version of every .usdc under the output (bytes 8..10 of the file); Isaac Sim 4.5's USD reads <= 0.8.0."""
    seen, too_new, n = {}, [], 0
    for zone in ("city", "trees", "furn", "night", "night/lights", "far"):
        d = lay.p(zone)
        for f in os.listdir(d):
            if not f.endswith(".usdc") or f.startswith(".tmp"):
                continue
            with open(os.path.join(d, f), "rb") as fh:
                head = fh.read(11)
            n += 1
            if head[:8] != b"PXR-USDC":
                too_new.append(f"{zone}/{f}: not a usdc crate")
                continue
            v = tuple(head[8:11])
            seen["%d.%d.%d" % v] = seen.get("%d.%d.%d" % v, 0) + 1
            if v > MAX_CRATE:
                too_new.append(f"{zone}/{f}: crate {v}")
    return {"files": n, "versions": seen, "maxAllowed": "%d.%d.%d" % MAX_CRATE, "tooNew": too_new}


def far_tile_prim(fkey):
    return f"/World/Far/F{fkey.replace('-', 'n')}"


def far_cell_path(fkey, near_key):
    """/World/Far/F<fx>_<fz>/C<tx>_<tz>: the far cell over near tile (tx, tz); '-' is written 'n' in both names."""
    return far_tile_prim(fkey) + "/C" + "_".join(p.replace("-", "n") for p in near_key.split("_"))


def far_cells_doc(far):
    """far tile -> its 512 m cell prims, and near tile key -> (far tile, cell prim path): what a renderer needs to
    hide a far cell exactly while its near tile is resident."""
    tiles, by_near = {}, {}
    for fkey in sorted(far, key=split_key):
        cells = {}
        for nk, c in sorted(far[fkey].get("cells", {}).items(), key=lambda kv: split_key(kv[0])):
            path = far_cell_path(fkey, nk)
            cells[nk] = {"prim": path, "layerPrim": c["prim"], "buildings": c["buildings"], "triangles": c["triangles"]}
            by_near[nk] = {"farTile": fkey, "prim": path}
        tiles[fkey] = {"prim": far_tile_prim(fkey), "payload": f"far/{fkey}.usdc", "cells": cells}
    return {"generator": "valdrada tools/usd/city_full_to_usd.py",
            "scheme": "far tile F<fx>_<fz> (2048 m, payload far/<fx>_<fz>.usdc) holds one child prim per 512 m near cell "
                      "that has far content: /World/Far/F<fx>_<fz>/C<tx>_<tz>, named after the near tile <tx>_<tz> "
                      "(T<tx>_<tz> -> C<tx>_<tz>), '-' written 'n' in every prim name. In the layer the prim is "
                      "/Far/C<tx>_<tz>; its children Walls, Roofs, Terrain, Water are labelled as containers. A "
                      "building belongs to the cell of its footprint centre; terrain and water to the cell of their "
                      "64 m grid cell. Hide with active=false while the near tile is resident.",
            "cellToFarTile": by_near, "farTiles": tiles}


def write_stages(lay, uid_budget, log):
    near, far_all = load_metas(lay)
    far = {k: m for k, m in far_all.items() if m["triangles"]}       # a far tile fully under near tiles is empty
    if not near:
        log("stages     : no finished tiles, nothing to compose")
        return None
    for f in os.listdir(lay.p("districts")):                  # stages of an earlier, differently split run
        if f.endswith(".usda"):
            os.remove(lay.p("districts", f))
    origins = {k: tuple(m["origin"]) for k, m in near.items()}
    far_origins = {k: tuple(m["origin"]) for k, m in far.items()}
    uids = {k: m["uids"]["total"] for k, m in near.items()}
    keys = sorted(near, key=split_key)
    open_hint = ("Payloads are not loaded by default only if the stage is OPENED with load-none: "
                 "omni.usd.get_context().open_stage(path, omni.usd.UsdContextInitialLoadSet.LOAD_NONE), the Open "
                 "dialog's payload option, or Usd.Stage.Open(path, Usd.Stage.LoadNone); then Load() the tiles wanted")
    sky = "sky/partly_cloudy_clamped.exr"
    master_meta = {"generator": "valdrada tools/usd/city_full_to_usd.py", "tileCount": len(keys),
                   "farTileCount": len(far), "farTilesConverted": len(far_all), "tileSize": TILE, "farTileSize": FAR_TILE, "openHint": open_hint,
                   "skyDome": sky, "worldFrame": "metres, x east, y up, z south; tile prim = origin translate + payload"}
    cx, cz = lonlat_to_xz(-73.95905, 40.80955)
    for night in (False, True):
        write_stage(lay, lay.p("scene_full" + ("_night" if night else "") + ".usda"), keys, sorted(far, key=split_key),
                    origins, far_origins, night, True, (cx, cz), dict(master_meta, night=night))
    log(f"stages     : scene_full.usda / scene_full_night.usda ({len(keys)} tiles, {len(far)} far tiles)")
    write_json_atomic(lay.p("far_cells.json"), far_cells_doc(far))

    by_b = {}
    for k in keys:
        by_b.setdefault(near[k]["borough"], []).append(k)
    districts = []
    block = {tkey(a, b) for a in range(0, 5) for b in range(-8, -3)}
    for b in sorted(by_b):
        parts = split_districts(by_b[b], uids, uid_budget, MAX_DISTRICT_TILES)
        parts.sort(key=lambda ks: (sum(split_key(k)[1] for k in ks) / len(ks), sum(split_key(k)[0] for k in ks) / len(ks)))
        for i, ks in enumerate(parts, 1):
            name = f"{b}_{i:03d}"
            x0 = min(tile_rect(k)[0] for k in ks)
            z0 = min(tile_rect(k)[1] for k in ks)
            x1 = max(tile_rect(k)[2] for k in ks)
            z1 = max(tile_rect(k)[3] for k in ks)
            lon0, lat1 = xz_to_lonlat(x0, z0)          # north-west corner
            lon1, lat0 = xz_to_lonlat(x1, z1)          # south-east corner
            cxz = ((x0 + x1) / 2.0, (z0 + z1) / 2.0)
            nfar = [f for f in far if far[f] and tile_rect(f, FAR_TILE)[0] < x1 + FAR_TILE and
                    tile_rect(f, FAR_TILE)[2] > x0 - FAR_TILE and tile_rect(f, FAR_TILE)[1] < z1 + FAR_TILE and
                    tile_rect(f, FAR_TILE)[3] > z0 - FAR_TILE]
            sim = bool(block & set(ks))
            hide = sorted(far_cell_path(f, k) for f in nfar for k in ks if k in far[f].get("cells", {}))
            total = sum(uids[k] for k in ks)
            meta = {"generator": "valdrada tools/usd/city_full_to_usd.py", "district": name, "tiles": list(ks),
                    "semanticUids": total, "openHint": "open normally: every payload loads (<= 36 tiles)"}
            for night in (False, True):
                write_stage(lay, lay.p("districts", name + ("_night" if night else "") + ".usda"), ks,
                            sorted(nfar, key=split_key), origins, far_origins, night, sim, cxz, dict(meta, night=night),
                            hide_far=hide)
            districts.append({
                "name": name, "borough": b, "area": landmark_near(*cxz), "stage": f"districts/{name}.usda",
                "stageNight": f"districts/{name}_night.usda", "tiles": ks, "tileCount": len(ks),
                "bounds": {"lat": [round(lat0, 6), round(lat1, 6)], "lon": [round(lon0, 6), round(lon1, 6)],
                           "x": [x0, x1], "z": [z0, z1]},
                "buildings": sum(near[k]["buildings"] for k in ks), "semanticUids": total,
                "uidsByLayer": {z: sum(near[k]["uids"][z] for k in ks) for z in ("city", "trees", "furn")},
                "underKitLimit": total < KIT_UID_LIMIT, "farTiles": sorted(nfar, key=split_key), "hasSim": sim, "deactivatedFarCells": hide,
                "bytes": sum(near[k]["bytesTotal"] for k in ks)})
    tb = sum(m["buildings"] for m in near.values())
    crate = check_crate_versions(lay)
    log(f"crate      : {crate['files']} usdc files, versions {crate['versions']}, newer than "
        f"{crate['maxAllowed']}: {len(crate['tooNew'])}")
    doc = {"generator": "valdrada tools/usd/city_full_to_usd.py", "uidBudget": uid_budget, "kitUidLimit": KIT_UID_LIMIT,
           "usdcCrate": crate,
           "labelPolicy": sorted({m.get("labelPolicy", "full") for m in near.values()}),
           "farTiles": {"converted": len(far_all), "withGeometry": len(far), "cutOutUnderNearTiles": False,
                        "splitIntoNearCells": True, "cellMap": "far_cells.json"},
           "buildingMetadata": {"tiles": len(near), "tilesWithMetadata": sum(1 for m in near.values() if m["metaBuildings"]),
                                "buildings": tb, "buildingsWithMetadata": sum(m["metaBuildings"] for m in near.values()),
                                "source": "client/public/data/buildings_meta/ (valdrada:name/bldgclass/use/bin/bbl)"},
           "maxTilesPerDistrict": MAX_DISTRICT_TILES,
           "note": "uid budget leaves room for actor pools (tools/usd/omniverse/uid_census.py); boroughs are "
                   "assigned from the tile centre by nearest anchor (approximate); districts bisect each borough",
           "districts": districts}
    write_json_atomic(lay.p("districts.json"), doc)
    over = [d["name"] for d in districts if not d["underKitLimit"]]
    log(f"stages     : {len(districts)} districts (+ night variants) in districts.json; over the Kit limit: "
        f"{', '.join(over) if over else 'none'}")
    return doc


# ------------------------------------------------------------------ main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=OUT, help="output root (default out/usd_full)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--only", nargs="+", default=None,
                    help="tile keys to convert (2_-6); far tiles as far_<fx>_<fz>")
    ap.add_argument("--bbox", default=None, help="S,W,N,E in degrees: tiles (and far tiles) overlapping the box")
    ap.add_argument("--limit", type=int, default=None, help="convert at most N near tiles (after resume skipping)")
    ap.add_argument("--pilot", type=int, default=None, metavar="N",
                    help="N tiles spread over the five boroughs (Midtown, Lower Manhattan, Staten Island, water edges)")
    ap.add_argument("--no-far", action="store_true", help="skip the far tiles")
    ap.add_argument("--far-only", action="store_true", help="convert only the far tiles")
    ap.add_argument("--force", action="store_true", help="redo tiles that are already complete")
    ap.add_argument("--only-layer", choices=("furn",), default=None,
                    help="rewrite one layer of the finished tiles and nothing else (furn: only the prototypes a tile uses, relabelled; "
                         "resumable; run the --stages-only pass after if districts.json counts matter)")
    ap.add_argument("--stages-only", action="store_true", help="only (re)write scene_full*.usda and districts")
    ap.add_argument("--no-stages", action="store_true", help="do not write stages after the conversion")
    ap.add_argument("--label-policy", choices=("class", "full"), default="class",
                    help="class: class-only semantic labels (one carrier per class per tile, instancers unlabelled); "
                         "full: the 24-tile exporter's per-prim labels (charges one uid per building and per instance)")
    ap.add_argument("--building-meta-dir", default=None,
                    help="folder of per-tile building metadata shards <tile key>.json + index.json "
                         "(tools/metadata/build_building_meta.py; default client/public/data/buildings_meta); "
                         "joined while converting, and by --meta-only")
    ap.add_argument("--meta-only", action="store_true",
                    help="only write valdrada:* building metadata from --building-meta-dir onto the existing city layers")
    ap.add_argument("--shared-from", default=SRC_USD, help="the 24-tile export the shared assets are copied from")
    ap.add_argument("--link-shared", action="store_true", help="symlink the read-only shared folders (tests)")
    ap.add_argument("--uid-budget", type=int, default=60000,
                    help="semantic uids per district stage (Kit's limit is 65,533; the rest is for actors)")
    a = ap.parse_args(argv)

    os.chdir(REPO)
    lay = Layout(os.path.abspath(a.out))
    os.makedirs(lay.root, exist_ok=True)
    if os.path.abspath(lay.root) == os.path.abspath(SRC_USD):
        raise SystemExit("refusing to write into out/usd")

    def log(*m):
        print(time.strftime("%H:%M:%S"), *m, flush=True)

    pid_file = lay.p("export.pid")
    if not a.stages_only and os.path.isfile(pid_file):
        try:
            old = int(Path(pid_file).read_text().strip())
            os.kill(old, 0)
            if old != os.getpid():
                raise SystemExit(f"another export is running (pid {old}); {pid_file}")
        except (ValueError, ProcessLookupError, PermissionError):
            pass
    if not a.stages_only:
        write_text_atomic(pid_file, str(os.getpid()) + "\n")

    if a.stages_only:
        write_stages(lay, a.uid_budget, log)
        return 0

    meta_dir = os.path.abspath(a.building_meta_dir or BUILDING_META_DIR)
    if a.meta_only and not os.path.isdir(meta_dir):
        raise SystemExit(f"--meta-only: no shard folder {meta_dir}")
    seed_shared(lay, log, os.path.abspath(a.shared_from), a.link_shared)
    all_near = manifest_near()
    all_far = far_keys()
    near_sel, far_sel = all_near, all_far
    if a.pilot:
        near_sel = pilot_keys(all_near, a.pilot)
        far_sel = []
    if a.only:
        wanted = set(a.only)
        near_sel = [k for k in all_near if k in wanted]
        far_sel = [k for k in all_far if "far_" + k in wanted]
        unknown = wanted - set(near_sel) - {"far_" + k for k in far_sel}
        if unknown:
            raise SystemExit(f"unknown tile keys: {sorted(unknown)}")
    if a.bbox:
        bb = [float(v) for v in a.bbox.split(",")]
        near_sel = [k for k in near_sel if rect_hits_bbox(tile_rect(k), bb)]
        far_sel = [k for k in far_sel if rect_hits_bbox(tile_rect(k, FAR_TILE), bb)] if not a.only else far_sel
    if a.no_far or a.pilot or a.limit:
        far_sel = [] if not a.only else far_sel
    if a.far_only:
        near_sel = []
    tasks = [("far", k) for k in far_sel] + [("near", k) for k in near_sel]    # far first: the heavy ones
    if a.meta_only:
        tasks = [("meta", k) for k in near_sel if os.path.isfile(lay.meta(k))]
    if a.only_layer == "furn":          # resumable: a tile whose meta says `furnProtos: used` is done (--force redoes it)
        def furn_todo(k):
            if not os.path.isfile(lay.meta(k)):
                return False
            with open(lay.meta(k)) as fh:
                return a.force or json.load(fh).get("furnProtos") != "used"
        tasks = [("furn", k) for k in near_sel if furn_todo(k)]
    skipped = 0
    if not a.force:
        todo = []
        with open(lay.p("progress.jsonl"), "a") as prog:
            for t in tasks:
                if t[0] not in ("meta", "furn") and is_done(lay, t, a.label_policy):
                    skipped += 1
                    mp = lay.meta(t[1]) if t[0] == "near" else lay.p("meta", f"far_{t[1]}.json")
                    with open(mp) as fh:
                        m = json.load(fh)
                    prog.write(json.dumps({
                        "kind": t[0], "key": t[1], "status": "skipped", "seconds": 0.0, "bytes": m["bytesTotal"],
                        "buildings": m.get("buildings"), "uids": m["uids"]["total"],
                        "t": datetime.datetime.now().isoformat(timespec="seconds")}) + "\n")
                else:
                    todo.append(t)
        tasks = todo
    if a.limit is not None:
        far_t = [t for t in tasks if t[0] == "far"]
        near_t = [t for t in tasks if t[0] != "far"][:a.limit]      # near, furn (--only-layer) or meta tasks
        tasks = far_t + near_t
    log(f"plan       : {len([t for t in tasks if t[0] != 'far'])} near + {len([t for t in tasks if t[0] == 'far'])} far "
        f"tiles to convert, {skipped} already complete, {a.workers} workers -> {lay.root}")
    t0 = time.time()
    results = run_pool(lay, tasks, a.workers, all_near, a.label_policy, meta_dir, log, lay.p("progress.jsonl")) if tasks else []
    failed = [r for r in results if r["status"] != "ok"]
    ok = [r for r in results if r["status"] == "ok"]
    finalize_tree_models(lay, ok, log)
    if ok:
        n = [r for r in ok if r["kind"] == "near"]
        if n:
            log(f"summary    : {len(n)} near tiles, mean {sum(r['seconds'] for r in n) / len(n):.1f} s/tile (per worker), "
                f"{sum(r['bytes'] for r in n) / len(n) / 1e6:.2f} MB/tile, wall {(time.time() - t0) / 60:.1f} min")
    if not a.no_stages:
        write_stages(lay, a.uid_budget, log)
    if failed:
        log(f"FAILED     : {len(failed)} tiles")
        for r in failed:
            log(f"  {r['kind']} {r['key']}: {r['error']}")
        write_json_atomic(lay.p("failed.json"), [{k: r[k] for k in r if k != 'treeCensus'} for r in failed])
    elif os.path.isfile(lay.p("failed.json")) and results:
        os.remove(lay.p("failed.json"))
    log("done")
    with contextlib.suppress(OSError):
        if os.path.isfile(pid_file) and Path(pid_file).read_text().strip() == str(os.getpid()):
            os.remove(pid_file)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
