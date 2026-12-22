# Valdrada EXTERNAL CONTROL API — the simulation-side bridge (port of sim/api/bridge.js).
#
# FRAMES:
#   world: ENU metres from origin (sim/shared/geo.py LAT0/LON0): x = east, y = north, z = up.
#   rotation (pitch, yaw, roll) in degrees: yaw CCW from east, pitch nose-up positive, roll right-side-down positive.
#   three.js / sim frame: x = east, y = up, z = south.

from __future__ import annotations

import asyncio
import colorsys
import heapq
import inspect
import math
import random
import re
import time
from types import SimpleNamespace
from typing import Any, Callable

from core.env.runtime import get_query
from sim.city.stations.sub_ent38 import st38_push_out
from sim.game.control import CarBody, FollowCam, TakeRecorder, WalkerBody, make_probe
from sim.shared.geo import LAT0, LON0, project, unproject
from sim.shared.math3d import Color, Euler, Mat4, Quat, Vec3
from sim.sim.peds import _Ped
from sim.sim.signals import signal_state, walk_time_left
from sim.sim.traffic import _Car

DK04 = get_query("dk04") != "0"

API_VERSION = "0.1.0"
D2R = math.pi / 180.0
R2D = 180.0 / math.pi

_FOOTWAY_RE = re.compile(r"^(sidewalk|curb|grass|path|brick|warn|warnIron)$")
_TRUCK_RE = re.compile(r"sprinter|ambulance|vwvan|van|truck|firetruck|carlacola|cybertruck", re.I)
_API_UID_RE = re.compile(r"api(\d+)$")

SENSORS: dict[str, dict[str, list[str]]] = {
    "sensor.camera.rgb": {"outputs": ["rgb"]},
    "sensor.camera.semantic_segmentation": {"outputs": ["semantic"]},
    "sensor.camera.instance_segmentation": {"outputs": ["instance", "labels"]},
    "sensor.camera.depth": {"outputs": ["depth"]},
    "sensor.camera.bounding_boxes": {"outputs": ["labels"]},
    "sensor.radar.uwb": {"outputs": ["cir"]},
}

# Blueprint attribute defaults: UWB radar (802.15.4z channel 9) and the static patient it observes.
RADAR_DEFAULTS: dict[str, Any] = {
    "frequency": 7.9872e9,
    "bandwidth": 499.2e6,
    "tx_rows": 1,
    "tx_cols": 1,
    "rx_rows": 1,
    "rx_cols": 2,
    "spacing": 0.5,
    "pattern": "iso",
    "taps": 64,
    "max_depth": 3,
    "sensor_tick": 0.0,
    "role_name": "",
}
RADAR_PATTERNS = ("iso", "dipole", "hw_dipole", "tr38901")
PATIENT_DEFAULTS: dict[str, float] = {
    "breath_hz": 0.25,
    "breath_mm": 4.0,
    "heart_hz": 1.2,
    "heart_mm": 0.3,
    "rcs": 0.1,
}


def _is_radar(type_id: str) -> bool:
    return type_id.startswith("sensor.radar.")


def _radar_attributes(attrs: dict[str, Any]) -> dict[str, Any]:
    def positive(name: str) -> float:
        v = _num(attrs.get(name), RADAR_DEFAULTS[name])
        _need(v > 0.0, "bad_attribute", f"{name} must be greater than 0, got {v}")
        return v

    def count(name: str, lo: int, hi: int) -> int:
        return int(_clamp(_num(attrs.get(name), RADAR_DEFAULTS[name]), lo, hi))

    pattern = attrs.get("pattern") or RADAR_DEFAULTS["pattern"]
    _need(pattern in RADAR_PATTERNS, "bad_attribute", f"pattern is one of {', '.join(RADAR_PATTERNS)}, got {pattern!r}")
    return {
        "frequency": positive("frequency"),
        "bandwidth": positive("bandwidth"),
        "tx_rows": count("tx_rows", 1, 8),
        "tx_cols": count("tx_cols", 1, 8),
        "rx_rows": count("rx_rows", 1, 8),
        "rx_cols": count("rx_cols", 1, 8),
        "spacing": positive("spacing"),
        "pattern": pattern,
        "taps": count("taps", 1, 512),
        "max_depth": count("max_depth", 0, 8),
        "sensor_tick": _num(attrs.get("sensor_tick"), 0.0),
        "role_name": attrs.get("role_name") or "",
    }


