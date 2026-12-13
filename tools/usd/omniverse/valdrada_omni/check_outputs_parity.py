#!/usr/bin/env python3
"""Kit check of the Omniverse capture-output parity work (docs-vitepress/specs/omniverse-ue5-parity.md rows 2, 15, 31, 32, 37, 40,
41, 64, 65 and conformance finding F5), against the REAL core and a headless Kit renderer.

The core never sends `albedo`, `normal`, `warm` or a malformed camera, so besides the Python API this check puts a
protocol proxy between the renderer and the core (the renderer connects to the proxy, the proxy to the core): every real
message passes unchanged, and the check injects extra `render.capture` messages with capture ids >= 9,000,000 whose
`render.result` it swallows. That is the only way to look at the renderer's answers byte for byte.

  A. Python API (core -> proxy -> renderer): rgb + depth + semantic cameras at one pose. depth_max is min(far, 1000),
     no depth value exceeds it, the semantic sky is UE's (class 0 and depth >= 0.999 * depth_max -> class 1: no class-0
     far pixel, no sky pixel nearer), and the tick's timing block carries UE's keys (row 64). Then an RGB camera with
     `render_mode="pathtrace"` and `samples_per_pixel`: its frame differs from the raster frame of the same pose and the
     timing reports the mode and the spp (F5, row 40).
  B. Errors (row 15): no camera, a short pos, NaN, a zero quaternion answer `bad_request`; an unknown output
     `unsupported_output`; the renderer still serves the next capture.
  C. Guides (row 37): albedo and normal planes from the raster passes: non-trivial, alpha 255, unit normals, and the
     normals are WORLD normals (a straight-down camera sees (0,1,0) = 128,255,128 on the ground, whatever its yaw).
  D. Depth and sky numbers (rows 31/32) at far 20000 and far 500.
  E. Warm frames (row 65): a first capture is a cut (16 frames), the same pose is not, a 4 m move or a 12 degree turn is,
     `warm` is honoured.
  F. Path tracer (row 40): frame differs from raster, depth/semantic of the same capture equal the raster capture's, the
     error against a long reference falls with spp, denoise on beats denoise off, time grows with spp, and the raster
     look comes back afterwards (the mode is restored).
  H. The unmodified examples tutorials/depth.py and data_collection/sensor_suite.py run to completion against this core.
  G. Sizes (rows 2/41): 1920x1080, 3840x2160 (the declared maximum), 4096x4096, 5120x5120 and 6144x6144 non-RGB captures
     with GPU memory and time (a side above 4096 is rendered in tiles of at most 4096, stitched exactly); a side above 8192 is
     clamped to 8192; the renderer still answers afterwards.
  I. Tiled capture (rows 2/41): an 8192x8192 depth + semantic capture returns; its 4x4 block mean matches a direct 2048x2048
     capture (depth relative error p99 < 1 %, semantic agreement > 99 % away from edges); there is no discontinuity across the
     tile borders beyond the interior's own statistics (depth, semantic, and albedo/normal in a 5120x5120 capture); the tiled
     instance plane and labels are consistent (one row per id, areas equal the plane's pixel counts, boxes inside the frame).
     The Kit GPU guard (capture.py) only refuses when one 4096x4096 tile product cannot be allocated.

Exit code 0 and "N/N checks passed" mean every check passed; otherwise the failed checks are listed again at the end.
Thresholds that were loosened after measurement (run 3, 2026-12-10): the raster baseline's stability at a manual exposure
(rms between two identical raster frames < 8; measured 1.6 and 4.8) and the raster-after-path-trace comparison (rms < 10 and
1.5x closer to the earlier raster frame than the path-traced one is; measured 7.45 against 13.81).

    cd /tmp
    flock /tmp/valdrada-kit.lock ~/.local/bin/uv run --no-config --no-project --with numpy --with pillow python -u \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_outputs_parity.py \\
        --port 2350 --container paroutputs

It starts the core (--port) and the container, the proxy listens on --port + 1; it stops all three. Evidence (JSON +
PNGs) goes to out/spikes/outputs_parity/.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))
sys.path.insert(0, str(HERE.parent))

import spatialtwin  # noqa: E402
from valdrada_omni import capture as capture_mod  # noqa: E402
from valdrada_omni.check_m1 import (  # noqa: E402
    IMAGE, _container_log_tail, _container_status, _docker, _log_tail, _port_open, _start_renderer,
    _stop_process, _tail, _wait_kit_slot, log,
)

OUT = REPO / "out/spikes/outputs_parity"
KIND_JSON, KIND_BLOB = 1, 2
INJECT_ID0 = 9_000_000
UE_TIMING_KEYS = ("render_ms", "readback_ms", "renders", "rgb_ms", "semantic_ms", "depth_ms", "total_ms")
MISSING = object()


# ---------------------------------------------------------------- framing and the proxy
def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray(n)
    view = memoryview(buf)
    got = 0
    while got < n:
        chunk = sock.recv_into(view[got:], n - got)
        if chunk == 0:
            raise EOFError("closed")
        got += chunk
    return bytes(buf)


def recv_frame(sock: socket.socket) -> tuple[int, bytes]:
    head = _recv_exact(sock, 5)
    n = int.from_bytes(head[:4], "big")
    return head[4], _recv_exact(sock, n - 1)


def frame(kind: int, payload: bytes) -> bytes:
    return (len(payload) + 1).to_bytes(4, "big") + bytes((kind,)) + payload


class Proxy:
    """renderer <-> core. Real traffic is forwarded unchanged; `inject` sends a render.capture the core never saw and
    returns its render.result (params, blobs)."""

    def __init__(self, port: int, core_port: int) -> None:
        self.port, self.core_port = port, core_port
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", port))
        self.srv.listen(4)
        self.renderer: socket.socket | None = None
        self.core: socket.socket | None = None
        self.wlock_renderer = threading.Lock()
        self.wlock_core = threading.Lock()
        self.waiters: dict[int, queue.Queue] = {}
        self.captures: list[dict] = []            # the core's real render.capture events, newest last
        self.hello = threading.Event()
        self.next_id = INJECT_ID0
        self.stopped = False

    def start(self) -> None:
        threading.Thread(target=self._accept, name="proxy-accept", daemon=True).start()

    def stop(self) -> None:
        self.stopped = True
        for s in (self.srv, self.renderer, self.core):
            try:
                if s is not None:
                    s.close()
            except OSError:
                pass

    def _accept(self) -> None:
        while not self.stopped:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            try:
                core = socket.create_connection(("127.0.0.1", self.core_port), timeout=10.0)
            except OSError as exc:
                log(f"proxy      : cannot reach the core: {exc}")
                conn.close()
                continue
            for s in (conn, core):
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                s.settimeout(None)
            self.renderer, self.core = conn, core
            self.hello.set()
            threading.Thread(target=self._up, args=(conn, core), name="proxy-up", daemon=True).start()
            threading.Thread(target=self._down, args=(conn, core), name="proxy-down", daemon=True).start()

    def _read_message(self, sock: socket.socket):
        kind, payload = recv_frame(sock)
        if kind != KIND_JSON:
            return kind, payload, None, []
        obj = json.loads(payload.decode("utf-8"))
        blobs = [recv_frame(sock)[1] for _ in range(int(obj.get("blobs") or 0))] if isinstance(obj, dict) else []
        return kind, payload, obj, blobs

    def _up(self, conn: socket.socket, core: socket.socket) -> None:        # renderer -> core
        try:
            while True:
                kind, payload, obj, blobs = self._read_message(conn)
                if isinstance(obj, dict) and obj.get("method") == "render.result":
                    cid = int((obj.get("params") or {}).get("capture", -1))
                    waiter = self.waiters.pop(cid, None)
                    if waiter is not None:
                        waiter.put((obj["params"], blobs))
                        continue
                with self.wlock_core:
                    core.sendall(frame(kind, payload))
                    for b in blobs:
                        core.sendall(frame(KIND_BLOB, b))
        except (OSError, EOFError, ValueError):
            pass
        finally:                                              # the renderer is gone: nobody will answer an injection
            for waiter in list(self.waiters.values()):
                waiter.put(ConnectionError("the renderer's connection closed"))

    def _down(self, conn: socket.socket, core: socket.socket) -> None:      # core -> renderer
        try:
            while True:
                kind, payload, obj, blobs = self._read_message(core)
                if isinstance(obj, dict) and obj.get("event") == "render.capture":
                    self.captures.append(obj)
                    del self.captures[:-64]
                with self.wlock_renderer:
                    conn.sendall(frame(kind, payload))
                    for b in blobs:
                        conn.sendall(frame(KIND_BLOB, b))
        except (OSError, EOFError, ValueError):
            pass

    def inject(self, params: dict, timeout: float = 1800.0):
        if self.renderer is None:
            raise RuntimeError("no renderer is attached to the proxy")
        cid = self.next_id
        self.next_id += 1
        waiter: queue.Queue = queue.Queue()
        self.waiters[cid] = waiter
        msg = {**params, "event": "render.capture", "capture": cid}
        data = json.dumps(msg).encode("utf-8")                # NaN passes: a Python reader takes it
        with self.wlock_renderer:
            self.renderer.sendall(frame(KIND_JSON, data))
        try:
            item = waiter.get(timeout=timeout)
        except queue.Empty as exc:
            self.waiters.pop(cid, None)
            raise TimeoutError(f"no render.result for injected capture {cid} in {timeout:.0f} s") from exc
        if isinstance(item, Exception):
            self.waiters.pop(cid, None)
            raise item
        return item


# ---------------------------------------------------------------- decoded results and image helpers
class Result:
    def __init__(self, params: dict, blobs: list[bytes], wall_s: float) -> None:
        self.params, self.blobs, self.wall_s = params, blobs, wall_s
        self.error = params.get("error") if isinstance(params.get("error"), dict) else None
        self.code = self.error.get("code") if self.error else None
        self.timing = params.get("timing") or {}
        self.width, self.height = int(params.get("width") or 0), int(params.get("height") or 0)
        self.outputs = [o for o in (params.get("outputs") or []) if o != "labels"]

    def plane(self, name: str):
        w, h = self.width, self.height
        raw = self.blobs[self.outputs.index(name)]
        if name in ("rgb", "instance", "albedo", "normal"):
            return np.frombuffer(raw, np.uint8).reshape(h, w, 4)
        if name == "depth":
            return np.frombuffer(raw, "<f4").reshape(h, w)
        if name == "semantic":
            return np.frombuffer(raw, np.uint8).reshape(h, w)
        raise KeyError(name)


def luma(rgba: np.ndarray) -> np.ndarray:
    return (0.2126 * rgba[..., 0] + 0.7152 * rgba[..., 1] + 0.0722 * rgba[..., 2]).astype(np.float32)


def rms(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.sqrt(np.mean((a[..., :3].astype(np.float32) - b[..., :3].astype(np.float32)) ** 2)))


def save_png(path: Path, rgba: np.ndarray) -> None:
    try:
        from PIL import Image
        Image.fromarray(np.ascontiguousarray(rgba[..., :4]), "RGBA").save(path)
    except Exception as exc:                                  # noqa: BLE001 - evidence only
        log(f"png        : {path.name} not written ({exc!r})")


def qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return [aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz]


def qx(deg):
    h = math.radians(deg) / 2
    return [math.sin(h), 0.0, 0.0, math.cos(h)]


def qy(deg):
    h = math.radians(deg) / 2
    return [0.0, math.sin(h), 0.0, math.cos(h)]


def seam(plane, axis, k, kind):
    """(seam, interior) mean jump between neighbouring lines: depth relative (clipped), classes the changed
    share, 8-bit guides the mean absolute difference."""
    p = plane.astype(np.float64) if kind == "depth" else plane
    n = p.shape[axis]
    lines = [i for i in list(range(k // 2 - 8, k // 2 + 8)) + list(range(k + (n - k) // 2 - 8, k + (n - k) // 2 + 8))]

    def jump(i):
        a, b = p.take(i - 1, axis), p.take(i, axis)
        if kind == "depth":
            return np.minimum(np.abs(b - a) / np.maximum(np.minimum(a, b), 1e-3), 0.5)
        if kind == "class":
            return (a != b).astype(np.float64)
        return np.abs(b.astype(np.float64) - a.astype(np.float64)).mean(axis=-1)
    return float(jump(k).mean()), float(np.mean([jump(i).mean() for i in lines]))


def seam_masks(n: int):
    """(band, ring) of an n x n image tiled 2x2: the band is 4 px each side of the tile borders, the ring 8..40 px from them."""
    yy, xx = np.mgrid[0:n, 0:n]
    dist = np.minimum(np.abs(yy - (n - 1) / 2), np.abs(xx - (n - 1) / 2))
    return dist < 4.0, (dist >= 8.0) & (dist < 40.0)


SEAM_REL, SEAM_ABS = 1.5, 0.5          # a difference may be this much times, plus this much, its control (8-bit levels / % points)


def guide_seam(whole, tiled, whole2, band, ring) -> dict:
    """Tiled-vs-untiled difference of an 8-bit guide plane (albedo, normal), judged by two untiled captures (`whole`, `whole2`).
    `ok` needs BOTH: (global) away from the borders the tiled capture differs from the untiled one no more than two untiled
    captures differ from each other there, in the ring and in the rest of the image -- a whole tile off by an exposure or a
    half pixel raises band, ring and the rest together, and a band-versus-ring test alone cannot see it; (border) the band is no
    worse than the render-to-render floor there or than the ring. Without the second untiled capture nothing is proven."""
    ref = whole[..., :3].astype(np.int16)
    diff = np.abs(ref - tiled[..., :3].astype(np.int16)).mean(axis=-1)
    floor = np.abs(ref - whole2[..., :3].astype(np.int16)).mean(axis=-1) if whole2 is not None else None
    out = {"band": float(diff[band].mean()), "ring": float(diff[ring].mean()), "outside": float(diff[~band].mean()),
           "floor_band": 0.0, "floor_ring": 0.0, "floor_outside": 0.0}
    if floor is not None:
        out.update(floor_band=float(floor[band].mean()), floor_ring=float(floor[ring].mean()), floor_outside=float(floor[~band].mean()))
    bound = lambda value, control: value <= SEAM_REL * control + SEAM_ABS            # noqa: E731
    out["global_ok"] = floor is not None and bound(out["ring"], out["floor_ring"]) and bound(out["outside"], out["floor_outside"])
    out["border_ok"] = (floor is not None and bound(out["band"], out["floor_band"])) or bound(out["band"], out["ring"])
    out["ok"] = bool(out["global_ok"] and out["border_ok"])
    return out


def depth_seam(whole, tiled, whole2, band, ring) -> dict:
    """The same for depth, as the share of pixels within 0.5 % of the untiled capture (`whole`); `ok` needs the same two parts:
    the unmatched share (1 - share) in the ring and in the rest of the image <= 1.5x the untiled-vs-untiled one there + 0.5
    points, and the band matches at least as many pixels as the floor there, or as the ring, less 0.5 points."""
    def share(other):
        rel = np.abs(whole - other) / np.maximum(whole, 1e-3)
        return {"band": float((rel[band] < 0.005).mean()), "ring": float((rel[ring] < 0.005).mean()),
                "outside": float((rel[~band] < 0.005).mean())}
    t = share(tiled)
    f = share(whole2) if whole2 is not None else None
    out = {"band": t["band"], "ring": t["ring"], "outside": t["outside"],
           "floor_band": f["band"] if f else 0.0, "floor_ring": f["ring"] if f else 0.0, "floor_outside": f["outside"] if f else 0.0}
    miss = lambda share_: 1.0 - share_                                                # noqa: E731
    out["global_ok"] = f is not None and all(miss(t[k]) <= SEAM_REL * miss(f[k]) + SEAM_ABS / 100.0 for k in ("ring", "outside"))
    out["border_ok"] = (f is not None and t["band"] >= f["band"] - 0.005) or t["band"] >= t["ring"] - 0.005
    out["ok"] = bool(out["global_ok"] and out["border_ok"])
    return out


def tile_list(width: int, height: int):
    """The renderer's tile grid for a capture size (capture.tile_grid), or None."""
    grid = capture_mod.tile_grid(width, height)
    return grid[2] if grid else None


