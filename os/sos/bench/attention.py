"""Benchmark of human attention: does a sampled twin know how many people are where nobody measures? (os/DESIGN.md section 4)

    uv run --group crowd python -m sos.bench.attention_truth --world 1 ...      the hidden crowds first (os/reports/attention.md)
    uv run --group crowd python -m sos.bench.attention [--jobs 4]               everything that is missing, then the report
    uv run --group crowd python -m sos.bench.attention --only report

Real world = recordings of `attention_truth` (synthetic JuPedSim crowds). Twin = `CrowdTwin`, which starts from the gravity prior
and is corrected, in the order of time, by count stations at some of the 17 places and by cameras. Error = median over the
held-out places of |estimate - counted| / counted. Parameters of the twin were set on worlds 101 and 102, which are in no result.
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import time
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")            # the sweep runs one trial per core; the latency is that of one core

import numpy as np
from scipy import stats

from sos.sampler import Sample, Sampler
from sos.sampler.crowd import CameraSource, CountStation, camera_sites
from sos.twin import Twin
from sos.twin.crowd import CrowdTwin
from sos.twin.walk import HEADINGS, SHAPE, WalkModel, build, centre
from spatialos.crowd import area as area_mod
from spatialos.crowd.frame import BOX, DAILY, NAMES, PLACES
from spatialos.crowd.score import SETTINGS, TOP_CELL, WALL_Z, heights, north_wall, scores, sight

RUNS = Path("os/runs/attention")
REPORTS = Path("os/reports")
AREA, TOPS = Path("out/crowd/area.pkl"), Path("out/crowd/top.npy")
WORLDS, DRAWS = (1, 2, 3, 4, 5, 6), 17            # 17 draws: every place is held out equally often
PLACES_N, CAMERAS_N = (0, 2, 4, 8, 12, 16), (0, 2, 5, 10)
LOOK_S, COUNT_S, CORRECT_S = 15.0, 60.0, 60.0
FILM_BOX = (470.0, 540.0, 320.0, 490.0)    # u, v of Broadway's plaza, 44th to 46th Street
MARKS_MIN = (1, 2, 5, 10, 20, 30)


class Recording:
    """A hidden crowd, read back in the order of time, with the two functions the sensors need."""

    def __init__(self, name: str) -> None:
        d = np.load(RUNS / f"{name}.npz")
        self.meta = json.loads((RUNS / f"{name}.json").read_text())
        p = d["people"]
        self.seconds, first = np.unique(p[:, 0], return_index=True)
        self.first = np.append(first, len(p))
        self.uv, self.heading = p[:, 2:4].astype(float), p[:, 4].astype(float)
        self.hits = [np.sort(d["passes"][d["passes"][:, 1] == q, 0]) for q in range(len(PLACES))]
        self.begin, self.end = self.meta["begin_s"], self.meta["end_s"]
        self.counted = np.array(self.meta["counted_h"])

    def people(self, t: float) -> np.ndarray:
        k = max(np.searchsorted(self.seconds, t + 1e-3) - 1, 0)
        return self.uv[self.first[k] : self.first[k + 1]]

    def passed(self, line: int, t0: float, t1: float) -> int:
        return int(np.diff(np.searchsorted(self.hits[line], [t0, t1], "right"))[0])


class Wall:
    """Attention of the north wall of One Times Square: 54 patches, the 4 gaze settings of spatialos.crowd.score."""

    def __init__(self, model: WalkModel) -> None:
        top = heights(TOPS)
        self.patches = north_wall(top)
        self.side = len(top)
        cells = np.flatnonzero(model.walkable > 0)
        at = centre(cells)
        self.sees = np.zeros((len(top) ** 2, len(self.patches)), bool)
        for k, p in enumerate(self.patches):
            self.sees[self.flat(at), k] = sight(top, at, p)
        # seconds of attention per second of presence on each (cell, heading): scores() sums over samples, so one patch at a time
        n = len(cells)
        per = np.zeros((n * HEADINGS, len(SETTINGS) * len(self.patches)), np.float32)
        for h in range(HEADINGS):
            per[h::HEADINGS] = self._each(at, np.full(n, h * np.pi / 4)).reshape(n, -1)
        col = (cells[:, None] * HEADINGS + np.arange(HEADINGS)).ravel()
        self.rows = np.asarray(model.dwell[:, col] @ per)     # (K, settings * patches)

    def flat(self, at) -> np.ndarray:
        return np.clip((at / TOP_CELL).astype(int), 0, self.side - 1) @ (self.side, 1)

    def _each(self, at, heading) -> np.ndarray:
        """(N, settings, patches): `scores` of every sample alone."""
        from spatialos.crowd.score import EYE_M, PATCH_M

        d = self.patches[:, :2] - at[:, None]
        r = np.sqrt((d**2).sum(-1) + (self.patches[:, 2] - EYE_M) ** 2)
        cos = (d[..., 0] * np.cos(heading)[:, None] + d[..., 1] * np.sin(heading)[:, None]) / r
        angle = np.degrees(np.arccos(np.clip(cos, -1, 1)))
        width = 2 * np.degrees(np.arctan(PATCH_M / 2 / r))
        seen = self.sees[self.flat(at)]
        return np.stack([seen * 2.0 ** (-((angle / th) ** 2)) * np.minimum(1, width / a0) for th, a0 in SETTINGS], 1)

    def truth(self, r: Recording) -> np.ndarray:
        """(settings, patches) seconds per hour, from the recorded people."""
        weight = np.full(len(r.uv), 3600.0 / (r.end - r.begin) * (r.seconds[1] - r.seconds[0]))
        return scores(r.uv, r.heading, weight, self.patches, self.sees[self.flat(r.uv)])


@lru_cache(1)
def setting() -> tuple:
    """(walking model, camera sites, what the model sees from each, wall). Takes about 12 minutes, so it is kept in RUNS: delete setting.pkl after a change."""
    path = RUNS / "setting.pkl"
    if not path.exists():
        area = area_mod.load(AREA)
        model = build(area)
        sites = camera_sites(area, model.walkable, heights(TOPS))
        seen = [model.see(v.cells()) for v in sites]
        path.write_bytes(pickle.dumps((model, sites, seen, Wall(model)), protocol=5))
    return pickle.loads(path.read_bytes())


@lru_cache(2)
def recording(name: str) -> tuple[Recording, np.ndarray]:
    """A hidden crowd and the true attention on the wall."""
    r = Recording(name)
    return r, setting()[3].truth(r)


def design(world: int, draw: int, sites: int) -> tuple[np.ndarray, np.ndarray]:
    """(order in which the 17 places get a station, random order of the camera sites) of a draw; the last place differs
    between draws."""
    rng = np.random.default_rng([world, 99])
    last = rng.permutation(len(PLACES))[draw % len(PLACES)]
    rng = np.random.default_rng([world, draw, 98])
    return np.append(rng.permutation(np.delete(np.arange(len(PLACES)), last)), last), rng.permutation(sites)


def relative(got, want) -> np.ndarray:
    return np.abs(got - want) / want


def rules(where: np.ndarray, value: np.ndarray, k: int) -> tuple[float, float]:
    """(mean of the sampled places, the deck's rule 1 / distance^2) at place k."""
    w = 1 / np.maximum(((PLACES[where] - PLACES[k]) ** 2).sum(1), 1e-6)
    return float(value.mean()), float((w * value).sum() / w.sum())


def trial(job: tuple) -> dict:
    """One crowd, one choice of stations and cameras: runs the sampler and the twin through the recording."""
    name, n, c, draw, *rule = job
    rule = rule[0] if rule else "chosen"                        # "chosen" by the twin for the places it knows least, or "random"
    model, sites, seen, wall = setting()
    r, want = recording(name)
    model = model.busier(r.meta["scale"])                     # the twin knows how busy the hour is, not where
    order, lottery = design(r.meta["world"], draw, len(sites))
    stations, held = order[:n], order[n:]
    seed = 1000 * r.meta["world"] + draw
    crowd = CrowdTwin(model, seed=seed)
    if rule == "random":
        at = lottery[:c]
    else:                                                     # the twin imagines the stations at work, then asks for views
        plan = CrowdTwin(model, seed=seed)
        plan.assimilate([Sample(f"line:{q}", 0.0, "people/h", plan.lines()[0][q], 0.03 * plan.lines()[0][q], "plan") for q in stations])
        at = plan.best_views(seen, c)
    views = [sites[k] for k in at]
    sampler = Sampler([CountStation(int(q), r.passed, COUNT_S, seed) for q in stations] + [CameraSource(v, r.people, LOOK_S, seed) for v in views])
    for k in at:
        crowd.watch(sites[k], seen[k])
    twin = Twin([crowd])
    marks, sample_s, twin_s, steps, got = {}, 0.0, [], 0, []
    for t in np.arange(r.begin, r.end + 1e-6, LOOK_S):
        t0 = time.perf_counter()
        got += sampler.collect(float(t))
        t1 = time.perf_counter()
        sample_s += t1 - t0
        steps += 1
        if got and (t - r.begin) % CORRECT_S == 0:
            twin.assimilate(got)
            twin_s.append(time.perf_counter() - t1)
            got = []
        minute = (t - r.begin) / 60
        if minute in MARKS_MIN:
            marks[int(minute)] = [float(x) for x in crowd.lines()[0]]
    now = r.end
    estimate = np.array([twin.estimate(f"line:{q}", now, "people/h") for q in range(len(PLACES))])
    t0 = time.perf_counter()
    twin.estimate("line:0", now, "people/h")
    out = {"world": r.meta["world"], "crowd": name, "places": n, "cameras": c, "rule": rule, "draw": draw, "views": [v.name for v in views], "stations": stations.tolist(), "held_out": held.tolist(),
           "counted_h": r.counted.tolist(), "estimate_h": estimate[:, 0].tolist(), "error_h": estimate[:, 1].tolist(), "after_min": marks,
           "line_in_view": [bool(any(v.sees(model.lines[q].mean(0)[None])[0] for v in views)) for q in range(len(PLACES))],
           "samples": sampler.taken, "sample_ms_per_step": 1e3 * sample_s / steps,
           "correct_ms": 1e3 * float(np.mean(twin_s)) if twin_s else 0.0, "correct_ms_p90": 1e3 * float(np.percentile(twin_s, 90)) if twin_s else 0.0,
           "estimate_ms": 1e3 * (time.perf_counter() - t0), "alive_mean": r.meta["alive_mean"]}
    if n:
        # what the same stations give without a twin: their mean count over the recording
        value = np.array([r.passed(q, r.begin, r.end) for q in stations]) * 3600 / (r.end - r.begin)
        out["mean_h"], out["distance_h"] = np.array([rules(stations, value, k) for k in range(len(PLACES))]).T.tolist()
    got = crowd.region(wall.rows)[0].reshape(want.shape)
    across = len(wall.patches) // len(WALL_Z)
    rank = lambda x, y: float(stats.spearmanr(x, y).statistic)
    out["wall"] = [{"gaze": list(s), "median_error": float(np.median(relative(got[q], want[q]))), "rank": rank(got[q], want[q]),
                    "rank_in_row": float(np.mean([rank(a, b) for a, b in zip(got[q].reshape(-1, across), want[q].reshape(-1, across))]))} for q, s in enumerate(SETTINGS)]
    return out


def lines_of(path: Path) -> list[dict]:
    return [json.loads(s) for s in path.read_text().splitlines()] if path.exists() else []


def sweep(jobs: list[tuple], workers: int, out: Path) -> None:
    """Runs what `out` (JSON lines) does not have yet."""
    have = {(d["crowd"], d["places"], d["cameras"], d["draw"], d["rule"]) for d in lines_of(out)}
    todo = [j for j in jobs if j not in have]
    if not todo:
        return
    setting()                                                 # before the fork: the children share it
    with out.open("a") as f, ProcessPoolExecutor(workers) as pool:
        for k, d in enumerate(pool.map(trial, todo, chunksize=4)):
            f.write(json.dumps(d) + "\n"); f.flush()
            if k % 50 == 0:
                print(f"{out.name}: {k + 1} of {len(todo)}", flush=True)


def real_counts(draws: int = 17) -> list[dict]:
    """REAL data: the 17 published counts / 24, n of them given to the twin, the others predicted. No cameras: none exist."""
    model = setting()[0]
    want = DAILY / 24
    out = []
    for n in PLACES_N:
        for draw in range(draws):
            last = draw % len(PLACES)
            order = np.append(np.random.default_rng([draw, 97]).permutation(np.delete(np.arange(len(PLACES)), last)), last)
            given, held = order[:n], order[n:]
            twin = CrowdTwin(model, seed=draw)
            twin.assimilate([Sample(f"line:{q}", 0.0, "people/h", want[q], 0.03 * want[q], "timessquarenyc.org") for q in given])
            d = {"places": n, "draw": draw, "held_out": held.tolist(), "counted_h": want.tolist(), "estimate_h": twin.lines()[0].tolist(), "error_h": twin.lines()[1].tolist()}
            if n:
                d["mean_h"], d["distance_h"] = np.array([rules(given, want[given], k) for k in range(len(PLACES))]).T.tolist()
            out.append(d)
    return out


class Overlay(Recording):
    """Several recordings on top of each other: more people than one crowd can hold, for timing only."""

    def __init__(self, names: list[str]) -> None:
        self.parts = [Recording(n) for n in names]
        self.begin = self.parts[0].begin
        self.meta = {"scale": len(names), "alive_mean": sum(p.meta["alive_mean"] for p in self.parts)}

    def people(self, t: float) -> np.ndarray:
        return np.concatenate([p.people(t) for p in self.parts])

    def passed(self, line: int, t0: float, t1: float) -> int:
        return sum(p.passed(line, t0, t1) for p in self.parts)


def latency(crowds: list[list[str]], steps: int = 60) -> list[dict]:
    """RQ2 and RQ3: wall time of one step with every sensor due, in one process with one BLAS thread. Crowds: names of the
    recordings laid over each other."""
    _, sites, seen, _ = setting()
    out = []
    for names in crowds:
        r = Overlay(names)
        model = setting()[0].busier(r.meta["scale"])
        for n, c in [(2, 0), (4, 0), (8, 0), (16, 0), (16, 2), (16, 5), (16, 10), (16, 40), (16, 84)]:
            sampler = Sampler([CountStation(q, r.passed, 5.0) for q in range(n)] + [CameraSource(v, r.people, 5.0) for v in sites[:c]])
            crowd = CrowdTwin(model)
            for k in range(c):
                crowd.watch(sites[k], seen[k])
            twin = Twin([crowd])
            sampler.collect(r.begin)
            took = []
            for t in r.begin + 5.0 * np.arange(1, steps + 1):
                t0 = time.perf_counter(); got = sampler.collect(float(t))
                t1 = time.perf_counter(); twin.assimilate(got)
                t2 = time.perf_counter(); twin.estimate("line:16", float(t), "people/h")
                took.append((t1 - t0, t2 - t1, time.perf_counter() - t2, len(got)))
            a = np.array(took)
            whole = a[:, :3].sum(1)
            out.append({"crowd": "+".join(names), "people": r.meta["alive_mean"], "places": n, "cameras": c, "samples_per_step": float(a[:, 3].mean()),
                        "sample_ms": 1e3 * float(np.median(a[:, 0])), "correct_ms": 1e3 * float(np.median(a[:, 1])), "estimate_ms": 1e3 * float(np.median(a[:, 2])),
                        "sample_to_estimate_ms": 1e3 * float(np.median(whole)), "sample_to_estimate_ms_p90": 1e3 * float(np.percentile(whole, 90)),
                        "samples_per_s": float(a[:, 3].sum() / whole.sum()), "load_average": os.getloadavg()[0]})
            print(out[-1], flush=True)
    return out


def running(job: tuple) -> dict:
    """The twin as a running JuPedSim crowd beside the hidden one: same clock, its arrivals follow the corrected demand.
    places = cameras = 0 is the same crowd never corrected. Judged on what walks over the lines in the last 15 minutes."""
    from spatialos.crowd.sim import CONTROL, Crowd

    name, n, c, draw = job
    model, sites, seen, _ = setting()
    r = Recording(name)
    stations = design(r.meta["world"], draw, len(sites))[0][:n]
    seed = 1000 * r.meta["world"] + draw
    twin = CrowdTwin(model, seed=seed)
    if n:
        twin.assimilate([Sample(f"line:{q}", 0.0, "people/h", twin.lines()[0][q], 0.03 * twin.lines()[0][q], "plan") for q in stations])
    at = twin.best_views(seen, c)
    twin = CrowdTwin(model, seed=seed)
    for k in at:
        twin.watch(sites[k], seen[k])
    sampler = Sampler([CountStation(int(q), r.passed, COUNT_S, seed) for q in stations] + [CameraSource(sites[k], r.people, LOOK_S, seed) for k in at])
    crowd = Crowd(area_mod.load(AREA), twin.demand(), model.lines, gap=0.4, seed=seed)
    twin.correct(crowd)
    hits = np.zeros((round(r.end / 60) + 1, len(PLACES)))
    got, people = [], []
    for step in range(round(r.end / 0.2)):
        now = step * 0.2
        if now >= r.begin and step % round(LOOK_S / 0.2) == 0:
            got += sampler.collect(now)
            if got and step % round(CORRECT_S / 0.2) == 0:
                twin.assimilate(got)
                twin.correct(crowd)
                got = []
        crowd.control()
        hits[int(now // 60)] += (crowd.advance(CONTROL) != 0).sum(0)
        if step % 300 == 0:
            people.append(len(crowd.uid))
            if step % 1500 == 0:
                print(f"running {job}: {now / 60:.0f} min, {people[-1]} people", flush=True)
    true = np.array([[r.passed(q, 60.0 * m, 60.0 * m + 60) for q in range(len(PLACES))] for m in range(round(r.end / 60))])
    return {"crowd": name, "world": r.meta["world"], "places": n, "cameras": c, "draw": draw, "stations": stations.tolist(), "held_out": design(r.meta["world"], draw, len(sites))[0][8:].tolist(),
            "begin_s": r.begin, "simulated_per_min": hits[:-1].tolist(), "counted_per_min": true.tolist(), "people_per_min": people}


def film(name: str, out: Path, minutes: float = 10.0, every: float = 2.0) -> None:
    """Everything a film needs to show one recording: truth, twin and its error on a 10 m map, and the samples. The twin starts
    from its prior; 4 stations report from the start; from 60 s on, one camera more every 20 s, 10 in the end: the best 4 in
    FILM_BOX, where the film looks, then the best of the others."""
    edge = 10.0
    model, sites, seen, _ = setting()
    r = Recording(name)
    order = design(r.meta["world"], 0, len(sites))[0]
    stations, held = order[:4], order[4:]
    twin = CrowdTwin(model, seed=r.meta["world"])
    plan = CrowdTwin(model, seed=r.meta["world"])
    plan.assimilate([Sample(f"line:{q}", 0.0, "people/h", plan.lines()[0][q], 0.03 * plan.lines()[0][q], "plan") for q in stations])
    near = [k for k, v in enumerate(sites) if FILM_BOX[0] <= v.u <= FILM_BOX[1] and FILM_BOX[2] <= v.v <= FILM_BOX[3]]
    far = [k for k in range(len(sites)) if k not in near]
    at = [near[k] for k in plan.best_views([seen[k] for k in near], 4)] + [far[k] for k in plan.best_views([seen[k] for k in far], 6)]
    sampler = Sampler([CountStation(int(q), r.passed, 20.0) for q in stations])
    shape = (int(np.ceil((BOX[2] - BOX[0]) / edge)), int(np.ceil((BOX[3] - BOX[1]) / edge)))
    edges = [BOX[k] + edge * np.arange(shape[k] + 1) for k in (0, 1)]
    flat = lambda uv: np.clip((uv[:, 0] - BOX[0]) // edge, 0, shape[0] - 1).astype(int) * shape[1] + np.clip((uv[:, 1] - BOX[1]) // edge, 0, shape[1] - 1).astype(int)
    label = flat(centre(np.arange(SHAPE[0] * SHAPE[1])))
    ground = np.bincount(label, model.walkable, shape[0] * shape[1])
    open_ = np.flatnonzero(ground >= 10.0)
    number = np.full(len(ground), -1); number[open_] = np.arange(len(open_))
    maps = twin.density_rows(number[label], len(open_))

    def grid(x):
        full = np.full(len(ground), np.nan, np.float32); full[open_] = x
        return full.reshape(shape)

    where = {f"line:{q}": (0, q, *model.lines[q].mean(0)) for q in stations} | {f"camera:{sites[k].name}": (1, i, sites[k].u, sites[k].v) for i, k in enumerate(at)}
    log, keep = [], {k: [] for k in ("t", "truth", "twin", "twin_error", "metric", "line_estimate", "line_error")}
    on = np.array([60.0 + 20.0 * k for k in range(len(at))])
    window = 30                                               # seconds the truth is averaged over
    counts = np.stack([np.bincount(flat(r.people(r.begin + s)), minlength=len(ground)) for s in np.arange(0, minutes * 60 + 1)])
    prior = None
    for s in np.arange(0.0, minutes * 60 + 0.1, every):
        now = r.begin + s
        for k in np.flatnonzero((on <= s) & (on > s - every)):
            twin.watch(sites[at[k]], seen[at[k]])
            sampler.add(CameraSource(sites[at[k]], r.people, 4.0))
        if prior is None:
            prior = [grid(x) for x in twin.region(maps)]
        got = sampler.collect(now)
        twin.assimilate(got)
        log += [(g.t, *where[g.place], g.value, g.error) for g in got]
        if got or not keep["t"]:
            value, error = twin.region(maps)
            line, line_error = twin.lines()
        a = int(s)
        keep["t"].append(now); keep["truth"].append(grid(counts[max(a - window, 0) : a + 1].mean(0)[open_] / ground[open_]))
        keep["twin"].append(grid(value)); keep["twin_error"].append(grid(error))
        keep["line_estimate"].append(line); keep["line_error"].append(line_error)
        keep["metric"].append(np.median(relative(line, r.counted)[held]))
    cameras = np.array([(v.u, v.v, v.height, v.yaw, v.half_angle, v.range_m, t) for v, t in zip((sites[k] for k in at), r.begin + on)])
    np.savez_compressed(out, edges_u=edges[0], edges_v=edges[1], prior=prior[0], prior_error=prior[1], cameras=cameras, samples=np.array(log), lines=model.lines,
                        stations=stations, held_out=held, camera_sites=np.array([sites[k].name for k in at]), counted=r.counted, names=np.array(NAMES), atrk=str(RUNS / r.meta["atrk"]), atrk_t0=r.meta["atrk_t0_s"],
                        **{k: np.array(v, np.float32) for k, v in keep.items()})
    print(out, f"held-out error {keep['metric'][0]:.0%} at the start, {keep['metric'][-1]:.0%} at the end")


SWEEP = [(n, c, "chosen") for n in PLACES_N for c in CAMERAS_N] + [(n, c, "random") for n in (0, 8, 16) for c in (5, 10)]
BUSY, BUSY_CELLS = ("world1_x2",), [(0, 0, "chosen"), (8, 0, "chosen"), (16, 0, "chosen"), (0, 10, "chosen"), (8, 10, "chosen")]
RUNNING = [("world2", 0, 0, 0), ("world2", 8, 5, 0), ("world5", 8, 5, 1), ("world6", 8, 5, 2)]


def exists(name: str) -> bool:
    return (RUNS / f"{name}.json").exists()                   # written last


def main() -> int:
    from sos.bench.attention_report import write

    steps = ("sweep", "busy", "latency", "real", "running", "report")
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--only", choices=steps, nargs="+", default=steps)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--film", help="name of a recording with tracks: writes RUNS/film.npz and stops")
    args = p.parse_args()
    if args.film:
        film(args.film, RUNS / "film.npz")
        return 0
    out = REPORTS / "attention"
    out.mkdir(parents=True, exist_ok=True)
    worlds = [f"world{w}" for w in WORLDS if exists(f"world{w}")]
    busy = [b for b in BUSY if exists(b)]
    if missing := {*(f"world{w}" for w in WORLDS), *BUSY} - {*worlds, *busy}:
        print("no recording (sos.bench.attention_truth) of", *sorted(missing))
    if "sweep" in args.only:
        sweep([(w, n, c, d, rule) for w in worlds for n, c, rule in SWEEP for d in range(DRAWS)], args.jobs, out / "sweep.jsonl")
    if "busy" in args.only:
        sweep([(b, n, c, d, rule) for b in busy for n, c, rule in BUSY_CELLS for d in range(DRAWS)], args.jobs, out / "busy.jsonl")
    if "latency" in args.only and not ((out / "latency.json").exists() and args.only == steps):
        (out / "latency.json").write_text(json.dumps(latency([worlds[:1], worlds[:3], worlds]), indent=1))
    if "real" in args.only:
        (out / "real_counts.json").write_text(json.dumps(real_counts()))
    if "running" in args.only:
        have = {(d["crowd"], d["places"], d["cameras"], d["draw"]) for d in lines_of(out / "running.jsonl")}
        todo = [j for j in RUNNING if j not in have and exists(j[0])]
        if todo:
            with (out / "running.jsonl").open("a") as f, ProcessPoolExecutor(min(args.jobs, 2)) as pool:
                for d in pool.map(running, todo):
                    f.write(json.dumps(d) + "\n"); f.flush()
    if "report" in args.only:
        write(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
