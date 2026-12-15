"""Spawn and view frustum guards (mirrors `sim/sim/spawnGuard.js`)."""
from __future__ import annotations

import math

from core.env.runtime import flag_on
from sim.shared.math3d import Frustum, Mat4, Sphere, Vec3

_F = Frustum()
_M = Mat4()
_SP = Sphere(Vec3(), 1.0)
_POS = Vec3()
_VIEW_PAD = 1.15
_HOLD_RAD = 20.0


class _SpawnGuard:
    def __init__(self) -> None:
        self.on = flag_on("spguard", True)
        self.ready = False
        self.pos = _POS
        self.hold = False
        self._lx: float | None = None
        self._ly: float | None = None
        self._lz: float | None = None
        self._lf: float = 0.0

    def update(self, camera) -> None:
        if not self.on or camera is None:
            self.ready = False
            self.hold = False
            return
        camera.update_matrix_world()
        _M.multiply_matrices(camera.projection_matrix, camera.matrix_world_inverse)
        _F.set_from_projection_matrix(_M)
        self.pos.set(camera.position.x, camera.position.y, camera.position.z)
        self.ready = True
        if self._lx is not None and (
            math.hypot(self.pos.x - self._lx, self.pos.y - self._ly, self.pos.z - self._lz) > 6.0
            or abs(camera.fov - self._lf) > 0.5
        ):
            self.hold = True
        self._lx, self._ly, self._lz, self._lf = self.pos.x, self.pos.y, self.pos.z, camera.fov

    def in_view(self, x: float, y: float, z: float, r: float = 1.0) -> bool:
        if not self.on or not self.ready:
            return False
        dx = x - self.pos.x
        dy = y - self.pos.y
        dz = z - self.pos.z
        d2 = dx * dx + dy * dy + dz * dz
        if self.hold and d2 < _HOLD_RAD * _HOLD_RAD:
            return True
        if d2 < (r + 1.0) ** 2:
            return True
        _SP.center.set(x, y, z)
        _SP.radius = r * _VIEW_PAD
        return _F.intersects_sphere(_SP)


spawn_guard = _SpawnGuard()


class _ViewGuard:
    def __init__(self) -> None:
        self.ok = False

    def update(self, camera) -> None:
        if camera is None:
            self.ok = False
            return
        camera.update_matrix_world()
        _M.multiply_matrices(camera.projection_matrix, camera.matrix_world_inverse)
        _F.set_from_projection_matrix(_M)
        self.ok = True

    def seen(self, x: float, y: float, z: float, r: float = 3.0) -> bool:
        if not self.ok:
            return False
        _SP.center.set(x, y, z)
        _SP.radius = r
        return _F.intersects_sphere(_SP)


view_guard = _ViewGuard()
