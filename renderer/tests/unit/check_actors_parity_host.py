#!/usr/bin/env python3
"""Host test of the actor parity items (rows 16, 20, 21, 24, 27, 68, 69): usd-core only, no core, no Kit.

Synthetic ATRK frame blocks go through the real `ActorTable`, `VehiclePool` (+ `UsdWriter`), `TrainPool` and `WalkerPool`
(+ `UsdSkelWriter`) on an in-memory stage that references the real prototype and walker layers:

  * trains: one box per car (15.5 x 2.6 x 3.6 m, centre 1.8 m up, +x forward turned about +y by yaw, a half turn more for
    the reversed car), pooled per kind, moved by the next state, hidden when the block drops the car, no class, no
    semantics, no label source; a model layer under the trains dir is referenced instead of a box;
  * a vehicle kind with no prototype: a box of the hello's size on the footprint, labelled like any vehicle of the kind
    (class car/truck/bus by the kind rule, key, actor id), written by the pose path, recycled through the freelist,
    hidden by the cull through the writer; lamps are not written to it;
  * the fleet glass override: every prototype Glass mesh binds the opaque dark glossy material, except the faces over a
    lamp lens (a LampCovers subset bound to a cutout material) unless that glass piece is a window (the boxtruck); the
    Kit check's windshield and cabin faces (row 68's geometry); a lamp change is one write of the merged lens's values;
  * the lamp flash clock: blinkers 1.5 Hz at 50 % duty, sirens alternating red/blue at 2.3 Hz;
  * walkers: a missing body layer is a 0.42 x 1.72 m capsule with the pedestrian class and the ped key, sized by the
    record's sxz/sy, posed, recycled and labelled through the same `pose_for` the label builder reads; Rocketbox bodies are
    drawn at Unreal's target heights (adult f 1.65, m 1.77, child 1.22, +-4 %) for every body; the run clip is chosen above
    2.6 m/s where the body has one and never otherwise.

    cd /tmp
    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow python -u \\
        /media/ubuntu_data/self-project/valdrada/renderer/tests/unit/check_actors_parity_host.py
"""
from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent / "acceptance"))        # check_actors_parity, check_m3: the Kit checks whose helpers this tests

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade        # noqa: E402

from valdrada_omni.actors import (ActorTable, TRAIN_DTYPE, VEHICLE_DTYPE, WALKER_DTYPE)   # noqa: E402
from valdrada_omni.pools import BOX_DEFAULT_SIZE, GLASS_MATERIAL, LAMP_COVER_MATERIAL, VehiclePool   # noqa: E402
from valdrada_omni.protocol import StateEvent          # noqa: E402
from valdrada_omni.trains import BOX_DIMS, BOX_LIFT, TrainPool   # noqa: E402
from valdrada_omni.walker_pool import (RUN_SPEED, TARGET_H, WalkerPool, _js_hash)         # noqa: E402
from valdrada_omni.walker_writers import UsdSkelWriter  # noqa: E402
from valdrada_omni.writers import UsdWriter             # noqa: E402

VEHICLES = REPO / "out" / "usd" / "vehicles"
WALKERS = REPO / "out" / "usd" / "walkers"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


# ---------------------------------------------------------------- frame blocks
def frame_blob(vehicles=(), walkers=(), trains=()) -> bytes:
    v = np.zeros(len(vehicles), VEHICLE_DTYPE)
    for i, row in enumerate(vehicles):
        for key, val in row.items():
            v[i][key] = val
    w = np.zeros(len(walkers), WALKER_DTYPE)
    for i, row in enumerate(walkers):
        for key, val in row.items():
            w[i][key] = val
    t = np.zeros(len(trains), TRAIN_DTYPE)
    for i, row in enumerate(trains):
        for key, val in row.items():
            t[i][key] = val
    head = np.array([len(v), len(w), 0, len(t)], "<u2").tobytes()
    return head + v.tobytes() + w.tobytes() + t.tobytes()


def state(table: ActorTable, frame: int, *, adds=(), removes=(), vehicles=(), walkers=(), trains=(), dt=0.05):
    ev = StateEvent(frame=frame, timestamp=frame * dt, dt=dt, adds=list(adds), removes=list(removes),
                    blobs=[frame_blob(vehicles, walkers, trains)])
    return table.apply_state(ev)


def world_range(stage: Usd.Stage, path: str):
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    r = cache.ComputeWorldBound(stage.GetPrimAtPath(path)).ComputeAlignedRange()
    return np.array(r.GetMin()), np.array(r.GetMax())


def visible(stage: Usd.Stage, path: str) -> bool:
    return UsdGeom.Imageable(stage.GetPrimAtPath(path)).ComputeVisibility() != UsdGeom.Tokens.invisible


def quat_yaw(q) -> float:
    x, y, z, w = q
    return math.atan2(2.0 * (w * y + x * z), 1.0 - 2.0 * (y * y + x * x))


def local_pose(stage: Usd.Stage, path: str):
    prim = stage.GetPrimAtPath(path)
    t = prim.GetAttribute("xformOp:translate").Get()
    o = prim.GetAttribute("xformOp:orient").Get()
    im = o.GetImaginary()
    return np.array(t), (im[0], im[1], im[2], o.GetReal())


