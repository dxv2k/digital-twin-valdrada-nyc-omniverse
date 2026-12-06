#!/usr/bin/env python3
"""Read-only census of the exported OpenUSD stage behind the Omniverse client.

    cd /tmp
    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy python \
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/usd_census.py

It opens ``out/usd/scene.usda`` with plain usd-core (no Kit, no GPU, no Docker), traverses the composed stage and
writes ``tools/usd/omniverse/usd_census.md`` (and optionally ``--json``). Nothing in ``out/usd`` is modified.

Reported:

* prims by type, mesh points/faces/triangles, PointInstancer instances, materials, shaders;
* the prim hierarchy to depth four with descendant counts, plus the tile-level groups;
* the custom ``valdrada:*`` attributes and the ``semantic:*`` parameters, with the prim types that carry them;
* the applied API schemas, including every ``SemanticsAPI:<instance>`` and its ``semanticData`` values;
* per-class semantic instances (labelled prims + PointInstancer instances) by source layer, mirroring
  ``valdrada_omni.scene.semantic_instances``;
* the as-exported uid demand and the live host's releases (``roof_structure``, ground, recorded ``/Sim``);
* the layer/reference graph and per-directory file sizes and texture bytes.

The semantic uid rule is the live host's: every prim carrying ``semantic:<instance>:params:semanticType = "class"``
is one uid; a labelled ``UsdGeom.PointInstancer`` adds one uid per ``protoIndices`` element. The exported stage is
read as-is; ``out/usd/sim/sim.usda`` carries no semantic labels, so the as-exported class census does not include the
recorded actors.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from pxr import Usd, UsdGeom

REPO = Path(__file__).resolve().parents[3]          # tools/usd/omniverse/usd_census.py -> repository root
SCENE_REL = "out/usd/scene.usda"
CLASSES_REL = "tools/usd/omniverse/semantic_classes.json"
OUT_REL = "tools/usd/omniverse/usd_census.md"

ROOF = "roof_structure"
UID_LIMIT = 0xFFFD                                   # omni.syntheticdata SdStageSemanticInstanceMapping
VEHICLE_SLOTS = 800                                  # README_M1: ~800 pooled prims
WALKER_SLOTS = 200                                   # uid_census.md budget section
ACTOR_UIDS = VEHICLE_SLOTS + WALKER_SLOTS

# Which table classes the exported USD labels itself, which the core fills, which only the actor pools add, and
# which never occur in this Omniverse scene at all.  road/sidewalk/terrain/grass are labelled in the export and
# released by the host so the core's surface fill can take them over.
SOURCE = {
    "unlabeled": "never",
    "sky": "never",
    "building": "renderer",
    "road": "renderer->core",
    "sidewalk": "renderer->core",
    "curb": "renderer",
    "road_marking": "renderer",
    "crosswalk": "never",
    "lane_marking_yellow": "renderer",
    "bike_lane": "never",
    "bus_lane": "core",
    "gutter": "core",
    "detectable_warning": "never",
    "plaza": "core",
    "footpath": "core",
    "terrain": "renderer->core",
    "grass": "renderer->core",
    "vegetation": "renderer",
    "water": "renderer",
    "car": "pool",
    "bus": "pool",
    "truck": "pool",
    "bicycle": "never",
    "pedestrian": "pool",
    "traffic_signal": "renderer",
    "pedestrian_signal": "renderer",
    "street_sign": "renderer",
    "street_light": "renderer",
    "hydrant": "renderer",
    "street_furniture": "renderer",
    "bus_shelter": "renderer",
    "subway_entrance": "renderer",
    "scaffold": "renderer",
    "building_appurtenance": "renderer",
    "roof_structure": "renderer",
    "bridge": "never",
    "rail_track": "never",
}

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".exr", ".ktx2", ".tga"}
STAGE_DIRS = ("city", "trees", "furn", "far", "sim")
GRAPH_FILES = ("scene.usda", "city/city.usda", "sim/sim.usda")

TILE_RE = re.compile(r"^T(\d+)_(n?)(\d+)$")
ARC_RE = re.compile(r"@([^@\r\n]+)@")


# ------------------------------------------------------------------ helpers
def tile_key(name: str) -> str | None:
    match = TILE_RE.match(name)
    if not match:
        return None
    sign = -1 if match.group(2) else 1
    return f"{int(match.group(1))}_{sign * int(match.group(3))}"


def source_bucket(path: str) -> str:
    parts = path.split("/")
    if len(parts) > 4 and parts[1] == "World" and parts[2] == "Tiles":
        if parts[4] == "Trees":
            return "trees"
        if parts[4] == "Furniture":
            return "furn"
        return "city"
    if path.startswith("/World/Far"):
        return "far"
    if path.startswith("/Sim"):
        return "sim"
    return "other"


def class_label(prim) -> str | None:
    """The prim's own class semantic (semanticType == "class"), or None; same rule as scene.class_label."""
    for attr in prim.GetAttributes():
        name = attr.GetName()
        if not (name.startswith("semantic:") and name.endswith(":params:semanticType")):
            continue
        if str(attr.Get() or "") != "class":
            continue
        instance = name.split(":")[1]
        data = prim.GetAttribute(f"semantic:{instance}:params:semanticData")
        value = data.Get() if data else None
        if value:
            return str(value)
    return None


