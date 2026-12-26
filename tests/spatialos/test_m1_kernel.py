"""M1: calls, tables, permissions, reaper, scheduler, event log (spec section 12, M1)."""
import json
from dataclasses import replace

import numpy as np
import pytest

from spatialos.config import grid_of, kernel_params, load_config
from spatialos.kernel import calls as C
from spatialos.kernel.calls import ActorState, ClaimState
from spatialos.kernel.errno import EAGAIN, EBADF, EBUSY, ECHILD, EINVAL, ENOENT, ENOSYS, EPERM
from spatialos.kernel.kernel import Kernel
from spatialos.kernel.limits import INIT, Limits
from spatialos.kernel.signals import NSIG, SIG_CHILD, SIG_HOLD, sigmask

CFG = load_config()
GRID, PARAMS = grid_of(CFG), kernel_params(CFG)


def make(static=None, params=PARAMS, **kw):
    kw.setdefault("keep_events", True)
    return Kernel(GRID, static, params, **kw)


def connect(k, parent=0):
    return k.syscall(parent, C.SYS_CONNECT, k.init_credentials)[0]


def call(k, a, nr, *args):
    return k.syscall(a, nr, *args)[0]


def tick(k, *alive, n=1):
    for _ in range(n):
        for a in alive:
            k.syscall(a, C.SYS_TIME)
        k.tick()


# ---- claims
def test_claim_is_requested_then_accepted_then_expires():
    k = make()
    a = connect(k)
    cd = call(k, a, C.SYS_CLAIM, [(1, 1, 4, 2, 5), (2, 1, 4, 3, 6)])
    assert cd == 0
    state, vols = call(k, a, C.SYS_READ, cd)
    assert state is ClaimState.REQUESTED and len(vols) == 2
    assert k.space.size() == 0
    s = k.tick()
    assert (s["decided"], s["accepted"], s["queue_len"], s["intervals"]) == (1, 1, 0, 2)
    q = call(k, a, C.SYS_QUERY, cd)
    assert q == {"state": ClaimState.ACCEPTED, "owner": a, "n_volumes": 2, "t0": 2, "t1": 6, "flags": 0}
    cid = k.claim_id_of(a, cd)
    tick(k, a, n=4)
    assert k.now == 5 and call(k, a, C.SYS_QUERY, cd)["n_volumes"] == 1
    tick(k, a)
    assert k.claim_state(cid) is ClaimState.CLEARED and k.space.size() == 0
    assert call(k, a, C.SYS_QUERY, cd) == -EBADF
    assert call(k, a, C.SYS_USAGE)["voxel_seconds"] == 6.0


def test_all_or_nothing():
    static = np.zeros(GRID.shape, dtype=bool)
    static[9, 9, 4] = True
    k = make(static)
    a, b = connect(k), connect(k)
    call(k, a, C.SYS_CLAIM, [(5, 5, 4, 10, 20)])
    k.tick()
    before = k.space.size()
    bad = [(1, 1, 4, 10, 20), (5, 5, 4, 19, 25), (2, 2, 4, 10, 20)]
    cd = call(k, b, C.SYS_CLAIM, bad)
    cd2 = call(k, b, C.SYS_CLAIM, [(1, 2, 4, 10, 20), (9, 9, 4, 10, 20)])      # static voxel
    s = k.tick()
    assert s["rejected"] == 2 and k.space.size() == before
    assert all(k.space.occupied_at(GRID.vid(x, y, 4), 15) == 0 for x, y in ((1, 1), (2, 2), (1, 2)))
    # K1: the error is read once, then the descriptor is free
    assert call(k, b, C.SYS_QUERY, cd) == -EBUSY and call(k, b, C.SYS_QUERY, cd) == -EBADF
    assert call(k, b, C.SYS_READ, cd2) == -EBUSY and call(k, b, C.SYS_READ, cd2) == -EBADF
    # touching in time is no conflict
    assert call(k, b, C.SYS_CHECK, [(5, 5, 4, 20, 25), (5, 5, 4, 5, 10)]) == 0
    # check names the interval that is in the way
    assert call(k, b, C.SYS_CHECK, bad) == (-EBUSY, [(GRID.vid(5, 5, 4), 10, 20)])


