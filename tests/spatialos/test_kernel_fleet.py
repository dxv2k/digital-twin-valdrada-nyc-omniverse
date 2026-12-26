"""Calls 19 to 21, pads with a height, weather notices (DESIGN 10.3), with scripted actors and no world."""
from dataclasses import replace

import numpy as np
import pytest

from spatialos.config import grid_of, kernel_params, load_config
from spatialos.kernel import calls as C
from spatialos.kernel.calls import ActorState, ClaimState
from spatialos.kernel.errno import EACCES, EBADF, EBUSY, EEXIST, EINVAL, ENOENT, EPERM
from spatialos.kernel.kernel import Kernel
from spatialos.kernel.limits import INIT
from spatialos.kernel.params import DroneClass
from spatialos.kernel.signals import (ALL_SIGNALS, SIG_CONFORM, SIG_END, SIG_REVOKE, SIG_SLOT, SIG_WEATHER,
                                      signals_in)
from spatialos.lib.libspace import LibSpace
from spatialos.lib.transport import InProc

CFG = load_config()
GRID = grid_of(CFG)                                  # 50 x 50 x 12
CLASSES = {"small": DroneClass(65.0, 10.0, 1), "big": DroneClass(1000.0, 15.0, 30)}
PARAMS = replace(kernel_params(CFG), classes=CLASSES)
DEPOT, PAD = "/city/stations/7", (30.0, 30.0, 0.0)
BOX, T0, T1, WIND = (10, 0, 0, 20, 50, 12), 20, 40, 12.0      # between the limits of the two classes


class Rig:
    def __init__(self, static=None, bays=1):
        self.k = Kernel(GRID, static, PARAMS, keep_events=True)
        assert self.k.add_pad(101, PAD) == self.k.add_pad(102, (70.0, 30.0, 0.0)) == 0
        assert self.k.add_station(7, (30.0, 30.0, 0.0), bays, pads=(101, 102)) == 0
        self.libs, self.got, self.pos = [], {}, {}

    def connect(self, cls=None, parent=None):
        """An actor with a handler for every signal; `cls`: registered as that class."""
        if parent is None:
            lib = LibSpace(InProc(self.k))
            assert lib.connect(self.k.init_credentials) > 0
        else:
            lib = parent.spawn_child()
        self.libs.append(lib)
        got = self.got[lib.id] = []
        for s in ALL_SIGNALS:
            lib.on_signal(s, True, got.append)
        if cls is not None:
            assert isinstance(lib.register(rec(f"{cls}-{lib.id}", cls)), dict)
        return lib

    def dock(self, lib, at=PAD):
        lib.report(C.REPORT_SELF, (*at, 0.0, 0.0, 0.0, self.k.now))
        return lib.dock(DEPOT)

    def tick(self, n=1):
        """Every live actor calls, and reports its position if it has one."""
        for _ in range(n):
            for lib in self.libs:
                if self.k.actor_state(lib.id) in (ActorState.DOWN, ActorState.FREE):
                    continue
                lib.check_in()
                if lib.id in self.pos:
                    lib.report(C.REPORT_SELF, (*self.pos[lib.id], 0.0, 0.0, 0.0, self.k.now))
            self.k.tick()

    def until(self, now):
        self.tick(now - self.k.now)

    def claim(self, lib, vols, flags=0):
        cd = lib.claim(vols, flags)
        assert cd >= 0
        self.tick()
        return cd

    def events(self, kind):
        return [e for e in self.k.events.records if e["kind"] == kind]

    def phases(self):
        return [(e["t"], e["detail"]["phase"], e["detail"]["actors"]) for e in self.events(C.EV_WEATHER)]


def rec(serial="A-1", cls="small", home=DEPOT):
    return {"serial": serial, "class": cls, "home": home}


def lane(iy, t0, t1, ixs=range(8, 22), iz=4):
    return [(ix, iy, iz, t0, t1) for ix in ixs]


