#!/usr/bin/env python3
"""End to end, on Kit: the whole-city stream through the Python API (NOT RUN YET: it needs the GPU free).

    tools/usd/omniverse/spikes/run_stream_e2e.sh                   # behind /tmp/valdrada-kit.lock; starts and stops everything
    tools/usd/omniverse/spikes/run_stream_e2e.sh --no-launch       # against `run_omniverse.py --stream` already running

What it does, in order:

  1. `run_omniverse.py --stream --start-lat 40.7580 --start-lon -73.9855` starts the core at Times Square and the renderer
     on out/usd_full/scene_full.usda (no tile loaded at open), and waits until the renderer has attached;
  2. at each place (Times Square, Lower Manhattan 40.7075,-74.0113, Downtown Brooklyn 40.6928,-73.9903, St George, Staten
     Island 40.6437,-74.0736, Flushing, Queens 40.7590,-73.8300, Yankee Stadium, Bronx 40.8296,-73.9262, then the core's
     default start in Harlem): teleport the spectator 40 m up, `world.wait_until_loaded()` (the load time is recorded), then
     four views (yaw 0/90/180/270) each with an RGB, a semantic, an instance and a depth sensor at one pose; the building
     under the camera (or the nearest within 200 m) is looked up with `get_building_at` / `get_buildings`;
  3. asserts per place: the planes arrive for the same frame; in at least 2 of the 4 views the semantic plane is >= 15 % city
     (anything but sky/unlabelled) and the depth is finite on >= 30 % of the pixels; over the four views at least 3 % of the
     pixels are `building` and some are `road`; the RGB is not a flat colour;
  4. records per place: load time, first tick time, GPU memory (nvidia-smi), the renderer container's memory
     (`docker stats`), the core's RSS; writes the first view's RGB and semantic PNGs;
  5. stops what it started (`--keep` leaves it running).

Results: <out>/e2e.json and <out>/<place>_<yaw>_{rgb,semantic}.png; exit code 0 only when every assertion passed.
Needs only `spatialtwin` (PythonAPI) and numpy on the host: `uv run --with numpy python ...` (the wrapper does).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))

import numpy as np          # noqa: E402
import spatialtwin          # noqa: E402

PLACES = [("times", "Times Square", 40.7580, -73.9855),
          ("lower", "Lower Manhattan", 40.7075, -74.0113),
          ("dtbk", "Downtown Brooklyn", 40.6928, -73.9903),
          ("stgeorge", "St George, Staten Island", 40.6437, -74.0736),
          ("queens", "Flushing, Queens", 40.7590, -73.8300),
          ("bronx", "Yankee Stadium, Bronx", 40.8296, -73.9262),
          ("harlem", "Harlem (the core's default start)", 40.80955, -73.95905)]
YAWS = (0.0, 90.0, 180.0, 270.0)
NOT_CITY = {"sky", "unlabeled", "unlabelled"}
MIN_CITY_FRAC = 0.15        # of a view's pixels
MIN_CITY_VIEWS = 2          # of the 4 views (a waterfront view is mostly water and sky)
MIN_BUILDING_FRAC = 0.03    # over the four views
MIN_DEPTH_FINITE = 0.30
CONTAINER = "valdrada-omni-renderer"

FAILED: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)
    if not ok:
        FAILED.append(name)
    return ok


def sh(cmd, timeout=30.0) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def gpu_mib() -> float | None:
    out = sh(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"]).splitlines()
    try:
        return float(out[0])
    except (IndexError, ValueError):
        return None


def container_mem_gib() -> float | None:
    out = sh(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", CONTAINER], timeout=60)
    m = re.match(r"([\d.]+)\s*([KMGT]i?B)", out or "")
    if not m:
        return None
    scale = {"KB": 1e3, "KiB": 1024, "MB": 1e6, "MiB": 2**20, "GB": 1e9, "GiB": 2**30, "TB": 1e12, "TiB": 2**40}[m.group(2)]
    return float(m.group(1)) * scale / 2**30


def core_rss_mib(port: int) -> float | None:
    for pid in sh(["pgrep", "-f", f"serve.mjs --port {port}"]).split():
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
        except OSError:
            continue
    return None


def resident() -> dict:
    """The renderer's own view of what is in, from its last log lines: `stream: step N ...; in: <near> near <far> far` and
    `load: resident levels L ... compiling C`, plus buildings/uids of the last report."""
    out = sh(["docker", "logs", "--tail", "400", CONTAINER], timeout=60)
    row: dict = {}
    for m in re.finditer(r"in: (\d+) near (\d+) far", out):
        row["near"], row["far"] = int(m.group(1)), int(m.group(2))
    return row


def memory(port: int) -> dict:
    return {"gpu_mib": gpu_mib(), "renderer_gib": container_mem_gib(), "core_rss_mib": core_rss_mib(port), **resident()}


def road_pose(world, m, loc, height: float, pitch: float, timeout: float):
    """Wait for the tiles at `loc`, then a pose `height` m up on the nearest lane of the road graph, looking along it (pitch down).
    Returns (waypoint or None, load seconds, wait reply)."""
    spectator = world.get_spectator()
    spectator.set_transform(spatialtwin.Transform(spatialtwin.Location(loc.x, loc.y, loc.z + 40.0), spatialtwin.Rotation(pitch=-15.0)))
    t0 = time.time()
    reply = world.wait_until_loaded(timeout=timeout)
    load_s = time.time() - t0
    try:
        wp = m.get_waypoint(loc, max_distance=400.0)
    except Exception:                                    # noqa: BLE001 - no road near: the caller keeps the plain pose
        wp = None
    return wp, load_s, reply


def building_phase(world, m, loc) -> dict:
    """The building metadata of the place: the footprint holding the camera's (x, y) if any, else the nearest building within
    200 m and the footprint lookup of its own centroid (id round trip). The metadata is served by the core, not drawn by Kit."""
    row: dict = {}
    try:
        here = world.get_building_at(loc)
        row["under_camera"] = None if here is None else {"id": here.id, "name": here.name, "use": here.use, "address": here.address,
                                                         "floors": here.floors, "height": here.height, "bin": here.bin}
        near = world.get_buildings(near=loc, radius=200.0, limit=1)
        if near:
            b = near[0]
            again = world.get_building_at(b.location)
            row["nearest"] = {"id": b.id, "distance": b.distance, "use": b.use, "name": b.name, "address": b.address,
                              "floors": b.floors, "height": b.height, "bin": b.bin, "round_trip_id": None if again is None else again.id}
    except Exception as exc:                             # noqa: BLE001 - recorded as a failure by the caller
        row["error"] = repr(exc)
    return row


def launch(port: int, timeout: float, extra=()) -> float:
    """run_omniverse.py --stream with the core at Times Square; returns the seconds until the renderer is attached."""
    lat, lon = PLACES[0][2], PLACES[0][3]
    t0 = time.time()
    cmd = [sys.executable, str(REPO / "tools/usd/omniverse/run_omniverse.py"), "--stream", "--port", str(port),
           "--start-lat", str(lat), "--start-lon", str(lon), "--timeout", str(int(timeout))]
    # a Kit that was stopped hard leaves /dev/shm/sem.carbonite-sharedmemory behind and the launcher then refuses to start: the
    # wrapper holds the Kit lock, so when no Kit container or process is left the stale file is ours to delete
    if not sh(["docker", "ps", "-q", "--filter", "name=valdrada"]).strip() and not sh(["pgrep", "-f", "isaac/bin/python|kit_host\\.py|/kit/kit"]).strip():
        cmd.append("--clean-shm")
    if extra:
        cmd += ["--"] + list(extra)                       # kit_host.py flags (--no-actors, --stream-table-recycle ...)
    print("launch:", " ".join(cmd), flush=True)
    rc = subprocess.run(cmd).returncode
    if rc != 0:
        raise SystemExit(f"run_omniverse.py --stream exited {rc}: the stack did not come up")
    return time.time() - t0


def stop(port: int) -> None:
    subprocess.run([sys.executable, str(REPO / "tools/usd/omniverse/run_omniverse.py"), "--stop", "--port", str(port)])


def capture_views(world, lib, poses, width, height, tries=12):
    """RGB, semantic, instance and depth sensors at each pose (one sensor group each, ticked together); returns
    [({name: data}, tick seconds), ...] in pose order."""
    latest: dict[int, object] = {}
    groups = []
    for pose in poses:
        sensors = {}
        for name, bp_id in (("rgb", "sensor.camera.rgb"), ("semantic", "sensor.camera.semantic_segmentation"),
                            ("instance", "sensor.camera.instance_segmentation"), ("depth", "sensor.camera.depth")):
            bp = lib.find(bp_id)
            bp.set_attribute("image_size_x", width)
            bp.set_attribute("image_size_y", height)
            bp.set_attribute("fov", 75.0)
            s = world.spawn_actor(bp, pose)
            s.listen(lambda data: latest.__setitem__(int(data.sensor_id), data))
            sensors[name] = s
        groups.append(sensors)
    t0 = time.time()
    got = [{} for _ in groups]
    for _ in range(tries):
        frame = world.tick()
        got = [{n: latest.get(s.id) for n, s in sensors.items()} for sensors in groups]
        if all(d is not None and d.frame == frame for g in got for d in g.values()):
            break
    elapsed = time.time() - t0
    for sensors in groups:
        for s in sensors.values():
            s.stop()
            s.destroy()
    return [(g, elapsed) for g in got]


def capture_view(world, lib, pose, width, height, tries=12):
    """One pose: ({name: data}, tick seconds)."""
    return capture_views(world, lib, [pose], width, height, tries)[0]


def stats(got: dict, classes: dict) -> dict:
    """city/building/road shares of the semantic plane, finite-depth share and RGB spread of one view's planes."""
    sem, depth, rgb = got["semantic"].to_numpy(), got["depth"].to_numpy(), got["rgb"].to_numpy()
    names = np.array([classes.get(i, "?") for i in range(256)])[sem]
    return {"city_frac": float(np.mean(~np.isin(names, list(NOT_CITY)))), "building_frac": float(np.mean(names == "building")),
            "road_frac": float(np.mean(names == "road")), "car_px": int(np.sum(names == "car")),
            "depth_finite": float(np.mean(np.isfinite(depth) & (depth < 5000.0))), "rgb_std": float(rgb[..., :3].std()),
            "rgb_mean": float(rgb[..., :3].mean())}


