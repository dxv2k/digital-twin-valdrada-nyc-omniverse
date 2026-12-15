"""AR32/AR33 detailed areas beyond Central Park (125th St & Hunters Point)."""

from __future__ import annotations

from core.env.runtime import flag_on
from sim.city import hpt_sign, w125cb, w125e
from sim.city.sk import streetscape as sk
from sim.city.stations.sub_ent38 import st38_apply
from sim.city.vk import viaducts as vk


AR32 = flag_on("ar32", True)
AR33 = AR32 and flag_on("ar33", True)

_B125 = (600.0, -4400.0, 3750.0, -1450.0)
_BHPT = (350.0, 3250.0, 1850.0, 5350.0)


class _PkStub:
    @staticmethod
    def apply(tile, ox: float, oz: float) -> None:
        if flag_on("pk", True):
            st38_apply(tile, ox, oz)


_PARTS = [
    ("w125cb", w125cb, ((1450.0, -3650.0, 2500.0, -2350.0),), False),
    ("w125e", w125e, ((2050.0, -3050.0, 3750.0, -1450.0),), False),
    ("hptSign", hpt_sign, (_BHPT,), False),
    ("vk", vk, (_B125,), True),
    ("sk", sk, (_B125, _BHPT), True),
    ("pk", _PkStub, (_B125, _BHPT), True),
]
_ACTIVE = [(n, m, b) for n, m, b, is33 in _PARTS if (not is33 or AR33)]


def _hit_tile(boxes, ox: float, oz: float) -> bool:
    return any(ox < b[2] and ox + 512.0 > b[0] and oz < b[3] and oz + 512.0 > b[1] for b in boxes)


def areas_ready() -> None:
    return None


def area_tile_hit(ox: float, oz: float) -> bool:
    return AR32 and any(_hit_tile(boxes, ox, oz) for _, _, boxes in _ACTIVE)


def area_apply(tile, ox: float, oz: float) -> None:
    if not AR32:
        return
    for _, m, boxes in _ACTIVE:
        if _hit_tile(boxes, ox, oz):
            m.apply(tile, ox, oz)


def area_promenades() -> list[dict]:
    if not AR32:
        return []
    out: list[dict] = []
    for _, m, _ in _ACTIVE:
        fn = getattr(m, "promenades", None)
        if fn:
            out.extend(fn() or [])
    return out


def area_seats() -> list[dict]:
    if not AR32:
        return []
    out: list[dict] = []
    for _, m, _ in _ACTIVE:
        fn = getattr(m, "seats", None)
        if fn:
            out.extend(fn() or [])
    return out
