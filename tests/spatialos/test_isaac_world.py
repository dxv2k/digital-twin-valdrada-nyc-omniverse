"""IsaacWorld and its overlay without Isaac Sim (spec M5): a plain USD stage stands in for the application."""
import numpy as np
import pytest

pytest.importorskip("pxr")

from pxr import Usd, UsdGeom  # noqa: E402

from spatialos.config import load_config  # noqa: E402
from spatialos.grid import Grid  # noqa: E402
from spatialos.isaac.bridge import DRONES, Frame  # noqa: E402
from spatialos.isaac.isaac_world import IsaacWorld, in_sight  # noqa: E402
from spatialos.isaac.rtx_radar import detections  # noqa: E402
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
        size = np.array(pi.GetScalesAttr().Get(), dtype=float).reshape(-1, 3)[:, 0]
        self.shown.append((n, np.array(pi.GetPositionsAttr().Get(), dtype=float).reshape(-1, 3)[size >= 1.0]))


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


def test_radar_returns_of_the_city_are_dropped_and_the_rest_is_clustered():
    grid = Grid(10, 10, 12, 20.0, 20.0, 10.0)
    static = np.zeros(grid.shape, dtype=bool)
    static[5, 5, :6] = True                                                  # x 100 to 120, y 100 to 120, z 0 to 60
    drone_a, drone_b = (52.0, 52.0, 45.0), (150.0, 30.0, 85.0)
    points = np.array([
        (51.0, 51.5, 44.0), (53.0, 52.5, 46.0), drone_b,                     # two returns of one drone, one of another
        (99.0, 110.0, 30.0), (110.0, 110.0, 61.5),                           # a wall and a roof, each a little off
        (40.0, 160.0, 0.5), (250.0, 50.0, 50.0)])                            # the ground; outside the grid
    pos, radial = detections(points, np.array([4.0, 6.0, -3.0, 0.0, 0.0, 0.0, 9.0]), static, grid,
                             clear_m=3.0, cell_m=10.0, ground_m=2.0)
    order = np.argsort(pos[:, 0])
    assert np.allclose(pos[order], [drone_a, drone_b])
    assert radial[order].tolist() == [5.0, -3.0]
    assert [len(a) for a in detections(np.empty((0, 3)), np.empty(0), static, grid, 3.0, 5.0, 2.0)] == [0, 0]


def test_a_building_between_tower_and_drone_hides_the_drone():
    grid = Grid(20, 5, 12, 20.0, 20.0, 10.0)
    static = np.zeros(grid.shape, dtype=bool)
    static[10, :, :6] = True                                                 # a wall 60 m high at x 200 to 220
    static[1, 2, :2] = True                                                  # the building the tower stands on
    tower = (30.0, 50.0, 15.0)
    targets = np.array([(190.0, 50.0, 15.0),                                 # before the wall
                        (390.0, 50.0, 15.0),                                 # behind it
                        (390.0, 50.0, 115.0),                                # high enough to be seen over it
                        (210.0, 50.0, 55.0)])                                # noise put it into the wall itself
    assert in_sight(np.tile(tower, (4, 1)), targets, static, grid, 5.0).tolist() == [True, False, True, True]
