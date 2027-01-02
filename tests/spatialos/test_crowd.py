"""The crowd package without USD, tiles or the core: signs, frames, the fit and a small JuPedSim street."""
import numpy as np
import pytest

shapely = pytest.importorskip("shapely")
pytest.importorskip("scipy")

from core.tracks.format import read_tracks                                           # noqa: E402
from spatialos.crowd import demand, tracks                                           # noqa: E402
from spatialos.crowd.area import Area, Crossing, standing                            # noqa: E402
from spatialos.crowd.frame import BOX, to_enu, to_street, yaw_enu                     # noqa: E402
from spatialos.crowd.fundamental import LAP, arc, track, weidmann                    # noqa: E402


def test_street_frame_round_trip_and_heading():
    p = np.array([[210.0, 170.0], [517.0, 308.0]])
    assert np.allclose(to_street(to_enu(p)), p)
    step = to_enu([500.0, 501.0]) - to_enu([500.0, 500.0])
    assert yaw_enu(0.0, 1.0) == pytest.approx(np.degrees(np.arctan2(step[1], step[0]))) == pytest.approx(61.0)     # up the avenue: 29 degrees east of north


def test_standing_keeps_what_is_between_knee_and_head():
    wall = np.array([[[0, 0, 0], [4, 0, 0], [4, 0, 5]]], float)
    awning = np.array([[[0, 5, 2.5], [4, 5, 2.5], [4, 6, 2.5]]], float)
    kerb = np.array([[[0, 9, 0], [4, 9, 0], [4, 10, 0.15]]], float)
    s = standing(np.concatenate([wall, awning, kerb]))
    assert s.distance(shapely.Point(3, 0)) == 0 and s.bounds[3] < 1


def test_crossings_are_signed_and_end_with_the_line():
    line = np.array([[[0.0, 5.0], [4.0, 5.0]]])
    a = np.array([[1, 4], [1, 6], [5, 4], [1, 5.5]], float)
    b = np.array([[1, 6], [1, 4], [5, 6], [2, 6.0]], float)
    assert demand.crossings(a, b, line)[:, 0].tolist() == [1, -1, 0, 0]


def test_fit_meets_the_counts_and_keeps_the_prior_where_nothing_is_counted():
    prior = np.array([10.0, 10.0, 10.0, 7.0])
    use = np.array([[1, 0], [1, 1], [0, 1], [0, 0]], float)
    x = demand.fit(prior, use, np.array([40.0, 5.0]), sigma=1e-6)
    assert use.T @ x == pytest.approx([40.0, 5.0], rel=1e-4)
    assert x[3] == 7.0 and (x > 0).all()
    assert x[1] / prior[1] == pytest.approx(x[0] / prior[0] * x[2] / prior[2])      # the entropy solution: one factor per count


def test_racetrack_coordinates_are_inverse():
    s, side = np.linspace(0, LAP, 200, endpoint=False), np.linspace(-1.9, 1.9, 200)
    got = arc(track(s, side))
    assert np.allclose(np.mod(got[0] - s + 1, LAP), 1) and np.allclose(got[1], side)
    assert weidmann(5.4) == pytest.approx(0) and weidmann(0.1) == pytest.approx(1.34, abs=1e-3)


def test_track_file_is_the_cores_format_and_interpolates(tmp_path):
    def rows(ids, v):
        n = len(ids)
        return tracks.rows(np.array(ids), np.array([[500.0, 500.0 + v]] * n), np.full(n, 3.5), np.full(n, np.pi / 2), np.full(n, 1.2))

    path = tmp_path / "a.atrk"
    assert tracks.write(path, {"fps": 10, "t0": 3.0}, [rows([1, 2], 0.0), rows([2, 3], 1.0)]) == path.stat().st_size
    core = read_tracks(str(path))
    assert [[w["id"] for w in f["walk"]] for f in core["frames"]] == [[1, 2], [2, 3]]
    half = tracks.Tracks(path).at(0.05)
    assert half["id"].tolist() == [2]
    assert np.allclose(to_street([half["x"][0], -half["z"][0]]), [500.0, 500.5], atol=1e-3)
    ahead = np.array([np.sin(half["yaw"][0]), -np.cos(half["yaw"][0])])              # tile yaw 0 looks along +z, south
    assert np.allclose(ahead, to_enu([500, 501]) - to_enu([500, 500]), atol=1e-5)


def test_people_wait_for_walk_and_stay_inside():
    pytest.importorskip("jupedsim")
    from sim.sim.signals import walk_time_left
    from spatialos.crowd.sim import Crowd

    u0, v0, u1, v1 = BOX
    west, east, road = shapely.box(u0, 400, 480, 410), shapely.box(500, 400, u1, 410), shapely.box(480, 402, 500, 408)
    pole = shapely.box(400, 404.9, 400.2, 405.1)
    ground = shapely.union_all([west, east, road]).difference(pole)
    area = Area(ground, [Crossing(road, 20.0, True)], np.empty((0, 2)), shapely.Polygon(), shapely.union_all([west, east]))
    crowd = Crowd(area, np.array([[0, 600.0], [600.0, 0]]), np.array([[[490.0, 400.0], [490.0, 410.0]]] * 17), gap=0.4, seed=1)
    entered = []
    for _ in range(1500):
        crowd.control()
        before = dict(zip(crowd.uid.tolist(), crowd.pos[:, 0]))
        crowd.advance(4)
        assert shapely.contains_xy(ground, *crowd.pos.T).all()
        for uid, u in zip(crowd.uid.tolist(), crowd.pos[:, 0]):
            if uid in before and (before[uid] < 480) != (u < 480) and u > before[uid]:
                entered.append(walk_time_left(crowd.time, True))
    assert crowd.seen > 60 and crowd.stuck == 0 and len(entered) >= 8
    assert min(entered) > 0
