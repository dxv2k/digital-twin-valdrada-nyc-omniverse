"""Off-screen 3D renderer (moderngl, EGL): the city, drones, translucent voxels, lines and markers."""
from __future__ import annotations

import math

import moderngl
import numpy as np

SUN = np.array([-0.45, -0.62, 0.95])
SUN = SUN / np.linalg.norm(SUN)
# the sun of the daylight pictures (day.yaml): azimuth 200 degrees clockwise from north, elevation 62 degrees
DAY_SUN = np.array([math.sin(math.radians(200.0)) * math.cos(math.radians(62.0)),
                    math.cos(math.radians(200.0)) * math.cos(math.radians(62.0)), math.sin(math.radians(62.0))])
SS = 2                                    # supersampling per axis, on top of 4x MSAA
SMALL, BIG = 0, 1                         # drone classes, as in trace.npz

_SHADOW_VS = """#version 430
in vec3 p; uniform mat4 light; void main(){ gl_Position = light * vec4(p, 1); }"""
_SHADOW_FS = "#version 430\nvoid main(){}"
_CITY_VS = """#version 430
in vec3 p; in vec3 n; uniform mat4 vp; uniform mat4 light;
out vec3 w; out vec3 nn; out vec4 l;
void main(){ w = p; nn = n; l = light * vec4(p + n * 1.2, 1); gl_Position = vp * vec4(p, 1); }"""
_CITY_FS = """#version 430
in vec3 w; in vec3 nn; in vec4 l; out vec4 c;
uniform vec3 sun; uniform vec2 size; uniform sampler2DShadow shadow;
float grid(vec2 q, float step_m){ vec2 g = abs(fract(q / step_m - 0.5) - 0.5) * step_m; vec2 d = fwidth(q);
  vec2 a = smoothstep(d * 1.4, d * 0.3, g); return max(a.x, a.y); }
void main(){
  vec3 q = l.xyz / l.w * 0.5 + 0.5; float lit = 0.0;
  for (int i = -2; i <= 2; i++) for (int j = -2; j <= 2; j++)
    lit += texture(shadow, vec3(q.xy + vec2(i, j) / 4096.0 * 1.3, q.z - 0.0012));
  lit /= 25.0;
  float d = max(dot(nn, sun), 0.0) * lit;
  vec3 base; float line = 0.0; bool top = nn.z > 0.5;
  if (top && w.z < 0.5) { base = vec3(0.085, 0.115, 0.165); line = 0.10 * grid(w.xy, 100.0); }
  else if (top) { base = mix(vec3(0.15, 0.185, 0.24), vec3(0.24, 0.285, 0.36), w.z / 90.0); }
  else { base = mix(vec3(0.12, 0.15, 0.20), vec3(0.22, 0.265, 0.34), w.z / 90.0);
         line = -0.05 * grid(vec2(w.z, 5.0), 10.0); }
  float sky = 0.50 + 0.25 * nn.z + (top ? 0.0 : 0.12 * nn.x);
  float contact = top ? 1.0 : mix(0.62, 1.0, smoothstep(0.0, 28.0, w.z));
  vec3 col = base * (sky * contact * vec3(0.80, 0.92, 1.12) + 1.25 * d * vec3(1.06, 1.0, 0.92)) + line;
  if (w.z < 0.5) { vec2 o = max(max(-w.xy, w.xy - size), 0.0); col = mix(col, vec3(0.031, 0.047, 0.078),
         smoothstep(0.0, 420.0, length(o))); }
  c = vec4(col, 1);
}"""
_FACE_VS = """#version 430
in vec3 p; in vec4 col; uniform mat4 vp; out vec4 k; void main(){ k = col; gl_Position = vp * vec4(p, 1); }"""
_FACE_FS = "#version 430\nin vec4 k; out vec4 c; void main(){ c = k; }"
_LINE_VS = """#version 430
in vec3 p; in vec4 col; in float width; uniform mat4 vp; out vec4 k; out float wd;
void main(){ k = col; wd = width; gl_Position = vp * vec4(p, 1); }"""
_LINE_GS = """#version 430
layout(lines) in; layout(triangle_strip, max_vertices = 4) out;
uniform vec2 px; in vec4 k[]; in float wd[]; out vec4 g; out float side;
void main(){
  vec4 a = gl_in[0].gl_Position, b = gl_in[1].gl_Position;
  vec2 d = (b.xy / b.w - a.xy / a.w) * px; float n = length(d); if (n < 1e-4) return;
  vec2 o = vec2(-d.y, d.x) / n / px;
  for (int i = 0; i < 2; i++) { vec4 q = i == 0 ? a : b; g = k[i];
    side = -1; gl_Position = q + vec4(o * wd[i] * q.w, 0, 0); EmitVertex();
    side = 1; gl_Position = q - vec4(o * wd[i] * q.w, 0, 0); EmitVertex(); }
}"""
_LINE_FS = "#version 430\nin vec4 g; in float side; out vec4 c; void main(){ c = g; }"
_DRONE_VS = """#version 430
in vec3 p; in vec3 n; in float part; in vec3 at; in float yaw; in vec3 col; in float scale;
uniform mat4 vp; uniform vec3 sun; out vec3 k;
void main(){
  float s = sin(yaw), c = cos(yaw); mat3 r = mat3(c, s, 0, -s, c, 0, 0, 0, 1);
  float d = 0.72 + 0.45 * max(dot(r * n, sun), 0.0);
  k = mix(col, vec3(1), part * 0.55) * d;
  gl_Position = vp * vec4(at + r * p * scale, 1);
}"""
_DRONE_FS = "#version 430\nin vec3 k; out vec4 c; void main(){ c = vec4(k, 1); }"
_MARK_VS = """#version 430
in vec3 p; in vec4 col; in float radius; in float kind; uniform mat4 vp; out vec4 k; out float kd;
void main(){ k = col; kd = kind; gl_Position = vp * vec4(p, 1); gl_PointSize = 2.0 * radius; }"""
_MARK_FS = """#version 430
in vec4 k; in float kd; out vec4 c;
void main(){ float r = length(gl_PointCoord * 2.0 - 1.0); float a;
  if (kd < 0.5) a = pow(max(1.0 - r, 0.0), 2.2);                                         // glow
  else if (kd < 1.5) a = smoothstep(0.76, 0.82, r) * smoothstep(1.0, 0.95, r);           // ring
  else a = smoothstep(1.0, 0.92, r);                                                     // disc
  if (a <= 0.0) discard; c = vec4(k.rgb, k.a * a); }"""
GLOW, RING, DISC = 0.0, 1.0, 2.0


def perspective(fov_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fov_deg) / 2.0)
    m = np.zeros((4, 4))
    m[0, 0], m[1, 1] = f / aspect, f
    m[2, 2], m[2, 3], m[3, 2] = (far + near) / (near - far), 2 * far * near / (near - far), -1.0
    return m


