"""Shared projection, tiling, and record constants (mirrors `sim/shared/geo.js`)."""
from __future__ import annotations

import math
from typing import Callable, Mapping, TypeVar

T = TypeVar("T")

LAT0 = 40.7831
LON0 = -73.9712
M_PER_DEG_LAT = 111132.0
M_PER_DEG_LON = 111320.0 * math.cos((LAT0 * math.pi) / 180.0)

TILE = 512
MACRO = 2048
FT = 0.3048
TILE_EDGE = 8


def project(lon: float, lat: float) -> tuple[float, float]:
    """World metres: x east, z south (north is -z)."""
    return ((lon - LON0) * M_PER_DEG_LON, -(lat - LAT0) * M_PER_DEG_LAT)


def unproject(x: float, z: float) -> tuple[float, float]:
    return (x / M_PER_DEG_LON + LON0, -z / M_PER_DEG_LAT + LAT0)


def tile_id(x: float, z: float) -> str:
    return f"{math.floor(x / TILE)}_{math.floor(z / TILE)}"


def tile_ask(mapping: Mapping[str, T], x: float, z: float, ask: Callable[[T], object]) -> object:
    ix = math.floor(x / TILE)
    iz = math.floor(z / TILE)
    fn = mapping.get(f"{ix}_{iz}")
    own = ask(fn) if fn is not None else None
    if own is not None and own is not False:
        return own
    fx = x - ix * TILE
    fz = z - iz * TILE
    dx = -1 if fx < TILE_EDGE else (1 if fx > TILE - TILE_EDGE else 0)
    dz = -1 if fz < TILE_EDGE else (1 if fz > TILE - TILE_EDGE else 0)
    if not dx and not dz:
        return own
    offsets = ((dx, 0), (0, dz), (dx, dz)) if (dx and dz) else ((dx, dz),)
    for a, b in offsets:
        g = mapping.get(f"{ix + a}_{iz + b}")
        t = ask(g) if g is not None else None
        if t is not None and t is not False:
            return t
    return own


def macro_id(x: float, z: float) -> str:
    return f"{math.floor(x / MACRO)}_{math.floor(z / MACRO)}"


class FURN:
    TREE = 1
    LAMP_COBRA = 2
    LAMP_CROOK = 3
    HYDRANT = 4
    SIGNAL_MAST = 5
    SIGNAL_PED = 6
    STREET_SIGN = 7
    LITTER = 8
    MAILBOX = 9
    BUS_SHELTER = 10
    SUBWAY_ENTRANCE = 11
    LINKNYC = 12
    NEWSSTAND = 13
    SCAFFOLD = 14
    BENCH = 15
    AWNING = 16
    BIKE_RACK = 17
    PHONE = 18
    PLANTER = 19
    STOOP = 20
    FIRE_ESCAPE = 21
    WATER_TOWER = 22
    ROOF_AC = 23
    ROOF_BULKHEAD = 24
    CHIMNEY_POT = 25
    STANDPIPE = 26
    CONE = 27
    FLAG = 28
    MARQUEE = 29
    CHURCH_TOWER = 30
    CROSSING_BEACON = 31
    PARKING_METER = 32


STYLE: dict[str, int] = {
    "TENEMENT": 0,
    "PREWAR_APT": 1,
    "POSTWAR_BRICK": 2,
    "MODERN_GLASS": 3,
    "DECO_MASONRY": 4,
    "ROWHOUSE": 5,
    "LOFT_CASTIRON": 6,
    "INDUSTRIAL": 7,
    "CIVIC_STONE": 8,
    "CHURCH": 9,
    "RETAIL_STRIP": 10,
    "GLASS_TOWER_BLUE": 11,
    "PROJECT_BRICK": 12,
    "RETAIL_MODERN": 13,
    "FRAME_HOUSE": 14,
    "CONDO_NEW": 15,
}

BF: dict[str, int] = {
    "WATERTOWER": 1,
    "CORNICE": 2,
    "FIRE_ESCAPE": 4,
    "STOREFRONT": 8,
    "SETBACKS": 16,
    "LANDMARK": 32,
    "STOOP": 64,
    "GABLE": 128,
}
