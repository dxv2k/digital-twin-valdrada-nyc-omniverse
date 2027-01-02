"""Storage manager (AIOS 3.6, App. A.6), spatial: SQLite with R*Tree indexes, found by region and time.

Mounted on the kernel with `spatial_os.mount("storage", StorageManager(path))`; storage queries arrive at
`execute(query, now)`. Query args are plain JSON types (bytes are accepted in-process, `data_b64` over the wire).

Ops (region = [x0, y0, z0, x1, y1, z1] in metres ENU, times in steps, intervals half-open):
  mount      {}                                     -> {"path", "items"}     (a vendor mounts before it writes)
  write      {name, data | data_b64, type?, region?, t0?, t1?}  -> {"name", "version"}
  checkpoint {name, data | data_b64}                -> {"name", "version"}   (twin state blob)
  log        {rows: [{t, kind, actor?, claim?, detail?, region?}]}          -> {"rows": n}
  record     {rid, agent?, volumes | boxes}         reservation granted      -> {"rid"}
             {rid, from_step}                       reservation released     -> {"rid"}
  retrieve   {name, version? | time?}               -> one item version
             {region?, t0?, t1?, types?}            -> {"events", "reservations", "items"}
  rollback   {name, version | time}                 -> {"name", "version"}   (a new version with the old content)
  share      {vendor, name | rid}                   -> {}
  delete     {name}                                 -> {}          the item with all its versions and shares
             {before}                operator only: history before that step -> {"events": n, "reservations": n}

A vendor reads its own things, the operator's items (vendor 0: maps, zones) and what was shared with it.
Vendor 0 reads everything. A vendor adds to (`record`, `log`) and releases only reservations of its own; what the
operator adds to a vendor's reservation stays that vendor's.

A zone kept here is only data: writing or rolling back a zone item does not change a closure in the kernel.
The refusal of a rollback looks at the reservation history kept here, not at the kernel's table.
"""
from __future__ import annotations

import base64
import json
import sqlite3
import threading
from collections import defaultdict

import numpy as np

from sos.queries import Query, Response
from spatialos.kernel.errno import EACCES, EBUSY, EINVAL, ENOENT, ENOSYS, EPERM

OPERATOR = 0
MAX_VERSIONS = 20
FOREVER = 1e18
_POINT = 1e-3  # a point event gets this extent, so that half-open overlap finds it
_WORLD = (-FOREVER, -FOREVER, -FOREVER, FOREVER, FOREVER, FOREVER)
_BOX = "x0, y0, z0, x1, y1, z1"

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS mounts(vendor INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, t REAL, kind TEXT, actor INTEGER, claim INTEGER,
    detail TEXT, vendor INTEGER, {_BOX});
CREATE INDEX IF NOT EXISTS events_t ON events(t);
CREATE TABLE IF NOT EXISTS reservations(id INTEGER PRIMARY KEY, rid INTEGER, agent INTEGER, vendor INTEGER,
    t0 REAL, t1 REAL, {_BOX});
CREATE INDEX IF NOT EXISTS reservations_rid ON reservations(rid);
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, name TEXT UNIQUE, type TEXT, vendor INTEGER,
    version INTEGER, t0 REAL, t1 REAL, {_BOX});
CREATE TABLE IF NOT EXISTS versions(name TEXT, version INTEGER, step INTEGER, type TEXT, data BLOB,
    is_blob INTEGER, t0 REAL, t1 REAL, {_BOX}, PRIMARY KEY(name, version));