# ---- register
def test_config_gives_the_classes():
    got = kernel_params(CFG).classes["big"]
    want = CFG.fleet.classes.big
    assert (got.ceiling_m, got.max_wind_mps, got.payload) == (want.ceiling_m, want.max_wind_mps, want.payload)
    old = {k: v for k, v in CFG.items() if k != "fleet"}
    assert not kernel_params(old).classes


def test_register_gives_a_receipt_and_the_ceiling_of_the_class():
    r = Rig()
    a = r.connect()
    assert a.check([(1, 1, 11, 5, 9)]) == (0, [])
    assert a.register(rec()) == {"id": a.id, "serial": "A-1", "class": "small", "home": DEPOT, "ceiling_m": 65.0,
                                 "max_wind_mps": 10.0, "payload": 1}
    assert a.claim([(1, 1, 5, 5, 9)]) >= 0
    assert a.claim([(1, 1, 5, 5, 9), (1, 1, 6, 5, 9)]) == -EPERM       # 60..70 m is not below 65 m
    big = r.connect("big")
    assert big.check([(1, 1, 11, 5, 9)]) == (0, [])
    e, = [e for e in r.events(C.EV_REGISTER) if e["actor"] == a.id]
    assert e["detail"] == {"serial": "A-1", "class": "small", "home": DEPOT}


def test_register_cuts_the_geofence_the_actor_has():
    r = Rig()
    a = r.connect()
    a.geofence((10, 10, 2, 20, 20, 12))
    a.register(rec())
    assert a.check([(15, 15, 5, 5, 9)]) == (0, [])
    for out in ((15, 15, 6), (15, 15, 1), (20, 15, 5)):
        assert a.check([(*out, 5, 9)]) == (-EPERM, [])


@pytest.mark.parametrize("record,err", [
    (None, EINVAL), ({}, EINVAL), (rec(serial=7), EINVAL), (rec(serial=""), EINVAL), (rec(serial="x" * 65), EINVAL),
    (rec(cls="huge"), EINVAL),
    (rec(cls=[]), EINVAL), (rec(home=7), EINVAL), (rec(home="/city/stations/8"), ENOENT), (rec(home="7"), ENOENT)])
def test_register_refuses_a_bad_record_and_changes_nothing(record, err):
    r = Rig()
    a = r.connect()
    assert a.register(record) == -err
    assert a.check([(1, 1, 11, 5, 9)]) == (0, []) and r.dock(a) == -EPERM
    assert isinstance(a.register(rec()), dict)


def test_register_comes_before_the_first_claim():
    r = Rig()
    a = r.connect()
    cd = a.claim([(1, 1, 11, 5, 9)])
    assert a.register(rec()) == -EINVAL
    a.release(cd)
    assert isinstance(a.register(rec()), dict)


def test_only_plain_types_get_into_the_kernel():
    class Text(str):
        pass

    class Record(dict):
        def get(self, *_):
            raise RuntimeError

    r = Rig()
    a = r.connect()
    assert a.register(Record(rec())) == a.register(rec(Text("A-1"))) == a.register(rec(home=Text(DEPOT))) == -EINVAL
    a.register(rec())
    assert a.dock(Text(DEPOT)) == -EINVAL


def test_a_serial_belongs_to_one_live_actor():
    r = Rig()
    a, b = r.connect(), r.connect()
    a.register(rec())
    assert a.register(rec("A-2")) == -EEXIST
    assert b.register(rec()) == -EEXIST
    a.end()
    assert isinstance(b.register(rec()), dict)


# ---- docking
def test_dock_errors():
    r = Rig()
    stranger, a = r.connect(), r.connect("small")
    assert r.dock(stranger) == -EPERM
    assert a.dock("/city/stations/8") == -ENOENT and a.dock(3) == -EINVAL and a.undock() == -EBADF
    assert r.dock(a) == 0 and r.dock(a) == -EEXIST
    b = r.connect("small")
    assert r.dock(b) == 1 and r.dock(b) == -EEXIST
    assert r.k.add_station(7, (30.0, 30.0, 0.0), 1) == -EINVAL


