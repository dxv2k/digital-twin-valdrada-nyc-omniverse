"""Isaac Sim: renders the pictures of a plan (nyc.py) in our NYC city. One raw file per picture: RGB bytes, then the
depth along the view axis as uint16 counts of `depth_unit` metres.

    tools/isaac.sh -m tools.demo_video.kit_frames out/nyc-demo/plan.npz out/nyc-demo/pictures [--every 30] [--kind full half]

Pictures that exist are skipped, so a stopped job goes on where it was. `--every N` renders every Nth picture only.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np
import yaml

from spatialos.config import load_config


def save(path: Path, rgb: np.ndarray, depth: np.ndarray, unit: float) -> None:
    d = np.where(np.isfinite(depth), depth / unit, 65535.0)
    part = path.with_suffix(".part")
    with open(part, "wb") as f:
        f.write(rgb.tobytes())
        f.write(np.clip(np.rint(d), 0, 65535).astype(np.uint16).tobytes())
    part.rename(path)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("plan", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--scenario", default="nyc_small_high")
    p.add_argument("--kind", nargs="+", default=["full", "half"], choices=["full", "half"])
    p.add_argument("--every", type=int, default=1)
    p.add_argument("--look", type=Path, default=Path(__file__).with_name("dusk.yaml"), help="yaml laid over the config")
    p.add_argument("--at", type=int, nargs="+", help="only these picture numbers")
    args = p.parse_args()

    from spatialos.isaac.bridge import KitCity, log

    plan = dict(np.load(args.plan))
    cfg = load_config(args.scenario, yaml.safe_load(args.look.read_text()))
    city = KitCity(cfg)
    city.open()
    backdrop(city)
    for kind in args.kind:
        render_kind(city, plan, kind, args.out / kind, args.every, args.at, log)
    city.close()
    return 0


def backdrop(city) -> None:
    """A dark plane under the water level: the export has no data for New Jersey and the open sea, and the sky would
    show through from below the horizon."""
    from pxr import Gf, UsdGeom, UsdShade, Sdf

    stage, f, r = city.stage, city.frame, 60_000.0
    mesh = UsdGeom.Mesh.Define(stage, "/Spatialos/Backdrop")
    mesh.GetPointsAttr().Set([Gf.Vec3f(*f.point(p).tolist()) for p in ((-r, -r, -16.0), (r, -r, -16.0), (r, r, -16.0), (-r, r, -16.0))])
    mesh.GetFaceVertexCountsAttr().Set([4])
    mesh.GetFaceVertexIndicesAttr().Set([0, 1, 2, 3])
    mat = UsdShade.Material.Define(stage, "/Spatialos/BackdropLook")
    shader = UsdShade.Shader.Define(stage, "/Spatialos/BackdropLook/S")
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.03, 0.04, 0.07))
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.9)
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)


def render_kind(city, plan: dict, kind: str, folder: Path, every: int, at, log) -> None:
    from spatialos.isaac.bridge import DRONES, Instancer, drone_mesh

    folder.mkdir(parents=True, exist_ok=True)
    drones = Instancer(city, DRONES, plan["palette"], drone_mesh(), emissive=float(city.cfg["isaac"]["drone_emissive"]))
    city.resize(*plan[f"{kind}_size"].tolist())
    ids, off, rows = plan[f"{kind}_id"], plan[f"{kind}_off"], plan[f"{kind}_drones"]
    chosen = range(0, len(ids), every) if at is None else [k for k in range(len(ids)) if ids[k] in at]
    todo = [k for k in chosen if not (folder / f"{ids[k]:05d}.raw").exists()]
    begin = time.perf_counter()
    eye = np.full(3, np.inf)
    for done, k in enumerate(todo):
        d = rows[off[k]:off[k + 1]]
        city.set_camera(plan[f"{kind}_eye"][k], plan[f"{kind}_target"][k], float(plan["fov"]))
        cut = not np.linalg.norm(plan[f"{kind}_eye"][k] - eye) < 50.0
        eye = plan[f"{kind}_eye"][k]
        drones.set(d[:, :3], d[:, 3], d[:, 5].astype(np.int32), d[:, 4])
        if cut:                     # a new view: let its textures arrive and the lighting settle
            for _ in range(4):
                city.capture(8)
        rgb, depth = city.capture()
        save(folder / f"{ids[k]:05d}.raw", rgb, depth, float(plan["depth_unit"]))
        if done % 100 == 0:
            log(f"{kind} {done}/{len(todo)}  {time.perf_counter() - begin:.0f} s")


if __name__ == "__main__":
    raise SystemExit(main())
