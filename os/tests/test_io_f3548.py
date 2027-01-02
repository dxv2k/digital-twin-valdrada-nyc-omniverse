"""F3548 / InterUSS adapter: operational intents in, reservations, DSS-shaped replies back."""
from datetime import datetime, timezone

from sos import SpatialOS
from sos.adapters.f3548 import F3548Adapter, SimUss
from sos.adapters.mavlink import Frame
from sos.run import load_os_config
from sos.sdk import Client, InProcess

SQUARE = [(100, 100), (150, 100), (150, 150), (100, 150)]


def boot():
    os = SpatialOS(load_os_config("s_small", ["os.grant_ahead_steps=null"]))
    adapter = F3548Adapter(lambda: Client(InProcess(os)), Frame(40.75, -73.99), os.kernel.grid,
                           datetime(2027, 1, 3, tzinfo=timezone.utc))
    return os, SimUss(adapter)


def step(os, uss, n=1):
    for _ in range(n):
        os.step()
        uss.poll()


def test_an_intent_is_accepted_and_one_over_it_gets_a_409_naming_it():
    os, uss = boot()
    uss.put("a", [uss.volume(SQUARE, 40, 60, 10, 30)])
    step(os, uss)
    status, body = uss.replies["a"]
    assert status == 201 and body["operational_intent_reference"]["state"] == "Accepted"
    uss.put("b", [uss.volume([(140, 140), (180, 140), (180, 180)], 40, 60, 20, 40)])
    step(os, uss)
    status, body = uss.replies["b"]
    assert status == 409 and [r["id"] for r in body["missing_operational_intents"]] == ["a"]
    uss.put("c", [uss.volume(SQUARE, 40, 60, 30, 40)])      # after it: free
    step(os, uss)
    assert uss.replies["c"][0] == 201


def test_ended_frees_the_space_and_silent_intents_are_not_lost():
    os, uss = boot()
    volumes = [uss.volume(SQUARE, 40, 60, 50, 70)]
    uss.put("a", volumes)
    step(os, uss, 12)                                        # well past the link timeout, before it starts
    uss.put("b", volumes)
    step(os, uss)
    assert uss.replies["b"][0] == 409
    uss.put("a", volumes, state="Ended")
    step(os, uss)
    assert uss.replies["a"][0] == 200
    uss.put("b", volumes)
    step(os, uss)
    assert uss.replies["b"][0] == 201


def test_a_refused_change_keeps_the_old_reservation():
    os, uss = boot()
    uss.put("a", [uss.volume(SQUARE, 40, 60, 10, 30)])
    uss.put("b", [uss.volume(SQUARE, 80, 100, 10, 30)])
    step(os, uss)
    rid = uss.adapter.intents["b"].rid
    uss.put("b", [uss.volume(SQUARE, 40, 60, 10, 30)])
    step(os, uss)
    assert uss.replies["b"][0] == 409 and uss.adapter.intents["b"].rid == rid
    assert os.kernel.space.volumes_of(rid)[:, 2].min() == 8


def test_off_nominal_states_and_bad_volumes_are_not_mapped():
    os, uss = boot()
    uss.put("a", [uss.volume(SQUARE, 40, 60, 10, 30)], state="Contingent")
    uss.put("b", [uss.volume(SQUARE, 60, 40, 10, 30)])
    uss.poll()
    assert uss.replies["a"][0] == uss.replies["b"][0] == 400


def test_an_intent_in_flight_can_be_extended():
    os, uss = boot()
    uss.put("a", [uss.volume(SQUARE, 40, 60, 10, 30)])
    step(os, uss, 12)
    rid = uss.adapter.intents["a"].rid
    uss.put("a", [uss.volume(SQUARE, 40, 60, 10, 50)], state="Activated")
    step(os, uss)
    status, body = uss.replies["a"]
    assert status == 200 and body["operational_intent_reference"]["version"] == 2
    cells = os.kernel.space.volumes_of(uss.adapter.intents["a"].rid)
    assert uss.adapter.intents["a"].rid != rid and cells[:, 4].max() == 50
    assert os.kernel.space.volumes_of(rid).size == 0


def test_an_intent_that_is_over_is_refused():
    os, uss = boot()
    step(os, uss, 40)
    uss.put("a", [uss.volume(SQUARE, 40, 60, 10, 30)])
    uss.poll()
    assert uss.replies["a"][0] == 400 and "a" not in uss.adapter.intents
