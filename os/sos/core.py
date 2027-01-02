"""The space core: reservations that wait, around spatialos.kernel.Kernel.

The kernel keeps the reservation table, the failure monitor and the tracks. The core takes the place of its request
queue and of its decision step: a reservation with `wait` that conflicts is not refused but moved to the earliest
start at which the same route is free.
"""
from __future__ import annotations

from typing import Callable, Iterator, Optional

import numpy as np

from spatialos.kernel.calls import CLAIM_EMERGENCY, EV_CLAIM_DECISION, SYS_CLAIM, ActorState, ClaimState
from spatialos.kernel.claims import Claim
from spatialos.kernel.errno import EAGAIN, EBUSY, errname
from spatialos.kernel.kernel import Kernel

from sos.queries import ECANCELED, ETIME, Query, Response
from sos.scheduler import Policy
from sos.shared import SharedMonitor, SharedSpaceTable, level_rows
from sos.syscall import SysCall
from sos.table import SpaceTable

REQUESTED, ACCEPTED, HOLDING = ClaimState.REQUESTED, ClaimState.ACCEPTED, ActorState.HOLDING
NEVER = 1 << 40


class Waiting:
    """A queued reservation. `rows` are the cells as asked; a grant moves all of them by the same shift."""

    __slots__ = ("call", "claim", "rows", "vids", "t0", "t1", "start", "latest", "wait", "earliest",
                 "searched", "bits", "wake", "level", "shared")

    def __init__(self, call: SysCall, claim: Claim, vids: np.ndarray, bits: int) -> None:
        self.call = call
        self.claim = claim
        self.rows = rows = claim.request
        self.vids = vids
        self.t0 = self.start = int(rows[:, 3].min())
        self.t1 = int(rows[:, 4].max())
        self.latest = self.start                   # latest start, absolute step
        self.wait = False
        self.earliest = 0                          # no smaller shift is free, as of step `searched`
        self.searched = -1
        self.bits = bits                           # SpaceTable.bits of its cells
        self.level = None                          # shared-cell mode: which rows may be shared
        self.shared = 0                            # rows granted together with somebody else
        self.wake = 0                              # before this step nothing changes unless a cell is given back

    @property
    def cells(self) -> list[tuple[int, int, int]]:
        """[(cell, t0, t1)] as asked. Made when needed: as tuples they take ten times the memory of the arrays."""
        rows = self.rows
        return list(zip(self.vids.tolist(), rows[:, 3].tolist(), rows[:, 4].tolist()))

    def moved(self, shift: int) -> np.ndarray:
        rows = self.rows.copy()
        rows[:, 3:] += shift
        return rows


