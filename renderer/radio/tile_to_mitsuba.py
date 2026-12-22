#!/usr/bin/env python3
"""One Valdrada tile (.bin) -> Sionna RT scene: Mitsuba XML + one binary PLY per (category, ITU material).

    uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python renderer/radio/tile_to_mitsuba.py --lat 40.80955 --lon -73.95905 --out /tmp/uwb/viz/nyc_tile

The geometry is the USD exporter's (export/tile_to_usd.py, run on an in-memory stage without its textured materials):
building walls, storefronts, roofs, parapets and cornices, the terrain grid and the ground triangle soups. Furniture,
rooftop plant, lane paint, tactile pads, rail-cut track (rails, ballast, sleeper bed) and the road ribbons (the asphalt
soup already covers them) are left out; every non-empty tile section that is not meshed is printed.
The tile is read as compiled, without the core's ground passes (sim_tile.lay_tile).

Frame: the API world frame (x east, y north, z up, metres), re-centred horizontally on the tile centre; z is the world
height. API position = scene position + the printed offset. The tile is the one holding --lat/--lon, else the manifest
tile whose centre is nearest; --radius is the half-width of the square window kept around the tile centre (buildings by
footprint centroid, ground by triangle centroid).

Materials: brick facades -> itu_brick, curtain walls and storefronts -> itu_glass, copper roofs -> itu_metal, grass ->
itu_medium_dry_ground, brick paving -> itu_brick, everything else (rail-cut walls and shore aprons included) ->
itu_concrete.
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "export"))

import tile_to_usd as tt  # noqa: E402
from pxr import Usd, UsdGeom  # noqa: E402

HALF = tt.TILE_SIZE / 2.0
GROUND_MATERIALS = {
    "asphalt": "itu_concrete",
    "gutter": "itu_concrete",
    "busred": "itu_concrete",
    "sidewalk": "itu_concrete",
    "curb": "itu_concrete",
    "path": "itu_concrete",
    "apron": "itu_concrete",   # the shore's paved apron
    "rwall": "itu_concrete",   # rail-cut walls
    "brick": "itu_brick",
    "grass": "itu_medium_dry_ground",
    "grassU": "itu_medium_dry_ground",
}


class GeometryBuilder(tt.Builder):
    """The exporter's building mesher without materials (no textures are generated) and without rooftop plant."""

    def wall_material(self, *args, **kwargs):
        return None

    def store_material(self, *args, **kwargs):
        return None

    def roof_material(self, key):
        return None

    def _roof_clutter(self, *args):
        pass


def pick_tile(tiles_dir, lat, lon):
    """(key, path) of the manifest tile holding lat/lon, else of the one with the nearest centre."""
    with open(tiles_dir / "manifest.json", encoding="utf-8") as f:
        tiles = json.load(f)["tiles"]
    x = (lon - tt.LON0) * tt.M_PER_DEG_LON
    z = -(lat - tt.LAT0) * tt.M_PER_DEG_LAT
    key = f"{math.floor(x / tt.TILE_SIZE)}_{math.floor(z / tt.TILE_SIZE)}"
    if key not in tiles:
        def distance(k):
            tx, tz = (int(v) for v in k.split("_"))
            return math.hypot(tx * tt.TILE_SIZE + HALF - x, tz * tt.TILE_SIZE + HALF - z)

        key = min(tiles, key=distance)
    return key, tiles_dir / tiles[key]["f"], (x, z)


def build_stage(header, sections, key, radius):
    """In-memory USD stage (tile-local: x east, y up, z south) of the buildings inside the window and the ground."""
    stage = Usd.Stage.CreateInMemory()
    builder = GeometryBuilder(stage, key=key)
    xz = sections["bldgXZ"]
    holes = {}
    if "bholes" in sections:
        for h in np.frombuffer(sections["bholes"].tobytes(), dtype=tt.HOLE_DTYPE):
            start = int(h["start"])
            holes.setdefault(int(h["b"]), []).append(xz[2 * start:2 * (start + int(h["len"]))].reshape(-1, 2))
    for i, rec in enumerate(np.frombuffer(sections["bldg"].tobytes(), dtype=tt.BLDG_DTYPE)):
        start, length = int(rec["start"]), int(rec["len"])
        if length < 3:
            continue
        outer = xz[2 * start:2 * (start + length)].reshape(-1, 2)
        if np.abs(outer.mean(axis=0) - HALF).max() > radius:
            continue
        builder.building(i, rec, outer, holes.get(i, []), None)
    builder.flush_roofs()

    tt.add_terrain_mesh(stage, "/Tile/Ground/terrain", sections["terrain"], int(header.get("res") or 0), None)
    for name in GROUND_MATERIALS:
        arr = sections.get(name)
        if arr is not None and arr.size:
            tt.add_soup_mesh(stage, f"/Tile/Ground/{name}", arr, None)
    return stage


def classify(prim):
    """(category, ITU material) of an exporter mesh prim."""
    name = prim.GetName()
    if prim.GetPath().GetParentPath().name == "Ground":
        return "ground", GROUND_MATERIALS.get(name, "itu_concrete")
    if name.startswith("Roof_"):
        return "buildings", "itu_metal" if name == "Roof_copper" else "itu_concrete"
    if name.endswith("_Store"):
        return "buildings", "itu_glass"
    family = prim.GetAttribute("wallFamily").Get()
    if family == "glass":
        return "buildings", "itu_glass"
    return "buildings", "itu_brick" if family.endswith("brick") else "itu_concrete"


