"""The renderer client's dispatch loop: render.hello, render.load, render.state, render.capture (docs-vitepress/specs/render-protocol.md).

`RendererClient` owns a `Link`, sends the hello once per connection, answers every render.load with render.loaded
(pending from `on_load`, 0 by default), decodes each render.state into an `ActorTable` and hands it to `on_state`, and
answers each render.capture from `on_capture` with render.result, its planes in `outputs` order. The default capture
handler, `SolidCapture`, returns a synthetic solid-colour plane per output, so the whole path can be exercised without
Kit; a renderer that cannot serve an output answers `unsupported_output` (section 8).

Threading: handlers run on the client's dispatch thread, never on the Kit main thread, so a USD layer either runs the
dispatch on the main thread with `pump()` (no background thread; the host loop calls it every frame) or hands the
diffs to the main thread itself. The link's reader thread never touches the table or any handler.

Standard library plus numpy; no Kit or USD.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from . import protocol
from .actors import ActorTable
from .link import Link, Message
from .protocol import CaptureRequest, ErrorReply, HelloResult, LoadSet, StateEvent


@dataclass
class CaptureReply:
    """What a capture handler returns: the render.result params and its blobs (outputs order, labels excluded)."""

    params: dict
    blobs: list[bytes] = field(default_factory=list)


class SolidCapture:
    """The stub capture handler: a synthetic solid-colour plane per output, proving the capture path end to end."""

    def __init__(self, *, rgb: Sequence[int] = (24, 32, 48, 255), class_id: int = 3, instance_code: int = 0,
                 depth: float = 50.0, depth_max: float = 20000.0, log=None):
        self.rgb_value = tuple(int(v) for v in rgb)
        self.class_id = int(class_id)
        self.instance_code = int(instance_code) & 0xFFFFFF
        self.depth = float(depth)
        self.depth_max = float(depth_max)
        self._cache: dict[tuple, bytes] = {}

    def _plane(self, output: str, width: int, height: int) -> bytes:
        key = (output, width, height)
        plane = self._cache.get(key)
        if plane is not None:
            return plane
        if output == "rgb":
            a = np.empty((height, width, 4), np.uint8)
            a[..., 0], a[..., 1], a[..., 2], a[..., 3] = self.rgb_value
            plane = protocol.rgba8(a)
        elif output == "semantic":
            plane = protocol.class_u8(np.full((height, width), self.class_id, np.uint8))
        elif output == "instance":
            plane = protocol.instance_rgba8(np.full((height, width), self.instance_code, np.uint32))
        elif output == "depth":
            plane = protocol.depth_f32(np.full((height, width), self.depth, np.float32))
        else:
            raise KeyError(output)
        self._cache[key] = plane
        return plane

    def __call__(self, request: CaptureRequest) -> CaptureReply:
        unknown = [o for o in request.outputs if o not in protocol.OUT_FORMAT]
        if unknown:
            return CaptureReply(protocol.error_result_params(
                request.capture, "unsupported_output",
                f"this renderer does not serve {', '.join(unknown)}", frame=request.frame))
        planes: dict[str, bytes] = {}
        for output in request.outputs:
            if output != "labels":
                planes[output] = self._plane(output, int(request.width), int(request.height))
        labels = None
        if "labels" in request.outputs:
            labels = {"camera": self._camera(request), "instances": [], "classes": []}
        params, blobs = protocol.build_result(
            request, planes, labels=labels,
            depth_max=self.depth_max if "depth" in request.outputs else None,
            timing={"synthetic": True})
        return CaptureReply(params, blobs)

    @staticmethod
    def _camera(request: CaptureRequest) -> dict:
        """The capture's camera block (protocol section 6), with a K from the vertical fov and the aspect."""
        cam = dict(request.camera)
        if request.width > 0 and request.height > 0 and "fov_y_deg" in cam:
            fy = (request.height * 0.5) / np.tan(np.deg2rad(float(cam["fov_y_deg"])) * 0.5)
            cx, cy = request.width * 0.5, request.height * 0.5
            cam.setdefault("K", [[float(fy), 0.0, float(cx)], [0.0, float(fy), float(cy)], [0.0, 0.0, 1.0]])
        return cam