CREATE TABLE IF NOT EXISTS shares(kind TEXT, key TEXT, vendor INTEGER, PRIMARY KEY(kind, key, vendor));
CREATE VIRTUAL TABLE IF NOT EXISTS events_rt USING rtree(id, ax, bx, ay, by, az, bz, at, bt);
CREATE VIRTUAL TABLE IF NOT EXISTS reservations_rt USING rtree(id, ax, bx, ay, by, az, bz, at, bt);
CREATE VIRTUAL TABLE IF NOT EXISTS items_rt USING rtree(id, ax, bx, ay, by, az, bz, at, bt);
"""


class _Fail(Exception):
    def __init__(self, errno: int, result=None) -> None:
        self.errno, self.result = errno, result


def _box(region) -> tuple:
    b = tuple(float(v) for v in region)
    if len(b) != 6 or any(b[i] > b[i + 3] for i in range(3)):
        raise _Fail(EINVAL, "region is [x0, y0, z0, x1, y1, z1]")
    return b


def _rt(box: tuple, t0: float, t1: float) -> tuple:
    x0, y0, z0, x1, y1, z1 = box
    return x0, x1, y0, y1, z0, z1, t0, t1


class StorageManager:
    def __init__(self, path=":memory:", cell_size=(20.0, 20.0, 10.0), max_versions: int = MAX_VERSIONS) -> None:
        self.cell_size = np.asarray(cell_size, dtype=float)
        self.max_versions = max_versions
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        # one commit per call: without a sync to disk at each of them (no effect on ":memory:")
        self._db.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;" + _SCHEMA)
        self._db_lock = threading.RLock()
        self._item_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)

    def close(self) -> None:
        self._db.close()

    def execute(self, query: Query, now: int) -> Response:
        op = getattr(self, f"_op_{query.op}", None)
        if op is None:
            return Response(-ENOSYS, None)
        try:
            name = query.args.get("name")
            if name is not None:
                with self._item_locks[name], self._db_lock, self._db:
                    return Response(0, op(query, query.args, now))
            with self._db_lock, self._db:
                return Response(0, op(query, query.args, now))
        except _Fail as e:
            return Response(-e.errno, e.result)
        except (KeyError, TypeError, ValueError) as e:
            return Response(-EINVAL, f"{type(e).__name__}: {e}")

    def store_step(self, events: list[tuple], grants: list[tuple], ends: list[tuple]) -> None:
        """What the OS did in one step (sos/history.py), in one transaction. events: (step, kind, actor, claim, detail,
        vendor, position or None); grants: (rid, agent, vendor, boxes as in `record`); ends: (rid, step, cut): given back from that step on, `cut` also in the middle of an interval."""
        with self._db_lock, self._db:
            db = self._db
            first = db.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM events").fetchone()[0]
            rows, index = [], []
            for i, (t, kind, actor, claim, detail, vendor, at) in enumerate(events, first):
                box = (None,) * 6 if at is None else (*at, *(v + _POINT for v in at))
                rows.append((i, t, kind, actor, claim, json.dumps(detail), vendor, *box))
                if at is not None:
                    index.append((i, *_rt(box, t, t + 1)))
            db.executemany("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            db.executemany("INSERT INTO events_rt VALUES(?,?,?,?,?,?,?,?,?)", index)
            i = db.execute("SELECT COALESCE(MAX(id), 0) FROM reservations").fetchone()[0]
            rows, index = [], []
            for rid, agent, vendor, boxes in grants:
                for *box, t0, t1 in boxes:
                    i += 1
                    rows.append((i, rid, agent, vendor, t0, t1, *box))
                    index.append((i, *_rt(box, t0, t1)))
            db.executemany("INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            db.executemany("INSERT INTO reservations_rt VALUES(?,?,?,?,?,?,?,?,?)", index)
            for rid, step, cut in ends:
                if cut:
                    self._release(rid, step)
                    continue
                late = "SELECT id FROM reservations WHERE rid=? AND t0>=?"
                db.execute(f"DELETE FROM reservations_rt WHERE id IN ({late})", (rid, step))
                db.execute("DELETE FROM reservations WHERE rid=? AND t0>=?", (rid, step))

    # ---- access
    def _sees(self, vendor: int, kind: str, key, owner: int) -> bool:
        if vendor == OPERATOR or owner == vendor or (kind == "name" and owner == OPERATOR):
            return True
        return self._db.execute("SELECT 1 FROM shares WHERE kind=? AND key=? AND vendor=?",
                                (kind, str(key), vendor)).fetchone() is not None

    def _item(self, name: str):
        return self._db.execute("SELECT id, type, vendor, version FROM items WHERE name=?", (name,)).fetchone()

    def _owner(self, q: Query, rid: int) -> int | None:
        """The vendor of reservation `rid` in the history, None if there is none; -EACCES for another vendor."""
        owners = [v for (v,) in self._db.execute("SELECT DISTINCT vendor FROM reservations WHERE rid=?", (rid,))]
        if q.vendor != OPERATOR and any(v != q.vendor for v in owners):
            raise _Fail(EACCES)
        return owners[0] if owners else None

    def _op_mount(self, q: Query, args: dict, now: int) -> dict:
        self._db.execute("INSERT OR IGNORE INTO mounts VALUES(?)", (q.vendor,))
        items = [name for name, owner in self._db.execute("SELECT name, vendor FROM items ORDER BY name")
                 if self._sees(q.vendor, "name", name, owner)]
        return {"path": f"/vendor/{q.vendor}/", "items": items}

    def _op_share(self, q: Query, args: dict, now: int) -> dict:
        other = int(args["vendor"])
        if "name" in args:
            kind, key = "name", args["name"]
            row = self._item(key)
            owner = row and row[2]
        else:
            kind, key = "rid", int(args["rid"])
            row = self._db.execute("SELECT vendor FROM reservations WHERE rid=?", (key,)).fetchone()
            owner = row and row[0]
        if row is None:
            raise _Fail(ENOENT)
        if q.vendor not in (OPERATOR, owner):
            raise _Fail(EACCES)
        self._db.execute("INSERT OR IGNORE INTO shares VALUES(?,?,?)", (kind, str(key), other))
        return {}

    def _op_delete(self, q: Query, args: dict, now: int) -> dict:
        if "name" in args:
            name = args["name"]
            item = self._item(name)
            if item is None:
                raise _Fail(ENOENT)
            if q.vendor not in (OPERATOR, item[2]):
                raise _Fail(EACCES)
            self._db.execute("DELETE FROM items_rt WHERE id=?", (item[0],))
            self._db.execute("DELETE FROM items WHERE id=?", (item[0],))
            self._db.execute("DELETE FROM versions WHERE name=?", (name,))
            self._db.execute("DELETE FROM shares WHERE kind='name' AND key=?", (name,))
            return {}
        before = float(args["before"])
        if q.vendor != OPERATOR:
            raise _Fail(EPERM)
        gone = {}
        for table, old in (("events", "t<?"), ("reservations", "t1<=?")):
            self._db.execute(f"DELETE FROM {table}_rt WHERE id IN (SELECT id FROM {table} WHERE {old})", (before,))
            gone[table] = self._db.execute(f"DELETE FROM {table} WHERE {old}", (before,)).rowcount
        self._db.execute("DELETE FROM shares WHERE kind='rid' AND key NOT IN"
                         " (SELECT CAST(rid AS TEXT) FROM reservations)")
        return gone

    # ---- versioned items
    def _put(self, q: Query, name: str, type_: str, data: bytes, is_blob: bool, box, t0, t1, now: int) -> dict:
        row = self._item(name)
        if row is None:
            owner, version = q.vendor, 1
        else:
            owner, version = row[2], row[3] + 1
            if q.vendor not in (OPERATOR, owner):
                raise _Fail(EACCES)
        if owner != OPERATOR and self._db.execute("SELECT 1 FROM mounts WHERE vendor=?", (owner,)).fetchone() is None:
            raise _Fail(EPERM, "mount first")
        where = box or (None,) * 6
        self._db.execute("INSERT INTO versions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (name, version, now, type_, data, is_blob, t0, t1, *where))
        self._db.execute("DELETE FROM versions WHERE name=? AND version<=?", (name, version - self.max_versions))
        if row is None:
            iid = self._db.execute("INSERT INTO items(name, type, vendor, version, t0, t1, x0, y0, z0, x1, y1, z1)"
                                   " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                                   (name, type_, owner, version, t0, t1, *where)).lastrowid
        else:
            iid = row[0]
            self._db.execute("UPDATE items SET type=?, version=?, t0=?, t1=?, x0=?, y0=?, z0=?, x1=?, y1=?, z1=?"
                             " WHERE id=?", (type_, version, t0, t1, *where, iid))
        self._db.execute("DELETE FROM items_rt WHERE id=?", (iid,))
        self._db.execute("INSERT INTO items_rt VALUES(?,?,?,?,?,?,?,?,?)", (iid, *_rt(box or _WORLD, t0, t1)))
        return {"name": name, "version": version}

    def _op_write(self, q: Query, args: dict, now: int, type_: str | None = None) -> dict:
        if "data_b64" in args:
            data, is_blob = base64.b64decode(args["data_b64"], validate=True), True
        elif isinstance(args["data"], (bytes, bytearray)):
            data, is_blob = bytes(args["data"]), True
        else:
            data, is_blob = json.dumps(args["data"]).encode(), False
        box = _box(args["region"]) if args.get("region") is not None else None
        t0, t1 = float(args.get("t0", 0)), float(args.get("t1", FOREVER))
        return self._put(q, str(args["name"]), type_ or args.get("type", "item"), data, is_blob, box, t0, t1, now)

    def _op_checkpoint(self, q: Query, args: dict, now: int) -> dict:
        return self._op_write(q, args, now, type_="checkpoint")

    def _version(self, name: str, args: dict, current: int):
        cols = f"version, step, type, data, is_blob, t0, t1, {_BOX}"
        if "time" in args:
            row = self._db.execute(f"SELECT {cols} FROM versions WHERE name=? AND step<=? ORDER BY version DESC LIMIT 1",
                                   (name, args["time"])).fetchone()
        else:
            row = self._db.execute(f"SELECT {cols} FROM versions WHERE name=? AND version=?",
                                   (name, int(args.get("version", current)))).fetchone()
        if row is None:
            raise _Fail(ENOENT)
        return row

    def _op_rollback(self, q: Query, args: dict, now: int) -> dict:
        if "version" not in args and "time" not in args:
            raise _Fail(EINVAL, "rollback needs version or time")
        name = args["name"]
        item = self._item(name)
        if item is None:
            raise _Fail(ENOENT)
        _, _, type_, data, is_blob, t0, t1, *box = self._version(name, args, item[3])
        box = None if box[0] is None else tuple(box)
        # an older zone must not become active over space that is reserved already
        if type_ == "zone" and box is not None:
            rids = sorted({r[1] for r in self._overlaps("reservations", box, max(t0, now), t1)})
            if rids:
                raise _Fail(EBUSY, {"rids": rids})
        return self._put(q, name, type_, data, is_blob, box, t0, t1, now)

    # ---- event log and reservation history
    def _op_log(self, q: Query, args: dict, now: int) -> dict:
        for r in args["rows"]:
            if r.get("claim") is not None:
                self._owner(q, int(r["claim"]))
            t = float(r.get("t", now))
            box = None
            if r.get("region") is not None:
                box = _box(r["region"])
                box = box[:3] + tuple(max(box[i + 3], box[i] + _POINT) for i in range(3))
            eid = self._db.execute(
                "INSERT INTO events(t, kind, actor, claim, detail, vendor, x0, y0, z0, x1, y1, z1)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (t, r["kind"], r.get("actor"), r.get("claim"), json.dumps(r.get("detail")), q.vendor,
                 *(box or (None,) * 6))).lastrowid
            if box:
                self._db.execute("INSERT INTO events_rt VALUES(?,?,?,?,?,?,?,?,?)", (eid, *_rt(box, t, t + 1)))
        return {"rows": len(args["rows"])}

    def _op_record(self, q: Query, args: dict, now: int) -> dict:
        rid = int(args["rid"])
        owner = self._owner(q, rid)
        if "from_step" in args:
            if owner is None:
                raise _Fail(ENOENT)
            self._release(rid, now if args["from_step"] is None else float(args["from_step"]))
            return {"rid": rid}
        if "volumes" in args:
            v = np.asarray(args["volumes"], dtype=float).reshape(-1, 5)
            rows = np.hstack([v[:, :3] * self.cell_size, (v[:, :3] + 1) * self.cell_size, v[:, 3:]]).tolist()
        else:  # boxes: [x0, y0, z0, x1, y1, z1, t0, t1]
            rows = [(*_box(b[:6]), float(b[6]), float(b[7])) for b in args["boxes"]]
        for *box, t0, t1 in rows:
            i = self._db.execute(
                "INSERT INTO reservations(rid, agent, vendor, t0, t1, x0, y0, z0, x1, y1, z1)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (rid, args.get("agent", q.agent) if q.vendor == OPERATOR else q.agent,
                 q.vendor if owner is None else owner, t0, t1, *box)).lastrowid
            self._db.execute("INSERT INTO reservations_rt VALUES(?,?,?,?,?,?,?,?,?)", (i, *_rt(box, t0, t1)))
        return {"rid": rid}

    def _release(self, rid: int, step: float) -> None:
        """History keeps what was held before `step`; the rest of the reservation goes."""
        for i, t0, t1, *box in self._db.execute(
                f"SELECT id, t0, t1, {_BOX} FROM reservations WHERE rid=? AND t1>?", (rid, step)).fetchall():
            self._db.execute("DELETE FROM reservations_rt WHERE id=?", (i,))
            if t0 >= step:
                self._db.execute("DELETE FROM reservations WHERE id=?", (i,))
            else:
                self._db.execute("UPDATE reservations SET t1=? WHERE id=?", (step, i))
                self._db.execute("INSERT INTO reservations_rt VALUES(?,?,?,?,?,?,?,?,?)", (i, *_rt(box, t0, step)))

    # ---- retrieve
    def _overlaps(self, table: str, box, t0: float, t1: float) -> list[tuple]:
        """Rows of `table` that meet the box during [t0, t1). The R*Tree stores rounded-out 32-bit bounds, so the
        exact columns of the row decide."""
        qx0, qy0, qz0, qx1, qy1, qz1 = box
        time = ("t.t", "t.t+1") if table == "events" else ("t.t0", "t.t1")
        return self._db.execute(
            f"SELECT t.* FROM {table}_rt r JOIN {table} t ON t.id=r.id"
            " WHERE r.ax<:x1 AND r.bx>:x0 AND r.ay<:y1 AND r.by>:y0 AND r.az<:z1 AND r.bz>:z0"
            " AND r.at<:t1 AND r.bt>:t0"
            " AND (t.x0 IS NULL OR (t.x0<:x1 AND t.x1>:x0 AND t.y0<:y1 AND t.y1>:y0 AND t.z0<:z1 AND t.z1>:z0))"
            f" AND {time[0]}<:t1 AND {time[1]}>:t0 ORDER BY t.id",
            {"x0": qx0, "y0": qy0, "z0": qz0, "x1": qx1, "y1": qy1, "z1": qz1, "t0": t0, "t1": t1}).fetchall()

    def _op_retrieve(self, q: Query, args: dict, now: int) -> dict:
        if "name" in args:
            name = args["name"]
            item = self._item(name)
            if item is None:
                raise _Fail(ENOENT)
            if not self._sees(q.vendor, "name", name, item[2]):
                raise _Fail(EACCES)
            version, step, type_, data, is_blob, *_ = self._version(name, args, item[3])
            out = {"name": name, "type": type_, "version": version, "step": step, "vendor": item[2]}
            if is_blob:
                out["data_b64"] = base64.b64encode(data).decode()
            else:
                out["data"] = json.loads(data)
            return out
        box = _box(args["region"]) if args.get("region") is not None else None
        t0, t1 = float(args.get("t0", -FOREVER)), float(args.get("t1", FOREVER))
        types = args.get("types", ("events", "reservations", "items"))
        out: dict = {}
        if "events" in types:
            if box is None:  # events without a place are not in the R*Tree
                rows = self._db.execute("SELECT * FROM events WHERE t+1>? AND t<? ORDER BY id", (t0, t1)).fetchall()
            else:
                rows = self._overlaps("events", box, t0, t1)
            out["events"] = [{"t": t, "kind": kind, "actor": actor, "claim": claim, "detail": json.loads(detail)}
                             for _, t, kind, actor, claim, detail, vendor, *_ in rows
                             if q.vendor in (OPERATOR, vendor)]
        if "reservations" in types:
            out["reservations"] = [
                {"rid": rid, "agent": agent, "vendor": vendor, "box": where, "t0": a, "t1": b}
                for _, rid, agent, vendor, a, b, *where in self._overlaps("reservations", box or _WORLD, t0, t1)
                if self._sees(q.vendor, "rid", rid, vendor)]
        if "items" in types:
            out["items"] = [
                {"name": name, "type": type_, "version": version, "vendor": vendor}
                for _, name, type_, vendor, version, *_ in self._overlaps("items", box or _WORLD, t0, t1)
                if self._sees(q.vendor, "name", name, vendor)]
        return out