def scene_meshes(stage, radius):
    """{(category, material): (vertices float32 Nx3 in the re-centred API frame, triangles int32 Mx3)}."""
    groups = {}
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        local = np.asarray(mesh.GetPointsAttr().Get(), dtype=np.float32)
        counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
        indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get(), dtype=np.int32)
        starts = np.cumsum(counts) - counts
        tris = np.concatenate([
            indices[(starts[counts == n][:, None] + (0, k, k + 1))]
            for n in np.unique(counts) for k in range(1, n - 1)])
        key = classify(prim)
        if prim.GetName() == "rwall":   # compiled two-sided: coincident faces would double every reflection
            tris = tris[np.sort(np.unique(np.sort(tris, axis=1), axis=0, return_index=True)[1])]
        if key[0] == "ground":   # buildings were already selected whole, by footprint
            centroid = local[tris].mean(axis=1)[:, (0, 2)]
            tris = tris[(np.abs(centroid - HALF) <= radius).all(axis=1)]
            if not len(tris):
                continue
            used, inverse = np.unique(tris, return_inverse=True)
            local, tris = local[used], inverse.reshape(-1, 3).astype(np.int32)
        # tile-local (east, up, south) -> (east, north, up) about the tile centre; a rotation, so winding holds
        points = np.column_stack((local[:, 0] - HALF, HALF - local[:, 2], local[:, 1])).astype(np.float32)
        groups.setdefault(key, []).append((points, tris))

    merged = {}
    for key, parts in sorted(groups.items()):
        offsets = np.cumsum([0] + [len(p) for p, _ in parts[:-1]])
        merged[key] = (np.concatenate([p for p, _ in parts]),
                       np.concatenate([t + int(o) for (_, t), o in zip(parts, offsets)]).astype(np.int32))
    return merged


def write_ply(path, points, tris):
    header = ("ply\nformat binary_little_endian 1.0\n"
              f"element vertex {len(points)}\nproperty float x\nproperty float y\nproperty float z\n"
              f"element face {len(tris)}\nproperty list uchar int vertex_indices\nend_header\n")
    faces = np.empty(len(tris), dtype=[("n", "u1"), ("v", "<i4", 3)])
    faces["n"] = 3
    faces["v"] = tris
    with open(path, "wb") as f:
        f.write(header.encode("ascii"))
        points.astype("<f4", copy=False).tofile(f)
        faces.tofile(f)


def write_scene(out, meshes):
    (out / "meshes").mkdir(parents=True, exist_ok=True)
    lines = ['<scene version="2.1.0">', ""]
    for material in sorted({m for _, m in meshes}):
        lines += [f'\t<bsdf type="itu-radio-material" id="mat-{material}">',
                  f'\t\t<string name="type" value="{material.removeprefix("itu_")}"/>',
                  '\t\t<float name="thickness" value="0.1"/>',
                  "\t</bsdf>"]
    lines.append("")
    for (category, material), (points, tris) in meshes.items():
        name = f"{category}-{material}"
        write_ply(out / "meshes" / f"{name}.ply", points, tris)
        lines += [f'\t<shape type="ply" id="mesh-{name}">',
                  f'\t\t<string name="filename" value="meshes/{name}.ply"/>',
                  '\t\t<boolean name="face_normals" value="true"/>',
                  f'\t\t<ref id="mat-{material}" name="bsdf"/>',
                  "\t</shape>"]
    lines.append("</scene>")
    (out / "scene.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--lat", type=float, default=40.80955)
    ap.add_argument("--lon", type=float, default=-73.95905)
    ap.add_argument("--out", type=Path, required=True, help="output directory (scene.xml + meshes/)")
    ap.add_argument("--radius", type=float, default=250.0, help="half-width of the window about the tile centre, m")
    ap.add_argument("--tiles", type=Path, default=REPO / "data" / "tiles", help="tile directory")
    a = ap.parse_args(argv)

    t0 = time.perf_counter()
    key, path, (x, z) = pick_tile(a.tiles, a.lat, a.lon)
    header, sections = tt.parse_tile(path)
    ox, oz = (float(v) for v in header["origin"])
    meshes = scene_meshes(build_stage(header, sections, key, a.radius), a.radius)
    if not meshes:
        sys.exit(f"tile {key}: no geometry within --radius {a.radius:g} m of the tile centre; nothing written")
    write_scene(a.out, meshes)
    skipped = [n for n, arr in sections.items()
               if arr.size and n not in GROUND_MATERIALS and n not in tt.STRUCTURAL_SECTIONS]

    offset = (ox + HALF, -(oz + HALF), 0.0)
    print(f"tile {key} <- {path}")
    print(f"offset (API = scene + offset): {offset}")
    print(f"sections not meshed: {', '.join(skipped) or 'none'}")
    print(f"requested lat/lon in the scene frame: ({x - offset[0]:.1f}, {-z - offset[1]:.1f})")
    for (category, material), (points, tris) in meshes.items():
        print(f"  {category}-{material}: {len(tris)} triangles, {len(points)} vertices")
    everything = np.concatenate([p for p, _ in meshes.values()])
    print(f"total: {len(meshes)} meshes, {sum(len(t) for _, t in meshes.values())} triangles")
    print(f"bbox min {everything.min(axis=0).round(2).tolist()} max {everything.max(axis=0).round(2).tolist()}")
    print(f"wrote {a.out / 'scene.xml'} in {time.perf_counter() - t0:.2f} s")


if __name__ == "__main__":
    main()
