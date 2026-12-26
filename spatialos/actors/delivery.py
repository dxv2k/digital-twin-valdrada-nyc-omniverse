"""The scripted delivery actor: one program per drone (spec 8.2, DESIGN A1-A6).

Time. The runner moves the world before it steps the actors and ticks the kernel after them. So in
`step(now)` the world is at the start of tick `now + 1`: that is the time `t` used for everything the
actor compares with its plan, and the setpoint it sends is flown during tick `t`.
"""
from __future__ import annotations

import math

from spatialos.actors.reactive import Reactive
from spatialos.kernel.calls import CLAIM_EMERGENCY, REPORT_SELF, ClaimState
from spatialos.kernel.errno import EBUSY, errname
from spatialos.kernel.signals import (SIG_ALARM, SIG_CHILD, SIG_CONFORM, SIG_END, SIG_HOLD, SIG_LAND,
                                      SIG_RESUME, SIG_REVOKE)

REQUESTED, NONCONFORMING, CONTINGENT = ClaimState.REQUESTED, ClaimState.NONCONFORMING, ClaimState.CONTINGENT

# Program states
GROUND = 0      # on the origin pad: planning, claiming, waiting for the planned departure
FLYING = 1      # following `route`
HOLDING = 2     # hold manoeuvre, then hovering and asking for a new route

# Exit codes (DESIGN A2)
EXIT_ARRIVED = 0
EXIT_GAVE_UP = 1
EXIT_LANDED = 2
EXIT_TERMINATED = 3


