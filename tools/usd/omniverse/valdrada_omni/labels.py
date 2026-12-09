"""Instance segmentation and labels for the Omniverse renderer (protocol section 6).

The instance plane is the same capture's render product as rgb/depth/semantic: Replicator's
``instance_id_segmentation`` annotator is attached to that one product (no second render product), so the pass sees
exactly the frame the other planes came from. Its per-pixel numbers are SyntheticData's instance uids, not the
protocol's label ids. This module maps each uid to the label id of the road user that owns the prim, using the prim
path Replicator reports and the ``valdrada:key`` authored on the actor pool root (`pools.py`, `walker_pool.py`):

    * a uid at or below an actor root is that actor's label, so wheels and every other sub-part carry the vehicle's or
      walker's code;
    * any other uid (static scenery, sky, background) is written as 0, the protocol's class-only instance;
    * the plane is encoded with ``protocol.code_for_id`` (id * 3,635,641 mod 2^24), never with the raw label id.

Label ids are allocated sequentially in first-seen order and kept for the session by key, as the reference
`client/src/perception/segRender.js` and `instance-codes.md` specify. The key is the pool's own
``veh:<kind>:api<id>`` / ``ped:api<id>`` (API actors) or ``veh:<kind>:<id>`` / ``ped:<id>`` (the core's own actors);
the hub's `labelsOut` parses the api suffix into the Python API's ``ObjectLabel.actor_id``.

The labels block is the shape the Unreal renderer returns (``ValdradaCapture.cpp InstancesAndLabels``): camera
(pos, quat, yaw/pitch/roll, fov_y_deg, aspect, near, far, K, lonlat), instances, classes, instance_encoding and
counts. Rows carry id, code, class_id, class, key, the visible bbox/area, truncated, occlusion, the renderer-frame pose
(pos, yaw, dims, speed_mps, moving, kind) and, when ``amodal`` is requested, amodal_bbox/amodal_area.

Amodal, this renderer's documented default (the owner has not chosen between Unreal's scene-hidden second render and
Replicator's all-occluders semantics): the instance pass measures the actor's own *visible* pixels only, so the amodal
box is the union of those visible pixels' bbox with the pixel extent of the actor's 3D cuboid projected from its pool
pose and its kind's bounding box (the walker box is 0.55 x 1.75 x 0.4 m scaled by the record's sxz/sy). amodal_area is
the count of pixel centres covered by the projected cuboid's silhouette (clipped to the image), never below the
visible area; occlusion = 1 - visible/amodal_area. It is a geometric extent, not a rendered second pass, so it does
not know which pixels another object actually hides -- exactly the open decision this default documents.

Standard library and numpy; no Kit, no USD.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np

from . import protocol

VEHICLE_DEFAULT_DIMS = (1.9, 1.5, 4.6)      # UE's fallback when a kind carries no size
WALKER_DIMS = (0.55, 1.75, 0.4)             # segRender.js: a pedestrian's box at its feet
WALKER_CLASS = "pedestrian"
GEO_LAT0, GEO_LON0 = 40.7831, -73.9712
MLAT = 111132.0
MLON = 111320.0 * math.cos(math.radians(GEO_LAT0))


@dataclass
class Actor:
    """One road user the pools draw: everything a label row needs, in the renderer frame."""

    actor_id: int
    key: str
    label: int
    class_id: int
    class_name: str
    kind: str
    pos: tuple[float, float, float]
    quat: tuple[float, float, float, float]
    dims: tuple[float, float, float]
    speed: float
    moving: bool
    root: str


def _dims(value: Any) -> tuple[float, float, float]:
    """A manifest/kind size, whatever shape it arrives in, as (width_x, height_y, length_z)."""
    try:
        if isinstance(value, Mapping):
            return (float(value.get("width_x", VEHICLE_DEFAULT_DIMS[0])),
                    float(value.get("height_y", VEHICLE_DEFAULT_DIMS[1])),
                    float(value.get("length_z", VEHICLE_DEFAULT_DIMS[2])))
        seq = list(value or ())
        if len(seq) == 3:
            return (float(seq[0]), float(seq[1]), float(seq[2]))
    except (TypeError, ValueError):
        pass
    return VEHICLE_DEFAULT_DIMS


def heading(qx: float, qy: float, qz: float, qw: float) -> float:
    """three.js heading of a body rotation whose model faces +z (UE `HeadingOf`, bridge.js `hToYaw`'s input)."""
    return math.atan2(2.0 * (qx * qz + qw * qy), 1.0 - 2.0 * (qx * qx + qy * qy))


def _rotation(x: float, y: float, z: float, w: float) -> np.ndarray:
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ], dtype=np.float64)


