# The Python API on the headless core: docs/reference/wire-protocol.md on a TCP port, answered by sim/api/bridge.py
# running against core/api/session.py.
#
#   python core/serve.py [--port 2000] [--host 127.0.0.1] [--start-lat 40.80955 --start-lon -73.95905]
#        [--time day|golden|dusk|night] [--res 1280x720] [--quality high|medium] [--pedestrians photoreal|procedural]
#        [--seed 1] [--idle-fps 0] [--verbose] [--log <file>]

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import signal
import sys
import time
from urllib.parse import urlencode

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


def _opt(argv: list[str], name: str, default: str | None = None) -> str | None:
    prefix = "--" + name + "="
    for a in argv:
        if a.startswith(prefix):
            return a[len(prefix):]
    flag = "--" + name
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            return argv[i + 1]
    return default


def _has_flag(argv: list[str], name: str) -> bool:
    return ("--" + name) in argv


async def _run(argv: list[str]) -> int:
    port = int(_opt(argv, "port", "2000") or "2000")
    host = _opt(argv, "host", "127.0.0.1") or "127.0.0.1"
    res_s = _opt(argv, "res", "1280x720") or "1280x720"
    res_w, res_h = (int(v) for v in res_s.split("x", 1))
    start_lat = float(_opt(argv, "start-lat", "40.80955") or "40.80955")
    start_lon = float(_opt(argv, "start-lon", "-73.95905") or "-73.95905")
    tod = _opt(argv, "time", "day") or "day"
    quality = _opt(argv, "quality", "high") or "high"
    pedestrians = _opt(argv, "pedestrians", "photoreal") or "photoreal"
    seed = int(_opt(argv, "seed", "1") or "1")
    idle_fps = float(_opt(argv, "idle-fps", "0") or "0")
    verbose = _has_flag(argv, "verbose")
    log_file = _opt(argv, "log", None)

    def log(*args: object) -> None:
        line = "[core-api] " + " ".join(a if isinstance(a, str) else json.dumps(a, default=str) for a in args)
        print(line, flush=True)
        if log_file:
            try:
                ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                with open(log_file, "a", encoding="utf-8") as fh:
                    fh.write(f"{ts} {line}\n")
            except OSError:
                pass

    lat0 = 40.7831
    lon0 = -73.9712
    m_lat = 111132.0
    m_lon = 111320.0 * math.cos((lat0 * math.pi) / 180.0)
    sx = (start_lon - lon0) * m_lon
    sz = -(start_lat - lat0) * m_lat

    q_params: dict[str, str] = {
        "api": "1",
        "hud": "0",
        "clean": "1",
        "life": "0",
        "x": f"{sx:.1f}",
        "z": f"{sz:.1f}",
        "y": "60",
        "time": tod,
        "pedtarget": "520",
        "lmwait": "150",
    }
    if quality == "medium":
        q_params["crowdlod"] = "15,45"
    if pedestrians == "procedural":
        q_params["crowd"] = "0"

    from core.env.runtime import set_query
    set_query("?" + urlencode(q_params))

    from core.api.server import start_server
    from core.api.session import create_api_session

    try:
        server = await start_server(port=port, host=host, log=log, verbose=verbose)
    except OSError as e:
        log(f"ERROR cannot listen on {host}:{port}: {e}")
        return 2

    t0 = time.perf_counter()
    session = await create_api_session(
        server=server,
        seed=seed,
        time_of_day=tod,
        start={"x": round(sx, 1), "y": 60.0, "z": round(sz, 1)},
        res=(res_w, res_h),
        procedural=(pedestrians == "procedural"),
        idle_fps=idle_fps,
        log=log,
    )
    log(f"world ready in {time.perf_counter() - t0:.1f} s")

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def _on_signal() -> None:
        if not stop_event.is_set():
            log("stopping")
            stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _on_signal)
        except NotImplementedError:
            pass

    await stop_event.wait()
    session["close"]()
    await server.close()
    return 0


def main() -> int:
    try:
        return asyncio.run(_run(sys.argv[1:]))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
