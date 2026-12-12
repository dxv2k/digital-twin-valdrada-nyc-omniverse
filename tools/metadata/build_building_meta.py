#!/usr/bin/env python3
"""Per-building metadata for the compiled tiles, every tile of the city: name, use class, BIN/BBL, address, year, floors, height.

    cd /tmp && nice -n 10 ~/.local/bin/uv run --no-config --no-project --with shapely --with numpy \
        python -u <repo>/tools/metadata/build_building_meta.py            # every tile in client/public/tiles/manifest.json
    ... build_building_meta.py --tiles block                               # the 24-tile Harlem block only

The 44-byte tile record carries no building identity (out/spikes/building_metadata/REPORT.md). This recovers it from
the artifacts that exist: every compiled building footprint (client/public/tiles/t_<ix>_<iz>.bin, bldgXZ + bholes) is
matched in space against the NYC building footprint layer (OTI BUILDING: NAME, BIN, BBL, construction year) and the
footprint's lot is joined to MapPLUTO by BBL (BldgClass, LandUse, Address, YearBuilt). Where the footprint's BBL is not
a MapPLUTO lot (a condo billing BBL) the PLUTO lot that holds the building's representative point supplies the PLUTO
facts (`pluto_join` = "lot"; the BBL stays the footprint's). A compiled building whose footprint matches no raw
footprint (the compiler's OSM gap-fill) takes the PLUTO lot that holds it (`match` = "lot": BBL and PLUTO facts, no
BIN, no footprint name). A building with a landmark id and no footprint name takes the landmark registry's name
(client/src/shared/landmarkSpec.js).

Sources (NYC Open Data terms, attribution): the Socrata endpoints answer 403 from some hosts, so both layers are read
from NYC's ArcGIS feature services. Footprints: the official OTI layer BUILDING_view (org maps.nyc.data,
services6.arcgis.com/yG5s3afENB5iO9fj), else a third-party mirror (--footprint-layer mirror, services2 NYC_Building_Footprint:
its owner cannot be verified and its last edit is older). MapPLUTO: NYC DCP's own service (services5.arcgis.com/
GfwWNkhOj9bNBqoJ). The index's `sources` records each service URL, its lastEditDate, its feature count, the MapPLUTO
release (the Version column of the pulled lots) and DCP's disclaimer.

Stages (each resumable; `--stage` runs one, the default runs all four):
  fetch  both layers whole, 2000 features a page keyed on OBJECTID, politely (one request at a time per layer, --pause
         between them); every page is cached as the server's gzip under <cache>/city/ and never pulled twice
         (--refresh pulls again). Roughly 540 footprint and 430 MapPLUTO pages.
  bin    the cached pages binned into 2048 m cells (4 x 4 tiles, the manifest's macro size, with a 128 m margin) as
         pickles, so a join worker reads one cell and not the city.
  join   per cell, in a pool of --jobs processes (default 3): every compiled building of the cell's tiles is matched,
         one shard per tile. A tile whose shard and stats already exist is skipped (--force joins it again), so an
         interrupted run continues where it stopped.
  index  index.json from the per-tile stats of every shard present, and the match report.

Output (the runtime sidecar core/api/buildings.mjs serves, tools/usd/tile_to_usd.py --building-meta reads, the SDK's
World.get_buildings answers from): the directory client/public/data/buildings_meta/ with
  index.json     version, frame, sources, row field names, the class and land-use tables, totals, per-borough totals and
                 per tile: building count, match counts and the buildings' bounding box (the core's spatial lookup)
  <tx>_<tz>.json one shard per tile, {"tile": "1_-5", "rows": [[...]]}; a building is `<tile>:<index>` (the compiled
                 record's index, the same key segRender and the cell sidecar use; the USD prim is /Tile/Buildings/B<index:04d>)
and out/spikes/building_metadata/match_report.json (city, per-borough and block totals, tiles under 95 % matched,
unmatched list). The shards of the whole city are several hundred MB: they are not committed (.gitignore); this tool
rebuilds them. Frame: the API's ENU metres (x east, y north) from 40.7831 N, 73.9712 W, z the base elevation.
"""
import argparse
import glob
import gzip
import json
import math
import multiprocessing
import os
import pickle
import re
import socket
import struct
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

import numpy as np
from shapely import STRtree
from shapely.geometry import MultiPolygon, Polygon, Point
from shapely.validation import make_valid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pluto_classes  # noqa: E402

REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
LAT0, LON0 = 40.7831, -73.9712
M_LAT = 111132.0
M_LON = 111320.0 * math.cos(LAT0 * math.pi / 180.0)
TILE = 512.0
CELL_TILES = 4                  # a join unit is 4 x 4 tiles (2048 m, the manifest's macro size)
CELL = TILE * CELL_TILES
CELL_MARGIN = 128.0             # raw features within this of a cell are in its bin: more than the 100 m a match can reach
MAGIC = 0x43544C31
VERSION = 3
UA = {"User-Agent": "valdrada-building-meta/1", "Accept-Encoding": "gzip"}