class RendererClient:
    """A renderer client of the core: link, dispatch loop, actor table and the four handlers.

    handlers: a dict or object with optional `on_hello(hello)`, `on_load(load) -> pending`, `on_state(table)`,
    `on_capture(request) -> CaptureReply | (params, blobs) | None` (None means SolidCapture). `on_load` may return an
    int pending count or a dict with `pending` and `resident`.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 2000, handlers: Mapping | Any = None, *,
                 outputs: Sequence[str] = protocol.OUTPUTS, renderer: str = protocol.RENDERER,
                 version: str = protocol.VERSION, max_size: Sequence[int] = protocol.DEFAULT_MAX_SIZE,
                 tier: str = "high", amodal: bool = True, log: Callable[[str], None] | None = None,
                 gpu: str | None = None, load_cameras: bool = False, coalesce_states: bool = False):
        self.host, self.port = host, int(port)
        self.handlers = handlers
        self.outputs = list(outputs)
        self.renderer = renderer
        self.version = version
        self.max_size = tuple(max_size)
        self.tier = tier
        self.amodal = bool(amodal)
        self.gpu = gpu                                # the hello's `gpu`: the name of the GPU Kit renders on (None: omitted)
        self.load_cameras = bool(load_cameras)        # the hello's `load_cameras`: render.load carries the cameras (--stream)
        # pump() hands the on_state handler ONE state per run of queued states (every state still updates the table). Off by
        # default: the handler then sees every state. --stream turns it on: while `world.wait_until_loaded` waits the core
        # sends a state every 100 ms, the pools need 110 ms to draw one, and the tile chunks of a load run between the pump
        # calls, so without it the queue grew by ~64 states a chunk (a 21-tile ring took 8.6 min, a capture sat behind minutes
        # of states and timed out)
        self.coalesce_states = bool(coalesce_states)
        self.states_coalesced = 0                     # states whose handler call was folded into a later one's
        self._log_lock = threading.Lock()
        self.log = self._make_log(log)
        self.link = Link(host, self.port, log=self.log)
        self.table = ActorTable()
        self.hello: HelloResult | None = None
        self.last_load: LoadSet | None = None
        self._load_answered_seq: int | None = None
        self.last_error: ErrorReply | None = None
        self.stub = SolidCapture(log=self.log)
        self.stats: dict[str, int] = {"hello": 0, "load": 0, "state": 0, "capture": 0, "result": 0,
                                      "error": 0, "ack": 0, "other": 0, "exiting": 0}
        self.state_events: list[tuple[float, StateEvent]] = []       # (monotonic receive time, event)
        self.capture_times: list[dict] = []                          # one per answered capture
        self._next_id = 1
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _make_log(self, log: Callable[[str], None] | None) -> Callable[[str], None]:
        """One lock around the log sink: the link's reader thread and the dispatch thread both log."""
        base = log or (lambda msg: print(msg, flush=True))

        def _log(msg: str) -> None:
            with self._log_lock:
                base(msg)

        return _log

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> "RendererClient":
        self.link.start()
        self._thread = threading.Thread(target=self._loop, name="valdrada-renderer", daemon=True)
        self._thread.start()
        return self

    @property
    def running(self) -> bool:
        return not self._stop.is_set()

    def stop(self) -> int:
        """Stop dispatching, answer the core's waiting captures with renderer_exiting, close the socket."""
        already = self._stop.is_set()
        self._stop.set()
        # answer the core first: a capture handler may still be rendering, and the core's tick is waiting on it
        answered = self.link.cancel_pending()
        self.stats["exiting"] += answered
        if not already and self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5.0)
        self.link.close()
        self._thread = None
        return answered

    close = stop

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.link.take_connected_edge():
                self.send_hello()
            msg = self.link.poll(timeout=0.2)
            if msg is None:
                continue
            try:
                self.dispatch(msg)
            except Exception as exc:                          # a handler's bug must not kill the link
                self.stats["error"] += 1
                self.log(f"renderer: dispatch failed: {exc!r}")

    def pump(self, max_messages: int = 64, timeout: float = 0.0) -> int:
        """Dispatch up to max_messages queued messages on the calling thread (the Kit main loop's entry point)."""
        if self.link.take_connected_edge():
            self.send_hello()
        n = 0
        run: list = []                               # diffs of the states whose handler call is deferred (coalesce_states)
        while n < max_messages:
            msg = self.link.poll(timeout=timeout if n == 0 else 0.0)
            if msg is None:
                break
            n += 1
            if self.coalesce_states and msg.json.get("event") == protocol.EVENT_STATE:
                self._on_state(protocol.parse_state(msg), run)
                continue
            if run:
                self._flush_states(run)              # a capture or load set sees every state queued before it
            self.dispatch(msg)
        if run:
            self._flush_states(run)
        return n

    # ---------------------------------------------------------------- senders
    def _id(self) -> int:
        rid = self._next_id
        self._next_id += 1
        return rid

    def send(self, method: str, params: dict, blobs=()) -> bool:
        return self.link.send({"id": self._id(), "method": method, "params": params}, blobs)

    def send_hello(self) -> bool:
        self._load_answered_seq = None              # a new connection: the core's sequences start again
        params = protocol.hello_params(self.outputs, renderer=self.renderer, version=self.version,
                                       max_size=self.max_size, tier=self.tier, amodal=self.amodal, gpu=self.gpu,
                                       load_cameras=self.load_cameras)
        ok = self.send(protocol.METHOD_HELLO, params)
        self.log(f"renderer: render.hello -> {self.host}:{self.port} ({', '.join(self.outputs)}; tier {self.tier})")
        return ok

    # ---------------------------------------------------------------- handlers
    def _handler(self, name: str):
        h = self.handlers
        if h is None:
            return None
        fn = h.get(name) if isinstance(h, Mapping) else getattr(h, name, None)
        return fn if callable(fn) else None

    def _call(self, name: str, *args):
        fn = self._handler(name)
        return fn(*args) if fn is not None else None

    # ---------------------------------------------------------------- dispatch
    def dispatch(self, msg: Message) -> None:
        obj = msg.json
        if "event" in obj:
            ev = obj["event"]
            if ev == protocol.EVENT_STATE:
                self._on_state(protocol.parse_state(msg))
            elif ev == protocol.EVENT_LOAD:
                self._on_load(protocol.parse_load(msg))
            elif ev == protocol.EVENT_CAPTURE:
                self._on_capture(protocol.parse_capture(msg))
            else:
                self.stats["other"] += 1
            return
        err = protocol.parse_error(msg)
        if err is not None:
            self.stats["error"] += 1
            self.last_error = err
            self.log(f"renderer: core error {err.code}: {err.message or ''}")
            self._call("on_error", err)
            return
        if protocol.is_hello_result(msg):
            hello = protocol.parse_hello(msg)
            self.hello = hello
            self.table.set_kinds(hello.vehicle_kinds)
            self.stats["hello"] += 1
            self.log(f"renderer: attached to the core: {hello.protocol}, API {hello.api_version}, "
                     f"{len(hello.classes)} classes, {len(hello.vehicle_kinds)} vehicle kinds, "
                     f"{len(hello.walker_variants)} walker variants")
            self._call("on_hello", hello)
            if hello.load is not None:
                self._apply_load(hello.load, count=False)
            return
        if "result" in obj:
            self.stats["ack"] += 1
            return
        self.stats["other"] += 1

    def _on_load(self, load: LoadSet) -> None:
        self.stats["load"] += 1
        self._apply_load(load, count=True)

    def _apply_load(self, load: LoadSet, *, count: bool) -> None:
        self.last_load = load
        # the hello carries the same load set the core sent as render.load just before it (updateLoad sends the event
        # first): answering it again with pending 0 would overwrite the host's real answer for that sequence
        if not count and load.seq is not None and load.seq == self._load_answered_seq:
            return
        answer = self._call("on_load", load) if count else None
        pending, resident = 0, None
        if isinstance(answer, Mapping):
            pending = int(answer.get("pending", 0))
            resident = answer.get("resident")
        elif answer is not None:
            pending = int(answer)
        if resident is None:
            resident = {"cells": len(load.cells), "chunks": len(load.chunks), "tiles": len(load.tiles)}
        if load.seq is not None:
            self._load_answered_seq = load.seq
        self.send(protocol.METHOD_LOADED, protocol.loaded_params(load.frame, load.seq, pending, resident))

    def report_loaded(self, pending: int = 0, resident: Mapping | None = None) -> bool:
        """Send render.loaded for the latest load set with freshly measured pending/resident.

        Unreal's `ReportLoaded` re-sends while a load is still compiling (UEStreaming.cpp:354-407); a Kit host whose
        textures/MDL assets are still loading does the same, so `world.wait_until_loaded()` sees the real count fall to
        zero instead of the one-shot answer. The core ignores a `seq` that is not its newest load set.
        """
        load = self.last_load
        if load is None:
            return False
        if resident is None:
            resident = {"cells": len(load.cells), "chunks": len(load.chunks), "tiles": len(load.tiles)}
        return self.send(protocol.METHOD_LOADED, protocol.loaded_params(load.frame, load.seq, pending, resident))

    def _on_state(self, state: StateEvent, run: list | None = None) -> None:
        """Apply one state to the table; with `run` the on_state handler call is left to `_flush_states`."""
        self.stats["state"] += 1
        diff = self.table.apply_state(state)
        received = time.monotonic()
        self.state_events.append((received, state))
        if len(self.state_events) > 1024:
            del self.state_events[:-1024]
        if run is not None:
            run.append(diff)
            return
        self._call("on_state", self.table)

    def _flush_states(self, run: list) -> None:
        """One on_state call for a run of states already applied to the table: its diff is the run's net change.

        The table holds the newest poses; what the handler needs of the older states is their adds, removes and moved ids. An
        actor a later state of the run removed again was never drawn (the table dropped it): its add is cancelled. The pool
        removes before it adds, so a remove-then-add of one id across the run stays correct.
        """
        last = run[-1]
        if len(run) > 1:
            adds: dict[int, dict] = {}
            removes: list[int] = []
            for d in run:
                for rec in d.adds:
                    adds[int(rec["id"])] = rec
                for rid in d.removes:
                    if adds.pop(int(rid), None) is None:
                        removes.append(int(rid))
            last.adds, last.removes = list(adds.values()), removes
            for name in ("moved", "moved_vehicles", "moved_walkers", "moved_trains"):
                setattr(last, name, list(dict.fromkeys(i for d in run for i in getattr(d, name))))
            last.dt = sum(d.dt for d in run)                 # the clip clocks advance by the whole run, as the poses do
            self.states_coalesced += len(run) - 1
        del run[:]
        self.table.diff = last
        self._call("on_state", self.table)

    def _on_capture(self, request: CaptureRequest) -> None:
        self.stats["capture"] += 1
        t0 = time.monotonic()
        self.link.note_pending(request.capture, True)
        try:
            reply = self._call("on_capture", request)
            if reply is None:
                reply = self.stub(request)
            if isinstance(reply, CaptureReply):
                params, blobs = reply.params, reply.blobs
            elif isinstance(reply, tuple) and len(reply) == 2:
                params, blobs = reply
            elif isinstance(reply, Mapping):
                params, blobs = dict(reply), []
            elif hasattr(reply, "params"):
                params, blobs = reply.params, getattr(reply, "blobs", [])
            else:
                raise TypeError(f"on_capture returned {type(reply).__name__}")
        except Exception as exc:
            self.log(f"renderer: capture {request.capture} failed: {exc!r}")
            params = protocol.error_result_params(request.capture, "internal", str(exc), frame=request.frame)
            blobs = []
        self.link.note_pending(request.capture, False)
        ok = self.link.send({"id": self._id(), "method": protocol.METHOD_RESULT, "params": params}, blobs)
        self.stats["result"] += 1
        self.capture_times.append({
            "capture": request.capture, "frame": request.frame, "outputs": list(request.outputs),
            "width": request.width, "height": request.height, "primary": request.primary,
            "ms": (time.monotonic() - t0) * 1000.0, "blobs": len(blobs), "bytes": sum(len(b) for b in blobs),
            "sent": bool(ok), "error": params.get("error", {}).get("code") if isinstance(params.get("error"), Mapping) else None,
        })
        if len(self.capture_times) > 2048:
            del self.capture_times[:-2048]

    # ---------------------------------------------------------------- summary
    def format_stats(self) -> str:
        c = self.stats
        return (f"hello {c['hello']}  load {c['load']}  state {c['state']}  capture {c['capture']}  "
                f"result {c['result']}  error {c['error']}  exiting {c['exiting']}")
