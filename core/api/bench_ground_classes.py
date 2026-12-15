# The ground-class fill's bench and bit-identity check (core/api/render.py ground_classes,
# docs/specs/render-protocol.md section 11): the pre-change reference function vs ground_classes across 8 views.
#
#   python core/api/bench_ground_classes.py [--reps 20] [--seed 1] [--views <regex>] [--json out.json]

from __future__ import annotations

import json
import math
import re
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from core.env.runtime import set_query
set_query("shot=1&hud=0&life=0&clean=1")

from core.api.render import ground_classes, ground_classes_cache_clear
from core.sim.world import create_world
from sim.shared.geo import unproject
from sim.shared.math3d import Object3D, Quat, Vec3

GROUND_TOL = 0.3
KERB_STEP = 0.06
EDGE = 8.0
KIND_CLASS = {
    "asphalt": 3, "sidewalk": 4, "busred": 10, "gutter": 11,
    "brick": 13, "plaza": 13, "path": 14, "gravel": 14, "grass": 16, "grassU": 16,
}
TERRAIN_CLASS = 15
TILE = 512.0


def _opt(argv: list[str], k: str, d: str | None = None) -> str | None:
    flag = "--" + k
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv):
            return argv[i + 1]
    return d


def ground_classes_ref(
    sem: bytearray | np.ndarray,
    depth: np.ndarray,
    w: int,
    h: int,
    camera: dict[str, Any],
    depth_max: float,
    streamer: Any,
) -> int:
    q = Quat(camera["quat"][0], camera["quat"][1], camera["quat"][2], camera["quat"][3])
    r = Vec3(1.0, 0.0, 0.0).apply_quaternion(q)
    u = Vec3(0.0, 1.0, 0.0).apply_quaternion(q)
    f = Vec3(0.0, 0.0, -1.0).apply_quaternion(q)
    aspect = camera.get("aspect") or (w / h)
    tan_x = math.tan((camera["fov_y_deg"] * math.pi) / 360.0) * aspect
    tan_y = (tan_x * h) / w
    px, py, pz = camera["pos"]
    far = depth_max * 0.999

    def edge_of(x: float, z: float) -> tuple[int, int, int, int]:
        ix = math.floor(x / TILE)
        iz = math.floor(z / TILE)
        fx = x - ix * TILE
        fz = z - iz * TILE
        return (
            ix, iz,
            -1 if fx < EDGE else (1 if fx > TILE - EDGE else 0),
            -1 if fz < EDGE else (1 if fz > TILE - EDGE else 0),
        )

    def info(x: float, z: float) -> dict[str, Any] | None:
        return streamer.surface_info_at(x, z, 0.3)

    def across(x: float, z: float, y: float) -> dict[str, Any] | None:
        _, _, dx, dz = edge_of(x, z)
        if not dx and not dz:
            return None
        d_step = 0.5
        while d_step <= EDGE + 1.0:
            offsets = ((d_step, 0.0), (-d_step, 0.0)) if dx else ((0.0, d_step), (0.0, -d_step))
            for ox, oz in offsets:
                t = info(x + ox, z + oz)
                if t and abs(y - t["y"]) < GROUND_TOL:
                    return t
            d_step += 0.5
        return None

    depth_l = depth.tolist()
    n = 0
    ci0 = None
    cj0 = None
    s0 = None
    nb0: tuple = ()
    mixed0 = False

    for j in range(h):
        ny = (1.0 - (2.0 * (j + 0.5)) / h) * tan_y
        row_off = j * w
        for i in range(w):
            k = row_off + i
            if sem[k] != 0:
                continue
            d = depth_l[k]
            if not (d > 0.0) or d >= far:
                continue
            nx = ((2.0 * (i + 0.5)) / w - 1.0) * tan_x
            x = px + d * (f.x + nx * r.x + ny * u.x)
            y = py + d * (f.y + nx * r.y + ny * u.y)
            z = pz + d * (f.z + nx * r.z + ny * u.z)
            ci = math.floor(x * 20.0)
            cj = math.floor(z * 20.0)
            if ci != ci0 or cj != cj0:
                ci0 = ci
                cj0 = cj
                s0 = info(x, z) or across(x, z, y)
                nb0 = (info(x + 0.5, z), info(x - 0.5, z), info(x, z + 0.5), info(x, z - 0.5))
                mixed0 = any(t and (not s0 or t["kind"] != s0["kind"]) for t in nb0)
            s = s0
            dy = abs(y - s["y"]) if s else math.inf
            if mixed0 or dy > KERB_STEP:
                for t in nb0:
                    if t and abs(y - t["y"]) < dy - KERB_STEP / 3.0:
                        s = t
                        dy = abs(y - t["y"])
            c = 0
            if s and dy < GROUND_TOL:
                c = KIND_CLASS.get(s["kind"], 0)
            else:
                g = streamer.terrain_at(x, z)
                if g is not None and math.isfinite(g) and abs(y - g) < GROUND_TOL:
                    c = TERRAIN_CLASS
            if c:
                sem[k] = c
                n += 1
    return n


