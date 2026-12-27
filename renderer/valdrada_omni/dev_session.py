"""In-Kit half of the persistent dev renderer (`kit_session.py`): reload the valdrada_omni code and re-attach to another core
without restarting Kit. Imported by `kit_host.py` only when it runs with `--dev-session DIR`; zero cost otherwise.

A cold Kit start is 10-13 minutes (stage open + shader compile); what an agent edits is the renderer *code* (capture,
pools, writers, env, night ...). The session keeps the SimulationApp and the opened static stage, and on a `reload`
request puts everything the host built back to the state a cold start has right after the stage opened, runs the module
sources again and builds the host exactly as a cold start does (`kit_host.build_host`).

Control channel (files in DIR, no network port; the CLI writes, this module polls between messages in the main loop):

    request.json            {"id", "op": "reload"|"attach"|"census"|"ping", ...}   written with tmp + rename
    response.<id>.json      the answer, written with tmp + rename
    status.json             state, effective flags, code freshness, last reload, last error; heartbeat every 2 s

What a reload undoes (`DevSession._teardown`): the client's link to the core, the capture render product + annotators,
every prim the host authored (the session layer and the root layer are put back to the snapshot taken after the stage
opened), prebuilt night overlay layers' in-memory edits, the carb /rtx settings written since (exposure time, fog, aa ...),
the Python objects of the old host. What it does not undo is listed in docs/reports/README_dev_session.md.

After every reload and attach `DevSession._assess` renders one raster RGB probe frame and compares the runtime prim census with
the cold start's; a black probe in the day preset, a failed probe, or a census that left the cold start's makes the state
`degraded` (status.json `health`, every response's `health`), and the CLI / kit_dev helper refuse such a session
(docs/reports/README_dev_session.md, "Degraded sessions").

No Kit import at module level: the host test and `kit_session.py` import this file for the control-channel constants.
"""
from __future__ import annotations

import ast
import contextlib
import copy
import gc
import io
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
import traceback
import types
from pathlib import Path
from types import SimpleNamespace

PKG = "valdrada_omni"
PKG_DIR = Path(__file__).resolve().parent
ENTRY = f"{PKG}.kit_host"
REQUEST = "request.json"
TAKEN = "request.taken.json"
STATUS = "status.json"
HEARTBEAT_S = 2.0
# Options that only apply when SimulationApp starts or the stage opens: a reload cannot change them ("needs restart").
RESTART_KEYS = ("gpu", "width", "height", "scene", "no_scene", "repo", "no_actors", "instance_label_budget", "stream")
# The runtime roots whose prim counts a census reports (what the host creates; the static stage lives under /World).
CENSUS_ROOTS = ("/Sim", "/Lights", "/Env", "/Sun", "/Moon", "/Valdrada", "/Render", "/Sky")
# Classes whose live instances a census counts: after a reload each must be 1 (or 0), more means the old host leaked.
CENSUS_CLASSES = ("Capturer", "Host", "RendererClient", "Link", "VehiclePool", "WalkerPool", "TrainPool", "FabricWriter",
                  "UsdWriter", "FabricSkelWriter", "UsdSkelWriter", "EnvApplier", "NightLayer", "ExposureController",
                  "RigidDrawer", "LabelState")
RTX_PREFIX = "/rtx"
AA_KEYS = ("/rtx/post/aa/op", "/rtx-transient/post/aa/limitedOps")      # kit_host.AA_KEY, AA_LIMITED_KEY
# Kit's own subtrees in the session layer: /Render holds omni.syntheticdata's pipeline graph (created lazily at the first render
# product, after the stage opened). Removing it leaves SyntheticData with a dead graph handle ("Invalid object in Py_Graph"), so a
# restore never touches it; the capture product removes its own /Render prim itself (Capturer._destroy_product).
KIT_OWNED = ("/Render",)
EXCLUDE = (f"{PKG}.dev_session",)                       # the running controller is never re-executed under itself
KEEP_SUBLAYERS = ("night/block_night.usda",)             # the prebuilt night overlay: dropping and re-adding it makes Hydra rebuild
                                                          # 4,498 materials (~45 s); a reload puts its content back from disk instead
# ---- the health guard: after every reload and attach one raster RGB probe frame and the prim census are checked, because a
# renderer whose lights are gone (black raster frames) or whose /Sim holds a leaked pool measures nothing useful and must never
# again be mistaken for a working one (the defect behind docs/reports/README_dev_session.md "Degraded sessions").
PROBE_BLACK_MEDIAN = 2.0                                   # 0-255 luma median of the day probe; a working day frame is ~38
PRIM_TOL_ABS, PRIM_TOL_REL = 8, 0.10                       # a root's prim count may differ from the cold start's by max(8, 10 %)
CENSUS_FLAGS = ("no_env", "no_night_emission", "no_actors", "no_walkers")   # flags that legitimately change the prim census
ATTACH_ROOTS = tuple(r for r in CENSUS_ROOTS if r not in ("/Sim", "/Render"))   # /Sim grows with the pools' parked prims on attach
DEGRADED = "degraded"
ALLOW_DEGRADED_ENV = "VALDRADA_KIT_ALLOW_DEGRADED"        # 1: a check's kit_dev helper may use a degraded session (run --allow-degraded)
COLD_RESTART = "cold restart needed (kit_session.py stop, then start)"


def luma_median(rgb) -> tuple[float, float]:
    """(median, mean) of the 0-255 luma (Rec.601 integer weights, what the checks' own luma uses) of an HxWx3+ uint8 frame."""
    import numpy as np

    a = np.asarray(rgb)[..., :3].astype(np.int32)
    y = (54 * a[..., 0] + 183 * a[..., 1] + 19 * a[..., 2]) >> 8
    return float(np.median(y)), float(y.mean())


def prim_tolerance(base: int) -> int:
    return max(PRIM_TOL_ABS, int(base * PRIM_TOL_REL))


def census_problems(base: dict | None, now: dict | None, roots, *, growth_only: bool = False) -> list[str]:
    """The runtime roots whose prim count left the cold start's by more than the tolerance (growth only: shrinking is fine,
    for a reload whose flags legitimately remove prims)."""
    problems = []
    for root in roots:
        b, n = (base or {}).get(root), (now or {}).get(root)
        if b is None or n is None:
            continue
        if n - b > prim_tolerance(b) or (not growth_only and b - n > prim_tolerance(b)):
            problems.append(f"{root} holds {n} prims, the cold start's census has {b}")
    return problems


def probe_problems(probe: dict | None) -> list[str]:
    """Why a probe frame cannot be trusted: it failed, or it is black where the preset is the day one."""
    if not probe:
        return ["no probe frame was rendered"]
    if probe.get("error"):
        return [f"the probe frame failed: {probe['error']}"]
    median = probe.get("median")
    if probe.get("judged") and median is not None and median < PROBE_BLACK_MEDIAN:
        return [f"the raster RGB probe frame is black (median luma {median:.1f} < {PROBE_BLACK_MEDIAN:g} in the day preset)"]
    return []


def health_message(health: dict | None) -> str | None:
    """The one line a refusal prints for a degraded session; None when the session is healthy (or reports no health)."""
    if not health or not health.get("degraded"):
        return None
    return (f"the dev renderer is DEGRADED: {health.get('reason') or 'unknown'}; {COLD_RESTART}. Evidence measured on it "
            "would be wrong; pass --allow-degraded only to debug the session itself")


