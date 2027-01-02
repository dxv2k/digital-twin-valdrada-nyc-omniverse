"""The calls of an application, one method each. See DESIGN.md 5.2."""
from __future__ import annotations

from typing import Any, Optional

from sos.queries import Query, Response


class Client:
    """One agent. `transport`: InProcess(os) or Http(url)."""

    def __init__(self, transport, vendor: int = 0, agent: int = 0) -> None:
        self.transport = transport
        self.vendor = vendor
        self.agent = agent
        self.poll = transport.poll                 # (call id) -> Response | None
        self.now = transport.now

    def submit(self, query: Query, time_limit_steps: Optional[int] = None) -> int:
        """Any query, as this agent. -> call id for poll()."""
        query.agent, query.vendor = self.agent, self.vendor
        return self.transport.submit(query, time_limit_steps)

    def call(self, query: Query) -> Response:
        query.agent, query.vendor = self.agent, self.vendor
        return self.transport.call(query)

    # ---- access
    def connect(self) -> int:
        """-> agent id, or -errno. Once more: a new agent; the last one is not ended by it."""
        self.agent = 0
        r = self.call(Query("access", "connect", {"vendor": self.vendor}))
        if r.status:
            return r.status
        self.agent, self.vendor = r.result["agent"], r.result["vendor"]
        return self.agent

    def end(self, code: int = 0) -> Response:
        return self.call(Query("access", "end", {"code": code}))

    # ---- space
    def reserve(self, volumes=None, route: Optional[dict] = None, flags: int = 0, wait: bool = True,
                latest_start: Optional[int] = None, time_limit_steps: Optional[int] = None) -> int:
        """-> call id. Result: {"rid", "shift", "start", "end"}."""
        args = {"flags": flags, "wait": wait, "latest_start": latest_start}
        if volumes is not None:
            args["volumes"] = volumes
        if route is not None:
            args["route"] = route
        return self.submit(Query("space", "reserve", args), time_limit_steps)

    def cancel(self, call_id: int) -> Response:
        return self.call(Query("space", "cancel", {"call": call_id}))

    def release(self, rid: int, from_step: Optional[int] = None) -> Response:
        return self.call(Query("space", "release", {"rid": rid, "from_step": from_step}))

    def check(self, volumes) -> Response:
        return self.call(Query("space", "check", {"volumes": volumes}))

    def query(self, rid: int) -> Response:
        return self.call(Query("space", "query", {"rid": rid}))

    def hold(self) -> Response:
        return self.call(Query("space", "hold"))

    # ---- state
    def report(self, kind: str, payload) -> Response:
        return self.call(Query("state", "report", {"kind": kind, "payload": payload}))

    def read(self, name: str, region=None) -> Response:
        return self.call(Query("state", "read", {"name": name, "region": region}))

    def estimate(self, place: Any, t: float, quantity: str) -> Response:
        return self.call(Query("state", "estimate", {"place": place, "t": t, "quantity": quantity}))
