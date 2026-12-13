"""Check the core's ground-class fill against the REAL headless core, without Kit or a GPU.

The core (docs-vitepress/specs/render-protocol.md section 11) fills the classes of the ground a renderer leaves unlabelled, from
the frame's depth. It used to do so for `renderer: "unreal"` only; it now takes a hello field `ground_classes`
(`"core"` / `"renderer"`) and treats `renderer: "omniverse"` as opting in by default. This driver starts
`tools/core/serve.mjs` on a chosen port, attaches a stub renderer built on `valdrada_omni.RendererClient` whose
`render.result` is a synthetic semantic plane (all 0, unlabelled) and a synthetic plane-depth plane (flat ground seen
from 3 m up), and reads the semantic camera back through the real Python API.

Cases (one renderer at a time on the same core):

  1. `renderer: "omniverse"`, hello without the field -> the capture asks for `depth`, the plane comes back filled;
  2. `renderer: "omniverse"`, `ground_classes: "renderer"` -> no `depth`, no fill;
  3. `renderer: "unreal"`, hello without the field -> as before: `depth` added, plane filled;
  4. `renderer: "threejs"`, `ground_classes: "core"` -> the field opts any renderer in;
  5. the booleans: `true` == `"core"` (filled) and `false` == `"renderer"` (no depth, no fill);
  6. an unknown value (`"sometimes"`) -> the core warns once in its log and takes the renderer's default;
  7. a semantic + depth camera at one pose -> one capture carries both planes, `depth` is kept in the answer and the
     stub's `depth_max` reaches the Python API (`DepthImage.depth_max`);
  8. an omniverse hello whose `outputs` omit `depth` -> the core asks no depth and fills nothing, and does not crash
     (`groundFill` needs the frame's depth; the semantic plane keeps the stub's class 0);
  9. `renderer: "unreal"`, `ground_classes: "renderer"` -> no `depth`, no fill;
 10. sky pixels at `depth_max` (the stub's top 40 rows) -> not filled as ground.

Every case injects a class-4 stripe the stub labelled itself and checks the fill left it alone. A further case restarts
the core with `VALDRADA_GROUND_CLASSES=0` (unless `--skip-disabled`) and checks that the fill is off for the same
omniverse hello.

    ~/.local/bin/uv run --no-config --no-project --with numpy python \
        tools/usd/omniverse/valdrada_omni/check_ground_classes.py

Nothing here touches Kit: the plane is synthesis and the class counts are the core's own answer.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))                 # tools/usd/omniverse: import valdrada_omni
sys.path.insert(0, str(REPO / "PythonAPI"))          # as PythonAPI/examples/quickstart.py does

from valdrada_omni import protocol                                   # noqa: E402
from valdrada_omni.client import CaptureReply, RendererClient        # noqa: E402

# core/api/render.mjs KIND_CLASS: the streamer's surface kinds -> the semantic table's ids
KIND_CLASS = {"asphalt": 3, "sidewalk": 4, "busred": 10, "gutter": 11, "brick": 13, "plaza": 13,
              "path": 14, "gravel": 14, "grass": 16, "grassU": 16}
TERRAIN_CLASS = 15
FILL_CLASSES = sorted(set(KIND_CLASS.values()) | {TERRAIN_CLASS})
HEIGHT_ABOVE_GROUND = 3.0
WIDTH, HEIGHT = 320, 180
HORIZONTAL_FOV = 60.0
DEPTH_MAX = 20000.0
PORT = 2015

# ---------------------------------------------------------------- geometry
def quat_matrix(q) -> np.ndarray:
    """Three.js `Vector3.applyQuaternion`: the rotation matrix of the capture camera's quaternion."""
    x, y, z, w = (float(v) for v in q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ])


