"""The valdrada.render/0 messages and output-plane formats (docs/specs/render-protocol.md, docs/reference/wire-protocol.md).

Builders for what the renderer sends (hello, render.loaded, render.result) and parsers for what it receives
(render.load, render.state, render.capture, ERROR replies). The plane encoders write the protocol's own formats, rows
top to bottom: rgba8, class_u8, instance_rgba8 and little-endian depth_f32. Instance ids and codes follow
perception/segRender.js: a pixel holds ``code = r + g*256 + b*65536`` and the API decodes ``id = code * 5029001 mod
2^24``, so this side writes ``code = id * 3635641 mod 2^24``.

Standard library plus numpy; no Kit or USD.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

RENDER_PROTOCOL = "valdrada.render/0"
RENDERER = "omniverse"
VERSION = "valdrada_omni 0.1.0"

METHOD_HELLO = "render.hello"
METHOD_LOADED = "render.loaded"
METHOD_RESULT = "render.result"

EVENT_STATE = "render.state"
EVENT_LOAD = "render.load"
EVENT_CAPTURE = "render.capture"

OUTPUTS = ("rgb", "semantic", "instance", "depth", "labels")
OUT_FORMAT = {"rgb": "rgba8", "semantic": "class_u8", "instance": "instance_rgba8",
              "depth": "depth_f32", "labels": "labels"}

ID_MUL = 3_635_641          # segRender.js ID_MUL: label -> instance code
ID_INV = 5_029_001          # segRender.js ID_INV: instance code -> label (the API decodes with it)
ID_MOD = 1 << 24

DEFAULT_MAX_SIZE = (3840, 2160)        # what the hello declares, as Unreal's does (UEClient.cpp:218-219)
ACCEPT_MAX_SIZE = 8192                 # what a capture may ask for: Unreal clamps each side to 1..8192 (UECapture.cpp:28-29)
GUIDE_OUTPUTS = ("albedo", "normal")   # denoiser guides: served, never announced (UECapture.cpp:50-56,160-173)
GUIDE_FORMAT = {"albedo": "rgba8", "normal": "rgba8"}
MAX_SPP = 4096                         # the path tracer's samples per pixel, clamped like UECapture.cpp:63


# ---------------------------------------------------------------- dataclasses
@dataclass
class LoadSet:
    """One render.load (also the hello answer's `load`)."""

    frame: int = 0
    seq: int | None = None
    centre: tuple[float, ...] = ()
    tier: str | None = None
    cells: list[str] = field(default_factory=list)
    cells_missing: list[str] = field(default_factory=list)
    chunks: list[str] = field(default_factory=list)
    fading: list = field(default_factory=list)
    landmarks: list = field(default_factory=list)
    tiles: list[str] = field(default_factory=list)
    cameras: list[tuple[float, float]] = field(default_factory=list)    # x, z of every camera (a hello with load_cameras)
    raw: dict = field(default_factory=dict, repr=False, compare=False)


@dataclass
class StateEvent:
    """One render.state: env/view, the adds and removes, and the ATRK v1 frame-block blob."""

    frame: int = 0
    timestamp: float = 0.0
    dt: float = 0.0
    env: dict = field(default_factory=dict)
    view: dict = field(default_factory=dict)
    adds: list[dict] = field(default_factory=list)
    removes: list[int] = field(default_factory=list)
    signals: list[dict] | None = None     # the junction list, sent when it changes
    props: list[list] | None = None       # [id, model, x, y, z, qx, qy, qz, qw, spin] of every prop, sent when the set changes
    blobs: list[bytes] = field(default_factory=list)
    raw: dict = field(default_factory=dict, repr=False, compare=False)


@dataclass
class CaptureRequest:
    """One render.capture: the group, its camera in the renderer's frame, and the outputs to return."""

    capture: int = 0
    frame: int = 0
    timestamp: float = 0.0
    primary: bool = False
    sensors: list[int] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    width: int = 0
    height: int = 0
    fov: float = 90.0
    transform: dict = field(default_factory=dict)
    camera: dict = field(default_factory=dict)
    amodal: int = 0
    min_pixels: int = 30
    exposure: dict = field(default_factory=lambda: {"mode": "auto", "compensation": 0})
    mode: str | None = None              # "pathtrace" on a path-traced camera; anything else is the raster frame
    spp: int = 1                         # path-tracer samples per pixel, 1..4096
    denoise: bool = True                 # the path tracer's denoiser on the last sample
    warm: int | None = None              # frames rendered before the one read (None: 16 after a cut, else the default)
    burst: bool = False                  # the warm frames in one tick (this renderer always renders them in one call)
    raw: dict = field(default_factory=dict, repr=False, compare=False)


@dataclass
class HelloResult:
    """The core's answer to render.hello."""

    protocol: str = ""
    api_version: str = ""
    geo_origin: dict = field(default_factory=dict)
    frame: int = 0
    timestamp: float = 0.0
    classes: list[dict] = field(default_factory=list)
    vehicle_kinds: list[dict] = field(default_factory=list)
    walker_variants: list[dict] = field(default_factory=list)
    train_kinds: list[str] = field(default_factory=list)
    env: dict = field(default_factory=dict)
    view: dict = field(default_factory=dict)
    load: LoadSet | None = None
    formats: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict, repr=False, compare=False)