def test_own_older_claim_is_no_conflict_and_loses_the_overlap():
    k = make()
    a = connect(k)
    one = call(k, a, C.SYS_CLAIM, [(1, 1, 4, 5, 15), (2, 1, 4, 5, 15)])
    k.tick()
    two = call(k, a, C.SYS_CLAIM, [(1, 1, 4, 10, 20)])
    k.tick()
    assert call(k, a, C.SYS_READ, two)[1].tolist() == [[1, 1, 4, 10, 20]]
    assert call(k, a, C.SYS_READ, one)[1].tolist() == [[1, 1, 4, 5, 10], [2, 1, 4, 5, 15]]


def test_release_full_from_tick_and_while_requested():
    k = make()
    a = connect(k)
    cd = call(k, a, C.SYS_CLAIM, [(i, 1, 4, 10 + i, 20 + i) for i in range(5)])
    k.tick()
    assert call(k, a, C.SYS_RELEASE, cd, 13) == 0
    assert [v[0] for v in call(k, a, C.SYS_READ, cd)[1].tolist()] == [0, 1, 2]
    assert call(k, a, C.SYS_RELEASE, cd) == 0
    assert k.space.size() == 0 and call(k, a, C.SYS_RELEASE, cd) == -EBADF
    cd = call(k, a, C.SYS_CLAIM, [(1, 1, 4, 10, 20)])
    call(k, a, C.SYS_RELEASE, cd)
    s = k.tick()
    assert s["decided"] == 0 and k.space.size() == 0 and s["claims"] == 0


def test_emergency_takes_from_ordinary_but_not_from_emergency_or_static():
    static = np.zeros(GRID.shape, dtype=bool)
    static[9, 9, 0] = True
    k = make(static)
    a, b, c = connect(k), connect(k), connect(k)
    cda = call(k, a, C.SYS_CLAIM, [(1, 1, 4, 5, 30)])
    k.tick()
    cdb = call(k, b, C.SYS_CLAIM, [(1, 1, 4, 10, 20)], C.CLAIM_EMERGENCY)
    k.tick()
    assert call(k, b, C.SYS_QUERY, cdb)["state"] is ClaimState.ACCEPTED
    res, sig = k.syscall(a, C.SYS_READ, cda)
    assert res[1].tolist() == [[1, 1, 4, 5, 10], [1, 1, 4, 20, 30]]
    assert sig == sigmask(6)                                  # SIG_REVOKE
    e1 = call(k, c, C.SYS_CLAIM, [(1, 1, 4, 19, 25)], C.CLAIM_EMERGENCY)
    e2 = call(k, c, C.SYS_CLAIM, [(9, 9, 0, 19, 25)], C.CLAIM_EMERGENCY)
    k.tick()
    assert call(k, c, C.SYS_QUERY, e1) == -EBUSY and call(k, c, C.SYS_QUERY, e2) == -EBUSY


@pytest.mark.parametrize("target,flags,err", [
    ([], 0, EINVAL), ([(1, 1, 1, 5)], 0, EINVAL), ([(1, 1, 1, 5, 5)], 0, EINVAL), ([(1, 1, 1, 6, 5)], 0, EINVAL),
    ([(-1, 1, 1, 5, 6)], 0, EINVAL), ([(50, 1, 1, 5, 6)], 0, EINVAL), ([(1, 1, 12, 5, 6)], 0, EINVAL),
    ([(1, 1, 1, -1, 6)], 0, EINVAL), ([(1, 1, 1, 5, 3601)], 0, EINVAL), ([(1, 1, 1, 5, 2**40)], 0, EINVAL),
    ([(1, 1, 1, 5, 2**90)], 0, EINVAL), ([(1.0, 1, 1, 5, 6)], 0, EINVAL), (7, 0, EINVAL), (None, 0, EINVAL),
    (np.zeros((2, 5)), 0, EINVAL), (np.array([[1, 1, 1, 5, 2**33 + 6]]), 0, EINVAL),
    ([(1, 1, 1, 5, 6)] * 4097, 0, EINVAL), ([(1, 1, 1, 5, 6)], C.CLAIM_HOLD, EINVAL),
    ([(1, 1, 1, 5, 6)], C.CLAIM_NOFLY, EINVAL), ([(1, 1, 1, 5, 6)], 1 << 20, EINVAL), ([(1, 1, 1, 5, 6)], "x", EINVAL),
    ("/city/pads/99", 0, ENOENT), ("/city/tracks", 0, EINVAL), ([(1, 1, 1, 5, 6)], C.CLAIM_SHARED, ENOSYS),
])
def test_bad_claims_are_refused_at_once(target, flags, err):
    k = make()
    a = connect(k)
    assert call(k, a, C.SYS_CLAIM, target, flags) == -err
    assert k.tick()["decided"] == 0


