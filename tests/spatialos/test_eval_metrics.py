"""Event-log reductions (rule E5) and kernel timing statistics on hand-written inputs."""
import json

import numpy as np
import pytest

from spatialos.config import grid_of, load_config
from spatialos.eval import metrics
from spatialos.eval.evaluator import Evaluator
from spatialos.kernel.signals import SIG_HOLD, SIG_REVOKE

CFG = load_config("s_small", {"scenario": {"warmup_s": 10, "measure_s": 100}})


def ev(t, kind, claim=0, **detail):
    return {"t": t, "kind": kind, "actor": 2, "claim": claim, "detail": detail}


def state(t, claim, to):
    return ev(t, "claim_state", claim, to=to)


EVENTS = [
    ev(5, "claim_decision", 1, result=-16),                       # before the window
    state(8, 9, "NONCONFORMING"),                                 # starts before the window: not counted
    ev(10, "claim_decision", 1, result=0),
    ev(11, "claim_decision", 2, result=-16),
    ev(12, "claim_decision", 3, result=0),
    ev(12, "claim_decision", 4, result=0),
    state(14, 9, "ACTIVATED"),
    ev(20, "hold", 5),
    ev(20, "signal", sig=SIG_REVOKE, cause="hold"),
    ev(20, "signal", sig=SIG_REVOKE, cause="hold"),
    ev(21, "signal", sig=SIG_REVOKE, cause="emergency"),
    ev(21, "signal", sig=SIG_HOLD, cause="hold"),
    state(30, 1, "NONCONFORMING"),
    state(33, 1, "ACTIVATED"),                                    # 3 ticks
    state(40, 2, "NONCONFORMING"),
    state(45, 2, "CONTINGENT"),                                   # 5 ticks
    state(60, 2, "ENDED"),
    state(65, 2, "CLEARED"),                                      # 20 ticks
    state(70, 2, "CONTINGENT"),                                   # the slot is reused
    state(100, 2, "CLEARED"),                                     # 30 ticks
    state(80, 3, "CONTINGENT"),                                   # never cleared
    state(90, 4, "NONCONFORMING"),                                # still open at the end
    ev(95, "uncovered_release", 2, n=7),
    ev(110, "claim_decision", 6, result=-16),                     # after the window
    ev(111, "uncovered_release", 2, n=1),
    state(112, 6, "CONTINGENT"),
]


def test_event_reductions():
    r = metrics.reduce_events(EVENTS, 1.0, 10.0, 110.0)
    assert (r["claims_decided"], r["claims_rejected"], r["rejected_ratio"]) == (4, 1, 0.25)
    assert (r["holds"], r["hold_cascades"]) == (1, 2)
    assert (r["nonconformance_count"], r["nonconformance_mean_ticks"]) == (3, 4.0)
    assert r["contingent_count"] == 3
    assert (r["time_to_clear_mean_ticks"], r["time_to_clear_max_ticks"], r["not_cleared"]) == (25.0, 30, 1)
    assert r["uncovered_releases"] == 1


def test_event_window_is_in_seconds_not_ticks():
    r = metrics.reduce_events(EVENTS, 2.0, 10.0, 30.0)            # ticks 5 .. 14
    assert (r["claims_decided"], r["claims_rejected"]) == (5, 2)


def test_jsonl_file_gives_the_same_result(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in EVENTS))
    grid = grid_of(CFG)
    evaluator = Evaluator(CFG, grid, np.zeros(grid.shape, dtype=bool))
    from_list = evaluator.finalize(EVENTS, [], [], {})["metrics"]
    assert evaluator.finalize(path, [], [], {})["metrics"] == from_list
    assert evaluator.finalize(str(path), [], [], {})["metrics"] == from_list
    assert from_list["hold_cascades"] == 2 and from_list["not_cleared"] == 1


def row(tick, wall, queue=0, intervals=0, claims=0):
    return {"tick": tick, "tick_wall_s": wall, "queue_len": queue, "intervals": intervals, "actors": 1,
            "claims": claims, "tracks": 0}


def test_kernel_timing_and_table_statistics_from_the_measured_rows():
    grid = grid_of(CFG)
    evaluator = Evaluator(CFG, grid, np.zeros(grid.shape, dtype=bool))
    rows = [row(1, 9.0, queue=99, intervals=10**6)]                             # warm-up: ignored
    rows += [row(10 + i, 0.010 * (i + 1), queue=i, intervals=100 * i, claims=i) for i in range(4)]
    rows += [row(20, 1.0), row(21, 1.5)]                                        # only the second overruns
    out = evaluator.finalize([], rows, [1e-6 * k for k in range(1, 102)],
                             {"wall_s": 4.0, "sim_s": 10.0, "world_s": 1.0, "eval_s": 0.5,
                              "actors_s": 2.0, "kernel_s": 0.25})
    w, m = out["wall"], out["metrics"]
    assert w["tick_ms_median"] == pytest.approx(35.0)
    assert w["tick_ms_max"] == pytest.approx(1500.0)
    assert w["tick_ms_p99"] == pytest.approx(1475.0)
    assert w["tick_overruns"] == 1
    assert (w["decision_us_median"], w["decision_us_p99"]) == (pytest.approx(51.0), pytest.approx(100.0))
    assert (w["rtf"], w["wall_s"], w["kernel_s"]) == (2.5, 4.0, 0.25)
    assert (m["peak_intervals"], m["peak_claims"], m["peak_actors"], m["peak_tracks"]) == (300, 3, 1, 0)
    assert (m["queue_len_mean"], m["queue_len_max"]) == (1.0, 3)


def test_decision_times_are_cut_to_the_measured_window():
    """Tick statistics cover the measured window only (E3); so must the claim decision times."""
    rows = [{"tick": t, "decided": n} for t, n in ((1, 2), (2, 0), (3, 3), (4, 1), (5, 2))]
    times = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]          # ticks 1,1 | 3,3,3 | 4 | 5,5
    assert metrics.decisions_in_window(times, rows, rows[2:4]) == [0.3, 0.4, 0.5, 0.6]
    assert metrics.decisions_in_window(times, rows, rows[1:2]) == []
    assert metrics.decisions_in_window(times, rows, rows) == times
    # counts that do not add up (a partial timeline): nothing is cut
    assert metrics.decisions_in_window(times[:5], rows, rows[2:4]) == times[:5]
    assert metrics.decisions_in_window(times, rows, []) == times
