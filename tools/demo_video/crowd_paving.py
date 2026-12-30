"""The paving of the Broadway plaza as a prop of the film: a display layer.

    uv run --group crowd python -m tools.demo_video.crowd_paving

The core knows Broadway from 42nd to 47th Street as a plaza without cars; the USD export paints it as asphalt. The film lays
a thin paving surface over it (out/props/crowd_paving.usda, drawn with world.set_props). The export is not changed.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import shapely
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from spatialos.crowd import area as area_mod
from spatialos.crowd.frame import to_enu
from spatialos.crowd.sim import ROAD_M

OUT = Path("out/props")
SLAB_M = 1.2                    # the joints of the paving
TONES = ((0.150, 0.146, 0.138), (0.172, 0.168, 0.158), (0.132, 0.129, 0.123))


def build(area) -> tuple[Path, tuple]:
    """Returns the file and the row of world.set_props that puts it in place."""
    ground = shapely.difference(area.plaza, area.sidewalk.buffer(0.02)).buffer(-0.05).buffer(0.05)
    ground = ground.intersection(shapely.box(*area_mod.BOX))
    u0, v0, u1, v1 = ground.bounds
    slabs = [shapely.box(u, v, u + 2 * SLAB_M - 0.02, v + SLAB_M - 0.02)
             for j, v in enumerate(np.arange(v0, v1, SLAB_M)) for u in np.arange(u0 - SLAB_M * (j % 2), u1, 2 * SLAB_M)]
    pieces = shapely.intersection(np.array(slabs), ground)
    pieces = [p for g in pieces for p in shapely.get_parts(g) if p.geom_type == "Polygon" and p.area > 0.02]
    middle = to_enu(np.array([(u0 + u1) / 2, (v0 + v1) / 2]))
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "crowd_paving.usda"
    path.unlink(missing_ok=True)
    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    root = UsdGeom.Xform.Define(stage, "/Paving")
    stage.SetDefaultPrim(root.GetPrim())
    rng = np.random.default_rng(1)
    tone = rng.integers(len(TONES), size=len(pieces))
    for k, rgb in enumerate(TONES):
        points, index = [], []
        for p in (q for q, t in zip(pieces, tone) if t == k):
            for t in shapely.get_parts(shapely.constrained_delaunay_triangles(p)):
                c = np.array(shapely.normalize(t).exterior.coords)[:3]
                d = to_enu(c) - middle
                q = np.column_stack([d[:, 0], np.zeros(3), -d[:, 1]])           # x east, y up, z south
                if np.cross(q[1] - q[0], q[2] - q[0])[1] < 0:
                    q = q[::-1]
                index += range(len(points), len(points) + 3)
                points += q.tolist()
        mesh = UsdGeom.Mesh.Define(stage, f"/Paving/Slabs{k}")
        mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(np.array(points, np.float32)))
        mesh.CreateFaceVertexCountsAttr([3] * (len(index) // 3))
        mesh.CreateFaceVertexIndicesAttr(index)
        mesh.CreateNormalsAttr([Gf.Vec3f(0, 1, 0)] * len(points))
        mesh.SetNormalsInterpolation("vertex")
        mesh.CreateSubdivisionSchemeAttr("none")
        mesh.CreateDoubleSidedAttr(True)
        material = UsdShade.Material.Define(stage, f"/Paving/Looks/Stone{k}")
        shader = UsdShade.Shader.Define(stage, f"/Paving/Looks/Stone{k}/Surface")
        shader.CreateIdAttr("UsdPreviewSurface")
        shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*rgb))
        shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.85)
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
    stage.Save()
    # API yaw -90 is the tiles' own orientation: a model's +Z looks south
    row = (1, "crowd_paving", float(middle[0]), float(middle[1]), ROAD_M - 0.005, -90.0, 0.0, 0.0, 0)
    path.with_suffix(".json").write_text(json.dumps(row))
    print(f"{path}: {len(pieces)} slabs, {ground.area:.0f} m2, {path.stat().st_size / 1e6:.1f} MB")
    return path, row


if __name__ == "__main__":
    build(area_mod.load(Path("out/crowd/area.pkl")))