def plane_depth(camera: dict, width: int, height: int, ground_y: float, depth_max: float) -> np.ndarray:
    """A flat ground plane `ground_y` in the renderer's frame, as the capture's depth_f32 plane (metres along the view
    axis). The ray construction is render.mjs groundClasses': forward (0,0,-1), right (1,0,0), up (0,1,0) turned by the
    camera's quaternion, tanX from the vertical fov and the aspect, tanY from the frame's."""
    R = quat_matrix(camera["quat"])
    right, up, fwd = R[:, 0], R[:, 1], -R[:, 2]
    tan_y = np.tan(np.deg2rad(float(camera["fov_y_deg"])) / 2.0)
    tan_x = tan_y * float(camera.get("aspect") or width / height)
    nx = ((2.0 * (np.arange(width) + 0.5)) / width - 1.0) * tan_x
    ny = (1.0 - (2.0 * (np.arange(height) + 0.5)) / height) * tan_y
    dy = fwd[1] + nx[None, :] * right[1] + ny[:, None] * up[1]
    out = np.full((height, width), float(depth_max), np.float32)
    ok = dy < -1e-3                       # the ray points down, so it meets the ground plane
    out[ok] = (float(camera["pos"][1]) - ground_y) / -dy[ok]
    out[(out <= 0.0) | (out >= depth_max * 0.999)] = float(depth_max)
    return out

# ---------------------------------------------------------------- the stub renderer
class GroundStub(RendererClient):
    """Answers every capture with a synthetic semantic plane and the plane-depth of a flat ground `ground_y` high.

    The plane is unlabelled (0) except `labelled_cols` columns on the left, which carry `labelled_class`: pixels the
    renderer labelled itself, which the core's fill must leave alone.
    """

    def __init__(self, host: str, port: int, *, renderer: str, ground_classes: str | bool | None, ground_y: float,
                 labelled_class: int = 4, labelled_cols: int = 16,
                 outputs=protocol.OUTPUTS, sky_rows: int = 0):
        self.ground_classes = ground_classes
        self.ground_y = float(ground_y)
        self.labelled_class = int(labelled_class)
        self.labelled_cols = int(labelled_cols)
        self.sky_rows = int(sky_rows)
        self.labelled_pixels = 0
        self.depth_max_sent: float | None = None
        self.captures: list[dict] = []
        self.hello_seen = threading.Event()
        self.lock = threading.Lock()
        super().__init__(host, port, handlers=self, outputs=list(outputs), renderer=renderer,
                         version="ground-class-test", tier="high")

    # the hello with the optional field
    def send_hello(self) -> bool:
        params = protocol.hello_params(self.outputs, renderer=self.renderer, version=self.version,
                                       max_size=self.max_size, tier=self.tier, amodal=self.amodal)
        if self.ground_classes is not None:
            params["ground_classes"] = self.ground_classes
        return self.send(protocol.METHOD_HELLO, params)

    def on_hello(self, hello) -> None:
        self.hello_seen.set()

    def on_capture(self, request) -> CaptureReply:
        width, height = int(request.width), int(request.height)
        with self.lock:
            self.captures.append({"capture": request.capture, "frame": request.frame,
                                  "outputs": list(request.outputs), "width": width, "height": height,
                                  "camera": dict(request.camera)})
        planes: dict[str, bytes] = {}
        for output in request.outputs:
            if output == "semantic":
                plane = np.zeros((height, width), np.uint8)
                cols = min(self.labelled_cols, width)
                plane[:, :cols] = self.labelled_class
                self.labelled_pixels = cols * height
                planes["semantic"] = protocol.class_u8(plane)
            elif output == "depth":
                depth = plane_depth(request.camera, width, height, self.ground_y, DEPTH_MAX)
                if self.sky_rows:
                    depth[:min(self.sky_rows, height)] = DEPTH_MAX     # sky: the far plane, no ground hit
                planes["depth"] = protocol.depth_f32(depth)
            elif output == "rgb":
                planes["rgb"] = protocol.rgba8(np.full((height, width, 4), 32, np.uint8))
            else:
                return CaptureReply(protocol.error_result_params(
                    request.capture, "unsupported_output", f"the test stub serves no {output}",
                    frame=request.frame))
        self.depth_max_sent = DEPTH_MAX if "depth" in request.outputs else None
        params, blobs = protocol.build_result(request, planes, labels=None,
                                              depth_max=self.depth_max_sent,
                                              timing={"stub": True})
        return CaptureReply(params, blobs)

    def take_captures(self) -> list[dict]:
        with self.lock:
            out, self.captures = self.captures, []
        return out