def test_dock_only_from_a_pad_of_the_station():
    r = Rig()
    r.k.add_pad(1, (410.0, 410.0, 30.0))
    a = r.connect("small")
    assert a.dock(DEPOT) == -EPERM                            # never seen
    for elsewhere in ((30.0, 30.0, 45.0), (410.0, 410.0, 30.0), (50.0, 30.0, 0.0)):
        assert r.dock(a, elsewhere) == -EPERM                 # over the pad, on another's, beside it
    assert r.dock(a, (70.0, 30.0, 0.0)) == 0
    assert r.k.add_station(8, (30.0, 30.0, 0.0), 1, pads=(103,)) == -ENOENT


def test_bays_go_to_the_queue_in_order():
    r = Rig(bays=2)
    a, b, c, d, e = (r.connect("small") for _ in range(5))
    assert [r.dock(x) for x in (a, b, c, d, e)] == [0, 0, 1, 2, 3]
    q = a.query(DEPOT)
    assert q == {"kind": "station", "id": 7, "position": (30.0, 30.0, 0.0), "bays": 2, "pads": (101, 102),
                 "taken": 2, "queued": 3}
    assert d.undock() == 0                                    # gives up its place
    assert b.undock() == 0
    r.tick()
    assert r.got[c.id] == [SIG_SLOT] and r.got[e.id] == [] and r.got[d.id] == []
    assert (a.query(DEPOT)["taken"], a.query(DEPOT)["queued"]) == (2, 1)
    assert r.dock(b) == 2                                 # at the end again
    for x in (a, c, e, b):
        assert x.undock() == 0
    assert (a.query(DEPOT)["taken"], a.query(DEPOT)["queued"]) == (0, 0)
    assert [(x["actor"], x["detail"]["next"]) for x in r.events(C.EV_UNDOCK)] == [
        (d.id, 0), (b.id, c.id), (a.id, e.id), (c.id, b.id), (e.id, 0), (b.id, 0)]
    assert [x["detail"]["result"] for x in r.events(C.EV_DOCK)] == [0, 0, 1, 2, 3, 2]


@pytest.mark.parametrize("how", ["end", "sig_end", "lost"])
def test_a_bay_comes_back_when_its_actor_is_gone(how):
    r = Rig()
    a, gone, b = (r.connect("small") for _ in range(3))
    assert [r.dock(x) for x in (a, gone, b)] == [0, 1, 2]
    for x in (gone, a):                                       # the one in the queue first, then the one in the bay
        if how == "end":
            x.end()
        elif how == "sig_end":
            x.on_signal(SIG_END, False)
            r.k.syscall(INIT, C.SYS_SIGNAL, x.id, SIG_END)
        else:
            r.libs.remove(x)
    r.tick(PARAMS.link_timeout + 2)
    assert r.got[b.id] == [SIG_SLOT]
    assert (b.query(DEPOT)["taken"], b.query(DEPOT)["queued"]) == (1, 0)
    if how == "lost":                                         # back again: without the bay, still registered
        assert a.undock() == -EBADF and r.dock(a) == 1


# ---- pads with a height
def test_a_roof_pad_is_the_ground_at_its_own_layer():
    static = np.zeros(GRID.shape, dtype=bool)
    static[20, 20, :3] = True                                 # a building of 30 m with a pad on it
    r = Rig(static)
    assert r.k.add_pad(1, (410.0, 410.0, 30.0)) == 0
    a = r.connect()
    r.pos[a.id] = (410.0, 410.0, 45.0)
    r.claim(a, [(20, 20, z, 0, 6) for z in range(3, 6)])
    cid, = r.k.claims_of(a.id)
    assert r.k.actor_state(a.id) is ActorState.COMMITTED
    r.pos[a.id] = (410.0, 410.0, 30.0)
    r.tick()
    assert r.k.actor_state(a.id) is ActorState.FLYING
    r.tick(10)                                                # the claim is over, the drone is on its pad
    assert r.k.claim_state(cid) is ClaimState.CLEARED and r.got[a.id] == []
    cd = r.claim(a, "/city/pads/1")
    assert a.read(cd)[1][:, 2].tolist() == list(range(3, GRID.nz))
    cid, = r.k.claims_of(a.id)
    r.tick()
    assert r.k.claim_state(cid) is ClaimState.ACTIVATED
    a.end()
    assert r.k.claim_state(cid) is ClaimState.CLEARED and r.k.space.size() == 0