# ---------------------------------------------------------------- trains
def test_trains() -> None:
    print("\n== trains (row 24)", flush=True)
    stage = Usd.Stage.CreateInMemory()
    pool = TrainPool(stage, trains_dir=Path(tempfile.mkdtemp()))
    pool.set_kinds(["r62a", "m7a", "m8"])
    table = ActorTable()
    cars = [{"id": 11, "x": 10.0, "y": 6.0, "z": -20.0, "yaw": 0.0, "kind": 0, "flags": 0},
            {"id": 12, "x": 10.0, "y": 6.0, "z": -36.0, "yaw": 0.5, "kind": 1, "flags": 1},
            {"id": 13, "x": 10.0, "y": 6.0, "z": -52.0, "yaw": 1.0, "kind": 2, "flags": 0}]
    diff = state(table, 1, trains=cars)
    pool.update(table, diff)
    check("a car is drawn per train record, boxes (no model layer exists)",
          pool.active_count == 3 and pool.stats["boxes"] == 3 and pool.stats["models"] == 0,
          f"{pool.active_count} cars, stats {pool.stats}")
    lo, hi = world_range(stage, pool.path_for(11))
    size = hi - lo
    check("the yaw-0 car is 15.5 m long along +x, 3.6 m high, 2.6 m wide, standing on its rail point",
          np.allclose(size, [BOX_DIMS[0], BOX_DIMS[1], BOX_DIMS[2]], atol=1e-3)
          and abs(lo[1] - 6.0) < 1e-3 and abs((lo[0] + hi[0]) / 2 - 10.0) < 1e-3 and abs((lo[2] + hi[2]) / 2 + 20.0) < 1e-3,
          f"size {np.round(size, 3)}, y {lo[1]:.3f}..{hi[1]:.3f} (rail 6.0, lift {BOX_LIFT})")
    pos, q = local_pose(stage, pool.path_for(12))
    check("a car is turned about +y by its yaw, plus a half turn when flags bit 0 marks the reversed car",
          abs(math.sin(0.5 * (0.5 + math.pi)) - q[1]) < 1e-6 and abs(math.cos(0.5 * (0.5 + math.pi)) - q[3]) < 1e-6
          and np.allclose(pos, [10.0, 6.0, -36.0]), f"orient y {q[1]:.4f} w {q[3]:.4f}")
    p1 = pool.path_for(13)
    check("trains have no semantics, no key and sit outside every labelled prim (class 0, no label rows)",
          not any(a.startswith(("semantic:", "valdrada:")) for prim in stage.Traverse() for a in prim.GetPropertyNames())
          and not any(prim.GetAppliedSchemas() for prim in stage.Traverse()),
          "no semantic:* / valdrada:* property and no applied schema on any prim of the stage")
    cars2 = [dict(c, x=c["x"] + 4.0) for c in cars]
    pool.update(table, state(table, 2, trains=cars2))
    pos2, _ = local_pose(stage, p1)
    check("the next state moves the car", abs(pos2[0] - 14.0) < 1e-6, f"x {pos2[0]:.3f}")
    pool.update(table, state(table, 3, trains=cars2[:2]))
    check("a car that leaves the block is hidden and pooled", pool.active_count == 2 and not visible(stage, p1)
          and pool.slot_count == 3, f"active {pool.active_count}, slots {pool.slot_count}, hidden {not visible(stage, p1)}")
    pool.update(table, state(table, 4, trains=cars2[:2] + [dict(cars2[2], id=14)]))
    check("a new car of the freed kind reuses the pooled prim, visible again",
          pool.slot_count == 3 and pool.path_for(14) == p1 and visible(stage, p1) and pool.stats["reuses"] == 1,
          f"slots {pool.slot_count}, reuses {pool.stats['reuses']}")
    # a model layer
    tmp = Path(tempfile.mkdtemp())
    layer = Sdf.Layer.CreateNew(str(tmp / "m8.usda"))
    s2 = Usd.Stage.Open(layer)
    UsdGeom.Xform.Define(s2, "/Car")
    UsdGeom.Cube.Define(s2, "/Car/Body").CreateSizeAttr(1.0)
    s2.SetDefaultPrim(s2.GetPrimAtPath("/Car"))
    s2.GetRootLayer().Save()
    stage3 = Usd.Stage.CreateInMemory()
    pool3 = TrainPool(stage3, trains_dir=tmp)
    pool3.set_kinds(["r62a", "m7a", "m8"])
    t3 = ActorTable()
    pool3.update(t3, state(t3, 1, trains=cars))
    prim = stage3.GetPrimAtPath(pool3.path_for(13))
    check("a kind with a model layer under the trains dir references it instead of a box (the others stay boxes)",
          pool3.stats["models"] == 1 and pool3.stats["boxes"] == 2 and prim.HasAuthoredReferences()
          and stage3.GetPrimAtPath(pool3.path_for(11)).GetChild("Shape"),
          f"models {pool3.stats['models']}, boxes {pool3.stats['boxes']}")