def look_at(eye, target, up=(0.0, 0.0, 1.0)) -> np.ndarray:
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    f = target - eye
    f /= np.linalg.norm(f)
    s = np.cross(f, up)
    s /= np.linalg.norm(s)
    m = np.eye(4)
    m[0, :3], m[1, :3], m[2, :3] = s, np.cross(s, f), -f
    m[:3, 3] = -m[:3, :3] @ eye
    return m


class Camera:
    """Orbit camera. `shift` moves the picture by a fraction of the half frame (x right, y up)."""

    def __init__(self, target, azimuth, elevation, distance, aspect, fov=26.0, shift=(0.0, 0.0)) -> None:
        a, e = math.radians(azimuth), math.radians(elevation)
        eye = np.asarray(target, float) + distance * np.array(
            [math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
        # the screen-up vector of an orbit: defined straight above too, where "z is up" is not
        up = (-math.sin(e) * math.cos(a), -math.sin(e) * math.sin(a), math.cos(e))
        self._set(eye, target, up, aspect, fov, shift)

    def _set(self, eye, target, up, aspect, fov, shift) -> None:
        self.eye, self.target = np.asarray(eye, float), np.asarray(target, float)
        self.up, self.fov, self.shift = np.asarray(up, float), fov, shift
        self.vp = self.matrix(aspect, 50.0, 8000.0)

    @classmethod
    def from_eye_target(cls, eye, target, fov=40.0, up=(0.0, 0.0, 1.0), aspect=16 / 9) -> "Camera":
        """`fov` is vertical, in degrees. Looking along `up`, north (+y) is up in the picture."""
        cam = cls.__new__(cls)
        view = np.asarray(target, float) - np.asarray(eye, float)
        if np.linalg.norm(np.cross(view, up)) < 1e-6 * np.linalg.norm(view) * np.linalg.norm(up):
            up = (0.0, 1.0, 0.0)
        cam._set(eye, target, up, aspect, fov, (0.0, 0.0))
        return cam

    @classmethod
    def down(cls, target, distance, aspect=16 / 9, fov=40.0) -> "Camera":
        """Straight down from `distance` above `target`, north up."""
        target = np.asarray(target, float)
        return cls.from_eye_target(target + (0.0, 0.0, distance), target, fov, (0.0, 1.0, 0.0), aspect)

    def matrix(self, aspect: float, near: float, far: float) -> np.ndarray:
        proj = perspective(self.fov, aspect, near, far)
        proj[0, 2], proj[1, 2] = -self.shift[0], -self.shift[1]
        return proj @ look_at(self.eye, self.target, self.up)

    def project(self, p, width: int, height: int) -> tuple[float, float]:
        x, y, _, w = self.vp @ np.array([p[0], p[1], p[2], 1.0])
        return (x / w * 0.5 + 0.5) * width, (0.5 - y / w * 0.5) * height


def _quad(a, b, c, d):
    return [a, b, c, a, c, d]


def city_mesh(static: np.ndarray, voxel) -> np.ndarray:
    """(N, 6) position, normal: the ground, and per voxel column its roof and the walls above its neighbours."""
    sx, sy, sz = voxel
    top = static.sum(axis=2) * sz
    nx, ny = top.shape
    m = 1500.0
    out = [(p, (0, 0, 1)) for p in _quad((-m, -m, 0), (nx * sx + m, -m, 0), (nx * sx + m, ny * sy + m, 0), (-m, ny * sy + m, 0))]
    pad = np.pad(top, 1)
    for ix, iy in np.argwhere(top > 0).tolist():
        h, x0, y0 = top[ix, iy], ix * sx, iy * sy
        x1, y1 = x0 + sx, y0 + sy
        out += [(p, (0, 0, 1)) for p in _quad((x0, y0, h), (x1, y0, h), (x1, y1, h), (x0, y1, h))]
        for (dx, dy), (a, b) in (((1, 0), ((x1, y0), (x1, y1))), ((-1, 0), ((x0, y1), (x0, y0))),
                                 ((0, 1), ((x1, y1), (x0, y1))), ((0, -1), ((x0, y0), (x1, y0)))):
            low = pad[ix + 1 + dx, iy + 1 + dy]
            if low < h:
                out += [(p, (dx, dy, 0)) for p in _quad((*a, low), (*b, low), (*b, h), (*a, h))]
    return np.array([(*p, *n) for p, n in out], dtype=np.float32)


def drone_mesh() -> np.ndarray:
    """(N, 7) position, normal, part (1 = rotor) of a quadrotor 2 m across; drawn enlarged."""
    out = []

    def box(cx, cy, cz, hx, hy, hz, rot=0.0, part=0.0):
        c, s = math.cos(rot), math.sin(rot)
        for axis in range(3):
            for sign in (-1.0, 1.0):
                n = np.zeros(3)
                n[axis] = sign
                u, v = np.eye(3)[(axis + 1) % 3], np.eye(3)[(axis + 2) % 3]
                h = np.array([hx, hy, hz])
                for a, b in ((-1, -1), (1, -1), (1, 1), (-1, -1), (1, 1), (-1, 1)):
                    q = (n + a * u + b * v) * h
                    out.append((cx + c * q[0] - s * q[1], cy + s * q[0] + c * q[1], cz + q[2],
                                c * n[0] - s * n[1], s * n[0] + c * n[1], n[2], part))

    box(0, 0, 0, 0.34, 0.24, 0.16)
    for k in (0.25, 0.75):
        box(0, 0, 0, 0.95, 0.075, 0.06, k * math.pi)
    for k in range(4):
        a = math.pi * (0.25 + 0.5 * k)
        cx, cy = 0.85 * math.cos(a), 0.85 * math.sin(a)
        ring = [(cx + 0.42 * math.cos(b), cy + 0.42 * math.sin(b), 0.12) for b in np.linspace(0, 2 * math.pi, 17)]
        for p, q in zip(ring, ring[1:]):
            out += [((cx, cy, 0.12)) + (0, 0, 1, 1.0), p + (0, 0, 1, 1.0), q + (0, 0, 1, 1.0)]
    return np.array(out, dtype=np.float32)


_SIDES = (((1, 0, 0), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1))), ((-1, 0, 0), ((0, 0, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1))),
          ((0, 1, 0), ((0, 1, 0), (1, 1, 0), (1, 1, 1), (0, 1, 1))), ((0, -1, 0), ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))),
          ((0, 0, 1), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))), ((0, 0, -1), ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))))


