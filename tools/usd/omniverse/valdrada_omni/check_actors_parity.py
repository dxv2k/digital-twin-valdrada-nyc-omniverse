#!/usr/bin/env python3
"""Actor parity on Kit (rows 16, 20, 21, 24, 27, 68, 69): the real core, headless Kit, the full scene, measured pixels.

Starts `node tools/core/serve.mjs` and the renderer container (`paractors` by default, `kit_parity_host.py`: the production
host plus the controlled inputs listed in its docstring), drives the Python API and measures what each item changes in the
image. One section per row group; each section spawns its own actors and cameras and removes them afterwards.

  lamps    (rows 20, 21)  three police cars side by side (5 m apart), drawn with every lamp off, one camera behind them,
                          by day and again at night. A lamp change AFTER the cars were drawn must light the lens: brake,
                          left blinker, right blinker, tail (steady), then a timeline off -> on -> off tick by tick; the
                          siren in both phases; the flashing blinker; the head lamps from the front. The lens is the
                          calibration's strongly changed pixels; per edge the lag (ticks until the lens is half lit or
                          half dark), and the hue of the added light (red / amber / white per role).
  lampcost (rows 20, 21)  ~100 vehicles with every lamp changing on every tick: the pool's lamp phase per state and the
                          tick time, against a steady lamp byte.
  trains   (row 24)       three train cars (one of each kind, one reversed) injected into the frame block. Their pixels:
                          the changed pixels fill the projected box (IoU), carry class 0 and instance id 0 and add no label
                          row; a car that moves between states moves its pixels; a car that leaves the block vanishes
                          (inside the cars' projected footprint the semantic and depth planes return to the empty frame's).
  boxes    (row 16)       a vehicle kind absent from the prototype library: its label row exists (class car, the actor
                          id) and its instance pixels fill the box of the hello's size for the kind.
  walkers  (rows 27, 69)  a walker whose body layer is treated as missing (Unreal's cylinder stand-in: class pedestrian,
                          actor id, 0.42 x 1.72 m) and a female, a male and a child Rocketbox walker: the drawn heights
                          (instance mask height x depth / focal length) follow Unreal's gender / child target heights;
                          then a walker driven at 3.4 m/s plays the run clip and one at 1.4 m/s does not (renderer log).
  glass    (row 68)       `vehicle.lincoln` with the opaque dark glass override and `vehicle.taxi2` (the same body model)
                          with the prototype's own glass, each captured on the same spot with its cabin and again with
                          its cabin meshes hidden: through the override no windshield pixel changes, through the own
                          glass they do.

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

import valdrada  # noqa: E402
from valdrada.png import write_png  # noqa: E402
from valdrada.util import project_bbox, project_point  # noqa: E402
from valdrada_omni.check_m1 import (  # noqa: E402
    IMAGE, _container_log_tail, _container_status, _docker, _log_tail, _port_open, _stop_process, _tail,
    _wait_kit_slot, log,
)
from valdrada_omni.check_m2 import M2Collector, _at, _spawn_camera  # noqa: E402

OUT = REPO / "out/spikes/actors_parity"          # --stub writes to actors_parity_stub
CONTROL_DIR = Path("/tmp/paractors")
CONTROL = CONTROL_DIR / "control.json"
SECTIONS = ("lamps", "trains", "boxes", "walkers", "glass", "lampcost")
LAMP_BITS = {"head": 1, "tail": 2, "brake": 4, "blinkL": 8, "blinkR": 16, "siren": 32}
TRAIN_BOX = (15.5, 2.6, 3.6)            # length, width, height (m): the pool's box
TRAIN_LIFT = 1.8
DIFF_THRESHOLD = 60                     # summed-RGB change that counts as a changed pixel


# ---------------------------------------------------------------- control file and renderer
def write_control(data: dict) -> None:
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
    """The 8 corners (API frame, valdrada.Location) of a box of `length` along `heading_deg` (API yaw), `width` across
    and `height` up whose bottom face is `lift` - height / 2 above `centre.z`."""
    h = math.radians(heading_deg)
    fx, fy = math.cos(h), math.sin(h)
    lx, ly = -fy, fx
    out = []
    for a in (-0.5, 0.5):
        for b in (-0.5, 0.5):
            for c in (-0.5, 0.5):
                out.append(valdrada.Location(centre.x + fx * length * a + lx * width * b,
                                             centre.y + fy * length * a + ly * width * b,
                                             centre.z + lift + height * c))
    return out


def project_all(points, cam_transform, width: int, height: int, fov: float):
    pts = [project_point(p, cam_transform, width, height, fov) for p in points]
    return None if any(p is None for p in pts) else np.asarray([(p[0], p[1]) for p in pts])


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
        actor = self.world.try_spawn_actor(bp, valdrada.Transform(loc, valdrada.Rotation(yaw=yaw)))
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
    u_ave = valdrada.Vector3D(math.cos(math.radians(north)), math.sin(math.radians(north)), 0.0)
    u_st = valdrada.Vector3D(-u_ave.y, u_ave.x, 0.0)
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


LAMP_FUNCS = {"brake": LAMP_BITS["brake"], "blinkL": LAMP_BITS["blinkL"], "blinkR": LAMP_BITS["blinkR"],
              "tail": LAMP_BITS["tail"]}
HOLD_OFF, HOLD_ON = 8, 8                 # ticks of each timeline phase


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


def lit_series(crops: list, off: np.ndarray, on: np.ndarray, mask: np.ndarray) -> list[float]:
    """Per tick: how lit the lens is, 0 (the all-off crop) .. 1 (the held-on crop), over the lens mask's pixels."""
    full = float(np.abs(on - off).sum(axis=2)[mask].sum()) or 1.0
    return [float(np.abs(c - off).sum(axis=2)[mask].sum()) / full for c in crops]


