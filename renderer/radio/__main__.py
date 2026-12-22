"""The radio renderer: attach to a running core and serve its UWB radar captures (outputs ["cir"]) with Sionna RT.

    cd renderer && python -m radio --host 127.0.0.1 --port 2000

The messages are dispatched on the main thread (RendererClient.pump), the thread that builds the Sionna scene, so every
Dr.Jit and OptiX call stays on one thread.
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path

if not __package__:                                                  # python renderer/radio/__main__.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from radio.sionna_radio import SionnaRadio                           # noqa: E402
from valdrada_omni.client import RendererClient                      # noqa: E402


VERSION = "radio 0.1.0"


def _lone_compute_app_mb() -> float | None:
    """The memory of the only compute process on the visible GPUs, else None. In a container nvidia-smi lists host pids,
    so this process cannot be matched by pid; it holds a CUDA context, so a lone entry is this process."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-compute-apps=used_memory", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, check=True).stdout.split()
        return float(out[0]) if len(out) == 1 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _xyz(text: str) -> tuple[float, float, float]:
    parts = text.split(",")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"expected x,y,z, got {text!r}")
    return float(parts[0]), float(parts[1]), float(parts[2])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m radio", description="Sionna RT radio renderer (UWB radar CIR)")
    ap.add_argument("--host", default=os.environ.get("VALDADA_CORE_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("VALDADA_CORE_PORT", "2000")))
    ap.add_argument("--origin", type=_xyz, default=(0.0, 0.0, 0.0),
                    help="the test room's floor centre in the API world frame, x,y,z metres (default 0,0,0)")
    ap.add_argument("--every", type=float, default=10.0, help="seconds between stat lines (0: none)")
    args = ap.parse_args(argv)

    from radio.channel import RadarChannel, chest_point, gpu_memory_mb      # loads Sionna

    handlers = SionnaRadio(RadarChannel(origin=args.origin), chest_point=chest_point)
    client = RendererClient(args.host, args.port, handlers=handlers, outputs=["cir"], renderer="sionna",
                            version=f"{VERSION} sionna-rt {metadata.version('sionna-rt')}")

    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__("flag", True))
    signal.signal(signal.SIGINT, lambda *_: stop.__setitem__("flag", True))

    client.link.start()
    print(f"radio: {args.host}:{args.port}, outputs cir, room origin {args.origin}; Ctrl-C stops", flush=True)
    last = time.monotonic()
    try:
        while not stop["flag"]:
            client.pump(timeout=0.2)
            if args.every > 0 and time.monotonic() - last >= args.every:
                last = time.monotonic()
                mb = gpu_memory_mb() or _lone_compute_app_mb()
                gpu = "unmeasured" if mb is None else f"{mb:.0f} MiB"
                print(f"radio: {client.format_stats()}  gpu memory {gpu}", flush=True)
    finally:
        client.stop()
        print(f"radio: stopped ({client.format_stats()})", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
