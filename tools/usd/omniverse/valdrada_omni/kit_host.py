"""M0 headless Omniverse renderer: Isaac Sim / Kit process that serves rgb, depth and semantic captures to the core.

Run inside the valdrada-omniverse container (see tools/usd/omniverse/docker/docker-compose.yml, service `renderer`):

    /opt/isaac/bin/python tools/usd/omniverse/valdrada_omni/kit_host.py --host 127.0.0.1 --port 2000

or directly from this directory (the package's host half must be on sys.path):

    docker run --rm --runtime nvidia --ipc host --shm-size 8g -e NVIDIA_DRIVER_CAPABILITIES=all \\
      -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 -v "$PWD":/workspace/valdrada:ro \\
      -v valdrada-omniverse_omni-cache:/opt/ov --network host \\
      --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \\
      /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py --port 2000

The program is the protocol's renderer half in `client.py`, driven in `pump()` mode: the reader thread only queues
messages and every handler runs on this process's main thread, so all USD and Kit calls are legal. Before the client
connects, the static 24-tile stage is opened, the look is set (load_scene.py) and one warm-up render is made, so the
first `render.load` is answered with `pending: 0`. Then the loop holds `simulation_app.update()` between messages and
dispatches them; `render.capture` renders one Replicator frame per sensor group (capture.py).

    create_new_stage=False then omni.usd.get_context().new_stage()
        (with the default True, SimulationApp hangs forever in its headless viewport wait: S1 pitfall 1)
"""
from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:                 # tools/usd/omniverse: import valdrada_omni
    sys.path.insert(0, str(HERE.parent))

from valdrada_omni import capture as capture_mod   # noqa: E402
from valdrada_omni import scene as scene_mod        # noqa: E402
from valdrada_omni.client import RendererClient     # noqa: E402

SERVED = ("rgb", "depth", "semantic")
IDLE_UPDATE_S = 0.2          # Kit idle frame period: one discarded render product frame per ~200 ms


def _log(msg: str) -> None:
    print(f"[m0] {msg}", flush=True)


