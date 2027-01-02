"""Access manager (AIOS 3.8): the vendor is the privilege group, and a person confirms what cannot be undone.

Mounted for kind "access", `check` is asked before every system call:
  - a caller whose number the OS did not give out at `connect`, or that has ended, may only connect. The vendor is
    the one the OS noted at `connect`; the one in the message counts for nothing;
  - a reservation with the emergency flag needs the privilege "emergency";
  - the table of all tracks needs "read_all" (others read `state.tracks`, which leaves out what is not theirs);
  - ops for the operator, and registering a device, need "operator".

Ops of kind "access":
  share / unshare {vendor}                 that vendor may read the caller's tracks and reservations
  Operator, asks for permission first:
  take_space {agent}                       order an airborne UAV to hold: it loses the rest of its reservation
  land {agent}                             order it to land
  close_area {name, box}                   box in cells; asked only if something in it is reserved
  set_group {vendor, privileges}
  delete_history {before} / rollback {name, version | time} / overwrite {name, data, ...}    on the storage manager
  log {}                                   the requests and the answers
Mounted for kind "state":
  tracks {region}                          -> {"tracks", "hidden": how many are of vendors that do not share}
  reservation {rid}                        -> {"vendor", "volumes"}

What happens by itself asks nobody: emergencies, closures for wind or failure, the end of a time slice (it was
agreed when the slice was granted).
"""
from __future__ import annotations

from operator import index
from typing import Callable, Iterable, Optional

from spatialos.kernel.calls import CLAIM_EMERGENCY, NAME_TRACKS, TRK_ACTOR, ActorState, ClaimState
from spatialos.kernel.errno import EACCES, EINVAL, ENOENT, ENOSYS, EPERM
from spatialos.kernel.signals import SIG_HOLD, SIG_LAND
from spatialos.kernel.space_table import FOREVER

from sos.queries import Query, Response

PRIVILEGES = frozenset({"emergency", "operator", "read_all"})
STORAGE = {"delete_history": "delete", "rollback": "rollback", "overwrite": "write"}
OPERATOR_OPS = {"take_space", "land", "close_area", "set_group", "log", *STORAGE}
STATE_OPS = ("tracks", "reservation")
EV_PERMISSION = "permission"


def auto_operator(request: dict) -> bool:
    """Stands in for the person in simulation: yes, except for a UAV in its take-off or landing column, where it is
    safest to let it finish."""
    return request.get("state") != ActorState.COMMITTED.name


