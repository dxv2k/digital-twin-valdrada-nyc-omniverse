"""The event log (spec section 6 step 10, DESIGN 4.3): JSON lines `t, kind, actor, claim, detail`."""
from __future__ import annotations

import json
import os
from typing import Optional


class EventLog:
    """Buffered. `records` holds every event as a dict when `keep` is set (tests, short runs)."""

    def __init__(self, path: Optional[str], keep: bool, buffer: int) -> None:
        self.records: list[dict] = []
        self._keep = keep
        self._limit = max(1, buffer)
        self._buf: list[dict] = []
        self._file = open(path, "w") if path is not None else None

    def emit(self, t: int, kind: str, actor: int, claim: int, detail: dict) -> None:
        if self._file is None and not self._keep:
            return
        rec = {"t": t, "kind": kind, "actor": actor, "claim": claim, "detail": detail}
        if self._keep:
            self.records.append(rec)
        if self._file is not None:
            self._buf.append(rec)
            if len(self._buf) >= self._limit:
                self._write()

    def _write(self) -> None:
        if self._buf:
            dumps = json.dumps
            self._file.write("".join([dumps(r, separators=(",", ":")) + "\n" for r in self._buf]))
            self._buf.clear()

    def flush(self) -> None:
        """Everything emitted so far is on disk when this returns."""
        if self._file is not None:
            self._write()
            self._file.flush()
            os.fsync(self._file.fileno())

    def close(self) -> None:
        if self._file is not None:
            self.flush()
            self._file.close()
            self._file = None
