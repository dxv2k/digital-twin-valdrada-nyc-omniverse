"""Fleet operator (spec 8.2): connects its drones as children and collects them when they end."""
from __future__ import annotations

from typing import Optional

from spatialos.actors.delivery import DeliveryActor
from spatialos.baseline import StrategicActor
from spatialos.kernel.signals import SIG_CHILD


class Operator:
    """`lib` is an unconnected LibSpace; `credentials` are init's (kernel.init_credentials).

    `rng` is the stream for the random cruise layers of condition A.
    """

    def __init__(self, lib, credentials, world, planner, cfg, recorder, rng, strategic=None) -> None:
        cond = cfg["conditions"][cfg["condition"]]
        self.lib = lib
        self.world = world
        self.planner = planner
        self.cfg = cfg
        self.recorder = recorder
        self.rng = rng
        self.strategic = strategic      # condition F: the service of spatialos/baseline.py
        self.claims = bool(cond["claims"])
        self.reactive = bool(cond["reactive"])
        self.direct = cond["routes"] == "direct_random_layer"
        self.tick_s = float(cfg["time"]["tick_s"])
        self.collected = 0
        res = lib.connect(credentials)
        if res < 0:
            raise RuntimeError(f"operator could not connect: {res}")
        lib.on_signal(SIG_CHILD, True, self._collect)

    def launch(self, flight) -> Optional[DeliveryActor]:
        """Connects the drone of `flight` and puts it on its origin pad. None if the kernel has no actor slot
        left: the flight then ends at once, with the reason logged."""
        t = flight.t_spawn * self.tick_s
        self.recorder.flight_spawned(flight.fid, t, self.planner.unimpeded_time(flight.origin, flight.dest))
        child = self.lib.spawn_child()
        if isinstance(child, int):
            self.recorder.flight_ended(flight.fid, t, 1, "actor_table_full")
            return None
        self.world.spawn(flight.fid, flight.origin)
        kwargs = dict(claims=self.claims, reactive=self.reactive, direct_random_layer=self.direct, rng=self.rng)
        if self.strategic is not None:
            return StrategicActor(child, self.world, self.planner, flight, self.cfg, self.recorder,
                                  service=self.strategic, **kwargs)
        return DeliveryActor(child, self.world, self.planner, flight, self.cfg, self.recorder, **kwargs)

    def step(self, now: int) -> None:
        self.lib.check_in()

    def _collect(self, sig: int) -> None:
        collect = self.lib.collect
        while isinstance(collect(), tuple):
            self.collected += 1
