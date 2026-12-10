#!/usr/bin/env python3
"""Pose-change regression for instance segmentation and labels (F1 of the 2026-12-08 conformance re-run).

The real core + headless Kit + the full scene, the Python API. Three capture groups at three poses (a few hundred
metres apart along the avenue: different frusta, so the cull flips hundreds of prims between consecutive captures),
each with API actors in view and label cameras, captured in the same tick, tick after tick. Every capture must keep
its labels:

  * every capture group delivers its instance / bounding-box frame on every measured tick (>= 12 captures);
  * each frame has a row for every API actor placed in front of its camera, and no row of another group's actors;
  * the instance plane is not empty and every row's pixel count equals its `area`;
  * `instance_unknown_px` (plane uids the renderer's uid table could not map) stays tiny;
  * the instance readout keeps the fast path: `read_ms_by.instance` p50 <= 5 ms (P1c: 0.8 ms) and the plane decode +
    labels block p50 <= 60 ms (P1c: 37 + 8 ms), with the uid-table rebuilds a small share of the captures;
  * the tick time of three groups at three poses (F2) stays under `--max-tick-s` (1.5 s) at p50;
  * a camera cut (group 1 and its actors jump 150 m across the avenue, into a region no camera drew) repairs the uid
    table at least once and keeps every row (`--cut-shift 0` skips it). `--expect-no-union` is the same run against a
    renderer started with `--no-cull-union`: the guard alone must keep every capture complete.

A cache that went stale when the frustum cull renumbered the instances used to deliver 0 rows and an all-zero plane for
the groups that followed a pose change, silently (matrix rows 20/21, `intersection_120_amsterdam.py`).

    cd /tmp
    ~/.local/bin/uv run --no-config --no-project --with numpy python \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_pose_change.py --port 2090

It starts the core and container `pc1` and stops both. `--attach` instead uses a core + renderer that already run on
`--port` (nothing is started or stopped; the session's instance annotator may already exist, the check does not need it
absent).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))
sys.path.insert(0, str(HERE.parent))

import spatialtwin  # noqa: E402
from valdrada_omni.check_m1 import (  # noqa: E402
    IMAGE, _container_log_tail, _container_status, _docker, _log_tail, _port_open, _start_renderer,
    _stop_process, _tail, _wait_kit_slot, log,
)

OUT = REPO / "out/spikes/pose_change"


class Collector:
    """The newest decoded frame of every listening sensor (network thread)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.latest: dict[int, dict] = {}

    def __call__(self, data) -> None:
        rec: dict = {"frame": int(data.frame), "sensor": int(data.sensor_id), "width": int(data.width),
                     "height": int(data.height)}
        if isinstance(data, spatialtwin.InstanceSegmentationImage):
            rec["ids"] = data.instance_ids()
            rec["labels"] = list(data.labels)
            rec["kind"] = "instance"
        elif isinstance(data, spatialtwin.BoundingBoxes):
            rec["labels"] = list(data.labels)
            rec["kind"] = "boxes"
        else:
            return
        with self.lock:
            self.latest[int(data.sensor_id)] = rec

    def pop(self, sid: int) -> dict | None:
        with self.lock:
            return self.latest.pop(int(sid), None)


def _percentile(values: list[float], q: float) -> float:
    return float(np.percentile(np.asarray(values, dtype=np.float64), q)) if values else float("nan")


def _ground(m, loc, fallback_z: float):
    wp = m.get_waypoint(loc, heading=None, max_distance=30.0)
    z = wp.transform.location.z if wp is not None else fallback_z
    return spatialtwin.Location(loc.x, loc.y, z)


