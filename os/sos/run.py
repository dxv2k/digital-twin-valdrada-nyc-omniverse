"""Runs one scenario on the Spatial OS, or without it.

    python -m sos.run --scenario s1k --policy fifo --seed 1 [--out os/runs/s1k_fifo_1] [--set a.b=c ...]

The world, the traffic, the actors and the evaluator are those of spatialos.run; only the actors' transport is
another one (sos/adapters/libspace.py). Policies: fifo, counter, rr, rr_slice. `none` is the run without the OS:
PoC condition B (no reservations), or with `--condition D` the PoC kernel that refuses and lets the actors ask again.

Writes what spatialos.run writes (config.yaml, metrics.json, events.jsonl, timeline.csv) syscalls.jsonl and
storage.sqlite (sos/managers/storage.py).
"""
from __future__ import annotations

import argparse
from pathlib import Path
from time import perf_counter
from typing import Iterable

import numpy as np
import yaml

from spatialos.actors.delivery import GROUND
from spatialos.config import Cfg, _set_path, load_config
from spatialos.run import Sim
from spatialos.world.stub import StubWorld

from sos.adapters.libspace import LibspaceTransport
from sos.kernel import SpatialOS
from sos.queries import ETIME

CHECKINS = (("state", "time"), ("state", "report"), ("space", "query"))
CONFIG_DIR = Path(__file__).resolve().parent.parent / "configs"


def load_os_config(scenario: str, overrides: Iterable[str] = ()) -> Cfg:
    """configs/defaults.yaml <- the scenario (os/configs/, else configs/) <- os/configs/os.yaml <- overrides."""
    over = yaml.safe_load((CONFIG_DIR / "os.yaml").read_text())
    for item in overrides:
        key, sep, value = item.partition("=")
        if not sep:
            raise ValueError(f"override {item!r} is not key=value")
        _set_path(over, key.strip(), yaml.safe_load(value))
    own = CONFIG_DIR / f"{scenario}.yaml"
    return load_config(own if own.exists() else scenario, over)


class OsSim(Sim):
    """A PoC run whose actors live on the Spatial OS. `observers`: objects whose `after_step(run)` is called after
    every step. `scan`: the last radar scan, as the world returned it."""

    def __init__(self, cfg, out_dir=None, make_world=StubWorld) -> None:
        self.observers: list = []
        self.scan = None
        super().__init__(cfg, out_dir, make_world)
        self._scan_world, self.world.radar_detections = self.world.radar_detections, self._keep_scan

    def _keep_scan(self):
        self.scan = self._scan_world()
        return self.scan

    def _name_places(self) -> None:
        log, store = None, ":memory:"
        if self.out_dir is not None:
            log, store = self.out_dir / "syscalls.jsonl", self.out_dir / "storage.sqlite"
            for old in self.out_dir.glob("storage.sqlite*"):    # of an earlier run into the same directory
                old.unlink()
        # before the first zone is reserved
        self.os = SpatialOS(self.cfg, self.kernel, planner=self.planner, log_path=log, storage_path=store)
        super()._name_places()

    def _make_traffic(self, transport) -> None:
        self.link = LibspaceTransport(self.os, self.planner, int(self.cfg["actor"]["max_ground_delay"]))
        self._sleepers: dict | None = {} if self.cfg["os"].get("sleep_waiting") else None   # fid -> (call, kernel actor)
        super()._make_traffic(self.link)

    def _step_actors(self, now: int) -> None:
        if self._sleepers is None:
            super()._step_actors(now)
            return
        everybody, asleep = self.actors, self._sleepers
        silent_since = now - self.kernel.params.link_timeout
        for fid in [fid for fid, (call, a) in asleep.items()
                    if call.response is not None or a.signals or a.last_call <= silent_since]:
            del asleep[fid]
        awake = self.actors = {fid: a for fid, a in everybody.items() if fid not in asleep}
        before = list(awake)
        super()._step_actors(now)
        for fid in before:
            if fid not in awake:
                del everybody[fid]
        slots = self.kernel.actors.slots
        for fid, a in awake.items():
            everybody[fid] = a                     # new ones at the end: still in the order of their numbers
            if a.state == GROUND and a.req_cd is not None:
                call = self.link.undecided(a.lib.id, a.req_cd)
                if call is not None:
                    asleep[fid] = call, slots[a.lib.id]
        self.actors = everybody

    def step_tick(self) -> dict:
        row = super().step_tick()                  # ticks the PoC kernel, which serves the space queue
        t0 = perf_counter()
        self.os.after_space()
        spent = perf_counter() - t0
        self.wall["kernel_s"] += spent
        self.wall["wall_s"] += spent
        for o in self.observers:
            o.after_step(self)
        return row

    def finish(self) -> dict:
        self.os.close()
        return super().finish()

    def _result(self) -> dict:
        r = super()._result()
        log, own = self.os.log, self.cfg["os"]
        r["scheduler"] = own["policy"]
        waited, shift = np.array(log.waits, dtype=np.int64).reshape(-1, 2).T
        r["os"] = {
            "policy": own["policy"], "account": own["account"], "grant_ahead_steps": own["grant_ahead_steps"],
            "syscalls": {f"{kind}.{op}": n for (kind, op), n in sorted(log.total.items())},
            "syscalls_total": sum(log.total.values()),
            "decisions": self.os.space.decided,    # reservations granted or refused: what the OS is there for
            "checkins": sum(log.total[x] for x in CHECKINS),    # signs of life and looking whether an answer is there
            "granted": len(log.waits),
            "timed_out": log.status["space", "reserve", -ETIME],
            "shared_cells": own.get("shared_cells"),
            "granted_sharing": len(log.shared),    # reservations with at least one cell shared
            "cells_shared": sum(log.shared),       # cells granted while somebody else had them
            "queued_steps": spread(waited),        # from the call to the grant
            "shift_steps": spread(shift),          # granted start - start asked for
        }
        r["wall"]["syscalls_per_s"] = r["os"]["syscalls_total"] / self.wall["wall_s"]
        r["wall"]["decisions_per_s"] = self.os.space.decided / self.wall["wall_s"]
        # all the work on the space queue, searches in vain included, over the decisions that came of it
        r["wall"]["ms_per_decision"] = 1e3 * self.os.space.serve_s / max(1, self.os.space.decided)
        r["wall"]["step_ms_mean"] = 1e3 * self.wall["wall_s"] / len(self.rows)
        r["wall"]["os_step_ms_mean"] = 1e3 * self.wall["kernel_s"] / len(self.rows)
        return r