def test_a_queued_claim_is_a_private_copy():
    k = make()
    a = connect(k)
    v = np.array([[1, 1, 4, 5, 9]], dtype=np.int32)
    cd = call(k, a, C.SYS_CLAIM, v)
    v[:] = 10**6
    k.tick()
    assert call(k, a, C.SYS_READ, cd)[1].tolist() == [[1, 1, 4, 5, 9]]


def test_past_part_of_a_queued_claim_is_dropped_at_decision():
    k = make(params=replace(PARAMS, claims_per_tick=1))
    a = connect(k)
    cds = [call(k, a, C.SYS_CLAIM, [(i, 1, 4, 0, 2), (i, 2, 4, 0, 9)]) for i in range(2)]
    late = call(k, a, C.SYS_CLAIM, [(7, 7, 4, 0, 2)])
    tick(k, a, n=2)
    assert call(k, a, C.SYS_READ, cds[1])[1].tolist() == [[1, 2, 4, 2, 9]]
    tick(k, a)
    assert call(k, a, C.SYS_QUERY, late) == -EINVAL


# ---- unknown calls and bad arguments
@pytest.mark.parametrize("nr", [0, C.NR_CALLS + 1, -1, 1000, "x", None, 2.5])
def test_unknown_call_numbers(nr):
    k = make()
    a = connect(k)
    assert k.syscall(a, nr) == (-ENOSYS, 0)
    assert k.syscall(0, nr) == (-ENOSYS, 0)
    k.tick()


def test_every_call_survives_garbage_arguments():
    k = make()
    a = connect(k)
    junk = [None, "zz", -5, 3.7, (1, 2), [None], {"a": 1}, float("nan"), object(), 2**80, np.zeros(3)]
    for nr in range(2, 19):                                   # connect takes any credentials from an actor
        if nr == C.SYS_END:
            continue
        for j in junk:
            for args in ((j,), (j, j), (1, j), (j, 1), (j, j, j)):
                res, _ = k.syscall(a, nr, *args)
                assert res is not None
    assert call(k, a, C.SYS_TIME, 1) == -EINVAL and call(k, a, C.SYS_HOLD, 1) == -EINVAL
    assert call(k, a, C.SYS_END, "x") == -EINVAL
    for bad in (-1, 10**9, "a", None, 1.5):
        assert k.syscall(bad, C.SYS_TIME) == (-EPERM, 0)
    tick(k, a, n=3)
    assert k.actor_state(a) is ActorState.FLYING


def test_unconnected_and_down_callers():
    k = make()
    assert k.syscall(0, C.SYS_TIME) == (-EPERM, 0)
    assert k.syscall(0, C.SYS_CONNECT, "guess") == (-EPERM, 0)
    a = connect(k)
    assert call(k, a, C.SYS_MY_ID) == a
    assert call(k, a, C.SYS_END, 3) == 0
    assert k.actor_state(a) is ActorState.DOWN
    assert k.syscall(a, C.SYS_TIME) == (-EPERM, 0)


