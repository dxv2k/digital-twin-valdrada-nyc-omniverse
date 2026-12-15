"""Headless runtime environment, paths, query flags, disk fetch, and seeded PRNG.

Mirrors `core/env/shim.mjs` semantics (including bit-exact `sfc32` / `splitmix32` PRNG
and `VALDRADA_TILES` / `VALDRADA_TILES_BASE` overrides).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

ROOT: Path = Path(__file__).resolve().parents[2]
PUBLIC: Path = ROOT / "data"

# Query parameters (equivalent to browser `location.search`), set by core/serve.py or tests
_QUERY_PARAMS: dict[str, str] = {}


def set_query(params: dict[str, str] | str | None) -> None:
    """Set simulation query flags (mirrors setting `globalThis.location.search`)."""
    _QUERY_PARAMS.clear()
    if not params:
        return
    if isinstance(params, str):
        q = params[1:] if params.startswith("?") else params
        for k, vs in parse_qs(q, keep_blank_values=True).items():
            if vs:
                _QUERY_PARAMS[k] = vs[-1]
    else:
        for k, v in params.items():
            _QUERY_PARAMS[str(k)] = str(v)


def get_query(name: str, default: str | None = None) -> str | None:
    return _QUERY_PARAMS.get(name, default)


def flag_on(name: str, default: bool = True) -> bool:
    v = _QUERY_PARAMS.get(name)
    if v is None:
        return default
    return v != "0"


# OV39: active tiles base for overlay lookups
_TILES_BASE_OVERRIDE: str | None = None


def set_tiles_base(path: str | Path | None) -> None:
    global _TILES_BASE_OVERRIDE
    _TILES_BASE_OVERRIDE = str(path) if path is not None else None


def get_tiles_base_override() -> str | None:
    return _TILES_BASE_OVERRIDE


def tiles_dir_default() -> Path:
    env = os.environ.get("VALDRADA_TILES")
    return Path(env).resolve() if env else (PUBLIC / "tiles")


# Disk data loading (replaces browser fetch() in headless core)
fetch_log: list[tuple[str, int]] = []


def read_data_bytes(rel_or_abs: str | Path) -> bytes | None:
    """Read bytes from `data/<rel>` (or absolute path under VALDRADA_TILES_BASE). Returns None if missing."""
    s = str(rel_or_abs).split("?", 1)[0]
    tb = _TILES_BASE_OVERRIDE
    if tb and (s.startswith(tb + "/") or s.startswith(tb + os.sep)):
        p = Path(s)
        if not p.is_file():
            fetch_log.append((s, 404))
            return None
        fetch_log.append((s, 200))
        return p.read_bytes()
    rel = s.lstrip("/")
    p_lex = Path(os.path.normpath(str(PUBLIC / rel)))
    pub_lex = Path(os.path.normpath(str(PUBLIC)))
    try:
        p_lex.relative_to(pub_lex)
    except ValueError:
        fetch_log.append((s, 404))
        return None
    p = p_lex.resolve()
    if not p.is_file():
        fetch_log.append((s, 404))
        return None
    fetch_log.append((s, 200))
    return p.read_bytes()


def read_data_json(rel_or_abs: str | Path) -> Any | None:
    b = read_data_bytes(rel_or_abs)
    if b is None:
        return None
    return json.loads(b.decode("utf-8"))


def read_pkg_json(rel: str | Path) -> Any:
    """Read JSON from repository root (`ROOT / rel`, e.g. `sim/_data/...`)."""
    p = (ROOT / str(rel).lstrip("/")).resolve()
    p.relative_to(ROOT.resolve())
    return json.loads(p.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Exact 32-bit JS arithmetic + seeded PRNG (splitmix32 -> sfc32)
# ---------------------------------------------------------------------------

def u32(x: int) -> int:
    return x & 0xFFFFFFFF


def i32(x: int) -> int:
    x &= 0xFFFFFFFF
    return x - 0x100000000 if (x & 0x80000000) else x


def imul32(a: int, b: int) -> int:
    return i32((a & 0xFFFFFFFF) * (b & 0xFFFFFFFF))


class _SeededRng:
    def __init__(self, seed: int = 1) -> None:
        self.a = 0
        self.b = 0
        self.c = 0
        self.d = 0
        self.seed(seed)

    def seed(self, seed: int) -> None:
        s = (seed & 0xFFFFFFFF) or 0x9E3779B9
        s = i32(s)

        def sm() -> int:
            nonlocal s
            s = i32(s + 0x9E3779B9)
            z = s
            z = imul32(z ^ ((z & 0xFFFFFFFF) >> 16), 0x85EBCA6B)
            z = imul32(z ^ ((z & 0xFFFFFFFF) >> 13), 0xC2B2AE35)
            return (z ^ ((z & 0xFFFFFFFF) >> 16)) & 0xFFFFFFFF

        self.a = sm()
        self.b = sm()
        self.c = sm()
        self.d = sm()
        for _ in range(16):
            self()

    def __call__(self) -> float:
        a = self.a & 0xFFFFFFFF
        b = self.b & 0xFFFFFFFF
        c = self.c & 0xFFFFFFFF
        d = self.d & 0xFFFFFFFF
        t = (a + b) & 0xFFFFFFFF
        a = (b ^ (b >> 9)) & 0xFFFFFFFF
        b = (c + ((c << 3) & 0xFFFFFFFF)) & 0xFFFFFFFF
        c = (((c << 21) & 0xFFFFFFFF) | (c >> 11)) & 0xFFFFFFFF
        d = (d + 1) & 0xFFFFFFFF
        r = (t + d) & 0xFFFFFFFF
        c = (c + r) & 0xFFFFFFFF
        self.a, self.b, self.c, self.d = a, b, c, d
        return r / 4294967296.0


_RNG = _SeededRng(1)


def seed_random(seed: int):
    """Reset the global deterministic simulation PRNG (`sfc32`) and return it."""
    _RNG.seed(seed)
    return _RNG


def rng() -> float:
    """Return the next uniform float in [0, 1) from the seeded simulation PRNG."""
    return _RNG()
