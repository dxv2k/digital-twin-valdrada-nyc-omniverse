# The render protocol's core side (docs/specs/render-protocol.md, valdrada.render/0): what the headless core sends a
# renderer client (the Omniverse renderer, or any client of the protocol) and what it takes back.

from __future__ import annotations

import asyncio
import json
import math
import os
from pathlib import Path
import time
from typing import Any, Callable

import numpy as np

from core.streaming.stream import (
    StreamManager,
    normalize_cells,
    normalize_landmarks,
    normalize_lod,
    tier_params,
)
from core.tracks.format import frame_block
from core.tracks.recorder import TrackRecorder
from sim.shared.geo import TILE
from sim.shared.math3d import Mat4, Quat, Vec3
from sim.sim.fleet24 import KIND24, R1D_FLEET_FNS, hash_24

RENDER_PROTOCOL = "valdrada.render/0"
RADIUS = float(os.environ.get("VALDRADA_RENDER_RADIUS") or 300)
PARKED_EXTRA = 50.0
API_IDS_BELOW = 1000000
CROWD_IDS_FROM = 2000000      # world.set_crowd: person n is drawn as walker CROWD_IDS_FROM + n
CROWD_WALK_V = 0.6            # m/s: slower than this the walk blends into standing
IDLE_STATE_MS = 100.0
LOAD_CAM_Q = 64
CAPTURE_TIMEOUT_MS = float(os.environ.get("VALDRADA_CAPTURE_TIMEOUT_MS") or 180000)
CELLCACHE = os.environ.get("VALDRADA_CELLCACHE") or "/data0/projectnyc_aux/cellcache"
OUT_FORMAT = {
    "rgb": "rgba8",
    "semantic": "class_u8",
    "instance": "instance_rgba8",
    "depth": "depth_f32",
    "labels": "labels",
}

GROUND_TOL = 0.3
KERB_STEP = 0.06
EDGE = 8.0
KIND_CLASS = {
    "asphalt": 3,
    "sidewalk": 4,
    "busred": 10,
    "gutter": 11,
    "brick": 13,
    "plaza": 13,
    "path": 14,
    "gravel": 14,
    "grass": 16,
    "grassU": 16,
}
TERRAIN_CLASS = 15
GROUND_ON = os.environ.get("VALDRADA_GROUND_CLASSES") != "0"
GROUND_DEFAULT = {"unreal": True, "omniverse": True}

GROUND_CACHE_DY = 0.2
GROUND_CACHE_CELL_DY = 0.02
GROUND_CACHE_GATE = 0.02
GROUND_CACHE_MAX = 1 << 18
GROUND_BIAS = 1 << 20
GROUND_SPAN = 1 << 21


def _r4(v: float) -> float:
    return math.floor(v * 1e4 + 0.5) / 1e4


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


