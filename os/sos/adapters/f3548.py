"""ASTM F3548-21 / InterUSS operational intents <-> Spatial OS reservations.

    PUT operational intent (Accepted | Activated) -> space reserve of its 4D volumes, no waiting
                                                  -> 201/200 change response, or 409 AirspaceConflictResponse
    PUT state Ended, DELETE                       -> release

The operator fixes the times, so a conflict is refused, never shifted. What lies before the next step is
cut off, so an intent in flight can be changed. F3548 has no "stop now" message:
signals of the OS cannot reach the operator and are kept in `unsent`. One OS agent per operational intent:
a USS has to deconflict its own intents from each other too, and an agent never conflicts with itself.

`put()` only submits; `poll()` returns the replies, one `(entity_id, http_status, body)` each.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sos.adapters.mavlink import Frame
from spatialos.grid import Grid
from spatialos.kernel.errno import EBUSY, errname
from spatialos.kernel.signals import SIGNAL_NAMES, signals_in


def parse_time(t: dict) -> datetime:
    return datetime.fromisoformat(t["value"].replace("Z", "+00:00")).astimezone(timezone.utc)


def time_json(t: datetime) -> dict:
    return {"value": t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"), "format": "RFC3339"}


def _inside(x: float, y: float, polygon) -> bool:
    odd = False
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) / (by - ay) * (bx - ax):
            odd = not odd
    return odd


def _meets_rect(polygon, x0: float, y0: float, x1: float, y1: float) -> bool:
    if any(x0 <= x < x1 and y0 <= y < y1 for x, y in polygon) or _inside((x0 + x1) / 2, (y0 + y1) / 2, polygon):
        return True
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        lo, hi = 0.0, 1.0  # clip the edge to the rectangle (Liang-Barsky)
        for p, q in ((ax - bx, ax - x0), (bx - ax, x1 - ax), (ay - by, ay - y0), (by - ay, y1 - ay)):
            if p == 0:
                if q < 0:
                    break
            elif p < 0:
                lo = max(lo, q / p)
            else:
                hi = min(hi, q / p)
        else:
            if lo < hi:
                return True
    return False


@dataclass
class _Intent:
    client: object
    rid: int | None = None
    cells: list | None = None       # granted (ix, iy, iz, t0, t1)
    version: int = 0
    state: str = "Accepted"
    extents: list | None = None     # of the granted version
    uss_base_url: str = ""
    pending: tuple | None = None    # (call id, cells, extents, state, uss_base_url)


class F3548Adapter:
    def __init__(self, new_client, frame: Frame, grid: Grid, epoch: datetime, manager: str = "uss",
                 step_s: float = 1.0) -> None:
        """`new_client()` -> an SDK client, not yet connected. `epoch`: wall time of step 0."""
        self.new_client = new_client
        self.frame = frame
        self.grid = grid
        self.epoch = epoch
        self.manager = manager
        self.step_s = step_s
        self.intents: dict[str, _Intent] = {}
        self.unsent: list[tuple[str, str]] = []   # (entity id, signal name): F3548 has no message for these
        self._replies: list[tuple[str, int, dict]] = []

    # ---- inbound ----------------------------------------------------------------------------------
    def put(self, entity_id: str, body: dict) -> None:
        state = body.get("state", "Accepted")
        if state == "Ended":
            return self._replies.append((entity_id, *self.delete(entity_id)))
        if state not in ("Accepted", "Activated"):
            return self._bad(entity_id, f"state {state!r} is derived by the OS from position reports, not accepted")
        try:
            extents = body.get("extents") or body["volumes"]
            cells = self._cells(extents)
        except (KeyError, TypeError, ValueError) as e:
            return self._bad(entity_id, f"bad operational intent: {e}")
        intent = self.intents.get(entity_id)
        if intent is None:
            client = self.new_client()
            client.connect()
            intent = self.intents[entity_id] = _Intent(client)
        elif intent.pending is not None:
            return self._bad(entity_id, "previous change of this operational intent is still being decided")
        url = body.get("uss_base_url", intent.uss_base_url)
        if intent.rid is not None and cells == intent.cells:  # a state change only
            intent.version += 1
            intent.state = state
            return self._replies.append((entity_id, 200, self._changed(entity_id, intent)))
        first = intent.client.now() + 1  # a reservation may not begin in the past
        ahead = [[ix, iy, iz, max(t0, first), t1] for ix, iy, iz, t0, t1 in cells if t1 > first]
        if not ahead:
            if intent.rid is None:
                intent.client.end()
                del self.intents[entity_id]
            return self._bad(entity_id, "the operational intent is over")
        call = intent.client.reserve(volumes=ahead, wait=False)
        intent.pending = (call, cells, extents, state, url)

    def delete(self, entity_id: str) -> tuple[int, dict]:
        intent = self.intents.pop(entity_id, None)
        if intent is not None and intent.pending is not None:
            intent.client.cancel(intent.pending[0])
            intent.client.poll(intent.pending[0])
        if intent is None or intent.rid is None:
            if intent is not None:
                intent.client.end()
            return 404, {"message": f"operational intent {entity_id} not found"}
        intent.client.release(intent.rid)
        intent.client.end()
        intent.state = "Ended"
        return 200, self._changed(entity_id, intent)

    def poll(self) -> list[tuple[str, int, dict]]:
        out, self._replies = self._replies, []
        for entity_id, intent in list(self.intents.items()):
            if intent.pending is None:
                if intent.rid is not None:  # the only call of a silent agent: keeps it alive, fetches signals
                    self._note(entity_id, intent.client.query(intent.rid))
                continue
            call, cells, extents, state, url = intent.pending
            response = intent.client.poll(call)
            if response is None:
                continue
            intent.pending = None
            self._note(entity_id, response)
            if response.status == 0:
                created = intent.rid is None
                if not created:
                    intent.client.release(intent.rid)
                intent.rid, intent.cells, intent.extents = response.result["rid"], cells, extents
                intent.state, intent.uss_base_url = state, url
                intent.version += 1
                out.append((entity_id, 201 if created else 200, self._changed(entity_id, intent)))
            else:
                if response.status == -EBUSY:
                    out.append((entity_id, 409, self._conflict(entity_id, cells)))
                else:
                    out.append((entity_id, 400, {"message": f"reservation refused: {errname(response.status)}"}))
                if intent.rid is None:
                    intent.client.end()
                    del self.intents[entity_id]
        return out

    # ---- translation ------------------------------------------------------------------------------
    def _cells(self, extents: list) -> list[list[int]]:
        """Volume4D list -> sorted (ix, iy, iz, t0, t1) rows of every grid cell each volume touches."""
        cells: set = set()
        g = self.grid
        for v4 in extents:
            v = v4["volume"]
            t0 = math.floor((parse_time(v4["time_start"]) - self.epoch).total_seconds() / self.step_s)
            t1 = math.ceil((parse_time(v4["time_end"]) - self.epoch).total_seconds() / self.step_s)
            z0 = v["altitude_lower"]["value"] - self.frame.alt0
            z1 = v["altitude_upper"]["value"] - self.frame.alt0
            if t1 <= t0 or z1 <= z0:
                raise ValueError("empty time or altitude interval")
            if "outline_circle" in v:
                c = v["outline_circle"]
                cx, cy, _ = self.frame.enu(c["center"]["lat"], c["center"]["lng"], 0)
                r = float(c["radius"]["value"])
                xs, ys = (cx - r, cx + r), (cy - r, cy + r)

                def meets(x0, y0, x1, y1):
                    return math.hypot(cx - min(max(cx, x0), x1), cy - min(max(cy, y0), y1)) < r
            else:
                polygon = [self.frame.enu(p["lat"], p["lng"], 0)[:2] for p in v["outline_polygon"]["vertices"]]
                if len(polygon) < 3:
                    raise ValueError("a polygon has at least three vertices")
                xs, ys = [p[0] for p in polygon], [p[1] for p in polygon]

                def meets(x0, y0, x1, y1):
                    return _meets_rect(polygon, x0, y0, x1, y1)
            iz0, iz1 = int(z0 // g.sz), math.ceil(z1 / g.sz)
            for ix in range(int(min(xs) // g.sx), int(max(xs) // g.sx) + 1):
                for iy in range(int(min(ys) // g.sy), int(max(ys) // g.sy) + 1):
                    if meets(ix * g.sx, iy * g.sy, (ix + 1) * g.sx, (iy + 1) * g.sy):
                        cells.update((ix, iy, iz, t0, t1) for iz in range(iz0, iz1))
        if not cells:
            raise ValueError("no volume")
        return [list(c) for c in sorted(cells)]

    def _reference(self, entity_id: str, intent: _Intent) -> dict:
        start = min(parse_time(v["time_start"]) for v in intent.extents)
        end = max(parse_time(v["time_end"]) for v in intent.extents)
        return {"id": entity_id, "manager": self.manager, "uss_availability": "Unknown",
                "version": intent.version, "state": intent.state, "ovn": f"{intent.rid}.{intent.version}",
                "time_start": time_json(start), "time_end": time_json(end),
                "uss_base_url": intent.uss_base_url, "subscription_id": ""}

    def _changed(self, entity_id: str, intent: _Intent) -> dict:
        return {"subscribers": [], "operational_intent_reference": self._reference(entity_id, intent)}

    def _conflict(self, entity_id: str, cells: list) -> dict:
        """The intents of this USS that are in the way are named; those of other vendors are not ours to show."""
        wanted: defaultdict = defaultdict(list)
        for ix, iy, iz, t0, t1 in cells:
            wanted[ix, iy, iz].append((t0, t1))
        theirs = [
            self._reference(other, intent) for other, intent in self.intents.items()
            if other != entity_id and intent.rid is not None and any(
                a < t1 and t0 < b for ix, iy, iz, t0, t1 in intent.cells for a, b in wanted.get((ix, iy, iz), ()))]
        when = self.epoch + timedelta(seconds=min(c[3] for c in cells) * self.step_s)
        return {"message": f"airspace conflict: the volumes starting {time_json(when)['value']} are reserved",
                "missing_operational_intents": theirs, "missing_constraints": []}

    def _bad(self, entity_id: str, message: str) -> None:
        self._replies.append((entity_id, 400, {"message": message}))

    def _note(self, entity_id: str, response) -> None:
        self.unsent += [(entity_id, SIGNAL_NAMES[s]) for s in signals_in(response.signals)]


class SimUss:
    """An operator's side: builds InterUSS request bodies and keeps the replies."""

    def __init__(self, adapter: F3548Adapter) -> None:
        self.adapter = adapter
        self.replies: dict[str, tuple[int, dict]] = {}

    def volume(self, corners, z0: float, z1: float, t0: float, t1: float) -> dict:
        """`corners`: ENU (x, y) of the polygon; altitudes in metres above the frame origin; times in seconds
        after the epoch."""
        vertices = [dict(zip(("lat", "lng"), self.adapter.frame.geodetic(x, y, 0)[:2])) for x, y in corners]
        alt = self.adapter.frame.alt0
        return {"volume": {"outline_polygon": {"vertices": vertices},
                           "altitude_lower": {"value": alt + z0, "reference": "W84", "units": "M"},
                           "altitude_upper": {"value": alt + z1, "reference": "W84", "units": "M"}},
                "time_start": time_json(self.adapter.epoch + timedelta(seconds=t0)),
                "time_end": time_json(self.adapter.epoch + timedelta(seconds=t1))}

    def put(self, entity_id: str, extents: list, state: str = "Accepted") -> None:
        self.adapter.put(entity_id, {"extents": extents, "state": state, "key": [],
                                     "uss_base_url": "https://sim.invalid"})

    def poll(self) -> None:
        for entity_id, status, body in self.adapter.poll():
            self.replies[entity_id] = (status, body)
