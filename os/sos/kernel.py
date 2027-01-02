"""The Spatial OS kernel: takes system calls, queues each for its module, serves the queues once per step."""
from __future__ import annotations

import logging
from itertools import count
from operator import index
from typing import Any, Callable, Optional

import numpy as np

from spatialos.config import grid_of, kernel_params, limits_of
from spatialos.grid import as_volume_array
from spatialos.kernel import calls as C
from spatialos.kernel.errno import EAGAIN, EBADF, EINVAL, ENOSYS, EPERM
from spatialos.kernel.kernel import Kernel

from sos.core import SpaceCore
from sos.history import History
from sos.managers.storage import StorageManager
from sos.queries import EIO, ETIME, KINDS, Query, Response
from sos.scheduler import Scheduler
from sos.simulate import Simulate
from sos.syscall import CallLog, SysCall

ANONYMOUS = 1 << 31                                # vendor of an agent that names none: this plus its number
GONE = (C.ActorState.FREE, C.ActorState.DOWN)
MIN_SPEED = 0.1                                    # m/s, of a route asked for
logger = logging.getLogger("sos")
REPORTS = {"self": C.REPORT_SELF, "detection": C.REPORT_DETECTION}


class SpatialOS:
    """`kernel`: a PoC kernel nothing was reserved in yet; without it one is made from `cfg` (`static`: the cells
    that are buildings). `planner`: a spatialos RoutePlanner, needed for reservations by `route`.

    Single-threaded: a call and a step are atomic. Threads share one through sos.sdk.server.
    """

    def __init__(self, cfg, kernel: Optional[Kernel] = None, static: Optional[np.ndarray] = None, planner=None,
                 log_path=None, storage_path=":memory:") -> None:
        own, k = cfg["os"], cfg["kernel"]
        shared = own.get("shared_cells") or {"enabled": False}
        if kernel is None:
            kernel = Kernel(grid_of(cfg), static, kernel_params(cfg), limits_of(cfg))
        self.cfg = cfg
        self.planner = planner
        self.log = CallLog(log_path, bool(own["record_all"]))
        self.scheduler = Scheduler(str(own["policy"]), account=str(own["account"]), priority=int(k["priority"]),
                                   counter=int(k["counter"]))
        self.space = SpaceCore(kernel, self.scheduler.queues["space"], self._open, self._finish, self.log.wall,
                               int(own["max_wait_steps"]), own["grant_ahead_steps"],
                               int(shared["max_holders"]) if shared["enabled"] else 1)
        self.kernel = kernel
        kernel.register_module(self)               # on_tick, below
        self.sampler = None                        # sos.sampler.Sampler
        self.twin = None                           # sos.twin.Twin: the state of the city, with its error
        self.vendors = self.space.vendors          # agent -> vendor
        self._ids = count(1)
        self._calls: dict[int, SysCall] = {}       # calls whose answer was not fetched yet
        self._signals: dict[int, int] = {}         # agent -> signals not handed over yet
        self._modules: dict[tuple[str, Optional[str]], Any] = {}
        self._stepped: list = []                   # modules with a step()
        simulate = Simulate(self)
        self._at_once: dict[tuple[str, str], Callable[[Query], Response]] = {
            ("space", "release"): self._release, ("space", "check"): self._check, ("space", "hold"): self._hold,
            ("space", "query"): self._query, ("space", "cancel"): self._cancel,
            ("state", "report"): self._report, ("state", "read"): self._read,
            ("state", "estimate"): lambda query: simulate.execute(query, self.now),
            ("access", "connect"): self._connect, ("access", "end"): self._end,
        }
        self.mount("simulate", simulate)
        self.history = None
        store = own.get("storage") or {"enabled": False}
        if store["enabled"]:
            self._store = StorageManager(storage_path, kernel.grid.voxel_size)
            self.mount("storage", self._store)
            self.history = History(self, int(store["cells_per_box"]))
        attach = getattr(self.scheduler.queues["space"], "attach", None)
        if attach is not None:                     # a policy that needs more of the OS than its queue
            attach(self)

    @property
    def now(self) -> int:
        return self.kernel.now

    # ---- modules -------------------------------------------------------------------------------------
    def mount(self, kind: str, module, ops: Optional[tuple] = None) -> None:
        """`module.execute(query, now) -> Response | None` answers the calls of `kind` (only `ops`, if given); None
        keeps the call queued until the next step. `module.step(now)`, if there is one, runs once per step, after
        the space core. `module.check(query, now) -> 0 | -errno`, for kind "access", is asked before every call."""
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}")
        for op in ops or (None,):
            self._modules[kind, op] = module
        if hasattr(module, "step") and module not in self._stepped:
            self._stepped.append(module)

    def module(self, kind: str, op: Optional[str] = None):
        return self._modules.get((kind, op)) or self._modules.get((kind, None))

    # ---- system calls --------------------------------------------------------------------------------
    def submit(self, query: Query, time_limit_steps: Optional[int] = None) -> SysCall:
        """One system call. What needs no queue is answered when this returns (`call.finished`), and so is a call with a
        bad argument: nothing is queued that could fail later, in the middle of a step."""
        refused, why = self._malformed(query, time_limit_steps)
        if refused:
            query = Query(str(query.kind), str(query.op), {}, query.agent if type(query.agent) is int else 0)
        else:
            self._alive(query.agent)
            query.vendor = self.vendors.get(query.agent, query.vendor)
            what = (query.kind, query.op)
            if what == ("space", "reserve"):
                try:
                    query.args = self._reserve_args(query.args)
                except (TypeError, ValueError, LookupError, OverflowError) as e:
                    refused, why = -EINVAL, str(e)
            refused = refused or self.refuse(query)
            if not refused and what == ("space", "reserve"):
                call, res, sig = self.space.reserve(query)
                if sig:
                    self._signals[query.agent] = self._signals.get(query.agent, 0) | sig
                if call is not None:
                    call.time_limit_steps = time_limit_steps
                    self._calls[call.id] = call
                    return call
                refused = res
        call = self._open(query)
        if refused:
            self._finish(call, Response(refused, why))
        elif what in self._at_once:
            r = self._safely(self._at_once[what], query)
            if self.log.record_all or r.status < 0:
                self._finish(call, r)
            else:
                self._answer(call, r)
                self.log.count(*what)
        elif self.module(*what) is None:
            self._finish(call, Response(-ENOSYS))
        else:
            call.time_limit_steps = time_limit_steps
            self.scheduler.queues[query.kind].add(call)
        self._calls[call.id] = call
        return call

    def _malformed(self, q: Query, limit) -> tuple[int, Optional[str]]:
        if type(q.kind) is not str or q.kind not in KINDS or type(q.op) is not str or not isinstance(q.args, dict) \
                or type(q.agent) is not int or type(q.vendor) is not int:
            return -EINVAL, "kind, op, args, agent or vendor"
        if limit is not None and (type(limit) is not int or limit < 0):
            return -EINVAL, "time_limit_steps"
        if q.agent and (q.agent not in self.vendors or self.kernel.actor_state(q.agent) in GONE):
            return -EPERM, "not connected"         # also the PoC kernel's own agent, init
        return 0, None

    def _reserve_args(self, args: dict) -> dict:
        """The arguments of a reservation from outside, checked; ValueError and its like for a bad one."""
        now = self.now
        out = {"flags": index(args.get("flags", 0)), "wait": args.get("wait", True), "latest_start": None}
        if type(out["wait"]) is not bool:
            raise ValueError("wait is true or false")
        if args.get("latest_start") is not None:
            out["latest_start"] = index(args["latest_start"])
        plan, volumes = args.get("route"), args.get("volumes")
        if (plan is None) == (volumes is None):
            raise ValueError("one of route and volumes")
        if plan is None:
            rows = np.asarray(volumes)
            if rows.size and (rows.dtype.kind not in "iu" or rows.min() < 0 or rows.max() > np.iinfo(np.int32).max):
                raise ValueError("volumes are rows of five whole numbers")
            out["volumes"] = as_volume_array(rows)
            return out
        route = self._plan(plan, now)
        if route is None:
            raise ValueError("no way around the buildings")
        out.update(volumes=route.volumes, route=route, start=route.t_depart)
        return out

    def _plan(self, plan: dict, now: int):
        """{"points": [[x, y, z], ...] metres, "depart": step, "speed": m/s, optional} -> Route or None."""
        if self.planner is None:
            raise ValueError("this OS has no route planner")
        size = self.kernel.grid.size_m
        points = [tuple(map(float, p)) for p in plan["points"]]
        if len(points) < 2 or not all(len(p) == 3 and all(0.0 <= v <= m for v, m in zip(p, size)) for p in points):
            raise ValueError("points are two or more [x, y, z] inside the city")
        depart = index(plan["depart"])
        if not now <= depart <= now + self.kernel.limits.max_horizon:
            raise ValueError("depart is in the past or too far ahead")
        speed = plan.get("speed")
        if speed is not None and not MIN_SPEED <= speed <= self.kernel.params.v_max:
            raise ValueError("speed")
        if len(points) == 2:
            return self.planner.plan(*points, depart, speed=speed, now=now)
        return self.planner.plan_path(points, depart, now=now)

    def _safely(self, answer: Callable, *args) -> Optional[Response]:
        """A call that makes its module fail is a failed call. The step goes on for everybody else."""
        try:
            return answer(*args)
        except (TypeError, ValueError, LookupError, OverflowError, AttributeError) as e:
            logger.debug("call refused", exc_info=True)
            return Response(-EINVAL, f"{type(e).__name__}: {e}")
        except Exception as e:
            logger.exception("a module failed")
            return Response(-EIO, type(e).__name__)

    def refuse(self, query: Query) -> int:
        """-errno for a call that the access manager forbids, else 0."""
        guard = self._modules.get(("access", None))
        check = getattr(guard, "check", None)
        return 0 if check is None else check(query, self.now)

    def agent_of(self, call_id: int) -> int:
        """Who made the call. KeyError: no such call, or its answer was fetched."""
        return self._calls[call_id].query.agent

    def poll(self, call_id: int) -> Optional[Response]:
        """The answer, once; None while the call is queued. KeyError: no such call, or fetched before."""
        call = self._calls[call_id]
        self._alive(call.query.agent)
        if not call.finished:
            return None
        del self._calls[call_id]
        call.response.signals |= self._signals.pop(call.query.agent, 0)
        return call.response

    def call(self, query: Query) -> Response:
        """submit and poll in one, for calls that can be answered without a step. A call its module cannot serve now
        (a device in use) is taken back: -EAGAIN. ValueError for a reservation: step() decides those."""
        if (query.kind, query.op) == ("space", "reserve"):
            raise ValueError("a reservation is decided in step(): use submit() and poll()")
        call = self.submit(query)
        if not call.finished:
            self._serve(query.kind)
            if not call.finished:
                self.scheduler.queues[query.kind].remove(call)
                self._finish(call, Response(-EAGAIN))
        return self.poll(call.id)

    def connect(self, vendor: int = 0) -> int:
        """A new agent of that vendor (0: one of its own): its number, or -errno."""
        if type(vendor) is not int or not 0 <= vendor < ANONYMOUS:
            return -EINVAL
        return self._started(self.kernel.syscall(0, C.SYS_CONNECT, self.kernel.init_credentials)[0], vendor)

    def _started(self, agent: int, vendor: int) -> int:
        if agent > 0:
            self.vendors[agent] = vendor or ANONYMOUS + agent
            self._signals.pop(agent, None)
            self.scheduler.agent_started(agent)
        return agent

    # ---- a step --------------------------------------------------------------------------------------
    def step(self) -> dict:
        """One time step of the OS. Returns the statistics of spatialos.kernel.Kernel.tick()."""
        stats = self.kernel.tick()                 # the space queue is served in here (SpaceCore.serve)
        self.after_space()
        return stats

    def on_tick(self, kernel: Kernel) -> None:
        """Real to sim, in every step before the space queue is served: the samples correct the twin."""
        if self.sampler is not None and self.twin is not None:
            self.twin.assimilate(self.sampler.collect(kernel.now * kernel.params.tick_s))

    def after_space(self) -> None:
        """The rest of step() for a caller that ticks the PoC kernel itself."""
        now = self.now
        for m in self._stepped:
            m.step(now)
        for kind, q in self.scheduler.queues.items():
            if kind != "space" and len(q):
                self._serve(kind)
        if self.history is not None:
            self.history.flush(now)
        self.log.end_step(now)

    def _serve(self, kind: str) -> None:
        q, now = self.scheduler.queues[kind], self.now
        for call in q.round():
            if call.start_step is None:
                call.start_step, call.start_wall, call.status = now, self.log.wall(), "running"
            limit = call.time_limit_steps
            if limit is not None and now - call.created_step > limit:
                r = Response(-ETIME)
            else:
                r = self._safely(self.module(kind, call.query.op).execute, call.query, now)
            if r is not None:
                q.remove(call)
                q.decided(call)
                self._finish(call, r)

    def close(self) -> None:
        self.kernel.close()
        self.log.close()
        if self.history is not None:
            self._store.close()

    # ---- records -------------------------------------------------------------------------------------
    def _open(self, query: Query) -> SysCall:
        query.vendor = self.vendors.get(query.agent, query.vendor)
        return SysCall(next(self._ids), query, "queued", self.now, self.log.wall())

    def _answer(self, call: SysCall, r: Response) -> None:
        call.end_step, call.end_wall = self.now, self.log.wall()
        if call.start_step is None:
            call.start_step, call.start_wall = call.created_step, call.created_wall
        r.waited_steps = call.end_step - call.created_step
        call.response = r
        call.status = "done" if r.status >= 0 else "failed"

    def _finish(self, call: SysCall, r: Response) -> None:
        self._answer(call, r)
        self.log.write(call)

    # ---- the calls answered here ----------------------------------------------------------------------
    def _alive(self, agent: int) -> None:
        """Whoever calls or asks for an answer is not lost."""
        if agent:
            self._syscall(agent, C.SYS_TIME)

    def _syscall(self, agent: int, nr: int, *args):
        """The PoC kernel's result; its signals wait for the agent's next answer."""
        res, sig = self.kernel.syscall(agent, nr, *args)
        if sig:
            self._signals[agent] = self._signals.get(agent, 0) | sig
        return res

    def _descriptor(self, query: Query) -> int:
        c = self.space.claim_of(query.args.get("rid"), query.agent)
        return -1 if c is None else c.cd

    def _release(self, query: Query) -> Response:
        cd, step = self._descriptor(query), query.args.get("from_step")
        if step is not None and not 0 <= index(step) <= np.iinfo(np.int32).max:
            return Response(-EINVAL)
        return Response(-EBADF if cd < 0 else self._syscall(query.agent, C.SYS_RELEASE, cd, step))

    def _query(self, query: Query) -> Response:
        cd = self._descriptor(query)
        if cd < 0:
            return Response(-EBADF)
        r = self._syscall(query.agent, C.SYS_QUERY, cd)
        return Response(0, {"state": r["state"].name, "cells": r["n_volumes"], "start": r["t0"], "end": r["t1"]})

    def _check(self, query: Query) -> Response:
        r = self._syscall(query.agent, C.SYS_CHECK, query.args.get("volumes", ()))
        return Response(r[0], {"conflicts": [list(x) for x in r[1]]}) if isinstance(r, tuple) else Response(r)

    def _hold(self, query: Query) -> Response:
        cd = self._syscall(query.agent, C.SYS_HOLD)
        return Response(cd) if cd < 0 else Response(0, {"rid": self.kernel.claim_id_of(query.agent, cd)})

    def _cancel(self, query: Query) -> Response:
        """Takes back a queued reservation. args: `call`, its call id."""
        call = self._calls.get(query.args.get("call"))
        if call is None or call.finished or call.query.agent != query.agent or call.query.kind != "space":
            return Response(-EBADF)
        return Response(self._syscall(query.agent, C.SYS_RELEASE, self.space.waiting_of(call).claim.cd))

    def _report(self, query: Query) -> Response:
        nr = REPORTS.get(query.args.get("kind"))
        return Response(-EINVAL if nr is None else
                        self._syscall(query.agent, C.SYS_REPORT, nr, query.args.get("payload")))

    def _read(self, query: Query) -> Response:
        """args: `name` of the PoC's name table, `region` (x0, y0, z0, x1, y1, z1) in metres for the tracks."""
        name = query.args.get("name")
        if not isinstance(name, str):
            return Response(-EINVAL)
        r = self._syscall(query.agent, C.SYS_READ, name, query.args.get("region"))
        return Response(r) if isinstance(r, int) else Response(0, r)

    def _connect(self, query: Query) -> Response:
        agent = self.connect(query.args.get("vendor", query.vendor))
        return Response(agent) if agent < 0 else Response(0, {"agent": agent, "vendor": self.vendors[agent]})

    def _end(self, query: Query) -> Response:
        return Response(self._syscall(query.agent, C.SYS_END, query.args.get("code", 0)))
