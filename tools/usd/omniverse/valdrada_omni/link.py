"""The socket half of the Omniverse renderer client (docs-vitepress/reference/wire-protocol.md framing, docs-vitepress/specs/render-protocol.md §2).

Mirrors Unreal's FValdradaLink (ValdradaLink.h): a reader thread connects to the core, retrying every
second, and parses whole messages into a queue the dispatch loop drains. A frame is

    [u32 big-endian length N][u8 kind][N-1 bytes payload],  kind 1 JSON (UTF-8), kind 2 a binary blob

and a JSON message with ``blobs: n`` is followed by its n blobs. Sends are serialised by a lock and may come from any
thread, so a capture result can be answered from a worker while the reader thread is blocked in recv. Every
(re)connection sets a fresh edge the caller takes to send ``render.hello`` again.

Pending capture ids are kept here, not in the client, so a shutdown can answer the core's outstanding captures with
``renderer_exiting`` from any thread, as FValdradaLink::CancelPending does.

No Kit or USD import: this module runs on the host with the standard library alone.
"""
from __future__ import annotations

import json
import queue
import select
import socket
import threading
import time

KIND_JSON = 1
KIND_BLOB = 2
MAX_FRAME = 1024 * 1024 * 1024       # a render.result carries whole planes (~3.7 MB at 1280 x 720 rgba8)
SOCKET_BUFFER = 8 * 1024 * 1024


class Message:
    """One complete message: its JSON object and the blobs that followed it, in order."""

    __slots__ = ("json", "blobs")

    def __init__(self, json: dict, blobs=()):
        self.json = json
        self.blobs = list(blobs)

    def __repr__(self) -> str:
        ev = self.json.get("event") or self.json.get("method") or ("reply" if "result" in self.json else "message")
        return f"Message({ev!r}, blobs={len(self.blobs)})"


