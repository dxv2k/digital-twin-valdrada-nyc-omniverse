"""M4 acceptance (spec 12): faults staged in the real Sim (kernel, stub world, actors, evaluator) on s_small.

What the kernel should have done is worked out here from ground truth and from the space table just before
each tick, and compared with the event log.
"""
import math

import numpy as np
import pytest

from spatialos.config import load_config
from spatialos.kernel.calls import EV_CLAIM_STATE, EV_SIGNAL, ActorState, ClaimState
from spatialos.kernel.limits import INIT
from spatialos.kernel.signals import SIG_CONFORM, SIG_HOLD, SIG_RESUME, SIG_REVOKE
from spatialos.lib.libspace import LibSpace
from spatialos.lib.transport import InProc
from spatialos.run import Sim
from spatialos.scenario import Flight

WEST, EAST = (110.0, 510.0, 0.0), (890.0, 550.0, 0.0)       # voxel centres
KERNEL = load_config("s_small").kernel


def staged(*flights, **over):
    """A Sim over a 1 km city without buildings, with only the given (t_spawn, origin, dest) flights."""
    overrides = {"condition": "E", "city": {"coverage": 0.0},
                 "scenario": {"n_pads": 8, "airborne_target": 1, "warmup_s": 0, "measure_s": 1200}, **over}
    sim = Sim(load_config("s_small", overrides))
    for i, p in enumerate(p for _, o, d in flights for p in (o, d)):
        sim.kernel.add_pad(100 + i, p)
    sim.flights = [Flight(fid, t, 2 * fid, 2 * fid + 1, o, d, 0) for fid, (t, o, d) in enumerate(flights, start=1)]
    return sim


def traffic(ticks, **over):
    """The scenario's own city and traffic, `ticks` into the run."""
    sim = Sim(load_config("s_small", {"condition": "E", "scenario": {"warmup_s": 0}, **over}))
    for _ in range(ticks):
        sim.step_tick()
    return sim


def step_until(sim, condition, limit):
    for _ in range(limit):
        if condition():
            return
        sim.step_tick()
    assert condition(), f"not reached within {limit} ticks"


def in_cruise(sim, fid, min_x=0.0):
    actor = sim.actors.get(fid)
    return actor is not None and actor.airborne and actor.route is not None \
        and actor.route.phase_at(sim.kernel.now) == "cruise" and sim.world.own_state(fid)[0] >= min_x


def events(sim, kind, t=None, **match):
    return [e for e in sim.kernel.events.records if e["kind"] == kind and t in (None, e["t"])
            and all(e.get(k, e["detail"].get(k)) == v for k, v in match.items())]


def signalled(sim, sig, cause, t):
    return {e["actor"] for e in events(sim, EV_SIGNAL, t, sig=sig, cause=cause)}


class Before:
    """The volumes of every claim of the actors, taken just before each kernel tick."""

    def __init__(self, sim):
        self.kernel = kernel = sim.kernel
        self.claims = {}                      # claim id -> (actor id, volumes)
        real = kernel.tick

        def tick():
            self.claims = {cid: (c.owner.id, kernel.space.volumes_of(cid)) for cid, c in kernel.claims.by_id.items()
                           if c.owner.id != INIT}
            return real()

        kernel.tick = tick

    def still_there(self, cid):
        """Not ended in this tick for a reason of its own (expired, arrived ...) before the volumes went in."""
        return not any(e["claim"] == cid and e["detail"]["to"] == "ENDED" and e["detail"]["reason"] != "revoked"
                       for e in self.kernel.events.records[-2000:]
                       if e["kind"] == EV_CLAIM_STATE and e["t"] == self.kernel.now)


def near_columns(grid, x, y, r):
    """(nx, ny) mask of the voxel columns whose footprint is within r of (x, y)."""
    ex, ey = np.arange(grid.nx) * grid.sx, np.arange(grid.ny) * grid.sy
    gx = np.maximum(np.maximum(ex - x, x - ex - grid.sx), 0.0)
    gy = np.maximum(np.maximum(ey - y, y - ey - grid.sy), 0.0)
    return np.hypot(gx[:, None], gy[None, :]) <= r


