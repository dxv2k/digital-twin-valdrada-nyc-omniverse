"""Isaac Sim side of M5: the application, our USD city, one point instancer of drones, cameras and pictures.

Runs only inside Isaac Sim's Python (4.5, Kit 106.5; docs/spatialos/nyc.md). Kit modules are imported inside the
functions, so the module can be read anywhere. Positions here are the simulation's: ENU metres from the grid's corner;
`Frame` turns them into stage coordinates.

Lockstep. Kit runs only when `KitCity.frames(n)` or `capture()` is called, and its clock advances FRAME_S per frame
whatever the wall clock does. Nothing moves between two calls.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np

DRONES = "/Spatialos/Drones"
CAMERA = "/Spatialos/Camera"
FRAME_S = 1.0 / 60.0          # time Kit advances per frame


def log(*args) -> None:
    print("[isaac]", *args, flush=True)


class Frame:
    """Grid metres (x east, y north, z up, corner at the origin) <-> stage units, for a Y-up or Z-up stage."""

    def __init__(self, origin_m, meters_per_unit: float, up_axis: str) -> None:
        self.origin = np.asarray(origin_m, dtype=np.float64)
        self.scale = 1.0 / float(meters_per_unit)
        self.y_up = up_axis == "Y"

    def point(self, p) -> np.ndarray:
        return self.vector(np.asarray(p, dtype=np.float64) + self.origin) * self.scale

    def vector(self, v) -> np.ndarray:
        """Direction only: no origin, no unit change."""
        v = np.asarray(v, dtype=np.float64)
        return np.stack([v[..., 0], v[..., 2], -v[..., 1]], axis=-1) if self.y_up else v


class KitCity:
    """One Isaac Sim application with the tiles of a scenario's city loaded."""

    def __init__(self, cfg, *, width: int = 1920, height: int = 1080, gpu: int | None = None, settings: dict | None = None) -> None:
        isaac = cfg["isaac"]
        self.cfg, self.width, self.height = cfg, width, height
        self.subframes = int(isaac["subframes"])
        t0 = time.perf_counter()
        from isaacsim import SimulationApp

        # The fast Fabric delegate stays off: it does not draw the instances of a point instancer in this version
        # (docs/reports/s3_report.md, section 3).
        app = {"headless": True, "width": width, "height": height, "create_new_stage": False,
               "extra_args": [f"--{k}={str(v).lower() if isinstance(v, bool) else v}" for k, v in (settings or {}).items()]}
        if gpu is not None:
            app["active_gpu"] = int(gpu)
        self.app = SimulationApp(app)
        log(f"SimulationApp ready in {time.perf_counter() - t0:.1f} s")
        import carb.settings
        import omni.usd

        self.settings = carb.settings.get_settings()
        # Kit's clock: a fixed step per frame. By default it follows the wall clock, which is no lockstep.
        import omni.kit.loop._loop as kit_loop

        loop = kit_loop.acquire_loop_interface()
        loop.set_manual_step_size(FRAME_S)
        loop.set_manual_mode(True)
        from omni.kit.viewport.utility import get_active_viewport

        viewport = get_active_viewport()
        if viewport:                       # nobody looks at it, and drawing the whole city in it costs 1.8 s a frame
            viewport.updates_enabled = False
        self.ctx = omni.usd.get_context()
        self.stage = None
        self._rgb = self._depth = self._product = None

    # ---- the city ----------------------------------------------------------------------------------
    def open(self, *, context_m: float | None = None) -> None:
        """Opens the stage of `city.usd` with nothing loaded, then loads the tiles within `context_m` of the grid and,
        beyond them, the far skyline."""
        import omni.usd
        from pxr import Sdf, Usd, UsdGeom

        cfg = self.cfg
        usd, isaac = cfg["city"]["usd"], cfg["isaac"]
        path = usd["stage"].replace("scene_full.usda", "scene_full_night.usda") if isaac["night"] else usd["stage"]
        t0 = time.perf_counter()
        self.ctx.new_stage()
        self.app.update()
        if not self.ctx.open_stage(path, load_set=omni.usd.UsdContextInitialLoadSet.LOAD_NONE):
            raise RuntimeError(f"cannot open {path}")
        self.stage = stage = self.ctx.get_stage()
        stage.SetEditTarget(stage.GetSessionLayer())                      # nothing is written to the export
        self.frame = Frame(usd["origin_m"], UsdGeom.GetStageMetersPerUnit(stage), UsdGeom.GetStageUpAxis(stage))
        log(f"stage parsed in {time.perf_counter() - t0:.1f} s: {path}")

        sx, sy, _ = (float(v) for v in cfg["grid"]["world_size_m"])
        near = self._tiles(usd["tiles"], float(usd["tile_size_m"]), (sx, sy),
                           float(isaac["context_m"] if context_m is None else context_m))
        far = self._tiles(isaac["far_tiles"], float(isaac["far_tile_size_m"]), (sx, sy), float(isaac["far_m"]))
        cells = json.loads((Path(path).parent / "far_cells.json").read_text())["cellToFarTile"]
        for prim in near:                       # the far skyline has the same buildings: hide it under a loaded tile
            cell = cells.get(prim.GetCustomDataByKey("tile"))
            if cell:
                over = Sdf.CreatePrimInLayer(stage.GetSessionLayer(), cell["prim"])
                over.active = False
        # the recorded traffic of the export is not part of this scene
        sim = Sdf.CreatePrimInLayer(stage.GetSessionLayer(), "/Sim")
        sim.active = False
        todo = near + far
        batch = int(isaac["tile_batch"])
        for i in range(0, len(todo), batch):
            stage.LoadAndUnload([p.GetPath() for p in todo[i:i + batch]], [])
            self.app.update()
        self._wait_loaded()
        self.tiles = len(near), len(far)
        log(f"{len(near)} near tiles and {len(far)} far tiles loaded in {time.perf_counter() - t0:.1f} s")
        UsdGeom.Xform.Define(stage, "/Spatialos")
        self.look()

    def _tiles(self, root: str, tile_m: float, size, margin: float) -> list:
        """Child prims of `root` whose square is within `margin` of the grid, nearest first."""
        from pxr import UsdGeom

        ox, oy, _ = self.frame.origin
        x0, x1, y0, y1 = ox - margin, ox + size[0] + margin, oy - margin, oy + size[1] + margin
        cx, cy = ox + size[0] / 2, oy + size[1] / 2
        out = []
        for prim in self.stage.GetPrimAtPath(root).GetAllChildren():
            t = np.array(UsdGeom.Xformable(prim).GetLocalTransformation().ExtractTranslation()) / self.frame.scale
            ax, ay = (t[0], -t[2] - tile_m) if self.frame.y_up else (t[0], t[1])
            if ax < x1 and ax + tile_m > x0 and ay < y1 and ay + tile_m > y0:
                out.append((math.hypot(ax + tile_m / 2 - cx, ay + tile_m / 2 - cy), prim.GetName(), prim))
        return [p for _, _, p in sorted(out, key=lambda r: r[:2])]

    def _wait_loaded(self, quiet: int = 20, timeout_s: float = 1800.0) -> None:
        """Steps Kit until no file has been in flight for `quiet` frames."""
        end, n = time.monotonic() + timeout_s, 0
        while n < quiet and time.monotonic() < end:
            self.app.update()
            _, loading, total = self.ctx.get_stage_loading_status()
            n = 0 if loading or total else n + 1

    def look(self) -> None:
        """Sky, sun and render settings (renderer/load_scene.py; the usd-core dome is ignored by Kit's renderer)."""
        import omni.kit.commands
        from pxr import Gf, Sdf, UsdGeom, UsdLux

        stage, look = self.stage, self.cfg["isaac"]["look"]
        if stage.GetPrimAtPath("/Sky"):
            stage.GetPrimAtPath("/Sky").SetActive(False)
        if not stage.GetPrimAtPath("/Env"):
            omni.kit.commands.execute("CreatePrim", prim_type="DomeLight", prim_path="/Env", attributes={})
        dome = UsdLux.DomeLight(stage.GetPrimAtPath("/Env"))
        dome.GetTextureFileAttr().Set(Sdf.AssetPath(str(Path(self.cfg["city"]["usd"]["stage"]).parent / look["sky"])))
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
                toward = (math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el))
                ray = Gf.Vec3d(*(-self.frame.vector(toward)).tolist())        # a distant light shines along its -z
                xf = UsdGeom.Xformable(sun)
                xf.ClearXformOpOrder()
                xf.AddTransformOp(opSuffix="look").Set(Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d(0, 0, -1), ray)))
        if self.cfg["isaac"]["night"]:
            n = float(self.cfg["isaac"]["windows"])
            with Sdf.ChangeBlock():
                for prim in stage.Traverse():
                    if prim.GetName() == "Emissive":             # export/night_windows.py: one per facade material
                        prim.GetAttribute("inputs:scale").Set(Gf.Vec4f(n, n, n, 1.0))
        tints = look.get("tints", {})                            # material name -> scale of its colour texture
        if tints:
            with Sdf.ChangeBlock():
                for prim in stage.Traverse():
                    if prim.GetName() == "Albedo" and (tint := tints.get(prim.GetParent().GetName())):
                        prim.GetAttribute("inputs:scale").Set(Gf.Vec4f(*tint, 1.0))
        for key, value in look["settings"].items():
            self.settings.set(key, value)

    # ---- time and pictures ---------------------------------------------------------------------------
    def frames(self, n: int) -> None:
        """Kit advances only here."""
        for _ in range(n):
            self.app.update()

    def set_camera(self, eye, target, fov_deg: float, up=(0.0, 0.0, 1.0)) -> None:
        """Vertical field of view in degrees, positions in grid metres. Looking straight down needs another `up`."""
        from pxr import Gf, UsdGeom

        cam = UsdGeom.Camera.Define(self.stage, CAMERA)
        f, prim = self.frame, cam.GetPrim()
        m = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*f.point(eye)), Gf.Vec3d(*f.point(target)), Gf.Vec3d(*f.vector(up))).GetInverse()
        op = prim.GetAttribute("xformOp:transform")
        if not op:
            cam.AddTransformOp().Set(m)
            cam.GetClippingRangeAttr().Set(Gf.Vec2f(1.0, 60000.0))
            cam.GetHorizontalApertureAttr().Set(20.955)
        else:
            op.Set(m)
        vertical = 20.955 * self.height / self.width
        cam.GetVerticalApertureAttr().Set(vertical)
        cam.GetFocalLengthAttr().Set(vertical / (2.0 * math.tan(math.radians(fov_deg) / 2.0)))

    def resize(self, width: int, height: int) -> None:
        """Size of the captured pictures from now on."""
        if (width, height) != (self.width, self.height) and self._product is not None:
            for a in (self._rgb, self._depth):
                a.detach()
            self._product.destroy()
            self._product = None
        self.width, self.height = width, height

    def attach(self) -> None:
        """Creates the render product: from now on every Kit frame also renders the camera's picture."""
        import omni.replicator.core as rep

        rep.orchestrator.set_capture_on_play(False)
        self._product = rep.create.render_product(CAMERA, (self.width, self.height))
        self._rgb = rep.AnnotatorRegistry.get_annotator("rgb")
        self._depth = rep.AnnotatorRegistry.get_annotator("distance_to_image_plane")
        for a in (self._rgb, self._depth):
            a.attach(self._product)

    def capture(self, subframes: int | None = None) -> tuple[np.ndarray, np.ndarray]:
        """(rgb uint8 (H, W, 3), depth along the view axis in metres float32 (H, W), inf for the sky) of this moment."""
        import omni.replicator.core as rep

        if self._product is None:
            self.attach()
        rep.orchestrator.step(rt_subframes=self.subframes if subframes is None else subframes, pause_timeline=False,
                              delta_time=0.0)
        rgb = np.asarray(self._rgb.get_data())[..., :3].copy()
        depth = np.asarray(self._depth.get_data(), dtype=np.float32).reshape(self.height, self.width) / self.frame.scale
        return rgb, depth

    def close(self) -> None:
        self.app.close()


