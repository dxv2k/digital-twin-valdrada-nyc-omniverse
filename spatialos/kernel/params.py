"""The kernel's tunables. No defaults in code: every value comes from the config file (spec section 0).

Build one with `spatialos.config.kernel_params(cfg)`.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DroneClass:
    """What a registered drone of the class may do (register(), DESIGN 10.3)."""
    ceiling_m: float
    max_wind_mps: float
    payload: int                  # parcels


@dataclass(frozen=True)
class KernelParams:
    tick_s: float                 # TICK_S, seconds per kernel tick
    scheduler: str                # "counter" | "fcfs"
    priority: int                 # default actor priority
    counter: int                  # default actor counter
    link_timeout: int             # LINK_TIMEOUT, ticks
    conform_grace: int            # CONFORM_GRACE, ticks
    clear_ticks: int              # CLEAR_TICKS
    uncovered_timeout: int        # UNCOVERED_TIMEOUT, ticks
    reap_ttl: int                 # REAP_TTL, ticks
    assoc_gate_m: float           # ASSOC_GATE
    track_ttl: int                # TRACK_TTL, ticks
    hold_ttl: int                 # HOLD_TTL, ticks
    hold_release_after: int       # hold(): previous claim released from now + this
    contingency_r0_m: float       # R = r0 + v_max * tick_s * (now - last_seen)
    contingency_r_max_m: float    # R_MAX
    contingency_by_report: bool   # R and its centre from the last own report only, radar left out
    contingency_horizon: int      # contingency volume valid now .. now + this
    v_max: float                  # V_MAX, m/s
    claims_per_tick: int          # CLAIMS_PER_TICK
    claim_budget_s: float         # CLAIM_BUDGET_S, wall seconds
    max_conflicts_reported: int   # conflicts() returns the first this-many
    tracks_region_max_m: float    # read('/city/tracks', region): largest box side
    committed_max_hspeed: float   # COMMITTED inference threshold, m/s
    on_pad_max_m: float           # on a pad above layer 0: at most this far from the pad's own height
    event_buffer: int             # event lines buffered before an automatic flush
    free_layers: tuple
    classes: dict[str, DroneClass] = field(default_factory=dict)   # by name; empty = nobody can register
