"""The demo video in our NYC city. The city and the drones are rendered by Isaac Sim (RTX); claims, trails, rings and
text are drawn over that picture with its own depth, so that a building in front hides them.

    uv run --with moderngl==5.12.0 python -m tools.demo_video.nyc plan                                   # cameras and drones of every frame
    tools/isaac.sh -m tools.demo_video.kit_frames out/nyc-demo/plan.npz ...       # Isaac Sim: picture and depth per frame
    uv run --with moderngl==5.12.0 python -m tools.demo_video.nyc video [--still 20 84]

See docs/spatialos/demo-video.md.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import moderngl
import numpy as np
from PIL import Image

from tools.demo_video import render
from tools.demo_video.data import report_table
from tools.demo_video.gl import Camera, Renderer, gpu_context
from tools.demo_video.hud import AMBER, CYAN, DIM, RED, WHITE
from tools.demo_video.render import C_AMBER, C_DRONE, C_RED, FPS, H, REPO, W, Film, smooth, tube_color

FOV = 26.0
NEAR, FAR = 50.0, 8000.0                      # of gl.Camera
DEPTH_UNIT = 0.125                            # metres per count of the stored depth
OUT = REPO / "out/nyc-demo"
# Isaac Sim draws one prototype per colour: the drones' colours are rounded to this list
HUES = 24
PALETTE = np.array([C_DRONE, C_RED, C_AMBER] + [0.45 * C_DRONE + 0.55 * tube_color(k) for k in range(HUES)])


def color_index(colors: np.ndarray) -> np.ndarray:
    return ((colors[:, None] - PALETTE[None]) ** 2).sum(axis=2).argmin(axis=1)


class Plan:
    """Stands in for the renderer and keeps what Isaac Sim has to draw: the camera and the drones of each picture."""

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self.shot = 0
        self.shots: dict[int, list] = {}

    def begin(self, cam: Camera) -> None:
        self.shots[self.shot] = [cam.eye, cam.target, np.empty((0, 6), np.float32)]
        self.shot += 1

    def drones(self, pos, yaw, colors, scale) -> None:
        self.shots[self.shot - 1][2] = np.column_stack([pos, yaw, scale, color_index(colors)]).astype(np.float32)

    def faces(self, *a) -> None: ...
    def lines(self, *a) -> None: ...
    def marks(self, *a) -> None: ...

    def end(self) -> np.ndarray:
        return np.zeros((self.height, self.width, 3), np.uint8)


_BACK_VS = "#version 430\nout vec2 u; void main(){ u = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.0; gl_Position = vec4(u * 2.0 - 1.0, 0, 1); }"
_BACK_FS = """#version 430
in vec2 u; out vec4 c; uniform sampler2D rgb; uniform sampler2D dist; uniform float near; uniform float far;
void main(){
  vec2 q = vec2(u.x, 1.0 - u.y); c = vec4(texture(rgb, q).rgb, 1);
  float d = clamp(texelFetch(dist, ivec2(q * textureSize(dist, 0)), 0).r + 1.0, near, far);     // 1 m: pad rings lie on the ground
  gl_FragDepth = far * (d - near) / (d * (far - near));
}"""


class Composite(Renderer):
    """The renderer of the film with Isaac Sim's picture and depth in the place of its own city and drones."""

    def __init__(self, ctx, folder: Path, width: int, height: int) -> None:
        super().__init__(ctx, np.zeros((1, 1, 1), bool), (1.0, 1.0, 1.0), width, height)
        self.folder, self.shot = folder, 0            # `shot`: number of the next picture, set by the film
        self.back = ctx.program(vertex_shader=_BACK_VS, fragment_shader=_BACK_FS)
        self.back["rgb"].value, self.back["dist"].value = 1, 2
        self.back["near"].value, self.back["far"].value = NEAR, FAR
        self.back_vao = ctx.vertex_array(self.back, [])
        self.rgb_tex = ctx.texture((width, height), 3, alignment=1)
        self.dist_tex = ctx.texture((width, height), 1, alignment=1, dtype="f4")
        self.dist_tex.filter = moderngl.NEAREST, moderngl.NEAREST

    def begin(self, cam: Camera) -> None:
        super().begin(cam)
        rgb, depth = read_picture(self.folder, self.width, self.height, self.shot)
        self.shot += 1
        self.rgb_tex.write(rgb.tobytes())
        self.dist_tex.write(depth.tobytes())
        self.rgb_tex.use(1)
        self.dist_tex.use(2)
        self.ctx.disable(moderngl.BLEND)
        self.fbo.clear(0, 0, 0, 1, depth=1.0)
        self.ctx.depth_func = "<="
        self.back_vao.render(moderngl.TRIANGLES, vertices=3)
        self.ctx.enable(moderngl.BLEND)

    def drones(self, *a) -> None:
        """Already in the picture."""