@dataclass
class ErrorReply:
    id: int | None = None
    code: str = "internal"
    message: str | None = None


# ---------------------------------------------------------------- senders


def hello_params(outputs: Iterable[str] = OUTPUTS, *, renderer: str = RENDERER, version: str = VERSION,
                 max_size: Sequence[int] = DEFAULT_MAX_SIZE, tier: str = "high", amodal: bool = True,
                 gpu: str | None = None, load_cameras: bool = False) -> dict:
    """The render.hello params: what this renderer can serve, in the protocol's field names. `gpu` (the name of the GPU
    Kit renders on, from the host) is left out when None; this module reads no device state."""
    params = {
        "protocol": RENDER_PROTOCOL,
        "renderer": renderer,
        "version": version,
        "outputs": list(outputs),
        "max_size": [int(max_size[0]), int(max_size[1])],
        "tier": tier,
        "amodal": bool(amodal),
    }
    if gpu:
        params["gpu"] = str(gpu)
    if load_cameras:
        params["load_cameras"] = True          # the load sets carry the cameras' x/z (a tile renderer rings tiles round them)
    return params


def loaded_params(frame: int, seq: int | None = None, pending: int = 0, resident: Mapping | None = None) -> dict:
    """render.loaded: `seq` must echo the load set's or the core ignores the answer."""
    p: dict[str, Any] = {"frame": int(frame), "pending": int(pending)}
    if seq is not None:
        p["seq"] = int(seq)
    if resident is not None:
        p["resident"] = dict(resident)
    return p


def result_params(capture: int, frame: int, width: int, height: int, outputs: Sequence[str], *,
                  labels: Mapping | None = None, depth_max: float | None = None,
                  timing: Mapping | None = None) -> dict:
    """render.result params. Blobs travel separately, in `outputs` order, labels excluded."""
    return {
        "capture": int(capture),
        "frame": int(frame),
        "width": int(width),
        "height": int(height),
        "outputs": list(outputs),
        "labels": dict(labels) if labels is not None else None,
        "depth_max": depth_max,
        "timing": dict(timing) if timing is not None else None,
    }


def error_result_params(capture: int, code: str, message: str | None = None, frame: int | None = None) -> dict:
    """render.result for a capture this renderer cannot serve (section 8: `unsupported_output`)."""
    p: dict[str, Any] = {"capture": int(capture)}
    if frame is not None:
        p["frame"] = int(frame)
    err: dict[str, Any] = {"code": str(code)}
    if message is not None:
        err["message"] = str(message)
    p["error"] = err
    return p


def build_result(request: CaptureRequest | Mapping, planes: Mapping[str, Any], *, labels: Mapping | None = None,
                 depth_max: float | None = None, timing: Mapping | None = None) -> tuple[dict, list[bytes]]:
    """(params, blobs) for one capture, blobs in `outputs` order and labels excluded."""
    req = request if isinstance(request, CaptureRequest) else parse_capture(request)
    blobs: list[bytes] = []
    for output in req.outputs:
        if output == "labels":
            continue
        if output not in planes or planes[output] is None:
            raise KeyError(f"capture {req.capture} asks for {output} and no plane was given")
        blob = planes[output]
        blobs.append(blob if isinstance(blob, (bytes, bytearray, memoryview)) else bytes(blob))
    params = result_params(req.capture, req.frame, req.width, req.height, req.outputs,
                           labels=labels, depth_max=depth_max, timing=timing)
    return params, blobs


