#!/usr/bin/env python3
"""Per-building metadata sidecar for the compiled tiles: name, use class, BIN/BBL, address, year, floors, height.

    cd /tmp && ~/.local/bin/uv run --no-config --no-project --with shapely --with numpy \
        python -u <repo>/tools/metadata/build_building_meta.py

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
GfwWNkhOj9bNBqoJ). The sidecar's `sources` records each service URL, its lastEditDate, its feature count, the MapPLUTO
release (the Version column of the pulled lots) and DCP's disclaimer. Every raw page is cached under
out/cache/building_metadata/ (never committed; --refresh pulls again).

Output: client/public/data/buildings_meta.json (the runtime sidecar core/api/buildings.mjs serves), keyed
`<tile>:<index>` (the compiled record's index, the same key segRender and the cell sidecar use; the USD prim is
/Tile/Buildings/B<index:04d>), and out/spikes/building_metadata/match_report.json (match rate, unmatched list).
Frame of the sidecar: the API's ENU metres (x east, y north) from 40.7831 N, 73.9712 W, z the base elevation.
"""
import argparse
import json
import math
import os
import re
import struct
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter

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
MAGIC = 0x43544C31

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


# --------------------------------------------------------------------------- ArcGIS pulls (cached)
def arcgis_pages(url, params, cache_dir, name, refresh, oid):
    """All features of a query, 2000 a page, every raw page cached as <cache_dir>/<name>_<offset>.json."""
    feats, offset = [], 0
    while True:
        path = os.path.join(cache_dir, f"{name}_{offset:06d}.json")
        if os.path.isfile(path) and not refresh:
            page = json.load(open(path))
        else:
            q = dict(params, f="json", resultOffset=offset, resultRecordCount=2000, orderByFields=oid)
            req = urllib.request.Request(url + "?" + urllib.parse.urlencode(q), headers={"User-Agent": "valdrada-building-meta/1"})
            for attempt in range(5):
                try:
                    with urllib.request.urlopen(req, timeout=120) as r:
                        page = json.loads(r.read().decode("utf-8"))
                    if "error" in page:
                        raise RuntimeError(page["error"])
                    break
                except Exception as e:  # noqa: BLE001 network: retry with back-off
                    if attempt == 4:
                        raise
                    log(f"  retry {name}@{offset}: {e}")
                    time.sleep(3 * (attempt + 1))
            os.makedirs(cache_dir, exist_ok=True)
            with open(path, "w") as f:
                json.dump(page, f)
        got = page.get("features", [])
        feats += got
        log(f"  {name}: +{len(got)} (offset {offset})")
        if not got or not page.get("exceededTransferLimit"):
            return feats
        offset += len(got)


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


def block_envelope(tiles, margin=100.0):
    xs = [int(t.split("_")[0]) * TILE for t in tiles]
    zs = [int(t.split("_")[1]) * TILE for t in tiles]
    x0, x1, z0, z1 = min(xs) - margin, max(xs) + TILE + margin, min(zs) - margin, max(zs) + TILE + margin
    lon0, lon1 = x0 / M_LON + LON0, x1 / M_LON + LON0
    lat0, lat1 = -z1 / M_LAT + LAT0, -z0 / M_LAT + LAT0
    return f"{lon0},{lat0},{lon1},{lat1}"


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


# --------------------------------------------------------------------------- the join
def layer_info(base, cache_dir, tag, refresh):
    """The service's identity as recorded in the sidecar: URL, layer name, lastEditDate (UTC date), feature count."""
    path = os.path.join(cache_dir, f"{tag}_layer.json")
    if os.path.isfile(path) and not refresh:
        return json.load(open(path))

    def get(url, **q):
        req = urllib.request.Request(url + "?" + urllib.parse.urlencode(dict(q, f="json")), headers={"User-Agent": "valdrada-building-meta/1"})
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
    with open(path, "w") as f:
        json.dump(info, f, indent=1)
    return info