# footprint layers: the official OTI layer first; the mirror is an explicit choice (its attribute names differ)
FOOTPRINT_LAYERS = {
    "oti": dict(base="https://services6.arcgis.com/yG5s3afENB5iO9fj/arcgis/rest/services/BUILDING_view/FeatureServer/0",
                oid="OBJECTID", year="CONSTRUCTION_YEAR", bbls=("MAPPLUTO_BBL", "BASE_BBL"), owner="NYC OTI (maps.nyc.data)",
                fields="NAME,BIN,CONSTRUCTION_YEAR,HEIGHT_ROOF,GROUND_ELEVATION,BASE_BBL,MAPPLUTO_BBL,FEATURE_CODE,LAST_STATUS_TYPE,DOITT_ID"),
    "mirror": dict(base="https://services2.arcgis.com/IsDCghZ73NgoYoz5/ArcGIS/rest/services/NYC_Building_Footprint/FeatureServer/0",
                   oid="FID", year="CNSTRCT_YR", bbls=("MPLUTO_BBL", "BASE_BBL"), owner="unverified third-party ArcGIS org",
                   fields="NAME,BIN,CNSTRCT_YR,HEIGHTROOF,GROUNDELEV,BASE_BBL,MPLUTO_BBL,FEAT_CODE,LSTSTATYPE,DOITT_ID"),
}
PLUTO_BASE = "https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/MAPPLUTO/FeatureServer/0"
PLUTO_FIELDS = "BBL,BldgClass,LandUse,Address,YearBuilt,NumFloors,Version"
PLUTO_DISCLAIMER = ("MapPLUTO is provided by the NYC Department of City Planning for informational purposes only; DCP does not "
                    "warrant its completeness, accuracy, content or fitness for any purpose.")

# the 24-tile Harlem block: 5 x 5 tiles round W 120th St & Amsterdam Ave, less the uncompiled corner 0_-8
BLOCK = [f"{ix}_{iz}" for ix in range(0, 5) for iz in range(-8, -3) if f"{ix}_{iz}" != "0_-8"]
# the first digit of a BBL
BOROUGHS = {"1": "Manhattan", "2": "Bronx", "3": "Brooklyn", "4": "Queens", "5": "Staten Island", "": "outside the city layers"}
LOW_MATCH = 0.95                # a tile under this footprint match rate is listed in the report
NEAR_LOT = 50.0                 # an unmatched building farther than this (m) from every MapPLUTO lot stands where the city has no tax lots

# the sidecar's row: one list per building, in this order (index.json `fields`)
FIELDS = ["index", "name", "name_src", "bin", "bbl", "bldgclass", "landuse", "address", "year", "floors", "height", "baseY",
          "x", "y", "area", "bbox", "match", "pluto_join", "ring", "holes"]

NUM_TYPES = {"Float32Array": "<f4", "Uint8Array": "u1", "Uint32Array": "<u4", "Int16Array": "<i2", "Uint16Array": "<u2"}
BLDG_DTYPE = np.dtype([
    ("start", "<u4"), ("len", "<u2"), ("landmarkId", "<i2"), ("baseY", "<f4"), ("height", "<f4"),
    ("floors", "u1"), ("style", "u1"), ("r", "u1"), ("g", "u1"), ("b", "u1"), ("roofKind", "u1"), ("flags", "u1"),
    ("lit", "u1"), ("floorH", "<f4"), ("winW", "<f4"), ("storeH", "<f4"), ("blind", "<u4"),
    ("area", "<u2"), ("colorVar", "u1"), ("frontIdx", "u1"),
])
HOLE_DTYPE = np.dtype([("b", "<u4"), ("start", "<u4"), ("len", "<u2"), ("flags", "u1"), ("area4", "u1")])


# a footprint whose BIN is a borough's x000000 has no building identification number yet (DOITT placeholder)
def real_bin(v):
    s = str(int(v)) if v not in (None, "", 0) else ""
    return "" if not s or s.endswith("000000") else s


def log(*a):
    print(*a, flush=True)


# ArcGIS Online's IPv6 addresses do not answer from some hosts, and urllib tries them one after the other (minutes of
# SYN timeouts before the IPv4 address): resolve IPv4 only
_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = lambda host, port, family=0, *r, **k: _getaddrinfo(host, port, socket.AF_INET, *r, **k)


