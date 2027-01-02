"""Measurements of the managers, CPU only. Each writes JSON into --out (default os/runs/managers).

    python -m sos.managers.bench memory     # RAM and decision time against the planning horizon, with and without paging
    python -m sos.managers.bench fairness   # one vendor asks for everything: quota and paging, each alone and both
    python -m sos.managers.bench switch     # interrupted trips of whole runs: restored reservation and path flown
"""
from __future__ import annotations

import argparse
import gc
import json
import multiprocessing as mp
import random
import resource
import tempfile
from collections import Counter
from math import dist
from pathlib import Path
from time import perf_counter

import numpy as np

from spatialos.config import grid_of, rng_stream
from spatialos.lib.route import RoutePlanner
from spatialos.world.city import load_or_generate_city, place_pads

from sos import Query, SpatialOS
from sos.managers.context import OPS, ContextManager, correct
from sos.managers.memory import MemoryManager
from sos.managers.storage import StorageManager
from sos.run import OsSim, load_os_config

OUT = Path(__file__).resolve().parents[2] / "runs" / "managers"
TRIPS_PER_STEP = 0.1                               # traffic planned ahead: this many departures per second
VENDORS = 4


def rss_mb() -> float:
    with open("/proc/self/statm") as f:
        return int(f.read().split()[1]) * resource.getpagesize() / 1e6


def city(overrides):
    cfg = load_os_config("s1k", ["os.grant_ahead_steps=null", "kernel.link_timeout=1000000", *overrides])
    grid = grid_of(cfg)
    static = load_or_generate_city(cfg, grid, rng_stream(1, "city"))
    pads = place_pads(cfg, grid, static, rng_stream(1, "pads")).tolist()
    return cfg, static, pads, RoutePlanner(grid, static, cfg["lib"])


