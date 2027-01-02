"""The film of Spatial OS over New York: pictures of the running Omniverse city (stage.py) with what the recorded runs hold at
the same second (trace.py) drawn over them. Storyboard: os/film/STORYBOARD.md.

    PYTHONPATH=os uv run --with moderngl==5.12.0 python -m sos.omni.film video            # out/os-film/spatialos-os.mp4, -720p.mp4, numbers.json
    PYTHONPATH=os uv run --with moderngl==5.12.0 python -m sos.omni.film still 12 40.5    # out/os-film/stills/*.jpg
    PYTHONPATH=os uv run --with moderngl==5.12.0 python -m sos.omni.film sheet            # out/os-film/contact-*.jpg, 2 frames per second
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

from sos.omni.data import UavRun
from sos.omni.shots import fastest_turn
from tools.demo_video.camera_path import ease
from tools.demo_video.gl import Camera, CityView, gpu_context
from tools.demo_video.hud import DayHud
from tools.demo_video.pictures import read_picture
from tools.demo_video.render import FPS, GPU, H, W, encoder

OUT = Path("out/os-film")
DISSOLVE = 0.5
TURN_MAX = 30.0                            # degrees per second


class Frame:
    """What a scene's two functions get."""

    def __init__(self, film, shot, s: float) -> None:
        self.film, self.shot, self.s, self.t = film, shot, s, shot.time(s)
        self.pose, self.view = shot.camera(s), film.view
        self.run = film.run(shot.run) if shot.run else None
        self.hud: DayHud | None = None
        self.shown: dict = {}

    def fade(self, start: float, length: float = 0.5, end: float | None = None) -> float:
        a = ease((self.s - start) / length)
        return a if end is None else a * (1.0 - ease((self.s - end) / length))


class Film:
    def __init__(self, runs: Path, pictures: Path | None) -> None:
        from sos.omni import scenes

        self.runs, self.pictures, self.scenes = runs, pictures, scenes
        self.shots = scenes.SHOTS
        self.starts = np.cumsum([0.0] + [s.seconds for s in self.shots])
        self.duration = float(self.starts[-1])
        self._runs: dict[str, UavRun] = {}
        for shot in self.shots:
            if fastest_turn(shot) > TURN_MAX:
                raise SystemExit(f"{shot.name}: the camera turns {fastest_turn(shot):.0f} degrees per second")

    @cached_property
    def _live(self) -> dict:
        rows = (self.pictures / "live.jsonl").read_text().splitlines()
        return {r["picture"]: r for r in map(json.loads, rows)}        # the last take counts

    def live(self, f: Frame) -> dict:
        """What the simulation had when the picture of this frame was taken."""
        return self._live[f"{f.shot.name}/{0 if f.shot.still else round(f.s * FPS):04d}"]

    def run(self, name: str) -> UavRun:
        if name not in self._runs:
            self._runs[name] = UavRun(self.runs / name)
        return self._runs[name]

    @cached_property
    def view(self) -> CityView:
        return CityView(gpu_context(GPU), W, H)

    def draw(self, k: int, s: float) -> tuple[np.ndarray, dict]:
        shot = self.shots[k]
        # a dissolve shows the end of the shot before: its last picture stands still for half a second
        i = min(round(s * FPS), round(shot.seconds * FPS) - 1)
        f = Frame(self, shot, i / FPS)
        name = f"{shot.picture_of or shot.name}/{0 if shot.still else i:04d}"
        rgb, depth = read_picture(self.pictures, name) if self.pictures else draft_picture(f.pose)
        paint, write = self.scenes.DRAW[shot.name]
        rgb = self.scenes.BACK.get(shot.name, lambda f, rgb, depth: rgb)(f, rgb, depth)
        self.view.begin(Camera.from_eye_target(f.pose.eye(), f.pose.target, f.pose.fov), rgb, depth)
        paint(f)
        f.hud = DayHud(self.view.end())
        write(f)
        return f.hud.array(), {"shot": shot.name, "run": shot.run, "run_s": round(f.t, 2), "shown": f.shown}

    def frame(self, time_s: float) -> tuple[np.ndarray, dict]:
        k = min(int(np.searchsorted(self.starts, time_s + 1e-6, side="right")) - 1, len(self.shots) - 1)
        s = time_s - float(self.starts[k])
        out, log = self.draw(k, s)
        if k and s < DISSOLVE:
            w = ease((s + 0.5 / FPS) / DISSOLVE)
            before, _ = self.draw(k - 1, self.shots[k - 1].seconds + s)
            out = (before * (1.0 - w) + out * w + 0.5).astype(np.uint8)
        return out, {"video_s": round(time_s, 3), **log}


