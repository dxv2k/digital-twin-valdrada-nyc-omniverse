"""Trips per hour between the edges and subway entrances of the area, fitted to the 17 daily counts.

    uv run --group crowd python -m spatialos.crowd.demand --area out/crowd/area.pkl --out out/crowd/demand.npz

There is no origin-destination and no hourly data. Trips are the ones closest to a gravity prior (in relative entropy) whose
paths add up to the counts, and whose number is the Alliance's number of visitors: trips = prior * exp(sum over places of
path passes * multiplier + one more multiplier for all). People who pass no count place are left out: nothing is known of
them, so 6th Avenue and most side streets stay emptier than they are.
Leave-one-out: fit on 16 places, predict the 17th.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapely
from scipy import ndimage

from spatialos.crowd import area as area_mod
from spatialos.crowd.frame import ALONG_U, DAILY, NAMES, PLACES
from spatialos.crowd.routes import CELL, VARIANTS, Grid, fields, raster

HOURS = 24.0                    # hourly flow = daily / 24: the Alliance publishes no hours
MIN_TRIP_M = 60.0
TRIP_M = 400.0                  # length scale of the gravity prior
SUBWAY_WEIGHT = 4.0             # a subway entrance attracts like this many metres of sidewalk at the edge
VISITORS = 243870.0             # people per day in the district, November 2026 (Times Square Alliance)
SIGMA = 0.01                    # stiffness of the fit: relative error left at a place whose multiplier is 1


@dataclass
class Gates:
    nodes: list[np.ndarray]     # raster nodes of each gate
    at: np.ndarray              # (G, 2) middle
    weight: np.ndarray          # metres of sidewalk
    subway: np.ndarray          # bool


def gates(grid: Grid, subways: np.ndarray) -> Gates:
    """Where sidewalks leave the box, and the subway entrances."""
    nodes, at, weight, subway = [], [], [], []
    for axis, end in ((0, 0), (0, -1), (1, 0), (1, -1)):
        line = grid.node.take(end, axis)
        label, n = ndimage.label(line >= 0)
        for k in range(1, n + 1):
            ids = line[label == k]
            if len(ids) * CELL >= 1.5:
                nodes.append(ids); at.append(grid.at[ids].mean(0)); weight.append(len(ids) * CELL); subway.append(False)
    for s in subways:
        d = np.hypot(*(grid.at - s).T)
        near = np.flatnonzero(d < min(max(d.min() + 1.5, 2.5), 8.0))
        if len(near):
            nodes.append(near); at.append(grid.at[near].mean(0)); weight.append(SUBWAY_WEIGHT); subway.append(True)
    return Gates(nodes, np.array(at), np.array(weight), np.array(subway))


def count_lines(walkable: shapely.Polygon) -> np.ndarray:
    """(17, 2, 2) the line across the sidewalk or plaza at each place, from edge to edge."""
    out = []
    for p, along_u in zip(PLACES, ALONG_U):
        across = np.array([0.0, 1.0]) if along_u else np.array([1.0, 0.0])
        q = np.array(shapely.shortest_line(walkable, shapely.Point(p)).coords)[0] if not walkable.contains(shapely.Point(p)) else p
        cut = walkable.intersection(shapely.LineString([q - 40 * across, q + 40 * across]))
        parts = [np.array(c.coords) for c in shapely.get_parts(cut) if c.length > 0.5]
        best = min(parts, key=lambda c: shapely.LineString(c).distance(shapely.Point(p)))
        lo, hi = best[0] @ across, best[-1] @ across
        for _ in parts:                                       # a pole on the line does not end the sidewalk
            for c in parts:
                a, b = sorted((c[0] @ across, c[-1] @ across))
                if a < hi + 1.0 and b > lo - 1.0:
                    lo, hi = min(lo, a), max(hi, b)
        rest = q - (q @ across) * across
        out.append([rest + lo * across, rest + hi * across])
    return np.array(out)


def crossings(a: np.ndarray, b: np.ndarray, lines: np.ndarray) -> np.ndarray:
    """(N, L) signed: +1 where the step a -> b (N, 2) passes a line northward (or eastward on 42nd Street), -1 backward."""
    out = np.zeros((len(a), len(lines)), np.int8)
    for k, (p, q) in enumerate(lines):
        axis = 0 if ALONG_U[k] else 1                         # the coordinate that changes when somebody passes
        s0, s1 = a[:, axis] - p[axis], b[:, axis] - p[axis]
        hit = (s0 < 0) != (s1 < 0)
        if hit.any():
            f = s0[hit] / (s0[hit] - s1[hit])
            other = a[hit, 1 - axis] + f * (b[hit, 1 - axis] - a[hit, 1 - axis])
            lo, hi = sorted((p[1 - axis], q[1 - axis]))
            out[hit, k] = np.where((other >= lo) & (other <= hi), np.where(s1[hit] >= 0, 1, -1), 0)
    return out


def passes(grid: Grid, g: Gates, nxt: np.ndarray, lines: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(passes (V, G, G, 17) of the walk from gate i to gate j, its length (V, G, G) in metres)."""
    n = len(g.nodes)
    start = np.array([ids[len(ids) // 2] for ids in g.nodes])
    count = np.zeros((VARIANTS, n, n, len(lines)), np.float32)
    length = np.zeros((VARIANTS, n, n))
    for v in range(VARIANTS):
        at = np.repeat(start[:, None], n, 1)                  # (origin, destination)
        goal = np.broadcast_to(np.arange(n), (n, n))
        while True:
            to = nxt[v][goal, at]
            move = to != at
            if not move.any():
                break
            a, b = grid.at[at[move]], grid.at[to[move]]
            count[v][move] += np.abs(crossings(a, b, lines))
            length[v][move] += np.hypot(*(b - a).T)
            at = to
    return count, length


def fit(prior: np.ndarray, use: np.ndarray, target: np.ndarray, sigma: float = SIGMA) -> np.ndarray:
    """Trips (T,) closest to `prior` in relative entropy with use.T @ trips = target within `sigma`. The dual has one
    multiplier per count place and is convex."""
    soft = sigma * target                                     # a multiplier of 1 leaves the relative error `sigma`
    m = np.zeros(use.shape[1])

    def value(m):
        return (prior * np.exp(np.minimum(use @ m, 50))).sum() - target @ m + 0.5 * soft @ m**2

    now = value(m)
    for _ in range(200):                                      # Newton with step halving: 17 unknowns
        x = prior * np.exp(np.minimum(use @ m, 50))
        slope = use.T @ x - target + soft * m
        if np.abs(slope / target).max() < 1e-6:
            break
        step = np.linalg.solve((use * x[:, None]).T @ use + np.diag(soft), -slope)
        t = 1.0
        while (then := value(m + t * step)) > now + 1e-4 * t * slope @ step and t > 1e-9:
            t *= 0.5
        m, now = m + t * step, then
    else:
        raise RuntimeError("the fit of the trips did not converge")
    return prior * np.exp(use @ m)


def gravity(g: Gates, length: np.ndarray, use: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Prior trips (G, G) per hour: weight x weight x exp(-length / TRIP_M), scaled to the sum of the counts."""
    x = np.outer(g.weight, g.weight) * np.exp(-length / TRIP_M)
    x[length < MIN_TRIP_M] = 0
    return x * target.sum() / (use * x[..., None]).sum()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--area", type=Path, default=Path("out/crowd/area.pkl"))
    p.add_argument("--out", type=Path, default=Path("out/crowd/demand.npz"))
    args = p.parse_args()
    area = area_mod.load(args.area)
    grid = raster(area)
    g = gates(grid, area.subways)
    print(f"{len(grid.at)} cells of {CELL} m, {len(g.nodes)} gates ({g.subway.sum()} subway entrances)")
    lines = count_lines(area.walkable)
    nxt, _ = fields(grid, area, g.nodes)
    count, length = passes(grid, g, nxt, lines)
    use, length = count.mean(0), length.mean(0)               # everybody takes one of the variants with equal chance
    target = DAILY / HOURS
    prior = gravity(g, length, use, target)
    keep = (prior > 0) & (use.sum(-1) >= 0.5)
    U, P = use[keep], prior[keep] * VISITORS / HOURS / prior[keep].sum()

    def solve(o):
        return fit(P, np.column_stack([U[:, o], np.ones(len(U))]), np.r_[target[o], VISITORS / HOURS])

    trips = np.zeros_like(prior)
    trips[keep] = solve(np.arange(17))
    fitted = U.T @ trips[keep]
    left_out = np.array([U[:, k] @ solve(np.flatnonzero(np.arange(17) != k)) for k in range(17)])
    near = np.empty(17)                                       # the deck's rule: neighbours weighted by 1 / distance^2
    for k in range(17):
        o = np.arange(17) != k
        w = 1 / ((PLACES[o] - PLACES[k]) ** 2).sum(1)
        near[k] = (w * target[o]).sum() / w.sum()
    err = lambda x: np.abs(x - target) / target
    print(f"{'place':28s} {'width m':>7s} {'counted/h':>9s} {'fitted/h':>9s} {'left out/h':>10s} {'error':>6s} {'rule':>6s}")
    for k, name in enumerate(NAMES):
        print(f"{name:28s} {np.ptp(lines[k], 0).max():7.1f} {target[k]:9.0f} {fitted[k]:9.0f} {left_out[k]:10.0f} {err(left_out)[k]:6.0%} {err(near)[k]:6.0%}")
    print(f"median error: fitted {np.median(err(fitted)):.1%}, left out {np.median(err(left_out)):.0%}, distance rule {np.median(err(near)):.0%}, "
          f"average of the others {np.median(err((target.sum() - target) / 16)):.0%}; prior only {np.median(err(U.T @ P)):.0%}")
    print(f"{trips.sum():.0f} trips per hour, mean length {(trips * length).sum() / trips.sum():.0f} m, {(trips * length).sum() / 3600 / 1.34:.0f} people walking at once at 1.34 m/s")
    np.savez_compressed(args.out, trips=trips, lines=lines, fitted=fitted, left_out=left_out, rule=near, length=length)
    json.dump({"trips_per_h": trips.sum()}, args.out.with_suffix(".json").open("w"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
