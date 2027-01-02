"""M0 headless Omniverse renderer: Isaac Sim / Kit process that serves rgb, depth and semantic captures to the core.

Run inside the valdrada-omniverse container (see renderer/docker/docker-compose.yml, service `renderer`):

    /opt/isaac/bin/python renderer/valdrada_omni/kit_host.py --host 127.0.0.1 --port 2000

or directly from this directory (the package's host half must be on sys.path):

    docker run --rm --runtime nvidia --ipc host --shm-size 8g -e NVIDIA_DRIVER_CAPABILITIES=all \\
      -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 -v "$PWD":/workspace/valdrada:ro \\
      -v valdrada-omniverse_omni-cache:/opt/ov --network host \\
      --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \\
      /opt/isaac/bin/python /workspace/valdrada/renderer/valdrada_omni/kit_host.py --port 2000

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
if str(HERE.parent) not in sys.path:                 # renderer: import valdrada_omni
    sys.path.insert(0, str(HERE.parent))

from valdrada_omni import capture as capture_mod   # noqa: E402
from valdrada_omni import env as env_mod            # noqa: E402
from valdrada_omni import look as look_mod          # noqa: E402
from valdrada_omni import night as night_mod        # noqa: E402
from valdrada_omni import scene as scene_mod        # noqa: E402
from valdrada_omni import stream as stream_mod      # noqa: E402
from valdrada_omni.client import RendererClient     # noqa: E402
from valdrada_omni.actors import TRAIN_BYTES, VEHICLE_BYTES, WALKER_BYTES   # noqa: E402

IDLE_UPDATE_S = 0.2          # Kit idle frame period: one discarded render product frame per ~200 ms

# ---------------------------------------------------------------- quality tiers (rows 3, 72; UEClient.cpp:129-176)
# The Omniverse counterpart of Unreal's Data/tiers.json: the same four tiers, the same direction (low switches the
# expensive lighting off, cinematic buys samples), applied to RTX's documented carb settings. "high" is Kit 106.5's own
# state and writes NOTHING (Kit's values are AO, GI and reflections on, maxMipCount 15; the sample / bounce counts and the
# streaming budget keys are unset there, so the row's numbers for them are reference values for the ordering only, not
# defaults: writing them changed the night frame's raw median by 0.15 EV). A default run is the old behaviour; rt_subframes is 2.
# `max_mip` is the renderer's texture-resolution ceiling (/rtx-transient/resourcemanager/maxMipCount: 11 = 1024,
# 12 = 2048, 16 = 32768), Kit's equivalent of Unreal's r.Streaming.PoolSize/Nanite pool: 106.5 exposes no global
# render-target-resolution scale for a render product, so the tier's resolution budget is the texture resolution.
QUALITY_SETTINGS = {
    "low": {"ao": False, "ao_samples": (1, 3), "gi": False, "gi_bounces": 1, "gi_samples": 1,
            "reflections": False, "reflection_bounces": 1, "reflection_samples": 1,
            "max_mip": 11, "texture_budget": 0.35, "subframes": 1},
    "medium": {"ao": True, "ao_samples": (2, 6), "gi": False, "gi_bounces": 1, "gi_samples": 1,
               "reflections": False, "reflection_bounces": 1, "reflection_samples": 1,
               "max_mip": 12, "texture_budget": 0.5, "subframes": 2},
    "high": {"ao": True, "ao_samples": (3, 9), "gi": True, "gi_bounces": 2, "gi_samples": 1,
             "reflections": True, "reflection_bounces": 1, "reflection_samples": 1,
             "max_mip": 15, "texture_budget": 0.6, "subframes": 2},
    "cinematic": {"ao": True, "ao_samples": (6, 18), "gi": True, "gi_bounces": 3, "gi_samples": 2,
                  "reflections": True, "reflection_bounces": 2, "reflection_samples": 2,
                  "max_mip": 16, "texture_budget": 0.8, "subframes": 4},
}


UNLOAD_RECYCLE = 8                  # --stream: near tiles unloaded since the last new render product that make the host recreate it

# What a capture that broke on its render product says: the semantic uid table is full (capture.py), the annotators came back
# empty, or the table's overflow left a CUDA error in the readback ("Warp CUDA error 1: invalid argument", measured on Kit with
# the table past 65,533). Only these are retried on a new product; any other failure is raised as it is.
PRODUCT_FAILURES = ("uid pixels unmapped", "annotators returned no pixels", "carry no", "has no outputs:dataPtr",
                    "CUDA error", "Warp copy error")


def product_failure(exc: BaseException) -> bool:
    return isinstance(exc, RuntimeError) and any(s in str(exc) for s in PRODUCT_FAILURES)


def quality_settings(tier: str) -> dict:
    """One tier's settings (a copy: callers mutate subframes/readback without touching the table)."""
    try:
        return dict(QUALITY_SETTINGS[str(tier).lower()])
    except KeyError:
        raise ValueError(f"quality {tier!r} is not one of {', '.join(QUALITY_SETTINGS)}") from None


_KIT_ORIGINAL: dict = {}      # id(settings) -> {key: Kit's value before apply_quality's first write}


def apply_quality(settings, tier: str, *, log=None) -> dict:
    """Apply a tier's RTX settings and read them back; returns {"tier", "subframes", "set"} for the log/evidence."""
    log = log or _log
    q = quality_settings(tier)
    values = {
        "/rtx/ambientOcclusion/enabled": bool(q["ao"]),
        "/rtx/ambientOcclusion/minSamples": int(q["ao_samples"][0]),
        "/rtx/ambientOcclusion/maxSamples": int(q["ao_samples"][1]),
        "/rtx/indirectDiffuse/enabled": bool(q["gi"]),
        "/rtx/indirectDiffuse/maxBounces": int(q["gi_bounces"]),
        "/rtx/indirectDiffuse/fetchSampleCount": int(q["gi_samples"]),
        "/rtx/reflections/enabled": bool(q["reflections"]),
        "/rtx/reflections/maxReflectionBounces": int(q["reflection_bounces"]),
        "/rtx/reflections/sampledLighting/samplesPerPixel": int(q["reflection_samples"]),
        "/rtx-transient/resourcemanager/maxMipCount": int(q["max_mip"]),
        "/rtx-transient/resourcemanager/texturestreaming/memoryBudget": float(q["texture_budget"]),
    }
    # Kit's own values, read once before the first write: "high" IS Kit's state, so it writes nothing and puts these back when
    # a lower or higher tier was applied before (a --quality-flag A/B). Measured on Kit 106.5 (2026-12-10): AO, GI and
    # reflections are on, maxMipCount is 15, and the sample / bounce counts and the streaming budget keys are UNSET; writing
    # the table's numbers for them under "high" lowered the night frame's raw median by 0.15 EV (docs/reports/README_M3.md section 9).
    original = _KIT_ORIGINAL.setdefault(id(settings), {})
    for key in values:
        if key not in original:
            original[key] = settings.get(key)
    if str(tier).lower() == "high":
        for key, value in original.items():
            if settings.get(key) == value:
                continue
            if value is not None:
                settings.set(key, value)
            elif hasattr(settings, "destroy_item"):
                settings.destroy_item(key)
    else:
        for key, value in values.items():
            settings.set(key, value)
    readback = {key: settings.get(key) for key in values}
    log(f"tier        : {tier}  ao={readback['/rtx/ambientOcclusion/enabled']} "
        f"({readback['/rtx/ambientOcclusion/minSamples']}-{readback['/rtx/ambientOcclusion/maxSamples']} samples) "
        f"gi={readback['/rtx/indirectDiffuse/enabled']} ({readback['/rtx/indirectDiffuse/maxBounces']} bounces) "
        f"reflections={readback['/rtx/reflections/enabled']}  "
        f"max_mip={readback['/rtx-transient/resourcemanager/maxMipCount']}  "
        f"texture_budget={readback['/rtx-transient/resourcemanager/texturestreaming/memoryBudget']}  "
        f"subframes={q['subframes']}" + ("  (Kit's own values, nothing written)" if str(tier).lower() == "high" else ""))
    return {"tier": str(tier).lower(), "subframes": int(q["subframes"]), "set": readback}


