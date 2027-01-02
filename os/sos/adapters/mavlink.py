"""MAVLink (common dialect) <-> Spatial OS system calls. One adapter per vehicle, one OS agent per adapter.

The adapter stands where the autopilot stands for the ground station (mission upload protocol) and where
the ground station stands for the autopilot (commands):

    MISSION_COUNT, MISSION_ITEM_INT...  -> space reserve of the route, may wait  -> MISSION_ACK
    GLOBAL_POSITION_INT                 -> state report (self)
    COMMAND_LONG DO_PAUSE_CONTINUE 0    -> space hold                             -> COMMAND_ACK
    COMMAND_LONG DO_PAUSE_CONTINUE 1    -> space reserve of the rest of the route -> continue + COMMAND_ACK
    COMMAND_LONG NAV_LAND               -> space reserve of the descent           -> NAV_LAND + COMMAND_ACK
    SIG_HOLD, SIG_REVOKE                -> space hold                             -> DO_PAUSE_CONTINUE 0
    SIG_RESUME, or SIG_REVOKE alone     -> space reserve of the rest of the route -> DO_PAUSE_CONTINUE 1
    SIG_LAND                            -> space hold, reserve of the descent     -> DO_PAUSE_CONTINUE 0, NAV_LAND
    SIG_SLOT (policy rr_slice)          -> state slice                            -> mission upload: the way to the
                                           holding place (NAV_LOITER_UNLIM) and on; MISSION_SET_CURRENT at departure

A mission carries no departure time. A grant that starts later than asked is turned into "pause now,
continue at the granted step"; until then the vehicle keeps the space it had. A pause the ground station
asked for is ended only by the ground station.

`handle(msg)` takes a decoded pymavlink message and returns the messages to send; `poll()` returns what
became due since (call it once per time step).
"""
from __future__ import annotations

import math

from pymavlink.dialects.v20 import common as mav

from sos.queries import Query
from spatialos.kernel.errno import EINVAL, errname
from spatialos.kernel.signals import SIG_HOLD, SIG_LAND, SIG_RESUME, SIG_REVOKE, SIG_SLOT, signals_in

EARTH_RADIUS_M = 6378137.0
SNAP_M = 0.5  # coordinates closer than this are the same: a lat/lon round trip must not bend a leg
HOVER_M = 5.0  # a vehicle this close to its holding place is in it
RETRY_STEPS = 5  # after a refused way on, ask again this much later
_RELATIVE = (mav.MAV_FRAME_GLOBAL_RELATIVE_ALT, mav.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT)
_ABSOLUTE = (mav.MAV_FRAME_GLOBAL, mav.MAV_FRAME_GLOBAL_INT)


class Frame:
    """Local tangent plane at the south-west ground corner of the OS grid: lat/lon/alt <-> ENU metres."""

    def __init__(self, lat0: float, lon0: float, alt0: float = 0.0) -> None:
        self.lat0, self.lon0, self.alt0 = lat0, lon0, alt0
        self._kx = EARTH_RADIUS_M * math.cos(math.radians(lat0))

    def enu(self, lat: float, lon: float, alt: float) -> tuple[float, float, float]:
        return (math.radians(lon - self.lon0) * self._kx, math.radians(lat - self.lat0) * EARTH_RADIUS_M,
                alt - self.alt0)

    def geodetic(self, x: float, y: float, z: float) -> tuple[float, float, float]:
        return (self.lat0 + math.degrees(y / EARTH_RADIUS_M), self.lon0 + math.degrees(x / self._kx),
                self.alt0 + z)


