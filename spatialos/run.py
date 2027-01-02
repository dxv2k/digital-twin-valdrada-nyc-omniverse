"""The runner (spec 10): one scenario under one condition, from an empty city to metrics.json.

    python -m spatialos.run --scenario s1k --condition E --seed 1 --out runs/s1k_E_1 [--set a.b=c ...]

Writes config.yaml (resolved), metrics.json, events.jsonl and timeline.csv into --out, and profile.txt
when run.profile is set.
"""
from __future__ import annotations

import argparse
import cProfile
import csv
import io
import json
import pstats
from pathlib import Path
from time import perf_counter

from spatialos.actors.operator import Operator
from spatialos.actors.rogue import RogueDriver
from spatialos.baseline import StrategicService
from spatialos.config import grid_of, kernel_params, limits_of, load_config, rng_stream, save_config
from spatialos.eval.evaluator import Evaluator
from spatialos.kernel.kernel import Kernel
from spatialos.lib.libspace import LibSpace
from spatialos.lib.route import RoutePlanner
from spatialos.lib.transport import InProc
from spatialos.modules.predict_cv import PredictCV
from spatialos.scenario import generate_trips
from spatialos.world.city import load_or_generate_city, place_pads
from spatialos.world.faults import FaultInjector
from spatialos.world.stub import StubWorld

TIMELINE_COLUMNS = (
    "tick", "airborne", "actors_alive", "tick_wall_s", "world_wall_s", "eval_wall_s", "actors_wall_s",
    "decided", "accepted", "rejected", "queue_len", "intervals", "actors", "claims", "tracks", "unknown_tracks",
    "offnominal", "contingent",      # cells closed by off-nominal volumes; actors that have one
)
PROFILE_LINES = 40

EXIT_LOST = -1     # the drone of a lost actor has left the world (kernel exit code of a LOST actor, K8)


def fault_names(cfg) -> str:
    """The fault kinds with a non-zero rate, `+`-joined, or "none". Lost link with an automatic landing, which
    is not in the spec, is a kind of its own: "lost_link_autoland"."""
    faults = cfg["faults"]
    lost = "lost_link" if faults["lost_link"]["autoland_after_s"] is None else "lost_link_autoland"
    rates = ((lost, faults["lost_link"]["rate_per_flight_hour"]), ("drift", faults["drift"]["rate_per_flight_hour"]),
             ("rogue", faults["rogue"]["rate_per_hour"]))
    return "+".join(kind for kind, rate in rates if float(rate) > 0.0) or "none"