# ---------------------------------------------------------------- anti-aliasing hold (rows 20, 21; Lamps2, Lamps3)
# Kit 106.5 ships /rtx-transient/post/aa/limitedOps = True: only the DLSS family is an allowed /rtx/post/aa/op, so an
# `--aa off` write (op 0) was taken back to 3 once rendering started (read back 3 mid-run; startup still logged 0). The
# `--aa` value now holds: limitedOps off for a non-DLSS op (on for `dlss`, Kit's own profile), the op read back after the
# warm-up (fatal if it did not take) and re-asserted, loudly, before every capture.
# The default is FXAA (Lamps3, check_actors_parity.py lampaa, 3 police cars, brake and blinker, lens-interior lag in
# ticks to 50 % / 90 % of the change, on/off; still-frame noise as mean |dRGB| per channel and px changed by > 60):
#   fxaa (op 2)  0/0, 0/0    0.418/255, 598 px   spatial only: no history, no temporal ghost on moving actors/labels
#   off  (op 0)  0/0, 0/0    0.386/255, 280 px   aliased edges
#   taa  (op 1)  0/0, 2/1    0.535/255, 900 px
#   dlss (op 3)  2/-, 7/-    0.720/255, 1443 px  Kit's own default before: a lamp change never settled off in 8 ticks
#   dlaa (op 4)  1/-, 5/-    0.443/255, 41 px
AA_KEY = "/rtx/post/aa/op"
AA_LIMITED_KEY = "/rtx-transient/post/aa/limitedOps"
AA_OPS = {"off": 0, "taa": 1, "fxaa": 2, "dlss": 3, "dlaa": 4}


def hold_aa(settings, op: int | None) -> None:
    """Write the anti-aliasing op: Kit's limitedOps profile (the DLSS family only) for DLSS (3), off for any other."""
    if op is None:
        return
    settings.set(AA_LIMITED_KEY, op == AA_OPS["dlss"])
    settings.set(AA_KEY, int(op))


def verify_aa(settings, op: int | None, where: str, *, log=None) -> bool:
    """True when the anti-aliasing op is the one asked for; otherwise log it, write it again and say if it took."""
    if op is None or settings.get(AA_KEY) == op:
        return True
    (log or _log)(f"rtx        : AA REVERTED at {where}: {AA_KEY}={settings.get(AA_KEY)} (asked {op}, "
                  f"limitedOps={settings.get(AA_LIMITED_KEY)}); writing it again")
    hold_aa(settings, op)
    return settings.get(AA_KEY) == op


