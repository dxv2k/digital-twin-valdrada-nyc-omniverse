#!/usr/bin/env python3
"""Actor parity on Kit (rows 16, 20, 21, 24, 27, 68, 69): the real core, headless Kit, the full scene, measured pixels.

Starts `node tools/core/serve.mjs` and the renderer container (`paractors` by default, `kit_parity_host.py`: the production
host plus the controlled inputs listed in its docstring), drives the Python API and measures what each item changes in the
image. One section per row group; each section spawns its own actors and cameras and removes them afterwards.

  lamps    (rows 20, 21)  three police cars side by side (5 m apart), drawn with every lamp off, one camera behind them,
                          by day and again at night. A lamp change AFTER the cars were drawn must light the lens: brake,
                          tail, left and right blinker, then a timeline off -> on -> off tick by tick; the head lamps from
                          the front. The lens is its interior: the prototype's Lamps/<role> triangles at the car's pose
                          where the depth plane shows them, eroded by 1 px (no rim, glow or bloom). Per edge the lag is the
                          ticks until the interior has made half of the steady-state change (also reported at 90 %, and
                          the tick the rendered state carried the edge, from the renderer log). The siren is calibrated
                          per phase; the flashing blinker and the siren then run on the pool's clock and must show the
                          clock's state (Unreal's M_client_lamp formula on the state time) on every tick.
  lampcost (rows 20, 21)  ~100 vehicles with every lamp changing on every tick: the pool's lamp phase per state, the
                          render step and the tick time, against a steady lamp byte.
  lampaa   (rows 20, 21)  not in the default sections: the brake / blinker lag, the still-frame RGB noise and the render
                          step under each anti-aliasing op a default renderer could run (`AA_CONDITIONS`, set live).
  lampstick (rows 20, 21) not in the default sections: re-used vehicle prims, cycles of spawn / brake on-off / destroy
                          with the weather alternating day / night: does every car's lens keep updating?
  trains   (row 24)       three train cars (one of each kind, one reversed) injected into the frame block. Their pixels:
                          wherever no scenery of the empty frame lies in front of the projected box (a ray-box test per
                          pixel against the empty frame's depth), the depth plane is the box's surface; those pixels carry
                          class 0 and instance id 0 and add no label row; a car that moves between states moves its
                          pixels; a car that leaves the block vanishes (inside the cars' projected footprint the semantic
                          and depth planes return to the empty frame's).
  boxes    (row 16)       a vehicle kind absent from the prototype library: its label row exists (class car, the actor
                          id) and its instance pixels fill the box of the hello's size for the kind.
  walkers  (rows 27, 69)  a walker whose body layer is treated as missing (Unreal's cylinder stand-in: class pedestrian,
                          actor id, 0.42 x 1.72 m) and a female, a male and a child Rocketbox walker: the drawn heights
                          (instance mask height x depth / focal length) follow Unreal's gender / child target heights;
                          then a walker driven at 3.4 m/s plays the run clip and one at 1.4 m/s does not (renderer log).
  glass    (row 68)       `vehicle.lincoln` with the opaque dark glass override and `vehicle.taxi2` (the same body model)
                          with the prototype's own glass, each captured on the same spot as drawn and as a fresh car whose
                          cabin faces are a saturated magenta marker: inside the windshield-only mask (the prototype's
                          windshield faces), no pixel takes the marker through the override, many do through the own glass.
  glassev  (row 68)       check_m3's avenue view with the glass variants swapped live on every vehicle (own, the override
                          before and after the lamp-cover window cap, two material variants): the auto-exposed EV and the
                          lit-surface mask (8 <= Y <= 240) must stay as with the prototypes' own glass.

    cd /tmp
    flock /tmp/valdrada-kit.lock ~/.local/bin/uv run --no-config --no-project --with numpy --with pillow --with usd-core \\
        python -u /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_actors_parity.py \\
        --port 2410 --container lamps

`--no-scene` renders against an empty stage (a 7-8 minute start instead of 10-13; for iterating); `--stub` runs the pools
on an in-memory stage (no Kit).
`--sections` picks sections.
Everything it starts it stops (the core process and the container).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))
sys.path.insert(0, str(HERE.parent))

import spatialtwin  # noqa: E402
from spatialtwin.png import write_png  # noqa: E402
from spatialtwin.util import project_bbox, project_point  # noqa: E402
from valdrada_omni.check_m1 import (  # noqa: E402
    IMAGE, _container_log_tail, _container_status, _docker, _log_tail, _port_open, _stop_process, _tail,
    _wait_kit_slot, log,
)
from valdrada_omni.check_m2 import M2Collector, _at, _spawn_camera  # noqa: E402

OUT = REPO / "out/spikes/actors_parity"          # --stub writes to actors_parity_stub
CONTROL_DIR = Path("/tmp/paractors")
CONTROL = CONTROL_DIR / "control.json"
SECTIONS = ("lamps", "trains", "boxes", "walkers", "glass", "glassev", "lampcost")
LAMP_BITS = {"head": 1, "tail": 2, "brake": 4, "blinkL": 8, "blinkR": 16, "siren": 32}
TRAIN_BOX = (15.5, 2.6, 3.6)            # length, width, height (m): the pool's box
TRAIN_LIFT = 1.8
DIFF_THRESHOLD = 60                     # summed-RGB change that counts as a changed pixel


# ---------------------------------------------------------------- control file and renderer
LENS_VARIANT: str | None = None      # --lens-variant: the writer's LampLens experiment variant, in every control write


def write_control(data: dict) -> None:
    if LENS_VARIANT is not None:
        data = {**data, "lens_variant": LENS_VARIANT}
    CONTROL_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONTROL.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, CONTROL)


def start_renderer(name: str, port: int, log_path: Path, env: dict, renderer_args: list[str]) -> subprocess.Popen:
    _docker("rm", "-f", name, check=False)
    cmd = ["run", "-d", "--name", name, "--network", "host", "--runtime", "nvidia", "--ipc", "host", "--shm-size", "8g",
           "-e", "NVIDIA_DRIVER_CAPABILITIES=all", "-e", "OMNI_KIT_ACCEPT_EULA=YES", "-e", "OMNI_KIT_ALLOW_ROOT=1",
           "-v", f"{REPO}:/workspace/valdrada:ro", "-v", f"{CONTROL_DIR}:{CONTROL_DIR}:ro",
           "-v", "valdrada-omniverse_omni-cache:/opt/ov"]
    for key, value in env.items():
        cmd += ["-e", f"{key}={value}"]
    cmd += ["--entrypoint", "/usr/local/bin/entrypoint.sh", IMAGE, "/opt/isaac/bin/python",
            "/workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_parity_host.py",
            "--host", "127.0.0.1", "--port", str(port)] + list(renderer_args)
    log("renderer   : " + " ".join(cmd))
    _docker(*cmd)
    log_path.write_text("")
    handle = open(log_path, "ab")
    follow = subprocess.Popen(["docker", "logs", "-f", name], stdout=handle, stderr=subprocess.STDOUT)
    threading.Thread(target=follow.wait, name="parity-docker-logs", daemon=True).start()
    return follow


# ---------------------------------------------------------------- image helpers
def rgb_of(rec: dict) -> np.ndarray:
    """RGB of a sensor record, or of a tick's {sensor: record} dict, as int32 (H, W, 3)."""
    plane = rec["rgb"]["rgb"] if isinstance(rec["rgb"], dict) else rec["rgb"]
    return plane[..., :3].astype(np.int32)


def diff_map(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Summed absolute RGB difference per pixel."""
    return np.abs(a - b).sum(axis=2)


def clip_region(region, width: int, height: int):
    x0, y0, w, h = [int(round(v)) for v in region]
    return max(0, x0), max(0, y0), min(width, x0 + w), min(height, y0 + h)


def region_changed(a: np.ndarray, b: np.ndarray, region) -> dict:
    """Pixels of `region` ([x, y, w, h]) that changed between two frames, and the red-minus-blue balance of the change."""
    x0, y0, x1, y1 = clip_region(region, a.shape[1], a.shape[0])
    d = diff_map(a[y0:y1, x0:x1], b[y0:y1, x0:x1])
    delta = a[y0:y1, x0:x1].astype(np.int64) - b[y0:y1, x0:x1]
    hit = d > DIFF_THRESHOLD
    return {"changed": int(hit.sum()), "sum": int(d.sum()),
            "rb": int((delta[..., 0] - delta[..., 2])[hit].sum()) if hit.any() else 0, "area": int(d.size)}


def hull(points: np.ndarray) -> np.ndarray:
    """Convex hull (Andrew's monotone chain) of (n, 2) points."""
    pts = sorted(map(tuple, points.tolist()))
    if len(pts) <= 2:
        return np.asarray(pts)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return np.asarray(lower[:-1] + upper[:-1])


def polygon_mask(points: np.ndarray, width: int, height: int) -> np.ndarray:
    from PIL import Image, ImageDraw

    img = Image.new("L", (width, height), 0)
    ImageDraw.Draw(img).polygon([tuple(p) for p in hull(points).tolist()], fill=1)
    return np.asarray(img, dtype=bool)


def box_corners_api(centre, heading_deg: float, length: float, width: float, height: float, lift: float):
    """The 8 corners (API frame, spatialtwin.Location) of a box of `length` along `heading_deg` (API yaw), `width` across
    and `height` up whose bottom face is `lift` - height / 2 above `centre.z`."""
    h = math.radians(heading_deg)
    fx, fy = math.cos(h), math.sin(h)
    lx, ly = -fy, fx
    out = []
    for a in (-0.5, 0.5):
        for b in (-0.5, 0.5):
            for c in (-0.5, 0.5):
                out.append(spatialtwin.Location(centre.x + fx * length * a + lx * width * b,
                                             centre.y + fy * length * a + ly * width * b,
                                             centre.z + lift + height * c))
    return out


def project_all(points, cam_transform, width: int, height: int, fov: float):
    pts = [project_point(p, cam_transform, width, height, fov) for p in points]
    return None if any(p is None for p in pts) else np.asarray([(p[0], p[1]) for p in pts])


# ---------------------------------------------------------------- geometry: prototype meshes in the image
def to_camera(world: np.ndarray, cam) -> np.ndarray:
    """(N, 3) API-frame points -> the camera's body frame (x forward = the depth plane's distance, y left, z up)."""
    m = np.asarray(cam.get_inverse_matrix(), dtype=np.float64)
    return world @ m[:3, :3].T + m[:3, 3]


def focal_px(width: int, fov: float) -> float:
    return width / (2.0 * math.tan(math.radians(fov) / 2.0))


def proto_to_world(pts: np.ndarray, t) -> np.ndarray:
    """Prototype-frame points (x left, y up, z forward, footprint origin) of a car at API transform `t` -> API frame."""
    m = np.asarray(t.get_matrix(), dtype=np.float64)
    body = np.stack([pts[..., 2], pts[..., 0], pts[..., 1]], axis=-1)        # body frame: x forward, y left, z up
    return body @ m[:3, :3].T + m[:3, 3]


_PROTO_STAGES: dict = {}


def proto_root(kind: str):
    from pxr import Usd

    if kind not in _PROTO_STAGES:
        _PROTO_STAGES[kind] = Usd.Stage.Open(str(REPO / f"out/usd/vehicles/{kind}.usda"))
    return _PROTO_STAGES[kind].GetDefaultPrim()


def mesh_triangles(prim, faces=None) -> np.ndarray:
    """(N, 3, 3) triangles (prototype frame) of a mesh, polygons fanned, optionally only the listed faces."""
    from pxr import Usd, UsdGeom

    mesh = UsdGeom.Mesh(prim)
    pts = np.asarray(mesh.GetPointsAttr().Get() or [], dtype=np.float64).reshape(-1, 3)
    m = np.array(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default()), dtype=np.float64)
    pts = pts @ m[:3, :3] + m[3, :3]
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get() or [], dtype=np.int64)
    idx = np.asarray(mesh.GetFaceVertexIndicesAttr().Get() or [], dtype=np.int64)
    starts = np.concatenate([[0], np.cumsum(counts)[:-1]]) if len(counts) else np.zeros(0, np.int64)
    sel = np.arange(len(counts)) if faces is None else np.asarray(list(faces), dtype=np.int64)
    tris = [(idx[starts[f]], idx[starts[f] + k], idx[starts[f] + k + 1]) for f in sel for k in range(1, counts[f] - 1)]
    return pts[np.asarray(tris, dtype=np.int64)] if tris else np.zeros((0, 3, 3))