def picture_path(folder: Path, width: int, shot: int) -> Path:
    return folder / ("full" if width == W else "half") / f"{shot:05d}.raw"


def read_picture(folder: Path, width: int, height: int, shot: int) -> tuple[np.ndarray, np.ndarray]:
    raw = np.fromfile(picture_path(folder, width, shot), np.uint8)
    n = width * height
    depth = raw[3 * n:].view(np.uint16).reshape(height, width) * np.float32(DEPTH_UNIT)
    return raw[:3 * n].reshape(height, width, 3), depth


class NycFilm(Film):
    scenario = "nyc_small_high"
    headline, tagline = "Spatial OS in New York", "drones share Midtown airspace through claims"
    title_light = 0.55
    play_from = 690.0                             # most collisions happen in the pad columns; the first 90 s have few
    fault_run = "nyc_small_high_D_lost_link_1"
    fault_window = (936.0, 988.0)

    def __init__(self, traces: Path, runs: Path, pictures: Path | None) -> None:
        self.pictures = pictures                      # None: plan only
        super().__init__(traces, runs)
        lengths = {name: length for name, length, _ in self.scenes}
        names = list(lengths)
        self.side_starts = round(sum(lengths[n] for n in names[:names.index("side")]) * FPS)

    def renderers(self) -> list:
        if self.pictures is None:
            return [Plan(w, H) for w in (W, W // 2)]
        ctx = gpu_context(render.GPU)
        return [Composite(ctx, self.pictures, w, H) for w in (W, W // 2)]

    def frame(self, time_s: float) -> np.ndarray:
        """Whole pictures are numbered by video frame, the halves of the side-by-side scene 2 k and 2 k + 1."""
        n = round(time_s * FPS)
        self.full["d"].r.shot, self.half["d"].r.shot = n, 2 * (n - self.side_starts)
        return super().frame(time_s)

    # ---- cameras: no picture shift, Isaac Sim's camera has none
    def cam_title(self, s: float) -> Camera:
        return Camera((500, 500, 190), -118 + 1.5 * s, 17, 2500, W / H, FOV)

    def cam_city(self, w: float) -> Camera:
        return Camera((570, 440, 235), -118 + 40 * w, 25 + 9 * w, 2850, W / H, FOV)

    def camera(self, s: float) -> Camera:
        return Camera((500, 450, 225), -68.0 + 0.45 * s, 36.0, 2700.0, W / H, FOV)

    def cam_side(self, s: float) -> Camera:
        return Camera((500, 470, 190), -68.0 + 0.45 * s, 42.0, 4300.0, (W // 2) / H, FOV)

    def cam_fault(self, s: float, t: float) -> Camera:
        """From the park, looking south: the lost drone stops in front of the towers."""
        w = smooth((t - self.lost_at - 17) / 14)
        x, y, z = self.f.position(self.lost_fid, self.lost_at + 24.0)      # where it has come to rest
        return Camera((x + 90 * w, y - 170 * w, z + 60 + 90 * w), 62 + 0.4 * s, 25 + 5 * w, 1350 + 850 * w, W / H, FOV)

    # ---- numbers
    def read_numbers(self, runs: Path) -> dict:
        return run_numbers(runs, self.scenario) | (report_numbers() if self.pictures else {})

    def end_cells(self) -> tuple:
        n = self.n
        share = " / ".join(f"{n[k + '_given_up_pct']:.0f}" for k in SCALES)
        return (
            ("Intrusions, 4 × 4 km, over the roofs", [(f"{n['B_intrusions']:,.0f}", RED), ("→", DIM), (f"{n['D_intrusions']:,.0f}", CYAN)],
             f"without → with claims · airborne {n['B_airborne']:,.0f} → {n['D_airborne']:,.0f}"),
            ("Flights given up with claims", [(f"{share} %", AMBER)], "1 km / 4 km / 10 km, over the roofs"),
            ("Spec layers, 45 to 105 m", [(f"{n['no_route_pct']:.0f} %", AMBER)], "flights with no route between buildings, 4 × 4 km"),
            ("Isaac Sim, 10,000 drones", [(f"{n['fps_10000']:.0f} fps", WHITE)], "1920 × 1080, RTX 3090"),
        )


SCALES = ("nyc_small_high", "nyc_s1k_high", "nyc_s10k_high")


def run_numbers(runs: Path, scenario: str) -> dict:
    """The totals of the two runs with the place they were read from."""
    out = {}
    for c in "BD":
        name = f"{scenario}_{c}_1"
        m = json.loads((runs / name / "metrics.json").read_text())["metrics"]
        for key in ("intrusions", "collisions", "flights_completed", "flights_rejected"):
            out[f"{name}_{key}"] = {"value": m[key], "source": f"runs/nyc/{name}/metrics.json, {key} = {m[key]}"}
    return out


def report_numbers() -> dict:
    """The numbers of the end card with the place they were read from."""
    report = REPO / "docs/spatialos/reports/nyc-runs.md"
    rows = {(r["Condition"], r["Scenario"]): r for r in report_table(report, "Results")}
    number = lambda text: float(text.replace(",", "").rstrip(" %"))
    out: dict = {}

    def add(key, value, source):
        out[key] = {"value": value, "source": source}

    for c in "BD":
        r = rows[c, "nyc_s1k_high"]
        for key, column in (("intrusions", "Intrusions"), ("airborne", "Mean airborne")):
            add(f"{c}_{key}", number(r[column]), f"nyc-runs.md, Results, row {c} nyc_s1k_high, {column} = {r[column]}")
    for s in SCALES:
        r = rows["D", s]
        given, spawned = number(r["Flights given up"]), number(r["Flights spawned"])
        add(f"{s}_given_up_pct", 100.0 * given / spawned,
            f"nyc-runs.md, Results, row D {s}, Flights given up / Flights spawned = {r['Flights given up']} / {r['Flights spawned']}")
    ends = {(r["Scenario"], r["Condition"]): r for r in report_table(REPO / "docs/spatialos/reports/nyc.md", "Flights by how they ended")}
    share = ends["nyc_s1k", "D"]["No route: buildings in every layer"]
    add("no_route_pct", number(share), f"nyc.md, Flights by how they ended, nyc_s1k D, No route = {share}")
    fps = {r["Drones"]: r for r in report_table(REPO / "docs/spatialos/reports/nyc.md", "Frame rate")}["10,000"]["Frames per second"]
    add("fps_10000", number(fps), f"nyc.md, Frame rate, 10,000 drones = {fps}")
    return out


def write_plan(film: NycFilm, out: Path) -> None:
    n = round((film.duration - film.scenes[-1][1]) * FPS)            # the end card shows no city
    for i in range(n):
        film.frame(i / FPS)
        if i % 300 == 0:
            print(f"frame {i}/{n}", flush=True)
    data = {"fov": FOV, "palette": PALETTE, "depth_unit": DEPTH_UNIT}
    for kind, view in (("full", film.full["d"]), ("half", film.half["d"])):
        shots = view.r.shots
        ids = sorted(shots)
        data |= {f"{kind}_size": (view.r.width, view.r.height), f"{kind}_id": ids,
                 f"{kind}_eye": [shots[i][0] for i in ids], f"{kind}_target": [shots[i][1] for i in ids],
                 f"{kind}_off": np.cumsum([0] + [len(shots[i][2]) for i in ids]),
                 f"{kind}_drones": np.concatenate([shots[i][2] for i in ids])}
    np.savez_compressed(out, **data)
    print(out, {k: len(data[f"{k}_id"]) for k in ("full", "half")}, "pictures")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("step", choices=["plan", "video"])
    p.add_argument("--traces", type=Path, default=OUT / "trace")
    p.add_argument("--runs", type=Path, default=REPO / "runs/nyc")
    p.add_argument("--pictures", type=Path, default=OUT / "pictures", help="what kit_frames wrote")
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--still", type=float, nargs="+", help="video times [s]: write png frames instead of the video")
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    film = NycFilm(args.traces, args.runs, args.pictures if args.step == "video" else None)
    if args.step == "plan":
        write_plan(film, args.out / "plan.npz")
        return
    (args.out / "numbers.json").write_text(json.dumps(film.numbers, indent=1, ensure_ascii=False) + "\n")
    if args.still:
        for t in args.still:
            Image.fromarray(film.frame(t)).save(args.out / f"preview_{t:06.2f}.png")
            print(json.dumps(film.log, default=str))
        return
    render.write_video(film, args.out / "spatialos-nyc.mp4")


if __name__ == "__main__":
    main()