def actor_phase(world, m, lib, wanted, args, out) -> dict:
    """A vehicle spawned through the API 12 m ahead of a low camera is drawn (cars in the semantic plane) at every place: the pools
    under /Sim work on the streamed stage (review finding 1)."""
    print("\n=== actors", flush=True)
    rows = {}
    vehicles = lib.filter("vehicle.*")
    if not vehicles:
        check("actors: the API has a vehicle blueprint", False)
        return rows
    for key, label, lat, lon in wanted:
        loc = m.geolocation_to_location(lat, lon, 0.0)
        try:
            ground = float(m.get_surface(loc).get("height", loc.z))
        except Exception:                                   # noqa: BLE001 - a place with no sim tile falls back to the geo height
            ground = loc.z
        wp, _l, _r = road_pose(world, m, loc, 3.0, -5.0, args.load_timeout)
        yaw = wp.transform.rotation.yaw if wp is not None else 0.0
        bx, by = (wp.transform.location.x, wp.transform.location.y) if wp is not None else (loc.x, loc.y)
        ground = wp.transform.location.z if wp is not None else ground      # the lane's own height (the surface query's can sit below the drawn ground)
        ahead = (bx + 12.0 * math.cos(math.radians(yaw)), by + 12.0 * math.sin(math.radians(yaw)))
        car = world.spawn_actor(vehicles[0], spatialtwin.Transform(spatialtwin.Location(ahead[0], ahead[1], ground + 0.4), spatialtwin.Rotation(yaw=yaw)))
        try:
            car.set_autopilot(True)
        except Exception:                                    # noqa: BLE001 - a parked pose is still a drawn, labelled vehicle
            pass
        pose = spatialtwin.Transform(spatialtwin.Location(bx, by, ground + 3.0), spatialtwin.Rotation(pitch=-5.0, yaw=yaw))
        world.get_spectator().set_transform(pose)
        got = capture_views(world, lib, [pose], args.width, args.height)[0][0]
        car.destroy()
        if not all(d is not None for d in got.values()):
            check(f"{label}: actor view complete", False)
            continue
        s = stats(got, {int(c["id"]): str(c["name"]) for c in got["semantic"].classes})
        got["rgb"].save_to_disk(str(out / f"{key}_actor_rgb.png"))
        rows[key] = s
        check(f"{label}: an API vehicle 12 m ahead is drawn (car pixels in the semantic plane)", s["car_px"] >= 150,
              f"{s['car_px']} px, buildings {s['building_frac']:.0%}")
    return rows


