"""Lightweight 3D math primitives for headless simulation and camera/frustum checks.

Column-major 4x4 matrices, [x, y, z, w] quaternions, Y-up right-handed OpenGL clip space
matching the wire protocol and GLB/Three.js coordinate conventions.
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def _srgb_chan_to_linear(c: float) -> float:
    return c / 12.92 if c < 0.04045 else (((c + 0.055) / 1.055) ** 2.4)


class Color:
    """Linear RGB color decoded from 24-bit sRGB integer or RGB floats."""

    __slots__ = ("r", "g", "b")

    def __init__(self, r_or_hex: int | float = 1.0, g: float | None = None, b: float | None = None) -> None:
        self.r = 1.0
        self.g = 1.0
        self.b = 1.0
        if g is None and b is None:
            self.set_hex(int(r_or_hex))
        else:
            self.set_rgb(float(r_or_hex), float(g if g is not None else 0.0), float(b if b is not None else 0.0))

    def set_hex(self, h: int) -> Color:
        h = int(h)
        self.r = _srgb_chan_to_linear(((h >> 16) & 0xFF) / 255.0)
        self.g = _srgb_chan_to_linear(((h >> 8) & 0xFF) / 255.0)
        self.b = _srgb_chan_to_linear((h & 0xFF) / 255.0)
        return self

    def set_rgb(self, r: float, g: float, b: float) -> Color:
        self.r = float(r)
        self.g = float(g)
        self.b = float(b)
        return self

    def copy(self, c: Color) -> Color:
        self.r, self.g, self.b = c.r, c.g, c.b
        return self

    def clone(self) -> Color:
        return Color(self.r, self.g, self.b)

    def set(self, v: Color | int | float, g: float | None = None, b: float | None = None) -> Color:
        if g is not None and b is not None:
            return self.set_rgb(float(v), float(g), float(b))  # type: ignore[arg-type]
        if isinstance(v, Color):
            return self.copy(v)
        return self.set_hex(int(v))  # type: ignore[arg-type]

    def get_hex(self) -> int:
        def to_srgb(v: float) -> int:
            v = clamp(v, 0.0, 1.0)
            s = v * 12.92 if v < 0.0031308 else 1.055 * (v ** (1.0 / 2.4)) - 0.055
            return int(clamp(round(s * 255.0), 0, 255))

        return (to_srgb(self.r) << 16) | (to_srgb(self.g) << 8) | to_srgb(self.b)


class Vec3:
    __slots__ = ("x", "y", "z")

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0) -> None:
        self.x = float(x)
        self.y = float(y)
        self.z = float(z)

    def set(self, x: float, y: float, z: float) -> Vec3:
        self.x, self.y, self.z = float(x), float(y), float(z)
        return self

    def copy(self, v: Vec3) -> Vec3:
        self.x, self.y, self.z = v.x, v.y, v.z
        return self

    def clone(self) -> Vec3:
        return Vec3(self.x, self.y, self.z)

    def from_array(self, a: Sequence[float], offset: int = 0) -> Vec3:
        self.x = float(a[offset])
        self.y = float(a[offset + 1])
        self.z = float(a[offset + 2])
        return self

    def to_array(self) -> list[float]:
        return [self.x, self.y, self.z]

    def add(self, v: Vec3) -> Vec3:
        self.x += v.x
        self.y += v.y
        self.z += v.z
        return self

    def sub(self, v: Vec3) -> Vec3:
        self.x -= v.x
        self.y -= v.y
        self.z -= v.z
        return self

    def multiply_scalar(self, s: float) -> Vec3:
        self.x *= s
        self.y *= s
        self.z *= s
        return self

    def dot(self, v: Vec3) -> float:
        return self.x * v.x + self.y * v.y + self.z * v.z

    def length_sq(self) -> float:
        return self.x * self.x + self.y * self.y + self.z * self.z

    def length(self) -> float:
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def distance_to(self, v: Vec3) -> float:
        return math.hypot(self.x - v.x, self.y - v.y, self.z - v.z)

    def normalize(self) -> Vec3:
        l = self.length()
        if l > 0.0:
            self.multiply_scalar(1.0 / l)
        return self

    def divide_scalar(self, s: float) -> Vec3:
        if s != 0.0:
            return self.multiply_scalar(1.0 / s)
        self.x = self.y = self.z = 0.0
        return self

    def sub_vectors(self, a: Vec3, b: Vec3) -> Vec3:
        self.x = a.x - b.x
        self.y = a.y - b.y
        self.z = a.z - b.z
        return self

    def add_vectors(self, a: Vec3, b: Vec3) -> Vec3:
        self.x = a.x + b.x
        self.y = a.y + b.y
        self.z = a.z + b.z
        return self

    def add_scaled_vector(self, v: Vec3, s: float) -> Vec3:
        self.x += v.x * s
        self.y += v.y * s
        self.z += v.z * s
        return self

    def apply_quaternion(self, q: Quat) -> Vec3:
        vx, vy, vz = self.x, self.y, self.z
        qx, qy, qz, qw = q.x, q.y, q.z, q.w
        tx = 2.0 * (qy * vz - qz * vy)
        ty = 2.0 * (qz * vx - qx * vz)
        tz = 2.0 * (qx * vy - qy * vx)
        self.x = vx + qw * tx + (qy * tz - qz * ty)
        self.y = vy + qw * ty + (qz * tx - qx * tz)
        self.z = vz + qw * tz + (qx * ty - qy * tx)
        return self

    def apply_matrix4(self, m: Mat4) -> Vec3:
        e = m.elements
        x, y, z = self.x, self.y, self.z
        w = 1.0 / (e[3] * x + e[7] * y + e[11] * z + e[15])
        self.x = (e[0] * x + e[4] * y + e[8] * z + e[12]) * w
        self.y = (e[1] * x + e[5] * y + e[9] * z + e[13]) * w
        self.z = (e[2] * x + e[6] * y + e[10] * z + e[14]) * w
        return self


class Euler:
    __slots__ = ("x", "y", "z", "order", "_on_change")

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0, order: str = "XYZ", on_change=None) -> None:
        self.x = float(x)
        self.y = float(y)
        self.z = float(z)
        self.order = order
        self._on_change = on_change

    def set(self, x: float, y: float, z: float, order: str | None = None) -> Euler:
        self.x, self.y, self.z = float(x), float(y), float(z)
        if order is not None:
            self.order = order
        if self._on_change is not None:
            self._on_change()
        return self

    def set_from_quaternion(self, q: Quat, order: str | None = None) -> Euler:
        m = Mat4().make_rotation_from_quaternion(q)
        return self.set_from_rotation_matrix(m, order or self.order)

    def set_from_rotation_matrix(self, m: Mat4, order: str | None = None) -> Euler:
        e = m.elements
        m11, m12, m13 = e[0], e[4], e[8]
        m21, m22, m23 = e[1], e[5], e[9]
        m31, m32, m33 = e[2], e[6], e[10]
        ord_ = order or self.order
        self.order = ord_
        eps = 0.9999999
        if ord_ == "XYZ":
            self.y = math.asin(clamp(m13, -1.0, 1.0))
            if abs(m13) < eps:
                self.x = math.atan2(-m23, m33)
                self.z = math.atan2(-m12, m11)
            else:
                self.x = math.atan2(m32, m22)
                self.z = 0.0
        elif ord_ == "YXZ":
            self.x = math.asin(-clamp(m23, -1.0, 1.0))
            if abs(m23) < eps:
                self.y = math.atan2(m13, m33)
                self.z = math.atan2(m21, m22)
            else:
                self.y = math.atan2(-m31, m11)
                self.z = 0.0
        elif ord_ == "ZXY":
            self.x = math.asin(clamp(m32, -1.0, 1.0))
            if abs(m32) < eps:
                self.y = math.atan2(-m31, m33)
                self.z = math.atan2(-m12, m22)
            else:
                self.y = 0.0
                self.z = math.atan2(m21, m11)
        elif ord_ == "ZYX":
            self.y = math.asin(-clamp(m31, -1.0, 1.0))
            if abs(m31) < eps:
                self.x = math.atan2(m32, m33)
                self.z = math.atan2(m21, m11)
            else:
                self.x = 0.0
                self.z = math.atan2(-m12, m22)
        else:
            raise ValueError(f"Unsupported Euler order: {ord_}")
        return self


class Quat:
    __slots__ = ("x", "y", "z", "w")

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0, w: float = 1.0) -> None:
        self.x = float(x)
        self.y = float(y)
        self.z = float(z)
        self.w = float(w)

    def set(self, x: float, y: float, z: float, w: float) -> Quat:
        self.x, self.y, self.z, self.w = float(x), float(y), float(z), float(w)
        return self

    def copy(self, q: Quat) -> Quat:
        self.x, self.y, self.z, self.w = q.x, q.y, q.z, q.w
        return self

    def clone(self) -> Quat:
        return Quat(self.x, self.y, self.z, self.w)

    def from_array(self, a: Sequence[float], offset: int = 0) -> Quat:
        self.x = float(a[offset])
        self.y = float(a[offset + 1])
        self.z = float(a[offset + 2])
        self.w = float(a[offset + 3])
        return self

    def to_array(self) -> list[float]:
        return [self.x, self.y, self.z, self.w]

    def normalize(self) -> Quat:
        l = math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z + self.w * self.w)
        if l == 0.0:
            self.x = self.y = self.z = 0.0
            self.w = 1.0
        else:
            inv = 1.0 / l
            self.x *= inv
            self.y *= inv
            self.z *= inv
            self.w *= inv
        return self

    def set_from_axis_angle(self, axis: Vec3, angle: float) -> Quat:
        half = angle * 0.5
        s = math.sin(half)
        self.x = axis.x * s
        self.y = axis.y * s
        self.z = axis.z * s
        self.w = math.cos(half)
        return self

    def set_from_euler(self, euler: Euler) -> Quat:
        c1 = math.cos(euler.x * 0.5)
        c2 = math.cos(euler.y * 0.5)
        c3 = math.cos(euler.z * 0.5)
        s1 = math.sin(euler.x * 0.5)
        s2 = math.sin(euler.y * 0.5)
        s3 = math.sin(euler.z * 0.5)
        o = euler.order
        if o == "XYZ":
            self.x = s1 * c2 * c3 + c1 * s2 * s3
            self.y = c1 * s2 * c3 - s1 * c2 * s3
            self.z = c1 * c2 * s3 + s1 * s2 * c3
            self.w = c1 * c2 * c3 - s1 * s2 * s3
        elif o == "YXZ":
            self.x = s1 * c2 * c3 + c1 * s2 * s3
            self.y = c1 * s2 * c3 - s1 * c2 * s3
            self.z = c1 * c2 * s3 - s1 * s2 * c3
            self.w = c1 * c2 * c3 + s1 * s2 * s3
        elif o == "ZXY":
            self.x = s1 * c2 * c3 - c1 * s2 * s3
            self.y = c1 * s2 * c3 + s1 * c2 * s3
            self.z = c1 * c2 * s3 + s1 * s2 * c3
            self.w = c1 * c2 * c3 - s1 * s2 * s3
        elif o == "ZYX":
            self.x = s1 * c2 * c3 - c1 * s2 * s3
            self.y = c1 * s2 * c3 + s1 * c2 * s3
            self.z = c1 * c2 * s3 - s1 * s2 * c3
            self.w = c1 * c2 * c3 + s1 * s2 * s3
        else:
            raise ValueError(f"Unsupported Euler order: {o}")
        return self

    def set_from_rotation_matrix(self, m: Mat4) -> Quat:
        e = m.elements
        m11, m12, m13 = e[0], e[4], e[8]
        m21, m22, m23 = e[1], e[5], e[9]
        m31, m32, m33 = e[2], e[6], e[10]
        trace = m11 + m22 + m33
        if trace > 0.0:
            s = 0.5 / math.sqrt(trace + 1.0)
            self.w = 0.25 / s
            self.x = (m32 - m23) * s
            self.y = (m13 - m31) * s
            self.z = (m21 - m12) * s
        elif m11 > m22 and m11 > m33:
            s = 2.0 * math.sqrt(1.0 + m11 - m22 - m33)
            self.w = (m32 - m23) / s
            self.x = 0.25 * s
            self.y = (m12 + m21) / s
            self.z = (m13 + m31) / s
        elif m22 > m33:
            s = 2.0 * math.sqrt(1.0 + m22 - m11 - m33)
            self.w = (m13 - m31) / s
            self.x = (m12 + m21) / s
            self.y = 0.25 * s
            self.z = (m23 + m32) / s
        else:
            s = 2.0 * math.sqrt(1.0 + m33 - m11 - m22)
            self.w = (m21 - m12) / s
            self.x = (m13 + m31) / s
            self.y = (m23 + m32) / s
            self.z = 0.25 * s
        return self

    def multiply(self, b: Quat) -> Quat:
        return self.multiply_quaternions(self, b)

    def premultiply(self, a: Quat) -> Quat:
        return self.multiply_quaternions(a, self)

    def multiply_quaternions(self, a: Quat, b: Quat) -> Quat:
        ax, ay, az, aw = a.x, a.y, a.z, a.w
        bx, by, bz, bw = b.x, b.y, b.z, b.w
        self.x = ax * bw + aw * bx + ay * bz - az * by
        self.y = ay * bw + aw * by + az * bx - ax * bz
        self.z = az * bw + aw * bz + ax * by - ay * bx
        self.w = aw * bw - ax * bx - ay * by - az * bz
        return self

    def slerp(self, qb: Quat, t: float) -> Quat:
        if t <= 0.0:
            return self
        if t >= 1.0:
            return self.copy(qb)
        x, y, z, w = self.x, self.y, self.z, self.w
        bx, by, bz, bw = qb.x, qb.y, qb.z, qb.w
        cos_h = x * bx + y * by + z * bz + w * bw
        if cos_h < 0.0:
            bx, by, bz, bw = -bx, -by, -bz, -bw
            cos_h = -cos_h
        if cos_h >= 1.0:
            return self
        sqr_sin = 1.0 - cos_h * cos_h
        if sqr_sin <= 1e-16:
            s = 1.0 - t
            self.x = s * x + t * bx
            self.y = s * y + t * by
            self.z = s * z + t * bz
            self.w = s * w + t * bw
            return self.normalize()
        sin_h = math.sqrt(sqr_sin)
        half_theta = math.atan2(sin_h, cos_h)
        ra = math.sin((1.0 - t) * half_theta) / sin_h
        rb = math.sin(t * half_theta) / sin_h
        self.x = x * ra + bx * rb
        self.y = y * ra + by * rb
        self.z = z * ra + bz * rb
        self.w = w * ra + bw * rb
        return self


class Mat4:
    """Column-major 4x4 transformation matrix."""

    __slots__ = ("elements",)

    def __init__(self) -> None:
        self.elements = [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]

    def identity(self) -> Mat4:
        self.elements[:] = [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        return self

    def copy(self, m: Mat4) -> Mat4:
        self.elements[:] = m.elements
        return self

    def from_array(self, a: Sequence[float], offset: int = 0) -> Mat4:
        for i in range(16):
            self.elements[i] = float(a[offset + i])
        return self

    def to_array(self, a: list[float] | None = None, offset: int = 0) -> list[float]:
        if a is None:
            return list(self.elements)
        for i in range(16):
            a[offset + i] = self.elements[i]
        return a

    def make_translation(self, x: float, y: float, z: float) -> Mat4:
        self.identity()
        self.elements[12] = float(x)
        self.elements[13] = float(y)
        self.elements[14] = float(z)
        return self

    def make_rotation_y(self, theta: float) -> Mat4:
        c, s = math.cos(theta), math.sin(theta)
        self.elements[:] = [
            c, 0.0, -s, 0.0,
            0.0, 1.0, 0.0, 0.0,
            s, 0.0, c, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        return self

    def make_rotation_from_quaternion(self, q: Quat) -> Mat4:
        return self.compose(Vec3(0.0, 0.0, 0.0), q, Vec3(1.0, 1.0, 1.0))

    def compose(self, pos: Vec3, q: Quat, scale: Vec3) -> Mat4:
        x, y, z, w = q.x, q.y, q.z, q.w
        x2, y2, z2 = x + x, y + y, z + z
        xx, xy, xz = x * x2, x * y2, x * z2
        yy, yz, zz = y * y2, y * z2, z * z2
        wx, wy, wz = w * x2, w * y2, w * z2
        sx, sy, sz = scale.x, scale.y, scale.z
        e = self.elements
        e[0] = (1.0 - (yy + zz)) * sx
        e[1] = (xy + wz) * sx
        e[2] = (xz - wy) * sx
        e[3] = 0.0
        e[4] = (xy - wz) * sy
        e[5] = (1.0 - (xx + zz)) * sy
        e[6] = (yz + wx) * sy
        e[7] = 0.0
        e[8] = (xz + wy) * sz
        e[9] = (yz - wx) * sz
        e[10] = (1.0 - (xx + yy)) * sz
        e[11] = 0.0
        e[12] = pos.x
        e[13] = pos.y
        e[14] = pos.z
        e[15] = 1.0
        return self

    def decompose(self, pos: Vec3, quat: Quat, scale: Vec3) -> Mat4:
        e = self.elements
        sx = math.hypot(e[0], e[1], e[2])
        sy = math.hypot(e[4], e[5], e[6])
        sz = math.hypot(e[8], e[9], e[10])
        det = self.determinant()
        if det < 0.0:
            sx = -sx
        pos.x, pos.y, pos.z = e[12], e[13], e[14]
        rot = Mat4().copy(self)
        inv_sx = 1.0 / sx if sx != 0.0 else 0.0
        inv_sy = 1.0 / sy if sy != 0.0 else 0.0
        inv_sz = 1.0 / sz if sz != 0.0 else 0.0
        re = rot.elements
        re[0] *= inv_sx; re[1] *= inv_sx; re[2] *= inv_sx
        re[4] *= inv_sy; re[5] *= inv_sy; re[6] *= inv_sy
        re[8] *= inv_sz; re[9] *= inv_sz; re[10] *= inv_sz
        quat.set_from_rotation_matrix(rot)
        scale.x, scale.y, scale.z = sx, sy, sz
        return self

    def multiply(self, m: Mat4) -> Mat4:
        return self.multiply_matrices(self, m)

    def premultiply(self, m: Mat4) -> Mat4:
        return self.multiply_matrices(m, self)

    def multiply_matrices(self, a: Mat4, b: Mat4) -> Mat4:
        ae, be = a.elements, b.elements
        out = [0.0] * 16
        for c in range(4):
            bc = c * 4
            b0, b1, b2, b3 = be[bc], be[bc + 1], be[bc + 2], be[bc + 3]
            for r in range(4):
                out[bc + r] = ae[r] * b0 + ae[4 + r] * b1 + ae[8 + r] * b2 + ae[12 + r] * b3
        self.elements[:] = out
        return self

    def determinant(self) -> float:
        e = self.elements
        n11, n12, n13, n14 = e[0], e[4], e[8], e[12]
        n21, n22, n23, n24 = e[1], e[5], e[9], e[13]
        n31, n32, n33, n34 = e[2], e[6], e[10], e[14]
        n41, n42, n43, n44 = e[3], e[7], e[11], e[15]
        return (
            n41 * (n14 * n23 * n32 - n13 * n24 * n32 - n14 * n22 * n33 + n12 * n24 * n33 + n13 * n22 * n34 - n12 * n23 * n34)
            + n42 * (n11 * n23 * n34 - n11 * n24 * n33 + n14 * n21 * n33 - n13 * n21 * n34 + n13 * n24 * n31 - n14 * n23 * n31)
            + n43 * (n11 * n24 * n32 - n11 * n22 * n34 - n14 * n21 * n32 + n12 * n21 * n34 + n14 * n22 * n31 - n12 * n24 * n31)
            + n44 * (-n13 * n22 * n31 - n11 * n23 * n32 + n11 * n22 * n33 + n13 * n21 * n32 - n12 * n21 * n33 + n12 * n23 * n31)
        )

    def invert(self) -> Mat4:
        e = self.elements
        n11, n21, n31, n41 = e[0], e[1], e[2], e[3]
        n12, n22, n32, n42 = e[4], e[5], e[6], e[7]
        n13, n23, n33, n43 = e[8], e[9], e[10], e[11]
        n14, n24, n34, n44 = e[12], e[13], e[14], e[15]
        t11 = n23 * n34 * n42 - n24 * n33 * n42 + n24 * n32 * n43 - n22 * n34 * n43 - n23 * n32 * n44 + n22 * n33 * n44
        t12 = n14 * n33 * n42 - n13 * n34 * n42 - n14 * n32 * n43 + n12 * n34 * n43 + n13 * n32 * n44 - n12 * n33 * n44
        t13 = n13 * n24 * n42 - n14 * n23 * n42 + n14 * n22 * n43 - n12 * n24 * n43 - n13 * n22 * n44 + n12 * n23 * n44
        t14 = n14 * n23 * n32 - n13 * n24 * n32 - n14 * n22 * n33 + n12 * n24 * n33 + n13 * n22 * n34 - n12 * n23 * n34
        det = n11 * t11 + n21 * t12 + n31 * t13 + n41 * t14
        if det == 0.0:
            self.elements[:] = [0.0] * 16
            return self
        inv = 1.0 / det
        self.elements[:] = [
            t11 * inv,
            (n24 * n33 * n41 - n23 * n34 * n41 - n24 * n31 * n43 + n21 * n34 * n43 + n23 * n31 * n44 - n21 * n33 * n44) * inv,
            (n22 * n34 * n41 - n24 * n32 * n41 + n24 * n31 * n42 - n21 * n34 * n42 - n22 * n31 * n44 + n21 * n32 * n44) * inv,
            (n23 * n32 * n41 - n22 * n33 * n41 - n23 * n31 * n42 + n21 * n33 * n42 + n22 * n31 * n43 - n21 * n32 * n43) * inv,
            t12 * inv,
            (n13 * n34 * n41 - n14 * n33 * n41 + n14 * n31 * n43 - n11 * n34 * n43 - n13 * n31 * n44 + n11 * n33 * n44) * inv,
            (n14 * n32 * n41 - n12 * n34 * n41 - n14 * n31 * n42 + n11 * n34 * n42 + n12 * n31 * n44 - n11 * n32 * n44) * inv,
            (n12 * n33 * n41 - n13 * n32 * n41 + n13 * n31 * n42 - n11 * n33 * n42 - n12 * n31 * n43 + n11 * n32 * n43) * inv,
            t13 * inv,
            (n14 * n23 * n41 - n13 * n24 * n41 - n14 * n21 * n43 + n11 * n24 * n43 + n13 * n21 * n44 - n11 * n23 * n44) * inv,
            (n12 * n24 * n41 - n14 * n22 * n41 + n14 * n21 * n42 - n11 * n24 * n42 - n12 * n21 * n44 + n11 * n22 * n44) * inv,
            (n13 * n22 * n41 - n12 * n23 * n41 - n13 * n21 * n42 + n11 * n23 * n42 + n12 * n21 * n43 - n11 * n22 * n43) * inv,
            t14 * inv,
            (n13 * n24 * n31 - n14 * n23 * n31 + n14 * n21 * n33 - n11 * n24 * n33 - n13 * n21 * n34 + n11 * n23 * n34) * inv,
            (n14 * n22 * n31 - n12 * n24 * n31 - n14 * n21 * n32 + n11 * n24 * n32 + n12 * n21 * n34 - n11 * n22 * n34) * inv,
            (n12 * n23 * n31 - n13 * n22 * n31 + n13 * n21 * n32 - n11 * n23 * n32 - n12 * n21 * n33 + n11 * n22 * n33) * inv,
        ]
        return self

    def make_perspective(self, left: float, right: float, top: float, bottom: float, near: float, far: float) -> Mat4:
        e = self.elements
        x = 2.0 * near / (right - left)
        y = 2.0 * near / (top - bottom)
        a = (right + left) / (right - left)
        b = (top + bottom) / (top - bottom)
        c = -(far + near) / (far - near)
        d = -2.0 * far * near / (far - near)
        e[:] = [
            x, 0.0, 0.0, 0.0,
            0.0, y, 0.0, 0.0,
            a, b, c, -1.0,
            0.0, 0.0, d, 0.0,
        ]
        return self

    def look_at(self, eye: Vec3, target: Vec3, up: Vec3) -> Mat4:
        zx = eye.x - target.x
        zy = eye.y - target.y
        zz = eye.z - target.z
        zl = math.hypot(zx, zy, zz)
        if zl == 0.0:
            zz = 1.0
        else:
            zx /= zl; zy /= zl; zz /= zl
        xx = up.y * zz - up.z * zy
        xy = up.z * zx - up.x * zz
        xz = up.x * zy - up.y * zx
        xl = math.hypot(xx, xy, xz)
        if xl == 0.0:
            if abs(up.z) == 1.0:
                zx += 0.0001
            else:
                zz += 0.0001
            zl = math.hypot(zx, zy, zz)
            zx /= zl; zy /= zl; zz /= zl
            xx = up.y * zz - up.z * zy
            xy = up.z * zx - up.x * zz
            xz = up.x * zy - up.y * zx
            xl = math.hypot(xx, xy, xz)
        xx /= xl; xy /= xl; xz /= xl
        yx = zy * xz - zz * xy
        yy = zz * xx - zx * xz
        yz = zx * xy - zy * xx
        e = self.elements
        e[0] = xx; e[4] = yx; e[8] = zx
        e[1] = xy; e[5] = yy; e[9] = zy
        e[2] = xz; e[6] = yz; e[10] = zz
        return self


class Box3:
    __slots__ = ("min", "max")

    def __init__(self, min_v: Vec3 | None = None, max_v: Vec3 | None = None) -> None:
        self.min = min_v.clone() if min_v is not None else Vec3(math.inf, math.inf, math.inf)
        self.max = max_v.clone() if max_v is not None else Vec3(-math.inf, -math.inf, -math.inf)

    def make_empty(self) -> Box3:
        self.min.set(math.inf, math.inf, math.inf)
        self.max.set(-math.inf, -math.inf, -math.inf)
        return self

    def is_empty(self) -> bool:
        return self.max.x < self.min.x or self.max.y < self.min.y or self.max.z < self.min.z

    def expand_by_point(self, p: Vec3) -> Box3:
        if p.x < self.min.x: self.min.x = p.x
        if p.y < self.min.y: self.min.y = p.y
        if p.z < self.min.z: self.min.z = p.z
        if p.x > self.max.x: self.max.x = p.x
        if p.y > self.max.y: self.max.y = p.y
        if p.z > self.max.z: self.max.z = p.z
        return self

    def union(self, box: Box3) -> Box3:
        if box.is_empty():
            return self
        self.expand_by_point(box.min)
        self.expand_by_point(box.max)
        return self

    def apply_matrix4(self, m: Mat4) -> Box3:
        if self.is_empty():
            return self
        x0, y0, z0 = self.min.x, self.min.y, self.min.z
        x1, y1, z1 = self.max.x, self.max.y, self.max.z
        self.make_empty()
        pt = Vec3()
        for x in (x0, x1):
            for y in (y0, y1):
                for z in (z0, z1):
                    pt.set(x, y, z).apply_matrix4(m)
                    self.expand_by_point(pt)
        return self


class Sphere:
    __slots__ = ("center", "radius")

    def __init__(self, center: Vec3 | None = None, radius: float = 0.0) -> None:
        self.center = center.clone() if center is not None else Vec3()
        self.radius = float(radius)


class Frustum:
    """View frustum with 6 inward-pointing normalized planes (ax + by + cz + d >= 0)."""

    __slots__ = ("planes",)

    def __init__(self) -> None:
        self.planes = [(0.0, 0.0, 0.0, 0.0)] * 6

    def set_from_projection_matrix(self, m: Mat4) -> Frustum:
        e = m.elements
        me0, me1, me2, me3 = e[0], e[1], e[2], e[3]
        me4, me5, me6, me7 = e[4], e[5], e[6], e[7]
        me8, me9, me10, me11 = e[8], e[9], e[10], e[11]
        me12, me13, me14, me15 = e[12], e[13], e[14], e[15]
        raw = [
            (me3 - me0, me7 - me4, me11 - me8, me15 - me12),
            (me3 + me0, me7 + me4, me11 + me8, me15 + me12),
            (me3 + me1, me7 + me5, me11 + me9, me15 + me13),
            (me3 - me1, me7 - me5, me11 - me9, me15 - me13),
            (me3 - me2, me7 - me6, me11 - me10, me15 - me14),
            (me3 + me2, me7 + me6, me11 + me10, me15 + me14),
        ]
        normed = []
        for a, b, c, d in raw:
            l = math.hypot(a, b, c)
            if l > 0.0:
                inv = 1.0 / l
                normed.append((a * inv, b * inv, c * inv, d * inv))
            else:
                normed.append((0.0, 0.0, 0.0, 0.0))
        self.planes = normed
        return self

    def intersects_sphere(self, sphere: Sphere) -> bool:
        cx, cy, cz = sphere.center.x, sphere.center.y, sphere.center.z
        neg_r = -sphere.radius
        for a, b, c, d in self.planes:
            if a * cx + b * cy + c * cz + d < neg_r:
                return False
        return True

    def contains_point(self, point: Vec3) -> bool:
        px, py, pz = point.x, point.y, point.z
        for a, b, c, d in self.planes:
            if a * px + b * py + c * pz + d < 0.0:
                return False
        return True


class Object3D:
    __slots__ = ("name", "position", "quaternion", "rotation", "scale", "matrix", "matrix_world", "parent", "children")

    def __init__(self) -> None:
        self.name = ""
        self.position = Vec3()
        self.quaternion = Quat()
        self.rotation = Euler(on_change=self.sync_quat_from_rotation)
        self.scale = Vec3(1.0, 1.0, 1.0)
        self.matrix = Mat4()
        self.matrix_world = Mat4()
        self.parent: Object3D | None = None
        self.children: list[Object3D] = []

    def add(self, child: Object3D) -> None:
        if child.parent is not None and child in child.parent.children:
            child.parent.children.remove(child)
        child.parent = self
        self.children.append(child)

    def remove(self, child: Object3D) -> None:
        if child in self.children:
            self.children.remove(child)
            child.parent = None

    def rotate_on_axis(self, axis: Vec3, angle: float) -> Object3D:
        q = Quat().set_from_axis_angle(axis, angle)
        self.quaternion.multiply(q)
        self.rotation.set_from_quaternion(self.quaternion, self.rotation.order)
        return self

    def rotate_x(self, angle: float) -> Object3D:
        return self.rotate_on_axis(Vec3(1.0, 0.0, 0.0), angle)

    def rotate_y(self, angle: float) -> Object3D:
        return self.rotate_on_axis(Vec3(0.0, 1.0, 0.0), angle)

    def rotate_z(self, angle: float) -> Object3D:
        return self.rotate_on_axis(Vec3(0.0, 0.0, 1.0), angle)

    def sync_quat_from_rotation(self) -> None:
        self.quaternion.set_from_euler(self.rotation)

    def update_matrix(self) -> None:
        self.matrix.compose(self.position, self.quaternion, self.scale)

    def update_matrix_world(self, force: bool = False) -> None:
        self.update_matrix()
        if self.parent is None:
            self.matrix_world.copy(self.matrix)
        else:
            self.matrix_world.multiply_matrices(self.parent.matrix_world, self.matrix)
        for ch in self.children:
            ch.update_matrix_world(force)

    def get_world_position(self, target: Vec3 | None = None) -> Vec3:
        self.update_matrix_world()
        t = target if target is not None else Vec3()
        e = self.matrix_world.elements
        return t.set(e[12], e[13], e[14])

    def look_at(self, target: Vec3, up: Vec3 | None = None) -> None:
        m = Mat4().look_at(self.position, target, up or Vec3(0.0, 1.0, 0.0))
        self.quaternion.set_from_rotation_matrix(m)
        self.rotation.set_from_quaternion(self.quaternion, self.rotation.order)

    def traverse(self, fn: Callable[[Object3D], Any]) -> None:
        fn(self)
        for ch in self.children:
            ch.traverse(fn)


class PerspectiveCamera(Object3D):
    __slots__ = ("fov", "aspect", "near", "far", "projection_matrix", "matrix_world_inverse")

    def __init__(self, fov: float = 50.0, aspect: float = 1.0, near: float = 0.1, far: float = 2000.0) -> None:
        super().__init__()
        self.fov = float(fov)
        self.aspect = float(aspect)
        self.near = float(near)
        self.far = float(far)
        self.projection_matrix = Mat4()
        self.matrix_world_inverse = Mat4()
        self.update_projection_matrix()

    def update_projection_matrix(self) -> None:
        top = self.near * math.tan(math.radians(self.fov) * 0.5)
        bottom = -top
        right = top * self.aspect
        left = -right
        self.projection_matrix.make_perspective(left, right, top, bottom, self.near, self.far)

    def update_matrix_world(self, force: bool = False) -> None:
        super().update_matrix_world(force)
        self.matrix_world_inverse.copy(self.matrix_world).invert()


def _catmull_eval(t: float, p0: float, p1: float, p2: float, p3: float, tension: float) -> float:
    v0 = (p2 - p0) * tension
    v1 = (p3 - p1) * tension
    t2 = t * t
    t3 = t2 * t
    return (2.0 * p1 - 2.0 * p2 + v0 + v1) * t3 + (-3.0 * p1 + 3.0 * p2 - 2.0 * v0 - v1) * t2 + v0 * t + p1


class CatmullRomCurve3:
    """Open Catmull-Rom spline matching Three.js `catmullrom` type with arc-length LUT."""

    def __init__(self, points: Iterable[Vec3], closed: bool = False, curve_type: str = "catmullrom", tension: float = 0.5) -> None:
        self.points = [p.clone() for p in points]
        self.closed = closed
        self.curve_type = curve_type
        self.tension = float(tension)
        self._arc_lengths: list[float] | None = None

    def get_point(self, t: float) -> Vec3:
        pts = self.points
        n = len(pts)
        if n == 0:
            return Vec3()
        if n == 1:
            return pts[0].clone()
        p = (n - 1) * t
        idx = int(math.floor(p))
        w = p - idx
        if w == 0.0 and idx == n - 1:
            idx = n - 2
            w = 1.0
        p1 = pts[idx]
        p2 = pts[min(n - 1, idx + 1)]
        if idx > 0:
            p0 = pts[idx - 1]
        else:
            p0 = Vec3(p1.x - p2.x + p1.x, p1.y - p2.y + p1.y, p1.z - p2.z + p1.z)
        if idx + 2 < n:
            p3 = pts[idx + 2]
        else:
            p3 = Vec3(p2.x - p1.x + p2.x, p2.y - p1.y + p2.y, p2.z - p1.z + p2.z)
        ten = self.tension
        return Vec3(
            _catmull_eval(w, p0.x, p1.x, p2.x, p3.x, ten),
            _catmull_eval(w, p0.y, p1.y, p2.y, p3.y, ten),
            _catmull_eval(w, p0.z, p1.z, p2.z, p3.z, ten),
        )

    def _get_lengths(self, divisions: int = 200) -> list[float]:
        if self._arc_lengths is not None:
            return self._arc_lengths
        lengths = [0.0]
        prev = self.get_point(0.0)
        acc = 0.0
        for i in range(1, divisions + 1):
            cur = self.get_point(i / divisions)
            acc += cur.distance_to(prev)
            lengths.append(acc)
            prev = cur
        self._arc_lengths = lengths
        return lengths

    def get_point_at(self, u: float) -> Vec3:
        lengths = self._get_lengths(200)
        total = lengths[-1]
        if total == 0.0:
            return self.get_point(0.0)
        target = clamp(u, 0.0, 1.0) * total
        lo, hi = 0, len(lengths) - 1
        while lo <= hi:
            mid = (lo + hi) >> 1
            diff = lengths[mid] - target
            if diff < 0.0:
                lo = mid + 1
            elif diff > 0.0:
                hi = mid - 1
            else:
                hi = mid
                break
        i = max(0, min(len(lengths) - 2, hi))
        if lengths[i] == target:
            t = i / (len(lengths) - 1)
        else:
            seg = lengths[i + 1] - lengths[i]
            frac = (target - lengths[i]) / seg if seg > 0.0 else 0.0
            t = (i + frac) / (len(lengths) - 1)
        return self.get_point(t)
