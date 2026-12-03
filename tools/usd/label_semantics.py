#!/usr/bin/env python3
"""Write the render protocol's semantic class table onto the converted USD layers.

    uv run --no-config --no-project --with usd-core python tools/usd/label_semantics.py
    uv run --no-config --no-project --with usd-core python tools/usd/label_semantics.py --dry-run

The class table is `CLASS_ROWS` in client/src/perception/segRender.js (the core serves the same table to renderers in
`render.hello`). This script parses that table and exports it verbatim to tools/usd/omniverse/semantic_classes.json
(id, name, rgb, isthing), then labels the prims of every tile layer under out/usd/{city,trees,furn,far} with the class
NAME, through the Omniverse SemanticsAPI instance `Semantics`:

    prepend apiSchemas = ["SemanticsAPI:Semantics"]
    custom string semantic:Semantics:params:semanticType = "class"
    custom string semantic:Semantics:params:semanticData = "<name from the table>"

usd-core does not ship the Semantics schema, so the apiSchemas list op is authored directly.

Mapping (matching the three.js client: segRender.js MATID_CLASS / POOL_EXACT and the protocol's class names):

    city    /Tile/Buildings/B####, B####_Store, Roof_*           building (Cityscapes counts roofs as building)
            /Tile/Roads/R####, /Tile/Ground/Asphalt              road
            /Tile/Ground/Sidewalk, Curb                          sidewalk, curb
            /Tile/Ground/PaintWhite, PaintYellow                 road_marking, lane_marking_yellow
            /Tile/Ground/Grass, Terrain                          grass, terrain
            /Tile/RoofClutter/I_* and each prototype it draws    roof_structure
    trees   /Trees/<prototype> instancers + /Trees/Prototypes/*  vegetation
    furn    /Furniture/<kind> instancers + /Furniture/Prototypes/*  by the client's pool table
            (SignalMast -> traffic_signal, SignalPed -> pedestrian_signal, StreetSign/SignPole -> street_sign,
             LampCobra -> street_light, Hydrant -> hydrant, BusShelter/Foodcart -> bus_shelter,
             SubwayEntrance -> subway_entrance, Scaffold/ViaductPier -> scaffold,
             Awning/Stoop/FireEscape/Standpipe -> building_appurtenance, the rest -> street_furniture)
    far     /Far/Walls/*, /Far/Roofs/* -> building; /Far/Terrain/* -> terrain; /Far/Water/* -> water

Roofs are ALSO labelled under a second SemanticsAPI instance named `Roof`, which keeps the existing rooftop highlight
tooling alive (tools/usd/omniverse/highlight_roofs.py):

    prepend apiSchemas = ["SemanticsAPI:Roof"]
    custom string semantic:Roof:params:semanticType = "roof"
    custom string semantic:Roof:params:semanticData = "rooftop" | "rooftop_equipment"

`highlight_roofs.py` still reads semantic:Semantics:params:semanticData, which now holds the protocol class; it must be
changed to read semantic:Roof:params:semanticData (the orchestrator owns that file).

Idempotent: only differing values are authored, an unchanged layer is not saved at all, and a stale `Semantics`/`Roof`
instance (attribute or apiSchemas entry) is removed from prims that no longer have a class in the mapping.
"""
import argparse
import glob
import json
import os
import re
import sys
from collections import defaultdict

from pxr import Sdf, Usd, UsdGeom

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SEG_RENDER = os.path.join(REPO, "client", "src", "perception", "segRender.js")
CLASSES_JSON = os.path.join(REPO, "tools", "usd", "omniverse", "semantic_classes.json")
TILE_RE = re.compile(r"-?\d+_-?\d+\.usda")

SEM_INSTANCE = "Semantics"
ROOF_INSTANCE = "Roof"
SEM_API = "SemanticsAPI:" + SEM_INSTANCE
ROOF_API = "SemanticsAPI:" + ROOF_INSTANCE
ROOF_TYPE = "roof"

CLASS_ROW_RE = re.compile(
    r"\[\s*(\d+)\s*,\s*'([^']+)'\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\]"
)
CITY_BUILDING_RE = re.compile(r"B\d+(_Store)?")
CITY_ROAD_RE = re.compile(r"R\d+")

