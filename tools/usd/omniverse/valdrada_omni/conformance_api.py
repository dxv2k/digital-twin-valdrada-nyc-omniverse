#!/usr/bin/env python3
"""Exercise the Annex A.2 API surfaces (and the M3 / API-semantics rows) once against a running core + Omniverse renderer.

Prints one line per surface:

    PASS | FAIL | UNSUPPORTED(expected)   <surface>   <detail>

``UNSUPPORTED(expected)`` is used for exactly two decided gaps: amodal fields on a default host (the hello says
``amodal: false``; ``kit_host.py --amodal-cuboid`` opts in) and rain (parsed, not drawn by the M3 decision). Everything
else must PASS: the instance and bounding-box surfaces must deliver a plane and rows, the four presets must change the
image, the exposure attributes must act, ``render_mode="pathtrace"`` / ``samples_per_pixel`` must reach the renderer and
change the frame, captures up to 8192 x 8192 (above 4096 a side they are tiled) must deliver without breaking the
renderer, and labels must survive a camera pose change between captures.

Evidence (PNGs, take JSON, timing JSON, ``matrix.json``) goes to ``--out``. ``--no-renderer-port`` points at a second
core with NO renderer for the ``needs_renderer`` row. ``conformance_sizes.py`` is the ``image_size`` ladder (run last).

    python conformance_api.py [--host 127.0.0.1] [--port 2050] [--no-renderer-port 2051] [--out DIR]
"""
import argparse
import json
import math
import os
import queue
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "PythonAPI"))

import spatialtwin  # noqa: E402
from spatialtwin import Location, Rotation, Transform, Vector3D, VehicleControl, WalkerControl  # noqa: E402

LAT, LON = 40.80955, -73.95905          # W 120th St & Amsterdam Ave
UPTOWN = 61.0

RESULTS = []


def unit(yaw_deg):
    return Location(math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg)), 0)


def code_of(exc):
    c = getattr(exc, "code", "") or ""
    return f"[{c}] " if c else ""


def record(surface, status, detail, seconds):
    RESULTS.append((surface, status, detail, seconds))
    print(f"{status:22s} {surface:42s} {detail} ({seconds:.2f} s)", flush=True)


def exercise(surface, fn):
    t0 = time.time()
    try:
        status, detail = fn()
    except Exception as exc:                                  # noqa: BLE001 - the matrix wants the text
        status, detail = "FAIL", f"{type(exc).__name__}: {code_of(exc)}{exc}"
    record(surface, status, detail, time.time() - t0)


def drain(q):
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


