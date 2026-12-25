"""Route planner (DESIGN.md §5, spec 8.1)."""
import numpy as np
import pytest

from spatialos.config import load_config
from spatialos.grid import Grid
from spatialos.lib.route import RoutePlanner

CFG = load_config()
LIB = CFG.lib
R, T_BUF, ACCEL = LIB.r_buf_m, LIB.t_buf, LIB.plan_accel
GRID = Grid.from_cfg(CFG.grid)          # 1 x 1 km, 50 x 50 x 12
W, D = GRID.size_m[0], GRID.size_m[1]


def planner(static=None):
    return RoutePlanner(GRID, np.zeros(GRID.shape, bool) if static is None else static, LIB)


def by_voxel(route):
    v = route.volumes
    return {(a, b, c): (t0, t1) for a, b, c, t0, t1 in v.tolist()}


def random_routes():
    """Pad-to-pad, airborne starts, descents, short hops and axis-parallel legs; some against the world edge."""
    rng = np.random.default_rng(5)
    p = planner()
    out = []
    for i in range(24):
        a = (rng.uniform(0, W), rng.uniform(0, D), 0.0)
        b = (rng.uniform(0, W), rng.uniform(0, D), 0.0)
        t = int(rng.integers(0, 100))
        if i % 6 == 1:
            b = (a[0] + rng.uniform(-15, 15), a[1] + rng.uniform(-15, 15), 0.0)   # triangular legs
        if i % 6 == 2:
            b = (a[0], b[1], 0.0)          # due north / south
        if i % 6 == 3:
            a, b = (12.0, 30.0, 0.0), (b[0], 30.0, 0.0)     # due east, ball touching a voxel face
        if i % 6 == 4:
            out.append(p.plan_from((a[0], a[1], rng.uniform(5, 110)), b, t))
        elif i % 6 == 5:
            out.append(p.plan_descent((a[0], a[1], rng.uniform(5, 110)), t))
        else:
            out.append(p.plan(a, b, t))
    return out


def sample_path(route, spacing=0.25):
    v_max = max(LIB.cruise_speed, LIB.column_speed)
    ts = np.linspace(route.t_depart, route.t_arrive, int((route.t_arrive - route.t_depart) * v_max / spacing) + 2)
    pts = np.array([route.state_at(t)[:3] for t in ts.tolist()])
    return ts, pts


def brute_force(route):
    """{voxel: (first, last sample time)} of every voxel within R of a densely sampled path."""
    ts, pts = sample_path(route)
    size = np.array(GRID.voxel_size)
    off = np.stack(np.meshgrid([-1, 0, 1], [-1, 0, 1], [-1, 0, 1], indexing="ij"), axis=-1).reshape(-1, 3)
    idx = np.floor(pts / size).astype(int)[:, None, :] + off          # R is below every voxel side
    lo = idx * size
    gap = np.maximum(np.maximum(lo - pts[:, None, :], pts[:, None, :] - lo - size), 0.0)
    hit = ((gap ** 2).sum(axis=2) <= R * R) & (idx >= 0).all(axis=2) & (idx < np.array(GRID.shape)).all(axis=2)
    times = np.broadcast_to(ts[:, None], hit.shape)[hit]
    vids = GRID.vids(idx[hit])
    uniq, inv = np.unique(vids, return_inverse=True)
    first = np.full(len(uniq), np.inf)
    last = np.full(len(uniq), -np.inf)
    np.minimum.at(first, inv, times)
    np.maximum.at(last, inv, times)
    return {tuple(v): (f, l) for v, f, l in zip(GRID.unvids(uniq).tolist(), first.tolist(), last.tolist())}


def test_volumes_cover_the_brute_force_tube_and_little_more():
    for route in random_routes():
        got = by_voxel(route)
        ref = brute_force(route)
        missing = ref.keys() - got.keys()
        assert not missing
        assert len(got.keys() - ref.keys()) <= 0.02 * len(ref) + 1
        for vox, (first, last) in ref.items():
            t0, t1 = got[vox]
            need0 = int(np.floor(first)) - T_BUF
            need1 = int(np.floor(last)) + 1 + T_BUF
            assert t0 <= need0 and t1 >= need1, vox
            assert t0 >= need0 - 1 and t1 <= need1 + 1, vox


def test_rows_are_unique_sorted_inside_the_world_and_non_empty():
    for route in random_routes():
        v = route.volumes
        assert v.dtype == np.int32 and v.shape[1] == 5 and len(v)
        assert GRID.in_bounds_mask(v).all()
        assert len(np.unique(GRID.vids(v))) == len(v)
        assert (v[:, 3] < v[:, 4]).all()
        assert (np.diff(v[:, 3]) >= 0).all()


