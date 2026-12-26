"""Tracks (spec 4.7, DESIGN K13): association of detections to actors, unknown tracks, the region index.

Time stamps. A report and a detection queued between tick k and tick k+1 describe the same instant; the
tuples returned to actors carry `last_tick = k` for them. Internally `ingested` is k+1, the tick that took
them in; an older report is extrapolated over `now - ingested` ticks.
"""
from __future__ import annotations

from typing import Optional

import numpy as np

_CELL_OFFSET = 1 << 20
_CELL_STRIDE = 1 << 22


def _cells(pos: np.ndarray, size: float) -> tuple[np.ndarray, np.ndarray]:
    c = np.clip(np.floor(pos[:, :2] / size), -_CELL_OFFSET, _CELL_OFFSET).astype(np.int64) + _CELL_OFFSET + 1
    return c[:, 0], c[:, 1]


def _pairs(d: np.ndarray, p: np.ndarray, gate) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """All (detection, point, squared distance) with distance <= gate (a number, or one per point)."""
    size = float(np.max(gate))
    px, py = _cells(p, size)
    key = px * _CELL_STRIDE + py
    order = np.argsort(key, kind="stable")
    skey = key[order]
    dx, dy = _cells(d, size)
    base = dx * _CELL_STRIDE + dy
    di_all, pi_all, d2_all = [], [], []
    gate2 = np.square(np.broadcast_to(np.asarray(gate, dtype=np.float64), (len(p),)))
    for k in (-1, 0, 1):                             # cells (cx+k, cy-1 .. cy+1) are contiguous keys
        lo = np.searchsorted(skey, base + k * _CELL_STRIDE - 1, "left")
        hi = np.searchsorted(skey, base + k * _CELL_STRIDE + 1, "right")
        n = hi - lo
        total = int(n.sum())
        if total == 0:
            continue
        di = np.repeat(np.arange(len(d)), n)
        first = np.cumsum(n) - n
        pi = order[np.arange(total) - np.repeat(first - lo, n)]
        diff = d[di] - p[pi]
        d2 = np.einsum("ij,ij->i", diff, diff)
        ok = d2 <= gate2[pi]
        di_all.append(di[ok])
        pi_all.append(pi[ok])
        d2_all.append(d2[ok])
    if not di_all:
        e = np.empty(0, dtype=np.int64)
        return e, e, np.empty(0)
    return np.concatenate(di_all), np.concatenate(pi_all), np.concatenate(d2_all)


def nearest(d: np.ndarray, p: np.ndarray, gate) -> np.ndarray:
    """Index of the nearest point of `p` within the gate for each row of `d`, -1 if none. Ties: lowest index."""
    out = np.full(len(d), -1, dtype=np.int64)
    if len(d) == 0 or len(p) == 0:
        return out
    di, pi, d2 = _pairs(d, p, gate)
    order = np.lexsort((pi, d2, di))
    di, pi = di[order], pi[order]
    first = np.ones(len(di), dtype=bool)
    first[1:] = di[1:] != di[:-1]
    out[di[first]] = pi[first]
    return out