# The control directory is the only door into the Kit process (a reload executes Python from it): only its owner may use it.
REQUEST_ID = re.compile(r"[0-9a-f]{12}")                       # kit_session.call's `uuid4().hex[:12]`; it names a response file
ENV_KEY = re.compile(r"(?:VALDRADA|VALDADA)_[A-Z0-9_]+")       # the only environment a request may set (checks' own switches)
OVERLAY_DIR = "overlay"                                        # under the control dir: where overlay and controller sources live


class Refused(Exception):
    """The request was not carried out and nothing changed (a capture in flight, a flag that needs a restart ...)."""


class UnsafeControlDir(Exception):
    """The control directory could be written by someone other than its owner (or is not a real directory)."""


def check_ctl_dir(path, owner_uid: int | None = None) -> None:
    """Raises UnsafeControlDir unless `path` is a real directory (no symlink), without group/other permissions, and (when
    `owner_uid` is given) owned by that user. Requests are executed as code: a directory others can write is a way in."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise UnsafeControlDir(f"control dir {path}: {exc.strerror}") from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise UnsafeControlDir(f"control dir {path} is a symlink or not a directory")
    if owner_uid is not None and st.st_uid != owner_uid:
        raise UnsafeControlDir(f"control dir {path} is owned by uid {st.st_uid}, not by uid {owner_uid}")
    if st.st_mode & 0o077:
        raise UnsafeControlDir(f"control dir {path} is accessible to group/other (mode {st.st_mode & 0o777:o}): chmod 700 it")


def inside(path, root) -> bool:
    """True when `path` (symlinks resolved) is under `root` (resolved)."""
    try:
        Path(os.path.realpath(path)).relative_to(os.path.realpath(root))
    except ValueError:
        return False
    return True


def check_env(env: dict) -> dict:
    """The request's environment, or Refused: only VALDRADA_* / VALDADA_* keys (nothing like LD_PRELOAD or PATH)."""
    bad = sorted(k for k in env if not ENV_KEY.fullmatch(k))
    if bad:
        raise Refused(f"environment key(s) not allowed: {', '.join(bad)} (only VALDRADA_* and VALDADA_* may be set)")
    return env


def response_name(rid: str) -> str:
    return f"response.{rid}.json"


def write_json(path: Path, obj) -> None:
    """Atomic: the reader sees the old file or the whole new one."""
    path = Path(path)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True, default=str), encoding="utf-8")
    os.replace(tmp, path)


def create_json(path: Path, obj) -> None:
    """Create `path` with `obj` only if it does not exist yet (FileExistsError otherwise): the content is written under a name
    made with O_CREAT|O_EXCL and hard-linked into place, so a reader never sees a partial file and two writers never both win."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.new{os.getpid()}.{time.monotonic_ns()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(obj, indent=1, sort_keys=True, default=str))
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- module closure and reload order
def _module_file(name: str) -> Path | None:
    rel = name[len(PKG) + 1:] if name != PKG else "__init__"
    path = PKG_DIR / (rel.replace(".", "/") + ".py")
    return path if path.is_file() else None


def _package_imports(tree: ast.AST, top_level_only: bool) -> set[str]:
    """The valdrada_omni modules a module's source imports (`from . import x`, `from valdrada_omni.y import z`, ...)."""
    found: set[str] = set()

    def statements(body):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            yield node
            for field in ("body", "orelse", "finalbody", "handlers"):
                inner = getattr(node, field, None)
                if inner:
                    yield from statements(inner)

    nodes = statements(tree.body) if top_level_only else ast.walk(tree)
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith(PKG + "."):
                    found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = PKG + ("." + node.module if node.module else "")
            else:
                base = node.module or ""
            if base == PKG or base.startswith(PKG + "."):
                if base != PKG:
                    found.add(base)
                for alias in node.names:
                    if _module_file(f"{base}.{alias.name}") is not None:
                        found.add(f"{base}.{alias.name}")
    return {name for name in found if _module_file(name) is not None}


def reload_order(entry: str = ENTRY) -> list[str]:
    """Every valdrada_omni module the host reaches from `entry` (imports anywhere in the source, lazy ones too), leaves
    first so a `from .x import y` always meets the new x; the package's own __init__ (which re-exports) goes last.
    Only modules that are loaded are listed; an unloaded one imports fresh on first use anyway."""
    reach: dict[str, set[str]] = {}
    queue = [entry]
    while queue:
        name = queue.pop()
        if name in reach:
            continue
        path = _module_file(name)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        reach[name] = {m for m in _package_imports(tree, top_level_only=False) if m not in EXCLUDE}
        queue.extend(reach[name])
    order: list[str] = []
    state: dict[str, int] = {}

    def visit(name: str) -> None:
        if state.get(name):
            return
        state[name] = 1
        path = _module_file(name)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for dep in sorted(_package_imports(tree, top_level_only=True)):
            if dep in reach:
                visit(dep)
        order.append(name)

    visit(entry)
    for name in sorted(reach):
        visit(name)
    order = [name for name in order if name in sys.modules]
    if PKG in sys.modules:
        order.append(PKG)
    return order


def exec_module(module, path: str | Path) -> None:
    """Run a module's source again in its own namespace (what importlib.reload does, minus the stale-.pyc risk: the repo is
    mounted read-only, so no new .pyc is written and an edit inside the same second would be missed). `__file__` stays
    the module's own, so a replacement source from an overlay still finds its neighbours' data files."""
    source = Path(path).read_text(encoding="utf-8")
    exec(compile(source, str(path), "exec", dont_inherit=True), module.__dict__)


# ---------------------------------------------------------------- layers
_SKIP_INFO = {"specifier", "typeName", "primChildren", "properties", "propertyChildren", "properties"}


def _fields_equal(a, b) -> bool:
    try:
        return a == b
    except Exception:                                    # noqa: BLE001 - an exotic value type: treat as changed
        return False

def _spec_same(a, b) -> bool:
    """Two property specs with the same fields and values (a missing spec is never the same)."""
    if a is None or b is None:
        return False
    try:
        keys = set(a.ListInfoKeys())
        return keys == set(b.ListInfoKeys()) and all(_fields_equal(a.GetInfo(k), b.GetInfo(k)) for k in keys)
    except Exception:                                    # noqa: BLE001 - not comparable: copy it
        return False


