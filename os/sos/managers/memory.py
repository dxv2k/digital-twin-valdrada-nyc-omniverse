"""Memory manager (AIOS 3.5): a quota of reservation rows per vendor; cold rows move to disk and come back on a touch.

A row is one (cell, interval) of a reservation. When a vendor's rows in RAM pass `high` (80 %) of its quota, its cold
rows are written to the storage manager until `low` of the quota is left: first rows that start later than `horizon`
steps from now, the latest first, then rows in the parts of the city whose K-th last reference is the longest ago
(LRU-K, O'Neil et al. 1993). Rows that start soon stay. A reservation that does not fit into the quota even so stays
queued if it may wait, until `latest_start`; otherwise, and if it is larger than the quota, the answer is -EAGAIN.
Without a storage manager there are quotas but no eviction.

`PagedTable.first[cell]` is the mark: no row of that cell that is on disk starts before this step. Whatever looks at a
cell beyond its mark first loads the rows it would see, so no check can miss one; rows that come close to their start
are loaded in `step`. Tracks are safety data and never leave RAM.
"""
from __future__ import annotations

import base64
import heapq
from collections import Counter, defaultdict
from itertools import count
from time import perf_counter
from typing import Iterable, Optional

import numpy as np

from spatialos.kernel.calls import CLAIM_EMERGENCY, ClaimState
from spatialos.kernel.errno import EAGAIN, ENOSYS
from spatialos.kernel.space_table import DictSpaceTable

from sos.core import SpaceTable
from sos.queries import Query, Response

NONE = np.iinfo(np.int32).max                      # mark of a cell without rows on disk
RECENT = 512                                       # segments kept after reading
NEVER = -(1 << 30)                                 # step of a reference that did not happen


class Segment:
    """Rows of one vendor, part of the city and span of time that were written together. Which cells and steps they
    are of stays in RAM (13 bytes a row), whose they are is on disk. Rows are loaded one by one; the file goes with
    the last one."""

    __slots__ = ("name", "sector", "vids", "starts", "ends", "here", "t0", "t1")

    def __init__(self, name: str, sector: int, rows: np.ndarray) -> None:
        self.name, self.sector = name, sector
        self.vids, self.starts, self.ends = rows[:, 0].copy(), rows[:, 1].copy(), rows[:, 2].copy()
        starts = self.starts
        self.t1 = int(self.ends.max())
        self.here = np.ones(len(rows), dtype=bool) # not loaded yet
        self.t0 = int(starts.min())