def lens_core(on: np.ndarray, off: np.ndarray) -> np.ndarray:
    """The lit lens of a calibration (held on vs all off): pixels changed by more than DIFF_THRESHOLD and by at least
    35 % of the 95th-percentile change. The faint glow the lamp's light leaves on the body and the road around it is
    left out: RTX's denoiser fades that glow over several frames, the lens itself follows the lamp state at once."""
    d = np.abs(on - off).sum(axis=2)
    hit = d > DIFF_THRESHOLD
    return hit & (d >= 0.35 * np.percentile(d[hit], 95)) if hit.any() else hit


def colour_name(delta) -> str:
    """The hue of a lens's added light (mean on-minus-off RGB over the lens): red, amber, white or other."""
    r, g, b = (max(float(v), 0.0) for v in delta)
    top = max(r, g, b, 1e-6)
    if min(r, g, b) >= 0.6 * top:
        return "white"
    if r >= 1.8 * g and r >= 1.8 * b:
        return "red"
    if r >= g >= 1.3 * b and r >= 1.5 * b:
        return "amber"
    return "other"


LAMP_COLOUR = {"brake": "red", "tail": "red", "blinkL": "amber", "blinkR": "amber", "head": "white"}


def run_lamps(run: Run, kinds: list[str], tag: str) -> dict:
    """Cars of `kinds` side by side, 5 m apart, drawn with every lamp off before anything is measured. For each lamp
    function the lens is calibrated (all off vs held on), then a timeline off -> on -> off is captured tick by tick and
    the lag of each edge is read off the lens's lit fraction; the siren (both phases) and the flashing blinker are
    captured as series; the head lamps from a camera in front. `tag` names the pass (day / night) in the saved sheets."""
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
    rear = valdrada.Transform(valdrada.Location(centre.x - u_ave.x * 9.0, centre.y - u_ave.y * 9.0, centre.z + 2.0),
                              valdrada.Rotation(pitch=-8.0, yaw=north))

    def ctl(mask: int, flash: bool = False) -> None:
        write_control({"lamps": {str(i): mask for i in ids}, "flash": flash})

    def hold(mask: int, n: int, regions, flash: bool = False) -> list[list[np.ndarray]]:
        """n ticks with lamp byte `mask`; per tick the crop of each car's region."""
        ctl(mask, flash)
        out = []
        for _ in range(n):
            frame = rgb_of(run.tick(1)["rgb"])
            out.append([crop_of(frame, r) for r in regions])
        return out

    result: dict = {"ids": ids, "kinds": kinds, "tag": tag, "cars": {}}
    for part, cam, rear_face in (("rear", rear, True), ("front", None, False)):
        if cam is None:
            cam = valdrada.Transform(valdrada.Location(centre.x + u_ave.x * 9.0, centre.y + u_ave.y * 9.0, centre.z + 2.0),
                                     valdrada.Rotation(pitch=-8.0, yaw=north + 180.0))
        run.spawn_group(cam, ("rgb",), fov=90.0, width=1280, height=720)
        ctl(0)
        run.tick(5)                                                    # first draw: spawn, attach, compile
        # the regions from the cars' poses AFTER those ticks (the core settles a spawned vehicle onto the road)
        regions = [lamp_region(c, cam, run.W, run.H, run.fov, rear_face) for c in cars]
        if any(r is None for r in regions):
            raise RuntimeError(f"{part}: a car's lamp region is behind the camera")
        poses0 = [c.get_transform() for c in cars]
        funcs = LAMP_FUNCS if part == "rear" else {"head": LAMP_BITS["head"]}
        off_ticks = hold(0, HOLD_OFF, regions)
        off = [off_ticks[-1][i] for i in range(n_cars)]
        noise = [int((np.abs(off_ticks[-1][i] - off_ticks[-2][i]).sum(axis=2) > DIFF_THRESHOLD).sum())
                 for i in range(n_cars)]
        cal = {}
        for fname, mask in funcs.items():
            held = hold(mask, 2 * HOLD_ON, regions)
            on = [held[-1][i] for i in range(n_cars)]
            cal[fname] = (on, [lens_core(on[i], off[i]) for i in range(n_cars)])
            hold(0, 2 * HOLD_OFF, regions)
        for fname, mask in funcs.items():
            on, masks = cal[fname]
            timeline = hold(0, HOLD_OFF, regions) + hold(mask, HOLD_ON, regions) + hold(0, HOLD_OFF, regions)
            for i in range(n_cars):
                crops = [t[i] for t in timeline]
                series = lit_series(crops, off[i], on[i], masks[i])
                t_on, t_off = HOLD_OFF, HOLD_OFF + HOLD_ON
                lag_on = next((k for k in range(HOLD_ON) if series[t_on + k] >= 0.5), None)
                lag_off = next((k for k in range(HOLD_OFF) if series[t_off + k] <= 0.5), None)
                delta = (on[i] - off[i])[masks[i]].mean(axis=0) if masks[i].any() else np.zeros(3)
                car = result["cars"].setdefault(str(ids[i]), {"kind": kinds[i], "noise": {}})
                car["noise"][part] = noise[i]
                car[f"{part}:{fname}"] = {
                    "lens_px": int(masks[i].sum()), "series": [round(v, 2) for v in series], "lag_on": lag_on,
                    "lag_off": lag_off, "steady_on": series[t_off - 1], "steady_off": series[-1],
                    "delta_rgb": [round(float(v), 1) for v in delta], "colour": colour_name(delta)}
                if part == "rear" and fname == "brake":
                    save_sheet(f"lamps_{tag}_{ids[i]}_brake", crops)
        if part == "rear":
            # the siren, both phases, from the rear camera: red then blue frames by the red-minus-blue balance
            held = hold(LAMP_BITS["siren"], 20, regions)
            for i in range(n_cars):
                rb = []
                for t in held:
                    d = t[i].astype(np.int64) - off[i]
                    hit = np.abs(d).sum(axis=2) > DIFF_THRESHOLD
                    rb.append(int((d[..., 0] - d[..., 2])[hit].sum()) if hit.any() else 0)
                result["cars"][str(ids[i])]["siren_rb"] = rb
                save_sheet(f"lamps_{tag}_{ids[i]}_siren", [t[i] for t in held])
            hold(0, 2 * HOLD_OFF, regions)
            # the flashing blinker: 1.5 Hz on the state clock
            flashing = hold(LAMP_BITS["blinkL"], 20, regions, flash=True)
            on, masks = cal["blinkL"]
            for i in range(n_cars):
                result["cars"][str(ids[i])]["flash_series"] = [round(v, 2) for v in lit_series(
                    [t[i] for t in flashing], off[i], on[i], masks[i])]
            hold(0, 2, regions)
        lit = hold(sum(funcs.values()) | (LAMP_BITS["siren"] if part == "rear" else 0), 4, regions)
        save_sheet(f"lamps_{tag}_{part}_off_vs_lit", [c for i in range(n_cars) for c in (off[i], lit[-1][i])],
                   columns=2)
        hold(0, 2, regions)
        drift = max(math.dist((a.location.x, a.location.y, a.location.z), (b.location.x, b.location.y, b.location.z))
                    for a, b in zip(poses0, [c.get_transform() for c in cars]))
        result[f"drift_m_{part}"] = drift
        view = rgb_of(run.tick(1)["rgb"]).astype(np.uint8)
        for r in regions:                                          # the lens regions the numbers above were read from
            x0, y0, x1, y1 = clip_region(r, view.shape[1], view.shape[0])
            view[y0:y1, [x0, max(x0, x1 - 1)]] = 255
            view[[y0, max(y0, y1 - 1)], x0:x1] = 255
        run.save(f"lamps_{tag}_{part}_view", {"rgb": view})
        run.destroy_group()
    run.clear_actors()
    write_control({})
    return result