def two_camera_phase(world, m, spectator, lib, args, out) -> dict:
    """Spectator at Lower Manhattan, one sensor group there and a second one at Times Square in the same tick: both are city."""
    print("\n=== two cameras at once", flush=True)
    _k1, _l1, lat1, lon1 = PLACES[1]
    _k0, _l0, lat0, lon0 = PLACES[0]
    a = m.geolocation_to_location(lat1, lon1, 0.0)
    b = m.geolocation_to_location(lat0, lon0, 0.0)
    pa = spatialtwin.Transform(spatialtwin.Location(a.x, a.y, a.z + 40.0), spatialtwin.Rotation(pitch=-15.0, yaw=0.0))
    pb = spatialtwin.Transform(spatialtwin.Location(b.x, b.y, b.z + 40.0), spatialtwin.Rotation(pitch=-15.0, yaw=0.0))
    spectator.set_transform(pa)
    world.wait_until_loaded(timeout=args.load_timeout)
    t0 = time.time()
    (ga, _ta), (gb, _tb) = capture_views(world, lib, [pa, pb], args.width, args.height)
    row = {"tick_s": time.time() - t0}
    ok = all(d is not None for d in list(ga.values()) + list(gb.values()))
    check("two cameras 4 km apart in one tick: every plane of both groups arrived", ok, f"{row['tick_s']:.1f} s")
    if ok:
        classes = {int(c["id"]): str(c["name"]) for c in ga["semantic"].classes}
        for name, got in (("Lower Manhattan", ga), ("Times Square", gb)):
            s = stats(got, classes)
            row[name] = s
            check(f"two cameras: the {name} view is city (>= {MIN_CITY_FRAC:.0%} non-sky, finite depth >= {MIN_DEPTH_FINITE:.0%})",
                  s["city_frac"] >= MIN_CITY_FRAC and s["depth_finite"] >= MIN_DEPTH_FINITE,
                  f"{s['city_frac']:.0%} / {s['depth_finite']:.0%}")
        gb["rgb"].save_to_disk(str(out / "two_cameras_times_rgb.png"))
    row["memory"] = memory(args.port)
    return row


