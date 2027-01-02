"""Fixed table sizes of the kernel (spec section 4). Tables never grow: a full table returns -EAGAIN.

The module constants are the spec defaults. `Limits` carries them into a kernel instance so that a test
(or a `limits:` mapping in a config file) can run with smaller tables.
"""
from __future__ import annotations

from dataclasses import dataclass

NR_ACTORS = 16384              # actor table slots; slot 0 unused, slot 1 = init
NR_OPEN = 20                   # claim descriptors per actor
NR_CLAIMS = 65536              # claim table slots; slot 0 unused
MAX_VOLUMES_PER_CLAIM = 4096
MAX_HORIZON = 3600             # ticks ahead of `now`
MAX_SERIAL = 64                # characters of the serial in register()
NR_NAMES = 8192
NR_TRACKS = 32768
NR_INTERVALS = 8_388_608       # space table: stored intervals; user claims beyond it are refused at decision

INIT = 1                       # actor id of the authority, created at boot
STATIC = -1                    # SpaceTable.occupied_at() result for a static voxel


@dataclass(frozen=True)
class Limits:
    nr_actors: int = NR_ACTORS
    nr_open: int = NR_OPEN
    nr_claims: int = NR_CLAIMS
    max_volumes_per_claim: int = MAX_VOLUMES_PER_CLAIM
    max_horizon: int = MAX_HORIZON
    nr_names: int = NR_NAMES
    nr_tracks: int = NR_TRACKS
    nr_intervals: int = NR_INTERVALS
