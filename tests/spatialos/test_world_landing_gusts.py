"""Landing on roofs and local gusts (DESIGN.md W8, W9, E6)."""
import numpy as np

from spatialos.config import grid_of, load_config
from spatialos.eval.evaluator import Evaluator
from spatialos.world.stub import StubWorld

CFG = load_config("s_small", ["world.wind_sigma=1.5", "seed=3"])
GRID = grid_of(CFG)
DT = 0.1
ROOF = (105.0, 105.0, 30.0)
NEXT_ROOF = (105.0 + GRID.sx, 105.0, 55.0)
BOX = (0.0, 0.0, 0.0, 200.0, 200.0, 120.0)


def make_world(cfg=CFG):
    return StubWorld(cfg, grid_of(cfg))


def run(world, steps):
    for _ in range(steps):
        world.step(DT)


def test_a_drone_lands_on_a_roof_rests_there_in_wind_and_is_not_airborne():
    w = make_world()
    w.set_landing([ROOF])
    ev = Evaluator(CFG, GRID, np.zeros(GRID.shape, dtype=bool))
    ev.set_landing([ROOF])
    w.spawn(1, (105.0, 105.0, 33.0))
    ev.sample(0.0, *w.true_states())
    assert ev.airborne_count() == 1
    w.set_velocity_setpoint(1, (0.0, 0.0, -3.0))
    run(w, 30)
    w.set_velocity_setpoint(1, (0.0, 0.0, 0.0))
    landed = w.own_state(1)
    assert landed[2] == ROOF[2]
    run(w, 100)
    assert w.own_state(1) == (*landed[:3], 0.0, 0.0, 0.0)
    ev.sample(13.0, *w.true_states())
    assert ev.airborne_count() == 0
    w.set_velocity_setpoint(1, (0.0, 0.0, 3.0))
    run(w, 20)
    assert w.own_state(1)[2] > ROOF[2] + 2.0


def test_neighbouring_roofs_have_their_own_height():
    w = make_world()
    w.set_landing([ROOF, NEXT_ROOF])
    w.spawn(1, (ROOF[0], ROOF[1], 0.0))  # spawn lifts to the floor of the column
    w.spawn(2, (NEXT_ROOF[0], NEXT_ROOF[1], 58.0))
    w.spawn(3, (500.0, 500.0, 0.0))
    w.set_velocity_setpoint(2, (0.0, 0.0, -3.0))
    run(w, 40)
    assert [w.own_state(i)[2] for i in (1, 2, 3)] == [ROOF[2], NEXT_ROOF[2], 0.0]


def test_gusts_blow_only_inside_the_box_and_the_time():
    w = make_world(load_config("s_small", ["world.wind_sigma=0"]))
    w.add_gusts(BOX, 1.0, 2.0, (4.0, -2.0), 0.0, 5.0)
    for drone, position in enumerate([(100.0, 100.0, 50.0), (300.0, 100.0, 50.0), (100.0, 100.0, 150.0),
                                      (100.0, 100.0, 0.0)]):
        w.spawn(drone, position)
    velocities = []
    for _ in range(30):
        w.step(DT)
        velocities.append([w.own_state(d)[3:5] for d in range(4)])
    v = np.array(velocities)
    assert (v[10:20, 0] == (4.0, -2.0)).all()
    assert not v[:10].any() and not v[20:].any()
    assert not v[:, 1:].any()  # beside the box, above it, resting on the ground


def fleet(gust_box, remove=()):
    """Positions by drone id after a run with more drones than the first pool holds."""
    w = make_world()
    if gust_box is not None:
        w.add_gusts(gust_box, 0.0, 100.0, (2.0, 0.0), 2.0, 3.0)
    for drone in range(100):
        w.spawn(drone, (20.0 + drone, 100.0, 50.0))
        w.step(DT)
    for drone in remove:
        w.remove(drone)
    run(w, 20)
    ids, positions, _ = w.true_states()
    return {int(i): p.tolist() for i, p in zip(ids, positions)}


def test_same_seed_same_run_and_a_box_nobody_enters_changes_nothing():
    assert fleet(BOX) == fleet(BOX)
    assert fleet((900.0, 900.0, 0.0, 950.0, 950.0, 10.0)) == fleet(None)


def test_gust_state_follows_its_drone_when_the_pool_reorders():
    w = make_world(load_config("s_small", ["world.wind_sigma=0"]))
    w.add_gusts(BOX, 0.0, 100.0, (0.0, 0.0), 3.0, 1.0e9)  # so slow that each drone keeps its gust
    for drone in range(70):
        w.spawn(drone, (100.0, 100.0, 50.0))
    w.step(DT)
    kept = w.own_state(69)[3:5]
    assert kept != w.own_state(0)[3:5]
    w.remove(0)
    w.step(DT)
    assert np.allclose(w.own_state(69)[3:5], kept, atol=1e-3)


def test_a_drone_blown_into_a_building_below_its_roof_hits_it_and_does_not_jump_up():
    w = make_world(load_config("s_small", ["world.wind_sigma=0"]))
    static = np.zeros(GRID.shape, dtype=bool)
    ix, iy, _ = GRID.voxel_of(*ROOF)
    static[ix, iy, :GRID.voxel_of(*ROOF)[2]] = True  # the building under the roof
    ev = Evaluator(CFG, GRID, static)
    w.set_landing([ROOF])
    ev.set_landing([ROOF])
    w.spawn(1, (ix * GRID.sx - 2.0, ROOF[1], ROOF[2] - 15.0))
    w.spawn(2, ROOF)  # resting on the roof is not a collision
    w.set_velocity_setpoint(1, (4.0, 0.0, 0.0))
    for step in range(20):
        w.step(DT)
        ev.sample(CFG["scenario"]["warmup_s"] + step * DT, *w.true_states())
    assert w.own_state(1)[0] > ix * GRID.sx
    assert w.own_state(1)[2] == ROOF[2] - 15.0
    assert ev.finalize([], [], [], {})["metrics"]["collisions_static"] == 1
