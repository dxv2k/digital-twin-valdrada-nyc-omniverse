"""M0 acceptance, driven from the host: the real core, the headless Omniverse renderer container, 100 synchronous ticks.

Starts the headless core (`node tools/core/serve.mjs --port 2012 ... --idle-fps 0`), waits for a free Kit slot (no other
s1/s2/s3/spike/omni/m0/kit container running), starts the renderer container (`--name m0host --network host`) against
port 2012 and waits for its `render.hello` at the core, then drives the Python API:

  * synchronous mode, fixed_delta_seconds 0.05;
  * the spectator at W 120th St & Amsterdam Ave (40.80955, -73.95905), ~40 m up, pitched down;
  * `vehicle.taxi2` on autopilot with `sensor.camera.rgb`, `sensor.camera.semantic_segmentation` and
    `sensor.camera.depth` (1280x720, fov 90) attached at one pose, so they form one sensor group;
  * `world.wait_until_loaded()`, then 100 `world.tick()` calls.

Asserts that wait_until_loaded returns, every tick delivers all three frames, the RGB is neither black nor constant,
the semantic plane carries building, road and sidewalk, and depth is finite and in 0.3..1000 m for most pixels; prints
tick time p50/p95 (first tick separately) and the class histogram, and saves the first frame of each sensor as PNG
under out/spikes/m0/. Stops the container and the core at the end.

    uv run --no-config --no-project --with numpy python \\
        tools/usd/omniverse/valdrada_omni/check_m0.py

Needs docker (the valdrada-omniverse:4.5.0 image), node with the repository's node_modules, and a GPU the container can
use. Run it from anywhere; it resolves the repository root itself.
"""
from __future__ import annotations

import argparse
import json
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
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))          # as PythonAPI/examples/quickstart.py does

import spatialtwin  # noqa: E402
from spatialtwin.png import write_png  # noqa: E402

IMAGE = "valdrada-omniverse:4.5.0"
# a Kit/Isaac container: by image, or by our own names. (An unanchored substring match would catch e.g. `es3-nvme`.)
KIT_CONTAINER_RE = re.compile(r"^(s[123]|spike|m0|kit|omni)", re.IGNORECASE)
KIT_IMAGE_RE = re.compile(r"valdrada-omniverse|isaac|omniverse", re.IGNORECASE)
CLASSES_JSON = REPO / "tools/usd/omniverse/semantic_classes.json"
OUT = REPO / "out/spikes/m0"
_FOLLOWERS: list[tuple[subprocess.Popen, object]] = []      # docker logs -f processes and their files, kept alive


def log(msg: str) -> None:
    print(f"[m0check] {msg}", flush=True)


# ---------------------------------------------------------------- docker helpers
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
    """The machine became unusably slow with three Kit processes; wait while any other Kit/Isaac container runs."""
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
    out = _docker("inspect", "-f", "{{.State.Status}}", name, check=False).strip()
    return out or "absent"


def _container_log_tail(name: str, lines: int = 30) -> str:
    return "\n".join(_docker("logs", "--tail", str(lines), name, check=False).splitlines())


def _start_renderer(name: str, port: int, log_path: Path, scene: str | None = None) -> None:
    _docker("rm", "-f", name, check=False)
    cmd = [
        "run", "-d", "--name", name, "--network", "host", "--runtime", "nvidia", "--ipc", "host",
        "--shm-size", "8g",
        "-e", "NVIDIA_DRIVER_CAPABILITIES=all", "-e", "OMNI_KIT_ACCEPT_EULA=YES", "-e", "OMNI_KIT_ALLOW_ROOT=1",
        "-v", f"{REPO}:/workspace/valdrada:ro",
        "-v", "valdrada-omniverse_omni-cache:/opt/ov",
        "--entrypoint", "/usr/local/bin/entrypoint.sh", IMAGE,
        "/opt/isaac/bin/python", "/workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py",
        "--host", "127.0.0.1", "--port", str(port),
    ]
    if scene:
        cmd += ["--scene", scene]
    log("renderer   : " + " ".join(cmd))
    _docker(*cmd)
    log_path.write_text("")
    handle = open(log_path, "ab")
    follow = subprocess.Popen(["docker", "logs", "-f", name], stdout=handle, stderr=subprocess.STDOUT)
    _FOLLOWERS.append((follow, handle))
    threading.Thread(target=follow.wait, name="m0-docker-logs", daemon=True).start()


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


