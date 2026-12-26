"""Charging bays: a count per station and the queue for it (DESIGN K19)."""
from __future__ import annotations

from collections import deque

from spatialos.kernel.actors import Actor


class Station:
    __slots__ = ("name", "bays", "pad_vids", "taken", "queue")

    def __init__(self, name: str, bays: int, pad_vids: frozenset[int]) -> None:
        self.name = name
        self.bays = bays
        self.pad_vids = pad_vids                 # voxels of its pads: from there an actor may dock
        self.taken = 0
        self.queue: deque[Actor] = deque()       # waiting for a bay, first come first served

    def dock(self, a: Actor) -> int:
        """0 = a bay, n > 0 = place in the queue."""
        a.station = self
        if self.taken < self.bays:
            self.taken += 1
            return 0
        self.queue.append(a)
        return len(self.queue)

    def leave(self, a: Actor) -> Actor | None:
        """Out of the bay or the queue. Returns the actor that has the bay now, if one was waiting for it."""
        a.station = None
        if a in self.queue:
            self.queue.remove(a)
        elif self.queue:
            return self.queue.popleft()
        else:
            self.taken -= 1
        return None