class Link:
    """A transport link to the core: reader thread, serialised sends, reconnect with a fresh-connection edge."""

    def __init__(self, host: str = "127.0.0.1", port: int = 2000, *, connect_timeout: float = 5.0,
                 retry_seconds: float = 1.0, log=None):
        self.host, self.port = host, int(port)
        self.connect_timeout = connect_timeout
        self.retry_seconds = retry_seconds
        self._log = log or (lambda msg: None)
        self._inbox: queue.Queue[Message] = queue.Queue()
        self._send_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._connected = False
        self._fresh = False
        self._run = False
        self._thread: threading.Thread | None = None
        self._pending: set[int] = set()
        self._cancel_id = 1_000_000_000          # Unreal's id base for the shutdown's render.result answers

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> "Link":
        if self._thread is not None:
            return self
        self._run = True
        self._thread = threading.Thread(target=self._reader, name="valdrada-link", daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        """Stop the reader, close the socket and discard queued messages."""
        self._run = False
        with self._send_lock:
            sock, self._sock = self._sock, None
            self._connected = False
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5.0)
        self._thread = None
        while True:
            try:
                self._inbox.get_nowait()
            except queue.Empty:
                break

    @property
    def connected(self) -> bool:
        return self._connected

    def take_connected_edge(self) -> bool:
        """True once after every (re)connection: the caller sends render.hello again."""
        if not self._fresh:
            return False
        self._fresh = False
        return True

    # ---------------------------------------------------------------- receive
    def poll(self, timeout: float | None = 0.0) -> Message | None:
        """The next complete message (None if there is none within `timeout`; 0 is non-blocking)."""
        try:
            if not timeout:
                return self._inbox.get_nowait()
            return self._inbox.get(timeout=timeout)
        except queue.Empty:
            return None

    def _reader(self) -> None:
        while self._run:
            sock = self._sock
            if sock is None:
                if not self._connect():
                    if self._run:
                        time.sleep(self.retry_seconds)
                    continue
                sock = self._sock
            try:
                kind, payload = self._recv_frame(sock)
                if kind != KIND_JSON:
                    continue                         # a blob nobody announced
                try:
                    obj = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._log("link: a message that is not JSON, dropped")
                    continue
                if not isinstance(obj, dict):
                    continue
                nblobs = int(obj.get("blobs") or 0)
                blobs = []
                for _ in range(nblobs):
                    k2, blob = self._recv_frame(sock)
                    if k2 != KIND_BLOB:
                        raise ConnectionError("announced blob is not a blob frame")
                    blobs.append(blob)
                self._inbox.put(Message(obj, blobs))
            except (EOFError, OSError, ConnectionError) as exc:
                if self._run and not isinstance(exc, EOFError):
                    self._log(f"link: connection lost ({exc})")
                elif self._run:
                    self._log("link: the core closed the connection")
                self._drop(sock)
                if self._run:
                    time.sleep(0.1)

    def _connect(self) -> bool:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.connect_timeout)
            sock.connect((self.host, self.port))
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCKET_BUFFER)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SOCKET_BUFFER)
            except OSError:
                pass
            sock.settimeout(None)                    # blocking; the reader waits in select, the sender in sendall
        except OSError:
            try:
                sock.close()
            except OSError:
                pass
            return False
        with self._send_lock:
            if not self._run:
                sock.close()
                return False
            self._sock = sock
            self._connected = True
            self._fresh = True
        self._log(f"link: connected to the core at {self.host}:{self.port}")
        return True

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int, stop) -> bytes:
        buf = bytearray(n)
        view = memoryview(buf)
        got = 0
        while got < n:
            if not stop():
                raise EOFError("stopping")
            try:
                ready, _, _ = select.select([sock], [], [], 0.25)
            except (OSError, ValueError) as exc:      # closed from another thread
                raise OSError(str(exc)) from exc
            if not ready:
                continue
            try:
                chunk = sock.recv_into(view[got:], n - got)
            except OSError:
                raise
            if chunk == 0:
                raise EOFError("closed")
            got += chunk
        return bytes(buf)

    def _recv_frame(self, sock: socket.socket):
        head = self._recv_exact(sock, 5, lambda: self._run)
        n = (head[0] << 24) | (head[1] << 16) | (head[2] << 8) | head[3]
        if n < 1 or n > MAX_FRAME:
            raise ConnectionError(f"bad frame length {n}")
        kind = head[4]
        payload = self._recv_exact(sock, n - 1, lambda: self._run)
        return kind, payload

    def _drop(self, sock: socket.socket | None) -> None:
        with self._send_lock:
            if self._sock is sock:
                self._sock = None
                self._connected = False
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    # ---------------------------------------------------------------- send
    def send(self, msg: dict, blobs=()) -> bool:
        """One JSON message and its blobs, framed. False if the connection is down."""
        blobs = list(blobs)
        if blobs:
            msg = {**msg, "blobs": len(blobs)}
        try:
            payload = json.dumps(msg, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (TypeError, ValueError) as exc:
            self._log(f"link: a message that cannot be serialised ({exc})")
            return False
        with self._send_lock:
            sock = self._sock
            if sock is None or not self._connected:
                return False
            try:
                sock.sendall(self._frame(KIND_JSON, payload))
                for blob in blobs:
                    sock.sendall(self._frame(KIND_BLOB, bytes(blob)))
                return True
            except OSError as exc:
                self._log(f"link: send failed ({exc})")
        self._drop(sock)
        return False

    @staticmethod
    def _frame(kind: int, payload: bytes) -> bytes:
        n = len(payload) + 1
        return n.to_bytes(4, "big") + bytes((kind,)) + payload

    # ---- pending captures (the core's render.capture ids still waiting for an answer)
    def note_pending(self, capture: int, waiting: bool) -> None:
        with self._pending_lock:
            if waiting:
                self._pending.add(int(capture))
            else:
                self._pending.discard(int(capture))

    def cancel_pending(self) -> int:
        """Answer every waiting capture with renderer_exiting; returns how many were answered."""
        with self._pending_lock:
            ids = sorted(self._pending)
            self._pending.clear()
        for capture in ids:
            self.send({
                "id": self._cancel_id,
                "method": "render.result",
                "params": {"capture": capture, "error": {"code": "renderer_exiting",
                                                         "message": "the renderer is shutting down"}},
            })
            self._cancel_id += 1
        return len(ids)