def judge_lamps(run: Run, res: dict, max_lag: int = 2) -> bool:
    """PASS/FAIL per car: every lamp function lights its lens in the role's colour, turns on and off within `max_lag`
    ticks and settles; the siren shows both phases; the flashing blinker alternates."""
    tag = res["tag"]
    drift = max(res.get("drift_m_rear", 0.0), res.get("drift_m_front", 0.0))
    run.check(f"lamps ({tag}): the cars stood still while measured (the lens regions stay valid)", drift < 0.05,
              f"max drift {drift:.3f} m")
    ok_run = True
    for rid, car in res["cars"].items():
        parts = []
        ok_all = True
        for key, row in car.items():
            if ":" not in key:
                continue
            want = LAMP_COLOUR[key.split(":")[1]]
            good = (row["lens_px"] >= 15 and row["lag_on"] is not None and row["lag_on"] <= max_lag
                    and row["lag_off"] is not None and row["lag_off"] <= max_lag
                    and row["steady_on"] >= 0.8 and row["steady_off"] <= 0.2 and row["colour"] == want)
            ok_all &= good
            parts.append(f"{key} lens {row['lens_px']} px lag on/off {row['lag_on']}/{row['lag_off']} "
                         f"steady {row['steady_on']:.2f}/{row['steady_off']:.2f} {row['colour']} "
                         f"{row['delta_rgb']}{'' if good else ' NO'}")
        rb = car.get("siren_rb", [])
        red, blue = sum(1 for v in rb if v > 0), sum(1 for v in rb if v < 0)
        siren_ok = red >= 3 and blue >= 3
        fl = car.get("flash_series", [])
        lit, dark = sum(1 for v in fl if v >= 0.5), sum(1 for v in fl if v < 0.5)
        flash_ok = lit >= 4 and dark >= 4
        ok_all &= siren_ok and flash_ok
        ok_run &= ok_all
        print(f"    car {rid} [{car['kind']}] noise {car['noise']}:", flush=True)
        for p in parts:
            print(f"      {p}", flush=True)
        print(f"      siren red {red} / blue {blue} of {len(rb)} frames{'' if siren_ok else ' NO'}; flashing blinker lit "
              f"{lit} / dark {dark} of {len(fl)}{'' if flash_ok else ' NO'}; series {fl}", flush=True)
        run.check(f"lamps ({tag}): car {rid} ({car['kind']}): brake, each blinker, tail, head and the siren light the lens "
                  f"of the already drawn car in the role's colour within {max_lag} ticks and go dark again",
                  ok_all, "; ".join(parts)[:1200] + f"; siren red/blue {red}/{blue}; flash lit/dark {lit}/{dark}")
    return ok_run