class PagedTable(SpaceTable):
    """The space table with part of its rows on disk. Every answer is that of a table that holds them all."""

    def __init__(self, grid, static, max_conflicts: int, pager: "MemoryManager") -> None:
        super().__init__(grid, static, max_conflicts)
        self.first = np.full(grid.n_voxels, NONE, dtype=np.int32)
        self.away: dict[int, Counter] = {}         # claim -> segments with rows of it -> how many
        self._pager = pager

    def touch(self, vids: np.ndarray, since, until) -> bool:
        """The caller is about to look at these cells in the steps [since, until) (numbers, or one for each cell).
        Returns whether rows had to be loaded."""
        self._pager.refer(vids)
        hit = self.first[vids] < until
        return bool(hit.any()) and self._pager.load_cells(
            vids[hit], *(np.broadcast_to(x, hit.shape)[hit] for x in (since, until)))

    def _whole(self, claim_id: int) -> None:
        segments = self.away.get(claim_id)
        if segments:
            self._pager.load_claim(claim_id, list(segments))

    # ---- queries
    def conflicts(self, volumes, ignore_claim=None, stored=False):
        if len(volumes):
            self.touch(self._vids(volumes), volumes[:, 3], volumes[:, 4])
        return super().conflicts(volumes, ignore_claim, stored)

    def overlapping(self, volumes, ignore_claim=None):
        if len(volumes):
            self.touch(self._vids(volumes), volumes[:, 3], volumes[:, 4])
        return super().overlapping(volumes, ignore_claim)

    def occupied_at(self, vid, t):
        if self.first[vid] <= t:
            self.touch(np.array([vid]), t, t + 1)
        return super().occupied_at(vid, t)

    def count_of(self, claim_id):
        segments = self.away.get(claim_id)
        return super().count_of(claim_id) + (sum(segments.values()) if segments else 0)

    def volumes_of(self, claim_id, box=None):
        self._whole(claim_id)
        return super().volumes_of(claim_id, box)

    def span_of(self, claim_id):
        self._whole(claim_id)
        return super().span_of(claim_id)

    # ---- changes
    def insert(self, claim_id, volumes):
        if len(volumes):
            self.touch(self._vids(volumes), volumes[:, 3], volumes[:, 4])
        super().insert(claim_id, volumes)

    def take(self, claim_id, volumes, protected=None, allied=(), where=None):
        if len(volumes):
            self.touch(self._vids(volumes), volumes[:, 3], volumes[:, 4])
        return super().take(claim_id, volumes, protected, allied, where)

    def remove(self, claim_id):
        self._whole(claim_id)
        return super().remove(claim_id)

    def remove_from(self, claim_id, from_tick):
        self._whole(claim_id)
        return super().remove_from(claim_id, from_tick)

    def remove_until(self, claim_id, box, until):
        self._whole(claim_id)
        return super().remove_until(claim_id, box, until)

    def freeze(self, claim_id):
        self._whole(claim_id)
        super().freeze(claim_id)

    def expire(self, now):
        return [cid for cid in super().expire(now) if cid not in self.away]

    # ---- rows leave and come back
    def rows_of(self, claims: Iterable[int], after: int) -> np.ndarray:
        """(N, 4): cell, first step, last step, claim of the rows that start after that step."""
        tab, own = self._tab, self._own
        rows = [(vid, a, b, c) for c in claims if c not in self._frozen
                for vid in own.get(c, ()) for a, b, cid in tab[vid] if cid == c and a > after]
        return np.array(rows, dtype=np.int32).reshape(-1, 4)

    def evict(self, rows: np.ndarray, segments: list[Segment]) -> None:
        tab = self._tab
        ends: dict[int, set] = defaultdict(set)
        for vid, a, b, cid in rows.tolist():
            lst = tab[vid]
            lst.remove((a, b, cid))
            if not lst:
                del tab[vid]
            self._dec(cid, vid)
            ends[b].add((vid, cid))
        for t, gone in ends.items():               # the hints for expire() take as much RAM as the rows
            left = [h for h in self._due.get(t, ()) if h not in gone]
            if left:
                self._due[t] = left
            else:
                self._due.pop(t, None)
        for s in segments:
            np.minimum.at(self.first, s.vids, s.starts)

    def leave(self, segment: Segment, claims: np.ndarray) -> None:
        """The rows of a segment are on disk from now on; `claims`: whose each one is."""
        for cid, n in zip(*(x.tolist() for x in np.unique(claims, return_counts=True))):
            self.away.setdefault(cid, Counter())[segment] = n

    def restore(self, segment: Segment, rows: np.ndarray) -> None:
        rows = rows[np.argsort(rows[:, 3], kind="stable")]
        cids, at = np.unique(rows[:, 3], return_index=True)
        for cid, part in zip(cids.tolist(), np.split(rows, at[1:])):
            left = self.away[cid]
            left[segment] -= len(part)
            if not left[segment]:
                del left[segment]
                if not left:
                    del self.away[cid]
            v = np.empty((len(part), 5), dtype=np.int32)
            q, v[:, 2] = np.divmod(part[:, 0], self._nz)
            v[:, 0], v[:, 1] = np.divmod(q, self._ny)
            v[:, 3:] = part[:, 1:3]
            DictSpaceTable.insert(self, cid, v)


