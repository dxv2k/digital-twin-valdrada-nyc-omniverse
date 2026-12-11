"""The one mechanism every check honours to run against the persistent dev renderer (`kit_session.py`) instead of starting a
Kit container of its own.

A check that starts its renderer with a container function (`check_m1._start_renderer`, `check_m3._start_renderer`,
`check_actors_parity.start_renderer`) adds, after its imports:

    from valdrada_omni import kit_dev  # noqa: E402
    kit_dev.install(globals())         # VALDRADA_KIT_DEV=1: the persistent renderer; otherwise nothing changes

With VALDRADA_KIT_DEV=1 in the environment (`kit_session.py run -- <check>` sets it) `install` swaps the check's container
helpers for ones that talk to the session:

    _start_renderer / start_renderer   one `attach --ensure` request: the renderer re-points at the check's port; when the
                                       check's renderer flags, env or host module differ from the live ones, or the code
                                       changed since the last reload, the session reloads instead. The renderer's log lines
                                       from this point are followed into the check's own renderer log file.
                                       The helper refuses a `degraded` session (a black probe frame in the day preset, or a
                                       prim census off the cold start's: "cold restart needed") unless
                                       VALDRADA_KIT_ALLOW_DEGRADED=1 (`kit_session.py run --allow-degraded`).
    _wait_kit_slot                     nothing to wait for: the session owns the Kit slot (the Kit lock is held by `run`)
    _container_status / _container_log_tail   those of the session's container

Without the variable `install` returns at once: a cold-start check is unchanged. Per-check renderer flags (`--amodal-cuboid`,
`--no-cull-union`, `--aa off`), the environment of kit_parity_host (`env`) and its host module travel in the request.
"""
from __future__ import annotations

import atexit
import datetime
import importlib.util
import inspect
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from valdrada_omni import dev_session

ENV = "VALDRADA_KIT_DEV"
RELOAD_ENV = "VALDRADA_KIT_RELOAD"          # 1: reload even when the live flags and code match (a fresh cold-start state)
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
_followers: list[subprocess.Popen] = []
_module = None


def enabled() -> bool:
    return os.environ.get(ENV) == "1"


def kit_session():
    """tools/usd/omniverse/kit_session.py, loaded by path (it is a script, not a package module)."""
    global _module
    if _module is None:
        spec = importlib.util.spec_from_file_location("kit_session", HERE.parent / "kit_session.py")
        _module = importlib.util.module_from_spec(spec)
        sys.modules.setdefault("kit_session", _module)
        spec.loader.exec_module(_module)
    return _module


def container_name(default: str) -> str:
    """The container the renderer lives in: the session's in dev mode, else the check's own."""
    return kit_session().NAME if enabled() else default


def _container_path(ks, path: Path) -> str:
    """A host path the renderer must write to, as the persistent container sees it (only out/spikes and the control dir)."""
    path = Path(path).resolve()
    for host, inside in ((REPO / "out" / "spikes", "/workspace/valdrada/out/spikes"), (ks.ctl_dir(), str(ks.ctl_dir()))):
        try:
            return inside + "/" + path.relative_to(host.resolve()).as_posix()
        except ValueError:
            continue
    raise RuntimeError(f"kit_dev: {path} is not under out/spikes or the control dir, so the persistent renderer cannot write there")


def _follow_log(ks, log_path: Path | None) -> subprocess.Popen | None:
    """The check reads the renderer's log from a file; follow the session container's log into it from now on."""
    if log_path is None:
        return None
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("")
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    handle = open(log_path, "ab")
    follow = subprocess.Popen(["docker", "logs", "-f", "--since", since, ks.NAME], stdout=handle, stderr=subprocess.STDOUT)
    _followers.append(follow)
    return follow


@atexit.register
def _stop_followers() -> None:
    for follow in _followers:
        if follow.poll() is None:
            follow.terminate()


