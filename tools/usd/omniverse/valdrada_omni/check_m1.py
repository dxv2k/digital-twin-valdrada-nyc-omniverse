"""M1 acceptance, driven from the host: the real core, the headless Omniverse renderer with the vehicle pool, 200 ticks.

Starts the headless core (`node tools/core/serve.mjs --port 2012 ... --idle-fps 0`), waits for a free Kit slot (no
other spike/M0/M1/Kit container running), starts the renderer container (`--name m1host --network host`) with the full
`out/usd/scene.usda` and the `FabricWriter` pool, waits for its `render.hello`, then drives the Python API:

  * synchronous mode, fixed_delta_seconds 0.05, the spectator at W 120th St & Amsterdam Ave;
  * `sensor.camera.rgb` + `sensor.camera.semantic_segmentation` (1280x720, fov 90) at one world pose: 25 m up and 25 m
    behind `vehicle.taxi2`'s spawn, looking at it (one sensor group, one capture per tick);
  * `--warmup` unmeasured ticks after the spawn (first-sight prim creation, Fabric attaches, asset/shader compiles),
    then the measured 200 `world.tick()` calls;
  * after the measured run, a paint/recycle probe: spawn/destroy the same kind at the same pose twice per colour.
    A slot belongs to (kind, paint), so a same-colour respawn must reuse the same prim path and draw the same colour,
    and a different colour must be a different prim with a visibly different body;
  * `vehicle.taxi2` on autopilot with `route=["left"]` on Amsterdam's approach.

The sensors are one group at one pose: rgb, semantic and a depth camera (same parent, transform, fov and size), so the
core answers them with one render.capture and the depth plane comes from the same render as the rgb/semantic planes.
Geometry is validated on that depth plane, not on blob identity (instance labels are M2): the taxi's 3D box centre is
projected from the API transform and the depth at that pixel must equal the view-axis depth at which the same pixel's
ray enters the taxi's oriented bounding box (`actor.bounding_box`, API geometry) within 0.5 m. A pixel whose depth is
> 0.5 m NEARER than that entry is occluded (something stands between the camera and the taxi; split by whether the
semantic pixel is `car` or other geometry) and is excluded from the denominator; a depth at/past the far plane is a
background miss. The check passes when >= 90 % of the not-occluded visible ticks hit within 0.5 m. The old
blob-nearest measure is kept as an informational distribution (it conflates occlusion, merging and the junction's
queued cars with geometry error).

Also asserts: every tick delivers all three frames; the wheel prim's Fabric `_worldOrientation` changes between ticks
(read back inside Kit and logged as `m1wheel`); the pool's prim count equals the sum of its per-kind high-water marks
every state; no stale paint; the pool write p50 <= `--write-budget-ms` (default 10 ms, the proposal's S3 bar, printed
with the measured number and the bar) and the tick p95 <= 250 ms; and (with `--ground-labels renderer`, the default)
the hello says `ground_classes renderer`, so the core adds no depth and fills nothing. `--ground-labels core` runs the
proposal's default instead. `--aa` (default off) / `--dlss` (default 0) set the S1-measured RTX settings; the run
also measures the moving taxi's RGB ghost trail between consecutive ticks (`--ghost` frames saved) to justify the AA
choice. Saves rgb / semantic / depth / annotated / ghost PNGs under out/spikes/m1/ and stops the container and core.
`--render-radius` sets the core's VALDRADA_RENDER_RADIUS for the run (the M1 check itself is the default 300 m).

The renderer runs with the pool's view cull (`--frustum-cull`, default on): a vehicle whose bounding sphere is entirely
outside the capture camera's frustum is hidden (`visibility`) and skipped in the pose write, and re-shown with its kept
pose when it re-enters. `--cull-distance` adds a distance rule (0 = off; only honest when the camera cannot resolve the
vehicle, see pools.CullPolicy).

    cd /tmp    # uv fails on the broken /media/ubuntu_data/.venv ancestor symlink from inside the repo
    ~/.local/bin/uv run --no-config --no-project --with numpy python \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_m1.py

Needs docker (the valdrada-omniverse:4.5.0 image), node with the repository's node_modules, and a GPU the container can
use. Run it from anywhere; it resolves the repository root itself.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))          # as PythonAPI/examples/quickstart.py does

import spatialtwin  # noqa: E402
from spatialtwin.png import write_png  # noqa: E402
from spatialtwin.util import project_point  # noqa: E402

IMAGE = "valdrada-omniverse:4.5.0"
# a Kit/Isaac container: by image, or by our own names. (An unanchored substring match would catch e.g. `es3-nvme`.)
KIT_CONTAINER_RE = re.compile(r"^(s[123]|spike|m0|m1|kit|omni)", re.IGNORECASE)
KIT_IMAGE_RE = re.compile(r"valdrada-omniverse|isaac|omniverse", re.IGNORECASE)
CLASSES_JSON = REPO / "tools/usd/omniverse/semantic_classes.json"
OUT = REPO / "out/spikes/m1"
WARMUP_STATES = 20           # prim creation, first attach and the first capture compile are excluded from timings
_FOLLOWERS: list[tuple[subprocess.Popen, object]] = []

def log(msg: str) -> None:
    print(f"[m1check] {msg}", flush=True)

# ---------------------------------------------------------------- docker helpers (as check_m0.py)
def _docker(*args: str, check: bool = True) -> str:
    proc = subprocess.run(["docker", *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout

def _running_containers() -> list[tuple[str, str]]:
    try:
        rows = []
        for line in _docker("ps", "--format", "{{.Names}}\t{{.Image}}").splitlines():
            name, _, image = line.partition("\t")
            if name:
                rows.append((name, image))
        return rows
    except Exception:                                          # noqa: BLE001 - docker unreachable is reported later
        return []

def _wait_kit_slot(own_name: str, limit: float = 2400.0) -> None:
    t0 = time.monotonic()
    while True:
        busy = [n for n, image in _running_containers()
                if n != own_name and (KIT_IMAGE_RE.search(image) or KIT_CONTAINER_RE.search(n))]
        if not busy:
            return
        if time.monotonic() - t0 > limit:
            raise RuntimeError(f"another Kit container still runs after {limit:.0f} s: {', '.join(busy)}")
        log(f"waiting: Kit container(s) running: {', '.join(busy)} (sleep 60)")
        time.sleep(60.0)

def _container_status(name: str) -> str:
    return _docker("inspect", "-f", "{{.State.Status}}", name, check=False).strip() or "absent"

def _container_log_tail(name: str, lines: int = 40) -> str:
    return "\n".join(_docker("logs", "--tail", str(lines), name, check=False).splitlines())

def _start_renderer(name: str, port: int, log_path: Path, scene: str | None = None,
                    renderer_args: list[str] | None = None, env: dict | None = None) -> None:
    _docker("rm", "-f", name, check=False)
    cmd = [
        "run", "-d", "--name", name, "--network", "host", "--runtime", "nvidia", "--ipc", "host",
        "--shm-size", "8g",
        "-e", "NVIDIA_DRIVER_CAPABILITIES=all", "-e", "OMNI_KIT_ACCEPT_EULA=YES", "-e", "OMNI_KIT_ALLOW_ROOT=1",
        "-v", f"{REPO}:/workspace/valdrada:ro",
        "-v", "valdrada-omniverse_omni-cache:/opt/ov",
    ]
    for key, value in (env or {}).items():
        cmd += ["-e", f"{key}={value}"]
    cmd += [
        "--entrypoint", "/usr/local/bin/entrypoint.sh", IMAGE,
        "/opt/isaac/bin/python", "/workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py",
        "--host", "127.0.0.1", "--port", str(port),
    ]
    if scene:
        cmd += ["--scene", scene]
    cmd += list(renderer_args or ())
    log("renderer   : " + " ".join(cmd))
    _docker(*cmd)
    log_path.write_text("")
    handle = open(log_path, "ab")
    follow = subprocess.Popen(["docker", "logs", "-f", name], stdout=handle, stderr=subprocess.STDOUT)
    _FOLLOWERS.append((follow, handle))
    threading.Thread(target=follow.wait, name="m1-docker-logs", daemon=True).start()

def _log_tail(log_path: Path, lines: int = 2) -> str:
    try:
        text = log_path.read_text(errors="replace").splitlines()
    except OSError:
        return ""
    return " | ".join(text[-lines:])[-240:]

# ---------------------------------------------------------------- process helpers
def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False

def _stop_process(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=15)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

def _tail(path: Path, lines: int = 25) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return ""

# ---------------------------------------------------------------- renderer-log telemetry
def _kv_lines(text: str, tag: str) -> list[dict]:
    """`... <tag> a=1 b=2 ...` -> [{...}]; `m1paint`'s old/new keep their commas."""
    out = []
    for line in text.splitlines():
        m = re.search(rf"\b{tag}\b (.*)$", line)
        if not m:
            continue
        body = m.group(1)
        rec = {}
        for key, value in re.findall(r"(\w+)=([^\s]+)", body):
            rec[key] = value
        out.append(rec)
    return out