class Instancer:
    """One point instancer with one prototype per colour. All drones are one prim: a frame costs one write of four
    arrays, whatever their number."""

    def __init__(self, city: KitCity, path: str, colors, mesh, *, emissive: float = 0.0, opacity: float = 1.0) -> None:
        """colors: rgb triples, prototype k has colour k. mesh: (points (P, 3) in grid axes, triangles (T, 3))."""
        from pxr import Gf, Sdf, UsdGeom, UsdShade, Vt

        self.city, self.colors, stage = city, list(colors), city.stage
        self.pi = pi = UsdGeom.PointInstancer.Define(stage, path)
        points, faces = np.asarray(mesh[0], np.float64), np.asarray(mesh[1], np.int32)
        points = city.frame.vector(points) * city.frame.scale
        targets = []
        for k, rgb in enumerate(colors):
            proto = UsdGeom.Mesh.Define(stage, f"{path}/P{k}")
            proto.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(points.astype(np.float32)))
            proto.GetFaceVertexCountsAttr().Set(Vt.IntArray.FromNumpy(np.full(len(faces), 3, np.int32)))
            proto.GetFaceVertexIndicesAttr().Set(Vt.IntArray.FromNumpy(faces.reshape(-1)))
            proto.GetSubdivisionSchemeAttr().Set("none")
            proto.GetDoubleSidedAttr().Set(True)
            mat = UsdShade.Material.Define(stage, f"{path}/M{k}")
            shader = UsdShade.Shader.Define(stage, f"{path}/M{k}/S")
            shader.CreateIdAttr("UsdPreviewSurface")
            shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*map(float, rgb)))
            shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.5)
            shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*(float(c) * emissive for c in rgb)))
            if opacity < 1.0:
                shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(float(opacity))
            mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
            UsdShade.MaterialBindingAPI.Apply(proto.GetPrim()).Bind(mat)
            targets.append(proto.GetPath())
        pi.GetPrototypesRel().SetTargets(targets)
        self.attrs = pi.GetProtoIndicesAttr(), pi.GetPositionsAttr(), pi.GetOrientationsAttr(), pi.GetScalesAttr()
        self.set(np.empty((0, 3)), np.empty(0), np.empty(0, int), 1.0)

    def set(self, positions, yaw, color, scale) -> None:
        """positions (N, 3) grid metres, yaw (N,) radians from east to north, colour index (N,), scale: number or (N,)."""
        from pxr import Sdf, Vt

        n, spare = len(positions), len(self.colors)
        scale = np.concatenate([np.broadcast_to(np.asarray(scale, dtype=np.float32), n), np.full(spare, 1e-3)])
        # one speck of every colour far under the ground: Kit logs four warnings a frame for a prototype without instances
        positions = np.concatenate([np.asarray(positions, dtype=np.float64).reshape(-1, 3), np.tile((0.0, 0.0, -5000.0), (spare, 1))])
        yaw, color, n = np.append(yaw, np.zeros(spare)), np.append(color, np.arange(spare)), n + spare
        quat = np.zeros((n, 4), dtype=np.float16)                # i, j, k, real
        half = 0.5 * np.asarray(yaw, dtype=np.float64)
        quat[:, 1 if self.city.frame.y_up else 2] = np.sin(half)
        quat[:, 3] = np.cos(half)
        scales = np.repeat(scale[:, None], 3, axis=1).astype(np.float32)
        values = (Vt.IntArray.FromNumpy(np.ascontiguousarray(color, dtype=np.int32)),
                  Vt.Vec3fArray.FromNumpy(self.city.frame.point(positions).astype(np.float32).reshape(-1, 3)),
                  Vt.QuathArray.FromNumpy(quat), Vt.Vec3fArray.FromNumpy(scales))
        with Sdf.ChangeBlock():
            for attr, value in zip(self.attrs, values):
                attr.Set(value)


