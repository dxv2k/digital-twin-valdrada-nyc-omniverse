"""Headless vehicle fleet metadata parsed from GLB JSON chunks (mirrors `core/sim/fleet.mjs`)."""
from __future__ import annotations

import copy
import json
import re
import struct
from pathlib import Path
from typing import Any

from core.env.runtime import PUBLIC
from sim.shared.math3d import Box3, Mat4, Quat, Vec3
from sim.sim.fleet24 import KIND24, R1D_FLEET_SEL

_REAR_LOD_RE = re.compile(r"^LOD\d_rear(_\d+)?$|^REAR_LOD\d")
_REAR_LOD0_RE = re.compile(r"^REAR_LOD0(_\d+)?$")
_ANY_REAR0_RE = re.compile(r"^REAR_LOD0|^LOD0_rear(_\d+)?$")


class _StubGeo:
    __slots__ = ("bounding_box", "attributes", "size")

    def __init__(self, bb: Box3 | None = None, size: tuple[float, float, float] | None = None) -> None:
        self.bounding_box = bb
        self.attributes = {"position": True} if bb is not None else {}
        self.size = size


def _glb_json(file_path: Path) -> dict[str, Any]:
    with open(file_path, "rb") as f:
        hdr = f.read(20)
        if len(hdr) < 20 or struct.unpack_from("<I", hdr, 0)[0] != 0x46546C67:
            raise ValueError(f"not a GLB: {file_path}")
        jl = struct.unpack_from("<I", hdr, 12)[0]
        raw = f.read(jl)
    return json.loads(raw.decode("utf-8"))


def _deq(v: float, a: dict[str, Any]) -> float:
    if not a.get("normalized"):
        return float(v)
    ct = a.get("componentType")
    if ct == 5122:
        return max(v / 32767.0, -1.0)
    if ct == 5120:
        return max(v / 127.0, -1.0)
    if ct == 5123:
        return v / 65535.0
    if ct == 5121:
        return v / 255.0
    return float(v)


def _node_matrix(n: dict[str, Any]) -> Mat4:
    m = Mat4()
    if "matrix" in n:
        m.elements[:] = [float(x) for x in n["matrix"]]
        return m
    t = n.get("translation") or (0.0, 0.0, 0.0)
    r = n.get("rotation") or (0.0, 0.0, 0.0, 1.0)
    s = n.get("scale") or (1.0, 1.0, 1.0)
    return m.compose(Vec3(t[0], t[1], t[2]), Quat(r[0], r[1], r[2], r[3]), Vec3(s[0], s[1], s[2]))


def read_kind(file_path: str | Path) -> dict[str, Any]:
    J = _glb_json(Path(file_path))
    nodes = J.get("nodes") or []
    root_i = next((i for i, n in enumerate(nodes) if (n.get("extras") or {}).get("hubs")), 0)
    meta = dict(nodes[root_i].get("extras") or {})
    parent: dict[int, int] = {}
    for i, n in enumerate(nodes):
        for c in n.get("children") or ():
            parent[c] = i

    def world(i: int) -> Mat4:
        M = _node_matrix(nodes[i])
        p = parent.get(i)
        while p is not None:
            M.premultiply(_node_matrix(nodes[p]))
            p = parent.get(p)
        return M

    lod0 = next((i for i, n in enumerate(nodes) if n.get("name") == "LOD0"), -1)
    box = Box3()
    rear_box = Box3()
    meshes = J.get("meshes") or []
    accessors = J.get("accessors") or []

    def visit(i: int, rear: bool) -> None:
        n = nodes[i]
        name = n.get("name") or ""
        is_rear = rear or bool(_REAR_LOD_RE.match(name))
        if "mesh" in n and n["mesh"] is not None:
            M = world(i)
            for pr in meshes[n["mesh"]].get("primitives") or ():
                pos_idx = (pr.get("attributes") or {}).get("POSITION")
                if pos_idx is None:
                    continue
                a = accessors[pos_idx]
                if not a or "min" not in a or "max" not in a:
                    continue
                bmin = a["min"]
                bmax = a["max"]
                b = Box3(
                    Vec3(_deq(bmin[0], a), _deq(bmin[1], a), _deq(bmin[2], a)),
                    Vec3(_deq(bmax[0], a), _deq(bmax[1], a), _deq(bmax[2], a)),
                )
                b.apply_matrix4(M)
                (rear_box if is_rear else box).union(b)
        for c in n.get("children") or ():
            visit(c, is_rear)

    if lod0 >= 0:
        visit(lod0, False)
    rear_lod0 = next((i for i, n in enumerate(nodes) if _REAR_LOD0_RE.match(n.get("name") or "")), -1)
    if rear_lod0 >= 0:
        visit(rear_lod0, True)

    size = list(meta.get("size") or (2.0, 1.5, 4.6))
    piv = meta.get("turntable") or meta.get("pivot")
    has_rear = any(_ANY_REAR0_RE.match(n.get("name") or "") for n in nodes)
    rear = None
    if piv and has_rear:
        hz = [h["p"][2] for h in (meta.get("hubs") or ()) if h.get("id", 0) >= 5]
        axle = min(hz) if hz else -(size[2] * 0.5 - 2.5)
        rear = {
            "pivot": piv,
            "tow": max(1.0, piv[2] - axle),
            "lods": [
                [] if rear_box.is_empty() else [{"cls": "paint", "geometry": _StubGeo(rear_box)}]
            ],
        }
    return {"meta": meta, "size": size, "box": None if box.is_empty() else box, "rear": rear}