class Voxels:
    """The outer faces and outline of a set of voxels, ready to be coloured and drawn."""

    def __init__(self, cells: np.ndarray, voxel) -> None:
        size = np.asarray(voxel, dtype=np.float32)
        idx = np.argwhere(cells)
        lo, hi = (idx.min(axis=0), idx.max(axis=0) + 1) if len(idx) else (np.zeros(3, int), np.ones(3, int))
        g = np.pad(cells[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]], 1)
        core = g[1:-1, 1:-1, 1:-1]
        quads, normals, cell = [], [], []
        exposed = {}
        for n, corners in _SIDES:
            open_ = core & ~g[1 + n[0]:g.shape[0] - 1 + n[0], 1 + n[1]:g.shape[1] - 1 + n[1], 1 + n[2]:g.shape[2] - 1 + n[2]]
            exposed[n] = open_
            at = np.argwhere(open_)
            quads.append((at[:, None, :] + lo + np.array(corners)[None]) * size)
            normals.append(np.tile(np.array(n, np.float32), (len(at), 1)))
            cell.append(at + lo)
        self.quads = np.concatenate(quads).astype(np.float32)        # (F, 4, 3)
        self.normals = np.concatenate(normals)
        self.cell = np.concatenate(cell)
        self.centers = self.quads.mean(axis=1)
        # an edge is drawn where two outer faces of the same voxel meet
        lines = []
        for a in range(3):
            u, v = (a + 1) % 3, (a + 2) % 3
            for su in (0, 1):
                for sv in (0, 1):
                    nu, nv = [0, 0, 0], [0, 0, 0]
                    nu[u], nv[v] = 2 * su - 1, 2 * sv - 1
                    at = np.argwhere(exposed[tuple(nu)] & exposed[tuple(nv)])
                    p = np.zeros((len(at), 2, 3))
                    p[:, 0] = p[:, 1] = at + lo
                    p[:, :, u] += su
                    p[:, :, v] += sv
                    p[:, 1, a] += 1
                    lines.append(p * size)
        self.edges = np.concatenate(lines).astype(np.float32)        # (E, 2, 3)


def gpu_context(name: str) -> moderngl.Context:
    """The EGL context of the GPU whose name contains `name`; never another one."""
    for i in range(8):
        try:
            ctx = moderngl.create_context(standalone=True, backend="egl", device_index=i, require=430)
        except Exception:
            break
        if name in ctx.info["GL_RENDERER"]:
            return ctx
        ctx.release()
    raise SystemExit(f"no EGL device named {name}")


class Renderer:
    def __init__(self, ctx: moderngl.Context, static: np.ndarray, voxel, width: int, height: int, ss: int = SS) -> None:
        self.ctx, self.ss = ctx, ss
        self.width, self.height = width, height
        w, h = width * ss, height * ss
        self.fbo = ctx.framebuffer([ctx.renderbuffer((w, h), 4, samples=4)], ctx.depth_renderbuffer((w, h), samples=4))
        self.resolved = ctx.texture((w, h), 4)
        self.resolved_fbo = ctx.framebuffer([self.resolved])
        self.out = ctx.framebuffer([ctx.renderbuffer((width, height), 3)])
        self.city_prog = ctx.program(vertex_shader=_CITY_VS, fragment_shader=_CITY_FS)
        self.face_prog = ctx.program(vertex_shader=_FACE_VS, fragment_shader=_FACE_FS)
        self.line_prog = ctx.program(vertex_shader=_LINE_VS, geometry_shader=_LINE_GS, fragment_shader=_LINE_FS)
        self.drone_prog = ctx.program(vertex_shader=_DRONE_VS, fragment_shader=_DRONE_FS)
        self.mark_prog = ctx.program(vertex_shader=_MARK_VS, fragment_shader=_MARK_FS)
        self.down_prog = ctx.program(
            vertex_shader="#version 430\nout vec2 u; void main(){ u = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.0;"
                          " gl_Position = vec4(u * 2.0 - 1.0, 0, 1); }",
            fragment_shader="#version 430\nin vec2 u; out vec4 c; uniform sampler2D t;"
                            " void main(){ c = vec4(texture(t, u).rgb, 1); }")
        self.down_vao = ctx.vertex_array(self.down_prog, [])
        mesh = city_mesh(static, voxel)
        vbo = ctx.buffer(mesh.tobytes())
        self.city = ctx.vertex_array(self.city_prog, [(vbo, "3f 3f", "p", "n")])
        self.drone_vbo = ctx.buffer(drone_mesh().tobytes())
        self.size = static.shape[0] * voxel[0], static.shape[1] * voxel[1]
        self._shadows(vbo)

    def _shadows(self, vbo) -> None:
        ctx = self.ctx
        prog = ctx.program(vertex_shader=_SHADOW_VS, fragment_shader=_SHADOW_FS)
        cx, cy = self.size[0] / 2, self.size[1] / 2
        r = 0.80 * max(self.size)
        ortho = np.diag([1 / r, 1 / r, -1 / 1500.0, 1.0])
        ortho[2, 3] = -1.0
        light = (ortho @ look_at(np.array([cx, cy, 0]) + SUN * 1500.0, (cx, cy, 0))).T.astype("f4").tobytes()
        self.shadow = ctx.depth_texture((4096, 4096))
        self.shadow.compare_func = "<="
        self.shadow.repeat_x = self.shadow.repeat_y = False
        fbo = ctx.framebuffer(depth_attachment=self.shadow)
        fbo.use()
        fbo.clear(depth=1.0)
        ctx.enable(moderngl.DEPTH_TEST)
        prog["light"].write(light)
        ctx.vertex_array(prog, [(vbo, "3f 12x", "p")]).render()
        self.city_prog["light"].write(light)
        self.city_prog["sun"].value = tuple(SUN)
        self.city_prog["size"].value = self.size
        self.drone_prog["sun"].value = tuple(SUN)

    # ---- one frame
    def begin(self, cam: Camera) -> None:
        ctx = self.ctx
        self.cam = cam
        self.fbo.use()
        self.fbo.clear(0.031, 0.047, 0.078, 1.0, depth=1.0)
        ctx.enable(moderngl.DEPTH_TEST | moderngl.BLEND | moderngl.PROGRAM_POINT_SIZE)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        vp = cam.vp.T.astype("f4").tobytes()
        for prog in (self.city_prog, self.face_prog, self.line_prog, self.drone_prog, self.mark_prog):
            prog["vp"].write(vp)
        self.line_prog["px"].value = self.width * self.ss / 2, self.height * self.ss / 2
        self.shadow.use(0)
        self.city.render()

    def _draw(self, prog, data: np.ndarray, layout: str, names, mode) -> None:
        if not len(data):
            return
        vbo = self.ctx.buffer(np.ascontiguousarray(data, dtype=np.float32).tobytes())
        vao = self.ctx.vertex_array(prog, [(vbo, layout, *names)])
        vao.render(mode)
        vao.release()
        vbo.release()

    def faces(self, quads: np.ndarray, normals: np.ndarray, colors: np.ndarray) -> None:
        """Translucent quads (F, 4, 3) seen from outside, drawn back to front."""
        if not len(quads):
            return
        to_eye = self.cam.eye - quads.mean(axis=1)
        front = np.nonzero((to_eye * normals).sum(axis=1) > 0)[0]
        order = front[np.argsort(-(to_eye[front] ** 2).sum(axis=1))]
        data = np.empty((len(order), 6, 7), dtype=np.float32)
        data[:, :, :3] = quads[order][:, (0, 1, 2, 0, 2, 3)]
        data[:, :, 3:] = colors[order][:, None]
        self.fbo.depth_mask = False
        self._draw(self.face_prog, data.reshape(-1, 7), "3f 4f", ("p", "col"), moderngl.TRIANGLES)
        self.fbo.depth_mask = True

    def lines(self, segments: np.ndarray, colors: np.ndarray, width: float) -> None:
        """Segments (E, 2, 3); colours (E, 4) or (E, 2, 4); width in output pixels."""
        if not len(segments):
            return
        data = np.empty((len(segments), 2, 8), dtype=np.float32)
        data[:, :, :3] = segments
        data[:, :, 3:7] = colors if colors.ndim == 3 else colors[:, None]
        data[:, :, 7] = width * self.ss / 2
        self.fbo.depth_mask = False
        self._draw(self.line_prog, data.reshape(-1, 8), "3f 4f 1f", ("p", "col", "width"), moderngl.LINES)
        self.fbo.depth_mask = True

    def drones(self, pos: np.ndarray, yaw: np.ndarray, colors: np.ndarray, scale: np.ndarray) -> None:
        if not len(pos):
            return
        data = np.column_stack([pos, yaw, colors, scale]).astype(np.float32)
        inst = self.ctx.buffer(data.tobytes())
        vao = self.ctx.vertex_array(self.drone_prog, [
            (self.drone_vbo, "3f 3f 1f", "p", "n", "part"), (inst, "3f 1f 3f 1f/i", "at", "yaw", "col", "scale")])
        vao.render(instances=len(pos))
        vao.release()
        inst.release()

    def marks(self, pos: np.ndarray, colors: np.ndarray, radius_px, kind: float, on_top: bool = False) -> None:
        """Screen-space discs, rings or glows of a radius in output pixels."""
        if not len(pos):
            return
        n = len(pos)
        data = np.column_stack([pos, colors, np.broadcast_to(np.asarray(radius_px, float) * self.ss, n), np.full(n, kind)])
        self.fbo.depth_mask = False
        if on_top:
            self.ctx.disable(moderngl.DEPTH_TEST)
        self._draw(self.mark_prog, data, "3f 4f 1f 1f", ("p", "col", "radius", "kind"), moderngl.POINTS)
        self.ctx.enable(moderngl.DEPTH_TEST)
        self.fbo.depth_mask = True

    def end(self) -> np.ndarray:
        """(height, width, 3) uint8."""
        ctx = self.ctx
        ctx.copy_framebuffer(self.resolved_fbo, self.fbo)
        self.out.use()
        ctx.disable(moderngl.DEPTH_TEST | moderngl.BLEND)
        self.resolved.use(0)
        self.down_vao.render(moderngl.TRIANGLES, vertices=3)
        return np.frombuffer(self.out.read(components=3, alignment=1), np.uint8).reshape(self.height, self.width, 3)[::-1]