# ---------------------------------------------------------------- section: lampcost (rows 20, 21: per-tick cost)
def run_lamp_cost(run: Run, renderer_log: Path, n_vehicles: int = 100, ticks: int = 20) -> None:
    """The lamp path's per-tick cost with ~100 vehicles: `n_vehicles` API vehicles of mixed kinds parked on the spawn
    points around the junction (all in the frame block), every one given the same lamp byte, held steady for `ticks`
    ticks, then toggled between all-off and every lamp on (brake, blinkers, tail, head, siren) on every tick, the worst
    case. The renderer logs the pool's lamp phase per state ("lampcost" lines); the check reads the per-tick wall time
    beside it."""
    import re

    m = run.map
    junction, north, _u_ave, _u_st, base = street_frame(m)
    pose = valdrada.Transform(valdrada.Location(base.x, base.y, base.z + 40.0), valdrada.Rotation(pitch=-50.0, yaw=north))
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

    def phase(masks: list[int]) -> tuple[list[float], list[tuple]]:
        mark = renderer_log.stat().st_size if renderer_log.exists() else 0
        times = []
        for mask in masks:
            write_control({"lamps_all": mask, "flash": False})
            t0 = time.monotonic()
            run.tick(1)
            times.append(time.monotonic() - t0)
        time.sleep(2.0)                                           # the docker log follower catches up
        text = renderer_log.read_bytes()[mark:].decode(errors="replace") if renderer_log.exists() else ""
        rows = [tuple(float(v) for v in r) for r in re.findall(
            r"lampcost block_vehicles=(\d+) active=(\d+) lamp_writes=(\d+) lamps_ms=([\d.]+)", text)]
        return times, rows

    every = sum(LAMP_FUNCS.values()) | LAMP_BITS["head"] | LAMP_BITS["siren"]
    steady_t, steady = phase([LAMP_BITS["tail"]] * ticks)
    toggle_t, toggled = phase([every if k % 2 else 0 for k in range(ticks)])
    write_control({})
    run.clear_actors()
    run.destroy_group()

    def med(values):
        return float(np.median(values)) if len(values) else float("nan")

    block = med([r[0] for r in toggled])
    writes = med([r[2] for r in toggled])
    ms_toggle, ms_steady = med([r[3] for r in toggled]), med([r[3] for r in steady])
    t_toggle, t_steady = med(toggle_t) * 1000.0, med(steady_t) * 1000.0
    run.notes["lampcost"] = {"block": block, "writes": writes, "lamps_ms": ms_toggle, "lamps_ms_steady": ms_steady,
                             "tick_ms": t_toggle, "tick_ms_steady": t_steady}
    run.check(f"lampcost: every lamp of ~{n_vehicles} vehicles changing on every tick costs the pool's lamp phase "
              f"<= 10 ms per tick (p50)",
              block >= 0.8 * n_vehicles and writes >= 0.8 * block and ms_toggle <= 10.0,
              f"{block:.0f} vehicles in the frame block, {writes:.0f} lamp writes per state, lamp phase p50 "
              f"{ms_toggle:.2f} ms toggling vs {ms_steady:.2f} ms steady; tick wall time p50 {t_toggle:.0f} ms "
              f"toggling vs {t_steady:.0f} ms steady ({len(toggled)}/{len(steady)} states logged)")


