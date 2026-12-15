#!/usr/bin/env python3
"""Host-only checks of the Omniverse capture-output parity work (docs/specs/omniverse-ue5-parity.md rows 2, 15, 31, 32,
37, 40, 41, 64, 65 and conformance finding F5). No Kit, no GPU.

  1. protocol.parse_capture: `mode`, `spp` (1..4096), `denoise` (default true), `warm`, `burst`; a malformed scalar is its
     default, not an exception;
  2. capture.parse_camera: a missing or malformed camera is `bad_request` material (row 15), a good one is normalised;
  3. depth_max = min(far, 1000) and the no-hit rule (row 31); Unreal's sky rule on the class plane (row 32);
  4. albedo / normal plane encodings (row 37);
  5. the cut test (> 3 m or > 10 deg), the warm-frame arithmetic and the path-tracer sample split (rows 40, 65);
  5b. the GPU headroom guard: 6144x6144 (which killed Kit) is refused, 5120x5120 admitted (rows 2/41);
  6. the whole Capturer.__call__ with a fake render product: error codes, planes, depth_max null without a depth
     output, the 8192 clamp, UE's timing keys, a cut's warm steps, a path-traced capture (rows 2, 15, 41, 64, 65);
  7. against the REAL headless core: a camera spawned with `render_mode="pathtrace"` and `samples_per_pixel` reaches the
     renderer as `mode` / `spp` (F5, bridge.js spawnSensor); a raster camera sends neither.

    cd /tmp
    ~/.local/bin/uv run --no-config --no-project --with numpy python \\
        /media/ubuntu_data/self-project/valdrada/renderer/tests/unit/check_outputs_host.py [--port 2350] [--no-core]
"""
from __future__ import annotations

import argparse
import math
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent / "acceptance"))        # check_outputs_parity: the Kit check whose verdict this tests
sys.path.insert(0, str(REPO / "PythonAPI"))

from valdrada_omni import capture, protocol                           # noqa: E402
from valdrada_omni.client import CaptureReply, RendererClient, SolidCapture   # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


def raises(fn, exc) -> bool:
    try:
        fn()
    except exc:
        return True
    return False


# ---------------------------------------------------------------- 1. protocol
def test_protocol() -> None:
    p = protocol.parse_capture({"capture": 3, "frame": 9, "outputs": ["rgb"], "width": 64, "height": 32,
                                "camera": {"pos": [0, 1, 2], "quat": [0, 0, 0, 1]}})
    check("parse_capture defaults: raster, spp 1, denoise on, no warm, no burst",
          p.mode is None and p.spp == 1 and p.denoise is True and p.warm is None and p.burst is False,
          f"mode={p.mode} spp={p.spp} denoise={p.denoise} warm={p.warm} burst={p.burst}")
    p = protocol.parse_capture({"mode": "pathtrace", "spp": 64, "denoise": False, "warm": 3, "burst": True})
    check("parse_capture reads mode, spp, denoise, warm, burst",
          (p.mode, p.spp, p.denoise, p.warm, p.burst) == ("pathtrace", 64, False, 3, True),
          str((p.mode, p.spp, p.denoise, p.warm, p.burst)))
    check("spp is clamped to 1..4096",
          protocol.parse_capture({"spp": 0}).spp == 1 and protocol.parse_capture({"spp": 99999}).spp == 4096
          and protocol.parse_capture({"spp": -5}).spp == 1)
    check("a negative warm is no warm field", protocol.parse_capture({"warm": -1}).warm is None)
    bad = protocol.parse_capture({"capture": "x", "frame": None, "width": "wide", "fov": "?", "spp": "many",
                                  "min_pixels": [], "sensors": ["a", 4], "camera": "nope", "mode": 7})
    check("a malformed scalar is its default, not an exception",
          bad.capture == 0 and bad.width == 0 and bad.fov == 90.0 and bad.spp == 1 and bad.min_pixels == 30
          and bad.sensors == [4] and bad.camera == {} and bad.mode is None,
          f"{bad.capture} {bad.width} {bad.fov} {bad.spp} {bad.sensors} {bad.camera!r} {bad.mode!r}")
    check("hello still declares 3840 x 2160 and the guides are not announced",
          protocol.hello_params()["max_size"] == [3840, 2160] and "albedo" not in protocol.hello_params()["outputs"]
          and "albedo" not in capture.SERVED and set(capture.GUIDES) == {"albedo", "normal"})


# ---------------------------------------------------------------- 2. camera
def test_camera() -> None:
    good = {"pos": [1, 2, 3], "quat": [0, 0, 0, 2], "fov_y_deg": 60, "aspect": 2.0, "near": 0.1, "far": 20000}
    cam = capture.parse_camera(good, 640, 360)
    check("parse_camera normalises the quaternion and keeps the block",
          cam["quat"] == [0.0, 0.0, 0.0, 1.0] and cam["pos"] == [1.0, 2.0, 3.0] and cam["fov_y"] == 60.0
          and cam["far"] == 20000.0, str(cam))
    cam = capture.parse_camera({"pos": [0, 0, 0], "quat": [0, 0, 0, 1]}, 640, 360, fov_fallback=75.0)
    check("a minimal camera takes aspect from the size, fov from the request and the default near/far",
          abs(cam["aspect"] - 640 / 360) < 1e-9 and cam["fov_y"] == 75.0 and cam["near"] == 0.1 and cam["far"] == 20000.0)
    bads = {
        "no camera at all": {},
        "camera is a string": "oops",
        "camera is None": None,
        "pos of two numbers": {"pos": [0, 0], "quat": [0, 0, 0, 1]},
        "pos is a string": {"pos": "abc", "quat": [0, 0, 0, 1]},
        "pos holds a string": {"pos": [0, "x", 0], "quat": [0, 0, 0, 1]},
        "pos holds NaN": {"pos": [0, float("nan"), 0], "quat": [0, 0, 0, 1]},
        "pos holds inf": {"pos": [0, float("inf"), 0], "quat": [0, 0, 0, 1]},
        "quat of three numbers": {"pos": [0, 0, 0], "quat": [0, 0, 1]},
        "quat is zero": {"pos": [0, 0, 0], "quat": [0, 0, 0, 0]},
        "missing quat": {"pos": [0, 0, 0]},
        "negative fov": {"pos": [0, 0, 0], "quat": [0, 0, 0, 1], "fov_y_deg": -5},
        "fov 200": {"pos": [0, 0, 0], "quat": [0, 0, 0, 1], "fov_y_deg": 200},
        "far below near": {"pos": [0, 0, 0], "quat": [0, 0, 0, 1], "near": 5, "far": 1},
        "far is a string": {"pos": [0, 0, 0], "quat": [0, 0, 0, 1], "far": "far"},
    }
    for name, camera in bads.items():
        check(f"bad camera -> BadRequest: {name}", raises(lambda c=camera: capture.parse_camera(c, 64, 32), capture.BadRequest))