from valdrada_omni import kit_dev  # noqa: E402
kit_dev.install(globals())   # VALDRADA_KIT_DEV=1: the renderer helpers talk to the persistent Kit; otherwise a no-op


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2090)
    ap.add_argument("--container", default="pc1")
    ap.add_argument("--attach", action="store_true", help="use the core + renderer already running on --port")
    ap.add_argument("--warmup", type=int, default=2, help="unmeasured ticks after the cameras exist")
    ap.add_argument("--ticks", type=int, default=12, help="measured ticks (3 capture groups, 5 label captures each: 3 "
                    "instance + 2 bounding-box cameras)")
    ap.add_argument("--spacing", type=float, default=200.0, help="metres between the three poses along the avenue")
    ap.add_argument("--max-unknown-share", type=float, default=0.01, help="instance_unknown_px / plane pixels")
    ap.add_argument("--max-read-p50-ms", type=float, default=5.0)
    ap.add_argument("--max-plane-p50-ms", type=float, default=60.0)
    ap.add_argument("--max-rebuild-share", type=float, default=0.34, help="captures that rebuilt the uid table / captures")
    ap.add_argument("--max-tick-s", type=float, default=1.5, help="p50 seconds of a tick with three groups at three poses "
                    "(steady state is ~0.9 s on an RTX 3090; the old one-camera cull needed 2.5 s)")
    ap.add_argument("--core-timeout", type=float, default=900.0)
    ap.add_argument("--renderer-timeout", type=float, default=3600.0)
    ap.add_argument("--load-timeout", type=float, default=300.0)
    ap.add_argument("--aa", choices=("off", "taa", "fxaa", "dlss", "dlaa"), default="off")
    ap.add_argument("--renderer-arg", action="append", default=[], help="extra kit_host argument (repeatable)")
    ap.add_argument("--cut-shift", type=float, default=150.0,
                    help="metres group 1 (cameras and actors) jumps across the avenue at --cut-tick, into a region no "
                         "camera drew before (0 = no cut)")
    ap.add_argument("--cut-tick", type=int, default=-1, help="measured tick of the cut (default: the middle one)")
    ap.add_argument("--expect-no-union", action="store_true",
                    help="the renderer runs with --no-cull-union (pass it with --renderer-arg, or start it yourself with "
                         "--attach): the tick-time and rebuild-share bars are dropped and the uid-table guard alone must "
                         "keep every capture complete")
    args = ap.parse_args(argv)

    OUT.mkdir(parents=True, exist_ok=True)
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    core = None
    api = None
    actors: list = []
    started = not args.attach
    renderer_log = OUT / "renderer.log"
    core_log = OUT / "core.log"
    if started:
        if _port_open("127.0.0.1", args.port):
            log(f"FATAL: something already listens on 127.0.0.1:{args.port}")
            return 2
        if IMAGE not in _docker("images", "--format", "{{.Repository}}:{{.Tag}}", check=False).splitlines():
            log(f"FATAL: docker image {IMAGE} not found")
            return 2
    try:
        if started:
            _wait_kit_slot(args.container)
            _start_renderer(args.container, args.port, renderer_log, None,
                            renderer_args=["--aa", args.aa] + list(args.renderer_arg))
            env = os.environ.copy()
            env.pop("DISPLAY", None)
            cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", "127.0.0.1",
                   "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
            log("core       : " + " ".join(cmd))
            core = subprocess.Popen(cmd, cwd=str(REPO), stdout=open(core_log, "w"), stderr=subprocess.STDOUT, env=env,
                                    start_new_session=True)
        deadline = time.monotonic() + args.core_timeout
        world = None
        while time.monotonic() < deadline:
            if core is not None and core.poll() is not None:
                log(f"FATAL: core exited (code {core.returncode}); log tail:\n{_tail(core_log)}")
                return 2
            try:
                api = spatialtwin.Client("127.0.0.1", args.port, timeout=3.0)
                api.set_timeout(900.0)
                world = api.get_world()
                break
            except (ConnectionError, TimeoutError, OSError, spatialtwin.SpatialTwinError):
                if api is not None:
                    api.close()
                    api = None
                time.sleep(1.0)
        if world is None:
            log("FATAL: core never became ready")
            return 2
        deadline = time.monotonic() + args.renderer_timeout
        t_wait = time.monotonic()
        last_print = 0.0
        info = None
        while time.monotonic() < deadline:
            if started:
                status = _container_status(args.container)
                if status not in ("running", "created", "restarting"):
                    log(f"FATAL: renderer container is '{status}'; log tail:\n{_container_log_tail(args.container)}")
                    return 2
            if core is not None and core.poll() is not None:
                log(f"FATAL: the core exited (code {core.returncode}) while the renderer was loading; log tail:\n{_tail(core_log)}")
                return 2
            try:
                for entry in api.get_server_info().get("renderer") or []:
                    if entry.get("renderer") == "omniverse":
                        info = entry
            except Exception:  # noqa: BLE001 - the core can be busy during load
                pass
            if info is not None:
                break
            if time.monotonic() - last_print >= 30.0:
                last_print = time.monotonic()
                log(f"waiting    : renderer hello ({time.monotonic() - t_wait:.0f} s); log: {_log_tail(renderer_log)}")
            time.sleep(2.0)
        check("renderer attached (render.hello)", info is not None, json.dumps(info) if info else "no omniverse renderer")
        if info is None:
            return 1
        check("hello announces instance and labels", {"instance", "labels"} <= set(info.get("outputs") or ()),
              ", ".join(info.get("outputs") or ()))

        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        world.set_ambient_traffic(vehicles=0, walkers=0)
        m = world.get_map()
        here = m.geolocation_to_location(40.80955, -73.95905)
        junction = m.get_junctions(center=here, radius=60)[0]
        arms = sorted(junction.arms, key=lambda arm: -arm.lanes)
        avenue = next((arm for arm in arms if arm.lanes >= 4), arms[0])
        north = avenue.heading if -90 < avenue.heading < 90 else ((avenue.heading + 180.0) % 360.0 - 180.0)
        u_ave = spatialtwin.Vector3D(math.cos(math.radians(north)), math.sin(math.radians(north)), 0.0)
        u_st = spatialtwin.Vector3D(-u_ave.y, u_ave.x, 0.0)
        base0 = junction.location - u_ave * 42.0
        world.get_spectator().set_transform(spatialtwin.Transform(
            spatialtwin.Location(base0.x, base0.y, base0.z + 18.0), spatialtwin.Rotation(pitch=-50.0, yaw=north)))
        loaded = world.wait_until_loaded(timeout=args.load_timeout)
        check("world.wait_until_loaded returned", bool(loaded.get("loaded")), json.dumps(loaded))

        lib = world.get_blueprint_library()
        collector = Collector()
        # (group, along the avenue from the first pose, fov, sensors, [(blueprint, forward, lateral)])
        spec = (
            (0, 0.0, 90.0, ("instance_segmentation", "rgb", "depth")),
            (1, args.spacing, 75.0, ("instance_segmentation", "bounding_boxes")),
            (2, -args.spacing, 60.0, ("bounding_boxes", "instance_segmentation")),
        )
        # Each group is built on a spawn point (free road: the map's own parked vehicles occupy the rest, and an API
        # actor spawned inside one is hidden by it): a taxi on the spawn point, a lincoln 7 m ahead, a walker 3.5 m ahead
        # and 3 m to the side. The camera is 18 m up and 10.4 m behind the midpoint at pitch -60: depressions 69, 52 and 60
        # degrees, inside the 36 degree vertical field of the narrowest group (fov 60: -78 to -42).
        placement = (("vehicle.taxi", 0.0, 0.0), ("vehicle.lincoln", 7.0, 0.0), ("walker.pedestrian.0050", 3.5, 3.0))
        groups: list[dict] = []
        for gid, along, fov, kinds in spec:
            base = base0 + u_ave * along
            points = m.get_spawn_points(center=base, radius=60.0, spacing=15.0)
            if not points:
                log(f"FATAL: no spawn point within 60 m of group {gid}'s pose")
                return 2
            sp = points[0]
            fx, fy = math.cos(math.radians(sp.rotation.yaw)), math.sin(math.radians(sp.rotation.yaw))
            lx, ly = -fy, fx
            z0 = sp.location.z
            pose = spatialtwin.Transform(
                spatialtwin.Location(sp.location.x + fx * (3.5 - 10.4), sp.location.y + fy * (3.5 - 10.4), z0 + 18.0),
                spatialtwin.Rotation(pitch=-60.0, yaw=sp.rotation.yaw))
            base = spatialtwin.Location(sp.location.x, sp.location.y, z0)
            ids = []
            gobjs = []
            for name, fwd, lat in placement:
                loc = spatialtwin.Location(sp.location.x + fx * fwd + lx * lat, sp.location.y + fy * fwd + ly * lat, z0)
                yaw = sp.rotation.yaw + (90.0 if name.startswith("walker") else 0.0)
                actor = world.try_spawn_actor(lib.find(name), spatialtwin.Transform(loc, spatialtwin.Rotation(yaw=yaw)))
                if actor is None:
                    log(f"FATAL: could not spawn {name} for group {gid}")
                    return 2
                actors.append(actor)
                gobjs.append(actor)
                ids.append(int(actor.id))
            sids: dict[str, int] = {}
            for kind in kinds:
                bp = lib.find("sensor.camera." + kind)
                bp.set_attribute("image_size_x", 1280)
                bp.set_attribute("image_size_y", 720)
                bp.set_attribute("fov", float(fov))
                if kind in ("instance_segmentation", "bounding_boxes"):
                    bp.set_attribute("min_pixels", 30)
                cam = world.spawn_actor(bp, pose)
                cam.listen(collector)
                actors.append(cam)
                gobjs.append(cam)
                sids[kind] = int(cam.id)
            groups.append({"id": gid, "actors": ids, "sensors": sids, "pose": (base.x, base.y, base.z), "objs": gobjs})
            log(f"group {gid}    : {len(ids)} actors {ids}, sensors {sids}, {along:+.0f} m along the avenue, fov {fov:g}")

        baseline = 0                       # uid-table rebuilds the session had made by the end of the warm-up
        for i in range(args.warmup):
            world.tick()
            for entry in ((world.last_tick or {}).get("timing") or {}).get("sensors") or ():
                if isinstance(entry, dict) and isinstance(entry.get("renderer"), dict):
                    baseline = max(baseline, int(entry["renderer"].get("instance_map_rebuilds") or 0))
        cut_tick = args.cut_tick if args.cut_tick >= 0 else args.ticks // 2
        captures: list[dict] = []
        tick_s: list[float] = []
        missing: list[str] = []
        for i in range(args.ticks):
            if i == cut_tick and args.cut_shift > 0:
                # a camera cut into a region no camera drew before: group 1's cameras and vehicles jump across the avenue.
                # Its walker stays: a 150 m set_transform of a walker is not rendered afterwards (found by this check, it
                # fails the same way with --no-cull-union, so it is not the cull), so the walker leaves the expected rows.
                shift = u_st * args.cut_shift
                walker_obj = groups[1]["objs"][2]
                for obj in groups[1]["objs"]:
                    if obj is walker_obj:
                        continue
                    t = obj.get_transform()
                    obj.set_transform(spatialtwin.Transform(
                        spatialtwin.Location(t.location.x + shift.x, t.location.y + shift.y, t.location.z), t.rotation))
                groups[1]["actors"] = groups[1]["actors"][:2]
                log(f"cut        : tick {i}: group 1's cameras and vehicles moved {args.cut_shift:.0f} m across the avenue")
            t0 = time.perf_counter()
            frame = world.tick()
            tick_s.append(time.perf_counter() - t0)
            blocks: dict[int, dict] = {}
            for entry in ((world.last_tick or {}).get("timing") or {}).get("sensors") or ():
                if isinstance(entry, dict) and isinstance(entry.get("renderer"), dict):
                    for sid in entry.get("sensors") or ():
                        blocks[int(sid)] = entry["renderer"]
            for g in groups:
                for kind in ("instance_segmentation", "bounding_boxes"):
                    sid = g["sensors"].get(kind)
                    if sid is None:
                        continue
                    rec = collector.pop(sid)
                    if rec is None or rec["frame"] != frame:
                        missing.append(f"tick {i} group {g['id']} {kind}")
                        continue
                    rows = rec["labels"]
                    own = [int(r.actor_id or 0) for r in rows if int(r.actor_id or 0)]
                    others = sorted({a for h in groups if h is not g for a in h["actors"]} & set(own))
                    absent = [a for a in g["actors"] if a not in own]
                    cap = {"tick": i, "frame": frame, "group": g["id"], "kind": kind, "rows": len(rows),
                           "own_rows": len(set(own) & set(g["actors"])), "absent": absent, "foreign": others}
                    if kind == "instance_segmentation":
                        ids = rec["ids"]
                        nonzero = int((ids > 0).sum())
                        bad_area = sum(1 for r in rows if int((ids == r.id).sum()) != r.area)
                        cap.update(plane_nonzero=nonzero, bad_area=bad_area, plane_px=int(ids.size))
                    blk = blocks.get(sid) or {}
                    cap.update(unknown_px=int(blk.get("instance_unknown_px") or 0), instance_px=blk.get("instance_px"),
                               read_instance_ms=(blk.get("read_ms_by") or {}).get("instance"),
                               plane_ms=(blk.get("instance_ms") or 0.0) + (blk.get("labels_ms") or 0.0),
                               rebuilds=blk.get("instance_map_rebuilds"), stale=bool(blk.get("instance_map_stale")),
                               step_ms=blk.get("step_ms"), warm_ms=blk.get("warm_ms"))
                    captures.append(cap)
            log(f"tick {i}      : {tick_s[-1]:.2f} s, frame {frame}")
        (OUT / "captures.json").write_text(json.dumps({"ticks_s": tick_s, "captures": captures}, indent=1))

        n = len(captures)
        check("every group delivered its label frame on every measured tick",
              not missing and n >= 12, f"{n} label captures over {args.ticks} ticks" +
              (f"; missing {missing[:6]}" if missing else ""))
        no_rows = [c for c in captures if c["absent"]]
        check("every capture has a row for each API actor in front of its camera", not no_rows and n > 0,
              f"{n - len(no_rows)} of {n} captures complete" +
              (f"; first gaps {[(c['tick'], c['group'], c['kind'], c['absent']) for c in no_rows[:4]]}" if no_rows else ""))
        foreign = [c for c in captures if c["foreign"]]
        check("no capture names another group's actors", not foreign,
              f"{len(foreign)} captures with foreign rows")
        planes = [c for c in captures if "plane_nonzero" in c]
        empty = [c for c in planes if c["plane_nonzero"] < 500]
        check("the instance plane is not empty", planes and not empty,
              f"{len(planes) - len(empty)} of {len(planes)} planes with >= 500 actor px; min "
              f"{min((c['plane_nonzero'] for c in planes), default=0)} px")
        check("every row's area equals its plane pixel count", planes and not any(c["bad_area"] for c in planes),
              f"{sum(c['bad_area'] for c in planes)} rows differ")
        unknown = [c for c in captures if c["unknown_px"] > args.max_unknown_share * c.get("plane_px", 921600)]
        check(f"instance_unknown_px <= {args.max_unknown_share:.1%} of the plane", not unknown,
              f"max {max((c['unknown_px'] for c in captures), default=0)} px" +
              (f"; over the bar in {[(c['tick'], c['group'], c['unknown_px']) for c in unknown[:4]]}" if unknown else ""))
        reads = [float(c["read_instance_ms"]) for c in captures if c["read_instance_ms"] is not None]
        plane = [float(c["plane_ms"]) for c in captures]
        check(f"instance readout p50 <= {args.max_read_p50_ms:g} ms (P1c 0.8 ms)"
              + (" (not a bar with --expect-no-union: every capture rebuilds the table)" if args.expect_no_union else ""),
              args.expect_no_union or (bool(reads) and _percentile(reads, 50) <= args.max_read_p50_ms),
              f"p50 {_percentile(reads, 50):.2f} ms, p95 {_percentile(reads, 95):.2f} ms over {len(reads)}")
        check(f"plane decode + labels p50 <= {args.max_plane_p50_ms:g} ms (P1c 37 + 8 ms)",
              bool(plane) and _percentile(plane, 50) <= args.max_plane_p50_ms,
              f"p50 {_percentile(plane, 50):.1f} ms, p95 {_percentile(plane, 95):.1f} ms")
        stale = sum(1 for c in captures if c["stale"])
        rebuilds = [c["rebuilds"] for c in captures if c["rebuilds"] is not None]
        grew = (rebuilds[-1] - baseline) if rebuilds else 0
        p50 = _percentile(tick_s, 50)
        if args.cut_shift > 0:
            cut_caps = [c for c in captures if c["tick"] in (cut_tick, cut_tick + 1)]
            repairs = [(c["tick"], c["group"]) for c in cut_caps if c["stale"]]
            check("the camera cut into a never-drawn region repaired the uid table at least once, rows complete",
                  len(repairs) >= 1 and not any(c["absent"] for c in cut_caps),
                  f"{len(repairs)} stale-table repairs in ticks {cut_tick}-{cut_tick + 1} {repairs[:4]}; "
                  f"{sum(1 for c in cut_caps if c['absent'])} incomplete captures there")
        if args.expect_no_union:
            check("--no-cull-union (the old one-camera cull): the guard alone keeps every capture complete",
                  stale >= 1 and not no_rows,
                  f"{stale} stale-table repairs, {len(no_rows)} incomplete captures; {grew} rebuilds over {n} captures, "
                  f"tick p50 {p50:.2f} s (not a bar here)")
        else:
            check(f"uid-table rebuilds since the end of the warm-up are at most {args.max_rebuild_share:.0%} of the captures",
                  n > 0 and grew <= args.max_rebuild_share * n,
                  f"{grew} rebuilds over {n} captures ({stale} of them stale-table repairs)")
            check(f"tick p50 <= {args.max_tick_s:g} s with three groups at three poses", p50 <= args.max_tick_s,
                  f"p50 {p50:.2f} s, max {max(tick_s):.2f} s, ticks {[round(t, 2) for t in tick_s]}")
    finally:
        for actor in reversed(actors):
            try:
                actor.destroy()
            except Exception:  # noqa: BLE001 - teardown must not mask a check failure
                pass
        if api is not None:
            try:
                api.close()
            except Exception:  # noqa: BLE001
                pass
        if started:
            _stop_process(core)
            try:
                _docker("rm", "-f", args.container, check=False)
            except Exception:  # noqa: BLE001
                pass
            log("cleanup    : core stopped, container removed")

    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"\n=== pose change: {passed}/{len(checks)} checks passed ===")
    for name, ok, detail in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    print(f"\noutput: {OUT}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