# ---------------------------------------------------------------- section: trains
def run_trains(run: Run) -> None:
    world, m = run.world, run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    cam_loc = valdrada.Location(base.x, base.y, base.z + 18.0)
    pose = valdrada.Transform(cam_loc, valdrada.Rotation(pitch=-40.0, yaw=north))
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
    hull_union = np.zeros((H, W), bool)
    ious = []
    for c in centres:
        corners = box_corners_api(c, north, TRAIN_BOX[0], TRAIN_BOX[1], TRAIN_BOX[2], TRAIN_LIFT)
        pts = project_all(corners, pose, W, H, run.fov)
        if pts is None:
            continue
        hm = polygon_mask(pts, W, H)
        hull_union |= hm
        ious.append((hm & changed).sum() / max(1, int(hm.sum())))
    covered = float((hull_union & changed).sum() / max(1, int(hull_union.sum())))
    run.check("trains: the cars draw pixels (the changed pixels fill the projected 15.5 x 2.6 x 3.6 m boxes)",
              int(changed.sum()) > 2000 and covered >= 0.7 and all(v >= 0.5 for v in ious),
              f"changed px {int(changed.sum())} (noise {noise}), {covered * 100:.0f} % of the projected boxes' pixels "
              f"changed, per car {[round(float(v), 2) for v in ious]} (the changed px outside the boxes are the cars' shadows)")
    sem = t0["semantic"]["sem"]
    ids_plane = t0["instance"]["ids"]
    sel = changed & hull_union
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
    cam_loc = valdrada.Location(base.x, base.y, base.z + 12.0)
    pose = valdrada.Transform(cam_loc, valdrada.Rotation(pitch=-35.0, yaw=north))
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
    cam_loc = valdrada.Location(centre.x - u_ave.x * d_cam, centre.y - u_ave.y * d_cam, centre.z + 1.2)
    pose = valdrada.Transform(cam_loc, valdrada.Rotation(pitch=0.0, yaw=north))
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
        ai = run.world.spawn_actor(lib.find("controller.ai.walker"), valdrada.Transform(), attach_to=walker)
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
def run_glass(run: Run, override_kind: str, own_kind: str) -> dict:
    """One car at a time on the same spot, seen from the front at a low angle into the windshield: for each kind a
    capture with its cabin and one of a fresh car of the kind whose cabin meshes (the BodyDetail meshes bound to an
    interior material) are hidden before its first draw. Opaque glass hides the cabin: the windshield pixels do not
    change when the cabin goes; translucent glass shows it: they do."""
    m = run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    d = 30.0
    centre = _at(m, base, u_ave * d, u_st * 0.0, base.z)
    cam_loc = valdrada.Location(centre.x + u_ave.x * 6.0, centre.y + u_ave.y * 6.0, centre.z + 2.4)
    pose = valdrada.Transform(cam_loc, valdrada.Rotation(pitch=-14.0, yaw=north + 180.0))
    run.spawn_group(pose, ("rgb", "depth"), fov=60.0)

    def capture(kind: str, cabin: bool) -> dict:
        car = run.spawn(f"vehicle.{kind}", centre, north)
        write_control({} if cabin else {"no_cabin": [car.id]})
        run.tick(6, ("rgb",))
        rec = run.tick(1, ("rgb", "depth"))
        again = run.tick(1, ("rgb",))
        t = car.get_transform()
        run.clear_actors()
        write_control({})
        run.tick(3, ("rgb",))
        return {"rec": rec, "again": again, "t": t}

    out = {"pose": pose}
    for tag, kind in (("override", override_kind), ("own glass", own_kind)):
        out[tag] = {"kind": kind, "cabin": capture(kind, True), "no_cabin": capture(kind, False)}
    return out