# ---------------------------------------------------------------- plane formats
def rgba8(pixels: Any) -> bytes:
    """An H x W x 4 uint8 array (rows top to bottom) as the protocol's rgba8 blob."""
    a = np.asarray(pixels)
    if a.dtype != np.uint8 or a.ndim != 3 or a.shape[2] != 4:
        raise ValueError(f"rgba8 needs H x W x 4 uint8, got {a.shape} {a.dtype}")
    return np.ascontiguousarray(a).tobytes()


def class_u8(classes: Any) -> bytes:
    """An H x W uint8 array of semantic class ids."""
    a = np.asarray(classes)
    if a.dtype != np.uint8 or a.ndim != 2:
        raise ValueError(f"class_u8 needs H x W uint8, got {a.shape} {a.dtype}")
    return np.ascontiguousarray(a).tobytes()


def depth_f32(depth_m: Any) -> bytes:
    """An H x W float32 array of metres along the view axis, little-endian."""
    a = np.ascontiguousarray(np.asarray(depth_m, dtype="<f4"))
    if a.ndim != 2:
        raise ValueError(f"depth_f32 needs H x W, got {a.shape}")
    return a.tobytes()


def code_for_id(instance_id: Any) -> np.ndarray:
    """The instance code a label id is drawn as: id * 3635641 mod 2^24 (segRender.js ID_MUL)."""
    ids = np.asarray(instance_id, dtype=np.uint64)
    return ((ids * ID_MUL) % ID_MOD).astype(np.uint32)


def id_for_code(code: Any) -> np.ndarray:
    """The label id the API decodes from a code: code * 5029001 mod 2^24 (segRender.js ID_INV)."""
    codes = np.asarray(code, dtype=np.uint64)
    return ((codes * ID_INV) % ID_MOD).astype(np.uint32)


def instance_rgba8(codes: Any, shape: tuple[int, int] | None = None) -> bytes:
    """An H x W array of instance codes packed as r, g, b and alpha 255."""
    c = np.asarray(codes, dtype=np.uint32)
    if shape is None:
        if c.ndim != 2:
            raise ValueError(f"instance_rgba8 needs H x W codes or an explicit shape, got {c.shape}")
        shape = c.shape
    else:
        c = c.reshape(shape)
    out = np.empty((shape[0], shape[1], 4), dtype=np.uint8)
    out[..., 0] = c & 0xFF
    out[..., 1] = (c >> 8) & 0xFF
    out[..., 2] = (c >> 16) & 0xFF
    out[..., 3] = 255
    return out.tobytes()


def instance_rgba8_from_ids(instance_ids: Any, shape: tuple[int, int] | None = None) -> bytes:
    """Label ids packed as instance codes (the renderer's side of the mapping)."""
    return instance_rgba8(code_for_id(instance_ids), shape=shape)


# ---------------------------------------------------------------- parsers
def _obj(msg: Any) -> Mapping:
    return msg.json if hasattr(msg, "json") else msg


def _blobs(msg: Any) -> list[bytes]:
    return list(getattr(msg, "blobs", ()) or ())


def _dict(v: Any) -> dict:
    return dict(v) if isinstance(v, Mapping) else {}


def parse_load(msg: Any) -> LoadSet:
    p = _obj(msg)
    return LoadSet(
        frame=int(p.get("frame", 0)),
        seq=int(p["seq"]) if p.get("seq") is not None else None,
        centre=tuple(p.get("centre") or ()),
        tier=p.get("tier"),
        cells=list(p.get("cells") or ()),
        cells_missing=list(p.get("cells_missing") or ()),
        chunks=list(p.get("chunks") or ()),
        fading=list(p.get("fading") or ()),
        landmarks=list(p.get("landmarks") or ()),
        tiles=list(p.get("tiles") or ()),
        cameras=[(float(c[0]), float(c[1])) for c in (p.get("cameras") or ()) if isinstance(c, (list, tuple)) and len(c) >= 2],
        raw=_dict(p),
    )


