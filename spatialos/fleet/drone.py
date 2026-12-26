"""The program of a fleet drone: one kernel actor for the whole run (DESIGN 10.1, 10.2, 10.6).

Flying, holding and landing are `DeliveryActor`'s. This file adds what is around a flight: the rack, pads and bays,
the search for a slot, the way back from a roof, and what a drone does about a weather notice.

A job is two legs, out and back; each is a flight of its own for the evaluator. The way back is asked for as soon as
the way out is granted: a drone that lands on a roof without one would have to stand there in other drones' way.
In the rack the drone is not in the world and sleeps: it only calls the kernel often enough to keep its link.
"""
from __future__ import annotations

import math
from math import ceil

import numpy as np

from spatialos.actors.delivery import (EXIT_ARRIVED, FLYING, GROUND, HOLDING, REQUESTED, DeliveryActor)
from spatialos.fleet.dispatch import BIG, SMALL
from spatialos.kernel.calls import REPORT_SELF
from spatialos.kernel.errno import EACCES, EBUSY
from spatialos.kernel.signals import SIG_SLOT, SIG_WEATHER
from spatialos.lib.route import next_slot

# Where the drone is in its cycle. OUT covers the pad, the flight and the roof: everything in the world.
IDLE, ASKING, BOOKED, OUT, DOCKING, QUEUED, CHARGING = range(7)

EXIT_CLOSED = 2          # a leg given back because weather closed its way


class Leg:
    """One flight of a job; `fid`, `origin` and `dest` are what DeliveryActor wants to know."""

    __slots__ = ("fid", "origin", "dest", "start", "pads", "place", "back", "ready", "wait_first",
                 "since", "asked", "tries", "waited", "routes")

    def __init__(self, fid: int, origin: tuple, start: int, pads: list[int], *, back: bool, ready: int,
                 wait_first: int = 0, since: int | None = None) -> None:
        self.fid = fid
        self.origin = self.dest = origin
        self.start = start                   # place it leaves from
        self.pads = pads                     # places it may go to
        self.place = start                   # the one it goes to, once it has asked
        self.back = back
        self.ready = ready                   # first tick it can depart
        self.wait_first = wait_first         # ticks on the pad before departure
        self.since = since                   # tick from which it stands at `start`; None: it is in the rack
        self.asked = None                    # departure asked for first
        self.tries = 0
        self.waited = False
        self.routes: dict = {}               # (start, place) -> the straight way, planned once


