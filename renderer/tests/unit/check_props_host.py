#!/usr/bin/env python3
"""Host check (no Kit, no GPU) of props, from the Python API through the real core to a stub renderer's USD stage.

    uv run --no-project --with-requirements core/requirements.txt --with usd-core python renderer/tests/unit/check_props_host.py

`World.set_props` replaces the set; the next tick's render.state carries it, later ones do not until it changes; a second
renderer gets the whole set; `props.PropPool` puts the model where the API said, looks along the yaw, turns the rotors by
the simulation's time and parks what is gone.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path[:0] = [str(HERE.parents[1]), str(REPO / "PythonAPI")]

import spatialtwin                                                                  # noqa: E402
from check_against_core import _port_open, _stop_process, _tail                     # noqa: E402
from pxr import Gf, Usd, UsdGeom                                                    # noqa: E402
from valdrada_omni.client import RendererClient                                     # noqa: E402
from valdrada_omni.props import PropPool                                            # noqa: E402

PORT = 2041
MODEL = """#usda 1.0
(
    defaultPrim = "Model"
    metersPerUnit = 1
    upAxis = "Y"
)
def Xform "Model"
{
    def Xform "RotorA"
    {
        custom float spinDegPerS = 90
        double3 xformOp:translate = (1, 0.5, 2)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }
}
"""
failed = []


def check(name: str, ok: bool, detail="") -> None:
    failed.extend([] if ok else [name])
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail != "" else ""), flush=True)


class Stub:
    """A renderer that keeps what its states carried and draws the props on an in-memory stage."""

    def __init__(self, folder: Path) -> None:
        self.carried: dict[int, list | None] = {}           # state frame -> its key `props`
        self.log: list[str] = []
        self.pool = PropPool(Usd.Stage.CreateInMemory(), folder, fabric=False, log=self.log.append)
        self.client = RendererClient(port=PORT, handlers={"on_state": self.on_state}, log=lambda m: print("    ", m) if "failed" in m else None)

    def on_state(self, table) -> None:
        self.pool.on_state(table)
        self.carried[table.diff.frame] = self.client.state_events[-1][1].props

    def wait(self, frame: int) -> None:
        end = time.monotonic() + 10
        while frame not in self.carried and time.monotonic() < end:
            time.sleep(0.01)

    def matrix(self, prop_id: int, child: str = "") -> Gf.Matrix4d:
        prim = self.pool.stage.GetPrimAtPath(self.pool.path_for(prop_id) + child)
        return UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())


def near(a, b, eps: float = 1e-3) -> bool:
    return all(abs(x - y) < eps for x, y in zip(a, b))


def main() -> int:
    if _port_open("127.0.0.1", PORT):
        print(f"FATAL: something already listens on {PORT}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(dir="/dev/shm") as tmp:
        (Path(tmp) / "box.usda").write_text(MODEL)
        log = Path(tmp) / "core.log"
        core = subprocess.Popen([sys.executable, str(REPO / "core/serve.py"), "--port", str(PORT)], cwd=REPO,
                                stdout=log.open("w"), stderr=subprocess.STDOUT, start_new_session=True,
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        first, second = Stub(Path(tmp)), Stub(Path(tmp))
        try:
            world = spatialtwin.Client(port=PORT, timeout=300).get_world()
            world.apply_settings(spatialtwin.WorldSettings(True, 1 / 30))
            first.client.start()
            end = time.monotonic() + 30
            while first.client.hello is None and time.monotonic() < end:
                time.sleep(0.05)
            world.tick()
            rows = [(7, "box", 10.0, 20.0, 30.0, 90.0, 0.0, 0.0, 1), (8, "box", 1.0, 2.0, 3.0, 0.0, 30.0, 0.0, 0),
                    (9, "gone", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0)]
            check("set_props returns the number of props", world.set_props(rows) == 3)
            frame = world.tick() - 1                        # a state carries the number of the frame before its tick
            first.wait(frame)
            check("the next tick's state carries the set", len(first.carried.get(frame) or ()) == 3)
            m = first.matrix(7)
            check("position: east, north, up -> x, z = -north, y", near(m.ExtractTranslation(), (10, 30, -20)), m.ExtractTranslation())
            check("yaw 90 looks north", near(m.TransformDir(Gf.Vec3d(0, 0, 1)), (0, 0, -1)))
            check("yaw 90 has its left in the west", near(m.TransformDir(Gf.Vec3d(1, 0, 0)), (-1, 0, 0)))
            nose = first.matrix(8).TransformDir(Gf.Vec3d(0, 0, 1))
            check("pitch 30 lifts the nose, yaw 0 looks east", near(nose, (0.8660, 0.5, 0)), nose)
            check("a missing model is reported once and not drawn", first.pool.path_for(9) is None
                  and sum("ERROR" in s for s in first.log) == 1)
            angles = []
            for _ in range(2):
                frame = world.tick() - 1
                first.wait(frame)
                check("a state without a change carries no props", first.carried.get(frame, 0) is None)
                blade = first.matrix(7, "/RotorA").TransformDir(Gf.Vec3d(1, 0, 0))
                angles.append((first.client.table.diff.timestamp, blade))
            turned = Gf.Rotation(angles[0][1], angles[1][1]).GetAngle()
            check("a rotor turns by its speed times the time", abs(turned - 90 * (angles[1][0] - angles[0][0])) < 0.01, turned)
            check("the rotor stays on its arm", near(first.matrix(7, "/RotorA").ExtractTranslation(), (9, 30.5, -22)))
            check("spin 0 stands still", near(first.matrix(8, "/RotorA").TransformDir(Gf.Vec3d(1, 0, 0)), (0, 0, -1)))
            second.client.start()
            end = time.monotonic() + 30
            while second.client.hello is None and time.monotonic() < end:
                time.sleep(0.05)
            frame = world.tick() - 1
            second.wait(frame)
            check("a new renderer gets the whole set", second.pool.path_for(7) is not None and first.carried.get(frame, 0) is None)
            path = first.pool.path_for(7)
            world.set_props(rows[1:2])
            frame = world.tick() - 1
            first.wait(frame)
            y = UsdGeom.Xformable(first.pool.stage.GetPrimAtPath(path)).ComputeLocalToWorldTransform(0).ExtractTranslation()[1]
            check("a prop that left the set is parked under the ground", first.pool.path_for(7) is None and y < -1000)
            for bad in ([(1, "box", 0, 0, 0, 0, 0, 0)], [(1, "../box", 0, 0, 0, 0, 0, 0, 0)], [rows[0], rows[0]]):
                try:
                    world.set_props(bad)
                    check("a bad row is refused", False, bad)
                except spatialtwin.SpatialTwinError as e:
                    check("a bad row is refused", e.code == "bad_request", e)
        except Exception:
            print(_tail(log), file=sys.stderr)
            raise
        finally:
            first.client.stop()
            second.client.stop()
            _stop_process(core)
    print(f"{len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
