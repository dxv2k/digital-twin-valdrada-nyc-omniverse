"""The Spatial OS core: waiting reservations, policies, SDK, PoC actors on the OS."""
import json
import runpy
import threading
from http.client import HTTPConnection
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from spatialos.kernel.errno import EAGAIN, EBADF, EBUSY, EINVAL, ENOENT, ENOSYS, EPERM
from spatialos.lib.route import RoutePlanner
from sos import Query, Response, SpatialOS
from sos.queries import ECANCELED, EIO, ETIME
from sos.run import load_os_config, make_run
from sos.scheduler import make_policy
from sos.sdk import Client, Http, InProcess, serve
from sos.syscall import SysCall

# the PoC's exclusivity check: {(cell, step): claim id}, fails if a cell has two owners in one step
owned = runpy.run_path(str(Path(__file__).parents[2] / "tests/spatialos/test_m1_exclusivity.py"))["owned"]

CELL = (5, 5, 5)


def boot(*overrides, **kw):
    """Grants as far ahead as need be, unless a test says otherwise."""
    return SpatialOS(load_os_config("s_small", ["os.grant_ahead_steps=null", *overrides]), **kw)


def rows(t0, t1, cell=CELL):
    return [[*cell, t0, t1]]


def agents(os, n, vendors=None):
    out = [Client(InProcess(os), vendor=v) for v in vendors or [0] * n]
    for c in out:
        assert c.connect() > 0
    return out


def step(os, clients, n=1):
    """Every client calls in every step, or the OS would take it for lost."""
    for _ in range(n):
        for c in clients:
            c.query(0)
        os.step()


# ---- waiting instead of refusal
def test_a_conflicting_reservation_is_moved_behind_the_one_in_its_way():
    os = boot()
    a, b = agents(os, 2)
    first, second = a.reserve(rows(10, 20)), b.reserve(rows(15, 22))
    step(os, [a, b])
    assert a.poll(first).result["shift"] == 0
    r = b.poll(second)
    assert r.status == 0 and r.result["shift"] == 5 and r.result["start"] == 20 and r.result["end"] == 27
    assert os.kernel.space.volumes_of(r.result["rid"]).tolist() == rows(20, 27)
    with pytest.raises(KeyError):
        b.poll(second)


def test_without_wait_it_is_refused():
    os = boot()
    a, b = agents(os, 2)
    a.reserve(rows(10, 20))
    call = b.reserve(rows(15, 22), wait=False)
    step(os, [a, b])
    assert b.poll(call).status == -EBUSY


def test_a_gap_is_used_only_if_the_whole_route_fits():
    os = boot()
    a, b, c = agents(os, 3)
    a.reserve(rows(5, 10) + rows(14, 30))
    fits, late = b.reserve(rows(5, 8)), c.reserve(rows(5, 8, (7, 5, 5)) + rows(6, 9))
    step(os, [a, b, c])
    assert b.poll(fits).result["start"] == 10         # 10..14 is free
    assert c.poll(late).result["shift"] == 24         # one step is left there, it needs three


def test_it_waits_for_space_to_be_given_back_then_times_out():
    os = boot()
    a, b, c = agents(os, 3)
    first = a.reserve(rows(5, 100))
    step(os, [a, b, c])
    rid = a.poll(first).result["rid"]
    call, late = b.reserve(rows(5, 10), latest_start=20), c.reserve(rows(5, 10), latest_start=8)
    step(os, [a, b, c], 8)
    assert b.poll(call) is None and c.poll(late).status == -ETIME
    a.release(rid)
    step(os, [a, b, c])
    r = b.poll(call)
    assert r.status == 0 and r.result["start"] == os.now and r.waited_steps == 9


def test_granted_when_it_can_start():
    os = boot("os.grant_ahead_steps=0")
    a, b, c = agents(os, 3)
    a.reserve(rows(1, 20))
    late, soon = b.reserve(rows(2, 10)), c.reserve(rows(50, 60))
    step(os, [a, b, c])
    assert c.poll(soon).result["start"] == 50         # nothing in its way: granted as asked, ahead of time
    step(os, [a, b, c], 18)
    assert b.poll(late) is None
    step(os, [a, b, c])
    r = b.poll(late)
    assert os.now == 20 and r.result["start"] == 20 and r.waited_steps == 20