class Sim:
    """Everything of one run, wired together. `step_tick()` is one pass of the loop of spec 10.
    `make_world(cfg, grid, static)` builds the world: StubWorld, or IsaacWorld inside Isaac Sim (spatialos/isaac)."""

    strategic = None                       # condition F: spatialos/baseline.py
    faults = None                          # a fleet run has none

    def __init__(self, cfg, out_dir=None, make_world=StubWorld) -> None:
        self.cfg = cfg
        self.out_dir = None if out_dir is None else Path(out_dir)
        if self.out_dir is not None:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            save_config(cfg, self.out_dir / "config.yaml")
        seed = int(cfg["seed"])
        self.tick_s = float(cfg["time"]["tick_s"])
        self.substeps = int(cfg["time"]["substeps"])

        self.grid = grid = grid_of(cfg)
        self.static = load_or_generate_city(cfg, grid, rng_stream(seed, "city"))
        self._place()
        self.world = make_world(cfg, grid, self.static)
        self.evaluator = Evaluator(cfg, grid, self.static)

        self.events_path = None if self.out_dir is None else self.out_dir / "events.jsonl"
        self.kernel = kernel = Kernel(
            grid, self.static, kernel_params(cfg), limits_of(cfg),
            event_path=None if self.events_path is None else str(self.events_path),
            keep_events=self.events_path is None)
        self._name_places()
        for tower_id, position, range_m in self.world.towers():
            kernel.add_sensor(tower_id, position, range_m)
        predict = cfg["modules"]["predict_cv"]
        if predict["enabled"]:
            kernel.register_module(PredictCV(
                kernel, radius_m=float(predict["radius_m"]), horizon=int(predict["horizon"])))

        self.actors: dict = {}             # drone id -> its actor program, as long as that runs
        self._make_traffic(InProc(kernel))

        self._flush_every = int(cfg["run"]["flush_every"])
        self.rows: list[dict] = []
        self.wall = {"wall_s": 0.0, "world_s": 0.0, "eval_s": 0.0, "actors_s": 0.0, "kernel_s": 0.0}

    # ---- what a scenario is made of ------------------------------------------------------------------
    def _place(self) -> None:
        """Pads and route planner."""
        self.pads = place_pads(self.cfg, self.grid, self.static, rng_stream(int(self.cfg["seed"]), "pads"))
        self.planner = RoutePlanner(self.grid, self.static, self.cfg["lib"])

    def _name_places(self) -> None:
        """The city's entries in the kernel's name table."""
        for pad_id, position in enumerate(self.pads.tolist()):
            self.kernel.add_pad(pad_id, tuple(position))

    def _make_traffic(self, transport) -> None:
        """Operators, trips, faults and rogue objects."""
        cfg, seed = self.cfg, int(self.cfg["seed"])
        layer_rng = rng_stream(seed, "layers")
        per_flight = cfg["conditions"][cfg["condition"]].get("per_flight")
        self.strategic = StrategicService(cfg) if per_flight else None
        self.operators = [
            Operator(LibSpace(transport, planner=self.planner), self.kernel.init_credentials, self.world, self.planner,
                     cfg, self.evaluator, layer_rng, self.strategic)
            for _ in range(int(cfg["actor"]["n_operators"]))
        ]
        self.flights = generate_trips(cfg, self.pads, self.planner.unimpeded_time, rng_stream(seed, "trips"))
        self._next_flight = 0
        self.faults = FaultInjector(cfg, self.world, rng_stream(seed, "faults"))
        self.rogue = RogueDriver(cfg, self.world, self.grid, rng_stream(seed, "rogue"), self.evaluator)

    # ---- the loop ----------------------------------------------------------------------------------
    def step_tick(self) -> dict:
        t_begin = perf_counter()
        kernel, world = self.kernel, self.world
        now, n = kernel.now, self.substeps
        tick_s = self.tick_s

        eval_s = 0.0
        for i in range(1, n + 1):
            world.step(tick_s / n)
            t0 = perf_counter()
            self._sample((now * n + i) / n * tick_s, *world.true_states())
            eval_s += perf_counter() - t0
        kernel.push_detections(*world.radar_detections())
        t_world = perf_counter()

        self._step_actors(now)
        t_actors = perf_counter()

        stats = kernel.tick()
        if kernel.now % self._flush_every == 0:
            kernel.events.flush()
        t_end = perf_counter()

        wall = self.wall
        world_s = t_world - t_begin - eval_s
        wall["world_s"] += world_s
        wall["eval_s"] += eval_s
        wall["actors_s"] += t_actors - t_world
        wall["kernel_s"] += t_end - t_actors
        wall["wall_s"] += t_end - t_begin
        row = {
            "tick": stats["now"], "airborne": self.evaluator.airborne_count(), "actors_alive": len(self.actors),
            "tick_wall_s": stats["wall_s"], "world_wall_s": world_s, "eval_wall_s": eval_s,
            "actors_wall_s": t_actors - t_world,
        }
        for key in TIMELINE_COLUMNS[len(row):]:
            row[key] = stats[key]
        self.rows.append(row)
        return row

    def _sample(self, t_s: float, ids, positions, velocities) -> None:
        """Ground truth after every substep."""
        self.evaluator.sample(t_s, ids, positions, velocities)

    def _step_actors(self, now: int) -> None:
        actors = self.actors
        # Flights spawn in fid order, so the dict and everything derived from it is in fid order.
        self.faults.step(now, [fid for fid, a in actors.items() if a.airborne])
        self.rogue.step(now)
        if self.strategic is not None:
            timeout, link_lost = self.kernel.params.link_timeout, self.faults.link_lost
            self.strategic.tick(now, {fid: (a.pos, a.now) for fid, a in actors.items()
                                      if link_lost(fid) and now - a.now > timeout})
        for op in self.operators:
            op.step(now)
        flights, i = self.flights, self._next_flight
        while i < len(flights) and flights[i].t_spawn <= now + 1:
            flight = flights[i]
            actor = self.operators[flight.operator].launch(flight)
            if actor is not None:
                actors[flight.fid] = actor
            i += 1
        self._next_flight = i

        link_lost, has = self.faults.link_lost, self.world.has
        ended = []
        for fid, actor in actors.items():
            if link_lost(fid):
                if not has(fid):
                    self.evaluator.flight_ended(fid, (now + 1) * self.tick_s, EXIT_LOST, "lost_link")
                    ended.append(fid)
                continue
            actor.step(now)
            if actor.done:
                ended.append(fid)
        for fid in ended:
            del actors[fid]

    # ---- a whole run ---------------------------------------------------------------------------------
    def run(self, ticks=None) -> dict:
        """`ticks` passes of the loop (default: warm-up and measured time), then the metrics."""
        if ticks is None:
            sc = self.cfg["scenario"]
            ticks = round((float(sc["warmup_s"]) + float(sc["measure_s"])) / self.tick_s)
        profile = cProfile.Profile() if self.cfg["run"]["profile"] else None
        if profile:
            profile.enable()
        for _ in range(ticks):
            self.step_tick()
        if profile:
            profile.disable()
            self._write_profile(profile)
        return self.finish()

    def finish(self) -> dict:
        """Closes the event log, computes the metrics and writes the output files."""
        self.kernel.close()
        result = self._result()
        if self.out_dir is not None:
            self._write(result)
        return result

    def _result(self) -> dict:
        """The content of metrics.json."""
        cfg, kernel = self.cfg, self.kernel
        events = kernel.events.records if self.events_path is None else self.events_path
        wall = dict(self.wall, sim_s=len(self.rows) * self.tick_s)
        t0 = round(float(cfg["scenario"]["warmup_s"]) / self.tick_s)
        t1 = t0 + round(float(cfg["scenario"]["measure_s"]) / self.tick_s)
        kinds = [kind for t, kind, _ in (self.faults.events if self.faults else ()) if t0 <= t < t1]
        extra = {"faults_injected": {kind: kinds.count(kind) for kind in ("lost_link", "drift")},
                 "collisions_static_lost": sum(self.faults.link_lost(fid) for fid in self.evaluator.static_hits) if self.faults else 0}
        if self.strategic is not None:
            extra["per_flight"] = self.strategic.result(t0, t1)
        return {
            **extra,
            "scenario": cfg["scenario"]["name"], "condition": cfg["condition"], "seed": int(cfg["seed"]),
            "scheduler": cfg["kernel"]["scheduler"], "faults": fault_names(cfg),
            **self.evaluator.finalize(events, self.rows, kernel.decision_times, wall),
        }

    def _write(self, result: dict) -> None:
        with open(self.out_dir / "timeline.csv", "w", newline="") as f:
            writer = csv.DictWriter(f, TIMELINE_COLUMNS)
            writer.writeheader()
            writer.writerows(self.rows)
        with open(self.out_dir / "metrics.json", "w") as f:
            json.dump(result, f, indent=1)
            f.write("\n")

    def _write_profile(self, profile) -> None:
        text = io.StringIO()
        stats = pstats.Stats(profile, stream=text)
        for order in ("cumulative", "tottime"):
            stats.sort_stats(order).print_stats(PROFILE_LINES)
        if self.out_dir is None:
            print(text.getvalue())
        else:
            (self.out_dir / "profile.txt").write_text(text.getvalue())