def test_passing_low_over_a_roof_pad_is_not_landing():
    r = Rig()
    assert r.k.add_pad(1, (410.0, 410.0, 30.0)) == 0
    assert r.k.add_pad(2, (415.0, 405.0, 0.0)) == -EINVAL     # one pad in a column
    a = r.connect()
    r.pos[a.id] = (390.0, 410.0, 35.0)
    cid = r.k.claim_id_of(a.id, r.claim(a, [(19, 20, 3, 0, 99)]))
    r.pos[a.id] = (410.0, 410.0, 38.5)                        # in the pad's voxel, outside its own claim
    r.tick()
    assert r.k.claim_state(cid) is ClaimState.NONCONFORMING
    r.tick(PARAMS.conform_grace)
    assert r.k.claim_state(cid) is ClaimState.CONTINGENT
    r.pos[a.id] = (410.0, 410.0, 31.0)
    r.tick()
    assert r.k.claim_state(cid) is ClaimState.CLEARED


def test_over_a_roof_pad_the_ending_drone_is_in_the_air():
    r = Rig()
    r.k.add_pad(1, (410.0, 410.0, 30.0))
    a = r.connect()
    r.pos[a.id] = (410.0, 410.0, 5.0)                         # in the column, under the pad: neither
    cd = r.claim(a, [(20, 20, z, 0, 99) for z in range(6)])
    assert r.k.actor_state(a.id) is ActorState.FLYING
    cid = r.k.claim_id_of(a.id, cd)
    r.pos[a.id] = (410.0, 410.0, 41.0)
    r.tick()
    a.end()
    assert r.k.claim_state(cid) is ClaimState.CONTINGENT


# ---- weather
def test_a_notice_closes_the_box_to_the_classes_below_the_wind():
    r = Rig()
    small, big, stranger = r.connect("small"), r.connect("big"), r.connect()
    r.tick()
    wid = r.k.add_weather(BOX, T0, T1, WIND)
    assert wid > 0
    assert small.query(f"/city/weather/{wid}") == {"kind": "weather", "id": wid, "box": BOX, "t0": T0, "t1": T1,
                                                   "wind": WIND}
    route = lane(5, 10, 30)
    for lib in (small, stranger):
        assert lib.check(route) == (-EACCES, [])
        cd = r.claim(lib, route)
        assert lib.query(cd) == -EACCES and lib.query(cd) == -EBADF
    assert [e["detail"]["result"] for e in r.events(C.EV_CLAIM_DECISION)] == [-EACCES] * 2
    assert big.check(route) == (0, [])
    assert big.query(r.claim(big, route))["n_volumes"] == len(route)
    free = [lane(6, 10, T0), lane(6, T1, T1 + 5), lane(6, 10, 30, range(0, 10)), lane(6, 10, 30, range(20, 25))]
    for vols in free:                                         # before, after, west and east of it
        assert small.check(vols) == (0, [])
        assert small.query(r.claim(small, vols))["state"] is ClaimState.ACCEPTED
    assert small.check([(19, 49, 0, T1 - 1, T1)]) == (-EACCES, [])     # the last corner and tick
    e = r.claim(small, lane(7, 10, 30), C.CLAIM_EMERGENCY)
    assert small.query(e)["state"] is ClaimState.ACCEPTED
    assert small.claim(f"/city/weather/{wid}") == -EINVAL
    assert small.check([(10, 5, 4, 10, 11)])[0] == -EBUSY     # not in its time: the usual answer