def restore_layer(layer, snap) -> dict:
    """Put `layer` back to the content of `snap` (an anonymous copy taken earlier) without replacing the whole layer: prim
    specs that are not in the snapshot are removed in one namespace edit, the ones that are get their fields and
    properties restored. A whole-layer content transfer would be a whole-stage change notice; this one only touches what
    was authored since."""
    from pxr import Sdf

    stats = {"prims_removed": 0, "props_removed": 0, "specs_copied": 0, "sublayers_restored": False}
    snap_paths = list(snap.subLayerPaths)
    extra = [p for p in layer.subLayerPaths if p not in snap_paths]
    drop = [p for p in extra if not any(p.endswith(keep) for keep in KEEP_SUBLAYERS)]
    if drop or any(p not in list(layer.subLayerPaths) for p in snap_paths):
        stats["sublayers_restored"] = True
        for path in drop:
            layer.subLayerPaths.remove(path)
        for path in snap_paths:
            if path not in list(layer.subLayerPaths):
                layer.subLayerPaths.append(path)
    removals: list = []

    def visit(path) -> None:
        cur, old = layer.GetPrimAtPath(path), snap.GetPrimAtPath(path)
        cur_keys, old_keys = set(cur.ListInfoKeys()), set(old.ListInfoKeys())
        for key in cur_keys - old_keys - _SKIP_INFO:
            cur.ClearInfo(key)
        for key in old_keys - _SKIP_INFO:
            if key not in cur_keys or not _fields_equal(cur.GetInfo(key), old.GetInfo(key)):
                cur.SetInfo(key, old.GetInfo(key))
        old_props = {p.name for p in old.properties}
        for prop in list(cur.properties):
            if prop.name not in old_props:
                cur.RemoveProperty(prop)
                stats["props_removed"] += 1
        for name in old_props:
            prop_path = path.AppendProperty(name)
            if _spec_same(layer.GetObjectAtPath(prop_path), snap.GetObjectAtPath(prop_path)):
                continue
            Sdf.CopySpec(snap, prop_path, layer, prop_path)
            stats["specs_copied"] += 1
        cur_names = [c.name for c in cur.nameChildren]
        old_names = {c.name for c in old.nameChildren}
        for name in cur_names:
            child = path.AppendChild(name)
            if name in old_names:
                visit(child)
            else:
                removals.append(child)
        for name in old_names - set(cur_names):
            child = path.AppendChild(name)
            Sdf.CopySpec(snap, child, layer, child)
            stats["specs_copied"] += 1

    root = Sdf.Path.absoluteRootPath
    old_roots = {p.name for p in snap.rootPrims}
    cur_roots = [p.name for p in layer.rootPrims]
    for name in cur_roots:
        if root.AppendChild(name).pathString in KIT_OWNED:
            continue
        if name in old_roots:
            visit(root.AppendChild(name))
        else:
            removals.append(root.AppendChild(name))
    for name in old_roots - set(cur_roots):
        if root.AppendChild(name).pathString in KIT_OWNED:
            continue
        child = root.AppendChild(name)
        Sdf.CopySpec(snap, child, layer, child)
        stats["specs_copied"] += 1
    if removals:
        edit = Sdf.BatchNamespaceEdit()
        for path in removals:
            edit.Add(Sdf.NamespaceEdit.Remove(path))
        if not layer.Apply(edit):                      # one bad path must not keep the rest: remove one by one
            for path in removals:
                one = Sdf.BatchNamespaceEdit()
                one.Add(Sdf.NamespaceEdit.Remove(path))
                layer.Apply(one)
        stats["prims_removed"] = len(removals)
    return stats


def spec_count(layer) -> int:
    from pxr import Sdf

    n = [0]

    def count(_path) -> None:
        n[0] += 1

    layer.Traverse(Sdf.Path.absoluteRootPath, count)
    return n[0]


# ---------------------------------------------------------------- carb settings
def flat_settings(cs, prefix: str) -> dict:
    """The carb settings tree under `prefix` as {full key: value} (leaves only)."""
    out: dict = {}

    def walk(key: str, value) -> None:
        if isinstance(value, dict):
            for name, inner in value.items():
                walk(f"{key}/{name}", inner)
        else:
            out[key] = value

    try:
        root = cs.get(prefix)
        if not isinstance(root, dict):
            return {}
        walk(prefix, root)
    except Exception:                                    # noqa: BLE001 - a settings tree that cannot be read is not restored
        return {}
    return out


def restore_settings(cs, snapshot: dict, prefix: str) -> dict:
    """Write back the keys whose value moved since `snapshot`, destroy the keys created since; returns the counts."""
    now = flat_settings(cs, prefix)
    changed = created = failed = 0
    for key, value in snapshot.items():
        if key in now and _fields_equal(now[key], value):
            continue
        try:
            cs.set(key, value)
            changed += 1
        except Exception:                                # noqa: BLE001 - a key Kit owns and refuses is reported, not fatal
            failed += 1
    for key in now:
        if key not in snapshot:
            try:
                cs.destroy_item(key)
                created += 1
            except Exception:                            # noqa: BLE001
                failed += 1
    return {"restored": changed, "destroyed": created, "failed": failed}


# ---------------------------------------------------------------- the detached stand-in
class _NoLink:
    connected = False


class _NoClient:
    """What the loop pumps while no core is attached (a failed reload): nothing arrives, Kit keeps idling."""

    link = _NoLink()

    def pump(self, max_messages: int = 64, timeout: float = 0.0) -> int:      # noqa: ARG002
        time.sleep(min(float(timeout or 0.0), 0.05))
        return 0

    def stop(self) -> int:
        return 0

    def format_stats(self) -> str:
        return "detached"


class _NoHost:
    loads = 0
    states = 0
    last_counts = None

    def attach_pending(self) -> bool:
        return False

    def rendered(self) -> None:
        pass


class _NoCapturer:
    first_capture_ms = None
    rt_subframes = 0

    def release_idle_tile_product(self, grace_s: float = 5.0) -> bool:         # noqa: ARG002
        return False


def _args_dict(args) -> dict:
    """The effective flags as plain JSON values (the comparison key of a sync request)."""
    return {k: v for k, v in sorted(vars(args).items()) if k not in ("host", "port", "dev_session")}


