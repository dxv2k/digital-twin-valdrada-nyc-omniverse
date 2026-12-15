"""Per-slot derived motion & articulation state for Traffic (mirrors `core/sim/fleetState.mjs`)."""
from __future__ import annotations

import math
from typing import Any, Callable

import numpy as np

TAU = math.pi * 2.0


class SlotState:
    def __init__(self, cap: int) -> None:
        self.cap = cap
        self.x = np.zeros(cap, dtype=np.float32)
        self.z = np.zeros(cap, dtype=np.float32)
        self.yaw = np.zeros(cap, dtype=np.float32)
        self.spin = np.zeros(cap, dtype=np.float32)
        self.v = np.zeros(cap, dtype=np.float32)
        self.steer = np.zeros(cap, dtype=np.float32)
        self.brake = np.zeros(cap, dtype=np.float32)
        self.blink_l = np.zeros(cap, dtype=np.float32)
        self.blink_r = np.zeros(cap, dtype=np.float32)
        self.rx = np.zeros(cap, dtype=np.float32)
        self.rz = np.zeros(cap, dtype=np.float32)
        self.ok = np.zeros(cap, dtype=np.uint8)
        # JS camelCase aliases
        self.blinkL = self.blink_l
        self.blinkR = self.blink_r


def install_fleet_state(traffic: Any, kinds: dict[str, dict], hash_fn: Callable[[int, int], float]) -> list[dict]:
    groups: list[dict] = []
    for k, P in (traffic.pools or {}).items():
        K = kinds.get(k)
        mb = P.get("mb") if isinstance(P, dict) else getattr(P, "mb", None)
        if not K or mb is None:
            continue
        cap = P["cap"] if isinstance(P, dict) else P.cap
        groups.append({"kind": k, "K": K, "P": P, "moving": True, "state": SlotState(cap)})
    traffic.fleet24["groups"] = groups
    orig = traffic.update

    def derive(dt: float) -> None:
        still = not (dt > 0.0)
        dt_c = 0.0 if still else min(0.1, max(1e-3, dt))
        for G in groups:
            P = G["P"]
            mb = P["mb"] if isinstance(P, dict) else P.mb
            A = mb.instance_matrix.array
            n = mb.count
            S = G["state"]
            K = G["K"]
            R = K.get("rear")
            meta = K.get("meta") or {}
            hubs = meta.get("hubs") or ()
            hub_r = hubs[0]["r"] if hubs else 0.34
            wb = meta.get("wheelbase") or 2.8
            kind_mul = len(G["kind"]) * 131 + 7
            lim = min(n, S.cap)
            sx, sz, syaw, sspin, sv, ssteer, sbrake = S.x, S.z, S.yaw, S.spin, S.v, S.steer, S.brake
            sbl, sbr, srx, srz, sok = S.blink_l, S.blink_r, S.rx, S.rz, S.ok
            for i in range(lim):
                o = i * 16
                if A[o] == 0.0 and A[o + 5] == 0.0 and A[o + 10] == 0.0:
                    continue
                x = float(A[o + 12])
                z = float(A[o + 14])
                a8 = float(A[o + 8])
                a10 = float(A[o + 10])
                yaw = math.atan2(a8, a10)
                if still and sok[i]:
                    pass
                elif sok[i]:
                    d = math.hypot(x - float(sx[i]), z - float(sz[i]))
                    if d > 4.0:
                        sok[i] = 0
                    else:
                        sspin[i] = (float(sspin[i]) + d / hub_r) % TAU
                        v_now = d / dt_c
                        v_prev = float(sv[i])
                        acc = (v_now - v_prev) / dt_c
                        v_new = v_prev + (v_now - v_prev) * min(1.0, dt_c * 6.0)
                        sv[i] = v_new
                        dy = yaw - float(syaw[i])
                        if dy > math.pi:
                            dy -= TAU
                        elif dy < -math.pi:
                            dy += TAU
                        st_prev = float(ssteer[i])
                        target = max(-0.6, min(0.6, math.atan(wb * (dy / dt_c) / v_new))) if v_new > 0.5 else st_prev
                        st_new = st_prev + (target - st_prev) * min(1.0, dt_c * 5.0)
                        ssteer[i] = st_new
                        sbrake[i] = 0.5 if (acc < -1.4 or v_new < 0.4) else max(0.0, float(sbrake[i]) - dt_c)
                        sbl[i] = 1.2 if st_new > 0.12 else max(0.0, float(sbl[i]) - dt_c)
                        sbr[i] = 1.2 if st_new < -0.12 else max(0.0, float(sbr[i]) - dt_c)
                fresh = False
                if not sok[i]:
                    sok[i] = 1
                    sv[i] = 0.0
                    ssteer[i] = 0.0
                    sbrake[i] = 0.0
                    sbl[i] = sbr[i] = 0.0
                    sspin[i] = hash_fn(i, kind_mul) * 6.28
                    fresh = True
                sx[i] = x
                sz[i] = z
                syaw[i] = yaw
                if R:
                    fl = math.hypot(a8, a10) or 1.0
                    fx = a8 / fl
                    fz = a10 / fl
                    piv2 = R["pivot"][2]
                    tow = R["tow"]
                    hx = x + fx * piv2
                    hz = z + fz * piv2
                    if fresh:
                        srx[i] = hx - fx * tow
                        srz[i] = hz - fz * tow
                    elif not still:
                        ddx = hx - float(srx[i])
                        ddz = hz - float(srz[i])
                        dd = math.hypot(ddx, ddz)
                        if dd > 1e-6:
                            srx[i] = hx - (ddx / dd) * tow
                            srz[i] = hz - (ddz / dd) * tow
                    da = math.atan2(hx - float(srx[i]), hz - float(srz[i])) - yaw
                    da -= round(da / TAU) * TAU
                    art = max(-0.75, min(0.75, da))
                    if abs(da) > 0.75:
                        srx[i] = hx - math.sin(yaw + art) * tow
                        srz[i] = hz - math.cos(yaw + art) * tow

    def wrapped_update(dt: float, px: float = 0.0, pz: float = 0.0) -> None:
        orig(dt, px, pz)
        derive(dt)

    traffic.update = wrapped_update
    return groups
