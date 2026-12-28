"""Condition F: per-flight 4D volumes, first come first served (spatialos/baseline.py)."""
import numpy as np
import pytest

from spatialos.baseline import StrategicService, _overlaps
from spatialos.config import grid_of, load_config
from spatialos.lib.route import RoutePlanner

CFG = load_config()
GRID = grid_of(CFG)
PLANNER = RoutePlanner(GRID, np.zeros(GRID.shape, bool), CFG.lib)


def volume(x=0.0, y=0.0, angle=0.0, half=10.0, r=8.0, z=(0.0, 10.0), t=(0.0, 10.0)):
    a = np.radians(angle)
    return np.array([x, y, np.cos(a), np.sin(a), half, r, *z, *t])


@pytest.mark.parametrize("other, hit", [
    (volume(x=19.9), True), (volume(x=20.1), False),                        # end to end
    (volume(y=15.9), True), (volume(y=16.1), False),                        # side by side
    (volume(x=17.9, angle=90), True), (volume(x=18.1, angle=90), False),    # across
    (volume(x=18, y=18, angle=45), False), (volume(x=12, y=12, angle=45), True),
    (volume(z=(10.0, 20.0)), False), (volume(t=(10.0, 20.0)), False),
])
def test_overlap_of_two_volumes(other, hit):
    assert bool(_overlaps(volume(), other[None]).size) is hit
    assert bool(_overlaps(other, volume()[None]).size) is hit


@pytest.mark.parametrize("segment", [30.0, None])
def test_accepted_flights_keep_their_planned_separation(segment):
    cfg = load_config(overrides={"baseline": {"segment_s": segment}})
    service, rng, r = StrategicService(cfg), np.random.default_rng(5), CFG.lib.r_buf_m
    accepted = []
    for i in range(400):
        a, b = rng.uniform(50, 950, (2, 2))
        route = PLANNER.plan((*a, 0.0), (*b, 0.0), i + 6, now=i)
        if service.request(route, i):
            accepted.append(route)
    assert 5 < len(accepted) < 400
    for t in range(0, 600, 2):
        p = np.array([q.state_at(t)[:3] for q in accepted if q.t_depart <= t <= q.t_arrive]).reshape(-1, 3)
        for i in range(len(p)):
            d = p[i + 1:] - p[i]
            assert not ((np.hypot(d[:, 0], d[:, 1]) < 2 * r - 1e-6) & (np.abs(d[:, 2]) < 2 * r - 1e-6)).any()


def test_a_lost_drone_blocks_new_departures_near_it_with_the_growing_radius():
    service = StrategicService(CFG)
    route = PLANNER.plan((500.0, 100.0, 0.0), (500.0, 900.0, 0.0), 16, now=10)
    service.tick(10, {7: ((620.0, 500.0, 45.0), 10)})        # 120 m beside the path, radius 20 m
    assert service.request(route, 10)
    service = StrategicService(CFG)
    service.tick(16, {7: ((620.0, 500.0, 45.0), 10)})        # 6 s later: 140 m
    assert not service.request(route, 16)