# ---- lost link --------------------------------------------------------------------------------------------
def test_lost_link_keeps_its_space_and_everyone_near_is_told_in_the_same_tick():
    sim = traffic(150)
    kernel, grid = sim.kernel, sim.grid
    before = Before(sim)
    fid = next(f for f in sim.actors if in_cruise(sim, f))
    actor = kernel.actors.get(sim.actors[fid].lib.id)
    cid = kernel.claim_id_of(actor.id, sim.actors[fid].cd)
    lost_at = kernel.now
    sim.faults.force_lost_link(fid)
    step_until(sim, lambda: kernel.claim_state(cid) is ClaimState.CONTINGENT,
               KERNEL.link_timeout + KERNEL.conform_grace + 1)
    assert kernel.actor_state(actor.id) is ActorState.LOST
    assert kernel.now - lost_at <= KERNEL.link_timeout + KERNEL.conform_grace + 1

    frozen = {c: kernel.space.volumes_of(c) for c in kernel.claims_of(actor.id)}
    assert len(frozen[cid]) > 0
    v_max, r0, r_max = sim.cfg.vehicle.v_max, KERNEL.contingency_r0_m, KERNEL.contingency_r_max_m
    inside, told, radii = set(), 0, set()
    for _ in range(round(sim.cfg.faults.lost_link.coast_s) + 60):
        now = kernel.now
        r = min(r0 + v_max * (now - actor.last_seen), r_max)
        radii.add(r)
        near = near_columns(grid, *actor.pos[:2], r)
        end = now + KERNEL.contingency_horizon
        overlapping = {c for c, (owner, v) in before.claims.items() if owner != actor.id
                       and (near[v[:, 0], v[:, 1]] & (v[:, 3] < end) & (v[:, 4] > now)).any()}
        new = {before.claims[c][0] for c in overlapping - inside if before.still_there(c)}
        assert new <= signalled(sim, SIG_HOLD, "contingency", now), now
        inside |= overlapping
        told += len(new)

        # the drone is still there: nothing of its claims is freed, and the volume around it stands
        assert sim.world.has(fid)
        assert kernel.claims_of(actor.id) == list(frozen)
        for c, volumes in frozen.items():
            assert kernel.claim_state(c) is ClaimState.CONTINGENT
            # no voxel of it is given up ...
            held = set(map(tuple, kernel.space.volumes_of(c)[:, :3].tolist()))
            assert set(map(tuple, volumes[:, :3].tolist())) <= held
            # ... and every voxel whose interval has started is still taken now, also past its planned end:
            # nobody else can be granted it (spec 4.4, "keep every volume")
            for ix, iy, iz in volumes[volumes[:, 3] <= now][:, :3].tolist():
                assert kernel.space.occupied_at(sim.grid.vid(ix, iy, iz), now) != 0, (now, ix, iy, iz)
        volume = kernel.contingencies[actor.uid].volume
        assert kernel.claims.by_id[volume.id] is volume and kernel.space.count_of(volume.id) > 0
        sim.step_tick()
    assert told >= 5
    assert radii >= {r0, r_max}                # both seen by radar and out of reach of the association


def test_lost_link_with_autoland_is_cleared_once_the_drone_is_gone():
    sim = staged((3, WEST, EAST), world={"radar": {"p_detect": 1.0}}, faults={"lost_link": {"autoland_after_s": 10}})
    kernel = sim.kernel
    step_until(sim, lambda: in_cruise(sim, 1, 300.0), 200)
    actor_id = sim.actors[1].lib.id
    cid = kernel.claim_id_of(actor_id, sim.actors[1].cd)
    sim.faults.force_lost_link(1)
    step_until(sim, lambda: not sim.world.has(1), 200)
    gone = kernel.now                          # the scan of this tick is the last one that saw it
    assert kernel.claim_state(cid) is ClaimState.CONTINGENT and kernel.space.count_of(cid) > 0
    for _ in range(KERNEL.clear_ticks):
        assert kernel.claim_state(cid) is ClaimState.CONTINGENT
        sim.step_tick()
    assert kernel.now == gone + KERNEL.clear_ticks
    assert kernel.claim_state(cid) is ClaimState.CLEARED
    assert not kernel.contingencies and kernel.actor_state(actor_id) in (ActorState.DOWN, ActorState.FREE)
    contingent = events(sim, EV_CLAIM_STATE, claim=cid, to="CONTINGENT")[0]["t"]
    metrics = sim.finish()["metrics"]
    assert metrics["time_to_clear_mean_ticks"] == metrics["time_to_clear_max_ticks"] == kernel.now - contingent
    assert (metrics["contingent_count"], metrics["not_cleared"]) == (1, 0)
    assert metrics["end_reasons"] == {"lost_link": 1}