# ---------------------------------------------------------------- 3. depth and sky
def test_depth_sky() -> None:
    raw = np.array([[5.0, 999.0, 1000.0], [1500.0, np.inf, np.nan], [0.0, -3.0, 20000.0]], np.float32)
    plane, dmax = capture.depth_plane(raw, 20000.0)
    check("depth_max = min(far, 1000) for far 20000", dmax == 1000.0, str(dmax))
    check("depth: hits under 1000 m kept; 1000, beyond, inf, NaN, 0, negative -> depth_max",
          plane.dtype == np.dtype("<f4") and plane.tolist() == [[5.0, 999.0, 1000.0], [1000.0, 1000.0, 1000.0],
                                                               [1000.0, 1000.0, 1000.0]], str(plane.tolist()))
    plane, dmax = capture.depth_plane(raw, 500.0)
    check("depth_max = far when far < 1000", dmax == 500.0 and plane.max() == 500.0 and plane[0, 1] == 500.0,
          f"{dmax} {plane.max()}")

    by_name = {"building": 5, "car": 19, "sky": 1}
    labels = {"1": {"class": "building"}, "2": {"class": "BACKGROUND"}, "3": {"class": "UNLABELLED"},
              "4": {"class": "car"}, "5": {"class": "building,tree"}, "6": {"class": "mystery"}}
    ids = np.array([[1, 2, 3, 4], [2, 2, 3, 6], [5, 4, 3, 2]], np.uint32)
    depth = np.array([[10, 1000, 1000, 2000], [50, 998, 998.9, 10], [10, 1500, 5, 1000]], np.float32)
    depth, dmax = capture.depth_plane(depth, 20000.0)
    cls = capture.class_plane(ids, labels, by_name, depth, dmax, 1)
    want = [[5, 1, 1, 19],        # building near; background at depth_max -> sky; unlabelled at depth_max -> sky; car beyond max keeps its class
            [0, 0, 0, 0],         # background at 50 m, 998 m and unlabelled at 998.9 m (< 0.999 * 1000) stay 0; mystery is 0
            [5, 19, 0, 1]]        # merged "building,tree" -> building; car; unlabelled at 5 m 0; background at 1000 -> sky
    check("semantic: UE's sky rule (class 0 and depth >= 0.999 * depth_max -> sky), labelled stays",
          cls.tolist() == want, str(cls.tolist()))
    below = capture.class_plane(np.array([[2]], np.uint32), labels, by_name, np.array([[998.99]], np.float32), 1000.0, 1)
    edge = capture.class_plane(np.array([[2]], np.uint32), labels, by_name, np.array([[999.0]], np.float32), 1000.0, 1)
    check("sky threshold is float32(0.999 * depth_max) as UE's: 998.99 is not sky, 999.0 is",
          below[0, 0] == 0 and edge[0, 0] == 1, f"{below[0, 0]} {edge[0, 0]}")


# ---------------------------------------------------------------- 4. guides
def test_guides() -> None:
    n = np.zeros((2, 3, 4), np.float32)
    n[0, 0, :3] = (0, 1, 0)
    n[0, 1, :3] = (1, 0, 0)
    n[0, 2, :3] = (0, 0, -1)
    n[1, 0, :3] = (0, 0, 0)
    n[1, 1, :3] = (-1, -1, -1)
    n[1, 2, :3] = (np.nan, 0.5, 2.0)
    out = capture.normal_plane(n)
    rows = out.reshape(-1, 4).tolist()
    check("normal plane: 0.5 + 0.5 n as rgba8, alpha 255 (up -> 128,255,128; zero -> 128)",
          rows[0] == [128, 255, 128, 255] and rows[1] == [255, 128, 128, 255] and rows[2] == [128, 128, 0, 255]
          and rows[3] == [128, 128, 128, 255] and rows[4] == [0, 0, 0, 255], str(rows))
    check("normal plane: NaN reads 0 and out-of-range clamps", rows[5] == [128, 191, 255, 255], str(rows[5]))
    big = capture.normal_plane(np.zeros((2500, 8, 3), np.float32), rows=1024)
    check("normal plane converts in row bands (3 bands) without changing a value",
          big.shape == (2500, 8, 4) and set(np.unique(big[..., :3]).tolist()) == {128} and bool((big[..., 3] == 255).all()))
    a = np.full((2, 2, 4), 7, np.uint8)
    a[0, 0] = (10, 20, 30, 0)
    alb = capture.albedo_plane(a)
    check("albedo plane: base colour as rgba8 with alpha forced to 255",
          alb.dtype == np.uint8 and alb[0, 0].tolist() == [10, 20, 30, 255] and alb[1, 1].tolist() == [7, 7, 7, 255])
    f = capture.albedo_plane(np.full((1, 1, 3), 0.5, np.float32))
    check("albedo plane accepts a float colour", f[0, 0].tolist() == [128, 128, 128, 255], str(f[0, 0].tolist()))
    half = np.zeros((2, 3, 4), np.uint8)
    half[0, 0], half[0, 1], half[0, 2] = (10, 0, 0, 9), (20, 0, 0, 9), (30, 0, 0, 9)
    half[1, 0], half[1, 1], half[1, 2] = (40, 0, 0, 9), (50, 0, 0, 9), (60, 0, 0, 9)
    up = capture.albedo_plane(half, (4, 6))
    check("albedo plane: Kit's half-resolution AOV is resampled (nearest) to the capture size",
          up.shape == (4, 6, 4) and up[0, 0, 0] == 10 and up[1, 1, 0] == 10 and up[0, 2, 0] == 20 and up[3, 5, 0] == 60
          and bool((up[..., 3] == 255).all()) and set(np.unique(up[..., 0]).tolist()) == {10, 20, 30, 40, 50, 60},
          str(up[..., 0].tolist()))
    odd = capture.albedo_plane(np.full((180, 320, 4), 7, np.uint8), (360, 640))
    check("albedo plane: 320x180 -> 640x360", odd.shape == (360, 640, 4) and int(odd[359, 639, 0]) == 7)
    check("a bad guide shape raises", raises(lambda: capture.albedo_plane(np.zeros((2, 2))), ValueError)
          and raises(lambda: capture.normal_plane(np.zeros((2, 2, 2))), ValueError))


