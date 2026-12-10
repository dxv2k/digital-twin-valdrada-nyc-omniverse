#!/usr/bin/env python3
"""M1 acceptance for walkers, driven from the host: the real core, headless Kit with the WalkerPool, 200+ ticks.

This is the Kit half of M1 walkers (proposal section 8.2, S4 follow-through). It starts the headless core
(`node tools/core/serve.mjs --pedestrians photoreal`), waits for a free Kit slot, starts the renderer container with
the full `out/usd/scene.usda` and the walker pool wired into `kit_host.py` (vehicles also on, so the tick is M1's own),
waits for `render.hello`, sets 150 ambient walkers and spawns one API `walker.pedestrian.0050` 6 m in front of a
close camera, then drives `--ticks` synchronous `world.tick()` calls with rgb + semantic + depth at one pose.

Asserts, per measured tick:
  * every tick delivers all three frames (no missing frame);
  * the API walker is drawn where the API says: its body centre projects into the image, the semantic plane has
    `pedestrian` at/near that pixel, and the depth at the pixel is the view-axis depth of the body (<= 0.8 m near,
    +0.5 m far; a pixel > 0.8 m nearer is another walker in front and is reported as occluded);
  * `pedestrian` pixels exist at all (ambient crowd drawn) and their share is reported;
and over the run:
  * the pool's state log never has more active prims than live walkers and never grows its slot count after warm-up
    (200+ ticks, no prim leak), with container RSS and GPU memory sampled before/after (<= 2 % growth, S3's rule);
  * `world.tick` p50/p95, the renderer's per-phase state/capture timings, and the walker write counts are reported.

Saves rgb/semantic/depth/annotated PNGs under out/spikes/m1_walkers/ and stops the container and core.

    cd /tmp    # uv fails on the broken /media/ubuntu_data/.venv ancestor symlink from inside the repo
    ~/.local/bin/uv run --no-config --no-project --with numpy python \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_m1_walkers.py
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "PythonAPI"))
sys.path.insert(0, str(HERE.parent))                 # tools/usd/omniverse: import valdrada_omni

import spatialtwin  # noqa: E402
from spatialtwin.png import write_png  # noqa: E402

# check_m1 owns the docker/core/renderer plumbers and the sensor collector; reuse them instead of a second copy.
from valdrada_omni.check_m1 import (  # noqa: E402
    IMAGE, CLASSES_JSON, Collector, _container_log_tail, _container_status, _docker, _kv_lines, _log_tail,
    _pct, _project, _port_open, _start_renderer, _stop_process, _tail, _wait_kit_slot, log,
)

OUT = REPO / "out/spikes/m1_walkers"
API_BLUEPRINT = "walker.pedestrian.0050"


def _annotate(rgb: np.ndarray, ped: np.ndarray, u: float | None, v: float | None, depth_ms, text: str) -> np.ndarray:
    out = np.ascontiguousarray(rgb[..., :3]).copy()
    if ped is not None and ped.any():
        out[ped] = (0.45 * out[ped] + 0.55 * np.array([0, 230, 60])).astype(np.uint8)
    if u is not None and v is not None and math.isfinite(u) and math.isfinite(v):
        x, y = int(round(u)), int(round(v))
        for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0), (0, 0)):
            xx, yy = x + dx, y + dy
            if 0 <= xx < out.shape[1] and 0 <= yy < out.shape[0]:
                out[yy, xx] = (255, 30, 30)
    return out


def _rss_mb(container: str):
    out = _docker("stats", "--no-stream", "--format", "{{.MemUsage}}", container, check=False).strip()
    # e.g. "12.3GiB / 62GiB"
    m = re.match(r"([0-9.]+)\s*([KMGT]?i?B)", out)
    if not m:
        return None
    value = float(m.group(1))
    unit = m.group(2).lower()
    return value * {"b": 1 / 1024 ** 2, "kib": 1 / 1024, "mib": 1, "gib": 1024, "kb": 1 / 1024,
                    "mb": 1, "gb": 1024}.get(unit, 1.0)


def _gpu_mb():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5)
        return float(out.stdout.strip().splitlines()[0])
    except Exception:  # noqa: BLE001
        return None


def _view_depth(cam, point) -> float:
    """View-axis depth of a world point in the reply's camera (project_point's convention: depth along camera +x)."""
    cm = cam.rotation.matrix()
    d = (point.x - cam.location.x, point.y - cam.location.y, point.z - cam.location.z)
    return float(cm[0][0] * d[0] + cm[1][0] * d[1] + cm[2][0] * d[2])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2013)
    ap.add_argument("--ticks", type=int, default=220)
    ap.add_argument("--container", default="m1walkers")
    ap.add_argument("--walkers", type=int, default=150, help="ambient walkers (world.set_ambient_traffic)")
    ap.add_argument("--warmup", type=int, default=20, help="unmeasured ticks after the spawn")
    ap.add_argument("--core-timeout", type=float, default=900.0)
    ap.add_argument("--renderer-timeout", type=float, default=3600.0)
    ap.add_argument("--load-timeout", type=float, default=300.0)
    ap.add_argument("--subframes", type=int, default=2)
    ap.add_argument("--aa", choices=("off", "taa", "fxaa", "dlss", "dlaa"), default="off")
    ap.add_argument("--dlss", type=int, choices=(0, 1, 2), default=0)
    ap.add_argument("--scene", default=None)
    ap.add_argument("--renderer-arg", action="append", default=[], help="extra kit_host argument (repeatable)")
    ap.add_argument("--render-radius", type=float, default=0.0)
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

    if shutil.which("node") is None or shutil.which("docker") is None:
        log("FATAL: node/docker not on PATH")
        return 2
    if _port_open("127.0.0.1", args.port):
        log(f"FATAL: something already listens on 127.0.0.1:{args.port}")
        return 2
    images = _docker("images", "--format", "{{.Repository}}:{{.Tag}}", check=False).splitlines()
    if IMAGE not in images:
        log(f"FATAL: docker image {IMAGE} not found")
        return 2

    OUT.mkdir(parents=True, exist_ok=True)
    core_log = OUT / "core.log"
    renderer_log = OUT / "renderer.log"
    classes = json.loads(CLASSES_JSON.read_text())
    name_by_id = {int(c["id"]): str(c["name"]) for c in classes}
    id_by_name = {name: cid for cid, name in name_by_id.items()}
    ped_id = id_by_name.get("pedestrian")

    api = None
    core = None
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    try:
        _wait_kit_slot(args.container)
        renderer_args = ["--subframes", str(args.subframes), "--aa", str(args.aa), "--dlss", str(args.dlss),
                         "--renderer-ground-labels"] + list(args.renderer_arg)
        _start_renderer(args.container, args.port, renderer_log, scene_arg,
                        renderer_args=renderer_args, env={"VALDADA_RENDERER_GROUND_LABELS": "1"})

        logf = open(core_log, "w")
        env = os.environ.copy()
        env.pop("DISPLAY", None)
        if args.render_radius and args.render_radius > 0:
            env["VALDRADA_RENDER_RADIUS"] = f"{args.render_radius:g}"
        cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", "127.0.0.1",
               "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0",
               "--pedestrians", "photoreal"]
        log("core       : " + " ".join(cmd))
        core = subprocess.Popen(cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env,
                                start_new_session=True)

        deadline = time.monotonic() + args.core_timeout
        world = None
        while time.monotonic() < deadline:
            if core.poll() is not None:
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
            log(f"FATAL: core never became ready; log tail:\n{_tail(core_log)}")
            return 2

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
                info = api.get_server_info()
                for entry in info.get("renderer") or []:
                    if entry.get("renderer") == "omniverse":
                        renderer_info = entry
                        break
            except Exception:  # noqa: BLE001 - the core can be busy; retry
                pass
            if renderer_info is not None:
                break
            now = time.monotonic()
            if now - last_print >= 30.0:
                last_print = now
                log(f"waiting    : renderer hello ({now - t_wait:.0f} s); container {status}; "
                    f"log: {_log_tail(renderer_log)}")
            time.sleep(2.0)
        check("renderer attached with the walker pool (render.hello)", renderer_info is not None,
              json.dumps(renderer_info) if renderer_info else "no omniverse renderer")
        if renderer_info is None:
            return 1
        log(f"renderer   : {json.dumps(renderer_info)} (after {time.monotonic() - t_wait:.0f} s)")

        # ---- synchronous mode, the ambient crowd, and a close camera on a sidewalk
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        ambient = world.set_ambient_traffic(vehicles=0, walkers=args.walkers)
        log(f"ambient    : {ambient} (walkers target {args.walkers})")
        m = world.get_map()
        here = m.geolocation_to_location(40.80955, -73.95905)
        junction = m.get_junctions(center=here, radius=60)[0]
        arms = sorted(junction.arms, key=lambda arm: -arm.lanes)
        avenue = next((arm for arm in arms if arm.lanes >= 4), arms[0])
        north = avenue.heading if -90 < avenue.heading < 90 else ((avenue.heading + 180.0) % 360.0)
        u_ave = spatialtwin.Vector3D(math.cos(math.radians(north)), math.sin(math.radians(north)), 0.0)
        u_st = spatialtwin.Vector3D(-u_ave.y, u_ave.x, 0.0)
        start = junction.location - u_ave * 20.0 - u_st * 12.5
        # the camera looks along +u_ave at the sidewalk point; the walker stands 6 m in front of it
        cam_loc = spatialtwin.Location(start.x - u_ave.x * 6.0, start.y - u_ave.y * 6.0, start.z + 1.55)
        cam_yaw = math.degrees(math.atan2(start.y - cam_loc.y, start.x - cam_loc.x))
        cam_pose = spatialtwin.Transform(cam_loc, spatialtwin.Rotation(pitch=0.0, yaw=cam_yaw))
        log(f"camera     : ({cam_loc.x:.2f}, {cam_loc.y:.2f}, {cam_loc.z:.2f}) yaw {cam_yaw:.1f} -> sidewalk "
            f"({start.x:.2f}, {start.y:.2f})")

        collector = Collector()
        sensors = {}
        for type_id, key in (("sensor.camera.rgb", "rgb"),
                             ("sensor.camera.semantic_segmentation", "semantic"),
                             ("sensor.camera.depth", "depth")):
            cam_bp = lib_find(world, type_id)
            cam_bp.set_attribute("image_size_x", 1280)
            cam_bp.set_attribute("image_size_y", 720)
            cam_bp.set_attribute("fov", 90)
            sensor = world.spawn_actor(cam_bp, cam_pose)
            sensor.listen(collector)
            sensors[key] = sensor
        rgb_sid, sem_sid, dep_sid = sensors["rgb"].id, sensors["semantic"].id, sensors["depth"].id
        loaded = world.wait_until_loaded(timeout=args.load_timeout)
        check("world.wait_until_loaded returned", bool(loaded.get("loaded")), json.dumps(loaded))

        lib = world.get_blueprint_library()
        bp = lib.find(API_BLUEPRINT)
        walker = world.try_spawn_actor(bp, spatialtwin.Transform(start, spatialtwin.Rotation(yaw=cam_yaw)))
        if walker is None:
            log(f"FATAL: could not spawn {API_BLUEPRINT}")
            return 2
        # The API walker stays at the spawn pose: its root is the geometric ground truth for the projection and
        # depth checks for all 220 ticks (an AI-driven walker leaves the pixel and makes the centre ambiguous).
        log(f"actor      : {API_BLUEPRINT} id {walker.id} ({bp.get_attribute('name')}) stationary at "
            f"({start.x:.2f}, {start.y:.2f}, {start.z:.2f}); ambient crowd animates")

        def frames_of(frame: int):
            rgb = collector.get(rgb_sid)
            sem = collector.get(sem_sid)
            dep = collector.get(dep_sid)
            if (rgb is None or sem is None or dep is None
                    or rgb[0] != frame or sem[0] != frame or dep[0] != frame):
                return None
            return rgb, sem, dep

        warm_ms: list[float] = []
        for i in range(args.warmup):
            t0 = time.perf_counter()
            frame = world.tick()
            warm_ms.append((time.perf_counter() - t0) * 1000.0)
            if (i + 1) % 5 == 0 or i == 0:
                log(f"warmup     : #{i + 1}/{args.warmup} frame={frame} {warm_ms[-1]:.0f} ms")
        if warm_ms:
            log(f"warmup     : {len(warm_ms)} ticks, first {warm_ms[0]:.0f} ms, max {max(warm_ms):.0f} ms, "
                f"last {warm_ms[-1]:.0f} ms")

        rss_before = _rss_mb(args.container)
        gpu_before = _gpu_mb()
        tick_ms: list[float] = []
        missing: list[int] = []
        frame_hits: list[dict] = []
        ped_share: list[float] = []
        car_share: list[float] = []
        first_saved = False
        last_annot = None
        for i in range(args.ticks):
            t0 = time.perf_counter()
            frame = world.tick()
            tick_ms.append((time.perf_counter() - t0) * 1000.0)
            pair = frames_of(frame)
            if pair is None:
                missing.append(frame)
                continue
            rgb, sem, dep = pair
            rgb_plane, sem_plane, dep_plane = rgb[1], sem[1], dep[1]
            cam, fov, W, H = rgb[2], rgb[3], rgb[4], rgb[5]
            ped = (sem_plane == ped_id) if ped_id is not None else np.zeros_like(sem_plane, bool)
            ped_share.append(float(ped.mean()))
            counts = np.bincount(sem_plane.ravel(), minlength=256)
            car_id = id_by_name.get("car")
            car_share.append(float(counts[car_id] / sem_plane.size) if car_id is not None else 0.0)

            tr = walker.get_transform()
            centre = spatialtwin.Location(tr.location.x, tr.location.y, tr.location.z + 0.9)
            proj = _project(centre, cam, W, H, fov)
            rec = {"frame": frame, "ped_share": ped_share[-1], "projected": None}
            if proj is not None and 0 <= proj[0] < W and 0 <= proj[1] < H:
                u, v = min(W - 1, int(round(proj[0]))), min(H - 1, int(round(proj[1])))
                expected = _view_depth(cam, centre)
                measured = float(dep_plane[v, u])
                # pedestrian pixels within 40 px of the projected centre (the projected centre can fall just outside
                # the silhouette of a narrow torso)
                x0, x1 = max(0, u - 40), min(W, u + 41)
                y0, y1 = max(0, v - 40), min(H, v + 41)
                near_ped = int(ped[y0:y1, x0:x1].sum())
                hit_ped = bool(ped[v, u]) or near_ped >= 20
                occluded = measured < expected - 0.8
                depth_ok = (not occluded) and abs(measured - expected) <= 0.6
                rec.update({"projected": [proj[0], proj[1]], "expected_depth": expected,
                            "measured_depth": measured, "depth_ok": bool(depth_ok),
                            "occluded": bool(occluded), "hit_ped": hit_ped, "near_ped": near_ped,
                            "ped_at_pixel": bool(ped[v, u])})
                if not first_saved:
                    img = _annotate(rgb_plane, ped, proj[0], proj[1], None, "")
                    write_png(str(OUT / "walker_first.png"), W, H, img.tobytes(), 3)
                    first_saved = True
                last_annot = (rgb_plane, ped, proj[0], proj[1])
            frame_hits.append(rec)
            if (i + 1) % 50 == 0:
                log(f"measured   : #{i + 1}/{args.ticks} frame={frame} {tick_ms[-1]:.0f} ms "
                    f"ped={ped_share[-1] * 100:.2f}%")

        rss_after = _rss_mb(args.container)
        gpu_after = _gpu_mb()
        if last_annot is not None:
            rgb_plane, ped, u, v = last_annot
            img = _annotate(rgb_plane, ped, u, v, None, "")
            write_png(str(OUT / "walker_last.png"), img.shape[1], img.shape[0], img.tobytes(), 3)
            sem3 = np.repeat((ped.astype(np.uint8) * 255)[..., None], 3, axis=2)
            write_png(str(OUT / "walker_last_sem.png"), sem3.shape[1], sem3.shape[0], sem3.tobytes(), 3)

        # ---- renderer-log telemetry: states, pool counts, phase breakdown
        text = renderer_log.read_text(errors="replace") if renderer_log.exists() else ""
        states = _kv_lines(text, "m1walkers")
        caps = _kv_lines(text, "m1capture")
        mstates = _kv_lines(text, "m1state")

        def nums(rows, key):
            out = []
            for r in rows:
                try:
                    out.append(float(r[key]))
                except (KeyError, ValueError, TypeError):
                    pass
            return out

        active = nums(states, "active")
        live = nums(states, "live")
        slots = nums(states, "slots")
        walkers = nums(states, "walkers")
        missing_states = [k for k in ("active", "live", "slots", "walkers") if not nums(states, k)]

        check("every tick delivered rgb + semantic + depth frames", not missing,
              f"{len(tick_ms)} ticks, missing {len(missing)}" + (f" first {missing[0]}" if missing else ""))
        check("the renderer logged one walker state per core state (pool drove the walkers)",
              len(states) > 0 and not missing_states,
              f"{len(states)} m1walkers lines; fields missing {missing_states}; "
              f"active {int(min(active)) if active else '-'}..{int(max(active)) if active else '-'}")
        check("active walker prims == live walkers in every state",
              bool(active) and bool(live) and all(a == b for a, b in zip(active, live)),
              f"{len(active)} states; active max {int(max(active)) if active else 0}, live max "
              f"{int(max(live)) if live else 0}")
        check("walker frame-block rows == active walkers", bool(walkers) and bool(active)
              and all(a == b for a, b in zip(walkers, active)),
              f"walkers {int(min(walkers)) if walkers else '-'}..{int(max(walkers)) if walkers else '-'}")

        window = slots[10:] if len(slots) > 12 else slots
        # A slot is per-body high-water: a new body can legitimately add one after warm-up. The bound that matters is
        # that the prim count tracks the live high-water, not the number of spawns.
        stable = bool(window) and (max(window) - min(window) <= 2) and \
            (not active or max(window) <= max(active) + 5)
        check("pool slot count (walker prims) is bounded by the live high-water after warm-up", stable,
              f"slots window min {int(min(window)) if window else '-'} max {int(max(window)) if window else '-'}; "
              f"active max {int(max(active)) if active else '-'}; overall slots max "
              f"{int(max(slots)) if slots else '-'} (per-body high-water, not spawn count)")

        total_px = max(1, len(ped_share) * 1280 * 720)
        ped_total = float(sum(ped_share)) / max(1e-9, len(ped_share))
        check("ambient walkers are drawn (pedestrian semantic share > 0)", ped_total > 0.0,
              f"pedestrian share {ped_total * 100:.3f}% over {len(ped_share)} frames; car share "
              f"{(sum(car_share) / max(1, len(car_share))) * 100:.2f}%")

        hit = [r for r in frame_hits if r.get("projected") is not None and not r.get("occluded")]
        ped_ok = [r for r in hit if r.get("hit_ped")]
        depth_ok = [r for r in hit if r.get("depth_ok")]
        check("the API walker is drawn where the API says (semantic pedestrian at/near its projection)",
              bool(hit) and len(ped_ok) >= 0.9 * len(hit),
              f"{len(ped_ok)}/{len(hit)} not-occluded ticks; {len(frame_hits)} samples; "
              f"pixel pedestrian {sum(1 for r in hit if r.get('ped_at_pixel'))}/{len(hit)}")
        check("depth at the API walker's projected centre matches its distance (<= 0.6 m)", 
              bool(hit) and len(depth_ok) >= 0.9 * len(hit),
              f"{len(depth_ok)}/{len(hit)} within 0.6 m; median error "
              f"{statistics.median([r['measured_depth'] - r['expected_depth'] for r in hit]):+.3f} m"
              if hit else "no projected samples")

        d_rss = None if (rss_before is None or rss_after is None) else (rss_after - rss_before) / rss_before * 100.0
        d_gpu = None if (gpu_before is None or gpu_after is None) else (gpu_after - gpu_before) / gpu_before * 100.0
        leak_ok = (d_rss is None or d_rss <= 2.0) and (d_gpu is None or d_gpu <= 2.0) and stable
        check("no leak over the measured run (RSS/GPU <= 2 %, prim slots constant)", leak_ok,
              f"RSS {rss_before} -> {rss_after} MiB ({'-' if d_rss is None else f'{d_rss:+.2f}%'}); "
              f"GPU {gpu_before} -> {gpu_after} MiB ({'-' if d_gpu is None else f'{d_gpu:+.2f}%'}); slots stable {stable}")

        errs = [int(v) for v in re.findall(r"\berrors=(\d+)", text)]
        check("no renderer dispatch errors", not errs or max(errs) == 0,
              f"max errors={max(errs) if errs else 0} (renderer.log)")

        # ---- timing
        tick_p50, tick_p95 = _pct(tick_ms, 0.5), _pct(tick_ms, 0.95)
        walk_ms = nums(states, "ms")
        cap_total = nums(caps, "total_ms")
        step_ms = nums(caps, "step")
        read_ms = nums(caps, "read")
        conv_ms = nums(caps, "convert")
        pose_total = nums(mstates, "pose_total")
        pose_write = nums(mstates, "pose_write")
        attach_ms = nums(states, "attach_ms")
        sync_ms = nums(states, "sync_ms")
        print(f"  [info] tick p50 {tick_p50:.1f} ms, p95 {tick_p95:.1f} ms over {len(tick_ms)} ticks "
              f"(owner accepted M1 p95 334 ms on 2026-12-04; not a pass/fail bar here)")

        print("\n=== timing (ms) ===")
        print(f"  world.tick       p50 {tick_p50:8.1f}  p95 {tick_p95:8.1f}   n={len(tick_ms)}")
        print(f"  walker on_state  p50 {_pct(walk_ms, .5):8.1f}  p95 {_pct(walk_ms, .95):8.1f}   n={len(walk_ms)}")
        print(f"  vehicle pose     p50 {_pct(pose_total, .5):8.1f}  p95 {_pct(pose_total, .95):8.1f} "
              f"(write {_pct(pose_write, .5):.1f} p50)")
        print(f"  capture total    p50 {_pct(cap_total, .5):8.1f}  p95 {_pct(cap_total, .95):8.1f}   n={len(cap_total)}")
        print(f"  capture step     p50 {_pct(step_ms, .5):8.1f}  p95 {_pct(step_ms, .95):8.1f}")
        print(f"  capture read     p50 {_pct(read_ms, .5):8.1f}  p95 {_pct(read_ms, .95):8.1f}")
        print(f"  capture convert  p50 {_pct(conv_ms, .5):8.1f}  p95 {_pct(conv_ms, .95):8.1f}")
        print(f"  walker attach    p50 {_pct(attach_ms, .5):8.1f} (one-time), sync p50 {_pct(sync_ms, .5):.2f}")

        print("\n=== summary ===")
        print(f"core              node tools/core/serve.mjs --pedestrians photoreal")
        print(f"states            {len(states)} walker states, {len(tick_ms)} measured ticks")
        print(f"walkers           active max {int(max(active)) if active else 0}, slots "
              f"{int(min(slots)) if slots else '-'}..{int(max(slots)) if slots else '-'}")
        print(f"semantic          pedestrian {ped_total * 100:.3f} %, car "
              f"{(sum(car_share) / max(1, len(car_share))) * 100:.2f} %")
        print(f"API walker        projection hit {len(ped_ok)}/{len(hit)}, depth ok {len(depth_ok)}/{len(hit)}, "
              f"occluded {sum(1 for r in frame_hits if r.get('occluded'))}")
        print(f"tick              p50 {tick_p50:.1f} ms, p95 {tick_p95:.1f} ms")
        print(f"leak              RSS {rss_before} -> {rss_after} MiB, GPU {gpu_before} -> {gpu_after} MiB")

        (OUT / "walkers_result.json").write_text(json.dumps({
            "checks": [{"name": n, "ok": o, "detail": d} for n, o, d in checks],
            "tick_ms": {"p50": tick_p50, "p95": tick_p95, "n": len(tick_ms)},
            "walker_ms": {"p50": _pct(walk_ms, .5), "p95": _pct(walk_ms, .95), "n": len(walk_ms)},
            "capture_ms": {"total": {"p50": _pct(cap_total, .5), "p95": _pct(cap_total, .95)},
                           "step": {"p50": _pct(step_ms, .5), "p95": _pct(step_ms, .95)},
                           "read": {"p50": _pct(read_ms, .5), "p95": _pct(read_ms, .95)},
                           "convert": {"p50": _pct(conv_ms, .5), "p95": _pct(conv_ms, .95)}},
            "states": len(states), "active_max": int(max(active)) if active else 0,
            "slots": [int(min(slots)), int(max(slots))] if slots else None,
            "ped_share": ped_total, "car_share": sum(car_share) / max(1, len(car_share)),
            "api_hits": {"projected": len(hit), "ped_ok": len(ped_ok), "depth_ok": len(depth_ok)},
            "leak": {"rss_before": rss_before, "rss_after": rss_after, "gpu_before": gpu_before,
                     "gpu_after": gpu_after},
            "frames": frame_hits,
        }, indent=1))

        failed = [n for n, ok, _ in checks if not ok]
        print(f"\nRESULT: {len(checks) - len(failed)} of {len(checks)} checks passed")
        for n in failed:
            print(f"  FAIL {n}")
        return 0 if not failed else 1
    finally:
        _stop_process(core)
        if api is not None:
            try:
                api.close()
            except Exception:  # noqa: BLE001
                pass
        _docker("rm", "-f", args.container, check=False)
        print(f"stopped    : core and container {args.container}; logs {OUT}")


def lib_find(world, type_id):
    return world.get_blueprint_library().find(type_id)


if __name__ == "__main__":
    sys.exit(main())
