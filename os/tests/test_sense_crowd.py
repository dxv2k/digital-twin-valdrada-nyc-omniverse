"""The crowd part of the sampler and the twin, on a made-up street of a few gates: no USD, no tiles, no JuPedSim."""
import numpy as np
import pytest

pytest.importorskip("shapely"), pytest.importorskip("scipy")
from scipy import sparse                                                             # noqa: E402

from sos.sampler import Sample, Sampler                                              # noqa: E402
from sos.sampler.crowd import CameraSource, CountStation, View                       # noqa: E402
from sos.twin import Twin                                                            # noqa: E402
from sos.twin.crowd import CrowdTwin                                                 # noqa: E402
from sos.twin.walk import CELL_M, HEADINGS, SHAPE, WalkModel, cell_of, centre, even_prior, mean_wait        # noqa: E402

V0 = 300.0                                                    # the first street; street k lies 50 m further north


@pytest.fixture(scope="module")
def town():
    """6 gates, pairs (i, j): walk 60 cells of street i, then 60 of street j. Line l is crossed on street l."""
    pairs = np.array([(i, j) for i in range(6) for j in range(6) if i != j])
    passes = np.zeros((len(pairs), 6), np.float32)
    row, col, sec = [], [], []
    for k, (i, j) in enumerate(pairs):
        passes[k, [i, j]] = 1
        for part, street in enumerate((i, j)):
            at = np.column_stack([400.0 + 2 * np.arange(60) + 120 * part, np.full(60, V0 + 50 * street)])
            row += [k] * 60; col += (cell_of(at) * HEADINGS).tolist(); sec += [2 / 1.25] * 60
    cells = SHAPE[0] * SHAPE[1]
    dwell = sparse.csr_matrix((sec, (row, col)), shape=(len(pairs), cells * HEADINGS), dtype=np.float32)
    walkable = np.zeros(cells)
    walkable[np.unique(np.array(col) // HEADINGS)] = CELL_M**2
    lines = np.array([[(450.0, V0 + 50 * s - 5), (450.0, V0 + 50 * s + 5)] for s in range(6)])
    prior = np.full(len(pairs), 50.0)
    change = np.exp(np.random.default_rng(1).normal(0, 0.2, (12, 6)))                # other routes: a street gains or loses people
    on = np.asarray(dwell.T @ prior).reshape(cells, HEADINGS).sum(1) / 3600
    street = np.clip(np.rint((centre(np.arange(cells))[:, 1] - V0) / 50), 0, 5).astype(int)
    return WalkModel(pairs, prior, passes, dwell, lines, walkable, 6, on * change[:, street], (prior @ passes) * change)


def open_air(**k):
    return View("a", 440.0, V0 + 20, 6.0, -np.pi / 2, np.pi / 4, 40.0, **k).aim(np.zeros((500, 500)))


def test_line_of_sight_and_cone():
    v = open_air()
    at = np.array([[440, V0], [440, V0 + 40], [475, V0 + 15], [440, V0 - 30.0]])
    assert v.sees(at).tolist() == [True, False, False, False]                        # ahead, behind, outside the angle, too far
    top = np.zeros((500, 500)); top[215:225, 153:156] = 30.0                         # a house between, v 306 to 312
    hidden = View("b", 440.0, V0 + 20, 6.0, -np.pi / 2, np.pi / 4, 40.0).aim(top)
    assert hidden.sees(at).tolist() == [False] * 4
    assert v.cells().sum() * CELL_M**2 == pytest.approx(np.pi * 40**2 / 4, rel=0.05)


def test_camera_is_right_on_average_and_says_how_wrong_it_is():
    v = open_air()
    crowd = np.random.default_rng(0).uniform([400, V0 - 25], [480, V0 + 25], (1500, 2))
    true = v.sees(crowd).sum()
    first = [CameraSource(v, lambda t: crowd, 5.0, seed).collect(0.0)[0] for seed in range(300)]
    values = np.array([s.value for s in first])
    assert values.mean() == pytest.approx(true, rel=0.06)
    assert values.std() == pytest.approx(np.mean([s.error for s in first]), rel=0.35)
    source = CameraSource(v, lambda t: crowd[:0], 5.0)
    assert [len(source.collect(t)) for t in (0.0, 2.0, 5.0, 9.0, 11.0)] == [1, 0, 1, 0, 1]
    assert source.collect(30.0)[0].value == 0


def test_station_reports_people_per_hour_of_the_time_since_the_last_report():
    asked = []
    station = CountStation(3, lambda q, a, b: asked.append((q, a, b)) or round(10 * (b - a)), every=60.0)
    assert station.collect(100.0) == [] and station.collect(130.0) == []
    (s,) = station.collect(160.0)
    assert asked == [(3, 100.0, 160.0)] and s.place == "line:3" and s.quantity == "people/h"
    assert s.value == pytest.approx(36000, abs=4 * s.error) and s.error == pytest.approx(3600 / 60 * 600**0.5, rel=0.05)


def truth(town, busy):
    """Trips where gate `busy` has 4 times the people of the prior."""
    return town.prior * np.where((town.pairs == busy).any(1), 4.0, 1.0)


def watch_for(town, trips, lines, views=(), minutes=30, seed=0):
    rng = np.random.default_rng(seed)
    flow = town.passes.T @ trips
    twin = CrowdTwin(town, seed=seed)
    here = {v.name: town.presence(v.cells()) @ trips for v in views}
    for v in views:
        twin.watch(v)
    for t in 60.0 * np.arange(1, minutes + 1):
        got = []
        for q in lines:
            n = rng.poisson(flow[q] / 60)
            got.append(Sample(f"line:{q}", t, "people/h", 60.0 * n, 60 * max(n, 1) ** 0.5, "station"))
        got += [Sample(f"camera:{v.name}", t, "people", float(rng.poisson(here[v.name])), 1.0, "camera") for v in views]
        twin.assimilate(got)
    return twin, flow


def test_samples_correct_the_measured_place_and_what_shares_its_people(town):
    twin, flow = watch_for(town, truth(town, 2), lines=[2])
    before = CrowdTwin(town)
    value, error = twin.estimate("line:2", 1800.0, "people/h")
    assert value == pytest.approx(flow[2], rel=0.2) and abs(value - flow[2]) < 3 * error
    was = before.estimate("line:2", 0.0, "people/h")
    assert error / value < 0.35 * was[1] / was[0]
    for q in (0, 5):                                          # never measured, but half of its walkers come from gate 2
        assert before.estimate(f"line:{q}", 0.0, "people/h")[0] < twin.estimate(f"line:{q}", 1800.0, "people/h")[0]


def test_camera_alone_corrects_the_flow_through_its_view(town):
    flow = town.passes.T @ truth(town, 0)
    prior = CrowdTwin(town).estimate("line:0", 0.0, "people/h")[0]
    twin, _ = watch_for(town, truth(town, 0), lines=[], views=[open_air()])
    value, error = twin.estimate("line:0", 1800.0, "people/h")
    assert abs(value / flow[0] - 1) < 0.5 * abs(prior / flow[0] - 1) and abs(value - flow[0]) < 3 * error


def test_zero_counts_lower_the_estimate_and_stay_finite(town):
    twin, _ = watch_for(town, town.prior * 1e-4, lines=[1], minutes=10)
    value, error = twin.estimate("line:1", 600.0, "people/h")
    assert 0 < value < 0.3 * (town.passes.T @ town.prior)[1] and np.isfinite(error)


def test_forecast_returns_to_the_prior_with_a_growing_error_and_the_past_is_kept(town):
    twin, flow = watch_for(town, truth(town, 2), lines=[2])
    now, soon, day = (twin.estimate("line:2", t, "people/h") for t in (1800.0, 3600.0, 1e6))
    assert now[1] / now[0] < soon[1] / soon[0] < day[1] / day[0]
    prior = CrowdTwin(town).estimate("line:2", 0.0, "people/h")
    assert day[0] < 0.6 * now[0] and day[1] / day[0] == pytest.approx(prior[1] / prior[0], rel=0.25)
    early, late = twin.estimate("line:2", 60.0, "people/h"), twin.estimate("line:2", 1200.0, "people/h")
    assert early[1] / early[0] > late[1] / late[0]            # less was known then


def test_density_attention_and_unknown_places(town):
    twin = CrowdTwin(town)
    at = (450.0, V0 + 50)
    value, error = twin.estimate(at, 0.0, "density")
    cells = np.hypot(*(centre(np.arange(len(town.walkable))) - at).T) <= 6
    want = town.presence(cells) @ town.prior / town.walkable[cells].sum()
    assert 0.5 * want < value < want and 0 < error            # the median of a wide, skew belief lies below its mean
    twin.watch_wall(np.array([[400.0, 300.0, 20.0]]), np.full((len(town.pairs), 1), 2.0))
    assert twin.estimate((400.0, 300.0, 20.0), 0.0, "attention")[0] == pytest.approx(2 * town.prior.sum(), rel=0.25)
    for place, quantity in (("line:77", "people/h"), ("line:1", "density"), ((220.0, 180.0), "density"), (at, "noise"), ((1.0, 2.0, 3.0), "attention")):
        with pytest.raises(KeyError):
            twin.estimate(place, 0.0, quantity)


def test_best_view_is_where_nothing_is_counted(town):
    views = [View(str(s), 440.0, V0 + 50 * s + 20, 6.0, -np.pi / 2, np.pi / 4, 30.0).aim(np.zeros((500, 500))) for s in range(6)]
    seen = [town.see(v.cells()) for v in views]
    twin, _ = watch_for(town, town.prior, lines=[0, 1, 2, 4, 5], minutes=60)
    assert twin.best_views(seen, 1) == [3]
    assert len(set(twin.best_views(seen, 4))) == 4


def test_the_os_side_sampler_to_twin(town):
    crowd = np.column_stack([np.linspace(420, 460, 60), np.full(60, V0)])
    v = open_air()
    sampler = Sampler([CameraSource(v, lambda t: crowd, 5.0)])
    part = CrowdTwin(town); part.watch(v)
    twin = Twin([part])
    before = twin.estimate("camera:a", 0.0, "people")[0]
    used = sum(twin.assimilate(sampler.collect(float(t))) for t in range(61))
    assert used == sampler.taken == 13 and before < 10 < twin.estimate("camera:a", 60.0, "people")[0]
    sampler.add(CountStation(0, lambda q, a, b: 5))
    assert len(sampler.sources) == 2


def test_even_prior_and_waiting():
    near = np.array([100.0, 1.0, 1.0])
    use = np.array([[1, 0], [0, 1], [1, 1]], np.float32)
    flow = use.T @ even_prior(near, use)
    assert flow.max() < 2 * flow.min() and (use.T @ near)[0] > 50 * (use.T @ near)[1]
    wait = mean_wait(np.array([15.0, 15.0, 30.0]), np.array([-1, 1, 1]))
    assert wait[0] == 0 and 8 < wait[1] < wait[2] < 20
