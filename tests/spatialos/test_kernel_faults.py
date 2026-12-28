"""Kernel-level M4 behaviour with scripted reports and detections, no world (spec section 12, M4)."""
from dataclasses import replace

import numpy as np
import pytest

from spatialos.config import grid_of, kernel_params, load_config
from spatialos.kernel import calls as C
from spatialos.kernel.calls import ActorState, ClaimState
from spatialos.kernel.errno import EBADF, EBUSY, EINVAL
from spatialos.kernel.kernel import Kernel
from spatialos.kernel.limits import INIT
from spatialos.kernel.signals import (ALL_SIGNALS, SIG_ALARM, SIG_CHILD, SIG_CONFORM, SIG_END, SIG_HOLD, SIG_LAND,
                                      SIG_RESUME, SIG_REVOKE, signals_in)
from spatialos.modules.predict_cv import PredictCV

CFG = load_config()
GRID, PARAMS = grid_of(CFG), kernel_params(CFG)
Z4, Z5 = GRID.layer_center_z(4), GRID.layer_center_z(5)


class Rig:
    """A kernel with radar everywhere and actors that report a scripted position every tick."""

    def __init__(self, params=PARAMS, sensors=True, predict=True):
        self.k = k = Kernel(GRID, None, params, keep_events=True)
        if sensors:
            k.add_sensor(1, (500, 500, 30), 2000)
        if predict:
            k.register_module(PredictCV(k, CFG.modules.predict_cv.radius_m, CFG.modules.predict_cv.horizon))
        self.pos = {}                         # actor -> (x, y, z), reported every tick while present
        self.quiet = set()                    # calls time() but does not report
        self.objects = []                     # extra radar detections every tick
        self.got = {}                         # actor -> signals received, in order

    def connect(self, pos=None, parent=0, handlers=ALL_SIGNALS):
        a = self.k.syscall(parent, C.SYS_CONNECT, self.k.init_credentials)[0]
        for s in handlers:
            self.k.syscall(a, C.SYS_ON_SIGNAL, s, True)
        self.got[a] = []
        if pos is not None:
            self.pos[a] = pos
        return a

    def call(self, a, nr, *args):
        res, sig = self.k.syscall(a, nr, *args)
        self.got.setdefault(a, []).extend(signals_in(sig))
        return res

    def claim(self, a, vols, flags=0):
        """Claims (what is left of the volumes from now on) and ticks; returns (descriptor, claim id)."""
        vols = [(*v[:3], max(v[3], self.k.now), v[4]) for v in vols if v[4] > self.k.now]
        cd = self.call(a, C.SYS_CLAIM, vols, flags)
        cid = self.k.claim_id_of(a, cd)
        self.tick()
        assert self.k.claim_state(cid) in (ClaimState.ACCEPTED, ClaimState.ACTIVATED)
        return cd, cid

    def tick(self, n=1):
        for _ in range(n):
            for a, p in self.pos.items():
                if self.k.actor_state(a) in (ActorState.DOWN, ActorState.FREE):
                    continue
                self.call(a, C.SYS_TIME)
                if a not in self.quiet:
                    v = p[3:] if len(p) == 6 else (0.0, 0.0, 0.0)
                    self.call(a, C.SYS_REPORT, C.REPORT_SELF, (*p[:3], *v, self.k.now))
            if self.objects:
                self.k.push_detections(np.array(self.objects))
            out = self.k.tick()
        return out

    def events(self, kind, **match):
        return [e for e in self.k.events.records if e["kind"] == kind
                and all(e.get(x, e["detail"].get(x)) == v for x, v in match.items())]


def at(ix, iy, z=Z4):
    return (ix * 20.0 + 10, iy * 20.0 + 10, z)


def lane(iy, t0, t1, ixs=range(50), iz=4):
    return [(ix, iy, iz, t0, t1) for ix in ixs]


# ---- lost link ------------------------------------------------------------------------------------------
def test_lost_link_freezes_the_claim_until_radar_shows_it_empty():
    r = Rig(predict=False)
    k = r.k
    a = r.connect(at(10, 10), handlers=())
    near = r.connect(at(13, 14))              # its future claim is within 20 m .. 120 m of the lost drone
    far = r.connect(at(45, 45))
    cd, cid = r.claim(a, lane(10, 0, 35, range(8, 14)))
    _, near_cid = r.claim(near, lane(14, 0, 200, range(10, 16)))
    _, far_cid = r.claim(far, lane(45, 0, 200, range(40, 48)))
    r.tick()
    assert k.claim_state(cid) is ClaimState.ACTIVATED
    held = k.space.volumes_of(cid)

    def still_held():
        v = k.space.volumes_of(cid)
        return np.array_equal(v[:, :4], held[:, :4]) and (v[:, 4] > max(k.now, 34)).all()

    here = r.pos.pop(a)                       # link lost: no call from now on
    lost_at = k.now
    r.objects = [here]                        # the drone hovers where it was; radar sees it
    while k.claim_state(cid) is not ClaimState.CONTINGENT:
        r.tick()
        assert k.now - lost_at <= PARAMS.link_timeout + PARAMS.conform_grace + 1
    assert k.actor_state(a) is ActorState.LOST
    # associated with the lost actor: seen, so the radius stays R0 and nobody else is disturbed
    r.tick(PARAMS.clear_ticks * 3)
    assert k.now > 35                         # the volumes are past their end, and still held
    assert k.claim_state(cid) is ClaimState.CONTINGENT
    assert still_held()
    assert not r.events(C.EV_SIGNAL, sig=SIG_HOLD)
    # the drone disappears from radar: the radius grows, overlapping owners are told in the tick it happens
    r.objects = []
    gone_at = k.now
    told = None
    while k.claim_state(cid) is ClaimState.CONTINGENT:
        r.tick()
        assert still_held() or k.claim_state(cid) is not ClaimState.CONTINGENT
        if k.claim_state(cid) is not ClaimState.CONTINGENT:
            break
        dist = 3 * 20.0                       # lane 14 begins 3 whole voxels north of the row of the drone
        reach = PARAMS.contingency_r0_m + PARAMS.v_max * (k.now - gone_at)
        hold = r.events(C.EV_SIGNAL, sig=SIG_HOLD, actor=near)
        if told is None and hold:
            told = k.now
            assert reach - PARAMS.v_max < dist + 10 <= reach
            assert hold[0]["t"] == k.now and hold[0]["detail"]["cause"] == "contingency"
            assert r.events(C.EV_SIGNAL, sig=SIG_REVOKE, actor=near)[0]["t"] == k.now
        assert (told is not None) == (dist + 10 <= reach)
    assert k.now - gone_at == PARAMS.clear_ticks and told is not None
    assert k.claim_state(cid) is ClaimState.CLEARED
    assert k.actor_state(a) in (ActorState.DOWN, ActorState.FREE)      # last claim cleared: ended by the kernel
    assert r.events(C.EV_ACTOR_END, actor=a)[0]["detail"]["code"] == -1
    assert r.events(C.EV_SIGNAL, sig=SIG_RESUME, actor=near)[0]["t"] == k.now
    assert not r.events(C.EV_SIGNAL, actor=far) and k.space.count_of(far_cid) == 8
    cut = [v for v in k.space.volumes_of(near_cid).tolist() if v[3] > gone_at]       # what lies after the volume
    assert cut and all(v[4] == 200 for v in cut)
    assert k.actors.get(a) is None or k.actors.get(a).uid not in k.contingencies
    assert r.events(C.EV_CLAIM_STATE, actor=INIT, to="CLEARED")[0]["t"] == k.now       # the contingency volume


