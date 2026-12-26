"""The report, from a fake runs directory written to the DESIGN.md 7/8 schemas."""
import json
import struct

import pytest

from spatialos.report import main

COLUMNS = ("tick,airborne,actors_alive,tick_wall_s,world_wall_s,eval_wall_s,actors_wall_s,"
           "decided,accepted,rejected,queue_len,intervals,actors,claims,tracks,unknown_tracks")
AIRBORNE = {"s_small": 50, "s1k": 1000, "s10k": 10000}
INTRUSIONS = {"A": 400.0, "B": 200.0, "C": 90.0, "D": 4.0, "E": 0.0}


def write_run(root, scenario, condition, seed, faults="none", **over):
    name = "_".join([scenario, condition, *([faults] if faults != "none" else []), str(seed)])
    d = root / name
    d.mkdir(parents=True)
    claims = condition in "DE"
    airborne = AIRBORNE[scenario]
    hours = airborne * 0.5
    rate = INTRUSIONS[condition] * (1 + 0.2 * (seed - 2))     # seeds 1..3 average to INTRUSIONS
    metrics = {
        "flights_spawned": airborne * 6, "flight_hours": hours, "intrusions": round(rate * hours / 1000),
        "intrusions_per_1000fh": rate, "collisions_pair": seed - 1, "collisions_static": 0,
        "collisions": seed - 1, "intrusions_rogue": 0, "collisions_rogue": 0,
        "delay_mean_s": 10.0 * seed, "delay_p95_s": 30.0 * seed,
        "ground_delay_mean_s": 2.0, "completed_per_hour": airborne * 12,
        "rejected_ratio": 0.125 if claims else None, "hold_cascades": 0,
        "nonconformance_count": 0, "nonconformance_mean_ticks": None, "contingent_count": 0,
        "time_to_clear_mean_ticks": None, "time_to_clear_max_ticks": None, "not_cleared": 0,
        "uncovered_releases": 0, "mean_airborne": airborne, "peak_intervals": 1000 * seed,
        "peak_actors": airborne, "peak_claims": airborne, "peak_tracks": airborne,
        "queue_len_mean": 0.5, "queue_len_max": 10 * seed,
    }
    metrics.update(over)
    wall = {"tick_ms_median": 1.5 * seed, "tick_ms_p99": 4.0, "tick_ms_max": 100.0 * seed, "tick_overruns": 0,
            "decision_us_median": 12.0 if claims else None, "decision_us_p99": 40.0 if claims else None,
            "rtf": 12345.0 / airborne}
    (d / "metrics.json").write_text(json.dumps(
        {"scenario": scenario, "condition": condition, "seed": seed, "scheduler": "counter", "faults": faults,
         "metrics": metrics, "wall": wall}))
    rows = [COLUMNS]
    for tick in range(1, 41):
        n = airborne * min(tick, 20) // 20
        rows.append(f"{tick},{n},{n},{(0.2 + n * 2e-2 * seed) / 1000},0.01,0.01,0.01,1,1,0,0,10,{n},{n},{n},0")
    (d / "timeline.csv").write_text("\n".join(rows) + "\n")
    return d


def fake_runs(root):
    for scenario in ("s10k", "s_small", "s1k"):         # written out of order on purpose
        for condition in "EDCBA":
            for seed in (1, 2, 3):
                write_run(root, scenario, condition, seed)
    for fault, extra in (("lost_link", {"contingent_count": 7, "time_to_clear_mean_ticks": 42.0,
                                        "time_to_clear_max_ticks": 130, "uncovered_releases": 2}),
                         ("lost_link_autoland", {"contingent_count": 6, "time_to_clear_mean_ticks": 90.0}),
                         ("drift", {"nonconformance_count": 30}),
                         ("rogue", {"collisions_rogue": 1, "hold_cascades": 5})):
        for seed in (1, 2):
            d = write_run(root, "s1k", "E", seed, faults=fault, **extra)
            if fault == "lost_link_autoland":
                (d / "config.yaml").write_text("faults: {lost_link: {autoland_after_s: 60}}\n")


def cells(line):
    return [c.strip() for c in line.strip("|").split("|")]


def section(md, title):
    """The table of a section as a list of dicts keyed by column title."""
    body = md.split(f"## {title}\n")[1].split("\n## ")[0]
    lines = [line for line in body.splitlines() if line.startswith("|")]
    header = cells(lines[0])
    return [dict(zip(header, cells(line), strict=True)) for line in lines[2:]]


def png_size(path):
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24]), len(data)


def report(root, capsys, *args):
    assert main([str(root), *args]) == 0
    return capsys.readouterr().out


