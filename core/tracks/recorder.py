# Records a take's actors frame by frame from the headless world: every vehicle and walker within `radius` of the take's
# lens path, with stable ids, the poses the page's models write into their instance storage, and the per-vehicle state
# the page's renderer derives from motion (sim/fleet24.py: wheel spin, steering, brake, blinkers, the articulated
# bus's bend, the lamp mask), mirrored here per actor so every renderer draws the same lamps.

from __future__ import annotations

import math
import re
import weakref
from typing import Any

from core.tracks.format import TRAIN_KINDS
from sim.shared.math3d import Color, Euler, Mat4, Quat, Vec3
from sim.sim.fleet24 import KIND24, hash_24, paint_for
from sim.sim.signals import signal_state

L = {"HEAD": 1, "TAIL": 2, "BRAKE": 4, "BLINKL": 8, "BLINKR": 16, "SIREN": 32}
_SIG_CODE = {"R": 0, "A": 1, "G": 2}
_SIREN_KINDS = frozenset(("police", "nypd", "ambulance", "firetruck"))
_TRAIN_KIND_IX = {k: i for i, k in enumerate(TRAIN_KINDS)}


def _r4(v: float) -> float:
    return math.floor(v * 1e4 + 0.5) / 1e4


def _r7(v: float) -> float:
    return math.floor(v * 1e7 + 0.5) / 1e7


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


