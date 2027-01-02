"""Run a grid of scenario x condition x seed (x fault) runs, one subprocess each (spec 10; DESIGN.md 9).

    python -m spatialos.sweep --scenarios s1k s10k --conditions A B C D E --seeds 1 2 3 [--out runs] [--jobs 4]
        [--faults lost_link lost_link_autoland drift rogue] [--fault-rate drift=0.5] [--set a.b=c ...]
        [--skip-existing]

Run directory <out>/<scenario>_<condition>_<seed>; fault runs <out>/<scenario>_<condition>_<fault>_<seed>.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from spatialos.config import load_config

MAX_JOBS = 4    # shared host

# config key that switches each fault on (spec 9.3)
FAULT_RATE_KEYS = {
    "lost_link": "faults.lost_link.rate_per_flight_hour",
    "drift": "faults.drift.rate_per_flight_hour",
    "rogue": "faults.rogue.rate_per_hour",
}
# Lost link as in the spec, but the hovering drone lands by itself after sweep.autoland_after_s: not in the spec.
AUTOLAND = "lost_link_autoland"
FAULT_KINDS = ("lost_link", AUTOLAND, "drift", "rogue")


def _fault_rate(item: str) -> tuple[str, float]:
    kind, sep, value = item.partition("=")
    if not sep or kind not in FAULT_RATE_KEYS:
        raise argparse.ArgumentTypeError(f"expected <{'|'.join(FAULT_RATE_KEYS)}>=<rate>, got {item!r}")
    return kind, float(value)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m spatialos.sweep", description=__doc__.partition("\n")[0])
    p.add_argument("--scenarios", nargs="+", required=True)
    p.add_argument("--conditions", nargs="+", required=True, choices=list("ABCDEF"))
    p.add_argument("--seeds", nargs="+", type=int, required=True)
    p.add_argument("--scheduler", choices=["counter", "fcfs"])
    p.add_argument("--out", default="runs", type=Path)
    p.add_argument("--jobs", type=int, default=MAX_JOBS, help=f"runs at once, at most {MAX_JOBS}")
    p.add_argument("--faults", nargs="+", default=[], choices=FAULT_KINDS,
                   help="also do one set of runs per fault kind")
    p.add_argument("--fault-rate", nargs="+", action="extend", default=[], type=_fault_rate, metavar="KIND=RATE",
                   help="rate of a fault in its runs (default: sweep.fault_rates of the config); "
                        f"{AUTOLAND} uses that of lost_link")
    p.add_argument("--set", nargs="+", action="extend", default=[], metavar="A.B=C",
                   help="config override passed to every run")
    p.add_argument("--skip-existing", action="store_true", help="skip runs that already have metrics.json")
    p.add_argument("--module", default="spatialos.run", help="runner module")
    return p


def plan_runs(args) -> list[tuple[Path, list[str]]]:
    """[(run directory, command line)] for every run of the sweep, skipped ones included."""
    sweep = load_config(overrides=args.set).sweep
    rates = {**sweep.fault_rates, **dict(args.fault_rate)}
    fault_overrides = {kind: [f"{key}={rates[kind]}"] for kind, key in FAULT_RATE_KEYS.items()}
    fault_overrides[AUTOLAND] = [*fault_overrides["lost_link"],
                                 f"faults.lost_link.autoland_after_s={sweep.autoland_after_s}"]
    runs: dict[Path, list[str]] = {}
    for fault in [None, *args.faults]:
        for scenario in args.scenarios:
            for condition in args.conditions:
                for seed in args.seeds:
                    parts = [Path(scenario).stem, condition, *([fault] if fault else []), str(seed)]
                    out = args.out / "_".join(parts)
                    cmd = [sys.executable, "-m", args.module, "--scenario", scenario, "--condition", condition,
                           "--seed", str(seed), "--out", str(out)]
                    if args.scheduler:
                        cmd += ["--scheduler", args.scheduler]
                    overrides = [*args.set, *(fault_overrides[fault] if fault else [])]
                    if overrides:
                        cmd += ["--set", *overrides]
                    runs[out] = cmd
    return list(runs.items())


def _execute(out: Path, cmd: list[str]) -> tuple[int, float]:
    out.mkdir(parents=True, exist_ok=True)
    # a result left by an earlier attempt must not survive a failed rerun
    (out / "metrics.json").unlink(missing_ok=True)
    start = time.perf_counter()
    with open(out / "run.log", "wb") as log:
        code = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode
    return code, time.perf_counter() - start


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    todo = []
    for out, cmd in plan_runs(args):
        if args.skip_existing and (out / "metrics.json").exists():
            print(f"{out.name} skipped (metrics.json exists)", flush=True)
        else:
            todo.append((out, cmd))
    failed = 0
    with ThreadPoolExecutor(max_workers=max(1, min(args.jobs, MAX_JOBS))) as pool:
        futures = {pool.submit(_execute, out, cmd): out for out, cmd in todo}
        for future in as_completed(futures):
            code, wall = future.result()
            failed += code != 0
            print(f"{futures[future].name} exit={code} wall={wall:.1f}s", flush=True)
    if failed:
        print(f"{failed} of {len(todo)} runs failed; see run.log in their directories", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