# ---------------------------------------------------------------- the API camera
class SemanticSink:
    """The semantic camera's listen callback: the last class_u8 frame, rows top to bottom."""

    def __init__(self):
        self.lock = threading.Lock()
        self.frame: int | None = None
        self.plane: np.ndarray | None = None
        self.count = 0
        self.ev = threading.Event()

    def __call__(self, data) -> None:
        plane = np.frombuffer(data.raw_data, np.uint8).reshape(data.height, data.width).copy()
        with self.lock:
            self.plane, self.frame = plane, int(data.frame)
            self.count += 1
        self.ev.set()

    def take(self) -> None:
        with self.lock:
            self.plane, self.frame = None, None
        self.ev.clear()

    def wait(self, timeout: float = 30.0) -> bool:
        return self.ev.wait(timeout)

class DepthSink:
    """The depth camera's listen callback: the last depth_f32 frame and the params' depth_max."""

    def __init__(self):
        self.lock = threading.Lock()
        self.frame: int | None = None
        self.plane: np.ndarray | None = None
        self.depth_max: float | None = None
        self.ev = threading.Event()

    def __call__(self, data) -> None:
        plane = np.frombuffer(data.raw_data, "<f4").reshape(data.height, data.width).copy()
        with self.lock:
            self.plane, self.frame = plane, int(data.frame)
            self.depth_max = float(data.depth_max)
        self.ev.set()

    def take(self) -> None:
        with self.lock:
            self.plane, self.frame, self.depth_max = None, None, None
        self.ev.clear()

    def wait(self, timeout: float = 30.0) -> bool:
        return self.ev.wait(timeout)

# ---------------------------------------------------------------- process helpers
def port_open(host: str, port: int) -> bool:
    import socket
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def start_core(port: int, *, disabled: bool) -> tuple[subprocess.Popen, Path, object]:
    log_path = Path(tempfile.mkstemp(prefix="valdrada-core-", suffix=".log")[1])
    logf = open(log_path, "w")
    env = os.environ.copy()
    env.pop("DISPLAY", None)                     # env -u DISPLAY: the headless core needs no X
    if disabled:
        env["VALDRADA_GROUND_CLASSES"] = "0"
    cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(port), "--host", "127.0.0.1",
           "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
    proc = subprocess.Popen(cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env,
                            start_new_session=True)
    return proc, log_path, logf


def stop_core(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=5)


def tail(path: Path, lines: int = 30) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return ""

