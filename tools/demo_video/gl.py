"""Off-screen 3D renderer (moderngl, EGL): the city, drones, translucent voxels, lines and markers."""
from __future__ import annotations

import math

import moderngl
import numpy as np

SUN = np.array([-0.45, -0.62, 0.95])
SUN = SUN / np.linalg.norm(SUN)
SS = 2                                    # supersampling per axis, on top of 4x MSAA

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


def look_at(eye, target) -> np.ndarray:
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    f = target - eye
    f /= np.linalg.norm(f)
    s = np.cross(f, (0.0, 0.0, 1.0))
    s /= np.linalg.norm(s)
    m = np.eye(4)
    m[0, :3], m[1, :3], m[2, :3] = s, np.cross(s, f), -f
    m[:3, 3] = -m[:3, :3] @ eye
    return m


class Camera:
    """Orbit camera. `shift` moves the picture by a fraction of the half frame (x right, y up)."""

    def __init__(self, target, azimuth, elevation, distance, aspect, fov=26.0, shift=(0.0, 0.0)) -> None:
        self.target = np.asarray(target, float)
        a, e = math.radians(azimuth), math.radians(elevation)
        self.eye = np.asarray(target, float) + distance * np.array(
            [math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
        proj = perspective(fov, aspect, 50.0, 8000.0)
        proj[0, 2], proj[1, 2] = -shift[0], -shift[1]
        self.vp = proj @ look_at(self.eye, target)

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
    def __init__(self, ctx: moderngl.Context, static: np.ndarray, voxel, width: int, height: int) -> None:
        self.ctx = ctx
        self.width, self.height = width, height
        w, h = width * SS, height * SS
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
        self.line_prog["px"].value = self.width * SS / 2, self.height * SS / 2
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
        data[:, :, 7] = width * SS / 2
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
        data = np.column_stack([pos, colors, np.broadcast_to(np.asarray(radius_px, float) * SS, n), np.full(n, kind)])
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
