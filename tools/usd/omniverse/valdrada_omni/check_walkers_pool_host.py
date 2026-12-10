"""End-to-end check of M1's walker pool against the REAL headless core, on the host with usd-core only.

Starts `env -u DISPLAY node tools/core/serve.mjs --port 2016 --host 127.0.0.1 --start-lat 40.80955 --start-lon
-73.95905 --seed 1 --idle-fps 0`, attaches B1's `RendererClient` with `WalkerPool` + `UsdSkelWriter` on an in-memory
`Usd.Stage` that references the real Rocketbox layers (`out/usd/walkers/<body>.usda`), sets 530 ambient walkers (no
vehicles), spawns `walker.pedestrian.0050` (a Rocketbox id) on the west sidewalk near W 120th St & Amsterdam Ave with a
`controller.ai.walker` sent 60 m away, and drives 100 `world.tick()` calls in synchronous mode at dt 0.05.

Every state is checked:
  * the number of active prims under /Sim/Walkers equals the live walkers of the ActorTable's frame block, the pool's
    active set equals the stage's children, and slots stay at the sum of the per-body high-water marks (a bounded
    freelist, no prim per spawn);
  * the API walker's root world translate equals `actor.get_transform()` in the tile frame (x, z, -y) within 1 cm, and
    the model's facing heading equals the record's tile yaw within 0.5 degrees;
  * its skeleton rotations change over the run (the joint range of motion is printed) and one joint's authored
    rotation equals `pose_at(clip, sampled phase)` for the clip/phase the pool's per-slot clip clock computed;
  * the root scale authored every state is Unreal's uniform height rule (target height by gender/child over the body's
    height, clamped to [0.7, 1.1]; parity row 27), and the recorded
    distance per clip loop equals `clip.speed * gaitK * frames / fps` within 10 % (no foot slide);
  * the procedural mapping is uniform: 4900 skins over all 49 Rocketbox bodies, zero CARLA substitutions;
  * for 5 sampled live walkers the lowest CPU-skinned point (UsdSkel.Cache / SkelQuery / ComputeSkinnedPoints, the
    same path as check_walkers_host.py) is within 5 cm of the record's ground y;
  * no CARLA peds24 body is ever referenced: every layer under /Sim/Walkers and every body the writer created is one
    of the 49 rb27 layers;
  * the per-tick pool update time p50/p95 is printed (host usd-core, plain USD; NOT a Kit number).

    cd /tmp    # uv fails on the broken /media/ubuntu_data/.venv ancestor symlink from inside the repo
    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy python \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_walkers_pool_host.py

(or run the same command from any directory outside /media/ubuntu_data; the script resolves the repo itself).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))                 # tools/usd/omniverse: import valdrada_omni
sys.path.insert(0, str(REPO / "PythonAPI"))          # as PythonAPI/examples/quickstart.py does

import numpy as np                                   # noqa: E402
from pxr import Usd, UsdGeom, UsdSkel, Vt         # noqa: E402

from valdrada_omni import api_to_tile                # noqa: E402
from valdrada_omni.client import RendererClient      # noqa: E402
from valdrada_omni.walker_pool import WalkerPool, pose_at   # noqa: E402
from valdrada_omni.walker_writers import UsdSkelWriter      # noqa: E402

WALKERS = REPO / "out" / "usd" / "walkers"
WARMUP_STATES = 8            # the first states create prims while the ambient crowd fills
API_BLUEPRINT = "walker.pedestrian.0050"
AMBIENT_WALKERS = 530
LEG_JOINT = 57               # crl_root/.../crl_leg__R (a leg swings in a walk clip)


def _log(msg: str) -> None:
    print(f"[walkers] {msg}", flush=True)


# ---------------------------------------------------------------- stage helpers (dispatch thread only)
def _world_matrix(stage: Usd.Stage, path: str):
    prim = stage.GetPrimAtPath(path)
    if not prim:
        return None
    return np.array(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default()))


def _world_pose(stage: Usd.Stage, path: str) -> tuple[tuple[float, float, float], float] | None:
    """The prim's world translation and the facing heading of its local +X (the model's front), radians about +y.

    `Gf.Matrix4d` as a numpy array is row-vector convention (translation in the last row, the image of the local X
    axis in row 0), which is what `ComputeLocalToWorldTransform` returns.
    """
    m = _world_matrix(stage, path)
    if m is None:
        return None
    t = m[3, :3]
    fx, fz = m[0, 0], m[0, 2]                     # image of the local +X axis in the xz plane
    return (float(t[0]), float(t[1]), float(t[2])), math.atan2(fx, fz)


def _lowest_skinned_y(stage: Usd.Stage, path: str) -> float | None:
    """The lowest world y of the CPU-skinned meshes under one walker root (check_walkers_host.py's skinning path)."""
    prim = stage.GetPrimAtPath(path)
    if not prim or not prim.IsA(UsdSkel.Root):
        return None
    m = _world_matrix(stage, path)
    cache = UsdSkel.Cache()
    root = UsdSkel.Root(prim)
    cache.Populate(root, Usd.TraverseInstanceProxies())
    low = 1e9
    for binding in cache.ComputeSkelBindings(root, Usd.TraverseInstanceProxies()):
        sq = cache.GetSkelQuery(binding.GetSkeleton())
        xf = sq.ComputeSkinningTransforms(0)
        for target in binding.GetSkinningTargets():
            target_prim = target.GetPrim()
            pts = Vt.Vec3fArray(UsdGeom.Mesh(target_prim).GetPointsAttr().Get(0))
            target.ComputeSkinnedPoints(xf, pts, 0)
            a = np.array(pts, np.float64)
            ys = a @ m[:3, :3][:, 1] + m[3, 1]       # row-vector: world = [p, 1] @ m
            low = min(low, float(ys.min()))
    return None if low == 1e9 else low


def _world_scale(stage: Usd.Stage, path: str):
    """The world-axis lengths of the root prim's composed xform (row-vector Gf matrix): (sx, sy, sz)."""
    m = _world_matrix(stage, path)
    if m is None:
        return None
    return tuple(float(np.linalg.norm(m[i, :3])) for i in range(3))

def _anim_rotations(stage: Usd.Stage, path: str) -> np.ndarray | None:
    prim = stage.GetPrimAtPath(f"{path}/Anim")
    attr = prim.GetAttribute("rotations") if prim else None
    value = attr.Get() if attr else None
    return None if value is None else np.array(value, np.float32)


def _row_of(rows, actor_id: int):
    if rows is None or not len(rows):
        return None
    hit = np.nonzero(rows["id"] == actor_id)[0]
    return rows[hit[0]] if len(hit) else None


# ---------------------------------------------------------------- renderer handlers
class Host:
    """RendererClient handlers: pool update and the read-backs, all on the dispatch thread under one lock."""

    def __init__(self, pool: WalkerPool, writer: UsdSkelWriter, stage: Usd.Stage, log=_log):
        self.pool, self.writer, self.stage, self.log = pool, writer, stage, log
        self.lock = threading.Lock()
        self.hello = None
        self.hello_event = threading.Event()
        self.loads = 0
        self.states = 0
        self.last_state_frame = None
        self.update_ms: list[float] = []
        self.per_state: list[dict] = []
        self.peak: dict[str, int] = {}
        self.watch_id: int | None = None
        self.watch: list[dict] = []
        self.rot_history: list[np.ndarray] = []
        self.gait_samples: list[dict] = []
        self.motion: list[dict] = []
        self.sample_equality: dict | None = None
        self.feet_samples: list[dict] = []
        self.layer_scan: dict | None = None
        self.live_max = 0

    # ------------------------------------------------------------ protocol
    def on_hello(self, hello) -> None:
        self.hello = hello
        with self.lock:
            self.pool.set_variants(hello.walker_variants)
        self.hello_event.set()
        self.log(f"hello      : {hello.protocol} api {hello.api_version}; {len(hello.classes)} classes, "
                 f"{len(hello.vehicle_kinds)} vehicle kinds, {len(hello.walker_variants)} walker variants")

    def on_load(self, load) -> dict:
        self.loads += 1
        return {"pending": 0, "resident": {"tiles": "static scene.usda", "cells": len(load.cells)}}

    def on_state(self, table) -> None:
        t0 = time.perf_counter()
        with self.lock:
            counts = self.pool.update(table)
            elapsed = (time.perf_counter() - t0) * 1000.0
            self._snapshot(table, counts, elapsed)

    def on_capture(self, request):
        return None

    def on_error(self, err) -> None:
        self.log(f"core error : {err.code}: {err.message or ''}")

    # ------------------------------------------------------------ per-state record (under the lock)
    def _snapshot(self, table, counts: dict, elapsed_ms: float) -> None:
        self.states += 1
        self.update_ms.append(elapsed_ms)
        diff = table.diff
        frame = int(getattr(diff, "frame", 0)) if diff is not None else 0
        self.last_state_frame = frame
        root = self.stage.GetPrimAtPath(self.pool.root_path)
        children = len(root.GetChildren()) if root else 0
        paths_ok = True
        if root is not None:
            paths_ok = {str(c.GetPath()) for c in root.GetChildren()} == set(self.pool.active_paths())
        live = int(counts["live"])
        self.live_max = max(self.live_max, live)
        for body, n in self.pool.body_counts().items():
            self.peak[body] = max(self.peak.get(body, 0), n)
        rec = {"frame": frame, "live": live, "active": int(counts["active"]), "slots": int(counts["slots"]),
               "children": children, "peak_sum": sum(self.peak.values()), "paths_ok": paths_ok,
               "ms": elapsed_ms}
        self.per_state.append(rec)

        if self.watch_id is not None:
            path = self.pool.path_for(self.watch_id)
            row = _row_of(table.walkers, self.watch_id)
            if path is not None and row is not None:
                pose = _world_pose(self.stage, path)
                rot = _anim_rotations(self.stage, path)
                scale = _world_scale(self.stage, path)
                if pose is not None and rot is not None:
                    (px, py, pz), heading = pose
                    gait = self.pool.gait_for(self.watch_id)
                    self.rot_history.append(rot)
                    self.watch.append({
                        "frame": frame, "pos": (px, py, pz), "heading": heading,
                        "row_pos": (float(row["x"]), float(row["y"]), float(row["z"])),
                        "row_yaw": float(row["yaw"]), "gait": dict(gait or {}),
                        "row_sxz": float(row["sxz"]), "row_sy": float(row["sy"]), "scale": scale,
                    })
                    if gait:
                        self.gait_samples.append(gait)
                        self.motion.append({"frame": frame, "pos": (px, py, pz), "gait": dict(gait),
                                            "row_sxz": float(row["sxz"]), "row_sy": float(row["sy"])})
                    # one sampler equality: authored joint rotation == pose_at(clip, phase) of the pool's clip/phase
                    if self.sample_equality is None and gait and gait.get("w", 0.0) >= 1.0 \
                            and gait.get("kind") == "walk" and self.states > 10:
                        clip = self.pool.clip_arrays(gait["clip"])
                        q, _t, _i0, _i1, _a = pose_at(clip, gait["phase"])
                        a, b = rot[LEG_JOINT].astype(np.float64), q[LEG_JOINT].astype(np.float64)
                        a /= max(np.linalg.norm(a), 1e-12)
                        b /= max(np.linalg.norm(b), 1e-12)
                        self.sample_equality = {"frame": frame, "clip": gait["clip"], "phase": gait["phase"],
                                                "joint": LEG_JOINT, "dot": float(abs(np.dot(a, b))),
                                                "max_abs": float(np.abs(rot[LEG_JOINT] - q[LEG_JOINT]).max())}

        # five sampled walkers skinned on the CPU: lowest point vs the record's ground y (once, near the end)
        if self.states == 90 and not self.feet_samples:
            rows = table.walkers
            sample_ids = []
            for r in rows if rows is not None else ():
                rid = int(r["id"])
                if self.pool.path_for(rid) is not None:
                    sample_ids.append(rid)
                if len(sample_ids) >= 5:
                    break
            for rid in sample_ids:
                path = self.pool.path_for(rid)
                row = _row_of(rows, rid)
                low = _lowest_skinned_y(self.stage, path) if path else None
                if row is None or low is None:
                    continue
                self.feet_samples.append({"id": rid, "body": self.pool.body_for(rid), "path": path,
                                          "record_y": float(row["y"]), "low": float(low),
                                          "diff": float(abs(low - float(row["y"]))),
                                          "gait": self.pool.gait_for(rid)})

        if self.states == 95 and self.layer_scan is None:
            self.layer_scan = self._scan_layers()

    def _scan_layers(self) -> dict:
        """Every layer/reference composed under /Sim/Walkers must be one of the 49 rb27 layers (never a CARLA body)."""
        rb27 = set(self.pool.rb27_layer_stems)
        carla = set(self.pool.carla_body_stems)
        stems: set[str] = set()
        prims = 0
        root = self.stage.GetPrimAtPath(self.pool.root_path)
        for prim in root.GetChildren() if root else []:
            if not prim.IsActive():
                continue
            prims += 1
            refs = prim.GetMetadata("references")
            items = []
            if refs is not None:
                for group in (refs.prependedItems, refs.explicitItems, refs.addedItems, refs.appendedItems):
                    items.extend(list(group or ()))
            for item in items:
                asset = str(getattr(item, "assetPath", "") or "")
                if asset:
                    stems.add(Path(asset).stem)
            for spec in prim.GetPrimStack():
                identifier = str(getattr(spec.layer, "identifier", "")).replace("\\", "/")
                real = str(getattr(spec.layer, "realPath", "") or "")
                if "walkers" in identifier or "walkers" in real:
                    stems.add(Path(real or identifier).stem)
        return {"prims": prims, "stems": sorted(stems),
                "outside": sorted(stems - rb27), "carla": sorted(stems & carla),
                "writer_layers": sorted(self.writer.layers_used - rb27)}

    def check_semantics(self) -> dict:
        """Every active walker root carries the pedestrian class label, the SemanticsAPI instance and a ped: key."""
        problems: list[str] = []
        n = 0
        api_key = None
        ambient = 0
        with self.lock:
            root = self.stage.GetPrimAtPath(self.pool.root_path)
            for prim in root.GetChildren() if root else []:
                if not prim.IsActive():
                    continue
                n += 1
                path = str(prim.GetPath())
                cls = prim.GetAttribute("semantic:Semantics:params:semanticData")
                typ = prim.GetAttribute("semantic:Semantics:params:semanticType")
                key = prim.GetAttribute("valdrada:key")
                key_value = str(key.Get() or "") if key is not None else ""
                apis = prim.GetMetadata("apiSchemas")
                api_names = [str(x) for x in (list(apis.explicitItems) + list(apis.prependedItems) +
                                              list(apis.appendedItems))] if apis else []
                if cls is None or cls.Get() != self.pool.pedestrian_class:
                    problems.append(f"{path}: semanticData {cls.Get() if cls else None!r}")
                if typ is None or typ.Get() != "class":
                    problems.append(f"{path}: semanticType {typ.Get() if typ else None!r}")
                if not key_value.startswith("ped:"):
                    problems.append(f"{path}: valdrada:key {key_value!r}")
                elif key_value.startswith("ped:api"):
                    api_key = key_value
                else:
                    ambient += 1
                if "SemanticsAPI:Semantics" not in api_names:
                    problems.append(f"{path}: no SemanticsAPI:Semantics instance")
        return {"prims": n, "problems": problems, "api_key": api_key, "ambient": ambient}

    # ------------------------------------------------------------ helpers for the main thread
    def take_watch(self) -> dict | None:
        with self.lock:
            if not self.watch:
                return None
            rec = self.watch[-1]
            self.watch = []
            return rec

    def snapshot_state(self) -> tuple[int | None, dict | None]:
        with self.lock:
            return self.last_state_frame, (self.per_state[-1] if self.per_state else None)

    def wait_for_state(self, states_before: int, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                if len(self.per_state) > states_before:
                    return True
            time.sleep(0.001)
        return False

    def wait_for_frame(self, target: int, timeout: float = 10.0) -> bool:
        """Wait until the newest applied state is at least `target` (the pool's update can outrun the tick)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                if self.per_state and self.per_state[-1]["frame"] >= target:
                    return True
            time.sleep(0.001)
        return False


# ---------------------------------------------------------------- process helpers
def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def _stop_process(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _tail(path: str, lines: int = 25) -> str:
    try:
        text = Path(path).read_text(errors="replace").splitlines()
        return "\n".join(text[-lines:])
    except OSError:
        return ""


def _wrap(angle: float) -> float:
    while angle > math.pi:
        angle -= 2.0 * math.pi
    while angle < -math.pi:
        angle += 2.0 * math.pi
    return angle


def _wrap_deg(angle: float) -> float:
    return (angle + 180.0) % 360.0 - 180.0


def _dist(a, b) -> float:
    return math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a, b)))


def _quat_angle_deg(q0, q1) -> float:
    d = abs(float(np.dot(np.asarray(q0, np.float64), np.asarray(q1, np.float64))))
    return math.degrees(2.0 * math.acos(max(-1.0, min(1.0, d))))

def _stride_stats(motion: list[dict]) -> dict:
    """Recorded distance per clip loop versus the clip's own stride, over steady unclamped walking samples.

    The pool advances its per-slot clip clock by ``dt * clip.fps * rate * pace`` frames, so the distance a steady
    walker covers while the clip completes one loop is ``clip.speed * gait * clip.frames / clip.fps`` metres. The
    recorded root positions and the pool's exposed clock (`gait.clip_time`) give the measured value.
    """
    dist = 0.0
    clock = 0.0
    gaits: list[float] = []
    clip_name = None
    frames = fps = None
    n = 0
    for a, b in zip(motion, motion[1:]):
        ga, gb = a["gait"], b["gait"]
        if not ga or not gb or ga.get("kind") != "walk" or gb.get("kind") != "walk":
            continue
        if ga.get("clip") != gb.get("clip") or not (ga.get("walking") and gb.get("walking")):
            continue
        if not (0.5 < float(gb.get("rate", 1.0)) < 2.3):
            continue                                      # a clamped rate breaks the stride/speed identity
        dclk = float(gb.get("clip_time", 0.0)) - float(ga.get("clip_time", 0.0))
        f = int(gb.get("clip_frames", 0))
        if not (0.0 < dclk < 2.0 * max(1, f)):
            continue                                      # a reset or a stalled state
        dist += math.hypot(b["pos"][0] - a["pos"][0], b["pos"][2] - a["pos"][2])
        clock += dclk
        gaits.append(float(gb.get("gait", 1.0)))
        clip_name, frames, fps = gb.get("clip"), f, float(gb.get("clip_fps", 30.0))
        n += 1
    out = {"samples": n, "clip": clip_name, "frames": frames, "fps": fps,
           "distance": dist, "cycles": 0.0, "measured": None, "expected": None, "rel_err": None}
    if n < 5 or not frames or not fps or clock <= 0.0:
        return out
    out["cycles"] = clock / frames
    out["measured"] = dist / out["cycles"]
    out["gait"] = sum(gaits) / len(gaits)
    return out


# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2016)
    ap.add_argument("--ticks", type=int, default=100)
    ap.add_argument("--ready-timeout", type=float, default=420.0)
    ap.add_argument("--load-timeout", type=float, default=300.0)
    args = ap.parse_args(argv)

    if shutil.which("node") is None:
        print("FATAL: node is not on PATH", file=sys.stderr)
        return 2
    if not (REPO / "tools/core/serve.mjs").exists():
        print(f"FATAL: {REPO}/tools/core/serve.mjs not found (wrong repo root?)", file=sys.stderr)
        return 2
    if not (WALKERS / "manifest.json").exists():
        print(f"FATAL: {WALKERS}/manifest.json not found; build out/usd/walkers first", file=sys.stderr)
        return 2
    if _port_open(args.host, args.port):
        print(f"FATAL: something already listens on {args.host}:{args.port}; refusing to start a second core",
              file=sys.stderr)
        return 2

    log_path = tempfile.mkstemp(prefix="valdrada-walkers-core-", suffix=".log")[1]
    logf = open(log_path, "w")
    env = os.environ.copy()
    env.pop("DISPLAY", None)
    cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", args.host,
           "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
    print(f"core       : {' '.join(cmd)}")
    core = subprocess.Popen(cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env,
                            start_new_session=True)

    stage = Usd.Stage.CreateInMemory()
    writer = UsdSkelWriter(stage, WALKERS, log=_log)
    pool = WalkerPool(stage, writer, log=_log)
    host = Host(pool, writer, stage)
    renderer = RendererClient(args.host, args.port, handlers=host, outputs=["rgb"], log=_log)
    renderer.start()
    api = None
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    try:
        # ---- wait for the core's world, with the renderer attached (it retries the connection every second)
        import spatialtwin
        deadline = time.monotonic() + args.ready_timeout
        world = None
        while time.monotonic() < deadline:
            if core.poll() is not None:
                print(f"FATAL: the core exited (code {core.returncode}); log tail:\n{_tail(log_path)}",
                      file=sys.stderr)
                return 2
            try:
                api = spatialtwin.Client(args.host, args.port, timeout=3.0)
                api.set_timeout(600.0)
                world = api.get_world()
                break
            except (ConnectionError, TimeoutError, OSError, spatialtwin.SpatialTwinError):
                if api is not None:
                    api.close()
                    api = None
                time.sleep(1.0)
        if world is None:
            print(f"FATAL: the core did not become ready; log tail:\n{_tail(log_path)}", file=sys.stderr)
            return 2
        print(f"api        : core API {api.get_server_version()} / client {api.get_client_version()}")

        host.hello_event.wait(timeout=30)
        hello = host.hello
        variants = list(hello.walker_variants) if hello else []
        check("render.hello received with the walker variant table",
              hello is not None and len(variants) >= 86 and any(str(v.get("body", "")).startswith("RB_") for v in variants),
              f"{len(variants)} variants, {len(hello.classes) if hello else 0} classes; "
              f"first {variants[0].get('body') if variants else None}, last {variants[-1].get('body') if variants else None}")
        names = {str(row.get("name")) for row in hello.classes} if hello else set()
        check("class table carries pedestrian (the walker's semantic class)", "pedestrian" in names,
              f"pedestrian id {pool.semantic_classes.get('pedestrian')}; missing []" if "pedestrian" in names
              else "no pedestrian row")

        lib = world.get_blueprint_library()
        rb_bps = [b for b in lib.filter("walker.pedestrian.*") if b.id != "walker.pedestrian.procedural"]
        check("the library offers the Rocketbox walker blueprints",
              any(b.id == API_BLUEPRINT for b in rb_bps),
              f"{len(rb_bps)} walker blueprints; {API_BLUEPRINT} present "
              f"({lib.find(API_BLUEPRINT).get_attribute('name') if any(b.id == API_BLUEPRINT for b in rb_bps) else '-'})")

        # ---- synchronous mode, 530 ambient walkers, no vehicles; spectator at W 120th St & Amsterdam Ave
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        ambient = world.set_ambient_traffic(vehicles=0, walkers=AMBIENT_WALKERS)
        print(f"ambient    : {ambient} (walkers target {AMBIENT_WALKERS})")
        m = world.get_map()
        here = m.geolocation_to_location(40.80955, -73.95905)
        spec = world.get_spectator()
        spec_now = spec.get_transform()
        spec.set_transform(spatialtwin.Transform(spatialtwin.Location(here.x, here.y, spec_now.location.z + 60.0),
                                              spatialtwin.Rotation(pitch=-35, yaw=45)))
        loaded = world.wait_until_loaded(timeout=args.load_timeout)
        check("world.wait_until_loaded returned", bool(loaded.get("loaded")), json.dumps(loaded))

        # ---- the API walker: a Rocketbox body on the avenue's west sidewalk, sent 60 m south
        junction = m.get_junctions(center=here, radius=60)[0]
        arms = sorted(junction.arms, key=lambda arm: -arm.lanes)
        avenue = next((arm for arm in arms if arm.lanes >= 4), arms[0])
        north = avenue.heading if -90 < avenue.heading < 90 else _wrap_deg(avenue.heading + 180)
        u_ave = spatialtwin.Vector3D(math.cos(math.radians(north)), math.sin(math.radians(north)), 0.0)
        u_st = spatialtwin.Vector3D(-u_ave.y, u_ave.x, 0.0)
        start = junction.location - u_ave * 20.0 - u_st * 12.5
        dest = start - u_ave * 60.0
        bp = lib.find(API_BLUEPRINT)
        walker = world.try_spawn_actor(bp, spatialtwin.Transform(start, spatialtwin.Rotation(yaw=0)))
        if walker is None:
            raise RuntimeError(f"could not spawn {API_BLUEPRINT} near ({start.x:.1f}, {start.y:.1f})")
        ai = world.spawn_actor(lib.find("controller.ai.walker"), spatialtwin.Transform(), attach_to=walker)
        ai.start()
        ai.set_max_speed(1.4)
        path = ai.go_to_location(dest)
        with host.lock:
            host.watch_id = walker.id
        print(f"actor      : {API_BLUEPRINT} id {walker.id} ({bp.get_attribute('name')}) at API "
              f"({start.x:.2f}, {start.y:.2f}, {start.z:.2f}); controller.ai.walker -> 60 m away: "
              f"{len(path)} path points, state {ai.get_state()}")
        # one warm tick: the walker's add record reaches the state stream before the measured ticks
        pre = world.tick()
        host.wait_for_frame(max(0, int(pre) - 1), timeout=30.0)

        # ---- the ticks
        tick_ms: list[float] = []
        pose_err: list[float] = []
        yaw_err: list[float] = []
        row_yaw_err: list[float] = []
        frame_offsets: list[int] = []
        missing_state: list[int] = []
        state_rows: list[dict] = []
        watch_rows: list[dict] = []
        for _ in range(args.ticks):
            t0 = time.perf_counter()
            frame = world.tick()
            tick_ms.append((time.perf_counter() - t0) * 1000.0)
            # No capture means the core's tick does not wait for the renderer, and the pool's write can outrun the
            # tick: wait for THIS tick's state (frame = tick - 1), not merely for one more queued state.
            target = max(0, int(frame) - 1)
            if not host.wait_for_frame(target, timeout=30.0):
                missing_state.append(len(tick_ms))
                continue
            last_frame, last = host.snapshot_state()
            if (last_frame is None or last is None or last_frame != target
                    or state_rows and last["frame"] <= state_rows[-1]["frame"]):
                missing_state.append(len(tick_ms))
                continue
            frame_offsets.append(int(frame) - last["frame"])
            state_rows.append(last)
            rec = host.take_watch()
            if rec is None or rec["frame"] != last["frame"]:
                continue
            tr = walker.get_transform()
            api_pos = api_to_tile(tr.location.x, tr.location.y, tr.location.z)
            api_yaw = math.radians(tr.rotation.yaw) + 0.5 * math.pi     # tile yaw: API yaw 0 faces +x (east)
            pose_err.append(_dist(rec["pos"], api_pos))
            yaw_err.append(abs(math.degrees(_wrap(rec["heading"] - api_yaw))))
            row_yaw_err.append(abs(math.degrees(_wrap(rec["heading"] - rec["row_yaw"]))))
            watch_rows.append(rec)

        # ---- assertions
        check("render.state arrived for every tick", not missing_state,
              f"bad ticks {missing_state}" if missing_state else
              f"{args.ticks} ticks, dt 0.05; state.frame = tick - {min(frame_offsets)}"
              if frame_offsets and min(frame_offsets) == max(frame_offsets) else
              f"{args.ticks} ticks, state.frame offsets {sorted(set(frame_offsets))}")
        state_rows = [r for r in state_rows if r is not None]
        count_bad = [r for r in state_rows if r["active"] != r["live"] or r["children"] != r["active"]
                     or not r.get("paths_ok", True)]
        check("every state: active walker prims == live walkers in the frame block, no prim outside the pool",
              bool(state_rows) and not count_bad,
              f"bad states {count_bad[:3]}" if count_bad else
              f"{len(state_rows)} states; live max {host.live_max}")

        warm = state_rows[WARMUP_STATES:] if len(state_rows) > WARMUP_STATES else state_rows
        slots_min = min(r["slots"] for r in warm) if warm else 0
        slots_max = max(r["slots"] for r in warm) if warm else 0
        warm_slots = state_rows[WARMUP_STATES]["slots"] if len(state_rows) > WARMUP_STATES else slots_max
        peak_bad = [r for r in state_rows if r["slots"] != r["peak_sum"]]
        check("prim count bounded by each body's high-water mark (freelist, no leak)", not peak_bad,
              f"bad states {peak_bad[:3]}" if peak_bad else
              f"slots after warm-up {warm_slots}, window min {slots_min} max {slots_max}; "
              f"sum of per-body peaks {state_rows[-1]['peak_sum'] if state_rows else 0}; "
              f"adds {pool.stats['adds']} removes {pool.stats['removes']} creates {pool.stats['creates']} "
              f"reuses {pool.stats['reuses']}")

        check("API walker root translate == actor.get_transform within 1 cm",
              len(pose_err) == args.ticks and max(pose_err, default=1e9) <= 0.01,
              f"n={len(pose_err)} max={max(pose_err, default=float('nan')) * 100:.3f} cm "
              f"mean={statistics.fmean(pose_err) * 100:.3f} cm" if pose_err else "no pose samples")
        check("API walker facing yaw == actor.get_transform yaw within 0.5 deg",
              len(yaw_err) == args.ticks and max(yaw_err, default=1e9) <= 0.5,
              f"n={len(yaw_err)} max={max(yaw_err, default=float('nan')):.3f} deg "
              f"mean={statistics.fmean(yaw_err):.3f} deg" if yaw_err else "no yaw samples")
        check("API walker facing yaw == its ATRK record yaw within 0.5 deg",
              len(row_yaw_err) == args.ticks and max(row_yaw_err, default=1e9) <= 0.5,
              f"model +X facing vs record yaw: max {max(row_yaw_err, default=float('nan')):.3f} deg")

        # ---- skeleton motion and the sampler equality
        with host.lock:
            hist = list(host.rot_history)
            eq = dict(host.sample_equality or {})
            gaits = list(host.gait_samples)
            feet = list(host.feet_samples)
            motion = list(host.motion)
            scan = dict(host.layer_scan) if host.layer_scan else None
        sem = host.check_semantics()
        walking_frames = sum(1 for g in gaits if g.get("walking"))
        joint_range = 0.0
        joint_idx = 0
        if len(hist) >= 2:
            first = hist[0]
            per_joint = np.zeros(66)
            for rot in hist:
                for j in range(66):
                    per_joint[j] = max(per_joint[j], _quat_angle_deg(first[j], rot[j]))
            joint_idx = int(np.argmax(per_joint))
            joint_range = float(per_joint[joint_idx])
        api_body = pool.body_for(walker.id)
        expected_body = bp.get_attribute("name")
        check("the API walker's record variant resolves to its own Rocketbox blueprint body",
              api_body == expected_body,
              f"{API_BLUEPRINT} -> {api_body} (expected {expected_body}); "
              f"crowd pool {len(pool.variant_pool)} entries")
        check("the API walker's skeleton rotations change over the run while it walks",
              len(hist) >= 2 and walking_frames > 0 and joint_range > 5.0,
              f"{len(hist)} skeleton samples, {walking_frames} walking; joint {joint_idx} "
              f"({pool.manifest['skeleton']['jointNames'][joint_idx].rsplit('/', 1)[-1]}) range "
              f"{joint_range:.2f} deg over the run")
        check("one authored joint rotation equals pose_at(pool clip, phase)",
              bool(eq) and eq.get("dot", 0.0) > 0.99999,
              f"{eq}" if eq else "no walk sample with amp 1")
        check("no CARLA peds24 body is ever referenced (only the 49 rb27 layers)",
              scan is not None and not scan["outside"] and not scan["carla"] and not scan["writer_layers"]
              and bool(scan["stems"]),
              f"{scan}" if scan else "no layer scan")
        check("5 sampled walkers: lowest CPU-skinned point within 5 cm of the record's ground y",
              len(feet) >= 5 and max(f["diff"] for f in feet) <= 0.05,
              "; ".join(f"{f['id']} {f['body']} low {f['low']:+.3f} record {f['record_y']:+.3f} "
                        f"diff {f['diff'] * 100:.1f} cm" for f in feet) if feet else "no feet samples")

        # the drawn root scale is Unreal's uniform height rule (parity row 27: gender/child target height over the body's
        # height, clamped to [0.7, 1.1]); the record's sxz/sy no longer size a Rocketbox body, every state
        missing_scale = [w for w in watch_rows if w.get("scale") is None]
        scale_err: list[float] = []
        scale_spread: list[float] = []
        for w in watch_rows:
            gait_w = w.get("gait") or {}
            entry_w = pool.body_entry(str(gait_w.get("body"))) if gait_w else None
            if w.get("scale") is None or entry_w is None:
                continue
            k_w = WalkerPool._body_scale(entry_w, float(gait_w["variant"]))
            scale_err.append(max(abs(c - k_w) for c in w["scale"]))
            scale_spread.append(max(w["scale"]) - min(w["scale"]))
        max_err = max(scale_err, default=float("nan"))
        max_spread = max(scale_spread, default=float("nan"))
        check("the walker root scale is Unreal's uniform target-height scale every state",
              len(watch_rows) == args.ticks and not missing_scale and len(scale_err) == len(watch_rows)
              and max_err <= 1e-3 and max_spread <= 1e-4,
              f"n={len(scale_err)} max|scale-K|={max_err:.2e} max(sx..sz spread)={max_spread:.2e}; "
              f"last scale {tuple(round(c, 4) for c in watch_rows[-1]['scale'])}"
              if watch_rows and watch_rows[-1].get("scale") else "no scale samples")

        # stride: metres travelled per clip loop == clip.speed * gait * frames / fps (the clock makes the feet plant)
        st = _stride_stats(motion)
        stride_clip = pool.clip_arrays(str(st["clip"])) if st.get("clip") else None
        if stride_clip is not None and st.get("measured") is not None:
            st["expected"] = float(stride_clip["speed"] * st["gait"] * st["frames"] / st["fps"])
            st["rel_err"] = abs(st["measured"] - st["expected"]) / max(st["expected"], 1e-9)
        stride_ok = (st.get("rel_err") is not None and st.get("cycles", 0.0) >= 2.0
                     and st["rel_err"] <= 0.10)
        check("walking stride: recorded distance per clip cycle == clip.speed*gaitK*frames/fps within 10%",
              stride_ok,
              f"{st['clip']} {st['samples']} steady samples, {st['cycles']:.2f} cycles, "
              f"measured {st['measured']:.3f} m vs expected {st['expected']:.3f} m "
              f"(gaitK {st['gait']:.4f}, {st['frames']} frames at {st['fps']:g} fps), "
              f"error {st['rel_err'] * 100:.1f}%" if st.get("rel_err") is not None else
              f"not enough unclamped steady walk samples: {st}")

        # the procedural blueprint (no variant table) must draw all 49 Rocketbox bodies, never a CARLA substitution
        with host.lock:
            saved_variant_pool = pool.variant_pool
            pool.variant_pool = []
            proc_counts: dict[str, int] = {}
            proc_missing = proc_sub = 0
            for i in range(4900):
                skin = ((i * 7919) % 4900) / 4900.0
                ent, _pi, sub = pool.body_for_variant(skin, 200000 + i)
                if ent is None:
                    proc_missing += 1
                    continue
                proc_counts[str(ent.get("body"))] = proc_counts.get(str(ent.get("body")), 0) + 1
                proc_sub += int(sub)
            pool.variant_pool = saved_variant_pool
        proc_min = min(proc_counts.values(), default=0)
        proc_max = max(proc_counts.values(), default=0)
        check("procedural walkers map uniformly over all 49 Rocketbox bodies (no CARLA substitution)",
              len(proc_counts) == len(pool.body_order) == 49 and proc_missing == 0 and proc_sub == 0
              and proc_min >= 40 and proc_max <= 180,
              f"4900 skins: {len(proc_counts)} bodies, counts {proc_min}..{proc_max}, "
              f"missing {proc_missing}, substitutions {proc_sub}")

        check("every active walker root carries pedestrian semantics and the ped: key contract",
              sem["prims"] > 0 and not sem["problems"] and sem["api_key"] == f"ped:api{walker.id}"
              and sem["ambient"] > 0,
              f"{sem['prims']} prims, {sem['ambient']} ambient ped:<id>, API key {sem['api_key']}"
              if not sem["problems"] else f"{len(sem['problems'])} problems, first {sem['problems'][:3]}")

        with host.lock:
            n_states = len(host.per_state)
        check("no renderer dispatch errors", renderer.stats.get("error", 0) == 0,
              f"client errors {renderer.stats.get('error', 0)}, states {n_states}")

        # ---- summary
        updates = host.update_ms[WARMUP_STATES:] if len(host.update_ms) > WARMUP_STATES else host.update_ms
        p50 = float(np.percentile(updates, 50)) if updates else 0.0
        p95 = float(np.percentile(updates, 95)) if updates else 0.0
        tick_sorted = sorted(tick_ms)
        tick_p50 = tick_sorted[len(tick_sorted) // 2] if tick_sorted else 0.0
        tick_p95 = tick_sorted[min(len(tick_sorted) - 1, int(len(tick_sorted) * 0.95))] if tick_sorted else 0.0
        bodies = pool.slot_body_counts()
        print()
        print("=== summary ===")
        print(f"{'core':<18}{'node tools/core/serve.mjs --port %d --seed 1 --idle-fps 0' % args.port}")
        print(f"{'hello':<18}{len(variants)} walker variants (37 CARLA + 49 Rocketbox), "
              f"{len(hello.classes) if hello else 0} classes")
        print(f"{'states':<18}{n_states}   dt=0.05, ticks {len(tick_ms)}; ambient walkers target {AMBIENT_WALKERS}")
        print(f"{'live walkers':<18}{host.live_max} max (frame block, within the core's 300 m radius)")
        print(f"{'prims':<18}{max(r['active'] for r in state_rows) if state_rows else 0} active max, "
              f"{pool.slot_count} pool slots over {len(bodies)} bodies, {pool.stats['creates']} created, "
              f"{pool.stats['reuses']} reused, {pool.stats['removes']} removed")
        print(f"{'slots window':<18}after warm-up {warm_slots}, min {slots_min}, max {slots_max} "
              f"(states after the first {WARMUP_STATES})")
        print(f"{'Carla variants':<18}{pool.carla_substituted} substituted -> Rocketbox (0 drawn)")
        if pose_err:
            print(f"{'API pose':<18}n={len(pose_err)} max={max(pose_err) * 100:.3f} cm "
                  f"mean={statistics.fmean(pose_err) * 100:.3f} cm; yaw max={max(yaw_err):.3f} deg "
                  f"mean={statistics.fmean(yaw_err):.3f} deg")
        if eq:
            print(f"{'sampler':<18}{eq['clip']} phase {eq['phase']:.4f}, joint {eq['joint']} "
                  f"dot {eq['dot']:.8f}, max|dq| {eq['max_abs']:.2e}")
        if hist:
            print(f"{'skeleton':<18}joint {joint_idx} "
                  f"({pool.manifest['skeleton']['jointNames'][joint_idx].rsplit('/', 1)[-1]}) range "
                  f"{joint_range:.2f} deg; {walking_frames}/{len(gaits)} samples walking")
        if feet:
            print(f"{'feet':<18}" + ", ".join(f"{f['id']}:{f['diff'] * 100:.1f}cm" for f in feet) +
                  f" (5 sampled, max {max(f['diff'] for f in feet) * 100:.1f} cm)")
        print(f"{'pool.update':<18}p50 {p50:.2f} ms, p95 {p95:.2f} ms over {len(updates)} states for "
              f"{host.live_max} live walkers ({AMBIENT_WALKERS} ambient target)"
              f" (host usd-core, plain USD; NOT a Kit number)")
        print(f"{'warm-up':<18}first-state prim creation + binding: "
              f"{host.update_ms[0] if host.update_ms else 0:.1f} ms ({pool.stats['creates']} prims)")
        print(f"{'world.tick':<18}p50 {tick_p50:.1f} ms, p95 {tick_p95:.1f} ms (no camera; state only)")
        print(f"{'writer':<18}{writer.writes} attribute writes total")
        print()

        failed = [c for c in checks if not c[1]]
        if failed:
            print(f"RESULT: {len(failed)} of {len(checks)} checks FAILED", file=sys.stderr)
            for name, _, detail in failed:
                print(f"  FAIL {name}: {detail}", file=sys.stderr)
            return 1
        print(f"RESULT: all {len(checks)} checks passed")
        return 0
    finally:
        try:
            renderer.stop()
        except Exception:
            pass
        if api is not None:
            try:
                api.close()
            except Exception:
                pass
        _stop_process(core)
        logf.close()
        print(f"stopped    : core pid {core.pid}; core log {log_path}")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
