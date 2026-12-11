#!/usr/bin/env python3
"""A persistent Omniverse/Kit renderer for development: start Kit once (10-13 minutes), then reload the renderer code and
re-attach to any core in seconds. Host-side CLI of `valdrada_omni/dev_session.py` (README_dev_session.md).

    kit_session.py start [--port P] [-- kit_host flags]      one long-lived container `valdrada-kit-dev`, waits until ready
    kit_session.py status [--json] [--census]                state, flags, code freshness, last reload, last error
    kit_session.py reload [--port P] [-- kit_host flags]     detach, undo what the host built, re-read the code, rebuild
    kit_session.py attach --port P [--host H]                re-point the renderer at another core (no code reload)
    kit_session.py run [--reload] -- <check command>         lock, (reload|attach), run the check against this renderer
    kit_session.py logs [-f] | stop

Every command that changes the renderer takes the shared Kit lock (/tmp/valdrada-kit.lock, the one a cold start also takes),
so two agents never reload each other's session; `run` holds it for the whole check. Exit codes: 0 ok, 1 failed,
2 usage, 3 refused (a capture in flight, a flag that needs a restart ...), 4 no session, 5 degraded.

After every reload and attach the session renders one raster RGB probe frame and compares the prim census with the cold start's;
a black probe in the day preset or a census that left the cold start's makes the state `degraded`. `run`, `reload` and `attach`
then exit 5 with "cold restart needed" (and `run` does not start the command) unless --allow-degraded: evidence measured on
a degraded session is invalid (README_dev_session.md, "Degraded sessions").
"""
from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
IMAGE = "valdrada-omniverse:4.5.0"
VOLUME = "valdrada-omniverse_omni-cache"
NAME = "valdrada-kit-dev"
LABEL = "valdrada.kit-dev"
LABEL_CTL = "valdrada.kit-dev.ctl"
LOCK_PATH = "/tmp/valdrada-kit.lock"
LOCKED_ENV = "VALDRADA_KIT_LOCKED"
LOCK_TIMEOUT_ENV = "VALDRADA_KIT_LOCK_TIMEOUT"         # seconds a check waits for the Kit lock (hold_lock_for_process)
DEFAULT_LOCK_TIMEOUT = 900.0
CTL_ENV = "VALDRADA_KIT_CTL"
DEFAULT_CTL = Path(tempfile.gettempdir()) / f"valdrada-kit-dev-{os.getuid()}"
PARITY_CONTROL_DIR = Path("/tmp/paractors")          # kit_parity_host's control file directory (read-only in the container)
KIT_FILE = "/workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py"
ENTRYPOINT_FILE = "/workspace/valdrada/tools/usd/omniverse/docker/entrypoint.sh"
PACKAGE_DIR = HERE / "valdrada_omni"
EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_NO_SESSION, EXIT_DEGRADED = 1, 2, 3, 4, 5