def test_results_and_kernel_tables_average_seeds_in_scenario_and_condition_order(tmp_path, capsys):
    fake_runs(tmp_path)
    md = report(tmp_path, capsys, "--image-prefix", "img")
    rows = section(md, "Results")
    assert [(r["Scenario"], r["Condition"]) for r in rows] == \
        [(s, c) for s in ("s_small", "s1k", "s10k") for c in "ABCDE"]
    assert all(r["n"] == "3" for r in rows)
    by = {(r["Scenario"], r["Condition"]): r for r in rows}
    a, e = by["s10k", "A"], by["s10k", "E"]
    assert a["Intrusions /1,000 fh"] == "400.00" and e["Intrusions /1,000 fh"] == "0.00"
    assert a["Intrusions"] == "2,000"                 # (1600, 2000, 2400)
    assert a["Collisions pair"] == "1" and a["Delay mean (s)"] == "20.0" and a["Delay p95 (s)"] == "60.0"
    assert a["Completed /h"] == "120,000" and a["Flight-hours"] == "5,000.0"
    assert a["Rejected ratio"] == "–" and e["Rejected ratio"] == "12.5 %"
    assert a["Non-conf. mean (ticks to recovery or contingency)"] == "–" and a["Time to clear mean (ticks)"] == "–"

    kernel = {(r["Scenario"], r["Condition"]): r for r in section(md, "Kernel")}
    assert list(kernel) == list(by)
    k = kernel["s1k", "D"]
    assert k["Tick median (ms)"] == "3.00" and k["Tick max (ms)"] == "300.00"      # mean, then largest of seeds
    assert k["Queue max"] == "30" and k["Peak intervals"] == "3,000"
    assert k["Decision p99 (µs)"] == "40.0" and kernel["s1k", "B"]["Decision p99 (µs)"] == "–"
    assert "(img/intrusions_vs_condition.png)" in md and "(img/tick_time_vs_airborne.png)" in md


def test_fault_runs_get_their_own_table_and_stay_out_of_the_results(tmp_path, capsys):
    fake_runs(tmp_path)
    md = report(tmp_path, capsys)
    faults = section(md, "Faults")
    assert [(r["Fault"], r["Scenario"], r["Condition"], r["n"]) for r in faults] == \
        [(f, "s1k", "E", "2") for f in ("lost_link", "lost_link + autoland 60 s (not in spec)", "drift", "rogue")]
    lost, autoland, drift, rogue = faults
    assert autoland["Contingent"] == "6" and autoland["Time to clear mean (ticks)"] == "90.0"
    assert lost["Contingent"] == "7" and lost["Time to clear mean (ticks)"] == "42.0"
    assert lost["Time to clear max (ticks)"] == "130" and lost["Uncovered releases"] == "2"
    assert drift["Time to clear mean (ticks)"] == "–" and drift["Not cleared"] == "0"
    assert rogue["Rogue collisions"] == "1" and rogue["Hold cascades"] == "5"
    assert rogue["Collisions pair"] == "0.5" and rogue["Collisions static"] == "0"     # seeds with 0 and 1
    e = [r for r in section(md, "Results") if (r["Scenario"], r["Condition"]) == ("s1k", "E")]
    assert [r["n"] for r in e] == ["3"]


def test_plots_are_written_where_asked_and_linked(tmp_path, capsys, monkeypatch):
    runs = tmp_path / "runs"
    fake_runs(runs)
    monkeypatch.chdir(tmp_path)
    md = report(runs, capsys)
    for name in ("intrusions_vs_condition.png", "tick_time_vs_airborne.png"):
        assert f"](runs/{name})" in md
        (width, height), size = png_size(runs / name)
        assert (width, height) == (1200, 700) and size > 15_000
    md = report(runs, capsys, "--plots-dir", "plots")
    assert "](plots/tick_time_vs_airborne.png)" in md and (tmp_path / "plots" / "tick_time_vs_airborne.png").exists()
    assert report(runs, capsys, "--plots-dir", "plots") == md          # same inputs, same report


def test_unreadable_runs_are_listed_not_fatal(tmp_path, capsys):
    write_run(tmp_path, "s_small", "D", 1)
    (write_run(tmp_path, "s_small", "D", 2) / "metrics.json").write_text('{"scenario": "s_sm')
    (write_run(tmp_path, "s_small", "D", 3) / "metrics.json").unlink()
    (tmp_path / ".slices").mkdir()
    md = report(tmp_path, capsys)
    assert "- Missing runs (no readable metrics.json): s_small_D_2, s_small_D_3\n" in md
    assert [r["n"] for r in section(md, "Results")] == ["1"]
    assert section(md, "Results")[0]["Delay mean (s)"] == "10.0"
    assert "No fault runs." in md


@pytest.mark.parametrize("content", ["", "tick,airborne\n1,2\n"])
def test_run_without_usable_timeline_still_reports(tmp_path, capsys, content):
    (write_run(tmp_path, "s_small", "A", 1) / "timeline.csv").write_text(content)
    md = report(tmp_path, capsys)
    assert len(section(md, "Results")) == 1
    assert (tmp_path / "tick_time_vs_airborne.png").exists()


def test_report_says_how_much_traffic_the_claim_conditions_flew_and_flags_queued_runs(tmp_path, capsys):
    """D and E are measured at lower traffic than A to C; a run that left requests queued is not reproducible."""

    def run(name, condition, airborne, spawned, given_up, queue_max):
        d = tmp_path / name
        d.mkdir()
        metrics = {"mean_airborne": airborne, "flights_spawned": spawned, "flights_rejected": given_up,
                   "queue_len_max": queue_max, "intrusions": 0}
        (d / "metrics.json").write_text(json.dumps({
            "scenario": "s1k", "condition": condition, "seed": 1, "scheduler": "counter", "faults": "none",
            "metrics": metrics, "wall": {}}))

    run("s1k_B_1", "B", 1100.0, 2000, 0, 0)
    run("s1k_D_1", "D", 180.0, 2000, 1500, 3)
    assert main([str(tmp_path)]) == 0
    text = capsys.readouterr().out
    assert "- `s1k` D: 180 drones airborne on average, 75.0 % of the flights given up on the ground; " \
           "without claims (B): 1,100 airborne, none given up." in text
    assert "not reproducible bit for bit): s1k_D_1." in text
