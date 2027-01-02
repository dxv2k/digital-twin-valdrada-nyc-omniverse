"""Records what a run's metrics leave out, for the Omniverse film: true positions, reserved cells, the queue of waiting
reservations, radar samples, losses of separation.

    uv run python -m sos.omni.trace --config <stored config.yaml> --window 1200 1380 --out os/runs/film/with_os
    uv run python -m sos.omni.trace --poc --config <stored config.yaml> ...        # the run of the PoC (spatialos.run.Sim)

The recorder only reads. It wraps `evaluator.sample` (ground truth after every substep) and `world.radar_detections`, and is
called after every step as an observer (`run.observers`, sos/run.py; the PoC has no observers, `drive` calls it). Given the
stored run's metrics.json beside the config, the repeated run must give the same metrics, else the program fails.

`trace.npz` (times in seconds, cells as in spatialos.grid, `window` = the seconds for which the large tables are kept):
  meta                       json: config path, tick_s, window, equal (metrics of the stored run reproduced; null = none stored)
  pos_t, pos_off, pos_fid, pos     positions in the window: rows pos_off[k]:pos_off[k + 1] at second pos_t[k]
  flights, reasons           fid, spawn, depart, arrive, end, exit code, origin x y z, destination x y z (whole run)
  claims, cells              id, fid, step granted, step of its end (-1: still held), first and last row of `cells` (ix, iy, iz,
                             t0, t1 at the grant), shift = steps later than asked, steps in the queue; all alive in the window
  steps                      step, airborne, waiting reservations, flights completed, flights given up (since second 0)
  losses, loss_pos           fid, fid, second begun, second ended; where it began (whole run)
  radar_off, radar           detections of the window's steps, metres
  towers                     x, y, z, range of the radars
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from spatialos.config import load_config
from spatialos.eval.evaluator import _pair_keys, close_pairs
from spatialos.kernel.calls import ClaimState

ARRIVED = 0
POSITION_EVERY = 2           # substeps between two kept positions


class UavTrace:
    def __init__(self, run, window: tuple[float, float]) -> None:
        self.run, self.window = run, window
        sep = run.cfg["separation"]
        self._sep = float(sep["d_h_m"]), float(sep["d_v_m"]), float(sep["collision_m"])
        self._ground = float(sep["ground_exclusion_m"])
        self._substep = 0
        self._pos_t, self._pos_n, self._fid, self._pos = [], [0], [], []
        self._open: dict[int, tuple] = {}
        self._losses, self._loss_pos = [], []
        self._fid_of: dict[int, int] = {}
        self._claims: dict[int, list] = {}
        self._cells, self._n_cells = [], 0
        self._steps = []
        self._radar, self._radar_n = [], [0]
        self._evaluate, run.evaluator.sample = run.evaluator.sample, self._sample
        self._detect, run.world.radar_detections = run.world.radar_detections, self._detections

    def _in_window(self, t: float) -> bool:
        return self.window[0] <= t <= self.window[1]

    # ---- called by the run
    def _sample(self, t_s, ids, positions, velocities) -> None:
        self._evaluate(t_s, ids, positions, velocities)
        self._substep += 1
        up = positions[:, 2] >= self._ground
        where = positions[up]
        (i, j), _ = close_pairs(where, *self._sep)
        now = {}
        if i.size:
            keys = _pair_keys(ids[up], (i, j)).tolist()
            a, b = ids[up][i], ids[up][j]
            at = dict(zip((np.minimum(a, b) << 32 | np.maximum(a, b)).tolist(), (0.5 * (where[i] + where[j])).tolist()))
            now = {k: at[k] for k in keys}
        for key in [k for k in self._open if k not in now]:
            self._close(key, t_s)
        for key, p in now.items():
            self._open.setdefault(key, (t_s, p))
        if self._in_window(t_s) and self._substep % POSITION_EVERY == 0:
            self._pos_t.append(t_s)
            self._fid.append(np.asarray(ids, np.int32).copy())
            self._pos.append(positions.astype(np.float32))
            self._pos_n.append(self._pos_n[-1] + len(ids))

    def _close(self, key: int, t_s: float) -> None:
        begun, p = self._open.pop(key)
        self._losses.append((key >> 32, key & 0xFFFFFFFF, begun, t_s))
        self._loss_pos.append(p)

    def _detections(self):
        out = self._detect()
        if self._in_window((self.run.kernel.now + 1) * self.run.tick_s):
            self._radar.append(out[0].astype(np.float32))
            self._radar_n.append(self._radar_n[-1] + len(out[0]))
        return out

    def after_step(self, run) -> None:
        kernel, now = run.kernel, run.kernel.now
        for fid, actor in run.actors.items():
            self._fid_of[actor.lib.id] = fid
        waiting = len(run.os.space) if hasattr(run, "os") else 0          # the PoC refuses instead of queueing
        ended = [f for f in run.evaluator._flights.values() if f.end is not None]
        done = sum(f.code == ARRIVED for f in ended)
        self._steps.append((now, run.evaluator.airborne_count(), waiting, done, len(ended) - done))
        if self._in_window(now * run.tick_s):
            self._follow_claims(kernel, now)

    def _follow_claims(self, kernel, now: int) -> None:
        alive = kernel.claims.by_id
        for cid, c in alive.items():
            if cid in self._claims or c.state is ClaimState.REQUESTED or c.owner is kernel.kernel_owner:
                continue
            v = kernel.space.volumes_of(cid)
            self._claims[cid] = [cid, self._fid_of.get(c.owner.id, 0), now, -1, self._n_cells, self._n_cells + len(v)]
            self._cells.append(v)
            self._n_cells += len(v)
        for cid, row in self._claims.items():
            if row[3] < 0 and cid not in alive:
                row[3] = now

    def _grants(self) -> dict[int, tuple[int, int, int]]:
        """claim -> (step granted, shift, steps in the queue), from the event log of the run."""
        out = {}
        with open(self.run.events_path) as f:
            for line in f:
                if '"claim_decision"' in line:
                    e = json.loads(line)
                    if e["detail"]["result"] == 0:
                        out[e["claim"]] = e["t"], e["detail"].get("shift", 0), e["detail"]["waited"]
        return out

    # ---- at the end
    def save(self, path: Path, **meta) -> None:
        run = self.run
        for key in list(self._open):
            self._close(key, self._substep * run.tick_s / run.substeps)
        nan = float("nan")
        by_fid = {f.fid: f for f in run.flights}
        flights, reasons = [], []
        for fid, r in run.evaluator._flights.items():
            f = by_fid[fid]
            flights.append([fid, *(nan if v is None else float(v) for v in (r.spawn, r.depart, r.arrive, r.end, r.code)), *f.origin, *f.dest])
            reasons.append(r.reason or "")
        grants = self._grants()
        claims = []
        for cid, (_, fid, seen, *rest) in self._claims.items():
            granted, shift, queued = grants.get(cid, (seen, 0, 0))        # a hold has no decision
            claims.append([cid, fid, granted, *rest, shift, queued])
        cat = lambda parts, shape, kind: np.concatenate(parts) if parts else np.empty(shape, kind)
        np.savez_compressed(
            path, meta=json.dumps({"tick_s": run.tick_s, "window": list(self.window), **meta}),
            pos_t=np.array(self._pos_t), pos_off=np.array(self._pos_n), pos_fid=cat(self._fid, 0, np.int32), pos=cat(self._pos, (0, 3), np.float32),
            flights=np.array(flights, float).reshape(-1, 12), reasons=np.array(reasons),
            claims=np.array(claims, np.int64).reshape(-1, 8), cells=cat(self._cells, (0, 5), np.int32),
            steps=np.array(self._steps, np.int64), losses=np.array(self._losses, float).reshape(-1, 4),
            loss_pos=np.array(self._loss_pos, np.float32).reshape(-1, 3), radar_off=np.array(self._radar_n), radar=cat(self._radar, (0, 3), np.float32),
            towers=np.array([(*p, r) for _, p, r in run.world.towers()], np.float32).reshape(-1, 4))


def drive(run, recorder: UavTrace) -> dict:
    """A whole run with the recorder; the PoC's Sim has no observers."""
    own = hasattr(run, "observers")
    if own:
        run.observers.append(recorder)
    sc = run.cfg["scenario"]
    for _ in range(round((float(sc["warmup_s"]) + float(sc["measure_s"])) / run.tick_s)):
        run.step_tick()
        if not own:
            recorder.after_step(run)
    return run.finish()


