#!/usr/bin/env python3
"""Read-only semantic-uid census of the exported Omniverse city.

    cd /tmp
    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy python \
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/uid_census.py \
        --json /tmp/uid_census.json

omni.syntheticdata's ``SdStageSemanticInstanceMapping`` numbers every *semantic instance* of a stage with a uint16
uid, stage-wide, and stops at ``0xfffd`` (65,533).  This tool walks ``out/usd/scene.usda`` (the composed 24-tile
block) with plain usd-core, attributes every uid to its tile and class, and validates its own count against
``valdrada_omni.scene.semantic_instances`` -- the function the live Kit host uses to fit the table.  The exported
layers are never modified; ``--json`` is the only write and is opt-in.

Counting rule (identical to ``scene.semantic_instances``):

* every prim that carries ``semantic:<instance>:params:semanticType = "class"`` contributes **one** uid;
* a labelled ``UsdGeom.PointInstancer`` additionally contributes **one uid per protoIndex** (its whole instance list,
  including duplicates), because that is what Kit's stage mapping allocates;
* a PointInstancer without its own label inherits the nearest labelled ancestor's class before its instances count.

The per-tile split is by ``/World/Tiles/T<tx>_n<tz>`` with the tree and furniture references counted as the ``trees``
and ``furn`` sources; prims outside ``/World/Tiles`` (the far ring) are reported separately and never folded into the
per-tile statistics.

Variant totals (tiles only; add ``outside.uids`` for the whole stage):

    a_exported              every exported label and every PointInstancer instance
    b_host_roof_dropped     a minus roof_structure, what scene.fit_semantic_budget does on the live host
    c_trees_furn_instancers b minus the labels and instance uids of the tree/furniture PointInstancers
                            (their prototype labels stay)
    c_all_trees_furn        c minus the tree and furniture prototype labels too

The budget section checks a 60,000-uid target with 5,000 left for actor pools.  Each actor pool slot is one labelled
root prim (pools.py / walker_pool.py), so 800 vehicles + 200 walkers really cost 1,000 uids; the 5,000 reserve is
deliberately conservative.  The 3,532-tile city count comes from ``client/public/tiles/manifest.json``; per-tile
projections use the mean and the 95th percentile (linear interpolation over 24 samples) of this block.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]          # tools/usd/omniverse/uid_census.py -> repository root
sys.path.insert(0, str(REPO / "tools" / "usd" / "omniverse"))

from pxr import Usd, UsdGeom                          # noqa: E402  (after the package path is set)
from valdrada_omni import scene                      # noqa: E402

SCENE_REL = "out/usd/scene.usda"
CITY_REL = "out/usd/city"
MANIFEST_REL = "client/public/tiles/manifest.json"

TARGET_UID_CAP = 60_000
ACTOR_RESERVE = 5_000
VEHICLE_SLOTS = 800
WALKER_SLOTS = 200
ACTOR_UIDS = VEHICLE_SLOTS + WALKER_SLOTS

TILE_M = 512                    # client/public/tiles/manifest.json "tile"
NEAR_R_M = 1_000                # core/world/streamer.mjs NEAR_R
UNLOAD_R_M = 1_320              # core/world/streamer.mjs UNLOAD_R = NEAR_R + 320
RING_MARGIN_TILES = 0.7         # streamer.mjs: d > R + TILE * 0.7

TILE_RE = re.compile(r"^T(\d+)_(n?)(\d+)$")
ROOF = "roof_structure"


# ------------------------------------------------------------------ the walk
def tile_key(prim_name: str) -> str | None:
    """``T2_n6`` -> ``2_-6`` and ``T2_6`` -> ``2_6`` (the manifest's spelling), or None."""
    match = TILE_RE.match(prim_name)
    if not match:
        return None
    sign = -1 if match.group(2) else 1
    return f"{int(match.group(1))}_{sign * int(match.group(3))}"


def source_of(rest: list[str]) -> str:
    if rest[:1] == ["Trees"]:
        return "trees"
    if rest[:1] == ["Furniture"]:
        return "furn"
    return "city"


def _bucket() -> dict:
    return {"prims": 0, "instances": 0}


def census(stage) -> dict:
    per_tile: dict[str, dict[str, dict]] = defaultdict(lambda: defaultdict(_bucket))
    by_source: dict[str, dict[str, dict[str, dict]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(_bucket)))
    instancer_prims: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    outside: dict[str, dict] = defaultdict(_bucket)
    total_prims = total_instances = 0
    seen_tiles: set[str] = set()

    for prim in stage.Traverse():
        parts = str(prim.GetPath()).split("/")
        tile = None
        source = "outside"
        rest: list[str] = []
        if len(parts) > 3 and parts[1] == "World" and parts[2] == "Tiles":
            tile = tile_key(parts[3])
            rest = parts[4:]
            if tile:
                source = source_of(rest)
                seen_tiles.add(tile)

        label = scene.class_label(prim)
        if label:
            if tile:
                per_tile[tile][label]["prims"] += 1
                by_source[tile][source][label]["prims"] += 1
                if prim.IsA(UsdGeom.PointInstancer):
                    instancer_prims[tile][source] += 1
            else:
                outside[label]["prims"] += 1
            total_prims += 1

        if prim.IsA(UsdGeom.PointInstancer):
            inherited = scene.inherited_class_label(prim)
            if inherited:
                indices = UsdGeom.PointInstancer(prim).GetProtoIndicesAttr().Get()
                count = len(indices) if indices is not None else 0
                if tile:
                    per_tile[tile][inherited]["instances"] += count
                    by_source[tile][source][inherited]["instances"] += count
                else:
                    outside[inherited]["instances"] += count
                total_instances += count

    return {
        "per_tile": {tile: {cls: dict(v) for cls, v in classes.items()}
                     for tile, classes in per_tile.items()},
        "by_source": {tile: {src: {cls: dict(v) for cls, v in classes.items()}
                             for src, classes in sources.items()}
                      for tile, sources in by_source.items()},
        "instancer_prims": {tile: dict(sources) for tile, sources in instancer_prims.items()},
        "outside": {cls: dict(v) for cls, v in outside.items()},
        "total_prims": total_prims,
        "total_instances": total_instances,
        "tile_keys": sorted(seen_tiles, key=tile_sort_key),
    }


def tile_sort_key(key: str) -> tuple[int, int]:
    tx, tz = key.split("_")
    return int(tx), int(tz)


# ------------------------------------------------------------------ variants and strategies
def _tile_uid(classes: dict) -> int:
    return sum(v["prims"] + v["instances"] for v in classes.values())


def _tree_furn(by_source: dict, tile: str, field: str) -> int:
    return sum(v[field] for src in ("trees", "furn")
               for v in by_source.get(tile, {}).get(src, {}).values())


def _tree_furn_classes(by_source: dict, tile: str) -> set[str]:
    """Classes whose only carriers in this tile are the tree/furniture layers."""
    city = by_source.get(tile, {}).get("city", {})
    only = set()
    for src in ("trees", "furn"):
        for cls in by_source.get(tile, {}).get(src, {}):
            if not city.get(cls, {}).get("prims") and not city.get(cls, {}).get("instances"):
                only.add(cls)
    return only


def variants(census_data: dict) -> dict:
    per_tile = census_data["per_tile"]
    by_source = census_data["by_source"]
    outside_uids = sum(v["prims"] + v["instances"] for v in census_data["outside"].values())
    out = {}
    for tile in per_tile:
        classes = per_tile[tile]
        a = _tile_uid(classes)
        roof = classes.get(ROOF, {}).get("prims", 0) + classes.get(ROOF, {}).get("instances", 0)
        tf_instances = _tree_furn(by_source, tile, "instances")
        tf_prims = _tree_furn(by_source, tile, "prims")
        tf_classes = _tree_furn_classes(by_source, tile)
        out[tile] = {
            "a_exported": a,
            "b_host_roof_dropped": a - roof,
            "c_trees_furn_instancers": (a - roof - tf_instances
                                        - sum(census_data["instancer_prims"].get(tile, {}).get(src, 0)
                                              for src in ("trees", "furn"))),
            "c_all_trees_furn": a - roof - tf_instances - tf_prims,
            "roof_structure": roof,
            "trees_furn_instances": tf_instances,
            "trees_furn_instancer_prims": sum(census_data["instancer_prims"].get(tile, {}).get(src, 0)
                                              for src in ("trees", "furn")),
            "trees_furn_prims": tf_prims,
            "classes": len(classes),
            "classes_b": len([c for c in classes if c != ROOF]),
            "classes_c_all": len([c for c in classes if c != ROOF and c not in tf_classes]),
            "instances": sum(v["instances"] for v in classes.values()),
            "instances_b": sum(v["instances"] for c, v in classes.items() if c != ROOF),
            "labelled_prims": sum(v["prims"] for v in classes.values()),
            "labelled_prims_b": sum(v["prims"] for c, v in classes.items() if c != ROOF),
        }
    out["_outside"] = outside_uids
    return out


def stats(values: list[int]) -> dict:
    ordered = sorted(values)
    n = len(ordered)

    def percentile(p: float) -> float:
        k = (n - 1) * p / 100.0
        lo, hi = math.floor(k), math.ceil(k)
        if lo == hi:
            return float(ordered[lo])
        return ordered[lo] * (hi - k) + ordered[hi] * (k - lo)

    return {
        "n": n,
        "sum": sum(ordered),
        "mean": sum(ordered) / n,
        "p95": percentile(95.0),
        "min": ordered[0],
        "max": ordered[-1],
    }


def strategies(variant_data: dict) -> dict:
    """Per-tile uid demand of each labelling strategy, under the variants that matter for it."""
    tiles = [t for t in variant_data if not t.startswith("_")]
    rows = {}
    for name in ("a_exported", "b_host_roof_dropped", "c_trees_furn_instancers", "c_all_trees_furn"):
        rows[name] = {"totals": stats([variant_data[t][name] for t in tiles])}
    rows["a_exported"]["strategy_1_class_only"] = stats([variant_data[t]["classes"] for t in tiles])
    rows["b_host_roof_dropped"]["strategy_1_class_only"] = stats([variant_data[t]["classes_b"] for t in tiles])
    rows["c_all_trees_furn"]["strategy_1_class_only"] = stats([variant_data[t]["classes_c_all"] for t in tiles])
    # route 2: one labelled parent Xform per class per tile, descendants unlabelled. The parent costs one uid per
    # class, but every unlabelled PointInstancer under it still inherits the class and charges one uid per instance.
    rows["a_exported"]["strategy_1b_parent_xform"] = stats(
        [variant_data[t]["classes"] + variant_data[t]["instances"] for t in tiles])
    rows["b_host_roof_dropped"]["strategy_1b_parent_xform"] = stats(
        [variant_data[t]["classes_b"] + variant_data[t]["instances_b"] for t in tiles])
    rows["a_exported"]["strategy_2_labelled_prims"] = stats([variant_data[t]["labelled_prims"] for t in tiles])
    rows["b_host_roof_dropped"]["strategy_2_labelled_prims"] = stats(
        [variant_data[t]["labelled_prims_b"] for t in tiles])
    rows["strategy_3_texture"] = {"per_tile_uids": 0}
    return rows


def budget_rows(strategies_data: dict, manifest_tiles: int, target_cap: int, actor_reserve: int) -> dict:
    scenery_budget = target_cap - actor_reserve
    # The hard check is tile-only too: the fixed far-ring overhead is reported separately in the JSON/report.
    hard_budget = scene.SEMANTIC_UID_LIMIT - scene.SEMANTIC_UID_RESERVE
    # explicit flattening keeps the JSON obvious: one row per (variant, strategy)
    flat = {}
    for vname, row in strategies_data.items():
        if vname == "strategy_3_texture":
            flat[vname] = {
                "per_tile_mean": 0.0,
                "per_tile_p95": 0.0,
                "tiles_fit_mean": manifest_tiles,
                "tiles_fit_p95": manifest_tiles,
                "whole_city_uids_mean": ACTOR_UIDS,
                "whole_city_uids_p95": ACTOR_UIDS,
                "fits_whole_city_mean": True,
                "fits_whole_city_p95": True,
                "fits_hard_limit_mean": True,
                "fits_hard_limit_p95": True,
            }
            continue
        for sname, stat in row.items():
            if sname == "totals":
                key = f"{vname}:uids"
            elif sname == "strategy_1_class_only":
                key = "strategy_1_class_only:" + ("b" if vname.startswith("b_") else
                                                  "c_all" if vname.startswith("c_all") else "a")
            elif sname == "strategy_1b_parent_xform":
                key = "strategy_1b_parent_xform:" + ("b" if vname.startswith("b_") else "a")
            elif sname == "strategy_2_labelled_prims":
                key = "strategy_2_labelled_prims:" + ("b" if vname.startswith("b_") else "a")
            else:
                continue
            mean = stat["mean"]
            p95 = stat["p95"]
            flat[key] = {
                "per_tile_mean": mean,
                "per_tile_p95": p95,
                "tiles_fit_mean": manifest_tiles if mean <= 0 else math.floor(scenery_budget / mean),
                "tiles_fit_p95": manifest_tiles if p95 <= 0 else math.floor(scenery_budget / p95),
                "whole_city_uids_mean": manifest_tiles * mean + ACTOR_UIDS,
                "whole_city_uids_p95": manifest_tiles * p95 + ACTOR_UIDS,
                "fits_whole_city_mean": manifest_tiles * mean + ACTOR_UIDS <= target_cap,
                "fits_whole_city_p95": manifest_tiles * p95 + ACTOR_UIDS <= target_cap,
                "fits_hard_limit_mean": manifest_tiles * mean + ACTOR_UIDS <= hard_budget,
                "fits_hard_limit_p95": manifest_tiles * p95 + ACTOR_UIDS <= hard_budget,
            }
    return flat


# ------------------------------------------------------------------ the streaming ring
def ring_count(radius_m: float, tile_m: int, position: tuple[float, float], margin_tiles: float) -> int:
    """Tiles whose centre is within radius + margin, around one world position (metres)."""
    reach = radius_m + tile_m * margin_tiles
    px, pz = position
    lo_x = math.floor((px - reach) / tile_m)
    hi_x = math.floor((px + reach) / tile_m)
    lo_z = math.floor((pz - reach) / tile_m)
    hi_z = math.floor((pz + reach) / tile_m)
    count = 0
    for tx in range(lo_x, hi_x + 1):
        cx = tx * tile_m + tile_m / 2.0
        for tz in range(lo_z, hi_z + 1):
            if math.hypot(cx - px, tz * tile_m + tile_m / 2.0 - pz) <= reach:
                count += 1
    return count


def ring_stats(radius_m: float, tile_m: int, margin_tiles: float) -> dict:
    centre = ring_count(radius_m, tile_m, (tile_m / 2.0, tile_m / 2.0), margin_tiles)
    counts = [ring_count(radius_m, tile_m, (ox, oz), margin_tiles)
              for ox in range(0, tile_m) for oz in range(0, tile_m)]
    return {
        "radius_m": radius_m,
        "radius_tiles": radius_m / tile_m,
        "effective_radius_m": radius_m + tile_m * margin_tiles,
        "effective_radius_tiles": radius_m / tile_m + margin_tiles,
        "tiles_at_tile_centre": centre,
        "tiles_min": min(counts),
        "tiles_max": max(counts),
    }


# ------------------------------------------------------------------ main
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scene", type=Path, default=REPO / SCENE_REL,
                        help=f"composed stage (default {SCENE_REL})")
    parser.add_argument("--json", type=Path, default=None,
                        help="write the full census and derived tables here (optional)")
    parser.add_argument("--tile-m", type=int, default=TILE_M)
    parser.add_argument("--near-r", type=float, default=NEAR_R_M)
    parser.add_argument("--unload-r", type=float, default=UNLOAD_R_M)
    parser.add_argument("--margin-tiles", type=float, default=RING_MARGIN_TILES)
    parser.add_argument("--target-cap", type=int, default=TARGET_UID_CAP)
    parser.add_argument("--actor-reserve", type=int, default=ACTOR_RESERVE)
    args = parser.parse_args(argv)

    if not args.scene.exists():
        print(f"error: {args.scene} does not exist (run tools/usd/compose_scene.py first)", file=sys.stderr)
        return 2
    stage = Usd.Stage.Open(str(args.scene))
    if not stage:
        print(f"error: usd-core could not open {args.scene}", file=sys.stderr)
        return 2

    data = census(stage)

    # The authoritative check: the same rule the live host uses must produce the same class table.
    expected_counts, _ = scene.semantic_instances(stage)
    measured = defaultdict(int)
    for classes in data["per_tile"].values():
        for cls, v in classes.items():
            measured[cls] += v["prims"] + v["instances"]
    for cls, v in data["outside"].items():
        measured[cls] += v["prims"] + v["instances"]
    measured = dict(measured)
    if measured != expected_counts:
        print("error: per-class census disagrees with scene.semantic_instances", file=sys.stderr)
        for cls in sorted(set(measured) | set(expected_counts)):
            if measured.get(cls) != expected_counts.get(cls):
                print(f"  {cls}: census {measured.get(cls)} vs scene {expected_counts.get(cls)}", file=sys.stderr)
        return 1

    variant_data = variants(data)
    strategy_data = strategies(variant_data)

    manifest_tiles = None
    manifest_path = REPO / MANIFEST_REL
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        manifest_tiles = int(manifest["tiles"]) if isinstance(manifest.get("tiles"), int) else len(manifest["tiles"])

    budget = budget_rows(strategy_data, manifest_tiles, args.target_cap, args.actor_reserve) if manifest_tiles else {}
    rings = {
        "near": ring_stats(args.near_r, args.tile_m, args.margin_tiles),
        "unload": ring_stats(args.unload_r, args.tile_m, args.margin_tiles),
    }

    city_dir = REPO / CITY_REL
    layer_tiles = {path.stem for path in city_dir.glob("*.usda") if path.stem != "city"} if city_dir.exists() else set()
    tile_keys = set(data["tile_keys"])

    try:
        scene_relative = str(args.scene.resolve().relative_to(REPO))
    except ValueError:
        scene_relative = str(args.scene)
    report = {
        "scene": str(args.scene),
        "scene_relative": scene_relative,
        "tile_m": args.tile_m,
        "uid_limit": scene.SEMANTIC_UID_LIMIT,
        "uid_reserve_code": scene.SEMANTIC_UID_RESERVE,
        "target_cap": args.target_cap,
        "actor_reserve": args.actor_reserve,
        "vehicle_slots": VEHICLE_SLOTS,
        "walker_slots": WALKER_SLOTS,
        "actor_uids": ACTOR_UIDS,
        "tile_count": len(data["tile_keys"]),
        "manifest_tiles": manifest_tiles,
        "stage": {
            "uids": data["total_prims"] + data["total_instances"],
            "labelled_prims": data["total_prims"],
            "instancer_instances": data["total_instances"],
            "outside_tiles": {
                "uids": variant_data["_outside"],
                "classes": data["outside"],
            },
            "tile_uids_a": sum(v["a_exported"] for k, v in variant_data.items() if not k.startswith("_")),
        },
        "class_totals": expected_counts,
        "tiles": data["tile_keys"],
        "per_tile": variant_data,
        "per_tile_class": data["per_tile"],
        "by_source": data["by_source"],
        "strategy_tiles": strategy_data,
        "budget": budget,
        "rings": rings,
        "layer_files_not_in_stage": sorted(layer_tiles - tile_keys),
        "stage_tiles_without_layer": sorted(tile_keys - layer_tiles),
    }
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")

    tiles_only = [v for k, v in variant_data.items() if not k.startswith("_")]
    print(f"scene      : {report['scene_relative']} ({report['tile_count']} tiles)")
    print(f"stage uids : {report['stage']['uids']:,} = {data['total_prims']:,} labelled prims + "
          f"{data['total_instances']:,} PointInstancer instances (class table matches scene.semantic_instances)")
    print(f"outside    : {variant_data['_outside']:,} uids in the far ring / non-tile prims")
    for key, label in (("a_exported", "a exported"), ("b_host_roof_dropped", "b roof dropped"),
                       ("c_trees_furn_instancers", "c trees/furn inst dropped"),
                       ("c_all_trees_furn", "c all trees/furn labels dropped")):
        values = [v[key] for v in tiles_only]
        s = stats(values)
        print(f"{label:30}: tiles {s['sum']:>7,}  mean/tile {s['mean']:8.2f}  p95 {s['p95']:8.2f}  max {s['max']:,}")
    print("strategies (per tile uid demand):")
    for key, stat in strategy_data.items():
        if key == "strategy_3_texture":
            print(f"  {key:28}: static 0")
            continue
        for sname, s in stat.items():
            label = f"{key}:{sname}" if sname != "totals" else f"{key}:uids"
            print(f"  {label:44}: mean {s['mean']:8.2f}  p95 {s['p95']:8.2f}  max {s['max']:,}")
    if budget:
        print(f"budget     : {args.target_cap:,} - {args.actor_reserve:,} reserve = "
              f"{args.target_cap - args.actor_reserve:,} scenery uids")
        for key, row in budget.items():
            print(f"  {key:44}: fit tiles mean {row['tiles_fit_mean']:>6}  p95 {row['tiles_fit_p95']:>6}"
                  f"  whole city {row['whole_city_uids_mean']:>12,.0f} uids")
    for key, ring in rings.items():
        print(f"ring {key:7}: R {ring['radius_m']:.0f} m -> {ring['tiles_at_tile_centre']} tiles at a tile centre, "
              f"{ring['tiles_min']}-{ring['tiles_max']} over positions "
              f"({ring['effective_radius_tiles']:.2f} tile radii incl. the 0.7 margin)")
    if report["layer_files_not_in_stage"]:
        print(f"warning: city layers not in the stage: {report['layer_files_not_in_stage']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