class DeliveryActor:
    __slots__ = (
        "lib", "world", "planner", "flight", "fid", "recorder", "claims", "reactive", "layer", "done", "state",
        "now", "pos", "vel", "route", "cd", "plan_pos", "base", "delay", "first_depart", "req_cd", "req_route",
        "boost", "landing", "hold_cd", "hold_target", "next_try", "tried_descent", "grid", "tick_s", "t_buf",
        "max_ground_delay", "retry_first", "hold_retry", "gain", "tol", "accel", "stop_accel", "lag", "coast",
        "cap", "cap_boost", "ending", "tau", "cruise", "catchup", "lead",
    )

    def __init__(self, lib, world, planner, flight, cfg, recorder, *, claims: bool, reactive: bool,
                 direct_random_layer: bool, rng) -> None:
        actor, libcfg, vehicle = cfg["actor"], cfg["lib"], cfg["vehicle"]
        self.lib = lib
        self.world = world
        self.planner = planner
        self.flight = flight
        self.fid = flight.fid          # the drone in the world; the recorder gets the flight's own id
        self.recorder = recorder
        self.claims = claims
        self.reactive = Reactive(cfg) if reactive else None
        self.grid = grid = planner.grid
        self.layer = grid.cruise_layers[int(rng.integers(len(grid.cruise_layers)))] if direct_random_layer else None

        self.tick_s = float(cfg["time"]["tick_s"])
        self.t_buf = int(libcfg["t_buf"])
        self.max_ground_delay = int(actor["max_ground_delay"])
        self.retry_first = int(actor["retry_first_delay"])
        self.hold_retry = int(actor["hold_retry_ticks"])
        self.gain = float(actor["track_gain"])
        self.tol = float(actor["arrive_tol_m"])
        self.accel = float(libcfg["plan_accel"])
        self.stop_accel = float(vehicle["accel_max"])
        self.lag = float(vehicle["lag_tau_s"])
        self.coast = self.lag * (1.0 - math.exp(-self.tick_s / self.lag))   # carry-over in one tick, m per m/s
        self.cruise = cruise = planner.cruise_speed
        self.cap = float(actor["track_speed_factor"]) * cruise
        self.cap_boost = float(actor["conform_speed_factor"]) * cruise
        self.catchup = float(actor["catchup_share"])
        # how far the planned point may lead the drone along the path: the lag of a drone following a speed ramp
        self.lead = self.tol + self.accel * self.lag / self.gain

        self.done = False
        self.state = GROUND
        self.now = 0
        self.pos = tuple(flight.origin)
        self.vel = (0.0, 0.0, 0.0)
        self.route = None              # the route being flown, or waited for on the pad
        self.cd = None                 # its claim
        self.plan_pos = None           # planned state at the plan clock `tau`
        self.tau = None                # plan clock [ticks]: where on the route's time profile the drone is
        self.base = None               # first plan of the retry schedule; retries are shifted copies
        self.delay = 0
        self.first_depart = None
        self.req_cd = None             # a queued claim request and the route it is for
        self.req_route = None
        self.boost = False             # SIG_CONFORM received, not yet back on the plan
        self.landing = False           # SIG_LAND received
        self.hold_cd = None
        self.hold_target = None
        self.next_try = 0
        self.tried_descent = False
        self.ending = None             # (code, reason) once the drone has left the world

        on = lib.on_signal
        on(SIG_HOLD, True, self._on_hold)
        on(SIG_REVOKE, True, self._on_hold)
        on(SIG_RESUME, True, self._on_resume)
        on(SIG_LAND, True, self._on_land)
        on(SIG_END, True, self._on_end)
        on(SIG_CONFORM, True, self._on_conform)
        on(SIG_ALARM, True, self._ignore)
        on(SIG_CHILD, True, self._ignore)

    @property
    def airborne(self) -> bool:
        return self.state != GROUND and not self.done

    # ---- once per tick ---------------------------------------------------------------------------
    def step(self, now: int) -> None:
        self.now = now
        if self.ending is not None:
            self._end(*self.ending)
            return
        x, y, z, vx, vy, vz = self.world.own_state(self.fid)
        self.pos = (x, y, z)
        self.vel = (vx, vy, vz)
        lib = self.lib
        lib.check_in()                 # runs the signal handlers below
        if self.done or self.ending is not None:
            return
        lib.report(REPORT_SELF, (x, y, z, vx, vy, vz, now))
        if self.state == FLYING:
            self._fly(now + 1)
        elif self.state == HOLDING:
            self._hold(now + 1)
        else:
            self._ground(now + 1)

    # ---- on the origin pad -----------------------------------------------------------------------
    def _ground(self, t: int) -> None:
        if self.landing:               # ordered to land and already on the ground
            self._finish(EXIT_LANDED, "landed_by_order")
            return
        if self.route is None:
            if self.req_cd is not None:
                res = self._poll(t)
                if res > 0:
                    self._adopt()
                elif res == -EBUSY:
                    self._ask_later()
                elif res < 0:
                    self._finish(EXIT_GAVE_UP, errname(res))
            else:
                self._plan_first()
        if self.route is not None and t >= self.route.t_depart:
            self._depart(t)

    def _depart(self, t: int) -> None:
        self.state = FLYING
        self.recorder.flight_departed(self.flight.fid, t * self.tick_s)
        self.recorder.flight_layer(self.flight.fid, self.route.cruise_iz)
        self._fly(t)

    def _plan_first(self) -> None:
        now, flight = self.now, self.flight
        depart = now + 1 + (self.t_buf if self.claims else 1)
        route = self.planner.plan(flight.origin, flight.dest, depart, now=now, layer=self.layer)
        if route is None:
            self._finish(EXIT_GAVE_UP, "no_route")
            return
        if not self.claims:
            self.route = route
            return
        if self.first_depart is None:
            self.first_depart = depart
        elif depart - self.first_depart > self.max_ground_delay:   # sent back to planning by a signal
            self._finish(EXIT_GAVE_UP, "max_ground_delay")
            return
        self.base = route
        self.delay = 0
        self._ask_on_ground(route)

    def _ask_later(self) -> None:
        """The next departure delay of the schedule: 5, 10, 20, 40 ... ticks after the first plan."""
        base, delay = self.base, self.delay
        earliest = self.now + 1 + self.t_buf
        while True:
            delay = delay * 2 if delay else self.retry_first
            if base.t_depart + delay >= earliest:
                break
        if base.t_depart + delay - self.first_depart > self.max_ground_delay:
            self._finish(EXIT_GAVE_UP, "max_ground_delay")
            return
        self.delay = delay
        self._ask_on_ground(base.shifted(delay, self.now))

    def _ask_on_ground(self, route) -> None:
        err = self._ask(route)
        if err:
            self._finish(EXIT_GAVE_UP, errname(err))

    # ---- claim requests --------------------------------------------------------------------------
    def _ask(self, route, flags: int = 0) -> int:
        """Queues a claim for `route`. 0, or the error code."""
        cd = self.lib.claim(route.volumes, flags)
        if cd < 0:
            return cd
        self.req_cd = cd
        self.req_route = route
        return 0

    def _poll(self, t: int) -> int:
        """The queued request: 1 accepted, 0 not decided yet, negative refused (and forgotten)."""
        res = self.lib.query(self.req_cd)
        if isinstance(res, int):
            self.req_cd = self.req_route = None
            return res
        if res["state"] == REQUESTED:
            return 0
        if self.req_route.t_depart < t:    # decided too late to fly it on time
            self._cancel_request()
            return -EBUSY
        return 1

    def _cancel_request(self) -> None:
        if self.req_cd is not None:
            self.lib.release(self.req_cd)
            self.req_cd = self.req_route = None

    def _adopt(self) -> None:
        """The accepted request becomes the route to fly."""
        self.route = self.req_route
        self.cd = self.req_cd
        self.req_cd = self.req_route = None
        self.plan_pos = None
        self.tau = None

    # ---- following the route -----------------------------------------------------------------------
    def _fly(self, t: int) -> None:
        if self.landing and self.route.cruise_iz >= 0:
            self._try_descent(t)
        route = self.route
        x, y, z = self.pos
        if t < route.t_depart:         # accepted in the air: stop at the start of the route
            self._go_to(route.start)
            return
        # The plan clock `tau` is the time on the route's profile the drone has reached. On schedule it is
        # `t`. A drone that fell behind (a reactive stop) follows the same path with its clock running
        # faster, up to the speed cap, until it is back on schedule: it never cuts a corner of the path to
        # reach "the point where the plan says it should be now" (that shortcut goes through buildings).
        tau = self.tau
        if tau is None or tau > t:
            tau = float(t)
        end_z = route.end[2]
        if tau >= route.t_arrive and z - end_z <= self.tol:
            if self._over(route.end):
                if self.landing:
                    self._finish(EXIT_LANDED, "landed_by_order")
                else:
                    self._finish(EXIT_ARRIVED, "arrived")
                return
        if self.claims and not self._column_ours(tau, t):
            self._start_hold()
            self._hold(t)
            return
        plan = self.plan_pos or route.state_at(tau)
        gain = self.gain
        dx, dy, dz = plan[0] - x, plan[1] - y, plan[2] - z
        behind = t - tau
        cap = self.cap
        if self.boost:
            if behind <= 0.0 and dx * dx + dy * dy + dz * dz <= self.tol * self.tol:
                self.boost = False
            elif self.claims and self._claim_lost():
                self._start_hold()     # the claim is no longer ours to fly: ask for a new one
                return
            else:
                cap = self.cap_boost
        # Behind schedule: the clock runs faster, by `catchup_share` of the speed margin (cap over cruise speed).
        rate = min(1.0 + self.catchup * (cap / self.cruise - 1.0), 1.0 + behind) if behind > 0.0 else 1.0
        pvx, pvy, pvz = plan[3], plan[4], plan[5]
        p2 = pvx * pvx + pvy * pvy + pvz * pvz
        if p2 > 1e-6:
            # The clock never runs away from the drone: when the planned point is further ahead along the path
            # than the vehicle's own lag explains (it is still accelerating after a stop), the clock waits.
            pn = math.sqrt(p2)
            excess = (dx * pvx + dy * pvy + dz * pvz) / pn - self.lead
            if excess > 0.0:
                rate = max(0.0, rate - excess / (pn * self.tick_s))
        # Setpoint: planned velocity at the end of the tick it is flown in (half a tick of sample-and-hold
        # plus the vehicle's own lag), corrected by the position error now.
        ahead = route.state_at(tau + rate)
        sx = ahead[3] * rate + gain * dx
        sy = ahead[4] * rate + gain * dy
        sz = ahead[5] * rate + gain * dz
        n2 = sx * sx + sy * sy + sz * sz
        if n2 > cap * cap:
            k = cap / math.sqrt(n2)
            sx, sy, sz = sx * k, sy * k, sz * k
        if sz <= 0.0 and z - end_z < self.grid.sz and not self._over(route.end):
            # Blown off the column: get back over the pad before touching down (a landed drone cannot move).
            sz = self.tol if z <= end_z else 0.0
        if self.reactive is not None and self.reactive.must_stop(
                self.lib, x, y, z, ((sx, sy, sz), ahead[3:]), self.now):
            # Stopped: speed along the path is zero, and the plan clock only follows what the drone still travels
            # along the path while it brakes. Across the path the drone keeps station (or the wind would carry a
            # hovering drone off its column into the building next to the pad).
            sx, sy, sz = gain * dx, gain * dy, gain * dz
            rate = 0.0
            if p2 > 1e-6:
                vx, vy, vz = self.vel
                rate = min(1.0, max(0.0, (vx * pvx + vy * pvy + vz * pvz) / p2))
                along = (sx * pvx + sy * pvy + sz * pvz) / p2
                sx, sy, sz = sx - along * pvx, sy - along * pvy, sz - along * pvz
            ahead = route.state_at(tau + rate) if rate > 0.0 else plan
        self.tau = tau + rate
        self.plan_pos = ahead
        self.world.set_velocity_setpoint(self.fid, (sx, sy, sz))

    def _column_ours(self, tau: float, t: int) -> bool:
        """In the take-off and landing columns the kernel holds signals back (COMMITTED), also the SIG_REVOKE of a
        drone that had to hold in the column ahead. So the actor looks for itself: whether the part of its claim
        that it needs within the next T_BUF ticks has gone to somebody else."""
        route = self.route
        phase = route.phase_at(tau)
        if phase != "climb" and phase != "descend":
            return True
        # Still, or already, standing on the pad. A route that starts in the air (after a hold) has none to leave.
        pad = route.end if phase == "descend" else route.start if route.start == self.flight.origin else None
        if pad is not None and self.pos[2] <= pad[2]:
            return True
        v = route.volumes
        now = v[(v[:, 3] <= tau) & (v[:, 4] > tau)]
        if phase == "descend":
            now = now[now[:, 2] < self.pos[2] / self.grid.sz]      # only what is still below
        if not len(now):
            return True
        now[:, 3] = t
        now[:, 4] = t + 1
        return self.lib.check(now)[0] != -EBUSY

    def _over(self, point) -> bool:
        """In the voxel column of `point`."""
        voxel_of = self.grid.voxel_of
        return voxel_of(*self.pos)[:2] == voxel_of(*point)[:2]

    def _claim_lost(self) -> bool:
        res = self.lib.query(self.cd)
        return isinstance(res, int) or res["state"] == CONTINGENT

    def _go_to(self, target, z_max: float = math.inf) -> None:
        """Fly to a point and hover there, not above `z_max` on the way."""
        x, y, z = self.pos
        vx, vy, vz = self.vel
        gain, accel2, cap, coast = self.gain, 2.0 * self.accel, self.cap, self.coast
        # Measured from where the present velocity still carries the drone, or it would swing past the point.
        dx, dy, dz = target[0] - x - coast * vx, target[1] - y - coast * vy, min(target[2], z_max) - z - coast * vz
        d = math.hypot(dx, dy)
        k = min(gain, math.sqrt(accel2 / d), cap / d) if d > 0.0 else 0.0
        h = abs(dz)
        kz = min(gain, math.sqrt(accel2 / h), cap / h) if h > 0.0 else 0.0
        self.world.set_velocity_setpoint(self.fid, (dx * k, dy * k, dz * kz))

    # ---- hold (spec 5.3, 8.2) -----------------------------------------------------------------------
    def _start_hold(self) -> None:
        lib = self.lib
        self._cancel_request()
        # The hold volume is around the last reported position: make that the current one.
        lib.report(REPORT_SELF, (*self.pos, *self.vel, self.now))
        cd = lib.hold()
        self.state = HOLDING
        self.boost = False
        self.route = self.cd = self.plan_pos = None
        self.next_try = self.now + self.hold_retry
        self.hold_target = self.pos
        if cd < 0:                     # never observed: hover where we are
            self.hold_cd = None
            return
        self.hold_cd = cd
        res = lib.read(cd)
        if isinstance(res, tuple) and len(res[1]):
            ix, iy, iz = max(res[1][:, :3].tolist(), key=lambda v: v[2])
            self.hold_target = self.grid.center(ix, iy, iz)

    def _hold(self, t: int) -> None:
        if self.boost:                 # outside every volume that is ours: was the hold cut or clipped?
            res = self.lib.query(self.hold_cd)
            state = CONTINGENT if isinstance(res, int) else res["state"]
            if state == CONTINGENT:
                self._start_hold()     # a new hold is the only way back to a regular claim in the air
            elif state == NONCONFORMING:
                self._cancel_request()
                self.next_try = self.now + 1
            else:
                self.boost = False
        x, y, z = self.pos
        target = self.hold_target
        grid = self.grid
        at = grid.voxel_of(x, y, z)
        goal = grid.voxel_of(*target)
        ahead = grid.voxel_of(x + self.vel[0] * self.tick_s, y + self.vel[1] * self.tick_s, z)
        # The free layer is ours only above the hold voxel. Unless the drone is in that column and stays there,
        # it climbs to just below the top of the layer it is in, which its old claim still covers.
        stays = at[:2] == goal[:2] == ahead[:2]
        z_max = math.inf if stays else (at[2] + 1) * grid.sz - self.tol
        self._go_to(target, z_max)

        if self.req_cd is not None:
            res = self._poll(t)
            if res > 0:
                self._resume()
            elif res < 0:
                self.next_try = self.now + self.hold_retry
        elif self.now >= self.next_try and at == goal:
            self._ask_from_hold()

    def _ask_from_hold(self) -> None:
        now, target = self.now, self.hold_target
        depart = now + 1 + self.t_buf
        self.next_try = now + self.hold_retry
        # Ordered to land: straight down if possible; if not (a building below), a new route, tried in turn.
        descent = self.landing and not self.tried_descent
        self.tried_descent = descent
        if descent:
            route = self.planner.plan_descent(target, depart, now=now)
        else:
            route = self.planner.plan_from(target, self.flight.dest, depart, now=now)
        if route is None:
            return
        if self.claims:
            self._ask(route, CLAIM_EMERGENCY if descent else 0)
        else:
            self.req_route = route
            self._resume()

    def _resume(self) -> None:
        self._adopt()
        if self.hold_cd is not None:
            self.lib.release(self.hold_cd)
            self.hold_cd = None
        self.state = FLYING

    # ---- landing by order (SIG_LAND) ----------------------------------------------------------------
    def _try_descent(self, t: int) -> None:
        """Keep flying the route until a column down to the ground is granted at the point where the drone
        can stop. Over a building the claim is refused, and the next tick tries further along; the last
        column on the route is the destination pad's own."""
        route = self.route
        if self.req_cd is not None:
            if self._poll(t) <= 0:
                return
            # What is left of the old claim covers the braking distance.
            self.lib.release(self.cd, self.req_route.t_depart)
            self._adopt()
            return
        tau = t if self.tau is None else self.tau
        if t < route.t_depart or route.phase_at(tau + 1) in ("descend", "done"):
            return
        now = self.now
        px, py, pz, vx, vy, vz = route.state_at(tau + 1)   # where the answer will find us
        v = math.sqrt(vx * vx + vy * vy + vz * vz)
        k = v / (2.0 * self.stop_accel) + self.lag         # braking distance / v
        descent = self.planner.plan_descent((px + vx * k, py + vy * k, pz + vz * k), now + 1 + self.t_buf, now=now)
        if self.claims:
            self._ask(descent, CLAIM_EMERGENCY)
        else:
            self.req_route = descent
            self._adopt()

    # ---- signal handlers (run inside check_in) ------------------------------------------------------
    def _on_hold(self, sig: int) -> None:
        if self.done or self.ending is not None:
            return
        if self.state == GROUND:
            # Nothing to stop: give the claim back and plan again, which also asks for a later departure.
            self._cancel_request()
            if self.cd is not None:
                self.lib.release(self.cd)
            self.route = self.cd = None
        elif self.state == HOLDING:
            self._cancel_request()
            self.next_try = self.now + self.hold_retry
        elif self.route.cruise_iz < 0 or self.route.phase_at(
                self.now + 1 if self.tau is None else self.tau) in ("descend", "done"):
            pass                       # last metres to the ground: getting down is the safe thing to do
        else:
            self._start_hold()

    def _on_resume(self, sig: int) -> None:
        if self.state == HOLDING:
            self.next_try = self.now

    def _on_land(self, sig: int) -> None:
        self.landing = True

    def _on_conform(self, sig: int) -> None:
        self.boost = True

    def _on_end(self, sig: int) -> None:
        self.world.set_velocity_setpoint(self.fid, (0.0, 0.0, 0.0))
        self._finish(EXIT_TERMINATED, "terminated")

    def _ignore(self, sig: int) -> None:
        pass

    # ---- the end --------------------------------------------------------------------------------------
    def _finish(self, code: int, reason: str) -> None:
        """The program is over. Terminated in the air: end() at once, the drone hovers on.

        On the ground: the claim is given back and the drone leaves the world now, and end() follows in the next
        step. The radar has already seen the drone in this tick; if its actor were gone when the kernel takes that
        scan in, the detection would be an unknown object and close the airspace around the pad.
        """
        if code == EXIT_TERMINATED and self.state != GROUND:
            self._end(code, reason)
            return
        x, y, z = self.pos
        self.lib.report(REPORT_SELF, (x, y, z, *self.vel, self.now))
        if self.cd is not None:
            self.lib.release(self.cd)
        self.world.remove(self.fid)
        self.state = GROUND
        self.ending = (code, reason)
        if code == EXIT_ARRIVED:
            self.recorder.flight_arrived(self.flight.fid, (self.now + 1) * self.tick_s)

    def _end(self, code: int, reason: str) -> None:
        self.lib.end(code)
        self.done = True
        self.recorder.flight_ended(self.flight.fid, (self.now + 1) * self.tick_s, code, reason)