GROUND_CLASS = {
    "Asphalt": "road",
    "Sidewalk": "sidewalk",
    "Curb": "curb",
    "PaintWhite": "road_marking",       # the client's MATID_CLASS 3; crosswalk bars are not split in the tile soup
    "PaintYellow": "lane_marking_yellow",  # MATID_CLASS 4
    "Grass": "grass",                    # MATID_CLASS 5; the client reserves vegetation for trees
    "Terrain": "terrain",                # MATID_CLASS 7
}

FURN_KIND_CLASS = {
    "awning": "building_appurtenance",
    "bench": "street_furniture",
    "bikerack": "street_furniture",
    "busshelter": "bus_shelter",
    "cone2": "street_furniture",
    "dumpster": "street_furniture",
    "fireescape": "building_appurtenance",
    "foodcart": "bus_shelter",           # segRender.js POOL_EXACT: foodcart: bus_shelter
    "hydrant": "hydrant",
    "lampcobra": "street_light",
    "linknyc": "street_furniture",
    "litter": "street_furniture",
    "mailbox": "street_furniture",
    "newsbox": "street_furniture",
    "scaffold": "scaffold",
    "signpole": "street_sign",
    "signalmast": "traffic_signal",      # the table's name for a traffic light
    "signalped": "pedestrian_signal",
    "standpipe": "building_appurtenance",
    "stoop": "building_appurtenance",
    "streetsign": "street_sign",
    "subwayentrance": "subway_entrance",
    "viaductpier": "scaffold",
}
FURN_FALLBACK = "street_furniture"

FAR_COLLECTIONS = {
    "Walls": "building",
    "Roofs": "building",                 # Cityscapes counts roofs as building
    "Terrain": "terrain",
    "Water": "water",
}


# ------------------------------------------------------------------ class table
def load_class_table():
    """Parse CLASS_ROWS out of the (browser) ES module, validating one row per id from 0."""
    text = open(SEG_RENDER, encoding="utf-8").read()
    start = text.index("const CLASS_ROWS = [")
    end = text.index("];", start)
    rows = []
    for m in CLASS_ROW_RE.finditer(text[start:end]):
        cid, name, r, g, b, t = m.groups()
        rows.append({
            "id": int(cid),
            "name": name,
            "rgb": [int(r), int(g), int(b)],
            "isthing": bool(int(t)),
        })
    if [row["id"] for row in rows] != list(range(len(rows))):
        raise SystemExit("CLASS_ROWS parse failed: ids are not 0..N-1: %r" % [r["id"] for r in rows])
    if len(rows) != 37:
        raise SystemExit("CLASS_ROWS parse failed: expected 37 classes, got %d" % len(rows))
    names = [row["name"] for row in rows]
    if len(set(names)) != len(names):
        raise SystemExit("CLASS_ROWS parse failed: duplicate class names")
    return rows


def export_class_table(rows, path):
    text = json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
    old = None
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = f.read()
    if old == text:
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return True


# ------------------------------------------------------------------ prim authoring
def _spec(prim):
    return prim.GetStage().GetRootLayer().GetPrimAtPath(prim.GetPath())


def _api_names(op):
    return [str(x) for x in list(op.prependedItems) + list(op.explicitItems) + list(op.appendedItems)]


def _ensure_api(prim, api):
    spec = _spec(prim)
    if spec is None:
        return False
    op = spec.GetInfo("apiSchemas") if spec.HasInfo("apiSchemas") else Sdf.TokenListOp()
    if api in _api_names(op):
        return False
    op.prependedItems = [str(x) for x in op.prependedItems] + [api]
    spec.SetInfo("apiSchemas", op)
    return True


def _remove_api(prim, api):
    spec = _spec(prim)
    if spec is None or not spec.HasInfo("apiSchemas"):
        return False
    op = spec.GetInfo("apiSchemas")
    found = False
    for field in ("prependedItems", "explicitItems", "appendedItems"):
        items = [str(x) for x in getattr(op, field)]
        if api in items:
            setattr(op, field, [x for x in items if x != api])
            found = True
    if not found:
        return False
    if not (op.prependedItems or op.explicitItems or op.appendedItems or op.deletedItems):
        spec.ClearInfo("apiSchemas")
    else:
        spec.SetInfo("apiSchemas", op)
    return True