# ---- the daylight film: overlay on Isaac Sim's picture of the city

_BACK_VS = """#version 430
out vec2 u; void main(){ u = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.0; gl_Position = vec4(u * 2.0 - 1.0, 0, 1); }"""
# the picture is pushed away by a little more than its depth error, so that rings on pads and roofs do not flicker
_BACK_FS = """#version 430
out vec4 c; uniform sampler2D rgb; uniform sampler2D dist; uniform float near; uniform float far;
void main(){
  ivec2 q = ivec2(gl_FragCoord.xy); q.y = textureSize(rgb, 0).y - 1 - q.y;
  c = vec4(texelFetch(rgb, q, 0).rgb, 1);
  float d = texelFetch(dist, q, 0).r; d = clamp(d + 0.5 + 0.0007 * d, near, far);
  gl_FragDepth = far * (d - near) / (d * (far - near));
}"""
_MESH_VS = """#version 430
in vec3 p; in vec3 n; in vec3 base; in float accent; in vec3 at; in float yaw; in vec3 col; in float scale;
uniform mat4 vp; out vec3 nn; out vec3 albedo;
void main(){
  float s = sin(yaw), c = cos(yaw); mat3 r = mat3(c, s, 0, -s, c, 0, 0, 0, 1);
  nn = r * n; albedo = mix(base, col, accent);
  gl_Position = vp * vec4(at + r * p * scale, 1);
}"""
_MESH_FS = """#version 430
in vec3 nn; in vec3 albedo; out vec4 c; uniform vec3 sun;
void main(){
  vec3 n = normalize(nn);
  vec3 sky = mix(vec3(0.36, 0.34, 0.32), vec3(0.66, 0.72, 0.82), n.z * 0.5 + 0.5);
  c = vec4(albedo * (sky + vec3(0.52, 0.49, 0.43) * max(dot(n, sun), 0.0)), 1);
}"""
_ROTOR_VS = """#version 430
in vec3 p; in vec2 rim; in vec3 at; in float yaw; in vec3 col; in float scale;
uniform mat4 vp; out vec2 q; out vec3 k;
void main(){
  float s = sin(yaw), c = cos(yaw); mat3 r = mat3(c, s, 0, -s, c, 0, 0, 0, 1);
  q = rim; k = col; gl_Position = vp * vec4(at + r * p * scale, 1);
}"""
_ROTOR_FS = """#version 430
in vec2 q; in vec3 k; out vec4 c;
void main(){
  float r = length(q), a = atan(q.y, q.x);
  if (r > 1.0) discard;
  float blur = 0.22 + 0.20 * pow(abs(cos(a - 0.9 * r)), 6.0);
  float rim = smoothstep(0.84, 0.93, r);
  c = vec4(mix(mix(vec3(1.0), k, 0.6), k, rim), mix(blur + 0.12, 0.95, rim));
}"""
_BLOB_VS = """#version 430
in vec2 corner; in vec3 at; in float radius; in float strength; uniform mat4 vp; out vec2 q; out float k;
void main(){ q = corner * 1.25; k = strength; gl_Position = vp * vec4(at + vec3(q * radius, 0), 1); }"""
# an opaque core inside a fading ring
_BLOB_FS = """#version 430
in vec2 q; in float k; out vec4 c;
void main(){
  float d = length(q);
  float a = d < 0.55 ? 1.0 - 0.45 * d : 0.75 * (1.25 - d) / 0.7;
  if (a <= 0.0) discard;
  c = vec4(0, 0, 0, a * k);
}"""
_DOT_VS = """#version 430
in vec3 p; in vec4 col; in float radius; uniform mat4 vp; uniform vec3 eye; uniform float per_px;
out vec4 k; out float rad;
void main(){
  k = col; rad = radius;
  // towards the eye by the disc's size in metres: the ground under it does not cut it in half
  vec3 q = p + normalize(eye - p) * min(1.5 * radius * per_px * distance(eye, p), 0.5 * distance(eye, p));
  gl_Position = vp * vec4(q, 1); gl_PointSize = 2.0 * radius + 2.0;
}"""
_DOT_FS = """#version 430
in vec4 k; in float rad; out vec4 c; uniform vec3 edge; uniform float edge_px;
void main(){
  float r = length(gl_PointCoord * 2.0 - 1.0) * (rad + 1.0);
  float a = clamp(rad - r + 0.5, 0.0, 1.0);
  if (a <= 0.0) discard;
  c = vec4(mix(k.rgb, edge, clamp(r - (rad - edge_px) + 0.5, 0.0, 1.0)), k.a * a);
}"""
_TUBE_VS = """#version 430
in vec3 p; in vec2 off; in float side; in float half_px; in vec4 col;
uniform mat4 vp; uniform vec3 eye; uniform vec2 size; uniform float per_px;
out vec4 k; noperspective out float s; noperspective out float hw;
void main(){
  k = col; s = side; hw = half_px;
  vec3 q = p + normalize(eye - p) * min(1.5 * half_px * per_px * distance(eye, p), 0.5 * distance(eye, p));
  gl_Position = vp * vec4(q, 1);
  gl_Position.xy += off * 2.0 / size * gl_Position.w;
}"""
_TUBE_FS = """#version 430
in vec4 k; noperspective in float s; noperspective in float hw; out vec4 c;
void main(){
  float inside = hw - abs(s) * hw;                      // pixels from the outer border
  float halo = 1.6, line = clamp(hw * 0.22, 1.8, 3.5);
  if (inside < halo) c = vec4(1, 1, 1, 0.9 * k.a);
  else if (inside < halo + line) c = vec4(k.rgb, k.a);
  else c = vec4(mix(k.rgb, vec3(1), 0.30 * (1.0 - abs(s))), 0.55 * k.a);
}"""
_WALL_VS = """#version 430
in vec3 p; in vec4 col; in vec2 uv; uniform mat4 vp; out vec4 k; out vec2 w;
void main(){ k = col; w = uv; gl_Position = vp * vec4(p, 1); }"""
# hatched walls, denser at the ground; uv is (stripe number, height 0..1)
_WALL_FS = """#version 430
in vec4 k; in vec2 w; out vec4 c;
void main(){
  float t = fract(w.x), aa = fwidth(w.x);
  float stripe = smoothstep(0.0, aa, t) * smoothstep(0.42 + aa, 0.42, t);
  c = vec4(k.rgb, k.a * (0.45 + 1.1 * stripe) * (1.0 - 0.65 * w.y));
}"""


