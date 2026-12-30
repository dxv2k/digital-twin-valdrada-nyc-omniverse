"""Test 1: walking speed against density on a closed track, and the time gap of the model fitted to Weidmann (1993).

    uv run --group crowd python -m spatialos.crowd.fundamental --out out/crowd/fundamental

A racetrack, 4 m wide, two 40 m straights: people never leave, so the density stays. Speed is measured on the straights,
along the track. Weidmann's curve as printed in Johansson, Helbing and Shukla 2007, eq. 1.
"""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import shapely

STRAIGHT, RADIUS, WIDTH = 40.0, 8.0, 4.0
LAP = 2 * STRAIGHT + 2 * np.pi * RADIUS
DENSITIES = (0.25, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0)
GAPS = (0.2, 0.3, 0.4, 0.5, 0.6, 1.0)
DT, SETTLE_S, MEASURE_S, AHEAD_M = 0.05, 40.0, 40.0, 2.5
FREE_SPEED, FREE_SPEED_SD, SLOWEST, BODY_R = 1.34, 0.26, 0.6, 0.2


def weidmann(rho):
    return 1.34 * (1 - np.exp(-1.913 * (1 / np.asarray(rho, float) - 1 / 5.4)))


def track(s, side):
    """Point at arc length s of the centre line, `side` metres to its left; the straights are y = -RADIUS and y = +RADIUS."""
    s = np.mod(s, LAP)
    turn = np.pi * RADIUS
    a = np.select([s < STRAIGHT, s < STRAIGHT + turn, s < 2 * STRAIGHT + turn],
                  [np.full(s.shape, -np.pi / 2), -np.pi / 2 + (s - STRAIGHT) / RADIUS, np.full(s.shape, np.pi / 2)],
                  np.pi / 2 + (s - 2 * STRAIGHT - turn) / RADIUS)
    x0 = np.select([s < STRAIGHT, s < STRAIGHT + turn, s < 2 * STRAIGHT + turn], [s, STRAIGHT, 2 * STRAIGHT + turn - s], 0.0)
    r = RADIUS - side
    return np.column_stack([x0 + r * np.cos(a), r * np.sin(a)])


def arc(xy):
    """Inverse of `track`: (s, side)."""
    x, y = xy.T
    turn = np.pi * RADIUS
    right, left = x > STRAIGHT, x < 0
    cx = np.where(right, STRAIGHT, np.where(left, 0.0, x))
    r = np.hypot(x - cx, y)
    a = np.arctan2(y, x - cx)
    s = np.where(right, STRAIGHT + (a + np.pi / 2) * RADIUS,
                 np.where(left, 2 * STRAIGHT + turn + (np.mod(a, 2 * np.pi) - np.pi / 2) * RADIUS, np.where(y < 0, x, 2 * STRAIGHT + turn - x)))
    return s, RADIUS - r


def run(job) -> dict:
    import jupedsim as jps

    gap, rho, two_way, seed = job
    rng = np.random.default_rng(seed)
    middle = shapely.LineString([(0, 0), (STRAIGHT, 0)])
    ring = shapely.difference(middle.buffer(RADIUS + WIDTH / 2, quad_segs=16), middle.buffer(RADIUS - WIDTH / 2, quad_segs=16))
    n = int(round(rho * ring.area))
    lanes = int(max(np.floor((WIDTH - 0.6) / min(0.95 / np.sqrt(rho), 1.2)) + 1, 1))
    rows = int(np.ceil(n / lanes))
    s = np.repeat(np.arange(rows) * LAP / rows, lanes)[:n]
    side = np.tile(np.linspace(-(WIDTH / 2 - 0.35), WIDTH / 2 - 0.35, lanes), rows)[:n]
    way = np.where(rng.random(n) < 0.5, 1, -1) if two_way else np.ones(n, int)
    sim = jps.Simulation(model=jps.CollisionFreeSpeedModel(), geometry=ring, dt=DT)
    stage = sim.add_direct_steering_stage()
    journey = sim.add_journey(jps.JourneyDescription([stage]))
    free = np.maximum(rng.normal(FREE_SPEED, FREE_SPEED_SD, n), SLOWEST)
    ids = [sim.add_agent(jps.CollisionFreeSpeedModelAgentParameters(position=tuple(p), journey_id=journey, stage_id=stage, time_gap=gap,
                                                                   desired_speed=v, radius=BODY_R)) for p, v in zip(track(s, side), free)]
    agents = [sim.agent(i) for i in ids]
    every = 5
    speeds, dens, last = [], [], None
    for k in range(int((SETTLE_S + MEASURE_S) / DT / every)):
        at = np.array([a.position for a in agents])
        s, side = arc(at)
        goal = track(s + way * AHEAD_M, np.clip(side, -(WIDTH / 2 - 0.3), WIDTH / 2 - 0.3))
        for a, g in zip(agents, goal):
            a.target = tuple(g)
        if k * every * DT >= SETTLE_S and k % 4 == 0:          # once a second
            on = (at[:, 0] > 2) & (at[:, 0] < STRAIGHT - 2)
            if last is not None:
                both = on & last[1]
                forward = np.where(at[:, 1] < 0, 1, -1) * way
                speeds.append(((at[:, 0] - last[0][:, 0]) * forward)[both] / (4 * every * DT))
            dens.append(on.sum() / (2 * WIDTH * (STRAIGHT - 4)))
            last = at, on
        sim.iterate(every)
    return {"gap": gap, "rho_set": rho, "two_way": two_way, "seed": seed, "n": n, "rho": float(np.mean(dens)), "v": float(np.concatenate(speeds).mean())}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", type=Path, default=Path("out/crowd/fundamental"))
    p.add_argument("--seeds", type=int, default=2)
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--again", action="store_true", help="only the table and the plot, from the stored runs")
    args = p.parse_args()
    if args.again:
        rows = json.loads(args.out.with_suffix(".json").read_text())
    else:
        rows = measure(args)
    report(rows, args.out)
    return 0