def test_sig_weather_once_then_the_cut_at_t0_then_open_again():
    r = Rig()
    small, other, big, outside, urgent = (r.connect(c) for c in ("small", "small", "big", "small", "small"))
    first = r.claim(small, [(x, 5, 4, 10, 30) for x in range(8, 12)])
    second = r.claim(small, [(12, 5, 4, 15, 50), (13, 5, 4, 45, 50)])
    third = r.claim(other, [(15, 8, 4, 25, 35)])
    kept = [(big, r.claim(big, lane(9, 10, 60))), (outside, r.claim(outside, lane(10, 10, T0))),
            (urgent, r.claim(urgent, lane(11, 10, 60), C.CLAIM_EMERGENCY))]
    was = [lib.read(cd)[1].tolist() for lib, cd in kept]
    r.k.add_weather(BOX, T0, T1, WIND)
    r.tick(3)
    assert r.got[small.id] == [SIG_WEATHER] and r.got[other.id] == [SIG_WEATHER]
    r.until(T0 - 1)
    assert small.query(first)["n_volumes"] == 4               # left alone until t0
    r.until(T0)
    assert small.read(first)[1].tolist() == [[8, 5, 4, 10, 30], [9, 5, 4, 10, 30]]
    assert small.read(second)[1].tolist() == [[12, 5, 4, T1, 50], [13, 5, 4, 45, 50]]
    assert other.query(third) == -EBADF                       # nothing of it was left
    assert r.k.space.occupied_at(GRID.vid(10, 5, 4), T0) == 0
    now_has = [lib.read(cd)[1].tolist() for lib, cd in (kept[0], kept[2])]
    assert now_has == [was[0], was[2]]
    r.tick(2)
    assert r.got[small.id] == r.got[other.id] == [SIG_WEATHER, SIG_REVOKE]
    assert r.got[big.id] == r.got[outside.id] == r.got[urgent.id] == []
    causes = {e["detail"]["cause"] for e in r.events(C.EV_SIGNAL) if e["detail"]["sig"] == SIG_REVOKE}
    assert causes == {"weather"}
    r.until(T1 - 2)
    assert small.check([(15, 8, 4, T1 - 1, 60)]) == (-EACCES, [])
    r.until(T1)
    assert small.query("/city/weather/1") == -ENOENT
    assert small.query(r.claim(small, [(15, 8, 4, T1 + 1, 60)]))["state"] is ClaimState.ACCEPTED
    assert r.phases() == [(6, "notice", [small.id, other.id]), (T0, "start", [small.id, other.id]), (T1, "end", [])]
    assert r.k.add_weather(BOX, T0, T1, WIND) == -EINVAL      # over already


def test_at_t0_committed_and_holding_drones_keep_their_space():
    r = Rig()
    r.k.add_pad(1, (310.0, 110.0, 0.0))
    landing, holding, flying = (r.connect("small") for _ in range(3))
    r.pos[landing.id] = (310.0, 110.0, 25.0)
    r.pos[holding.id] = (310.0, 210.0, 45.0)
    r.pos[flying.id] = (310.0, 310.0, 45.0)
    column = r.claim(landing, [(15, 5, z, 0, 60) for z in range(5)])
    r.claim(holding, [(15, 10, 4, r.k.now, 25)])
    hold = holding.hold()
    route = r.claim(flying, [(15, 15, 4, r.k.now, T1)])
    cid = r.k.claim_id_of(flying.id, route)
    assert r.k.actor_state(landing.id) is ActorState.COMMITTED
    r.k.add_weather(BOX, T0, T1, WIND)
    r.until(T0)
    assert landing.query(column)["n_volumes"] == 5
    assert holding.query(hold)["n_volumes"] == 2
    assert flying.read(route)[1].tolist() == [[15, 15, 4, r.k.now, T0 + PARAMS.conform_grace + 1]]
    r.tick()
    assert r.got[flying.id] == [SIG_WEATHER, SIG_REVOKE]
    r.tick(PARAMS.conform_grace)                              # it did not leave: the space is still not free
    assert r.k.claim_state(cid) is ClaimState.NONCONFORMING
    assert r.k.space.occupied_at(GRID.vid(15, 15, 4), r.k.now) == cid
    assert SIG_REVOKE not in r.got[holding.id] and r.got[landing.id] == []


