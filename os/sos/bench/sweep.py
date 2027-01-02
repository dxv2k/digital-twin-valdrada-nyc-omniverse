"""Makes the runs of the UAV benchmark (uav.py), one subprocess each.

    uv run python -m sos.bench.sweep [--experiments main multiplex scale] [--scenarios ...] [--arms ...]
        [--seeds 1 2 3] [--jobs 4] [--skip-existing]

Each run directory gets, besides what sos.run writes, run.log and proc.json: command, exit code, wall time of the
process, peak memory and the load of the host (wall times of a busy host are not those of an idle one).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from sos.bench import uav

MAX_JOBS = 4    # shared host


def done(out: Path, code: str) -> bool:
    """A finished run of this code."""
    try:
        proc = json.loads((out / "proc.json").read_text())
    except OSError:
        return False
    return proc["exit"] == 0 and proc["code"] == code == proc["code_end"]


def execute(job: uav.Job, out: Path, timeout_s: float) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    # a result left by an earlier attempt must not survive a failed rerun
    for name in ("metrics.json", "proc.json", "bench.json", "syscalls.jsonl", "storage.sqlite"):
        (out / name).unlink(missing_ok=True)
    cmd = job.command(sys.executable, out)
    load, code = os.getloadavg()[0], uav.code_hash()
    start = time.perf_counter()
    with open(out / "run.log", "wb") as log:
        # one thread per process: the runs are the parallelism
        env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
        child = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
        while True:
            pid, status, usage = os.wait4(child.pid, os.WNOHANG)
            if pid:
                break
            if time.perf_counter() - start > timeout_s:
                child.kill()
                _, status, usage = os.wait4(child.pid, 0)
                break
            time.sleep(0.5)
        child.returncode = os.waitstatus_to_exitcode(status)
    proc = {"cmd": cmd[1:], "exit": child.returncode, "wall_s": time.perf_counter() - start,
            "max_rss_gb": usage.ru_maxrss / 2**20, "load_start": load, "load_end": os.getloadavg()[0],
            "cpus": os.cpu_count(), "timeout_s": timeout_s,
            "code": code, "code_end": uav.code_hash()}
    (out / "proc.json").write_text(json.dumps(proc, indent=1) + "\n")
    return proc


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m sos.bench.sweep", description=__doc__.partition("\n")[0])
    p.add_argument("--experiments", nargs="+", default=list(uav.EXPERIMENTS), choices=list(uav.EXPERIMENTS))
    p.add_argument("--scenarios", nargs="+")
    p.add_argument("--arms", nargs="+", choices=list(uav.ARMS))
    p.add_argument("--seeds", nargs="+", type=int)
    p.add_argument("--jobs", type=int, default=MAX_JOBS, help=f"runs at once, at most {MAX_JOBS}")
    p.add_argument("--out", type=Path, default=uav.RUNS)
    p.add_argument("--timeout", type=float, default=3.0 * 3600, help="seconds after which a run is stopped")
    p.add_argument("--skip-existing", action="store_true", help="skip runs of the present code that finished")
    args = p.parse_args(argv)

    todo = uav.jobs(args.experiments, args.scenarios, args.arms, args.seeds)
    if args.skip_existing:
        code = uav.code_hash()
        todo = [j for j in todo if not done(args.out / j.name, code)]
    print(f"{len(todo)} runs, code {uav.code_hash()}", flush=True)
    failed = 0
    with ThreadPoolExecutor(max_workers=max(1, min(args.jobs, MAX_JOBS))) as pool:
        futures = {pool.submit(execute, j, args.out / j.name, args.timeout): j for j in todo}
        for i, future in enumerate(as_completed(futures), 1):
            r = future.result()
            failed += r["exit"] != 0
            print(f"[{i}/{len(todo)}] {futures[future].name} exit={r['exit']} wall={r['wall_s']:.0f}s "
                  f"rss={r['max_rss_gb']:.1f}GB load={r['load_end']:.0f}", flush=True)
    if failed:
        print(f"{failed} of {len(todo)} runs failed; see run.log in their directories", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