# ---------------------------------------------------------------- 4b. GPU headroom (rows 2/41)
def test_gpu_guard() -> None:
    total = 24576.0
    # measured states (check_outputs_parity.py, RTX 3090): a 4096x4096 product alive = 15,976 MiB used
    free = total - 15976.0
    cur = 4096 * 4096
    why = capture.gpu_headroom_error(6144, 6144, free, cur)
    check("GPU guard: 6144x6144 (the size that killed Kit with VK_ERROR_OUT_OF_DEVICE_MEMORY) is refused",
          why is not None and "VK_ERROR_OUT_OF_DEVICE_MEMORY" in why and "6144x6144" in why, str(why))
    check("GPU guard: 8192x8192 is refused", capture.gpu_headroom_error(8192, 8192, free, cur) is not None)
    check("GPU guard: 5120x5120 is allowed from the 4096x4096 state", capture.gpu_headroom_error(5120, 5120, free, cur) is None)
    check("GPU guard: 4096x4096 from the 1920x1080 state (10,271 MiB used) and 3840x2160 are allowed",
          capture.gpu_headroom_error(4096, 4096, total - 10271.0, 1920 * 1080) is None
          and capture.gpu_headroom_error(3840, 2160, total - 10271.0, 1920 * 1080) is None)
    check("GPU guard: unknown free memory refuses only above 3840x2160", capture.gpu_headroom_error(8192, 8192, None) is not None
          and capture.gpu_headroom_error(3840, 2160, None) is None)
    check("GPU guard: the largest size it admits from the 4096x4096 state is about 5.5K x 5.5K",
          capture.gpu_headroom_error(5400, 5400, free, cur) is None and capture.gpu_headroom_error(5800, 5800, free, cur) is not None)
    real_free, real_run = capture.gpu_free_mib, subprocess.run
    seen: list = []
    capture.gpu_free_mib = lambda index=None: (seen.append(index), free)[1]
    try:
        cap = HostCapturer(gpu_index=1)
        cap.rp, cap.width, cap.height = object(), 4096, 4096
        refused = raises(lambda: cap._check_gpu_headroom(8192, 8192), RuntimeError)
        released = cap.rp is None                # a new size releases the old product first (no credit for it)
        cap.rp, cap.width, cap.height = object(), 4096, 4096
        same = cap._check_gpu_headroom(4096, 4096) is None
        cap.annotators = {"rgb": 1, "depth": 1, "semantic": 1}
        capture.gpu_free_mib = lambda index=None: 3000.0
        guides_refused = raises(lambda: cap._check_gpu_headroom(4096, 4096, ["instance", "albedo", "normal"]), RuntimeError)
        capture.gpu_free_mib = lambda index=None: total - 3000.0
        guides_ok = cap._check_gpu_headroom(4096, 4096, ["instance", "albedo", "normal"]) is None
        cap.annotators = {"rgb": 1, "depth": 1, "semantic": 1, "instance": 1, "albedo": 1, "normal": 1}
        capture.gpu_free_mib = lambda index=None: 10.0
        attached_skip = cap._check_gpu_headroom(4096, 4096, ["instance", "albedo", "normal"]) is None
        cap.rp = None
        capture.gpu_free_mib = lambda index=None: (seen.append(index), free)[1]
        small = cap._check_gpu_headroom(1280, 720) is None
    finally:
        capture.gpu_free_mib = real_free
    check("Capturer._check_gpu_headroom: refuses 8192x8192 with a RuntimeError (answered `internal`) after releasing the "
          "old product, never refuses the current size", refused and released and same and small)
    check("Capturer._check_gpu_headroom: annotators about to attach are costed (instance+albedo+normal on a 4096x4096 "
          "product: refused at 3 GiB free, allowed at 21.5 GiB, skipped when already attached) (review M1)",
          guides_refused and guides_ok and attached_skip)
    check("GPU guard: the Kit GPU index (--gpu) is the one queried", seen and all(i == 1 for i in seen), repr(seen))
    cmds: list = []

    class Done:
        stdout = "NVIDIA GeForce RTX 3090\n"

    subprocess.run = lambda cmd, **kw: (cmds.append(list(cmd)), Done())[1]
    try:
        named = capture.gpu_name(1)
        capture.gpu_free_mib(2)
        capture.gpu_free_mib(None)
    finally:
        subprocess.run = real_run
    check("nvidia-smi is asked for the selected GPU (--id=N) and the hello names it",
          named == "NVIDIA GeForce RTX 3090" and "--id=1" in cmds[0] and "--id=2" in cmds[1]
          and not any(a.startswith("--id") for a in cmds[2]), repr(cmds))
    old_path = os.environ.get("PATH", "")
    os.environ["PATH"] = ""
    try:
        missing = capture.gpu_free_mib(0), capture.gpu_name(0)
    finally:
        os.environ["PATH"] = old_path
    check("no nvidia-smi: free memory and name are None (no crash)", missing == (None, None), repr(missing))
    check("no nvidia-smi: a product above 3840x2160 is refused, one within it is not (review M1)",
          capture.gpu_headroom_error(4096, 4096, None) is not None
          and "nvidia-smi" in capture.gpu_headroom_error(8192, 8192, None)
          and capture.gpu_headroom_error(3840, 2160, None) is None)
    real_free = capture.gpu_free_mib
    pt_cap = HostCapturer()
    pt_cap.width, pt_cap.height = 1280, 720
    try:
        capture.gpu_free_mib = lambda index=None: 900.0
        pt_refused = raises(pt_cap._check_pt_headroom, RuntimeError)
        capture.gpu_free_mib = lambda index=None: 20000.0
        pt_ok = pt_cap._check_pt_headroom() is None
        capture.gpu_free_mib = lambda index=None: None
        pt_unknown = pt_cap._check_pt_headroom() is None
    finally:
        capture.gpu_free_mib = real_free
    check("path tracing keeps a margin: refused at 900 MiB free, allowed at 20 GiB and when unreadable",
          pt_refused and pt_ok and pt_unknown)
    rel = HostCapturer()
    rel.rp, rel.width, rel.height = object(), 4096, 4096
    rel._tile_product_at = time.monotonic()
    kept = not rel.release_idle_tile_product(5.0) and rel.rp is not None
    rel._tile_product_at = time.monotonic() - 6.0
    dropped = rel.release_idle_tile_product(5.0) and rel.rp is None and rel._tile_product_at is None
    rel.rp = object()
    ordinary = not rel.release_idle_tile_product(0.0)                 # no stamp: an ordinary product is never released
    check("review M2: an idle tile product is released after its grace, a fresh or ordinary one is kept",
          kept and dropped and ordinary)
    check("review minor 7: the hello's `gpu` is the host's name for the selected GPU and protocol.py reads no device",
          protocol.hello_params(gpu="NVIDIA GeForce RTX 3090")["gpu"] == "NVIDIA GeForce RTX 3090"
          and "gpu" not in protocol.hello_params() and not hasattr(protocol, "subprocess")
          and not hasattr(protocol, "detect_gpu"))
    check("a render.capture `tile_max_side` override is read only inside 64..4096",
          capture.request_tile_side(SimpleNamespace(raw={"tile_max_side": 640})) == 640
          and capture.request_tile_side(SimpleNamespace(raw={"tile_max_side": 32})) is None
          and capture.request_tile_side(SimpleNamespace(raw={"tile_max_side": 9999})) is None
          and capture.request_tile_side(SimpleNamespace(raw={})) is None)


# ---------------------------------------------------------------- 5. cut, warm, path tracer
def test_cut_warm_spp() -> None:
    q0 = [0.0, 0.0, 0.0, 1.0]

    def about_y(deg):
        h = math.radians(deg) / 2
        return [0.0, math.sin(h), 0.0, math.cos(h)]

    check("a camera never seen is a cut", capture.pose_jump(None, [0, 0, 0], q0))
    last = ([0.0, 0.0, 0.0], q0)
    check("2.9 m is not a cut, 3.1 m is",
          not capture.pose_jump(last, [2.9, 0, 0], q0) and capture.pose_jump(last, [0, 3.1, 0], q0))
    check("9 degrees is not a cut, 11 degrees is (either sign)",
          not capture.pose_jump(last, [0, 0, 0], about_y(9)) and capture.pose_jump(last, [0, 0, 0], about_y(11))
          and capture.pose_jump(last, [0, 0, 0], about_y(-11)))
    check("q and -q are the same rotation (not a cut)", not capture.pose_jump(last, [0, 0, 0], [0.0, 0.0, 0.0, -1.0]))
    table = [((16, 2, 0), 8), ((1, 2, 0), 0), ((0, 2, 0), 0), ((3, 2, 0), 1), ((16, 1, 0), 16), ((16, 2, 3), 5),
             ((16, 2, 9), 0), ((1, 1, 0), 1)]
    check("warm_steps(frames, rt_subframes, done): 16 frames at 2 -> 8 extra steps, the default 1 -> none",
          all(capture.warm_steps(*args) == want for args, want in table),
          ", ".join(f"{a}->{capture.warm_steps(*a)}" for a, _ in table))
    check("pt_spp_split: 1, 32, 33, 64, 4096 samples", [capture.pt_spp_split(s) for s in (1, 32, 33, 64, 4096)]
          == [(1, 1, 1), (32, 1, 32), (17, 2, 34), (32, 2, 64), (32, 128, 4096)],
          str([capture.pt_spp_split(s) for s in (1, 32, 33, 64, 4096)]))
    check("pt_spp_split never exceeds 4096 samples a capture and never needs more than 128 frames",
          capture.pt_spp_split(10 ** 6) == (32, 128, 4096))


# ---------------------------------------------------------------- 6. the handler with a fake render product
class FakeAnnotator:
    def __init__(self, fn):
        self.fn = fn

    def get_data(self):
        return self.fn()