def read_quality_flag(path) -> str | None:
    """The tier in an A/B flag file (the --night-lights-flag pattern); None when absent or not a tier name."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            tier = handle.read().strip().lower()
    except OSError:
        return None
    return tier if tier in QUALITY_SETTINGS else None


# ---------------------------------------------------------------- load status (rows 12, 66; UEStreaming.cpp:354-407)
def kit_load_status() -> dict:
    """Kit's asset/hydra status: files still loading and whether a streaming system is busy.

    `get_stage_loading_status()` is the context's own texture/MDL/sublayer file count (the API Kit's XR tests use to
    wait for materials); `get_stage_streaming_status()` is true while texture or geometry streaming is working. Kit
    106.5 exposes no PSO/shader-compile counter, so a GPU pipeline compile is not visible here.
    """
    status = {"assets": 0, "streaming": 0, "message": "", "error": None}
    try:
        import omni.usd
        context = omni.usd.get_context()
    except Exception as exc:                      # noqa: BLE001 - the probe runs on every load refresh
        status["error"] = repr(exc)
        return status
    if context is None:
        return status
    try:
        message, loaded, total = context.get_stage_loading_status()
        loaded, total = int(loaded or 0), int(total or 0)
        status["message"] = str(message or "")
        status["assets"] = max(0, total - loaded) if total > loaded else 0
    except Exception as exc:                      # noqa: BLE001
        status["error"] = repr(exc)
    try:
        status["streaming"] = 1 if context.get_stage_streaming_status() else 0
    except Exception as exc:                      # noqa: BLE001
        status["error"] = repr(exc)
    return status


def stage_level_count(stage) -> int:
    """The static stage's map blocks: the tile prims under /World/Tiles (Unreal's streamed levels)."""
    if stage is None:
        return 0
    try:
        for path in ("/World/Tiles", "/Tiles"):
            prim = stage.GetPrimAtPath(path)
            if prim:
                return len(prim.GetChildren())
        return len(stage.GetUsedLayers())
    except Exception:                              # noqa: BLE001 - a status count must never stop the renderer
        return 0


def _log(msg: str) -> None:
    print(f"[m0] {msg}", flush=True)



class Host:
    """RendererClient handlers: the capture side, the M0 state bookkeeping and the M1 vehicle pool (when enabled)."""

    def __init__(self, capturer: capture_mod.Capturer, *, pool=None, writer=None, walkers=None, props=None, parked=None, log=_log,
                 state_every: int = 100, env=None, night=None, cull_union: bool = True,
                 status_fn=None, stage_levels=None, streaming_grace_s: float = 2.0,
                 stream=None, stream_update=None, stream_gate_s: float = 60.0, stream_table_recycle: int = 0):
        self.capturer = capturer
        self.env = env
        self.night = night
        self.pool = pool
        self.walkers = walkers
        self.props = props                         # props.PropPool: the actors whose pose the API's client owns
        self.parked = parked                       # parked.ParkedPool (--no-labels); without it the vehicle pool draws them
        self.writer = writer if writer is not None else getattr(pool, "writer", None)
        self.log = log
        self.state_every = max(1, int(state_every))
        self.hello = None
        self.view: dict = {}                      # the hello's view block (row 6)
        self.train_kinds: list[str] = []          # the hello's train kinds, for the trains draw (row 6)
        self.states = 0
        self.aa_op: int | None = None               # main(): the explicit --aa op, re-asserted before every capture
        self.loads = 0
        self.last_load = None
        self.pending = 0                          # render.loaded pending, from Kit's asset/hydra status
        self.resident: dict | None = None
        self.status_fn = status_fn
        self.stage_levels = stage_levels
        self.reported_pending = 0
        self._logged_pending = 0
        self._last_report = 0.0
        self._last_poll = 0.0
        # Kit's streaming-busy flag alone never settles while nothing is rendered, so it only counts as `compiling`
        # for a short window after a load set or a capture starts render work; real file loads always count (row 12)
        self.streaming_grace_s = max(0.0, float(streaming_grace_s))
        self._streaming_until = 0.0
        self.captures = 0
        self.last_counts: dict | None = None
        self.update_ms: list[float] = []
        self.probe_id: int | None = None          # the newest API-spawned vehicle (the check's taxi)
        self.repaints = 0
        self.peak: dict = {}                      # per (kind, paint) bucket high-water (the pool's bound)
        self.last_table = None
        self._labels_dirty = True
        from valdrada_omni.pools import CullHistory
        self._cull_history = CullHistory() if cull_union else None
        # --stream: the tile stream (stream.TileStream over stream_usd.StageTiles). Stepped by the main loop (`stream_step`,
        # one chunk per app.update()) and by a capture that has to wait for its camera's tiles (`stream_gate`).
        self.stream = stream
        self.stream_update = stream_update        # the Kit main loop's `simulation_app.update`
        self.stream_gate_s = max(0.0, float(stream_gate_s))
        self.stream_steps = 0
        self.last_stream_ms = 0.0
        self._settle_until = 0.0
        self.table_recycle = max(0, int(stream_table_recycle))   # --stream: recreate the render product at this uid-table fill
        self.table_recycles = 0
        self.unloaded_since_recycle = 0            # near tiles unloaded since the render product was last recreated

    # ---------------------------------------------------------------- messages
    def on_hello(self, hello) -> None:
        self.hello = hello
        self.view = dict(getattr(hello, "view", None) or {})
        self.train_kinds = [str(kind) for kind in (getattr(hello, "train_kinds", None) or ())]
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
            self.pool.set_train_kinds(self.train_kinds)         # ParActors: parity row 24, the train pool's kind table
        if self.walkers is not None:
            self.walkers.set_variants(hello.walker_variants)
            self.log(f"walkers    : {len(hello.walker_variants)} walker variants registered "
                     f"({sum(1 for v in hello.walker_variants if str(v.get('body', '')).startswith('RB_'))} Rocketbox)")
        self.capturer.labels.configure(hello)
        self.log(f"labels     : {len(self.capturer.labels.kind_sizes)} vehicle kinds sized, "
                 f"{len(self.capturer.labels.classes)} classes for the label block")
        self.log(f"hello      : view pos={self.view.get('pos')} fov={self.view.get('fov_y_deg')}; "
                 f"train kinds {self.train_kinds or 'none'}")

    def mark_activity(self) -> None:
        """Start (or extend) the window in which Kit's streaming-busy flag counts as real work."""
        self._streaming_until = time.monotonic() + self.streaming_grace_s

    def on_load(self, load) -> dict:
        self.loads += 1
        self.last_load = load
        if self.stream is not None:
            cameras = stream_mod.cameras_of(load)
            if cameras:                                  # a load with no camera at all would unload the city
                self.stream.observe(cameras)
        pending, resident = self.load_report(load)
        self.pending, self.resident = pending, resident
        self.reported_pending = pending
        self._logged_pending = pending
        self._last_report = time.monotonic()
        self.log(f"load       : seq={load.seq} frame={load.frame} tier={load.tier} "
                 f"tiles={len(load.tiles)} cells={len(load.cells)} chunks={len(load.chunks)}; "
                 f"pending {pending} (compiling {resident['compiling']})")
        self.log(f"load       : resident levels {resident['levels']} cells {resident['cells']} "
                 f"levels_pending {resident['levels_pending']} cells_pending {resident['cells_pending']} "
                 f"compiling {resident['compiling']}")
        return {"pending": pending, "resident": resident}

    # ---------------------------------------------------------------- load status (rows 12, 66)
    def _kit_status(self) -> dict:
        """The injected Kit status probe (`kit_load_status` in the Kit host); zeros in the host-only checks."""
        if self.status_fn is None:
            return {}
        try:
            return dict(self.status_fn() or {})
        except Exception as exc:                   # noqa: BLE001 - a probe must never lose the load answer
            self.log(f"load       : status probe failed: {exc!r}")
            return {}

    def load_report(self, load) -> tuple[int, dict]:
        """Unreal's render.loaded answer (UEStreaming.cpp:354-407) from Kit's own asset/hydra status.

        `compiling` is the work Kit reports: files still loading (textures, MDL modules, sublayers) plus a busy
        texture/geometry streaming system for a short window after a load set or a capture starts render work. Kit
        106.5 exposes no PSO/shader-compile counter, so a pipeline compile is not counted. The static stage has no
        cell tables, so `cells_pending` is 0 and every level is open.
        """
        status = self._kit_status()
        assets = int(status.get("assets", 0) or 0)
        # a real file load always counts. The streaming-busy flag alone is only evidence of work once this renderer has
        # been asked to render (a capture) and only while that work is fresh: on a renderer nothing has captured yet,
        # Kit reports streaming busy forever, which would hold world.wait_until_loaded() before the first tick.
        streaming = int(status.get("streaming", 0) or 0)
        if streaming and not assets and (not self.captures or time.monotonic() >= self._streaming_until):
            streaming = 0
        compiling = assets + streaming
        if self.stream is not None:
            rep = self.stream.report(list(load.cells) + list(load.cells_missing))
            # for a short window after a toggle the new payloads' files have not started loading yet: count one more
            settling = 1 if time.monotonic() < self._settle_until else 0
            levels_pending = int(rep["levels_pending"]) + settling
            resident = {"tiles": rep["near"], "levels": rep["near"] + rep["far"], "cells": len(load.cells),
                        "chunks": len(load.chunks), "levels_pending": levels_pending,
                        "cells_pending": int(rep["cells_pending"]), "compiling": compiling, "far": rep["far"],
                        "night": rep["night"], "buildings": rep["buildings"], "uids": rep["uids"]}
            if status.get("message"):
                resident["status"] = str(status["message"])
            return compiling + levels_pending, resident
        levels = int(self.stage_levels) if self.stage_levels is not None else len(load.tiles)
        resident = {"tiles": "static scene.usda", "levels": levels, "cells": len(load.cells),
                    "chunks": len(load.chunks), "levels_pending": 0, "cells_pending": 0,
                    "compiling": compiling}
        if status.get("message"):
            resident["status"] = str(status["message"])
        return compiling, resident

    # ---------------------------------------------------------------- Kit's semantic uid table (--stream)
    def guard_uid_table(self, at: int | None = None) -> bool:
        """Recreate the render product when Kit's semantic uid table holds `at` entries (default `table_recycle`).

        omni.syntheticdata's uint16 table (limit 65,533) is filled by every prim the renderer draws and a payload unload gives
        nothing back (measured on Kit: 13 load/unload cycles of the same 4 tiles overflow it, labels or no labels), so a
        streaming renderer hits the limit after ~50 tile loads and from then on every plane (rgb, depth, semantic) is empty
        for good. A new render product has an empty table (measured: 24 cycles clean with a new product each). The next
        capture builds it (~3 s); the tiles already in are entered again when it first draws them.
        """
        limit = self.table_recycle if at is None else int(at)
        if self.stream is None or limit <= 0:
            return False
        count = self.capturer.semantic_uid_count()
        if count is None or count < limit:
            return False
        if self.capturer.recycle_product(f"uid table {count} >= {limit}"):
            self.table_recycles += 1
            self.unloaded_since_recycle = 0
            return True
        return False

    # ---------------------------------------------------------------- the tile stream (--stream)
    def stream_step(self) -> bool:
        """One chunk of tile work (`TileStream.step`: at most N payloads in, M out, one LoadAndUnload).

        True when payloads were toggled: the caller then pumps one `simulation_app.update()` so Kit composes and draws
        between chunks. Actors under /Sim are never touched; the instance uid table is revalidated on the next read.
        """
        if self.stream is None or not self.stream.has_work():
            return False
        self.guard_uid_table()                   # before the chunk's prims are drawn, not after the table overflowed
        t0 = time.perf_counter()
        res = self.stream.step()
        self.last_stream_ms = (time.perf_counter() - t0) * 1000.0
        if not res:
            return False
        self.stream_steps += 1
        self.mark_activity()
        self._settle_until = time.monotonic() + self.streaming_grace_s
        self.capturer.rendered_set_changed = True               # the rendered set changed: validate the uid table once
        if self.table_recycle > 0:
            # The uid table only fills (an unload gives nothing back) and its counter is only read after a capture: a teleport
            # (the tiles of the old place going out) adds ~25,000 entries between two reads and overflowed it from 40,000 on.
            # Recycle the product once the old place has largely gone, so the new place fills an empty table.
            self.unloaded_since_recycle += len(res.near_unloaded)
            if self.unloaded_since_recycle >= UNLOAD_RECYCLE:
                if self.capturer.recycle_product(f"teleport: {self.unloaded_since_recycle} near tiles unloaded since the last new product"):
                    self.table_recycles += 1
                self.unloaded_since_recycle = 0       # no product (none built yet) means an empty table already
        self.capturer.labels.invalidate_instance_map()
        self.log(f"stream     : step {self.stream_steps} in {self.last_stream_ms:.0f} ms: "
                 f"+{len(res.near_loaded)} near +{len(res.near_reloaded)} reloaded -{len(res.near_unloaded)} near "
                 f"+{len(res.far_loaded)} far -{len(res.far_unloaded)} far "
                 f"cells hidden {len(res.cells_hidden)} shown {len(res.cells_shown)}"
                 + (f"; REFUSED {[(t.kind, t.key) for t in res.failed]}" if res.failed else "")
                 + f"; in: {len(self.stream.resident)} near {len(self.stream.far_resident)} far; uid table "
                 f"{getattr(self.capturer, 'semantic_uid_count', lambda: None)()}")
        return True

    def stream_gate(self, request) -> float:
        """Hold a capture until the tiles round its camera are in (the core never gates a capture on `pending`).

        The camera is pinned into the stream, then chunks run with an app.update() between them until the 3x3 tiles
        round it are in (known tiles only) or `stream_gate_s` has passed. Returns the milliseconds it waited.
        """
        if self.stream is None or self.stream_update is None:
            return 0.0
        pos = (getattr(request, "camera", None) or {}).get("pos")
        if not pos or len(pos) < 3:
            return 0.0
        x, z = float(pos[0]), float(pos[2])
        t0 = time.monotonic()
        steps = 0
        self.stream.pin([(x, z)])
        try:
            while not self.stream.ready_around(x, z) and time.monotonic() - t0 < self.stream_gate_s:
                if not self.stream_step():
                    break
                self.stream_update()
                steps += 1
            if steps:
                for _ in range(2):                            # let the last chunk compose before the capture renders
                    self.stream_update()
        finally:
            self.stream.unpin()
        waited = (time.monotonic() - t0) * 1000.0
        if steps:
            ok = self.stream.ready_around(x, z)
            self.log(f"stream     : capture {getattr(request, 'capture', 0)} waited {waited:.0f} ms for the tiles round "
                     f"({x:.0f}, {z:.0f}) in {steps} chunks" + ("" if ok else "; NOT READY (timeout or caps)"))
        return waited

    def refresh_load(self, client, *, min_interval: float = 1.0) -> bool:
        """Re-send render.loaded while Kit is still compiling (Unreal's ReportLoaded sends while P pending).

        Called from the main loop on every pass: Kit's status is read at most every `min(min_interval, 0.25)` s, and a
        report is sent only when the pending count changed (the 0 that releases `world.wait_until_loaded()`) or while
        pending > 0 once per `min_interval`. At pending 0 nothing is sent: the core answers every render.loaded, and a
        send per pass kept the loop from ever reaching its idle `simulation_app.update()`.
        """
        if self.resident is None or client is None:
            return False
        load = getattr(client, "last_load", None) or self.last_load       # the CURRENT connection's load set (a reconnect)
        if load is None:
            return False
        now = time.monotonic()
        if now - self._last_poll < min(min_interval, 0.25):
            return False
        self._last_poll = now
        pending, resident = self.load_report(load)
        self.pending, self.resident = pending, resident
        if pending == self.reported_pending and not (pending > 0 and now - self._last_report >= min_interval):
            return False
        sent = bool(client.report_loaded(pending, resident))
        if sent:
            self.reported_pending = pending
            self._last_report = now
        if pending != self._logged_pending:
            self._logged_pending = pending
            self.log(f"load       : pending {pending} (compiling {resident['compiling']})")
        return sent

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
            if self.parked is not None:
                self.parked.on_state(table.diff)
            if self.walkers is not None:
                t_w0 = time.perf_counter()
                walker_counts = self.walkers.on_state(table)
            if self.props is not None:
                self.props.on_state(table)
        t_pool = time.perf_counter()
        sync = getattr(self.writer, "sync", None)
        if sync is not None:
            sync()                                   # Fabric attach outside the edit context (S3 build-then-attach)
        if self.walkers is not None:
            wsync = getattr(self.walkers.writer, "sync", None)
            if wsync is not None:
                wsync()                              # same build-then-attach rule for the walker fabric writer
            t_w1 = time.perf_counter()
        if self.props is not None:
            self.props.sync()
        self.last_table = table
        if self.stream is not None:
            self.guard_uid_table()                   # a burst of adds (a teleport's actors) fills the table between two chunks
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
                     f"skipped={st['skipped']} skipped_full={self.walkers.skipped_full} waiting={len(self.walkers._skipped)} "
                     f"evicted={self.walkers.evicted} carla={st['carla_substituted']} "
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
        self.captures += 1
        self.mark_activity()                       # a capture renders: streaming may continue for a moment after it
        try:
            return self._on_capture(request)
        except Exception:                                  # noqa: BLE001 - the client logs one line; keep the stack
            self.log("capture failed:\n" + traceback.format_exc())
            raise

    def _writers(self) -> list:
        """Everything that writes poses to Fabric."""
        return [w for w in (self.writer, getattr(self.walkers, "writer", None), self.props) if w is not None]

    def attach_pending(self) -> bool:
        """New prims are waiting for Fabric."""
        return any(w.attach_pending() for w in self._writers() if hasattr(w, "attach_pending"))

    def sync(self) -> None:
        for w in self._writers():
            if hasattr(w, "sync"):
                w.sync()

    def rendered(self) -> None:
        """A frame was rendered: Fabric may now attach the prims that were in it."""
        for w in self._writers():
            if hasattr(w, "rendered"):
                w.rendered()

    def _settle_attach(self, request) -> float:
        """Render the just-added prims once and attach Fabric before the capture's own render (F3).

        `FabricWriter`/`FabricSkelWriter` attach after the prims have been through one render (S3's crash-free
        build-then-attach rule), and an attach only sees prims that existed when it ran. Without this, the capture of
        the tick that added an actor is that first render, so it cannot contain the actor and the next tick can. One
        throwaway render plus the attach here keeps the rule and puts the new prim in this tick's capture; the attach
        replays every active prim's newest pose (a re-attach creates fresh Fabric attributes). Costs one render only
        while a writer reports a pending new prim.
        """
        pending = [w for w in self._writers() if getattr(w, "attach_pending", None) and w.attach_pending()]
        if not pending:
            return 0.0
        t0 = time.perf_counter()
        if any(getattr(w, "needs_render", None) and w.needs_render() for w in pending):
            try:
                settle = getattr(self.capturer, "settle", None)
                if settle is not None:
                    side = capture_mod.request_tile_side(request)
                    settle(int(request.width), int(request.height), **({"tile_max_side": side} if side else {}))
            except Exception as exc:                     # noqa: BLE001 - a settle failure must not lose the capture
                self.log(f"capture    : settle render failed ({exc!r}); capturing without the pre-attach")
            else:
                self.rendered()                          # every rendered frame is counted by every writer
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
        gate_ms = self.stream_gate(request) if self.stream is not None else 0.0
        self.guard_uid_table()                     # the gate's last renders may have filled the table: capture on a new product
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
        if self.aa_op is not None:
            import carb.settings
            verify_aa(carb.settings.get_settings(), self.aa_op, f"capture {getattr(request, 'capture', 0)}", log=self.log)
        try:
            reply = self.capturer(request)
        except Exception as exc:                             # noqa: BLE001 - one retry on a new product (full uid table, empty planes)
            if self.stream is None or not product_failure(exc):
                raise
            self.log(f"capture    : failed ({exc!r}); retrying on a new render product")
            if not self.capturer.recycle_product("capture failed"):
                raise
            reply = self.capturer(request)
        if self.night is not None and isinstance(getattr(reply, "params", None), dict):
            timing_block = reply.params.get("timing")
            if isinstance(timing_block, dict):
                timing_block["night_light_ms"] = round(float(self.night.light_ms), 3)
        if self.stream is not None and isinstance(getattr(reply, "params", None), dict):
            timing_block = reply.params.get("timing")
            if isinstance(timing_block, dict):
                timing_block["stream_gate_ms"] = round(gate_ms, 1)
        self.rendered()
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
    ap.add_argument("--quality", choices=tuple(QUALITY_SETTINGS), default="high",
                    help="the hello's tier and this renderer's RTX tier (default high = Kit's defaults): low/medium "
                         "switch Unreal's low/medium effects off (AO, GI, reflections), cinematic buys samples "
                         "(UEClient.cpp:129-176)")
    ap.add_argument("--gpu", type=int, default=None,
                    help="render GPU index (Kit /renderer/activeGpu; default None = the first GPU, headless)")
    ap.add_argument("--quality-flag", default=None,
                    help="A/B control: a file whose text names a tier (low/medium/high/cinematic), re-applied when it "
                         "changes; lets one Kit session measure two tiers. Default: the --quality value")
    ap.add_argument("--scene", default=None, help="stage to open; default $VALDADA_SCENE or out/usd/scene.usda")
    ap.add_argument("--repo", default=None, help="repository root; default $VALDADA_REPO or this file's repository")
    ap.add_argument("--width", type=int, default=1280, help="SimulationApp window width (warm-up product size)")
    ap.add_argument("--height", type=int, default=720, help="SimulationApp window height")
    ap.add_argument("--subframes", type=int, default=None,
                    help="Replicator rt_subframes per capture (default: the quality tier's, high/cinematic as before)")
    ap.add_argument("--aa", choices=tuple(AA_OPS), default="fxaa",
                    help="/rtx/post/aa/op: fxaa = 2 (default: spatial, no history; a lamp change shows on the next "
                         "frame), off = 0, taa = 1, dlss = 3 (Kit's own profile, limitedOps on), dlaa = 4")
    ap.add_argument("--dlss", type=int, choices=(0, 1, 2), default=0,
                    help="/rtx/post/dlss/execMode (S1: 0 off; 1/2 cost +28/+60 ms per step)")
    ap.add_argument("--state-every", type=int, default=100, help="log every Nth render.state when counts hold")
    ap.add_argument("--load-timeout", type=float, default=300.0,
                    help="seconds to wait for the stage's file loads before proceeding (textures keep streaming in renders)")
    ap.add_argument("--no-scene", action="store_true", help="debug: skip the stage (empty world, no tiles)")
    ap.add_argument("--stream", action="store_true",
                    help="whole-city mode: open the master stage (default out/usd_full/scene_full.usda) with no payload "
                         "loaded and load/unload 512 m tile payloads and 2,048 m far cells round every camera of the "
                         "core's load set (stream.py); the hello asks the core for the cameras (load_cameras). Off: the "
                         "static 24-tile stage, unchanged")
    ap.add_argument("--stream-max-tiles", type=int, default=stream_mod.MAX_TILES,
                    help="--stream: hard cap on resident near tiles (default %(default)s)")
    ap.add_argument("--stream-max-buildings", type=int, default=stream_mod.MAX_BUILDINGS,
                    help="--stream: hard cap on the buildings of the resident near tiles (default %(default)s)")
    ap.add_argument("--stream-uid-budget", type=int, default=stream_mod.UID_BUDGET,
                    help="--stream: cap on the entries the resident tiles take in Kit's semantic uid table (a tile's labelled prims "
                         "plus the instances of its labelled instancers: the export meta's uids.total + trees + furniture; a far "
                         "tile 64), so a new render product's table fits with room to grow (default %(default)s)")
    ap.add_argument("--stream-loads", type=int, default=stream_mod.MAX_LOADS,
                    help="--stream: payloads loaded per chunk, one app.update() between chunks (default %(default)s)")
    ap.add_argument("--stream-unloads", type=int, default=stream_mod.MAX_UNLOADS,
                    help="--stream: payloads unloaded per chunk (default %(default)s)")
    ap.add_argument("--stream-far-radius", type=float, default=stream_mod.FAR_LOAD_RADIUS,
                    help="--stream: metres round a camera within which far cells are shown; 0 = no far cells (default %(default)s)")
    ap.add_argument("--stream-far-hide-min-near", type=int, default=1,
                    help="--stream: with far_cells.json beside the master, a far cell (one 512 m piece of a far tile) is hidden "
                         "exactly while its near tile is in (any value above 0); without it the whole far tile hides once this many "
                         "of its near tiles are in; 0 never hides anything (far shells then overlap the near buildings) "
                         "(default %(default)s)")
    ap.add_argument("--stream-gate-s", type=float, default=60.0,
                    help="--stream: longest a capture waits for the tiles round its camera, in seconds (default %(default)s)")
    ap.add_argument("--stream-texture-budget", type=float, default=0.0,
                    help="--stream: share of GPU memory Kit's texture streaming may hold; 0 leaves Kit's value (default %(default)s). "
                         "Measured with 0.3: no change in the GPU growth over teleports (22.2 vs 21.8 GiB after four)")
    ap.add_argument("--stream-ready-block", action="store_true",
                    help="--stream: render.loaded counts only the tiles within one tile of each camera (and the far cells): "
                         "world.wait_until_loaded returns when that block is in and the outer ring keeps loading behind it")
    ap.add_argument("--stream-table-recycle", type=int, default=stream_mod.TABLE_RECYCLE,
                    help="--stream: Kit's semantic uid table (omni.syntheticdata, 65,533 entries) is filled by every drawn prim and "
                         "never emptied by an unload; at this fill the render product is recreated, which empties it (~3 s). "
                         "Without it the table overflows after ~50 tile loads and every plane comes back empty; 0 = never "
                         "(default %(default)s)")
    ap.add_argument("--stream-box", type=float, nargs=4, default=None, metavar=("X0", "Z0", "X1", "Z1"),
                    help="--stream: load every near tile touching this box (metres, x east, z south) and every far tile within "
                         "--stream-far-radius of it before the renderer says ready, and never load or unload again. Needs "
                         "--no-labels: so many tiles overflow Kit's semantic uid table")
    ap.add_argument("--no-labels", action="store_true",
                    help="serve rgb and depth only: no semantic or instance annotator, so no uid table, no caps on the tiles and "
                         "no recycling of the render product. Depth then reaches to the far plane instead of 1,000 m")
    ap.add_argument("--look", default=None, metavar="FILE.yaml",
                    help="a fixed daylight look (look.py): the block isaac.look of FILE over the one of configs/defaults.yaml. "
                         "The environment presets, the exposure control and the night layer are off")
    ap.add_argument("--no-actors", action="store_true",
                    help="M0 behaviour: do not draw the core's vehicles or walkers (no pools, no Fabric writes)")
    ap.add_argument("--stream-walker-slots", type=int, default=240,
                    help="--stream: the pedestrian pool's size, fixed (0: unbounded). Each slot is its own skinned mesh, ~11 MiB of GPU, and "
                         "an unbounded pool filled the 24 GiB card in six teleports; at the cap a new walker re-binds a free slot (the "
                         "nearest to the view first) and is not drawn when none is free (default %(default)s)")
    ap.add_argument("--no-walkers", action="store_true",
                    help="draw the vehicles but not the walkers (skips the WalkerPool and its skeleton writes)")
    ap.add_argument("--glass", action=argparse.BooleanOptionalAction, default=True,
                    help="bind the vehicles' glass to Unreal's opaque dark glossy material (default on; --no-glass keeps the "
                         "prototypes' own translucent glass: the A/B control)")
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
    ap.add_argument("--default-aerial", action=argparse.BooleanOptionalAction, default=True,
                    help="Unreal's default aerial perspective (scale 0.25 from 100 m) as RTX distance fog before a take sets a "
                         "look (default on; --no-default-aerial is the A/B control)")
    ap.add_argument("--exposure-k", type=float, default=env_mod.EXPOSURE_K,
                    help="additive EV calibration of Kit's exposure scale (default %.3f)" % env_mod.EXPOSURE_K)
    ap.add_argument("--no-night-emission", action="store_true",
                    help="Part B off: no window emissive, no street lamps, no vehicle beams (the A/B control)")
    ap.add_argument("--night-lights-flag", default=None,
                    help="A/B control for check_m3: a file whose text selects the lights that stay on (`0` none, `l` street "
                         "lamps only, `b` vehicle beams only, else both; windows always stay); read at every capture. "
                         "Default: no flag")
    ap.add_argument("--pt-warmup", action="store_true",
                    help="render one path-traced frame at start: its shaders compile on the first one (minutes on a cold "
                         "cache) and the core waits 180 s for a capture; use it on a host that serves path-traced cameras")
    ap.add_argument("--park", action=argparse.BooleanOptionalAction, default=True,
                    help="--stream: hide a pooled vehicle or walker Fabric holds by moving it 5 km under the ground (a Fabric Set) instead of "
                         "a USD visibility edit, which costs ~45 ms of the next app.update per prim (a teleport edits ~2,000: 30-90 s). "
                         "--no-park is the A/B control (default on)")
    ap.add_argument("--dev-session", default=None, metavar="DIR",
                    help="persistent dev renderer: poll DIR for kit_session.py requests (reload the valdrada_omni code, "
                         "re-attach to another core) between messages; off by default (docs/reports/README_dev_session.md)")
    return ap.parse_args(argv)


