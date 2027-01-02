"""The crowd film: pictures of crowd_live.py with the numbers of the run over them.

    uv run --group crowd --with moderngl==5.12.0 python -m tools.demo_video.crowd_film --tracks out/crowd/run1.atrk --run out/crowd/run1 [--still wide/0150]

Everything shown is read from the track file, the run's json and `live.jsonl`; `check` fails when a person of the track file
who should be in the picture was not sent to the renderer.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from sim.sim.signals import walk_time_left
from spatialos.crowd.frame import NAMES, PLACES, to_enu, to_street
from spatialos.crowd.tracks import Tracks
from tools.demo_video.crowd_live import FPS, OUT
from tools.demo_video.crowd_shots import SHOTS
from tools.demo_video.hud import AMBER, CYAN, DIM, WHITE, Hud
from tools.demo_video.pictures import read_picture

W, H = 1920, 1080
GREEN = (110, 231, 135)
CARD_S, END_S = 4.5, 9.0
MAP_CELL, MAP_SMOOTH = 1.0, 2.5                               # density map of the last shot, metres
FULL = 0.25                                                   # people per m2 at the top of the colour scale
TITLES = {
    "wide": ("Times Square, 42nd to 47th Street", "Every yellow dot is one person of the JuPedSim simulation"),
    "street": ("Broadway plaza, looking south at One Times Square", "The north wall of Proposal A"),
    "crossing": ("7th Avenue at 42nd Street", "The crowd waits for the same signals as the cars"),
    "before": ("Before: the city's own walkers", "Random walk; at most 700, all placed round the camera; no counts behind them"),
    "after": ("Now: JuPedSim", "Trips fitted to 17 counts, walking speed fitted to measured crowds"),
    "top": ("People per hour: simulated against counted", "20-minute averages; colour: people per square metre now. North is left"),
}


class View:
    def __init__(self, eye, target, fov: float) -> None:
        f = target - eye
        f /= np.linalg.norm(f)
        up = np.array([0.0, 0.0, 1.0]) if abs(f[2]) < 0.9999 else np.array([0.0, 1.0, 0.0])
        r = np.cross(f, up)
        r /= np.linalg.norm(r)
        self.eye, self.axes, self.k = eye, np.stack([r, np.cross(r, f), f]), H / 2 / np.tan(np.radians(fov) / 2)

    def project(self, p) -> tuple[np.ndarray, np.ndarray]:
        """(N, 2) pixels and (N,) depth of ENU points."""
        q = (np.asarray(p, float) - self.eye) @ self.axes.T
        z = np.maximum(q[:, 2], 1e-3)
        return np.column_stack([W / 2 + self.k * q[:, 0] / z, H / 2 - self.k * q[:, 1] / z]), q[:, 2]

    def ground(self, z: float) -> np.ndarray:
        """(H, W, 2) ENU point of every pixel on the plane at height z; the camera must look down."""
        x, y = np.meshgrid((np.arange(W) + 0.5 - W / 2) / self.k, (H / 2 - np.arange(H) - 0.5) / self.k)
        d = x[..., None] * self.axes[0] + y[..., None] * self.axes[1] + self.axes[2]
        return (self.eye + d * ((z - self.eye[2]) / d[..., 2])[..., None])[..., :2]


def feet(rows) -> np.ndarray:
    return np.column_stack([rows["x"], -rows["z"], rows["y"]]).astype(float)


class Film:
    def __init__(self, pictures: Path, tracks: Path, run: Path, slots: int) -> None:
        self.pictures, self.tracks, self.slots = pictures, Tracks(tracks), slots
        self.run = json.loads(run.with_suffix(".json").read_text())
        self.live = {r["picture"]: r for r in map(json.loads, (pictures / "live.jsonl").read_text().splitlines())}      # the last take counts
        self.demand = "demand: Times Square Alliance counts, Nov 2026, daily / 24 (no public hourly data)"

    def seen(self, view: View, depth, points, slack: float) -> tuple[np.ndarray, np.ndarray]:
        """Pixels of the points that are in the picture and not behind something."""
        px, z = view.project(points)
        i = np.floor(px).astype(int)
        ok = (z > 0.5) & (i[:, 0] >= 0) & (i[:, 0] < W) & (i[:, 1] >= 0) & (i[:, 1] < H)
        ok[ok] = depth[i[ok, 1], i[ok, 0]] > z[ok] - slack
        return px, ok

    def frame(self, shot, i: int) -> np.ndarray:
        name = f"{shot.name}/{i:04d}"
        rgb, depth = read_picture(self.pictures, name)
        row = self.live[name]
        view = View(*shot.camera(i / FPS), shot.fov)
        fade = min(1.0, i / FPS / 0.6)
        people = self.tracks.at(row["track_s"]) if shot.crowd == "jupedsim" else None
        if shot.name == "top":
            rgb = self.density(rgb, depth, view, row["track_s"])
        hud = Hud(rgb)
        if shot.name in ("wide", "top"):
            px, ok = self.seen(view, depth, feet(people) + (0, 0, 0.1), 2.5)
            size = 2.6 if shot.name == "wide" else 1.8
            for x, y in px[ok]:
                hud.d.ellipse((x - size, y - size, x + size, y + size), fill=(255, 214, 60, 235) if shot.name == "wide" else (255, 255, 255, 235))
        if shot.name == "top":
            self.counts(hud, view)
        if shot.name == "crossing":
            left = walk_time_left(self.tracks.t0 + row["track_s"], True)
            word, color = (f"WALK  {left:.0f} s", GREEN) if left > 0 else ("DON'T WALK", AMBER)
            hud.panel(W - 380, 40, W - 40, 152)
            hud.text(W - 210, 78, "signal across 7th Avenue", 22, 500, DIM, "mm")
            hud.text(W - 210, 118, word, 40, 700, color, "mm")
        head, sub = TITLES[shot.name]
        hud.title(40, 40, head, sub)
        if shot.crowd == "jupedsim":
            first = f"JuPedSim 1.4.3   |   {row['simulated']:,} people simulated, the nearest {self.slots} drawn as bodies"
        else:
            first = f"The core's own walkers: {row['simulated']}, the nearest {self.slots} drawn"
        lines = [(first, WHITE), (self.demand if shot.crowd == "jupedsim" else "no demand data", DIM), ("Plaza paving: a display layer of this film, not part of the city model", DIM)]
        hud.panel(40, H - 156, 1130, H - 36)
        for k, (text, color) in enumerate(lines):
            hud.text(64, H - 140 + 34 * k, text, 25 if k == 0 else 22, 600 if k == 0 else 500, color)
        if fade < 1.0:
            return (hud.array() * fade).astype(np.uint8)
        return hud.array()

    def density(self, rgb, depth, view, t: float) -> np.ndarray:
        """Colours the ground by the people per m2 of the last 10 s."""
        pts = np.concatenate([to_street(feet(self.tracks.at(s))[:, :2]) for s in np.arange(max(t - 10, 0), t + 0.01, 1.0)])
        n = len(np.arange(max(t - 10, 0), t + 0.01, 1.0))
        grid = np.histogram2d(*pts.T, bins=(np.arange(0, 1001, MAP_CELL), np.arange(0, 1001, MAP_CELL)))[0] / n / MAP_CELL**2
        grid = ndimage.gaussian_filter(grid, MAP_SMOOTH / MAP_CELL)
        if not hasattr(self, "_ground"):
            at = view.ground(3.5)
            self._ground = np.clip((to_street(at) / MAP_CELL).astype(int), 0, len(grid) - 1), depth > view.eye[2] - 3.5 - 2.5
        cell, open_ = self._ground
        x = np.clip(grid[cell[..., 0], cell[..., 1]] / FULL, 0, 1)
        stops = np.array([(20, 60, 160), (30, 170, 200), (250, 210, 60), (240, 90, 30), (190, 10, 40)], float)
        p = x * (len(stops) - 1)
        lo = np.minimum(p.astype(int), len(stops) - 2)
        color = stops[lo] + (p - lo)[..., None] * (stops[lo + 1] - stops[lo])
        a = (np.clip(x / 0.12, 0, 1) * 0.72 * open_)[..., None]
        return (rgb * (1 - a) + color * a).astype(np.uint8)

    def counts(self, hud: Hud, view: View) -> None:
        px, _ = view.project(np.column_stack([to_enu(PLACES), np.full(17, 3.5)]))
        for k, (x, y) in enumerate(px):
            if 60 < x < W - 60 and 190 < y < H - 190:
                got, want = self.run["simulated_h"][k], self.run["counted_h"][k]
                hud.d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=(*CYAN, 255), outline=(9, 14, 24))
                right = x > W / 2
                hud.callout((x, y), (f"simulated {got:,.0f} / h", f"counted {want:,.0f} / h"), CYAN, dx=190 if right else -190, dy=30, size=22)
        hud.panel(W - 420, H - 156, W - 40, H - 36)
        hud.text(W - 396, H - 142, "people per m²", 22, 500, DIM)
        stops = [(20, 60, 160), (30, 170, 200), (250, 210, 60), (240, 90, 30), (190, 10, 40)]
        for i in range(330):
            p = i / 330 * 4
            c = tuple(int(a + (p % 1) * (b - a)) for a, b in zip(stops[int(p)], stops[int(p) + 1]))
            hud.d.line((W - 396 + i, H - 106, W - 396 + i, H - 82), fill=c)
        hud.text(W - 396, H - 74, "0", 20, 500, WHITE); hud.text(W - 66, H - 74, f"{FULL:g}+", 20, 500, WHITE, "ra")

    def card(self, s: float) -> np.ndarray:
        hud = Hud(np.full((H, W, 3), (9, 14, 24), np.uint8))
        hud.text(W / 2, 430, "JuPedSim crowd in the Omniverse city", 76, 700, WHITE, "mm")
        hud.text(W / 2, 520, "Times Square, fitted to 17 pedestrian counts", 38, 500, DIM, "mm")
        hud.text(W / 2, 640, "NVIDIA Omniverse (Isaac Sim 4.5) draws the people JuPedSim moves.", 30, 500, CYAN, "mm")
        hud.text(W / 2, 684, "Cars and traffic lights come from the running city simulation.", 30, 500, CYAN, "mm")
        return (hud.array() * min(1.0, s / 0.5)).astype(np.uint8)

    def end(self, s: float) -> np.ndarray:
        r = self.run
        hud = Hud(np.full((H, W, 3), (9, 14, 24), np.uint8))
        hud.text(W / 2, 90, f"{r['minutes']:.0f} simulated minutes against the counts", 54, 700, WHITE, "mm")
        hud.text(1010, 160, "counted / h", 24, 600, DIM, "ra"); hud.text(1250, 160, "simulated / h", 24, 600, CYAN, "ra"); hud.text(1420, 160, "error", 24, 600, DIM, "ra")
        for k, name in enumerate(NAMES):
            y, c, g = 200 + 38 * k, r["counted_h"][k], r["simulated_h"][k]
            hud.text(420, y, name, 26); hud.text(1010, y, f"{c:,.0f}", 26, 500, WHITE, "ra"); hud.text(1250, y, f"{g:,.0f}", 26, 600, CYAN, "ra")
            hud.text(1420, y, f"{(g - c) / c:+.0%}", 26, 500, DIM, "ra")
        hud.text(W / 2, 890, f"median error {r['median_error']:.0%} on the counts it was fitted to   |   {r['alive_mean']:,.0f} people at once   |   {r['jupedsim_ms']:.0f} ms per step", 30, 600, WHITE, "mm")
        if self.left_out is not None:
            hud.text(W / 2, 942, f"A count left out of the fit is missed by {self.left_out:.0%} (median): the trips are an assumption, not a measurement.", 28, 500, AMBER, "mm")
        hud.text(W / 2, 1000, "Hourly mean of the day (daily / 24). No public hourly or origin-destination data.", 24, 500, DIM, "mm")
        return (hud.array() * min(1.0, s / 0.5)).astype(np.uint8)

    left_out: float | None = None

    def check(self) -> int:
        """Every picture was taken with the people of its track second; returns the pictures checked."""
        n = 0
        for shot in SHOTS:
            for i in range(round(shot.seconds * FPS)):
                row = self.live[f"{shot.name}/{i:04d}"]
                if shot.crowd == "jupedsim":
                    if row["simulated"] != len(self.tracks.at(row["track_s"])):
                        raise SystemExit(f"{row['picture']}: {row['simulated']} people sent, the track file has {len(self.tracks.at(row['track_s']))}")
                    gap = (self.tracks.t0 + row["track_s"] - row["signal_s"] + 20) % 40 - 20
                    if abs(gap) > 0.12:
                        raise SystemExit(f"{row['picture']}: the signals of core and crowd are {gap:.2f} s apart")
                    n += 1
        return n


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--tracks", type=Path, required=True)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--pictures", type=Path, default=OUT)
    p.add_argument("--demand", type=Path, default=Path("out/crowd/demand.npz"))
    p.add_argument("--slots", type=int, default=240, help="LIVE_WALKERS of the renderer")
    p.add_argument("--still", nargs="+")
    p.add_argument("--out", type=Path, default=Path("out/crowd/www"))
    args = p.parse_args()
    film = Film(args.pictures, args.tracks, args.run, args.slots)
    d = np.load(args.demand)
    counted = np.array(film.run["counted_h"]) / film.run["scale"]
    film.left_out = float(np.median(np.abs(d["left_out"] - counted) / counted))
    by_name = {s.name: s for s in SHOTS}
    args.out.mkdir(parents=True, exist_ok=True)
    if args.still:
        for name in args.still:
            image = film.card(9) if name == "card" else film.end(9) if name == "end" else film.frame(by_name[name.split("/")[0]], int(name.split("/")[1]))
            Image.fromarray(image).save(args.out / f"still_{name.replace('/', '_')}.jpg", quality=92)
        return 0
    print("pictures checked against the track file:", film.check())
    from tools.demo_video.render import encoder

    path = args.out / "jupedsim-times-square.mp4"
    enc = encoder(path, crf=19)
    for i in range(round(CARD_S * FPS)):
        enc.stdin.write(film.card(i / FPS).tobytes())
    for shot in SHOTS:
        for i in range(round(shot.seconds * FPS)):
            enc.stdin.write(np.ascontiguousarray(film.frame(shot, i)).tobytes())
    for i in range(round(END_S * FPS)):
        enc.stdin.write(film.end(i / FPS).tobytes())
    enc.stdin.close()
    if enc.wait():
        raise SystemExit("ffmpeg failed")
    phone = path.with_name("jupedsim-times-square-720p.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-threads", "2", "-i", str(path), "-vf", "scale=1280:720", "-c:v", "libx264", "-preset", "medium", "-crf", "24",
                    "-movflags", "+faststart", str(phone)], check=True)
    print(path, phone)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