class RenderError(Exception):
    def __init__(self, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        for k, v in extra.items():
            setattr(self, k, v)


def _err(code: str, message: str, **extra: Any) -> RenderError:
    return RenderError(code, message, **extra)


def _ground_fill(R: dict[str, Any], log: Callable[..., None]) -> bool:
    if not GROUND_ON:
        return False
    hello = R.get("hello")
    mode = hello.get("ground_classes") if hello else None
    if mode == "renderer" or mode is False:
        return False
    if mode == "core" or mode is True:
        return True
    if mode is not None and not R.get("groundWarned"):
        R["groundWarned"] = True
        log(
            f"renderer #{R['cid']}: ignoring ground_classes {json.dumps(mode)} "
            f"(expected 'core', 'renderer', true or false); using {R['renderer']}'s default"
        )
    return GROUND_DEFAULT.get(R["renderer"], False) is True


_KIND_ID: dict[str, int] = {}
_KIND_CLS: list[int] = []


def _kind_id(k: str) -> int:
    kid = _KIND_ID.get(k)
    if kid is None:
        kid = len(_KIND_CLS)
        _KIND_ID[k] = kid
        _KIND_CLS.append(KIND_CLASS.get(k, 0))
    return kid


_GCELL: dict[str, Any] = {
    "streamer": None,
    "sig": None,
    "map": {},
    "used": 0,
    "cap": 0,
    "y0": [],
    "k0": [],
    "ver": bytearray(),
}


def _ground_cache_clear() -> None:
    _GCELL["map"].clear()
    _GCELL["used"] = 0


def ground_classes_cache_clear() -> None:
    _ground_cache_clear()
    _GCELL["sig"] = None


groundClassesCacheClear = ground_classes_cache_clear


def _ground_cache_grow() -> None:
    cap = _GCELL["cap"] * 2 if _GCELL["cap"] else 4096
    add = cap - _GCELL["cap"]
    _GCELL["y0"].extend([math.nan] * add)
    _GCELL["k0"].extend([-1] * add)
    _GCELL["ver"].extend(bytearray(add))
    _GCELL["cap"] = cap


def ground_classes(
    sem: Any,
    depth: Any,
    w: int,
    h: int,
    camera: dict[str, Any],
    depth_max: float,
    streamer: Any,
) -> int:
    q = Quat(camera["quat"][0], camera["quat"][1], camera["quat"][2], camera["quat"][3])
    r = Vec3(1.0, 0.0, 0.0).apply_quaternion(q)
    u = Vec3(0.0, 1.0, 0.0).apply_quaternion(q)
    f = Vec3(0.0, 0.0, -1.0).apply_quaternion(q)

    aspect = camera.get("aspect") or (w / h)
    tan_x = math.tan((camera["fov_y_deg"] * math.pi) / 360.0) * aspect
    tan_y = (tan_x * h) / w
    px, py, pz = float(camera["pos"][0]), float(camera["pos"][1]), float(camera["pos"][2])
    far = float(depth_max) * 0.999

    sem_arr = np.asarray(sem, dtype=np.uint8)
    depth_arr = np.asarray(depth, dtype=np.float32)

    valid_idx = np.flatnonzero((sem_arr == 0) & (depth_arr > 0.0) & (depth_arr < far))
    if valid_idx.size == 0:
        return 0

    ii = valid_idx % w
    jj = valid_idx // w
    dd = depth_arr[valid_idx].astype(np.float64)

    nx = ((2.0 * (np.arange(w, dtype=np.float64) + 0.5)) / w - 1.0) * tan_x
    cx = f.x + nx * r.x
    cy = f.y + nx * r.y
    cz = f.z + nx * r.z

    ny = (1.0 - (2.0 * (np.arange(h, dtype=np.float64) + 0.5)) / h) * tan_y
    rx = ny * u.x
    ry = ny * u.y
    rz = ny * u.z

    x_arr = px + dd * (cx[ii] + rx[jj])
    y_arr = py + dd * (cy[ii] + ry[jj])
    z_arr = pz + dd * (cz[ii] + rz[jj])
    ci_arr = np.floor(x_arr * 20.0).astype(np.int64)
    cj_arr = np.floor(z_arr * 20.0).astype(np.int64)

    k_list = valid_idx.tolist()
    x_list = x_arr.tolist()
    y_list = y_arr.tolist()
    z_list = z_arr.tolist()
    d_list = dd.tolist()
    ci_list = ci_arr.tolist()
    cj_list = cj_arr.tolist()

    info = streamer.surface_info_at
    terrain_at = streamer.terrain_at

    def across(x: float, z: float, y: float) -> dict[str, Any] | None:
        ix = math.floor(x / TILE)
        iz = math.floor(z / TILE)
        fx = x - ix * TILE
        fz = z - iz * TILE
        dx = -1 if fx < EDGE else (1 if fx > TILE - EDGE else 0)
        dz = -1 if fz < EDGE else (1 if fz > TILE - EDGE else 0)
        if not dx and not dz:
            return None
        d_step = 0.5
        while d_step <= EDGE + 1.0:
            if dx:
                t = info(x + d_step, z, 0.3)
                if t and abs(y - t["y"]) < GROUND_TOL:
                    return t
                t = info(x - d_step, z, 0.3)
                if t and abs(y - t["y"]) < GROUND_TOL:
                    return t
            else:
                t = info(x, z + d_step, 0.3)
                if t and abs(y - t["y"]) < GROUND_TOL:
                    return t
                t = info(x, z - d_step, 0.3)
                if t and abs(y - t["y"]) < GROUND_TOL:
                    return t
            d_step += 0.5
        return None

    d_near = 0.025 / ((2.0 * tan_x) / w)
    st = getattr(streamer, "stats", None) or {}
    surf_infos = getattr(streamer, "surf_infos", None)
    sig = f"{st.get('loaded', 0)}/{st.get('unloaded', 0)}/{len(surf_infos) if surf_infos is not None else 0}"
    if _GCELL["streamer"] is not streamer or _GCELL["sig"] != sig:
        _GCELL["streamer"] = streamer
        _GCELL["sig"] = sig
        _ground_cache_clear()
    elif _GCELL["used"] >= GROUND_CACHE_MAX:
        _ground_cache_clear()

    cells: dict[int, int] = _GCELL["map"]
    y0_arr = _GCELL["y0"]
    k0_arr = _GCELL["k0"]
    ver_arr = _GCELL["ver"]
    kind_cls = _KIND_CLS
    kind_id = _kind_id
    nan = math.nan
    inf = math.inf
    kerb_third = KERB_STEP / 3.0
    tol_gate = GROUND_TOL - GROUND_CACHE_GATE

    def cell_of(ci: int, cj: int) -> int:
        key = (ci + GROUND_BIAS) * GROUND_SPAN + (cj + GROUND_BIAS)
        s = cells.get(key)
        if s is not None:
            return s
        used = _GCELL["used"]
        if used >= GROUND_CACHE_MAX:
            return -1
        if used >= _GCELL["cap"]:
            _ground_cache_grow()
        t = info((ci + 0.5) / 20.0, (cj + 0.5) / 20.0, 0.3)
        s = used
        _GCELL["used"] = used + 1
        y0_arr[s] = float(t["y"]) if t else nan
        k0_arr[s] = kind_id(t["kind"]) if t else -1
        ver_arr[s] = 0
        cells[key] = s
        return s

    ci0 = None
    cj0 = None
    cached = False
    c_y = nan
    c_k = -1
    mix = False
    e_k0 = e_k1 = e_k2 = e_k3 = e_k4 = -1
    e_y0 = e_y1 = e_y2 = e_y3 = e_y4 = nan
    run_x = run_y = run_z = 0.0

    def exact_run() -> None:
        nonlocal e_k0, e_y0, e_k1, e_y1, e_k2, e_y2, e_k3, e_y3, e_k4, e_y4, mix
        s0 = info(run_x, run_z, 0.3) or across(run_x, run_z, run_y)
        p1 = info(run_x + 0.5, run_z, 0.3)
        p2 = info(run_x - 0.5, run_z, 0.3)
        p3 = info(run_x, run_z + 0.5, 0.3)
        p4 = info(run_x, run_z - 0.5, 0.3)
        e_k0 = kind_id(s0["kind"]) if s0 else -1
        e_y0 = float(s0["y"]) if s0 else nan
        e_k1 = kind_id(p1["kind"]) if p1 else -1
        e_y1 = float(p1["y"]) if p1 else nan
        e_k2 = kind_id(p2["kind"]) if p2 else -1
        e_y2 = float(p2["y"]) if p2 else nan
        e_k3 = kind_id(p3["kind"]) if p3 else -1
        e_y3 = float(p3["y"]) if p3 else nan
        e_k4 = kind_id(p4["kind"]) if p4 else -1
        e_y4 = float(p4["y"]) if p4 else nan
        mix = (
            (e_k1 >= 0 and (e_k0 < 0 or e_k1 != e_k0))
            or (e_k2 >= 0 and (e_k0 < 0 or e_k2 != e_k0))
            or (e_k3 >= 0 and (e_k0 < 0 or e_k3 != e_k0))
            or (e_k4 >= 0 and (e_k0 < 0 or e_k4 != e_k0))
        )

    n = 0
    for k, x, y, z, d, ci, cj in zip(k_list, x_list, y_list, z_list, d_list, ci_list, cj_list):
        if ci != ci0 or cj != cj0:
            ci0 = ci
            cj0 = cj
            run_x = x
            run_y = y
            run_z = z
            if d <= d_near:
                s0 = cells.get((ci + GROUND_BIAS) * GROUND_SPAN + (cj + GROUND_BIAS))
                if s0 is None:
                    s0 = cell_of(ci, cj)
            else:
                s0 = -1
            if s0 >= 0 and ver_arr[s0] == 0:
                id0 = k0_arr[s0]
                yv0 = y0_arr[s0]
                v = 2
                if id0 >= 0:
                    a = cell_of(ci + 10, cj)
                    b = cell_of(ci - 10, cj)
                    p = cell_of(ci, cj + 10)
                    qc = cell_of(ci, cj - 10)
                    seam = (
                        math.floor(ci / 20.0 / TILE) != math.floor((ci + 1) / 20.0 / TILE)
                        or math.floor(cj / 20.0 / TILE) != math.floor((cj + 1) / 20.0 / TILE)
                    )
                    if (
                        not seam
                        and a >= 0 and b >= 0 and p >= 0 and qc >= 0
                        and k0_arr[a] == id0 and k0_arr[b] == id0 and k0_arr[p] == id0 and k0_arr[qc] == id0
                        and abs(y0_arr[a] - yv0) <= GROUND_CACHE_DY
                        and abs(y0_arr[b] - yv0) <= GROUND_CACHE_DY
                        and abs(y0_arr[p] - yv0) <= GROUND_CACHE_DY
                        and abs(y0_arr[qc] - yv0) <= GROUND_CACHE_DY
                    ):
                        zx = ci / 20.0
                        zz = cj / 20.0
                        wx = (ci + 1) / 20.0
                        wz = (cj + 1) / 20.0
                        c1 = info(zx, zz, 0.3)
                        c2 = info(wx, zz, 0.3)
                        c3 = info(zx, wz, 0.3)
                        c4 = info(wx, wz, 0.3)
                        if (
                            c1 and c2 and c3 and c4
                            and kind_id(c1["kind"]) == id0
                            and kind_id(c2["kind"]) == id0
                            and kind_id(c3["kind"]) == id0
                            and kind_id(c4["kind"]) == id0
                            and abs(c1["y"] - yv0) <= GROUND_CACHE_CELL_DY
                            and abs(c2["y"] - yv0) <= GROUND_CACHE_CELL_DY
                            and abs(c3["y"] - yv0) <= GROUND_CACHE_CELL_DY
                            and abs(c4["y"] - yv0) <= GROUND_CACHE_CELL_DY
                        ):
                            v = 1
                ver_arr[s0] = v
            if s0 >= 0 and ver_arr[s0] == 1:
                cached = True
                c_y = y0_arr[s0]
                c_k = k0_arr[s0]
            else:
                cached = False
                exact_run()

        c = 0
        surface = False
        if cached:
            dy = abs(y - c_y)
            if dy < tol_gate:
                c = kind_cls[c_k]
                surface = True
            else:
                cached = False
                exact_run()

        if not surface:
            sk = e_k0
            dy = abs(y - e_y0) if sk >= 0 else inf
            if mix or dy > KERB_STEP:
                if e_k1 >= 0:
                    t = abs(y - e_y1)
                    if t < dy - kerb_third:
                        sk = e_k1
                        dy = t
                if e_k2 >= 0:
                    t = abs(y - e_y2)
                    if t < dy - kerb_third:
                        sk = e_k2
                        dy = t
                if e_k3 >= 0:
                    t = abs(y - e_y3)
                    if t < dy - kerb_third:
                        sk = e_k3
                        dy = t
                if e_k4 >= 0:
                    t = abs(y - e_y4)
                    if t < dy - kerb_third:
                        sk = e_k4
                        dy = t
            if sk >= 0 and dy < GROUND_TOL:
                c = kind_cls[sk]
                surface = True

        if not surface:
            g = terrain_at(x, z)
            if g is not None and math.isfinite(g) and abs(y - g) < GROUND_TOL:
                c = TERRAIN_CLASS

        if c:
            sem[k] = c
            n += 1

    return n


groundClasses = ground_classes


class RenderHub:
    def __init__(
        self,
        *,
        server: Any,
        W: Any,
        sky: Any,
        weather: Any,
        classes: Any,
        walker_variants: list[Any] | None = None,
        api_version: str = "0.1.0",
        geo_origin: Any = None,
        public_dir: str | Path = ".",
        get_api: Callable[[], Any] | None = None,
        log: Callable[..., None] | None = None,
    ) -> None:
        self._server = server
        self._W = W
        self._sky = sky
        self._weather = weather
        self._classes = classes
        self._walker_variants = walker_variants if walker_variants is not None else []
        self._api_version = api_version
        self._geo_origin = geo_origin
        self._public_dir = Path(public_dir)
        self._get_api = get_api or (lambda: None)
        self._log = log or (lambda *_a: None)

        self._renderers: dict[int, dict[str, Any]] = {}
        self._seq = 0
        self._last_idle_send_ms = 0.0
        self._pending: dict[int, dict[str, Any]] = {}

        env_night = _attr(W.ENV, "night")
        night_val = float(_attr(env_night, "value", 0.0)) if env_night else 0.0
        self._rec = TrackRecorder(W, radius=RADIUS, path_pts=[], night=night_val)
        self._rec.nextId = API_IDS_BELOW
        self._rec.signalList = []
        self._rec.parked = []

        veh_kinds = []
        for k in self._rec.kinds:
            kd = W.kinds[k]
            meta = kd.get("meta") or {}
            rear = kd.get("rear")
            veh_kinds.append({
                "kind": k,
                "size": kd.get("size"),
                "wheelbase": meta.get("wheelbase"),
                "hubs": [{"id": h["id"], "p": h["p"], "r": h["r"]} for h in (meta.get("hubs") or ())],
                "articulated": {"pivot": rear["pivot"], "tow": rear["tow"]} if rear else None,
                "palette": KIND24.get(k, {}).get("palette", "car"),
                "base": KIND24.get(k, {}).get("base"),
            })
        self._vehicle_kinds = veh_kinds

        self._parked_ids: dict[str, int] = {}
        self._signal_ids: dict[str, int] = {}
        self._parked_now: dict[int, dict[str, Any]] = {}
        self._signals_now: list[dict[str, Any]] = []
        self._static_at: str | None = None
        self._static_step = 0

        self._lod_idx: dict[str, Any] | None = None
        self._cell_idx: dict[str, Any] | None = None
        self._tiers_doc: dict[str, Any] | None = None

    @property
    def count(self) -> int:
        return len(self._renderers)

    def is_renderer(self, cid: int) -> bool:
        return cid in self._renderers

    isRenderer = is_renderer

    def _cameras(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        c = self._W.camera
        if hasattr(c, "update_matrix_world"):
            c.update_matrix_world()
        else:
            c.updateMatrixWorld()
        out.append({
            "x": c.position.x,
            "y": c.position.y,
            "z": c.position.z,
            "fovV": c.fov,
            "heightPx": 1080,
            "q": [c.quaternion.x, c.quaternion.y, c.quaternion.z, c.quaternion.w],
        })
        ctrl = getattr(self._W, "controller", None)
        sc = _attr(ctrl, "center")
        if sc is not None and math.hypot(_attr(sc, "x") - c.position.x, _attr(sc, "z") - c.position.z) > 50.0:
            out.append({
                "x": _attr(sc, "x"),
                "y": _attr(sc, "y"),
                "z": _attr(sc, "z"),
                "fovV": c.fov,
                "heightPx": 1080,
                "q": out[0]["q"],
            })
        api = self._get_api()
        if api is not None:
            cams_fn = _attr(api, "cameras")
            if callable(cams_fn):
                for s in cams_fn():
                    sp = s["p"]
                    sq = s["q"]
                    out.append({
                        "x": sp.x,
                        "y": sp.y,
                        "z": sp.z,
                        "fovV": s["fov"],
                        "heightPx": s.get("height") or 720,
                        "q": [sq.x, sq.y, sq.z, sq.w],
                    })
        return out

    @staticmethod
    def _near(pts: list[tuple[float, float]], x: float, z: float, r: float) -> bool:
        r2 = r * r
        for a, b in pts:
            dx = a - x
            dz = b - z
            if dx * dx + dz * dz <= r2:
                return True
        return False

    def _update_static(self, pts: list[tuple[float, float]]) -> None:
        key = "|".join(f"{round(x / 25.0)}_{round(z / 25.0)}" for x, z in pts)
        if key == self._static_at and self._static_step < 30:
            self._static_step += 1
            return
        self._static_at = key
        self._static_step = 0
        T = self._W.traffic
        m = Mat4()
        p = Vec3()
        q = Quat()
        s = Vec3()
        nxt: dict[int, dict[str, Any]] = {}
        parked_recs = getattr(T, "parkedRecs", None) or {}
        items = parked_recs.items() if isinstance(parked_recs, dict) else parked_recs
        for tile, recs in items:
            for i, r in enumerate(recs):
                rx = _attr(r, "x")
                rz = _attr(r, "z")
                if not self._near(pts, rx, rz, RADIUS + PARKED_EXTRA):
                    continue
                k = f"{tile}:{i}"
                pid = self._parked_ids.get(k)
                if pid is None:
                    pid = self._rec.nextId
                    self._rec.nextId += 1
                    self._parked_ids[k] = pid
                old = self._parked_now.get(pid)
                if old is not None:
                    nxt[pid] = old
                    continue
                m.from_array(_attr(r, "m")).decompose(p, q, s)
                seed = R1D_FLEET_FNS["hash"](round(p.x * 10.0), round(p.z * 10.0))
                rkind = _attr(r, "kind")
                rcolor = _attr(r, "color")
                rec_entry = {
                    "id": pid,
                    "type": "parked",
                    "kind": rkind,
                    "kind_index": self._rec.kindIx.get(rkind, 65535),
                    "x": _r4(p.x),
                    "y": _r4(p.y),
                    "z": _r4(p.z),
                    "q": [_r4(q.x), _r4(q.y), _r4(q.z), _r4(q.w)],
                    "seed": _r4(seed),
                    **self._rec._paint(rkind, rcolor, seed),
                }
                nxt[pid] = rec_entry
        self._parked_now = nxt

        sigs_now: list[dict[str, Any]] = []
        sigs = getattr(T, "signals", None) or {}
        for k in sigs.keys():
            parts = k.split("_")
            x = float(parts[0])
            z = float(parts[1])
            if not self._near(pts, x, z, RADIUS + PARKED_EXTRA):
                continue
            sid = self._signal_ids.get(k)
            if sid is None:
                sid = self._rec.nextId
                self._rec.nextId += 1
                self._signal_ids[k] = sid
            sigs_now.append({"id": sid, "key": k, "x": x, "z": z})
        self._signals_now = sigs_now
        self._rec.signalList = [{"key": item["key"], "x": item["x"], "z": item["z"]} for item in sigs_now]

    def _manager_for(self, tier_name: str) -> StreamManager:
        if self._lod_idx is None:
            cc = Path(CELLCACHE)
            self._lod_idx = _read_json(cc / "lod16" / "index.json") or {"levels": {}, "chunks": {}}
            self._cell_idx = _read_json(cc / "index.json")
            self._tiers_doc = _read_json(self._public_dir / "data" / "tiers.json") or {"tiers": {}}
        tiers_map = (self._tiers_doc or {}).get("tiers") or {}
        t = {"name": tier_name, **tiers_map[tier_name]} if tier_name in tiers_map else None
        lod = normalize_lod(self._lod_idx)
        chunks_list = lod["chunks"]
        finest = max(3, min(c["level"] for c in chunks_list)) if chunks_list else 4
        return StreamManager(
            lod=lod,
            cells=normalize_cells(self._cell_idx),
            landmarks=normalize_landmarks(self._lod_idx),
            tier=tier_params(t, tier_name),
            finest=finest,
        )

    def _update_load(self, R: dict[str, Any], cams: list[dict[str, Any]], dt: float, frame: int) -> None:
        out = R["sm"].update(cameras=cams, dt=dt, resident=lambda _k: True)
        chunks = []
        fading = []
        for k, a, mode in out["chunks"]:
            if a >= 1.0 and mode == 0:
                chunks.append(k)
            else:
                fading.append([k, round(a, 3), mode])
        cam_key = (
            "|" + ",".join(f"{math.floor(c['x'] / LOAD_CAM_Q)}_{math.floor(c['z'] / LOAD_CAM_Q)}" for c in cams)
            if R["loadCameras"]
            else ""
        )
        key = json.dumps([out["cells"]["baked"], out["cells"]["missing"], chunks, [f[0] for f in fading]], separators=(",", ":")) + cam_key
        if key == R["loadKey"]:
            return
        R["loadKey"] = key
        c0 = cams[0]
        R["loadSeq"] = R.get("loadSeq", 0) + 1
        load_obj: dict[str, Any] = {
            "frame": frame,
            "seq": R["loadSeq"],
            "centre": [_r4(c0["x"]), _r4(c0["y"]), _r4(c0["z"])],
            "tier": R["tier"],
            "cells": out["cells"]["baked"],
            "cells_missing": out["cells"]["missing"],
            "chunks": chunks,
            "fading": fading,
            "landmarks": out["landmarks"],
        }
        if R["loadCameras"]:
            load_obj["cameras"] = [[_r4(s["x"]), _r4(s["z"])] for s in cams]
        R["load"] = load_obj
        R["loadFrame"] = frame
        R["pending"] = math.inf
        self._server.send(R["cid"], {"event": "render.load", **load_obj})

    def _clock(self) -> dict[str, Any]:
        api = self._get_api()
        if api is not None:
            clk = _attr(api, "clock")
            if callable(clk):
                return clk()
        return {"frame": self._W.frame, "simTime": self._W.traffic.time}

    def _props(self) -> tuple[int, list[list[Any]]]:
        """(revision, rows) of the API's props (world.set_props), rows in the tiles' frame."""
        props = _attr(self._get_api(), "props")
        return props() if callable(props) else (0, [])

    def _crowd(self) -> list[dict[str, Any]]:
        """The people of world.set_crowd as walkers of the frame block; their actor records go to the recorder's table."""
        crowd = _attr(self._get_api(), "crowd")
        out = []
        for pid, x, y, z, yaw, v in crowd() if callable(crowd) else ():
            aid = CROWD_IDS_FROM + pid
            seed = hash_24(pid, 17)
            if aid not in self._rec.actors:
                self._rec.actors[aid] = {"id": aid, "type": "walker", "variant": round(seed, 4), "outfit": 0, "speed": 1.34, "phase0": round(seed, 4)}
            out.append({"id": aid, "x": x, "y": y, "z": z, "yaw": yaw, "v": v, "phase": seed, "hz": v / 1.43, "sxz": 1.0, "sy": 1.0,
                        "amp": min(1.0, v / CROWD_WALK_V), "pose": 0, "pace": 1.0})
        return out

    def _env(self) -> dict[str, Any]:
        env_night = _attr(self._W.ENV, "night")
        env_time = _attr(self._W.ENV, "time")
        return {
            "time_of_day": _attr(self._sky, "mode", "day"),
            "night": round(float(_attr(env_night, "value", 0.0)), 4) if env_night else 0.0,
            "rain": _attr(self._weather, "rain", 0) or 0,
            "clock": round(float(_attr(env_time, "value", 0.0)), 6),
        }

    def _view(self) -> dict[str, Any]:
        c = self._W.camera
        if hasattr(c, "update_matrix_world"):
            c.update_matrix_world()
        else:
            c.updateMatrixWorld()
        return {
            "pos": [_r4(c.position.x), _r4(c.position.y), _r4(c.position.z)],
            "quat": [
                round(c.quaternion.x, 7),
                round(c.quaternion.y, 7),
                round(c.quaternion.z, 7),
                round(c.quaternion.w, 7),
            ],
            "fov_y_deg": round(c.fov, 4),
            "aspect": round(c.aspect, 6),
        }

    def _claim_api_ids(self) -> None:
        api = self._get_api()
        if api is None:
            return
        actors = _attr(api, "actors")
        if not actors:
            return
        vals = actors.values() if isinstance(actors, dict) else actors
        for a in vals:
            kind = _attr(a, "kind")
            if kind == "vehicle" and _attr(a, "car") is not None:
                self._rec.ids[_attr(a, "car")] = _attr(a, "id")
            elif kind == "walker" and _attr(a, "ped") is not None:
                self._rec.ids[_attr(a, "ped")] = _attr(a, "id")

    def after_step(self, dt: float) -> None:
        if not self._renderers:
            return
        now = time.perf_counter() * 1000.0
        cams = self._cameras()
        pts = [(c["x"], c["z"]) for c in cams]
        clk = self._clock()
        frame = int(clk["frame"])
        sim_time = float(clk["simTime"])
        for R in self._renderers.values():
            self._update_load(R, cams, dt, frame)
        if not (dt > 0.0) and (now - self._last_idle_send_ms) < IDLE_STATE_MS:
            return
        self._last_idle_send_ms = now
        self._update_static(pts)
        self._claim_api_ids()
        self._rec.pathPts = pts
        env_night = _attr(self._W.ENV, "night")
        self._rec.night = float(_attr(env_night, "value", 0.0)) if env_night else 0.0
        self._rec.capture(dt)
        F = self._rec.frames[-1]
        self._rec.frames.clear()
        self._rec.camera.clear()
        self._rec.simTime.clear()
        self._rec.lightFrames.clear()

        F["walk"] += self._crowd()
        blob = frame_block(F)
        ids: set[int] = set()
        for v in F["veh"]:
            ids.add(v["id"])
        for w in F["walk"]:
            ids.add(w["id"])
        for t in F["train"]:
            ids.add(t["id"])
        ids.update(self._parked_now.keys())

        prop_rev, prop_rows = self._props()
        sig_key = ",".join(str(s["id"]) for s in self._signals_now)
        st = {
            "event": "render.state",
            "frame": frame,
            "timestamp": round(sim_time, 6),
            "dt": dt,
            "env": self._env(),
            "view": self._view(),
        }
        for R in self._renderers.values():
            add = []
            remove = []
            known: set[int] = R["known"]
            for aid in ids:
                if aid in known:
                    continue
                a = self._parked_now.get(aid) or self._rec.actors.get(aid)
                if a is not None:
                    add.append({**a, "api": True} if aid < API_IDS_BELOW else a)
                known.add(aid)
            for aid in list(known):
                if aid not in ids:
                    remove.append(aid)
                    known.discard(aid)
            msg: dict[str, Any] = {**st, "actors": {"add": add, "remove": remove}}
            if sig_key != R["sigKey"]:
                R["sigKey"] = sig_key
                msg["signals"] = self._signals_now
            if prop_rev != R["propRev"]:
                R["propRev"] = prop_rev
                msg["props"] = prop_rows
            self._server.send(R["cid"], msg, [blob])

        for aid in list(self._rec.actors.keys()):
            if aid not in ids:
                del self._rec.actors[aid]

    afterStep = after_step

    def _serving(self, outputs: list[str]) -> dict[str, Any] | None:
        best = None
        best_n = -1
        for R in self._renderers.values():
            n = sum(1 for o in outputs if o in R["outputs"])
            if n > best_n:
                best = R
                best_n = n
        return best if best_n > 0 else None

    def _available_outputs(self) -> list[str]:
        s: set[str] = set()
        for R in self._renderers.values():
            s.update(R["outputs"])
        return sorted(s)

    def capture(self, g: dict[str, Any]) -> asyncio.Future[dict[str, Any]]:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        R = self._serving(g["outputs"])
        if R is None:
            available = self._available_outputs()
            msg = f"no attached renderer serves any of {', '.join(g['outputs'])}" + (
                f" (attached renderers serve {', '.join(available)})"
                if available
                else " (no renderer is attached)"
            )
            fut.set_exception(
                _err("needs_renderer", msg, unserved=list(g["outputs"]), available=available, renderer=None)
            )
            return fut

        outputs = [o for o in g["outputs"] if o in R["outputs"]]
        unserved = [o for o in g["outputs"] if o not in R["outputs"]]
        available = sorted(R["outputs"])
        ground = _ground_fill(R, self._log) and ("semantic" in outputs) and ("depth" in R["outputs"]) and bool(self._W.streamer)
        drop_depth = ground and ("depth" not in outputs)

        self._seq += 1
        cid_cap = self._seq
        c = g["pose"]
        cp = c["p"]
        cq = c["q"]
        msg_out: dict[str, Any] = {
            "event": "render.capture",
            "frame": g["frame"],
            "timestamp": round(float(g["t"]), 6),
            "capture": cid_cap,
            "primary": bool(g.get("primary")),
            "sensors": g["sensors"],
            "outputs": [*outputs, "depth"] if drop_depth else outputs,
            "width": g["width"],
            "height": g["height"],
            "fov": g["fov"],
            "transform": g["transform"],
            "camera": {
                "pos": [_r4(cp.x), _r4(cp.y), _r4(cp.z)],
                "quat": [round(cq.x, 7), round(cq.y, 7), round(cq.z, 7), round(cq.w, 7)],
                "fov_y_deg": round(float(c["fov"]), 4),
                "aspect": round(float(c["aspect"]), 6),
                "near": self._W.camera.near,
                "far": self._W.camera.far,
            },
            "amodal": g.get("amodal") or 0,
            "min_pixels": g.get("min_pixels") or 30,
            "exposure": g.get("exposure") or {"mode": "auto", "compensation": 0},
        }
        if g.get("mode") == "pathtrace":
            msg_out["mode"] = "pathtrace"
            spp_raw = int(g.get("spp") or 64)
            msg_out["spp"] = max(1, min(4096, spp_raw))
        limit_ms = CAPTURE_TIMEOUT_MS + (msg_out["spp"] * 1000.0 if msg_out.get("mode") == "pathtrace" else 0.0)

        def _on_timeout() -> None:
            entry = self._pending.pop(cid_cap, None)
            if entry is not None and not fut.done():
                fut.set_exception(
                    _err(
                        "renderer_timeout",
                        f"capture {cid_cap}: no render.result in {limit_ms / 1000} s",
                        renderer=R["renderer"],
                        available=available,
                    )
                )

        timer = loop.call_later(limit_ms / 1000.0, _on_timeout)
        self._pending[cid_cap] = {
            "cid": R["cid"],
            "fut": fut,
            "timer": timer,
            "outputs": msg_out["outputs"],
            "unserved": unserved,
            "renderer": R["renderer"],
            "available": available,
            "t0": time.perf_counter() * 1000.0,
            "ground": ground,
            "dropDepth": drop_depth,
            "camera": msg_out["camera"],
        }
        self._server.send(R["cid"], msg_out)
        return fut

    def result(self, cid: int, p: dict[str, Any], blobs: list[bytes]) -> dict[str, Any]:
        cap_id = int(p.get("capture") or 0)
        P = self._pending.get(cap_id)
        if P is None or P["cid"] != cid:
            return {"ok": False, "reason": "no such capture"}
        del self._pending[cap_id]
        P["timer"].cancel()
        fut: asyncio.Future[dict[str, Any]] = P["fut"]
        if fut.done():
            return {"ok": True}

        if p.get("error"):
            err_obj = p["error"]
            code = err_obj.get("code") or "internal"
            if code == "unsupported_output":
                code = "needs_renderer"
            fut.set_exception(
                _err(
                    code,
                    f"renderer: {err_obj.get('message') or err_obj.get('code')}",
                    renderer=P["renderer"],
                    available=P["available"],
                )
            )
            return {"ok": True}

        outs = p.get("outputs") or P["outputs"]
        planes: dict[str, Any] = {}
        b = 0
        for o in outs:
            if o != "labels":
                planes[o] = blobs[b] if b < len(blobs) else None
                b += 1

        timing = p.get("timing")
        w = int(p["width"])
        h = int(p["height"])
        n = w * h
        sem_plane = planes.get("semantic")
        depth_plane = planes.get("depth")
        if P["ground"] and sem_plane is not None and depth_plane is not None and len(sem_plane) == n and len(depth_plane) == n * 4:
            t0 = time.perf_counter() * 1000.0
            sem_buf = bytearray(sem_plane) if isinstance(sem_plane, bytes) else sem_plane
            depth_f32 = np.frombuffer(depth_plane, dtype="<f4", count=n)
            dmax = p.get("depth_max")
            if dmax is None:
                dmax = P["camera"]["far"]
            px = ground_classes(sem_buf, depth_f32, w, h, P["camera"], dmax, self._W.streamer)
            planes["semantic"] = sem_buf
            if timing is not None:
                timing["ground_ms"] = round((time.perf_counter() * 1000.0) - t0, 1)
                timing["ground_px"] = px

        if P["dropDepth"]:
            planes.pop("depth", None)

        fut.set_result({
            "width": w,
            "height": h,
            "planes": planes,
            "labels": p.get("labels") or None,
            "depth_max": None if P["dropDepth"] else p.get("depth_max"),
            "timing": timing,
            "ms": round((time.perf_counter() * 1000.0) - P["t0"], 1),
            "renderer": P["renderer"],
            "available": P["available"],
            "unserved": P["unserved"],
        })
        return {"ok": True}

    def _hello(self, cid: int, p: dict[str, Any]) -> dict[str, Any]:
        proto = p.get("protocol")
        if proto and proto != RENDER_PROTOCOL:
            raise _err("bad_protocol", f"this core speaks {RENDER_PROTOCOL}, not {proto}")
        tier = str(p.get("tier") or "high")
        R: dict[str, Any] = {
            "cid": cid,
            "hello": p,
            "renderer": str(p.get("renderer") or "unknown"),
            "outputs": dict.fromkeys(p.get("outputs") or ["rgb"]),
            "tier": tier,
            "sm": self._manager_for("cinematic" if tier == "cinematic" else tier),
            "known": set(),
            "loadKey": "",
            "load": None,
            "loadFrame": -1,
            "loadedFrame": -1,
            "pending": math.inf,
            "resident": None,
            "sigKey": None,
            "propRev": None,             # none sent yet: the first state carries the whole set
            "loadCameras": p.get("load_cameras") is True,
        }
        self._renderers[cid] = R
        clk = self._clock()
        frame = int(clk["frame"])
        sim_time = float(clk["simTime"])
        self._update_load(R, self._cameras(), 0.0, frame)
        res = {
            "protocol": RENDER_PROTOCOL,
            "api_version": self._api_version,
            "geo_origin": self._geo_origin,
            "frame": frame,
            "timestamp": round(sim_time, 6),
            "classes": self._classes,
            "vehicle_kinds": self._vehicle_kinds,
            "walker_variants": self._walker_variants,
            "train_kinds": ["r62a", "m7a", "m8"],
            "env": self._env(),
            "view": self._view(),
            "load": R["load"],
            "formats": OUT_FORMAT,
        }
        ver = p.get("version") or ""
        self._log(f"renderer #{cid}: {R['renderer']} {ver} ({', '.join(R['outputs'])}; tier {tier})")
        self._last_idle_send_ms = 0.0
        asyncio.get_running_loop().call_soon(self.after_step, 0.0)
        return res

    def _loaded(self, cid: int, p: dict[str, Any]) -> dict[str, Any]:
        R = self._renderers.get(cid)
        if R is None:
            return {"ok": False}
        if "seq" in p and p["seq"] != R.get("loadSeq"):
            return {"ok": True, "stale": True}
        if p.get("frame") is not None:
            R["loadedFrame"] = p["frame"]
        pend = p.get("pending")
        try:
            pv = float(pend)
            R["pending"] = pv if math.isfinite(pv) else 0.0
        except (TypeError, ValueError):
            R["pending"] = 0.0
        R["resident"] = p.get("resident") or None
        return {"ok": True}

    def handle(self, cid: int, msg: dict[str, Any]) -> None:
        p = msg.get("params") or {}
        method = msg.get("method")
        try:
            if method == "render.hello":
                r = self._hello(cid, p)
            elif cid not in self._renderers:
                raise _err("not_a_renderer", "render.hello first")
            elif method == "render.loaded":
                r = self._loaded(cid, p)
            elif method == "render.result":
                r = self.result(cid, p, msg.get("_blobs") or [])
            else:
                raise _err("unknown_method", f"unknown method {method}")
            if msg.get("id") is not None:
                self._server.send(cid, {"id": msg["id"], "result": r})
        except RenderError as e:
            self._server.send(cid, {"id": msg.get("id"), "error": {"code": e.code, "message": e.message}})
        except Exception as e:
            self._server.send(cid, {"id": msg.get("id"), "error": {"code": getattr(e, "code", "internal"), "message": str(e)}})

    def bye(self, cid: int) -> bool:
        R = self._renderers.pop(cid, None)
        if R is None:
            return False
        for cap_id in list(self._pending.keys()):
            P = self._pending[cap_id]
            if P["cid"] == cid:
                del self._pending[cap_id]
                P["timer"].cancel()
                fut: asyncio.Future[dict[str, Any]] = P["fut"]
                if not fut.done():
                    fut.set_exception(
                        _err(
                            "renderer_gone",
                            "the renderer went away",
                            renderer=R["renderer"],
                            available=P["available"],
                        )
                    )
        self._log(f"renderer #{cid} ({R['renderer']}) detached")
        return True

    def idle(self) -> bool:
        return all(R["loadedFrame"] >= R["loadFrame"] and R["pending"] == 0 for R in self._renderers.values())

    def info(self) -> list[dict[str, Any]]:
        out = []
        for R in self._renderers.values():
            h = R["hello"]
            ms = h.get("max_size")
            gpu = h.get("gpu")
            pend = R["pending"]
            out.append({
                "renderer": R["renderer"],
                "version": h.get("version") or None,
                "outputs": list(R["outputs"]),
                "tier": R["tier"],
                "pending": pend if (isinstance(pend, (int, float)) and math.isfinite(pend)) else None,
                "max_size": ms[:2] if isinstance(ms, list) else None,
                "gpu": str(gpu) if gpu else None,
            })
        return out


def create_render_hub(**kwargs: Any) -> RenderHub:
    return RenderHub(**kwargs)


createRenderHub = create_render_hub
