"""MAVLink adapter: wire messages in, system calls, wire messages back."""
import numpy as np
from pymavlink.dialects.v20 import common as mav

from spatialos.config import grid_of
from spatialos.kernel.calls import ActorState
from spatialos.kernel.signals import SIG_HOLD, SIG_LAND, SIG_RESUME, SIG_REVOKE
from spatialos.lib.route import RoutePlanner
from sos import SpatialOS
from sos.adapters.mavlink import Frame, MavlinkAdapter, SimVehicle, legs
from sos.run import load_os_config
from sos.sdk import Client, InProcess

FRAME = Frame(40.75, -73.99)
MISSION = [(100, 100, 0), (100, 100, 45), (300, 100, 45), (300, 100, 0)]


def boot(n=1, *settings):
    cfg = load_os_config("s_small", list(settings) or ["os.grant_ahead_steps=null"])
    grid = grid_of(cfg)
    os = SpatialOS(cfg, planner=RoutePlanner(grid, np.zeros(grid.shape, bool), cfg["lib"]))
    vehicles = [SimVehicle(MavlinkAdapter(Client(InProcess(os)), FRAME, system=i + 1), FRAME) for i in range(n)]
    return os, vehicles


def step(os, vehicles, n=1):
    for _ in range(n):
        os.step()
        for v in vehicles:
            v.poll()


def test_legs_climb_first_and_cross_before_descending():
    assert legs([(0, 0, 0), (100, 0, 50), (200, 0, 10)]) == [
        [0, 0, 0], [0, 0, 50], [100, 0, 50], [200, 0, 50], [200, 0, 10]]


def test_an_uploaded_mission_is_reserved_and_a_second_one_on_it_is_told_to_wait():
    os, (a, b) = boot(2)
    for v in (a, b):
        v.report(MISSION[0])
    a.upload(MISSION)
    b.upload(MISSION)
    step(os, [a, b], 2)
    assert a.mission_result == b.mission_result == mav.MAV_MISSION_ACCEPTED
    assert not a.paused and b.paused
    ra, rb = a.adapter.rid, b.adapter.rid
    assert os.kernel.space.volumes_of(ra).shape[0] > 10 and os.kernel.space.volumes_of(rb).shape[0] > 10
    plan = os.planner.plan_path(a.adapter.route, 2, now=0)    # what `a` was granted, and flies
    for _ in range(b.adapter.start - os.now):
        x, y, z, vx, vy, vz = plan.state_at(os.now)
        a.report((x, y, z), (vx, vy, vz))
        b.report(MISSION[0])
        step(os, [a, b])
    assert not b.paused


def test_pause_holds_where_the_vehicle_is_and_continue_reserves_the_rest():
    os, (v,) = boot()
    v.report(MISSION[0])
    v.upload(MISSION)
    step(os, [v], 2)
    for z in (0, 15, 30, 45):
        v.report((100, 100, z))
        step(os, [v])
    for x in (110, 125, 140):
        v.report((x, 100, 45), (10, 0, 0))
        step(os, [v])
    mission_rid = v.adapter.rid
    v.command(mav.MAV_CMD_DO_PAUSE_CONTINUE, 0)
    assert v.paused and v.adapter.hold_rid is not None
    v.command(mav.MAV_CMD_DO_PAUSE_CONTINUE, 1)
    step(os, [v], 2)
    assert v.adapter.hold_rid is None and v.adapter.rid != mission_rid and not v.paused
    assert v.adapter.route[-1][2] == 0 and abs(v.adapter.route[0][0] - 140) < 0.5
    acks = [m.result for m in v.received if m.get_type() == "COMMAND_ACK"]
    assert acks == [mav.MAV_RESULT_ACCEPTED] * 2


def test_land_reserves_the_way_straight_down():
    os, (v,) = boot()
    v.report((100, 100, 45))
    step(os, [v])
    v.command(mav.MAV_CMD_NAV_LAND)
    step(os, [v], 2)                                          # the descent may start one step later
    assert v.landing
    cells = os.kernel.space.volumes_of(v.adapter.rid)
    assert set(cells[:, 0]) <= {4, 5} and cells[:, 2].min() == 0 and cells[:, 2].max() <= 5


def test_a_mission_with_an_unknown_command_is_refused():
    os, (v,) = boot()
    v.report(MISSION[0])
    v._mission = [mav.MAVLink_mission_item_int_message(1, 1, 0, mav.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
                                                      mav.MAV_CMD_DO_JUMP, 0, 1, 0, 0, 0, 0, 0, 0, 0)]
    v.send(mav.MAVLink_mission_count_message(1, 1, 1))
    assert v.mission_result == mav.MAV_MISSION_UNSUPPORTED


def actor(os, v):
    return os.kernel.actors.get(v.adapter.agent)


def fly_partway():
    """One vehicle in cruise at (140, 100, 45), heading east."""
    os, (v,) = boot()
    v.report(MISSION[0])
    v.upload(MISSION)
    step(os, [v], 2)
    for p in [(100, 100, z) for z in (0, 15, 30, 45)] + [(x, 100, 45) for x in (110, 125, 140)]:
        v.report(p)
        step(os, [v])
    return os, v


