"""One measurement of the real world, and the sampler that asks the sensors for them (os/DESIGN.md section 2).

| quantity     | value                           | error                                | place                                   |
|--------------|---------------------------------|--------------------------------------|-----------------------------------------|
| "aircraft"   | 1: an aircraft is here          | 1 sigma of the position, metres      | (x, y, z), kernel grid, metres          |
| "people/h"   | people per hour over a line     | 1 sigma, people per hour             | "line:<k>" (spatialos.crowd.frame)      |
| "people"     | people in the view of a camera  | 1 sigma, people                      | "camera:<name>"                         |

`error` is what the sensor knows about itself. Faults it does not know (a camera that always counts 10 % too few) are the
business of the twin.
"""
from __future__ import annotations

from typing import NamedTuple, Protocol, Union

Place = Union[tuple, int, str]


class Sample(NamedTuple):       # a tuple: 10,000 aircraft make 40,000 of these per step
    place: Place
    t: float                    # seconds
    quantity: str
    value: float
    error: float
    source: str


class Source(Protocol):
    def collect(self, now: float) -> list[Sample]:
        """Everything measured since the last call, up to `now`; empty when nothing is due."""


class Sampler:
    """All sensors of a city behind one call. Sources may be added and removed while it runs."""

    def __init__(self, sources=()) -> None:
        self.sources: list[Source] = list(sources)
        self.taken = 0

    def add(self, source: Source) -> None:
        self.sources.append(source)

    def remove(self, source: Source) -> None:
        self.sources.remove(source)

    def collect(self, now: float) -> list[Sample]:
        out = [s for source in self.sources for s in source.collect(now)]
        self.taken += len(out)
        return out
