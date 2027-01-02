"""One run with Isaac Sim as the city, or the frame-rate test (spec M5). Inside Isaac Sim's Python only:

    tools/isaac.sh -m spatialos.isaac.run_isaac --scenario nyc_small_high --condition E --seed 1 --out runs/m5/isaac_E_1
        [--pictures FIRST LAST --eye X Y Z --target X Y Z]      one PNG per tick with drones and claimed voxels
    tools/isaac.sh -m spatialos.isaac.run_isaac --scenario nyc_small_high --bench 1000 5000 10000 --out runs/m5/bench

The same runner, kernel, actors and evaluator as `spatialos.run`; only the world object differs.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from spatialos.config import grid_of, load_config, rng_stream


def bench(cfg, city, counts: list[int], frames: int, warmup: int = 60, pictures: int = 60) -> list[dict]:
    """Every frame moves every instance and renders one 1920 x 1080 picture of the city: wall time of the write and of
    the frame, then the rate of pictures that are also read back."""
    from spatialos.isaac.bridge import DRONES, Instancer, drone_mesh
    from spatialos.isaac.overlay import DRONE_RGB

    grid = grid_of(cfg)
    size = np.array(grid.size_m)
    low = grid.cruise_layers[0] * grid.sz
    drones = Instancer(city, DRONES, DRONE_RGB, drone_mesh(), emissive=float(cfg["isaac"]["drone_emissive"]))
    city.capture()
    rng = rng_stream(int(cfg["seed"]), "bench")
    rows = []
    for n in [0, *counts]:
        pos = rng.random((n, 3)) * (size - (0, 0, low)) + (0, 0, low)
        angle = rng.random(n) * 2 * np.pi
        step = np.column_stack([np.cos(angle), np.sin(angle), np.zeros(n)]) * 15.0 / 30.0
        color = np.zeros(n, dtype=np.int32)
        def move() -> None:
            pos[:, :2] = (pos[:, :2] + step[:, :2]) % size[:2]
            drones.set(pos, angle, color, 1.0)

        write, total = [], []
        for i in range(warmup + frames):
            t0 = time.perf_counter()
            move()
            t1 = time.perf_counter()
            city.frames(1)
            if i >= warmup:
                write.append(1e3 * (t1 - t0))
                total.append(1e3 * (time.perf_counter() - t0))
        t0 = time.perf_counter()
        for _ in range(pictures):
            move()
            city.capture(0)
        read = time.perf_counter() - t0
        rows.append({"instances": n, "frames": frames, "fps": round(1e3 * frames / sum(total), 2),
                     "frame_ms_median": round(float(np.median(total)), 2), "frame_ms_p95": round(float(np.percentile(total, 95)), 2),
                     "write_ms_median": round(float(np.median(write)), 2), "pictures_per_s": round(pictures / read, 2)})
        print(json.dumps(rows[-1]), flush=True)
    return rows


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="spatialos.isaac.run_isaac", description=__doc__.partition("\n")[0])
    p.add_argument("--scenario", default="nyc_small_high")
    p.add_argument("--condition", choices=list("ABCDE"), default="E")
    p.add_argument("--seed", type=int, nargs="+", default=[1], help="one run per seed, <out>_<seed> when there are several")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--ticks", type=int)
    p.add_argument("--bench", type=int, nargs="+", metavar="N", help="frame rate at these instance counts instead of a run")
    p.add_argument("--frames", type=int, default=300, help="measured frames per instance count")
    p.add_argument("--pictures", type=int, nargs=2, metavar=("FIRST", "LAST"), help="ticks to take a picture of")
    p.add_argument("--eye", type=float, nargs=3)
    p.add_argument("--target", type=float, nargs=3)
    p.add_argument("--fov", type=float, default=30.0)
    p.add_argument("--no-overlay", action="store_true", help="do not draw claimed voxels")
    p.add_argument("--set", nargs="+", action="extend", default=[], metavar="A.B=C")
    args = p.parse_args(argv)

    from spatialos.isaac.bridge import KitCity, Instancer, log, voxel_mesh
    from spatialos.isaac.isaac_world import IsaacWorld
    from spatialos.isaac.overlay import VOXEL_RGB, claimed_voxels, drone_colors
    from spatialos.run import Sim

    cfg = load_config(args.scenario, [f"condition={args.condition}", *args.set])
    grid = grid_of(cfg)
    settings = None
    if cfg["isaac"]["radar"] == "rtx":
        from spatialos.isaac.rtx_radar import APP_SETTINGS as settings
    city = KitCity(cfg, settings=settings)
    city.open()
    sx, sy, sz = grid.size_m
    eye = args.eye or (0.5 * sx + 0.35 * sx, -1.15 * sy, sz + 0.75 * sy)
    target = args.target or (0.5 * sx, 0.45 * sy, 0.45 * sz)
    city.set_camera(eye, target, args.fov)
    if args.bench:
        rows = bench(cfg, city, args.bench, args.frames)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "bench.json").write_text(json.dumps(rows, indent=1) + "\n")
        city.close()
        return 0

    if cfg["isaac"]["radar"] != "rtx":                # beside a camera's render product the RTX radars return nothing
        city.attach()                                 # every tick renders the camera's picture
    voxels = None
    for seed in args.seed:
        out = args.out if len(args.seed) == 1 else args.out.with_name(f"{args.out.name}_{seed}")
        run_cfg = load_config(args.scenario, [f"condition={args.condition}", f"seed={seed}", *args.set])
        sim = Sim(run_cfg, out, make_world=lambda c, g, s: IsaacWorld(c, g, s, city))
        sim.world.colors = lambda ids: drone_colors(sim.kernel, sim.actors, ids)
        ticks = args.ticks or round((float(run_cfg["scenario"]["warmup_s"]) + float(run_cfg["scenario"]["measure_s"])) / sim.tick_s)
        t0 = time.perf_counter()
        for _ in range(ticks):
            sim.step_tick()
            now = sim.kernel.now
            if now % 300 == 0 or now in (1, 10, 50):
                log(f"seed {seed}: tick {now}, {time.perf_counter() - t0:.0f} s", *sim.world.radar_log[-1:])
            if args.pictures and args.pictures[0] <= now <= args.pictures[1]:
                from PIL import Image

                if not args.no_overlay:
                    voxels = voxels or Instancer(city, "/Spatialos/Voxels", VOXEL_RGB, voxel_mesh(grid.voxel_size),
                                                 emissive=0.35, opacity=0.18)
                    centers, kind = claimed_voxels(sim.kernel, grid, eye, int(run_cfg["isaac"]["max_voxels"]))
                    voxels.set(centers, np.zeros(len(centers)), kind, 1.0)
                sim.world.push()
                (out / "pictures").mkdir(exist_ok=True)
                Image.fromarray(city.capture()[0]).save(out / "pictures" / f"{now:05d}.png")
        result = sim.finish()
        m = result["metrics"]
        if run_cfg["isaac"]["radar"] == "stub_los":
            n, seen = np.array(sim.world.radar_log).sum(axis=0).tolist()
            log(f"line of sight: {seen} of {n} stub detections kept")
            (out / "radar.json").write_text(json.dumps({"detections": n, "in_sight": seen}) + "\n")
        elif sim.world.radar_log:
            n, seen, false, stub_seen, stub_false = np.array(sim.world.radar_log).sum(axis=0).tolist()
            radar = {"ticks": ticks, "wall_s": round(time.perf_counter() - t0, 1), "drone_ticks": n, "rtx_seen": seen / n, "rtx_false_per_tick": false / ticks,
                     "stub_seen": stub_seen / n, "stub_false_per_tick": stub_false / ticks}
            (out / "radar.json").write_text(json.dumps(radar, indent=1) + "\n")
            log("radar", json.dumps(radar))
        log(f"seed {seed}: {ticks} ticks in {time.perf_counter() - t0:.0f} s, {sim.world.pushes} pushes; "
            f"completed {m['flights_completed']} given up {m['flights_rejected']} intrusions {m['intrusions']} collisions {m['collisions']}")
    city.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
