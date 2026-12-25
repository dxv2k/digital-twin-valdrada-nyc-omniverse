"""Which queued claim request is decided next (spec section 7)."""
from __future__ import annotations

import heapq
from collections import deque
from typing import Callable, Iterable, Optional

from spatialos.kernel.actors import Actor
from spatialos.kernel.calls import CLAIM_EMERGENCY, ClaimState
from spatialos.kernel.claims import Claim

REQUESTED = ClaimState.REQUESTED


class FcfsScheduler:
    """EMERGENCY requests first (K14), then arrival order."""

    def __init__(self) -> None:
        self._emergency: deque[Claim] = deque()
        self._ordinary: deque[Claim] = deque()
        self._n = 0
        self._seq = 0

    def __len__(self) -> int:
        return self._n

    def add(self, c: Claim) -> None:
        self._seq += 1
        c.seq = self._seq
        self._n += 1
        if c.flags & CLAIM_EMERGENCY:
            self._emergency.append(c)
        else:
            self._enqueue(c)

    def cancel(self, c: Claim) -> None:
        """The request leaves the queue undecided. The caller then changes its state: a deque entry that is
        no longer REQUESTED is skipped."""
        self._n -= 1
        self._unqueue(c)

    def pop(self) -> Optional[Claim]:
        """The next request to decide, removed from the queue; None when it is empty."""
        while self._emergency:
            c = self._emergency.popleft()
            if c.state is REQUESTED:
                self._n -= 1
                return c
        c = self._next()
        if c is not None:
            self._n -= 1
        return c

    def decided(self, a: Actor) -> None:
        """Accounting after one of the actor's requests was decided."""

    def _enqueue(self, c: Claim) -> None:
        self._ordinary.append(c)

    def _unqueue(self, c: Claim) -> None:
        pass

    def _next(self) -> Optional[Claim]:
        while self._ordinary:
            c = self._ordinary.popleft()
            if c.state is REQUESTED:
                return c
        return None


class CounterScheduler(FcfsScheduler):
    """The Linux 0.01 rule: the largest `counter` first, ties by arrival; minus one per decision; when every
    actor with a queued request is at 0, `counter = counter // 2 + priority` for all actors.

    One heap entry `(-counter, seq of the oldest request, uid, actor)` per actor with queued requests. A
    counter only falls between recharges, so an out-of-date entry comes out too early, never too late: it is
    pushed back with the current values.
    """

    def __init__(self, all_actors: Callable[[], Iterable[Actor]]) -> None:
        super().__init__()
        self._all_actors = all_actors
        self._heap: list[tuple] = []

    def _push(self, a: Actor) -> None:
        a.in_heap = True
        heapq.heappush(self._heap, (-a.counter, a.queue[0].seq, a.uid, a))

    def _enqueue(self, c: Claim) -> None:
        a = c.owner
        a.queue.append(c)
        if not a.in_heap:
            self._push(a)

    def _unqueue(self, c: Claim) -> None:
        if not c.flags & CLAIM_EMERGENCY:
            c.owner.queue.remove(c)

    def decided(self, a: Actor) -> None:
        if a.counter > 0:
            a.counter -= 1

    def _next(self) -> Optional[Claim]:
        recharged = False
        while self._heap:
            neg, seq, _, a = heapq.heappop(self._heap)
            a.in_heap = False
            if not a.queue:
                continue
            if -neg != a.counter or seq != a.queue[0].seq:
                self._push(a)
                continue
            if a.counter == 0 and not recharged:     # the largest is 0: all of them are
                self._push(a)
                self._recharge()
                recharged = True                     # once: with priority 0 the counters stay at 0
                continue
            c = a.queue.popleft()
            # The caller calls decided() before the next pop, so the entry pushed here is one too high and
            # is corrected when it comes out.
            if a.queue:
                self._push(a)
            return c
        return None

    def _recharge(self) -> None:
        for a in self._all_actors():
            a.counter = a.counter // 2 + a.priority
        queued = [e[3] for e in self._heap]
        self._heap = []
        for a in queued:
            a.in_heap = False
            if a.queue:
                self._push(a)


def make_scheduler(policy: str, all_actors: Callable[[], Iterable[Actor]]) -> FcfsScheduler:
    if policy == "fcfs":
        return FcfsScheduler()
    if policy == "counter":
        return CounterScheduler(all_actors)
    raise ValueError(f"unknown scheduler {policy!r}: counter or fcfs")
