"""Voxel grid maths and the Volume4D type (spec section 3, 4.2).

Coordinates: metres, east-north-up, z up, origin at the south-west ground corner of the world.
Voxel index (ix, iy, iz); packed id  vid = (ix * NY + iy) * NZ + iz.

Pure Python + numpy: imported by the kernel, the library, the world and the evaluator alike.

Volumes travel in one of two equivalent forms:
  * `Volume4D(ix, iy, iz, t0, t1)`: one voxel over the half-open tick interval [t0, t1), t0 < t1.
  * a "volume array": `np.ndarray` of shape (N, 5), dtype int32, columns ix, iy, iz, t0, t1.
`as_volume_array` accepts either form (a list of Volume4D / 5-tuples, or an array) and returns the array form.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, NamedTuple, Sequence

import numpy as np


class Volume4D(NamedTuple):
    ix: int
    iy: int
    iz: int
    t0: int
    t1: int


VOLUME_DTYPE = np.int32


def as_volume_array(volumes) -> np.ndarray:
    """List of Volume4D / 5-tuples, or an (N, 5) integer array -> (N, 5) int32 array.

    Raises ValueError when the shape is wrong or a value is not an integer.
    """
    if isinstance(volumes, np.ndarray):
        arr = volumes
        if arr.dtype.kind not in "iu":
            raise ValueError("volume array must be an integer array")
    else:
        rows = list(volumes)
        for r in rows:
            if len(r) != 5 or not all(isinstance(v, (int, np.integer)) and not isinstance(v, bool) for v in r):
                raise ValueError("a volume is five integers (ix, iy, iz, t0, t1)")
        arr = np.array(rows, dtype=np.int64).reshape(-1, 5)
    if arr.ndim != 2 or arr.shape[1] != 5:
        raise ValueError("volume array must have shape (N, 5)")
    return np.ascontiguousarray(arr, dtype=VOLUME_DTYPE)


def as_volume_list(arr: np.ndarray) -> list[Volume4D]:
    return [Volume4D(*row) for row in np.asarray(arr).tolist()]


@dataclass(frozen=True)
class Grid:
    nx: int
    ny: int
    nz: int
    sx: float
    sy: float
    sz: float
    ground_layer: int = 0
    column_layers: tuple[int, ...] = ()
    cruise_layers: tuple[int, ...] = ()
    free_layers: tuple[int, ...] = ()

    @classmethod
    def from_cfg(cls, grid_cfg) -> "Grid":
        """`grid_cfg` is the `grid:` mapping of the config. The world size must be a whole number of voxels."""
        sx, sy, sz = (float(v) for v in grid_cfg["voxel_size_m"])
        wx, wy, wz = (float(v) for v in grid_cfg["world_size_m"])
        n = []
        for w, s in ((wx, sx), (wy, sy), (wz, sz)):
            k = round(w / s)
            if k < 1 or abs(k * s - w) > 1e-6:
                raise ValueError(f"world size {w} m is not a whole number of {s} m voxels")
            n.append(int(k))
        return cls(
            n[0], n[1], n[2], sx, sy, sz,
            ground_layer=int(grid_cfg["ground_layer"]),
            column_layers=tuple(int(v) for v in grid_cfg["column_layers"]),
            cruise_layers=tuple(int(v) for v in grid_cfg["cruise_layers"]),
            free_layers=tuple(int(v) for v in grid_cfg["free_layers"]),
        )

    # ---- sizes
    @property
    def shape(self) -> tuple[int, int, int]:
        return (self.nx, self.ny, self.nz)

    @property
    def n_voxels(self) -> int:
        return self.nx * self.ny * self.nz

    @property
    def size_m(self) -> tuple[float, float, float]:
        return (self.nx * self.sx, self.ny * self.sy, self.nz * self.sz)

    @property
    def voxel_size(self) -> tuple[float, float, float]:
        return (self.sx, self.sy, self.sz)

    # ---- scalar conversions (plain Python numbers; use these in per-actor code)
    def vid(self, ix: int, iy: int, iz: int) -> int:
        return (ix * self.ny + iy) * self.nz + iz

    def unvid(self, vid: int) -> tuple[int, int, int]:
        q, iz = divmod(vid, self.nz)
        ix, iy = divmod(q, self.ny)
        return ix, iy, iz

    def voxel_of(self, x: float, y: float, z: float) -> tuple[int, int, int]:
        """Index of the voxel containing the point. Not clamped: may lie outside the world."""
        return (int(x // self.sx), int(y // self.sy), int(z // self.sz))

    def center(self, ix: int, iy: int, iz: int) -> tuple[float, float, float]:
        return ((ix + 0.5) * self.sx, (iy + 0.5) * self.sy, (iz + 0.5) * self.sz)

    def in_bounds(self, ix: int, iy: int, iz: int) -> bool:
        return 0 <= ix < self.nx and 0 <= iy < self.ny and 0 <= iz < self.nz

    def layer_center_z(self, iz: int) -> float:
        return (iz + 0.5) * self.sz

    def cruise_layer_for_heading(self, heading_deg: float) -> int:
        """Heading clockwise from north (+y), degrees. Sector k = [90k, 90k + 90) -> cruise_layers[k]."""
        k = int((heading_deg % 360.0) // 90.0) % len(self.cruise_layers)
        return self.cruise_layers[k]

    # ---- vectorised conversions
    def voxels_of(self, pos: np.ndarray) -> np.ndarray:
        """(N, 3) float positions -> (N, 3) int64 voxel indices (not clamped)."""
        pos = np.asarray(pos, dtype=np.float64)
        return np.floor(pos / np.array([self.sx, self.sy, self.sz])).astype(np.int64)

    def centers(self, idx: np.ndarray) -> np.ndarray:
        """(N, 3) int voxel indices -> (N, 3) float voxel centres."""
        return (np.asarray(idx, dtype=np.float64) + 0.5) * np.array([self.sx, self.sy, self.sz])

    def vids(self, idx: np.ndarray) -> np.ndarray:
        """(N, >=3) int voxel indices (columns ix, iy, iz first) -> (N,) int64 packed ids."""
        idx = np.asarray(idx)
        return (idx[:, 0].astype(np.int64) * self.ny + idx[:, 1]) * self.nz + idx[:, 2]

    def unvids(self, vids: np.ndarray) -> np.ndarray:
        vids = np.asarray(vids, dtype=np.int64)
        q, iz = np.divmod(vids, self.nz)
        ix, iy = np.divmod(q, self.ny)
        return np.stack([ix, iy, iz], axis=1)

    def in_bounds_mask(self, idx: np.ndarray) -> np.ndarray:
        idx = np.asarray(idx)
        return (
            (idx[:, 0] >= 0) & (idx[:, 0] < self.nx)
            & (idx[:, 1] >= 0) & (idx[:, 1] < self.ny)
            & (idx[:, 2] >= 0) & (idx[:, 2] < self.nz)
        )


def heading_deg(origin_xy: Sequence[float], dest_xy: Sequence[float]) -> float:
    """Heading of the straight line origin -> destination, degrees clockwise from north (+y), in [0, 360)."""
    dx = dest_xy[0] - origin_xy[0]
    dy = dest_xy[1] - origin_xy[1]
    return float(np.degrees(np.arctan2(dx, dy)) % 360.0)


# ---- static_occupancy.npz (spec 3): keys occ, origin, voxel_size

def save_static_occupancy(path, occ: np.ndarray, grid: Grid, origin: Iterable[float] = (0.0, 0.0, 0.0)) -> None:
    occ = np.asarray(occ, dtype=bool)
    if occ.shape != grid.shape:
        raise ValueError(f"occ shape {occ.shape} != grid shape {grid.shape}")
    np.savez_compressed(
        path,
        occ=occ,
        origin=np.asarray(list(origin), dtype=np.float64),
        voxel_size=np.asarray(grid.voxel_size, dtype=np.float64),
    )


def load_static_occupancy(path, grid: Grid | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Returns (occ bool [NX, NY, NZ], origin (3,), voxel_size (3,)). With `grid`, checks shape and voxel size."""
    with np.load(path) as f:
        occ = f["occ"].astype(bool)
        origin = f["origin"].astype(np.float64)
        voxel_size = f["voxel_size"].astype(np.float64)
    if grid is not None:
        if occ.shape != grid.shape:
            raise ValueError(f"static occupancy shape {occ.shape} != grid shape {grid.shape}")
        if not np.allclose(voxel_size, grid.voxel_size):
            raise ValueError(f"static occupancy voxel size {voxel_size} != grid voxel size {grid.voxel_size}")
    return occ, origin, voxel_size
