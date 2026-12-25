"""The sweep driver, against a fake runner module (spec 10; DESIGN.md 9)."""
import json
from pathlib import Path

import pytest

from spatialos.sweep import main


@pytest.fixture
def fake(tmp_path, monkeypatch):
    active = tmp_path / "active"
    active.mkdir()
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parent))
    monkeypatch.setenv("FAKE_ACTIVE_DIR", str(active))
    out = tmp_path / "runs"

    def sweep(*args):
        return main(["--module", "sweep_fake_runner", "--out", str(out), *args])

    sweep.out = out
    return sweep


def recorded(out, name):
    return json.loads((out / name / "argv.json").read_text())


def options(argv):
    """['--a', 'x', '--set', 'p', 'q'] -> {'--a': ['x'], '--set': ['p', 'q']}"""
    out = {}
    for item in argv:
        if item.startswith("--"):
            key = item
            out[key] = []
        else:
            out[key].append(item)
    return out


def test_run_directories_and_command_lines(fake):
    code = fake("--scenarios", "s_small", "s1k", "--conditions", "D", "--seeds", "1", "2",
                "--scheduler", "fcfs", "--set", "world.wind_sigma=0", "time.substeps=5",
                "--faults", "lost_link", "lost_link_autoland", "rogue", "--fault-rate", "rogue=7.5")
    assert code == 0
    base = [f"{s}_D_{n}" for s in ("s_small", "s1k") for n in (1, 2)]
    faulty = [f"{s}_D_{f}_{n}" for s in ("s_small", "s1k") for f in ("lost_link", "lost_link_autoland", "rogue")
              for n in (1, 2)]
    assert sorted(p.name for p in fake.out.iterdir()) == sorted(base + faulty)

    args = options(recorded(fake.out, "s1k_D_2")["argv"])
    assert args == {"--scenario": ["s1k"], "--condition": ["D"], "--seed": ["2"], "--scheduler": ["fcfs"],
                    "--out": [str(fake.out / "s1k_D_2")], "--set": ["world.wind_sigma=0", "time.substeps=5"]}
    lost = options(recorded(fake.out, "s_small_D_lost_link_1")["argv"])["--set"]
    assert lost == ["world.wind_sigma=0", "time.substeps=5", "faults.lost_link.rate_per_flight_hour=0.1"]
    autoland = options(recorded(fake.out, "s_small_D_lost_link_autoland_1")["argv"])["--set"]
    assert autoland == [*lost, "faults.lost_link.autoland_after_s=60"]
    rogue = options(recorded(fake.out, "s_small_D_rogue_1")["argv"])["--set"]
    assert rogue[-1] == "faults.rogue.rate_per_hour=7.5"
    assert (fake.out / "s1k_D_2" / "run.log").read_text().strip() == "ran s1k_D_2"


def test_autoland_runs_use_the_lost_link_rate_given(fake):
    assert fake("--scenarios", "s_small", "--conditions", "E", "--seeds", "1", "--faults", "lost_link_autoland",
                "--fault-rate", "lost_link=2", "--set", "sweep.autoland_after_s=15") == 0
    argv = options(recorded(fake.out, "s_small_E_lost_link_autoland_1")["argv"])["--set"]
    assert argv[1:] == ["faults.lost_link.rate_per_flight_hour=2.0", "faults.lost_link.autoland_after_s=15"]


def test_at_most_four_runs_at_once_even_when_more_are_asked(fake, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP_S", "0.4")
    assert fake("--scenarios", "s_small", "--conditions", "A", "B", "C", "D", "E", "--seeds", "1", "2",
                "--jobs", "16") == 0
    peaks = [recorded(fake.out, p.name)["active"] for p in fake.out.iterdir()]
    assert len(peaks) == 10
    assert 2 <= max(peaks) <= 4


def test_one_job_runs_serially(fake, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP_S", "0.1")
    assert fake("--scenarios", "s_small", "--conditions", "A", "B", "--seeds", "1", "--jobs", "1") == 0
    assert [recorded(fake.out, f"s_small_{c}_1")["active"] for c in "AB"] == [1, 1]


def test_failed_run_fails_the_sweep_and_is_redone_by_skip_existing(fake, monkeypatch, capsys):
    grid = ("--scenarios", "s_small", "--conditions", "D", "E", "--seeds", "1")
    monkeypatch.setenv("FAKE_FAIL_NAME", "s_small_E_1")
    assert fake(*grid) != 0
    printed = capsys.readouterr().out
    assert "s_small_D_1 exit=0 wall=" in printed and "s_small_E_1 exit=1 wall=" in printed
    assert "boom" in (fake.out / "s_small_E_1" / "run.log").read_text()

    for name in ("s_small_D_1", "s_small_E_1"):
        (fake.out / name / "argv.json").unlink()
    monkeypatch.delenv("FAKE_FAIL_NAME")
    assert fake(*grid, "--skip-existing") == 0
    assert not (fake.out / "s_small_D_1" / "argv.json").exists()      # had metrics.json: not rerun
    assert (fake.out / "s_small_E_1" / "argv.json").exists()
