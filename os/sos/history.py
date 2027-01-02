"""Feeds the storage manager: what was granted, given back and logged, in one transaction per step."""
from __future__ import annotations

import numpy as np

from spatialos.kernel.calls import EV_CLAIM_RELEASE, EV_CLAIM_STATE


class History:
    """Takes the events of the PoC kernel and the grants of the space core. `flush(now)`, at the end of every step, hands
    them to the module mounted for "storage", if it has `store_step`.

    A reservation is stored as boxes around `cells_per_box` cells each, in order of time: a query by region finds it
    with a margin of a few cells. 1: cell by cell, exact and about 30 times the rows."""

    def __init__(self, os, cells_per_box: int) -> None:
        self._os = os
        self._per_box = cells_per_box
        self._size = np.array(os.kernel.grid.voxel_size)
        self._events: list[tuple] = []             # (step, kind, actor, claim, detail, vendor, position | None)
        self._grants: list[tuple] = []             # (rid, agent, vendor, boxes)
        self._ends: list[tuple] = []               # (rid, step, also what runs)
        self._kept: set[int] = set()               # reservations in the store that still run
        self._emit = os.kernel.events.emit
        os.kernel.events.emit = self._event
        os.space.on_decided.append(self._decided)

    def _event(self, t: int, kind: str, actor: int, claim: int, detail: dict) -> None:
        self._emit(t, kind, actor, claim, detail)
        os = self._os
        a = os.kernel.actors.slots[actor] if actor else None
        pos = None if a is None or a.pos is None else a.pos[:3]
        self._events.append((t, kind, actor, claim, detail, os.vendors.get(actor, 0), pos))
        if claim in self._kept:
            if kind == EV_CLAIM_RELEASE and detail["from_tick"] is not None:
                self._ends.append((claim, detail["from_tick"], False))    # started ones run out
            elif kind == EV_CLAIM_STATE and detail["to"] == "ENDED":
                self._ends.append((claim, t + 1, False))
            elif kind == EV_CLAIM_STATE and detail["to"] == "CLEARED":
                self._kept.discard(claim)
                if detail["reason"] != "expired":  # else its time was over anyway
                    self._ends.append((claim, t, True))

    def _decided(self, call, answer) -> None:
        if answer.status:
            return
        q = call.query
        rows = q.args["volumes"]
        rows = rows[np.argsort(rows[:, 3], kind="stable")]
        at = np.arange(0, len(rows), self._per_box)
        lo, hi = np.minimum.reduceat(rows, at), np.maximum.reduceat(rows, at)
        shift = answer.result["shift"]
        boxes = np.hstack([lo[:, :3] * self._size, (hi[:, :3] + 1) * self._size, lo[:, 3:4] + shift, hi[:, 4:] + shift])
        self._grants.append((answer.result["rid"], q.agent, q.vendor, boxes.tolist()))
        self._kept.add(answer.result["rid"])

    def flush(self, now: int) -> None:
        store = getattr(self._os.module("storage"), "store_step", None)
        if store is not None and (self._events or self._grants):
            store(self._events, self._grants, self._ends)
        self._events, self._grants, self._ends = [], [], []
