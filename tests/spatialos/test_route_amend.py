"""Roofs, class layers, amended routes and departure slots (DESIGN.md §10.4, L9-L14)."""
import numpy as np
import pytest

from spatialos.config import load_config
from spatialos.grid import Grid
from spatialos.kernel.errno import EBUSY, EINVAL
from spatialos.lib.route import RoutePlanner, next_slot

CFG = load_config()
LIB = CFG.lib
R, T_BUF = LIB.r_buf_m, LIB.t_buf
GRID = Grid.from_cfg(CFG.grid)          # 1 x 1 km, 50 x 50 x 12
SIZE = np.array(GRID.voxel_size)
DECIDE = 3                              # ticks from asking for a new claim to reading the answer

A, B = (110.0, 510.0, 0.0), (890.0, 510.0, 0.0)        # due east: layer 6
BOX = (20, 18, 0, 30, 34, 8)                           # x 400-600, y 360-680, up to 80 m


def planner(static=None, layers=None):
    return RoutePlanner(GRID, np.zeros(GRID.shape, bool) if static is None else static, LIB, layers)


def by_voxel(route):
    return {(a, b, c): (t0, t1) for a, b, c, t0, t1 in route.volumes.tolist()}


def assert_covered(route, since, static=None):
    """Every voxel the ball of radius R touches is claimed at that time, but for buildings (only ever under a pad)."""
    claim = np.zeros((*GRID.shape, 2), int)
    v = route.volumes
    claim[v[:, 0], v[:, 1], v[:, 2]] = v[:, 3:]
    ts = np.arange(since, route.t_arrive + 0.1, 0.1)
    pts = np.array([route.state_at(t)[:3] for t in ts.tolist()])
    off = np.stack(np.meshgrid([-1, 0, 1], [-1, 0, 1], [-1, 0, 1], indexing="ij"), axis=-1).reshape(-1, 3)
    idx = np.floor(pts / SIZE).astype(int)[:, None, :] + off          # R is below every voxel side
    lo = idx * SIZE
    gap = np.maximum(np.maximum(lo - pts[:, None, :], pts[:, None, :] - lo - SIZE), 0.0)
    hit = ((gap ** 2).sum(axis=2) <= R * R) & (idx >= 0).all(axis=2) & (idx < np.array(GRID.shape)).all(axis=2)
    tick = np.broadcast_to(np.floor(ts).astype(int)[:, None], hit.shape)[hit]
    ix, iy, iz = idx[hit].T
    held = (claim[ix, iy, iz, 0] <= tick) & (tick < claim[ix, iy, iz, 1])
    if static is not None:
        held |= static[ix, iy, iz]
    assert held.all()


def assert_open(route, closed):
    for (x0, y0, z0, x1, y1, z1), c0, c1 in closed:
        v = route.volumes
        inside = ((v[:, :3] >= (x0, y0, z0)) & (v[:, :3] < (x1, y1, z1))).all(axis=1)
        assert not (inside & (v[:, 3] < c1) & (v[:, 4] > c0)).any()


def assert_flyable(route):
    dt = 0.05
    s = np.array([route.state_at(t) for t in np.arange(route.t_depart - 1.0, route.t_arrive + 1.0, dt).tolist()])
    assert np.linalg.norm(np.diff(s[:, :3], axis=0), axis=1).max() <= LIB.cruise_speed * dt + 1e-9
    assert np.linalg.norm(np.diff(s[:, 3:], axis=0), axis=1).max() <= LIB.plan_accel * dt + 1e-9


def roofs():
    static = np.zeros(GRID.shape, bool)
    static[5, 25, :3] = True             # 30 m, and its neighbour in the west as high
    static[4, 25, :3] = True
    static[44, 40, :6] = True            # 60 m
    return static, (110.0, 510.0, 30.0), (890.0, 810.0, 60.0)


# ---- L9, L10, L11, L14 -----------------------------------------------------------------------------

