"""End-to-end check of the transport and state half against the REAL headless core.

Starts `node tools/core/serve.mjs` at W 120th St & Amsterdam Ave (port 2012), attaches the Omniverse renderer client
(stub synthetic captures), then drives it with the Python API (`PythonAPI/` on sys.path): synchronous mode,
dt 0.05, the spectator at the intersection, a `vehicle.taxi2` on autopilot, and an RGB camera 1280x720 attached and
listening. Twenty `world.tick()` calls must produce, for every tick:

  * render.state with the spawned vehicle at the pose `actor.get_transform()` reports (within 1 cm after the API ->
    tile frame conversion x_t = x_api, y_t = z_api, z_t = -y_api);
  * render.capture with the camera pose and the group fields, answered by the stub so `camera.listen` fires.

Also checks the hello answer, that render.load events arrive and `world.wait_until_loaded()` returns, and prints a
message-count and timing summary. Stops the core and the client at the end.

    cd tools/usd/omniverse && uv run --no-config --no-project --with numpy python \\
        valdrada_omni/check_against_core.py

(run from that directory, or any, as the script resolves the repo root itself). Needs `node`, the repo's node_modules
(the core imports three), and the Python API's numpy.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))                 # tools/usd/omniverse: import valdrada_omni
sys.path.insert(0, str(REPO / "PythonAPI"))          # as PythonAPI/examples/quickstart.py does

from valdrada_omni import api_to_tile  # noqa: E402
from valdrada_omni.client import RendererClient  # noqa: E402

# ---------------------------------------------------------------- recorder
class Recorder:
    """Thread-safe record of what the renderer client received (handlers run on its dispatch thread)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.hello = None
        self.hello_event = threading.Event()
        self.loads = []
        self.states = {}                  # frame -> snapshot
        self.state_order = []
        self.captures = []
        self.capture_by_frame = {}
        self.adds = {}                    # id -> the add record
        self.errors = []
        self.listen_frames = []           # (frame, sensor, width, height, byte length)

    def on_hello(self, hello):
        with self.lock:
            self.hello = hello
        self.hello_event.set()

    def on_load(self, load):
        with self.lock:
            self.loads.append(load)
        return 0                          # every tile is immediate in this transport-only check

    def on_state(self, table):
        diff = table.diff
        snap = {
            "frame": diff.frame, "timestamp": diff.timestamp, "dt": diff.dt,
            "vehicles": table.vehicles.copy(), "walkers": table.walkers.copy(), "trains": table.trains.copy(),
            "signals": table.signal_states(), "counts": table.counts,
            "added": [int(r["id"]) for r in diff.adds if "id" in r],
            "removed": list(diff.removes), "moved": len(diff.moved),
            "env": dict(diff.env), "view": dict(diff.view),
        }
        with self.lock:
            self.states[diff.frame] = snap
            self.state_order.append(diff.frame)
            for rec in diff.adds:
                if "id" in rec:
                    self.adds[int(rec["id"])] = dict(rec)

    def on_capture(self, request):
        with self.lock:
            self.captures.append(request)
            self.capture_by_frame[request.frame] = request
        return None                        # the client's SolidCapture answers

    def on_error(self, err):
        with self.lock:
            self.errors.append(err)

    def listen(self, data):
        with self.lock:
            self.listen_frames.append((data.frame, data.sensor_id, data.width, data.height, len(data.raw_data)))


# ---------------------------------------------------------------- process helpers
def _port_open(host, port):
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def _stop_process(proc):
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _tail(path, lines=25):
    try:
        text = Path(path).read_text(errors="replace").splitlines()
        return "\n".join(text[-lines:])
    except OSError:
        return ""


# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2012)
    ap.add_argument("--ticks", type=int, default=20)
    ap.add_argument("--ready-timeout", type=float, default=420.0, help="the core's world load")
    ap.add_argument("--load-timeout", type=float, default=300.0, help="world.wait_until_loaded")
    args = ap.parse_args(argv)

    if shutil.which("node") is None:
        print("FATAL: node is not on PATH", file=sys.stderr)
        return 2
    if not (REPO / "tools/core/serve.mjs").exists():
        print(f"FATAL: {REPO}/tools/core/serve.mjs not found (wrong repo root?)", file=sys.stderr)
        return 2
    if _port_open(args.host, args.port):
        print(f"FATAL: something already listens on {args.host}:{args.port}; refusing to start a second core",
              file=sys.stderr)
        return 2

    log_path = tempfile.mkstemp(prefix="valdrada-core-", suffix=".log")[1]
    logf = open(log_path, "w")
    env = os.environ.copy()
    env.pop("DISPLAY", None)             # env -u DISPLAY: the headless core needs no X
    cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", args.host,
           "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
    print(f"core       : {' '.join(cmd)}")
    core = subprocess.Popen(cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env,
                            start_new_session=True)
    rec = Recorder()
    renderer = RendererClient(args.host, args.port, handlers=rec)
    renderer.start()
    api = None
    checks: list[tuple[str, bool, str]] = []

    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    try:
        # ---- wait for the core's world, with the renderer attached (it retries the connection every second)
        import spatialtwin
        deadline = time.monotonic() + args.ready_timeout
        world = None
        while time.monotonic() < deadline:
            if core.poll() is not None:
                print(f"FATAL: the core exited (code {core.returncode}); log tail:\n{_tail(log_path)}", file=sys.stderr)
                return 2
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
            print(f"FATAL: the core did not become ready; log tail:\n{_tail(log_path)}", file=sys.stderr)
            return 2
        print(f"api        : core API {api.get_server_version()} / client {api.get_client_version()}")
        info = api.get_server_info()
        print(f"core info  : engine={info.get('engine')} renderer={info.get('renderer')} "
              f"resolution={info.get('resolution')}")

        # the hello answer must have arrived
        rec.hello_event.wait(timeout=30)
        hello = rec.hello
        check("render.hello accepted", hello is not None and hello.protocol == "valdrada.render/0",
              f"protocol={getattr(hello, 'protocol', None)} api={getattr(hello, 'api_version', None)}")
        check("core lists the omniverse renderer", bool(info.get("renderer")) and
              any(r.get("renderer") == "omniverse" for r in (info.get("renderer") or [])),
              json.dumps(info.get("renderer")))
        if hello is not None:
            print("hello      : " + json.dumps({
                "protocol": hello.protocol, "api_version": hello.api_version, "geo_origin": hello.geo_origin,
                "frame": hello.frame, "timestamp": hello.timestamp,
                "classes": len(hello.classes), "vehicle_kinds": len(hello.vehicle_kinds),
                "walker_variants": len(hello.walker_variants), "train_kinds": hello.train_kinds,
                "formats": hello.formats, "env": hello.env,
                "load": None if hello.load is None else {
                    "seq": hello.load.seq, "frame": hello.load.frame, "tier": hello.load.tier,
                    "cells": len(hello.load.cells), "chunks": len(hello.load.chunks),
                    "tiles": len(hello.load.tiles)},
            }, separators=(", ", ": ")))

        # ---- synchronous mode and the spectator at W 120th St & Amsterdam Ave
        settings = spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)
        frame0 = world.apply_settings(settings)
        m = world.get_map()
        here = m.geolocation_to_location(40.80955, -73.95905)
        spec = world.get_spectator()
        spec_now = spec.get_transform()
        spec.set_transform(spatialtwin.Transform(spatialtwin.Location(here.x, here.y, spec_now.location.z + 60.0),
                                              spatialtwin.Rotation(pitch=-35, yaw=45)))
        print(f"spectator  : API ({here.x:.2f}, {here.y:.2f}, {here.z:.2f}) "
              f"-> tile ({api_to_tile(here.x, here.y, here.z)[0]:.2f}, "
              f"{api_to_tile(here.x, here.y, here.z)[1]:.2f}, {api_to_tile(here.x, here.y, here.z)[2]:.2f}); "
              f"apply_settings frame {frame0}")

        loaded = world.wait_until_loaded(timeout=args.load_timeout)
        print(f"loaded     : {loaded}")
        check("world.wait_until_loaded returned", bool(loaded.get("loaded")), json.dumps(loaded))
        with rec.lock:
            n_loads = len(rec.loads)
        check("render.load events arrived", n_loads >= 1, f"{n_loads} load sets")

        # ---- a taxi on autopilot with an RGB camera attached and listening
        lib = world.get_blueprint_library()
        bp = lib.find("vehicle.taxi2")
        pts = m.get_spawn_points(center=here, radius=150.0, spacing=30.0)
        if not pts:
            raise RuntimeError("no spawn point within 150 m of W 120th St & Amsterdam Ave")
        veh = world.spawn_actor(bp, pts[0])
        veh.set_autopilot(True)
        cam_bp = lib.find("sensor.camera.rgb")
        cam_bp.set_attribute("image_size_x", 1280)
        cam_bp.set_attribute("image_size_y", 720)
        cam_bp.set_attribute("fov", 90)
        cam = world.spawn_actor(cam_bp, spatialtwin.Transform(spatialtwin.Location(2.2, 0.0, 1.6),
                                                           spatialtwin.Rotation(pitch=-10)), attach_to=veh)
        cam.listen(rec.listen)
        print(f"actors     : vehicle {veh.id} ({veh.type_id}) at {pts[0]}; camera {cam.id} attached, listening")

        # ---- twenty ticks
        # The state of a tick is sent during the step, while the bridge's frame counter still holds the previous
        # value: state.frame == tick frame - 1, and its poses are already the tick's post-step poses (the capture of
        # the group and the tick answer follow it). So each tick is checked against the newest state at its return.
        tick_ms: list[float] = []
        pose_errors: list[float] = []
        missing_state: list[tuple] = []
        missing_capture: list[int] = []
        capture_ms: list[float] = []
        prev_states = 0
        with rec.lock:
            prev_states = len(rec.state_order)
        for _ in range(args.ticks):
            t0 = time.perf_counter()
            frame = world.tick()
            tick_ms.append((time.perf_counter() - t0) * 1000.0)
            with rec.lock:
                n_states = len(rec.state_order)
                last_state_frame = rec.state_order[-1] if rec.state_order else None
                snap = rec.states.get(last_state_frame) if last_state_frame is not None else None
            if snap is None or n_states <= prev_states or last_state_frame != frame - 1:
                missing_state.append((frame, last_state_frame, n_states - prev_states))
                prev_states = n_states
                continue
            prev_states = n_states
            row = None
            for v in snap["vehicles"]:
                if int(v["id"]) == veh.id:
                    row = v
                    break
            if row is None:
                missing_state.append((frame, last_state_frame, "vehicle absent"))
                continue
            tr = veh.get_transform()
            tx, ty, tz = api_to_tile(tr.location.x, tr.location.y, tr.location.z)
            err = math.sqrt((float(row["x"]) - tx) ** 2 + (float(row["y"]) - ty) ** 2 +
                            (float(row["z"]) - tz) ** 2)
            pose_errors.append(err)
            with rec.lock:
                cap = rec.capture_by_frame.get(frame)
                cms = next((c["ms"] for c in renderer.capture_times if c["frame"] == frame), None)
            if cap is None:
                missing_capture.append(frame)
            elif cms is not None:
                capture_ms.append(cms)

        # ---- assertions on what the twenty ticks produced
        check("render.state arrived for every tick", not missing_state,
              f"bad ticks (tick, state.frame, new states): {missing_state}" if missing_state
              else f"{args.ticks} ticks; state.frame lags the tick counter by 1 (bridge increments after the step)")
        add_rec = rec.adds.get(veh.id)
        check("actors.add carries the spawned API vehicle", add_rec is not None and add_rec.get("api") is True,
              f"{add_rec}" if add_rec is not None else "no add record for the spawned id")
        check("decoded vehicle pose matches actor.get_transform within 1 cm",
              len(pose_errors) == args.ticks and max(pose_errors, default=1e9) <= 0.01,
              f"n={len(pose_errors)} max={max(pose_errors, default=float('nan')) * 100:.3f} cm "
              f"mean={statistics.fmean(pose_errors) * 100:.3f} cm" if pose_errors else "no pose samples")
        check("render.capture arrived for every tick", not missing_capture,
              f"missing frames {missing_capture}" if missing_capture else f"{args.ticks} captures")
        good_caps = 0
        cam_pose_ok = True
        for cap in list(rec.captures):
            if not (cap.primary and cap.outputs == ["rgb"] and cam.id in cap.sensors and
                    cap.width == 1280 and cap.height == 720):
                continue
            good_caps += 1
            camd = cap.camera
            if not (isinstance(camd.get("pos"), list) and len(camd["pos"]) == 3 and
                    isinstance(camd.get("quat"), list) and len(camd["quat"]) == 4 and
                    "fov_y_deg" in camd and "near" in camd and "far" in camd and
                    isinstance(cap.transform.get("location"), dict) and
                    isinstance(cap.transform.get("rotation"), dict)):
                cam_pose_ok = False
        check("capture carries the camera pose and the group fields",
              good_caps == args.ticks and cam_pose_ok,
              f"{good_caps}/{args.ticks} with primary, sensors [{cam.id}], rgb 1280x720, camera block")
        with rec.lock:
            frames_seen = len(rec.listen_frames)
            lens = {n for *_, n in rec.listen_frames}
        check("camera.listen callbacks fired with synthetic frames",
              frames_seen == args.ticks and lens == {1280 * 720 * 4},
              f"{frames_seen} frames, raw lengths {sorted(lens)}")
        check("no core errors", not rec.errors and renderer.stats["error"] == 0,
              f"errors {[e.code for e in rec.errors]} client {renderer.stats['error']}")

        # ---- summary
        tick_sorted = sorted(tick_ms)
        p50 = tick_sorted[len(tick_sorted) // 2]
        p95 = tick_sorted[min(len(tick_sorted) - 1, int(len(tick_sorted) * 0.95))]
        st = renderer.stats
        with rec.lock:
            n_states = len(rec.state_order)
            n_caps = len(rec.captures)
            n_loads = len(rec.loads)
            last_counts = rec.states[rec.state_order[-1]]["counts"] if rec.state_order else {}
        print()
        print("=== summary ===")
        print(f"{'message':<16}{'count':>7}   notes")
        print(f"{'render.hello':<16}{st['hello']:>7}   protocol={hello.protocol if hello else '?'}, "
              f"{len(hello.classes) if hello else 0} classes, {len(hello.vehicle_kinds) if hello else 0} kinds")
        print(f"{'render.load':<16}{n_loads:>7}   answered render.loaded (pending 0)")
        print(f"{'render.state':<16}{n_states:>7}   dt={rec.states[rec.state_order[-1]]['dt'] if rec.state_order else '?'}"
              f", last counts {last_counts}")
        print(f"{'render.capture':<16}{n_caps:>7}   rgb 1280x720, primary, sensors [{cam.id}]")
        result_bytes = sum(c['bytes'] for c in renderer.capture_times)
        print(f"{'render.result':<16}{st['result']:>7}   synthetic planes, "
              f"{result_bytes / 1e6:.1f} MB in {st['result']} results")
        print(f"{'errors':<16}{st['error']:>7}")
        print()
        print(f"{'ticks':<16}{len(tick_ms):>7}   p50={p50:.1f} ms p95={p95:.1f} ms max={max(tick_ms):.1f} ms")
        if capture_ms:
            print(f"{'capture answer':<16}{len(capture_ms):>7}   mean={statistics.fmean(capture_ms):.1f} ms "
                  f"max={max(capture_ms):.1f} ms (renderer-side, stub planes)")
        if pose_errors:
            print(f"{'pose error':<16}{len(pose_errors):>7}   max={max(pose_errors) * 100:.3f} cm "
                  f"mean={statistics.fmean(pose_errors) * 100:.3f} cm")
        print(f"{'listener':<16}{len(rec.listen_frames):>7}   frames of 1280x720 rgba8 (synthetic)")
        print()

        failed = [c for c in checks if not c[1]]
        if failed:
            print(f"RESULT: {len(failed)} of {len(checks)} checks FAILED", file=sys.stderr)
            for name, _, detail in failed:
                print(f"  FAIL {name}: {detail}", file=sys.stderr)
            return 1
        print(f"RESULT: all {len(checks)} checks passed")
        return 0
    finally:
        try:
            answered = renderer.stop()
        except Exception:
            answered = 0
        if api is not None:
            try:
                api.close()
            except Exception:
                pass
        _stop_process(core)
        logf.close()
        print(f"stopped    : core pid {core.pid}, renderer answered {answered} waiting captures with renderer_exiting; "
              f"core log {log_path}")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
