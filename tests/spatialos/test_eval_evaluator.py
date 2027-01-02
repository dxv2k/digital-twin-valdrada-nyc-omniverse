"""Evaluator: pair search, episodes, collisions, flights (spec 9.6, DESIGN.md §8)."""
import json

import numpy as np
import pytest

from spatialos.config import grid_of, load_config, rng_stream
from spatialos.eval.evaluator import Evaluator, close_pairs

CFG = load_config("s_small", {"scenario": {"warmup_s": 10, "measure_s": 100}})
GRID = grid_of(CFG)
DT = 0.1


def make(static=None):
    return Evaluator(CFG, GRID, np.zeros(GRID.shape, dtype=bool) if static is None else static)


def sample(ev, t, drones):
    """drones: {id: (x, y, z)}"""
    ids = np.array(list(drones), dtype=np.int64)
    pos = np.array(list(drones.values()), dtype=np.float64).reshape(-1, 3)
    ev.sample(t, ids, pos, np.zeros_like(pos))


def done(ev, rows=()):
    return ev.finalize([], list(rows), [], {})["metrics"]


def as_set(pairs):
    i, j = pairs
    out = [(min(a, b), max(a, b)) for a, b in zip(i.tolist(), j.tolist())]
    assert len(out) == len(set(out)), "a pair was reported twice"
    return set(out)


def brute(pos, d_h, d_v, collision):
    d = pos[:, None, :] - pos[None, :, :]
    h = np.sqrt(d[..., 0] ** 2 + d[..., 1] ** 2)
    upper = np.triu(np.ones(h.shape, dtype=bool), 1)
    intr = upper & (h < d_h) & (np.abs(d[..., 2]) < d_v)
    coll = upper & (np.sqrt((d ** 2).sum(axis=2)) < collision)
    return ({(int(a), int(b)) for a, b in zip(*np.nonzero(intr))},
            {(int(a), int(b)) for a, b in zip(*np.nonzero(coll))})


def clouds():
    rng = rng_stream(1, "eval-test")
    sparse = rng.uniform((0, 0, 0), (500, 500, 120), (600, 3))
    dense = rng.uniform((95, 95, 40), (125, 125, 55), (250, 3))
    # multiples of half a cell: many points and distances exactly on borders and thresholds
    borders = rng.integers(-6, 7, (500, 3)) * np.array((5.0, 5.0, 2.5))
    tight = rng.uniform(0, 6, (120, 3))
    return {"sparse": sparse, "dense": dense, "borders": borders, "tight": tight,
            "mixed": np.concatenate([sparse, dense, borders])}


@pytest.mark.parametrize("thresholds", [(10.0, 5.0, 1.5), (10.0, 5.0, 12.0)])
@pytest.mark.parametrize("name", ["sparse", "dense", "borders", "tight", "mixed"])
def test_pair_search_equals_brute_force(name, thresholds):
    pos = clouds()[name]
    intr, coll = close_pairs(pos, *thresholds)
    want_intr, want_coll = brute(pos, *thresholds)
    assert as_set(intr) == want_intr
    assert as_set(coll) == want_coll


@pytest.mark.parametrize("offset,expected", [
    ((3.0, 0.0, 6.0), 0),     # close horizontally, apart vertically
    ((9.9, 0.0, 4.9), 1),
    ((10.1, 0.0, 0.0), 0),
    ((0.0, 10.0, 0.0), 0),    # the thresholds are strict
    ((0.0, 0.0, 5.0), 0),
    ((-7.0, -7.0, -4.9), 1),
])
def test_intrusion_needs_horizontal_and_vertical(offset, expected):
    ev = make()
    a = (100.0, 100.0, 45.0)
    sample(ev, 20.0, {1: a, 2: tuple(np.add(a, offset))})
    assert done(ev)["intrusions"] == expected


def test_episode_counts_once_until_the_pair_leaves():
    ev = make()
    near = {1: (100, 100, 45), 2: (105, 100, 45)}
    far = {1: (100, 100, 45), 2: (150, 100, 45)}
    t = 20.0
    for drones in [far] + [near] * 30 + [far] * 3 + [near] * 5:
        sample(ev, t, drones)
        t += DT
    assert done(ev)["intrusions"] == 2