def test_a_drone_on_plan_or_t_buf_off_is_inside_its_claim_at_every_tick():
    for route in random_routes():
        claim = by_voxel(route)
        for tick in range(route.t_depart - T_BUF, int(route.t_arrive) + T_BUF + 1):
            for lag in (-T_BUF, 0, T_BUF):
                if not route.t_depart <= tick - lag <= route.t_arrive:
                    continue
                t0, t1 = claim[GRID.voxel_of(*route.state_at(tick - lag)[:3])]
                assert t0 <= tick < t1, (tick, lag)


@pytest.mark.parametrize("dest", [(910.0, 790.0, 0.0), (130.0, 110.0, 0.0)])   # long, and too short for full speed
def test_state_at_flies_column_cruise_column_within_speed_and_acceleration(dest):
    route = planner().plan((110.0, 90.0, 0.0), dest, 7)
    h = GRID.layer_center_z(route.cruise_iz)
    assert route.state_at(0.0) == route.state_at(7.0) == (110.0, 90.0, 0.0, 0.0, 0.0, 0.0)
    assert route.state_at(route.t_arrive) == route.state_at(route.t_arrive + 50) == (*dest, 0.0, 0.0, 0.0)
    dt = 0.02
    ts = np.arange(route.t_depart - 1.0, route.t_arrive + 1.0, dt)
    s = np.array([route.state_at(t) for t in ts.tolist()])
    pos, vel = s[:, :3], s[:, 3:]
    speed = np.linalg.norm(vel, axis=1)
    # continuous position and velocity, bounded speed and acceleration
    assert np.linalg.norm(np.diff(pos, axis=0), axis=1).max() <= LIB.cruise_speed * dt + 1e-9
    assert np.linalg.norm(np.diff(vel, axis=0), axis=1).max() <= ACCEL * dt + 1e-9
    assert np.allclose((pos[2:] - pos[:-2]) / (2 * dt), vel[1:-1], atol=ACCEL * dt)
    phases = [route.phase_at(t) for t in ts.tolist()]
    seen = [p for i, p in enumerate(phases) if i == 0 or p != phases[i - 1]]
    assert seen == ["ground", "climb", "cruise", "descend", "done"]
    for p, state, v in zip(phases, s, speed):
        if p in ("climb", "descend"):
            assert state[3] == state[4] == 0.0 and v <= LIB.column_speed + 1e-9
            expected = (110.0, 90.0) if p == "climb" else dest[:2]
            assert tuple(state[:2]) == pytest.approx(expected)
        elif p == "cruise":
            assert state[2] == h and state[5] == 0.0 and v <= LIB.cruise_speed + 1e-9
    assert pos[:, 2].max() == pytest.approx(h)


@pytest.mark.parametrize("dest,iz", [((800, 800), 4), ((800, 200), 6), ((200, 200), 8), ((200, 800), 10)])
def test_cruise_layer_follows_heading(dest, iz):
    route = planner().plan((500.0, 500.0, 0.0), (*dest, 0.0), 0)
    assert route.cruise_iz == iz
    assert route.state_at(route.t_arrive / 2)[2] == GRID.layer_center_z(iz)


def test_static_voxels_push_the_route_to_the_next_cruise_layer_with_wrap():
    origin, dest = (110.0, 810.0, 0.0), (890.0, 810.0 - 1e-3, 0.0)     # heading just past 90: layer 6
    static = np.zeros(GRID.shape, bool)
    static[25, 40, 6] = True
    assert planner(static).plan(origin, dest, 0).cruise_iz == 8
    static[25, 40, 8] = static[25, 40, 10] = True
    assert planner(static).plan(origin, dest, 0).cruise_iz == 4         # wraps
    static[25, 40, 4] = True
    p = planner(static)
    assert p.plan(origin, dest, 0) is None
    assert p.plan_from((110.0, 810.0, 75.0), dest, 0) is None
    forced = p.plan(origin, dest, 0, layer=6)                           # no static test
    assert forced.cruise_iz == 6 and (25, 40, 6) in by_voxel(forced)


def test_unimpeded_time_is_the_heading_layer_duration_ignoring_buildings():
    origin, dest = (110.0, 90.0, 0.0), (910.0, 790.0, 0.0)
    free = planner().plan(origin, dest, 0)
    static = np.zeros(GRID.shape, bool)
    static[:, :, free.cruise_iz] = True
    assert planner(static).unimpeded_time(origin, dest) == pytest.approx(free.t_arrive)
    assert planner().unimpeded_time(origin, dest, speed=10.0) > free.t_arrive