def night_phase(world, m, spectator, lib, place, args, out) -> dict:
    """Weather night at the first place: the tiles reload as their _night variant (wait_until_loaded waits for it), the frame
    changes and still shows the city; back to day."""
    print("\n=== night", flush=True)
    key, label, lat, lon = place
    loc = m.geolocation_to_location(lat, lon, 0.0)
    pose = spatialtwin.Transform(spatialtwin.Location(loc.x, loc.y, loc.z + 40.0), spatialtwin.Rotation(pitch=-15.0, yaw=0.0))
    spectator.set_transform(pose)
    world.wait_until_loaded(timeout=args.load_timeout)
    day, _t = capture_views(world, lib, [pose], args.width, args.height)[0]
    classes = {int(c["id"]): str(c["name"]) for c in day["semantic"].classes}
    world.set_weather(spatialtwin.WeatherParameters("night"))
    t0 = time.time()
    world.tick()
    loaded = world.wait_until_loaded(timeout=args.load_timeout)
    load_s = time.time() - t0
    night, _t = capture_views(world, lib, [pose], args.width, args.height)[0]
    row = {"load_s": load_s, "memory": memory(args.port)}
    ok = all(d is not None for d in list(day.values()) + list(night.values()))
    check(f"{label} night: wait_until_loaded returned loaded after the tiles' variant swap", bool(loaded.get("loaded")), f"{load_s:.1f} s")
    if ok:
        sd, sn = stats(day, classes), stats(night, classes)
        diff = float(np.abs(night["rgb"].to_numpy()[..., :3].astype(np.float32) - day["rgb"].to_numpy()[..., :3].astype(np.float32)).mean())
        row.update(day=sd, night=sn, frame_change=diff)
        night["rgb"].save_to_disk(str(out / f"{key}_night_rgb.png"))
        check(f"{label} night: the frame changed (mean |dRGB| {diff:.1f}/255 > 3) and is still city with buildings",
              diff > 3.0 and sn["city_frac"] >= MIN_CITY_FRAC and sn["building_frac"] >= MIN_BUILDING_FRAC,
              f"city {sn['city_frac']:.0%}, buildings {sn['building_frac']:.0%}, mean {sd['rgb_mean']:.0f} -> {sn['rgb_mean']:.0f}")
    else:
        check(f"{label} night: every plane arrived", False)
    world.set_weather(spatialtwin.WeatherParameters("day"))
    world.tick()
    world.wait_until_loaded(timeout=args.load_timeout)
    return row