def glass_pixels(proto_path: Path, t, pose, W, H, fov, depth) -> np.ndarray:
    """Pixels of the windows of a car at transform `t` that are visible: the prototype's glass triangles minus the pool's
    lamp covers (`pools.lamp_cover_faces`), projected by their centroids, that pass the depth test."""
    from pxr import Usd, UsdGeom

    from valdrada_omni.pools import lamp_cover_faces

    stage = Usd.Stage.Open(str(proto_path))
    covers = lamp_cover_faces(stage.GetDefaultPrim())
    pts_w = []
    yaw = math.radians(t.rotation.yaw)
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh) or prim.GetPath().pathString.split("/")[2:3] != ["Glass"]:
            continue
        mesh = UsdGeom.Mesh(prim)
        pts = np.asarray(mesh.GetPointsAttr().Get(), dtype=np.float64)
        idx = np.asarray(mesh.GetFaceVertexIndicesAttr().Get(), dtype=np.int64).reshape(-1, 3)
        keep = np.ones(len(idx), dtype=bool)
        keep[np.asarray(covers.get(prim.GetName(), []), dtype=np.int64)] = False
        cen = pts[idx[keep]].mean(axis=1)                                # prototype frame: x left, y up, z forward
        fwd = np.array([math.cos(yaw), math.sin(yaw)])
        left = np.array([-math.sin(yaw), math.cos(yaw)])
        for c in cen:
            wx = t.location.x + fwd[0] * c[2] + left[0] * c[0]
            wy = t.location.y + fwd[1] * c[2] + left[1] * c[0]
            wz = t.location.z + c[1]
            p = project_point(valdrada.Location(wx, wy, wz), pose, W, H, fov)
            if p is not None:
                pts_w.append(p)
    mask = np.zeros((H, W), bool)
    for u, v, z in pts_w:
        x, y = int(u), int(v)
        if 0 <= x < W and 0 <= y < H and abs(float(depth[y, x]) - z) < 0.25:
            mask[max(0, y - 1):y + 2, max(0, x - 1):x + 2] = True
    return mask