def test_now_clips_past_intervals():
    p = planner()
    origin, dest = (110.0, 90.0, 0.0), (910.0, 790.0, 0.0)
    full = p.plan(origin, dest, 0)
    now = 40
    clipped = p.plan(origin, dest, 0, now=now)
    expected = {k: (max(t0, now), t1) for k, (t0, t1) in by_voxel(full).items() if t1 > now}
    assert by_voxel(clipped) == expected
    assert 0 < len(clipped.volumes) < len(full.volumes)


def test_shifted_equals_planning_later():
    p = planner()
    origin, dest = (110.0, 90.0, 0.0), (910.0, 790.0, 0.0)
    base = p.plan(origin, dest, 3, now=0)         # its own clipping must not leak into the shifted route
    for dt, now in ((0, None), (40, None), (5, 9)):
        a, b = base.shifted(dt, now=now), p.plan(origin, dest, 3 + dt, now=now)
        assert np.array_equal(a.volumes, b.volumes)
        assert a.t_depart == b.t_depart and a.t_arrive == b.t_arrive and a.cruise_iz == b.cruise_iz
        for t in (0.0, 3.0 + dt, 20.5 + dt, a.t_arrive - 0.5, a.t_arrive + 1):
            assert a.state_at(t) == b.state_at(t)
    assert base.volumes[:, 3].min() == 0 and base.t_depart == 3   # original untouched


def test_plan_from_moves_vertically_to_the_cruise_layer_first():
    start = (333.0, 241.0, 55.0)                 # in the free layer above layer 4
    route = planner().plan_from(start, (800.0, 700.0, 0.0), 12)
    assert route.cruise_iz == 4 and route.start == start
    assert route.state_at(12.0) == (*start, 0.0, 0.0, 0.0)
    x, y, z, vx, vy, vz = route.state_at(13.0)
    assert (x, y, vx, vy) == (333.0, 241.0, 0.0, 0.0) and vz < 0 and 45.0 < z < 55.0
    assert route.state_at(route.t_arrive)[:3] == (800.0, 700.0, 0.0)
    assert by_voxel(route)[GRID.voxel_of(*start)][0] == 12 - T_BUF


def test_plan_descent_goes_straight_down():
    route = planner().plan_descent((330.0, 250.0, 85.0), 20, now=20)
    assert route.cruise_iz == -1 and route.end == (330.0, 250.0, 0.0)
    for t in np.linspace(20, route.t_arrive, 50):
        x, y, z, vx, vy, vz = route.state_at(float(t))
        assert (x, y, vx, vy) == (330.0, 250.0, 0.0, 0.0) and -LIB.column_speed - 1e-9 <= vz <= 0
    assert route.state_at(route.t_arrive)[2] == 0.0
    assert set(by_voxel(route)) == {(16, 12, iz) for iz in range(0, 10)}
    landed = planner().plan_descent((330.0, 250.0, 0.0), 20)
    assert set(by_voxel(landed)) == {(16, 12, 0)} and landed.t_arrive == 20


def shared_voxel_ticks(a, b):
    other = by_voxel(b)
    return [(k, max(t0, other[k][0]), min(t1, other[k][1]))
            for k, (t0, t1) in by_voxel(a).items() if k in other and max(t0, other[k][0]) < min(t1, other[k][1])]


def test_routes_meeting_in_space_and_time_share_a_voxel_tick():
    p = planner()
    # same heading sector, same layer, both pass (500, 500) half way through flights of equal length
    a = p.plan((200.0, 300.0, 0.0), (800.0, 700.0, 0.0), 0)
    b = p.plan((300.0, 200.0, 0.0), (700.0, 800.0, 0.0), 0)
    mid = a.t_arrive / 2
    assert a.state_at(mid)[:3] == pytest.approx(b.state_at(mid)[:3])
    assert any(t0 <= mid < t1 for _, t0, t1 in shared_voxel_ticks(a, b))


def test_routes_that_stay_apart_never_share_a_voxel_tick():
    p = planner()
    limit = 2 * R + float(np.linalg.norm(GRID.voxel_size))
    rng = np.random.default_rng(11)
    routes = []
    for _ in range(30):
        a = (rng.uniform(0, W), rng.uniform(0, D), 0.0)
        b = (rng.uniform(0, W), rng.uniform(0, D), 0.0)
        routes.append(p.plan(a, b, int(rng.integers(0, 200))))
    paths = [sample_path(r, spacing=2.0)[1] for r in routes]
    apart = 0
    for i in range(len(routes)):
        for j in range(i + 1, len(routes)):
            gap = np.sqrt(((paths[i][::2, None, :] - paths[j][None, ::2, :]) ** 2).sum(axis=2)).min()
            if gap > limit + 4.0:            # 4 m: what the sampling of the two paths can hide
                apart += 1
                assert not shared_voxel_ticks(routes[i], routes[j])
    assert apart > 20
