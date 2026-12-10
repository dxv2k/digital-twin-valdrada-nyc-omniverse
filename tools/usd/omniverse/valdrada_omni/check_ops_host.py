"""Host-only checks of the operation flags and the multi-renderer hub (parity rows 3, 6, 12, 66, 71, 72).

No Kit and no GPU: the renderers are the client's synthetic `SolidCapture` and the core is the real headless server.

  1. tier table: low/medium switch off what Unreal's low/medium tiers switch off (AO, GI, reflections), high is Kit
     106.5's defaults, cinematic buys samples; every tier has a subframe count;
  2. `apply_quality` writes the documented RTX keys and reads them back; `--quality`/`--gpu` parse, and an unknown
     tier is rejected; the A/B flag file only accepts a tier name;
  3. `Host.load_report` turns Kit's asset/streaming status into Unreal's `render.loaded` pending and resident block
     (`levels`, `cells`, `levels_pending`, `cells_pending`, `compiling`) and `refresh_load` re-sends it; a real file
     load counts until it ends, while the streaming-busy flag alone cannot hold a renderer that nothing has captured
     yet at pending > 0 (`world.wait_until_loaded()` before the first tick);
  4. against the real core: two renderer clients attach to one hub; each hello's `tier` reaches the core (row 3/72),
     `host.view`/`host.train_kinds` carry the hello answer tables (row 6), the initial load answers pending > 0 from
     the injected status and `world.wait_until_loaded()` releases only after `refresh_load` reports 0 (rows 12/66);
  5. `serving()` routing (core/api/render.mjs:409-416): a group served by both renderers goes to the one serving more
     of its outputs, a group served by one goes to it, and a tie stays on the first renderer without splitting the
     capture across the two.

    ~/.local/bin/uv run --no-config --no-project --with numpy --with usd-core python \\
        tools/usd/omniverse/valdrada_omni/check_ops_host.py

The core needs `node` and the repo's node_modules (the server imports three); nothing here touches Kit.
"""
from __future__ import annotations

import argparse
import os
import queue
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))                 # tools/usd/omniverse: import valdrada_omni
sys.path.insert(0, str(REPO / "PythonAPI"))          # as PythonAPI/examples/quickstart.py does

import spatialtwin                                       # noqa: E402

from valdrada_omni import kit_host                    # noqa: E402
from valdrada_omni.client import RendererClient       # noqa: E402

PORT = 2370
RENDERER_A = "ops-a"
RENDERER_B = "ops-b"
OUTPUTS_A = ("rgb", "depth")                          # 2 of the mixed group's 3: the "most outputs" winner
OUTPUTS_B = ("depth", "semantic")                     # overlaps A on depth, serves the semantic-only group


# ---------------------------------------------------------------- fixtures
class FakeLabels:
    kind_sizes: dict = {}
    classes: dict = {}

    def configure(self, hello) -> None:               # noqa: ARG002 - the real labels table needs Kit
        pass


class FakeCapturer:
    """The Host's capture side, unused here: the client's SolidCapture answers every capture."""

    def __init__(self) -> None:
        self.labels = FakeLabels()
        self.by_id: dict = {}
        self.by_name: dict = {}
        self.sky_id = 0
        self.stage = None


class StubHandler(kit_host.Host):
    """A Host whose captures fall through to the client's synthetic planes (no Kit stage needed)."""

    def _on_capture(self, request):
        return None


class Status:
    """The mutable status a Host's status_fn returns (the check plays Kit's asset/hydra status)."""

    def __init__(self, value=None) -> None:
        self.value = dict(value or {})

    def set(self, value) -> None:
        self.value = dict(value)

    def __call__(self) -> dict:
        return dict(self.value)


class QueueSink:
    def __init__(self) -> None:
        self.queue: "queue.Queue" = queue.Queue()

    def __call__(self, data) -> None:
        self.queue.put(data)

    def take(self):
        try:
            return self.queue.get_nowait()
        except queue.Empty:
            return None


