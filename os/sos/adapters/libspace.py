"""Runs the PoC's actors (spatialos/actors, written for spatialos.lib.libspace) on the Spatial OS, unmodified.

As AIOS App. B.5 does with agent frameworks, only the core function is replaced: the claim call. The actor still asks
for one departure and would ask again after a refusal. Here its request waits in the OS's queue instead, and the
route it asked with is moved, in place, to the start it was granted.
"""
from __future__ import annotations

from typing import Any, Optional

from spatialos.kernel.calls import (CLAIM_EMERGENCY, SYS_CHECK, SYS_CLAIM, SYS_CONNECT, SYS_END, SYS_HOLD, SYS_QUERY,
                                    SYS_READ, SYS_RELEASE, SYS_REPORT, SYS_TIME, ActorState, ClaimState)
from spatialos.lib.route import Route, RoutePlanner
from spatialos.lib.transport import Transport

from sos.kernel import SpatialOS
from sos.queries import Query
from sos.syscall import SysCall

# how the PoC's calls are counted in the record of calls
NAMES = {SYS_CHECK: ("space", "check"), SYS_HOLD: ("space", "hold"), SYS_QUERY: ("space", "query"),
         SYS_RELEASE: ("space", "release"), SYS_READ: ("state", "read"), SYS_REPORT: ("state", "report"),
         SYS_TIME: ("state", "time"), SYS_CONNECT: ("access", "connect"), SYS_END: ("access", "end")}
OTHER = ("access", "other")


class LibspaceTransport(Transport):
    """The transport to give to LibSpace. An actor that connects without a parent is a vendor; its children are the
    vendor's agents. `max_delay`: a route starts at most this many steps after the first departure the agent asked
    for."""

    def __init__(self, os: SpatialOS, planner: RoutePlanner, max_delay: int) -> None:
        self.os = os
        self.max_delay = max_delay
        self._last: Optional[Route] = None         # the route planned last: an actor claims right after planning
        self._asked: dict[tuple[int, int], tuple[SysCall, Route]] = {}   # (agent, descriptor) -> undecided request
        self._first: dict[int, int] = {}           # agent -> first departure asked for
        for name in ("plan", "plan_from", "plan_descent"):
            setattr(planner, name, self._noting(getattr(planner, name)))

    def undecided(self, agent: int, cd: int) -> Optional[SysCall]:
        """The agent's request behind that descriptor, as long as the agent has not seen the answer."""
        asked = self._asked.get((agent, cd))
        return None if asked is None else asked[0]

    def _noting(self, plan):
        def noted(*args, **kw):
            self._last = route = plan(*args, **kw)
            return route
        return noted

    def call(self, actor_id: int, nr: int, *args: Any) -> tuple[Any, int]:
        os = self.os
        if nr == SYS_CLAIM:
            return self._claim(actor_id, *args)
        if nr == SYS_QUERY:
            asked = self._asked.get((actor_id, args[0]))
            if asked is not None:
                if not asked[0].finished:          # still queued: what the kernel would say, without its look-up
                    os.log.count("space", "query")
                    _, sig = os.kernel.syscall(actor_id, SYS_TIME)
                    w = os.space.waiting_of(asked[0])
                    return {"state": ClaimState.REQUESTED, "owner": actor_id, "n_volumes": len(w.vids), "t0": w.t0,
                            "t1": w.t1, "flags": w.claim.flags}, sig
                self._settle(actor_id, args[0], *asked)
        elif nr == SYS_RELEASE:
            self._asked.pop((actor_id, args[0]), None)
        os.log.count(*NAMES.get(nr, OTHER))
        res, sig = os.kernel.syscall(actor_id, nr, *args)
        if nr == SYS_CONNECT and res > 0:
            os._started(res, os.vendors.get(actor_id, 0))
            self._first.pop(res, None)
        return res, sig

    def _claim(self, agent: int, target, flags: int = 0) -> tuple[int, int]:
        """The claim call: a reservation that waits, if it is for the route the agent planned just now."""
        os, route = self.os, self._last
        q = Query("space", "reserve", {"volumes": target, "flags": flags, "wait": False}, agent)
        known = route is not None and route.volumes is target and not flags & CLAIM_EMERGENCY
        if known:
            start = route.t_depart
            airborne = os.kernel.actor_state(agent) is ActorState.HOLDING
            first = start if airborne else self._first.setdefault(agent, start)
            q.args.update(wait=True, route=route, start=start, latest_start=first + self.max_delay)
        refused = os.refuse(q)
        if refused:
            return refused, 0
        call, cd, sig = os.space.reserve(q)
        if cd >= 0:
            self._asked.pop((agent, cd), None)
            if known:
                self._asked[agent, cd] = call, route
        return cd, sig

    def _settle(self, agent: int, cd: int, call: SysCall, route: Route) -> None:
        """Before the agent sees that its request was granted, its route gets the granted start."""
        del self._asked[agent, cd]
        if call.response.status == 0 and call.response.result["shift"]:
            moved = route.shifted(call.response.result["shift"], self.os.now)
            for name in Route.__slots__:
                setattr(route, name, getattr(moved, name))