def legs(points) -> list[list[float]]:
    """The points as consecutive legs, each purely vertical or purely horizontal (what a route reservation
    takes): a climb goes up first, a descent crosses first."""
    out = [list(points[0])]
    for q in points[1:]:
        p = out[-1]
        x, y, z = q
        if math.hypot(x - p[0], y - p[1]) < SNAP_M:
            x, y = p[0], p[1]
        if abs(z - p[2]) < SNAP_M:
            z = p[2]
        if (x, y) != (p[0], p[1]) and z != p[2]:
            out.append([p[0], p[1], z] if z > p[2] else [x, y, p[2]])
        if [x, y, z] != out[-1]:
            out.append([x, y, z])
    if len(out) == 2:  # two points mean "pad to pad, plan it": keep the leg as the vehicle flies it
        out.insert(1, [(a + b) / 2 for a, b in zip(*out)])
    return out


def _off_segment(p, a, b) -> float:
    d = [bi - ai for ai, bi in zip(a, b)]
    n = sum(v * v for v in d)
    u = 0.0 if n == 0 else max(0.0, min(1.0, sum((pi - ai) * v for pi, ai, v in zip(p, a, d)) / n))
    return math.dist(p, [ai + u * v for ai, v in zip(a, d)])


def _nearest_leg(route: list, p) -> int:
    return min(range(len(route) - 1), key=lambda k: _off_segment(p, route[k], route[k + 1]))


def _way_out(route: list, here, place) -> list:
    """The corners from `here` along `route` to where it passes over or under the holding place, and there."""
    first = _nearest_leg(route, here)
    flat = [k for k in range(first, len(route) - 1) if route[k][2] == route[k + 1][2]]
    flat_place = [place[0], place[1]]
    k = min(flat, key=lambda k: _off_segment(flat_place, route[k][:2], route[k + 1][:2]))
    under = [[place[0], place[1], route[k][2]]] if abs(place[2] - route[k][2]) >= SNAP_M else []
    return [*route[first + 1:k + 1], *under, list(place)]