# ---------------------------------------------------------------- vehicles: boxes, glass, flash
def test_vehicles() -> None:
    print("\n== vehicles: box fallback, glass, lamp clock (rows 16, 68, 20, 21)", flush=True)
    stage = Usd.Stage.CreateInMemory()
    writer = UsdWriter(stage, VEHICLES)
    kinds = [{"kind": "taxi", "size": [1.9, 1.5, 4.6]}, {"kind": "ghosttruck", "size": [2.4, 3.1, 7.5]},
             {"kind": "ghostcar"}]
    pool = VehiclePool(stage, writer, kind_names=kinds)
    pool.set_train_kinds(["r62a"])
    table = ActorTable()
    table.set_kinds(kinds)
    adds = [{"id": 21, "type": "vehicle", "kind": "ghosttruck", "col": [0.2, 0.3, 0.8]},
            {"id": 22, "type": "vehicle", "kind": "ghostcar", "col": [0.9, 0.1, 0.1]},
            {"id": 23, "type": "vehicle", "kind": "taxi", "col": [0.95, 0.62, 0.02]}]
    rows = [{"id": 21, "x": 5.0, "y": 0.0, "z": -10.0, "qw": 1.0, "kind": 1, "lamps": 0},
            {"id": 22, "x": 9.0, "y": 0.0, "z": -10.0, "qw": 1.0, "kind": 2, "lamps": 0},
            {"id": 23, "x": 13.0, "y": 0.0, "z": -10.0, "qw": 1.0, "kind": 0, "lamps": 0}]
    diff = state(table, 1, adds=adds, vehicles=rows)
    pool.on_state(table)
    p21, p22, p23 = pool.path_for(21), pool.path_for(22), pool.path_for(23)
    check("kinds with no prototype are drawn (not skipped) and recorded as missing",
          p21 and p22 and sum(1 for s in pool._slots.values() if s.box and s.active) == 2
          and pool.stats["skipped"] == 0 and pool.missing_kinds == {"ghosttruck", "ghostcar"},
          f"paths {p21}, {p22}; box slots {sum(1 for s in pool._slots.values() if s.box)}, "
          f"skipped {pool.stats['skipped']}")
    lo, hi = world_range(stage, p21)
    size = hi - lo
    check("the box has the hello's size [w, h, l] (x across, y up, z forward) on the footprint, at the record's pose",
          np.allclose(size, [2.4, 3.1, 7.5], atol=1e-3) and abs(lo[1]) < 1e-3
          and abs((lo[0] + hi[0]) / 2 - 5.0) < 1e-3 and abs((lo[2] + hi[2]) / 2 + 10.0) < 1e-3,
          f"size {np.round(size, 3)}, min y {lo[1]:.3f}")
    lo2, hi2 = world_range(stage, p22)
    check("a kind with no size in the hello draws Unreal's default 1.9 x 1.5 x 4.6 box",
          np.allclose(hi2 - lo2, BOX_DEFAULT_SIZE, atol=1e-3), f"{np.round(hi2 - lo2, 3)}")

    def sem(path):
        prim = stage.GetPrimAtPath(path)
        return (prim.GetAttribute("semantic:Semantics:params:semanticData").Get(), prim.GetAttribute("valdrada:key").Get())

    check("a box vehicle carries the kind's class (truck / car) and the vehicle key, like the modelled ones",
          sem(p21) == ("truck", "veh:ghosttruck:1000021".replace("1000021", "api21"))
          and sem(p22)[0] == "car" and sem(p23)[0] == "car", f"{sem(p21)}, {sem(p22)}, {sem(p23)}")
    check("the label source sees the box vehicles like any (pose_for, kind_for, class_for)",
          pool.pose_for(21) is not None and pool.pose_for(21)["path"] == p21 and pool.kind_for(21) == "ghosttruck"
          and pool.class_for(21) == "truck" and sorted(pool.active_actor_ids()) == [21, 22, 23],
          f"{pool.pose_for(21)['kind']}, {pool.class_for(21)}")
    rows2 = [dict(r, x=r["x"] + 2.0, lamps=4) for r in rows]
    pool.on_state(table) if state(table, 2, vehicles=rows2) else None
    pos, _ = local_pose(stage, p21)
    check("the pose path writes a box (translate) and the lamp path leaves it alone",
          abs(pos[0] - 7.0) < 1e-6 and pool.pose_for(21)["lamps"] == -1 and writer.writes > 0,
          f"x {pos[0]:.3f}, lamps slot {pool.pose_for(21)['lamps']}")
    n_slots = pool.slot_count
    pool.on_state(table) if state(table, 3, removes=[21, 22], vehicles=rows2[2:]) else None
    check("a box vehicle that leaves is hidden and its prim pooled", not visible(stage, p21) and not visible(stage, p22),
          f"visible {visible(stage, p21)}, {visible(stage, p22)}")
    pool.on_state(table) if state(table, 4, adds=[{"id": 31, "type": "vehicle", "kind": "ghosttruck",
                                                   "col": [0.2, 0.3, 0.8]}],
                                  vehicles=rows2[2:] + [dict(rows2[0], id=31, x=40.0)]) else None
    check("the next box of the same kind and paint reuses the pooled prim", pool.path_for(31) == p21
          and visible(stage, p21) and pool.slot_count == n_slots and pool.stats["reuses"] >= 1,
          f"path {pool.path_for(31)}, slots {n_slots} -> {pool.slot_count}")
    pool.writer.set_visible_many([p21], False)
    check("the cull hides a box through the writer", not visible(stage, p21))
    # glass
    glass_ok = True
    detail = ""
    for mesh in stage.GetPrimAtPath(f"{p23}/Glass").GetChildren():
        bound = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()[0]
        glass_ok = glass_ok and bound and str(bound.GetPath()) == GLASS_MATERIAL
    shader = UsdShade.Shader(stage.GetPrimAtPath(f"{GLASS_MATERIAL}/PreviewSurface"))
    vals = {n: shader.GetInput(n).Get() for n in ("opacity", "roughness", "metallic", "diffuseColor")}
    detail = f"{p23}/Glass/* -> {GLASS_MATERIAL}: {vals}"
    check("every prototype Glass mesh is bound to the opaque (opacity 1), dark, glossy override material",
          bool(glass_ok) and vals["opacity"] == 1.0 and vals["roughness"] <= 0.05 and max(vals["diffuseColor"]) < 0.03
          and pool.stats["glass_binds"] >= 1, detail)
    stage2 = Usd.Stage.CreateInMemory()
    pool2 = VehiclePool(stage2, UsdWriter(stage2, VEHICLES), kind_names=["taxi"], glass=False)
    t2 = ActorTable()
    t2.set_kinds([{"kind": "taxi"}])
    state(t2, 1, adds=[{"id": 5, "type": "vehicle", "kind": "taxi", "col": [1, 1, 1]}],
          vehicles=[{"id": 5, "x": 0, "y": 0, "z": 0, "qw": 1.0, "kind": 0}])
    pool2.on_state(t2)
    bound = UsdShade.MaterialBindingAPI(stage2.GetPrimAtPath(f"{pool2.path_for(5)}/Glass").GetChildren()[0]) \
        .ComputeBoundMaterial()[0]
    check("glass=False keeps the prototype's own glass", pool2.stats["glass_binds"] == 0
          and str(bound.GetPath()).endswith("M_glass"), str(bound.GetPath()))
    # lamp covers: the glass faces over a lens are cut out (the opaque override would hide the lamps)
    g_mesh = stage.GetPrimAtPath(f"{p23}/Glass").GetChildren()[0]
    subset = g_mesh.GetChild("LampCovers")
    cover_mat = UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()[0] if subset else None
    cover_sh = UsdShade.Shader(stage.GetPrimAtPath(f"{LAMP_COVER_MATERIAL}/PreviewSurface"))
    faces = list(UsdGeom.Subset(subset).GetIndicesAttr().Get()) if subset else []
    mesh = UsdGeom.Mesh(g_mesh)
    pts = np.asarray(mesh.GetPointsAttr().Get())
    tri = np.asarray(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 3)
    top = int(np.argmax(pts[tri].mean(axis=1)[:, 1]))              # the highest glass face: a window, never a cover
    family = UsdShade.MaterialBindingAPI(g_mesh).GetMaterialBindSubsetsFamilyType()
    check("the glass faces over the lamp lenses are a LampCovers subset bound to a cutout material (opacity 0, "
          "threshold 0.5); the windows keep the opaque override",
          subset and cover_mat is not None and str(cover_mat.GetPath()) == LAMP_COVER_MATERIAL
          and cover_sh.GetInput("opacity").Get() == 0.0 and cover_sh.GetInput("opacityThreshold").Get() == 0.5
          and 0 < len(faces) < len(tri) and top not in faces and family == UsdGeom.Tokens.nonOverlapping,
          f"{len(faces)} of {len(tri)} faces, family {family}, highest face {top} a cover: {top in faces}")
    # the glass check's geometry (row 68): the windshield faces and the cabin faces behind them, on the lincoln
    from valdrada_omni.pools import _face_frames, cabin_faces, lamp_cover_faces, windshield_faces

    lstage = Usd.Stage.Open(str(VEHICLES / "lincoln.usda"))
    lroot = lstage.GetDefaultPrim()
    shield = windshield_faces(lroot)
    lcovers = lamp_cover_faces(lroot)
    s_cen = np.concatenate([_face_frames(lroot.GetChild("Glass").GetChild(n))[0][np.asarray(f)] for n, f in shield.items()]) \
        if shield else np.zeros((0, 3))
    cabin = cabin_faces(lroot)
    d_cen = {n: _face_frames(lroot.GetChild("BodyDetail").GetChild(n))[0] for n in cabin}
    all_d = np.concatenate([_face_frames(m)[0] for m in lroot.GetChild("BodyDetail").GetChildren()])
    front = all_d[np.argmax(all_d[:, 2])]                           # the foremost detail face (bumper/grille)
    in_cabin = np.concatenate([d_cen[n][np.asarray(f)] for n, f in cabin.items()]) if cabin else np.zeros((0, 3))
    seat = ((np.abs(in_cabin[:, 0]) < 0.6) & (in_cabin[:, 1] > 0.6) & (in_cabin[:, 1] < 1.2)
            & (np.abs(in_cabin[:, 2]) < 0.8)).sum() if len(in_cabin) else 0
    check("the glass check's windshield is the front glass above the hood, cover faces excluded; its cabin faces lie "
          "behind it (seats, dash) and exclude the front bumper",
          len(s_cen) > 20 and s_cen[:, 1].min() > 0.8 and s_cen[:, 2].min() > 0.0
          and not any(set(int(i) for i in f) & set(int(i) for i in lcovers.get(n, [])) for n, f in shield.items())
          and seat > 100 and not (np.abs(in_cabin - front).sum(axis=1) < 1e-9).any(),
          f"{len(s_cen)} windshield faces (y {s_cen[:, 1].min():.2f}..{s_cen[:, 1].max():.2f} m, z "
          f"{s_cen[:, 2].min():.2f}..{s_cen[:, 2].max():.2f} m); {len(in_cabin)} cabin faces, {seat} in the seat box"
          if len(s_cen) else "no windshield faces")
    # the boxtruck's Lamps/Head carries a sheet behind its windshield: the window cap keeps that windshield glass
    # (one 2.9 m2 piece) out of the covers while its head and tail lamp covers stay cut out
    from valdrada_omni.pools import LAMP_COVER_WINDOW_M2, _face_pieces

    bstage = Usd.Stage.Open(str(VEHICLES / "boxtruck.usda"))
    broot = bstage.GetDefaultPrim()
    bcov = lamp_cover_faces(broot)
    bmesh = broot.GetChild("Glass").GetChildren()[0]
    b_cen, _bn, b_area = _face_frames(bmesh)
    b_piece = _face_pieces(bmesh)
    big = int(np.argmax(np.bincount(b_piece, weights=b_area)))
    b_faces = np.asarray(bcov.get(bmesh.GetName(), []), dtype=np.int64)
    check(f"a glass piece whose lamp-near faces exceed {LAMP_COVER_WINDOW_M2} m2 is a window, not a lamp cover "
          "(boxtruck: the windshield stays glass, its lamp covers stay cut out)",
          len(b_faces) and not (b_piece[b_faces] == big).any() and b_area[b_faces].sum() > 0.5
          and b_cen[b_faces, 1].max() < 1.2,
          f"{len(b_faces)} cover faces, {b_area[b_faces].sum():.2f} m2, highest {b_cen[b_faces, 1].max():.2f} m; "
          f"largest piece {np.bincount(b_piece, weights=b_area)[big]:.2f} m2" if len(b_faces) else "no covers")
    # lamp writes: the merged lens (LampLens, the role meshes hidden) takes one write per lamp change, into the edit
    # layer's spec: the per-role values of the indexed uniform displayColor
    layer = stage.GetEditTarget().GetLayer()
    h = writer.handles(p23)
    writer.set_lamps(p23, 0)
    before = writer.writes
    writer.set_lamps(p23, 4)                                       # brake: the tail lens at full level
    lens_prim = stage.GetPrimAtPath(f"{p23}/LampLens")
    lens_pv = UsdGeom.PrimvarsAPI(lens_prim).GetPrimvar("displayColor") if lens_prim else None
    lens = writer._lens.get(h.kind)
    spec = layer.GetAttributeAtPath(h.lens.GetPath()) if h.lens is not None else None
    _tail_attr, tail_colour = h.lamps["Tail"]
    values = np.asarray(spec.default) if spec is not None else np.zeros((0, 3))
    k_tail = lens.roles.index("Tail") if lens is not None and "Tail" in lens.roles else -1
    bound = UsdShade.MaterialBindingAPI(lens_prim).ComputeBoundMaterial()[0] if lens_prim else None
    check("a lamp change is one write of the merged lens's per-role values (brake: the tail at full level, the rest "
          "off); the lens is the role meshes' faces, bound to the vehicle's Lamp material, which replace them",
          writer.writes - before == 1 and k_tail >= 0 and np.allclose(values[k_tail], tail_colour, atol=1e-6)
          and lens_pv.IsIndexed() and lens_pv.GetInterpolation() == UsdGeom.Tokens.uniform
          and len(lens_pv.GetIndices()) == len(UsdGeom.Mesh(lens_prim).GetFaceVertexCountsAttr().Get())
          and bound is not None and str(bound.GetPath()) == f"{p23}/Materials/Lamp"
          and UsdGeom.Imageable(stage.GetPrimAtPath(f"{p23}/Lamps")).ComputeVisibility() == UsdGeom.Tokens.invisible
          and UsdGeom.Imageable(lens_prim).ComputeVisibility() == UsdGeom.Tokens.inherited
          and writer.read_lamp(p23, "Tail") == tuple(round(float(c), 4) for c in tail_colour) and h.lamp_mask == 4,
          f"{writer.writes - before} writes, tail {values[k_tail] if k_tail >= 0 else None} vs colour {tail_colour}, "
          f"roles {lens.roles if lens else None}, material {bound.GetPath() if bound else None}")
    # flash clock
    from valdrada_omni.writers import LAMP_BLINKL, LAMP_BLINKR, LAMP_SIREN, LAMP_SIREN_BLUE, LAMP_SIREN_RED

    dt = 0.01
    ts = np.arange(0.0, 6.0, dt)
    blink = np.array([bool(pool._flash(LAMP_BLINKL, t) & LAMP_BLINKL) for t in ts])
    freq = np.count_nonzero(np.diff(blink.astype(int)) == 1) / 6.0
    duty = blink.mean()
    siren = [pool._flash(LAMP_SIREN, t) for t in ts]
    red = np.array([bool(m & LAMP_SIREN_RED) for m in siren])
    blue = np.array([bool(m & LAMP_SIREN_BLUE) for m in siren])
    sfreq = np.count_nonzero(np.diff(red.astype(int)) == 1) / 6.0
    check("blinkers flash at 1.5 Hz with a 50 % duty (Unreal's step(0.5, frac(T * 1.5)))",
          abs(freq - 1.5) < 0.2 and abs(duty - 0.5) < 0.03, f"{freq:.2f} Hz, duty {duty:.2f}")
    check("the siren alternates red and blue at 2.3 Hz, exactly one lit at a time",
          abs(sfreq - 2.3) < 0.25 and bool((red ^ blue).all()) and abs(red.mean() - 0.5) < 0.03,
          f"{sfreq:.2f} Hz, red {red.mean():.2f}, exclusive {bool((red ^ blue).all())}")
    steady = pool._flash(LAMP_BLINKL | LAMP_BLINKR, 0.0)
    pool.flash = False
    check("flash=False leaves the blinker bits steady", pool._flash(LAMP_BLINKL, 0.0) == LAMP_BLINKL and steady == 0,
          f"{pool._flash(LAMP_BLINKL, 0.0)}")