def _load_dev_session():
    spec = importlib.util.spec_from_file_location("_valdrada_dev_session", PACKAGE_DIR / "dev_session.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)                  # stdlib only at module level: no Kit, no numpy
    return module


ds = _load_dev_session()
ALLOW_DEGRADED_ENV = ds.ALLOW_DEGRADED_ENV


class SessionError(Exception):
    def __init__(self, message: str, code: int = EXIT_FAILED):
        super().__init__(message)
        self.code = code


def say(msg: str = "") -> None:
    print(msg, flush=True)


def sh(cmd: list[str], timeout: float = 60.0) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def ctl_dir(explicit: str | None = None) -> Path:
    return Path(explicit or os.environ.get(CTL_ENV) or DEFAULT_CTL)


# ---------------------------------------------------------------- the Kit lock
_HELD: list = []


def open_lock_file() -> int:
    """The lock file's descriptor. flock(2) needs no write access, so it is opened O_RDONLY (another user can lock it too);
    when this call creates it the mode is set to 0666 explicitly (the umask would give 0644)."""
    try:
        return os.open(LOCK_PATH, os.O_RDONLY)
    except FileNotFoundError:
        pass
    fd = os.open(LOCK_PATH, os.O_RDONLY | os.O_CREAT, 0o666)
    try:
        os.fchmod(fd, 0o666)
    except PermissionError:                           # created by someone else a moment ago: theirs to set
        pass
    return fd


class KitLock:
    """The Kit lock: flock(2) on /tmp/valdrada-kit.lock, the same kernel lock `/usr/bin/flock /tmp/valdrada-kit.lock cmd`
    takes. Nested use (a check run by `kit_session.py run`) is told by VALDRADA_KIT_LOCKED=1 and does not lock again."""

    def __init__(self, timeout: float | None = None):
        self.timeout = timeout
        self.fd = None

    def __enter__(self):
        if os.environ.get(LOCKED_ENV) == "1":
            return self
        self.fd = open_lock_file()
        t0 = time.monotonic()
        announced = False
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if not announced:
                    say(f"kit lock: waiting for {LOCK_PATH} (another Kit command holds it)")
                    announced = True
                if self.timeout is None:
                    fcntl.flock(self.fd, fcntl.LOCK_EX)       # queue in the kernel like /usr/bin/flock does
                    break
                if time.monotonic() - t0 > self.timeout:
                    os.close(self.fd)
                    raise SessionError(f"the Kit lock {LOCK_PATH} was not free after {self.timeout:.0f} s. Another Kit command holds it; "
                                       f"if this process runs under `/usr/bin/flock {LOCK_PATH} ...` that wrapper holds it itself: "
                                       f"set {LOCKED_ENV}=1 for the command, or run it as `kit_session.py run -- <cmd>`", EXIT_FAILED)
                time.sleep(0.5)
        if announced:
            say(f"kit lock: acquired after {time.monotonic() - t0:.0f} s")
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)                         # closing releases the flock
            self.fd = None


def hold_lock_for_process(timeout: float | None = None) -> None:
    """For a check that calls the helper without `run`: take the lock once and keep it until the process exits. Waits at most
    $VALDRADA_KIT_LOCK_TIMEOUT seconds (default 900) and then fails with the reason: a check run under `/usr/bin/flock` would
    otherwise wait forever on the lock of its own parent."""
    if os.environ.get(LOCKED_ENV) == "1" or _HELD:
        return
    if timeout is None:
        timeout = float(os.environ.get(LOCK_TIMEOUT_ENV) or DEFAULT_LOCK_TIMEOUT)
    lock = KitLock(timeout)
    lock.__enter__()
    _HELD.append(lock)


# ---------------------------------------------------------------- docker and the control channel
def container() -> dict | None:
    fmt = "{{.State.Status}}|{{index .Config.Labels \"" + LABEL + "\"}}|{{index .Config.Labels \"" + LABEL_CTL + "\"}}"
    r = sh(["docker", "inspect", "-f", fmt, NAME])
    if r.returncode != 0:
        return None
    status, label, ctl = (r.stdout.strip().split("|") + ["", "", ""])[:3]
    return {"status": status, "ours": label == "1", "ctl": ctl}


def read_status(ctl: Path) -> dict | None:
    return ds.read_json(ctl / ds.STATUS)


def require_session(ctl: Path) -> dict:
    info = container()
    if info is None or info["status"] != "running":
        raise SessionError(f"no dev session: the container {NAME} is {info['status'] if info else 'absent'}. "
                           f"Start one: python3 {Path(__file__).name} start", EXIT_NO_SESSION)
    if info["ctl"] and Path(info["ctl"]) != ctl:
        raise SessionError(f"the running session uses the control dir {info['ctl']}, not {ctl}: set {CTL_ENV} to it", EXIT_USAGE)
    return info


def require_safe_ctl(ctl: Path) -> None:
    try:
        ds.check_ctl_dir(ctl, os.getuid())
    except ds.UnsafeControlDir as exc:
        raise SessionError(f"{exc}; requests are code that runs in Kit, so only the owner may reach this directory "
                           f"(`kit_session.py start` creates it with mode 700)", EXIT_FAILED) from exc


def withdraw(request: Path, rid: str) -> None:
    """Remove the request file if it is still ours (the Kit has not taken it, and nobody else's replaced it)."""
    current = ds.read_json(request)
    if current is not None and current.get("id") == rid:
        request.unlink(missing_ok=True)


