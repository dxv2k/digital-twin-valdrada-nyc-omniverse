"""The namespace of lasting objects (spec 4.6)."""
from __future__ import annotations

from typing import Optional

from spatialos.kernel.errno import EAGAIN, EINVAL


class NameTable:
    def __init__(self, nr_names: int) -> None:
        self._cap = nr_names
        self._records: dict[str, dict] = {}

    def __len__(self) -> int:
        return len(self._records)

    def add(self, name: str, record: dict) -> int:
        if name in self._records:
            return -EINVAL
        if len(self._records) >= self._cap:
            return -EAGAIN
        self._records[name] = record
        return 0

    def remove(self, name: str) -> None:
        del self._records[name]

    def get(self, name: str) -> Optional[dict]:
        return self._records.get(name)
