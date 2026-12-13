#!/usr/bin/env python3
"""One command: the Valdrada core + the headless Omniverse (Isaac Sim 4.5) renderer, ready for the Python API.

    tools/usd/omniverse/run_omniverse.py            # start both, wait until the renderer is attached, print the address
    tools/usd/omniverse/run_omniverse.py --status   # what is running, and is the renderer attached
    tools/usd/omniverse/run_omniverse.py --stop     # stop the renderer container and the core(s) this script started

What it starts (three processes, ONE port; your script is the third process and uses the same port):

    your script --valdrada API--> core (node, 127.0.0.1:PORT) <--valdrada.render/0-- Kit container (host network)

The script exits 0 once the renderer has said hello to the core, leaving both running in the background, and prints the one
line your script needs (`spatialtwin.Client("127.0.0.1", PORT)`). Re-running it while they run just prints that line again.
Run it from anywhere; it needs only Docker with the NVIDIA runtime, `node`, and the exports in out/usd (see
docs-vitepress/how-to/export-usd.md). Standard library only.

It refuses, with exit code 2 and the fix, to start when: Docker or the image is missing, the exports are missing, another Kit /
Isaac Sim process is running (only one at a time), the GPU is busy (under 8 GiB free), the port is taken, or --scene is not a
file inside the repository. Kit hangs at start-up on a /dev/shm/sem.carbonite-sharedmemory left by a Kit that was killed; it is
removed only when no process holds it (a root scan through the image reads every process's mappings). When that cannot be
proven the start is refused, and `--clean-shm` is how you say "no Kit is running, delete it".
Exit 1 means it started but did not get a renderer (the container's last log lines are printed).

Exit codes. Start: 0 ready (or already running), 1 started but no renderer, 2 refused, 128+N interrupted by signal N (130 Ctrl-C,
143 SIGTERM; the core and container keep running). --status: 0 a renderer is attached, 1 none is (the lines say why), 2 refused.
--stop: 0 done (also "nothing to stop"), 2 refused. --status and --stop cannot be combined.

The container is labelled valdrada.launcher=1 and valdrada.launcher.port=PORT. While it runs, a different --port is refused (it
would orphan the container's core): --stop first. --stop touches only a container with that label and only a core whose command
line is `serve.mjs --port N` for an N this script recorded; anything else is reported and left alone. State and logs live in
$TMPDIR/valdrada-omniverse-<uid> (mode 0700): core-PORT-<time>.log, and renderer-<time>.log saved before a container is removed.

Starting the container accepts NVIDIA's Omniverse licence agreement for you (OMNI_KIT_ACCEPT_EULA=YES), as the docs' docker
command does. Flags after `--` go to kit_host.py (`-- --subframes 1`).
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
IMAGE = "valdrada-omniverse:4.5.0"
VOLUME = "valdrada-omniverse_omni-cache"       # Kit's shader/texture cache: a missing volume means a cold start
CONTAINER = "valdrada-omni-renderer"
LABEL = "valdrada.launcher"                    # on the container this script starts: the only one --stop may stop
LABEL_PORT = "valdrada.launcher.port"          # the core port the container's Kit attaches to
LABEL_STREAM = "valdrada.launcher.stream"      # 1 when the container was started with --stream (the stage it opened)
DEFAULT_PORT = 2000
STATE_DIR = Path(tempfile.gettempdir()) / f"valdrada-omniverse-{os.getuid()}"     # per user: another user's files are never touched
STALE_SHM = Path("/dev/shm/sem.carbonite-sharedmemory")
MIN_FREE_MIB = 8192                            # Isaac Sim with the city stage needs about this much GPU memory
STREAM_SCENE = "out/usd_full/scene_full.usda"  # what --stream opens: every near tile and far cell as an unloaded payload
START_LAT, START_LON = 40.80955, -73.95905      # the core's default start: W 120th St & Amsterdam Ave
KIT_PROCESS = re.compile(r"kit_host\.py|/isaac/bin/python|isaac-sim|isaacsim|omni\.isaac\.sim|/kit/kit\b")
PROGRESS = re.compile(r"^\[m0\] (starting SimulationApp|SimulationApp ready|stage\s+:(?!.*(loader reports|assets loading))|"
                      r"semantic\s+:|ground\s+:|look\s+:|capture\s+:|renderer\s+:)")
READY = re.compile(r"^\[m0\] renderer\s+: ready, attaching to")
# a log line the container prints just before it dies -> what to do about it
KNOWN_DEATHS = [
    (re.compile(r"MISSING; run tools/usd/compose_scene\.py"), "the stage out/usd/scene.usda (or the --scene path) does not exist: build the exports, docs-vitepress/how-to/export-usd.md"),
    (re.compile(r"cannot be run as the root user"), "Kit refused to run as root: the container needs OMNI_KIT_ALLOW_ROOT=1 (this script sets it; a hand-written docker run must too)"),
    (re.compile(r"libgomp|ImportError"), "the image is incomplete: docker compose -f tools/usd/omniverse/docker/docker-compose.yml build"),
    (re.compile(r"psodb::Context"), "Kit's cache path is unwritable: the volume " + VOLUME + " must be mounted at /opt/ov"),
    (re.compile(r"OUT_OF_DEVICE_MEMORY|out of memory|CUDA error", re.I), "the GPU ran out of memory: another process holds it (nvidia-smi); stop it and run again"),
    (re.compile(r"sharedmemory|shared memory", re.I), "a stale /dev/shm/sem.carbonite-sharedmemory: stop every Kit, then run again with --clean-shm"),
    (re.compile(r"Connection refused|cannot connect to the core", re.I), "the renderer could not reach the core: is the core still running? (--status)"),
]


class Refuse(Exception):
    """A known failure: printed as `run_omniverse: <message>`, exit code 2 (a start that went wrong is exit code 1)."""


def say(msg: str = "") -> None:
    print(msg, flush=True)


def sh(cmd: list[str], timeout: float = 30.0, merge_stderr: bool = False) -> subprocess.CompletedProcess:
    """Run a command, never raising: not found is 127, a timeout 124. merge_stderr interleaves stderr into stdout (container logs)."""
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merge_stderr else subprocess.PIPE,
                              text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: not found")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{' '.join(cmd[:3])}: timed out after {timeout:.0f} s")


def clock(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


# ------------------------------------------------------------------------------------------------ the core's protocol
def rpc(port: int, method: str, timeout: float = 5.0):
    """One request to the core (docs-vitepress/reference/wire-protocol.md: [u32 length][u8 kind=1][json]); the result, or None if unreachable."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.settimeout(timeout)
            body = json.dumps({"id": 1, "method": method, "params": {}}).encode()
            s.sendall(struct.pack(">IB", len(body) + 1, 1) + body)
            while True:
                head = b""
                while len(head) < 5:
                    chunk = s.recv(5 - len(head))
                    if not chunk:
                        return None
                    head += chunk
                n, kind = struct.unpack(">IB", head)
                payload = b""
                while len(payload) < n - 1:
                    chunk = s.recv(n - 1 - len(payload))
                    if not chunk:
                        return None
                    payload += chunk
                if kind == 1:
                    msg = json.loads(payload)
                    if msg.get("id") == 1:
                        return msg.get("result")
    except (OSError, ValueError):
        return None