def test_time_limit_and_cancel():
    os = boot()
    a, b = agents(os, 2)
    a.reserve(rows(1, 100))
    limited, gone = b.reserve(rows(1, 5), latest_start=50, time_limit_steps=3), b.reserve(rows(1, 5), latest_start=50)
    step(os, [a, b], 2)
    assert b.cancel(gone).status == 0
    assert b.poll(gone).status == -ECANCELED
    step(os, [a, b], 3)
    assert b.poll(limited).status == -ETIME
    assert len(os.space) == 0


def test_static_cells_are_refused_at_once():
    cfg = load_os_config("s_small")
    static = np.zeros((50, 50, 12), dtype=bool)
    static[CELL] = True
    os = SpatialOS(cfg, static=static)
    a, = agents(os, 1)
    call = a.reserve(rows(5, 10))
    step(os, [a])
    assert a.poll(call).status == -EBUSY


def test_a_holding_agent_keeps_its_cell_until_it_starts():
    os = boot()
    a, b = agents(os, 2)
    here = (110.0, 110.0, 55.0)                       # in CELL
    nxt = (6, 5, 5)
    a.reserve(rows(1, 40, nxt))
    step(os, [a, b])
    b.report("self", [*here, 0.0, 0.0, 0.0, os.now])
    assert b.hold().status == 0
    call = b.reserve(rows(os.now + 1, os.now + 4) + rows(os.now + 3, os.now + 8, nxt))
    b.report("self", [*here, 0.0, 0.0, 0.0, os.now])
    step(os, [a, b])
    r = b.poll(call)
    assert r.result["shift"] == 36
    assert [*CELL, os.now, 41] in os.kernel.space.volumes_of(r.result["rid"]).tolist()


# ---- the earliest start against a step-by-step search; no cell is ever held twice
volume = st.tuples(st.integers(0, 2), st.integers(0, 1), st.integers(4, 5), st.integers(1, 12), st.integers(1, 6))
request = st.tuples(st.just("reserve"), st.integers(0, 3), st.lists(volume, min_size=1, max_size=5), st.booleans())
release = st.tuples(st.just("release"), st.integers(0, 3), st.integers(0, 9), st.none() | st.integers(0, 12))
steps = st.tuples(st.just("step"), st.integers(1, 4))


@settings(max_examples=200, deadline=None)
@given(st.lists(st.one_of(request, request, release, steps), max_size=40),
       st.sampled_from(["fifo", "counter", "rr"]), st.sampled_from([None, 0, 6]))
def test_earliest_start_is_exact_and_exclusive(ops, policy, ahead):
    os = boot(f"os.policy={policy}", f"os.grant_ahead_steps={'null' if ahead is None else ahead}")
    table, admit = os.space.table, os.space.admit

    def checked(w):
        """Every decision is compared with trying one step after the other."""
        now, own = os.now, w.claim.owner.claims
        first = max(0, now - w.t0)
        last = min(w.latest - w.start, first + (10 ** 6 if ahead is None else ahead))
        want = next((s for s in range(first, last + 1) if not table.conflicts(w.moved(s), own)), None)
        out = admit(w)
        if not w.wait:
            return out
        if first > w.latest - w.start:
            assert out[0] == -ETIME
        elif want is None:
            assert out is None
        else:
            assert out[0] == 0 and out[3] == want
        return out

    os.space.admit = checked
    cs, calls = agents(os, 4), []

    def forward(n):
        for _ in range(n):
            before = {key: os.kernel.claims.by_id[cid].owner.id for key, cid in owned(os.kernel).items()}
            step(os, cs)
            after = owned(os.kernel)
            for call in os.space.waiting():              # and nobody waits who could have been granted
                w = os.space.waiting_of(call)
                first = max(0, os.now - w.t0)
                last = min(w.latest - w.start, first + (10 ** 6 if ahead is None else ahead))
                own = w.claim.owner.claims
                assert all(table.conflicts(w.moved(s), own) for s in range(first, last + 1))
            for (vid, t), agent in before.items():       # nobody lost what he had
                if t >= os.now:
                    assert os.kernel.claims.by_id[after[vid, t]].owner.id == agent

    for o in ops:
        if o[0] == "reserve":
            _, i, vols, wait = o
            vols = [[x, y, z, os.now + t, os.now + t + d] for x, y, z, t, d in vols]
            calls.append((cs[i], cs[i].reserve(vols, wait=wait, latest_start=os.now + 40)))
        elif o[0] == "release":
            held = [c.id for c in os.kernel.claims.by_id.values() if c.owner.id == cs[o[1]].agent]
            if o[2] < len(held):
                cs[o[1]].release(held[o[2]], None if o[3] is None else os.now + o[3])
        else:
            forward(o[1])
    forward(60)
    assert len(os.space) == 0
    assert all(c.poll(i) is not None for c, i in calls)