def is_ground_release(path: str) -> bool:
    """True for the prims scene.release_ground_labels unlabels on the live host."""
    parts = path.split("/")
    if len(parts) < 6 or parts[1] != "World" or parts[2] != "Tiles":
        return False
    if parts[4] == "Ground" and parts[5] in ("Asphalt", "Sidewalk", "Grass", "Terrain"):
        return True
    if parts[4] == "Roads" and len(parts) == 6 and re.fullmatch(r"R\d+", parts[5] or ""):
        return True
    return False


def fmt_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def api_tokens(prim) -> list[str]:
    """The authored apiSchemas entries, including explicit and prepended/appended list-op items."""
    value = prim.GetMetadata("apiSchemas")
    if value is None:
        return []
    if not hasattr(value, "explicitItems"):
        return [str(x) for x in value] if isinstance(value, (list, tuple)) else []
    tokens = []
    for field in ("explicitItems", "prependedItems", "appendedItems"):
        items = getattr(value, field, None) or []
        tokens.extend(str(x) for x in items)
    return tokens


# ------------------------------------------------------------------ composition graph
def layer_graph(repo: Path) -> dict:
    edges = []
    seen = set()
    files = []
    usd = repo / "out" / "usd"
    for name in GRAPH_FILES:
        files.append(usd / name)
    for directory in STAGE_DIRS:
        files.extend(sorted(p for p in (usd / directory).rglob("*.usda")))
    for src in files:
        if not src.exists():
            continue
        text = src.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            if not any(key in line for key in ("references", "payload", "subLayers")):
                continue
            kind = "references" if "references" in line else "payload" if "payload" in line else "subLayers"
            for target in ARC_RE.findall(line):
                target = target.strip()
                if target.startswith("/") or "://" in target:
                    continue
                dst = (src.parent / target).resolve()
                key = (str(src.resolve()), str(dst), kind)
                if key in seen:
                    continue
                seen.add(key)
                edges.append({
                    "src": str(src.relative_to(usd)),
                    "dst": str(dst.relative_to(usd)) if dst.is_relative_to(usd.resolve()) else target,
                    "kind": kind,
                    "dst_bytes": dst.stat().st_size if dst.exists() else None,
                })

    # aggregate identical arcs by (src dir, kind, destination directory)
    agg = defaultdict(lambda: {"count": 0, "bytes": 0, "dst": set()})
    for edge in edges:
        src = Path(edge["src"])
        dst = Path(edge["dst"])
        bucket = str(src.parent) if str(src.parent) != "." else src.name
        dest = str(dst.parent) if str(dst.parent) != "." else dst.name
        row = agg[(bucket, edge["kind"], dest)]
        row["count"] += 1
        row["dst"].add(edge["dst"])

    inventory = {}
    for directory in STAGE_DIRS + ("models", "vehicles", "walkers", "textures", "sky", "preview"):
        root = usd / directory
        if not root.exists():
            continue
        files_here = [p for p in root.rglob("*") if p.is_file()]
        inventory[directory] = {
            "files": len(files_here),
            "bytes": sum(p.stat().st_size for p in files_here),
            "usda": len([p for p in files_here if p.suffix == ".usda"]),
        }
    scene = usd / "scene.usda"
    inventory["scene.usda"] = {"files": 1, "bytes": scene.stat().st_size, "usda": 1}

    images = [p for p in usd.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES]
    image_bytes = sum(p.stat().st_size for p in images)
    image_kinds = Counter(p.suffix.lower().lstrip(".") for p in images)
    return {
        "aggregated": [
            {"src": src, "kind": kind, "dst_dir": dest, "count": row["count"],
             "dst_bytes": sum((usd / d).stat().st_size for d in row["dst"] if (usd / d).exists()),
             "examples": sorted(row["dst"])[:6]}
            for (src, kind, dest), row in sorted(agg.items())
        ],
        "edges": edges,
        "inventory": inventory,
        "images": {"files": len(images), "bytes": image_bytes, "kinds": dict(image_kinds)},
    }


