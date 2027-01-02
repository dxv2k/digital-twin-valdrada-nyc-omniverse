"""Context manager (AIOS 3.4): saves a trip that the OS interrupts and restores it.

A trip is interrupted when its agent has to hold (an emergency, a closure, its own call) and when its time slice ends
(sos/policies_slice.py). Two ways of saving it:
  coarse  the goal and the position. Restored by planning again; the old plan is lost.
  fine    the rest of the route from the place where the agent holds, and alternatives in the other cruise layers.
          Restored without planning: the same cells in the same order, all later by one constant.
If the cells of the fine route are not free within `limit` steps, an alternative is taken, then a new plan (coarse).

An agent of the SDK calls `state.restore`. An actor of the PoC plans its way on by itself (RoutePlanner.plan_from);
while it holds, the planner gives it the saved trip instead.

Ops of kind "state", for the agent's own trip:
  context  {}               -> {"goal", "position", "saved_step", "method", "cells"}, -ENOENT without one
  save     {}               saves the trip as if it were interrupted here and now
  restore  {latest_start?}  queues the reservation -> {"rid", "method", "depart", "end", "points"}
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

import numpy as np

from spatialos.kernel.actors import Actor
from spatialos.kernel.calls import ActorState
from spatialos.kernel.errno import EINVAL, ENOENT, ENOSYS
from spatialos.lib.route import Route

from sos.queries import Query, Response
from sos.syscall import SysCall

OPS = ("context", "save", "restore")
EV_SAVE, EV_RESTORE = "context_save", "context_restore"
GONE = (ActorState.FREE, ActorState.DOWN)


class Wanted:
    """A route as SpaceCore.earliest_shift wants to see it."""

    __slots__ = ("rows", "vids", "cells", "claim")

    def __init__(self, table, rows: np.ndarray, claim) -> None:
        self.rows = rows
        self.vids = table._vids(rows)
        self.cells = list(zip(self.vids.tolist(), rows[:, 3].tolist(), rows[:, 4].tolist()))
        self.claim = claim


@dataclass(slots=True)
class _Owner:
    owner: Actor


@dataclass(slots=True, eq=False)
class Context:
    agent: int
    cause: str                                     # "hold" | "slice" | "save"
    step: int
    position: tuple                                # where the agent holds
    goal: tuple
    plan: Route                                    # the route as it was granted
    passed: float                                  # time of the plan at which the trip goes on, in steps
    route: Optional[Route] = None                  # fine: the rest, from `position`; None: a building in the way
    alternatives: list[Route] = field(default_factory=list)
    joins: float = 0.0                             # seconds after the departure of `route` at which the plan goes on


def _near(p: tuple, q: tuple) -> bool:
    return max(abs(a - b) for a, b in zip(p, q)) < 1e-6


def rest_of(plan: Route, position: tuple, left: tuple) -> tuple[list, tuple, float]:
    """(corners of the way on from `position`, the one where it joins the plan, time of the plan there). The plan is
    joined at the point nearest to `left`, where the agent left it."""
    legs = plan._legs
    best = None
    for i, leg in enumerate(legs):
        x, y, z = left[0] - leg.x, left[1] - leg.y, left[2] - leg.z
        s = min(max(x * leg.ux + y * leg.uy + z * leg.uz, 0.0), leg.length)
        d = (leg.ux * s - x) ** 2 + (leg.uy * s - y) ** 2 + (leg.uz * s - z) ** 2
        if best is None or d <= best[0]:           # on a corner: the leg that leaves it
            best = d, i, s
    _, i, s = best
    leg = legs[i]
    joint = (leg.x + leg.ux * s, leg.y + leg.uy * s, leg.z + leg.uz * s)
    # Legs are vertical or horizontal: first over to the column, or to the height of the leg.
    corner = (*joint[:2], position[2]) if leg.uz else (*position[:2], joint[2])
    points = [corner] if _near(corner, position) else [position, corner]
    if not _near(joint, corner):
        points.append(joint)
    joint = points[-1]
    points += [x.end for x in legs[i:] if x.end != joint]
    return points, joint, plan.t_depart + float(leg.times(np.array([s]))[0])


def same_trip(ctx: Context, route: Route, held: np.ndarray) -> dict:
    """AIOS App. D.2 for a reservation: is the restored one that of the saved trip? What is flown is another question
    (sos/managers/bench.py). `route`: the restored one, `held`: what the table holds for it.
    same_cells: every cell the plan had not entered yet, and cells the plan never had only on the way back to it;
    same_order: of two of those cells, the one the plan enters first is not entered later than the other;
    constant_shift: the table holds every cell of the saved route for its saved time plus one number of steps. The
    route asked for is a shifted copy, so this can fail only if a part of it was lost to others or not stored."""
    vids, plan, saved = route._grid.vids, ctx.plan, ctx.route
    t_buf = -int(saved._rel[:, 3].min())
    before = dict(zip(vids(plan._rel).tolist(), (plan._rel[:, 3] + plan.t_depart).tolist()))
    after = dict(zip(vids(route._rel).tolist(), (route._rel[:, 3] + route.t_depart).tolist()))
    joining = set(vids(saved._rel)[saved._rel[:, 3] + t_buf <= ctx.joins].tolist())
    ahead = sorted((t, after.get(v, -1), v) for v, t in before.items() if t + t_buf > ctx.passed)
    order, latest, last, so_far = True, -1, None, -1           # cells with one old time may come in any order
    for old, new, _ in ahead:
        if old != last:
            last, so_far = old, latest
        order = order and new >= so_far
        latest = max(latest, new)
    have: dict[int, list] = {}
    for v, a, b in zip(vids(held).tolist(), held[:, 3].tolist(), held[:, 4].tolist()):
        have.setdefault(v, []).append((a, b))
    shift = route.t_depart - saved.t_depart
    moved = saved.volumes[:, 3:] + shift
    return {"same_cells": all(v in after for _, _, v in ahead) and all(v in before or v in joining for v in after),
            "same_order": order,
            "constant_shift": all(any(x <= a and b <= y for x, y in have.get(v, ()))
                                  for v, (a, b) in zip(vids(saved.volumes).tolist(), moved.tolist())),
            "same_goal": route.end == ctx.goal, "cells": len(ahead),
            # against the plan the trip is late by the stop too: how much the delay differs between its cells
            "delay_min": min((new - old for old, new, _ in ahead), default=0),
            "delay_max": max((new - old for old, new, _ in ahead), default=0)}


def correct(check: dict) -> bool:
    return all(check[k] for k in ("same_cells", "same_order", "constant_shift", "same_goal"))


class ContextManager:
    """Mount with `os.mount("state", contexts, ops=OPS)` before the PoC actors' transport is made. `method`: "fine" or
    "coarse". `on_restored`: called as f(context, method, route, check) for every trip that goes on; `check` is the
    result of `same_trip` for the fine method, else None."""

    def __init__(self, os, method: str = "fine", limit: int = 120) -> None:
        if method not in ("fine", "coarse"):
            raise ValueError(f"method {method!r}: fine or coarse")
        self._os, self._kernel, self._space = os, os.kernel, os.space
        self.method, self.limit = method, limit
        self._trips: dict[int, tuple[Actor, Route]] = {}           # actor uid -> its granted route
        self._saved: dict[int, tuple[Actor, Context]] = {}         # actor uid -> its interrupted trip
        self._at: dict[tuple, int] = {}                            # (position, goal) of a saved trip -> actor uid
        self._offered: dict[int, tuple[str, Route]] = {}           # actor uid -> (method, route it is to ask with)
        self._holds: dict[int, int] = {}                           # actor uid -> its hold that was last seen to
        self._pending: dict[int, tuple[SysCall, Route, str]] = {}  # actor uid -> restore under way
        self.stats: Counter = Counter()                            # saved, fine, alternative, coarse, correct
        self.on_restored: list[Callable[[Context, str, Route, Optional[dict]], None]] = []
        self._space.on_decided.append(self._decided)
        self._plan_from = None
        if os.planner is not None:
            self._plan_from, os.planner.plan_from = os.planner.plan_from, self._way_on

    # ---- trips under way -----------------------------------------------------------------------------
    def _decided(self, call: SysCall, answer: Response) -> None:
        route = call.query.args.get("route")
        a = self._kernel.actors.get(call.query.agent)
        if answer.status or route is None or a is None:
            return
        granted = route.shifted(answer.result["shift"])
        self._trips[a.uid] = a, granted
        saved = self._saved.get(a.uid)
        if saved is None:
            return
        method, offered = self._offered.get(a.uid, ("coarse", None))
        self.forget(a)
        self.restored(saved[1], method if offered is route else "coarse", granted,
                      self._space.table.volumes_of(answer.result["rid"]))

    def set_trip(self, a: Actor, route: Route) -> None:
        """The agent flies this route now."""
        self._trips[a.uid] = a, route

    def trip(self, a: Actor) -> Optional[Route]:
        got = self._trips.get(a.uid)
        return None if got is None else got[1]

    def restored(self, ctx: Context, method: str, route: Route, held: np.ndarray) -> None:
        self.stats[method] += 1
        detail = {"cause": ctx.cause, "method": method, "saved": ctx.step, "depart": route.t_depart}
        check = None
        if method == "fine":
            check = same_trip(ctx, route, held)
            self.stats["correct"] += correct(check)
            detail.update(check)
        for tell in self.on_restored:
            tell(ctx, method, route, check)
        self._kernel.log(EV_RESTORE, ctx.agent, 0, detail)

    def step(self, now: int) -> None:
        """Saves the trip of every agent that began to hold in this step."""
        for uid, a in self._kernel._holding.items():
            if uid in self._trips and self._holds.get(uid) != a.hold_claim.id:      # once for each hold
                self._holds[uid] = a.hold_claim.id
                self._keep(a, self.save(a, "hold", self._hover_point(a)))
        for uid, (a, _) in list(self._trips.items()) if now % 60 == 0 else ():
            if a.state in GONE:
                self.forget(a)
                self._pending.pop(uid, None)
                self._holds.pop(uid, None)
                del self._trips[uid]

    def _hover_point(self, a: Actor) -> tuple:
        """Where a holding agent is to hover: the centre of the highest cell of its hold."""
        rows = self._space.table.volumes_of(a.hold_claim.id)
        grid = self._kernel.grid
        if not len(rows):
            return grid.center(*grid.unvid(a.obs_vid))
        return grid.center(*max(rows[:, :3].tolist(), key=lambda v: v[2]))

    # ---- save ----------------------------------------------------------------------------------------
    def save(self, a: Actor, cause: str, position: tuple, left: Optional[tuple] = None) -> Context:
        """The context of the agent's trip, interrupted at `position`. `left`: the point of its route at which it turned
        off to there, if that is not simply the nearest: a holding place may be closer to a later part of it."""
        plan, planner = self._trips[a.uid][1], self._os.planner
        points, joint, passed = rest_of(plan, position, position if left is None else left)
        ctx = Context(a.id, cause, self._kernel.now, position, plan.end, plan, passed)
        if self.method == "fine" and planner is not None:
            ctx.route = planner.plan_path(points, 0)
            if ctx.route is not None:
                ctx.joins = next((leg.t0 for leg in ctx.route._legs if (leg.x, leg.y, leg.z) == joint), 0.0)
            goal = plan.end
            for iz in planner.layers:
                z = planner.grid.layer_center_z(iz)
                if iz != plan.cruise_iz:
                    other = planner.plan_path([position, (*position[:2], z), (*goal[:2], z), goal], 0)
                    if other is not None:
                        ctx.alternatives.append(other)
        self.stats["saved"] += 1
        self._kernel.log(EV_SAVE, a.id, 0, {"cause": cause, "method": self.method, "position": position,
                                            "goal": ctx.goal, "cells": 0 if ctx.route is None else len(ctx.route._rel),
                                            "alternatives": len(ctx.alternatives)})
        return ctx

    def _keep(self, a: Actor, ctx: Context) -> None:
        self.forget(a)
        self._saved[a.uid] = a, ctx
        self._at[ctx.position, ctx.goal] = a.uid

    def forget(self, a: Actor) -> None:
        got = self._saved.pop(a.uid, None)
        if got is not None:
            self._at.pop((got[1].position, got[1].goal), None)
        self._offered.pop(a.uid, None)

    # ---- restore ---------------------------------------------------------------------------------------
    def choose(self, ctx: Context, a: Actor, depart: int, own: Iterable[int], last: int,
               extra=None) -> Optional[tuple[str, Route]]:
        """The first of: the fine route, the alternatives in order of departure, that is free with a departure from
        `depart` to `last`. None: plan again. `extra(rows, shift) -> shift`: more space that is taken."""
        space, now = self._space, self._kernel.now
        best = None
        for i, route in enumerate([ctx.route, *ctx.alternatives]):
            if route is None:
                continue
            route = route.shifted(depart - route.t_depart)
            w = Wanted(space.table, route.volumes, _Owner(a))
            shift = max(0, now - int(route.volumes[:, 3].min()))
            while True:
                found = space.earliest_shift(w, shift, own)
                shift = found if extra is None else extra(w, found)
                if shift == found:
                    break
            if depart + shift <= last and (best is None or shift < best[0]):
                best = shift, route
                if i == 0:
                    return "fine", route.shifted(shift)
        return None if best is None else ("alternative", best[1].shifted(best[0]))

    def _way_on(self, pos_xyz, dest_xyz, t_depart: int, speed=None, now=None):
        """RoutePlanner.plan_from, for an actor that holds: its saved trip if there is one and it is free."""
        uid = self._at.get((tuple(map(float, pos_xyz)), tuple(map(float, dest_xyz))))
        if uid is not None:
            a, ctx = self._saved[uid]
            route = self._offer(a, ctx, t_depart)
            if route is not None:
                return route
        return self._plan_from(pos_xyz, dest_xyz, t_depart, speed, now)

    def _offer(self, a: Actor, ctx: Context, depart: int) -> Optional[Route]:
        """The route to ask with, for that departure: the space core finds the free shift again."""
        got = self.choose(ctx, a, depart, a.claims, depart + self.limit)
        if got is None:
            self._offered.pop(a.uid, None)
            return None
        route = got[1].shifted(depart - got[1].t_depart)
        self._offered[a.uid] = got[0], route
        return route

    # ---- the module --------------------------------------------------------------------------------------
    def execute(self, query: Query, now: int) -> Optional[Response]:
        a = self._kernel.actors.get(query.agent)
        if query.op not in OPS:
            return Response(-ENOSYS)
        if a is None:
            return Response(-EINVAL)
        if query.op == "restore":
            return self._restore(a, query, now)
        if query.op == "save" and a.uid in self._trips and a.pos is not None and a.uid not in self._saved:
            at = self._hover_point(a) if a.state is ActorState.HOLDING else tuple(map(float, a.pos[:3]))
            self._keep(a, self.save(a, "save", at))
        got = self._saved.get(a.uid)
        if got is None:
            return Response(-ENOENT)
        ctx = got[1]
        return Response(0, {"goal": ctx.goal, "position": ctx.position, "saved_step": ctx.step,
                            "method": "coarse" if ctx.route is None else "fine",
                            "cells": 0 if ctx.route is None else len(ctx.route._rel)})

    def _restore(self, a: Actor, query: Query, now: int) -> Optional[Response]:
        """Asks the space core in the agent's name; its queue and policy decide when."""
        pending = self._pending.get(a.uid)
        if pending is None:
            got = self._saved.get(a.uid)
            if got is None:
                return Response(-ENOENT)
            ctx, planner = got[1], self._os.planner
            depart = now + 1 + planner.t_buf
            route = self._offer(a, ctx, depart) or self._plan_from(ctx.position, ctx.goal, depart, now=now)
            if route is None:
                return Response(-EINVAL, "no way to the goal")
            method = self._offered.get(a.uid, ("coarse",))[0]
            call, error, _ = self._space.reserve(Query("space", "reserve", {
                "volumes": route.volumes, "route": route, "start": depart,
                "latest_start": query.args.get("latest_start")}, a.id))
            if call is None:
                return Response(error)
            self._pending[a.uid] = call, route, method
            return None
        call, route, method = pending
        if not call.finished:
            return None
        del self._pending[a.uid]
        if call.response.status:
            return Response(call.response.status)
        r = call.response.result
        return Response(0, {"rid": r["rid"], "method": method, "depart": r["start"], "end": r["end"],
                            "points": route.points})
