"""Round Robin on contested space (policy "rr_slice"): a grant is a time slice (AIOS 3.3, 3.4).

A route that other queued reservations want cells of is granted whole, as always, and together with it an exit: the
way to a holding place and the holding place itself, which nobody else can reserve. Every `slice_steps` steps, if a
queued reservation could start earlier without the rest of the route, the trip is preempted:
  1. The context manager saves it and reserves the saved route again at the earliest later time that leaves room for
     the one that waits. The agent flies to its holding place; its old reservation still stands.
  2. Once it is reported there, out of every shared cell, the old reservation is given back and the other one is served.
  3. At its time the agent flies on: the same cells in the same order, later by one constant.
Without a free holding place, or if the saved route finds no time, nothing is preempted and the agent goes on. If nobody
waits, the slice is renewed. So a preempted UAV always has its holding place and its way on.

Settings (`--set os.<name>=...`): slice_steps 30, slice_hold_steps 120 (how long a holding place is reserved).

The order to an agent: its Route object is changed in place (the PoC's actors fly that object), and SIG_SLOT is sent;
`result["slice"]` of the grant has the first exit, and `state.slice` the present one.
"""
from __future__ import annotations

import copy
from collections import Counter
from dataclasses import dataclass
from itertools import islice
from math import ceil, dist
from typing import Iterator, Optional

import numpy as np

from spatialos.kernel.actors import Actor
from spatialos.kernel.calls import ActorState, ClaimState
from spatialos.kernel.claims import Claim, Everything
from spatialos.kernel.errno import ENOENT, ENOSYS
from spatialos.kernel.signals import SIG_SLOT
from spatialos.lib.route import _CLIMB, _DECIDE_TICKS, _SHIFT, Route, _Leg

from sos.managers.context import GONE, OPS, Context, ContextManager
from sos.queries import Query, Response
from sos.scheduler import RoundRobinPolicy, register_policy
from sos.syscall import SysCall

ACCEPTED, ACTIVATED = ClaimState.ACCEPTED, ClaimState.ACTIVATED
FLYING = (ActorState.FLYING, ActorState.COMMITTED)
EV_SLICE = "slice"
ASKED = 8                                          # searches for waiting reservations at the end of a slice
LOOKED_AT = 64                                     # waiting reservations a holding place should not be in the way of
ON_PLAN_M = 20.0                                   # farther from its plan than this, an agent keeps its route


@dataclass(slots=True, eq=False)
class Exit:
    """The way out of a route: where it leaves it and the holding place."""

    step: int                                      # the decision falls in this step
    point: tuple                                   # of the route, where it turns off
    place: tuple
    legs: tuple                                    # from the departure to the holding place
    arrive: int                                    # first step at which the agent hovers there
    rows: np.ndarray                               # the way there and the holding place


@dataclass(slots=True, eq=False)
class Slice:
    actor: Actor
    claim: Claim                                   # of the whole route
    route: Route                                   # the route as granted
    flown: Route                                   # the object the agent flies
    exit: Optional[Exit]
    hold: Optional[Claim]                          # the exit's reservation; later also that of the way on
    end: int                                       # step at which the slice ends
    ctx: Optional[Context] = None                  # set: preempted, on its way to the holding place
    onward: Optional[Route] = None
    next: Optional[SysCall] = None                 # who waits


def after(taken: dict[int, list], cells: list, shift: int) -> int:
    """The smallest shift >= `shift` of `cells` [(cell, first step, last step)] that keeps clear of `taken`."""
    for lo, hi in sorted((a - r1, b - r0) for vid, r0, r1 in cells for a, b in taken.get(vid, ())):
        if lo < shift < hi:
            shift = hi
    return shift


