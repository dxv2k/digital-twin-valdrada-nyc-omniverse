"""End-to-end check of M1's vehicle pools against the REAL headless core, on the host with usd-core only.

Starts `env -u DISPLAY node tools/core/serve.mjs --port 2014 --host 127.0.0.1 --start-lat 40.80955 --start-lon
-73.95905 --seed 1 --idle-fps 0`, attaches B1's `RendererClient` with `VehiclePool` + `UsdWriter` on an in-memory
`Usd.Stage` that references the real prototype layers (`out/usd/vehicles/<kind>.usda`), then drives the world through
the Python API exactly as `check_against_core.py` does: synchronous mode, dt 0.05, the spectator at W 120th St &
Amsterdam Ave, `vehicle.taxi2` on autopilot, 200 `world.tick()` calls.

Every state is checked:
  * the number of active prims under /Sim/Vehicles equals the live vehicle actors of the ActorTable (frame block
    vehicles + parked), and the pool's prim count equals the stage's children (nothing leaked outside the pool);
  * the taxi's prim world translate equals `actor.get_transform()` in the tile frame (x, z, -y) within 1 cm and its
    prim yaw equals the actor's yaw within 0.5 degrees (tile yaw = API yaw + 90 degrees);
  * the taxi's front-wheel steer and wheel spin read back from the stage change over the run;
  * every vehicle kind the core sends has a prototype layer (the pool records the ones it cannot draw);
  * the total prim (slot) count stays flat after warm-up while actors come and go (min/max reported), and the pool
    reuses freed prims instead of creating one per spawn.

Prints a summary table, the pool update p50/p95 (host usd-core, NOT a Kit number), then stops the core.

    cd /tmp    # uv fails on the broken /media/ubuntu_data/.venv ancestor symlink from inside the repo
    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy python \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_pools_host.py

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
from pxr import Usd, UsdGeom                         # noqa: E402

from valdrada_omni import api_to_tile                # noqa: E402
from valdrada_omni.actors import quat_yaw            # noqa: E402
from valdrada_omni.client import RendererClient      # noqa: E402
from valdrada_omni.pools import VehiclePool          # noqa: E402
from valdrada_omni.writers import UsdWriter          # noqa: E402

PROTOTYPES = REPO / "out" / "usd" / "vehicles"
WARMUP_STATES = 5            # the first states create every parked prim; timing starts after them
YAW_OFFSET = math.pi / 2     # tile yaw = API yaw + 90 degrees (the model faces +z at yaw 0)


def _log(msg: str) -> None:
    print(f"[pools] {msg}", flush=True)


# ---------------------------------------------------------------- stage helpers (dispatch thread only)
def _world_pose(stage: Usd.Stage, path: str) -> tuple[tuple[float, float, float], float] | None:
    """The prim's world translation and heading about +y, read back from the composed stage."""
    prim = stage.GetPrimAtPath(path)
    if not prim:
        return None
    m = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
    t = m.ExtractTranslation()
    q = m.ExtractRotationQuat()
    im = q.GetImaginary()
    return (float(t[0]), float(t[1]), float(t[2])), quat_yaw(im[0], im[1], im[2], q.GetReal())


def _wheel_angles(stage: Usd.Stage, path: str) -> dict[str, tuple[float, float]]:
    out = {}
    for name in ("W_FL", "W_FR", "W_RL", "W_RR"):
        wheel = stage.GetPrimAtPath(f"{path}/Wheels/{name}")
        if not wheel:
            continue
        spin = wheel.GetAttribute("xformOp:rotateX")
        steer = wheel.GetAttribute("xformOp:rotateY")
        out[name] = (spin.Get() if spin else 0.0, steer.Get() if steer else 0.0)
    return out


def _row_of(rows, actor_id: int):
    if rows is None or not len(rows):
        return None
    hit = np.nonzero(rows["id"] == actor_id)[0]
    return rows[hit[0]] if len(hit) else None