def same_metrics(stored: dict, repeated: dict) -> bool:
    """Every metric the stored run has; an older run has fewer. The queue length of the PoC depends on wall time (its
    decisions have a budget of seconds per step), so it may differ."""
    return all(k in repeated and repeated[k] == v for k, v in stored.items() if not k.startswith("queue_len"))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--config", type=Path, required=True, help="config.yaml of a stored run")
    p.add_argument("--poc", action="store_true", help="a run of spatialos.run instead of sos.run")
    p.add_argument("--window", type=float, nargs=2, default=(1200.0, 1380.0), metavar=("FIRST", "LAST"), help="seconds")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.poc:
        from spatialos.run import Sim
    else:
        from sos.run import OsSim as Sim
    run = Sim(load_config(args.config), args.out)
    recorder = UavTrace(run, tuple(args.window))
    metrics = json.loads(json.dumps(drive(run, recorder)["metrics"]))
    stored = args.config.with_name("metrics.json")
    equal = same_metrics(json.loads(stored.read_text())["metrics"], metrics) if stored.exists() else None
    recorder.save(args.out / "trace.npz", config=str(args.config), equal=equal)
    print(json.dumps({"run": str(args.out), "equal": equal, **{k: metrics[k] for k in ("flights_spawned", "flights_completed", "intrusions")}}))
    return 0 if equal is not False else 1


if __name__ == "__main__":
    raise SystemExit(main())
