# Healthcheck of the compose `core` service: exit 0 when a Valdrada core answers `server.status` on $PORT with ready=true.
# One request of the wire protocol: [u32 length][u8 kind=1][json], big-endian.

from __future__ import annotations

import json
import os
import socket
import struct


def main() -> int:
    port = int(os.environ.get("PORT") or 2000)
    body = json.dumps({"id": 1, "method": "server.status", "params": {}}).encode("utf-8")
    pkt = struct.pack(">IB", len(body) + 1, 1) + body

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(4.0)
    try:
        sock.connect(("127.0.0.1", port))
        sock.sendall(pkt)
        buf = bytearray()
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                return 1
            buf.extend(chunk)
            while len(buf) >= 5:
                n, kind = struct.unpack_from(">IB", buf, 0)
                if n < 1:
                    return 1
                if len(buf) < 4 + n:
                    break
                payload = bytes(buf[5 : 4 + n])
                del buf[: 4 + n]
                if kind != 1:
                    continue
                msg = json.loads(payload.decode("utf-8"))
                if msg.get("id") == 1:
                    res = msg.get("result") or {}
                    return 0 if res.get("ready") else 1
    except Exception:
        return 1
    finally:
        sock.close()


if __name__ == "__main__":
    raise SystemExit(main())
