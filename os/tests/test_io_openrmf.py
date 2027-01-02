"""Open-RMF adapter: itineraries on the ground layer, delay and pause back."""
import pytest

from spatialos.kernel.calls import ActorState
from spatialos.kernel.signals import SIG_HOLD, SIG_LAND, SIG_RESUME, SIG_REVOKE
from sos import SpatialOS
from sos.adapters.openrmf import PAUSE_IMMEDIATELY, RESUME, OpenRmfAdapter, SimFleet
from sos.run import load_os_config
from sos.sdk import Client, InProcess


def boot():
    os = SpatialOS(load_os_config("s_small", ["os.grant_ahead_steps=null"]))
    return os, SimFleet(OpenRmfAdapter(lambda: Client(InProcess(os)), os.kernel.grid, "fleet"))


def step(os, fleet, n=1):
    for _ in range(n):
        os.step()
        fleet.poll()


def test_crossing_itineraries_get_a_delay_not_a_refusal():
    os, fleet = boot()
    fleet.itinerary("r1", [(5, 110, 210), (25, 310, 210)])
    fleet.itinerary("r2", [(5, 210, 110), (25, 210, 310)])
    step(os, fleet, 2)
    kinds = {m["participant"]: m["type"] for m in fleet.received}
    assert kinds == {"r1": "itinerary_accepted", "r2": "itinerary_delay"}
    assert fleet.delay["r2"] > 0
    robot = fleet.adapter.robots["r2"]
    cells = os.kernel.space.volumes_of(robot.rid)
    assert set(cells[:, 2]) == {os.kernel.grid.ground_layer}
    for _ in range(robot.start - os.now):
        step(os, fleet)
    assert robot.start is None and os.kernel.space.volumes_of(robot.rid).size


def test_cells_cover_the_disc_and_the_time_the_robot_is_there():
    os, fleet = boot()
    cells = fleet.adapter.cells([(10, 19.8, 10), (20, 19.8, 10)])   # standing next to a cell edge
    assert {(c[0], c[1]) for c in cells} == {(0, 0), (1, 0)}
    assert all(c[3] <= 10 and c[4] >= 20 for c in cells)


def test_pause_and_resume_are_traffic_light_messages():
    os, fleet = boot()
    fleet.state("r1", 110, 210)
    fleet.itinerary("r1", [(3, 110, 210), (43, 310, 210)])
    step(os, fleet, 2)
    for x in (115, 120, 125, 130, 135):
        fleet.state("r1", x, 210)
        step(os, fleet)
    fleet.pause("r1", PAUSE_IMMEDIATELY)
    assert fleet.paused["r1"] and fleet.adapter.robots["r1"].hold_rid is not None
    fleet.pause("r1", RESUME)
    step(os, fleet, 2)
    assert not fleet.paused["r1"] and fleet.adapter.robots["r1"].hold_rid is None
    first = fleet.adapter.robots["r1"].trajectory[0]
    assert first[1:] == (135, 210)


@pytest.mark.parametrize("sig, goes_on", [(SIG_HOLD, False), (SIG_REVOKE, True), (SIG_LAND, False)])
def test_a_robot_that_obeys_a_signal_keeps_its_state(sig, goes_on):
    os, fleet = boot()
    fleet.state("r1", 110, 210)
    fleet.itinerary("r1", [(3, 110, 210), (43, 310, 210)])
    step(os, fleet, 2)
    for x in (115, 120, 125, 130, 135):
        fleet.state("r1", x, 210)
        step(os, fleet)
    robot = fleet.adapter.robots["r1"]
    actor = os.kernel.actors.get(robot.client.agent)
    os.kernel.raise_signal(actor, sig, "test")
    at = [135.0]

    def obey(n):
        """Stands while paused, else drives on as its plan says."""
        for _ in range(n):
            if not fleet.paused.get("r1"):
                (t0, x0, _), (t1, x1, _) = robot.trajectory[0], robot.trajectory[-1]
                at[0] = max(at[0], x0 + (x1 - x0) * min(1.0, max(0.0, (os.now - t0) / (t1 - t0))))
            fleet.state("r1", at[0], 210)
            step(os, fleet)
            assert actor.irregular == 0 and not os.kernel.contingencies

    obey(15)
    assert fleet.paused["r1"] is not goes_on
    assert actor.state is (ActorState.FLYING if goes_on else ActorState.HOLDING)
    os.kernel.raise_signal(actor, SIG_RESUME, "test")
    obey(3)
    assert fleet.paused["r1"] is (sig == SIG_LAND)           # a robot that was told to land stays