def load_fleet_meta(dir_path: str | Path | None = None) -> dict[str, Any]:
    base_dir = Path(dir_path) if dir_path is not None else (PUBLIC / R1D_FLEET_SEL["BASE"])
    f27 = R1D_FLEET_SEL["F27"]
    nv34 = R1D_FLEET_SEL["NV34"]
    vh36_out = set(R1D_FLEET_SEL["VH36_OUT"])
    vh36_base = R1D_FLEET_SEL["VH36_BASE"]
    vh36_file = R1D_FLEET_SEL["VH36_FILE"]

    wanted = [
        k
        for k, spec in KIND24.items()
        if not (spec.get("f27") and (f27 == "0" or (spec.get("f27") == "qa" and f27 != "all")))
        and not (spec.get("nv34") and not nv34)
        and k not in vh36_out
    ]

    def base_of(k: str) -> str | None:
        return vh36_base.get(k) or KIND24[k].get("base")

    kinds: dict[str, dict[str, Any]] = {}
    for b in {base_of(k) or k for k in wanted}:
        f = base_dir / f"{vh36_file.get(b, b)}.glb"
        if not f.is_file():
            print(f"[core fleet] missing {f}")
            continue
        kinds[b] = {"kind": b, **read_kind(f)}

    for k in wanted:
        b = base_of(k)
        if b and b in kinds:
            src = kinds[b]
            kinds[k] = {**src, "kind": k, "meta": copy.deepcopy(src["meta"]), "size": list(src["size"])}

    for k in list(kinds.keys()):
        if k not in wanted:
            del kinds[k]

    names = [k for k in KIND24.keys() if k in kinds]
    for k in names:
        K = kinds[k]
        K["lods"] = [[{"cls": "paint", "geometry": _StubGeo(K["box"])}]] if K["box"] is not None else [[]]
        K["lamps"] = None

    traffic_fleet: dict[str, Any] = {}
    for k in names:
        K = kinds[k]
        sz = K["size"]
        bb = Box3(Vec3(-sz[0] * 0.5, 0.0, -sz[2] * 0.5), Vec3(sz[0] * 0.5, sz[1], sz[2] * 0.5))
        box_stub = _StubGeo(bb, (float(sz[0]), float(sz[1]), float(sz[2])))
        traffic_fleet[k] = {
            "paint": box_stub,
            "dark": box_stub,
            "parts": {},
            "shell": None,
            "cap": KIND24[k]["cap"],
            "w": KIND24[k]["w"],
            "lamps": None,
            "f24": K,
        }

    parked: list[str] = [k for k in names if not KIND24[k].get("f27") for _ in range(int(KIND24[k]["pw"]))]
    extra: list[str] = [k for k in names if KIND24[k].get("f27") for _ in range(round(KIND24[k]["pw"] * 2))]
    if extra and len(extra) >= len(parked):
        parked = [k for k in names for _ in range(round(KIND24[k]["pw"] * 2))]
    elif extra:
        cpy = list(parked)
        n_map: dict[str, int] = {}
        for k in cpy:
            n_map[k] = n_map.get(k, 0) + 1
        quota = {k: (len(extra) * c) / len(cpy) for k, c in n_map.items()}
        for k in extra:
            top = max((q for q in quota if n_map.get(q, 0) > 0), key=lambda q: quota[q])
            last_idx = len(cpy) - 1 - cpy[::-1].index(top)
            cpy[last_idx] = k
            quota[top] -= 1.0
            n_map[top] -= 1
        parked.extend(cpy)

    traffic_fleet["__parkedKinds"] = parked
    traffic_fleet["__fleet24"] = True
    return {"kinds": kinds, "trafficFleet": traffic_fleet, "names": names}


def install_fleet_meta(traffic: Any, kinds: dict[str, dict]) -> None:
    traffic.fleet24 = {"kinds": kinds, "groups": [], "stats": {}}
    traffic.veh_dims = {
        k: [round(float(K["size"][0]), 2), round(float(K["size"][1]), 2), round(float(K["size"][2]), 2)]
        for k, K in kinds.items()
    }
    traffic.vehDims = traffic.veh_dims