def test_roof_to_roof_ends_on_the_roof_and_claims_no_building():
    static, a, b = roofs()
    out, back = planner(static).plan(a, b, 10), planner(static).plan(b, a, 10)
    for route, start, end in ((out, a, b), (back, b, a)):
        assert route.state_at(0.0)[:3] == start and route.state_at(route.t_arrive)[:3] == end
        v = route.volumes
        assert not static[v[:, 0], v[:, 1], v[:, 2]].any()
        assert_covered(route, route.t_depart, static)
        assert_flyable(route)
    # 45 and 55 m are below the 60 m roof: a column down through the building is no way to a lower layer
    assert planner(static, [4]).plan(b, a, 10) is None


def test_a_building_beside_the_roof_blocks_the_landing():
    static, a, b = roofs()
    static[4, 25, :4] = True
    assert planner(static).plan((105.0, 510.0, 30.0), b, 10) is None       # 5 m from the higher wall
    assert planner(static).plan(a, b, 10) is not None                      # 10 m


def test_class_layers_follow_the_heading_rule_and_the_static_fallback():
    static = np.zeros(GRID.shape, bool)
    p = planner(static, [5, 7, 9])
    c = (500.0, 500.0, 0.0)
    dests = [(800.0, 800.0, 0.0), (800.0, 200.0, 0.0), (200.0, 200.0, 0.0), (200.0, 800.0, 0.0)]
    assert [p.plan(c, d, 0).cruise_iz for d in dests] == [5, 7, 9, 5]
    assert p.unimpeded_time(c, dests[1]) == pytest.approx(p.plan(c, dests[1], 0).t_arrive)
    static[32, 17, 7] = True                                               # half way
    assert p.plan(c, dests[1], 0).cruise_iz == 9
    static[32, 17, 9] = True
    assert p.plan(c, dests[1], 0).cruise_iz == 5
    static[32, 17, 5] = True
    assert p.plan(c, dests[1], 0) is None


def test_plan_path_flies_the_points_and_refuses_buildings():
    points = [A, (110.0, 510.0, 45.0), (490.0, 510.0, 45.0), (490.0, 510.0, 85.0), (490.0, 250.0, 85.0),
              (490.0, 250.0, 0.0)]
    route = planner().plan_path(points, 20)
    assert route.points == points
    assert route.cruise_iz == 8 and route.t_depart == 20
    seen = []
    for t in np.arange(19.5, route.t_arrive + 1.0, 0.25).tolist():
        if not seen or seen[-1] != route.phase_at(t):
            seen.append(route.phase_at(t))
    assert seen == ["ground", "climb", "cruise", "shift", "cruise", "descend", "done"]
    assert_covered(route, 20)
    assert_flyable(route)
    static = np.zeros(GRID.shape, bool)
    static[24, 25, 6] = True                                               # in the shift between the layers
    assert planner(static).plan_path(points, 20) is None
    with pytest.raises(ValueError):
        planner().plan_path([A, (200.0, 510.0, 45.0)], 0)


def test_plan_path_along_a_planned_route_is_that_route():
    route = planner().plan(A, B, 7)
    again = planner().plan_path(route.points, 7)
    assert np.array_equal(again.volumes, route.volumes)
    assert again.t_arrive == route.t_arrive and again.cruise_iz == route.cruise_iz


def test_held_lengthens_the_two_pad_voxels_only():
    route = planner().plan(A, B, 50)
    held = route.held(first=12, last=30)
    before, after = by_voxel(route), by_voxel(held)
    pads = GRID.voxel_of(*A), GRID.voxel_of(*B)
    assert after.pop(pads[0]) == (before[pads[0]][0] - 12, before[pads[0]][1])
    assert after.pop(pads[1]) == (before[pads[1]][0], before[pads[1]][1] + 30)
    assert after == {k: v for k, v in before.items() if k not in pads}
    assert (np.diff(held.volumes[:, 3]) >= 0).all() and len(held.volumes) == len(route.volumes)
    assert by_voxel(held.shifted(5))[pads[1]][1] == before[pads[1]][1] + 35
    assert by_voxel(planner().plan(A, B, 50, now=40).held(first=30))[pads[0]][0] == 40     # never in the past