# ---- drift ------------------------------------------------------------------------------------------------
def in_own_claim(sim, fid, actor_id):
    """Ground truth: is the drone in a voxel its actor holds now?"""
    kernel, grid = sim.kernel, sim.grid
    held = kernel.claims.by_id.get(kernel.space.occupied_at(
        grid.vid(*grid.voxel_of(*sim.world.own_state(fid)[:3])), kernel.now))
    return held is not None and held.owner.id == actor_id


def drift(**fault):
    sim = staged((3, WEST, EAST), faults={"drift": fault})
    step_until(sim, lambda: in_cruise(sim, 1, 300.0), 200)
    actor = sim.actors[1]
    sim.faults.force_drift(1)
    return sim, actor.lib.id, sim.kernel.claim_id_of(actor.lib.id, actor.cd)


def test_the_default_drift_is_absorbed_by_the_controller():
    sim, actor_id, _ = drift()
    while sim.world.has(1):
        assert in_own_claim(sim, 1, actor_id)
        sim.step_tick()
    sim.step_tick()
    metrics = sim.finish()["metrics"]
    assert sim.faults.events and metrics["nonconformance_count"] == 0
    assert (metrics["flights_completed"], metrics["holds"]) == (1, 0)


def leaves_its_claim(sim, actor_id):
    """Steps until ground truth has the drone outside its claim; checks that SIG_CONFORM follows in 2 ticks."""
    step_until(sim, lambda: not in_own_claim(sim, 1, actor_id), 20)
    left = sim.kernel.now
    step_until(sim, lambda: events(sim, EV_SIGNAL, actor=actor_id, sig=SIG_CONFORM), 2)
    assert events(sim, EV_SIGNAL, actor=actor_id, sig=SIG_CONFORM)[0]["t"] - left <= 2
    return left


def test_a_gust_out_of_the_claim_raises_conform_and_recovery_within_grace_reactivates_it():
    sim, actor_id, cid = drift(bias_mps=12.0, duration_s=4.0)
    left = leaves_its_claim(sim, actor_id)
    assert sim.kernel.claim_state(cid) is ClaimState.NONCONFORMING
    step_until(sim, lambda: in_own_claim(sim, 1, actor_id), KERNEL.conform_grace)
    assert sim.kernel.claim_state(cid) is ClaimState.ACTIVATED
    assert sim.kernel.now - left <= KERNEL.conform_grace
    step_until(sim, lambda: 1 not in sim.actors, 200)
    metrics = sim.finish()["metrics"]
    assert (metrics["flights_completed"], metrics["contingent_count"]) == (1, 0)
    assert metrics["nonconformance_count"] == 1


def test_a_drift_it_cannot_recover_from_ends_contingent():
    sim, actor_id, cid = drift(bias_mps=12.0)
    left = leaves_its_claim(sim, actor_id)
    step_until(sim, lambda: sim.kernel.claim_state(cid) is not ClaimState.NONCONFORMING, KERNEL.conform_grace + 1)
    changes = [(e["t"] - left, e["detail"]["to"]) for e in events(sim, EV_CLAIM_STATE, claim=cid) if e["t"] >= left]
    assert changes[0] == (0, "NONCONFORMING") and changes[1] == (KERNEL.conform_grace, "CONTINGENT")


