"""The delivery actor's program on the real kernel and stub world (spec 8.2, DESIGN A1-A6)."""
import math

import numpy as np
import pytest

from spatialos.config import grid_of, load_config
from spatialos.grid import save_static_occupancy
from spatialos.kernel import calls as C
from spatialos.kernel.signals import SIG_END, SIG_HOLD, SIG_LAND
from spatialos.lib.libspace import LibSpace
from spatialos.lib.transport import InProc
from spatialos.run import Sim
from spatialos.scenario import Flight

WEST = (110.0, 510.0, 0.0)      # voxel centres
EAST = (890.0, 550.0, 0.0)


def city_file(path, *box):
    """static_occupancy.npz of a 1 km city whose only building fills the voxel box (ix0, iy0, iz0, ix1, iy1, iz1)."""
    grid = grid_of(load_config("s_small"))
    static = np.zeros(grid.shape, dtype=bool)
    x0, y0, z0, x1, y1, z1 = box
    static[x0:x1, y0:y1, z0:z1] = True
    save_static_occupancy(path, static, grid)
    return {"static_occupancy": str(path)}


def make_sim(*flights, **over):
    """A Sim over a 1 km city, empty by default, with only the given (t_spawn, origin, dest) flights."""
    overrides = {"condition": "D", "city": {"coverage": 0.0}, "world": {"wind_sigma": 0.0},
                 "scenario": {"n_pads": 8, "airborne_target": 1, "warmup_s": 0, "measure_s": 1200}}
    for section, values in over.items():
        overrides[section] = {**overrides.get(section, {}), **values} if isinstance(values, dict) else values
    sim = Sim(load_config("s_small", overrides))
    pads = [p for _, o, d in flights for p in (o, d)]
    for i, p in enumerate(pads):
        sim.kernel.add_pad(100 + i, p)
    sim.flights = [Flight(fid, t, 2 * fid, 2 * fid + 1, o, d, fid % len(sim.operators))
                   for fid, (t, o, d) in enumerate(flights, start=1)]
    return sim


def fly(sim, ticks, until=None, each=None):
    for _ in range(ticks):
        sim.step_tick()
        if each is not None:
            each(sim)
        if until is not None and until(sim):
            return True
    return until is None


def events(sim, kind, actor=None):
    return [e for e in sim.kernel.events.records if e["kind"] == kind and actor in (None, e["actor"])]


def outcome(sim, fid=1):
    f = sim.evaluator._flights[fid]
    return f.code, f.reason


def order(sim, sig, fid=1):
    """The authority signals the actor of a flight."""
    assert sim.kernel.syscall(1, C.SYS_SIGNAL, sim.actors[fid].lib.id, sig)[0] == 0


def test_one_drone_flies_pad_to_pad_on_its_plan():
    sim = make_sim((3, WEST, EAST))
    errors, plans = [], []

    def measure(sim):
        actor = sim.actors.get(1)
        if actor is not None and actor.airborne:
            planned = actor.route.state_at(sim.kernel.now)[:3]
            errors.append(math.dist(planned, sim.world.own_state(1)[:3]))
            plans.append(actor.route)

    assert fly(sim, 300, until=lambda s: s.evaluator._flights and not s.actors, each=measure)
    assert max(errors) < 3.0
    f = sim.evaluator._flights[1]
    assert (f.code, f.reason) == (0, "arrived")
    assert f.spawn == 3.0 and f.depart == plans[0].t_depart
    assert plans[0].t_arrive <= f.arrive <= plans[0].t_arrive + 3.0
    assert not sim.world.has(1)
    assert not [e for e in events(sim, C.EV_CLAIM_STATE) if e["detail"]["to"] == "NONCONFORMING"]


def test_retry_schedule_then_gives_up():
    sim = make_sim((1, WEST, EAST))
    blocker = LibSpace(InProc(sim.kernel))
    blocker.connect(sim.kernel.init_credentials)
    ix, iy, _ = sim.grid.voxel_of(*WEST)
    assert blocker.claim([(ix, iy, 2, 0, 3000)]) >= 0
    fly(sim, 1)
    assert fly(sim, 100, until=lambda s: not s.actors, each=lambda s: blocker.check_in())
    requests = events(sim, C.EV_CLAIM_REQUEST)
    drone = requests[-1]["actor"]
    starts = [e["detail"]["t1"] for e in requests if e["actor"] == drone]
    assert [t - starts[0] for t in starts] == [0, 5, 10, 20, 40, 80, 160, 320]    # 640 > max_ground_delay
    assert outcome(sim) == (1, "max_ground_delay")
    assert not sim.world.has(1)