def write_atomic(path, data):
    """Write to a temp name and rename, so an interrupted run never leaves a half file that looks done."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)
    os.replace(tmp, path)


def tile_xy(key):
    ix, iz = key.split("_")
    return int(ix), int(iz)


# --------------------------------------------------------------------------- compiled tiles
def parse_tile(path):
    raw = open(path, "rb").read()
    magic, hlen = struct.unpack_from("<II", raw, 0)
    if magic != MAGIC:
        raise SystemExit(f"{path}: bad tile magic 0x{magic:08x}")
    header = json.loads(raw[8:8 + hlen].decode("utf-8"))
    base = 8 + hlen + ((4 - ((8 + hlen) % 4)) % 4)
    sec = {}
    for s in header["sections"]:
        if s["name"] in ("bldg", "bldgXZ", "bholes"):
            sec[s["name"]] = np.frombuffer(raw, dtype=np.dtype(NUM_TYPES[s["type"]]), count=s["length"], offset=base + s["offset"]).copy()
    return header, sec


def compiled_buildings(tile, tiles_dir):
    """Every compiled building of a tile as dicts with a shapely footprint in world metres (x east, z south)."""
    header, S = parse_tile(os.path.join(tiles_dir, f"t_{tile}.bin"))
    ox, oz = (float(v) for v in header["origin"])
    if "bldg" not in S or "bldgXZ" not in S:
        return []
    bldg = np.frombuffer(S["bldg"].tobytes(), dtype=BLDG_DTYPE)
    xz = S["bldgXZ"]
    holes = np.frombuffer(S["bholes"].tobytes(), dtype=HOLE_DTYPE) if "bholes" in S else np.zeros(0, HOLE_DTYPE)
    hole_map = {}
    for h in holes:
        hole_map.setdefault(int(h["b"]), []).append(xz[2 * int(h["start"]):2 * (int(h["start"]) + int(h["len"]))].reshape(-1, 2))
    out = []
    for i, rec in enumerate(bldg):
        s, n = int(rec["start"]), int(rec["len"])
        if n < 3:
            continue
        ring = xz[2 * s:2 * (s + n)].reshape(-1, 2).astype(np.float64)
        outer = [(ox + float(x), oz + float(z)) for x, z in ring]
        hs = [[(ox + float(x), oz + float(z)) for x, z in h] for h in hole_map.get(i, [])]
        poly = Polygon(outer, hs)
        if not poly.is_valid:
            poly = make_valid(poly)
        if poly.is_empty or poly.area <= 0:
            continue
        out.append({"tile": tile, "index": i, "poly": poly, "outer": outer, "holes": hs, "rec": rec})
    return out


# --------------------------------------------------------------------------- ArcGIS pulls (cached, resumable)
def page_path(cache_dir, name, seq):
    return os.path.join(cache_dir, f"{name}_{seq:05d}.json.gz")


def read_page(path):
    with open(path, "rb") as f:
        return json.loads(gzip.decompress(f.read()).decode("utf-8"))


def request_page(url, params, name, seq):
    """One feature page as (gzip bytes, parsed); 5 attempts with back-off."""
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers=UA)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                raw = r.read()
                gz = raw if r.headers.get("Content-Encoding") == "gzip" else gzip.compress(raw, 3)
            page = json.loads(gzip.decompress(gz).decode("utf-8"))
            if "error" in page:
                raise RuntimeError(page["error"])
            return gz, page
        except Exception as e:  # noqa: BLE001 network: retry with back-off
            if attempt == 4:
                raise
            log(f"  retry {name} page {seq}: {e}")
            time.sleep(5 * (attempt + 1))


def fetch_layer(url, out_fields, oid, cache_dir, name, refresh, pause):
    """Every feature of a layer, 2000 a page keyed on the object id (`OBJECTID > last`, ordered), each page cached as the
    server's gzip <cache_dir>/<name>_<seq>.json.gz. A cached page is not requested again, so a run continues where the
    last stopped. Coordinates are lon/lat to 7 places (1 cm). Returns the feature count."""
    seq, last, total = 0, -1, 0
    while True:
        path = page_path(cache_dir, name, seq)
        if os.path.isfile(path) and not refresh:
            page = read_page(path)
        else:
            q = dict(where=f"{oid} > {last}", outFields=f"{oid},{out_fields}", orderByFields=oid, resultRecordCount=2000,
                     returnGeometry="true", outSR=4326, geometryPrecision=7, f="json")
            gz, page = request_page(url + "/query", q, name, seq)
            write_atomic(path, gz)
            time.sleep(pause)
        got = page.get("features", [])
        total += len(got)
        if seq % 20 == 0 or not got:
            log(f"  {name}: page {seq} +{len(got)} ({total} features)")
        if not got or not page.get("exceededTransferLimit"):
            return total
        last = max(f["attributes"][oid] for f in got)
        seq += 1


def lonlat_ring_to_world(ring):
    return [((lon - LON0) * M_LON, -(lat - LAT0) * M_LAT) for lon, lat in ring]


def esri_to_polygon(rings):
    """An esri polygon (outer rings clockwise, holes counter-clockwise; lon/lat) as a shapely geometry in world metres."""
    outers, holes = [], []
    for r in rings:
        w = lonlat_ring_to_world(r)
        a = sum(w[k][0] * w[(k + 1) % len(w)][1] - w[(k + 1) % len(w)][0] * w[k][1] for k in range(len(w)))
        # world z points south, which mirrors the sense: an esri outer ring (clockwise on a lon/lat plane) is counter-clockwise here
        (outers if a > 0 else holes).append(w)
    if not outers:
        outers, holes = holes, []
    polys = [Polygon(o) for o in outers]
    for h in holes:
        hp = Polygon(h)
        for k, p in enumerate(polys):
            if p.contains(hp.representative_point()):
                polys[k] = p.difference(hp)
                break
    polys = [p if p.is_valid else make_valid(p) for p in polys]
    return polys[0] if len(polys) == 1 else MultiPolygon([q for p in polys for q in (p.geoms if hasattr(p, "geoms") else [p])])


def load_landmark_names():
    """id -> name from the landmark registry (a landmark id on a compiled building is +/- the entry's id)."""
    src = open(os.path.join(REPO, "client/src/shared/landmarkSpec.js"), encoding="utf-8").read()
    out = {}
    for m in re.finditer(r"""\{\s*id:\s*(\d+),\s*key:\s*'[^']*',\s*name:\s*(?:"([^"]*)"|'([^']*)')""", src):
        out[int(m.group(1))] = m.group(2) or m.group(3)
    return out


def num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def layer_info(base, cache_dir, tag, refresh):
    """The service's identity as recorded in the index: URL, layer name, lastEditDate (UTC date), feature count."""
    path = os.path.join(cache_dir, f"{tag}_layer.json")
    if os.path.isfile(path) and not refresh:
        return json.load(open(path))

    def get(url, **q):
        req = urllib.request.Request(url + "?" + urllib.parse.urlencode(dict(q, f="json")), headers={"User-Agent": UA["User-Agent"]})
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read().decode("utf-8"))
        if "error" in d:
            raise RuntimeError(d["error"])
        return d

    d = get(base)
    cnt = get(base + "/query", where="1=1", returnCountOnly="true")["count"]
    edit = (d.get("editingInfo") or {}).get("lastEditDate")
    info = {"url": base.rsplit("/", 1)[0], "layer": d.get("name"), "copyright": d.get("copyrightText") or None,
            "lastEditDate": time.strftime("%Y-%m-%d", time.gmtime(edit / 1000)) if edit else None,
            "feature_count": cnt, "pulled": time.strftime("%Y-%m-%d")}
    os.makedirs(cache_dir, exist_ok=True)
    write_atomic(path, json.dumps(info, indent=1))
    return info