# ---------------------------------------------------------------- the session
class DevSession:
    """One per Kit process. kit_host calls: the constructor (before configure_rtx), `stage_opened`, `built`, `poll` in the
    main loop (returns the new parts after a reload or attach, else None) and `close`."""

    # Defaults of the attributes a newer controller adds: `reload --controller` swaps the class of a session that was cold-started
    # by an older one, whose instance does not have them (they are rebound, never mutated, so sharing the defaults is safe).
    health: dict = {"degraded": False, "reason": None, "reasons": [], "after": "start", "at": None, "probe": None,
                    "cold_median": None, "sim_prims": None, "sim_prims_cold": None}
    cold_probe: dict | None = None                  # the probe frame of the cold start: what later probes are compared with
    baseline_flags: dict = {}

    def __init__(self, ctl_dir: str | Path, args, simulation_app, *, log=print):
        import carb.settings

        self.dir = Path(ctl_dir)
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        check_ctl_dir(self.dir)
        self.log = lambda msg: log(f"dev        : {msg}")
        self.app = simulation_app
        self.cs = carb.settings.get_settings()
        self.start_args = copy.copy(args)
        self.args = args
        self.state = "starting"
        self.pid = os.getpid()
        self.t_start = time.time()
        self.cold_start_s: float | None = None
        self.stage = None
        self.parts = None
        self.snapshots: dict = {}                       # name -> (layer, anonymous copy)
        self.rtx_open: dict = {}
        self.aa_pristine = {key: self.cs.get(key) for key in AA_KEYS}
        self.dirty_open: set[str] = set()
        self.baseline: dict | None = None
        self.env_applied: dict[str, str | None] = {}
        self.host_module: str | None = None
        self.overlay: dict = {}
        self.signature: dict = {}
        self.code_stamp: dict = {}
        self.reloads = 0
        self.attaches = 0
        self.last_reload: dict | None = None
        self.last_error: str | None = None
        self.closure: list[str] = []
        self.generation = 0                             # bumped whenever the loop's client/host objects are replaced
        self._deferred = None
        self._baseline_due = False
        self._last_publish = 0.0
        self._clean_old_files()
        self.publish(force=True)

    # ---------------------------------------------------------------- kit_host hooks
    def stage_opened(self, stage) -> None:
        """The stage exactly as a cold start has it before the host writes anything: the state a reload returns to."""
        from pxr import Sdf

        self.stage = stage
        for name, layer in (("root", stage.GetRootLayer()), ("session", stage.GetSessionLayer())):
            snap = Sdf.Layer.CreateAnonymous(f".{name}.usda")
            snap.TransferContent(layer)
            self.snapshots[name] = (layer, snap)
        self.rtx_open = flat_settings(self.cs, RTX_PREFIX)
        self.dirty_open = {layer.identifier for layer in Sdf.Layer.GetLoadedLayers() if layer.dirty}
        self.log(f"snapshot: root layer {spec_count(self.snapshots['root'][0])} specs, session layer "
                 f"{spec_count(self.snapshots['session'][0])} specs, {len(self.rtx_open)} /rtx settings")

    def built(self, parts, cold_start_s: float) -> None:
        self.parts = parts
        self.args = parts.args
        self.cold_start_s = float(cold_start_s)
        self.signature = self._signature(parts.args, {}, None, {})
        self.closure = reload_order()
        self.code_stamp = self._stamp()
        self._baseline_due = True                       # taken by the first poll: the loop starts the link thread first
        self.state = "baselining"                       # `ready` (or `degraded`) once the first poll has probed the cold start
        self.log(f"ready after {cold_start_s:.1f} s; control dir {self.dir}")
        self.publish(force=True)

    def close(self) -> None:
        self.state = "stopped"
        self.publish(force=True)

    def poll(self):
        """Serve one request if there is one (blocks for its duration); else keep the heartbeat. Returns the new parts when
        the renderer's client was replaced (reload, attach, or a failed reload's detached stand-in), else None."""
        if self._baseline_due:
            self._baseline_due = False
            self.baseline = self.census()
            self.baseline_flags = {k: getattr(self.args, k, None) for k in CENSUS_FLAGS}
            self.log(f"baseline census: {self.baseline.get('prims')} instances {self.baseline.get('instances')} "
                     f"threads {self.baseline.get('threads')} gpu {self.baseline.get('gpu_used_mib')} MiB")
            self._assess(self.parts, "cold", prims=self.baseline.get("prims"))
            self.state = self._idle_state()
            self.publish(force=True)
        if self._deferred is not None:
            self._finish_deferred()               # the loop has dropped its references to the old host by now
        request = self.dir / REQUEST
        if not request.exists():
            if time.monotonic() - self._last_publish >= HEARTBEAT_S:
                self.publish()
            return None
        taken = self.dir / TAKEN
        try:
            os.replace(request, taken)
            if stat.S_ISLNK(os.lstat(taken).st_mode):
                raise ValueError("the request is a symlink")
            req = json.loads(taken.read_text(encoding="utf-8"))
            rid = req.get("id")
            if not isinstance(rid, str) or not REQUEST_ID.fullmatch(rid):
                raise ValueError(f"bad request id {rid!r} (want 12 hex digits)")
        except (OSError, ValueError) as exc:
            self.log(f"unreadable request ({exc!r}); dropped")
            taken.unlink(missing_ok=True)
            return None
        op = str(req.get("op") or "")
        generation = self.generation
        t0 = time.perf_counter()
        self.state = f"busy:{op}"
        self.publish(force=True)
        try:
            handler = {"reload": self.do_reload, "attach": self.do_attach, "census": self.do_census,
                       "controller": self.do_controller, "ping": lambda r: {"ok": True}}.get(op)
            if handler is None:
                raise Refused(f"unknown op {op!r}")
            response = handler(req)
            response.setdefault("ok", True)
        except Refused as exc:
            self.last_error = f"{op} refused: {exc}"
            self.log(self.last_error)
            response = {"ok": False, "refused": True, "error": str(exc)}
        except Exception as exc:                          # noqa: BLE001 - reported to the CLI; the host stays up
            trace = traceback.format_exc()
            self.last_error = f"{op} failed: {exc!r}"
            self.log(f"{self.last_error}\n{trace}")
            response = {"ok": False, "refused": False, "error": repr(exc), "traceback": trace}
        else:
            self.last_error = None
        response["op"] = op
        if response.pop("_defer", False):
            self._deferred = (rid, response, t0)      # answered by the next poll, after the census
        else:
            self._respond(rid, response, t0)
        return self.parts if self.generation != generation else None

    def _respond(self, rid: str, response: dict, t0: float) -> None:
        self.state = self._idle_state()
        response["state"] = self.state
        response["health"] = self.health
        response["wall_s"] = round(time.perf_counter() - t0, 3)
        write_json(self.dir / response_name(rid), response)
        (self.dir / TAKEN).unlink(missing_ok=True)
        self.publish(force=True)

    def _finish_deferred(self) -> None:
        """A reload's census, taken one loop iteration after the swap: the main loop no longer holds the old host."""
        rid, response, t0 = self._deferred
        self._deferred = None
        try:
            t = time.perf_counter()
            after = self.census()
            timings = response["timings"]
            timings["census_after_ms"] = round((time.perf_counter() - t) * 1000.0)
            timings["total_ms"] = round((time.perf_counter() - response.pop("_t_all")) * 1000.0)
            diff = self._census_diff(self.baseline, after)
            response.update(census_after=after, census_diff_vs_cold=diff)
            self.last_reload = {"at": time.time(), "timings": timings, "modules": len(response["modules"]),
                                "warnings": response["warnings"], "census_diff_vs_cold": diff}
            self.log(f"reload: done, reload {timings['reload_ms'] / 1000.0:.1f} s (+ census "
                     f"{(timings['census_before_ms'] + timings['census_after_ms']) / 1000.0:.1f} s); "
                     f"census vs cold start: {diff or 'identical'}")
        except Exception as exc:                          # noqa: BLE001 - the reload itself succeeded
            response["warnings"].append(f"census after the reload failed: {exc!r}")
        if self.last_reload is not None:
            self.last_reload["health"] = self.health["reason"] or "ok"
        self._respond(rid, response, t0)

    def _detached(self) -> bool:
        return type(getattr(self.parts, "client", None)).__name__ == "_NoClient"     # by name: survives a controller reload

    # ---------------------------------------------------------------- health guard
    def _idle_state(self) -> str:
        if self._detached():
            return "detached"
        return DEGRADED if self.health["degraded"] else "ready"

    def prim_counts(self) -> dict:
        """Prim count under each runtime root of the stage (what the host created)."""
        out: dict = {}
        if self.stage is not None:
            from pxr import Usd

            for root in CENSUS_ROOTS:
                prim = self.stage.GetPrimAtPath(root)
                out[root] = sum(1 for _ in Usd.PrimRange(prim, Usd.PrimAllPrimsPredicate)) if prim else 0
        return out

    @staticmethod
    def _probe_judged(parts) -> bool:
        """A black frame says the renderer is broken only for the day preset with the night factor off (the night presets are
        dark by design) and a stage that has a scene."""
        if getattr(parts.args, "no_scene", False):
            return False
        applier = getattr(parts, "applier", None)
        if applier is None:
            return True
        return applier.preset in (None, "day") and float(applier.night or 0.0) < 0.1

    def _render_probe(self, parts) -> dict:
        """One raster RGB frame from the scene camera's pose at the capture product's size (the product is made when none is
        open); the next capture sets its own camera, so nothing needs restoring. Returns its luma statistics."""
        cap = parts.capturer
        if cap.rp is None:
            cap._ensure_product(parts.args.width, parts.args.height)
        cap.pose_from_scene_camera()
        for attr in (cap.camera.GetHorizontalApertureOffsetAttr(), cap.camera.GetVerticalApertureOffsetAttr()):
            if attr.Get():                                # a tiled capture's window offset; unauthored reads 0: no new spec
                attr.Set(0.0)
        cap._step()
        rgb = cap._read(["rgb"])["rgb"]
        median, mean = luma_median(rgb)
        return {"median": round(median, 2), "mean": round(mean, 2), "width": cap.width, "height": cap.height}

    def run_probe(self, parts) -> dict:
        """The probe frame of the live host; a failure is a result (`error`), never an exception."""
        t0 = time.perf_counter()
        try:
            probe = self._render_probe(parts)
        except Exception as exc:                          # noqa: BLE001 - reported in the health, which then degrades
            probe = {"error": f"{type(exc).__name__}: {exc}"}
        probe["judged"] = self._probe_judged(parts)
        probe["ms"] = round((time.perf_counter() - t0) * 1000.0)
        return probe

    def _set_health(self, reasons: list[str], after: str, probe: dict | None = None, prims: dict | None = None) -> dict:
        base = (self.baseline or {}).get("prims") or {}
        cold = (self.cold_probe or {}).get("median")
        if probe is not None and cold and probe.get("median") is not None:
            probe["vs_cold"] = round(probe["median"] / cold, 3)
        self.health = {"degraded": bool(reasons), "reason": "; ".join(reasons) or None, "reasons": reasons, "after": after,
                       "at": time.time(), "probe": probe, "cold_median": cold,
                       "sim_prims": (prims or {}).get("/Sim"), "sim_prims_cold": base.get("/Sim", (prims or {}).get("/Sim"))}
        shown = {k: probe.get(k) for k in ("median", "vs_cold", "judged", "error") if probe and probe.get(k) is not None}
        self.log(f"health after {after}: " + ("DEGRADED: " + self.health["reason"] if reasons else "ok")
                 + f"; probe {shown}, /Sim prims {self.health['sim_prims']} (cold {self.health['sim_prims_cold']})")
        return self.health

    def _assess(self, parts, after: str, prims: dict | None = None) -> dict:
        """Render the probe frame and compare the prim census with the cold start's; the session is `degraded` when the frame
        is black in the day preset (or could not be rendered) or a runtime root's prim count left the cold start's. A reload
        and the cold start judge from scratch; an attach never clears what an earlier reload found."""
        probe = self.run_probe(parts)
        prims = prims or self.prim_counts()
        reasons = probe_problems(probe)
        if after != "cold":
            moved = any(getattr(parts.args, k, None) != self.baseline_flags.get(k) for k in CENSUS_FLAGS)
            reasons += census_problems((self.baseline or {}).get("prims"), prims,
                                       CENSUS_ROOTS if after == "reload" else ATTACH_ROOTS, growth_only=moved)
        elif probe.get("median") is not None:
            self.cold_probe = probe
        if after == "attach" and self.health["degraded"]:
            reasons = [r for r in self.health["reasons"] if r not in reasons] + reasons
        return self._set_health(reasons, after, probe, prims)

    def do_controller(self, req) -> dict:
        """Run this module's own source again and adopt the new DevSession class (state kept): how this file is developed
        without restarting Kit. The classes of the detached stand-ins are replaced too, so a session that is detached right
        now should be reloaded (`reload`) afterwards."""
        path = req.get("source") or __file__
        if req.get("source") and not inside(path, self.dir / OVERLAY_DIR):
            raise Refused(f"controller source {path} is not under {self.dir / OVERLAY_DIR} (the overlay snapshots)")
        compile(Path(path).read_text(encoding="utf-8"), str(path), "exec", dont_inherit=True)
        module = sys.modules[__name__]
        exec_module(module, path)
        self.__class__ = module.DevSession
        self.log(f"controller reloaded from {path}")
        return {"action": "controller reloaded", "source": str(path)}

    # ---------------------------------------------------------------- ops
    def do_census(self, req) -> dict:
        out = {"census": self.census(deep=bool(req.get("deep"))), "baseline": self.baseline}
        if req.get("refs"):
            out["referrers"] = self._referrers()
        return out

    def _referrers(self) -> dict:
        """For each class with more live instances than a cold start has: what holds the extra ones (type, frame function)."""
        gc.collect()
        out = {}
        for name in ("Capturer", "Host", "VehiclePool"):
            found = [o for o in gc.get_objects() if type(o).__name__ == name and str(getattr(type(o), "__module__", "")).startswith(PKG)]
            rows = []
            for obj in found:
                held = []
                for ref in gc.get_referrers(obj):
                    if ref is found:
                        continue
                    if isinstance(ref, types.FrameType):
                        held.append(f"frame {ref.f_code.co_filename.rsplit('/', 1)[-1]}:{ref.f_code.co_name}")
                    elif isinstance(ref, dict):
                        owners = [type(o).__name__ for o in gc.get_referrers(ref) if not isinstance(o, (list, dict))][:2]
                        held.append(f"dict(keys {sorted(map(str, ref))[:5]}) of {owners}")
                    else:
                        held.append(type(ref).__name__)
                rows.append(held[:8])
            out[name] = rows
        return out

    def do_attach(self, req) -> dict:
        """Point the renderer at another core: no code reload, no stage change. With `ensure` the request's flags are compared
        with the live ones (and the code's freshness): when anything differs the answer is a full reload instead."""
        if req.get("ensure"):
            plan = self._plan(req)
            why = self._differs(plan)
            if why:
                self.log(f"attach --ensure: {why}: reloading")
                response = self.do_reload(req, plan=plan)
                response["action"] = f"reload ({why})"
                return response
        self._check_idle()
        if self._detached():
            raise Refused("the renderer is detached after a failed reload: run `kit_session.py reload`")
        port = req.get("port")
        if port is None:
            raise Refused("attach needs a port")
        host = str(req.get("host") or self.args.host)
        t0 = time.perf_counter()
        kh = sys.modules[ENTRY]
        parts = self.parts
        parts.client.stop()
        self.generation += 1
        released = self._release_actors(parts)
        self._assess(parts, "attach")                       # a frame with the old core's actors gone, before the memory reset
        reset = self._reset_capture_memory(parts)
        args = copy.copy(parts.args)
        args.host, args.port = host, int(port)
        parts.args = args
        parts.host, parts.client = kh.connect_core(args, parts)
        parts.client.link.start()
        self.args = args
        self.attaches += 1
        self.log(f"attached to {host}:{port} in {(time.perf_counter() - t0) * 1000.0:.0f} ms; released {released}; {reset}")
        return {"action": "attach", "host": host, "port": int(port), "released": released,
                "attach_ms": round((time.perf_counter() - t0) * 1000.0, 1)}

    def do_reload(self, req, plan: dict | None = None) -> dict:
        plan = plan or self._plan(req)
        self._check_idle()
        timings: dict = {}
        warnings: list[str] = []
        t_all = time.perf_counter()
        before = self.census()
        timings["census_before_ms"] = round((time.perf_counter() - t_all) * 1000.0)
        self.state = "reloading"
        self.publish(force=True)
        self.log(f"reload: start (flags {plan['argv'] or 'default'}, env {sorted(plan['env']) or 'none'}, "
                 f"host module {plan['host_module'] or 'kit_host'}, overlay {sorted(plan['overlay']) or 'none'})")

        t_work = time.perf_counter()
        holder = [self.parts]
        self.parts = self._detached_parts()                  # from here on the old host is gone, whatever happens
        self.generation += 1
        self._teardown(holder, warnings)
        timings["teardown_ms"] = round((time.perf_counter() - t_work) * 1000.0)

        t = time.perf_counter()
        try:
            carried = dict(getattr(sys.modules[ENTRY], "_KIT_ORIGINAL", {}))
            self._apply_env(plan["env"])
            order = self._reload_modules(plan["overlay"], plan["host_module"])
            kh = sys.modules[ENTRY]
            kh._KIT_ORIGINAL.update(carried)                # Kit's own RTX values, read once before the first quality write
            timings["modules_ms"] = round((time.perf_counter() - t) * 1000.0)

            t = time.perf_counter()
            args = self._resolve(kh.parse_args, plan)         # the new code's own parser is the authority
            for key, value in self.aa_pristine.items():       # configure_rtx writes --aa next; start from Kit's own AA keys
                if value is not None and self.cs.get(key) != value:
                    self.cs.set(key, value)
            cs, aa_op = kh.configure_rtx(args)
            self._put_back_open_keys()
            parts = kh.build_host(args, self.app, self.stage, cs, aa_op)
            self._assess(parts, "reload")                     # before the link starts: a core's hello fills /Sim with the walker
            parts.client.link.start()                         # prototypes (30k prims), which a cold start's census precedes
            timings["build_ms"] = round((time.perf_counter() - t) * 1000.0)
        except BaseException:
            self.log("reload failed: removing what the half-built host created; the renderer stays detached")
            self._teardown([], warnings)
            raise

        self.parts = parts
        self.generation += 1
        self.args = args
        self.host_module = plan["host_module"]
        self.overlay = dict(plan["overlay"])
        self.signature = self._signature(args, plan["env"], plan["host_module"], plan["overlay"])
        self.closure = reload_order()
        self.code_stamp = self._stamp(plan["overlay"])
        self.reloads += 1
        timings["reload_ms"] = round((time.perf_counter() - t_work) * 1000.0)
        return {"action": "reload", "timings": timings, "modules": order, "warnings": warnings, "census_before": before,
                "flags": plan["argv"], "_defer": True, "_t_all": t_all}

    # ---------------------------------------------------------------- planning (nothing changes here)
    def _check_idle(self) -> None:
        client = getattr(self.parts, "client", None)
        link = getattr(client, "link", None)
        if link is None or type(client).__name__ == "_NoClient":
            return
        pending = getattr(link, "_pending", None)
        queued = [m for m in list(getattr(getattr(link, "_inbox", None), "queue", ()))
                  if isinstance(getattr(m, "json", None), dict) and m.json.get("event") == "render.capture"]
        if pending or queued:
            raise Refused(f"a capture is in flight ({len(pending or ())} waiting for an answer, {len(queued)} queued): "
                          "let the check finish or stop its core, then retry")

    def _plan(self, req) -> dict:
        """Validate a reload/attach request against the live session; raises Refused with the reason. The flags are parsed by
        the running code's parser, or by the edited source's (a flag the edit adds); sources must compile."""
        argv = [str(a) for a in (req.get("argv") or [])]
        env = check_env({str(k): str(v) for k, v in (req.get("env") or {}).items()})
        overlay = {str(k): str(v) for k, v in (req.get("overlay") or {}).items()}
        for name, path in overlay.items():
            if not inside(path, self.dir / OVERLAY_DIR):
                raise Refused(f"overlay {name}: {path} is not under {self.dir / OVERLAY_DIR} (kit_session snapshots overlays there)")
        host_module = req.get("host_module") or None
        plan = {"argv": argv, "env": env, "overlay": overlay, "host_module": host_module,
                "host": str(req.get("host") or self.args.host), "port": int(req.get("port") or self.args.port)}
        for name, path in [*self._sources(overlay, host_module), *((f"overlay {k}", v) for k, v in overlay.items())]:
            try:
                compile(Path(path).read_text(encoding="utf-8"), str(path), "exec", dont_inherit=True)
            except (SyntaxError, OSError, ValueError) as exc:
                raise Refused(f"{name}: {path} does not compile: {exc}") from exc
        for name, path in overlay.items():
            if _module_file(f"{PKG}.{name}") is None:
                raise Refused(f"overlay module {name!r} is not a valdrada_omni module")
        parse = sys.modules[ENTRY].parse_args
        try:
            args = self._resolve(parse, plan)
        except Refused as exc:
            if "needs restart" in str(exc):
                raise
            probe = types.ModuleType(f"{PKG}._kit_host_probe")      # the edited kit_host may add flags the old parser lacks
            probe.__dict__.update(sys.modules[ENTRY].__dict__)
            try:
                exec_module(probe, overlay.get("kit_host") or _module_file(ENTRY))
                args = self._resolve(probe.parse_args, plan)
            except Refused:
                raise
            except Exception:                              # noqa: BLE001 - the original error is the useful one
                raise exc from None
        plan["args"] = args
        return plan

    def _sources(self, overlay: dict, host_module: str | None):
        """(module, source path) of everything a reload executes: the closure (overlay files replace their module's)."""
        for name in reload_order():
            short = name[len(PKG) + 1:] if name != PKG else "__init__"
            path = overlay.get(short) or _module_file(name)
            if path is not None:
                yield name, path
        if host_module:
            path = _module_file(host_module)
            if path is None:
                raise Refused(f"host module {host_module!r} is not a valdrada_omni module")
            yield host_module, path

    def _resolve(self, parse, plan: dict):
        """The effective flags: the request's argv parsed like a cold start; restart-only options the request leaves at their
        default keep the session's own values, an explicit different value is 'needs restart'."""
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
                fresh = parse(list(plan["argv"]))
                default = parse([])
        except SystemExit:
            raise Refused(f"the flags {plan['argv']} are not accepted: {err.getvalue().strip().splitlines()[-1:]}") from None
        kh = sys.modules[ENTRY]
        for key in RESTART_KEYS:
            if getattr(fresh, key, None) == getattr(default, key, None):
                setattr(fresh, key, getattr(self.start_args, key, None))
        needs = [f"--{k.replace('_', '-')} {getattr(fresh, k)!r} (session started with {getattr(self.start_args, k, None)!r})"
                 for k in RESTART_KEYS if getattr(fresh, k, None) != getattr(self.start_args, k, None)]
        if needs:
            raise Refused("needs restart (these apply only when SimulationApp starts or the stage opens): " + "; ".join(needs)
                          + " -- `kit_session.py stop`, then `start` with them")
        fresh.host, fresh.port, fresh.dev_session = plan["host"], plan["port"], str(self.dir)
        kh.normalize_args(fresh)
        return fresh

    @staticmethod
    def _signature(args, env: dict, host_module, overlay: dict) -> dict:
        return {"args": _args_dict(args), "env": dict(sorted(env.items())), "host_module": host_module,
                "overlay": {k: v for k, v in sorted(overlay.items())}}

    def _put_back_open_keys(self) -> None:
        """`configure_rtx` (`apply_quality`, tier `high`) deletes the /rtx keys whose value *before the stage opened* was unset:
        AO min/max samples, GI bounces and fetch samples, reflection bounces and samples per pixel. At a cold start that runs
        before the renderer exists, which then creates the keys with its defaults (9 / 3, 2 / 1, 1 / 1); on a reload the
        teardown has just put those defaults back and the same call deleted them again. Measured (2026-12-11): the first reload
        still renders with the keys gone, from the second on the raster frame is black (only the emissive lens materials show,
        EV pinned +3; the path tracer is fine), and writing the six values back restores it at once. A reload must leave /rtx
        the way a cold start has it, so the keys the stage-open snapshot has and the tier deleted are written back before the
        host builds."""
        gone = {k: v for k, v in self.rtx_open.items() if k not in flat_settings(self.cs, RTX_PREFIX)}
        for key, value in gone.items():
            self.cs.set(key, value)
        if gone:
            self.log(f"reload: put back {len(gone)} /rtx keys the quality tier deleted (their stage-open values): {sorted(gone)}")

    def _stamp(self, overlay: dict | None = None) -> dict:
        out = {}
        for name in self.closure:
            short = name[len(PKG) + 1:] if name != PKG else "__init__"
            path = (overlay or {}).get(short) or _module_file(name)
            try:
                st = Path(path).stat()
                out[short] = [st.st_mtime_ns, st.st_size]
            except OSError:
                out[short] = None
        if self.host_module:
            path = _module_file(self.host_module)
            if path is not None:
                st = path.stat()
                out[self.host_module] = [st.st_mtime_ns, st.st_size]
        return out

    def stale_modules(self) -> list[str]:
        """Modules whose source changed since the last reload (the running code is older than the files)."""
        now = self._stamp(self.overlay)
        return sorted(name for name in set(now) | set(self.code_stamp) if now.get(name) != self.code_stamp.get(name))

    def _differs(self, plan: dict) -> str | None:
        want = self._signature(plan["args"], plan["env"], plan["host_module"], plan["overlay"])
        for key in ("args", "env", "host_module", "overlay"):
            if want[key] != self.signature.get(key):
                if key == "args":
                    a, b = want["args"], self.signature.get("args") or {}
                    moved = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
                    return f"flags differ ({', '.join(moved)})"
                return f"{key} differs"
        stale = self.stale_modules()
        if stale:
            return f"code changed since the last reload ({', '.join(stale[:6])})"
        if self._detached():
            return "detached after a failed reload"
        return None

    # ---------------------------------------------------------------- teardown
    def _detached_parts(self):
        return SimpleNamespace(args=self.args, client=_NoClient(), host=_NoHost(), writer=None, walkers=None,
                               capturer=_NoCapturer(), stage=self.stage)

    def _updates(self, n: int) -> None:
        for _ in range(n):
            self.app.update()

    def _teardown(self, holder: list, warnings: list[str]) -> None:
        """Everything the old host created, undone. Every step runs even if an earlier one failed; failures are warnings.
        `holder` carries the old parts and is emptied here, so nothing but the garbage collector keeps the old host."""
        def step(name: str, fn):
            t = time.perf_counter()
            try:
                result = fn()
            except Exception as exc:                      # noqa: BLE001
                warnings.append(f"teardown {name}: {exc!r}")
                self.log(f"teardown {name} failed: {exc!r}")
                return None
            self.log(f"teardown {name}: {(time.perf_counter() - t) * 1000.0:.0f} ms" + (f" {result}" if result else ""))
            return result

        old = holder.pop() if holder else None
        client = getattr(old, "client", None)
        if client is not None:
            step("detach from the core", client.stop)
        adapter = getattr(old, "stream_adapter", None)      # --stream: the old host's tiles leave with it
        if adapter is not None:
            step("unload tiles", lambda: f"{adapter.unload_all()} payloads")
        if old is not None and isinstance(old, SimpleNamespace):
            old.__dict__.clear()                          # the namespace is the old host's front door: nothing may reach it by it
        del old, client
        step("render products", self._destroy_products)
        step("flush 1", lambda: self._updates(2))
        for name in ("session", "root"):
            layer, snap = self.snapshots[name]
            step(f"{name} layer", lambda layer=layer, snap=snap: restore_layer(layer, snap))
        step("dirty layers", self._reload_dirty_layers)
        step("carb /rtx", lambda: restore_settings(self.cs, self.rtx_open, RTX_PREFIX))
        step("undo stack", self._clear_undo)
        step("release python objects", self._drop_objects)
        step("flush 2", lambda: self._updates(3))

    def _destroy_products(self):
        n = 0
        for cap in self._instances(("Capturer",)):
            if getattr(cap, "rp", None) is not None:
                cap._destroy_product()
                n += 1
        return f"{n} destroyed" if n else None

    def _reload_dirty_layers(self):
        from pxr import Sdf

        keep = {layer.identifier for layer, _snap in self.snapshots.values()} | self.dirty_open
        done = []
        for layer in Sdf.Layer.GetLoadedLayers():
            if layer.dirty and not layer.anonymous and layer.identifier not in keep:
                layer.Reload(True)
                done.append(Path(layer.identifier).name)
        return f"reloaded {done}" if done else None

    @staticmethod
    def _clear_undo():
        try:
            import omni.kit.undo
            omni.kit.undo.clear_stack()
        except Exception:                                 # noqa: BLE001 - no undo extension: nothing to clear
            pass

    def _drop_objects(self):
        cleared = self._clear_finished_frames()
        gc.collect()
        left = {name: n for name, n in self._instance_counts().items() if n}
        return (f"cleared {cleared} finished frames; " if cleared else "") + (f"live instances after gc: {left}" if left else "")

    def _clear_finished_frames(self) -> int:
        """Frames of the host's own code that are finished but still alive keep their locals (the whole old host): Kit stores the
        traceback of an exception a callback raised during a build (omni.kit.property.usd's scroll_y_max one), and that
        traceback's frames include build_host's. Executing frames refuse `clear()`; those are the live stack and stay."""
        n = 0
        mine = str(PKG_DIR / "dev_session.py")
        for obj in gc.get_objects():
            if not isinstance(obj, types.FrameType):
                continue
            name = str(obj.f_code.co_filename)
            if name == mine or not (f"/{PKG}/" in name or name.startswith(str(self.dir))):
                continue
            try:
                obj.clear()
                n += 1
            except RuntimeError:                          # still executing: the main loop, this request
                pass
        return n

    @staticmethod
    def _instances(names):
        return [o for o in gc.get_objects() if type(o).__name__ in names and str(getattr(type(o), "__module__", "")).startswith(PKG)]

    def _instance_counts(self) -> dict:
        counts = {name: 0 for name in CENSUS_CLASSES}
        for obj in gc.get_objects():
            tname = type(obj).__name__
            if tname in counts and str(getattr(type(obj), "__module__", "")).startswith(PKG):
                counts[tname] += 1
        return counts

    def _apply_env(self, env: dict) -> None:
        for key, old in self.env_applied.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        self.env_applied = {}
        for key, value in env.items():
            self.env_applied[key] = os.environ.get(key)
            os.environ[key] = value

    def _reload_modules(self, overlay: dict, host_module: str | None) -> list[str]:
        order = reload_order()
        for name in order:
            short = name[len(PKG) + 1:] if name != PKG else "__init__"
            exec_module(sys.modules[name], overlay.get(short) or _module_file(name))
        if host_module:
            import importlib

            mod = sys.modules.get(host_module)
            if mod is None:
                importlib.import_module(host_module)       # first import runs its patches against the fresh modules
            else:
                exec_module(mod, overlay.get(host_module[len(PKG) + 1:]) or _module_file(host_module))
            order.append(host_module)
        return order

    # ---------------------------------------------------------------- attach helpers
    @staticmethod
    def _release_actors(parts) -> dict:
        """Hand every drawn actor back to the pools, as the old core's removes would; the next core's adds start from nothing."""
        released = {}
        pool, walkers = parts.pool, parts.walkers
        if pool is not None:
            ids = list(getattr(pool, "_by_actor", ()))
            for rid in ids:
                pool._remove(rid)
            trains = getattr(pool, "trains", None)
            cars = list(getattr(trains, "_by_car", ())) if trains is not None else []
            for car in cars:
                trains._release(car)
            if getattr(pool, "writer", None) is not None and hasattr(pool.writer, "flush"):
                pool.writer.flush()
            pool._active_dirty = True
            released.update(vehicles=len(ids), trains=len(cars))
            if pool.active_count:
                raise RuntimeError(f"{pool.active_count} vehicles are still drawn after the release: use `reload`")
        if walkers is not None:
            ids = list(getattr(walkers, "_by_actor", ()))
            for rid in ids:
                walkers._remove(rid)
            released["walkers"] = len(ids)
            if walkers.active_count:
                raise RuntimeError(f"{walkers.active_count} walkers are still drawn after the release: use `reload`")
        for writer in (parts.writer, getattr(walkers, "writer", None)):
            sync = getattr(writer, "sync", None)
            if sync is not None:
                sync()
        if parts.props is not None or parts.parked is not None:
            from pxr import Usd

            stage = parts.capturer.stage
            with Usd.EditContext(stage, stage.GetSessionLayer()):
                if parts.props is not None:
                    released["props"] = parts.props.active_count
                    parts.props.clear()
                if parts.parked is not None:
                    released["parked"] = parts.parked.count
                    parts.parked.clear()
        return released

    @staticmethod
    def _reset_capture_memory(parts) -> str:
        """What the capturer remembers about the last core's cameras: the cut test's poses, each group's metered exposure."""
        cap = parts.capturer
        cap._last_pose.clear()
        cap._prev_depth = None
        groups = getattr(getattr(cap, "exposure", None), "groups", None)
        n = len(groups) if groups is not None else 0
        if groups is not None:
            groups.clear()
        return f"capture memory reset ({n} exposure groups)"

    # ---------------------------------------------------------------- census and status
    def census(self, deep: bool = False) -> dict:
        """The leak evidence: runtime prim counts, spec counts, render products, layers, objects, memory."""
        out: dict = {}
        stage = self.stage
        if stage is not None:
            prims = self.prim_counts()
            out["prims"] = prims
            render = stage.GetPrimAtPath("/Render")
            out["render_children"] = sorted(c.GetName() for c in render.GetAllChildren()) if render else []
            out["specs"] = {name: spec_count(layer) for name, (layer, _snap) in self.snapshots.items()}
            from pxr import Sdf

            layers = Sdf.Layer.GetLoadedLayers()
            out["sdf_layers"] = len(layers)
            out["dirty_layers"] = sorted(Path(layer.identifier).name for layer in layers
                                         if layer.dirty and not layer.anonymous)
            if deep:
                out["stage_prims_total"] = sum(1 for _ in stage.TraverseAll())
        gc.collect()
        out["instances"] = {k: v for k, v in self._instance_counts().items() if v}
        out["threads"] = threading.active_count()
        out["rss_mib"] = self._rss_mib()
        out["gpu_used_mib"] = self._gpu_used_mib()
        try:
            import omni.graph.core as og
            out["og_graphs"] = len(og.get_all_graphs())
        except Exception:                                 # noqa: BLE001 - no OmniGraph: not part of the census
            pass
        out["rtx_settings"] = len(flat_settings(self.cs, RTX_PREFIX))
        return out

    @staticmethod
    def _census_diff(base: dict | None, now: dict) -> dict:
        """Keys where the census differs from the cold-start baseline (memory numbers are reported, not compared)."""
        if not base:
            return {}
        diff = {}
        for key in ("prims", "render_children", "specs", "sdf_layers", "dirty_layers", "instances", "og_graphs",
                    "rtx_settings", "threads"):
            if base.get(key) != now.get(key):
                diff[key] = {"cold": base.get(key), "now": now.get(key)}
        return diff

    @staticmethod
    def _rss_mib() -> float | None:
        try:
            for line in Path("/proc/self/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
        except (OSError, ValueError):
            pass
        return None

    def _gpu_used_mib(self) -> float | None:
        index = self.start_args.gpu if self.start_args.gpu is not None else 0
        try:
            run = subprocess.run(["nvidia-smi", f"--id={index}", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10)
            return float(run.stdout.strip().splitlines()[0])
        except Exception:                                 # noqa: BLE001 - no nvidia-smi: not reported
            return None

    def publish(self, force: bool = False) -> None:
        self._last_publish = time.monotonic()
        parts = self.parts
        client = getattr(parts, "client", None)
        link = getattr(client, "link", None)
        status = {
            "state": self.state, "pid": self.pid, "started_at": self.t_start, "heartbeat": time.time(),
            "cold_start_s": self.cold_start_s, "reloads": self.reloads, "attaches": self.attaches,
            "core": {"host": getattr(self.args, "host", None), "port": getattr(self.args, "port", None),
                     "connected": bool(getattr(link, "connected", False)),
                     "stats": client.format_stats() if client is not None and not force else None},
            "flags": _args_dict(self.args), "env": dict(self.env_applied), "host_module": self.host_module,
            "overlay": self.overlay, "last_error": self.last_error, "last_reload": self.last_reload,
            "health": self.health, "restart_only": list(RESTART_KEYS),
        }
        try:
            status["stale_modules"] = self.stale_modules() if self.code_stamp else []
        except Exception as exc:                          # noqa: BLE001 - a file mid-write must not stop the heartbeat
            status["stale_modules"] = [f"unreadable: {exc!r}"]
        write_json(self.dir / STATUS, status)

    def _clean_old_files(self) -> None:
        for path in self.dir.glob("response.*.json"):
            path.unlink(missing_ok=True)
        for name in (REQUEST, TAKEN):
            (self.dir / name).unlink(missing_ok=True)
