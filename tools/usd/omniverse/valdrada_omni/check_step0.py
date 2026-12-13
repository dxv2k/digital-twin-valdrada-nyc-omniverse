#!/usr/bin/env python3
"""Step 0 of the P1 parity plan: (1) depth frame identity and (2) first-capture-after-spawn.

Both tests drive the real core and the headless Kit container (`step0`) through the Python API.

Depth frame identity (test (c) of docs-vitepress/specs/omniverse-ue5-parity.md): one taxi and one capture camera group
(rgb + semantic + depth at the same pose, so the core answers them with ONE render.capture) look down at a straight
road. Six times the taxi is teleported around three positions in a repeating cycle (B, C, A, ...): B is 24 m ahead of
A and C is 12 m ahead and 6 m to the side of A, so the three positions are not collinear. The camera looks straight
down from 55 m, so all three positions are in view and the depth of the road is the camera's height over the ground:
vehicle pixels are the only pixels 0.3 m or more nearer than that. For every teleport tick the check measures the
taxi's pixel mask in the semantic plane and the near-range mask in the depth plane in the crop around the CURRENT
position and in the crop around the PREVIOUS position, plus the RGB change in the current semantic mask:

  * semantic current  -> semantic is the tick's own render;
  * near current / near previous -> depth is the tick's own render / one capture behind;
  * RGB changed in the current mask -> RGB is the tick's own render.

Three distinct positions make a one- or two-capture lag land in a crop the earlier capture's taxi does not reach, so
"same" is only possible for a current depth plane. The run must show depth=same on every tick with no dropped tick;
`--negative-control` reruns it with `VALDADA_DEBUG_STALE_DEPTH=1` in the Kit host (serve the previous capture's depth
buffer) and passes only when the classifier reports depth=LAGS on every tick. The same run is repeated with
`--subframes 1` and `--subframes 2`.

First-capture-after-spawn (README_conformance.md failure (b) / F3): with no relevant actor in view, spawn a vehicle
(and separately a walker) in front of the camera and capture the VERY NEXT tick. The new actor's semantic pixels must
be present in that first capture; the second tick is measured too, so a first-frame miss shows as (>0 on tick 2,
0 on tick 1). The renderer's `m1capture ... settle=...` line reports the extra render the fix costs.

    cd /tmp    # uv fails on the broken /media/ubuntu_data/.venv ancestor symlink from inside the repo
    ~/.local/bin/uv run --no-config --no-project --with numpy python \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_step0.py

Starts the container `step0` and the core on port 2060; stops both at the end. Needs docker, node, a GPU.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))
sys.path.insert(0, str(HERE.parent))

import spatialtwin  # noqa: E402
from spatialtwin.png import write_png  # noqa: E402
from valdrada_omni.check_m1 import (  # noqa: E402
    CLASSES_JSON, Collector, _container_log_tail, _container_status, _docker, _kv_lines, _log_tail, _pct,
    _port_open, _project, _start_renderer, _stop_process, _tail, _wait_kit_slot, log,
)

OUT = REPO / "out/spikes/step0"
DASH = 0.35                  # metres a pixel must be nearer than the road to count as vehicle (top-down, 55 m)
CROP_X = 110                 # half-width of the measurement crop around a projection
CROP_Y = 85

def _frames_of(collector: Collector, ids: dict, frame: int):
    rgb = collector.get(ids["rgb"])
    sem = collector.get(ids["semantic"])
    dep = collector.get(ids["depth"])
    if rgb is None or sem is None or dep is None or rgb[0] != frame or sem[0] != frame or dep[0] != frame:
        return None
    return rgb, sem, dep

def _crop(u: float, v: float, width: int, height: int, radius_x: int = CROP_X, radius_y: int = CROP_Y):
    x0, x1 = max(0, int(u) - radius_x), min(width, int(u) + radius_x + 1)
    y0, y1 = max(0, int(v) - radius_y), min(height, int(v) + radius_y + 1)
    return x0, x1, y0, y1

def _masks(sem: np.ndarray, depth: np.ndarray, class_id: int, u: float, v: float,
           ground_depth: float) -> dict:
    """Class mask and near-range mask in the crop around (u, v), plus their overlap."""
    h, w = sem.shape
    if not (math.isfinite(u) and math.isfinite(v) and 0 <= u < w and 0 <= v < h):
        return {"in_view": False}
    x0, x1, y0, y1 = _crop(u, v, w, h)
    if x1 <= x0 or y1 <= y0:
        return {"in_view": False}
    cls = sem[y0:y1, x0:x1] == class_id
    d = depth[y0:y1, x0:x1]
    near = np.isfinite(d) & (d < ground_depth - DASH)
    inter = cls & near
    union = cls | near
    return {
        "in_view": True, "class_px": int(cls.sum()), "near_px": int(near.sum()),
        "both_px": int(inter.sum()), "iou": float(inter.sum()) / max(1, int(union.sum())),
        "class_in_near": float(inter.sum()) / max(1, int(cls.sum())),
        "crop": (x0, x1, y0, y1),
    }

def _crop_class_px(sem: np.ndarray, class_id: int, u: float, v: float) -> int:
    h, w = sem.shape
    if not (math.isfinite(u) and math.isfinite(v) and 0 <= u < w and 0 <= v < h):
        return 0
    x0, x1, y0, y1 = _crop(u, v, w, h)
    return int((sem[y0:y1, x0:x1] == class_id).sum())

def _rgb_delta(rgb_a: np.ndarray, rgb_b: np.ndarray, mask: np.ndarray) -> float:
    """Mean per-pixel max-channel difference inside a full-image boolean mask."""
    if mask.shape != rgb_a.shape[:2]:
        raise ValueError(f"mask {mask.shape} vs image {rgb_a.shape[:2]}")
    if not mask.any():
        return float("nan")
    d = np.abs(rgb_a[..., :3].astype(np.int16) - rgb_b[..., :3].astype(np.int16)).max(axis=2)
    return float(d[mask].mean())

def _classify(sem_cur: int, sem_prev: int, near_cur: int, near_prev: int, class_in_near: float) -> str:
    """Which capture each plane shows.

    `class_in_near` is the fraction of the current semantic car pixels whose depth is in the near range. It is the
    decisive depth signal: a current depth plane has the car's own surface behind every car pixel (1.0); a lagging
    depth plane has road there instead (0.0). Raw near-pixel counts in the previous crop are not decisive because a
    lamp, signal or parked car 0.3 m above the road also lands in the near mask (measured 1350 such pixels here).
    """
    sem_now = sem_cur >= 200 and sem_cur > 3 * max(sem_prev, 1)
    sem_prev_dominant = sem_prev >= 200 and sem_prev > 3 * max(sem_cur, 1)
    dep_now = class_in_near >= 0.8
    if sem_now and dep_now:
        return "depth=same"
    if sem_now and class_in_near < 0.5:
        return "depth=LAGS"
    if sem_prev_dominant and near_prev > max(200, 2 * near_cur):
        return "all=LAG"
    return "inconclusive"

def _count_near(depth: np.ndarray, ground_depth: float, u: float, v: float) -> int:
    h, w = depth.shape
    if not (math.isfinite(u) and math.isfinite(v) and 0 <= u < w and 0 <= v < h):
        return 0
    x0, x1, y0, y1 = _crop(u, v, w, h)
    d = depth[y0:y1, x0:x1]
    return int((np.isfinite(d) & (d < ground_depth - DASH)).sum())

def _save_frame(tag: str, rgb, sem, dep, pal: np.ndarray) -> None:
    write_png(str(OUT / f"{tag}_rgb.png"), rgb.shape[1], rgb.shape[0],
              np.ascontiguousarray(rgb[..., :3]).tobytes(), 3)
    write_png(str(OUT / f"{tag}_semantic.png"), sem.shape[1], sem.shape[0],
              np.ascontiguousarray(pal[sem]).tobytes(), 3)
    mm = np.clip(np.asarray(dep, np.float32) * 1000.0, 0, 65535).astype(">u2")
    write_png(str(OUT / f"{tag}_depth.png"), mm.shape[1], mm.shape[0], mm.tobytes(), 1, 16)

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2060)
    ap.add_argument("--container", default="step0")
    ap.add_argument("--subframes", type=int, default=2)
    ap.add_argument("--warmup", type=int, default=8)
    ap.add_argument("--teleports", type=int, default=6)
    ap.add_argument("--core-timeout", type=float, default=900.0)
    ap.add_argument("--renderer-timeout", type=float, default=3600.0)
    ap.add_argument("--load-timeout", type=float, default=300.0)
    ap.add_argument("--scene", default=None)
    ap.add_argument("--renderer-arg", action="append", default=[])
    ap.add_argument("--env", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--skip-first-capture", action="store_true")
    ap.add_argument("--negative-control", action="store_true",
                    help="run with VALDADA_DEBUG_STALE_DEPTH=1 in Kit and pass only when depth=LAGS is reported")
    args = ap.parse_args(argv)

    scene_arg = None
    if args.scene:
        scene = Path(args.scene)
        scene = (REPO / scene).resolve() if not scene.is_absolute() else scene.resolve()
        try:
            scene_arg = "/workspace/valdrada/" + str(scene.relative_to(REPO))
        except ValueError:
            log(f"FATAL: --scene {scene} is outside the repository")
            return 2
        if not scene.exists():
            log(f"FATAL: --scene {scene} does not exist")
            return 2
    if shutil.which("node") is None or shutil.which("docker") is None:
        log("FATAL: node/docker not on PATH")
        return 2
    if _port_open("127.0.0.1", args.port):
        log(f"FATAL: something already listens on 127.0.0.1:{args.port}")
        return 2
    if "valdrada-omniverse:4.5.0" not in _docker("images", "--format", "{{.Repository}}:{{.Tag}}",
                                                  check=False).splitlines():
        log("FATAL: docker image valdrada-omniverse:4.5.0 not found")
        return 2

    OUT.mkdir(parents=True, exist_ok=True)
    core_log = OUT / f"core_sub{args.subframes}.log"
    renderer_log = OUT / f"renderer_sub{args.subframes}.log"
    classes = json.loads(CLASSES_JSON.read_text())
    name_by_id = {int(c["id"]): str(c["name"]) for c in classes}
    rgb_by_id = {int(c["id"]): np.array(c["rgb"], np.uint8) for c in classes}
    id_by_name = {name: cid for cid, name in name_by_id.items()}
    pal = np.zeros((256, 3), np.uint8)
    for cid, colour in rgb_by_id.items():
        pal[cid] = colour
    car_id = id_by_name.get("car")
    ped_id = id_by_name.get("pedestrian")
    if car_id is None or ped_id is None:
        log("FATAL: the class table has no car/pedestrian id")
        return 2

    api = core = None
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    env = {}
    for item in args.env:
        key, _, value = item.partition("=")
        if not key:
            log(f"FATAL: bad --env {item!r}")
            return 2
        env[key] = value
    env["VALDADA_RENDERER_GROUND_LABELS"] = "1"
    if args.negative_control:
        env["VALDADA_DEBUG_STALE_DEPTH"] = "1"
        args.skip_first_capture = True          # the control exercises the depth classifier only

    try:
        _wait_kit_slot(args.container)
        renderer_args = ["--subframes", str(args.subframes), "--aa", "off", "--dlss", "0",
                         "--renderer-ground-labels", "--cull-frustum"] + list(args.renderer_arg)
        _start_renderer(args.container, args.port, renderer_log, scene_arg,
                        renderer_args=renderer_args, env=env)

        logf = open(core_log, "w")
        cenv = os.environ.copy()
        cenv.pop("DISPLAY", None)
        cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", "127.0.0.1",
               "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
        log("core       : " + " ".join(cmd))
        core = subprocess.Popen(cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=cenv,
                                start_new_session=True)

        deadline = time.monotonic() + args.core_timeout
        world = None
        while time.monotonic() < deadline:
            if core.poll() is not None:
                log(f"FATAL: core exited ({core.returncode}); tail:\n{_tail(core_log)}")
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
            log(f"FATAL: core never became ready; tail:\n{_tail(core_log)}")
            return 2
        log(f"api        : core {api.get_server_version()} / client {api.get_client_version()}")

        deadline = time.monotonic() + args.renderer_timeout
        t_wait = time.monotonic()
        last_print = 0.0
        renderer_info = None
        while time.monotonic() < deadline:
            status = _container_status(args.container)
            if status not in ("running", "created", "restarting"):
                log(f"FATAL: renderer container is '{status}'; log tail:\n{_container_log_tail(args.container)}")
                return 2
            try:
                for entry in api.get_server_info().get("renderer") or []:
                    if entry.get("renderer") == "omniverse":
                        renderer_info = entry
                        break
            except Exception:                                  # noqa: BLE001 - core busy; retry
                pass
            if renderer_info is not None:
                break
            now = time.monotonic()
            if now - last_print >= 30.0:
                last_print = now
                log(f"waiting    : renderer hello ({now - t_wait:.0f} s); log: {_log_tail(renderer_log)}")
            time.sleep(2.0)
        check("renderer attached (render.hello)", renderer_info is not None, json.dumps(renderer_info or {}))
        if renderer_info is None:
            return 1

        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        ambient = world.set_ambient_traffic(vehicles=0, walkers=0)
        log(f"ambient    : {ambient} (vehicles 0, walkers 0 for isolation)")
        lib = world.get_blueprint_library()
        m = world.get_map()
        here = m.geolocation_to_location(40.80955, -73.95905)
        junction = m.get_junctions(center=here, radius=60)[0]
        arms = sorted(junction.arms, key=lambda arm: -arm.lanes)
        avenue = next((arm for arm in arms if arm.lanes >= 4), arms[0])
        north = avenue.heading if -90 < avenue.heading < 90 else ((avenue.heading + 180.0) % 360.0)
        u_ave = spatialtwin.Vector3D(math.cos(math.radians(north)), math.sin(math.radians(north)), 0.0)
        approach = m.get_waypoint(junction.location - u_ave * 45.0, heading=north)
        if approach is None:
            log("FATAL: no approach lane 45 m south of the junction")
            return 2
        origin = approach.transform
        fwd = origin.rotation.get_forward_vector()
        A = spatialtwin.Location(origin.location.x, origin.location.y, origin.location.z)
        B = spatialtwin.Location(A.x + fwd.x * 24.0, A.y + fwd.y * 24.0, A.z + fwd.z * 24.0)
        right = spatialtwin.Vector3D(fwd.y, -fwd.x, 0.0)      # 90 deg clockwise from forward, in the ground plane
        C = spatialtwin.Location(A.x + fwd.x * 12.0 + right.x * 6.0,
                              A.y + fwd.y * 12.0 + right.y * 6.0, A.z)
        mid = spatialtwin.Location((A.x + B.x) * 0.5, (A.y + B.y) * 0.5, A.z)
        ground_z = float(A.z)
        cam_pose = spatialtwin.Transform(spatialtwin.Location(mid.x, mid.y, ground_z + 55.0),
                                      spatialtwin.Rotation(pitch=-90.0, yaw=origin.rotation.yaw))
        log(f"positions  : A ({A.x:.2f}, {A.y:.2f}, {A.z:.2f}) B ({B.x:.2f}, {B.y:.2f}, {B.z:.2f}), 24 m ahead "
            f"of A; C ({C.x:.2f}, {C.y:.2f}, {C.z:.2f}), 12 m ahead and 6 m to the side of A; "
            f"camera straight down at ({mid.x:.2f}, {mid.y:.2f}, {ground_z + 55.0:.2f}), pitch -90 yaw "
            f"{origin.rotation.yaw:.1f}")

        collector = Collector()
        sensors = {}
        for type_id, key in (("sensor.camera.rgb", "rgb"),
                             ("sensor.camera.semantic_segmentation", "semantic"),
                             ("sensor.camera.depth", "depth")):
            bp = lib.find(type_id)
            bp.set_attribute("image_size_x", 1280)
            bp.set_attribute("image_size_y", 720)
            bp.set_attribute("fov", 60)
            sensor = world.spawn_actor(bp, cam_pose)
            sensor.listen(collector)
            sensors[key] = sensor
        ids = {key: sensor.id for key, sensor in sensors.items()}
        log(f"cameras    : rgb={ids['rgb']} semantic={ids['semantic']} depth={ids['depth']} at one pose "
            f"(1280x720, fov 60; one sensor group -> one capture)")
        loaded = world.wait_until_loaded(timeout=args.load_timeout)
        check("world.wait_until_loaded returned", bool(loaded.get("loaded")), json.dumps(loaded))

        bp_taxi = lib.find("vehicle.taxi2")
        taxi = world.spawn_actor(bp_taxi, spatialtwin.Transform(A, spatialtwin.Rotation(yaw=origin.rotation.yaw)))
        log(f"taxi       : id {taxi.id} at A, autopilot off (teleported B/C/A by set_transform)")

        warm_ms: list[float] = []
        for i in range(args.warmup):
            t0 = time.perf_counter()
            frame = world.tick()
            warm_ms.append((time.perf_counter() - t0) * 1000.0)
            if (i + 1) % 2 == 0 or i == 0:
                log(f"warmup     : #{i + 1}/{args.warmup} frame={frame} {warm_ms[-1]:.0f} ms")
        if warm_ms:
            log(f"warmup     : {len(warm_ms)} ticks, first {warm_ms[0]:.0f} ms, max {max(warm_ms):.0f} ms, "
                f"last {warm_ms[-1]:.0f} ms")

        # ---- depth frame identity: cycle the taxi B, C, A, measure both crops every tick
        rows: list[dict] = []
        dropped = 0
        prev_tr = taxi.get_transform()
        prev_sem = prev_rgb = None
        last_warm = _frames_of(collector, ids, frame) if warm_ms else None
        if last_warm is not None:
            prev_sem, prev_rgb = last_warm[1][1].copy(), last_warm[0][1].copy()
        positions = ([B, C, A] * ((args.teleports + 2) // 3))[:args.teleports]
        for i in range(args.teleports):
            target = positions[i]
            taxi.set_transform(spatialtwin.Transform(target, spatialtwin.Rotation(yaw=origin.rotation.yaw)))
            t0 = time.perf_counter()
            frame = world.tick()
            tick_ms = (time.perf_counter() - t0) * 1000.0
            pair = _frames_of(collector, ids, frame)
            if pair is None:
                dropped += 1
                log(f"teleport   : #{i + 1} frame={frame} missing a plane {tick_ms:.0f} ms")
                continue
            rgb, sem, dep = pair
            rgb_plane, sem_plane, dep_plane = rgb[1], sem[1], dep[1]
            W, H = rgb[4], rgb[5]
            tr = taxi.get_transform()
            proj = _project(spatialtwin.Location(tr.location.x, tr.location.y, tr.location.z + 0.8),
                            rgb[2], W, H, rgb[3])
            prev_proj = _project(spatialtwin.Location(prev_tr.location.x, prev_tr.location.y,
                                                   prev_tr.location.z + 0.8), rgb[2], W, H, rgb[3])
            if proj is None or not (0 <= proj[0] < W and 0 <= proj[1] < H):
                dropped += 1
                log(f"teleport   : #{i + 1} frame={frame} taxi projection outside the image: {proj}")
                prev_tr, prev_sem, prev_rgb = tr, sem_plane, rgb_plane
                continue
            ground_now = float(cam_pose.location.z - tr.location.z)
            ground_prev = float(cam_pose.location.z - prev_tr.location.z)
            now = _masks(sem_plane, dep_plane, car_id, proj[0], proj[1], ground_now)
            was = _masks(sem_plane, dep_plane, car_id, prev_proj[0], prev_proj[1], ground_prev) \
                if prev_proj is not None else {"in_view": False}
            sem_prev = _crop_class_px(sem_plane, car_id, prev_proj[0], prev_proj[1]) \
                if prev_proj is not None else 0
            near_prev = _count_near(dep_plane, ground_prev, prev_proj[0], prev_proj[1]) \
                if prev_proj is not None else 0
            sem_cur = now.get("class_px", 0)
            near_cur = now.get("near_px", 0)
            x0, x1, y0, y1 = now.get("crop", (0, 0, 0, 0))
            mask_cur = np.zeros((H, W), bool)
            mask_cur[y0:y1, x0:x1] = sem_plane[y0:y1, x0:x1] == car_id
            rgb_new = _rgb_delta(rgb_plane, prev_rgb, mask_cur) if prev_rgb is not None else float("nan")
            mask_old = np.zeros((H, W), bool)
            if prev_sem is not None and prev_proj is not None:
                ox0, ox1, oy0, oy1 = _crop(prev_proj[0], prev_proj[1], W, H)
                mask_old[oy0:oy1, ox0:ox1] = prev_sem[oy0:oy1, ox0:ox1] == car_id
                rgb_old = _rgb_delta(rgb_plane, prev_rgb, mask_old)
            else:
                rgb_old = float("nan")
            verdict = _classify(sem_cur, sem_prev, near_cur, near_prev, now.get("class_in_near", 0.0))
            row = {"tick": i + 1, "frame": frame, "tick_ms": tick_ms, "proj": proj,
                   "sem_cur": sem_cur, "sem_prev": sem_prev, "near_cur": near_cur, "near_prev": near_prev,
                   "both": now.get("both_px", 0), "iou": now.get("iou", 0.0),
                   "class_in_near": now.get("class_in_near", 0.0),
                   "rgb_new": rgb_new, "rgb_old": rgb_old, "verdict": verdict,
                   "pos": (tr.location.x, tr.location.y, tr.location.z),
                   "prev_pos": (prev_tr.location.x, prev_tr.location.y, prev_tr.location.z)}
            rows.append(row)
            log(f"teleport   : #{i + 1} frame={frame} {tick_ms:.0f} ms proj={proj[0]:.1f},{proj[1]:.1f} "
                f"sem_cur={sem_cur} sem_prev={sem_prev} near_cur={near_cur} near_prev={near_prev} "
                f"both={row['both']} iou={row['iou']:.2f} class_in_near={row['class_in_near']:.2f} "
                f"rgb_new={rgb_new:.1f} rgb_old={rgb_old:.1f} -> {verdict}")
            if i == args.teleports - 1:
                _save_frame("last_teleport", rgb_plane, sem_plane, dep_plane, pal)
            prev_tr, prev_sem, prev_rgb = tr, sem_plane.copy(), rgb_plane.copy()

        same = sum(1 for r in rows if r["verdict"] == "depth=same")
        lags = sum(1 for r in rows if r["verdict"] == "depth=LAGS")
        alllag = sum(1 for r in rows if r["verdict"] == "all=LAG")
        current_sem = sum(1 for r in rows if r["sem_cur"] > max(30, 3 * r["sem_prev"]))
        complete = len(rows) == args.teleports and dropped == 0
        check("semantic plane is the tick's own render (taxi mask at the current position)",
              complete and current_sem == len(rows),
              f"{current_sem}/{args.teleports} ticks: sem_cur vs sem_prev per tick "
              f"{[(r['sem_cur'], r['sem_prev']) for r in rows]}; dropped {dropped}")
        exact = complete and same == len(rows)
        lag = complete and lags == len(rows)
        whole_lag = complete and alllag == len(rows)
        verdict = "depth is the SAME render as semantic/rgb" if exact else (
            "depth LAGS one capture behind semantic/rgb" if lag else (
                "semantic AND depth show the previous capture (consistent, but one tick behind the API)" if
                whole_lag else "INCONCLUSIVE/MIXED"))
        depth_check = f"depth, semantic and rgb are from the same render (rt_subframes={args.subframes})"
        check(depth_check, exact,
              f"{verdict}: depth=same {same}/{len(rows)}, depth=LAGS {lags}/{len(rows)}, "
              f"all=LAG {alllag}/{len(rows)}, dropped {dropped}/{args.teleports}; "
              f"per tick {[(r['tick'], r['verdict']) for r in rows]}")
        control_detected = False
        if args.negative_control:
            control_detected = complete and same == 0 and lags == len(rows)
            check("negative control: a one-capture stale depth buffer is reported as depth=LAGS",
                  control_detected,
                  f"stale depth: same {same}/{len(rows)}, LAGS {lags}/{len(rows)}, "
                  f"dropped {dropped}; the control needs every tick reported as depth=LAGS")
        rgb_ok = [r for r in rows if math.isfinite(r["rgb_new"])]
        if rgb_ok:
            check("rgb is the tick's own render (the taxi's pixels changed with its teleport)",
                  sum(1 for r in rgb_ok if r["rgb_new"] >= 8.0) >= len(rgb_ok) - 1,
                  f"rgb_new (current mask) {[round(r['rgb_new'], 1) for r in rgb_ok]}, "
                  f"rgb_old (previous mask) {[round(r['rgb_old'], 1) for r in rgb_ok]}")

        # ---- first capture after a spawn: the new actor must be in the capture of the very next tick
        if not args.skip_first_capture:
            # park the probe taxi at B, out of A's crop
            taxi.set_transform(spatialtwin.Transform(B, spatialtwin.Rotation(yaw=origin.rotation.yaw)))
            world.tick()

            def first_capture(label: str, bp, pose, class_id: int, threshold: int) -> dict:
                transform = spatialtwin.Transform(pose, spatialtwin.Rotation(yaw=origin.rotation.yaw))
                actor = world.try_spawn_actor(bp, transform)
                if actor is None:
                    check(f"first capture after {label} spawn", False, "try_spawn_actor returned None")
                    return {}
                t0 = time.perf_counter()
                frame1 = world.tick()
                ms1 = (time.perf_counter() - t0) * 1000.0
                pair1 = _frames_of(collector, ids, frame1)
                tr = actor.get_transform()
                proj = _project(spatialtwin.Location(tr.location.x, tr.location.y, tr.location.z + 0.8),
                                pair1[0][2], pair1[0][4], pair1[0][5], pair1[0][3]) if pair1 else None
                px1 = _crop_class_px(pair1[1][1], class_id, proj[0], proj[1]) \
                    if pair1 is not None and proj is not None else 0
                t0 = time.perf_counter()
                frame2 = world.tick()
                ms2 = (time.perf_counter() - t0) * 1000.0
                pair2 = _frames_of(collector, ids, frame2)
                px2 = _crop_class_px(pair2[1][1], class_id, proj[0], proj[1]) \
                    if pair2 is not None and proj is not None else 0
                # The spawn triggers a Fabric re-attach; the probe taxi (parked at B, not in this tick's changed
                # batch) must keep its drawn pose across it, or the fix trades one missing actor for another.
                taxi_tr = taxi.get_transform()
                taxi_proj = _project(spatialtwin.Location(taxi_tr.location.x, taxi_tr.location.y,
                                                        taxi_tr.location.z + 0.8),
                                     pair1[0][2], pair1[0][4], pair1[0][5], pair1[0][3]) if pair1 else None
                taxi_px1 = _crop_class_px(pair1[1][1], car_id, taxi_proj[0], taxi_proj[1]) \
                    if pair1 is not None and taxi_proj is not None else 0
                taxi_px2 = _crop_class_px(pair2[1][1], car_id, taxi_proj[0], taxi_proj[1]) \
                    if pair2 is not None and taxi_proj is not None else 0
                log(f"spawn      : {label} id={actor.id} first tick frame={frame1} {ms1:.0f} ms -> "
                    f"{px1} px; second tick frame={frame2} {ms2:.0f} ms -> {px2} px; "
                    f"probe taxi {taxi_px1} -> {taxi_px2} px; "
                    f"proj={'n/a' if proj is None else f'{proj[0]:.1f},{proj[1]:.1f}'}")
                check(f"first capture after {label} spawn contains the new actor", px1 >= threshold,
                      f"{label} id {actor.id}: first tick {px1} px (threshold {threshold}), second tick "
                      f"{px2} px; tick1 {ms1:.0f} ms, tick2 {ms2:.0f} ms")
                check(f"the parked probe taxi survives the {label} spawn's re-attach", taxi_px1 >= 500,
                      f"taxi pixels at its B crop: {taxi_px1} on the spawn tick, {taxi_px2} on the next tick")
                actor.destroy()
                for _ in range(2):
                    world.tick()
                return {"px1": px1, "px2": px2, "ms1": ms1, "ms2": ms2}

            # A second taxi2 takes a new, pre-created prim path in the pool's (kind, paint) batch (the core ignores
            # the `color` attribute for this kind: `m1add` logged the default yellow), so this is exactly the
            # conformance F3 shape: a new path -> `_pending_attach` -> the first-capture miss without the fix.
            taxi_bp = lib.find("vehicle.taxi2")
            first_capture("vehicle.taxi2", taxi_bp, A, car_id, 250)
            walker = lib.find("walker.pedestrian.0050")
            first_capture("walker.pedestrian.0050", walker, A, ped_id, 15)

        # ---- the renderer's own received state and the settle render, from its log
        time.sleep(2.0)
        text = renderer_log.read_text(errors="replace")
        wheel: dict[int, tuple] = {}
        for rec in _kv_lines(text, "m1wheel"):
            try:
                frame = int(rec.get("frame", "-1"))
                wheel[frame] = tuple(float(v) for v in rec.get("rowpos", "").split(","))
            except ValueError:
                continue
        # The core sends render.state for frame N after capture N and before capture N+1 (the conformance run's
        # `m1add frame=1619` precedes `capture 1620`), so capture F renders state F-1. The ATRK row is in the stage's
        # tile frame (x east, y up, z south); the API is (x east, y north, z up).
        align: list[float] = []
        for r in rows:
            got = wheel.get(r["frame"] - 1)
            if got is None or not all(math.isfinite(v) for v in got):
                continue
            state_api = (got[0], -got[2], got[1])
            want = r["pos"]
            d = math.dist(state_api, want)
            r["state_pos"] = state_api
            r["state_err"] = d
            align.append(d)
            log(f"state      : capture {r['frame']} renders state {r['frame'] - 1}: tile "
                f"{got[0]:.2f},{got[1]:.2f},{got[2]:.2f} -> API {state_api[0]:.2f},{state_api[1]:.2f},"
                f"{state_api[2]:.2f} vs get_transform {want[0]:.2f},{want[1]:.2f},{want[2]:.2f} -> {d:.3f} m")
        if align:
            check("the renderer's state block carries the teleport of the capture's own frame "
                  "(so a lag is in the planes, not the core's state)", max(align) <= 1.0,
                  f"{len(align)} frames, |state rowpos - API| max {max(align):.3f} m, "
                  f"median {float(np.median(align)):.3f} m")
        caps = _kv_lines(text, "m1capture")
        settle = [float(r["settle"]) for r in caps if r.get("settle") not in (None, "0", "0.0")]
        totals = [float(r["total_ms"]) for r in caps if r.get("total_ms", "").replace(".", "", 1).isdigit()]
        if settle:
            log(f"settle     : {len(settle)} captures with a settle render; {np.median(settle):.1f} ms p50 "
                f"(min {min(settle):.1f}, max {max(settle):.1f}); all capture total p50 "
                f"{np.median(totals):.1f} ms over {len(totals)}")
        else:
            log(f"settle     : no settle render in this run (the fix may be absent or nothing was pending)")

        failed = [c for c in checks if not c[1]]
        print()
        print("=== summary ===")
        print(f"{'core':<18}node tools/core/serve.mjs --port {args.port} --seed 1 --idle-fps 0")
        print(f"{'renderer':<18}{json.dumps(renderer_info)}")
        print(f"{'settings':<18}rt_subframes {args.subframes}; aa off, dlss 0; camera straight down at 55 m")
        print(f"{'depth':<18}{verdict}: same {same}/{len(rows)}, LAGS {lags}/{len(rows)}, "
              f"all=LAG {alllag}/{len(rows)}, dropped {dropped}/{args.teleports}")
        for r in rows:
            print(f"  tick {r['tick']} frame {r['frame']}: sem {r['sem_cur']}/{r['sem_prev']} "
                  f"near {r['near_cur']}/{r['near_prev']} iou {r['iou']:.2f} class_in_near "
                  f"{r['class_in_near']:.2f} rgb_new {r['rgb_new']:.1f} -> {r['verdict']}")
        print(f"{'checks':<18}{len(checks) - len(failed)}/{len(checks)} passed")
        print()
        if args.negative_control:
            other_failed = [c for c in failed
                            if c[0] != depth_check and not c[0].startswith("negative control:")]
            if control_detected and not other_failed:
                print("RESULT: negative control passed — stale depth was reported as depth=LAGS on every tick")
                return 0
            print("RESULT: negative control FAILED — the classifier did not report the injected stale depth",
                  file=sys.stderr)
            for name, _, detail in (failed or other_failed):
                print(f"  FAIL {name}: {detail}", file=sys.stderr)
            return 1
        if failed:
            print(f"RESULT: {len(failed)} of {len(checks)} checks FAILED", file=sys.stderr)
            for name, _, detail in failed:
                print(f"  FAIL {name}: {detail}", file=sys.stderr)
            return 1
        print(f"RESULT: all {len(checks)} checks passed")
        return 0
    finally:
        tail = _container_log_tail(args.container) if "args" in locals() else ""
        if api is not None:
            try:
                api.close()
            except Exception:                                  # noqa: BLE001
                pass
        _docker("stop", "-t", "60", args.container, check=False)
        _docker("rm", "-f", args.container, check=False)
        _stop_process(core)
        log(f"stopped    : container {args.container}, core pid {core.pid if core else '?'}")
        if tail and ("failed" in (tail or "")):
            print(f"--- renderer log tail ---\n{tail}")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