def _fmt(value, spec: str) -> str:
    return "n/a" if value is None else format(value, spec)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m spatialos.run", description="Run one scenario under one condition.")
    p.add_argument("--scenario", default="s_small", help="name in configs/, or a yaml file")
    p.add_argument("--condition", choices=list("ABCDEF"))
    p.add_argument("--scheduler", choices=["counter", "fcfs"])
    p.add_argument("--seed", type=int)
    p.add_argument("--out", type=Path, help="run directory; without it nothing is written")
    p.add_argument("--ticks", type=int, help="run only this many ticks")
    p.add_argument("--set", nargs="+", action="extend", default=[], metavar="A.B=C", help="config overrides")
    args = p.parse_args(argv)

    overrides = [f"{key}={value}" for key, value in
                 (("condition", args.condition), ("kernel.scheduler", args.scheduler), ("seed", args.seed))
                 if value is not None]
    result = Sim(load_config(args.scenario, overrides + args.set), args.out).run(args.ticks)
    m, wall = result["metrics"], result["wall"]
    print(f"{result['scenario']} {result['condition']} seed {result['seed']}: "
          f"flights {m['flights_spawned']} spawned {m['flights_completed']} completed {m['flights_rejected']} rejected, "
          f"intrusions {m['intrusions']}, collisions {m['collisions']}, "
          f"rejected ratio {_fmt(m['rejected_ratio'], '.3f')}, mean airborne {_fmt(m['mean_airborne'], '.1f')}, "
          f"RTF {_fmt(wall['rtf'], '.1f')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