class Host:
    """RendererClient handlers: the capture side plus the M0 state bookkeeping (no actors are drawn yet)."""

    def __init__(self, capturer: capture_mod.Capturer, *, log=_log, state_every: int = 100):
        self.capturer = capturer
        self.log = log
        self.state_every = max(1, int(state_every))
        self.hello = None
        self.states = 0
        self.loads = 0
        self.last_counts: dict | None = None

    # ---------------------------------------------------------------- messages
    def on_hello(self, hello) -> None:
        self.hello = hello
        names = {int(row["id"]): str(row["name"]) for row in hello.classes if "id" in row and "name" in row}
        by_name = {name: cid for cid, name in names.items()}
        missing = [name for name in ("building", "road", "sidewalk") if name not in by_name]
        self.log(f"hello      : {hello.protocol} api {hello.api_version}; {len(names)} classes, "
                 f"{len(hello.vehicle_kinds)} vehicle kinds, {len(hello.walker_variants)} walker variants, "
                 f"geo_origin {hello.geo_origin}")
        if missing:
            self.log(f"hello      : WARNING: the hello's class table has no {', '.join(missing)}")
        env = hello.env or {}
        self.log(f"hello      : env time_of_day={env.get('time_of_day')} night={env.get('night')} "
                 f"rain={env.get('rain')}; load seq={getattr(hello.load, 'seq', None)}")

    def on_load(self, load) -> dict:
        self.loads += 1
        self.log(f"load       : seq={load.seq} frame={load.frame} tier={load.tier} "
                 f"tiles={len(load.tiles)} cells={len(load.cells)} chunks={len(load.chunks)}; "
                 f"the static block is already on the stage, answering pending 0")
        return {"pending": 0, "resident": {"tiles": "static scene.usda",
                                           "cells": len(load.cells), "chunks": len(load.chunks)}}

    def on_state(self, table) -> None:
        self.states += 1
        counts = dict(table.counts or {})
        moved = len(getattr(table.diff, "moved", ()) or ()) if table.diff is not None else 0
        if self.states == 1 or self.states % self.state_every == 0 or counts != self.last_counts:
            self.last_counts = counts
            self.log(f"state      : #{self.states} frame={getattr(table.diff, 'frame', 0)} moved={moved} "
                     f"counts={counts} (M0 draws no actors; M1)")

    def on_capture(self, request):
        return self.capturer(request)

    def on_error(self, err) -> None:
        self.log(f"core error : {err.code}: {err.message or ''}")


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="the core's host (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=2000, help="the core's renderer port (default 2000)")
    ap.add_argument("--scene", default=None, help="stage to open; default $VALDADA_SCENE or out/usd/scene.usda")
    ap.add_argument("--repo", default=None, help="repository root; default $VALDADA_REPO or this file's repository")
    ap.add_argument("--width", type=int, default=1280, help="SimulationApp window width (warm-up product size)")
    ap.add_argument("--height", type=int, default=720, help="SimulationApp window height")
    ap.add_argument("--subframes", type=int, default=2, help="Replicator rt_subframes per capture (S1: 2 with AA off)")
    ap.add_argument("--state-every", type=int, default=100, help="log every Nth render.state when counts hold")
    ap.add_argument("--load-timeout", type=float, default=300.0,
                    help="seconds to wait for the stage's file loads before proceeding (textures keep streaming in renders)")
    ap.add_argument("--no-scene", action="store_true", help="debug: skip the stage (empty world, no tiles)")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    t_proc = time.perf_counter()
    _log(f"starting SimulationApp (headless {args.width}x{args.height}, create_new_stage=False)")
    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": True, "width": args.width, "height": args.height,
                                    "create_new_stage": False})
    _log(f"SimulationApp ready in {time.perf_counter() - t_proc:.1f} s")

    import carb.settings  # noqa: F401,E402
    import omni.kit.app  # noqa: E402
    import omni.replicator.core as rep  # noqa: F401,E402
    import omni.usd  # noqa: E402

    app = omni.kit.app.get_app()  # noqa: F841 - imported for its side effect (the app is the process)
    ctx = omni.usd.get_context()
    repo = scene_mod.repo_root(args.repo)

    if args.no_scene:
        ctx.new_stage()
        for _ in range(2):
            simulation_app.update()
        stage = ctx.get_stage()
        _log("stage      : --no-scene: empty stage (debug)")
    else:
        stage = scene_mod.open_stage(ctx, simulation_app, scene_mod.scene_path(repo, args.scene),
                                     log=_log, timeout=args.load_timeout)
        scene_mod.fit_semantic_budget(stage, log=_log)
    scene_mod.setup_look(stage, repo=repo, log=_log)

    capturer = capture_mod.Capturer(log=_log, rt_subframes=args.subframes)
    capturer.attach_stage(stage)
    if args.no_scene or not capturer.pose_from_scene_camera():
        _log("capture    : no /Cam in the stage; warm-up from the capture camera's default pose")
    for _ in range(3):
        simulation_app.update()
    capturer.warmup(args.width, args.height)

    host = Host(capturer, log=_log, state_every=args.state_every)
    client = RendererClient(args.host, args.port, handlers=host, outputs=list(SERVED),
                            renderer="omniverse", log=_log)
    stop = threading.Event()

    def _terminate(signum, frame):                       # noqa: ARG001 - signal handler signature
        _log(f"signal {signum}: stopping")
        stop.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, _terminate)

    answered = 0
    try:
        client.link.start()
        _log(f"renderer   : ready, attaching to {args.host}:{args.port} (outputs {', '.join(SERVED)})")
        last_report = time.monotonic()
        last_update = 0.0
        while not stop.is_set():
            # pump() blocks on the link while the queue is empty, so a capture's step() runs as soon as it arrives.
            # An active render product renders on *every* app.update() (S1), so idle updates are throttled: a frame
            # goes to Kit only when no message was dispatched and the last idle update is older than IDLE_UPDATE_S.
            # During a synchronous tick (state -> capture -> result) no idle frame is rendered at all.
            n = client.pump(timeout=0.05)
            now = time.monotonic()
            if n == 0 and now - last_update >= IDLE_UPDATE_S:
                simulation_app.update()
                last_update = time.monotonic()
            elif n == 0 and not client.link.connected:
                time.sleep(0.05)
            if now - last_report >= 60.0:
                last_report = now
                first = capturer.first_capture_ms
                _log(f"renderer   : {client.format_stats()}  states={host.states} loads={host.loads}  "
                     f"first capture={'-' if first is None else f'{first:.0f} ms'}  "
                     f"last counts={host.last_counts}")
    finally:
        try:
            answered = client.stop()
        except Exception as exc:                         # noqa: BLE001 - still close the app
            _log(f"renderer   : stop failed: {exc!r}")
        _log(f"renderer   : stopped, {answered} waiting capture(s) answered renderer_exiting; "
             f"{client.format_stats()}")
        # Kit's native teardown can deadlock (the NVBug 5948099 class of shutdown hang): never wait on it forever.
        threading.Timer(15.0, lambda: os._exit(0)).start()
        try:
            simulation_app.close()
        except Exception as exc:                         # noqa: BLE001
            _log(f"renderer   : SimulationApp.close failed: {exc!r}")
        os._exit(0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