def test_episode_is_attributed_to_its_start_time():
    near = {1: (100, 100, 45), 2: (105, 100, 45)}
    far = {1: (100, 100, 45), 2: (150, 100, 45)}
    ev = make()
    for k in range(90, 130):          # inside from before the warm-up ends
        sample(ev, k * DT, near)
    assert done(ev)["intrusions"] == 0
    sample(ev, 13.0, far)
    sample(ev, 13.1, near)            # a fresh episode inside the window
    assert done(ev)["intrusions"] == 1
    sample(ev, 109.9, far)
    sample(ev, 110.0, near)           # starts when the window has closed
    assert done(ev)["intrusions"] == 1


def test_pair_collisions_are_3d_and_separate_from_intrusions():
    ev = make()
    sample(ev, 20.0, {1: (100, 100, 45), 2: (101.4, 100, 45),      # collision
                      3: (300, 300, 45), 4: (301.1, 300, 46.1)})   # 1.56 m apart in 3D
    sample(ev, 20.1, {1: (100, 100, 45), 2: (101.4, 100, 45)})
    m = done(ev)
    assert (m["intrusions"], m["collisions_pair"], m["collisions"]) == (2, 1, 1)


def test_static_collisions_are_episodes_and_outside_the_world_is_free():
    static = np.zeros(GRID.shape, dtype=bool)
    static[5, 5, :] = True                 # x, y in [100, 120)
    static[0, 0, :] = True
    static[-1, -1, -1] = True
    ev = make(static)
    inside = {1: (110, 110, 45)}
    outside = {1: (130, 110, 45)}
    t = 20.0
    for drones in [inside, inside, inside, outside, inside]:
        sample(ev, t, drones)
        t += DT
    sample(ev, t, {2: (-5, -5, 45), 3: (1005, 1005, 115), 4: (110, 110, 1.0), 5: (110, 110, 130)})
    m = done(ev)
    assert (m["collisions_static"], m["collisions"], m["collisions_pair"]) == (2, 2, 0)


def test_drones_on_the_ground_are_never_counted():
    static = np.ones(GRID.shape, dtype=bool)
    ev = make(static)
    for k in range(5):
        sample(ev, 20 + k * DT, {1: (100, 100, 1.9), 2: (100.2, 100, 0.0), 3: (103, 100, 1.99)})
    m = done(ev)
    assert (m["intrusions"], m["collisions"], m["flight_hours"], m["peak_airborne"]) == (0, 0, 0.0, 0)
    assert m["intrusions_per_1000fh"] is None


def test_rogue_pairs_count_in_the_totals_and_separately():
    ev = make()
    rogue = 1_000_000_000
    ev.mark_rogue(rogue)
    sample(ev, 20.0, {rogue: (100, 100, 45), 7: (100.5, 100, 45), 8: (300, 300, 45), 9: (305, 300, 45)})
    m = done(ev)
    assert (m["intrusions"], m["intrusions_rogue"]) == (2, 1)
    assert (m["collisions"], m["collisions_rogue"]) == (1, 1)
    assert ev.airborne_count() == 3


def test_a_rogue_inside_a_building_is_no_collision():
    ev = make(np.ones(GRID.shape, dtype=bool))
    rogue = 1_000_000_000
    ev.mark_rogue(rogue)
    sample(ev, 20.0, {rogue: (100, 100, 45), 7: (300, 300, 45)})
    m = done(ev)
    assert (m["collisions_static"], m["collisions"], m["collisions_pair"], m["collisions_rogue"]) == (1, 1, 0, 0)


def test_flight_hours_airborne_counts_and_rates():
    ev = make()
    two = {1: (100, 100, 45), 2: (105, 100, 45), 3: (500, 500, 0.0)}
    one = {1: (100, 100, 45)}
    for k in range(0, 1200):                       # 0 .. 120 s, window 10 .. 110 s
        sample(ev, k * DT, two if k < 600 else one)
    m = done(ev)
    assert m["flight_hours"] == pytest.approx((2 * 50 + 1 * 50) / 3600)
    assert (m["mean_airborne"], m["peak_airborne"]) == (1.5, 2)
    assert ev.airborne_count() == 1
    assert m["intrusions"] == 0                    # the only episode began in the warm-up
    sample(ev, 50.0, two)
    again = done(ev)
    assert again["intrusions_per_1000fh"] == pytest.approx(1000 / again["flight_hours"])


def fly(ev, fid, spawn, depart=None, arrive=None, end=None, code=0, reason="arrived", unimpeded=20.0,
        layer=None):
    ev.flight_spawned(fid, spawn, unimpeded)
    if layer is not None:
        ev.flight_layer(fid, layer)
    if depart is not None:
        ev.flight_departed(fid, depart)
    if arrive is not None:
        ev.flight_arrived(fid, arrive)
    if end is not None:
        ev.flight_ended(fid, end, code, reason)