def plan_ahead(horizon: int, quota: int | None) -> dict:
    """Reservations for every departure of the next `horizon` steps, in random order; then checks at random times."""
    cfg, static, pads, planner = city([f"limits.max_horizon={horizon + 1200}"])
    rng = random.Random(1)
    with tempfile.TemporaryDirectory() as tmp:
        os = SpatialOS(cfg, static=static, planner=planner)
        memory = storage = None
        if quota is not None:
            storage = StorageManager(Path(tmp) / "paged.db")
            memory = MemoryManager(os, storage, quota)
            os.mount("state", memory, ops=("memory",))
        n = int(horizon * TRIPS_PER_STEP)
        agents = [os.connect(vendor=1 + i % VENDORS) for i in range(n // 15 + 1)]
        routes = []
        while len(routes) < n:
            a, b = rng.sample(pads, 2)
            r = planner.plan(a, b, 0)
            if r is not None:
                routes.append(r)
        gc.collect()
        base, peak = rss_mb(), 0.0
        calls, table_steps = [], []
        for i, r in enumerate(routes):
            r = r.shifted(200 + n // 20 + int(rng.random() * horizon))
            calls.append(os.submit(Query("space", "reserve", {
                "volumes": r.volumes, "start": r.t_depart, "latest_start": r.t_depart + 600}, agents[i % len(agents)])))
            if i % 20 == 19:
                t = perf_counter()
                os.step()
                table_steps.append(perf_counter() - t)
                peak = max(peak, rss_mb())
        for _ in range(3):
            os.step()
        table = os.space.table
        in_ram = table.size()
        on_disk = sum(sum(s.values()) for s in table.away.values()) if memory else 0
        answers = [(c.response.status, c.response.result and c.response.result["start"]) if c.finished else None
                   for c in calls]
        gc.collect()
        end = rss_mb()
        paging = dict(memory.stats) if memory else {}
        times, found = [], []
        probes = [r.shifted(200 + n // 20 + int(rng.random() * horizon)).volumes for r in rng.sample(routes, 200)]
        for v in probes:
            t = perf_counter()
            r = os.call(Query("space", "check", {"volumes": v}, agents[0]))
            times.append(perf_counter() - t)
            found.append(r.status)
        out = {
            "horizon_steps": horizon, "quota_rows": quota, "trips": n,
            "granted": sum(a is not None and a[0] == 0 for a in answers),
            "rows": in_ram + on_disk, "rows_in_ram": in_ram, "rows_on_disk": on_disk,
            "ram_mb": end - base, "ram_peak_mb": peak - base, "answers": answers, "checks": found,
            "decision_ms_median": 1e3 * float(np.median(os.kernel.decision_times)),
            "decision_ms_p99": 1e3 * float(np.percentile(os.kernel.decision_times, 99)),
            "step_ms_mean": 1e3 * float(np.mean(table_steps)),
            "check_ms_median": 1e3 * float(np.median(times)), "check_ms_p99": 1e3 * float(np.percentile(times, 99)),
            "disk_mb": sum(f.stat().st_size for f in Path(tmp).iterdir()) / 1e6,
            "paging": paging, "paging_after_checks": dict(memory.stats) if memory else {}}
        os.close()
        if storage is not None:
            storage.close()
    return out


def memory(out: Path, horizons) -> None:
    rows = []
    with mp.get_context("spawn").Pool(1, maxtasksperchild=1) as pool:      # a fresh process for each measurement
        for h in horizons:
            plain, paged = pool.apply(plan_ahead, (h, None)), pool.apply(plan_ahead, (h, 50_000))
            same = plain.pop("answers") == paged.pop("answers") and plain.pop("checks") == paged.pop("checks")
            for r in (plain, paged):
                rows.append({**r, "same_answers": same})
                print({k: round(v, 2) if isinstance(v, float) else v for k, v in rows[-1].items()}, flush=True)
            (out / "memory.json").write_text(json.dumps(rows, indent=1))


TABLE = 200_000                                    # rows in RAM


def greedy(quota: bool, paging: bool) -> dict:
    """Vendor 1 asks for 600 trips ahead, then vendor 2 for 20. With a quota each may have half of the table; without
    one, but with paging, both draw on one pool of the whole table."""
    cfg, static, pads, planner = city([f"limits.nr_intervals={TABLE}"])
    rng = random.Random(1)
    os = SpatialOS(cfg, static=static, planner=planner)
    m = None
    if quota or paging:
        m = MemoryManager(os, StorageManager() if paging else None, TABLE // 2 if quota else TABLE)
        os.mount("state", m, ops=("memory",))
    done = {}
    for vendor, n in ((1, 600), (2, 20)):
        agents = [os.connect(vendor=vendor if quota else 1) for _ in range(n // 15 + 1)]
        calls = []
        for i in range(n):
            r = None
            while r is None:
                r = planner.plan(*rng.sample(pads, 2), os.now + 100 + int(rng.random() * 2000))
            calls.append(os.submit(Query("space", "reserve", {
                "volumes": r.volumes, "start": r.t_depart, "latest_start": r.t_depart + 600}, agents[i % len(agents)])))
            if i % 20 == 19:
                os.step()
        for _ in range(3):
            os.step()
        done[f"vendor {vendor}"] = {"asked": n, **Counter(
            "queued" if not c.finished else "granted" if c.response.status == 0 else
            f"refused {c.response.status}" for c in calls)}
    os.close()
    return {"quota": quota, "paging": paging, **done, "rows_in_ram": os.space.table.size(),
            "usage": m.usage() if m else None, "stats": dict(m.stats) if m else None}


class WithContexts(OsSim):
    """A run of the PoC's actors with the context manager under any policy."""

    method = "fine"

    def _name_places(self) -> None:
        super()._name_places()
        self.contexts = self.os.module("state", "restore")
        if self.contexts is None:
            self.contexts = ContextManager(self.os, self.method)
            self.os.mount("state", self.contexts, ops=OPS)
        self.restored: dict[int, list] = {}        # actor uid -> [(context, method, route, check)]
        self.contexts.on_restored.append(
            lambda *x: self.restored.setdefault(self.kernel.actors.get(x[0].agent).uid, []).append(x))


class Flown:
    """Observer of a run: the cells in which every UAV was seen in the air, and how far it was from the route it had
    orders for."""

    def __init__(self) -> None:
        self.trips: dict[int, dict] = {}           # actor uid ->

    def after_step(self, run) -> None:
        get, planned = run.kernel.actors.get, run.contexts._trips
        for actor in run.actors.values():
            if not actor.airborne:
                continue
            a = get(actor.lib.id)
            if a is None or a.pos is None or a.obs_vid < 0:
                continue
            t = self.trips.get(a.uid)
            if t is None:
                if a.uid not in planned:
                    continue
                t = self.trips[a.uid] = {"plan": planned[a.uid][1], "seen": {}, "off_m": 0.0, "at": None}
            now = run.kernel.now
            t["seen"].setdefault(a.obs_vid, now)
            t["at"] = a.pos[:3]
            if actor.route is not None:
                t["off_m"] = max(t["off_m"], dist(a.pos[:3], actor.route.state_at(now)[:3]))

    def compare(self, restored: dict[int, list]) -> dict:
        """AIOS App. D.2 on what was flown. Trips that were interrupted, went on the fine way every time and reached the
        ground at their goal, against the route granted first:
        cells  every cell it was seen in is one of that route, or of a way to or from a holding place;
        order  it was never first seen in a cell after one that the route has left only later."""
        out = Counter()
        for uid, switches in restored.items():
            t = self.trips.get(uid)
            out["interrupted"] += 1
            if t is None or any(method != "fine" for _, method, _, _ in switches):
                out["changed_plan"] += 1
                continue
            plan, grid = t["plan"], t["plan"]._grid
            if dist(t["at"][:2], plan.end[:2]) > grid.sx / 2 or t["at"][2] - plan.end[2] > grid.sz:
                out["not_at_goal"] += 1
                continue
            t_buf = -int(plan._rel[:, 3].min())
            times = {v: (a + t_buf, b - 1 - t_buf) for v, a, b in zip(
                grid.vids(plan._rel).tolist(), plan._rel[:, 3].tolist(), plan._rel[:, 4].tolist())}
            aside = {v for ctx, _, _, _ in switches for v in grid.vids(ctx.route._rel)[
                ctx.route._rel[:, 3] - ctx.route._rel[:, 3].min() <= ctx.joins].tolist()}
            latest, order = 0, True
            for v in sorted(t["seen"], key=t["seen"].get):
                if v in times:
                    order = order and times[v][1] + 1 >= latest
                    latest = max(latest, times[v][0])
            cells = all(v in times or v in aside for v in t["seen"])
            out["compared"] += 1
            out["same_cells"] += cells
            out["same_order"] += order
            out["both"] += cells and order
            out["off_m_max"] = max(out["off_m_max"], round(t["off_m"], 2))
        return dict(out)


def one_switch_run(job: tuple) -> dict:
    policy, method, seed, ticks, faults = job
    over = [f"seed={seed}", "condition=D", f"os.policy={policy}"]
    if faults:                                     # objects nobody announced: the OS orders holds around them
        over += ["faults.rogue.rate_per_hour=60"]
    sim = type("Run", (WithContexts,), {"method": method})(load_os_config("s_small", over))
    flown = Flown()
    sim.observers.append(flown)
    r = sim.run(ticks)
    c, m = sim.contexts, r["metrics"]
    q = sim.os.space.queue
    checks = [x[3] for xs in sim.restored.values() for x in xs if x[3] is not None]
    return {"policy": policy, "method": method, "seed": seed, "steps": ticks, "rogue_per_hour": 60 if faults else 0,
            "trips": m["flights_spawned"], "completed": m["flights_completed"], "given_up": m["flights_rejected"],
            "losses_of_separation": m["intrusions"], "of_these_with_rogues": m["intrusions_rogue"],
            "collisions": m["collisions"], "holds": m["holds"],
            "contexts": dict(c.stats), "slices": dict(getattr(q, "stats", {})),
            "delay_spread": dict(Counter(x["delay_max"] - x["delay_min"] for x in checks)),
            "wrong": [x for x in checks if not correct(x)][:10], "nonconforming": m["nonconformance_count"],
            "flown": flown.compare(sim.restored)}


def switch(out: Path, seeds, ticks: int, jobs: int) -> None:
    work = [(p, m, s, ticks, f) for s in seeds for p, m, f in
            (("rr_slice", "fine", False), ("fifo", "fine", True), ("fifo", "coarse", True))]
    rows = []
    with mp.get_context("spawn").Pool(jobs) as pool:
        for r in pool.imap(one_switch_run, work):
            rows.append(r)
            print(r, flush=True)
            (out / "switch.json").write_text(json.dumps(rows, indent=1))


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m sos.managers.bench")
    p.add_argument("what", choices=["memory", "fairness", "switch"])
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--horizons", type=int, nargs="+", default=[3600, 7200, 14400, 28800])
    p.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    p.add_argument("--ticks", type=int, default=2400)
    p.add_argument("--jobs", type=int, default=3)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    if a.what == "memory":
        memory(a.out, a.horizons)
    elif a.what == "switch":
        switch(a.out, a.seeds, a.ticks, a.jobs)
    else:
        rows = [greedy(q, p) for q in (False, True) for p in (False, True)]
        (a.out / "fairness.json").write_text(json.dumps(rows, indent=1))
        for r in rows:
            print(r)


if __name__ == "__main__":
    main()
