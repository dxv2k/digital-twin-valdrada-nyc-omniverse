"""The twin of the city: parts that each understand some quantities. Samples go in, estimates with an error come out."""
from __future__ import annotations

from typing import Iterable, Protocol

from sos.sampler.sample import Place, Sample


class Part(Protocol):
    quantities: frozenset       # of the samples it can use

    def assimilate(self, samples: list[Sample]) -> None: ...

    def estimate(self, place: Place, t: float, quantity: str) -> tuple[float, float]:
        """KeyError when the place or the quantity is not its own."""


class Twin:
    def __init__(self, parts: Iterable[Part]) -> None:
        self.parts = list(parts)

    def assimilate(self, samples: list[Sample]) -> int:
        """Corrects the twin; returns how many samples some part could use."""
        used = 0
        for part in self.parts:
            mine = [s for s in samples if s.quantity in part.quantities]
            if mine:
                part.assimilate(mine)
                used += len(mine)
        return used

    def estimate(self, place: Place, t: float, quantity: str) -> tuple[float, float]:
        """(value, 1 sigma). KeyError when no part knows the place and the quantity."""
        for part in self.parts:
            try:
                return part.estimate(place, t, quantity)
            except KeyError:
                continue
        raise KeyError((place, quantity))
