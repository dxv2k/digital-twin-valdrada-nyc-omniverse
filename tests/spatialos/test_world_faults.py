"""Lost link and drift faults (spec 9.3, DESIGN.md W7)."""
import numpy as np
import pytest

from spatialos.config import grid_of, load_config, rng_stream
from spatialos.world.faults import FaultInjector
from spatialos.world.stub import StubWorld


def make(n=1, **faults):
    cfg = load_config("s_small", {"world": {"wind_sigma": 0.0}, "faults": faults})
    world = StubWorld(cfg, grid_of(cfg))
    for fid in range(1, n + 1):
        world.spawn(fid, (100.0, 100.0, 45.0))
        world.set_velocity_setpoint(fid, (10.0, 0.0, 0.0))
    return cfg, world, FaultInjector(cfg, world, rng_stream(1, "faults"))


def tick(world, faults, now, fids):
    for _ in range(10):
        world.step(0.1)
    faults.step(now, fids)


def test_lost_link_coasts_on_the_last_setpoint_then_hovers():
    cfg, world, faults = make()
    for now in range(1, 6):
        tick(world, faults, now, [1])
    assert not faults.link_lost(1)
    faults.force_lost_link(1)
    assert faults.link_lost(1) and faults.events == [(5, "lost_link", 1)]
    coast = round(cfg.faults.lost_link.coast_s)
    for now in range(6, 6 + coast):
        tick(world, faults, now, [1])
        assert world.own_state(1)[3] == pytest.approx(10.0, rel=1e-3)  # still closing the last of the lag
    for now in range(6 + coast, 66):
        tick(world, faults, now, [1])
    x, _, z, vx, _, _ = world.own_state(1)
    assert vx == pytest.approx(0.0, abs=1e-6) and z == 45.0
    tick(world, faults, 66, [1])
    assert world.own_state(1)[0] == pytest.approx(x, abs=1e-6)
    assert faults.link_lost(1)


def test_a_lost_drone_keeps_its_hover_point_in_the_wind():
    cfg = load_config("s_small")
    assert cfg.world.wind_sigma > 0
    world = StubWorld(cfg, grid_of(cfg))
    faults = FaultInjector(cfg, world, rng_stream(1, "faults"))
    world.spawn(1, (300.0, 300.0, 45.0))
    world.set_velocity_setpoint(1, (15.0, 0.0, 0.0))
    faults.force_lost_link(1)
    settled = round(cfg.faults.lost_link.coast_s) + 10
    path = []
    for now in range(1, 1800):
        tick(world, faults, now, [1])
        path.append(world.own_state(1)[:3])
    path = np.array(path[settled:])
    assert np.ptp(path, axis=0).max() < cfg.separation.d_h_m


def test_lost_link_with_autoland_descends_at_column_speed_and_leaves_the_world():
    cfg, world, faults = make(lost_link={"coast_s": 3.0, "autoland_after_s": 4.0})
    faults.force_lost_link(1)
    speeds, removed_at = [], None
    for now in range(1, 60):
        tick(world, faults, now, [1])
        if not world.has(1):
            removed_at = now
            break
        speeds.append(world.own_state(1)[5])
    assert min(speeds) == pytest.approx(-cfg.lib.column_speed)
    assert speeds[:7] == [0.0] * 7  # coast 3 + hover 4 ticks before the descent starts
    # 45 m at 3 m/s is 15 s after 7 s of coast and hover
    assert 21 <= removed_at <= 26
    assert faults.link_lost(1)
    tick(world, faults, removed_at + 1, [])


def test_drift_biases_sideways_for_its_duration_only():
    cfg, world, faults = make()
    world.set_velocity_setpoint(1, (0.0, 0.0, 0.0))
    faults.force_drift(1)
    duration = round(cfg.faults.drift.duration_s)
    path = []
    for now in range(1, duration + 11):
        tick(world, faults, now, [1])
        path.append(world.own_state(1))
    for x, y, z, vx, vy, vz in path[:duration]:
        assert np.hypot(vx, vy) == pytest.approx(cfg.faults.drift.bias_mps)
        assert vz == 0.0
    moved = np.hypot(path[-1][0] - 100.0, path[-1][1] - 100.0)
    assert moved == pytest.approx(cfg.faults.drift.bias_mps * duration)
    assert path[-1][3:] == (0.0, 0.0, 0.0)
    assert not faults.link_lost(1)


def _run_random(n=2000, ticks=100, rate=36.0):
    _, world, faults = make(n, lost_link={"rate_per_flight_hour": rate}, drift={"rate_per_flight_hour": rate / 2})
    fids = list(range(1, n + 1))
    for now in range(1, ticks + 1):
        faults.step(now, fids)
    return faults


def test_rates_are_per_flight_hour_with_one_fault_of_each_kind_per_drone():
    n, ticks = 2000, 100
    faults = _run_random(n, ticks)
    for kind, rate in (("lost_link", 36.0), ("drift", 18.0)):
        fids = [fid for _, k, fid in faults.events if k == kind]
        assert len(fids) == len(set(fids))
        p = 1.0 - (1.0 - rate / 3600.0) ** ticks
        assert len(fids) == pytest.approx(n * p, abs=4 * np.sqrt(n * p * (1 - p)))


def test_faults_are_deterministic_and_silent_at_rate_zero():
    assert _run_random().events == _run_random().events
    _, world, faults = make(50)
    for now in range(1, 50):
        tick(world, faults, now, list(range(1, 51)))
    assert faults.events == []


@pytest.mark.parametrize("velocity", [(10.0, 0.0, 0.0), (0.0, -12.0, 0.0), (6.0, 8.0, 0.0)])
def test_drift_of_a_moving_drone_is_lateral_to_its_track(velocity):
    """Spec 9.3: a constant lateral bias. Across the horizontal track, never along it."""
    cfg, world, faults = make(n=6)
    for fid in range(1, 7):
        world.set_velocity_setpoint(fid, velocity)
    for now in range(1, 6):
        tick(world, faults, now, list(range(1, 7)))
    before = {fid: world.own_state(fid)[3:] for fid in range(1, 7)}
    sides = set()
    for fid in range(1, 7):
        faults.force_drift(fid)
    tick(world, faults, 6, list(range(1, 7)))
    for fid in range(1, 7):
        vx0, vy0, _ = before[fid]
        vx, vy, vz = world.own_state(fid)[3:]
        bx, by = vx - vx0, vy - vy0                       # the bias the fault added
        assert np.hypot(bx, by) == pytest.approx(cfg.faults.drift.bias_mps, rel=0.01)
        speed = np.hypot(vx0, vy0)                        # still settling on its setpoint: a small tolerance
        assert abs(bx * vx0 + by * vy0) / speed < 0.01 * cfg.faults.drift.bias_mps      # perpendicular to the track
        assert vz == 0.0
        sides.add(np.sign(bx * vy0 - by * vx0))
    assert sides == {1.0, -1.0}                           # either side, at random