# ---- L12 -------------------------------------------------------------------------------------------

def assert_shares_profile(route, new, tau):
    for t in np.arange(route.t_depart - 1.0, tau + DECIDE, 0.1).tolist():
        assert new.state_at(t) == pytest.approx(route.state_at(t), abs=1e-7)
        assert new.phase_at(t) == route.phase_at(t)


@pytest.mark.parametrize("tau", [5.0, 12.0, 19.5, 31.0, 36.0, 43.5])      # ground, climb, its braking, cruise
def test_amended_routes_keep_the_profile_and_avoid_the_box(tau):
    p = planner()
    route = p.plan(A, B, 10)
    closed = [(BOX, 45, 400)]
    now = int(np.ceil(tau))
    out = p.amend(route, tau, now, closed)
    assert out
    ys = [[q[1] for q in r.points] for r in out]
    assert any(r.cruise_iz == 10 for r in out)                             # over it
    assert any(max(y) > 680 for y in ys) and any(min(y) < 360 for y in ys)      # on either side
    assert [r.t_arrive for r in out] == sorted(r.t_arrive for r in out)
    for r in out:
        assert r.t_depart == route.t_depart and r.points[0] == A and r.points[-1] == B
        assert r.volumes[:, 3].min() >= now and (r.volumes[:, 3] < r.volumes[:, 4]).all()
        assert len(np.unique(GRID.vids(r.volumes))) == len(r.volumes)
        assert_shares_profile(route, r, tau)
        assert_open(r, closed)
        assert_covered(r, now)
        assert_flyable(r)


def test_a_box_that_opens_before_the_drone_arrives_is_no_obstacle():
    p = planner()
    route = p.plan(A, B, 10)
    out = p.amend(route, 27.0, 27, [(BOX, 28, 33)])
    assert any(r.points == route.points and r.t_arrive == route.t_arrive for r in out)


def test_a_drone_over_a_closing_box_leaves_by_the_shortest_side():
    p = planner(layers=[4, 6])                                             # both inside the box
    route = p.plan(A, B, 10)
    tau = next(t for t in range(10, 200) if route.state_at(t)[0] > 520.0)
    closed = [((20, 10, 0, 48, 28, 8), tau + 30, 600)]                     # the north side is 50 m away, B in the box
    home = (510.0, 890.0, 0.0)
    out = p.amend(route, float(tau), tau, closed, dest=home)
    assert out and all(r.points[-1] == home for r in out)                  # B is closed on arrival
    for r in out:
        assert_shares_profile(route, r, tau)
        assert_open(r, closed)
        assert_covered(r, tau)
    west = (110.0, 210.0, 0.0)
    out = p.amend(route, float(tau), tau, closed, dest=west)
    assert out
    assert {q[1] for r in out for q in r.points[3:5]} == {570.0}          # out by the north, clear of its edge


def test_amended_routes_go_to_dest_too_and_can_be_amended_again():
    p = planner()
    route = p.plan(A, B, 10)
    closed = [(BOX, 45, 400)]
    home = (250.0, 250.0, 0.0)
    out = p.amend(route, 27.0, 27, closed, dest=home)
    assert {r.points[-1] for r in out} == {B, home}
    assert out[0].points[-1] == home                                       # the near one first
    over = next(r for r in out if r.cruise_iz == 10 and r.points[-1] == B)
    more = [*closed, ((30, 18, 8, 34, 34, 12), 60, 400)]                   # now the layer over the box is closed as well
    again = p.amend(over, 34.0, 34, more, dest=home)
    assert again
    for r in again:
        assert_shares_profile(over, r, 34.0)
        assert_open(r, more)
        assert_covered(r, 34)


def test_amended_routes_stay_clear_of_buildings_and_in_the_class_layers():
    static = np.zeros(GRID.shape, bool)
    static[25, 35:, 6] = True                                              # a wall north of the box in layer 6
    p = planner(static, [6, 8])
    route = p.plan(A, B, 10)
    out = p.amend(route, 27.0, 27, [(BOX, 45, 400)])
    assert out and {r.cruise_iz for r in out} <= {6, 8}
    for r in out:
        v = r.volumes
        assert not static[v[:, 0], v[:, 1], v[:, 2]].any()
        assert r.cruise_iz == 8 or max(q[1] for q in r.points) < 680


