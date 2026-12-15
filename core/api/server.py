# The API's TCP half for a core process: the framing and routing of the wire protocol, with no page.
#
#   [u32 big-endian length N][u8 kind][N-1 payload bytes]      kind 1 = JSON (UTF-8), kind 2 = binary blob
#
# Requests are {id, method, params}; answers {id, result} or {id, error: {code, message}}, in order per connection.

from __future__ import annotations

import asyncio
from collections import deque
import json
import re
import socket
import struct
import time
from typing import Any, Callable

SERVER_VERSION = "0.1.0"
KIND_JSON = 1
KIND_BLOB = 2
_MAX_FRAME = 1024 * 1024 * 1024
_ID_RE = re.compile(r'"id"\s*:\s*(-?[0-9]+)')
_MAX_SAFE_INT = 9007199254740991


def _reject_constant(c: str) -> Any:
    raise ValueError(f"invalid JSON constant: {c}")


def _frame(kind: int, payload: bytes | bytearray | memoryview) -> bytes:
    mv = memoryview(payload).cast("B")
    return struct.pack(">IB", len(mv) + 1, kind) + mv.tobytes()


class TcpServer:
    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 2000,
        log: Callable[..., None] | None = None,
        verbose: bool = False,
    ) -> None:
        self._host = host
        self._port = int(port)
        self._log = log or (lambda *_args: None)
        self._verbose = verbose
        self.clients: dict[int, asyncio.StreamWriter] = {}
        self._queue: deque[tuple[int, dict[str, Any]]] = deque()
        self._seq = 0
        self._ready = False
        self._on_request: Callable[[int, dict[str, Any]], None] | None = None
        self._on_disconnect: Callable[[int], None] | None = None
        self._t0 = time.monotonic()
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self.listening: asyncio.Future[None] = asyncio.get_running_loop().create_future()

    async def start(self) -> None:
        try:
            self._server = await asyncio.start_server(self._accept, self._host, self._port)
            socks = self._server.sockets or ()
            if socks:
                addr = socks[0].getsockname()
                self._log(f"listening on {addr[0]}:{addr[1]}")
            else:
                self._log(f"listening on {self._host}:{self._port}")
            if not self.listening.done():
                self.listening.set_result(None)
        except Exception as exc:
            if not self.listening.done():
                self.listening.set_exception(exc)
            raise

    def send(self, cid: int, obj: dict[str, Any], blobs: list[Any] | tuple[Any, ...] = ()) -> None:
        writer = self.clients.get(cid)
        if writer is None or writer.is_closing():
            return
        body = {**obj, "blobs": len(blobs)} if blobs else obj
        js = json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
        writer.write(_frame(KIND_JSON, js))
        for blob in blobs:
            writer.write(_frame(KIND_BLOB, blob))

    def _handle(self, cid: int, msg: dict[str, Any]) -> None:
        if not isinstance(msg, dict):
            self.send(cid, {"id": None, "error": {"code": "bad_request", "message": "missing method"}})
            return
        method = msg.get("method")
        if self._verbose:
            self._log(f"#{cid} ->", method)
        if not isinstance(method, str):
            self.send(cid, {"id": msg.get("id"), "error": {"code": "bad_request", "message": "missing method"}})
            return
        if method == "server.status":
            self.send(
                cid,
                {
                    "id": msg.get("id"),
                    "result": {
                        "ready": self._ready,
                        "server_version": SERVER_VERSION,
                        "uptime": time.monotonic() - self._t0,
                        "clients": len(self.clients),
                    },
                },
            )
            return
        if method == "server.ping":
            self.send(cid, {"id": msg.get("id"), "result": "pong"})
            return
        if not self._ready or self._on_request is None:
            self._queue.append((cid, msg))
            return
        self._on_request(cid, msg)

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._seq += 1
        cid = self._seq
        self.clients[cid] = writer
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        peer = writer.get_extra_info("peername")
        if isinstance(peer, tuple) and len(peer) >= 2:
            self._log(f"client #{cid} connected from {peer[0]}:{peer[1]}")
        else:
            self._log(f"client #{cid} connected")
        task = asyncio.create_task(self._read_loop(cid, reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _read_loop(self, cid: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        buf = bytearray()
        open_msg: dict[str, Any] | None = None
        try:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                while len(buf) >= 5:
                    n = struct.unpack_from(">I", buf, 0)[0]
                    if n < 1 or n > _MAX_FRAME:
                        raise ValueError("bad frame length")
                    total = 4 + n
                    if len(buf) < total:
                        break
                    kind = buf[4]
                    payload = bytes(buf[5:total])
                    del buf[:total]

                    if kind == KIND_BLOB:
                        if open_msg is None:
                            continue
                        open_msg["_blobs"].append(payload)
                        if len(open_msg["_blobs"]) >= open_msg["blobs"]:
                            m = open_msg
                            open_msg = None
                            self._handle(cid, m)
                        continue
                    if kind != KIND_JSON:
                        continue
                    text = payload.decode("utf-8", errors="replace")
                    try:
                        msg = json.loads(text, parse_constant=_reject_constant)
                    except ValueError:
                        m = _ID_RE.search(text)
                        id_val: int | None = None
                        if m is not None:
                            parsed = int(m.group(1))
                            if abs(parsed) <= _MAX_SAFE_INT:
                                id_val = parsed
                        self.send(
                            cid,
                            {"id": id_val, "error": {"code": "bad_json", "message": "request is not JSON"}},
                        )
                        continue
                    if isinstance(msg, dict):
                        blobs_n = msg.get("blobs")
                        if isinstance(blobs_n, (int, float)) and not isinstance(blobs_n, bool):
                            b_cnt = int(blobs_n)
                        else:
                            b_cnt = 0
                        if b_cnt > 0:
                            msg["blobs"] = b_cnt
                            msg["_blobs"] = []
                            open_msg = msg
                            continue
                    self._handle(cid, msg)
        except (asyncio.CancelledError, OSError, ValueError):
            pass
        finally:
            self._disconnect(cid, writer)

    def _disconnect(self, cid: int, writer: asyncio.StreamWriter) -> None:
        if cid in self.clients:
            del self.clients[cid]
            try:
                writer.close()
            except Exception:
                pass
            self._log(f"client #{cid} disconnected")
            if self._on_disconnect is not None:
                self._on_disconnect(cid)

    def attach(
        self,
        handler: Callable[[int, dict[str, Any]], None],
        disconnect: Callable[[int], None] | None = None,
    ) -> None:
        self._on_request = handler
        self._on_disconnect = disconnect

    def set_ready(self) -> None:
        self._ready = True
        while self._queue:
            cid, msg = self._queue.popleft()
            if cid in self.clients and self._on_request is not None:
                self._on_request(cid, msg)

    setReady = set_ready

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
        for cid, writer in list(self.clients.items()):
            del self.clients[cid]
            try:
                writer.close()
            except Exception:
                pass
        for t in list(self._tasks):
            t.cancel()
        if self._server is not None:
            try:
                await self._server.wait_closed()
            except Exception:
                pass


async def start_server(
    *,
    port: int = 2000,
    host: str = "127.0.0.1",
    log: Callable[..., None] | None = None,
    verbose: bool = False,
) -> TcpServer:
    srv = TcpServer(port=port, host=host, log=log, verbose=verbose)
    await srv.start()
    return srv


startServer = start_server