def test_flight_metrics_use_only_the_measured_window():
    ev = make()
    for k in range(1100):
        sample(ev, k * DT, {})
    fly(ev, 1, spawn=1, depart=2, arrive=9, end=9, layer=4)                 # over before the window
    fly(ev, 2, spawn=5, depart=8, arrive=35, end=35, layer=6)               # spawned in warm-up: delay 10
    fly(ev, 3, spawn=20, depart=30, arrive=70, end=70, layer=6)             # delay 30
    fly(ev, 4, spawn=40, end=60, code=1, reason="no_route")
    fly(ev, 5, spawn=50, depart=52, end=80, code=2, reason="land", layer=8)
    fly(ev, 6, spawn=60, depart=61, arrive=110, end=110)                    # arrives as the window closes
    fly(ev, 7, spawn=90, layer=10)                                          # still waiting
    m = done(ev)
    assert (m["flights_spawned"], m["flights_completed"], m["flights_rejected"], m["flights_other"]) == (5, 2, 1, 1)
    assert m["delay_mean_s"] == 20.0 and m["delay_p95_s"] == pytest.approx(29.0)
    assert m["ground_delay_mean_s"] == pytest.approx((3 + 10 + 2) / 3)
    assert m["ground_delay_p95_s"] == pytest.approx(9.3)
    assert m["completed_per_hour"] == pytest.approx(2 * 36.0)
    assert m["end_reasons"] == {"arrived": 2, "land": 1, "no_route": 1}
    assert m["cruise_layer_counts"] == {"4": 0, "6": 2, "8": 1, "10": 0}


def test_empty_run_has_every_key_and_nulls():
    out = make().finalize([], [], [], {})
    assert set(out["metrics"]) == {
        "flights_spawned", "flights_completed", "flights_rejected", "flights_other", "flight_hours",
        "intrusions", "intrusions_per_1000fh", "collisions_pair", "collisions_static", "collisions",
        "intrusions_rogue", "collisions_rogue", "delay_mean_s", "delay_p95_s", "ground_delay_mean_s",
        "ground_delay_p95_s", "completed_per_hour", "claims_decided", "claims_rejected", "rejected_ratio",
        "holds", "hold_cascades", "nonconformance_count", "nonconformance_mean_ticks", "contingent_count",
        "time_to_clear_mean_ticks", "time_to_clear_max_ticks", "not_cleared", "uncovered_releases",
        "mean_airborne", "peak_airborne", "peak_intervals", "peak_actors", "peak_claims", "peak_tracks",
        "queue_len_mean", "queue_len_max", "cruise_layer_counts", "end_reasons",
        "offnominal_mean", "offnominal_max", "contingent_mean", "contingent_max"}
    assert set(out["wall"]) == {
        "tick_ms_median", "tick_ms_p99", "tick_ms_max", "tick_overruns", "decision_us_median",
        "decision_us_p99", "rtf", "wall_s", "world_s", "eval_s", "actors_s", "kernel_s"}
    for key in ("delay_mean_s", "completed_per_hour", "rejected_ratio", "mean_airborne", "peak_claims"):
        assert out["metrics"][key] is None
    json.dumps(out, allow_nan=False)


def test_identical_inputs_give_identical_serialisable_metrics():
    def run():
        ev = make()
        rng = rng_stream(3, "eval-determinism")
        for k in range(100, 160):
            pos = rng.uniform((0, 0, 0), (200, 200, 60), (80, 3))
            ev.sample(k * DT, np.arange(80, dtype=np.int64), pos, pos)
        for fid in rng.permutation(50).tolist():
            fly(ev, fid, spawn=10 + fid * 0.1, depart=12 + fid * 0.3, arrive=40 + fid * 0.7,
                end=40 + fid * 0.7, unimpeded=17.3 + fid * 0.01)
        rows = [{"tick": t, "tick_wall_s": 0.01, "queue_len": t % 3, "intervals": t, "actors": 2,
                 "claims": 3, "tracks": 4} for t in range(10, 20)]
        return ev.finalize([], rows, [1e-5], {"wall_s": 2.0, "sim_s": 6.0})

    a, b = run(), run()
    assert a == b
    assert a["metrics"]["intrusions"] > 0
    assert json.loads(json.dumps(a, allow_nan=False)) == a
    assert all(type(v) in (int, float, dict, type(None)) for v in a["metrics"].values())