def signal(os, v, sig):
    os.kernel.raise_signal(actor(os, v), sig, "test")


def stand(os, v, at, n=15):
    """An obeying vehicle: it stays where it is for longer than the OS gives to react, and goes on reporting."""
    for _ in range(n):
        v.report(at)
        step(os, [v])


def assert_in_good_standing(os, v):
    assert actor(os, v).irregular == 0 and not os.kernel.nonconforming and not os.kernel.contingencies


def test_a_vehicle_that_obeys_sig_hold_keeps_its_state_and_goes_on_after_sig_resume():
    os, v = fly_partway()
    rid = v.adapter.rid
    signal(os, v, SIG_HOLD)
    stand(os, v, (140, 100, 45))
    assert v.paused and actor(os, v).state is ActorState.HOLDING
    assert_in_good_standing(os, v)
    signal(os, v, SIG_RESUME)
    stand(os, v, (140, 100, 45), 3)
    assert not v.paused and v.adapter.rid != rid and v.adapter.hold_rid is None
    assert actor(os, v).state is ActorState.FLYING
    assert_in_good_standing(os, v)


def test_after_sig_revoke_alone_the_way_on_is_reserved_without_being_asked():
    os, v = fly_partway()
    rid = v.adapter.rid
    signal(os, v, SIG_REVOKE)
    stand(os, v, (140, 100, 45), 3)
    assert not v.paused and v.adapter.rid != rid
    assert_in_good_standing(os, v)
    assert not [m for m in v.received if m.get_type() == "COMMAND_ACK"]   # the ground station asked for nothing


def test_sig_resume_does_not_end_a_pause_of_the_ground_station():
    os, v = fly_partway()
    v.command(mav.MAV_CMD_DO_PAUSE_CONTINUE, 0)
    signal(os, v, SIG_HOLD)
    stand(os, v, (140, 100, 45), 3)
    signal(os, v, SIG_RESUME)
    stand(os, v, (140, 100, 45), 3)
    assert v.paused and actor(os, v).state is ActorState.HOLDING


def test_sig_land_holds_then_lands_on_a_reserved_descent():
    os, v = fly_partway()
    signal(os, v, SIG_LAND)
    stand(os, v, (140, 100, 45), 3)
    assert v.landing
    for z in (45, 40, 35, 30, 25, 20, 15, 10, 5, 0, 0, 0, 0, 0, 0, 0):
        v.report((140, 100, z))
        step(os, [v])
        assert actor(os, v).irregular == 0
    assert_in_good_standing(os, v)


def test_a_vehicle_not_yet_departed_holds_on_sig_hold_and_goes_on_later():
    os, (v,) = boot()
    v.report(MISSION[0])
    v.upload(MISSION)
    step(os, [v], 2)
    signal(os, v, SIG_HOLD)
    stand(os, v, MISSION[0])
    assert v.paused and actor(os, v).state is ActorState.HOLDING
    assert_in_good_standing(os, v)
    signal(os, v, SIG_RESUME)
    stand(os, v, MISSION[0], 3)
    assert not v.paused and actor(os, v).state is ActorState.FLYING
    assert_in_good_standing(os, v)


def test_under_rr_slice_the_vehicle_is_sent_to_the_holding_place_and_on():
    os, (v,) = boot(1, "os.policy=rr_slice", "os.slice_steps=30")
    rival = Client(InProcess(os), vendor=7)
    rival.connect()
    home, far = (110, 110, 0), (890, 110, 0)
    mission = [home, (110, 110, 45), (890, 110, 45), far]
    v.report(home)
    v.upload(mission)
    plan = os.planner.plan_path(v.adapter._pending[2], 2, now=0)
    there = next(t for t in range(200) if plan.state_at(t)[0] > 750)
    # it wants a cell far along the route while the vehicle is there, and cannot be that much later
    rival.reserve([[750 // 20, 110 // 20, 4, there - 10, there + 20]], latest_start=there - 5)
    step(os, [v])
    s = os.scheduler.queues["space"]._slices[actor(os, v).uid]
    granted, flown = s.route, s.flown                        # `flown` is changed in place at a preemption
    sent = None
    for _ in range(400):
        x, y, z, vx, vy, vz = (flown if v.route_items else granted).state_at(os.now)
        v.report((x, y, z), (vx, vy, vz))
        rival.query(0)
        step(os, [v])
        assert actor(os, v).irregular == 0 and not os.kernel.contingencies
        if v.route_items and sent is None:
            sent = [command for command, _ in v.route_items], v.current
        if sent is not None and os.now > flown.t_arrive:
            break
    assert sent is not None, "never preempted"
    commands, current = sent
    loiter = commands.index(mav.MAV_CMD_NAV_LOITER_UNLIM)
    assert current == 0 and commands[-1] == mav.MAV_CMD_NAV_LAND and loiter < len(commands) - 1
    assert v.current == loiter + 1                           # sent on from the holding place
    assert abs(v.route_items[-1][1][0] - 890) < 0.5
