"""The entry point: Client(host, port) -> get_world(); get_renderer_info() / wait_for_renderer() for the renderer."""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from . import __version__
from .transport import SpatialTwinError, Transport
from .world import World


@dataclass(frozen=True)
class RendererInfo:
    """What `Client.get_renderer_info()` says about the renderer attached to the core.

    The core simulates and draws nothing; a separate renderer process (Omniverse, Unreal) attaches to the same address
    this client uses and serves the sensors' pixels. `attached` is False (and `name` "none") until one has connected
    and said hello. `outputs` are the planes it serves (rgb, depth, semantic, ...): a sensor that needs a plane that is not
    listed fails with `needs_renderer`. `gpu` and `max_size` are None when the renderer did not report them."""
    name: str                                   # "omniverse", "unreal", ... or "none"
    attached: bool
    version: Optional[str] = None
    gpu: Optional[str] = None
    outputs: Tuple[str, ...] = ()
    max_size: Optional[Tuple[int, int]] = None  # the largest image_size_x/y it can render
    tier: Optional[str] = None
    pending: Optional[int] = None               # streaming work it still has queued (0 = everything loaded)
    address: str = ""                           # the core's host:port this was read from

    @classmethod
    def _from_core(cls, row: Optional[dict], address: str) -> "RendererInfo":
        if not row:
            return cls("none", False, address=address)
        if row.get("builtin"):   # the Electron server (Valdrada.exe) draws for itself: no renderer process to wait for
            return cls("builtin", True, gpu=row.get("gpu"), address=address)
        size = row.get("max_size")
        return cls(str(row.get("renderer") or "unknown").lower(), True, row.get("version"), row.get("gpu"),
                   tuple(row.get("outputs") or ()), tuple(size) if size else None, row.get("tier"), row.get("pending"), address)

    def __str__(self) -> str:
        if not self.attached:
            return f"no renderer attached to {self.address}"
        if self.name == "builtin":
            return f"built-in renderer of the server at {self.address}" + (f" on {self.gpu}" if self.gpu else "")
        size = f", up to {self.max_size[0]}x{self.max_size[1]}" if self.max_size else ""
        gpu = f" on {self.gpu}" if self.gpu else ""
        return f"{self.name} {self.version or ''}{gpu} at {self.address}: serves {', '.join(self.outputs)}{size}".replace("  ", " ")


def _renderer_rows(info: dict) -> list:
    """The attached renderers in a server.info answer. The headless core lists them under `renderer` (null when none); the
    Electron server (Valdrada.exe) has no such key because it draws for itself."""
    if "renderer" not in info:
        return [{"builtin": True, "gpu": info.get("gpu")}]
    return info.get("renderer") or []


def _pick(rows: list, want: Optional[str]) -> Optional[dict]:
    """The first attached renderer, or the first one named `want` (lower case)."""
    return next((r for r in rows if want is None or str(r.get("renderer") or "builtin").lower() == want), None)