def normalize_args(args: argparse.Namespace) -> argparse.Namespace:
    """rt_subframes is the quality tier's unless --subframes was given (a dev-session reload's flags go through here too)."""
    if args.stream_box:
        if not (args.stream and args.no_labels):
            raise SystemExit("kit_host: --stream-box needs --stream and --no-labels")
        x0, z0, x1, z1 = args.stream_box
        if not (x0 < x1 and z0 < z1):
            raise SystemExit("kit_host: --stream-box X0 Z0 X1 Z1 needs X0 < X1 and Z0 < Z1")
    if args.no_labels:
        args.stream_table_recycle = 0
    if args.look:
        args.no_env = args.no_night_emission = True
    args.subframes_explicit = args.subframes is not None
    args.subframes = int(args.subframes) if args.subframes is not None else int(quality_settings(args.quality)["subframes"])
    return args


def configure_rtx(args):
    """The AA / DLSS / quality-tier carb settings of a start; returns (carb settings, the --aa op)."""
    import carb.settings

    # The anti-aliasing / DLSS settings S1 measured (docs/reports/s1_report.md sections 2, 4 and 7): AA off (op 0) removes the
    # temporal smear entirely (S1 ghost mean 0.022 at k=2, 0.147 at k=1, vs 0.5-0.7 with TAA) and is 8-18 ms/step
    # cheaper; DLSS execMode 0 is the default and 1/2 only cost time.
    cs = carb.settings.get_settings()
    aa_op = AA_OPS[args.aa]
    hold_aa(cs, aa_op)
    cs.set("/rtx/post/dlss/execMode", int(args.dlss))
    applied = apply_quality(cs, args.quality, log=_log)     # row 3/72: the tier's RTX settings, read back
    _log(f"rtx        : aa {args.aa} (/rtx/post/aa/op={cs.get('/rtx/post/aa/op')}, "
         f"limitedOps={cs.get(AA_LIMITED_KEY)}), dlss execMode={cs.get('/rtx/post/dlss/execMode')}, "
         f"rt_subframes={args.subframes} (tier {applied['tier']})")
    return cs, aa_op