class SpaceCore:
    """Stands in for `kernel.scheduler` (add, cancel, len) and `kernel._decide`."""

    def __init__(self, kernel: Kernel, queue: Policy, open_call: Callable[[Query], SysCall],
                 finish: Callable[[SysCall, Response], None], wall: Callable[[], float], max_wait: int,
                 grant_ahead: Optional[int], holders: int = 1) -> None:
        if kernel.claims.by_id:
            raise ValueError("the space core must be set up before the first reservation")
        self.kernel = kernel
        self.queue = queue
        self.max_wait = max_wait
        self.grant_ahead = NEVER if grant_ahead is None else int(grant_ahead)
        self._open, self._finish, self._wall = open_call, finish, wall
        # Called for every decided reservation before its record is written; may add keys to `response.result`.
        self.on_decided: list[Callable[[SysCall, Response], None]] = []
        self.vendors: dict[int, int] = {}          # agent -> vendor, the OS's
        self._by_claim: dict[int, Waiting] = {}
        self._by_call: dict[int, Waiting] = {}
        static = kernel.space._static.reshape(kernel.grid.shape)
        self.sharing = holders > 1                 # sos/shared.py
        if self.sharing:
            if hasattr(queue, "admit"):
                raise ValueError("shared cells do not go together with a policy that grants by itself (rr_slice)")
            self.table = SharedSpaceTable(kernel.grid, static, kernel.params.max_conflicts_reported, holders)
            SharedMonitor(kernel)
        else:
            self.table = SpaceTable(kernel.grid, static, kernel.params.max_conflicts_reported)
        kernel.space = self.table
        self.decided, self.serve_s = 0, 0.0        # reservations decided, and the wall time serve() took
        self._freed = 0                            # blocks given back since the requests were last looked at
        kernel.scheduler = self
        kernel._decide = self.serve

    @property
    def table(self) -> SpaceTable:
        return self._table

    @table.setter
    def table(self, table: SpaceTable) -> None:
        if self.sharing and not isinstance(table, SharedSpaceTable):
            raise ValueError("shared cells need their own table: they do not go together with the memory manager")
        self._table = table

    # ---- requests come in ----------------------------------------------------------------------------
    def reserve(self, query: Query) -> tuple[Optional[SysCall], int, int]:
        """Queues a reservation. args: `volumes` (N, 5); `flags`; `wait`; `start`, the step the caller calls its
        start (default: the first step of the volumes); `latest_start`, absolute, default max_wait steps later.
        Returns (call, claim descriptor, signals), or (None, -errno, signals)."""
        args = query.args
        k = self.kernel
        flags = args.get("flags", 0)
        start, latest = args.get("start"), args.get("latest_start")
        cd, signals = k.syscall(query.agent, SYS_CLAIM, args["volumes"], flags)
        if cd < 0:
            return None, cd, signals
        w = self._by_claim[k.actors.slots[query.agent].cds[cd].id]
        query.vendor = w.call.query.vendor         # the one the agent connected for, by which it was queued
        w.call.query = query
        w.wait = bool(args.get("wait", True)) and not flags & CLAIM_EMERGENCY
        w.start = w.t0 if start is None else start
        if self.sharing and w.wait and args.get("route") is not None:
            level = level_rows(args["route"], w.rows)
            w.level = level if level.any() else None
        w.latest = w.start + self.max_wait if latest is None else latest
        return w.call, cd, signals

    def add(self, c: Claim) -> None:
        call = self._open(Query("space", "reserve", {"volumes": c.request, "flags": c.flags, "wait": False},
                                c.owner.id))
        call.urgent = bool(c.flags & CLAIM_EMERGENCY)
        vids = self.table._vids(c.request)
        w = Waiting(call, c, vids, self.table.bits(vids))
        self._by_claim[c.id] = self._by_call[call.id] = w
        self.queue.add(call)

    def cancel(self, c: Claim) -> None:
        w = self._drop(c)
        self._finish(w.call, Response(-ECANCELED))

    def __len__(self) -> int:
        return len(self.queue)

    def waiting(self) -> Iterator[SysCall]:
        """The queued reservations in order of arrival."""
        return iter(self.queue)

    def waiting_of(self, call: SysCall) -> Waiting:
        return self._by_call[call.id]

    def claim_of(self, rid: int, agent: int) -> Optional[Claim]:
        """The agent's own reservation with that number, if it is still there and not given back."""
        c = self.kernel.claims.by_id.get(rid)
        return c if c is not None and c.owner.id == agent and c.cd >= 0 else None

    def _drop(self, c: Claim) -> Waiting:
        w = self._by_claim.pop(c.id)
        del self._by_call[w.call.id]
        self.queue.remove(w.call)
        return w

    # ---- once per step, inside kernel.tick() ----------------------------------------------------------
    def serve(self) -> tuple[int, int]:
        """One round of the space queue in policy order. Returns (decided, granted)."""
        k = self.kernel
        now = self.table.step = k.now
        clock, times, limit = k._clock, k.decision_times, k.params.claims_per_tick
        admit = getattr(self.queue, "admit", None)
        self._freed |= self.table.freed_bits()
        freed, by_call = self._freed, self._by_call
        decided = granted = 0
        start = t = clock()
        for call in self.queue.round():
            w = by_call[call.id]
            if now < w.wake and not freed & w.bits and admit is None:
                continue
            if decided >= limit or t - start >= k.params.claim_budget_s:
                break
            if call.start_step is None:
                call.start_step, call.start_wall, call.status = now, self._wall(), "running"
            if call.time_limit_steps is not None and now - call.created_step > call.time_limit_steps:
                out = (-ETIME, [], len(w.rows), 0)
            else:
                out = self.admit(w) if admit is None else admit(self, w)
            t_end = clock()
            if out is not None:
                decided += 1
                granted += self._close(w, *out)
                times.append(t_end - t)
            t = t_end
        else:
            self._freed = 0
        self.decided += decided
        self.serve_s += clock() - start
        return decided, granted

    def admit(self, w: Waiting) -> Optional[tuple]:
        """Decides one reservation: (0 or -errno, conflicts, number of cells, shift), or None: it stays queued. On 0
        the cells are in the table."""
        k, c = self.kernel, w.claim
        a, now = c.owner, k.now
        if not w.wait:
            return (*k._decide_one(a, c), 0)
        first = max(0, now - w.t0)                 # nothing starts in the past
        last = w.latest - w.start
        if first > last:
            return -ETIME, [], len(w.rows), 0
        last = min(last, now + k.limits.max_horizon - w.t1, first + self.grant_ahead)
        here = None
        if a.state is HOLDING:                     # in the air: it keeps the cell it hovers in until it starts
            here = next(iter(np.flatnonzero(w.vids == a.obs_vid).tolist()), None)
            last = min(last, first if here is None else self._free_from(
                (a.obs_vid, 0, int(w.rows[here, 4])), now, a.claims))
        shift = first
        if w.searched >= 0 and w.earliest > first and self.table.freed[w.vids].max() < w.searched:
            shift = w.earliest
        if shift <= last:
            shift = self.earliest_shift(w, shift, a.claims)
            w.earliest, w.searched = shift, now
        if shift > last:
            if a.state is not HOLDING:             # `last` of a holding agent grows as others move on
                limit = w.call.time_limit_steps
                w.wake = min(w.t0 + shift - self.grant_ahead, w.t0 + w.latest - w.start + 1,
                             NEVER if limit is None else w.call.created_step + limit + 1)
            return None
        rows = w.moved(shift)
        if here is not None:
            rows[here, 3] = now
        c.request = rows
        if w.level is not None and len(a.claims) == 1:
            return (*self._decide_shared(w), shift)
        return (*k._decide_one(a, c), shift)

    def _decide_shared(self, w: Waiting) -> tuple[int, list, int]:
        """Kernel._decide_one for a reservation whose search has seen to the conflicts."""
        k, c = self.kernel, w.claim
        rows, n = c.request, len(c.request)
        static = self.table._static[w.vids]
        if static.any():
            return -EBUSY, [], n
        if self.table.size() + n > k.limits.nr_intervals:
            k._table_full("space", c.owner.id)
            return -EAGAIN, [], n
        w.shared = self.table.place(c.id, rows, w.level)
        c.t0 = int(rows[:, 3].min())
        c.owner.voxel_seconds += int((rows[:, 4] - rows[:, 3]).sum()) * k.params.tick_s
        return 0, [], n

    def earliest_shift(self, w: Waiting, shift: int, own=()) -> int:
        """The smallest shift >= `shift` at which no cell of `w` meets a stored interval of a claim not in `own`.

        A cell wanted for [r0, r1) and taken for [a, b) excludes exactly the shifts a - r1 < s < b - r0. The
        answer is the first step outside the union of these ranges: no step is tried, none is missed."""
        if self.sharing:
            return self._earliest_shared(w, shift, own)
        get = self.table._tab.get
        taken = []
        vids, t0, t1 = w.vids, w.rows[:, 3], w.rows[:, 4]
        busy = self.table.until[vids] > t0 + shift
        for vid, r0, r1 in zip(vids[busy].tolist(), t0[busy].tolist(), t1[busy].tolist()):
            lst = get(vid)
            if lst is not None:
                for a, b, cid in lst:
                    if b - r0 > shift and cid not in own:
                        taken.append((a - r1, b - r0))
        return self._outside(taken, w, shift)

    def _earliest_shared(self, w, shift: int, own) -> int:
        """In a cell that `w` would share, intervals of others that share it exclude a shift only where there is one in
        every plane; everything else excludes it as usual."""
        tabs = [self.table._tab] + [p._tab for p in self.table.planes]
        vids, t0, t1 = w.vids, w.rows[:, 3], w.rows[:, 4]
        level = getattr(w, "level", None)
        if level is None or len(own) > 1:
            level = np.zeros(len(vids), dtype=bool)
        agent = w.claim.owner.id
        partners: dict[int, frozenset] = {}        # claim -> cells in which it may be joined
        taken = []
        busy = self.table.until[vids] > t0 + shift
        for vid, r0, r1, mine in zip(vids[busy].tolist(), t0[busy].tolist(), t1[busy].tolist(), level[busy].tolist()):
            full = None                            # shifts at which the planes so far are all taken by partners
            for tab in tabs:
                here = []
                for a, b, cid in tab.get(vid, ()):
                    if b - r0 > shift and cid not in own:
                        cells = partners.get(cid)
                        if cells is None:
                            cells = partners[cid] = self._joinable(cid, agent)
                        (here if mine and vid in cells else taken).append((a - r1, b - r0))
                full = here if full is None else [(max(a, x), min(b, y)) for a, b in full for x, y in here
                                                  if max(a, x) + 1 < min(b, y)]
            taken += full
        return self._outside(taken, w, shift)

    def _joinable(self, cid: int, agent: int) -> frozenset:
        c, vendors = self.kernel.claims.by_id[cid], self.vendors
        if c.special() or c.state not in (ACCEPTED, ClaimState.ACTIVATED) \
                or vendors.get(c.owner.id) == vendors.get(agent):
            return frozenset()
        return self.table.level.get(cid, frozenset())

    def _outside(self, taken: list, w, shift: int) -> int:
        """The first step from `shift` on that is in none of the open ranges, nor shut by the weather."""
        for a, b in self._shut_by_weather(w):
            if b > shift:
                taken.append((a, b))
        taken.sort()
        for a, b in taken:
            if a >= shift:
                break
            if b > shift:
                shift = b
        return shift

    def _shut_by_weather(self, w: Waiting) -> list[tuple[int, int]]:
        """Shifts excluded by the weather notices that apply to the caller, as open ranges."""
        out = []
        for n in self.kernel._notices:
            if n.closed_to(w.claim.owner):
                x0, y0, z0, x1, y1, z1 = n.box
                out += [(n.t0 - r1, n.t1 - r0) for ix, iy, iz, r0, r1 in w.rows.tolist()
                        if x0 <= ix < x1 and y0 <= iy < y1 and z0 <= iz < z1]
        return out

    def _free_from(self, cell: tuple, now: int, own) -> int:
        """Largest shift at which the cell (number, _, end as asked) is free from now until its moved end."""
        vid, _, r1 = cell
        return min((a - r1 for a, b, cid in self.table._tab.get(vid, ()) if b > now and cid not in own),
                   default=NEVER)

    def _close(self, w: Waiting, result: int, conflicts: list, n: int, shift: int) -> bool:
        """What Kernel._decide does with a decision, and the answer to the caller."""
        k, c, call = self.kernel, w.claim, w.call
        a = c.owner
        self._drop(c)
        self.queue.decided(call)
        k.log(EV_CLAIM_DECISION, a.id, c.id, {
            "result": result, "flags": c.flags, "n": n, "waited": k.now - c.request_tick, "shift": shift,
            "conflicts": [list(x) for x in conflicts[:4]]})
        if result == 0:
            a.claims_accepted += 1
            end = int(c.request[:, 4].max())
            c.request = None
            k._set_claim_state(c, ACCEPTED, "granted")
            answer = Response(0, {"rid": c.id, "shift": shift, "start": w.start + shift, "end": end})
            if self.sharing:
                answer.result["shared_cells"] = w.shared
        else:
            a.claims_rejected += 1
            k._remove_request(c, errname(result), result)
            answer = Response(result)
        for tell in self.on_decided:
            tell(call, answer)
        self._finish(call, answer)
        return result == 0
