"""Baked overlays helper & tile content key (mirrors `sim/shared/overlay.js`)."""
from __future__ import annotations

import json
from typing import Any

import numpy as np

from core.env.runtime import get_query, get_tiles_base_override, read_data_bytes

KEY_FIXED = {"bldg", "bldgXZ", "bholes", "terrain"}
KEY_SKIP = {"roadVerts", "rtopA"}
_WARNED: set[str] = set()


def tiles_base() -> str:
    tb = get_tiles_base_override()
    if tb:
        return tb
    return get_query("tiles") or "tiles"


def fetch_overlay(rel: str, legacy: str | None) -> tuple[str, bytes, bool] | None:
    """Return `(path, data, is_local)` for the first of `<tiles>/overlays/<rel>` or `legacy` that exists."""
    for path, local in ((f"{tiles_base()}/overlays/{rel}", True), (legacy, False)):
        if not path:
            continue
        data = read_data_bytes(path)
        if data is not None:
            return (path, data, local)
    return None


def fetch_overlay_json(rel: str, legacy: str | None) -> Any | None:
    got = fetch_overlay(rel, legacy)
    if got is None:
        return None
    return json.loads(got[1].decode("utf-8"))


def tile_content_key(tile: dict[str, Any]) -> str:
    """64-bit hash (two 32-bit hex lanes) over compiled tile sections before ground passes."""
    S: dict[str, np.ndarray] = tile["S"]
    names = sorted(
        n
        for n, arr in S.items()
        if n in KEY_FIXED or (n not in KEY_SKIP and isinstance(arr, np.ndarray) and arr.dtype == np.float32 and (arr.size % 9 == 0))
    )
    h1 = 0x811C9DC5
    h2 = 0x9E3779B9
    M = 0xFFFFFFFF
    for n in names:
        a = S.get(n)
        if a is None or a.nbytes == 0:
            continue
        for ch in n:
            c = ord(ch)
            h1 = ((h1 ^ c) * 16777619) & M
            h2 = ((h2 ^ c) * 0x85EBCA6B) & M
        raw = np.ascontiguousarray(a).view(np.uint8)
        blen = raw.size
        n4 = blen >> 2
        if n4:
            for w in raw[: n4 * 4].view("<u4").tolist():
                h1 = ((h1 ^ w) * 16777619) & M
                rot = (w >> 16) | ((w << 16) & M)
                h2 = ((h2 ^ rot) * 0x85EBCA6B) & M
                h2 ^= h2 >> 13
        for i in range(n4 * 4, blen):
            h1 = ((h1 ^ int(raw[i])) * 16777619) & M
        h1 = ((h1 ^ blen) * 16777619) & M
        h2 = ((h2 ^ blen) * 0x85EBCA6B) & M
    return f"{h1:08x}{h2:08x}"


def entry_applies(e: dict[str, Any] | None, ckey: str | None, byte_length: int) -> bool:
    if not e:
        return False
    if e.get("ckey"):
        return e["ckey"] == ckey
    return e.get("bytes") == byte_length


def warn_stale(name: str, key: str, e: dict[str, Any], ckey: str | None) -> None:
    w = f"{name}:{key}"
    if w in _WARNED:
        return
    _WARNED.add(w)
    msg = f"key {e['ckey']}, tile {ckey}" if e.get("ckey") else f"{e.get('bytes')} bytes"
    print(f"[{name}] tile {key}: its compiled content is not the one this overlay was baked against ({msg}); not applied.")