def _paths(value: Any) -> list[str]:
    """The prim path(s) Replicator's idToLabels value carries (a string, a JSON string, or a dict)."""
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{"):
            try:
                import json
                return _paths(json.loads(text))
            except (ValueError, TypeError):
                pass
        return [value]
    if isinstance(value, Mapping):
        out: list[str] = []
        for item in value.values():
            out.extend(_paths(item))
        return out
    return []


def _camera_block(request, width: int, height: int) -> dict:
    """UE's camera block: the request's camera in this renderer's frame, its Euler angles and K."""
    cam = dict(getattr(request, "camera", None) or {})
    pos = [float(v) for v in (cam.get("pos") or (0.0, 0.0, 0.0))][:3]
    quat = [float(v) for v in (cam.get("quat") or (0.0, 0.0, 0.0, 1.0))][:4]
    while len(pos) < 3:
        pos.append(0.0)
    while len(quat) < 4:
        quat.append(0.0)
    if len(quat) == 4 and not any(quat):
        quat[3] = 1.0
    fov_y = cam.get("fov_y_deg")
    if fov_y is None:
        fov_y = float(getattr(request, "fov", 90.0) or 90.0)
    fov_y = float(fov_y)
    near = float(cam.get("near", 0.1))
    far = float(cam.get("far", 20000.0))
    aspect = float(cam.get("aspect") or (width / max(1, height)))
    x, y, z, w = quat
    m11 = 1 - 2 * (y * y + z * z)
    m13 = 2 * (x * z + w * y)
    m21 = 2 * (x * y + w * z)
    m22 = 1 - 2 * (x * x + z * z)
    m23 = 2 * (y * z - w * x)
    m31 = 2 * (x * z - w * y)
    m33 = 1 - 2 * (x * x + y * y)
    pitch = math.asin(max(-1.0, min(1.0, -m23)))
    if abs(m23) < 0.9999999:
        yaw, roll = math.atan2(m13, m33), math.atan2(m21, m22)
    else:
        yaw, roll = math.atan2(-m31, m11), 0.0
    fy = height / (2.0 * math.tan(math.radians(fov_y) * 0.5))
    K = [[round(fy, 3), 0.0, width / 2.0], [0.0, round(fy, 3), height / 2.0], [0.0, 0.0, 1.0]]
    lon = pos[0] / MLON + GEO_LON0
    lat = -pos[2] / MLAT + GEO_LAT0
    return {
        "pos": [round(v, 3) for v in pos],
        "quat": [round(v, 6) for v in quat],
        "yaw": round(yaw, 5),
        "pitch": round(pitch, 5),
        "roll": round(roll, 5),
        "fov_y_deg": fov_y,
        "aspect": round(width / max(1, height), 6),
        "near": near,
        "far": far,
        "K": K,
        "lonlat": [round(lon, 7), round(lat, 7)],
    }


class _Camera:
    """The capture camera as a projector in the renderer frame (three.js: x east, y up, z south; looks down -z)."""

    def __init__(self, request, width: int, height: int):
        self.width, self.height = int(width), int(height)
        cam = getattr(request, "camera", None) or {}
        self.pos = np.asarray(list(cam.get("pos") or (0.0, 0.0, 0.0))[:3], dtype=np.float64)
        q = list(cam.get("quat") or (0.0, 0.0, 0.0, 1.0))[:4]
        while len(q) < 4:
            q.append(0.0)
        self.rot = _rotation(*q)
        fov_y = cam.get("fov_y_deg")
        if fov_y is None:
            fov_y = float(getattr(request, "fov", 90.0) or 90.0)
        self.fy = self.height / (2.0 * math.tan(math.radians(float(fov_y)) * 0.5))
        self.near = float(cam.get("near", 0.1))

    def project(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """World points (N, 3) -> (u, v) pixels and the view-axis depth; depth <= 0 is behind the camera."""
        rel = np.asarray(points, dtype=np.float64) - self.pos[None, :]
        c = rel @ self.rot                       # R^T (p - pos)
        depth = -c[:, 2]
        with np.errstate(divide="ignore", invalid="ignore"):
            u = self.width * 0.5 + self.fy * c[:, 0] / depth
            v = self.height * 0.5 - self.fy * c[:, 1] / depth
        return u, v, depth


def _convex_hull(points: np.ndarray) -> np.ndarray:
    """Monotone-chain hull of N x 2 points (counter-clockwise, no repeated endpoint)."""
    pts = np.unique(np.asarray(points, dtype=np.float64), axis=0)
    if len(pts) <= 2:
        return pts
    pts = pts[np.lexsort((pts[:, 1], pts[:, 0]))]

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[np.ndarray] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[np.ndarray] = []
    for p in pts[::-1]:
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return np.asarray(lower[:-1] + upper[:-1])


def _hull_pixels(hull: np.ndarray, width: int, height: int) -> tuple[int, list[int] | None]:
    """Count pixel centres inside a convex hull and their bbox, clipped to the image (scanline fill)."""
    if len(hull) < 3:
        return 0, None
    xs, ys = hull[:, 0], hull[:, 1]
    y0 = max(0, int(math.floor(float(ys.min()))))
    y1 = min(height - 1, int(math.ceil(float(ys.max()))))
    if y1 < y0:
        return 0, None
    total = 0
    bx0, by0, bx1, by1 = width, y0, -1, y1
    edges = [(hull[i], hull[(i + 1) % len(hull)]) for i in range(len(hull))]
    for py in range(y0, y1 + 1):
        yc = py + 0.5
        cuts: list[float] = []
        for (ax, ay), (bx, by) in edges:
            if (ay <= yc < by) or (by <= yc < ay):
                cuts.append(ax + (yc - ay) * (bx - ax) / (by - ay))
        if len(cuts) < 2:
            continue
        cuts.sort()
        for i in range(0, len(cuts) - 1, 2):
            left = max(0, int(math.ceil(cuts[i] - 0.5)))
            right = min(width - 1, int(math.floor(cuts[i + 1] - 0.5)))
            if right < left:
                continue
            total += right - left + 1
            bx0, bx1 = min(bx0, left), max(bx1, right)
            by0, by1 = min(by0, py), max(by1, py)
    if total == 0 or bx1 < bx0:
        return 0, None
    return total, [bx0, by0, bx1 - bx0 + 1, by1 - by0 + 1]


class LabelState:
    """The pools' current actors, the session's label ids, and one capture's plane and rows.

    `update()` is called from the Kit host after every `render.state` (the pools have consumed it) and only rebuilds
    small dictionaries; `build()` is called from the capture handler and does the per-pixel work with numpy.
    """

    def __init__(self) -> None:
        self.classes: list[dict] = []
        self.class_by_name: dict[str, int] = {}
        self.class_by_id: dict[int, str] = {}
        self.kind_sizes: dict[str, tuple[float, float, float]] = {}
        self.actors: dict[int, Actor] = {}
        self.by_label: dict[int, Actor] = {}
        self.roots: dict[str, Actor] = {}
        self._labels: dict[str, int] = {}
        self._next_label = 1
        self.last_stats: dict[str, Any] = {}
        self.amodal_enabled = False
        # Replicator's uid -> prim-path table only changes when the labelled prim set changes. The fast readout
        # caches that table and rebuilds it on this generation; pose-only state updates must not bump it.
        self.generation = 0
        self._roots_sig: tuple[str, ...] = ()

    def invalidate_instance_map(self) -> None:
        """Force the cached uid -> prim-path table to be rebuilt on the next capture (attach, resize, relabel)."""
        self.generation += 1

    # ---------------------------------------------------------------- hello / state
    def configure(self, hello) -> None:
        """Register the hello's class table and vehicle-kind sizes (UE's KindSizes come from `size`)."""
        self.classes = [dict(row) for row in (getattr(hello, "classes", ()) or ())]
        self.class_by_name = {str(row.get("name")): int(row.get("id", 0)) for row in self.classes}
        self.class_by_id = {int(row.get("id", 0)): str(row.get("name")) for row in self.classes}
        self.kind_sizes = {}
        for entry in getattr(hello, "vehicle_kinds", ()) or ():
            if isinstance(entry, Mapping):
                kind = str(entry.get("kind") or entry.get("name") or "")
                if kind:
                    self.kind_sizes[kind] = _dims(entry.get("size"))

    def _label_for(self, key: str) -> int:
        label = self._labels.get(key)
        if label is None:
            label = self._labels[key] = self._next_label
            self._next_label += 1
        return label

    def update(self, vehicles, walkers, table) -> None:
        """Snapshot actors from `table.latest` (the state record, as UE reads it), not from pool draw state."""
        latest = getattr(table, "latest", {}) or {}
        actors: dict[int, Actor] = {}
        roots: dict[str, Actor] = {}
        if vehicles is not None:
            for rid in sorted(vehicles.active_actor_ids()):
                kind = vehicles.kind_for(rid)
                pose = vehicles.pose_for(rid)
                rec = latest.get(int(rid)) or {}
                if not kind or pose is None or "x" not in rec or "y" not in rec or "z" not in rec:
                    continue
                cls_name = vehicles.class_for(rid) or "car"
                cid = int(self.class_by_name.get(cls_name, 0))
                cname = self.class_by_id.get(cid, cls_name)
                dims = self.kind_sizes.get(str(kind))
                if dims is None:
                    entry = (getattr(vehicles, "kind_entries", {}) or {}).get(str(kind)) or {}
                    dims = _dims(entry.get("size") if entry.get("size") is not None else entry.get("dims"))
                if all(k in rec for k in ("qx", "qy", "qz", "qw")):
                    quat = (float(rec["qx"]), float(rec["qy"]), float(rec["qz"]), float(rec["qw"]))
                else:
                    q = rec.get("q") or (0.0, 0.0, 0.0, 1.0)
                    quat = tuple(float(v) for v in q[:4])
                key = vehicles.key_for(rid, str(kind))
                actor = Actor(int(rid), key, self._label_for(key), cid, cname, str(kind),
                              (float(rec["x"]), float(rec["y"]), float(rec["z"])), quat, dims,
                              float(rec.get("v", 0.0) or 0.0), rec.get("type") != "parked",
                              str(pose.get("path") or ""))
                actors[actor.actor_id] = actor
                if actor.root:
                    roots[actor.root] = actor
        if walkers is not None:
            for rid in sorted(walkers.active_actor_ids()):
                pose = walkers.pose_for(rid)
                rec = latest.get(int(rid)) or {}
                if pose is None or not all(k in rec for k in ("x", "y", "z", "yaw")):
                    continue
                cls_name = WALKER_CLASS
                cid = int(self.class_by_name.get(cls_name, 0))
                cname = self.class_by_id.get(cid, cls_name)
                # UE row 70: fixed 0.55 x 1.75 x 0.4 m, not the body's draw scale. The record yaw is the model's
                # heading (the walker model itself faces +X, but the record's cuboid uses the same yaw convention as
                # vehicles: rotation about Y by yaw).
                dims = WALKER_DIMS
                yaw = float(rec["yaw"])
                quat = (0.0, math.sin(0.5 * yaw), 0.0, math.cos(0.5 * yaw))
                key = walkers.key_for(rid)
                actor = Actor(int(rid), key, self._label_for(key), cid, cname, "walker",
                              (float(rec["x"]), float(rec["y"]), float(rec["z"])), quat, dims,
                              float(rec.get("v", 0.0) or 0.0), float(rec.get("amp", 0.0) or 0.0) > 0.0,
                              str(pose.get("path") or ""))
                actors[actor.actor_id] = actor
                if actor.root:
                    roots[actor.root] = actor
        self.actors, self.roots = actors, roots
        self.by_label = {a.label: a for a in actors.values()}
        sig = tuple(sorted(roots))
        if sig != self._roots_sig:
            self._roots_sig = sig
            self.generation += 1

    # ---------------------------------------------------------------- uid -> label
    def _actor_for_path(self, path: str) -> Actor | None:
        """The actor whose root is `path` or an ancestor of it (wheels and every other sub-part carry its code)."""
        actor = self.roots.get(path)
        if actor is not None:
            return actor
        walk = path
        while True:
            cut = walk.rfind("/")
            if cut <= 0:
                return None
            walk = walk[:cut]
            actor = self.roots.get(walk)
            if actor is not None:
                return actor

    @staticmethod
    def _instance_ids(raw: Any, width: int, height: int) -> np.ndarray:
        a = np.asarray(raw)
        if a.dtype == np.uint8 and a.ndim == 3 and a.shape[2] == 4:
            a = np.ascontiguousarray(a).view("<u4").reshape(a.shape[0], a.shape[1])
        a = np.asarray(a).reshape(height, width)
        if a.dtype != np.uint32:
            a = a.astype(np.uint32)
        return a

    def instance_ids(self, raw: Any, info: Mapping | None, width: int, height: int) -> tuple[np.ndarray, int]:
        """(H, W) label ids from annotator uids; second value: uid pixels with no mapping entry."""
        raw_ids = self._instance_ids(raw, width, height)
        id_to_labels = (info or {}).get("idToLabels") or {}
        flat = raw_ids.reshape(-1)
        present, inv = np.unique(flat, return_inverse=True)
        values = np.zeros(len(present), np.uint32)
        missing = np.zeros(len(present), bool)
        for i, uid in enumerate(present.tolist()):
            uid = int(uid)
            if uid <= 0:
                continue
            value = id_to_labels.get(str(uid))
            if value is None:
                value = id_to_labels.get(uid)
            if value is None:
                missing[i] = True
                continue
            actor = None
            for path in _paths(value):
                actor = self._actor_for_path(path)
                if actor is not None:
                    break
            if actor is not None:
                values[i] = actor.label
        ids = values[inv].reshape(height, width)
        unmapped = int(np.count_nonzero(missing[inv]))
        self.last_stats["unmapped_uid_px"] = unmapped
        self.last_stats["uid_px"] = int(np.count_nonzero(flat))
        self.last_stats["instance_px"] = int(np.count_nonzero(ids))
        self.last_stats["mapped_static_px"] = int(np.count_nonzero(
            (flat != 0) & ~missing[inv] & (values[inv] == 0)))
        return ids, unmapped

    def instance_ids_from_semantic(self, raw: Any, info: Mapping | None, width: int, height: int
                                   ) -> tuple[np.ndarray, int]:
        """Label ids from semantic_segmentation with the second `valdrada_key` type; keys come from idToLabels."""
        raw_ids = self._instance_ids(raw, width, height)
        id_to_labels = (info or {}).get("idToLabels") or {}
        key_to_label = {a.key: a.label for a in self.actors.values()}
        flat = raw_ids.reshape(-1)
        present, inv = np.unique(flat, return_inverse=True)
        values = np.zeros(len(present), np.uint32)
        for i, uid in enumerate(present.tolist()):
            uid = int(uid)
            if uid <= 0:
                continue
            value = id_to_labels.get(str(uid))
            if value is None:
                value = id_to_labels.get(uid)
            if isinstance(value, Mapping):
                key = value.get("valdrada_key") or value.get("valdrada:key")
                if key is not None:
                    values[i] = key_to_label.get(str(key), 0)
            elif isinstance(value, str) and value.startswith("{"):
                try:
                    import json
                    parsed = json.loads(value)
                    key = parsed.get("valdrada_key") if isinstance(parsed, Mapping) else None
                    if key is not None:
                        values[i] = key_to_label.get(str(key), 0)
                except (ValueError, TypeError):
                    pass
        ids = values[inv].reshape(height, width)
        self.last_stats["instance_px"] = int(np.count_nonzero(ids))
        self.last_stats["unmapped_uid_px"] = 0
        self.last_stats["mapped_static_px"] = 0
        return ids, 0

    # ---------------------------------------------------------------- rows
    def labels_block(self, request, ids: np.ndarray, width: int, height: int) -> dict:
        """The protocol's labels block for one capture, from the label-id plane."""
        flat = ids.reshape(-1)
        index = np.nonzero(flat)[0]
        if len(index):
            vals = flat[index]
            uniq, inv = np.unique(vals, return_inverse=True)
            order = np.argsort(inv, kind="stable")
            inv = inv[order]
            index = index[order]
            xs, ys = index % width, index // width
            starts = np.searchsorted(inv, np.arange(len(uniq)), side="left")
            ends = np.append(starts[1:], len(inv))
            counts = ends - starts
            xmin = np.minimum.reduceat(xs, starts)
            ymin = np.minimum.reduceat(ys, starts)
            xmax = np.maximum.reduceat(xs, starts)
            ymax = np.maximum.reduceat(ys, starts)
        else:
            uniq = np.zeros(0, np.int64)
            counts = np.zeros(0, np.int64)
            xmin = ymin = xmax = ymax = np.zeros(0, np.int64)
        minimum = max(1, int(getattr(request, "min_pixels", 30) or 0))
        want_amodal = max(0, int(getattr(request, "amodal", 0) or 0)) if self.amodal_enabled else 0
        camera = _Camera(request, width, height) if want_amodal else None
        rows: list[dict] = []
        for k, label in enumerate(uniq.tolist()):
            area = int(counts[k])
            actor = self.by_label.get(int(label))
            if actor is None or area < minimum:
                continue
            x0, y0, x1, y1 = int(xmin[k]), int(ymin[k]), int(xmax[k]), int(ymax[k])
            bbox = [x0, y0, x1 - x0 + 1, y1 - y0 + 1]
            row = {
                "id": int(label),
                "code": int(protocol.code_for_id(label)),
                "class_id": int(actor.class_id),
                "class": actor.class_name,
                "key": actor.key,
                "bbox": bbox,
                "area": area,
                "truncated": bool(x0 <= 0 or y0 <= 0 or x1 >= width - 1 or y1 >= height - 1),
                "pose": {
                    "pos": [round(float(v), 2) for v in actor.pos],
                    "yaw": round(heading(*actor.quat), 3),
                    "dims": [float(v) for v in actor.dims],
                    "speed_mps": round(float(actor.speed), 2),
                    "moving": bool(actor.moving),
                    "kind": actor.kind,
                },
            }
            rows.append(row)
        rows.sort(key=lambda r: -r["area"])
        if want_amodal:
            for row in rows[:want_amodal]:
                actor = self.by_label.get(int(row["id"]))
                if actor is None:
                    continue
                amodal_bbox, amodal_area, occlusion = self._amodal(actor, row["bbox"], int(row["area"]), camera)
                row["amodal_bbox"] = amodal_bbox
                row["amodal_area"] = int(amodal_area)
                row["occlusion"] = float(occlusion)
        self.last_stats.update({"rows": len(rows), "row_px": int(sum(r["area"] for r in rows)),
                                "instance_px": int(np.count_nonzero(flat))})
        return {
            "frame": int(getattr(request, "frame", 0)),
            "camera": _camera_block(request, width, height),
            "instances": rows,
            "classes": [dict(c) for c in self.classes],
            "instance_encoding": {"mul": protocol.ID_MUL, "inv": protocol.ID_INV, "mod": protocol.ID_MOD},
            "counts": {"instances": len(rows), "unlabeled_id_px": int(self.last_stats.get("unmapped_uid_px", 0))},
        }

    def _amodal(self, actor: Actor, visible: list[int], area: int, camera: _Camera
                ) -> tuple[list[int], int, float]:
        """Union of the visible bbox and the projected 3D cuboid; area from the cuboid's silhouette."""
        w, h, l = actor.dims
        px, py, pz = actor.pos
        center = np.array([[px, py + h * 0.5, pz]], dtype=np.float64)
        local = np.array([[sx * w * 0.5, sy * h * 0.5, sz * l * 0.5]
                          for sx in (-1.0, 1.0) for sy in (-1.0, 1.0) for sz in (-1.0, 1.0)], dtype=np.float64)
        world = center + local @ _rotation(*actor.quat).T
        u, v, depth = camera.project(world)
        front = depth > max(camera.near, 1e-3)
        bbox = list(visible)
        amodal_area = int(area)
        if int(front.sum()) >= 4:
            pts = np.stack([u[front], v[front]], axis=1)
            pts = pts[np.isfinite(pts).all(axis=1)]
            hull = _convex_hull(pts)
            count, hull_bbox = _hull_pixels(hull, camera.width, camera.height) if len(hull) >= 3 else (0, None)
            if hull_bbox is not None and count > 0:
                hx, hy, hw, hh = hull_bbox
                ux0 = min(visible[0], hx)
                uy0 = min(visible[1], hy)
                ux1 = max(visible[0] + visible[2], hx + hw)
                uy1 = max(visible[1] + visible[3], hy + hh)
                bbox = [int(ux0), int(uy0), int(ux1 - ux0), int(uy1 - uy0)]
                amodal_area = max(amodal_area, int(count))
        occlusion = 0.0 if amodal_area <= area else round(1.0 - float(area) / float(amodal_area), 4)
        return bbox, amodal_area, occlusion
