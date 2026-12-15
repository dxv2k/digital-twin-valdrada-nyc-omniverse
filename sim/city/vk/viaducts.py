"""AR33 part: viaducts apply() hooks (IRT approach paving drop & RSD bridge ribbon cut)."""

from __future__ import annotations

import numpy as np

from core.env.runtime import flag_on
from sim.city.vk.mvv import mv_p, MV, to_ul
from sim.city.vk.rsd import rs_ul
from sim.world.ha_anchor import HA_ON


VK = flag_on("vk", True) and flag_on("ar33", True) and flag_on("ar32", True)
APPROACH = VK and HA_ON
AP_U_N = MV["u0"] + 0.6
AP_U_S = -390.6
AP_OUT = 6.25 + 0.75


def _ap_in(x: float, z: float, pad: float = 0.0) -> bool:
    u, l = to_ul(x, z)
    return (AP_U_S - pad) < u < (AP_U_N + pad) and abs(l) < (AP_OUT + pad)


def _ap_drop_paving(tile, ox: float, oz: float) -> None:
    c = mv_p((AP_U_N + AP_U_S) * 0.5, 0.0, 0.0)
    if c[0] < ox - 120.0 or c[0] > ox + 632.0 or c[2] < oz - 120.0 or c[2] > oz + 632.0:
        return
    S_dict = tile["S"]
    for name in (
        "sidewalk", "curb", "brick", "plaza", "path", "gravel",
        "grass", "grassU", "paintW", "paintY", "warn", "warnIron", "gutter", "asphalt",
    ):
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        out: list[float] = []
        cut = False
        for i in range(0, len(a_list) - 8, 9):
            x = (a_list[i] + a_list[i + 3] + a_list[i + 6]) / 3.0 + ox
            z = (a_list[i + 2] + a_list[i + 5] + a_list[i + 8]) / 3.0 + oz
            if _ap_in(x, z, -0.05):
                cut = True
                continue
            out.extend(a_list[i : i + 9])
        if cut:
            S_dict[name] = np.array(out, dtype=np.float32)


def on_rsd_deck(x: float, z: float) -> bool:
    u, l = rs_ul(x, z)
    return -40.0 < u < 520.0 and abs(l) < 20.0


def apply(tile, ox: float, oz: float) -> None:
    if APPROACH:
        _ap_drop_paving(tile, ox, oz)
    if not VK or not (ox < 1150.0 and ox + 512.0 > 780.0 and oz < -3690.0 and oz + 512.0 > -4260.0):
        return
    S_dict = tile["S"]
    RV = S_dict.get("roadVerts")
    meta = S_dict.get("roads")
    if RV is not None and meta is not None and len(meta):
        import struct
        mb = bytearray(meta.tobytes())
        nr = 0
        for i in range(len(mb) // 24):
            o = i * 24
            start = struct.unpack_from("<I", mb, o)[0]
            rlen = struct.unpack_from("<H", mb, o + 4)[0]
            for j in range(rlen):
                idx = (start + j) * 3
                x = float(RV[idx]) + ox
                y = float(RV[idx + 1])
                z = float(RV[idx + 2]) + oz
                if y > 4.5 and on_rsd_deck(x, z):
                    mb[o + 6] |= 0x80
                    nr += 1
                    break
        if nr:
            S_dict["roads"] = np.frombuffer(bytes(mb), dtype=np.uint8).copy()

    for name in ("asphalt", "curb", "paintW", "paintY", "sidewalk", "gutter", "busred"):
        a = S_dict.get(name)
        if a is None or len(a) < 9:
            continue
        a_list = a.tolist()
        out: list[float] = []
        cut = False
        for i in range(0, len(a_list) - 8, 9):
            y = (a_list[i + 1] + a_list[i + 4] + a_list[i + 7]) / 3.0
            x = (a_list[i] + a_list[i + 3] + a_list[i + 6]) / 3.0 + ox
            z = (a_list[i + 2] + a_list[i + 5] + a_list[i + 8]) / 3.0 + oz
            if y > 4.5 and on_rsd_deck(x, z):
                cut = True
                continue
            out.extend(a_list[i : i + 9])
        if cut:
            S_dict[name] = np.array(out, dtype=np.float32)
