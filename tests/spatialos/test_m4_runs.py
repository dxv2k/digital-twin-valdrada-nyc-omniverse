"""M4 acceptance (spec 12) over whole runs: the fault table of the report, and no collision with a rogue in 20 seeds."""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from spatialos import report, sweep
from spatialos.config import load_config

FAULTS = ("lost_link", "lost_link_autoland", "drift", "rogue")


def test_a_fault_sweep_gives_the_report_one_row_per_fault_kind(tmp_path, capsys):
    out = tmp_path / "runs"
    assert sweep.main([
        "--scenarios", "s_small", "--conditions", "E", "--seeds", "1", "--out", str(out), "--faults", *FAULTS,
        "--fault-rate", "lost_link=10", "drift=20", "rogue=60",
        "--set", "scenario.warmup_s=60", "scenario.measure_s=300", "sweep.autoland_after_s=5",
        "faults.lost_link.coast_s=5",
        "faults.drift.bias_mps=12"]) == 0                 # the default drift never leaves its claim: nothing to clear
    capsys.readouterr()
    assert report.main([str(out)]) == 0
    lines = capsys.readouterr().out.split("## Faults\n")[1].split("\n## ")[0].strip().splitlines()
    header, _, *rows = [[c.strip() for c in line.strip("|").split("|")] for line in lines if line.startswith("|")]
    rows = [dict(zip(header, r, strict=True)) for r in rows]
    assert [r["Fault"] for r in rows] == ["lost_link", "lost_link + autoland 5 s (not in spec)", "drift", "rogue"]
    for row, fault in zip(rows, FAULTS):
        run = json.loads((out / f"s_small_E_{fault}_1" / "metrics.json").read_text())
        assert run["faults"] == fault
        assert int(row["Intrusions"]) == run["metrics"]["intrusions"]
        assert int(row["Hold cascades"]) == run["metrics"]["hold_cascades"]
    lost, autoland, drift, _ = rows
    # as in the spec the drone hovers for ever, so the space of a lost actor is never cleared (claims of other
    # actors that went CONTINGENT around it are resolved by their hold); the landing shows how long it takes
    def lost_claims(fault):
        """Claims of lost actors: (those still held at the end, {reason: count} of those cleared)."""
        made, cleared = set(), {}
        for line in (out / f"s_small_E_{fault}_1" / "events.jsonl").read_text().splitlines():
            e = json.loads(line)
            if e["kind"] == "claim_state" and e["detail"]["to"] == "CONTINGENT" and e["detail"]["reason"] == "actor_lost":
                made.add(e["claim"])
            elif e["kind"] == "claim_state" and e["detail"]["to"] == "CLEARED" and e["claim"] in made:
                cleared[e["claim"]] = e["detail"]["reason"]
        reasons = {r: list(cleared.values()).count(r) for r in set(cleared.values())}
        return made - set(cleared), reasons

    held, reasons = lost_claims("lost_link")
    # the only lost drones whose space is given back are those lost in the ground layer over their pad (K3, K8)
    assert held and set(reasons) <= {"on_pad"}
    assert int(lost["Not cleared"]) > 0                 # those that went CONTINGENT in the measured window
    held, reasons = lost_claims("lost_link_autoland")
    assert set(reasons) - {"on_pad"}                   # cleared by the radar rule once the drone has landed
    assert float(autoland["Time to clear mean (ticks)"]) > 0 and int(autoland["Time to clear max (ticks)"]) > 0
    assert int(drift["Contingent"]) > 0 and float(drift["Time to clear mean (ticks)"]) >= 0


@pytest.mark.slow
def test_no_collision_with_a_rogue_in_20_full_runs(tmp_path):
    rate = load_config("s_small").sweep.fault_rates.rogue
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}

    def run(seed):
        out = tmp_path / str(seed)
        subprocess.run([sys.executable, "-m", "spatialos.run", "--scenario", "s_small", "--condition", "E",
                        "--seed", str(seed), "--out", str(out), "--set", f"faults.rogue.rate_per_hour={rate}"],
                       check=True, env=env, capture_output=True)
        return json.loads((out / "metrics.json").read_text())["metrics"]

    with ThreadPoolExecutor(4) as pool:
        runs = dict(zip(range(1, 21), pool.map(run, range(1, 21))))
    assert all(m["flights_completed"] > 0 for m in runs.values())
    assert {seed: m["collisions_rogue"] for seed, m in runs.items() if m["collisions_rogue"]} == {}