def _box(out: list, center, half, color, accent=0.0, yaw=0.0) -> None:
    """Triangles (position, normal, colour, accent) of a box turned by `yaw` about its own middle."""
    c, s = math.cos(yaw), math.sin(yaw)
    cx, cy, cz = center
    h = np.asarray(half, float)
    for axis in range(3):
        u, v = np.eye(3)[(axis + 1) % 3], np.eye(3)[(axis + 2) % 3]
        for sign in (-1.0, 1.0):
            n = np.eye(3)[axis] * sign
            for a, b in ((-1, -1), (1, -1), (1, 1), (-1, -1), (1, 1), (-1, 1)):
                q = (n + a * u + b * v) * h
                out.append((cx + c * q[0] - s * q[1], cy + s * q[0] + c * q[1], cz + q[2],
                            c * n[0] - s * n[1], s * n[0] + c * n[1], n[2], *color, accent))


def _discs(hubs, radius: float, z: float, n: int = 24) -> np.ndarray:
    """(N, 5): position and the offset from the hub in radii."""
    a = np.linspace(0, 2 * math.pi, n + 1)
    ring = np.column_stack([np.cos(a), np.sin(a)])
    out = []
    for hx, hy in hubs:
        for p, q in zip(ring, ring[1:]):
            out += [(hx, hy, z, 0.0, 0.0), (hx + radius * p[0], hy + radius * p[1], z, *p),
                    (hx + radius * q[0], hy + radius * q[1], z, *q)]
    return np.array(out, dtype=np.float32)


_WHITE_PAINT, _DARK, _CARDBOARD, _GREY = (0.93, 0.94, 0.95), (0.13, 0.15, 0.18), (0.66, 0.47, 0.27), (0.45, 0.48, 0.52)


def small_mesh() -> tuple[np.ndarray, np.ndarray]:
    """(body, rotors) of the delivery quadcopter, 2.6 m over the rotors, nose to +x, a parcel under it."""
    out: list = []
    _box(out, (0, 0, 0.02), (0.38, 0.27, 0.13), _WHITE_PAINT)
    _box(out, (0.02, 0, 0.17), (0.26, 0.17, 0.04), _WHITE_PAINT, accent=1.0)
    _box(out, (0.41, 0, 0.02), (0.05, 0.12, 0.07), _DARK)
    hubs = [(0.66 * sx, 0.66 * sy) for sx in (-1, 1) for sy in (-1, 1)]
    for yaw in (0.25 * math.pi, 0.75 * math.pi):
        _box(out, (0, 0, 0.04), (0.93, 0.055, 0.045), _DARK, yaw=yaw)
    for hx, hy in hubs:
        _box(out, (hx, hy, 0.09), (0.085, 0.085, 0.08), _WHITE_PAINT, accent=1.0, yaw=0.25 * math.pi)
    for y in (-0.27, 0.27):
        _box(out, (0, y, -0.30), (0.035, 0.035, 0.22), _DARK)
        _box(out, (0, y, -0.52), (0.30, 0.035, 0.025), _DARK)
    _box(out, (0, 0, -0.29), (0.25, 0.21, 0.17), _CARDBOARD)
    _box(out, (0, 0, -0.29), (0.256, 0.045, 0.176), (0.85, 0.72, 0.50))
    return np.array(out, dtype=np.float32), _discs(hubs, 0.55, 0.21)


def big_mesh() -> tuple[np.ndarray, np.ndarray]:
    """(body, rotors) of the cargo drone, 5.6 m long, eight rotors, a cargo pod under the fuselage."""
    out: list = []
    _box(out, (-0.1, 0, 0.05), (1.75, 0.46, 0.30), _WHITE_PAINT)
    _box(out, (1.85, 0, 0.00), (0.22, 0.34, 0.22), _WHITE_PAINT)
    _box(out, (2.13, 0, -0.03), (0.08, 0.22, 0.13), _DARK)
    _box(out, (-0.2, 0, 0.39), (1.35, 0.34, 0.05), _WHITE_PAINT, accent=1.0)
    _box(out, (-2.05, 0, 0.45), (0.22, 0.05, 0.42), _WHITE_PAINT, accent=1.0)
    _box(out, (-0.1, 0, -0.56), (1.20, 0.52, 0.32), _GREY)
    _box(out, (-0.1, 0, -0.56), (1.22, 0.54, 0.09), _GREY, accent=1.0)
    hubs = [(x, y) for x in (-2.0, -0.68, 0.68, 2.0) for y in (-1.45, 1.45)]
    for x in (-1.34, 1.34):
        _box(out, (x, 0, 0.12), (0.10, 1.45, 0.06), _DARK)
    for y in (-1.45, 1.45):
        _box(out, (0, y, 0.12), (2.08, 0.09, 0.07), _DARK)
        _box(out, (0, y * 0.55, -1.12), (1.15, 0.05, 0.04), _DARK)
        for x in (-0.85, 0.85):
            _box(out, (x, y * 0.55, -0.72), (0.045, 0.045, 0.40), _DARK)
    for hx, hy in hubs:
        _box(out, (hx, hy, 0.22), (0.11, 0.11, 0.10), _WHITE_PAINT, accent=1.0)
    return np.array(out, dtype=np.float32), _discs(hubs, 0.63, 0.37)