# ---- fixed tables
def test_actor_table_full_at_the_real_size():
    k = make()
    n = 0
    while (r := connect(k)) > 0:
        n += 1
    assert r == -EAGAIN and n == Limits().nr_actors - 2       # slot 0 unused, slot 1 init
    first = 2
    call(k, first, C.SYS_END, 0)
    s = k.tick()
    assert s["actors"] == n + 1 and connect(k) == -EAGAIN     # a DOWN record still holds its slot
    assert call(k, INIT, C.SYS_COLLECT)[0] == first
    assert connect(k) == first
    assert any(e["detail"]["table"] == "actors" for e in k.events.records if e["kind"] == C.EV_TABLE_FULL)


def test_claim_and_descriptor_tables_full():
    k = make(limits=Limits(nr_claims=31))
    a, b = connect(k), connect(k)
    got = [call(k, a, C.SYS_CLAIM, [(i, 0, 4, 5, 9)]) for i in range(21)]
    assert got == list(range(20)) + [-EAGAIN]                 # NR_OPEN descriptors
    got = [call(k, b, C.SYS_CLAIM, [(i, 1, 4, 5, 9)]) for i in range(11)]
    assert got == list(range(10)) + [-EAGAIN]                 # 30 claim slots
    assert k.tick()["accepted"] == 30
    call(k, a, C.SYS_RELEASE, 7)
    assert call(k, a, C.SYS_CLAIM, [(40, 0, 4, 5, 9)]) == 7
    assert k.tick()["accepted"] == 1
    tables = [e["detail"]["table"] for e in k.events.records if e["kind"] == C.EV_TABLE_FULL]
    assert tables == ["descriptors", "claims"]


def test_kernel_made_claims_survive_a_full_claim_table():
    k = make(limits=Limits(nr_claims=2))
    a = connect(k)
    call(k, a, C.SYS_CLAIM, [(1, 1, 4, 0, 50)])
    k.tick()
    assert k.add_zone(1, (0, 0, 0, 1, 1, 12), "nofly") == -EAGAIN
    assert call(k, a, C.SYS_QUERY, "/city/zones/1") == -ENOENT
    k.syscall(a, C.SYS_REPORT, C.REPORT_SELF, (30.0, 30.0, 45.0, 0.0, 0.0, 0.0, k.now))
    assert call(k, a, C.SYS_HOLD) == -EAGAIN
    for _ in range(20):                                       # LOST: no room for the contingency volume
        k.tick()
    assert k.claim_state(1) is ClaimState.CONTINGENT


def test_name_table_full():
    k = make(limits=Limits(nr_names=3))
    assert k.add_pad(1, (10, 10, 0)) == 0 and k.add_sensor(1, (0, 0, 30), 500) == 0
    assert k.add_zone(1, (0, 0, 0, 1, 1, 12), "corridor") == 0
    assert k.add_pad(2, (50, 50, 0)) == -EAGAIN
    assert k.add_zone(2, (3, 3, 0, 4, 4, 12), "nofly") == -EAGAIN and k.space.size() == 0
    a = connect(k)
    assert call(k, a, C.SYS_QUERY, "/city/pads/2") == -ENOENT
    k.tick()


def test_track_table_full():
    k = make(limits=Limits(nr_tracks=5))
    a = connect(k)
    k.syscall(a, C.SYS_REPORT, C.REPORT_SELF, (10.0, 10.0, 45.0, 0.0, 0.0, 0.0, 0))
    k.push_detections([(100.0 * i + 100, 500.0, 45.0) for i in range(8)])
    s = k.tick()
    assert (s["tracks"], s["unknown_tracks"]) == (5, 4)
    assert [e["detail"]["table"] for e in k.events.records if e["kind"] == C.EV_TABLE_FULL] == ["tracks"]
    assert call(k, a, C.SYS_REPORT, C.REPORT_DETECTION, [(1.0, 1.0, 1.0)] * 6) == -EAGAIN
    tick(k, a, n=7)
    assert len(k.tracks) == 1


