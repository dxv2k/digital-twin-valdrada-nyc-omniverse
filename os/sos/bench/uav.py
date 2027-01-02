"""The UAV traffic benchmark: which runs there are (sweep.py makes them, report.py reads them).

A run is a scenario under an arm with a seed, in os/runs/bench/<scenario>_<arm>_<seed>. All arms of one scenario and
seed have the same city, pads and trips; not `fifo1h`: the arrival rate follows from the mean trip duration, which the
height of the cruise layer changes.

    python -m sos.bench.uav --scenario s1k --policy fifo --seed 1 --out DIR [--condition D] [--patient] [--set a.b=c ...]

is `python -m sos.run` with the same arguments (what sweep.py starts), and writes bench.json besides:
"reserve_calls", the reservation calls of all actors, and "flights", one row [fid, spawn, depart, end, reason] per
trip (times in seconds, null: did not happen), so that the report has the wait of every trip, in every arm.

--patient (arm D600): the PoC actor asks at most 8 times with doubling delays, the last one 320 s after the first
departure, so a refused trip is given up within seconds of its first request. The patient actor asks again for the
earliest departure after every refusal, until `actor.max_ground_delay` (600 s, as long as the OS keeps a request)
after the first one.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
from typing import NamedTuple

from spatialos.actors.delivery import DeliveryActor
from spatialos.lib.libspace import LibSpace

from sos.run import make_run

OS_DIR = Path(__file__).resolve().parents[2]
RUNS = OS_DIR / "runs" / "final"
REPORTS = OS_DIR / "reports"


class Arm(NamedTuple):
    label: str                          # as in the tables
    policy: str                         # sos.run --policy
    condition: str | None = None        # sos.run --condition
    overrides: tuple[str, ...] = ()
    patient: bool = False               # the reject-and-retry actor with the patience of the OS


ARMS = {
    "B": Arm("without OS: no reservations (B)", "none"),
    "D": Arm("today's PoC: reject, 8 retries (D)", "none", "D"),
    "D600": Arm("without OS: reject and retry for 600 s (D-600)", "none", "D", patient=True),
    "fifo": Arm("OS fifo", "fifo"),
    "counter": Arm("OS counter", "counter"),
    "rr": Arm("OS rr", "rr"),
    "rr_slice": Arm("OS rr_slice", "rr_slice"),
    # multiplexing ablation: everybody cruises on the one layer no synthetic building reaches (z 100-110 m)
    "fifo1h": Arm("OS fifo, one height", "fifo", overrides=("grid.cruise_layers=[10]",)),
    # up to two UAVs of different vendors may cross a cell together in level flight
    "shared": Arm("OS fifo, shared cells", "fifo", overrides=("os.shared_cells.enabled=true",)),
}


def available(arm: str) -> bool:
    """rr_slice is a policy of its own module (os/DESIGN.md 5.5)."""
    return arm != "rr_slice" or importlib.util.find_spec("sos.policies_slice") is not None


class Experiment(NamedTuple):
    scenarios: tuple[str, ...]
    arms: tuple[str, ...]
    seeds: tuple[int, ...]
    overrides: tuple[str, ...] = ()


SCALE = (250, 500, 1000, 2000, 5000, 10000)

EXPERIMENTS = {
    # RQ1 and RQ2: the same runs
    "main": Experiment(("s_small", "s1k", "nyc_s1k_high"), ("B", "D", "D600", "fifo", "counter", "rr", "rr_slice"),
                       (1, 2, 3)),
    # RQ2 multiplexing; "heights by direction" is the fifo run of "main"
    "multiplex": Experiment(("s_small", "s1k"), ("fifo1h", "shared"), (1, 2, 3)),
    # RQ3: one area (10 x 10 km, 2,500 pads), traffic grows; a shorter measured window than spec 9.4
    "scale": Experiment(tuple(f"scale_{n}" for n in SCALE), ("D600", "fifo"), (1,), ("scenario.measure_s=600",)),
    # the city with the spec's altitude layers: most trips have no way around the buildings; reported in a note only
    "nyc_low": Experiment(("nyc_s1k",), ("D600", "fifo"), (1,)),
}


def code_hash() -> str:
    """Of every file a run's behaviour and speed come from: runs of one report must agree on it."""
    root = OS_DIR.parent
    files = sorted(f for pattern in ("os/sos/*.py", "os/sos/managers/[!b]*.py", "os/sos/sdk/*.py", "os/sos/adapters/libspace.py",
                                     "os/sos/bench/uav.py", "os/configs/*.yaml", "spatialos/**/*.py", "configs/*.yaml")
                   for f in root.glob(pattern))
    h = hashlib.sha256()
    for f in files:
        h.update(f"{f.relative_to(root)}\0".encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


class Job(NamedTuple):
    scenario: str
    arm: str
    seed: int
    overrides: tuple[str, ...]

    @property
    def name(self) -> str:
        return f"{self.scenario}_{self.arm}_{self.seed}"

    def command(self, python: str, out: Path) -> list[str]:
        arm = ARMS[self.arm]
        cmd = [python, "-m", "sos.bench.uav", "--scenario", self.scenario, "--policy", arm.policy, "--seed", str(self.seed),
               "--out", str(out)]
        if arm.condition:
            cmd += ["--condition", arm.condition]
        if arm.patient:
            cmd.append("--patient")
        over = (*self.overrides, *arm.overrides)
        if over:
            cmd += ["--set", *over]
        return cmd


def jobs(experiments, scenarios=None, arms=None, seeds=None) -> list[Job]:
    """The runs of the named experiments, narrowed to `scenarios`, `arms` and `seeds` if given; small ones first."""
    out = [Job(scenario, arm, seed, exp.overrides)
           for exp in (EXPERIMENTS[e] for e in experiments)
           for seed in (seeds or exp.seeds)
           for scenario in exp.scenarios if not scenarios or scenario in scenarios
           for arm in exp.arms if (not arms or arm in arms) and available(arm)]
    order = {"s_small": 0, "s1k": 1000, "nyc_s1k_high": 1001, "nyc_s1k": 1002,
             **{f"scale_{n}": n for n in SCALE}}
    return sorted(out, key=lambda j: (order[j.scenario], j.seed))


def _ask_again(self) -> None:
    """DeliveryActor._ask_later of the patient actor: the earliest departure again, not the next delay of a schedule."""
    depart = self.now + 1 + self.t_buf
    if depart - self.first_depart > self.max_ground_delay:
        self._finish(1, "max_ground_delay")             # 1: EXIT_GAVE_UP
        return
    self._ask_on_ground(self.base.shifted(depart - self.base.t_depart, self.now))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m sos.bench.uav")
    p.add_argument("--scenario", required=True)
    p.add_argument("--policy", required=True)
    p.add_argument("--condition")
    p.add_argument("--patient", action="store_true")
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--set", nargs="+", action="extend", default=[], metavar="A.B=C")
    args = p.parse_args(argv)
    if args.patient:
        DeliveryActor._ask_later = _ask_again
    calls, claim = [0], LibSpace.claim

    def counted(self, *a, **kw):
        calls[0] += 1
        return claim(self, *a, **kw)

    LibSpace.claim = counted
    run = make_run(args.scenario, args.policy, args.seed, args.condition, args.out, args.set)
    run.run()
    flights = [[fid, f.spawn, f.depart, f.end, f.reason] for fid, f in run.evaluator._flights.items()]
    (args.out / "bench.json").write_text(
        json.dumps({"reserve_calls": calls[0], "flights": flights}, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