# ---- policies
def queued(policy, *who, **kw):
    """Calls 1, 2, ... of these agents in a queue of that policy; vendor = agent % 10."""
    q = make_policy(policy, **kw)
    for i, a in enumerate(who, start=1):
        q.add(SysCall(i, Query("space", "reserve", agent=a, vendor=a % 10), "queued", 0, 0.0))
    return q


def served(q, limit=None):
    """One round in which every call (up to `limit`) is decided."""
    out = []
    for c in q.round():
        if len(out) == limit:
            break
        q.remove(c)
        q.decided(c)
        out.append(c.id)
    return out


def test_order_of_the_policies():
    who = (1, 1, 1, 2, 3, 2)
    assert served(queued("fifo", *who)) == [1, 2, 3, 4, 5, 6]
    assert served(queued("rr", *who)) == [1, 4, 5, 2, 6, 3]
    assert served(queued("counter", *who)) == [1, 4, 5, 2, 6, 3]     # equal counters: one each, then again
    assert served(queued("rr", 1, 11, 2, account="vendor")) == [1, 3, 2]


def test_urgent_calls_come_first():
    for policy in ("fifo", "counter", "rr"):
        q = queued(policy, 1, 2)
        call = SysCall(9, Query("space", "reserve", agent=1), "queued", 0, 0.0, urgent=True)
        q.add(call)
        assert served(q)[0] == 9


def test_round_robin_goes_on_where_the_step_ended():
    q = queued("rr", 1, 1, 2, 3)
    assert served(q, 2) == [1, 3]
    assert served(q) == [4, 2]


def test_counter_serves_by_priority_and_recharges():
    q = queued("counter", *[1] * 4, *[2] * 4, priority=1, counter=1)
    q.set_priority(2, 3)
    # one each; recharge: agent 1 has 1, agent 2 has 3
    assert served(q) == [1, 5, 6, 7, 2, 8, 3, 4]


def test_a_caller_that_waits_for_its_answer_is_not_lost():
    os = boot()
    a, b = agents(os, 2)
    first = a.reserve(rows(1, 30))
    step(os, [a])
    call = b.reserve(rows(2, 5), latest_start=20)
    for _ in range(12):
        os.step()
        a.query(0)
        assert b.poll(call) is None
    a.release(a.poll(first).result["rid"])
    os.step()
    assert b.poll(call).status == 0


def test_scheduler_decides_who_gets_contested_space():
    order = {}
    for policy in ("fifo", "rr"):
        os = boot(f"os.policy={policy}", "os.account=vendor")
        a, a2, b = agents(os, 3, [1, 1, 2])
        calls = [(c, c.reserve(rows(5, 10))) for c in (a, a2, b)]
        step(os, [a, a2, b])
        order[policy] = [c.poll(i).result["start"] for c, i in calls]
    assert order == {"fifo": [5, 10, 15], "rr": [5, 15, 10]}


