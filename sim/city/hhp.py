"""Stub HHP module (HHP_P2 is disabled)."""

from __future__ import annotations

import os
from core.env.runtime import get_query


HHP = (os.environ.get("HHP_P2") == "1") or (get_query("hhp") == "1")
if HHP:
    raise NotImplementedError("HHP_P2 / hhp=1 is not included in this build")


def hhp_ready(ox: float, oz: float) -> bool:
    return False


def hhp_pre(tile, ox: float, oz: float) -> None:
    pass


def hhp_post(tile, ox: float, oz: float) -> None:
    pass


def hhp_after_clamp(tile, ox: float, oz: float) -> None:
    pass
