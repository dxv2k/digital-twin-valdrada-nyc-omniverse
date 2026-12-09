"""M0 headless Omniverse renderer: Isaac Sim / Kit process that serves rgb, depth and semantic captures to the core.

Run inside the valdrada-omniverse container (see tools/usd/omniverse/docker/docker-compose.yml, service `renderer`):

    /opt/isaac/bin/python tools/usd/omniverse/valdrada_omni/kit_host.py --host 127.0.0.1 --port 2000

or directly from this directory (the package's host half must be on sys.path):

    docker run --rm --runtime nvidia --ipc host --shm-size 8g -e NVIDIA_DRIVER_CAPABILITIES=all \\
      -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 -v "$PWD":/workspace/valdrada:ro \\
      -v valdrada-omniverse_omni-cache:/opt/ov --network host \\
      --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \\
      /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py --port 2000

The program is the protocol's renderer half in `client.py`, driven in `pump()` mode: the reader thread only queues
messages and every handler runs on this process's main thread, so all USD and Kit calls are legal. Before the client
connects, the static 24-tile stage is opened, the look is set (load_scene.py) and one warm-up render is made, so the
first `render.load` is answered with `pending: 0`. Then the loop holds `simulation_app.update()` between messages and
dispatches them; `render.capture` renders one Replicator frame per sensor group (capture.py).

    create_new_stage=False then omni.usd.get_context().new_stage()
        (with the default True, SimulationApp hangs forever in its headless viewport wait: S1 pitfall 1)
"""
from __future__ import annotations

import argparse
import faulthandler
import math
import os
import signal
import sys
import threading
import time
import traceback
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:                 # tools/usd/omniverse: import valdrada_omni
    sys.path.insert(0, str(HERE.parent))

from valdrada_omni import capture as capture_mod   # noqa: E402
from valdrada_omni import env as env_mod            # noqa: E402
from valdrada_omni import night as night_mod        # noqa: E402
from valdrada_omni import scene as scene_mod        # noqa: E402
from valdrada_omni.client import RendererClient     # noqa: E402
from valdrada_omni.actors import TRAIN_BYTES, VEHICLE_BYTES, WALKER_BYTES   # noqa: E402

SERVED = capture_mod.SERVED              # rgb, semantic, instance, depth, labels (labels.py serves the last two)
IDLE_UPDATE_S = 0.2          # Kit idle frame period: one discarded render product frame per ~200 ms


def _log(msg: str) -> None:
    print(f"[m0] {msg}", flush=True)