def spread(v: np.ndarray) -> dict:
    if not len(v):
        return {"mean": None, "p50": None, "p90": None, "max": None}
    return {"mean": float(v.mean()), "p50": float(np.percentile(v, 50)), "p90": float(np.percentile(v, 90)),
            "max": int(v.max())}


def make_run(scenario: str, policy: str, seed: int, condition: str | None = None, out_dir=None,
             overrides: Iterable[str] = ()) -> Sim:
    """A run, ready for `.run()`. Condition: D on the OS, B without it, unless given."""
    cfg = load_os_config(scenario, [f"seed={seed}", f"condition={condition or ('B' if policy == 'none' else 'D')}",
                                    f"os.policy={policy}", *overrides])
    return (Sim if policy == "none" else OsSim)(cfg, out_dir)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m sos.run", description="Run one scenario on the Spatial OS.")
    p.add_argument("--scenario", default="s_small", help="name in os/configs/ or configs/")
    p.add_argument("--policy", default="fifo", help="none | fifo | counter | rr | rr_slice")
    p.add_argument("--condition", choices=list("BCDE"), help="default: D, with --policy none B")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--out", type=Path, help="default: os/runs/<scenario>_<policy>_<seed>")
    p.add_argument("--ticks", type=int, help="run only this many steps")
    p.add_argument("--set", nargs="+", action="extend", default=[], metavar="A.B=C", help="config overrides")
    args = p.parse_args(argv)
    if args.policy != "none" and args.condition in ("B", "C"):
        p.error("conditions B and C make no reservations: use --policy none")
    name = args.policy + (args.condition if args.condition and args.policy == "none" else "")
    out = args.out or CONFIG_DIR.parent / "runs" / f"{args.scenario}_{name}_{args.seed}"
    r = make_run(args.scenario, args.policy, args.seed, args.condition, out, args.set).run(args.ticks)
    m, wall = r["metrics"], r["wall"]
    print(f"{args.scenario} {args.policy} condition {r['condition']} seed {args.seed}: {m['flights_spawned']} trips, "
          f"{m['flights_completed']} completed, {m['flights_rejected']} given up, {m['intrusions']} losses of "
          f"separation, {m['collisions']} collisions, mean airborne {m['mean_airborne']:.0f}; "
          f"{wall['wall_s']:.0f} s wall, OS step {wall['tick_ms_median']:.1f} ms median {wall['tick_ms_p99']:.1f} p99")
    if "os" in r:
        print("   queued steps", r["os"]["queued_steps"], "shift", r["os"]["shift_steps"],
              "timed out", r["os"]["timed_out"])
    print("  ", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
