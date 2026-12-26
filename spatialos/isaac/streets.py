"""Where cars drive and people walk: a mask of the cells of a scenario's grid that a station must keep clear of.

    uv run --with pillow python -m spatialos.isaac.streets --scenario nyc_s10k_high --out configs/nyc/nyc_s10k_streets.npz

`pad_ok` of the city file says that no building and no tree is over a cell; a carriageway is open ground too. With the
traffic of the core in the streets a station on one would be driven through. The file has one key, `street` (NX, NY):
a carriageway or a sidewalk of the export's ground covers more than 2 % of the 12 x 12 m in the middle of the cell.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from spatialos.config import grid_of, load_config
from spatialos.isaac.voxelize_usd import _transform, enu, mesh_triangles

PIXEL_M = 2.0
PAVED = ("/Ground/Asphalt", "/Ground/Sidewalk", "/Roads/")
PLATFORM_M = 12.0            # the largest landing platform
SHARE = 0.02


def paved_pixels(cfg) -> np.ndarray:
    """(nx, ny) bool, one per PIXEL_M: paved ground of the export."""
    from PIL import Image, ImageDraw
    from pxr import Usd, UsdGeom

    usd = cfg["city"]["usd"]
    size, origin = np.array(cfg["grid"]["world_size_m"][:2], float), np.array(usd["origin_m"], float)
    image = Image.new("1", tuple((size / PIXEL_M).astype(int).tolist()))
    draw = ImageDraw.Draw(image)
    stage = Usd.Stage.Open(str(usd["stage"]), Usd.Stage.LoadNone)
    unit, up = UsdGeom.GetStageMetersPerUnit(stage), UsdGeom.GetStageUpAxis(stage)
    side = float(usd["tile_size_m"])
    for tile in stage.GetPrimAtPath(usd["tiles"]).GetAllChildren():
        at = enu(np.array(UsdGeom.Xformable(tile).GetLocalTransformation().ExtractTranslation()), unit, up)[:2] - origin[:2]
        if ((at > size) | (at + (side, 0) < 0)).any() or at[1] - side > size[1] or at[1] < 0:
            continue
        tile.Load()
        for prim in Usd.PrimRange(tile):
            path = str(prim.GetPath())
            if prim.IsA(UsdGeom.Mesh) and any(p in path for p in PAVED):
                world = _transform(mesh_triangles(UsdGeom.Mesh(prim)), UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(0))
                for t in ((enu(world, unit, up)[..., :2] - origin[:2]) / PIXEL_M).tolist():
                    draw.polygon([tuple(p) for p in t], fill=1)
        tile.Unload()
    return np.asarray(image).T


def street_cells(paved: np.ndarray, cell_m: float) -> np.ndarray:
    k = int(round(cell_m / PIXEL_M))
    edge = int(round((cell_m - PLATFORM_M) / 2 / PIXEL_M))
    n, m = paved.shape[0] // k, paved.shape[1] // k
    middle = paved.reshape(n, k, m, k)[:, edge:k - edge, :, edge:k - edge]
    return middle.mean(axis=(1, 3)) > SHARE


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--scenario", required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    cfg = load_config(args.scenario)
    street = street_cells(paved_pixels(cfg), grid_of(cfg).sx)
    np.savez_compressed(args.out, street=street)
    print(f"{args.out}: {street.mean():.1%} of {street.size} cells")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