class MavlinkAdapter:
    def __init__(self, client, frame: Frame, system: int = 1, speed: float | None = None,
                 max_delay: int = 600) -> None:
        self.client = client
        self.frame = frame
        self.system = system
        self.speed = speed
        self.max_delay = max_delay
        self.agent = client.connect()
        self.position: list[float] | None = None
        self.route: list[list[float]] = []      # granted mission, ENU
        self.rid: int | None = None
        self.start: int | None = None           # granted start still ahead: the vehicle waits for it
        self.hold_rid: int | None = None
        self._old: list[int] = []               # replaced reservations, given back when the new one starts
        self._count = 0
        self._items: list = []
        # (call id, what, route); what: "mission", "resume" and "land" are the ground station's, "onward" and
        # "descend" are the adapter's own after a signal
        self._pending: tuple[int, str, list] | None = None
        self._go = None                                      # what to send at the granted start
        self._heard = 0                                      # signals of the OS not obeyed yet
        self._os_held = False                                # the pause is the OS's: the adapter ends it
        self._descend = False                                # ordered to land, no descent granted yet
        self._retry: int | None = None
        self._upload_items: list = []                        # mission on its way to the vehicle
        self._onward: tuple | None = None                    # (departure, item, holding place) of a time slice

    # ---- inbound ----------------------------------------------------------------------------------
    def handle(self, msg) -> list:
        return self._handle(msg) + self._obey()

    def _handle(self, msg) -> list:
        kind = msg.get_type()
        if kind == "MISSION_COUNT":
            self._count, self._items = msg.count, []
            return [self._request(0)] if msg.count else [self._ack(mav.MAV_MISSION_INVALID)]
        if kind == "MISSION_ITEM_INT":
            if msg.seq != len(self._items) or msg.seq >= self._count:
                return [self._request(len(self._items))] if len(self._items) < self._count else []
            self._items.append(msg)
            if len(self._items) < self._count:
                return [self._request(len(self._items))]
            return self._upload()
        if kind == "MISSION_REQUEST_INT":
            return [self._upload_items[msg.seq]] if msg.seq < len(self._upload_items) else []
        if kind == "MISSION_ACK":
            if msg.type != mav.MAV_MISSION_ACCEPTED or not self._upload_items:
                return []
            self._upload_items = []
            return [self._set_current(0)]
        if kind == "GLOBAL_POSITION_INT":
            return self._position(msg)
        if kind == "COMMAND_LONG":
            if msg.command == mav.MAV_CMD_DO_PAUSE_CONTINUE:
                return self._pause() if msg.param1 == 0 else self._resume()
            if msg.command == mav.MAV_CMD_NAV_LAND:
                return self._land()
            return [self._command_ack(msg.command, mav.MAV_RESULT_UNSUPPORTED)]
        return []

    def poll(self) -> list:
        out = []
        if self._pending is not None:
            call, what, route = self._pending
            response = self.client.poll(call)
            if response is not None:
                self._pending = None
                out += self._decided(what, route, self._take(response))
        elif self.rid is not None and self.start is not None:
            self._take(self.client.query(self.rid))  # also keeps the waiting agent alive
        elif self._retry is not None and self.client.now() >= self._retry:
            self._retry = None
            out += self._fly_on()
        if self.start is not None and self.client.now() >= self.start:
            self.start = None
            self._give_back()
            out.append(self._go)
        if self._onward is not None:
            depart, item, place = self._onward
            if self.client.now() >= depart and math.dist(self.position, place) <= HOVER_M:
                self._onward = None
                out.append(self._set_current(item))
        return out + self._obey()

    # ---- mission ----------------------------------------------------------------------------------
    def _upload(self) -> list:
        points = [] if self.position is None else [self.position]
        for item in self._items:
            if item.command not in (mav.MAV_CMD_NAV_TAKEOFF, mav.MAV_CMD_NAV_WAYPOINT, mav.MAV_CMD_NAV_LAND):
                return [self._ack(mav.MAV_MISSION_UNSUPPORTED)]
            if item.frame in _RELATIVE:
                alt = self.frame.alt0 + item.z
            elif item.frame in _ABSOLUTE:
                alt = item.z
            else:
                return [self._ack(mav.MAV_MISSION_UNSUPPORTED_FRAME)]
            here = points[-1] if points else None
            if item.x == 0 and item.y == 0:  # "where the vehicle is" (takeoff, land)
                if here is None:
                    return [self._ack(mav.MAV_MISSION_INVALID)]
                x, y = here[0], here[1]
                z = 0.0 if item.command == mav.MAV_CMD_NAV_LAND else alt - self.frame.alt0
            else:
                x, y, z = self.frame.enu(item.x / 1e7, item.y / 1e7, alt)
                if item.command == mav.MAV_CMD_NAV_LAND:
                    z = 0.0
                if here is None and item.command == mav.MAV_CMD_NAV_TAKEOFF:
                    points.append([x, y, 0.0])
            points.append([x, y, z])
        if len(points) < 2:
            return [self._ack(mav.MAV_MISSION_INVALID)]
        self._descend, self._retry, self._onward = False, None, None
        self._reserve("mission", legs(points))
        return []

    def _reserve(self, what: str, route: list) -> None:
        self._drop_pending()
        now = self.client.now()
        spec = {"points": route, "depart": now + 1}
        if self.speed is not None:
            spec["speed"] = self.speed
        call = self.client.reserve(route=spec, wait=True, latest_start=now + 1 + self.max_delay)
        self._pending = (call, what, route)

    def _decided(self, what: str, route: list, response) -> list:
        if response.status != 0:
            if what == "mission":
                code = mav.MAV_MISSION_INVALID if response.status == -EINVAL else mav.MAV_MISSION_DENIED
                return [self._text(f"reservation refused: {errname(response.status)}"), self._ack(code)]
            if what in ("onward", "descend"):
                self._retry = self.client.now() + RETRY_STEPS
                return [self._text(f"no way on yet: {errname(response.status)}")]
            command = mav.MAV_CMD_NAV_LAND if what == "land" else mav.MAV_CMD_DO_PAUSE_CONTINUE
            return [self._command_ack(command, mav.MAV_RESULT_TEMPORARILY_REJECTED)]
        self._old += [old for old in (self.rid, self.hold_rid) if old is not None]
        self.rid, self.hold_rid, self.route = response.result["rid"], None, route
        self.start = response.result["start"] if response.result["shift"] else None
        self._os_held = False
        if what in ("land", "descend"):
            self._descend = False
            self._go = self._command(mav.MAV_CMD_NAV_LAND, 0)
        else:
            self._go = self._continue()
        out = [self._ack(mav.MAV_MISSION_ACCEPTED)] if what == "mission" else []
        if self.start is not None:
            out.append(self._command(mav.MAV_CMD_DO_PAUSE_CONTINUE, 0))
        else:
            self._give_back()
            if what != "mission":
                out.append(self._go)
        if what in ("resume", "land"):
            command = mav.MAV_CMD_NAV_LAND if what == "land" else mav.MAV_CMD_DO_PAUSE_CONTINUE
            out.append(self._command_ack(command, mav.MAV_RESULT_ACCEPTED))
        return out

    def _drop_pending(self) -> None:
        if self._pending is not None:
            call, self._pending = self._pending[0], None
            self._take(self.client.cancel(call))
            self._take(self.client.poll(call))

    def _give_back(self) -> None:
        for rid in self._old:
            self._take(self.client.release(rid))
        self._old.clear()

    # ---- telemetry and commands -------------------------------------------------------------------
    def _position(self, msg) -> list:
        self.position = list(self.frame.enu(msg.lat / 1e7, msg.lon / 1e7,
                                            self.frame.alt0 + msg.relative_alt / 1000))
        # MAVLink: north, east, down [cm/s]; the OS: east, north, up [m/s]
        velocity = [msg.vy / 100, msg.vx / 100, -msg.vz / 100]
        self._take(self.client.report("self", [*self.position, *velocity, self.client.now()]))
        return []

    def _pause(self) -> list:
        self._drop_pending()
        response = self._take(self.client.hold())
        if response.status != 0:
            return [self._command_ack(mav.MAV_CMD_DO_PAUSE_CONTINUE, mav.MAV_RESULT_DENIED)]
        self.hold_rid, self.start = response.result["rid"], None
        self._os_held, self._descend, self._retry, self._onward = False, False, None, None
        return [self._command(mav.MAV_CMD_DO_PAUSE_CONTINUE, 0),
                self._command_ack(mav.MAV_CMD_DO_PAUSE_CONTINUE, mav.MAV_RESULT_ACCEPTED)]

    def _resume(self) -> list:
        if self.hold_rid is None or self.position is None or not self.route:
            return [self._command_ack(mav.MAV_CMD_DO_PAUSE_CONTINUE, mav.MAV_RESULT_DENIED)]
        self._descend, self._retry = False, None
        self._reserve("resume", self._rest())
        return []

    def _rest(self) -> list:
        here = self.position
        return legs([here, *self.route[_nearest_leg(self.route, here) + 1:]])

    def _down(self) -> list:
        return legs([self.position, [self.position[0], self.position[1], 0.0]])

    def _land(self) -> list:
        if self.position is None:
            return [self._command_ack(mav.MAV_CMD_NAV_LAND, mav.MAV_RESULT_DENIED)]
        self._reserve("land", self._down())
        return []

    # ---- signals of the OS ------------------------------------------------------------------------
    def _take(self, response):
        """Every answer of the OS may carry signals; they are handed out once."""
        self._heard |= response.signals
        return response

    def _obey(self) -> list:
        heard, self._heard = self._heard, 0
        if not heard:
            return []
        sigs = signals_in(heard)
        if SIG_LAND in sigs:
            return self._stop(land=True, go_on=True)
        if SIG_HOLD in sigs or SIG_REVOKE in sigs:
            # a closure sends SIG_RESUME when it ends; a reservation that was only cut has to be asked for again
            return self._stop(land=False, go_on=SIG_HOLD not in sigs)
        out = []
        if SIG_RESUME in sigs and self._os_held:
            out += self._fly_on()
        if SIG_SLOT in sigs:
            out += self._slot()
        return out

    def _stop(self, land: bool, go_on: bool) -> list:
        """The vehicle stops and the OS is told so (hold()), or it is taken to be off plan."""
        out = []
        what = None if self._pending is None else self._pending[1]
        self._drop_pending()
        if what == "mission":
            out.append(self._ack(mav.MAV_MISSION_DENIED))
        elif what in ("resume", "land"):
            command = mav.MAV_CMD_NAV_LAND if what == "land" else mav.MAV_CMD_DO_PAUSE_CONTINUE
            out.append(self._command_ack(command, mav.MAV_RESULT_TEMPORARILY_REJECTED))
        ours = self._os_held or self.hold_rid is None
        self._retry, self._onward = None, None
        out.append(self._command(mav.MAV_CMD_DO_PAUSE_CONTINUE, 0))
        response = self._take(self.client.hold())
        if response.status == 0:
            self.hold_rid, self.start = response.result["rid"], None
        self._os_held = land or ours
        self._descend = self._descend or land
        if go_on and self._os_held:
            out += self._fly_on()
        return out

    def _fly_on(self) -> list:
        """After a stop the OS asked for: reserve the way on first; the vehicle moves once it is granted."""
        if self._descend:
            if self.position is None or self.position[2] < SNAP_M:
                self._os_held, self._descend = False, False
                return [self._command(mav.MAV_CMD_NAV_LAND, 0)]
            self._reserve("descend", self._down())
        elif self.hold_rid is None:                          # the OS holds nothing for it: as it was
            self._os_held = False
            return [self._continue()]
        elif self.position is not None and self.route:
            self._reserve("onward", self._rest())
        return []

    def _slot(self) -> list:
        """The time slice is over: the OS sends the vehicle to a holding place and has its way on reserved."""
        response = self._take(self.client.call(Query("state", "slice", {})))
        if response.status != 0 or response.result["state"] != "out" or self.position is None:
            return []
        info = response.result
        place = list(info["place"])
        out_way = _way_out(self.route, self.position, place)
        onward = [list(p) for p in info["points"][1:]]       # the first is the holding place
        self.route = legs([self.position, *out_way, *onward])
        self.rid, self.start = info["rid"], None
        self._onward = (info["depart"], len(out_way), place)
        points = [*out_way, *onward]
        self._upload_items = []
        for seq, (x, y, z) in enumerate(points):
            command = (mav.MAV_CMD_NAV_LOITER_UNLIM if seq == len(out_way) - 1 else
                       mav.MAV_CMD_NAV_LAND if seq == len(points) - 1 else mav.MAV_CMD_NAV_WAYPOINT)
            self._upload_items.append(_item(self.frame, self.system, seq, command, x, y, z))
        return [mav.MAVLink_mission_count_message(self.system, 1, len(points))]

    # ---- outbound messages ------------------------------------------------------------------------
    def _request(self, seq: int):
        return mav.MAVLink_mission_request_int_message(255, 0, seq)

    def _ack(self, result: int):
        return mav.MAVLink_mission_ack_message(255, 0, result)

    def _command_ack(self, command: int, result: int):
        return mav.MAVLink_command_ack_message(command, result)

    def _command(self, command: int, param1: float):
        return mav.MAVLink_command_long_message(self.system, 1, command, 0, param1, 0, 0, 0, 0, 0, 0)

    def _continue(self):
        return self._command(mav.MAV_CMD_DO_PAUSE_CONTINUE, 1)

    def _set_current(self, seq: int):
        return mav.MAVLink_mission_set_current_message(self.system, 1, seq)

    def _text(self, text: str):
        return mav.MAVLink_statustext_message(mav.MAV_SEVERITY_WARNING, text[:50].encode())


