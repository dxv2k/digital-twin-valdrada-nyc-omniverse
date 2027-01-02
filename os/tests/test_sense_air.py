"""Aircraft samples and the aircraft part of the twin."""
import numpy as np
import pytest

from sos.sampler import RadarSource, ReportSource, Sample, Sampler
from sos.twin import AirTwin, Twin


def fly(steps, n, seed=0, report=lambda k, i: True):
    """A twin that has followed n straight flights; returns it with the true positions at the last step."""
    rng = np.random.default_rng(seed)
    at = np.column_stack([np.arange(n) * 100.0, np.zeros(n), np.full(n, 50.0)])
    v = np.column_stack([np.zeros(n), np.full(n, 12.0), np.zeros(n)])
    now = [0.0]
    here = lambda: at + v * now[0]
    scan = lambda: ((here()[:, None] + rng.normal(0, 2.0, (n, 2, 3))).reshape(-1, 3), np.zeros(2 * n), np.tile([1, 2], n))
    def states():
        ids = np.array([i for i in range(n) if report(now[0], i)], int)
        return ids, here()[ids] + rng.normal(0, 1.0, (len(ids), 3))
    sampler, twin = Sampler([RadarSource(scan), ReportSource(states)]), Twin([AirTwin()])
    for k in range(steps):
        now[0] = float(k)
        twin.assimilate(sampler.collect(now[0]))
    return twin, here(), now[0]


def test_reports_and_radar_become_one_track_each_with_a_forecast():
    twin, at, t = fly(20, 3)
    assert len(twin.parts[0].names) == 3                      # the echoes are not counted as further aircraft
    y, sd = twin.estimate("uav:1", t, "y")
    assert abs(y - at[1, 1]) < 3 * sd and sd < 1.0            # better than a single report
    later, wider = twin.estimate("uav:1", t + 5, "y")
    assert later == pytest.approx(at[1, 1] + 60, abs=10) and wider > 2 * sd
    assert twin.estimate("uav:1", t, "speed")[0] == pytest.approx(12, abs=1.5)


def test_radar_carries_an_aircraft_that_stops_reporting():
    twin, at, t = fly(40, 2, report=lambda now, i: i == 0 or now < 10)
    x, sd = twin.estimate("uav:1", t, "y")
    assert abs(x - at[1, 1]) < 5 and twin.parts[0].names == ["uav:0", "uav:1"]


def test_unreported_aircraft_is_seen_counted_and_forgotten():
    twin, at, t = fly(10, 1, report=lambda now, i: False)
    value, error = twin.estimate(tuple(at[0]), t, "aircraft")
    assert value > 0.9 and error < 0.35
    assert twin.estimate((5000.0, 0.0, 50.0), t, "aircraft") == (0.0, 0.0)
    twin.assimilate([Sample((9000.0, 0.0, 50.0), t + 60, "aircraft", 1.0, 2.0, "radar:1")])
    assert twin.estimate(tuple(at[0]), t + 60, "aircraft")[0] == 0.0


def test_unknown_place_and_quantity_raise_key_error():
    twin, _, t = fly(2, 1)
    for place, quantity in (("uav:77", "x"), ((0.0, 0.0, 0.0), "pollen")):
        with pytest.raises(KeyError):
            twin.estimate(place, t, quantity)
    assert twin.assimilate([Sample((0.0, 0.0, 0.0), t, "pollen", 3.0, 1.0, "nose")]) == 0


def test_radar_of_a_run_reaches_the_twin_through_the_os():
    """The stub world's towers, the OS's own step, no reports: radar alone follows everybody who flies."""
    from sos.run import make_run

    run = make_run("s_small", "fifo", 1)
    run.os.sampler, run.os.twin = Sampler([RadarSource(lambda: run.scan, sigma_m=2.0)]), Twin([AirTwin()])
    off = []
    for step in range(150):
        run.step_tick()
        ids, at, v = run.world.true_states()
        if step > 60 and len(ids):
            tracks = run.os.twin.parts[0]
            d = np.sqrt(((tracks.at[:, None] - at) ** 2).sum(-1)).min(0)
            off += d[np.hypot(*v[:, :2].T) > 1].tolist()
    assert run.os.sampler.taken > 1000 and len(off) > 100
    assert np.median(off) < 2.5 and np.percentile(off, 95) < 15
