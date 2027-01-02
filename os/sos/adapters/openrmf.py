"""Open-RMF (ground robots) <-> Spatial OS. Messages are dicts with the field names of the rmf_traffic
itinerary and of rmf_fleet_msgs (RobotState, PauseRequest); no ROS is needed to carry them here.

    itinerary_set  (waypoints with times)  -> space reserve on the ground layer, may wait
                                           -> itinerary_accepted | itinerary_delay | itinerary_rejected
    robot_state                            -> state report (self)
    pause_request RESUME / PAUSE_IMMEDIATELY (traffic-light level) -> hold / reserve of the remaining itinerary
    SIG_HOLD, SIG_REVOKE                   -> space hold                            -> pause_request PAUSE
    SIG_RESUME, or SIG_REVOKE alone        -> space reserve of the rest             -> pause_request RESUME
    SIG_LAND                               -> space hold; the robot stays           -> pause_request PAUSE

A pause the fleet asked for is ended only by the fleet.

One OS agent per robot. `handle(msg)` returns the messages to send; `poll()` what became due since.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from spatialos.grid import Grid
from spatialos.kernel.errno import errname
from spatialos.kernel.signals import SIG_HOLD, SIG_LAND, SIG_RESUME, SIG_REVOKE, signals_in

PAUSE_IMMEDIATELY, PAUSE_AT_CHECKPOINT, RESUME = 0, 1, 2  # rmf_fleet_msgs/PauseRequest.type
RETRY_STEPS = 5  # after a refused way on, ask again this much later


@dataclass
class _Robot:
    client: object
    plan_id: int = 0
    trajectory: list = field(default_factory=list)   # [(step, x, y)] of the granted or asked plan
    rid: int | None = None
    hold_rid: int | None = None
    start: int | None = None                         # granted start still ahead, after a delay
    resume_at_start: bool = False
    old: list = field(default_factory=list)          # replaced reservations, given back when the new one starts
    position: tuple | None = None
    pending: tuple | None = None                     # (call id, trajectory, plan id, resume?)
    heard: int = 0                                   # signals of the OS not obeyed yet
    os_held: bool = False                            # the pause is the OS's: the adapter ends it
    retry: int | None = None


class OpenRmfAdapter:
    def __init__(self, new_client, grid: Grid, fleet: str, epoch_s: float = 0.0, origin=(0.0, 0.0),
                 radius: float = 0.5, t_buf: int = 2, max_delay: int = 600, step_s: float = 1.0) -> None:
        """`epoch_s`: RMF time [s] of step 0. `origin`: OS position of the RMF map origin."""
        self.new_client = new_client
        self.grid = grid
        self.fleet = fleet
        self.epoch_s = epoch_s
        self.origin = origin
        self.radius = radius
        self.t_buf = t_buf
        self.max_delay = max_delay
        self.step_s = step_s
        self.robots: dict[str, _Robot] = {}
        self._mode_request = 0

    # ---- inbound ----------------------------------------------------------------------------------
    def handle(self, msg: dict) -> list[dict]:
        return self._handle(msg) + self._obey()

    def _handle(self, msg: dict) -> list[dict]:
        kind = msg["type"]
        if kind == "itinerary_set":
            robot = self._robot(msg["participant"])
            trajectory = [((w["time"] - self.epoch_s) / self.step_s,
                           w["position"][0] + self.origin[0], w["position"][1] + self.origin[1])
                          for route in msg["itinerary"] for w in route["trajectory"]]
            if len(trajectory) < 2:
                return [self._rejected(msg["participant"], msg["plan_id"], "a trajectory has two waypoints")]
            self._reserve(robot, trajectory, msg["plan_id"], resume=False)
            return []
        if kind == "robot_state":
            name = msg["name"]
            robot = self._robot(name)
            x, y = msg["location"]["x"] + self.origin[0], msg["location"]["y"] + self.origin[1]
            z = self.grid.layer_center_z(self.grid.ground_layer)
            vx, vy = msg.get("velocity", (0.0, 0.0))
            robot.position = (x, y)
            self._take(robot, robot.client.report("self", [x, y, z, float(vx), float(vy), 0.0, robot.client.now()]))
            return []
        if kind == "pause_request":
            name = msg["robot_name"]
            robot = self._robot(name)
            return self._resume(name, robot) if msg["type_id"] == RESUME else self._pause(name, robot)
        return []

    def poll(self) -> list[dict]:
        out = []
        for name, robot in self.robots.items():
            if robot.pending is None:
                if robot.rid is not None:  # keeps the agent alive, fetches signals
                    self._take(robot, robot.client.query(robot.rid))
                if robot.retry is not None and robot.client.now() >= robot.retry:
                    robot.retry = None
                    out += self._fly_on(name, robot)
                if robot.start is not None and robot.client.now() >= robot.start:
                    robot.start = None
                    self._give_back(robot)
                    if robot.resume_at_start:
                        out.append(self._pause_request(name, RESUME))
                continue
            call, trajectory, plan_id, resume = robot.pending
            response = robot.client.poll(call)
            if response is None:
                continue
            robot.pending = None
            self._take(robot, response)
            if response.status != 0:
                out.append(self._rejected(name, plan_id, errname(response.status)))
                if robot.os_held:
                    robot.retry = robot.client.now() + RETRY_STEPS
                continue
            shift = response.result["shift"]
            robot.old += [old for old in (robot.rid, robot.hold_rid) if old is not None]
            robot.rid, robot.hold_rid = response.result["rid"], None
            robot.trajectory = [(t + shift, x, y) for t, x, y in trajectory]
            robot.plan_id = plan_id
            robot.os_held = False
            robot.start = response.result["start"] if shift else None
            robot.resume_at_start = resume
            if shift:
                out.append({"type": "itinerary_delay", "participant": name, "plan_id": plan_id,
                            "delay": shift * self.step_s})
            else:
                out.append({"type": "itinerary_accepted", "participant": name, "plan_id": plan_id})
                self._give_back(robot)
                if resume:
                    out.append(self._pause_request(name, RESUME))
        return out + self._obey()

    # ---- translation ------------------------------------------------------------------------------
    def cells(self, trajectory: list) -> list[list[int]]:
        """Ground-layer cells the robot's disc meets along the trajectory, each over the time it may be there."""
        g, r, iz = self.grid, self.radius, self.grid.ground_layer
        spans: dict[tuple[int, int], list] = {}
        step = min(g.sx, g.sy) / 4
        for (ta, xa, ya), (tb, xb, yb) in zip(trajectory, trajectory[1:]):
            n = max(1, math.ceil(math.hypot(xb - xa, yb - ya) / step))
            pad = r + step / 2  # what lies between two samples is covered by the samples' discs
            for k in range(n):
                u0, u1 = k / n, (k + 1) / n
                x, y = xa + (xb - xa) * (u0 + u1) / 2, ya + (yb - ya) * (u0 + u1) / 2
                t0 = math.floor(ta + (tb - ta) * u0) - self.t_buf
                t1 = math.ceil(ta + (tb - ta) * u1) + self.t_buf
                for ix in range(int((x - pad) // g.sx), int((x + pad) // g.sx) + 1):
                    for iy in range(int((y - pad) // g.sy), int((y + pad) // g.sy) + 1):
                        held = spans.setdefault((ix, iy), [])
                        if held and t0 <= held[-1][1]:
                            held[-1][1] = max(held[-1][1], t1)
                        else:
                            held.append([t0, t1])
        return [[ix, iy, iz, max(t0, 0), t1] for (ix, iy), held in spans.items() for t0, t1 in held]

    def _robot(self, name: str) -> _Robot:
        robot = self.robots.get(name)
        if robot is None:
            client = self.new_client()
            client.connect()
            robot = self.robots[name] = _Robot(client)
        return robot

    def _reserve(self, robot: _Robot, trajectory: list, plan_id: int, resume: bool) -> None:
        self._drop_pending(robot)
        now = robot.client.now()
        # the buffer before the first waypoint may reach into the past; a reservation may not
        cells = [c for c in self.cells(trajectory) if c[4] > now + 1]
        for c in cells:
            c[3] = max(c[3], now + 1)
        start = min((c[3] for c in cells), default=now + 1)
        call = robot.client.reserve(volumes=cells, wait=True, latest_start=start + self.max_delay)
        robot.pending = (call, trajectory, plan_id, resume)

    def _drop_pending(self, robot: _Robot) -> None:
        if robot.pending is not None:
            call, robot.pending = robot.pending[0], None
            self._take(robot, robot.client.cancel(call))
            self._take(robot, robot.client.poll(call))

    def _give_back(self, robot: _Robot) -> None:
        for rid in robot.old:
            self._take(robot, robot.client.release(rid))
        robot.old.clear()

    def _pause(self, name: str, robot: _Robot) -> list[dict]:
        self._drop_pending(robot)
        response = self._take(robot, robot.client.hold())
        if response.status != 0:
            return [self._rejected(name, robot.plan_id, errname(response.status))]
        robot.hold_rid, robot.start = response.result["rid"], None
        robot.os_held, robot.retry = False, None
        return [self._pause_request(name, PAUSE_IMMEDIATELY)]

    def _resume(self, name: str, robot: _Robot) -> list[dict]:
        if robot.hold_rid is None or robot.position is None or len(robot.trajectory) < 2:
            return [self._rejected(name, robot.plan_id, "nothing to resume")]
        robot.retry = None
        self._reserve_rest(robot)
        return []

    def _reserve_rest(self, robot: _Robot) -> None:
        x, y = robot.position
        segments = list(zip(robot.trajectory, robot.trajectory[1:]))

        def nearest(k: int):
            (_, xa, ya), (_, xb, yb) = segments[k]
            dx, dy = xb - xa, yb - ya
            n = dx * dx + dy * dy
            u = 0.0 if n == 0 else max(0.0, min(1.0, ((x - xa) * dx + (y - ya) * dy) / n))
            return math.hypot(x - xa - u * dx, y - ya - u * dy), u

        k = min(range(len(segments)), key=lambda i: nearest(i)[0])
        ta, tb = segments[k][0][0], segments[k][1][0]
        here = ta + (tb - ta) * nearest(k)[1]      # when the plan had the robot where it is
        start = robot.client.now() + 1
        rest = [(start, x, y)] + [(start + t - here, px, py) for t, px, py in robot.trajectory[k + 1:]]
        self._reserve(robot, rest, robot.plan_id, resume=True)

    # ---- signals of the OS ------------------------------------------------------------------------
    def _take(self, robot: _Robot, response):
        """Every answer of the OS may carry signals; they are handed out once."""
        robot.heard |= response.signals
        return response

    def _obey(self) -> list[dict]:
        out = []
        for name, robot in self.robots.items():
            if not robot.heard:
                continue
            sigs, robot.heard = signals_in(robot.heard), 0
            if SIG_HOLD in sigs or SIG_REVOKE in sigs or SIG_LAND in sigs:
                out += self._stop(name, robot, sigs)
            elif SIG_RESUME in sigs and robot.os_held:
                out += self._fly_on(name, robot)
        return out

    def _stop(self, name: str, robot: _Robot, sigs: list) -> list[dict]:
        """The robot stops and the OS is told so (hold()), or it is taken to be off plan."""
        out = []
        if robot.pending is not None:
            plan_id = robot.pending[2]
            self._drop_pending(robot)
            out.append(self._rejected(name, plan_id, "stopped by the OS"))
        ours = robot.os_held or robot.hold_rid is None
        robot.retry = None
        out.append(self._pause_request(name, PAUSE_IMMEDIATELY))
        response = self._take(robot, robot.client.hold())
        if response.status == 0:
            robot.hold_rid, robot.start = response.result["rid"], None
        robot.os_held = ours and SIG_LAND not in sigs  # a ground robot "lands" by stopping, for good
        # a closure sends SIG_RESUME when it ends; a reservation that was only cut has to be asked for again
        if robot.os_held and SIG_HOLD not in sigs:
            out += self._fly_on(name, robot)
        return out

    def _fly_on(self, name: str, robot: _Robot) -> list[dict]:
        """After a stop the OS asked for: reserve the way on first; the robot moves once it is granted."""
        if robot.hold_rid is None:                   # the OS holds nothing for it: as it was
            robot.os_held = False
            return [self._pause_request(name, RESUME)]
        if robot.position is not None and len(robot.trajectory) >= 2:
            self._reserve_rest(robot)
        return []

    # ---- outbound ---------------------------------------------------------------------------------
    def _pause_request(self, name: str, type_id: int) -> dict:
        self._mode_request += 1
        return {"type": "pause_request", "fleet_name": self.fleet, "robot_name": name,
                "mode_request_id": self._mode_request, "type_id": type_id, "at_checkpoint": 0}

    def _rejected(self, name: str, plan_id: int, reason: str) -> dict:
        return {"type": "itinerary_rejected", "participant": name, "plan_id": plan_id, "reason": reason}


class SimFleet:
    """A fleet adapter: sends itineraries and robot states, obeys the delay and the pause."""

    def __init__(self, adapter: OpenRmfAdapter) -> None:
        self.adapter = adapter
        self.received: list[dict] = []
        self.delay: dict[str, float] = {}
        self.paused: dict[str, bool] = {}

    def itinerary(self, name: str, waypoints, plan_id: int = 1, level: str = "L1") -> None:
        """`waypoints`: (time [s, RMF clock], x, y)."""
        trajectory = [{"time": t, "position": [x, y, 0.0]} for t, x, y in waypoints]
        self._receive(self.adapter.handle({"type": "itinerary_set", "participant": name, "plan_id": plan_id,
                                           "itinerary": [{"map": level, "trajectory": trajectory}]}))

    def state(self, name: str, x: float, y: float) -> None:
        self._receive(self.adapter.handle({"type": "robot_state", "name": name,
                                           "location": {"x": x, "y": y, "level_name": "L1"}}))

    def pause(self, name: str, type_id: int) -> None:
        self._receive(self.adapter.handle({"type": "pause_request", "robot_name": name, "type_id": type_id}))

    def poll(self) -> None:
        self._receive(self.adapter.poll())

    def _receive(self, messages: list[dict]) -> None:
        for m in messages:
            self.received.append(m)
            if m["type"] == "itinerary_delay":
                self.delay[m["participant"]] = m["delay"]
            elif m["type"] == "pause_request":
                self.paused[m["robot_name"]] = m["type_id"] != RESUME
