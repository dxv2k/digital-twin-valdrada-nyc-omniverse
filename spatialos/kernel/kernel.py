"""The kernel (spec sections 4 to 7; interface and K-rules in docs/spatialos/DESIGN.md section 4).

Single-threaded: a call and a tick are atomic. Actors reach it only through `syscall`; the runner's drivers
use `push_detections`, `add_pad`, `add_zone`, `add_sensor`, `add_station`, `add_weather`. It imports nothing of
the world.
"""
from __future__ import annotations

import math
import time
from typing import Callable, Collection, Optional

import numpy as np

from spatialos.grid import Grid, as_volume_array
from spatialos.kernel import conformance
from spatialos.kernel.actors import Actor, ActorTable
from spatialos.kernel.calls import (CLAIM_CONTINGENCY, CLAIM_EMERGENCY, CLAIM_HOLD, CLAIM_KEEPOUT, CLAIM_NOFLY,
                                    CLAIM_SHARED, CLAIM_USER_FLAGS, EV_ACTOR_CONNECT, EV_ACTOR_END, EV_ACTOR_REAPED,
                                    EV_ACTOR_STATE, EV_CLAIM_DECISION, EV_CLAIM_RELEASE, EV_CLAIM_REQUEST,
                                    EV_CLAIM_STATE, EV_DOCK, EV_HOLD, EV_KEEPOUT, EV_REGISTER, EV_SIGNAL,
                                    EV_TABLE_FULL, EV_TRACK_DROP, EV_TRACK_NEW, EV_UNDOCK, EV_WEATHER, NAME_PADS,
                                    NAME_SENSORS, NAME_STATIONS, NAME_TRACKS, NAME_WEATHER, NAME_ZONES, NR_CALLS,
                                    REPORT_DETECTION, REPORT_SELF, SYS_CONNECT, ActorState, ClaimState)
from spatialos.kernel.claims import (PROTECTED_FLAGS, Claim, ClaimTable, Everything, HoldProtected,
                                     KernelProtected)
from spatialos.kernel.errno import (EACCES, EAGAIN, EBADF, EBUSY, ECHILD, EEXIST, EINVAL, ENOENT, ENOSYS, EPERM,
                                    errname)
from spatialos.kernel.eventlog import EventLog
from spatialos.kernel.limits import INIT, MAX_SERIAL, STATIC, Limits
from spatialos.kernel.names import NameTable
from spatialos.kernel.params import KernelParams
from spatialos.kernel.scheduler import make_scheduler
from spatialos.kernel.signals import (NSIG, SIG_ALARM, SIG_CHILD, SIG_CONFORM, SIG_END, SIG_HOLD, SIG_LAND,
                                      SIG_RESUME, SIG_REVOKE, SIG_SLOT, SIG_WEATHER, SIGNAL_NAMES, sigmask)
from spatialos.kernel.space_table import FOREVER, DictSpaceTable, SpaceTable
from spatialos.kernel.stations import Station
from spatialos.kernel.tracks import TrackTable
from spatialos.kernel.weather import Notice

A_FREE, FLYING, HOLDING, COMMITTED, DOWN, LOST = (
    ActorState.FREE, ActorState.FLYING, ActorState.HOLDING, ActorState.COMMITTED, ActorState.DOWN, ActorState.LOST)
C_FREE, REQUESTED, ACCEPTED, ACTIVATED, NONCONFORMING, CONTINGENT, ENDED, CLEARED = ClaimState

END_MASK = sigmask(SIG_END)
EXIT_LOST = -1                 # exit code of a LOST actor whose last claim was cleared (K8)
EXIT_KILLED = -SIG_END         # exit code after an unhandled SIG_END


def _is_int(v) -> bool:
    return isinstance(v, (int, np.integer)) and not isinstance(v, bool)


