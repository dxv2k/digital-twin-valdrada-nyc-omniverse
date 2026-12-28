"""Conformance and contingency: steps 4, 5 and the clear rule of step 6 (spec 4.2, 4.4, 5.4; DESIGN K3, K7,
K8, K12). Functions over a `Kernel`; the state transitions themselves live in kernel.py."""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

from spatialos.kernel.actors import Actor
from spatialos.kernel.calls import EV_UNCOVERED_RELEASE, ActorState, ClaimState
from spatialos.kernel.claims import Claim, FrozenProtected
from spatialos.kernel.signals import SIG_CONFORM

ACCEPTED, ACTIVATED = ClaimState.ACCEPTED, ClaimState.ACTIVATED
NONCONFORMING, CONTINGENT = ClaimState.NONCONFORMING, ClaimState.CONTINGENT
_CONFORMING_IN = (ACCEPTED, ACTIVATED, NONCONFORMING)


class Contingency:
    """The contingent claims of one actor and the contingency volume around its last known position.

    The volume is a function of the actor only, so claims of one actor share it (K12 says one per claim: the
    space covered is the same). They are also cleared together: the clear counter restarts when another claim
    of the actor joins.
    """

    __slots__ = ("actor", "claims", "vset", "volume", "key", "cols", "rows", "vids", "dirty", "since", "clear",
                 "cov_done", "unc_done")

    def __init__(self, actor: Actor) -> None:
        self.actor = actor
        self.claims: dict[int, Claim] = {}
        self.vset: set[int] = set()               # voxels of the claims
        self.volume: Optional[Claim] = None       # the kernel-made claim, owner init
        self.key: Optional[tuple] = None          # (centre x, centre y, radius) `rows` was computed for
        self.cols: set[int] = set()               # voxel columns (ix * ny + iy) of the volume
        self.rows = np.empty((0, 5), dtype=np.int32)
        self.vids = np.empty(0, dtype=np.int64)   # voxel ids of `rows`
        self.dirty = False
        self.since = 0                            # tick the last claim joined
        self.clear = 0                            # consecutive clear ticks
        self.cov_done = False                     # voxels under radar coverage were released
        self.unc_done = False                     # voxels without coverage were released

    def join(self, c: Claim, vids, now: int) -> None:
        self.claims[c.id] = c
        self.vset.update(vids)
        self.since = now
        self.clear = 0
        if self.cov_done or self.unc_done:
            self.cov_done = self.unc_done = False
            self.dirty = True


def columns_within(grid, x: float, y: float, r: float) -> np.ndarray:
    """(K, 2) voxel columns whose footprint is within `r` metres of (x, y)."""
    ix0, ix1 = max(math.floor((x - r) / grid.sx), 0), min(math.floor((x + r) / grid.sx) + 1, grid.nx)
    iy0, iy1 = max(math.floor((y - r) / grid.sy), 0), min(math.floor((y + r) / grid.sy) + 1, grid.ny)
    if ix0 >= ix1 or iy0 >= iy1:
        return np.empty((0, 2), dtype=np.int64)
    ex = np.arange(ix0, ix1) * grid.sx
    ey = np.arange(iy0, iy1) * grid.sy
    gx = np.maximum(np.maximum(ex - x, x - ex - grid.sx), 0.0)
    gy = np.maximum(np.maximum(ey - y, y - ey - grid.sy), 0.0)
    return np.argwhere(gx[:, None] ** 2 + gy[None, :] ** 2 <= r * r) + (ix0, iy0)


def inside_own_claim(k, a: Actor) -> Optional[Claim]:
    """The actor's own live claim with a volume valid at `now` around its observed voxel (K3)."""
    if a.obs_vid < 0:
        return None
    c = k.claims.by_id.get(k.space.occupied_at(a.obs_vid, k.now))
    if c is None or c.owner is not a or c.state not in _CONFORMING_IN:
        return None
    if c.state is NONCONFORMING:                     # reserved is not enough: it must be there on time
        t = c.frozen
        if not ((c.frozen_vids == a.obs_vid) & (t[:, 3] <= k.now) & (t[:, 4] > k.now)).any():
            return None
    return c


