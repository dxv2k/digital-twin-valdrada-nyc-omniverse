"""Binary tile parser and building/road/furniture iterators (mirrors `sim/world/tiledata.js`)."""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any, Iterator

import numpy as np

from core.env.runtime import flag_on
from sim.shared.geo import BF, STYLE, project

_DATA_DIR = Path(__file__).resolve().parents[1] / "_data"

_DTYPE_MAP: dict[str, Any] = {
    "Float32Array": np.dtype("<f4"),
    "Uint8Array": np.dtype("<u1"),
    "Uint32Array": np.dtype("<u4"),
    "Int16Array": np.dtype("<i2"),
    "Uint16Array": np.dtype("<u2"),
}

_BUILDING_OVERRIDES: list[dict[str, Any]] | None = None
_GAPFILL_FIX: list[list[float]] | None = None
_RT_OVR: list[tuple[dict[str, Any], float, float]] | None = None
_GF_IDX: dict[str, list[list[float]]] | None = None


def _load_tables() -> None:
    global _BUILDING_OVERRIDES, _GAPFILL_FIX, _RT_OVR, _GF_IDX
    if _BUILDING_OVERRIDES is None:
        with open(_DATA_DIR / "landmark_spec.json", "r", encoding="utf-8") as f:
            _BUILDING_OVERRIDES = json.load(f)["BUILDING_OVERRIDES"]
        _RT_OVR = [(o, *project(o["lon"], o["lat"])) for o in _BUILDING_OVERRIDES]
    if _GAPFILL_FIX is None:
        with open(_DATA_DIR / "gapfill_fix.json", "r", encoding="utf-8") as f:
            _GAPFILL_FIX = json.load(f)["GAPFILL_FIX"]
        idx: dict[str, list[list[float]]] = {}
        for row in _GAPFILL_FIX:
            k = f"{math.floor(row[0] / 512)}_{math.floor(row[1] / 512)}"
            idx.setdefault(k, []).append(row)
        _GF_IDX = idx


def _gf_near(org: list[float]) -> list[list[float]]:
    _load_tables()
    assert _GF_IDX is not None
    tx = math.floor(org[0] / 512)
    tz = math.floor(org[1] / 512)
    out: list[list[float]] = []
    for dz in (-1, 0, 1):
        for dx in (-1, 0, 1):
            lst = _GF_IDX.get(f"{tx + dx}_{tz + dz}")
            if lst:
                out.extend(lst)
    return out


def _ring_area(xz: np.ndarray, start: int, length: int) -> float:
    a = 0.0
    j = length - 1
    for i in range(length):
        a += float(xz[(start + j) * 2]) * float(xz[(start + i) * 2 + 1]) - float(xz[(start + i) * 2]) * float(xz[(start + j) * 2 + 1])
        j = i
    return abs(a) * 0.5


def _in_ring(xz: np.ndarray, start: int, length: int, ox: float, oz: float, x: float, z: float) -> bool:
    inside = False
    j = length - 1
    for i in range(length):
        xi = float(xz[(start + i) * 2]) + ox
        zi = float(xz[(start + i) * 2 + 1]) + oz
        xj = float(xz[(start + j) * 2]) + ox
        zj = float(xz[(start + j) * 2 + 1]) + oz
        if (zi > z) != (zj > z) and x < ((xj - xi) * (z - zi)) / (zj - zi) + xi:
            inside = not inside
        j = i
    return inside


def _apply_read_override(b: dict[str, Any], o: dict[str, Any]) -> None:
    st = o.get("style")
    if st and st in STYLE:
        b["style"] = STYLE[st]
    if o.get("color"):
        b["r"], b["g"], b["b"] = o["color"][0], o["color"][1], o["color"][2]
    if o.get("roofKind") is not None:
        b["roofKind"] = (b["roofKind"] & ~7) | o["roofKind"]
    for f in o.get("set") or ():
        if f in BF:
            b["flags"] |= BF[f]
    for f in o.get("clear") or ():
        if f in BF:
            b["flags"] &= ~BF[f]
    if o.get("floors"):
        b["floors"] = o["floors"]
    if o.get("floorH"):
        b["floorH"] = o["floorH"]
    if o.get("winW"):
        b["winW"] = o["winW"]
    if o.get("storeH") is not None:
        b["storeH"] = o["storeH"]
    if o.get("wall"):
        b["wall"] = o["wall"]
    if o.get("base"):
        b["baseWall"] = o["base"]["wall"]
        b["baseFloors"] = o["base"]["floors"]
    if o.get("roof"):
        b["campusRoof"] = o["roof"]
    if o.get("memb") is not None:
        b["roofKind"] = (b["roofKind"] & ~24) | ((o["memb"] & 3) << 3)
        b["membO"] = o["memb"] & 3
    if o.get("landmarkId") is not None:
        b["landmarkId"] = o["landmarkId"]
    if o.get("noBalc"):
        b["noBalc"] = True
    if o.get("height"):
        b["height"] = o["height"]
    if o.get("drop"):
        b["drop"] = True


def parse_tile(buf: bytes | bytearray | memoryview) -> dict[str, Any]:
    """Parse a binary `.bin` tile (CTL1 format) into `{header, S}` with numpy arrays."""
    mv = memoryview(buf)
    magic, h_len = struct.unpack_from("<II", mv, 0)
    if magic != 0x43544C31:
        raise ValueError("bad tile magic")
    header = json.loads(bytes(mv[8 : 8 + h_len]).decode("utf-8"))
    base = 8 + h_len + ((4 - ((8 + h_len) % 4)) % 4)
    sections: dict[str, np.ndarray] = {}
    for s in header["sections"]:
        dt = _DTYPE_MAP[s["type"]]
        off = base + s["offset"]
        nbytes = s["length"] * dt.itemsize
        sections[s["name"]] = np.frombuffer(mv, dtype=dt, count=s["length"], offset=off).copy()
        if off + nbytes > len(mv):
            raise ValueError(f"section {s['name']} past EOF")
    return {"header": header, "S": sections}