def open_scene(args, ctx, simulation_app):
    """The static stage: opened (or empty with --no-scene), semantic uid budget fitted. The slow part of a cold start.

    --stream opens the whole-city master with nothing loaded instead (`LOAD_NONE`) and fits no uid budget: the tiles are
    class-labelled by the exporter and `stream.TileStream` budgets their uids as it loads them.
    """
    repo = scene_mod.repo_root(args.repo)
    if args.no_scene:
        ctx.new_stage()
        for _ in range(2):
            simulation_app.update()
        stage = ctx.get_stage()
        _log("stage      : --no-scene: empty stage (debug)")
    elif getattr(args, "stream", False):
        import omni.usd

        stage = scene_mod.open_stage(ctx, simulation_app, scene_mod.scene_path(repo, args.scene, stream=True),
                                     log=_log, timeout=args.load_timeout,
                                     load_set=omni.usd.UsdContextInitialLoadSet.LOAD_NONE)
        scene_mod.release_sim_payload(stage, log=_log)      # /Sim is a payload of the master: the pools need a loaded root
        budget = float(getattr(args, "stream_texture_budget", 0.0) or 0.0)
        if budget > 0.0:
            import carb.settings
            carb.settings.get_settings().set("/rtx-transient/resourcemanager/texturestreaming/memoryBudget", budget)
            _log(f"stream     : texture streaming budget {budget:.2f} of GPU memory")
        _log("semantic   : --stream: no whole-stage uid fit; the tile stream budgets uids per tile "
             "(--instance-label-budget does not apply)")
    else:
        stage = scene_mod.open_stage(ctx, simulation_app, scene_mod.scene_path(repo, args.scene),
                                     log=_log, timeout=args.load_timeout)
        scene_mod.fit_semantic_budget(stage, log=_log)
        budget = args.instance_label_budget or scene_mod.instance_label_budget()
        if budget != "full":
            scene_mod.release_instance_labels(stage, budget, log=_log)
    return stage


