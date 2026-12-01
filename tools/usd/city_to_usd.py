#!/usr/bin/env python3
"""Batch Valdrada tiles -> one payloading OpenUSD master stage.

    uv run --no-config --no-project --with usd-core --with numpy --with pillow \
        python tools/usd/city_to_usd.py --center-lat 40.80955 \
            --center-lon -73.95905 --radius-tiles 2 --no-furniture

Writes out/usd/city/<tx>_<tz>.usda per tile (via tile_to_usd.build, tile-local
metres) and out/usd/city/city.usda, whose /World/Tiles/T<tx>_<tz> prims carry the
tile origin translate and PAYLOAD the matching tile layer by relative asset path.
The tile layer's defaultPrim /Tile is the payload target and has no transform, so
the origin is applied exactly once. Tiles missing from the manifest are skipped
and reported. The shared jpg folder (default <out>/../textures, converted from
client/public/textures by usd_tex.py) is written once for the whole batch.

After writing, the master is reopened with LoadNone, every payload loaded with
Stage.Load(), and the composition, origins, world bbox and shared edges of
neighbouring tiles are checked; then every UsdUVTexture `inputs:file` is resolved
against the layer that authored it and must exist, and the UV-carrying meshes,
materials and texture bytes are counted. out/usd/scene.usda (the orchestrator's
root stage) is opened and checked the same way when it is present.

`--no-furniture` omits every tile's street-furniture point instancers (another
writer supplies real models). The report also prints the wall-tint saturation
before (the old srgb_to_linear(record) chain) and after (the client palette
chain, tile_to_usd.building_tint) over every building record, the roof membrane
breakdown, the rooftop prototype instance counts and the per-tile prim budget.
"""
import argparse
import json
import math
import os
import sys

from pxr import Gf, Usd, UsdGeom, Vt

import tile_to_usd as tt


def tile_key(tx, tz):
    return f"{tx}_{tz}"


def prim_name(key):
    """USD prim names cannot contain '-' (SdfPath), so a negative component gets an
    'n' prefix: key '2_-6' -> prim 'T2_n6'. The prim's customData keeps the tile key."""
    tx, tz = key.split("_")
    part = lambda v: v if not v.startswith("-") else "n" + v[1:]
    return f"T{part(tx)}_{part(tz)}"


def manifest_tiles(manifest_path):
    with open(manifest_path, "r", encoding="utf-8") as f:
        return json.load(f).get("tiles", {})


def write_master(city_path, stats, missing, center, radius, ctx, ctz, manifest_path):
    stage = Usd.Stage.CreateNew(city_path)
    stage.SetMetadata("metersPerUnit", 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    stage.SetMetadata("timeCodesPerSecond", 20.0)
    stage.SetMetadata("startTimeCode", 0.0)
    stage.SetMetadata("endTimeCode", 0.0)
    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())
    UsdGeom.Xform.Define(stage, "/World/Tiles")

    for st in stats:
        key = st["key"]
        ox, oz = st["origin"]
        prim = UsdGeom.Xform.Define(stage, f"/World/Tiles/{prim_name(key)}")
        # exactly one transform on the tile: the origin. The payloaded tile layer's
        # defaultPrim /Tile is identity, so no second origin translate can compose in.
        UsdGeom.Xformable(prim).AddTranslateOp().Set(Gf.Vec3d(ox, 0.0, oz))
        prim.GetPrim().GetPayloads().AddPayload(f"./{key}.usda")
        cp = prim.GetPrim()
        cp.SetCustomDataByKey("tile", key)
        cp.SetCustomDataByKey("originX", ox)
        cp.SetCustomDataByKey("originZ", oz)
        cp.SetCustomDataByKey("tileLayer", f"./{key}.usda")
        cp.SetCustomDataByKey("triangleCount", int(st["triangles"]))
        cp.SetCustomDataByKey("groundMode", st["ground_mode"])

    keys = [st["key"] for st in stats]
    stage.GetRootLayer().customLayerData = {
        "generator": "valdrada tools/usd/city_to_usd.py",
        "metersPerUnit": 1.0,
        "upAxis": "Y",
        "timeCodesPerSecond": 20.0,
        "startTimeCode": 0.0,
        "worldFrame": "metres, x east, y up, z south; simulation layer is world metres",
        "centerLat": center[0],
        "centerLon": center[1],
        "centerWorldX": center[2],
        "centerWorldZ": center[3],
        "centerTile": tile_key(ctx, ctz),
        "radiusTiles": int(radius),
        "tileSize": tt.TILE_SIZE,
        "tileCount": len(keys),
        "tiles": Vt.StringArray(keys),
        "missingTiles": Vt.StringArray(missing),
        "manifest": os.path.abspath(manifest_path),
        "tileLayerDefaultPrim": tt.TILE_ROOT,
        "tilePrimPattern": "/World/Tiles/T<tx>_<tz>, with a negative component written nN (USD identifiers forbid '-'): translate = tile origin, payload = relative tile layer",
    }
    stage.Save()
    return stage