class Host:
    """RendererClient handlers: the capture side, the M0 state bookkeeping and the M1 vehicle pool (when enabled)."""

    def __init__(self, capturer: capture_mod.Capturer, *, pool=None, writer=None, walkers=None, log=_log,
                 state_every: int = 100, env=None, night=None, cull_union: bool = True):
        self.capturer = capturer
        self.env = env
        self.night = night
        self.pool = pool
        self.walkers = walkers
        self.writer = writer if writer is not None else getattr(pool, "writer", None)
        self.log = log
        self.state_every = max(1, int(state_every))
        self.hello = None
        self.states = 0
        self.loads = 0
        self.last_counts: dict | None = None
        self.update_ms: list[float] = []
        self.probe_id: int | None = None          # the newest API-spawned vehicle (the check's taxi)
        self.repaints = 0
        self.peak: dict = {}                      # per (kind, paint) bucket high-water (the pool's bound)
        self.last_table = None
        self._labels_dirty = True
        from valdrada_omni.pools import CullHistory
        self._cull_history = CullHistory() if cull_union else None

    # ---------------------------------------------------------------- messages
    def on_hello(self, hello) -> None:
        self.hello = hello
        names = {int(row["id"]): str(row["name"]) for row in hello.classes if "id" in row and "name" in row}
        by_name = {name: cid for cid, name in names.items()}
        if names:
            self.capturer.by_id = dict(names)
            self.capturer.by_name = dict(by_name)
            self.capturer.sky_id = int(by_name.get("sky", self.capturer.sky_id))
        missing = [name for name in ("building", "road", "sidewalk") if name not in by_name]
        self.log(f"hello      : {hello.protocol} api {hello.api_version}; {len(names)} classes, "
                 f"{len(hello.vehicle_kinds)} vehicle kinds, {len(hello.walker_variants)} walker variants, "
                 f"geo_origin {hello.geo_origin}")
        if missing:
            self.log(f"hello      : WARNING: the hello's class table has no {', '.join(missing)}")
        env = hello.env or {}
        self.log(f"hello      : env time_of_day={env.get('time_of_day')} night={env.get('night')} "
                 f"rain={env.get('rain')}; load seq={getattr(hello.load, 'seq', None)}")
        if self.env is not None:
            self.env.apply(env, source="hello")
        if self.pool is not None:
            self.pool.set_kinds(hello.vehicle_kinds)
            self.log(f"pool       : {len(hello.vehicle_kinds)} vehicle kinds registered")
        if self.walkers is not None:
            self.walkers.set_variants(hello.walker_variants)
            self.log(f"walkers    : {len(hello.walker_variants)} walker variants registered "
                     f"({sum(1 for v in hello.walker_variants if str(v.get('body', '')).startswith('RB_'))} Rocketbox)")
        self.capturer.labels.configure(hello)
        self.log(f"labels     : {len(self.capturer.labels.kind_sizes)} vehicle kinds sized, "
                 f"{len(self.capturer.labels.classes)} classes for the label block")

    def on_load(self, load) -> dict:
        self.loads += 1
        self.log(f"load       : seq={load.seq} frame={load.frame} tier={load.tier} "
                 f"tiles={len(load.tiles)} cells={len(load.cells)} chunks={len(load.chunks)}; "
                 f"the static block is already on the stage, answering pending 0")
        return {"pending": 0, "resident": {"tiles": "static scene.usda",
                                           "cells": len(load.cells), "chunks": len(load.chunks)}}

    def on_state(self, table) -> None:
        self.states += 1
        if self.env is not None:
            # preset -> night -> replay look, before the actors are drawn (spec 5.9)
            self.env.apply(getattr(table, "env", None) or {}, source="state")
        counts = dict(table.counts or {})
        moved = len(getattr(table.diff, "moved", ()) or ()) if table.diff is not None else 0
        frame = getattr(table.diff, "frame", 0)
        if self.pool is None:
            self.last_table = table
            self._labels_dirty = True
            if self.states == 1 or self.states % self.state_every == 0 or counts != self.last_counts:
                self.last_counts = counts
                self.log(f"state      : #{self.states} frame={frame} moved={moved} "
                         f"counts={counts} (M0 draws no actors; --no-actors)")
            return
        from pxr import Usd
        diff = getattr(table, "diff", None)
        self.log(f"m1begin states={self.states} frame={frame} "
                 f"adds={len(getattr(diff, 'adds', ()) or ())} removes={len(getattr(diff, 'removes', ()) or ())} "
                 f"active_before={self.pool.active_count} slots_before={self.pool.slot_count}")
        t0 = time.perf_counter()
        walker_counts = None
        t_w0 = t_w1 = 0.0
        with Usd.EditContext(self.capturer.stage, self.capturer.stage.GetSessionLayer()):
            drawn = self.pool.on_state(table)
            if self.walkers is not None:
                t_w0 = time.perf_counter()
                walker_counts = self.walkers.on_state(table)
        t_pool = time.perf_counter()
        sync = getattr(self.writer, "sync", None)
        if sync is not None:
            sync()                                   # Fabric attach outside the edit context (S3 build-then-attach)
        if self.walkers is not None:
            wsync = getattr(self.walkers.writer, "sync", None)
            if wsync is not None:
                wsync()                              # same build-then-attach rule for the walker fabric writer
            t_w1 = time.perf_counter()
        self.last_table = table
        self._labels_dirty = True
        elapsed = (time.perf_counter() - t0) * 1000.0
        block = getattr(table, "block", None)
        state_bytes = 0
        if block is not None:
            c = block.counts                       # the ATRK v1 frame block: header + fixed-size rows (actors.py)
            state_bytes = (8 + VEHICLE_BYTES * c["vehicles"] + WALKER_BYTES * c["walkers"]
                           + ((c["signals"] + 3) & ~3) + TRAIN_BYTES * c["trains"])
        self.update_ms.append(elapsed)
        self.last_counts = counts
        self.last_flow = {"adds": len(getattr(diff, "adds", ()) or ()), "removes": len(getattr(diff, "removes", ()) or ()),
                          "drawn": self.pool.cull_stats.get("drawn", self.pool.active_count),
                          "culled": self.pool.cull_stats.get("culled", 0)}
        for rec in (getattr(diff, "adds", ()) or ()):
            rid = int(rec.get("id", 1 << 60))
            if rid < 1_000_000 and rec.get("col") is not None:
                col = rec["col"]
                self.log(f"m1add frame={frame} actor={rid} path={self.pool.path_for(rid)} "
                         f"col={col[0]:.4f},{col[1]:.4f},{col[2]:.4f}")
        for ev in self.pool.take_paint_events():
            self.repaints += 1
            old, new = ev["old"], ev["new"]
            self.log(f"m1paint frame={frame} path={ev['path']} actor={ev['actor']} "
                     f"old={old[0]:.4f},{old[1]:.4f},{old[2]:.4f} new={new[0]:.4f},{new[1]:.4f},{new[2]:.4f}")
        buckets = self.pool.bucket_counts()
        for key, n in buckets.items():
            self.peak[key] = max(self.peak.get(key, 0), n)
        self._probe(table, frame)
        stats = self.pool.stats
        flow = getattr(self, "last_flow", {}) or {}
        pose = getattr(self.pool, "last_pose", {}) or {}
        self.log(f"m1state states={self.states} frame={frame} ms={elapsed:.2f} moved={moved} "
                 f"pool_ms={(t_pool - t0) * 1000.0:.2f} bytes={state_bytes} "
                 f"pose_gather={pose.get('gather_ms', 0.0):.2f} pose_filter={pose.get('filter_ms', 0.0):.2f} "
                 f"pose_write={pose.get('write_ms', 0.0):.2f} pose_slots={pose.get('slots_ms', 0.0):.2f} "
                 f"pose_lamps={pose.get('lamps_ms', 0.0):.2f} pose_total={pose.get('total_ms', 0.0):.2f} "
                 f"pose_changed={pose.get('changed', 0)} "
                 f"pose_skipped={pose.get('skipped', 0)} pose_visible={pose.get('visible', 0)} "
                 f"adds={flow.get('adds', 0)} removes={flow.get('removes', 0)} "
                 f"active={drawn['active']} slots={drawn['slots']} live={drawn['live']} "
                 f"parked={drawn['parked']} writes={getattr(self.writer, 'writes', 0)} "
                 f"repaints={stats['repaints']} stale={stats['stale_paint']} "
                 f"peak_sum={sum(self.pool.bucket_slot_counts().values())} "
                 f"expect_sum={sum(self.pool.batch * math.ceil(self.peak.get(k, 0) / self.pool.batch) for k in self.peak)} "
                 f"attach={getattr(self.writer, 'attach_count', 0)} "
                 f"attach_ms={getattr(self.writer, 'attach_ms', 0.0):.1f} "
                 f"sync_ms={getattr(self.writer, 'sync_ms', 0.0):.2f} "
                 f"reuse_ok={getattr(self.writer, 'reuse_ok', 0)} "
                 f"fwrites={getattr(self.writer, '_fabric_writes', 0)} "
                 f"uwrites={getattr(getattr(self.writer, 'usd', None), 'writes', 0)} "
                 f"pending={getattr(self.writer, '_pending_attach', None)} "
                 f"handles={len(getattr(self.writer, '_handles', ()))} "
                 f"fallbacks={getattr(self.writer, 'reuse_fallbacks', 0)} "
                 f"drawn={self.pool.cull_stats.get('drawn', drawn['active'])} "
                 f"culled={self.pool.cull_stats.get('culled', 0)} tris={self.pool.drawn_triangles()} "
                 f"taxi_id={self.probe_id} "
                 f"taxi_visible={self.pool.is_visible(self.probe_id) if self.probe_id else None}")
        if walker_counts is not None:
            wsw = self.walkers.writer
            st = self.walkers.stats
            wc = self.walkers.cull_stats
            wst = getattr(wsw, "stats", {}) or {}
            self.log(f"m1walkers states={self.states} frame={frame} ms={(t_w1 - t_w0) * 1000.0:.2f} "
                     f"live={walker_counts['live']} active={walker_counts['active']} "
                     f"slots={walker_counts['slots']} walkers={walker_counts['walkers']} "
                     f"adds={st['adds']} removes={st['removes']} creates={st['creates']} reuses={st['reuses']} "
                     f"skipped={st['skipped']} carla={st['carla_substituted']} "
                     f"writes={int(getattr(wsw, 'writes', 0))} froot={wst.get('fabric_root')} "
                     f"fskel={wst.get('fabric_skel')} "
                     f"uwrites={getattr(getattr(wsw, 'usd', None), 'writes', 0)} "
                     f"attach={getattr(wsw, 'attach_count', 0)} attach_ms={getattr(wsw, 'attach_ms', 0.0):.1f} "
                     f"sync_ms={getattr(wsw, 'sync_ms', 0.0):.2f} missing={getattr(wsw, 'missing_prims', 0)} "
                     f"anim_usd={getattr(wsw, 'anim_usd', 0)} pending={getattr(wsw, '_pending_attach', None)} "
                     f"drawn={wc.get('drawn', walker_counts['active'])} culled={wc.get('culled', 0)}")

    def _probe(self, table, frame: int) -> None:
        """Log the taxi's W_FL world orientation read back from Fabric: the wheel actually written this tick."""
        from valdrada_omni.actors import API_IDS_BELOW
        diff = getattr(table, "diff", None)
        for rec in (getattr(diff, "adds", ()) or ()):
            rid = int(rec.get("id", 1 << 60))
            if self.probe_id is None and rec.get("type") in ("vehicle", "parked") and rid < API_IDS_BELOW:
                self.probe_id = rid               # the first API-spawned vehicle (the check's taxi); never replaced
        if self.probe_id is None or self.writer is None:
            return
        path = self.pool.path_for(self.probe_id)
        if path is None:
            return
        pose = self.writer.read_wheel_pose(path, "W_FL")
        if pose is None:
            return
        q, p = pose["quat"], pose["pos"]
        rows = getattr(table, "vehicles", None)
        spin = steer = 0.0
        rowpos = (float("nan"),) * 3
        if rows is not None and len(rows):
            hit = np.nonzero(rows["id"] == self.probe_id)[0] if "id" in rows.dtype.names else ()
            if len(hit):
                i = hit[0]
                spin, steer = float(rows["spin"][i]), float(rows["steer"][i])
                rowpos = (float(rows["x"][i]), float(rows["y"][i]), float(rows["z"][i]))
        pose = self.pool.pose_for(self.probe_id) or {}
        slotpos = pose.get("pos") or (float("nan"),) * 3
        body = getattr(self.writer, "read_body_matrix", lambda _p: None)(path)
        bodypos = tuple(body[3][:3]) if body else None
        self.log(f"m1wheel frame={frame} id={self.probe_id} path={path} "
                 f"q={q[0]:.6f},{q[1]:.6f},{q[2]:.6f},{q[3]:.6f} "
                 f"p={p[0]:.3f},{p[1]:.3f},{p[2]:.3f} spin={spin:.4f} steer={steer:.4f} "
                 f"rowpos={rowpos[0]:.3f},{rowpos[1]:.3f},{rowpos[2]:.3f} "
                 f"slotpos={slotpos[0]:.3f},{slotpos[1]:.3f},{slotpos[2]:.3f} "
                 f"bodypos=" + (f"{bodypos[0]:.3f},{bodypos[1]:.3f},{bodypos[2]:.3f}" if bodypos else "none") +
                 f" visible={pose.get('visible')}")

    def on_capture(self, request):
        try:
            return self._on_capture(request)
        except Exception:                                  # noqa: BLE001 - the client logs one line; keep the stack
            self.log("capture failed:\n" + traceback.format_exc())
            raise

    def _settle_attach(self, request) -> float:
        """Render the just-added prims once and attach Fabric before the capture's own render (F3).

        `FabricWriter`/`FabricSkelWriter` attach after the prims have been through one render (S3's crash-free
        build-then-attach rule), and an attach only sees prims that existed when it ran. Without this, the capture of
        the tick that added an actor is that first render, so it cannot contain the actor and the next tick can. One
        throwaway render plus the attach here keeps the rule and puts the new prim in this tick's capture; the attach
        replays every active prim's newest pose (a re-attach creates fresh Fabric attributes). Costs one render only
        while a writer reports a pending new prim.
        """
        writers = [w for w in (self.writer, getattr(self.walkers, "writer", None)) if w is not None]
        pending = [w for w in writers if getattr(w, "attach_pending", None) and w.attach_pending()]
        if not pending:
            return 0.0
        t0 = time.perf_counter()
        if any(getattr(w, "needs_render", None) and w.needs_render() for w in pending):
            try:
                settle = getattr(self.capturer, "settle", None)
                if settle is not None:
                    settle(int(request.width), int(request.height))
            except Exception as exc:                     # noqa: BLE001 - a settle failure must not lose the capture
                self.log(f"capture    : settle render failed ({exc!r}); capturing without the pre-attach")
            else:
                for w in writers:                        # every rendered frame is counted by every writer
                    if hasattr(w, "rendered"):
                        w.rendered()
        for w in pending:
            sync = getattr(w, "sync", None)
            if sync is not None:
                sync()
        return (time.perf_counter() - t0) * 1000.0

    def _cull_cameras(self, request):
        """The camera blocks this capture's cull must keep drawn (`pools.CullHistory`)."""
        camera = getattr(request, "camera", None)
        if self._cull_history is None:
            return camera
        return self._cull_history.cameras(camera, getattr(request, "frame", None))

    def _on_capture(self, request):
        t_night0 = time.perf_counter()
        if self.night is not None:
            self.night.update_lights(getattr(request, "camera", None), self.pool)
        night_ms = (time.perf_counter() - t_night0) * 1000.0
        outs = {str(o) for o in getattr(request, "outputs", ())}
        if outs & {"instance", "labels"} and self._labels_dirty and self.last_table is not None:
            self.capturer.labels.update(self.pool, self.walkers, self.last_table)
            self._labels_dirty = False
        cull = None
        t_cull0 = time.perf_counter()
        wcull = None
        if self.pool is not None:
            # Visibility is authored like the pool's own writes: into the session layer, never the read-only export.
            from pxr import Usd
            with Usd.EditContext(self.capturer.stage, self.capturer.stage.GetSessionLayer()):
                cameras = self._cull_cameras(request)
                cull = self.pool.apply_cull(cameras)
                if self.walkers is not None:
                    wcull = self.walkers.apply_cull(cameras)
            if (cull and cull.get("changed")) or (wcull and wcull.get("changed")):
                self.capturer.rendered_set_changed = True      # the instance uid table is validated on the next read
        cull_ms = (time.perf_counter() - t_cull0) * 1000.0
        settle_ms = self._settle_attach(request)
        t0 = time.perf_counter()
        reply = self.capturer(request)
        if self.night is not None and isinstance(getattr(reply, "params", None), dict):
            timing_block = reply.params.get("timing")
            if isinstance(timing_block, dict):
                timing_block["night_light_ms"] = round(float(self.night.light_ms), 3)
        if self.writer is not None and hasattr(self.writer, "rendered"):
            self.writer.rendered()                # a capture's step is a render: Fabric may now attach the new prims
        if self.walkers is not None and hasattr(self.walkers.writer, "rendered"):
            self.walkers.writer.rendered()
        if self.pool is not None and cull is not None:
            self._log_semantics(request, reply)
            timing = (reply.params or {}).get("timing") or {}
            self.log(f"m1capture frame={getattr(request, 'frame', 0)} capture={getattr(request, 'capture', 0)} "
                     f"total_ms={(time.perf_counter() - t0) * 1000.0:.1f} cull_ms={cull_ms:.2f} "
                     f"settle={settle_ms:.1f} night_ms={night_ms:.2f} pose_ms={timing.get('pose_ms')} "
                     f"prepare_ms={timing.get('prepare_ms')} warm_ms={timing.get('warm_ms')} "
                     f"warm_passes={timing.get('exposure_warm_passes')} "
                     f"step={timing.get('step_ms')} read={timing.get('read_ms')} convert={timing.get('convert_ms')} "
                     f"instance={timing.get('instance_ms')} labels={timing.get('labels_ms')} "
                     f"instance_px={timing.get('instance_px')} "
                     f"ground_ms={timing.get('ground_ms')} subframes={timing.get('subframes')} "
                     f"drawn={cull['drawn']} culled={cull['culled']} changed={cull['changed']} "
                     f"tris={self.pool.drawn_triangles()}"
                     + ("" if wcull is None else
                        f" walkers_drawn={wcull['drawn']} walkers_culled={wcull['culled']} "
                        f"walkers_changed={wcull['changed']}"))
        return reply

    def _log_semantics(self, request, reply) -> None:
        """The drawn semantic plane's class histogram (evidence for the car blob check; one short line per capture)."""
        outs = [str(o) for o in getattr(request, "outputs", ())]
        if "semantic" not in outs or not reply.blobs:
            return
        k = outs.index("semantic")
        if k >= len(reply.blobs):
            return
        try:
            sem = np.frombuffer(reply.blobs[k], dtype=np.uint8)
            counts = np.bincount(sem, minlength=256)          # one pass: no sort (this line must not cost a capture)
            car = int(self.capturer.by_name.get("car", 19))
            ped = int(self.capturer.by_name.get("pedestrian", 23))
            top = sorted(((int(counts[i]), i) for i in range(1, 256) if counts[i]), reverse=True)[:6]
            self.log(f"m1sem frame={getattr(request, 'frame', 0)} nonzero={int(sem.size - counts[0])} "
                     f"car={int(counts[car])} pedestrian={int(counts[ped])} classes={int(np.count_nonzero(counts))} "
                     f"top=" + ",".join(f"{v}:{c}" for c, v in top))
        except Exception as exc:                   # noqa: BLE001 - diagnostics must never break a capture
            self.log(f"m1sem frame={getattr(request, 'frame', 0)} failed: {exc!r}")

    def on_error(self, err) -> None:
        self.log(f"core error : {err.code}: {err.message or ''}")


