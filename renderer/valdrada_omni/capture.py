"""The capture half of the renderer: one cached camera, one render product, one Replicator step per render.capture.

Runs inside Kit only (`omni`, `pxr` imported inside the class methods; numpy at module level). The camera pose comes
from the capture's `camera` block, already in this stage's frame (metres, x east, y up, z south); USD cameras look
down -Z with +Y up like the protocol's three.js camera, so the quaternion applies as it is. `fov_y_deg` + `aspect`
become a focal length over a fixed horizontal aperture (S1 measured that RTX 4.5 uses the horizontal aperture and the
render product's aspect for the projection, and that square pixels, i.e. fy = fx, reproduce it).

One render product is kept at the requested size and only re-created when the size changes; the conversion to the
protocol planes is `rgba8`, `class_u8`, `instance_rgba8` and `<f4` depth, rows top to bottom. `depth_max` is
`min(far, 1000 m)` as Unreal's (UECapture.cpp:263-285) and the semantic plane follows its sky rule (UECapture.cpp:361-379):
class 0 and depth >= 0.999 * depth_max is sky. The instance plane and labels come from Replicator's
`instance_id_segmentation_fast` annotator (the GPU-reduction form of `instance_id_segmentation`) on the same product
(labels.py); it is attached lazily, the first time a capture asks for `instance` or `labels`, so an RGB-only run keeps
M0's cost.

Like Unreal this renderer also serves `albedo` and `normal` without announcing them, the guides of a denoiser run
outside the renderer (UECapture.cpp:50-56,160-173): Replicator's `DiffuseAlbedo` and `normals` AOVs, attached lazily to
the same product; normals are the surfaces' world normals encoded `0.5 + 0.5 n`.

`mode: "pathtrace"` renders the RGB plane with Kit's RTX path tracer (`spp` samples, 1..4096, `denoise` the OptiX
denoiser) in place of the raster frame; every other plane of that capture still comes from a raster pass at the same
pose, as Unreal's guides do. A capture's sides are clamped to 1..8192 like Unreal's while the hello declares 3840 x 2160.
Errors answer with the protocol's codes: `bad_request` for a capture without a (valid) camera, `unsupported_output` for
an output this renderer does not draw, `internal` for anything the renderer fails at (a GPU out of memory included).
"""
from __future__ import annotations

import json
import math
import os
import time
from collections.abc import Mapping
from pathlib import Path

import numpy as np

from . import protocol
from . import labels as labels_mod
from .client import CaptureReply

SERVED = ("rgb", "semantic", "instance", "depth", "labels")     # what the hello announces
PLAIN = ("rgb", "depth")                                        # ... and with --no-labels
GUIDES = protocol.GUIDE_OUTPUTS                                  # served, not announced (as Unreal's)
GUIDE_ANNOTATORS = {"albedo": "DiffuseAlbedo", "normal": "normals"}
CLASSES_JSON = Path(__file__).resolve().parent.parent / "semantic_classes.json"

H_APERTURE = 20.955          # mm; S1's camera (fov_y 55 deg on 1280x720 gave fx = 691.55 px with it)
DEFAULT_SIZE = (1280, 720)
DEFAULT_NEAR = 0.1
DEFAULT_FAR = 20000.0

# Debug-only: serve the previous capture's depth buffer instead of the current one, so check_step0's negative
# control can prove its classifier reports a lag (set inside the Kit host as VALDADA_DEBUG_STALE_DEPTH=1).
STALE_DEPTH_ENV = "VALDADA_DEBUG_STALE_DEPTH"


SDG_PIPELINE_PATH = "/Render/PostProcess/SDGPipeline"          # the product's SyntheticData graph (omni.syntheticdata 0.6.10)
INSTANCE_MAPPING_NODE = "omni.syntheticdata.SdInstanceMappingPtr"   # its `outputs:numSemantics` is the semantic uid table's fill
DEPTH_MAX_M = 1000.0          # depth beyond this, and the sky, read as depth_max (ValdradaClient.h:51)
SKY_FRACTION = 0.999          # class 0 with depth >= SKY_FRACTION * depth_max is sky (UECapture.cpp:361-379)
WARM_ON_CUT = 16              # frames rendered before the read after a new or jumped camera (ValdradaClient.h:48)
WARM_DEFAULT = 1              # and otherwise (ValdradaClient.h:49)
CUT_DISTANCE_M = 3.0          # a cut: the camera moved more than 300 cm ...
CUT_ANGLE_DEG = 10.0          # ... or turned more than 10 degrees (UECapture.cpp:77-79)
PT_BOUNCES = 3               # the path tracer's bounces (UECapture.cpp:129-137)
PT_SPP_PER_FRAME = 32        # path-tracer samples one Kit frame adds; further frames accumulate the rest
# (the path tracer's first frame compiles its shaders, minutes on a cold cache: kit_host --pt-warmup renders one at start)
# Each path-traced capture starts its accumulation afresh, as Unreal's does (bResetNext): the accumulation restarts only
# when /rtx/externalFrameCounter changes (Replicator's own way to control it, orchestrator.py), so a capture at the same pose
# as the last one does not return the earlier, more converged buffer.
PT_RESET_KEY = "/rtx-transient/resetPtAccumOnlyWhenExternalFrameCounterChanges"
PT_COUNTER_KEY = "/rtx/externalFrameCounter"
EXPOSURE_KEY = "/rtx/post/tonemap/exposureTime"
MAX_POSE_KEYS = 256          # per-group last poses kept for the cut test
# GPU memory a render product costs, measured on the RTX 3090 (24 GiB) with the 24-tile block, rgb + depth + semantic
# annotators attached: 1920x1080 10,271 MiB, 3840x2160 12,410, 4096x4096 15,976 (check_outputs_parity.py); the slope is
# 344..420 MiB per megapixel and 6144x6144 (37.7 Mpx) failed with VK_ERROR_OUT_OF_DEVICE_MEMORY, which kills Kit. The guard
# refuses a product the free memory cannot hold, with 450 MiB per megapixel and a reserve, instead of letting Kit die.
GPU_MIB_PER_MPX = 450.0
GPU_RESERVE_MIB = 1024.0
# What the other annotators add per megapixel, measured on the RTX 3090 at 3600x2000 (check_outputs_parity.py, 2026-12-10): the guides
# 42.2 MiB per guide, the instance annotator 80.3 MiB; the constants are the measurement plus a margin.
GPU_ANNOTATOR_MIB_PER_MPX = {"instance": 96.0, "albedo": 48.0, "normal": 48.0}
GPU_PT_MIB_PER_MPX = 150.0       # the path tracer's accumulation and denoiser buffers per megapixel (estimate) ...
GPU_PT_RESERVE_MIB = 1024.0      # ... plus a fixed part
GPU_UNKNOWN_MAX_PX = 3840 * 2160  # nvidia-smi unusable: a product above this is refused (4K measured at 12.4 GiB used)


class BadRequest(ValueError):
    """A capture the protocol rejects as malformed; the handler answers it with `bad_request` (UECapture.cpp:36)."""


