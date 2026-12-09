"""Wire protocol: length-prefixed frames over TCP (docs/api/protocol.md).

Every frame is ``[u32 big-endian length N][u8 kind][N-1 payload bytes]``; kind 1 is a UTF-8 JSON object, kind 2 a
binary blob. A JSON message with ``"blobs": k`` is followed by exactly k blob frames. Requests carry an ``id``;
responses echo it. Unsolicited ``{"event": ...}`` messages (sensor data) are dispatched to listeners on the reader
thread, in arrival order, and always before the response to the ``world.tick`` that produced them.
"""
from __future__ import annotations

import json
import math
import socket
import struct
import threading
import traceback
from typing import Any, Callable, Dict, List, Optional, Tuple

KIND_JSON = 1
KIND_BLOB = 2


def _first_nonfinite(value: Any, path: str):
    """The first non-finite float in a request body as ``(path, value)``, else ``None``.

    ``json.dumps`` writes ``NaN``/``Infinity`` by default; those are not JSON and the server rejects the whole frame,
    which used to cost the caller its call timeout. The request encoder now refuses them up front, naming the field.
    """
    if isinstance(value, float):
        return None if math.isfinite(value) else (path, value)
    if isinstance(value, dict):
        for key, item in value.items():
            hit = _first_nonfinite(item, f"{path}.{key}")
            if hit is not None:
                return hit
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            hit = _first_nonfinite(item, f"{path}[{index}]")
            if hit is not None:
                return hit
    return None


_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "0.0.0.0")


def no_renderer_help(host: str, port: int) -> str:
    """What to do when a sensor needs a renderer and none is attached to the core at host:port (the text a needs_renderer
    error ends with). The address is the one of the connection that failed."""
    if host in _LOCAL_HOSTS:
        omni = (f"  Source checkout, Omniverse: tools/usd/omniverse/run_omniverse.py --attach --port {port}\n"
                f"      (without --attach it starts the core and the renderer; a cold start takes 10-13 min)\n")
    else:
        omni = (f"  Source checkout, Omniverse: run tools/usd/omniverse/run_omniverse.py --attach --port {port} on {host} itself "
                f"(it attaches to a core on its own machine)\n")
    return (
        f"\nNo renderer is attached to the core at {host}:{port}. The core simulates the city and draws nothing; a renderer "
        f"process attaches to this same address and draws. Start one:\n"
        f"{omni}"
        f"  Packaged Unreal: ValdradaUE.sh --renderer-only --core-host {host} --port {port}   "
        f"(Windows: ValdradaUE.ps1 or ValdradaUE.bat with the same options)\n"
        f"  Windows release: Valdrada.exe draws for itself; use it as the server instead of a headless core.\n"
        f"Then block until it is attached: client.wait_for_renderer(timeout=900); client.get_renderer_info() shows what it serves.")


def _is_no_renderer(message: str) -> bool:
    low = message.lower()
    return "no renderer" in low or "needs a renderer client" in low


class SpatialTwinError(RuntimeError):
    """An error reported by the simulator (``code`` is a short machine-readable tag).

    A ``needs_renderer`` error raised for a connection (``address`` is its ``(host, port)``) ends with what to start at
    that address, or, when a renderer is attached that lacks the output, with where to read what it serves."""

    def __init__(self, code: str, message: str, address: Optional[Tuple[str, int]] = None):
        if address is not None and code == "needs_renderer" and "get_renderer_info" not in message:
            if _is_no_renderer(message):
                message += no_renderer_help(*address)
            else:
                message += "\nWhat the attached renderer serves: client.get_renderer_info().outputs."
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message

    def __reduce__(self):
        return (_rebuild_error, (type(self), self.code, self.message))


def _rebuild_error(cls, code: str, message: str):
    """Unpickle an error without running __init__ again (it would re-append the needs_renderer help text)."""
    err = cls.__new__(cls)
    RuntimeError.__init__(err, f"{code}: {message}")
    err.code, err.message = code, message
    return err


ValdradaError = BoundlessError = SpatialTwinError   # the former class names, kept for older scripts


class ConnectionClosed(SpatialTwinError):
    def __init__(self, message: str = "the connection to the simulator closed"):
        super().__init__("connection_closed", message)


class _Slot:
    __slots__ = ("event", "result", "error")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: Any = None
        self.error: Optional[dict] = None