class FakeSettings:
    def __init__(self) -> None:
        self.values: dict = {}

    def set(self, key, value) -> None:
        self.values[key] = value

    def get(self, key, default=None):
        return self.values.get(key, default)

    def destroy_item(self, key) -> None:
        self.values.pop(key, None)


class FakePrim:
    def __init__(self, children) -> None:
        self.children = list(children)

    def GetChildren(self):
        return list(self.children)


class FakeStage:
    """Enough of a Usd.Stage for `stage_level_count`: tile prims win over the used-layer count."""

    def __init__(self, tiles: int | None) -> None:
        self.tiles = tiles
        self.layers = ["scene.usda", "city.usda", "a.usda"]

    def GetPrimAtPath(self, path):
        if path == "/World/Tiles" and self.tiles is not None:
            return FakePrim(range(self.tiles))
        return None

    def GetUsedLayers(self):
        return list(self.layers)


# ---------------------------------------------------------------- process helpers
def port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def start_core(port: int):
    log_path = Path(tempfile.mkstemp(prefix="valdrada-ops-core-", suffix=".log")[1])
    logf = open(log_path, "w")
    env = os.environ.copy()
    env.pop("DISPLAY", None)
    cmd = ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(port), "--host", "127.0.0.1",
           "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", "1", "--idle-fps", "0"]
    proc = subprocess.Popen(cmd, cwd=str(REPO), stdout=logf, stderr=subprocess.STDOUT, env=env,
                            start_new_session=True)
    return proc, log_path, logf


def stop_core(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=5)


