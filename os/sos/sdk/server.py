"""The OS behind HTTP (standard library only).

    python -m sos.sdk.server --scenario s_small --port 8765 [--policy fifo] [--speed 1]

boots an empty city and steps it in real time (x speed). In a program: `server = serve(os)`, then `server.step()`
instead of `os.step()`; `with server.lock:` around anything else that touches the OS.
"""
from __future__ import annotations

import argparse
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from spatialos.kernel.errno import EPERM

from sos.queries import Query, Response
from sos.sdk.transport import plain


class OsServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, os, address: tuple[str, int]) -> None:
        super().__init__(address, Handler)
        self.os = os
        self.lock = threading.Condition()          # notified after every step
        self._tokens: dict[int, str] = {}          # agent -> what its calls must show

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"

    def step(self) -> dict:
        with self.lock:
            stats = self.os.step()
            self.lock.notify_all()
        return stats

    # ---- requests, each in its own thread
    def submit(self, body: dict) -> dict:
        q = self._query(body)
        with self.lock:
            return {"call": self._submit(q, body)}

    def call(self, body: dict) -> dict:
        q = self._query(body)
        with self.lock:
            if not self._known(q.agent, body):
                return as_dict(Response(-EPERM, "token"))
            r = self.os.call(q)
            if r.status == 0 and (q.kind, q.op) == ("access", "connect"):
                self._tokens[r.result["agent"]] = r.result["token"] = secrets.token_hex(16)
            return as_dict(r)

    def _submit(self, q: Query, body: dict) -> int:
        if (q.kind, q.op) == ("access", "connect"):
            raise ValueError("connect with /call")
        if not self._known(q.agent, body):
            raise ValueError("token")
        return self.os.submit(q, body.get("time_limit_steps")).id

    def poll(self, body: dict) -> dict:
        with self.lock:
            r = self._poll(body)
        return {} if r is None else as_dict(r)

    def wait(self, body: dict) -> dict:
        with self.lock:
            while (r := self._poll(body)) is None:
                self.lock.wait()
            return as_dict(r)

    def _poll(self, body: dict) -> Response | None:
        number = body.get("call")
        if type(number) is not int or not self._known(self.os.agent_of(number), body):
            raise KeyError(f"call {number}")
        return self.os.poll(number)

    def now(self, body: dict) -> dict:
        return {"now": self.os.now}

    def _known(self, agent, body: dict) -> bool:
        """A call in the name of an agent shows the token that agent got. Without an agent one can only connect."""
        if agent == 0:
            return (body.get("kind"), body.get("op")) == ("access", "connect")
        token = self._tokens.get(agent) if type(agent) is int else None
        return token is not None and secrets.compare_digest(token.encode(), str(body.get("token")).encode())

    @staticmethod
    def _query(b: dict) -> Query:
        return Query(b.get("kind"), b.get("op"), b.get("args") or {}, b.get("agent", 0), b.get("vendor", 0))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    wbufsize = -1                                  # head and body in one packet: else each answer waits 40 ms for an ACK
    ROUTES = {"/submit": OsServer.submit, "/call": OsServer.call, "/poll": OsServer.poll, "/wait": OsServer.wait,
              "/now": OsServer.now}

    def do_POST(self) -> None:
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            if not isinstance(body, dict):
                raise ValueError("the body is a JSON object")
            if self.path not in self.ROUTES:
                raise KeyError(self.path)
            code, data = 200, json.dumps(self.ROUTES[self.path](self.server, body), default=plain)
        except KeyError as e:                      # unknown path or call
            code, data = 404, json.dumps({"error": str(e)})
        except (TypeError, ValueError, RecursionError) as e:
            code, data = 400, json.dumps({"error": str(e)})
        data = data.encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:
        pass


def as_dict(r: Response) -> dict:
    return {"status": r.status, "result": r.result, "signals": r.signals, "waited_steps": r.waited_steps}


def serve(os, host: str = "127.0.0.1", port: int = 0) -> OsServer:
    """Answers in the background until `server.shutdown()`. Port 0: any free one, see `server.url`."""
    server = OsServer(os, (host, port))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv=None) -> int:
    from sos.run import load_os_config, OsSim

    p = argparse.ArgumentParser(prog="python -m sos.sdk.server", description="A Spatial OS behind HTTP.")
    p.add_argument("--scenario", default="s_small")
    p.add_argument("--policy", default="fifo")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--speed", type=float, default=1.0, help="steps per tick_s of wall time")
    args = p.parse_args(argv)
    # The city of the scenario without its flights: applications bring their own.
    sim = OsSim(load_os_config(args.scenario, [f"os.policy={args.policy}"]))
    server = serve(sim.os, port=args.port)
    print(server.url, flush=True)
    due = time.monotonic()
    while True:
        server.step()
        due += sim.tick_s / args.speed
        time.sleep(max(0.0, due - time.monotonic()))


if __name__ == "__main__":
    raise SystemExit(main())