def buildings_of(tile: dict[str, Any]) -> Iterator[dict[str, Any]]:
    _load_tables()
    rw13 = flag_on("rw13", True)
    rto = flag_on("rto", True)
    gf69 = flag_on("gf69", True)

    meta = tile["S"]["bldg"]
    raw = meta.tobytes()
    n = len(raw) // 44
    hdr = tile.get("header") or {}
    org = hdr.get("origin")
    near: list[tuple[dict[str, Any], float, float]] = []
    if rto and org and _RT_OVR is not None:
        ox, oz = org[0], org[1]
        near = [r for r in _RT_OVR if ox - 150 < r[1] < ox + 662 and oz - 150 < r[2] < oz + 662]
    gf = _gf_near(org) if (gf69 and org) else []
    xz = tile["S"].get("bldgXZ")

    for i in range(n):
        o = i * 44
        start, length, landmark_id, base_y, height = struct.unpack_from("<IHhff", raw, o)
        floors, style, r, g, b_col, roof_kind, flags, lit_u8 = struct.unpack_from("<8B", raw, o + 16)
        floor_h, win_w, store_h, blind, area, color_var_u8, front_u8 = struct.unpack_from("<fffIHBB", raw, o + 24)
        if rw13 and style == 5 and win_w >= 2.3:
            win_w = 1.75
        rec: dict[str, Any] = {
            "i": i,
            "start": start,
            "len": length,
            "landmarkId": landmark_id,
            "baseY": base_y,
            "height": height,
            "floors": floors,
            "style": style,
            "r": r,
            "g": g,
            "b": b_col,
            "roofKind": roof_kind,
            "flags": flags,
            "lit": lit_u8 / 255.0,
            "floorH": floor_h,
            "winW": win_w,
            "storeH": store_h,
            "blind": blind,
            "area": area,
            "colorVar": color_var_u8 / 255.0,
            "frontIdx": front_u8 - 1,
        }
        if gf and rec["height"] <= 25.0 and xz is not None and org is not None:
            for f in gf:
                if not _in_ring(xz, rec["start"], rec["len"], org[0], org[1], f[0], f[1]):
                    continue
                area_ring = _ring_area(xz, rec["start"], rec["len"])
                if not (f[2] * 0.9 - 1.0 < area_ring < f[2] * 1.1 + 1.0):
                    continue
                if f[3] == 0:
                    rec["drop"] = True
                elif rec["height"] > f[3]:
                    rec["height"] = f[3]
                    rec["floors"] = 1
                break
        if near and xz is not None and org is not None:
            for ovr, rx, rz in near:
                if _in_ring(xz, rec["start"], rec["len"], org[0], org[1], rx, rz):
                    _apply_read_override(rec, ovr)
        if rec.get("drop"):
            continue
        if rec["storeH"] > 0.0 and rec["height"] > 0.0:
            cap = rec["height"] - 0.35 if rec["height"] < 4.0 else rec["height"] - 1.2
            rec["storeH"] = max(0.0, min(rec["storeH"], cap))
        yield rec


def holes_of(tile: dict[str, Any]) -> dict[int, list[dict[str, Any]]]:
    m: dict[int, list[dict[str, Any]]] = {}
    meta = tile["S"].get("bholes")
    if meta is None or meta.nbytes == 0:
        return m
    raw = meta.tobytes()
    n = len(raw) // 12
    for i in range(n):
        b, start, length, flags, area_q = struct.unpack_from("<IIHBB", raw, i * 12)
        m.setdefault(b, []).append({"start": start, "len": length, "flags": flags, "area": area_q * 4})
    return m


def roads_of(tile: dict[str, Any]) -> Iterator[dict[str, Any]]:
    meta = tile["S"].get("roads")
    if meta is None or meta.nbytes == 0:
        return
    raw = meta.tobytes()
    n = len(raw) // 24
    for i in range(n):
        start, length, rc_raw, oneway, width, lanes, park, level, speed, name_idx, mouth_a, mouth_b, seg_id = struct.unpack_from(
            "<IHBb f BBBB H BB I".replace(" ", ""), raw, i * 24
        )
        yield {
            "start": start,
            "len": length,
            "rclass": rc_raw & 0x7F,
            "noTraffic": bool(rc_raw & 0x80),
            "oneway": oneway,
            "width": width,
            "lanes": lanes,
            "park": park,
            "level": level,
            "speed": speed,
            "nameIdx": name_idx,
            "segId": seg_id,
            "mouthA": mouth_a / 4.0,
            "mouthB": mouth_b / 4.0,
        }


def furniture_of(tile: dict[str, Any]) -> Iterator[dict[str, Any]]:
    meta = tile["S"].get("furn")
    if meta is None or meta.nbytes == 0:
        return
    raw = meta.tobytes()
    n = len(raw) // 20
    for i in range(n):
        k, p0, p1, p2, x, y, z, rot = struct.unpack_from("<4B4f", raw, i * 20)
        yield {"k": k, "p0": p0, "p1": p1, "p2": p2, "x": x, "y": y, "z": z, "rot": rot}