class TrackRecorder:
    def __init__(
        self,
        W: Any,
        opts: dict[str, Any] | None = None,
        *,
        radius: float = 250.0,
        path_pts: list[list[float]] | list[tuple[float, float]] | None = None,
        night: float = 0.0,
        dt: float = 1.0 / 30.0,
    ) -> None:
        if opts is not None:
            radius = opts.get("radius", radius)
            path_pts = opts.get("pathPts", opts.get("path_pts", path_pts))
            night = opts.get("night", night)
            dt = opts.get("dt", dt)
        self.W = W
        self.radius = float(radius)
        self.pathPts = list(path_pts) if path_pts is not None else []
        self.night = float(night)
        self.dt = float(dt)

        self.ids: weakref.WeakKeyDictionary[Any, int] = weakref.WeakKeyDictionary()
        self._id_fallback: dict[int, int] = {}
        self.nextId = 1
        self.trainIds: dict[str, int] = {}

        kinds_obj = _attr(W, "kinds") or {}
        self.kinds = list(kinds_obj.keys())
        self.kindIx = {k: i for i, k in enumerate(self.kinds)}
        self.actors: dict[int, dict[str, Any]] = {}
        self.vstate: dict[int, dict[str, float]] = {}
        self.wprev: dict[int, tuple[float, float]] = {}
        self.frames: list[dict[str, Any]] = []
        self.camera: list[list[float]] = []
        self.simTime: list[float] = []
        self.lightFrames: list[dict[str, Any]] = []

        self._m = Mat4()
        self._p = Vec3()
        self._q = Quat()
        self._s = Vec3()
        self._e = Euler()
        self.signalList: list[dict[str, Any]] | None = None
        self.parked: list[dict[str, Any]] | None = None

    def id_of(self, o: Any) -> int:
        try:
            id_val = self.ids.get(o)
            if id_val is None:
                id_val = self.nextId
                self.nextId += 1
                self.ids[o] = id_val
            return id_val
        except TypeError:
            k = id(o)
            id_val = self._id_fallback.get(k)
            if id_val is None:
                id_val = self.nextId
                self.nextId += 1
                self._id_fallback[k] = id_val
            return id_val

    idOf = id_of

    def near(self, x: float, z: float) -> bool:
        r2 = self.radius * self.radius
        for pt in self.pathPts:
            a = pt[0]
            b = pt[1]
            dx = a - x
            dz = b - z
            if dx * dx + dz * dz <= r2:
                return True
        return False

    def _paint(self, kind: str, color: int | Color, seed: float) -> dict[str, Any]:
        col = [0.0, 0.0, 0.0]
        paint = [0.0, 0.0, 0.0, 0.0]
        c = color if isinstance(color, Color) else Color(int(color))
        palette = KIND24.get(kind, {}).get("palette", "car")
        paint_for(palette, c.r, c.g, c.b, seed, col, paint)
        return {
            "col": [_r4(col[0]), _r4(col[1]), _r4(col[2])],
            "metal": _r4(paint[0]),
            "grime": _r4(paint[1]),
            "rough": _r4(paint[2]),
        }

    def snapshot_static(self) -> dict[str, int]:
        T = _attr(self.W, "traffic")
        self.signalList = []
        sigs = _attr(T, "signals") or {}
        for k in sigs.keys():
            parts = k.split("_")
            x = float(parts[0])
            z = float(parts[1])
            if self.near(x, z):
                self.signalList.append({"key": k, "x": x, "z": z})

        self.parked = []
        parked_recs = _attr(T, "parkedRecs")
        if parked_recs:
            items = parked_recs.items() if isinstance(parked_recs, dict) else parked_recs
            for entry in items:
                tile, recs = entry[0], entry[1]
                for r in recs:
                    rx = _attr(r, "x")
                    rz = _attr(r, "z")
                    if not self.near(rx, rz):
                        continue
                    self._m.from_array(_attr(r, "m")).decompose(self._p, self._q, self._s)
                    seed = hash_24(round(self._p.x * 10.0), round(self._p.z * 10.0))
                    rkind = _attr(r, "kind")
                    rcolor = _attr(r, "color")
                    rec = {
                        "id": self.nextId,
                        "kind": rkind,
                        "tile": tile,
                        "x": _r4(self._p.x),
                        "y": _r4(self._p.y),
                        "z": _r4(self._p.z),
                        "q": [_r4(self._q.x), _r4(self._q.y), _r4(self._q.z), _r4(self._q.w)],
                        "seed": _r4(seed),
                    }
                    self.nextId += 1
                    rec.update(self._paint(rkind, rcolor, seed))
                    self.parked.append(rec)
        return {"signals": len(self.signalList), "parked": len(self.parked)}

    snapshotStatic = snapshot_static

    def capture(self, dt: float) -> dict[str, int]:
        W = self.W
        T = _attr(W, "traffic")
        cam = _attr(W, "camera")
        if self.signalList is None:
            self.snapshot_static()

        if hasattr(cam, "update_matrix_world"):
            cam.update_matrix_world()
        else:
            cam.updateMatrixWorld()
        mw = _attr(cam, "matrix_world") or _attr(cam, "matrixWorld")
        mw.decompose(self._p, self._q, self._s)
        self.camera.append([
            _r4(self._p.x), _r4(self._p.y), _r4(self._p.z),
            _r7(self._q.x), _r7(self._q.y), _r7(self._q.z), _r7(self._q.w),
            _r4(float(_attr(cam, "fov", 50.0))),
        ])
        t_time = float(_attr(T, "time", 0.0))
        self.simTime.append(round(t_time, 6))

        veh: list[dict[str, Any]] = []
        walk: list[dict[str, Any]] = []
        frame_ix = len(self.frames)
        kinds_map = _attr(W, "kinds") or {}

        # ---- vehicles (moving pools)
        pools = _attr(T, "pools") or {}
        cars = _attr(T, "cars") or ()
        for car in cars:
            ckind = _attr(car, "kind")
            P = pools.get(ckind)
            if P is None:
                continue
            mb = _attr(P, "mb")
            im = _attr(mb, "instance_matrix") or _attr(mb, "instanceMatrix")
            A = _attr(im, "array")
            o = int(_attr(car, "idx")) * 16
            x = float(A[o + 12])
            y = float(A[o + 13])
            z = float(A[o + 14])
            if not self.near(x, z):
                continue
            cid = self.id_of(car)
            self._m.from_array(A, o).decompose(self._p, self._q, self._s)
            K = kinds_map.get(ckind)
            a = self.actors.get(cid)
            if a is None:
                seed = hash_24(cid, len(ckind) * 131 + 7)
                ccolor = _attr(car, "color", 0)
                a = {
                    "id": cid,
                    "type": "vehicle",
                    "kind": ckind,
                    "seed": _r4(seed),
                    "color": ccolor,
                    **self._paint(ckind, ccolor, seed),
                    "f0": frame_ix,
                    "f1": frame_ix,
                }
                self.actors[cid] = a
            a["f1"] = frame_ix
            s = self._veh_state(cid, K, A, o, x, z, dt, a["seed"])
            lamps = 0
            if self.night > 0.35:
                lamps |= L["HEAD"] | L["TAIL"]
            if s["brake"] > 0.0:
                lamps |= L["BRAKE"]
            if s["blinkL"] > 0.0:
                lamps |= L["BLINKL"]
            if s["blinkR"] > 0.0:
                lamps |= L["BLINKR"]
            if ckind in _SIREN_KINDS and a["seed"] < 0.18:
                lamps |= L["SIREN"]
            park_t = float(_attr(car, "_parkT", 0.0) or 0.0)
            flags = (1 if park_t > 0.0 else 0) | (2 if (ckind == "bus" or ckind.startswith("mta")) else 0)
            cv = _attr(car, "v", 0.0) or 0.0
            veh.append({
                "id": cid,
                "x": x,
                "y": y,
                "z": z,
                "q": [self._q.x, self._q.y, self._q.z, self._q.w],
                "v": max(0.0, float(cv)),
                "spin": s["spin"],
                "steer": s["steer"],
                "bend": s["bend"],
                "lamps": lamps,
                "flags": flags,
                "kind": self.kindIx.get(ckind, 65535),
            })

        # ---- walkers
        peds_mod = _attr(W, "peds")
        rig = _attr(W, "rig")
        if peds_mod is not None and rig is not None:
            mesh = _attr(rig, "mesh")
            im = _attr(mesh, "instance_matrix") or _attr(mesh, "instanceMatrix")
            M = _attr(im, "array")
            RS = _attr(rig, "st")
            ped_list = _attr(peds_mod, "peds") or ()
            for p in ped_list:
                pidx = int(_attr(p, "idx"))
                o = pidx * 16
                x = float(M[o + 12])
                z = float(M[o + 14])
                if not self.near(x, z):
                    continue
                pid = self.id_of(p)
                self._m.from_array(M, o).decompose(self._p, self._q, self._s)
                self._e.set_from_quaternion(self._q, "YXZ")
                a = self.actors.get(pid)
                if a is None:
                    pcolor = _attr(p, "color")
                    if pcolor is None:
                        color_hex = 0
                        col_rgb = None
                    elif isinstance(pcolor, (int, float)):
                        color_hex = int(pcolor)
                        col_rgb = None
                    else:
                        color_hex = int(pcolor.get_hex()) if hasattr(pcolor, "get_hex") else int(_attr(pcolor, "getHex", lambda: 0)())
                        is_col = isinstance(pcolor, Color) or bool(_attr(pcolor, "isColor", False))
                        col_rgb = [_r4(pcolor.r), _r4(pcolor.g), _r4(pcolor.b)] if is_col else None
                    pskin = _attr(p, "skin")
                    pmask = _attr(p, "mask", 0) or 0
                    a = {
                        "id": pid,
                        "type": "walker",
                        "variant": 0 if pskin is None else pskin,
                        "outfit": int(pmask),
                        "bagTone": _r4(float(_attr(p, "bagTone", 0.0) or 0.0)),
                        "umbTone": _r4(float(_attr(p, "umbTone", 0.0) or 0.0)),
                        "color": color_hex,
                        "col": col_rgb,
                        "speed": _r4(float(RS["base"][pidx]) / 4.4),
                        "phase0": _r4(float(RS["ph0"][pidx])),
                        "f0": frame_ix,
                        "f1": frame_ix,
                    }
                    self.actors[pid] = a
                a["f1"] = frame_ix
                pr = self.wprev.get(pid)
                v = math.hypot(x - pr[0], z - pr[1]) / dt if (pr is not None and dt > 0.0) else 0.0
                self.wprev[pid] = (x, z)
                g = rig.gait(pidx)
                pseat = _attr(p, "seat")
                ppose = _attr(p, "pose", 0) or 0
                walk.append({
                    "id": pid,
                    "x": x,
                    "y": self._p.y,
                    "z": z,
                    "yaw": self._e.y,
                    "v": v,
                    "phase": g["phase"],
                    "hz": g["hz"],
                    "sxz": self._s.x,
                    "sy": self._s.y,
                    "amp": g["amp"],
                    "pose": int(ppose) if pseat else 0,
                    "pace": g["pace"],
                })

        # ---- signal heads
        ns = _SIG_CODE[signal_state(t_time, False)]
        ew = _SIG_CODE[signal_state(t_time, True)]
        sig = bytearray([ns | (ew << 2)]) * len(self.signalList)

        # ---- train cars
        train: list[dict[str, Any]] = []
        trains_obj = _attr(W, "trains")
        if trains_obj is not None:
            r2 = (self.radius + 300.0) ** 2
            env = _attr(W, "ENV") or {}
            env_time = _attr(env, "time") or {}
            t_val = float(_attr(env_time, "value", 0.0))
            cars_at_fn = _attr(trains_obj, "carsAt") or _attr(trains_obj, "cars_at")
            if cars_at_fn is not None:
                for c in cars_at_fn(t_val):
                    cx = float(_attr(c, "x"))
                    cz = float(_attr(c, "z"))
                    if not any((pt[0] - cx) ** 2 + (pt[1] - cz) ** 2 <= r2 for pt in self.pathPts):
                        continue
                    csv = _attr(c, "sv")
                    ck = _attr(c, "k")
                    ci = _attr(c, "i")
                    ckind = _attr(c, "kind")
                    cnum = _attr(c, "num", 0) or 0
                    cdest = _attr(c, "dest", 0) or 0
                    key = f"{csv}:{ck}:{ci}"
                    tid = self.trainIds.get(key)
                    if tid is None:
                        tid = self.nextId
                        self.nextId += 1
                        self.trainIds[key] = tid
                    a = self.actors.get(tid)
                    if a is None:
                        a = {
                            "id": tid,
                            "type": "train",
                            "key": key,
                            "service": csv,
                            "run": ck,
                            "car": ci,
                            "kind": ckind,
                            "num": cnum,
                            "dest": cdest,
                            "f0": frame_ix,
                            "f1": frame_ix,
                        }
                        self.actors[tid] = a
                    a["f1"] = frame_ix
                    lamps_arr = _attr(c, "lamps") or (0, 0, 0, 0)
                    trucks = _attr(c, "trucks") or (0.0, 0.0)
                    cdoor_side = _attr(c, "doorSide", _attr(c, "door_side", 1))
                    roll_val = float(_attr(c, "roll", 0.0) or 0.0)
                    # JS: roll % (Math.PI * 2) keeps sign of roll
                    roll_mod = math.fmod(roll_val, math.pi * 2.0)
                    train.append({
                        "id": tid,
                        "x": cx,
                        "y": float(_attr(c, "y", 0.0)),
                        "z": cz,
                        "yaw": float(_attr(c, "yaw", 0.0)),
                        "ta": trucks[0],
                        "tb": trucks[1],
                        "roll": roll_mod,
                        "doors": float(_attr(c, "doors", 0.0) or 0.0),
                        "v": float(_attr(c, "v", 0.0) or 0.0),
                        "lamps": (
                            (1 if lamps_arr[0] else 0)
                            | (2 if lamps_arr[1] else 0)
                            | (4 if lamps_arr[2] else 0)
                            | (8 if lamps_arr[3] else 0)
                        ),
                        "kind": _TRAIN_KIND_IX.get(ckind, 0),
                        "flags": (
                            (1 if _attr(c, "rev") else 0)
                            | (2 if _attr(c, "last") else 0)
                            | (4 if _attr(c, "enc") else 0)
                            | (8 if _attr(c, "clipNear", _attr(c, "clip_near")) else 0)
                        ),
                        "side": -1 if cdoor_side < 0 else 1,
                        "num": int(cnum),
                        "dest": int(cdest),
                    })

        self.frames.append({"veh": veh, "walk": walk, "sig": sig, "train": train})

        # ---- HL24 headlamp SpotLights
        spots: list[dict[str, Any]] = []
        scene = _attr(W, "scene")
        if scene is not None and hasattr(scene, "traverse"):
            p_tmp = Vec3()
            t_tmp = Vec3()

            def _visit(Lt: Any) -> None:
                if (
                    not _attr(Lt, "isSpotLight", False)
                    or _attr(Lt, "name") == "cl26Sentinel"
                    or not _attr(Lt, "visible", False)
                    or not (float(_attr(Lt, "intensity", 0.0) or 0.0) > 0.0)
                ):
                    return
                if hasattr(Lt, "update_matrix_world"):
                    Lt.update_matrix_world()
                else:
                    Lt.updateMatrixWorld()
                tgt = _attr(Lt, "target")
                if tgt is not None:
                    if hasattr(tgt, "update_matrix_world"):
                        tgt.update_matrix_world()
                    else:
                        tgt.updateMatrixWorld()
                p = Lt.get_world_position(p_tmp) if hasattr(Lt, "get_world_position") else Lt.getWorldPosition(p_tmp)
                t = tgt.get_world_position(t_tmp) if hasattr(tgt, "get_world_position") else tgt.getWorldPosition(t_tmp)
                col = _attr(Lt, "color")
                spots.append({
                    "p": [p.x, p.y, p.z],
                    "t": [t.x, t.y, t.z],
                    "i": float(Lt.intensity),
                    "c": [col.r, col.g, col.b],
                    "a": float(_attr(Lt, "angle", 0.0)),
                    "pe": float(_attr(Lt, "penumbra", 0.0)),
                    "d": float(_attr(Lt, "distance", 0.0)),
                })

            scene.traverse(_visit)
        self.lightFrames.append({"spots": spots})
        return {"veh": len(veh), "walk": len(walk), "train": len(train)}

    def _veh_state(
        self,
        id_val: int,
        K: Any,
        A: Any,
        o: int,
        x: float,
        z: float,
        dt: float,
        seed: float,
    ) -> dict[str, float]:
        S = self.vstate.get(id_val)
        if S is None:
            S = {
                "x": 0.0, "z": 0.0, "yaw": 0.0, "spin": 0.0, "v": 0.0,
                "steer": 0.0, "brake": 0.0, "blinkL": 0.0, "blinkR": 0.0,
                "rx": 0.0, "rz": 0.0, "ok": 0.0, "bend": 0.0,
            }
            self.vstate[id_val] = S

        meta = _attr(K, "meta") or {}
        hubs = _attr(meta, "hubs") or ()
        hub_r = float(_attr(hubs[0], "r", 0.34)) if len(hubs) > 0 else 0.34
        if not hub_r:
            hub_r = 0.34
        wb = float(_attr(meta, "wheelbase") or 2.8)
        R = _attr(K, "rear")
        a8 = float(A[o + 8])
        a10 = float(A[o + 10])
        yaw = math.atan2(a8, a10)
        still = not (dt > 0.0)

        if still and S["ok"]:
            pass
        elif S["ok"]:
            d = math.hypot(x - S["x"], z - S["z"])
            if d > 4.0:
                S["ok"] = 0.0
            else:
                S["spin"] = (S["spin"] + d / hub_r) % (math.pi * 2.0)
                v_now = d / dt
                acc = (v_now - S["v"]) / dt
                S["v"] += (v_now - S["v"]) * min(1.0, dt * 6.0)
                dy = yaw - S["yaw"]
                if dy > math.pi:
                    dy -= math.pi * 2.0
                elif dy < -math.pi:
                    dy += math.pi * 2.0
                if S["v"] > 0.5:
                    target = max(-0.6, min(0.6, math.atan(wb * (dy / dt) / S["v"])))
                else:
                    target = S["steer"]
                S["steer"] += (target - S["steer"]) * min(1.0, dt * 5.0)
                S["brake"] = 0.5 if (acc < -1.4 or S["v"] < 0.4) else max(0.0, S["brake"] - dt)
                S["blinkL"] = 1.2 if S["steer"] > 0.12 else max(0.0, S["blinkL"] - dt)
                S["blinkR"] = 1.2 if S["steer"] < -0.12 else max(0.0, S["blinkR"] - dt)

        fresh = False
        if not S["ok"]:
            S["ok"] = 1.0
            S["v"] = 0.0
            S["steer"] = 0.0
            S["brake"] = 0.0
            S["blinkL"] = 0.0
            S["blinkR"] = 0.0
            S["spin"] = seed * 6.28
            fresh = True

        S["x"] = x
        S["z"] = z
        S["yaw"] = yaw
        art = 0.0
        if R is not None:
            pivot = _attr(R, "pivot")
            tow = float(_attr(R, "tow"))
            fl = math.hypot(a8, a10) or 1.0
            fx = a8 / fl
            fz = a10 / fl
            hx = x + fx * float(pivot[2])
            hz = z + fz * float(pivot[2])
            if fresh:
                S["rx"] = hx - fx * tow
                S["rz"] = hz - fz * tow
            elif not still:
                ddx = hx - S["rx"]
                ddz = hz - S["rz"]
                dd = math.hypot(ddx, ddz)
                if dd > 1e-6:
                    S["rx"] = hx - (ddx / dd) * tow
                    S["rz"] = hz - (ddz / dd) * tow
            da = math.atan2(hx - S["rx"], hz - S["rz"]) - yaw
            da -= round(da / (math.pi * 2.0)) * math.pi * 2.0
            art = max(-0.75, min(0.75, da))
            if abs(da) > 0.75:
                S["rx"] = hx - math.sin(yaw + art) * tow
                S["rz"] = hz - math.cos(yaw + art) * tow
        S["bend"] = art
        return S

    def header(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        W = self.W
        kinds_map = _attr(W, "kinds") or {}
        trains_obj = _attr(W, "trains")
        train_cue = None
        if trains_obj is not None:
            status = _attr(trains_obj, "status")
            cue = _attr(status, "cue") if status is not None else None
            if cue is not None:
                train_cue = {k: v for k, v in cue.items() if k != "ms"} if isinstance(cue, dict) else None

        veh_kinds = []
        for k in self.kinds:
            kd = kinds_map[k]
            meta = _attr(kd, "meta") or {}
            hubs = _attr(meta, "hubs") or ()
            rear = _attr(kd, "rear")
            veh_kinds.append({
                "kind": k,
                "size": _attr(kd, "size"),
                "wheelbase": _attr(meta, "wheelbase"),
                "hubs": [{"id": _attr(h, "id"), "p": _attr(h, "p"), "r": _attr(h, "r")} for h in hubs],
                "articulated": {"pivot": _attr(rear, "pivot"), "tow": _attr(rear, "tow")} if rear else None,
                "palette": KIND24.get(k, {}).get("palette", "car"),
            })

        out: dict[str, Any] = {
            "format": "actor-tracks",
            "version": 1,
        }
        if extra:
            out.update(extra)
        out.update({
            "coords": {
                "frame": "world", "x": "east", "y": "up", "z": "south",
                "units": "m", "yawZero": "+z", "unreal": "UE = (x, z, y) * 100 cm",
            },
            "frames": len(self.frames),
            "simTime": self.simTime,
            "camera": {"fields": ["x", "y", "z", "qx", "qy", "qz", "qw", "fovV"], "rows": self.camera},
            "vehicleKinds": veh_kinds,
            "signals": {
                "cycle": 40,
                "axes": "ns: bits 0-1 (servesEW false, the car travels mostly along z), ew: bits 2-3; R 0, A 1, G 2",
                "list": self.signalList,
            },
            "trainKinds": TRAIN_KINDS,
            "trainCue": train_cue,
            "parked": self.parked,
            "actors": list(self.actors.values()),
        })
        return out
