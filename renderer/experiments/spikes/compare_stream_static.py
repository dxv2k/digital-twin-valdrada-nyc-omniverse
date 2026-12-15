#!/usr/bin/env python3
"""The same camera through the streamed whole-city stage and through the static 24-tile stage, over the Python API.

    # capture (a core + renderer are up on PORT: run_omniverse.py [--stream] --port PORT); one tag per stack
    uv run --with numpy --with pillow python renderer/experiments/spikes/compare_stream_static.py capture --port 2481 --tag stream
    uv run --with numpy --with pillow python renderer/experiments/spikes/compare_stream_static.py capture --port 2482 --tag static
    # compare the two captures
    uv run --with numpy --with pillow python renderer/experiments/spikes/compare_stream_static.py diff

`capture` puts the spectator and four sensor groups (yaw 0/90/180/270, RGB + semantic + instance + depth) at the Harlem start
(W 120th St & Amsterdam Ave, 40 m up) and writes out/spikes/stream/compare/<tag>.npz, <tag>_<yaw>_rgb.png and
<tag>_<yaw>_semantic.png. `diff` prints, per view: the class histograms of both, the classes that appear in only one, the
share of pixels whose class agrees where both are drawn, the depth and RGB differences, and the instance rows (how many objects,
by class, and how many carry a static building id), and writes out/spikes/stream/compare/compare.json.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "PythonAPI"))
sys.path.insert(0, str(REPO / "renderer"))
sys.path.insert(0, str(REPO / "renderer" / "tests" / "acceptance"))     # check_stream_e2e

import numpy as np  # noqa: E402

OUT = REPO / "out" / "spikes" / "stream" / "compare"
LAT, LON = 40.80955, -73.95905
YAWS = (0.0, 90.0, 180.0, 270.0)


def capture(args) -> int:
    import spatialtwin
    from check_stream_e2e import capture_view

    OUT.mkdir(parents=True, exist_ok=True)
    client = spatialtwin.Client("127.0.0.1", args.port, timeout=30.0)
    client.set_timeout(900.0)
    client.wait_for_renderer(timeout=900.0, progress=print)
    world = client.get_world()
    world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
    m = world.get_map()
    lib = world.get_blueprint_library()
    spectator = world.get_spectator()
    loc = m.geolocation_to_location(LAT, LON, 0.0)
    store: dict[str, np.ndarray] = {}
    meta: dict = {"tag": args.tag, "views": []}
    for k, yaw in enumerate(YAWS):
        pose = spatialtwin.Transform(spatialtwin.Location(loc.x, loc.y, loc.z + 40.0), spatialtwin.Rotation(pitch=-15.0, yaw=yaw))
        spectator.set_transform(pose)
        t0 = time.time()
        loaded = world.wait_until_loaded(timeout=args.load_timeout) if k == 0 else None
        load_s = time.time() - t0
        got, tick_s = capture_view(world, lib, pose, args.width, args.height)
        if not all(d is not None for d in got.values()):
            print(f"yaw {yaw}: incomplete {[n for n, d in got.items() if d is None]}")
            continue
        sem = got["semantic"]
        classes = {int(c["id"]): str(c["name"]) for c in sem.classes}
        inst = got["instance"]
        rows = [{"id": int(o.id), "class": o.class_name, "actor": o.actor_id, "area": int(o.area)} for o in inst.labels]
        store[f"{int(yaw)}_rgb"] = got["rgb"].to_numpy()[..., :3]
        store[f"{int(yaw)}_semantic"] = sem.to_numpy()
        store[f"{int(yaw)}_depth"] = got["depth"].to_numpy().astype(np.float32)
        store[f"{int(yaw)}_instance"] = inst.instance_ids()
        meta["views"].append({"yaw": yaw, "classes": classes, "rows": rows, "tick_s": tick_s,
                              "load_s": load_s if k == 0 else None, "loaded": loaded})
        got["rgb"].save_to_disk(str(OUT / f"{args.tag}_{int(yaw)}_rgb.png"))
        sem.save_to_disk(str(OUT / f"{args.tag}_{int(yaw)}_semantic.png"))
        print(f"yaw {yaw:5.0f}: {len(rows)} instance rows, tick {tick_s:.1f} s" + (f", load {load_s:.1f} s {loaded}" if k == 0 else ""))
    np.savez_compressed(OUT / f"{args.tag}.npz", **store)
    (OUT / f"{args.tag}.json").write_text(json.dumps(meta, indent=1, default=str))
    print(f"wrote {OUT / (args.tag + '.npz')}")
    return 0


def diff(args) -> int:
    a, b = np.load(OUT / f"{args.a}.npz"), np.load(OUT / f"{args.b}.npz")
    ma, mb = json.loads((OUT / f"{args.a}.json").read_text()), json.loads((OUT / f"{args.b}.json").read_text())
    report: dict = {"a": args.a, "b": args.b, "views": []}
    for va, vb in zip(ma["views"], mb["views"]):
        y = int(va["yaw"])
        ca, cb = va["classes"], vb["classes"]
        sa, sb = a[f"{y}_semantic"], b[f"{y}_semantic"]

        def hist(sem, classes):
            n = sem.size
            vals, cnt = np.unique(sem, return_counts=True)
            return {classes.get(str(int(v)), classes.get(int(v), f"id{int(v)}")): round(float(c) / n, 4) for v, c in zip(vals, cnt)}
        ha, hb = hist(sa, ca), hist(sb, cb)
        da, db = a[f"{y}_depth"], b[f"{y}_depth"]
        both = (da < 900.0) & (db < 900.0)
        near = both & (da < 600.0)
        rgb_d = np.abs(a[f"{y}_rgb"].astype(np.float32) - b[f"{y}_rgb"].astype(np.float32)).mean()

        def rows_by_class(v):
            out: dict = {}
            for r in v["rows"]:
                out[r["class"]] = out.get(r["class"], 0) + 1
            return out
        ra, rb = rows_by_class(va), rows_by_class(vb)
        ia, ib = a[f"{y}_instance"], b[f"{y}_instance"]
        row = {"yaw": y, "hist_a": ha, "hist_b": hb, "only_a": sorted(set(ha) - set(hb)), "only_b": sorted(set(hb) - set(ha)),
               "class_agree_where_both_drawn": float((sa[both] == sb[both]).mean()) if both.any() else None,
               "depth_mad_m_near": float(np.abs(da[near] - db[near]).mean()) if near.any() else None,
               "depth_finite_a": float((da < 900).mean()), "depth_finite_b": float((db < 900).mean()), "rgb_mad": float(rgb_d),
               "instance_rows_a": ra, "instance_rows_b": rb,
               "instance_ids_nonzero_a": int(np.unique(ia[ia > 0]).size), "instance_ids_nonzero_b": int(np.unique(ib[ib > 0]).size),
               "instance_nonzero_px_a": float((ia > 0).mean()), "instance_nonzero_px_b": float((ib > 0).mean())}
        report["views"].append(row)
        print(f"--- yaw {y}")
        print(f"  classes only in {args.a}: {row['only_a']}; only in {args.b}: {row['only_b']}")
        print(f"  class agree {row['class_agree_where_both_drawn']}, depth |d| near {row['depth_mad_m_near']}, rgb |d| {row['rgb_mad']:.2f}/255")
        print(f"  instance rows {args.a}: {ra}")
        print(f"  instance rows {args.b}: {rb}")
        print(f"  distinct instance ids in the plane: {row['instance_ids_nonzero_a']} vs {row['instance_ids_nonzero_b']}")
    (OUT / "compare.json").write_text(json.dumps(report, indent=1, default=str))
    print(f"wrote {OUT / 'compare.json'}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture")
    c.add_argument("--port", type=int, required=True)
    c.add_argument("--tag", required=True)
    c.add_argument("--width", type=int, default=1280)
    c.add_argument("--height", type=int, default=720)
    c.add_argument("--load-timeout", type=float, default=600.0)
    d = sub.add_parser("diff")
    d.add_argument("--a", default="stream")
    d.add_argument("--b", default="static")
    args = ap.parse_args(argv)
    return capture(args) if args.cmd == "capture" else diff(args)


if __name__ == "__main__":
    sys.exit(main())