def _item(frame: Frame, system: int, seq: int, command: int, x: float, y: float, z: float):
    lat, lon, _ = frame.geodetic(x, y, z)
    return mav.MAVLink_mission_item_int_message(
        system, 1, seq, mav.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT, command, 0, 1,
        0, 0, 0, 0, round(lat * 1e7), round(lon * 1e7), z)


class SimVehicle:
    """A ground station and an autopilot in one, speaking wire bytes to an adapter: enough of the mission
    and command protocols to prove the round trip."""

    def __init__(self, adapter: MavlinkAdapter, frame: Frame) -> None:
        self.adapter = adapter
        self.frame = frame
        self._up = mav.MAVLink(None, srcSystem=adapter.system, srcComponent=1)
        self._down = mav.MAVLink(None, srcSystem=255, srcComponent=0)
        self._up.robust_parsing = self._down.robust_parsing = True
        self.received: list = []
        self.paused = False
        self.landing = False
        self.mission_result: int | None = None
        self._mission: list = []
        self.route_items: list = []                          # (command, [x, y, z]) uploaded by the OS side
        self.current: int | None = None                      # mission item the OS side set last
        self._count = 0

    def send(self, msg) -> None:
        for decoded in self._up.parse_buffer(msg.pack(self._up)) or []:
            self._receive(self.adapter.handle(decoded))

    def poll(self) -> None:
        self._receive(self.adapter.poll())

    def upload(self, waypoints) -> None:
        """`waypoints`: ENU points; the first is taken off to, the last landed at."""
        self._mission, self.mission_result = [], None
        for seq, (x, y, z) in enumerate(waypoints):
            command = (mav.MAV_CMD_NAV_TAKEOFF if seq == 0 else
                       mav.MAV_CMD_NAV_LAND if seq == len(waypoints) - 1 else mav.MAV_CMD_NAV_WAYPOINT)
            self._mission.append(_item(self.frame, self.adapter.system, seq, command, x, y, z))
        self.send(mav.MAVLink_mission_count_message(self.adapter.system, 1, len(self._mission)))

    def report(self, position, velocity=(0.0, 0.0, 0.0)) -> None:
        lat, lon, alt = self.frame.geodetic(*position)
        east, north, up = velocity
        self.send(mav.MAVLink_global_position_int_message(
            0, round(lat * 1e7), round(lon * 1e7), round(alt * 1000), round(position[2] * 1000),
            round(north * 100), round(east * 100), round(-up * 100), 65535))

    def command(self, command: int, param1: float = 0.0) -> None:
        self.send(mav.MAVLink_command_long_message(self.adapter.system, 1, command, 0, param1, 0, 0, 0, 0, 0, 0))

    def _receive(self, messages: list) -> None:
        for out in messages:
            for msg in self._down.parse_buffer(out.pack(self._down)) or []:
                self.received.append(msg)
                kind = msg.get_type()
                if kind == "MISSION_REQUEST_INT":
                    self.send(self._mission[msg.seq])
                elif kind == "MISSION_ACK":
                    self.mission_result = msg.type
                elif kind == "MISSION_COUNT":
                    self.route_items, self._count = [], msg.count
                    self.send(mav.MAVLink_mission_request_int_message(255, 0, 0))
                elif kind == "MISSION_ITEM_INT":
                    x, y, z = self.frame.enu(msg.x / 1e7, msg.y / 1e7, self.frame.alt0 + msg.z)
                    self.route_items.append((msg.command, [x, y, z]))
                    n = len(self.route_items)
                    self.send(mav.MAVLink_mission_request_int_message(255, 0, n) if n < self._count else
                              mav.MAVLink_mission_ack_message(255, 0, mav.MAV_MISSION_ACCEPTED))
                elif kind == "MISSION_SET_CURRENT":
                    self.current = msg.seq
                elif kind == "COMMAND_LONG":
                    if msg.command == mav.MAV_CMD_DO_PAUSE_CONTINUE:
                        self.paused = msg.param1 == 0
                    elif msg.command == mav.MAV_CMD_NAV_LAND:
                        self.landing = True
