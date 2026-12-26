"""StubWorld: dynamics, wind, pool bookkeeping and radar (spec 9.2, DESIGN.md W1-W5)."""
import numpy as np
import pytest

from spatialos.config import grid_of, load_config
from spatialos.world.stub import StubWorld


def make_world(wind=0.0, seed=1, **overrides):
    cfg = load_config("s_small", [f"world.wind_sigma={wind}", f"seed={seed}"]
                      + [f"{k.replace('__', '.')}={v}" for k, v in overrides.items()])
    return cfg, StubWorld(cfg, grid_of(cfg))


def run(world, ids, dt, steps):
    """Velocities (steps + 1, len(ids), 3) and positions, starting with the current state."""
    states = [[world.own_state(i) for i in ids]]
    for _ in range(steps):
        world.step(dt)
        states.append([world.own_state(i) for i in ids])
    a = np.array(states)
    return a[..., 3:], a[..., :3]


def test_small_step_follows_first_order_lag():
    cfg, w = make_world()
    w.spawn(1, (100.0, 100.0, 50.0))
    w.set_velocity_setpoint(1, (2.0, 0.0, 0.0))  # 2 / tau = 4 m/s^2: below the acceleration limit
    dt = 0.01
    steps = round(cfg.vehicle.lag_tau_s / dt)
    v, _ = run(w, [1], dt, steps)
    assert v[-1, 0, 0] == pytest.approx(2.0 * (1 - np.exp(-1)), rel=0.02)
    v, _ = run(w, [1], dt, 10 * steps)
    assert v[-1, 0] == pytest.approx([2.0, 0.0, 0.0], abs=1e-3)


def test_acceleration_and_speed_limits():
    cfg, w = make_world()
    w.spawn(1, (100.0, 100.0, 50.0))
    dt = 0.1
    history = []
    for target in [(100.0, 100.0, 0.0), (-100.0, 0.0, 50.0), (0.0, 0.0, 0.0)]:
        w.set_velocity_setpoint(1, target)
        v, _ = run(w, [1], dt, 120)
        history.append(v[:, 0])
    v = np.concatenate(history)
    accel = np.linalg.norm(np.diff(v, axis=0), axis=1) / dt
    speed = np.linalg.norm(v, axis=1)
    assert accel.max() <= cfg.vehicle.accel_max + 1e-9
    assert accel.max() == pytest.approx(cfg.vehicle.accel_max)
    assert speed.max() <= cfg.vehicle.v_max + 1e-9
    assert np.linalg.norm(history[0][-1]) == pytest.approx(cfg.vehicle.v_max, rel=1e-3)


def test_ground_is_a_floor_and_a_drone_can_take_off_again():
    _, w = make_world(wind=0.5)
    w.spawn(1, (100.0, 100.0, 5.0))
    w.set_velocity_setpoint(1, (0.0, 0.0, -10.0))
    v, p = run(w, [1], 0.1, 50)
    assert p[:, 0, 2].min() == 0.0 and p[-1, 0, 2] == 0.0
    assert v[-1, 0, 2] == 0.0
    w.set_velocity_setpoint(1, (0.0, 0.0, 3.0))
    _, p = run(w, [1], 0.1, 10)
    assert p[-1, 0, 2] > 1.0


def test_without_wind_motion_is_exact_and_bias_free():
    _, a = make_world(seed=1)
    _, b = make_world(seed=2)
    for w in (a, b):
        w.spawn(1, (100.0, 100.0, 50.0))
        w.set_velocity_setpoint(1, (3.0, 4.0, 0.0))
        for _ in range(100):
            w.step(0.1)
    assert a.own_state(1) == b.own_state(1)
    x, y, z, vx, vy, vz = a.own_state(1)
    assert (y - 100.0) / (x - 100.0) == pytest.approx(4.0 / 3.0)
    assert (z, vz) == (50.0, 0.0)


def test_wind_has_the_configured_stationary_std_and_correlation_time():
    cfg, w = make_world(wind=0.5)
    n = 4000
    for i in range(n):
        w.spawn(i, (500.0, 500.0, 60.0))
    dt = 1.0
    lag = round(cfg.world.wind_tau_s / dt)
    samples = []
    for _ in range(4 * lag):
        w.step(dt)  # zero setpoint: the ground velocity is the wind alone
        samples.append(w.true_states()[2].copy())
    v = np.array(samples)
    assert np.all(v[..., 2] == 0.0)
    assert v[..., :2].std() == pytest.approx(cfg.world.wind_sigma, rel=0.03)
    assert v[-1, :, :2].std() == pytest.approx(cfg.world.wind_sigma, rel=0.05)
    corr = np.mean(v[-1 - lag, :, :2] * v[-1, :, :2]) / cfg.world.wind_sigma ** 2
    assert corr == pytest.approx(np.exp(-1), abs=0.05)


