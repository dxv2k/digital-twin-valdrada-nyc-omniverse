"""Test 3: does the attention score of a wall need a crowd simulation, or is a map of people per hour enough?

    uv run --group crowd python -m spatialos.crowd.score --run out/crowd/run1.npz [more runs of other seeds]

Score of a patch = seconds of possible attention per hour: over everybody and every second, line of sight x g(angle between
walking direction and patch) x h(apparent width), the terms of Proposal A (docs/spatialos/slides/figs/p-views.tex). The angle
here has the walking direction in it; the deck has everybody walk towards the wall.

  JuPedSim  the people of the run, waiting at the kerb included
  map (a)   the same trips along the same routes at 1.34 m/s, no people, no waiting
  map (b)   the 17 counts only: flow per metre of width between the places (1 / distance^2), half each way along the street
  map (0)   control, no data at all: the same number of people on every square metre, half each way along the street. A test
            that this map passes too says little about people, only that geometry decides the ranks.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy import stats

from spatialos.crowd import area as area_mod
from spatialos.crowd.demand import gates
from spatialos.crowd.frame import CENTER, DAILY, GROUND_M, HALF, PLACES, to_street
from spatialos.crowd.fundamental import FREE_SPEED
from spatialos.crowd.routes import CELL, VARIANTS, fields, raster

EYE_M, PATCH_M, TOP_CELL = 1.6, 5.0, 2.0
SETTINGS = [(th, a0) for th in (10.0, 30.0) for a0 in (2.0, 10.0)]     # half-angle of the gaze, full-attention width; degrees
WALL_Z = np.arange(12.5, 100.0, PATCH_M)


def heights(cache: Path) -> np.ndarray:
    """(500, 500) highest building surface over 2 m cells of the 1 x 1 km street frame, metres above the sidewalk."""
    if cache.exists():
        return np.load(cache)
    from pxr import Usd, UsdGeom

    from spatialos.isaac.voxelize_usd import column_tops, enu, triangles_under

    n = int(2 * HALF / TOP_CELL)
    top = np.zeros((n, n))
    stage = Usd.Stage.Open(area_mod.STAGE, Usd.Stage.LoadNone)
    unit, up = UsdGeom.GetStageMetersPerUnit(stage), UsdGeom.GetStageUpAxis(stage)
    for prim in stage.GetPrimAtPath("/World/Tiles").GetAllChildren():
        at = enu(np.array(UsdGeom.Xformable(prim).GetLocalTransformation().ExtractTranslation()), unit, up)[:2]
        if np.abs(at + (256.0, -256.0) - CENTER).max() > 1100:
            continue
        prim.Load()
        t = enu(triangles_under(prim, ["/Buildings/", "/RoofClutter/"]), unit, up)
        if len(t):
            top = np.maximum(top, column_tops(np.concatenate([to_street(t[..., :2]), t[..., 2:] - GROUND_M], -1), (n, n), (TOP_CELL, TOP_CELL)))
        prim.Unload()
    np.save(cache, top)
    return top


def north_wall(top: np.ndarray) -> np.ndarray:
    """(P, 3) middles of the patches on the north face of One Times Square: u, v, metres above the sidewalk."""
    tower = np.argwhere(top[250:270, 120:165] > 90) + (250, 120)
    face = tower[tower[:, 1] == tower[:, 1].max(), 0]
    u0, u1, v = face.min() * TOP_CELL, (face.max() + 1) * TOP_CELL, (tower[:, 1].max() + 1) * TOP_CELL
    n = max(int((u1 - u0) // PATCH_M), 3)
    us = u0 + (np.arange(n) + 0.5) * (u1 - u0) / n
    return np.array([(u, v + 1.0, z) for z in WALL_Z for u in us])


def sight(top: np.ndarray, at: np.ndarray, patch: np.ndarray) -> np.ndarray:
    """Whether an eye at each point (N, 2) sees the patch over the buildings; samples every metre."""
    d = np.hypot(*(at - patch[:2]).T)
    ok = at[:, 1] > patch[1]
    for s in np.arange(1.0, d.max(), 1.0):
        m = np.flatnonzero(ok & (s < d - 1.5))
        if not len(m):
            continue
        f = s / d[m]
        p = patch[:2] + (at[m] - patch[:2]) * f[:, None]
        i = np.clip((p / TOP_CELL).astype(int), 0, len(top) - 1)
        ok[m] = top[i[:, 0], i[:, 1]] <= patch[2] + (EYE_M - patch[2]) * f
    return ok


def scores(at, heading, weight, patches, seen) -> np.ndarray:
    """(settings, patches): sum over the samples of weight x attention. seen: (samples, patches)."""
    out = np.zeros((len(SETTINGS), len(patches)))
    for k, p in enumerate(patches):
        s = seen[:, k]
        d = p[:2] - at[s]
        flat, rise = np.hypot(*d.T), p[2] - EYE_M
        r = np.hypot(flat, rise)
        cos = (d[:, 0] * np.cos(heading[s]) + d[:, 1] * np.sin(heading[s])) / r
        angle = np.degrees(np.arccos(np.clip(cos, -1, 1)))
        width = 2 * np.degrees(np.arctan(PATCH_M / 2 / r))
        for q, (th, a0) in enumerate(SETTINGS):
            out[q, k] = (weight[s] * 2.0 ** (-((angle / th) ** 2)) * np.minimum(1, width / a0)).sum()
    return out


def map_a(grid, g, nxt, trips):
    """Seconds per hour at every raster node and for every step direction, from trips along their routes."""
    start = np.array([ids[len(ids) // 2] for ids in g.nodes])
    at, heading, weight = [], [], []
    for v in range(VARIANTS):
        o, goal = np.nonzero(trips)
        here = start[o]
        w = trips[o, goal] / VARIANTS
        while len(here):
            to = nxt[v][goal, here]
            move = to != here
            here, to, goal, w = here[move], to[move], goal[move], w[move]
            step = grid.at[to] - grid.at[here]
            at.append(here); heading.append(np.rint(np.arctan2(step[:, 1], step[:, 0]) / (np.pi / 4)).astype(int) % 8); weight.append(w * np.hypot(*step.T) / FREE_SPEED)
            here = to
    key = np.concatenate(at) * 8 + np.concatenate(heading)
    total = np.bincount(key, np.concatenate(weight), minlength=8 * len(grid.at))
    key = np.flatnonzero(total)
    return grid.at[key // 8], (key % 8) * np.pi / 4, total[key]


def map_b(grid, lines):
    """Seconds per hour at every raster node, half each way along the street, from the counts alone."""
    width = np.ptp(lines, 1).max(1)
    flux = DAILY / 24 / width                                 # people per hour and metre of width
    top = np.zeros(len(grid.at)); below = np.zeros(len(grid.at))
    for p, f in zip(PLACES, flux):
        w = 1 / np.maximum(((grid.at - p) ** 2).sum(1), 1.0)
        top += w * f; below += w
    dwell = top / below / FREE_SPEED * CELL**2
    run = []
    for axis in (0, 1):                                       # open length through the cell along u and along v
        o = np.moveaxis(grid.open, axis, 0)
        n = np.zeros(o.shape); back = np.zeros(o.shape)
        for i in range(len(o)):
            n[i] = np.where(o[i], (n[i - 1] if i else 0) + 1, 0)
        for i in range(len(o) - 1, -1, -1):
            back[i] = np.where(o[i], (back[i + 1] if i < len(o) - 1 else 0) + 1, 0)
        run.append(np.moveaxis(n + back, 0, axis)[grid.open])
    along = np.where(run[0] > run[1], 0.0, np.pi / 2)
    return np.concatenate([grid.at, grid.at]), np.concatenate([along, along + np.pi]), np.concatenate([dwell, dwell]) / 2


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--run", type=Path, nargs="+", required=True)
    p.add_argument("--area", type=Path, default=Path("out/crowd/area.pkl"))
    p.add_argument("--demand", type=Path, default=Path("out/crowd/demand.npz"))
    p.add_argument("--out", type=Path, default=Path("out/crowd/score"))
    args = p.parse_args()
    area, d = area_mod.load(args.area), np.load(args.demand)
    grid = raster(area)
    g = gates(grid, area.subways)
    nxt, _ = fields(grid, area, g.nodes)
    top = heights(args.out.parent / "top.npy")
    patches = north_wall(top)
    cell = lambda at: np.clip((at / TOP_CELL).astype(int), 0, len(top) - 1) @ (len(top), 1)
    shown = np.unique(cell(grid.at))
    eyes = (np.column_stack([shown // len(top), shown % len(top)]) + 0.5) * TOP_CELL
    sees = np.zeros((len(top) ** 2, len(patches)), bool)
    for k, q in enumerate(patches):
        sees[shown, k] = sight(top, eyes, q)
    columns = len(patches) // len(WALL_Z)
    print(f"{len(patches)} patches of {PATCH_M:.0f} m ({columns} across, {len(WALL_Z)} up), seen from {sees.any(1).sum() * TOP_CELL**2:.0f} m2 of walkable ground")

    def score(at, heading, weight):
        return scores(at, heading, weight, patches, sees[cell(at)])

    runs, halves = [], []
    for path in args.run:
        meta = json.loads(path.with_suffix(".json").read_text())
        people = np.load(path)["people"].astype(float)
        scale = 60 / meta["minutes"] / meta["scale"]
        early = people[:, 0] < np.median(people[:, 0])
        two = [score(people[m][:, 2:4], people[m][:, 4], np.full(m.sum(), scale)) for m in (early, ~early)]
        runs.append(two[0] + two[1]); halves.append(two)
    agents = np.mean(runs, 0)
    a = score(*map_a(grid, g, nxt, d["trips"]))
    at, heading, weight = map_b(grid, d["lines"])
    b, none = score(at, heading, weight), score(at, heading, np.full(len(at), weight.mean()))

    def row_rank(x, y):
        """Mean rank correlation across the patches of one height."""
        return float(np.mean([stats.spearmanr(x.reshape(-1, columns)[i], y.reshape(-1, columns)[i]).statistic for i in range(len(WALL_Z))]))

    rows = []
    print("rank correlation with the JuPedSim score, all patches (mean within one height row)")
    print("| gaze half-angle, full width | (b) counts only | (a) same trips | (0) no data | JuPedSim, first against second half | median difference per patch (b) / (a) / (0) |\n|---|---|---|---|---|---|")
    for q, (th, a0) in enumerate(SETTINGS):
        r = {"theta_h": th, "alpha_0": a0}
        for name, y in (("b", b), ("a", a), ("none", none)):
            r[name] = float(stats.spearmanr(agents[q], y[q]).statistic)
            r[name + "_row"] = row_rank(agents[q], y[q])
            r[name + "_off"] = float(np.median(np.abs(y[q] / agents[q] - 1)))
        r["noise"] = float(np.mean([stats.spearmanr(h[0][q], h[1][q]).statistic for h in halves]))
        r["noise_row"] = float(np.mean([row_rank(h[0][q], h[1][q]) for h in halves]))
        rows.append(r)
        print(f"| {th:.0f} deg, {a0:.0f} deg | " + " | ".join(f"{r[n]:.3f} ({r[n + '_row']:.2f})" for n in ("b", "a", "none", "noise"))
              + f" | {r['b_off']:.0%} / {r['a_off']:.0%} / {r['none_off']:.0%} |")
    worst = min(r["b"] for r in rows)
    print(f"verdict on (b): lowest rank correlation {worst:.2f}:", "the density map is enough for scoring; JuPedSim is for pictures and flows only" if worst >= 0.8 else "the counts-only map does not rank the patches like JuPedSim")
    if min(r["none"] for r in rows) >= 0.8:
        print(f"but the map without any data also reaches {min(r['none'] for r in rows):.2f}: on this wall geometry decides the ranks, so the test cannot tell the crowd models apart by rank")
    np.savez_compressed(args.out.with_suffix(".npz"), patches=patches, jupedsim=agents, map_a=a, map_b=b, no_data=none)
    args.out.with_suffix(".json").write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