def pick_footprint_layer(choice, cache_dir, refresh):
    for cand in (["oti", "mirror"] if choice == "auto" else [choice]):
        try:
            return cand, FOOTPRINT_LAYERS[cand], layer_info(FOOTPRINT_LAYERS[cand]["base"], cache_dir, cand, refresh)
        except Exception as e:  # noqa: BLE001 the service is unreachable: say so, try the next
            log(f"footprint layer {cand} unreachable: {e}")
    raise SystemExit("no footprint layer reachable")


# --------------------------------------------------------------------------- bin: raw pages -> 2048 m cells
def cell_path(cells_dir, kind, cx, cz):
    return os.path.join(cells_dir, f"{kind}_{cx}_{cz}.pkl")


def read_cell(path):
    out = []
    if os.path.isfile(path):
        with open(path, "rb") as f:
            while True:
                try:
                    out += pickle.load(f)
                except EOFError:
                    break
    return out


def bin_layer(kind, pages_name, cache_dir, cells_dir, keep):
    """Stream a layer's cached pages into the cells its features reach (their box grown by CELL_MARGIN). A record is
    (attributes, esri rings). Returns (feature count, Counter of the PLUTO Version column)."""
    buf, nbuf, count, versions = defaultdict(list), 0, 0, Counter()

    def flush():
        for (cx, cz), recs in buf.items():
            with open(cell_path(cells_dir, kind, cx, cz), "ab") as f:
                pickle.dump(recs, f, protocol=4)
        buf.clear()

    seq = 0
    while os.path.isfile(page_path(cache_dir, pages_name, seq)):
        for ft in read_page(page_path(cache_dir, pages_name, seq)).get("features", []):
            g = ft.get("geometry")
            rings = g.get("rings") if g else None
            if not rings:
                continue
            at = ft["attributes"]
            if kind == "lots":
                if not at.get("BBL"):
                    continue
                versions[at.get("Version") or ""] += 1
            lons = [p[0] for r in rings for p in r]
            lats = [p[1] for r in rings for p in r]
            x0, x1 = (min(lons) - LON0) * M_LON - CELL_MARGIN, (max(lons) - LON0) * M_LON + CELL_MARGIN
            z0, z1 = -(max(lats) - LAT0) * M_LAT - CELL_MARGIN, -(min(lats) - LAT0) * M_LAT + CELL_MARGIN
            rec = ({k: at.get(k) for k in keep}, rings)
            for cx in range(math.floor(x0 / CELL), math.floor(x1 / CELL) + 1):
                for cz in range(math.floor(z0 / CELL), math.floor(z1 / CELL) + 1):
                    buf[(cx, cz)].append(rec)
                    nbuf += 1
            count += 1
        if nbuf > 60000:
            flush()
            nbuf = 0
        seq += 1
    flush()
    return count, versions