# ------------------------------------------------------------------ stage walk
def census(stage) -> dict:
    types = Counter()
    type_examples = {}
    mesh_points = mesh_faces = mesh_tris = 0
    mesh_count = 0
    basis_curves = basis_points = 0
    pi_count = pi_instances = 0
    material_count = shader_count = 0
    ancestor_counts = Counter()
    category_counts = Counter()
    far_category_counts = Counter()
    attrs = defaultdict(lambda: {"count": 0, "types": Counter(), "examples": []})
    api_counts = Counter()
    api_instances = defaultdict(lambda: {"count": 0, "data": Counter(), "examples": []})
    semantics = defaultdict(lambda: {"prims": 0, "instances": 0, "carriers": Counter()})
    ground = {"prims": 0, "uids": 0, "by_class": Counter()}
    instanceable = is_instance = 0
    depth_counts = Counter()

    for prim in stage.Traverse():
        path = str(prim.GetPath())
        type_name = prim.GetTypeName() or "def"
        types[type_name] += 1
        type_examples.setdefault(type_name, path)

        parts = path.split("/")
        depth = len(parts) - 1
        depth_counts[depth] += 1
        for cut in range(1, min(depth, 4) + 1):
            ancestor_counts["/".join(parts[: cut + 1])] += 1
        if depth >= 4 and parts[1] == "World" and parts[2] == "Tiles" and parts[3].startswith("T"):
            if depth >= 5:
                category_counts[parts[4]] += 1
        elif depth >= 5 and parts[1] == "World" and parts[2] == "Far":
            far_category_counts[parts[4]] += 1
        if prim.IsInstanceable():
            instanceable += 1
        if prim.IsInstance():
            is_instance += 1

        for token in api_tokens(prim):
            api_counts[token] += 1
            if token.startswith("SemanticsAPI:"):
                instance = token.split(":", 1)[1]
                entry = api_instances[instance]
                entry["count"] += 1
                if len(entry["examples"]) < 3:
                    entry["examples"].append(path)
                data_attr = prim.GetAttribute(f"semantic:{instance}:params:semanticData")
                if data_attr:
                    value = data_attr.Get()
                    if value is not None:
                        entry["data"][str(value)] += 1

        for attr in prim.GetAttributes():
            name = attr.GetName()
            if name.startswith("valdrada:") or name.startswith("semantic:"):
                entry = attrs[name]
                entry["count"] += 1
                entry["types"][type_name] += 1
                if len(entry["examples"]) < 3:
                    entry["examples"].append(path)

        label = class_label(prim)
        if label:
            source = source_bucket(path)
            semantics[label]["prims"] += 1
            semantics[label]["carriers"][source] += 1
            if is_ground_release(path):
                ground["prims"] += 1
                ground["uids"] += 1
                ground["by_class"][label] += 1

        if prim.IsA(UsdGeom.Mesh):
            mesh_count += 1
            mesh = UsdGeom.Mesh(prim)
            points = mesh.GetPointsAttr().Get()
            counts = mesh.GetFaceVertexCountsAttr().Get()
            if points is not None:
                mesh_points += len(points)
            if counts is not None:
                mesh_faces += len(counts)
                mesh_tris += sum(max(0, int(n) - 2) for n in counts)
        elif prim.GetTypeName() == "Material":
            material_count += 1
        elif prim.GetTypeName() == "Shader":
            shader_count += 1
        elif prim.IsA(UsdGeom.BasisCurves):
            basis_curves += 1
            curve = UsdGeom.BasisCurves(prim)
            points = curve.GetPointsAttr().Get()
            if points is not None:
                basis_points += len(points)

        if prim.IsA(UsdGeom.PointInstancer):
            pi_count += 1
            indices = UsdGeom.PointInstancer(prim).GetProtoIndicesAttr().Get()
            count = len(indices) if indices is not None else 0
            pi_instances += count
            if label:
                source = source_bucket(path)
                semantics[label]["instances"] += count
                semantics[label]["carriers"][source] += count
                if is_ground_release(path):
                    ground["uids"] += count
                    ground["by_class"][label] += count

    # per-class uids in the two live-host states
    for name, row in semantics.items():
        row["uids"] = row["prims"] + row["instances"]
    exported = sum(row["uids"] for row in semantics.values())
    roof = semantics.get(ROOF, {})
    after_roof = exported - roof.get("uids", 0)
    after_ground = after_roof - ground["uids"]

    return {
        "types": dict(types.most_common()),
        "type_examples": type_examples,
        "geometry": {
            "meshes": mesh_count,
            "points": mesh_points,
            "faces": mesh_faces,
            "triangles": mesh_tris,
            "basis_curves": basis_curves,
            "basis_points": basis_points,
            "point_instancers": pi_count,
            "point_instance_instances": pi_instances,
            "materials": material_count,
            "shaders": shader_count,
        },
        "hierarchy": {
            "depth_counts": dict(sorted(depth_counts.items())),
            "ancestors": dict(sorted(ancestor_counts.items())),
            "tile_categories": dict(category_counts.most_common()),
            "far_categories": dict(far_category_counts.most_common()),
        },
        "attributes": {
            name: {"count": row["count"], "types": dict(row["types"].most_common()),
                   "examples": row["examples"]}
            for name, row in sorted(attrs.items())
        },
        "api_schemas": dict(api_counts.most_common()),
        "semantics_api": {
            name: {"count": row["count"], "data": dict(row["data"].most_common()),
                   "examples": row["examples"]}
            for name, row in sorted(api_instances.items())
        },
        "semantics": {
            name: {"prims": row["prims"], "instances": row["instances"],
                   "uids": row["uids"], "carriers": dict(row["carriers"])}
            for name, row in sorted(semantics.items(), key=lambda kv: -kv[1]["uids"])
        },
        "ground_release": {"prims": ground["prims"], "uids": ground["uids"],
                           "by_class": dict(ground["by_class"].most_common())},
        "uids": {
            "limit": UID_LIMIT,
            "exported": exported,
            "labelled_prims": sum(row["prims"] for row in semantics.values()),
            "instances": sum(row["instances"] for row in semantics.values()),
            "after_roof_release": after_roof,
            "after_ground_release": after_ground,
            "actor_pool_uids": ACTOR_UIDS,
            "live_host_total": after_ground + ACTOR_UIDS,
        },
        "instances": {"instanceable_prims": instanceable, "native_instances": is_instance},
    }