# ---- modules
class Counter:
    """Answers `add` at once and `slow` in the second step it is asked in."""

    def __init__(self):
        self.asked = self.steps = 0

    def execute(self, query, now):
        if query.op == "add":
            return Response(0, query.args["a"] + query.args["b"])
        self.asked += 1
        return Response(0, now) if self.asked >= 2 else None

    def step(self, now):
        self.steps += 1

    def check(self, query, now):
        return -EINVAL if query.op == "forbidden" else 0


def test_mounted_modules():
    os = boot()
    c, = agents(os, 1)
    assert c.call(Query("device", "add", {"a": 1, "b": 2})).status == -ENOSYS
    m = Counter()
    os.mount("device", m)
    os.mount("access", m)
    assert c.call(Query("device", "add", {"a": 1, "b": 2})).result == 3
    assert c.call(Query("device", "forbidden")).status == -EINVAL
    assert c.call(Query("device", "slow")).status == -EAGAIN
    m.asked = 0
    call = c.submit(Query("device", "slow"))
    step(os, [c])
    assert c.poll(call) is None
    step(os, [c])
    r = c.poll(call)
    assert r.result == os.now and r.waited_steps == 2
    assert m.steps == 2                               # mounted twice, stepped once per step


# ---- SDK
def test_bad_arguments():
    os = boot()
    c, = agents(os, 1)
    for call in (c.reserve(), c.reserve(rows(5, 5)), c.reserve([[1, 2, 3]]), c.reserve(route={"points": []})):
        assert c.poll(call).status == -EINVAL
    assert c.release(77).status == -EBADF
    with pytest.raises(ValueError):
        c.call(Query("space", "reserve", {"volumes": rows(5, 10)}))


def test_http_round_trip(tmp_path):
    cfg = load_os_config("s_small")
    os = boot(log_path=tmp_path / "calls.jsonl")
    os.planner = RoutePlanner(os.kernel.grid, np.zeros(os.kernel.grid.shape, dtype=bool), cfg["lib"])
    server = serve(os)
    try:
        a, b = Client(Http(server.url), vendor=1), Client(Http(server.url), vendor=2)
        assert a.connect() > 0 and b.connect() > 0 and a.agent != b.agent
        route = {"points": [[110.0, 110.0, 0.0], [710.0, 510.0, 0.0]], "depart": 10}
        first = a.reserve(route=route)
        assert a.poll(first) is None
        got = []                                      # a blocking call from another thread
        t = threading.Thread(target=lambda: got.append(
            b.transport.wait(b.reserve(route=route, latest_start=300))))
        t.start()
        while len(os.space) < 2:
            pass
        server.step()
        t.join(10)
        ra, rb = a.poll(first), got[0]
        assert ra.status == 0 and ra.result["start"] == 10
        assert rb.status == 0 and rb.result["shift"] > 0
        assert a.report("self", [110.0, 110.0, 0.0, 0.0, 0.0, 0.0, 0]).status == 0
        assert a.check(np.array(rows(5, 9))).status == 0
        assert a.query(ra.result["rid"]).result["state"] == "ACCEPTED"
        assert a.now() == 1
        assert a.release(ra.result["rid"]).status == 0
        with pytest.raises(KeyError):
            a.poll(12345)
    finally:
        server.shutdown()
        server.server_close()
    os.close()
    lines = [json.loads(x) for x in (tmp_path / "calls.jsonl").read_text().splitlines()]
    calls = [x for x in lines if "id" in x]
    assert [(x["op"], x["vendor"], x["created_step"], x["end_step"], x["status"]) for x in calls] == \
        [("reserve", 1, 0, 1, 0), ("reserve", 2, 0, 1, 0)]
    assert all(x["created_wall"] <= x["start_wall"] <= x["end_wall"] for x in calls)


@pytest.fixture
def server():
    os = boot("os.storage.enabled=true")
    os.planner = RoutePlanner(os.kernel.grid, np.zeros(os.kernel.grid.shape, dtype=bool), os.cfg["lib"])
    s = serve(os)
    yield s
    s.shutdown()
    s.server_close()