def _group_means(labels: np.ndarray, pos: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    cnt = np.bincount(labels, minlength=n)
    s = np.stack([np.bincount(labels, weights=pos[:, i], minlength=n) for i in range(3)], axis=1)
    return cnt, s / np.maximum(cnt, 1)[:, None]


def cluster(pos: np.ndarray, gate: float) -> np.ndarray:
    """Centres (K, 3) of groups of detections of one object, in order of their first detection.

    Detections in one cube of half the gate are always within the gate of each other, so they are first
    collapsed to their mean (this bounds the number of pairs); means within the gate are then linked.
    """
    if len(pos) == 0:
        return np.empty((0, 3))
    cube = np.clip(np.floor(pos / (gate / 2)), -(1 << 40), 1 << 40)
    _, first, inv = np.unique(cube, axis=0, return_index=True, return_inverse=True)
    inv = inv.reshape(-1)
    rank = np.empty(len(first), dtype=np.int64)
    rank[np.argsort(first)] = np.arange(len(first))
    inv = rank[inv]
    cnt, mean = _group_means(inv, pos, len(first))
    i, j, _ = _pairs(mean, mean, gate)
    label = np.arange(len(mean))
    while True:
        new = label.copy()
        np.minimum.at(new, i, label[j])
        if np.array_equal(new, label):
            break
        label = new
    roots, lab = np.unique(label, return_inverse=True)
    lab = lab.reshape(-1)
    w = np.bincount(lab, weights=cnt)
    s = np.stack([np.bincount(lab, weights=mean[:, k] * cnt) for k in range(3)], axis=1)
    return s / w[:, None]


class UnknownTrack:
    __slots__ = ("id", "x", "y", "z", "vx", "vy", "vz", "has_v", "ingested")

    def __init__(self, tid: int, x: float, y: float, z: float, now: int) -> None:
        self.id = tid
        self.x, self.y, self.z = x, y, z
        self.vx = self.vy = self.vz = 0.0
        self.has_v = False
        self.ingested = now

    def as_tuple(self) -> tuple:
        return (self.id, 0, self.x, self.y, self.z, self.vx, self.vy, self.vz, self.ingested - 1)


class TrackTable:
    """At most `nr_tracks` tracks: one per actor that has reported (its last report; track id = actor id),
    the others unknown (track ids from `nr_actors` up, never reused)."""

    def __init__(self, nr_tracks: int, nr_actors: int, gate_m: float, v_max: float, tick_s: float, ttl: int,
                 region_max_m: float) -> None:
        self._cap = nr_tracks
        self._gate = gate_m
        self._gate_new = gate_m + v_max * tick_s
        self._tick_s = tick_s
        self._ttl = ttl
        self._cell = region_max_m / 4                 # a region touches at most 5 x 5 cells
        self._region_max = region_max_m
        self._rep = np.zeros((nr_actors, 6))          # last report: position, velocity
        self._rep_tick = np.zeros(nr_actors, dtype=np.int64)
        self._reported = np.zeros(nr_actors, dtype=bool)
        self._tracked = np.zeros(nr_actors, dtype=bool)
        self._n_actor = 0
        self._next_id = nr_actors
        self.unknown: dict[int, UnknownTrack] = {}
        self._index: Optional[dict[tuple[int, int], list[tuple]]] = None
        # result of the last observe(), read by the conformance step
        self.unassociated = np.empty((0, 3))
        self._det = np.empty((0, 3))
        self._det_actor = np.empty(0, dtype=np.int64)

    def __len__(self) -> int:
        return self._n_actor + len(self.unknown)

    # ---- actors
    def store_reports(self, ids: np.ndarray, reports: np.ndarray, now: int) -> bool:
        """`reports` (n, >= 6). False if the table had no room for a track of every reporting actor."""
        self._rep[ids] = reports[:, :6]
        self._rep_tick[ids] = now
        self._reported[ids] = True
        new = ids[~self._tracked[ids]]
        room = self._cap - len(self)
        self._tracked[new[:max(room, 0)]] = True
        self._n_actor += min(len(new), max(room, 0))
        return len(new) <= room

    def forget_actor(self, aid: int) -> None:
        self._reported[aid] = False
        if self._tracked[aid]:
            self._tracked[aid] = False
            self._n_actor -= 1

    # ---- one tick
    def observe(self, det: np.ndarray, now: int):
        """Associates this tick's detections (M, 3) and updates the unknown tracks.

        Returns (actor ids seen, their mean detected positions, new tracks, dropped tracks, table was full).
        """
        self._index = None
        aids = np.flatnonzero(self._reported)
        det_actor = np.zeros(len(det), dtype=np.int64)
        seen, seen_pos = aids[:0], np.empty((0, 3))
        if len(det) and len(aids):
            rep = self._rep[aids]
            dt = (now - self._rep_tick[aids]) * self._tick_s
            idx = nearest(det, rep[:, :3] + rep[:, 3:] * dt[:, None], self._gate)
            hit = idx >= 0
            cnt, mean = _group_means(idx[hit], det[hit], len(aids))
            got = cnt > 0
            seen, seen_pos = aids[got], mean[got]
            det_actor[hit] = aids[idx[hit]]
        self._det, self._det_actor = det, det_actor
        self.unassociated = rest = det[det_actor == 0]
        new, full = [], False
        if len(rest):
            if self.unknown:
                rest = self._update_unknown(rest, now)
            centres = cluster(rest, self._gate).tolist()
            for x, y, z in centres:
                if len(self) >= self._cap:
                    full = True
                    break
                t = UnknownTrack(self._next_id, x, y, z, now)
                self._next_id += 1
                self.unknown[t.id] = t
                new.append(t)
        dropped = [t for t in self.unknown.values() if now - t.ingested > self._ttl]
        for t in dropped:
            del self.unknown[t.id]
        return seen, seen_pos, new, dropped, full

    def _update_unknown(self, det: np.ndarray, now: int) -> np.ndarray:
        """Matches detections to unknown tracks by predicted position; returns those that match none."""
        tracks = list(self.unknown.values())
        ts = self._tick_s
        pred = np.array([(t.x + t.vx * (now - t.ingested) * ts, t.y + t.vy * (now - t.ingested) * ts,
                          t.z + t.vz * (now - t.ingested) * ts) for t in tracks])
        gate = np.array([self._gate if t.has_v else self._gate_new for t in tracks])
        idx = nearest(det, pred, gate)
        hit = idx >= 0
        cnt, mean = _group_means(idx[hit], det[hit], len(tracks))
        for t, n, (x, y, z) in zip(tracks, cnt.tolist(), mean.tolist()):
            if n == 0:
                continue
            dt = (now - t.ingested) * ts
            vx, vy, vz = (x - t.x) / dt, (y - t.y) / dt, (z - t.z) / dt
            if t.has_v:                               # smoothing: mean of the old estimate and the new one
                vx, vy, vz = (vx + t.vx) / 2, (vy + t.vy) / 2, (vz + t.vz) / 2
            t.x, t.y, t.z, t.vx, t.vy, t.vz = x, y, z, vx, vy, vz
            t.has_v = True
            t.ingested = now
        return det[~hit]

    def detections_of(self, aid: int) -> np.ndarray:
        """This tick's detections associated with one actor."""
        return self._det[self._det_actor == aid]

    # ---- read('/city/tracks', region)
    def region_ok(self, region) -> bool:
        if not isinstance(region, (tuple, list)) or len(region) != 6:
            return False
        try:
            x0, y0, z0, x1, y1, z1 = region
            m = self._region_max
            return bool(0 <= x1 - x0 <= m and 0 <= y1 - y0 <= m and 0 <= z1 - z0 <= m)
        except TypeError:
            return False

    def _build_index(self) -> dict:
        ids = np.flatnonzero(self._tracked)
        rep = self._rep[ids]
        idl = ids.tolist()
        rows = list(zip(idl, idl, *rep.T.tolist(), (self._rep_tick[ids] - 1).tolist()))
        rows += [t.as_tuple() for t in self.unknown.values()]
        index: dict[tuple[int, int], list[tuple]] = {}
        size = self._cell
        for r in rows:
            key = (int(r[2] // size), int(r[3] // size))
            b = index.get(key)
            if b is None:
                index[key] = [r]
            else:
                b.append(r)
        self._index = index
        return index

    def read(self, region) -> list[tuple]:
        """Tracks inside the box (metres), as of the last tick. The caller has checked `region_ok`."""
        index = self._index
        if index is None:
            index = self._build_index()
        x0, y0, z0, x1, y1, z1 = region
        size = self._cell
        out = []
        ys = range(int(y0 // size), int(y1 // size) + 1)
        for cx in range(int(x0 // size), int(x1 // size) + 1):
            for cy in ys:
                b = index.get((cx, cy))
                if b is not None:
                    for r in b:
                        if x0 <= r[2] <= x1 and y0 <= r[3] <= y1 and z0 <= r[4] <= z1:
                            out.append(r)
        return out
