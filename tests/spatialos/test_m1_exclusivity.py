"""M1: exclusivity property test and the space table's bookkeeping (spec 12, M1)."""
import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from spatialos.config import kernel_params, load_config
from spatialos.grid import Grid
from spatialos.kernel import calls as C
from spatialos.kernel.kernel import Kernel
from spatialos.kernel.limits import STATIC
from spatialos.kernel.signals import SIG_HOLD, SIG_REVOKE
from spatialos.kernel.space_table import DictSpaceTable

GRID = Grid(4, 3, 3, 20.0, 20.0, 10.0, ground_layer=0, column_layers=(), cruise_layers=(1,), free_layers=(2,))
PARAMS = kernel_params(load_config())
N_ACTORS = 4

volume = st.tuples(st.integers(0, 3), st.integers(0, 2), st.integers(0, 2), st.integers(0, 8), st.integers(1, 9))
actor = st.integers(0, N_ACTORS - 1)
op = st.one_of(
    st.tuples(st.just("claim"), actor, st.lists(volume, min_size=1, max_size=6), st.booleans()),
    st.tuples(st.just("release"), actor, st.integers(0, 5), st.none() | st.integers(0, 12)),
    st.tuples(st.just("hold"), actor, st.integers(0, 3), st.integers(0, 2)),
    st.tuples(st.just("move"), actor, st.integers(0, 3), st.integers(0, 2)),
    st.tuples(st.just("tick"), st.integers(1, 9)),
)


def owned(k):
    """{(vid, tick): claim id}, checking on the raw intervals that no voxel-tick has two owners."""
    out = {}
    n = 0
    for vid, lst in k.space._tab.items():
        assert lst, "an empty list is a leak"
        assert lst == sorted(lst)
        for t0, t1, cid in lst:
            assert t0 < t1
            n += 1
            for t in range(t0, t1):
                assert (vid, t) not in out, "two claims own one voxel at one tick"
                out[vid, t] = cid
    assert n == k.space.size() == sum(k.space.count_of(c) for c in k.claims.by_id)
    return out


def check_frozen_claims_keep_their_voxels(k):
    """Every started voxel of a NONCONFORMING or CONTINGENT claim is the claim's own, or in a claim it may not
    take from: another one of its actor, or a protected one. It is never free, nor in an ordinary claim."""
    for c in k.claims.by_id.values():
        if c.state in (C.ClaimState.NONCONFORMING, C.ClaimState.CONTINGENT):
            for ix, iy, iz, t0, _ in c.frozen.tolist():
                if t0 <= k.now:
                    x = k.claims.by_id[k.space.occupied_at(GRID.vid(ix, iy, iz), k.now)]
                    assert x is c or x.owner is c.owner or x.protected()


def may_have_lost(k, cid, owner, taker, flags, events):
    """Whether the kernel's rules let `owner` lose a voxel of claim `cid` before `taker` was served."""
    if flags & C.CLAIM_CONTINGENCY:                          # recomputed every tick
        return True
    for e in events:
        d = e["detail"]
        if e["kind"] == C.EV_CLAIM_STATE and e["claim"] == cid and \
                (d["to"] == "CLEARED" or (d["from"], d["to"]) == ("NONCONFORMING", "ACTIVATED")):
            return True                                      # it ended, or gave back what it held while frozen
        if e["kind"] == C.EV_SIGNAL and e["actor"] == owner and d["cause"] == "emergency":
            return True
    # An owner is told once per hold or contingency volume, which may go on taking as its end moves.
    return any(e["kind"] == C.EV_SIGNAL and e["actor"] == owner and e["detail"]["sig"] in (SIG_HOLD, SIG_REVOKE)
               and (e["detail"]["cause"] == "contingency"
                    or (e["detail"]["cause"] == "hold" and e["detail"]["by"] == taker))
               for e in k.events.records)


