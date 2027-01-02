"""The reservation table of the space core: the PoC's, with what the search for a start needs to be quick."""
from __future__ import annotations

import numpy as np

from spatialos.kernel.space_table import DictSpaceTable

BLOCK = 64         # cells per bit of SpaceTable.bits


class SpaceTable(DictSpaceTable):
    """The PoC's table that also knows when space in a cell was last given back before its time. Without that, a
    start that was taken stays taken, and a waiting reservation need not search again."""

    def __init__(self, grid, static, max_conflicts: int) -> None:
        super().__init__(grid, static, max_conflicts)
        self.step = 0
        self.freed = np.full(grid.n_voxels, -1, dtype=np.int32)    # cell -> step
        self.until = np.zeros(grid.n_voxels, dtype=np.int32)       # cell -> no stored interval ends later than this
        self._new: list[int] = []                  # cells freed since the last freed_bits()

    def bits(self, vids: np.ndarray) -> int:
        """The cells as a bit set of blocks of BLOCK cells: two sets of cells without a common bit are disjoint."""
        mask = np.zeros(self.freed.size // BLOCK + 1, dtype=bool)
        mask[vids // BLOCK] = True
        return int.from_bytes(np.packbits(mask).tobytes(), "big")

    def freed_bits(self) -> int:
        """Blocks with a cell that was given back since the last call."""
        new, self._new = self._new, []
        return self.bits(np.array(new, dtype=np.int64)) if new else 0

    def _mark(self, claim_id: int) -> None:
        own = self._own.get(claim_id)
        if own:
            self.freed[np.fromiter(own, dtype=np.int64, count=len(own))] = self.step
            self._new.extend(own)

    def insert(self, claim_id, volumes):
        np.maximum.at(self.until, self._vids(volumes), volumes[:, 4])
        super().insert(claim_id, volumes)

    def take(self, claim_id, volumes, protected=None, allied=(), where=None):
        np.maximum.at(self.until, self._vids(volumes), volumes[:, 4])
        return super().take(claim_id, volumes, protected, allied, where)

    def remove(self, claim_id):
        self._mark(claim_id)
        return super().remove(claim_id)

    def remove_from(self, claim_id, from_tick):
        self._mark(claim_id)
        return super().remove_from(claim_id, from_tick)

    def remove_until(self, claim_id, box, until):
        self._mark(claim_id)
        return super().remove_until(claim_id, box, until)

    def _take_row(self, cid, vid, t0, t1, protected, cut, where=None):
        self.freed[vid] = self.step                # it may cut a longer interval
        self._new.append(vid)
        super()._take_row(cid, vid, t0, t1, protected, cut, where)
