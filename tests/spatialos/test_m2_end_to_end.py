"""M2 acceptance (spec 12): s_small under condition D, end to end on the real kernel, world and evaluator.

The always-on versions measure 300 s after a 200 s warm-up; the full 600 s + 1,800 s ones are marked slow.
"""
import json

import pytest

from spatialos.config import load_config
from spatialos.kernel.calls import EV_CLAIM_DECISION
from spatialos.run import Sim, main

SHORT = {"scenario": {"warmup_s": 200, "measure_s": 300}}
LENGTHS = [pytest.param(SHORT, id="short"), pytest.param({}, id="full", marks=pytest.mark.slow)]


def run(over, wind, seed=1):
    cfg = load_config("s_small", {**over, "condition": "D", "seed": seed, "world": {"wind_sigma": wind}})
    sim = Sim(cfg)
    return sim, sim.run()


def assert_every_flight_is_accounted_for(sim):
    launched = [f for f in sim.flights if f.t_spawn <= sim.kernel.now]
    assert len(launched) > 50
    for flight in launched:
        record = sim.evaluator._flights[flight.fid]
        if flight.fid in sim.actors:                # still waiting for a claim or in the air
            assert record.end is None and sim.world.has(flight.fid)
        else:
            assert (record.code, record.reason) in {
                (0, "arrived"), (1, "max_ground_delay"), (1, "no_route")}, flight
            assert not sim.world.has(flight.fid)
    assert set(sim.evaluator._flights) == {f.fid for f in launched}


@pytest.mark.parametrize("over", LENGTHS)
def test_no_wind_no_faults_zero_intrusions_and_collisions(over):
    sim, result = run(over, wind=0.0)
    m = result["metrics"]
    assert_every_flight_is_accounted_for(sim)
    assert m["flights_completed"] > 20 and m["mean_airborne"] > 5
    assert (m["intrusions"], m["collisions"]) == (0, 0)
    # nobody left its claim, so nobody had to hold
    assert (m["nonconformance_count"], m["contingent_count"], m["holds"]) == (0, 0, 0)
    assert any(e["kind"] == EV_CLAIM_DECISION and e["detail"]["result"] == 0 for e in sim.kernel.events.records)


@pytest.mark.parametrize("over", LENGTHS)
def test_default_wind_zero_collisions_and_no_intrusions(over):
    sim, result = run(over, wind=0.5)
    m = result["metrics"]
    assert_every_flight_is_accounted_for(sim)
    assert m["flights_completed"] > 20
    assert m["collisions"] == 0
    assert m["intrusions"] == 0            # the 8 m tube leaves 2.4 m for tracking error; see the actor


def test_same_seed_and_config_give_identical_metrics(tmp_path):
    outs = []
    for name in ("a", "b"):
        out = tmp_path / name
        assert main(["--scenario", "s_small", "--condition", "D", "--seed", "3", "--out", str(out),
                     "--set", "scenario.warmup_s=100", "scenario.measure_s=200"]) == 0
        outs.append(json.loads((out / "metrics.json").read_text())["metrics"])
        outs.append([e for e in (out / "events.jsonl").read_text().splitlines()])
    assert outs[0] == outs[2]
    assert outs[1] == outs[3]
    assert outs[0]["flights_completed"] > 0