def core_status(port: int) -> dict | None:
    """{'ready': bool, 'renderers': [...]} when a Valdrada core answers on the port, else None."""
    st = rpc(port, "server.status")
    if not isinstance(st, dict) or "server_version" not in st:
        return None
    renderers = []
    if st.get("ready"):
        info = rpc(port, "server.info", timeout=10.0)
        renderers = (info or {}).get("renderer") or []
    return {"ready": bool(st.get("ready")), "renderers": renderers, "uptime": st.get("uptime")}


def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) == 0


def who_listens(port: int) -> str:
    out = sh(["ss", "-ltnp", f"sport = :{port}"]).stdout.strip().splitlines()
    return out[-1].strip() if len(out) > 1 else "an unknown process"


# ------------------------------------------------------------------------------------------------ state of what we started
def state_file() -> Path:
    return STATE_DIR / "state.json"


def ensure_state_dir() -> Path:
    """The per-user state directory, created 0700; refused when it is a symlink or belongs to someone else."""
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = STATE_DIR.lstat()
    if STATE_DIR.is_symlink() or st.st_uid != os.getuid():
        raise Refuse(f"{STATE_DIR} is not yours (owner uid {st.st_uid}); remove it or point TMPDIR somewhere of your own")
    if st.st_mode & 0o077:
        os.chmod(STATE_DIR, 0o700)
    return STATE_DIR


def load_state() -> dict:
    """{'cores': {'<port>': {core_pid, core_log, attached_only}}, 'last_port': N}; empty when there is none."""
    try:
        state = json.loads(state_file().read_text())
    except (OSError, ValueError):
        return {"cores": {}}
    if not isinstance(state, dict) or not isinstance(state.get("cores"), dict):
        return {"cores": {}}
    return state


def save_state(state: dict) -> None:
    ensure_state_dir()
    tmp = state_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    os.replace(tmp, state_file())


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def new_log_path(prefix: str) -> Path:
    """STATE_DIR/<prefix>-<time>.log, never an existing file (a second run in the same second gets -1, -2, ...)."""
    ensure_state_dir()
    base = f"{prefix}-{stamp()}"
    path, n = STATE_DIR / f"{base}.log", 0
    while path.exists():
        n += 1
        path = STATE_DIR / f"{base}-{n}.log"
    return path