@settings(max_examples=250, deadline=None)
@given(st.lists(op, max_size=40))
def test_no_two_claims_ever_own_a_voxel_at_the_same_tick(ops):
    k = Kernel(GRID, None, PARAMS, keep_events=True)
    ids = [k.syscall(0, C.SYS_CONNECT, k.init_credentials)[0] for _ in range(N_ACTORS)]
    pos = {}

    def tick():
        for a in ids:                                        # nobody loses its link
            k.syscall(a, C.SYS_TIME)
            if a in pos:
                k.syscall(a, C.SYS_REPORT, C.REPORT_SELF, (*pos[a], 0.0, 0.0, 0.0, k.now))
        requests = {cid: (c.owner.id, c.flags, c.request.copy()) for cid, c in k.claims.by_id.items()
                    if c.state is C.ClaimState.REQUESTED}
        before = {key: (cid, k.claims.by_id[cid].owner.id, k.claims.by_id[cid].flags)
                  for key, cid in owned(k).items()}
        n_events = len(k.events.records)
        k.tick()
        after = owned(k)
        check_frozen_claims_keep_their_voxels(k)
        for e in k.events.records[n_events:]:
            if e["kind"] != C.EV_CLAIM_DECISION or e["detail"]["result"] != 0:
                continue
            aid, flags, vols = requests[e["claim"]]
            if flags & C.CLAIM_EMERGENCY:
                continue
            for ix, iy, iz, t0, t1 in vols.tolist():         # an ordinary claim got all it asked for ...
                for t in range(max(t0, k.now), t1):
                    key = (GRID.vid(ix, iy, iz), t)
                    got = after[key]
                    assert k.claims.by_id[got].owner.id == aid
                    # ... and what somebody else had there he had lost before, by a rule that says so
                    cid, owner, was = before.get(key, (0, aid, 0))
                    assert owner == aid or may_have_lost(k, cid, owner, aid, was, k.events.records[n_events:])

    for o in ops:
        if o[0] == "claim":
            _, a, vols, emergency = o
            vols = [(x, y, z, k.now + min(t0, t1 - 1), k.now + t1) for x, y, z, t0, t1 in vols]
            k.syscall(ids[a], C.SYS_CLAIM, vols, C.CLAIM_EMERGENCY if emergency else 0)
        elif o[0] == "release":
            _, a, cd, frm = o
            k.syscall(ids[a], C.SYS_RELEASE, cd, None if frm is None else k.now + frm)
        elif o[0] == "hold":
            _, a, ix, iy = o
            pos[ids[a]] = (ix * 20.0 + 10, iy * 20.0 + 10, 15.0)
            k.syscall(ids[a], C.SYS_REPORT, C.REPORT_SELF, (*pos[ids[a]], 0.0, 0.0, 0.0, k.now))
            k.syscall(ids[a], C.SYS_HOLD)
        elif o[0] == "move":                                 # flies there, claimed or not
            pos[ids[o[1]]] = (o[2] * 20.0 + 10, o[3] * 20.0 + 10, 15.0)
        else:
            for _ in range(o[1]):
                tick()
        owned(k)
    tick()


def test_ordinary_requests_alone_never_take_from_another_actor():
    rng = np.random.default_rng(5)
    k = Kernel(GRID, None, PARAMS, keep_events=True)
    ids = [k.syscall(0, C.SYS_CONNECT, k.init_credentials)[0] for _ in range(N_ACTORS)]
    accepted = rejected = 0
    for _ in range(300):
        for a in ids:
            t0 = int(rng.integers(0, 10))
            vols = [(int(rng.integers(4)), int(rng.integers(3)), int(rng.integers(3)), k.now + t0,
                     k.now + t0 + int(rng.integers(1, 6))) for _ in range(int(rng.integers(1, 4)))]
            k.syscall(a, C.SYS_CLAIM, vols)
            for cd in range(20):
                if isinstance(k.syscall(a, C.SYS_QUERY, cd)[0], dict) and rng.random() < 0.1:
                    k.syscall(a, C.SYS_RELEASE, cd)
        before = {key: k.claims.by_id[c].owner.id for key, c in owned(k).items()}
        s = k.tick()
        accepted += s["accepted"]
        rejected += s["rejected"]
        after = owned(k)
        for key, aid in before.items():
            if key[1] >= k.now:
                assert k.claims.by_id[after[key]].owner.id == aid
    assert accepted > 100 and rejected > 100                 # both outcomes were exercised


