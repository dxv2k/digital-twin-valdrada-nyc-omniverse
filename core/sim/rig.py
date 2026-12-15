"""Headless walker & vehicle instance storage (mirrors `core/sim/rig.mjs`)."""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from sim.shared.math3d import Color, Mat4, Object3D

TAU = math.pi * 2.0


class _ArrayAttr:
    __slots__ = ("array", "needs_update")

    def __init__(self, array: np.ndarray) -> None:
        self.array = array
        self.needs_update = False


class InstanceStore(Object3D):
    """Flat float32 instance transform & color storage matching Three InstancedMesh contract."""

    def __init__(self, cap: int) -> None:
        super().__init__()
        self.cap = cap
        self.count = 0
        self.frustum_culled = False
        self.cast_shadow = True
        self.instance_matrix = _ArrayAttr(np.zeros(cap * 16, dtype=np.float32))
        self.instance_color = _ArrayAttr(np.ones(cap * 3, dtype=np.float32))
        self.bounding_box = None

    def set_matrix_at(self, i: int, m: Mat4) -> None:
        o = i * 16
        self.instance_matrix.array[o : o + 16] = m.elements

    def set_matrix_raw(self, i: int, m16) -> None:
        o = i * 16
        self.instance_matrix.array[o : o + 16] = m16

    def set_matrix_trs_y(self, i: int, x: float, y: float, z: float, yaw: float, scale: float = 1.0) -> None:
        """Fast inline write for Y-axis rotated TRS transform without allocating Mat4/Quat/Vec3."""
        c = math.cos(yaw) * scale
        s = math.sin(yaw) * scale
        o = i * 16
        arr = self.instance_matrix.array
        arr[o] = c
        arr[o + 1] = 0.0
        arr[o + 2] = -s
        arr[o + 3] = 0.0
        arr[o + 4] = 0.0
        arr[o + 5] = scale
        arr[o + 6] = 0.0
        arr[o + 7] = 0.0
        arr[o + 8] = s
        arr[o + 9] = 0.0
        arr[o + 10] = c
        arr[o + 11] = 0.0
        arr[o + 12] = x
        arr[o + 13] = y
        arr[o + 14] = z
        arr[o + 15] = 1.0

    def set_matrix_trs_y3(
        self, i: int, x: float, y: float, z: float, yaw: float, sx: float, sy: float, sz: float
    ) -> None:
        """Fast inline write for non-uniform scaled Y-axis rotated TRS transform."""
        cy = math.cos(yaw)
        sn = math.sin(yaw)
        o = i * 16
        arr = self.instance_matrix.array
        arr[o] = cy * sx
        arr[o + 1] = 0.0
        arr[o + 2] = -sn * sx
        arr[o + 3] = 0.0
        arr[o + 4] = 0.0
        arr[o + 5] = sy
        arr[o + 6] = 0.0
        arr[o + 7] = 0.0
        arr[o + 8] = sn * sz
        arr[o + 9] = 0.0
        arr[o + 10] = cy * sz
        arr[o + 11] = 0.0
        arr[o + 12] = x
        arr[o + 13] = y
        arr[o + 14] = z
        arr[o + 15] = 1.0

    def get_matrix_at(self, i: int, m: Mat4) -> Mat4:
        o = i * 16
        m.elements[:] = self.instance_matrix.array[o : o + 16].tolist()
        return m

    def set_color_at(self, i: int, c: Color) -> None:
        o = i * 3
        arr = self.instance_color.array
        arr[o] = c.r
        arr[o + 1] = c.g
        arr[o + 2] = c.b

    def set_color_rgb(self, i: int, r: float, g: float, b: float) -> None:
        o = i * 3
        arr = self.instance_color.array
        arr[o] = r
        arr[o + 1] = g
        arr[o + 2] = b

    def get_color_at(self, i: int, c: Color) -> Color:
        o = i * 3
        arr = self.instance_color.array
        return c.set_rgb(float(arr[o]), float(arr[o + 1]), float(arr[o + 2]))


class HeadlessRig:
    def __init__(self, cap: int = 700) -> None:
        self.cap = cap
        self.time_ref: dict[str, float] = {"value": 0.0}
        self.mesh = InstanceStore(cap)
        self.pool: list = []
        self.st: dict[str, np.ndarray] = {
            "off": np.zeros(cap, dtype=np.float32),
            "rate": np.zeros(cap, dtype=np.float32),
            "base": np.zeros(cap, dtype=np.float32),
            "amp": np.zeros(cap, dtype=np.float32),
            "skin": np.zeros(cap, dtype=np.float32),
            "mask": np.zeros(cap, dtype=np.float32),
            "bag": np.zeros(cap, dtype=np.float32),
            "umb": np.zeros(cap, dtype=np.float32),
            "speed": np.zeros(cap, dtype=np.float32),
            "ph0": np.zeros(cap, dtype=np.float32),
            "pace": np.ones(cap, dtype=np.float32),
        }

    def set_anim(self, idx: int, phase: float, rate: float, amp: float, skin: float) -> None:
        s = self.st
        s["off"][idx] = phase
        s["rate"][idx] = rate
        s["base"][idx] = rate
        s["amp"][idx] = amp
        s["skin"][idx] = skin
        s["speed"][idx] = rate / 4.4
        s["ph0"][idx] = phase
        s["pace"][idx] = 1.0

    def set_pace(self, idx: int, f: float) -> None:
        s = self.st
        s["pace"][idx] = f
        r0 = float(s["rate"][idx])
        base = float(s["base"][idx])
        r1 = base * f
        if abs(r1 - r0) < 0.04 * (base or 1.0):
            return
        s["off"][idx] = float(s["off"][idx]) + self.time_ref["value"] * (r0 - r1)
        s["rate"][idx] = r1

    def set_amp(self, idx: int, amp: float) -> None:
        self.st["amp"][idx] = amp

    def set_style(self, idx: int, mask: float, bag_tone: float, umb_tone: float) -> None:
        s = self.st
        s["mask"][idx] = mask
        s["bag"][idx] = bag_tone
        s["umb"][idx] = umb_tone

    def move_slot(self, frm: int, to: int) -> None:
        if frm == to:
            return
        for a in self.st.values():
            a[to] = a[frm]

    def update(self, *args: Any, **kwargs: Any) -> None:
        pass

    def gait(self, idx: int) -> dict[str, float]:
        s = self.st
        ph = self.time_ref["value"] * float(s["rate"][idx]) + float(s["off"][idx])
        c = ph / TAU
        return {
            "phase": c - math.floor(c),
            "amp": float(s["amp"][idx]),
            "hz": float(s["rate"][idx]) / TAU,
            "pace": float(s["pace"][idx]),
        }
