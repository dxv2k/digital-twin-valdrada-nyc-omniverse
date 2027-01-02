"""The core's actor state: the ATRK v1 frame block and the actor table a USD layer draws (docs/specs/actor-tracks.md).

`parse_frame_block` decodes the blob of render.state with numpy structured dtypes, straight from the writer
(core/tracks/format.mjs `frameBlock`): 52-byte vehicle records, 44-byte walker records, one signal state byte per
signalised junction and 72-byte train car records, all little-endian. The frame is the tiles' frame: metres, x east,
y up, z south (north is -z) — the same frame as the exported USD stages, so no axis swap is needed on the Kit side.

`ActorTable` applies the state's `actors.add` / `actors.remove` records and the per-tick frame block and returns an
`ActorDiff` (adds, removes, the ids whose body pose moved) for the layer that writes USD prims. Static fields an add
record carries (a vehicle's kind name, paint, seed; a walker's variant; a parked vehicle's pose) are merged with the
frame block's per-tick rows in `latest`.

Standard library plus numpy; no Kit or USD.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

import numpy as np

VEHICLE_BYTES = 52
WALKER_BYTES = 44
TRAIN_BYTES = 72
API_IDS_BELOW = 1_000_000          # the recorder's own ids start here; API actors keep their API id

VEHICLE_DTYPE = np.dtype([
    ("id", "<u4"),
    ("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
    ("qx", "<f4"), ("qy", "<f4"), ("qz", "<f4"), ("qw", "<f4"),
    ("v", "<f4"), ("spin", "<f4"), ("steer", "<f4"), ("bend", "<f4"),
    ("lamps", "u1"), ("flags", "u1"), ("kind", "<u2"),
])

WALKER_DTYPE = np.dtype([
    ("id", "<u4"),
    ("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("yaw", "<f4"),
    ("v", "<f4"), ("phase", "<f4"), ("hz", "<f4"), ("sxz", "<f4"), ("sy", "<f4"),
    ("amp", "u1"), ("pose", "u1"), ("pace", "<u2"),
])

TRAIN_DTYPE = np.dtype([
    ("id", "<u4"),
    ("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("yaw", "<f4"),
    ("ta_x", "<f4"), ("ta_y", "<f4"), ("ta_z", "<f4"), ("ta_yaw", "<f4"),
    ("tb_x", "<f4"), ("tb_y", "<f4"), ("tb_z", "<f4"), ("tb_yaw", "<f4"),
    ("roll", "<f4"), ("doors", "<f4"), ("v", "<f4"),
    ("lamps", "u1"), ("kind", "u1"), ("flags", "u1"), ("side", "i1"),
    ("num", "u1"), ("dest", "u1"), ("reserved", "<u2"),
])

assert VEHICLE_DTYPE.itemsize == VEHICLE_BYTES
assert WALKER_DTYPE.itemsize == WALKER_BYTES
assert TRAIN_DTYPE.itemsize == TRAIN_BYTES

SIGNAL_NAMES = ("red", "amber", "green")


def api_to_tile(x: float, y: float, z: float) -> tuple[float, float, float]:
    """API frame (x east, y north, z up) -> tile frame (x east, y up, z south)."""
    return float(x), float(z), float(-y)


def tile_to_api(x: float, y: float, z: float) -> tuple[float, float, float]:
    """Tile frame (x east, y up, z south) -> API frame (x east, y north, z up)."""
    return float(x), float(-z), float(y)


def decode_signal(byte: int) -> tuple[int, int]:
    """A signal state byte: bits 0-1 the north-south axis, bits 2-3 the east-west axis (0 red, 1 amber, 2 green)."""
    b = int(byte) & 0xFF
    return b & 3, (b >> 2) & 3


def signal_names(byte: int) -> tuple[str, str]:
    ns, ew = decode_signal(byte)
    return SIGNAL_NAMES[min(ns, 2)], SIGNAL_NAMES[min(ew, 2)]


def quat_yaw(qx: float, qy: float, qz: float, qw: float) -> float:
    """Heading about +y from a quaternion in the tile frame, radians (a vehicle model faces +z at yaw 0)."""
    return float(np.arctan2(2.0 * (qw * qy + qx * qz), 1.0 - 2.0 * (qy * qy + qx * qx)))


@dataclass
class FrameBlock:
    """One decoded ATRK v1 frame block (a render.state blob)."""

    vehicles: np.ndarray
    walkers: np.ndarray
    signal_bytes: np.ndarray
    trains: np.ndarray

    @classmethod
    def empty(cls) -> "FrameBlock":
        return cls(np.zeros(0, VEHICLE_DTYPE), np.zeros(0, WALKER_DTYPE),
                   np.zeros(0, np.uint8), np.zeros(0, TRAIN_DTYPE))

    @property
    def counts(self) -> dict:
        return {"vehicles": len(self.vehicles), "walkers": len(self.walkers),
                "signals": len(self.signal_bytes), "trains": len(self.trains)}

    @property
    def vehicle_ids(self) -> np.ndarray:
        return self.vehicles["id"]

    @property
    def vehicle_positions(self) -> np.ndarray:
        return np.stack([self.vehicles["x"], self.vehicles["y"], self.vehicles["z"]], axis=-1) \
            if len(self.vehicles) else np.zeros((0, 3), np.float32)

    @property
    def vehicle_quats(self) -> np.ndarray:
        return np.stack([self.vehicles["qx"], self.vehicles["qy"], self.vehicles["qz"],
                         self.vehicles["qw"]], axis=-1) if len(self.vehicles) else np.zeros((0, 4), np.float32)

    @property
    def vehicle_yaws(self) -> np.ndarray:
        v = self.vehicles
        if not len(v):
            return np.zeros(0, np.float32)
        return np.arctan2(2.0 * (v["qw"] * v["qy"] + v["qx"] * v["qz"]),
                          1.0 - 2.0 * (v["qy"] * v["qy"] + v["qx"] * v["qx"])).astype(np.float32)

    @property
    def walker_ids(self) -> np.ndarray:
        return self.walkers["id"]

    @property
    def walker_positions(self) -> np.ndarray:
        return np.stack([self.walkers["x"], self.walkers["y"], self.walkers["z"]], axis=-1) \
            if len(self.walkers) else np.zeros((0, 3), np.float32)

    @property
    def walker_amp(self) -> np.ndarray:
        """The walk amplitude as a fraction: 0 standing, 1 walking."""
        return self.walkers["amp"].astype(np.float32) / 255.0

    @property
    def walker_pace(self) -> np.ndarray:
        """The walk-rate factor (the u16 is pace x 10000)."""
        return self.walkers["pace"].astype(np.float32) / 10000.0

    @property
    def train_ids(self) -> np.ndarray:
        return self.trains["id"]

    def signal_states(self) -> list[tuple[int, int]]:
        return [decode_signal(b) for b in self.signal_bytes]

    def __len__(self) -> int:
        return len(self.vehicles) + len(self.walkers) + len(self.trains)


def parse_frame_block(blob: bytes | bytearray | memoryview) -> FrameBlock:
    """Decode one ATRK v1 frame block (docs/specs/actor-tracks.md; core/tracks/format.mjs `frameBlock`)."""
    b = memoryview(blob)
    if len(b) < 8:
        raise ValueError(f"a frame block needs its 8-byte header, got {len(b)} bytes")
    nv, nw, ns, nt = (int(v) for v in np.frombuffer(b, dtype="<u2", count=4, offset=0))
    need = 8 + nv * VEHICLE_BYTES + nw * WALKER_BYTES + ((ns + 3) & ~3) + nt * TRAIN_BYTES
    if len(b) < need:
        raise ValueError(f"a frame block of {nv} vehicles, {nw} walkers, {ns} signals and {nt} train cars needs "
                         f"{need} bytes, got {len(b)}")
    off = 8
    vehicles = np.frombuffer(b, dtype=VEHICLE_DTYPE, count=nv, offset=off)
    off += nv * VEHICLE_BYTES
    walkers = np.frombuffer(b, dtype=WALKER_DTYPE, count=nw, offset=off)
    off += nw * WALKER_BYTES
    signal_bytes = np.frombuffer(b, dtype=np.uint8, count=ns, offset=off)
    off += (ns + 3) & ~3
    trains = np.frombuffer(b, dtype=TRAIN_DTYPE, count=nt, offset=off)
    return FrameBlock(vehicles, walkers, signal_bytes, trains)


@dataclass
class ActorDiff:
    """What one render.state changed, for the layer that writes USD prims."""

    frame: int = 0
    timestamp: float = 0.0
    dt: float = 0.0
    adds: list[dict] = field(default_factory=list)
    removes: list[int] = field(default_factory=list)
    moved: list[int] = field(default_factory=list)
    moved_vehicles: list[int] = field(default_factory=list)
    moved_walkers: list[int] = field(default_factory=list)
    moved_trains: list[int] = field(default_factory=list)
    env: dict = field(default_factory=dict)
    view: dict = field(default_factory=dict)
    block: FrameBlock | None = None

    @property
    def counts(self) -> dict:
        return self.block.counts if self.block is not None else {}


def _row_dict(row: np.void, kind: str) -> dict:
    """One structured row as Python values; the record's `kind` byte array is a kind *index*."""
    d: dict[str, Any] = {"type": kind}
    for name in row.dtype.names:
        d["kind_index" if name == "kind" else name] = row[name].item()
    return d


