"""The film of 10,000 delivery drones over New York: four scenarios, each with its own run, each from the whole city down
to one drone and back up. Storyboard: docs/spatialos/demo-video.md.

    uv run --with moderngl==5.12.0 python -m tools.demo_video.film plan                    # cameras: out/film/plan.npz
    tools/isaac.sh -m tools.demo_video.kit_frames out/film/plan.npz out/film/pictures      # Isaac Sim: city and depth
    uv run --with moderngl==5.12.0 python -m tools.demo_video.film video [--still 20 84]   # out/film/spatialos-nyc.mp4
    uv run --with moderngl==5.12.0 python -m tools.demo_video.film check                   # shown numbers against the files

Isaac Sim draws the city only. Everything else on a frame is drawn here from the files of a run at one simulation time.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from functools import cached_property
from pathlib import Path
from time import perf_counter

import numpy as np
from PIL import Image

from tools.demo_video import scenes
from tools.demo_video.camera_path import Pose, ease
from tools.demo_video.film_check import check
from tools.demo_video.fleet_data import FleetTrace
from tools.demo_video.gl import Camera, CityView, gpu_context
from tools.demo_video.hud import DayHud
from tools.demo_video.pictures import depth_path, read_picture
from tools.demo_video.render import FPS, GPU, REPO, H, W, encoder
from tools.demo_video.shots import Frame, Shot

OUT = REPO / "out/film"
RUNS = REPO / "runs/film"
DISSOLVE = 0.4                                      # seconds between two shots with different cameras


class Film:
    def __init__(self, runs: Path, pictures: Path | None) -> None:
        self.runs, self.pictures = runs, pictures
        self._traces: dict[str, FleetTrace] = {}
        self.chapters = scenes.CHAPTERS
        self.shots: list[Shot] = scenes.build(self)
        self.starts = np.cumsum([0.0] + [s.seconds for s in self.shots])
        self.duration = float(self.starts[-1])
        self.log: dict = {}

    def trace(self, run: str) -> FleetTrace:
        if run not in self._traces:
            self._traces[run] = FleetTrace(self.runs / run)
        return self._traces[run]

    @cached_property
    def view(self) -> CityView:
        return CityView(gpu_context(GPU), W, H)

    # ---- pictures: one per different camera
    def frame_cameras(self) -> list[tuple[Pose, Pose | None]]:
        """Per video frame: the camera, and the one it dissolves from."""
        out = []
        for i in range(round(self.duration * FPS)):
            k, s = self.locate(i / FPS)
            out.append((self.shots[k].camera(s), self.shots[k - 1].camera(1e9) if self.dissolves(k, s) else None))
        return out

    def dissolves(self, k: int, s: float) -> bool:
        return k > 0 and s < DISSOLVE and self.shots[k].camera(0.0) != self.shots[k - 1].camera(1e9)

    @cached_property
    def poses(self) -> list[Pose]:
        """Every different camera, in the order of the film."""
        return list(dict.fromkeys(p for pair in self.frame_cameras() for p in reversed(pair) if p is not None))

    def locate(self, time_s: float) -> tuple[int, float]:
        k = min(int(np.searchsorted(self.starts, time_s + 1e-6, side="right")) - 1, len(self.shots) - 1)
        return k, time_s - float(self.starts[k])

    def picture(self, pose: Pose) -> tuple[np.ndarray, np.ndarray]:
        if self.pictures is None:
            return draft_picture(pose, self.runs / "register")
        name = pose.key()
        if getattr(self, "_last_picture", (None,))[0] != name:
            self._last_picture = name, *read_picture(self.pictures, name)
        return self._last_picture[1:]

    # ---- a frame
    def frame(self, time_s: float) -> np.ndarray:
        k, s = self.locate(time_s)
        out = self.draw(k, s)
        log = self.log
        if self.dissolves(k, s):
            w = ease((s + 0.5 / FPS) / DISSOLVE)
            before = self.draw(k - 1, self.shots[k - 1].seconds + s)
            out = (before * (1.0 - w) + out * w + 0.5).astype(np.uint8)
        self.log = {"video_s": round(time_s, 3), **log}
        return out

    def draw(self, k: int, s: float) -> np.ndarray:
        shot = self.shots[k]
        pose, t = shot.camera(s), shot.time(s)
        f = Frame(shot, s, t, self.trace(shot.run), pose, self.view)
        cam = Camera.from_eye_target(pose.eye(), pose.target, pose.fov)
        self.view.begin(cam, *self.picture(pose))
        shot.paint(self, f)
        f.hud = DayHud(self.view.end())
        shot.write(self, f)
        if shot.chapter:
            f.hud.chapter_tag(32, 32, shot.chapter, self.chapters[shot.chapter][0])
        if shot.show_clock:
            f.hud.clock(W - 32, 32, t, shot.speed(s))
        self.log = {"shot": shot.name, "run": shot.run, "t": round(t, 3), "shown": f.shown}
        return f.hud.array()


def draft_picture(pose: Pose, run: Path) -> tuple[np.ndarray, np.ndarray]:
    """A flat map in the place of Isaac Sim's picture, to look at cameras and overlay before the long render."""
    top = scenes.heights(run)
    look = np.asarray(pose.target) - pose.eye()
    look /= np.linalg.norm(look)
    right = np.cross(look, (0.0, 0.0, 1.0))
    right /= np.linalg.norm(right)
    up = np.cross(right, look)
    reach = np.tan(np.radians(pose.fov / 2))
    x, y = np.meshgrid((np.arange(W) + 0.5) / W * 2 - 1, 1 - (np.arange(H) + 0.5) / H * 2)
    ray = look + reach * (x[..., None] * W / H * right + y[..., None] * up)
    down = ray[..., 2] < -1e-3
    depth = np.where(down, -pose.eye()[2] / np.where(down, ray[..., 2], -1.0), 1e6)
    at = np.floor((pose.eye()[:2] + depth[..., None] * ray[..., :2]) / 20.0)
    inside = down & (at >= 0).all(axis=-1) & (at < len(top)).all(axis=-1)
    cell = np.where(inside[..., None], at, 0).astype(int)
    shade = np.where(inside, np.clip(120 + 1.2 * top[cell[..., 0], cell[..., 1]], 0, 235), 185)
    return np.repeat(shade[..., None], 3, axis=2).astype(np.uint8), depth.astype(np.float32)