def test_overlap_at_the_moment_of_loss_is_signalled_in_the_same_tick():
    r = Rig(predict=False)
    a, b, holder = r.connect(at(10, 10)), r.connect(at(12, 11)), r.connect(at(9, 9))
    r.claim(a, lane(10, 0, 100, range(8, 14)))
    r.claim(b, lane(11, 0, 100, range(8, 14)))
    r.call(holder, C.SYS_REPORT, C.REPORT_SELF, (*at(9, 9), 0.0, 0.0, 0.0, r.k.now))
    hcd = r.call(holder, C.SYS_HOLD)
    hold = r.k.claim_id_of(holder, hcd)
    r.objects = [r.pos.pop(a)]
    r.tick(PARAMS.link_timeout)
    t = r.events(C.EV_CLAIM_STATE, to="CONTINGENT")[0]["t"]
    assert t == r.k.now
    for other in (b, holder):                 # cut, and protected: both overlap, both are told
        assert [e["t"] for e in r.events(C.EV_SIGNAL, sig=SIG_HOLD, actor=other)] == [t]
    assert not r.events(C.EV_SIGNAL, sig=SIG_REVOKE, actor=holder)
    assert r.k.space.count_of(hold) == 2      # a hold is never cut
    r.tick(5)
    assert len(r.events(C.EV_SIGNAL, sig=SIG_HOLD)) == 2                # told once, not every tick
    assert r.call(b, C.SYS_CHECK, [(10, 11, 6, r.k.now, r.k.now + 5)])[0] == -EBUSY


def test_an_unassociated_object_restarts_the_clear_count():
    r = Rig(predict=False)
    a = r.connect(at(10, 10))
    _, cid = r.claim(a, lane(10, 0, 100, range(8, 14)))
    r.pos.pop(a)
    r.tick(PARAMS.link_timeout + 1)
    assert r.k.claim_state(cid) is ClaimState.CONTINGENT
    r.tick(PARAMS.clear_ticks - 2)
    r.objects = [(10 * 20.0 + 10, 12 * 20.0, 95.0)]       # some other object inside the contingency volume
    r.tick()
    r.objects = []
    r.tick(PARAMS.clear_ticks - 1)
    assert r.k.claim_state(cid) is ClaimState.CONTINGENT
    r.tick()
    assert r.k.claim_state(cid) is ClaimState.CLEARED


@pytest.mark.parametrize("z", [-3.0, 131.0])
def test_a_lost_drone_above_the_world_or_measured_below_the_ground_is_still_there(z):
    r = Rig(predict=False)
    a = r.connect(at(10, 10))
    _, cid = r.claim(a, lane(10, 0, 100, range(8, 14)))
    r.pos.pop(a)
    r.objects = [at(10, 10, z)]
    r.tick(PARAMS.link_timeout + 5 * PARAMS.clear_ticks)
    assert r.k.claim_state(cid) is ClaimState.CONTINGENT
    r.objects = []
    r.tick(PARAMS.clear_ticks)
    assert r.k.claim_state(cid) is ClaimState.CLEARED


def test_a_lost_actor_without_claims_gives_its_slot_back():
    """Conditions A to C: at once when its drone is gone from radar, else after UNCOVERED_TIMEOUT."""
    r = Rig(predict=False)
    gone, there = r.connect(at(10, 10)), r.connect(at(30, 30))
    r.tick()
    last_seen = r.k.now
    r.pos.clear()
    r.objects = [at(30, 30)]
    r.tick(PARAMS.clear_ticks - 1)
    assert [r.k.actor_state(a) for a in (gone, there)] == [ActorState.LOST] * 2
    r.tick()
    assert r.k.now - last_seen == PARAMS.clear_ticks
    assert r.k.actor_state(gone) is ActorState.DOWN and r.k.actor_state(there) is ActorState.LOST
    lost_at = r.events(C.EV_ACTOR_STATE, actor=there, to="LOST")[0]["t"]
    r.tick(lost_at + PARAMS.uncovered_timeout - r.k.now - 1)
    assert r.k.actor_state(there) is ActorState.LOST
    r.tick()
    assert r.k.actor_state(there) is ActorState.DOWN
    assert [e["detail"]["code"] for e in r.events(C.EV_ACTOR_END)] == [-1, -1]
    r.tick(PARAMS.reap_ttl + 2)
    assert r.k.actors.get(gone) is None and r.k.actors.get(there) is None


def test_a_hold_keeps_the_voxel_its_drone_is_in_against_a_committed_drone():
    """Traffic with a claim on that voxel for later may be COMMITTED in the column below when the hold gets there."""
    r = Rig()
    r.k.add_pad(1, at(10, 10, 0.0))
    climber, holder = r.connect(at(10, 10, 25.0)), r.connect(at(10, 10))
    _, mine = r.claim(holder, [(10, 10, 4, 0, 12)])
    later = r.k.now + PARAMS.hold_ttl + 5
    _, column = r.claim(climber, [(10, 10, 2, 0, 100), (10, 10, 4, later, later + 20), (10, 10, 5, later, later + 20)])
    r.tick()
    assert r.k.actor_state(climber) is ActorState.COMMITTED
    hold = r.k.claim_id_of(holder, r.call(holder, C.SYS_HOLD))
    while r.k.now < later + 10:
        r.tick()
        assert r.k.space.occupied_at(GRID.vid(10, 10, 4), r.k.now) == hold
        assert r.k.claim_state(hold) is ClaimState.ACTIVATED
    assert [e["detail"]["by"] for e in r.events(C.EV_SIGNAL, actor=climber, sig=SIG_REVOKE, cause="hold")] == [holder]
    assert SIG_REVOKE not in r.got[climber]               # still COMMITTED: it has to look for itself
    assert r.k.space.occupied_at(GRID.vid(10, 10, 5), later) == column      # only the voxel the holder is in


