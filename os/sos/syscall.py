"""One record per system call (AIOS App. A.1) and the file they are written to."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from time import perf_counter
from typing import Optional

from sos.queries import Query, Response


@dataclass(slots=True, eq=False)
class SysCall:
    id: int
    query: Query
    status: str                                    # "queued" | "running" | "done" | "failed"
    created_step: int
    created_wall: float                            # seconds since the OS started
    start_step: Optional[int] = None               # first time its module worked on it
    end_step: Optional[int] = None
    start_wall: Optional[float] = None
    end_wall: Optional[float] = None
    time_limit_steps: Optional[int] = None
    response: Optional[Response] = None
    urgent: bool = False                           # served before every other call of its queue

    @property
    def finished(self) -> bool:
        return self.response is not None


class CallLog:
    """syscalls.jsonl. A line with `id` is one call. Calls answered at once (reports, check-ins, queries) come as
    one line per step and op with their number `n`, unless `record_all`."""

    def __init__(self, path=None, record_all: bool = False) -> None:
        self._file = None if path is None else open(path, "w")
        self._t0 = perf_counter()
        self.record_all = record_all
        self.total: Counter = Counter()            # (kind, op) -> calls
        self.status: Counter = Counter()           # (kind, op, status) of the calls recorded one by one
        self.waits: list[tuple[int, int]] = []     # granted reservations: (steps queued, steps later than asked)
        self.shared: list[int] = []                # granted reservations that share cells: how many
        self._step: Counter = Counter()

    def wall(self) -> float:
        return perf_counter() - self._t0

    def count(self, kind: str, op: str) -> None:
        self._step[kind, op] += 1

    def write(self, c: SysCall) -> None:
        q, r = c.query, c.response
        self.total[q.kind, q.op] += 1
        self.status[q.kind, q.op, r.status] += 1
        shift = r.result["shift"] if r.status == 0 and q.op == "reserve" else None
        if shift is not None:
            self.waits.append((r.waited_steps, shift))
            if r.result.get("shared_cells"):
                self.shared.append(r.result["shared_cells"])
        if self._file is None:
            return
        line = {"id": c.id, "kind": q.kind, "op": q.op, "agent": q.agent, "vendor": q.vendor,
                "created_step": c.created_step, "start_step": c.start_step, "end_step": c.end_step,
                "created_wall": round(c.created_wall, 6), "start_wall": round(c.start_wall, 6),
                "end_wall": round(c.end_wall, 6), "status": r.status}
        if shift is not None:
            line["shift"] = shift
            if "shared_cells" in r.result:
                line["shared_cells"] = r.result["shared_cells"]
        self._file.write(json.dumps(line) + "\n")

    def end_step(self, now: int) -> None:
        for (kind, op), n in self._step.items():
            self.total[kind, op] += n
            if self._file is not None:
                self._file.write(json.dumps({"kind": kind, "op": op, "step": now, "n": n}) + "\n")
        self._step.clear()

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
