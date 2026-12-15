"""Streaming manager: LOD chunks, L0 loaded grid, landmarks & fades (mirrors `core/streaming/stream.mjs`)."""
from __future__ import annotations

import math
import re
from typing import Any, Callable

FADE_S = 0.45
HYSTERESIS = 0.8
EVICT_AFTER_S = 4.0

DEFAULT_TIERS: dict[str, dict[str, Any]] = {
    "low": {"sse": 3.0, "maxBytes": 384 << 20, "maxNodes": 48, "grid": 5},
    "medium": {"sse": 2.0, "maxBytes": 640 << 20, "maxNodes": 96, "grid": 7},
    "high": {"sse": 1.0, "maxBytes": 1024 << 20, "maxNodes": 160, "grid": 9},
    "cinematic": {"sse": 1.0, "maxBytes": 2048 << 20, "maxNodes": 320, "grid": 11, "viewFar": 2500},
}

_LKEY_RE = re.compile(r"^L(\d+)_(-?\d+)_(-?\d+)$")


def tier_params(t: dict[str, Any] | None, name: str | None = None) -> dict[str, Any]:
    tname = name or (t.get("name") if isinstance(t, dict) else None) or "low"
    base = DEFAULT_TIERS.get(tname) or DEFAULT_TIERS.get((t or {}).get("name", "")) or DEFAULT_TIERS["low"]
    if not isinstance(t, dict):
        return {"name": name or "low", **base}
    lod = t.get("lod") or {}
    lg = t.get("loadedGrid") or {}
    return {
        "name": name or t.get("name") or "low",
        "sse": t.get("screenErrorPx", t.get("sse", base["sse"])),
        "maxBytes": lod.get("maxBytes", t.get("maxBytes", base["maxBytes"])),
        "maxNodes": lod.get("maxNodes", t.get("maxNodes", base["maxNodes"])),
        "grid": lg.get("cells", t.get("grid", base["grid"])),
        "viewFar": lg.get("viewFar", t.get("viewFar", base.get("viewFar", 0))),
    }


tierParams = tier_params


def normalize_lod(index: dict[str, Any]) -> dict[str, Any]:
    levels: dict[str, dict[str, Any]] = {}
    chunks: list[dict[str, Any]] = []
    for lv, L in (index.get("levels") or {}).items():
        levels[str(lv)] = {"size": L["size"], "err": L["err"]}
    for a, v in (index.get("chunks") or {}).items():
        m = _LKEY_RE.match(a)
        if m:
            lv = int(m.group(1))
            linfo = levels.get(str(lv))
            b_info = v.get("bytes")
            chunks.append({
                "key": a,
                "level": lv,
                "i": int(m.group(2)),
                "j": int(m.group(3)),
                "box": list(v["bounds"][:6]),
                "err": linfo["err"] if linfo else 0.0,
                "bytes": b_info.get("glb", 0) if b_info else 0,
                "src": v,
            })
        else:
            lv = int(a)
            linfo = levels.get(str(lv))
            err = linfo["err"] if linfo else 0.0
            for ij, c in v.items():
                is_, js_ = ij.split("_", 1)
                cb = c["b"]
                chunks.append({
                    "key": f"L{lv}_{ij}",
                    "level": lv,
                    "i": int(is_),
                    "j": int(js_),
                    "box": [cb[0], cb[4], cb[1], cb[2], cb[5], cb[3]],
                    "err": err,
                    "bytes": c.get("bytes") or 0,
                    "src": c,
                })
    return {"levels": levels, "chunks": chunks}


normalizeLod = normalize_lod


def normalize_cells(index: dict[str, Any] | None) -> dict[str, Any]:
    if not index or not index.get("cells"):
        return {"size": 128, "cells": {}}
    cells = {}
    for k, c in index["cells"].items():
        b_info = c.get("bytes")
        b_tot = (b_info.get("glb", 0) + b_info.get("sidecar", 0)) if b_info else 0
        cells[k] = {"key": k, "box": c["bounds"], "bytes": b_tot, "hash": c.get("hash")}
    return {"size": index.get("cellSize") or 128, "cells": cells}