def test_overlapping_contingency_volumes_cover_their_union_every_tick():
    """Several lost drones at the radius cap, the seen one moving: every voxel of every volume is blocked from
    now to now + horizon, whichever of the volumes holds it."""
    r = Rig(predict=False)
    a, b, c = (r.connect(at(*p)) for p in ((20, 20), (26, 22), (23, 30)))
    for who, (ix, iy) in ((a, (20, 20)), (b, (26, 22)), (c, (23, 30))):
        r.claim(who, lane(iy, 0, 200, range(ix - 2, ix + 3)))
    lost = [r.pos.pop(x) for x in (a, b, c)]
    r.objects = [lost[0]]
    r.tick(PARAMS.link_timeout)
    for i in range(30):
        r.objects = [(lost[0][0] + 6.0 * min(i, 10), *lost[0][1:]), at(23, 24)]    # keeps the other volumes alive
        r.tick()
        rows = [g.rows for g in r.k.contingencies.values()]
        assert len(rows) == 3
        for vid in np.unique(np.concatenate([GRID.vids(x) for x in rows])).tolist():
            held = [iv for iv in r.k.space._tab[vid] if iv[1] > r.k.now]
            assert held[0][0] <= r.k.now and held[-1][1] >= r.k.now + PARAMS.contingency_horizon
            assert all(p[1] == q[0] for p, q in zip(held, held[1:]))


def test_uncovered_voxels_are_released_after_the_timeout_and_logged():
    r = Rig(sensors=False, predict=False)
    a = r.connect(at(10, 10))
    _, cid = r.claim(a, lane(10, 0, 100, range(8, 14)))
    r.pos.pop(a)
    r.tick(PARAMS.link_timeout + 1)
    since = r.events(C.EV_CLAIM_STATE, to="CONTINGENT", claim=cid)[0]["t"]
    while r.k.claim_state(cid) is ClaimState.CONTINGENT:
        assert r.k.space.count_of(cid) == 6
        r.tick()
    assert r.k.now - since == PARAMS.uncovered_timeout
    ev = r.events(C.EV_UNCOVERED_RELEASE)
    assert [e["detail"]["n"] for e in ev if e["claim"] == cid] == [6]
    assert r.k.space.size() == 0


def test_partly_covered_claim_is_released_in_two_parts():
    r = Rig(sensors=False, predict=False, params=replace(PARAMS, uncovered_timeout=40))
    r.k.add_sensor(1, (0, 210, 45), 200)                  # covers x < 200 m only
    a = r.connect(at(10, 10))
    _, cid = r.claim(a, lane(10, 0, 100, range(5, 16)))
    r.pos.pop(a)
    r.tick(PARAMS.link_timeout)
    since = r.k.now
    r.tick(PARAMS.clear_ticks)
    left = r.k.space.volumes_of(cid)
    assert 0 < len(left) < 11 and left[:, 0].min() >= 9 and not r.k.coverage[GRID.vids(left)].any()
    r.tick(40 - PARAMS.clear_ticks - 1)
    assert r.k.claim_state(cid) is ClaimState.CONTINGENT
    r.tick()
    assert r.k.now - since == 40 and r.k.claim_state(cid) is ClaimState.CLEARED and r.k.space.size() == 0


def test_contingency_radius_is_capped_and_the_stored_volume_follows_now():
    r = Rig(sensors=False, predict=False)
    a = r.connect(at(25, 25))
    r.claim(a, lane(25, 0, 100, range(22, 28)))
    r.pos.pop(a)
    r.tick(30)
    vol = next(c for c in r.k.claims_of(INIT))
    v = r.k.space.volumes_of(vol)
    assert set(v[:, 4].tolist()) == {r.k.now + PARAMS.contingency_horizon} and v[:, 3].max() <= r.k.now
    c = (np.unique(v[:, :2], axis=0) + 0.5) * 20 - (510, 510)
    gap = np.hypot(*np.maximum(np.abs(c) - 10, 0).T)
    assert gap.max() <= PARAMS.contingency_r_max_m < gap.max() + 20
    n = r.k.space.count_of(vol)
    r.tick(5)
    assert r.k.space.count_of(vol) == n and r.k.space.span_of(vol)[1] == r.k.now + PARAMS.contingency_horizon


def test_a_lost_actor_that_calls_again_flies_but_stays_contingent_until_it_holds():
    r = Rig(predict=False)
    a = r.connect(at(10, 10))
    _, cid = r.claim(a, lane(10, 0, 100, range(8, 14)))
    here = r.pos.pop(a)
    r.tick(PARAMS.link_timeout + 1)
    r.pos[a] = here
    r.tick(PARAMS.clear_ticks + 5)
    assert r.k.actor_state(a) is ActorState.FLYING and r.k.claim_state(cid) is ClaimState.CONTINGENT
    r.call(a, C.SYS_HOLD)
    assert r.k.claim_state(cid) is ClaimState.CLEARED and r.k.actor_state(a) is ActorState.HOLDING
    assert r.k.space.size() == 2              # only the hold volume is left
    r.tick()
    assert r.k.claim_state(r.k.claims_of(a)[0]) is ClaimState.ACTIVATED


# ---- drift ----------------------------------------------------------------------------------------------
def test_drift_and_recovery_within_grace():
    r = Rig()
    a = r.connect(at(10, 10))
    _, cid = r.claim(a, lane(10, 0, 100))
    r.tick()
    r.pos[a] = at(10, 11)
    r.tick()
    assert r.k.claim_state(cid) is ClaimState.NONCONFORMING
    r.tick(2)
    assert r.got[a].count(SIG_CONFORM) == 1
    r.pos[a] = at(11, 10)
    r.tick()
    assert r.k.claim_state(cid) is ClaimState.ACTIVATED
    r.tick(PARAMS.conform_grace * 2)
    assert r.k.claim_state(cid) is ClaimState.ACTIVATED and not r.k.contingencies


