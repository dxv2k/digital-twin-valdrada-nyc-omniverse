"""Stage 0 synthetic city and pad placement (spec 3 "Static obstacles", 9.4; DESIGN.md W6)."""
from __future__ import annotations

import math

import numpy as np

from spatialos.grid import Grid, load_static_occupancy


def generate_city(cfg, grid: Grid, rng: np.random.Generator) -> np.ndarray:
    """Random box buildings, added until `city.coverage` of the ground voxels is under one.
    Returns static bool [NX, NY, NZ]; a voxel is static if a building occupies any part of it."""
    city = cfg["city"]
    h_min, h_max = float(city["height_min_m"]), float(city["height_max_m"])
    side_min, side_max = float(city["box_min_m"]), float(city["box_max_m"])
    nx, ny, nz = grid.shape
    sx, sy, sz = grid.voxel_size
    size_x, size_y, _ = grid.size_m

    top = np.zeros((nx, ny), np.int32)  # number of static layers of each column
    target = math.ceil(float(city["coverage"]) * nx * ny)
    covered = 0
    while covered < target:
        u_w, u_d, u_x, u_y, u_h = rng.random(5).tolist()
        w = side_min + u_w * (side_max - side_min)
        d = side_min + u_d * (side_max - side_min)
        x = u_x * (size_x - w)
        y = u_y * (size_y - d)
        layers = min(nz, math.ceil((h_min + u_h * (h_max - h_min)) / sz))
        footprint = top[int(x // sx):math.ceil((x + w) / sx), int(y // sy):math.ceil((y + d) / sy)]
        covered += footprint.size - np.count_nonzero(footprint)
        np.maximum(footprint, layers, out=footprint)
    return np.arange(nz) < top[:, :, None]


def place_pads(cfg, grid: Grid, static: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """(P, 3) pad positions: voxel centres (z = 0) of free ground voxels, pairwise at least
    `scenario.pad_min_sep_m` apart. Raises ValueError when `scenario.n_pads` do not fit. A city file made from USD
    also says which ground cells are open land (`pad_ok`, spatialos/isaac/voxelize_usd.py); the others are not used."""
    n_pads = int(cfg["scenario"]["n_pads"])
    min_sep = float(cfg["scenario"]["pad_min_sep_m"])
    open_ground = ~static[:, :, grid.ground_layer]
    path = cfg["city"]["static_occupancy"]
    if path:
        with np.load(path) as f:
            if "pad_ok" in f:
                open_ground &= f["pad_ok"]
    free = np.argwhere(open_ground)
    free = free[rng.permutation(len(free))]
    xy = (free + 0.5) * np.array([grid.sx, grid.sy])

    # Greedy in random order. Cells are `min_sep` wide, so a pad too close is in one of 3 x 3 cells.
    cells: dict[tuple[int, int], list[tuple[float, float]]] = {}
    pads: list[tuple[float, float, float]] = []
    min_sep2 = min_sep * min_sep
    for x, y in xy.tolist():
        if len(pads) == n_pads:
            break
        cx, cy = int(x // min_sep), int(y // min_sep)
        if any(
            (x - px) ** 2 + (y - py) ** 2 < min_sep2
            for i in (cx - 1, cx, cx + 1)
            for j in (cy - 1, cy, cy + 1)
            for px, py in cells.get((i, j), ())
        ):
            continue
        cells.setdefault((cx, cy), []).append((x, y))
        pads.append((x, y, 0.0))
    if len(pads) < n_pads:
        raise ValueError(f"only {len(pads)} of {n_pads} pads fit with {min_sep} m separation")
    return np.array(pads).reshape(-1, 3)


def load_or_generate_city(cfg, grid: Grid, rng: np.random.Generator) -> np.ndarray:
    """`city.static_occupancy` (a static_occupancy.npz path) if set, else a generated city."""
    path = cfg["city"]["static_occupancy"]
    if path:
        return load_static_occupancy(path, grid)[0]
    return generate_city(cfg, grid, rng)
