#!/usr/bin/env python3
"""Host check (no Kit, no GPU) of the crowd, from the Python API through the real core to a renderer's actor table.

    uv run --no-project --with-requirements core/requirements.txt python renderer/tests/unit/check_crowd_host.py

`World.set_crowd` replaces the crowd: the next tick's frame block carries exactly its people as WALKER rows, more of them
than the core's 700 walkers, and none of the core's own; cars that see a person ahead stop.
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path[:0] = [str(HERE.parents[1]), str(REPO / "PythonAPI")]

import numpy as np                                                                  # noqa: E402
import spatialtwin                                                                  # noqa: E402
from check_against_core import _port_open, _stop_process, _tail                     # noqa: E402
from valdrada_omni.client import RendererClient                                     # noqa: E402

PORT = 2042
FIRST = 2_000_000
failed = []


def check(name: str, ok: bool, detail="") -> None:
    failed.extend([] if ok else [name])
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail != "" else ""), flush=True)


def main() -> int:
    if _port_open("127.0.0.1", PORT):
        print(f"FATAL: something already listens on {PORT}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "core.log"
        core = subprocess.Popen([sys.executable, str(REPO / "core/serve.py"), "--port", str(PORT),
                                 "--start-lat", "40.7590", "--start-lon", "-73.9845"], cwd=REPO,
                                stdout=log.open("w"), stderr=subprocess.STDOUT, start_new_session=True,
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        states: dict[int, tuple[np.ndarray, dict]] = {}

        def on_state(table) -> None:
            walkers = table.walkers.copy()
            states[table.diff.frame] = walkers, {int(i): dict(table.static[int(i)]) for i in walkers["id"]}

        renderer = RendererClient(port=PORT, handlers={"on_state": on_state}, log=lambda m: print("    ", m) if "failed" in m else None)

        def tick(world) -> tuple[np.ndarray, dict]:
            frame = world.tick() - 1                        # a state carries the number of the frame before its tick
            end = time.monotonic() + 20
            while frame not in states and time.monotonic() < end:
                time.sleep(0.01)
            return states[frame]

        try:
            world = spatialtwin.Client(port=PORT, timeout=300).get_world()
            world.apply_settings(spatialtwin.WorldSettings(True, 1 / 30))
            world.wait_until_loaded(300)
            renderer.start()
            end = time.monotonic() + 30
            while renderer.hello is None and time.monotonic() < end:
                time.sleep(0.05)
            for _ in range(20):
                walkers, _ = tick(world)
            check("before: the core draws its own walkers", len(walkers) > 0 and (walkers["id"] < FIRST).all(), len(walkers))

            rng = np.random.default_rng(1)
            n = 1500
            at = np.column_stack([rng.uniform(-1300, -1100, n), rng.uniform(-2900, -2600, n), np.full(n, 3.52)])
            yaw, v = rng.uniform(-180, 180, n), rng.uniform(0, 1.6, n)
            rows = [(i, *p, a, s) for i, (p, a, s) in enumerate(zip(at.tolist(), yaw.tolist(), v.tolist()))]
            check("set_crowd returns the number of people", world.set_crowd(rows) == n)
            check("the ambient walkers' target is 0", world.get_ambient_traffic()["walkers"] == 0)
            w, static = tick(world)
            w = np.sort(w, order="id")
            check("walker rows out = crowd rows in, no other walker", (w["id"] == FIRST + np.arange(n)).all(), len(w))
            got = np.column_stack([w["x"], -w["z"], w["y"]])
            check("position: east, north, up -> x, -z, y", np.abs(got - at).max() < 1e-3, np.abs(got - at).max())
            ahead = np.column_stack([np.sin(w["yaw"]), -np.cos(w["yaw"])])          # tile yaw 0 looks along +z, south
            want = np.column_stack([np.cos(np.radians(yaw)), np.sin(np.radians(yaw))])
            check("heading: yaw 0 looks east, 90 north", np.abs(ahead - want).max() < 1e-4)
            check("speed and gait", np.abs(w["v"] - v).max() < 1e-5 and (w["amp"][v > 0.6] == 255).all() and (w["amp"][v < 1e-3] == 0).all())
            check("every person has an actor record", all(r["type"] == "walker" and 0 <= r["variant"] <= 1 for r in static.values()))

            world.set_crowd(rows[3:5])
            w, _ = tick(world)
            check("the next set replaces the crowd", sorted(w["id"].tolist()) == [FIRST + 3, FIRST + 4])
            world.set_crowd([])
            w, _ = tick(world)
            check("an empty set draws nobody", len(w) == 0)

            for _ in range(60):
                tick(world)
                cars = [a for a in renderer.table.vehicles if a["v"] > 5.0]
                if cars:
                    break
            car = max(cars, key=lambda a: a["v"])
            cid, cyaw = int(car["id"]), 2 * math.atan2(float(car["qy"]), float(car["qw"]))
            px, pz = float(car["x"]) + 20 * math.sin(cyaw), float(car["z"]) + 20 * math.cos(cyaw)
            world.set_crowd([(0, px, -pz, 3.4, 0.0, 0.0)])
            speed, gap = [], []
            for _ in range(240):
                tick(world)
                row = renderer.table.vehicles[renderer.table.vehicles["id"] == cid]
                if not len(row):
                    break
                speed.append(float(row["v"][0]))
                gap.append(math.hypot(float(row["x"][0]) - px, float(row["z"][0]) - pz))
            check("a car stops for a person of the crowd", min(speed) < 0.2 and min(gap) > 1.5,
                  f"{car['v']:.1f} -> {min(speed):.1f} m/s, closest {min(gap):.1f} m")
            world.set_crowd([])
            speed = []
            for _ in range(90):
                tick(world)
                speed += renderer.table.vehicles["v"][renderer.table.vehicles["id"] == cid].tolist()
            check("it drives on when the person is gone", max(speed) > 1.0, f"{max(speed):.1f} m/s")

            for bad in ([(1, 0, 0, 0, 0)], [(-1, 0, 0, 0, 0, 0)], [(1, 0, 0, "high", 0, 0)], [rows[0], rows[0]]):
                try:
                    world.set_crowd(bad)
                    check(f"refused: {bad[0]}", False)
                except spatialtwin.SpatialTwinError as error:
                    check("refused", True, error)
        except BaseException:
            print(_tail(log))
            raise
        finally:
            renderer.stop()
            _stop_process(core)
    print("FAILED: " + ", ".join(failed) if failed else "all checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
