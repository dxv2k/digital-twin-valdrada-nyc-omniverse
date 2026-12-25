"""Kernel micro-benchmarks at s10k size (plain script, not collected by pytest).

    uv run python tests/spatialos/bench_kernel.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from spatialos.config import grid_of, kernel_params, load_config  # noqa: E402
from spatialos.kernel import calls as C  # noqa: E402
from spatialos.kernel.kernel import Kernel  # noqa: E402
from spatialos.kernel.space_table import DictSpaceTable  # noqa: E402

CFG = load_config("s10k")
GRID, PARAMS = grid_of(CFG), kernel_params(CFG)
N_ACTORS, N_DETECTIONS, N_INTERVALS, N_VOLUMES = 10_000, 30_000, 1_000_000, 1_600
clock = time.perf_counter


def ms(xs) -> str:
    return f"median {np.median(xs) * 1e3:.2f} ms, max {np.max(xs) * 1e3:.2f} ms"


def bench_calls_and_tick(with_claims: bool) -> None:
    rng = np.random.default_rng(0)
    k = Kernel(GRID, None, PARAMS)
    ids = [k.syscall(0, C.SYS_CONNECT, k.init_credentials)[0] for _ in range(N_ACTORS)]
    pos = rng.random((N_ACTORS, 3)) * (9000, 9000, 60) + (500, 500, 40)
    vel = np.concatenate([rng.normal(0, 8, (N_ACTORS, 2)), np.zeros((N_ACTORS, 1))], axis=1)
    if with_claims:                                  # everyone conforms: the full conformance path runs
        for a, (x, y, z) in zip(ids, pos.tolist()):
            ix, iy, iz = GRID.voxel_of(x, y, z)
            k.syscall(a, C.SYS_CLAIM, [(ix, iy, iz, 0, 3600)], 0)
        vel[:] = 0
        while k.tick()["queue_len"]:
            pass
    ticks, t_report, t_time, t_read = [], [], [], []
    for _ in range(20):
        pos += vel
        payloads = [(*p, *v, k.now) for p, v in zip(pos.tolist(), vel.tolist())]
        det = pos[np.repeat(np.arange(N_ACTORS), N_DETECTIONS // N_ACTORS)]
        k.push_detections(det + rng.normal(0, 2, det.shape))
        sc = k.syscall
        t = clock()
        for a, p in zip(ids, payloads):
            sc(a, C.SYS_REPORT, C.REPORT_SELF, p)
        t_report.append((clock() - t) / N_ACTORS)
        t = clock()
        for a in ids:
            sc(a, C.SYS_TIME)
        t_time.append((clock() - t) / N_ACTORS)
        t = clock()
        k.tick()
        ticks.append(clock() - t)
        boxes = [(x - 100, y - 100, 0.0, x + 100, y + 100, 120.0) for x, y, _ in pos[:2000].tolist()]
        sc(ids[0], C.SYS_READ, C.NAME_TRACKS, boxes[0])          # builds the index
        t = clock()
        for a, b in zip(ids, boxes):
            sc(a, C.SYS_READ, C.NAME_TRACKS, b)
        t_read.append((clock() - t) / len(boxes))
    print(f"report(SELF): {np.median(t_report) * 1e6:.2f} us   time(): {np.median(t_time) * 1e6:.2f} us   "
          f"read(tracks, 200 m box): {np.median(t_read) * 1e6:.2f} us")
    print(f"tick, {N_ACTORS} reports + {N_DETECTIONS} detections, "
          f"{'one claim each' if with_claims else 'no claims'}: {ms(ticks)}")


def bench_decision() -> None:
    rng = np.random.default_rng(1)
    k = Kernel(GRID, None, PARAMS)
    a = k.syscall(0, C.SYS_CONNECT, k.init_credentials)[0]
    vids = np.sort(rng.choice(GRID.n_voxels, N_INTERVALS // 4, replace=False))
    for i in range(4):                               # 250,000 voxels with 4 intervals each
        v = np.empty((len(vids), 5), dtype=np.int32)
        v[:, :3] = GRID.unvids(vids)
        v[:, 3] = 100 + 40 * i
        v[:, 4] = v[:, 3] + 20
        for j in range(0, len(v), 1600):             # ids far above those the kernel gives out here
            k.space.insert(1_000_000 * (i + 1) + j, v[j:j + 1600])
    assert k.space.size() == N_INTERVALS
    near, far = [], []
    for n in range(100):
        route = n % 2 == 0                           # neighbouring voxels, as a route has, or scattered ones
        i = int(rng.integers(0, len(vids) - N_VOLUMES))
        pick = vids[i:i + N_VOLUMES] if route else rng.choice(vids, N_VOLUMES, replace=False)
        v = np.empty((N_VOLUMES, 5), dtype=np.int32)
        v[:, :3] = GRID.unvids(pick)
        v[:, 3], v[:, 4] = 120, 140                  # exactly the gap: accepted, bisection on every voxel
        cd = k.syscall(a, C.SYS_CLAIM, v)[0]
        s = k._decide()
        assert s == (1, 1)
        (near if route else far).append(k.decision_times[-1])
        k.syscall(a, C.SYS_RELEASE, cd)
    print(f"deciding a {N_VOLUMES}-volume claim against {N_INTERVALS} intervals: "
          f"neighbouring voxels {ms(near)}; scattered voxels {ms(far)}")


def bench_contingency() -> None:
    k = Kernel(GRID, None, PARAMS)
    a = k.syscall(0, C.SYS_CONNECT, k.init_credentials)[0]
    k.syscall(a, C.SYS_REPORT, C.REPORT_SELF, (5000.0, 5000.0, 45.0, 0.0, 0.0, 0.0, 0))
    k.syscall(a, C.SYS_CLAIM, [(250, 250, 4, 0, 100)])
    ticks = []
    for _ in range(60):
        t = clock()
        s = k.tick()
        ticks.append(clock() - t)
    print(f"tick with one contingency volume of {s['intervals']} voxels at the cap: {ms(ticks[-30:])}; "
          f"while it grows: max {max(ticks[:30]) * 1e3:.2f} ms")


def bench_expire() -> None:
    sp = DictSpaceTable(GRID, None, PARAMS.max_conflicts_reported)
    idx = GRID.unvids(np.arange(N_INTERVALS))
    v = np.empty((N_INTERVALS, 5), dtype=np.int32)
    v[:, :3] = idx
    v[:, 3] = 0
    v[:, 4] = 1000 + np.arange(N_INTERVALS) % 1000
    sp.insert(1, v)
    t = clock()
    sp.expire(999)
    t0 = clock() - t
    t = clock()
    sp.expire(1000)
    print(f"expire with {N_INTERVALS} intervals: nothing due {t0 * 1e3:.3f} ms, 1000 due {(clock() - t) * 1e3:.3f} ms")


if __name__ == "__main__":
    bench_calls_and_tick(False)
    bench_calls_and_tick(True)
    bench_decision()
    bench_contingency()
    bench_expire()
