"""libspace: the client library. One Python function per kernel call, same names (spec 8.1).

One `LibSpace` object is one actor's connection. Every call returns only the call's result; the pending
signals the kernel hands back with each call are accumulated in `self.pending` and dispatched to the
registered handlers by `check_in()`.

    lib = LibSpace(transport)                 # not connected yet (actor id 0)
    lib.connect(kernel.init_credentials)      # becomes a child of init
    drone = lib.spawn_child()                 # connect() as that actor: a new LibSpace for the child
    drone.on_signal(SIG_HOLD, True, handler)  # handler(sig) runs inside drone.check_in()
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from spatialos.kernel import calls as C
from spatialos.kernel.signals import ALL_SIGNALS
from spatialos.lib.transport import Transport


class LibSpace:
    __slots__ = ("transport", "_call", "id", "pending", "handlers", "planner")

    def __init__(self, transport: Transport, actor_id: int = 0, planner=None) -> None:
        self.transport = transport
        self._call = transport.call
        self.id = actor_id
        self.pending = 0                       # signals returned by calls and not yet dispatched
        self.handlers: dict[int, Callable[[int], None]] = {}
        self.planner = planner                 # optional spatialos.lib.route.RoutePlanner, for plan_route()

    # ---- the twenty-one calls --------------------------------------------------------------------
    def connect(self, parent_credentials: Any = None) -> int:
        """Not connected yet: `parent_credentials` are init's; this object becomes the new actor.
        Already connected: creates a child of this actor and returns its id (see `spawn_child`)."""
        res, sig = self._call(self.id, C.SYS_CONNECT, parent_credentials)
        self.pending |= sig
        if self.id == 0 and isinstance(res, int) and res > 0:
            self.id = res
        return res

    def end(self, code: int = 0) -> int:
        res, sig = self._call(self.id, C.SYS_END, code)
        self.pending |= sig
        return res

    def collect(self, child_id: int = -1):
        """-> (child_id, code, usage) or -ECHILD."""
        res, sig = self._call(self.id, C.SYS_COLLECT, child_id)
        self.pending |= sig
        return res

    def my_id(self) -> int:
        res, sig = self._call(self.id, C.SYS_MY_ID)
        self.pending |= sig
        return res

    def claim(self, target, flags: int = 0) -> int:
        """`target`: list of Volume4D, an (N, 5) volume array, or a name. -> claim descriptor or -errno."""
        res, sig = self._call(self.id, C.SYS_CLAIM, target, flags)
        self.pending |= sig
        return res

    def release(self, cd: int, from_tick: Optional[int] = None) -> int:
        res, sig = self._call(self.id, C.SYS_RELEASE, cd, from_tick)
        self.pending |= sig
        return res

    def check(self, target) -> tuple[int, list]:
        """Dry run of claim. -> (0, []) or (-errno, conflicts) with conflicts = [(vid, t0, t1), ...]."""
        res, sig = self._call(self.id, C.SYS_CHECK, target)
        self.pending |= sig
        if isinstance(res, tuple):
            return res
        return res, []

    def query(self, name_or_cd):
        res, sig = self._call(self.id, C.SYS_QUERY, name_or_cd)
        self.pending |= sig
        return res

    def read(self, name_or_cd, region=None):
        res, sig = self._call(self.id, C.SYS_READ, name_or_cd, region)
        self.pending |= sig
        return res

    def report(self, kind: int, payload) -> int:
        res, sig = self._call(self.id, C.SYS_REPORT, kind, payload)
        self.pending |= sig
        return res

    def flush(self) -> int:
        res, sig = self._call(self.id, C.SYS_FLUSH)
        self.pending |= sig
        return res

    def geofence(self, box) -> int:
        """`box` = (ix0, iy0, iz0, ix1, iy1, iz1), voxel indices, upper bounds exclusive."""
        res, sig = self._call(self.id, C.SYS_GEOFENCE, box)
        self.pending |= sig
        return res

    def hold(self) -> int:
        res, sig = self._call(self.id, C.SYS_HOLD)
        self.pending |= sig
        return res

    def signal(self, actor_id: int, sig_nr: int) -> int:
        res, sig = self._call(self.id, C.SYS_SIGNAL, actor_id, sig_nr)
        self.pending |= sig
        return res

    def on_signal(self, sig_nr: int, on: bool, handler: Optional[Callable[[int], None]] = None) -> int:
        """Tells the kernel this actor handles `sig_nr`; `handler(sig_nr)` is run by check_in()."""
        res, sig = self._call(self.id, C.SYS_ON_SIGNAL, sig_nr, on)
        self.pending |= sig
        if res == 0:
            if on and handler is not None:
                self.handlers[sig_nr] = handler
            elif not on:
                self.handlers.pop(sig_nr, None)
        return res

    def alarm(self, ticks: int) -> int:
        res, sig = self._call(self.id, C.SYS_ALARM, ticks)
        self.pending |= sig
        return res

    def time(self) -> int:
        res, sig = self._call(self.id, C.SYS_TIME)
        self.pending |= sig
        return res

    def usage(self):
        res, sig = self._call(self.id, C.SYS_USAGE)
        self.pending |= sig
        return res

    def register(self, record: dict):
        """`record` = {"serial", "class", "home": station name}. -> receipt (dict) or -errno."""
        res, sig = self._call(self.id, C.SYS_REGISTER, record)
        self.pending |= sig
        return res

    def dock(self, station: str) -> int:
        """-> 0: a charging bay is yours; n > 0: place in the queue, SIG_SLOT comes when the bay is yours."""
        res, sig = self._call(self.id, C.SYS_DOCK, station)
        self.pending |= sig
        return res

    def undock(self) -> int:
        res, sig = self._call(self.id, C.SYS_UNDOCK)
        self.pending |= sig
        return res

    # ---- helpers ---------------------------------------------------------------------------------
    def spawn_child(self) -> "LibSpace | int":
        """connect() a child of this actor and return a LibSpace bound to it (or the -errno)."""
        child = self.connect(None)
        if isinstance(child, int) and child > 0:
            return LibSpace(self.transport, child, self.planner)
        return child

    def check_in(self) -> int:
        """Calls time(), then runs the registered handler of each pending signal (ascending signal
        number). Returns `now`. Signals without a handler are dropped."""
        now, sig = self._call(self.id, C.SYS_TIME)
        sig |= self.pending
        if sig:
            self.pending = 0
            handlers = self.handlers
            for s in ALL_SIGNALS:
                if sig & (1 << s):
                    h = handlers.get(s)
                    if h is not None:
                        h(s)
        return now

    def plan_route(self, origin_pad, dest_pad, t_depart: int, speed: Optional[float] = None):
        """Spec 8.1: the 4D volumes of a pad-to-pad route, as a list of Volume4D (None if no layer is free
        of static voxels). `origin_pad` / `dest_pad` are pad ids, looked up as /city/pads/<id>.
        Scripted actors use `self.planner.plan(...)` directly: it returns the Route with its time profile."""
        from spatialos.grid import as_volume_list  # local: keeps the hot import path small

        o = self.read(f"{C.NAME_PADS}{origin_pad}")
        d = self.read(f"{C.NAME_PADS}{dest_pad}")
        if not isinstance(o, dict) or not isinstance(d, dict):
            return o if not isinstance(o, dict) else d
        route = self.planner.plan(o["position"], d["position"], t_depart, speed=speed, now=self.time())
        return None if route is None else as_volume_list(route.volumes)