def tail(path: Path, lines: int = 25) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def wait_for(predicate, timeout: float, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


# ---------------------------------------------------------------- the check
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--ready-timeout", type=float, default=240.0)
    args = ap.parse_args(argv)

    checks: list[tuple[str, bool, str]] = []

    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    # ---- 1/2: the tier table, apply/readback, CLI and the A/B flag
    tiers = {name: kit_host.quality_settings(name) for name in kit_host.QUALITY_SETTINGS}
    check("tiers: four tiers with a subframe count", set(tiers) == {"low", "medium", "high", "cinematic"}
          and all(isinstance(q["subframes"], int) and q["subframes"] > 0 for q in tiers.values()),
          ", ".join(f"{name}:{q['subframes']}" for name, q in tiers.items()))
    check("tiers: low switches AO, GI and reflections off",
          not tiers["low"]["ao"] and not tiers["low"]["gi"] and not tiers["low"]["reflections"],
          repr({k: tiers["low"][k] for k in ("ao", "gi", "reflections")}))
    check("tiers: medium keeps AO, leaves GI and reflections off",
          tiers["medium"]["ao"] and not tiers["medium"]["gi"] and not tiers["medium"]["reflections"])
    check("tiers: high is Kit 106.5's state (maxMipCount 15; its other numbers are reference values for the ordering)",
          tiers["high"] == {"ao": True, "ao_samples": (3, 9), "gi": True, "gi_bounces": 2, "gi_samples": 1,
                            "reflections": True, "reflection_bounces": 1, "reflection_samples": 1,
                            "max_mip": 15, "texture_budget": 0.6, "subframes": 2}, repr(tiers["high"]))
    check("tiers: low < high in texture resolution, budget and subframes",
          tiers["low"]["max_mip"] < tiers["high"]["max_mip"]
          and tiers["low"]["texture_budget"] < tiers["high"]["texture_budget"]
          and tiers["low"]["subframes"] < tiers["high"]["subframes"],
          f"mips {tiers['low']['max_mip']}/{tiers['high']['max_mip']}, "
          f"budget {tiers['low']['texture_budget']}/{tiers['high']['texture_budget']}, "
          f"subframes {tiers['low']['subframes']}/{tiers['high']['subframes']}")
    check("tiers: cinematic samples above high",
          tiers["cinematic"]["gi_bounces"] > tiers["high"]["gi_bounces"]
          and tiers["cinematic"]["reflection_samples"] > tiers["high"]["reflection_samples"]
          and tiers["cinematic"]["ao_samples"][1] > tiers["high"]["ao_samples"][1])

    settings = FakeSettings()
    applied = kit_host.apply_quality(settings, "low", log=lambda _m: None)
    expect = {"/rtx/ambientOcclusion/enabled": False,
              "/rtx/indirectDiffuse/enabled": False,
              "/rtx/reflections/enabled": False,
              "/rtx-transient/resourcemanager/maxMipCount": 11,
              "/rtx-transient/resourcemanager/texturestreaming/memoryBudget": 0.35,
              "/rtx/ambientOcclusion/minSamples": 1,
              "/rtx/ambientOcclusion/maxSamples": 3}
    check("apply_quality: low writes and reads back the documented keys",
          all(applied["set"].get(key) == value for key, value in expect.items())
          and all(settings.values.get(key) == value for key, value in expect.items()),
          repr(applied["set"]))
    check("apply_quality: returns the tier's subframes", applied["subframes"] == 1, f"{applied['subframes']}")
    kit_own = {"/rtx/ambientOcclusion/enabled": True, "/rtx/indirectDiffuse/enabled": True, "/rtx/reflections/enabled": True,
               "/rtx-transient/resourcemanager/maxMipCount": 15}           # Kit 106.5's measured state (the other keys are unset)
    fresh = FakeSettings()
    fresh.values.update(kit_own)
    high_applied = kit_host.apply_quality(fresh, "high", log=lambda _m: None)
    check("apply_quality: high writes nothing (Kit's own state: the sample/bounce/budget keys stay unset, maxMipCount 15)",
          fresh.values == kit_own and high_applied["set"]["/rtx/indirectDiffuse/maxBounces"] is None
          and high_applied["set"]["/rtx-transient/resourcemanager/maxMipCount"] == 15, repr(fresh.values))
    after_low = FakeSettings()
    after_low.values.update(kit_own)
    kit_host.apply_quality(after_low, "low", log=lambda _m: None)
    low_written = after_low.values.get("/rtx/indirectDiffuse/enabled") is False and "/rtx/indirectDiffuse/maxBounces" in after_low.values
    kit_host.apply_quality(after_low, "high", log=lambda _m: None)
    check("apply_quality: high after low puts Kit's own values back (and removes the keys that were unset)",
          low_written and after_low.values == kit_own, repr(after_low.values))

    parsed = kit_host.parse_args(["--port", str(args.port), "--quality", "cinematic", "--gpu", "1"])
    defaults = kit_host.parse_args(["--port", str(args.port)])
    check("flags: --quality/--gpu parse, defaults are high and the first GPU",
          parsed.quality == "cinematic" and parsed.gpu == 1
          and defaults.quality == "high" and defaults.gpu is None,
          f"quality {parsed.quality}, gpu {parsed.gpu}; default quality {defaults.quality}, gpu {defaults.gpu}")
    check("flags: the subframe default follows the tier", defaults.subframes is None
          and kit_host.quality_settings(defaults.quality)["subframes"] == 2)
    rejected = False
    try:
        kit_host.parse_args(["--quality", "ultra"])
    except SystemExit:
        rejected = True
    check("flags: an unknown tier is rejected", rejected)

    flag = Path(tempfile.mkstemp(prefix="valdrada-quality-", suffix=".flag")[1])
    try:
        flag.write_text("LOW\n")
        low_flag = kit_host.read_quality_flag(flag)
        flag.write_text("ultra\n")
        bad_flag = kit_host.read_quality_flag(flag)
        missing_flag = kit_host.read_quality_flag(flag.with_suffix(".absent"))
        check("quality flag: a tier name is read, anything else ignored",
              low_flag == "low" and bad_flag is None and missing_flag is None,
              f"{low_flag!r}, {bad_flag!r}, {missing_flag!r}")
    finally:
        flag.unlink(missing_ok=True)

    check("stage_level_count: /World/Tiles children", kit_host.stage_level_count(FakeStage(24)) == 24)
    check("stage_level_count: used layers when the tile prim is gone",
          kit_host.stage_level_count(FakeStage(None)) == 3)

    # ---- 3: the render.loaded block, without Kit
    status = Status({"assets": 3, "streaming": 1})
    host = kit_host.Host(FakeCapturer(), log=lambda _m: None, status_fn=status, stage_levels=24)
    load = SimpleNamespace(seq=7, frame=11, tier="low", tiles=["T0_n4"], cells=["c1", "c2"], chunks=[])
    pending, resident = host.load_report(load)
    ue_keys = {"levels", "cells", "levels_pending", "cells_pending", "compiling"}
    check("load_report: pending counts Kit's loading files and busy streaming", pending == 4, f"{pending}")
    check("load_report: resident has Unreal's keys with real numbers",
          ue_keys <= set(resident) and resident["levels"] == 24 and resident["cells"] == 2
          and resident["levels_pending"] == 0 and resident["cells_pending"] == 0
          and resident["compiling"] == 4,
          repr(resident))
    status.set({})
    zero_pending, zero_resident = host.load_report(load)
    check("load_report: an idle Kit reports compiling 0", zero_pending == 0 and zero_resident["compiling"] == 0)
    status.set({"assets": 3, "streaming": 1})       # the status the Kit host answers its first load with

    # rows 12/66 regression guard: a renderer nothing has asked to capture yet must not stay pending on the streaming
    # busy flag alone (world.wait_until_loaded before the first tick), while a real file load keeps counting
    streaming = Status({"assets": 0, "streaming": 1})
    idle_host = kit_host.Host(FakeCapturer(), log=lambda _m: None, status_fn=streaming, stage_levels=24,
                              streaming_grace_s=0.3)
    idle_host.mark_activity()
    idle = idle_host.load_report(load)[0]
    check("load_report: streaming alone is not pending before the first capture", idle == 0, f"{idle}")
    files = Status({"assets": 2, "streaming": 0})
    files_host = kit_host.Host(FakeCapturer(), log=lambda _m: None, status_fn=files, stage_levels=24,
                               streaming_grace_s=0.05)
    files_host.mark_activity()
    time.sleep(0.1)
    still = files_host.load_report(load)[0]
    check("load_report: real file loads keep pending after the window", still == 2, f"{still}")

    class CaptureHost(kit_host.Host):
        def _on_capture(self, request):
            return None

    capture_host = CaptureHost(FakeCapturer(), log=lambda _m: None, status_fn=streaming, stage_levels=24,
                               streaming_grace_s=0.3)
    capture_host.on_capture(SimpleNamespace(outputs=(), camera=None, frame=0, capture=0))
    armed = capture_host.load_report(load)[0]
    time.sleep(0.4)
    settled = capture_host.load_report(load)[0]
    check("load_report: a capture counts streaming briefly, then settles",
          capture_host.captures == 1 and armed == 1 and settled == 0, f"{armed} -> {settled}")

    # review B1: the main loop calls refresh_load on every pass; at pending 0 it must not send (the core answers every
    # render.loaded, and a send per pass kept Kit's idle update from ever running)
    class LoopClient:
        def __init__(self, load):
            self.last_load = load
            self.sent: list[int] = []
            self.resident: list[dict] = []

        def report_loaded(self, pending, resident=None):
            self.sent.append(int(pending))
            self.resident.append(dict(resident or {}))
            return True

    quiet_status = Status({})
    quiet_host = kit_host.Host(FakeCapturer(), log=lambda _m: None, status_fn=quiet_status, stage_levels=24)
    quiet_client = LoopClient(load)
    quiet_host.on_load(load)
    t_end, passes = time.monotonic() + 2.0, 0
    while time.monotonic() < t_end:
        quiet_host.refresh_load(quiet_client)
        passes += 1
        time.sleep(0.001)
    check("refresh_load: 2 s of loop passes at pending 0 send at most once", len(quiet_client.sent) <= 1,
          f"{passes} passes, {len(quiet_client.sent)} sends")
    quiet_status.set({"assets": 2})
    t_end = time.monotonic() + 1.0
    while time.monotonic() < t_end:
        quiet_host.refresh_load(quiet_client, min_interval=0.2)
        time.sleep(0.01)
    busy_sends = len(quiet_client.sent)
    quiet_status.set({})
    time.sleep(0.3)
    quiet_host.refresh_load(quiet_client, min_interval=0.2)
    time.sleep(0.3)
    for _ in range(50):
        quiet_host.refresh_load(quiet_client, min_interval=0.2)
    check("refresh_load: pending > 0 re-sends once per interval, the change to 0 is sent once and then it is quiet",
          4 <= busy_sends <= 6 and quiet_client.sent[:busy_sends] == [2] * busy_sends
          and quiet_client.sent[busy_sends:] == [0], f"sends {quiet_client.sent}")
    new_load = SimpleNamespace(seq=1, frame=0, tier="high", tiles=["T"], cells=["a", "b", "c", "d", "e"], chunks=[])
    quiet_client.last_load = new_load                  # a reconnect: the new hello's load set, never answered by on_load
    quiet_status.set({"assets": 1})
    time.sleep(0.3)
    quiet_host.refresh_load(quiet_client, min_interval=0.0)
    check("refresh_load: the resident block follows the current connection's load set (review minor 9)",
          quiet_client.resident[-1].get("cells") == 5, repr(quiet_client.resident[-1]))

    # ---- 4/5: the real core, two synthetic renderers
    if shutil.which("node") is None:
        print("FATAL: node is not on PATH", file=sys.stderr)
        return 2
    if port_open(args.host, args.port):
        print(f"FATAL: something already listens on {args.host}:{args.port}", file=sys.stderr)
        return 2

    proc, log_path, logf = start_core(args.port)
    api = None
    client_a = client_b = None
    try:
        world = None
        deadline = time.monotonic() + args.ready_timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                print(f"FATAL: the core exited ({proc.returncode}); log tail:\n{tail(log_path)}", file=sys.stderr)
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
            print(f"FATAL: the core did not become ready; log tail:\n{tail(log_path)}", file=sys.stderr)
            return 2
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        print(f"=== ops: core {args.host}:{args.port}, API {api.get_server_version()} ===")

        host_a = StubHandler(FakeCapturer(), log=lambda _m: None, status_fn=status, stage_levels=24)
        host_b = StubHandler(FakeCapturer(), log=lambda _m: None, status_fn=Status({}), stage_levels=24)
        client_a = RendererClient(args.host, args.port, handlers=host_a, outputs=list(OUTPUTS_A),
                                  renderer=RENDERER_A, version="check-ops-host", tier="low")
        client_a.start()
        if wait_for(lambda: client_a.hello is not None, 30.0) is None:
            print("FATAL: renderer A's hello was not answered", file=sys.stderr)
            return 2
        client_b = RendererClient(args.host, args.port, handlers=host_b, outputs=list(OUTPUTS_B),
                                  renderer=RENDERER_B, version="check-ops-host", tier="high")
        client_b.start()
        if wait_for(lambda: client_b.hello is not None, 30.0) is None:
            print("FATAL: renderer B's hello was not answered", file=sys.stderr)
            return 2

        def renderer_rows():
            info = api.get_server_info()
            rows = [row for row in (info.get("renderer") or []) if isinstance(row, dict)]
            return {row.get("renderer"): row for row in rows}

        rows = wait_for(lambda: renderer_rows() if set(renderer_rows()) == {RENDERER_A, RENDERER_B} else None, 30.0)
        check("hub: two renderers attached", rows is not None, repr(rows))
        if rows:
            check("row 3/72: each hello's tier reached the core",
                  rows[RENDERER_A]["tier"] == "low" and rows[RENDERER_B]["tier"] == "high",
                  f"{RENDERER_A} {rows[RENDERER_A]['tier']}, {RENDERER_B} {rows[RENDERER_B]['tier']}")

        # ---- row 6: the hello's view and train kinds are stored on the host
        view = host_a.view
        check("row 6: host.view is the hello's view block",
              isinstance(view, dict) and len(view.get("pos") or ()) == 3 and "fov_y_deg" in view,
              repr({k: view.get(k) for k in ("pos", "quat", "fov_y_deg")}))
        expected_trains = list(client_a.hello.train_kinds) if client_a.hello else []
        check("row 6: host.train_kinds is the hello's train table",
              bool(expected_trains) and host_a.train_kinds == expected_trains,
              f"{host_a.train_kinds}")

        # ---- rows 12/66: the load answer carries Kit's real pending, then refresh releases the wait
        check("rows 12/66: the first load answered pending 4 from Kit's status",
              host_a.loads > 0 and host_a.resident is not None
              and host_a.resident.get("compiling") == 4, f"loads {host_a.loads}, pending {host_a.pending}")
        pending_seen = wait_for(lambda: (renderer_rows().get(RENDERER_A) or {}).get("pending"), 20.0)
        check("rows 12/66: the core holds the renderer's pending", pending_seen == 4, f"pending {pending_seen}")
        status.set({})
        host_a.refresh_load(client_a, min_interval=0.0)
        released = wait_for(lambda: (renderer_rows().get(RENDERER_A) or {}).get("pending") == 0, 20.0)
        check("rows 12/66: refresh_load reports compiling 0", bool(released),
              f"pending {(renderer_rows().get(RENDERER_A) or {}).get('pending')}")
        loaded = world.wait_until_loaded()
        check("rows 12/66: world.wait_until_loaded returns after the 0", isinstance(loaded, dict)
              and loaded.get("loaded") is True, repr(loaded))

        # the ConnectUX regression: a renderer nothing has captured yet must not be held pending by Kit's streaming
        # busy flag, so wait_until_loaded() before the first tick returns at once instead of burning the 300 s timeout
        host_b.status_fn = Status({"assets": 0, "streaming": 1})
        host_b.mark_activity()
        host_b.refresh_load(client_b, min_interval=0.0)
        pending_b = wait_for(lambda: (renderer_rows().get(RENDERER_B) or {}).get("pending") == 0, 10.0)
        check("rows 12/66: streaming alone leaves a renderer with no capture at pending 0", bool(pending_b),
              f"pending {(renderer_rows().get(RENDERER_B) or {}).get('pending')}")
        started = time.monotonic()
        waited = world.wait_until_loaded()
        elapsed = time.monotonic() - started
        check("rows 12/66: wait_until_loaded before any tick returns", isinstance(waited, dict)
              and waited.get("loaded") is True and elapsed < 10.0, f"{waited} in {elapsed:.2f} s")

        # ---- row 72: serving() routes each group by the outputs it serves
        spectator = world.get_spectator()
        lib = world.get_blueprint_library()

        def spawn_camera(kind, size=None, fov=90.0):
            bp = lib.find(kind)
            if size is not None:
                bp.set_attribute("image_size_x", size[0])
                bp.set_attribute("image_size_y", size[1])
            bp.set_attribute("fov", fov)
            return world.spawn_actor(bp, spatialtwin.Transform(), attach_to=spectator)

        g1_rgb = spawn_camera("sensor.camera.rgb")
        g1_depth = spawn_camera("sensor.camera.depth")
        g2_sem = spawn_camera("sensor.camera.semantic_segmentation", (640, 360), 70.0)
        # (the RGB sensor is forced to the server's size, so a mixed group is made by pose/fov, not by size)
        g3_rgb = spawn_camera("sensor.camera.rgb", None, 60.0)
        g3_depth = spawn_camera("sensor.camera.depth", (1280, 720), 60.0)
        g3_sem = spawn_camera("sensor.camera.semantic_segmentation", (1280, 720), 60.0)
        sensors = (g1_rgb, g1_depth, g2_sem, g3_rgb, g3_depth, g3_sem)
        sinks = {sensor.id: QueueSink() for sensor in sensors}
        for sensor in sensors:
            sensor.listen(sinks[sensor.id])
        print(f"groups: g1 rgb+depth {g1_rgb.id}/{g1_depth.id}; g2 semantic {g2_sem.id}; "
              f"g3 rgb+depth+semantic {g3_rgb.id}/{g3_depth.id}/{g3_sem.id}")

        client_a.capture_times.clear()
        client_b.capture_times.clear()
        raised = None
        try:
            world.tick()
        except spatialtwin.SpatialTwinError as exc:
            raised = exc
        check("serving: the mixed tie does not split a capture, so the tick raises needs_renderer",
              raised is not None and raised.code == "needs_renderer", repr(raised))
        tick = world.last_tick or {}
        entries = [e for e in ((tick.get("timing") or {}).get("sensors") or [])]
        errors = [e for e in entries if e.get("error")]
        check("serving: the unserved semantic sensor is reported for the tie's winner",
              len(errors) == 1 and errors[0].get("sensors") == [g3_sem.id]
              and errors[0].get("renderer") == RENDERER_A and errors[0].get("outputs") == ["semantic"],
              repr(errors))
        got = {s.id: sinks[s.id].take() for s in (g1_rgb, g1_depth, g2_sem, g3_rgb, g3_depth, g3_sem)}
        check("serving: the served sensors still delivered",
              all(got[s.id] is not None for s in (g1_rgb, g1_depth, g2_sem, g3_rgb, g3_depth)),
              "delivered " + ",".join(str(sid) for sid, data in got.items() if data is not None))
        check("serving: the unserved sensor delivered no frame", got[g3_sem.id] is None)

        caps_a = {tuple(sorted(c["outputs"])) for c in client_a.capture_times}
        caps_b = {tuple(sorted(c["outputs"])) for c in client_b.capture_times}
        check("serving: rgb+depth went to the renderer serving both (2 of 2, not B's 1)",
              caps_a == {("depth", "rgb")} and caps_b == {("semantic",)},
              f"A {sorted(caps_a)}, B {sorted(caps_b)}")
        check("serving: the semantic-only group went to the renderer that serves it",
              len(client_b.capture_times) == 1 and client_b.capture_times[0]["outputs"] == ["semantic"],
              repr(client_b.capture_times))
        check("serving: the renderer serving fewer of the mixed group's outputs got no capture",
              all("semantic" not in c["outputs"] for c in client_a.capture_times)
              and all("rgb" not in c["outputs"] for c in client_b.capture_times))
        groups = [set(e.get("sensors") or ()) for e in entries if e.get("sensors")]
        check("serving: three groups were captured in one tick",
              {frozenset((g1_rgb.id, g1_depth.id)), frozenset((g2_sem.id,)),
               frozenset((g3_rgb.id, g3_depth.id, g3_sem.id))} <= set(map(frozenset, groups)),
              repr(sorted(map(sorted, groups))))

        for sensor in sensors:
            sensor.stop()
            sensor.destroy()
    finally:
        for client in (client_a, client_b):
            if client is not None:
                try:
                    client.stop()
                except Exception:                    # noqa: BLE001 - the core is being stopped anyway
                    pass
        if api is not None:
            try:
                api.close()
            except Exception:                        # noqa: BLE001
                pass
        stop_core(proc)
        logf.close()
        if proc.returncode not in (0, -signal.SIGTERM):
            print(f"core log tail:\n{tail(log_path)}", file=sys.stderr)

    passed = sum(1 for _, ok, _ in checks if ok)
    failed = [(name, detail) for name, ok, detail in checks if not ok]
    print(f"\n{passed}/{len(checks)} checks passed" + (f"; FAILED: {[name for name, _ in failed]}" if failed else ""))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