def test_no_way_and_landing_drones_give_no_routes():
    p = planner()
    route = p.plan(A, B, 10)
    assert p.amend(route, 27.0, 27, [((0, 0, 0, 50, 50, 12), 40, 4000)]) == []     # the whole world
    assert p.amend(route, 27.0, 27, [((40, 20, 0, 50, 30, 12), 0, 4000)]) == []    # over the destination
    assert p.amend(route, route.t_arrive - 1.0, int(route.t_arrive), [(BOX, 45, 400)], dest=A) == []


# ---- L13 -------------------------------------------------------------------------------------------

class FakeLib:
    """`check` against a table of claimed intervals. As the kernel: names at most 16, of several in one row the last."""

    def __init__(self, busy):
        self.busy = busy
        self.calls = 0

    def check(self, volumes):
        self.calls += 1
        assert len(volumes) and (volumes[:, 3] < volumes[:, 4]).all()
        out = [(vid, *max(met)) for vid, (t0, t1) in zip(GRID.vids(volumes).tolist(), volumes[:, 3:].tolist())
               if (met := [b for b in self.busy.get(vid, ()) if t0 < b[1] and b[0] < t1])]
        return (-EBUSY, out[:16]) if out else (0, [])


def test_next_slot_takes_the_first_gap_that_fits():
    route = planner().plan(A, B, 10, now=8).held(last=60)
    mine = by_voxel(route)
    pad, mid = GRID.voxel_of(*B), (25, 25, 6)
    assert next_slot(FakeLib({}), route, 8, 300) == (0, None)

    t0, t1 = mine[pad]
    m0, _ = mine[mid]
    free_from = t1 + 7
    fits = {GRID.vid(*pad): [(t0 - 5, t0 + 7), (free_from, free_from + 40)], GRID.vid(*mid): [(0, m0 + 3)]}
    first = (GRID.vid(*mid), 0, m0 + 3)
    assert next_slot(FakeLib(fits), route, 8, 300) == (7, first)
    tight = {**fits, GRID.vid(*pad): [(t0 - 5, t0 + 7), (free_from - 1, free_from + 40)]}
    after = free_from + 40 - t0
    assert next_slot(FakeLib(tight), route, 8, 300) == (after, first)
    assert next_slot(FakeLib(tight), route, 8, after) == (after, first)
    assert next_slot(FakeLib(tight), route, 8, after - 1) == (None, first)


def test_next_slot_is_the_smallest_free_delay_and_cheap():
    rng = np.random.default_rng(7)
    route = planner().plan(A, B, 10)
    vids = GRID.vids(route.volumes)
    found = 0
    for _ in range(25):
        busy = {}
        for vid in rng.choice(vids, 12, replace=False).tolist():
            starts = rng.integers(0, 260, 2)
            busy[vid] = [(int(s), int(s + n)) for s, n in zip(starts, rng.integers(1, 40, 2))]
        lib = FakeLib(busy)
        brute = next((d for d in range(201) if lib.check(route.shifted(d, 5).volumes)[0] == 0), None)
        lib.calls = 0
        delay, _ = next_slot(lib, route, 5, 200)
        assert delay == brute
        assert lib.calls < 40
        found += bool(delay)
    assert found > 5


def test_next_slot_gives_up_on_a_voxel_that_is_never_free_and_on_other_errors():
    route = planner().plan(A, B, 10)
    lib = FakeLib({GRID.vid(25, 25, 6): [(0, 2**31 - 1)]})
    assert next_slot(lib, route, 5, 300) == (None, (GRID.vid(25, 25, 6), 0, 2**31 - 1))

    class Refuses:
        def check(self, volumes):
            return -EINVAL, []

    assert next_slot(Refuses(), route, 5, 300) == (None, None)
