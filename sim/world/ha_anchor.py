"""Stub haAnchor module (TERRAIN_P1 anchors are disabled when HA_P1 is False)."""

from __future__ import annotations

HA_ON = False


def ha_anchors():
    return None


def ha_anchors_ready() -> bool:
    return False


def ha_lift_soon(x: float, z: float, fn) -> None:
    fn(0.0)


def ha_base_at(x: float, z: float):
    return None


def ha_cp_water(key: str):
    return None


def ha_cp_castle():
    return None


def ha_profile(key: str):
    return None


def ha_world_any(h: float, x: float, z: float) -> float:
    return h


def ha_bethesda():
    return None


def ha_drive_profile(i: int):
    return None


def ha_drive_ends(i: int):
    return None


def ha_deck_shift(key: str, u: float, x: float, z: float) -> float:
    return 0.0


def ha_settle(y: float, x: float, z: float, tol: float = 0.75) -> float:
    return y
