#!/usr/bin/env python3
"""Exercise the Annex A.2 API surfaces once against a running core + Omniverse renderer.

Prints one line per surface:

    PASS | FAIL | UNSUPPORTED(expected)   <surface>   <detail>

An expected gap is reported as ``UNSUPPORTED(expected)`` only for an output the renderer does not
serve (``World.tick`` raises ``ValdradaError`` with code ``needs_renderer`` naming that camera) or
for amodal fields on a default host (the hello says ``amodal: false``; ``kit_host.py
--amodal-cuboid`` opts in). Since M2 part 1 the Omniverse client serves instance segmentation and
bounding boxes, so those surfaces must deliver a plane and rows; a returned tick without them, a
silent no-frame, or any other error code is a FAIL (the matrix is stale or the path regressed).

    python conformance_api.py [--host 127.0.0.1] [--port 2050]
"""
import argparse
import math
import os
import queue
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "PythonAPI"))

import valdrada  # noqa: E402
from valdrada import Location, Rotation, Transform, Vector3D, VehicleControl, WalkerControl  # noqa: E402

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
    a = ap.parse_args()

    client = valdrada.Client(a.host, a.port)
    client.set_timeout(300.0)
    world = client.get_world()
    info = client.get_server_info()
    settings0 = world.get_settings()
    weather0 = world.get_weather()
    m = world.get_map()
    here = m.geolocation_to_location(LAT, LON)
    junction = m.get_junctions(center=here, radius=60)[0]
    lib = world.get_blueprint_library()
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
        world.apply_settings(valdrada.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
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
        actor = world.spawn_actor(lib.find("vehicle.taxi2"), sp)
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
        bp = lib.find("vehicle.taxi2")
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
        car = world.spawn_actor(lib.find("vehicle.suv"), sp)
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
        bp = lib.find("walker.pedestrian.0003")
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
        bp = lib.find("walker.pedestrian.0011")
        walker = world.spawn_actor(bp, Transform(junction.location + Location(14, -12, 0)))
        ai = world.spawn_actor(lib.find("controller.ai.walker"), Transform(), attach_to=walker)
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
        bp = lib.find("sensor.camera." + kind)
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

    def instance_surface():
        """The instance plane and its rows must arrive together; at least 95 % of nonzero pixels
        belong to a row (the rest is code 0 background), and each row's area is its pixel count."""
        parked = spawned[0]                       # the spawn surface's taxi, never moved afterwards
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

    # ---------------------------------------------------------------- weather
    def weather_surface():
        world.set_weather(valdrada.WeatherParameters.Night)
        night = world.get_weather()
        world.set_weather(weather0)
        back = world.get_weather()
        detail = f"night -> {night!r}, restored -> {back!r}"
        return ("PASS" if night.time_of_day == "night" and back.time_of_day == weather0.time_of_day else "FAIL"), detail
    exercise("set_weather", weather_surface)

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
    counts = {s: sum(1 for r in RESULTS if r[1] == s) for s in ("PASS", "FAIL", "UNSUPPORTED(expected)")}
    print(f"summary: {counts['PASS']} PASS, {counts['FAIL']} FAIL, "
          f"{counts['UNSUPPORTED(expected)']} UNSUPPORTED(expected) of {len(RESULTS)} surfaces")
    return 0 if counts["FAIL"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