def depth_raster(tris_world: np.ndarray, cam, width: int, height: int, fov: float) -> np.ndarray:
    """Rasterise API-frame triangles into an (H, W) depth image (the nearest triangle's mean depth; inf elsewhere)."""
    from PIL import Image, ImageDraw

    if not len(tris_world):
        return np.full((height, width), np.inf, np.float32)
    pc = to_camera(tris_world.reshape(-1, 3), cam).reshape(-1, 3, 3)
    pc = pc[(pc[:, :, 0] > 0.05).all(axis=1)]
    f = focal_px(width, fov)
    u = width / 2.0 - f * pc[:, :, 1] / pc[:, :, 0]
    v = height / 2.0 - f * pc[:, :, 2] / pc[:, :, 0]
    depth = pc[:, :, 0].mean(axis=1)
    img = Image.new("F", (width, height), 1e9)
    draw = ImageDraw.Draw(img)
    for k in np.argsort(-depth):                                         # far to near: the nearest wins
        draw.polygon([(float(u[k, j]), float(v[k, j])) for j in range(3)], fill=float(depth[k]))
    out = np.asarray(img, dtype=np.float32).copy()
    out[out >= 1e8] = np.inf
    return out


def erode(mask: np.ndarray, r: int = 1) -> np.ndarray:
    """Binary erosion by `r` pixels (4-neighbourhood)."""
    out = mask.copy()
    for _ in range(r):
        m = out.copy()
        m[1:, :] &= out[:-1, :]
        m[:-1, :] &= out[1:, :]
        m[:, 1:] &= out[:, :-1]
        m[:, :-1] &= out[:, 1:]
        out = m
    return out


def visible_mask(tris_world: np.ndarray, cam, width: int, height: int, fov: float, depth: np.ndarray,
                 tol: float = 0.12, r: int = 1) -> np.ndarray:
    """The pixels where the triangles are the visible surface (the depth plane agrees within `tol` m), eroded by `r`
    px: the interior, free of the edge pixels a neighbour's light or the bloom around a bright lens reaches."""
    d = depth_raster(tris_world, cam, width, height, fov)
    return erode(np.isfinite(d) & (np.abs(depth - d) < tol), r)


def box_surface_depth(corners, cam, width: int, height: int, fov: float) -> np.ndarray:
    """(H, W) depth (the depth plane's metric: distance along the view axis) of the nearest surface of the oriented box
    with `box_corners_api`'s 8 corners, ray-cast per pixel centre (slab test); inf where the ray misses it."""
    pc = to_camera(np.asarray([(p.x, p.y, p.z) for p in corners], dtype=np.float64), cam)
    centre = pc.mean(axis=0)
    axes = [pc[4] - pc[0], pc[2] - pc[0], pc[1] - pc[0]]                  # length, width, height (corner order a, b, c)
    f = focal_px(width, fov)
    u, v = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    ray = np.stack([np.ones_like(u), -(u - width / 2.0) / f, -(v - height / 2.0) / f], axis=-1)   # x = 1: t is depth
    t_near = np.full((height, width), -np.inf)
    t_far = np.full((height, width), np.inf)
    for axis in axes:
        half = 0.5 * float(np.linalg.norm(axis))
        unit = axis / (2.0 * half)
        p = ray @ unit
        q = float(centre @ unit)
        with np.errstate(divide="ignore", invalid="ignore"):
            t1, t2 = (q - half) / p, (q + half) / p
        lo, hi = np.minimum(t1, t2), np.maximum(t1, t2)
        parallel = np.abs(p) < 1e-12
        lo = np.where(parallel, np.where(abs(q) <= half, -np.inf, np.inf), lo)
        hi = np.where(parallel, np.where(abs(q) <= half, np.inf, -np.inf), hi)
        t_near, t_far = np.maximum(t_near, lo), np.minimum(t_far, hi)
    return np.where((t_near <= t_far) & (t_near > 0.0), t_near, np.inf)


# ---------------------------------------------------------------- the run
class Run:
    def __init__(self, args, world, world_map, collector, checks):
        self.args = args
        self.world = world
        self.map = world_map
        self.collector = collector
        self.checks = checks
        self.sensors: dict[str, object] = {}
        self.actors: list = []
        self.notes: dict = {}

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    def tick(self, n: int = 1, sids=("rgb",), timeout: float = 20.0) -> dict:
        """n ticks; the records of the last one's sensors (the frame the tick's own capture delivered)."""
        rec: dict = {}
        for _ in range(n):
            frame = self.world.tick()
            deadline = time.monotonic() + timeout
            while True:
                rec = {k: self.collector.get(self.sensors[k].id) for k in sids}
                if all(r is not None and r["frame"] == frame for r in rec.values()):
                    first = next(iter(rec.values()))
                    self.W, self.H = int(first["width"]), int(first["height"])      # the size the renderer really used
                    break
                if time.monotonic() > deadline:
                    raise RuntimeError(f"tick {frame}: sensors {[k for k, r in rec.items() if r is None or r['frame'] != frame]} "
                                       f"did not deliver")
                time.sleep(0.01)
        return rec

    def spawn_group(self, pose, kinds=("rgb",), fov: float = 90.0, width: int = 1280, height: int = 720) -> None:
        self.destroy_group()
        names = {"rgb": "rgb", "semantic": "semantic_segmentation", "depth": "depth",
                 "instance": "instance_segmentation", "boxes": "bounding_boxes"}
        self.pose, self.fov, self.W, self.H = pose, fov, width, height
        for key in kinds:
            if key == "rgb":
                # fixed exposure: the auto meter reacts to a lit lens elsewhere in the frame and moves every pixel
                bp = self.world.get_blueprint_library().find("sensor.camera.rgb")
                bp.set_attribute("image_size_x", int(width))
                bp.set_attribute("image_size_y", int(height))
                bp.set_attribute("fov", float(fov))
                bp.set_attribute("exposure_mode", "manual")
                sensor = self.world.spawn_actor(bp, pose)
                sensor.listen(self.collector)
                self.sensors[key] = sensor
            else:
                self.sensors[key] = _spawn_camera(self.world, self.collector, names[key], pose, fov=fov, width=width,
                                                  height=height)

    def destroy_group(self) -> None:
        for sensor in self.sensors.values():
            try:
                sensor.destroy()
            except Exception:                                           # noqa: BLE001
                pass
        self.sensors = {}

    def spawn(self, blueprint: str, loc, yaw: float, role: str = "vehicle"):
        bp = self.world.get_blueprint_library().find(blueprint)
        actor = self.world.try_spawn_actor(bp, spatialtwin.Transform(loc, spatialtwin.Rotation(yaw=yaw)))
        if actor is None:
            raise RuntimeError(f"could not spawn {blueprint} at ({loc.x:.1f}, {loc.y:.1f}, {loc.z:.1f})")
        self.actors.append(actor)
        return actor

    def clear_actors(self) -> None:
        for actor in self.actors:
            try:
                actor.destroy()
            except Exception:                                           # noqa: BLE001
                pass
        self.actors = []

    def save(self, name: str, rec: dict) -> None:
        plane = rec["rgb"]["rgb"] if isinstance(rec["rgb"], dict) else rec["rgb"]       # a tick's record or a frame
        img = np.clip(plane[..., :3], 0, 255).astype(np.uint8)
        write_png(str(OUT / f"{name}.png"), img.shape[1], img.shape[0], np.ascontiguousarray(img).tobytes(), 3)


def street_frame(world_map):
    """(junction, north heading deg, avenue unit vector, street unit vector, base point) at W 120th & Amsterdam."""
    here = world_map.geolocation_to_location(40.80955, -73.95905)
    junction = world_map.get_junctions(center=here, radius=60)[0]
    arms = sorted(junction.arms, key=lambda arm: -arm.lanes)
    avenue = next((arm for arm in arms if arm.lanes >= 4), arms[0])
    north = avenue.heading if -90 < avenue.heading < 90 else ((avenue.heading + 180.0) % 360.0 - 180.0)
    u_ave = spatialtwin.Vector3D(math.cos(math.radians(north)), math.sin(math.radians(north)), 0.0)
    u_st = spatialtwin.Vector3D(-u_ave.y, u_ave.x, 0.0)
    return junction, north, u_ave, u_st, junction.location - u_ave * 42.0


# ---------------------------------------------------------------- section: lamps
def lamp_region(car, cam, width: int, height: int, fov: float, rear: bool, pad: int = 8):
    """[x, y, w, h] of a car's lamps seen from `cam`: the x range of its rear (or front) face, the y range of the whole box."""
    t = car.get_transform()
    verts = car.bounding_box.get_world_vertices(t)
    yaw = math.radians(t.rotation.yaw)
    along = [(v.x - t.location.x) * math.cos(yaw) + (v.y - t.location.y) * math.sin(yaw) for v in verts]
    order = np.argsort(along)
    face = order[:4] if rear else order[-4:]
    p_all = project_all(verts, cam, width, height, fov)
    p_face = project_all([verts[i] for i in face], cam, width, height, fov)
    if p_all is None or p_face is None:
        return None
    x0, x1 = p_face[:, 0].min() - pad, p_face[:, 0].max() + pad
    y0, y1 = p_all[:, 1].min() - pad, p_all[:, 1].max() + pad
    return [x0, y0, x1 - x0, y1 - y0]


# The lamp functions measured: their ATRK bit and the lens role (Lamps/<role> of the prototype) the camera reads them on.
REAR_FUNCS = {"brake": (LAMP_BITS["brake"], "Tail"), "tail": (LAMP_BITS["tail"], "Tail"),
              "blinkL": (LAMP_BITS["blinkL"], "BlinkerRL"), "blinkR": (LAMP_BITS["blinkR"], "BlinkerRR")}
FRONT_FUNCS = {"head": (LAMP_BITS["head"], "Head")}
LAMP_COLOUR = {"brake": "red", "tail": "red", "blinkL": "amber", "blinkR": "amber", "head": "white",
               "SirenRed": "red", "SirenBlue": "blue"}
SIREN_RED, SIREN_BLUE = 1 << 6, 1 << 7       # the pool's siren phase bits (writers.LAMP_SIREN_RED / LAMP_SIREN_BLUE)
HOLD = 8                                     # ticks of each timeline phase (off, on, off)
CAL = 12                                     # ticks a calibration holds a state; its last frame is the reference
CLOCK_TICKS = 27                             # the flashing blinker / siren series: 2 blinker, 3 siren periods at 20 Hz
MIN_LENS_PX = 8                              # a lens interior smaller than this is not measured


def crop_of(frame: np.ndarray, region) -> np.ndarray:
    x0, y0, x1, y1 = clip_region(region, frame.shape[1], frame.shape[0])
    return frame[y0:y1, x0:x1].astype(np.int16)


