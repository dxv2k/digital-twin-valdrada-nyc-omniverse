"""The fixed daylight look: sky, sun, material tints, water and render settings from a yaml file.

Used by the live renderer (`kit_host.py --look FILE.yaml`) and by spatialos/isaac/bridge.py. Nothing in it changes from
frame to frame: the same scene gives the same brightness in every picture.
"""
from __future__ import annotations

import math
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WATER_M = 60_000.0            # half the side of the water plane


def load_look(path: str | Path) -> dict:
    """The block `isaac.look` of configs/defaults.yaml with that of `path` laid over it."""
    import yaml

    base, over = (yaml.safe_load(Path(p).read_text())["isaac"]["look"] for p in (REPO / "configs/defaults.yaml", path))
    return {**base, **over, "settings": {**base["settings"], **over.get("settings", {})}}


def apply_look(stage, settings, look: dict, folder: str | Path, *, vector=lambda v: (v[0], v[2], -v[1]), scale: float = 1.0) -> None:
    """Write sky, sun, water and Kit's `settings` into the stage's edit target; the materials are `tint_materials`'s.

    folder: the stage's folder; the sky's path is relative to it. vector: turns east, north, up into the stage's axes.
    scale: stage units per metre.
    """
    import omni.kit.commands
    from pxr import Gf, Sdf, UsdGeom, UsdLux

    if stage.GetPrimAtPath("/Sky"):                              # the usd-core dome is ignored by Kit's renderer
        stage.GetPrimAtPath("/Sky").SetActive(False)
    if not stage.GetPrimAtPath("/Env"):
        omni.kit.commands.execute("CreatePrim", prim_type="DomeLight", prim_path="/Env", attributes={})
    dome = UsdLux.DomeLight(stage.GetPrimAtPath("/Env"))
    dome.GetTextureFileAttr().Set(Sdf.AssetPath(str(Path(folder) / look["sky"])))
    dome.GetTextureFormatAttr().Set("latlong")
    dome.GetIntensityAttr().Set(float(look["sky_intensity"]))
    dome.GetColorAttr().Set(Gf.Vec3f(*look["sky_color"]))
    sun = UsdLux.DistantLight(stage.GetPrimAtPath("/Sun"))
    if sun:
        sun.GetIntensityAttr().Set(float(look["sun_intensity"]))
        sun.GetExposureAttr().Set(float(look["sun_exposure"]))
        sun.GetAngleAttr().Set(1.2)
        sun.GetColorAttr().Set(Gf.Vec3f(*look["sun_color"]))
        if "sun_elevation_deg" in look:
            az, el = math.radians(look["sun_azimuth_deg"]), math.radians(look["sun_elevation_deg"])
            toward = vector((math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)))
            ray = Gf.Vec3d(*(-float(v) for v in toward))         # a distant light shines along its -z
            xf = UsdGeom.Xformable(sun)
            xf.ClearXformOpOrder()
            xf.AddTransformOp(opSuffix="look").Set(Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d(0, 0, -1), ray)))
    if "water_m" in look:
        _water(stage, look, vector, scale)
    for key, value in look["settings"].items():
        settings.set(key, value)


def tint_materials(prims, look: dict, windows: float | None = None) -> None:
    """Scale the colour textures of the materials among `prims` that `look["tints"]` names, and with `windows` the light of
    the lit windows of the night stage.

    Call it between loading a tile and Kit's next update: Hydra then takes the values along with the new tile. An edit of
    a material it has already taken makes it search the whole stage (0.1 s each with 353 tiles)."""
    from pxr import Gf, Sdf

    tints = look.get("tints", {})                                # material name -> scale of its colour texture
    with Sdf.ChangeBlock():
        for prim in prims:
            if windows is not None and prim.GetName() == "Emissive":      # export/night_windows.py: one per facade material
                prim.GetAttribute("inputs:scale").Set(Gf.Vec4f(windows, windows, windows, 1.0))
            elif prim.GetName() == "Albedo" and (tint := tints.get(prim.GetParent().GetName())):
                prim.GetAttribute("inputs:scale").Set(Gf.Vec4f(*tint, 1.0))


def _water(stage, look: dict, vector, scale: float) -> None:
    """A plane just under the streets. The export draws the river beds in the colour of the ground, and has no data at
    all for New Jersey and the open sea."""
    from pxr import Gf, Sdf, UsdGeom, UsdShade

    r, z = WATER_M, float(look["water_m"])
    mesh = UsdGeom.Mesh.Define(stage, "/Spatialos/Water")
    mesh.GetPointsAttr().Set([Gf.Vec3f(*(float(c) * scale for c in vector(p)))
                              for p in ((-r, -r, z), (r, -r, z), (r, r, z), (-r, r, z))])
    mesh.GetFaceVertexCountsAttr().Set([4])
    mesh.GetFaceVertexIndicesAttr().Set([0, 1, 2, 3])
    material = UsdShade.Material.Define(stage, "/Spatialos/WaterLook")
    shader = UsdShade.Shader.Define(stage, "/Spatialos/WaterLook/S")
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*look["backdrop"]))
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.55)
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