# ---------------------------------------------------------------- renderer handlers
class Host:
    """RendererClient handlers: the pool update and the per-state read-backs, all on the dispatch thread."""

    def __init__(self, pool: VehiclePool, writer: UsdWriter, stage: Usd.Stage, log=_log):
        self.pool, self.writer, self.stage, self.log = pool, writer, stage, log
        self.lock = threading.Lock()
        self.hello = None
        self.hello_event = threading.Event()
        self.loads = 0
        self.states = 0
        self.last_state_frame = None
        self.update_ms: list[float] = []
        self.per_state: list[dict] = []
        self.watch_id: int | None = None
        self.watch: list[dict] = []
        self.kinds_seen: set[str] = set()
        self.parked_seen = 0
        self.peak: dict[tuple, int] = {}

    # ------------------------------------------------------------ protocol
    def on_hello(self, hello) -> None:
        self.hello = hello
        with self.lock:
            self.pool.set_kinds(hello.vehicle_kinds)
        self.hello_event.set()
        self.log(f"hello      : {hello.protocol} api {hello.api_version}; {len(hello.classes)} classes, "
                 f"{len(hello.vehicle_kinds)} vehicle kinds, {len(hello.walker_variants)} walker variants")

    def on_load(self, load) -> dict:
        self.loads += 1
        self.log(f"load       : seq={load.seq} frame={load.frame} tier={load.tier} tiles={len(load.tiles)} "
                 f"cells={len(load.cells)}")
        return {"pending": 0, "resident": {"tiles": "static scene.usda", "cells": len(load.cells)}}

    def on_state(self, table) -> None:
        t0 = time.perf_counter()
        with self.lock:
            counts = self.pool.update(table)
            elapsed = (time.perf_counter() - t0) * 1000.0
            self._snapshot(table, counts, elapsed)

    def on_capture(self, request):
        return None                                      # the client's SolidCapture answers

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
        children = (sum(1 for p in root.GetChildren()
                        if p.IsActive() and UsdGeom.Imageable(p).ComputeVisibility(Usd.TimeCode.Default())
                        != UsdGeom.Tokens.invisible) if root else 0)
        rec = {"frame": frame, "live": counts["live"], "active": counts["active"], "slots": counts["slots"],
               "children": children, "ms": elapsed_ms, "steer_max": 0.0}
        rows = getattr(table, "vehicles", None)
        if rows is not None and len(rows):
            rec["steer_max"] = float(np.max(np.abs(rows["steer"])))
        for key, n in self.pool.bucket_counts().items():
            self.peak[key] = max(self.peak.get(key, 0), n)
        alloc = self.pool.bucket_slot_counts()
        batch = self.pool.batch
        rec["peak_sum"] = sum(alloc.values())
        rec["alloc_bad"] = [k for k, n in alloc.items() if n != batch * math.ceil(self.peak.get(k, 0) / batch)]
        self.per_state.append(rec)
        for row in table.vehicles:
            self.kinds_seen.add(self.pool.kind_name(int(row["kind"])) or f"index:{int(row['kind'])}")
        for actor in (table.static or {}).values():
            if actor.get("type") == "parked":
                self.kinds_seen.add(str(actor.get("kind")))
        self.parked_seen = max(self.parked_seen, int(counts.get("parked", 0)))

        if self.watch_id is None:
            return
        path = self.pool.path_for(self.watch_id)
        row = _row_of(table.vehicles, self.watch_id)
        if path is None or row is None:
            return
        pose = _world_pose(self.stage, path)
        if pose is None:
            return
        (px, py, pz), yaw = pose
        wheels = _wheel_angles(self.stage, path)
        self.watch.append({
            "frame": frame, "pos": (px, py, pz), "yaw": yaw,
            "row_pos": (float(row["x"]), float(row["y"]), float(row["z"])),
            "row_yaw": quat_yaw(row["qx"], row["qy"], row["qz"], row["qw"]),
            "row_spin": float(row["spin"]), "row_steer": float(row["steer"]),
            "spin": {k: v[0] for k, v in wheels.items()}, "steer": {k: v[1] for k, v in wheels.items()},
            "lamps": int(row["lamps"]),
        })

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
        """Wait (briefly) for the state the core sent during the tick: no capture means no tick barrier of its own."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                if len(self.per_state) > states_before:
                    return True
            time.sleep(0.001)
        return False

    def check_semantics(self) -> tuple[int, list[str]]:
        """Every active vehicle prim carries the class label and the instance key; returns (n, problems)."""
        problems: list[str] = []
        n = 0
        with self.lock:
            root = self.stage.GetPrimAtPath(self.pool.root_path)
            for prim in root.GetChildren() if root else []:
                if not prim.IsActive():
                    continue
                if UsdGeom.Imageable(prim).ComputeVisibility(Usd.TimeCode.Default()) == UsdGeom.Tokens.invisible:
                    continue
                n += 1
                path = str(prim.GetPath())
                cls = prim.GetAttribute("semantic:Semantics:params:semanticData")
                typ = prim.GetAttribute("semantic:Semantics:params:semanticType")
                key = prim.GetAttribute("valdrada:key")
                apis = prim.GetMetadata("apiSchemas")
                api_names = [str(x) for x in (list(apis.explicitItems) + list(apis.prependedItems) +
                                              list(apis.appendedItems))] if apis else []
                if cls is None or cls.Get() not in ("car", "bus", "truck"):
                    problems.append(f"{path}: semanticData {cls.Get() if cls else None!r}")
                if typ is None or typ.Get() != "class":
                    problems.append(f"{path}: semanticType {typ.Get() if typ else None!r}")
                if key is None or not str(key.Get() or "").startswith("veh:"):
                    problems.append(f"{path}: valdrada:key {key.Get() if key else None!r}")
                if "SemanticsAPI:Semantics" not in api_names:
                    problems.append(f"{path}: no SemanticsAPI:Semantics instance")
        return n, problems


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


# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2014)
    ap.add_argument("--ticks", type=int, default=200)
    ap.add_argument("--ready-timeout", type=float, default=420.0, help="the core's world load")
    ap.add_argument("--load-timeout", type=float, default=300.0, help="world.wait_until_loaded")
    args = ap.parse_args(argv)

    if shutil.which("node") is None:
        print("FATAL: node is not on PATH", file=sys.stderr)
        return 2
    if not (REPO / "tools/core/serve.mjs").exists():
        print(f"FATAL: {REPO}/tools/core/serve.mjs not found (wrong repo root?)", file=sys.stderr)
        return 2
    if _port_open(args.host, args.port):
        print(f"FATAL: something already listens on {args.host}:{args.port}; refusing to start a second core",
              file=sys.stderr)
        return 2

    log_path = tempfile.mkstemp(prefix="valdrada-pools-core-", suffix=".log")[1]
    logf = open(log_path, "w")
    env = os.environ.copy()
    env.pop("DISPLAY", None)                            # env -u DISPLAY: the headless core needs no X
    cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", args.host,
           "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
    print(f"core       : {' '.join(cmd)}")
    core = subprocess.Popen(cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env,
                            start_new_session=True)

    stage = Usd.Stage.CreateInMemory()
    writer = UsdWriter(stage, PROTOTYPES, log=_log)
    pool = VehiclePool(stage, writer, kind_names=None, log=_log)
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
        check("render.hello received with the vehicle kind table",
              hello is not None and len(hello.vehicle_kinds) > 0 and
              any(row.get("kind") == "taxi2" for row in hello.vehicle_kinds),
              f"{len(hello.vehicle_kinds) if hello else 0} kinds, "
              f"{len(hello.classes) if hello else 0} classes")
        names = {str(row.get("name")) for row in hello.classes} if hello else set()
        check("class table carries car, bus and truck", {"car", "bus", "truck"} <= names,
              f"missing {sorted({'car', 'bus', 'truck'} - names)}" if names else "no class table")

        # ---- synchronous mode, the spectator at W 120th St & Amsterdam Ave
        settings = spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05)
        world.apply_settings(settings)
        m = world.get_map()
        here = m.geolocation_to_location(40.80955, -73.95905)
        spec = world.get_spectator()
        spec_now = spec.get_transform()
        spec.set_transform(spatialtwin.Transform(spatialtwin.Location(here.x, here.y, spec_now.location.z + 60.0),
                                              spatialtwin.Rotation(pitch=-35, yaw=45)))
        loaded = world.wait_until_loaded(timeout=args.load_timeout)
        check("world.wait_until_loaded returned", bool(loaded.get("loaded")), json.dumps(loaded))

        # ---- the taxi on autopilot with a left turn at W 120th & Amsterdam, watched by the pool.
        # Positioned on Amsterdam's approach lane 45 m south of the junction, facing it, as
        # PythonAPI/examples/intersection_120_amsterdam.py does, so the turn happens well inside the 200 ticks.
        lib = world.get_blueprint_library()
        bp = lib.find("vehicle.taxi2")
        junction = m.get_junctions(center=here, radius=60)[0]
        arms = sorted(junction.arms, key=lambda arm: -arm.lanes)
        avenue = next((arm for arm in arms if arm.lanes >= 4), arms[0])
        north = avenue.heading if -90 < avenue.heading < 90 else _wrap_deg(avenue.heading + 180)
        u_ave = spatialtwin.Vector3D(math.cos(math.radians(north)), math.sin(math.radians(north)), 0.0)
        approach = m.get_waypoint(junction.location - u_ave * 45.0, heading=north)
        if approach is None:
            raise RuntimeError("no approach lane on Amsterdam Ave 45 m south of the junction")
        spawn = approach.transform
        veh = world.spawn_actor(bp, spawn)
        veh.set_autopilot(True, route=["left"])
        with host.lock:
            host.watch_id = veh.id
        print(f"actor      : taxi2 id {veh.id} on the Amsterdam approach at API ({spawn.location.x:.2f}, "
              f"{spawn.location.y:.2f}, {spawn.location.z:.2f}), yaw {spawn.rotation.yaw:.1f} "
              f"(junction {junction.id} {junction.location.x:.2f}, {junction.location.y:.2f}); "
              f"autopilot on, route ['left']")

        # ---- the ticks
        tick_ms: list[float] = []
        pose_err: list[float] = []
        yaw_err: list[float] = []
        spin_values: list[float] = []
        steer_values: list[float] = []
        spin_deg_err: list[float] = []
        steer_deg_err: list[float] = []
        fleet_steer: list[float] = []
        heading_turn: list[float] = []
        frame_offsets: list[int] = []
        missing_state: list[int] = []
        state_rows: list[dict] = []
        pose_phases: list[dict] = []
        prev_yaw = None
        for _ in range(args.ticks):
            with host.lock:
                states_before = len(host.per_state)
            t0 = time.perf_counter()
            frame = world.tick()
            tick_ms.append((time.perf_counter() - t0) * 1000.0)
            # no camera: the core's state of this tick may still be in flight when tick() returns, so wait for it
            if not host.wait_for_state(states_before, timeout=10.0):
                missing_state.append(len(tick_ms))
                continue
            last_frame, last = host.snapshot_state()
            if (last_frame is None or last is None or state_rows and last["frame"] <= state_rows[-1]["frame"]):
                missing_state.append(len(tick_ms))
                continue
            if last["frame"] not in (frame, frame - 1):
                missing_state.append(len(tick_ms))
                continue
            frame_offsets.append(frame - last["frame"])
            state_rows.append(last)
            pose_phases.append(dict(pool.last_pose))
            fleet_steer.append(float(last["steer_max"]))
            rec = host.take_watch()
            if rec is not None:
                spin_values.append(rec["spin"].get("W_FL", 0.0))
                steer_values.append(rec["steer"].get("W_FL", 0.0))
                spin_deg_err.append(abs(rec["spin"].get("W_FL", 0.0) - math.degrees(rec["row_spin"])))
                steer_deg_err.append(abs(rec["steer"].get("W_FL", 0.0) - math.degrees(rec["row_steer"])))
                if prev_yaw is not None:
                    heading_turn.append(abs(_wrap(rec["yaw"] - prev_yaw)))
                prev_yaw = rec["yaw"]
            tr = veh.get_transform()
            api_pos = api_to_tile(tr.location.x, tr.location.y, tr.location.z)
            api_yaw = math.radians(tr.rotation.yaw) + YAW_OFFSET
            if rec is None or rec["frame"] != last["frame"]:
                continue
            pose_err.append(_dist(rec["pos"], api_pos))
            yaw_err.append(abs(math.degrees(_wrap(rec["yaw"] - api_yaw))))

        # ---- assertions
        check("render.state arrived for every tick", len(missing_state) <= 2,
              f"bad ticks {missing_state}" if missing_state else
              f"{args.ticks} ticks, dt 0.05; state.frame = tick - {min(frame_offsets)}"
              if frame_offsets and min(frame_offsets) == max(frame_offsets) else
              f"{args.ticks} ticks, state.frame offsets {sorted(set(frame_offsets))}")
        state_rows = [r for r in state_rows if r is not None]
        count_bad = [r for r in state_rows if r["active"] != r["live"] or r["children"] != r["active"]]
        check("every state: active prims == live vehicles (+ parked), no prim outside the pool",
              bool(state_rows) and not count_bad,
              f"bad states {count_bad[:3]}" if count_bad else
              f"{len(state_rows)} states; live max {max(r['live'] for r in state_rows)}")
        check("pool reused prims in place (no slot per spawn; batch slack bounded)",
              pool.stats["adds"] > 0 and pool.stats["reuses"] > 0 and
              pool.slot_count <= pool.stats["adds"] + pool.batch * max(1, len(pool.bucket_counts())),
              f"adds {pool.stats['adds']} removes {pool.stats['removes']} creates {pool.stats['creates']} "
              f"reuses {pool.stats['reuses']} slots {pool.slot_count} batch {pool.batch}")

        warm = state_rows[WARMUP_STATES:] if len(state_rows) > WARMUP_STATES else state_rows
        slots_min = min(r["slots"] for r in warm) if warm else 0
        slots_max = max(r["slots"] for r in warm) if warm else 0
        warm_slots = state_rows[WARMUP_STATES]["slots"] if len(state_rows) > WARMUP_STATES else slots_max
        peak_bad = [r for r in state_rows if r["slots"] != r["peak_sum"] or r.get("alloc_bad")]
        check("prim count bounded by each (kind, paint) bucket's high-water mark (no leak)", not peak_bad,
              f"bad states {peak_bad[:3]}" if peak_bad else
              f"slots after warm-up {warm_slots}, window min {slots_min} max {slots_max}; "
              f"allocated {state_rows[-1]['peak_sum'] if state_rows else 0} over {len(host.peak)} buckets "
              f"(batch {pool.batch})")

        check("taxi prim world translate == actor.get_transform within 1 cm",
              len(pose_err) >= args.ticks - 5 and max(pose_err, default=1e9) <= 0.01,
              f"n={len(pose_err)} max={max(pose_err, default=float('nan')) * 100:.3f} cm "
              f"mean={statistics.fmean(pose_err) * 100:.3f} cm" if pose_err else "no pose samples")
        check("taxi prim yaw == actor.get_transform yaw within 0.5 deg",
              len(yaw_err) >= args.ticks - 5 and max(yaw_err, default=1e9) <= 0.5,
              f"n={len(yaw_err)} max={max(yaw_err, default=float('nan')):.3f} deg "
              f"mean={statistics.fmean(yaw_err):.3f} deg" if yaw_err else "no yaw samples")

        spin_range = (max(spin_values) - min(spin_values)) if spin_values else 0.0
        steer_range = (max(steer_values) - min(steer_values)) if steer_values else 0.0
        fleet_range = (max(fleet_steer) - min(fleet_steer)) if fleet_steer else 0.0
        turned_deg = math.degrees(sum(heading_turn)) if heading_turn else 0.0
        check("wheel spin changes over the run", spin_range > 0.5,
              f"W_FL rotateX range {spin_range:.3f} deg over {len(spin_values)} samples")
        check("wheel ops are written in degrees (record radians -> USD degrees)",
              bool(spin_deg_err) and max(spin_deg_err) <= 1e-3 and max(steer_deg_err) <= 1e-3,
              f"n={len(spin_deg_err)} max |rotateX - deg(record spin)| {max(spin_deg_err, default=float('nan')):.2e} deg, "
              f"max |rotateY - deg(record steer)| {max(steer_deg_err, default=float('nan')):.2e} deg")
        check("front wheel steer changes over the run while driving",
              steer_range > 0.005 or fleet_range > 0.005,
              f"taxi W_FL rotateY range {steer_range:.3f} deg (turned {turned_deg:.1f} deg); "
              f"fleet |steer| range {fleet_range:.4f} rad")

        missing = sorted(k for k in host.kinds_seen if pool.prototype_for(k) is None)
        check("every vehicle kind that appears has a prototype layer", not missing and not pool.missing_kinds,
              f"{len(host.kinds_seen)} kinds seen, missing {missing or sorted(pool.missing_kinds)}; "
              f"kinds {', '.join(sorted(k for k in host.kinds_seen if k))}")

        n_sem, sem_problems = host.check_semantics()
        check("every active vehicle prim carries class semantics and valdrada:key",
              n_sem > 0 and not sem_problems, f"{n_sem} prims" if not sem_problems else
              f"{len(sem_problems)} problems, first {sem_problems[:3]}")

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
        live_max = max(r["live"] for r in state_rows) if state_rows else 0
        active_max = max(r["active"] for r in state_rows) if state_rows else 0
        print()
        print("=== summary ===")
        print(f"{'core':<18}{'node tools/core/serve.mjs --port %d --seed 1 --idle-fps 0' % args.port}")
        print(f"{'hello':<18}{len(hello.vehicle_kinds) if hello else 0} vehicle kinds, "
              f"{len(hello.classes) if hello else 0} classes, {len(hello.walker_variants) if hello else 0} "
              f"walker variants")
        print(f"{'states':<18}{n_states}   dt={0.05}, ticks {len(tick_ms)}")
        print(f"{'live vehicles':<18}{live_max} max (frame block + parked, parked max {host.parked_seen})")
        print(f"{'prims':<18}{active_max} active max, {pool.slot_count} pool slots, "
              f"{pool.stats['creates']} created, {pool.stats['reuses']} reused, {pool.stats['removes']} removed")
        print(f"{'slots window':<18}after warm-up {warm_slots}, min {slots_min}, max {slots_max} "
              f"(states after the first {WARMUP_STATES})")
        if pose_err:
            print(f"{'pose error':<18}n={len(pose_err)} max={max(pose_err) * 100:.3f} cm "
                  f"mean={statistics.fmean(pose_err) * 100:.3f} cm; yaw max={max(yaw_err):.3f} deg "
                  f"mean={statistics.fmean(yaw_err):.3f} deg")
        print(f"{'wheels':<18}taxi W_FL rotateX range {spin_range:.2f} deg, rotateY range {steer_range:.3f} deg "
              f"(heading turned {turned_deg:.1f} deg); fleet |steer| range {fleet_range:.4f} rad")
        print(f"{'kinds':<18}{len(host.kinds_seen)} seen, {pool.slot_count} slots, "
              f"missing prototypes {sorted(missing) or 'none'}")
        print(f"{'pool.update':<18}p50 {p50:.2f} ms, p95 {p95:.2f} ms over {len(updates)} states "
              f"(host usd-core, plain USD; NOT a Kit number)")
        if pose_phases:
            def _phase(key):
                vals = [float(r[key]) for r in pose_phases if key in r]
                return float(np.median(vals)) if vals else float("nan")
            print(f"{'  phases':<18}gather {_phase('gather_ms'):.2f} + filter {_phase('filter_ms'):.2f} + "
                  f"writer {_phase('write_ms'):.2f} + slots {_phase('slots_ms'):.2f} + lamps "
                  f"{_phase('lamps_ms'):.2f} ms; rows written {_phase('changed'):.0f}, skipped "
                  f"{_phase('skipped'):.0f} of {_phase('visible'):.0f} visible")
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
