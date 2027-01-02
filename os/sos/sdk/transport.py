"""How a client reaches the OS: a function call, or HTTP with JSON bodies. Both mean the same by every call:
`submit` queues and returns the call's number, `poll` has the answer once, `call` is for what can be answered without a
step (-EAGAIN if it cannot be right now, ValueError for a reservation)."""
from __future__ import annotations

import json
from http.client import HTTPConnection
from typing import Any, Optional
from urllib.parse import urlsplit

import numpy as np

from sos.queries import Query, Response


class InProcess:
    """Direct calls. Whoever runs the OS calls `os.step()`."""

    def __init__(self, os) -> None:
        self.os = os

    def submit(self, query: Query, time_limit_steps: Optional[int] = None) -> int:
        return self.os.submit(query, time_limit_steps).id

    def poll(self, call_id: int) -> Optional[Response]:
        return self.os.poll(call_id)

    def call(self, query: Query) -> Response:
        return self.os.call(query)

    def now(self) -> int:
        return self.os.now


class Http:
    """Client side of sos.sdk.server. `timeout` in seconds bounds one request. One object per thread. It keeps the token
    of every agent that connected through it and shows it with the agent's calls."""

    def __init__(self, url: str, timeout: float = 600.0) -> None:
        self._conn = HTTPConnection(urlsplit(url).netloc, timeout=timeout)
        self._tokens: dict[int, str] = {}
        self._asked: dict[int, int] = {}           # call -> agent, until it is answered

    def _post(self, path: str, body: dict) -> Any:
        self._conn.request("POST", path, json.dumps(body, default=plain), {"Content-Type": "application/json"})
        r = self._conn.getresponse()
        data = json.loads(r.read())
        if r.status == 404:
            raise KeyError(data["error"])
        if r.status != 200:
            raise ValueError(data["error"])
        return data

    def _body(self, q: Query) -> dict:
        return {"kind": q.kind, "op": q.op, "args": q.args, "agent": q.agent, "vendor": q.vendor,
                "token": self._tokens.get(q.agent)}

    def submit(self, query: Query, time_limit_steps: Optional[int] = None) -> int:
        number = self._post("/submit", {**self._body(query), "time_limit_steps": time_limit_steps})["call"]
        self._asked[number] = query.agent
        return number

    def poll(self, call_id: int) -> Optional[Response]:
        return self._answer("/poll", call_id)

    def wait(self, call_id: int) -> Response:
        """Blocks until the call is answered. Only here: in process the caller is the one who steps the OS."""
        return self._answer("/wait", call_id)

    def _answer(self, path: str, call_id: int) -> Optional[Response]:
        r = self._post(path, {"call": call_id, "token": self._tokens.get(self._asked.get(call_id))})
        if not r:
            return None
        self._asked.pop(call_id, None)
        return Response(**r)

    def call(self, query: Query) -> Response:
        r = Response(**self._post("/call", self._body(query)))
        if r.status == 0 and (query.kind, query.op) == ("access", "connect"):
            self._tokens[r.result["agent"]] = r.result.pop("token")
        return r

    def now(self) -> int:
        return self._post("/now", {})["now"]

    def close(self) -> None:
        self._conn.close()


def plain(v):
    """json.dumps(default=): numpy arrays and numbers."""
    if isinstance(v, (np.ndarray, np.generic)):
        return v.tolist()
    raise TypeError(f"{type(v).__name__} cannot be sent")
