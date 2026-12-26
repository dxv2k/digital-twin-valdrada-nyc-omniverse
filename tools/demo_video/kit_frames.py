"""Isaac Sim: renders the city for the camera of every picture of a plan (film.py). Two files per picture: `<name>.jpg`
and `<name>.z`, the depth along the view axis (pictures.py). Drones, claims and text are drawn over it later.

    tools/isaac.sh -m tools.demo_video.kit_frames out/film/plan.npz out/film/pictures [--every 30]

Pictures that exist are skipped, so a stopped job goes on where it was. `--every N` renders every Nth picture only.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np
import yaml

from spatialos.config import load_config
from tools.demo_video.pictures import depth_path, save_picture

CUT = 0.25               # a camera that moves further than this part of its distance to the target makes a cut


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("plan", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--scenario", default="nyc_s10k_high")
    p.add_argument("--every", type=int, default=1)
    p.add_argument("--look", type=Path, default=Path(__file__).with_name("day.yaml"), help="yaml laid over the config")
    p.add_argument("--at", type=int, nargs="+", help="only these picture numbers")
    args = p.parse_args()

    from spatialos.isaac.bridge import KitCity, log

    plan = dict(np.load(args.plan))
    cfg = load_config(args.scenario, yaml.safe_load(args.look.read_text()))
    city = KitCity(cfg)
    city.open()
    backdrop(city)
    render(city, plan, args.out, args.every, args.at, log)
    city.close()
    return 0


def backdrop(city) -> None:
    """A plane just under the streets: it is the water. The export draws the river beds in the colour of the ground, and
    has no data at all for New Jersey and the open sea."""
    from pxr import Gf, UsdGeom, UsdShade, Sdf

    stage, f, r = city.stage, city.frame, 60_000.0
    z = float(city.cfg["city"]["usd"]["water_below_m"])
    mesh = UsdGeom.Mesh.Define(stage, "/Spatialos/Backdrop")
    mesh.GetPointsAttr().Set([Gf.Vec3f(*f.point(p).tolist()) for p in ((-r, -r, z), (r, -r, z), (r, r, z), (-r, r, z))])
    mesh.GetFaceVertexCountsAttr().Set([4])
    mesh.GetFaceVertexIndicesAttr().Set([0, 1, 2, 3])
    mat = UsdShade.Material.Define(stage, "/Spatialos/BackdropLook")
    shader = UsdShade.Shader.Define(stage, "/Spatialos/BackdropLook/S")
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*city.cfg["isaac"]["look"]["backdrop"]))
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.55)
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)


def render(city, plan: dict, folder: Path, every: int, at, log) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    city.resize(*plan["size"].tolist())
    eyes, targets, fov, names = plan["eye"], plan["target"], plan["fov"], plan["name"].tolist()
    chosen = range(0, len(eyes), every) if at is None else at
    todo = [k for k in chosen if not depth_path(folder, names[k]).exists()]
    begin = time.perf_counter()
    last = np.full(3, np.inf)
    for done, k in enumerate(todo):
        city.set_camera(eyes[k], targets[k], float(fov[k]))
        if not np.linalg.norm(eyes[k] - last) < CUT * np.linalg.norm(eyes[k] - targets[k]):      # a new view: let its textures arrive and the lighting settle
            for _ in range(4):
                city.capture(8)
        last = eyes[k]
        save_picture(folder, names[k], *city.capture())
        if done % 100 == 0:
            log(f"{done}/{len(todo)}  {time.perf_counter() - begin:.0f} s")


if __name__ == "__main__":
    raise SystemExit(main())