class SliceRoundRobin(RoundRobinPolicy):
    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self._os = None
        self._slices: dict[int, Slice] = {}        # actor uid ->
        self.stats: Counter = Counter()

    def attach(self, os) -> None:
        """Called by the OS for the policy of its space queue."""
        own = os.cfg["os"]
        self.steps, self.hold_steps = int(own.get("slice_steps", 30)), int(own.get("slice_hold_steps", 120))
        self._os, self._kernel, self._space = os, os.kernel, os.space
        self._cells = np.zeros(os.kernel.grid.n_voxels, dtype=bool)
        self.contexts = ContextManager(os)
        os.space.on_decided.append(self._tell)
        os.mount("state", self.contexts, ops=OPS)
        os.mount("state", self, ops=("slice",))

    # ---- one round -----------------------------------------------------------------------------------
    def round(self) -> Iterator[SysCall]:
        first = []
        if self._os is not None:
            for s in list(self._slices.values()):
                call = self._look_after(s)
                if call is not None and call.id in self._calls:
                    first.append(call)
        yield from first
        for call in super().round():
            if call not in first:
                yield call

    def admit(self, core, w) -> Optional[tuple]:
        out = core.admit(w)
        route = w.call.query.args.get("route")
        if out is None or out[0] or route is None or self._os.planner is None:
            return out
        a = w.claim.owner
        if self._contested(w):
            granted = route.shifted(out[3])
            s = Slice(a, w.claim, granted, route, None, None, granted.t_depart + self.steps)
            self._reserve_exit(s)
            if s.exit is not None:
                self._slices[a.uid] = s
        return out

    def _tell(self, call: SysCall, answer: Response) -> None:
        if answer.status == 0:
            a = self._kernel.actors.get(call.query.agent)
            s = None if a is None else self._slices.get(a.uid)
            if s is not None and s.claim.id == answer.result["rid"]:
                answer.result["slice"] = {"ends": s.exit.step, "place": s.exit.place}

    def _contested(self, w) -> bool:
        mine = w.vids
        return any(x is not w and np.isin(x.vids, mine).any() for x in map(self._space.waiting_of, self))

    # ---- the life of a slice -------------------------------------------------------------------------
    def _look_after(self, s: Slice) -> Optional[SysCall]:
        """One step. Returns the reservation whose turn has come because this agent is out of its way."""
        a, now = s.actor, self._kernel.now
        by_id = self._kernel.claims.by_id
        if a.state not in FLYING or s.hold is not None and s.hold.id not in by_id:
            self._drop(s)
            return None
        if s.ctx is not None:
            return self._reported_out(s) if now >= s.exit.arrive and not a.irregular else None
        if s.claim.id not in by_id or a.irregular:
            self._drop(s)
            return None
        if s.exit is None:                         # no holding place was free: tried again one slice later
            if now >= s.end:
                self._renew(s)
        elif now >= s.exit.step:
            if now > s.exit.step or not self._preempt(s):
                self._renew(s)
        return None

    def _drop(self, s: Slice) -> None:
        """The agent ended, holds, or is not where it should be: the failure monitor and hold() take over."""
        if self._slices.get(s.actor.uid) is s:
            del self._slices[s.actor.uid]
        if s.ctx is not None:                      # its way on stays reserved for as long as the agent wants it
            self.stats["broken_off"] += 1
        else:
            self._give_back_exit(s)

    def _give_back_exit(self, s: Slice) -> None:
        k, c = self._kernel, s.hold
        if c is not None and c.id in k.claims.by_id:
            if c.state is ACCEPTED:
                k.end_and_clear(c, "slice")
            elif c.state is ACTIVATED:             # the agent is in it: what is valid now runs out
                k.space.remove_from(c.id, k.now + 1)
            # NONCONFORMING or CONTINGENT: the agent is somewhere near, and only the failure monitor frees it
        s.hold = s.exit = None

    def _renew(self, s: Slice) -> None:
        self._give_back_exit(s)
        s.end = self._kernel.now + self.steps
        if self._exit_leg(s) is None:              # nearly there: it keeps the rest
            del self._slices[s.actor.uid]
            return
        self.stats["renewed"] += 1
        self._reserve_exit(s)

    # ---- the exit ------------------------------------------------------------------------------------
    def _exit_leg(self, s: Slice) -> Optional[tuple[int, float]]:
        """(leg, arc position) of the first point of the cruise at which an agent that starts to brake when the slice
        ends can stand still."""
        route = s.route
        u = float(s.end + _DECIDE_TICKS - route.t_depart)
        for i, leg in enumerate(route._legs):
            if leg.uz or u >= leg.t0 + leg.dur - leg.ta:
                continue
            at, v = leg.arc(max(u - leg.t0, 0.0))
            at += v * v / (2.0 * leg.a)
            if at > 0.0:
                return i, min(at, leg.length)
            u = float(ceil(leg.t0 + leg.ta))       # the slice ends in the climb: from the first full speed on
            if u < leg.t0 + leg.dur - leg.ta:
                at, v = leg.arc(u - leg.t0)
                return i, at + v * v / (2.0 * leg.a)
        return None

    def _reserve_exit(self, s: Slice) -> None:
        """Finds and reserves a free holding place at the end of the slice: on the route itself, or straight above or
        below it, two layers at a time."""
        k, route, planner = self._kernel, s.route, self._os.planner
        found = self._exit_leg(s)
        if found is None:
            return
        i, at = found
        leg = route._legs[i]
        point = (leg.x + leg.ux * at, leg.y + leg.uy * at, leg.z)
        brake = _Leg(leg.phase, leg.t0, (leg.x, leg.y, leg.z), point, leg.v_max, leg.a)
        # the last whole step before it brakes, less the steps an order needs to reach it
        step = route.t_depart + int(brake.t0 + brake.dur - brake.ta + 1e-6) - _DECIDE_TICKS
        waiting = [self._space.waiting_of(c).vids for c in islice(self, LOOKED_AT)]
        wanted = np.concatenate(waiting) if waiting else np.empty(0, dtype=np.int64)
        best = None
        for n in range(planner.grid.nz // 2):
            for dz in (2 * n * planner.grid.sz, -2 * n * planner.grid.sz)[:n + 1]:
                place = (*point[:2], point[2] + dz)
                if not 0.0 < place[2] < planner.grid.size_m[2]:
                    continue
                legs = [*route._legs[:i], brake]
                if n:
                    planner._extend(legs, point, [place])
                    legs[-1].phase = _SHIFT
                x = self._exit_rows(route, tuple(legs), point, place, step)
                if x is None or k.space.conflicts(x.rows, s.actor.claims):
                    continue
                in_the_way = int(np.isin(wanted, k.grid.vid(*k.grid.voxel_of(*place))).sum())
                if best is None or in_the_way < best[0]:
                    best = in_the_way, x
            if best is not None and best[0] == 0:
                break
        c = None if best is None else k.claims.alloc(s.actor, 0)
        if c is not None:
            x = best[1]
            c.t0 = int(x.rows[:, 3].min())
            k._set_claim_state(c, ACCEPTED, "slice")
            k.space.take(c.id, x.rows, Everything())   # what the route has already stays the route's
            s.exit, s.hold = x, c
            self.stats["slices"] += 1
            return
        self.stats["no_holding_place"] += 1

    def _exit_rows(self, route: Route, legs: tuple, point: tuple, place: tuple, step: int) -> Optional[Exit]:
        """The cells of the way out from `step` on, and those of the holding place from the arrival on; None if a
        building is in the way."""
        planner = self._os.planner
        out = legs[-1].t0 + legs[-1].dur
        tube = planner._tube(legs, route.start, True, free=True, since=float(step - route.t_depart))
        if tube is None:
            return None
        way = planner._route(legs, tube, route.t_depart, route.cruise_iz, route.start, place, self._kernel.now)
        ix, iy, iz, _, _ = planner._column_voxels(_Leg(_SHIFT, 0.0, place, place, planner.column_speed,
                                                       planner.accel), 0.0, 0)
        if planner.static[ix, iy, iz].any():
            return None
        arrive = route.t_depart + ceil(out)
        stay = np.empty((len(ix), 5), dtype=np.int32)
        stay[:, 0], stay[:, 1], stay[:, 2] = ix, iy, iz
        stay[:, 3], stay[:, 4] = arrive - planner.t_buf, arrive + self.hold_steps
        return Exit(step, point, place, legs, arrive, np.concatenate([way.volumes, stay]))

    # ---- preemption ----------------------------------------------------------------------------------
    def _preempt(self, s: Slice) -> bool:
        """The slice is over. If somebody waits for the rest of the route and there is time for both, the agent is sent
        to its holding place with its way on reserved."""
        k, space, a, x, now = self._kernel, self._space, s.actor, s.exit, self._kernel.now
        if a.pos is None or dist(a.pos[:3], s.route.state_at(now)[:3]) > ON_PLAN_M:
            self.stats["off_plan"] += 1
            return False
        out = x.arrive + 1                         # the step in which it can be reported there
        mine = k.space.volumes_of(s.claim.id)
        mine = k.grid.vids(mine[mine[:, 4] > out])
        place: dict[int, list] = {}                # the table shows only what of the exit is not the route's as well
        for vid, r0, r1 in zip(k.grid.vids(x.rows).tolist(), x.rows[:, 3].tolist(), x.rows[:, 4].tolist()):
            place.setdefault(vid, []).append((r0, r1))
        ctx, tried = None, 0
        self._cells[mine] = True
        try:
            for call in self._order(list(self)):
                w = space.waiting_of(call)
                b = w.claim.owner
                shared = w.rows[self._cells[w.vids], 3]
                if not len(shared) or b is a or b.state is ActorState.HOLDING or call.urgent:
                    continue
                shift = max(now - w.t0, 0, out - int(shared.min()))
                last = min(w.latest - w.start, now + k.limits.max_horizon - w.t1)
                own = {*b.claims, s.claim.id}
                while True:
                    shift = space.earliest_shift(w, shift, own)
                    later = after(place, w.cells, shift)
                    if later == shift:
                        break
                    shift = later
                if shift <= last and not (w.searched >= 0 and w.earliest <= shift):
                    if ctx is None:
                        ctx = self.contexts.save(a, "slice", x.place, x.point)
                    onward = self._way_on(s, ctx, w, shift)
                    if onward is not None:
                        self._send_out(s, ctx, onward, call)
                        return True
                tried += 1
                if tried == ASKED:
                    break
        finally:
            self._cells[mine] = False
        self.stats["nobody_gains" if ctx is None else "no_way_on"] += 1
        return False

    def _way_on(self, s: Slice, ctx: Context, w, shift: int) -> Optional[tuple[str, Route]]:
        """The saved trip at the earliest time that leaves room for reservation `w` moved by `shift`."""
        theirs: dict[int, list] = {}
        for vid, r0, r1 in w.cells:
            theirs.setdefault(vid, []).append((r0 + shift, r1 + shift))
        arrive = s.exit.arrive
        return self.contexts.choose(ctx, s.actor, arrive + 1, s.actor.claims,
                                    arrive + self.hold_steps - self._os.planner.t_buf - 1,
                                    lambda mine, at: after(theirs, mine.cells, at))

    def _send_out(self, s: Slice, ctx: Context, onward: tuple[str, Route], call: SysCall) -> None:
        k, x = self._kernel, s.exit
        method, way = onward
        rows = way.volumes
        k.space.take(s.hold.id, rows, Everything())
        x.rows = np.concatenate([x.rows, rows])
        s.ctx, s.onward, s.next = ctx, way, call
        # one route: out, stay, on
        place = x.place
        stay = _Leg(x.legs[-1].phase, x.legs[-1].t0 + x.legs[-1].dur, place, place, 1.0, 1.0)
        t0 = s.route.t_depart
        stay.dur = way.t_depart - t0 - stay.t0
        on = [copy.copy(leg) for leg in way._legs]
        for leg in on:
            leg.t0 += way.t_depart - t0
            if leg.phase == _CLIMB:                # it does not leave a pad
                leg.phase = _SHIFT
        rel = x.rows.copy()
        rel[:, 3:] -= t0
        new = Route(s.route._grid, (*x.legs, stay, *on), rel, t0, way.cruise_iz, s.route.start, way.end,
                    on[-1].t0 + on[-1].dur, None)
        for name in Route.__slots__:
            setattr(s.flown, name, getattr(new, name))
        s.actor.signals |= 1 << SIG_SLOT
        self.stats["preempted"] += 1
        self.stats["preempted_" + method] += 1
        k.log(EV_SLICE, s.actor.id, s.claim.id, {
            "do": "preempt", "method": method, "place": place, "arrive": x.arrive, "depart": way.t_depart,
            "for": call.query.agent, "detour_m": 2 * abs(place[2] - s.route.state_at(k.now)[2])})

    def _reported_out(self, s: Slice) -> Optional[SysCall]:
        """Preempted and on its way out. Once it is reported in the holding place its old reservation ends."""
        k, a, x = self._kernel, s.actor, s.exit
        if a.last_seen != k.now or a.pos is None or dist(a.pos[:3], x.place) > self._os.planner.r_buf / 2:
            return None
        old, new = s.claim, s.hold
        if old.id in k.claims.by_id:
            new.cd, old.cd = old.cd, -1            # the agent's descriptor is now that of the new reservation
            if new.cd >= 0:
                a.cds[new.cd] = new
            k.end_and_clear(old, "slice_end")
        k.space.take(new.id, x.rows[x.rows[:, 4] > k.now], Everything())       # what the old one had of it
        self.contexts.set_trip(a, s.onward)
        self.contexts.restored(s.ctx, "fine" if s.onward._rel is s.ctx.route._rel else "alternative", s.onward,
                               k.space.volumes_of(new.id))
        del self._slices[a.uid]
        k.log(EV_SLICE, a.id, new.id, {"do": "out", "old": old.id, "next": s.next.query.agent})
        again = Slice(a, new, s.onward, s.flown, None, None, s.onward.t_depart + self.steps)
        if self._exit_leg(again) is not None:
            self._slices[a.uid] = again
        return s.next

    # ---- what an agent may ask -------------------------------------------------------------------------
    def execute(self, query: Query, now: int) -> Response:
        """state.slice: {"state": "slice" | "out" , "place", "arrive", "depart"}; -ENOENT: it keeps its whole route."""
        if query.op != "slice":
            return Response(-ENOSYS)
        a = self._kernel.actors.get(query.agent)
        s = None if a is None or a.state in GONE else self._slices.get(a.uid)
        if s is None or s.exit is None:
            return Response(-ENOENT)
        return Response(0, {"state": "slice" if s.ctx is None else "out", "ends": s.exit.step, "place": s.exit.place,
                            "arrive": s.exit.arrive, "depart": None if s.onward is None else s.onward.t_depart,
                            "points": None if s.onward is None else s.onward.points,
                            "rid": (s.claim if s.ctx is None else s.hold).id})


register_policy("rr_slice", SliceRoundRobin)