class Transport:
    """One TCP connection to a Valdrada server, with a reader thread."""

    def __init__(self, host: str, port: int, timeout: float = 60.0):
        self.host, self.port = host, port
        self.timeout = timeout
        self._sock = socket.create_connection((host, port), timeout=min(timeout, 10.0))
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._sock.settimeout(None)
        self._send_lock = threading.Lock()
        self._pending: Dict[int, _Slot] = {}
        self._next_id = 1
        self._listeners: Dict[int, Callable[[dict, List[memoryview]], None]] = {}
        self._closed = False
        self._close_reason = "the connection to the simulator closed"
        self._reader = threading.Thread(target=self._run, name="spatialtwin-reader", daemon=True)
        self._reader.start()

    # ------------------------------------------------------------------ sending
    def call(self, method: str, params: Optional[dict] = None, timeout: Optional[float] = None) -> Any:
        if self._closed:
            raise ConnectionClosed(self._close_reason)
        slot = _Slot()
        with self._send_lock:
            rid = self._next_id
            self._next_id += 1
            body = {"id": rid, "method": method, "params": params or {}}
            # allow_nan=False turns a NaN/Infinity anywhere in the request into a local error instead of a frame the
            # server must reject with bad_json (which the client could only await until its timeout)
            try:
                payload = json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
            except ValueError:
                hit = _first_nonfinite(body["params"], "params")
                if hit is None:
                    raise
                where, bad = hit
                raise ValueError(
                    f"{method}: {where} is not a finite float ({bad!r}); NaN and Infinity cannot be sent") from None
            self._pending[rid] = slot
            try:
                self._sock.sendall(struct.pack(">IB", len(payload) + 1, KIND_JSON) + payload)
            except OSError as e:
                self._pending.pop(rid, None)
                raise ConnectionClosed(f"send failed: {e}") from e
        if not slot.event.wait(self.timeout if timeout is None else timeout):
            self._pending.pop(rid, None)
            raise TimeoutError(f"{method}: no answer from the simulator within {self.timeout if timeout is None else timeout:.0f} s")
        if slot.error is not None:
            if slot.error.get("code") == "connection_closed":
                raise ConnectionClosed(slot.error.get("message", ""))
            raise SpatialTwinError(slot.error.get("code", "error"), slot.error.get("message", ""), (self.host, self.port))
        return slot.result

    # ------------------------------------------------------------------ listeners
    def add_listener(self, sensor_id: int, fn: Callable[[dict, List[memoryview]], None]) -> None:
        self._listeners[sensor_id] = fn

    def remove_listener(self, sensor_id: int) -> None:
        self._listeners.pop(sensor_id, None)

    def listening_ids(self) -> List[int]:
        """The sensor ids with a listener on this connection (the sensors that deliver events to this client)."""
        return list(self._listeners)

    # ------------------------------------------------------------------ reading
    def _recv_exact(self, n: int) -> memoryview:
        buf = bytearray(n)
        view = memoryview(buf)
        got = 0
        while got < n:
            k = self._sock.recv_into(view[got:], n - got)
            if k == 0:
                raise ConnectionClosed()
            got += k
        return view

    def _read_frame(self):
        head = self._recv_exact(5)
        n, kind = struct.unpack(">IB", head)
        return kind, self._recv_exact(n - 1)

    def _run(self) -> None:
        try:
            while True:
                kind, payload = self._read_frame()
                if kind != KIND_JSON:
                    continue
                msg = json.loads(bytes(payload).decode("utf-8"))
                blobs = [self._read_frame()[1] for _ in range(int(msg.get("blobs", 0) or 0))]
                if "event" in msg:
                    fn = self._listeners.get(msg.get("sensor"))
                    if fn is not None:
                        try:
                            fn(msg, blobs)
                        except Exception:  # a user callback must never kill the connection
                            traceback.print_exc()
                    continue
                slot = self._pending.pop(msg.get("id"), None)
                if slot is None:
                    continue
                slot.result = msg.get("result")
                slot.error = msg.get("error")
                slot.event.set()
        except (ConnectionClosed, OSError) as e:
            self._close_reason = str(e) or self._close_reason
        finally:
            self._closed = True
            for slot in list(self._pending.values()):
                slot.error = {"code": "connection_closed", "message": self._close_reason}
                slot.event.set()
            self._pending.clear()

    def close(self) -> None:
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()