# ---- the space table against a brute-force model
def test_space_table_matches_a_voxel_tick_model():
    rng = np.random.default_rng(1)
    static = np.zeros(GRID.shape, dtype=bool)
    static[1, 1, :] = True
    sp = DictSpaceTable(GRID, static, 16)
    model: dict = {}
    now = 0
    frozen = set()

    def rows(n):
        r = np.empty((n, 5), dtype=np.int32)
        for i, m in enumerate(GRID.shape):
            r[:, i] = rng.integers(0, m, n)
        r[:, 3] = now + rng.integers(0, 12, n)
        r[:, 4] = r[:, 3] + rng.integers(1, 8, n)
        return r

    def keys(r):
        return {(int(v), t) for v, a, b in zip(GRID.vids(r), r[:, 3], r[:, 4]) for t in range(a, b)}

    is_static = {GRID.vid(1, 1, z) for z in range(3)}
    for _ in range(3000):
        cid = int(rng.integers(1, 7))
        what = rng.integers(0, 7)
        r = rows(int(rng.integers(1, 6)))
        want = keys(r)
        hit = {model[x] for x in want if x in model} - {cid}
        clash = bool(hit) or any(v in is_static for v, _ in want)
        if what <= 1:
            assert bool(sp.conflicts(r, cid)) == clash
            assert set(sp.overlapping(r, cid)) - {STATIC} == hit
            if not clash:
                sp.insert(cid, r)
                model.update(dict.fromkeys(want, cid))
        elif what <= 3:
            prot = {int(rng.integers(1, 7))} - {cid}
            cut = sp.take(cid, r, prot)
            assert set(cut) == hit - prot
            for x in want:
                if x[0] not in is_static and model.get(x) not in prot:
                    model[x] = cid
        elif what == 4:
            sp.remove(cid)
            model = {x: c for x, c in model.items() if c != cid}
        elif what == 5:
            if cid in frozen:
                frozen.discard(cid)
                sp.unfreeze(cid)
            else:
                frozen.add(cid)
                sp.freeze(cid)
        else:
            now += int(rng.integers(1, 4))
            had = {c for c in range(1, 7) if sp.count_of(c)}
            gone = sp.expire(now)
            assert gone == sorted(c for c in had if sp.count_of(c) == 0)
            assert all(c in frozen for lst in sp._tab.values() for a, b, c in lst if b <= now)
        table = {(vid, t): c for vid, lst in sp._tab.items() for a, b, c in lst for t in range(a, b)}
        future = {x: c for x, c in table.items() if x[1] >= now}
        model = {x: c for x, c in model.items() if x[1] >= now}
        assert future == model
        assert sum(len(lst) for lst in sp._tab.values()) == sp.size() == sum(sp.count_of(c) for c in range(1, 7))
    vid = GRID.vid(0, 0, 0)
    assert sp.occupied_at(GRID.vid(1, 1, 0), 0) == STATIC
    assert sp.occupied_at(vid, now + 5) == model.get((vid, now + 5), 0)
    for c in range(1, 7):
        v = sp.volumes_of(c)
        assert len(v) == sp.count_of(c)
        assert sp.span_of(c) == ((int(v[:, 3].min()), int(v[:, 4].max())) if len(v) else (0, 0))


def test_remove_from_drops_only_intervals_that_start_late():
    sp = DictSpaceTable(GRID, None, 16)
    sp.insert(1, np.array([[0, 0, 0, 0, 10], [0, 1, 0, 5, 9], [0, 2, 0, 6, 8]], dtype=np.int32))
    assert sp.remove_from(1, 5) == 2
    assert sp.volumes_of(1).tolist() == [[0, 0, 0, 0, 10]]
