"""Headless camera path & recorded take camera player (mirrors `core/sim/pathcam.mjs`)."""
from __future__ import annotations

import math
from typing import Any, Callable

from sim.shared.geo import project
from sim.shared.math3d import CatmullRomCurve3, Quat, Vec3


def hold_of(P: dict) -> dict:
    k0 = P["keys"][0]
    p0 = k0["p"]
    res: dict[str, Any] = {
        "duration": 1e6,
        "ease": 0.0,
        "abs": P.get("abs"),
        "tension": P.get("tension"),
        "fov": P.get("fov"),
        "keys": [k0, {"p": [p0[0] + 1e-6, p0[1] + 1e-6, p0[2]], "look": k0.get("look")}],
    }
    if P.get("takeData"):
        res["takeData"] = P["takeData"]
        res["takeHold"] = True
    return res


def hold_at(P: dict, K: dict) -> dict:
    p0 = K["p"]
    return {
        "duration": 1e6,
        "ease": 0.0,
        "abs": P.get("abs"),
        "tension": P.get("tension"),
        "fov": P.get("fov"),
        "keys": [K, {"p": [p0[0] + 1e-6, p0[1] + 1e-6, p0[2]], "look": K.get("look")}],
    }


def mid_key(a: dict, b: dict) -> dict:
    la = a.get("look") or a["p"]
    lb = b.get("look") or b["p"]
    return {
        "p": [(a["p"][i] + b["p"][i]) * 0.5 for i in range(3)],
        "look": [(la[i] + lb[i]) * 0.5 for i in range(3)],
    }


class PathCam:
    def __init__(self, camera: Any, streamer: Any) -> None:
        self.camera = camera
        self.streamer = streamer
        self.pos = Vec3()
        self.yaw = 0.0
        self.pitch = 0.0
        self.t = 0.0
        self.path: dict | None = None
        self.take: dict | None = None
        self.take_hold = False
        self.curve: CatmullRomCurve3 | None = None
        self.look_curve: CatmullRomCurve3 | None = None
        self.ground: float | None = None
        self.look_ground: float | None = None
        self.on_take: Callable[[float, float, bool], None] | None = None
        self._qa = Quat()
        self._qb = Quat()

    @staticmethod
    def ease_ends(x: float, f: float) -> float:
        if f <= 0.001:
            return x
        norm = 1.0 - f
        if x < f:
            a = (x * x) / (2.0 * f)
        elif x > 1.0 - f:
            y = 1.0 - x
            a = norm - (y * y) / (2.0 * f)
        else:
            a = x - f * 0.5
        return a / norm

    def set_path(self, path: dict) -> None:
        self.path = path
        self.t = 0.0
        self.ground = None
        self.look_ground = None
        self.take = path.get("takeData")
        self.take_hold = bool(path.get("takeHold"))
        cam = self.camera
        fov = path.get("fov")
        if fov and abs(cam.fov - fov) > 1e-4:
            cam.fov = float(fov)
            cam.update_projection_matrix()
        pts = []
        lks = []
        for k in path["keys"]:
            p = k["p"]
            x, z = project(p[0], p[1])
            pts.append(Vec3(x, p[2], z))
            s = k.get("look") or p
            lx, lz = project(s[0], s[1])
            lks.append(Vec3(lx, s[2] if k.get("look") else p[2], lz))
        ten = float(path["tension"]) if path.get("tension") is not None else 0.5
        self.curve = CatmullRomCurve3(pts, False, "catmullrom", ten)
        self.look_curve = CatmullRomCurve3(lks, False, "catmullrom", ten)

    def ground_at(self, x: float, z: float, prev: float | None, dt: float) -> float | None:
        g = self.streamer.terrain_at(x, z)
        if g is None or not math.isfinite(g):
            return prev
        if prev is None:
            return g
        return prev + (g - prev) * (1.0 - math.pow(0.75, max(0.0, dt) * 30.0))

    def start_xz(self) -> tuple[float, float]:
        assert self.curve is not None
        p = self.curve.get_point_at(0.0)
        return (p.x, p.z)

    def take_step(self, dt: float) -> dict[str, float]:
        T = self.take
        assert T is not None
        cam = self.camera
        if not self.take_hold:
            self.t += dt
        frames = T["frames"]
        f = min(frames - 1.0, max(0.0, self.t * T["fps"]))
        i = math.floor(f)
        j = min(frames - 1, i + 1)
        u = f - i
        A = T["cam"][i]
        B = T["cam"][j]
        self.pos.set(A[0] + (B[0] - A[0]) * u, A[1] + (B[1] - A[1]) * u, A[2] + (B[2] - A[2]) * u)
        self._qa.set(A[3], A[4], A[5], A[6])
        self._qb.set(B[3], B[4], B[5], B[6])
        self._qa.slerp(self._qb, u)
        cam.position.copy(self.pos)
        cam.quaternion.copy(self._qa)
        fov = A[7] + (B[7] - A[7]) * u
        if abs(cam.fov - fov) > 1e-3:
            cam.fov = fov
            cam.update_projection_matrix()
        cam.update_matrix_world()
        if self.on_take is not None:
            self.on_take(f, dt, self.take_hold)
        return {"x": self.pos.x, "y": self.pos.y, "z": self.pos.z}

    def update(self, dt: float) -> dict[str, float]:
        if self.take is not None:
            return self.take_step(dt)
        P = self.path
        assert P is not None and self.curve is not None and self.look_curve is not None
        self.t += dt
        dur = P.get("duration") or 12.0
        ease = float(P["ease"]) if P.get("ease") is not None else 0.14
        u = PathCam.ease_ends(min(1.0, max(0.0, self.t / dur)), ease)
        p = self.curve.get_point_at(u)
        l = self.look_curve.get_point_at(min(1.0, u + float(P.get("lookAhead") or 0.0)))
        is_abs = bool(P.get("abs"))
        if not is_abs:
            self.ground = self.ground_at(p.x, p.z, self.ground, dt)
            self.look_ground = self.ground_at(l.x, l.z, self.look_ground, dt)
        g_y = 0.0 if is_abs else (self.ground if self.ground is not None else 0.0)
        lg_y = 0.0 if is_abs else (self.look_ground if self.look_ground is not None else (self.ground if self.ground is not None else 0.0))
        self.pos.set(p.x, p.y + g_y, p.z)
        ly = l.y + lg_y
        dx = l.x - self.pos.x
        dy = ly - self.pos.y
        dz = l.z - self.pos.z
        self.yaw = math.atan2(-dx, -dz)
        self.pitch = math.atan2(dy, math.hypot(dx, dz) or 1e-6)
        cam = self.camera
        cam.position.copy(self.pos)
        cam.rotation.set(0.0, 0.0, 0.0)
        cam.rotate_y(self.yaw)
        cam.rotate_x(self.pitch)
        cam.update_matrix_world()
        return {"x": self.pos.x, "y": self.pos.y, "z": self.pos.z}