def drone_mesh() -> tuple[np.ndarray, np.ndarray]:
    """A quadrotor 2 m across as (points, triangles): body, two arms, four rotor discs. x forward, z up."""
    points, faces = [], []

    def box(h, rot=0.0):
        c, s, base = math.cos(rot), math.sin(rot), len(points)
        for x in (-1, 1):
            for y in (-1, 1):
                for z in (-1, 1):
                    points.append((c * x * h[0] - s * y * h[1], s * x * h[0] + c * y * h[1], z * h[2]))
        for q in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)):
            faces.extend(((base + q[0], base + q[1], base + q[2]), (base + q[0], base + q[2], base + q[3])))

    box((0.34, 0.24, 0.16))
    for k in (0.25, 0.75):
        box((0.95, 0.075, 0.06), k * math.pi)
    for k in range(4):
        a, base = math.pi * (0.25 + 0.5 * k), len(points)
        cx, cy, n = 0.85 * math.cos(a), 0.85 * math.sin(a), 12
        points.append((cx, cy, 0.12))
        points.extend((cx + 0.42 * math.cos(b), cy + 0.42 * math.sin(b), 0.12) for b in np.linspace(0, 2 * math.pi, n + 1))
        faces.extend((base, base + 1 + i, base + 2 + i) for i in range(n))
    return np.array(points), np.array(faces)


def voxel_mesh(size, shrink: float = 0.96) -> tuple[np.ndarray, np.ndarray]:
    """A box of `size` metres around its centre."""
    h = np.asarray(size, float) * 0.5 * shrink
    points = np.array([(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * h
    quads = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))
    return points, np.array([t for q in quads for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))])
