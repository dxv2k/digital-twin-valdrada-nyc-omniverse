"""Context, memory, device and access manager."""
from collections import Counter

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from spatialos.config import grid_of
from spatialos.kernel.calls import CLAIM_EMERGENCY
from spatialos.kernel.errno import EACCES, EAGAIN, EBUSY, EINVAL, ENOENT, EPERM
from spatialos.kernel.signals import SIG_HOLD, SIG_LAND
from spatialos.lib.route import RoutePlanner

from sos import Query, SpatialOS
from sos.managers import mount_managers
from sos.managers.access import AccessManager
from sos.managers.context import OPS, ContextManager, correct, rest_of
from sos.managers.device import Device, DeviceManager, camera
from sos.managers.memory import MemoryManager
from sos.managers.storage import StorageManager
from sos.run import load_os_config
from sos.sdk import Client, InProcess


def boot(*overrides, planner=False):
    cfg = load_os_config("s_small", ["os.grant_ahead_steps=null", *overrides])
    grid = grid_of(cfg)
    static = np.zeros(grid.shape, dtype=bool)
    return SpatialOS(cfg, static=static, planner=RoutePlanner(grid, static, cfg["lib"]) if planner else None)


def client(os, vendor=0):
    c = Client(InProcess(os), vendor=vendor)
    assert c.connect() > 0
    return c


def step(os, *clients):
    for c in clients:
        c.query(0)
    os.step()


# ---- memory -----------------------------------------------------------------------------------------
def paged(os, quota, **kw):
    m = MemoryManager(os, StorageManager(), quota, **{"near": 2, "horizon": 30, "span": 20, "sector_cells": 2, **kw})
    os.mount("state", m, ops=("memory",))
    return m


CELLS = st.tuples(st.integers(0, 3), st.integers(0, 3), st.just(5))
OPS_ = st.lists(st.one_of(
    st.tuples(st.just("reserve"), st.integers(0, 3), st.lists(st.tuples(CELLS, st.integers(1, 120), st.integers(1, 9)),
                                                              min_size=1, max_size=6), st.booleans(), st.booleans()),
    st.tuples(st.just("release"), st.integers(0, 3), st.integers(0, 3), st.none() | st.integers(0, 100)),
    st.tuples(st.just("check"), st.integers(0, 3), CELLS, st.integers(1, 120), st.integers(1, 9)),
    st.tuples(st.just("hold"), st.integers(0, 3), CELLS),
    st.tuples(st.just("steps"), st.integers(1, 15))), max_size=40)


@settings(deadline=None, max_examples=120)
@given(OPS_)
def test_a_table_with_rows_on_disk_answers_as_one_that_holds_them_all(ops):
    worlds = []
    for quota in (None, 6):
        os = boot()
        if quota:
            paged(os, quota, high=0.01, low=0.0)
            os.space.table._pager.on_claim_request = lambda *a: 0      # evicts all it can, refuses nobody
        worlds.append((os, [client(os, v) for v in (1, 1, 2, 2)], []))

    def both(act):
        a, b = (act(*w) for w in worlds)
        assert a == b

    def forward(os, cs, calls):
        step(os, *cs)
        t = os.kernel.space
        return ([c.response and (c.response.status, c.response.result) for c in calls],
                {c.id: (t.count_of(c.id), c.state) for c in os.kernel.claims.by_id.values()})

    for o in ops:
        if o[0] == "reserve":
            _, i, rows, urgent, wait = o
            both(lambda os, cs, calls: calls.append(os.submit(Query("space", "reserve", {
                "volumes": [[*c, os.now + t, os.now + t + d] for c, t, d in rows], "wait": wait,
                "flags": CLAIM_EMERGENCY * urgent, "latest_start": os.now + 200}, cs[i].agent))))
        elif o[0] == "release":
            def release(os, cs, calls):
                held = [c.id for c in os.kernel.claims.by_id.values() if c.owner.id == cs[o[1]].agent]
                return o[2] < len(held) and cs[o[1]].release(held[o[2]], None if o[3] is None else os.now + o[3]).status
            both(release)
        elif o[0] == "check":
            both(lambda os, cs, calls: cs[o[1]].check([[*o[2], os.now + o[3], os.now + o[3] + o[4]]]).result)
        elif o[0] == "hold":
            def hold(os, cs, calls):
                x, y, z = os.kernel.grid.center(*o[2])
                cs[o[1]].report("self", [x, y, z, 0.0, 0.0, 0.0, os.now])
                return cs[o[1]].hold().status
            both(hold)
        else:
            for _ in range(o[1]):
                both(forward)
    for _ in range(3):
        both(forward)
    both(lambda os, cs, calls: {c: os.kernel.space.volumes_of(c).tolist() for c in os.kernel.claims.by_id})