def pid_is_core(pid: int | None, port: int) -> bool:
    """True only when the process is `... serve.mjs --port PORT ...` (a reused pid, or another core, is not ours to signal)."""
    if not pid:
        return False
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    if not any(Path(a.decode("utf-8", "replace")).name == "serve.mjs" for a in argv):
        return False
    want = str(port).encode()
    return any(a == b"--port" and i + 1 < len(argv) and argv[i + 1] == want or a == b"--port=" + want for i, a in enumerate(argv))


def container_info() -> dict | None:
    """{'status': 'running'|'exited'|..., 'ours': bool (carries the launcher label), 'port': int|None}; None when it does not exist."""
    fmt = '{{.State.Status}}|{{index .Config.Labels "%s"}}|{{index .Config.Labels "%s"}}|{{index .Config.Labels "%s"}}' % (LABEL, LABEL_PORT, LABEL_STREAM)
    r = sh(["docker", "inspect", "-f", fmt, CONTAINER])
    if r.returncode != 0:
        return None
    status, ours, port, stream = (r.stdout.strip().split("|") + ["", "", "", ""])[:4]
    return {"status": status, "ours": ours == "1", "port": int(port) if port.isdigit() else None, "stream": stream == "1"}


def save_container_log() -> Path:
    """The container's whole log in a new timestamped file; refuses (keeping the container) when docker cannot produce it."""
    r = sh(["docker", "logs", CONTAINER], timeout=60, merge_stderr=True)
    if r.returncode != 0:
        raise Refuse(f"could not save the log of {CONTAINER} ({(r.stderr or r.stdout).strip()[:160]}); not removing the container. Read it: docker logs {CONTAINER}")
    path = new_log_path("renderer")
    path.write_text(r.stdout)
    return path


