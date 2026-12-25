"""Trip generation (spec 9.4; DESIGN.md 9)."""
import math

import numpy as np
import pytest

from spatialos.config import load_config, rng_stream
from spatialos.scenario import generate_trips

SPEED = 15.0
OVERHEAD_S = 40.0       # stand-in for take-off and landing columns


def unimpeded(origin, dest):
    return math.dist(origin[:2], dest[:2]) / SPEED + OVERHEAD_S


def make_pads(n, size_m, seed=0):
    xy = np.random.default_rng(seed).uniform(0, size_m, (n, 2))
    return np.column_stack([xy, np.zeros(n)])


def trips(cfg, pads, seed=1):
    return generate_trips(cfg, pads, unimpeded, rng_stream(seed, "trips"))


def test_trips_join_distinct_pads_at_least_trip_min_apart_in_spawn_order():
    cfg = load_config("s1k")
    pads = make_pads(400, 4000.0)
    flights = trips(cfg, pads)
    assert [f.fid for f in flights] == list(range(1, len(flights) + 1))
    spawn = [f.t_spawn for f in flights]
    assert spawn == sorted(spawn) and all(type(t) is int for t in spawn)
    assert spawn[0] >= 1 and spawn[-1] <= cfg.scenario.warmup_s + cfg.scenario.measure_s
    n_operators = cfg.actor.n_operators
    for f in flights:
        assert f.origin_pad != f.dest_pad
        assert f.origin == tuple(pads[f.origin_pad]) and f.dest == tuple(pads[f.dest_pad])
        assert math.dist(f.origin[:2], f.dest[:2]) >= cfg.scenario.trip_min_m
        assert f.operator == f.fid % n_operators
    assert {f.origin_pad for f in flights} == set(range(400))     # every pad is used


def test_arrivals_give_the_airborne_target_in_steady_state():
    cfg = load_config("s1k")
    pads = make_pads(400, 4000.0)
    flights = trips(cfg, pads)
    duration = [unimpeded(f.origin, f.dest) for f in flights]
    horizon = cfg.scenario.warmup_s + cfg.scenario.measure_s
    expected = cfg.scenario.airborne_target / np.mean(duration) * horizon
    # 4 sigma of the Poisson count, plus 2 % for the sampled estimate of the mean duration
    assert abs(len(flights) - expected) < 4 * math.sqrt(expected) + 0.02 * expected

    spawn = np.array([f.t_spawn for f in flights])
    land = spawn + np.array(duration)
    airborne = [np.count_nonzero((spawn <= t) & (land > t)) for t in range(int(max(duration)) + 1, horizon)]
    assert np.mean(airborne) == pytest.approx(cfg.scenario.airborne_target, rel=0.07)


def test_same_seed_same_trips_and_other_seed_other_trips():
    cfg = load_config("s_small")
    pads = make_pads(40, 1000.0)
    assert trips(cfg, pads, seed=1) == trips(cfg, pads, seed=1)
    a, b = trips(cfg, pads, seed=1), trips(cfg, pads, seed=2)
    assert [(f.t_spawn, f.origin_pad, f.dest_pad) for f in a] != [(f.t_spawn, f.origin_pad, f.dest_pad) for f in b]


def test_pads_all_too_close_is_an_error_not_a_hang():
    cfg = load_config("s_small")
    with pytest.raises(ValueError):
        trips(cfg, make_pads(10, 100.0))