def call(ctl: Path, op: str, *, timeout: float = 900.0, **fields) -> dict:
    """One request to the Kit and its answer; raises SessionError when the session is gone or does not answer."""
    require_session(ctl)
    require_safe_ctl(ctl)
    request = ctl / ds.REQUEST
    rid = uuid.uuid4().hex[:12]
    response = ctl / ds.response_name(rid)
    try:
        ds.create_json(request, {"id": rid, "op": op, **fields})
    except FileExistsError:
        raise SessionError("another request is waiting in the control dir (a command is running, or a crashed one left it): "
                           f"remove {request} if nothing is running", EXIT_FAILED) from None
    t0 = time.monotonic()
    last_check = t0
    while True:
        answer = ds.read_json(response)
        if answer is not None:
            response.unlink(missing_ok=True)
            return answer
        now = time.monotonic()
        if now - last_check > 5.0:
            last_check = now
            info = container()
            if info is None or info["status"] != "running":
                withdraw(request, rid)
                raise SessionError(f"the Kit container died while {op} ran: docker logs {NAME}", EXIT_FAILED)
        if now - t0 > timeout:
            withdraw(request, rid)
            raise SessionError(f"no answer to {op} after {timeout:.0f} s (status: {read_status(ctl)})", EXIT_FAILED)
        time.sleep(0.15)


def _env_pairs(items: list[str]) -> dict:
    out = {}
    for item in items or []:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise SessionError(f"--env wants KEY=VALUE, got {item!r}", EXIT_USAGE)
        if not ds.ENV_KEY.fullmatch(key):
            raise SessionError(f"--env {key}: only VALDRADA_* and VALDADA_* variables may be set in the renderer", EXIT_USAGE)
        out[key] = value
    return out


def snapshot_overlay(ctl: Path, directory: str | None) -> dict:
    """The module sources of an overlay directory, copied under the control dir (the container sees it at the same path)."""
    if not directory:
        return {}
    src = Path(directory).resolve()
    files = sorted(src.glob("*.py"))
    if not files:
        raise SessionError(f"--overlay {src}: no .py files", EXIT_USAGE)
    dest = ctl / "overlay" / time.strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)
    out = {}
    for path in files:
        name = path.stem
        if not (PACKAGE_DIR / f"{name}.py").is_file():
            raise SessionError(f"--overlay: {path.name} is not a valdrada_omni module", EXIT_USAGE)
        shutil.copy2(path, dest / path.name)
        out[name] = str(dest / path.name)
    return out


def scene_for_container(flags: list[str]) -> list[str]:
    """`--scene HOST_PATH` under the repository -> the path inside the container (the repository is mounted there)."""
    out = list(flags)
    for i, flag in enumerate(out[:-1]):
        if flag == "--scene":
            path = Path(out[i + 1])
            try:
                out[i + 1] = "/workspace/valdrada/" + path.resolve().relative_to(REPO.resolve()).as_posix()
            except ValueError:
                pass
    return out


def request_fields(args, flags: list[str]) -> dict:
    ctl = ctl_dir(args.ctl)
    fields: dict = {"argv": scene_for_container(flags), "env": _env_pairs(args.env),
                    "overlay": snapshot_overlay(ctl, args.overlay), "host_module": args.host_module}
    if getattr(args, "host", None):
        fields["host"] = args.host
    if getattr(args, "port", None):
        fields["port"] = int(args.port)
    return fields