def measure(args) -> list[dict]:
    jobs = [(g, r, w, s) for r in reversed(DENSITIES) for g in GAPS for w in (False, True) for s in range(args.seeds)]
    with ProcessPoolExecutor(args.jobs) as ex:
        rows = list(ex.map(run, jobs))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.with_suffix(".json").write_text(json.dumps(rows))
    return rows


def report(rows: list[dict], out: Path) -> None:
    """The time gap is fitted to the one-way runs. In two-way crowds above about 1.2 people per m2 the model jams whatever the
    gap is, so those runs cannot choose one: they are reported as what the model does badly."""

    def mean(gap, way):
        return np.array([[np.mean([r[k] for r in rows if r["gap"] == gap and r["two_way"] == way and r["rho_set"] == d]) for d in DENSITIES] for k in ("rho", "v")])

    curves = {(g, w): mean(g, w) for g in GAPS for w in (False, True)}
    def error(gap, ways, dense=9.0):
        return float(np.sqrt(np.mean([(r["v"] - weidmann(r["rho"])) ** 2 for r in rows if r["gap"] == gap and r["two_way"] in ways and r["rho_set"] <= dense])))

    best = min(GAPS, key=lambda g: error(g, (False,)))
    print("| time gap, s | one-way | two-way up to 1 person/m2 | two-way, all |\n|---|---|---|---|")
    for g in GAPS:
        print(f"| {g} | {error(g, (False,)):.3f} | {error(g, (True,), 1.0):.3f} | {error(g, (True,)):.3f} |")
    print(f"(root mean square error against Weidmann, m/s) -> time gap {best} s\n")
    print("| people/m2 | Weidmann | one-way, fitted | two-way, fitted | one-way, default 1.0 s | two-way, default 1.0 s |\n|---|---|---|---|---|---|")
    for k in range(len(DENSITIES)):
        r = curves[best, False][0, k]
        print(f"| {r:.2f} | {weidmann(r):.2f} | " + " | ".join(f"{curves[g, w][1, k]:.2f}" for g in (best, 1.0) for w in (False, True)) + " |")

    import matplotlib
    matplotlib.use("agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.4), sharey=True)
    x = np.linspace(0.15, 4, 200)
    for a, way in zip(ax, (False, True)):
        a.plot(x, weidmann(x), "k", lw=2.5, label="Weidmann 1993 (measured crowds)")
        for g, c in ((1.0, "#b0b0b0"), (best, "#d1495b")):
            a.plot(*curves[g, way], "o-", color=c, label=f"JuPedSim, time gap {g} s" + (" (default)" if g == 1.0 else " (fitted)"))
        a.set(title="everybody one way" if not way else "half each way", xlabel="people per m²", ylim=(0, 1.5))
        a.grid(alpha=0.3)
    ax[0].set_ylabel("mean walking speed, m/s"); ax[0].legend()
    fig.tight_layout(); fig.savefig(out.with_suffix(".png"), dpi=130)


if __name__ == "__main__":
    raise SystemExit(main())