def test_space_table_full():
    k = make(limits=Limits(nr_intervals=10))
    a, b = connect(k), connect(k)
    call(k, a, C.SYS_CLAIM, [(i, 0, 4, 1, 5) for i in range(7)])
    k.tick()
    asked = [(i, 1, 4, 1, 20) for i in range(4)]
    for flags in (0, C.CLAIM_EMERGENCY):
        cd = call(k, b, C.SYS_CLAIM, [(i, 1, 4, k.now, 20) for i in range(4)], flags)
        tick(k, a, b)
        assert call(k, b, C.SYS_QUERY, cd) == -EAGAIN and k.space.size() == 7      # nothing of it went in
    assert [e["detail"]["table"] for e in k.events.records if e["kind"] == C.EV_TABLE_FULL] == ["space"] * 2
    fits = call(k, b, C.SYS_CLAIM, [(i, 2, 4, 5, 20) for i in range(3)])
    tick(k, a, b)
    assert call(k, b, C.SYS_QUERY, fits)["n_volumes"] == 3 and k.space.size() == 10
    k.syscall(a, C.SYS_REPORT, C.REPORT_SELF, (900.0, 900.0, 45.0, 0.0, 0.0, 0.0, k.now))
    assert call(k, a, C.SYS_HOLD) >= 0 and k.space.size() == 12                      # a hold is never refused
    tick(k, a, b)
    assert k.now == 5                                                                # the first claim is over
    cd = call(k, b, C.SYS_CLAIM, [(*v[:3], k.now, 20) for v in asked])
    tick(k, a, b)
    assert call(k, b, C.SYS_QUERY, cd)["state"] is ClaimState.ACCEPTED


# ---- claims of init
def test_a_claim_of_init_expires_like_any_other():
    k = make()
    k.add_zone(1, (0, 0, 0, 1, 1, 12), "nofly")
    cd = call(k, INIT, C.SYS_CLAIM, [(5, 5, 4, 0, 5)])
    cid = k.claim_id_of(INIT, cd)
    tick(k, n=4)
    assert k.claim_state(cid) is ClaimState.ACCEPTED and len(k.claims_of(INIT)) == 2
    tick(k)
    assert k.claim_state(cid) is ClaimState.CLEARED and call(k, INIT, C.SYS_QUERY, cd) == -EBADF
    assert k.space.size() == GRID.nz == k.space.count_of(k.claims_of(INIT)[0])       # the zone stays


@pytest.mark.parametrize("flags", [0, C.CLAIM_EMERGENCY])
def test_init_cannot_claim_its_own_no_fly_zone(flags):
    k = make()
    k.add_zone(1, (0, 0, 0, 2, 2, 12), "nofly")
    assert call(k, INIT, C.SYS_CHECK, [(1, 1, 4, 5, 9)])[0] == -EBUSY
    cd = call(k, INIT, C.SYS_CLAIM, [(1, 1, 4, 5, 9)], flags)
    k.tick()
    assert call(k, INIT, C.SYS_QUERY, cd) == -EBUSY and k.space.size() == 4 * GRID.nz


def test_hold_by_init_leaves_its_zones_alone():
    k = make()
    k.add_zone(1, (0, 0, 0, 2, 2, 12), "nofly")
    k.syscall(INIT, C.SYS_REPORT, C.REPORT_SELF, (500.0, 500.0, 45.0, 0.0, 0.0, 0.0, 0))
    assert call(k, INIT, C.SYS_HOLD) == 0
    tick(k, n=3)
    assert k.space.size() == 4 * GRID.nz + 2 and k.claim_state(k.claims_of(INIT)[0]) is ClaimState.ACCEPTED