# ---------------------------------------------------------------- reports
def clock(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"


def describe_response(resp: dict) -> str:
    if not resp.get("ok"):
        kind = "refused" if resp.get("refused") else "FAILED"
        return f"{resp.get('op')} {kind}: {resp.get('error')}\n(state: {resp.get('state')})"
    action = resp.get("action") or resp.get("op")
    lines = [f"{action}: ok in {resp.get('wall_s')} s (state {resp.get('state')})"]
    timings = resp.get("timings")
    if timings:
        lines.append("  teardown {teardown_ms} ms, modules {modules_ms} ms, build {build_ms} ms = reload {reload_ms} ms "
                     "(censuses {c} ms)".format(c=timings.get("census_before_ms", 0) + timings.get("census_after_ms", 0), **timings))
    if resp.get("attach_ms") is not None:
        lines.append(f"  attach {resp['attach_ms']} ms; released {resp.get('released')}")
    diff = resp.get("census_diff_vs_cold")
    if "census_after" in resp:
        after = resp["census_after"]
        lines.append(f"  census vs cold start: {'identical' if not diff else diff}")
        lines.append(f"  prims {after.get('prims')} render products {after.get('render_children')} instances "
                     f"{after.get('instances')} gpu {after.get('gpu_used_mib')} MiB rss {after.get('rss_mib')} MiB")
    health = resp.get("health") or {}
    probe = health.get("probe") or {}
    if health.get("after") in ("cold", "reload", "attach") and resp.get("op") in ("reload", "attach"):
        lines.append(f"  health: {'DEGRADED: ' + str(health.get('reason')) if health.get('degraded') else 'ok'}; probe median "
                     f"{probe.get('median')} (cold {health.get('cold_median')}, x{probe.get('vs_cold')}), /Sim prims "
                     f"{health.get('sim_prims')} (cold {health.get('sim_prims_cold')})")
    for warn in resp.get("warnings") or ():
        lines.append(f"  warning: {warn}")
    return "\n".join(lines)


def exit_for(resp: dict) -> int:
    if resp.get("ok"):
        return 0
    return EXIT_REFUSED if resp.get("refused") else EXIT_FAILED


def degraded_exit(resp: dict, allow: bool) -> int | None:
    """EXIT_DEGRADED (after saying why) when the answer reports a degraded renderer and `allow` is off; with `allow` the
    warning is printed and the caller goes on. None: healthy."""
    refusal = ds.health_message(resp.get("health"))
    if not refusal:
        return None
    if allow:
        say(f"WARNING (--allow-degraded): {refusal}")
        return None
    say(f"kit_session: {refusal}")
    return EXIT_DEGRADED


# ---------------------------------------------------------------- commands
def split_flags(argv: list[str]) -> tuple[list[str], list[str]]:
    return (argv[:argv.index("--")], argv[argv.index("--") + 1:]) if "--" in argv else (argv, [])


def common(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--ctl", default=None, help=f"control directory (default ${CTL_ENV} or {DEFAULT_CTL})")
    ap.add_argument("--json", action="store_true", help="print the raw JSON answer")


def renderer_opts(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--host", default=None, help="the core's host (default: keep)")
    ap.add_argument("--port", type=int, default=None, help="the core's renderer port (default: keep)")
    ap.add_argument("--env", action="append", default=[], metavar="KEY=VALUE",
                    help="environment variable for the renderer's code (repeatable; undone by the next reload)")
    ap.add_argument("--host-module", default=None, metavar="MODULE",
                    help="run another host module's patches on top (valdrada_omni.kit_parity_host)")
    ap.add_argument("--overlay", default=None, metavar="DIR",
                    help="directory of <module>.py files that replace the repository's for this reload (a scratch edit)")


def allow_degraded_opt(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--allow-degraded", action="store_true",
                    help="go on although the session reports `degraded` (black probe frame / census off the cold start's); "
                    "only for debugging the session itself, never for evidence")


def cmd_start(args, flags) -> int:
    ctl = ctl_dir(args.ctl)
    if not shutil.which("docker"):
        raise SessionError("docker is not installed")
    if sh(["docker", "image", "inspect", IMAGE]).returncode != 0:
        raise SessionError(f"the image {IMAGE} does not exist: docker compose -f tools/usd/omniverse/docker/docker-compose.yml build")
    with KitLock(args.lock_timeout):
        info = container()
        if info is not None and info["status"] == "running":
            if not args.restart:
                say(f"the dev session is already running ({NAME}); `status` shows it, `stop` ends it")
                return 0
        if info is not None and not info["ours"]:
            raise SessionError(f"a container named {NAME} exists but is not ours (no {LABEL} label): rename or remove it")
        t_slot = time.monotonic()
        while True:
            others = [n for n in sh(["docker", "ps", "--filter", f"ancestor={IMAGE}", "--format", "{{.Names}}"]).stdout.split()
                      if n != NAME]
            if not others:
                break
            if time.monotonic() - t_slot > args.slot_timeout:
                raise SessionError("another Kit container still runs (only one Kit fits in RAM): " + ", ".join(others)
                                   + f" -- not free after {args.slot_timeout:.0f} s; nothing was started")
            say(f"waiting for the Kit slot: {', '.join(others)} runs (sleep 60)")
            time.sleep(60.0)
        if info is not None:
            stop_container(ctl, save_log=True)
        prepare_ctl(ctl)
        for old in ctl.glob("*.json"):
            old.unlink(missing_ok=True)
        extra = []
        for host_dir, mode in ((PARITY_CONTROL_DIR, "ro"), (REPO / "out" / "spikes", "rw")):
            host_dir.mkdir(parents=True, exist_ok=True)
            target = str(host_dir) if host_dir == PARITY_CONTROL_DIR else "/workspace/valdrada/out/spikes"
            extra += ["-v", f"{host_dir}:{target}:{mode}"]
        kit = ["--host", "127.0.0.1", "--port", str(args.port), "--dev-session", str(ctl)] + scene_for_container(flags)
        if not args.user:
            who, entry = [], "/usr/local/bin/entrypoint.sh"
        else:
            prepare_volumes(REPO / "out" / "spikes")
            who = ["--user", f"{os.getuid()}:{os.getgid()}", "-e", "VALDRADA_HOME=/tmp/valdrada-home"]
            entry = ENTRYPOINT_FILE                      # the repository's: HOME for a user without /root
        cmd = ["docker", "run", "-d", "--name", NAME, "--label", f"{LABEL}=1", "--label", f"{LABEL_CTL}={ctl}", *who,
               "--network", "host", "--runtime", "nvidia", "--ipc", "host", "--shm-size", "8g",
               "-e", "NVIDIA_DRIVER_CAPABILITIES=all", "-e", "OMNI_KIT_ACCEPT_EULA=YES", "-e", "OMNI_KIT_ALLOW_ROOT=1",
               "-v", f"{REPO}:/workspace/valdrada:ro", "-v", f"{VOLUME}:/opt/ov", "-v", f"{ctl}:{ctl}:rw", *extra,
               "--entrypoint", entry, IMAGE, "/opt/isaac/bin/python", KIT_FILE, *kit]
        r = sh(cmd, timeout=120)
        if r.returncode != 0:
            raise SessionError(f"docker could not start the container: {r.stderr.strip()[:300]}")
        say(f"started {NAME} (control dir {ctl}); waiting for Kit (a cold start takes 10-13 minutes) ...")
        t0 = time.monotonic()
        last = 0.0
        while True:
            status = read_status(ctl)
            now = time.monotonic()
            if status and status.get("state") in ("ready", ds.DEGRADED):
                break
            info = container()
            if info is None or info["status"] != "running":
                tail = sh(["docker", "logs", "--tail", "30", NAME]).stdout
                raise SessionError(f"the container exited during the start:\n{tail}\nfull log: docker logs {NAME}")
            if now - t0 > args.timeout:
                raise SessionError(f"not ready after {args.timeout:.0f} s; it may still come up: {Path(__file__).name} status")
            if now - last >= 30.0:
                last = now
                tail = sh(["docker", "logs", "--tail", "1", NAME]).stdout.strip().splitlines()
                say(f"[{clock(now - t0)}] {tail[-1][:140] if tail else '...'}")
            time.sleep(2.0)
        say(f"[{clock(time.monotonic() - t0)}] {status.get('state')}: cold start {status.get('cold_start_s'):.0f} s inside Kit")
        refusal = ds.health_message(status.get("health"))
        if refusal:
            say(f"WARNING: {refusal}")
    me = Path(__file__).name
    say("")
    say("Use it (python3 tools/usd/omniverse/" + me + " ...):")
    say("  reload                    after editing valdrada_omni/*.py: ~seconds, same state as a cold start")
    say("  attach --port P           another core on port P (no code reload)")
    say("  run [--reload] -- CMD     take the lock, attach, run a check that honours VALDRADA_KIT_DEV=1")
    say("  status | logs | stop      `stop` before any cold-start run: only one Kit fits in RAM")
    return 0


def prepare_ctl(ctl: Path) -> None:
    """The control directory: a real directory of ours, mode 700. A directory of ours with looser permissions (an older
    session's 777) is tightened; a symlink or somebody else's directory is refused."""
    ctl.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = os.lstat(ctl)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise SessionError(f"control dir {ctl} is a symlink, not a directory, or not owned by you: remove it or pick another with "
                           f"--ctl / ${CTL_ENV}")
    if st.st_mode & 0o077:
        ctl.chmod(0o700)
        say(f"control dir {ctl}: mode {st.st_mode & 0o777:o} -> 700")
    require_safe_ctl(ctl)


def prepare_volumes(spikes: Path) -> None:
    """What a container of your own uid needs from the root containers before it: the Kit cache volume and out/spikes handed
    over (a root container of an earlier cold start left root-owned files), and the root-owned `carb-*` shared-memory
    segments an earlier root Kit left in the host's /dev/shm (`--ipc host`; Kit's `carb-RStringInternals-<pid>` is named by the
    container's pid, 1 every time, and a non-root Kit cannot replace a root-owned one: "Failed to create shared memory"). One
    throw-away root container does both; the caller has stopped the old Kit and holds the Kit lock."""
    script = ("chown -R {u}:{g} /opt/ov /spikes && "
              "find /shm -maxdepth 1 \\( -name 'carb-*' -o -name 'sem.carb-*' \\) -user 0 -delete").format(u=os.getuid(), g=os.getgid())
    r = sh(["docker", "run", "--rm", "--user", "0", "--entrypoint", "sh", "-v", f"{VOLUME}:/opt/ov", "-v", f"{spikes}:/spikes",
            "-v", "/dev/shm:/shm", IMAGE, "-c", script], timeout=600)
    if r.returncode != 0:
        raise SessionError(f"could not hand the Kit cache volume to uid {os.getuid()}: {r.stderr.strip()[:300]} "
                           "(start without --user to run the container as root)")


def stop_container(ctl: Path, save_log: bool = False) -> None:
    info = container()
    if info is None:
        return
    if not info["ours"]:
        raise SessionError(f"{NAME} is not ours (no {LABEL} label): not touching it")
    if save_log:
        log = sh(["docker", "logs", NAME], timeout=120)
        path = ctl / f"kit-{time.strftime('%Y%m%d-%H%M%S')}.log"
        try:
            path.write_text(log.stdout + log.stderr)
            say(f"log saved: {path}")
        except OSError:
            pass
    sh(["docker", "stop", "-t", "20", NAME], timeout=60)
    sh(["docker", "rm", "-f", NAME], timeout=60)


def cmd_stop(args, flags) -> int:
    ctl = ctl_dir(args.ctl)
    with KitLock(args.lock_timeout):
        if container() is None:
            say("no dev session to stop")
            return 0
        stop_container(ctl, save_log=True)
    say(f"{NAME} stopped and removed")
    return 0


def cmd_logs(args, flags) -> int:
    cmd = ["docker", "logs"] + (["-f"] if args.follow else []) + ["--tail", str(args.tail), NAME]
    return subprocess.call(cmd)


def cmd_status(args, flags) -> int:
    ctl = ctl_dir(args.ctl)
    info = container()
    status = read_status(ctl)
    census = None
    if args.census and info and info["status"] == "running":
        with KitLock(args.lock_timeout):                  # a census request is a request: it must not race a reload or a check
            census = call(ctl, "census", deep=args.deep, refs=args.refs, timeout=300)
    if args.json:
        say(json.dumps({"container": info, "status": status, "census": census}, indent=1, sort_keys=True, default=str))
        return 0 if info and info["status"] == "running" else EXIT_NO_SESSION
    if info is None:
        say(f"{NAME}: absent (python3 {Path(__file__).name} start)")
        return EXIT_NO_SESSION
    say(f"container {NAME}: {info['status']}   control dir {info['ctl'] or ctl}")
    if status is None:
        say("status.json: none yet (Kit is still starting)")
        return 0 if info["status"] == "running" else EXIT_NO_SESSION
    age = time.time() - float(status.get("heartbeat") or 0)
    busy = str(status.get("state", "")).startswith(("busy", "reloading"))
    say(f"state {status.get('state')}   heartbeat {age:.0f} s ago" + ("  (busy: the main loop is inside a request)" if busy else
        ("  (STALE: the main loop is not answering)" if age > 30 else "")))
    core = status.get("core") or {}
    say(f"core {core.get('host')}:{core.get('port')}  connected={core.get('connected')}   cold start {status.get('cold_start_s')} s   "
        f"reloads {status.get('reloads')} attaches {status.get('attaches')}")
    flags_live = status.get("flags") or {}
    say("flags " + " ".join(f"{k}={v}" for k, v in flags_live.items() if v not in (None, False, "default", "fabric")
                            and k not in ("subframes_explicit",))[:600])
    if status.get("env") or status.get("host_module") or status.get("overlay"):
        say(f"env {status.get('env')} host_module {status.get('host_module')} overlay {status.get('overlay')}")
    health = status.get("health") or {}
    if health.get("at") is not None:
        probe = health.get("probe") or {}
        head = f"HEALTH: DEGRADED ({health.get('reason')}) -> {ds.COLD_RESTART}" if health.get("degraded") else "health: ok"
        say(f"{head}   probe median {probe.get('median')} (cold {health.get('cold_median')}, x{probe.get('vs_cold')}), /Sim prims "
            f"{health.get('sim_prims')} (cold {health.get('sim_prims_cold')}), after {health.get('after')}")
    stale = status.get("stale_modules") or []
    say("code: " + (f"STALE, changed since the last reload: {', '.join(stale)} -> reload" if stale else "as loaded"))
    last = status.get("last_reload")
    if last:
        t = last.get("timings", {})
        say(f"last reload {time.strftime('%H:%M:%S', time.localtime(last.get('at', 0)))}: reload {t.get('reload_ms')} ms "
            f"(teardown {t.get('teardown_ms')}, modules {t.get('modules_ms')}, build {t.get('build_ms')}); "
            f"census vs cold: {last.get('census_diff_vs_cold') or 'identical'}")
    if status.get("last_error"):
        say(f"LAST ERROR: {status['last_error']}")
    if census:
        say(json.dumps(census.get("census"), indent=1, sort_keys=True))
        if census.get("referrers"):
            say(json.dumps(census["referrers"], indent=1, sort_keys=True))
    return 0


def cmd_reload(args, flags) -> int:
    ctl = ctl_dir(args.ctl)
    require_session(ctl)                              # no session: fail now, not after the queue for the lock
    with KitLock(args.lock_timeout):
        if args.controller:
            resp = call(ctl, "controller", timeout=args.timeout)
        else:
            resp = call(ctl, "reload", timeout=args.timeout, **request_fields(args, flags))
    say(json.dumps(resp, indent=1, sort_keys=True, default=str) if args.json else describe_response(resp))
    return exit_for(resp) or (0 if args.controller else degraded_exit(resp, args.allow_degraded)) or 0


def cmd_attach(args, flags) -> int:
    ctl = ctl_dir(args.ctl)
    if not args.port:
        raise SessionError("attach needs --port", EXIT_USAGE)
    require_session(ctl)
    with KitLock(args.lock_timeout):
        resp = call(ctl, "attach", timeout=args.timeout, ensure=bool(args.ensure), **request_fields(args, flags))
    say(json.dumps(resp, indent=1, sort_keys=True, default=str) if args.json else describe_response(resp))
    return exit_for(resp) or degraded_exit(resp, args.allow_degraded) or 0


def port_of(command: list[str]) -> int | None:
    for i, tok in enumerate(command):
        if tok == "--port" and i + 1 < len(command) and command[i + 1].isdigit():
            return int(command[i + 1])
        m = re.fullmatch(r"--port=(\d+)", tok)
        if m:
            return int(m.group(1))
    return None


def cmd_run(args, command) -> int:
    ctl = ctl_dir(args.ctl)
    if not command:
        raise SessionError("run needs a command after `--`", EXIT_USAGE)
    port = args.port or port_of(command)
    if not port:
        raise SessionError("run could not find the check's core port: pass --port N (the port the check starts its core on)", EXIT_USAGE)
    args.port = port
    require_session(ctl)
    with KitLock(args.lock_timeout):
        require_session(ctl)
        fields = request_fields(args, args.renderer_arg)
        t0 = time.monotonic()
        if args.reload:
            resp = call(ctl, "reload", timeout=args.timeout, **fields)
        else:
            resp = call(ctl, "attach", timeout=args.timeout, ensure=True, **fields)
        say(describe_response(resp))
        if not resp.get("ok"):
            return exit_for(resp)
        degraded = degraded_exit(resp, args.allow_degraded)
        if degraded is not None:
            return degraded
        env = dict(os.environ)
        env.update({"VALDRADA_KIT_DEV": "1", CTL_ENV: str(ctl), "VALDRADA_KIT_PORT": str(port), LOCKED_ENV: "1"})
        if args.allow_degraded:
            env[ALLOW_DEGRADED_ENV] = "1"
        marker = ctl / "helper-call.json"
        marker.unlink(missing_ok=True)
        say(f"run: {' '.join(command)}   (VALDRADA_KIT_DEV=1, renderer attached to port {port}; lock held)")
        child = subprocess.Popen(command, env=env)

        def forward(signum, frame):                    # noqa: ARG001
            child.send_signal(signum)

        old = {s: signal.signal(s, forward) for s in (signal.SIGINT, signal.SIGTERM)}
        try:
            rc = child.wait()
        finally:
            for s, h in old.items():
                signal.signal(s, h)
        say(f"run: the command exited {rc} after {clock(time.monotonic() - t0)}")
        if not marker.exists():
            say("run: NOTE the command never asked the dev session for a renderer (kit_dev): a check that starts its own "
                "container was not redirected to the persistent Kit; see README_dev_session.md")
        return rc


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog="flags after `--` go to kit_host.py (start, "
                                 "reload, attach); for `run` everything after `--` is the command")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("start", help="start the persistent renderer container and wait until it is ready")
    common(p)
    p.add_argument("--port", type=int, default=2000, help="the core port Kit attaches to at first (default 2000)")
    p.add_argument("--timeout", type=float, default=2400.0)
    p.add_argument("--lock-timeout", type=float, default=None)
    p.add_argument("--restart", action="store_true", help="replace a running session")
    p.add_argument("--user", action="store_true", help="run the container as your uid:gid instead of root (the Kit cache volume, "
                   "out/spikes and stale carb shared memory are handed over first); host-tested only, no cold start of it has "
                   "been observed to finish yet")
    p.add_argument("--slot-timeout", type=float, default=7200.0, help="seconds to wait for another Kit container to exit")

    p = sub.add_parser("status", help="state of the session")
    common(p)
    p.add_argument("--census", action="store_true", help="also run a census in Kit (prims, products, layers, GPU, objects)")
    p.add_argument("--deep", action="store_true", help="the census also counts every prim of the stage")
    p.add_argument("--refs", action="store_true", help="also list what holds each live Capturer/Host/VehiclePool (leak hunting)")
    p.add_argument("--lock-timeout", type=float, default=120.0, help="seconds to wait for the Kit lock before a --census")

    p = sub.add_parser("stop", help="stop and remove the session's container")
    common(p)
    p.add_argument("--lock-timeout", type=float, default=None)

    p = sub.add_parser("logs", help="docker logs of the session")
    common(p)
    p.add_argument("-f", "--follow", action="store_true")
    p.add_argument("--tail", type=int, default=200)

    p = sub.add_parser("reload", help="reload the renderer code and rebuild the host (cold-start state)")
    common(p)
    renderer_opts(p)
    p.add_argument("--timeout", type=float, default=900.0)
    allow_degraded_opt(p)
    p.add_argument("--controller", action="store_true",
                   help="re-run dev_session.py itself (the controller is not part of a normal reload; for developing it)")
    p.add_argument("--lock-timeout", type=float, default=None)

    p = sub.add_parser("attach", help="re-point the renderer at another core (no code reload)")
    common(p)
    renderer_opts(p)
    p.add_argument("--ensure", action="store_true", help="reload instead when the given flags/env/overlay differ from the live "
                   "ones or the code changed since the last reload (what the checks' kit_dev helper uses)")
    p.add_argument("--timeout", type=float, default=900.0)
    allow_degraded_opt(p)
    p.add_argument("--lock-timeout", type=float, default=None)

    p = sub.add_parser("run", help="run a command (a check) against the session, under the Kit lock")
    common(p)
    renderer_opts(p)
    p.add_argument("--reload", action="store_true", help="reload before the command (after code edits)")
    allow_degraded_opt(p)
    p.add_argument("--renderer-arg", action="append", default=[], metavar="ARG",
                   help="a kit_host flag for that reload/attach (repeatable; the check's own helper applies its own)")
    p.add_argument("--timeout", type=float, default=900.0)
    p.add_argument("--lock-timeout", type=float, default=None)
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    head, tail = split_flags(argv)
    args = build_parser().parse_args(head)
    handlers = {"start": cmd_start, "status": cmd_status, "stop": cmd_stop, "logs": cmd_logs, "reload": cmd_reload,
                "attach": cmd_attach, "run": cmd_run}
    try:
        return handlers[args.cmd](args, tail)
    except SessionError as exc:
        print(f"kit_session: {exc}", file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