# ---------------------------------------------------------------- walkers
def walker_rows(rid, x, v=1.4, amp=255, sxz=1.0, sy=1.0, phase=0.3):
    return {"id": rid, "x": x, "y": 0.0, "z": -5.0, "yaw": 0.0, "v": v, "phase": phase, "hz": 1.0, "sxz": sxz,
            "sy": sy, "amp": amp, "pace": 10000}


def test_walkers() -> None:
    print("\n== walkers: capsule, heights, run clip (rows 69, 27)", flush=True)
    stage = Usd.Stage.CreateInMemory()
    pool = WalkerPool(stage, UsdSkelWriter(stage, WALKERS))
    pool.rb27_layer_stems = set()                    # every body layer "missing": every walker is a capsule
    table = ActorTable()
    adds = [{"id": 41, "type": "walker", "variant": 0.31}, {"id": 42, "type": "walker", "variant": 0.77}]
    state(table, 1, adds=adds, walkers=[walker_rows(41, 3.0, sxz=1.0, sy=1.0), walker_rows(42, 6.0, sxz=1.1, sy=0.92)])
    pool.on_state(table)
    p41, p42 = pool.path_for(41), pool.path_for(42)
    check("a walker whose body layer is missing is drawn as a capsule, not skipped",
          p41 and p42 and pool.stats["capsules"] == 2 and pool.stats["skipped"] == 0 and pool.body_for(41) == "capsule",
          f"stats {pool.stats}, missing {sorted(pool.missing_bodies)[:2]}")
    lo, hi = world_range(stage, p41)
    lo2, hi2 = world_range(stage, p42)
    check("the capsule is 0.42 m x 1.72 m on the feet, scaled by the record's sxz / sy",
          np.allclose(hi - lo, [0.42, 1.72, 0.42], atol=2e-3) and abs(lo[1]) < 1e-3
          and np.allclose(hi2 - lo2, [0.42 * 1.1, 1.72 * 0.92, 0.42 * 1.1], atol=2e-3),
          f"{np.round(hi - lo, 3)}; {np.round(hi2 - lo2, 3)}")
    pos, _ = local_pose(stage, p42)
    check("the capsule is posed at the record's feet", np.allclose(pos, [6.0, 0.0, -5.0]), f"{pos}")

    def sem(path):
        prim = stage.GetPrimAtPath(path)
        return (prim.GetAttribute("semantic:Semantics:params:semanticData").Get(), prim.GetAttribute("valdrada:key").Get(),
                prim.GetAttribute("semantic:ValdradaKey:params:semanticData").Get())

    check("a capsule walker is labelled class pedestrian and keyed ped:api<id> (a row for the label builder)",
          sem(p41) == ("pedestrian", "ped:api41", "ped:api41") and pool.pose_for(41)["path"] == p41
          and sorted(pool.active_actor_ids()) == [41, 42], f"{sem(p41)}")
    state(table, 2, walkers=[walker_rows(41, 3.0, sxz=1.0, sy=1.0), walker_rows(42, 6.0, sxz=0.9, sy=1.05)])
    pool.on_state(table)
    lo3, hi3 = world_range(stage, p42)
    check("a record's new sxz / sy resizes the capsule", np.allclose(hi3 - lo3, [0.42 * 0.9, 1.72 * 1.05, 0.42 * 0.9],
                                                                    atol=2e-3), f"{np.round(hi3 - lo3, 3)}")
    pool.writer.set_visible_many([p41], False)
    check("the cull hides a capsule", not visible(stage, p41))
    pool.writer.set_visible_many([p41], True)
    state(table, 3, removes=[42], walkers=[walker_rows(41, 3.0)])
    pool.on_state(table)
    check("a capsule that leaves is hidden and pooled", not visible(stage, p42) and pool.active_count == 1)
    state(table, 4, adds=[{"id": 43, "type": "walker", "variant": 0.5}],
          walkers=[walker_rows(41, 3.0), walker_rows(43, 9.0)])
    pool.on_state(table)
    check("the next capsule reuses the pooled prim, visible", pool.path_for(43) == p42 and visible(stage, p42)
          and pool.slot_count == 2, f"{pool.path_for(43)}, slots {pool.slot_count}")

    # Rocketbox bodies at Unreal's target heights
    pool = WalkerPool(stage := Usd.Stage.CreateInMemory(), UsdSkelWriter(stage, WALKERS))
    groups: dict[str, list[float]] = {"f": [], "m": [], "child": []}
    lo_hi: dict[str, tuple[float, float]] = {k: (9.0, 0.0) for k in groups}
    bad = 0
    for body, entry in pool.by_body.items():
        key = "child" if entry["age"] == "child" else ("f" if entry["gender"] == "f" else "m")
        for i in range(200):
            skin = i / 200.0
            k = WalkerPool._body_scale(entry, skin)
            h = k * float(entry["bodyHeight"])
            groups[key].append(h)
            lo_hi[key] = (min(lo_hi[key][0], h), max(lo_hi[key][1], h))
            if not (0.7 <= k <= 1.1) or not (TARGET_H[key] * 0.9599 <= h <= TARGET_H[key] * 1.0401):
                bad += 1
    means = {k: float(np.mean(v)) for k, v in groups.items()}
    check("every body's drawn height is its gender / child target +-4 % (m 1.77, f 1.65, child 1.22), scale in [0.7, 1.1]",
          bad == 0 and all(abs(means[k] - TARGET_H[k]) < 0.012 for k in means),
          "mean " + ", ".join(f"{k} {means[k]:.3f}" for k in means) + "; range "
          + ", ".join(f"{k} {lo_hi[k][0]:.3f}..{lo_hi[k][1]:.3f}" for k in lo_hi) + f"; out of band {bad}")
    ref = pool.by_body["RB_Male_Adult_01"]
    same = WalkerPool._body_scale(ref, 0.42) == WalkerPool._body_scale(ref, 0.42)
    spread = {WalkerPool._body_scale(ref, i / 100.0) for i in range(100)}
    check("the spread is keyed by the walker's seed (deterministic, several values)", same and len(spread) > 20,
          f"{len(spread)} distinct scales over 100 seeds")
    # the drawn root scale follows the rule through a state, not the record's sxz/sy
    table = ActorTable()
    body = next(iter(pool.by_body))
    pool.rb27_layer_stems = {Path(str(e.get("layer") or b + ".usda")).stem for b, e in pool.by_body.items()}
    state(table, 1, adds=[{"id": 51, "type": "walker", "variant": 0.4}],
          walkers=[walker_rows(51, 3.0, sxz=1.3, sy=1.3)])
    pool.on_state(table)
    path = pool.path_for(51)
    scale = np.array(stage.GetPrimAtPath(path).GetAttribute("xformOp:scale").Get())
    entry = pool.by_body[pool.body_for(51)]
    want = WalkerPool._body_scale(entry, 0.4)
    check("the drawn root scale is the target-height scale, uniform, ignoring the record's sxz / sy 1.3",
          np.allclose(scale, want, atol=1e-5) and abs(scale[0] - 1.3) > 0.1, f"scale {scale}, rule {want:.4f}")
    # run clip: the exported one (s_rushed_run, every body's `runClip`)
    run = pool.clips["s_rushed_run"]
    state(table, 2, walkers=[walker_rows(51, 3.0, v=3.3)])
    pool.on_state(table)
    g_fast = pool.gait_for(51)
    state(table, 3, walkers=[walker_rows(51, 3.0, v=2.0)])
    pool.on_state(table)
    g_slow = pool.gait_for(51)
    state(table, 4, walkers=[walker_rows(51, 3.0, v=RUN_SPEED + 0.01, amp=0)])
    pool.on_state(table)
    g_idle = pool.gait_for(51)
    check("above 2.6 m/s a walker plays its body's run clip, below it the walk, and a standing one idles",
          g_fast["running"] and g_fast["clip"] == "s_rushed_run" and g_fast["kind"] == "run"
          and not g_slow["running"] and g_slow["kind"] == "walk" and g_idle["kind"] == "idle",
          f"3.3 m/s {g_fast['clip']} ({g_fast['kind']}), 2.0 m/s {g_slow['clip']}, standing {g_idle['clip']}; "
          f"run clip {run['frames']} frames, {run['speed']:.2f} m/s")
    saved = pool.clips.pop("s_rushed_run")
    pool._run_clips.clear()
    state(table, 5, walkers=[walker_rows(51, 3.0, v=4.0)])
    pool.on_state(table)
    g_none = pool.gait_for(51)
    pool.clips["s_rushed_run"] = saved
    check("a body with no run clip walks at any speed",
          not g_none["running"] and g_none["kind"] == "walk" and not any(c["kind"] == "run" for c in pool.clips.values()
                                                                        if c["name"] != "s_rushed_run"),
          f"4.0 m/s {g_none['clip']}, rate {g_none['rate']:.2f}")


