"""The space table: who holds which voxel when (spec 4.3).

`SpaceTable` is the interface, so the implementation can be replaced later. The version 0.1
implementation (`DictSpaceTable`, in this file) is deliberately the simplest thing:
`dict[vid] -> list[(t0, t1, claim_id)]`, each list sorted by t0, overlap test by bisection, plus the
`static` array. Section 10 of the spec measures it.

Invariant: inside one voxel the stored intervals are pairwise disjoint in time, so every (voxel, tick)
has at most one owner. All tick intervals are half-open [t0, t1).

Volumes are passed as an (N, 5) int32 array, columns ix, iy, iz, t0, t1 (spatialos.grid.as_volume_array).
Callers validate bounds first: every method may assume the voxels lie inside the grid.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from bisect import bisect_left
from typing import Collection, Optional, Union

import numpy as np

from spatialos.grid import Grid
from spatialos.kernel.limits import STATIC

FOREVER = int(np.iinfo(np.int32).max)

Interval = tuple  # (vid, t0, t1)


class SpaceTable(ABC):
    # ---- spec 4.3 ------------------------------------------------------------------------------
    @abstractmethod
    def conflicts(self, volumes: np.ndarray, ignore_claim: Union[int, Collection[int], None] = None,
                  stored: bool = False) -> list[Interval]:
        """Stored intervals of other claims, and static voxels, that overlap `volumes`.

        Returns `(vid, t0, t1)` of each conflicting *requested* volume, the first
        `max_conflicts` (16) only; an empty list means no conflict. Stops searching once the limit is
        reached. `ignore_claim`: a claim id, or a collection of claim ids, whose intervals do not count.
        `stored`: `t0, t1` are those of the stored interval in the way, for a static voxel (0, FOREVER). Of
        several in one volume it is the last one.
        """

    @abstractmethod
    def insert(self, claim_id: int, volumes: np.ndarray) -> None:
        """Stores the volumes for `claim_id`. The caller has checked there is no conflict. Rows of the same
        claim that touch or overlap in one voxel may be merged."""

    @abstractmethod
    def remove(self, claim_id: int) -> int:
        """Drops every interval of the claim (frozen or not). Returns how many were dropped."""

    @abstractmethod
    def expire(self, now: int) -> list[int]:
        """Drops intervals with t1 <= now, unless their claim is frozen. Returns the ids of claims that
        have no interval left after this call (each id once, ascending)."""

    @abstractmethod
    def freeze(self, claim_id: int) -> None:
        """Intervals of this claim never expire by time."""

    @abstractmethod
    def unfreeze(self, claim_id: int) -> None:
        """Undo `freeze`; intervals already past are dropped by the next `expire`."""

    @abstractmethod
    def occupied_at(self, vid: int, t: int) -> int:
        """claim id holding the voxel at tick t, `limits.STATIC` (-1) for a static voxel, or 0 if free."""

    @abstractmethod
    def size(self) -> int:
        """Number of stored intervals."""

    # ---- needed by release(from_tick), hold (5.3), contingency (5.4), EMERGENCY (7) ----------------
    @abstractmethod
    def overlapping(self, volumes: np.ndarray,
                    ignore_claim: Union[int, Collection[int], None] = None) -> dict[int, int]:
        """Every other claim with an interval overlapping `volumes`: `{claim_id: overlapping intervals}`.
        Static voxels are reported under key `limits.STATIC`. No limit of 16 here."""

    @abstractmethod
    def take(self, claim_id: int, volumes: np.ndarray, protected: Optional[Collection[int]] = None,
             allied: Collection[int] = (), where: Optional[dict[int, set[int]]] = None) -> dict[int, int]:
        """Inserts `volumes` for `claim_id`, taking the space from whoever holds it.

        - Parts of other claims' intervals that overlap are cut out of them (an interval may be trimmed
          or split in two). Returns `{other_claim_id: number of its intervals that were cut}`.
        - Intervals of claims in `protected`, and static voxels, are never cut: the new volume is clipped
          around them instead (so it may be stored as several pieces, or not at all).
        - Intervals of `claim_id` itself are merged with the new ones.
        - `allied`: claims (also in `protected`) for which it does not matter who of them holds a voxel. Where
          one of them holds it at the start of the new volume, its interval may be extended instead.
        - `where`, if given, receives `{claim_id: voxel ids}` for every other claim that was cut or that the
          volume was clipped around.
        """

    @abstractmethod
    def remove_from(self, claim_id: int, from_tick: int) -> int:
        """Drops the claim's intervals with t0 >= from_tick (spec 5, release(cd, from_tick)). Returns the count."""

    @abstractmethod
    def remove_until(self, claim_id: int, box: tuple, until: int) -> int:
        """Drops what the claim has in the box (as in `volumes_of`) before tick `until`; an interval that goes
        on after it then starts there. Returns how many intervals were dropped or trimmed."""

    @abstractmethod
    def volumes_of(self, claim_id: int, box: Optional[tuple] = None) -> np.ndarray:
        """The claim's remaining intervals as an (N, 5) int32 volume array, sorted by (t0, vid). `box`
        (ix0, iy0, iz0, ix1, iy1, iz1): only those in it, which is cheap where the claim is not in the box."""

    @abstractmethod
    def count_of(self, claim_id: int) -> int:
        """Number of intervals the claim still holds."""

    @abstractmethod
    def span_of(self, claim_id: int) -> tuple[int, int]:
        """(min t0, max t1) over the claim's remaining intervals; (0, 0) if it has none."""


