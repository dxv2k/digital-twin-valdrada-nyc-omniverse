"""Stub height-authority module (TERRAIN_P1 is disabled by default)."""

from __future__ import annotations

import os
from core.env.runtime import get_query


HA_ASPHALT = 3.38

HA_P1 = (os.environ.get("TERRAIN_P1") == "1") or (get_query("terrain") == "p1")
if HA_P1:
    raise NotImplementedError("TERRAIN_P1 / terrain=p1 height authority is not included in this build")


def ha_tile_hit(ox: float, oz: float) -> bool:
    return False


def ha_tile_ready(tx: int, tz: int) -> bool:
    return False


def ha_apply_tile(tile, ox: float, oz: float) -> int:
    return 0


def ha_clamp_ground(tile, ox: float, oz: float, skip=None) -> int:
    return 0


def ha_terrain_at(x: float, z: float):
    return None


def ha_in_central_park(x: float, z: float) -> bool:
    return False


def ha_preload(ox: float, oz: float) -> bool:
    return False


def ha_hold_decks(fn) -> None:
    pass


def ha_restore_decks(tile, ox: float, oz: float) -> int:
    return 0


def ha_ground_cap(fn) -> None:
    pass


def ha_info(x: float, z: float):
    return None


def ha_info_in(x: float, z: float, tx: int, tz: int):
    return None


def ha_s(x: float, z: float):
    return None
