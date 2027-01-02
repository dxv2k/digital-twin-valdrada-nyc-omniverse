"""Device manager (AIOS 3.7): one description for every device, parameters checked before use, a table in use / limit.

Ops of kind "device":
  register  {name, type, limit, params?, shared?}   a description without a driver          -> {}
  call      {device, params?, duration?}   a turn of `duration` steps (default 1)  -> {"lease", "until", "value"}
  release   {lease}                        ends the turn early                     -> {}
  dock      {station}                      a charging bay (the PoC's stations)     -> {}
  undock    {}
  table     {}                             -> {device: {"type", "in_use", "limit"}}

A turn that is under way can be joined with the same parameters (`shared`), but not once a call with others waits for the
device: that call waits for the turns it found, at most `max_duration` steps, and not for those that join later.

A call to a device at its limit stays queued and the scheduler goes on to the next one without such a conflict.
The queue is that of the scheduler: its policy decides who gets the next bay.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import count
from typing import Any, Callable, Optional

from spatialos.kernel.calls import NAME_PADS, NAME_SENSORS, SYS_DOCK, SYS_UNDOCK, ActorState
from spatialos.kernel.errno import EBADF, EEXIST, EINVAL, ENOENT, ENOSYS, EPERM

from sos.queries import Query, Response

GONE = (ActorState.FREE, ActorState.DOWN, ActorState.LOST)
TYPES = {"number": (int, float), "integer": (int,), "string": (str,), "boolean": (bool,)}


@dataclass(slots=True)
class Device:
    """`params`: name -> {"type": number | integer | string | boolean, "min", "max", "enum", "required": True}.
    `driver(params, now)`: the value of a call. `test()`: False if the device does not answer; asked when it is
    registered. `shared`: a call with the parameters of a turn that is under way joins it (one observation, many
    readers) and does not count against the limit."""

    name: str
    type: str
    limit: int
    params: dict = field(default_factory=dict)
    shared: bool = False
    driver: Optional[Callable[[dict, int], Any]] = None
    test: Optional[Callable[[], bool]] = None
    max_duration: int = 600

    def wrong(self, params: dict) -> Optional[str]:
        """What is wrong with the parameters of a call."""
        for name in params:
            if name not in self.params:
                return f"{name}: unknown parameter"
        for name, rule in self.params.items():
            if name not in params:
                if rule.get("required", True):
                    return f"{name}: missing"
                continue
            v, kind = params[name], rule["type"]
            if not isinstance(v, TYPES[kind]) or isinstance(v, bool) != (kind == "boolean"):
                return f"{name}: not a {kind}"
            if "enum" in rule and v not in rule["enum"]:
                return f"{name}: not one of {rule['enum']}"
            if kind in ("number", "integer") and not rule.get("min", v) <= v <= rule.get("max", v):
                return f"{name}: {v} outside {rule.get('min')} .. {rule.get('max')}"
        return None


@dataclass(slots=True)
class Lease:
    device: Device
    actor: Any                                     # the kernel's record of the agent
    params: dict
    until: int
    value: Any
    joined: bool


class DeviceManager:
    def __init__(self, os) -> None:
        """Takes over the PoC's places and sensors: one device per landing place and per radar tower. Charging bays
        stay with the kernel's stations, which know who stands on them."""
        self._kernel = os.kernel
        self.devices: dict[str, Device] = {}
        self.in_use: dict[str, int] = {}
        self._leases: dict[int, Lease] = {}
        self._waited_for: dict[str, int] = {}      # device -> last step in which a call with other parameters waited
        self._ids = count(1)
        for name, rec in os.kernel.names._records.items():
            if name.startswith(NAME_SENSORS):
                self.register(self._radar(name, rec))
            elif name.startswith(NAME_PADS):
                self.register(Device(name, "landing place", 1))

    def _radar(self, name: str, rec: dict) -> Device:
        """A radar tower: the positions of what is in its range, without saying whose they are."""
        (x, y, z), r, tracks = rec["position"], rec["range"], self._kernel.tracks

        def scan(params: dict, now: int) -> list:
            seen = tracks.read((x - r, y - r, z - r, x + r, y + r, z + r))
            return [t[2:5] for t in seen if (t[2] - x) ** 2 + (t[3] - y) ** 2 + (t[4] - z) ** 2 <= r * r]
        return Device(name, "radar", 1, shared=True, driver=scan)

    def register(self, d: Device) -> int:
        """0 or -errno: -EEXIST, -EINVAL for a description that makes no sense, -ENOENT if the device does not answer."""
        if d.name in self.devices:
            return -EEXIST
        if type(d.limit) is not int or d.limit < 1 or any(r.get("type") not in TYPES for r in d.params.values()):
            return -EINVAL
        if d.test is not None and not d.test():
            return -ENOENT
        self.devices[d.name] = d
        self.in_use[d.name] = 0
        return 0

    # ---- the module ----------------------------------------------------------------------------------
    def execute(self, query: Query, now: int) -> Optional[Response]:
        op = getattr(self, f"_op_{query.op}", None)
        if op is None:
            return Response(-ENOSYS)
        try:
            return op(query, query.args, now)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            return Response(-EINVAL, f"{type(e).__name__}: {e}")

    def step(self, now: int) -> None:
        """Turns that are over, and those of agents that are gone."""
        for i, lease in list(self._leases.items()):
            if now >= lease.until or lease.actor.state in GONE:
                self._end(i)

    def _end(self, i: int) -> None:
        lease = self._leases.pop(i)
        if lease.joined:
            return
        # Somebody who joined the turn and stays longer keeps it going.
        heir = next((x for x in self._leases.values() if x.joined and x.device is lease.device
                     and x.params == lease.params), None)
        if heir is None:
            self.in_use[lease.device.name] -= 1
        else:
            heir.joined = False

    def _op_register(self, q: Query, args: dict, now: int) -> Response:
        return Response(self.register(Device(str(args["name"]), str(args["type"]), args["limit"],
                                             dict(args.get("params", {})), bool(args.get("shared", False)))))

    def _op_call(self, q: Query, args: dict, now: int) -> Optional[Response]:
        d = self.devices.get(args["device"])
        if d is None:
            return Response(-ENOENT)
        actor = self._kernel.actors.get(q.agent)
        if actor is None:
            return Response(-EPERM)
        params, duration = args.get("params", {}), args.get("duration", 1)
        wrong = d.wrong(params)
        if wrong is None and (type(duration) is not int or not 1 <= duration <= d.max_duration):
            wrong = f"duration: 1 .. {d.max_duration} steps"
        if wrong is not None:
            return Response(-EINVAL, wrong)
        running = next((x for x in self._leases.values() if x.device is d and x.params == params),
                       None) if d.shared else None
        if self.in_use[d.name] >= d.limit:         # the next call without a conflict is served instead
            if running is None:
                self._waited_for[d.name] = now
                return None
            if self._waited_for.get(d.name, -2) >= now - 1:        # it asks again in every step
                return None
        value = running.value if running is not None else None if d.driver is None else d.driver(params, now)
        if running is None:
            self.in_use[d.name] += 1
        i = next(self._ids)
        self._leases[i] = Lease(d, actor, params, now + duration, value,
                                running is not None)
        return Response(0, {"lease": i, "until": now + duration, "value": value})

    def _op_release(self, q: Query, args: dict, now: int) -> Response:
        lease = self._leases.get(args["lease"])
        if lease is None or lease.actor is not self._kernel.actors.get(q.agent):
            return Response(-EBADF)
        self._end(args["lease"])
        return Response(0, {})

    def _op_dock(self, q: Query, args: dict, now: int) -> Optional[Response]:
        st = self._kernel._stations.get(args["station"])
        if st is not None and st.taken >= st.bays:
            return None
        r, sig = self._kernel.syscall(q.agent, SYS_DOCK, args["station"])
        self._keep(q.agent, sig)
        return Response(r, None if r else {})

    def _op_undock(self, q: Query, args: dict, now: int) -> Response:
        r, sig = self._kernel.syscall(q.agent, SYS_UNDOCK)
        self._keep(q.agent, sig)
        return Response(r, None if r else {})

    def _keep(self, agent: int, sig: int) -> None:
        """Signals the kernel handed out with the call stay pending for the agent's own next one."""
        a = self._kernel.actors.get(agent)
        if sig and a is not None:
            a.signals |= sig

    def _op_table(self, q: Query, args: dict, now: int) -> Response:
        return Response(0, self.table())

    def table(self) -> dict:
        t = {name: {"type": d.type, "in_use": self.in_use[name], "limit": d.limit}
             for name, d in self.devices.items()}
        t.update({name: {"type": "charging bay", "in_use": st.taken, "limit": st.bays}
                  for name, st in self._kernel._stations.items()})
        return t


def camera(name: str, driver=None) -> Device:
    """A camera looks in one direction at a time; who wants the same direction joins."""
    return Device(name, "camera", 1, {"direction": {"type": "number", "min": 0, "max": 360}}, shared=True,
                  driver=driver)