def stage_bin(a, fl, tag, cache_dir):
    cells_dir, done = os.path.join(cache_dir, "cells"), os.path.join(cache_dir, "bin_done.json")
    if os.path.isfile(done) and not a.refresh and json.load(open(done)).get("tag") == tag:
        log("bin: cells are up to date")
        return json.load(open(done))
    for p in glob.glob(os.path.join(cells_dir, "*.pkl")):
        os.remove(p)
    os.makedirs(cells_dir, exist_ok=True)
    t0 = time.time()
    n_fp, _ = bin_layer("fp", f"footprints_{tag}", cache_dir, cells_dir,
                        [k for k in ["NAME", "BIN", fl["year"], *fl["bbls"]]])
    n_lot, versions = bin_layer("lots", "mappluto", cache_dir, cells_dir, PLUTO_FIELDS.split(","))
    info = {"tag": tag, "footprints": n_fp, "lots": n_lot, "versions": dict(versions)}
    write_atomic(done, json.dumps(info))
    log(f"bin: {n_fp} footprints and {n_lot} lots in {len(os.listdir(cells_dir))} cell files, {time.time() - t0:.0f} s")
    return info


# --------------------------------------------------------------------------- the join
def flat(ring, flip=True):
    """[(x, z), ...] in world metres as the sidecar's flat ENU list [x0, y0, x1, y1, ...] (y = -z)."""
    return [round(v, 2) for x, z in ring for v in (x, -z if flip else z)]


class CellData:
    """The raw footprints and MapPLUTO lots of one cell, as shapely geometry in world metres, with their trees."""

    def __init__(self, cells_dir, cx, cz, fl):
        fp = read_cell(cell_path(cells_dir, "fp", cx, cz))
        self.fp_attr = [r[0] for r in fp]
        self.fp_geom = [esri_to_polygon(r[1]) for r in fp]
        self.fp_tree = STRtree(self.fp_geom)
        self.pluto, self.lot_geom, self.lot_at = {}, [], []
        for at, rings in read_cell(cell_path(cells_dir, "lots", cx, cz)):
            self.pluto[str(int(at["BBL"]))] = at
            self.lot_geom.append(esri_to_polygon(rings))
            self.lot_at.append(at)
        self.lot_tree = STRtree(self.lot_geom)

    def lot_at_point(self, poly):
        hits = [int(j) for j in self.lot_tree.query(poly.representative_point(), predicate="within")]
        return self.lot_at[hits[0]] if hits else None

    def nearest_lot(self, poly):
        """(MapPLUTO attributes, distance in m) of the lot nearest the building's representative point, or (None, inf)."""
        pt = poly.representative_point()
        j = self.lot_tree.nearest(pt)
        return (self.lot_at[int(j)], self.lot_geom[int(j)].distance(pt)) if j is not None else (None, math.inf)