def main(argv: list[str]) -> int:
    reps = int(_opt(argv, "reps", "20") or "20")
    seed = int(_opt(argv, "seed", "1") or "1")
    vf_s = _opt(argv, "views", None)
    view_filter = re.compile(vf_s) if vf_s else None
    json_out = _opt(argv, "json", None)

    W = create_world(seed=seed)
    LAT0 = 40.7831
    LON0 = -73.9712
    M_LAT = 111132.0
    M_LON = 111320.0 * math.cos((LAT0 * math.pi) / 180.0)
    SX = (-73.95905 - LON0) * M_LON
    SZ = -(40.80955 - LAT0) * M_LAT

    lon, lat = unproject(SX, SZ)
    lon2, lat2 = unproject(SX, SZ - 200.0)
    lonA, latA = unproject(SX - 1.0, SZ - 1.0)
    lonB, latB = unproject(SX + 1.0, SZ + 1.0)
    W.set_path({
        "duration": 1e6,
        "ease": 0,
        "keys": [
            {"p": [lon, lat, 30], "look": [lon2, lat2, 0]},
            {"p": [lonA, latA, 30], "look": [lonB, latB, 0]},
        ],
    })
    t_load = time.perf_counter()
    W.step(0.0)
    load_s = time.perf_counter() - t_load
    ST = W.streamer
    anchor = ST.surface_info_at(SX, SZ, 0.3)
    GROUND_Y = float(anchor["y"]) if anchor else float(ST.terrain_at(SX, SZ))
    print(
        f"[bench_ground_classes] world: {ST.stats['near']} tiles round ({SX:.1f}, {SZ:.1f}) in {load_s:.1f} s; "
        f"surface {anchor['kind'] + ' @ ' + str(round(anchor['y'], 3)) if anchor else 'none'}, terrain {ST.terrain_at(SX, SZ)}"
    )

    WIDTH = 1280
    HEIGHT = 720
    DEPTH_MAX = 20000.0
    views = [
        {"name": "3m top", "height": 3, "yaw": 0, "pitch": -89.5, "reps": reps},
        {"name": "3m top, 531k unlabelled", "height": 3, "yaw": 0, "pitch": -89.5, "labelledRows": 305, "reps": reps},
        {"name": "25m top", "height": 25, "yaw": 0, "pitch": -89.5, "reps": reps},
        {"name": "80m top", "height": 80, "yaw": 0, "pitch": -89.5, "reps": min(reps, 5)},
        {"name": "3m across the intersection (yaw 45, pitch -20)", "height": 3, "yaw": 45, "pitch": -20, "reps": reps},
        {"name": "3m across the intersection (yaw 135, pitch -12), sky", "height": 3, "yaw": 135, "pitch": -12, "skyRows": 60, "reps": reps},
        {"name": "3m rough depth (2% noise), sky", "height": 3, "yaw": 30, "pitch": -35, "skyRows": 20, "noise": 0.02, "reps": reps},
        {"name": "25m along the street (yaw 200, pitch -10)", "height": 25, "yaw": 200, "pitch": -10, "reps": min(reps, 5)},
    ]
    if view_filter is not None:
        views = [V for V in views if view_filter.search(V["name"])]

    def camera_at(height: float, yaw: float, pitch: float) -> dict[str, Any]:
        o = Object3D()
        o.position.set(SX, GROUND_Y + height, SZ)
        o.rotation.order = "YXZ"
        o.rotation.y = (yaw * math.pi) / 180.0
        o.rotation.x = (pitch * math.pi) / 180.0
        o.sync_quat_from_rotation()
        o.update_matrix_world()
        q = o.quaternion
        return {"pos": [SX, GROUND_Y + height, SZ], "quat": [q.x, q.y, q.z, q.w], "fov_y_deg": 58.0, "aspect": WIDTH / HEIGHT}

    def depth_plane(camera: dict[str, Any], sky_rows: int = 0, noise: float = 0.0) -> np.ndarray:
        q = Quat(camera["quat"][0], camera["quat"][1], camera["quat"][2], camera["quat"][3])
        r = Vec3(1.0, 0.0, 0.0).apply_quaternion(q)
        u = Vec3(0.0, 1.0, 0.0).apply_quaternion(q)
        f = Vec3(0.0, 0.0, -1.0).apply_quaternion(q)
        tan_x = math.tan((camera["fov_y_deg"] * math.pi) / 360.0) * camera["aspect"]
        tan_y = (tan_x * HEIGHT) / WIDTH
        d = np.empty(WIDTH * HEIGHT, dtype=np.float32)
        rs = 12345
        for j in range(HEIGHT):
            ny = (1.0 - (2.0 * (j + 0.5)) / HEIGHT) * tan_y
            for i in range(WIDTH):
                nx = ((2.0 * (i + 0.5)) / WIDTH - 1.0) * tan_x
                dy = f.y + nx * r.y + ny * u.y
                v = (camera["pos"][1] - GROUND_Y) / -dy if dy < -1e-3 else DEPTH_MAX
                if noise:
                    rs = (rs * 1103515245 + 12345) & 0x7FFFFFFF
                    v *= 1.0 + noise * (rs / 0x7FFFFFFF - 0.5)
                if not (v > 0.0) or v >= DEPTH_MAX * 0.999:
                    v = DEPTH_MAX
                d[j * WIDTH + i] = v
        for j in range(min(sky_rows or 0, HEIGHT)):
            d[j * WIDTH : (j + 1) * WIDTH] = DEPTH_MAX
        return d

    def blank_sem(labelled_rows: int = 0) -> bytearray:
        s = bytearray(WIDTH * HEIGHT)
        rows = min(labelled_rows or 0, HEIGHT)
        if rows:
            s[: rows * WIDTH] = b"\x04" * (rows * WIDTH)
        return s

    def world_at(camera: dict[str, Any], i: int, j: int, d: float) -> tuple[float, float, float]:
        q = Quat(camera["quat"][0], camera["quat"][1], camera["quat"][2], camera["quat"][3])
        r = Vec3(1.0, 0.0, 0.0).apply_quaternion(q)
        u = Vec3(0.0, 1.0, 0.0).apply_quaternion(q)
        f = Vec3(0.0, 0.0, -1.0).apply_quaternion(q)
        tan_x = math.tan((camera["fov_y_deg"] * math.pi) / 360.0) * camera["aspect"]
        tan_y = (tan_x * HEIGHT) / WIDTH
        nx = ((2.0 * (i + 0.5)) / WIDTH - 1.0) * tan_x
        ny = (1.0 - (2.0 * (j + 0.5)) / HEIGHT) * tan_y
        return (
            camera["pos"][0] + d * (f.x + nx * r.x + ny * u.x),
            camera["pos"][1] + d * (f.y + nx * r.y + ny * u.y),
            camera["pos"][2] + d * (f.z + nx * r.z + ny * u.z),
        )

    def pct(a: list[float], p: float) -> float:
        if not a:
            return 0.0
        v = sorted(a)
        return v[min(len(v) - 1, max(0, round(p * (len(v) - 1))))]

    out = []
    failed = False
    for V in views:
        camera = camera_at(V["height"], V["yaw"], V["pitch"])
        depth = depth_plane(camera, V.get("skyRows", 0), V.get("noise", 0.0))
        labelled = V.get("labelledRows", 0)

        sem_ref = blank_sem(labelled)
        t_ref = time.perf_counter()
        n_ref = ground_classes_ref(sem_ref, depth, WIDTH, HEIGHT, camera, DEPTH_MAX, ST)
        ms_ref_cold = (time.perf_counter() - t_ref) * 1000.0

        ground_classes_cache_clear()
        sem_new = blank_sem(labelled)
        t_cold = time.perf_counter()
        n_cold = ground_classes(sem_new, depth, WIDTH, HEIGHT, camera, DEPTH_MAX, ST)
        ms_cold = (time.perf_counter() - t_cold) * 1000.0

        diff = 0
        only_ref = 0
        only_new = 0
        pairs: dict[str, int] = {}
        spots = []
        if sem_ref != sem_new:
            for k in range(len(sem_ref)):
                a = sem_ref[k]
                b = sem_new[k]
                if a != b:
                    diff += 1
                    if a and not b:
                        only_ref += 1
                    elif not a and b:
                        only_new += 1
                    pk = f"{a}>{b}"
                    pairs[pk] = pairs.get(pk, 0) + 1
                    if len(spots) < 4:
                        spots.append((k % WIDTH, k // WIDTH, a, b))
            failed = True

        places = []
        for i, j, a, b in spots:
            wp = world_at(camera, i, j, float(depth[j * WIDTH + i]))
            places.append(f"{a}>{b}@({wp[0]:.2f},{wp[2]:.2f}) px({i},{j})")

        t_refs = []
        t_news = []
        for _ in range(V["reps"]):
            sa = blank_sem(labelled)
            t0 = time.perf_counter()
            ground_classes_ref(sa, depth, WIDTH, HEIGHT, camera, DEPTH_MAX, ST)
            t_refs.append((time.perf_counter() - t0) * 1000.0)
            sb = blank_sem(labelled)
            t0 = time.perf_counter()
            ground_classes(sb, depth, WIDTH, HEIGHT, camera, DEPTH_MAX, ST)
            t_news.append((time.perf_counter() - t0) * 1000.0)

        s_warm = blank_sem(labelled)
        n_warm = ground_classes(s_warm, depth, WIDTH, HEIGHT, camera, DEPTH_MAX, ST)
        warm_diff = 0
        if s_warm != sem_new:
            warm_diff = sum(1 for a, b in zip(s_warm, sem_new) if a != b)
            failed = True

        row = {
            "view": V["name"],
            "filled": n_ref,
            "filledNew": n_cold,
            "coldMs": round(ms_cold, 1),
            "refColdMs": round(ms_ref_cold, 1),
            "refP50": round(pct(t_refs, 0.5), 1),
            "refP95": round(pct(t_refs, 0.95), 1),
            "newP50": round(pct(t_news, 0.5), 1),
            "newP95": round(pct(t_news, 0.95), 1),
            "diff": diff,
            "onlyRef": only_ref,
            "onlyNew": only_new,
            "warmDiff": warm_diff,
            "pairs": sorted(pairs.items(), key=lambda x: -x[1])[:6],
            "places": places,
            "pixels": WIDTH * HEIGHT - labelled * WIDTH,
        }
        out.append(row)
        print(f"\n{V['name']}")
        print(f"  filled {n_ref}/{n_cold} (warm {n_warm}); pixels unlabelled {row['pixels']}")
        print(f"  reference {row['refColdMs']} ms cold, {row['refP50']} / {row['refP95']} ms p50/p95 over {V['reps']}")
        print(f"  core      {row['coldMs']} ms cold, {row['newP50']} / {row['newP95']} ms p50/p95 over {V['reps']}")
        msg = f"  differences {diff}"
        if diff:
            msg += f" (only reference {only_ref}, only core {only_new}; {json.dumps(row['pairs'])})"
        if warm_diff:
            msg += f"; warm-vs-cold {warm_diff}"
        print(msg)
        if diff:
            print(f"  at {', '.join(places)}")

    if json_out:
        Path(json_out).write_text(json.dumps({"seed": seed, "reps": reps, "views": out}, indent=1), encoding="utf-8")

    print("\nFAIL: the core fill differs from the reference" if failed else "\nOK: the core fill matches the reference on every view")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