class DictSpaceTable(SpaceTable):
    """Version 0.1: `dict[vid] -> sorted list[(t0, t1, claim_id)]`, bisection, and the static array.

    Beside the spec's structure there are two indexes: `_own[claim_id] = {vid: intervals there}` so that
    a claim can be removed without scanning the table, and `_due[t1] = [(vid, claim_id)]` so that `expire`
    costs O(expired intervals). `_due` entries are hints: an entry whose interval was cut or removed in the
    meantime is skipped. Frozen claims have no live hints; `unfreeze` writes them again.
    """

    def __init__(self, grid: Grid, static: Optional[np.ndarray], max_conflicts: int) -> None:
        self._ny, self._nz = grid.ny, grid.nz
        if static is None:
            static = np.zeros(grid.shape, dtype=bool)
        static = np.asarray(static, dtype=bool)
        if static.shape != grid.shape:
            raise ValueError(f"static shape {static.shape} != grid shape {grid.shape}")
        self._static_bytes = static.tobytes()          # scalar lookups
        self._static = np.frombuffer(self._static_bytes, dtype=bool)   # vectorised lookups
        self._max_conflicts = max_conflicts
        self._tab: dict[int, list[tuple[int, int, int]]] = {}
        self._own: dict[int, dict[int, int]] = {}
        self._cnt: dict[int, int] = {}
        self._size = 0
        self._due: dict[int, list[tuple[int, int]]] = {}
        self._late: list[tuple[int, int]] = []         # hints for intervals that are already past
        self._expired_to = 0
        self._frozen: set[int] = set()

    # ---- helpers
    def _vids(self, v: np.ndarray) -> np.ndarray:
        return (v[:, 0].astype(np.int64) * self._ny + v[:, 1]) * self._nz + v[:, 2]

    @staticmethod
    def _ignored(ignore_claim) -> Collection[int]:
        if ignore_claim is None:
            return ()
        if isinstance(ignore_claim, (int, np.integer)):
            return (int(ignore_claim),)
        return ignore_claim

    def _inc(self, cid: int, vid: int) -> None:
        own = self._own.get(cid)
        if own is None:
            own = self._own[cid] = {}
        own[vid] = own.get(vid, 0) + 1
        self._cnt[cid] = self._cnt.get(cid, 0) + 1
        self._size += 1

    def _dec(self, cid: int, vid: int) -> None:
        own = self._own[cid]
        n = own[vid] - 1
        if n:
            own[vid] = n
        else:
            del own[vid]
        n = self._cnt[cid] - 1
        self._size -= 1
        if n:
            self._cnt[cid] = n
        else:
            del self._cnt[cid]
            del self._own[cid]

    def _own_in(self, cid: int, box: tuple) -> list[int]:
        """The claim's voxels in the box."""
        own = self._own.get(cid, ())
        vids = np.fromiter(own, dtype=np.int64, count=len(own))
        q, iz = np.divmod(vids, self._nz)
        ix, iy = np.divmod(q, self._ny)
        return vids[(ix >= box[0]) & (iy >= box[1]) & (iz >= box[2])
                    & (ix < box[3]) & (iy < box[4]) & (iz < box[5])].tolist()

    def _push_due(self, t1: int, vid: int, cid: int) -> None:
        if t1 <= self._expired_to:                     # e.g. what a cut at `now` leaves of a running interval
            self._late.append((vid, cid))
            return
        b = self._due.get(t1)
        if b is None:
            self._due[t1] = [(vid, cid)]
        else:
            b.append((vid, cid))

    # ---- queries
    def conflicts(self, volumes, ignore_claim=None, stored=False):
        out: list[Interval] = []
        if len(volumes) == 0:
            return out
        limit = self._max_conflicts
        vids = self._vids(volumes)
        st = self._static[vids]
        if st.any():
            for i in np.flatnonzero(st)[:limit].tolist():
                out.append((int(vids[i]), 0, FOREVER) if stored else
                           (int(vids[i]), int(volumes[i, 3]), int(volumes[i, 4])))
            if len(out) >= limit:
                return out
        ignore = self._ignored(ignore_claim)
        get = self._tab.get
        for vid, t0, t1 in zip(vids.tolist(), volumes[:, 3].tolist(), volumes[:, 4].tolist()):
            lst = get(vid)
            if lst is None:
                continue
            i = bisect_left(lst, (t1,)) - 1           # last interval starting before t1
            while i >= 0:
                iv = lst[i]
                if iv[1] <= t0:
                    break
                if iv[2] not in ignore:
                    out.append((vid, iv[0], iv[1]) if stored else (vid, t0, t1))
                    if len(out) >= limit:
                        return out
                    break
                i -= 1
        return out

    def overlapping(self, volumes, ignore_claim=None):
        out: dict[int, int] = {}
        if len(volumes) == 0:
            return out
        vids = self._vids(volumes)
        n_static = int(np.count_nonzero(self._static[vids]))
        if n_static:
            out[STATIC] = n_static
        ignore = self._ignored(ignore_claim)
        get = self._tab.get
        for vid, t0, t1 in zip(vids.tolist(), volumes[:, 3].tolist(), volumes[:, 4].tolist()):
            lst = get(vid)
            if lst is None:
                continue
            i = bisect_left(lst, (t1,)) - 1
            while i >= 0:
                iv = lst[i]
                if iv[1] <= t0:
                    break
                cid = iv[2]
                if cid not in ignore:
                    out[cid] = out.get(cid, 0) + 1
                i -= 1
        return out

    def occupied_at(self, vid, t):
        if self._static_bytes[vid]:
            return STATIC
        lst = self._tab.get(vid)
        if lst is None:
            return 0
        i = bisect_left(lst, (t + 1,)) - 1
        if i >= 0:
            iv = lst[i]
            if iv[1] > t:
                return iv[2]
        return 0

    def size(self):
        return self._size

    def count_of(self, claim_id):
        return self._cnt.get(claim_id, 0)

    def volumes_of(self, claim_id, box=None):
        tab = self._tab
        rows = [(iv[0], vid, iv[1]) for vid in (self._own.get(claim_id, ()) if box is None
                                                else self._own_in(claim_id, box))
                for iv in tab[vid] if iv[2] == claim_id]
        out = np.empty((len(rows), 5), dtype=np.int32)
        if rows:
            rows.sort()
            a = np.array(rows, dtype=np.int64)
            q, out[:, 2] = np.divmod(a[:, 1], self._nz)
            out[:, 0], out[:, 1] = np.divmod(q, self._ny)
            out[:, 3] = a[:, 0]
            out[:, 4] = a[:, 2]
        return out

    def span_of(self, claim_id):
        own = self._own.get(claim_id)
        if not own:
            return (0, 0)
        tab = self._tab
        ivs = [iv for vid in own for iv in tab[vid] if iv[2] == claim_id]
        return (min(iv[0] for iv in ivs), max(iv[1] for iv in ivs))

    # ---- changes
    def insert(self, claim_id, volumes):
        if len(volumes) == 0:
            return
        tab, due = self._tab, self._due
        get, due_get = tab.get, due.get
        frozen = claim_id in self._frozen
        own = self._own.get(claim_id)
        if own is None:
            own = self._own[claim_id] = {}
        added = 0
        for vid, t0, t1 in zip(self._vids(volumes).tolist(), volumes[:, 3].tolist(), volumes[:, 4].tolist()):
            lst = get(vid)
            if lst is None:
                tab[vid] = [(t0, t1, claim_id)]
            else:
                if vid in own:                          # may touch or overlap: the general path merges
                    self._cnt[claim_id] = self._cnt.get(claim_id, 0) + added
                    self._size += added
                    added = 0
                    self._take_row(claim_id, vid, t0, t1, None, {})
                    continue
                lst.insert(bisect_left(lst, (t0,)), (t0, t1, claim_id))
            own[vid] = 1
            added += 1
            if not frozen:
                b = due_get(t1)
                if b is None:
                    due[t1] = [(vid, claim_id)]
                else:
                    b.append((vid, claim_id))
        if added:
            self._cnt[claim_id] = self._cnt.get(claim_id, 0) + added
            self._size += added

    def take(self, claim_id, volumes, protected=None, allied=(), where=None):
        cut: dict[int, int] = {}
        if len(volumes) == 0:
            return cut
        vids = self._vids(volumes)
        st = self._static[vids]
        if st.any():
            free = ~st
            vids, volumes = vids[free], volumes[free]
        get = self._tab.get
        frozen = self._frozen
        row = self._take_row
        for vid, t0, t1 in zip(vids.tolist(), volumes[:, 3].tolist(), volumes[:, 4].tolist()):
            lst = get(vid)
            if lst is not None:                         # the common cases when a volume is refreshed each tick
                s, e, o = lst[0]
                if s <= t0:
                    if e >= t1:
                        if o == claim_id or o in allied:
                            continue                    # wholly held already
                        if protected is not None and o in protected:
                            if where is not None:
                                where.setdefault(o, set()).add(vid)
                            continue
                    elif e >= t0 and (o == claim_id or o in allied) and (len(lst) == 1 or lst[1][0] > t1):
                        lst[0] = (s, t1, o)
                        if o not in frozen:
                            self._push_due(t1, vid, o)
                        continue
            row(claim_id, vid, t0, t1, protected, cut, where)
        return cut

    def _take_row(self, cid: int, vid: int, t0: int, t1: int, protected, cut: dict[int, int],
                  where: Optional[dict[int, set[int]]] = None) -> None:
        lst = self._tab.get(vid)
        if lst is None:
            self._tab[vid] = [(t0, t1, cid)]
            self._inc(cid, vid)
            if cid not in self._frozen:
                self._push_due(t1, vid, cid)
            return
        hi = bisect_left(lst, (t1,))
        lo = hi
        while lo > 0 and lst[lo - 1][1] > t0:
            lo -= 1
        new: list[tuple[int, int, int]] = []            # replaces lst[lo:hi]
        tail = None
        cur = t0                                        # [t0, cur) is settled
        for iv in lst[lo:hi]:
            s, e, o = iv
            if where is not None and o != cid:
                where.setdefault(o, set()).add(vid)
            if o == cid or (protected is not None and o in protected):
                if s > cur:
                    new.append((cur, s, cid))
                new.append(iv)
                if e > cur:
                    cur = e
            else:
                cut[o] = cut.get(o, 0) + 1
                if s < t0:
                    new.append((s, t0, o))
                if e > t1:
                    tail = (t1, e, o)
        if cur < t1:
            new.append((cur, t1, cid))
        if tail is not None:
            new.append(tail)
        # merge own pieces that touch, including the direct neighbours outside [lo, hi)
        if lo > 0 and lst[lo - 1][2] == cid and lst[lo - 1][1] == new[0][0]:
            lo -= 1
            new.insert(0, lst[lo])
        if hi < len(lst) and lst[hi][2] == cid and lst[hi][0] == new[-1][1]:
            new.append(lst[hi])
            hi += 1
        merged: list[tuple[int, int, int]] = []
        for iv in new:
            if merged and iv[2] == cid and merged[-1][2] == cid and merged[-1][1] == iv[0]:
                merged[-1] = (merged[-1][0], iv[1], cid)
            else:
                merged.append(iv)
        old = lst[lo:hi]
        if merged == old:
            return
        lst[lo:hi] = merged
        for iv in merged:                               # inc before dec: a claim's index survives a trim
            self._inc(iv[2], vid)
            if iv not in old and iv[2] not in self._frozen:
                self._push_due(iv[1], vid, iv[2])
        for iv in old:
            self._dec(iv[2], vid)

    def remove(self, claim_id):
        own = self._own.pop(claim_id, None)
        if own is None:
            return 0
        tab = self._tab
        for vid, n in own.items():
            lst = tab[vid]
            if len(lst) == n:
                del tab[vid]
            else:
                lst[:] = [iv for iv in lst if iv[2] != claim_id]
        n = self._cnt.pop(claim_id, 0)
        self._size -= n
        return n

    def remove_from(self, claim_id, from_tick):
        n = 0
        tab = self._tab
        for vid in list(self._own.get(claim_id, ())):
            lst = tab[vid]
            keep = [iv for iv in lst if iv[2] != claim_id or iv[0] < from_tick]
            d = len(lst) - len(keep)
            if d:
                n += d
                if keep:
                    lst[:] = keep
                else:
                    del tab[vid]
                for _ in range(d):
                    self._dec(claim_id, vid)
        return n

    def remove_until(self, claim_id, box, until):
        n = 0
        tab = self._tab
        for vid in self._own_in(claim_id, box):
            lst, keep = tab[vid], []
            for iv in lst:
                if iv[2] != claim_id or iv[0] >= until:
                    keep.append(iv)
                    continue
                n += 1
                if iv[1] > until:
                    keep.append((until, iv[1], claim_id))   # its hint in _due is by t1: still right
                else:
                    self._dec(claim_id, vid)
            if keep:
                lst[:] = keep
            else:
                del tab[vid]
        return n

    def expire(self, now):
        emptied: set[int] = set()
        frozen, tab = self._frozen, self._tab
        hints = [self._late] if self._late else []
        self._late = []
        for t in range(self._expired_to + 1, now + 1):
            b = self._due.pop(t, None)
            if b is not None:
                hints.append(b)
        self._expired_to = max(self._expired_to, now)
        for b in hints:
            for vid, cid in b:
                if cid in frozen:
                    continue
                lst = tab.get(vid)
                if lst is None:
                    continue
                i = 0
                while i < len(lst):
                    iv = lst[i]
                    if iv[1] > now:
                        break
                    if iv[2] == cid:
                        del lst[i]
                        self._dec(cid, vid)
                        if cid not in self._cnt:
                            emptied.add(cid)
                    else:
                        i += 1
                if not lst:
                    del tab[vid]
        return sorted(emptied)

    def freeze(self, claim_id):
        self._frozen.add(claim_id)

    def unfreeze(self, claim_id):
        if claim_id not in self._frozen:
            return
        self._frozen.discard(claim_id)
        for vid in self._own.get(claim_id, ()):
            for iv in self._tab[vid]:
                if iv[2] == claim_id:
                    self._push_due(iv[1], vid, claim_id)
