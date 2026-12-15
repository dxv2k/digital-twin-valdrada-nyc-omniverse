"""Traffic signal timing (mirrors `sim/sim/signals.js`)."""
from __future__ import annotations

CYCLE = 40.0
_HALF = 20.0
_GREEN = 15.0
_AMBER = 3.0


def signal_state(t: float, serves_ew: bool) -> str:
    """Return 'G' | 'A' | 'R' for an approach at cycle time `t`."""
    p = (t % CYCLE) - (_HALF if serves_ew else 0.0)
    if p < 0.0:
        p += CYCLE
    if p < _GREEN:
        return "G"
    if p < _GREEN + _AMBER:
        return "A"
    return "R"


def walk_time_left(t: float, serves_ew: bool) -> float:
    """Seconds of WALK/clearance left on the crossing axis (`G` or `A`)."""
    p = (t % CYCLE) - (_HALF if serves_ew else 0.0)
    if p < 0.0:
        p += CYCLE
    return max(0.0, _GREEN + _AMBER - p)
