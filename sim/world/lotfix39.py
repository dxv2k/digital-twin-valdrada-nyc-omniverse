"""LF39 baked lot/lawn/parked-car overlays (mirrors `sim/world/lotfix39.js`)."""
from __future__ import annotations

import struct
from typing import Any

import numpy as np

from core.env.runtime import flag_on
from sim.shared.geo import FURN
from sim.shared.overlay import entry_applies, fetch_overlay_json, warn_stale

_DATA: Any = None
_LOADED = False
_APPLIED: set[str] = set()


def lf39_enabled() -> bool:
    return flag_on("lf39", True)


def lf39_load() -> Any:
    global _DATA, _LOADED
    if not _LOADED:
        _LOADED = True
        if lf39_enabled():
            try:
                _DATA = fetch_overlay_json("lf39.json", "data/lf39/lf39.json")
            except Exception:
                _DATA = None
    return _DATA


def _cat(a: np.ndarray | None, b: np.ndarray) -> np.ndarray:
    if a is None or a.size == 0:
        return b
    return np.concatenate([a, b])


def lf39_apply(key: str, tile: dict[str, Any], byte_length: int, data: Any = None, ckey: str | None = None) -> int:
    if data is None:
        data = lf39_load()
    if not lf39_enabled() or not data or not tile or not tile.get("S") or tile.get("lf39Done"):
        return 0
    e = (data.get("tiles") or {}).get(key)
    if not e:
        return 0
    if not entry_applies(e, ckey, byte_length):
        warn_stale("lf39", key, e, ckey)
        return 0
    tile["lf39Done"] = True
    _APPLIED.add(key)
    S: dict[str, np.ndarray] = tile["S"]
    n = 0
    bldgs = e.get("b") or []
    if bldgs:
        old = S["bldg"].tobytes()
        buf = bytearray(len(old) + len(bldgs) * 44)
        buf[: len(old)] = old
        xz: list[float] = []
        start = S["bldgXZ"].size // 2
        for i, b in enumerate(bldgs):
            o = len(old) + i * 44
            ring = b["ring"]
            rgb = b["rgb"]
            struct.pack_into(
                "<IHhff8BfffIHBB",
                buf,
                o,
                start,
                len(ring),
                0,
                float(b["baseY"]),
                float(b["h"]),
                int(b["floors"]) & 0xFF,
                int(b["style"]) & 0xFF,
                int(rgb[0]) & 0xFF,
                int(rgb[1]) & 0xFF,
                int(rgb[2]) & 0xFF,
                int(b["roofKind"]) & 0xFF,
                int(b["flags"]) & 0xFF,
                int(b["lit"]) & 0xFF,
                float(b["floorH"]),
                float(b["winW"]),
                float(b["storeH"]),
                0,
                min(65000, int(b["area"])),
                int(b["colorVar"]) & 0xFF,
                0,
            )
            for rx, rz in ring:
                xz.append(float(rx))
                xz.append(float(rz))
            start += len(ring)
        S["bldg"] = np.frombuffer(bytes(buf), dtype="<u1").copy()
        S["bldgXZ"] = _cat(S["bldgXZ"], np.array(xz, dtype="<f4"))
        n += len(bldgs)

    trees = e.get("t") or []
    if trees:
        old_f = S.get("furn")
        old_b = old_f.tobytes() if (old_f is not None and old_f.size > 0) else b""
        buf = bytearray(len(old_b) + len(trees) * 20)
        buf[: len(old_b)] = old_b
        for i, (x, y, z, sp, dbh, rot) in enumerate(trees):
            struct.pack_into("<4B4f", buf, len(old_b) + i * 20, FURN.TREE, int(sp) & 0xFF, int(dbh) & 0xFF, 0, float(x), float(y), float(z), float(rot))
        S["furn"] = np.frombuffer(bytes(buf), dtype="<u1").copy()
        n += len(trees)

    g_runs = e.get("g") or []
    if g_runs:
        c = float(e.get("cell") or 1.5)
        y = float(e["gy"])
        cnt = len(g_runs) // 3
        add = np.empty(cnt * 18, dtype="<f4")
        for idx in range(cnt):
            i = idx * 3
            x0, z0 = float(g_runs[i]), float(g_runs[i + 1])
            x1, z1 = x0 + float(g_runs[i + 2]), z0 + c
            o = idx * 18
            add[o : o + 18] = (x0, y, z0, x0, y, z1, x1, y, z0, x1, y, z0, x0, y, z1, x1, y, z1)
        S["grass"] = _cat(S.get("grass"), add)
        n += cnt * 2
    return n


def lf39_stalls(key: str) -> list[Any]:
    if not lf39_enabled() or not _DATA or key not in _APPLIED:
        return []
    e = (_DATA.get("tiles") or {}).get(key)
    return (e and e.get("p")) or []
