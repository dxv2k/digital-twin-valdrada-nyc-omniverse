"""Re-runs stored sweep runs and records what the metrics files leave out: positions and claimed volumes.

    uv run python -m tools.demo_video.trace --runs runs/main --out out/demo/trace s_small_B_1 s_small_D_1 ...

Each run is repeated from its own stored `config.yaml`. The recorder only reads: it wraps the evaluator's
`sample` (true positions, every 0.1 s) and looks at the kernel's tables after each tick. The re-run must give
the stored `metrics` and the stored `events.jsonl` byte for byte, otherwise this program fails.

`<out>/<run>/trace.npz`:
  static, pads              the city
  off, ids, pos             drones of substep k (time k * 0.1 s): rows off[k]:off[k + 1]
  intrusions, collisions    episodes (fid, fid, first substep, first substep outside)
  flights, reasons          fid, spawn, depart, arrive, end [s], exit code, origin and destination pad
  claims                    tick, claim id, fid (0 = kernel), ClaimState, flags, first and last row of `volumes`
  volumes                   ix, iy, iz, t0, t1 as they are in the space table after that tick
  contingency               tick, fid, x, y, radius
  actor_of                  tick connected, actor id, fid
  faults                    tick, fid of every lost link
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from spatialos.config import load_config
from spatialos.eval.evaluator import _pair_keys, close_pairs
from spatialos.kernel.calls import ClaimState
from spatialos.run import Sim


class Episodes:
    """Open pairs and the finished (low id, high id, first step, end step) rows."""

    def __init__(self) -> None:
        self.open: dict[int, int] = {}
        self.rows: list[tuple[int, int, int, int]] = []

    def update(self, step: int, keys: np.ndarray) -> None:
        inside = set(keys.tolist())
        for key in [k for k in self.open if k not in inside]:
            self.rows.append((key >> 32, key & 0xFFFFFFFF, self.open.pop(key), step))
        for key in inside:
            self.open.setdefault(key, step)

    def finish(self, step: int) -> np.ndarray:
        self.update(step, np.empty(0, dtype=np.int64))
        return np.array(sorted(self.rows, key=lambda r: r[2]), dtype=np.int64).reshape(-1, 4)


class Recorder:
    def __init__(self, sim: Sim, first_tick: int, last_tick: int) -> None:
        self.sim = sim
        self.window = (first_tick, last_tick)      # claims are kept for these ticks
        self.ids, self.pos, self.count = [], [], [0]
        self.intrusions, self.collisions = Episodes(), Episodes()
        self.claims, self.volumes, self.n_volumes = [], [], 0
        self.contingency, self.actor_of = [], []
        self.fid_of: dict[int, int] = {}
        sep = sim.cfg["separation"]
        self.sep = float(sep["d_h_m"]), float(sep["d_v_m"]), float(sep["collision_m"])
        self.ground = float(sep["ground_exclusion_m"])
        self.evaluate = sim.evaluator.sample
        sim.evaluator.sample = self.sample

    def sample(self, t_s, ids, positions, velocities) -> None:
        self.evaluate(t_s, ids, positions, velocities)
        self.ids.append(ids.astype(np.int32))
        self.pos.append(positions.astype(np.float32))
        self.count.append(len(ids))
        up = positions[:, 2] >= self.ground
        intr, coll = close_pairs(positions[up], *self.sep)
        step = len(self.ids)
        self.intrusions.update(step, _pair_keys(ids[up], intr))
        self.collisions.update(step, _pair_keys(ids[up], coll))

    def after_tick(self) -> None:
        kernel = self.sim.kernel
        now = kernel.now
        for fid, actor in self.sim.actors.items():
            if self.fid_of.get(actor.lib.id) != fid:
                self.fid_of[actor.lib.id] = fid
                self.actor_of.append((now, actor.lib.id, fid))
        if not self.window[0] <= now <= self.window[1]:
            return
        for c in kernel.claims.by_id.values():
            if c.state is ClaimState.REQUESTED:
                continue
            v = kernel.space.volumes_of(c.id)
            fid = 0 if c.owner is kernel.kernel_owner else self.fid_of.get(c.owner.id, 0)
            self.claims.append((now, c.id, fid, int(c.state), c.flags, self.n_volumes, self.n_volumes + len(v)))
            self.volumes.append(v.astype(np.int16))
            self.n_volumes += len(v)
        for g in kernel.contingencies.values():
            if g.key is not None:
                self.contingency.append((now, self.fid_of.get(g.actor.id, 0), *g.key))

    def save(self, path: Path) -> None:
        sim, ev = self.sim, self.sim.evaluator
        nan = float("nan")
        flights, reasons = [], []
        for f in sim.flights:
            r = ev._flights.get(f.fid)
            if r is not None:
                flights.append([f.fid] + [nan if v is None else float(v) for v in
                                          (r.spawn, r.depart, r.arrive, r.end, r.code)] + [f.origin_pad, f.dest_pad])
                reasons.append(r.reason or "")
        end = len(self.ids) + 1
        np.savez_compressed(
            path, static=sim.static, pads=sim.pads, off=np.cumsum([0] + self.count),     # off[0]:off[1] is t = 0: empty
            ids=np.concatenate(self.ids), pos=np.concatenate(self.pos),
            intrusions=self.intrusions.finish(end), collisions=self.collisions.finish(end),
            flights=np.array(flights), reasons=np.array(reasons),
            claims=np.array(self.claims, dtype=np.int64).reshape(-1, 7),
            volumes=np.concatenate(self.volumes) if self.volumes else np.empty((0, 5), np.int16),
            contingency=np.array(self.contingency).reshape(-1, 5),
            actor_of=np.array(self.actor_of, dtype=np.int32).reshape(-1, 3),
            faults=np.array([(t, fid) for t, kind, fid in sim.faults.events if kind == "lost_link"],
                            dtype=np.int32).reshape(-1, 2))


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def record(stored: Path, out: Path, first_tick: int, last_tick: int) -> dict:
    """Repeats the run, checks it against the stored one, writes trace.npz. Returns the comparison."""
    sim = Sim(load_config(stored / "config.yaml"), out)
    rec = Recorder(sim, first_tick, last_tick)
    sc = sim.cfg["scenario"]
    warmup, end = float(sc["warmup_s"]), float(sc["warmup_s"]) + float(sc["measure_s"])
    for _ in range(round(end / sim.tick_s)):
        sim.step_tick()
        rec.after_tick()
    metrics = json.loads(json.dumps(sim.finish()["metrics"]))
    want = json.loads((stored / "metrics.json").read_text())["metrics"]
    rec.save(out / "trace.npz")

    def in_window(rows: np.ndarray) -> int:
        start = rows[:, 2] * sim.tick_s / sim.substeps
        return int(np.count_nonzero((start >= warmup) & (start < end)))

    result = {
        "run": stored.name,
        "metrics_equal": metrics == want,
        "events_sha256": sha256(out / "events.jsonl"),
        "events_equal": sha256(out / "events.jsonl") == sha256(stored / "events.jsonl"),
        "intrusions": [in_window(rec.intrusions.finish(0)), want["intrusions"]],
        "collisions_pair": [in_window(rec.collisions.finish(0)), want["collisions_pair"]],
    }
    result["ok"] = result["metrics_equal"] and result["events_equal"] and all(
        a == b for a, b in (result["intrusions"], result["collisions_pair"]))
    (out / "compare.json").write_text(json.dumps(result, indent=1) + "\n")
    return result


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("run", nargs="+", help="run directory name under --runs")
    p.add_argument("--runs", type=Path, default=Path("runs/main"))
    p.add_argument("--out", type=Path, default=Path("out/demo/trace"))
    p.add_argument("--ticks", type=int, nargs=2, default=(600, 800), metavar=("FIRST", "LAST"),
                   help="ticks for which claimed volumes are kept")
    args = p.parse_args()
    ok = True
    for name in args.run:
        result = record(args.runs / name, args.out / name, *args.ticks)
        print(json.dumps(result), flush=True)
        ok &= result["ok"]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