# ---------------------------------------------------------------- preflight (core only, no renderer)
def preflight(run: Run, capsule_bp: str, bodies: dict, no_proto_kind: str) -> None:
    """Spawn every section's actors with the core alone and run the projection helpers, so a spawn or geometry slip
    fails in seconds rather than after a Kit start."""
    m = run.map
    _j, north, u_ave, u_st, base = street_frame(m)
    fake = valdrada.Transform(valdrada.Location(base.x - 10.0, base.y, base.z + 2.0), valdrada.Rotation(pitch=-8.0, yaw=north))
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
    cam = valdrada.Transform(valdrada.Location(base.x, base.y, base.z + 18.0), valdrada.Rotation(pitch=-40.0, yaw=north))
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
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2340)
    ap.add_argument("--container", default="paractors")
    ap.add_argument("--sections", default=",".join(SECTIONS))
    ap.add_argument("--no-scene", action="store_true", help="empty stage (fast start; for iterating)")
    ap.add_argument("--lamp-cars", default="police,police,police",
                    help="comma list: the kinds of the lamp section's cars, side by side 5 m apart (at most 3 fit)")
    ap.add_argument("--core-timeout", type=float, default=900.0)
    ap.add_argument("--renderer-timeout", type=float, default=3600.0)
    ap.add_argument("--no-proto-kind", default="mercedes", help="vehicle kind treated as having no prototype")
    ap.add_argument("--keep", action="store_true", help="leave the container and the core running")
    ap.add_argument("--stub", action="store_true", help="no Kit: the pools on an in-memory stage, solid-colour captures "
                    "(tests this script's own paths; the measurements are meaningless)")
    ap.add_argument("--preflight", action="store_true", help="start the core, check the blueprints the sections spawn, stop")
    args = ap.parse_args(argv)

    sections = [s.strip() for s in args.sections.split(",") if s.strip()]
    global OUT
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
                api = valdrada.Client("127.0.0.1", args.port, timeout=3.0)
                api.set_timeout(900.0)
                world = api.get_world()
                break
            except (ConnectionError, TimeoutError, OSError, valdrada.ValdradaError):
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
            world.apply_settings(valdrada.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
            world.set_ambient_traffic(vehicles=0, walkers=0)
            preflight(run, capsule_bp, bodies, args.no_proto_kind)
            return 0 if all(ok for _, ok, _ in checks) else 1
        if not args.stub:
            _wait_kit_slot(args.container)
        penv = {"VALDRADA_PARITY_CONTROL": str(CONTROL), "VALDRADA_PARITY_BATCH1": "1",
                "VALDRADA_PARITY_NO_PROTO": args.no_proto_kind, "VALDRADA_PARITY_NO_LAYER": capsule_body,
                "VALDRADA_PARITY_NO_GLASS": "taxi2"}
        rargs = ["--aa", "off", "--subframes", "2"] + (["--no-scene"] if args.no_scene else [])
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
        world.apply_settings(valdrada.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        log(f"ambient    : {world.set_ambient_traffic(vehicles=0, walkers=0)}")
        world_map = world.get_map()
        collector = M2Collector()
        run = Run(args, world, world_map, collector, checks)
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
                world.set_weather(valdrada.WeatherParameters(tag, 0.0))
                for _ in range(3):
                    world.tick()
                res = run_lamps(run, kinds, tag)
                (OUT / f"lamps_{tag}.json").write_text(json.dumps(res, indent=1, default=str))
                judge_lamps(run, res)
            world.set_weather(valdrada.WeatherParameters("day", 0.0))
            for _ in range(3):
                world.tick()

        def glass_section():
            g = run_glass(run, "lincoln", "taxi2")
            stats = {}
            crops = []
            for tag in ("override", "own glass"):
                row = g[tag]
                with_c, without = row["cabin"], row["no_cabin"]
                proto = REPO / f"out/usd/vehicles/{row['kind']}.usda"
                mask = glass_pixels(proto, with_c["t"], g["pose"], run.W, run.H, run.fov, with_c["rec"]["depth"]["depth"])
                a, b, again = rgb_of(with_c["rec"]), rgb_of(without["rec"]), rgb_of(with_c["again"])
                changed = int(((diff_map(a, b) > DIFF_THRESHOLD) & mask).sum())
                noise = int(((diff_map(a, again) > DIFF_THRESHOLD) & mask).sum())
                lt, lw = with_c["t"].location, without["t"].location
                drift = math.dist((lt.x, lt.y, lt.z), (lw.x, lw.y, lw.z))
                lum = a[mask].mean(axis=1) if mask.any() else np.zeros(1)
                stats[tag] = {"kind": row["kind"], "n": int(mask.sum()), "changed": changed, "noise": noise,
                              "drift": drift, "mean": float(lum.mean()), "std": float(lum.std())}
                if mask.any():
                    ys, xs = np.nonzero(mask)
                    region = [xs.min() - 6, ys.min() - 6, xs.max() - xs.min() + 13, ys.max() - ys.min() + 13]
                    crops += [crop_of(a, region), crop_of(b, region)]
            if crops:
                save_sheet("glass_cabin_ab", crops, columns=2)        # per row: with cabin | cabin hidden
            run.notes["glass"] = stats
            o, w = stats["override"], stats["own glass"]
            for tag, s in stats.items():
                print(f"    glass {tag} ({s['kind']}): {s['n']} windshield px, {s['changed']} change when the cabin is "
                      f"hidden (noise {s['noise']}), car pose drift {s['drift']:.3f} m, mean {s['mean']:.1f} "
                      f"std {s['std']:.1f}", flush=True)
            run.check("glass: the cabin is not visible through the override glass (hiding the cabin changes no windshield "
                      "pixel), while it is through the prototype's own glass (the A/B shows the test can see it)",
                      o["n"] > 150 and w["n"] > 150 and o["drift"] < 0.05 and w["drift"] < 0.05
                      and o["changed"] <= o["noise"] + 0.02 * o["n"] and w["changed"] >= 0.15 * w["n"],
                      f"override ({o['kind']}): {o['changed']} of {o['n']} px changed (noise {o['noise']}); own glass "
                      f"({w['kind']}): {w['changed']} of {w['n']} px changed (noise {w['noise']}); luminance mean/std "
                      f"{o['mean']:.1f}/{o['std']:.1f} vs {w['mean']:.1f}/{w['std']:.1f}")
            run.destroy_group()
            run.clear_actors()

        if "lamps" in sections:
            guarded("lamps", lamps_section)
        if "trains" in sections:
            guarded("trains", lambda: run_trains(run))
        if "trains" in sections:
            write_control({})
            run.spawn_group(valdrada.Transform(valdrada.Location(0, 0, 50), valdrada.Rotation(pitch=-30.0)), ("rgb",))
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
            guarded("glass", glass_section)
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