def other_kit_processes() -> list[str]:
    """Kit / Isaac Sim processes on this machine (a container's processes are visible here too), minus this script's own."""
    mine = {os.getpid(), os.getppid()}
    found = []
    for p in Path("/proc").iterdir():
        if not p.name.isdigit() or int(p.name) in mine:
            continue
        try:
            cmd = (p / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").strip()
        except OSError:
            continue
        if cmd and KIT_PROCESS.search(cmd) and "run_omniverse" not in cmd:
            found.append(f"pid {p.name}: {cmd[:110]}")
    return found


def other_kit_containers() -> list[str]:
    r = sh(["docker", "ps", "--filter", f"ancestor={IMAGE}", "--format", "{{.Names}}"])
    return [n for n in r.stdout.split() if n != CONTAINER]


def gpu_table() -> tuple[str, int, int] | None:
    r = sh(["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"])
    if r.returncode != 0 or not r.stdout.strip():
        return None
    name, used, total = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
    return name, int(used), int(total)


def resolve_scene(args) -> Path:
    """The stage as an absolute path inside the repository (the container mounts only the repository); symlinks are followed first."""
    root = REPO.resolve()
    scene = Path(args.scene) if args.scene else Path(STREAM_SCENE if args.stream else "out/usd/scene.usda")
    scene = (scene if scene.is_absolute() else root / scene).resolve()
    if not scene.is_relative_to(root):
        raise Refuse(f"--scene {args.scene}: {scene} is outside the repository {root}; the container sees only the repository. "
                     f"Put the stage under it (a path relative to the repository, or an absolute path inside it)")
    if not args.stream and scene.name.startswith("scene_full"):
        raise Refuse(f"{scene.name} is the whole-city master (thousands of tile payloads): without --stream Kit would load every "
                     f"one of them and run out of memory. Add --stream, or open a 24-tile stage (out/usd/scene.usda)")
    return scene


# ------------------------------------------------------------------------------------------------ preflight
def preflight(args, ours_running: bool) -> None:
    if not shutil.which("docker"):
        raise Refuse("docker is not installed (the renderer runs in a container). See docs-vitepress/how-to/install-and-start.md")
    r = sh(["docker", "image", "inspect", IMAGE])
    if r.returncode != 0:
        why = "the Docker daemon is not reachable (is it running, and are you in the docker group?)" if "daemon" in r.stderr.lower() or "permission" in r.stderr.lower() else f"the image {IMAGE} does not exist"
        raise Refuse(f"{why}. Build it once: docker compose -f tools/usd/omniverse/docker/docker-compose.yml build  ({r.stderr.strip()[:160]})")
    if not args.attach and not shutil.which("node"):
        raise Refuse("node (20 or newer) is not on PATH; the core is a Node process (tools/core/serve.mjs)")

    root = REPO.resolve()
    scene = resolve_scene(args)
    needed = [scene] + ([] if args.no_actors else [root / "out/usd/vehicles/vehicles.json", root / "out/usd/walkers/manifest.json"])
    missing = [str(p.relative_to(root)) for p in needed if not p.is_file()]
    if missing:
        raise Refuse(f"missing exports: {', '.join(missing)}. Build them first (docs-vitepress/how-to/export-usd.md), "
                     f"or add --no-actors to render without vehicles and walkers.")

    if not ours_running:
        procs = other_kit_processes()
        boxes = other_kit_containers()
        if procs or boxes:
            raise Refuse("another Kit / Isaac Sim is running; only one at a time fits this machine. Stop it (or wait for it) and run again:\n  "
                         + "\n  ".join([f"container {b}  -> docker rm -f {b}" for b in boxes] + procs[:5]))
        if STALE_SHM.exists():
            clean_stale_shm(args.clean_shm)
        if not args.force:
            gpu = gpu_table()
            if gpu is None:
                raise Refuse("nvidia-smi does not work: the NVIDIA driver is not usable here (pass --force to try anyway)")
            name, used, total = gpu
            if total - used < MIN_FREE_MIB:
                apps = sh(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader"]).stdout.strip()
                raise Refuse(f"the GPU is busy: {name} has {total - used} MiB free of {total} MiB, Isaac Sim needs about {MIN_FREE_MIB}. "
                             f"Stop what holds it, or pass --force.\n  " + (apps.replace("\n", "\n  ") or "(nvidia-smi lists no compute process: a graphics client or another container)"))


def shm_holders(proc_root: Path = Path("/proc")) -> tuple[list[str], int]:
    """(pids whose memory maps STALE_SHM, number of processes whose maps this user may not read). A Kit maps its semaphore."""
    holders, unreadable = [], 0
    for p in proc_root.iterdir():
        if not p.name.isdigit():
            continue
        try:
            maps = (p / "maps").read_text(errors="replace")
        except (FileNotFoundError, ProcessLookupError):
            continue                                   # exited meanwhile: holds nothing
        except OSError:
            unreadable += 1
            continue
        if str(STALE_SHM) in maps:
            holders.append(p.name)
    return holders, unreadable


def shm_root_scan() -> tuple[bool, list[str]]:
    """The same scan as root over the host's processes, through the image (--pid host). (complete, holders)."""
    script = ('for p in /proc/[0-9]*; do cat "$p/maps" >/dev/null 2>&1 || { [ -e "$p" ] && echo "UNREADABLE ${p#/proc/}"; continue; }; '
              f'grep -q {STALE_SHM.name} "$p/maps" 2>/dev/null && echo "HELD ${{p#/proc/}}"; done; echo SCAN-OK')
    r = sh(["docker", "run", "--rm", "--pid", "host", "--ipc", "host", "--cap-add", "SYS_PTRACE", "--entrypoint", "/bin/sh", IMAGE, "-c", script], timeout=120)
    lines = r.stdout.splitlines()
    held = [ln.split()[1] for ln in lines if ln.startswith("HELD ")]
    complete = r.returncode == 0 and "SCAN-OK" in lines and not any(ln.startswith("UNREADABLE ") for ln in lines)
    return complete, held


def clean_stale_shm(explicit: bool, proc_root: Path = Path("/proc")) -> None:
    """Remove /dev/shm/sem.carbonite-sharedmemory (Kit hangs on a leftover) only when no process holds it, or when `explicit`
    (--clean-shm). A holder that is seen is never overridden."""
    def held(pids: list[str]) -> Refuse:
        return Refuse(f"{STALE_SHM} is held by pid {', '.join(pids[:5])}: a Kit is running (see --status); not removing it")

    holders, unreadable = shm_holders(proc_root)
    if holders:
        raise held(holders)
    proven = unreadable == 0
    if not proven and not explicit:
        proven, holders = shm_root_scan()
        if holders:
            raise held(holders)
    if not proven and not explicit:
        raise Refuse(f"{STALE_SHM} exists and this script cannot prove that no Kit holds it (it cannot read every process's memory map: "
                     f"{unreadable} processes are not yours, and the root scan through the image did not complete). Deleting a live Kit's "
                     f"semaphore breaks it. If you know no Kit is running, run again with --clean-shm")
    say(f"removing {STALE_SHM} ({'--clean-shm' if explicit and not proven else 'no process holds it'})")
    try:
        STALE_SHM.unlink()
    except PermissionError:     # root made it (the container runs as root; /dev/shm is sticky): remove it from a container
        sh(["docker", "run", "--rm", "--ipc", "host", "--entrypoint", "/bin/rm", IMAGE, "-f", str(STALE_SHM)], timeout=60)
    except FileNotFoundError:
        pass
    if STALE_SHM.exists():
        raise Refuse(f"{STALE_SHM} could not be removed. Run: sudo rm -f {STALE_SHM}")


# ------------------------------------------------------------------------------------------------ start
def start_core(args, state: dict) -> None:
    log = new_log_path(f"core-{args.port}")
    env = {k: v for k, v in os.environ.items() if k != "DISPLAY"}
    with open(log, "wb") as out:
        proc = subprocess.Popen(
            ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", "127.0.0.1",
             "--start-lat", str(START_LAT if args.start_lat is None else args.start_lat),
             "--start-lon", str(START_LON if args.start_lon is None else args.start_lon), "--seed", str(args.seed), "--idle-fps", "0"],
            stdout=out, stderr=subprocess.STDOUT, env=env, cwd=REPO, start_new_session=True)
    state["cores"][str(args.port)] = {"core_pid": proc.pid, "core_log": str(log), "attached_only": False}
    state["last_port"] = args.port
    save_state(state)
    t0 = time.time()
    while time.time() - t0 < 240:
        if proc.poll() is not None:
            tail = log.read_text(errors="replace").strip().splitlines()[-8:]
            raise SystemExit(fail(f"the core exited with code {proc.returncode} before it was ready:\n  " + "\n  ".join(tail)))
        st = core_status(args.port)
        if st and st["ready"]:
            say(f"[{clock(time.time() - t0)}] core: ready on 127.0.0.1:{args.port} (log {log})")
            return
        time.sleep(1.0)
    raise SystemExit(fail(f"the core did not become ready in 240 s (log {log})"))


def docker_run_cmd(args, scene: Path) -> list[str]:
    kit = ["--host", "127.0.0.1", "--port", str(args.port)]
    if args.scene:
        kit += ["--scene", "/workspace/valdrada/" + scene.relative_to(REPO.resolve()).as_posix()]
    if args.stream:
        kit += ["--stream"]
    if args.no_actors:
        kit += ["--no-actors"]
    kit += args.kit_args
    return ["docker", "run", "-d", "--name", CONTAINER, "--label", f"{LABEL}=1", "--label", f"{LABEL_PORT}={args.port}",
            "--label", f"{LABEL_STREAM}={1 if args.stream else 0}",
            "--network", "host", "--runtime", "nvidia", "--ipc", "host", "--shm-size", "8g",
            "-e", "NVIDIA_DRIVER_CAPABILITIES=all", "-e", "OMNI_KIT_ACCEPT_EULA=YES", "-e", "OMNI_KIT_ALLOW_ROOT=1",
            "-v", f"{REPO}:/workspace/valdrada:ro", "-v", f"{VOLUME}:/opt/ov",
            "--entrypoint", "/usr/local/bin/entrypoint.sh", IMAGE,
            "/opt/isaac/bin/python", "/workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py", *kit]


def start_container(args, scene: Path, info: dict | None) -> None:
    if info is not None:                           # an exited one of ours from an earlier run: keep its log, then remove it
        path = save_container_log()
        say(f"renderer: the previous container's log is kept in {path}")
        sh(["docker", "rm", "-f", CONTAINER])
    cache = "warm" if sh(["docker", "volume", "inspect", VOLUME]).returncode == 0 else "COLD (the cache volume does not exist yet)"
    say(f"renderer: starting container {CONTAINER} (shader cache {cache})")
    r = sh(docker_run_cmd(args, scene), timeout=120)
    if r.returncode != 0:
        raise Refuse(f"docker could not start the renderer container: {r.stderr.strip()[:300]}")


class Interrupted(Exception):
    """SIGINT or SIGTERM reached the launcher."""

    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


def _on_signal(signum, frame) -> None:
    raise Interrupted(signum)


def install_signal_handlers() -> None:
    """SIGTERM would otherwise kill the launcher at once and orphan its `docker logs -f` follower."""
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)