def join_tile(tile, cd, fl, lm_names, tiles_dir):
    """Match one tile's compiled buildings: (shard document, stats)."""
    rows, unmatched, stat, boro = [], [], Counter(), defaultdict(Counter)
    classes = Counter()
    xs0 = ys0 = math.inf
    xs1 = ys1 = -math.inf
    n_bin = n_bbl = n_cls = n_named = n_holes = 0
    for c in compiled_buildings(tile, tiles_dir):
        poly, rec = c["poly"], c["rec"]
        ca = poly.area
        best, best_inter = None, 0.0
        for j in cd.fp_tree.query(poly, predicate="intersects"):
            inter = poly.intersection(cd.fp_geom[j]).area
            if inter > best_inter:
                best, best_inter = int(j), inter
        match = ""
        fp = None
        if best is not None and (best_inter / ca >= 0.3 or best_inter / cd.fp_geom[best].area >= 0.5):
            match, fp = "footprint", cd.fp_attr[best]
        bbl = bin_ = name = ""
        year = 0
        pl, pluto_join = None, ""
        if fp is not None:
            bin_ = real_bin(fp.get("BIN"))
            b = next((num(fp.get(k)) for k in fl["bbls"] if num(fp.get(k))), 0)
            bbl = str(int(b)) if b else ""
            name = (fp.get("NAME") or "").strip()
            year = int(num(fp.get(fl["year"])))
            pl = cd.pluto.get(bbl)
            if pl is not None:
                pluto_join = "bbl"
            else:
                # the footprint's BBL is no MapPLUTO lot (a condominium billing BBL): the lot that holds the building
                pl = cd.lot_at_point(poly)
                pluto_join = "lot" if pl is not None else ""
        else:
            pl = cd.lot_at_point(poly)
            if pl is not None:
                match, pluto_join = "lot", "lot"
                bbl = str(int(pl["BBL"]))
        if not name and rec["landmarkId"]:
            name = lm_names.get(abs(int(rec["landmarkId"])), "")
            name_src = "landmark" if name else ""
        else:
            name_src = "footprint" if name else ""
        cls = (pl.get("BldgClass") or "").strip() if pl else ""
        lu = (pl.get("LandUse") or "").strip() if pl else ""
        if year <= 0 and pl:
            year = int(num(pl.get("YearBuilt")))
        cen = poly.centroid
        if not poly.contains(cen):
            cen = poly.representative_point()
        minx, minz, maxx, maxz = poly.bounds
        bbox = [round(minx, 2), round(-maxz, 2), round(maxx, 2), round(-minz, 2)]
        row = [c["index"], name, name_src, bin_, bbl, cls, lu, (pl.get("Address") or "").strip() if pl else "", year,
               int(rec["floors"]), round(float(rec["height"]), 2), round(float(rec["baseY"]), 2), round(cen.x, 2), round(-cen.y, 2),
               round(ca, 1), bbox, match, pluto_join, flat(c["outer"]), [flat(h) for h in c["holes"]]]
        rows.append(row)
        xs0, ys0, xs1, ys1 = min(xs0, bbox[0]), min(ys0, bbox[1]), max(xs1, bbox[2]), max(ys1, bbox[3])
        stat[match or "none"] += 1
        stat["pluto_" + (pluto_join or "none")] += 1
        n_bin += bool(bin_)
        n_bbl += bool(bbl)
        n_cls += bool(cls)
        n_named += bool(name)
        n_holes += bool(c["holes"])
        classes[cls or ""] += 1
        # the borough: the BBL's first digit; a building with no BBL takes its nearest lot's, unless that is far away
        b_key = bbl[:1]
        if not match:
            near, dist = cd.nearest_lot(poly)
            b_key = str(int(near["BBL"]))[:1] if near is not None and dist <= NEAR_LOT else ""
            stat["none_far" if b_key == "" else "none_near"] += 1
            lon, lat = cen.x / M_LON + LON0, -cen.y / M_LAT + LAT0
            unmatched.append({"key": f"{tile}:{c['index']}", "lat": round(lat, 6), "lon": round(lon, 6), "area_m2": round(ca, 1),
                              "height_m": round(float(rec["height"]), 2), "style": int(rec["style"]), "landmarkId": int(rec["landmarkId"]),
                              "nearest_lot_m": None if dist == math.inf else round(dist, 1)})
        boro[b_key]["n"] += 1
        boro[b_key]["footprint"] += match == "footprint"
        boro[b_key]["lot"] += match == "lot"
    n = len(rows)
    stats = {
        "tile": tile, "n": n, "footprint": stat["footprint"], "lot": stat["lot"], "none": stat["none"],
        "none_far": stat["none_far"], "pluto_bbl": stat["pluto_bbl"], "pluto_lot": stat["pluto_lot"], "pluto_none": stat["pluto_none"],
        "with_bin": n_bin, "with_bbl": n_bbl, "with_class": n_cls, "named": n_named, "with_holes": n_holes,
        "bbox": [xs0, ys0, xs1, ys1] if n else None,
        "boroughs": {k: dict(v) for k, v in boro.items()}, "classes": dict(classes), "unmatched": unmatched,
    }
    return {"tile": tile, "rows": rows}, stats


def join_cell(job):
    """Pool worker: one cell's tiles, a shard and a stats file each."""
    cx, cz, tiles, o = job
    t0 = time.time()
    fl = FOOTPRINT_LAYERS[o["tag"]]
    cd = CellData(os.path.join(o["cache"], "cells"), cx, cz, fl)
    lm = load_landmark_names()
    n = 0
    for t in tiles:
        doc, stats = join_tile(t, cd, fl, lm, o["tiles_dir"])
        body = json.dumps(doc, separators=(",", ":"))
        stats["bytes"] = len(body.encode("utf-8"))
        # the stats are written first: a shard on disk always has its stats
        write_atomic(os.path.join(o["cache"], "stats", f"{t}.json"), json.dumps(stats))
        write_atomic(os.path.join(o["out"], f"{t}.json"), body)
        n += stats["n"]
    return cx, cz, len(tiles), n, time.time() - t0


