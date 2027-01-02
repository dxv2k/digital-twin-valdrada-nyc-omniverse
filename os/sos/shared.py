"""Shared cells (experimental): statistical multiplexing of the cruise.

A cell is 20 m wide and reserved several seconds before and after the UAV is in it, so most of the time it is
reserved and empty. With `os.shared_cells.enabled` up to `max_holders` UAVs of different vendors may have one cell at
one time, if all of them only pass through it in level flight. Nothing keeps them apart in there: what goes wrong is
counted by the evaluator as losses of separation. Columns for take-off and landing, holding cells, emergencies and
what the failure monitor closes stay exclusive.
"""
from __future__ import annotations

from bisect import bisect_left

import numpy as np

from spatialos.kernel.calls import ClaimState
from spatialos.kernel.space_table import DictSpaceTable

from sos.table import SpaceTable

ACCEPTED, ACTIVATED, NONCONFORMING = ClaimState.ACCEPTED, ClaimState.ACTIVATED, ClaimState.NONCONFORMING


def level_rows(route, rows: np.ndarray) -> np.ndarray:
    """Mask of the rows that belong to the level flight alone: entered after the climb, left before the descent, and in
    no column of cells that the climb or the descent uses."""
    legs = [leg for leg in route._legs if leg.phase == "cruise"]
    if not legs:
        return np.zeros(len(rows), dtype=bool)
    begin, end = route.t_depart + legs[0].t0, route.t_depart + legs[-1].t0 + legs[-1].dur
    level = (rows[:, 3] > begin) & (rows[:, 4] <= end)
    column = rows[:, 0].astype(np.int64) << 32 | rows[:, 1]
    low = rows[:, 2] < route.cruise_iz - 1         # the flown tube touches the layer above and the one below
    return level & ~np.isin(column, column[low])


def taken(tab: dict, vid: int, t0: int, t1: int) -> bool:
    lst = tab.get(vid)
    j = bisect_left(lst, (t1,)) - 1 if lst else -1
    return j >= 0 and lst[j][1] > t0