def judge(place: str, views: list[dict]) -> dict:
    city_views = sum(1 for v in views if v["city_frac"] >= MIN_CITY_FRAC and v["depth_finite"] >= MIN_DEPTH_FINITE)
    building = float(np.mean([v["building_frac"] for v in views]))
    road = max(v["road_frac"] for v in views)
    flat = all(v["rgb_std"] < 5.0 for v in views)
    check(f"{place}: every view's four planes arrived for the same frame", all(v["complete"] for v in views),
          f"{sum(v['complete'] for v in views)}/{len(views)}")
    check(f"{place}: >= {MIN_CITY_VIEWS} of {len(views)} views are city (>= {MIN_CITY_FRAC:.0%} non-sky semantic pixels, finite depth)",
          city_views >= MIN_CITY_VIEWS, ", ".join(f"{v['yaw']:.0f}: {v['city_frac']:.0%}/{v['depth_finite']:.0%}" for v in views))
    check(f"{place}: building labels in the semantic plane (mean {building:.1%} >= {MIN_BUILDING_FRAC:.0%}) and roads ({road:.1%})",
          building >= MIN_BUILDING_FRAC and road > 0.0)
    check(f"{place}: the RGB is not a flat colour", not flat, ", ".join(f"{v['rgb_std']:.0f}" for v in views))
    return {"city_views": city_views, "building_frac": building, "road_frac": road}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2000)
    ap.add_argument("--no-launch", action="store_true", help="the stack (run_omniverse.py --stream) is already running")
    ap.add_argument("--keep", action="store_true", help="leave what this script started running")
    ap.add_argument("--places", default=",".join(p[0] for p in PLACES), help="comma list of " + ", ".join(p[0] for p in PLACES))
    ap.add_argument("--laps", type=int, default=1, help="visit the places this many times round (the second lap is where memory must be flat)")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--load-timeout", type=float, default=300.0, help="world.wait_until_loaded timeout per place")
    ap.add_argument("--launch-timeout", type=float, default=3600.0)
    ap.add_argument("--out", default=str(REPO / "out" / "spikes" / "stream" / "e2e"))
    ap.add_argument("--renderer-arg", action="append", default=[], help="a kit_host.py flag for the renderer this script starts (repeat)")
    ap.add_argument("--no-actors", action="store_true", help="skip the vehicle-in-view check at each place")
    ap.add_argument("--no-night", action="store_true", help="skip the night phase (weather night at the first place and back)")
    ap.add_argument("--no-two-cameras", action="store_true", help="skip the two-camera phase")
    args = ap.parse_args(argv)
    wanted = [p for p in PLACES if p[0] in {x.strip() for x in args.places.split(",")}]
    wanted = [(k if lap == 0 else f"{k}#{lap + 1}", label, lat, lon) for lap in range(max(1, args.laps)) for k, label, lat, lon in wanted]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"places": {}, "launch_s": None, "memory_cold": None}
    launched = False
    try:
        if not args.no_launch:
            report["launch_s"] = launch(args.port, args.launch_timeout, args.renderer_arg)
            launched = True
        client = spatialtwin.Client(args.host, args.port, timeout=30.0)
        client.set_timeout(900.0)
        client.wait_for_renderer(timeout=900.0, progress=print)
        world = client.get_world()
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        info = client.get_server_info().get("renderer") or []
        check("the attached renderer is the Omniverse one", any(r.get("renderer") == "omniverse" for r in info), repr(info))
        report["memory_cold"] = memory(args.port)
        print("memory at attach:", report["memory_cold"], flush=True)
        m = world.get_map()
        spectator = world.get_spectator()
        lib = world.get_blueprint_library()
        classes: dict[int, str] = {}
        for key, label, lat, lon in wanted:
            print(f"\n=== {label} ({lat}, {lon})", flush=True)
            loc = m.geolocation_to_location(lat, lon, 0.0)
            t_move = time.time()
            views = []
            wp, load_s, loaded = road_pose(world, m, loc, 25.0, -20.0, args.load_timeout)
            check(f"{label}: wait_until_loaded returned loaded", bool(loaded.get("loaded")), f"{loaded} in {load_s:.1f} s")
            base = wp.transform if wp is not None else None
            px, py, pz = (base.location.x, base.location.y, base.location.z) if base else (loc.x, loc.y, loc.z)
            yaw0 = base.rotation.yaw if base else 0.0
            road = getattr(wp, "road_name", None) if wp is not None else None
            print(f"  pose: {'lane of ' + str(road) if wp else 'no road within 400 m, plain pose'} at ({px:.0f}, {py:.0f}), yaw {yaw0:.0f}", flush=True)
            for k, dyaw in enumerate(YAWS):
                yaw = (yaw0 + dyaw) % 360.0
                pose = spatialtwin.Transform(spatialtwin.Location(px, py, pz + 25.0), spatialtwin.Rotation(pitch=-20.0, yaw=yaw))
                spectator.set_transform(pose)
                got, tick_s = capture_view(world, lib, pose, args.width, args.height)
                complete = all(d is not None for d in got.values())
                v = {"yaw": dyaw, "complete": complete, "tick_s": tick_s, "city_frac": 0.0, "building_frac": 0.0,
                     "road_frac": 0.0, "depth_finite": 0.0, "rgb_std": 0.0}
                if complete:
                    sem, depth, rgb = got["semantic"].to_numpy(), got["depth"].to_numpy(), got["rgb"].to_numpy()
                    classes = classes or {int(c["id"]): str(c["name"]) for c in got["semantic"].classes}
                    names = np.array([classes.get(i, "?") for i in range(256)])[sem]
                    v["city_frac"] = float(np.mean(~np.isin(names, list(NOT_CITY))))
                    v["building_frac"] = float(np.mean(names == "building"))
                    v["road_frac"] = float(np.mean(names == "road"))
                    v["depth_finite"] = float(np.mean(np.isfinite(depth) & (depth < 5000.0)))
                    v["rgb_std"] = float(rgb[..., :3].std())
                    v["ped_px"] = int(np.sum(names == "pedestrian"))
                    v["ped_rows"] = sum(1 for o in got["instance"].labels if o.class_name == "pedestrian")
                    got["rgb"].save_to_disk(str(out / f"{key}_{int(dyaw)}_rgb.png"))
                    got["semantic"].save_to_disk(str(out / f"{key}_{int(dyaw)}_semantic.png"))
                views.append(v)
            result = judge(label, views)
            ped_px, ped_rows = sum(v.get("ped_px", 0) for v in views), sum(v.get("ped_rows", 0) for v in views)
            check(f"{label}: pedestrians drawn and labelled (semantic pixels, instance rows over the four views)", ped_px > 0 and ped_rows > 0,
                  f"{ped_px} px, {ped_rows} rows")
            bld = building_phase(world, m, spatialtwin.Location(loc.x, loc.y, 0.0))
            ident = bld.get("under_camera") or bld.get("nearest")
            check(f"{label}: building metadata resolves (get_building_at / nearest within 200 m, centroid round trip)",
                  bool(ident) and "error" not in bld and (bld.get("under_camera") is not None
                                                         or bld.get("nearest", {}).get("round_trip_id") == bld.get("nearest", {}).get("id")),
                  json.dumps(ident, default=str)[:200] if ident else bld.get("error", "no building within 200 m"))
            mem = memory(args.port)
            report["places"][key] = {"label": label, "load_s": load_s, "first_tick_s": views[0]["tick_s"],
                                     "total_s": time.time() - t_move, "views": views, "memory": mem, "building": bld,
                                     "loaded_reply": loaded, **result}
            print(f"{label}: load {load_s:.1f} s, first tick {views[0]['tick_s']:.1f} s; memory {mem}", flush=True)
        classes = classes or {}
        if wanted and not args.no_actors:
            report["actors"] = actor_phase(world, m, lib, wanted, args, out)
        if wanted and not args.no_two_cameras:
            report["two_cameras"] = two_camera_phase(world, m, spectator, lib, args, out)
        if wanted and not args.no_night:
            report["night"] = night_phase(world, m, spectator, lib, wanted[0], args, out)
        report["failed"] = FAILED
    finally:
        (out / "e2e.json").write_text(json.dumps(report, indent=1, default=str))
        print(f"\nresults -> {out / 'e2e.json'}")
        if launched and not args.keep:
            stop(args.port)
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "all assertions passed"))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
