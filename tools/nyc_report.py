"""docs/spatialos/reports/nyc.md: the NYC runs beside the synthetic ones, the layers flown, why flights were given up and
claim requests refused, and the Isaac Sim measurements (M5). The full tables of every run come from `spatialos.report`.

    uv run python -m tools.nyc_report runs/nyc runs/main --m5 runs/m5 > docs/spatialos/reports/nyc.md
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

import numpy as np

from spatialos.config import grid_of, load_config, rng_stream
from spatialos.kernel.errno import errname
from spatialos.lib.route import RoutePlanner
from spatialos.scenario import generate_trips
from spatialos.world.city import load_or_generate_city, place_pads

ORDER = ("s_small", "nyc_small", "nyc_small_high", "s1k", "nyc_s1k", "nyc_s1k_high", "s10k", "nyc_s10k", "nyc_s10k_high")


def runs_of(folders: list[Path], conditions: str) -> dict[tuple[str, str], list[Path]]:
    """Fault-free runs by (scenario, condition), in table order."""
    out: dict[tuple[str, str], list[Path]] = {}
    for folder in folders:
        for path in sorted(folder.glob("*/metrics.json")):
            m = json.loads(path.read_text())
            if m["faults"] == "none" and m["condition"] in conditions and m["scenario"] in ORDER:
                out.setdefault((m["scenario"], m["condition"]), []).append(path.parent)
    return dict(sorted(out.items(), key=lambda kv: (ORDER.index(kv[0][0]), kv[0][1])))


def share(n: float, total: float) -> str:
    return f"{100.0 * n / total:.1f} %" if total else "–"


def metrics(run: Path) -> dict:
    return json.loads((run / "metrics.json").read_text())["metrics"]


def layer_table(groups) -> list[str]:
    """Share of departed flights by position of the layer (lowest first): the four cruise layers of each scenario."""
    out = ["| Scenario | Condition | Cruise layers (m) | Flights departed | 1st layer | 2nd | 3rd | 4th |", "|---|---|---|---:|---:|---:|---:|---:|"]
    for (scenario, condition), runs in groups.items():
        cfg = load_config(runs[0] / "config.yaml")
        grid = grid_of(cfg)
        c = Counter()
        for r in runs:
            c.update({int(k): v for k, v in metrics(r)["cruise_layer_counts"].items()})
        total = sum(c.values())
        heights = " / ".join(f"{grid.layer_center_z(iz):.0f}" for iz in grid.cruise_layers)
        out.append(f"| {scenario} | {condition} | {heights} | {total / len(runs):,.0f} | "
                   + " | ".join(share(c[iz], total) for iz in grid.cruise_layers) + " |")
    return out


def given_up_table(groups) -> list[str]:
    out = ["| Scenario | Condition | Flights ended | Arrived | No route: buildings in every layer | No free slot in 8 tries | Other |",
           "|---|---|---:|---:|---:|---:|---:|"]
    for (scenario, condition), runs in groups.items():
        c = Counter()
        for r in runs:
            c.update(metrics(r)["end_reasons"])
        total = sum(c.values())
        other = {k: v for k, v in c.items() if k not in ("arrived", "no_route", "max_ground_delay")}
        text = ", ".join(f"{k} {share(v, total)}" for k, v in sorted(other.items())) or "–"
        out.append(f"| {scenario} | {condition} | {total / len(runs):,.0f} | {share(c['arrived'], total)} | "
                   f"{share(c['no_route'], total)} | {share(c['max_ground_delay'], total)} | {text} |")
    return out


def refusal_table(groups) -> list[str]:
    """Refused requests of the measured window by their first conflicting volume."""
    out = ["| Scenario | Condition | Requests refused | First conflict in a pad column | in cruise space | Other error |",
           "|---|---|---:|---:|---:|---:|"]
    for (scenario, condition), runs in groups.items():
        c = Counter()
        for r in runs:
            cfg = load_config(r / "config.yaml")
            grid, seed = grid_of(cfg), int(cfg["seed"])
            static = load_or_generate_city(cfg, grid, rng_stream(seed, "city"))
            pads = place_pads(cfg, grid, static, rng_stream(seed, "pads"))
            columns = {(ix, iy) for ix, iy, _ in grid.voxels_of(pads).tolist()}
            t0 = float(cfg["scenario"]["warmup_s"])
            with open(r / "events.jsonl") as f:
                for line in f:
                    if '"claim_decision"' not in line:
                        continue
                    e = json.loads(line)
                    d = e["detail"]
                    if e["t"] < t0 or d["result"] >= 0:
                        continue
                    if not d["conflicts"]:
                        c[errname(d["result"])] += 1
                        continue
                    ix, iy, _ = grid.unvid(d["conflicts"][0][0])
                    c["column" if (ix, iy) in columns else "cruise"] += 1
        total = sum(c.values())
        other = ", ".join(f"{k} {share(v, total)}" for k, v in c.items() if k not in ("column", "cruise")) or "–"
        out.append(f"| {scenario} | {condition} | {total / len(runs):,.0f} | {share(c['column'], total)} | "
                   f"{share(c['cruise'], total)} | {other} |")
    return out


def city_table(groups) -> list[str]:
    out = ["| Scenario | Area (ENU metres of the stage) | Grid | Static voxels | Share | Ground cells under a building | Highest building (m) | Land | Pad cells |",
           "|---|---|---|---:|---:|---:|---:|---:|---:|"]
    for scenario in dict.fromkeys(s for s, _ in groups):
        cfg = load_config(scenario)
        path = cfg["city"]["static_occupancy"]
        if not path:
            continue
        with np.load(path) as z:
            occ, o = z["occ"], z["origin"]
            x1, y1 = o[0] + occ.shape[0] * z["voxel_size"][0], o[1] + occ.shape[1] * z["voxel_size"][1]
            out.append(f"| {scenario} | x {o[0]:,.0f} to {x1:,.0f}, y {o[1]:,.0f} to {y1:,.0f} | {' × '.join(map(str, occ.shape))} | "
                       f"{occ.sum():,} | {share(occ.sum(), occ.size)} | {share(occ[:, :, 0].sum(), occ[:, :, 0].size)} | "
                       f"{z['top_m'].max():.0f} | {share(z['land'].sum(), z['land'].size)} | {z['pad_ok'].sum():,} |")
    return out


def height_table(scenario: str, bases=(4, 10, 16, 20, 24, 28, 32, 36, 40), trips: int = 600) -> list[str]:
    """Share of random trips without a free straight line when the four cruise layers start at another height: the
    choice of the high-layer variants. `scenario`: one of them (its file reaches over the highest building)."""
    out = ["| Lowest to highest cruise layer (m) | Trips without a route |", "|---|---:|"]
    for base in bases:
        layers = [base, base + 2, base + 4, base + 6]
        cfg = load_config(scenario, {"grid": {"cruise_layers": layers, "free_layers": [iz + 1 for iz in layers]}})
        grid = grid_of(cfg)
        static = load_or_generate_city(cfg, grid, rng_stream(1, "city"))
        pads = place_pads(cfg, grid, static, rng_stream(1, "pads"))
        planner = RoutePlanner(grid, static, cfg["lib"])
        flights = generate_trips(cfg, pads, planner.unimpeded_time, rng_stream(1, "trips"))[:trips]
        blocked = sum(planner.plan(f.origin, f.dest, 10) is None for f in flights)
        out.append(f"| {grid.layer_center_z(layers[0]):.0f} to {grid.layer_center_z(layers[-1]):.0f} | {share(blocked, len(flights))} |")
    return out


SUMMARY = (("Intrusions", "intrusions"), ("/1,000 fh", "intrusions_per_1000fh"), ("Pair collisions", "collisions_pair"),
           ("In buildings", "collisions_static"), ("Mean airborne", "mean_airborne"), ("Flights spawned", "flights_spawned"),
           ("Completed", "flights_completed"), ("Given up", "flights_rejected"), ("Ground delay (s)", "ground_delay_mean_s"))


def number(v) -> str:
    return "–" if v is None else f"{v:,.0f}" if abs(v) >= 100 or v == int(v) else f"{v:,.1f}"


def summary_table(groups) -> list[str]:
    out = ["| Scenario | Condition | " + " | ".join(t for t, _ in SUMMARY) + " |", "|---|---|" + "---:|" * len(SUMMARY)]
    for (scenario, condition), runs in groups.items():
        values = [[metrics(r)[key] for r in runs] for _, key in SUMMARY]
        out.append(f"| {scenario} | {condition} | " + " | ".join(
            number(None if None in v else sum(v) / len(v)) for v in values) + " |")
    return out


# ---- M5
def match_table(stub: Path, isaac: Path) -> list[str]:
    """`nyc_small_high_E_<seed>` run with StubWorld and with IsaacWorld."""
    pairs = [(stub / p.name, p) for p in sorted(isaac.glob("nyc_small_high_E_[0-9]"))]
    keys = ("flights_spawned", "flights_completed", "flights_rejected", "intrusions", "collisions", "delay_mean_s", "delay_p95_s",
            "ground_delay_mean_s", "claims_decided", "claims_rejected", "holds", "mean_airborne", "peak_intervals")
    out = ["| Metric | " + " | ".join(f"Seed {a.name[-1]}: StubWorld | IsaacWorld" for a, _ in pairs) + " |",
           "|---|" + "---:|" * 2 * len(pairs)]
    for key in keys:
        out.append(f"| {key} | " + " | ".join(f"{metrics(a)[key]:,.10g} | {metrics(b)[key]:,.10g}" for a, b in pairs) + " |")
    same = [metrics(a) == metrics(b) for a, b in pairs]
    events = [(a / "events.jsonl").read_bytes() == (b / "events.jsonl").read_bytes() for a, b in pairs]
    out.append("| every metric equal | " + " | ".join(f"| {'yes' if x else 'NO'}" for x in same) + " |")
    out.append("| `events.jsonl` equal, byte for byte | " + " | ".join(f"| {'yes' if x else 'NO'}" for x in events) + " |")
    return out


def bench_table(path: Path) -> list[str]:
    out = ["| Drones | Frames per second | Frame, median (ms) | Frame, 95 % (ms) | Write of all positions (ms) | Pictures read back per second |",
           "|---:|---:|---:|---:|---:|---:|"]
    for r in json.loads(path.read_text()):
        out.append(f"| {r['instances']:,} | {r['fps']:.1f} | {r['frame_ms_median']:.1f} | {r['frame_ms_p95']:.1f} | "
                   f"{r['write_ms_median']:.1f} | {r['pictures_per_s']:.1f} |")
    return out


def radar_section(stub: Path, m5: Path) -> list[str]:
    los = [json.loads((p / "radar.json").read_text()) for p in sorted(m5.glob("los_E_[0-9]"))]
    kept = sum(r["in_sight"] for r in los) / sum(r["detections"] for r in los)
    same = all(metrics(p) == metrics(stub / p.name.replace("los_E", "nyc_small_high_E")) for p in m5.glob("los_E_[0-9]"))
    rtx = json.loads((m5 / "rtx_1tower/radar.json").read_text())
    probe = [json.loads(line.split(" ", 1)[1]) for line in open(m5 / "rtx_probe2.log") if line.startswith("[isaac] {")]
    four = [[int(v) for v in re.findall(r"\d+", line.split("seed 1:")[1])] for line in open(m5 / "rtx_4towers.log") if "seed 1: tick" in line]
    out = ["## Radar", "", "The runs above use the stub radar, as the acceptance test asks. The other two were tried on `nyc_small_high`, condition E.", "",
           "| Radar | Result |", "|---|---|",
           f"| Stub with a line-of-sight test (`isaac.radar=stub_los`), 3 whole runs | {100 * kept:.0f} % of the detections stay, the others "
           f"have a building in the way. Metrics {'equal to' if same else 'different from'} those without the test: without faults the actors' own reports are enough |",
           f"| RTX radar (`isaac.radar=rtx`), 4 radars on one tower, {rtx['ticks']} ticks | Sees {100 * rtx['rtx_seen']:.0f} % of the airborne drones, the stub "
           f"radar of the same tower {100 * rtx['stub_seen']:.0f} %. {rtx['rtx_false_per_tick']:.1f} detections a tick belong to no drone (stub: {rtx['stub_false_per_tick']:.1f}). "
           f"{rtx['wall_s'] / rtx['ticks']:.1f} s of computing per tick |",
           f"| RTX radar, 16 radars on four towers, stopped after {four[-1][0]} ticks | {four[-1][4]} detections a tick with {four[-1][2]} drones in the air: ghosts. "
           f"{(four[-1][1] - four[0][1]) / (four[-1][0] - four[0][0]):.0f} s of computing per tick |", "",
           "One RTX radar over Central Park, eight drones 30 to 420 m away and up to 220 m higher, 30 frames. Seen = a return within 15 m of the drone.", "",
           "| Profile, in the order of the test | Drones seen (of 8) | Farthest (m) |", "|---|---:|---:|"]
    for r in probe:
        hits = {int(d): n for d, n in r["returns_within_15_m_of_drone"].items()}
        out.append(f"| {r['profile']} | {sum(n > 0 for n in hits.values())} | {max((d for d, n in hits.items() if n), default='–')} |")
    return [*out, "", "The shipped profile is a car radar and drops echoes as weak as a 2 m drone's. In the test before this one the profile with 8 rays and "
            "5 degree cells saw all 8 drones; here it returned nothing. The cause is not known."]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("runs", nargs="+", type=Path, help="the first one holds the NYC runs")
    p.add_argument("--m5", type=Path, default=Path("runs/m5"))
    args = p.parse_args()
    b_and_d, d = runs_of(args.runs, "BD"), runs_of(args.runs, "D")
    text = (Path(__file__).with_name("nyc_report.md")).read_text()
    tables = {
        "city": city_table(d), "heights": height_table("nyc_s1k_high"), "summary": summary_table(runs_of(args.runs, "ABCDE")),
        "layers": layer_table(b_and_d), "ends": given_up_table(b_and_d), "refusals": refusal_table(d),
        "match": match_table(args.runs[0], args.m5), "fps": bench_table(args.m5 / "bench/bench.json"),
        "radar": radar_section(args.runs[0], args.m5),
    }
    for name, rows in tables.items():
        text = text.replace("{{" + name + "}}", "\n".join(rows))
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