def build_stream(args, stage):
    """(TileStream, StageTiles) over the opened master stage: the catalog is the export's meta of the tiles the stage has."""
    from valdrada_omni import stream_usd

    adapter = stream_usd.StageTiles(stage, log=_log, ground=not args.no_labels, drop_cells=bool(args.stream_box))
    stale = adapter.unload_all()                       # a stage a previous (dev-session) stream left tiles in starts empty
    if stale:
        _log(f"stream     : {stale} payload(s) of an earlier stream were still in the stage: unloaded")
    root = Path(stage.GetRootLayer().realPath).parent
    catalog = stream_mod.TileCatalog.from_export(root).restricted(adapter.near_keys(), adapter.far_keys())
    caps = {"max_tiles": args.stream_max_tiles, "max_buildings": args.stream_max_buildings, "uid_budget": args.stream_uid_budget}
    if args.no_labels:                                 # the caps keep Kit's uid table from overflowing: it is not in use
        caps = dict.fromkeys(caps, sys.maxsize)
    if args.stream_box:
        caps["max_far"] = len(catalog.far)
    config = stream_mod.StreamConfig(
        **caps, box=tuple(args.stream_box) if args.stream_box else None,
        max_loads=max(1, args.stream_loads), max_unloads=max(1, args.stream_unloads),
        far_radius=max(0.0, args.stream_far_radius), far_hide_min_near=args.stream_far_hide_min_near,
        ready_block=bool(getattr(args, "stream_ready_block", False)))
    stream = stream_mod.TileStream(catalog, adapter, config, log=_log)
    _log(f"stream     : {len(catalog.near)} near tiles and {len(catalog.far)} far tiles "
         f"({len(catalog.far_cells)} far cells: " + ("a far cell hides exactly while its near tile is in" if catalog.far_cells
         else "NO far_cells.json, a far tile hides whole") + f") on the stage {root}; "
         f"caps {config.max_tiles} tiles / {config.max_buildings} buildings / uids "
         f"{stream._near_uid_budget}; {config.max_loads} in + {config.max_unloads} out per chunk; "
         f"far radius {config.far_radius:.0f} m; base variant {'night' if adapter.base_night else 'day'}")
    return stream, adapter