# ---- names
def test_names_and_claims_by_name():
    k = make()
    k.add_pad(7, (30.0, 50.0, 0.0))
    k.add_zone("z", (10, 10, 0, 12, 12, 12), "nofly")
    k.add_zone("c", (20, 20, 4, 22, 21, 5), "corridor")
    k.add_sensor(3, (300, 300, 30), 500)
    a = connect(k)
    pad = {"kind": "pad", "id": 7, "position": (30.0, 50.0, 0.0), "column": (1, 2)}
    assert call(k, a, C.SYS_QUERY, "/city/pads/7") == pad == call(k, a, C.SYS_READ, "/city/pads/7")
    assert call(k, a, C.SYS_QUERY, "/city/zones/z") == {"kind": "nofly", "id": "z", "box": (10, 10, 0, 12, 12, 12)}
    assert call(k, a, C.SYS_QUERY, "/city/sensors/3")["range"] == 500
    assert call(k, a, C.SYS_QUERY, "/nowhere") == -ENOENT
    cd = call(k, a, C.SYS_CLAIM, "/city/pads/7")
    zone = call(k, a, C.SYS_CLAIM, "/city/zones/z")
    lane = call(k, a, C.SYS_CLAIM, "/city/zones/c")
    k.tick()
    q = call(k, a, C.SYS_QUERY, cd)
    assert (q["n_volumes"], q["t1"]) == (GRID.nz, PARAMS.hold_ttl)
    assert call(k, a, C.SYS_QUERY, zone) == -EBUSY            # the no-fly zone belongs to init
    assert call(k, a, C.SYS_QUERY, lane)["n_volumes"] == 2
    e = call(k, a, C.SYS_CLAIM, [(11, 11, 4, 100, 110)], C.CLAIM_EMERGENCY)
    tick(k, a, n=200)
    assert call(k, a, C.SYS_QUERY, e) == -EBUSY
    assert call(k, a, C.SYS_CHECK, [(11, 11, 4, 3000, 3001)])[0] == -EBUSY


# ---- geofence
def test_geofence_only_shrinks_binds_claims_and_is_inherited():
    k = make()
    a = connect(k)
    assert call(k, a, C.SYS_GEOFENCE, (10, 10, 0, 20, 20, 12)) == 0
    for wider in ((9, 10, 0, 20, 20, 12), (10, 10, 0, 21, 20, 12), (0, 0, 0, 50, 50, 12)):
        assert call(k, a, C.SYS_GEOFENCE, wider) == -EPERM
    for bad in ((10, 10, 0, 10, 20, 12), (1, 2, 3), "box", (10, 10, 0, 20, 20, 13), None):
        assert call(k, a, C.SYS_GEOFENCE, bad) == -EINVAL
    inside, outside = [(19, 19, 11, 5, 9)], [(19, 19, 11, 5, 9), (20, 19, 11, 5, 9)]
    child = connect(k, a)
    for who in (a, child):
        assert call(k, who, C.SYS_CLAIM, outside) == -EPERM
        assert call(k, who, C.SYS_CHECK, outside) == -EPERM
        assert call(k, who, C.SYS_CHECK, inside) == 0
    assert call(k, child, C.SYS_GEOFENCE, (0, 0, 0, 50, 50, 12)) == -EPERM
    assert call(k, child, C.SYS_GEOFENCE, (11, 11, 0, 12, 12, 12)) == 0
    assert call(k, a, C.SYS_CLAIM, inside) >= 0               # the parent keeps its own


# ---- signal permissions
def test_signal_permissions():
    k = make()
    op, other = connect(k), connect(k)
    drone = connect(k, op)
    grandchild = connect(k, drone)
    assert call(k, other, C.SYS_SIGNAL, drone, SIG_HOLD) == -EPERM
    assert call(k, drone, C.SYS_SIGNAL, op, SIG_HOLD) == -EPERM
    assert call(k, drone, C.SYS_SIGNAL, drone, SIG_HOLD) == -EPERM
    assert call(k, op, C.SYS_SIGNAL, INIT, SIG_HOLD) == -EPERM
    for sender in (op, INIT, drone):
        assert call(k, sender, C.SYS_SIGNAL, grandchild, SIG_HOLD) == 0
        assert k.syscall(grandchild, C.SYS_TIME) == (0, sigmask(SIG_HOLD))
    for target, sig in ((drone, 0), (drone, NSIG + 1), (drone, "x"), (999, 1), (0, 1)):
        assert call(k, op, C.SYS_SIGNAL, target, sig) == -EINVAL


