#!/usr/bin/env python3
"""Six views of W 120th St & Amsterdam Ave through the Valdrada Python API — an ordinary user script.

This file is the whole API surface of the showcase: it imports `spatialtwin` (the CARLA-modelled client in
PythonAPI/), connects to a running core, asks for rgb / semantic / depth cameras, moves them to six poses, ticks the
world, and writes PNGs plus one JSON per view. Nothing here knows that an Omniverse Kit process is the renderer: the
same script runs against the three.js or Unreal backends unchanged. `showcase.py` starts the core and the renderer
container, runs this file as a subprocess, and builds the HTML page from its manifest; the page shows this source
verbatim.

    cd /tmp
    ~/.local/bin/uv run --no-config --no-project --with numpy python \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/showcase_client.py \\
        --port 2012 --out /media/ubuntu_data/self-project/valdrada/out/showcase

Views (all at the junction, synchronous mode, 0.05 s steps):
  1. street level on Amsterdam 45 m south of the light, looking north through the traffic;
  2. pedestrian height on the sidewalk, four API walkers walking toward the camera plus the ambient crowd;
  3. 25 m above and 35 m south-west of the junction, oblique onto the intersection;
  4. across the intersection from a corner to the opposite corner;
  5. 9 m behind a spawned `vehicle.taxi2` on autopilot, after 20 ticks of driving;
  6. 55 m above the junction, looking down (aerial / roofs).

Outputs, in --out: rgb_N.png, sem_N.png (colourised from semantic_classes.json), overlay_N.png (50 % rgb + semantic),
depth_N.png (white = near … black = far/sky), view_N.json (pose, fov, frame, timings, class histogram) and
manifest.json (settings, classes, all views, totals).
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))          # as PythonAPI/examples/quickstart.py does

import spatialtwin  # noqa: E402
from spatialtwin.png import write_png  # noqa: E402
from spatialtwin.util import project_point  # noqa: E402

LAT, LON = 40.80955, -73.95905                        # W 120th St & Amsterdam Ave
GROUND_MAX = 200.0                                    # depth display clip (metres): white 0 m … black 200 m


def log(msg: str) -> None:
    print(f"[showcase] {msg}", flush=True)


def wrap(angle: float) -> float:
    return (angle + 180.0) % 360.0 - 180.0


def unit(yaw_deg: float) -> spatialtwin.Vector3D:
    return spatialtwin.Vector3D(math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg)), 0.0)


def look_rotation(cam: spatialtwin.Location, target: spatialtwin.Location) -> spatialtwin.Rotation:
    dx, dy, dz = target.x - cam.x, target.y - cam.y, target.z - cam.z
    return spatialtwin.Rotation(pitch=math.degrees(math.atan2(dz, math.hypot(dx, dy))),
                             yaw=math.degrees(math.atan2(dy, dx)))


def look_at(cam: spatialtwin.Location, target: spatialtwin.Location) -> spatialtwin.Transform:
    return spatialtwin.Transform(cam, look_rotation(cam, target))


class Collector:
    """Sensor callbacks: decode the newest frame of each sensor and keep it for the tick."""

    def __init__(self) -> None:
        import threading
        self.lock = threading.Lock()
        self.latest: dict[int, tuple] = {}
        self.count = 0
        self.depth_max = 1000.0

    def __call__(self, data) -> None:
        if isinstance(data, spatialtwin.DepthImage):
            plane = np.frombuffer(data.raw_data, dtype="<f4").reshape(data.height, data.width).copy()
            self.depth_max = float(getattr(data, "depth_max", 1000.0))
        elif isinstance(data, spatialtwin.SemanticSegmentationImage):
            plane = np.frombuffer(data.raw_data, dtype=np.uint8).reshape(data.height, data.width).copy()
        elif isinstance(data, spatialtwin.Image):
            plane = np.frombuffer(data.raw_data, dtype=np.uint8).reshape(data.height, data.width, 4).copy()
        else:
            return
        with self.lock:
            self.latest[int(data.sensor_id)] = (int(data.frame), plane, data.transform, float(data.fov),
                                                int(data.width), int(data.height))
            self.count += 1

    def frame(self, sid: int):
        with self.lock:
            return self.latest.get(sid)


def _pct(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


def _pose_error(requested: spatialtwin.Transform, actual: spatialtwin.Transform) -> tuple[float, float]:
    dl = requested.location - actual.location
    dyaw = abs(wrap(requested.rotation.yaw - actual.rotation.yaw))
    return float(math.sqrt(dl.x * dl.x + dl.y * dl.y + dl.z * dl.z)), float(dyaw)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2012)
    ap.add_argument("--out", default=str(REPO / "out/showcase"))
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--fov", type=float, default=70.0)
    ap.add_argument("--vehicles", type=int, default=60, help="ambient vehicles (world.set_ambient_traffic)")
    ap.add_argument("--walkers", type=int, default=120, help="ambient walkers (world.set_ambient_traffic)")
    ap.add_argument("--warmup", type=int, default=4, help="ticks after loading, before the first view")
    ap.add_argument("--between", type=int, default=10, help="ticks between views (traffic keeps moving)")
    ap.add_argument("--taxi-ticks", type=int, default=40, help="ticks the spawned taxi drives before its view")
    ap.add_argument("--load-timeout", type=float, default=300.0)
    ap.add_argument("--api-walkers", type=int, default=4, help="API walkers on the sidewalk, walking to the camera")
    args = ap.parse_args(argv)

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    classes = json.loads((REPO / "tools/usd/omniverse/semantic_classes.json").read_text())
    name_by_id = {int(c["id"]): str(c["name"]) for c in classes}
    lut = np.full((256, 3), 255, dtype=np.uint8)
    lut[:] = (255, 0, 255)                                  # class id missing from the table (should not appear)
    for c in classes:
        lut[int(c["id"])] = c["rgb"]

    W, H = args.width, args.height
    started = time.time()
    client = spatialtwin.Client(args.host, args.port, timeout=30.0)
    client.set_timeout(900.0)
    world = client.get_world()
    server_info = client.get_server_info()
    original = world.get_settings()
    world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
    ambient = world.set_ambient_traffic(vehicles=args.vehicles, walkers=args.walkers)
    log(f"connected  : frame {server_info.get('frame')} at {args.host}:{args.port}; ambient {ambient}")

    m = world.get_map()
    here = m.geolocation_to_location(LAT, LON)
    junction = m.get_junctions(center=here, radius=60)[0]
    arms = sorted(junction.arms, key=lambda arm: -arm.lanes)
    avenue = next((arm for arm in arms if arm.lanes >= 4), arms[0])
    north = avenue.heading if -90 < avenue.heading < 90 else wrap(avenue.heading + 180.0)
    u_ave = unit(north)                                    # along the avenue, northbound
    u_st = spatialtwin.Vector3D(-u_ave.y, u_ave.x, 0.0)       # across it
    J = junction.location
    log(f"junction   : {junction}; Amsterdam northbound heading {north:.1f} deg; at ({J.x:.1f}, {J.y:.1f}, {J.z:.1f})")

    def at(base: spatialtwin.Location, du: float, ds: float, dz: float) -> spatialtwin.Location:
        return spatialtwin.Location(base.x + u_ave.x * du + u_st.x * ds,
                                 base.y + u_ave.y * du + u_st.y * ds,
                                 base.z + dz)

    def surface(loc: spatialtwin.Location) -> str:
        try:
            return str(m.get_surface(loc).get("kind", "?"))
        except Exception:                                  # noqa: BLE001 - diagnostics only
            return "?"

    def ground_height(loc: spatialtwin.Location) -> float:
        try:
            height = m.get_surface(loc).get("height")
            return float(height) if height is not None else float(J.z)
        except Exception:                                  # noqa: BLE001 - diagnostics only
            return float(J.z)

    def eye_at(du: float, ds: float, height: float) -> spatialtwin.Location:
        """A point `height` m above the simulated surface `du` along the avenue and `ds` across it."""
        flat = at(J, du, ds, 0.0)
        return spatialtwin.Location(flat.x, flat.y, ground_height(flat) + height)

    lib = world.get_blueprint_library()
    cam_blueprints = {}
    for type_id, key in (("sensor.camera.rgb", "rgb"),
                         ("sensor.camera.semantic_segmentation", "semantic"),
                         ("sensor.camera.depth", "depth")):
        bp = lib.find(type_id)
        bp.set_attribute("image_size_x", W)
        bp.set_attribute("image_size_y", H)
        bp.set_attribute("fov", args.fov)
        cam_blueprints[key] = bp

    # ---- the six poses (5 recomputes itself from the taxi each tick)
    # The avenue's west sidewalk band is ds -10..-4 m here (the simulation's surface query); ds 0 is the centre line.
    street_cam = eye_at(-45.0, 0.0, 2.2)
    poses: list[dict] = []
    poses.append({"name": "Street level, Amsterdam northbound",
                  "description": "2.2 m above the centre line 45 m south of the light, looking north through the "
                                 "queued and moving traffic on both carriageways.",
                  "pose": look_at(street_cam, eye_at(-8.0, 0.0, 1.6))})

    sidewalk_cam = eye_at(-28.0, -7.0, 1.65)
    poses.append({"name": "Sidewalk, pedestrian height",
                  "description": "1.65 m on the west sidewalk, looking along it toward the junction; four API "
                                 "walkers walk toward the camera and the ambient crowd crosses the frame.",
                  "pose": look_at(sidewalk_cam, eye_at(-14.0, -7.0, 1.5))})

    oblique_cam = eye_at(-30.0, 0.0, 25.0)
    poses.append({"name": "25 m oblique",
                  "description": "25 m above Amsterdam's centre line 30 m south of the light, looking down the "
                                 "avenue onto the intersection and the traffic on both streets.",
                  "pose": look_at(oblique_cam, eye_at(0.0, 0.0, 1.0))})

    corner_cam = eye_at(-13.0, 16.0, 1.8)
    poses.append({"name": "Across the intersection",
                  "description": "1.8 m on one corner, looking diagonally across to the opposite corner.",
                  "pose": look_at(corner_cam, eye_at(13.0, -16.0, 1.5))})

    poses.append({"name": "Behind the spawned taxi",
                  "description": "9 m behind a spawned vehicle.taxi2 on autopilot, 3.4 m up, looking over its roof "
                                 "after it has driven for a few ticks.",
                  "pose": None, "chase": True})

    roof_cam = eye_at(-18.0, -12.0, 55.0)
    poses.append({"name": "Aerial / roofs",
                 "description": "55 m above a corner, looking down on the junction, the four blocks of roofs and "
                                "the traffic between them.",
                 "pose": look_at(roof_cam, eye_at(0.0, 0.0, 0.0))})

    for i, view in enumerate(poses, 1):
        cam_loc = view["pose"].location if view["pose"] is not None else street_cam
        view["index"] = i
        view["ground"] = surface(spatialtwin.Location(cam_loc.x, cam_loc.y, 0.0))

    collector = Collector()
    sensors: dict[str, object] = {}
    for key, bp in cam_blueprints.items():
        sensor = world.spawn_actor(bp, poses[0]["pose"])
        sensor.listen(collector)
        sensors[key] = sensor
    rgb_sid, sem_sid, dep_sid = sensors["rgb"].id, sensors["semantic"].id, sensors["depth"].id

    # ---- four API walkers on that sidewalk, walking toward the sidewalk camera
    walker_bps = [b for b in lib.filter("walker.pedestrian.*") if b.get_attribute("age") == "adult"]
    if not walker_bps:
        walker_bps = list(lib.filter("walker.pedestrian.*"))
    api_walkers: list[dict] = []
    for k in range(args.api_walkers):
        flat = at(J, -20.0 + 5.0 + 2.5 * k, -7.0 + ((k % 2) * 2.4 - 1.2), 0.0)
        spawn_at = spatialtwin.Location(flat.x, flat.y, ground_height(flat))
        bp = walker_bps[(k * 7) % len(walker_bps)]
        walker = world.try_spawn_actor(bp, spatialtwin.Transform(spawn_at, spatialtwin.Rotation(yaw=north + 180.0)))
        if walker is None:
            log(f"walker     : could not spawn at {spawn_at}; continuing with {len(api_walkers)}")
            continue
        entry = {"id": walker.id, "blueprint": bp.id, "spawn": spawn_at.to_dict(), "ai": None, "destination": None}
        try:
            ai = world.spawn_actor(lib.find("controller.ai.walker"), spatialtwin.Transform(), attach_to=walker)
            ai.start()
            ai.set_max_speed(1.0 + 0.15 * (k % 3))
            dest_flat = at(J, -28.0 + (k % 2) * 2.0, -7.0, 0.0)
            dest = spatialtwin.Location(dest_flat.x, dest_flat.y, ground_height(dest_flat))
            path = ai.go_to_location(dest)
            entry.update({"ai": ai.id, "destination": dest.to_dict(), "path_points": len(path)})
        except spatialtwin.SpatialTwinError as exc:
            entry["ai_error"] = str(exc)
        api_walkers.append(entry)
        log(f"walker     : {bp.id} id {walker.id} at ({spawn_at.x:.1f}, {spawn_at.y:.1f}) -> camera")

    loaded = world.wait_until_loaded(timeout=args.load_timeout)
    log(f"loaded     : {json.dumps(loaded)}")

    def sensor_frames(frame: int):
        rgb, sem, dep = collector.frame(rgb_sid), collector.frame(sem_sid), collector.frame(dep_sid)
        if rgb is None or sem is None or dep is None:
            return None
        if not (rgb[0] == sem[0] == dep[0] == frame):
            return None
        return rgb, sem, dep

    warm_ms: list[float] = []
    for i in range(args.warmup):
        t0 = time.perf_counter()
        frame = world.tick()
        warm_ms.append((time.perf_counter() - t0) * 1000.0)
        log(f"warmup     : #{i + 1}/{args.warmup} frame {frame} {warm_ms[-1]:.0f} ms")

    views_json: list[dict] = []
    all_tick_ms: list[float] = []

    def capture(index: int, spec: dict, settle: int = 1) -> dict:
        t_view0 = time.perf_counter()
        poses_set: list[dict] = []

        def set_pose() -> float:
            t0 = time.perf_counter()
            pose = spec["pose"]
            if spec.get("chase"):
                tf = taxi.get_transform()
                fwd = tf.rotation.get_forward_vector()
                loc = spatialtwin.Location(tf.location.x - fwd.x * 9.0, tf.location.y - fwd.y * 9.0,
                                        tf.location.z + 3.4)
                pose = look_at(loc, spatialtwin.Location(tf.location.x, tf.location.y, tf.location.z + 1.1))
            poses_set.append({"location": pose.location.to_dict(), "rotation": pose.rotation.to_dict()})
            for sensor in sensors.values():
                sensor.set_transform(pose)
            return (time.perf_counter() - t0) * 1000.0

        pose_ms = set_pose()
        settle_ms: list[float] = []
        for _ in range(settle):
            t0 = time.perf_counter()
            world.tick()
            settle_ms.append((time.perf_counter() - t0) * 1000.0)
        if spec.get("chase"):
            set_pose()                                     # keep the camera exactly behind the moving taxi

        frames = None
        capture_ms = float("nan")
        frame = -1
        for attempt in range(3):
            t0 = time.perf_counter()
            frame = world.tick()
            capture_ms = (time.perf_counter() - t0) * 1000.0
            all_tick_ms.append(capture_ms)
            frames = sensor_frames(frame)
            if frames is not None:
                break
            log(f"view {index}   : no complete sensor set at frame {frame} (attempt {attempt + 1}); ticking")
        if frames is None:
            raise RuntimeError(f"view {index}: the three sensor planes did not arrive for one frame")
        rgb, sem, dep = frames
        _, rgb_plane, rgb_tf, fov, w, h = rgb
        _, sem_plane, _, _, _, _ = sem
        _, dep_plane, dep_tf, _, _, _ = dep
        depth_max = collector.depth_max
        tick_reply = dict(getattr(world, "last_tick", {}) or {})

        rgb_img = np.ascontiguousarray(rgb_plane[:, :, :3])
        sem_rgb = lut[np.clip(sem_plane, 0, 255)]
        overlay = (0.5 * rgb_img.astype(np.float32) + 0.5 * sem_rgb.astype(np.float32))
        overlay = np.clip(overlay, 0, 255).astype(np.uint8)

        finite = dep_plane[np.isfinite(dep_plane) & (dep_plane > 0) & (dep_plane < depth_max * 0.9)]
        if finite.size:
            lo = float(np.percentile(finite, 2.0))
            hi = float(min(np.percentile(finite, 95.0), GROUND_MAX))
        else:
            lo, hi = 0.0, GROUND_MAX
        if hi <= lo:
            hi = lo + 1.0
        norm = np.clip((dep_plane - lo) / (hi - lo), 0.0, 1.0)
        depth_gray = np.clip((1.0 - norm) * 255.0, 0, 255).astype(np.uint8)   # near white, far/sky black

        write_png(str(out / f"rgb_{index}.png"), w, h, rgb_img.tobytes(), 3)
        write_png(str(out / f"sem_{index}.png"), w, h, sem_rgb.tobytes(), 3)
        write_png(str(out / f"overlay_{index}.png"), w, h, overlay.tobytes(), 3)
        write_png(str(out / f"depth_{index}.png"), w, h, depth_gray.tobytes(), 1)

        counts = np.bincount(sem_plane.reshape(-1), minlength=256)
        total_px = int(sem_plane.size)
        histogram = []
        for cid in np.nonzero(counts)[0]:
            cid = int(cid)
            histogram.append({"id": cid, "name": name_by_id.get(cid, f"class_{cid}"),
                              "rgb": [int(v) for v in lut[cid]],
                              "count": int(counts[cid]), "percent": 100.0 * float(counts[cid]) / total_px})
        histogram.sort(key=lambda row: -row["count"])
        by_name = {row["name"]: row["percent"] for row in histogram}
        vehicle_pct = sum(by_name.get(n, 0.0) for n in ("car", "bus", "truck", "bicycle"))
        ped_pct = by_name.get("pedestrian", 0.0)
        luma = float(rgb_img.mean())
        unlabeled_pct = by_name.get("unlabeled", 0.0)
        range_ = float(finite.max() - finite.min()) if finite.size else float("nan")

        actual = rgb_tf
        pos_err, yaw_err = _pose_error(spatialtwin.Transform.from_dict(poses_set[-1]), actual)

        taxi_info = None
        if spec.get("chase") and taxi is not None:
            tf = taxi.get_transform()
            centre = spatialtwin.Location(tf.location.x, tf.location.y, tf.location.z + 1.0)
            proj = project_point(centre, actual, w, h, fov)
            u = v = None
            sem_id = None
            if proj is not None and 0 <= proj[0] < w and 0 <= proj[1] < h:
                u, v = int(round(proj[0])), int(round(proj[1]))
                sem_id = int(sem_plane[min(h - 1, v), min(w - 1, u)])
            taxi_info = {"id": taxi.id, "speed_mps": float(taxi.get_speed()),
                         "location": tf.location.to_dict(), "yaw": float(tf.rotation.yaw),
                         "distance_m": float(math.hypot(tf.location.x - actual.location.x,
                                                        tf.location.y - actual.location.y)),
                         "projected_uv": None if u is None else [u, v],
                         "sem_class_id": sem_id,
                         "sem_class_name": None if sem_id is None else name_by_id.get(sem_id, f"class_{sem_id}")}

        checks = {
            "frames": True,
            "pose_honoured": bool(pos_err <= 0.05 and yaw_err <= 0.5),
            "rgb_not_black": bool(luma >= 8.0),
            "semantic_has_classes": bool(100.0 - unlabeled_pct >= 20.0),
            "depth_finite": bool(finite.size >= 0.5 * total_px),
        }
        if index == 1:
            checks["traffic_visible"] = bool(vehicle_pct >= 0.3)
        if index == 2:
            checks["walkers_visible"] = bool(ped_pct >= 0.05)
        if spec.get("chase"):
            checks["taxi_spawned"] = taxi is not None
            checks["taxi_on_car_pixel"] = bool(taxi_info and taxi_info.get("sem_class_name") == "car")
            checks["taxi_moving"] = bool(taxi_info and taxi_info["speed_mps"] > 1.0)

        rec = {
            "index": index, "name": spec["name"], "description": spec["description"],
            "image": {"width": w, "height": h, "fov": fov},
            "camera": {"requested": poses_set[-1], "actual": rgb_tf.to_dict(),
                       "location_error_m": pos_err, "yaw_error_deg": yaw_err},
            "ground_under_pose": spec.get("ground"),
            "frame": int(frame), "timestamp": float(tick_reply.get("timestamp", 0.0)),
            "ticks": {"settle": settle, "between": 0, "capture": 1},
            "timings_ms": {"set_pose": pose_ms, "settle": settle_ms, "capture_tick": capture_ms,
                           "view_wall": (time.perf_counter() - t_view0) * 1000.0},
            "tick_timing": tick_reply.get("timing"),
            "image_stats": {"rgb_mean": luma, "rgb_p99": float(np.percentile(rgb_img, 99)),
                            "semantic_unlabeled_pct": unlabeled_pct, "vehicle_pct": vehicle_pct,
                            "pedestrian_pct": ped_pct, "classes_present": len(histogram)},
            "depth": {"min_m": float(finite.min()) if finite.size else None,
                      "p50_m": float(np.percentile(finite, 50.0)) if finite.size else None,
                      "p95_m": float(np.percentile(finite, 95.0)) if finite.size else None,
                      "max_m": float(finite.max()) if finite.size else None,
                      "range_m": range_ if finite.size else None,
                      "finite_pct": 100.0 * float(finite.size) / total_px,
                      "display_lo_m": lo, "display_hi_m": hi,
                      "note": "png: white = near, black = far or sky (>= depth_max)"},
            "histogram": histogram,
            "taxi": taxi_info,
            "checks": checks,
        }
        (out / f"view_{index}.json").write_text(json.dumps(rec, indent=2) + "\n")
        bad = [k for k, v in checks.items() if not v]
        log(f"view {index}   : {spec['name']} frame {frame} {capture_ms:.0f} ms "
            f"(pose {pose_ms:.1f} ms, settle {settle_ms}) luma {luma:.1f} ped {ped_pct:.2f}% "
            f"veh {vehicle_pct:.2f}% unlabelled {unlabeled_pct:.1f}%"
            + (f"  WARN {bad}" if bad else ""))
        return rec

    taxi = None
    try:
        for i, spec in enumerate(poses, 1):
            if spec.get("chase"):
                bp = lib.find("vehicle.taxi2")
                for dist in (55.0, 65.0, 45.0, 75.0, 85.0):
                    wp = m.get_waypoint(at(J, -dist, 0.0, 0.0), heading=north)
                    if wp is None:
                        continue
                    taxi = world.try_spawn_actor(bp, wp.transform)
                    if taxi is not None:
                        break
                if taxi is None:
                    raise RuntimeError("could not spawn vehicle.taxi2 on the Amsterdam approach")
                log(f"taxi       : id {taxi.id} spawned; autopilot straight, {args.taxi_ticks} ticks")
                taxi.set_autopilot(True, route=["straight"])
                pre_ms: list[float] = []
                for _ in range(args.taxi_ticks):
                    t0 = time.perf_counter()
                    world.tick()
                    pre_ms.append((time.perf_counter() - t0) * 1000.0)
                spec["taxi_pre_roll_ms"] = pre_ms
                tf = taxi.get_transform()
                spec["taxi_start"] = tf.to_dict()
                spec["ground"] = surface(spatialtwin.Location(tf.location.x, tf.location.y, 0.0))
                all_tick_ms.extend(pre_ms)
            rec = capture(i, spec)
            if spec.get("chase"):
                rec["taxi"]["pre_roll_ms"] = spec.get("taxi_pre_roll_ms")
                rec["timings_ms"]["taxi_pre_roll"] = spec.get("taxi_pre_roll_ms")
            views_json.append(rec)
            if i < len(poses):
                between_ms = []
                for _ in range(args.between):
                    t0 = time.perf_counter()
                    world.tick()
                    between_ms.append((time.perf_counter() - t0) * 1000.0)
                    all_tick_ms.append(between_ms[-1])
                rec["ticks"]["between"] = args.between
                rec["timings_ms"]["between"] = between_ms
            (out / f"view_{i}.json").write_text(json.dumps(rec, indent=2) + "\n")

        renderer = [e for e in (client.get_server_info().get("renderer") or [])
                    if e.get("renderer") == "omniverse"]
        manifest = {
            "title": "W 120th St & Amsterdam Ave through the Valdrada Python API, drawn by Omniverse Kit",
            "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "host": args.host, "port": args.port,
            "location": {"lat": LAT, "lon": LON},
            "settings": {"synchronous_mode": True, "fixed_delta_seconds": 0.05,
                         "previous": {"synchronous_mode": original.synchronous_mode,
                                      "fixed_delta_seconds": original.fixed_delta_seconds}},
            "ambient": ambient,
            "api_walkers": api_walkers,
            "server_info": server_info,
            "renderer": renderer,
            "image": {"width": W, "height": H, "fov": args.fov},
            "classes": classes,
            "views": views_json,
            "warmup": {"ticks": len(warm_ms), "ms": warm_ms},
            "totals": {"wall_s": time.time() - started, "ticks": len(all_tick_ms),
                       "tick_p50_ms": _pct(all_tick_ms, 50), "tick_p95_ms": _pct(all_tick_ms, 95),
                       "tick_max_ms": max(all_tick_ms) if all_tick_ms else None},
        }
        (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

        failed = [(v["index"], k) for v in views_json for k, ok in v["checks"].items() if not ok]
        log(f"done       : {len(views_json)} views, {len(all_tick_ms)} ticks, wall "
            f"{manifest['totals']['wall_s']:.1f} s, tick p50 {manifest['totals']['tick_p50_ms']:.0f} / p95 "
            f"{manifest['totals']['tick_p95_ms']:.0f} ms")
        if failed:
            log(f"WARNING    : failed checks {failed}")
            return 2
        return 0
    finally:
        for sensor in sensors.values():
            try:
                sensor.stop()
                sensor.destroy()
            except Exception:                              # noqa: BLE001 - cleanup only
                pass
        if taxi is not None:
            try:
                taxi.destroy()
            except Exception:                              # noqa: BLE001
                pass
        try:
            client.close()
        except Exception:                                  # noqa: BLE001
            pass


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