def parse_state(msg: Any) -> StateEvent:
    p = _obj(msg)
    actors = p.get("actors") or {}
    adds = list(actors.get("add") or ()) if isinstance(actors, Mapping) else []
    removes = [int(v) for v in (actors.get("remove") or ())] if isinstance(actors, Mapping) else []
    return StateEvent(
        frame=int(p.get("frame", 0)),
        timestamp=float(p.get("timestamp", 0.0)),
        dt=float(p.get("dt", 0.0)),
        env=_dict(p.get("env")),
        view=_dict(p.get("view")),
        adds=adds,
        removes=removes,
        signals=list(p["signals"]) if isinstance(p.get("signals"), (list, tuple)) else None,
        props=list(p["props"]) if isinstance(p.get("props"), (list, tuple)) else None,
        blobs=_blobs(msg),
        raw=_dict(p),
    )


def _int(value: Any, default: int) -> int:
    """An int field the way a lenient JSON reader takes it: a bad value is the default, not an exception."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_capture(msg: Any) -> CaptureRequest:
    """A render.capture. A malformed scalar field is its default, never an exception (the dispatch loop would lose the
    capture); the camera block is kept as it came, so the handler answers a missing or malformed one with
    `bad_request` (UECapture.cpp:36)."""
    p = _obj(msg)
    warm = _int(p.get("warm"), -1) if p.get("warm") is not None else -1
    return CaptureRequest(
        capture=_int(p.get("capture"), 0),
        frame=_int(p.get("frame"), 0),
        timestamp=_float(p.get("timestamp"), 0.0),
        primary=bool(p.get("primary")),
        sensors=[_int(v, 0) for v in (p.get("sensors") or ()) if isinstance(v, (int, float))],
        outputs=[str(v) for v in (p.get("outputs") or ())],
        width=_int(p.get("width"), 0),
        height=_int(p.get("height"), 0),
        fov=_float(p.get("fov"), 90.0),
        transform=_dict(p.get("transform")),
        camera=_dict(p.get("camera")),
        amodal=_int(p.get("amodal"), 0),
        min_pixels=_int(p.get("min_pixels"), 30),
        exposure=_dict(p.get("exposure")) or {"mode": "auto", "compensation": 0},
        mode=p.get("mode") if isinstance(p.get("mode"), str) else None,
        spp=min(MAX_SPP, max(1, _int(p.get("spp"), 1))),
        denoise=True if p.get("denoise") is None else bool(p.get("denoise")),
        warm=warm if warm >= 0 else None,
        burst=bool(p.get("burst")),
        raw=_dict(p),
    )


def parse_hello(msg: Any) -> HelloResult:
    r = _obj(msg)
    if "result" in r and isinstance(r["result"], Mapping):
        r = r["result"]
    load = r.get("load")
    return HelloResult(
        protocol=str(r.get("protocol", "")),
        api_version=str(r.get("api_version", "")),
        geo_origin=_dict(r.get("geo_origin")),
        frame=int(r.get("frame", 0)),
        timestamp=float(r.get("timestamp", 0.0)),
        classes=list(r.get("classes") or ()),
        vehicle_kinds=list(r.get("vehicle_kinds") or ()),
        walker_variants=list(r.get("walker_variants") or ()),
        train_kinds=list(r.get("train_kinds") or ()),
        env=_dict(r.get("env")),
        view=_dict(r.get("view")),
        load=parse_load(load) if isinstance(load, Mapping) else None,
        formats=_dict(r.get("formats")),
        raw=_dict(r),
    )


def parse_error(msg: Any) -> ErrorReply | None:
    """The ERROR reply in a message, or None."""
    p = _obj(msg)
    err = p.get("error") if isinstance(p, Mapping) else None
    if not isinstance(err, Mapping):
        return None
    return ErrorReply(id=p.get("id"), code=str(err.get("code", "internal")),
                      message=err.get("message"))


def is_event(msg: Any, name: str | None = None) -> bool:
    p = _obj(msg)
    ev = p.get("event") if isinstance(p, Mapping) else None
    return ev is not None and (name is None or ev == name)


def is_hello_result(msg: Any) -> bool:
    p = _obj(msg)
    r = p.get("result")
    return isinstance(r, Mapping) and "protocol" in r


def class_names(hello: HelloResult | Mapping | Any) -> dict[int, str]:
    """The hello's segmentation table as id -> class name."""
    h = hello if isinstance(hello, HelloResult) else parse_hello(hello)
    out: dict[int, str] = {}
    for row in h.classes:
        if isinstance(row, Mapping) and "id" in row:
            out[int(row["id"])] = str(row.get("name", ""))
    return out