def save_sheet(name: str, crops: list, columns: int = 8) -> None:
    """The crops of consecutive ticks as one contact sheet (row-major), for looking at what a lamp does tick by tick."""
    h = max(c.shape[0] for c in crops)
    w = max(c.shape[1] for c in crops)
    rows = -(-len(crops) // columns)
    sheet = np.zeros((rows * h, columns * w, 3), np.uint8)
    for i, c in enumerate(crops):
        r, col = divmod(i, columns)
        sheet[r * h:r * h + c.shape[0], col * w:col * w + c.shape[1]] = np.clip(c, 0, 255).astype(np.uint8)
    write_png(str(OUT / f"{name}.png"), sheet.shape[1], sheet.shape[0], np.ascontiguousarray(sheet).tobytes(), 3)


def lit_series(frames: list, off: np.ndarray, on: np.ndarray, mask: np.ndarray) -> list[float]:
    """Per frame: the fraction of the steady-state change (held on minus all off, summed absolute RGB over the mask) the
    frame has made: 0 = the off reference, 1 = the on reference."""
    o = off[mask].astype(np.int64)
    full = float(np.abs(on[mask].astype(np.int64) - o).sum()) or 1.0
    return [float(np.abs(f[mask].astype(np.int64) - o).sum()) / full for f in frames]


def edge_lag(series: list, start: int, n: int, rising: bool, level: float = 0.5):
    """Ticks after `start` until the series has made `level` of the change (up to on, or down to off), or None."""
    for k in range(n):
        v = series[start + k]
        if (v >= level) if rising else (v <= 1.0 - level):
            return k
    return None


def colour_name(delta, night: bool = False) -> str:
    """The hue of a lens's added light (mean on-minus-off RGB over the lens): red, amber, white, blue or other.

    A lens interior near the tone curve's shoulder loses saturation (measured at night, Lamps3 s1: the amber blinker
    [94.5, 101.1, -2.3], the blue siren [87.9, 133.2, 145.8] against [102.3, 98.3, 1.4] and [57.0, 96.0, 134.8] by day),
    so at night amber is red and green within 25 % of each other with little blue (by day it keeps red >= green: the
    saturated hue is measured there, so the looser branch is not applied to it), and blue is the leading channel at least
    1.4x red and 1.05x green; white is every channel within 60 % of the top (the head lamp: [97.4, 97.9, 99.7])."""
    r, g, b = (max(float(v), 0.0) for v in delta)
    top = max(r, g, b, 1e-6)
    if b >= 1.4 * r and b >= 1.05 * g:
        return "blue"
    if min(r, g, b) >= 0.6 * top:
        return "white"
    if r >= 1.8 * g and r >= 1.8 * b:
        return "red"
    if b <= 0.3 * max(r, g) and (0.8 * g <= r <= 1.25 * g if night else g <= r <= 1.25 * g):
        return "amber"
    return "other"


def clock_mask(mask: int, t: float) -> int:
    """Unreal's M_client_lamp clock for an ATRK byte at state time `t` (make_materials.py LAMP_HLSL): blinkers lit while
    frac(t * 1.5) >= 0.5, the siren red while frac(t * 2.3) >= 0.5 and blue otherwise. The check's own reference for
    the pool's flashed byte."""
    if mask & (LAMP_BITS["blinkL"] | LAMP_BITS["blinkR"]) and (t * 1.5) % 1.0 < 0.5:
        mask &= ~(LAMP_BITS["blinkL"] | LAMP_BITS["blinkR"])
    if mask & LAMP_BITS["siren"]:
        mask = (mask & ~LAMP_BITS["siren"]) | (SIREN_RED if (t * 2.3) % 1.0 >= 0.5 else SIREN_BLUE)
    return mask


def lens_masks(cars, kinds, cam, width: int, height: int, fov: float, depth: np.ndarray, roles) -> list[dict]:
    """Per car {role: the lens interior}: the prototype's Lamps/<role> triangles at the car's pose, the pixels where they
    are the visible surface, eroded by 1 px (the lens without its rim, the body or road round it, or a lit neighbour)."""
    out = []
    for car, kind in zip(cars, kinds):
        t = car.get_transform()
        lamps = proto_root(kind).GetChild("Lamps")
        masks = {}
        for role in roles:
            prim = lamps.GetChild(role) if lamps else None
            tris = mesh_triangles(prim) if prim else np.zeros((0, 3, 3))
            masks[role] = visible_mask(proto_to_world(tris, t), cam, width, height, fov, depth)
        out.append(masks)
    return out


def rendered_lamps(renderer_log: Path | None) -> dict:
    """{capture frame: (state t, {actor id: the pool's lamp byte})} from the renderer log: the "lampstate" line of the
    state applied last before each capture ("m1capture"), i.e. what that capture's render was given."""
    import re

    time.sleep(2.0)                                                    # the docker log follower catches up
    out, last = {}, None
    text = renderer_log.read_text(errors="replace") if renderer_log is not None and renderer_log.exists() else ""
    for line in text.splitlines():
        m = re.search(r"lampstate frame=\d+ t=([\d.]+) (.*)$", line)
        if m:
            last = (float(m.group(1)), {int(a): int(b) for a, b in (p.split(":") for p in m.group(2).split())})
            continue
        m = re.search(r"m1capture frame=(\d+)", line)
        if m and last is not None:
            out[int(m.group(1))] = last
    return out


def run_lamp_stick(run: Run, kinds: list[str], cycles: int = 8, modes=("merged", "roles")) -> dict:
    """Diagnosis: do the lenses of re-used vehicle prims keep updating? Per lamp mode, `cycles` times: spawn the cars
    (the pool re-uses the freed prims), brake off -> on -> off, measure each car's Tail lens interior change, destroy;
    the weather alternates day / night between cycles (the night layer is a session sublayer: a stage-wide re-sync).
    A car whose lens moves less than a quarter of the median car's change is 'stuck'."""
    m = run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    offsets = [(i - (len(kinds) - 1) / 2.0) * 5.0 for i in range(len(kinds))]
    centre = _at(m, base, u_ave * 30.0, u_st * 0.0, base.z)
    cam = spatialtwin.Transform(spatialtwin.Location(centre.x - u_ave.x * 9.0, centre.y - u_ave.y * 9.0, centre.z + 2.0),
                                spatialtwin.Rotation(pitch=-8.0, yaw=north))
    run.spawn_group(cam, ("rgb", "depth"), fov=90.0)
    out: dict = {}
    for mode in modes:
        rows = []
        for cycle in range(cycles):
            run.world.set_weather(spatialtwin.WeatherParameters("night" if cycle % 2 else "day", 0.0))
            run.tick(2)
            cars = [run.spawn(f"vehicle.{k}", _at(m, base, u_ave * 30.0, u_st * off, base.z), north)
                    for k, off in zip(kinds, offsets)]
            ids = [c.id for c in cars]

            def ctl(mask):
                write_control({"lamp_mode": mode, "lamps": {str(i): mask for i in ids}, "flash": False,
                               "lampprims": True})

            ctl(0)
            run.tick(5)
            depth = run.tick(1, ("rgb", "depth"))["depth"]["depth"]
            masks = lens_masks(cars, kinds, cam, run.W, run.H, run.fov, depth, ["Tail"])
            off = rgb_of(run.tick(3))
            ctl(LAMP_BITS["brake"])
            on = rgb_of(run.tick(3))
            ctl(0)
            back = rgb_of(run.tick(3))
            d_on = [float(np.abs(on[mk["Tail"]] - off[mk["Tail"]]).sum(axis=1).mean()) if mk["Tail"].any() else 0.0
                    for mk in masks]
            d_back = [float(np.abs(back[mk["Tail"]] - off[mk["Tail"]]).sum(axis=1).mean()) if mk["Tail"].any() else 0.0
                      for mk in masks]
            rows.append({"ids": ids, "on": d_on, "back": d_back, "lens_px": [int(mk["Tail"].sum()) for mk in masks],
                         "frame_change": round(float(np.abs(on - off).sum(axis=2).mean()), 3),
                         "weather": "night" if cycle % 2 else "day"})
            run.clear_actors()
            write_control({"lamp_mode": mode})
            run.tick(2)
        ref = float(np.median([v for r in rows for v in r["on"]])) or 1.0
        stuck = [(ci, ids_i) for ci, r in enumerate(rows) for ids_i, v in zip(r["ids"], r["on"])
                 if v < 0.25 * float(np.median(r["on"] + [ref]))]
        out[mode] = {"rows": rows, "median_on": ref, "stuck": stuck}
        print(f"    lampstick {mode:7s}: lens px per car per cycle {[r['lens_px'] for r in rows]}; whole-frame on-change "
              f"{[r['frame_change'] for r in rows]}", flush=True)
        print(f"    lampstick {mode:7s}: median on-change {ref:.1f}; stuck (cycle, id) {stuck}; per cycle on-change "
              f"{[[round(v) for v in r['on']] for r in rows]}; back-to-off {[[round(v) for v in r['back']] for r in rows]}",
              flush=True)
        valid = all(min(r["lens_px"]) > 0 and r["frame_change"] > 0 for r in rows)
        run.check(f"lampstick {mode} [{LENS_VARIANT or 'writer default'}]: the frames are not black (every lens mask has pixels "
                  f"and the whole frame changes when the lamps toggle)", valid,
                  f"lens px min {min(min(r['lens_px']) for r in rows)}, whole-frame change min "
                  f"{min(r['frame_change'] for r in rows)}")
        run.check(f"lampstick {mode} [{LENS_VARIANT or 'writer default'}]: no car's lens stays static over {len(rows)} "
                  f"day/night cycles (none below a quarter of the cycle's median change)", valid and not stuck,
                  f"stuck (cycle, id) {stuck}" if valid else "invalid measurement")
    write_control({})
    run.world.set_weather(spatialtwin.WeatherParameters("day", 0.0))
    run.tick(2)
    run.destroy_group()
    (OUT / f"lampstick_{LENS_VARIANT or 'default'}.json").write_text(json.dumps(out, indent=1))
    return out


def run_lamps(run: Run, kinds: list[str], tag: str, extra: dict | None = None, rear_funcs: dict = REAR_FUNCS,
              front_funcs: dict = FRONT_FUNCS, sirens: bool = True, clocks: bool = True, sheets: bool = True,
              night: bool = False) -> dict:
    """Cars of `kinds` side by side, 5 m apart, drawn with every lamp off before anything is measured. Per camera (rear,
    front) the lens interiors come from the prototype geometry and the depth plane (`lens_masks`); per lamp function a
    calibration holds it on and off (`CAL` ticks) for the steady-state references, then a timeline off -> on -> off
    (`HOLD` ticks each) is captured tick by tick. The siren is calibrated in each phase (held by the control file), then
    the flashing blinker and the siren run on the pool's clock for `CLOCK_TICKS`. `extra` goes into every control write
    (the diagnosis's renderer settings). `tag` names the pass in the saved sheets; `night` is the night pass (colour_name's
    looser amber)."""
    extra = dict(extra or {})
    m = run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    n_cars = len(kinds)
    offsets = [(i - (n_cars - 1) / 2.0) * 5.0 for i in range(n_cars)]       # 5 m apart: no car in a neighbour's region
    forward = 30.0
    cars = [run.spawn(f"vehicle.{kind}", _at(m, base, u_ave * forward, u_st * off, base.z), north)
            for kind, off in zip(kinds, offsets)]
    ids = [c.id for c in cars]
    log(f"lamps      : {tag}: cars {ids} ({', '.join(kinds)})")
    centre = _at(m, base, u_ave * forward, u_st * 0.0, base.z)
    rear = spatialtwin.Transform(spatialtwin.Location(centre.x - u_ave.x * 9.0, centre.y - u_ave.y * 9.0, centre.z + 2.0),
                              spatialtwin.Rotation(pitch=-8.0, yaw=north))

    def ctl(mask: int, **kw) -> None:
        write_control({**extra, "lamps": {str(i): mask for i in ids}, "flash": False, **kw})

    def hold(mask: int, n: int, **kw) -> list[tuple[int, np.ndarray]]:
        """n ticks with lamp byte `mask`: (capture frame, RGB uint8) per tick."""
        ctl(mask, **kw)
        out = []
        for _ in range(n):
            rec = run.tick(1)
            out.append((int(rec["rgb"]["frame"]), np.clip(rgb_of(rec), 0, 255).astype(np.uint8)))
        return out

    result: dict = {"ids": ids, "kinds": kinds, "tag": tag, "extra": extra,
                    "cars": {str(i): {"kind": k} for i, k in zip(ids, kinds)}}
    parts = [("rear", rear, rear_funcs)] + ([("front", None, front_funcs)] if front_funcs else [])
    for part, cam, funcs in parts:
        rear_face = part == "rear"
        if cam is None:
            cam = spatialtwin.Transform(spatialtwin.Location(centre.x + u_ave.x * 9.0, centre.y + u_ave.y * 9.0, centre.z + 2.0),
                                     spatialtwin.Rotation(pitch=-8.0, yaw=north + 180.0))
        run.spawn_group(cam, ("rgb", "depth"), fov=90.0, width=1280, height=720)
        ctl(0)
        run.tick(5)                                                    # first draw: spawn, attach, compile
        depth = run.tick(1, ("rgb", "depth"))["depth"]["depth"]
        # the lenses from the cars' poses AFTER those ticks (the core settles a spawned vehicle onto the road)
        roles = sorted({role for _bit, role in funcs.values()} | ({"SirenRed", "SirenBlue"} if rear_face and sirens else set()))
        masks = lens_masks(cars, kinds, cam, run.W, run.H, run.fov, depth, roles)
        regions = [lamp_region(c, cam, run.W, run.H, run.fov, rear_face) for c in cars]
        if any(r is None for r in regions):
            raise RuntimeError(f"{part}: a car's lamp region is behind the camera")
        poses0 = [c.get_transform() for c in cars]
        offs = hold(0, HOLD)
        off = offs[-1][1]
        refs = {}
        for fname, (bit, _role) in funcs.items():
            refs[fname] = hold(bit, CAL)[-1][1]
            hold(0, CAL)
        if rear_face and sirens:
            for phase in ("red", "blue"):
                refs["Siren" + phase.title()] = hold(LAMP_BITS["siren"], CAL, siren=phase)[-1][1]
                hold(0, CAL)
        a_off, b_off = offs[-1][1].astype(np.int32), offs[-2][1].astype(np.int32)
        frame_diff = np.abs(a_off - b_off).sum(axis=2)
        result.setdefault("frame_noise", {})[part] = {"mean_abs_rgb": round(float(frame_diff.mean()) / 3.0, 3),
                                                      "px_changed": int((frame_diff > DIFF_THRESHOLD).sum())}
        for i in range(n_cars):
            car = result["cars"][str(ids[i])]
            union = np.zeros(off.shape[:2], bool)
            for mk in masks[i].values():
                union |= mk
            car.setdefault("noise", {})[part] = int(((np.abs(offs[-1][1].astype(np.int32) - offs[-2][1]).sum(axis=2)
                                                       > DIFF_THRESHOLD) & union).sum())
            for role in roles:
                if not role.startswith("Siren"):
                    continue
                mk = masks[i][role]
                delta = (refs[role][mk].astype(np.float64) - off[mk]).mean(axis=0) if mk.any() else np.zeros(3)
                car[f"cal:{role}"] = {"lens_px": int(mk.sum()), "delta_rgb": [round(float(v), 1) for v in delta],
                                      "colour": colour_name(delta, night)}
        for fname, (bit, role) in funcs.items():
            tl = hold(0, HOLD) + hold(bit, HOLD) + hold(0, HOLD)
            frames = [f for _fr, f in tl]
            for i in range(n_cars):
                mk = masks[i][role]
                s = lit_series(frames, off, refs[fname], mk)
                delta = (refs[fname][mk].astype(np.float64) - off[mk]).mean(axis=0) if mk.any() else np.zeros(3)
                result["cars"][str(ids[i])][f"{part}:{fname}"] = {
                    "lens_px": int(mk.sum()), "series": [round(v, 3) for v in s], "frames": [fr for fr, _f in tl],
                    "lag_on": edge_lag(s, HOLD, HOLD, True), "lag_off": edge_lag(s, 2 * HOLD, HOLD, False),
                    "lag90_on": edge_lag(s, HOLD, HOLD, True, 0.9), "lag90_off": edge_lag(s, 2 * HOLD, HOLD, False, 0.9),
                    "steady_on": s[2 * HOLD - 1], "steady_off": s[-1],
                    "delta_rgb": [round(float(v), 1) for v in delta], "colour": colour_name(delta, night)}
                if sheets and fname in ("brake", "head"):
                    save_sheet(f"lamps_{tag}_{ids[i]}_{fname}", [crop_of(f, regions[i]) for f in frames])
        if rear_face and clocks:
            flashing = hold(LAMP_BITS["blinkL"], CLOCK_TICKS, flash=True)
            hold(0, 2)
            siren = hold(LAMP_BITS["siren"], CLOCK_TICKS)
            hold(0, 2)
            for i in range(n_cars):
                car = result["cars"][str(ids[i])]
                car["clock:blinkL"] = {"frames": [fr for fr, _f in flashing], "series": [round(v, 3) for v in lit_series(
                    [f for _fr, f in flashing], off, refs["blinkL"], masks[i]["BlinkerRL"])]}
                if sirens:
                    car["clock:siren"] = {"frames": [fr for fr, _f in siren]}
                    for role in ("SirenRed", "SirenBlue"):
                        car["clock:siren"][role] = [round(v, 3) for v in lit_series(
                            [f for _fr, f in siren], off, refs[role], masks[i][role])]
                if sheets:
                    save_sheet(f"lamps_{tag}_{ids[i]}_siren", [crop_of(f, regions[i]) for _fr, f in siren], columns=9)
                    save_sheet(f"lamps_{tag}_{ids[i]}_blink", [crop_of(f, regions[i]) for _fr, f in flashing],
                               columns=9)
        if sheets:
            every = sum(b for b, _r in funcs.values()) | (LAMP_BITS["siren"] if rear_face and sirens else 0)
            lit = hold(every, 4)
            save_sheet(f"lamps_{tag}_{part}_off_vs_lit",
                       [c for i in range(n_cars) for c in (crop_of(off, regions[i]), crop_of(lit[-1][1], regions[i]))],
                       columns=2)
            hold(0, 2)
        drift = max(math.dist((a.location.x, a.location.y, a.location.z), (b.location.x, b.location.y, b.location.z))
                    for a, b in zip(poses0, [c.get_transform() for c in cars]))
        result[f"drift_m_{part}"] = drift
        if sheets:
            view = off.copy()                                          # the lens interiors the numbers were read on
            tint = {"Tail": (255, 0, 255), "BlinkerRL": (0, 255, 255), "BlinkerRR": (0, 255, 0), "Head": (255, 255, 0),
                    "SirenRed": (255, 128, 0), "SirenBlue": (0, 128, 255)}
            for i in range(n_cars):
                for role, mk in masks[i].items():
                    view[mk] = tint.get(role, (255, 255, 255))
            run.save(f"lamps_{tag}_{part}_view", {"rgb": view})
        run.destroy_group()
    run.clear_actors()
    write_control({})
    used = {fr for car in result["cars"].values() for row in car.values() if isinstance(row, dict)
            for fr in row.get("frames", ())}
    result["rendered"] = {str(fr): v for fr, v in rendered_lamps(getattr(run, "renderer_log", None)).items() if fr in used}
    steps = [s for fr, s in capture_steps(getattr(run, "renderer_log", None)).items() if fr in used]
    result["step_ms"] = float(np.median(steps)) if steps else None
    return result


def capture_steps(renderer_log: Path | None) -> dict:
    """{capture frame: the render step's ms} from the renderer log's "m1capture" lines."""
    import re

    text = renderer_log.read_text(errors="replace") if renderer_log is not None and renderer_log.exists() else ""
    return {int(f): float(s) for f, s in re.findall(r"m1capture frame=(\d+) .*? step=([\d.]+)", text)}


def state_lag(res: dict, rid: str, row: dict, bit: int, rising: bool):
    """Ticks after the edge's control write until the state the capture rendered carries the edge (the renderer log's
    pool byte before each capture): the part of a measured lag that is not the image's."""
    frames = row["frames"][HOLD:2 * HOLD] if rising else row["frames"][2 * HOLD:]
    for k, fr in enumerate(frames):
        state = res["rendered"].get(str(fr))
        if state is None:
            return None
        if bool(state[1].get(int(rid), 0) & bit) == rising:
            return k
    return None


def clock_match(res: dict, rid: str, frames: list, measured: list, expect, atrk: int) -> tuple[int, int, int]:
    """(ticks whose measured lens state equals `expect(the pool's byte)`, ticks with a logged state, ticks whose pool
    byte equals `clock_mask(atrk, state t)`) over a clock series."""
    match = known = on_clock = 0
    for fr, got in zip(frames, measured):
        state = res["rendered"].get(str(fr))
        if state is None:
            continue
        t, masks = state
        byte = masks.get(int(rid), 0)
        known += 1
        match += int(got == expect(byte))
        on_clock += int(clock_mask(atrk, t) == byte)
    return match, known, on_clock


def judge_lamps(run: Run, res: dict, max_lag: int = 2) -> bool:
    """PASS/FAIL per car: every lamp function moves its lens interior past half of the steady-state change within
    `max_lag` ticks of the edge, on and off, settles (>= 0.8 on, <= 0.2 off) in the role's colour; on the pool's clock
    the flashing blinker and the siren show, tick by tick, the state the clock gives that tick (both phases seen)."""
    tag = res["tag"]
    drift = max(res.get("drift_m_rear", 0.0), res.get("drift_m_front", 0.0))
    run.check(f"lamps ({tag}): the cars stood still while measured (the lens regions stay valid)", drift < 0.05,
              f"max drift {drift:.3f} m")
    ok_run = True
    for rid, car in res["cars"].items():
        parts = []
        ok_all = True
        for key, row in car.items():
            if not isinstance(row, dict) or key.split(":")[0] not in ("rear", "front"):
                continue
            fname = key.split(":")[1]
            bit = (REAR_FUNCS | FRONT_FUNCS)[fname][0]
            good = (row["lens_px"] >= MIN_LENS_PX and row["lag_on"] is not None and row["lag_on"] <= max_lag
                    and row["lag_off"] is not None and row["lag_off"] <= max_lag
                    and row["steady_on"] >= 0.8 and row["steady_off"] <= 0.2 and row["colour"] == LAMP_COLOUR[fname])
            ok_all &= good
            parts.append(f"{key} lens {row['lens_px']} px lag on/off {row['lag_on']}/{row['lag_off']} (90 %: "
                         f"{row['lag90_on']}/{row['lag90_off']}; state {state_lag(res, rid, row, bit, True)}/"
                         f"{state_lag(res, rid, row, bit, False)}) steady {row['steady_on']:.2f}/{row['steady_off']:.2f} "
                         f"{row['colour']} {row['delta_rgb']}{'' if good else ' NO'}")
        for role in ("SirenRed", "SirenBlue"):
            cal = car.get(f"cal:{role}")
            if cal is None:
                continue
            good = cal["lens_px"] >= MIN_LENS_PX and cal["colour"] == LAMP_COLOUR[role]
            ok_all &= good
            parts.append(f"{role} lens {cal['lens_px']} px {cal['colour']} {cal['delta_rgb']}{'' if good else ' NO'}")
        bl = car.get("clock:blinkL")
        if bl is not None:
            lit = [v >= 0.5 for v in bl["series"]]
            match, known, on_clock = clock_match(res, rid, bl["frames"], lit,
                                                 lambda byte: bool(byte & LAMP_BITS["blinkL"]), LAMP_BITS["blinkL"])
            n_lit = sum(lit)
            good = known == len(lit) and match == known and on_clock == known and n_lit >= 4 and len(lit) - n_lit >= 4
            ok_all &= good
            parts.append(f"flashing blinker: lens state = clock state on {match}/{known} ticks (pool byte = clock "
                         f"{on_clock}/{known}), lit/dark {n_lit}/{len(lit) - n_lit} "
                         f"{''.join('1' if v else '0' for v in lit)}{'' if good else ' NO'}")
        sr = car.get("clock:siren")
        if sr is not None:
            got = ["red" if r >= 0.5 > b else "blue" if b >= 0.5 > r else "both" if r >= 0.5 else "none"
                   for r, b in zip(sr["SirenRed"], sr["SirenBlue"])]
            match, known, on_clock = clock_match(
                res, rid, sr["frames"], got,
                lambda byte: "red" if byte & SIREN_RED else "blue" if byte & SIREN_BLUE else "none", LAMP_BITS["siren"])
            n_red, n_blue = got.count("red"), got.count("blue")
            good = known == len(got) and match == known and on_clock == known and n_red >= 3 and n_blue >= 3
            ok_all &= good
            parts.append(f"siren: lens phase = clock phase on {match}/{known} ticks (pool byte = clock {on_clock}/"
                         f"{known}), red/blue {n_red}/{n_blue} {''.join(g[0] for g in got)}{'' if good else ' NO'}")
        ok_run &= ok_all
        print(f"    car {rid} [{car['kind']}] noise {car.get('noise')}:", flush=True)
        for p in parts:
            print(f"      {p}", flush=True)
        run.check(f"lamps ({tag}): car {rid} ({car['kind']}): brake, tail, each blinker and head move their lens "
                  f"interior past half the steady change within {max_lag} ticks on and off, in the role's colour; the "
                  f"flashing blinker and the siren show the clock's state on every tick",
                  ok_all, "; ".join(parts)[:1600])
    return ok_run


# ---------------------------------------------------------------- section: lampcost (rows 20, 21: per-tick cost)
def run_lamp_cost(run: Run, renderer_log: Path, n_vehicles: int = 100, ticks: int = 20) -> dict:
    """The lamp path's per-tick cost with ~100 vehicles: `n_vehicles` API vehicles of mixed kinds parked on the spawn
    points around the junction (all in the frame block), every one given the same lamp byte, held steady for `ticks`
    ticks, then toggled between all-off and every lamp on (brake, blinkers, tail, head, siren) on every tick, the worst
    case. The renderer logs the pool's lamp phase per state ("lampcost" lines) and each capture's render step; the check
    reads the per-tick wall time beside them."""
    import re

    m = run.map
    junction, north, _u_ave, _u_st, base = street_frame(m)
    pose = spatialtwin.Transform(spatialtwin.Location(base.x, base.y, base.z + 40.0), spatialtwin.Rotation(pitch=-50.0, yaw=north))
    run.spawn_group(pose, ("rgb",), fov=90.0)
    lib = run.world.get_blueprint_library()
    bps = []
    for kind in ("police", "suv", "taxi", "lincoln", "van", "impala", "mini", "model3", "charger", "taxi2"):
        try:
            bps.append(lib.find(f"vehicle.{kind}"))
        except KeyError:
            pass                                          # a fleet kind the core's library does not list
    for k, point in enumerate(m.get_spawn_points(center=junction.location, radius=300.0, spacing=9.0)):
        if len(run.actors) >= n_vehicles:
            break
        actor = run.world.try_spawn_actor(bps[k % len(bps)], point)
        if actor is not None:
            run.actors.append(actor)
    log(f"lampcost   : {len(run.actors)} API vehicles spawned")
    write_control({})
    run.tick(10)

    def phase(masks: list[int], mode: str | None = None) -> tuple[list[float], list[tuple], list[float]]:
        mark = renderer_log.stat().st_size if renderer_log.exists() else 0
        times = []
        for mask in masks:
            write_control({"lamps_all": mask, "flash": False, **({"lamp_mode": mode} if mode else {})})
            t0 = time.monotonic()
            run.tick(1)
            times.append(time.monotonic() - t0)
        time.sleep(2.0)                                           # the docker log follower catches up
        text = renderer_log.read_bytes()[mark:].decode(errors="replace") if renderer_log.exists() else ""
        # block vehicles, active, vehicles written, lamp phase ms, its writes ms, its change-notice ms, USD attribute writes
        rows = [tuple(float(v or "nan") for v in r) for r in re.findall(
            r"lampcost block_vehicles=(\d+) active=(\d+) lamp_writes=(\d+) lamps_ms=([\d.]+)"
            r"(?: set_ms=([\d.]+) notice_ms=([\d.]+) usd_writes=(\d+))?", text)]
        steps = [float(v) for v in re.findall(r"m1capture frame=\d+ .*? step=([\d.]+)", text)]
        return times, rows, steps

    every = sum(b for b, _r in REAR_FUNCS.values()) | LAMP_BITS["head"] | LAMP_BITS["siren"]
    phases = {"steady": [LAMP_BITS["tail"]] * ticks,
              "toggle": [every if k % 2 else 0 for k in range(ticks)],
              "brake": [LAMP_BITS["brake"] if k % 2 else 0 for k in range(ticks)]}       # one role (Tail) per vehicle
    got = {name: phase(masks) for name, masks in phases.items()}
    for mode in ("roles", "merged_flat"):                      # the other lamp writer modes, toggling (reported only)
        got[f"toggle_{mode}"] = phase(phases["toggle"], mode)
    write_control({})
    run.clear_actors()
    run.destroy_group()

    def med(values):
        values = [v for v in values if v == v]
        return float(np.median(values)) if len(values) else float("nan")

    note: dict = {}
    for name, (times, rows, steps) in got.items():
        note[name] = {"block": med([r[0] for r in rows]), "vehicles_written": med([r[2] for r in rows]),
                      "lamps_ms": med([r[3] for r in rows]), "set_ms": med([r[4] for r in rows]),
                      "notice_ms": med([r[5] for r in rows]), "usd_writes": med([r[6] for r in rows]),
                      "step_ms": med(steps), "tick_ms": med(times) * 1000.0, "states": len(rows)}
    run.notes["lampcost"] = note
    t, s = note["toggle"], note["steady"]
    for name, n in note.items():
        print(f"    lampcost {name:6s}: {n['block']:.0f} block vehicles, {n['vehicles_written']:.0f} written, "
              f"{n['usd_writes']:.0f} USD attribute writes; lamp phase p50 {n['lamps_ms']:.2f} ms (writes "
              f"{n['set_ms']:.2f} + change notice {n['notice_ms']:.2f}); render step p50 {n['step_ms']:.0f} ms; tick "
              f"{n['tick_ms']:.0f} ms ({n['states']} states)", flush=True)
    detail = (f"{t['block']:.0f} vehicles in the frame block, {t['vehicles_written']:.0f} vehicles' lamps written per "
              f"state ({t['usd_writes']:.0f} USD attribute writes), lamp phase p50 {t['lamps_ms']:.2f} ms toggling "
              f"(writes {t['set_ms']:.2f} + change notice {t['notice_ms']:.2f}) vs {s['lamps_ms']:.2f} ms steady; "
              f"render step p50 {t['step_ms']:.0f} vs {s['step_ms']:.0f} ms; tick wall time p50 {t['tick_ms']:.0f} vs "
              f"{s['tick_ms']:.0f} ms ({t['states']}/{s['states']} states logged)")
    run.check(f"lampcost: every lamp of ~{n_vehicles} vehicles changing on every tick costs the pool's lamp phase "
              f"<= 10 ms per tick (p50)",
              t["block"] >= 0.8 * n_vehicles and t["vehicles_written"] >= 0.8 * t["block"] and t["lamps_ms"] <= 10.0,
              detail)
    return note


# ---------------------------------------------------------------- section: lampaa (rows 20, 21: the default renderer's AA)
# The anti-aliasing ops a renderer could run (kit_host.AA_OPS), set live through the control file (kit_parity_host `aa`):
# FXAA (spatial only, the default since Lamps3), AA off, the legacy TAA, Kit's own former default (op 3, the DLSS family,
# limitedOps on), the same with the DLSS history reset forced every frame, and native DLAA.
AA_CONDITIONS = {
    "fxaa": {"aa": {"op": 2}},
    "off": {"aa": {"op": 0}},
    "taa": {"aa": {"op": 1}},
    "dlss": {"aa": {"op": 3}},
    "dlssreset": {"aa": {"op": 3}, "rtx": {"/rtx-transient/post/dlss/forceParamReset": True}},
    "dlaa": {"aa": {"op": 4}},
    "fxaa_roles": {"aa": {"op": 2}, "lamp_mode": "roles"},        # the per-role lens meshes (the former writer path)
}
AA_NIGHT = ("fxaa", "off", "dlss")


def run_lamp_aa(run: Run, kinds: list[str], only: list[str] | None = None) -> dict:
    """Per AA condition (day, and night for AA_NIGHT): the brake and left-blinker timelines on the lens interior (lag to
    50 % and 90 % of the steady change, on and off), the full-frame RGB noise between two still frames (mean absolute
    difference per channel, pixels changed by more than DIFF_THRESHOLD) and the render step p50."""
    funcs = {k: REAR_FUNCS[k] for k in ("brake", "blinkL")}
    out: dict = {}
    for tag in ("day", "night"):
        run.world.set_weather(spatialtwin.WeatherParameters(tag, 0.0))
        for _ in range(3):
            run.world.tick()
        for name in (AA_CONDITIONS if tag == "day" else AA_NIGHT):
            if only and name not in only:
                continue
            res = run_lamps(run, kinds, f"aa_{tag}_{name}", extra={**AA_CONDITIONS[name], "lampprims": True},
                            rear_funcs=funcs, front_funcs={},
                            sirens=False, clocks=False, sheets=False, night=tag == "night")
            (OUT / f"lampaa_{tag}_{name}.json").write_text(json.dumps(res, default=str))
            lags = []
            for rid, car in res["cars"].items():
                for fname in funcs:
                    row = car.get(f"rear:{fname}")
                    if row is not None:
                        lags.append((row["lag_on"], row["lag_off"], row["lag90_on"], row["lag90_off"]))

            def worst(k):
                vals = [lag[k] for lag in lags]
                return None if any(v is None for v in vals) or not vals else max(vals)

            noise = res["frame_noise"]["rear"]
            out[f"{tag}/{name}"] = {"lag50": (worst(0), worst(1)), "lag90": (worst(2), worst(3)), "noise": noise,
                                    "step_ms": res["step_ms"]}
            print(f"    lampaa {tag:5s} {name:8s}: worst lag50 on/off {worst(0)}/{worst(1)}, lag90 {worst(2)}/{worst(3)} "
                  f"(None = never within {HOLD}); per car/function {lags}; still-frame noise "
                  f"{noise['mean_abs_rgb']:.3f}/255 mean, {noise['px_changed']} px > {DIFF_THRESHOLD}; render step p50 "
                  f"{res['step_ms']} ms", flush=True)
    write_control({})
    run.world.set_weather(spatialtwin.WeatherParameters("day", 0.0))
    for _ in range(3):
        run.world.tick()
    run.notes["lampaa"] = out
    (OUT / "lampaa.json").write_text(json.dumps(out, indent=1, default=str))
    return out


# ---------------------------------------------------------------- section: glassev (row 68: the glass and the exposure)
GLASS_VARIANTS = {                                     # in capture order; each pair brackets the scene's drift
    "fixed": {"variant": "fixed"},                     # the override as drawn (the window-capped lamp covers)
    "own": {"variant": "own"},                         # the prototypes' own glass (check_m3 --no-glass)
    "fixed2": {"variant": "fixed"},
    "own2": {"variant": "own"},
    "fixed_rough": {"variant": "fixed", "inputs": {"roughness": 0.3}},
    "fixed_ior": {"variant": "fixed", "inputs": {"ior": 1.25}},
}


def luma709(rgb: np.ndarray) -> np.ndarray:
    """Rec.709 luma of sRGB bytes, as the exposure meter computes it (env.luma_histogram), per pixel."""
    rgb = np.clip(rgb[..., :3], 0, 255).astype(np.uint16)
    return np.minimum(255, (rgb[..., 0] * 54 + rgb[..., 1] * 183 + rgb[..., 2] * 19) >> 8)


def run_glass_exposure(run: Run) -> dict:
    """check_m3's avenue view (its camera pose and its three API vehicles: taxi, lincoln, mini) with the glass variants
    swapped live on every pooled vehicle (kit_parity_host `glass`): per variant the auto-exposed camera's settled EV and
    median luma (check_m3's "two_cameras lit EV"), and on a manual-exposure camera (compensation 0) the lit-surface mask
    (8 <= Y <= 240, check_m3's mask_px on one frame) and the mean luma where the variants' glass differs."""
    world, m = run.world, run.map
    junction, north, u_ave, u_st, _base = street_frame(m)
    base = junction.location - u_ave * 34.0
    pose = spatialtwin.Transform(spatialtwin.Location(base.x, base.y, base.z + 5.0), spatialtwin.Rotation(pitch=-6.0, yaw=north))
    for name, d, off in (("taxi", 12.0, -2.2), ("lincoln", 20.0, 2.2), ("mini", 28.0, -1.0)):
        run.spawn(f"vehicle.{name}", _at(m, base, u_ave * d, u_st * off, base.z), north)
    run.spawn_group(pose, ("rgb",), fov=90.0)                             # manual exposure, compensation 0
    # the auto camera 1 cm higher: a group is (pose, fov, size), so it meters on its own (check_m3's two_cameras lit)
    auto_pose = spatialtwin.Transform(spatialtwin.Location(base.x, base.y, base.z + 5.01),
                                      spatialtwin.Rotation(pitch=-6.0, yaw=north))
    bp = world.get_blueprint_library().find("sensor.camera.rgb")
    for key, value in (("image_size_x", 1280), ("image_size_y", 720), ("fov", 90.0), ("exposure_mode", "auto")):
        bp.set_attribute(key, value)
    auto = world.spawn_actor(bp, auto_pose)
    auto.listen(run.collector)
    run.sensors["auto"] = auto
    world.set_weather(spatialtwin.WeatherParameters("day", 0.0))
    run.tick(20, ("rgb", "auto"))                                         # the preset and the meter settle first
    stats: dict = {}
    frames: dict = {}
    try:
        for name, variant in GLASS_VARIANTS.items():
            write_control({"glass": variant})
            run.tick(14, ("rgb", "auto"))                                 # the meter settles (<= 2 EV per tick)
            evs, meds = [], []
            for _ in range(3):
                rec = run.tick(1, ("rgb", "auto"))
                t = _renderer_timing(world, int(auto.id)) or {}
                evs.append(t.get("exposure_ev"))
                meds.append(float(np.median(luma709(rec["auto"]["rgb"]))))
            manual = np.clip(rec["rgb"]["rgb"][..., :3], 0, 255).astype(np.uint8)
            y = luma709(manual)
            frames[name] = manual
            run.save(f"glassev_{name}", {"rgb": manual})
            run.save(f"glassev_{name}_auto", rec["auto"])
            known = [float(v) for v in evs if v is not None]
            stats[name] = {"ev": float(np.median(known)) if known else None, "evs": evs,
                           "auto_median": float(np.median(meds)), "mask_px": int(((y >= 8) & (y <= 240)).sum()),
                           "manual_mean": float(y.mean())}
    finally:
        write_control({})
        run.destroy_group()
        run.clear_actors()
    ref = frames["own"].astype(np.int32)
    for name, f in frames.items():
        changed = np.abs(f.astype(np.int32) - ref).sum(axis=2) > DIFF_THRESHOLD
        stats[name]["changed_px"] = int(changed.sum())
        stats[name]["changed_mean_luma"] = float(luma709(f)[changed].mean()) if changed.any() else None
        stats[name]["own_luma_there"] = float(luma709(frames["own"])[changed].mean()) if changed.any() else None
    for name, s in stats.items():
        ev = "None" if s["ev"] is None else f"{s['ev']:.3f}"
        print(f"    glassev {name:11s}: auto EV {ev} {s['evs']} median {s['auto_median']:.1f}; manual lit mask "
              f"{s['mask_px']} px, mean luma {s['manual_mean']:.2f}; differs from 'own' on {s['changed_px']} px (luma "
              f"{s['changed_mean_luma']} vs own {s['own_luma_there']})", flush=True)
    sheet = [crop_of(frames[n], [0, 0, 1280, 720])[::2, ::2] for n in GLASS_VARIANTS]
    save_sheet("glassev_sheet", sheet, columns=3)
    run.notes["glassev"] = stats
    (OUT / "glassev.json").write_text(json.dumps(stats, indent=1))
    pairs = [("fixed", "own"), ("fixed2", "own2")]
    if any(stats[a]["ev"] is None or stats[b]["ev"] is None for a, b in pairs):
        run.check("glassev: the auto camera reported its EV", False, json.dumps({k: v["evs"] for k, v in stats.items()}))
        return stats
    d_ev = [stats[a]["ev"] - stats[b]["ev"] for a, b in pairs]
    d_px = [stats[a]["mask_px"] - stats[b]["mask_px"] for a, b in pairs]
    floor_ev = max(abs(stats["own2"]["ev"] - stats["own"]["ev"]), abs(stats["fixed2"]["ev"] - stats["fixed"]["ev"]))
    floor_px = max(abs(stats["own2"]["mask_px"] - stats["own"]["mask_px"]),
                   abs(stats["fixed2"]["mask_px"] - stats["fixed"]["mask_px"]))
    own_px = stats["own"]["mask_px"]
    run.check("glassev: the override glass leaves check_m3's avenue view exposure as the prototypes' own glass does "
              "(per adjacent override/own pair: auto EV within max(0.1, 2 x the repeat floor), lit mask within "
              "max(1 %, 2 x the repeat floor))",
              all(abs(d) <= max(0.1, 2.0 * floor_ev) for d in d_ev)
              and all(abs(d) <= max(0.01 * own_px, 2.0 * floor_px) for d in d_px),
              f"EV override-own {[round(d, 3) for d in d_ev]} (repeat floor {floor_ev:.3f}; "
              + ", ".join(f"{k} {v['ev']:.3f}" for k, v in stats.items())
              + f"); lit mask override-own {d_px} px (floor {floor_px}; own {own_px})")
    return stats


def _renderer_timing(world, sensor_id: int) -> dict | None:
    """The renderer timing block of the capture group holding `sensor_id` (the last tick's)."""
    timing = (getattr(world, "last_tick", None) or {}).get("timing") or {}
    for entry in timing.get("sensors") or ():
        if sensor_id in {int(s) for s in (entry.get("sensors") or ())}:
            return entry.get("renderer") or {}
    return None


# ---------------------------------------------------------------- section: trains
def run_trains(run: Run) -> None:
    world, m = run.world, run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    cam_loc = spatialtwin.Location(base.x, base.y, base.z + 18.0)
    pose = spatialtwin.Transform(cam_loc, spatialtwin.Rotation(pitch=-40.0, yaw=north))
    run.spawn_group(pose, ("rgb", "semantic", "instance", "depth"), fov=90.0)
    kinds = [0, 1, 2]
    centres = []
    for k, d in zip(kinds, (20.0, 38.0, 56.0)):
        centres.append(_at(m, base, u_ave * d, u_st * 2.0, base.z))

    def train_rows(shift: float, ids=(7001, 7002, 7003)):
        rows = []
        for k, c, tid in zip(kinds, centres, ids):
            x, y, z = c.x + u_ave.x * shift, c.y + u_ave.y * shift, c.z
            tx, ty, tz = x, z, -y                                       # API -> tile frame
            rows.append({"id": tid, "x": tx, "y": ty, "z": tz, "yaw": math.radians(north),
                         "kind": k, "flags": 1 if k == 1 else 0})
        return rows

    sids = ("rgb", "semantic", "instance", "depth")
    write_control({"trains": []})
    run.tick(4, sids)
    a = run.tick(1, sids)
    b = run.tick(1, sids)
    run.save("trains_base", a)
    base_rgb = rgb_of(a)
    noise = int((diff_map(base_rgb, rgb_of(b)) > DIFF_THRESHOLD).sum())
    base_rows = len(a["instance"]["labels"])
    write_control({"trains": train_rows(0.0)})
    run.tick(2, sids)
    t0 = run.tick(1, sids)
    run.save("trains_drawn", t0)
    rgb0 = rgb_of(t0)
    changed = diff_map(rgb0, base_rgb) > DIFF_THRESHOLD
    W, H = run.W, run.H
    base_depth, drawn_depth = a["depth"]["depth"], t0["depth"]["depth"]
    hull_union = np.zeros((H, W), bool)
    drawn_union = np.zeros((H, W), bool)
    overlay = np.clip(rgb0, 0, 255).astype(np.uint8)
    cars, ok_cars = [], True
    boxes = [box_corners_api(c, north, TRAIN_BOX[0], TRAIN_BOX[1], TRAIN_BOX[2], TRAIN_LIFT) for c in centres]
    boxes = [b for b in boxes if project_all(b, pose, W, H, run.fov) is not None]
    if len(boxes) < len(centres):
        ok_cars = False
        cars.append(f"{len(centres) - len(boxes)} car(s) behind the camera")
    surfaces = [box_surface_depth(b, pose, W, H, run.fov) for b in boxes]
    # The cars stand in a line 2.5 m apart: from 18 m up the nearer car's roof hides the next car's rear end. A pixel
    # where another car's box surface lies in front of this one is that car's, not this one's (measured: the far cars'
    # misses were 5-7 m nearer than their own surface, exactly the neighbour's box: trains_coverage.png).
    for k, (corners, surface) in enumerate(zip(boxes, surfaces)):
        pts = project_all(corners, pose, W, H, run.fov)
        hm = polygon_mask(pts, W, H)
        hull_union |= hm
        hp = hull(pts)
        area = 0.5 * abs(float(np.dot(hp[:, 0], np.roll(hp[:, 1], 1)) - np.dot(hp[:, 1], np.roll(hp[:, 0], 1))))
        others = np.min(np.stack([s for j, s in enumerate(surfaces) if j != k]), axis=0) if len(surfaces) > 1 \
            else np.full((H, W), np.inf)
        hit = np.isfinite(surface)
        front = (base_depth > surface + 0.3) & ~(others < surface - 0.3)
        clear = erode(hit & front, 1)                              # nothing in front of the box (silhouette off)
        occluded = hit & ~front
        tol = 0.15 + 0.01 * surface
        err = drawn_depth - surface
        drawn = clear & (np.abs(err) < tol)
        drawn_union |= drawn
        overlay[clear & drawn] = (0, 200, 0)
        overlay[clear & ~drawn & (err < 0)] = (255, 0, 0)               # something nearer than the box surface
        overlay[clear & ~drawn & (err >= 0)] = (255, 0, 255)            # the box missing: the view goes past it
        overlay[occluded] = (0, 0, 255)
        cov = float(drawn.sum()) / max(1, int(clear.sum()))
        ok_cars &= clear.sum() >= 500 and cov >= 0.95
        e = err[clear] if clear.any() else np.zeros(1)
        cars.append(f"{cov:.3f} of {int(clear.sum())} unoccluded px (depth minus box surface p10/p50/p90 "
                    f"{np.percentile(e, 10):.2f}/{np.percentile(e, 50):.2f}/{np.percentile(e, 90):.2f} m; "
                    f"{occluded.sum() / max(1, hit.sum()) * 100:.0f} % of the box behind scenery, "
                    f"{max(0.0, 1 - hit.sum() / max(area, 1.0)) * 100:.0f} % out of frame; "
                    f"rgb-changed {float((hm & changed).sum()) / max(1, int(hm.sum())):.2f} of the hull)")
    run.save("trains_coverage", {"rgb": overlay})     # green box depth, red nearer, magenta past it, blue behind scenery
    np.savez_compressed(OUT / "trains_depth.npz", base=base_depth, drawn=drawn_depth,
                        surface=np.stack(surfaces) if surfaces else np.zeros(0))
    run.check("trains: the cars draw their boxes (where no scenery of the empty frame lies in front of the projected 15.5 "
              "x 2.6 x 3.6 m box, the depth plane is the box's surface, ray-cast per pixel)",
              ok_cars and len(cars) == 3,
              f"per car {'; '.join(cars)}; changed rgb px {int(changed.sum())} (noise {noise})")
    sem = t0["semantic"]["sem"]
    ids_plane = t0["instance"]["ids"]
    sel = drawn_union
    sem_zero = float((sem[sel] == 0).mean()) if sel.any() else 0.0
    inst_zero = float((ids_plane[sel] == 0).mean()) if sel.any() else 0.0
    rows_now = len(t0["instance"]["labels"])
    run.check("trains: class 0, instance id 0 and no label row on the drawn cars (as Unreal)",
              sel.sum() > 1000 and sem_zero >= 0.97 and inst_zero >= 0.99 and rows_now == base_rows,
              f"{int(sel.sum())} car px: class 0 {sem_zero * 100:.1f} %, instance id 0 {inst_zero * 100:.1f} %; "
              f"label rows {base_rows} -> {rows_now}")
    write_control({"trains": train_rows(8.0)})
    run.tick(1, sids)
    t1 = run.tick(1, sids)
    moved = diff_map(rgb_of(t1), rgb0) > DIFF_THRESHOLD
    run.check("trains: a car that moves between states moves its pixels (pose refresh after the first draw)",
              int(moved.sum()) > 1500, f"{int(moved.sum())} px changed between the two states (cars 8 m further on)")
    write_control({"trains": []})
    run.tick(4, sids)
    t2 = run.tick(1, sids)
    gone = int((diff_map(rgb_of(t2), base_rgb) > DIFF_THRESHOLD).sum())
    sem_changed = t2["semantic"]["sem"] != a["semantic"]["sem"]
    depth_changed = np.abs(t2["depth"]["depth"] - a["depth"]["depth"]) > 0.05
    in_hull = int((sem_changed & hull_union).sum()), int((depth_changed & hull_union).sum())
    run.check("trains: a car that leaves the frame block disappears (inside the cars' footprint the semantic and depth "
              "planes equal the empty frame's: no ghost after the prim is hidden)",
              in_hull[0] <= 20 and in_hull[1] <= 20,
              f"in the projected boxes: {in_hull[0]} semantic px and {in_hull[1]} depth px (> 5 cm) differ from the empty "
              f"frame; whole frame {int(sem_changed.sum())} / {int(depth_changed.sum())} px (other traffic, foliage), "
              f"rgb px {gone} (noise {noise})")
    run.destroy_group()
    write_control({})


# ---------------------------------------------------------------- section: boxes (row 16)
def run_boxes(run: Run, kind: str) -> None:
    m = run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    cam_loc = spatialtwin.Location(base.x, base.y, base.z + 12.0)
    pose = spatialtwin.Transform(cam_loc, spatialtwin.Rotation(pitch=-35.0, yaw=north))
    run.spawn_group(pose, ("rgb", "semantic", "instance"), fov=80.0)
    loc = _at(m, base, u_ave * 26.0, u_st * -1.0, base.z)
    car = run.spawn(f"vehicle.{kind}", loc, north)
    sids = ("rgb", "semantic", "instance")
    write_control({})
    run.tick(5, sids)
    rec = run.tick(1, sids)
    run.save("box_vehicle", rec)
    rows = [r for r in rec["instance"]["labels"] if int(r.actor_id or 0) == car.id]
    row = max(rows, key=lambda r: r.area) if rows else None
    run.check(f"boxes: vehicle kind '{kind}' (no prototype) has a label row with the actor id and class car",
              row is not None and row.class_name == "car", f"rows for {car.id}: {[(r.class_name, r.area) for r in rows]}")
    if row is None:
        run.destroy_group()
        run.clear_actors()
        return
    ids_plane, sem = rec["instance"]["ids"], rec["semantic"]["sem"]
    mask = ids_plane == int(row.id)
    pts = project_all(car.bounding_box.get_world_vertices(car.get_transform()), pose, run.W, run.H, run.fov)
    hm = polygon_mask(pts, run.W, run.H) if pts is not None else np.zeros_like(mask)
    iou = float((mask & hm).sum() / max(1, int((mask | hm).sum())))
    sem_ok = float((sem[mask] == 19).mean()) if mask.any() else 0.0
    run.check(f"boxes: the drawn box fills the kind's projected size (instance mask vs projected API box), class car in "
              f"the semantic plane",
              mask.sum() > 800 and iou >= 0.6 and sem_ok >= 0.95,
              f"{int(mask.sum())} px, IoU with the projected box {iou:.2f}, semantic car {sem_ok * 100:.1f} %")
    run.destroy_group()
    run.clear_actors()


# ---------------------------------------------------------------- section: walkers (rows 27, 69)
def run_walkers(run: Run, capsule_bp: str, bodies: dict) -> None:
    m = run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    d_cam = 14.0
    centre = _at(m, base, u_ave * 30.0, u_st * 0.0, base.z)
    cam_loc = spatialtwin.Location(centre.x - u_ave.x * d_cam, centre.y - u_ave.y * d_cam, centre.z + 1.2)
    pose = spatialtwin.Transform(cam_loc, spatialtwin.Rotation(pitch=0.0, yaw=north))
    run.spawn_group(pose, ("rgb", "semantic", "instance", "depth"), fov=60.0)
    specs = [("capsule", capsule_bp, -6.0), ("child", bodies["child"], -3.5), ("female", bodies["female"], -1.0),
             ("male", bodies["male"], 1.5)]
    actors = {}
    for tag, bp, off in specs:
        loc = _at(m, base, u_ave * 30.0, u_st * off, base.z)
        actors[tag] = run.spawn(bp, loc, north + 90.0)
    sids = ("rgb", "semantic", "instance", "depth")
    write_control({})
    run.tick(5, sids)
    rec = run.tick(1, sids)
    run.save("walkers", rec)
    f = run.W / (2.0 * math.tan(math.radians(run.fov) / 2.0))
    ids_plane = rec["instance"]["ids"]
    depth = rec["depth"]["depth"]
    sem = rec["semantic"]["sem"]
    heights = {}
    for tag, actor in actors.items():
        rows = [r for r in rec["instance"]["labels"] if int(r.actor_id or 0) == actor.id]
        row = max(rows, key=lambda r: r.area) if rows else None
        if row is None:
            heights[tag] = None
            continue
        mask = ids_plane == int(row.id)
        ys, xs = np.nonzero(mask)
        d = float(np.median(depth[mask]))
        h_px = int(ys.max() - ys.min() + 1)
        w_px = int(xs.max() - xs.min() + 1)
        heights[tag] = {"row": row, "h_m": h_px * d / f, "w_m": w_px * d / f, "d": d, "px": int(mask.sum()),
                        "occ": row.occlusion, "trunc": bool(row.truncated), "sem": float((sem[mask] == 23).mean())}
    cap = heights.get("capsule")
    run.check("walkers: a walker whose body layer is missing is drawn as the cylinder stand-in with a row (class "
              "pedestrian, actor id)",
              cap is not None and cap["row"].class_name == "pedestrian" and cap["sem"] >= 0.95,
              f"row {cap['row'].class_name if cap else None}, {cap['px'] if cap else 0} px, semantic pedestrian "
              f"{(cap['sem'] * 100 if cap else 0):.1f} %")
    run.check("walkers: the cylinder is the 0.42 x 1.72 m stand-in (record sxz / sy; drawn height and width)",
              cap is not None and 1.45 <= cap["h_m"] <= 2.0 and 0.30 <= cap["w_m"] <= 0.52,
              f"measured {cap['h_m']:.2f} x {cap['w_m']:.2f} m at {cap['d']:.1f} m" if cap else "no capsule")
    expect = {"female": (1.65, 1.747), "male": (1.77, 1.831), "child": (1.22, 1.433)}
    ok = True
    detail = []
    for tag, (target, body_h) in expect.items():
        h = heights.get(tag)
        if h is None:
            ok = False
            detail.append(f"{tag}: no row")
            continue
        lo, hi = target * 0.96 * 0.94, target * 1.04 * 1.06
        good = lo <= h["h_m"] <= hi
        ok = ok and good
        detail.append(f"{tag} {h['h_m']:.2f} m (target {target} +-4 % -> {target * 0.96:.2f}..{target * 1.04:.2f}, "
                      f"occlusion {h['occ']})"
                      f"{'' if good else ' OUT'}")
    order = (heights.get("male") and heights.get("female") and heights.get("child") and
             heights["male"]["h_m"] > heights["female"]["h_m"] > heights["child"]["h_m"] + 0.2)
    run.check("walkers: Rocketbox bodies are drawn at Unreal's gender / child target heights (m 1.77, f 1.65, child 1.22)",
              ok and bool(order), "; ".join(detail) + f"; male > female > child: {bool(order)}")
    run.destroy_group()
    run.clear_actors()


def run_running(run: Run, bodies: dict, renderer_log: Path) -> None:
    """Row 27's run clip on Kit: a walker driven at 3.4 m/s plays the run clip, one at 1.4 m/s walks (the renderer logs
    each API walker's run/walk change)."""
    import re

    m = run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    lib = run.world.get_blueprint_library()
    specs = (("fast", bodies["male"], 3.4, -10.0), ("slow", bodies["female"], 1.4, -12.0))
    walkers = {}
    for tag, bp, speed, off in specs:
        start = _at(m, base, u_ave * 20.0, u_st * off, base.z)
        dest = _at(m, base, u_ave * 90.0, u_st * off, base.z)
        walker = run.spawn(bp, start, north)
        ai = run.world.spawn_actor(lib.find("controller.ai.walker"), spatialtwin.Transform(), attach_to=walker)
        run.actors.append(ai)
        ai.start()
        ai.set_max_speed(speed)
        ai.go_to_location(dest)
        walkers[tag] = walker
    for _ in range(80):
        run.world.tick()
    time.sleep(2.0)
    text = renderer_log.read_text(errors="replace") if renderer_log.exists() else ""
    rows = {}
    for rid, state, v, clip in re.findall(r"walker (\d+) running=(True|False) v=([\d.]+) clip=(\S+)", text):
        rows.setdefault(int(rid), []).append((state == "True", float(v), clip))
    fast, slow = rows.get(walkers["fast"].id, []), rows.get(walkers["slow"].id, [])
    run.check("walkers: a walker driven above 2.6 m/s plays the run clip and one below it does not (renderer log)",
              any(r and v > 2.6 and clip.endswith("run") for r, v, clip in fast)
              and slow and not any(r for r, _v, _c in slow),
              f"fast (3.4 m/s) {fast}; slow (1.4 m/s) {slow}")
    run.clear_actors()


# ---------------------------------------------------------------- section: glass (row 68)
def is_marker(rgb: np.ndarray) -> np.ndarray:
    """Pixels of the saturated magenta cabin marker (red and blue well above green)."""
    r, g, b = rgb[..., 0].astype(np.int32), rgb[..., 1].astype(np.int32), rgb[..., 2].astype(np.int32)
    return (r - g > 40) & (b - g > 40) & (r > 60) & (b > 60)


def windshield_mask(kind: str, t, cam, width: int, height: int, fov: float, depth: np.ndarray) -> np.ndarray:
    """The windshield's pixels (`pools.windshield_faces` of the prototype at the car's pose) where nothing lies in
    front of the glass, eroded by 2 px so no body or frame pixel is counted."""
    from valdrada_omni.pools import windshield_faces

    root = proto_root(kind)
    glass = root.GetChild("Glass")
    parts = [mesh_triangles(glass.GetChild(name), faces) for name, faces in windshield_faces(root).items()]
    tris = np.concatenate(parts) if parts else np.zeros((0, 3, 3))
    d = depth_raster(proto_to_world(tris, t), cam, width, height, fov)
    return erode(np.isfinite(d) & (depth > d - 0.05), 2)


def run_glass(run: Run, override_kind: str, own_kind: str) -> dict:
    """Row 68: does the cabin show through the windshield? One car at a time on the same spot, seen from the front into
    the windshield, twice per kind: as drawn, and as a fresh car whose cabin faces (`pools.cabin_faces`: the detail
    behind the windshield's plane) are a saturated magenta marker. The windshield-only mask comes from the prototype's
    glass faces; the marker pixels it gains are the cabin seen through the glass. `override_kind` has the pool's opaque
    dark glossy glass, `own_kind` (the same body) keeps the prototype's translucent glass: the A/B that shows the
    measurement sees a cabin when there is one to see."""
    m = run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    d = 30.0
    centre = _at(m, base, u_ave * d, u_st * 0.0, base.z)
    cam_loc = spatialtwin.Location(centre.x + u_ave.x * 6.0, centre.y + u_ave.y * 6.0, centre.z + 2.4)
    pose = spatialtwin.Transform(cam_loc, spatialtwin.Rotation(pitch=-14.0, yaw=north + 180.0))
    run.spawn_group(pose, ("rgb", "depth"), fov=60.0)

    def capture(kind: str, marker: bool) -> dict:
        car = run.spawn(f"vehicle.{kind}", centre, north)
        write_control({"cabin_marker": [car.id]} if marker else {})
        run.tick(6, ("rgb",))
        rec = run.tick(1, ("rgb", "depth"))
        t = car.get_transform()
        run.clear_actors()
        write_control({})
        run.tick(3, ("rgb",))
        return {"rec": rec, "t": t}

    stats, crops = {}, []
    for tag, kind in (("override", override_kind), ("own glass", own_kind)):
        plain, marked = capture(kind, False), capture(kind, True)
        mask = windshield_mask(kind, plain["t"], pose, run.W, run.H, run.fov, plain["rec"]["depth"]["depth"])
        a, b = rgb_of(plain["rec"]), rgb_of(marked["rec"])
        n = int(mask.sum())
        gained = int((is_marker(b) & mask).sum()) - int((is_marker(a) & mask).sum())
        lp, lm = plain["t"].location, marked["t"].location
        lum = a[mask].mean(axis=1) if n else np.zeros(1)
        stats[tag] = {"kind": kind, "n": n, "marker_px": gained, "fraction": gained / max(n, 1),
                      "drift": math.dist((lp.x, lp.y, lp.z), (lm.x, lm.y, lm.z)),
                      "mean": float(lum.mean()), "std": float(lum.std())}
        if n:
            ys, xs = np.nonzero(mask)
            region = [xs.min() - 6, ys.min() - 6, xs.max() - xs.min() + 13, ys.max() - ys.min() + 13]
            outline = a.copy()
            outline[mask & ~erode(mask, 1)] = (0, 255, 0)
            crops += [crop_of(outline, region), crop_of(a, region), crop_of(b, region)]
    if crops:
        save_sheet("glass_cabin_marker", crops, columns=3)   # per row: windshield mask | as drawn | cabin marker
    run.notes["glass"] = stats
    run.destroy_group()
    run.clear_actors()
    o, w = stats["override"], stats["own glass"]
    for tag, s in stats.items():
        print(f"    glass {tag} ({s['kind']}): {s['n']} windshield px, {s['marker_px']} gain the cabin marker "
              f"({s['fraction'] * 100:.1f} %), car pose drift {s['drift']:.3f} m, luminance mean {s['mean']:.1f} "
              f"std {s['std']:.1f}", flush=True)
    run.check("glass: the cabin does not show through the override glass (no windshield pixel takes the cabin's marker "
              "colour), while it does through the prototype's own glass (the A/B shows the test sees a cabin)",
              o["n"] >= 300 and w["n"] >= 300 and o["drift"] < 0.05 and w["drift"] < 0.05
              and o["fraction"] <= 0.005 and w["fraction"] >= 0.10,
              f"override ({o['kind']}): {o['marker_px']} of {o['n']} windshield px ({o['fraction'] * 100:.1f} %); own glass "
              f"({w['kind']}): {w['marker_px']} of {w['n']} ({w['fraction'] * 100:.1f} %); luminance mean/std "
              f"{o['mean']:.1f}/{o['std']:.1f} vs {w['mean']:.1f}/{w['std']:.1f}")
    return stats


# ---------------------------------------------------------------- preflight (core only, no renderer)
def preflight(run: Run, capsule_bp: str, bodies: dict, no_proto_kind: str) -> None:
    """Spawn every section's actors with the core alone and run the projection helpers, so a spawn or geometry slip
    fails in seconds rather than after a Kit start."""
    m = run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    fake = spatialtwin.Transform(spatialtwin.Location(base.x - 10.0, base.y, base.z + 2.0), spatialtwin.Rotation(pitch=-8.0, yaw=north))
    cars = [run.spawn("vehicle.police", _at(m, base, u_ave * 30.0, u_st * ((i - 1.5) * 5.0), base.z), north) for i in range(4)]
    regions = [lamp_region(c, fake, 1280, 720, 90.0, True) for c in cars]
    front = [lamp_region(c, fake, 1280, 720, 90.0, False) for c in cars]
    run.check("preflight: the lamp cars spawn side by side and their lamp regions project",
              all(r is not None for r in regions + front), f"ids {[c.id for c in cars]}, first region {regions[0]}")
    run.clear_actors()
    run.spawn(f"vehicle.{no_proto_kind}", _at(m, base, u_ave * 26.0, u_st * -1.0, base.z), north)
    run.spawn("vehicle.lincoln", _at(m, base, u_ave * 30.0, u_st * -2.4, base.z), north)
    run.spawn("vehicle.taxi2", _at(m, base, u_ave * 30.0, u_st * 2.4, base.z), north)
    for tag, bp, off in (("capsule", capsule_bp, -4.5), ("female", bodies["female"], -1.5), ("male", bodies["male"], 1.5),
                         ("child", bodies["child"], 4.5)):
        run.spawn(bp, _at(m, base, u_ave * 30.0, u_st * off, base.z), north + 90.0)
    run.check("preflight: the box, glass and walker actors spawn", len(run.actors) == 7, f"{len(run.actors)} actors")
    run.clear_actors()
    corners = box_corners_api(_at(m, base, u_ave * 20.0, u_st * 2.0, base.z), north, *TRAIN_BOX[:1], TRAIN_BOX[1],
                              TRAIN_BOX[2], TRAIN_LIFT)
    cam = spatialtwin.Transform(spatialtwin.Location(base.x, base.y, base.z + 18.0), spatialtwin.Rotation(pitch=-40.0, yaw=north))
    run.check("preflight: a train box projects into the train camera", project_all(corners, cam, 1280, 720, 90.0) is not None)


# ---------------------------------------------------------------- host-only stand-in for the Kit renderer (--stub)
def start_stub_renderer(port: int, env: dict):
    """The production pools on an in-memory stage behind a RendererClient whose captures are the client's solid-colour
    stubs: every API path, control-file path and pool path of the sections runs, nothing is measured. For testing the
    check itself on a machine without a GPU slot."""
    os.environ.update(env)
    from pxr import Usd

    from valdrada_omni import kit_parity_host as P
    from valdrada_omni.client import RendererClient
    from valdrada_omni.pools import VehiclePool
    from valdrada_omni.walker_pool import WalkerPool
    from valdrada_omni.walker_writers import UsdSkelWriter
    from valdrada_omni.writers import UsdWriter

    P._install_pool_patches()
    stage = Usd.Stage.CreateInMemory()

    class Stub:
        def __init__(self):
            self.writer = UsdWriter(stage, REPO / "out/usd/vehicles")
            self.pool = VehiclePool(stage, self.writer)
            self.walkers = WalkerPool(stage, UsdSkelWriter(stage, REPO / "out/usd/walkers"))
            self.states = 0

        def on_hello(self, hello):
            self.pool.set_kinds(hello.vehicle_kinds)
            self.pool.set_train_kinds(hello.train_kinds)
            self.walkers.set_variants(hello.walker_variants)

        def on_load(self, load):
            return {"pending": 0, "resident": {}}

        def on_state(self, table):
            self.states += 1
            P._override_block(table)
            self.pool.on_state(table)
            self.walkers.on_state(table)

        def on_capture(self, request):
            return None

        def on_error(self, err):
            log(f"stub core error {err.code}: {err.message}")

    client = RendererClient("127.0.0.1", port, handlers=Stub(), outputs=["rgb", "semantic", "instance", "depth", "labels"],
                            renderer="omniverse", log=lambda m: None)
    client.start()
    return client


# ---------------------------------------------------------------- main
from valdrada_omni import kit_dev  # noqa: E402
kit_dev.install(globals(), host_module="valdrada_omni.kit_parity_host")   # VALDRADA_KIT_DEV=1: the persistent renderer


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2340)
    ap.add_argument("--container", default="paractors")
    ap.add_argument("--sections", default=",".join(SECTIONS))
    ap.add_argument("--no-scene", action="store_true", help="empty stage (fast start; for iterating)")
    ap.add_argument("--lamp-cars", default="police,police,police",
                    help="comma list: the kinds of the lamp section's cars, side by side 5 m apart (at most 3 fit)")
    ap.add_argument("--lens-variant", choices=("baseline", "unique_offset", "attr_set"), default=None,
                    help="the lamp lens experiment of writers.LENS_VARIANTS (README_M1.md, lens stuck after a reuse): baseline "
                         "(the shipped writer), unique_offset (a tiny per-vehicle offset on one LampLens point) or attr_set "
                         "(lens values through the attribute from an array of their own). Default: the writer's own")
    ap.add_argument("--stick-modes", default="merged,roles", help="lampstick: the lamp modes to cycle (comma list)")
    ap.add_argument("--stick-cycles", type=int, default=8, help="lampstick: spawn / brake / destroy cycles per mode")
    ap.add_argument("--aa-conditions", default="", help="lampaa: comma list of AA_CONDITIONS names (default: all)")
    ap.add_argument("--core-timeout", type=float, default=900.0)
    ap.add_argument("--renderer-timeout", type=float, default=3600.0)
    ap.add_argument("--no-proto-kind", default="mercedes", help="vehicle kind treated as having no prototype")
    ap.add_argument("--aa", choices=("fxaa", "off", "taa", "dlss", "dlaa"), default="fxaa",
                    help="the renderer's anti-aliasing (kit_host --aa; fxaa is the renderer's default)")
    ap.add_argument("--keep", action="store_true", help="leave the container and the core running")
    ap.add_argument("--stub", action="store_true", help="no Kit: the pools on an in-memory stage, solid-colour captures "
                    "(tests this script's own paths; the measurements are meaningless)")
    ap.add_argument("--preflight", action="store_true", help="start the core, check the blueprints the sections spawn, stop")
    ap.add_argument("--control-dir", default="/tmp/paractors",
                    help="directory of the renderer's control file (mounted into the container; one per concurrent run)")
    args = ap.parse_args(argv)
    global LENS_VARIANT
    LENS_VARIANT = args.lens_variant

    sections = [s.strip() for s in args.sections.split(",") if s.strip()]
    global OUT, CONTROL_DIR, CONTROL
    CONTROL_DIR = Path(args.control_dir)
    CONTROL = CONTROL_DIR / "control.json"
    if args.stub:
        OUT = REPO / "out/spikes/actors_parity_stub"
    if shutil.which("node") is None or shutil.which("docker") is None:
        log("FATAL: node/docker not on PATH")
        return 2
    if _port_open("127.0.0.1", args.port):
        log(f"FATAL: something already listens on 127.0.0.1:{args.port}")
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    CONTROL_DIR.mkdir(parents=True, exist_ok=True)
    CONTROL_DIR.chmod(0o755)
    write_control({})
    core_log, renderer_log = OUT / "core.log", OUT / "renderer.log"
    checks: list[tuple[str, bool, str]] = []
    api = core = follow = None
    run = None
    try:
        env = os.environ.copy()
        env.pop("DISPLAY", None)
        cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", "127.0.0.1",
               "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
        log("core       : " + " ".join(cmd))
        core = subprocess.Popen(cmd, cwd=str(REPO), stdout=open(core_log, "w"), stderr=subprocess.STDOUT, env=env,
                                start_new_session=True)
        deadline = time.monotonic() + args.core_timeout
        world = None
        while time.monotonic() < deadline:
            if core.poll() is not None:
                log(f"FATAL: core exited (code {core.returncode}); log tail:\n{_tail(core_log)}")
                return 2
            try:
                api = spatialtwin.Client("127.0.0.1", args.port, timeout=3.0)
                api.set_timeout(900.0)
                world = api.get_world()
                break
            except (ConnectionError, TimeoutError, OSError, spatialtwin.SpatialTwinError):
                if api is not None:
                    api.close()
                    api = None
                time.sleep(1.0)
        if world is None:
            log("FATAL: core never became ready")
            return 2
        lib = world.get_blueprint_library()
        manifest = json.loads((REPO / "out/usd/walkers/manifest.json").read_text())
        by_body = manifest["byBody"]

        def bp_of(body: str) -> str:
            return "walker.pedestrian.%04d" % int(by_body[body]["variantIndex"])

        bodies = {"female": bp_of("RB_Female_Adult_01"), "male": bp_of("RB_Male_Adult_01"), "child": bp_of("RB_Male_Child_02")}
        capsule_body = "RB_Female_Adult_17"
        capsule_bp = bp_of(capsule_body)
        for bp in list(bodies.values()) + [capsule_bp, f"vehicle.{args.no_proto_kind}", "vehicle.police",
                                           "vehicle.lincoln", "vehicle.taxi2"]:
            try:
                lib.find(bp)
            except KeyError:
                log(f"FATAL: blueprint {bp} not in the library")
                return 2
        if args.preflight:
            run = Run(args, world, world.get_map(), M2Collector(), checks)
            world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
            world.set_ambient_traffic(vehicles=0, walkers=0)
            preflight(run, capsule_bp, bodies, args.no_proto_kind)
            return 0 if all(ok for _, ok, _ in checks) else 1
        if not args.stub:
            _wait_kit_slot(args.container)
        penv = {"VALDRADA_PARITY_CONTROL": str(CONTROL), "VALDRADA_PARITY_BATCH1": "1",
                "VALDRADA_PARITY_NO_PROTO": args.no_proto_kind, "VALDRADA_PARITY_NO_LAYER": capsule_body,
                "VALDRADA_PARITY_NO_GLASS": "taxi2"}
        rargs = ["--aa", args.aa, "--subframes", "2"] + (["--no-scene"] if args.no_scene else [])
        if args.stub:
            follow = start_stub_renderer(args.port, penv)
        else:
            follow = start_renderer(args.container, args.port, renderer_log, penv, rargs)
        deadline = time.monotonic() + args.renderer_timeout
        t_wait = time.monotonic()
        last_print = 0.0
        info = None
        while time.monotonic() < deadline:
            status = "running" if args.stub else _container_status(args.container)
            if status not in ("running", "created", "restarting"):
                log(f"FATAL: renderer container is '{status}'; log tail:\n{_container_log_tail(args.container)}")
                return 2
            try:
                for entry in api.get_server_info().get("renderer") or []:
                    if entry.get("renderer") == "omniverse":
                        info = entry
            except Exception:                                                  # noqa: BLE001
                pass
            if info is not None:
                break
            if time.monotonic() - last_print >= 30.0:
                last_print = time.monotonic()
                log(f"waiting    : renderer hello ({time.monotonic() - t_wait:.0f} s); log: {_log_tail(renderer_log)}")
            time.sleep(2.0)
        if info is None:
            log("FATAL: no renderer hello")
            return 1
        log(f"renderer   : attached after {time.monotonic() - t_wait:.0f} s: {json.dumps(info)}")
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        log(f"ambient    : {world.set_ambient_traffic(vehicles=0, walkers=0)}")
        world_map = world.get_map()
        collector = M2Collector()
        run = Run(args, world, world_map, collector, checks)
        run.renderer_log = renderer_log
        world.wait_until_loaded(timeout=300.0)
        for _ in range(3):
            world.tick()

        def guarded(name, fn):
            """One section's failure (an exception) is a failed check, not the end of the run."""
            print(f"\n== {name}", flush=True)
            try:
                fn()
            except Exception:                                                  # noqa: BLE001
                import traceback

                text = traceback.format_exc()
                print(text, flush=True)
                run.check(f"{name}: the section ran to completion", False, text.strip().splitlines()[-1])
                run.destroy_group()
                run.clear_actors()
                write_control({})

        def lamps_section():
            kinds = [s.strip() for s in args.lamp_cars.split(",") if s.strip()]
            for tag in ("day", "night"):
                print(f"-- {tag}: {len(kinds)} cars ({', '.join(kinds)})", flush=True)
                world.set_weather(spatialtwin.WeatherParameters(tag, 0.0))
                for _ in range(3):
                    world.tick()
                res = run_lamps(run, kinds, tag, night=tag == "night")
                (OUT / f"lamps_{tag}.json").write_text(json.dumps(res, indent=1, default=str))
                judge_lamps(run, res)
            world.set_weather(spatialtwin.WeatherParameters("day", 0.0))
            for _ in range(3):
                world.tick()

        if "lamps" in sections:
            guarded("lamps", lamps_section)
        if "trains" in sections:
            guarded("trains", lambda: run_trains(run))
        if "trains" in sections:
            write_control({})
            run.spawn_group(spatialtwin.Transform(spatialtwin.Location(0, 0, 50), spatialtwin.Rotation(pitch=-30.0)), ("rgb",))
            run.tick(6)
            run.destroy_group()
            text = renderer_log.read_text(errors="replace") if renderer_log.exists() else ""
            seen = [ln for ln in text.splitlines() if "core sent" in ln and "train cars" in ln]
            log(f"trains     : the core's own train records reaching the renderer: "
                f"{seen[-1].strip()[-120:] if seen else 'none in range during this run (the check injects its cars)'}")
        if "boxes" in sections:
            guarded("boxes", lambda: run_boxes(run, args.no_proto_kind))
        if "walkers" in sections:
            guarded("walkers", lambda: run_walkers(run, capsule_bp, bodies))
            guarded("walkers: run clip", lambda: run_running(run, bodies, renderer_log))
        if "glass" in sections:
            guarded("glass", lambda: run_glass(run, "lincoln", "taxi2"))
        if "glassev" in sections:
            guarded("glassev", lambda: run_glass_exposure(run))
        if "lampstick" in sections:
            guarded("lampstick", lambda: run_lamp_stick(run, [s.strip() for s in args.lamp_cars.split(",") if s.strip()],
                                                        cycles=args.stick_cycles,
                                                        modes=tuple(m.strip() for m in args.stick_modes.split(",") if m.strip())))
        if "lampaa" in sections:
            guarded("lampaa", lambda: run_lamp_aa(run, [s.strip() for s in args.lamp_cars.split(",") if s.strip()],
                                                  [s for s in args.aa_conditions.split(",") if s]))
        if "lampcost" in sections:
            guarded("lampcost", lambda: run_lamp_cost(run, renderer_log))
    finally:
        if run is not None:
            run.destroy_group()
            run.clear_actors()
        if api is not None:
            try:
                api.close()
            except Exception:                                                  # noqa: BLE001
                pass
        if not args.keep:
            _stop_process(core)
            try:
                if not args.stub:
                    _docker("rm", "-f", args.container, check=False)
            except Exception:                                                  # noqa: BLE001
                pass
            log("cleanup    : core stopped, container removed")
    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"\n=== actors parity: {passed}/{len(checks)} checks passed ===")
    for name, ok, detail in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    print(f"\noutput: {OUT}")
    return 0 if checks and passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