class HostCapturer(capture.Capturer):
    """Capturer with the Kit calls replaced by a synthetic scene: top third sky (no hit), the rest ground at 20 m, a
    building block at 1500 m (class 0) and a car (class 19) at 8 m, at any size."""

    def __init__(self, **kw):
        super().__init__(log=lambda msg: None, **kw)
        self.steps: list[tuple] = []
        self.modes: list[str] = []
        self.opened: list[tuple] = []
        self.fail_open = False

    def _open_product(self, width, height, need_instance, guides):
        if self.fail_open:
            raise RuntimeError(f"cannot render a {width}x{height} product (GPU memory?): out of memory")
        first = self.rp is None or (width, height) != (self.width, self.height)
        self.width, self.height = width, height
        if first:
            self.rp = object()
            self.annotators = {
                "rgb": FakeAnnotator(self._rgb), "depth": FakeAnnotator(self._depth),
                "semantic": FakeAnnotator(self._semantic), "albedo": FakeAnnotator(self._albedo),
                "normal": FakeAnnotator(self._normal),
            }
        self.opened.append((width, height, first))
        return first

    def _apply_camera(self, cam, window=None):
        self.windows = getattr(self, "windows", [])
        if window is not None:
            self.windows.append(window)
        return cam["near"], cam["far"], cam["fov_y"], cam["aspect"], 20.0

    def _step(self, rt_subframes=None, frames=None):
        rt = self.rt_subframes if rt_subframes is None else int(rt_subframes)
        self.steps.append((rt, frames, self.modes[-1] if self.modes else "raster"))
        self._frames += max(rt, int(frames or 0))

    def _enter_pathtrace(self, per_frame, total, denoise):
        self.modes.append("pathtrace")
        self.pt_args = (per_frame, total, denoise)

    def _leave_pathtrace(self):
        self.modes.append("raster")
        self._raster_dirty = True          # as Capturer._leave_pathtrace: the raster history is gone

    def _rows(self):
        h, w = self.height, self.width
        return np.arange(h)[:, None] * np.ones((1, w))

    def _rgb(self):
        out = np.full((self.height, self.width, 4), 60, np.uint8)
        out[..., 3] = 7
        return out

    def _depth(self):
        d = np.full((self.height, self.width), 20.0, np.float32)
        d[: self.height // 3] = np.inf
        d[self.height // 3: self.height // 3 + 2, : self.width // 2] = 1500.0
        d[-2:, :2] = 8.0
        return d

    def _semantic(self):
        ids = np.zeros((self.height, self.width), np.uint32)
        ids[: self.height // 3] = 1                                    # BACKGROUND over the no-hit sky
        ids[self.height // 3: self.height // 3 + 2, : self.width // 2] = 3   # UNLABELLED, 1500 m away
        ids[self.height // 3 + 2:] = 2                                 # road
        ids[-2:, :2] = 4                                               # car
        labels = {"1": {"class": "BACKGROUND"}, "2": {"class": "road"}, "3": {"class": "UNLABELLED"},
                  "4": {"class": "car"}}
        return {"data": ids, "info": {"idToLabels": labels}}

    def _albedo(self):
        out = np.zeros((self.height, self.width, 4), np.uint8)
        out[..., 0] = 200
        return out

    def _normal(self):
        out = np.zeros((self.height, self.width, 4), np.float32)
        out[..., 1] = 1.0
        return out


def request(**kw):
    d = {"capture": 11, "frame": 5, "sensors": [1], "outputs": ["rgb"], "width": 48, "height": 30, "fov": 90.0,
         "camera": {"pos": [0, 5, 0], "quat": [0, 0, 0, 1], "fov_y_deg": 60.0, "aspect": 1.6, "near": 0.1,
                    "far": 20000.0}}
    d.update(kw)
    return protocol.parse_capture(d)


def error_code(reply):
    err = reply.params.get("error")
    return err.get("code") if isinstance(err, dict) else None


def test_handler() -> None:
    cap = HostCapturer()
    r = cap(request(camera={}))
    check("row 15: a capture without a camera answers bad_request (not a render from the origin)",
          error_code(r) == "bad_request" and not r.blobs and not cap.steps, str(r.params.get("error")))
    r = cap(protocol.parse_capture({"capture": 12, "outputs": ["rgb"], "width": 48, "height": 30}))
    check("row 15: no `camera` key at all answers bad_request", error_code(r) == "bad_request", str(r.params.get("error")))
    r = cap(request(camera={"pos": [0, 0], "quat": [0, 0, 0, 1]}))
    check("row 15: a malformed camera answers bad_request, not internal", error_code(r) == "bad_request",
          str(r.params.get("error")))
    r = cap(request(camera={"pos": [0, float("nan"), 0], "quat": [0, 0, 0, 1]}))
    check("row 15: a non-finite camera answers bad_request", error_code(r) == "bad_request")
    r = cap(request(outputs=["rgb", "mystery"]))
    check("an unknown output still answers unsupported_output", error_code(r) == "unsupported_output"
          and "mystery" in r.params["error"]["message"], str(r.params.get("error")))
    check("the error result carries capture and frame", r.params["capture"] == 11 and r.params["frame"] == 5)

    # a full raster capture: rgb + depth + semantic + both guides
    cap = HostCapturer()
    outs = ["rgb", "depth", "semantic", "albedo", "normal"]
    r = cap(request(outputs=outs))
    p = r.params
    t = p["timing"]
    check("raster capture answers every plane in outputs order", error_code(r) is None and len(r.blobs) == 5
          and p["outputs"] == outs and p["width"] == 48 and p["height"] == 30)
    n = 48 * 30
    check("blob sizes: rgba8 4n, depth 4n, class n, albedo 4n, normal 4n",
          [len(b) for b in r.blobs] == [4 * n, 4 * n, n, 4 * n, 4 * n], str([len(b) for b in r.blobs]))
    depth = np.frombuffer(r.blobs[1], "<f4").reshape(30, 48)
    sem = np.frombuffer(r.blobs[2], np.uint8).reshape(30, 48)
    check("row 31: depth_max is min(far, 1000) = 1000 and no depth value exceeds it",
          p["depth_max"] == 1000.0 and float(depth.max()) == 1000.0 and float(depth[15, 5]) == 20.0,
          f"depth_max {p['depth_max']} max {depth.max()}")
    sky_id = cap.sky_id
    check("row 32: the sky is class 1 over the no-hit rows and over class-0 geometry beyond 999 m; road/car keep theirs",
          int(sem[0, 0]) == sky_id and int(sem[10, 0]) == sky_id and int(sem[20, 20]) == cap.by_name["road"]
          and int(sem[29, 0]) == cap.by_name["car"], f"{sem[0, 0]} {sem[10, 0]} {sem[20, 20]} {sem[29, 0]}")
    alb = np.frombuffer(r.blobs[3], np.uint8).reshape(30, 48, 4)
    nrm = np.frombuffer(r.blobs[4], np.uint8).reshape(30, 48, 4)
    check("row 37: albedo is the base colour (alpha 255); normal (0,1,0) encodes 128,255,128,255",
          alb[3, 3].tolist() == [200, 0, 0, 255] and nrm[3, 3].tolist() == [128, 255, 128, 255],
          f"{alb[3, 3].tolist()} {nrm[3, 3].tolist()}")
    rgba = np.frombuffer(r.blobs[0], np.uint8).reshape(30, 48, 4)
    check("rgb alpha is forced to 255", bool((rgba[..., 3] == 255).all()) and rgba[0, 0, 0] == 60)
    ue = ("render_ms", "readback_ms", "renders", "rgb_ms", "semantic_ms", "depth_ms", "albedo_ms", "normal_ms", "total_ms")
    check("row 64: UE's timing keys are present next to the existing ones",
          all(k in t for k in ue) and all(k in t for k in ("step_ms", "read_ms", "read_ms_by", "convert_ms", "subframes",
                                                          "first", "fov_y_deg", "aspect", "focal_mm", "near", "far")),
          ", ".join(k for k in ue if k not in t) or "all present")
    check("row 64: renders counts the frames rendered (a new product and a cut: 7 warm steps + the read step, 2 frames each)",
          t["renders"] == 16 and t["total_ms"] >= 0.0, f"renders {t['renders']}")

    # depth_max is null without a depth output (UE) and only requested planes travel
    r = cap(request(outputs=["semantic"]))
    check("depth_max is null without a depth output; only the semantic plane travels",
          r.params["depth_max"] is None and len(r.blobs) == 1 and "depth_ms" in r.params["timing"]
          and "rgb_ms" not in r.params["timing"] and "render_ms" not in r.params["timing"], str(r.params["timing"].keys()))
    r = cap(request(outputs=["depth"], camera={"pos": [0, 5, 0], "quat": [0, 0, 0, 1], "fov_y_deg": 60, "far": 400}))
    check("far 400: depth_max 400", r.params["depth_max"] == 400.0
          and float(np.frombuffer(r.blobs[0], "<f4").max()) == 400.0)

    # sizes: clamped to 1..8192 like Unreal, and the result says what was rendered
    cap = HostCapturer()
    r = cap(request(outputs=["semantic"], width=9000, height=0))
    check("row 2/41: a side above 8192 is clamped to 8192 and 0 to 1 (UE), the result reports the rendered size "
          "(8192 wide is two 4096-wide tiles)",
          r.params["width"] == 8192 and r.params["height"] == 1 and cap.opened[-1][:2] == (4096, 1)
          and len(r.blobs[0]) == 8192 and r.params["timing"]["tiles"] == 2, f"{r.params['width']}x{r.params['height']}")
    r = cap(request(outputs=["depth", "semantic"], width=8192, height=64))
    check("row 2: 8192 wide is accepted (no size error)", error_code(r) is None and r.params["width"] == 8192)
    cap.fail_open = True
    try:
        cap(request(outputs=["rgb"]))
        check("a product the GPU cannot hold raises (the client answers internal)", False, "no exception")
    except RuntimeError as exc:
        check("a product the GPU cannot hold raises (the client answers internal)", "GPU memory" in str(exc), str(exc))

    # warm frames (row 65)
    cap = HostCapturer()
    r1 = cap(request(outputs=["rgb"]))
    t1 = r1.params["timing"]
    check("first capture of a group is a cut: 16 warm frames = 8 extra steps on a 2-frame step (the new product's first "
          "step is one of them in Kit)",
          t1["cut"] is True and t1["warm_frames"] == 16 and t1["warm_steps"] == 7 and t1["first"] is True,
          f"cut {t1['cut']} warm {t1['warm_frames']} steps {t1['warm_steps']}")
    n_steps = len(cap.steps)
    r2 = cap(request(outputs=["rgb"], frame=6))
    t2 = r2.params["timing"]
    check("the next capture at the same pose is no cut: 1 warm frame, no extra step, one step in all",
          t2["cut"] is False and t2["warm_frames"] == 1 and t2["warm_steps"] == 0 and len(cap.steps) - n_steps == 1,
          f"cut {t2['cut']} warm {t2['warm_frames']} steps {t2['warm_steps']} ran {len(cap.steps) - n_steps}")
    moved = {"pos": [4.0, 5, 0], "quat": [0, 0, 0, 1], "fov_y_deg": 60, "aspect": 1.6, "far": 20000}
    n_steps = len(cap.steps)
    r3 = cap(request(outputs=["rgb"], frame=7, camera=moved))
    t3 = r3.params["timing"]
    check("a 4 m move is a cut again: 16 warm frames, 8 extra steps", t3["cut"] is True and t3["warm_steps"] == 8
          and len(cap.steps) - n_steps == 9, f"{t3['warm_steps']} extra, ran {len(cap.steps) - n_steps}")
    n_steps = len(cap.steps)
    r4 = cap(request(outputs=["rgb"], frame=8, camera=moved, warm=3))
    t4 = r4.params["timing"]
    check("`warm: 3` is honoured: 3 frames = 1 extra step", t4["warm_frames"] == 3 and t4["warm_steps"] == 1
          and len(cap.steps) - n_steps == 2, f"{t4['warm_steps']} extra")
    n_steps = len(cap.steps)
    r5 = cap(request(outputs=["rgb"], frame=9, camera=moved, warm=0, burst=True))
    t5 = r5.params["timing"]
    check("`warm: 0` renders only the read step; `burst` is accepted and echoed", t5["warm_steps"] == 0
          and len(cap.steps) - n_steps == 1 and t5["burst"] is True)
    n_steps = len(cap.steps)
    cap(request(outputs=["depth"], frame=10, camera={**moved, "pos": [90.0, 5, 0]}))
    check("a capture without rgb never warms (UE renders warm frames for the RGB camera only)",
          len(cap.steps) - n_steps == 1)
    n_steps = len(cap.steps)
    r6 = cap(request(outputs=["depth"], frame=11, camera={**moved, "pos": [90.0, 5, 0]}, warm=5))
    check("review minor 4: `warm: 5` is honoured without rgb too (UE applies it to any capture): 2 extra steps",
          r6.params["timing"]["warm_frames"] == 5 and r6.params["timing"]["warm_steps"] == 2
          and len(cap.steps) - n_steps == 3, f"{r6.params['timing']['warm_steps']} extra, ran {len(cap.steps) - n_steps}")
    cap2 = HostCapturer()
    cap2(request(outputs=["rgb"], sensors=[1]))
    r = cap2(request(outputs=["rgb"], sensors=[2]))
    check("each sensor group has its own last pose (a second group's first capture is a cut)",
          r.params["timing"]["cut"] is True)
    r = cap2(request(outputs=["rgb"], sensors=[1], width=64, height=32))
    check("a size change is a new group key too", r.params["timing"]["cut"] is True)

    # path trace (row 40)
    cap = HostCapturer()
    r = cap(request(outputs=["rgb", "depth", "semantic"], mode="pathtrace", spp=64, denoise=False))
    t = r.params["timing"]
    modes_of_steps = [s[2] for s in cap.steps]
    check("pathtrace: the RGB comes from a path-traced step after the raster step; the mode is put back",
          modes_of_steps == ["raster", "pathtrace"] and cap.modes == ["pathtrace", "raster"]
          and cap.steps[-1][:2] == (1, 2), f"{cap.steps} {cap.modes}")
    check("pathtrace: spp 64 = 2 frames of 32 samples, denoise off is passed on, and spp is reported",
          cap.pt_args == (32, 64, False) and t["spp"] == 64 and t["spp_rendered"] == 64 and t["pt_frames"] == 2
          and t["denoise"] is False and t["render_mode"] == "pathtrace", str({k: t[k] for k in t if k.startswith(('spp', 'pt', 'denoise'))}))
    check("pathtrace: depth/semantic still come from the raster pass (depth_max 1000)",
          len(r.blobs) == 3 and r.params["depth_max"] == 1000.0 and "pt_ms" in t and "render_ms" in t and "renders" in t)
    cap = HostCapturer()
    cap(request(outputs=["rgb"], sensors=[7]))
    cap(request(outputs=["rgb"], sensors=[7], frame=6))
    r = cap(request(outputs=["rgb", "depth"], sensors=[8], mode="pathtrace", spp=8))
    check("a depth capture after a path-traced one does not consume the raster cut", cap._raster_dirty is True)
    r = cap(request(outputs=["rgb"], sensors=[7], frame=7))
    check("the first raster RGB capture after a path-traced one is a cut (16 warm frames), the next is not",
          r.params["timing"]["cut"] is True and r.params["timing"]["warm_frames"] == 16
          and cap(request(outputs=["rgb"], sensors=[7], frame=8)).params["timing"]["cut"] is False)
    cap = HostCapturer()
    r = cap(request(outputs=["rgb"], mode="pathtrace", spp=4096))
    t = r.params["timing"]
    check("pathtrace rgb alone: no raster step, 128 frames of 32 samples, denoise defaults on",
          [s[2] for s in cap.steps] == ["pathtrace"] and cap.pt_args == (32, 4096, True) and t["spp"] == 4096
          and t["pt_frames"] == 128 and t["renders"] == 128 and t["denoise"] is True,
          f"{cap.steps} {cap.pt_args} {t['renders']}")
    cap = HostCapturer()
    r = cap(request(outputs=["depth"], mode="pathtrace", spp=64))
    check("a pathtrace request without an rgb output renders raster only", [s[2] for s in cap.steps] == ["raster"]
          and r.params["timing"]["render_mode"] == "raster" and cap.modes == [])
    cap = HostCapturer()
    r = cap(request(outputs=["rgb"], mode="raster", spp=64))
    check("mode other than pathtrace is raster", cap.modes == [] and r.params["timing"]["render_mode"] == "raster")


# ---------------------------------------------------------------- 6b. tiled capture (rows 2/41)
def test_tiles() -> None:
    check("tile_grid: sides up to 4096 are one product", capture.tile_grid(4096, 4096) is None
          and capture.tile_grid(3840, 2160) is None and capture.tile_grid(1, 1) is None)
    g = capture.tile_grid(8192, 8192)
    check("tile_grid: 8192x8192 is 2x2 tiles of 4096x4096 covering the frame once",
          g is not None and g[:2] == (4096, 4096) and [t[:2] for t in g[2]] == [(0, 0), (4096, 0), (0, 4096), (4096, 4096)]
          and all(t[2:] == (4096, 4096) for t in g[2]), str(g))
    g = capture.tile_grid(8192, 16)
    check("tile_grid: 8192x16 is 2x1 tiles of 4096x16", g[:2] == (4096, 16) and len(g[2]) == 2, str(g))
    g = capture.tile_grid(5000, 3001)
    check("tile_grid: 5000x3001 is 2x1 tiles of 2500x3001", g[:2] == (2500, 3001) and len(g[2]) == 2)
    for (w, h, side) in ((8192, 8192, 4096), (5000, 3001, 4096), (150, 96, 64), (131, 77, 40), (8192, 1, 4096)):
        g = capture.tile_grid(w, h, side)
        cover = np.zeros((h, w), np.int32)
        for (x0, y0, vw, vh) in g[2]:
            cover[y0:y0 + vh, x0:x0 + vw] += 1
        check(f"tile_grid {w}x{h} (max {side}): tiles <= {side} a side, every pixel covered exactly once",
              g[0] <= side and g[1] <= side and bool((cover == 1).all()), f"{len(g[2])} tiles of {g[0]}x{g[1]}")

    # the frustum: reproject every tile pixel centre to the full frame's film plane (mm); must agree to < 1e-6
    cam = {"fov_y": 58.7155, "aspect": 5000 / 3001, "near": 0.4, "far": 20000.0}
    worst = 0.0
    for (w, h, side) in ((5000, 3001, 2600), (150, 96, 64), (131, 77, 40), (1000, 1000, 333)):
        cam["aspect"] = w / h
        full = capture.camera_projection(cam, w, h)
        tw, th, tiles = capture.tile_grid(w, h, side)
        for (x0, y0, vw, vh) in tiles:
            proj = capture.camera_projection(cam, w, h, (x0, y0, tw, th))
            v, u = np.mgrid[0:th, 0:tw]
            u, v = u + 0.5, v + 0.5
            fx, fy = capture.tile_film_xy(proj, tw, th, u, v)
            Fx, Fy = capture.full_film_xy(w, h, x0 + u, y0 + v)
            worst = max(worst, float(np.abs(fx - Fx).max()), float(np.abs(fy - Fy).max()))
            assert proj["focal"] == full["focal"]
    check("tile frustum: tile pixel centres reproject to the full-frame pixel centres (film mm) to < 1e-6",
          worst < 1e-6, f"worst {worst:.3e} mm over 4 frame sizes, every tile pixel")
    cam["aspect"] = 8192 / 8192
    full = capture.camera_projection(cam, 8192, 8192)
    t = capture.camera_projection(cam, 8192, 8192, (4096, 0, 4096, 4096))
    check("tile frustum: same focal length, half the aperture, square pixels; the right-top tile's window sits right and "
          "up of the centre", t["focal"] == full["focal"] and abs(t["h_ap"] - full["h_ap"] / 2) < 1e-12
          and abs(t["v_ap"] - t["h_ap"]) < 1e-12 and t["h_off"] > 0 and t["v_off"] > 0,
          f"h_ap {t['h_ap']:.4f} v_ap {t['v_ap']:.4f} h_off {t['h_off']:.4f} v_off {t['v_off']:.4f}")
    # a ray through a tile pixel is the ray of the full frame's pixel: direction (film x, film y, -focal), same camera
    pj = capture.camera_projection(cam, 8192, 8192, (0, 4096, 4096, 4096))
    fx, fy = capture.tile_film_xy(pj, 4096, 4096, 10.5, 20.5)
    Fx, Fy = capture.full_film_xy(8192, 8192, 10.5, 4096 + 20.5)
    check("tile frustum: a ray through the lower-left tile's pixel (10,20) is the full frame's pixel (10, 4116)",
          abs(float(fx - Fx)) < 1e-9 and abs(float(fy - Fy)) < 1e-9)

    full = np.zeros((7, 9), np.int32)
    n = 0
    for (x0, y0, w, h) in capture.tile_grid(9, 7, 4)[2]:
        n += 1
        capture.paste_tile(full, np.full((4, 5), n, np.int32), x0, y0)
    check("paste_tile writes each tile's valid part once and drops what is past the edge",
          n == 6 and full[0, 0] == 1 and full[0, 8] == 3 and full[6, 0] == 4 and full[6, 8] == 6 and int((full == 0).sum()) == 0,
          str(full.tolist()))


class TiledHost(HostCapturer):
    """A synthetic scene defined in GLOBAL pixel coordinates, read back through whatever tile window is current."""

    W, H = 150, 96

    def _grid(self):
        W, H, x0, y0, tw, th = self.windows[-1]
        v, u = np.mgrid[0:th, 0:tw]
        return u + x0, v + y0

    def _depth(self):
        X, Y = self._grid()
        d = (5.0 + 0.01 * X + 0.02 * Y).astype(np.float32)
        d[Y < 20] = np.inf
        return d

    def _semantic(self):
        X, Y = self._grid()
        ids = (1 + (X // 30) % 3).astype(np.uint32)
        labels = {"1": {"class": "road"}, "2": {"class": "building"}, "3": {"class": "BACKGROUND"}}
        return {"data": ids, "info": {"idToLabels": labels}}

    def _albedo(self):
        W, H, x0, y0, tw, th = self.windows[-1]
        v, u = np.mgrid[0:th // 2, 0:tw // 2]
        out = np.zeros((th // 2, tw // 2, 4), np.uint8)
        out[..., 0] = ((x0 // 2 + u) * 7 + (y0 // 2 + v) * 3) % 251
        out[..., 1] = 9
        return out

    def _normal(self):
        X, Y = self._grid()
        out = np.zeros(X.shape + (4,), np.float32)
        out[..., 0], out[..., 1], out[..., 2] = np.sin(X * 0.1), np.cos(Y * 0.1) * 0.5, np.sin(X * 0.1 + Y * 0.07)
        return out

    def _instance(self):
        X, Y = self._grid()
        uid = np.zeros(X.shape, np.uint32)
        uid[(X >= 40) & (X < 70) & (Y >= 10) & (Y < 30)] = 11              # crosses the first tile border (x = 50)
        uid[(X >= 120) & (X < 140) & (Y >= 60) & (Y < 80)] = 12            # inside one tile
        uid[(X >= 95) & (X < 105) & (Y >= 40) & (Y < 56)] = 13             # a 4-tile corner is at (100, 48)
        return {"data": uid, "info": {"idToLabels": {"11": "/Sim/Cars/a", "12": "/Sim/Cars/b", "13": "/Sim/Cars/c"}}}

    def _open_product(self, width, height, need_instance, guides):
        first = super()._open_product(width, height, need_instance, guides)
        self.annotators["instance"] = FakeAnnotator(self._instance)
        return first


def test_tiled_handler() -> None:
    saved = capture.TILE_MAX_SIDE
    capture.TILE_MAX_SIDE = 64
    try:
        cap = TiledHost()
        cap.instance_readout = "legacy"
        for label, key, cls in ((1, "veh:car:api1", "car"), (2, "veh:car:api2", "car"), (3, "veh:car:api3", "car")):
            actor = capture.labels_mod.Actor(
                actor_id=label, key=key, label=label, class_id=19, class_name=cls, kind="car", pos=(0.0, 0.0, 0.0),
                quat=(0.0, 0.0, 0.0, 1.0), dims=(2.0, 1.5, 4.0), speed=0.0, moving=False, root="/Sim/Cars/" + "abc"[label - 1])
            cap.labels.by_label[label] = actor
            cap.labels.roots[actor.root] = actor
        W, H = TiledHost.W, TiledHost.H
        outs = ["depth", "semantic", "albedo", "normal", "instance", "labels"]
        r = cap(request(outputs=outs, width=W, height=H, sensors=[5]))
        t = r.params["timing"]
        check("tiled capture: 150x96 at max side 64 is 3x2 tiles of 50x48 answered as one capture",
              r.params.get("error") is None and t["tiled"] is True and t["tiles"] == 6 and t["tile_size"] == [50, 48]
              and r.params["width"] == W and r.params["height"] == H and cap.opened[-1][:2] == (50, 48),
              f"{r.params.get('error') or ''} {t.get('tiles')} tiles {t.get('tile_size')}")
        check("tiled capture: the tile windows are the grid's (same tiles the frustum math was checked for)",
              cap.windows == [(W, H, x0, y0, 50, 48) for (x0, y0, vw, vh) in capture.tile_grid(W, H)[2]], str(cap.windows[:3]))
        Y, X = np.mgrid[0:H, 0:W]
        want_depth, dmax = capture.depth_plane((5.0 + 0.01 * X + 0.02 * Y).astype(np.float32) * np.where(Y < 20, np.inf, 1), 20000.0)
        outs_blob = [o for o in r.params["outputs"] if o != "labels"]
        blob = {o: r.blobs[i] for i, o in enumerate(outs_blob)}
        depth = np.frombuffer(blob["depth"], "<f4").reshape(H, W)
        check("tiled capture: the stitched depth equals the global depth plane exactly (planar depth, no seams), depth_max 1000",
              np.array_equal(depth, want_depth) and r.params["depth_max"] == 1000.0, f"max |diff| {np.abs(depth - want_depth).max()}")
        ids = (1 + (X // 30) % 3).astype(np.uint32)
        want_sem = capture.class_plane(ids, {"1": {"class": "road"}, "2": {"class": "building"}, "3": {"class": "BACKGROUND"}},
                                       cap.by_name, want_depth, dmax, cap.sky_id)
        sem = np.frombuffer(blob["semantic"], np.uint8).reshape(H, W)
        check("tiled capture: the stitched semantic plane equals the global one (sky rule included) and has several classes",
              np.array_equal(sem, want_sem) and len(np.unique(sem)) >= 3, f"classes {np.unique(sem).tolist()}")
        want_alb = np.zeros((H, W, 4), np.uint8)
        want_alb[..., 0] = ((X // 2) * 7 + (Y // 2) * 3) % 251
        want_alb[..., 1], want_alb[..., 3] = 9, 255
        alb = np.frombuffer(blob["albedo"], np.uint8).reshape(H, W, 4)
        check("tiled capture: the stitched albedo (half-resolution tiles, upsampled) equals the global albedo",
              np.array_equal(alb, want_alb), f"{int((alb != want_alb).sum())} differing values")
        nrm_src = np.zeros((H, W, 4), np.float32)
        nrm_src[..., 0], nrm_src[..., 1], nrm_src[..., 2] = np.sin(X * 0.1), np.cos(Y * 0.1) * 0.5, np.sin(X * 0.1 + Y * 0.07)
        nrm = np.frombuffer(blob["normal"], np.uint8).reshape(H, W, 4)
        check("tiled capture: the stitched normal plane equals the global one", np.array_equal(nrm, capture.normal_plane(nrm_src)))
        inst = np.frombuffer(blob["instance"], np.uint8).reshape(H, W, 4)
        code = inst[..., 0].astype(np.uint32) | (inst[..., 1].astype(np.uint32) << 8) | (inst[..., 2].astype(np.uint32) << 16)
        got_ids = protocol.id_for_code(code)
        want_ids = np.zeros((H, W), np.uint32)
        want_ids[10:30, 40:70], want_ids[60:80, 120:140], want_ids[40:56, 95:105] = 1, 2, 3
        check("tiled capture: the stitched instance plane equals the global one", np.array_equal(got_ids, want_ids))
        rows = {row["id"]: row for row in r.params["labels"]["instances"]}
        check("labels: an instance crossing a tile border is ONE row: area summed over the tiles, one box over their union",
              set(rows) == {1, 2, 3} and rows[1]["area"] == 600 and rows[1]["bbox"] == [40, 10, 30, 20],
              str({k: (v["area"], v["bbox"]) for k, v in rows.items()}))
        check("labels: an instance inside one tile and one at a 4-tile corner are right too",
              rows[2]["area"] == 400 and rows[2]["bbox"] == [120, 60, 20, 20]
              and rows[3]["area"] == 160 and rows[3]["bbox"] == [95, 40, 10, 16],
              f"{rows[2]['area']} {rows[2]['bbox']} / {rows[3]['area']} {rows[3]['bbox']}")
        check("labels: the camera block is the full frame's (aspect 150/96, K for 96 rows)",
              abs(r.params["labels"]["camera"]["aspect"] - W / H) < 1e-5 and r.params["labels"]["counts"]["instances"] == 3
              and t["instance_px"] == 600 + 400 + 160, str(r.params["labels"]["camera"]["aspect"]))
        r = cap(request(outputs=["rgb", "depth"], width=W, height=H))
        check("tiled capture with rgb answers bad_request (an RGB camera renders at the server's --res)",
              error_code(r) == "bad_request", str(r.params.get("error")))
        r = cap(request(outputs=["depth"], width=60, height=40))
        check("a capture within the tile size is one product again", r.params["timing"].get("tiled") is None
              and cap.opened[-1][:2] == (60, 40))
    finally:
        capture.TILE_MAX_SIDE = saved


# ---------------------------------------------------------------- 7. the real core: bridge.js spawnSensor
class RecordingHandler:
    """A renderer handler that records every render.capture it is asked for and answers with solid planes."""

    def __init__(self) -> None:
        self.requests: list = []
        self.hello = threading.Event()
        self.stub = SolidCapture()

    def on_hello(self, hello) -> None:
        self.hello.set()

    def on_capture(self, request):
        self.requests.append(request)
        return self.stub(request)


def port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def test_seam_verdict() -> None:
    """The 4096x4096 seam check's verdict (check_outputs_parity.guide_seam / depth_seam) on synthetic captures: a tiled capture
    with one tile globally off must FAIL, as must a seam; render noise alone and a tile-sized no-op must pass."""
    import check_outputs_parity as cop

    n = 512
    rng = np.random.default_rng(7)
    yy, xx = np.mgrid[0:n, 0:n]
    base = 96 + 60 * np.sin(xx / 9.0) * np.cos(yy / 13.0) + rng.random((n, n)) * 50.0       # a textured image: a shift shows
    albedo = np.stack([base, base * 0.8, base * 0.6], axis=-1)

    def noisy(img, sigma):
        return np.clip(img + rng.normal(0.0, sigma, img.shape), 0, 255).astype(np.uint8)

    band, ring = cop.seam_masks(n)
    check("seam masks: the band is 4 px each side of both borders, the ring 8..40 px from them, disjoint",
          band.sum() == 2 * 8 * n - 64 and not (band & ring).any() and ring.any() and not band[0, 0] and band[n // 2, 0])
    whole, whole2 = noisy(albedo, 2.0), noisy(albedo, 2.0)
    same = noisy(albedo, 2.0)
    res = cop.guide_seam(whole, same, whole2, band, ring)
    check("seam verdict: a tiled capture that differs from the untiled one like a second untiled capture does passes", res["ok"], str(res))
    off = same.astype(np.int16)
    off[n // 2:, n // 2:] += 14                                   # one whole tile off by an exposure step
    res = cop.guide_seam(whole, np.clip(off, 0, 255).astype(np.uint8), whole2, band, ring)
    check("seam verdict: one tile off by 14 levels FAILS (band and ring rise together; the old band-or-ring bar passed it)",
          not res["ok"] and res["band"] <= 1.5 * res["ring"] + 0.5 and not res["global_ok"], str(res))
    shifted = same.copy()
    shifted[n // 2:, n // 2:] = np.roll(same, 1, axis=1)[n // 2:, n // 2:]      # one tile shifted by a pixel
    res = cop.guide_seam(whole, shifted, whole2, band, ring)
    check("seam verdict: one tile shifted by 1 px FAILS", not res["ok"], str(res))
    tile_off = np.clip(same.astype(np.int16) + 30, 0, 255).astype(np.uint8)       # every tile off: image-wide
    res = cop.guide_seam(whole, tile_off, whole2, band, ring)
    check("seam verdict: an image-wide offset FAILS", not res["ok"], str(res))
    seam_only = same.astype(np.int16)
    seam_only[band] += 40                                         # a seam that exists only on the borders
    res = cop.guide_seam(whole, np.clip(seam_only, 0, 255).astype(np.uint8), whole2, band, ring)
    check("seam verdict: a seam only along the borders FAILS", not res["ok"] and not res["border_ok"] and res["global_ok"], str(res))
    res = cop.guide_seam(whole, same, None, band, ring)
    check("seam verdict: without the second untiled capture nothing is proven (FAIL, not a silent pass)", not res["ok"], str(res))

    depth = (20.0 + 5.0 * np.sin(xx / 31.0) + 3.0 * np.cos(yy / 17.0)).astype(np.float32)
    d_whole, d_floor = depth.copy(), depth.copy()
    d_floor[rng.random((n, n)) < 0.015] *= 1.2                    # 1.5 % of pixels differ between two untiled renders
    d_tiled = depth.copy()
    d_tiled[rng.random((n, n)) < 0.017] *= 1.2
    res = cop.depth_seam(d_whole, d_tiled, d_floor, band, ring)
    check("depth seam verdict: render-to-render sized differences pass", res["ok"], str(res))
    d_off = depth.copy()
    d_off[n // 2:, n // 2:] *= 1.03                               # one tile 3 % too far
    res = cop.depth_seam(d_whole, d_off, d_floor, band, ring)
    check("depth seam verdict: one tile 3 % off FAILS", not res["ok"] and not res["global_ok"], str(res))
    d_seam = depth.copy()
    d_seam[band] *= 1.05
    res = cop.depth_seam(d_whole, d_seam, d_floor, band, ring)
    check("depth seam verdict: a seam only along the borders FAILS", not res["ok"] and not res["border_ok"], str(res))


def test_bridge(port: int) -> None:
    if shutil.which("node") is None or not (REPO / "core/serve.mjs").exists():
        check("bridge.js forwards render_mode / samples_per_pixel (needs node and core/serve.mjs)", True, "SKIPPED")
        return
    if port_open("127.0.0.1", port):
        check("bridge.js forwards render_mode / samples_per_pixel", False, f"port {port} is already in use")
        return
    import spatialtwin

    log_path = Path(tempfile.mkstemp(prefix="valdrada-core-", suffix=".log")[1])
    logf = open(log_path, "w")
    env = os.environ.copy()
    env.pop("DISPLAY", None)
    cmd = ["node", str(REPO / "core/serve.mjs"), "--port", str(port), "--host", "127.0.0.1",
           "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
    proc = subprocess.Popen(cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    api = None
    renderer = None
    try:
        deadline = time.monotonic() + 240.0
        world = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                check("bridge.js: the core started", False, f"exited {proc.returncode}: {log_path.read_text()[-600:]}")
                return
            try:
                api = spatialtwin.Client("127.0.0.1", port, timeout=3.0)
                api.set_timeout(600.0)
                world = api.get_world()
                break
            except (ConnectionError, TimeoutError, OSError, spatialtwin.SpatialTwinError):
                if api is not None:
                    api.close()
                    api = None
                time.sleep(1.0)
        if world is None:
            check("bridge.js: the core started", False, "never became ready")
            return
        handler = RecordingHandler()
        renderer = RendererClient("127.0.0.1", port, handlers=handler, outputs=["rgb", "depth", "semantic"],
                                  renderer="outputs-host-test", version="check-outputs-host")
        renderer.start()
        if not handler.hello.wait(timeout=30.0):
            check("bridge.js: the renderer attached", False, "no hello answer")
            return
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        lib = world.get_blueprint_library()      # (a library blueprint keeps the attributes set on it: the cases run in this order)
        spectator = world.get_spectator()

        def one(**attrs):
            bp = lib.find("sensor.camera.rgb")
            for k, v in attrs.items():
                bp.set_attribute(k, v)
            cam = world.spawn_actor(bp, spatialtwin.Transform(), attach_to=spectator)
            sink = []
            cam.listen(sink.append)
            handler.requests.clear()
            try:
                world.tick()
            finally:
                cam.stop()
                cam.destroy()
            rgb = [r for r in handler.requests if "rgb" in r.outputs]
            return rgb[-1] if rgb else None, bp

        req, _ = one()
        check("a default RGB camera sends no mode (raster)", req is not None and req.mode is None,
              f"mode={getattr(req, 'mode', '-')}")
        req, _ = one(render_mode="pathtrace")
        check("render_mode='pathtrace' without a sample count sends the blueprint's 64", req is not None
              and req.mode == "pathtrace" and req.spp == 64, f"spp={getattr(req, 'spp', '-')}")
        req, _ = one(render_mode="pathtrace", samples_per_pixel=7)
        check("render_mode='pathtrace' + samples_per_pixel=7 reach the renderer as mode / spp (F5)",
              req is not None and req.mode == "pathtrace" and req.spp == 7, f"mode={getattr(req, 'mode', '-')} spp={getattr(req, 'spp', '-')}")
        req, _ = one(render_mode="pathtrace", samples_per_pixel=100000)
        check("samples_per_pixel above 4096 is clamped to 4096", req is not None and req.spp == 4096,
              f"spp={getattr(req, 'spp', '-')}")
        req, _ = one(render_mode="raster", samples_per_pixel=32)
        check("render_mode='raster' stays raster whatever samples_per_pixel is", req is not None and req.mode is None)
        req, _ = one(render_mode="neon")
        check("an unknown render_mode is raster", req is not None and req.mode is None)
    finally:
        if renderer is not None:
            try:
                renderer.stop()
            except Exception:                                       # noqa: BLE001
                pass
        if api is not None:
            api.close()
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                proc.wait(timeout=10)
            except Exception:                                       # noqa: BLE001
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:                                   # noqa: BLE001
                    pass
        logf.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2350)
    ap.add_argument("--no-core", action="store_true", help="skip the real-core bridge.js test")
    args = ap.parse_args(argv)
    for name, fn in (("protocol", test_protocol), ("camera", test_camera), ("depth and sky", test_depth_sky),
                     ("guides", test_guides), ("cut, warm, spp", test_cut_warm_spp), ("handler", test_handler),
                     ("tiles", test_tiles), ("tiled handler", test_tiled_handler), ("GPU headroom", test_gpu_guard),
                     ("seam verdict", test_seam_verdict)):
        print(f"\n== {name} ==")
        fn()
    if not args.no_core:
        print("\n== bridge.js against the real core ==")
        test_bridge(args.port)
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)} passed / {len(failed)} failed")
    for name, _, detail in failed:
        print(f"  FAILED: {name} — {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
