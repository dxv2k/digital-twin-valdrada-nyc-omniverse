"""Policy rr_slice: time slices on contested space."""
import json
from math import dist
from types import SimpleNamespace

import pytest

from spatialos.kernel.signals import SIG_SLOT
from sos import Query
from sos.managers.bench import Flown
from sos.managers.context import correct
from sos.managers.memory import MemoryManager
from sos.managers.storage import StorageManager
from sos.run import make_run

from .test_managers import boot, client


def crossing(blocked=False, rivals=1):
    """A flies from (110, 110) to (890, 110); `rivals` want a cell of its route for 30 steps around the time it is there,
    and do not wait. `blocked`: somebody else has the line of the route soon after it was flown."""
    os = boot("os.policy=rr_slice", "os.grant_ahead_steps=0", planner=True)
    a, c = client(os, 1), client(os, 3)
    bs = [client(os, 2) for _ in range(rivals)]
    plan = os.planner.plan((110, 110, 0), (890, 110, 0), 10)
    there = next(t for t in range(10, 200) if plan.state_at(t)[0] > 750)
    if blocked:                                    # behind the UAV, in every layer
        c.reserve([[x, y, z, there + 10, there + 30] for x in range(5, 36) for y in range(4, 7) for z in range(1, 12)])
        os.step()
    first = a.reserve(route={"points": [[110, 110, 0], [890, 110, 0]], "depart": 10})
    route = os._calls[first].query.args["route"]   # what the agent flies
    wants = [[750 // 20, 5, plan.cruise_iz, there - 10, there + 20]]
    return os, a, c, bs, first, route, [b.reserve(wants, latest_start=there - 5) for b in bs], plan


def fly_on(os, a, others, route, until):
    """Everybody is alive, and A is where its route says."""
    while not until():
        assert os.now < 400
        a.report("self", [*route.state_at(os.now), os.now])
        for o in others:
            o.query(0)
        os.step()


def test_the_next_one_starts_only_after_the_preempted_one_is_reported_out():
    os, a, c, (b,), first, route, (wait,), plan = crossing()
    policy, checks = os.space.queue, []
    policy.contexts.on_restored.append(lambda *x: checks.append(x[3]))
    fly_on(os, a, [b, c], route, lambda: a.agent and os._calls[first].finished)
    granted = os._calls[first].response.result
    assert granted["start"] == 10 and granted["slice"]["ends"] >= 40
    fly_on(os, a, [b, c], route, lambda: policy.stats["preempted"])
    told = a.call(Query("state", "slice"))
    assert told.signals & (1 << SIG_SLOT) and told.result["state"] == "out"
    place, arrive, depart = told.result["place"], told.result["arrive"], told.result["depart"]
    assert depart > arrive and not os._calls[wait].finished
    # not there yet, although the slice is over: hovering short of it frees nothing
    short = route.state_at(arrive - 4)
    while os.now < arrive + 3:
        a.report("self", [*(short if os.now > arrive - 4 else route.state_at(os.now)), os.now])
        b.query(0), c.query(0)
        os.step()
        assert dist(short[:3], place) > 4 and not os._calls[wait].finished
    fly_on(os, a, [b, c], route, lambda: os._calls[wait].finished)
    assert dist(os.kernel.actors.get(a.agent).pos[:3], place) <= 4
    assert b.poll(wait).status == 0
    check, = checks
    assert correct(check) and route.end == plan.end and route.t_arrive > plan.t_arrive
    rid = told.result["rid"]
    fly_on(os, a, [b, c], route, lambda: os.now > route.t_arrive)
    assert a.query(rid).result["state"] == "ACTIVATED"
    assert os.kernel.actors.get(a.agent).irregular == 0        # inside its reservation all the way
    assert policy._slices == {}


def test_without_a_free_holding_place_nobody_is_preempted():
    os, a, c, (b,), first, route, (wait,), plan = crossing(blocked=True)
    policy = os.space.queue
    fly_on(os, a, [b, c], route, lambda: os.now > plan.t_arrive)
    assert policy.stats["no_holding_place"] > 0 and policy.stats["preempted"] == 0
    assert route.t_arrive == plan.t_arrive and b.poll(wait).status < 0


def test_a_slice_nobody_waits_behind_is_renewed():
    os, a, c, bs, first, route, calls, plan = crossing()
    policy = os.space.queue
    fly_on(os, a, [*bs, c], route, lambda: os._calls[first].finished)
    bs[0].cancel(calls[0])
    fly_on(os, a, [*bs, c], route, lambda: os.now > plan.t_arrive)
    assert policy.stats["renewed"] > 0 and policy.stats["preempted"] == 0
    a.query(0)
    assert os.kernel.claims_of(a.agent) in ([], [os.kernel.claims_of(a.agent)[0]])     # no exit is left behind


def two_holders(os, pager):
    """Cells with two holders at one step, in RAM and on disk together; looked for every 10 steps."""
    if os.now % 10:
        return []
    rows = [(vid, a, b) for vid, lst in os.space.table._tab.items() for a, b, _ in lst]
    for segments in pager._segments.values():
        for s in segments:
            rows += zip(s.vids[s.here].tolist(), s.starts[s.here].tolist(), s.ends[s.here].tolist())
    rows.sort()
    return [(x, y) for x, y in zip(rows, rows[1:]) if x[0] == y[0] and y[1] < x[2]]


def test_an_exit_that_is_frozen_is_left_to_the_failure_monitor():
    os, a, c, (b,), first, route, (wait,), plan = crossing()
    policy, k = os.space.queue, os.kernel
    fly_on(os, a, [b, c], route, lambda: os.now > 30)
    s, = policy._slices.values()
    exit_, n = s.hold, k.space.count_of(s.hold.id)
    k.activate(exit_, "test")
    k.make_nonconforming(exit_, "test")
    held = k.space.volumes_of(exit_.id).tolist()
    policy._drop(s)
    assert k.space.volumes_of(exit_.id).tolist() == held and len(held) == n > 0


@pytest.mark.parametrize("faults", [False, True])
def test_whole_runs_stay_separated_and_preempted_trips_arrive(tmp_path, faults):
    run = make_run("s_small", "rr_slice", 1, out_dir=tmp_path,
                   overrides=["faults.rogue.rate_per_hour=60", "faults.drift.rate_per_flight_hour=2"] if faults else [])
    policy, checks, flown, two = run.os.space.queue, [], Flown(), []
    run.contexts, run.restored = policy.contexts, {}
    policy.contexts.on_restored.append(lambda *x: (checks.append(x[3]), run.restored.setdefault(
        run.kernel.actors.get(x[0].agent).uid, []).append(x)))
    run.observers.append(flown)
    if faults:                                     # and most rows do not stay in RAM
        pager = MemoryManager(run.os, StorageManager(), 1500, near=10, horizon=60, span=60)
        run.os.mount("state", pager, ops=("memory",))
        run.observers.append(SimpleNamespace(after_step=lambda run: two.extend(two_holders(run.os, pager))))
    m = run.run(350)["metrics"]
    assert policy.stats["preempted"] > 5 and policy.stats["broken_off"] <= (5 if faults else 0)
    assert m["collisions"] == 0 and (faults or m["intrusions"] == 0)
    assert checks and all(map(correct, filter(None, checks)))
    if faults:
        assert two == [] and pager.stats["evicted"] > 0
    else:
        path = flown.compare(run.restored)
        assert path["both"] == path["compared"] > 3
    events = [json.loads(line) for line in open(tmp_path / "events.jsonl")]
    out = {e["actor"] for e in events if e["kind"] == "slice" and e["detail"]["do"] == "out"}
    ends = {e["actor"]: e["detail"]["code"] for e in events if e["kind"] == "actor_end"}
    done = [ends[a] for a in out if a in ends]
    assert done and (faults or set(done) == {0})