def post(server, path, body):
    """Raw: what a client that is not ours may send. (HTTP status, answer)"""
    c = HTTPConnection(*server.server_address[:2], timeout=10)
    c.request("POST", path, body if isinstance(body, (str, bytes)) else json.dumps(body))
    r = c.getresponse()
    out = r.status, json.loads(r.read())
    c.close()
    return out


ROUTE = {"points": [[110.0, 110.0, 0.0], [710.0, 510.0, 0.0]], "depart": 10}
GOOD = {"volumes": rows(50, 60)}


@pytest.mark.parametrize("args, limit", [
    ({**GOOD, "latest_start": "soon"}, None), ({**GOOD, "latest_start": [1]}, None), (GOOD, "10"), (GOOD, -1),
    (GOOD, 1.5), ({**GOOD, "wait": "yes"}, None), ({**GOOD, "flags": "x"}, None), ({**GOOD, "flags": None}, None),
    ({"volumes": [[5, 5, 5, 50, 2 ** 32 + 60]]}, None), ({"volumes": [[5, 5, 5, 50, 10 ** 30]]}, None),
    ({"volumes": [[5, 5, 5, "50", 60]]}, None), ({"volumes": "abc"}, None), ({"volumes": {"a": 1}}, None),
    ({"volumes": []}, None), ({"route": 5}, None), ({"route": {**ROUTE, "depart": "10"}}, None),
    ({"route": {**ROUTE, "depart": 10 ** 12}}, None), ({"route": {**ROUTE, "speed": 1e-9}}, None),
    ({"route": {**ROUTE, "speed": "fast"}}, None), ({"route": {**ROUTE, "points": [[1, 2, 3]]}}, None),
    ({"route": {**ROUTE, "points": [[1, 2, 3], [1e9, 2, 3]]}}, None),
    ({"route": {**ROUTE, "points": [[float("nan"), 2, 3], [5, 2, 3]]}}, None), ({}, None), ("text", None)])
def test_a_malformed_reservation_is_refused_and_never_queued(server, args, limit):
    c = Client(Http(server.url))
    c.connect()
    r = c.poll(c.submit(Query("space", "reserve", args), limit))
    assert r.status == -EINVAL
    server.step()
    assert len(server.os.space) == 0 and not server.os.kernel.claims.by_id


def test_a_start_from_outside_is_not_listened_to(server):
    c = Client(Http(server.url))
    c.connect()
    call = c.submit(Query("space", "reserve", {**GOOD, "start": "x"}))
    server.step()
    assert c.poll(call).result["start"] == 50


def test_nothing_a_client_sends_stops_the_step(server):
    """Every op with odd values for its arguments, then a step, and somebody else is still served."""
    odd = [None, "x", -1, 2 ** 31, 10 ** 30, 1.5, [], {}, [[1]], True, "/city/tracks"]
    ops = {"space": ("release", "check", "hold", "query", "cancel"), "state": ("report", "read", "estimate"),
           "simulate": ("estimate", "run", "fork"), "device": ("call",), "access": ("end", "share"),
           "storage": ("mount", "write", "retrieve", "log", "record", "delete", "rollback", "nothing")}
    names = ("rid", "from_step", "volumes", "call", "kind", "payload", "name", "region", "t0", "data", "rows", "code",
             "place", "t", "quantity", "questions", "before", "version")
    os = server.os
    bad, good = Client(Http(server.url), vendor=1), Client(Http(server.url), vendor=2)
    good.connect()
    bad.connect()
    for kind, each in ops.items():
        for op in each:
            for v in odd:
                call = bad.reserve(rows(os.now + 5, os.now + 9))
                server.step()
                rid = bad.poll(call).result["rid"]
                for args in ({n: v for n in names}, {**{n: v for n in names}, "rid": rid},
                             {"kind": "self", "payload": [v] * 7}, {"kind": "self", "payload": [1e308] * 6 + [1]}):
                    assert bad.call(Query(kind, op, args)).status <= 0
                    if kind == "access":
                        bad.connect()
                server.step()
                good.query(0)                         # a sign of life
                if bad.release(rid).status:           # it may have been released, or its owner ended
                    bad.connect()
    call = good.reserve(rows(os.now + 5, os.now + 9))
    server.step()
    assert good.poll(call).status == 0


