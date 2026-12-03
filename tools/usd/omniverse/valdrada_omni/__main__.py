"""Run the Omniverse renderer client's transport half on the host with the stub capture handler.

    cd tools/usd/omniverse && python -m valdrada_omni --host 127.0.0.1 --port 2000

Attaches to a running headless core (tools/core/serve.mjs or the Electron server), answers its hello/load/state/
capture messages with synthetic planes, and prints a message count every few seconds. This is the M0 link check
without Kit; the Kit side imports RendererClient and replaces the handlers (see README.md).
"""
from __future__ import annotations

import argparse
import signal
import sys
import time

from .client import RendererClient


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m valdrada_omni",
                                 description="Omniverse renderer client, transport half, stub capture planes")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2000)
    ap.add_argument("--tier", default="high", choices=("low", "medium", "high", "cinematic"))
    ap.add_argument("--outputs", default="rgb,semantic,instance,depth,labels",
                    help="comma-separated outputs to announce (default: all)")
    ap.add_argument("--every", type=float, default=10.0, help="seconds between stat lines (0: none)")
    args = ap.parse_args(argv)

    outputs = [o.strip() for o in args.outputs.split(",") if o.strip()]
    client = RendererClient(args.host, args.port, outputs=outputs, tier=args.tier)

    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__("flag", True))
    signal.signal(signal.SIGINT, lambda *_: stop.__setitem__("flag", True))

    client.start()
    print(f"valdrada_omni: {args.host}:{args.port}, outputs {', '.join(outputs)}, tier {args.tier}; Ctrl-C stops",
          flush=True)
    last = time.monotonic()
    try:
        while not stop["flag"] and client.running:
            time.sleep(0.2)
            if args.every > 0 and time.monotonic() - last >= args.every:
                last = time.monotonic()
                print(f"valdrada_omni: {client.format_stats()}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        answered = client.stop()
        print(f"valdrada_omni: stopped ({client.format_stats()}; {answered} waiting captures answered "
              f"renderer_exiting)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