def rows(n, t0, x=0):
    return [[x, i % 50, 5, t0 + i // 50 * 10, t0 + i // 50 * 10 + 5] for i in range(n)]


def test_far_rows_leave_ram_first_and_a_check_brings_back_what_it_needs():
    os = boot()
    m = paged(os, 1000, horizon=900)
    a, b = client(os, 1), client(os, 2)
    near, far = a.reserve(rows(400, 100)), a.reserve(rows(450, 2000))
    step(os, a, b)
    step(os, a, b)
    assert m.usage() == {1: {"rows": 600, "quota": 1000, "on_disk": 250}}
    assert os.call(Query("state", "memory", {}, a.agent)).result == m.usage()
    rid = a.poll(far).result["rid"]
    assert set(os.space.table.away) == {rid} and a.poll(near).status == 0
    hit = rows(450, 2000)[-1]                      # the last rows went first
    assert b.check([hit]).result == {"conflicts": [[os.kernel.grid.vid(*hit[:3]), *hit[3:]]]}
    assert m.stats["loaded"] == 1                  # the row it met, no others
    assert b.check([[*hit[:3], 1900, 1990]]).status == 0 and m.stats["loaded"] == 1


def test_lru_k_keeps_the_part_of_the_city_that_was_looked_at_twice():
    os = boot()
    m = paged(os, 1000, horizon=900, sector_cells=10)
    a = client(os, 1)
    for x in (0, 20, 40):
        a.reserve(rows(200, 300, x))
    step(os, a)
    for x in (20, 20, 20, 40):                     # x = 40 was looked at last, but only once since its grant
        a.check(rows(50, 300, x))
        step(os, a)
    m.evict(1, 200)
    left = Counter(vid // (os.kernel.grid.ny * os.kernel.grid.nz) for vid in os.space.table._tab)
    assert set(left) == {20}


def test_a_vendor_cannot_fill_the_table():
    granted = {}
    for quota in (None, 500):
        os = boot("limits.nr_intervals=1000")
        if quota:
            paged(os, quota, horizon=900, sector_cells=50)
        a, b = client(os, 1), client(os, 2)
        for i in range(5):
            a.reserve(rows(400, 500 * (i + 1)))
            step(os, a, b)
        call = b.reserve(rows(300, 100, 9))
        step(os, a, b)
        granted[quota] = b.poll(call).status
    assert granted == {None: -EAGAIN, 500: 0}


def test_a_request_over_the_quota_waits_but_an_emergency_does_not():
    os = boot()
    m = paged(os, 100, near=60)
    a = client(os, 1)
    calls = [a.reserve(rows(90, 10)), a.reserve(rows(90, 10, 1))]
    step(os, a)
    calls.append(a.reserve(rows(90, 10, 2), flags=CLAIM_EMERGENCY))
    step(os, a)
    assert [(r := a.poll(c)) and r.status for c in calls[1:]] == [None, 0] and m.stats["over_quota"] > 0


def test_it_is_granted_as_the_vendor_gives_rows_back_and_refused_if_it_can_never_fit():
    os = boot()
    paged(os, 100, near=60)
    a = client(os, 1)
    first, second = a.reserve(rows(90, 10)), a.reserve(rows(90, 10, 1))
    never, now = a.reserve(rows(101, 10, 2)), a.reserve(rows(50, 10, 3), wait=False)
    step(os, a)
    assert a.poll(second) is None and a.poll(never).status == a.poll(now).status == -EAGAIN
    a.release(a.poll(first).result["rid"])
    step(os, a)
    step(os, a)
    r = a.poll(second)
    assert r.status == 0 and len(os.space.table.volumes_of(r.result["rid"])) == 90
    assert r.result["shift"] == 0 and os.space.table.volumes_of(r.result["rid"])[0].tolist() == [1, 0, 5, 10, 15]


def test_a_quota_without_a_storage_manager():
    os = boot()
    m = MemoryManager(os, None, 100)
    os.mount("state", m, ops=("memory",))
    a, b = client(os, 1), client(os, 2)
    calls = [(c, c.reserve(rows(90, 2000, x), wait=False)) for x, c in enumerate((a, a, b))]
    step(os, a, b)
    assert [c.poll(i).status for c, i in calls] == [0, -EAGAIN, 0]
    assert m.usage()[1] == {"rows": 90, "quota": 100, "on_disk": 0}


# ---- context ----------------------------------------------------------------------------------------
def fly(os, c, route, t):
    x, y, z, vx, vy, vz = route.state_at(t)
    c.report("self", [x, y, z, vx, vy, vz, os.now])


def interrupted(method="fine", at=40, **kw):
    """An agent on its way from (110, 110) to (890, 110) that holds `at` steps after its departure."""
    os = boot(planner=True)
    cm = ContextManager(os, method, **kw)
    os.mount("state", cm, ops=OPS)
    c, other = client(os, 1), client(os, 2)
    call = c.reserve(route={"points": [[110, 110, 0], [890, 110, 0]], "depart": 10})
    step(os, c, other)
    plan = cm.trip(os.kernel.actors.get(c.agent))
    assert c.poll(call).result["start"] == plan.t_depart == 10
    while os.now < 10 + at:
        fly(os, c, plan, os.now)
        step(os, c, other)
    fly(os, c, plan, os.now)
    assert c.hold().status == 0
    fly(os, c, plan, os.now)
    step(os, c, other)
    cm.checks = []
    cm.on_restored.append(lambda ctx, method, route, check: cm.checks.append(check))
    return os, cm, c, other, plan


def restore(os, *clients):
    call = clients[0].submit(Query("state", "restore"))
    for _ in range(5):
        step(os, *clients)
        r = clients[0].poll(call)
        if r is not None:
            return r


@pytest.mark.parametrize("at", [5, 26, 50, 78, 90])      # climb, its top, cruise, its end, descent
def test_a_trip_goes_on_through_the_same_cells_later_by_one_constant(at):
    os, cm, c, other, plan = interrupted(at=at)
    r = restore(os, c, other)
    assert r.status == 0 and r.result["method"] == "fine" and r.result["points"][-1] == (890.0, 110.0, 0.0)
    check, = cm.checks
    assert correct(check) and check["cells"] > 0
    assert check["delay_max"] - check["delay_min"] <= 3             # it also stopped and started again


def test_the_trip_goes_on_from_where_it_left_its_route_not_from_where_the_holding_place_is_nearest():
    os = boot(planner=True)
    plan = os.planner.plan((110, 110, 0), (890, 110, 0), 10)
    z = plan.points[1][2]
    left, place = (870.0, 110.0, z), (870.0, 110.0, z - 40)        # 20 m before the descent, 40 m below the cruise
    points, joint, passed = rest_of(plan, place, left)
    assert points == [place, left, (890.0, 110.0, z), plan.end] and joint == left
    assert plan.state_at(passed)[0] == pytest.approx(870, abs=0.1)
    assert rest_of(plan, place, place)[1][0] == 890                # what the nearest point would skip


def test_taken_cells_shift_the_trip_then_change_its_layer_then_its_plan():
    found = []
    for until in (30, 300, "all layers"):
        os, cm, c, other, plan = interrupted(limit=100)
        layers = range(2, 12) if until == "all layers" else [plan.cruise_iz]
        t1 = os.now + (300 if until == "all layers" else until)
        # somebody crosses 200 m ahead
        x = int(plan.state_at(os.now)[0] // 20) + 10
        call = other.reserve([[x, y, z, os.now + 1, t1] for y in range(50) for z in layers])
        step(os, c, other)
        assert other.poll(call).status == 0
        r = restore(os, c, other) if until != "all layers" else None
        found.append(r.result["method"] if r else cm.choose(
            cm._saved[os.kernel.actors.get(c.agent).uid][1], os.kernel.actors.get(c.agent), os.now + 6, (),
            os.now + 106))
        if until == 30:
            assert correct(cm.checks[0]) and r.result["depart"] + 20 >= t1
    assert found == ["fine", "alternative", None]


def test_the_coarse_method_keeps_only_the_goal():
    os, cm, c, other, plan = interrupted("coarse")
    assert c.call(Query("state", "context")).result["method"] == "coarse"
    r = restore(os, c, other)
    assert r.result["method"] == "coarse" and r.result["points"][-1] == plan.end and cm.checks == [None]
    assert c.call(Query("state", "context")).status == -ENOENT


# ---- device -----------------------------------------------------------------------------------------
def devices(os, *more):
    d = DeviceManager(os)
    for x in more:
        assert d.register(x) == 0
    os.mount("device", d)
    return d


def use(c, device, **args):
    return c.submit(Query("device", "call", {"device": device, **args}))


def test_parameters_are_checked_and_the_next_call_without_a_conflict_is_served():
    os = boot()
    d = devices(os, camera("camera 12"), Device("radar 2", "radar", 1))
    a, b, c = client(os), client(os), client(os)
    wrong = [a.call(Query("device", "call", {"device": "camera 12", "params": p})) for p in
             ({"direction": 400}, {}, {"direction": "north"}, {"direction": 90, "zoom": 2})]
    assert [r.status for r in wrong] == [-EINVAL] * 4 and "outside 0 .. 360" in wrong[0].result
    assert a.call(Query("device", "call", {"device": "camera 13"})).status == -ENOENT
    calls = [use(a, "camera 12", params={"direction": 90}, duration=3),
             use(c, "camera 12", params={"direction": 90}, duration=5),
             use(b, "camera 12", params={"direction": 10}, duration=2), use(c, "radar 2")]
    step(os, a, b, c)
    # b wants another direction and waits; c looks where a looks
    assert [x.poll(i) is not None for x, i in zip((a, c, b, c), calls)] == [True, True, False, True]
    assert d.table()["camera 12"] == {"type": "camera", "in_use": 1, "limit": 1}
    waited = 0
    while (r := b.poll(calls[2])) is None:
        step(os, a, b, c)
        waited += 1
        assert d.in_use["camera 12"] <= 1
    assert r.status == 0 and waited == 5           # until c is done, not a


def test_joining_a_turn_does_not_keep_others_waiting_for_good():
    os = boot()
    devices(os, camera("camera 12"))
    a, b, c = client(os), client(os), client(os)
    use(a, "camera 12", params={"direction": 90}, duration=6)
    step(os, a, b, c)
    joined = [use(c, "camera 12", params={"direction": 90}, duration=6)]
    step(os, a, b, c)
    assert c.poll(joined[0]).status == 0
    other, waited = use(b, "camera 12", params={"direction": 10}), 0
    while b.poll(other) is None:
        joined.append(use(c, "camera 12", params={"direction": 90}, duration=6))
        step(os, a, b, c)
        waited += 1
        assert waited <= 7                         # the turn joined before it asked


def test_a_turn_ends_with_its_agent():
    os = boot()
    devices(os, Device("lift", "lift", 1, test=lambda: True))
    a, b = client(os), client(os)
    use(a, "lift", duration=500)
    step(os, a, b)
    call = use(b, "lift")
    a.end()
    step(os, b)
    assert b.poll(call).status == 0
    assert DeviceManager(os).register(Device("dead", "lift", 1, test=lambda: False)) == -ENOENT


def test_charging_bays_are_given_out_by_the_device_queue():
    os = boot()
    k = os.kernel
    assert k.add_pad(0, (110, 110, 0)) == 0 and k.add_station(0, (110, 110, 0), 1, (0,)) == 0
    d = devices(os)
    name = "/city/stations/0"
    a, b = client(os), client(os)
    for i, c in enumerate((a, b)):
        os.kernel.syscall(c.agent, 19, {"serial": f"s{i}", "class": "small", "home": name})
        c.report("self", [110.0, 110.0, 0.0, 0.0, 0.0, 0.0, 0])
    step(os, a, b)
    dock = Query("device", "dock", {"station": name})
    first, second = a.submit(Query("device", "dock", {"station": name})), b.submit(dock)
    step(os, a, b)
    assert a.poll(first).status == 0 and b.poll(second) is None
    assert d.table()[name] == {"type": "charging bay", "in_use": 1, "limit": 1}
    assert d.table()["/city/pads/0"]["type"] == "landing place"
    assert a.call(Query("device", "undock")).status == 0
    step(os, a, b)
    assert b.poll(second).status == 0


# ---- access -----------------------------------------------------------------------------------------
def guarded(operator=None, **kw):
    os = boot()
    asked = []

    def person(request):
        asked.append(request)
        return True if operator is None else operator(request)
    access = AccessManager(os, {1: ["operator"], 2: ["emergency"]}, person, **kw)
    os.mount("access", access)
    os.mount("state", access, ops=("tracks", "reservation"))
    return os, access, asked


def airborne(os, c, x=110.0):
    call = c.reserve([[int(x // 20), 5, 5, os.now + 1, os.now + 60]])
    for _ in range(3):
        c.report("self", [x, 110.0, 55.0, 0.0, 0.0, 0.0, os.now])
        os.step()
    return c.poll(call).result["rid"]


def test_the_emergency_flag_needs_the_privilege():
    os, _, _ = guarded()
    for vendor, expect in ((2, 0), (3, -EPERM)):
        c = client(os, vendor)
        call = c.reserve([[1, 1, 5, 10, 20]], flags=CLAIM_EMERGENCY)
        os.step()
        assert c.poll(call).status == expect


def test_only_a_connected_agent_may_call_and_its_vendor_is_what_the_os_noted():
    store = StorageManager()
    os, access, asked = guarded(storage=store)
    gone, c = client(os, 1), client(os, 3)
    number = gone.agent
    gone.end()
    close = {"name": "x", "box": [4, 4, 0, 7, 7, 12]}
    for agent in (0, 1, 999, -1, "2", None, number):       # nobody, the kernel's own, never given out, ended
        for vendor in (0, 1):
            assert access.check(Query("access", "close_area", close, agent, vendor), os.now) == -EPERM
            assert access.check(Query("storage", "delete", {"before": 9}, agent, vendor), os.now) == -EPERM
    q = Query("access", "close_area", close, c.agent, 1)   # says it is the operator
    assert access.check(q, os.now) == -EPERM and q.vendor == 3
    assert access.check(Query("access", "connect", {"vendor": 3}), os.now) == 0


def test_flags_are_read_as_the_kernel_reads_them():
    os, access, _ = guarded()
    c = client(os, 3)
    flag = lambda f: access.check(Query("space", "reserve", {"flags": f}, c.agent), os.now)
    assert [flag(f) for f in (0, 1, True, np.int64(1), np.uint8(3), "1", 1.0)] == [
        0, -EPERM, -EPERM, -EPERM, -EPERM, -EINVAL, -EINVAL]


def test_who_may_read_whose_tracks_and_reservations():
    os, _, _ = guarded()
    a, b = client(os, 3), client(os, 4)
    rid = airborne(os, a)
    region = [0, 0, 0, 300, 300, 120]
    look = lambda: b.call(Query("state", "tracks", {"region": region})).result
    read = lambda: b.call(Query("state", "reservation", {"rid": rid}))
    assert b.read("/city/tracks", region).status == -EACCES
    assert look() == {"tracks": [], "hidden": 1} and read().status == -EACCES
    a.call(Query("access", "share", {"vendor": 4}))
    assert len(look()["tracks"]) == 1 and read().result["vendor"] == 3
    a.call(Query("access", "unshare", {"vendor": 4}))
    assert look()["hidden"] == 1


def test_an_order_to_an_airborne_uav_waits_for_the_operator():
    answers = iter([None, None, True, False])
    os, access, asked = guarded(lambda r: next(answers))
    op, uav = client(os, 1), client(os, 3)
    airborne(os, uav)
    assert uav.call(Query("access", "land", {"agent": op.agent})).status == -EPERM
    call = op.submit(Query("access", "take_space", {"agent": uav.agent}))
    for waiting in (True, True, False):
        uav.report("self", [110.0, 110.0, 55.0, 0.0, 0.0, 0.0, os.now])
        step(os, op)
        r = op.poll(call)
        assert (r is None) == waiting
    assert r.status == 0 and uav.query(0).signals & (1 << SIG_HOLD)
    assert op.call(Query("access", "land", {"agent": uav.agent})).status == -EACCES
    assert not uav.query(0).signals & (1 << SIG_LAND)
    assert [(x["op"], x["granted"]) for x in op.call(Query("access", "log")).result] == [
        ("take_space", True), ("land", False)]


def test_closing_an_area_asks_only_if_something_is_reserved_in_it():
    os, _, asked = guarded()
    op, c = client(os, 1), client(os, 3)
    call = c.reserve([[5, 5, 5, 10, 20]])
    step(os, op, c)
    close = lambda name, box: op.call(Query("access", "close_area", {"name": name, "box": box}))
    assert close("empty", [20, 20, 0, 22, 22, 12]).status == 0 and asked == []
    assert close("used", [4, 4, 0, 7, 7, 12]).result == {"rids": [c.poll(call).result["rid"]]}
    assert [r["op"] for r in asked] == ["close_area"]
    assert c.check([[5, 5, 5, 30, 40]]).status == -EBUSY


def test_history_is_deleted_only_with_permission():
    store = StorageManager()
    store.execute(Query("storage", "log", {"rows": [{"t": 1, "kind": "old"}, {"t": 50, "kind": "new"}]}), 0)
    answers = iter([False, True])
    os, _, _ = guarded(lambda r: next(answers), storage=store)
    op = client(os, 1)
    kinds = lambda: [e["kind"] for e in store.execute(Query("storage", "retrieve", {}), 0).result["events"]]
    assert op.call(Query("access", "delete_history", {"before": 10})).status == -EACCES and kinds() == ["old", "new"]
    assert op.call(Query("access", "delete_history", {"before": 10})).status == 0 and kinds() == ["new"]


def test_changing_a_group_is_confirmed():
    os, access, asked = guarded()
    op = client(os, 1)
    assert op.call(Query("access", "set_group", {"vendor": 7, "privileges": ["emergency"]})).status == 0
    assert access.has(7, "emergency") and asked[0]["target_vendor"] == 7
    assert op.call(Query("access", "set_group", {"vendor": 7, "privileges": ["root"]})).status == -EINVAL


def test_all_managers_on_one_os():
    os = boot("os.policy=rr_slice", planner=True)
    m = mount_managers(os, StorageManager(), quota=400, privileges={1: ["operator"]})
    a, b = client(os, 1), client(os, 2)
    assert m.device.devices == {} and os.module("state", "restore") is m.context is os.space.queue.contexts
    calls = [c.reserve(route={"points": [[110, 110, 0], [890, 110, 0]], "depart": 10 + 600 * i})
             for i, c in enumerate((a, b, a, b, a))]
    step(os, a, b)
    step(os, a, b)
    assert all(c.poll(i).status == 0 for c, i in zip((a, b, a, b, a), calls))
    assert a.call(Query("state", "memory")).result[1]["on_disk"] > 0