def test_departure_is_delayed_until_the_route_is_free():
    sim = make_sim((1, WEST, EAST))
    blocker = LibSpace(InProc(sim.kernel))
    blocker.connect(sim.kernel.init_credentials)
    ix, iy, _ = sim.grid.voxel_of(*WEST)
    assert blocker.claim([(ix, iy, 2, 0, 40)]) >= 0
    assert fly(sim, 300, until=lambda s: s.kernel.now > 1 and not s.actors, each=lambda s: blocker.check_in())
    f = sim.evaluator._flights[1]
    assert f.code == 0
    assert 34 <= f.depart - f.spawn <= 50         # the 40-tick step of the schedule


def test_no_route_gives_up_with_a_reason(tmp_path):
    wall = city_file(tmp_path / "wall.npz", 39, 0, 0, 40, 50, 12)
    sim = make_sim((1, WEST, EAST), city=wall)
    fly(sim, 2)
    assert outcome(sim) == (1, "no_route") and not sim.world.has(1)


@pytest.mark.parametrize("order_at", [10, 45])    # climbing in the column (signal stays pending), cruising
def test_hold_order_climbs_into_the_free_layer_then_resumes_and_arrives(order_at):
    sim = make_sim((1, WEST, EAST))
    fly(sim, order_at)
    order(sim, SIG_HOLD)
    assert fly(sim, 30, until=lambda s: s.kernel.actor_state(s.actors[1].lib.id) == C.ActorState.HOLDING)
    heights = []
    assert fly(sim, 60, until=lambda s: s.actors[1].state == 1,
               each=lambda s: heights.append(s.world.own_state(1)[2]))
    top = max(heights)
    assert sim.grid.voxel_of(0, 0, top)[2] in sim.grid.free_layers
    assert fly(sim, 300, until=lambda s: not s.actors)
    assert outcome(sim) == (0, "arrived")
    assert not [e for e in events(sim, C.EV_CLAIM_STATE) if e["detail"]["to"] in ("NONCONFORMING", "CONTINGENT")]


def test_hold_order_on_the_pad_only_delays_the_departure():
    sim = make_sim((1, WEST, EAST))
    fly(sim, 3)
    first = sim.actors[1].route.t_depart
    order(sim, SIG_HOLD)
    assert fly(sim, 300, until=lambda s: not s.actors)
    assert outcome(sim) == (0, "arrived")
    assert sim.evaluator._flights[1].depart > first
    assert not events(sim, C.EV_HOLD)


@pytest.mark.parametrize("order_at", [3, 9, 20, 45])     # on the pad, just off it, in the column, cruising
def test_land_order_lands_and_ends_with_code_2(order_at):
    sim = make_sim((1, WEST, EAST))
    fly(sim, order_at)
    last = []
    order(sim, SIG_LAND)
    assert fly(sim, 200, until=lambda s: not s.actors,
               each=lambda s: last.append(s.world.own_state(1)) if s.world.has(1) else None)
    assert outcome(sim) == (2, "landed_by_order")
    assert not sim.world.has(1)
    if last:
        assert last[-1][2] < 2.0
    if order_at == 45:
        assert last[-1][0] < EAST[0] - 200       # landed on the way, not at the destination
    assert not [e for e in events(sim, C.EV_CLAIM_STATE) if e["detail"]["to"] in ("NONCONFORMING", "CONTINGENT")]


def test_land_order_over_a_building_lands_beyond_it(tmp_path):
    building = city_file(tmp_path / "building.npz", 15, 0, 0, 25, 50, 3)       # 300 m to 500 m, 30 m high
    sim = make_sim((1, WEST, EAST), city=building)
    assert fly(sim, 100, until=lambda s: 1 in s.actors and s.world.own_state(1)[0] > 300.0)
    order(sim, SIG_LAND)
    last = []
    assert fly(sim, 200, until=lambda s: not s.actors,
               each=lambda s: last.append(s.world.own_state(1)) if s.world.has(1) else None)
    assert outcome(sim) == (2, "landed_by_order")
    assert 500.0 < last[-1][0] < EAST[0] - 100
    assert sim.finish()["metrics"]["collisions_static"] == 0


def test_end_order_stops_commanding_and_ends_with_code_3():
    sim = make_sim((1, WEST, EAST))
    fly(sim, 45)
    order(sim, SIG_END)
    fly(sim, 5)
    assert outcome(sim) == (3, "terminated") and not sim.actors
    assert sim.world.has(1)                      # still in the air: only a drone that ends on the ground is removed
    x0 = sim.world.own_state(1)[0]
    fly(sim, 5)
    assert abs(sim.world.own_state(1)[0] - x0) < 0.5


