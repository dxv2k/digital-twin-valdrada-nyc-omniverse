"""Check the documented error for a sensor whose renderer cannot serve its outputs, against the REAL headless core.

The Python API promises that a sensor whose outputs the renderer cannot serve fails with `needs_renderer`, never a hang
or a silent no-frame (docs-vitepress/specs/omniverse-renderer-proposal.md A.4 item 5). Until this check existed, bridge.js
swallowed the core's capture failure and `world.tick()` returned success, so a script listening to an unsupported camera
waited forever for a frame. The core now records one error entry per affected sensor in
`world.last_tick["timing"]["sensors"]`; `World.tick()` raises `ValdradaError('needs_renderer')` for this client's
listening sensors by default, after the sensors that were served have delivered their frames. Transient capture
failures (`renderer_timeout`, `renderer_exiting`, `renderer_gone`, `internal`) stay in `last_tick` and only raise with
`World.tick(raise_on_sensor_error=True)`; the checks below cover both.

Starts `tools/core/serve.mjs` on a chosen port (2061 by default) and drives it through the real Python API:

  1. a renderer that serves only `rgb`, `depth`, `semantic` (the Omniverse hello before M2), with rgb + semantic +
     depth + instance + bounding-box cameras at one pose (one mixed group): the served sensors deliver their frames,
     `world.tick()` raises needs_renderer naming the instance and box sensors, and the tick's timing carries both
     errors;
  2. an instance camera alone at another pose (its own group, no renderer serves any of its outputs):
     `world.tick()` raises, its frame never arrives, and the served group still delivers;
  3. after the unsupported sensors stop, `world.tick()` returns normally and the remaining sensors deliver;
  4. a renderer that serves every output (default SolidCapture): the same mixed group and a label-only group deliver
     unchanged, instance/labels included, and the tick records no error — the backward-compatible path;
  5. asynchronous mode with that fully served group: a capture that succeeds must not log an `[api] sensor` warning
     (only rows carrying an `error` do);
  6. a renderer that announces `rgb` but never answers: the tick's timing records renderer_timeout, the default
     `world.tick()` does not raise, and `world.tick(raise_on_sensor_error=True)` does;
  7. a core with no renderer at all while rgb and semantic cameras listen: both groups raise needs_renderer (the
     RGB-only path no longer skips silently) and neither delivers a frame.

Nothing here touches Kit or a GPU: the planes are synthesis and the core's own answer is what is checked.

    ~/.local/bin/uv run --no-config --no-project --with numpy python \\
        tools/usd/omniverse/valdrada_omni/check_unsupported_outputs.py
"""
from __future__ import annotations

import argparse
import os
import queue
import shutil
import signal
import socket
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

from valdrada_omni import protocol                                   # noqa: E402
from valdrada_omni.client import RendererClient                      # noqa: E402

PORT = 2061
LIMITED_OUTPUTS = ("rgb", "depth", "semantic")


class HelloSeen:
    """A renderer handler that only signals its hello answer."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.hello = None

    def on_hello(self, hello) -> None:
        self.hello = hello
        self.event.set()


class MuteRenderer(RendererClient):
    """Announces its outputs and holds every capture (no render.result) so the core times it out."""

    def _on_capture(self, request) -> None:
        self.stats["capture"] += 1
        self.link.note_pending(request.capture, True)

class QueueSink:
    """A listen callback shaped like the tutorials': every delivered SensorData goes on a queue."""

    def __init__(self) -> None:
        self.queue: "queue.Queue" = queue.Queue()

    def __call__(self, data) -> None:
        self.queue.put(data)

    def take(self):
        try:
            return self.queue.get_nowait()
        except queue.Empty:
            return None

    def drain(self) -> None:
        while self.take() is not None:
            pass


# ---------------------------------------------------------------- process helpers
def port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def start_core(port: int) -> tuple[subprocess.Popen, Path, object]:
    log_path = Path(tempfile.mkstemp(prefix="valdrada-core-", suffix=".log")[1])
    logf = open(log_path, "w")
    env = os.environ.copy()
    env.pop("DISPLAY", None)                       # the headless core needs no X
    env["VALDRADA_CAPTURE_TIMEOUT_MS"] = "800"     # keep the transient-failure check to a second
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