def fmt_rng(r):
    return (f"x {r.GetMin()[0]:8.3f}..{r.GetMax()[0]:8.3f}  "
            f"z {r.GetMin()[2]:8.3f}..{r.GetMax()[2]:8.3f}  "
            f"y {r.GetMin()[1]:8.3f}..{r.GetMax()[1]:8.3f}")


def verify(city_path, stats):
    print("\n== verification ==")
    stage = Usd.Stage.Open(city_path, Usd.Stage.LoadNone)
    prims_unloaded_state = sum(1 for _ in stage.Traverse())
    print(f"opened with Usd.Stage.LoadNone: {prims_unloaded_state} prims traversed before load")
    root = stage.GetRootLayer()

    payloads_before = loaded_before = 0
    translate_ok = 0
    max_origin_err = 0.0
    rel_ok = 0
    default_ok = 0
    ops_ok = 0
    for st in stats:
        key = st["key"]
        path = f"/World/Tiles/{prim_name(key)}"
        prim = stage.GetPrimAtPath(path)
        spec = root.GetPrimAtPath(path)
        payloads = spec.payloadList.GetAddedOrExplicitItems()
        payloads_before += len(payloads)
        if payloads and not os.path.isabs(payloads[0].assetPath):
            rel_ok += 1
        if payloads and payloads[0].primPath.isEmpty:
            default_ok += 1
        if prim.IsLoaded():
            loaded_before += 1
        ops = prim.GetAttribute("xformOpOrder").Get()
        if ops is not None and list(ops) == ["xformOp:translate"]:
            ops_ok += 1
        m = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        t = m.ExtractTranslation()
        err = max(abs(t[0] - st["origin"][0]), abs(t[1]), abs(t[2] - st["origin"][1]))
        max_origin_err = max(max_origin_err, err)
        if err < 1e-5:
            translate_ok += 1
    print(f"tile payloads authored: {payloads_before}/{len(stats)}  "
          f"relative asset paths: {rel_ok}/{len(stats)}  "
          f"unqualified (layer defaultPrim) payload targets: {default_ok}/{len(stats)}")
    print(f"payloads loaded before Load(): {loaded_before}/{len(stats)}")

    stage.Load()
    loaded_after = sum(1 for st in stats
                       if stage.GetPrimAtPath(f"/World/Tiles/{prim_name(st['key'])}").IsLoaded())
    prims = sum(1 for _ in stage.Traverse())
    print(f"stage.Load(): payloads loaded {loaded_after}/{len(stats)}  "
          f"layers used {len(stage.GetUsedLayers())} (master + {len(stage.GetUsedLayers()) - 1} tiles)")
    print(f"prims traversed after load: {prims}")
    print(f"tile prims with exactly one translate (xformOp:translate): {ops_ok}/{len(stats)}")
    print(f"tile world positions equal header origin (max err {max_origin_err:.2e} m): "
          f"{translate_ok}/{len(stats)}")
    print(f"tile layer roots identity (no xformOpOrder in build): "
          f"{sum(1 for st in stats if st['root_identity'])}/{len(stats)}")
    origins = {(st["origin"][0], st["origin"][1]) for st in stats}
    print(f"distinct tile origins: {len(origins)}/{len(stats)}")

    bc = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
    world = bc.ComputeWorldBound(stage.GetPrimAtPath("/World")).ComputeAlignedRange()
    print(f"master /World bbox (m): {fmt_rng(world)}")

    return stage, bc


def resolve_texture(attr):
    """Absolute file for an authored asset input, anchored on the authoring layer."""
    val = attr.Get()
    if val is None:
        return None
    stack = attr.GetPropertyStack(Usd.TimeCode.Default())
    layer = stack[0].layer if stack else None
    if layer is None or not layer.realPath:
        return None
    return os.path.normpath(os.path.join(os.path.dirname(layer.realPath), val.path))


