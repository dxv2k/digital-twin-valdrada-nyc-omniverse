"""Tables of docs/spatialos/reports/nyc.md that `spatialos.report` does not make: cruise layers actually flown, why
flights were given up and why claim requests were refused, from the run directories.

    uv run python -m tools.nyc_report runs/nyc [runs/main ...]
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

from spatialos.config import grid_of, load_config, rng_stream
from spatialos.kernel.errno import errname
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


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("runs", nargs="+", type=Path)
    args = p.parse_args()
    b_and_d, d = runs_of(args.runs, "BDE"), runs_of(args.runs, "DE")
    for title, rows in (("City", city_table(d)), ("Cruise layer flown", layer_table(b_and_d)),
                        ("Flights by how they ended", given_up_table(b_and_d)), ("Refused requests by cause", refusal_table(d))):
        print(f"## {title}\n", *rows, "", sep="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
