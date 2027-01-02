"""What applications send and get back: one query class, one response class (AIOS App. B.1)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from spatialos.kernel import errno

KINDS = ("space", "state", "storage", "device", "simulate", "access")

EIO = 5            # the module failed; the reason is in the log of the OS
ETIME = 62         # not served within the time limit, or no free start up to latest_start
ECANCELED = 125    # taken back by the caller, or the caller ended
errno.NAMES.update({EIO: "EIO", ETIME: "ETIME", ECANCELED: "ECANCELED"})


@dataclass(slots=True)
class Query:
    kind: str                                      # one of KINDS: the module that answers
    op: str
    args: dict = field(default_factory=dict)
    agent: int = 0
    vendor: int = 0                                # set by the OS: the one the agent connected for


@dataclass(slots=True)
class Response:
    status: int                                    # 0, or a negative errno
    result: Any = None
    signals: int = 0                               # bit set of spatialos.kernel.signals, given once
    waited_steps: int = 0