class FleetDrone(DeliveryActor):
    __slots__ = ("spec", "cls", "desk", "at", "stage", "wake_tick", "order", "load", "target", "busy_until",
                 "want", "back", "back_route", "back_cd",
                 "stand_cd", "stand_until", "amending", "req_place", "req_id", "stay_cd", "waits", "new_fid")

    def __init__(self, num: int, spec, lib, world, home: int, desk, cfg, recorder, new_fid) -> None:
        rack = tuple(desk.layout.stations[home].tolist())
        super().__init__(lib, world, spec.planner, Leg(num, rack, 0, [], back=True, ready=0), cfg,
                         recorder, claims=True, reactive=False, direct_random_layer=False, rng=None)
        self.spec = spec
        self.cls = spec.cls
        self.desk = desk
        self.new_fid = new_fid               # () -> number of the next leg
        self.at = home                       # the station whose rack it is in, or that it left from
        self.stage = IDLE
        self.wake_tick = -1
        self.order = None
        self.load = 0
        self.target = None                   # big: the sub-station the load is for
        self.busy_until = None               # dropping or unloading
        self.want = None                     # the leg a slot is looked for: `flight` or `back`
        self.back = None                     # the way back while the drone is on its way out,
        self.back_route = self.back_cd = None    # and its claim once granted
        self.stand_cd = None                 # the claim that covers the drone standing on its pad or roof
        self.stand_until = 0
        self.stay_cd = None                  # a request to stand there longer
        self.amending = False                # a notice closes space on the way: find another one
        self.req_place = None                # the place the queued request goes to
        self.req_id = 0                      # and its claim id
        self.waits = None                    # (notice, where) logged last
        lib.on_signal(SIG_WEATHER, True, self._on_weather)
        lib.on_signal(SIG_SLOT, True, self._on_slot)

    # ---- called by the runner ------------------------------------------------------------------------------
    def step(self, now: int) -> None:
        if self.stage == OUT:
            super().step(now)
            return
        self.now = now
        self.lib.check_in()
        if self.stage == ASKING or self.stage == BOOKED:
            self._seek(now + 1)
        elif self.stage == DOCKING:
            self._dock()

    def nap(self, now: int) -> None:
        """In the rack: keep the link, take signals."""
        self.now = now
        self.lib.check_in()

    def wake(self, now: int) -> None:
        self.now = now
        if self.stage == BOOKED:
            self._appear()
        elif self.stage == CHARGING:
            self._charged()

    # ---- called by the dispatcher ----------------------------------------------------------------------------
    def deliver(self, order: int, pad: int, now: int) -> None:
        """Small: one parcel to the roof of `order`."""
        desk = self.desk
        self.order, self.load = order, 1
        self._start_leg(pad, [desk.n_pads + order], now + 1, 0)

    def haul(self, station: int, pad: int, now: int) -> None:
        """Big: a full load to `station`."""
        desk = self.desk
        self.target, self.load = station, self.spec.payload
        self._start_leg(pad, desk.pads_to_reach(station, BIG), now + 1 + desk.load, desk.load)

    def _start_leg(self, pad: int, pads: list[int], ready: int, wait_first: int) -> None:
        desk = self.desk
        self.flight = Leg(self.new_fid(), desk.xyz[pad], pad, pads, back=False, ready=ready, wait_first=wait_first)
        desk.asking[pad] = True
        self._look_for_way()

    def _look_for_way(self) -> None:
        self.stage = ASKING
        self.want = self.flight
        self.next_try = self.now
        self.desk.active[self.fid] = self

    # ---- a slot for the leg that is wanted --------------------------------------------------------------------
    def _seek(self, t: int) -> None:
        if self.req_cd is not None:
            res = self._poll(t)
            if res > 0:
                self._granted()
            elif res < 0:
                self._refused(res)
        elif self.want is not None and self.now >= self.next_try:
            self._ask_earliest()

    def _plan(self, leg: Leg, start: int, place: int, layer: int | None = None):
        """The earliest flight of `leg` from `start` to `place`, around what is closed; None if there is no way.
        `layer`: in this one instead of the one that the heading rule gives."""
        now, desk = self.now, self.desk
        depart = max(leg.ready, now + 1 + self.t_buf)
        planner, closed = self.planner, desk.closed[self.cls]
        key = start, place, layer
        if key not in leg.routes:
            a, b = desk.xyz[start], desk.xyz[place]
            if layer is None:
                leg.routes[key] = planner.plan(a, b, depart, now=now)
            else:
                h = self.grid.layer_center_z(layer)
                leg.routes[key] = planner.plan_path([a, (a[0], a[1], h), (b[0], b[1], h), b], depart, now=now)
        route = leg.routes[key]
        if route is not None:
            route = route.shifted(depart - route.t_depart, now)
        if route is not None and closed and _cut(route.volumes, closed):
            route = next(iter(planner.amend(route, now + 1, now, closed)), None)
        if route is None:
            return None
        return self._with_stay(route.held(leg.wait_first), place)

    def _with_stay(self, route, place: int):
        """`route` with the claim for the time the drone will stand at its end. In a box that closes meanwhile it
        is the hold of `_stay` that keeps the voxel. None if the flight itself is closed."""
        closed = self.desk.closed[self.cls]
        longer = route.held(0, self._wait_at(place))
        if closed and _cut(longer.volumes, closed):
            return None if _cut(route.volumes, closed) else route
        return longer

    def _ways(self, leg: Leg) -> list[tuple[int, int]]:
        """(from, to) to try, the least booked pads first."""
        desk = self.desk
        starts = [leg.start]
        if leg.since is None:                # in the rack: any free pad of the station will do
            starts += [p for p in desk.pads_to_leave(self.at) if p != leg.start]
        pads = sorted(leg.pads, key=desk.booked.__getitem__) if len(leg.pads) > 1 else leg.pads
        return [(a, b) for a in starts for b in pads]

    def _ask_earliest(self) -> None:
        leg = self.want
        if leg.back:
            leg.pads = self._home_pads(leg)
        for start, place in self._ways(leg):
            route = self._plan(leg, start, place)
            if route is not None:
                if leg.asked is None:        # the evaluator's clock of this leg starts with the first request
                    leg.asked = route.t_depart
                    self.recorder.flight_spawned(leg.fid, leg.ready * self.tick_s, self.planner.unimpeded_time(
                        self.desk.xyz[start], self.desk.xyz[place]))
                self._request(route, start, place)
                return
        self._no_way(leg)

    def _request(self, route, start: int, place: int) -> None:
        leg, desk = self.want, self.desk
        if start != leg.start:
            desk.asking[leg.start] = False
            leg.start, leg.origin = start, desk.xyz[start]
        if start < desk.n_pads:
            desk.asking[start] = True
        leg.tries += 1
        err = self._ask(self._from_stand(route, leg.since))
        if err:                              # a table is full
            self._wait(err)
            return
        self._asked(place, desk.pad_name(start), route.t_depart - leg.asked)

    def _from_stand(self, route, since: int | None):
        """`route` with the claim of its start voxel for a drone that is there from tick `since` on."""
        if since is None:
            return route
        return route.held(max(route.t_depart - self.t_buf - max(since, self.now), 0))

    def _slot(self, route, since: int | None, max_delay: int) -> int | None:
        """The smallest delay with which `route`, and the place where the drone stands until then, is free."""
        delay, _ = next_slot(self.lib, route, self.now, max_delay)
        if delay is None or since is None:
            return delay
        t0, t1 = max(since, self.now), route.t_depart + delay - self.t_buf
        if t0 < t1 and self.lib.check(np.array([[*self.grid.voxel_of(*route.start), t0, t1]]))[0]:
            return None                      # somebody passes there before; a later departure does not help
        return delay

    def _asked(self, place: int, origin: str, delay: int) -> None:
        """A request is in the kernel's queue."""
        desk, route = self.desk, self.req_route
        self.req_place = place
        self.req_id = desk.kernel.claim_id_of(self.lib.id, self.req_cd)
        desk.log("request", self.fid, claim=self.req_id, **{"from": origin, "to": desk.pad_name(place),
                                                            "class": self.spec.name},
                 n=len(route.volumes), t0=int(route.volumes[0, 3]), delay=delay)

    def _refused(self, code: int) -> None:
        """Asks for the next free slot over all pads; for another way after a weather refusal."""
        leg, desk, now = self.want, self.desk, self.now
        if code == -EACCES:
            desk.log("refused", self.fid, claim=self.req_id, code=code, offer=None)
            desk.read_weather(self.lib)
            self._ask_earliest()
            return
        best = None
        limit = leg.ready + desk.max_delay
        ways = [(*way, None) for way in self._ways(leg)]
        while ways:
            for start, place, layer in ways:
                route = self._plan(leg, start, place, layer)
                if route is None:
                    continue
                delay = self._slot(route, leg.since, limit - route.t_depart)
                if delay is not None:
                    best = (route, delay, start, place)
                    limit = route.t_depart + delay - 1
            # Too late for its taste: the other layers too, from the best pads so far.
            if ways[0][2] is None and limit >= leg.ready + desk.retry and not desk.closed[self.cls]:
                ends = ways[0][:2] if best is None else best[2:]
                ways = [(*ends, layer) for layer in self.planner.layers]
            else:
                ways = []
        if best is None:
            self._wait(code)
            return
        route, delay, start, place = best
        desk.log("refused", self.fid, claim=self.req_id, code=code, offer=route.t_depart + delay - leg.asked)
        self._request(route.shifted(delay, now), start, place)

    def _wait(self, code: int) -> None:
        """No slot within max_delay: ask again later, from the earliest departure on."""
        leg, desk = self.want, self.desk
        desk.log("refused", self.fid, claim=self.req_id, code=code, offer=None)
        leg.waited = True
        if leg.start < desk.n_pads:
            desk.asking[leg.start] = False
        self.next_try = self.now + desk.retry
        leg.ready = max(leg.ready, self.next_try)

    def _granted(self) -> None:
        leg, desk, now = self.want, self.desk, self.now
        if self._shut(self.req_route):       # a notice came between the request and the answer
            self._cancel_request()
            self._ask_earliest()
            return
        self.want = None
        leg.place = self.req_place
        leg.dest = desk.xyz[leg.place]
        self._note_grant(self.req_route, leg.tries, leg.waited)
        desk.delays.append(self.req_route.t_depart - leg.asked)
        desk.counts["waited" if leg.waited else "first_try" if leg.tries == 1 else "offered"] += 1
        desk.book(self.req_route, leg.start, leg.place)
        if leg.start < desk.n_pads:
            desk.asking[leg.start] = False
        if leg is self.back:
            self.back_route, self.back_cd = self.req_route, self.req_cd
            self.req_cd = self.req_route = None
            if self.stage == BOOKED:
                del desk.active[self.fid]    # nothing to do until it has to be on its pad
            return
        self._adopt()
        if leg.since is not None:            # the new claim covers the drone where it stands
            self._leave_stand()
        if not leg.back:
            self._plan_back()
        if self.stage != OUT:
            appear = self.route.t_depart - self.t_buf - leg.wait_first - 1     # in the world when the claim starts
            if appear <= now:
                self._appear()
                super().step(now)
            else:
                self.stage = BOOKED
                desk.wake_at(appear, self)

    def _note_grant(self, route, tries: int, waited: bool = False) -> None:
        desk = self.desk
        desk.log("granted", self.fid, claim=self.req_id, t_depart=route.t_depart, t_arrive=ceil(route.t_arrive),
                 layer=route.cruise_iz, tries=tries, waited=waited)
        if desk.trace is not None:
            desk.trace.granted(self.req_id, self.fid, route, self.now)

    # ---- the way back, while the drone is on its way out ----------------------------------------------------------
    def _plan_back(self) -> None:
        """Looks for a way back that fits the arrival of `route`. The one there was does not any more."""
        self._drop_back()
        leg = self.flight
        if not self._wait_at(leg.place):     # it ends in the rack there
            if self.back is not None:
                self.recorder.flight_ended(self.back.fid, (self.now + 1) * self.tick_s, EXIT_CLOSED, "closed")
                self.back = None
            return
        fid = self.new_fid() if self.back is None else self.back.fid
        arrive = ceil(self.route.t_arrive)
        self.back = self.want = Leg(fid, self.desk.xyz[leg.place], leg.place, [], back=True,
                                    ready=arrive + self._handling(), since=arrive - self.t_buf)
        self.next_try = self.now
        self.desk.active[self.fid] = self

    def _drop_back(self) -> None:
        if self.back is None:
            return
        if self.want is self.back:
            self._cancel_request()
            self.want = None
        if self.back_cd is not None:
            self.lib.release(self.back_cd)
            self.back_route = self.back_cd = None

    def _handling(self) -> int:
        """Ticks it takes to hand over the load."""
        if not self.load:
            return 0
        return self.desk.drop if self.cls == SMALL else self.desk.unload

    def _leave_stand(self) -> None:
        if self.hold_cd is not None:
            self.lib.release(self.hold_cd)
            self.hold_cd = None
        for cd in (self.stand_cd, self.stay_cd):
            if cd is not None:
                self.lib.release(cd)
        self.stand_cd = self.stay_cd = None

    # ---- in the world, on a pad or a roof ---------------------------------------------------------------------
    def _appear(self) -> None:
        self.stage = OUT
        self.state = GROUND
        self.world.spawn(self.fid, self.flight.origin)
        self.desk.active[self.fid] = self

    def _ground(self, t: int) -> None:
        route = self.route
        if self.busy_until is not None and (t >= self.busy_until or route is not None and t >= route.t_depart):
            self._hand_over()
        if route is None:
            if self.hold_cd is None and t + self.t_buf >= self.stand_until:
                self._stay(t)
            self._seek(t)
            return
        if self.want is not None:
            self._seek(t)
        if t >= route.t_depart:
            leg, desk = self.flight, self.desk
            desk.log("departed", self.fid, at=desk.pad_name(leg.start))
            desk.flying(self.cls, 1)
            self._depart(t)

    def _stay(self, t: int) -> None:
        """The claim of the place runs out before there is a way on: a longer one, up to the next claim of somebody
        else. If that is too near, a hold, which takes the voxel from the other."""
        lib, now, desk = self.lib, self.now, self.desk
        voxel = self.grid.voxel_of(*self.flight.origin)
        if self.stay_cd is not None:
            res = lib.query(self.stay_cd)
            if isinstance(res, int):
                self.stay_cd = None
            elif res["state"] == REQUESTED:
                return
            else:
                cd, self.stay_cd = self.stay_cd, None
                self._leave_stand()
                self.stand_cd, self.stand_until = cd, res["t1"]
                if desk.trace is not None:
                    desk.trace.claim(desk.kernel.claim_id_of(lib.id, cd), self.fid, lib.read(cd)[1], now)
                return
        until = now + desk.retry + 2 * self.t_buf
        code = -EBUSY
        while code == -EBUSY and until > t + 2 * self.t_buf:
            code, conflicts = lib.check([(*voxel, now, until)])
            if conflicts:
                until = conflicts[0][1]
        if code == 0:
            cd = lib.claim([(*voxel, now, until)])
            if cd >= 0:
                self.stay_cd = cd
                return
        self._cancel_request()               # hold() would
        # Given back now: once its time is over the kernel may give its descriptor to the next claim.
        self._leave_stand()
        cd = lib.hold()
        self.hold_cd = cd if cd >= 0 else None

    def _hand_over(self) -> None:
        desk, leg = self.desk, self.flight
        self.busy_until = None
        if self.cls == SMALL:
            desk.log("delivered", self.fid, house=self.order, parcels=self.load)
            desk.counts["parcels_small"] += self.load
            desk.counts["deliveries_small"] += 1
            self.order = None
        else:
            s = desk.pad_station[leg.start]
            desk.add_stock(s, self.load)
            desk.incoming[self.target] -= self.load
            desk.log("stocked", self.fid, station=s, parcels=self.load, stock=desk.stock[s])
            desk.counts["parcels_big"] += self.load
            desk.counts["deliveries_big"] += 1
            self.target = None
        self.load = 0

    def _home_pads(self, leg: Leg) -> list[int]:
        """Pads of the station it left from, or of the nearest one that weather does not close by then."""
        desk = self.desk
        for s in desk.near[self.at]:
            pads = desk.pads_to_reach(s, self.cls) if self.cls == SMALL else desk.arrivals[s]
            if not desk.notices:
                return pads
            arrive = max(leg.ready, self.now) + self.planner.unimpeded_time(leg.origin, desk.xyz[pads[0]])
            if desk.closed_pad(self.cls, pads[0], arrive - self.t_buf, arrive + self.t_buf) is None:
                return pads
        return []

    def _no_way(self, leg: Leg) -> None:
        """No route at all: weather is in the way, or (it was not when the city was built) a building."""
        desk = self.desk
        here = desk.closed_pad(self.cls, leg.start, self.now, leg.ready + self.t_buf)
        if not leg.back:
            there = (desk.closed_pad(self.cls, place, self.now, self.now + desk.max_delay) for place in leg.pads)
            self._shelve(here or next(filter(None, there), None))
            return
        leg.waited = True
        self.next_try = self.now + desk.retry
        if here is not None:                 # it sits the wind out
            self.next_try = here[1]
            leg.ready = max(leg.ready, here[1])
            if leg is self.flight:
                self._log_wait("roof" if leg.start >= desk.n_pads else "station")

    def _shelve(self, shut) -> None:
        """A job that cannot start: the parcels stay here and the drone is free for another order."""
        desk, leg, now = self.desk, self.flight, self.now
        self._log_wait("station")
        if leg.asked is not None:
            self.recorder.flight_ended(leg.fid, (now + 1) * self.tick_s, EXIT_CLOSED, "closed")
        if leg.start < desk.n_pads:
            desk.asking[leg.start] = False
        if self.stage == OUT:                # it was loading
            self._leave_world()
        del desk.active[self.fid]
        if self.cls == SMALL:
            desk.add_stock(self.at, self.load)
            desk.reopen(self.order, now + desk.retry if shut is None else shut[1])
            self.order = None
        else:
            desk.incoming[self.target] -= self.load
            self.target = None
        self.load = 0
        self.want = None
        self.stage = IDLE
        desk.idle[self.at].append(self)

    def _log_wait(self, where: str) -> None:
        desk = self.desk
        notice = next(iter(desk.notices), None)
        if notice is not None and self.waits != (notice, where):
            self.waits = (notice, where)
            desk.log("waits", self.fid, notice=notice, where=where)
            desk.counts["waits_" + where] += 1

    # ---- the end of a leg ----------------------------------------------------------------------------------------
    def _finish(self, code: int, reason: str) -> None:
        if code != EXIT_ARRIVED:             # SIG_END
            super()._finish(code, reason)
            return
        desk, leg, now, t = self.desk, self.flight, self.now, self.now + 1
        self.recorder.flight_arrived(leg.fid, t * self.tick_s)
        self.recorder.flight_ended(leg.fid, t * self.tick_s, code, reason)
        desk.log("landed", self.fid, at=desk.pad_name(leg.place))
        desk.flying(self.cls, -1)
        self.state = GROUND
        self.amending = False
        if self._wait_at(leg.place):
            self._stand(t)
            return
        self._leave_world()
        self.at = desk.pad_station[leg.place]
        if self.order is not None:           # turned away from its roof: the parcel is in the stock here now
            desk.add_stock(self.at, self.load)
            desk.reopen(self.order, now)
            self.order, self.load = None, 0
        self.stage = DOCKING

    def _stand(self, t: int) -> None:
        """Landed on the roof, or on the pad with the load. The way back is granted, or still looked for."""
        leg, here = self.flight, self.cd
        self.world.set_velocity_setpoint(self.fid, (0.0, 0.0, -self.tol))
        stand_until = self.desk.pad_end(self.route, leg.dest)
        if self.load:
            self.busy_until = t + self._handling()
        if self.back is None:                # back on the roof it came from
            self.back = self.want = Leg(self.new_fid(), leg.dest, leg.place, [], back=True, ready=t, since=t)
            self.next_try = self.now
        self.flight, self.back = self.back, None
        self.route, self.back_route = self.back_route, None
        self.cd, self.back_cd = self.back_cd, None
        self.tau = self.plan_pos = None
        if self.route is None:
            self.stand_cd, self.stand_until = here, stand_until
        else:                                # its claim covers the drone here too
            self.lib.release(here)

    def _leave_world(self) -> None:
        """Into the rack. The last report keeps the radar echo of this tick from being an unknown object."""
        self.lib.report(REPORT_SELF, (*self.pos, *self.vel, self.now))
        self._cancel_request()
        if self.cd is not None:
            self.lib.release(self.cd)
        self._leave_stand()
        self.route = self.cd = None
        self.world.remove(self.fid)

    # ---- bays -----------------------------------------------------------------------------------------------------
    def _dock(self) -> None:
        desk = self.desk
        place = self.lib.dock(desk.station_name(self.at))
        desk.log("dock", self.fid, station=self.at, place=place)
        del desk.active[self.fid]
        if place == 0:
            self._charge()
        else:
            self.stage = QUEUED
            desk.bays_changed(self.at, self.lib)

    def _charge(self) -> None:
        desk = self.desk
        self.stage = CHARGING
        desk.log("charging", self.fid, station=self.at, place=desk.bays_changed(self.at, self.lib))
        desk.wake_at(self.now + self.spec.charge_ticks, self)

    def _on_slot(self, sig: int) -> None:
        if self.stage == QUEUED:
            self._charge()

    def _charged(self) -> None:
        desk = self.desk
        self.lib.undock()
        desk.log("charged", self.fid, station=self.at, place=desk.bays_changed(self.at, self.lib))
        self.stage = IDLE
        desk.idle[self.at].append(self)

    # ---- signals ----------------------------------------------------------------------------------------------------
    def _on_hold(self, sig: int) -> None:
        """Space was taken from a claim: of the way back, or of the flight. In the air the latter means a hold;
        standing somewhere, another slot, and a hold for the voxel the drone is in."""
        if self.stage not in (ASKING, BOOKED, OUT):
            return
        if self.state != HOLDING and self.back_route is not None and self._taken(self.back_route):
            self._plan_back()
            if not self._taken(self.route):
                return
        if self.stage == OUT and self.state != GROUND:
            super()._on_hold(sig)
        elif self.route is not None and self._taken(self.route):
            self._drop_route()
        elif self.stage == OUT and self.route is None:
            self.stand_until = self.now

    def _taken(self, route) -> bool:
        """Is any of what is left of `route` somebody else's?"""
        v = route.volumes
        v = v[v[:, 4] > self.now]
        v[:, 3] = np.maximum(v[:, 3], self.now)
        return len(v) > 0 and self.lib.check(v)[0] != 0

    def _drop_route(self) -> None:
        """The way that was granted, for a drone that has not left yet, is no good any more."""
        leg = self.flight
        self._drop_back()
        self.lib.release(self.cd)
        self.route = self.cd = None
        leg.ready = max(leg.ready, self.now + 1)
        if self.stage == BOOKED:
            self._look_for_way()
            return
        self.want = leg
        leg.since = self.stand_until = self.now      # nothing covers the drone on its pad now
        self.next_try = self.now

    def _on_weather(self, sig: int) -> None:
        desk = self.desk
        desk.read_weather(self.lib)
        desk.counts["notified"] += 1
        if self.back_route is not None and self._shut(self.back_route):
            self._plan_back()
        if self.route is None or not self._shut(self.route):
            return
        if self.state == FLYING and self.stage == OUT:
            self.amending = True
            self.next_try = self.now
        else:
            self._drop_route()

    def _on_conform(self, sig: int) -> None:
        super()._on_conform(sig)
        if self.desk.in_gusts(self.pos, self.now + 1):
            self.desk.counts["nonconforming_in_box"] += 1

    # ---- weather in the air ---------------------------------------------------------------------------------------------
    def _fly(self, t: int) -> None:
        if self.amending:
            self._amend(t)
            if self.state != FLYING:
                self._hold(t)
                return
        elif self.want is not None:
            self._seek(t)
        super()._fly(t)

    def _amend(self, t: int) -> None:
        """Another end for the flight, on the same plan clock. The old claim is flown until a new one is granted."""
        desk, now = self.desk, self.now
        if self.want is not None:            # the way back can wait
            self._drop_back()
        if self.req_cd is not None:
            res = self.lib.query(self.req_cd)
            if not isinstance(res, int):
                if res["state"] != REQUESTED:
                    self._switch()
                return
            desk.log("refused", self.fid, claim=self.req_id, code=res, offer=None)
            self.req_cd = self.req_route = None
            self.next_try = now
        shut = self._shut(self.route)
        if not shut:
            self.amending = False
            if self.back is not None and self.back_route is None:
                self._plan_back()
            return
        if now >= self.next_try:
            for route, place in self._other_ends(desk.closed[self.cls]):
                if self.lib.check(route.volumes)[0] == 0 and not self._ask(route):
                    self._asked(place, desk.pad_name(self.flight.start), 0)
                    break
            else:
                self.next_try = now + self.hold_retry
        # Last moment to stop outside the box: braking distance plus the time margin of the claim.
        if self.req_cd is None and t + ceil(self.cruise / self.accel) + self.t_buf >= shut                 and not self._in_box():
            self._start_hold()

    def _shut(self, route) -> int:
        """First tick in which a notice closes `route` to a drone still on its way; 0 if none does. What is
        claimed after the landing does not count: on the ground the drone may sit the wind out."""
        closed = self.desk.closed[self.cls]
        if not closed:
            return 0
        v = route.volumes
        v = v[(v[:, 4] > self.now) & (v[:, 3] < route.t_arrive)]
        v[:, 4] = np.minimum(v[:, 4], ceil(route.t_arrive))
        return _cut(v, closed)

    def _other_ends(self, closed: list):
        """(route, place it ends at): to the same end if that stays open; else, or if the drone is in the box and
        cannot get out that way in time, to a station."""
        desk, leg, route = self.desk, self.flight, self.route
        tau = float(self.now + 1) if self.tau is None else self.tau
        amend, now = self.planner.amend, self.now
        end = desk.closed_pad(self.cls, leg.place, route.t_arrive - self.t_buf, route.t_arrive + self.t_buf)
        inside = self._in_box()
        if end is None:
            for found in amend(route, tau, now, closed):
                yield self._with_stay(found, leg.place), leg.place
            if not inside:
                return
        for place in self._shelters(self.pos if inside else leg.dest):
            for found in amend(route, tau, now, closed, desk.xyz[place]):
                if found.end == desk.xyz[place]:
                    yield self._with_stay(found, place), place
        if inside and leg.start >= desk.n_pads:       # no station is near enough: back onto the roof
            for found in amend(route, tau, now, closed, leg.origin):
                if found.end == leg.origin:
                    yield found, leg.start

    def _in_box(self) -> bool:
        """In a box that is or will be closed."""
        return self.desk.notice_at(self.cls, self.grid.voxel_of(*self.pos), 0, math.inf) is not None

    def _shelters(self, near: tuple):
        """The least booked pad of each station that can be reached before weather closes it, nearest to `near`
        first."""
        desk, pos = self.desk, self.pos
        place = self.flight.place
        like = desk.pad_station[place] if place < desk.n_pads else self.at
        for s in desk.stations_by_distance(like, near):
            pad = desk.pads_to_reach(s, self.cls)[0]
            x, y, _ = desk.xyz[pad]
            arrive = self.now + math.hypot(x - pos[0], y - pos[1]) / self.cruise
            if desk.closed_pad(self.cls, pad, arrive, arrive + self.t_buf) is None:
                yield pad

    def _wait_at(self, place: int) -> int:
        """Ticks on the ground after landing: a small drone on a roof, a loaded big one on any pad. Others go into
        the rack at once."""
        desk = self.desk
        if place >= desk.n_pads:
            return desk.drop + desk.retry
        return desk.unload + desk.retry if self.cls == BIG and self.load else 0

    def _switch(self) -> None:
        """The new claim is granted and agrees with the old one up to here: fly it on the same clock."""
        desk, leg = self.desk, self.flight
        old, old_route, old_id = self.cd, self.route, desk.kernel.claim_id_of(self.lib.id, self.cd)
        self.cd, self.route = self.req_cd, self.req_route
        self.req_cd = self.req_route = None
        if old != self.cd:                   # else it was used up, and its descriptor given out again
            self.lib.release(old)
        self.amending = False
        place = self.req_place
        if place != leg.place:
            way = "back" if not leg.back and place < desk.n_pads and desk.pad_station[place] == self.at else "divert"
            self._turn_to(place)
        else:                                # a way around has more corners in plan view than the old one
            way = "around" if _corners(self.route) > _corners(old_route) else "layer"
        self._note_grant(self.route, 1)
        self._plan_back()
        desk.book(self.route, place)
        desk.counts["amended_" + way] += 1
        self.recorder.flight_layer(leg.fid, self.route.cruise_iz)
        desk.log("amended", self.fid, notice=next(iter(desk.notices), 0), way=way, old=old_id, new=self.req_id)

    def _turn_to(self, place: int) -> None:
        leg = self.flight
        leg.place, leg.dest = place, self.desk.xyz[place]

    # ---- hold ------------------------------------------------------------------------------------------------------------
    def _start_hold(self) -> None:
        self._drop_back()                    # the arrival is not known any more
        super()._start_hold()
        if self.amending or self.desk.closed[self.cls]:
            self._log_wait("hold")
        self.amending = False

    def _ask_from_hold(self) -> None:
        desk, leg, now, target = self.desk, self.flight, self.now, self.hold_target
        self.next_try = now + self.hold_retry
        closed = desk.closed[self.cls]
        place = leg.place
        depart = now + 1 + self.t_buf
        if closed:
            here = desk.notice_at(self.cls, self.grid.voxel_of(*target), now, depart)
            if here is not None:             # nothing but the hold is allowed in here
                self.next_try = here[1]
                return
            arrive = depart + self.planner.unimpeded_time(target, desk.xyz[place])
            if desk.closed_pad(self.cls, place, arrive - self.t_buf, arrive + self.t_buf):
                place = next(self._shelters(leg.dest), place)
        elif leg.back:                       # any pad of the station will do
            place = desk.pads_to_reach(desk.pad_station[place], self.cls)[0]
        route = self.planner.plan_from(target, desk.xyz[place], depart, now=now)
        if route is not None and closed and _cut(route.volumes, closed):
            route = next(iter(self.planner.amend(route, now + 1, now, closed)), None)
        if route is None:
            return
        route = self._with_stay(route, place)
        delay = self._slot(route, now, desk.max_delay)
        if delay is not None and not self._ask(self._from_stand(route.shifted(delay, now), now)):
            self._asked(place, "hold", delay)

    def _poll(self, t: int) -> int:
        res = super()._poll(t)
        if res < 0 and self.state == HOLDING:
            self.desk.log("refused", self.fid, claim=self.req_id, code=res, offer=None)
        return res

    def _resume(self) -> None:
        super()._resume()
        self.amending = self._shut(self.route) > 0           # a notice may have come before the answer
        self._turn_to(self.req_place)
        self._note_grant(self.route, 1)
        self._plan_back()
        self.desk.book(self.route, self.flight.place)


def _cut(volumes, closed: list) -> int:
    """First tick in which one of the volumes is closed; 0 if none is."""
    first = 0
    ix, iy, iz, t0, t1 = volumes.T
    for (x0, y0, z0, x1, y1, z1), c0, c1 in closed:
        hit = (t0 < c1) & (t1 > c0) & (ix >= x0) & (ix < x1) & (iy >= y0) & (iy < y1) & (iz >= z0) & (iz < z1)
        if hit.any():
            tick = max(int(t0[hit].min()), c0, 1)
            first = min(first, tick) if first else tick
    return first


def _corners(route) -> int:
    """Turns in plan view."""
    xy = [p[:2] for p in route.points]
    return sum(a != b for a, b in zip(xy, xy[1:]))