def verify_textures(stage, label):
    """Every UsdUVTexture file must resolve; also counts UV meshes and materials."""
    print(f"\n== textures / UVs ({label}) ==")
    tex_prims = uv_meshes = meshes = materials = 0
    files = {}
    bad = []
    for prim in stage.Traverse():
        if prim.GetTypeName() == "Shader":
            attr = prim.GetAttribute("inputs:file")
            if attr is None or not attr.HasAuthoredValue():
                continue
            tex_prims += 1
            full = resolve_texture(attr)
            if full is None or not os.path.isfile(full):
                bad.append((str(prim.GetPath()), attr.Get().path))
            else:
                files[full] = os.path.getsize(full)
        elif prim.GetTypeName() == "Material":
            materials += 1
        elif prim.IsA(UsdGeom.Mesh):
            meshes += 1
            if UsdGeom.PrimvarsAPI(prim).HasPrimvar("st"):
                uv_meshes += 1
    total = sum(files.values())
    print(f"UsdUVTexture shaders: {tex_prims}  distinct files: {len(files)}  "
          f"total {total} bytes ({total / 1048576.0:.1f} MB)")
    print(f"every texture file exists: {'yes' if not bad else 'NO'}")
    for path, asset in bad[:10]:
        print(f"  MISSING {path} -> {asset}")
    print(f"materials: {materials}  meshes: {meshes}  meshes with primvars:st: {uv_meshes}"
          f" ({100.0 * uv_meshes / max(meshes, 1):.1f} %)")
    uvs_no_st = []
    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Mesh) and not UsdGeom.PrimvarsAPI(prim).HasPrimvar("st"):
            uvs_no_st.append(str(prim.GetPath()))
    if uvs_no_st:
        head = ", ".join(uvs_no_st[:6])
        print(f"meshes without st (lane paint, and layers that carry no textures): "
              f"{len(uvs_no_st)}  e.g. {head}")
    return dict(tex=tex_prims, files=len(files), bytes=total, bad=len(bad),
                materials=materials, meshes=meshes, uv_meshes=uv_meshes,
                no_st=len(uvs_no_st))


def report(stats, missing, center, ctx, ctz, radius, city_path):
    print("\n== tiles ==")
    total_bytes = total_tris = total_prims = 0
    for st in stats:
        total_bytes += st["bytes"]
        total_tris += st["triangles"]
        total_prims += st["prims"]
        print(f"{st['key']:>7}  origin=({st['origin'][0]:7.1f},{st['origin'][1]:7.1f})  "
              f"buildings={st['buildings']:4d}  roads={st['roads']:3d}  "
              f"furn={st['furniture']:5d}  prims={st['prims']:5d}  "
              f"tris={st['triangles']:7d}  mats={st['materials']:4d}  "
              f"uv={st['uv_meshes']:4d}/{st['meshes']:4d}  bytes={st['bytes']:9d}  {st['ground_mode']}")
    master_bytes = os.path.getsize(city_path)
    print(f"total: {len(stats)} tiles, prims {total_prims}, triangles {total_tris}, "
          f"tile bytes {total_bytes}, city.usda {master_bytes} bytes, "
          f"all {total_bytes + master_bytes} bytes")
    print(f"centre ({center[0]:.5f}, {center[1]:.5f}) -> tile {ctx}_{ctz} "
          f"(world {center[2]:.1f}, {center[3]:.1f}), radius {radius} tiles")
    if missing:
        print(f"skipped (missing from manifest): {', '.join(missing)}")


PRIM_BUDGET = 4000


def report_colour(tile_paths):
    """Mean HSV saturation of the wall tint over every building record."""
    import numpy as np
    before, after, n = 0.0, 0.0, 0
    for path in tile_paths:
        _h, S = tt.parse_tile(path)
        for rec in np.frombuffer(S["bldg"].tobytes(), dtype=tt.BLDG_DTYPE):
            cv = float(rec["colorVar"]) / 255.0
            k = 0.90 + 0.20 * cv
            old = tuple(tt.srgb_to_linear(min(1.0, (c / 255.0) * k))
                        for c in (rec["r"], rec["g"], rec["b"]))
            before += tt.hsv_sat(old)
            after += tt.hsv_sat(tt.building_tint(rec))
            n += 1
    print("\n== wall colour (HSV saturation of the linear wall tint) ==")
    print(f"buildings: {n}")
    print(f"mean S before (srgb_to_linear(record) x (0.90+0.20 cvar), then "
          f"texture/mean amplification): {before / max(n, 1):.4f}")
    print(f"mean S after  (client fac8Palette x (0.92+0.16 cvar), pow 1.22 x 0.88): "
          f"{after / max(n, 1):.4f}")


