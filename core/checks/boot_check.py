"""Boot the headless core on a compiled tile set and step traffic & walkers across test locations."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from core.env.runtime import set_query  # noqa: E402

set_query("?shot=1&hud=0&life=0&clean=1")

from core.sim.world import create_world  # noqa: E402
from core.world.streamer import TILES_DIR  # noqa: E402
from sim.shared.geo import unproject  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Headless core boot & simulation benchmark")
    ap.add_argument("--tiles", default=None)
    ap.add_argument("--at", default="columbia:744,-2733")
    ap.add_argument("--frames", type=int, default=300)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--json", dest="json_out", default=None)
    args = ap.parse_args()

    places: list[dict] = []
    for s in args.at.split(";"):
        s = s.strip()
        if not s:
            continue
        if ":" in s:
            name, xz = s.split(":", 1)
        else:
            name, xz = s, s
        xs, zs = xz.split(",", 1)
        places.append({"name": name, "x": float(xs), "z": float(zs)})

    tiles_dir = os.path.abspath(args.tiles) if args.tiles else TILES_DIR
    t0 = time.perf_counter()
    W = create_world(seed=args.seed, tiles_dir=tiles_dir)
    print(
        f"[boot] {tiles_dir}: world in {W.bootMs / 1000.0:.1f} s, "
        f"{len(W.streamer.manifest['tiles'])} tiles in the manifest, "
        f"{len(W.streamer.bridges)} bridges ({len(W.streamer.bridge_roads)} carry traffic)"
    )

    rows: list[dict] = []
    for P in places:
        lon, lat = unproject(P["x"], P["z"])
        lon2, lat2 = unproject(P["x"], P["z"] - 200.0)
        W.set_path(
            {
                "duration": 1e6,
                "ease": 0,
                "keys": [
                    {"p": [lon, lat, 30], "look": [lon2, lat2, 0]},
                    {"p": [lon + 1e-6, lat + 1e-6, 30], "look": [lon2, lat2, 0]},
                ],
            }
        )
        s0_loaded = W.streamer.stats["loaded"]
        s0_unloaded = W.streamer.stats["unloaded"]
        f0 = W.frame
        tl = time.perf_counter()
        W.step(0.0)
        load_s = time.perf_counter() - tl
        ring = W.streamer.stats["near"]
        ts = time.perf_counter()
        for _ in range(args.frames):
            W.step(1.0 / 30.0)
        step_ms = ((time.perf_counter() - ts) * 1000.0) / max(1, args.frames)
        terr = W.streamer.terrain_at(P["x"], P["z"])
        row = {
            "name": P["name"],
            "x": P["x"],
            "z": P["z"],
            "ring": ring,
            "loaded": W.streamer.stats["loaded"] - s0_loaded,
            "unloaded": W.streamer.stats["unloaded"] - s0_unloaded,
            "loadS": round(load_s, 2),
            "terrain": terr,
            "road": bool(W.streamer.road_at(P["x"], P["z"], 40.0)),
            "edges": len(W.traffic.edges),
            "walkEdges": len(W.peds.walkEdges) if W.peds else 0,
            "signals": len(W.traffic.signals),
            "cars": len(W.traffic.cars),
            "walkers": len(W.peds.peds) if W.peds else 0,
            "stepMs": round(step_ms, 2),
            "frames": W.frame - f0,
        }
        rows.append(row)
        terr_str = "none" if row["terrain"] is None else f"{row['terrain']:.2f}"
        print(
            f"[boot] {P['name']} ({P['x']}, {P['z']}): ring {row['ring']} tiles "
            f"({row['loaded']} loaded, {row['unloaded']} unloaded) in {row['loadS']} s; "
            f"terrain {terr_str}, a road within 40 m: {row['road']}; "
            f"traffic edges {row['edges']}, signals {row['signals']}, walk edges {row['walkEdges']}; "
            f"after {args.frames} steps {row['cars']} cars, {row['walkers']} walkers, {row['stepMs']} ms a step"
        )
    print(f"[boot] done in {time.perf_counter() - t0:.1f} s")
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump({"tilesDir": tiles_dir, "seed": args.seed, "frames": args.frames, "rows": rows}, fh, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
