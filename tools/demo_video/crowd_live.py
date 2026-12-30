"""Pictures of the crowd film: JuPedSim's people in the running Valdrada simulation, drawn by its Omniverse renderer.

    tools/live_city.sh start
    uv run --group crowd --with moderngl==5.12.0 --with-editable PythonAPI python -m tools.demo_video.crowd_live --tracks out/crowd/run1.atrk

Per tick: the people of the track file at that second go to `world.set_crowd`, then the core moves its cars. The track runs at
the same second of the 40 s signal cycle as the core, so people cross on WALK. `live.jsonl` has a row per picture.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np

from spatialos.crowd.tracks import Tracks
from tools.demo_video.crowd_shots import SHOTS, CrowdShot
from tools.demo_video.pictures import save_picture

FPS = 30
CYCLE = 40.0
CARS = 420
WARM_S = {"jupedsim": 12.0, "core": 45.0}
OUT = Path("out/crowd/film")


def people(rows: np.ndarray) -> list[tuple]:
    """Walker records -> rows of world.set_crowd."""
    yaw = np.degrees(rows["yaw"].astype(float)) - 90.0
    yaw = (yaw + 180.0) % 360.0 - 180.0
    return list(zip(rows["id"].tolist(), rows["x"].tolist(), (-rows["z"]).tolist(), rows["y"].tolist(), yaw.tolist(), rows["v"].tolist()))


class Stage:
    def __init__(self, port: int) -> None:
        from tools.demo_video.live import World

        self.live = World(port, (0.0, 0.0, 0.0))
        self.world, self.tw = self.live.world, self.live.tw
        self.world.set_ambient_traffic(vehicles=CARS, walkers=0)
        self.world.set_props([json.loads(Path("out/props/crowd_paving.json").read_text())])

    def phase(self) -> float:
        """Second of the signal cycle in the core."""
        s = self.world.get_traffic_light_state(90.0)          # the avenues: green 0-15, yellow 15-18, red 18-40
        return {"green": 15.0, "yellow": 18.0, "red": CYCLE}[s.state] - s.time_left

    def aim(self, sensor, eye, target) -> None:
        d = target - eye
        flat = math.hypot(d[0], d[1])
        sensor.set_transform(self.tw.Transform(self.tw.Location(*eye.tolist()),
                             self.tw.Rotation(pitch=math.degrees(math.atan2(d[2], flat)), yaw=math.degrees(math.atan2(d[1], d[0])))))

    def picture(self, shot: CrowdShot, s: float, dt: float):
        got = {}
        pair = self.live.camera(shot.fov)
        eye, target = shot.camera(s)
        for sensor, kind, dtype in zip(pair, ("rgb", "depth"), (np.uint8, np.float32)):
            self.aim(sensor, eye, target)
            sensor.listen(lambda image, kind=kind, dtype=dtype: got.__setitem__(kind, np.frombuffer(image.raw_data, dtype).reshape(image.height, image.width, -1)))
        frame = self.live.tick(dt)
        for sensor in pair:
            sensor.stop()
        if len(got) < 2:
            raise RuntimeError(f"no picture in frame {frame}: {sorted(got)}")
        return got["rgb"][..., :3], got["depth"][..., 0], frame

    def shoot(self, shot: CrowdShot, tracks: Tracks, begin: float, folder: Path, log, every: int, first: float, count: int | None) -> None:
        """begin: the earliest second of the track file the shot may start at."""
        n = round(shot.seconds * FPS)
        _, target = shot.camera(0.0)
        self.world.get_spectator().set_transform(self.tw.Transform(self.tw.Location(*target.tolist()), self.tw.Rotation()))
        warm = WARM_S[shot.crowd]
        if shot.crowd == "core":
            self.world.set_crowd([])
            self.world.set_ambient_traffic(vehicles=CARS, walkers=700)
        now = self.phase()
        if shot.phase is not None:                            # the picture begins at this second of the cycle
            warm += (shot.phase + first - now - warm) % CYCLE
        track = begin + (now - tracks.t0 - begin) % CYCLE     # the second of the track at which its lights are the core's

        def step(dt: float) -> None:
            nonlocal track
            track += dt
            if shot.crowd == "jupedsim":
                self.world.set_crowd(people(tracks.at(track)))

        for _ in range(round(warm / 0.1)):
            step(0.1)
            self.live.tick(0.1)
        t0 = time.perf_counter()
        wanted = range(round(first * FPS), n, every)[:count]
        for k, i in enumerate(wanted):
            for left in reversed(range(every if k else 1)):
                step(1 / FPS)
                if left:
                    self.live.tick(1 / FPS)
            name = f"{shot.name}/{i:04d}"
            rgb, depth, frame = self.picture(shot, i / FPS, 1 / FPS)
            save_picture(folder, name, rgb, np.where(depth > 49_000.0, np.inf, depth))
            life = self.world.get_ambient_traffic()
            log.write(json.dumps({"picture": name, "crowd": shot.crowd, "track_s": round(track, 4), "signal_s": round(self.phase(), 2), "core_frame": frame,
                                  "simulated": len(tracks.at(track)) if shot.crowd == "jupedsim" else life["walkers_now"], "cars": life["vehicles_now"]}) + "\n")
            log.flush()
        print(f"{shot.name}: {len(wanted)} pictures, {(time.perf_counter() - t0) / max(len(wanted), 1):.2f} s each", flush=True)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--tracks", type=Path, required=True)
    p.add_argument("--port", type=int, default=2030)
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--shots", nargs="+", default=[s.name for s in SHOTS])
    p.add_argument("--begin", type=float, default=0.0, help="second of the track file the first shot starts from; each next shot 40 s later")
    p.add_argument("--every", type=int, default=1)
    p.add_argument("--first", type=float, default=0.0, help="second of the shot of the first picture")
    p.add_argument("--count", type=int)
    args = p.parse_args()
    tracks = Tracks(args.tracks)
    stage = Stage(args.port)
    args.out.mkdir(parents=True, exist_ok=True)
    with open(args.out / "live.jsonl", "a") as log:
        for shot in SHOTS:
            if shot.name in args.shots:
                stage.shoot(shot, tracks, args.begin + 40.0 * SHOTS.index(shot), args.out, log, args.every, args.first, args.count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