def test_drift_becomes_contingent_after_grace_and_the_volume_follows_the_drone():
    r = Rig()
    a = r.connect(at(10, 10))
    _, cid = r.claim(a, lane(10, 0, 100))
    r.tick()
    r.pos[a] = at(10, 11)
    r.tick(PARAMS.conform_grace)
    assert r.k.claim_state(cid) is ClaimState.NONCONFORMING
    r.tick()
    assert r.k.claim_state(cid) is ClaimState.CONTINGENT
    r.pos[a] = at(10, 20)
    r.tick(PARAMS.clear_ticks * 2)
    assert r.k.claim_state(cid) is ClaimState.CONTINGENT          # observed: only hold() or a pad resolves it
    assert r.k.claims.by_id[r.k.space.occupied_at(GRID.vid(10, 20, 7), r.k.now)].owner.id == INIT
    assert r.k.space.occupied_at(GRID.vid(10, 12, 7), r.k.now) == 0
    assert not r.events(C.EV_SIGNAL, sig=SIG_HOLD, actor=a)


def test_landing_on_a_pad_resolves_a_contingent_claim():
    r = Rig()
    r.k.add_pad(1, at(30, 30, 0.0))
    a = r.connect(at(10, 10))
    _, cid = r.claim(a, lane(10, 0, 100))
    r.pos[a] = at(10, 11)
    r.tick(PARAMS.conform_grace + 2)
    assert r.k.claim_state(cid) is ClaimState.CONTINGENT
    r.pos[a] = at(30, 30, 0.0)
    r.tick()
    assert r.k.claim_state(cid) is ClaimState.CLEARED and r.k.space.size() == 0


def test_running_out_of_volumes_in_the_air_is_nonconforming_but_not_on_a_pad():
    r = Rig()
    r.k.add_pad(1, at(20, 20, 0.0))
    air, ground, late = r.connect(at(10, 10)), r.connect(at(20, 20, 0.0)), r.connect(at(30, 30))
    _, c1 = r.claim(air, [(10, 10, 4, 0, 6)])
    _, c2 = r.claim(ground, [(20, 20, 0, 0, 6)])
    _, c3 = r.claim(late, [(30, 30, 4, 0, 8)])
    r.tick()
    r.quiet.add(late)                                     # keeps calling, but is not observed any more
    r.tick(3)
    assert r.k.now == 7
    assert r.k.claim_state(c1) is ClaimState.NONCONFORMING
    assert r.k.claim_state(c2) is ClaimState.CLEARED
    r.tick()
    assert r.k.claim_state(c3) is ClaimState.NONCONFORMING


def test_not_checked_before_the_claim_starts_nor_on_the_pad():
    r = Rig()
    r.k.add_pad(1, at(20, 20, 0.0))
    a = r.connect(at(20, 20, 0.0))
    _, cid = r.claim(a, lane(20, 10, 30, range(21, 30)) + [(20, 20, z, 12, 30) for z in range(5)])
    r.tick(10)
    assert r.k.now == 11 and r.k.claim_state(cid) is ClaimState.ACCEPTED
    r.tick()
    assert r.k.claim_state(cid) is ClaimState.ACTIVATED
    r.tick(25)                                            # never departed: ends by time
    assert r.k.claim_state(cid) is ClaimState.CLEARED and not r.events(C.EV_SIGNAL, actor=a)


# ---- frozen claims outlast their volumes ---------------------------------------------------------------
def refused(r, who, vols):
    """check() and claim() by another actor both say -EBUSY (the claim takes one tick)."""
    if r.call(who, C.SYS_CHECK, vols)[0] != -EBUSY:
        return False
    cd = r.call(who, C.SYS_CLAIM, vols)
    r.tick()
    return r.call(who, C.SYS_QUERY, cd) == -EBUSY


def test_a_late_drone_keeps_its_voxel_while_nonconforming_and_after():
    r = Rig()
    k = r.k
    a, b, follower = r.connect(at(10, 10)), r.connect(at(30, 30)), r.connect(at(31, 31))
    r.claim(a, [(10, 10, 4, 0, 6), (11, 10, 4, 4, 20), (12, 10, 4, 15, 30)])
    cid = k.claims_of(a)[0]
    vid = GRID.vid(10, 10, 4)
    r.quiet.add(follower)                                            # not observed: its own claim stays regular
    r.claim(follower, [(10, 10, 4, 6, 40)])                # right behind it
    r.tick(3)
    assert k.now == 5 and k.claim_state(cid) is ClaimState.ACTIVATED
    r.tick()                                                         # it does not move
    since = k.now
    while k.claim_state(cid) is ClaimState.NONCONFORMING:
        assert k.space.occupied_at(vid, k.now) == cid
        assert refused(r, b, [(10, 10, 4, k.now + 1, k.now + 3)])
    assert k.now - since == PARAMS.conform_grace and k.claim_state(cid) is ClaimState.CONTINGENT
    told = r.events(C.EV_SIGNAL, actor=follower, cause="contingency")
    assert [e["detail"]["sig"] for e in told[:2]] == [SIG_HOLD, SIG_REVOKE] and told[0]["t"] == since
    r.tick(200)
    for v in k.space.volumes_of(cid).tolist():                       # all three have started and are long past
        assert k.space.occupied_at(GRID.vid(*v[:3]), k.now) == cid
        assert refused(r, b, [(*v[:3], k.now + 1, k.now + 2)])
    r.call(a, C.SYS_HOLD)                                            # resolved
    r.pos.pop(a)
    r.call(a, C.SYS_RELEASE, 0)
    assert k.claim_state(cid) is ClaimState.CLEARED
    assert r.call(b, C.SYS_CHECK, [(11, 10, 4, k.now + 1, k.now + 90)]) == 0


def test_recovery_gives_back_the_time_a_frozen_claim_was_given():
    r = Rig()
    k = r.k
    a, b = r.connect(at(10, 10)), r.connect(at(30, 30))
    _, cid = r.claim(a, [(10, 10, 4, 0, 6), (11, 10, 4, 5, 15), (12, 10, 4, 20, 30)])
    r.tick(5)
    assert k.now == 6 and k.claim_state(cid) is ClaimState.NONCONFORMING
    r.tick()
    assert k.claim_state(cid) is ClaimState.NONCONFORMING           # reserved space is not a volume it is in on time
    late = [(10, 10, 4, k.now + 1, 40)]
    assert r.call(b, C.SYS_CHECK, late)[0] == -EBUSY
    r.pos[a] = at(11, 10)                                            # catches up
    r.tick()
    assert k.claim_state(cid) is ClaimState.ACTIVATED
    assert k.space.volumes_of(cid).tolist() == [[11, 10, 4, 5, 15], [12, 10, 4, 20, 30]]
    cd = r.call(b, C.SYS_CLAIM, [(10, 10, 4, k.now + 1, 40), (11, 10, 4, 15, 40)])
    r.tick()
    assert r.call(b, C.SYS_QUERY, cd)["state"] is ClaimState.ACCEPTED