def tail(path: Path, lines: int = 40) -> str:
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

    import spatialtwin

    checks: list[tuple[str, bool, str]] = []

    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    proc, log_path, logf = start_core(args.port)
    api = None
    limited = None
    full = None
    mute = None
    try:
        deadline = time.monotonic() + args.ready_timeout
        world = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                print(f"FATAL: the core exited ({proc.returncode}); log tail:\n{tail(log_path)}", file=sys.stderr)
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
            print(f"FATAL: the core did not become ready; log tail:\n{tail(log_path)}", file=sys.stderr)
            return 2
        print(f"\n=== unsupported outputs: core {args.host}:{args.port}, API {api.get_server_version()} ===")

        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        spectator = world.get_spectator()
        lib = world.get_blueprint_library()

        def spawn_camera(kind: str, size=None, fov=90.0):
            bp = lib.find(kind)
            if size is not None:
                bp.set_attribute("image_size_x", size[0])
                bp.set_attribute("image_size_y", size[1])
            bp.set_attribute("fov", fov)
            return world.spawn_actor(bp, spatialtwin.Transform(), attach_to=spectator)

        def wait_renderers(expected_names, timeout=20.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                info = api.get_server_info()
                rows = [r for r in (info.get("renderer") or []) if isinstance(r, dict)]
                if [r.get("renderer") for r in rows] == expected_names:
                    return rows
                time.sleep(0.1)
            return None

        def error_entries(tick):
            return [e for e in ((tick or {}).get("timing") or {}).get("sensors") or [] if e.get("error")]

        # ---- 1. the Omniverse-before-M2 renderer: rgb, depth, semantic only
        hello = HelloSeen()
        limited = RendererClient(args.host, args.port, handlers=hello, outputs=list(LIMITED_OUTPUTS),
                                 renderer="limited-test", version="check-unsupported-outputs")
        limited.start()
        if not hello.event.wait(timeout=30.0):
            print("FATAL: the limited renderer's hello was not answered", file=sys.stderr)
            return 2
        if wait_renderers(["limited-test"]) is None:
            print(f"FATAL: the core does not list the limited renderer: {api.get_server_info()}", file=sys.stderr)
            return 2

        rgb = spawn_camera("sensor.camera.rgb")
        sem = spawn_camera("sensor.camera.semantic_segmentation")
        depth = spawn_camera("sensor.camera.depth")
        inst = spawn_camera("sensor.camera.instance_segmentation")
        boxes = spawn_camera("sensor.camera.bounding_boxes")
        sinks = {a.id: QueueSink() for a in (rgb, sem, depth, inst, boxes)}
        for a in (rgb, sem, depth, inst, boxes):
            a.listen(sinks[a.id])
        print(f"mixed group: {rgb.id} rgb, {sem.id} semantic, {depth.id} depth, "
              f"{inst.id} instance, {boxes.id} boxes; limited renderer serves {', '.join(LIMITED_OUTPUTS)}")

        raised = None
        try:
            world.tick()
        except spatialtwin.SpatialTwinError as e:
            raised = e
        check("mixed group: world.tick raises needs_renderer", raised is not None and raised.code == "needs_renderer",
              f"{raised!r}" if raised is not None else "tick returned without an error")
        if raised is not None:
            check("mixed group: the error names the instance sensor",
                  str(inst.id) in raised.message and "instance" in raised.message, raised.message)
            check("mixed group: the error names the bounding-box sensor",
                  str(boxes.id) in raised.message and "labels" in raised.message, raised.message)
        check("mixed group: the served rgb sensor delivered", sinks[rgb.id].take() is not None)
        check("mixed group: the served semantic sensor delivered", sinks[sem.id].take() is not None)
        check("mixed group: the served depth sensor delivered", sinks[depth.id].take() is not None)
        check("mixed group: the instance sensor delivered no frame", sinks[inst.id].take() is None,
              "a frame arrived for an output the renderer does not serve")
        check("mixed group: the bounding-box sensor delivered no frame", sinks[boxes.id].take() is None)
        tick = world.last_tick or {}
        errs = error_entries(tick)
        inst_err = [e for e in errs if e.get("sensors") == [inst.id]]
        box_err = [e for e in errs if e.get("sensors") == [boxes.id]]
        check("mixed group: last_tick records the instance error",
              bool(inst_err) and inst_err[0].get("error") == "needs_renderer"
              and inst_err[0].get("outputs") == ["instance", "labels"], repr(inst_err))
        check("mixed group: last_tick records the bounding-box error",
              bool(box_err) and box_err[0].get("outputs") == ["labels"], repr(box_err))
        group = [e for e in (tick.get("timing") or {}).get("sensors") or [] if "unserved" in e]
        check("mixed group: the served capture records what it could not serve",
              bool(group) and sorted(group[0]["unserved"]) == ["instance", "labels"], repr(group))

        # ---- 2. an instance-only group: no renderer serves any of its outputs
        lone = spawn_camera("sensor.camera.instance_segmentation", size=(320, 180), fov=70.0)
        lone_sink = QueueSink()
        lone.listen(lone_sink)
        print(f"label-only group: {lone.id} instance at 320x180, fov 70")
        raised = None
        try:
            world.tick()
        except spatialtwin.SpatialTwinError as e:
            raised = e
        check("label-only group: world.tick raises needs_renderer", raised is not None and raised.code == "needs_renderer",
              f"{raised!r}" if raised is not None else "tick returned without an error")
        if raised is not None:
            check("label-only group: the error names the sensor and the served outputs",
                  str(lone.id) in raised.message and "rgb" in raised.message, raised.message)
        check("label-only group: no frame is delivered", lone_sink.take() is None)
        lone_err = [e for e in error_entries(world.last_tick) if e.get("sensors") == [lone.id]]
        check("label-only group: last_tick records the error", bool(lone_err) and lone_err[0].get("renderer") is None,
              repr(lone_err))
        check("label-only group: the served group still delivered", sinks[rgb.id].take() is not None)

        # ---- 2b. another client's tick does not raise for this client's unsupported sensor
        other_api = spatialtwin.Client(args.host, args.port, timeout=30.0)
        try:
            other_api.set_timeout(600.0)
            other_world = other_api.get_world()
            other_world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
            other_bp = other_world.get_blueprint_library().find("sensor.camera.rgb")
            other_cam = other_world.spawn_actor(other_bp, spatialtwin.Transform(), attach_to=other_world.get_spectator())
            other_sink = QueueSink()
            other_cam.listen(other_sink)
            other_raised = None
            try:
                other_frame = other_world.tick()
            except spatialtwin.SpatialTwinError as e:
                other_raised = e
                other_frame = None
            check("another client: its tick does not raise for this client's sensor", other_raised is None,
                  f"{other_raised!r}")
            check("another client: its own rgb delivered", other_sink.take() is not None, f"frame {other_frame}")
            check("another client: this client's served rgb also delivered", sinks[rgb.id].take() is not None)
            other_cam.stop()
            other_cam.destroy()
        finally:
            other_api.close()

        # ---- 3. stop the unsupported sensors: the tick succeeds again
        for a in (inst, boxes, lone):
            a.stop()
        lone.destroy()
        lone_sink.drain()
        for a in (rgb, sem, depth, inst, boxes):
            sinks[a.id].drain()
        frame = world.tick()
        check("after unsupported sensors stop: world.tick returns", isinstance(frame, int) and frame > 0, f"frame {frame}")
        check("after unsupported sensors stop: no error entry", not error_entries(world.last_tick),
              repr(error_entries(world.last_tick)))
        check("after unsupported sensors stop: the rgb sensor still delivers", sinks[rgb.id].take() is not None)

        # ---- 4. a renderer that serves every output: unchanged behaviour
        limited.stop()
        limited = None
        if wait_renderers([], timeout=15.0) is None:
            print(f"FATAL: the core still lists a renderer: {api.get_server_info()}", file=sys.stderr)
            return 2
        hello = HelloSeen()
        full = RendererClient(args.host, args.port, handlers=hello, outputs=list(protocol.OUTPUTS),
                              renderer="full-test", version="check-unsupported-outputs")
        full.start()
        if not hello.event.wait(timeout=30.0):
            print("FATAL: the full renderer's hello was not answered", file=sys.stderr)
            return 2
        if wait_renderers(["full-test"]) is None:
            print(f"FATAL: the core does not list the full renderer: {api.get_server_info()}", file=sys.stderr)
            return 2

        inst2 = spawn_camera("sensor.camera.instance_segmentation")
        boxes2 = spawn_camera("sensor.camera.bounding_boxes")
        sinks[inst2.id] = QueueSink()
        sinks[boxes2.id] = QueueSink()
        inst2.listen(sinks[inst2.id])
        boxes2.listen(sinks[boxes2.id])
        print(f"full renderer: {inst2.id} instance, {boxes2.id} boxes (with the already-listening rgb/semantic/depth)")
        frame = world.tick()
        check("full renderer: world.tick returns", isinstance(frame, int) and frame > 0, f"frame {frame}")
        check("full renderer: no error entry", not error_entries(world.last_tick),
              repr(error_entries(world.last_tick)))
        got = {a.id: sinks[a.id].take() for a in (rgb, sem, depth, inst2, boxes2)}
        check("full renderer: every camera delivered",
              all(v is not None for v in got.values()),
              f"delivered {[k for k, v in got.items() if v is not None]}")
        check("full renderer: instance data is an InstanceSegmentationImage",
              isinstance(got[inst2.id], spatialtwin.InstanceSegmentationImage)
              and len(got[inst2.id].raw_data) == got[inst2.id].width * got[inst2.id].height * 4,
              f"{type(got[inst2.id]).__name__}")
        check("full renderer: boxes data is a BoundingBoxes",
              isinstance(got[boxes2.id], spatialtwin.BoundingBoxes), f"{type(got[boxes2.id]).__name__}")
        check("full renderer: rgb data is an Image", isinstance(got[rgb.id], spatialtwin.Image),
              f"{type(got[rgb.id]).__name__}")

        # the capture the full renderer received asked for all five outputs of the mixed group
        caps = [c for c in full.capture_times if c.get("frame") == frame]
        served = sorted({o for c in caps for o in c.get("outputs") or []})
        check("full renderer: the mixed capture asked for all outputs",
              served == sorted(protocol.OUTPUTS), repr(served))

        # ---- 5. asynchronous mode with a fully served group: success rows must not warn
        for a in (rgb, sem, depth, inst2, boxes2):
            sinks[a.id].drain()
        captures_before = full.stats["capture"]
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=False, fixed_delta_seconds=0.05))
        time.sleep(2.0)
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        time.sleep(0.3)
        for a in (rgb, sem, depth, inst2, boxes2):
            sinks[a.id].drain()
        sensor_warnings = [ln for ln in log_path.read_text(errors="replace").splitlines() if "[api] sensor" in ln]
        check("async full group: captures ran", full.stats["capture"] > captures_before,
              f"{captures_before} -> {full.stats['capture']}")
        check("async full group: no [api] sensor warning", not sensor_warnings, repr(sensor_warnings[:3]))

        # ---- 6. a captured group the renderer holds until the core times it out: transient, not a capability gap
        full.stop()
        full = None
        if wait_renderers([], timeout=15.0) is None:
            print(f"FATAL: the core still lists a renderer: {api.get_server_info()}", file=sys.stderr)
            return 2
        for a in (sem, depth, inst2, boxes2):
            a.stop()
        sinks[rgb.id].drain()
        mute = MuteRenderer(args.host, args.port, outputs=["rgb"], renderer="mute-test",
                            version="check-unsupported-outputs")
        mute.start()
        if wait_renderers(["mute-test"]) is None:
            print(f"FATAL: the core does not list the mute renderer: {api.get_server_info()}", file=sys.stderr)
            return 2
        raised = None
        frame = None
        try:
            frame = world.tick()
        except spatialtwin.SpatialTwinError as e:
            raised = e
        check("transient: default world.tick does not raise", raised is None and isinstance(frame, int),
              f"{raised!r}" if raised is not None else f"frame {frame}")
        timeout_rows = [e for e in error_entries(world.last_tick) if e.get("sensors") == [rgb.id]]
        check("transient: last_tick records renderer_timeout",
              bool(timeout_rows) and timeout_rows[0].get("error") == "renderer_timeout"
              and timeout_rows[0].get("outputs") == ["rgb"], repr(timeout_rows))
        check("transient: the rgb sensor delivered no frame", sinks[rgb.id].take() is None)
        raised = None
        try:
            world.tick(raise_on_sensor_error=True)
        except spatialtwin.SpatialTwinError as e:
            raised = e
        check("transient: raise_on_sensor_error raises renderer_timeout",
              raised is not None and raised.code == "renderer_timeout", f"{raised!r}")

        # ---- 7. no renderer at all while rgb and semantic cameras listen: both fail needs_renderer
        sem.listen(sinks[sem.id])                  # the core still has a renderer, so listen() is accepted
        mute.stop()
        mute = None
        if wait_renderers([], timeout=15.0) is None:
            print(f"FATAL: the core still lists the mute renderer: {api.get_server_info()}", file=sys.stderr)
            return 2
        sinks[rgb.id].drain()
        sinks[sem.id].drain()
        raised = None
        try:
            world.tick()
        except spatialtwin.SpatialTwinError as e:
            raised = e
        check("zero renderers: world.tick raises needs_renderer",
              raised is not None and raised.code == "needs_renderer", f"{raised!r}")
        rows = {e["sensors"][0]: e for e in error_entries(world.last_tick) if e.get("sensors")}
        rgb_row, sem_row = rows.get(rgb.id), rows.get(sem.id)
        check("zero renderers: the RGB-only sensor records needs_renderer",
              bool(rgb_row) and rgb_row.get("error") == "needs_renderer" and rgb_row.get("outputs") == ["rgb"]
              and rgb_row.get("renderer") is None, repr(rgb_row))
        check("zero renderers: the label sensor records needs_renderer",
              bool(sem_row) and sem_row.get("error") == "needs_renderer" and sem_row.get("outputs") == ["semantic"],
              repr(sem_row))
        check("zero renderers: neither sensor delivered a frame",
              sinks[rgb.id].take() is None and sinks[sem.id].take() is None)
    except Exception:
        import traceback
        traceback.print_exc()
        print(f"core log tail:\n{tail(log_path)}", file=sys.stderr)
        return 2
    finally:
        for r in (limited, full, mute):
            if r is not None:
                try:
                    r.stop()
                except Exception:
                    pass
        if api is not None:
            try:
                api.close()
            except Exception:
                pass
        stop_core(proc)
        logf.close()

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
