"""The scheduler: one queue per module, all served by the same policy (AIOS 3.3).

A policy orders the calls of one queue. Once per step the module asks for a `round()`: every queued call, in the
order in which they are to be served. A call that cannot be served yet stays queued and comes again next step.
"""
from __future__ import annotations

import heapq
from collections import deque
from importlib import import_module
from typing import Callable, Iterator

from sos.queries import KINDS
from sos.syscall import SysCall


class Policy:
    """First in, first out. Urgent calls come first in every policy.

    A subclass overrides `_order`, and `decided` if it keeps accounts. It may define `admit(core, w)` to replace
    `SpaceCore.admit` for the space queue.
    """

    def __init__(self, account: str = "agent", priority: int = 15, counter: int = 15) -> None:
        if account not in ("agent", "vendor"):
            raise ValueError(f"account {account!r}: agent or vendor")
        self._by_vendor = account == "vendor"
        self._calls: dict[int, SysCall] = {}       # by call id: in order of arrival
        self._priority, self._counter = priority, counter

    def __len__(self) -> int:
        return len(self._calls)

    def __iter__(self) -> Iterator[SysCall]:
        return iter(self._calls.values())

    def account(self, call: SysCall) -> int:
        return call.query.vendor if self._by_vendor else call.query.agent

    def add(self, call: SysCall) -> None:
        self._calls[call.id] = call

    def remove(self, call: SysCall) -> None:
        del self._calls[call.id]

    def round(self) -> Iterator[SysCall]:
        """Every call queued now, once. Calls removed while the round runs are left out."""
        queued = self._calls
        urgent, rest = [], []
        for c in queued.values():
            (urgent if c.urgent else rest).append(c)
        for order in (urgent, self._order(rest)):
            for c in order:
                if c.id in queued:
                    yield c

    def _order(self, calls: list[SysCall]):
        return calls

    def decided(self, call: SysCall) -> None:
        """The call was answered (granted or refused)."""

    def agent_started(self, agent: int) -> None:
        """Agent numbers are used again: a new agent does not take over the account of the last one."""


class CounterPolicy(Policy):
    """spatialos.kernel.scheduler.CounterScheduler (Linux 0.01): the largest counter first, ties by arrival;
    minus one per decision; when every account with a queued call is at 0, counter = counter // 2 + priority for
    all. A call that stays queued costs nothing."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self._accounts: dict[int, list[int]] = {}  # account -> [counter, priority]

    def _of(self, account: int) -> list[int]:
        a = self._accounts.get(account)
        if a is None:
            a = self._accounts[account] = [self._counter, self._priority]
        return a

    def set_priority(self, account: int, priority: int) -> None:
        self._of(account)[1] = priority

    def agent_started(self, agent: int) -> None:
        if not self._by_vendor:
            self._accounts[agent] = [self._counter, self._priority]

    def decided(self, call: SysCall) -> None:
        a = self._of(self.account(call))
        if a[0] > 0:
            a[0] -= 1

    def _order(self, calls):
        mine: dict[int, deque] = {}
        for c in calls:
            mine.setdefault(self.account(c), deque()).append(c)
        heap = [(-self._of(k)[0], q[0].id, k) for k, q in mine.items()]
        heapq.heapify(heap)
        recharged = False
        while heap:
            if heap[0][0] == 0 and not recharged:
                for a in self._accounts.values():
                    a[0] = a[0] // 2 + a[1]
                heap = [(-self._of(k)[0], first, k) for _, first, k in heap]
                heapq.heapify(heap)
                recharged = True                   # once until somebody has a count: all priorities may be 0
                continue
            count, _, k = heapq.heappop(heap)
            recharged = recharged and count == 0
            q = mine[k]
            yield q.popleft()
            if q:
                heapq.heappush(heap, (-self._of(k)[0], q[0].id, k))


class RoundRobinPolicy(Policy):
    """At most one call per account and turn (AIOS 3.3). Who was decided last is last in the next turn, also when
    the step ended before everybody had his."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self._ring: dict[int, None] = {}

    def add(self, call: SysCall) -> None:
        super().add(call)
        self._ring.setdefault(self.account(call))

    def decided(self, call: SysCall) -> None:
        k = self.account(call)
        if k in self._ring:
            del self._ring[k]
            self._ring[k] = None

    def _order(self, calls):
        mine: dict[int, deque] = {}
        for c in calls:
            mine.setdefault(self.account(c), deque()).append(c)
        self._ring = {k: None for k in self._ring if k in mine}
        ring = list(self._ring)
        while ring:
            for k in ring:
                yield mine[k].popleft()
            ring = [k for k in ring if mine[k]]


POLICIES: dict[str, Callable[..., Policy]] = {"fifo": Policy, "counter": CounterPolicy, "rr": RoundRobinPolicy}
LATER = {"rr_slice": "sos.policies_slice"}         # modules that call register_policy() when they are imported


def register_policy(name: str, make: Callable[..., Policy]) -> None:
    POLICIES[name] = make


def make_policy(name: str, **kw) -> Policy:
    if name not in POLICIES and name in LATER:
        import_module(LATER[name])
    if name not in POLICIES:
        raise ValueError(f"unknown policy {name!r}: {', '.join({**POLICIES, **LATER})}")
    return POLICIES[name](**kw)


class Scheduler:
    """All queues, one per module."""

    def __init__(self, policy: str, **kw) -> None:
        self.policy = policy
        self.queues: dict[str, Policy] = {kind: make_policy(policy, **kw) for kind in KINDS}

    def agent_started(self, agent: int) -> None:
        for q in self.queues.values():
            q.agent_started(agent)