def preload(stream, simulation_app, quiet: int = 20, timeout_s: float = 1800.0) -> None:
    """--stream-box: load the whole fixed set, then step Kit until no file has been in flight for `quiet` frames."""
    t0 = time.perf_counter()
    while stream.has_work() and stream.step():
        simulation_app.update()
    n = 0
    while n < quiet and time.perf_counter() - t0 < timeout_s:
        simulation_app.update()
        n = 0 if kit_load_status()["assets"] else n + 1
    _log(f"stream     : box {stream.cfg.box}: {len(stream.resident)} near tiles and {len(stream.far_resident)} far tiles "
         f"loaded in {time.perf_counter() - t0:.1f} s")


def night_hook(night, stream):
    """The env's night hook: the 24-tile overlay's `apply_night` as before, plus the tile stream's day/night variant."""
    if stream is None:
        return night.apply_night if night is not None else None

    def hook(value):
        if night is not None:
            night.apply_night(value)
        stream.set_night(value)

    return hook


def build_host(args, simulation_app, stage, cs, aa_op):
    """Everything the renderer creates on the open stage (look, env, night, pools, capturer, warm-up, Host, client).

    The part of a start that follows `open_scene`; the dev session runs it again after a code reload. Returns a
    namespace of the parts; the client is built, not started.
    """
    from types import SimpleNamespace

    repo = scene_mod.repo_root(args.repo)
    stream, stream_adapter = build_stream(args, stage) if getattr(args, "stream", False) else (None, None)
    scene_mod.setup_look(stage, repo=repo, log=_log, env=bool(args.look) or not args.no_env)
    if args.look:
        from pxr import Usd
        look = look_mod.load_look(args.look)

        def tint(paths) -> None:
            with Usd.EditContext(stage, stage.GetSessionLayer()):
                look_mod.tint_materials((p for path in paths for p in Usd.PrimRange(stage.GetPrimAtPath(path))), look)

        with Usd.EditContext(stage, stage.GetSessionLayer()):
            look_mod.apply_look(stage, cs, look, Path(stage.GetRootLayer().realPath).parent)
        if stream_adapter is not None:
            stream_adapter.after_load = tint
        else:
            tint(["/World"])
        _log(f"look       : {args.look}: no environment presets, no automatic exposure, no night layer")
    if args.stream_box:
        preload(stream, simulation_app)
    applier = None
    night = None
    if not args.no_env:
        applier = env_mod.EnvApplier(stage, repo, log=_log, report_path=args.env_report,
                                     default_aerial=args.default_aerial)
        if not args.no_night_emission:
            night = night_mod.NightLayer(stage, repo, log=_log, lights_flag=args.night_lights_flag,
                                         stream=stream is not None)
            applier.night_hook = night_hook(night, stream)
            night.apply_night(0.0)
        else:
            _log("night      : disabled (--no-night-emission)")
            applier.night_hook = night_hook(None, stream)
        applier.apply({"time_of_day": "day"}, source="init")   # the warm-up render compiles the day dome

    pool = writer = parked = None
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
            pool = VehiclePool(stage, writer, log=_log, cull=cull, glass=args.glass)
            if getattr(args, "stream", False):
                writer.park_on_remove = bool(args.park)
            if args.no_labels:
                from valdrada_omni.parked import ParkedPool
                pool.types = ("vehicle",)
                parked = ParkedPool(stage, pool, log=_log)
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
            stream_on = bool(getattr(args, "stream", False))
            if stream_on:      # re-activating ~500 deactivated skinned prims after a teleport cost one 30-44 s app.update
                (getattr(skel_writer, "usd", None) or skel_writer).deactivate_on_remove = False
                skel_writer.park_on_remove = bool(args.park)
            walkers = WalkerPool(stage, skel_writer, log=_log, cull=cull,
                                 max_slots=(args.stream_walker_slots or None) if stream_on else None,
                                 max_dt=10.0 if stream_on else 0.1)
        _log(f"walkers    : {args.writer} skeleton writer, root {walkers.root_path}, layers {walker_dir}; "
             f"cull frustum={cull.frustum} distance={cull.distance_m} m margin={cull.margin_m} m")
    elif not args.no_actors:
        _log("walkers    : disabled (--no-walkers)")

    props = None
    if not args.no_actors:
        from valdrada_omni.props import PropPool
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            props = PropPool(stage, repo / "out" / "props", fabric=args.writer == "fabric", log=_log)
        _log(f"props      : root {props.root_path}, models {props.props_dir}")

    capturer = capture_mod.Capturer(log=_log, rt_subframes=args.subframes, label_source=args.label_source,
                                    amodal_enabled=args.amodal_cuboid, instance_readout=args.instance_readout,
                                    gpu_index=args.gpu, pt_warmup=args.pt_warmup, plain=args.no_labels)
    if args.look:
        capturer.far_m = look_mod.WATER_M
        capturer.cut_height_share = 0.25
        capturer.exposure_time = float(cs.get(capture_mod.EXPOSURE_KEY) or env_mod.BASE_EXPOSURE_TIME)
        _log(f"look       : exposure time {capturer.exposure_time} s, Kit's automatic exposure {cs.get('/rtx/post/histogram/enabled')}")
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
    if not verify_aa(cs, aa_op, "warm-up"):
        raise RuntimeError(f"--aa {args.aa}: {AA_KEY} reads {cs.get(AA_KEY)} after the warm-up, not {aa_op}")
    _log(f"rtx        : after the warm-up {AA_KEY}={cs.get(AA_KEY)} limitedOps={cs.get(AA_LIMITED_KEY)} "
         f"dlss execMode={cs.get('/rtx/post/dlss/execMode')}")

    parts = SimpleNamespace(args=args, stage=stage, cs=cs, aa_op=aa_op, applier=applier, night=night, pool=pool,
                            writer=writer, walkers=walkers, props=props, parked=parked, capturer=capturer, host=None, client=None,
                            simulation_app=simulation_app, stream=stream, stream_adapter=stream_adapter)
    parts.host, parts.client = connect_core(args, parts)
    return parts