# ---- rogue ------------------------------------------------------------------------------------------------
def test_a_rogue_gets_a_keepout_and_the_owners_of_overlapping_claims_are_told():
    sim = staged((3, WEST, EAST), world={"radar": {"p_detect": 1.0}})
    kernel = sim.kernel
    before = Before(sim)
    step_until(sim, lambda: in_cruise(sim, 1, 200.0), 200)
    actor_id = sim.actors[1].lib.id
    z = sim.grid.layer_center_z(sim.actors[1].route.cruise_iz)
    x0, y0, x1, y1 = *EAST[:2], *WEST[:2]
    d = math.hypot(x1 - x0, y1 - y0)
    rogue = sim.rogue.spawn_now((x0, y0, z), (15.0 * (x1 - x0) / d, 15.0 * (y1 - y0) / d, 0.0))    # head-on
    first_scan = kernel.now + 1
    told = []
    while sim.world.has(rogue):
        sim.step_tick()
        now = kernel.now
        if now >= first_scan + 2:
            assert kernel.keepouts or sim.world.own_state(rogue)[0] < 0.0
        for keepout in kernel.keepouts.values():
            assert kernel.space.count_of(keepout.id) > 0
            end = np.zeros(sim.grid.shape, dtype=int)          # tick up to which the keep-out has each voxel
            v = kernel.space.volumes_of(keepout.id)
            end[v[:, 0], v[:, 1], v[:, 2]] = v[:, 4]
            for cid, (owner, v) in before.claims.items():
                overlaps = ((v[:, 3] < end[v[:, 0], v[:, 1], v[:, 2]]) & (v[:, 4] > now)).any()
                if overlaps and before.still_there(cid) and cid not in told:
                    told.append(cid)
                    assert owner in signalled(sim, SIG_HOLD, "keepout", now)
                    assert owner in signalled(sim, SIG_REVOKE, "keepout", now)
    assert told
    step_until(sim, lambda: not kernel.keepouts, KERNEL.track_ttl + 2)
    assert events(sim, EV_SIGNAL, actor=actor_id, sig=SIG_RESUME)
    step_until(sim, lambda: 1 not in sim.actors, 300)
    metrics = sim.finish()["metrics"]
    assert metrics["flights_completed"] == 1 and metrics["holds"] >= 1
    assert (metrics["intrusions_rogue"], metrics["collisions_rogue"]) == (0, 0)


# ---- hold -------------------------------------------------------------------------------------------------
def test_a_holding_drone_causes_no_intrusion_with_the_traffic_behind_it_in_the_lane():
    sim = staged((3, WEST, EAST), (3, WEST, EAST))
    kernel = sim.kernel
    step_until(sim, lambda: in_cruise(sim, 1) and 2 in sim.actors and sim.actors[2].airborne, 300)
    leader, follower = sim.actors[1], sim.actors[2]
    lane_z = sim.world.own_state(1)[2]
    assert leader.route.cruise_iz == follower.route.cruise_iz
    init = LibSpace(InProc(kernel), INIT)
    ordered = kernel.now
    assert init.signal(leader.lib.id, SIG_HOLD) == 0
    step_until(sim, lambda: kernel.actor_state(leader.lib.id) is ActorState.HOLDING, 2)
    step_until(sim, lambda: sim.world.own_state(1)[2] > lane_z + 0.9 * sim.grid.sz, 15)     # in the free layer
    step_until(sim, lambda: 2 not in sim.actors or kernel.actor_state(follower.lib.id) is ActorState.HOLDING, 100)
    revoked = events(sim, EV_SIGNAL, actor=follower.lib.id, sig=SIG_REVOKE, cause="hold")
    assert revoked and revoked[0]["detail"]["by"] == leader.lib.id and revoked[0]["t"] >= ordered
    step_until(sim, lambda: not sim.actors, 600)
    metrics = sim.finish()["metrics"]
    assert metrics["end_reasons"] == {"arrived": 2}
    assert metrics["hold_cascades"] >= 1
    assert (metrics["intrusions"], metrics["collisions"]) == (0, 0)


def test_a_climbing_drone_does_not_fly_into_one_that_holds_in_its_column():
    """The climber is COMMITTED, so the kernel holds back the SIG_REVOKE it gets for the voxel above. Condition D:
    no reactive layer to stop it either."""
    pad = (490.0, 510.0, 0.0)                  # under the lane of the first flight, both in the top cruise layer
    sim = staged((3, (890.0, 510.0, 0.0), (110.0, 510.0, 0.0)), (38, pad, (110.0, 630.0, 0.0)), condition="D")
    kernel = sim.kernel
    step_until(sim, lambda: in_cruise(sim, 1) and sim.world.own_state(1)[0] < pad[0] + 20.0, 200)
    holder, climber = sim.actors[1], sim.actors[2]
    assert LibSpace(InProc(kernel), INIT).signal(holder.lib.id, SIG_HOLD) == 0
    assert kernel.actor_state(climber.lib.id) is ActorState.COMMITTED
    step_until(sim, lambda: kernel.actor_state(climber.lib.id) is ActorState.HOLDING, 60)
    assert sim.grid.voxel_of(*sim.world.own_state(1)[:3])[:2] == sim.grid.voxel_of(*pad)[:2]
    assert events(sim, EV_SIGNAL, actor=climber.lib.id, sig=SIG_REVOKE, cause="hold")
    step_until(sim, lambda: not sim.actors, 600)
    metrics = sim.finish()["metrics"]
    assert (metrics["intrusions"], metrics["collisions"]) == (0, 0)
    assert metrics["end_reasons"] == {"arrived": 2}