def test_lens_and_review_fixes() -> None:
    print("\n== lamp lens variants, lens normals, check helpers (final review 3, 9, 10, 12)", flush=True)
    import itertools
    import shutil

    from valdrada_omni.writers import LENS_OFFSET_M, LENS_VARIANTS

    # 12: normals go by the inverse transpose of the role mesh's transform and are renormalised (non-uniform scale)
    with tempfile.TemporaryDirectory() as d:
        proto = Usd.Stage.CreateNew(str(Path(d) / "synth.usda"))
        root = UsdGeom.Xform.Define(proto, "/Vehicle")
        proto.SetDefaultPrim(root.GetPrim())
        lamps = UsdGeom.Xform.Define(proto, "/Vehicle/Lamps")
        tail = UsdGeom.Mesh.Define(proto, "/Vehicle/Lamps/Tail")
        tail.CreatePointsAttr([(0, 0, 0), (1, 0, 0), (0, 1, 0)])
        tail.CreateFaceVertexCountsAttr([3])
        tail.CreateFaceVertexIndicesAttr([0, 1, 2])
        tail.CreateNormalsAttr([(0, 1, 1)] * 3)
        tail.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        tail.AddScaleOp().Set(Gf.Vec3f(1.0, 1.0, 4.0))
        tail.GetPrim().CreateAttribute("primvars:displayColor", Sdf.ValueTypeNames.Color3fArray).Set([(1.0, 0.0, 0.0)])
        proto.GetRootLayer().Save()
        w = UsdWriter(Usd.Stage.CreateInMemory(), d)
        lens = w._lens_for("synth")
        got = np.asarray(lens.layer.GetAttributeAtPath("/LampLens.normals").default)
        want = np.array([0.0, 1.0, 0.25]) / np.linalg.norm([0.0, 1.0, 0.25])        # (0,1,1) . inv(diag(1,1,4)) = (0,1,1/4)
        wrong = np.array([0.0, 1.0, 4.0]) / np.linalg.norm([0.0, 1.0, 4.0])
        check("lens normals: inverse transpose of a non-uniform scale and unit length (not the points' matrix)",
              np.allclose(got, want, atol=1e-6) and not np.allclose(got, wrong, atol=1e-2)
              and np.allclose(np.linalg.norm(got, axis=1), 1.0, atol=1e-6), f"{got[0]} want {want}")

    # 3: the lens experiment switch
    stage = Usd.Stage.CreateInMemory()
    writer = UsdWriter(stage, VEHICLES, lens_variant="unique_offset")
    paths = [f"/Sim/Vehicles/V{i}" for i in range(4)]
    for path in paths:
        writer.create_vehicle(path, "taxi")
    base = writer._lens["taxi"].points

    def lens_points(path):
        return np.asarray(stage.GetPrimAtPath(f"{path}/LampLens").GetAttribute("points").Get(), dtype=np.float32)
    pts = [lens_points(p) for p in paths]
    moved = [np.argwhere(np.abs(q - base) > 0) for q in pts]
    check("lens variant unique_offset: no two vehicles share identical LampLens points; each differs from the kind's in one "
          "point's x by a few micrometres",
          all(not np.array_equal(a, b) for a, b in itertools.combinations(pts, 2))
          and all(len(m) == 1 and tuple(m[0]) == (0, 0) for m in moved)
          and max(float(np.abs(q - base).max()) for q in pts) <= LENS_OFFSET_M * (len(paths) + 1) * 2,
          f"max offset {max(float(np.abs(q - base).max()) for q in pts):.2e} m")
    writer.set_lens_variant("baseline")
    check("lens variant baseline: the offsets are taken back, every vehicle has the kind's lens points",
          all(np.array_equal(lens_points(p), base) for p in paths) and not writer._lens_moved)
    for variant in ("attr_set", "unique_offset", "baseline"):
        writer.set_lens_variant(variant)
        for path in paths:
            writer.set_lamps(path, 4)
        tail_colour = writer.handles(paths[0]).lamps["Tail"][1]
        ok = all(writer.read_lamp(p, "Tail") == tuple(round(float(c), 4) for c in tail_colour) for p in paths)
        writer.set_lamps(paths[1], 0)
        writer.set_lamps(paths[1], 4)
        ok = ok and writer.read_lamp(paths[1], "Tail") == tuple(round(float(c), 4) for c in tail_colour)
        check(f"lens variant {variant}: brake on shows the tail colour on every vehicle, also after off and on again", ok)
        for path in paths:
            writer.set_lamps(path, 0)
    writer.set_lens_variant("attr_set")
    for path in paths:
        writer.set_lamps(path, 2)
    check("lens variant attr_set writes through the attribute (no cached spec handle kept)",
          all(writer.handles(p).lens_spec is None for p in paths))
    try:
        writer.set_lens_variant("nonsense")
        refused = False
    except ValueError:
        refused = True
    check(f"an unknown lens variant is refused (known: {LENS_VARIANTS})", refused)

    # 9, 10: the check helpers
    import check_actors_parity as cap
    check("colour_name: the night amber blinker [94.5, 101.1, -2.3] is amber at night only; by day amber keeps red >= green",
          cap.colour_name([94.5, 101.1, -2.3], night=True) == "amber" and cap.colour_name([94.5, 101.1, -2.3]) == "other"
          and cap.colour_name([102.3, 98.3, 1.4]) == "amber" and cap.colour_name([102.3, 98.3, 1.4], night=True) == "amber"
          and cap.colour_name([200, 20, 10]) == "red" and cap.colour_name([57.0, 96.0, 134.8]) == "blue")
    import check_m3
    check("check_m3: only a skipped replay_look check counts as the replay stage skipped",
          check_m3.replay_stage_skipped([("replay_look: x", None, ""), ("check_m2.py regression", None, ""), ("replay_look: y", True, "")])
          == ["replay_look: x"] and check_m3.replay_stage_skipped([("a", None, "")]) == [])


def main() -> int:
    test_trains()
    test_vehicles()
    test_walkers()
    test_lens_and_review_fixes()
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    print(f"\nRESULT: {passed}/{len(CHECKS)} checks passed")
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
