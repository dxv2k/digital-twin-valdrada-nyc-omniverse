"""What the renderer draws, read from a trace (`trace.py`), its `events.jsonl` and the stored result files."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

import numpy as np

from spatialos.kernel.calls import CLAIM_CONTINGENCY, CLAIM_KEEPOUT, ActorState, ClaimState

STEP_S = 0.1               # substep of the trace
GROUND_M = 2.0             # separation.ground_exclusion_m: lower than this is "on the pad"
KERNEL_VOLUME = CLAIM_CONTINGENCY | CLAIM_KEEPOUT
LIVE_CLAIM = (ClaimState.ACCEPTED, ClaimState.ACTIVATED, ClaimState.NONCONFORMING)


class Trace:
    """One run over the time window [t0, t1] (seconds)."""

    def __init__(self, folder: Path, t0: float, t1: float, trail_s: float = 12.0) -> None:
        if not json.loads((folder / "compare.json").read_text())["ok"]:
            raise SystemExit(f"{folder}: the re-run differs from the stored run")
        z = np.load(folder / "trace.npz")
        self.static, self.pads = z["static"], z["pads"]
        self.t0, self.t1 = t0, t1

        # positions[k, i]: drone fids[i] at substep k0 + k, NaN where it is not in the world
        self.k0 = max(1, round((t0 - trail_s) / STEP_S))
        k1 = round(t1 / STEP_S) + 2
        off, ids, pos = z["off"], z["ids"], z["pos"]
        a, b = off[self.k0], off[k1]
        steps = np.repeat(np.arange(k1 - self.k0), np.diff(off[self.k0:k1 + 1]))
        self.fids, col = np.unique(ids[a:b], return_inverse=True)
        self.positions = np.full((k1 - self.k0, len(self.fids), 3), np.nan, dtype=np.float32)
        self.positions[steps, col] = pos[a:b]
        self.index = {int(f): i for i, f in enumerate(self.fids)}

        self.intrusions, self.collisions = z["intrusions"], z["collisions"]
        self.flights, self.reasons = z["flights"], z["reasons"]
        self.claims, self.volumes = z["claims"], z["volumes"]
        self.contingency, self.faults = z["contingency"], z["faults"]

        actor_of: dict[int, list[tuple[int, int]]] = {}
        for tick, actor, fid in z["actor_of"].tolist():
            actor_of.setdefault(actor, []).append((tick, fid))

        def fid_at(actor: int, t: int) -> int:
            """Actor slots are reused: the flight that has had this one last."""
            return next((f for tick, f in reversed(actor_of.get(actor, ())) if tick <= t + 1), 0)

        self.refused, self.signals = [], []        # (tick, fid), (tick, fid, name, cause)
        self.transitions = []                      # (tick, fid, ActorState), from the start of the run
        for line in open(folder / "events.jsonl"):
            e = json.loads(line)
            if e["kind"] == "actor_state" and e["t"] <= t1:
                self.transitions.append((e["t"], fid_at(e["actor"], e["t"]), ActorState[e["detail"]["to"]]))
            if not t0 - 5 <= e["t"] <= t1:
                continue
            if e["kind"] == "claim_decision" and e["detail"]["result"] < 0:
                self.refused.append((e["t"], fid_at(e["actor"], e["t"])))
            elif e["kind"] == "signal":
                self.signals.append((e["t"], fid_at(e["actor"], e["t"]), e["detail"]["name"], e["detail"]["cause"]))

    # ---- drones
    def at(self, t: float) -> np.ndarray:
        """(len(fids), 3) positions at time t, linear between two substeps."""
        s = t / STEP_S - self.k0
        k = min(max(int(s), 0), len(self.positions) - 2)
        w = min(max(s - k, 0.0), 1.0)
        a, b = self.positions[k], self.positions[k + 1]
        return np.where(np.isnan(b), a, a * (1.0 - w) + b * w)

    def position(self, fid: int, t: float):
        i = self.index.get(int(fid))
        p = None if i is None else self.at(t)[i]
        return None if p is None or np.isnan(p[0]) else p

    def trails(self, t: float, length_s: float, points: int = 24) -> np.ndarray:
        """(points, len(fids), 3), oldest first."""
        return np.stack([self.at(max(t - length_s * (1.0 - i / (points - 1)), self.k0 * STEP_S))
                         for i in range(points)])

    # ---- counters, from t0 to t
    def count(self, episodes: np.ndarray, t: float) -> int:
        start = episodes[:, 2] * STEP_S
        return int(np.count_nonzero((start >= self.t0 - 1e-9) & (start <= t + 1e-9)))

    def given_up(self, t: float) -> int:
        end = self.flights[:, 4]
        gave_up = np.isin(self.reasons, ("max_ground_delay", "no_route"))
        return int(np.count_nonzero(gave_up & (end >= self.t0) & (end <= t)))

    def refusals(self, t: float) -> int:
        return sum(self.t0 <= tick <= t for tick, _ in self.refused)

    # ---- the kernel at time t
    def state(self, t: float) -> dict[int, ActorState]:
        """Every flight's last change of actor state. A flight without one is FLYING since it connected."""
        return {fid: s for tick, fid, s in self.transitions if tick <= t}

    @lru_cache(maxsize=4)
    def tubes(self, tick: int) -> tuple[dict[int, tuple[np.ndarray, np.ndarray]], np.ndarray]:
        """({fid: (voxels claimed from now on, those valid now)}, voxels closed by a contingency), as bool grids."""
        own, closed = {}, np.zeros(self.static.shape, dtype=bool)
        for _, _, fid, state, flags, a, b in self.claims[self.claims[:, 0] == tick].tolist():
            v = self.volumes[a:b].astype(np.int64)
            cells = v[:, 0], v[:, 1], v[:, 2]
            if flags & KERNEL_VOLUME or state == ClaimState.CONTINGENT:
                closed[cells] = True
            elif state in LIVE_CLAIM:
                if fid not in own:
                    own[fid] = np.zeros_like(closed), np.zeros_like(closed)
                own[fid][0][cells] = True
                now = v[(v[:, 3] <= tick) & (v[:, 4] > tick)]
                own[fid][1][now[:, 0], now[:, 1], now[:, 2]] = True
        return own, closed

    def contingency_of(self, fid: int, t: float):
        """(x, y, radius) of the contingency volume at time t, the radius linear between ticks; None before it."""
        rows = self.contingency[self.contingency[:, 1] == fid]
        rows = rows[(rows[:, 0] >= int(t)) & (rows[:, 0] <= int(t) + 1)]
        if not len(rows) or rows[0, 0] != int(t):
            return None
        w = t - int(t) if len(rows) > 1 else 0.0
        return tuple((rows[0, 2:] * (1 - w) + rows[-1, 2:] * w).tolist())