# ---------------------------------------------------------------- image helpers
def _turbo(x: np.ndarray) -> np.ndarray:
    """A turbo-ish ramp (Mikhailov's polynomial approximation), x in 0..1 -> RGB in 0..255."""
    x = np.clip(np.asarray(x, dtype=np.float64), 0.0, 1.0)
    r = 0.13572138 + 4.61539260 * x - 42.66032258 * x**2 + 132.13108234 * x**3 - 152.94239396 * x**4 + 59.28637943 * x**5
    g = 0.09140261 + 2.19418839 * x + 4.84296658 * x**2 - 14.18503333 * x**3 + 4.27729857 * x**4 + 2.82956604 * x**5
    b = 0.10667330 + 12.64194608 * x - 60.58204836 * x**2 + 110.36276771 * x**3 - 89.90310912 * x**4 + 27.34824973 * x**5
    return np.clip(np.stack([r, g, b], axis=-1), 0.0, 1.0) * 255.0


# ---------------------------------------------------------------- sensor collector
class Collector:
    """Sensor callbacks: per-frame arrival bookkeeping (small) and the first frame of each sensor (decoded)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.seen: set[tuple[int, int]] = set()
        self.arrivals: dict[int, list[tuple[int, int, int, int, str]]] = defaultdict(list)
        self.first: dict[int, object] = {}
        self.first_np: dict[int, dict] = {}

    def __call__(self, data) -> None:
        sid, frame = int(data.sensor_id), int(data.frame)
        meta = (frame, int(data.width), int(data.height), len(data.raw_data), str(data.type_id))
        keep = False
        with self.lock:
            self.seen.add((sid, frame))
            if len(self.arrivals[sid]) < 4096:
                self.arrivals[sid].append(meta)
            if sid not in self.first:
                self.first[sid] = data
                keep = True
        if keep:
            self._decode(sid, data)

    def _decode(self, sid: int, data) -> None:
        try:
            if isinstance(data, spatialtwin.SemanticSegmentationImage):
                arr = np.frombuffer(data.raw_data, dtype=np.uint8).reshape(data.height, data.width)
                self.first_np[sid] = {"class_u8": arr.copy()}
            elif isinstance(data, spatialtwin.DepthImage):
                arr = np.frombuffer(data.raw_data, dtype="<f4").reshape(data.height, data.width)
                self.first_np[sid] = {"depth": arr.copy(), "depth_max": float(data.depth_max)}
            elif isinstance(data, spatialtwin.Image):
                arr = np.frombuffer(data.raw_data, dtype=np.uint8).reshape(data.height, data.width, 4)
                self.first_np[sid] = {"rgba": arr.copy()}
        except Exception as exc:                               # noqa: BLE001 - reported by the checks
            log(f"collector  : could not decode sensor {sid}: {exc!r}")

    def has(self, sid: int, frame: int) -> bool:
        with self.lock:
            return (sid, frame) in self.seen


# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2012)
    ap.add_argument("--ticks", type=int, default=100)
    ap.add_argument("--container", default="m0host")
    ap.add_argument("--core-timeout", type=float, default=900.0, help="the core's world build")
    ap.add_argument("--renderer-timeout", type=float, default=3600.0, help="Kit start + stage open + hello")
    ap.add_argument("--load-timeout", type=float, default=300.0, help="world.wait_until_loaded")
    ap.add_argument("--scene", default=None,
                    help="stage the renderer opens (default out/usd/scene.usda); a repo-relative path or an absolute "
                         "one under the repository, e.g. out/spikes/m0/tile_2_-6.usda for a fast single-tile run")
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
        log(f"scene      : {scene}")

    if shutil.which("node") is None:
        log("FATAL: node is not on PATH")
        return 2
    if shutil.which("docker") is None:
        log("FATAL: docker is not on PATH")
        return 2
    if not (REPO / "tools/core/serve.mjs").exists():
        log(f"FATAL: {REPO}/tools/core/serve.mjs not found (wrong repository root?)")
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

    api = None
    core = None
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    try:
        _wait_kit_slot(args.container)
        _start_renderer(args.container, args.port, renderer_log, scene_arg)

        # ---- the real headless core
        logf = open(core_log, "w")
        env = os.environ.copy()
        env.pop("DISPLAY", None)             # env -u DISPLAY: the headless core needs no X
        cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", "127.0.0.1",
               "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
        log("core       : " + " ".join(cmd))
        core = subprocess.Popen(cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env,
                                start_new_session=True)

        # ---- wait for the API, then for the renderer's hello at the core
        deadline = time.monotonic() + args.core_timeout
        world = None
        while time.monotonic() < deadline:
            if core.poll() is not None:
                log(f"FATAL: the core exited (code {core.returncode}); log tail:\n{_tail(core_log)}")
                return 2
            try:
                api = spatialtwin.Client("127.0.0.1", args.port, timeout=3.0)
                api.set_timeout(600.0)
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
              json.dumps(renderer_info) if renderer_info else "no omniverse renderer after "
              f"{time.monotonic() - t_wait:.0f} s")
        if renderer_info is None:
            return 1
        log(f"renderer   : {json.dumps(renderer_info)} (after {time.monotonic() - t_wait:.0f} s)")

        # ---- synchronous mode and the spectator at W 120th St & Amsterdam Ave
        settings = spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)
        frame0 = world.apply_settings(settings)
        m = world.get_map()
        here = m.geolocation_to_location(40.80955, -73.95905)
        spec = world.get_spectator()
        spec.set_transform(spatialtwin.Transform(spatialtwin.Location(here.x, here.y, here.z + 40.0),
                                             spatialtwin.Rotation(pitch=-45, yaw=45)))
        log(f"spectator  : API ({here.x:.2f}, {here.y:.2f}, {here.z:.2f} + 40 m up, pitch -45); "
            f"apply_settings frame {frame0}")

        # ---- a taxi on autopilot with the three cameras at one pose (one sensor group)
        lib = world.get_blueprint_library()
        bp = lib.find("vehicle.taxi2")
        pts = m.get_spawn_points(center=here, radius=150.0, spacing=30.0)
        if not pts:
            log("FATAL: no spawn point within 150 m of the start")
            return 2
        veh = world.spawn_actor(bp, pts[0])
        veh.set_autopilot(True)
        cam_pose = spatialtwin.Transform(spatialtwin.Location(2.2, 0.0, 1.6), spatialtwin.Rotation(pitch=-10))
        sensors = {}
        collector = Collector()
        for type_id, key in (("sensor.camera.rgb", "rgb"),
                             ("sensor.camera.semantic_segmentation", "semantic"),
                             ("sensor.camera.depth", "depth")):
            cam_bp = lib.find(type_id)
            cam_bp.set_attribute("image_size_x", 1280)
            cam_bp.set_attribute("image_size_y", 720)
            cam_bp.set_attribute("fov", 90)
            sensor = world.spawn_actor(cam_bp, cam_pose, attach_to=veh)
            sensor.listen(collector)
            sensors[key] = sensor
        log(f"actors     : vehicle {veh.id} ({veh.type_id}) at {pts[0]}; cameras "
            f"rgb={sensors['rgb'].id} semantic={sensors['semantic'].id} depth={sensors['depth'].id} at one pose")

        loaded = world.wait_until_loaded(timeout=args.load_timeout)
        check("world.wait_until_loaded returned", bool(loaded.get("loaded")), json.dumps(loaded))

        # ---- ticks
        tick_ms: list[float] = []
        missing: list[tuple[int, list[str]]] = []
        timing_first = None
        for i in range(args.ticks):
            t0 = time.perf_counter()
            frame = world.tick()
            dt = (time.perf_counter() - t0) * 1000.0
            tick_ms.append(dt)
            timing = (getattr(world, "last_tick", None) or {}).get("timing") or {}
            if i == 0:
                timing_first = timing
            absent = [key for key, sensor in sensors.items() if not collector.has(sensor.id, frame)]
            if absent:
                missing.append((frame, absent))
            if (i + 1) % 20 == 0 or i == 0:
                log(f"tick       : #{i + 1} frame={frame} {dt:.0f} ms"
                    + (f"  timing {json.dumps(timing)}" if i == 0 else ""))

        # ---- the tick's frames
        check("every tick delivered rgb, semantic and depth frames", not missing,
              f"bad ticks {missing[:5]}" if missing else f"{args.ticks} ticks x 3 sensors")
        labels = {sid: rows[0][4] for sid, rows in collector.arrivals.items() if rows}
        sizes = {sid: sorted({(w, h, n) for _, w, h, n, _ in rows})
                 for sid, rows in collector.arrivals.items()}
        log(f"frames     : {json.dumps({str(k): {'type': labels[k], 'shapes': str(sizes[k])} for k in labels})}")

        rgb_np = collector.first_np.get(sensors["rgb"].id, {}).get("rgba")
        sem_np = collector.first_np.get(sensors["semantic"].id, {}).get("class_u8")
        dep_np = collector.first_np.get(sensors["depth"].id, {}).get("depth")
        depth_max = collector.first_np.get(sensors["depth"].id, {}).get("depth_max", float("nan"))

        # ---- RGB: not black, not constant
        if rgb_np is not None:
            rgb = rgb_np[..., :3].astype(np.int16)
            std = float(rgb.std())
            mean = float(rgb.mean())
            dark = float((rgb.max(axis=2) < 8).mean())
            unique = int(len(np.unique(rgb[::8, ::8])))
            check("rgb is not black or constant", std > 8.0 and 4.0 < mean < 251.0 and dark < 0.9 and unique > 64,
                  f"std {std:.1f}, mean {mean:.1f}, black_frac {dark:.3f}, unique(1/8 subsample) {unique}")
        else:
            check("rgb is not black or constant", False, "no rgb frame decoded")

        # ---- semantic: what appears, and the required classes
        hist: dict[int, int] = {}
        if sem_np is not None:
            counts = np.bincount(sem_np.reshape(-1), minlength=256)
            hist = {int(i): int(c) for i, c in enumerate(counts) if c}
        total = max(1, int(sem_np.size) if sem_np is not None else 1)
        shares = sorted(((name_by_id.get(cid, f"id{cid}"), n / total) for cid, n in hist.items()),
                        key=lambda kv: -kv[1])
        log("semantic   : " + ", ".join(f"{name}={share * 100:.2f}%" for name, share in shares))
        for required in ("building", "road", "sidewalk"):
            cid = id_by_name.get(required)
            present = bool(hist.get(cid, 0)) if cid is not None else False
            check(f"semantic contains {required}", present,
                  f"{hist.get(cid, 0)} px ({(hist.get(cid, 0) / total) * 100:.2f}%)" if cid is not None
                  else f"{required} is not in the class table")

        # ---- depth
        if dep_np is not None:
            finite = np.isfinite(dep_np)
            in_range = finite & (dep_np >= 0.3) & (dep_np <= 1000.0)
            near = dep_np[in_range]
            frac = float(in_range.mean())
            check("depth finite and in 0.3..1000 m for most pixels", frac >= 0.5,
                  f"in-range {frac * 100:.1f}%, finite {float(finite.mean()) * 100:.1f}%, "
                  f"depth_max {depth_max:.0f}, median {float(np.median(near)) if near.size else float('nan'):.2f} m, "
                  f"p95 {float(np.percentile(near, 95)) if near.size else float('nan'):.2f} m")
        else:
            check("depth finite and in 0.3..1000 m for most pixels", False, "no depth frame decoded")

        # ---- tick timing
        ordered = sorted(tick_ms)
        p50 = ordered[len(ordered) // 2]
        p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
        first_capture = None
        if timing_first:
            rows = timing_first.get("sensors") or []
            if rows and isinstance(rows[0].get("renderer"), dict):
                first_capture = rows[0]["renderer"].get("first")
        check("p95 tick <= 250 ms", p95 <= 250.0,
              f"first {tick_ms[0]:.0f} ms, p50 {p50:.0f} ms, p95 {p95:.0f} ms, max {max(tick_ms):.0f} ms; "
              f"first capture {first_capture} ms (renderer-reported)")

        # ---- sample frames
        if rgb_np is not None:
            write_png(str(OUT / "rgb.png"), rgb_np.shape[1], rgb_np.shape[0],
                      np.ascontiguousarray(rgb_np[..., :3]).tobytes(), 3)
        if sem_np is not None:
            pal = np.zeros((256, 3), np.uint8)
            for cid, colour in rgb_by_id.items():
                pal[cid] = colour
            write_png(str(OUT / "semantic.png"), sem_np.shape[1], sem_np.shape[0],
                      np.ascontiguousarray(pal[sem_np]).tobytes(), 3)
        if dep_np is not None:
            sky = dep_np >= float(depth_max) * 0.999
            x = np.clip((dep_np - 0.3) / 199.7, 0.0, 1.0)
            colour = _turbo(x).astype(np.uint8)
            colour[sky] = (200, 200, 200)
            write_png(str(OUT / "depth.png"), dep_np.shape[1], dep_np.shape[0],
                      np.ascontiguousarray(colour).tobytes(), 3)
        log(f"samples    : {OUT / 'rgb.png'}, {OUT / 'semantic.png'}, {OUT / 'depth.png'}")

        # ---- summary
        failed = [c for c in checks if not c[1]]
        print()
        print("=== summary ===")
        print(f"ticks          : {len(tick_ms)}  first {tick_ms[0]:.0f} ms  p50 {p50:.0f} ms  p95 {p95:.0f} ms  "
              f"max {max(tick_ms):.0f} ms")
        if timing_first:
            print(f"tick timing    : {json.dumps(timing_first)}")
        print("semantic       : " + ", ".join(f"{name} {share * 100:.2f}%" for name, share in shares))
        print("checks         : " + f"{len(checks) - len(failed)}/{len(checks)} passed")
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