def test_the_cut_leaves_the_voxel_a_drone_is_in_to_it():
    r = Rig()
    small, big = r.connect("small"), r.connect("big")
    r.pos[small.id] = (310.0, 110.0, 45.0)
    cd = r.claim(small, [(x, 5, 4, r.k.now, 60) for x in range(14, 22)])
    r.k.add_weather(BOX, T0, T1, WIND)
    r.until(T0 - 1)
    here, next_one = big.claim([(15, 5, 4, T0, 30)]), big.claim([(16, 5, 4, T0, 30)])
    r.tick()                                                  # the cut and the decisions are in the same tick
    assert big.query(here) == -EBUSY and big.query(next_one)["state"] is ClaimState.ACCEPTED
    until = T0 + PARAMS.conform_grace + 1
    inside = [v for v in small.read(cd)[1].tolist() if v[0] < 20 and v[3] < T1]
    assert [v[:3] + v[4:] for v in inside] == [[15, 5, 4, until]]

    outside = Rig()                                           # not in the box: nothing is added to its claim
    a = outside.connect("small")
    outside.pos[a.id] = (190.0, 110.0, 45.0)
    cd = outside.claim(a, [(9, 5, 4, 1, T0 + 2), (10, 5, 4, 1, T0 + 2)])
    outside.k.add_weather(BOX, T0, T1, WIND)
    outside.until(T0)
    assert a.read(cd)[1].tolist() == [[9, 5, 4, 1, T0 + 2]]


def test_a_claim_spared_at_t0_is_cut_when_nothing_protects_it_any_more():
    r = Rig()
    r.k.add_pad(1, (110.0, 110.0, 0.0))
    climbing, strayed = r.connect("small"), r.connect("small")
    r.pos[climbing.id] = (110.0, 110.0, 25.0)                 # both west of the box, with a way into it
    r.pos[strayed.id] = (110.0, 210.0, 45.0)
    up = climbing.claim([(5, 5, z, 1, 60) for z in range(5)] + [(x, 5, 4, 1, 60) for x in range(6, 15)])
    way = r.claim(strayed, [(x, 10, 4, 1, 60) for x in range(5, 15)])
    r.k.add_weather(BOX, T0, T1, WIND)
    r.until(T0 - 1)
    r.pos[strayed.id] = (110.0, 250.0, 45.0)
    r.tick(2)
    assert r.k.actor_state(climbing.id) is ActorState.COMMITTED
    assert r.k.claim_state(r.k.claim_id_of(strayed.id, way)) is ClaimState.NONCONFORMING
    r.pos[climbing.id], r.pos[strayed.id] = (130.0, 110.0, 45.0), (110.0, 210.0, 45.0)
    r.tick()
    for lib, cd in ((climbing, up), (strayed, way)):
        assert not [v for v in lib.read(cd)[1].tolist() if v[0] >= 10 and v[3] < T1]
        assert max(v[0] for v in lib.read(cd)[1].tolist() if v[3] >= T1) == 14
    r.tick(3)
    assert sorted(r.got[climbing.id]) == [SIG_REVOKE, SIG_WEATHER]      # both kept back while COMMITTED
    assert r.got[strayed.id] == [SIG_WEATHER, SIG_CONFORM, SIG_REVOKE]


def test_a_notice_that_is_already_in_force_cuts_at_the_next_tick():
    r = Rig()
    a = r.connect("small")
    cd = r.claim(a, [(9, 5, 4, 1, 50), (15, 5, 4, 1, 50)])
    r.k.add_weather(BOX, 0, 30, WIND)
    r.tick()
    assert a.read(cd)[1].tolist() == [[9, 5, 4, 1, 50], [15, 5, 4, 30, 50]]


@pytest.mark.parametrize("box,t0,t1,wind", [
    ((0, 0, 0, 51, 1, 1), 5, 9, 12.0), ("box", 5, 9, 12.0), (BOX, 9, 9, 12.0), (BOX, 5.0, 9, 12.0),
    (BOX, 5, 9, float("nan"))])
def test_a_malformed_notice_is_refused(box, t0, t1, wind):
    r = Rig()
    assert r.k.add_weather(box, t0, t1, wind) == -EINVAL and r.phases() == []