# ---- numbers of the stored results -----------------------------------------------------------------------------
def report_table(path: Path, heading: str) -> list[dict[str, str]]:
    """The markdown table under `## <heading>` as one dict per row."""
    section = path.read_text().split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    rows = [[c.strip() for c in line.strip("|").split("|")] for line in section.splitlines() if line.startswith("|")]
    return [dict(zip(rows[0], r)) for r in rows[2:]]


def result_numbers(repo: Path, runs: Path) -> dict:
    """Every number of the title, side-by-side total and end card, with the place it was read from."""
    report = repo / "docs/spatialos/reports/report.md"
    worklog = repo / "docs/spatialos/WORKLOG.md"
    results = {(r["Condition"], r["Scenario"]): r for r in report_table(report, "Results")}
    kernel = {(r["Condition"], r["Scenario"]): r for r in report_table(report, "Kernel")}
    out: dict = {}

    def add(key, value, source):
        out[key] = {"value": value, "source": source}

    def number(text):
        return float(text.replace(",", "").rstrip("%"))

    for c in "BD":
        r = results[c, "s1k"]
        add(f"s1k_{c}_intrusions", number(r["Intrusions"]), f"report.md, Results, row {c} s1k, Intrusions = {r['Intrusions']}")
        add(f"s1k_{c}_airborne", number(r["Mean airborne"]),
            f"report.md, Results, row {c} s1k, Mean airborne = {r['Mean airborne']}")
    text = report.read_text()
    for s in ("s_small", "s1k", "s10k"):
        share = re.search(rf"`{s}` D: .*?([\d.]+) % of the flights given up", text).group(1)
        add(f"{s}_given_up_pct", float(share), f"report.md, 'Traffic actually flown', {s} D = {share} %")
    r = kernel["E", "s10k"]
    add("s10k_rtf", number(r["Real-time factor"]), f"report.md, Kernel, row E s10k, Real-time factor = {r['Real-time factor']}")
    tests = re.search(r"`uv run pytest`: (\d+) passed", worklog.read_text()).group(1)
    add("tests_passed", int(tests), f"WORKLOG.md, Log, '{tests} passed'")
    for c in "BD":
        name = f"s_small_{c}_1"
        m = json.loads((runs / name / "metrics.json").read_text())["metrics"]
        for key in ("intrusions", "collisions", "flights_completed", "flights_rejected"):
            add(f"{name}_{key}", m[key], f"runs/main/{name}/metrics.json, {key} = {m[key]}")
    return out
