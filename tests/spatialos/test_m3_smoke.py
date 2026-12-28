"""M3 smoke test: every condition runs from the command line and writes the four output files."""
import csv
import json

import pytest
import yaml

from spatialos.config import load_config
from spatialos.run import TIMELINE_COLUMNS, fault_names, main

METRICS = """flights_spawned flights_completed flights_rejected flights_other flight_hours
 intrusions intrusions_per_1000fh collisions_pair collisions_static collisions intrusions_rogue collisions_rogue
 delay_mean_s delay_p95_s ground_delay_mean_s ground_delay_p95_s completed_per_hour
 claims_decided claims_rejected rejected_ratio holds hold_cascades
 nonconformance_count nonconformance_mean_ticks contingent_count
 time_to_clear_mean_ticks time_to_clear_max_ticks not_cleared uncovered_releases
 mean_airborne peak_airborne peak_intervals peak_actors peak_claims peak_tracks
 queue_len_mean queue_len_max cruise_layer_counts end_reasons""".split()
WALL = """tick_ms_median tick_ms_p99 tick_ms_max tick_overruns decision_us_median decision_us_p99
 rtf wall_s world_s eval_s actors_s kernel_s""".split()


@pytest.mark.parametrize("condition", list("ABCDEF"))
def test_condition_runs_and_writes_its_outputs(condition, tmp_path, capsys):
    out = tmp_path / "run"
    assert main(["--scenario", "s_small", "--condition", condition, "--scheduler", "fcfs", "--seed", "2",
                 "--out", str(out), "--ticks", "300",
                 "--set", "scenario.warmup_s=100", "--set", "scenario.measure_s=200"]) == 0
    summary = capsys.readouterr().out.strip().splitlines()
    assert len(summary) == 1 and f"s_small {condition} seed 2" in summary[0]

    result = json.loads((out / "metrics.json").read_text())
    assert {k: result[k] for k in ("scenario", "condition", "seed", "scheduler", "faults")} == {
        "scenario": "s_small", "condition": condition, "seed": 2, "scheduler": "fcfs", "faults": "none"}
    assert set(METRICS) <= set(result["metrics"]) and set(WALL) <= set(result["wall"])
    assert result["metrics"]["flights_completed"] > 0
    assert result["wall"]["rtf"] > 1

    config = yaml.safe_load((out / "config.yaml").read_text())
    assert (config["condition"], config["scenario"]["warmup_s"]) == (condition, 100)
    with open(out / "timeline.csv") as f:
        rows = list(csv.DictReader(f))
    assert tuple(rows[0]) == TIMELINE_COLUMNS
    assert [int(r["tick"]) for r in rows] == list(range(1, 301))

    kinds = {json.loads(line)["kind"] for line in (out / "events.jsonl").read_text().splitlines()}
    assert "actor_connect" in kinds
    assert ("claim_request" in kinds) == (condition in "DE")


@pytest.mark.parametrize("over, name", [
    ({}, "none"),
    ({"lost_link": {"autoland_after_s": 60}}, "none"),
    ({"lost_link": {"rate_per_flight_hour": 1}}, "lost_link"),
    ({"lost_link": {"rate_per_flight_hour": 1, "autoland_after_s": 0}, "rogue": {"rate_per_hour": 1}},
     "lost_link_autoland+rogue"),
])
def test_autoland_is_a_fault_kind_of_its_own(over, name):
    assert fault_names(load_config("s_small", {"faults": over})) == name


def test_profile_and_fault_names(tmp_path):
    out = tmp_path / "run"
    assert main(["--condition", "E", "--ticks", "30", "--out", str(out), "--set", "run.profile=true",
                 "faults.rogue.rate_per_hour=60", "faults.drift.rate_per_flight_hour=1"]) == 0
    assert json.loads((out / "metrics.json").read_text())["faults"] == "drift+rogue"
    text = (out / "profile.txt").read_text()
    assert "cumulative" in text and "internal time" in text and "step_tick" in text
