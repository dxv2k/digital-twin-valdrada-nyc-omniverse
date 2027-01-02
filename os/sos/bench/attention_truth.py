"""The hidden crowds of the attention benchmark: JuPedSim at Times Square with a demand the twin never sees.

    PYTHONPATH=os uv run --group crowd python -m sos.bench.attention_truth --world 1 [--scale 4] [--tracks 10]

SYNTHETIC. Nobody measured these people. World w is drawn from seed w:
  - how far people walk (200 to 900 m), how much every gate attracts (log-normal, 0.7) and every pair (0.5) are drawn anew;
  - those trips are fitted to the 17 published daily counts / 24, each changed by a log-normal factor (0.25), and to the
    number of visitors (0.15), so the crowd is as uneven as the real one but no copy of it;
  - people prefer other routes than the twin believes (another random cost field on the same streets).
The street polygon, the signal timing and the pedestrian model are the ones the twin knows.

Writes <out>/world<w>[_x<scale>].npz: passes of the 17 lines (time, line, sign), everybody once a second from the first
minute counted, the hidden trips, and .json with the settings and timings. --tracks also writes the 10 Hz .atrk of the film.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from sos.twin.walk import route_fields
from spatialos.crowd import area as area_mod
from spatialos.crowd import tracks
from spatialos.crowd.demand import HOURS, MIN_TRIP_M, VISITORS, count_lines, fit, passes
from spatialos.crowd.frame import DAILY
from spatialos.crowd.sim import CONTROL, DT, Crowd

GATE_SD, PAIR_SD, COUNT_SD, VISITOR_SD = 0.7, 0.5, 0.25, 0.15
TRIP_RANGE_M = (200.0, 900.0)
FIRST_ROUTE_SEED = 1000         # the twin's fields have seeds 0 to 3


def hidden_trips(world: int, g, length: np.ndarray, use: np.ndarray) -> np.ndarray:
    """(G, G) trips per hour of world `world`; `length`, `use`: along the hidden routes."""
    rng = np.random.default_rng([world, 7])
    n = len(g.weight)
    factor = lambda sd, shape: np.exp(rng.normal(0, sd, shape))
    far = np.exp(rng.uniform(*np.log(TRIP_RANGE_M)))
    x = np.outer(g.weight * factor(GATE_SD, n), g.weight * factor(GATE_SD, n)) * np.exp(-length / far) * factor(PAIR_SD, (n, n))
    x[(length < MIN_TRIP_M) | (use.sum(-1) < 0.5)] = 0
    counts = DAILY / HOURS * factor(COUNT_SD, len(DAILY))
    total = VISITORS / HOURS * factor(VISITOR_SD, 1)
    keep = x > 0
    x[keep] = fit(x[keep] * total / x[keep].sum(), np.column_stack([use[keep], np.ones(keep.sum())]), np.r_[counts, total], sigma=0.05)
    return x


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--world", type=int, required=True)
    p.add_argument("--scale", type=float, default=1.0, help="times the people")
    p.add_argument("--warm", type=float, default=15.0, help="minutes before the recording")
    p.add_argument("--minutes", type=float, default=30.0)
    p.add_argument("--tracks", type=float, default=0.0, help="minutes of 10 Hz tracks from the start of the recording")
    p.add_argument("--area", type=Path, default=Path("out/crowd/area.pkl"))
    p.add_argument("--out", type=Path, default=Path("os/runs/attention"))
    args = p.parse_args()
    area = area_mod.load(args.area)
    lines = count_lines(area.walkable)
    began = time.perf_counter()
    crowd = Crowd(area, np.zeros((1, 1)), lines, gap=0.4, seed=10_000 + args.world)
    crowd.next = route_fields(crowd.grid, area, crowd.gates.nodes, FIRST_ROUTE_SEED + 4 * args.world)
    use, length = passes(crowd.grid, crowd.gates, crowd.next, lines)
    trips = hidden_trips(args.world, crowd.gates, length.mean(0), use.mean(0)) * args.scale
    crowd.rate = trips / 3600.0
    begin, end = args.warm * 60, (args.warm + args.minutes) * 60
    film = range(round(begin / DT), round((begin + args.tracks * 60) / DT))       # in steps: a switch between two controls would end them
    hits_at, people, frames, alive = [], [], [], []
    name = f"world{args.world}" + (f"_x{args.scale:g}" if args.scale != 1 else "")
    step = 0
    wall = time.perf_counter()
    while crowd.time < end - 1e-6:
        if step % CONTROL == 0:
            crowd.control()
        filming = step in film
        n = 2 if filming else CONTROL
        hits = crowd.advance(n)
        step += n
        if crowd.time > begin:
            hits_at += [(crowd.time, q, hits[a, q]) for a, q in np.argwhere(hits)]
            if step % 20 == 0:
                people.append(np.column_stack([np.full(len(crowd.uid), crowd.time), crowd.uid, crowd.pos, crowd.heading]).astype(np.float32))
                alive.append(len(crowd.uid))
        if filming:
            frames.append(crowd.rows())
        if step % 1200 == 0:
            print(f"{name} {crowd.time / 60:4.0f} min: {len(crowd.uid)} people, {crowd.stuck} stuck, wall {time.perf_counter() - wall:.0f} s", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    meta = {"world": args.world, "scale": args.scale, "synthetic": True, "begin_s": begin, "end_s": end, "alive_mean": float(np.mean(alive)), "alive_max": max(alive),
            "trips_h": float(trips.sum()), "stuck_removed": crowd.stuck, "arrived": crowd.seen, "waiting_to_enter_max": crowd.blocked,
            "jupedsim_ms_per_step": float(np.mean(crowd.model_ms[len(crowd.model_ms) // 2:])), "wall_s": time.perf_counter() - wall, "setup_s": wall - began}
    if frames:
        meta["atrk"] = f"{name}.atrk"
        meta["atrk_t0_s"] = begin + 2 * DT
        tracks.write(args.out / meta["atrk"], {"fps": 10, "t0": meta["atrk_t0_s"], "source": "JuPedSim 1.4.3, synthetic demand"}, frames)
    hits_at = np.array(hits_at)
    np.savez_compressed(args.out / f"{name}.npz", people=np.concatenate(people), passes=hits_at, trips=trips)
    meta["counted_h"] = (np.bincount(hits_at[:, 1].astype(int), minlength=len(lines)) * 60 / args.minutes).tolist()
    meta["hidden_h"] = np.tensordot(trips, use.mean(0), 2).tolist()
    (args.out / f"{name}.json").write_text(json.dumps(meta, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