def report_roofs(stats):
    print("\n== roofs ==")
    roofs, items = {}, {}
    cornices = 0
    for st in stats:
        for k, v in st.get("roof_counts", {}).items():
            roofs[k] = roofs.get(k, 0) + v
        for k, v in st.get("roof_item_counts", {}).items():
            items[k] = items.get(k, 0) + v
        cornices += st.get("cornices", 0)
    total = sum(roofs.values())
    for k in sorted(roofs, key=lambda x: -roofs[x]):
        print(f"roof {k:<14} {roofs[k]:5d}  ({100.0 * roofs[k] / max(total, 1):5.1f} %)")
    print(f"roofs total: {total}; buildings with a 3D cornice band: {cornices}")
    print(f"rooftop prototypes (one PointInstancer per class per tile): {len(items)}")
    for k in sorted(items):
        print(f"clutter {k:<10} {items[k]:6d} instances")
    print(f"clutter total: {sum(items.values())} instances")
    over = [st["key"] for st in stats if st["prims"] >= PRIM_BUDGET]
    print(f"tile prims: min {min(st['prims'] for st in stats)}, "
          f"max {max(st['prims'] for st in stats)} "
          f"(budget {PRIM_BUDGET}: {'all under' if not over else 'OVER ' + ', '.join(over)})")


def report_uv(stats):
    print("\n== wall UV witness (u = -(perimeter metres / bay width + phase) / atlas bays) ==")
    shown = 0
    for st in stats:
        s = st.get("uv_sample")
        if not s or shown >= 3:
            continue
        err = abs(s["span_u"] * s["bay_w"] - s["edge_m"])
        print(f"{st['key']:>7}  B{s['building']:04d} {s['family']:<10} "
              f"edge {s['edge_m']:.3f} m -> u {s['u0']:.4f}..{s['u1']:.4f} "
              f"(span {s['span_u']:.4f} bays x {s['bay_w']:.4f} m = "
              f"{s['span_u'] * s['bay_w']:.3f} m, err {err:.1e} m)  "
              f"{s['bays']} bays / {s['perimeter']:.2f} m perimeter, atlas {s['atlas_bays']} bays, "
              f"{s['v_spans']} zone spans, v_top {s['v_top']:.3f}, variant v{s['variant']}, "
              f"phase ({s['phase_u']},{s['phase_v']}), uv frame dot N {s['uv_frame']:+.3f}")
        shown += 1
    bad = [st["key"] for st in stats
           if st.get("uv_sample") and
           abs(st["uv_sample"]["span_u"] * st["uv_sample"]["bay_w"]
               - st["uv_sample"]["edge_m"]) > 1e-3]
    mirrored = [st["key"] for st in stats
                if st.get("uv_sample") and st["uv_sample"]["uv_frame"] < 0.99]
    print(f"u span equals the edge length on every sampled wall: "
          f"{'yes' if not bad else 'NO ' + ', '.join(bad)}")
    print(f"uv frame right-handed against the outward normal (dP/du x dP/dv . N = +1) "
          f"on every sampled wall: {'yes' if not mirrored else 'NO ' + ', '.join(mirrored)}")


def report_variants(stats):
    print("\n== facade variation ==")
    tot = {}
    for st in stats:
        for k, v in st.get("variant_counts", {}).items():
            tot[k] = tot.get(k, 0) + v
    fams = sorted({k.split("|")[0] for k in tot})
    for fam in fams:
        parts = [f"{k.split('|')[1]} {v}" for k, v in sorted(tot.items()) if k.startswith(fam + "|")]
        print(f"{fam:<10} " + ", ".join(parts))
    print(f"buildings without a wall/storefront mesh to carry attributes: "
          f"{sum(st.get('no_attr', 0) for st in stats)}")