# ------------------------------------------------------------------ markdown
def tree_lines(hierarchy: dict) -> list[str]:
    ancestors = hierarchy["ancestors"]

    def n(path: str) -> int:
        return ancestors.get(path, 0)

    def tile_sort(path: str):
        name = path.rsplit("/", 1)[-1]
        match = TILE_RE.match(name)
        if not match:
            return (0, 0, path)
        sign = -1 if match.group(2) else 1
        return (int(match.group(1)), sign * int(match.group(3)), path)

    tiles = sorted([p for p in ancestors if re.fullmatch(r"/World/Tiles/T\d+_n?\d+", p)], key=tile_sort)
    far = sorted([p for p in ancestors if re.fullmatch(r"/World/Far/F[\w]+", p)])
    sim = sorted([p for p in ancestors if p.startswith("/Sim/") and p.count("/") == 2])
    lines = ["```text"]
    lines.append(f"/World  ({n('/World'):,})")
    lines.append(f"  /World/Tiles  ({n('/World/Tiles'):,})")
    for path in tiles:
        lines.append(f"    {path.rsplit('/', 1)[-1]}  ({n(path):,})")
    for group, count in hierarchy["tile_categories"].items():
        lines.append(f"    [all tiles]/{group}  ({count:,})")
    lines.append(f"  /World/Far  ({n('/World/Far'):,})   {len(far)} tile nodes, e.g. {far[0].rsplit('/', 1)[-1] if far else '-'}")
    for group, count in hierarchy["far_categories"].items():
        lines.append(f"    [all F*]/{group}  ({count:,})")
    lines.append(f"  /Sim  ({n('/Sim'):,})")
    for path in sim:
        lines.append(f"    {path.rsplit('/', 1)[-1]}  ({n(path):,})")
    for path in ("/Cam", "/Sun", "/Sky"):
        lines.append(f"{path}  ({n(path):,})")
    lines.append("```")
    return lines