def test_malformed_requests_get_an_error(server):
    for body in ("{", "[]", "null", "5", b"\xff"):
        assert post(server, "/call", body)[0] == 400
    assert post(server, "/nowhere", {})[0] == 404
    assert post(server, "/poll", {"call": "x"})[0] == post(server, "/poll", {})[0] == 404
    assert post(server, "/call", {"kind": ["space"], "op": "check", "agent": 7})[1]["status"] == -EPERM
    assert post(server, "/now", {}) == (200, {"now": 0})


def test_over_http_a_call_in_the_name_of_an_agent_needs_its_token(server):
    a, thief = Client(Http(server.url), vendor=1), Client(Http(server.url), vendor=2)
    a.connect()
    thief.connect()
    call = a.reserve(rows(5, 20))
    server.step()
    stolen = {"kind": "space", "op": "release", "args": {"rid": 1}, "agent": a.agent}
    assert post(server, "/poll", {"call": call})[0] == 404
    rid = a.poll(call).result["rid"]
    thief.agent = a.agent
    assert thief.release(rid).status == -EPERM
    for token in ({}, {"token": None}, {"token": "0" * 32}, {"token": ["x"]}):
        assert post(server, "/call", {**stolen, **token})[1]["status"] == -EPERM
        assert post(server, "/submit", {**stolen, **token})[0] == 400
    assert a.query(rid).status == 0


def test_who_never_connected_or_has_ended_may_not_call():
    os = boot()
    a, = agents(os, 1)
    for agent in (1, 999, -3):                        # 1: the PoC kernel's own agent
        assert os.call(Query("space", "check", {"volumes": rows(5, 9)}, agent)).status == -EPERM
    assert a.end().status == 0
    assert a.check(rows(5, 9)).status == -EPERM


def test_an_agent_without_a_vendor_gets_one_that_nobody_can_name():
    os = boot()
    free, other = agents(os, 2)
    assert free.vendor != other.vendor and min(free.vendor, other.vendor) >= 2 ** 31
    for vendor in (free.vendor, -1, "2", 2.0, None):
        assert os.call(Query("access", "connect", {"vendor": vendor})).status == -EINVAL
    assert Client(InProcess(os), vendor=7).connect() > 0


class Broken:
    def execute(self, query, now):
        raise {"bug": RuntimeError, "value": ValueError}[query.op]("x")


@pytest.mark.parametrize("over_http", [False, True])
def test_calls_mean_the_same_in_both_transports(over_http):
    os = boot()
    os.mount("device", Counter())
    os.mount("storage", Broken())
    server = serve(os) if over_http else None
    try:
        a = Client(Http(server.url) if over_http else InProcess(os), vendor=3)
        assert a.connect() > 1 and a.vendor == 3
        with pytest.raises(ValueError):
            a.call(Query("space", "reserve", {"volumes": rows(5, 9)}))
        assert not os.kernel.claims.by_id
        assert a.call(Query("device", "slow")).status == -EAGAIN         # in use: nobody is kept waiting
        assert len(os.scheduler.queues["device"]) == 0
        assert a.call(Query("device", "add", {"a": 1, "b": 2})).result == 3
        os.module("device").asked = -5
        call = a.submit(Query("device", "slow"), time_limit_steps=2)
        for _ in range(3):
            assert a.poll(call) is None
            os.step()
        assert a.poll(call).status == -ETIME
        with pytest.raises(KeyError):
            a.poll(call)
        bug, value = a.submit(Query("storage", "bug")), a.submit(Query("storage", "value"))
        os.step()
        assert (a.poll(bug).status, a.poll(value).status) == (-EIO, -EINVAL)
        assert a.call(Query("nothing", "x")).status == -EINVAL
        assert a.call(Query("simulate", "estimate", {"place": [1, 2], "t": 5, "quantity": "q"})).status == -ENOSYS
    finally:
        if server:
            server.shutdown()
            server.server_close()