def wait_for_renderer(args, t_start: float) -> bool:
    """Follow the container's log (only what it prints from `t_start` on) until `renderer: ready`, then until the core lists the renderer."""
    since = f"{t_start:.3f}"
    saw_ready, tail = False, []
    earlier = sh(["docker", "logs", "--until", since, CONTAINER], timeout=60, merge_stderr=True).stdout.splitlines()
    if earlier:                                    # re-run while it starts: what it had already done, without replaying it as news
        saw_ready = any(READY.match(x) for x in earlier)
        done = [x for x in earlier if PROGRESS.match(x)]
        say(f"already under way before this run: {done[-1][5:].strip()[:150] if done else earlier[-1][:150]}")
    say("progress (cold cache: SimulationApp ~15 s, stage open 8-10 min, warm-up ~15 s; a warm start is shorter)")
    logs = subprocess.Popen(["docker", "logs", "-f", "--since", since, CONTAINER], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    lines: queue.Queue = queue.Queue()

    def pump() -> None:
        for raw in logs.stdout:
            lines.put(raw.rstrip())

    threading.Thread(target=pump, daemon=True).start()
    last_print = time.time()
    deadline = t_start + args.timeout
    try:
        while time.time() < deadline:
            try:
                while True:
                    line = lines.get(timeout=1.0)
                    tail = (tail + [line])[-40:]
                    if PROGRESS.match(line):
                        say(f"[{clock(time.time() - t_start)}] {line[5:].strip()[:150]}")
                        last_print = time.time()
                    if READY.match(line):
                        saw_ready = True
            except queue.Empty:
                pass
            info = container_info()
            if not info or info["status"] != "running":
                return died(info["status"] if info else None, tail)
            if saw_ready:
                st = core_status(args.port)
                if st and st["renderers"]:
                    return True
            elif time.time() - last_print > 30:
                last_print = time.time()
                say(f"[{clock(time.time() - t_start)}] still starting (Kit is loading the stage; no news is normal): "
                    f"{(tail[-1] if tail else '')[:100]}")
        say(f"timed out after {args.timeout:.0f} s without a renderer; it may still come up (--status). Raise --timeout or read: docker logs -f {CONTAINER}")
        return False
    finally:
        logs.terminate()
        try:
            logs.wait(timeout=5)
        except subprocess.TimeoutExpired:
            logs.kill()
            logs.wait()


def died(status: str | None, tail: list[str]) -> bool:
    log = sh(["docker", "logs", "--tail", "40", CONTAINER], merge_stderr=True).stdout.splitlines() or tail
    text = "\n".join(log)
    cause = next((hint for rx, hint in KNOWN_DEATHS if rx.search(text)), "no known cause matches; read the log below")
    say(f"renderer container is {status or 'gone'} before it attached. Cause: {cause}")
    say("last log lines:\n  " + "\n  ".join(x[:160] for x in log[-15:]))
    say(f"(the whole log is saved when the container is removed by the next start or by --stop; until then: docker logs {CONTAINER})")
    return False


def fail(msg: str) -> int:
    print(f"run_omniverse: {msg}", file=sys.stderr, flush=True)
    return 1


def describe(renderers: list, port: int) -> None:
    r = renderers[0]
    size = "x".join(str(v) for v in r["max_size"]) if r.get("max_size") else "unknown"
    say(f"renderer: {r.get('renderer')} {r.get('version') or ''}; outputs {', '.join(r.get('outputs') or [])}; max image {size}"
        f"{'; GPU ' + r['gpu'] if r.get('gpu') else ''}; tier {r.get('tier')}")


def banner(port: int, seconds: float | None, core_log: str | None = None) -> None:
    say("")
    say("=" * 78)
    say(f"READY{f' in {clock(seconds)}' if seconds is not None else ''}. Use this address in your script (the only one):")
    say(f"    client = spatialtwin.Client(\"127.0.0.1\", {port})")
    say(f"    client.wait_for_renderer()          # returns at once now")
    say(f"Try it:   cd /tmp && uv run --no-config --no-project --with numpy --with pillow python {REPO}/PythonAPI/examples/omniverse_quickstart.py --port {port}")
    say(f"Logs:     {'core ' + core_log + '   ' if core_log else ''}renderer: docker logs -f {CONTAINER}")
    say(f"Stop:     {Path(__file__).resolve()} --stop")
    say("=" * 78)


def refuse_start_ignored(args, why: str) -> None:
    """--start-lat/--start-lon only place a core this run starts: asking for one against a running core would be ignored."""
    if args.start_lat is not None or args.start_lon is not None:
        raise Refuse(f"--start-lat/--start-lon would be ignored: {why}, so its position stays where it is. "
                     f"Run `{Path(__file__).name} --stop` first (or drop the flags)")


def cmd_start(args) -> int:
    t0 = time.time()
    scene = resolve_scene(args)
    state = load_state()
    info = container_info()
    if info and not info["ours"]:
        raise Refuse(f"a container named {CONTAINER} ({info['status']}) exists and was not started by this script (no {LABEL} label), "
                     f"so it is left alone. Remove or rename it: docker rm -f {CONTAINER}")
    ours_running = bool(info and info["status"] == "running")
    if ours_running:
        if info["port"] is None:
            raise Refuse(f"the running container {CONTAINER} has no {LABEL_PORT} label, so its core port is unknown. Stop it: {Path(__file__).name} --stop")
        if args.port is not None and args.port != info["port"]:
            raise Refuse(f"the renderer container {CONTAINER} is running against port {info['port']}; starting on --port {args.port} would "
                         f"leave it and its core orphaned. Run `{Path(__file__).name} --stop` first, or use --port {info['port']}")
        if bool(info["stream"]) != bool(args.stream):
            raise Refuse(f"the running renderer container was started {'with' if info['stream'] else 'without'} --stream and this run asks "
                         f"{'with' if args.stream else 'without'} it, so it would keep the {'whole-city' if info['stream'] else '24-tile'} stage. "
                         f"Run `{Path(__file__).name} --stop` first")
        args.port = info["port"]
    port = args.port = args.port or DEFAULT_PORT
    st = core_status(port)

    if st and st["renderers"] and ours_running:
        refuse_start_ignored(args, "the stack is already running")
        describe(st["renderers"], port)
        say("already running.")
        banner(port, None, state["cores"].get(str(port), {}).get("core_log"))
        return 0

    preflight(args, ours_running)

    entry = state["cores"].get(str(port), {})
    if st is None:
        if port_in_use(port):
            raise Refuse(f"port {port} is taken by {who_listens(port)}, and it does not speak the Valdrada protocol. Pick another: --port N")
        if args.attach:
            raise Refuse(f"--attach: no Valdrada core answers on 127.0.0.1:{port}; start one, or drop --attach to start it here")
        say(f"core: starting on 127.0.0.1:{port} (the world takes about 10 s)")
        start_core(args, state)
    elif pid_is_core(entry.get("core_pid"), port):
        refuse_start_ignored(args, f"the core on port {port} is already running")
        say(f"core: already running on 127.0.0.1:{port} (started by this script)")
    elif args.attach:
        refuse_start_ignored(args, "--attach uses a core that is already running")
        say(f"core: using the one already running on 127.0.0.1:{port} (--attach)")
        state["cores"][str(port)] = {"core_pid": None, "core_log": None, "attached_only": True}
        state["last_port"] = port
        save_state(state)
    else:
        raise Refuse(f"a Valdrada core already listens on 127.0.0.1:{port} and this script did not start it. "
                     f"Start only the renderer against it with --attach, or use another port: --port N")

    if st and st["renderers"]:
        raise Refuse(f"a renderer ({st['renderers'][0].get('renderer')}) is already attached to the core on port {port}, "
                     f"but not the one this script runs; stop that first")
    if not ours_running:
        start_container(args, scene, info)
    ok = wait_for_renderer(args, t0)
    if not ok:
        return 1
    st = core_status(port) or {"renderers": []}
    describe(st["renderers"], port)
    banner(port, time.time() - t0, state["cores"].get(str(port), {}).get("core_log"))
    return 0


def cmd_status(args) -> int:
    state = load_state()
    info = container_info()
    ours = bool(info and info["ours"])
    port = args.port
    if port is None:
        port = (info["port"] if ours else None) or state.get("last_port") or DEFAULT_PORT
    entry = state["cores"].get(str(port), {})
    st = core_status(port)
    say(f"port      : {port}")
    if st is None:
        say(f"core      : not running on 127.0.0.1:{port}" + (" (the port is taken by something else)" if port_in_use(port) else ""))
    else:
        pid = entry.get("core_pid")
        if pid_is_core(pid, port):
            who = f"started by this script, pid {pid}; log {entry.get('core_log')}"
        elif entry.get("attached_only"):
            who = "not started by this script (--attach)"
        else:
            who = "not started by this script"
        say(f"core      : {'ready' if st['ready'] else 'LOADING'} on 127.0.0.1:{port} ({who})")
    if info is None:
        say(f"container : {CONTAINER} does not exist")
    elif not ours:
        say(f"container : {CONTAINER} {info['status']}, but not started by this script (no {LABEL} label): --stop leaves it alone")
    else:
        up = sh(["docker", "ps", "--filter", f"name=^{CONTAINER}$", "--format", "{{.Status}}"]).stdout.strip()
        say(f"container : {CONTAINER} {info['status']}{f' ({up})' if up else ''}; Kit attaches to port {info['port']}")
        if info["status"] == "running" and info["port"] != port:
            say(f"warning   : the container serves port {info['port']}, not {port}")
    running = bool(info and info["status"] == "running")
    attached = bool(st and st["renderers"])
    if attached:
        describe(st["renderers"], port)
    else:
        say("renderer  : none attached" + (" (the container is still starting: Kit attaches last; rerun the start command to follow it)" if running and ours else ""))
    others = other_kit_processes() if not running else []
    say("other Kit : " + ("; ".join(others[:3]) if others else "none"))
    gpu = gpu_table()
    if gpu:
        say(f"GPU       : {gpu[0]}, {gpu[1]} of {gpu[2]} MiB used")
    if STALE_SHM.exists() and not running and not others:
        say(f"warning   : {STALE_SHM} exists with no Kit seen; the next start deletes it only if provably unheld, else needs --clean-shm")
    if attached:
        say(f"\nuse: spatialtwin.Client(\"127.0.0.1\", {port})")
    say(f"result    : {'ATTACHED, exit 0' if attached else 'NOT ATTACHED, exit 1'}")
    return 0 if attached else 1


def stop_core(pid: int, port: int) -> None:
    os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        if not pid_is_core(pid, port):
            return
        time.sleep(0.1)
    if pid_is_core(pid, port):
        os.kill(pid, signal.SIGKILL)


def cmd_stop(args) -> int:
    state = load_state()
    did = False
    info = container_info()
    if info is None:
        pass
    elif not info["ours"]:
        say(f"container {CONTAINER} ({info['status']}) was not started by this script (no {LABEL} label): left alone")
    elif args.port is not None and info["port"] != args.port:
        say(f"container {CONTAINER} runs against port {info['port']}, not {args.port}: left running")
    else:
        say(f"stopping container {CONTAINER} (Kit gets up to 20 s)")
        sh(["docker", "stop", "-t", "20", CONTAINER], timeout=60)
        path = save_container_log()               # keep the evidence: removing the container deletes its log
        say(f"renderer log kept in {path}")
        sh(["docker", "rm", "-f", CONTAINER], timeout=60)
        did = True
    for key in ([str(args.port)] if args.port is not None else list(state["cores"])):
        entry = state["cores"].get(key)
        if entry is None:
            continue
        pid, port = entry.get("core_pid"), int(key)
        if pid_is_core(pid, port):
            say(f"stopping the core on port {port} (pid {pid})")
            stop_core(pid, port)
            did = True
        elif entry.get("attached_only"):
            say(f"the core on port {port} was not started by this script: left running")
        elif pid:
            say(f"pid {pid}, recorded as the core on port {port}, is gone or is not `serve.mjs --port {port}`: not signalling it")
        del state["cores"][key]
    if state["cores"]:
        save_state(state)
    else:
        state_file().unlink(missing_ok=True)
    say("stopped." if did else "nothing to stop.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog="Flags after `--` go to kit_host.py. "
                                 "Exit codes: start 0 ready, 1 no renderer, 2 refused, 128+N signal N; --status 0 attached, 1 not, 2 refused; --stop 0 done, 2 refused.")
    ap.add_argument("--port", type=int, default=None, help=f"the core's API port, the one address your script uses (default {DEFAULT_PORT}; a running container's own port)")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--status", action="store_true", help="show what is running and whether the renderer is attached (exit 0 attached, 1 not)")
    what.add_argument("--stop", action="store_true", help="stop the renderer container and the core(s) this script started (only those)")
    ap.add_argument("--attach", action="store_true", help="start only the renderer, against a core that is already running on --port")
    ap.add_argument("--scene", default=None, help="stage to open, a file inside the repository (default out/usd/scene.usda)")
    ap.add_argument("--no-actors", action="store_true", help="do not draw vehicles and walkers (skips their exports and pools)")
    ap.add_argument("--seed", type=int, default=1, help="the core's random seed (default 1)")
    ap.add_argument("--stream", action="store_true",
                    help="whole-city mode: open out/usd_full/scene_full.usda (--scene overrides) with no tile loaded and let the "
                         "renderer load and unload 512 m tile payloads round the cameras (tools/usd/omniverse/valdrada_omni/stream.py); "
                         "without it the static 24-tile stage opens, as before")
    ap.add_argument("--start-lat", type=float, default=None, help="the core's start latitude (default 40.80955, W 120th St & Amsterdam Ave); "
                    "refused when the core is already running (it cannot move it)")
    ap.add_argument("--start-lon", type=float, default=None, help="the core's start longitude (default -73.95905); any point of the city with --stream")
    ap.add_argument("--timeout", type=float, default=1800.0, help="give up waiting for the renderer after this many seconds (default 1800)")
    ap.add_argument("--force", action="store_true", help="skip the GPU-memory check")
    ap.add_argument("--clean-shm", action="store_true", help="delete /dev/shm/sem.carbonite-sharedmemory even when this script cannot prove "
                    "no Kit holds it (you assert no Kit is running; a holder it can see still refuses)")
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    kit_args: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, kit_args = argv[:i], argv[i + 1:]
    args = build_parser().parse_args(argv)
    args.kit_args = kit_args
    install_signal_handlers()
    try:
        if args.stop:
            return cmd_stop(args)
        if args.status:
            return cmd_status(args)
        return cmd_start(args)
    except Refuse as e:
        print(f"run_omniverse: {e}", file=sys.stderr, flush=True)
        return 2
    except Interrupted as e:
        print(f"\nrun_omniverse: interrupted by {signal.Signals(e.signum).name}; the core and the container keep running "
              f"(--status to look, --stop to stop)", file=sys.stderr, flush=True)
        return 128 + e.signum


if __name__ == "__main__":
    sys.exit(main())