class MemoryManager:
    """Mount with `os.mount("state", memory, ops=("memory",))` before the first reservation; `memory` answers
    {vendor: {"rows", "quota", "on_disk"}}.

    `quota`: rows in RAM per vendor; `quotas`: vendors with another one. `k`: the K of LRU-K. `sector_cells`, `span`:
    a segment holds the rows of a square of that many cells and of that many steps."""

    def __init__(self, os, storage, quota: int, quotas: Optional[dict[int, int]] = None, high: float = 0.8,
                 low: float = 0.6, horizon: int = 900, k: int = 2, sector_cells: int = 64, span: int = 600,
                 near: int = 60) -> None:
        kernel, core = os.kernel, os.space
        if kernel.claims.by_id:
            raise ValueError("the memory manager must be mounted before the first reservation")
        self._os, self._kernel, self._storage = os, kernel, storage
        self.quota, self.quotas = quota, dict(quotas or {})
        self.high, self.low = high, low
        self.horizon, self.near, self._span = horizon, near, span
        g = kernel.grid
        col = np.arange(g.n_voxels) // g.nz
        n_y = -(-g.ny // sector_cells)
        self._sector = (col // g.ny // sector_cells * n_y + col % g.ny // sector_cells).astype(np.int32)
        self._box = (sector_cells * g.sx, sector_cells * g.sy, g.nz * g.sz, n_y)
        self._refs = np.full((int(self._sector[-1]) + 1, k), NEVER, dtype=np.int64)  # last K references, newest first
        self._segments: dict[int, list[Segment]] = defaultdict(list)   # by sector
        self._due: list[tuple[int, int, Segment]] = []
        self._next = 1
        self._order = count()                      # ties in _due
        self._since = np.full(g.n_voxels, NONE, dtype=np.int32)   # cell -> steps somebody looks at, in load_cells
        self._until = np.zeros(g.n_voxels, dtype=np.int32)
        self._stale: set[int] = set()              # sectors whose marks may be too early
        self._recent: dict[Segment, np.ndarray] = {}   # segments read last, oldest first
        self._mounted: set[int] = set()
        self._retry: dict[int, int] = {}           # vendor -> step: nothing cold before that
        self.rows: Counter = Counter()             # vendor -> rows in RAM, as of the last step
        self.stats = Counter()                     # evicted, loaded, writes, reads, over_quota; *_s: seconds
        old = core.table
        self.table = core.table = kernel.space = PagedTable(g, old._static.reshape(g.shape), old._max_conflicts, self)
        self._search, core.earliest_shift = core.earliest_shift, self._earliest_shift
        self._free, core._free_from = core._free_from, self._free_from
        self._admit, core.admit = core.admit, self._admit_or_wait
        self._no_room = False                      # the last request did not fit into its vendor's quota
        kernel.register_module(self)

    def quota_of(self, vendor: int) -> int:
        return self.quotas.get(vendor, self.quota)

    # ---- searches of the space core ------------------------------------------------------------------
    def _earliest_shift(self, w, shift: int, own=()) -> int:
        """The search is right as far as the rows in RAM go. Its answer stands unless a cell has rows on disk before
        the end of the time wanted there; then it goes on with those loaded."""
        while True:
            shift = self._search(w, shift, own)
            if not self.table.touch(w.vids, w.rows[:, 3] + shift, w.rows[:, 4] + shift):
                return shift

    def _free_from(self, cell: tuple, now: int, own) -> int:
        while True:
            shift = self._free(cell, now, own)
            if not self.table.touch(np.array([cell[0]]), now, min(cell[2] + shift, NONE - 1)):
                return shift

    def _admit_or_wait(self, w) -> Optional[tuple]:
        self._no_room = False
        out = self._admit(w)
        if self._no_room and w.wait and len(w.rows) <= self.quota_of(w.call.query.vendor):
            w.claim.request = w.rows               # as asked: a grant moves it again
            return None
        return out

    def refer(self, vids: np.ndarray) -> None:
        """A reference of these cells; several in one step count once."""
        now, refs = self._kernel.now, self._refs
        s = np.unique(self._sector[vids])
        s = s[refs[s, 0] != now]
        refs[s, 1:] = refs[s, :-1]
        refs[s, 0] = now

    # ---- quotas ----------------------------------------------------------------------------------------
    def on_claim_request(self, agent: int, volumes: np.ndarray) -> int:
        """Called by the kernel before it grants a reservation: 0, or the error for a vendor whose rows do not fit
        even after eviction. An emergency is never refused for lack of memory."""
        v, n = self._os.vendors.get(agent, 0), len(volumes)
        if self.rows[v] + n > self.quota_of(v):
            self._count()
            if self.rows[v] + n > self.quota_of(v) and self._kernel.now >= self._retry.get(v, 0):
                self._make_room(v, max(0, int(self.low * self.quota_of(v)) - n))
            a = self._kernel.actors.get(agent)
            if self.rows[v] + n > self.quota_of(v) and not any(
                    c.state is ClaimState.REQUESTED and c.flags & CLAIM_EMERGENCY for c in a.claims.values()):
                self.stats["over_quota"] += 1
                self._no_room = True
                return EAGAIN
        self.rows[v] += n
        return 0

    def _count(self) -> None:
        rows, n, vendors = Counter(), self.table._cnt, self._os.vendors
        for c in self._kernel.claims.by_id.values():
            if c.owner is not self._kernel.kernel_owner:
                rows[vendors.get(c.owner.id, 0)] += n.get(c.id, 0)
        self.rows = rows

    def step(self, now: int) -> None:
        while self._due and self._due[0][0] <= now + self.near:
            s = heapq.heappop(self._due)[2]
            if s.here.any():
                if s.t0 <= now + self.near:
                    self._load(s, s.starts <= now + 2 * self.near)
                if s.here.any():
                    self._note_due(s)
        for sector in self._stale:
            first = self.table.first
            first[self._sector == sector] = NONE
            for s in self._segments[sector]:
                np.minimum.at(first, s.vids[s.here], s.starts[s.here])
        self._stale.clear()
        self._count()
        for v, n in list(self.rows.items()):
            if n > self.high * self.quota_of(v) and now >= self._retry.get(v, 0):
                self._make_room(v, int(self.low * self.quota_of(v)))

    def _make_room(self, v: int, target: int) -> None:
        if not self.evict(v, target):
            self._retry[v] = self._kernel.now + self.near

    # ---- eviction --------------------------------------------------------------------------------------
    def evict(self, vendor: int, target: int) -> int:
        """Writes cold rows of the vendor to disk until `target` are left. Returns how many went."""
        if self._storage is None:
            return 0
        start = perf_counter()
        k, now = self._kernel, self._kernel.now
        vendors = self._os.vendors
        rows = self.table.rows_of([c.id for c in k.claims.by_id.values() if c.owner is not k.kernel_owner
                                   and vendors.get(c.owner.id, 0) == vendor and not c.special()], now + 2 * self.near)
        n = min(self.rows[vendor] - target, len(rows))
        if n <= 0:
            return 0
        t0, sector = rows[:, 1].astype(np.int64), self._sector[rows[:, 0]]
        far = t0 >= now + self.horizon
        refs = self._refs[sector]
        order = np.lexsort((np.where(far, 0, refs[:, 0]), np.where(far, -t0, refs[:, -1]), ~far))[:n]
        rows, sector = rows[order], sector[order]
        key = sector.astype(np.int64) * (1 << 32) + rows[:, 1] // self._span
        order = np.argsort(key, kind="stable")
        rows, sector, key = rows[order], sector[order], key[order]
        segments = [self._write(vendor, int(self._sector[part[0, 0]]), part)
                    for part in np.split(rows, np.flatnonzero(np.diff(key)) + 1)]
        self.table.evict(rows, segments)
        self.rows[vendor] -= n
        self.stats["evicted"] += n
        self.stats["evict_s"] += perf_counter() - start
        return n

    def _write(self, vendor: int, sector: int, rows: np.ndarray) -> Segment:
        if vendor not in self._mounted:
            self._store("mount", vendor, {})
            self._mounted.add(vendor)
        sx, sy, z, n_y = self._box
        ix, iy = divmod(sector, n_y)
        name = f"/vendor/{vendor}/evicted/{self._next}"
        self._store("write", vendor, {
            "name": name, "type": "evicted", "data": rows.tobytes(), "t0": int(rows[:, 1].min()),
            "t1": int(rows[:, 2].max()), "region": (ix * sx, iy * sy, 0.0, (ix + 1) * sx, (iy + 1) * sy, z)})
        self._next += 1
        s = Segment(name, sector, rows)
        self.table.leave(s, rows[:, 3])
        self._note_due(s)
        self._segments[sector].append(s)
        self.stats["writes"] += 1
        return s

    def _note_due(self, s: Segment) -> None:
        heapq.heappush(self._due, (s.t0, next(self._order), s))

    def _store(self, op: str, vendor: int, args: dict):
        r = self._storage.execute(Query("storage", op, args, vendor=vendor), self._kernel.now)
        if r.status:
            raise OSError(-r.status, f"storage {op}: {r.result}")
        return r.result

    # ---- loading ---------------------------------------------------------------------------------------
    def load_cells(self, vids: np.ndarray, since: np.ndarray, until: np.ndarray) -> bool:
        """The rows of these cells that are taken in the steps [since, until), one range for each cell."""
        np.minimum.at(self._since, vids, since)
        np.maximum.at(self._until, vids, until)
        first, last, found = int(since.min()), int(until.max()), False
        for sector in np.unique(self._sector[vids]).tolist():
            for s in list(self._segments[sector]):
                if s.t0 < last and s.t1 > first:
                    found |= self._load(s, (s.starts < self._until[s.vids]) & (s.ends > self._since[s.vids]))
        self._since[vids], self._until[vids] = NONE, 0
        return found

    def load_claim(self, claim_id: int, segments: list[Segment]) -> None:
        for s in segments:
            self._load(s, self._read(s)[:, 3] == claim_id)

    def _load(self, s: Segment, pick: np.ndarray) -> bool:
        pick = pick & s.here
        if not pick.any():
            return False
        start = perf_counter()
        rows = self._read(s)[pick]
        s.here &= ~pick
        self._stale.add(s.sector)
        if s.here.any():
            s.t0 = int(s.starts[s.here].min())
        else:
            self._segments[s.sector].remove(s)
            self._store("delete", 0, {"name": s.name})
            del self._recent[s]
        self.table.restore(s, rows)
        self.stats["loaded"] += len(rows)
        self.stats["load_s"] += perf_counter() - start
        return True

    def _read(self, s: Segment) -> np.ndarray:
        """The rows of a segment as they were written. The last few that were read are kept."""
        rows = self._recent.pop(s, None)
        if rows is None:
            data = base64.b64decode(self._store("retrieve", 0, {"name": s.name})["data_b64"])
            rows = np.frombuffer(data, dtype=np.int32).reshape(-1, 4)
            self.stats["reads"] += 1
            if len(self._recent) >= RECENT:
                del self._recent[next(iter(self._recent))]
        self._recent[s] = rows
        return rows

    # ---- the module ------------------------------------------------------------------------------------
    def usage(self) -> dict:
        self._count()
        on_disk, vendors, by_id = Counter(), self._os.vendors, self._kernel.claims.by_id
        for cid, segments in self.table.away.items():
            on_disk[vendors.get(by_id[cid].owner.id, 0)] += sum(segments.values())
        return {v: {"rows": self.rows[v], "quota": self.quota_of(v), "on_disk": on_disk[v]}
                for v in sorted(self.rows.keys() | on_disk.keys())}

    def execute(self, query: Query, now: int) -> Response:
        return Response(0, self.usage()) if query.op == "memory" else Response(-ENOSYS)
