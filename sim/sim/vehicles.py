"""Vehicle palette & headless bounds helpers (mirrors `sim/sim/vehicles.js`)."""
from __future__ import annotations

from typing import Callable

from core.env.runtime import flag_on

VH13 = flag_on("vh13", True)


def fleet_color(rnd: Callable[[], float]) -> int:
    r = rnd()
    if r < 0.17:
        return 0xF7B500
    if r < 0.37:
        return 0x1A1C1F
    if r < 0.50:
        return 0xE8E8E6
    if r < 0.63:
        return 0x9AA0A4
    if r < 0.76:
        return 0x5B6165
    if r < 0.85:
        return 0x35404E
    if r < 0.91:
        return 0x6E1F1F
    if r < 0.96:
        return 0x274A30
    return 0x7A5B28
