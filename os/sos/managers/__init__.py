"""The managers of the Spatial OS: context, memory, storage, device, access."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Callable, Iterable, Optional


def mount_managers(os, storage=None, quota: int = 1_000_000, privileges: Optional[dict[int, Iterable[str]]] = None,
                   operator: Optional[Callable] = None) -> SimpleNamespace:
    """Mounts all of them, before the first reservation. `storage`: another storage manager than the OS's own.
    Policy rr_slice has mounted its context manager already."""
    from sos.managers.access import STATE_OPS, AccessManager, auto_operator
    from sos.managers.context import OPS, ContextManager
    from sos.managers.device import DeviceManager
    from sos.managers.memory import MemoryManager

    if storage is None:
        storage = os.module("storage")
    contexts = os.module("state", "restore")
    if contexts is None:
        contexts = ContextManager(os)
        os.mount("state", contexts, ops=OPS)
    memory = MemoryManager(os, storage, quota)
    os.mount("state", memory, ops=("memory",))
    os.mount("storage", storage)
    device = DeviceManager(os)
    os.mount("device", device)
    access = AccessManager(os, privileges, operator or auto_operator, storage)
    os.mount("access", access)
    os.mount("state", access, ops=STATE_OPS)
    return SimpleNamespace(context=contexts, memory=memory, storage=storage, device=device, access=access)