def report_texture_set(man):
    print("\n== generated texture set ==")
    fac = man.get("facades", {})
    roles = {}
    for rec in fac.values():
        k = (rec["file"].split("_")[0], rec.get("role"))
        n, b = roles.get(k, (0, 0))
        roles[k] = (n + 1, b + rec.get("bytes", 0))
    for (pre, role), (n, b) in sorted(roles.items()):
        print(f"{pre:<4} {role:<10} {n:4d} files  {b / 1048576.0:7.1f} MB")
    src = man.get("textures", {})
    sb = sum(r.get("bytes", 0) for r in src.values())
    fb = sum(r.get("bytes", 0) for r in fac.values())
    print(f"source/ground maps: {len(src)} files {sb / 1048576.0:.1f} MB; generated facade maps: "
          f"{len(fac)} files {fb / 1048576.0:.1f} MB; total {len(src) + len(fac)} files "
          f"{(sb + fb) / 1048576.0:.1f} MB")


def report_ground(stats):
    print("\n== ground sections ==")
    dec = {}
    for st in stats:
        for name, tris in st["ground_triangles"].items():
            n, t = dec.get(name, (0, 0))
            dec[name] = (n + 1, t + tris)
    terrain_tiles = sum(1 for st in stats if st["terrain_triangles"] > 2)
    terrain_tris = sum(st["terrain_triangles"] for st in stats)
    print(f"decoded: terrain  height grid, meshed on {terrain_tiles}/{len(stats)} tiles, "
          f"{terrain_tris} tris")
    for name, *_ in tt.GROUND_SECTIONS:
        if name in dec:
            n, t = dec[name]
            print(f"decoded: {name:<9} 9-float triangle soup, {n}/{len(stats)} tiles, {t} tris")
        else:
            print(f"decoded: {name:<9} none")
    skips = {}
    for st in stats:
        for s in st["skipped_sections"]:
            name, reason = s.split(": ", 1)
            tris = 0
            if reason.startswith("empty"):
                kind = "empty section"
            elif reason.startswith("section absent"):
                kind = "section absent"
            elif "plain soup" in reason:
                kind = "plain triangle soup, outside the requested six"
                try:
                    tris = int(reason.split()[0])
                except ValueError:
                    tris = 0
            else:
                kind = reason
            e = skips.setdefault(name, {}).setdefault(kind, [0, 0])
            e[0] += 1
            e[1] += tris
    for name in sorted(skips):
        parts = []
        for kind, (n, t) in sorted(skips[name].items()):
            extra = f", {t} tris" if t else ""
            parts.append(f"{kind} ({n} tiles{extra})")
        print(f"skipped: {name:<9} {'; '.join(parts)}")