class Kernel:
    CONTINGENCY_FLAGS = CLAIM_EMERGENCY | CLAIM_CONTINGENCY

    def __init__(self, grid: Grid, static: Optional[np.ndarray], params: KernelParams, limits: Limits = Limits(),
                 event_path: Optional[str] = None, keep_events: bool = False,
                 clock: Callable[[], float] = time.perf_counter) -> None:
        self.grid = grid
        self.params = params
        self.limits = limits
        self.now = 0
        self.init_credentials = object()
        self.events = EventLog(event_path, keep_events, params.event_buffer)
        self.space: SpaceTable = DictSpaceTable(grid, static, params.max_conflicts_reported)
        self.actors = ActorTable(limits.nr_actors, limits.nr_open, params.priority, params.counter)
        self.claims = ClaimTable(limits.nr_claims)
        self.names = NameTable(limits.nr_names)
        self.tracks = TrackTable(limits.nr_tracks, limits.nr_actors, params.assoc_gate_m, params.v_max,
                                 params.tick_s, params.track_ttl, params.tracks_region_max_m)
        self.scheduler = make_scheduler(params.scheduler, self.actors.live.values)
        self.decision_times: list[float] = []
        self.coverage = np.zeros(grid.n_voxels, dtype=bool)     # voxel centre within range of a sensor
        self.nonconforming: dict[int, Claim] = {}
        self.contingencies: dict[int, conformance.Contingency] = {}   # actor uid ->
        self.keepouts: dict[int, Claim] = {}                    # unknown track id ->
        self.deadlines: dict[int, Actor] = {}                   # actor uid ->, actors with a K7 deadline
        self.unassociated_vids: list[int] = []
        self._clock = clock
        self._holding: dict[int, Actor] = {}
        self._alarms: dict[int, dict[int, Actor]] = {}          # tick -> {actor uid ->}
        self._reports: list[Actor] = []                         # actors with a pending SELF report
        self._detections: list[np.ndarray] = []
        self._n_actor_detections = 0
        self._emptied: list[Claim] = []                         # claims that lost their last interval
        self._modules: list = []
        # K18, per column: layer of the pad (nz = no pad) and its height
        self._landing = np.full(grid.nx * grid.ny, grid.nz, dtype=np.int64)
        self._landing_z = np.zeros(grid.nx * grid.ny)
        self._stations: dict[str, Station] = {}
        self._serials: dict[str, Actor] = {}                    # registered and not DOWN
        self._notices: list[Notice] = []
        self._next_notice = 1
        self._kernel_protected = KernelProtected(self.claims)
        self.init = self.actors.alloc(None, 0)
        # Keep-out, contingency and no-fly claims belong to init (same id), but not to its program: what init
        # does with its own claims must not touch them.
        self.kernel_owner = Actor(INIT, 0, None, params.priority, params.counter, 0, 0)
        self._slots = self.actors.slots
        # call number -> (handler, fewest arguments, most arguments)
        self._table = (
            None,
            (self._sys_connect, 1, 1), (self._sys_end, 0, 1), (self._sys_collect, 0, 1), (self._sys_my_id, 0, 0),
            (self._sys_claim, 1, 2), (self._sys_release, 1, 2), (self._sys_check, 1, 1), (self._sys_query, 1, 1),
            (self._sys_read, 1, 2), (self._sys_report, 2, 2), (self._sys_flush, 0, 0), (self._sys_geofence, 1, 1),
            (self._sys_hold, 0, 0), (self._sys_signal, 2, 2), (self._sys_on_signal, 2, 2), (self._sys_alarm, 1, 1),
            (self._sys_time, 0, 0), (self._sys_usage, 0, 0), (self._sys_register, 1, 1), (self._sys_dock, 1, 1),
            (self._sys_undock, 0, 0),
        )

    # ==== system calls ================================================================================
    def syscall(self, actor_id: int, nr: int, *args):
        """`(result, pending_signals)`. A negative result is an error code."""
        if actor_id == 0:
            if nr == SYS_CONNECT and len(args) == 1:
                return self._connect_unconnected(args[0]), 0
            return (-EPERM if self._entry(nr) is not None else -ENOSYS), 0
        try:
            a = self._slots[actor_id] if actor_id > 0 else None
        except (IndexError, TypeError):
            a = None
        entry = self._table[nr] if type(nr) is int and 0 < nr <= NR_CALLS else self._entry(nr)
        if a is None or a.state is DOWN:
            return (-EPERM if entry is not None else -ENOSYS), 0
        a.last_call = self.now
        a.calls += 1
        if a.state is LOST:
            self._set_actor_state(a, FLYING, "call")
        if entry is None:
            res = -ENOSYS
        else:
            fn, lo, hi = entry
            res = fn(a, *args) if lo <= len(args) <= hi else -EINVAL
        sig = a.signals
        if sig:
            if a.state is COMMITTED:
                sig &= END_MASK
            a.signals &= ~sig
        return res, sig

    def _entry(self, nr):
        return self._table[int(nr)] if _is_int(nr) and 0 < nr <= NR_CALLS else None

    def _connect_unconnected(self, credentials) -> int:
        return self._connect(self.init) if credentials is self.init_credentials else -EPERM

    def _sys_connect(self, a: Actor, _credentials) -> int:
        return self._connect(a)

    def _connect(self, parent: Actor) -> int:
        child = self.actors.alloc(parent, self.now)
        if child is None:
            self._table_full("actors", parent.id)
            return -EAGAIN
        self.log(EV_ACTOR_CONNECT, child.id, 0, {"parent": parent.id})
        return child.id

    def _sys_end(self, a: Actor, code=0) -> int:
        if not _is_int(code) or a is self.init:
            return -EINVAL
        self._end_actor(a, int(code), "end")
        return 0

    def _sys_collect(self, a: Actor, child_id=-1):
        if not _is_int(child_id):
            return -EINVAL
        if child_id == -1:
            child = next(iter(a.zombies.values()), None)
        else:
            child = self.actors.get(int(child_id))
            if child is not None and child.uid not in a.zombies:
                child = None
        if child is None:
            return -ECHILD
        res = (child.id, child.exit_code, child.usage())
        self._reap(child, a.id, child.reap)
        return res

    def _sys_my_id(self, a: Actor) -> int:
        return a.id

    def _sys_claim(self, a: Actor, target, flags=0) -> int:
        if not _is_int(flags):
            return -EINVAL
        flags = int(flags)
        if flags & CLAIM_SHARED:
            return -ENOSYS
        if flags & ~CLAIM_USER_FLAGS:
            return -EINVAL
        vols = self._target_volumes(a, target)
        if isinstance(vols, int):
            return vols
        cd = self._free_descriptor(a)
        if cd < 0:
            self._table_full("descriptors", a.id)
            return -EAGAIN
        c = self.claims.alloc(a, flags)
        if c is None:
            self._table_full("claims", a.id)
            return -EAGAIN
        c.request = vols
        c.request_tick = self.now
        c.cd = cd
        a.cds[cd] = c
        c.state = REQUESTED
        self.scheduler.add(c)
        self.log(EV_CLAIM_REQUEST, a.id, c.id, {"n": len(vols), "flags": flags, "t0": int(vols[:, 3].min()),
                                                "t1": int(vols[:, 4].max())})
        return cd

    def _sys_release(self, a: Actor, cd, from_tick=None) -> int:
        c = self._descriptor(a, cd)
        if c is None:
            return -EBADF
        if from_tick is not None and not _is_int(from_tick):
            return -EINVAL
        if isinstance(c, int):                          # a refused request nobody read (K1)
            a.cds[cd] = None
            return 0
        if from_tick is not None:
            self._release_from(a, c, int(from_tick))
        elif c.state is REQUESTED:
            self._log_release(c, None, len(c.request))
            self._cancel(c, "released")
        else:
            self._release_all(a, c)
            self._process_emptied("revoked")
        return 0

    def _release_from(self, a: Actor, c: Claim, from_tick: int) -> None:
        if c.state is REQUESTED:
            keep = c.request[:, 3] < from_tick
            self._log_release(c, from_tick, int(len(keep) - np.count_nonzero(keep)))
            if keep.any():
                c.request = c.request[keep]
            else:
                self._cancel(c, "released")
        elif c.state in (NONCONFORMING, CONTINGENT):    # frozen: nothing is freed before the clear rule
            self._log_release(c, from_tick, 0)
        else:
            self._log_release(c, from_tick, self.space.remove_from(c.id, from_tick))
            if self.space.count_of(c.id) == 0:
                self._emptied.append(c)
                self._process_emptied("released")

    def _release_all(self, a: Actor, c: Claim) -> None:
        self._absorb(a)
        airborne = a.pos is not None and not a.on_ground
        n = self.space.count_of(c.id)
        if c.state in (NONCONFORMING, CONTINGENT):
            self._log_release(c, None, 0 if airborne else n)
            if not airborne:
                self.end_and_clear(c, "released")
                return
            if c.state is NONCONFORMING:                # still not where it said: the space is not free (4.4)
                self.make_contingent(c, "released_outside")
            self._drop_descriptor(c)
            self._leave_hold(c)
        elif airborne and self._occupies(a, c):
            # The drone is in this claim and in no other: what is valid now runs out, the future is freed.
            self._log_release(c, None, self.space.remove_from(c.id, self.now + 1))
            self._drop_descriptor(c)
            self._leave_hold(c)
            self._set_claim_state(c, ENDED, "released")
        elif airborne and (c.activated or c.flags & CLAIM_HOLD) and not self._covered(a):
            self._log_release(c, None, 0)               # it is not where it said: the space is not free (4.4)
            self.make_contingent(c, "released_outside")
            self._drop_descriptor(c)
            self._leave_hold(c)
        else:
            self._log_release(c, None, n)
            self.end_and_clear(c, "released")

    def _sys_check(self, a: Actor, target):
        vols = self._target_volumes(a, target)
        if isinstance(vols, int):
            return vols
        if self._closed_by_weather(a, vols):
            return -EACCES
        conf = self.space.conflicts(vols, a.claims, stored=True)
        return (-EBUSY, conf) if conf else 0

    def _sys_query(self, a: Actor, what):
        if isinstance(what, str):
            if what == NAME_TRACKS:
                return {"kind": "tracks", "count": len(self.tracks)}
            rec = self.names.get(what)
            if rec is None:
                return -ENOENT
            st = self._stations.get(what)
            return dict(rec) if st is None else {**rec, "taken": st.taken, "queued": len(st.queue)}
        c = self._descriptor(a, what)
        if c is None:
            return -EBADF
        if isinstance(c, int):
            a.cds[what] = None
            return c
        if c.state is REQUESTED:
            n, t0, t1 = len(c.request), int(c.request[:, 3].min()), int(c.request[:, 4].max())
        else:
            n = self.space.count_of(c.id)
            t0, t1 = self.space.span_of(c.id)
        return {"state": c.state, "owner": c.owner.id, "n_volumes": n, "t0": t0, "t1": t1, "flags": c.flags}

    def _sys_read(self, a: Actor, what, region=None):
        if isinstance(what, str):
            if what == NAME_TRACKS:
                return self.tracks.read(region) if self.tracks.region_ok(region) else -EINVAL
            rec = self.names.get(what)
            return -ENOENT if rec is None else dict(rec)
        c = self._descriptor(a, what)
        if c is None:
            return -EBADF
        if isinstance(c, int):
            a.cds[what] = None
            return c
        if c.state is REQUESTED:
            return c.state, c.request.copy()
        return c.state, self.space.volumes_of(c.id)

    def _sys_report(self, a: Actor, kind, payload) -> int:
        if type(kind) is not int and not _is_int(kind):
            return -EINVAL
        if kind == REPORT_SELF:
            try:
                x, y, z, vx, vy, vz, tick = payload
                s = x + y + z + vx + vy + vz
                if type(s) is not float or type(tick) is not int or type(payload) is not tuple:
                    payload = (*map(float, (x, y, z, vx, vy, vz)), int(tick))
                    s = sum(payload[:6])
                if not math.isfinite(s):
                    return -EINVAL
            except (TypeError, ValueError, OverflowError):
                return -EINVAL
            if a.pending_report is None:
                self._reports.append(a)
            a.pending_report = payload
            return 0
        if kind == REPORT_DETECTION:
            try:
                pts = np.array([(float(x), float(y), float(z)) for x, y, z in payload]).reshape(-1, 3)
            except (TypeError, ValueError, OverflowError):
                return -EINVAL
            if not np.isfinite(pts).all():
                return -EINVAL
            if self._n_actor_detections + len(pts) > self.limits.nr_tracks:   # the queue is bounded too
                self._table_full("detections", a.id)
                return -EAGAIN
            self._n_actor_detections += len(pts)
            self._detections.append(pts)
            return 0
        return -EINVAL

    def _sys_flush(self, a: Actor) -> int:
        self.events.flush()
        return 0

    def _sys_geofence(self, a: Actor, box) -> int:
        box = self._box(box)
        if box is None:
            return -EINVAL
        g = a.geofence
        if g is not None and (any(b < o for b, o in zip(box[:3], g[:3])) or any(b > o for b, o in zip(box[3:], g[3:]))):
            return -EPERM
        a.geofence = box
        return 0

    def _sys_hold(self, a: Actor) -> int:
        """K5. While HOLDING it returns the same descriptor, unless that hold has become non-conforming or
        contingent (its volume was clipped around a protected claim): then a new hold resolves it (K8)."""
        if a.state is HOLDING and a.hold_claim.state not in (NONCONFORMING, CONTINGENT):
            return a.hold_claim.cd
        self._absorb(a)
        if a.obs_vid < 0:                               # never observed, or outside the world
            return -EINVAL
        frees = [c for c in a.claims.values() if c.cd >= 0 and c.state in (REQUESTED, NONCONFORMING, CONTINGENT)]
        if not frees:
            if self._free_descriptor(a) < 0:
                self._table_full("descriptors", a.id)
                return -EAGAIN
            if self.claims.full():
                self._table_full("claims", a.id)
                return -EAGAIN
        now, p, space = self.now, self.params, self.space
        a.deadline = 0
        for c in list(a.claims.values()):
            if c.state is REQUESTED:
                self._cancel(c, "hold")
        self.resolve(a, "hold", keep=False)
        for c in list(a.claims.values()):
            if c.state in (ACCEPTED, ACTIVATED):
                n = space.remove_from(c.id, now + p.hold_release_after)
                self._log_release(c, now + p.hold_release_after, n)
                if space.count_of(c.id) == 0:
                    self.end_and_clear(c, "hold")
        cd = self._free_descriptor(a)
        c = self.claims.alloc(a, CLAIM_HOLD)
        c.cd = cd
        a.cds[cd] = c
        c.t0 = now
        self._set_claim_state(c, ACCEPTED, "hold")
        a.hold_claim = c
        self._holding[a.uid] = a
        self._set_actor_state(a, HOLDING, "hold")
        self._hold_rows(c, a.obs_vid)
        cascades = self._revoke_for_hold(c, self._take_hold(c, False))
        n = space.count_of(c.id)
        a.voxel_seconds += n * p.hold_ttl * p.tick_s
        self.log(EV_HOLD, a.id, c.id, {"vid": a.obs_vid, "n": n, "cascades": cascades})
        self._process_emptied("revoked")
        return cd

    def _sys_signal(self, a: Actor, target_id, sig) -> int:
        if not _is_int(sig) or not 1 <= sig <= NSIG or not _is_int(target_id):
            return -EINVAL
        t = self.actors.get(int(target_id))
        if t is None or t.state is DOWN:
            return -EINVAL
        if t is self.init:
            return -EPERM
        if a is not self.init:
            p = t.parent
            while p is not None and p is not a:
                p = p.parent
            if p is None:
                return -EPERM
        self.raise_signal(t, int(sig), "authority", a.id)
        return 0

    def _sys_on_signal(self, a: Actor, sig, on) -> int:
        if not _is_int(sig) or not 1 <= sig <= NSIG or not isinstance(on, (bool, int, np.bool_)):
            return -EINVAL
        if on:
            a.handlers_mask |= sigmask(int(sig))
        else:
            a.handlers_mask &= ~sigmask(int(sig))
        return 0

    def _sys_alarm(self, a: Actor, ticks) -> int:
        if not _is_int(ticks) or ticks < 0:
            return -EINVAL
        self._cancel_alarm(a)
        if ticks:
            a.alarm = self.now + int(ticks)
            self._alarms.setdefault(a.alarm, {})[a.uid] = a
        return 0

    def _cancel_alarm(self, a: Actor) -> None:
        if a.alarm:
            due = self._alarms[a.alarm]
            del due[a.uid]
            if not due:
                del self._alarms[a.alarm]
            a.alarm = 0

    def _sys_time(self, a: Actor) -> int:
        return self.now

    def _sys_usage(self, a: Actor) -> dict:
        return a.usage()

    def _sys_register(self, a: Actor, record):
        # Exact types: a subclass would run the actor's code in here, and in every later look-up of the serial.
        if type(record) is not dict:
            return -EINVAL
        serial, name, home = record.get("serial"), record.get("class"), record.get("home")
        if not (type(serial) is type(name) is type(home) is str and 0 < len(serial) <= MAX_SERIAL):
            return -EINVAL
        cls = self.params.classes.get(name)
        if cls is None:
            return -EINVAL
        if home not in self._stations:
            return -ENOENT
        if a.reg is not None or serial in self._serials:
            return -EEXIST
        if a.claims:                                    # they may be above the ceiling
            return -EINVAL
        g = self.grid
        top = min(int(cls.ceiling_m // g.sz), g.nz)     # only voxels wholly below the ceiling
        f = a.geofence or (0, 0, 0, *g.shape)
        a.geofence = (*f[:5], min(f[5], top))
        a.reg = {"id": a.id, "serial": serial, "class": name, "home": home, "ceiling_m": cls.ceiling_m,
                 "max_wind_mps": cls.max_wind_mps, "payload": cls.payload}
        self._serials[serial] = a
        self.log(EV_REGISTER, a.id, 0, {"serial": serial, "class": name, "home": home})
        return dict(a.reg)

    def _sys_dock(self, a: Actor, station) -> int:
        if type(station) is not str:
            return -EINVAL
        if a.reg is None:
            return -EPERM
        st = self._stations.get(station)
        if st is None:
            return -ENOENT
        if a.station is not None:
            return -EEXIST
        self._absorb(a)
        if not a.on_ground or a.obs_vid not in st.pad_vids:
            return -EPERM
        res = st.dock(a)
        self.log(EV_DOCK, a.id, 0, {"station": station, "result": res})
        return res

    def _sys_undock(self, a: Actor) -> int:
        if a.station is None:
            return -EBADF
        self._leave_station(a)
        return 0

    def _leave_station(self, a: Actor) -> None:
        """K19."""
        st = a.station
        heir = st.leave(a)
        self.log(EV_UNDOCK, a.id, 0, {"station": st.name, "next": heir.id if heir is not None else 0})
        if heir is not None:
            self.raise_signal(heir, SIG_SLOT, "slot", a.id)

    # ==== driver interface ============================================================================
    def push_detections(self, positions, radial_velocity=None, tower_id=None) -> None:
        """One radar scan; taken in by the next tick. Radial velocity and tower are not used in version 0.1."""
        pos = np.array(positions, dtype=np.float64).reshape(-1, 3)
        if len(pos):
            self._detections.append(pos[np.isfinite(pos).all(axis=1)])

    def add_pad(self, pad_id: int, position) -> int:
        x, y, z = (float(v) for v in position)
        ix, iy, iz = self.grid.voxel_of(x, y, z)
        col = ix * self.grid.ny + iy
        if not self.grid.in_bounds(ix, iy, iz) or self._landing[col] < self.grid.nz:    # one pad per column
            return -EINVAL
        r = self._add_name(f"{NAME_PADS}{pad_id}", {"kind": "pad", "id": pad_id, "position": (x, y, z)})
        if r == 0:
            self._landing[col] = iz
            self._landing_z[col] = z
        return r

    def add_station(self, station_id, position, bays: int, pads=()) -> int:
        """`pads`: ids of pads added before."""
        g = self.grid
        x, y, z = (float(v) for v in position)
        if not g.in_bounds(*g.voxel_of(x, y, z)) or not _is_int(bays) or bays < 1:
            return -EINVAL
        pads = tuple(pads)
        recs = [self.names.get(f"{NAME_PADS}{p}") for p in pads]
        if None in recs:
            return -ENOENT
        name = f"{NAME_STATIONS}{station_id}"
        r = self._add_name(name, {"kind": "station", "id": station_id, "position": (x, y, z), "bays": int(bays),
                                  "pads": pads})
        if r == 0:
            vids = frozenset(g.vid(*g.voxel_of(*rec["position"])) for rec in recs)
            self._stations[name] = Station(name, int(bays), vids)
        return r

    def add_weather(self, box, t0: int, t1: int, wind: float) -> int:
        """K17. Tells the owners of claims in the box at once; the space is taken from them at t0.
        Returns the id of the notice."""
        box, wind = self._box(box), float(wind)
        if box is None or not _is_int(t0) or not _is_int(t1) or not t0 < t1 or t1 <= self.now \
                or not math.isfinite(wind):
            return -EINVAL
        nid = self._next_notice
        w = Notice(nid, f"{NAME_WEATHER}{nid}", box, int(t0), int(t1), wind)
        r = self._add_name(w.name, {"kind": "weather", "id": nid, "box": box, "t0": w.t0, "t1": w.t1, "wind": wind})
        if r < 0:
            return r
        self._next_notice += 1
        self._notices.append(w)
        told: dict[int, Actor] = {}
        for c in self.claims.by_id.values():
            a = c.owner
            if c.state in (ACCEPTED, ACTIVATED, NONCONFORMING) and not c.flags & PROTECTED_FLAGS \
                    and a.uid not in told and w.closed_to(a) \
                    and w.inside(self.space.volumes_of(c.id, w.box)).any():
                told[a.uid] = a
        self._log_weather(w, "notice", told)
        for a in told.values():
            self.raise_signal(a, SIG_WEATHER, "weather")
        return nid

    def add_zone(self, zone_id, box, kind: str) -> int:
        box = self._box(box)
        if box is None or kind not in ("nofly", "corridor"):
            return -EINVAL
        name = f"{NAME_ZONES}{zone_id}"
        r = self._add_name(name, {"kind": kind, "id": zone_id, "box": box})
        if r == 0 and kind == "nofly":
            c = self.new_kernel_claim(CLAIM_NOFLY, "nofly_zone")
            if c is None:
                self.names.remove(name)
                return -EAGAIN
            self.kernel_take(c, self._box_rows(box, self.now, FOREVER), "authority", None)
            self._process_emptied("revoked")
        return r

    def add_sensor(self, sensor_id, position, range_m: float) -> int:
        x, y, z = (float(v) for v in position)
        r = float(range_m)
        res = self._add_name(f"{NAME_SENSORS}{sensor_id}", {"kind": "sensor", "id": sensor_id,
                                                            "position": (x, y, z), "range": r})
        if res == 0:
            g = self.grid
            axes = []
            for p, s, n in ((x, g.sx, g.nx), (y, g.sy, g.ny), (z, g.sz, g.nz)):
                lo = min(max(math.floor((p - r) / s), 0), n)
                hi = max(min(math.floor((p + r) / s) + 1, n), lo)
                axes.append((lo, hi, ((np.arange(lo, hi) + 0.5) * s - p) ** 2))
            (x0, x1, dx), (y0, y1, dy), (z0, z1, dz) = axes
            near = dx[:, None, None] + dy[None, :, None] + dz[None, None, :] <= r * r
            self.coverage.reshape(g.shape)[x0:x1, y0:y1, z0:z1] |= near
        return res

    def register_module(self, m) -> None:
        """Optional hooks: on_tick(kernel), on_unknown_track(track tuple) -> volumes,
        on_claim_request(actor_id, volumes) -> None | errno (spec 4.8)."""
        self._modules.append(m)

    def authority_clear(self, claim_id: int) -> int:
        c = self.claims.by_id.get(claim_id)
        if c is None:
            return -EBADF
        if c.state is REQUESTED:
            self._cancel(c, "authority", -EBUSY)
        else:
            self.end_and_clear(c, "authority")
        return 0

    def close(self) -> None:
        self.events.close()

    # ---- read-only introspection
    def actor_state(self, actor_id: int) -> ActorState:
        a = self.actors.get(actor_id)
        return A_FREE if a is None else a.state

    def claim_state(self, claim_id: int) -> ClaimState:
        """CLEARED for a claim whose slot was freed; FREE for an id never given out."""
        c = self.claims.by_id.get(claim_id)
        if c is not None:
            return c.state
        return CLEARED if 0 < claim_id < self.claims.next_id else C_FREE

    def claim_id_of(self, actor_id: int, cd: int) -> int:
        a = self.actors.get(actor_id)
        c = self._descriptor(a, cd) if a is not None else None
        return c.id if isinstance(c, Claim) else 0

    def claims_of(self, actor_id: int) -> list[int]:
        a = self.actors.get(actor_id)
        if a is None:
            return []
        return [*self.kernel_owner.claims, *a.claims] if a is self.init else list(a.claims)

    # ==== the tick (spec section 6) ===================================================================
    def tick(self) -> dict:
        clock = self._clock
        start = clock()
        self.now += 1
        now, p, space = self.now, self.params, self.space
        observed = self._ingest()                                                   # 2
        for a in [a for a in self.actors.live.values()                              # 3
                  if now - a.last_call > p.link_timeout and a is not self.init]:
            if a.state is not LOST:
                self._lost(a)
            elif not a.claims and self._given_up(a):
                self._set_down(a, EXIT_LOST, "lost_gone")
        conformance.check(self, observed)                                           # 4
        conformance.deadlines(self)
        conformance.grace(self)
        self._extend_holds()                                                        # 5
        conformance.renew_all(self)
        conformance.update_volumes(self)
        self._update_keepouts()
        n_claims = len(self.claims)                                                 # 6
        for g in list(self.contingencies.values()):
            conformance.clear_rule(self, g)
        self._emptied += [self.claims.by_id[cid] for cid in space.expire(now)]
        self._process_emptied("expired")
        if self._notices:
            self._update_weather()
        conformance.renew_all(self)                     # what kept a frozen claim out of a voxel may be over now
        self._process_emptied("revoked")
        if len(self.claims) != n_claims or any(g.dirty for g in self.contingencies.values()):
            # Space around a contingency volume was freed: it closes the gap before requests are decided.
            conformance.update_volumes(self)
        self._reaper()
        for a in self._alarms.pop(now, {}).values():                                # 7
            a.alarm = 0
            self.raise_signal(a, SIG_ALARM, "alarm")
        for m in self._modules:                                                     # 8
            hook = getattr(m, "on_tick", None)
            if hook is not None:
                hook(self)
        decided, accepted = self._decide()                                          # 9
        self._process_emptied("revoked")
        return {"now": now, "wall_s": clock() - start, "decided": decided, "accepted": accepted,
                "rejected": decided - accepted, "queue_len": len(self.scheduler), "intervals": space.size(),
                "actors": len(self.actors), "claims": len(self.claims), "tracks": len(self.tracks),
                "unknown_tracks": len(self.tracks.unknown),
                "offnominal": sum(space.count_of(g.volume.id) for g in self.contingencies.values()
                                  if g.volume is not None),
                "contingent": len(self.contingencies)}

    # ---- step 2
    def _ingest(self) -> list[Actor]:
        """Queued observations -> position, last_seen, tracks. Returns the actors observed in this tick."""
        now = self.now
        observed = [a for a in self._reports if a.pending_report is not None]
        self._reports = []
        if observed:
            payloads = [a.pending_report for a in observed]
            arr = np.array([r[:6] for r in payloads], dtype=np.float64)
            ids = np.array([a.id for a in observed], dtype=np.int64)
            vids, ground, column = self._locate(arr)
            slow = np.hypot(arr[:, 3], arr[:, 4]) < self.params.committed_max_hspeed
            if not self.tracks.store_reports(ids, arr, now):
                self._table_full("tracks", 0)
            for a, r, vid, g, com in zip(observed, payloads, vids.tolist(), ground.tolist(),
                                         (column & ~ground & slow).tolist()):
                a.pending_report = None
                a.pos = r
                a.reported = (r[0], r[1], now)
                a.last_seen = now
                a.obs_vid = vid
                a.on_ground = g
                if com:                                                             # K11
                    if a.state is FLYING:
                        self._set_actor_state(a, COMMITTED, "column")
                elif a.state is COMMITTED:
                    self._set_actor_state(a, FLYING, "column_left")
        if self._detections:
            det = np.concatenate(self._detections)
            self._detections = []
            self._n_actor_detections = 0
        else:
            det = np.empty((0, 3))
        seen, pos, new, dropped, full = self.tracks.observe(det, now)
        if len(seen):
            slots = self._slots
            silent = [k for k, i in enumerate(seen.tolist()) if slots[i].last_seen != now]   # radar only
            if silent:
                where = pos[silent]
                vids, ground, _ = self._locate(where)
                for i, xyz, vid, g in zip(seen[silent].tolist(), where.tolist(), vids.tolist(), ground.tolist()):
                    a = slots[i]
                    a.pos = tuple(xyz)
                    a.last_seen = now
                    a.obs_vid = vid
                    a.on_ground = g
                    observed.append(a)
        self.unassociated_vids = self.vids_of_points(self.tracks.unassociated)
        if full:
            self._table_full("tracks", 0)
        for t in new:
            self.log(EV_TRACK_NEW, 0, 0, {"track": t.id, "x": t.x, "y": t.y, "z": t.z})
        for t in dropped:
            self.log(EV_TRACK_DROP, 0, 0, {"track": t.id, "x": t.x, "y": t.y, "z": t.z})
            c = self.keepouts.pop(t.id, None)
            if c is not None:
                self.end_and_clear(c, "track_dropped")
        return observed

    def _locate(self, pos: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(voxel id or -1 outside the world, on the ground at a pad, in its landing layer or above it) (K18)."""
        g = self.grid
        idx = np.floor(pos[:, :3] / np.array(g.voxel_size))
        ok = ((idx >= 0) & (idx < np.array(g.shape))).all(axis=1)
        i = np.where(ok[:, None], idx, 0).astype(np.int64)
        col = i[:, 0] * g.ny + i[:, 1]
        layer = self._landing[col]
        low = (layer == 0) | (np.abs(pos[:, 2] - self._landing_z[col]) <= self.params.on_pad_max_m)
        return np.where(ok, col * g.nz + i[:, 2], -1), ok & (i[:, 2] == layer) & low, ok & (i[:, 2] >= layer)

    def vids_of_points(self, pos: np.ndarray) -> list[int]:
        """Voxels with a detection in them, for the clear rule. An object above the world or, by measurement
        noise, below the ground counts in the top or ground voxel: the column it is over is not clear."""
        if len(pos) == 0:
            return []
        pos = pos.copy()
        np.clip(pos[:, 2], 0.0, (self.grid.nz - 0.5) * self.grid.sz, out=pos[:, 2])
        vids = self._locate(pos)[0]
        return np.unique(vids[vids >= 0]).tolist()

    def _absorb(self, a: Actor) -> None:
        """The report an actor made since the last tick counts as its last observation in the calls that depend
        on where it is (hold, release, end). The tick still ingests it."""
        r = a.pending_report
        if r is not None:
            vids, ground, _ = self._locate(np.array([r[:3]]))
            a.pos = r
            a.obs_vid = int(vids[0])
            a.on_ground = bool(ground[0])
            a.last_seen = self.now

    # ---- step 3
    def _lost(self, a: Actor) -> None:
        self._set_actor_state(a, LOST, "link_timeout")
        a.deadline = 0
        if a.station is not None:
            self._leave_station(a)
        for c in list(a.claims.values()):
            if c.state is REQUESTED:
                self._cancel(c, "actor_lost", -EBUSY)
            elif c.state in (ACCEPTED, ACTIVATED, NONCONFORMING):
                self.make_contingent(c, "actor_lost")

    def _given_up(self, a: Actor) -> bool:
        """K8 for a LOST actor without claims: gone from radar, or silent for so long that its slot is taken back
        whether its drone still flies or not."""
        now, p = self.now, self.params
        if now - a.last_call > p.link_timeout + p.uncovered_timeout:
            return True
        return a.obs_vid >= 0 and bool(self.coverage[a.obs_vid]) and now - a.last_seen >= p.clear_ticks

    # ---- step 5
    def _hold_rows(self, c: Claim, vid: int) -> None:
        ix, iy, iz = self.grid.unvid(vid)
        t0, t1 = self.now, self.now + self.params.hold_ttl
        rows = [(ix, iy, iz, t0, t1)]
        if iz + 1 in self.params.free_layers:
            rows.append((ix, iy, iz + 1, t0, t1))
        c.request = np.array(rows, dtype=np.int32)      # kept to extend the hold

    def _take_hold(self, c: Claim, extension: bool) -> dict[int, int]:
        """Inserts the volumes of a hold (K4d). Returns the claims that were cut."""
        a, rows, cut = c.owner, c.request, {}
        for i, vid in enumerate(self.grid.vids(rows).tolist()):
            for cid, n in self.space.take(c.id, rows[i:i + 1], HoldProtected(
                    self.claims, a, extension, vid == a.obs_vid)).items():
                cut[cid] = cut.get(cid, 0) + n
        return cut

    def _extend_holds(self) -> None:
        t0, t1 = self.now, self.now + self.params.hold_ttl
        for a in list(self._holding.values()):
            c = a.hold_claim
            rows = c.request
            rows[:, 3] = t0
            rows[:, 4] = t1
            cut = self._take_hold(c, True)
            if cut:
                self._revoke_for_hold(c, cut)
        self._process_emptied("revoked")

    def _revoke_for_hold(self, hold: Claim, cut: dict[int, int]) -> int:
        """SIG_REVOKE to the owners of claims cut by a hold volume (5.3). Returns how many were signalled."""
        owners = {}
        for cid in cut:
            c = self.claims.by_id[cid]
            if self.space.count_of(cid) == 0:
                self._emptied.append(c)
            if c.owner is self.kernel_owner or c.owner is hold.owner or cid in hold.notified:
                continue
            hold.notified.add(cid)
            owners[c.owner.uid] = c.owner
        for o in owners.values():
            self.raise_signal(o, SIG_REVOKE, "hold", hold.owner.id)
        return len(owners)

    def _update_keepouts(self) -> None:
        hooks = [m.on_unknown_track for m in self._modules if getattr(m, "on_unknown_track", None) is not None]
        if not hooks:
            return
        for t in self.tracks.unknown.values():
            parts = [as_volume_array(h(t.as_tuple())) for h in hooks]
            rows = np.concatenate(parts)
            rows = rows[self.grid.in_bounds_mask(rows) & (rows[:, 4] > self.now)]
            np.maximum(rows[:, 3], self.now, out=rows[:, 3])
            c = self.keepouts.get(t.id)
            if c is None:
                if len(rows) == 0:
                    continue
                c = self.new_kernel_claim(CLAIM_EMERGENCY | CLAIM_KEEPOUT, "keepout")
                if c is None:
                    continue
                self.keepouts[t.id] = c
                self.log(EV_KEEPOUT, 0, c.id, {"track": t.id, "n": len(rows)})
            else:
                self.space.remove(c.id)
            self.kernel_take(c, rows, "keepout", None, moved=True)
        self._process_emptied("revoked")

    def new_kernel_claim(self, flags: int, reason: str) -> Optional[Claim]:
        """A claim owned by init, without descriptor; never expires by time (it is refreshed or removed)."""
        c = self.claims.alloc(self.kernel_owner, flags)
        if c is None:
            self._table_full("claims", INIT)
            return None
        c.t0 = self.now
        self.space.freeze(c.id)
        self._set_claim_state(c, ACCEPTED, reason)
        return c

    def kernel_take(self, kc: Claim, rows: np.ndarray, cause: str, subject: Optional[Actor],
                    allied: Collection[int] = (), protected: Optional[Collection[int]] = None,
                    moved: bool = False) -> bool:
        """K4c: takes from ordinary claims, is clipped around protected ones; tells the owners of all of them.
        `subject` is the actor the volume is about: its own frozen claims are no reason to signal it. `allied`:
        see SpaceTable.take. `moved`: `rows` is the whole volume, and it may have left voxels it had before.
        Returns whether it was clipped around another claim."""
        by_id = self.claims.by_id
        where: dict[int, set[int]] = {}
        cut = self.space.take(kc.id, rows, self._kernel_protected if protected is None else protected, allied, where)
        for cid, vids in where.items():
            c = by_id[cid]
            if cid in cut and self.space.count_of(cid) == 0:
                self._emptied.append(c)
            a = c.owner
            known = kc.held.get(cid)
            if known is not None:
                known[1].update(vids)
                continue
            if a is self.kernel_owner or (a is subject and cid not in cut) or a.state is DOWN or a.state is A_FREE:
                continue
            kc.held[cid] = (a, vids)
            self.raise_signal(a, SIG_HOLD, cause)
            if cid in cut:
                self.raise_signal(a, SIG_REVOKE, cause)
        if moved and kc.held:
            self.resume_outside(kc, self.grid.vids(rows))
        return len(where) > len(cut)

    def resume_outside(self, kc: Claim, vids: Collection[int]) -> None:
        """SIG_RESUME to the actors held because of `kc` in voxels of which none is left in `vids`."""
        if not kc.held:
            return
        now_in = set(vids.tolist()) if isinstance(vids, np.ndarray) else set(vids)
        gone = [cid for cid, (_, at) in kc.held.items() if now_in.isdisjoint(at)]
        freed = {}
        for cid in gone:
            a = kc.held.pop(cid)[0]
            freed[a.uid] = a
        still = {a.uid for a, _ in kc.held.values()}
        for uid, a in freed.items():
            if uid not in still:
                self.raise_signal(a, SIG_RESUME, "resume")

    # ---- weather (K17)
    def _closed_by_weather(self, a: Actor, vols: np.ndarray) -> bool:
        return any(w.closed_to(a) and w.inside(vols).any() for w in self._notices)

    def _update_weather(self) -> None:
        """Notices that start or end in this tick."""
        now = self.now
        for w in list(self._notices):
            if now >= w.t1:
                self._notices.remove(w)
                self.names.remove(w.name)
                self._log_weather(w, "end", {})
            elif w.started:
                if w.spared:
                    self._cut_weather(w, w.spared)
            elif now >= w.t0:
                w.started = True
                self._log_weather(w, "start", self._cut_weather(w, list(self.claims.by_id)))

    def _cut_weather(self, w: Notice, cids: list[int]) -> dict[int, Actor]:
        """Takes the box from these claims until the end of the notice. Returns the owners sent SIG_REVOKE."""
        space = self.space
        revoked: dict[int, Actor] = {}
        w.spared = []
        for cid in cids:
            c = self.claims.by_id.get(cid)
            if c is None or c.state is REQUESTED or c.flags & PROTECTED_FLAGS or not w.closed_to(c.owner):
                continue
            if c.protected():
                w.spared.append(cid)
                continue
            a = c.owner
            here = a.obs_vid if a.pos is not None and not a.on_ground and self._occupies(a, c) else -1
            # What is stored now ends after `now`, so everything in the box before t1 is in [t0, t1).
            if not space.remove_until(cid, w.box, w.t1):
                continue
            if here >= 0 and space.occupied_at(here, self.now) == 0:      # it cannot leave its voxel at once
                until = self.now + self.params.conform_grace + 1
                space.take(cid, np.array([(*self.grid.unvid(here), self.now, until)], dtype=np.int32), Everything())
            if space.count_of(cid) == 0:
                self._emptied.append(c)
            if a.state is not DOWN and a.state is not A_FREE:
                revoked[a.uid] = a
        for a in revoked.values():
            self.raise_signal(a, SIG_REVOKE, "weather")
        return revoked

    def _log_weather(self, w: Notice, phase: str, signalled: dict[int, Actor]) -> None:
        self.log(EV_WEATHER, 0, 0, {"id": w.id, "phase": phase, "box": w.box, "t0": w.t0, "t1": w.t1,
                                    "wind": w.wind, "actors": [a.id for a in signalled.values()]})

    # ---- step 6
    def _process_emptied(self, reason: str) -> None:
        """Claims without any interval left: over, unless their drone is in the air and in no other claim."""
        while self._emptied:
            todo, self._emptied = self._emptied, []
            for c in todo:
                a = c.owner
                if c.id not in self.claims.by_id or self.space.count_of(c.id) or c is a.hold_claim \
                        or a is self.kernel_owner or c.state in (NONCONFORMING, CONTINGENT):
                    continue
                if c.state is ACTIVATED and a.pos is not None and not a.on_ground \
                        and conformance.inside_own_claim(self, a) is None:
                    self.make_nonconforming(c, "no_volume_left")
                    self.raise_signal(a, SIG_CONFORM, "conform")
                else:
                    self.end_and_clear(c, reason)

    def _reaper(self) -> None:
        """Spec 4.5."""
        limit = self.now - self.params.reap_ttl
        for z in list(self.actors.zombies.values()):
            if z.reap:
                self._reap(z, INIT, True)
            elif z.down_tick <= limit or z.parent.state in (DOWN, LOST, A_FREE):
                z.parent.zombies.pop(z.uid, None)
                z.parent = self.init
                self.init.zombies[z.uid] = z
                z.reap = True

    def _reap(self, z: Actor, by: int, reparented: bool) -> None:
        self.log(EV_ACTOR_REAPED, z.id, 0, {"by": by, "reparented": reparented, "code": z.exit_code})
        self.actors.free(z)

    # ---- step 9
    def _decide(self) -> tuple[int, int]:
        clock, budget, times = self._clock, self.params.claim_budget_s, self.decision_times
        decided = accepted = 0
        start = t = clock()
        while decided < self.params.claims_per_tick and t - start < budget:
            c = self.scheduler.pop()
            if c is None:
                break
            a = c.owner
            result, conflicts, n = self._decide_one(a, c)
            self.scheduler.decided(a)
            decided += 1
            self.log(EV_CLAIM_DECISION, a.id, c.id, {
                "result": result, "flags": c.flags, "n": n, "waited": self.now - c.request_tick,
                "conflicts": [list(x) for x in conflicts[:4]]})
            if result == 0:
                accepted += 1
                a.claims_accepted += 1
                c.request = None
                self._set_claim_state(c, ACCEPTED, "granted")
            else:
                a.claims_rejected += 1
                self._remove_request(c, errname(result), result)
            t_end = clock()
            times.append(t_end - t)
            t = t_end
        return decided, accepted

    def _decide_one(self, a: Actor, c: Claim) -> tuple[int, list, int]:
        """(0 or -errno, conflicts, number of volumes). On 0 the volumes are in the space table (K4, K14)."""
        now, space, by_id = self.now, self.space, self.claims.by_id
        vols = c.request
        if vols[:, 3].min() < now:
            vols = vols[vols[:, 4] > now]
            np.maximum(vols[:, 3], now, out=vols[:, 3])
        n = len(vols)
        if n == 0:
            return -EINVAL, [], 0
        for m in self._modules:
            hook = getattr(m, "on_claim_request", None)
            if hook is not None:
                veto = hook(a.id, vols)
                if veto:
                    return -abs(int(veto)), [], n
        own = a.claims
        if not c.flags & CLAIM_EMERGENCY and self._closed_by_weather(a, vols):
            return -EACCES, [], n
        if c.flags & CLAIM_EMERGENCY:
            over = space.overlapping(vols, own)
            loses = {cid for cid in over if cid != STATIC and not by_id[cid].protected()}
            conflicts = space.conflicts(vols, own.keys() | loses) if len(loses) < len(over) else []
        else:
            loses = ()
            conflicts = space.conflicts(vols, own)
        if conflicts:
            return -EBUSY, conflicts, n
        if space.size() + n > self.limits.nr_intervals:
            self._table_full("space", a.id)
            return -EAGAIN, [], n
        if loses or len(own) > 1:
            revoked = {}
            for cid in space.take(c.id, vols):
                x = by_id[cid]
                if space.count_of(cid) == 0:
                    self._emptied.append(x)
                if x.owner is not a:
                    revoked[x.owner.uid] = x.owner
            for o in revoked.values():
                self.raise_signal(o, SIG_REVOKE, "emergency", a.id)
        else:
            space.insert(c.id, vols)
        c.t0 = int(vols[:, 3].min())
        a.voxel_seconds += int((vols[:, 4] - vols[:, 3]).sum()) * self.params.tick_s
        return 0, conflicts, n

    # ==== transitions =================================================================================
    def log(self, kind: str, actor: int, claim: int, detail: dict) -> None:
        self.events.emit(self.now, kind, actor, claim, detail)

    def _table_full(self, table: str, caller: int) -> None:
        self.log(EV_TABLE_FULL, caller, 0, {"table": table})

    def _log_release(self, c: Claim, from_tick: Optional[int], n: int) -> None:
        self.log(EV_CLAIM_RELEASE, c.owner.id, c.id, {"from_tick": from_tick, "n": n})

    def _set_actor_state(self, a: Actor, to: ActorState, reason: str) -> None:
        frm, a.state = a.state, to
        self.log(EV_ACTOR_STATE, a.id, 0, {"from": frm.name, "to": to.name, "reason": reason})
        if frm is HOLDING:                              # LOST or DOWN; _leave_hold has cleared it otherwise
            self._holding.pop(a.uid, None)
            a.hold_claim = None

    def _set_claim_state(self, c: Claim, to: ClaimState, reason: str) -> None:
        frm, c.state = c.state, to
        self.log(EV_CLAIM_STATE, c.owner.id, c.id, {"from": frm.name, "to": to.name, "reason": reason,
                                                    "flags": c.flags})

    def raise_signal(self, a: Actor, sig: int, cause: str, by: int = 0) -> None:
        if a.state is DOWN or a.state is A_FREE:
            return
        a.signals |= sigmask(sig)
        a.signals_received += 1
        self.log(EV_SIGNAL, a.id, 0, {"sig": sig, "name": SIGNAL_NAMES[sig], "cause": cause, "by": by})
        if a.handlers_mask & sigmask(sig):
            return
        if sig == SIG_END:
            self._end_actor(a, EXIT_KILLED, "sig_end")
        elif sig in (SIG_HOLD, SIG_LAND, SIG_REVOKE):   # K7
            if not a.deadline and a.state is not HOLDING and a.state is not LOST and a is not self.init:
                a.deadline = self.now + self.params.conform_grace
                self.deadlines[a.uid] = a

    def activate(self, c: Claim, reason: str) -> None:
        if c.state is NONCONFORMING:
            del self.nonconforming[c.id]
            c.owner.irregular -= 1
            c.sticky = False
            self._thaw(c)
            if self.space.count_of(c.id) == 0:
                self._emptied.append(c)
        c.activated = True
        self._set_claim_state(c, ACTIVATED, reason)

    def _freeze(self, c: Claim) -> None:
        self.space.freeze(c.id)
        rows = self.space.volumes_of(c.id)
        a = c.owner
        if len(rows) == 0 and a.obs_vid >= 0:           # nothing left, but the drone is somewhere
            rows = np.array([(*self.grid.unvid(a.obs_vid), self.now, self.now)], dtype=np.int32)
        c.frozen, c.frozen_vids, c.frozen_end = rows, self.grid.vids(rows), rows[:, 4].copy()
        c.renewed = False

    def _thaw(self, c: Claim) -> None:
        """Conforming again: the claim has its original volumes, without the time it was given while frozen."""
        if c.renewed:
            self.space.remove(c.id)
        self.space.unfreeze(c.id)
        if c.renewed:
            self.space.take(c.id, c.frozen[c.frozen[:, 4] > self.now], Everything())
        c.frozen = c.frozen_vids = c.frozen_end = None
        self.resume_outside(c, ())

    def make_nonconforming(self, c: Claim, reason: str) -> None:
        self._freeze(c)
        c.since = self.now
        c.owner.irregular += 1
        self.nonconforming[c.id] = c
        self._set_claim_state(c, NONCONFORMING, reason)
        conformance.renew(self, c)

    def make_contingent(self, c: Claim, reason: str) -> None:
        a = c.owner
        if c.state is NONCONFORMING:
            del self.nonconforming[c.id]
        else:
            self._freeze(c)
            a.irregular += 1
        self._set_claim_state(c, CONTINGENT, reason)
        g = self.contingencies.get(a.uid)
        if g is None:
            g = self.contingencies[a.uid] = conformance.Contingency(a)
        g.join(c, c.frozen_vids.tolist(), self.now)
        conformance.renew(self, c)

    def resolve(self, a: Actor, reason: str, keep: bool = True) -> None:
        """K8: the actor is where it is safe. CONTINGENT claims end; NONCONFORMING ones are conforming again
        (`keep`, on a pad) or end as well (hold)."""
        for c in list(a.claims.values()):
            if c.state is NONCONFORMING and keep:
                self.activate(c, reason)
            elif c.state in (NONCONFORMING, CONTINGENT):
                self.end_and_clear(c, reason)

    def end_and_clear(self, c: Claim, reason: str) -> None:
        """ENDED -> CLEARED: the volumes are gone and the slot is free."""
        was = c.state
        if was is not ENDED:
            self._set_claim_state(c, ENDED, reason)
        self.space.remove(c.id)
        self.space.unfreeze(c.id)
        self._set_claim_state(c, CLEARED, reason)
        a = c.owner
        self._drop_descriptor(c)
        self.claims.free(c)
        self._leave_hold(c)
        if was is NONCONFORMING:
            del self.nonconforming[c.id]
            a.irregular -= 1
        elif was is CONTINGENT:
            a.irregular -= 1
            g = self.contingencies[a.uid]
            del g.claims[c.id]
            if not g.claims:
                del self.contingencies[a.uid]
                if g.volume is not None and g.volume.id in self.claims.by_id:
                    self.end_and_clear(g.volume, reason)
        self.resume_outside(c, ())
        if a is self.kernel_owner:
            if c.flags & CLAIM_KEEPOUT:
                for tid in [t for t, x in self.keepouts.items() if x is c]:
                    del self.keepouts[tid]
            elif c.flags & CLAIM_CONTINGENCY:
                for g in self.contingencies.values():
                    if g.volume is c:                   # cleared by authority while the cause remains
                        g.volume = None
        elif a.state is LOST and not a.claims:
            self._set_down(a, EXIT_LOST, "lost_cleared")

    def _leave_hold(self, c: Claim) -> None:
        a = c.owner
        if a.hold_claim is c:
            a.hold_claim = None
            self._holding.pop(a.uid, None)
            if a.state is HOLDING:
                self._set_actor_state(a, FLYING, "hold_released")

    def _drop_descriptor(self, c: Claim, error: Optional[int] = None) -> None:
        if c.cd >= 0:
            c.owner.cds[c.cd] = error
            c.cd = -1

    def _remove_request(self, c: Claim, reason: str, error: Optional[int]) -> None:
        self._set_claim_state(c, ENDED, reason)
        self._drop_descriptor(c, error)
        self.claims.free(c)

    def _cancel(self, c: Claim, reason: str, error: Optional[int] = None) -> None:
        self.scheduler.cancel(c)
        self._remove_request(c, reason, error)

    def _end_actor(self, a: Actor, code: int, reason: str) -> None:
        """K9: end() and the default action of SIG_END."""
        self._absorb(a)
        airborne = a.pos is not None and not a.on_ground
        self._set_down(a, code, reason)
        for c in list(a.claims.values()):
            self._drop_descriptor(c)
            if c.state is REQUESTED:
                self._cancel(c, reason)
            elif not airborne:
                self.end_and_clear(c, reason)
            elif c.state is NONCONFORMING or \
                    (c.state in (ACCEPTED, ACTIVATED) and (c.activated or c.flags & CLAIM_HOLD)):
                self.make_contingent(c, reason)
            elif c.state is ACCEPTED:
                self.end_and_clear(c, reason)
            # CONTINGENT stays as it is; ENDED runs out by time
        self._process_emptied("revoked")

    def _set_down(self, a: Actor, code: int, reason: str) -> None:
        a.exit_code = code
        a.down_tick = self.now
        a.pending_report = None
        self._cancel_alarm(a)
        a.deadline = a.signals = 0
        if a.reg is not None:
            del self._serials[a.reg["serial"]]
        self.log(EV_ACTOR_END, a.id, 0, {"code": code, "airborne": a.pos is not None and not a.on_ground})
        self._set_actor_state(a, DOWN, reason)
        if a.station is not None:
            self._leave_station(a)
        self.tracks.forget_actor(a.id)
        self.actors.down(a)
        self.raise_signal(a.parent, SIG_CHILD, "child", a.id)

    # ==== helpers =====================================================================================
    def _occupies(self, a: Actor, c: Claim) -> bool:
        return a.obs_vid >= 0 and self.space.occupied_at(a.obs_vid, self.now) == c.id

    def _covered(self, a: Actor) -> bool:
        """The actor is where one of its claims says, or in what is left of one it released."""
        if conformance.inside_own_claim(self, a) is not None:
            return True
        c = self.claims.by_id.get(self.space.occupied_at(a.obs_vid, self.now)) if a.obs_vid >= 0 else None
        return c is not None and c.owner is a and c.state is ENDED

    @staticmethod
    def _free_descriptor(a: Actor) -> int:
        try:
            return a.cds.index(None)
        except ValueError:
            return -1

    @staticmethod
    def _descriptor(a: Actor, cd):
        """Claim, the -errno of a refused request, or None for a bad descriptor."""
        if not _is_int(cd) or not 0 <= cd < len(a.cds):
            return None
        return a.cds[cd]

    def _add_name(self, name: str, record: dict) -> int:
        r = self.names.add(name, record)
        if r == -EAGAIN:
            self._table_full("names", 0)
        return r

    def _box(self, box) -> Optional[tuple]:
        """A well-formed, non-empty voxel box inside the world, as a tuple of ints; else None."""
        if not isinstance(box, (tuple, list, np.ndarray)) or len(box) != 6 or not all(_is_int(v) for v in box):
            return None
        box = tuple(int(v) for v in box)
        for lo, hi, n in zip(box[:3], box[3:], self.grid.shape):
            if not 0 <= lo < hi <= n:
                return None
        return box

    @staticmethod
    def _box_rows(box: tuple, t0: int, t1: int) -> np.ndarray:
        ix0, iy0, iz0, ix1, iy1, iz1 = box
        idx = np.indices((ix1 - ix0, iy1 - iy0, iz1 - iz0)).reshape(3, -1).T
        rows = np.empty((len(idx), 5), dtype=np.int32)
        rows[:, :3] = idx + (ix0, iy0, iz0)
        rows[:, 3] = t0
        rows[:, 4] = t1
        return rows

    def _target_volumes(self, a: Actor, target):
        """The volumes of a claim target as a private (N, 5) int32 copy, or a -errno."""
        limit = self.limits.max_volumes_per_claim
        if isinstance(target, str):
            target = self._name_volumes(target)
            if isinstance(target, int):
                return target
        if isinstance(target, np.ndarray):
            if target.ndim != 2 or target.shape[1] != 5 or target.dtype.kind not in "iu":
                return -EINVAL
            v = target
        else:
            try:
                rows = list(target)
                if len(rows) > limit or not all(len(r) == 5 and all(map(_is_int, r)) for r in rows):
                    return -EINVAL
                v = np.array(rows, dtype=np.int64).reshape(-1, 5)
            except (TypeError, OverflowError):
                return -EINVAL
        if not 0 < len(v) <= limit:
            return -EINVAL
        lo, hi, g = v.min(axis=0).tolist(), v.max(axis=0).tolist(), self.grid
        if min(lo[:3]) < 0 or hi[0] >= g.nx or hi[1] >= g.ny or hi[2] >= g.nz \
                or lo[3] < self.now or hi[4] > self.now + self.limits.max_horizon or (v[:, 3] >= v[:, 4]).any():
            return -EINVAL
        f = a.geofence
        if f is not None and (lo[0] < f[0] or lo[1] < f[1] or lo[2] < f[2]
                              or hi[0] >= f[3] or hi[1] >= f[4] or hi[2] >= f[5]):
            return -EPERM
        return np.array(v, dtype=np.int32)

    def _name_volumes(self, name: str):
        """K10."""
        rec = self.names.get(name)
        if rec is None:
            return -EINVAL if name == NAME_TRACKS else -ENOENT
        if rec["kind"] == "pad":
            ix, iy, iz = self.grid.voxel_of(*rec["position"])
            box = (ix, iy, iz, ix + 1, iy + 1, self.grid.nz)
        elif rec["kind"] in ("nofly", "corridor"):
            box = rec["box"]
        else:
            return -EINVAL
        return self._box_rows(box, self.now, self.now + self.params.hold_ttl)