class Client:
    """A connection to a running Valdrada server (the core, default port 2000).

    The world loads for a minute or two after the server starts; get_world() waits for it (up to the timeout). Sensors
    (cameras, ...) also need a renderer attached to the same address: `wait_for_renderer()` blocks until one is, and
    `get_renderer_info()` tells what it serves.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 2000, timeout: float = 120.0, worker_threads: int = 0):
        self.host, self.port = host, port
        started = time.time()
        deadline = started + timeout
        told = False
        while True:  # the server may still be starting
            try:
                self._transport = Transport(host, port, timeout)
                break
            except OSError as e:
                if time.time() > deadline:
                    raise ConnectionError(
                        f"no Valdrada server on {host}:{port} after {timeout:.0f} s ({e}). Start the core (and the renderer) first: "
                        f"from the Valdrada checkout, `tools/usd/omniverse/run_omniverse.py --port {port}` starts both and prints "
                        f"the address to use; `tools/usd/omniverse/run_omniverse.py --status` shows what is running.") from e
                if not told and time.time() - started > 5.0:
                    told = True
                    print(f"spatialtwin: still waiting for a server on {host}:{port} ({e}); retrying for {timeout:.0f} s. "
                          f"Is `tools/usd/omniverse/run_omniverse.py` (or the core) running on that port?", file=sys.stderr, flush=True)
                time.sleep(1.0)
        self._world: Optional[World] = None

    def set_timeout(self, seconds: float) -> None:
        """How long a call waits for an answer (world.tick with many sensors can take a second or two)."""
        self._transport.timeout = float(seconds)

    def get_client_version(self) -> str:
        return __version__

    def get_server_version(self) -> str:
        return self._transport.call("server.status")["server_version"]

    def get_server_info(self) -> dict:
        """api_version, resolution, gpu, frame, timestamp, settings and the map's geo origin. `renderer` lists the
        attached renderers (null when none); `get_renderer_info()` reads the first one as a typed object."""
        return self._transport.call("server.info")

    def get_renderer_info(self, name: Optional[str] = None, timeout: Optional[float] = None) -> RendererInfo:
        """The renderer attached to the core: name ("omniverse", "unreal", or "none"), version, gpu, the outputs it serves
        and its maximum image size. With `name`, the attached renderer of that name (else "none"), so a script can ask
        for the one it started. Never waits for a renderer; `wait_for_renderer()` does."""
        rows = _renderer_rows(self._transport.call("server.info", timeout=timeout))
        want = name.lower() if name else None
        row = _pick(rows, want)
        return RendererInfo._from_core(row, f"{self.host}:{self.port}")

    def wait_for_renderer(self, timeout: float = 900.0, name: Optional[str] = None,
                          progress: Optional[Callable[[str], None]] = None) -> RendererInfo:
        """Block until a renderer (of that `name`, if given) is attached to the core, and return its RendererInfo.

        Omniverse's cold start takes 10-13 minutes (it opens the whole city stage first and attaches last), so the
        default timeout is 15 minutes; a warm start is shorter. `progress`, if given, is
        called with a status line every 15 s while waiting (`progress=print`). On timeout raises
        `SpatialTwinError('needs_renderer', ...)` that says what to start and how. Works the same for every renderer."""
        started = time.time()
        deadline = started + timeout
        next_note = started + 15.0
        attached = ""
        while True:
            try:
                # the first call also waits for the world to finish loading (the core queues requests until then)
                rows = _renderer_rows(self._transport.call("server.info", timeout=max(1.0, deadline - time.time())))
            except TimeoutError:
                rows = []
                attached = "the core was still loading its world"
            else:
                want = name.lower() if name else None
                row = _pick(rows, want)
                if row:
                    return RendererInfo._from_core(row, f"{self.host}:{self.port}")
                attached = ", ".join(str(r.get("renderer") or "builtin") for r in rows)
            now = time.time()
            if now >= deadline:
                break
            if progress is not None and now >= next_note:
                next_note = now + 15.0
                progress(f"waiting for {name or 'a renderer'} to attach to {self.host}:{self.port} "
                         f"({now - started:.0f} s of {timeout:.0f} s{f'; attached: {attached}' if attached else ''})")
            time.sleep(min(0.5, max(0.0, deadline - now)))
        wanted = f" (wanted '{name}')" if name else ""
        if attached and name and rows:
            raise SpatialTwinError("needs_renderer", f"renderer '{name}' did not attach to {self.host}:{self.port} within {timeout:.0f} s; "
                                f"attached: {attached}. See client.get_renderer_info().")
        raise SpatialTwinError("needs_renderer", f"no renderer{wanted} attached to {self.host}:{self.port} within {timeout:.0f} s"
                            f"{f' ({attached})' if attached else ''}.")

    def wait_until_ready(self, timeout: float = 300.0) -> dict:
        """Block until the simulator page has booted (the first run compiles shaders: ~1-2 minutes)."""
        deadline = time.time() + timeout
        while True:
            st = self._transport.call("server.status")
            if st.get("ready"):
                return self._transport.call("server.info", timeout=max(30.0, deadline - time.time()))
            if time.time() > deadline:
                raise TimeoutError(f"the server did not finish loading within {timeout:.0f} s")
            time.sleep(1.0)

    def get_world(self) -> World:
        if self._world is None:
            self.wait_until_ready(max(self._transport.timeout, 300.0))
            self._world = World(self)
        return self._world

    def close(self) -> None:
        self._transport.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