# ---- simulate
class OneLine:
    def estimate(self, place, t, quantity):
        if quantity != "people/h":
            raise KeyError(quantity)
        return t * 2, 0.5


def test_the_twin_answers_questions():
    os = boot()
    os.twin = OneLine()
    a, = agents(os, 1)
    q = {"place": "line:1", "t": 10, "quantity": "people/h"}
    assert a.estimate(**q).result == a.call(Query("simulate", "estimate", q)).result == (20, 0.5)
    r = a.call(Query("simulate", "run", {"questions": [q, {**q, "t": 30}]}))
    assert r.result == [(20, 0.5), (60, 0.5)]
    assert a.call(Query("simulate", "run", {"questions": [{**q, "quantity": "rain"}]})).status == -ENOENT
    assert a.call(Query("simulate", "run", {"questions": [{"place": 1}]})).status == -EINVAL
    assert a.call(Query("simulate", "fork", {})).status == -ENOSYS


# ---- PoC actors, unmodified
def test_delivery_actors_fly_the_start_they_were_granted(tmp_path):
    few = ["scenario.airborne_target=12", "scenario.warmup_s=0", "scenario.measure_s=900"]
    got = {}
    for policy, condition in (("fifo", None), ("none", "D")):
        run = make_run("s_small", policy, 1, condition, tmp_path / policy, few)
        m = run.run()["metrics"]
        assert m["intrusions"] == m["collisions"] == m["nonconformance_count"] == 0
        got[policy] = m
        if policy == "fifo":
            granted = [json.loads(x) for x in open(tmp_path / "fifo" / "syscalls.jsonl") if '"shift"' in x]
            assert any(e["shift"] for e in granted)


# ---- storage feed
def test_grants_releases_and_events_are_in_the_store():
    os = boot("os.storage.cells_per_box=1")
    a, b = agents(os, 2, [1, 2])
    op = Client(InProcess(os))                        # vendor 0: reads everything
    a.report("self", [110.0, 110.0, 55.0, 0.0, 0.0, 0.0, 0])
    first = a.reserve(rows(5, 20) + rows(8, 30, (7, 5, 5)))
    second = b.reserve(rows(10, 15))
    step(os, [a, b])
    rid = a.poll(first).result["rid"]
    b.poll(second)

    def reserved(client, region, t0, t1):
        r = client.call(Query("storage", "retrieve", {"region": region, "t0": t0, "t1": t1, "types": ["reservations"]}))
        return [(x["rid"], x["agent"], x["t0"], x["t1"]) for x in r.result["reservations"]]

    cell = [100, 100, 50, 120, 120, 60]
    assert reserved(op, cell, 0, 100) == [(rid, a.agent, 5, 20), (rid + 1, b.agent, 20, 25)]
    assert reserved(op, cell, 20, 21) == [(rid + 1, b.agent, 20, 25)]
    assert reserved(b, cell, 0, 100) == [(rid + 1, b.agent, 20, 25)]       # not the other vendor's
    step(os, [a, b], 3)
    a.release(rid, from_step=8)
    step(os, [a, b])
    assert reserved(op, [140, 100, 50, 160, 120, 60], 0, 100) == []
    assert reserved(op, cell, 0, 10) == [(rid, a.agent, 5, 20)]                # it had started: it runs out
    b.release(rid + 1)
    step(os, [a, b])
    assert reserved(op, cell, 0, 100) == [(rid, a.agent, 5, 20)]
    events = op.call(Query("storage", "retrieve", {"types": ["events"]})).result["events"]
    assert [e["actor"] for e in events if e["kind"] == "claim_decision"] == [a.agent, b.agent]
    here = op.call(Query("storage", "retrieve", {"region": cell, "types": ["events"]})).result["events"]
    assert here and {e["actor"] for e in here} == {a.agent}
