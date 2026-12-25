"""Transport between the client library and the kernel (spec 8.1).

`InProc` is a direct function call, used in stages 0 and 1. A socket transport is out of scope until it
is needed for external actors.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class Transport(ABC):
    @abstractmethod
    def call(self, actor_id: int, nr: int, *args: Any) -> tuple[Any, int]:
        """One kernel call made by `actor_id`. Returns `(result, pending_signals)`."""


class InProc(Transport):
    def __init__(self, kernel) -> None:
        self.kernel = kernel
        self.call = kernel.syscall  # same signature; skips one Python frame per call

    def call(self, actor_id: int, nr: int, *args: Any) -> tuple[Any, int]:  # pragma: no cover (shadowed)
        return self.kernel.syscall(actor_id, nr, *args)
