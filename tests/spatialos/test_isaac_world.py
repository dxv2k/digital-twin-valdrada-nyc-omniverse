"""IsaacWorld and its overlay without Isaac Sim (spec M5): a plain USD stage stands in for the application."""
import numpy as np
import pytest

pytest.importorskip("pxr")

from pxr import Usd, UsdGeom  # noqa: E402

from spatialos.config import load_config  # noqa: E402
from spatialos.isaac.bridge import DRONES, Frame  # noqa: E402
from spatialos.isaac.isaac_world import IsaacWorld  # noqa: E402
from spatialos.isaac.overlay import CLOSED, VALID_LATER, VALID_NOW, claimed_voxels  # noqa: E402
from spatialos.kernel.calls import ActorState  # noqa: E402
from spatialos.run import Sim  # noqa: E402

CITY_ORIGIN = (-1200.0, -2600.0, 3.52)


class City:
    """The parts of bridge.KitCity the world uses. Remembers what the stage showed whenever Kit was stepped."""

    def __init__(self, up="Y", mpu=1.0) -> None:
        self.stage = Usd.Stage.CreateInMemory()
        UsdGeom.SetStageUpAxis(self.stage, up)
        self.frame = Frame(CITY_ORIGIN, mpu, up)
        self.shown = []

    def frames(self, n: int) -> None:
        pi = UsdGeom.PointInstancer(self.stage.GetPrimAtPath(DRONES))
        self.shown.append((n, np.array(pi.GetPositionsAttr().Get(), dtype=float).reshape(-1, 3)))


def _cfg(**over):
    return load_config("s_small", {"condition": "E", "scenario": {"warmup_s": 60, "measure_s": 240}, **over})


def test_same_metrics_and_events_as_the_stub_world():
    stub, isaac = Sim(_cfg()), Sim(_cfg(), make_world=lambda c, g, s: IsaacWorld(c, g, s, City()))
    a, b = stub.run(), isaac.run()
    assert a["metrics"] == b["metrics"]
    assert a["metrics"]["flights_completed"] > 0
    assert stub.kernel.events.records == isaac.kernel.events.records


@pytest.mark.parametrize("up, mpu", [("Y", 1.0), ("Z", 0.01)])
def test_isaac_sim_is_stepped_once_per_tick_with_the_positions_of_that_tick(up, mpu):
    city = City(up, mpu)
    sim = Sim(_cfg(isaac={"frames_per_tick": 3}), make_world=lambda c, g, s: IsaacWorld(c, g, s, city))
    seen = []
    radar = sim.kernel.push_detections
    sim.kernel.push_detections = lambda *a: (seen.append(sim.world.true_states()[1].copy()), radar(*a))
    for _ in range(60):
        sim.step_tick()
    assert len(city.shown) == 60 and {n for n, _ in city.shown} == {3}
    assert any(len(p) for p in seen)
    for (_, shown), true in zip(city.shown, seen):          # no lag: the scene is at the state the sensors read
        p = shown * mpu
        enu = np.column_stack([p[:, 0], -p[:, 2], p[:, 1]]) if up == "Y" else p
        assert np.allclose(enu - CITY_ORIGIN, true, atol=1e-2)


def test_overlay_shows_the_nearest_claimed_voxels_once_each():
    sim = Sim(_cfg())
    high = lambda: [fid for fid, a in sim.actors.items() if a.airborne and sim.world.own_state(fid)[2] > 30]
    while len(high()) < 3:
        sim.step_tick()
    lost = high()[0]
    sim.faults.force_lost_link(lost)
    actor = sim.actors[lost].lib.id
    while sim.kernel.actor_state(actor) != ActorState.LOST:
        sim.step_tick()
    sim.step_tick()
    kernel, grid, eye = sim.kernel, sim.grid, (0.0, 0.0, 300.0)
    centers, kind = claimed_voxels(kernel, grid, eye, 10**9)
    cells = [tuple(c) for c in grid.voxels_of(centers).tolist()]
    assert len(cells) == len(set(cells)) and {VALID_NOW, VALID_LATER, CLOSED} == set(kind.tolist())
    for (ix, iy, iz), k in zip(cells, kind.tolist()):
        if k == VALID_NOW:
            assert kernel.space.occupied_at(grid.vid(ix, iy, iz), kernel.now) > 0
    near, _ = claimed_voxels(kernel, grid, eye, 50)
    dist = lambda p: np.linalg.norm(p - np.array(eye), axis=1)
    assert len(near) == 50 and dist(near).max() <= np.sort(dist(centers))[49] + 1e-9