def test_bias_moves_the_drone_at_the_bias_velocity():
    _, w = make_world()
    w.spawn(1, (100.0, 100.0, 50.0))
    w.set_bias(1, (3.0, -1.0, 0.0))
    for _ in range(100):
        w.step(0.1)
    assert w.own_state(1) == pytest.approx((130.0, 90.0, 50.0, 3.0, -1.0, 0.0))
    w.set_bias(1, (0.0, 0.0, 0.0))
    w.step(0.1)
    assert w.own_state(1) == pytest.approx((130.0, 90.0, 50.0, 0.0, 0.0, 0.0))


def test_pool_stays_consistent_under_random_spawns_and_removes():
    """Every drone must move exactly as it would if it were alone in the world."""
    _, pooled = make_world()
    alone = {}
    rng = np.random.default_rng(7)
    next_id = 0
    for round_ in range(60):
        for _ in range(int(rng.integers(0, 8))):
            next_id += 1
            pos = tuple(rng.uniform(100.0, 900.0, 3))
            pooled.spawn(next_id, pos)
            alone[next_id] = make_world()[1]
            alone[next_id].spawn(next_id, pos)
        for drone_id in list(alone):
            if rng.random() < 0.06:
                pooled.remove(drone_id)
                del alone[drone_id]
                assert not pooled.has(drone_id)
            elif rng.random() < 0.3:
                sp = tuple(rng.uniform(-10.0, 10.0, 3))
                pooled.set_velocity_setpoint(drone_id, sp)
                alone[drone_id].set_velocity_setpoint(drone_id, sp)
        if round_ % 3:  # leave some rounds with spawn/remove against a filled own_state cache
            pooled.step(0.1)
            for w in alone.values():
                w.step(0.1)
        for drone_id, w in alone.items():
            assert pooled.has(drone_id)
            assert pooled.own_state(drone_id) == w.own_state(drone_id)
        ids, pos, vel = pooled.true_states()
        assert sorted(ids.tolist()) == sorted(alone)
        for drone_id, p, v in zip(ids.tolist(), pos.tolist(), vel.tolist()):
            assert tuple(p + v) == pooled.own_state(drone_id)
    assert next_id > 150 and len(alone) > 64  # the pool grew


def test_reset_replays_wind_and_radar_exactly():
    _, w = make_world(wind=0.5)

    def fly():
        for i in range(20):
            w.spawn(i, (50.0 * i, 400.0, 60.0))
            w.set_velocity_setpoint(i, (0.0, 5.0, 0.0))
        scans = []
        for _ in range(5):
            for _ in range(10):
                w.step(0.1)
            scans.append(w.radar_detections())
        return w.true_states()[1].copy(), scans

    w.reset(11)
    p1, s1 = fly()
    w.reset(11)
    p2, s2 = fly()
    assert np.array_equal(p1, p2)
    for a, b in zip(s1, s2):
        for x, y in zip(a, b):
            assert np.array_equal(x, y)
    w.reset(12)
    assert not np.array_equal(p1, fly()[0])


def test_towers_are_on_a_square_grid_half_a_spacing_in():
    cfg = load_config("s10k")
    towers = StubWorld(cfg, grid_of(cfg)).towers()
    assert len(towers) == 17 * 17
    assert len({t[0] for t in towers}) == len(towers)
    xs = sorted({t[1][0] for t in towers})
    assert xs == [300.0 + 600.0 * k for k in range(17)]
    assert sorted({t[1][1] for t in towers}) == xs
    assert all(t[1][2] == 30.0 and t[2] == 500.0 for t in towers)


