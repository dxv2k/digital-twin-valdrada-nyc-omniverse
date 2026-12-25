"""The reactive layer (spec 8.3) and the rogue driver (spec 9.3)."""
import math

import pytest

from spatialos.actors.reactive import Reactive
from spatialos.actors.rogue import ROGUE_ID0, RogueDriver
from spatialos.config import grid_of, load_config, rng_stream
from spatialos.kernel import calls as C
from spatialos.run import Sim
from spatialos.scenario import Flight
from spatialos.world.stub import StubWorld


class FakeLib:
    def __init__(self, actor_id, tracks):
        self.id, self.tracks = actor_id, tracks

    def read(self, name, region):
        return self.tracks


def track(actor, x, y, z, vx, vy, vz, tick=10):
    return (1, actor, x, y, z, vx, vy, vz, tick)


@pytest.mark.parametrize("other,stop", [
    (track(4, 80, 0, 45, -15, 0, 0), True),           # head-on, lower id
    (track(0, 80, 0, 45, -15, 0, 0), True),           # head-on, unknown track
    (track(9, 80, 0, 45, -15, 0, 0), False),          # head-on, but the other one yields
    (track(5, 0, 0, 45, 15, 0, 0), False),            # own track
    (track(4, 80, 0, 55, -15, 0, 0), False),          # passes 10 m above
    (track(4, 80, 12, 45, -15, 0, 0), False),         # passes 12 m to the side
    (track(4, 50, 0, 45, 15, 0, 0), False),           # same speed ahead
    (track(4, 60, 0, 45, 0, 0, 0), True),             # standing in the way
    (track(4, 120, 0, 45, -15, 0, 0), False),         # beyond the range
    (track(4, 110, 0, 45, -15, 0, 0, 9), True),       # reported a tick ago: 95 m away by now
    (track(4, 20, 0, 1, 0, 0, 5), False),             # on its pad
])
def test_reactive_rule(other, stop):
    rule = Reactive(load_config())
    assert rule.must_stop(FakeLib(5, [other]), 0, 0, 45, ((15, 0, 0),), 10) is stop


def test_reactive_rule_is_off_on_the_pad():
    rule = Reactive(load_config())
    assert not rule.must_stop(FakeLib(5, [track(4, 5, 0, 5, -1, 0, 0)]), 0, 0, 1.0, ((1, 0, 0),), 10)


def test_reactive_rule_stops_if_either_velocity_leads_to_a_conflict():
    """A climbing actor behind its plan: catching up at 9 m/s it would pass above the object, at 3 m/s it meets it."""
    rule, crossing = Reactive(load_config()), [track(0, 60, 0, 85, -15, 0, 0)]
    assert not rule.must_stop(FakeLib(5, crossing), 0, 0, 71, ((0, 0, 9),), 10)
    assert rule.must_stop(FakeLib(5, crossing), 0, 0, 71, ((0, 0, 9), (0, 0, 3)), 10)


def head_on(condition):
    """Two drones on opposite courses in one lane: a layer choice of 1 puts both in the same cruise layer."""
    sim = Sim(load_config("s_small", {
        "condition": condition, "city": {"coverage": 0.0}, "world": {"wind_sigma": 0.0},
        "grid": {"cruise_layers": [4], "free_layers": [5]},
        "scenario": {"n_pads": 2, "airborne_target": 1, "warmup_s": 0, "measure_s": 600}}))
    west, east = (110.0, 510.0, 0.0), (890.0, 510.0, 0.0)
    sim.flights = [Flight(1, 1, 0, 1, west, east, 0), Flight(2, 1, 1, 0, east, west, 0)]
    return sim


def test_head_on_in_condition_c_the_higher_id_stops_and_the_lower_flies_on():
    sim = head_on("C")
    speeds = {1: [], 2: []}
    ids = {}
    while sim.kernel.now < 60:
        sim.step_tick()
        for fid, actor in sim.actors.items():
            ids[fid] = actor.lib.id
            x, y, z, vx, vy, vz = sim.world.own_state(fid)
            if 200 < x < 800:
                speeds[fid].append(abs(vx))
    low, high = sorted(ids, key=ids.get)
    assert min(speeds[low]) > 14.0
    assert min(speeds[high]) < 0.1


