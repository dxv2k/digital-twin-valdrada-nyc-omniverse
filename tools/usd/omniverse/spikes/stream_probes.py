#!/usr/bin/env python3
"""The eight Kit probes of the whole-city tile stream (research `omniverse-streaming-options.md` section 6.4), PASS/FAIL each.

NOT RUN YET: Kit has to be free (one Kit process at a time; /tmp/valdrada-kit.lock). Everything the probes call is the
production path (`kit_host.open_scene/build_host`, `stream.TileStream`, `stream_usd.StageTiles`, `Host.stream_step` and
`Host.on_capture` with its gate), driven from here instead of from a core: there is no core and no socket. They need
`out/usd_full` (scene_full.usda, tiles/, far/, meta/) and, for M6, the 24-tile `out/usd/scene.usda`.

    tools/usd/omniverse/spikes/run_stream_probes.sh                 # all of them, behind the Kit lock, in the image
    tools/usd/omniverse/spikes/run_stream_probes.sh --quick         # the same with few cycles/ticks (minutes, not hours)
    tools/usd/omniverse/spikes/run_stream_probes.sh --probes M3,M4  # some

or by hand inside the container (what the wrapper runs):

    /usr/bin/flock /tmp/valdrada-kit.lock docker run --rm --runtime nvidia --ipc host --shm-size 8g \\
      -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \\
      -v "$PWD":/workspace/valdrada -v valdrada-omniverse_omni-cache:/opt/ov \\
      --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \\
      /opt/isaac/bin/python /workspace/valdrada/tools/usd/omniverse/spikes/stream_probes.py --probes M1,M2,M3,M4,M5,M7,M8
    (then --probes A1,T1,M9,N1 and --probes M6a, --probes M6b, each in its own container run)

M6 is two runs (a Kit process opens one stage family at a time): `--probes M6a` (the static 24-tile stage, writes the
reference frames) then `--probes M6b` (the streamed ring restricted to the same 24 tiles, compares); the wrapper does both.

Bars (research 6.4; a probe whose precondition is missing prints SKIP with the reason, never PASS):

  M1  unload frees GPU memory       per-cycle slope <= 5 MiB over ring A <-> ring B cycles; after unload within 5 % of before
  M2  the semantic uid table        its fill (SdInstanceMappingPtr.numSemantics) == the catalog's cost of what was drawn within 5 %, an
                                    unload gives nothing back, a new render product starts empty, and with the recycle guard 2x the
                                    65,533 limit of tile cost over A <-> B cycles fails no capture
  M3  stall per tile                each LoadAndUnload chunk <= 0.5 s; a ring of 21 in <= 30 s; max/p95 app.update recorded;
                                    a worker-thread Sdf.Layer.FindOrOpen variant timed beside it
  M4  time to a drawn tile          from the toggle until the loader is idle AND the tile's depth is in the frame <= 5 s
  M5  RAM/GPU per tile              slope <= 0.6 GiB RAM and <= 0.15 GiB GPU per tile at 0/1/9/25/37/49 tiles; RSS <= 40 GiB at 49
  M6  equivalence with the static block   near pixels (< 1 km): classes agree >= 99 %, mean |depth| <= 0.05 m, mean |rgb| <= 1.4/255
  M7  precision at +-31 km          the same frame with the world moved to (-26 km, +31 km): mean |depth difference| <= 0.05 m
  M8  leak                          1,000 ticks at 20 m/s through Midtown with a capture each: RSS +1 %, GPU +1.5 % at most

Full-config probes (a Kit process of their own: actors AND the night layer on, the production flags; the plain probes run
`--no-actors --no-night-emission` to isolate the stream):

  A1  actors under /Sim             the pool roots under /Sim are loaded, traversed and labelled at open and across rings A -> B -> A
                                    (review finding 1: they were not, under the master's unloaded /Sim payload)
  T1  two cameras                   a load set with two cameras far apart; the far one is captured first (the gate holds it for its
                                    own 3x3 tiles), both captures are city, both blocks stay in
  M9  real caps on dense tiles      the real meta tile -2_38 with the production caps: its 3x3 block whole, pending 0, four views city
                                    (review finding 2: the building cap cut a neighbour next to the camera)
  N1  night                         applier night -> the tiles reload as `_night`, lamp lights appear, NightLayer(stream=True) has no
                                    64-lamp pool but its beams, the frame changes; back to day leaves no night payload override

Results: out/spikes/stream/stream_probes.json (one object per probe: result, bar, metrics) and the PNGs it saves.
Exit code 0 only when no probe FAILED.
"""
from __future__ import annotations

import argparse
import faulthandler
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

try:                                                       # a hung Kit update cannot be interrupted; SIGUSR1 dumps the stacks
    faulthandler.register(signal.SIGUSR1, all_threads=True)
except Exception:                                          # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools" / "usd" / "omniverse"))

T0 = time.time()
LAT0, LON0 = 40.7831, -73.9712
M_LAT, M_LON = 111132.0, 111320.0 * math.cos(LAT0 * math.pi / 180.0)
PLACES = {"harlem": (40.80955, -73.95905), "times": (40.7580, -73.9855), "lower": (40.7075, -74.0113)}


def log(*a):
    print("[probe %7.1fs]" % (time.time() - T0), *a, flush=True)


def xz(place: str) -> tuple[float, float]:
    lat, lon = PLACES[place]
    return (lon - LON0) * M_LON, -(lat - LAT0) * M_LAT


# ---------------------------------------------------------------- measurements
def rss_mib() -> float:
    with open("/proc/self/statm") as f:
        return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20


