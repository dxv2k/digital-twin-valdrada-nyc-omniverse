"""What a scene of the film is made of: a shot (camera, clock, two drawing functions), and the things drawn in more than
one scene."""
from __future__ import annotations

import colorsys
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
FAR_M = 2600.0                                      # from farther away than this drones are discs
MARK_M = 1800.0                                     # nearer cameras: drones up to this far get a circle
DISSOLVE = 0.4                                      # seconds between two shots with different cameras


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
    still: bool = False                             # one picture for the whole shot: from so high that no car is seen
    fly: Callable | None = None                     # fly(simulation second) -> Pose: the camera goes with a drone
    focus: tuple[float, float] | None = None        # where the street life of the simulation is; None: what is looked at

    def camera(self, s: float) -> Pose:
        if self.fly:
            return self.fly(self.time(s))
        if self.to is None:
            return self.pose
        a, b = self.move
        return between(self.pose, self.to, ease((s - a) / (b - a)))

    def time(self, s: float) -> float:
        """Goes on at the last speed after the end of the shot, for the dissolve into the next one."""
        (s0, t0), (s1, t1) = self.clock[-2:]
        return float(np.interp(s, *zip(*self.clock))) if s <= s1 else t1 + (s - s1) * (t1 - t0) / (s1 - s0)

    @property
    def slug(self) -> str:
        return self.name.split(" ")[0]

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
    def left(self) -> float:
        return self.shot.seconds - self.s


def number(v) -> str:
    return f"{v:,}"


def clock(t: float) -> str:
    return f"{int(t) // 60}:{int(t) % 60:02d}"


# ---- things drawn in more than one scene ---------------------------------------------------------------------------
def claim_color(drone: int, big: bool) -> np.ndarray:
    """As in the first film: hues from green to violet for the small drones, by drone; orange ones for the big drones.
    Red and amber are states."""
    k = (drone * 0.618034) % 1.0
    hue = 0.045 + 0.035 * k if big else 0.40 + 0.36 * k
    return np.array(colorsys.hls_to_rgb(hue, 0.52, 0.86), dtype=np.float32)


def paint_stations(f: Frame, alpha: float = 1.0, kinds=(0, 1), radius=(9.0, 5.5), fill=None) -> None:
    """Warehouses and sub-stations as discs seen from above, with a dark outline."""
    st = f.tr.stations
    for kind in kinds:
        rows = st[:, 0] == kind
        color = np.tile(O if kind == 0 else (0.98, 0.98, 1.0), (int(rows.sum()), 1)) if fill is None else fill[rows]
        f.view.dots(st[rows, 1:4], color, radius[kind], outline="dark", alpha=alpha, on_top=True)


def paint_drones(f: Frame, highlight: dict | None = None, dim: float = 1.0) -> None:
    """A marker for every drone that is too small to see in the picture: a disc from far, an open circle nearer. The
    drones themselves are in the picture, at true size. `highlight`: drone -> rgb."""
    drones, pos, _ = f.tr.at(f.t)
    if not len(drones):
        return
    cls = f.tr.cls[drones].astype(int)
    colors = TIER[cls].copy()
    marked = np.zeros(len(drones), bool)
    if highlight:
        marked = np.isin(drones, list(highlight))
        for i in np.nonzero(marked)[0]:
            colors[i] = highlight[int(drones[i])]
    dist = np.linalg.norm(pos - f.pose.eye(), axis=1)
    if f.pose.dist > FAR_M:
        near = min((14000.0 / f.pose.dist) ** 0.35, 2.0)
        radius = np.where(cls == BIG, 5.6, 3.9) * near * np.where(marked, 1.35, 1.0)
        for few, outline in ((False, None), (True, "white")):      # an outline would drown the thousands of small ones
            i = (marked | (cls == BIG)) == few
            if i.any():
                f.view.dots(pos[i], colors[i], radius[i], outline=outline, alpha=dim)
        return
    pixels = np.where(cls == BIG, 2.8, 0.95) / dist / f.view.per_px
    fade = np.clip((24.0 - pixels) / 10.0, 0.0, 1.0) * np.clip((MARK_M - dist) / 300.0, 0.0, 1.0)
    for i in np.nonzero(fade > 0.0)[0]:
        f.view.rings(pos[i][None], colors[i], 13.0 if marked[i] else 9.0, dim * float(fade[i]))


def paint_claim(f: Frame, claim: int, color=None, alpha: float = 1.0, grow: float = 1.0, edge_px: float = 2.0) -> None:
    """The voxels a claim still holds, the first part `grow` of them along the way."""
    cells, now, _ = f.tr.cells(claim, f.t)
    n = int(np.ceil(np.clip(grow, 0.0, 1.0) * len(cells)))
    if color is None:
        d = f.tr.claim_drone(claim)
        color = claim_color(d, f.tr.cls[d] == BIG)
    f.view.claim(cells[:n], f.tr.voxel, color, now[:n], alpha, edge_px)


def paint_claims_far(f: Frame, claims, alpha: float = 0.5, color=None) -> None:
    """Many claims from far above: the columns of their voxels, in the colours of their drones."""
    parts, colors = [], []
    for c in claims:
        cells, _, _ = f.tr.cells(c, f.t)
        if not len(cells):
            continue
        _, first = np.unique(cells[:, :2] @ (65536, 1), return_index=True)
        parts.append(cells[first])
        d = f.tr.claim_drone(c)
        colors.append(np.tile(claim_color(d, f.tr.cls[d] == BIG) if color is None else color, (len(first), 1)))
    if parts:
        f.view.footprints(np.concatenate(parts), f.tr.voxel, np.concatenate(colors), alpha)


def tier_counts(f: Frame, small: list[tuple[str, str]], big: list[tuple[str, str]], x=32, y=None, alpha=1.0) -> None:
    """The two rows of counters. Each item: (label, key of FleetTrace.counters)."""
    n = f.tr.counters(f.t)
    f.shown |= {f"small.{k}": n["small"][k] for _, k in small} | {f"big.{k}": n["big"][k] for _, k in big}
    f.hud.tier_bar(x, H - 246 if y is None else y, [(label, n["small"][k]) for label, k in small],
                   [(label, n["big"][k]) for label, k in big], alpha=alpha)