def _patient_attributes(attrs: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for name, default in PATIENT_DEFAULTS.items():
        raw = attrs.get(name)
        v = default if raw is None else _num(raw, math.nan)
        _need(math.isfinite(v), "bad_attribute", f"{name} must be a finite number, got {raw!r}")
        if name in ("breath_mm", "heart_mm"):
            _need(v >= 0.0, "bad_attribute", f"{name} must not be negative, got {v}")
        else:
            _need(v > 0.0, "bad_attribute", f"{name} must be greater than 0, got {v}")
        out[name] = v
    return out


def _radar_block(attrs: dict[str, Any]) -> dict[str, Any]:
    """The `radar` block of a render.capture."""
    return {
        "frequency": attrs["frequency"],
        "bandwidth": attrs["bandwidth"],
        "tx": [attrs["tx_rows"], attrs["tx_cols"]],
        "rx": [attrs["rx_rows"], attrs["rx_cols"]],
        "spacing": attrs["spacing"],
        "pattern": attrs["pattern"],
        "taps": attrs["taps"],
        "max_depth": attrs["max_depth"],
    }


def _chest_displacement_mm(attrs: dict[str, Any], t: float) -> float:
    return (attrs["breath_mm"] * math.sin(2.0 * math.pi * attrs["breath_hz"] * t)
            + attrs["heart_mm"] * math.sin(2.0 * math.pi * attrs["heart_hz"] * t))


def _to_three(l: dict[str, Any]) -> Vec3:
    x = l.get("x")
    y = l.get("y")
    z = l.get("z")
    return Vec3(
        0.0 if x is None else float(x),
        0.0 if z is None else float(z),
        -(0.0 if y is None else float(y)),
    )


def _from_three(v: Vec3) -> dict[str, float]:
    return {"x": round(v.x, 4), "y": round(-v.z, 4), "z": round(v.y, 4)}


def _yaw_to_h(yaw_deg: float) -> float:
    return math.atan2(math.cos(yaw_deg * D2R), -math.sin(yaw_deg * D2R))


def _h_to_yaw(h: float) -> float:
    return math.atan2(-math.cos(h), math.sin(h)) * R2D


def _wrap180(a: float) -> float:
    return ((a + 180.0) % 360.0) - 180.0


def _cam_quat(rot: dict[str, Any]) -> Quat:
    psi = float(rot.get("yaw") or 0.0) * D2R
    th = float(rot.get("pitch") or 0.0) * D2R
    ph = float(rot.get("roll") or 0.0) * D2R
    yc = math.atan2(-math.cos(psi), math.sin(psi))
    return Quat().set_from_euler(Euler(th, yc, -ph, "YXZ"))


def _hfov_to_vfov(hfov_deg: float, aspect: float) -> float:
    return 2.0 * math.atan(math.tan((hfov_deg * D2R) / 2.0) / aspect) * R2D


def _clamp(v: float, a: float, b: float) -> float:
    return max(a, min(b, v))


def _num(v: Any, d: float) -> float:
    if v is None or isinstance(v, bool):
        return d
    try:
        f = float(v)
        return f if math.isfinite(f) else d
    except (TypeError, ValueError):
        return d


def _sign(v: float) -> float:
    return 1.0 if v > 0.0 else (-1.0 if v < 0.0 else 0.0)


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


class ApiError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _need(cond: Any, code: str, msg: str) -> None:
    if not cond:
        raise ApiError(code, msg)


def init_api(ctx: dict[str, Any]) -> SimpleNamespace:
    engine = ctx["engine"]
    streamer = ctx["streamer"]
    traffic = ctx["traffic"]
    peds = ctx["peds"]
    sky = ctx["sky"]
    weather = ctx["weather"]
    cam = ctx["cam"]
    host = ctx.get("boundless_host")
    get_perc: Callable[[], Any] = ctx.get("get_perc") or (lambda: None)
    get_recstat: Callable[[], dict[str, Any]] = ctx.get("get_recstat") or (
        lambda: {"idle": streamer.idle(), "near": 0, "macro": 0, "dressQ": 0}
    )
    next_frame_fn: Callable[[], Any] = ctx.get("next_frame") or (lambda: asyncio.sleep(0))
    advance_fn: Callable[[float], Any] = ctx.get("advance") or (lambda _dt: asyncio.sleep(0))
    set_freerun_fn: Callable[[bool], None] = ctx.get("set_free_run") or (lambda _on: None)
    rig = peds.rig if peds is not None else None

    settings: dict[str, Any] = {
        "synchronous_mode": True,
        "fixed_delta_seconds": 0.05,
        "max_substep": 0.1,
        "idle_nap_ms": 0,
    }
    frame = 0
    sim_time = 0.0
    busy = False
    free_run = False
    rain_set = 0.0
    events: list[dict[str, Any]] = []
    step_wait: asyncio.Future[None] | None = None
    async_task: asyncio.Task[None] | None = None

    next_id = 100
    actors: dict[int, dict[str, Any]] = {}
    spectator: dict[str, Any] = {
        "id": 1,
        "type_id": "spectator",
        "kind": "spectator",
        "loc": _from_three(cam.center),
        "rot": {"pitch": -14.0, "yaw": 90.0, "roll": 0.0},
    }
    actors[1] = spectator
    if traffic is not None:
        traffic.apiCount = 0
    if peds is not None:
        peds.apiCount = 0

    PP = make_probe(streamer=streamer, traffic=traffic, peds=peds)
    follow: dict[str, Any] = {"id": 0, "mode": "chase", "cam": None}
    take_rec: dict[str, Any] | None = None

    def hero_attr(attrs: dict[str, Any]) -> bool:
        return attrs.get("role_name") == "hero" or attrs.get("physics") == "arcade"

    vehicle_kinds = list((traffic.pools or {}).keys()) if traffic is not None else []

    def veh_dims(kind: str) -> list[float]:
        vd = getattr(traffic, "vehDims", None) if traffic is not None else None
        if vd and kind in vd:
            return vd[kind]
        return [1.9, 1.5, 4.7]

    def veh_class(kind: str) -> str:
        if kind in ("bus", "minibus"):
            return "bus"
        return "truck" if _TRUCK_RE.search(kind) else "car"

    rig_a = getattr(rig, "A", None) if rig is not None else None
    variants: list[dict[str, Any]] = (rig_a.get("variants") if isinstance(rig_a, dict) else getattr(rig_a, "variants", None)) or []

    def draw_size() -> tuple[int, int]:
        v = Vec3()
        engine.renderer["get_drawing_buffer_size"](v)
        return (int(v.x), int(v.y))

    def blueprints() -> list[dict[str, Any]]:
        W_px, H_px = draw_size()
        sensors = []
        for sid in SENSORS.keys():
            if _is_radar(sid):
                sensors.append({"id": sid, "tags": ["sensor", "radar"], "attributes": dict(RADAR_DEFAULTS)})
                continue
            attrs: dict[str, Any] = {
                "image_size_x": W_px,
                "image_size_y": H_px,
                "fov": 90,
                "sensor_tick": 0,
                "amodal": 0,
                "min_pixels": 30,
            }
            if sid == "sensor.camera.rgb":
                attrs.update({
                    "exposure_mode": "auto",
                    "exposure_compensation": 0,
                    "render_mode": "raster",
                    "samples_per_pixel": 64,
                })
            sensors.append({"id": sid, "tags": ["sensor", "camera"], "attributes": attrs})

        out: list[dict[str, Any]] = []
        for k in vehicle_kinds:
            w, h, l = veh_dims(k)
            vc = veh_class(k)
            out.append({
                "id": f"vehicle.{k}",
                "tags": ["vehicle", vc],
                "attributes": {
                    "class": vc, "width": w, "height": h, "length": l,
                    "color": "", "role_name": "", "capacity": traffic.pools[k].cap,
                },
            })
        for i, v in enumerate(variants):
            out.append({
                "id": f"walker.pedestrian.{i:04d}",
                "tags": ["walker", "pedestrian", v.get("age") or "adult", v.get("gender") or ""],
                "attributes": {
                    "name": v.get("name"),
                    "gender": v.get("gender") or "",
                    "age": v.get("age") or "adult",
                    "build": v.get("build") or "regular",
                    "uniform": v.get("uniform") or "",
                    "speed": 1.3,
                    "role_name": "",
                },
            })
        if peds is not None and not variants:
            out.append({
                "id": "walker.pedestrian.procedural",
                "tags": ["walker", "pedestrian", "procedural"],
                "attributes": {
                    "name": "procedural", "gender": "", "age": "adult",
                    "build": "regular", "uniform": "", "speed": 1.3, "role_name": "",
                },
            })
        out.append({
            "id": "controller.ai.walker",
            "tags": ["controller", "walker"],
            "attributes": {"max_speed": 1.4},
        })
        out.extend(sensors)
        out.append({"id": "static.patient", "tags": ["static", "patient"], "attributes": dict(PATIENT_DEFAULTS)})
        return out

    def ground_at(x3: float, z3: float, fallback: float | None) -> float | None:
        s = streamer.surface_at(x3, z3) if hasattr(streamer, "surface_at") else None
        if s is not None and math.isfinite(s):
            return float(s)
        t = streamer.terrain_at(x3, z3)
        if t is not None and math.isfinite(t):
            return float(t)
        return fallback

    def surf_info(x3: float, z3: float) -> dict[str, Any] | None:
        return streamer.surface_info_at(x3, z3, 0.3) if hasattr(streamer, "surface_info_at") else None

    def nearest_edge(x: float, z: float, max_dist: float = 40.0) -> dict[str, Any] | None:
        if traffic is None:
            return None
        best = None
        bd = max_dist * max_dist
        for e in traffic.edges.values():
            if e.minor:
                continue
            P = e.pts
            for i in range(1, len(P)):
                ax, az = P[i - 1][0], P[i - 1][2]
                bx, bz = P[i][0], P[i][2]
                dx = bx - ax
                dz = bz - az
                l2 = dx * dx + dz * dz or 1e-9
                t = _clamp(((x - ax) * dx + (z - az) * dz) / l2, 0.0, 1.0)
                px = ax + dx * t
                pz = az + dz * t
                d2 = (x - px) ** 2 + (z - pz) ** 2
                if d2 < bd:
                    bd = d2
                    best = {"e": e, "d": e.cum[i - 1] + math.sqrt(l2) * t, "dist": math.sqrt(d2)}
        return best

    def lanes_for(e: Any) -> int:
        return e.lanes if e.oneway != 0 else max(1, e.lanes // 2)

    def lane_pose(e: Any, d: float, dir_s: int, lane: int) -> dict[str, float]:
        sA = traffic.sample_edge(e, d - 1.7)
        sB = traffic.sample_edge(e, d + 1.7)
        s = traffic.sample_edge(e, d)
        hx = (sB.x - sA.x) * dir_s
        hz = (sB.z - sA.z) * dir_s
        hl = math.hypot(hx, hz) or 1.0
        hx /= hl
        hz /= hl
        off = traffic._lane_offset_at(e, {"dir": dir_s}, lane)
        return {"x": s.x - hz * off, "y": s.y, "z": s.z + hx * off, "h": math.atan2(hx, hz)}

    def snap_car_to_lane(car: Any, x: float, z: float, h: float, max_dist: float = 12.0, *, add_to_edge: bool = True) -> bool:
        ne = nearest_edge(x, z, max_dist)
        if ne is None:
            return False
        e = ne["e"]
        s = traffic.sample_edge(e, ne["d"])
        dir_s = 1 if (math.sin(h) * s.dirx + math.cos(h) * s.dirz) >= 0.0 else -1
        if e.oneway != 0 and dir_s != e.oneway and not car.manual:
            return False
        hx = s.dirx * dir_s
        hz = s.dirz * dir_s
        lat = -(x - s.x) * hz + (z - s.z) * hx
        lane = 0
        bl = 1e9
        for k in range(lanes_for(e)):
            o = traffic._lane_offset_at(e, {"dir": dir_s}, k)
            if abs(o - lat) < bl:
                bl = abs(o - lat)
                lane = k
        if add_to_edge:
            if getattr(car, "e", None) is not None and car.e is not e and getattr(car.e, "cars", None) is not None:
                car.e.cars.discard(car)
            car.e = e
            car.d = ne["d"]
            car.dir = dir_s
            car.lane = lane
            car.laneF = float(lane)
            if hasattr(e, "cars") and e.cars is not None:
                e.cars.add(car)
        else:
            car.e = e
            car.d = ne["d"]
            car.dir = dir_s
            car.lane = lane
            car.laneF = float(lane)
        return True

    def actor_transform(a: dict[str, Any]) -> dict[str, Any]:
        k = a["kind"]
        if k == "spectator":
            return {"location": dict(a["loc"]), "rotation": dict(a["rot"])}
        if k == "vehicle":
            car = a["car"]
            p = car._pose
            if not p:
                return {"location": dict(a["st"]["loc"]), "rotation": {"pitch": 0.0, "yaw": a["st"]["yaw"], "roll": 0.0}}
            return {
                "location": _from_three(Vec3(p[0], p[1], p[2])),
                "rotation": {
                    "pitch": round(-(car._pitch or 0.0) * R2D, 3),
                    "yaw": round(_wrap180(_h_to_yaw(p[3])), 3),
                    "roll": round((car._roll or 0.0) * R2D, 3),
                },
            }
        if k == "walker":
            m = Mat4()
            peds.mesh.get_matrix_at(a["ped"].idx, m)
            v = Vec3(m.elements[12], m.elements[13], m.elements[14])
            yaw = a["st"]["yaw"] if a["ped"].manual else _h_to_yaw(a["ped"].yaw or 0.0)
            return {"location": _from_three(v), "rotation": {"pitch": 0.0, "yaw": round(_wrap180(yaw), 3), "roll": 0.0}}
        if k == "sensor":
            return sensor_world(a)
        if k == "static":
            T = a["transform"]
            return {"location": dict(T["location"]), "rotation": dict(T["rotation"])}
        if k == "controller":
            par = actors.get(a["parent"])
            if par is not None:
                return actor_transform(par)
            return {"location": {"x": 0.0, "y": 0.0, "z": 0.0}, "rotation": {"pitch": 0.0, "yaw": 0.0, "roll": 0.0}}
        return {"location": {"x": 0.0, "y": 0.0, "z": 0.0}, "rotation": {"pitch": 0.0, "yaw": 0.0, "roll": 0.0}}

    def compose(parent_t: dict[str, Any], rel: dict[str, Any]) -> dict[str, Any]:
        psi = parent_t["rotation"]["yaw"] * D2R
        c = math.cos(psi)
        s = math.sin(psi)
        rl = rel.get("location") or {}
        rr = rel.get("rotation") or {}
        rx = rl.get("x") or 0.0
        ry = rl.get("y") or 0.0
        rz = rl.get("z") or 0.0
        return {
            "location": {
                "x": parent_t["location"]["x"] + c * rx - s * ry,
                "y": parent_t["location"]["y"] + s * rx + c * ry,
                "z": parent_t["location"]["z"] + rz,
            },
            "rotation": {
                "pitch": rr.get("pitch") or 0.0,
                "yaw": _wrap180(parent_t["rotation"]["yaw"] + (rr.get("yaw") or 0.0)),
                "roll": rr.get("roll") or 0.0,
            },
        }

    def sensor_world(a: dict[str, Any]) -> dict[str, Any]:
        pid = a.get("parent")
        if pid and pid in actors:
            return compose(actor_transform(actors[pid]), a["rel"])
        rl = a["rel"]["location"]
        rr = a["rel"]["rotation"]
        return {
            "location": dict(rl),
            "rotation": {"pitch": rr.get("pitch") or 0.0, "yaw": rr.get("yaw") or 0.0, "roll": rr.get("roll") or 0.0},
        }

    def velocity_of(a: dict[str, Any]) -> dict[str, float]:
        k = a["kind"]
        if k == "vehicle":
            yaw = actor_transform(a)["rotation"]["yaw"] * D2R
            v = a["st"]["v"] if a["car"].manual else (a["car"].v or 0.0)
            return {"x": round(math.cos(yaw) * v, 4), "y": round(math.sin(yaw) * v, 4), "z": 0.0}
        if k == "walker":
            yaw = actor_transform(a)["rotation"]["yaw"] * D2R
            p = a["ped"]
            v = a["st"]["speed"] if p.manual else (0.0 if (p.waiting or (p.stand or 0.0) > 0.0) else (p.v or 0.0))
            return {"x": round(math.cos(yaw) * v, 4), "y": round(math.sin(yaw) * v, 4), "z": 0.0}
        return {"x": 0.0, "y": 0.0, "z": 0.0}

    def bbox_of(a: dict[str, Any]) -> dict[str, dict[str, float]]:
        if a["kind"] == "vehicle":
            w, h, l = veh_dims(a["car"].kind)
            return {"extent": {"x": l / 2.0, "y": w / 2.0, "z": h / 2.0}, "location": {"x": 0.0, "y": 0.0, "z": h / 2.0}}
        if a["kind"] == "walker":
            return {"extent": {"x": 0.2, "y": 0.28, "z": 0.875}, "location": {"x": 0.0, "y": 0.0, "z": 0.875}}
        return {"extent": {"x": 0.0, "y": 0.0, "z": 0.0}, "location": {"x": 0.0, "y": 0.0, "z": 0.0}}

    def describe(a: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": a["id"],
            "type_id": a["type_id"],
            "parent": a.get("parent") or 0,
            "attributes": a.get("attributes") or {},
        }
        if a["kind"] != "controller":
            out["transform"] = actor_transform(a)
            out["velocity"] = velocity_of(a)
        if a["kind"] in ("vehicle", "walker"):
            out["bounding_box"] = bbox_of(a)
        if a["kind"] == "vehicle":
            out["autopilot"] = not a["car"].manual
        return out

    def actor_of(aid: Any, kind: str | None = None) -> dict[str, Any]:
        a = actors.get(int(aid))
        _need(a is not None, "no_such_actor", f"no actor with id {aid}")
        assert a is not None
        if kind is not None:
            _need(a["kind"] == kind, "wrong_actor_type", f"actor {aid} is a {a['type_id']}, not a {kind}")
        return a

    def clear_spawn(kind: str, x: float, y: float, z: float, h: float) -> int:
        def make_box(cx: float, cz: float, hh: float, k: str) -> dict[str, Any]:
            w, _, l = veh_dims(k)
            sh = math.sin(hh)
            ch = math.cos(hh)
            return {"c": (cx, cz), "f": (sh, ch), "r": (ch, -sh), "hw": w / 2.0 + 0.3, "hl": l / 2.0 + 0.5}

        def overlaps(P: dict[str, Any], Q: dict[str, Any]) -> bool:
            dc0 = Q["c"][0] - P["c"][0]
            dc1 = Q["c"][1] - P["c"][1]
            for ax in (P["f"], P["r"], Q["f"], Q["r"]):
                d = abs(dc0 * ax[0] + dc1 * ax[1])
                rp = P["hl"] * abs(P["f"][0] * ax[0] + P["f"][1] * ax[1]) + P["hw"] * abs(P["r"][0] * ax[0] + P["r"][1] * ax[1])
                rq = Q["hl"] * abs(Q["f"][0] * ax[0] + Q["f"][1] * ax[1]) + Q["hw"] * abs(Q["r"][0] * ax[0] + Q["r"][1] * ax[1])
                if d > rp + rq:
                    return False
            return True

        A = make_box(x, z, h, kind)
        n = 0
        for i in range(len(traffic.cars) - 1, -1, -1):
            c = traffic.cars[i]
            p = c._pose
            if c.api or not p or abs(p[1] - y) > 3.0 or math.hypot(p[0] - x, p[2] - z) > 30.0:
                continue
            if overlaps(A, make_box(p[0], p[2], p[3], c.kind)):
                traffic._remove(i)
                n += 1
        return n

    def spawn_vehicle(bp_id: str, attrs: dict[str, Any], T: dict[str, Any]) -> dict[str, Any]:
        nonlocal next_id
        _need(traffic is not None, "no_traffic", "the traffic simulation is not running")
        kind = bp_id[len("vehicle."):]
        pool = traffic.pools.get(kind)
        _need(pool is not None, "unknown_blueprint", f"unknown vehicle blueprint {bp_id}")
        _need(pool.n < pool.cap, "pool_full", f"no free {kind} slot ({pool.cap} in use)")
        p3 = _to_three(T["location"])
        yaw_deg = float(T["rotation"].get("yaw") or 0.0)
        h = _yaw_to_h(yaw_deg)
        y = ground_at(p3.x, p3.z, p3.y)
        assert y is not None
        clear_spawn(kind, p3.x, y, p3.z, h)

        color = 0xFFFFFF
        if attrs.get("color"):
            parts = str(attrs["color"]).split(",")
            try:
                nums = [int(float(x)) for x in parts]
                if len(nums) == 3:
                    color = ((nums[0] & 255) << 16) | ((nums[1] & 255) << 8) | (nums[2] & 255)
            except ValueError:
                pass
        else:
            color = (0x1B1D21, 0xE9E9E6, 0x6D737A, 0x14233B, 0x7A1512, 0x2A3A2A)[int(random.random() * 6)]
            if "taxi" in kind:
                color = 0xF7B500

        aid = next_id
        next_id += 1
        stub_e: Any = SimpleNamespace(cars=set())
        car = _Car(stub_e, 0.0, 1, 0, 0.0, kind, color, pool.n)
        pool.n += 1
        car.api = aid
        car.manual = True
        car._Car__percUid = f"api{aid}"
        traffic._c.set_hex(color)
        pool.mb.set_color_at(car.idx, traffic._c)
        pool.mb.instance_color.needs_update = True
        pool.mb.count = pool.md.count = max(pool.mb.count, pool.n)
        for m in pool.mx:
            m.count = pool.mb.count
        traffic.cars.append(car)
        traffic.apiCount += 1

        a: dict[str, Any] = {
            "id": aid,
            "type_id": bp_id,
            "kind": "vehicle",
            "car": car,
            "attributes": {
                **attrs,
                "color": f"{(color >> 16) & 255},{(color >> 8) & 255},{color & 255}",
            },
            "control": {"throttle": 0.0, "steer": 0.0, "brake": 0.0, "hand_brake": False, "reverse": False},
            "st": {
                "x": p3.x, "y": y, "z": p3.z, "h": h, "v": 0.0,
                "yawRate": 0.0, "targetV": None, "loc": T["location"], "yaw": yaw_deg,
            },
        }
        traffic._place_car(car, p3.x, y + 0.002, p3.z, h, 1.0 / 30.0)
        snap_car_to_lane(car, p3.x, p3.z, h, 12.0)
        if hero_attr(attrs):
            body = CarBody(PP, {"car": car, "x": p3.x, "z": p3.z, "h": h})
            body.y = y
            a["body"] = body
        actors[aid] = a
        return a

    def spawn_walker(bp_id: str, attrs: dict[str, Any], T: dict[str, Any]) -> dict[str, Any]:
        nonlocal next_id
        _need(peds is not None, "no_walkers", "the pedestrian simulation is not running")
        procedural = (bp_id == "walker.pedestrian.procedural") and (not variants)
        vi = -1
        if not procedural:
            try:
                vi = int(bp_id.rsplit(".", 1)[-1])
            except ValueError:
                vi = -1
        _need(procedural or (0 <= vi < len(variants)), "unknown_blueprint", f"unknown walker blueprint {bp_id}")
        _need(len(peds.peds) < peds.cap, "pool_full", "no free walker slot")

        pool = getattr(rig, "pool", None) or []
        try:
            pi = pool.index(vi)
        except ValueError:
            pi = -1
        skin = (pi + 0.5) / len(pool) if (pi >= 0 and len(pool) > 0) else random.random()
        p3 = _to_three(T["location"])
        y = ground_at(p3.x, p3.z, p3.y)
        assert y is not None

        aid = next_id
        next_id += 1
        speed = _num(attrs.get("speed"), 1.3)
        r_c, g_c, b_c = colorsys.hls_to_rgb(
            random.random(),
            0.08 + random.random() * 0.25,
            0.05 + random.random() * 0.1,
        )
        col = Color().set_rgb(r_c, g_c, b_c)

        ped = _Ped()
        ped.api = aid
        ped.manual = True
        ped.e = None
        ped.d = 0.0
        ped.dir = 1
        ped.v = speed
        ped.lat = 0.0
        ped.phase = random.random() * 10.0
        ped.idx = len(peds.peds)
        ped.skin = skin
        ped.build = 1.0
        ped.amp = 1.0
        ped.mask = int(_num(attrs.get("outfit"), 1.0))
        ped.bagTone = random.random()
        ped.umbTone = random.random()
        ped.__percUid = f"api{aid}"
        ped.color = col.clone()

        peds.peds.append(ped)
        peds.mesh.set_color_at(ped.idx, col)
        peds.mesh.instance_color.needs_update = True
        rig.set_anim(ped.idx, ped.phase, speed * 4.4, 1.0, skin)
        rig.set_style(ped.idx, ped.mask, ped.bagTone, ped.umbTone)
        peds.mesh.count = len(peds.peds)
        peds.apiCount += 1

        yaw_deg = float(T["rotation"].get("yaw") or 0.0)
        a: dict[str, Any] = {
            "id": aid,
            "type_id": bp_id,
            "kind": "walker",
            "ped": ped,
            "attributes": {**attrs, "name": variants[vi].get("name", "") if 0 <= vi < len(variants) else ""},
            "control": {"direction": {"x": 0.0, "y": 0.0, "z": 0.0}, "speed": 0.0, "jump": False},
            "st": {"x": p3.x, "y": y, "z": p3.z, "yaw": yaw_deg, "speed": 0.0, "maxSpeed": speed},
            "route": None,
        }
        if hero_attr(attrs):
            a["body"] = WalkerBody(PP, {"ped": ped, "x": p3.x, "z": p3.z, "h": _yaw_to_h(yaw_deg)})
        actors[aid] = a
        place_walker(a, 0.0)
        return a

    def spawn_sensor(bp_id: str, attrs: dict[str, Any], T: dict[str, Any], parent: int) -> dict[str, Any]:
        nonlocal next_id
        _need(bp_id in SENSORS, "unknown_blueprint", f"unknown sensor blueprint {bp_id}")
        if parent:
            actor_of(parent)
        attributes = _radar_attributes(attrs) if _is_radar(bp_id) else camera_attributes(bp_id, attrs)
        aid = next_id
        next_id += 1
        a: dict[str, Any] = {
            "id": aid,
            "type_id": bp_id,
            "kind": "sensor",
            "parent": parent or 0,
            "rel": T,
            "listening": False,
            "attributes": attributes,
            "outputs": SENSORS[bp_id]["outputs"],
            "lastT": -1e9,
            "lastErrorT": None,
            "owner": 0,
        }
        actors[aid] = a
        return a

    def camera_attributes(bp_id: str, attrs: dict[str, Any]) -> dict[str, Any]:
        W_px, H_px = draw_size()
        out: dict[str, Any] = {
            "image_size_x": int(_num(attrs.get("image_size_x"), W_px)),
            "image_size_y": int(_num(attrs.get("image_size_y"), H_px)),
            "fov": _num(attrs.get("fov"), 90.0),
            "sensor_tick": _num(attrs.get("sensor_tick"), 0.0),
            "amodal": int(_num(attrs.get("amodal"), 0.0)),
            "min_pixels": int(_num(attrs.get("min_pixels"), 30.0)),
            "role_name": attrs.get("role_name") or "",
        }
        if bp_id == "sensor.camera.rgb":
            out["image_size_x"] = W_px
            out["image_size_y"] = H_px
            out["exposure_mode"] = "manual" if attrs.get("exposure_mode") == "manual" else "auto"
            out["exposure_compensation"] = _num(attrs.get("exposure_compensation"), 0.0)
            out["render_mode"] = "pathtrace" if attrs.get("render_mode") == "pathtrace" else "raster"
            out["samples_per_pixel"] = max(1, min(4096, int(_num(attrs.get("samples_per_pixel"), 64.0))))
        return out

    def spawn_static(bp_id: str, attrs: dict[str, Any], T: dict[str, Any]) -> dict[str, Any]:
        nonlocal next_id
        _need(bp_id == "static.patient", "unknown_blueprint", f"unknown static blueprint {bp_id}")
        attributes = _patient_attributes(attrs)
        aid = next_id
        next_id += 1
        a: dict[str, Any] = {
            "id": aid,
            "type_id": bp_id,
            "kind": "static",
            "transform": {part: {k: float(v) for k, v in T[part].items()} for part in ("location", "rotation")},
            "attributes": attributes,
            "rev": 0,
        }
        actors[aid] = a
        return a

    def get_statics() -> dict[int, tuple[int, dict[str, Any]]]:
        """{actor id: (revision, render.state add record)} for the render hub."""
        return {
            a["id"]: (a["rev"], {"id": a["id"], "type": "patient", "api": True, **actor_transform(a), **a["attributes"]})
            for a in actors.values()
            if a["kind"] == "static"
        }

    def radar_truth(T: dict[str, Any], t: float) -> dict[str, Any] | None:
        """Ground truth of the patient whose chest is nearest the radar at `T`; None without a patient."""
        here = T["location"]
        best = None
        best_d = math.inf
        for a in actors.values():
            if a["kind"] != "static":
                continue
            loc = a["transform"]["location"]
            d = math.hypot(loc["x"] - here["x"], loc["y"] - here["y"], loc["z"] - here["z"])
            if d < best_d:
                best = a
                best_d = d
        if best is None:
            return None
        attrs = best["attributes"]
        return {
            "rr_bpm": 60.0 * attrs["breath_hz"],
            "hr_bpm": 60.0 * attrs["heart_hz"],
            "patient": best["id"],
            "range_m": round(best_d, 4),
            "displacement_mm": round(_chest_displacement_mm(attrs, t), 4),
        }

    def spawn_controller(bp_id: str, attrs: dict[str, Any], parent: int) -> dict[str, Any]:
        nonlocal next_id
        _need(bp_id == "controller.ai.walker", "unknown_blueprint", f"unknown controller {bp_id}")
        w = actor_of(parent, "walker")
        aid = next_id
        next_id += 1
        a: dict[str, Any] = {
            "id": aid,
            "type_id": bp_id,
            "kind": "controller",
            "parent": w["id"],
            "attributes": dict(attrs),
            "state": "stopped",
            "maxSpeed": _num(attrs.get("max_speed"), 1.4),
        }
        w["ai"] = a
        actors[aid] = a
        return a

    sensor_warn_log: dict[str, dict[str, Any]] = {}

    def forget_sensor(sid: int) -> None:
        for key in list(sensor_warn_log.keys()):
            if sid in sensor_warn_log[key]["ids"]:
                del sensor_warn_log[key]

    def destroy(aid: Any) -> bool:
        a = actors.get(int(aid))
        if a is None or a["kind"] == "spectator":
            return False
        for c in list(actors.values()):
            if c.get("parent") == a["id"]:
                destroy(c["id"])
        if a["kind"] == "vehicle":
            try:
                ci = traffic.cars.index(a["car"])
            except ValueError:
                ci = -1
            if ci >= 0:
                if getattr(a["car"], "e", None) is None or getattr(a["car"].e, "cars", None) is None:
                    a["car"].e = SimpleNamespace(cars=set())
                traffic._remove(ci)
            traffic.apiCount = max(0, traffic.apiCount - 1)
        elif a["kind"] == "walker":
            try:
                wi = peds.peds.index(a["ped"])
            except ValueError:
                wi = -1
            if wi >= 0:
                peds._remove(wi)
            peds.apiCount = max(0, peds.apiCount - 1)
        actors.pop(a["id"], None)
        forget_sensor(a["id"])
        return True

    def step_vehicle(a: dict[str, Any], dt: float) -> None:
        c = a["control"]
        s = a["st"]
        car = a["car"]
        body = a.get("body")
        if body is not None and s["targetV"] is None:
            body.step(c, dt)
            body.place(dt)
            s["x"] = body.x
            s["y"] = body.y
            s["z"] = body.z
            s["h"] = body.h
            s["v"] = body.v
            return

        _, _, length = veh_dims(car.kind)
        wheelbase = max(2.2, length * 0.6)
        if s["targetV"] is not None:
            s["v"] = s["targetV"]
        else:
            gear = -1.0 if c["reverse"] else 1.0
            vmax = 6.0 if c["reverse"] else 38.0
            acc = gear * _clamp(c["throttle"], 0.0, 1.0) * 3.4 * max(0.0, 1.0 - abs(s["v"]) / vmax)
            brake = _clamp(c["brake"], 0.0, 1.0) * 8.0 + (9.0 if c["hand_brake"] else 0.0) + 0.25 + 0.0004 * s["v"] * s["v"]
            sv = _sign(s["v"])
            v = s["v"] + acc * dt
            if sv != 0.0:
                dv = brake * dt
                v = 0.0 if (abs(v) <= dv and _sign(v) == sv) else (v - sv * dv)
            if sv != 0.0 and _sign(v) == -sv and acc * sv >= 0.0:
                v = 0.0
            s["v"] = v

        delta = -_clamp(c["steer"], -1.0, 1.0) * 35.0 * D2R
        yaw_rate = (s["v"] / wheelbase) * math.tan(delta)
        psi = _h_to_yaw(s["h"]) * D2R + yaw_rate * dt
        ex = math.cos(psi)
        ny = math.sin(psi)
        s["x"] += ex * s["v"] * dt
        s["z"] += -ny * s["v"] * dt
        s["h"] = _yaw_to_h(psi * R2D)
        s["y"] = ground_at(s["x"], s["z"], s["y"])
        car.v = abs(s["v"])
        traffic._place_car(car, s["x"], s["y"] + 0.002, s["z"], s["h"], max(dt, 1e-3))
        if dt > 0.0:
            snap_car_to_lane(car, s["x"], s["z"], s["h"], 8.0)

    def place_walker(a: dict[str, Any], dt: float) -> None:
        s = a["st"]
        p = a["ped"]
        R = a.get("route")
        if R and R.get("pts"):
            pts = R["pts"]
            tx, tz = pts[R["i"]]
            dx = tx - s["x"]
            dz = tz - s["z"]
            dist = math.hypot(dx, dz)
            while dist < 0.35 and R["i"] < len(pts) - 1:
                R["i"] += 1
                tx, tz = pts[R["i"]]
                dx = tx - s["x"]
                dz = tz - s["z"]
                dist = math.hypot(dx, dz)
            if dist < 0.35 and R["i"] >= len(pts) - 1:
                a["route"] = None
                s["speed"] = 0.0
                if a.get("ai"):
                    a["ai"]["state"] = "arrived"
            else:
                sp = min(R["speed"], dist / max(dt, 1e-3))
                if R.get("legI") != R["i"]:
                    R["legI"] = R["i"]
                    R["onLeg"] = False
                    si = surf_info((s["x"] + tx) / 2.0, (s["z"] + tz) / 2.0)
                    R["legRoad"] = bool(si and si.get("road")) and dist > 5.0
                if R.get("legRoad") and dt > 0.0:
                    if not R.get("onLeg"):
                        go = True
                        sig = any(abs(sx - s["x"]) < 14.0 and abs(sz - s["z"]) < 14.0 for sx, sz in (peds.signals or ()))
                        if sig:
                            t_t = traffic.time if traffic is not None else 0.0
                            go = walk_time_left(t_t, abs(dx) > abs(dz)) + 5.0 >= dist / max(0.5, R["speed"])
                        if go and hasattr(peds, "_car_in_path") and peds._car_in_path(s["x"], s["z"], tx, tz):
                            go = False
                        if go:
                            R["onLeg"] = True
                        else:
                            sp = 0.0
                    else:
                        R["chk"] = R.get("chk", 0.0) - dt
                        if R["chk"] <= 0.0:
                            R["chk"] = 0.25
                            R["blocked"] = bool(
                                hasattr(peds, "_car_in_path")
                                and peds._car_in_path(s["x"], s["z"], s["x"] + (dx / dist) * 1.6, s["z"] + (dz / dist) * 1.6)
                            )
                    if R.get("onLeg") and R.get("blocked"):
                        sp = 0.0
                a["control"] = {"direction": {"x": dx / dist, "y": -dz / dist, "z": 0.0}, "speed": sp, "jump": False}

        c = a["control"]
        cx_d = c["direction"].get("x") or 0.0
        cy_d = c["direction"].get("y") or 0.0
        dl = math.hypot(cx_d, cy_d)
        body = a.get("body")
        if body is not None:
            sp = _clamp(_num(c.get("speed"), 0.0), 0.0, 6.0) if (a.get("route") or dl > 1e-6) else 0.0
            if dt > 0.0:
                body.step({"dx": cx_d if dl > 1e-6 else 0.0, "dz": -cy_d if dl > 1e-6 else 0.0, "speed": sp}, dt)
            body.place()
            s["x"] = body.x
            s["y"] = body.y
            s["z"] = body.z
            s["yaw"] = _wrap180(_h_to_yaw(body.h))
            s["speed"] = body.v
            p.yaw = body.h
            return

        speed = _clamp(_num(c.get("speed"), 0.0), 0.0, 12.0) if (a.get("route") or dl > 1e-6) else 0.0
        s["speed"] = speed
        if dl > 1e-6 and dt > 0.0:
            ux = cx_d / dl
            uy = cy_d / dl
            s["x"] += ux * speed * dt
            s["z"] += -uy * speed * dt
            if DK04 and a.get("route"):
                q = st38_push_out(s["x"], s["z"])
                if q is not None:
                    s["x"] = q[0]
                    s["z"] = q[1]
            want = math.atan2(uy, ux) * R2D
            d = _wrap180(want - s["yaw"])
            m = 300.0 * dt
            s["yaw"] = _wrap180(s["yaw"] + (d if abs(d) <= m else _sign(d) * m))
        s["y"] = ground_at(s["x"], s["z"], s["y"])
        h = _yaw_to_h(s["yaw"])
        p.yaw = h
        m4 = Mat4().compose(
            Vec3(s["x"], s["y"], s["z"]),
            Quat().set_from_euler(Euler(0.0, h, 0.0)),
            Vec3(1.0, 0.92 + ((p.idx * 29) % 10) / 55.0, 1.0),
        )
        peds.mesh.set_matrix_at(p.idx, m4)
        if rig.st is not None:
            rig.st["speed"][p.idx] = max(0.3, speed)
        rig.set_amp(p.idx, 1.0 if speed > 0.08 else 0.0)

    def primary_sensor() -> dict[str, Any] | None:
        rgb_l = None
        any_l = None
        rgb = None
        for a in actors.values():
            if a["kind"] != "sensor" or _is_radar(a["type_id"]):
                continue
            is_rgb = a["type_id"] == "sensor.camera.rgb"
            if is_rgb and a["listening"] and rgb_l is None:
                rgb_l = a
            if a["listening"] and any_l is None:
                any_l = a
            if is_rgb and rgb is None:
                rgb = a
        return rgb_l or any_l or rgb

    def pose_for(T: dict[str, Any], hfov: float, aspect: float) -> dict[str, Any]:
        return {"p": _to_three(T["location"]), "q": _cam_quat(T["rotation"]), "fov": _hfov_to_vfov(hfov, aspect), "aspect": aspect}

    def win_aspect() -> float:
        W_px, H_px = draw_size()
        return W_px / H_px

    def view_pose() -> dict[str, Any]:
        pr = primary_sensor()
        if pr is not None:
            return pose_for(sensor_world(pr), pr["attributes"]["fov"], win_aspect())
        return pose_for({"location": spectator["loc"], "rotation": spectator["rot"]}, 90.0, win_aspect())

    def update_camera() -> None:
        cam.center.copy(_to_three(spectator["loc"]))
        cam.pose = view_pose()
        cam.apply(cam.pose)

    def take_body(a: dict[str, Any]) -> Any:
        if a.get("body") is not None:
            return a["body"]
        T = actor_transform(a)
        p3 = _to_three(T["location"])
        vel = velocity_of(a)
        v = math.hypot(vel["x"], vel["y"])
        kind = a["car"].kind if a["kind"] == "vehicle" else None
        hh = traffic.car_half(kind) if kind else [0.3, 0.3]
        ht = veh_dims(kind)[1] if kind else 1.5
        h_val = _yaw_to_h(T["rotation"]["yaw"])

        class _BodyView:
            def __init__(self) -> None:
                self.x = p3.x
                self.y = p3.y
                self.z = p3.z
                self.h = h_val
                self.v = v
                self.hw = hh[0]
                self.hl = hh[1]
                self.ht = ht
                self.car = a.get("car")
                self.kind = kind
                self.hidden = False

            def pose(self) -> list[float]:
                return [self.x, self.y, self.z, self.h, self.v, 0.0]

        return _BodyView()

    def follow_step(dt: float) -> None:
        a = actors[follow["id"]]
        if follow["cam"] is None:
            follow["cam"] = FollowCam(engine, PP)
        F = follow["cam"]
        b = take_body(a)
        F.auto = True
        if a["kind"] == "vehicle":
            F.mode = "bonnet" if follow["mode"] == "bonnet" else "chase"
            F.car(b, dt)
        else:
            F.mode = "first" if follow["mode"] == "first" else "third"
            F.walker(b, dt)
            if a.get("body") is not None:
                a["body"].place()
        c = engine.camera
        e = Euler().set_from_quaternion(c.quaternion, "YXZ")
        spectator["loc"] = _from_three(c.position)
        spectator["rot"] = {
            "pitch": round(e.x * R2D, 4),
            "yaw": round(math.atan2(math.cos(e.y), -math.sin(e.y)) * R2D, 4),
            "roll": round(-e.z * R2D, 4),
        }

    engine.idle_nap = lambda: (settings["idle_nap_ms"] if (settings["synchronous_mode"] and not busy) else 0)

    def pre_step(dt: float) -> None:
        if dt > 0.0:
            for a in actors.values():
                if a["kind"] == "vehicle" and a["car"].manual:
                    step_vehicle(a, dt)
        if not busy:
            cam.center.copy(_to_three(spectator["loc"]))
            cam.pose = view_pose()

    def post_step(dt: float) -> None:
        nonlocal step_wait
        any_w = False
        X = None
        if traffic is not None:
            if not hasattr(traffic, "_crossers") or traffic._crossers is None:
                traffic._crossers = []
            X = traffic._crossers
        for a in actors.values():
            if a["kind"] != "walker" or not a["ped"].manual:
                continue
            place_walker(a, dt)
            any_w = True
            if X is not None:
                si = surf_info(a["st"]["x"], a["st"]["z"])
                if not si or not _FOOTWAY_RE.match(si.get("kind") or ""):
                    X.append(a["st"]["x"])
                    X.append(a["st"]["z"])
        if any_w and peds is not None:
            peds.mesh.instance_matrix.needs_update = True
        if follow["id"] and dt > 0.0 and follow["id"] in actors:
            follow_step(dt)
        if not busy or step_wait is not None:
            update_camera()
        if take_rec is not None and dt > 0.0 and take_rec["id"] in actors:
            take_rec["rec"].sample(dt, take_body(actors[take_rec["id"]]))
        if step_wait is not None and dt > 0.0:
            w = step_wait
            step_wait = None
            if not w.done():
                w.set_result(None)

    def warn_sensor_errors(rows: list[dict[str, Any]] | None, *, all_errs: bool = False) -> None:
        now = time.perf_counter() * 1000.0
        for e in rows or ():
            if not e or not e.get("error"):
                continue
            if not all_errs and e["error"] == "needs_renderer":
                continue
            ids = list(dict.fromkeys(e.get("sensors") or ()))
            key = f"{','.join(str(x) for x in ids)}:{e['error']}"
            prev = sensor_warn_log.get(key)
            if prev is not None and now - prev["at"] < 5000.0:
                continue
            sensor_warn_log[key] = {"at": now, "ids": set(ids)}
            print(f"[api] sensor {', '.join(str(x) for x in ids)} ({e.get('type_id') or 'sensor'}): {e['error']}: {e.get('message') or ''}")

    async def advance(dt: float) -> None:
        nonlocal step_wait
        if not (dt > 0.0):
            await next_frame_fn()
            return
        loop = asyncio.get_running_loop()
        done: asyncio.Future[None] = loop.create_future()
        step_wait = done
        try:
            adv = advance_fn(dt)
            adv_task = asyncio.ensure_future(adv) if inspect.isawaitable(adv) else None
            if adv_task is None:
                await done
            else:
                await asyncio.wait({done, adv_task}, return_when=asyncio.FIRST_COMPLETED)
                if not adv_task.done():
                    await adv_task
        finally:
            step_wait = None

    def due_sensors(t: float) -> list[dict[str, Any]]:
        out = []
        for a in actors.values():
            if a["kind"] != "sensor" or not a["listening"]:
                continue
            tick_s = a["attributes"]["sensor_tick"]
            if t - a["lastT"] < tick_s - 1e-6:
                continue
            if free_run and a["lastErrorT"] is not None:
                if t - a["lastErrorT"] < max(tick_s, 1.0) - 1e-6:
                    continue
            out.append(a)
        return out

    def label_actor(key: str | None) -> int:
        m = _API_UID_RE.search(key or "")
        if m:
            aid = int(m.group(1))
            if aid in actors:
                return aid
        return 0

    def labels_out(labels: dict[str, Any], T: dict[str, Any]) -> dict[str, Any]:
        inst = []
        for r in labels["instances"]:
            o: dict[str, Any] = {
                "id": r["id"],
                "class_id": r["class_id"],
                "class": r["class"],
                "actor_id": label_actor(r.get("key")),
                "bbox": r["bbox"],
                "area": r["area"],
                "truncated": r["truncated"],
            }
            if r.get("amodal_bbox"):
                o["amodal_bbox"] = r["amodal_bbox"]
                o["occlusion"] = r.get("occlusion", 0)
            pose = r.get("pose")
            if pose and pose.get("pos"):
                p = pose["pos"]
                o["location"] = _from_three(Vec3(p[0], p[1], p[2]))
                if "yaw" in pose and pose["yaw"] is not None:
                    o["yaw"] = round(_wrap180(_h_to_yaw(pose["yaw"])), 3)
                if pose.get("dims"):
                    dims = pose["dims"]
                    o["extent"] = {"x": dims[2] / 2.0, "y": dims[0] / 2.0, "z": dims[1] / 2.0}
            inst.append(o)
        return {"camera": labels["camera"], "sensor_transform": T, "instances": inst, "classes": labels["classes"]}

    def emit(owner: int, meta: dict[str, Any], blobs: list[Any]) -> None:
        if host is not None:
            host["emit"]({**meta, "cid": owner or 0}, blobs)
        else:
            events.append({"meta": meta, "blobs": blobs})
            if len(events) > 64:
                events.pop(0)

    async def render_client_sensors(
        P: Any,
        ordered: list[tuple[str, list[dict[str, Any]]]],
        pr: dict[str, Any] | None,
        tlog: list[dict[str, Any]] | None,
    ) -> None:
        for _, g in ordered:
            lead = g[0]
            T = sensor_world(lead)
            attrs = lead["attributes"]
            radar = _is_radar(lead["type_id"])
            if radar:
                W_px = attrs["taps"]
                H_px = attrs["rx_rows"] * attrs["rx_cols"] * attrs["tx_rows"] * attrs["tx_cols"]
            else:
                W_px = attrs["image_size_x"]
                H_px = attrs["image_size_y"]
            outs = list(dict.fromkeys(o for a in g for o in a["outputs"]))
            t0 = time.perf_counter() * 1000.0
            try:
                capture = P.get("group") if isinstance(P, dict) else getattr(P, "group", None)
                if not callable(capture):
                    raise ApiError("renderer_gone", "the renderer went away")
                cap_arg: dict[str, Any] = {
                    "frame": frame,
                    "t": sim_time,
                    "primary": pr is not None and any(a is pr for a in g),
                    "sensors": [a["id"] for a in g],
                    "outputs": outs,
                    "width": W_px,
                    "height": H_px,
                    "transform": T,
                }
                if radar:
                    cap_arg["fov"] = 90.0
                    cap_arg["pose"] = pose_for(T, 90.0, 1.0)
                    cap_arg["radar"] = _radar_block(attrs)
                else:
                    rgb_a = next((a for a in g if a["type_id"] == "sensor.camera.rgb"), lead)
                    cap_arg["fov"] = attrs["fov"]
                    cap_arg["pose"] = pose_for(T, attrs["fov"], W_px / H_px)
                    cap_arg["amodal"] = max(a["attributes"].get("amodal") or 0 for a in g)
                    cap_arg["min_pixels"] = min(a["attributes"].get("min_pixels") or 30 for a in g)
                    cap_arg["exposure"] = {
                        "mode": rgb_a["attributes"].get("exposure_mode") or "auto",
                        "compensation": rgb_a["attributes"].get("exposure_compensation") or 0,
                    }
                    if rgb_a["attributes"].get("render_mode") == "pathtrace":
                        cap_arg["mode"] = "pathtrace"
                        cap_arg["spp"] = rgb_a["attributes"].get("samples_per_pixel") or 64
                r = await capture(cap_arg)
            except Exception as e:
                unserved = getattr(e, "unserved", None) or outs
                err_code = getattr(e, "code", None) or "internal"
                for a in g:
                    miss = [o for o in a["outputs"] if o in unserved]
                    if not miss:
                        continue
                    a["lastErrorT"] = sim_time
                    if tlog is not None:
                        tlog.append({
                            "sensors": [a["id"]],
                            "type_id": a["type_id"],
                            "error": err_code,
                            "outputs": miss,
                            "renderer": getattr(e, "renderer", None),
                            "available": getattr(e, "available", None),
                            "message": str(e),
                        })
                continue

            unserved = r.get("unserved") or []
            for a in g:
                miss = [o for o in a["outputs"] if o in unserved]
                if miss:
                    a["lastErrorT"] = sim_time
                    if tlog is not None:
                        rend = r.get("renderer")
                        avail = r.get("available") or []
                        tlog.append({
                            "sensors": [a["id"]],
                            "type_id": a["type_id"],
                            "error": "needs_renderer",
                            "outputs": miss,
                            "renderer": rend,
                            "available": r.get("available"),
                            "message": f"{f'renderer {rend!r}' if rend else 'the attached renderer'} serves {', '.join(avail) or 'other outputs'} but not {', '.join(miss)}",
                        })
                    continue
                meta: dict[str, Any] = {
                    "event": "sensor",
                    "sensor": a["id"],
                    "type_id": a["type_id"],
                    "frame": frame,
                    "timestamp": round(sim_time, 6),
                    "transform": T,
                    "width": r.get("width") or W_px,
                    "height": r.get("height") or H_px,
                }
                if not radar:
                    meta["fov"] = a["attributes"]["fov"]
                blob = None
                tid = a["type_id"]
                planes = r["planes"]
                if radar:
                    blob = planes.get("cir")
                    meta["format"] = "cir_c64"
                    meta["cir"] = r.get("cir")
                    meta["truth"] = radar_truth(T, meta["timestamp"])
                elif tid == "sensor.camera.rgb":
                    blob = planes.get("rgb")
                    meta["format"] = "rgba8"
                elif tid == "sensor.camera.semantic_segmentation":
                    blob = planes.get("semantic")
                    meta["format"] = "class_u8"
                elif tid == "sensor.camera.instance_segmentation":
                    blob = planes.get("instance")
                    meta["format"] = "instance_rgba8"
                    if r.get("labels"):
                        meta["labels"] = labels_out(r["labels"], T)
                elif tid == "sensor.camera.depth":
                    blob = planes.get("depth")
                    meta["format"] = "depth_f32"
                    meta["depth_max"] = r.get("depth_max")
                elif tid == "sensor.camera.bounding_boxes":
                    meta["format"] = "labels"
                    if r.get("labels"):
                        meta["labels"] = labels_out(r["labels"], T)
                    else:
                        continue
                if tid != "sensor.camera.bounding_boxes" and blob is None:
                    continue
                a["lastT"] = sim_time
                a["lastErrorT"] = None
                emit(a["owner"], meta, [blob] if blob is not None else [])
            if tlog is not None:
                row: dict[str, Any] = {
                    "sensors": [a["id"] for a in g],
                    "switch": not (pr is not None and any(a is pr for a in g)),
                    "render_ms": r.get("ms"),
                    "renderer": r.get("timing"),
                    "total_ms": round((time.perf_counter() * 1000.0) - t0, 1),
                }
                if unserved:
                    row["unserved"] = unserved
                tlog.append(row)

    async def run_sensors(live: list[dict[str, Any]], _step_rgb: Any = None, tlog: list[dict[str, Any]] | None = None) -> None:
        live = [a for a in live if a["listening"] and a["id"] in actors]
        if not live:
            return
        P = get_perc()
        groups: dict[str, list[dict[str, Any]]] = {}
        for a in live:
            attrs = a["attributes"]
            if _is_radar(a["type_id"]):
                # one capture carries one radar configuration, so radars share only an identical one
                key = f"radar|{a['parent']}|{a['rel']}|{_radar_block(attrs)}"
            else:
                key = f"camera|{a['parent']}|{a['rel']}|{attrs['fov']}|{attrs['image_size_x']}|{attrs['image_size_y']}"
            groups.setdefault(key, []).append(a)
        pr = primary_sensor()
        ordered = sorted(
            groups.items(),
            key=lambda kv: 0 if (pr is not None and any(a is pr for a in kv[1])) else 1,
        )
        pgroup = P.get("group") if isinstance(P, dict) else getattr(P, "group", None)
        if P and pgroup:
            await render_client_sensors(P, ordered, pr, tlog)
            return
        for _, g in ordered:
            for a in g:
                a["lastErrorT"] = sim_time
                if tlog is not None:
                    tlog.append({
                        "sensors": [a["id"]],
                        "type_id": a["type_id"],
                        "error": "needs_renderer",
                        "outputs": list(a["outputs"]),
                        "renderer": None,
                        "available": [],
                        "message": f"{a['type_id']} {a['id']}: no renderer is attached (the headless core has no pixels); needs {', '.join(a['outputs'])}",
                    })

    async def tick(params: dict[str, Any] | None = None) -> dict[str, Any]:
        nonlocal frame, sim_time, busy
        params = params or {}
        _need(settings["synchronous_mode"], "not_synchronous", "world.tick needs synchronous mode (world.apply_settings)")
        dt = _num(params.get("dt"), settings["fixed_delta_seconds"])
        t0 = time.perf_counter() * 1000.0
        busy = True
        engine.wake()
        try:
            update_camera()
            due = due_sensors(sim_time + dt)
            await advance(dt)
            frame += 1
            sim_time += dt
            timing: dict[str, Any] = {"step_ms": round((time.perf_counter() * 1000.0) - t0, 1), "sensors": []}
            await run_sensors(due, None, timing["sensors"])
            warn_sensor_errors(timing["sensors"])
            timing["total_ms"] = round((time.perf_counter() * 1000.0) - t0, 1)
        finally:
            busy = False
            engine._grab = None
        return {"frame": frame, "timestamp": round(sim_time, 6), "timing": timing}

    async def _async_runner() -> None:
        nonlocal frame, sim_time, busy
        last = time.perf_counter()
        try:
            while free_run:
                await asyncio.sleep(0.016)
                if not free_run or busy:
                    continue
                now = time.perf_counter()
                sim_time += min(0.1, now - last)
                last = now
                frame += 1
                due = due_sensors(sim_time)
                if due:
                    busy = True
                    set_freerun_fn(False)
                    errs: list[dict[str, Any]] = []
                    try:
                        await run_sensors(due, None, errs)
                    finally:
                        busy = False
                        set_freerun_fn(free_run)
                    warn_sensor_errors(errs, all_errs=True)
        except asyncio.CancelledError:
            pass

    def set_async(on: bool) -> None:
        nonlocal free_run, async_task
        free_run = on
        set_freerun_fn(on)
        engine.wake()
        if on and async_task is None:
            async_task = asyncio.create_task(_async_runner())
        elif not on and async_task is not None:
            async_task.cancel()
            async_task = None

    def walk_route(from3: Vec3, to3: Vec3) -> dict[str, Any] | None:
        E = [e for e in peds.walkEdges if not e.dead and e.pts and len(e.pts) >= 2 and e.len >= 3.0]
        nodes: list[list[float]] = []
        key_map: dict[str, int] = {}

        def node_at(x: float, z: float) -> int:
            k = f"{round(x * 2.0)}_{round(z * 2.0)}"
            i = key_map.get(k)
            if i is None:
                i = len(nodes)
                nodes.append([x, z])
                key_map[k] = i
            return i

        adj: dict[int, list[tuple[int, float, list[list[float]]]]] = {}

        def link(i: int, j: int, w: float, pts: list[list[float]]) -> None:
            adj.setdefault(i, []).append((j, w, pts))

        ends: list[int] = []
        for e in E:
            A = e.pts[0]
            B = e.pts[-1]
            ia = node_at(A[0], A[2])
            ib = node_at(B[0], B[2])
            pts = [[q[0], q[2]] for q in e.pts]
            link(ia, ib, e.len, pts)
            link(ib, ia, e.len, pts[::-1])
            ends.append(ia)
            ends.append(ib)

        uniq = list(dict.fromkeys(ends))
        for i in uniq:
            x, z = nodes[i]
            c = []
            for j in uniq:
                if j == i:
                    continue
                d2 = (nodes[j][0] - x) ** 2 + (nodes[j][1] - z) ** 2
                if 25.0 < d2 < 34.0 * 34.0:
                    c.append((d2, j))
            c.sort(key=lambda item: item[0])
            for d2, j in c[:2]:
                w = math.sqrt(d2) * 1.15
                link(i, j, w, [[x, z], nodes[j]])
                link(j, i, w, [nodes[j], [x, z]])

        def snap(x: float, z: float) -> dict[str, Any] | None:
            best = None
            bd = 1e18
            for e in E:
                P = e.pts
                for k in range(1, len(P)):
                    ax, az = P[k - 1][0], P[k - 1][2]
                    bx, bz = P[k][0], P[k][2]
                    dx = bx - ax
                    dz = bz - az
                    l2 = dx * dx + dz * dz or 1e-9
                    t = _clamp(((x - ax) * dx + (z - az) * dz) / l2, 0.0, 1.0)
                    px = ax + dx * t
                    pz = az + dz * t
                    d2 = (x - px) ** 2 + (z - pz) ** 2
                    if d2 < bd:
                        bd = d2
                        best = {"e": e, "k": k, "px": px, "pz": pz, "dist": math.sqrt(d2)}
            return best

        s = snap(from3.x, from3.z)
        g = snap(to3.x, to3.z)
        if s is None or g is None:
            return None

        S = len(nodes)
        nodes.append([s["px"], s["pz"]])
        G = len(nodes)
        nodes.append([g["px"], g["pz"]])

        def poly_len(pts: list[list[float]]) -> float:
            tot = 0.0
            for i in range(1, len(pts)):
                tot += math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
            return tot

        def join_edge(n: int, sn: dict[str, Any], back: bool) -> None:
            e = sn["e"]
            A = e.pts[0]
            B = e.pts[-1]
            ia = key_map[f"{round(A[0] * 2.0)}_{round(A[2] * 2.0)}"]
            ib = key_map[f"{round(B[0] * 2.0)}_{round(B[2] * 2.0)}"]
            to_a = [[sn["px"], sn["pz"]]] + [[q[0], q[2]] for q in reversed(e.pts[: sn["k"]])]
            to_b = [[sn["px"], sn["pz"]]] + [[q[0], q[2]] for q in e.pts[sn["k"] :]]
            if not back:
                link(n, ia, poly_len(to_a), to_a)
                link(n, ib, poly_len(to_b), to_b)
            else:
                link(ia, n, poly_len(to_a), to_a[::-1])
                link(ib, n, poly_len(to_b), to_b[::-1])

        join_edge(S, s, False)
        join_edge(G, g, True)
        if s["e"] is g["e"]:
            direct = [[s["px"], s["pz"]], [g["px"], g["pz"]]]
            link(S, G, math.hypot(s["px"] - g["px"], s["pz"] - g["pz"]), direct)

        gx, gz = nodes[G]
        dist: dict[int, float] = {S: 0.0}
        prev: dict[int, tuple[int, list[list[float]]]] = {}
        heap: list[tuple[float, int]] = [(math.hypot(nodes[S][0] - gx, nodes[S][1] - gz), S)]
        closed: set[int] = set()
        while heap:
            _, u = heapq.heappop(heap)
            if u == G:
                break
            if u in closed:
                continue
            closed.add(u)
            du = dist[u]
            for j, w, pts in adj.get(u, ()):
                nd = du + w
                if nd < dist.get(j, math.inf):
                    dist[j] = nd
                    prev[j] = (u, pts)
                    heapq.heappush(heap, (nd + math.hypot(nodes[j][0] - gx, nodes[j][1] - gz), j))
            if len(closed) > 20000:
                break

        if G not in prev:
            return None
        chain: list[list[list[float]]] = []
        v = G
        while v != S:
            u, pts = prev[v]
            chain.append(pts)
            v = u
        out: list[list[float]] = [[from3.x, from3.z]]
        for seg in reversed(chain):
            for q in seg:
                last_pt = out[-1]
                if math.hypot(q[0] - last_pt[0], q[1] - last_pt[1]) > 0.2:
                    out.append(q)
        out.append([to3.x, to3.z])
        return {"pts": out, "length": dist[G] + s["dist"] + g["dist"]}

    def waypoint_out(e: Any, d: float, dir_s: int, lane: int) -> dict[str, Any]:
        p = lane_pose(e, d, dir_s, lane)
        in_junc = d < (e.mouthA or 0.0) or d > e.len - (e.mouthB or 0.0)
        return {
            "id": f"{e.id}:{dir_s}:{lane}:{d:.2f}",
            "road_id": e.id,
            "lane_id": lane + 1 if dir_s > 0 else -(lane + 1),
            "s": round(d, 3),
            "transform": {
                "location": _from_three(Vec3(p["x"], p["y"], p["z"])),
                "rotation": {"pitch": 0.0, "yaw": round(_wrap180(_h_to_yaw(p["h"])), 3), "roll": 0.0},
            },
            "lane_width": round(min(3.4, max(3.0, e.width - 0.6) / max(1, e.lanes)), 2),
            "lanes": lanes_for(e),
            "road_name": e.name or None,
            "is_junction": in_junc,
            "road_class": e.rclass,
            "oneway": e.oneway != 0,
            "speed_limit": round(e.speed * 3.6, 1),
        }

    def parse_wp(wid: Any) -> tuple[Any, int, int, float]:
        parts = str(wid).split(":")
        eid = int(parts[0])
        dir_s = int(parts[1])
        lane = int(parts[2])
        d = float(parts[3])
        e = traffic.edges.get(eid)
        _need(e is not None, "no_such_waypoint", f"waypoint {wid} is not on a loaded road")
        return e, dir_s, lane, d

    def waypoint_next(wid: Any, distance: float) -> list[dict[str, Any]]:
        e, dir_s, lane, d = parse_wp(wid)
        nd = d + dir_s * distance
        if 0.0 <= nd <= e.len:
            return [waypoint_out(e, nd, dir_s, lane)]
        rem = (nd - e.len) if dir_s > 0 else -nd
        node_key = e.b if dir_s > 0 else e.a
        n = (getattr(traffic, "junction", None) or {}).get(node_key) or traffic.nodes.get(node_key)
        if not n:
            return []
        out = []
        for o in n["out"]:
            ne = traffic.edges.get(o["id"])
            if ne is None or ne is e or (ne.oneway != 0 and o["dir"] != ne.oneway):
                continue
            ld = lanes_for(ne)
            dd = min(ne.len, rem) if o["dir"] > 0 else max(0.0, ne.len - rem)
            out.append(waypoint_out(ne, dd, o["dir"], min(lane, ld - 1)))
        return out

    def spawn_points(center: dict[str, Any], radius: float, spacing: float) -> list[dict[str, Any]]:
        c3 = _to_three(center)
        out = []
        for e in traffic.edges.values():
            if e.minor or e.len < 20.0:
                continue
            mid = traffic.sample_edge(e, e.len / 2.0)
            if math.hypot(mid.x - c3.x, mid.z - c3.z) > radius + e.len / 2.0:
                continue
            dirs = (e.oneway,) if e.oneway != 0 else (1, -1)
            for dir_s in dirs:
                for lane in range(lanes_for(e)):
                    d = (e.mouthA or 0.0) + 8.0
                    end_d = e.len - (e.mouthB or 0.0) - 8.0
                    while d < end_d:
                        p = lane_pose(e, d, dir_s, lane)
                        if math.hypot(p["x"] - c3.x, p["z"] - c3.z) <= radius:
                            out.append({
                                "location": _from_three(Vec3(p["x"], p["y"] + 0.3, p["z"])),
                                "rotation": {"pitch": 0.0, "yaw": round(_wrap180(_h_to_yaw(p["h"])), 3), "roll": 0.0},
                            })
                        d += spacing
        return out

    def junctions(center: dict[str, Any], radius: float) -> list[dict[str, Any]]:
        c3 = _to_three(center)
        out = []
        seen: set[int] = set()
        j_map = getattr(traffic, "junction", None) or {}
        for k, n in traffic.nodes.items():
            g = j_map.get(k) or n
            gid = id(g)
            if gid in seen:
                continue
            seen.add(gid)
            keys = g.get("keys") or [k]
            pts = [[float(v) for v in kk.split("_")] for kk in keys]
            x = sum(pt[0] for pt in pts) / len(pts)
            z = sum(pt[1] for pt in pts) / len(pts)
            if math.hypot(x - c3.x, z - c3.z) > radius:
                continue
            arms = []
            for o in g["out"]:
                e = traffic.edges.get(o["id"])
                if e is None:
                    continue
                s = traffic.sample_edge(e, 2.0 if o["dir"] > 0 else e.len - 2.0)
                arms.append({
                    "road_id": e.id,
                    "heading": round(_wrap180(_h_to_yaw(math.atan2(s.dirx * o["dir"], s.dirz * o["dir"]))), 1),
                    "lanes": e.lanes,
                    "oneway": e.oneway != 0,
                    "road_class": e.rclass,
                    "road_name": e.name or None,
                })
            if len(arms) < 3:
                continue
            signalized = any(kk in traffic.signals for kk in keys)
            names = sorted({a["road_name"] for a in arms if a["road_name"]})
            out.append({
                "id": keys[0],
                "location": _from_three(Vec3(x, ground_at(x, z, 0.0) or 0.0, z)),
                "signalized": signalized,
                "names": names,
                "arms": arms,
            })
        cx_e = float(center.get("x") or 0.0)
        cy_e = float(center.get("y") or 0.0)
        out.sort(key=lambda item: math.hypot(item["location"]["x"] - cx_e, item["location"]["y"] - cy_e))
        return out

    def light_state(heading: float) -> dict[str, Any]:
        h = _yaw_to_h(heading)
        serves_ew = abs(math.sin(h)) > abs(math.cos(h))
        t = traffic.time if traffic is not None else 0.0
        c = ((t % 40.0) + 40.0) % 40.0
        st = signal_state(t, serves_ew)
        edges = (20.0, 35.0, 38.0, 60.0) if serves_ew else (15.0, 18.0, 40.0, 55.0)
        next_edge = next((b for b in edges if b > c), 40.0)
        state_map = {"G": "green", "A": "yellow", "R": "red"}
        return {
            "state": state_map[st],
            "time_left": round(next_edge - c, 2),
            "cycle": 40,
            "axis": "east_west" if serves_ew else "north_south",
        }

    def set_ambient(v: Any, w: Any) -> dict[str, int]:
        if traffic is not None and v is not None:
            traffic.target = max(0, int(v))
            for i in range(len(traffic.cars) - 1, -1, -1):
                if len(traffic.cars) - traffic.apiCount <= traffic.target:
                    break
                if not traffic.cars[i].api:
                    traffic._remove(i)
        if peds is not None and w is not None:
            peds.target = max(0, int(w))
            for i in range(len(peds.peds) - 1, -1, -1):
                if len(peds.peds) - peds.apiCount <= peds.target:
                    break
                if not peds.peds[i].api:
                    peds._remove(i)
            if peds.traffic is not None:
                peds.traffic._crossers = []
        return {"vehicles": traffic.target if traffic is not None else 0, "walkers": peds.target if peds is not None else 0}

    gpu_name: str | None = None

    def get_gpu() -> str:
        nonlocal gpu_name
        if gpu_name is None:
            try:
                gl = engine.renderer["get_context"]()
                ext = gl["get_extension"]("WEBGL_debug_renderer_info")
                gpu_name = str(gl["get_parameter"](ext["UNMASKED_RENDERER_WEBGL"]) if ext else gl["get_parameter"](gl["RENDERER"]))
            except Exception:
                gpu_name = "?"
        return gpu_name

    # ---- Handlers
    def h_server_info(_p: dict[str, Any], _owner: int) -> dict[str, Any]:
        W_px, H_px = draw_size()
        return {
            "api_version": API_VERSION,
            "engine": "valdrada",
            "map": "NYC",
            "frame": frame,
            "timestamp": sim_time,
            "synchronous_mode": settings["synchronous_mode"],
            "fixed_delta_seconds": settings["fixed_delta_seconds"],
            "resolution": [W_px, H_px],
            "gpu": get_gpu(),
            "fps": round(engine.fps or 0.0, 1),
            "geo_origin": {"lat": LAT0, "lon": LON0},
            "vehicles": len(vehicle_kinds),
            "walker_variants": len(variants),
        }

    def h_get_settings(_p: dict[str, Any], _owner: int) -> dict[str, Any]:
        return dict(settings)

    def h_apply_settings(p: dict[str, Any], _owner: int) -> dict[str, Any]:
        if p.get("fixed_delta_seconds") is not None:
            settings["fixed_delta_seconds"] = _clamp(float(p["fixed_delta_seconds"]), 0.001, 0.5)
        if "synchronous_mode" in p:
            settings["synchronous_mode"] = bool(p["synchronous_mode"])
            set_async(not settings["synchronous_mode"])
        if p.get("idle_nap_ms") is not None:
            settings["idle_nap_ms"] = _clamp(_num(p["idle_nap_ms"], 0.0), 0.0, 1000.0)
            engine.wake()
        return {**settings, "frame": frame}

    async def h_wait_until_loaded(p: dict[str, Any], _owner: int) -> dict[str, Any]:
        nonlocal busy
        t0 = time.perf_counter() * 1000.0
        limit = _num(p.get("timeout"), 120.0) * 1000.0
        quiet = 0
        last = ""
        busy = True
        engine.wake()
        try:
            update_camera()
            while (time.perf_counter() * 1000.0) - t0 < limit:
                await next_frame_fn()
                s = get_recstat()
                key = f"{s.get('near')}|{s.get('macro')}|{s.get('dressActive')}"
                ready_u = streamer.ready_under() if hasattr(streamer, "ready_under") else True
                if s.get("idle") and s.get("dressQ", 0) == 0 and key == last and ready_u:
                    quiet += 1
                else:
                    quiet = 0
                last = key
                if quiet >= 10:
                    return {
                        "loaded": True,
                        "seconds": round(((time.perf_counter() * 1000.0) - t0) / 1000.0, 1),
                        "tiles": s.get("near", 0),
                        "macro": s.get("macro", 0),
                    }
            return {"loaded": False, "seconds": round(((time.perf_counter() * 1000.0) - t0) / 1000.0, 1)}
        finally:
            busy = False

    def h_get_snapshot(_p: dict[str, Any], _owner: int) -> dict[str, Any]:
        return {
            "frame": frame,
            "timestamp": sim_time,
            "actors": [
                {
                    "id": a["id"],
                    "type_id": a["type_id"],
                    "transform": actor_transform(a),
                    "velocity": velocity_of(a),
                }
                for a in actors.values()
                if a["kind"] != "controller"
            ],
        }

    def h_get_actors(p: dict[str, Any], _owner: int) -> list[dict[str, Any]]:
        filt = p.get("filter")
        pat = re.compile("^" + re.escape(str(filt)).replace(r"\*", ".*") + "$") if filt else None
        return [describe(a) for a in actors.values() if pat is None or pat.match(a["type_id"])]

    def h_spawn_actor(p: dict[str, Any], owner: int) -> dict[str, Any]:
        bp = str(p.get("blueprint") or "")
        attrs = p.get("attributes") or {}
        pt = p.get("transform") or {}
        T = {
            "location": {"x": 0.0, "y": 0.0, "z": 0.0, **(pt.get("location") or {})},
            "rotation": {"pitch": 0.0, "yaw": 0.0, "roll": 0.0, **(pt.get("rotation") or {})},
        }
        attach_to = int(p.get("attach_to") or 0)
        if bp.startswith("vehicle."):
            a = spawn_vehicle(bp, attrs, T)
        elif bp.startswith("walker.pedestrian."):
            a = spawn_walker(bp, attrs, T)
        elif bp.startswith("sensor."):
            a = spawn_sensor(bp, attrs, T, attach_to)
        elif bp.startswith("controller."):
            a = spawn_controller(bp, attrs, attach_to)
        elif bp.startswith("static."):
            a = spawn_static(bp, attrs, T)
        else:
            raise ApiError("unknown_blueprint", f"unknown blueprint {bp}")
        a["owner"] = owner
        if not busy:
            update_camera()
        return describe(a)

    def h_set_weather(p: dict[str, Any], _owner: int) -> dict[str, Any]:
        nonlocal rain_set
        tod = p.get("time_of_day")
        if tod:
            _need(tod in ("day", "golden", "dusk", "night"), "bad_weather", "time_of_day is day, golden, dusk or night")
            sky.apply(tod)
        if p.get("rain") is not None and weather is not None:
            rain_set = _clamp(float(p["rain"]), 0.0, 1.0)
            weather.set(rain_set)
        return {"time_of_day": sky.mode, "rain": rain_set}

    def h_set_transform(p: dict[str, Any], _owner: int) -> dict[str, Any]:
        a = actor_of(p["id"])
        T = p.get("transform") or {}
        loc = T.get("location") or {}
        rot = T.get("rotation") or {}
        k = a["kind"]
        if k == "spectator":
            a["loc"] = {**a["loc"], **loc}
            a["rot"] = {**a["rot"], **rot}
        elif k == "sensor":
            a["rel"] = {"location": {**a["rel"]["location"], **loc}, "rotation": {**a["rel"]["rotation"], **rot}}
        elif k == "static":
            a["transform"] = {
                part: {**a["transform"][part], **{key: float(v) for key, v in new.items()}}
                for part, new in (("location", loc), ("rotation", rot))
            }
            a["rev"] += 1
        elif k == "vehicle":
            cur = actor_transform(a)
            p3 = _to_three({**cur["location"], **loc})
            yaw = float(rot["yaw"]) if ("yaw" in rot and rot["yaw"] is not None) else cur["rotation"]["yaw"]
            a["st"].update({"x": p3.x, "z": p3.z, "y": ground_at(p3.x, p3.z, p3.y), "h": _yaw_to_h(yaw)})
            if a.get("body") is not None:
                a["body"].teleport(a["st"]["x"], a["st"]["z"], a["st"]["h"])
            traffic._place_car(a["car"], a["st"]["x"], a["st"]["y"] + 0.002, a["st"]["z"], a["st"]["h"], 1.0 / 30.0)
            if not a["car"].manual:
                a["car"].manual = True
                snap_car_to_lane(a["car"], a["st"]["x"], a["st"]["z"], a["st"]["h"])
                a["car"].manual = False
            else:
                snap_car_to_lane(a["car"], a["st"]["x"], a["st"]["z"], a["st"]["h"], 8.0)
        elif k == "walker":
            p3 = _to_three({**actor_transform(a)["location"], **loc})
            a["st"].update({"x": p3.x, "z": p3.z, "yaw": float(rot["yaw"]) if ("yaw" in rot and rot["yaw"] is not None) else a["st"]["yaw"]})
            if a.get("body") is not None:
                a["body"].teleport(p3.x, p3.z, _yaw_to_h(a["st"]["yaw"]))
            if not a["ped"].manual:
                a["ped"].manual = True
            place_walker(a, 0.0)
            peds.mesh.instance_matrix.needs_update = True
        if not busy:
            update_camera()
        return actor_transform(a)

    def h_set_target_velocity(p: dict[str, Any], _owner: int) -> dict[str, float]:
        a = actor_of(p["id"])
        v = p.get("velocity") or {}
        vx = float(v.get("x") or 0.0)
        vy = float(v.get("y") or 0.0)
        if a["kind"] == "vehicle":
            _need(a["car"].manual, "autopilot", "turn the autopilot off first")
            spd = math.hypot(vx, vy)
            a["st"]["targetV"] = spd * (-1.0 if p.get("reverse") else 1.0)
            if spd > 0.01:
                a["st"]["h"] = _yaw_to_h(math.atan2(vy, vx) * R2D)
        elif a["kind"] == "walker":
            s = math.hypot(vx, vy)
            d_s = s or 1.0
            a["control"] = {"direction": {"x": vx / d_s, "y": vy / d_s, "z": 0.0}, "speed": s, "jump": False}
            a["route"] = None
        return velocity_of(a)

    def h_apply_control(p: dict[str, Any], _owner: int) -> dict[str, Any]:
        a = actor_of(p["id"], "vehicle")
        _need(a["car"].manual, "autopilot", f"vehicle {a['id']} is on autopilot; set_autopilot(False) first")
        c = a["control"]
        for k in ("throttle", "steer", "brake"):
            if k in p and p[k] is not None:
                c[k] = float(p[k])
        for k in ("hand_brake", "reverse"):
            if k in p and p[k] is not None:
                c[k] = bool(p[k])
        a["st"]["targetV"] = None
        return dict(c)

    def h_follow(p: dict[str, Any], _owner: int) -> dict[str, Any]:
        aid = int(p.get("id") or 0)
        if aid:
            a = actor_of(aid)
            _need(a["kind"] in ("vehicle", "walker"), "wrong_actor_type", "only a vehicle or a walker can be followed")
        follow["id"] = aid
        default_mode = "third" if (aid and actors[aid]["kind"] == "walker") else "chase"
        follow["mode"] = str(p.get("mode") or default_mode)
        if follow["cam"] is not None:
            follow["cam"].head = None
            follow["cam"].yaw = 0.0
        if aid:
            b = take_body(actors[aid])
            if follow["cam"] is None:
                follow["cam"] = FollowCam(engine, PP)
            follow["cam"].yaw = b.h + math.pi
            follow["cam"].head = b.h
            follow_step(1.0 / 30.0)
            if not busy:
                update_camera()
        return {"following": aid, "mode": follow["mode"]}

    def h_start_take(p: dict[str, Any], _owner: int) -> dict[str, int]:
        nonlocal take_rec
        a = actor_of(p["id"])
        _need(a["kind"] in ("vehicle", "walker"), "wrong_actor_type", "a take records a vehicle or a walker")
        take_rec = {
            "id": a["id"],
            "rec": TakeRecorder(
                engine,
                {
                    "name": str(p.get("name") or "api_take"),
                    "mode": "drive" if a["kind"] == "vehicle" else "walk",
                    "kind": a["car"].kind if a["kind"] == "vehicle" else None,
                    "time": sky.mode,
                },
            ),
        }
        return {"recording": a["id"]}

    def h_stop_take(_p: dict[str, Any], _owner: int) -> dict[str, Any]:
        nonlocal take_rec
        _need(take_rec is not None, "no_take", "no take is being recorded")
        assert take_rec is not None
        T = take_rec["rec"].finish({"source": "api"})
        take_rec = None
        return T or {"frames": 0}

    def h_obstacle_ahead(p: dict[str, Any], _owner: int) -> dict[str, Any] | None:
        a = actor_of(p["id"], "vehicle")
        q = a["car"]._pose
        if not q:
            return None
        max_d = _clamp(_num(p.get("max_distance"), 30.0), 1.0, 150.0)
        half_w = _clamp(_num(p.get("width"), 2.2), 0.5, 8.0) / 2.0
        fx = math.sin(q[3])
        fz = math.cos(q[3])
        half = veh_dims(a["car"].kind)[2] / 2.0
        best: dict[str, Any] | None = None

        def consider(x: float, z: float, r: float, kind: str, aid: int, v: float) -> None:
            nonlocal best
            rx = x - q[0]
            rz = z - q[2]
            along = rx * fx + rz * fz
            if along < half - 0.5 or along > half + max_d + r:
                return
            if abs(rx * fz - rz * fx) > half_w + r:
                return
            d = along - half - r
            if best is None or d < best["distance"]:
                best = {"distance": round(max(0.0, d), 3), "kind": kind, "actor_id": aid, "speed": round(v or 0.0, 3)}

        for c in traffic.cars:
            if c is a["car"] or not c._pose:
                continue
            cv = (actors.get(c.api, {}).get("st", {}).get("v", 0.0)) if c.manual else c.v
            consider(c._pose[0], c._pose[2], (veh_dims(c.kind)[2] / 2.0) * 0.9, "vehicle", c.api or 0, cv)
        M = peds.mesh.instance_matrix.array
        for w in peds.peds:
            o = w.idx * 16
            consider(float(M[o + 12]), float(M[o + 14]), 0.35, "walker", w.api or 0, 0.0)
        return best

    def h_set_autopilot(p: dict[str, Any], _owner: int) -> dict[str, Any]:
        a = actor_of(p["id"], "vehicle")
        car = a["car"]
        if p.get("enabled"):
            tr = actor_transform(a)
            p3 = _to_three(tr["location"])
            car.manual = False
            ok = snap_car_to_lane(car, p3.x, p3.z, _yaw_to_h(tr["rotation"]["yaw"]), 12.0)
            if not ok:
                car.manual = True
                raise ApiError("off_road", f"vehicle {a['id']} is not within 12 m of a lane it can drive")
            if DK04:
                h0 = _yaw_to_h(tr["rotation"]["yaw"])
                if not car._lr:
                    car._lr = max(1.25, min(3.4, 0.56 * traffic.car_half(car.kind)[1]))
                lr0 = car._lr
                car._yawL = h0
                car._rear = [p3.x - math.sin(h0) * lr0, p3.z - math.cos(h0) * lr0]
            car.v = max(car.v or 0.0, abs(a["st"]["v"]))
            car.next = None
            car.turn = None
            car.dead = False
            car._lfv = 0.0
            rt = p.get("route")
            car.routePlan = [str(s).lower() for s in rt] if isinstance(rt, list) else None
        else:
            tr = actor_transform(a)
            p3 = _to_three(tr["location"])
            car.manual = True
            car.turn = None
            car.next = None
            a["st"].update({
                "x": p3.x,
                "y": ground_at(p3.x, p3.z, p3.y),
                "z": p3.z,
                "h": _yaw_to_h(tr["rotation"]["yaw"]),
                "v": car.v or 0.0,
                "targetV": None,
            })
            if a.get("body") is not None:
                a["body"].teleport(a["st"]["x"], a["st"]["z"], a["st"]["h"])
                a["body"].v = a["st"]["v"]
            a["control"] = {"throttle": 0.0, "steer": 0.0, "brake": 0.0, "hand_brake": False, "reverse": False}
        return {"autopilot": not car.manual, "route": car.routePlan or None}

    def h_walker_apply_control(p: dict[str, Any], _owner: int) -> dict[str, Any]:
        a = actor_of(p["id"], "walker")
        a["ped"].manual = True
        a["route"] = None
        if a.get("ai") is not None:
            a["ai"]["state"] = "stopped"
        d = p.get("direction") or {}
        a["control"] = {
            "direction": {"x": _num(d.get("x"), 0.0), "y": _num(d.get("y"), 0.0), "z": 0.0},
            "speed": _num(p.get("speed"), 1.3),
            "jump": bool(p.get("jump")),
        }
        return dict(a["control"])

    def h_walker_ai_go(p: dict[str, Any], _owner: int) -> dict[str, Any]:
        c = actor_of(p["id"], "controller")
        w = actor_of(c["parent"], "walker")
        fr = Vec3(w["st"]["x"], 0.0, w["st"]["z"])
        to = _to_three(p.get("location") or {})
        if p.get("direct"):
            r = {"pts": [[fr.x, fr.z], [to.x, to.z]], "length": math.hypot(to.x - fr.x, to.z - fr.z)}
        else:
            r = walk_route(fr, to)
        _need(r is not None, "no_route", "no walkable route between those points (are the tiles loaded?)")
        assert r is not None
        w["ped"].manual = True
        w["route"] = {"pts": r["pts"], "i": 0, "speed": c["maxSpeed"]}
        c["state"] = "walking"
        return {
            "state": c["state"],
            "length": round(r["length"], 2),
            "path": [_from_three(Vec3(x, ground_at(x, z, 0.0) or 0.0, z)) for x, z in r["pts"]],
        }

    def h_get_waypoint(p: dict[str, Any], _owner: int) -> dict[str, Any] | None:
        p3 = _to_three(p.get("location") or {})
        ne = nearest_edge(p3.x, p3.z, _num(p.get("max_distance"), 30.0))
        if ne is None:
            return None
        e = ne["e"]
        s = traffic.sample_edge(e, ne["d"])
        h = _yaw_to_h(float(p["heading"])) if p.get("heading") is not None else None
        if h is None:
            dir_s = e.oneway or 1
        else:
            dir_s = 1 if (math.sin(h) * s.dirx + math.cos(h) * s.dirz) >= 0.0 else -1
        if e.oneway != 0:
            dir_s = e.oneway
        tmp = SimpleNamespace(manual=True, e=None, d=0.0, dir=1, lane=0, laneF=0.0)
        snap_car_to_lane(tmp, p3.x, p3.z, _yaw_to_h(_h_to_yaw(math.atan2(s.dirx * dir_s, s.dirz * dir_s))), 1e9, add_to_edge=False)
        return waypoint_out(e, ne["d"], dir_s, min(tmp.lane, lanes_for(e) - 1))

    H: dict[str, Callable[[dict[str, Any], int], Any]] = {
        "server.info": h_server_info,
        "world.get_settings": h_get_settings,
        "world.apply_settings": h_apply_settings,
        "world.tick": lambda p, _o: tick(p),
        "world.wait_until_loaded": h_wait_until_loaded,
        "world.get_snapshot": h_get_snapshot,
        "world.get_blueprints": lambda _p, _o: blueprints(),
        "world.get_actors": h_get_actors,
        "world.get_actor": lambda p, _o: describe(actor_of(p["id"])),
        "world.spawn_actor": h_spawn_actor,
        "world.destroy_actor": lambda p, _o: {"destroyed": destroy(p["id"])},
        "world.set_weather": h_set_weather,
        "world.get_weather": lambda _p, _o: {"time_of_day": sky.mode, "rain": rain_set},
        "world.set_ambient_traffic": lambda p, _o: set_ambient(p.get("vehicles"), p.get("walkers")),
        "world.get_ambient_traffic": lambda _p, _o: {
            "vehicles": traffic.target if traffic is not None else 0,
            "walkers": peds.target if peds is not None else 0,
            "vehicles_now": len(traffic.cars) - traffic.apiCount if traffic is not None else 0,
            "walkers_now": len(peds.peds) - peds.apiCount if peds is not None else 0,
        },
        "world.get_traffic_light_state": lambda p, _o: light_state(_num(p.get("heading"), 0.0)),
        "actor.get_transform": lambda p, _o: actor_transform(actor_of(p["id"])),
        "actor.get_velocity": lambda p, _o: velocity_of(actor_of(p["id"])),
        "actor.get_bounding_box": lambda p, _o: bbox_of(actor_of(p["id"])),
        "actor.set_transform": h_set_transform,
        "actor.set_target_velocity": h_set_target_velocity,
        "vehicle.apply_control": h_apply_control,
        "vehicle.get_control": lambda p, _o: dict(actor_of(p["id"], "vehicle")["control"]),
        "spectator.follow": h_follow,
        "world.start_take": h_start_take,
        "world.stop_take": h_stop_take,
        "vehicle.get_obstacle_ahead": h_obstacle_ahead,
        "vehicle.set_autopilot": h_set_autopilot,
        "walker.apply_control": h_walker_apply_control,
        "walker_ai.start": lambda p, _o: (actor_of(p["id"], "controller").__setitem__("state", "idle"), {"state": "idle"})[1],
        "walker_ai.stop": lambda p, _o: _walker_ai_stop(actor_of, p["id"]),
        "walker_ai.set_max_speed": lambda p, _o: _walker_ai_speed(actor_of, p),
        "walker_ai.go_to_location": h_walker_ai_go,
        "walker_ai.get_state": lambda p, _o: {"state": actor_of(p["id"], "controller")["state"]},
        "sensor.listen": lambda p, o: _sensor_listen(actor_of, p["id"], o),
        "sensor.stop": lambda p, _o: _sensor_stop(actor_of, forget_sensor, p["id"]),
        "map.info": lambda _p, _o: {
            "name": "NYC",
            "geo_origin": {"lat": LAT0, "lon": LON0},
            "frame": "ENU metres: x east, y north, z up",
            "tiles_loaded": streamer.stats.get("near", 0),
        },
        "map.get_spawn_points": lambda p, _o: spawn_points(p.get("center") or _from_three(cam.center), _num(p.get("radius"), 150.0), _num(p.get("spacing"), 30.0)),
        "map.get_waypoint": h_get_waypoint,
        "map.waypoint_next": lambda p, _o: waypoint_next(p["id"], _num(p.get("distance"), 5.0)),
        "map.get_junctions": lambda p, _o: junctions(p.get("center") or _from_three(cam.center), _num(p.get("radius"), 120.0)),
        "map.plan_walk_route": lambda p, _o: _plan_walk_route(walk_route, ground_at, p),
        "map.get_surface": lambda p, _o: _get_surface(surf_info, ground_at, p),
        "map.get_semantic_classes": lambda _p, _o: (get_perc() or {}).get("classes", []),
        "geo.to_location": lambda p, _o: _geo_to_loc(p),
        "geo.to_geolocation": lambda p, _o: _geo_to_geoloc(p),
    }

    async def handle(method: str, params: dict[str, Any] | None, owner: int = 0) -> Any:
        fn = H.get(method)
        if fn is None:
            raise ApiError("unknown_method", f"unknown method {method}")
        res = fn(params or {}, owner)
        if inspect.isawaitable(res):
            return await res
        return res

    async def _on_req(req: dict[str, Any]) -> None:
        cid = req["cid"]
        rid = req.get("id")
        try:
            res = await handle(req["method"], req.get("params"), cid)
            host["respond"]({"cid": cid, "id": rid, "result": res})
        except Exception as e:
            code = getattr(e, "code", None)
            host["respond"]({"cid": cid, "id": rid, "error": {"code": code or "internal", "message": str(e)}})
            if not code:
                import traceback
                traceback.print_exc()

    def _on_disc(cid: int) -> None:
        for a in actors.values():
            if a["kind"] == "sensor" and a.get("owner") == cid:
                a["listening"] = False
                a["lastErrorT"] = None
                forget_sensor(a["id"])

    if host is not None:
        host["on_request"](_on_req)
        if "on_disconnect" in host:
            host["on_disconnect"](_on_disc)
        if "ready" in host:
            host["ready"]({"api_version": API_VERSION})

    def get_cameras() -> list[dict[str, Any]]:
        out = []
        for a in actors.values():
            if a["kind"] == "sensor" and a["listening"] and not _is_radar(a["type_id"]):
                W_px = a["attributes"]["image_size_x"]
                H_px = a["attributes"]["image_size_y"]
                out.append({"id": a["id"], **pose_for(sensor_world(a), a["attributes"]["fov"], W_px / H_px), "width": W_px, "height": H_px})
        return out

    def close() -> None:
        nonlocal async_task
        if async_task is not None:
            async_task.cancel()
            async_task = None

    update_camera()
    print(f"[api] Valdrada API {API_VERSION} ready ({'host connected' if host else 'no host'})")
    return SimpleNamespace(
        preStep=pre_step,
        postStep=post_step,
        pre_step=pre_step,
        post_step=post_step,
        call=lambda m, p=None: handle(m, p, 0),
        events=events,
        actors=actors,
        version=API_VERSION,
        clock=lambda: {"frame": frame, "simTime": sim_time},
        cameras=get_cameras,
        statics=get_statics,
        close=close,
    )


def _walker_ai_stop(actor_of: Callable[..., dict[str, Any]], wid: Any) -> dict[str, str]:
    c = actor_of(wid, "controller")
    w = actor_of(c["parent"], "walker")
    w["route"] = None
    w["control"] = {"direction": {"x": 0.0, "y": 0.0, "z": 0.0}, "speed": 0.0, "jump": False}
    c["state"] = "stopped"
    return {"state": c["state"]}


def _walker_ai_speed(actor_of: Callable[..., dict[str, Any]], p: dict[str, Any]) -> dict[str, float]:
    c = actor_of(p["id"], "controller")
    c["maxSpeed"] = _clamp(_num(p.get("speed"), 1.4), 0.1, 6.0)
    w = actor_of(c["parent"], "walker")
    if w.get("route") is not None:
        w["route"]["speed"] = c["maxSpeed"]
    return {"max_speed": c["maxSpeed"]}


def _sensor_listen(actor_of: Callable[..., dict[str, Any]], sid: Any, owner: int) -> dict[str, bool]:
    a = actor_of(sid, "sensor")
    a["listening"] = True
    a["owner"] = owner
    return {"listening": True}


def _sensor_stop(actor_of: Callable[..., dict[str, Any]], forget_sensor: Callable[[int], None], sid: Any) -> dict[str, bool]:
    a = actor_of(sid, "sensor")
    a["listening"] = False
    a["lastErrorT"] = None
    forget_sensor(a["id"])
    return {"listening": False}


def _plan_walk_route(walk_route: Callable[[Vec3, Vec3], dict[str, Any] | None], ground_at: Callable[..., float | None], p: dict[str, Any]) -> dict[str, Any]:
    r = walk_route(_to_three(p.get("start") or {}), _to_three(p.get("end") or {}))
    _need(r is not None, "no_route", "no walkable route between those points (are the tiles loaded?)")
    assert r is not None
    return {
        "length": round(r["length"], 2),
        "path": [_from_three(Vec3(x, ground_at(x, z, 0.0) or 0.0, z)) for x, z in r["pts"]],
    }


def _get_surface(surf_info: Callable[[float, float], dict[str, Any] | None], ground_at: Callable[..., float | None], p: dict[str, Any]) -> dict[str, Any]:
    p3 = _to_three(p.get("location") or {})
    si = surf_info(p3.x, p3.z)
    return {"height": ground_at(p3.x, p3.z, None), "kind": si.get("kind") if si else None, "road": bool(si.get("road")) if si else None}


def _geo_to_loc(p: dict[str, Any]) -> dict[str, float]:
    x, z = project(float(p["lon"]), float(p["lat"]))
    return _from_three(Vec3(x, _num(p.get("alt"), 0.0), z))


def _geo_to_geoloc(p: dict[str, Any]) -> dict[str, float]:
    lon, lat = unproject(float(p.get("x") or 0.0), -float(p.get("y") or 0.0))
    return {"lat": round(lat, 7), "lon": round(lon, 7), "alt": round(float(p.get("z") or 0.0), 3)}


initApi = init_api