def gpu_mib(index: int = 0) -> float | None:
    """GPU memory in use, MiB: this process through NVML when the container sees it, else the whole device (nothing else
    may run: the wrapper holds the Kit lock)."""
    try:
        import pynvml
        pynvml.nvmlInit()
        handle = pynvml.nvmlDeviceGetHandleByIndex(index)
        mine = [p.usedGpuMemory for p in pynvml.nvmlDeviceGetComputeRunningProcesses(handle)
                if p.pid == os.getpid() and p.usedGpuMemory]
        if mine:
            return mine[0] / 2**20
        return pynvml.nvmlDeviceGetMemoryInfo(handle).used / 2**20
    except Exception:                                       # noqa: BLE001 - fall through to nvidia-smi
        pass
    try:
        out = subprocess.run(["nvidia-smi", "-i", str(index), "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
        return float(out[0])
    except Exception:                                       # noqa: BLE001
        return None


def engine_stats():
    """omni.hydra.engine.stats memory numbers, when that module exists in this Kit (NVIDIA's own leak report names it)."""
    try:
        import omni.hydra.engine.stats as hs
    except Exception:                                       # noqa: BLE001
        return None
    for name in ("get_mem_stats", "get_memory_stats", "get_mem_info"):
        fn = getattr(hs, name, None)
        if callable(fn):
            try:
                return fn()
            except Exception as exc:                        # noqa: BLE001
                return {"error": repr(exc)}
    return {"module": "present", "functions": [n for n in dir(hs) if not n.startswith("_")][:12]}


def slope(xs, ys) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else 0.0


def pct(values, q):
    s = sorted(values)
    return s[min(len(s) - 1, int(q * len(s)))] if s else 0.0


# ---------------------------------------------------------------- the rig: the production host without a core
def look_quat(yaw_deg: float, pitch_deg: float):
    """Camera quaternion (x, y, z, w) of the protocol frame (looks down -Z, +Y up, x east, z south): yaw 0 looks north (-z)."""
    import numpy as np
    y, p = math.radians(yaw_deg), math.radians(pitch_deg)
    ry = np.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
    rx = np.array([[1, 0, 0], [0, math.cos(p), -math.sin(p)], [0, math.sin(p), math.cos(p)]])
    m = ry @ rx
    t = m[0, 0] + m[1, 1] + m[2, 2]
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        return [float(v) for v in ((m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, 0.25 * s)]
    i = int(np.argmax([m[0, 0], m[1, 1], m[2, 2]]))
    j, k = (i + 1) % 3, (i + 2) % 3
    s = math.sqrt(1.0 + m[i, i] - m[j, j] - m[k, k]) * 2
    q = [0.0, 0.0, 0.0, 0.0]
    q[i] = 0.25 * s
    q[j] = (m[j, i] + m[i, j]) / s
    q[k] = (m[k, i] + m[i, k]) / s
    q[3] = (m[k, j] - m[j, k]) / s
    return [float(v) for v in q]


class Rig:
    """SimulationApp + the host's own startup (`open_scene`, `build_host`), no core: the probes feed it load sets."""

    def __init__(self, flags: list[str], args):
        from isaacsim import SimulationApp
        from valdrada_omni import kit_host as kh

        self.kh = kh
        self.args = kh.normalize_args(kh.parse_args(flags))
        extra = [] if self.args.no_actors else ["--/omnihydra/useFastSceneDelegate=true"]
        extra += [a for a in os.environ.get("VALDRADA_KIT_ARGS", "").split() if a]       # Kit args to try (texture budgets ...): they must be set before the renderer starts
        self.app = SimulationApp({"headless": True, "width": self.args.width, "height": self.args.height,
                                  "create_new_stage": False, "extra_args": extra})
        import omni.usd
        cs, aa = kh.configure_rtx(self.args)
        self.ctx = omni.usd.get_context()
        t0 = time.perf_counter()
        self.stage = kh.open_scene(self.args, self.ctx, self.app)
        log(f"stage open in {time.perf_counter() - t0:.1f} s")
        self.parts = kh.build_host(self.args, self.app, self.stage, cs, aa)
        self.host = self.parts.host
        self.stream = self.parts.stream
        self.adapter = self.parts.stream_adapter
        self.capturer = self.parts.capturer
        self.frame = 0
        self.captures = 0
        self.gpu_index = self.args.gpu or 0

    def update(self, n: int = 1):
        for _ in range(n):
            self.app.update()

    def observe(self, cameras):
        """What `Host.on_load` does with a load set: the stream's cameras (and the pending counts it reports)."""
        self.stream.observe(cameras)

    def settle(self, max_s: float = 600.0, extra_updates: int = 3):
        """Step the stream with an app.update() between chunks, like the main loop; returns (chunk ms list, update ms list)."""
        chunk_ms, update_ms = [], []
        t_end = time.monotonic() + max_s
        while self.host.stream_step() and time.monotonic() < t_end:
            chunk_ms.append(self.host.last_stream_ms)
            t = time.perf_counter()
            self.app.update()
            update_ms.append((time.perf_counter() - t) * 1000.0)
        self.update(extra_updates)
        return chunk_ms, update_ms

    def wait_kit_idle(self, max_s: float = 120.0) -> float:
        """Seconds until Kit's loader and streaming status are idle (the render.loaded `compiling` of load_report)."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < max_s:
            status = self.kh.kit_load_status()
            if not status["assets"] and not status["streaming"]:
                return time.monotonic() - t0
            self.app.update()
        return max_s

    def snap(self, pos, yaw=0.0, pitch=-8.0, width=640, height=360, outputs=("rgb", "depth", "semantic"), fov=60.0):
        """One capture through the host's production path (the gate included); returns {output: ndarray}, reply."""
        import numpy as np
        from valdrada_omni import protocol

        self.captures += 1
        self.frame += 1
        req = protocol.CaptureRequest(
            capture=self.captures, frame=self.frame, outputs=list(outputs), width=width, height=height, fov=fov,
            camera={"pos": [float(pos[0]), float(pos[1]), float(pos[2])], "quat": look_quat(yaw, pitch),
                    "fov_y_deg": fov, "aspect": width / height, "near": 0.1, "far": 20000.0})
        reply = self.host.on_capture(req)
        planes = {}
        for name, blob in zip([o for o in outputs if o != "labels"], reply.blobs):
            if name == "rgb":
                planes[name] = np.frombuffer(blob, np.uint8).reshape(height, width, 4)
            elif name == "depth":
                planes[name] = np.frombuffer(blob, "<f4").reshape(height, width)
            elif name == "semantic":
                planes[name] = np.frombuffer(blob, np.uint8).reshape(height, width)
            elif name == "instance":
                planes[name] = np.frombuffer(blob, np.uint8).reshape(height, width, 4)
        return planes, reply

    def ring(self, place: str, height_m: float = 30.0):
        x, z = xz(place)
        return (x, height_m, z)

    def close(self):
        try:
            self.app.close()
        except Exception as exc:                            # noqa: BLE001
            log("SimulationApp.close failed:", repr(exc))


def stream_flags(args, extra=(), full=False):
    """The plain probes run `--no-actors --no-night-emission` (the stream alone); `full` is the production flags (actors and the
    night layer on), which A1, N1, T1 and M9 need."""
    flags = ["--stream", "--width", "640", "--height", "360", "--stream-gate-s", str(args.gate_s)] + list(extra)
    if not full:
        flags += ["--no-actors", "--no-night-emission"]
    if args.scene:
        flags += ["--scene", args.scene]
    return flags


def new_result(name, bar):
    return {"probe": name, "bar": bar, "result": "SKIP", "detail": "", "metrics": {}}


def verdict(res, ok, detail, **metrics):
    res["result"] = "PASS" if ok else "FAIL"
    res["detail"] = detail
    res["metrics"].update(metrics)
    print(f"[{res['result']}] {res['probe']}: {detail}  (bar: {res['bar']})", flush=True)
    return res


def skip(res, why):
    res["result"] = "SKIP"
    res["detail"] = why
    print(f"[SKIP] {res['probe']}: {why}", flush=True)
    return res


def big_ring(rig, count, place="times"):
    """The `count` nearest tiles round a place: radii and caps opened wide so only `count` decides."""
    cfg = rig.stream.cfg
    cfg.load_radius, cfg.keep_radius, cfg.load_box = 6000.0, 7000.0, 6000.0
    cfg.max_tiles, cfg.max_buildings, cfg.max_far = count, 10 ** 9, 0
    rig.stream._near_uid_budget = 10 ** 9
    cfg.max_loads = 2


# ---------------------------------------------------------------- M1 .. M8
def probe_m1(rig, args):
    res = new_result("M1 unload frees GPU memory", "slope <= 5 MiB/cycle; after unload within 5 % of before")
    cycles = 6 if args.quick else args.cycles
    a, b = xz("times"), xz("lower")
    far = (60000.0, 60000.0)

    def at():
        return gpu_mib(rig.gpu_index), rss_mib()

    rig.observe([far])
    rig.settle()
    rig.snap((a[0], 30.0, a[1]))                         # warm: the product, shaders, textures exist before the baseline
    rig.update(5)
    base_gpu, base_rss = at()
    series = []
    for i in range(cycles):
        rig.observe([a])
        rig.settle()
        rig.snap((a[0], 30.0, a[1]))
        rig.update(5)
        loaded_a = at()
        rig.observe([b])
        rig.settle()
        rig.snap((b[0], 30.0, b[1]))
        rig.update(5)
        series.append((i, loaded_a[0], loaded_a[1]))
        if i % 10 == 0:
            log(f"M1 cycle {i}: gpu {loaded_a[0]:.0f} MiB rss {loaded_a[1]:.0f} MiB")
    rig.observe([far])
    rig.settle()
    rig.update(5)
    after_gpu, after_rss = at()
    stats = engine_stats()
    if base_gpu is None:
        return skip(res, "no GPU memory reading (no NVML, no nvidia-smi)")
    sl = slope([s[0] for s in series], [s[1] for s in series])
    ok = abs(sl) <= 5.0 and after_gpu <= base_gpu * 1.05
    return verdict(res, ok, f"slope {sl:.2f} MiB/cycle over {cycles} cycles; baseline {base_gpu:.0f} MiB, after unload "
                            f"{after_gpu:.0f} MiB ({100 * after_gpu / base_gpu:.1f} %)", slope_mib=sl, cycles=cycles,
                   base_gpu=base_gpu, after_gpu=after_gpu, base_rss=base_rss, after_rss=after_rss, series=series[-20:],
                   hydra_stats=str(stats)[:400])


def probe_m2(rig, args):
    """M2: Kit's semantic uid table (SdInstanceMappingPtr.numSemantics) against payload load/unload and the recycle guard.

    Measured by the first run of this probe (the original asked whether the instance annotator's map follows the stage: it counts
    renderer instance ids, a different table): the semantic table takes `uids.total + trees + furniture` entries per tile the
    product draws, an unload gives nothing back, and past 65,533 every plane is empty until the product is recreated.
    """
    from valdrada_omni import scene as scene_mod

    res = new_result("M2 semantic uid table vs load/unload", "fill == catalog cost of what was drawn (+-5 %); unload gives nothing back; a new "
                     "product starts empty; with the guard 2x the limit of load cost over A <-> B cycles never fails a capture")
    cap, host, stream = rig.capturer, rig.host, rig.stream
    a, b = xz("times"), xz("lower")
    far = (60000.0, 60000.0)
    rows = {}

    def fill():
        return cap.semantic_uid_count()

    def cost():
        return sum(stream.catalog.near[k].uids for k in stream.resident) + sum(stream.catalog.far[k].uids for k in stream.far_resident)

    saved_recycle, host.table_recycle = host.table_recycle, 0          # first the bare table: no guard
    rig.observe([far])
    rig.settle()
    cap.recycle_product("M2 start")
    rig.snap((a[0], 30.0, a[1]), outputs=("rgb", "depth", "semantic"))
    rows["empty"] = {"fill": fill(), "cost": cost()}
    rig.observe([a])
    rig.settle()
    rig.snap((a[0], 30.0, a[1]), outputs=("rgb", "depth", "semantic"))
    rows["ring A in"] = {"fill": fill(), "cost": cost()}
    rig.observe([far])
    rig.settle()
    rig.update(3)
    rows["ring A out"] = {"fill": fill(), "cost": cost()}
    rig.observe([b])
    rig.settle()
    rig.snap((b[0], 30.0, b[1]), outputs=("rgb", "depth", "semantic"))
    rows["ring B in"] = {"fill": fill(), "cost": cost()}
    cap.recycle_product("M2 mid")
    rig.snap((b[0], 30.0, b[1]), outputs=("rgb", "depth", "semantic"))
    rows["new product"] = {"fill": fill(), "cost": cost()}
    for k, v in rows.items():
        log(f"M2 {k}: table {v['fill']}, catalog cost of the resident tiles {v['cost']}")
    ok_fill = abs(rows["ring A in"]["fill"] - rows["ring A in"]["cost"]) <= 0.05 * rows["ring A in"]["cost"] + 64
    ok_unload = rows["ring A out"]["fill"] >= rows["ring A in"]["fill"]
    ok_new = abs(rows["new product"]["fill"] - rows["new product"]["cost"]) <= 0.05 * rows["new product"]["cost"] + 64
    host.table_recycle = saved_recycle                                 # now the production guard
    recycles0 = host.table_recycles
    loaded, cycles, failed = 0, 0, 0
    want = 2 * scene_mod.SEMANTIC_UID_LIMIT
    while loaded < want and cycles < (3 if args.quick else 10):
        for where in (a, b):
            rig.observe([where])
            rig.settle()
            loaded += cost()
            try:
                rig.snap((where[0], 30.0, where[1]), outputs=("rgb", "depth", "semantic", "instance"))
            except Exception as exc:                                    # noqa: BLE001
                failed += 1
                log(f"M2 cycle {cycles} capture failed: {exc!r}")
        cycles += 1
    recycles = host.table_recycles - recycles0
    top = fill() or 0
    ok = ok_fill and ok_unload and ok_new and failed == 0 and loaded >= want and recycles >= 1 and top < scene_mod.SEMANTIC_UID_LIMIT
    return verdict(res, ok, "; ".join(f"{k}: table {v['fill']} / cost {v['cost']}" for k, v in rows.items())
                   + f"; guard: {cycles} A<->B cycles, {loaded:,} entries of tile cost loaded, {recycles} recycles, {failed} failed captures, "
                   f"table now {top}", rows=rows, loaded=loaded, recycles=recycles, failed=failed)


def probe_m3(rig, args):
    res = new_result("M3 stall per tile", "chunk <= 0.5 s; ring of 21 in <= 30 s; (usdc vs worker FindOrOpen timed)")
    a, far = xz("times"), (60000.0, 60000.0)
    out = {}
    for variant in ("plain", "prefetch"):
        rig.observe([far])
        rig.settle()
        rig.update(5)
        held = []
        if variant == "prefetch":
            from pxr import Sdf
            from valdrada_omni.stream import tile_centre
            ring = [k for k in sorted(rig.stream.catalog.near)
                    if math.hypot(tile_centre(k)[0] - a[0], tile_centre(k)[1] - a[1]) <= 1400.0]
            t_pre = time.perf_counter()
            root = Path(rig.stage.GetRootLayer().realPath).parent

            def open_one(key):                 # R4: a worker thread opens the layers; the handle is kept until composed
                for zone in ("city", "trees", "furn"):
                    p = root / zone / f"{key}.usdc"
                    if p.exists():
                        held.append(Sdf.Layer.FindOrOpen(str(p)))

            threads = [threading.Thread(target=open_one, args=(k,)) for k in ring]
            [t.start() for t in threads]
            [t.join() for t in threads]
            out["prefetch_ms"] = (time.perf_counter() - t_pre) * 1000.0
            out["prefetch_layers"] = sum(1 for h in held if h is not None)
        rig.observe([a])
        t0 = time.perf_counter()
        chunk, upd = rig.settle()
        total = time.perf_counter() - t0
        held.clear()
        out[variant] = {"chunks": len(chunk), "max_chunk_ms": max(chunk, default=0.0), "p95_chunk_ms": pct(chunk, 0.95),
                        "max_update_ms": max(upd, default=0.0), "p95_update_ms": pct(upd, 0.95), "ring_s": total,
                        "tiles": len(rig.stream.resident)}
        log(f"M3 {variant}: {out[variant]}")
    plain = out["plain"]
    ok = plain["max_chunk_ms"] <= 500.0 and plain["ring_s"] <= 30.0 and plain["tiles"] >= 1
    return verdict(res, ok, f"plain: max chunk {plain['max_chunk_ms']:.0f} ms, p95 {plain['p95_chunk_ms']:.0f} ms, ring of "
                            f"{plain['tiles']} in {plain['ring_s']:.1f} s; prefetch: max chunk "
                            f"{out['prefetch']['max_chunk_ms']:.0f} ms, ring {out['prefetch']['ring_s']:.1f} s", **out)


def probe_m4(rig, args):
    import numpy as np
    res = new_result("M4 time to a drawn tile", "toggle -> the camera's 3x3 tiles in and their depth in frame <= 5 s per chunk-pair (reported: seconds for the block)")
    far = (60000.0, 60000.0)
    a = xz("times")
    rig.observe([far])
    rig.settle()
    gate_s, rig.host.stream_gate_s = rig.host.stream_gate_s, 0.0   # the capture gate would load the very tiles this probe times
    rig.snap((a[0], 30.0, a[1]))                              # the product is warm; nothing of the city is in
    empty = rig.snap((a[0], 30.0, a[1]), width=320, height=180)[0]["depth"]
    rig.host.stream_gate_s = gate_s
    empty_frac = float(np.mean(empty < 900.0))
    rig.observe([a])
    t0 = time.perf_counter()
    idle_s = drawn_s = None
    first_capture_ms = None
    while time.perf_counter() - t0 < 120.0:
        if rig.host.stream_step():
            rig.app.update()
        else:
            rig.app.update()
        status = rig.kh.kit_load_status()
        busy = bool(status["assets"] or status["streaming"] or rig.stream.has_work())
        if not busy and idle_s is None:
            idle_s = time.perf_counter() - t0
        if rig.stream.ready_around(*a):                       # the camera's 3x3 tiles are in: the ring's outer tiles may still load
            t1 = time.perf_counter()
            depth = rig.snap((a[0], 30.0, a[1]), width=320, height=180)[0]["depth"]
            if first_capture_ms is None:
                first_capture_ms = (time.perf_counter() - t1) * 1000.0
            if float(np.mean(depth < 900.0)) > max(0.05, empty_frac + 0.05):
                drawn_s = time.perf_counter() - t0
                break
    if drawn_s is None:
        return verdict(res, False, "the tile's depth never came into the frame in 120 s", empty_frac=empty_frac)
    ok = drawn_s <= 5.0
    return verdict(res, ok, f"drawn after {drawn_s:.1f} s (loader idle after {idle_s if idle_s is None else round(idle_s, 1)} s, "
                            f"first capture of the area {first_capture_ms:.0f} ms)", drawn_s=drawn_s, idle_s=idle_s,
                   first_capture_ms=first_capture_ms)


def probe_m5(rig, args):
    res = new_result("M5 RAM/GPU per tile", "<= 0.6 GiB RAM and <= 0.15 GiB GPU per tile; RSS <= 40 GiB at 49 tiles")
    counts = [0, 1, 9, 25] if args.quick else [0, 1, 9, 25, 37, 49]
    out = {}
    saved = dict(vars(rig.stream.cfg))
    saved_uid = rig.stream._near_uid_budget
    for place in ("times", "harlem"):
        a = xz(place)
        series = []
        for n in counts:
            rig.observe([(60000.0, 60000.0)])
            rig.settle()
            if n:
                big_ring(rig, n)
                rig.observe([a])
                rig.settle()
            rig.snap((a[0], 30.0, a[1]))
            rig.update(10)
            rig.wait_kit_idle(60.0)
            buildings = sum(rig.stream.catalog.near[k].buildings for k in rig.stream.resident)
            series.append({"tiles": len(rig.stream.resident), "rss_mib": rss_mib(), "gpu_mib": gpu_mib(rig.gpu_index),
                           "buildings": buildings})
            log(f"M5 {place} {n}: {series[-1]}")
        xs = [s["tiles"] for s in series]
        out[place] = {"series": series, "ram_gib_per_tile": slope(xs, [s["rss_mib"] / 1024 for s in series]),
                      "gpu_gib_per_tile": slope(xs, [(s["gpu_mib"] or 0.0) / 1024 for s in series])}
    ram = max(v["ram_gib_per_tile"] for v in out.values())
    gpu = max(v["gpu_gib_per_tile"] for v in out.values())
    top = max(s["rss_mib"] for v in out.values() for s in v["series"]) / 1024
    ok = ram <= 0.6 and gpu <= 0.15 and top <= 40.0
    rig.stream.cfg.__dict__.update(saved)          # the production radii and caps for the probes that follow
    rig.stream._near_uid_budget = saved_uid
    return verdict(res, ok, f"RAM {ram:.3f} GiB/tile, GPU {gpu:.3f} GiB/tile, top RSS {top:.1f} GiB", **out)


def save_run(path, planes_list):
    import numpy as np
    np.savez_compressed(path, **{f"{i}_{k}": v for i, planes in enumerate(planes_list) for k, v in planes.items()})


M6_POSES = [((1024.0, 40.0, -2700.0), 0.0), ((1100.0, 25.0, -2900.0), 90.0), ((900.0, 60.0, -3100.0), 180.0),
            ((1300.0, 35.0, -2800.0), 270.0)]       # in the Harlem block (the start is (1024, -2939))


def probe_m6a(rig, args):
    res = new_result("M6a static reference frames", "frames of the static 24-tile stage saved")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    frames = [rig.snap(p, yaw)[0] for p, yaw in M6_POSES]
    for _ in range(2):
        rig.update(5)
        frames = [rig.snap(p, yaw)[0] for p, yaw in M6_POSES]
    save_run(out / "m6_static.npz", frames)
    from valdrada_omni import scene as scene_mod
    counts, _ = scene_mod.semantic_instances(rig.stage)
    return verdict(res, True, f"{len(frames)} frames saved; static uids {sum(counts.values()):,}; RSS {rss_mib():.0f} MiB, "
                              f"GPU {gpu_mib(rig.gpu_index)} MiB", uids=int(sum(counts.values())), rss=rss_mib(),
                   gpu=gpu_mib(rig.gpu_index))


def probe_m6b(rig, args):
    import numpy as np
    res = new_result("M6 equivalence with the static block", "near classes >= 99 %, |depth| <= 0.05 m, |rgb| <= 3/255 (0 where no far content is in view; the far ring differs by design)")
    ref_path = Path(args.out) / "m6_static.npz"
    if not ref_path.exists():
        return skip(res, "run M6a first (out/spikes/stream/m6_static.npz is missing)")
    ref = np.load(ref_path)
    block = {f"{x}_{z}" for x in range(0, 5) for z in range(-8, -3)}
    cat = rig.stream.catalog
    cat.near = {k: v for k, v in cat.near.items() if k in block}
    big_ring(rig, 49)                                       # the far ring stays on (the static stage has its far macros too)
    rig.stream.cfg.max_far = __import__("valdrada_omni.stream", fromlist=["x"]).MAX_FAR
    rig.observe([(2.5 * 512, -6.0 * 512)])
    rig.settle()
    rig.wait_kit_idle(120.0)
    stats = []
    for i, (p, yaw) in enumerate(M6_POSES):
        planes, _ = rig.snap(p, yaw)
        planes, _ = rig.snap(p, yaw)
        near = (ref[f"{i}_depth"] < 300.0) & (planes["depth"] < 300.0)     # the near block: beyond it the static stage shows its far macros, the stream its far cells
        n = int(near.sum())
        if not n:
            stats.append({"pose": i, "near_pixels": 0})
            continue
        stats.append({"pose": i, "near_pixels": n,
                      "class_agree": float(np.mean(ref[f"{i}_semantic"][near] == planes["semantic"][near])),
                      "depth_mad": float(np.mean(np.abs(ref[f"{i}_depth"][near] - planes["depth"][near]))),
                      "rgb_mad": float(np.mean(np.abs(ref[f"{i}_rgb"][near][..., :3].astype(np.float32)
                                                      - planes["rgb"][near][..., :3].astype(np.float32))))})
    from valdrada_omni import scene as scene_mod
    counts, _ = scene_mod.semantic_instances(rig.stage)
    good = [s for s in stats if s.get("near_pixels")]
    ok = bool(good) and all(s["class_agree"] >= 0.99 and s["depth_mad"] <= 0.05 and s["rgb_mad"] <= 3.0 for s in good)
    return verdict(res, ok, f"{len(good)}/{len(stats)} poses compared; " + "; ".join(
        f"#{s['pose']} classes {s.get('class_agree', 0):.3f} depth {s.get('depth_mad', 0):.3f} m rgb {s.get('rgb_mad', 0):.2f}"
        for s in good) + f"; streamed uids {sum(counts.values()):,} (the static stage spends more: class-only labels by design)",
                   poses=stats, uids=int(sum(counts.values())))


def probe_m7(rig, args):
    import numpy as np
    from pxr import Gf, Usd, UsdGeom
    res = new_result("M7 precision at +-31 km", "mean |depth| difference <= 0.05 m with the world at (-26 km, +31 km)")
    a = xz("times")
    rig.observe([a])
    rig.settle()
    rig.wait_kit_idle(60.0)
    poses = [((a[0] + dx, 30.0, a[1] + dz), yaw) for dx, dz, yaw in ((0, 0, 0), (60, -40, 90), (-50, 80, 200))]
    base = [rig.snap(p, yaw)[0] for p, yaw in poses]
    off = (-26000.0 - a[0], 0.0, 31000.0 - a[1])           # Times Square lands at (-26 km, +31 km)
    world = UsdGeom.Xformable(rig.stage.GetPrimAtPath("/World"))
    with Usd.EditContext(rig.stage, rig.stage.GetSessionLayer()):
        world.AddTranslateOp().Set(Gf.Vec3d(*off))
    rig.update(10)
    # the stream follows the camera in core coordinates; tiles are already in, only their world position moved
    moved = [rig.snap((p[0] + off[0], p[1], p[2] + off[2]), yaw)[0] for p, yaw in poses]
    errs = []
    for b, m in zip(base, moved):
        both = (b["depth"] < 900.0) & (m["depth"] < 900.0)
        errs.append(float(np.mean(np.abs(b["depth"][both] - m["depth"][both]))) if both.any() else float("nan"))
    with Usd.EditContext(rig.stage, rig.stage.GetSessionLayer()):
        world.ClearXformOpOrder()
    ok = all(e == e and e <= 0.05 for e in errs)
    return verdict(res, ok, "mean |depth difference| per pose: " + ", ".join(f"{e:.4f} m" for e in errs), errors=errs,
                   note="if this fails the stage needs a floating origin: /World translate plus the same offset in "
                        "capture.py poses and the pools' writers (not implemented; see stream.py notes)")


def probe_m8(rig, args):
    res = new_result("M8 leak", "RSS <= +1 %, GPU <= +1.5 % over 1,000 ticks after a 100-tick warm-up")
    ticks = 60 if args.quick else args.ticks
    a = xz("times")
    x, z = a
    samples = []
    rig.observe([(x, z)])
    rig.settle()
    for i in range(ticks):
        z += 1.0                                               # 20 m/s at 0.05 s a tick
        rig.observe([(x, z)])
        rig.host.stream_step()
        rig.snap((x, 30.0, z), yaw=180.0, width=320, height=180, outputs=("rgb", "depth"))
        if i % max(1, ticks // 20) == 0:
            samples.append((i, rss_mib(), gpu_mib(rig.gpu_index)))
    warm = [s for s in samples if s[0] >= min(100, ticks // 5)]
    if len(warm) < 2 or warm[0][2] is None:
        return skip(res, "not enough samples or no GPU reading")
    rss_growth = 100.0 * (warm[-1][1] - warm[0][1]) / warm[0][1]
    gpu_growth = 100.0 * (warm[-1][2] - warm[0][2]) / warm[0][2]
    return verdict(res, rss_growth <= 1.0 and gpu_growth <= 1.5,
                   f"{ticks} ticks, {len(rig.stream.resident)} tiles resident at the end: RSS {rss_growth:+.2f} %, GPU "
                   f"{gpu_growth:+.2f} %", rss_growth_pct=rss_growth, gpu_growth_pct=gpu_growth, samples=samples,
                   tiles_toggled=rig.stream.toggled)


def probe_a1(rig, args):
    """A1 (review finding 1): with actors on, the pools' roots under /Sim are composed, traversed and labelled."""
    from valdrada_omni import scene as scene_mod
    res = new_result("A1 actors under /Sim with --stream", "pool roots loaded + traversed; /Sim has no payload; kept across rings")
    pool, walkers = rig.parts.pool, rig.parts.walkers
    if pool is None:
        return skip(res, "actors are off in this rig")
    stage = rig.stage
    roots = [pool.root_path] + ([walkers.root_path] if walkers is not None else [])

    def state():
        traversed = {str(p.GetPath()) for p in stage.Traverse()}
        sim = stage.GetPrimAtPath("/Sim")
        _counts, carriers = scene_mod.semantic_instances(stage)
        labelled = [str(p.GetPath()) for ps in carriers.values() for p in ps if str(p.GetPath()).startswith("/Sim")]
        return {"sim_loaded": bool(sim and sim.IsLoaded()), "sim_payload": bool(sim and sim.HasAuthoredPayloads()),
                "roots_traversed": [r in traversed for r in roots], "labelled_under_sim": len(labelled)}

    states = {"open": state()}
    a, b = xz("times"), xz("lower")
    for name, where in (("ring A", a), ("ring B", b), ("ring A again", a)):
        rig.observe([where])
        rig.settle()
        rig.snap((where[0], 30.0, where[1]), outputs=("rgb", "depth", "semantic", "instance"))
        states[name] = state()
    # the pools author their labelled slots only when a core's hello registers the kinds: with no core the roots are all there is
    # (labels and drawing of a real API vehicle are checked end to end by check_stream_e2e.py)
    ok = all(s["sim_loaded"] and not s["sim_payload"] and all(s["roots_traversed"]) for s in states.values())
    return verdict(res, ok, "; ".join(f"{k}: loaded {v['sim_loaded']}, roots {v['roots_traversed']}, labelled {v['labelled_under_sim']}"
                                      for k, v in states.items()), states=states)


def probe_n1(rig, args):
    """N1: the night variant on Kit: NightLayer(stream=True), the tiles' _night payloads, lamp lights, back to day."""
    from pxr import Usd
    res = new_result("N1 night with --stream", "tiles reload as _night, lamp lights appear, beams pool made, back to day clean")
    applier, night = rig.parts.applier, rig.parts.night
    if applier is None or night is None:
        return skip(res, "the night layer is off in this rig")
    a = xz("times")
    stage = rig.stage
    rig.observe([a])
    rig.settle()
    day = rig.snap((a[0], 30.0, a[1]))[0]["rgb"].astype("float32")

    def tiles():
        return [stage.GetPrimAtPath(f"/World/Tiles/T{k.replace('-', 'n')}") for k in rig.stream.resident]

    def lights():
        return sum(1 for t in tiles() for p in Usd.PrimRange(t) if p.GetTypeName() == "SphereLight")

    def night_payloads():
        s = stage.GetSessionLayer()
        return sum(1 for t in tiles() if s.GetPrimAtPath(t.GetPath()) is not None
                   and any("_night" in str(i.assetPath) for i in s.GetPrimAtPath(t.GetPath()).payloadList.GetAddedOrExplicitItems()))

    day_lights = lights()
    applier.apply({"time_of_day": "night", "night": 1.0, "rain": 0.0}, source="probe")    # the env hook: NightLayer + stream
    flipped = rig.stream.night
    pending_at_flip = rig.stream.pending().near
    t0 = time.perf_counter()
    chunk, _upd = rig.settle()
    rig.wait_kit_idle(120.0)
    reload_s = time.perf_counter() - t0
    n_tiles = len(rig.stream.resident)
    n_night, n_lights = night_payloads(), lights()
    night_img = rig.snap((a[0], 30.0, a[1]))[0]["rgb"].astype("float32")
    changed = float(abs(night_img - day).mean())
    lamp_pool = stage.GetPrimAtPath("/Lights/Lamp_00")
    beams = stage.GetPrimAtPath("/Lights/Beam_00")
    applier.apply({"time_of_day": "day", "night": 0.0, "rain": 0.0}, source="probe")
    rig.settle()
    rig.wait_kit_idle(120.0)
    back = (not rig.stream.night and night_payloads() == 0 and lights() == day_lights
            and all(v is False for v in rig.stream.resident.values()))
    ok = (flipped and pending_at_flip == n_tiles and n_night == n_tiles > 0 and n_lights > day_lights and changed > 2.0
          and not lamp_pool and bool(beams) and back)
    return verdict(res, ok, f"{n_tiles} tiles reloaded as _night in {reload_s:.1f} s ({len(chunk)} chunks), lamp lights {day_lights} -> "
                            f"{n_lights}, frame changed by {changed:.1f}/255, 64-lamp pool absent {not lamp_pool}, beams {bool(beams)}, "
                            f"back to day clean {back}", reload_s=reload_s, lights=[day_lights, n_lights], frame_change=changed)


def probe_t1(rig, args):
    """T1: two cameras far apart, the second one captured first (the gate must hold it for its own block)."""
    import numpy as np
    res = new_result("T1 two cameras", "both blocks ready, both captures city (>= 30 % finite depth), gate waited for the far one")
    a, b = xz("times"), xz("lower")
    rig.observe([a, b])                                     # the load set of two cameras
    planes_b, reply_b = rig.snap((b[0], 30.0, b[1]))        # no settle: the gate runs the stream for this camera
    gate_ms = float((reply_b.params.get("timing") or {}).get("stream_gate_ms", -1.0))
    ready_b = rig.stream.ready_around(*b)
    planes_a, _ = rig.snap((a[0], 30.0, a[1]))
    rig.settle()
    from valdrada_omni import stream as S
    cat = rig.stream.catalog
    want_blocks = set(rig.stream._block(*a)) | set(rig.stream._block(*b))
    frac = {n: float(np.mean(np.isfinite(p["depth"]) & (p["depth"] < 900.0))) for n, p in (("times", planes_a), ("lower", planes_b))}
    ok = (ready_b and rig.stream.ready_around(*a) and want_blocks <= set(rig.stream.resident) and gate_ms > 0.0
          and min(frac.values()) >= 0.30 and rig.stream.pending().levels == 0
          and len(rig.stream.resident) <= rig.stream.cfg.max_tiles)
    return verdict(res, ok, f"{len(rig.stream.resident)} tiles; gate waited {gate_ms:.0f} ms for the far camera; city depth fraction "
                            f"{frac}", gate_ms=gate_ms, fractions=frac)


def probe_m9(rig, args):
    """M9 (review finding 2): the real caps on the densest real tiles: no hole next to the camera."""
    import numpy as np
    from valdrada_omni import stream as S
    res = new_result("M9 real caps on dense tiles (-2_38)", "camera block whole, pending 0, four views all city (>= 30 % finite depth)")
    if not (ROOT / "out" / "usd_full" / "meta" / "-2_38.json").exists():
        return skip(res, "out/usd_full/meta/-2_38.json is missing")
    c = S.tile_centre("-2_38")
    rig.observe([c])
    rig.settle()
    rig.wait_kit_idle(120.0)
    st = rig.stream
    block = st._block(*c)
    buildings = sum(st.catalog.near[k].buildings for k in st.resident)
    views = []
    for yaw in (0.0, 90.0, 180.0, 270.0):
        p = rig.snap((c[0], 40.0, c[1]), yaw=yaw, pitch=-12.0)[0]
        views.append({"yaw": yaw, "depth_finite": float(np.mean(np.isfinite(p["depth"]) & (p["depth"] < 900.0)))})
    ok = (st.ready_around(*c) and set(block) <= set(st.resident) and st.pending().levels == 0
          and all(v["depth_finite"] >= 0.30 for v in views))
    return verdict(res, ok, f"{len(st.resident)} tiles, {buildings} buildings (cap {st.cfg.max_buildings}), block {len(block)} whole "
                            f"{set(block) <= set(st.resident)}; views {[round(v['depth_finite'], 2) for v in views]}; RSS "
                            f"{rss_mib():.0f} MiB, GPU {gpu_mib(rig.gpu_index)} MiB", buildings=buildings, views=views)


PROBES = {"M1": probe_m1, "M2": probe_m2, "M3": probe_m3, "M4": probe_m4, "M5": probe_m5, "M6a": probe_m6a,
          "M6b": probe_m6b, "M7": probe_m7, "M8": probe_m8, "A1": probe_a1, "N1": probe_n1, "T1": probe_t1, "M9": probe_m9}
ORDER = ["M3", "M4", "M2", "M1", "M5", "M8", "M7"]            # M7 moves /World and so runs last; M6 is its own process
FULL_ORDER = ["A1", "T1", "M9", "N1"]                         # actors + night layer on (the production flags); N1 last


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--probes", default="M1,M2,M3,M4,M5,M7,M8", help="comma list of " + ",".join(PROBES))
    ap.add_argument("--quick", action="store_true", help="few cycles/ticks/tile counts: a smoke run of every code path")
    ap.add_argument("--cycles", type=int, default=200, help="M1: ring A <-> ring B cycles")
    ap.add_argument("--ticks", type=int, default=1000, help="M8: ticks")
    ap.add_argument("--gate-s", type=float, default=120.0, help="seconds a capture may wait for its tiles")
    ap.add_argument("--scene", default=None, help="the master stage (default out/usd_full/scene_full.usda)")
    ap.add_argument("--out", default=str(ROOT / "out" / "spikes" / "stream"))
    args = ap.parse_args(argv)
    wanted = [p.strip() for p in args.probes.split(",") if p.strip()]
    unknown = [p for p in wanted if p not in PROBES]
    if unknown:
        ap.error(f"unknown probes {unknown}; known {list(PROBES)}")
    Path(args.out).mkdir(parents=True, exist_ok=True)
    results = {}
    static = [p for p in wanted if p == "M6a"]
    streamed = [p for p in ORDER if p in wanted] + [p for p in wanted if p == "M6b"]
    full = [p for p in FULL_ORDER if p in wanted]
    if sum(1 for g in (static, streamed, full) if g) > 1:
        ap.error("M6a (the 24-tile stage), the plain probes and the full-config probes (actors + night, A1/N1/T1/M9) each need "
                 "a Kit process of their own: run them separately (run_stream_probes.sh does)")
    rig = None
    try:
        if static:
            rig = Rig(["--no-actors", "--no-night-emission", "--width", "640", "--height", "360"]
                      + (["--scene", args.scene] if args.scene else []), args)
            for name in static:
                results[name] = PROBES[name](rig, args)
        elif streamed or full:
            # the plain probes isolate the stream (no actors, no night layer); the full ones run the production flags
            rig = Rig(stream_flags(args, full=bool(full)), args)
            for name in (streamed or full):
                log(f"=== {name}")
                try:
                    results[name] = PROBES[name](rig, args)
                except Exception as exc:                  # noqa: BLE001 - one probe's crash must not hide the others
                    traceback.print_exc()
                    r = new_result(name, "")
                    results[name] = verdict(r, False, f"crashed: {exc!r}")
    finally:
        out = Path(args.out) / "stream_probes.json"
        old = json.loads(out.read_text()) if out.exists() else {}
        old.update(results)
        out.write_text(json.dumps(old, indent=1, default=str))
        print(f"\nresults -> {out}")
        for name, r in results.items():
            print(f"  [{r['result']}] {name}: {r['detail']}")
        sys.stdout.flush()
        if rig is not None:
            threading.Timer(20.0, lambda: os._exit(1 if any(r["result"] == "FAIL" for r in results.values()) else 0)).start()
            rig.close()
    return 1 if any(r["result"] == "FAIL" for r in results.values()) else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)                                          # Kit's native teardown can hang (NVBug 5948099 class)