def renew(k, c: Claim) -> None:
    """Spec 4.4: a frozen claim keeps every voxel whose interval has started, also after the end of that
    interval, because its drone may still be there. While NONCONFORMING it is reserved up to the end of the
    grace period; once CONTINGENT up to CONTINGENCY_HORIZON ahead, renewed when half of that is used up."""
    now, p, rows, end = k.now, k.params, c.frozen, c.frozen_end
    if c.state is NONCONFORMING:
        until = c.since + p.conform_grace + 1
        due = (rows[:, 3] <= now) & (end < until)
    else:
        until = now + p.contingency_horizon
        due = (rows[:, 3] <= now) & (end <= now + p.contingency_horizon // 2)
    if not due.any():
        return
    rows = rows[due]
    rows[:, 3] = now
    rows[:, 4] = until
    c.renewed = True
    blocked = k.kernel_take(c, rows, "contingency", c.owner, protected=FrozenProtected(k.claims, c.owner))
    end[due] = now if blocked else until             # clipped around another claim: tried again next tick


def renew_all(k) -> None:
    for c in list(k.nonconforming.values()):
        renew(k, c)
    for g in k.contingencies.values():
        for c in g.claims.values():
            renew(k, c)


def check(k, observed: list[Actor]) -> None:
    """K3, for the actors observed in this tick."""
    now = k.now
    by_id_get = k.claims.by_id.get
    occupied_at = k.space.occupied_at
    for a in observed:
        if not a.claims:
            continue
        c = by_id_get(occupied_at(a.obs_vid, now)) if a.obs_vid >= 0 else None
        if c is not None and (c.owner is not a or c.state not in _CONFORMING_IN):
            c = None
        if c is not None:
            if c.state is ACTIVATED and not a.irregular:
                continue
            c = inside_own_claim(k, a)
        if c is not None:
            if c.state is ACCEPTED:
                k.activate(c, "observed_inside")
        if a.on_ground:
            if a.irregular:
                k.resolve(a, "on_pad")
        elif c is not None:
            if a.irregular:
                for x in list(a.claims.values()):
                    if x.state is NONCONFORMING and not x.sticky:
                        k.activate(x, "recovered")
        else:
            left = [x for x in a.claims.values() if x.state in (ACCEPTED, ACTIVATED) and x.t0 <= now]
            if left:
                for x in left:
                    k.make_nonconforming(x, "outside")
                k.raise_signal(a, SIG_CONFORM, "conform")


def deadlines(k) -> None:
    """K7: SIG_HOLD, SIG_LAND or SIG_REVOKE without a handler, and no hold() since."""
    now = k.now
    for uid, a in list(k.deadlines.items()):
        if not a.deadline or a.state in (ActorState.DOWN, ActorState.FREE):
            del k.deadlines[uid]
            continue
        if now < a.deadline or a.state is ActorState.COMMITTED:
            continue
        a.deadline = 0
        del k.deadlines[uid]
        if a.on_ground:                              # on a pad an actor is never non-conforming
            continue
        started = [c for c in a.claims.values() if c.state in _CONFORMING_IN and c.t0 <= now]
        for c in started:
            c.sticky = True
            c.since = now
            if c.state is not NONCONFORMING:
                k.make_nonconforming(c, "signal_ignored")
        if started:
            k.raise_signal(a, SIG_CONFORM, "deadline")


def grace(k) -> None:
    """NONCONFORMING for CONFORM_GRACE ticks -> CONTINGENT."""
    limit = k.now - k.params.conform_grace
    for c in [c for c in k.nonconforming.values() if c.since <= limit]:
        k.make_contingent(c, "grace_expired")


def update_volumes(k) -> None:
    """Recomputes and inserts the contingency volumes (5.4), one per lost or non-conforming drone.

    At the radius cap they are large and overlap. A volume that has not changed since the last tick only has its
    end moved, and a voxel in several volumes is then handled once. The volumes that did change go first:
    what they give up is taken over by the others in the same tick."""
    p, now = k.params, k.now
    todo = []
    for g in k.contingencies.values():
        a = g.actor
        if a.pos is not None:
            x, y, seen = a.reported if p.contingency_by_report and a.reported else (a.pos[0], a.pos[1], a.last_seen)
            r = min(p.contingency_r0_m + p.v_max * p.tick_s * (now - seen), p.contingency_r_max_m)
            key = (x, y, r)
            todo.append((g, key, g.volume is None or g.dirty or key != g.key))
    if not todo:
        return
    todo.sort(key=lambda x: not x[2])
    done = np.zeros(k.grid.n_voxels, dtype=bool)
    for g, key, changed in todo:
        _update_volume(k, g, key, changed, done)


def _update_volume(k, g: Contingency, key: tuple, changed: bool, done: np.ndarray) -> None:
    """`done`: voxels that the volumes handled before in this tick have seen to."""
    a, p, now = g.actor, k.params, k.now
    if g.dirty or key != g.key:
        grid = k.grid
        cols = columns_within(grid, *key)
        g.key, g.dirty = key, False
        g.cols = set((cols[:, 0] * grid.ny + cols[:, 1]).tolist())
        rows = np.empty((len(cols) * grid.nz, 5), dtype=np.int32)
        rows[:, :2] = np.repeat(cols, grid.nz, axis=0)
        rows[:, 2] = np.tile(np.arange(grid.nz), len(cols))
        if g.cov_done or g.unc_done:
            cov = k.coverage[grid.vids(rows)]
            rows = rows[(cov & (not g.cov_done)) | (~cov & (not g.unc_done))]
        g.rows = rows
        g.vids = grid.vids(rows)
    rows = g.rows
    if g.volume is None:
        if len(rows) == 0:
            return
        g.volume = k.new_kernel_claim(k.CONTINGENCY_FLAGS, "contingency")
        if g.volume is None:                         # claim table full: tried again next tick
            return
    elif changed:
        k.space.remove(g.volume.id)
    rows[:, 3] = now
    rows[:, 4] = now + p.contingency_horizon
    if not changed:
        rows = rows[~done[g.vids]]
    done[g.vids] = True
    # It does not matter whose claim a voxel shared by several of these volumes is in.
    allied = {x.volume.id for x in k.contingencies.values() if x.volume is not None}
    k.kernel_take(g.volume, rows, "contingency", a, allied, moved=changed)


def clear_rule(k, g: Contingency) -> None:
    """K8 for an actor that is LOST, DOWN or not observed: space is free only once radar shows it empty."""
    a, p, now = g.actor, k.params, k.now
    if a.state not in (ActorState.LOST, ActorState.DOWN, ActorState.FREE) \
            and now - a.last_seen <= p.link_timeout:
        g.clear = 0                                  # observed: resolved by hold() or on a pad
        return
    if g.since == now:                               # frozen in this very tick: counting starts at the next
        return
    vids = k.unassociated_vids
    if a.state not in (ActorState.DOWN, ActorState.FREE):
        own = k.tracks.detections_of(a.id)
        if len(own):
            vids = vids + k.vids_of_points(own)
    nz = k.grid.nz
    g.clear = 0 if any(v in g.vset or v // nz in g.cols for v in vids) else g.clear + 1
    new_cov = not g.cov_done and g.clear >= p.clear_ticks
    new_unc = not g.unc_done and now - g.since >= p.uncovered_timeout
    if not (new_cov or new_unc):
        return
    g.cov_done |= new_cov
    g.unc_done |= new_unc
    space, coverage, grid = k.space, k.coverage, k.grid

    def kept(vids: np.ndarray) -> np.ndarray:
        cov = coverage[vids]
        return (cov & (not g.cov_done)) | (~cov & (not g.unc_done))

    held = list(g.claims.values())
    if g.volume is not None:
        held.append(g.volume)
    remains = False
    for c in held:
        vol = space.volumes_of(c.id)
        vids = grid.vids(vol)
        if new_unc:
            n = int(np.count_nonzero(~coverage[vids if c is g.volume else c.frozen_vids]))
            if n:
                k.log(EV_UNCOVERED_RELEASE, c.owner.id, c.id, {"n": n})
        keep = kept(vids)
        if keep.any():
            remains = True
        if not keep.all():
            space.remove(c.id)                       # the claim stays frozen
            space.insert(c.id, vol[keep])
        if c is not g.volume:
            keep = kept(c.frozen_vids)
            if keep.any():
                remains = True
            c.frozen, c.frozen_vids, c.frozen_end = c.frozen[keep], c.frozen_vids[keep], c.frozen_end[keep]
            k.resume_outside(c, c.frozen_vids)
    if not remains:
        for c in list(g.claims.values()):
            k.end_and_clear(c, "radar_clear" if g.cov_done else "uncovered_timeout")
        return
    g.vset = set()
    for c in g.claims.values():
        g.vset.update(c.frozen_vids.tolist())
    g.dirty = True
