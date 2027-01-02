"""The recorder of the film: what it writes must be what the run had."""
import numpy as np
import pytest

from sos.omni.data import CELL_M, DEPART, FID, FIRST, LAST, QUEUED, SPAWN, UavRun
from sos.omni.trace import UavTrace, drive
from sos.run import make_run

SHORT = ["scenario.warmup_s=0", "scenario.measure_s=240", "scenario.airborne_target=120"]


def record(tmp_path, policy) -> UavRun:
    run = make_run("s_small", policy, 1, out_dir=tmp_path, overrides=SHORT)
    recorder = UavTrace(run, (100.0, 200.0))
    drive(run, recorder)
    recorder.save(tmp_path / "trace.npz", equal=None)
    return UavRun(tmp_path)


def test_losses_are_those_of_the_evaluator(tmp_path):
    r = record(tmp_path, "none")
    assert r.metrics["intrusions"] > 0
    assert (r.losses[:, 2] < 240.0).sum() == r.metrics["intrusions"]      # the measured window does not contain its end
    assert len(r.claims) == 0


@pytest.fixture(scope="module")
def on_the_os(tmp_path_factory):
    return record(tmp_path_factory.mktemp("os"), "fifo")


def test_a_flying_uav_is_inside_its_reserved_cells(on_the_os):
    r = on_the_os
    checked = 0
    for t in (120.5, 160.5, 190.5):
        fids, pos, _ = r.at(t)
        for i in r.held(t):
            at = np.nonzero(fids == r.claims[i, FID])[0]
            if not len(at) or pos[at[0], 2] < 15.0:
                continue
            cells, now = r.cells_of(i, t)
            assert tuple((pos[at[0]] // CELL_M).astype(int)) in set(map(tuple, cells[now].tolist()))
            checked += 1
    assert checked > 20


def test_wait_in_the_queue_ends_at_the_grant(on_the_os):
    r = on_the_os
    waited = 0
    for c in r.claims[r.claims[:, QUEUED] > 5]:
        row = r.flights[r.row_of[int(c[FID])]]
        assert c[LAST] < 0 or c[LAST] > c[FIRST]
        if row[DEPART] < c[FIRST] - c[QUEUED]:                            # asked for in the air, after a hold
            continue
        assert row[SPAWN] <= c[FIRST] - c[QUEUED] + 1 and row[DEPART] >= c[FIRST]
        waited += 1
    assert waited > 3
