"""USD city -> static_occupancy.npz (spec M5, voxelize_usd.py), on small stages written here. CPU only."""
import json

import numpy as np
import pytest

pytest.importorskip("pxr")

from pxr import Gf, Usd, UsdGeom  # noqa: E402

from spatialos.config import grid_of, load_config, rng_stream  # noqa: E402
from spatialos.grid import load_static_occupancy  # noqa: E402
from spatialos.isaac.voxelize_usd import column_tops, main, voxelize  # noqa: E402
from spatialos.world.city import place_pads  # noqa: E402

TILE = 200.0


def _box(stage, path, lo, hi, to_stage):
    """An open-bottomed box between two ENU corners as quads."""
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    pts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.GetPointsAttr().Set([Gf.Vec3f(*map(float, to_stage(p))) for p in pts])
    mesh.GetFaceVertexCountsAttr().Set([4] * 5)
    mesh.GetFaceVertexIndicesAttr().Set([4, 5, 6, 7, 0, 1, 5, 4, 1, 2, 6, 5, 2, 3, 7, 6, 3, 0, 4, 7])


def _city(tmp_path, up="Y", mpu=1.0):
    """One 200 m tile whose south-west corner is at ENU (1000, 2000): two buildings, a tank on a roof, a river, a tree."""
    stage = Usd.Stage.CreateNew(str(tmp_path / "city.usda"))
    UsdGeom.SetStageUpAxis(stage, up)
    UsdGeom.SetStageMetersPerUnit(stage, mpu)
    vec = (lambda p: (p[0] / mpu, p[2] / mpu, -p[1] / mpu)) if up == "Y" else (lambda p: tuple(v / mpu for v in p))
    UsdGeom.Xform.Define(stage, "/World/Tiles")
    tile = UsdGeom.Xform.Define(stage, "/World/Tiles/T0")
    # the tile's origin is its corner with the lowest stage coordinates, as in the export
    corner = (1000.0, 2000.0 + (TILE if up == "Y" else 0.0), 0.0)
    tile.AddTranslateOp().Set(Gf.Vec3d(*vec(corner)))
    local = lambda p: vec((p[0] + 1000.0 - corner[0], p[1] + 2000.0 - corner[1], p[2]))
    _box(stage, "/World/Tiles/T0/Buildings/B0", (45, 25, 3), (75, 55, 38), local)       # cells 2..3 x 1..2, 35 m high
    _box(stage, "/World/Tiles/T0/Buildings/B1", (120, 100, 3), (140, 120, 400), local)  # exactly cell (6, 5), higher than the grid
    ground = UsdGeom.Mesh.Define(stage, "/World/Tiles/T0/Ground/Terrain")
    pts = [(0, 0, 3), (160, 0, 3), (160, 200, 3), (0, 200, 3), (170, 0, -6), (170, 200, -6), (200, 0, -6), (200, 200, -6)]
    ground.GetPointsAttr().Set([Gf.Vec3f(*map(float, local(p))) for p in pts])
    ground.GetFaceVertexCountsAttr().Set([4, 4, 4])
    ground.GetFaceVertexIndicesAttr().Set([0, 1, 2, 3, 1, 4, 5, 2, 4, 6, 7, 5])
    tank = UsdGeom.PointInstancer.Define(stage, "/World/Tiles/T0/RoofClutter/Tank")
    _box(stage, "/World/Tiles/T0/Prototypes/P", (-2, -2, 0), (2, 2, 9), vec)
    tank.GetPrototypesRel().SetTargets(["/World/Tiles/T0/Prototypes/P"])
    tank.GetProtoIndicesAttr().Set([0])
    tank.GetPositionsAttr().Set([Gf.Vec3f(*map(float, local((50, 30, 38))))])
    trees = UsdGeom.PointInstancer.Define(stage, "/World/Tiles/T0/Trees/Q")
    trees.GetPrototypesRel().SetTargets(["/World/Tiles/T0/Prototypes/P"])
    trees.GetProtoIndicesAttr().Set([0, 0])
    trees.GetPositionsAttr().Set([Gf.Vec3f(*map(float, local(p))) for p in ((12, 14, 3), (100, 100, 3))])
    stage.GetRootLayer().Save()
    return load_config(None, {
        "grid": {"world_size_m": [200.0, 200.0, 120.0]},
        "scenario": {"n_pads": 1},
        "city": {"static_occupancy": str(tmp_path / "occ.npz"),
                 "usd": {"stage": str(tmp_path / "city.usda"), "origin_m": [1000.0, 2000.0, 3.0], "tile_size_m": TILE}}})