def _set_semantic_attr(prim, instance, suffix, value):
    name = "semantic:%s:params:%s" % (instance, suffix)
    attr = prim.GetAttribute(name)
    if attr is not None and attr.GetTypeName() == Sdf.ValueTypeNames.String \
            and attr.HasAuthoredValue() and attr.Get() == value:
        return False
    if attr is not None:
        prim.RemoveProperty(name)  # earlier runs wrote tokens; the schema type is string
    prim.CreateAttribute(name, Sdf.ValueTypeNames.String).Set(value)
    return True


def remove_instance(prim, instance):
    """Remove one SemanticsAPI instance's attributes and apiSchemas entry from this layer."""
    spec = _spec(prim)
    changed = False
    if spec is not None:
        local = {p.name: p for p in spec.properties}
        for suffix in ("semanticType", "semanticData"):
            name = "semantic:%s:params:%s" % (instance, suffix)
            prop = local.get(name)
            if prop is not None:
                spec.RemoveProperty(prop)
                changed = True
    if _remove_api(prim, "SemanticsAPI:" + instance):
        changed = True
    return changed


def apply_label(prim, cls, roof):
    changed = _ensure_api(prim, SEM_API)
    changed |= _set_semantic_attr(prim, SEM_INSTANCE, "semanticType", "class")
    changed |= _set_semantic_attr(prim, SEM_INSTANCE, "semanticData", cls)
    if roof:
        changed |= _ensure_api(prim, ROOF_API)
        changed |= _set_semantic_attr(prim, ROOF_INSTANCE, "semanticType", ROOF_TYPE)
        changed |= _set_semantic_attr(prim, ROOF_INSTANCE, "semanticData", roof)
    else:
        changed |= remove_instance(prim, ROOF_INSTANCE)
    return changed


# ------------------------------------------------------------------ per-zone mapping
def _add(d, prim, cls, roof=None):
    d[str(prim.GetPath())] = (cls, roof)


def city_labels(stage):
    d, unknown = {}, []
    buildings = stage.GetPrimAtPath("/Tile/Buildings")
    for c in buildings.GetChildren() if buildings else []:
        name = c.GetName()
        if name.startswith("Roof_"):
            _add(d, c, "building", "rooftop")
        elif CITY_BUILDING_RE.fullmatch(name):
            _add(d, c, "building")
        else:
            unknown.append(str(c.GetPath()))

    roads = stage.GetPrimAtPath("/Tile/Roads")
    for c in roads.GetChildren() if roads else []:
        if CITY_ROAD_RE.fullmatch(c.GetName()):
            _add(d, c, "road")
        else:
            unknown.append(str(c.GetPath()))

    for name, cls in GROUND_CLASS.items():
        p = stage.GetPrimAtPath("/Tile/Ground/" + name)
        if p:
            _add(d, p, cls)

    clutter = stage.GetPrimAtPath("/Tile/RoofClutter")
    for c in clutter.GetChildren() if clutter else []:
        _add(d, c, "roof_structure", "rooftop_equipment")
        for target in UsdGeom.PointInstancer(c).GetPrototypesRel().GetTargets():
            if not str(target):
                continue
            proto = stage.GetPrimAtPath(target)
            if not proto:
                continue
            _add(d, proto, "roof_structure", "rooftop_equipment")

    protos = stage.GetPrimAtPath("/Tile/_Prototypes")
    for c in protos.GetChildren() if protos else []:
        _add(d, c, "roof_structure", "rooftop_equipment")
    return d, unknown


def tree_labels(stage):
    d = {}
    root = stage.GetPrimAtPath("/Trees")
    for c in root.GetChildren() if root else []:
        if c.GetName() == "Prototypes":
            for p in c.GetChildren():
                _add(d, p, "vegetation")
        else:
            _add(d, c, "vegetation")
    return d, []


def _furn_kind(name):
    return name.split("_", 1)[0].strip().lower()