def connect_core(args, parts):
    """The Host (message handlers) and the not-yet-started RendererClient for the core at args.host:args.port."""
    stream = getattr(parts, "stream", None)
    host = Host(parts.capturer, pool=parts.pool, writer=parts.writer, walkers=parts.walkers, props=parts.props, parked=parts.parked, log=_log,
                state_every=args.state_every, env=parts.applier, night=parts.night, cull_union=args.cull_union,
                status_fn=kit_load_status, stage_levels=stage_level_count(parts.stage),
                stream=stream, stream_update=parts.simulation_app.update if stream is not None else None,
                stream_gate_s=getattr(args, "stream_gate_s", 60.0),
                stream_table_recycle=getattr(args, "stream_table_recycle", 0))
    host.aa_op = parts.aa_op
    _log_sim_inventory(parts.stage, pool=parts.pool, walkers=parts.walkers)
    _log(f"load       : {host.stage_levels} stage level(s) open; render.loaded reports Kit's asset/streaming status")
    client = RendererClient(args.host, args.port, handlers=host, outputs=list(parts.capturer.served),
                            renderer="omniverse", amodal=bool(args.amodal_cuboid), tier=args.quality, log=_log,
                            gpu=capture_mod.gpu_name(args.gpu), load_cameras=stream is not None,
                            coalesce_states=stream is not None)
    if scene_mod.renderer_ground_labels():
        scene_mod.hello_with_renderer_ground_labels(client)
        _log("renderer   : --renderer-ground-labels: hello says ground_classes renderer (the core fills nothing)")
    return host, client


def main(argv=None) -> int:
    args = normalize_args(parse_args(argv))
    if args.dev_session and __name__ == "__main__":
        # dev session hook: this __main__ copy cannot be importlib.reload()ed, so the session runs the importable one
        from valdrada_omni import kit_host as importable
        return importable.main(argv)
    faulthandler.enable()                       # a hard Kit crash still dumps the Python stacks to the container log
    t_proc = time.perf_counter()
    # Fabric transforms are only rendered by the OmniHydra fast scene delegate (S3 pitfall 1); with actors off the
    # renderer stays exactly M0's (the USD scene delegate).
    extra_args = [] if args.no_actors else ["--/omnihydra/useFastSceneDelegate=true"]
    if args.stream_box:
        # About 954,000 buffer descriptors, less those kept back for other uses (Kit keeps back 515,000), are what all
        # meshes together may take. A mesh without one is not drawn.
        extra_args += ["--/rtx/reservedDescriptors=100000"]
    app_config = {"headless": True, "width": args.width, "height": args.height,
                  "create_new_stage": False, "extra_args": extra_args}
    if args.gpu is not None:
        app_config["active_gpu"] = int(args.gpu)        # Kit's --/renderer/activeGpu=N (row 71)
    _log(f"starting SimulationApp (headless {args.width}x{args.height}, create_new_stage=False, "
         f"gpu {args.gpu if args.gpu is not None else 'default'}, args {extra_args or 'none'})")
    from isaacsim import SimulationApp

    simulation_app = SimulationApp(app_config)
    _log(f"SimulationApp ready in {time.perf_counter() - t_proc:.1f} s")

    import carb.settings  # noqa: F401,E402
    import omni.kit.app  # noqa: E402
    import omni.replicator.core as rep  # noqa: F401,E402
    import omni.usd  # noqa: E402

    dev = None                                  # dev session hook 1/4: Kit's own state before this host writes any of it
    if args.dev_session:
        from valdrada_omni import dev_session
        dev = dev_session.DevSession(args.dev_session, args, simulation_app, log=_log)
    cs, aa_op = configure_rtx(args)

    app = omni.kit.app.get_app()  # noqa: F841 - imported for its side effect (the app is the process)
    ctx = omni.usd.get_context()
    stage = open_scene(args, ctx, simulation_app)
    if dev is not None:                         # dev session hook 2/4: the stage as a cold start leaves it before the host
        dev.stage_opened(stage)
    b = build_host(args, simulation_app, stage, cs, aa_op)
    client, host, capturer = b.client, b.host, b.capturer
    if dev is not None:                         # dev session hook 3/4: baseline census, status "ready"
        dev.built(b, time.perf_counter() - t_proc)
    del b                                       # the cold start's parts must not outlive a reload (the loop's locals are swapped)
    stop = threading.Event()

    def _terminate(signum, frame):                       # noqa: ARG001 - signal handler signature
        _log(f"signal {signum}: stopping")
        stop.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, _terminate)

    answered = 0
    try:
        client.link.start()
        _log(f"renderer   : ready, attaching to {args.host}:{args.port} (outputs {', '.join(capturer.served)})")
        last_report = time.monotonic()
        last_update = 0.0
        last_flag_check = 0.0
        while not stop.is_set():
            if dev is not None:                  # dev session hook 4/4: a reload / attach request swaps the parts
                swapped = dev.poll()
                if swapped is not None:
                    args, client, host, capturer = swapped.args, swapped.client, swapped.host, swapped.capturer
            # pump() blocks on the link while the queue is empty, so a capture's step() runs as soon as it arrives.
            # An active render product renders on *every* app.update() (S1), so idle updates are throttled: a frame
            # goes to Kit only when no message was dispatched and the last idle update is older than IDLE_UPDATE_S.
            # During a synchronous tick (state -> capture -> result) no idle frame is rendered at all.
            t_loop = time.perf_counter()
            try:
                n = client.pump(timeout=0.05)
            except BaseException:                    # the finally's os._exit(0) would swallow the traceback
                _log("renderer   : handler failed:\n" + traceback.format_exc())
                raise
            t_pump = time.perf_counter() - t_loop
            if args.stream_box and n and host.attach_pending():
                # Until Fabric has the new prims their poses are USD edits, and Hydra pays for each of them at the next
                # frame (with 353 tiles more than 0.1 s apiece: minutes after a few hundred ticks without a picture).
                simulation_app.update()
                host.rendered()
                host.sync()
                last_update = time.monotonic()
            now = time.monotonic()
            if n == 0 and now - last_update >= IDLE_UPDATE_S:
                simulation_app.update()
                host.rendered()
                last_update = time.monotonic()
            elif n == 0 and not client.link.connected:
                time.sleep(0.05)
            t_step = time.perf_counter()
            if host.stream_step():                     # --stream: one chunk of tile payloads, then Kit composes and draws it
                t_upd = time.perf_counter()
                simulation_app.update()
                t_upd = time.perf_counter() - t_upd
                host.rendered()
                last_update = time.monotonic()
                total = time.perf_counter() - t_loop
                if total > 8.0:                        # where a slow loop pass went (a teleport's chunks are 5-8 s; the rest is the stall)
                    _log(f"loop       : pass {total:.1f} s = pump {t_pump:.1f} s ({n} msgs, {client.states_coalesced} states coalesced so far) + "
                         f"chunk {host.last_stream_ms / 1000.0:.1f} s + app.update {t_upd:.1f} s")
            if args.quality_flag and now - last_flag_check >= 1.0:
                last_flag_check = now
                flagged = read_quality_flag(args.quality_flag)
                if flagged and flagged != args.quality:
                    args.quality = flagged
                    apply_quality(carb.settings.get_settings(), flagged, log=_log)   # A/B only; hello tier fixed
                    if not args.subframes_explicit:    # the tier's rt_subframes follow it (a --subframes value stays)
                        capturer.rt_subframes = int(quality_settings(flagged)["subframes"])
                        _log(f"rtx        : rt_subframes {capturer.rt_subframes} (tier {flagged})")
            capturer.release_idle_tile_product()       # a tile product (up to 4096^2 + guides) must not outlive its captures
            if host.loads:
                host.refresh_load(client)      # render.loaded while Kit is still compiling (rows 12/66)
            if now - last_report >= 60.0:
                last_report = now
                first = capturer.first_capture_ms
                _log(f"renderer   : {client.format_stats()}  states={host.states} loads={host.loads}  "
                     f"first capture={'-' if first is None else f'{first:.0f} ms'}  "
                     f"last counts={host.last_counts}")
    finally:
        if dev is not None:
            dev.close()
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