def test_a_drone_pushed_off_its_plan_returns_faster_and_stays_conforming():
    sim = make_sim((1, WEST, EAST), world={"wind_sigma": 0.0})
    fly(sim, 40)
    sim.world.set_bias(1, (-12.0, 0.0, 0.0))     # a gust that no controller can follow for 5 s
    fly(sim, 5)
    sim.world.set_bias(1, (0.0, 0.0, 0.0))
    behind = sim.actors[1].route.state_at(sim.kernel.now)[0] - sim.world.own_state(1)[0]
    assert behind > 20.0
    speeds = []
    assert fly(sim, 200, until=lambda s: not s.actors,
               each=lambda s: speeds.append(s.world.own_state(1)[3]) if s.world.has(1) else None)
    assert outcome(sim) == (0, "arrived")
    assert max(speeds) <= 1.3 * 15.0 + 0.1


def test_operator_collects_every_child():
    flights = [(1 + 4 * i, (110.0, 110.0 + 100.0 * (i % 8), 0.0), (810.0, 110.0 + 100.0 * (i % 8), 0.0))
               for i in range(24)]
    sim = make_sim(*flights)
    down = []
    assert fly(sim, 600, until=lambda s: s.kernel.now > 100 and not s.actors, each=lambda s: down.append(sum(
        s.kernel.actor_state(a) == C.ActorState.DOWN for a in range(2, 40))))
    assert {outcome(sim, fid)[0] for fid in range(1, 25)} == {0}
    fly(sim, 2)
    reaped = events(sim, C.EV_ACTOR_REAPED)
    assert len(reaped) == 24 and not any(e["detail"]["reparented"] for e in reaped)
    assert sum(op.collected for op in sim.operators) == 24
    assert sim.rows[-1]["actors"] <= 1 + len(sim.operators)      # init (if counted) and the operators
    assert max(down) <= 4


def test_flight_without_an_actor_slot_ends_with_a_logged_reason():
    # init, slot 0 and four operators leave two slots
    sim = make_sim(*[(1, (110.0, 110.0 + 100 * i, 0.0), (810.0, 110.0 + 100 * i, 0.0)) for i in range(4)],
                   limits={"nr_actors": 8})
    fly(sim, 3)
    assert [outcome(sim, fid) for fid in (3, 4)] == [(1, "actor_table_full")] * 2
    assert sorted(sim.actors) == [1, 2] and not sim.world.has(3)


def test_condition_a_uses_random_cruise_layers_and_no_claims():
    flights = [(1, (110.0, 110.0 + 100 * i, 0.0), (810.0, 110.0 + 100 * i, 0.0)) for i in range(8)]
    sim = make_sim(*flights, condition="A")
    fly(sim, 30)
    layers = {a.route.cruise_iz for a in sim.actors.values()}
    assert len(layers) > 1 and layers <= set(sim.grid.cruise_layers)
    assert not events(sim, C.EV_CLAIM_REQUEST)
    assert all(f.depart == f.spawn + 1 for f in sim.evaluator._flights.values())


def test_a_holding_drone_is_passed_by_the_traffic_behind_it():
    flights = [(1 + 16 * i, WEST, EAST) for i in range(4)]
    sim = make_sim(*flights, scenario={"warmup_s": 0, "measure_s": 600})
    airborne = lambda s: 1 in s.actors and s.world.own_state(1)[0] > 300.0
    assert fly(sim, 100, until=airborne)
    order(sim, SIG_HOLD)
    assert fly(sim, 500, until=lambda s: s.kernel.now > 60 and not s.actors)
    assert {outcome(sim, fid) for fid in range(1, 5)} == {(0, "arrived")}
    m = sim.finish()["metrics"]
    assert (m["intrusions"], m["collisions"], m["contingent_count"]) == (0, 0, 0)
    assert m["holds"] >= 1


def test_a_drone_outside_its_hold_volume_gets_a_regular_hold_again_and_arrives():
    sim = make_sim((1, WEST, EAST))
    fly(sim, 45)
    order(sim, SIG_HOLD)
    assert fly(sim, 20, until=lambda s: s.actors[1].state == 2)
    actor = sim.actors[1]
    first = sim.kernel.claim_id_of(actor.lib.id, actor.hold_cd)
    actor.hold_target = (430.0, 610.0, 55.0)          # it hovers in the wrong place, 80 m to the side
    assert fly(sim, 60, until=lambda s: s.kernel.claim_state(first) == C.ClaimState.CLEARED)
    assert fly(sim, 200, until=lambda s: not s.actors)
    assert outcome(sim) == (0, "arrived")
    assert sim.rows[-1]["claims"] == 0                # nothing contingent is left behind