def flat(ring, flip=True):
    """[(x, z), ...] in world metres as the sidecar's flat ENU list [x0, y0, x1, y1, ...] (y = -z)."""
    return [round(v, 2) for x, z in ring for v in (x, -z if flip else z)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tiles-dir", default=os.path.join(REPO, "client/public/tiles"))
    ap.add_argument("--tiles", default=",".join(BLOCK), help="tile keys to cover (default: the 24-tile Harlem block)")
    ap.add_argument("--cache", default=os.path.join(REPO, "out/cache/building_metadata"))
    ap.add_argument("--out", default=os.path.join(REPO, "client/public/data/buildings_meta.json"))
    ap.add_argument("--report", default=os.path.join(REPO, "out/spikes/building_metadata/match_report.json"))
    ap.add_argument("--footprint-layer", choices=("auto", "oti", "mirror"), default="auto",
                    help="auto: the official OTI layer, the mirror only if the OTI service is unreachable")
    ap.add_argument("--refresh", action="store_true", help="pull the raw layers again instead of using the cache")
    a = ap.parse_args(argv)
    tiles = a.tiles.split(",")

    t0 = time.time()
    comp = []
    for t in tiles:
        comp += compiled_buildings(t, a.tiles_dir)
    log(f"compiled buildings: {len(comp)} in {len(tiles)} tiles")

    tag, fl, fp_info = None, None, None
    for cand in (["oti", "mirror"] if a.footprint_layer == "auto" else [a.footprint_layer]):
        try:
            fl, fp_info, tag = FOOTPRINT_LAYERS[cand], layer_info(FOOTPRINT_LAYERS[cand]["base"], a.cache, cand, a.refresh), cand
            break
        except Exception as e:  # noqa: BLE001 the service is unreachable: say so, try the next
            log(f"footprint layer {cand} unreachable: {e}")
    if fl is None:
        raise SystemExit("no footprint layer reachable")
    pl_info = layer_info(PLUTO_BASE, a.cache, "mappluto", a.refresh)
    log(f"footprints: {tag} {fp_info['url']} (edited {fp_info['lastEditDate']}, {fp_info['feature_count']} features)")

    env = block_envelope(tiles)
    geo = dict(geometry=env, geometryType="esriGeometryEnvelope", inSR=4326, outSR=4326, spatialRel="esriSpatialRelIntersects",
               returnGeometry="true")
    fp_feats = arcgis_pages(fl["base"] + "/query", dict(geo, outFields=fl["fields"]), a.cache, f"footprints_{tag}", a.refresh, fl["oid"])
    lot_feats = arcgis_pages(PLUTO_BASE + "/query", dict(geo, outFields=PLUTO_FIELDS), a.cache, "mappluto", a.refresh, "OBJECTID")
    log(f"raw footprints: {len(fp_feats)}; PLUTO lots: {len(lot_feats)}")

    raw_fp, raw_geom = [], []
    for f in fp_feats:
        g = f.get("geometry")
        if not g or not g.get("rings"):
            continue
        raw_fp.append(f["attributes"])
        raw_geom.append(esri_to_polygon(g["rings"]))
    fp_tree = STRtree(raw_geom)

    pluto, versions = {}, Counter()
    lot_geom, lot_at = [], []
    for f in lot_feats:
        at = f["attributes"]
        bbl = str(int(at["BBL"])) if at.get("BBL") else ""
        if bbl:
            pluto[bbl] = at
            versions[at.get("Version") or ""] += 1
        g = f.get("geometry")
        if g and g.get("rings") and bbl:
            lot_geom.append(esri_to_polygon(g["rings"]))
            lot_at.append(at)
    lot_tree = STRtree(lot_geom)

    def lot_at_point(poly):
        hits = [int(j) for j in lot_tree.query(poly.representative_point(), predicate="within")]
        return lot_at[hits[0]] if hits else None

    lm_names = load_landmark_names()
    rows, unmatched, stat = [], [], Counter()
    for c in comp:
        poly, rec = c["poly"], c["rec"]
        ca = poly.area
        best, best_inter = None, 0.0
        for j in fp_tree.query(poly, predicate="intersects"):
            inter = poly.intersection(raw_geom[j]).area
            if inter > best_inter:
                best, best_inter = int(j), inter
        match = ""
        fp = None
        if best is not None and (best_inter / ca >= 0.3 or best_inter / raw_geom[best].area >= 0.5):
            match, fp = "footprint", raw_fp[best]
        bbl = bin_ = name = ""
        year = 0
        pl, pluto_join = None, ""
        if fp is not None:
            bin_ = real_bin(fp.get("BIN"))
            b = next((num(fp.get(k)) for k in fl["bbls"] if num(fp.get(k))), 0)
            bbl = str(int(b)) if b else ""
            name = (fp.get("NAME") or "").strip()
            year = int(num(fp.get(fl["year"])))
            pl = pluto.get(bbl)
            if pl is not None:
                pluto_join = "bbl"
            else:
                # the footprint's BBL is no MapPLUTO lot (a condominium billing BBL): the lot that holds the building
                pl = lot_at_point(poly)
                pluto_join = "lot" if pl is not None else ""
        else:
            pl = lot_at_point(poly)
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
        stat[match or "none"] += 1
        stat["pluto_" + (pluto_join or "none")] += 1
        row = {
            "key": f"{c['tile']}:{c['index']}", "tile": c["tile"], "index": c["index"], "name": name, "name_src": name_src,
            "bin": bin_, "bbl": bbl, "bldgclass": cls, "landuse": lu, "address": (pl.get("Address") or "").strip() if pl else "",
            "year": year, "floors": int(rec["floors"]), "height": round(float(rec["height"]), 2), "baseY": round(float(rec["baseY"]), 2),
            "x": round(cen.x, 2), "y": round(-cen.y, 2), "area": round(ca, 1),
            "bbox": [round(minx, 2), round(-maxz, 2), round(maxx, 2), round(-minz, 2)],
            "match": match, "pluto_join": pluto_join,
            "ring": flat(c["outer"]), "holes": [flat(h) for h in c["holes"]],
        }
        rows.append(row)
        if not match:
            lon, lat = cen.x / M_LON + LON0, -cen.y / M_LAT + LAT0
            unmatched.append({"key": row["key"], "lat": round(lat, 6), "lon": round(lon, 6), "area_m2": row["area"],
                              "height_m": row["height"], "style": int(rec["style"]), "landmarkId": int(rec["landmarkId"])})

    # the use table covers the classes that occur
    classes = {}
    for r in rows:
        k = r["bldgclass"]
        if k and k not in classes:
            classes[k] = {"description": pluto_classes.CLASS_DESC.get(k, ""), "use": pluto_classes.use_label(k)}
    fields = ["key", "tile", "index", "name", "name_src", "bin", "bbl", "bldgclass", "landuse", "address", "year", "floors",
              "height", "baseY", "x", "y", "area", "bbox", "match", "pluto_join", "ring", "holes"]
    doc = {
        "version": 2,
        "frame": "API ENU metres: x east, y north from 40.7831 N, 73.9712 W (z up: baseY is the base elevation); bbox [minx, miny, maxx, maxy]; "
                 "ring [x0, y0, x1, y1, ...] the outer ring, NOT closed (the last vertex does not repeat the first); holes: the courtyards, "
                 "a list of rings of the same form; a point is in the building when it is inside an odd number of rings",
        "sources": {
            "footprints": {**fp_info, "owner": fl["owner"], "role": "building footprints: NAME, BIN, BBL, construction year"},
            "pluto": {**pl_info, "owner": "NYC Department of City Planning", "release": sorted(v for v in versions if v),
                      "role": "BldgClass, LandUse, Address, YearBuilt", "disclaimer": PLUTO_DISCLAIMER},
            "landmarks": "client/src/shared/landmarkSpec.js (registry names for compiled landmark ids)",
            "licence": "NYC Open Data terms of use; attribution to the City of New York",
            "built": time.strftime("%Y-%m-%d"),
        },
        "tiles": tiles, "fields": fields, "classes": classes, "landuse": pluto_classes.LANDUSE,
        "rows": [[r[k] for k in fields] for r in rows],
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(doc, f, separators=(",", ":"))

    n = len(rows)
    fp_n, lot_n = stat["footprint"], stat["lot"]
    with_cls = sum(1 for r in rows if r["bldgclass"])
    named = Counter(r["name_src"] for r in rows)
    report = {
        "footprint_layer": tag, "footprint_service": fp_info, "pluto_service": pl_info, "pluto_release": sorted(v for v in versions if v),
        "tiles": len(tiles), "compiled_buildings": n, "raw_footprints": len(raw_fp), "pluto_lots": len(pluto),
        "footprint_match": fp_n, "footprint_match_rate": round(fp_n / n, 4),
        "lot_match_only": lot_n, "unmatched": stat["none"],
        "pluto_join": {"bbl": stat["pluto_bbl"], "lot": stat["pluto_lot"], "none": stat["pluto_none"]},
        "with_pluto_class": with_cls, "with_pluto_class_rate": round(with_cls / n, 4),
        "with_bin": sum(1 for r in rows if r["bin"]), "with_bbl": sum(1 for r in rows if r["bbl"]),
        "named": dict(named), "named_total": named["footprint"] + named["landmark"],
        "with_holes": sum(1 for r in rows if r["holes"]),
        "use_counts": Counter(pluto_classes.use_label(r["bldgclass"]) or "(none)" for r in rows).most_common(),
        "class_counts": Counter(r["bldgclass"] or "(none)" for r in rows).most_common(),
        "unmatched_list": unmatched,
    }
    os.makedirs(os.path.dirname(a.report), exist_ok=True)
    with open(a.report, "w") as f:
        json.dump(report, f, indent=1)
    log(f"footprint match {fp_n}/{n} = {100 * fp_n / n:.2f} %; lot only {lot_n}; unmatched {stat['none']}; "
        f"PLUTO class {with_cls}/{n} = {100 * with_cls / n:.2f} % (join: bbl {stat['pluto_bbl']}, lot {stat['pluto_lot']}, none {stat['pluto_none']}); "
        f"named {report['named_total']}; with courtyards {report['with_holes']}")
    log(f"wrote {a.out} ({os.path.getsize(a.out) / 1e6:.2f} MB) and {a.report} in {time.time() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