def _per_item(value, n: int, width: int) -> np.ndarray:
    """One value or one per item -> (n, width)."""
    a = np.asarray(value, dtype=np.float32)
    if a.ndim < 2 and width == 1:
        a = a.reshape(-1, 1)
    return np.broadcast_to(a, (n, width))


def _rgba(color, alpha, n: int) -> np.ndarray:
    return np.concatenate([_per_item(color, n, 3), _per_item(alpha, n, 1)], axis=1)


class CityView(Renderer):
    """Overlay on a daylight picture of the city, hidden where the picture's depth is nearer.

    Positions are grid metres, colours rgb floats 0..1, widths and radii in pixels are output pixels.
    `begin`, the drawing calls, `end`. Draw claims (`area`, `voxels`, `tube`) before `drones` and `dots`: they leave no
    depth, so the drones stay on top of their own routes.
    """

    def __init__(self, ctx: moderngl.Context, width: int, height: int) -> None:
        super().__init__(ctx, np.zeros((1, 1, 1), bool), (1.0, 1.0, 1.0), width, height, ss=1)
        program = lambda vs, fs: ctx.program(vertex_shader=vs, fragment_shader=fs)
        self.back_prog = program(_BACK_VS, _BACK_FS)
        self.back_prog["rgb"].value, self.back_prog["dist"].value = 1, 2
        self.back_vao = ctx.vertex_array(self.back_prog, [])
        self.rgb_tex = ctx.texture((width, height), 3, alignment=1)
        self.dist_tex = ctx.texture((width, height), 1, alignment=1, dtype="f4")
        for tex in (self.rgb_tex, self.dist_tex):
            tex.filter = moderngl.NEAREST, moderngl.NEAREST
        self.mesh_prog = program(_MESH_VS, _MESH_FS)
        self.mesh_prog["sun"].value = tuple(DAY_SUN)
        self.rotor_prog = program(_ROTOR_VS, _ROTOR_FS)
        self.dot_prog = program(_DOT_VS, _DOT_FS)
        self.blob_prog = program(_BLOB_VS, _BLOB_FS)
        self.corners = ctx.buffer(np.array(((-1, -1), (1, -1), (-1, 1), (1, 1)), np.float32).tobytes())
        self.tube_prog = program(_TUBE_VS, _TUBE_FS)
        self.wall_prog = program(_WALL_VS, _WALL_FS)
        self.meshes = []
        for body, rotors in (small_mesh(), big_mesh()):
            self.meshes.append((ctx.buffer(body.tobytes()), ctx.buffer(rotors.tobytes())))

    def begin(self, cam: Camera, rgb: np.ndarray, depth: np.ndarray) -> None:
        """`rgb` uint8 (H, W, 3); `depth` float32 (H, W), metres along the view axis, 1e6 for the sky."""
        ctx = self.ctx
        self.cam = cam
        # near and far follow the camera, from 100 m off a drone to 14 km above the city
        distance = float(np.linalg.norm(cam.target - cam.eye))
        self.near, far = max(0.02 * distance, 0.5), 20.0 * distance + 40_000.0
        self.mvp = cam.matrix(self.width / self.height, self.near, far)
        self.depth = depth
        self.fbo.use()
        self.fbo.clear(0, 0, 0, 1, depth=1.0)
        self.rgb_tex.write(np.ascontiguousarray(rgb))
        self.dist_tex.write(np.ascontiguousarray(depth, dtype=np.float32))
        self.rgb_tex.use(1)
        self.dist_tex.use(2)
        self.back_prog["near"].value, self.back_prog["far"].value = self.near, far
        ctx.disable(moderngl.BLEND)
        ctx.enable(moderngl.DEPTH_TEST | moderngl.PROGRAM_POINT_SIZE)
        ctx.depth_func = "<="
        self.back_vao.render(moderngl.TRIANGLES, vertices=3)
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        vp = self.mvp.T.astype("f4").tobytes()
        for prog in (self.face_prog, self.line_prog, self.mark_prog, self.mesh_prog, self.rotor_prog,
                     self.dot_prog, self.tube_prog, self.wall_prog, self.blob_prog):
            prog["vp"].write(vp)
        self.line_prog["px"].value = self.width / 2, self.height / 2
        # metres that one output pixel covers per metre of distance
        self.per_px = 2.0 * math.tan(math.radians(cam.fov) / 2.0) / self.height
        for prog in (self.dot_prog, self.tube_prog):
            prog["eye"].value = tuple(cam.eye)
            prog["per_px"].value = self.per_px
        self.tube_prog["size"].value = self.width, self.height

    def project(self, points) -> tuple[np.ndarray, np.ndarray]:
        """Points (N, 3) -> output pixels (N, 2) and whether each is in the picture and not behind a building."""
        p = np.asarray(points, float).reshape(-1, 3)
        clip = p @ self.mvp[:, :3].T + self.mvp[:, 3]
        w = clip[:, 3]
        front = w > self.near
        ndc = clip[:, :2] / np.where(front, w, 1.0)[:, None]
        xy = np.column_stack([(ndc[:, 0] + 1) / 2 * self.width, (1 - ndc[:, 1]) / 2 * self.height])
        seen = front & (np.abs(ndc) <= 1).all(axis=1)
        ix = np.clip(xy[:, 0].astype(int), 0, self.width - 1)
        iy = np.clip(xy[:, 1].astype(int), 0, self.height - 1)
        d = self.depth[iy, ix]
        return xy, seen & (w <= d + 1.0 + 0.002 * d)

    # ---- drones and dots
    def drones(self, pos, yaw, colors, scale=1.0, kind=SMALL, shadow_z=None) -> None:
        """`kind` SMALL (quadcopter with a parcel) or BIG (eight-rotor cargo drone), one or one per drone, as `scale`.
        `colors` paints the class stripes. `yaw` in radians from +x (east). `shadow_z`: height of the ground or roof
        under each drone; a soft shadow is drawn there while the drone is low."""
        pos = np.asarray(pos, np.float32).reshape(-1, 3)
        n = len(pos)
        if not n:
            return
        data = np.concatenate([pos, _per_item(yaw, n, 1), _per_item(colors, n, 3), _per_item(scale, n, 1)],
                              axis=1).astype(np.float32)
        kind = np.broadcast_to(np.asarray(kind), n)
        if shadow_z is not None:
            self._shadow(pos, data[:, 7] * np.where(kind == BIG, 2.8, 1.2), np.broadcast_to(shadow_z, n))
        groups = [(mesh, data[kind == k]) for k, mesh in enumerate(self.meshes) if (kind == k).any()]
        for (body, _), rows in groups:
            self._instances(self.mesh_prog, body, "3f 3f 3f 1f", ("p", "n", "base", "accent"), rows)
        self.fbo.depth_mask = False
        for (_, rotors), rows in groups:
            self._instances(self.rotor_prog, rotors, "3f 2f", ("p", "rim"), rows)
        self.fbo.depth_mask = True

    def _instances(self, prog, mesh, layout, names, rows) -> None:
        inst = self.ctx.buffer(np.ascontiguousarray(rows).tobytes())
        vao = self.ctx.vertex_array(prog, [(mesh, layout, *names), (inst, "3f 1f 3f 1f/i", "at", "yaw", "col", "scale")])
        vao.render(instances=len(rows))
        vao.release()
        inst.release()

    def _shadow(self, pos, radius, floor) -> None:
        height = pos[:, 2] - floor
        low = (height > -0.5) & (height < 14.0 * radius)
        if not low.any():
            return
        r, h = radius[low], np.maximum(height[low], 0.0)
        data = np.column_stack([pos[low, :2], floor[low] + 0.05, r + 0.05 * h, 0.38 * (1.0 - h / (14.0 * r))])
        inst = self.ctx.buffer(data.astype(np.float32).tobytes())
        vao = self.ctx.vertex_array(self.blob_prog, [(self.corners, "2f", "corner"),
                                                     (inst, "3f 1f 1f/i", "at", "radius", "strength")])
        self.fbo.depth_mask = False
        vao.render(moderngl.TRIANGLE_STRIP, instances=len(data))
        self.fbo.depth_mask = True
        vao.release()
        inst.release()

    def dots(self, pos, colors, radius_px=5.0, outline="dark", alpha=1.0, on_top: bool = False) -> None:
        """Flat discs with an outline: "dark", "white", an rgb triple or None. `radius_px`, `colors`, `alpha`: one or
        one per dot."""
        pos = np.asarray(pos, np.float32).reshape(-1, 3)
        n = len(pos)
        if not n:
            return
        radius = _per_item(radius_px, n, 1)
        data = np.concatenate([pos, _rgba(colors, alpha, n), radius], axis=1)
        edge = {"dark": (0.06, 0.08, 0.12), "white": (1.0, 1.0, 1.0), None: (0.0, 0.0, 0.0)}.get(outline, outline) \
            if outline is None or isinstance(outline, str) else outline
        self.dot_prog["edge"].value = tuple(edge)
        self.dot_prog["edge_px"].value = 0.0 if outline is None else float(np.clip(0.3 * radius.mean(), 2.0, 5.0))
        self.fbo.depth_mask = False
        if on_top:
            self.ctx.disable(moderngl.DEPTH_TEST)
        self._draw(self.dot_prog, data, "3f 4f 1f", ("p", "col", "radius"), moderngl.POINTS)
        self.ctx.enable(moderngl.DEPTH_TEST)
        self.fbo.depth_mask = True

    # ---- claims and places
    def tube(self, points, colors, radius_m=None, width_px=None, alpha=1.0, through=0.3) -> None:
        """A claimed route as a ribbon facing the camera: translucent, a solid edge and a white rim. `points` (K, 3)
        or a list of such polylines; `colors` one rgb or one per polyline. Give `radius_m` (true size, never thinner
        than 8 px) or `width_px`. Where a building hides it, it stays visible at `through` of its strength."""
        single = isinstance(points, np.ndarray) and points.ndim == 2
        lines = [points] if single else list(points)
        colors = _rgba(colors, alpha, len(lines))
        out = []
        for line, color in zip(lines, colors):
            p = np.asarray(line, float).reshape(-1, 3)
            for part in self._visible_parts(p):
                out.append(self._ribbon(part, color, radius_m, width_px))
        if not out:
            return
        data = np.concatenate(out)
        self.fbo.depth_mask = False
        if through:
            faint = data.copy()
            faint[:, 10] *= through
            self.ctx.disable(moderngl.DEPTH_TEST)
            self._draw(self.tube_prog, faint, "3f 2f 1f 1f 4f", ("p", "off", "side", "half_px", "col"), moderngl.TRIANGLES)
            self.ctx.enable(moderngl.DEPTH_TEST)
        self._draw(self.tube_prog, data, "3f 2f 1f 1f 4f", ("p", "off", "side", "half_px", "col"), moderngl.TRIANGLES)
        self.fbo.depth_mask = True

    def _visible_parts(self, p: np.ndarray) -> list[np.ndarray]:
        """The polyline cut at the near plane."""
        if len(p) < 2:
            return []
        w = p @ self.mvp[3, :3] + self.mvp[3, 3] - 2 * self.near
        if (w > 0).all():
            return [p]
        parts, part = [], [p[0]] if w[0] > 0 else []
        for a, b, wa, wb in zip(p, p[1:], w, w[1:]):
            if (wa > 0) != (wb > 0):
                part.append(a + (b - a) * wa / (wa - wb))
                if wa > 0:
                    parts.append(part)
                    part = []
            if wb > 0:
                part.append(b)
        parts.append(part)
        return [np.array(q) for q in parts if len(q) > 1]

    def _ribbon(self, p: np.ndarray, color, radius_m, width_px) -> np.ndarray:
        clip = p @ self.mvp[:, :3].T + self.mvp[:, 3]
        xy = clip[:, :2] / clip[:, 3:] * (self.width / 2, self.height / 2)
        keep = [0]
        for i in range(1, len(p)):                    # a leg seen end on has no direction on the screen
            if np.abs(xy[i] - xy[keep[-1]]).max() > 0.75:
                keep.append(i)
        if len(keep) < 2:
            return np.empty((0, 11), np.float32)
        p, xy = p[keep], xy[keep]
        if width_px is None:
            px = 2 * radius_m / (self.per_px * np.linalg.norm(p - self.cam.eye, axis=1))
            half = np.maximum(px, 8.0) / 2
        else:
            half = np.full(len(p), width_px / 2)
        d = np.diff(xy, axis=0)
        d /= np.linalg.norm(d, axis=1)[:, None]
        normal = np.column_stack([-d[:, 1], d[:, 0]])
        before, after = np.vstack([normal[:1], normal]), np.vstack([normal, normal[-1:]])
        mitre = before + after
        length = np.linalg.norm(mitre, axis=1)
        mitre = np.where(length[:, None] > 0.2, mitre / np.maximum(length, 0.2)[:, None], after)
        mitre /= np.maximum((mitre * after).sum(axis=1), 0.45)[:, None]
        half = half + 0.8
        off = mitre * half[:, None]
        rows = np.empty((len(p), 2, 11), np.float32)
        rows[:, :, :3] = p[:, None]
        rows[:, 0, 3:5], rows[:, 1, 3:5] = off, -off
        rows[:, :, 5] = (1.0, -1.0)
        rows[:, :, 6] = half[:, None]
        rows[:, :, 7:] = color
        a, b = rows[:-1], rows[1:]
        return np.stack([a[:, 0], a[:, 1], b[:, 1], a[:, 0], b[:, 1], b[:, 0]], axis=1).reshape(-1, 11)

    def voxels(self, boxes, color, alpha=0.22, edge_px=1.2) -> None:
        """Claimed voxels: boxes (N, 6) x0, y0, z0, x1, y1, z1 in metres. `color`, `alpha`: one or one per box."""
        b = np.asarray(boxes, np.float32).reshape(-1, 6)
        n = len(b)
        if not n:
            return
        lo, size = b[:, None, None, :3], (b[:, 3:] - b[:, :3])[:, None, None]
        normals = np.array([s[0] for s in _SIDES], np.float32)
        quads = lo + size * np.array([s[1] for s in _SIDES], np.float32)[None]
        rgba = _rgba(color, alpha, n)
        shade = np.array((0.80, 0.88, 0.74, 0.94, 1.0, 0.6), np.float32)          # a box reads as a box
        face = np.repeat(rgba[:, None], 6, axis=1)
        face[:, :, :3] *= shade[None, :, None]
        self.faces(quads.reshape(-1, 4, 3), np.tile(normals, (n, 1)), face.reshape(-1, 4))
        if edge_px:
            top, bottom = quads[:, 4], quads[:, 5]
            segments = np.concatenate([np.stack([top, np.roll(top, -1, axis=1)], axis=2),
                                       np.stack([bottom, np.roll(bottom, -1, axis=1)], axis=2),
                                       np.stack([bottom, top], axis=2)], axis=1).astype(np.float32)
            edge = rgba.copy()
            edge[:, 3] = np.minimum(edge[:, 3] * 3.2, 1.0)
            self.lines(segments.reshape(-1, 2, 3), np.repeat(edge, 12, axis=0), edge_px)

    def ring(self, centers, radius_m, color, width_px=3.0, alpha=1.0, fill_alpha=0.0, segments=48) -> None:
        """Flat rings around `centers` (N, 3), optionally filled."""
        c = np.asarray(centers, np.float32).reshape(-1, 3)
        n = len(c)
        if not n:
            return
        a = np.linspace(0, 2 * math.pi, segments + 1)
        rim = np.column_stack([np.cos(a), np.sin(a), np.zeros(segments + 1)]).astype(np.float32)
        p = c[:, None] + _per_item(radius_m, n, 1)[:, None] * rim[None]
        if fill_alpha:
            tri = np.empty((n, segments, 3, 7), np.float32)
            tri[..., 0, :3], tri[..., 1, :3], tri[..., 2, :3] = c[:, None], p[:, :-1], p[:, 1:]
            tri[..., 3:] = _rgba(color, fill_alpha, n)[:, None, None]
            self.fbo.depth_mask = False
            self._draw(self.face_prog, tri.reshape(-1, 7), "3f 4f", ("p", "col"), moderngl.TRIANGLES)
            self.fbo.depth_mask = True
        seg = np.stack([p[:, :-1], p[:, 1:]], axis=2).reshape(-1, 2, 3)
        self.lines(seg, np.repeat(_rgba(color, alpha, n), segments, axis=0), width_px)

    def column(self, centers, radius_m, height_m, color, alpha=0.45, segments=32) -> None:
        """A light column that fades upward over each of `centers` (N, 3): where to look."""
        c = np.asarray(centers, np.float32).reshape(-1, 3)
        n = len(c)
        if not n:
            return
        a = np.linspace(0, 2 * math.pi, segments + 1)
        rim = np.column_stack([np.cos(a), np.sin(a), np.zeros(segments + 1)]).astype(np.float32)
        base = c[:, None] + _per_item(radius_m, n, 1)[:, None] * rim[None]
        top = base + _per_item(height_m, n, 1)[:, None] * (0, 0, 1)
        v = np.stack([base[:, :-1], base[:, 1:], top[:, 1:], base[:, :-1], top[:, 1:], top[:, :-1]], axis=2)
        data = np.empty((n, segments, 6, 7), np.float32)
        data[..., :3] = v
        data[..., 3:] = _rgba(color, alpha, n)[:, None, None]
        data[:, :, (2, 4, 5), 6] = 0.0
        self.fbo.depth_mask = False
        self._draw(self.face_prog, data.reshape(-1, 7), "3f 4f", ("p", "col"), moderngl.TRIANGLES)
        self.fbo.depth_mask = True

    def area(self, box, color, alpha=0.34, width_px=5.0, through=0.45) -> None:
        """A wind cell (x0, y0, z0, x1, y1, z1 in metres): hatched translucent walls, a faint lid and its edges. Where
        buildings hide walls and edges, they stay visible at `through` of their strength."""
        x0, y0, z0, x1, y1, z1 = (float(v) for v in box)
        ground = np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], np.float32)
        low = np.column_stack([ground, np.full(4, z0, np.float32)])
        high = np.column_stack([ground, np.full(4, z1, np.float32)])
        period = ((x1 - x0) + (y1 - y0)) / 36.0
        rgba = _rgba(color, alpha, 1)[0]
        walls, run = [], 0.0
        for i in range(4):
            j = (i + 1) % 4
            length = float(np.linalg.norm(ground[j] - ground[i]))
            u0, u1 = run / period, (run + length) / period
            run += length
            lean = (z1 - z0) / period                       # stripes at 45 degrees
            corners = [(low[i], u0, 0), (low[j], u1, 0), (high[j], u1 + lean, 1), (high[i], u0 + lean, 1)]
            walls += [(*corners[k][0], *rgba, *corners[k][1:]) for k in (0, 1, 2, 0, 2, 3)]
        data = np.array(walls, np.float32)
        ring = np.stack([low, np.roll(low, -1, axis=0)], axis=1)
        top = np.stack([high, np.roll(high, -1, axis=0)], axis=1)
        edges = np.concatenate([ring, top, np.stack([low, high], axis=1)])
        self.fbo.depth_mask = False
        if through:
            faint = data.copy()
            faint[:, 6] *= through
            self.ctx.disable(moderngl.DEPTH_TEST)
            self._draw(self.wall_prog, faint, "3f 4f 2f", ("p", "col", "uv"), moderngl.TRIANGLES)
            self.lines(edges, _rgba(color, through, len(edges)), width_px)
            self.ctx.enable(moderngl.DEPTH_TEST)
        self.fbo.depth_mask = False
        self._draw(self.wall_prog, data, "3f 4f 2f", ("p", "col", "uv"), moderngl.TRIANGLES)
        self.fbo.depth_mask = True
        self.faces(high[None], np.array([(0.0, 0.0, 1.0)]), _rgba(color, 0.35 * alpha, 1))
        self.lines(edges, _rgba(color, 1.0, len(edges)), width_px)