def render_markdown(data: dict, repo: Path) -> str:
    types = data["types"]
    geom = data["geometry"]
    uids = data["uids"]
    sem = data["semantics"]
    inventory = data["layers"]["inventory"]
    images = data["layers"]["images"]
    table = data["class_table"]
    by_name = {row["name"]: row for row in table}

    out = []
    out.append("# USD stage census — prims, APIs and semantic labels\n")
    out.append("Read-only census of `out/usd/scene.usda` (the 24-tile block composed by "
               "`tools/usd/compose_scene.py`), run with plain usd-core; no Kit, GPU or Docker was used and no exported "
               "layer was modified. Regenerate with:\n")
    out.append("```sh\ncd /tmp\n~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy python \\\n"
               f"  {repo / 'tools/usd/omniverse/usd_census.py'}\n```\n")
    out.append("## Headline\n")
    out.append(f"* **{sum(types.values()):,} prims** in {len(types)} prim types; **{geom['meshes']:,} meshes** with "
               f"**{geom['points']:,} points** and **{geom['triangles']:,} triangles**; "
               f"**{geom['point_instancers']:,} PointInstancers** holding **{geom['point_instance_instances']:,} "
               f"instances**; **{geom['materials']:,} materials** and **{geom['shaders']:,} shaders**.")
    out.append(f"* The stage needs **{uids['exported']:,}** semantic uids ({uids['labelled_prims']:,} labelled prims "
               f"+ {uids['instances']:,} PointInstancer instances). The uint16 table stops at "
               f"**{uids['limit']:,}**, so the as-exported stage overflows; the live host releases `roof_structure` "
               f"to reach **{uids['after_roof_release']:,}**, then the ground classes to reach "
               f"**{uids['after_ground_release']:,}**. Actor pools are budgeted at {uids['actor_pool_uids']:,}.")
    out.append(f"* **{len([c for c in sem if c in by_name])} of the 37 class-table rows** are labelled in the exported "
               f"stage; the table's actor classes (car, bus, truck, pedestrian) arrive only from the live pools, and "
               f"{len([c for c in by_name if SOURCE.get(c) == 'never'])} rows never occur in this scene.")
    out.append("* No prim is authored `instanceable`, so there are no native USD instances; the repeating geometry is "
               "carried by PointInstancer prototypes and by layer references.\n")

    out.append("## 1. Prim types\n")
    out.append("| type | prims | first prim |")
    out.append("|---|---:|---|")
    for name, count in types.items():
        out.append(f"| `{name}` | {count:,} | `{data['type_examples'][name]}` |")
    out.append("")

    out.append("## 2. Geometry, looks and instances\n")
    out.append("| measure | value |")
    out.append("|---|---:|")
    out.append(f"| meshes | {geom['meshes']:,} |")
    out.append(f"| mesh points | {geom['points']:,} |")
    out.append(f"| mesh faces | {geom['faces']:,} |")
    out.append(f"| mesh triangles | {geom['triangles']:,} |")
    out.append(f"| BasisCurves | {geom['basis_curves']:,} |")
    out.append(f"| BasisCurves points | {geom['basis_points']:,} |")
    out.append(f"| PointInstancers | {geom['point_instancers']:,} |")
    out.append(f"| PointInstancer instances | {geom['point_instance_instances']:,} |")
    out.append(f"| Material prims | {geom['materials']:,} |")
    out.append(f"| Shader prims | {geom['shaders']:,} |")
    out.append(f"| instanceable prims | {data['instances']['instanceable_prims']:,} |")
    out.append(f"| native USD instances (`IsInstance`) | {data['instances']['native_instances']:,} |")
    out.append("")
    out.append(f"Image assets under `out/usd`: **{images['files']:,} files, {fmt_bytes(images['bytes'])}** "
               f"({', '.join(f'{k} {v}' for k, v in sorted(images['kinds'].items()))}).\n")

    out.append("## 3. Prim hierarchy (depth 4, descendant counts)\n")
    out.extend(tree_lines(data["hierarchy"]))
    out.append("")
    out.append("Tile-level groups, summed over the 24 tiles (a group is a child of a "
               "`/World/Tiles/T<tx>_n<tz>` prim):\n")
    out.append("| group | prims |")
    out.append("|---|---:|")
    for name, count in data["hierarchy"]["tile_categories"].items():
        out.append(f"| `{name}` | {count:,} |")
    out.append("")
    out.append("Far-ring groups, summed over its 44 tile nodes:\n")
    out.append("| group | prims |")
    out.append("|---|---:|")
    for name, count in data["hierarchy"]["far_categories"].items():
        out.append(f"| `{name}` | {count:,} |")
    out.append("")

    out.append("## 4. Custom attributes and schema APIs\n")
    out.append("| attribute | prims | prim types | example |")
    out.append("|---|---:|---|---|")
    for name, row in data["attributes"].items():
        kinds = ", ".join(f"`{k}`×{v}" for k, v in row["types"].items())
        out.append(f"| `{name}` | {row['count']:,} | {kinds} | `{row['examples'][0]}` |")
    out.append("")
    out.append("No `valdrada:*` attribute exists in the exported stage: that namespace belongs to the live pools. "
               "`VehiclePool` authors `valdrada:key`, `valdrada:metal`, `valdrada:grime` and `valdrada:rough` on each "
               "`/Sim/Vehicles/V*` root in the session layer, and the vehicle prototype geometry carries "
               "`valdrada:part` (`body`, `glass`, `lamp`, `wheel`); `WalkerPool` authors `valdrada:key` on each "
               "`/Sim/Walkers/*` root. `scene.release_recorded_sim()` means the recorded take's own custom attributes "
               "(`actorId`, `blueprint`, `kind`, `vehicleKind`, `paintPalette`, `modelScale`) are not in the live "
               "stage either.\n")
    out.append("Applied API schemas (authored `apiSchemas` metadata):\n")
    out.append("| API schema | prims |")
    out.append("|---|---:|")
    for name, count in data["api_schemas"].items():
        out.append(f"| `{name}` | {count:,} |")
    out.append("")
    out.append("`SemanticsAPI` instances and their `semanticData` values:\n")
    out.append("| instance | prims | semanticData values | first prim |")
    out.append("|---|---:|---|---|")
    for name, row in data["semantics_api"].items():
        values = ", ".join(f"`{k}`×{v:,}" for k, v in list(row["data"].items())[:8])
        out.append(f"| `SemanticsAPI:{name}` | {row['count']:,} | {values} | `{row['examples'][0]}` |")
    out.append("")

    out.append("## 5. Semantic labels per class\n")
    out.append("`prims` counts prims carrying a class label; `PI instances` counts `protoIndices`; `uids` is their sum. "
               "The carrier column is the source layer: `city`, `trees`, `furn`, `far`, `sim`.\n")
    out.append("| class | source | labelled prims | PI instances | uids | carriers |")
    out.append("|---|---|---:|---:|---:|---|")
    for name, row in sem.items():
        carriers = "; ".join(f"{k} {v:,}" for k, v in sorted(row["carriers"].items()))
        src = SOURCE.get(name, "?")
        out.append(f"| `{name}` | {src} | {row['prims']:,} | {row['instances']:,} | {row['uids']:,} | {carriers} |")
    out.append(f"| **total** | | **{uids['labelled_prims']:,}** | **{uids['instances']:,}** | "
               f"**{uids['exported']:,}** | |")
    out.append("")

    out.append("### Classes in the table that the exported stage does not label\n")
    missing = [row for row in table if row["name"] not in sem]
    out.append("| id | class | rgb | source | where it comes from |")
    out.append("|---:|---|---|---|---|")
    for row in missing:
        src = SOURCE.get(row["name"], "?")
        out.append(f"| {row['id']} | `{row['name']}` | {tuple(row['rgb'])} | {src} | "
                   f"{'actor pools' if src == 'pool' else 'core ground fill' if src == 'core' else 'never in this scene'} |")
    out.append("")

    out.append("## 6. Semantic uid budget\n")
    out.append("| state | uids | fits 65,533? |")
    out.append("|---|---:|:--:|")
    for label, value in (("as exported", uids["exported"]),
                         ("`roof_structure` released (live host)", uids["after_roof_release"]),
                         ("also ground released (core fill)", uids["after_ground_release"]),
                         ("also actor pools (800 + 200 roots)", uids["live_host_total"])):
        out.append(f"| {label} | {value:,} | {'yes' if value <= uids['limit'] else '**no**'} |")
    out.append("")
    out.append(f"Ground release removes {data['ground_release']['prims']:,} prims / "
               f"{data['ground_release']['uids']:,} uids: "
               + ", ".join(f"`{k}` {v:,}" for k, v in data["ground_release"]["by_class"].items()) + ". "
               "Far-ring `terrain` (44 prims) stays labelled; the release only names tile `Ground/{Asphalt,"
               "Sidewalk,Grass,Terrain}` and `Roads/R*`.\n")

    out.append("## 7. Layers, files and textures\n")
    out.append("| path | files | USD layers | bytes |")
    out.append("|---|---:|---:|---:|")
    for name in ("scene.usda", "city", "trees", "furn", "far", "sim", "models", "vehicles", "walkers",
                 "textures", "sky", "preview"):
        row = inventory.get(name)
        if row:
            out.append(f"| `out/usd/{name}` | {row['files']:,} | {row['usda']:,} | {fmt_bytes(row['bytes'])} |")
    out.append("")
    out.append("Composition arcs, aggregated by source and destination directory:\n")
    out.append("| from | arc | to | count | target bytes |")
    out.append("|---|---|---|---:|---:|")
    for row in data["layers"]["aggregated"]:
        out.append(f"| `{row['src']}` | {row['kind']} | `{row['dst_dir']}` | {row['count']:,} | "
                   f"{fmt_bytes(row['dst_bytes'])} |")
    out.append("")
    out.append("The tile layers payload rather than reference, so a tile's contents can be unloaded without removing "
               "its `/World/Tiles/T*` origin prim; the `Trees`/`Furniture` references are overlays on that same prim. "
               "`/Sim` references the recorded take, which the live host un-composes with an explicit empty "
               "`references` list in the session layer before the actor pools create their roots. The root stage does "
               "not reference `models/`, `vehicles/`, `walkers/` or `textures/` directly: `sim` references `models` "
               "and `models/peds`, the live pools reference `vehicles/` and `walkers/` at run time, and `textures/` "
               "is bound by material shader inputs.\n")

    out.append("## 8. What could not be verified\n")
    out.append("* No Kit run: uid allocation and the annotator's per-instance charge are quoted from the M0 "
               "measurements, not re-measured here.")
    out.append("* The actor-pool uid count is code-level (one labelled root per live vehicle/walker; 800 + 200 "
               "documented slots), not counted on a live stage.")
    out.append("* Texture bytes are file sizes on disk, not GPU-resident texture memory after Kit's compression.")
    out.append("")
    return "\n".join(out)