# ---- collect and the reaper
def test_collect_returns_code_and_usage_and_frees_the_slot():
    k = make()
    op = connect(k)
    d1, d2 = connect(k, op), connect(k, op)
    assert call(k, op, C.SYS_COLLECT) == -ECHILD
    call(k, d1, C.SYS_TIME)
    call(k, d1, C.SYS_END, 4)
    res, sig = k.syscall(op, C.SYS_TIME)
    assert sig == sigmask(SIG_CHILD)
    assert call(k, op, C.SYS_COLLECT, d2) == -ECHILD          # still flying
    assert call(k, INIT, C.SYS_COLLECT) == -ECHILD            # not init's child
    cid, code, usage = call(k, op, C.SYS_COLLECT, d1)
    assert (cid, code, usage["calls"]) == (d1, 4, 2)
    assert k.actor_state(d1) is ActorState.FREE and call(k, op, C.SYS_COLLECT) == -ECHILD


@pytest.mark.parametrize("gone", ["down", "lost", "freed"])
def test_reaper_collects_when_the_parent_is_gone(gone):
    k = make()
    op = connect(k)
    drone = connect(k, op)
    if gone == "down":
        call(k, op, C.SYS_END, 0)
    elif gone == "freed":
        call(k, op, C.SYS_END, 0)
        call(k, INIT, C.SYS_COLLECT, op)
    else:
        tick(k, drone, n=PARAMS.link_timeout + 1)
        assert k.actor_state(op) is ActorState.LOST
    call(k, drone, C.SYS_END, 0)
    ticks = 0
    while k.actor_state(drone) is not ActorState.FREE:
        k.tick()
        ticks += 1
    assert ticks <= 2 <= PARAMS.reap_ttl + 1
    ev = [e for e in k.events.records if e["kind"] == C.EV_ACTOR_REAPED and e["actor"] == drone]
    assert ev[0]["detail"] == {"by": INIT, "reparented": True, "code": 0}


def test_reaper_collects_what_a_live_parent_ignores():
    k = make()
    op = connect(k)
    drone = connect(k, op)
    call(k, drone, C.SYS_END, 0)
    tick(k, op, n=PARAMS.reap_ttl)
    assert k.actor_state(drone) is ActorState.DOWN            # the parent had its time
    tick(k, op)
    assert k.actor_state(drone) is ActorState.FREE and k.actor_state(op) is ActorState.FLYING
    assert call(k, op, C.SYS_COLLECT) == -ECHILD