def _log_sim_inventory(stage, *, pool=None, walkers=None) -> None:
    """One line of evidence that /Sim holds only the live pools (the recorded take is gone)."""
    sim = stage.GetPrimAtPath("/Sim")
    if not sim:
        _log("sim        : /Sim absent (no pool root)")
        return
    parts = []
    for child in sim.GetChildren():
        active = sum(1 for grandchild in child.GetChildren() if grandchild.IsActive())
        parts.append(f"{child.GetName()}({active} active children)")
    recorded = [name for name in ("Pedestrians", "Signals", "Prototypes", "Trains", "Boats")
                if stage.GetPrimAtPath(f"/Sim/{name}")]
    _log("sim        : /Sim children " + (", ".join(parts) or "none")
         + f"; recorded containers still composed: {recorded or 'none'}"
         + (f"; vehicle root {pool.root_path}" if pool is not None else "")
         + (f"; walker root {walkers.root_path}" if walkers is not None else ""))

def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="the core's host (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=2000, help="the core's renderer port (default 2000)")
    ap.add_argument("--scene", default=None, help="stage to open; default $VALDADA_SCENE or out/usd/scene.usda")
    ap.add_argument("--repo", default=None, help="repository root; default $VALDADA_REPO or this file's repository")
    ap.add_argument("--width", type=int, default=1280, help="SimulationApp window width (warm-up product size)")
    ap.add_argument("--height", type=int, default=720, help="SimulationApp window height")
    ap.add_argument("--subframes", type=int, default=2, help="Replicator rt_subframes per capture (S1: 2 with AA off)")
    ap.add_argument("--aa", choices=("default", "off", "taa"), default="default",
                    help="/rtx/post/aa/op: default keeps Kit's (TAA in this profile), off = 0 (S1: no temporal ghost), "
                         "taa = 3")
    ap.add_argument("--dlss", type=int, choices=(0, 1, 2), default=0,
                    help="/rtx/post/dlss/execMode (S1: 0 off; 1/2 cost +28/+60 ms per step)")
    ap.add_argument("--state-every", type=int, default=100, help="log every Nth render.state when counts hold")
    ap.add_argument("--load-timeout", type=float, default=300.0,
                    help="seconds to wait for the stage's file loads before proceeding (textures keep streaming in renders)")
    ap.add_argument("--no-scene", action="store_true", help="debug: skip the stage (empty world, no tiles)")
    ap.add_argument("--no-actors", action="store_true",
                    help="M0 behaviour: do not draw the core's vehicles or walkers (no pools, no Fabric writes)")
    ap.add_argument("--no-walkers", action="store_true",
                    help="draw the vehicles but not the walkers (skips the WalkerPool and its skeleton writes)")
    ap.add_argument("--writer", choices=("fabric", "usd"), default="fabric",
                    help="pose writer when actors are drawn (default fabric: the S3 crash-free path)")
    ap.add_argument("--renderer-ground-labels", action="store_true",
                    help="keep the renderer's own ground classes and tell the core (ground_classes: renderer), so the "
                         "core adds no depth and fills nothing; also $VALDADA_RENDERER_GROUND_LABELS=1")
    ap.add_argument("--label-source", choices=("instance", "semantic"), default="instance",
                    help="instance: instance_id_segmentation_fast (default); semantic: experimental one-annotator "
                         "class+valdrada_key path")
    ap.add_argument("--instance-readout", choices=("fast", "legacy"), default="fast",
                    help="fast: read the raw uint32 uid plane and a cached uid->path map (default); legacy: "
                         "Replicator's get_data(), which rebuilds the stage-wide idToLabels dict every capture")
    ap.add_argument("--instance-label-budget", choices=scene_mod.INSTANCE_BUDGET_LEVELS, default=None,
                    help="static-scenery label budget: full (default, as exported), instancers (release tree/"
                         "furniture PointInstancer labels), static (release every class outside /Sim: simulates a "
                         "merged class-only export; actor pool roots keep their uids)")
    ap.add_argument("--amodal-cuboid", action="store_true",
                    help="opt in to the experimental projected-cuboid amodal fields (hello amodal:true)")
    ap.add_argument("--cull-union", action=argparse.BooleanOptionalAction, default=True,
                    help="cull against the cameras of this and the previous frame (default on: capture groups at "
                         "different poses do not toggle each other's prims, 5-20 s per capture); --no-cull-union is the "
                         "old one-camera cull")
    ap.add_argument("--cull-frustum", action=argparse.BooleanOptionalAction, default=True,
                    help="hide vehicles whose bounding sphere is outside the capture camera's frustum (default on; "
                         "exact: a hidden prim has no projection in the image)")
    ap.add_argument("--cull-distance", type=float, default=0.0,
                    help="additionally hide vehicles whose whole bounding sphere is farther than this from the capture "
                         "camera (metres; 0 = off). Only honest when the camera cannot resolve the vehicle")
    ap.add_argument("--cull-margin", type=float, default=0.0,
                    help="extra metres added to each frustum half-space (testing a looser rule; 0 is conservative)")
    ap.add_argument("--no-env", action="store_true",
                    help="M0-M2 behaviour: no preset/night/look application and no per-camera exposure")
    ap.add_argument("--env-report", default=None,
                    help="write the effective environment after every change (latest + history) to this JSON path")
    ap.add_argument("--exposure-k", type=float, default=env_mod.EXPOSURE_K,
                    help="additive EV calibration of Kit's exposure scale (default %.3f)" % env_mod.EXPOSURE_K)
    ap.add_argument("--no-night-emission", action="store_true",
                    help="Part B off: no window emissive, no street lamps, no vehicle beams (the A/B control)")
    ap.add_argument("--night-lights-flag", default=None,
                    help="A/B control for check_m3: a file whose text selects the lights that stay on (`0` none, `l` street "
                         "lamps only, `b` vehicle beams only, else both; windows always stay); read at every capture. "
                         "Default: no flag")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    faulthandler.enable()                       # a hard Kit crash still dumps the Python stacks to the container log
    t_proc = time.perf_counter()
    # Fabric transforms are only rendered by the OmniHydra fast scene delegate (S3 pitfall 1); with actors off the
    # renderer stays exactly M0's (the USD scene delegate).
    extra_args = [] if args.no_actors else ["--/omnihydra/useFastSceneDelegate=true"]
    _log(f"starting SimulationApp (headless {args.width}x{args.height}, create_new_stage=False, "
         f"args {extra_args or 'none'})")
    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": True, "width": args.width, "height": args.height,
                                    "create_new_stage": False, "extra_args": extra_args})
    _log(f"SimulationApp ready in {time.perf_counter() - t_proc:.1f} s")

    import carb.settings  # noqa: F401,E402
    import omni.kit.app  # noqa: E402
    import omni.replicator.core as rep  # noqa: F401,E402
    import omni.usd  # noqa: E402

    # The anti-aliasing / DLSS settings S1 measured (s1_report.md sections 2, 4 and 7): AA off (op 0) removes the
    # temporal smear entirely (S1 ghost mean 0.022 at k=2, 0.147 at k=1, vs 0.5-0.7 with TAA) and is 8-18 ms/step
    # cheaper; DLSS execMode 0 is the default and 1/2 only cost time.
    cs = carb.settings.get_settings()
    aa_op = {"default": None, "off": 0, "taa": 3}[args.aa]
    if aa_op is not None:
        cs.set("/rtx/post/aa/op", aa_op)
    cs.set("/rtx/post/dlss/execMode", int(args.dlss))
    _log(f"rtx        : aa {args.aa} (/rtx/post/aa/op={cs.get('/rtx/post/aa/op')}), "
         f"dlss execMode={cs.get('/rtx/post/dlss/execMode')}, rt_subframes={args.subframes}")

    app = omni.kit.app.get_app()  # noqa: F841 - imported for its side effect (the app is the process)
    ctx = omni.usd.get_context()
    repo = scene_mod.repo_root(args.repo)

    if args.no_scene:
        ctx.new_stage()
        for _ in range(2):
            simulation_app.update()
        stage = ctx.get_stage()
        _log("stage      : --no-scene: empty stage (debug)")
    else:
        stage = scene_mod.open_stage(ctx, simulation_app, scene_mod.scene_path(repo, args.scene),
                                     log=_log, timeout=args.load_timeout)
        scene_mod.fit_semantic_budget(stage, log=_log)
        budget = args.instance_label_budget or scene_mod.instance_label_budget()
        if budget != "full":
            scene_mod.release_instance_labels(stage, budget, log=_log)
    scene_mod.setup_look(stage, repo=repo, log=_log, env=not args.no_env)
    applier = None
    night = None
    if not args.no_env:
        applier = env_mod.EnvApplier(stage, repo, log=_log, report_path=args.env_report)
        if not args.no_night_emission:
            night = night_mod.NightLayer(stage, repo, log=_log, lights_flag=args.night_lights_flag)
            applier.night_hook = night.apply_night
            night.apply_night(0.0)
        else:
            _log("night      : disabled (--no-night-emission)")
        applier.apply({"time_of_day": "day"}, source="init")   # the warm-up render compiles the day dome

    pool = writer = None
    if not args.no_actors:
        from pxr import Usd
        from valdrada_omni.pools import CullPolicy, VehiclePool
        from valdrada_omni.writers import FabricWriter, UsdWriter
        prototypes = repo / "out" / "usd" / "vehicles"
        cull = CullPolicy(frustum=args.cull_frustum, distance_m=args.cull_distance, margin_m=args.cull_margin)
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            if args.writer == "fabric":
                writer = FabricWriter(stage, prototypes, log=_log)
            else:
                writer = UsdWriter(stage, prototypes, log=_log)
            pool = VehiclePool(stage, writer, log=_log, cull=cull)
        _log(f"pool       : {args.writer} writer, root {pool.root_path}, prototypes {prototypes}; cull "
             f"frustum={cull.frustum} distance={cull.distance_m} m margin={cull.margin_m} m")
    walkers = None
    if not args.no_actors and not args.no_walkers:
        from valdrada_omni.walker_pool import WalkerPool
        from valdrada_omni.walker_writers import FabricSkelWriter, UsdSkelWriter
        walker_dir = repo / "out" / "usd" / "walkers"
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            if args.writer == "fabric":
                skel_writer = FabricSkelWriter(stage, walker_dir, log=_log)
            else:
                skel_writer = UsdSkelWriter(stage, walker_dir, log=_log)
            walkers = WalkerPool(stage, skel_writer, log=_log, cull=cull)
        _log(f"walkers    : {args.writer} skeleton writer, root {walkers.root_path}, layers {walker_dir}; "
             f"cull frustum={cull.frustum} distance={cull.distance_m} m margin={cull.margin_m} m")
    elif not args.no_actors:
        _log("walkers    : disabled (--no-walkers)")

    capturer = capture_mod.Capturer(log=_log, rt_subframes=args.subframes, label_source=args.label_source,
                                    amodal_enabled=args.amodal_cuboid, instance_readout=args.instance_readout)
    capturer.attach_stage(stage)
    if applier is not None:
        capturer.exposure = env_mod.ExposureController(applier, log=_log, k=args.exposure_k)
        capturer.exposure.attach(stage, capturer.camera_path)
    else:
        _log("env        : disabled (--no-env): M0-M2 static sun/dome, no exposure hook")
    if args.no_scene or not capturer.pose_from_scene_camera():
        _log("capture    : no /Cam in the stage; warm-up from the capture camera's default pose")
    for _ in range(3):
        simulation_app.update()
    capturer.warmup(args.width, args.height)

    host = Host(capturer, pool=pool, writer=writer, walkers=walkers, log=_log, state_every=args.state_every,
                env=applier, night=night, cull_union=args.cull_union)
    _log_sim_inventory(stage, pool=pool, walkers=walkers)
    client = RendererClient(args.host, args.port, handlers=host, outputs=list(SERVED),
                            renderer="omniverse", amodal=bool(args.amodal_cuboid), log=_log)
    if scene_mod.renderer_ground_labels():
        scene_mod.hello_with_renderer_ground_labels(client)
        _log("renderer   : --renderer-ground-labels: hello says ground_classes renderer (the core fills nothing)")
    stop = threading.Event()

    def _terminate(signum, frame):                       # noqa: ARG001 - signal handler signature
        _log(f"signal {signum}: stopping")
        stop.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, _terminate)

    answered = 0
    try:
        client.link.start()
        _log(f"renderer   : ready, attaching to {args.host}:{args.port} (outputs {', '.join(SERVED)})")
        last_report = time.monotonic()
        last_update = 0.0
        while not stop.is_set():
            # pump() blocks on the link while the queue is empty, so a capture's step() runs as soon as it arrives.
            # An active render product renders on *every* app.update() (S1), so idle updates are throttled: a frame
            # goes to Kit only when no message was dispatched and the last idle update is older than IDLE_UPDATE_S.
            # During a synchronous tick (state -> capture -> result) no idle frame is rendered at all.
            try:
                n = client.pump(timeout=0.05)
            except BaseException:                    # the finally's os._exit(0) would swallow the traceback
                _log("renderer   : handler failed:\n" + traceback.format_exc())
                raise
            now = time.monotonic()
            if n == 0 and now - last_update >= IDLE_UPDATE_S:
                simulation_app.update()
                if writer is not None and hasattr(writer, "rendered"):
                    writer.rendered()
                if walkers is not None and hasattr(walkers.writer, "rendered"):
                    walkers.writer.rendered()
                last_update = time.monotonic()
            elif n == 0 and not client.link.connected:
                time.sleep(0.05)
            if now - last_report >= 60.0:
                last_report = now
                first = capturer.first_capture_ms
                _log(f"renderer   : {client.format_stats()}  states={host.states} loads={host.loads}  "
                     f"first capture={'-' if first is None else f'{first:.0f} ms'}  "
                     f"last counts={host.last_counts}")
    finally:
        try:
            answered = client.stop()
        except Exception as exc:                         # noqa: BLE001 - still close the app
            _log(f"renderer   : stop failed: {exc!r}")
        _log(f"renderer   : stopped, {answered} waiting capture(s) answered renderer_exiting; "
             f"{client.format_stats()}")
        # Kit's native teardown can deadlock (the NVBug 5948099 class of shutdown hang): never wait on it forever.
        threading.Timer(15.0, lambda: os._exit(0)).start()
        try:
            simulation_app.close()
        except Exception as exc:                         # noqa: BLE001
            _log(f"renderer   : SimulationApp.close failed: {exc!r}")
        os._exit(0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
