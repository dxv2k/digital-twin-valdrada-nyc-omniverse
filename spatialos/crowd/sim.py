"""Test 2 and the crowd of the film: JuPedSim on the sidewalks and the plaza of Times Square.

    uv run --group crowd python -m spatialos.crowd.sim --out out/crowd/run1 [--scale 2] [--gap 0.4] [--minutes 20]

People arrive at random (Poisson) at the rate of `demand`, walk to their destination along `routes`, and wait at the kerb for
the WALK phase of the core's signals. JuPedSim's collision-free speed model moves them; its target is a point of the route
about 4 m ahead, because v1.4.3 plans the way of every person at every step and far targets cost 10 times as much.

Writes <out>.json (counts per place, times), <out>.npz (everybody once a second) and <out>.atrk (10 Hz, the last minutes).
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import shapely
from scipy import ndimage

from sim.sim.signals import walk_time_left
from spatialos.crowd import area as area_mod
from spatialos.crowd import tracks
from spatialos.crowd.demand import crossings, gates
from spatialos.crowd.frame import BOX, DAILY, GROUND_M, NAMES
from spatialos.crowd.fundamental import BODY_R, FREE_SPEED, FREE_SPEED_SD, SLOWEST
from spatialos.crowd.routes import CELL, VARIANTS, distance, fields, raster, walls

DT = 0.05
CONTROL = 4                     # steps between two looks at the route and the lights
RECORD = 2                      # steps between two samples of the track file
AHEAD = 8                       # cells of the route to the point somebody walks to
KERB = 4                        # cells before a crosswalk at which somebody waits
SPREAD_M = 0.7                  # standard deviation of the personal offset from the route
ROAD_M = 3.43                   # height of the film's plaza paving in the stage; the paint of the crosswalks is at 3.42
TURN_S = 0.6                    # the heading follows the walking direction with this time constant
STUCK_S = 60.0
WALL_M = 0.12                   # closer to a wall than this, somebody is put back on the nearest open cell


class Crowd:
    def __init__(self, area, trips: np.ndarray, lines: np.ndarray, gap: float, seed: int) -> None:
        import jupedsim as jps

        self.jps, self.area, self.lines, self.gap = jps, area, lines, gap
        self.rng = np.random.default_rng(seed)
        self.grid = raster(area)
        self.gates = gates(self.grid, area.subways)
        self.next, _ = fields(self.grid, area, self.gates.nodes)
        self.nearest = self._nearest()
        self.height = self._height()
        self.walls = walls(area.walkable)
        self.is_goal = np.zeros((len(self.gates.nodes), len(self.grid.at)), bool)
        for g, nodes in enumerate(self.gates.nodes):
            self.is_goal[g, nodes] = True
        self.rate = trips / 3600.0                            # per second
        self.length = np.array([c.length for c in area.crossings])
        self.ew = np.array([-1 if c.ew is None else int(c.ew) for c in area.crossings])
        self.sim = jps.Simulation(model=jps.CollisionFreeSpeedModel(), geometry=area.walkable, dt=DT)
        self.stage = self.sim.add_direct_steering_stage()
        self.journey = self.sim.add_journey(jps.JourneyDescription([self.stage]))
        self.time = 0.0
        self.queue: list[tuple[int, int]] = []
        self.agents: list = []                                # handles of the people; adding or removing anyone voids them
        self.aid = np.empty(0, np.int64)
        self.leaving = np.empty((0, 2))                       # JuPedSim removes at the next step: until then nobody fits there
        self.uid = np.empty(0, int); self.dest = np.empty(0, int); self.variant = np.empty(0, int)
        self.free = np.empty(0); self.side = np.empty(0); self.hold = np.empty(0, bool)
        self.pos = np.empty((0, 2)); self.vel = np.empty((0, 2)); self.heading = np.empty(0); self.slow = np.empty(0)
        self.seen = 0; self.stuck = 0; self.blocked = 0; self.put_back = 0
        self.model_ms: list[float] = []

    def _nearest(self) -> np.ndarray:
        i = ndimage.distance_transform_edt(~self.grid.open, return_distances=False, return_indices=True)
        return self.grid.node[i[0], i[1]]

    def _height(self) -> np.ndarray:
        shapely.prepare(self.area.sidewalk)
        nx, ny = self.grid.open.shape
        x, y = np.meshgrid(BOX[0] + (np.arange(nx) + 0.5) * CELL, BOX[1] + (np.arange(ny) + 0.5) * CELL, indexing="ij")
        h = np.where(shapely.contains_xy(self.area.sidewalk, x, y), GROUND_M, ROAD_M)
        return ndimage.uniform_filter(h, 2)

    def _cell(self, uv) -> tuple[np.ndarray, np.ndarray]:
        i = np.clip(((uv - BOX[:2]) / CELL).astype(int), 0, np.array(self.grid.open.shape) - 1)
        return i[:, 0], i[:, 1]

    def _arrive(self, dt: float) -> None:
        n = self.rng.poisson(self.rate * dt)
        for o, d in np.argwhere(n):
            self.queue += [(int(o), int(d))] * int(n[o, d])
        wait, born = [], []
        for o, d in self.queue:
            at = self.grid.at[self.rng.choice(self.gates.nodes[o])]          # the bodies keep 0.55 m at the start
            others = np.concatenate([self.pos, self.leaving, np.array(born).reshape(-1, 2)])
            if len(others) and np.hypot(*(others - at).T).min() < 0.55:
                wait.append((o, d))
                continue
            free = max(self.rng.normal(FREE_SPEED, FREE_SPEED_SD), SLOWEST)
            self.aid = np.append(self.aid, self._add(at, free))
            born.append(at)
            new = lambda a, v: np.append(a, v)
            self.uid, self.seen = new(self.uid, self.seen), self.seen + 1
            self.dest, self.variant = new(self.dest, d), new(self.variant, self.rng.integers(VARIANTS))
            self.free, self.side = new(self.free, free), new(self.side, self.rng.normal(0, SPREAD_M))
            self.hold, self.slow = new(self.hold, False), new(self.slow, 0.0)
            self.heading = new(self.heading, np.nan)
        if born:
            self.pos = np.concatenate([self.pos, born])
            self.vel = np.concatenate([self.vel, np.zeros((len(born), 2))])
        self.blocked = max(self.blocked, len(wait))
        self.queue = wait

    def _add(self, at, speed: float) -> int:
        return self.sim.add_agent(self.jps.CollisionFreeSpeedModelAgentParameters(
            position=tuple(at), journey_id=self.journey, stage_id=self.stage, time_gap=self.gap, desired_speed=speed, radius=BODY_R))

    def _off_walls(self) -> None:
        """JuPedSim stops for good when a body is inside a wall, and it has no call to move one: take it out and add it anew."""
        node = self.grid.of(self.pos)
        near_wall = np.flatnonzero((node < 0) | (self.grid.clear[node] < 0.5))         # the exact distance is slow
        if not len(near_wall):
            return
        for k in near_wall[distance(self.walls, self.pos[near_wall]) < WALL_M]:
            near = np.argsort(((self.grid.at - self.pos[k]) ** 2).sum(1))[:60]
            for at in self.grid.at[near]:
                try:                                          # JuPedSim itself says whether the place is free
                    new = self._add(at, 0.0 if self.hold[k] else float(self.free[k]))
                except RuntimeError:
                    continue
                self.sim.mark_agent_for_removal(int(self.aid[k]))
                self.leaving = np.concatenate([self.leaving, self.pos[k : k + 1]])
                self.aid[k], self.pos[k] = new, at
                self.put_back += 1
                break

    def _steer(self) -> None:
        node = self.nearest[self._cell(self.pos)]
        here = self.grid.crossing[node]
        to, enters = node, np.full(len(node), -1)
        before = node
        for k in range(AHEAD):
            before, to = to, self.next[self.variant, self.dest, to]
            if k < KERB:
                c = self.grid.crossing[to]
                enters = np.where((enters < 0) & (c >= 0), c, enters)
        way = self.grid.at[to] - self.grid.at[before]
        size = np.hypot(*way.T)
        way = np.where(size[:, None] > 0, way / np.maximum(size, 1e-9)[:, None], 0)
        goal = self.grid.at[to]
        beside = self.grid.of(goal + np.column_stack([-way[:, 1], way[:, 0]]) * self.side[:, None])
        goal = self.grid.at[np.where(beside >= 0, beside, to)]                 # a cell's centre: JuPedSim stops for good at a target in a wall
        left = np.array([walk_time_left(self.time, False), walk_time_left(self.time, True)])
        at_kerb = (here < 0) & (enters >= 0) & (self.ew[enters] >= 0)
        need = np.minimum(self.length[enters] / self.free - 2.0, 14.0)
        hold = at_kerb & (left[self.ew[enters]] < need)
        for k in np.flatnonzero(hold != self.hold):
            self.agents[k].model.desired_speed = 0.0 if hold[k] else float(self.free[k])
        self.hold = hold
        for a, g in zip(self.agents, goal.tolist()):
            a.target = tuple(g)

    def _leave(self) -> None:
        node = self.nearest[self._cell(self.pos)]
        gone = self.is_goal[self.dest, node]
        lost = self.slow > STUCK_S
        self.stuck += int((lost & ~gone).sum())
        gone |= lost
        if not gone.any():
            return
        for k in np.flatnonzero(gone):
            self.sim.mark_agent_for_removal(int(self.aid[k]))
        stay = ~gone
        self.leaving = np.concatenate([self.leaving, self.pos[gone]])
        for name in ("aid", "uid", "dest", "variant", "free", "side", "hold", "pos", "vel", "heading", "slow"):
            setattr(self, name, getattr(self, name)[stay])

    def control(self) -> None:
        """Arrivals, targets and lights, then removal of whoever has arrived. Before every CONTROL steps."""
        self._leave()
        self._arrive(CONTROL * DT)
        self._handles()
        if self.agents:
            self._steer()

    def _handles(self) -> None:
        now = {a.id: a for a in self.sim.agents()}
        self.agents = [now[i] for i in self.aid.tolist()]

    def advance(self, steps: int) -> np.ndarray:
        """Moves the crowd; returns the signed passes of the count lines (N, 17)."""
        t = time.perf_counter()
        self.sim.iterate(steps)
        self.leaving = np.empty((0, 2))
        self.model_ms.append(1e3 * (time.perf_counter() - t) / steps)
        dt = steps * DT
        self.time += dt
        self._handles()
        old = self.pos
        self.pos = np.array([a.position for a in self.agents]).reshape(-1, 2)
        self.vel = (self.pos - old) / dt
        speed = np.hypot(*self.vel.T)
        self.slow = np.where((speed < 0.05) & ~self.hold, self.slow + dt, 0.0)
        turn = np.arctan2(self.vel[:, 1], self.vel[:, 0])
        first = np.isnan(self.heading)
        h = np.where(first, turn, self.heading)
        w = np.where(speed > 0.15, 1 - np.exp(-dt / TURN_S), 0.0)
        self.heading = h + w * np.angle(np.exp(1j * (turn - h)))
        hits = crossings(old, self.pos, self.lines)
        self._off_walls()
        return hits

    def rows(self) -> np.ndarray:
        return tracks.rows(self.uid % 1_000_000, self.pos, self.height[self._cell(self.pos)], self.heading, np.hypot(*self.vel.T))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--area", type=Path, default=Path("out/crowd/area.pkl"))
    p.add_argument("--demand", type=Path, default=Path("out/crowd/demand.npz"))
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--scale", type=float, default=1.0, help="times the hourly mean (daily / 24)")
    p.add_argument("--gap", type=float, default=0.4, help="time gap of the speed model, seconds (test 1)")
    p.add_argument("--warm", type=float, default=15.0, help="minutes before the count begins")
    p.add_argument("--minutes", type=float, default=20.0)
    p.add_argument("--film", type=float, default=5.0, help="minutes at the end kept as tracks")
    p.add_argument("--seed", type=int, default=1)
    args = p.parse_args()
    d = np.load(args.demand)
    crowd = Crowd(area_mod.load(args.area), d["trips"] * args.scale, d["lines"], args.gap, args.seed)
    end, begin = (args.warm + args.minutes) * 60, args.warm * 60
    film = end - args.film * 60
    fwd, back = np.zeros(17), np.zeros(17)
    passes, frames, second = [], [], []
    step_ms, control_ms, alive, speeds = [], [], [], []
    k = 0
    while crowd.time < end - 1e-6:
        if k % CONTROL == 0:
            t = time.perf_counter()
            crowd.control()
            control_ms.append(1e3 * (time.perf_counter() - t))
        n = min(RECORD - k % RECORD, CONTROL - k % CONTROL)
        t = time.perf_counter()
        hits = crowd.advance(n)
        step_ms.append(1e3 * (time.perf_counter() - t) / n)
        k += n
        if crowd.time > begin:
            fwd += (hits > 0).sum(0); back += (hits < 0).sum(0)
            passes += [(crowd.time, int(q), int(hits[a, q])) for a, q in np.argwhere(hits)]
        if crowd.time > film and k % RECORD == 0:
            frames.append(crowd.rows())
        if k % 20 == 0:
            alive.append(len(crowd.agents))
            if crowd.time > begin:
                second.append(np.column_stack([np.full(len(crowd.uid), crowd.time), crowd.uid, crowd.pos, crowd.heading, np.hypot(*crowd.vel.T), crowd.hold]).astype(np.float32))
                speeds.append(np.hypot(*crowd.vel.T)[~crowd.hold].mean())
        if k % 1200 == 0:
            print(f"{crowd.time / 60:4.0f} min: {len(crowd.agents)} people, {np.mean(crowd.model_ms[-600:]):.1f} ms per step (with reading {np.mean(step_ms[-600:]):.1f}), control {np.mean(control_ms[-240:]):.1f} ms, "
                  f"{crowd.stuck} stuck, {crowd.put_back} taken off a wall", flush=True)
    hours = args.minutes / 60
    counted, got = DAILY / 24 * args.scale, (fwd + back) / hours
    error = np.abs(got - counted) / counted
    size = tracks.write(args.out.with_suffix(".atrk"), {"fps": round(1 / DT / RECORD), "t0": round(crowd.time - (len(frames) - 1) * RECORD * DT, 3), "source": "JuPedSim 1.4.3"}, frames)
    np.savez_compressed(args.out.with_suffix(".npz"), people=np.concatenate(second), passes=np.array(passes))
    late = len(step_ms) // 2
    result = {"scale": args.scale, "gap": args.gap, "seed": args.seed, "minutes": args.minutes, "counted_h": counted.tolist(), "simulated_h": got.tolist(), "fitted_h": (d["fitted"] * args.scale).tolist(),
              "forward_h": (fwd / hours).tolist(), "median_error": float(np.median(error)), "alive_mean": float(np.mean(alive[len(alive) // 2:])), "alive_max": max(alive),
              "jupedsim_ms": float(np.mean(crowd.model_ms[late:])), "step_ms": float(np.mean(step_ms[late:])), "step_ms_p95": float(np.percentile(step_ms[late:], 95)), "control_ms": float(np.mean(control_ms[len(control_ms) // 2:])), "walking_speed": float(np.mean(speeds)),
              "arrived": crowd.seen, "stuck_removed": crowd.stuck, "queue_max": crowd.blocked, "put_back": crowd.put_back, "atrk_bytes": size, "atrk_minutes": len(frames) * RECORD * DT / 60}
    args.out.with_suffix(".json").write_text(json.dumps(result, indent=1))
    print("| place | counted/h | fitted/h | simulated/h | error |\n|---|---|---|---|---|")
    for q, name in enumerate(NAMES):
        print(f"| {name} | {counted[q]:.0f} | {result['fitted_h'][q]:.0f} | {got[q]:.0f} | {error[q]:.0%} |")
    print({k: v for k, v in result.items() if not isinstance(v, list)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