class ActorTable:
    """The actors the core draws: static add records, per-tick poses, and the diff each state makes."""

    def __init__(self):
        self.static: dict[int, dict] = {}          # id -> the add record (type, kind name, paint, variant, ...)
        self.latest: dict[int, dict] = {}          # id -> static fields merged with this frame's row
        self.block: FrameBlock = FrameBlock.empty()
        self.diff: ActorDiff | None = None
        self.env: dict = {}
        self.view: dict = {}
        self.signal_list: list[dict] = []
        self.props: list[list] = []               # the newest set of props (protocol.StateEvent.props)
        self.props_rev = 0                        # goes up with every set received
        self.vehicle_kinds: list[dict] = []       # the hello's index -> kind table (name, size, hubs, articulated)
        self._last_pose: dict[int, tuple] = {}

    # ---------------------------------------------------------------- public views
    @property
    def vehicles(self) -> np.ndarray:
        return self.block.vehicles

    @property
    def walkers(self) -> np.ndarray:
        return self.block.walkers

    @property
    def trains(self) -> np.ndarray:
        return self.block.trains

    @property
    def counts(self) -> dict:
        c = self.block.counts
        c["static"] = len(self.static)
        c["parked"] = sum(1 for r in self.static.values() if r.get("type") == "parked")
        return c

    def set_kinds(self, vehicle_kinds) -> None:
        """Register the hello's `vehicle_kinds` table: the frame block carries only a per-session kind index."""
        self.vehicle_kinds = [{**dict(k), "index": i} for i, k in enumerate(vehicle_kinds or ())]

    def kind_entry(self, kind_index: int) -> dict | None:
        """The hello's entry for a kind index (kind name, size, wheelbase, hubs, articulated), or None."""
        i = int(kind_index)
        return self.vehicle_kinds[i] if 0 <= i < len(self.vehicle_kinds) else None

    def kind_name(self, kind_index: int) -> str | None:
        """The kind name a per-session index refers to (the prototype key: out/usd/vehicles/<kind>.usda)."""
        entry = self.kind_entry(kind_index)
        return entry.get("kind") if entry is not None else None

    def vehicle_kind_names(self) -> list[int | None]:
        """The resolved kind name of each vehicle row, aligned with table.vehicles."""
        return [self.kind_name(k) for k in self.block.vehicles["kind"]]

    def walker_variants(self) -> list[int | None]:
        """The crowd variant of each walker row, from its add record (a walker's record carries no variant)."""
        return [self.static.get(int(w["id"]), {}).get("variant") for w in self.block.walkers]

    def by_id(self, actor_id: int) -> dict | None:
        return self.latest.get(int(actor_id))

    def ids(self) -> list[int]:
        return sorted(self.latest)

    def signal_states(self) -> list[dict]:
        """The per-junction state bytes decoded with the signal list the core sent."""
        if not len(self.block.signal_bytes):
            return []
        out = []
        for i, byte in enumerate(self.block.signal_bytes):
            ns, ew = decode_signal(byte)
            item: dict[str, Any] = {"ns": ns, "ew": ew,
                                    "ns_name": SIGNAL_NAMES[min(ns, 2)], "ew_name": SIGNAL_NAMES[min(ew, 2)]}
            if i < len(self.signal_list):
                s = self.signal_list[i]
                item.update({k: s.get(k) for k in ("id", "key", "x", "z") if k in s})
            out.append(item)
        return out

    # ---------------------------------------------------------------- apply
    def add(self, records: Iterable[Mapping]) -> list[dict]:
        """Apply actors.add records; returns the ones actually new (a re-sent add only refreshes its fields)."""
        new: list[dict] = []
        for rec in records:
            if not isinstance(rec, Mapping) or "id" not in rec:
                continue
            rid = int(rec["id"])
            fresh = rid not in self.static
            self.static[rid] = {**self.static.get(rid, {}), **dict(rec)}
            if fresh:
                new.append(self.static[rid])
        return new

    def remove(self, ids: Iterable[int]) -> list[int]:
        gone: list[int] = []
        for rid in ids:
            rid = int(rid)
            had = self.static.pop(rid, None)
            self.latest.pop(rid, None)
            self._last_pose.pop(rid, None)
            if had is not None:
                gone.append(rid)
        return gone

    def apply_frame(self, block: FrameBlock) -> ActorDiff:
        """Apply one frame block: poses and auxiliary state; returns the diff (no adds/removes)."""
        prev = self._last_pose
        cur: dict[int, tuple] = {}
        moved_v: list[int] = []
        moved_w: list[int] = []
        moved_t: list[int] = []

        for row in block.vehicles:
            rid = int(row["id"])
            if rid not in self.static:
                self.static[rid] = {"id": rid, "type": "vehicle", **({"api": True} if rid < API_IDS_BELOW else {})}
            rec = {**self.static[rid], **_row_dict(row, "vehicle")}
            name = self.kind_name(row["kind"])
            if name is not None:
                rec.setdefault("kind", name)     # a frame-only row has no name; resolve it from the hello's table
            rec["yaw"] = quat_yaw(row["qx"], row["qy"], row["qz"], row["qw"])
            self.latest[rid] = rec
            pose = (float(row["x"]), float(row["y"]), float(row["z"]),
                    float(row["qx"]), float(row["qy"]), float(row["qz"]), float(row["qw"]))
            cur[rid] = pose
            old = prev.get(rid)
            if old is not None and any(abs(a - b) > 1e-6 for a, b in zip(pose, old)):
                moved_v.append(rid)

        for row in block.walkers:
            rid = int(row["id"])
            if rid not in self.static:
                self.static[rid] = {"id": rid, "type": "walker", **({"api": True} if rid < API_IDS_BELOW else {})}
            rec = {**self.static[rid], **_row_dict(row, "walker")}
            rec["amp"] = float(row["amp"]) / 255.0
            rec["pace"] = float(row["pace"]) / 10000.0
            self.latest[rid] = rec
            pose = (float(row["x"]), float(row["y"]), float(row["z"]), float(row["yaw"]))
            cur[rid] = pose
            old = prev.get(rid)
            if old is not None and any(abs(a - b) > 1e-6 for a, b in zip(pose, old)):
                moved_w.append(rid)

        for row in block.trains:
            rid = int(row["id"])
            if rid not in self.static:
                self.static[rid] = {"id": rid, "type": "train"}
            rec = {**self.static[rid], **_row_dict(row, "train")}
            self.latest[rid] = rec
            pose = (float(row["x"]), float(row["y"]), float(row["z"]), float(row["yaw"]),
                    float(row["ta_x"]), float(row["ta_y"]), float(row["ta_z"]), float(row["ta_yaw"]),
                    float(row["tb_x"]), float(row["tb_y"]), float(row["tb_z"]), float(row["tb_yaw"]))
            cur[rid] = pose
            old = prev.get(rid)
            if old is not None and any(abs(a - b) > 1e-6 for a, b in zip(pose, old)):
                moved_t.append(rid)

        # parked vehicles and other static-only records keep their add-record pose
        for rid, rec in self.static.items():
            if rid in self.latest:
                continue
            if all(k in rec for k in ("x", "y", "z")):
                q = rec.get("q") or (0.0, 0.0, 0.0, 1.0)
                self.latest[rid] = dict(rec)
                cur[rid] = (float(rec["x"]), float(rec["y"]), float(rec["z"]), *map(float, q))
            else:
                self.latest[rid] = dict(rec)

        self._last_pose = cur
        self.block = block
        self.diff = ActorDiff(moved=moved_v + moved_w + moved_t, moved_vehicles=moved_v,
                              moved_walkers=moved_w, moved_trains=moved_t,
                              env=self.env, view=self.view, block=block)
        return self.diff

    def apply_state(self, state) -> ActorDiff:
        """Apply one protocol.StateEvent: adds, removes, then its frame block."""
        adds = self.add(state.adds) if getattr(state, "adds", None) else []
        removes = self.remove(state.removes) if getattr(state, "removes", None) else []
        if getattr(state, "signals", None) is not None:
            self.signal_list = list(state.signals)
        if getattr(state, "props", None) is not None:
            self.props = state.props
            self.props_rev += 1
        if getattr(state, "env", None):
            self.env = dict(state.env)
        if getattr(state, "view", None):
            self.view = dict(state.view)
        blobs = getattr(state, "blobs", ()) or ()
        if blobs:
            block = parse_frame_block(blobs[0])
        else:
            block = FrameBlock.empty()
        diff = self.apply_frame(block)
        diff.frame = int(getattr(state, "frame", 0))
        diff.timestamp = float(getattr(state, "timestamp", 0.0))
        diff.dt = float(getattr(state, "dt", 0.0))
        diff.adds = adds
        diff.removes = removes
        diff.env = self.env
        diff.view = self.view
        return diff