def stage_join(a, tiles, tag, cache_dir):
    todo = defaultdict(list)
    for t in tiles:
        ix, iz = tile_xy(t)
        if not a.force and os.path.isfile(os.path.join(a.out, f"{t}.json")) and os.path.isfile(os.path.join(cache_dir, "stats", f"{t}.json")):
            continue
        todo[(ix // CELL_TILES, iz // CELL_TILES)].append(t)
    jobs = [(cx, cz, ts, dict(tag=tag, cache=cache_dir, out=a.out, tiles_dir=a.tiles_dir)) for (cx, cz), ts in sorted(todo.items())]
    log(f"join: {sum(len(j[2]) for j in jobs)} of {len(tiles)} tiles to do in {len(jobs)} cells, {a.jobs} processes")
    t0, done_tiles, done_b = time.time(), 0, 0
    if not jobs:
        return
    with multiprocessing.get_context("fork").Pool(min(a.jobs, len(jobs)), maxtasksperchild=4) as pool:
        for cx, cz, nt, nb, dt in pool.imap_unordered(join_cell, jobs):
            done_tiles += nt
            done_b += nb
            log(f"  cell {cx},{cz}: {nt} tiles, {nb} buildings in {dt:.0f} s ({done_tiles} tiles, {done_b} buildings, {time.time() - t0:.0f} s)")


# --------------------------------------------------------------------------- index + report
def pct(a, b):
    return round(a / b, 4) if b else None


def totals(stats):
    keys = ("n", "footprint", "lot", "none", "none_far", "pluto_bbl", "pluto_lot", "pluto_none", "with_bin", "with_bbl", "with_class", "named", "with_holes")
    t = {k: sum(s[k] for s in stats) for k in keys}
    t["footprint_match_rate"] = pct(t["footprint"], t["n"])
    t["with_class_rate"] = pct(t["with_class"], t["n"])
    return t


def stage_index(a, tag, fl, fp_info, pl_info, bin_info, cache_dir):
    stats = []
    for p in sorted(glob.glob(os.path.join(cache_dir, "stats", "*.json"))):
        s = json.load(open(p))
        if os.path.isfile(os.path.join(a.out, f"{s['tile']}.json")):
            stats.append(s)
    if not stats:
        raise SystemExit("no tile joined yet: nothing to index")
    stats.sort(key=lambda s: tile_xy(s["tile"]))
    classes = Counter()
    boro = defaultdict(Counter)
    for s in stats:
        classes.update(s["classes"])
        for b, v in s["boroughs"].items():
            boro[b].update(v)
    table = {k: {"description": pluto_classes.CLASS_DESC.get(k, ""), "use": pluto_classes.use_label(k)} for k in sorted(classes) if k}
    # A partial rebuild (--tiles block) keeps what the index already says about the tiles it did not rebuild: their entries
    # (shards fetched with fetch_building_meta.py come without stats here, and an index lists tiles whose shard is not
    # installed) and the class rows of their buildings.
    entries, old_classes, old_path = {}, {}, os.path.join(a.out, "index.json")
    if os.path.isfile(old_path):
        old = json.load(open(old_path))
        entries, old_classes = old.get("tiles", {}), old.get("classes", {})
    entries.update({s["tile"]: {"n": s["n"], "footprint": s["footprint"], "lot": s["lot"], "none": s["none"],
                                "bbox": [round(v, 2) for v in s["bbox"]] if s["bbox"] else None} for s in stats})
    entries = {k: entries[k] for k in sorted(entries, key=tile_xy)}
    table = {**old_classes, **table}
    tot = {k: sum(e[k] for e in entries.values()) for k in ("n", "footprint", "lot", "none")}
    doc = {
        "version": VERSION,
        "frame": "API ENU metres: x east, y north from 40.7831 N, 73.9712 W (z up: baseY is the base elevation); bbox [minx, miny, maxx, maxy]; "
                 "ring [x0, y0, x1, y1, ...] the outer ring, NOT closed (the last vertex does not repeat the first); holes: the courtyards, "
                 "a list of rings of the same form; a point is in the building when it is inside an odd number of rings. "
                 "A tile's shard is <tile>.json: {tile, rows}; a building's id is <tile>:<row index>",
        "sources": {
            "footprints": {**fp_info, "owner": fl["owner"], "role": "building footprints: NAME, BIN, BBL, construction year", "pulled_features": bin_info["footprints"]},
            "pluto": {**pl_info, "owner": "NYC Department of City Planning", "release": sorted(v for v in bin_info["versions"] if v),
                      "role": "BldgClass, LandUse, Address, YearBuilt", "disclaimer": PLUTO_DISCLAIMER, "pulled_features": bin_info["lots"]},
            "landmarks": "client/src/shared/landmarkSpec.js (registry names for compiled landmark ids)",
            "licence": "NYC Open Data terms of use; attribution to the City of New York",
            "built": time.strftime("%Y-%m-%d"),
        },
        "fields": FIELDS, "classes": table, "landuse": pluto_classes.LANDUSE,
        "totals": {"tiles": len(entries), "buildings": tot["n"], "footprint": tot["footprint"], "lot": tot["lot"], "none": tot["none"]},
        "tiles": entries,
    }
    write_atomic(os.path.join(a.out, "index.json"), json.dumps(doc, separators=(",", ":")))

    # the report
    by_tile = {s["tile"]: s for s in stats}
    low = []
    for s in stats:
        if s["n"] and s["footprint"] / s["n"] < LOW_MATCH:
            low.append({"tile": s["tile"], "buildings": s["n"], "footprint": s["footprint"], "match_rate": pct(s["footprint"], s["n"]),
                        "lot_only": s["lot"], "unmatched": s["none"], "unmatched_no_lot_within_%dm" % NEAR_LOT: s["none_far"],
                        "boroughs": {BOROUGHS[b]: v["n"] for b, v in s["boroughs"].items()}})
    low.sort(key=lambda r: r["match_rate"])
    block = [by_tile[t] for t in BLOCK if t in by_tile]
    sizes = sum(s["bytes"] for s in stats)
    report = {
        "footprint_layer": tag, "footprint_service": fp_info, "pluto_service": pl_info, "pluto_release": sorted(v for v in bin_info["versions"] if v),
        "raw_footprints": bin_info["footprints"], "pluto_lots": bin_info["lots"],
        "tiles": len(stats), "shard_bytes": sizes, "city": totals(stats),
        "boroughs": {BOROUGHS[b]: {**{k: v[k] for k in ("n", "footprint", "lot")}, "footprint_match_rate": pct(v["footprint"], v["n"])}
                     for b, v in sorted(boro.items()) if v["n"]},
        "block": totals(block) if block else None,
        "tiles_under_%d_percent" % round(LOW_MATCH * 100): low,
        "class_counts": classes.most_common(),
        "unmatched_list": [u for s in stats for u in s["unmatched"]],
    }
    write_atomic(a.report, json.dumps(report, indent=1))
    log(f"index: {len(entries)} tiles ({len(stats)} joined here), {tot['n']} buildings, shards {sizes / 1e6:.1f} MB; footprint match {tot['footprint']}/{tot['n']} = "
        f"{100 * tot['footprint'] / max(tot['n'], 1):.2f} %; lot only {tot['lot']}; unmatched {tot['none']}")
    for b, v in sorted(boro.items()):
        if v["n"]:
            log(f"  {BOROUGHS[b]:>24}: {v['n']:>8} buildings, footprint match {100 * v['footprint'] / v['n']:.2f} %")
    log(f"  {len(low)} tiles under {100 * LOW_MATCH:.0f} % -> {a.report}")


# --------------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tiles-dir", default=os.path.join(REPO, "client/public/tiles"))
    ap.add_argument("--tiles", default="all", help="`all` (every tile of manifest.json), `block` (the 24-tile Harlem block) or tile keys, comma-separated")
    ap.add_argument("--cache", default=os.path.join(REPO, "out/cache/building_metadata"))
    ap.add_argument("--out", default=os.path.join(REPO, "client/public/data/buildings_meta"), help="the shard directory")
    ap.add_argument("--report", default=os.path.join(REPO, "out/spikes/building_metadata/match_report.json"))
    ap.add_argument("--footprint-layer", choices=("auto", "oti", "mirror"), default="auto",
                    help="auto: the official OTI layer, the mirror only if the OTI service is unreachable")
    ap.add_argument("--stage", choices=("all", "fetch", "bin", "join", "index"), default="all")
    ap.add_argument("--jobs", type=int, default=3, help="join processes")
    ap.add_argument("--pause", type=float, default=0.3, help="seconds between two page requests of a layer")
    ap.add_argument("--refresh", action="store_true", help="pull the raw layers again instead of using the cache")
    ap.add_argument("--force", action="store_true", help="join tiles that already have a shard again")
    a = ap.parse_args(argv)
    a.out = os.path.abspath(a.out)
    manifest = json.load(open(os.path.join(a.tiles_dir, "manifest.json")))["tiles"]
    tiles = list(manifest) if a.tiles == "all" else [t for t in BLOCK if t in manifest] if a.tiles == "block" else a.tiles.split(",")
    missing = [t for t in tiles if t not in manifest]
    if missing:
        raise SystemExit(f"not in manifest.json: {missing[:5]}")
    tiles.sort(key=tile_xy)

    t0 = time.time()
    city = os.path.join(a.cache, "city")
    tag, fl, fp_info = pick_footprint_layer(a.footprint_layer, a.cache, a.refresh)
    pl_info = layer_info(PLUTO_BASE, a.cache, "mappluto", a.refresh)
    log(f"footprints: {tag} {fp_info['url']} (edited {fp_info['lastEditDate']}, {fp_info['feature_count']} features); "
        f"MapPLUTO {pl_info['url']} ({pl_info['feature_count']} lots); {len(tiles)} tiles")
    want = lambda s: a.stage in ("all", s)  # noqa: E731

    if want("fetch"):
        res = {}

        def pull(name, url, fields, oid):
            res[name] = fetch_layer(url, fields, oid, city, name, a.refresh, a.pause)

        th = [threading.Thread(target=pull, args=(f"footprints_{tag}", fl["base"], fl["fields"], fl["oid"])),
              threading.Thread(target=pull, args=("mappluto", PLUTO_BASE, PLUTO_FIELDS, "OBJECTID"))]
        for t in th:
            t.start()
        for t in th:
            t.join()
        if len(res) != 2:
            raise SystemExit("fetch failed")
        for name, n in res.items():
            log(f"fetch: {name}: {n} features")
    bin_info = None
    if want("bin"):
        bin_info = stage_bin(a, fl, tag, city)
    if want("join"):
        stage_join(a, tiles, tag, city)
    if want("index"):
        stage_index(a, tag, fl, fp_info, pl_info, bin_info or json.load(open(os.path.join(city, "bin_done.json"))), city)
    log(f"done in {time.time() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