@pytest.mark.parametrize("where,n_towers", [
    ((300.0, 300.0, 30.0), 1),  # on a tower: the neighbours are 600 m away
    ((600.0, 300.0, 30.0), 2),
    ((600.0, 600.0, 30.0), 4),
])
def test_detection_probability_noise_and_multiple_towers(where, n_towers):
    cfg, w = make_world()
    n = 5000
    for i in range(n):
        w.spawn(i, where)
    pos, radial, tower = w.radar_detections()
    assert len(pos) == len(radial) == len(tower)
    towers = dict((t[0], t[1]) for t in w.towers())
    ids, counts = np.unique(tower, return_counts=True)
    assert len(ids) == n_towers
    for tower_id, count in zip(ids.tolist(), counts.tolist()):
        assert count / n == pytest.approx(cfg.world.radar.p_detect, abs=0.02)
        assert np.linalg.norm(np.subtract(towers[tower_id], where)) <= cfg.world.radar.range_m
    err = pos - np.array(where)
    assert err.std(axis=0) == pytest.approx([cfg.world.radar.pos_sigma_m] * 3, rel=0.05)
    assert np.abs(err.mean(axis=0)).max() < 0.15


def test_nothing_out_of_range_is_detected():
    _, w = make_world(world__radar__range_m=100.0, world__radar__p_detect=1.0, world__radar__pos_sigma_m=0.0)
    assert [len(a) for a in w.radar_detections()] == [0, 0, 0]
    w.spawn(1, (300.0, 399.0, 30.0))
    w.spawn(2, (300.0, 401.0, 30.0))
    w.spawn(3, (300.0, 300.0, 131.0))  # range is 3D
    pos, _, _ = w.radar_detections()
    assert pos.tolist() == [[300.0, 399.0, 30.0]]


def test_radar_matches_brute_force_over_all_towers():
    cfg = load_config("s1k", ["world.radar.p_detect=1.0", "world.radar.pos_sigma_m=0"])
    w = StubWorld(cfg, grid_of(cfg))
    pts = np.random.default_rng(3).uniform([0, 0, 0], [4000, 4000, 120], (2000, 3))
    for i, p in enumerate(pts):
        w.spawn(i, p)
    pos, _, tower = w.radar_detections()
    towers = np.array([t[1] for t in w.towers()])
    hit = np.linalg.norm(pts[:, None] - towers[None], axis=2) <= cfg.world.radar.range_m
    expected = {(tuple(pts[i]), int(j)) for i, j in zip(*np.nonzero(hit))}
    got = {(tuple(p), t) for p, t in zip(pos.tolist(), tower.tolist())}
    assert got == expected and len(pos) == len(expected)


def test_radial_velocity_is_the_projection_on_the_tower_line():
    _, w = make_world(world__radar__p_detect=1.0, world__radar__pos_sigma_m=0.0, world__radar__range_m=200.0)
    w.spawn(1, (400.0, 300.0, 30.0))  # east of the tower at (300, 300, 30)
    w.spawn(2, (300.0, 200.0, 30.0))  # south of it
    w.set_bias(1, (5.0, 2.0, 0.0))
    w.set_bias(2, (0.0, 4.0, 0.0))    # towards the tower
    w.step(1e-6)
    pos, radial, _ = w.radar_detections()
    by_x = dict(zip(np.round(pos[:, 0]).tolist(), radial.tolist()))
    assert by_x[400.0] == pytest.approx(5.0, abs=1e-4)
    assert by_x[300.0] == pytest.approx(-4.0, abs=1e-4)


def test_drone_resting_on_the_ground_does_not_drift_with_wind_or_bias():
    """A drone waiting on its pad (z = 0, no climb commanded) stays exactly on it."""
    from spatialos.config import grid_of, load_config
    from spatialos.world.stub import StubWorld

    cfg = load_config("s_small", {"world": {"wind_sigma": 2.0}})
    w = StubWorld(cfg, grid_of(cfg))
    w.spawn(1, (110.0, 210.0, 0.0))
    w.spawn(2, (310.0, 410.0, 0.0))
    w.set_bias(1, (3.0, 0.0, 0.0))
    w.set_velocity_setpoint(2, (5.0, 0.0, 0.0))          # horizontal command on the ground: no motion
    for _ in range(300):
        w.step(0.1)
    assert w.own_state(1)[:3] == (110.0, 210.0, 0.0)
    assert w.own_state(2)[:3] == (310.0, 410.0, 0.0)
    w.set_velocity_setpoint(1, (0.0, 0.0, 3.0))          # take-off still works, and then wind acts
    for _ in range(100):
        w.step(0.1)
    x, y, z = w.own_state(1)[:3]
    assert z > 20.0 and (x, y) != (110.0, 210.0)
