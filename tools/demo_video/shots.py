"""What a scene of the film is made of: a shot (camera, clock, two drawing functions), and the things drawn in more than
one scene."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from tools.demo_video.camera_path import Pose, between, ease
from tools.demo_video.fleet_data import BIG, FleetTrace
from tools.demo_video.gl import CityView
from tools.demo_video.hud import BLUE, GREEN, ORANGE, REFUSED, VIOLET, WARN, DayHud, rgb01
from tools.demo_video.render import H

TOP = Pose((4300.0, 5000.0, 0.0), 13800.0)          # straight down, the 10 km square fills the height
B, O, G, R, V, A = (rgb01(c) for c in (BLUE, ORANGE, GREEN, REFUSED, VIOLET, WARN))
TIER = np.array([B, O], dtype=np.float32)
PALE = np.array([0.45, 0.50, 0.58], dtype=np.float32)
FAR_M = 2600.0                                      # nearer than this a drone is a model, farther away a dot


@dataclass
class Shot:
    chapter: int                                    # 0 = no tag
    name: str
    seconds: float
    run: str
    pose: Pose
    clock: list[tuple[float, float]]                # (second of the shot, simulation second), linear between
    paint: Callable                                 # paint(film, f): draws into the 3D view
    write: Callable                                 # write(film, f): draws on the HUD
    to: Pose | None = None                          # the camera's one move ends here
    move: tuple[float, float] = (0.0, 0.0)          # seconds of the shot in which it moves
    show_clock: bool = True
    size: float = 1.0                               # of the drone models, against model_scale

    def camera(self, s: float) -> Pose:
        if self.to is None:
            return self.pose
        a, b = self.move
        return between(self.pose, self.to, ease((s - a) / (b - a)))

    def time(self, s: float) -> float:
        return float(np.interp(s, *zip(*self.clock)))

    def speed(self, s: float) -> str:
        for (s0, t0), (s1, t1) in zip(self.clock, self.clock[1:]):
            if s < s1 or (s1, t1) == self.clock[-1]:
                v = (t1 - t0) / (s1 - s0)
                return "paused" if v < 0.05 else f"{v:.0f}×" if v >= 0.75 else f"1/{1 / v:.0f}×"
        return "paused"


@dataclass
class Frame:
    """What `paint` and `write` get."""
    shot: Shot
    s: float                                        # second of the shot
    t: float                                        # simulation time
    tr: FleetTrace
    pose: Pose
    view: CityView
    hud: DayHud | None = None
    shown: dict = field(default_factory=dict)       # the numbers on this frame, for `check`

    def fade(self, start: float, length: float = 0.4, end: float | None = None) -> float:
        a = ease((self.s - start) / length)
        return a if end is None else a * (1.0 - ease((self.s - end) / length))

    @property
    def scale(self) -> float:
        """How many times larger than life the drone models are drawn."""
        return max(self.shot.size * model_scale(self.pose.dist), 1.0)

    @property
    def left(self) -> float:
        return self.shot.seconds - self.s


def number(v) -> str:
    return f"{v:,}"


def clock(t: float) -> str:
    return f"{int(t) // 60}:{int(t) % 60:02d}"


# ---- things drawn in more than one scene ---------------------------------------------------------------------------
def model_scale(dist: float) -> float:
    """How many times larger than life a drone is drawn: about 84 pixels at 400 m, fewer from farther away."""
    pixels = 84.0 * (400.0 / dist) ** 0.6
    return max(pixels * dist * 0.728 / H / 2.2, 1.0)


def paint_stations(f: Frame, alpha: float = 1.0, kinds=(0, 1), radius=(9.0, 5.5), fill=None) -> None:
    """Warehouses and sub-stations as squares seen from above: a dot with a dark outline."""
    st = f.tr.stations
    for kind in kinds:
        rows = st[:, 0] == kind
        color = np.tile(O if kind == 0 else (0.98, 0.98, 1.0), (int(rows.sum()), 1)) if fill is None else fill[rows]
        f.view.dots(st[rows, 1:4], color, radius[kind], outline="dark", alpha=alpha, on_top=True)


def paint_traffic(f: Frame, highlight: dict | None = None, dim: float = 1.0) -> None:
    """Every drone of the run at this moment, off its rack: dots from far, models from near. `highlight`: drone -> rgb."""
    drones, pos, head = f.tr.at(f.t)
    if not len(drones):
        return
    cls = f.tr.cls[drones].astype(int)
    colors = TIER[cls].copy()
    marked = np.zeros(len(drones), bool)
    if highlight:
        marked = np.isin(drones, list(highlight))
        for i in np.nonzero(marked)[0]:
            colors[i] = highlight[int(drones[i])]
    far = f.pose.dist
    if far > FAR_M:
        near = min((14000.0 / far) ** 0.35, 2.0)
        radius = np.where(cls == BIG, 5.6, 3.9) * near * np.where(marked, 1.35, 1.0)
        for few, outline in ((False, None), (True, "white")):      # an outline would drown the thousands of small ones
            i = (marked | (cls == BIG)) == few
            if i.any():
                f.view.dots(pos[i], colors[i], radius[i], outline=outline, alpha=dim)
        return
    f.view.drones(pos + (0.0, 0.0, 0.3 * f.scale), head, colors, f.scale, cls)


def paint_route(f: Frame, claim: int, color, alpha=1.0, width_px=5.0, grow: float = 1.0, radius_m=None) -> None:
    """A claimed route as a tube, its first part `grow` of the length."""
    p = f.tr.route_points(claim)
    if len(p) < 2 or alpha <= 0.0:
        return
    if grow < 1.0:
        leg = np.linalg.norm(np.diff(p, axis=0), axis=1)
        reach = np.concatenate([[0.0], np.cumsum(leg)])
        end = max(grow, 1e-3) * reach[-1]
        n = int(np.searchsorted(reach, end))
        w = (end - reach[n - 1]) / leg[n - 1]
        p = np.concatenate([p[:n], [p[n - 1] + w * (p[n] - p[n - 1])]])
    if radius_m is None:
        f.view.tube([p], np.asarray(color)[None], width_px=width_px, alpha=alpha)
    else:
        f.view.tube([p], np.asarray(color)[None], radius_m=radius_m, alpha=alpha)


def paint_lines(f: Frame, claims: list[int], width_px: float, alpha: float, color=None) -> None:
    """Many routes as thin lines, in the colours of the tiers if no colour is given."""
    routes = [f.tr.route_points(c) for c in claims]
    segments = np.concatenate([np.stack([p[:-1], p[1:]], axis=1) for p in routes])
    colors = np.empty((len(segments), 4), np.float32)
    colors[:, :3] = color if color is not None else np.repeat(
        TIER[[int(f.tr.cls[f.tr.claim_drone(c)]) for c in claims]], [len(p) - 1 for p in routes], axis=0)
    colors[:, 3] = alpha
    f.view.lines(segments, colors, width_px)


def tier_counts(f: Frame, small: list[tuple[str, str]], big: list[tuple[str, str]], x=32, y=None, alpha=1.0) -> None:
    """The two rows of counters. Each item: (label, key of FleetTrace.counters)."""
    n = f.tr.counters(f.t)
    f.shown |= {f"small.{k}": n["small"][k] for _, k in small} | {f"big.{k}": n["big"][k] for _, k in big}
    f.hud.tier_bar(x, H - 246 if y is None else y, [(label, n["small"][k]) for label, k in small],
                   [(label, n["big"][k]) for label, k in big], alpha=alpha)