@pytest.mark.parametrize("up, mpu", [("Y", 1.0), ("Z", 0.01)])
def test_buildings_fill_their_columns_whatever_the_stage_units_and_up_axis(tmp_path, up, mpu):
    cfg = _city(tmp_path, up, mpu)
    occ = voxelize(cfg, jobs=1, log=lambda *a: None)["occ"]
    layers = occ.sum(axis=2)
    want = np.zeros((10, 10), int)
    want[2:4, 1:3] = 4                      # 35 m above the ground: four 10 m layers
    want[2, 1] = 5                          # the tank on that roof reaches 44 m
    want[6, 5] = 12                         # cut off at the top of the grid; touching cells stay free
    assert (layers == want).all()
    assert (occ == (np.arange(12) < layers[:, :, None])).all()


def test_pads_stand_on_open_land_only(tmp_path):
    cfg = _city(tmp_path)
    assert main_ok(cfg, tmp_path)
    data = np.load(tmp_path / "occ.npz")
    ok = data["pad_ok"]
    assert not ok[2:4, 1:3].any() and not ok[6, 5]           # under a building
    assert not ok[8:].any() and ok[7, 0]                     # the river bank at x = 160 m
    assert not ok[0, 0]                                      # a tree 4.5 m from the centre
    assert ok[4, 4] and ok[5, 5]                             # the other tree is 14 m from each centre around it
    grid = grid_of(cfg)
    static = load_static_occupancy(tmp_path / "occ.npz", grid)[0]
    for seed in range(20):
        x, y, z = place_pads(cfg, grid, static, rng_stream(seed, "pads"))[0]
        assert z == 0.0 and ok[grid.voxel_of(x, y, 0.0)[:2]]


def main_ok(cfg, tmp_path) -> bool:
    """Through the command line, with the test's city as the scenario file."""
    path = tmp_path / "scenario.yaml"
    path.write_text(json.dumps(cfg.to_dict()))
    return main(["--scenario", str(path), "--jobs", "1"]) == 0


def test_column_tops_of_a_sloping_roof_is_the_highest_point_inside_each_cell():
    # z = x / 2 over the square (5, 5) to (35, 35), cells of 20 m: the highest point of a cell is at its east side
    a, b, c, d = (5, 5, 2.5), (35, 5, 17.5), (35, 35, 17.5), (5, 35, 2.5)
    top = column_tops(np.array([[a, b, c], [a, c, d]], float), (3, 2), (20.0, 20.0))
    assert top[0] == pytest.approx([10.0, 10.0], abs=1e-2)
    assert top[1] == pytest.approx([17.5, 17.5], abs=1e-6)
    assert np.isneginf(top[2]).all()


def test_column_tops_equals_dense_sampling_of_random_triangles():
    rng = np.random.default_rng(3)
    for _ in range(40):
        tri = rng.uniform(-10, 70, (1, 3, 3))
        top = column_tops(tri, (3, 3), (20.0, 20.0))
        u, v = np.meshgrid(np.linspace(0, 1, 400), np.linspace(0, 1, 400))
        keep = u + v <= 1
        p = tri[0, 0] + u[keep][:, None] * (tri[0, 1] - tri[0, 0]) + v[keep][:, None] * (tri[0, 2] - tri[0, 0])
        for ix in range(3):
            for iy in range(3):
                inside = p[(p[:, 0] // 20 == ix) & (p[:, 1] // 20 == iy)]
                if len(inside):                                 # sampling is lower, by less than a sample step
                    assert inside[:, 2].max() - 0.01 <= top[ix, iy] <= inside[:, 2].max() + 1.0
