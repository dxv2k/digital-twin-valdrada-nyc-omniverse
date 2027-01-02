"""Takes the pictures of the film in the running Omniverse city: one colour and one depth picture per frame, with the cars and
people of the Valdrada core, and the UAVs (and the JuPedSim crowd) of a run where that run has them.

    tools/live_city.sh start --lat 40.7600 --lon -73.9800                    # core + Isaac Sim on GPU 1, 10 to 15 minutes
    PYTHONPATH=os uv run --group crowd --with moderngl==5.12.0 --with-editable PythonAPI python -m sos.omni.stage [--shots real] [--every 30]
    tools/live_city.sh stop

Pictures that exist are kept, a shot is taken again from its start unless it is complete. `live.jsonl` beside them has a row
per picture: which second of which run, and how many cars, people and UAVs were in the scene.
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from sos.omni.data import UavRun
from sos.omni.shots import ORIGIN, Shot
from tools.demo_video.live import World
from tools.demo_video.pictures import depth_path, save_picture

FPS = 30
CARS = 300
WARM_S = 30.0                              # the streets fill before a shot
CYCLE_S = 40.0
REACH_M, MOST = 1500.0, 140                # UAV models drawn: the nearest ones, farther away they are below a pixel
FIRST_PAD, PAD_M = 200_000, 0.15           # prop ids of the landing pads; height of their platform
TILT = 0.6                                 # degrees nose down per m/s


def uav_rows(run: UavRun, t: float, eye) -> list[list]:
    """The UAVs near the camera as props of the simulation, at true size."""
    fids, pos, vel = run.at(t)
    far = np.linalg.norm(pos - np.asarray(eye), axis=1)
    rows = []
    for i in np.argsort(far)[:MOST].tolist():
        if far[i] > REACH_M:
            break
        speed = float(np.hypot(*vel[i, :2]))
        x, y, z = (pos[i] + ORIGIN).tolist()
        z += PAD_M * max(1.0 - pos[i, 2] / 6.0, 0.0)            # the run has its pads on the ground, the model is 15 cm high
        rows.append([int(fids[i]), "drone_small_parcel", round(x, 4), round(y, 4), round(z, 4), round(float(np.degrees(np.arctan2(vel[i, 1], vel[i, 0]))) if speed > 0.5 else 0.0, 2),
                     round(-TILT * speed, 2), 0.0, int(np.abs(vel[i]).max() > 0.3)])
    pads = np.unique(run.flights[:, 6:9], axis=0)
    near = np.nonzero(np.linalg.norm(pads - np.asarray(eye), axis=1) < REACH_M)[0]
    return rows + [[FIRST_PAD + i, "pad_small", *(round(v, 4) for v in (pads[i] + ORIGIN).tolist()), 0.0, 0.0, 0.0, 0] for i in near.tolist()]


class Stage:
    def __init__(self, port: int, runs: Path, tracks: Path | None, paving: Path) -> None:
        self.live = World(port, ORIGIN)
        self.world, self.tw = self.live.world, self.live.tw
        self.runs_dir, self.runs = runs, {}
        self.tracks = None
        if tracks is not None:
            from spatialos.crowd.tracks import Tracks

            self.tracks = Tracks(tracks)
        self.paving = [json.loads(paving.read_text())] if paving.exists() else []

    def run(self, name: str) -> UavRun:
        if name not in self.runs:
            self.runs[name] = UavRun(self.runs_dir / name)
        return self.runs[name]

    def place(self, shot: Shot, s: float) -> int:
        """Puts the UAVs and the crowd where their runs have them at second s of the shot; returns the people of the crowd."""
        rows = list(self.paving)
        if shot.run:
            rows += uav_rows(self.run(shot.run), shot.time(s), shot.camera(s).eye())
        self.world.set_props(rows)
        if not shot.crowd:
            return 0
        from tools.demo_video.crowd_live import people

        crowd = self.tracks.at(self.crowd_s)
        self.world.set_crowd(people(crowd))
        return len(crowd)

    def phase(self) -> float:
        """Second of the 40 s signal cycle in the core (tools/demo_video/crowd_live.py)."""
        light = self.world.get_traffic_light_state(90.0)
        return {"green": 15.0, "yellow": 18.0, "red": CYCLE_S}[light.state] - light.time_left

    def shoot(self, shot: Shot, folder: Path, log, every: int, first: float, count: int | None) -> None:
        wanted = range(round(first * FPS), 1 if shot.still else round(shot.seconds * FPS), every)[:count]
        if all(depth_path(folder, f"{shot.name}/{i:04d}").exists() for i in wanted):
            return
        self.live.focus(shot.camera(0.5 * shot.seconds).target[:2])
        if not shot.crowd:
            self.world.set_crowd([])
        self.world.set_ambient_traffic(vehicles=CARS, walkers=0 if shot.crowd else shot.people)
        # the crowd runs at the second of the cycle at which its signals are those of the core, so people cross on WALK
        self.crowd_s = shot.crowd_t0 + (self.phase() - self.tracks.t0 - shot.crowd_t0) % CYCLE_S if shot.crowd else None
        self.place(shot, first)
        self.world.wait_until_loaded(600)
        for _ in range(round(WARM_S / 0.1)):
            if shot.crowd:
                self.crowd_s += 0.1
                self.place(shot, first)
            self.live.tick(0.1)
        disk, saved, begin = ThreadPoolExecutor(3), [], time.perf_counter()
        for i in wanted:
            s = i / FPS
            if shot.crowd:
                self.crowd_s += 1.0 / FPS
            crowd = self.place(shot, s)
            rgb, depth, frame = self.live.picture(shot.camera(s), 1.0 / FPS)
            name = f"{shot.name}/{i:04d}"
            saved.append(disk.submit(save_picture, folder, name, rgb, np.where(depth > 49_000.0, np.inf, depth)))
            life = self.world.get_ambient_traffic()
            log.write(json.dumps({"picture": name, "run": shot.run, "run_s": round(shot.time(s), 3), "core_frame": frame, "cars": life["vehicles_now"],
                                  "people": life["walkers_now"], "crowd": crowd, "crowd_s": round(self.crowd_s, 3) if shot.crowd else None}) + "\n")
            log.flush()
            while len(saved) > 6:
                saved.pop(0).result()
        for job in saved:
            job.result()
        print(f"{shot.name}: {len(wanted)} pictures, {(time.perf_counter() - begin) / len(wanted):.2f} s each", flush=True)


def main() -> int:
    from sos.omni.scenes import SHOTS

    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--port", type=int, default=2030)
    p.add_argument("--runs", type=Path, default=Path("os/runs/film"))
    p.add_argument("--tracks", type=Path, help=".atrk of the crowd")
    p.add_argument("--paving", type=Path, default=Path("out/props/crowd_paving.json"))
    p.add_argument("--out", type=Path, default=Path("out/os-film/pictures"))
    p.add_argument("--shots", nargs="+", default=[s.name for s in SHOTS])
    p.add_argument("--every", type=int, default=1)
    p.add_argument("--first", type=float, default=0.0)
    p.add_argument("--count", type=int)
    args = p.parse_args()
    stage = Stage(args.port, args.runs, args.tracks, args.paving)
    args.out.mkdir(parents=True, exist_ok=True)
    with open(args.out / "live.jsonl", "a") as log:
        for shot in SHOTS:
            if shot.name in args.shots and not shot.picture_of:
                stage.shoot(shot, args.out, log, args.every, args.first, args.count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