# ---- steps ---------------------------------------------------------------------------------------------------------
def write_plan(film: Film, out: Path) -> None:
    poses = film.poses
    np.savez(out, size=(W, H), name=[p.key() for p in poses], eye=[p.eye() for p in poses], target=[p.target for p in poses], fov=[p.fov for p in poses])
    shots = [{"start_s": round(float(a), 2), "seconds": s.seconds, "chapter": s.chapter, "shot": s.name, "run": s.run,
              "simulation_s": [round(t, 1) for _, t in s.clock]} for a, s in zip(film.starts, film.shots)]
    (out.parent / "shots.json").write_text(json.dumps(shots, indent=1) + "\n")
    print(f"{out}: {film.duration:.1f} s, {round(film.duration * FPS)} frames, {len(poses)} pictures")


def write_part(film: Film, out: Path, first: int, last: int) -> None:
    """Frames first .. last - 1 as a video, and the numbers shown on each of them beside it."""
    begin = perf_counter()
    enc = encoder(out, crf=21)
    with open(out.with_suffix(".jsonl"), "w") as log:
        for i in range(first, last):
            enc.stdin.write(film.frame(i / FPS).tobytes())
            log.write(json.dumps(film.log, default=str) + "\n")
            if (i - first) % 300 == 0:
                print(f"frame {i - first}/{last - first}  {perf_counter() - begin:.0f} s", flush=True)
    enc.stdin.close()
    if enc.wait():
        raise SystemExit("ffmpeg failed")


def write_video(film: Film, args, jobs: int) -> None:
    """The film in `jobs` parts at the same time, then joined without encoding again."""
    n = round(film.duration * FPS)
    edges = [n * k // jobs for k in range(jobs + 1)]
    parts = [args.out.with_name(f"part{k}.mp4") for k in range(jobs)]
    running = [subprocess.Popen([sys.executable, "-m", "tools.demo_video.film", "video", "--runs", str(args.runs), "--pictures",
                                 str(args.pictures), "--out", str(part), "--frames", str(a), str(b)])
               for part, a, b in zip(parts, edges, edges[1:])]
    if any([p.wait() for p in running]):
        raise SystemExit("a part failed")
    listing = args.out.with_name("parts.txt")
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy",
                    "-movflags", "+faststart", str(args.out)], check=True)
    logs = [p.with_suffix(".jsonl") for p in parts]
    args.out.with_name("frames.jsonl").write_text("".join(p.read_text() for p in logs))
    (args.out.with_name("numbers.json")).write_text(
        json.dumps(scenes.key_numbers(args.runs), indent=1, ensure_ascii=False) + "\n")
    for p in (*parts, *logs, listing):
        p.unlink()
    print(args.out, f"{n} frames")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("step", choices=["plan", "video", "check"])
    p.add_argument("--runs", type=Path, default=RUNS)
    p.add_argument("--pictures", type=Path, default=OUT / "pictures", help="what kit_frames wrote")
    p.add_argument("--out", type=Path, default=OUT / "spatialos-nyc.mp4")
    p.add_argument("--jobs", type=int, default=3, help="parts of the video encoded at the same time")
    p.add_argument("--frames", type=int, nargs=2, metavar=("FIRST", "LAST"), help="only these frames, as one part")
    p.add_argument("--draft", action="store_true", help="a flat map instead of the pictures")
    p.add_argument("--still", type=float, nargs="+", help="video times [s]: write png frames instead of the video")
    args = p.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.step == "check":
        return check(args.runs, args.out.parent / "frames.jsonl")
    film = Film(args.runs, None if args.draft else args.pictures)
    if args.step == "plan":
        write_plan(film, args.out.parent / "plan.npz")
    elif args.still:
        for t in args.still:
            if not args.draft and not all(depth_path(args.pictures, c.key()).exists() for c in film.frame_cameras()[round(t * FPS)] if c):
                print(f"{t}: no picture yet")
                continue
            Image.fromarray(film.frame(t)).save(args.out.parent / f"preview_{t:06.2f}.png")
            print(json.dumps(film.log, default=str))
    elif args.frames:
        write_part(film, args.out, *args.frames)
    else:
        write_video(film, args, args.jobs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