def furn_labels(stage):
    d, unknown = {}, []
    root = stage.GetPrimAtPath("/Furniture")
    for c in root.GetChildren() if root else []:
        if c.GetName() == "Prototypes":
            for p in c.GetChildren():
                cls = FURN_KIND_CLASS.get(_furn_kind(p.GetName()))
                if cls is None:
                    unknown.append(str(p.GetPath()))
                    cls = FURN_FALLBACK
                _add(d, p, cls)
        else:
            cls = FURN_KIND_CLASS.get(_furn_kind(c.GetName()))
            if cls is None:
                unknown.append(str(c.GetPath()))
                cls = FURN_FALLBACK
            _add(d, c, cls)
    return d, unknown


def far_labels(stage):
    d, unknown = {}, []
    for coll, cls in FAR_COLLECTIONS.items():
        scope = stage.GetPrimAtPath("/Far/" + coll)
        for c in scope.GetChildren() if scope else []:
            _add(d, c, cls)
    return d, unknown


ZONES = {
    "city": ("out/usd/city", city_labels),
    "trees": ("out/usd/trees", tree_labels),
    "furn": ("out/usd/furn", furn_labels),
    "far": ("out/usd/far", far_labels),
}


# ------------------------------------------------------------------ coverage scan
def _is_drawable(prim):
    return prim.IsA(UsdGeom.Gprim) or prim.IsA(UsdGeom.PointInstancer)


def _pattern(path):
    return re.sub(r"\d+", "#", path)


def coverage(stage, desired):
    """Classify every drawable prim as labelled by itself, covered by a labelled ancestor, or a gap."""
    gaps = defaultdict(int)
    covered = defaultdict(int)
    total = 0
    for prim in stage.TraverseAll():
        if not _is_drawable(prim):
            continue
        total += 1
        path = str(prim.GetPath())
        if path in desired:
            continue
        p = prim.GetParent()
        hit = None
        while p:
            if str(p.GetPath()) in desired:
                hit = str(p.GetPath())
                break
            p = p.GetParent()
        if hit is not None:
            covered[(_pattern(path), prim.GetTypeName(), _pattern(hit))] += 1
        else:
            gaps[(_pattern(path), prim.GetTypeName())] += 1
    return total, covered, gaps