def _probe_path(text: str, actor_id: int) -> str | None:
    for rec in reversed(_kv_lines(text, "m1wheel")):
        try:
            if int(rec.get("id", -1)) == actor_id:
                return rec.get("path")
        except ValueError:
            continue
    return None

def _paint_events(text: str) -> list[dict]:
    events = []
    for rec in _kv_lines(text, "m1paint"):
        try:
            events.append({"frame": int(rec["frame"]), "path": rec["path"], "actor": int(rec["actor"]),
                           "old": tuple(float(v) for v in rec["old"].split(",")),
                           "new": tuple(float(v) for v in rec["new"].split(","))})
        except (KeyError, ValueError):
            continue
    return events

# ---------------------------------------------------------------- sensor collector
class Collector:
    """Sensor callbacks: decodes the newest frame of each sensor on the network thread and keeps it for the tick."""

    def __init__(self):
        self.lock = threading.Lock()
        self.seen: set[tuple[int, int]] = set()
        self.latest: dict[int, tuple] = {}

    def __call__(self, data) -> None:
        sid, frame = int(data.sensor_id), int(data.frame)
        if isinstance(data, spatialtwin.DepthImage):
            plane = np.frombuffer(data.raw_data, dtype="<f4").reshape(data.height, data.width).copy()
        elif isinstance(data, spatialtwin.SemanticSegmentationImage):
            plane = np.frombuffer(data.raw_data, dtype=np.uint8).reshape(data.height, data.width).copy()
        elif isinstance(data, spatialtwin.Image):
            plane = np.frombuffer(data.raw_data, dtype=np.uint8).reshape(data.height, data.width, 4).copy()
        else:
            return
        with self.lock:
            self.seen.add((sid, frame))
            self.latest[sid] = (frame, plane, data.transform, float(data.fov), int(data.width), int(data.height))

    def has(self, sid: int, frame: int) -> bool:
        with self.lock:
            return (sid, frame) in self.seen

    def get(self, sid: int):
        with self.lock:
            return self.latest.get(sid)