normalizeCells = normalize_cells


def normalize_landmarks(reg: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not reg:
        return []
    lm = reg.get("landmarks")
    if isinstance(lm, list):
        lst = lm
    else:
        lst = [{"key": k, **v} for k, v in (lm or {}).items()]
    out = []
    for l in lst:
        l6 = l.get("l6")
        if l6 and not (l6.get("ni") or l6.get("tris")):
            continue
        out.append({
            "key": l["key"],
            "drawnBy": l.get("drawnBy") or None,
            "box": l.get("bounds") or None,
            "center": l.get("center") or None,
        })
    return out


normalizeLandmarks = normalize_landmarks


def box_dist(b: list[float], p: dict[str, Any]) -> float:
    px, py, pz = p["x"], p["y"], p["z"]
    dx = max(b[0] - px, 0.0, px - b[3])
    dy = max(b[1] - py, 0.0, py - b[4])
    dz = max(b[2] - pz, 0.0, pz - b[5])
    return math.sqrt(dx * dx + dy * dy + dz * dz)


boxDist = box_dist


def px_per_rad(cam: dict[str, Any]) -> float:
    h = cam.get("heightPx") or 1080.0
    fov = cam.get("fovV") or 60.0
    return h / (2.0 * math.tan((fov * math.pi) / 360.0))


pxPerRad = px_per_rad


class _Node:
    __slots__ = (
        "key", "lv", "i", "j", "box", "err", "bytes",
        "children", "parent", "persistent", "resident",
        "alpha", "target", "mode", "refined", "wantAt",
    )

    def __init__(self, c: dict[str, Any], persistent: bool) -> None:
        self.key: str = c["key"]
        self.lv: int = c["level"]
        self.i: int = c["i"]
        self.j: int = c["j"]
        self.box: list[float] = c["box"]
        self.err: float = float(c["err"])
        self.bytes: int = int(c["bytes"])
        self.children: list[_Node] = []
        self.parent: _Node | None = None
        self.persistent = persistent
        self.resident = False
        self.alpha = 0.0
        self.target = 0
        self.mode = 0
        self.refined = False
        self.wantAt = -1e9


class StreamManager:
    def __init__(
        self,
        *,
        lod: dict[str, Any],
        cells: dict[str, Any] | None = None,
        landmarks: list[dict[str, Any]] | None = None,
        tier: dict[str, Any] | None = None,
        finest: int = 4,
        persistent_level: int = 6,
        persistentLevel: int | None = None,
        fade_s: float = FADE_S,
        fadeS: float | None = None,
        hysteresis: float = HYSTERESIS,
    ) -> None:
        if persistentLevel is not None:
            persistent_level = persistentLevel
        if fadeS is not None:
            fade_s = fadeS
        self.tier = tier or tier_params(None, "low")
        self.sse = float(self.tier["sse"])
        self.finest = finest
        self.fadeS = float(fade_s)
        self.hysteresis = float(hysteresis)
        self.cells = cells or {"size": 128, "cells": {}}
        self.landmarks = landmarks or []
        self.nodes: dict[str, _Node] = {}
        self.roots: list[_Node] = []
        for c in lod["chunks"]:
            if c["level"] < finest:
                continue
            self.nodes[c["key"]] = _Node(c, c["level"] == persistent_level)
        for n in self.nodes.values():
            if n.persistent:
                self.roots.append(n)
            if n.lv > finest:
                for dz in (0, 1):
                    for dx in (0, 1):
                        ch = self.nodes.get(f"L{n.lv - 1}_{n.i * 2 + dx}_{n.j * 2 + dz}")
                        if ch is not None:
                            n.children.append(ch)
                            ch.parent = n
        self.roots.sort(key=lambda a: a.key)
        self.cellKeep: set[str] = set()
        self.fading = 0
        self.t = 0.0
        self.lastDraw: set[_Node] = set()

    def set_tier(self, tier: dict[str, Any]) -> None:
        self.tier = tier
        self.sse = float(tier["sse"])

    setTier = set_tier

    def update(
        self,
        *,
        cameras: list[dict[str, Any]],
        dt: float = 0.0,
        resident: Callable[[str], bool] = lambda _k: True,
        bytes_of: Callable[[str], int] | None = None,
        bytesOf: Callable[[str], int] | None = None,
    ) -> dict[str, Any]:
        if bytesOf is not None:
            bytes_of = bytesOf
        self.t += max(0.0, dt)
        now = self.t
        cams = [{**c, "K": px_per_rad(c)} for c in cameras]
        for n in self.nodes.values():
            was = n.resident
            n.resident = bool(resident(n.key))
            if was and not n.resident:
                n.alpha = 0.0
                n.target = 0
                n.refined = False
        draw: set[_Node] = set()
        want: set[_Node] = set()
        for r in self.roots:
            self._select(r, cams, draw, want, now)
        fading = 0
        for n in self.nodes.values():
            if not n.resident:
                continue
            tgt = 1 if n in draw else 0
            if tgt != n.target:
                n.target = tgt
                if tgt == 1 and not self._covered(n):
                    n.alpha = 1.0
            if n.alpha != n.target:
                if n.target:
                    n.alpha = min(1.0, n.alpha + dt / self.fadeS)
                else:
                    n.alpha = max(0.0, n.alpha - dt / self.fadeS)
                fading += 1
            n.mode = 0 if n.target else 1
        self.fading = fading
        requests = [
            n.key
            for n in sorted(
                (n for n in want if not n.resident),
                key=lambda n: (0 if n.persistent else 1, self._dist(n, cams), n.key),
            )
        ]
        evict = self._evict(now, bytes_of)
        self.lastDraw = draw
        return {
            "chunks": self._chunk_states(),
            "requests": requests,
            "evict": evict,
            "cells": self._cells(cams),
            "landmarks": [l["key"] for l in self.landmarks],
            "fading": fading,
        }

    def _chunk_states(self) -> list[list[Any]]:
        out = [[n.key, n.alpha, n.mode] for n in self.nodes.values() if n.resident and (n.alpha > 0.0 or n.target > 0)]
        out.sort(key=lambda a: a[0])
        return out

    def state(self, key: str) -> dict[str, Any] | None:
        n = self.nodes.get(key)
        return {"alpha": n.alpha, "target": n.target, "mode": n.mode, "refined": n.refined} if n else None

    def _dist(self, n: _Node, cams: list[dict[str, Any]]) -> float:
        d = math.inf
        for c in cams:
            bd = box_dist(n.box, c)
            if bd < d:
                d = bd
        return d

    def _sse(self, n: _Node, cams: list[dict[str, Any]]) -> float:
        s = 0.0
        for c in cams:
            val = (n.err * c["K"]) / max(1.0, box_dist(n.box, c))
            if val > s:
                s = val
        return s

    def _covered(self, n: _Node) -> bool:
        if n.parent and n.parent.resident and n.parent.alpha > 0.0:
            return True
        return self._covered_down(n)

    def _covered_down(self, n: _Node) -> bool:
        for c in n.children:
            if c.resident and (c.alpha > 0.0 or self._covered_down(c)):
                return True
        return False

    def _select(self, n: _Node, cams: list[dict[str, Any]], draw: set[_Node], want: set[_Node], now: float) -> None:
        n.wantAt = now
        if not n.resident:
            want.add(n)
            return
        kids = n.children
        if not kids:
            draw.add(n)
            return
        sse = self._sse(n, cams)
        want_refine = sse > self.sse * self.hysteresis if n.refined else sse > self.sse
        if want_refine:
            all_res = True
            for c in kids:
                c.wantAt = now
                if not c.resident:
                    all_res = False
                    want.add(c)
            settled = n.alpha == n.target
            if all_res and (n.refined or settled):
                n.refined = True
                for c in kids:
                    self._select(c, cams, draw, want, now)
                return
        if n.refined:
            busy = any(c.alpha != c.target for c in kids)
            if busy:
                for c in kids:
                    self._select(c, cams, draw, want, now)
                return
        n.refined = False
        draw.add(n)

    def _evict(self, now: float, bytes_of: Callable[[str], int] | None) -> list[str]:
        total_b = 0
        count = 0
        cand: list[tuple[_Node, int]] = []
        for n in self.nodes.values():
            if n.persistent or not n.resident:
                continue
            b = bytes_of(n.key) if bytes_of else n.bytes
            total_b += b
            count += 1
            if n.alpha == 0.0 and n.target == 0 and now - n.wantAt > EVICT_AFTER_S:
                cand.append((n, b))
        out: list[str] = []
        max_b = self.tier["maxBytes"]
        max_n = self.tier["maxNodes"]
        if total_b <= max_b and count <= max_n:
            return out
        cand.sort(key=lambda it: (it[0].wantAt, it[0].key))
        for n, b in cand:
            if total_b <= max_b and count <= max_n:
                break
            out.append(n.key)
            n.alpha = 0.0
            n.target = 0
            n.refined = False
            total_b -= b
            count -= 1
        return out

    def _cells(self, cams: list[dict[str, Any]]) -> dict[str, list[str]]:
        S = float(self.cells["size"])
        N = int(self.tier.get("grid") or 0)
        h = N // 2
        H = h + 1
        in_grid: set[str] = set()
        keep: set[str] = set()
        vf = float(self.tier.get("viewFar") or 0.0)
        for c in cams:
            cx = math.floor(c["x"] / S)
            cz = math.floor(c["z"] / S)
            for dz in range(-H, H + 1):
                for dx in range(-H, H + 1):
                    k = f"{cx + dx}_{cz + dz}"
                    if abs(dx) <= h and abs(dz) <= h:
                        in_grid.add(k)
                    else:
                        keep.add(k)
            if vf > 0.0 and c.get("q"):
                qx, qy, qz, qw = c["q"]
                fx = -(2.0 * (qx * qz + qw * qy))
                fz = -(1.0 - 2.0 * (qx * qx + qy * qy))
                fl = math.hypot(fx, fz)
                if fl > 1e-3:
                    fx /= fl
                    fz /= fl
                    fov_v = float(c.get("fovV") or 58.0)
                    half = math.atan(math.tan((fov_v * math.pi) / 360.0) * 16.0 / 9.0) + (8.0 * math.pi) / 180.0
                    cos_h = math.cos(min(half, math.pi * 0.5))
                    r = math.ceil(vf / S)
                    for dz in range(-r, r + 1):
                        for dx in range(-r, r + 1):
                            ex = (cx + dx + 0.5) * S - c["x"]
                            ez = (cz + dz + 0.5) * S - c["z"]
                            d = math.hypot(ex, ez)
                            if d > vf or d < 1.0:
                                continue
                            if (ex * fx + ez * fz) / d >= cos_h or d < S * 1.5:
                                in_grid.add(f"{cx + dx}_{cz + dz}")
        nxt = set(in_grid)
        for k in self.cellKeep:
            if k in keep:
                nxt.add(k)
        self.cellKeep = nxt
        cells_map = self.cells["cells"]
        baked = []
        missing = []
        for k in sorted(nxt):
            if k in cells_map:
                baked.append(k)
            else:
                missing.append(k)
        return {"baked": baked, "missing": missing}

    def persistent_keys(self) -> list[str]:
        return [n.key for n in self.roots]

    persistentKeys = persistent_keys

    def drawn_per_level(self) -> dict[int, int]:
        d: dict[int, int] = {}
        for n in self.lastDraw:
            d[n.lv] = d.get(n.lv, 0) + 1
        return d

    drawnPerLevel = drawn_per_level
