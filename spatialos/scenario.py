"""Trip generation for a scenario (spec 9.4; DESIGN.md 7 and 9)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np

# smallest batch of random pad pairs drawn at once: a batch this size with no valid pair means there is none
_MIN_DRAW = 10_000


@dataclass
class Flight:
    fid: int
    t_spawn: int
    origin_pad: int
    dest_pad: int
    origin: tuple
    dest: tuple
    operator: int


def generate_trips(cfg, pads: np.ndarray, unimpeded_time: Callable[[tuple, tuple], float],
                   rng: np.random.Generator) -> list[Flight]:
    """Flights of one run, in spawn order.

    pads: (P, 3) pad positions in metres. `unimpeded_time(origin, dest)` gives a trip's duration in seconds.
    Trips are random pairs of distinct pads at least `trip_min_m` apart (horizontally). Arrivals are a Poisson
    process over warm-up + measured time with rate = airborne_target / mean trip duration (Little's law).
    """
    sc = cfg.scenario
    airborne_target = float(sc.airborne_target)
    trip_min_m = float(sc.trip_min_m)
    horizon_s = float(sc.warmup_s) + float(sc.measure_s)
    n_sample = int(sc.duration_sample)
    tick_s = float(cfg.time.tick_s)
    n_operators = int(cfg.actor.n_operators)

    pads = np.asarray(pads, dtype=np.float64)
    xy = pads[:, :2]
    positions = [tuple(p) for p in pads.tolist()]

    def sample_pairs(n: int) -> tuple[np.ndarray, np.ndarray]:
        origins, dests = [np.empty(0, np.int64)], [np.empty(0, np.int64)]
        have = 0
        while have < n:
            m = max(2 * (n - have), _MIN_DRAW)
            o = rng.integers(0, len(pads), m)
            d = rng.integers(0, len(pads), m)
            diff = xy[o] - xy[d]
            ok = (o != d) & (np.einsum("ij,ij->i", diff, diff) >= trip_min_m * trip_min_m)
            if not ok.any():
                raise ValueError(f"no two pads are at least {trip_min_m} m apart")
            origins.append(o[ok])
            dests.append(d[ok])
            have += len(origins[-1])
        return np.concatenate(origins)[:n], np.concatenate(dests)[:n]

    o, d = sample_pairs(n_sample)
    mean_s = math.fsum(unimpeded_time(positions[i], positions[j]) for i, j in zip(o.tolist(), d.tolist())) / n_sample
    n = int(rng.poisson(airborne_target / mean_s * horizon_s))
    # a Poisson process conditioned on its count: sorted uniform arrival times
    spawn = np.sort(rng.integers(1, int(round(horizon_s / tick_s)) + 1, n))
    o, d = sample_pairs(n)
    return [
        Flight(fid, t, i, j, positions[i], positions[j], fid % n_operators)
        for fid, (t, i, j) in enumerate(zip(spawn.tolist(), o.tolist(), d.tolist()), start=1)
    ]