def draft_picture(pose) -> tuple[np.ndarray, np.ndarray]:
    """Blocks of 20 m in the place of Isaac Sim's picture, to place cameras and cards before the long render."""
    with np.load("configs/nyc/nyc_s1k_high.npz") as z:
        top = np.pad(z["top_m"], 100)
    k, cut = 4, np.tan(np.radians(pose.fov / 2))
    w, h = W // k, H // k
    look = np.asarray(pose.target) - pose.eye()
    look /= np.linalg.norm(look)
    right = np.cross(look, (0.0, 0.0, 1.0))
    right /= np.linalg.norm(right)
    x, y = np.meshgrid((np.arange(w) + 0.5) / w * 2 - 1, 1 - (np.arange(h) + 0.5) / h * 2)
    ray = (look + cut * (x[..., None] * W / H * right + y[..., None] * np.cross(right, look))).astype(np.float32)
    depth, high = np.full((h, w), 1e6, np.float32), np.zeros((h, w), np.float32)
    far = pose.dist * 3.0
    for d in np.geomspace(2.0, far, 500):
        p = pose.eye() + d * ray
        cell = np.clip((p[..., :2] / 20.0).astype(int) + 100, 0, len(top) - 1)
        roof = top[cell[..., 0], cell[..., 1]]
        hit = (depth > 9e5) & (p[..., 2] <= roof)
        depth[hit], high[hit] = d, roof[hit]
    shade = np.where(depth < 9e5, np.clip(110 + 0.5 * high, 0, 215), 235)
    big = lambda a: np.repeat(np.repeat(a, k, 0), k, 1)
    return np.repeat(big(shade)[..., None], 3, axis=2).astype(np.uint8), big(depth)


def plain(value):
    """numpy numbers for json."""
    return value.item()


def write_part(film: Film, out: Path, first: int, last: int) -> None:
    enc, begin = encoder(out, crf=19), perf_counter()
    with open(out.with_suffix(".jsonl"), "w") as log:
        for i in range(first, last):
            image, row = film.frame(i / FPS)
            enc.stdin.write(np.ascontiguousarray(image).tobytes())
            log.write(json.dumps(row, default=plain) + "\n")
            if (i - first) % 300 == 0:
                print(f"frame {i - first}/{last - first}  {perf_counter() - begin:.0f} s", flush=True)
    enc.stdin.close()
    if enc.wait():
        raise SystemExit("ffmpeg failed")


def write_video(film: Film, args) -> None:
    n = round(film.duration * FPS)
    edges = [n * k // args.jobs for k in range(args.jobs + 1)]
    parts = [args.out / f"part{k}.mp4" for k in range(args.jobs)]
    running = [subprocess.Popen([sys.executable, "-m", "sos.omni.film", "part", "--runs", args.runs, "--pictures", args.pictures, "--out", args.out,
                                 "--frames", str(a), str(b), "--part", p]) for p, a, b in zip(parts, edges, edges[1:])]
    if any([p.wait() for p in running]):
        raise SystemExit("a part failed")
    listing = args.out / "parts.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    video = args.out / "spatialos-os.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", listing, "-c", "copy", "-movflags", "+faststart", video], check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-threads", "2", "-i", video, "-vf", "scale=1280:720", "-c:v", "libx264", "-preset", "medium", "-crf", "23",
                    "-movflags", "+faststart", args.out / "spatialos-os-720p.mp4"], check=True)
    logs = [p.with_suffix(".jsonl") for p in parts]
    (args.out / "frames.jsonl").write_text("".join(p.read_text() for p in logs))
    rows = [json.loads(line) for line in (args.out / "frames.jsonl").read_text().splitlines()]
    (args.out / "numbers.json").write_text(json.dumps(film.scenes.numbers(rows), indent=1, ensure_ascii=False, default=str) + "\n")
    for p in (*parts, *logs, listing):
        p.unlink()
    print(video, f"{n} frames, {film.duration:.1f} s")


def write_sheets(video: Path, out: Path, per_s: int = 2, columns: int = 6, rows: int = 6) -> None:
    """Two frames per second of the finished video, `columns` x `rows` to a sheet."""
    for old in out.glob("contact-*.jpg"):
        old.unlink()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-vf", f"fps={per_s},scale=640:360,tile={columns}x{rows}:padding=6", "-q:v", "3",
                    out / "contact-%02d.jpg"], check=True)
    print(*sorted(out.glob("contact-*.jpg")))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("step", choices=["video", "still", "sheet", "part"])
    p.add_argument("at", type=float, nargs="*", help="video times of the stills, seconds")
    p.add_argument("--runs", type=Path, default=Path("os/runs/film"))
    p.add_argument("--pictures", type=Path, default=OUT / "pictures")
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--frames", type=int, nargs=2)
    p.add_argument("--part", type=Path)
    p.add_argument("--draft", action="store_true", help="blocks instead of the pictures, for stills")
    args = p.parse_args()
    if args.step == "sheet":
        write_sheets(args.out / "spatialos-os.mp4", args.out)
        return 0
    film = Film(args.runs, None if args.draft else args.pictures)
    if args.step == "video":
        write_video(film, args)
    elif args.step == "part":
        write_part(film, args.part, *args.frames)
    else:
        (args.out / "stills").mkdir(parents=True, exist_ok=True)
        for t in args.at:
            image, row = film.frame(t)
            Image.fromarray(image).save(args.out / "stills" / f"film_{t:06.2f}.jpg", quality=92)
            print(json.dumps(row, default=plain))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
