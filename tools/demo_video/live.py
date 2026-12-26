"""The pictures of the film from the running Valdrada simulation: one per frame, with its cars, traffic lights and people,
and with the drones and stations of a kernel run as props of the same world.

    tools/live_city.sh start
    uv run --with moderngl==5.12.0 --with-editable PythonAPI python -m tools.demo_video.live [--shots 1.2 1.3] [--every 30]
    tools/live_city.sh stop

Both clocks take the same steps: between two frames the core is ticked by exactly the seconds that pass in the kernel run
(at most TICK_S at a time), and the drones are put where the run has them at the end of every tick. `live.jsonl` beside the
pictures has one row per picture: second of the run, frame and time of the core, cars, people and drones.

Pictures that exist are kept: a shot is taken again from its start unless it is complete.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from tools.demo_video.camera_path import Pose
from tools.demo_video.film import OUT, RUNS, Film
from tools.demo_video.pictures import depth_path, save_picture
from tools.demo_video.render import FPS, H, W

TICK_S = 0.1                  # longest step of the simulation: longer ones let cars jump
WARM_S = 50.0                 # the streets fill before a shot begins
CARS, PEOPLE = 420, 700       # targets of the core's ambient traffic round the focus
MODEL_REACH = 1500.0          # a cargo drone is smaller than two pixels from farther away


class World:
    def __init__(self, port: int, origin_m) -> None:
        import spatialtwin

        self.tw = spatialtwin
        self.client = spatialtwin.Client("127.0.0.1", port)
        self.client.set_timeout(1000.0)         # longer than the core waits for a picture
        print(self.client.wait_for_renderer(timeout=1800), flush=True)
        self.world = self.client.get_world()
        self.world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=1.0 / FPS))
        self.world.set_ambient_traffic(vehicles=CARS, walkers=PEOPLE)
        self.origin = np.asarray(origin_m, float)
        self.cameras: dict[float, list] = {}
        self.got: dict[str, np.ndarray] = {}
        self.time = 0.0

    def point(self, p):
        return self.tw.Location(*(np.asarray(p, float) + self.origin).tolist())

    def transform(self, pose: Pose):
        look = np.asarray(pose.target) - pose.eye()
        yaw, pitch = math.degrees(math.atan2(look[1], look[0])), math.degrees(math.atan2(look[2], math.hypot(look[0], look[1])))
        return self.tw.Transform(self.point(pose.eye()), self.tw.Rotation(pitch=pitch, yaw=yaw))

    def camera(self, fov: float) -> list:
        """The colour and the depth camera; `fov`: vertical, degrees."""
        if fov not in self.cameras:
            library, pair = self.world.get_blueprint_library(), []
            for kind in ("rgb", "depth"):
                bp = library.find(f"sensor.camera.{kind}")
                bp.set_attribute("image_size_x", W)
                bp.set_attribute("image_size_y", H)
                bp.set_attribute("fov", math.degrees(2.0 * math.atan(math.tan(math.radians(fov) / 2.0) * W / H)))
                if kind == "rgb":
                    bp.set_attribute("exposure_mode", "manual")
                pair.append(self.world.spawn_actor(bp, self.tw.Transform()))
            self.cameras[fov] = pair
        return self.cameras[fov]

    def focus(self, xy) -> None:
        """Cars and people live round this point."""
        self.world.get_spectator().set_transform(self.tw.Transform(self.point((*xy, 60.0)), self.tw.Rotation()))

    def tick(self, dt: float) -> int:
        self.time += dt
        return self.world.tick(dt=dt)

    def picture(self, pose: Pose, dt: float) -> tuple[np.ndarray, np.ndarray, int]:
        """Ticks the world by dt and returns what the camera sees then: rgb (H, W, 3), depth in metres (H, W)."""
        rgb, depth = self.camera(pose.fov)
        self.got.clear()
        for sensor in (rgb, depth):
            sensor.set_transform(self.transform(pose))
        rgb.listen(lambda image: self.got.__setitem__("rgb", np.frombuffer(image.raw_data, np.uint8).reshape(H, W, 4)[..., :3]))
        depth.listen(lambda image: self.got.__setitem__("depth", np.frombuffer(image.raw_data, np.float32).reshape(H, W)))
        frame = self.tick(dt)
        rgb.stop()
        depth.stop()
        if len(self.got) < 2:
            raise RuntimeError(f"no picture in frame {frame}: {sorted(self.got)}")
        return self.got["rgb"], self.got["depth"], frame


def steps(dt: float) -> list[float]:
    n = max(int(math.ceil(dt / TICK_S - 1e-9)), 1)
    return [dt / n] * n


def focus_of(shot, s: float):
    pose = shot.camera(s)
    return shot.focus or pose.target[:2]


def shoot(film: Film, world: World, k: int, folder: Path, log, every: int, warm: bool) -> None:
    shot, actors = film.shots[k], film.actors(film.shots[k].run)
    n = film.frames_of(k)
    begin = time.perf_counter()

    def place(s: float, t: float) -> int:
        pose = shot.camera(s)
        rows = actors.at(t, pose.eye(), pose.target, MODEL_REACH)
        return world.world.set_props(rows)

    t = shot.time(0.0)
    if shot.still:
        place(0.0, t)
    elif warm:
        world.focus(focus_of(shot, 0.0))
        place(0.0, t)
        world.world.wait_until_loaded(600)
        for dt in steps(WARM_S):
            world.tick(dt)
    disk, saved = ThreadPoolExecutor(3), []
    last = t if warm or shot.still else shot.time(0.0) - 1.0 / FPS
    for i in range(0, n, every):
        s = i / FPS
        now = shot.time(s)
        if shot.fly:
            world.focus(focus_of(shot, s))
        dts = steps(now - last) if now - last > 1e-6 else [1e-3 if shot.still or i == 0 else 1.0 / FPS]
        at = last
        for dt in dts[:-1]:
            at += dt
            place(s, at)
            world.tick(dt)
        props = place(s, now)
        rgb, depth, frame = world.picture(shot.camera(s), dts[-1])
        saved.append(disk.submit(save_picture, folder, film.name(k, s), rgb, np.where(depth > 49_000.0, np.inf, depth)))
        life = world.world.get_ambient_traffic()
        log.write(json.dumps({"shot": shot.name, "picture": film.name(k, s), "run": shot.run, "run_s": round(now, 4), "step_s": round(now - last, 4),
                              "core_step_s": round(sum(dts), 4), "core_frame": frame, "core_s": round(world.time, 4),
                              "cars": life["vehicles_now"], "people": life["walkers_now"], "props": props}) + "\n")
        log.flush()
        last = now
        while len(saved) > 6 or (i + every >= n and saved):
            saved.pop(0).result()
    print(f"{shot.name}: {len(range(0, n, every))} pictures in {time.perf_counter() - begin:.0f} s", flush=True)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--runs", type=Path, default=RUNS)
    p.add_argument("--out", type=Path, default=OUT / "pictures")
    p.add_argument("--port", type=int, default=2030)
    p.add_argument("--shots", nargs="+", help="only these shots, by the number their name begins with")
    p.add_argument("--every", type=int, default=1, help="every Nth picture only")
    args = p.parse_args()
    film = Film(args.runs, None)
    for run in {s.run for s in film.shots}:
        film.actors(run).write_stations()
    from tools.demo_video.scenes import config

    world = World(args.port, config(args.runs / "delivery")["city"]["usd"]["origin_m"])
    args.out.mkdir(parents=True, exist_ok=True)
    before = None                                         # the shot whose end the simulation stands at
    with open(args.out / "live.jsonl", "a") as log:
        for k, shot in enumerate(film.shots):
            if args.shots and shot.slug not in args.shots:
                continue
            if all(depth_path(args.out, film.name(k, i / FPS)).exists() for i in range(0, film.frames_of(k), args.every)):
                continue
            shoot(film, world, k, args.out, log, args.every, warm=not (before == k - 1 and film.goes_on(k)))
            before = k
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