def test_an_owner_cut_by_a_late_drone_is_told_when_it_recovers():
    r = Rig()
    a, b = r.connect(at(10, 10)), r.connect(at(30, 30))
    r.claim(a, [(10, 10, 4, 0, 6), (11, 10, 4, 5, 20)])
    r.claim(b, [(10, 10, 4, 6, 40)])
    r.tick(4)
    r.pos[a] = at(11, 10)
    r.tick(2)
    assert [e["detail"]["sig"] for e in r.events(C.EV_SIGNAL, actor=b) if e["detail"]["cause"] != "conform"] \
        == [SIG_HOLD, SIG_REVOKE, SIG_RESUME]


def test_a_frozen_claim_waits_for_a_protected_one_and_then_takes_its_voxel():
    r = Rig()
    k = r.k
    a, b, c = r.connect(at(10, 10)), r.connect(at(30, 30)), r.connect(at(31, 31))
    _, cid = r.claim(a, [(10, 10, 4, 0, 6)])
    _, eid = r.claim(b, [(10, 10, 4, 6, 15)], C.CLAIM_EMERGENCY)
    r.tick(5)
    vid = GRID.vid(10, 10, 4)
    while k.now < 14:
        assert k.space.occupied_at(vid, k.now) == (eid if k.now >= 6 else cid)
        r.tick()
    cd = r.call(c, C.SYS_CLAIM, [(10, 10, 4, 15, 20)])               # decided in the tick the other one ends
    r.tick()
    assert k.space.occupied_at(vid, k.now) == cid and r.call(c, C.SYS_QUERY, cd) == -EBUSY


def test_release_outside_the_claim_does_not_free_the_space():
    r = Rig()
    k = r.k
    a, b = r.connect(at(10, 10)), r.connect(at(20, 20))
    cd, cid = r.claim(a, lane(10, 0, 40, range(8, 14)))
    r.tick()
    r.call(a, C.SYS_REPORT, C.REPORT_SELF, (*at(10, 12), 0.0, 0.0, 0.0, k.now))
    assert r.call(a, C.SYS_RELEASE, cd) == 0                         # before the kernel's tick sees it
    r.pos[a] = at(10, 12)
    assert k.claim_state(cid) is ClaimState.CONTINGENT and r.call(a, C.SYS_QUERY, cd) == -EBADF
    assert refused(r, b, [(9, 10, 4, k.now + 1, k.now + 5)])
    assert k.claims.by_id[k.space.occupied_at(GRID.vid(10, 12, 7), k.now)].flags & C.CLAIM_CONTINGENCY
    r.call(a, C.SYS_HOLD)
    assert k.claim_state(cid) is ClaimState.CLEARED


def test_release_of_an_old_claim_from_inside_the_new_one_is_a_normal_end():
    r = Rig()
    a = r.connect(at(10, 10))
    old, cid = r.claim(a, lane(10, 0, 40, range(8, 14)))
    r.tick()
    r.claim(a, lane(12, r.k.now, 40, range(8, 14)))
    r.pos[a] = at(10, 12)
    r.tick()
    r.call(a, C.SYS_RELEASE, old)
    assert r.k.claim_state(cid) is ClaimState.CLEARED and not r.k.contingencies


# ---- rogue ----------------------------------------------------------------------------------------------
def test_rogue_track_keepout_and_resume():
    r = Rig()
    k = r.k
    a, b = r.connect(at(20, 25)), r.connect(at(45, 45))
    _, ca = r.claim(a, lane(25, 0, 200))
    _, cb = r.claim(b, lane(45, 0, 200))
    r.tick()
    first = k.now + 1
    for i in range(8):                                    # flies north at 15 m/s toward lane 25
        p = (510.0, 330.0 + 15 * i, Z4)
        r.objects = [p, (p[0] + 1, p[1] - 1, p[2] + 1)]   # seen by two towers: one track
        s = r.tick()
        assert s["unknown_tracks"] == 1
        if k.now - first == 1:                            # within 2 ticks of the first detection
            assert k.keepouts and k.space.count_of(next(iter(k.keepouts.values())).id) > 0
    tr = [t for t in r.call(b, C.SYS_READ, C.NAME_TRACKS, (400, 300, 0, 600, 500, 120)) if t[C.TRK_ACTOR] == 0]
    assert len(tr) == 1
    assert tr[0][C.TRK_VY] == pytest.approx(15, abs=0.5) and tr[0][C.TRK_VX] == pytest.approx(0, abs=0.5)
    assert tr[0][C.TRK_TICK] == k.now - 1                 # measured between the last two ticks
    assert SIG_HOLD in r.got[a] or r.events(C.EV_SIGNAL, actor=a, sig=SIG_HOLD, cause="keepout")
    assert r.events(C.EV_SIGNAL, actor=a, sig=SIG_REVOKE, cause="keepout")
    assert not r.events(C.EV_SIGNAL, actor=b)
    kid = next(iter(k.keepouts.values())).id
    assert k.claims.by_id[kid].flags == C.CLAIM_EMERGENCY | C.CLAIM_KEEPOUT
    assert r.call(b, C.SYS_CHECK, [(25, 24, 4, k.now, k.now + 3)])[0] == -EBUSY
    last = k.now
    r.objects = []
    r.tick(PARAMS.track_ttl)
    assert k.claim_state(kid) is not ClaimState.CLEARED
    r.tick()
    assert k.now - last == PARAMS.track_ttl + 1
    assert k.claim_state(kid) is ClaimState.CLEARED and not k.tracks.unknown
    assert r.events(C.EV_SIGNAL, actor=a, sig=SIG_RESUME)[0]["t"] == k.now
    assert len(r.events(C.EV_TRACK_NEW)) == len(r.events(C.EV_TRACK_DROP)) == len(r.events(C.EV_KEEPOUT)) == 1
    assert k.space.size() == k.space.count_of(ca) + k.space.count_of(cb)