def report_neighbours(stats, bc, stage):
    print("\n== neighbour shared edges (terrain mesh, world metres) ==")
    by = {(int(st["key"].split("_")[0]), int(st["key"].split("_")[1])): st for st in stats}
    max_dx = max_dz = 0.0
    pairs = 0

    def terrain_rng(tx, tz):
        p = stage.GetPrimAtPath(f"/World/Tiles/{prim_name(f'{tx}_{tz}')}/Ground/Terrain")
        return bc.ComputeWorldBound(p).ComputeAlignedRange()

    for (tx, tz) in sorted(by):
        ra = terrain_rng(tx, tz)
        if (tx + 1, tz) in by:
            rb = terrain_rng(tx + 1, tz)
            d = abs(ra.GetMax()[0] - rb.GetMin()[0])
            max_dx = max(max_dx, d)
            pairs += 1
            print(f"E {tx}_{tz} | {tx + 1}_{tz}  "
                  f"x {ra.GetMin()[0]:.3f}..{ra.GetMax()[0]:.3f} | "
                  f"x {rb.GetMin()[0]:.3f}..{rb.GetMax()[0]:.3f}  "
                  f"shared x={ra.GetMax()[0]:.3f} delta={d:.3f} m")
        if (tx, tz + 1) in by:
            rb = terrain_rng(tx, tz + 1)
            d = abs(ra.GetMax()[2] - rb.GetMin()[2])
            max_dz = max(max_dz, d)
            pairs += 1
            print(f"S {tx}_{tz} | {tx}_{tz + 1}  "
                  f"z {ra.GetMin()[2]:.3f}..{ra.GetMax()[2]:.3f} | "
                  f"z {rb.GetMin()[2]:.3f}..{rb.GetMax()[2]:.3f}  "
                  f"shared z={ra.GetMax()[2]:.3f} delta={d:.3f} m")
    print(f"{pairs} adjacent pairs; max shared-edge delta: x {max_dx:.3f} m, z {max_dz:.3f} m "
          f"(under 1 m: {'yes' if max(max_dx, max_dz) < 1.0 else 'NO'})")

    # Raw geometry bounds include the intentional ground-soup overhang past the tile
    # frame (roads/lawns laid by a neighbour tile), so they overlap by a few metres.
    print("raw composed bbox per tile (ground soups may overhang the 512 m frame):")
    for st in stats:
        p = stage.GetPrimAtPath(f"/World/Tiles/{prim_name(st['key'])}")
        r = bc.ComputeWorldBound(p).ComputeAlignedRange()
        print(f"  {st['key']:>7}  {fmt_rng(r)}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--center-lat", type=float, default=40.80955)
    ap.add_argument("--center-lon", type=float, default=-73.95905)
    ap.add_argument("--radius-tiles", type=int, default=2,
                    help="ring radius around the centre tile (2 -> 5x5)")
    ap.add_argument("--out", default="out/usd/city", help="output directory")
    ap.add_argument("--textures", default=None,
                    help="shared texture folder (default <out>/../textures)")
    ap.add_argument("--texture-src", default=tt.usd_tex.SOURCE_DIR,
                    help="client texture folder the jpgs are converted from")
    ap.add_argument("--tiles", default="client/public/tiles", help="tile directory")
    ap.add_argument("--manifest", default=None,
                    help="manifest.json (default: <tiles>/manifest.json)")
    ap.add_argument("--no-furniture", action="store_true",
                    help="omit the street-furniture point instancers and prototypes")
    a = ap.parse_args(argv)

    manifest_path = a.manifest or os.path.join(a.tiles, "manifest.json")
    tiles = manifest_tiles(manifest_path)

    cx = (a.center_lon - tt.LON0) * tt.M_PER_DEG_LON
    cz = -(a.center_lat - tt.LAT0) * tt.M_PER_DEG_LAT
    ctx = int(math.floor(cx / tt.TILE_SIZE))
    ctz = int(math.floor(cz / tt.TILE_SIZE))
    center = (a.center_lat, a.center_lon, cx, cz)

    os.makedirs(a.out, exist_ok=True)
    tex_dir = a.textures or os.path.join(os.path.dirname(os.path.abspath(a.out)), "textures")
    tt.usd_tex.configure(tex_dir, a.texture_src)
    stats, missing, sat_paths = [], [], []
    for tx in range(ctx - a.radius_tiles, ctx + a.radius_tiles + 1):
        for tz in range(ctz - a.radius_tiles, ctz + a.radius_tiles + 1):
            key = tile_key(tx, tz)
            info = tiles.get(key)
            if info is None:
                missing.append(key)
                print(f"skip {key}: not in manifest")
                continue
            tile_path = os.path.join(a.tiles, info.get("f", f"t_{key}.bin"))
            if not os.path.isfile(tile_path):
                missing.append(key)
                print(f"skip {key}: manifest entry but no file {tile_path}")
                continue
            print(f"build {key} <- {tile_path}")
            stats.append(tt.build(tile_path, a.out, key, tex_dir=tex_dir,
                                  tex_src=a.texture_src, furniture=not a.no_furniture))
            sat_paths.append(tile_path)

    if not stats:
        raise SystemExit("no tiles written")

    city_path = os.path.join(a.out, "city.usda")
    write_master(city_path, stats, missing, center, a.radius_tiles, ctx, ctz, manifest_path)

    report(stats, missing, center, ctx, ctz, a.radius_tiles, city_path)
    report_colour(sat_paths)
    report_roofs(stats)
    report_uv(stats)
    report_variants(stats)
    report_ground(stats)
    stage, bc = verify(city_path, stats)
    report_neighbours(stats, bc, stage)
    tex = verify_textures(stage, "city.usda, payloads loaded")
    scene_path = os.path.join(os.path.dirname(os.path.abspath(a.out)), "scene.usda")
    if os.path.isfile(scene_path):
        scene = Usd.Stage.Open(scene_path)
        print(f"scene stage opens: {scene_path} ({sum(1 for _ in scene.Traverse())} prims)")
        stex = verify_textures(scene, "scene.usda")
        if stex["bad"] or tex["bad"]:
            raise SystemExit("texture assets do not resolve")
    usd_tex = tt.usd_tex
    man = usd_tex._STATE["manifest"] or {}
    print(f"\ntextures: {len(man.get('textures', {}))} source/ground maps + "
          f"{len(man.get('facades', {}))} generated facade maps in {tex_dir}, "
          f"{man.get('totalBytes', 0)} bytes")
    report_texture_set(man)
    print(f"\nmaster stage: {city_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