# ------------------------------------------------------------------ run
def layer_files(directory, limit=0):
    files = sorted(f for f in glob.glob(os.path.join(directory, "*.usda"))
                   if TILE_RE.fullmatch(os.path.basename(f)))
    return files[:limit] if limit else files


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--city", default=os.path.join(REPO, "out", "usd", "city"))
    ap.add_argument("--trees", default=os.path.join(REPO, "out", "usd", "trees"))
    ap.add_argument("--furn", default=os.path.join(REPO, "out", "usd", "furn"))
    ap.add_argument("--far", default=os.path.join(REPO, "out", "usd", "far"))
    ap.add_argument("--classes-json", default=CLASSES_JSON)
    ap.add_argument("--zones", default="city,trees,furn,far",
                    help="comma-separated subset of city,trees,furn,far")
    ap.add_argument("--limit", type=int, default=0, help="at most N layers per zone (0 = all; for testing)")
    ap.add_argument("--dry-run", action="store_true", help="print the counts without writing anything")
    args = ap.parse_args()

    classes = load_class_table()
    known = {row["name"] for row in classes}
    used = set(GROUND_CLASS.values()) | set(FURN_KIND_CLASS.values()) | {FURN_FALLBACK} \
        | set(FAR_COLLECTIONS.values()) | {"building", "roof_structure", "road", "vegetation"}
    missing = sorted(used - known)
    if missing:
        raise SystemExit("mapping uses class names absent from CLASS_ROWS: %s" % ", ".join(missing))

    if not args.dry_run:
        wrote = export_class_table(classes, args.classes_json)
        print("class table: %d classes -> %s (%s)" %
              (len(classes), os.path.relpath(args.classes_json, REPO), "written" if wrote else "unchanged"))

    zone_paths = {
        "city": args.city, "trees": args.trees, "furn": args.furn, "far": args.far,
    }
    zone_order = [z.strip() for z in args.zones.split(",") if z.strip()]
    for z in zone_order:
        if z not in ZONES:
            raise SystemExit("unknown zone %r (choose from city,trees,furn,far)" % z)

    per_class = defaultdict(int)
    per_class_instances = defaultdict(int)
    per_zone = {}
    gaps_all = defaultdict(int)
    covered_all = defaultdict(int)
    coverage_stats = {}
    warnings = []

    for zone in zone_order:
        _, classifier = ZONES[zone]
        zone_dir = zone_paths[zone]
        files = layer_files(zone_dir, args.limit)
        zone_counts = defaultdict(int)
        applied = 0
        stale = 0
        drawables = 0
        covered_zone = 0
        stage_prims = 0
        for path in files:
            stage = Usd.Stage.Open(path)
            desired, unknown = classifier(stage)
            for u in unknown:
                warnings.append("%s: no class mapping for %s" % (os.path.basename(path), u))

            total, cov, gaps = coverage(stage, desired)
            drawables += total
            covered_zone += sum(cov.values())
            for key, n in cov.items():
                covered_all[key] += n
            for key, n in gaps.items():
                gaps_all[key] += n

            for prim_path, (cls, _roof) in desired.items():
                if not prim_path:
                    continue
                prim = stage.GetPrimAtPath(prim_path)
                if not prim:
                    warnings.append("%s: mapped prim missing %s" % (os.path.basename(path), prim_path))
                    continue
                zone_counts[cls] += 1
                per_class[cls] += 1
                if prim.IsA(UsdGeom.PointInstancer):
                    positions = UsdGeom.PointInstancer(prim).GetPositionsAttr().Get()
                    n = len(positions) if positions is not None else 0
                    per_class_instances[cls] += n

            if not args.dry_run:
                changed = 0
                for prim in stage.TraverseAll():
                    p = str(prim.GetPath())
                    if p in desired:
                        changed += apply_label(prim, desired[p][0], desired[p][1])
                    else:
                        changed += remove_instance(prim, SEM_INSTANCE)
                        changed += remove_instance(prim, ROOF_INSTANCE)
                if changed:
                    stage.GetRootLayer().Save()
                applied += changed
            else:
                # count prims that would change and stale labels that would be removed
                for p, (cls, roof) in desired.items():
                    prim = stage.GetPrimAtPath(p)
                    if not prim:
                        continue
                    changed_prim = False
                    cur = prim.GetAttribute("semantic:Semantics:params:semanticData")
                    if not cur or not cur.HasAuthoredValue() or cur.Get() != cls:
                        changed_prim = True
                    cur_roof = prim.GetAttribute("semantic:Roof:params:semanticData")
                    if roof:
                        if not cur_roof or not cur_roof.HasAuthoredValue() or cur_roof.Get() != roof:
                            changed_prim = True
                    elif cur_roof and cur_roof.HasAuthoredValue():
                        changed_prim = True
                    if changed_prim:
                        applied += 1
                for prim in stage.TraverseAll():
                    if str(prim.GetPath()) in desired:
                        continue
                    sem = prim.GetAttribute("semantic:Semantics:params:semanticData")
                    roi = prim.GetAttribute("semantic:Roof:params:semanticData")
                    if (sem and sem.HasAuthoredValue()) or (roi and roi.HasAuthoredValue()):
                        stale += 1
            stage_prims += len(list(stage.TraverseAll()))
            stage = None  # release the layer before opening the next one

        per_zone[zone] = dict(zone_counts)
        coverage_stats[zone] = (drawables, covered_zone)
        print("%-6s %3d layers %6d prims %6d %s%s" % (
            zone, len(files), stage_prims, applied,
            "would change" if args.dry_run else "changes",
            (", %d stale labels%s" % (stale, " would be removed" if args.dry_run else " removed")) if stale else ""))

    active = [row for row in classes if per_class.get(row["name"])]
    print("\nper class (protocol id; prims with the label; point instances drawn):")
    for row in active:
        print("  %2d %-22s %6d  %8d" % (row["id"], row["name"], per_class[row["name"]],
                                         per_class_instances[row["name"]]))
    unused = [row["name"] for row in classes if not per_class.get(row["name"])]
    if unused:
        print("  unused (no geometry in these layers): %s" % ", ".join(unused))

    print("\nper layer type:")
    for zone in zone_order:
        counts = per_zone[zone]
        items = ", ".join("%s=%d" % (row["name"], counts[row["name"]])
                          for row in classes if counts.get(row["name"]))
        print("  %-6s %s" % (zone, items if items else "(none)"))

    print("\ncoverage of drawable prims (Gprim/PointInstancer):")
    for zone in zone_order:
        total, cov = coverage_stats[zone]
        print("  %-6s %6d drawable, %6d labelled on themselves, %6d covered by a labelled ancestor" %
              (zone, total, total - cov, cov))
    if gaps_all:
        print("  GAPS (no label on the prim or an ancestor):")
        for (pat, tname), n in sorted(gaps_all.items()):
            print("    %-60s %-6d %s" % (pat, n, tname))
    else:
        print("  gaps: none (every drawable prim has a label on itself or a labelled prototype/ancestor)")
    if covered_all:
        print("  covered by a labelled ancestor (prototype/model internals, label sits one level up):")
        for (pat, tname, anc), n in sorted(covered_all.items())[:60]:
            print("    %-58s %-6d %-10s ancestor %s" % (pat, n, tname, anc))
        if len(covered_all) > 60:
            print("    ... %d more patterns" % (len(covered_all) - 60))

    if warnings:
        print("\nwarnings (%d):" % len(warnings))
        for w in warnings[:40]:
            print("  " + w)
        if len(warnings) > 40:
            print("  ... %d more" % (len(warnings) - 40))

    if args.dry_run:
        print("\nDRY RUN: no layer or class-table file written")
        return

    # Reopen one layer per zone and prove the apiSchemas/attributes persisted.
    print("\nverify (reopened files):")
    for zone in zone_order:
        _, classifier = ZONES[zone]
        files = layer_files(zone_paths[zone], 1)
        if not files:
            print("  %-6s no layer to verify" % zone)
            continue
        path = files[0]
        stage = Usd.Stage.Open(path)
        desired, _ = classifier(stage)
        items = list(desired.items())
        chosen, seen = [], set()
        for bucket in ([x for x in items if "/Prototypes/" not in x[0] and "/_Prototypes/" not in x[0]],
                       [x for x in items if "/Prototypes/" in x[0] or "/_Prototypes/" in x[0]]):
            for p, (cls, roof) in bucket:
                proto = "/Prototypes/" in p or "/_Prototypes/" in p
                key = (cls, roof, proto)
                if key in seen:
                    continue
                seen.add(key)
                chosen.append((p, (cls, roof)))
                if len(chosen) >= 6:
                    break
            if len(chosen) >= 6:
                break
        if not chosen:
            chosen = items[:1]
        picks = []
        for p, (cls, roof) in chosen:
            prim = stage.GetPrimAtPath(p)
            op = prim.GetMetadata("apiSchemas") if prim else None
            apis = [str(x) for x in list(op.prependedItems) + list(op.explicitItems)] if op else []
            data = prim.GetAttribute("semantic:Semantics:params:semanticData") if prim else None
            typ = prim.GetAttribute("semantic:Semantics:params:semanticType") if prim else None
            ok = (prim is not None and SEM_API in apis and data is not None and data.Get() == cls
                  and typ is not None and typ.Get() == "class")
            roof_ok = True
            if roof:
                rdata = prim.GetAttribute("semantic:Roof:params:semanticData")
                rtyp = prim.GetAttribute("semantic:Roof:params:semanticType")
                roof_ok = (ROOF_API in apis and rdata is not None and rdata.Get() == roof
                           and rtyp is not None and rtyp.Get() == ROOF_TYPE)
            picks.append("%s=%s%s" % (p, cls, ("/" + roof if roof else "") if roof else "") + (" OK" if ok and roof_ok else " FAILED"))
        print("  %-6s %s: %s" % (zone, os.path.basename(path), "; ".join(picks)))
        stage = None


if __name__ == "__main__":
    main()
