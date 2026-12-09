#!/usr/bin/env python3
"""One command: the Valdrada core + the headless Omniverse (Isaac Sim 4.5) renderer, ready for the Python API.

    tools/usd/omniverse/run_omniverse.py            # start both, wait until the renderer is attached, print the address
    tools/usd/omniverse/run_omniverse.py --status   # what is running, and is the renderer attached
    tools/usd/omniverse/run_omniverse.py --stop     # stop the renderer container and the core this script started

What it starts (three processes, ONE port; your script is the third process and uses the same port):

    your script --valdrada API--> core (node, 127.0.0.1:PORT) <--valdrada.render/0-- Kit container (host network)

The script exits 0 once the renderer has said hello to the core, leaving both running in the background, and prints the one
line your script needs (`spatialtwin.Client("127.0.0.1", PORT)`). Re-running it while they run just prints that line again.
Run it from anywhere; it needs only Docker with the NVIDIA runtime, `node`, and the exports in out/usd (see
docs-vitepress/how-to/export-usd.md). Standard library only.

It refuses, with exit code 2 and the fix, to start when: Docker or the image is missing, the exports are missing, another Kit /
Isaac Sim process is running (only one at a time), the GPU is busy (under 8 GiB free), or the port is taken. A stale
/dev/shm/sem.carbonite-sharedmemory left by a Kit that was killed is removed first (Kit then hangs at start-up otherwise).
Exit 1 means it started but did not get a renderer (the container's last log lines are printed).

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
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
IMAGE = "valdrada-omniverse:4.5.0"
VOLUME = "valdrada-omniverse_omni-cache"       # Kit's shader/texture cache: a missing volume means a cold start
CONTAINER = "valdrada-omni-renderer"
STATE_DIR = Path("/tmp/valdrada-omniverse")
STATE_FILE = STATE_DIR / "state.json"
STALE_SHM = Path("/dev/shm/sem.carbonite-sharedmemory")
MIN_FREE_MIB = 8192                            # Isaac Sim with the city stage needs about this much GPU memory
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
    (re.compile(r"sharedmemory|shared memory", re.I), "a stale /dev/shm/sem.carbonite-sharedmemory: stop every Kit, then `sudo rm -f /dev/shm/sem.carbonite-sharedmemory`"),
    (re.compile(r"Connection refused|cannot connect to the core", re.I), "the renderer could not reach the core: is the core still running? (--status)"),
]


class Refuse(Exception):
    """A known failure: printed as `run_omniverse: <message>`, exit code 2 (a start that went wrong is exit code 1)."""


def say(msg: str = "") -> None:
    print(msg, flush=True)


def sh(cmd: list[str], timeout: float = 30.0) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: not found")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{' '.join(cmd[:3])}: timed out after {timeout:.0f} s")


def clock(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


# ------------------------------------------------------------------------------------------------ the core's protocol
def rpc(port: int, method: str, timeout: float = 5.0):
    """One request to the core (docs/api/protocol.md: [u32 length][u8 kind=1][json]); the result, or None if unreachable."""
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
def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state))


def pid_is_core(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        return b"serve.mjs" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False


def container_status() -> str | None:
    """'running', 'exited', ... or None when the container does not exist."""
    r = sh(["docker", "inspect", "-f", "{{.State.Status}}", CONTAINER])
    return r.stdout.strip() if r.returncode == 0 else None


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


# ------------------------------------------------------------------------------------------------ preflight
def preflight(args, state: dict, ours_running: bool) -> None:
    if not shutil.which("docker"):
        raise Refuse("docker is not installed (the renderer runs in a container). See docs-vitepress/how-to/install-and-start.md")
    r = sh(["docker", "image", "inspect", IMAGE])
    if r.returncode != 0:
        why = "the Docker daemon is not reachable (is it running, and are you in the docker group?)" if "daemon" in r.stderr.lower() or "permission" in r.stderr.lower() else f"the image {IMAGE} does not exist"
        raise Refuse(f"{why}. Build it once: docker compose -f tools/usd/omniverse/docker/docker-compose.yml build  ({r.stderr.strip()[:160]})")
    if not args.attach and not shutil.which("node"):
        raise Refuse("node (20 or newer) is not on PATH; the core is a Node process (tools/core/serve.mjs)")

    scene = (REPO / args.scene) if args.scene else REPO / "out/usd/scene.usda"
    needed = [scene] + ([] if args.no_actors else [REPO / "out/usd/vehicles/vehicles.json", REPO / "out/usd/walkers/manifest.json"])
    missing = [str(p.relative_to(REPO)) if p.is_relative_to(REPO) else str(p) for p in needed if not p.is_file()]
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
            clean_stale_shm()
        if not args.force:
            gpu = gpu_table()
            if gpu is None:
                raise Refuse("nvidia-smi does not work: the NVIDIA driver is not usable here (pass --force to try anyway)")
            name, used, total = gpu
            if total - used < MIN_FREE_MIB:
                apps = sh(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader"]).stdout.strip()
                raise Refuse(f"the GPU is busy: {name} has {total - used} MiB free of {total} MiB, Isaac Sim needs about {MIN_FREE_MIB}. "
                             f"Stop what holds it, or pass --force.\n  " + (apps.replace("\n", "\n  ") or "(nvidia-smi lists no compute process: a graphics client or another container)"))


def clean_stale_shm() -> None:
    """No Kit is running, so /dev/shm/sem.carbonite-sharedmemory is a leftover (Kit's fast shutdown skips its cleanup)."""
    say(f"removing the stale {STALE_SHM} (no Kit is running)")
    try:
        STALE_SHM.unlink()
    except PermissionError:     # root made it (the container runs as root; /dev/shm is sticky): remove it from a container
        sh(["docker", "run", "--rm", "--ipc", "host", "--entrypoint", "/bin/rm", IMAGE, "-f", str(STALE_SHM)], timeout=60)
    except FileNotFoundError:
        pass
    if STALE_SHM.exists():
        raise Refuse(f"{STALE_SHM} is stale (no Kit is running) and could not be removed. Run: sudo rm -f {STALE_SHM}")


# ------------------------------------------------------------------------------------------------ start
def start_core(args, state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    log = STATE_DIR / f"core-{args.port}.log"
    env = {k: v for k, v in os.environ.items() if k != "DISPLAY"}
    proc = subprocess.Popen(
        ["node", str(REPO / "tools/core/serve.mjs"), "--port", str(args.port), "--host", "127.0.0.1",
         "--start-lat", "40.80955", "--start-lon", "-73.95905", "--seed", str(args.seed), "--idle-fps", "0"],
        stdout=open(log, "wb"), stderr=subprocess.STDOUT, env=env, cwd=REPO, start_new_session=True)
    state.update(core_pid=proc.pid, port=args.port, core_log=str(log), attached_only=False)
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


def start_container(args) -> None:
    status = container_status()
    if status is not None:
        sh(["docker", "rm", "-f", CONTAINER])      # an exited one from an earlier run: its log is already printed
    cache = "warm" if sh(["docker", "volume", "inspect", VOLUME]).returncode == 0 else "COLD (the cache volume does not exist yet)"
    say(f"renderer: starting container {CONTAINER} (shader cache {cache})")
    kit = ["--host", "127.0.0.1", "--port", str(args.port)]
    if args.scene:
        kit += ["--scene", "/workspace/valdrada/" + args.scene]
    if args.no_actors:
        kit += ["--no-actors"]
    kit += args.kit_args
    cmd = ["docker", "run", "-d", "--name", CONTAINER, "--network", "host", "--runtime", "nvidia", "--ipc", "host", "--shm-size", "8g",
           "-e", "NVIDIA_DRIVER_CAPABILITIES=all", "-e", "OMNI_KIT_ACCEPT_EULA=YES", "-e", "OMNI_KIT_ALLOW_ROOT=1",
           "-v", f"{REPO}:/workspace/valdrada:ro", "-v", f"{VOLUME}:/opt/ov",
           "--entrypoint", "/usr/local/bin/entrypoint.sh", IMAGE,
           "/opt/isaac/bin/python", "/workspace/valdrada/tools/usd/omniverse/valdrada_omni/kit_host.py", *kit]
    r = sh(cmd, timeout=120)
    if r.returncode != 0:
        raise Refuse(f"docker could not start the renderer container: {r.stderr.strip()[:300]}")


def wait_for_renderer(args, t_start: float) -> bool:
    """Follow the container's log until `renderer: ready`, then until the core lists the renderer."""
    say("progress (cold cache: SimulationApp ~15 s, stage open 8-10 min, warm-up ~15 s; a warm start is shorter)")
    logs = subprocess.Popen(["docker", "logs", "-f", CONTAINER], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    lines: queue.Queue = queue.Queue()

    def pump() -> None:
        for raw in logs.stdout:
            lines.put(raw.rstrip())

    threading.Thread(target=pump, daemon=True).start()
    last_print, saw_ready, tail = time.time(), False, []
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
            status = container_status()
            if status != "running":
                return died(status, tail)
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


def died(status: str | None, tail: list[str]) -> bool:
    log = sh(["docker", "logs", "--tail", "40", CONTAINER]).stdout.splitlines() or tail
    text = "\n".join(log)
    cause = next((hint for rx, hint in KNOWN_DEATHS if rx.search(text)), "no known cause matches; read the log below")
    say(f"renderer container is {status or 'gone'} before it attached. Cause: {cause}")
    say("last log lines:\n  " + "\n  ".join(x[:160] for x in log[-15:]))
    return False


def fail(msg: str) -> int:
    print(f"run_omniverse: {msg}", file=sys.stderr, flush=True)
    return 1


def describe(renderers: list, port: int) -> None:
    r = renderers[0]
    size = "x".join(str(v) for v in r["max_size"]) if r.get("max_size") else "unknown"
    say(f"renderer: {r.get('renderer')} {r.get('version') or ''}; outputs {', '.join(r.get('outputs') or [])}; max image {size}"
        f"{'; GPU ' + r['gpu'] if r.get('gpu') else ''}; tier {r.get('tier')}")


def banner(port: int, seconds: float | None) -> None:
    say("")
    say("=" * 78)
    say(f"READY{f' in {clock(seconds)}' if seconds is not None else ''}. Use this address in your script (the only one):")
    say(f"    client = spatialtwin.Client(\"127.0.0.1\", {port})")
    say(f"    client.wait_for_renderer()          # returns at once now")
    say(f"Try it:   cd /tmp && uv run --no-config --no-project --with numpy --with pillow python {REPO}/PythonAPI/examples/omniverse_quickstart.py --port {port}")
    say(f"Logs:     core {STATE_DIR}/core-{port}.log   renderer: docker logs -f {CONTAINER}")
    say(f"Stop:     {Path(__file__).resolve()} --stop")
    say("=" * 78)


def cmd_start(args) -> int:
    t0 = time.time()
    state = load_state()
    port = args.port = args.port or 2000
    status = container_status()
    ours_running = status == "running"
    st = core_status(port)

    if st and st["renderers"] and ours_running:
        describe(st["renderers"], port)
        say("already running.")
        banner(port, None)
        return 0

    preflight(args, state, ours_running)

    if st is None:
        if port_in_use(port):
            raise Refuse(f"port {port} is taken by {who_listens(port)}, and it does not speak the Valdrada protocol. Pick another: --port N")
        if args.attach:
            raise Refuse(f"--attach: no Valdrada core answers on 127.0.0.1:{port}; start one, or drop --attach to start it here")
        say(f"core: starting on 127.0.0.1:{port} (the world takes about 10 s)")
        start_core(args, state)
    elif pid_is_core(state.get("core_pid")) and state.get("port") == port:
        say(f"core: already running on 127.0.0.1:{port} (started by this script)")
    elif args.attach:
        say(f"core: using the one already running on 127.0.0.1:{port} (--attach)")
        state.update(core_pid=None, port=port, attached_only=True)
        save_state(state)
    else:
        raise Refuse(f"a Valdrada core already listens on 127.0.0.1:{port} and this script did not start it. "
                     f"Start only the renderer against it with --attach, or use another port: --port N")

    if st and st["renderers"]:
        raise Refuse(f"a renderer ({st['renderers'][0].get('renderer')}) is already attached to the core on port {port}, "
                     f"but not the one this script runs; stop that first")
    if not ours_running:
        start_container(args)
    ok = wait_for_renderer(args, t0)
    if not ok:
        return 1
    st = core_status(port) or {"renderers": []}
    describe(st["renderers"], port)
    banner(port, time.time() - t0)
    return 0


def cmd_status(args) -> int:
    state = load_state()
    port = args.port if args.port is not None else (state.get("port") or 2000)
    st = core_status(port)
    cstat = container_status()
    pid = state.get("core_pid")
    if st is None:
        say(f"core      : not running on 127.0.0.1:{port}" + (" (port is taken by something else)" if port_in_use(port) else ""))
    else:
        who = f"started by this script, pid {pid}" if pid_is_core(pid) else "not started by this script"
        say(f"core      : {'ready' if st['ready'] else 'LOADING'} on 127.0.0.1:{port} ({who}); log {STATE_DIR}/core-{port}.log")
    if cstat is None:
        say(f"container : {CONTAINER} does not exist")
    else:
        up = sh(["docker", "ps", "--filter", f"name=^{CONTAINER}$", "--format", "{{.Status}}"]).stdout.strip()
        say(f"container : {CONTAINER} {cstat}{f' ({up})' if up else ''}")
    attached = bool(st and st["renderers"])
    if attached:
        describe(st["renderers"], port)
    else:
        say("renderer  : none attached" + (" (the container is still starting: Kit attaches last; rerun the start command to follow it)" if cstat == "running" else ""))
    others = other_kit_processes() if cstat != "running" else []
    say("other Kit : " + ("; ".join(others[:3]) if others else "none"))
    gpu = gpu_table()
    if gpu:
        say(f"GPU       : {gpu[0]}, {gpu[1]} of {gpu[2]} MiB used")
    if STALE_SHM.exists() and cstat != "running" and not others:
        say(f"warning   : stale {STALE_SHM} (removed automatically at the next start)")
    if attached:
        say(f"\nuse: spatialtwin.Client(\"127.0.0.1\", {port})")
    return 0 if attached else 1


def cmd_stop(args) -> int:
    state = load_state()
    did = False
    if container_status() is not None:
        say(f"stopping container {CONTAINER} (Kit gets up to 20 s)")
        sh(["docker", "stop", "-t", "20", CONTAINER], timeout=60)
        log = STATE_DIR / "renderer.log"         # keep the evidence: removing the container deletes its log
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        log.write_text(sh(["docker", "logs", CONTAINER], timeout=60).stdout)
        say(f"renderer log kept in {log}")
        sh(["docker", "rm", "-f", CONTAINER], timeout=60)
        did = True
    pid = state.get("core_pid")
    if pid_is_core(pid):
        say(f"stopping the core (pid {pid})")
        os.kill(pid, signal.SIGTERM)
        for _ in range(50):
            if not pid_is_core(pid):
                break
            time.sleep(0.1)
        else:
            os.kill(pid, signal.SIGKILL)
        did = True
    elif state.get("attached_only"):
        say(f"the core on port {state.get('port')} was not started by this script: left running")
    STATE_FILE.unlink(missing_ok=True)
    say("stopped." if did else "nothing to stop.")
    return 0


def main() -> int:
    argv = sys.argv[1:]
    kit_args: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, kit_args = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog="Flags after `--` go to kit_host.py.")
    ap.add_argument("--port", type=int, default=None, help="the core's API port, the one address your script uses (default 2000)")
    ap.add_argument("--status", action="store_true", help="show what is running and whether the renderer is attached")
    ap.add_argument("--stop", action="store_true", help="stop the renderer container and the core this script started")
    ap.add_argument("--attach", action="store_true", help="start only the renderer, against a core that is already running on --port")
    ap.add_argument("--scene", default=None, help="stage to open, a path inside the repository (default out/usd/scene.usda)")
    ap.add_argument("--no-actors", action="store_true", help="do not draw vehicles and walkers (skips their exports and pools)")
    ap.add_argument("--seed", type=int, default=1, help="the core's random seed (default 1)")
    ap.add_argument("--timeout", type=float, default=1800.0, help="give up waiting for the renderer after this many seconds (default 1800)")
    ap.add_argument("--force", action="store_true", help="skip the GPU-memory check")
    args = ap.parse_args(argv)
    args.kit_args = kit_args
    try:
        if args.stop:
            return cmd_stop(args)
        if args.status:
            return cmd_status(args)
        return cmd_start(args)
    except Refuse as e:
        print(f"run_omniverse: {e}", file=sys.stderr, flush=True)
        return 2
    except KeyboardInterrupt:
        print(f"\nrun_omniverse: interrupted; the core and the container keep running (--status to look, --stop to stop)", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