def test_head_on_in_condition_b_nobody_stops():
    sim = head_on("B")
    while sim.kernel.now < 60:
        sim.step_tick()
    result = sim.finish()["metrics"]
    assert result["collisions_pair"] == 1 and result["intrusions"] == 1


# ---- rogue ------------------------------------------------------------------------------------------

class Marks:
    def __init__(self):
        self.ids = []

    def mark_rogue(self, rid):
        self.ids.append(rid)


def rogue_world(**rogue):
    cfg = load_config("s_small", {"world": {"wind_sigma": 0.0}, "faults": {"rogue": rogue}})
    grid = grid_of(cfg)
    world, marks = StubWorld(cfg, grid), Marks()
    return world, marks, RogueDriver(cfg, world, grid, rng_stream(1, "rogue"), marks), grid


def run_rogues(world, driver, ticks, each=lambda now: None):
    for now in range(ticks):
        for _ in range(10):
            world.step(0.1)
        driver.step(now)
        each(now)


def test_rogues_arrive_at_the_configured_rate_and_cross_the_world_in_a_straight_line():
    world, marks, driver, grid = rogue_world(rate_per_hour=60.0)
    paths = {}

    def record(now):
        for rid in driver.active:
            paths.setdefault(rid, []).append(world.own_state(rid)[:3])

    run_rogues(world, driver, 7200, record)
    assert 85 <= len(marks.ids) <= 155                         # 120 expected, sigma 11
    assert marks.ids == list(range(ROGUE_ID0, ROGUE_ID0 + len(marks.ids)))
    heights = {grid.layer_center_z(iz) for iz in grid.cruise_layers}
    assert {p[0][2] for p in paths.values()} == heights
    for rid, path in paths.items():
        if world.has(rid):
            continue
        (x0, y0, _), (x1, y1, _) = path[0], path[-1]
        assert min(x0, y0, 1000 - x0, 1000 - y0) == pytest.approx(0.0, abs=1e-6)
        assert min(x1, y1, 1000 - x1, 1000 - y1) < 16.0        # it left within a tick of the last sample
        length = math.dist((x0, y0), (x1, y1))
        for x, y, z in path:
            assert z == path[0][2]
            if length > 1.0:
                assert abs((x - x0) * (y1 - y0) - (y - y0) * (x1 - x0)) / length < 1e-6
    assert len(world.true_states()[0]) == len(driver.active)   # the rest have been removed


def test_rogue_layer_can_be_fixed_and_spawn_now_works():
    world, marks, driver, grid = rogue_world(rate_per_hour=600.0, layer=6)
    run_rogues(world, driver, 60)
    assert {world.own_state(r)[2] for r in driver.active} == {65.0}
    rid = driver.spawn_now((500.0, 500.0, 45.0), (15.0, 0.0, 0.0))
    assert marks.ids[-1] == rid >= ROGUE_ID0
    run_rogues(world, driver, 10)
    x, y, z, vx, vy, vz = world.own_state(rid)
    assert 600.0 < x <= 650.0 and (y, z) == (500.0, 45.0) and vx == pytest.approx(15.0, abs=0.01)


def test_rogue_is_unknown_to_the_kernel_but_tracked():
    sim = Sim(load_config("s_small", {"city": {"coverage": 0.0}, "world": {"wind_sigma": 0.0}}))
    sim.flights = []
    sim.rogue.spawn_now((300.0, 500.0, 45.0), (15.0, 0.0, 0.0))
    for _ in range(5):
        row = sim.step_tick()
    assert row["unknown_tracks"] == 1
    assert row["actors_alive"] == 0
    x = 300 + 15 * sim.kernel.now
    lib = sim.operators[0].lib
    seen = lib.read(C.NAME_TRACKS, (x - 100, 400, 0, x + 100, 600, 120))
    assert [tr[C.TRK_ACTOR] for tr in seen] == [0]