class SharedSpaceTable(SpaceTable):
    """The reservation table with room for `holders` per cell and step.

    The first holder's interval is in this table, one that overlaps it in the first of `planes` where it fits. So in
    each plane a cell still has one holder per step, which is what the PoC's table and kernel are built on."""

    def __init__(self, grid, static, max_conflicts: int, holders: int) -> None:
        super().__init__(grid, static, max_conflicts)
        self.planes = [DictSpaceTable(grid, None, max_conflicts) for _ in range(holders - 1)]
        self.level: dict[int, frozenset[int]] = {}     # claim -> the cells it would share

    def place(self, claim_id: int, volumes: np.ndarray, level: np.ndarray) -> int:
        """Stores a reservation whose `level` rows may overlap others that share. Returns how many of them do."""
        vids = self._vids(volumes)
        self.level[claim_id] = frozenset(vids[level].tolist())
        rows = [np.flatnonzero(~level).tolist()] + [[] for _ in self.planes]
        tabs = [self._tab] + [p._tab for p in self.planes]
        for i in np.flatnonzero(level).tolist():
            vid, t0, t1 = int(vids[i]), int(volumes[i, 3]), int(volumes[i, 4])
            for tab, mine in zip(tabs, rows):
                if not taken(tab, vid, t0, t1):
                    mine.append(i)
                    break
            else:
                raise RuntimeError("no room for a shared cell: the search and the table disagree")
        np.maximum.at(self.until, vids, volumes[:, 4])
        DictSpaceTable.insert(self, claim_id, volumes[rows[0]])
        for plane, mine in zip(self.planes, rows[1:]):
            plane.insert(claim_id, volumes[mine])
        return sum(map(len, rows[1:]))

    # ---- what every plane has a part in ----------------------------------------------------------------
    def conflicts(self, volumes, ignore_claim=None, stored=False):
        out = super().conflicts(volumes, ignore_claim, stored)
        for p in self.planes:
            if len(out) < self._max_conflicts:
                out += p.conflicts(volumes, ignore_claim, stored)
        return out[:self._max_conflicts]

    def overlapping(self, volumes, ignore_claim=None):
        out = super().overlapping(volumes, ignore_claim)
        for p in self.planes:
            for cid, n in p.overlapping(volumes, ignore_claim).items():
                out[cid] = out.get(cid, 0) + n
        return out

    def take(self, claim_id, volumes, protected=None, allied=(), where=None):
        """The taker gets the cell in every plane in which somebody has it."""
        cut = super().take(claim_id, volumes, protected, allied, where)
        for p in self.planes:
            if p._tab:
                held = [i for i, (vid, t0, t1) in enumerate(zip(
                    self._vids(volumes).tolist(), volumes[:, 3].tolist(), volumes[:, 4].tolist()))
                    if taken(p._tab, vid, t0, t1)]
                if held:
                    self._mark_all(volumes[held])
                    for cid, n in p.take(claim_id, volumes[held], protected, allied, where).items():
                        cut[cid] = cut.get(cid, 0) + n
        return cut

    def _mark_all(self, volumes: np.ndarray) -> None:
        vids = self._vids(volumes)
        self.freed[vids] = self.step
        self._new.extend(vids.tolist())

    def _mark(self, claim_id):
        super()._mark(claim_id)
        for p in self.planes:
            own = p._own.get(claim_id)
            if own:
                self.freed[np.fromiter(own, dtype=np.int64, count=len(own))] = self.step
                self._new.extend(own)

    def remove(self, claim_id):
        n = super().remove(claim_id) + sum(p.remove(claim_id) for p in self.planes)
        self.level.pop(claim_id, None)
        return n

    def remove_from(self, claim_id, from_tick):
        return super().remove_from(claim_id, from_tick) + sum(p.remove_from(claim_id, from_tick) for p in self.planes)

    def remove_until(self, claim_id, box, until):
        return super().remove_until(claim_id, box, until) + sum(
            p.remove_until(claim_id, box, until) for p in self.planes)

    def expire(self, now):
        gone = set(super().expire(now))
        for p in self.planes:
            gone.update(p.expire(now))
        return sorted(cid for cid in gone if self.count_of(cid) == 0)

    def freeze(self, claim_id):
        super().freeze(claim_id)
        for p in self.planes:
            p.freeze(claim_id)

    def unfreeze(self, claim_id):
        super().unfreeze(claim_id)
        for p in self.planes:
            p.unfreeze(claim_id)

    def occupied_at(self, vid, t):
        cid = super().occupied_at(vid, t)
        for p in self.planes:
            if cid:
                break
            cid = p.occupied_at(vid, t)
        return cid

    def size(self):
        return super().size() + sum(p.size() for p in self.planes)

    def count_of(self, claim_id):
        return super().count_of(claim_id) + sum(p.count_of(claim_id) for p in self.planes)

    def volumes_of(self, claim_id, box=None):
        parts = [super().volumes_of(claim_id, box)] + [p.volumes_of(claim_id, box) for p in self.planes]
        rows = np.unique(np.concatenate(parts), axis=0)
        return rows[np.lexsort((self._vids(rows), rows[:, 3]))]

    def span_of(self, claim_id):
        spans = [s for s in [super().span_of(claim_id)] + [p.span_of(claim_id) for p in self.planes] if s != (0, 0)]
        return (min(s[0] for s in spans), max(s[1] for s in spans)) if spans else (0, 0)


class SharedMonitor:
    """The failure monitor asks the table who has the cell an agent is in, and expects one answer. This answers for the
    agents that are in a shared cell as another than the first holder: they are where they should be."""

    def __init__(self, kernel) -> None:
        self._kernel = kernel
        self._ingest = kernel._ingest
        kernel._ingest = self.ingest

    def ingest(self) -> list:
        observed = self._ingest()
        planes = [p for p in self._kernel.space.planes if p.size()]
        return [a for a in observed if not self._settled(a, planes)] if planes else observed

    def _settled(self, a, planes) -> bool:
        k = self._kernel
        vid = a.obs_vid
        if vid < 0 or a.on_ground or not any(vid in p._tab for p in planes):
            return False
        for p in planes:
            c = k.claims.by_id.get(p.occupied_at(vid, k.now))
            if c is not None and c.owner is a and c.state in (ACCEPTED, ACTIVATED, NONCONFORMING):
                break
        else:
            return False
        if c.state is NONCONFORMING:
            t = c.frozen                           # as conformance.inside_own_claim: there on time, not only reserved
            if not ((c.frozen_vids == vid) & (t[:, 3] <= k.now) & (t[:, 4] > k.now)).any():
                return False
        elif c.state is ACCEPTED:
            k.activate(c, "observed_inside")
        if a.irregular:
            for x in list(a.claims.values()):
                if x.state is NONCONFORMING and not x.sticky:
                    k.activate(x, "recovered")
        return True