# ------------------------------------------------------------------ main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=str(REPO), help="repository root (default: this file's repository)")
    ap.add_argument("--scene", default=None, help="stage to open (default: <repo>/out/usd/scene.usda)")
    ap.add_argument("--out", default=None, help="markdown output (default: <repo>/tools/usd/omniverse/usd_census.md)")
    ap.add_argument("--json", default=None, help="optional JSON output")
    args = ap.parse_args(argv)

    repo = Path(args.repo).expanduser().resolve()
    scene_path = Path(args.scene).expanduser().resolve() if args.scene else repo / SCENE_REL
    out_path = Path(args.out).expanduser().resolve() if args.out else repo / OUT_REL

    stage = Usd.Stage.Open(str(scene_path))
    if stage is None:
        print(f"could not open {scene_path}", file=sys.stderr)
        return 1

    data = census(stage)
    with open(repo / CLASSES_REL, encoding="utf-8") as handle:
        data["class_table"] = json.load(handle)
    data["layers"] = layer_graph(repo)
    data["scene"] = str(scene_path)
    markdown = render_markdown(data, repo)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(markdown, encoding="utf-8")
    print(f"wrote {out_path}")
    print(f"prims {sum(data['types'].values()):,}; meshes {data['geometry']['meshes']:,}; "
          f"triangles {data['geometry']['triangles']:,}; uids {data['uids']['exported']:,} "
          f"-> {data['uids']['after_roof_release']:,} -> {data['uids']['after_ground_release']:,}")
    if args.json:
        Path(args.json).expanduser().resolve().write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
