"""GF38 baked ground-gap patches (mirrors `sim/city/groundFix38.js`)."""
from __future__ import annotations

import json
import struct
from typing import Any

import numpy as np

from core.env.runtime import flag_on, read_data_bytes
from sim.shared.overlay import entry_applies, fetch_overlay, tiles_base, warn_stale

_IDX: Any = None
_IDX_LOADED = False
_BIN_BASE = "data/gf38"


def gf38_enabled() -> bool:
    return flag_on("gf38", True)


def gf38_index() -> Any:
    global _IDX, _IDX_LOADED, _BIN_BASE
    if not _IDX_LOADED:
        _IDX_LOADED = True
        if gf38_enabled():
            got = fetch_overlay("gf38/index.json", "data/gf38/index.json")
            if got is not None:
                _, raw, local = got
                _BIN_BASE = f"{tiles_base()}/overlays/gf38" if local else "data/gf38"
                try:
                    _IDX = json.loads(raw.decode("utf-8"))
                except Exception:
                    _IDX = None
    return _IDX


def gf38_parse(buf: bytes) -> dict[str, Any]:
    n = struct.unpack_from("<I", buf, 0)[0]
    h = json.loads(buf[4 : 4 + n].decode("utf-8"))
    f = np.frombuffer(buf, dtype="<f4", offset=4 + n).copy()
    kinds = {k: f[o : o + c] for k, (o, c) in h["kinds"].items()}
    return {"key": h["key"], "kinds": kinds}


def gf38_load(key: str, byte_length: int, ckey: str | None = None) -> dict[str, Any] | None:
    if not gf38_enabled():
        return None
    idx = gf38_index()
    e = (idx.get("tiles") or {}).get(key) if idx else None
    if not e:
        return None
    if not entry_applies(e, ckey, byte_length):
        warn_stale("gf38", key, e, ckey)
        return None
    raw = read_data_bytes(f"{_BIN_BASE}/{key}.bin")
    return gf38_parse(raw) if raw is not None else None


def gf38_apply(tile: dict[str, Any], data: dict[str, Any] | None) -> int:
    if not gf38_enabled() or not data or not tile or not tile.get("S") or tile.get("groundFix38Done"):
        return 0
    tile["groundFix38Done"] = True
    S: dict[str, np.ndarray] = tile["S"]
    n = 0
    for k, add in data["kinds"].items():
        if add.size == 0:
            continue
        a = S.get(k)
        S[k] = add.copy() if (a is None or a.size == 0) else np.concatenate([a, add])
        n += add.size // 9
    return n