class AccessManager:
    """`operator(request) -> True | False | None`: the person's answer, None as long as there is none (the call stays
    queued). `privileges`: vendor -> names out of PRIVILEGES."""

    def __init__(self, os, privileges: Optional[dict[int, Iterable[str]]] = None,
                 operator: Callable[[dict], Optional[bool]] = auto_operator, storage=None) -> None:
        self._os, self._kernel = os, os.kernel
        self._operator, self._storage = operator, storage
        self.groups: dict[int, frozenset] = {}
        for vendor, names in (privileges or {}).items():
            self._set(vendor, names)
        self._shared: set[tuple[int, int]] = set() # (owner, reader)
        self.log: list[dict] = []

    def _set(self, vendor: int, names: Iterable[str]) -> None:
        names = frozenset(names)
        if not names <= PRIVILEGES:
            raise ValueError(f"unknown privilege: {', '.join(names - PRIVILEGES)}")
        self.groups[int(vendor)] = names

    def has(self, vendor: int, privilege: str) -> bool:
        return privilege in self.groups.get(vendor, ())

    def may_read(self, reader: int, owner: int) -> bool:
        return reader == owner or (owner, reader) in self._shared or self.has(reader, "read_all")

    def _vendor(self, agent) -> Optional[int]:
        """Of a connected agent, by the OS's own record; None for any other number (the kernel's own agent, too)."""
        a = self._kernel.actors.get(agent)
        return None if a is None or a.state in (ActorState.DOWN, ActorState.FREE) else self._os.vendors.get(agent)

    # ---- before every call ---------------------------------------------------------------------------
    def check(self, q: Query, now: int) -> int:
        what = (q.kind, q.op)
        vendor = self._vendor(q.agent)
        if vendor is None:
            return 0 if what == ("access", "connect") and q.agent == 0 else -EPERM
        q.vendor = vendor
        if what == ("space", "reserve"):
            try:
                flags = index(q.args.get("flags", 0))      # what the kernel takes for a number, numpy's included
            except TypeError:
                return -EINVAL
            return -EPERM if flags & CLAIM_EMERGENCY and not self.has(vendor, "emergency") else 0
        if what == ("state", "read"):
            return -EACCES if q.args.get("name") == NAME_TRACKS and not self.has(q.vendor, "read_all") else 0
        if (q.kind == "access" and q.op in OPERATOR_OPS) or what == ("device", "register"):
            return 0 if self.has(q.vendor, "operator") else -EPERM
        return 0

    # ---- the module ----------------------------------------------------------------------------------
    def execute(self, q: Query, now: int) -> Optional[Response]:
        if q.op not in OPERATOR_OPS and q.op not in STATE_OPS and q.op not in ("share", "unshare"):
            return Response(-ENOSYS)
        try:
            if q.op in STORAGE:
                return self._on_storage(q)
            return getattr(self, f"_op_{q.op}")(q, q.args, now)
        except (KeyError, TypeError, ValueError) as e:
            return Response(-EINVAL, f"{type(e).__name__}: {e}")

    def ask_permission(self, q: Query, **about) -> Optional[bool]:
        request = {"step": self._os.now, "op": q.op, "vendor": q.vendor, "agent": q.agent, **about}
        answer = self._operator(request)
        if answer is not None:
            request["granted"] = bool(answer)
            self.log.append(request)
            self._kernel.log(EV_PERMISSION, q.agent, 0, request)
        return answer

    def _confirmed(self, q: Query, act: Callable[[], Response], **about) -> Optional[Response]:
        answer = self.ask_permission(q, **about)
        return None if answer is None else act() if answer else Response(-EACCES, "the operator said no")

    def _op_share(self, q, args, now):
        self._shared.add((q.vendor, int(args["vendor"])))
        return Response(0, {})

    def _op_unshare(self, q, args, now):
        self._shared.discard((q.vendor, int(args["vendor"])))
        return Response(0, {})

    def _op_log(self, q, args, now):
        return Response(0, list(self.log))

    def _op_set_group(self, q, args, now):
        names = frozenset(args["privileges"])
        if not names <= PRIVILEGES:
            return Response(-EINVAL, "unknown privilege")

        def act():
            self._set(args["vendor"], names)
            return Response(0, {})
        return self._confirmed(q, act, target_vendor=int(args["vendor"]), privileges=sorted(names))

    def _order(self, q, args, sig: int):
        a = self._kernel.actors.get(args["agent"])
        if a is None or a.state in (ActorState.DOWN, ActorState.FREE) or a is self._kernel.init:
            return Response(-ENOENT)

        def act():
            self._kernel.raise_signal(a, sig, "authority", q.agent)
            return Response(0, {})
        if a.pos is None or a.on_ground:
            return act()                           # nothing flies: the reservation can be made again
        return self._confirmed(q, act, target=a.id, state=a.state.name)

    def _op_take_space(self, q, args, now):
        return self._order(q, args, SIG_HOLD)

    def _op_land(self, q, args, now):
        return self._order(q, args, SIG_LAND)

    def _op_close_area(self, q, args, now):
        k = self._kernel
        box = k._box(args["box"])
        if box is None:
            return Response(-EINVAL, "box")
        inside = k.space.overlapping(k._box_rows(box, now, FOREVER))
        by_id = k.claims.by_id
        rids = sorted(c for c in inside if c > 0 and by_id[c].owner is not k.kernel_owner)

        def act():
            r = k.add_zone(args["name"], box, "nofly")
            return Response(r, None if r else {"rids": rids})
        return self._confirmed(q, act, box=list(box), reserved=len(rids)) if rids else act()

    def _on_storage(self, q):
        if self._storage is None:
            return Response(-ENOSYS)
        about = {k: v for k, v in q.args.items() if k in ("before", "name", "version", "time")}
        return self._confirmed(q, lambda: self._storage.execute(
            Query("storage", STORAGE[q.op], q.args, q.agent, 0), self._os.now), **about)

    # ---- whose data may be read ----------------------------------------------------------------------
    def _op_tracks(self, q, args, now):
        region, tracks = args["region"], self._kernel.tracks
        if not tracks.region_ok(region):
            return Response(-EINVAL, "region")
        vendors, out, hidden = self._os.vendors, [], 0
        for t in tracks.read(region):
            # an object nobody reports is a danger to all
            if t[TRK_ACTOR] == 0 or self.may_read(q.vendor, vendors.get(t[TRK_ACTOR], 0)):
                out.append(t)
            else:
                hidden += 1
        return Response(0, {"tracks": out, "hidden": hidden})

    def _op_reservation(self, q, args, now):
        c = self._kernel.claims.by_id.get(args["rid"])
        if c is None or c.state is ClaimState.REQUESTED or c.owner is self._kernel.kernel_owner:
            return Response(-ENOENT)
        owner = self._os.vendors.get(c.owner.id, 0)
        if not self.may_read(q.vendor, owner):
            return Response(-EACCES)
        return Response(0, {"vendor": owner, "volumes": self._kernel.space.volumes_of(c.id).tolist()})