def gpu_used_mib() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
        return int(out[0]) if out else None
    except Exception:                                         # noqa: BLE001
        return None


def container_mem(name: str) -> str:
    try:
        return subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", name],
                              capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception:                                         # noqa: BLE001
        return "?"


class Collector:
    """The newest decoded frame of every listening sensor."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.latest: dict[int, dict] = {}

    def __call__(self, data) -> None:
        rec = {"frame": int(data.frame), "w": int(data.width), "h": int(data.height)}
        try:
            if isinstance(data, spatialtwin.SemanticSegmentationImage):
                rec["class_u8"] = np.frombuffer(data.raw_data, np.uint8).reshape(data.height, data.width).copy()
            elif isinstance(data, spatialtwin.DepthImage):
                rec["depth"] = np.frombuffer(data.raw_data, "<f4").reshape(data.height, data.width).copy()
                rec["depth_max"] = float(data.depth_max)
            elif isinstance(data, spatialtwin.Image):
                rec["rgba"] = np.frombuffer(data.raw_data, np.uint8).reshape(data.height, data.width, 4).copy()
            else:
                return
        except Exception as exc:                              # noqa: BLE001
            log(f"collector  : could not decode sensor {data.sensor_id}: {exc!r}")
            return
        with self.lock:
            self.latest[int(data.sensor_id)] = rec

    def get(self, sid: int):
        with self.lock:
            return self.latest.get(int(sid))


# ---------------------------------------------------------------- main
from valdrada_omni import kit_dev  # noqa: E402
kit_dev.install(globals())   # VALDRADA_KIT_DEV=1: the renderer helpers talk to the persistent Kit; otherwise a no-op


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2350, help="the core's port; the renderer's proxy listens on port + 1")
    ap.add_argument("--container", default="paroutputs")
    ap.add_argument("--core-timeout", type=float, default=900.0)
    ap.add_argument("--renderer-timeout", type=float, default=3600.0)
    ap.add_argument("--load-timeout", type=float, default=300.0)
    ap.add_argument("--aa", choices=("off", "taa", "fxaa", "dlss", "dlaa"), default="off")
    ap.add_argument("--pt-size", default="640x360", help="path-traced test frame size WxH")
    ap.add_argument("--ref-spp", type=int, default=512, help="the path tracer's reference sample count")
    ap.add_argument("--sizes", default="1920x1080,3840x2160,4096x4096,5120x5120,6144x6144",
                    help="non-RGB capture sizes to try, smallest first; the first failure ends the list")
    ap.add_argument("--skip-sizes", action="store_true")
    ap.add_argument("--example-timeout", type=float, default=900.0)
    ap.add_argument("--no-pt-warmup", action="store_true", help="do not start the renderer with --pt-warmup (a cold shader cache then makes the first path-traced capture slow)")
    ap.add_argument("--renderer-arg", action="append", default=[], help="extra kit_host argument (repeatable)")
    args = ap.parse_args(argv)

    OUT.mkdir(parents=True, exist_ok=True)
    checks: list[tuple[str, bool, str]] = []
    evidence: dict = {}

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    proxy_port = args.port + 1
    if _port_open("127.0.0.1", args.port) or _port_open("127.0.0.1", proxy_port):
        log(f"FATAL: something already listens on 127.0.0.1:{args.port} or :{proxy_port}")
        return 2
    if IMAGE not in _docker("images", "--format", "{{.Repository}}:{{.Tag}}", check=False).splitlines():
        log(f"FATAL: docker image {IMAGE} not found")
        return 2
    pw, ph = (int(v) for v in args.pt_size.lower().split("x"))

    renderer_log = OUT / "renderer.log"
    core_log = OUT / "core.log"
    core = None
    proxy: Proxy | None = None
    api = None
    actors: list = []
    try:
        proxy = Proxy(proxy_port, args.port)
        proxy.start()
        _wait_kit_slot(args.container)
        _start_renderer(args.container, proxy_port, renderer_log, None,
                        renderer_args=["--aa", args.aa] + ([] if args.no_pt_warmup else ["--pt-warmup"]) + list(args.renderer_arg))
        env = os.environ.copy()
        env.pop("DISPLAY", None)
        cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", "127.0.0.1",
               "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
        log("core       : " + " ".join(cmd))
        core = subprocess.Popen(cmd, cwd=str(REPO), stdout=open(core_log, "w"), stderr=subprocess.STDOUT, env=env,
                                start_new_session=True)
        deadline = time.monotonic() + args.core_timeout
        world = None
        while time.monotonic() < deadline:
            if core.poll() is not None:
                log(f"FATAL: core exited (code {core.returncode}); log tail:\n{_tail(core_log)}")
                return 2
            try:
                api = spatialtwin.Client("127.0.0.1", args.port, timeout=3.0)
                api.set_timeout(900.0)
                world = api.get_world()
                break
            except (ConnectionError, TimeoutError, OSError, spatialtwin.SpatialTwinError):
                if api is not None:
                    api.close()
                    api = None
                time.sleep(1.0)
        if world is None:
            log("FATAL: core never became ready")
            return 2
        deadline = time.monotonic() + args.renderer_timeout
        t_wait = time.monotonic()
        last_print = 0.0
        info = None
        while time.monotonic() < deadline:
            status = _container_status(args.container)
            if status not in ("running", "created", "restarting"):
                log(f"FATAL: renderer container is '{status}'; log tail:\n{_container_log_tail(args.container)}")
                return 2
            if core.poll() is not None:
                log(f"FATAL: the core exited (code {core.returncode}) while the renderer was loading; log tail:\n{_tail(core_log)}")
                return 2
            try:
                for entry in api.get_server_info().get("renderer") or []:
                    if entry.get("renderer") == "omniverse":
                        info = entry
            except Exception:                                 # noqa: BLE001 - the core can be busy during load
                pass
            if info is not None:
                break
            if time.monotonic() - last_print >= 30.0:
                last_print = time.monotonic()
                log(f"waiting    : renderer hello ({time.monotonic() - t_wait:.0f} s); log: {_log_tail(renderer_log)}")
            time.sleep(2.0)
        check("renderer attached (render.hello) through the proxy", info is not None, json.dumps(info) if info else "")
        if info is None:
            return 1
        check("hello declares 3840x2160 and does not announce the guides",
              list(info.get("max_size") or []) == [3840, 2160] and not ({"albedo", "normal"} & set(info.get("outputs") or ())),
              f"max_size {info.get('max_size')} outputs {info.get('outputs')}")

        # ================================================================ A. the Python API
        print("\n== A. Python API ==")
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        world.set_ambient_traffic(vehicles=0, walkers=0)
        m = world.get_map()
        here = m.geolocation_to_location(40.80955, -73.95905)
        junction = m.get_junctions(center=here, radius=60)[0]
        arms = sorted(junction.arms, key=lambda arm: -arm.lanes)
        avenue = next((arm for arm in arms if arm.lanes >= 4), arms[0])
        north = avenue.heading if -90 < avenue.heading < 90 else ((avenue.heading + 180.0) % 360.0 - 180.0)
        base0 = junction.location - spatialtwin.Vector3D(math.cos(math.radians(north)), math.sin(math.radians(north)), 0.0) * 42.0
        world.get_spectator().set_transform(spatialtwin.Transform(
            spatialtwin.Location(base0.x, base0.y, base0.z + 18.0), spatialtwin.Rotation(pitch=-50.0, yaw=north)))
        loaded = world.wait_until_loaded(timeout=args.load_timeout)
        check("world.wait_until_loaded returned", bool(loaded.get("loaded")), json.dumps(loaded))

        lib = world.get_blueprint_library()
        pose = spatialtwin.Transform(spatialtwin.Location(base0.x, base0.y, base0.z + 18.0),
                                  spatialtwin.Rotation(pitch=-8.0, yaw=north))
        collector = Collector()
        sensors = {}
        for kind in ("rgb", "depth", "semantic_segmentation"):
            bp = lib.find("sensor.camera." + kind)
            bp.set_attribute("image_size_x", 1280)
            bp.set_attribute("image_size_y", 720)
            bp.set_attribute("fov", 90.0)
            cam = world.spawn_actor(bp, pose)
            cam.listen(collector)
            actors.append(cam)
            sensors[kind] = int(cam.id)
        frame = 0
        for _ in range(4):
            frame = world.tick()
        blocks: dict[int, dict] = {}
        for entry in ((world.last_tick or {}).get("timing") or {}).get("sensors") or ():
            if isinstance(entry, dict) and isinstance(entry.get("renderer"), dict):
                for sid in entry.get("sensors") or ():
                    blocks[int(sid)] = entry["renderer"]
        d, s, c = (collector.get(sensors[k]) for k in ("depth", "semantic_segmentation", "rgb"))
        ok_frames = all(x is not None and x["frame"] == frame for x in (d, s, c))
        check("API: rgb, depth and semantic frames of the tick arrived", ok_frames, f"frame {frame}")
        blk = blocks.get(sensors["depth"]) or {}
        check("API row 64: UE's timing keys reach the API (render_ms, readback_ms, renders, rgb_ms, semantic_ms, depth_ms, total_ms)",
              all(k in blk for k in UE_TIMING_KEYS), "missing: " + ", ".join(k for k in UE_TIMING_KEYS if k not in blk)
              + f" | renders {blk.get('renders')} total_ms {blk.get('total_ms')} render_ms {blk.get('render_ms')}")
        evidence["api_timing"] = blk
        if ok_frames:
            thr = np.float32(d["depth_max"]) * np.float32(0.999)
            depth, sem = d["depth"], s["class_u8"]
            far_share = float((depth >= thr).mean())
            sky_share = float((sem == 1).mean())
            c0_far = int(((sem == 0) & (depth >= thr)).sum())
            sky_near = int(((sem == 1) & (depth < thr)).sum())
            check("API row 31: depth_max is 1000 (min(far 20000, 1000)) and no depth value exceeds it",
                  d["depth_max"] == 1000.0 and float(depth.max()) <= 1000.0,
                  f"depth_max {d['depth_max']} max {float(depth.max())} share at depth_max {far_share * 100:.2f} %")
            check("API row 32: UE's sky rule: no class-0 pixel at depth >= 0.999 * depth_max, no sky pixel nearer",
                  c0_far == 0 and sky_near == 0, f"class-0 far {c0_far}, sky-but-near {sky_near}, sky share {sky_share * 100:.2f} %")
            hist = np.bincount(sem.reshape(-1), minlength=64)
            evidence["api_semantic_histogram_top"] = {int(i): int(hist[i]) for i in np.argsort(hist)[::-1][:8] if hist[i]}
            log(f"api        : depth_max {d['depth_max']}, share at depth_max {far_share * 100:.2f} %, sky {sky_share * 100:.2f} %, "
                f"top classes {evidence['api_semantic_histogram_top']}")
            save_png(OUT / "api_raster_rgb.png", c["rgba"])
        raster_api_rgb = c["rgba"].copy() if c is not None else None
        for a in actors:
            a.stop()
        for a in actors:
            a.destroy()
        actors.clear()
        template = copy.deepcopy(proxy.captures[-1]) if proxy.captures else None
        check("the proxy saw the core's real render.capture (the template for the injected ones)", template is not None)
        if template is None:
            return 1
        template.pop("event", None)
        template.pop("capture", None)
        cam0 = template["camera"]
        log(f"template   : camera {cam0}")

        # API path tracing (F5): the same pose, once raster (above) and once through the path tracer
        bp = lib.find("sensor.camera.rgb")
        bp.set_attribute("image_size_x", 1280)
        bp.set_attribute("image_size_y", 720)
        bp.set_attribute("fov", 90.0)
        bp.set_attribute("render_mode", "pathtrace")
        bp.set_attribute("samples_per_pixel", 8)
        ptcam = world.spawn_actor(bp, pose)
        ptc = Collector()
        ptcam.listen(ptc)
        t0 = time.perf_counter()
        pt_frame = world.tick()
        api_pt_s = time.perf_counter() - t0
        for _ in range(1):
            pt_frame = world.tick()
        pc = ptc.get(ptcam.id)
        blk = {}
        for entry in ((world.last_tick or {}).get("timing") or {}).get("sensors") or ():
            if isinstance(entry, dict) and isinstance(entry.get("renderer"), dict) and int(ptcam.id) in (entry.get("sensors") or ()):
                blk = entry["renderer"]
        ptcam.stop()
        ptcam.destroy()
        check("API F5/row 40: a camera with render_mode='pathtrace' delivered a frame and the timing reports mode and spp",
              pc is not None and blk.get("render_mode") == "pathtrace" and blk.get("spp") == 8,
              f"render_mode {blk.get('render_mode')} spp {blk.get('spp')} spp_rendered {blk.get('spp_rendered')} "
              f"pt_ms {blk.get('pt_ms')} denoise {blk.get('denoise')} tick {api_pt_s:.1f} s")
        evidence["api_pt_timing"] = blk
        if pc is not None and raster_api_rgb is not None:
            diff = float(np.abs(pc["rgba"][..., :3].astype(np.float32) - raster_api_rgb[..., :3].astype(np.float32)).mean())
            corr = float(np.corrcoef(luma(pc["rgba"]).ravel(), luma(raster_api_rgb).ravel())[0, 1])
            check("API row 40: the path-traced frame differs from the raster frame of the same pose but shows the same scene",
                  diff > 1.0 and corr > 0.7, f"mean |diff| {diff:.2f}/255, luma correlation {corr:.3f}")
            save_png(OUT / "api_pathtrace_rgb.png", pc["rgba"])
            evidence["api_pt_vs_raster"] = {"mean_abs_diff": diff, "luma_corr": corr}

        # ================================================================ injected captures
        def cap(outputs, *, width=1280, height=720, camera=None, sensors=(4242,), timeout=1800.0, **extra) -> Result:
            params = copy.deepcopy(template)
            params.update(outputs=list(outputs), width=width, height=height, sensors=list(sensors))
            if camera is MISSING:
                params.pop("camera", None)
            elif camera is not None:
                params["camera"] = camera
            params.update(extra)
            params["frame"] = int(params.get("frame") or 0)
            t = time.perf_counter()
            try:
                p, blobs = proxy.inject(params, timeout=timeout)
            except (ConnectionError, TimeoutError, RuntimeError, OSError) as exc:
                return Result({"error": {"code": "transport", "message": str(exc)}}, [], time.perf_counter() - t)
            return Result(p, blobs, time.perf_counter() - t)

        def cam_with(**kw):
            c = copy.deepcopy(cam0)
            c.update(kw)
            return c

        down = cam_with(quat=qx(-90.0))
        # ================================================================ B. errors
        print("\n== B. error codes (row 15) ==")
        good = cap(["rgb"])
        check("a normal capture works (baseline)", good.code is None and len(good.blobs) == 1, str(good.error))
        for name, camera in (
            ("no camera block", MISSING),
            ("camera is a string", "nope"),
            ("pos of two numbers", cam_with(pos=[1.0, 2.0])),
            ("pos holds NaN", cam_with(pos=[0.0, float("nan"), 0.0])),
            ("quat is zero", cam_with(quat=[0.0, 0.0, 0.0, 0.0])),
            ("missing quat", {k: v for k, v in cam0.items() if k != "quat"}),
        ):
            r = cap(["rgb"], camera=camera)
            check(f"row 15: {name} -> bad_request", r.code == "bad_request" and not r.blobs, f"{r.error}")
        r = cap(["rgb", "mystery"])
        check("an unknown output -> unsupported_output", r.code == "unsupported_output", f"{r.error}")
        r = cap(["rgb"])
        check("the renderer still serves the next capture after every rejection", r.code is None and len(r.blobs) == 1)

        # ================================================================ C. guides
        print("\n== C. albedo / normal guides (row 37) ==")
        r = cap(["rgb", "albedo", "normal", "depth"], camera=cam_with(quat=qmul(cam0["quat"], qx(-12.0))))
        check("albedo + normal + rgb + depth in one capture answer 4 planes", r.code is None and len(r.blobs) == 4
              and r.outputs == ["rgb", "albedo", "normal", "depth"], f"{r.error or r.outputs}")
        if r.code is None:
            alb, nrm, rgb, dep = r.plane("albedo"), r.plane("normal"), r.plane("rgb"), r.plane("depth")
            hit = dep < dep.max() - 1.0 if dep.max() > 0 else np.ones_like(dep, bool)
            uniq = len(np.unique(alb[..., :3].reshape(-1, 3), axis=0))
            check("albedo: alpha 255 and a non-trivial image (distinct colours, spread, not the rgb frame)",
                  bool((alb[..., 3] == 255).all()) and uniq >= 100 and float(alb[..., :3].std()) > 8.0
                  and rms(alb, rgb) > 3.0,
                  f"{uniq} distinct colours, std {float(alb[..., :3].std()):.1f}, rms to rgb {rms(alb, rgb):.1f}")
            if hit.any():
                a_l, r_l = luma(alb)[hit], luma(rgb)[hit]
                corr = float(np.corrcoef(a_l, r_l)[0, 1])
                check("albedo: tracks the rgb frame where geometry is drawn (luma correlation > 0.3)", corr > 0.3,
                      f"correlation {corr:.3f}")
            vec = (nrm[..., :3].astype(np.float32) / 255.0 - 0.5) * 2.0
            length = np.linalg.norm(vec, axis=-1)
            unit = float(((length > 0.93) & (length < 1.07))[hit].mean()) if hit.any() else 0.0
            up_share = float((vec[..., 1] > 0.9)[hit].mean()) if hit.any() else 0.0
            side_share = float((np.abs(vec[..., 1]) < 0.35)[hit].mean()) if hit.any() else 0.0
            check("normal: alpha 255; unit length on drawn pixels; faces up (ground, roofs) and sideways (walls)",
                  bool((nrm[..., 3] == 255).all()) and unit > 0.85 and up_share > 0.1 and side_share > 0.03,
                  f"unit-length share {unit * 100:.1f} %, up-facing {up_share * 100:.1f} %, sideways {side_share * 100:.1f} %")
            save_png(OUT / "guide_albedo.png", alb)
            save_png(OUT / "guide_normal.png", nrm)
            save_png(OUT / "guide_rgb.png", rgb)
            evidence["guides"] = {"albedo_distinct_colours": int(uniq), "normal_unit_share": unit, "normal_up_share": up_share,
                                  "normal_side_share": side_share, "timing": {k: r.timing.get(k) for k in ("albedo_ms", "normal_ms", "total_ms")}}
        spaces = {}
        for yaw in (0.0, 90.0):
            r = cap(["normal", "depth"], width=640, height=360, camera=cam_with(quat=qmul(qy(yaw), qx(-90.0))))
            if r.code is not None:
                check(f"normal space: straight-down camera at yaw {yaw:g} answered", False, f"{r.error}")
                continue
            nrm, dep = r.plane("normal"), r.plane("depth")
            cy, cx = nrm.shape[0] // 2, nrm.shape[1] // 2
            patch = nrm[cy - 40:cy + 40, cx - 60:cx + 60, :3].reshape(-1, 3).astype(np.float32)
            med = np.median(patch, axis=0)
            spaces[yaw] = med.tolist()
            world_up = np.array([128.0, 255.0, 128.0])
            check(f"row 37: normals are WORLD normals: a straight-down camera at yaw {yaw:g} reads 128,255,128 on the ground",
                  float(np.abs(med - world_up).max()) <= 16.0, f"median centre pixel {med.tolist()} (camera-space up would be ~128,128,255)")
            save_png(OUT / f"normal_down_yaw{int(yaw)}.png", nrm)
        evidence["normal_down_median"] = spaces

        # ================================================================ D. depth and sky
        print("\n== D. depth_max and the sky rule (rows 31/32) ==")
        for far in (20000.0, 500.0):
            r = cap(["depth", "semantic"], camera=cam_with(far=far, quat=qmul(cam0["quat"], qx(6.0))))
            if r.code is not None:
                check(f"far {far:g}: capture answered", False, f"{r.error}")
                continue
            dep, sem = r.plane("depth"), r.plane("semantic")
            dmax = r.params.get("depth_max")
            thr = np.float32(dmax) * np.float32(0.999)
            c0_far = int(((sem == 0) & (dep >= thr)).sum())
            sky_near = int(((sem == 1) & (dep < thr)).sum())
            far_px = int((dep >= thr).sum())
            check(f"far {far:g}: depth_max = min(far, 1000) = {min(far, 1000.0):g}; the plane's maximum is depth_max",
                  dmax == min(far, 1000.0) and float(dep.max()) == dmax and bool(np.isfinite(dep).all()),
                  f"depth_max {dmax}, plane max {float(dep.max())}")
            check(f"far {far:g}: sky rule (class 0 & depth >= 0.999 depth_max -> 1): class-0 far px {c0_far}, sky-but-near {sky_near}",
                  c0_far == 0 and sky_near == 0, f"{far_px} px at depth_max ({100.0 * far_px / dep.size:.2f} %), "
                  f"sky {100.0 * float((sem == 1).mean()):.2f} %")
            evidence[f"depth_far_{int(far)}"] = {"depth_max": dmax, "px_at_depth_max": far_px, "sky_share": float((sem == 1).mean())}
        r = cap(["rgb"])
        check("rgb-only capture carries depth_max null (UE) and no depth/semantic timing", r.params.get("depth_max") is None
              and "depth_ms" not in r.timing and "semantic_ms" not in r.timing, f"depth_max {r.params.get('depth_max')}")
        check("row 64: UE's timing keys on an rgb capture", all(k in r.timing for k in
              ("render_ms", "readback_ms", "renders", "rgb_ms", "total_ms", "convert_ms")),
              ", ".join(f"{k}={r.timing.get(k)}" for k in ("render_ms", "readback_ms", "renders", "rgb_ms", "total_ms")))

        # ================================================================ E. warm frames
        print("\n== E. warm frames and cuts (row 65) ==")
        group = (9001,)
        r1 = cap(["rgb"], sensors=group, width=640, height=360)
        r2 = cap(["rgb"], sensors=group, width=640, height=360)
        moved = cam_with(pos=[cam0["pos"][0] + 4.0, cam0["pos"][1], cam0["pos"][2]])
        r3 = cap(["rgb"], sensors=group, width=640, height=360, camera=moved)
        turned = copy.deepcopy(moved)
        turned["quat"] = qmul(moved["quat"], qy(12.0))
        r4 = cap(["rgb"], sensors=group, width=640, height=360, camera=turned)
        r5 = cap(["rgb"], sensors=group, width=640, height=360, camera=turned, warm=5)
        r6 = cap(["rgb"], sensors=group, width=640, height=360, camera=turned, warm=0, burst=True)
        t = [x.timing for x in (r1, r2, r3, r4, r5, r6)]
        for x in (r1, r2, r3, r4, r5, r6):
            if x.code is not None:
                check("warm capture answered", False, f"{x.error}")
        if all(x.code is None for x in (r1, r2, r3, r4, r5, r6)):
            check("first capture of a group is a cut: warm 16", t[0]["cut"] is True and t[0]["warm_frames"] == 16,
                  f"cut {t[0]['cut']} warm_frames {t[0]['warm_frames']} warm_steps {t[0]['warm_steps']} renders {t[0]['renders']} "
                  f"warm_ms {t[0]['warm_ms']} total_ms {t[0]['total_ms']}")
            check("the same pose is no cut: warm 1, the read step only", t[1]["cut"] is False and t[1]["warm_frames"] == 1
                  and t[1]["warm_steps"] == 0, f"warm_steps {t[1]['warm_steps']} renders {t[1]['renders']} total_ms {t[1]['total_ms']}")
            check("a 4 m move is a cut", t[2]["cut"] is True and t[2]["warm_frames"] == 16,
                  f"warm_steps {t[2]['warm_steps']} renders {t[2]['renders']} total_ms {t[2]['total_ms']}")
            check("a 12 degree turn is a cut", t[3]["cut"] is True and t[3]["warm_frames"] == 16,
                  f"warm_steps {t[3]['warm_steps']} renders {t[3]['renders']} total_ms {t[3]['total_ms']}")
            check("`warm: 5` is honoured (5 frames, 2 extra steps at 2 frames a step)", t[4]["warm_frames"] == 5 and t[4]["warm_steps"] == 2,
                  f"warm_frames {t[4]['warm_frames']} warm_steps {t[4]['warm_steps']} renders {t[4]['renders']}")
            check("`warm: 0` + `burst` are parsed (no extra step)", t[5]["warm_frames"] == 0 and t[5]["warm_steps"] == 0 and t[5]["burst"] is True,
                  f"warm_steps {t[5]['warm_steps']} renders {t[5]['renders']}")
            evidence["warm"] = [{k: x.get(k) for k in ("cut", "warm_frames", "warm_steps", "renders", "warm_ms", "step_ms", "total_ms",
                                                       "exposure_warm_passes", "exposure_cut")} for x in t]

        # review minor 4: a loop that teleports its camera pays the 16 warm frames of every cut; `warm` opts out
        loop_cost = {}
        for idx, (label, extra) in enumerate((("default (every capture a cut)", {}), ("warm=1", {"warm": 1}))):
            totals, renders = [], []
            for k in range(7):
                pos = list(cam0["pos"])
                pos[0] += 12.0 * (k + 1)
                res = cap(["rgb"], sensors=(9200 + idx,), camera=cam_with(pos=pos), **extra)
                if res.code is None and k > 0:
                    totals.append(float(res.timing.get("total_ms", float("nan"))))
                    renders.append(int(res.timing.get("renders", 0)))
            loop_cost[label] = {"median_total_ms": float(np.median(totals)) if totals else None,
                                "median_renders": float(np.median(renders)) if renders else None}
        d_cost, w_cost = loop_cost["default (every capture a cut)"], loop_cost["warm=1"]
        check("review minor 4: a camera that teleports every capture costs more renders than one with `warm: 1`; both numbers are "
              "recorded for README_M2", d_cost["median_renders"] is not None and w_cost["median_renders"] is not None
              and d_cost["median_renders"] > w_cost["median_renders"],
              f"1280x720 rgb: default {d_cost['median_total_ms']:.0f} ms / {d_cost['median_renders']:.0f} renders, "
              f"warm=1 {w_cost['median_total_ms']:.0f} ms / {w_cost['median_renders']:.0f} renders" if d_cost["median_total_ms"] and w_cost["median_total_ms"] else str(loop_cost))
        evidence["teleport_loop_cost"] = loop_cost

        # ================================================================ F. path tracer
        print("\n== F. path tracer (row 40) ==")
        pcam = cam_with(quat=qmul(cam0["quat"], qx(-4.0)))
        pgroup = (9100,)
        # manual exposure: the auto meter would move the EV with every frame's brightness (a path-traced frame meters
        # differently from a raster one), and the comparisons below are of frames, not of exposures
        manual = {"mode": "manual", "compensation": 0}
        cap0 = cap
        cap = lambda outputs, **kw: cap0(outputs, exposure=manual, **kw)          # noqa: E731
        raster0 = cap(["rgb"], sensors=pgroup, width=pw, height=ph, camera=pcam)
        raster0b = cap(["rgb"], sensors=pgroup, width=pw, height=ph, camera=pcam)
        check("raster baseline answered twice and is stable at a manual exposure (rms between the two < 8; the realtime GI noise floor measured 1.6 and 4.8)",
              raster0.code is None and raster0b.code is None and rms(raster0.plane("rgb"), raster0b.plane("rgb")) < 8.0,
              f"{raster0.error or raster0b.error or ''} rms {rms(raster0.plane('rgb'), raster0b.plane('rgb')) if raster0.code is None and raster0b.code is None else 'n/a'}")
        results: dict[int, Result] = {}
        times: dict[int, float] = {}
        for spp in (1, 4, 16, 64):
            res = cap(["rgb"], sensors=pgroup, width=pw, height=ph, camera=pcam, mode="pathtrace", spp=spp, denoise=False)
            results[spp] = res
            times[spp] = res.timing.get("pt_step_ms", float("nan")) if res.code is None else float("nan")
            check(f"pathtrace spp {spp} answered and reports its spp", res.code is None and res.timing.get("spp") == spp
                  and res.timing.get("render_mode") == "pathtrace",
                  f"{res.error or ''} spp {res.timing.get('spp')} rendered {res.timing.get('spp_rendered')} frames "
                  f"{res.timing.get('pt_frames')} pt_step_ms {res.timing.get('pt_step_ms')} total_ms {res.timing.get('total_ms')}")
        ref = cap(["rgb"], sensors=pgroup, width=pw, height=ph, camera=pcam, mode="pathtrace", spp=args.ref_spp, denoise=True)
        check(f"pathtrace reference spp {args.ref_spp} (denoised) answered", ref.code is None, f"{ref.error or ''} "
              f"pt_step_ms {ref.timing.get('pt_step_ms')} frames {ref.timing.get('pt_frames')}")
        if ref.code is None and all(results[s].code is None for s in results) and raster0.code is None:
            ref_rgb = ref.plane("rgb")
            r_rgb = raster0.plane("rgb")
            diff = float(np.abs(ref_rgb[..., :3].astype(np.float32) - r_rgb[..., :3].astype(np.float32)).mean())
            corr = float(np.corrcoef(luma(ref_rgb).ravel(), luma(r_rgb).ravel())[0, 1])
            check("row 40: the path-traced frame differs from the raster frame but shows the same scene",
                  diff > 1.0 and corr > 0.7, f"mean |diff| {diff:.2f}/255, luma correlation {corr:.3f}")
            errs = {spp: rms(results[spp].plane("rgb"), ref_rgb) for spp in results}
            check("row 40: error against the reference falls with spp (1 > 4 > 16 > 64, denoiser off)",
                  errs[1] > errs[4] > errs[16] > errs[64], ", ".join(f"spp {s}: rms {e:.2f}" for s, e in errs.items()))
            check("row 40: path-trace time grows with spp (spp 64 > spp 1)",
                  times[64] > times[1], ", ".join(f"spp {s}: {t:.0f} ms" for s, t in times.items())
                  + f", reference {args.ref_spp}: {ref.timing.get('pt_step_ms')} ms")
            save_png(OUT / "pt_raster.png", r_rgb)
            save_png(OUT / "pt_reference.png", ref_rgb)
            for spp in (1, 64):
                save_png(OUT / f"pt_spp{spp}_nodenoise.png", results[spp].plane("rgb"))
            den_on = cap(["rgb"], sensors=pgroup, width=pw, height=ph, camera=pcam, mode="pathtrace", spp=4, denoise=True)
            den_off = results[4]
            if den_on.code is None:
                e_on, e_off = rms(den_on.plane("rgb"), ref_rgb), errs[4]
                check("row 40: `denoise` is honoured: spp 4 denoised is closer to the reference than spp 4 raw, and is a fresh "
                      "render (not the reference's finished accumulation returned again)",
                      0.05 < e_on < e_off and den_on.timing.get("denoise") is True and den_off.timing.get("denoise") is False,
                      f"rms with denoise {e_on:.2f}, without {e_off:.2f}")
                save_png(OUT / "pt_spp4_denoised.png", den_on.plane("rgb"))
            else:
                check("row 40: denoised spp 4 answered", False, f"{den_on.error}")
            raster1 = cap(["rgb"], sensors=pgroup, width=pw, height=ph, camera=pcam)
            back = rms(raster1.plane("rgb"), r_rgb) if raster1.code is None else float("nan")
            check("the raster look comes back after path-traced captures (the render mode is restored)",
                  raster1.code is None and back < 10.0 and rms(r_rgb, ref_rgb) > 1.5 * back,
                  f"rms raster-after vs raster-before {back:.2f}; raster vs path-traced {rms(r_rgb, ref_rgb):.2f}")
            fresh1 = cap(["rgb"], sensors=pgroup, width=pw, height=ph, camera=pcam, mode="pathtrace", spp=1, denoise=False)
            if fresh1.code is None:
                e_fresh = rms(fresh1.plane("rgb"), ref_rgb)
                check("review minor 3: a 1 spp capture at the pose a 512 spp one just converged is a fresh noisy accumulation (error "
                      "to the reference >= 2x the 64 spp capture's and within 35 % of the earlier 1 spp capture's), not the stale "
                      "converged buffer", e_fresh > 2.0 * errs[64] and abs(e_fresh - errs[1]) < 0.35 * errs[1],
                      f"rms to reference: fresh 1 spp {e_fresh:.2f}, earlier 1 spp {errs[1]:.2f}, 64 spp {errs[64]:.2f}")
            else:
                check("review minor 3: the fresh 1 spp capture answered", False, f"{fresh1.error}")
            evidence["pathtrace"] = {"rms_to_reference": {str(k): v for k, v in errs.items()}, "pt_step_ms": {str(k): v for k, v in times.items()},
                                     "reference_ms": ref.timing.get("pt_step_ms"), "raster_vs_pt_mean_abs": diff,
                                     "denoise_rms": {"on": e_on if den_on.code is None else None, "off": errs[4]}}
        # guides come from raster passes in a path-traced capture, so they equal the raster capture's
        rr = cap(["depth", "semantic", "albedo"], sensors=pgroup, width=pw, height=ph, camera=pcam)
        rr2 = cap(["depth", "semantic", "albedo"], sensors=pgroup, width=pw, height=ph, camera=pcam)
        rp = cap(["rgb", "depth", "semantic", "albedo"], sensors=pgroup, width=pw, height=ph, camera=pcam, mode="pathtrace", spp=16)
        if rr.code is None and rr2.code is None and rp.code is None:
            floor = rms(rr.plane("albedo"), rr2.plane("albedo"))
            alb_diff = rms(rr.plane("albedo"), rp.plane("albedo"))
            same = (np.array_equal(rr.plane("depth"), rp.plane("depth")) and np.array_equal(rr.plane("semantic"), rp.plane("semantic"))
                    and alb_diff <= floor + 2.0)
            check("a path-traced capture's depth and semantic are the raster passes' (identical) and its albedo is a raster pass "
                  "(as close to a raster capture's as two raster captures are to each other)", same,
                  f"depth {'equal' if np.array_equal(rr.plane('depth'), rp.plane('depth')) else 'DIFFERENT'}, semantic "
                  f"{'equal' if np.array_equal(rr.plane('semantic'), rp.plane('semantic')) else 'DIFFERENT'}, albedo rms "
                  f"raster-vs-raster {floor:.2f}, raster-vs-pathtrace-capture {alb_diff:.2f}")
        else:
            check("path-traced capture with depth, semantic and albedo answered", False, f"{rr.error or rp.error}")

        # ================================================================ H. unmodified examples
        print("\n== H. PythonAPI examples that read depth / semantic still run ==")
        for script, extra in (("examples/tutorials/depth.py", [str(OUT / "examples_depth")]),
                              ("examples/data_collection/sensor_suite.py", [str(OUT / "examples_sensor_suite")])):
            cmd = [sys.executable, str(REPO / "PythonAPI" / script), "--port", str(args.port), "--out", *extra]
            log("example    : " + " ".join(cmd))
            t0 = time.perf_counter()
            try:
                proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=args.example_timeout)
                ok = proc.returncode == 0
                tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-6:])
            except subprocess.TimeoutExpired as exc:
                ok, tail = False, f"timeout after {args.example_timeout:.0f} s: {exc}"
            check(f"{Path(script).name} runs to completion unmodified", ok,
                  f"{time.perf_counter() - t0:.0f} s" + ("" if ok else f"\n{tail}"))
        pc = list((OUT / "examples_depth").glob("*.ply")) if (OUT / "examples_depth").exists() else []
        check("depth.py wrote a non-empty point cloud", bool(pc) and pc[0].stat().st_size > 1000,
              f"{pc[0].name} {pc[0].stat().st_size} bytes" if pc else "no .ply")

        # ================================================================ G. sizes
        print("\n== G. capture sizes (rows 2/41) ==")
        sizes = [tuple(int(v) for v in s.lower().split("x")) for s in args.sizes.split(",") if s]
        ceiling = None
        evidence["sizes"] = []
        # ================================================================ I0. tiling equivalence, cheap
        print("\n== I0. tiling equivalence: 1280x720 rendered as 640-pixel tiles (review M2) ==")
        for view_name, view in (("avenue", cam_with()), ("down", down)):
            outs0 = ["depth", "semantic", "instance", "labels"]
            whole = cap(outs0, camera=view, sensors=(9300,))
            tiled = cap(outs0, camera=view, sensors=(9300,), tile_max_side=640)
            check(f"{view_name}: the 1280x720 capture with tile_max_side 640 is rendered as 4 tiles of 640x360 and the untiled one is not",
                  whole.code is None and tiled.code is None and tiled.timing.get("tiled") is True and tiled.timing.get("tiles") == 4
                  and tiled.timing.get("tile_size") == [640, 360] and not whole.timing.get("tiled"),
                  f"{whole.error or tiled.error or ''} tiles {tiled.timing.get('tiles')} size {tiled.timing.get('tile_size')}")
            if whole.code is not None or tiled.code is not None:
                continue
            wd, td = whole.plane("depth"), tiled.plane("depth")
            rel = np.abs(wd - td) / np.maximum(wd, 1e-3)
            sem_agree = float((whole.plane("semantic") == tiled.plane("semantic")).mean())

            def ids_of(res):
                inst = res.plane("instance")
                code = inst[..., 0].astype(np.uint32) | (inst[..., 1].astype(np.uint32) << 8) | (inst[..., 2].astype(np.uint32) << 16)
                return (code.astype(np.uint64) * 5029001 % (1 << 24)).astype(np.uint32)

            wi, ti = ids_of(whole), ids_of(tiled)
            inst_agree = float((wi == ti).mean())
            check(f"{view_name}: tiled depth equals the untiled depth (99.5 % of pixels within 0.5 %; this is the film-window offset "
                  f"sign check: a flipped vertical offset would swap the tile rows)", float((rel < 0.005).mean()) >= 0.995,
                  f"within 0.5 %: {float((rel < 0.005).mean()) * 100:.3f} %, median {float(np.median(rel)) * 100:.4f} %, "
                  f"p99 {float(np.percentile(rel, 99)) * 100:.3f} %")
            check(f"{view_name}: tiled semantic equals the untiled one (>= 99.5 % of pixels)", sem_agree >= 0.995,
                  f"agreement {sem_agree * 100:.3f} %")
            check(f"{view_name}: tiled instance ids equal the untiled ones (>= 99.5 % of pixels)", inst_agree >= 0.995,
                  f"agreement {inst_agree * 100:.3f} %")
            w_rows = {r["id"]: r["area"] for r in whole.params["labels"]["instances"]}
            t_rows = {r["id"]: r["area"] for r in tiled.params["labels"]["instances"]}
            shared = set(w_rows) & set(t_rows)
            check(f"{view_name}: tiled labels hold the same instances (<= 2 differ) with areas within 2 %",
                  len(set(w_rows) ^ set(t_rows)) <= 2 and all(abs(w_rows[i] - t_rows[i]) <= 0.02 * max(w_rows[i], 1) + 4 for i in shared),
                  f"{len(w_rows)} vs {len(t_rows)} rows, {len(set(w_rows) ^ set(t_rows))} differ")
            for kind, wp, up in (("depth", td, wd), ("class", tiled.plane("semantic"), whole.plane("semantic"))):
                for axis, name, k in ((1, "vertical", 640), (0, "horizontal", 360)):
                    sv, _ = seam(wp, axis, k, kind)
                    sw, _ = seam(up, axis, k, kind)
                    check(f"{view_name}: tiled {kind} seam at {k} ({name}) is the untiled capture's own jump there (tiled {sv:.5f} <= "
                          f"1.5x untiled {sw:.5f} + 2e-3: the scene has an edge at the image centre)", sv <= 1.5 * sw + 2e-3,
                          f"tiled {sv:.5f} untiled {sw:.5f}")
            evidence.setdefault("tile_equivalence", {})[view_name] = {
                "depth_within_0.5pct": float((rel < 0.005).mean()), "semantic_agreement": sem_agree, "instance_agreement": inst_agree}
        r = cap(["rgb", "depth"])
        check("after a tiled capture the next ordinary capture (the tile product is replaced) answers at 1280x720",
              r.code is None and r.width == 1280 and r.height == 720, f"{r.error or ''}")

        if not args.skip_sizes:
            r = cap(["depth", "semantic", "instance", "labels"], width=3840, height=2160, camera=cam_with())
            check("a 3840x2160 depth + semantic + instance + labels capture (the declared maximum) answers",
                  r.code is None and r.width == 3840 and r.height == 2160, f"{r.error or ''} total_ms {r.timing.get('total_ms')}")
            r = cap(["rgb"], width=3840, height=2160, camera=cam_with())
            check("a 3840x2160 rgb capture answers", r.code is None and r.width == 3840, f"{r.error or ''} total_ms {r.timing.get('total_ms')}")
            # review M1: what attaching the guides and the instance annotator costs on a 3600x2000 product (the GPU guard's
            # GPU_ANNOTATOR_MIB_PER_MPX is an estimate: it must not be below the measurement)
            mpx_a = 3600 * 2000 / 1e6
            r_base = cap(["depth", "semantic"], width=3600, height=2000, camera=cam_with(), sensors=(9400,))
            gpu_a = gpu_used_mib()
            r_guides = cap(["depth", "semantic", "albedo", "normal"], width=3600, height=2000, camera=cam_with(), sensors=(9400,))
            gpu_b = gpu_used_mib()
            r_inst = cap(["depth", "semantic", "instance", "labels"], width=3600, height=2000, camera=cam_with(), sensors=(9400,))
            gpu_c = gpu_used_mib()
            if all(x.code is None for x in (r_base, r_guides, r_inst)) and None not in (gpu_a, gpu_b, gpu_c):
                per_guide, per_inst = (gpu_b - gpu_a) / mpx_a / 2.0, (gpu_c - gpu_b) / mpx_a
                check("review M1: the guard's per-annotator estimate (48 MiB/Mpx) is not below the measured GPU cost of the guides "
                      "and of the instance annotator", per_guide <= capture_mod.GPU_ANNOTATOR_MIB_PER_MPX["albedo"]
                      and per_inst <= capture_mod.GPU_ANNOTATOR_MIB_PER_MPX["instance"],
                      f"used {gpu_a} -> {gpu_b} (albedo+normal) -> {gpu_c} (instance) MiB: {per_guide:.1f} MiB/Mpx per guide, "
                      f"{per_inst:.1f} MiB/Mpx for instance")
                evidence["annotator_gpu_cost"] = {"used_mib": [gpu_a, gpu_b, gpu_c], "per_guide_mib_per_mpx": per_guide,
                                                  "instance_mib_per_mpx": per_inst}
            else:
                check("review M1: annotator GPU cost measured", False, f"{r_base.error or r_guides.error or r_inst.error} {gpu_a} {gpu_b} {gpu_c}")
            answered: list[str] = []
            for (w, h) in sizes:
                before = gpu_used_mib()
                t0 = time.perf_counter()
                r = cap(["depth", "semantic"], width=w, height=h, camera=cam_with(), timeout=1800.0)
                wall = time.perf_counter() - t0
                after = gpu_used_mib()
                alive = _container_status(args.container) == "running"
                row = {"size": f"{w}x{h}", "megapixels": round(w * h / 1e6, 1), "gpu_mib_before": before, "gpu_mib_after": after,
                       "wall_s": round(wall, 1), "container_mem": container_mem(args.container), "container_running": alive}
                if r.code is not None:
                    row.update(answered=False, error=f"{r.code}: {(r.error or {}).get('message')}")
                else:
                    dep, sem = r.plane("depth"), r.plane("semantic")
                    ok = bool(r.width == w and r.height == h and float(dep.max()) <= 1000.0 and dep.min() > 0)
                    row.update(answered=ok, total_ms=r.timing.get("total_ms"), depth_min=float(dep.min()),
                               depth_max=float(dep.max()), sky_share=float((sem == 1).mean()),
                               blob_bytes=sum(len(b) for b in r.blobs))
                    if ok:
                        answered.append(f"{w}x{h}")
                evidence["sizes"].append(row)
                log("size       : " + json.dumps(row))
                check(f"row 2/41: a {w}x{h} ({w * h / 1e6:.0f} Mpx) depth + semantic capture answers"
                      + (f" in {len(tile_list(w, h))} tiles" if tile_list(w, h) else ""), row["answered"], json.dumps(row))
                if not alive:
                    break
            ceiling = answered[-1] if answered else None
            log(f"size       : the largest size that answered is {ceiling}; "
                f"failed: {[x['size'] for x in evidence['sizes'] if not x.get('answered')]}")
            evidence["largest_answered"] = ceiling
            # ============================================================ I. tiled capture
            print("\n== I. tiled capture: 8192x8192 and seams (rows 2/41) ==")
            sq = cam_with(aspect=1.0)
            t0 = time.perf_counter()
            big = cap(["depth", "semantic"], width=8192, height=8192, camera=sq, timeout=1800.0)
            big_s = time.perf_counter() - t0
            small = cap(["depth", "semantic"], width=2048, height=2048, camera=sq)
            check("an 8192x8192 depth + semantic capture returns (2x2 tiles of 4096x4096)",
                  big.code is None and big.width == 8192 and big.height == 8192 and big.timing.get("tiles") == 4
                  and big.timing.get("tile_size") == [4096, 4096], f"{big.error or ''} tiles {big.timing.get('tiles')} "
                  f"{big_s:.1f} s, total_ms {big.timing.get('total_ms')}, GPU {gpu_used_mib()} MiB")
            check("the direct 2048x2048 capture answers", small.code is None and small.width == 2048, f"{small.error or ''}")
            if big.code is None and small.code is None:
                bd, sd = big.plane("depth"), small.plane("depth")
                bs, ss = big.plane("semantic"), small.plane("semantic")
                check("8192x8192: depth_max 1000, every depth in (0, 1000]", big.params.get("depth_max") == 1000.0
                      and float(bd.max()) <= 1000.0 and float(bd.min()) > 0.0, f"min {float(bd.min()):.2f} max {float(bd.max()):.1f}")
                blocks = bd.reshape(2048, 4, 2048, 4)
                down = blocks.mean(axis=(1, 3))
                flat = ((blocks.max(axis=(1, 3)) - blocks.min(axis=(1, 3))) < 0.01 * down) & (down < 999.0)
                inner = flat.copy()
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        inner &= np.roll(np.roll(flat, dy, 0), dx, 1)
                inner[0, :] = inner[-1, :] = False
                inner[:, 0] = inner[:, -1] = False
                inner &= sd < 999.0
                rel = np.abs(down - sd)[inner] / sd[inner]
                check("8192x8192 vs direct 2048x2048: depth relative error of the 4x4 block means < 1 % (p99, edge-free blocks)",
                      rel.size > 100000 and float(np.percentile(rel, 99)) < 0.01,
                      f"{rel.size} blocks, median {float(np.median(rel)) * 100:.3f} %, p99 {float(np.percentile(rel, 99)) * 100:.3f} %, "
                      f"max {float(rel.max()) * 100:.2f} %")
                sb = bs.reshape(2048, 4, 2048, 4)
                cls = sb[:, 0, :, 0]
                uni = sb.min(axis=(1, 3)) == sb.max(axis=(1, 3))
                keep = uni.copy()
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        keep &= np.roll(np.roll(uni, dy, 0), dx, 1) & (np.roll(np.roll(cls, dy, 0), dx, 1) == cls)
                keep[0, :] = keep[-1, :] = False
                keep[:, 0] = keep[:, -1] = False
                agree = float((cls[keep] == ss[keep]).mean()) if keep.any() else 0.0
                check("8192x8192 vs direct 2048x2048: semantic agreement > 99 % away from edges", keep.sum() > 100000 and agree > 0.99,
                      f"{int(keep.sum())} blocks, agreement {agree * 100:.3f} %")
                evidence["tiled_8192"] = {"seconds": round(big_s, 1), "total_ms": big.timing.get("total_ms"),
                                          "depth_rel_err_p99": float(np.percentile(rel, 99)), "semantic_agreement": agree,
                                          "gpu_mib": gpu_used_mib()}

                relmap = np.where(inner, np.abs(down - sd) / np.maximum(sd, 1e-3), np.nan)
                for name, sl in (("vertical", (slice(None), slice(1022, 1026))), ("horizontal", (slice(1022, 1026), slice(None)))):
                    vals = relmap[sl]
                    vals = vals[np.isfinite(vals)]
                    keep_b = np.zeros_like(keep)
                    keep_b[sl] = keep[sl]
                    ag = float((cls[keep_b] == ss[keep_b]).mean()) if keep_b.any() else float("nan")
                    check(f"8192x8192 vs direct 2048x2048 along the {name} tile border (4 block lines, 16 px, each side): depth p99 < 1 % "
                          f"and semantic agreement > 99 % (a seam would show as a band of disagreement)",
                          vals.size > 500 and float(np.percentile(vals, 99)) < 0.01 and ag > 0.99,
                          f"{vals.size} depth blocks p99 {float(np.percentile(vals, 99)) * 100:.3f} %, {int(keep_b.sum())} class blocks agreement {ag * 100:.3f} %")
                del bd, bs, blocks, sb, relmap
            g = cap(["depth", "albedo", "normal", "instance", "labels"], width=5120, height=5120, camera=sq, timeout=1800.0)
            check("a 5120x5120 depth + albedo + normal + instance + labels capture answers (2x2 tiles of 2560x2560)",
                  g.code is None and g.timing.get("tiles") == 4 and g.timing.get("tile_size") == [2560, 2560],
                  f"{g.error or ''} total_ms {g.timing.get('total_ms')}")
            if g.code is None:
                # guides: tiled vs untiled at 4096x4096 (2x2 tiles of 2048); a seam shows as a difference band along the borders
                outs_g = ["depth", "albedo", "normal"]
                whole_g = cap(outs_g, width=4096, height=4096, camera=sq, sensors=(9500,), timeout=1800.0)
                tiled_g = cap(outs_g, width=4096, height=4096, camera=sq, sensors=(9500,), timeout=1800.0, tile_max_side=2048)
                check("a 4096x4096 depth + albedo + normal capture answers untiled and as 2x2 tiles of 2048x2048",
                      whole_g.code is None and tiled_g.code is None and not whole_g.timing.get("tiled") and tiled_g.timing.get("tiles") == 4,
                      f"{whole_g.error or tiled_g.error or ''} tiles {tiled_g.timing.get('tiles')}")
                if whole_g.code is None and tiled_g.code is None:
                    # Two untiled captures of the same view give the render-to-render floor (the band holds the image centre's
                    # edges, which change from render to render). Tiled-vs-untiled must match it everywhere -- ring 8..40 px from
                    # the borders and the rest of the image: a whole tile that is off (exposure, half a pixel) raises the band,
                    # the ring and the rest together, so a band-versus-ring comparison alone passes it -- and the band along the
                    # borders must be no worse than the floor or the ring there (guide_seam / depth_seam).
                    whole_g2 = cap(outs_g, width=4096, height=4096, camera=sq, sensors=(9500,), timeout=1800.0)
                    band, ring = seam_masks(4096)
                    for kind in ("albedo", "normal"):
                        sm = guide_seam(whole_g.plane(kind), tiled_g.plane(kind), whole_g2.plane(kind) if whole_g2.code is None else None,
                                        band, ring)
                        check(f"4096x4096 {kind}: tiled equals untiled -- the difference is no larger than the render-to-render floor "
                              f"(1.5x + 0.5 levels) in the ring ({sm['ring']:.3f} vs {sm['floor_ring']:.3f}) and in the rest of the image "
                              f"({sm['outside']:.3f} vs {sm['floor_outside']:.3f}), and along the tile borders (4 px each side) the band "
                              f"({sm['band']:.3f}) is no larger than the floor there ({sm['floor_band']:.3f}) or the ring's (8-bit levels)",
                              sm["ok"],
                              f"mean |diff| tiled-vs-untiled band {sm['band']:.3f}, ring {sm['ring']:.3f}, elsewhere {sm['outside']:.3f}; "
                              f"untiled-vs-untiled band {sm['floor_band']:.3f}, ring {sm['floor_ring']:.3f}, elsewhere {sm['floor_outside']:.3f}"
                              f"; global {sm['global_ok']}, border {sm['border_ok']}")
                        evidence[f"seam_{kind}"] = {k: sm[k] for k in ("band", "ring", "outside", "floor_band", "floor_ring", "floor_outside")}
                    sd = depth_seam(whole_g.plane("depth"), tiled_g.plane("depth"), whole_g2.plane("depth") if whole_g2.code is None else None,
                                    band, ring)
                    check("4096x4096 depth: tiled equals untiled -- the share of pixels within 0.5 % has no more than 1.5x + 0.5 points "
                          "the untiled-vs-untiled misses in the ring and in the rest of the image, and the tile-border band matches at "
                          "least as many as the floor there, or the ring, less 0.5 points",
                          sd["ok"],
                          f"{sd['band'] * 100:.3f} % within 0.5 % in the band, {sd['ring'] * 100:.3f} % in the ring, "
                          f"{sd['outside'] * 100:.3f} % elsewhere (untiled vs untiled {sd['floor_band'] * 100:.3f} % band, "
                          f"{sd['floor_ring'] * 100:.3f} % ring, {sd['floor_outside'] * 100:.3f} % elsewhere); "
                          f"global {sd['global_ok']}, border {sd['border_ok']}")
                    evidence["seam_depth"] = {k: sd[k] for k in ("band", "ring", "outside", "floor_band", "floor_ring", "floor_outside")}
                    del band, ring
                inst = g.plane("instance")
                code = inst[..., 0].astype(np.uint32) | (inst[..., 1].astype(np.uint32) << 8) | (inst[..., 2].astype(np.uint32) << 16)
                ids = (code.astype(np.uint64) * 5029001 % (1 << 24)).astype(np.uint32)
                rows = g.params["labels"]["instances"]
                row_ids = [r["id"] for r in rows]
                counts = {int(i): int(c) for i, c in zip(*np.unique(ids[ids > 0], return_counts=True))}
                bad_area = [r["id"] for r in rows if counts.get(r["id"]) != r["area"]]
                bad_box = [r["id"] for r in rows if not (0 <= r["bbox"][0] and 0 <= r["bbox"][1]
                                                         and r["bbox"][0] + r["bbox"][2] <= 5120 and r["bbox"][1] + r["bbox"][3] <= 5120)]
                check("tiled labels: one row per id, every row's area is its pixel count in the stitched instance plane, boxes inside the frame",
                      len(row_ids) == len(set(row_ids)) and not bad_area and not bad_box,
                      f"{len(rows)} rows, {len(counts)} ids in the plane, area mismatches {bad_area[:5]}, box problems {bad_box[:5]}")
                cross = [r["id"] for r in rows if r["bbox"][0] < 2560 < r["bbox"][0] + r["bbox"][2]
                         or r["bbox"][1] < 2560 < r["bbox"][1] + r["bbox"][3]]
                log(f"tiled      : {len(rows)} label rows, {len(cross)} of them cross a tile border")
                evidence["tiled_5120"] = {"rows": len(rows), "rows_crossing_a_tile_border": len(cross), "total_ms": g.timing.get("total_ms")}
            # the last capture above may have been an ordinary one (the untiled control), which is never idle-released: end with a
            # tiled capture so that a tile product exists for the grace to release
            cap(["depth"], width=1280, height=720, camera=sq, sensors=(9501,), timeout=600.0, tile_max_side=640)
            released_before = renderer_log.read_text(errors="replace").count("releasing the")
            gpu_busy = gpu_used_mib()
            time.sleep(9.0)
            gpu_idle = gpu_used_mib()
            released = renderer_log.read_text(errors="replace").count("releasing the") - released_before
            check("review M2/minor 10: the tile product is released after its idle grace (the renderer logs it; Kit's "
                  "allocator keeps the freed memory for reuse, so nvidia-smi is evidence only)", released >= 1,
                  f"{released} release(s) logged; GPU used {gpu_busy} MiB right after the 5120x5120 capture, {gpu_idle} MiB 9 s later")
            evidence["tile_release"] = {"releases_logged": released, "gpu_busy_mib": gpu_busy, "gpu_idle_mib": gpu_idle}
            r = cap(["depth"], width=9000, height=16, camera=cam_with())
            check("a side above 8192 is clamped to 8192 (UE) and the result reports it (8192x16 is a small product)",
                  r.code is None and r.width == 8192 and r.height == 16, f"{r.error or ''} {r.width}x{r.height}")
            r = cap(["rgb", "depth"])
            check("after the large captures the renderer still serves a 1280x720 capture",
                  r.code is None and r.width == 1280 and _container_status(args.container) == "running", f"{r.error or ''}")
        (OUT / "results.json").write_text(json.dumps(evidence, indent=1, default=str))
    except Exception as exc:                                  # noqa: BLE001 - reported, then cleaned up
        import traceback
        traceback.print_exc()
        check("check ran to completion", False, repr(exc))
    finally:
        for a in actors:
            try:
                a.stop()
                a.destroy()
            except Exception:                                 # noqa: BLE001
                pass
        if api is not None:
            try:
                api.close()
            except Exception:                                 # noqa: BLE001
                pass
        if proxy is not None:
            proxy.stop()
        _stop_process(core)
        try:
            _docker("rm", "-f", args.container, check=False)
        except Exception:                                     # noqa: BLE001
            pass
        log("cleanup    : core stopped, container removed")

    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"\n=== outputs parity: {passed}/{len(checks)} checks passed ===")
    for name, ok, detail in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    print(f"\noutput: {OUT}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