# ---------------------------------------------------------------- image analysis
def _blobs_near(mask: np.ndarray, u: float, v: float, *, radius: float = 120.0, step: int = 2,
                min_area: int = 30) -> list[dict]:
    """The 8-connected components of `mask` inside a window round (u, v): area, centroid, bbox in full-res pixels.

    The window is what makes the selection target-local (the nearest car fragment anywhere in the frame is not the
    taxi). Components are found in the step-subsampled window (cheap) and their area/centroid converted back; the
    subsampling error is well under a pixel, against the check's 5 px bar. `contains` is true when the subsample cell
    under the projected point belongs to the component.
    """
    h, w = mask.shape
    x0, x1 = max(0, int(u) - int(radius)), min(w, int(u) + int(radius) + 1)
    y0, y1 = max(0, int(v) - int(radius)), min(h, int(v) + int(radius) + 1)
    if x1 <= x0 or y1 <= y0:
        return []
    sub = mask[y0:y1:step, x0:x1:step].astype(bool)
    sh, sw = sub.shape
    seen = np.zeros_like(sub)
    pu, pv = int(round(u)), int(round(v))
    pcell = ((pv - y0) // step, (pu - x0) // step) if (x0 <= pu < x1 and y0 <= pv < y1) else None
    out: list[dict] = []
    ys, xs = np.nonzero(sub)
    for yy, xx in zip(ys.tolist(), xs.tolist()):
        if seen[yy, xx]:
            continue
        seen[yy, xx] = True
        stack = [(yy, xx)]
        cells_y: list[int] = []
        cells_x: list[int] = []
        has_point = False
        while stack:
            cy, cx = stack.pop()
            cells_y.append(cy)
            cells_x.append(cx)
            if pcell is not None and (cy, cx) == pcell:
                has_point = True
            for dy in (-1, 0, 1):
                ny = cy + dy
                if ny < 0 or ny >= sh:
                    continue
                for dx in (-1, 0, 1):
                    nx = cx + dx
                    if nx < 0 or nx >= sw or seen[ny, nx] or not sub[ny, nx]:
                        continue
                    seen[ny, nx] = True
                    stack.append((ny, nx))
        area = len(cells_y) * step * step
        if area < min_area:
            continue
        ays = np.asarray(cells_y, np.float64)
        axs = np.asarray(cells_x, np.float64)
        centroid = (x0 + (axs.mean() + 0.5) * step, y0 + (ays.mean() + 0.5) * step)
        bbox = (x0 + int(axs.min()) * step, y0 + int(ays.min()) * step,
                x0 + (int(axs.max()) + 1) * step, y0 + (int(ays.max()) + 1) * step)
        out.append({"area": int(area), "centroid": centroid, "bbox": bbox, "contains": bool(has_point)})
    return out


def _select_blob(mask: np.ndarray, u: float, v: float, *, radius: float = 120.0, min_area: int = 30):
    """The blob the projected point belongs to, else the blob nearest the point among those above `min_area`.

    Returns (blob, contains) or (None, False). Distance is to the blob's bbox (0 when the point is inside it), so a
    projected centre that lands in a glass hole between the body panels still selects its own car, while a fragment of
    an occluding car further away does not.
    """
    blobs = _blobs_near(mask, u, v, radius=radius, min_area=min_area)
    if not blobs:
        return None, False
    containing = [b for b in blobs if b["contains"]]
    if containing:
        return min(containing, key=lambda b: math.hypot(b["centroid"][0] - u, b["centroid"][1] - v)), True

    def bbox_dist(b: dict) -> float:
        x0, y0, x1, y1 = b["bbox"]
        dx = max(x0 - u, 0.0, u - x1)
        dy = max(y0 - v, 0.0, v - y1)
        return math.hypot(dx, dy)

    near = [b for b in blobs if bbox_dist(b) <= radius]
    if not near:
        return None, False
    return min(near, key=bbox_dist), False

def _project(location, camera, width: int, height: int, fov: float):
    p = project_point(location, camera, width, height, fov)
    return (p[0], p[1], p[2]) if p is not None else None


def _expected_obb_depth(actor_transform, bbox, camera, u: float, v: float,
                        width: int, height: int, fov: float) -> float | None:
    """View-axis depth at which the pixel (u, v)'s ray enters the actor's OBB, from the API geometry.

    `project_point` (and the renderer's distance_to_image_plane) measure depth along the camera's +x. The ray through
    (u, v) has camera-body direction (1, -a, -b) with a = (u - w/2)/f, b = (v - h/2)/f, i.e. the parameter t IS the
    view-axis depth. The direction is rotated into the actor's body frame and the origin is transformed there, so the
    slab test runs against `bbox.location +- bbox.extent` (the API's bbox has no rotation; its axes are the actor's).
    Returns None when the ray misses the box or the box is entirely behind the camera.
    """
    if bbox is None or bbox.extent is None:
        return None
    f = width / (2.0 * math.tan(math.radians(fov) / 2.0))
    a = (u - width / 2.0) / f
    b = (v - height / 2.0) / f
    cm = camera.rotation.matrix()                       # camera body -> world (columns forward, left, up)
    d_body = (1.0, -a, -b)
    d_world = tuple(cm[k][0] * d_body[0] + cm[k][1] * d_body[1] + cm[k][2] * d_body[2] for k in range(3))
    am = actor_transform.rotation.matrix()              # actor body -> world
    d = tuple(am[0][i] * d_world[0] + am[1][i] * d_world[1] + am[2][i] * d_world[2] for i in range(3))
    o = actor_transform.inverse_transform_point(camera.location)
    c, e = bbox.location, bbox.extent
    lo = (c.x - e.x, c.y - e.y, c.z - e.z)
    hi = (c.x + e.x, c.y + e.y, c.z + e.z)
    oo = (o.x, o.y, o.z)
    tmin, tmax = -math.inf, math.inf
    for k in range(3):
        if abs(d[k]) < 1e-12:
            if oo[k] < lo[k] or oo[k] > hi[k]:
                return None
            continue
        t1 = (lo[k] - oo[k]) / d[k]
        t2 = (hi[k] - oo[k]) / d[k]
        if t1 > t2:
            t1, t2 = t2, t1
        tmin = max(tmin, t1)
        tmax = min(tmax, t2)
        if tmin > tmax:
            return None
    return float(tmin) if tmax > 0.0 else None


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    """Binary dilation by a square element (the ghost measure ignores a 2 px rim so edges do not count as a trail)."""
    if radius <= 0:
        return mask
    out = np.zeros_like(mask)
    h, w = mask.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            ys, yd = slice(max(0, dy), h + min(0, dy)), slice(max(0, -dy), h + min(0, -dy))
            xs, xd = slice(max(0, dx), w + min(0, dx)), slice(max(0, -dx), w + min(0, -dx))
            out[yd, xd] |= mask[ys, xs]
    return out


def _ghost_fraction(prev: dict | None, rgb: np.ndarray, sem: np.ndarray, car_id: int | None) -> dict | None:
    """How much of the previous tick's taxi silhouette still shows the taxi's colour where no car is drawn.

    `prev` carries the previous taxi's own mask (car-class pixels in its blob that match its median body colour
    within 35 levels) and that colour. A pixel counts as a trail when it is (a) in that previous mask, (b) not a
    car in the current frame (dilated 2 px, so a car that now covers the ghost is not counted as visible), and
    (c) still within 40 levels of the taxi's previous body colour. The ratio is over the previous mask's area:
    1.0 = a whole taxi's worth of trail. Other yellow objects are excluded because the mask is the selected taxi
    blob's own pixels, not a colour search over the frame.
    """
    if prev is None or car_id is None:
        return None
    mask = prev.get("mask")
    if mask is None:
        return None
    area = int(mask.sum())
    if area < 50:
        return None
    sel = mask & ~_dilate(sem == car_id, 2)
    if not sel.any():
        return {"frac": 0.0, "pixels": 0, "area": area}
    d = np.abs(rgb[..., :3].astype(np.int16) - np.asarray(prev["colour"], np.int16)[None, None, :]).max(axis=2)
    n = int((sel & (d <= 40)).sum())
    return {"frac": n / float(area), "pixels": n, "area": area}


def _pct(values: list[float], q: float) -> float:
    return float(np.percentile(values, q)) if values else float("nan")

def _body_patch(rgb: np.ndarray, blob: dict, label_mask: np.ndarray) -> np.ndarray | None:
    """Median RGB of the blob's upper 60 % rows (body panels, not the wheels), over its class pixels only."""
    x0, y0, x1, y1 = blob["bbox"]
    mask = label_mask[y0:y1, x0:x1].copy()
    rows = max(1, int((y1 - y0) * 0.6))
    mask[rows:] = False
    pixels = rgb[y0:y1, x0:x1, :3][mask].astype(np.float32)
    if pixels.size == 0:
        return None
    lum = pixels.dot([0.299, 0.587, 0.114])
    return np.median(pixels[lum >= np.percentile(lum, 35.0)], axis=0)

def _mean_diff(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(np.asarray(a, np.float32) - np.asarray(b, np.float32)).mean())

def _actor_centre(actor, tr=None):
    """The vehicle's 3D box centre in the API's world frame (the axis the blob centroid matches)."""
    tr = tr if tr is not None else actor.get_transform()
    bb = getattr(actor, "bounding_box", None)
    if bb is not None and bb.location is not None:
        return tr.transform_point(bb.location)
    return spatialtwin.Location(tr.location.x, tr.location.y, tr.location.z + 1.0)


def _annotate(rgb: np.ndarray, rec: dict) -> np.ndarray:
    """RGB with a white cross at the projected centre and a red circle at the blob centroid."""
    a = rgb[..., :3].copy()
    u, v = rec["proj"][0], rec["proj"][1]        # proj is (u, v, depth); the cross marks the image point
    cx, cy = rec["centroid"]
    for du in range(-12, 13):                              # projected centre
        for dv in (-1, 0, 1):
            yy, xx = int(round(v)) + dv, int(round(u)) + du
            if 0 <= yy < a.shape[0] and 0 <= xx < a.shape[1]:
                a[yy, xx] = (255, 255, 255)
    for dv in range(-12, 13):
        for du in (-1, 0, 1):
            yy, xx = int(round(v)) + dv, int(round(u)) + du
            if 0 <= yy < a.shape[0] and 0 <= xx < a.shape[1]:
                a[yy, xx] = (255, 255, 255)
    for du in range(-9, 10):                               # blob centroid
        for dv in (-9, 9):
            yy, xx = int(round(cy)) + dv, int(round(cx)) + du
            if 0 <= yy < a.shape[0] and 0 <= xx < a.shape[1]:
                a[yy, xx] = (255, 40, 40)
    for dv in range(-9, 10):
        for du in (-9, 9):
            yy, xx = int(round(cy)) + dv, int(round(cx)) + du
            if 0 <= yy < a.shape[0] and 0 <= xx < a.shape[1]:
                a[yy, xx] = (255, 40, 40)
    return a

# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2012)
    ap.add_argument("--ticks", type=int, default=200)
    ap.add_argument("--container", default="m1host")
    ap.add_argument("--core-timeout", type=float, default=900.0, help="the core's world build")
    ap.add_argument("--renderer-timeout", type=float, default=3600.0, help="Kit start + stage open + hello")
    ap.add_argument("--load-timeout", type=float, default=300.0, help="world.wait_until_loaded")
    ap.add_argument("--probe-attempts", type=int, default=6, help="paint-recycle probe spawns")
    ap.add_argument("--warmup", type=int, default=20,
                    help="unmeasured ticks after the spawn (first-sight prim creation, Fabric attaches, asset/shader "
                         "compiles); the 200 measured ticks start after them")
    ap.add_argument("--ground-labels", choices=("renderer", "core"), default="renderer",
                    help="renderer: the stage labels its own ground and the core fills nothing (the vehicle budget "
                         "runs here); core: the core's ground fill is on (the proposal's default, measured/reported "
                         "separately)")
    ap.add_argument("--frustum-cull", action=argparse.BooleanOptionalAction, default=True,
                    help="let the pool hide vehicles outside the capture camera's frustum (default on)")
    ap.add_argument("--cull-distance", type=float, default=0.0,
                    help="also hide vehicles farther than this from the camera (metres; 0 = off)")
    ap.add_argument("--subframes", type=int, default=2, help="Replicator rt_subframes per capture (2 like M0)")
    ap.add_argument("--aa", choices=("off", "taa", "fxaa", "dlss", "dlaa"), default="off",
                    help="the renderer's /rtx/post/aa/op: off (0, S1's ghost-free and cheapest setting), taa (1), fxaa (2, "
                         "the renderer's own default), dlss (3, Kit's own default profile) or dlaa (4). `taa` meant op 3 "
                         "before 2026-12-11: earlier `--aa taa` evidence is DLSS's")
    ap.add_argument("--dlss", type=int, choices=(0, 1, 2), default=0,
                    help="/rtx/post/dlss/execMode (S1: 0 off; 1/2 cost +28/+60 ms per step)")
    ap.add_argument("--write-budget-ms", type=float, default=10.0,
                    help="the pool-write p50 bar this run is judged against (the proposal's S3 bar is 10 ms; printed "
                         "with the measured number, never silently relaxed)")
    ap.add_argument("--render-radius", type=float, default=0.0,
                    help="the core's VALDRADA_RENDER_RADIUS in metres (0 = the core's own 300 m default; a smaller "
                         "region is a lever for the core/transport share of the tick, measured and reported)")
    ap.add_argument("--renderer-arg", action="append", default=[],
                    help="extra kit_host argument (repeatable)")
    ap.add_argument("--scene", default=None, help="stage the renderer opens (default out/usd/scene.usda)")
    args = ap.parse_args(argv)

    scene_arg = None
    if args.scene:
        scene = Path(args.scene)
        scene = (REPO / scene).resolve() if not scene.is_absolute() else scene.resolve()
        try:
            scene_arg = "/workspace/valdrada/" + str(scene.relative_to(REPO))
        except ValueError:
            log(f"FATAL: --scene {scene} is outside the repository (the renderer mounts {REPO})")
            return 2
        if not scene.exists():
            log(f"FATAL: --scene {scene} does not exist")
            return 2

    if shutil.which("node") is None:
        log("FATAL: node is not on PATH")
        return 2
    if shutil.which("docker") is None:
        log("FATAL: docker is not on PATH")
        return 2
    if _port_open("127.0.0.1", args.port):
        log(f"FATAL: something already listens on 127.0.0.1:{args.port}; refusing to start a second core")
        return 2
    images = _docker("images", "--format", "{{.Repository}}:{{.Tag}}", check=False).splitlines()
    if IMAGE not in images:
        log(f"FATAL: docker image {IMAGE} not found (build tools/usd/omniverse/docker)")
        return 2

    OUT.mkdir(parents=True, exist_ok=True)
    core_log = OUT / "core.log"
    renderer_log = OUT / "renderer.log"
    classes = json.loads(CLASSES_JSON.read_text())
    name_by_id = {int(c["id"]): str(c["name"]) for c in classes}
    rgb_by_id = {int(c["id"]): np.array(c["rgb"], np.uint8) for c in classes}
    id_by_name = {name: cid for cid, name in name_by_id.items()}
    car_id = id_by_name.get("car")

    api = None
    core = None
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    def note(name: str, detail: str = "") -> None:
        print(f"  [info] {name}" + (f" — {detail}" if detail else ""), flush=True)

    try:
        _wait_kit_slot(args.container)
        renderer_args = ["--subframes", str(args.subframes), "--aa", str(args.aa), "--dlss", str(args.dlss),
                         "--cull-distance", str(args.cull_distance),
                         ("--cull-frustum" if args.frustum_cull else "--no-cull-frustum")]
        renderer_env = {}
        if args.ground_labels == "renderer":
            renderer_args.append("--renderer-ground-labels")
            renderer_env["VALDADA_RENDERER_GROUND_LABELS"] = "1"
        else:
            renderer_env["VALDADA_RENDERER_GROUND_LABELS"] = "0"
        renderer_args += list(args.renderer_arg)
        _start_renderer(args.container, args.port, renderer_log, scene_arg,
                        renderer_args=renderer_args, env=renderer_env)

        # ---- the real headless core
        logf = open(core_log, "w")
        env = os.environ.copy()
        env.pop("DISPLAY", None)
        if args.render_radius and args.render_radius > 0:
            env["VALDRADA_RENDER_RADIUS"] = f"{args.render_radius:g}"
        cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", "127.0.0.1",
               "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
        log("core       : " + " ".join(cmd)
            + (f"  (VALDRADA_RENDER_RADIUS={args.render_radius:g})" if args.render_radius else
               "  (VALDRADA_RENDER_RADIUS unset: the core's 300 m)"))
        core = subprocess.Popen(cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env,
                                start_new_session=True)

        deadline = time.monotonic() + args.core_timeout
        world = None
        while time.monotonic() < deadline:
            if core.poll() is not None:
                log(f"FATAL: the core exited (code {core.returncode}); log tail:\n{_tail(core_log)}")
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
            log(f"FATAL: the core did not become ready; log tail:\n{_tail(core_log)}")
            return 2
        log(f"api        : core API {api.get_server_version()} / client {api.get_client_version()}")

        deadline = time.monotonic() + args.renderer_timeout
        t_wait = time.monotonic()
        last_print = 0.0
        renderer_info = None
        while time.monotonic() < deadline:
            status = _container_status(args.container)
            if status not in ("running", "created", "restarting"):
                log(f"FATAL: renderer container is '{status}'; log tail:\n{_container_log_tail(args.container)}")
                return 2
            try:
                info = api.get_server_info()
                for entry in info.get("renderer") or []:
                    if entry.get("renderer") == "omniverse":
                        renderer_info = entry
                        break
            except Exception:                                  # noqa: BLE001 - the core can be busy; retry
                pass
            if renderer_info is not None:
                break
            now = time.monotonic()
            if now - last_print >= 30.0:
                last_print = now
                log(f"waiting    : renderer hello ({now - t_wait:.0f} s); container {status}; "
                    f"log: {_log_tail(renderer_log)}")
            time.sleep(2.0)
        check("renderer attached (render.hello at the core)", renderer_info is not None,
              json.dumps(renderer_info) if renderer_info else f"no omniverse renderer after "
              f"{time.monotonic() - t_wait:.0f} s")
        if renderer_info is None:
            return 1
        log(f"renderer   : {json.dumps(renderer_info)} (after {time.monotonic() - t_wait:.0f} s)")

        # ---- synchronous mode, the spectator and the taxi's spawn on Amsterdam's approach
        settings = spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)
        frame0 = world.apply_settings(settings)
        m = world.get_map()
        here = m.geolocation_to_location(40.80955, -73.95905)
        spec = world.get_spectator()
        spec.set_transform(spatialtwin.Transform(spatialtwin.Location(here.x, here.y, here.z + 60.0),
                                              spatialtwin.Rotation(pitch=-35, yaw=45)))
        lib = world.get_blueprint_library()
        junction = m.get_junctions(center=here, radius=60)[0]
        arms = sorted(junction.arms, key=lambda arm: -arm.lanes)
        avenue = next((arm for arm in arms if arm.lanes >= 4), arms[0])
        north = avenue.heading if -90 < avenue.heading < 90 else ((avenue.heading + 180.0 + 180.0) % 360.0 - 180.0)
        u_ave = spatialtwin.Vector3D(math.cos(math.radians(north)), math.sin(math.radians(north)), 0.0)
        approach = m.get_waypoint(junction.location - u_ave * 45.0, heading=north)
        if approach is None:
            log("FATAL: no approach lane on Amsterdam Ave 45 m south of the junction")
            return 2
        spawn = approach.transform
        fwd = spawn.rotation.get_forward_vector()
        cam_loc = spatialtwin.Location(spawn.location.x - fwd.x * 25.0, spawn.location.y - fwd.y * 25.0,
                                    spawn.location.z + 25.0)
        cam_rot = spatialtwin.Rotation(pitch=-45, yaw=spawn.rotation.yaw)
        cam_pose = spatialtwin.Transform(cam_loc, cam_rot)
        log(f"spawn      : taxi2 approach API ({spawn.location.x:.2f}, {spawn.location.y:.2f}, "
            f"{spawn.location.z:.2f}) yaw {spawn.rotation.yaw:.1f}; junction {junction.id}")
        log(f"camera     : world ({cam_loc.x:.2f}, {cam_loc.y:.2f}, {cam_loc.z:.2f}) pitch -45 yaw "
            f"{spawn.rotation.yaw:.1f} (25 m up, 25 m behind)")

        collector = Collector()
        sensors = {}
        # One group: the core groups sensors by parent + relative transform + fov + image size, so these three are
        # answered by ONE render.capture (rgb + semantic + depth planes from the same render).
        for type_id, key in (("sensor.camera.rgb", "rgb"),
                             ("sensor.camera.semantic_segmentation", "semantic"),
                             ("sensor.camera.depth", "depth")):
            cam_bp = lib.find(type_id)
            cam_bp.set_attribute("image_size_x", 1280)
            cam_bp.set_attribute("image_size_y", 720)
            cam_bp.set_attribute("fov", 90)
            sensor = world.spawn_actor(cam_bp, cam_pose)
            sensor.listen(collector)
            sensors[key] = sensor
        rgb_sid, sem_sid, dep_sid = sensors["rgb"].id, sensors["semantic"].id, sensors["depth"].id
        log(f"actors     : rgb={rgb_sid} semantic={sem_sid} depth={dep_sid} at one world pose "
            f"(1280x720, fov 90; one sensor group -> one capture)")

        loaded = world.wait_until_loaded(timeout=args.load_timeout)
        check("world.wait_until_loaded returned", bool(loaded.get("loaded")), json.dumps(loaded))

        def frames_of(frame: int):
            rgb = collector.get(rgb_sid)
            sem = collector.get(sem_sid)
            dep = collector.get(dep_sid)
            if (rgb is None or sem is None or dep is None
                    or rgb[0] != frame or sem[0] != frame or dep[0] != frame):
                return None
            return rgb, sem, dep

        def next_frames(timeout: float = 10.0):
            deadline_ = time.monotonic() + timeout
            while time.monotonic() < deadline_:
                f = world.tick()
                pair = frames_of(f)
                if pair is not None:
                    return f, pair
            return None

        # ---- the taxi on autopilot with the left turn at W 120th & Amsterdam
        bp = lib.find("vehicle.taxi2")
        veh = world.spawn_actor(bp, spawn)
        veh.set_autopilot(True, route=["left"])
        log(f"actor      : taxi2 id {veh.id} on the approach, autopilot on, route ['left']")

        # ---- warm-up: the first-sight prim creation, the Fabric attaches and the asset/shader compiles are real
        # costs of the first ticks, and the pane counts them once. They are measured here and reported, not hidden in
        # the p95 of the timed window (task: the first-sight spike must not land inside a measured tick).
        warm_ms: list[float] = []
        for i in range(args.warmup):
            t0 = time.perf_counter()
            frame = world.tick()
            warm_ms.append((time.perf_counter() - t0) * 1000.0)
            if (i + 1) % 5 == 0 or i == 0:
                log(f"warmup     : #{i + 1}/{-(-args.warmup)} frame={frame} {warm_ms[-1]:.0f} ms")
        if warm_ms:
            log(f"warmup     : {len(warm_ms)} ticks, first {warm_ms[0]:.0f} ms, max {max(warm_ms):.0f} ms, "
                f"last {warm_ms[-1]:.0f} ms")

        tick_ms: list[float] = []
        tick_frames: list[int] = []
        missing: list[tuple[int, list[str]]] = []
        distances: list[dict] = []          # the informational blob distribution
        depth_records: list[dict] = []      # the asserted depth-plane geometry
        ghost_frac: list[float] = []
        ghost_pairs: list[dict] = []
        ghost_worst = None
        prev_taxi = None
        visible = 0
        best = None
        worst = None
        depth_best = None
        first_sample = None
        car_pixels = []
        for i in range(args.ticks):
            t0 = time.perf_counter()
            frame = world.tick()
            tick_ms.append((time.perf_counter() - t0) * 1000.0)
            tick_frames.append(frame)
            absent = [key for key, sensor in sensors.items() if not collector.has(sensor.id, frame)]
            if absent:
                missing.append((frame, absent))
            pair = frames_of(frame)
            if pair is None:
                continue
            rgb, sem, dep = pair
            tr = veh.get_transform()
            bb = getattr(veh, "bounding_box", None)
            proj = _project(_actor_centre(veh, tr), rgb[2], rgb[4], rgb[5], rgb[3])
            if proj is None or not (0 <= proj[0] < rgb[4] and 0 <= proj[1] < rgb[5]):
                continue
            visible += 1
            car_mask = (sem[1] == car_id) if car_id is not None else None
            if first_sample is None:
                first_sample = {"frame": frame, "rgb": rgb[1].copy(), "sem": sem[1].copy(),
                                "proj": proj, "rec": None}
            uu = min(rgb[4] - 1, max(0, int(proj[0])))
            vv = min(rgb[5] - 1, max(0, int(proj[1])))
            class_here = int(sem[1][vv, uu])
            expected = _expected_obb_depth(tr, bb, dep[2], proj[0], proj[1], dep[4], dep[5], dep[3])
            measured = float(dep[1][vv, uu])
            background = (not math.isfinite(measured)) or measured >= 5000.0
            occluded = expected is not None and not background and measured < expected - 0.5
            hit = (expected is not None and not occluded and not background
                   and abs(measured - expected) <= 0.5)
            depth_records.append({"frame": frame, "proj": proj, "expected": expected, "measured": measured,
                                  "hit": bool(hit), "occluded": bool(occluded), "background": bool(background),
                                  "class": class_here, "occluder_car": bool(occluded and car_mask is not None
                                                                            and car_mask[vv, uu] == 1)})
            if (expected is not None and hit
                    and (depth_best is None or abs(measured - expected) < depth_best["err"])):
                depth_best = {"frame": frame, "err": abs(measured - expected), "expected": expected,
                              "measured": measured, "proj": proj, "depth": dep[1].copy(),
                              "rgb": rgb[1].copy(), "sem": sem[1].copy()}
            if car_mask is not None:
                total_car = int(car_mask.sum())
                car_pixels.append(total_car)
                if i % 10 == 0:
                    x0, y0 = max(0, uu - 120), max(0, vv - 120)
                    win = int(car_mask[y0:vv + 121, x0:uu + 121].sum())
                    log(f"diag       : #{i + 1} frame={frame} car_px={total_car} window_car_px={win} "
                        f"class_at_proj={class_here} depth={measured:.2f} expected="
                        f"{'n/a' if expected is None else f'{expected:.2f}'}")
            blob, contains = (_select_blob(car_mask, proj[0], proj[1])
                              if car_mask is not None else (None, False))
            if blob is None:
                distances.append({"frame": frame, "d": 1e9, "proj": proj, "blob": None, "contains": False})
                prev_taxi = None
                if (i + 1) % 20 == 0 or i == 0:
                    log(f"tick       : #{i + 1} frame={frame} {tick_ms[-1]:.0f} ms no car blob near "
                        f"{proj[0]:.1f},{proj[1]:.1f}; depth hit={hit} occluded={occluded}")
                continue
            cx, cy = blob["centroid"]
            d = math.hypot(cx - proj[0], cy - proj[1])
            rec = {"frame": frame, "d": d, "proj": proj, "centroid": (cx, cy), "area": blob["area"],
                   "contains": bool(contains), "bbox": blob["bbox"], "blob": blob}
            distances.append(rec)
            if best is None or d < best["d"]:
                best = {"d": d, "rec": rec, "rgb": rgb[1].copy(), "sem": sem[1].copy(),
                        "camera": rgb[2], "width": rgb[4], "height": rgb[5], "fov": rgb[3]}
            if worst is None or d > worst["d"]:
                worst = {"d": d, "rec": rec, "rgb": rgb[1].copy(), "sem": sem[1].copy(),
                         "camera": rgb[2], "width": rgb[4], "height": rgb[5], "fov": rgb[3]}
            colour = _body_patch(rgb[1], blob, car_mask) if car_mask is not None else None
            g = _ghost_fraction(prev_taxi, rgb[1], sem[1], car_id) if colour is not None else None
            if g is not None:
                ghost_frac.append(g["frac"])
                if len(ghost_pairs) < 6:
                    ghost_pairs.append({"frame": frame, "frac": g["frac"], "pixels": g["pixels"],
                                        "area": g["area"]})
                if ghost_worst is None or g["frac"] > ghost_worst["frac"]:
                    ghost_worst = {"frac": g["frac"], "pixels": g["pixels"], "frame": frame,
                                   "prev_frame": prev_taxi["frame"], "proj": proj,
                                   "prev_proj": prev_taxi["proj"], "rgb_a": prev_taxi["rgb"].copy(),
                                   "rgb_b": rgb[1].copy(), "sem_b": sem[1].copy()}
            taxi_mask = None
            if colour is not None and car_mask is not None:
                x0, y0, x1, y1 = blob["bbox"]
                sub = car_mask[y0:y1, x0:x1].copy()        # car-class pixels in the selected blob's box
                win = rgb[1][y0:y1, x0:x1, :3].astype(np.int16)
                dcol = np.abs(win - np.asarray(colour, np.int16)[None, None, :]).max(axis=2)
                sub &= dcol <= 35                          # ... that are the taxi's own colour, not a neighbour's
                taxi_mask = np.zeros(sem[1].shape, dtype=bool)
                taxi_mask[y0:y1, x0:x1] = sub
            prev_taxi = {"frame": frame, "bbox": blob["bbox"], "area": blob["area"], "proj": proj,
                         "colour": colour, "mask": taxi_mask, "rgb": rgb[1].copy()} if colour is not None else None
            ghost_txt = "n/a" if g is None else f"{g['frac']:.3f}"
            if (i + 1) % 20 == 0 or i == 0:
                log(f"tick       : #{i + 1} frame={frame} {tick_ms[-1]:.0f} ms taxi_blob_d={d:.2f} px "
                    f"proj={proj[0]:.1f},{proj[1]:.1f} centroid={cx:.1f},{cy:.1f} area={blob['area']} "
                    f"contains={contains}; depth={measured:.2f} expected="
                    f"{'n/a' if expected is None else f'{expected:.2f}'} hit={hit} occluded={occluded} "
                    f"ghost={ghost_txt}")

        # ---- frames, the depth geometry (asserted) and the blob distribution (informational)
        check("every tick delivered rgb, semantic and depth frames", not missing,
              f"bad ticks {missing[:5]}" if missing else f"{args.ticks} ticks x 3 sensors")
        non_occluded = [r for r in depth_records if not r["occluded"]]
        hits = [r for r in non_occluded if r["hit"]]
        errs = [abs(r["measured"] - r["expected"]) for r in non_occluded
                if r["expected"] is not None and not r["background"]]
        depth_rate = (len(hits) / len(non_occluded)) if non_occluded else 0.0
        occ = [r for r in depth_records if r["occluded"]]
        occ_car = sum(1 for r in occ if r["occluder_car"])
        occ_other = len(occ) - occ_car
        occ_by_class = Counter(r["class"] for r in occ)
        occ_names = ", ".join(f"{name_by_id.get(c, c)} {n}" for c, n in occ_by_class.most_common(4)) or "none"
        misses = [r for r in non_occluded if not r["hit"]]
        miss_bg = sum(1 for r in misses if r["background"])
        miss_far = sum(1 for r in misses if r["expected"] is None)
        check("depth at the projected taxi centre within 0.5 m of the API box entry (>=90% of not-occluded ticks)",
              visible >= 30 and len(non_occluded) >= 30 and depth_rate >= 0.90,
              f"visible {visible}/{args.ticks}, recorded {len(depth_records)}, not occluded {len(non_occluded)} "
              f"(occluded {len(occ)}: {occ_car} by a car, {occ_other} by other geometry), hits {len(hits)} "
              f"({depth_rate * 100:.1f}%), misses {len(misses)} (background {miss_bg}, ray/box miss {miss_far}); "
              f"|depth - entry| median {_pct(errs, 50):.3f} m, p95 {_pct(errs, 95):.3f} m, "
              f"max {max(errs) if errs else float('nan'):.3f} m; occluder classes: {occ_names}")

        good = [r for r in distances if r.get("blob") is not None]
        ds = [r["d"] for r in good]
        within = [r for r in good if r["d"] <= 5.0]
        frac = (len(within) / len(good)) if good else 0.0
        contains_rate = (sum(1 for r in good if r.get("contains")) / len(good)) if good else 0.0
        contained = [r for r in good if r.get("contains")]
        uncontained = [r for r in good if not r.get("contains")]
        c_ok = (sum(1 for r in contained if r["d"] <= 5.0) / len(contained)) if contained else 0.0
        u_ok = (sum(1 for r in uncontained if r["d"] <= 5.0) / len(uncontained)) if uncontained else 0.0
        note("blob identity (informational: occlusion/merging at the junction, not geometry)",
             f"visible {visible}/{args.ticks} ticks, blobs {len(good)} (containing the projected centre "
             f"{contains_rate * 100:.0f}%), within 5 px {len(within)}/{len(good)} ({frac * 100:.1f}%; "
             f"containing {c_ok * 100:.0f}%, not containing {u_ok * 100:.0f}%); "
             f"median {statistics.median(ds) if ds else float('nan'):.2f} px, "
             f"p95 {float(np.percentile(ds, 95)) if ds else float('nan'):.2f} px, "
             f"max {max(ds) if ds else float('nan'):.2f} px")

        # ---- renderer telemetry: writes, prims, wheels, paint (the measured run only; the probe comes later)
        time.sleep(2.0)                                   # let docker logs -f flush the last state line
        text = renderer_log.read_text(errors="replace")
        states = _kv_lines(text, "m1state")
        wheels = _kv_lines(text, "m1wheel")
        paints = _paint_events(text)
        captures = _kv_lines(text, "m1capture")
        # the measured window's states only (the dt=0 creation states before the first tick and the warm-up create
        # prims and attach Fabric; they are reported as the warm-up spike, not mixed into the steady-state p50)
        lo = min(tick_frames) if tick_frames else 1
        hi = max(tick_frames) if tick_frames else 1 << 60
        window_states = [r for r in states if r.get("frame", "").isdigit() and lo <= int(r["frame"]) <= hi]
        write_ms = [float(r["ms"]) for r in window_states if "ms" in r]
        slots = [int(r["slots"]) for r in window_states] or [int(r["slots"]) for r in states]
        peak_sum = [int(r["peak_sum"]) for r in window_states if "peak_sum" in r]
        leak_bad = [r for r in window_states if "expect_sum" in r and int(r["slots"]) != int(r["expect_sum"])]
        warm_slots = slots[0] if slots else 0
        stale = int(states[-1].get("stale", -1)) if states else -1
        check("renderer hello declares the renderer's own ground classes (the core fills nothing)",
              args.ground_labels != "renderer" or "ground_classes renderer" in text,
              "hello line: " + next((ln for ln in text.splitlines() if "render.hello" in ln), "(no hello line)"))
        check("every state: pool slots == the batch-rounded per-bucket high-water marks (no leak)",
              bool(states) and not leak_bad,
              f"bad states {len(leak_bad)}" if leak_bad else
              f"{len(window_states)} measured states; slots {warm_slots}..{max(slots) if slots else 0}, "
              f"final {slots[-1] if slots else 0}")
        check("no stale paint events", stale == 0,
              f"pool stale_paint {stale}, repaints {int(states[-1].get('repaints', -1)) if states else -1}")

        rot_total = 0.0
        rot_steps = 0
        wheel_positions = []
        steers = []
        prev_q = None
        for rec in wheels:
            try:
                q = tuple(float(v) for v in rec["q"].split(","))
                p = tuple(float(v) for v in rec["p"].split(","))
            except (KeyError, ValueError):
                continue
            wheel_positions.append(p)
            steers.append(abs(float(rec.get("steer", 0.0))))
            if prev_q is not None:
                dot = abs(sum(a * b for a, b in zip(prev_q, q)))
                ang = 2.0 * math.acos(min(1.0, dot))
                rot_total += ang
                if ang > 1e-3:
                    rot_steps += 1
            prev_q = q
        travel = 0.0
        if len(wheel_positions) >= 2:
            travel = math.hypot(wheel_positions[-1][0] - wheel_positions[0][0],
                                wheel_positions[-1][2] - wheel_positions[0][2])
        check("wheel prim world orientation changes between ticks (Fabric read-back)",
              len(wheels) >= 30 and rot_total > 0.5 and rot_steps >= 0.5 * len(wheels),
              f"{len(wheels)} samples, total {rot_total:.2f} rad over {rot_steps} changing steps; "
              f"wheel travel {travel:.1f} m, max |steer| {max(steers) if steers else 0.0:.3f} rad")

        ordered = sorted(tick_ms)
        p50 = ordered[len(ordered) // 2] if ordered else 0.0
        p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))] if ordered else 0.0
        all_ticks = sorted(warm_ms + tick_ms)
        p95_all = all_ticks[min(len(all_ticks) - 1, int(len(all_ticks) * 0.95))] if all_ticks else 0.0
        check("p95 tick <= 250 ms", p95 <= 250.0,
              f"measured {len(tick_ms)} ticks: p50 {p50:.0f} ms, p95 {p95:.0f} ms, max {max(tick_ms):.0f} ms "
              f"(with the {len(warm_ms)} warm-up ticks: p95 {p95_all:.0f} ms, max {max(all_ticks):.0f} ms)")
        wp50 = float(np.percentile(write_ms, 50)) if write_ms else 0.0
        wp95 = float(np.percentile(write_ms, 95)) if write_ms else 0.0
        def _nums(key):
            return [float(r[key]) for r in window_states if key in r]
        pose_write_ms = _nums("pose_write")
        pose_filter_ms = _nums("pose_filter")
        pose_gather_ms = _nums("pose_gather")
        pose_laid = [int(r["pose_changed"]) for r in window_states if r.get("pose_changed", "").isdigit()]
        pose_cut = [int(r["pose_skipped"]) for r in window_states if r.get("pose_skipped", "").isdigit()]
        state_bytes = [int(r["bytes"]) for r in window_states if r.get("bytes", "").isdigit()]
        budget_ok = 0 < wp50 <= args.write_budget_ms
        check(f"pool write p50 <= {args.write_budget_ms:g} ms (bar; measured p50 / p95)", budget_ok,
              f"{'PASS' if budget_ok else 'FAIL'} against the {args.write_budget_ms:g} ms bar: write p50 "
              f"{wp50:.2f} ms, p95 {wp95:.2f} ms over {len(write_ms)} states; of that the writer call p50 "
              f"{_pct(pose_write_ms, 50):.2f} ms, change filter p50 {_pct(pose_filter_ms, 50):.2f} ms, gather p50 "
              f"{_pct(pose_gather_ms, 50):.2f} ms; pose rows written p50 {_pct([float(v) for v in pose_laid], 50):.0f}, "
              f"skipped p50 {_pct([float(v) for v in pose_cut], 50):.0f} per state; "
              f"live max {max(int(r['live']) for r in states) if states else 0}, "
              f"active max {max(int(r['active']) for r in states) if states else 0}, "
              f"state block p50 {_pct([float(v) for v in state_bytes], 50) / 1024.0:.1f} KiB, "
              f"attaches {max(int(r.get('attach', 0)) for r in states) if states else 0}, "
              f"fallbacks {max(int(r.get('fallbacks', 0)) for r in states) if states else 0}")

        # ---- the capture's own phases (step = the render, read = annotators, convert = protocol planes; cull = the
        # pool's visibility pass) over the measured ticks only
        def _num(rec, key):
            try:
                return float(rec[key])
            except (KeyError, TypeError, ValueError):
                return float("nan")

        measured_caps = captures[len(warm_ms):] if len(captures) > len(warm_ms) else captures
        phase = {key: [v for v in (_num(r, key) for r in measured_caps) if v == v] for key in
                 ("total_ms", "cull_ms", "step", "read", "convert", "ground_ms")}
        phase_med = {k: (float(np.median(v)) if v else float("nan")) for k, v in phase.items()}
        drawn = [int(r["drawn"]) for r in measured_caps if r.get("drawn", "").isdigit()]
        culled = [int(r["culled"]) for r in measured_caps if r.get("culled", "").isdigit()]
        tris = [int(r["tris"]) for r in measured_caps if r.get("tris", "").isdigit()]
        log(f"phases     : {len(measured_caps)} measured captures; median TOTAL {phase_med['total_ms']:.1f} ms = "
            f"cull {phase_med['cull_ms']:.2f} + step {phase_med['step']:.1f} + read {phase_med['read']:.1f} + "
            f"convert {phase_med['convert']:.1f} ms"
            + ("; core ground fill ON (its cost is in the tick, not in this renderer-side split)"
               if args.ground_labels == "core" else "; no core ground fill"))
        log(f"drawn      : median {int(np.median(drawn)) if drawn else 0} vehicles drawn, "
            f"{int(np.median(culled)) if culled else 0} culled; median {int(np.median(tris)) if tris else 0:,} "
            f"triangles in the capture"
            + (f"; active max {max(int(r['active']) for r in states) if states else 0}" if states else ""))
        # tick = the renderer's own capture total + what is not the capture: the core's step/state build, transport,
        # the host's request/reply handling and the client's state decode + pool apply. Paired by frame.
        cap_total = {}
        for r in measured_caps:
            if r.get("frame", "").isdigit():
                cap_total[int(r["frame"])] = _num(r, "total_ms")
        residual = [tick_ms[i] - cap_total[tick_frames[i]] for i in range(len(tick_ms))
                    if tick_frames[i] in cap_total and math.isfinite(cap_total[tick_frames[i]])]
        residual_p50 = _pct(residual, 50)
        residual_p95 = _pct(residual, 95)
        log(f"breakdown  : tick p50 {p50:.0f} = capture p50 {phase_med['total_ms']:.0f} + "
            f"core/transport/state p50 {residual_p50:.0f} ms (p95 {residual_p95:.0f}); state block p50 "
            f"{_pct([float(v) for v in state_bytes], 50) / 1024.0:.1f} KiB, pool apply p50 {wp50:.1f} ms")

        # ---- sample frames
        if best is not None:
            rgb, sem = best["rgb"], best["sem"]
            pal = np.zeros((256, 3), np.uint8)
            for cid, colour in rgb_by_id.items():
                pal[cid] = colour
            write_png(str(OUT / "rgb.png"), rgb.shape[1], rgb.shape[0],
                      np.ascontiguousarray(rgb[..., :3]).tobytes(), 3)
            write_png(str(OUT / "semantic.png"), sem.shape[1], sem.shape[0],
                      np.ascontiguousarray(pal[sem]).tobytes(), 3)
            annotated = _annotate(rgb, best["rec"])
            write_png(str(OUT / "rgb_projected.png"), annotated.shape[1], annotated.shape[0],
                      np.ascontiguousarray(annotated).tobytes(), 3)
            log(f"samples    : {OUT / 'rgb.png'}, {OUT / 'semantic.png'}, {OUT / 'rgb_projected.png'} "
                f"(frame {best['rec']['frame']}, centre {best['rec']['proj'][0]:.1f},"
                f"{best['rec']['proj'][1]:.1f}, blob {best['rec']['centroid'][0]:.1f},"
                f"{best['rec']['centroid'][1]:.1f}, d {best['rec']['d']:.2f} px, area {best['rec']['area']} px)")
            if worst is not None and worst["rec"]["frame"] != best["rec"]["frame"]:
                write_png(str(OUT / "rgb_worst.png"), worst["rgb"].shape[1], worst["rgb"].shape[0],
                          np.ascontiguousarray(_annotate(worst["rgb"], worst["rec"])).tobytes(), 3)
                log(f"samples    : {OUT / 'rgb_worst.png'} (frame {worst['rec']['frame']}, d "
                    f"{worst['rec']['d']:.2f} px, area {worst['rec']['area']} px)")
        else:
            check("a taxi frame with a car blob was found for the PNGs", False,
                  f"no visible blob in any frame; car pixels per frame median "
                  f"{int(np.median(car_pixels)) if car_pixels else 0}, first frame written for inspection")
            if first_sample is not None:
                rgb, sem = first_sample["rgb"], first_sample["sem"]
                pal = np.zeros((256, 3), np.uint8)
                for cid, colour in rgb_by_id.items():
                    pal[cid] = colour
                write_png(str(OUT / "rgb.png"), rgb.shape[1], rgb.shape[0],
                          np.ascontiguousarray(rgb[..., :3]).tobytes(), 3)
                write_png(str(OUT / "semantic.png"), sem.shape[1], sem.shape[0],
                          np.ascontiguousarray(pal[sem]).tobytes(), 3)
                log(f"samples    : {OUT / 'rgb.png'}, {OUT / 'semantic.png'} (first measured frame "
                    f"{first_sample['frame']}, projected centre {first_sample['proj'][0]:.1f},"
                    f"{first_sample['proj'][1]:.1f})")

        if depth_best is not None:
            depth_mm = np.clip(np.asarray(depth_best["depth"], np.float32) * 1000.0, 0, 65535).astype(">u2")
            write_png(str(OUT / "depth.png"), depth_mm.shape[1], depth_mm.shape[0],
                      depth_mm.tobytes(), 1, 16)
            log(f"samples    : {OUT / 'depth.png'} (frame {depth_best['frame']}, depth "
                f"{depth_best['measured']:.2f} m vs API box entry {depth_best['expected']:.2f} m, "
                f"|err| {depth_best['err']:.3f} m; 16-bit millimetres)")
        if ghost_worst is not None:
            for key, suffix in (("rgb_a", "a"), ("rgb_b", "b")):
                img = ghost_worst[key]
                write_png(str(OUT / f"rgb_ghost_{suffix}.png"), img.shape[1], img.shape[0],
                          np.ascontiguousarray(img[..., :3]).tobytes(), 3)
            log(f"samples    : {OUT / 'rgb_ghost_a.png'} (frame {ghost_worst['prev_frame']}), "
                f"{OUT / 'rgb_ghost_b.png'} (frame {ghost_worst['frame']}) — the worst ghost pair, trail "
                f"{ghost_worst['frac'] * 100:.1f}% of the taxi area")
        if ghost_frac:
            log(f"ghost      : {len(ghost_frac)} consecutive taxi pairs; taxi-colour trail outside the current cars, "
                f"fraction of the previous taxi area: median {_pct(ghost_frac, 50) * 100:.2f}%, "
                f"p95 {_pct(ghost_frac, 95) * 100:.2f}%, max {max(ghost_frac) * 100:.2f}% "
                f"(S1: TAA k2 ghost mean 0.516, AA off k2 0.022 on a teleport; a moving car's trail is smaller)")
        else:
            log("ghost      : no consecutive visible taxi pair (no trail measured)")

        # ---- paint/recycle probe (after the measured run): the same kind at the same pose, twice per colour.
        # A slot belongs to (kind, paint), so a same-colour spawn must reuse the same prim path and draw the same
        # colour, and a different colour must be a different prim with a visibly different body. The moving
        # population is emptied first so other cars cannot occlude the probe; parked vehicles stay.
        ambient = world.get_ambient_traffic()
        world.set_ambient_traffic(vehicles=0, walkers=0)
        for _ in range(3):
            next_frames()
        log(f"probe      : ambient traffic 0 (was {ambient}); parked vehicles stay")
        probe = {"spawns": 0, "samples": [], "same": [], "diff": []}
        mini = lib.find("vehicle.mini")
        colours = ("220,30,30", "220,30,30", "230,230,225", "230,230,225", "30,30,30", "30,30,30")
        for attempt in range(min(args.probe_attempts, len(colours))):
            mini.set_attribute("color", colours[attempt])
            probe_veh = world.try_spawn_actor(mini, spawn)
            if probe_veh is None:
                log(f"probe      : spawn attempt {attempt + 1} failed; waiting a tick")
                next_frames()
                continue
            probe["spawns"] += 1
            got = None
            for _ in range(4):
                pair = next_frames()
                if pair is None:
                    continue
                frame, (rgb, sem, _dep) = pair
                proj = _project(_actor_centre(probe_veh), rgb[2], rgb[4], rgb[5], rgb[3])
                if proj is None or not (0 <= proj[0] < rgb[4] and 0 <= proj[1] < rgb[5]):
                    continue
                blob, _contains = (_select_blob(sem[1] == car_id, proj[0], proj[1])
                                   if car_id is not None else (None, False))
                if blob is None or blob["area"] < 150:
                    continue
                patch = _body_patch(rgb[1], blob, sem[1] == car_id)
                if patch is None:
                    continue
                got = {"frame": frame, "patch": patch, "area": blob["area"]}
                break
            add = None
            for _ in range(15):                       # the host's m1add line for this actor
                for rec in reversed(_kv_lines(renderer_log.read_text(errors="replace"), "m1add")):
                    try:
                        if int(rec.get("actor", -1)) == probe_veh.id:
                            add = {"path": rec.get("path"),
                                   "col": tuple(float(v) for v in rec.get("col", "").split(","))}
                            break
                    except ValueError:
                        continue
                if add is not None:
                    break
                time.sleep(0.1)
            log(f"probe      : attempt {attempt + 1} actor {probe_veh.id} slot={add['path'] if add else None} "
                f"col={add['col'] if add else None} visible={got is not None} "
                f"area={got['area'] if got else 0}")
            if got is not None and add is not None:
                probe["samples"].append({"frame": got["frame"], "path": add["path"], "col": add["col"],
                                         "rgb": [round(float(x), 2) for x in got["patch"]]})
            probe_veh.destroy()
            for _ in range(3):
                next_frames()

        for i in range(len(probe["samples"])):
            for j in range(i + 1, len(probe["samples"])):
                a, b = probe["samples"][i], probe["samples"][j]
                delta = _mean_diff(np.asarray(a["rgb"]), np.asarray(b["rgb"]))
                colour_delta = max(abs(x - y) for x, y in zip(a["col"], b["col"]))
                if a["path"] == b["path"]:
                    probe["same"].append(delta)
                elif colour_delta > 0.15:
                    probe["diff"].append(delta)
        same_max = max(probe["same"]) if probe["same"] else None
        diff_min = min(probe["diff"]) if probe["diff"] else None
        check("paint is per slot: a same-colour reuse keeps its prim and paint; a new colour draws differently",
              len(probe["samples"]) >= 3 and bool(probe["same"]) and same_max is not None and same_max < 5.0
              and bool(probe["diff"]) and diff_min is not None and diff_min > 5.0,
              f"{probe['spawns']} spawns, {len(probe['samples'])} sampled; same-slot |delta| max "
              f"{'n/a' if same_max is None else round(same_max, 1)} px-level, different-colour min "
              f"{'n/a' if diff_min is None else round(diff_min, 1)}; samples {probe['samples']}")
        log(f"probe      : slots {[s['path'] for s in probe['samples']]}; "
            f"colours {[s['col'] for s in probe['samples']]}")

        # ---- summary
        failed = [c for c in checks if not c[1]]
        max_tick = max(tick_ms) if tick_ms else 0.0
        max_all = max(all_ticks) if all_ticks else 0.0
        warm_first = warm_ms[0] if warm_ms else 0.0
        warm_max = max(warm_ms) if warm_ms else 0.0
        warm_last = warm_ms[-1] if warm_ms else 0.0
        live_max = max((int(r["live"]) for r in states if r.get("live", "").isdigit()), default=0)
        active_max = max((int(r["active"]) for r in states if r.get("active", "").isdigit()), default=0)
        repaints = int(states[-1].get("repaints", 0)) if states else 0
        ds_median = statistics.median(ds) if ds else float("nan")
        ds_p95 = _pct(ds, 95)
        ds_max = max(ds) if ds else float("nan")
        print()
        print("=== summary ===")
        print(f"{'core':<18}node tools/core/serve.mjs --port {args.port} --seed 1 --idle-fps 0"
              + (f" (VALDRADA_RENDER_RADIUS={args.render_radius:g} m)" if args.render_radius else ""))
        print(f"{'renderer':<18}{json.dumps(renderer_info)}")
        print(f"{'settings':<18}aa {args.aa}, dlss {args.dlss}, rt_subframes {args.subframes}; cull frustum "
              f"{args.frustum_cull} distance {args.cull_distance:g} m; write bar {args.write_budget_ms:g} ms")
        print(f"{'timed window':<18}{len(tick_ms)} ticks (after {len(warm_ms)} warm-up ticks) p50 {p50:.0f} ms "
              f"p95 {p95:.0f} ms max {max_tick:.0f} ms; all ticks p95 {p95_all:.0f} ms max {max_all:.0f} ms")
        print(f"{'warm-up':<18}{len(warm_ms)} ticks, first {warm_first:.0f} ms, max {warm_max:.0f} ms, "
              f"last {warm_last:.0f} ms")
        print(f"{'breakdown':<18}tick p50 {p50:.0f} = capture p50 {phase_med['total_ms']:.1f} + "
              f"core/transport/state p50 {residual_p50:.0f} ms (p95 {residual_p95:.0f}); state block p50 "
              f"{_pct([float(v) for v in state_bytes], 50) / 1024.0:.1f} KiB, pool apply p50 {wp50:.1f} ms")
        print(f"{'capture':<18}median total {phase_med['total_ms']:.1f} ms = cull {phase_med['cull_ms']:.2f} + "
              f"step {phase_med['step']:.1f} + read {phase_med['read']:.1f} + convert "
              f"{phase_med['convert']:.1f} ms over {len(measured_caps)} captures"
              + ("; core ground fill ON" if args.ground_labels == "core" else "; no core ground fill"))
        print(f"{'drawn':<18}median {int(np.median(drawn)) if drawn else 0} vehicles drawn / "
              f"{int(np.median(culled)) if culled else 0} culled; {int(np.median(tris)) if tris else 0:,} triangles")
        print(f"{'pool write':<18}p50 {wp50:.2f} ms p95 {wp95:.2f} ms over {len(write_ms)} measured states vs the "
              f"{args.write_budget_ms:g} ms bar ({'PASS' if 0 < wp50 <= args.write_budget_ms else 'FAIL'}); writer "
              f"call p50 {_pct(pose_write_ms, 50):.2f} ms, filter p50 {_pct(pose_filter_ms, 50):.2f} ms; poses "
              f"written p50 {_pct([float(v) for v in pose_laid], 50):.0f}, skipped p50 "
              f"{_pct([float(v) for v in pose_cut], 50):.0f} per state")
        print(f"{'states':<18}{len(states)}; live max {live_max}, active max {active_max}, slots final "
              f"{slots[-1] if slots else 0}, repaints {repaints}, stale {stale}")
        print(f"{'wheels':<18}{len(wheels)} Fabric samples, total rotation {rot_total:.2f} rad, travel {travel:.1f} m")
        print(f"{'depth check':<18}visible {visible}/{args.ticks}, not occluded {len(non_occluded)} "
              f"(occluded {len(occ)}: {occ_car} car / {occ_other} other), hits {len(hits)}/"
              f"{len(non_occluded)} ({depth_rate * 100:.1f}%); |err| median {_pct(errs, 50):.3f} m, "
              f"p95 {_pct(errs, 95):.3f} m")
        print(f"{'blob info':<18}blobs {len(good)}, <5 px {len(within)} ({frac * 100:.1f}%), median "
              f"{ds_median:.2f} px, p95 {ds_p95:.2f} px, max {ds_max:.2f} px")
        if ghost_frac:
            print(f"{'ghost':<18}{len(ghost_frac)} consecutive pairs, trail median "
                  f"{_pct(ghost_frac, 50) * 100:.2f}% p95 {_pct(ghost_frac, 95) * 100:.2f}% max "
                  f"{max(ghost_frac) * 100:.2f}% of the taxi area (aa {args.aa}, subframes {args.subframes})")
        else:
            print(f"{'ghost':<18}not measured (no consecutive visible taxi pair)")
        print(f"{'paint probe':<18}{probe['spawns']} spawns, {len(probe['samples'])} sampled; same-colour max "
              f"{'n/a' if same_max is None else round(same_max, 1)}, different-colour min "
              f"{'n/a' if diff_min is None else round(diff_min, 1)}")
        print(f"{'checks':<18}{len(checks) - len(failed)}/{len(checks)} passed")
        print()
        if failed:
            print(f"RESULT: {len(failed)} of {len(checks)} checks FAILED", file=sys.stderr)
            for name, _, detail in failed:
                print(f"  FAIL {name}: {detail}", file=sys.stderr)
            return 1
        print(f"RESULT: all {len(checks)} checks passed")
        return 0
    finally:
        tail = _container_log_tail(args.container) if "args" in locals() else ""
        if api is not None:
            try:
                api.close()
            except Exception:                                  # noqa: BLE001
                pass
        _docker("stop", "-t", "60", args.container, check=False)
        _docker("rm", "-f", args.container, check=False)
        _stop_process(core)
        for follow, handle in _FOLLOWERS:
            if follow.poll() is None:
                follow.terminate()
            try:
                handle.close()
            except Exception:                                  # noqa: BLE001
                pass
        _FOLLOWERS.clear()
        log(f"stopped    : container {args.container}, core pid {core.pid if core else '?'}; "
            f"logs {core_log} / {renderer_log}")
        if tail:
            print(f"--- renderer log tail ---\n{tail}")

if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