# ---------------------------------------------------------------- the check
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--ready-timeout", type=float, default=240.0)
    ap.add_argument("--load-timeout", type=float, default=300.0)
    ap.add_argument("--skip-disabled", action="store_true", help="do not rerun with VALDRADA_GROUND_CLASSES=0")
    args = ap.parse_args(argv)

    if shutil.which("node") is None:
        print("FATAL: node is not on PATH", file=sys.stderr)
        return 2
    if not (REPO / "tools/core/serve.mjs").exists():
        print(f"FATAL: {REPO}/tools/core/serve.mjs not found", file=sys.stderr)
        return 2
    if port_open(args.host, args.port):
        print(f"FATAL: something already listens on {args.host}:{args.port}", file=sys.stderr)
        return 2

    checks: list[tuple[str, bool, str]] = []

    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    import spatialtwin

    def run_cases(disabled: bool) -> bool:
        label = "VALDRADA_GROUND_CLASSES=0" if disabled else "fill on"
        proc, log_path, logf = start_core(args.port, disabled=disabled)
        api = None
        stub = None
        try:
            deadline = time.monotonic() + args.ready_timeout
            world = None
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    print(f"FATAL: the core exited ({proc.returncode}); log tail:\n{tail(log_path)}", file=sys.stderr)
                    return False
                try:
                    api = spatialtwin.Client(args.host, args.port, timeout=3.0)
                    api.set_timeout(600.0)
                    world = api.get_world()
                    break
                except (ConnectionError, TimeoutError, OSError, spatialtwin.SpatialTwinError):
                    if api is not None:
                        api.close()
                        api = None
                    time.sleep(1.0)
            if world is None:
                print(f"FATAL: the core did not become ready; log tail:\n{tail(log_path)}", file=sys.stderr)
                return False
            print(f"\n=== {label}: core {args.host}:{args.port}, API {api.get_server_version()} ===")

            world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
            m = world.get_map()
            here = m.geolocation_to_location(40.80955, -73.95905)
            pts = m.get_spawn_points(center=here, radius=60.0, spacing=20.0)
            if not pts:
                raise RuntimeError("no spawn point within 60 m of W 120th St & Amsterdam Ave")
            anchor = pts[0].location
            surface = m.get_surface(anchor)
            ground_y = float(surface["height"])
            kind = surface.get("kind")
            expected = KIND_CLASS.get(kind, TERRAIN_CLASS)
            print(f"anchor     : API ({anchor.x:.2f}, {anchor.y:.2f}) surface {kind!r} at {ground_y:.3f} m "
                  f"-> expected class {expected}")

            lib = world.get_blueprint_library()
            cam_bp = lib.find("sensor.camera.semantic_segmentation")
            cam_bp.set_attribute("image_size_x", WIDTH)
            cam_bp.set_attribute("image_size_y", HEIGHT)
            cam_bp.set_attribute("fov", HORIZONTAL_FOV)
            cam_pose = spatialtwin.Transform(
                spatialtwin.Location(anchor.x, anchor.y, ground_y + HEIGHT_ABOVE_GROUND),
                spatialtwin.Rotation(pitch=-89.5, yaw=0.0))
            cam = world.spawn_actor(cam_bp, cam_pose)
            sink = SemanticSink()
            listening = False
            loaded = world.wait_until_loaded(timeout=args.load_timeout)
            print(f"loaded     : {json.dumps(loaded)}")
            print(f"camera     : {cam.id} at z = surface {ground_y:.2f} + {HEIGHT_ABOVE_GROUND:.1f} m, "
                  f"pitch -89.5, {WIDTH}x{HEIGHT}, hfov {HORIZONTAL_FOV}")

            # (renderer, hello ground_classes, depth added, fill expected; optional name/outputs/sky_rows/camera)
            cases = [
                {"renderer": "omniverse", "mode": None, "depth": True, "fill": True},
                {"renderer": "omniverse", "mode": "renderer", "depth": False, "fill": False},
                {"renderer": "unreal", "mode": None, "depth": True, "fill": True},
                {"renderer": "threejs", "mode": "core", "depth": True, "fill": True},
                # the booleans are the same two choices (true == 'core', false == 'renderer')
                {"renderer": "threejs", "mode": True, "depth": True, "fill": True},
                {"renderer": "omniverse", "mode": False, "depth": False, "fill": False},
                # an unknown value warns once and takes the renderer's default (omniverse opts in)
                {"renderer": "omniverse", "mode": "sometimes", "depth": True, "fill": True},
                # a semantic + depth camera: the depth plane is kept and its depth_max reaches the API
                {"renderer": "omniverse", "mode": None, "depth": True, "fill": True,
                 "camera": "semantic+depth", "name": "semantic+depth camera keeps depth"},
                # a hello without `depth` in outputs: no depth asked, no fill, no crash
                {"renderer": "omniverse", "mode": None, "depth": False, "fill": False,
                 "outputs": ["rgb", "semantic"], "name": "hello without depth in outputs"},
                # unreal-style hello with ground_classes 'renderer'
                {"renderer": "unreal", "mode": "renderer", "depth": False, "fill": False,
                 "name": "unreal, ground_classes='renderer'"},
                # sky pixels sit at depth_max and are not ground
                {"renderer": "omniverse", "mode": None, "depth": True, "fill": True,
                 "sky_rows": 40, "name": "sky pixels at depth_max"},
            ]
            if disabled:
                cases = [{"renderer": "omniverse", "mode": None, "depth": False, "fill": False}]
            depth_cam = None
            depth_sink = None
            for case in cases:
                renderer, mode = case["renderer"], case["mode"]
                expect_depth, expect_fill = case["depth"], case["fill"]
                outputs = case.get("outputs", protocol.OUTPUTS)
                sky_rows = int(case.get("sky_rows", 0))
                camera_kind = case.get("camera")
                name = (f"{label}: {case['name']}" if case.get("name")
                        else f"{label}: {renderer}" + (f", ground_classes={mode!r}" if mode is not None
                                                       else ", hello without the field"))
                print(f"\n--- {name}")
                stub = GroundStub(args.host, args.port, renderer=renderer, ground_classes=mode, ground_y=ground_y,
                                  outputs=outputs, sky_rows=sky_rows)
                stub.start()
                if not stub.hello_seen.wait(timeout=30.0):
                    check(f"{name}: hello accepted", False, "no hello answer")
                    stub.stop()
                    continue
                # wait until the core lists this renderer (the previous one's detach has been processed)
                deadline = time.monotonic() + 15.0
                listed = None
                while time.monotonic() < deadline:
                    info = api.get_server_info()
                    rs = info.get("renderer") or []
                    names = [r.get("renderer") for r in rs if isinstance(r, dict)]
                    if names.count(renderer) == 1 and len(rs) == 1:
                        listed = rs
                        break
                    time.sleep(0.1)
                if listed is None:
                    check(f"{name}: core lists the renderer", False, f"renderers {api.get_server_info().get('renderer')}")
                    stub.stop()
                    continue

                if not listening:
                    # sensor.listen answers needs_renderer while no renderer serves the sensor's outputs
                    cam.listen(sink)
                    listening = True
                if camera_kind == "semantic+depth" and depth_cam is None:
                    # same parent, rel pose, fov and size as the semantic camera -> one sensor group, two outputs
                    dbp = lib.find("sensor.camera.depth")
                    dbp.set_attribute("image_size_x", WIDTH)
                    dbp.set_attribute("image_size_y", HEIGHT)
                    dbp.set_attribute("fov", HORIZONTAL_FOV)
                    depth_cam = world.spawn_actor(dbp, cam_pose)
                    depth_sink = DepthSink()
                    depth_cam.listen(depth_sink)
                    print(f"  depth cam  : {depth_cam.id} at the semantic camera's pose (one group)")
                stub.take_captures()
                sink.take()
                if depth_sink is not None:
                    depth_sink.take()
                frame = world.tick()
                got = sink.wait(timeout=30.0)
                got_depth = depth_sink.wait(timeout=30.0) if camera_kind == "semantic+depth" else False
                caps = stub.take_captures()
                if not got:
                    check(f"{name}: semantic sensor frame", False, f"no sensor event for tick {frame}")
                    stub.stop()
                    continue
                with sink.lock:
                    plane, sem_frame = sink.plane, sink.frame
                cap = caps[-1] if caps else None
                if cap is None:
                    check(f"{name}: render.capture reached the stub", False, "no capture")
                    stub.stop()
                    continue
                outputs = cap["outputs"]
                check(f"{name}: depth {'added to' if expect_depth else 'absent from'} the semantic capture",
                      ("depth" in outputs) == expect_depth,
                      f"stub received outputs {outputs} for a semantic-only camera (tick {frame})")

                if camera_kind == "semantic+depth":
                    both = [c for c in caps if "semantic" in c["outputs"] and "depth" in c["outputs"]]
                    check(f"{name}: one capture carries semantic and depth", bool(both),
                          f"stub received {[c['outputs'] for c in caps]}")
                    check(f"{name}: the depth frame reaches the API", got_depth and depth_sink.plane is not None,
                          f"depth sensor event {'arrived' if got_depth else 'missing'}")
                    if got_depth and depth_sink is not None:
                        check(f"{name}: depth_max passed through to the API", depth_sink.depth_max == DEPTH_MAX,
                              f"API depth_max {depth_sink.depth_max!r}, stub sent {DEPTH_MAX!r}")
                        finite = np.isfinite(depth_sink.plane)
                        check(f"{name}: depth plane kept (not dropped)", bool(finite.mean() > 0.9),
                              f"finite {float(finite.mean()) * 100:.1f}% of the depth plane")

                counts = np.bincount(plane.ravel(), minlength=256) if plane is not None else np.zeros(256, np.int64)
                total = int(plane.size) if plane is not None else 0
                injected = stub.labelled_pixels
                filled = int(total - counts[0] - injected) if total else 0     # 0 -> class the stub did not write
                kept = int(counts[stub.labelled_class]) if total else 0
                per_class = {int(c): int(n) for c, n in enumerate(counts) if n and c}
                print(f"  plane      : {plane.shape if plane is not None else None} class_u8, frame {sem_frame}, "
                      f"{filled}/{total - injected} unlabelled pixels classed; stub labelled {injected} px as "
                      f"class {stub.labelled_class}")
                classes = {int(c["id"]): c.get("name", "?") for c in world.get_semantic_classes()}
                for c in sorted(per_class):
                    print(f"    class {c:3d} {classes.get(c, '?'):<20} {per_class[c]:>7} px")
                outside = sorted(set(per_class) - set(FILL_CLASSES) - {stub.labelled_class})
                dominant = max((c for c in per_class if c != stub.labelled_class), key=per_class.get, default=None)
                if expect_fill:
                    ok = (filled > 0 and total > 0 and filled >= 0.05 * (total - injected) and
                          (not outside) and dominant == expected)
                    check(f"{name}: unlabelled ground filled", ok,
                          f"{filled}/{total - injected} px ({100.0 * filled / max(total - injected, 1):.1f}%), "
                          f"classes {per_class or 'none'}, dominant {dominant}, expected {expected}"
                          + (f", unrecognised classes {outside}" if outside else ""))
                else:
                    check(f"{name}: no pixels filled (the stub's 0s stay 0)", filled == 0,
                          f"{filled}/{total - injected} px classed, classes {per_class or 'none'}")
                check(f"{name}: the stub's own class {stub.labelled_class} kept", kept == injected,
                      f"{kept}/{injected} labelled px kept")
                if sky_rows:
                    cols = stub.labelled_cols
                    sky = plane[:min(sky_rows, plane.shape[0]), cols:]
                    check(f"{name}: sky pixels at depth_max stay class 0", sky.size > 0 and not sky.any(),
                          f"{int((sky != 0).sum())}/{sky.size} sky px classed")
                cam_pos = tuple(round(float(v), 3) for v in cap["camera"]["pos"])
                axis = -quat_matrix(cap["camera"]["quat"])[:, 2][1]
                print(f"  camera     : pos {cam_pos}, forward.y {axis:.4f} (down), "
                      f"fov_y {float(cap['camera']['fov_y_deg']):.2f}")
                stub.stop()
                if camera_kind == "semantic+depth" and depth_cam is not None:
                    depth_cam.stop()
                    depth_cam = None
                    depth_sink = None
                # let the core process the detach before the next renderer attaches
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    if not (api.get_server_info().get("renderer") or []):
                        break
                    time.sleep(0.1)
            if not disabled:
                # the unknown value above must warn, not fall through silently
                deadline = time.monotonic() + 5.0
                warned = False
                while time.monotonic() < deadline and not warned:
                    warned = 'ignoring ground_classes "sometimes"' in tail(log_path, lines=600)
                    if not warned:
                        time.sleep(0.2)
                check(f"{label}: unknown ground_classes value warns", warned,
                      f"the core log {'has' if warned else 'has no'} 'ignoring ground_classes' line")
            cam.stop()
            return True
        except Exception:                              # keep the log tail for the report
            import traceback
            traceback.print_exc()
            print(f"core log tail:\n{tail(log_path)}", file=sys.stderr)
            return False
        finally:
            if stub is not None:
                try:
                    stub.stop()
                except Exception:
                    pass
            if api is not None:
                try:
                    api.close()
                except Exception:
                    pass
            stop_core(proc)
            logf.close()

    if not run_cases(disabled=False):
        print("FATAL: the fill-on run failed")
        return 2
    if not args.skip_disabled:
        if not run_cases(disabled=True):
            print("FATAL: the VALDRADA_GROUND_CLASSES=0 run failed")
            return 2

    print("\n=== summary ===")
    npass = sum(1 for _, ok, _ in checks if ok)
    for name, ok, detail in checks:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    print(f"{npass}/{len(checks)} checks passed")
    return 0 if npass == len(checks) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
