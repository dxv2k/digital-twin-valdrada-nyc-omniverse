"""The runner of a two-tier delivery run (DESIGN 10.6).

    python -m spatialos.fleet.sim --scenario film_delivery --seed 1 --out runs/film/delivery [--ticks N]
        [--set a.b=c ...]

Writes the files of every run (spatialos.run) plus fleet.jsonl and trace.npz.
"""
from __future__ import annotations

import argparse
import json
import math
from itertools import count
from pathlib import Path

import numpy as np

from spatialos.config import load_config, rng_stream
from spatialos.fleet.dispatch import BIG, CLASSES, SMALL, ClassSpec, Dispatcher, ticks_of
from spatialos.fleet.drone import FleetDrone
from spatialos.fleet.stations import WAREHOUSE, build_layout
from spatialos.fleet.trace import Trace
from spatialos.kernel.calls import EV_SIGNAL
from spatialos.kernel.signals import SIG_REVOKE
from spatialos.lib.libspace import LibSpace
from spatialos.run import Sim, fault_names

SERIAL = ("NYC-S-{:05d}", "NYC-B-{:04d}")


class FleetSim(Sim):
    # ---- what the scenario is made of ----------------------------------------------------------------------
    def _place(self) -> None:
        cfg = self.cfg
        self.classes = [ClassSpec(cls, cfg, self.grid, self.static) for cls in (SMALL, BIG)]
        self.planner = self.classes[SMALL].planner
        self.layout = build_layout(cfg, self.grid, self.static, self.planner, rng_stream(int(cfg["seed"]), "fleet"))
        self.pads = np.concatenate([self.layout.pads, self.layout.houses])

    def _name_places(self) -> None:
        super()._name_places()
        lay, fleet = self.layout, self.cfg["fleet"]
        for s, (kind, position) in enumerate(zip(lay.kind.tolist(), lay.stations.tolist())):
            bays = fleet["warehouses" if kind == WAREHOUSE else "substations"]["bays"]
            self.kernel.add_station(s, position, int(bays), np.flatnonzero(lay.pad_station == s).tolist())
        self.world.set_landing(self.pads)
        self.evaluator.set_landing(self.pads)

    def _make_traffic(self, transport) -> None:
        cfg, fleet, lay = self.cfg, self.cfg["fleet"], self.layout
        if fault_names(cfg) != "none":
            raise ValueError("a fleet run injects no faults: set the rates under `faults` to 0")
        every = int(fleet["trace_every"])
        self.trace = Trace(self.kernel, lay, every) if every else None
        self.desk = Dispatcher(cfg, self.grid, lay, self.classes, self.kernel, self.trace)
        self.operator = LibSpace(transport)
        self.operator.connect(self.kernel.init_credentials)

        # (class, home, serial) of drone 1, 2, ...: the stations take turns
        n_of = [int(fleet["warehouses"]["big"]) if k == WAREHOUSE else int(fleet["substations"]["small"])
                for k in lay.kind.tolist()]
        number = [count(1), count(1)]
        self.roster = []
        for turn in range(max(n_of)):
            for s, n in enumerate(n_of):
                if turn < n:
                    cls = BIG if lay.kind[s] == WAREHOUSE else SMALL
                    self.roster.append((cls, s, SERIAL[cls].format(next(number[cls]))))
        self.per_tick = int(fleet["register_per_tick"])
        # A sleeping drone calls once in this many ticks: the longest silence that does not make it LOST.
        self.keep_alive = int(cfg["kernel"]["link_timeout"])
        self._new_leg = count(1).__next__

        self.weather = fleet["weather"]
        self.notice_tick = None
        if self.weather:
            self._make_wind(self.weather)

    def _make_wind(self, w) -> None:
        t0, t1 = ticks_of(self.cfg, w["start_s"]), ticks_of(self.cfg, w["end_s"])
        # The mean wind is what the notice has over the limit of the small drones: up to the limit they cope.
        mean = max(float(w["wind_mps"]) - self.classes[SMALL].max_wind, 0.0)
        heading = math.radians(float(w["heading_deg"]))
        self.world.add_gusts(w["box_m"], w["start_s"], w["end_s"], (mean * math.sin(heading), mean * math.cos(heading)),
                             w["sigma_mps"], w["tau_s"])
        self.desk.gusts = (tuple(float(v) for v in w["box_m"]), t0, t1)
        if w["notify"]:
            size = self.grid.voxel_size
            lo = [math.floor(v / s) for v, s in zip(w["box_m"][:3], size)]
            hi = [math.ceil(v / s) for v, s in zip(w["box_m"][3:], size)]
            self.notice = ((*lo, *hi), t0, t1, float(w["wind_mps"]))
            self.notice_tick = ticks_of(self.cfg, w["notice_s"])

    # ---- the loop --------------------------------------------------------------------------------------------
    def _sample(self, t_s: float, ids, positions, velocities) -> None:
        super()._sample(t_s, ids, positions, velocities)
        if self.trace is not None:
            self.trace.sample(t_s, ids, positions)

    def _step_actors(self, now: int) -> None:
        desk, actors = self.desk, self.actors
        desk.now = now
        if self.trace is not None and now:
            self.trace.tick()
        self.operator.check_in()
        if now == self.notice_tick:
            self.kernel.add_weather(*self.notice)
        for num in range(len(actors) + 1, min(len(actors) + self.per_tick, len(self.roster)) + 1):
            self._register(num)
        for num in range(1 + now % self.keep_alive, len(actors) + 1, self.keep_alive):
            if num not in desk.active:
                actors[num].nap(now)
        for drone in desk.alarms.pop(now, ()):
            if drone.wake_tick == now:
                drone.wake(now)
        desk.step(now)
        for drone in list(desk.active.values()):
            drone.step(now)

    def _register(self, num: int) -> None:
        cls, home, serial = self.roster[num - 1]
        desk = self.desk
        lib = self.operator.spawn_child()
        name = CLASSES[cls]
        receipt = lib.register({"serial": serial, "class": name, "home": desk.station_name(home)})
        if not isinstance(receipt, dict):
            raise RuntimeError(f"{serial} could not register: {receipt}")
        self.actors[num] = drone = FleetDrone(num, self.classes[cls], lib, self.world, home, desk, self.cfg,
                                              self.evaluator, self._new_leg)
        desk.idle[home].append(drone)
        desk.counts["registered_" + name] += 1
        desk.log("registered", num, serial=serial, **{"class": name}, home=home)

    # ---- results ------------------------------------------------------------------------------------------------
    def _result(self) -> dict:
        return {**super()._result(), "fleet": self._fleet_metrics()}

    def _fleet_metrics(self) -> dict:
        desk = self.desk
        c = desk.counts

        def per_class(key: str) -> dict:
            return {name: c[f"{key}_{name}"] for name in CLASSES}

        return {
            "registered": per_class("registered"),
            "orders": len(self.layout.houses),
            "parcels_delivered": c["parcels_small"],
            "deliveries": per_class("deliveries"),
            "parcels": per_class("parcels"),
            "legs": {key: c[key] for key in ("first_try", "offered", "waited")},
            "delay_mean_s": float(np.mean(desk.delays)) * self.tick_s if desk.delays else None,
            "delay_max_s": max(desk.delays) * self.tick_s if desk.delays else None,
            "airborne_max": dict(zip(CLASSES, desk.airborne_max)),
            "weather": {
                "notified": c["notified"],
                "amended": {way: c["amended_" + way] for way in ("layer", "around", "divert", "back")},
                "waits": {where: c["waits_" + where] for where in ("hold", "roof", "station")},
                "claims_cut": self._claims_cut(),
                "nonconforming_in_box": c["nonconforming_in_box"],
            },
        }

    def _claims_cut(self) -> int:
        """Drones that lost a part of a claim to weather, when a notice started or, held back, a little later."""
        if self.events_path is None:
            events = self.kernel.events.records
        else:
            with open(self.events_path) as f:
                events = [json.loads(line) for line in f if '"weather"' in line]
        return len({e["actor"] for e in events if e["kind"] == EV_SIGNAL and e["detail"]["sig"] == SIG_REVOKE
                    and e["detail"]["cause"] == "weather"})

    def _write(self, result: dict) -> None:
        super()._write(result)
        self.desk.write_log(self.out_dir / "fleet.jsonl")
        if self.trace is not None:
            self.trace.save(self.out_dir / "trace.npz", [(cls, home) for cls, home, _ in self.roster],
                            [serial for _, _, serial in self.roster])


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m spatialos.fleet.sim", description="Run a two-tier delivery scenario.")
    p.add_argument("--scenario", default="film_delivery", help="name in configs/, or a yaml file")
    p.add_argument("--seed", type=int)
    p.add_argument("--out", type=Path, help="run directory; without it nothing is written")
    p.add_argument("--ticks", type=int, help="run only this many ticks")
    p.add_argument("--set", nargs="+", action="extend", default=[], metavar="A.B=C", help="config overrides")
    args = p.parse_args(argv)
    overrides = [] if args.seed is None else [f"seed={args.seed}"]
    result = FleetSim(load_config(args.scenario, overrides + args.set), args.out).run(args.ticks)
    m, fleet = result["metrics"], result["fleet"]
    print(f"{result['scenario']} seed {result['seed']}: {fleet['parcels_delivered']} of {fleet['orders']} parcels, "
          f"airborne max {fleet['airborne_max']}, intrusions {m['intrusions']}, collisions {m['collisions']}, "
          f"nonconformance {m['nonconformance_count']}, wall {result['wall']['wall_s']:.0f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