def test_resume_when_the_keepout_leaves_the_lane_though_the_rogue_flies_on():
    r = Rig()
    k = r.k
    a = r.connect(at(2, 25))
    _, cid = r.claim(a, lane(25, 0, 300))
    lane_vids = set(GRID.vids(k.space.volumes_of(cid)).tolist())
    overlaps = []
    for i in range(40):                                   # north at 15 m/s, across the lane and on
        r.objects = [(510.0, 330.0 + 15 * i, Z4)]
        r.tick()
        kc = next(iter(k.keepouts.values()))
        overlaps.append(not lane_vids.isdisjoint(GRID.vids(k.space.volumes_of(kc.id)).tolist()))
    first, last = overlaps.index(True), len(overlaps) - 1 - overlaps[::-1].index(True)
    assert 0 < first and last < len(overlaps) - 5 and all(overlaps[first:last + 1])
    t0 = k.now - len(overlaps) + 1                        # tick of overlaps[0]
    hold = r.events(C.EV_SIGNAL, sig=SIG_HOLD, actor=a)
    resume = r.events(C.EV_SIGNAL, sig=SIG_RESUME, actor=a)
    assert [e["t"] for e in hold] == [t0 + first]
    assert len(resume) == 1 and 1 <= resume[0]["t"] - (t0 + last) <= 2
    assert k.keepouts and k.tracks.unknown
    r.objects = []
    r.tick(PARAMS.track_ttl + 2)
    assert not k.keepouts and len(r.events(C.EV_SIGNAL, sig=SIG_RESUME, actor=a)) == 1        # not told twice


def test_predict_cv_covers_every_voxel_near_the_path():
    k = Kernel(GRID, None, PARAMS)
    k.now = 7
    m = PredictCV(k, 30.0, 10)
    rng = np.random.default_rng(3)
    centres = np.stack(np.meshgrid(*[np.arange(n) for n in GRID.shape], indexing="ij"), -1).reshape(-1, 3)
    lo = centres * np.array(GRID.voxel_size)
    for v in ((12.0, -7.0, 0.5), (0.0, 0.0, 0.0), (20.0, 0.0, 0.0)):
        p = np.array([300.0, 400.0, 55.0])
        got = m.on_unknown_track((9, 0, *p, *v, 6))
        assert set(got[:, 3]) == {7} and set(got[:, 4]) == {17}
        path = p + np.array(v) * rng.random((100, 1)) * 10
        near = np.abs(lo - p).max(axis=1) < 300
        d = np.full(len(lo), np.inf)
        gap = np.maximum(np.maximum(lo[near, None] - path, path - lo[near, None] - np.array(GRID.voxel_size)), 0)
        d[near] = np.sqrt((gap ** 2).sum(-1)).min(1)
        ids = set(GRID.vids(got).tolist())
        assert set(GRID.vids(centres[d <= 30.0]).tolist()) <= ids
        assert ids <= set(GRID.vids(centres[d <= 30.0 + 5.0]).tolist())


def test_detections_belong_to_the_nearest_actor_also_when_reports_stop():
    r = Rig()
    a = r.connect((100.0, 100.0, Z4, 15.0, 0.0, 0.0))
    b = r.connect((100.0, 112.0, Z4, 15.0, 0.0, 0.0))
    r.objects = [(101.0, 104.0, Z4), (101.0, 111.0, Z4)]
    assert r.tick()["unknown_tracks"] == 0
    assert len(r.k.tracks.detections_of(a)) == len(r.k.tracks.detections_of(b)) == 1
    r.pos.clear()
    for i in range(1, 5):                                 # dead reckoning at the reported velocity
        r.objects = [(100.0 + 15 * i, 100.0, Z4), (100.0 + 15 * i, 112.0, Z4), (100.0, 100.0, Z4)]
        s = r.tick()
        assert s["unknown_tracks"] == (i >= 2)            # after 30 m the third one is a different object
        assert r.k.actors.get(a).last_seen == r.k.now
    assert r.k.actors.get(a).pos[0] == pytest.approx(160.0)


def test_actor_detections_make_tracks_too():
    r = Rig()
    a = r.connect(at(10, 10))
    r.call(a, C.SYS_REPORT, C.REPORT_DETECTION, [at(30, 30)])
    assert r.tick()["unknown_tracks"] == 1


def test_tracks_region():
    r = Rig(predict=False)
    rng = np.random.default_rng(0)
    pts = {r.connect(p): p for p in [tuple(x) for x in (rng.random((60, 3)) * (1000, 1000, 120)).tolist()]}
    r.tick()
    a = next(iter(pts))
    for box in ((100, 200, 0, 500, 600, 120), (0, 0, 40, 390.5, 333, 80), (900, 900, 0, 1300, 1300, 120)):
        got = r.call(a, C.SYS_READ, C.NAME_TRACKS, box)
        want = {i for i, p in pts.items() if all(box[j] <= p[j] <= box[j + 3] for j in range(3))}
        assert {t[C.TRK_ACTOR] for t in got} == want and len(got) == len(want)
    for bad in (None, (0, 0, 0, 401, 10, 10), (5, 0, 0, 0, 10, 10), (0, 0), "x", (0, 0, 0, float("nan"), 1, 1)):
        assert r.call(a, C.SYS_READ, C.NAME_TRACKS, bad) == -EINVAL


# ---- hold -----------------------------------------------------------------------------------------------
def test_hold_replaces_the_claim_and_revokes_the_follower():
    r = Rig()
    k = r.k
    lead = r.connect(at(20, 10))
    follow = r.connect(at(14, 10))
    _, cl = r.claim(lead, [(ix, 10, 4, max(0, 2 * (ix - 20)), 2 * (ix - 20) + 12) for ix in range(20, 40)])
    _, cf = r.claim(follow, [(ix, 10, 4, max(0, 2 * (ix - 14) + 1), 2 * (ix - 14) + 12) for ix in range(14, 20)]
                    + [(ix, 10, 4, 2 * (ix - 14) + 12, 2 * (ix - 14) + 22) for ix in range(20, 40)])
    now = k.now
    cd = r.call(lead, C.SYS_HOLD)
    assert k.actor_state(lead) is ActorState.HOLDING
    state, vols = r.call(lead, C.SYS_READ, cd)
    assert sorted(vols.tolist()) == [[20, 10, 4, now, now + PARAMS.hold_ttl], [20, 10, 5, now, now + PARAMS.hold_ttl]]
    left = k.space.volumes_of(cl)
    assert len(left) and left[:, 3].max() < now + PARAMS.hold_release_after
    assert r.call(lead, C.SYS_HOLD) == cd                                  # again: the same descriptor
    ev = r.events(C.EV_SIGNAL, sig=SIG_REVOKE)
    assert [(e["actor"], e["detail"]["cause"], e["detail"]["by"]) for e in ev] == [(follow, "hold", lead)]
    assert r.events(C.EV_HOLD)[0]["detail"] == {"vid": GRID.vid(20, 10, 4), "n": 2, "cascades": 1}
    assert k.space.occupied_at(GRID.vid(20, 10, 4), 26) == k.claim_id_of(lead, cd)
    r.pos[lead] = at(20, 10, Z5)
    r.tick(PARAMS.hold_ttl * 2)
    assert r.got[follow].count(SIG_REVOKE) == 1
    assert k.space.span_of(k.claim_id_of(lead, cd))[1] == k.now + PARAMS.hold_ttl      # extended
    assert k.claim_state(cl) is ClaimState.CLEARED
    assert not r.events(C.EV_SIGNAL, actor=lead)                           # conforming all along
    # a new route from the hold, then release: flying, and only the route is left
    new, _ = r.claim(lead, lane(10, k.now, k.now + 40, [20], 5) + lane(10, k.now, k.now + 40, range(20, 25), 6))
    r.tick(2)
    assert r.call(lead, C.SYS_QUERY, new)["n_volumes"] == 6                # the extension left it alone
    assert r.call(lead, C.SYS_RELEASE, cd) == 0
    assert k.actor_state(lead) is ActorState.FLYING
    r.tick(3)
    assert k.actor_state(lead) is ActorState.FLYING and not r.events(C.EV_SIGNAL, actor=lead)


