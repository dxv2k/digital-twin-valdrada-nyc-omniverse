"""The actor table (spec 4.1)."""
from __future__ import annotations

from collections import deque
from typing import Optional

from spatialos.kernel.calls import ActorState

FREE = ActorState.FREE
FLYING = ActorState.FLYING


class Actor:
    """One record. A slot gets a new record at every connect, so a reference held by a claim or a child
    never points at a later user of the same slot."""

    __slots__ = (
        "id", "uid", "parent", "state", "priority", "counter", "signals", "handlers_mask", "alarm", "geofence",
        "cds", "claims", "pending_report", "last_seen", "last_call", "exit_code",
        "pos", "obs_vid", "on_ground", "reported",
        "calls", "claims_accepted", "claims_rejected", "voxel_seconds", "signals_received",
        "deadline", "irregular", "hold_claim", "queue", "in_heap", "zombies", "down_tick", "reap",
        "reg", "station",
    )

    def __init__(self, aid: int, uid: int, parent: Optional["Actor"], priority: int, counter: int,
                 nr_open: int, now: int) -> None:
        self.id = aid
        self.uid = uid                   # unique over the kernel's life; ids are reused
        self.parent = parent
        self.state = FLYING
        self.priority = priority
        self.counter = counter
        self.signals = 0
        self.handlers_mask = 0
        self.alarm = 0
        self.geofence = parent.geofence if parent is not None else None
        self.cds: list = [None] * nr_open   # descriptor -> Claim, or the -errno of a refused request (K1)
        self.claims: dict = {}           # claim id -> Claim, every claim owned (also those without descriptor)
        self.pending_report = None       # SELF payload waiting for the next tick
        self.last_seen = -1              # -1 = never observed
        self.last_call = now
        self.exit_code = 0
        self.pos = None                  # (x, y, z, ...) last known position, report or associated detection
        self.reported = None             # (x, y, tick) of the last own report
        self.obs_vid = -1                # voxel of `pos`, -1 outside the world
        self.on_ground = False           # `pos` is in the landing layer of a pad column
        self.calls = 0
        self.claims_accepted = 0
        self.claims_rejected = 0
        self.voxel_seconds = 0.0
        self.signals_received = 0
        self.deadline = 0                # K7: tick by which hold() must have been called, 0 = none
        self.irregular = 0               # number of claims in NONCONFORMING or CONTINGENT
        self.hold_claim = None
        self.queue: deque = deque()      # queued requests, used by the counter scheduler
        self.in_heap = False
        self.zombies: dict = {}          # uid -> DOWN child waiting to be collected
        self.down_tick = 0
        self.reap = False                # re-parented to init: collected at the next tick
        self.reg: Optional[dict] = None  # the receipt of register()
        self.station = None              # stations.Station where it has a bay or waits for one

    def usage(self) -> dict:
        return {"calls": self.calls, "claims_accepted": self.claims_accepted,
                "claims_rejected": self.claims_rejected, "voxel_seconds": self.voxel_seconds,
                "signals": self.signals_received}


class ActorTable:
    """Fixed number of slots; slot 0 is unused, slot 1 is init."""

    def __init__(self, nr_actors: int, nr_open: int, priority: int, counter: int) -> None:
        self.slots: list[Optional[Actor]] = [None] * nr_actors
        self.live: dict[int, Actor] = {}      # uid -> record, every actor that is not DOWN
        self.zombies: dict[int, Actor] = {}   # uid -> record, DOWN and not collected
        self._free = deque(range(1, nr_actors))
        self._nr_open, self._priority, self._counter = nr_open, priority, counter
        self._next_uid = 1

    def __len__(self) -> int:
        return len(self.live) + len(self.zombies)

    def alloc(self, parent: Optional[Actor], now: int) -> Optional[Actor]:
        if not self._free:
            return None
        a = Actor(self._free.popleft(), self._next_uid, parent, self._priority, self._counter, self._nr_open, now)
        self._next_uid += 1
        self.slots[a.id] = a
        self.live[a.uid] = a
        return a

    def down(self, a: Actor) -> None:
        del self.live[a.uid]
        self.zombies[a.uid] = a
        a.parent.zombies[a.uid] = a

    def free(self, a: Actor) -> None:
        """Collected: the slot can be reused."""
        del self.zombies[a.uid]
        a.parent.zombies.pop(a.uid, None)
        a.state = FREE
        self.slots[a.id] = None
        self._free.append(a.id)

    def get(self, aid) -> Optional[Actor]:
        if isinstance(aid, int) and 0 < aid < len(self.slots):
            return self.slots[aid]
        return None