def start_renderer(*, port: int, log_path: Path | None = None, scene: str | None = None, renderer_args=(), env=None,
                   report_dir: Path | None = None, overlay: str | None = None, host_module: str | None = None):
    """The dev-mode `_start_renderer`: point the persistent renderer at `port` with this check's flags; blocks until done."""
    ks = kit_session()
    ks.hold_lock_for_process()
    ctl = ks.ctl_dir()
    flags = ks.scene_for_container(["--scene", scene] if scene else [])
    if report_dir is not None:
        flags += ["--env-report", _container_path(ks, Path(report_dir) / "env_report.json")]
    # a check's own container mounts report_dir at /m3out; the session container sees it at its repository path
    flags += [_container_path(ks, Path(report_dir) / str(a)[len("/m3out/"):]) if report_dir is not None and str(a).startswith("/m3out/")
              else str(a) for a in (renderer_args or ())]
    fields = {"argv": flags, "env": {str(k): str(v) for k, v in (env or {}).items()}, "host_module": host_module,
              "overlay": ks.snapshot_overlay(ctl, overlay) if overlay else {}, "host": "127.0.0.1", "port": int(port)}
    follow = _follow_log(ks, log_path)
    print(f"[kit_dev] renderer: {'reload' if os.environ.get(RELOAD_ENV) == '1' else 'attach --ensure'} port {port} flags "
          f"{flags or 'default'} env {sorted(fields['env']) or 'none'} host module {host_module or 'kit_host'}", flush=True)
    t0 = time.monotonic()
    if os.environ.get(RELOAD_ENV) == "1":
        resp = ks.call(ctl, "reload", **fields)
    else:
        resp = ks.call(ctl, "attach", ensure=True, **fields)
    (ctl / "helper-call.json").write_text(json.dumps({"pid": os.getpid(), "time": time.time(), "port": int(port)}))
    print("[kit_dev] " + ks.describe_response(resp).replace("\n", "\n[kit_dev] ") + f"  ({time.monotonic() - t0:.1f} s)", flush=True)
    if not resp.get("ok"):
        raise RuntimeError("kit_dev: the persistent renderer did not take the check's settings: " + str(resp.get("error")))
    refusal = dev_session.health_message(resp.get("health"))
    if refusal:
        if os.environ.get(dev_session.ALLOW_DEGRADED_ENV) != "1":
            raise RuntimeError("kit_dev: " + refusal + f" (the check runs anyway with {dev_session.ALLOW_DEGRADED_ENV}=1 or "
                               "`kit_session.py run --allow-degraded`)")
        print(f"[kit_dev] WARNING ({dev_session.ALLOW_DEGRADED_ENV}=1): {refusal}", flush=True)
    return follow


def container_status(name: str = "") -> str:
    """`running` while the session is usable; the Docker state or `detached` / `absent` otherwise (the checks print it)."""
    ks = kit_session()
    info = ks.container()
    if info is None:
        return "absent"
    if info["status"] != "running":
        return info["status"]
    status = ks.read_status(ks.ctl_dir())
    if status and status.get("state") == "detached":
        return "detached (a failed reload: see kit_session.py status)"
    return "running"


def container_log_tail(name: str = "", lines: int = 40) -> str:
    ks = kit_session()
    run = subprocess.run(["docker", "logs", "--tail", str(lines), ks.NAME], capture_output=True, text=True)
    return "\n".join((run.stdout + run.stderr).splitlines())


def install(namespace: dict, *, host_module: str | None = None) -> None:
    """Swap the check's container helpers (names looked up in `namespace`, the check's globals) for the session's. A no-op
    unless VALDRADA_KIT_DEV=1. `host_module`: a valdrada_omni module run on top of kit_host (kit_parity_host)."""
    if not enabled():
        return
    for name in ("_start_renderer", "start_renderer"):
        original = namespace.get(name)
        if original is None or getattr(original, "_kit_dev", False):      # absent, or the check already installed it
            continue
        def start(*args, _orig=original, **kwargs):
            bound = inspect.signature(_orig).bind(*args, **kwargs)
            bound.apply_defaults()
            given = dict(bound.arguments)
            return start_renderer(port=given["port"], log_path=given.get("log_path"), scene=given.get("scene"),
                                  renderer_args=given.get("renderer_args"), env=given.get("env"),
                                  report_dir=given.get("report_dir"), overlay=given.get("overlay"), host_module=host_module)

        start._kit_dev = True
        namespace[name] = start
    if "_wait_kit_slot" in namespace:
        namespace["_wait_kit_slot"] = lambda own_name="", limit=0.0: None
    if "_container_status" in namespace:
        namespace["_container_status"] = container_status
    if "_container_log_tail" in namespace:
        namespace["_container_log_tail"] = container_log_tail
    print(f"[kit_dev] {ENV}=1: using the persistent renderer {kit_session().NAME} (control dir {kit_session().ctl_dir()}), "
          "no container is started", flush=True)