def timing_errors(world):
    sensors = ((world.last_tick or {}).get("timing") or {}).get("sensors") or []
    return [row for row in sensors if isinstance(row, dict) and row.get("error")]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2050)
    ap.add_argument("--out", default=os.path.join(REPO, "out", "spikes", "conformance2", "matrix"),
                    help="evidence directory (PNGs, take JSON, matrix.json)")
    ap.add_argument("--no-renderer-port", type=int, default=0,
                    help="port of a second core with NO renderer attached (needs_renderer rows); 0 skips them")
    ap.add_argument("--settle", type=int, default=30, help="ticks after a preset or exposure change before sampling")
    ap.add_argument("--no-large", action="store_true",
                    help="skip the large-capture row (4000x2200 and 8192x8192 tiled): for a GPU shared with other work")
    ap.add_argument("--hello-out", default="", help="write the renderer's hello row to this JSON file")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    client = spatialtwin.Client(a.host, a.port)
    client.set_timeout(300.0)
    world = client.get_world()
    info = client.get_server_info()
    settings0 = world.get_settings()
    weather0 = world.get_weather()
    m = world.get_map()
    here = m.geolocation_to_location(LAT, LON)
    junction = m.get_junctions(center=here, radius=60)[0]
    lib = world.get_blueprint_library()

    def bp_of(blueprint_id):
        """A fresh blueprint: BlueprintLibrary.find returns the library's own object, so set_attribute on it leaks into
        every later find of the same id (found by this run: a -1 EV exposure_compensation stuck to later cameras)."""
        return world.get_blueprint_library().find(blueprint_id)
    spawned = []
    sensors = []

    aerial = Transform(junction.location + Location(-18, -18, 24), Rotation(pitch=-28, yaw=45))

    # ---------------------------------------------------------------- Client
    def client_surface():
        renderers = info.get("renderer") or []
        names = [(r.get("renderer"), r.get("outputs")) for r in renderers]
        versions = (client.get_client_version(), client.get_server_version())
        detail = (f"core {versions[1]}, client {versions[0]}, resolution {info.get('resolution')}, "
                  f"renderers {names}")
        omni = next((r for r in renderers if r.get("renderer") == "omniverse"), None)
        if omni is None:
            return "FAIL", detail + " (no omniverse renderer attached)"
        outputs = set(omni.get("outputs") or [])
        need = {"rgb", "depth", "semantic", "instance", "labels"}
        if not need <= outputs:
            return "FAIL", detail + f" (missing outputs {sorted(need - outputs)}, got {sorted(outputs)})"
        return "PASS", detail
    exercise("Client", client_surface)

    # ---------------------------------------------------------------- settings
    def settings_surface():
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        s = world.get_settings()
        detail = f"synchronous={s.synchronous_mode} dt={s.fixed_delta_seconds}"
        return ("PASS" if s.synchronous_mode and abs(s.fixed_delta_seconds - 0.05) < 1e-9 else "FAIL"), detail
    exercise("World settings (apply/get)", settings_surface)
    original = world.get_settings()
    ambient0 = world.get_ambient_traffic()

    # ---------------------------------------------------------------- Map
    def map_surface():
        spawn_points = m.get_spawn_points(center=junction.location, radius=90, spacing=25)
        sp = spawn_points[0]
        wp = m.get_waypoint(sp.location, heading=sp.rotation.yaw)
        surface = m.get_surface(junction.location)
        up, east = unit(UPTOWN), unit(UPTOWN - 90)
        length, route = m.plan_walk_route(junction.location - up * 45 - east * 12.5,
                                          junction.location + up * 30 - east * 12.5)
        detail = (f"junctions={junction.id} arms={len(junction.arms)}, spawn_points={len(spawn_points)}, "
                  f"waypoint road={wp.road_id} lane={wp.lane_id}, surface={surface.get('kind')} "
                  f"h={surface.get('height'):.2f}, walk_route={length:.1f} m/{len(route)} pts")
        ok = len(junction.arms) >= 3 and spawn_points and wp is not None and route and \
            isinstance(surface.get("height"), (int, float))
        return ("PASS" if ok else "FAIL"), detail
    exercise("Map queries", map_surface)

    # ---------------------------------------------------------------- wait_until_loaded
    def loaded_surface():
        world.get_spectator().set_transform(Transform(here + Location(-40, -40, 35),
                                                      Rotation(pitch=-30, yaw=45)))
        loaded = world.wait_until_loaded()
        detail = f"returns {loaded!r}"
        return ("PASS" if isinstance(loaded, dict) else "FAIL"), detail
    exercise("wait_until_loaded", loaded_surface)

    # ---------------------------------------------------------------- tick + snapshot
    def tick_surface():
        f0 = world.get_snapshot().frame
        f1 = world.tick()
        detail = f"snapshot frame {f0} -> tick returned {f1}"
        return ("PASS" if f1 == f0 + 1 else "FAIL"), detail
    exercise("World.tick", tick_surface)

    def snapshot_surface():
        snap = world.get_snapshot()
        detail = f"frame={snap.frame} t={snap.timestamp:.2f} actors={len(snap)}"
        return ("PASS" if snap.frame > 0 and snap.timestamp > 0 else "FAIL"), detail
    exercise("get_snapshot", snapshot_surface)

    # ---------------------------------------------------------------- spawn_actor / Actor
    def spawn_surface():
        sp = m.get_spawn_points(center=junction.location, radius=90, spacing=25)[0]
        actor = world.spawn_actor(bp_of("vehicle.taxi2"), sp)
        spawned.append(actor)
        tr = actor.get_transform()
        vel = actor.get_velocity()
        box = actor.bounding_box
        moved = Transform(Location(tr.location.x, tr.location.y, tr.location.z + 0.01), tr.rotation)
        actor.set_transform(moved)
        back = actor.get_transform()
        detail = (f"id={actor.id} alive={actor.is_alive} at ({tr.location.x:.1f},{tr.location.y:.1f},"
                  f"{tr.location.z:.1f}) bbox={box} velocity={vel}, set_transform -> "
                  f"z={back.location.z:.2f}")
        return ("PASS" if actor.id and actor.is_alive else "FAIL"), detail
    exercise("spawn_actor / Actor", spawn_surface)

    # ---------------------------------------------------------------- apply_control
    def control_surface():
        world.set_ambient_traffic(vehicles=0, walkers=0)     # a clear lane: the renderer is the subject, not traffic
        sp = m.get_spawn_points(center=junction.location, radius=90, spacing=25)[1]
        bp = bp_of("vehicle.taxi2")
        bp.set_attribute("role_name", "hero")
        car = world.spawn_actor(bp, sp)
        spawned.append(car)
        for _ in range(24):
            car.apply_control(VehicleControl(throttle=0.7, steer=0.0))
            world.tick()
        speed = car.get_speed()
        ctl = car.get_control()
        detail = f"speed after 24 ticks {speed:.2f} m/s, get_control throttle={ctl.throttle:.2f}"
        return ("PASS" if speed > 0.5 and ctl.throttle > 0 else "FAIL"), detail
    exercise("Vehicle.apply_control", control_surface)

    # ---------------------------------------------------------------- set_autopilot
    def autopilot_surface():
        sp = m.get_spawn_points(center=junction.location, radius=90, spacing=25)[2]
        car = world.spawn_actor(bp_of("vehicle.suv"), sp)
        spawned.append(car)
        start = car.get_location()
        car.set_autopilot(True)
        for _ in range(200):
            world.tick()
        end = car.get_location()
        d = start.distance_2d(end)
        detail = f"displacement after 200 ticks {d:.2f} m, speed {car.get_speed():.2f} m/s"
        return ("PASS" if d > 0.5 else "FAIL"), detail
    exercise("Vehicle.set_autopilot", autopilot_surface)

    # ---------------------------------------------------------------- Walker.apply_control
    def walker_surface():
        bp = bp_of("walker.pedestrian.0003")
        start = junction.location + Location(14, 12, 0)
        walker = world.spawn_actor(bp, Transform(start, Rotation(yaw=180)))
        spawned.append(walker)
        p0 = walker.get_location()
        for _ in range(24):
            walker.apply_control(WalkerControl(direction=Vector3D(-1.0, 0.0, 0.0), speed=1.4))
            world.tick()
        p1 = walker.get_location()
        d = p0.distance_2d(p1)
        detail = f"walker moved {d:.2f} m in 24 ticks, type={walker.type_id}"
        return ("PASS" if d > 0.3 else "FAIL"), detail
    exercise("Walker.apply_control", walker_surface)

    # ---------------------------------------------------------------- WalkerAIController
    def walker_ai_surface():
        bp = bp_of("walker.pedestrian.0011")
        walker = world.spawn_actor(bp, Transform(junction.location + Location(14, -12, 0)))
        ai = world.spawn_actor(bp_of("controller.ai.walker"), Transform(), attach_to=walker)
        spawned.extend([ai, walker])
        ai.start()
        route = ai.go_to_location(junction.location + Location(-14, 12, 0))
        for _ in range(20):
            world.tick()
        state = ai.get_state()
        detail = f"route {len(route)} points, state after 20 ticks {state!r}"
        return ("PASS" if len(route) > 1 and state in ("walking", "arrived", "idle") else "FAIL"), detail
    exercise("WalkerAIController", walker_ai_surface)

    # ---------------------------------------------------------------- camera helpers
    def camera(kind, fov, transform=aerial, **attrs):
        bp = bp_of("sensor.camera." + kind)
        bp.set_attribute("fov", fov)
        for k, v in attrs.items():
            bp.set_attribute(k, v)
        cam = world.spawn_actor(bp, transform)
        sensors.append(cam)
        q = queue.Queue()
        cam.listen(q.put)
        return cam, q

    def collect(q, want, ticks):
        got = drain(q)
        for _ in range(ticks):
            if len(got) >= want:
                break
            world.tick()
            got.extend(drain(q))
        return got

    def probe_pose(actor):
        """A camera 9 m behind and 4 m above a parked actor, looking along its heading."""
        tr = actor.get_transform()
        yaw = math.radians(tr.rotation.yaw)
        eye = tr.location + Location(-9.0 * math.cos(yaw), -9.0 * math.sin(yaw), 4.0)
        return Transform(eye, Rotation(pitch=-15, yaw=tr.rotation.yaw))

    # ---------------------------------------------------------------- rgb
    def rgb_surface():
        cam, q = camera("rgb", 75)
        images = collect(q, 1, 40)
        if not images:
            return "FAIL", "no rgb frame in 40 ticks" + (f"; timing {timing_errors(world)}" if timing_errors(world) else "")
        im = images[0]
        n = len(im.raw_data)
        detail = f"{im.width}x{im.height}, fov {im.fov}, frame {im.frame}, {n} bytes"
        ok = im.width == 1280 and im.height == 720 and n == 1280 * 720 * 4 and abs(im.fov - 75) < 1e-6
        return ("PASS" if ok else "FAIL"), detail
    exercise("sensor.camera.rgb", rgb_surface)

    # ---------------------------------------------------------------- depth
    def depth_surface():
        cam, q = camera("depth", 75)            # same pose/fov as rgb: one capture group serves both
        images = collect(q, 1, 40)
        if not images:
            return "FAIL", "no depth frame in 40 ticks"
        d = images[0]
        arr = d.to_numpy()
        finite = arr[arr < d.depth_max]
        detail = (f"{d.width}x{d.height}, depth_max {d.depth_max:.1f} m, min/median "
                  f"{float(finite.min()) if finite.size else float('nan'):.2f}/"
                  f"{float(finite.mean()) if finite.size else float('nan'):.2f} m, sky "
                  f"{100.0 * float((arr >= d.depth_max).mean()):.1f} %")
        ok = d.width == 1280 and d.height == 720 and d.depth_max > 0 and finite.size > 0
        return ("PASS" if ok else "FAIL"), detail
    exercise("sensor.camera.depth", depth_surface)

    # ---------------------------------------------------------------- semantic + image_size + sensor_tick
    def semantic_surface():
        cam, q = camera("semantic_segmentation", 70, image_size_x=640, image_size_y=360,
                        sensor_tick=0.2)
        images = collect(q, 3, 12)
        if not images:
            return "FAIL", "no semantic frame in 12 ticks"
        sem = images[0]
        ids = sem.to_numpy()
        classes = world.get_semantic_classes()
        detail = (f"{sem.width}x{sem.height}, fov {sem.fov}, {len(images)} frames in 12 ticks "
                  f"(sensor_tick 0.2 -> 4 ticks), ids {int(ids.min())}..{int(ids.max())}, "
                  f"{len(classes)} semantic classes")
        ok = (sem.width == 640 and sem.height == 360 and len(sem.raw_data) == 640 * 360
              and abs(sem.fov - 70) < 1e-6 and 1 <= len(images) <= 5
              and int(ids.max()) < len(classes) and len(classes) >= 37)
        return ("PASS" if ok else "FAIL"), detail
    exercise("sensor.camera.semantic_segmentation (+image_size, sensor_tick)", semantic_surface)

    # ---------------------------------------------------------------- instance and labels (served since M2 part 1)
    def covers(outer, inner):
        x, y, w, h = outer
        ix, iy, iw, ih = inner
        return x <= ix and y <= iy and x + w >= ix + iw and y + h >= iy + ih

    def clear_cameras():
        """Destroy every camera the earlier rows left listening: a label row measures its own capture group."""
        for s in reversed(sensors):
            try:
                s.destroy()
            except Exception:                                  # noqa: BLE001
                pass
        sensors.clear()

    def instance_surface():
        """The instance plane and its rows must arrive together; at least 95 % of nonzero pixels
        belong to a row (the rest is code 0 background), and each row's area is its pixel count."""
        parked = spawned[0]                       # the spawn surface's taxi, never moved afterwards
        clear_cameras()
        cam, q = camera("instance_segmentation", 60, transform=probe_pose(parked))
        images = collect(q, 1, 40)
        if not images:
            return "FAIL", "no instance frame in 40 ticks" + (
                f"; timing {timing_errors(world)}" if timing_errors(world) else "")
        im = images[0]
        ids = im.instance_ids()
        nonzero = int((ids > 0).sum())
        matched = sum(int((ids == row.id).sum()) for row in im.labels)
        wrong_area = [row.id for row in im.labels if int((ids == row.id).sum()) != row.area]
        actor_rows = [row for row in im.labels if row.actor_id == parked.id]
        share = 100.0 * matched / nonzero if nonzero else 0.0
        detail = (f"{im.width}x{im.height}, {len(im.labels)} rows, {nonzero} nonzero px, "
                  f"{share:.2f} % in rows, actor {parked.id} rows {len(actor_rows)}, "
                  f"wrong-area {len(wrong_area)}")
        ok = (im.width == 1280 and im.height == 720 and len(im.raw_data) == 1280 * 720 * 4
              and nonzero > 0 and bool(im.labels) and bool(actor_rows) and not wrong_area
              and matched >= 0.95 * nonzero)
        return ("PASS" if ok else "FAIL"), detail
    exercise("sensor.camera.instance_segmentation", instance_surface)

    def boxes_surface():
        """sensor.camera.bounding_boxes delivers the labels block (no blob) with the camera block,
        classes and rows, including the parked probe actor."""
        parked = spawned[0]
        clear_cameras()
        cam, q = camera("bounding_boxes", 62, transform=probe_pose(parked))
        images = collect(q, 1, 40)
        if not images:
            return "FAIL", "no bounding_boxes frame in 40 ticks" + (
                f"; timing {timing_errors(world)}" if timing_errors(world) else "")
        b = images[0]
        camera_keys = ("pos", "quat", "yaw", "pitch", "roll", "fov_y_deg", "aspect", "near", "far", "K", "lonlat")
        missing = [key for key in camera_keys if key not in b.camera]
        actor_rows = [row for row in b.labels if row.actor_id == parked.id]
        detail = (f"{len(b.labels)} rows, actor {parked.id} rows {len(actor_rows)}, "
                  f"camera missing {missing or 'none'}, {len(b.classes)} classes")
        ok = (bool(b.labels) and bool(actor_rows) and not missing and len(b.classes) >= 37
              and all(len(row.bbox) == 4 and row.area > 0 for row in b.labels))
        return ("PASS" if ok else "FAIL"), detail
    exercise("sensor.camera.bounding_boxes", boxes_surface)

    def amodal_surface():
        """Amodal is off by default (no fields); --amodal-cuboid on the host adds them. The only
        UNSUPPORTED path left: amodal fields on a default host."""
        parked = spawned[0]
        clear_cameras()
        cam, q = camera("bounding_boxes", 62, transform=probe_pose(parked), amodal=4)
        images = collect(q, 1, 40)
        if not images:
            return "FAIL", "no bounding_boxes frame in 40 ticks" + (
                f"; timing {timing_errors(world)}" if timing_errors(world) else "")
        b = images[0]
        with_amodal = [row for row in b.labels if row.amodal_bbox]
        if not b.labels:
            return "FAIL", "amodal probe delivered no rows"
        if not with_amodal:
            return "UNSUPPORTED(expected)", (
                f"amodal off on this host (hello amodal:false, the documented default): "
                f"{len(b.labels)} visible rows, no amodal fields; --amodal-cuboid opts in")
        bad = [row.id for row in with_amodal if not covers(row.amodal_bbox, row.bbox)]
        detail = f"{len(with_amodal)}/{len(b.labels)} rows with amodal, not covering visible {bad or 'none'}"
        return ("PASS" if not bad else "FAIL"), detail
    exercise("sensor.camera.bounding_boxes (amodal)", amodal_surface)

    # ---------------------------------------------------------------- weather (API state)
    def weather_surface():
        world.set_weather(spatialtwin.WeatherParameters.Night)
        night = world.get_weather()
        world.set_weather(weather0)
        back = world.get_weather()
        detail = f"night -> {night!r}, restored -> {back!r}"
        return ("PASS" if night.time_of_day == "night" and back.time_of_day == weather0.time_of_day else "FAIL"), detail
    exercise("set_weather (API state round trip)", weather_surface)

    # the matrix rows above leave their cameras listening; every later row measures one group at a time
    for s in reversed(sensors):
        try:
            s.destroy()
        except Exception:                                      # noqa: BLE001
            pass
    sensors.clear()

    # ================================================================ M3 and API semantics (conformance2 additions)
    def luma8(rgba):
        """Unreal's meter luma (54R+183G+19B)>>8 over every pixel: what the exposure controller medians."""
        px = rgba[..., :3].astype(np.int32)
        return (54 * px[..., 0] + 183 * px[..., 1] + 19 * px[..., 2]) >> 8

    def lin_luma(rgba):
        """Mean linear-light luma of an 8-bit sRGB frame (sRGB decode), 0..1."""
        v = rgba[..., :3].astype(np.float64) / 255.0
        lin = np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
        return float((0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]).mean())

    def shot(kind, transform, ticks, fov=75, keep=3, **attrs):
        """Spawn one camera, tick `ticks` times, return the last `keep` frames and the renderer timing rows seen on the
        last tick; the camera is destroyed afterwards (every call is a fresh capture group: warm metering, new product)."""
        bp = bp_of("sensor.camera." + kind)
        bp.set_attribute("fov", fov)
        for k, v in attrs.items():
            bp.set_attribute(k, v)
        cam = world.spawn_actor(bp, transform)
        q = queue.Queue()
        cam.listen(q.put)
        frames = []
        timing = None
        try:
            for _ in range(ticks):
                world.tick()
                frames.extend(drain(q))
                timing = ((world.last_tick or {}).get("timing") or {}).get("sensors")
        finally:
            cam.destroy()
        return frames[-keep:], timing

    def renderer_block(timing):
        for row in timing or []:
            if isinstance(row, dict) and isinstance(row.get("renderer"), dict):
                return row["renderer"]
        return {}

    def save_rgb(im, name):
        path = os.path.join(a.out, name)
        im.save_to_disk(path)
        return path

    # ---- instance decode, ObjectLabel fields, depth_max
    def decode_surface():
        clear_cameras()
        parked = spawned[0]
        frames, _ = shot("instance_segmentation", probe_pose(parked), 3, fov=60)
        if not frames:
            return "FAIL", "no frame"
        im = frames[-1]
        raw = np.frombuffer(bytes(im.raw_data), dtype=np.uint8).reshape(im.height, im.width, 4)
        code = raw[..., 0].astype(np.int64) | (raw[..., 1].astype(np.int64) << 8) | (raw[..., 2].astype(np.int64) << 16)
        ids = (code * 5029001) % (1 << 24)
        ids_api = im.instance_ids()
        same = bool(np.array_equal(ids, ids_api))
        row_ids = {r.id for r in im.labels}
        in_plane = row_ids <= set(int(x) for x in np.unique(ids))
        enc = (np.array([r.id for r in im.labels], dtype=np.int64) * 3635641) % (1 << 24)
        enc_ok = bool(np.isin(enc, np.unique(code)).all())
        row = next((r for r in im.labels if r.actor_id == parked.id), None)
        if row is None:
            return "FAIL", "probe actor missing from rows"
        fields = {k: getattr(row, k) for k in ("id", "class_id", "class_name", "actor_id", "bbox", "amodal_bbox",
                                              "occlusion", "truncated", "area", "location", "yaw", "extent")}
        alpha = int(np.unique(raw[..., 3]).tolist()[0]) if np.unique(raw[..., 3]).size == 1 else "mixed"
        detail = (f"id=code*5029001 mod 2^24 equals instance_ids(): {same}; every row id in plane: {in_plane}; "
                  f"id*3635641 mod 2^24 in plane codes: {enc_ok}; alpha {alpha}; row id {row.id} class "
                  f"{row.class_id}/{row.class_name} actor {row.actor_id} bbox {row.bbox} area {row.area} "
                  f"occlusion {row.occlusion} truncated {row.truncated} amodal {row.amodal_bbox} yaw {row.yaw} "
                  f"location {row.location} extent {row.extent}; background code-0 px {int((code == 0).sum())}")
        ok = (same and in_plane and enc_ok and row.class_name == "car" and row.class_id == 19 and len(row.bbox) == 4
              and row.amodal_bbox is None and row.occlusion is None and row.location is not None
              and row.extent is not None and row.yaw is not None and isinstance(row.truncated, bool))
        return ("PASS" if ok else "FAIL"), detail
    exercise("instance decode + ObjectLabel fields", decode_surface)
    def pose_change_surface():
        """One group, no other camera: instance rows at the probe pose, then an rgb capture at the aerial pose, then the
        instance camera again at the probe pose. The rows (and the parked actor) must be there every time."""
        parked = spawned[0]
        first, _ = shot("instance_segmentation", probe_pose(parked), 2, fov=60)
        shot("rgb", aerial, 2)
        again, timing = shot("instance_segmentation", probe_pose(parked), 3, fov=60)
        if not first or not again:
            return "FAIL", "no frame"
        blk = renderer_block(timing)
        a1 = [sum(1 for r in f.labels if r.actor_id == parked.id) for f in first]
        a2 = [sum(1 for r in f.labels if r.actor_id == parked.id) for f in again]
        detail = (f"parked actor rows in the instance frames before the pose change {a1} (rows {[len(f.labels) for f in first]}), "
                  f"after rgb at the aerial pose and back {a2} (rows {[len(f.labels) for f in again]}); renderer "
                  f"instance_px {blk.get('instance_px')} unmapped px {blk.get('instance_unknown_px')}")
        return ("PASS" if all(n == 1 for n in a1 + a2) else "FAIL"), detail
    exercise("labels after the camera moved between captures (single group)", pose_change_surface)
    def multi_group_labels_surface():
        """Three capture groups in one tick: an rgb+depth group at the aerial pose, then an instance and a bounding-box
        camera at the probe pose. Every delivered label frame must keep its rows (the parked actor is in view) on every
        tick, and the tick must stay interactive (median < 3 s per tick with three groups, the first tick - product creation and cuts - excluded)."""
        clear_cameras()
        parked = spawned[0]
        rgb_cam, _ = camera("rgb", 75)
        depth_cam, _ = camera("depth", 75)
        inst_cam, qi = camera("instance_segmentation", 60, transform=probe_pose(parked))
        box_cam, qb = camera("bounding_boxes", 62, transform=probe_pose(parked))
        per_tick = []
        for _ in range(4):
            t0 = time.time()
            world.tick()
            dt = time.time() - t0
            fi, fb = drain(qi), drain(qb)
            rows = (timing_errors(world), [(len(f.labels), sum(1 for r in f.labels if r.actor_id == parked.id)) for f in fi],
                    [(len(f.labels), sum(1 for r in f.labels if r.actor_id == parked.id)) for f in fb])
            blocks = [(r.get("renderer") or {}) for r in ((world.last_tick or {}).get("timing") or {}).get("sensors") or []
                      if isinstance(r, dict)]
            per_tick.append({"tick_s": round(dt, 2), "errors": rows[0], "inst": rows[1], "boxes": rows[2],
                             "instance_px": [b.get("instance_px") for b in blocks],
                             "instance_unknown_px": [b.get("instance_unknown_px") for b in blocks]})
        json.dump(per_tick, open(os.path.join(a.out, "multi_group_labels.json"), "w"), indent=1)
        bad = [i for i, t in enumerate(per_tick) if not t["inst"] or not t["boxes"]
               or any(n == 0 for n, _a in t["inst"] + t["boxes"]) or any(am == 0 for _n, am in t["inst"] + t["boxes"])]
        # the first tick creates the three cameras' products and renders their cuts (9-13 s, not a steady-state cost): the bar
        # is the slowest of the ticks after it (ticks 2-4), not their median
        steady = [t["tick_s"] for t in per_tick[1:]]
        slow = [max(steady)] if steady and max(steady) > 3.0 else []
        detail = (f"4 ticks, 3 groups: ticks with empty label rows or without the parked actor {bad}; tick seconds "
                  f"{[t['tick_s'] for t in per_tick]}; instance_px {[t['instance_px'] for t in per_tick]}; "
                  f"instance_unknown_px {[t['instance_unknown_px'] for t in per_tick]}")
        return ("PASS" if not bad and not slow else "FAIL"), detail
    exercise("labels with three capture groups in one tick (rgb+depth, instance, boxes)", multi_group_labels_surface)
    clear_cameras()


    world.set_weather(spatialtwin.WeatherParameters("day"))
    # ---- set_weather presets: the image changes, luma orders day > golden > dusk > night
    presets = ("day", "golden", "dusk", "night")
    preset_stats = {}

    def weather_presets(mode):
        stats = {}
        for name in presets:
            world.set_weather(spatialtwin.WeatherParameters(name))
            frames, timing = shot("rgb", aerial, a.settle, exposure_mode=mode)
            if not frames:
                return "FAIL", f"{name}: no frame"
            arr = frames[-1].to_numpy()
            y = luma8(arr)
            save_rgb(frames[-1], f"preset_{mode}_{name}.png")
            spread = max(float(np.median(luma8(f.to_numpy()))) for f in frames) - \
                min(float(np.median(luma8(f.to_numpy()))) for f in frames)
            blk = renderer_block(timing)
            stats[name] = {"median": float(np.median(y)), "mean": float(y.mean()), "lin": lin_luma(arr),
                           "lo": float(y[y < 100].mean()),
                           "last3_median_spread": spread, "exposure_ev": blk.get("exposure_ev"),
                           "exposure_mode": blk.get("exposure_mode"), "exposure_preset": blk.get("exposure_preset"),
                           "exposure_camera_ev": blk.get("exposure_camera_ev"), "arr": arr}
        preset_stats[mode] = stats
        med = [stats[p]["median"] for p in presets]
        mean = [stats[p]["mean"] for p in presets]
        lo = [stats[p]["lo"] for p in presets]
        diff_dn = float(np.abs(stats["day"]["arr"][..., :3].astype(np.int16) -
                               stats["night"]["arr"][..., :3].astype(np.int16)).mean())
        for p in presets:
            stats[p].pop("arr")
        gaps = [med[i] - med[i + 1] for i in range(3)]
        if mode == "auto":
            # the M3 bars (README_M3 5.1, 9): median gaps >= 3, the full-frame mean for the sunlit pairs and the mean of the
            # non-emissive range (Y < 100) for dusk > night (the full-frame night mean counts its lit windows and lamps)
            ok = (all(g >= 3.0 for g in gaps) and mean[0] - mean[1] >= 2.0 and mean[1] - mean[2] >= 2.0
                  and lo[2] - lo[3] >= 2.0 and diff_dn > 10.0)
        else:
            # manual keeps only the preset base EV, so the order between sun-lit presets is not a bar (a low golden sun
            # lights more facade than the day sun): night is darkest, every frame reports manual/ev 0, day != night
            ok = (med[3] == min(med) and diff_dn > 10.0
                  and all(stats[p]["exposure_mode"] == "manual" and stats[p]["exposure_ev"] == 0 for p in presets))
        detail = (f"median luma day/golden/dusk/night {med[0]:.1f}/{med[1]:.1f}/{med[2]:.1f}/{med[3]:.1f} "
                  f"(gaps {gaps[0]:.1f}/{gaps[1]:.1f}/{gaps[2]:.1f}), mean {mean[0]:.1f}/{mean[1]:.1f}/{mean[2]:.1f}/"
                  f"{mean[3]:.1f}, mean of the pixels below Y 100 {lo[0]:.1f}/{lo[1]:.1f}/{lo[2]:.1f}/{lo[3]:.1f}, "
                  f"day-vs-night mean abs diff {diff_dn:.1f}; exposure_mode reported "
                  f"{[stats[p]['exposure_mode'] for p in presets]}, camera_ev "
                  f"{[round(stats[p]['exposure_camera_ev'], 2) if stats[p]['exposure_camera_ev'] is not None else None for p in presets]}")
        return ("PASS" if ok else "FAIL"), detail
    exercise("set_weather presets (auto exposure): luma ordering", lambda: weather_presets("auto"))
    exercise("set_weather presets (manual exposure): luma ordering", lambda: weather_presets("manual"))

    def rain_surface():
        world.set_weather(spatialtwin.WeatherParameters("day", rain=0.8))
        rainy, _ = shot("rgb", aerial, a.settle, exposure_mode="manual")
        world.set_weather(spatialtwin.WeatherParameters("day", rain=0.0))
        dry, _ = shot("rgb", aerial, a.settle, exposure_mode="manual")
        if not rainy or not dry:
            return "FAIL", "no frame"
        d = float(np.abs(rainy[-1].to_numpy()[..., :3].astype(np.int16) - dry[-1].to_numpy()[..., :3].astype(np.int16)).mean())
        save_rgb(rainy[-1], "rain_day_rain0.8.png")
        save_rgb(dry[-1], "rain_day_rain0.0.png")
        got = world.get_weather()
        detail = (f"rain 0.8 vs 0.0 same preset: mean abs pixel diff {d:.2f} (RTX frame noise ~1; the documented "
                  f"behaviour is that rain is parsed and not drawn); get_weather round-trips {got!r}")
        return ("UNSUPPORTED(expected)" if d < 3.0 and abs(got.rain - 0.0) < 1e-9 else "FAIL"), detail
    exercise("set_weather rain (undrawn by decision)", rain_surface)

    def bad_weather_surface():
        try:
            world.set_weather(spatialtwin.WeatherParameters("midnight"))
        except spatialtwin.SpatialTwinError as exc:
            return ("PASS" if exc.code == "bad_weather" else "FAIL"), f"code {exc.code!r}: {exc}"
        return "FAIL", "set_weather('midnight') did not raise"
    exercise("set_weather bad time_of_day -> bad_weather", bad_weather_surface)
    world.set_weather(spatialtwin.WeatherParameters("day"))

    # ---- exposure_compensation / exposure_mode
    def exposure_comp_surface():
        res = {}
        for comp in (0.0, 1.0, -1.0):
            frames, timing = shot("rgb", aerial, a.settle, exposure_mode="manual", exposure_compensation=comp)
            if not frames:
                return "FAIL", f"comp {comp}: no frame"
            arr = frames[-1].to_numpy()
            blk = renderer_block(timing)
            res[comp] = {"lin": lin_luma(arr), "mean": float(luma8(arr).mean()), "median": float(np.median(luma8(arr))),
                         "exposure_ev": blk.get("exposure_ev"), "exposure_compensation": blk.get("exposure_compensation"),
                         "exposure_camera_ev": blk.get("exposure_camera_ev")}
            save_rgb(frames[-1], f"exposure_manual_comp{comp:+.0f}.png")
        up = res[1.0]["lin"] / res[0.0]["lin"]
        dn = res[-1.0]["lin"] / res[0.0]["lin"]
        up_srgb = res[1.0]["mean"] / res[0.0]["mean"]
        detail = (f"manual mode, day: linear-light mean ratio +1 EV {up:.2f}x, -1 EV {dn:.2f}x; sRGB-luma mean ratio +1 EV "
                  f"{up_srgb:.2f}x ({res[0.0]['mean']:.1f} -> {res[1.0]['mean']:.1f}); timing exposure_ev/compensation/"
                  f"camera_ev at +1: {res[1.0]['exposure_ev']}/{res[1.0]['exposure_compensation']}/"
                  f"{res[1.0]['exposure_camera_ev']}")
        ok = 1.7 <= up <= 2.3 and 0.35 <= dn <= 0.65 and (res[1.0]["exposure_compensation"] or 0) == 1.0
        return ("PASS" if ok else "FAIL"), detail
    exercise("exposure_compensation +1 EV ~ 2x linear luma", exposure_comp_surface)

    def exposure_mode_surface():
        world.set_weather(spatialtwin.WeatherParameters("night"))
        auto, t_auto = shot("rgb", aerial, a.settle, exposure_mode="auto")
        manual, t_man = shot("rgb", aerial, a.settle, exposure_mode="manual")
        stable, t_stab = shot("rgb", aerial, 6, keep=6, exposure_mode="manual")
        world.set_weather(spatialtwin.WeatherParameters("day"))
        if not auto or not manual or len(stable) < 3:
            return "FAIL", "missing frames"
        ba, bm = renderer_block(t_auto), renderer_block(t_man)
        ma = float(np.median(luma8(auto[-1].to_numpy())))
        mm = float(np.median(luma8(manual[-1].to_numpy())))
        meds = [float(np.median(luma8(f.to_numpy()))) for f in stable]
        save_rgb(auto[-1], "exposure_night_auto.png")
        save_rgb(manual[-1], "exposure_night_manual.png")
        detail = (f"night: auto median {ma:.1f} (reported mode {ba.get('exposure_mode')}, ev {ba.get('exposure_ev')}) "
                  f"vs manual {mm:.1f} (reported mode {bm.get('exposure_mode')}, ev {bm.get('exposure_ev')}); manual "
                  f"median over 6 ticks range {max(meds) - min(meds):.2f}")
        # auto must meter the night view onto Unreal's key (0.06 -> luma ~15), manual must report ev 0 and hold still;
        # the two need not differ at night because the preset base EV (0.63) already lands near the key
        ok = (ba.get("exposure_mode") == "auto" and bm.get("exposure_mode") == "manual"
              and abs(ma - 255 * 0.06) <= 8 and (max(meds) - min(meds)) < 3.0
              and abs(float(bm.get("exposure_ev") or 0)) < 1e-6 and ba.get("exposure_ev") != bm.get("exposure_ev"))
        return ("PASS" if ok else "FAIL"), detail
    exercise("exposure_mode auto vs manual (night)", exposure_mode_surface)

    # ---- camera attributes: fov geometry, min_pixels, render_mode/samples_per_pixel
    def fov_geometry_surface():
        parked = spawned[0]
        pose = probe_pose(parked)
        widths = {}
        for fov in (90, 60):
            frames, _ = shot("instance_segmentation", pose, 3, fov=fov)
            if not frames:
                return "FAIL", f"fov {fov}: no frame"
            row = next((r for r in frames[-1].labels if r.actor_id == parked.id), None)
            if row is None:
                return "FAIL", f"fov {fov}: probe actor not in the rows"
            widths[fov] = (row.bbox[2], row.bbox[3], frames[-1].fov)
        expect = math.tan(math.radians(45)) / math.tan(math.radians(30))
        ratio = widths[60][0] / widths[90][0]
        detail = (f"parked taxi bbox width {widths[90][0]} px at fov 90 vs {widths[60][0]} px at fov 60: ratio "
                  f"{ratio:.3f} (pinhole expectation {expect:.3f}); reported fov {widths[90][2]}/{widths[60][2]}")
        return ("PASS" if abs(ratio - expect) / expect < 0.06 else "FAIL"), detail
    exercise("camera attribute fov (pinhole geometry)", fov_geometry_surface)

    def min_pixels_surface():
        parked = spawned[0]
        pose = probe_pose(parked)
        out = {}
        for mp in (30, 4000):
            frames, _ = shot("bounding_boxes", pose, 3, fov=62, min_pixels=mp)
            if not frames:
                return "FAIL", f"min_pixels {mp}: no frame"
            out[mp] = frames[-1].labels
        small = [r.id for r in out[4000] if r.area < 4000]
        detail = (f"rows with min_pixels 30: {len(out[30])}, 4000: {len(out[4000])}; rows under 4000 px kept: "
                  f"{len(small)}; min area {min((r.area for r in out[30]), default=0)} / "
                  f"{min((r.area for r in out[4000]), default=0)}")
        ok = len(out[4000]) < len(out[30]) and not small and min(r.area for r in out[30]) >= 30
        return ("PASS" if ok else "FAIL"), detail
    exercise("camera attribute min_pixels", min_pixels_surface)

    def render_mode_surface():
        pose = aerial
        raster, _ = shot("rgb", pose, 8, exposure_mode="manual")
        t0 = time.time()
        pt, timing = shot("rgb", pose, 8, exposure_mode="manual", render_mode="pathtrace", samples_per_pixel=256)
        dt = time.time() - t0
        if not raster or not pt:
            return "FAIL", "no frame"
        d = float(np.abs(raster[-1].to_numpy()[..., :3].astype(np.int16) - pt[-1].to_numpy()[..., :3].astype(np.int16)).mean())
        blk = renderer_block(timing)
        bp = bp_of("sensor.camera.rgb")
        bp.set_attribute("render_mode", "pathtrace")
        bp.set_attribute("samples_per_pixel", 256)
        cam = world.spawn_actor(bp, pose)
        spawned_attrs = dict(cam.attributes)
        cam.destroy()
        kept = spawned_attrs.get("render_mode") == "pathtrace" and int(spawned_attrs.get("samples_per_pixel", 0)) == 256
        reported = blk.get("render_mode") == "pathtrace" and blk.get("spp") == 256
        save_rgb(raster[-1], "render_mode_raster.png")
        save_rgb(pt[-1], "render_mode_pathtrace_attr.png")
        detail = (f"pathtrace+256spp vs raster, same pose/manual exposure: mean abs diff {d:.2f}, 8 ticks {dt:.1f} s; "
                  f"spawned sensor attributes keep render_mode/samples_per_pixel: {kept}; the renderer timing reports "
                  f"render_mode {blk.get('render_mode')} spp {blk.get('spp')} rendered {blk.get('spp_rendered')}")
        return ("PASS" if kept and reported and d >= 3.0 else "FAIL"), detail
    exercise("camera attributes render_mode / samples_per_pixel (forwarded to the path tracer)", render_mode_surface)


    def depth_claims_surface():
        frames, timing = shot("depth", aerial, 3)
        if not frames:
            return "FAIL", "no frame"
        d = frames[-1]
        arr = d.to_numpy()
        sky = float((arr >= d.depth_max).mean())
        blk = renderer_block(timing)
        sky_frames, _ = shot("depth", Transform(junction.location + Location(0, 0, 4), Rotation(pitch=45, yaw=45)), 3)
        sky_arr = sky_frames[-1].to_numpy() if sky_frames else None
        sky_pct = float((sky_arr >= sky_frames[-1].depth_max).mean()) if sky_frames else float("nan")
        sky_val = float(sky_arr.max()) if sky_frames else float("nan")
        path = os.path.join(a.out, "depth.npy")
        np.save(path, arr)
        detail = (f"depth_max {d.depth_max} (renderer far {blk.get('far')}), sky value max {sky_val} with "
                  f"{sky_pct * 100:.1f} % of pixels at depth_max looking up 45 deg, aerial view sky {sky * 100:.1f} %; "
                  f"dtype {arr.dtype}, shape {arr.shape}")
        # depth_max is min(far, 1000 m) like Unreal's (UECapture.cpp:263-285), not the camera's far
        ok = (d.depth_max == min(float(blk.get("far") or 0.0), 1000.0) and sky_val == sky_frames[-1].depth_max
              and sky_pct > 0.05)
        return ("PASS" if ok else "FAIL"), detail
    exercise("depth_max / sky value", depth_claims_surface)

    # ---- start_take / stop_take
    def take_surface():
        sp = m.get_spawn_points(center=junction.location, radius=90, spacing=25)[3]
        bp = bp_of("vehicle.taxi2")
        bp.set_attribute("role_name", "hero")
        car = world.spawn_actor(bp, sp)
        spawned.append(car)
        info_t = world.start_take(car, "conformance2")
        n = 40
        for _ in range(n):
            car.apply_control(VehicleControl(throttle=0.6))
            world.tick()
        path = os.path.join(a.out, "take.json")
        take = world.stop_take(path)
        on_disk = json.load(open(path))
        cam, body = take.get("cam") or [], take.get("body") or []
        detail = (f"start_take -> {info_t!r}; {n} ticks of dt 0.05 s ({n * 0.05:.2f} s) -> {len(cam)} cam rows / "
                  f"{len(body)} body rows (30 fps would be {int(n * 0.05 * 30)}), keys {sorted(take)[:8]}, cam row "
                  f"width {len(cam[0]) if cam else 0}, body row width {len(body[0]) if body else 0}, file "
                  f"{os.path.getsize(path)} bytes, round-trips {on_disk.get('cam') == cam}")
        try:
            world.stop_take()
            second = "second stop_take did not raise"
        except spatialtwin.SpatialTwinError as exc:
            second = f"second stop_take -> {exc.code}"
        ok = len(cam) > 0 and len(cam) == len(body) and on_disk.get("cam") == cam and len(cam[0]) == 8 and len(body[0]) == 6
        return ("PASS" if ok else "FAIL"), detail + "; " + second
    exercise("start_take / stop_take", take_surface)

    # ---- tick timing, async, raise semantics
    def tick_timing_surface():
        timings = {}
        world.tick()

        def run(label, n, setup=None):
            cams = setup() if setup else []
            world.tick()
            ts, steps = [], []
            for _ in range(n):
                t0 = time.time()
                world.tick()
                ts.append((time.time() - t0) * 1000.0)
                steps.append(((world.last_tick or {}).get("timing") or {}).get("step_ms"))
            keys = sorted(renderer_block(((world.last_tick or {}).get("timing") or {}).get("sensors")))
            timings[label] = {"p50": float(np.percentile(ts, 50)), "p95": float(np.percentile(ts, 95)),
                              "min": min(ts), "step_ms": steps[-1], "renderer_keys": keys,
                              "tick_timing_keys": sorted(((world.last_tick or {}).get("timing") or {}))}
            for c in cams:
                c.destroy()

        def one(kind, **kw):
            def setup():
                bp = bp_of("sensor.camera." + kind)
                for k, v in kw.items():
                    bp.set_attribute(k, v)
                bp.set_attribute("fov", 75)
                c = world.spawn_actor(bp, aerial)
                c.listen(lambda _im: None)
                return [c]
            return setup
        run("no sensors", 10)
        run("rgb", 8, one("rgb"))
        run("rgb (sensor_tick 0.2 -> a capture every 4th tick)", 8, one("rgb", sensor_tick=0.2))
        json.dump(timings, open(os.path.join(a.out, "tick_timing.json"), "w"), indent=1)
        detail = "; ".join(f"{k}: p50 {v['p50']:.0f} ms p95 {v['p95']:.0f} ms" for k, v in timings.items())
        ok = timings["no sensors"]["p50"] < 100 and timings["rgb"]["p50"] > 20
        return ("PASS" if ok else "FAIL"), detail
    exercise("World.tick timing (sync)", tick_timing_surface)

    def large_capture_surface():
        """Captures above the hello's max_size (3840 x 2160), up to Unreal's 8192 x 8192: a side above 4096 is tiled by the
        renderer. Each delivers a plane of the requested size with no error row, next to an rgb camera in another group,
        and the renderer still answers afterwards."""
        sizes = ((4000, 2200), (8192, 8192))
        got_sizes, rows_all, got_rgb = [], [], 0
        for w, h in sizes:
            bp = bp_of("sensor.camera.semantic_segmentation")
            bp.set_attribute("image_size_x", w)
            bp.set_attribute("image_size_y", h)
            big = world.spawn_actor(bp, aerial)
            qb = queue.Queue()
            big.listen(qb.put)
            rgb_cam, qr = camera("rgb", 75)
            frames = []
            try:
                for _ in range(3):
                    world.tick(raise_on_sensor_error=True)
                    rows_all += timing_errors(world)
                    frames += drain(qb)
                    got_rgb += len(drain(qr))
                    if frames:
                        break
            finally:
                big.destroy()
                rgb_cam.destroy()
            got_sizes.append((frames[-1].width, frames[-1].height) if frames else None)
        world.tick()
        healthy = not timing_errors(world)
        detail = (f"delivered plane sizes {got_sizes} for requested {list(sizes)}; error rows {rows_all}; rgb frames next "
                  f"to them {got_rgb}; healthy after destroy {healthy}")
        ok = got_sizes == [tuple(s) for s in sizes] and not rows_all and got_rgb >= 1 and healthy
        return ("PASS" if ok else "FAIL"), detail
    if a.no_large:
        record("large captures (4000x2200, 8192x8192 tiled) deliver; tick raises nothing", "SKIPPED",
               "--no-large: not run on a GPU shared with other work (conformance_sizes.py / check_outputs_parity cover it)", 0.0)
    else:
        exercise("large captures (4000x2200, 8192x8192 tiled) deliver; tick raises nothing", large_capture_surface)

    def no_renderer_surface():
        c2 = spatialtwin.Client(a.host, a.no_renderer_port)
        c2.set_timeout(60.0)
        w2 = c2.get_world()
        info2 = c2.get_server_info()
        bp = w2.get_blueprint_library().find("sensor.camera.rgb")
        cam2 = w2.spawn_actor(bp, Transform(Location(0, 0, 30), Rotation(pitch=-30)))
        try:
            cam2.listen(lambda _im: None)
            result = "listen() did not raise"
            code = None
        except spatialtwin.SpatialTwinError as exc:
            result, code = f"listen() raised {exc.code}: {str(exc)[:100]}", exc.code
        w2.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        f = w2.tick()
        cam2.destroy()
        c2.close()
        detail = f"core with no renderer (renderer={info2.get('renderer')}): {result}; tick without a listener returns frame {f}"
        return ("PASS" if code == "needs_renderer" and info2.get("renderer") in (None, []) else "FAIL"), detail
    if a.no_renderer_port:
        exercise("needs_renderer (no renderer attached: sensor.listen)", no_renderer_surface)

    def async_surface():
        try:
            world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=False, fixed_delta_seconds=0.05))
            try:
                world.tick()
                not_sync = "tick did not raise"
            except spatialtwin.SpatialTwinError as exc:
                not_sync = exc.code
            cam, q = camera("rgb", 75)
            f0 = world.get_snapshot().frame
            t0 = time.time()
            frames = []
            while time.time() - t0 < 12.0:
                time.sleep(0.25)
                frames.extend(drain(q))
            f1 = world.get_snapshot().frame
            secs = time.time() - t0
            stamps = [im.timestamp for im in frames]
            detail = (f"tick() in async mode -> {not_sync}; core frames advanced {f1 - f0} in {secs:.1f} s with no tick, "
                      f"{len(frames)} rgb frames delivered ({len(frames) / secs:.2f}/s), timestamps monotonic "
                      f"{stamps == sorted(stamps)}")
            ok = not_sync == "not_synchronous" and f1 - f0 > 10 and len(frames) >= 1 and stamps == sorted(stamps)
            return ("PASS" if ok else "FAIL"), detail
        finally:
            world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
    exercise("asynchronous mode (free-run, sensors on their own clock)", async_surface)

    def wait_loaded_far_surface():
        tsq = m.geolocation_to_location(40.7587, -73.98515)
        world.get_spectator().set_transform(Transform(tsq + Location(0, 0, 60), Rotation(pitch=-30, yaw=241)))
        t0 = time.time()
        loaded = world.wait_until_loaded(timeout=120)
        dt = time.time() - t0
        frames, _ = shot("rgb", Transform(tsq + Location(0, 0, 60), Rotation(pitch=-30, yaw=241)), 6)
        world.get_spectator().set_transform(Transform(here + Location(-40, -40, 35), Rotation(pitch=-30, yaw=45)))
        world.wait_until_loaded(timeout=120)
        if frames:
            save_rgb(frames[-1], "times_square_outside_block.png")
        detail = (f"spectator at Times Square (outside the 24-tile Harlem block): wait_until_loaded {loaded!r} in "
                  f"{dt:.1f} s; rgb frame saved ({len(frames)} frames)")
        return ("PASS" if isinstance(loaded, dict) and loaded.get("loaded") is not None else "FAIL"), detail
    exercise("wait_until_loaded outside the stage block", wait_loaded_far_surface)

    # ---------------------------------------------------------------- hello facts
    hello = (client.get_server_info().get("renderer") or [{}])[0]
    print("hello:", json.dumps(hello, sort_keys=True), flush=True)
    if a.hello_out:
        json.dump(hello, open(a.hello_out, "w"), indent=1)

    # ---------------------------------------------------------------- cleanup
    for s in reversed(sensors):
        try:
            s.destroy()
        except Exception:                                      # noqa: BLE001
            pass
    for actor in reversed(spawned):
        try:
            actor.destroy()
        except Exception:                                      # noqa: BLE001
            pass
    world.set_ambient_traffic(vehicles=ambient0.get("vehicles"), walkers=ambient0.get("walkers"))
    world.set_weather(weather0)
    world.apply_settings(settings0)

    print()
    counts = {s: sum(1 for r in RESULTS if r[1] == s) for s in ("PASS", "FAIL", "UNSUPPORTED(expected)", "SKIPPED")}
    print(f"summary: {counts['PASS']} PASS, {counts['FAIL']} FAIL, "
          f"{counts['UNSUPPORTED(expected)']} UNSUPPORTED(expected), {counts['SKIPPED']} SKIPPED of {len(RESULTS)} surfaces")
    with open(os.path.join(a.out, "matrix.json"), "w") as fh:
        json.dump([{"surface": s, "status": st, "detail": d, "seconds": round(t, 2)} for s, st, d, t in RESULTS],
                  fh, indent=1)
    return 0 if counts["FAIL"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