def test_hold_uses_the_report_of_this_tick_and_needs_an_observation():
    r = Rig()
    a = r.connect()
    assert r.call(a, C.SYS_HOLD) == -EINVAL
    r.call(a, C.SYS_REPORT, C.REPORT_SELF, (*at(3, 3), 0.0, 0.0, 0.0, 0))
    r.call(a, C.SYS_CLAIM, [(30, 30, 4, 5, 9)])
    cd = r.call(a, C.SYS_HOLD)
    assert r.call(a, C.SYS_READ, cd)[1][:, :3].tolist() == [[3, 3, 4], [3, 3, 5]]
    assert r.tick()["decided"] == 0                        # its queued request was cancelled


def test_hold_is_clipped_around_another_hold_and_takes_it_when_free():
    r = Rig()
    a, b = r.connect(at(5, 5)), r.connect(at(5, 5, Z5))
    r.tick()
    r.call(b, C.SYS_HOLD)
    cd = r.call(a, C.SYS_HOLD)
    assert r.call(a, C.SYS_READ, cd)[1][:, 2].tolist() == [4]
    r.call(b, C.SYS_RELEASE, 0)
    r.tick(PARAMS.hold_ttl - 1)
    assert r.call(a, C.SYS_READ, cd)[1][:, 2].tolist() == [4, 5]          # what b was in runs out; a is next
    r.tick()
    assert r.call(a, C.SYS_READ, cd)[1][:, 2].tolist() == [4, 5]


def test_release_in_the_air_keeps_what_the_drone_is_in_until_it_expires():
    r = Rig()
    a = r.connect(at(10, 10))
    cd, cid = r.claim(a, [(10, 10, 4, 0, 10), (11, 10, 4, 6, 15)])
    r.tick()
    assert r.call(a, C.SYS_RELEASE, cd) == 0
    assert r.k.space.volumes_of(cid).tolist() == [[10, 10, 4, 1, 10]]
    assert r.call(a, C.SYS_QUERY, cd) == -EBADF and r.k.claim_state(cid) is ClaimState.ENDED
    r.tick(9)
    assert r.k.claim_state(cid) is ClaimState.CLEARED


# ---- end ------------------------------------------------------------------------------------------------
def test_end_on_a_pad_clears_and_in_the_air_does_not():
    r = Rig(predict=False)
    r.k.add_pad(1, at(20, 20, 0.0))
    pad, air = r.connect(at(20, 20, Z4)), r.connect(at(10, 10))
    _, cp = r.claim(pad, [(20, 20, z, 0, 100) for z in range(5)])
    _, ca = r.claim(air, lane(10, 0, 100, range(8, 14)))
    r.tick()
    r.call(pad, C.SYS_REPORT, C.REPORT_SELF, (*at(20, 20, 0.0), 0.0, 0.0, 0.0, r.k.now))   # lands, ends at once
    r.call(pad, C.SYS_END, 0)
    r.call(air, C.SYS_END, 3)
    assert r.k.claim_state(cp) is ClaimState.CLEARED and r.k.claim_state(ca) is ClaimState.CONTINGENT
    assert [e["detail"]["airborne"] for e in r.events(C.EV_ACTOR_END)] == [False, True]
    r.tick(PARAMS.clear_ticks - 1)
    assert r.k.claim_state(ca) is ClaimState.CONTINGENT
    r.tick()
    assert r.k.claim_state(ca) is ClaimState.CLEARED and r.k.space.size() == 0


# ---- signals --------------------------------------------------------------------------------------------
def test_signals_arrive_with_the_next_call_once():
    r = Rig()
    a = r.connect()
    for s in (SIG_HOLD, SIG_LAND):
        r.k.syscall(INIT, C.SYS_SIGNAL, a, s)
    res, sig = r.k.syscall(a, C.SYS_MY_ID)
    assert (res, signals_in(sig)) == (a, [SIG_HOLD, SIG_LAND])
    assert r.k.syscall(a, C.SYS_TIME) == (0, 0)
    r.k.syscall(INIT, C.SYS_SIGNAL, a, SIG_LAND)
    assert signals_in(r.k.syscall(a, 999)[1]) == [SIG_LAND]                # also with a failed call
    assert r.k.syscall(a, C.SYS_USAGE)[0]["signals"] == 3


def test_committed_defers_everything_but_sig_end():
    r = Rig()
    r.k.add_pad(1, at(20, 20, 0.0))
    a = r.connect((*at(20, 20, 25.0), 0.0, 0.0, 3.0))
    r.claim(a, [(20, 20, z, 0, 100) for z in range(6)])
    assert r.k.actor_state(a) is ActorState.COMMITTED
    r.k.syscall(INIT, C.SYS_SIGNAL, a, SIG_HOLD)
    r.tick(3)
    assert r.got[a] == []
    b = r.connect()
    e = r.call(b, C.SYS_CLAIM, [(20, 20, 4, 10, 20)], C.CLAIM_EMERGENCY)   # its claim is protected
    r.tick()
    assert r.call(b, C.SYS_QUERY, e) == -EBUSY
    r.k.syscall(INIT, C.SYS_SIGNAL, a, SIG_END)
    r.tick()
    assert r.got[a] == [SIG_END] and r.k.actor_state(a) is ActorState.COMMITTED
    r.pos[a] = (*at(20, 20), 5.0, 0.0, 0.0)
    r.tick(2)
    assert r.k.actor_state(a) is ActorState.FLYING and r.got[a] == [SIG_END, SIG_HOLD]