def _finite_list(value, count: int, what: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != count:
        raise BadRequest(f"camera {what} must be {count} numbers, got {value!r}")
    out = []
    for v in value:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise BadRequest(f"camera {what} holds {v!r}, not a finite number")
        out.append(float(v))
    return out


def _finite(camera, name: str, default: float) -> float:
    v = camera.get(name)
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise BadRequest(f"camera {name} is {v!r}, not a finite number")
    return float(v)


def parse_camera(camera, width: int, height: int, fov_fallback: float | None = None) -> dict:
    """The capture's camera block, validated: `{pos, quat (unit), near, far, fov_y, aspect}`. A missing block, a pos or
    quat that is not 3 / 4 finite numbers, or a projection that cannot render raises BadRequest."""
    if not isinstance(camera, Mapping) or not camera:
        raise BadRequest("render.capture without a camera")
    pos = _finite_list(camera.get("pos"), 3, "pos")
    quat = _finite_list(camera.get("quat"), 4, "quat")
    norm = math.sqrt(sum(q * q for q in quat))
    if norm < 1e-9:
        raise BadRequest("camera quat has zero length")
    quat = [q / norm for q in quat]
    near = _finite(camera, "near", DEFAULT_NEAR)
    far = _finite(camera, "far", DEFAULT_FAR)
    aspect = _finite(camera, "aspect", 0.0) or width / max(1, height)
    fov_y = _finite(camera, "fov_y_deg", 0.0) or float(fov_fallback or 90.0)
    if not 0.0 < fov_y < 180.0:
        raise BadRequest(f"camera fov_y_deg {fov_y} is outside (0, 180)")
    if aspect <= 0.0:
        raise BadRequest(f"camera aspect {aspect} is not positive")
    if near <= 0.0 or far <= near:
        raise BadRequest(f"camera near {near} / far {far} is not 0 < near < far")
    return {"pos": pos, "quat": quat, "near": near, "far": far, "fov_y": fov_y, "aspect": aspect}


def pose_jump(last, pos, quat, distance_m: float = CUT_DISTANCE_M) -> bool:
    """Is this a cut: a camera never seen, moved more than `distance_m` or turned more than 10 degrees since its last capture?"""
    if last is None:
        return True
    lpos, lquat = last
    dist = math.dist(lpos, pos)
    dot = min(1.0, abs(sum(a * b for a, b in zip(lquat, quat))))
    return dist > distance_m or math.degrees(2.0 * math.acos(dot)) > CUT_ANGLE_DEG


def warm_steps(warm_frames: int, rt_subframes: int, done: int = 0) -> int:
    """Throw-away steps before the step that is read, for `warm_frames` frames rendered before the read frame (Unreal
    renders `warm` frames and then the read one). A step renders `rt_subframes` frames, the read step included, and
    `done` steps already ran for this capture (the new product's first step, the exposure's warm passes)."""
    total = -(-(max(0, int(warm_frames)) + 1) // max(1, int(rt_subframes)))
    return max(0, total - 1 - int(done))


def pt_spp_split(spp: int) -> tuple[int, int, int]:
    """(samples per Kit frame, frames, total samples) for `spp` path-tracer samples: at most PT_SPP_PER_FRAME a frame, and
    the total rounded up to a whole number of frames."""
    spp = min(protocol.MAX_SPP, max(1, int(spp)))
    frames = -(-spp // PT_SPP_PER_FRAME)
    per = -(-spp // frames)
    return per, frames, per * frames


def depth_plane(raw, far: float, limit: float = DEPTH_MAX_M) -> tuple[np.ndarray, float]:
    """Metres along the view axis as `<f4`, with `depth_max = min(far, limit)` for no hit, non-finite and beyond
    (UECapture.cpp:263-285); returns (plane, depth_max)."""
    depth_max = min(float(far), limit)
    dmax = np.float32(depth_max)
    raw = np.asarray(raw, dtype=np.float32)
    hit = np.isfinite(raw)
    hit &= raw > 0
    hit &= raw < dmax
    return np.where(hit, raw, dmax).astype("<f4", copy=False), depth_max


def class_plane(ids, id_labels: Mapping, by_name: Mapping, depth: np.ndarray, depth_max: float, sky_id: int) -> np.ndarray:
    """Replicator semantic ids -> the protocol's class ids by label name, then Unreal's sky rule: class 0 and
    depth >= 0.999 * depth_max is sky (UECapture.cpp:361-379). BACKGROUND and UNLABELLED are class 0."""
    ids = np.asarray(ids)
    max_id = max([int(k) for k in id_labels] or [0])
    lut = np.zeros(max_id + 2, np.uint8)
    for key, value in id_labels.items():
        name = value.get("class", "") if isinstance(value, Mapping) else str(value)
        name = name.split(",")[0].strip()              # nested labels may be merged as "a,b"
        if name and name not in ("BACKGROUND", "UNLABELLED"):
            lut[int(key)] = np.uint8(by_name.get(name, 0))
    cls = lut[np.minimum(ids, len(lut) - 1)]
    sky_at = np.float32(np.float32(depth_max) * np.float32(SKY_FRACTION))
    cls[(cls == 0) & (depth >= sky_at)] = sky_id
    return cls


def albedo_plane(albedo, size: tuple[int, int] | None = None) -> np.ndarray:
    """Replicator's DiffuseAlbedo (H x W x 3|4, uint8 or 0..1 float) as an H x W x 4 uint8 plane, alpha 255. Kit 106.5
    delivers this AOV at half the product's resolution; `size` = (H, W) of the capture resamples it (nearest, so every
    value is a colour the surface has) to that."""
    a = np.asarray(albedo)
    if a.ndim != 3 or a.shape[2] < 3:
        raise ValueError(f"albedo shape {a.shape}, want (H, W, 3|4)")
    if size is not None and a.shape[:2] != tuple(size):
        h, w = int(size[0]), int(size[1])
        ys = np.minimum(((np.arange(h) + 0.5) * a.shape[0] / h).astype(np.intp), a.shape[0] - 1)
        xs = np.minimum(((np.arange(w) + 0.5) * a.shape[1] / w).astype(np.intp), a.shape[1] - 1)
        a = a[ys][:, xs]
    out = np.empty((a.shape[0], a.shape[1], 4), np.uint8)
    if a.dtype == np.uint8:
        out[..., :3] = a[..., :3]
    else:
        out[..., :3] = (np.clip(np.nan_to_num(a[..., :3].astype(np.float32)), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    out[..., 3] = 255
    return out


def _smi(query: str, index: int | None) -> str | None:
    """One nvidia-smi query for GPU `index` (the first when None), the first output line, or None when unreadable."""
    import subprocess

    cmd = ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"]
    if index is not None:
        cmd.insert(1, f"--id={int(index)}")
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10.0, check=False).stdout.strip().splitlines()
        return out[0].strip() if out else None
    except (OSError, subprocess.SubprocessError):
        return None


def gpu_free_mib(index: int | None = None) -> float | None:
    """Free memory of NVIDIA GPU `index` (the first when None) in MiB (nvidia-smi), or None when it cannot be read."""
    try:
        value = _smi("memory.free", index)
        return float(value) if value else None
    except ValueError:
        return None


def gpu_name(index: int | None = None) -> str | None:
    """The name of NVIDIA GPU `index` (the first when None), for the hello's `gpu`; None when nvidia-smi is unusable."""
    return _smi("name", index) or None


def gpu_headroom_error(width: int, height: int, free_mib: float | None, current_px: int = 0, annotators=(),
                       base: bool = True) -> str | None:
    """Why a `width` x `height` product (with `annotators`, the extra ones of GPU_ANNOTATOR_MIB_PER_MPX) cannot be
    created, or None. `current_px` is the product it replaces when the caller counts its memory as free (the Capturer
    releases it first and passes 0). `base=False` costs only the annotators (attached to a product that exists). Unknown
    free memory (no nvidia-smi) refuses a product above GPU_UNKNOWN_MAX_PX instead of risking Kit."""
    mpx = width * height / 1e6
    per_mpx = (GPU_MIB_PER_MPX if base else 0.0) + sum(GPU_ANNOTATOR_MIB_PER_MPX.get(a, 0.0) for a in annotators)
    need = mpx * per_mpx
    if free_mib is None:
        if width * height <= GPU_UNKNOWN_MAX_PX:
            return None
        return (f"a {width}x{height} render product cannot be checked against the GPU's free memory (nvidia-smi is "
                f"unusable) and products above {GPU_UNKNOWN_MAX_PX / 1e6:.1f} Mpx are refused then")
    credit = current_px / 1e6 * GPU_MIB_PER_MPX
    if need <= free_mib + credit - GPU_RESERVE_MIB:
        return None
    return (f"a {width}x{height} render product{' with ' + ', '.join(annotators) if annotators else ''} needs about "
            f"{need:.0f} MiB of GPU memory and only {free_mib + credit - GPU_RESERVE_MIB:.0f} MiB are available (free "
            f"{free_mib:.0f} MiB + {credit:.0f} MiB of the product it replaces - {GPU_RESERVE_MIB:.0f} MiB reserve); a "
            f"larger one makes Kit fail with VK_ERROR_OUT_OF_DEVICE_MEMORY")


def request_tile_side(request) -> int | None:
    """A diagnostic override of the tile size: a render.capture field `tile_max_side` (64..TILE_MAX_SIDE) the core never
    sends. check_outputs_parity.py uses it to tile a 1280x720 capture and compare it with the untiled one."""
    raw = getattr(request, "raw", None) or {}
    value = raw.get("tile_max_side")
    if isinstance(value, bool) or not isinstance(value, int) or not 64 <= value <= TILE_MAX_SIDE:
        return None
    return value


TILE_MAX_SIDE = 4096         # a capture with a side above this is rendered in tiles of at most this size (rows 2/41)
TILE_V_OFFSET_SIGN = -1.0    # image rows run down, USD's vertical aperture offset moves the film window up


def tile_grid(width: int, height: int, max_side: int | None = None):
    """None when one render product serves the capture; else `(tile_w, tile_h, tiles)` with `tiles` a row-major list of
    `(x0, y0, valid_w, valid_h)`. Every tile product has the same size (the last column / row may reach past the image;
    only its valid part is kept), at most `max_side` (TILE_MAX_SIDE) a side."""
    max_side = int(max_side or TILE_MAX_SIDE)
    if width <= max_side and height <= max_side:
        return None
    n, m = -(-width // max_side), -(-height // max_side)
    tw, th = -(-width // n), -(-height // m)
    tiles = [(i * tw, j * th, min(tw, width - i * tw), min(th, height - j * th)) for j in range(m) for i in range(n)]
    return tw, th, [t for t in tiles if t[2] > 0 and t[3] > 0]


def camera_projection(cam: dict, width: int, height: int, window=None) -> dict:
    """The USD camera intrinsics for a `width` x `height` capture: `{focal, h_ap, v_ap, h_off, v_off}` (mm). `window` =
    `(x0, y0, tw, th)` is a tile: the same focal length and square pixels, the film window cut to the tile and moved to
    its place with the aperture offsets, so the tile is exactly that part of the full frame (same pose, near, far; the
    image-plane depth of a pixel does not depend on the window)."""
    tan_x = float(np.tan(np.deg2rad(cam["fov_y"]) * 0.5)) * cam["aspect"]
    focal = (H_APERTURE * 0.5) / max(tan_x, 1e-6)
    if window is None:
        return {"focal": focal, "h_ap": H_APERTURE, "v_ap": H_APERTURE / max(cam["aspect"], 1e-6), "h_off": 0.0, "v_off": 0.0}
    x0, y0, tw, th = window
    s = H_APERTURE / width                                   # mm per pixel, both ways
    return {"focal": focal, "h_ap": tw * s, "v_ap": th * s,
            "h_off": ((x0 + tw / 2.0) - width / 2.0) * s,
            "v_off": TILE_V_OFFSET_SIGN * ((y0 + th / 2.0) - height / 2.0) * s}


def full_film_xy(width: int, height: int, u, v):
    """Film coordinates (mm, x right, y up, origin at the principal point) of the centre-based pixel coordinate (u, v)
    of the full frame: the projection `camera_projection(cam, width, height)` gives."""
    return (np.asarray(u) / width - 0.5) * H_APERTURE, (height / 2.0 - np.asarray(v)) * H_APERTURE / width


def tile_film_xy(proj: dict, tw: int, th: int, u, v):
    """The same film coordinates of pixel (u, v) of a tile with `camera_projection(..., window)`'s intrinsics."""
    return (np.asarray(u) / tw - 0.5) * proj["h_ap"] + proj["h_off"], (0.5 - np.asarray(v) / th) * proj["v_ap"] + proj["v_off"]


def paste_tile(full: np.ndarray, tile: np.ndarray, x0: int, y0: int) -> None:
    """Write a tile's valid part into the full plane at (x0, y0), whatever lies past the plane's edge is dropped."""
    h, w = min(tile.shape[0], full.shape[0] - y0), min(tile.shape[1], full.shape[1] - x0)
    full[y0:y0 + h, x0:x0 + w] = tile[:h, :w]


def normal_plane(normal, rows: int = 1024) -> np.ndarray:
    """World normals (H x W x 3|4 float, unit vectors, 0 where nothing is drawn) as H x W x 4 uint8 `0.5 + 0.5 n`,
    alpha 255 (UECapture.cpp:330-360); converted in row bands so an 8192 x 8192 plane needs no float temporary."""
    n = np.asarray(normal)
    if n.ndim != 3 or n.shape[2] < 3:
        raise ValueError(f"normal shape {n.shape}, want (H, W, 3|4)")
    out = np.empty((n.shape[0], n.shape[1], 4), np.uint8)
    for y in range(0, n.shape[0], rows):
        band = np.nan_to_num(n[y:y + rows, :, :3].astype(np.float32))
        out[y:y + rows, :, :3] = (np.clip(0.5 + 0.5 * band, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    out[..., 3] = 255
    return out


def _planes_ok(data: dict, names) -> bool:
    """Are the planes of one frame non-empty (the first frames of a new product, or of a new annotator, can be empty)?"""
    try:
        for name in names:
            value = data.get(name)
            if name in ("semantic", "instance"):
                if not (isinstance(value, dict) and np.asarray(value.get("data")).size > 0):
                    return False
            elif np.asarray(value).size == 0:
                return False
        return True
    except Exception:                                          # noqa: BLE001 - missing keys read as empty
        return False


def load_class_table(path: Path | str = CLASSES_JSON) -> tuple[dict[int, str], dict[str, int]]:
    """The 37-class protocol table: id -> name and name -> id (renderer/semantic_classes.json)."""
    rows = json.loads(Path(path).read_text())
    by_id = {int(row["id"]): str(row["name"]) for row in rows}
    by_name = {name: cid for cid, name in by_id.items()}
    if not by_id or 0 not in by_id:
        raise ValueError(f"{path}: not the protocol class table (no id 0)")
    return by_id, by_name


class Capturer:
    """Replicator capture handler for RendererClient: callable with a protocol.CaptureRequest."""

    def __init__(self, *, log=print, rt_subframes: int = 2, class_table: Path | str = CLASSES_JSON,
                 camera_path: str = "/Valdrada/Sensors/CaptureCam",
                 label_source: str = "instance", amodal_enabled: bool = False, instance_readout: str = "fast",
                 gpu_index: int | None = None, pt_warmup: bool = False, plain: bool = False):
        self.log = log
        # `plain` (kit_host --no-labels): rgb and depth only. No semantic or instance annotator is ever attached, so
        # omni.syntheticdata's uid table is not in use; depth reaches to the camera's far plane.
        self.plain = bool(plain)
        self.served = PLAIN if self.plain else SERVED
        self.depth_limit = math.inf if self.plain else DEPTH_MAX_M
        self.far_m = 0.0                        # a camera sees at least this far (kit_host --look: the water's horizon)
        self.exposure_time: float | None = None  # kit_host --look: Kit's fixed exposure, times 2 ^ a camera's compensation
        self.cut_height_share = 0.0             # a cut is also at least this share of the camera's height above 0
        self.rt_subframes = int(rt_subframes)
        self.camera_path = camera_path
        self._raster_mode: str | None = None    # /rtx/rendermode before the first path-traced capture, restored after each
        self._raster_dirty = False              # the raster renderer's temporal history was lost to a path-traced capture
        self._pt_reset_before = None            # PT_RESET_KEY as it was before the capture's PT step
        self._last_pose: dict = {}              # capture group key -> (pos, quat) of its last capture, for the cut test
        self._frames = 0                        # frames rendered so far (a step renders rt_subframes; a path-traced one more)
        self.last_read_ms: dict = {}
        self.by_id, self.by_name = load_class_table(class_table)
        self.sky_id = self.by_name.get("sky", 1)
        self.unlabelled_id = 0
        self.stage = None
        self.camera = None
        self.xform_attr = None
        self.rp = None
        self.rp_path = None
        self.annotators: dict = {}
        self.labels = labels_mod.LabelState()
        self.labels.amodal_enabled = bool(amodal_enabled)
        self.label_source = str(label_source or "instance")
        self.instance_readout = "legacy" if str(instance_readout).lower() == "legacy" else "fast"
        self._instance_params: dict | None = None
        self._instance_map_cache: tuple | None = None
        self._instance_map_verified = False
        self.instance_map_rebuilds = 0      # uid tables built from the node (first build included)
        self.rendered_set_changed = False   # set by the host when the cull toggled prims: validate the uid table once
        self._map_repaired = False
        self.width = 0
        self.height = 0
        self.new_product = False
        self.warmup_ms: float | None = None
        self.first_capture_ms: float | None = None
        self.captures = 0
        self.exposure = None          # env.ExposureController (M3); None keeps M0-M2 behaviour
        self.stale_depth_debug = os.environ.get(STALE_DEPTH_ENV, "").strip().lower() in ("1", "true", "yes", "on")
        self._prev_depth: np.ndarray | None = None
        self.gpu_index = gpu_index              # the GPU Kit renders on (kit_host --gpu); None = the first
        self.pt_warmup = bool(pt_warmup)        # warmup() also renders one path-traced frame (a cold shader cache is slow)
        self._tile_product_at: float | None = None   # when a tiled capture last used the current (tile) product
        self._uid_node = None                    # the SdInstanceMappingPtr node of the current product (semantic_uid_count)
        self.recycles = 0                        # render products dropped to empty the semantic uid table
        if self.stale_depth_debug:
            self.log(f"capture     : DEBUG {STALE_DEPTH_ENV}=1: depth is served one capture behind")

    # ---------------------------------------------------------------- Kit setup
    def attach_stage(self, stage) -> None:
        """Create the single camera prim on the session layer (the scene layers are read-only)."""
        from pxr import Usd, UsdGeom

        self.stage = stage
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            cam = UsdGeom.Camera.Define(stage, self.camera_path)
            cam.CreateProjectionAttr("perspective")
            cam.GetClippingRangeAttr().Set((DEFAULT_NEAR, DEFAULT_FAR))
        op = cam.AddTransformOp()
        self.camera = cam
        self.xform_attr = op.GetAttr()

    @staticmethod
    def _clamp_size(width: int, height: int) -> tuple[int, int]:
        """Each side 1..8192 like Unreal (UECapture.cpp:28-29); the hello still declares 3840 x 2160."""
        hi = protocol.ACCEPT_MAX_SIZE
        return min(hi, max(1, int(width))), min(hi, max(1, int(height)))

    def _ensure_product(self, width: int, height: int) -> None:
        import omni.replicator.core as rep

        if self.rp is not None and (width, height) == (self.width, self.height):
            self.new_product = False
            return
        if self.rp is not None:
            self._destroy_product()
        self.width, self.height = int(width), int(height)
        rp = rep.create.render_product(self.camera_path, (self.width, self.height))
        self.rp = rp
        self.rp_path = getattr(rp, "path", None) or str(rp)
        rgb = rep.AnnotatorRegistry.get_annotator("rgb")
        depth = rep.AnnotatorRegistry.get_annotator("distance_to_image_plane")
        self.annotators = {"rgb": rgb, "depth": depth}
        if not self.plain:
            semantic_types = ["class"] + (["valdrada_key"] if self.label_source == "semantic" else [])
            self.annotators["semantic"] = rep.AnnotatorRegistry.get_annotator(
                "semantic_segmentation", init_params={"colorize": False, "semanticTypes": semantic_types})
        for ann in self.annotators.values():
            ann.attach(rp)
        self.new_product = True
        self.log(f"capture    : render product {self.rp_path} at {self.width}x{self.height}")

    def _ensure_instance_annotator(self) -> bool:
        """Attach `instance_id_segmentation_fast` to the one cached product (lazily, on the first label capture)."""
        import omni.replicator.core as rep

        if "instance" in self.annotators:
            return False
        if self.rp is None:
            raise RuntimeError("instance annotator needs a render product")
        ann = rep.AnnotatorRegistry.get_annotator("instance_id_segmentation_fast", init_params={"colorize": False})
        ann.attach(self.rp)
        self.annotators["instance"] = ann
        self._instance_params = None
        self._instance_map_cache = None
        self._instance_map_verified = False
        self.log(f"capture    : instance_id_segmentation_fast attached to {self.rp_path} (same render product; "
                 f"{self.instance_readout} readout)")
        return True

    def _ensure_guide_annotators(self, guides) -> list[str]:
        """Attach the albedo / normal AOV annotators to the one cached product, lazily on the first capture that asks."""
        import omni.replicator.core as rep

        added = []
        for name in guides:
            if name in self.annotators:
                continue
            if self.rp is None:
                raise RuntimeError(f"{name} annotator needs a render product")
            ann = rep.AnnotatorRegistry.get_annotator(GUIDE_ANNOTATORS[name])
            ann.attach(self.rp)
            self.annotators[name] = ann
            added.append(name)
        if added:
            self.log(f"capture    : {', '.join(GUIDE_ANNOTATORS[n] for n in added)} attached to {self.rp_path} "
                     f"(same render product; the {', '.join(added)} guide output)")
        return added

    def _annotator_extras(self, need_instance: bool, guides) -> list[str]:
        """The annotators beyond rgb + depth + semantic that a capture attaches (each costs GPU memory)."""
        extras = ["instance"] if need_instance and self.label_source == "instance" else []
        return extras + [g for g in guides]

    def _flush_gpu(self) -> None:
        """Let Kit release a destroyed product's memory (it frees on an app update) before the free memory is read."""
        try:
            import omni.kit.app
            app = omni.kit.app.get_app()
            for _ in range(2):
                app.update()
        except Exception:                                      # noqa: BLE001 - no Kit (host tests): nothing to flush
            pass

    def _check_gpu_headroom(self, width: int, height: int, annotators=()) -> None:
        """Refuse a product that does not fit the GPU before Kit tries (an out-of-device-memory error kills Kit). The
        capture is answered `internal`. A new size first releases the current product and reads what is really free (no
        credit for memory Kit may not have freed yet); a product of the current size only checks the annotators it is
        about to attach. Free memory is read from the GPU Kit renders on (`--gpu`)."""
        extras = [a for a in annotators if a in GPU_ANNOTATOR_MIB_PER_MPX]
        if self.rp is not None and (width, height) == (self.width, self.height):
            extras = [a for a in extras if a not in self.annotators]
            if not extras:
                return
            why = gpu_headroom_error(width, height, gpu_free_mib(self.gpu_index), 0, extras, base=False)
        else:
            if self.rp is not None:
                self._destroy_product()
                self._flush_gpu()
            why = gpu_headroom_error(width, height, gpu_free_mib(self.gpu_index), 0, extras)
        if why is not None:
            self.log(f"capture    : refusing the {width}x{height} product: {why}")
            raise RuntimeError(f"cannot render a {width}x{height} product: {why}")

    def _check_pt_headroom(self) -> None:
        """A path-traced capture adds accumulation and denoiser buffers to the raster product; refuse it (`internal`) when
        the free memory cannot hold them, instead of letting the allocation kill Kit."""
        free = gpu_free_mib(self.gpu_index)
        need = self.width * self.height / 1e6 * GPU_PT_MIB_PER_MPX + GPU_PT_RESERVE_MIB
        if free is not None and free < need:
            why = (f"a path-traced {self.width}x{self.height} capture needs about {need:.0f} MiB of free GPU memory "
                   f"for its accumulation and denoiser buffers and only {free:.0f} MiB are free")
            self.log(f"capture    : refusing the path-traced capture: {why}")
            raise RuntimeError(why)

    def _open_product(self, width: int, height: int, need_instance: bool, guides) -> bool:
        """The product at this size with the annotators the capture needs; True when it is new (its first step runs).
        A failure here (a GPU that cannot hold a 8192 x 8192 product) drops the product and raises, so the capture is
        answered `internal` and the next one starts from a clean state."""
        self._check_gpu_headroom(width, height, self._annotator_extras(need_instance, guides))
        try:
            self._ensure_product(width, height)
            if need_instance and self.label_source == "instance":
                self._ensure_instance_annotator()
            self._ensure_guide_annotators(guides)
            first = self.new_product
            if first:
                t0 = time.perf_counter()
                self._step()
                self.warmup_ms = (time.perf_counter() - t0) * 1000.0
                self.new_product = False
                self.log(f"capture    : warm-up step {self.warmup_ms:.0f} ms on a new product")
        except Exception as exc:                               # noqa: BLE001 - reported to the core as `internal`
            self.log(f"capture    : render product {width}x{height} failed ({exc!r}); dropping it")
            if self.rp is not None:
                self._destroy_product()
            raise RuntimeError(f"cannot render a {width}x{height} product (GPU memory?): {exc!r}") from exc
        return first

    def _destroy_product(self) -> None:
        for ann in self.annotators.values():
            try:
                ann.detach()
            except Exception:                                  # noqa: BLE001 - detaching twice is harmless
                pass
        rp, path = self.rp, self.rp_path
        self.rp = self.rp_path = None
        self._tile_product_at = None
        self.annotators = {}
        self._instance_params = None
        self._instance_map_cache = None
        self._instance_map_verified = False
        self._uid_node = None
        # 1.11.35 returns a HydraTexture from create.render_product; destroy() disables the texture, drops the
        # SyntheticData node graph and removes the /Render/... prim (tests/test_create.py does exactly this).
        done = False
        try:
            if hasattr(rp, "destroy"):
                rp.destroy()
                done = True
        except Exception as exc:                               # noqa: BLE001
            self.log(f"capture    : render product destroy failed ({exc!r})")
        if done:
            self.log(f"capture    : destroyed render product {path}")
        else:
            self.log(f"capture    : WARNING: could not destroy render product {path}; it keeps rendering")

    # ---------------------------------------------------------------- the semantic uid table (stream mode)
    def semantic_uid_count(self) -> int | None:
        """Kit's semantic uid table fill (`SdInstanceMappingPtr.outputs:numSemantics`), or None with no product.

        omni.syntheticdata's uint16 table (limit 65,533, SEMANTIC_UID_LIMIT) takes ~0.77 entries per prim of every tile the product
        draws, labelled or not, and a payload unload gives nothing back: measured, 4 tiles loaded and unloaded 13 times fill it
        (the same with every semantic label stripped). Past the limit rgb, depth and semantic all come back empty, for good, until
        the render product is recreated: the table lives in the product's SDG pipeline (measured: 24 cycles clean with a new
        product every cycle; a stage re-open resets it too). `numInstances`, the other counter of that node, reads 100,000s
        with a full ring and is not the limited one. Reading the counter is one attribute get.
        """
        if self.rp is None or self.plain:
            return None
        try:
            node = self._uid_node
            if node is None or not node.is_valid():
                import omni.graph.core as og

                node = None
                graph = og.get_graph_by_path(SDG_PIPELINE_PATH)
                if graph is not None:
                    for candidate in graph.get_nodes():
                        if candidate.get_type_name() == INSTANCE_MAPPING_NODE:
                            node = candidate
                            break
                self._uid_node = node
            if node is None:
                return None
            attr = node.get_attribute("outputs:numSemantics")
            return int(attr.get()) if attr is not None else None
        except Exception:                                      # noqa: BLE001 - a missing counter is "unknown", never a failed capture
            self._uid_node = None
            return None

    def recycle_product(self, why: str = "") -> bool:
        """Drop the render product so the next capture builds a new one with an empty uid table (a new product warms up in ~2.5 s)."""
        if self.rp is None:
            return False
        count = self.semantic_uid_count()
        self.log(f"capture    : recycling the render product ({why or 'uid table'}; table {count})")
        self._destroy_product()
        self.recycles += 1
        return True

    def pose_from_scene_camera(self, path: str = "/Cam") -> bool:
        """Pose the capture camera like the scene's own camera, so the warm-up renders the block (and compiles it)."""
        from pxr import Usd, UsdGeom

        if self.stage is None:
            return False
        prim = self.stage.GetPrimAtPath(path)
        if not prim or not prim.IsA(UsdGeom.Camera):
            return False
        matrix = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        self.xform_attr.Set(matrix)
        src = UsdGeom.Camera(prim)
        for getter, name in (("GetFocalLengthAttr", "focalLength"), ("GetHorizontalApertureAttr", "horizontalAperture"),
                             ("GetVerticalApertureAttr", "verticalAperture"), ("GetClippingRangeAttr", "clippingRange")):
            value = getattr(src, getter)().Get()
            if value is not None:
                getattr(self.camera, getter)().Set(value)
        self.log(f"capture    : warm-up pose copied from {path}")
        return True

    def warmup(self, width: int = DEFAULT_SIZE[0], height: int = DEFAULT_SIZE[1]) -> float:
        """Create the product once and render one throw-away frame, so the first capture does not pay the compile."""
        self._ensure_product(width, height)
        self.log(f"capture    : warm-up step on a new {width}x{height} product "
                 f"(first render; a cold PSO/MDL cache can take minutes)")
        t0 = time.perf_counter()
        self._step()
        self.warmup_ms = (time.perf_counter() - t0) * 1000.0
        self.log(f"capture    : warm-up step {self.warmup_ms:.0f} ms")
        if self.pt_warmup:
            # the path tracer's shaders compile on its first frame (minutes on a cold cache); the core waits 180 s
            # for a capture, so a host that serves path-traced cameras pays that here, not on the first capture
            t1 = time.perf_counter()
            try:
                self._pathtrace_rgb(1, True)
                self.log(f"capture    : path-trace warm-up frame {(time.perf_counter() - t1) * 1000.0:.0f} ms")
            except Exception as exc:                           # noqa: BLE001 - the host must still come up
                self.log(f"capture    : path-trace warm-up failed ({exc!r}); the first path-traced capture pays the compile")
        return self.warmup_ms

    def release_idle_tile_product(self, grace_s: float = 5.0) -> bool:
        """Drop the tile product (up to 4096 x 4096 with its guides: ~16 GiB of GPU memory, rendered by every idle update)
        once no tiled capture has used it for `grace_s` s. A capture that follows at the same tile size reuses it."""
        if self.rp is None or self._tile_product_at is None or time.monotonic() - self._tile_product_at < grace_s:
            return False
        self.log(f"capture    : releasing the {self.width}x{self.height} tile product after {grace_s:.0f} s without a tiled capture")
        self._destroy_product()
        return True

    # ---------------------------------------------------------------- per-capture Kit calls
    def settle(self, width: int, height: int, tile_max_side: int | None = None) -> float:
        """Render one throwaway frame so newly created prims have been through a render before Fabric attaches them.

        `FabricWriter`/`FabricSkelWriter` only see prims that existed when `Usd.Stage.Attach` ran, and S3 requires
        that attach after the prims have been rendered once. A capture's own step is the first render of a just-added
        prim, so an attach after it cannot put the prim in that capture (the conformance run's one-frame miss). The
        host calls this before the capture's own step, then `writer.rendered()` + `writer.sync()`; the attach replays
        every active prim's newest pose, so the capture that follows draws the prim at the tick's pose. On a new
        render product this is also its warm-up render, not an extra one.
        """
        t0 = time.perf_counter()
        width, height = self._clamp_size(width, height)
        grid = tile_grid(width, height, tile_max_side)
        if grid is not None:                       # a tiled capture's product is its tile
            width, height = grid[0], grid[1]
        self._check_gpu_headroom(width, height)
        created = self.rp is None or (int(width), int(height)) != (self.width, self.height)
        self._ensure_product(int(width), int(height))
        if created:
            self.new_product = False               # this step is the new product's warm-up; __call__ must not repeat
        self._step()
        ms = (time.perf_counter() - t0) * 1000.0
        if created:
            self.warmup_ms = ms
            self.log(f"capture    : settle render on a new {self.width}x{self.height} product ({ms:.0f} ms)")
        return ms

    def _step(self, rt_subframes: int | None = None, frames: int | None = None) -> None:
        """One Replicator step: `rt_subframes` frames (the host's, by default), or `frames` for a path-traced step, whose
        frame count is the total samples over the samples a frame adds."""
        import omni.replicator.core as rep
        rt = self.rt_subframes if rt_subframes is None else int(rt_subframes)
        rep.orchestrator.step(rt_subframes=rt, pause_timeline=True, delta_time=0.0)
        self._frames += max(rt, int(frames or 0))

    def _apply_camera(self, cam: dict, window=None) -> tuple[float, float, float, float, float]:
        """Write the camera's transform and projection from a parse_camera block; returns (near, far, fov_y_deg, aspect,
        focal). `window` = `(width, height, x0, y0, tw, th)` renders one tile of a `width` x `height` frame."""
        from pxr import Gf

        pos, quat = cam["pos"], cam["quat"]
        near, far, fov_y, aspect = cam["near"], cam["far"], cam["fov_y"], cam["aspect"]

        # vertical fov + aspect -> horizontal fov -> focal length over the fixed horizontal aperture (square pixels)
        proj = camera_projection(cam, window[0], window[1], window[2:]) if window else camera_projection(cam, 0, 0)
        focal = proj["focal"]
        self.camera.GetFocalLengthAttr().Set(float(focal))
        self.camera.GetHorizontalApertureAttr().Set(float(proj["h_ap"]))
        self.camera.GetVerticalApertureAttr().Set(float(proj["v_ap"]))
        self.camera.GetHorizontalApertureOffsetAttr().Set(float(proj["h_off"]))
        self.camera.GetVerticalApertureOffsetAttr().Set(float(proj["v_off"]))
        self.camera.GetClippingRangeAttr().Set(Gf.Vec2f(float(near), float(far)))

        rot = Gf.Rotation(Gf.Quatd(float(quat[3]), Gf.Vec3d(float(quat[0]), float(quat[1]), float(quat[2]))))
        matrix = Gf.Matrix4d().SetRotateOnly(rot)
        matrix.SetTranslateOnly(Gf.Vec3d(float(pos[0]), float(pos[1]), float(pos[2])))
        self.xform_attr.Set(matrix)
        return near, far, fov_y, aspect, focal

    # ---------------------------------------------------------------- instance readout
    def _instance_node_params(self) -> dict:
        """The annotator node's output attributes, resolved once per attach (Replicator 1.11's OGN node)."""
        from omni.replicator.core.scripts.utils import annotator_utils  # noqa: F401 - version guard
        node = self.annotators["instance"].get_node()
        params: dict = {}
        for attribute in node.get_attributes():
            name = attribute.get_name()
            if not name.startswith("outputs:"):
                continue
            parts = name.split(":")
            if len(parts) == 2:
                params[parts[1]] = attribute
        if not params or "dataPtr" not in params:
            raise RuntimeError(f"instance annotator node has no outputs:dataPtr ({sorted(params)[:8]})")
        self._instance_params = params
        return params

    def _instance_buffer(self):
        """The raw (H, W) uint32 uid plane, skipping `get_extra_data`'s per-frame idToLabels dict.

        `Annotator.get_data()` always calls `annotator_utils.get_extra_data`, which walks the node's entire
        `outputs:ids`/`outputs:labels` arrays (one entry per stage instance, ~46 k here) and rebuilds a Python dict
        on every capture. The same node exposes the reduced uint32 buffer as a pointer; `AnnotatorCache.get_data`
        wraps it in a numpy view without touching the token arrays. That is the fast path's whole saving.
        """
        import omni.replicator.core as rep
        from omni.replicator.core.scripts.utils import annotator_utils

        ann = self.annotators["instance"]
        params = self._instance_params or self._instance_node_params()
        raw, _ = annotator_utils.AnnotatorCache.get_data(
            str(ann.get_node().get_prim_path()), params,
            rep.AnnotatorRegistry._annotators.get("instance_id_segmentation_fast"), "cpu", do_copy=False)
        if not isinstance(raw, dict):
            raw = {}
        expected = self.width * self.height
        for value in raw.values():
            arr = np.asarray(value)
            if arr.dtype == np.uint32 and arr.size == expected:
                return arr.reshape(self.height, self.width)
            if arr.dtype == np.uint8 and arr.size == expected * 4:
                return np.ascontiguousarray(arr).view(np.uint32).reshape(self.height, self.width)
            if arr.dtype.kind == "f" and arr.size == expected:
                return arr.reshape(self.height, self.width).astype(np.uint32)
        # Last resort: the node's own pointer attributes (AnnotatorCache's CPU branch can hand back a token output
        # instead of the reduction plane in this build). This is the same wrap AnnotatorCache does, without it.
        import ctypes

        try:
            height = int(params["height"].get())
            width = int(params["width"].get())
            buffer_size = int(params["bufferSize"].get())
            ptr = int(params["dataPtr"].get())
            device_index = int(params["cudaDeviceIndex"].get())
            strides = params["strides"].get() if "strides" in params else (0, 0)
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f"AnnotatorCache outputs carry no {self.width}x{self.height} uint32 plane "
                               f"({', '.join(sorted(raw))}) and dataPtr is unusable ({exc!r})")
        if ptr <= 0 or device_index >= 0 or height != self.height or width != self.width \
                or buffer_size < height * width * 4:
            raise RuntimeError(f"AnnotatorCache outputs carry no {self.width}x{self.height} uint32 plane "
                               f"({', '.join(sorted(raw))}); dataPtr={ptr} device={device_index} "
                               f"{width}x{height} bytes={buffer_size}")
        if strides is not None and np.any(np.asarray(strides) != 0):
            base = np.ctypeslib.as_array((ctypes.c_uint8 * buffer_size).from_address(ptr))
            plane = np.lib.stride_tricks.as_strided(
                base, shape=(height, width, 4), strides=(int(strides[0]), int(strides[1]), 1))
            return np.ascontiguousarray(plane).view(np.uint32).reshape(height, width)
        plane = (ctypes.c_uint32 * (height * width)).from_address(ptr)
        return np.ctypeslib.as_array(plane).reshape(height, width)

    def _instance_label_map(self, force: bool = False) -> dict:
        """uid -> prim path, cached until the labelled prim set changes (LabelState.generation).

        The key cannot see the rendered set changing (Kit mints uids for prims that come into view; the node's
        `inputs:sdIM*` attributes read 0 here and `outputs:ids` differs between captures at the same pose), so the table
        goes incomplete, and in the 24 captures measured never wrong: `_remap_stale_instance` rebuilds it (`force`) when
        a plane uid is missing. A 205 k-entry dict costs ~100 ms to build, once per miss, not per frame.
        """
        node = self.annotators["instance"].get_node()
        min_attr = node.get_attribute("inputs:sdIMMinInstanceIndex")
        num_attr = node.get_attribute("inputs:sdIMNumInstances")
        min_uid = int(min_attr.get() or 0) if min_attr is not None else 0
        count = int(num_attr.get() or 0) if num_attr is not None else 0
        generation = self.labels.generation
        cached = self._instance_map_cache
        if not force and cached is not None and cached[0] == generation and cached[1] == min_uid and cached[2] == count:
            return cached[3]
        ids_attr = node.get_attribute("outputs:ids")
        labels_attr = node.get_attribute("outputs:labels")
        mapping: dict[int, str] = {}
        if ids_attr is not None and labels_attr is not None:
            ids = ids_attr.get_array(False, False, 0)
            labels = labels_attr.get_array(False, False, 0)
            if ids is not None and labels is not None and len(ids) == len(labels):
                label_values = labels.tolist() if hasattr(labels, "tolist") else list(labels)
                for uid, label in zip(np.asarray(ids).reshape(-1).tolist(), label_values):
                    mapping[int(uid)] = str(label)
        self._instance_map_cache = (generation, min_uid, count, mapping)
        self.instance_map_rebuilds += 1
        return mapping

    def _remap_stale_instance(self, request, inst: dict, unmapped: int) -> tuple[np.ndarray, int]:
        """A plane uid the cached uid -> path table does not know means the table is incomplete (F1). Kit mints a uid
        for a prim when it first renders it and drops it when the prim leaves the rendered set (the frustum cull's
        visibility toggles after a pose change), so a table built at another pose lacks the uids this plane shows, while
        its key (the actor-root generation) did not change; the uids it does hold keep their labels (measured: 0 wrong
        of 24 captures). Rebuild the table from the node once and decode again; a plane whose every uid is still
        unmapped is a broken frame and raises, so the capture re-steps instead of delivering it empty."""
        uid_px = int(self.labels.last_stats.get("uid_px", 0))
        info = {"idToLabels": self._instance_label_map(force=True)}
        inst["info"] = info
        ids, after = self.labels.instance_ids(inst.get("data"), info, self.width, self.height)
        self.log(f"capture    : {request.capture} frame {request.frame}: stale uid table ({unmapped} of {uid_px} uid px "
                 f"unmapped); rebuilt ({len(info['idToLabels'])} uids), {after} px still unmapped")
        if after and after > 0.01 * uid_px:
            raise RuntimeError(f"instance plane: {after} of {uid_px} uid pixels unmapped after rebuilding the uid table")
        return ids, after

    def _map_matches_node(self, buffer, mapping: dict) -> bool:
        """True when every uid of the plane maps, in `mapping`, to the label the node holds now. A uid the cull's
        toggles re-minted, or one that now names another prim, would make a stale table mislabel a frame silently (the
        unmapped count cannot see that), so a capture that follows a cull change checks the plane's ~700 uids against
        `outputs:ids`/`outputs:labels` (a sort of the ids, ~15 ms) and rebuilds only when they differ."""
        node = self.annotators["instance"].get_node()
        ids_attr = node.get_attribute("outputs:ids")
        labels_attr = node.get_attribute("outputs:labels")
        if ids_attr is None or labels_attr is None:
            return True
        ids = np.asarray(ids_attr.get_array(False, False, 0)).reshape(-1)
        labels = labels_attr.get_array(False, False, 0)
        if labels is None or not len(ids) or len(ids) != len(labels):
            return True
        present = np.unique(np.asarray(buffer).reshape(-1))
        present = present[present > 0]
        order = np.argsort(ids, kind="stable")
        sorted_ids = ids[order]
        pos = np.minimum(np.searchsorted(sorted_ids, present), len(sorted_ids) - 1)
        found = sorted_ids[pos] == present
        for uid, idx in zip(present[found].tolist(), order[pos[found]].tolist()):
            if mapping.get(int(uid)) != str(labels[idx]):
                return False
        return True

    def _read_instance_fast(self) -> dict:
        """`get_data()` without the per-frame stage-wide idToLabels, verified against it on the first capture."""
        ann = self.annotators["instance"]
        node = ann.get_node()
        buffer = self._instance_buffer()
        mapping = self._instance_label_map()
        if self.rendered_set_changed:
            self.rendered_set_changed = False
            if mapping and not self._map_matches_node(buffer, mapping):
                mapping = self._instance_label_map(force=True)
                self._map_repaired = True
                self.log(f"capture    : the cull changed the rendered set and the uid table no longer matched the node; "
                         f"rebuilt ({len(mapping)} uids)")
        if not self._instance_map_verified and (mapping or np.any(np.asarray(buffer))):
            legacy = ann.get_data()
            legacy_info = (legacy or {}).get("info") or {}
            legacy_map = legacy_info.get("idToLabels") or {}
            if not mapping and not legacy_map:
                return {"data": buffer, "info": {"idToLabels": mapping}}   # annotator has not mapped the stage yet

            def _legacy_path(uid: int):
                value = legacy_map.get(str(uid))
                if value is None:
                    value = legacy_map.get(uid)
                return value

            present = np.unique(np.asarray(buffer).reshape(-1))
            mismatch = None
            for uid in present.tolist():
                if int(uid) <= 0:
                    continue
                ours = mapping.get(int(uid))
                theirs = _legacy_path(int(uid))
                if ours is None or theirs is None or str(ours) != str(theirs):
                    mismatch = (int(uid), ours, theirs)
                    break
            same_pixels = bool(np.array_equal(np.asarray(buffer), np.asarray(legacy.get("data"))))
            self._instance_map_verified = True
            self.log(f"capture    : fast instance readout verified: {len(mapping)} uids, "
                     f"map {'matches' if mismatch is None else f'DIFFERS at uid {mismatch[0]}: {mismatch[1]!r} != {mismatch[2]!r}'}, "
                     f"buffer {'matches' if same_pixels else 'DIFFERS FROM'} get_data")
            if mismatch is not None or not same_pixels:
                raise RuntimeError("fast instance readout disagrees with get_data(); using the legacy readout")
        return {"data": buffer, "info": {"idToLabels": mapping}}

    def _read_instance(self):
        if self.instance_readout != "fast":
            return self.annotators["instance"].get_data()
        try:
            return self._read_instance_fast()
        except Exception as exc:                                   # noqa: BLE001 - never lose a capture over it
            self.log(f"capture    : fast instance readout failed ({exc!r}); falling back to get_data() for this session")
            self.instance_readout = "legacy"
            return self.annotators["instance"].get_data()

    def _read_once(self, names) -> dict:
        data: dict = {}
        per: dict[str, float] = {}
        for name in names:
            t = time.perf_counter()
            data[name] = self._read_instance() if name == "instance" else self.annotators[name].get_data()
            per[name] = round((time.perf_counter() - t) * 1000.0, 2)
        self.last_read_ms = per
        return data

    def _read(self, names) -> dict:
        """The planes of `names` from their annotators; an empty frame (a new product or annotator) is re-stepped."""
        data = self._read_once(names)
        for _ in range(2):
            if _planes_ok(data, names):
                break
            self.log(f"capture    : empty frame; re-stepping {self.width}x{self.height}")
            self._step()
            data = self._read_once(names)
        if not _planes_ok(data, names):
            raise RuntimeError(f"annotators returned no pixels ({', '.join(names)})")
        return data

    def _rgba(self, rgb) -> np.ndarray:
        rgb = np.asarray(rgb)
        if rgb.ndim != 3 or rgb.shape[:2] != (self.height, self.width) or rgb.shape[2] < 4:
            raise ValueError(f"rgb shape {rgb.shape}, want ({self.height}, {self.width}, 4)")
        rgba = np.empty(rgb.shape[:2] + (4,), np.uint8)
        rgba[..., :3] = rgb[..., :3]
        rgba[..., 3] = 255
        return rgba

    # ---------------------------------------------------------------- path tracing
    def _enter_pathtrace(self, per_frame: int, total: int, denoise: bool) -> None:
        """Switch Kit's renderer to the RTX path tracer for `total` samples (a frame adds `per_frame`)."""
        import carb.settings

        cs = carb.settings.get_settings()
        if self._raster_mode is None:
            self._raster_mode = str(cs.get("/rtx/rendermode") or "RaytracedLighting")
            self.log(f"capture    : raster render mode is {self._raster_mode!r}; a path-traced capture switches "
                     f"/rtx/rendermode to PathTracing for its RGB step and back")
        cs.set("/rtx/pathtracing/clampSpp", int(per_frame))
        cs.set("/rtx/pathtracing/spp", int(per_frame))
        cs.set("/rtx/pathtracing/totalSpp", int(total))
        cs.set("/rtx/pathtracing/maxBounces", PT_BOUNCES)
        cs.set("/rtx/pathtracing/optixDenoiser/enabled", bool(denoise))
        # a fresh accumulation: only a change of the external frame counter restarts it
        self._pt_reset_before = cs.get(PT_RESET_KEY)
        cs.set(PT_RESET_KEY, True)
        cs.set(PT_COUNTER_KEY, int(cs.get(PT_COUNTER_KEY) or 0) + 1)
        cs.set("/rtx/rendermode", "PathTracing")

    def _leave_pathtrace(self) -> None:
        import carb.settings

        cs = carb.settings.get_settings()
        if self._raster_mode is not None:
            cs.set("/rtx/rendermode", self._raster_mode)
            cs.set(PT_RESET_KEY, bool(self._pt_reset_before))
            self._raster_dirty = True               # the raster pipeline restarts its history: the next RGB frame is a cut

    def _pathtrace_rgb(self, spp: int, denoise: bool) -> tuple[np.ndarray, dict]:
        """The RGB plane from the RTX path tracer, `spp` samples accumulated over one orchestrator step (it renders
        `totalSpp / spp-per-frame` frames when the mode is PathTracing), the OptiX denoiser on the last. Returns the
        rgb array and the path-trace timing/detail block. The mode is put back to raster on the way out."""
        self._check_pt_headroom()
        per, frames, total = pt_spp_split(spp)
        t0 = time.perf_counter()
        step_ms = read_ms = 0.0
        rgb = None
        self._enter_pathtrace(per, total, denoise)
        try:
            for attempt in range(4):
                t = time.perf_counter()
                self._step(rt_subframes=1, frames=frames)
                step_ms += (time.perf_counter() - t) * 1000.0
                t = time.perf_counter()
                data = self._read_once(["rgb"])
                read_ms += (time.perf_counter() - t) * 1000.0
                if _planes_ok(data, ["rgb"]):
                    arr = np.asarray(data["rgb"])
                    if arr.ndim == 3 and arr.shape[:2] == (self.height, self.width) and arr.shape[2] >= 4 \
                            and arr[..., :3].any():
                        rgb = arr
                        break
                self.log(f"capture    : empty path-traced frame; re-stepping ({attempt + 1}/4)")
        finally:
            self._leave_pathtrace()
        if rgb is None:
            raise RuntimeError("the path tracer returned no pixels")
        info = {"spp": int(spp), "spp_rendered": int(total), "spp_per_frame": int(per), "pt_frames": int(frames),
                "denoise": bool(denoise), "pt_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "pt_step_ms": round(step_ms, 1), "pt_read_ms": round(read_ms, 1)}
        return rgb, info

    # ---------------------------------------------------------------- the handler
    def _reject(self, request, code: str, message: str) -> CaptureReply:
        self.log(f"capture    : {request.capture} frame {request.frame} answered {code}: {message}")
        return CaptureReply(protocol.error_result_params(request.capture, code, message, frame=request.frame), [])

    def _capture_tiled(self, request, cam: dict, outs: list, width: int, height: int, grid, t_capture: float) -> CaptureReply:
        """A capture with a side above TILE_MAX_SIDE (up to 8192, like Unreal): the non-RGB planes of one render
        product per tile, each tile the same pose with its part of the film window (camera_projection), stitched exactly.
        Image-plane depth is the same for a pixel in any tile, so no seam correction exists or is needed; the instance
        ids are stitched before the labels are computed, so an instance that crosses tiles is one row whose area and box
        cover all of them. RGB is not tiled (an RGB camera renders at the server's --res, bridge.js). The request fails
        only when one tile product cannot be allocated (the GPU guard, answered `internal`)."""
        if "rgb" in outs:
            return self._reject(request, "bad_request",
                                f"rgb at {width}x{height}: sides above {TILE_MAX_SIDE} are tiled for the non-RGB outputs only")
        tw, th, tiles = grid
        guides = [o for o in GUIDES if o in outs]
        need_instance = "instance" in outs or "labels" in outs
        names = []
        if "depth" in outs or "semantic" in outs:
            names.append("depth")
        if "semantic" in outs or (need_instance and self.label_source != "instance"):
            names.append("semantic")
        if need_instance and self.label_source == "instance":
            names.append("instance")
        names += guides
        frames0 = self._frames
        first = self._open_product(tw, th, need_instance, guides)
        self._tile_product_at = time.monotonic()
        depth_max = min(cam["far"], self.depth_limit)
        full: dict = {}
        step_ms = read_ms = convert_ms = depth_ms = semantic_ms = albedo_ms = normal_ms = instance_ms = 0.0
        unmapped_total = 0
        map_stale = False

        def put(name, tile, x0, y0):
            if name not in full:
                full[name] = np.zeros((height, width) + tile.shape[2:], tile.dtype)
            paste_tile(full[name], tile, x0, y0)

        for (x0, y0, vw, vh) in tiles:
            near, far, fov_y, aspect, focal = self._apply_camera(cam, window=(width, height, x0, y0, tw, th))
            last_exc = None
            for attempt in range(3):
                t_step = time.perf_counter()
                self._step()
                step_ms += (time.perf_counter() - t_step) * 1000.0
                t_read = time.perf_counter()
                try:
                    data = self._read(names)
                    read_ms += (time.perf_counter() - t_read) * 1000.0
                    by = dict(self.last_read_ms)
                    t_conv = time.perf_counter()
                    tile_depth = None
                    if "depth" in names:
                        t = time.perf_counter()
                        tile_depth, depth_max = depth_plane(
                            np.asarray(data["depth"], dtype=np.float32).reshape(th, tw), far, self.depth_limit)
                        depth_ms += by.get("depth", 0.0) + (time.perf_counter() - t) * 1000.0
                    tile = {}
                    if "depth" in outs:
                        tile["depth"] = tile_depth
                    if "semantic" in outs:
                        t = time.perf_counter()
                        sem = data["semantic"]
                        tile["semantic"] = class_plane(np.asarray(sem["data"]).reshape(th, tw),
                                                       (sem.get("info") or {}).get("idToLabels") or {}, self.by_name,
                                                       tile_depth, depth_max, self.sky_id)
                        semantic_ms += by.get("semantic", 0.0) + (time.perf_counter() - t) * 1000.0
                    if "albedo" in outs:
                        t = time.perf_counter()
                        tile["albedo"] = albedo_plane(data["albedo"], (th, tw))
                        albedo_ms += by.get("albedo", 0.0) + (time.perf_counter() - t) * 1000.0
                    if "normal" in outs:
                        t = time.perf_counter()
                        tile["normal"] = normal_plane(data["normal"])
                        normal_ms += by.get("normal", 0.0) + (time.perf_counter() - t) * 1000.0
                    for label in ("albedo", "normal"):
                        if label in tile and tile[label].shape[:2] != (th, tw):
                            raise ValueError(f"{label} shape {tile[label].shape}, want ({th}, {tw}, 4)")
                    if need_instance:
                        t = time.perf_counter()
                        if self.label_source == "instance":
                            inst = data.get("instance") or {}
                            ids, unmapped = self.labels.instance_ids(inst.get("data"), inst.get("info") or {}, tw, th)
                            if unmapped and self.instance_readout == "fast":
                                ids, unmapped = self._remap_stale_instance(request, inst, unmapped)
                                map_stale = True
                        else:
                            sem = data.get("semantic") or {}
                            ids, unmapped = self.labels.instance_ids_from_semantic(
                                sem.get("data"), sem.get("info") or {}, tw, th)
                        tile["ids"] = ids
                        instance_ms += (time.perf_counter() - t) * 1000.0
                    convert_ms += (time.perf_counter() - t_conv) * 1000.0
                except Exception as exc:                       # noqa: BLE001 - retry the tile's render, then propagate
                    last_exc = exc
                    self.log(f"capture    : {request.capture} tile ({x0},{y0}) failed ({exc!r}); re-stepping ({attempt + 1}/3)")
                    continue
                break
            else:
                raise last_exc
            unmapped_total += int(unmapped) if need_instance else 0
            for name, plane in tile.items():
                put(name, plane, x0, y0)
        planes = {}
        for name, encode in (("depth", protocol.depth_f32), ("semantic", protocol.class_u8),
                             ("albedo", protocol.rgba8), ("normal", protocol.rgba8)):
            if name in outs:
                planes[name] = encode(full.pop(name))         # each full-frame plane is released as its blob is built
        labels = None
        instance_px = 0
        if need_instance:
            ids_full = full.pop("ids")
            instance_px = int(np.count_nonzero(ids_full))
            self.labels.last_stats["unmapped_uid_px"] = unmapped_total
            if "instance" in outs:
                planes["instance"] = protocol.instance_rgba8_from_ids(ids_full, shape=(height, width))
            if "labels" in outs:
                t = time.perf_counter()
                labels = self.labels.labels_block(request, ids_full, width, height)
                instance_ms += (time.perf_counter() - t) * 1000.0
            del ids_full
        self._tile_product_at = time.monotonic()             # (a slow capture must not have the product released at once)
        msg = {"step_ms": round(step_ms, 1), "read_ms": round(read_ms, 1), "convert_ms": round(convert_ms, 1),
               "subframes": self.rt_subframes, "first": bool(first), "fov_y_deg": round(fov_y, 3),
               "aspect": round(aspect, 4), "focal_mm": round(focal, 4), "near": near, "far": far,
               "tiled": True, "tiles": len(tiles), "tile_size": [tw, th], "renders": self._frames - frames0,
               "render_mode": "raster"}
        if "depth" in names:
            msg["depth_ms"] = round(depth_ms, 1)
        for name, ms in (("semantic", semantic_ms), ("albedo", albedo_ms), ("normal", normal_ms)):
            if name in outs:
                msg[name + "_ms"] = round(ms, 1)
        if need_instance:
            msg["instance_ms"] = round(instance_ms, 2)
            msg["instance_px"] = instance_px
            if unmapped_total:
                msg["instance_unknown_px"] = int(unmapped_total)
            if map_stale:
                msg["instance_map_stale"] = True
        elapsed = (time.perf_counter() - t_capture) * 1000.0
        msg["total_ms"] = round(elapsed, 1)
        params, blobs = protocol.build_result(request, planes, labels=labels,
                                              depth_max=depth_max if "depth" in outs else None, timing=msg)
        self.captures += 1
        self.log(f"capture    : {request.capture} frame={request.frame} {width}x{height} in {len(tiles)} tiles of "
                 f"{tw}x{th}: {elapsed:.0f} ms (step {step_ms:.0f}, read {read_ms:.0f}, convert {convert_ms:.0f})")
        return CaptureReply(params, blobs)

    def __call__(self, request) -> CaptureReply:
        t_capture = time.perf_counter()
        outs = [str(o) for o in request.outputs]
        width, height = self._clamp_size(request.width, request.height)
        request.width, request.height = width, height
        try:
            cam = parse_camera(request.camera, width, height, request.fov)
        except BadRequest as exc:
            return self._reject(request, "bad_request", str(exc))
        cam["far"] = max(cam["far"], self.far_m)
        unsupported = [o for o in outs if o not in self.served + GUIDES]
        if unsupported:
            return self._reject(request, "unsupported_output",
                                f"this renderer serves {', '.join(self.served)} and the guides {', '.join(GUIDES)}; "
                                f"asked for {', '.join(unsupported)}")
        grid = tile_grid(width, height, request_tile_side(request))
        if grid is not None:
            return self._capture_tiled(request, cam, outs, width, height, grid, t_capture)

        pathtrace = request.mode == "pathtrace" and "rgb" in outs
        guides = [o for o in GUIDES if o in outs]
        need_instance = "instance" in outs or "labels" in outs
        raster_rgb = "rgb" in outs and not pathtrace          # a path-traced capture reads its RGB from the PT step
        names = []                                            # the annotators this capture's raster step reads
        if raster_rgb:
            names.append("rgb")
        if "depth" in outs or "semantic" in outs:             # (the semantic plane needs the depth for the sky)
            names.append("depth")
        if "semantic" in outs or (need_instance and self.label_source != "instance"):
            names.append("semantic")
        if need_instance and self.label_source == "instance":
            names.append("instance")
        names += guides
        frames0 = self._frames
        first = self._open_product(width, height, need_instance, guides)
        self._tile_product_at = None                          # the product serves ordinary captures now: never idle-released

        t_pose0 = time.perf_counter()
        near, far, fov_y, aspect, focal = self._apply_camera(cam)
        t_pose = time.perf_counter()
        key = (tuple(request.sensors), width, height, "pathtrace" if pathtrace else "raster")
        cut = pose_jump(self._last_pose.get(key), cam["pos"], cam["quat"],
                        max(CUT_DISTANCE_M, self.cut_height_share * cam["pos"][1]))
        if raster_rgb and self._raster_dirty:           # the first raster RGB frame after a path-traced capture
            cut, self._raster_dirty = True, False
        exposure_block = None
        prepare_ms = 0.0
        warm_passes = 0
        if self.exposure_time is not None:
            import carb.settings
            ev = float((request.exposure or {}).get("compensation") or 0.0)
            carb.settings.get_settings().set(EXPOSURE_KEY, self.exposure_time * 2.0 ** ev)
        if self.exposure is not None:
            # the group's camera EV is written before the step, from the previous readback's meter
            exposure_block = self.exposure.prepare(request)
            prepare_ms = (time.perf_counter() - t_pose) * 1000.0
            if exposure_block.get("exposure_cut") and exposure_block["exposure_mode"] == "auto" and raster_rgb:
                # Unreal meters up to WarmFramesOnCut frames after a cut so the first delivered frame is not stale;
                # here at most `warm_passes` step+read+meter passes (each costs one capture step)
                for _ in range(max(0, int(self.exposure.warm_passes))):
                    self._step()
                    warm_rgb = np.asarray(self.annotators["rgb"].get_data())
                    if warm_rgb.ndim != 3 or warm_rgb.shape[:2] != (self.height, self.width):
                        break
                    m = self.exposure.meter(warm_rgb, request)
                    warm_passes += 1
                    exposure_block = self.exposure.prepare(request)
                    if abs(m["ev"] - m["prev_ev"]) < 1e-6:
                        break
                exposure_block["exposure_cut"] = True
                exposure_block["exposure_warm_passes"] = warm_passes
        # Unreal's warm frames before the read (UECapture.cpp:77-89): `warm` when the request has it, else 16 after a
        # cut and 1 otherwise; a step renders rt_subframes frames and the read step is one, so the extra steps are
        # those the frames need beyond it (none for the default 1 at rt_subframes 2). The path tracer's accumulation
        # replaces them (its own `spp` frames).
        warm_frames = warm_extra = 0
        if not pathtrace:
            if raster_rgb:
                warm_frames = WARM_ON_CUT if cut else WARM_DEFAULT
            if request.warm is not None:      # a request's `warm` overrides, with or without RGB (ValdradaCapture.cpp:80-81)
                warm_frames = request.warm
            warm_extra = warm_steps(warm_frames, self.rt_subframes, done=warm_passes + (1 if first else 0))
            for _ in range(warm_extra):
                self._step()
        t_apply = time.perf_counter()
        warm_ms = (t_apply - t_pose) * 1000.0 - prepare_ms
        depth_max = min(far, self.depth_limit)
        # One re-render retry: Kit's semantic label table occasionally fails an internal lookup on a single frame
        # (measured: 4 of 200 frames, IndexError) and the same frame renders clean on the next step. A failed
        # capture means the core gets no sensor data for that tick, so retrying here is what keeps the frame
        # contract (an error after three identical failures still propagates).
        last_exc = None
        for attempt in range(3):
            step_ms = 0.0
            t_step_end = t_apply
            if names:
                t_step0 = time.perf_counter()
                self._step()
                t_step_end = time.perf_counter()
                step_ms = (t_step_end - t_step0) * 1000.0
            t_read0 = time.perf_counter()
            try:
                data = self._read(names) if names else {}
                read_ms = (time.perf_counter() - t_read0) * 1000.0
                read_by = dict(self.last_read_ms) if names else {}
                t_conv0 = time.perf_counter()
                rgb = data.get("rgb")
                rgba = rgb_convert_ms = None
                if raster_rgb:
                    rgba = self._rgba(rgb)
                    rgb_convert_ms = (time.perf_counter() - t_conv0) * 1000.0
                depth_cur = depth_out = cls = albedo = normal = None
                depth_ms = semantic_ms = albedo_ms = normal_ms = 0.0
                depth_stale = False
                if "depth" in names:
                    t = time.perf_counter()
                    depth_cur, depth_max = depth_plane(
                        np.asarray(data["depth"], dtype=np.float32).reshape(self.height, self.width), far, self.depth_limit)
                    depth_out = depth_cur
                    if self.stale_depth_debug:
                        prev, self._prev_depth = self._prev_depth, depth_cur.copy()
                        if prev is not None and prev.shape == depth_cur.shape:
                            depth_out = prev
                            depth_stale = True
                    depth_ms = read_by.get("depth", 0.0) + (time.perf_counter() - t) * 1000.0
                if "semantic" in outs:
                    t = time.perf_counter()
                    sem = data["semantic"]
                    cls = class_plane(np.asarray(sem["data"]).reshape(self.height, self.width),
                                      (sem.get("info") or {}).get("idToLabels") or {}, self.by_name, depth_cur,
                                      depth_max, self.sky_id)
                    semantic_ms = read_by.get("semantic", 0.0) + (time.perf_counter() - t) * 1000.0
                if "albedo" in outs:
                    t = time.perf_counter()
                    albedo = albedo_plane(data["albedo"], (self.height, self.width))
                    albedo_ms = read_by.get("albedo", 0.0) + (time.perf_counter() - t) * 1000.0
                if "normal" in outs:
                    t = time.perf_counter()
                    normal = normal_plane(data["normal"])
                    normal_ms = read_by.get("normal", 0.0) + (time.perf_counter() - t) * 1000.0
                for label, plane in (("albedo", albedo), ("normal", normal)):
                    if plane is not None and plane.shape[:2] != (self.height, self.width):
                        raise ValueError(f"{label} shape {plane.shape}, want ({self.height}, {self.width}, 4)")
                instance_ids = None
                labels = None
                instance_ms = labels_ms = 0.0
                map_stale = self._map_repaired
                self._map_repaired = False
                if need_instance:
                    t_inst0 = time.perf_counter()
                    if self.label_source == "instance":
                        inst = data.get("instance") or {}
                        instance_ids, unmapped = self.labels.instance_ids(
                            inst.get("data"), inst.get("info") or {}, self.width, self.height)
                        if unmapped and self.instance_readout == "fast":
                            instance_ids, unmapped = self._remap_stale_instance(request, inst, unmapped)
                            map_stale = True
                    else:
                        sem = data.get("semantic") or {}
                        instance_ids, _ = self.labels.instance_ids_from_semantic(
                            sem.get("data"), sem.get("info") or {}, self.width, self.height)
                    instance_ms = (time.perf_counter() - t_inst0) * 1000.0
                    if "labels" in outs:
                        t_lab0 = time.perf_counter()
                        labels = self.labels.labels_block(request, instance_ids, self.width, self.height)
                        labels_ms = (time.perf_counter() - t_lab0) * 1000.0
                convert_ms = (time.perf_counter() - t_conv0) * 1000.0
            except Exception as exc:                          # noqa: BLE001 - retry the render, then propagate
                last_exc = exc
                self.log(f"capture    : {request.capture} frame {request.frame} failed ({exc!r}); "
                         f"re-stepping ({attempt + 1}/3)")
                continue
            break
        else:
            raise last_exc
        pt = None
        if pathtrace:
            rgb, pt = self._pathtrace_rgb(request.spp, request.denoise)
            t = time.perf_counter()
            rgba = self._rgba(rgb)
            rgb_convert_ms = (time.perf_counter() - t) * 1000.0
            convert_ms += rgb_convert_ms
            if not names:                                     # nothing but the path-traced RGB: its step is the step
                step_ms, read_ms, read_by = pt["pt_step_ms"], pt["pt_read_ms"], {"rgb": pt["pt_read_ms"]}
        t_meter = time.perf_counter()
        exposure_meter = None
        if self.exposure is not None and "rgb" in outs:
            exposure_meter = self.exposure.meter(rgb, request)         # Unreal meters the just-read RGB, once
        meter_ms = (time.perf_counter() - t_meter) * 1000.0
        planes = {}
        if "rgb" in outs:
            planes["rgb"] = protocol.rgba8(rgba)
        if "semantic" in outs:
            planes["semantic"] = protocol.class_u8(cls)
        if "depth" in outs:                       # the core's ground fill or a depth sensor asked for it
            planes["depth"] = protocol.depth_f32(depth_out)
        if "instance" in outs:
            if instance_ids is None:
                raise RuntimeError("instance output requested without an instance plane")
            planes["instance"] = protocol.instance_rgba8_from_ids(instance_ids, shape=(self.height, self.width))
        if albedo is not None:
            planes["albedo"] = protocol.rgba8(albedo)
        if normal is not None:
            planes["normal"] = protocol.rgba8(normal)
        msg = {
            "step_ms": round(step_ms, 1), "read_ms": round(read_ms, 1), "convert_ms": round(convert_ms, 1),
            "subframes": self.rt_subframes, "first": bool(first),
            "fov_y_deg": round(fov_y, 3), "aspect": round(aspect, 4), "focal_mm": round(focal, 4),
            "near": near, "far": far,
        }
        msg["read_ms_by"] = read_by
        msg["pose_ms"] = round((t_pose - t_pose0) * 1000.0, 2)
        msg["prepare_ms"] = round(prepare_ms, 2)
        msg["warm_ms"] = round(warm_ms, 2)
        # Unreal's timing keys (UECapture.cpp:262-321,397): the RGB plane's renders, read back and total, then each plane
        if "rgb" in outs:
            if pt is not None:
                render_ms, readback_ms = pt["pt_step_ms"], pt["pt_read_ms"]
            else:
                render_ms, readback_ms = (t_step_end - t_apply) * 1000.0 + warm_ms, read_by.get("rgb", 0.0)
            msg["render_ms"] = round(render_ms, 1)
            msg["readback_ms"] = round(readback_ms, 1)
            msg["rgb_ms"] = round(render_ms + readback_ms + (rgb_convert_ms or 0.0) + meter_ms, 1)
        msg["renders"] = self._frames - frames0
        if "depth" in names:
            msg["depth_ms"] = round(depth_ms, 1)
        if "semantic" in outs:
            msg["semantic_ms"] = round(semantic_ms, 1)
        if "albedo" in outs:
            msg["albedo_ms"] = round(albedo_ms, 1)
        if "normal" in outs:
            msg["normal_ms"] = round(normal_ms, 1)
        msg["render_mode"] = "pathtrace" if pathtrace else "raster"
        msg["cut"] = bool(cut)
        msg["warm_frames"] = int(warm_frames)
        msg["warm_steps"] = int(warm_extra)
        msg["burst"] = bool(request.burst)
        if pt is not None:
            msg.update(pt)
        if exposure_block:
            msg.update(exposure_block)
        if exposure_meter:
            msg["exposure_median"] = int(exposure_meter["median"])
            msg["exposure_meter_ms"] = round(float(exposure_meter["meter_ms"]), 3)
            msg["exposure_samples"] = int(exposure_meter["samples"])
            msg["exposure_next_ev"] = round(float(exposure_meter["ev"]), 4)
        if need_instance:
            msg["instance_ms"] = round(instance_ms, 2)
            msg["labels_ms"] = round(labels_ms, 2)
            msg["instance_map_rebuilds"] = self.instance_map_rebuilds
            if map_stale:
                msg["instance_map_stale"] = True
            msg["instance_px"] = int(self.labels.last_stats.get("instance_px", 0))
            if self.labels.last_stats.get("unmapped_uid_px"):
                msg["instance_unknown_px"] = int(self.labels.last_stats["unmapped_uid_px"])
        if self.stale_depth_debug:
            msg["depth_stale"] = depth_stale
        elapsed = (time.perf_counter() - t_capture) * 1000.0
        msg["total_ms"] = round(elapsed, 1)
        params, blobs = protocol.build_result(request, planes, labels=labels,
                                              depth_max=depth_max if "depth" in outs else None, timing=msg)
        self._last_pose[key] = (cam["pos"], cam["quat"])
        if len(self._last_pose) > MAX_POSE_KEYS:
            self._last_pose.pop(next(iter(self._last_pose)))
        self.captures += 1
        if first or self.first_capture_ms is None:
            self.first_capture_ms = elapsed
            self.log(f"capture    : FIRST {request.capture} frame={request.frame} {self.width}x{self.height} "
                     f"{elapsed:.0f} ms (step {step_ms:.0f}, read {read_ms:.0f}, convert {convert_ms:.0f})")
        elif self.captures % 20 == 0:
            self.log(f"capture    : {request.capture} frame={request.frame} {elapsed:.0f} ms "
                     f"(step {step_ms:.0f}, read {read_ms:.0f}, convert {convert_ms:.0f})")
        return CaptureReply(params, blobs)
