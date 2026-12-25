"""The space table: who holds which voxel when (spec 4.3).

`SpaceTable` is the interface, so the implementation can be replaced later. The version 0.1
implementation (`DictSpaceTable`, in this file) is deliberately the simplest thing:
`dict[vid] -> list[(t0, t1, claim_id)]`, each list sorted by t0, overlap test by bisection, plus the
`static` array. Section 10 of the spec measures it.

Invariant: inside one voxel the stored intervals are pairwise disjoint in time, so every (voxel, tick)
has at most one owner. All tick intervals are half-open [t0, t1).

Volumes are passed as an (N, 5) int32 array, columns ix, iy, iz, t0, t1 (spatialos.grid.as_volume_array).
Callers validate bounds first: every method may assume the voxels lie inside the grid.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Collection, Optional, Union

import numpy as np

Interval = tuple  # (vid, t0, t1)


class SpaceTable(ABC):
    # ---- spec 4.3 ------------------------------------------------------------------------------
    @abstractmethod
    def conflicts(self, volumes: np.ndarray,
                  ignore_claim: Union[int, Collection[int], None] = None) -> list[Interval]:
        """Stored intervals of other claims, and static voxels, that overlap `volumes`.

        Returns `(vid, t0, t1)` of each conflicting *requested* volume, the first
        `max_conflicts` (16) only; an empty list means no conflict. Stops searching once the limit is
        reached. `ignore_claim`: a claim id, or a collection of claim ids, whose intervals do not count.
        """

    @abstractmethod
    def insert(self, claim_id: int, volumes: np.ndarray) -> None:
        """Stores the volumes for `claim_id`. The caller has checked there is no conflict. Rows of the same
        claim that touch or overlap in one voxel may be merged."""

    @abstractmethod
    def remove(self, claim_id: int) -> int:
        """Drops every interval of the claim (frozen or not). Returns how many were dropped."""

    @abstractmethod
    def expire(self, now: int) -> list[int]:
        """Drops intervals with t1 <= now, unless their claim is frozen. Returns the ids of claims that
        have no interval left after this call (each id once, ascending)."""

    @abstractmethod
    def freeze(self, claim_id: int) -> None:
        """Intervals of this claim never expire by time."""

    @abstractmethod
    def unfreeze(self, claim_id: int) -> None:
        """Undo `freeze`; intervals already past are dropped by the next `expire`."""

    @abstractmethod
    def occupied_at(self, vid: int, t: int) -> int:
        """claim id holding the voxel at tick t, `limits.STATIC` (-1) for a static voxel, or 0 if free."""

    @abstractmethod
    def size(self) -> int:
        """Number of stored intervals."""

    # ---- needed by release(from_tick), hold (5.3), contingency (5.4), EMERGENCY (7) ----------------
    @abstractmethod
    def overlapping(self, volumes: np.ndarray,
                    ignore_claim: Union[int, Collection[int], None] = None) -> dict[int, int]:
        """Every other claim with an interval overlapping `volumes`: `{claim_id: overlapping intervals}`.
        Static voxels are reported under key `limits.STATIC`. No limit of 16 here."""

    @abstractmethod
    def take(self, claim_id: int, volumes: np.ndarray,
             protected: Optional[Collection[int]] = None) -> dict[int, int]:
        """Inserts `volumes` for `claim_id`, taking the space from whoever holds it.

        - Parts of other claims' intervals that overlap are cut out of them (an interval may be trimmed
          or split in two). Returns `{other_claim_id: number of its intervals that were cut}`.
        - Intervals of claims in `protected`, and static voxels, are never cut: the new volume is clipped
          around them instead (so it may be stored as several pieces, or not at all).
        - Intervals of `claim_id` itself are merged with the new ones.
        """

    @abstractmethod
    def remove_from(self, claim_id: int, from_tick: int) -> int:
        """Drops the claim's intervals with t0 >= from_tick (spec 5, release(cd, from_tick)). Returns the count."""

    @abstractmethod
    def volumes_of(self, claim_id: int) -> np.ndarray:
        """The claim's remaining intervals as an (N, 5) int32 volume array, sorted by (t0, vid)."""

    @abstractmethod
    def count_of(self, claim_id: int) -> int:
        """Number of intervals the claim still holds."""

    @abstractmethod
    def span_of(self, claim_id: int) -> tuple[int, int]:
        """(min t0, max t1) over the claim's remaining intervals; (0, 0) if it has none."""