def test_unhandled_sig_end_ends_the_actor():
    r = Rig()
    op = r.connect()
    a = r.connect(at(10, 10), parent=op, handlers=())
    _, cid = r.claim(a, lane(10, 0, 100))
    r.tick()
    assert r.call(op, C.SYS_SIGNAL, a, SIG_END) == 0
    assert r.k.actor_state(a) is ActorState.DOWN and r.k.claim_state(cid) is ClaimState.CONTINGENT
    assert r.call(op, C.SYS_COLLECT)[:2] == (a, -SIG_END)


def test_replaced_alarms_leave_nothing_behind():
    r = Rig()
    a, b = r.connect(), r.connect()
    r.call(b, C.SYS_ALARM, 7)
    for i in range(1000):
        r.call(a, C.SYS_ALARM, 5 + i)
    assert sum(len(x) for x in r.k._alarms.values()) == len(r.k._alarms) == 2
    r.call(a, C.SYS_ALARM, 7)
    r.call(b, C.SYS_ALARM, 0)
    assert list(r.k._alarms) == [7]
    r.call(a, C.SYS_END, 0)
    assert not r.k._alarms
    r.tick(8)
    assert not r.events(C.EV_SIGNAL, sig=SIG_ALARM)


def test_alarm():
    r = Rig()
    a = r.connect((*at(1, 1),))
    r.call(a, C.SYS_ALARM, 3)
    r.tick(3)
    assert r.got[a] == []
    r.tick()
    assert r.got[a] == [SIG_ALARM]
    r.call(a, C.SYS_ALARM, 2)
    r.call(a, C.SYS_ALARM, 5)                             # replaces the first
    r.tick(4)
    r.call(a, C.SYS_ALARM, 0)                             # cancels
    r.tick(5)
    assert r.got[a] == [SIG_ALARM] and r.call(a, C.SYS_ALARM, -1) == -EINVAL


def test_sig_child():
    r = Rig()
    op = r.connect()
    a = r.connect(parent=op)
    r.call(a, C.SYS_END, 7)
    assert r.call(op, C.SYS_COLLECT)[:2] == (a, 7)
    assert r.got[op] == [SIG_CHILD]


@pytest.mark.parametrize("sig", [SIG_HOLD, SIG_LAND, SIG_REVOKE])
def test_ignored_order_has_a_deadline(sig):
    r = Rig()
    r.k.add_pad(1, at(40, 40, 0.0))
    deaf, obedient, handler, parked = (r.connect(at(10, y), handlers=()) for y in (5, 15, 25, 35))
    r.k.syscall(handler, C.SYS_ON_SIGNAL, sig, True)
    r.pos[parked] = at(40, 40, 0.0)
    cids = [r.claim(a, lane(y, 0, 300))[1] for a, y in ((deaf, 5), (obedient, 15), (handler, 25))]
    pcid = r.claim(parked, [(40, 40, z, 0, 300) for z in range(5)])[1]
    r.tick()
    for a in (deaf, obedient, handler, parked):
        r.k.syscall(INIT, C.SYS_SIGNAL, a, sig)
    t = r.k.now
    r.tick(PARAMS.conform_grace - 1)
    r.call(obedient, C.SYS_HOLD)
    assert r.k.claim_state(cids[0]) is ClaimState.ACTIVATED
    r.tick()
    assert r.k.now - t == PARAMS.conform_grace
    assert r.k.claim_state(cids[0]) is ClaimState.NONCONFORMING
    r.tick(PARAMS.conform_grace - 1)                      # it is inside its claim: that does not help
    assert r.k.claim_state(cids[0]) is ClaimState.NONCONFORMING
    r.tick()
    assert r.k.claim_state(cids[0]) is ClaimState.CONTINGENT
    assert r.k.actor_state(obedient) is ActorState.HOLDING
    assert r.k.claim_state(cids[2]) is ClaimState.ACTIVATED and r.k.claim_state(pcid) is ClaimState.ACTIVATED
    assert [e["actor"] for e in r.events(C.EV_CLAIM_STATE, reason="signal_ignored")] == [deaf]


def test_authority_clear():
    r = Rig()
    a = r.connect(at(10, 10))
    _, cid = r.claim(a, lane(10, 0, 100))
    r.pos.pop(a)
    r.tick(PARAMS.link_timeout + 1)
    assert r.k.claim_state(cid) is ClaimState.CONTINGENT
    assert r.k.authority_clear(cid) == 0 and r.k.space.size() == 0
    assert r.k.actor_state(a) is ActorState.DOWN and r.k.authority_clear(cid) == -EBADF
    b = r.connect()
    cd = r.call(b, C.SYS_CLAIM, lane(10, 50, 90))
    assert r.k.authority_clear(r.k.claim_id_of(b, cd)) == 0
    assert r.tick()["decided"] == 0 and r.call(b, C.SYS_QUERY, cd) == -EBUSY


def test_same_input_gives_the_same_event_log():
    def run():
        r = Rig()
        rng = np.random.default_rng(4)
        ids = [r.connect(tuple(p)) for p in (rng.random((30, 3)) * (1000, 1000, 100)).tolist()]
        for i in range(30):
            for a in ids:
                if r.k.actor_state(a) in (ActorState.DOWN, ActorState.FREE):
                    continue
                u = rng.random()
                ix, iy, iz = GRID.voxel_of(*r.pos[a][:3]) if a in r.pos else (1, 1, 4)
                if u < 0.1:
                    r.call(a, C.SYS_CLAIM, lane(iy, r.k.now, r.k.now + 30, range(max(ix - 3, 0), min(ix + 4, 50)), iz))
                elif u < 0.12:
                    r.call(a, C.SYS_HOLD)
                elif u < 0.125:
                    r.pos.pop(a, None)
            r.objects = [(50.0 + 14 * i, 300.0, 45.0)] if i < 20 else []
            r.tick()
        return r.k.events.records

    one = run()
    assert one == run()
    assert {"hold", "keepout", "claim_decision", "signal", "track_drop"} <= {e["kind"] for e in one}


def test_contingency_clock_report_grows_from_the_last_report_although_radar_sees_the_drone():
    def cells(by_report):
        r = Rig(replace(PARAMS, contingency_by_report=by_report), predict=False)
        a = r.connect(at(25, 25))
        r.claim(a, lane(25, 0, 100, range(22, 28)))
        r.objects = [r.pos.pop(a)]
        r.tick(PARAMS.link_timeout + 4)
        return r.k.space.count_of(next(c for c in r.k.claims_of(INIT)))
    assert cells(True) > 10 * cells(False) > 0