# ---- scheduler
def flood(k, a, b, decisions):
    """Keeps both actors' queues non-empty; returns the actor of each decision, in order."""
    order = []
    i = 0
    while len(order) < decisions:
        for who in (a, b):
            for cd in range(20):
                q = call(k, who, C.SYS_QUERY, cd)
                if q == -EBADF or isinstance(q, dict) and q["state"] is ClaimState.ACCEPTED \
                        and call(k, who, C.SYS_RELEASE, cd) == 0:
                    i += 1
                    assert call(k, who, C.SYS_CLAIM, [(i % 50, i // 50 % 50, 4, k.now + 5, k.now + 9)]) >= 0
        n = len(k.events.records)
        k.tick()
        order += [e["actor"] for e in k.events.records[n:] if e["kind"] == C.EV_CLAIM_DECISION]
    return order[:decisions]


def test_counter_scheduler_serves_in_proportion_to_priority():
    k = make(params=replace(PARAMS, claims_per_tick=4, scheduler="counter"))
    a, b = connect(k), connect(k)
    for who, prio in ((a, 15), (b, 5)):
        k.actors.get(who).priority = k.actors.get(who).counter = prio
    order = flood(k, a, b, 1000)
    assert 2.7 <= order.count(a) / order.count(b) <= 3.3
    assert order[:20].count(b) == 5                           # the low priority one is not starved


def test_fcfs_scheduler_is_arrival_order_and_counter_is_not():
    for policy in ("fcfs", "counter"):
        k = make(params=replace(PARAMS, claims_per_tick=3, scheduler=policy))
        who = [connect(k) for _ in range(3)]
        for i, w in enumerate(who):
            k.actors.get(w).counter = i + 1
        asked = [w for _ in range(4) for w in who]
        for i, w in enumerate(asked):
            call(k, w, C.SYS_CLAIM, [(i, 0, 4, 5, 90)])
        e = call(k, who[0], C.SYS_CLAIM, [(49, 0, 4, 5, 90)], C.CLAIM_EMERGENCY)
        assert k.tick()["queue_len"] == 10
        assert call(k, who[0], C.SYS_QUERY, e)["state"] is ClaimState.ACCEPTED    # first although asked last
        tick(k, *who, n=4)
        got = [ev["actor"] for ev in k.events.records if ev["kind"] == C.EV_CLAIM_DECISION]
        assert len(got) == 13 and got[0] == who[0]
        assert (got[1:] == asked) == (policy == "fcfs")


def test_counter_recharge_applies_to_all_actors():
    k = make(params=replace(PARAMS, claims_per_tick=1))
    a, idle = connect(k), connect(k)
    k.actors.get(a).counter = 0
    k.actors.get(idle).counter = 9
    call(k, a, C.SYS_CLAIM, [(1, 1, 4, 5, 9)])
    k.tick()
    assert k.actors.get(a).counter == PARAMS.priority - 1
    assert k.actors.get(idle).counter == 9 // 2 + PARAMS.priority


def test_wall_time_budget_leaves_the_rest_queued():
    t = [0.0]

    def clock():
        t[0] += 0.1
        return t[0]

    k = make(params=replace(PARAMS, claim_budget_s=0.45), clock=clock)
    a = connect(k)
    for i in range(12):
        call(k, a, C.SYS_CLAIM, [(i, 1, 4, 5, 9)])
    s = k.tick()
    assert 0 < s["decided"] < 12 and s["queue_len"] == 12 - s["decided"]
    assert len(k.decision_times) == s["decided"]


def test_released_and_dead_requests_leave_the_queue():
    for policy in ("fcfs", "counter"):
        k = make(params=replace(PARAMS, claims_per_tick=1, scheduler=policy))
        a, b = connect(k), connect(k)
        cds = [call(k, a, C.SYS_CLAIM, [(i, 1, 4, 5, 90)]) for i in range(4)]
        for i in range(3):
            call(k, b, C.SYS_CLAIM, [(i, 2, 4, 5, 90)])
        call(k, a, C.SYS_RELEASE, cds[0])
        call(k, b, C.SYS_END, 0)
        assert k.tick()["queue_len"] == 2
        tick(k, a, n=3)
        assert len(k.scheduler) == 0 and len(k.claims_of(a)) == 3


# ---- modules
def test_module_may_veto_a_claim():
    class Veto:
        def on_claim_request(self, actor, volumes):
            return EPERM if volumes[0][0] == 3 else None

    k = make()
    k.register_module(Veto())
    a = connect(k)
    ok, no = call(k, a, C.SYS_CLAIM, [(2, 1, 4, 5, 9)]), call(k, a, C.SYS_CLAIM, [(3, 1, 4, 5, 9)])
    k.tick()
    assert call(k, a, C.SYS_QUERY, ok)["state"] is ClaimState.ACCEPTED
    assert call(k, a, C.SYS_QUERY, no) == -EPERM and k.space.size() == 1


# ---- event log
def test_event_log_file(tmp_path):
    path = tmp_path / "events.jsonl"
    k = make(event_path=str(path))
    a = connect(k)
    call(k, a, C.SYS_CLAIM, [(1, 1, 4, 5, 9)])
    b = connect(k)
    call(k, b, C.SYS_CLAIM, [(1, 1, 4, 5, 9)])
    k.tick()
    assert call(k, a, C.SYS_FLUSH) == 0
    lines = [json.loads(x) for x in path.read_text().splitlines()]
    assert lines == json.loads(json.dumps(k.events.records))
    assert all(set(e) == {"t", "kind", "actor", "claim", "detail"} for e in lines)
    dec = [e for e in lines if e["kind"] == "claim_decision"]
    assert [(e["actor"], e["detail"]["result"]) for e in dec] == [(a, 0), (b, -EBUSY)]
    assert dec[1]["detail"]["conflicts"] == [[GRID.vid(1, 1, 4), 5, 9]] and dec[1]["detail"]["waited"] == 1
    k.tick()
    call(k, a, C.SYS_END, 0)
    k.close()
    assert json.loads(path.read_text().splitlines()[-1])["kind"] in ("claim_state", "signal")
