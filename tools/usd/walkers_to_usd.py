#!/usr/bin/env python3
"""Rocketbox walkers for the live renderer -> skinned UsdSkel prototypes + CPU clips (out/usd/walkers).

    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow --with meshoptimizer \
        python tools/usd/walkers_to_usd.py [--force]

Writes, under out/usd/walkers/:

  <variant>.usda             49 layers, one per Rocketbox body that walker blueprint 0037..0085 can pick. `/Walker` is a
                              SkelRoot (xformOp:scale = the client's height scale) holding `/Walker/Skeleton` (66 gen2
                              joints, bind + rest transforms), `/Walker/Anim` (SkelAnimation: joints, rest-pose rotations,
                              translations, scales, NO time samples) and two skinned meshes `/Walker/Body` and
                              `/Walker/Hair` (4 influences, textured UsdPreviewSurface looks from the variant's atlas
                              slices, PNG <= 1024). Front +X, feet on y=0 at the rest pose, metres, Y up.
  clips.npz                   gen2 walk, idle and run clips resampled to uniform 30 fps, flat float32 arrays
                              rotations [frames, 66, 4] xyzw and translations [frames, 66, 3], a validity mask, per-clip
                              fps / natural speed / hips height, and per-body per-frame ground offsets (the vertical
                              root translation that puts the lowest skinned sole point on y=0). The run clip
                              (`s_rushed_run`, kind `run`) comes from tools/usd/walker_clips/ (see RUN_DIR below).
  manifest.json               blueprint -> body/variant/layer, height and scale, hips height, style and clip names per
                              walk style, and the CARLA-variant substitution table.
  README.md                   the live-drive contract (attributes per tick, joint order, phase/pace -> frame, ground
                              offsets), the substitution rule, and what was not verified.
  textures/<set>/<kind>_<L>.png   the atlas slices the layers bind.

The parsing, atlas layout, skin weights, client height / clip / style rules and the mesh decimation are imported from
tools/usd/peds_to_usd.py (the earlier static export); this script only changes the contract: a rest-pose SkelAnimation
that a live client overwrites every tick, and clips as CPU arrays instead of baked UsdSkel time samples.
"""
import argparse
import glob
import json
import math
import os
import struct
import re
import subprocess
import sys
import tempfile
import time

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, UsdSkel, Vt

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import peds_to_usd as pu  # noqa: E402

PEDS24 = pu.PEDS24
OUT = os.path.join(REPO, "out", "usd", "walkers")
BUILD = 1
FPS = 30.0                     # the uniform clip rate (source clips are 30.0-30.44 fps)
MAX_TRIS = 40000
REST_CLIP = "s_neutral_idle"   # the standing rest pose the layers display before the first state tick
SPAWN_SPEED = pu.SPAWN_SPEED    # 1.3 m/s, bridge.js spawnWalker's default (used for the default walk clip)
N_RB27 = 49                    # rb27 variants, walker.pedestrian.0037..0085
FIRST_RB27 = 37                # peds24 manifest variants come first (0..36)
WS27 = {"s_neutral_walk": 80, "s_onphoneleft_walk": 4, "s_onphoneright_walk": 4, "s_handsinpockets_walk": 6,
        "s_rushed_walk": 2, "s_crowdavoidance_walk": 1}
# clips.json marks 100STYLE clips with an S100_ source and the CARLA-exported gen2/gen3 clips with AS_. Only the
# 100STYLE clips are exported: the CARLA AS_* clips (walk_m, walk_f, idle_a, idle_b, the child set) come from the
# peds24 bank, which is flagged for Epic's MetaHuman terms, and neither their provenance nor their animation curves
# can be cleared for dataset use (client/public/models/peds24/NOTICE.md, LICENSING.md). Their walk/idle roles map to
# the 100STYLE neutral pair: walk_m/walk_f -> s_neutral_walk, idle_a/idle_b -> s_neutral_idle.
CLIP_SOURCE = "S100_"
# The peds24 bank holds no 100STYLE run clip (its only runs, run_f/run_g, are CARLA AS_* clips and so excluded above).
# Unreal plays its run clip past 2.6 m/s (ValdradaCrowd.cpp:184); the same role is filled by a 100STYLE run retargeted
# onto the gen2 skeleton by tools/assets/retarget_bvh.mjs (`run` kind: Rushed_FR.bvh, see retarget_all.sh) and kept as
# <name>.anim.json under RUN_DIR (CC BY 4.0, same terms as the walk/idle clips). Every file there is appended to the
# bank's gen2 clip table as an `s_<name>` clip of kind `run` (a stem ending `_run`); its natural speed is measured the way
# tools/assets/build_clips.mjs measures it (stance foot on the reference body).
RUN_DIR = os.path.join(HERE, "walker_clips")


def log(*a):
    print(*a, flush=True)


# ------------------------------------------------------------------ texture atlas slices
class PngTextures:
    """Atlas layers unpacked once into PNG <= 1024 (the client's KTX2 2D arrays, decoded by ktx2_to_rgba.mjs)."""

    def __init__(self, bank, out_dir):
        self.bank, self.dir, self.files = bank, os.path.join(out_dir, "textures"), {}
        self.tmp = tempfile.mkdtemp(prefix="walkers_tex_")

    def get(self, sname, kind, layer):
        """-> path relative to the layer ('./textures/<set>/<kind>_<LLL>.png')."""
        rel = f"textures/{sname}/{kind}_{layer:03d}.png"
        if rel in self.files:
            return "./" + rel
        path = os.path.join(os.path.dirname(self.dir), rel)
        if not os.path.exists(path):
            arrays = self.bank.sets[sname]
            src = os.path.join(self.bank.root, arrays[kind]["file"])
            raw = os.path.join(self.tmp, "l.rgba")
            res = subprocess.run(["node", pu.KTX2_JS, "--in", src, "--out", raw, "--layer", str(layer)],
                                 capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(f"{src} layer {layer}: {res.stderr.strip() or res.stdout.strip()}")
            meta = json.loads(res.stdout.strip().splitlines()[-1])
            arr = np.frombuffer(open(raw, "rb").read(), np.uint8).reshape(meta["height"], meta["width"], 4)
            im = Image.fromarray(arr, "RGBA")
            if max(im.size) > 1024:
                im = im.resize((1024, 1024), Image.LANCZOS)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if kind != "hair":
                im = im.convert("RGB")
            im.save(path, optimize=True)
        self.files[rel] = os.path.getsize(path)
        return "./" + rel

    def total(self):
        return sum(self.files.values())


# ------------------------------------------------------------------ clips
def resample_clip(S, clip, fps=FPS):
    """One gen2 clip -> N uniform frames: local quats xyzw (root oriented for +X forward) and translations."""
    F = int(clip["frames"])
    d = S["data"][clip["row"]:clip["row"] + F].astype(np.float64)
    N = max(2, int(round(F * fps / float(clip["fps"]))))
    src = np.arange(N, dtype=np.float64) * (F / N)
    i0 = np.floor(src).astype(np.int64) % F
    i1 = (i0 + 1) % F
    a = (src - np.floor(src))[:, None]
    aq = a[..., None]
    at = aq
    q0, q1 = d[i0, :, 0:4], d[i1, :, 0:4]
    dot = np.sum(q0 * q1, axis=-1, keepdims=True)
    q1 = np.where(dot < 0.0, -q1, q1)
    q = q0 + (q1 - q0) * aq
    q /= np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    t = d[i0, :, 4:7] + (d[i1, :, 4:7] - d[i0, :, 4:7]) * at
    ok = (d[i0, :, 7] > 0.5) & (d[i1, :, 7] > 0.5)
    parents = np.asarray(S["parents"])
    for b in np.where(parents < 0)[0]:
        q[:, b] = pu.qmul(pu.Q_FWD[None], q[:, b])
        t[:, b] = t[:, b] @ pu.R_FWD[:3, :3].T
    return {"name": clip["name"], "kind": clip["kind"], "age": clip["age"], "speed": float(clip["speed"]),
            "hipsH": float(clip["hipsH"]), "sourceFps": float(clip["fps"]), "sourceFrames": F,
            "src": str(clip.get("src") or ""), "fps": float(fps), "frames": N,
            "q": q.astype(np.float32), "t": t.astype(np.float32), "valid": ok.astype(np.uint8)}


def _fk_positions(S, q, t):
    """Global joint positions [F, nb, 3] of local rotations q [F, nb, 4] (xyzw) and translations t [F, nb, 3]."""
    nb = S["nb"]
    gq, gp = np.empty_like(q), np.empty_like(t)
    for b in range(nb):
        p = S["parents"][b]
        if p < 0:
            gq[:, b], gp[:, b] = q[:, b], t[:, b]
            continue
        gp[:, b] = gp[:, p] + np.einsum("fij,fj->fi", pu.quat_mat(gq[:, p]), t[:, b])
        gq[:, b] = pu.qmul(gq[:, p], q[:, b])
        gq[:, b] /= np.linalg.norm(gq[:, b], axis=-1, keepdims=True)
    return gp


def measure_speed(S, d, fps, run=False):
    """build_clips.mjs: a clip's natural ground speed (m/s) from its planted foot on the reference body, or 0.

    d = raw rows [F, nb, 8] (quat xyzw, translation, valid). The body keeps its reference translations except the hips,
    whose clip translation is scaled to the body's hips length; the lower foot is the planted one (within 2 cm of the
    lower foot's height) and slides backward at the clip's ground speed. That test counts the swinging foot whenever it
    is the lower one, which is harmless in a walk but dilutes a run's short stance to about half its speed (the bank's
    CARLA run_f reads 1.24 m/s); with `run` a foot is planted while it is within 3 cm of its own lowest height in the
    clip, and the planted feet's slides are averaged.
    """
    F, nb = d.shape[:2]
    ref = next((B for B in S["bodies"] if B["height"] > 1.5), S["bodies"][0])
    refT = np.asarray(ref["refT"], np.float64).reshape(nb, 3)
    refR = np.asarray(ref["refR"], np.float64).reshape(nb, 4)
    h = S["hips"]
    q = np.where(d[..., 7:8] > 0.5, d[..., 0:4], refR[None]).astype(np.float64)
    t = np.broadcast_to(refT, (F, nb, 3)).copy()
    hips_scale = np.linalg.norm(refT[h]) / max(1e-3, float(np.linalg.norm(d[0, h, 4:7])))
    t[:, h] = np.where(d[:, h, 7:8] > 0.5, d[:, h, 4:7] * hips_scale, refT[h])
    G = _fk_positions(S, q, t)
    feet = [next(i for i, n in enumerate(S["bones"]) if re.search(f"foot__{s}$", n)) for s in "LR"]
    pos = np.stack([G[:, f] for f in feet], axis=1)          # [F, 2, 3]
    vs = []
    if run:
        for foot in range(2):
            low = pos[:, foot, 1].min()
            for i in range(F):
                j = (i + 1) % F
                if pos[i, foot, 1] < low + 0.03 and pos[j, foot, 1] < low + 0.03:
                    vs.append(((pos[j, foot, 0] - pos[i, foot, 0]) * fps, (pos[j, foot, 2] - pos[i, foot, 2]) * fps))
    else:
        for i in range(F):
            j = (i + 1) % F
            k = 0 if pos[i, 0, 1] < pos[i, 1, 1] else 1
            if pos[i, k, 1] - pos[i].min(axis=0)[1] > 0.02:
                continue
            vs.append(((pos[j, k, 0] - pos[i, k, 0]) * fps, (pos[j, k, 2] - pos[i, k, 2]) * fps))
    if not vs:
        return 0.0
    m = np.mean(vs, axis=0)
    return float(math.hypot(m[0], m[1]))


def add_run_clips(S, run_dir=RUN_DIR):
    """Append every `<run_dir>/*_run.anim.json` (retarget_bvh.mjs output) to the gen2 clip table as an `s_*` run clip.

    The rows are laid out as the peds24 bank's (clips_gen2.bin: quat, translation, valid per bone) and get the same
    loop treatment Bank gives its loop clips (crowd.js fixLoop: the hips' horizontal path centred), so `resample_clip`
    handles them like a walk. Returns the added clips' names.
    """
    added = []
    for fn in sorted(glob.glob(os.path.join(run_dir, "*.anim.json"))):
        stem = os.path.basename(fn)[:-len(".anim.json")]
        if not stem.startswith(CLIP_SOURCE) or not stem.endswith("_run"):
            raise SystemExit(f"{fn}: a run clip file is named S100_<style>_run.anim.json")
        a = json.load(open(fn))
        by_bone = {t["bone"]: t for t in a["tracks"]}
        F = int(a["numFrames"])
        d = np.zeros((F, S["nb"], 8), np.float32)
        for b, name in enumerate(S["bones"]):
            tr = by_bone.get(name)
            if tr is None or not tr.get("r"):
                continue
            d[:, b, 0:4] = np.asarray(tr["r"], np.float32)
            d[:, b, 4:7] = np.asarray(tr["t"], np.float32) if tr.get("t") else 0.0
            d[:, b, 7] = 1.0
        missing = int((d[0, :, 7] < 0.5).sum())
        if missing:
            raise SystemExit(f"{fn}: {missing} of {S['nb']} joints have no track")
        fps = float(a["fps"])
        speed = measure_speed(S, d, fps, run=True)
        h = S["hips"]
        hips_h = float(np.linalg.norm(d[:, h, 4:7], axis=-1).mean())
        d[:, h, 4:6] -= d[:, h, 4:6].mean(axis=0)
        name = "s_" + stem[len(CLIP_SOURCE):]
        clip = {"name": name, "skeleton": S["name"], "kind": "run", "age": "child" if hips_h < 0.8 else "adult",
                "hipsH": round(hips_h, 4), "frames": F, "fps": fps, "row": int(len(S["data"])), "loop": True,
                "loopDup": False, "speed": round(speed, 3), "src": stem, "missingBones": 0}
        S["data"] = np.concatenate([S["data"], d])
        S["clips"].append(clip)
        S["by"][name] = clip
        added.append(name)
    return added


def clip_names(S):
    """The walk/idle/run clips exported from the gen2 clip table: 100STYLE (``S100_`` sources) only, never CARLA ``AS_*``."""
    return [c for c in S["clips"]
            if c["kind"] in ("walk", "idle", "run") and str(c.get("src") or "").startswith(CLIP_SOURCE)]


def export_run_for(P, clip_by):
    """The body's run clip (Unreal: ``C.Anim[2]`` where the body has one), or None: the age's own, else an adult one."""
    runs = [c for c in clip_by.values() if c["kind"] == "run"]
    return next((c for c in runs if c["age"] == P["age"]), next((c for c in runs if c["age"] == "adult"), None))


def export_clip_for(P, walking, speed, clip_by):
    """crowd.js `_clipFor` over the exported clips only (the per-body manifest default walk/idle clip).

    Adult styles use the same style table and seed as the client; children (whose gen2 clips are not exported) use
    the 100STYLE neutral pair, which is the documented mapping for walk_f/walk_m/idle_b. The chosen clip is the
    closest natural speed (scaled by the body's gaitK) for a walk, and seeded for an idle.
    """
    kind = "walk" if walking else "idle"
    pool = [c for c in clip_by.values() if c["kind"] == kind]
    lst = []
    if P["age"] == "adult":
        names = pu.STYLES[P["style"]][0 if walking else 1]
        lst = [clip_by[n] for n in names if n in clip_by and clip_by[n]["kind"] == kind]
    else:
        name = "s_neutral_walk" if walking else "s_neutral_idle"
        if name in clip_by and clip_by[name]["kind"] == kind:
            lst = [clip_by[name]]
    if not lst:
        lst = [c for c in pool if c["age"] == P["age"]]
    if not lst:
        lst = pool
    if not lst:
        raise SystemExit(f"no exported {kind} clip for {P['variant']['name']}")
    if not walking:
        return lst[math.floor(P["seed32"] * 7.13 * len(lst)) % len(lst)]
    best, bd = lst[0], 1e9
    for c in lst:
        d = abs(math.log(max(0.2, speed) / max(0.2, c["speed"] * P["gaitK"])))
        if d < bd:
            best, bd = c, d
    return best


def pose_at(clip, phase):
    """The live-drive sampler: phase 0..1 loops, shortest-arc nlerp over quaternions, lerp over translations.

    clip = {'q': [F, 66, 4], 't': [F, 66, 3]} (slices of clips.npz -> rotations / translations); returns
    (rot [66, 4], trans [66, 3]) float32. This is the reference the README publishes and check_walkers_host.py repeats.
    """
    F = len(clip["q"])
    s = (phase % 1.0) * F
    i0 = int(s) % F
    i1 = (i0 + 1) % F
    a = s - int(s)
    q0, q1 = clip["q"][i0].astype(np.float64), clip["q"][i1].astype(np.float64)
    if np.dot(q0.ravel(), q1.ravel()) < 0:
        q1 = -q1
    q = q0 + (q1 - q0) * a
    q /= np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    t = clip["t"][i0] + (clip["t"][i1] - clip["t"][i0]) * a
    return q.astype(np.float32), t.astype(np.float32)


# ------------------------------------------------------------------ ground offsets
def sole_points(groups, body):
    """The body's lowest vertices (bind y < 25 % of its own height) with skin, crowd model frame (peds_to_usd)."""
    g = groups["opaque"]
    lo = g["P"][:, 1] < 0.25 * body["height"]
    w = g["W"][lo] / np.maximum(g["W"][lo].sum(axis=1, keepdims=True), 1e-8)
    return g["P"][lo], g["J"][lo], w


def min_sole_y(qF, tF, parents, ibm, soles):
    """Lowest skinned sole point per frame (model units, before the layer's root scale), vectorized over frames.
    qF [F,66,4] already oriented, tF [F,66,3] with the hips translation scaled to the body."""
    V, J, W = soles
    nb = qF.shape[1]
    F = len(qF)
    L = np.zeros((F, nb, 4, 4))
    L[:, :, :3, :3] = pu.quat_mat(qF)
    L[:, :, :3, 3] = tF
    L[:, :, 3, 3] = 1.0
    G = np.zeros_like(L)
    for b, p in enumerate(parents):
        G[:, b] = L[:, b] if p < 0 else G[:, p] @ L[:, b]
    M = G @ ibm
    Vh = np.c_[V, np.ones(len(V))]
    ys = np.empty((F, len(V)))
    for f in range(F):
        ys[f] = sum(W[:, i] * np.einsum("nij,nj->ni", M[f][J[:, i]][:, :3, :], Vh)[:, 1] for i in range(4))
    return ys.min(axis=1)


# ------------------------------------------------------------------ layers
def rest_pose(P, clip, ground, hips_scale):
    """The Anim defaults: idle frame 0, every non-hips translation at the body's rest, root lowered onto y=0."""
    S, B = P["skel"], P["body"]
    nb = S["nb"]
    t = np.asarray(B["refT"], np.float64).reshape(nb, 3).copy()
    for b, p in enumerate(S["parents"]):
        if p < 0:
            t[b] = pu.R_FWD[:3, :3] @ t[b]
    h = S["hips"]
    t[h] = clip["t"][0, h].astype(np.float64) * hips_scale
    q = clip["q"][0].astype(np.float64).copy()
    if clip["valid"][0, h] == 0:
        t[h] = t[h] * 0.0 + np.asarray(B["refT"], np.float64).reshape(nb, 3)[h]
    for b, p in enumerate(S["parents"]):
        if p < 0:
            t[b, 1] -= ground
    return q, t


def write_layer(bank, P, groups, rest_q, rest_t, tex, path, walk, idle):
    """SkelRoot /Walker: Skeleton + rest-pose Anim + Body/Hair meshes + looks. No time samples anywhere."""
    V, B, S = P["variant"], P["body"], P["skel"]
    sname = B["set"]
    stage = Usd.Stage.CreateNew(path)
    stage.SetMetadata("metersPerUnit", 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    stage.SetFramesPerSecond(FPS)
    stage.SetTimeCodesPerSecond(FPS)
    root = UsdSkel.Root.Define(stage, "/Walker")
    stage.SetDefaultPrim(root.GetPrim())
    Usd.ModelAPI(root.GetPrim()).SetKind("component")
    k = P["scale"]
    UsdGeom.Xformable(root).AddScaleOp().Set(Gf.Vec3f(k, k, k))

    paths = pu.joint_paths(S)
    nb = S["nb"]
    ibm = np.asarray(B["ibm"], np.float64).reshape(nb, 4, 4).transpose(0, 2, 1)
    bind = pu.R_FWD[None] @ np.linalg.inv(ibm)
    refT = np.asarray(B["refT"], np.float64).reshape(nb, 3)
    refR = np.asarray(B["refR"], np.float64).reshape(nb, 4)
    refQ, refTr = pu.oriented_root(refR, refT, S["parents"])
    rest = np.zeros((nb, 4, 4))
    rest[:, :3, :3] = pu.quat_mat(refQ)
    rest[:, :3, 3] = refTr
    rest[:, 3, 3] = 1.0
    sk = UsdSkel.Skeleton.Define(stage, "/Walker/Skeleton")
    sk.CreateJointsAttr(Vt.TokenArray(paths))
    sk.CreateBindTransformsAttr(Vt.Matrix4dArray([Gf.Matrix4d(*np.round(m, 6).T.ravel().tolist()) for m in bind]))
    sk.CreateRestTransformsAttr(Vt.Matrix4dArray([Gf.Matrix4d(*np.round(m, 6).T.ravel().tolist()) for m in rest]))
    an = UsdSkel.Animation.Define(stage, "/Walker/Anim")
    an.CreateJointsAttr(Vt.TokenArray(paths))
    an.CreateScalesAttr(Vt.Vec3hArray([Gf.Vec3h(1, 1, 1)] * nb))
    an.CreateTranslationsAttr(Vt.Vec3fArray.FromNumpy(np.round(rest_t, 5).astype(np.float32)))
    an.CreateRotationsAttr(Vt.QuatfArray.FromNumpy(np.round(rest_q, 5).astype(np.float32)))
    UsdSkel.BindingAPI.Apply(sk.GetPrim()).CreateAnimationSourceRel().SetTargets([an.GetPath()])

    UsdGeom.Scope.Define(stage, "/Walker/Looks")
    looks, tris = {}, {}
    for kind in ("opaque", "hair"):
        g = groups.get(kind)
        if g is None or not len(g["I"]):
            continue
        name = "Body" if kind == "opaque" else "Hair"
        mpath = f"/Walker/{name}"
        mesh = UsdGeom.Mesh.Define(stage, mpath)
        Pw = g["P"] @ pu.R_FWD[:3, :3].T
        Nw = g["N"] @ pu.R_FWD[:3, :3].T
        mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(np.round(Pw, 4).astype(np.float32)))
        mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.round(Nw, 3).astype(np.float32)))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.full(len(g["I"]), 3, np.int32)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(g["I"].reshape(-1).astype(np.int32)))
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        mesh.CreateDoubleSidedAttr(kind == "hair")
        pad = 0.45
        mesh.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(*(Pw.min(0) - pad).tolist()),
                                             Gf.Vec3f(*(Pw.max(0) + pad).tolist())]))
        uv = g["UV"].copy()
        uv[:, 0] -= np.floor(uv[:, 0])
        uv[:, 1] = 1.0 - uv[:, 1]
        UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray,
                                                UsdGeom.Tokens.vertex).Set(
            Vt.Vec2fArray.FromNumpy(np.round(uv, 4).astype(np.float32)))
        Wt = np.where(g["W"] < 0.0015, 0.0, g["W"])
        Wt = Wt / np.maximum(Wt.sum(axis=1, keepdims=True), 1e-8)
        Wt = np.round(Wt, 3)
        Wt[:, 0] += 1.0 - Wt.sum(axis=1)
        Ji = np.where(Wt > 0, g["J"], 0)
        bapi = UsdSkel.BindingAPI.Apply(mesh.GetPrim())
        bapi.CreateJointIndicesPrimvar(False, 4).Set(Vt.IntArray.FromNumpy(Ji.reshape(-1).astype(np.int32)))
        bapi.CreateJointWeightsPrimvar(False, 4).Set(Vt.FloatArray.FromNumpy(Wt.reshape(-1).astype(np.float32)))
        bapi.CreateGeomBindTransformAttr(Gf.Matrix4d(1.0))
        bapi.CreateSkeletonRel().SetTargets([sk.GetPath()])
        lay, cls = pu.face_layers(g, V, kind)
        if kind == "hair":
            cls = np.full_like(cls, 3)
        combos = sorted({(int(a), int(c)) for a, c in zip(lay, cls)})
        for L, c in combos:
            key = (L, kind, c)
            if key not in looks:
                looks[key] = pu.look(stage, f"/Walker/Looks/{'hair' if kind == 'hair' else 'mat'}_L{L:03d}_c{c}",
                                     tex, sname, L, kind, c)
            faces = np.nonzero((lay == L) & (cls == c))[0].astype(np.int32)
            if len(combos) == 1:
                UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(looks[key])
                continue
            ss = UsdGeom.Subset.Define(stage, f"{mpath}/L{L:03d}_c{c}")
            ss.CreateElementTypeAttr(UsdGeom.Tokens.face)
            ss.CreateFamilyNameAttr("materialBind")
            ss.CreateIndicesAttr(Vt.IntArray.FromNumpy(faces))
            UsdShade.MaterialBindingAPI.Apply(ss.GetPrim()).Bind(looks[key])
        if len(combos) > 1:
            UsdGeom.Subset.SetFamilyType(mesh, "materialBind", UsdGeom.Tokens.partition)
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim())
        tris[kind] = int(len(g["I"]))
    total_tris = sum(tris.values())
    root.GetPrim().SetCustomData({
        "nyc:variant": V["name"], "nyc:variantIndex": int(P["vi"]), "nyc:body": B["name"], "nyc:set": sname,
        "nyc:triangles": total_tris, "nyc:scale": float(k), "nyc:height": float(P["height"]),
        "nyc:style": int(P["style"]), "nyc:walkClip": walk["name"], "nyc:idleClip": idle["name"],
        "nyc:restClip": REST_CLIP, "nyc:front": "+X", "nyc:hipsH": float(B["hipsH"]),
        "nyc:license": "MIT (Microsoft Rocketbox)"})
    stage.GetRootLayer().customLayerData = {
        "source": "tools/usd/walkers_to_usd.py (client/public/models/peds24/rb27, sim/crowd.js rules)",
        "frame": "Y-up metres, front +X, feet on y=0 at /Walker/Anim's rest pose; xformOp:scale = crowd.js height scale",
        "drive": "/Walker/Anim rotations/translations per tick (clips.npz); see out/usd/walkers/README.md",
        "license": "Microsoft Rocketbox Avatar Library (MIT), Copyright (c) 2020 Microsoft"}
    stage.GetRootLayer().Save()
    return {"triangles": total_tris, "tris": tris, "layer_bytes": os.path.getsize(path),
            "looks": len(looks)}


# ------------------------------------------------------------------ build
def rb27_variants(bank):
    out = []
    for i, V in enumerate(bank.variants):
        if V.get("set") == "rb27":
            out.append((i, V))
    return out


def height_class(V, B):
    return "child" if V.get("age") == "child" or B["height"] * (V.get("scale") or 1) < 1.4 else "adult"


def notice_text():
    """The licence notice written next to the exported walkers (bodies MIT, clips CC BY 4.0, CARLA excluded)."""
    return """# Notice: Rocketbox walkers (out/usd/walkers)

This folder is a derived work. Its contents and their licences:

| part | files | licence |
|---|---|---|
| Rocketbox bodies, materials and textures | `<body>.usda` (49 layers), `textures/` | MIT, Microsoft Rocketbox Avatar Library |
| Motion clips, retargeted and resampled | `clips.npz` | CC BY 4.0, 100STYLE dataset |
| CARLA peds24 bodies and their `AS_*` clips | **not included** | CC BY 4.0, CARLA Simulator, and Epic Games' MetaHuman terms |
| Manifest, README, this notice | `manifest.json`, `README.md`, `NOTICE.md` | MIT (repository code/media terms) |

## Rocketbox bodies and textures (MIT)

These pedestrian bodies and textures are converted from the Microsoft Rocketbox Avatar Library
(https://github.com/microsoft/Microsoft-Rocketbox): Gonzalez-Franco et al., "The Rocketbox library and the utility of
freely available rigged avatars", Frontiers in Virtual Reality (2020), doi:10.3389/frvir.2020.561558.

Changes: FBX -> glTF (FBX2glTF), the Biped skeleton re-bound to the CARLA GEN2 walker skeleton so the peds24 clips drive
it, level-of-detail meshes, textures resized and packed into KTX2 texture arrays, and here re-exported as UsdSkel
prototypes with PNG atlas slices and a flat 30 fps clip bank for the live renderer.

The library is distributed under the MIT licence:

MIT License

Copyright (c) 2020 Microsoft

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Motion clips (CC BY 4.0, 100STYLE)

`clips.npz` contains only the 100STYLE walk, idle and run clips (`s_*`; every clip's `clips.json` source begins `S100_`).
The 100STYLE dataset is by M. Mason, S. Starke and T. Komura, "Real-time style modelling of human locomotion via
feature-wise transformations", Proceedings of the ACM on Computer Graphics and Interactive Techniques (2022), and is
released under the Creative Commons Attribution 4.0 International licence (CC BY 4.0),
https://creativecommons.org/licenses/by/4.0/. Attribution: "100STYLE dataset, Mason, Starke and Komura (2022), CC BY
4.0". Changes made here: retargeting to the Rocketbox gen2 skeleton, resampling to a uniform 30 fps, the +X-forward
root turn, loop centring of the hips' horizontal path, per-body hips scaling and a per-body per-frame ground offset
(`ground` in `clips.npz` and the 49 layer rest poses). The full licence text is at the URL above.

The 100STYLE clips do not include child-proportioned locomotion; children are drawn with the adult neutral pair
(`walk_f`/`walk_m` map to `s_neutral_walk`, `idle_b` to `s_neutral_idle`, as does `idle_a`) and the adult run
`s_rushed_run`, which is the 100STYLE `Rushed_FR` take (forward run, one stride cycle) retargeted like the others.

## CARLA Simulator (CC BY 4.0) and MetaHuman terms — not redistributed here

The CARLA 0.10.0 peds24 bodies and their `AS_*` animation clips (`walk_m`, `walk_f`, `idle_a`, `idle_b`, the child
clips) are **not exported or redistributed in this folder**. They remain in the source bank
`client/public/models/peds24/` under CARLA's CC BY 4.0 licence, attribution "CARLA Simulator (carla.org), CC BY 4.0",
and are flagged for Epic Games' MetaHuman terms: all 25 CARLA-converted bodies carry `_MH` material instances and
MetaHuman-style eye materials, and their animation curves cannot be cleared of the MetaHuman provenance. The
MetaHuman licence (through the Unreal Engine EULA) forbids using MetaHuman characters or animation curves to build or
enhance a dataset or to train or test an AI model. Because the provenance of the CARLA `AS_*` clips could not be
established (clips.json names them `AS_*` while LICENSING.md credits only 100STYLE for the motion clips), they were
removed from this export: only the `S100_` 100STYLE clips above are included. See
`client/public/models/peds24/NOTICE.md` for the full MetaHuman notice.

## Scope

The 49 layers, `clips.npz`, `manifest.json` and the textures here may be used under the licences above (MIT for the
Rocketbox bodies and textures, CC BY 4.0 with attribution for the 100STYLE clips). No MetaHuman-derived asset and no
CARLA animation clip is included, and the renderer draws Rocketbox bodies only (a CARLA blueprint is substituted, see
`manifest.substitutionRule`).
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--force", action="store_true", help="rebuild every layer (default: reuse a layer whose recorded build matches)")
    args = ap.parse_args()
    t0 = time.time()
    bank = pu.Bank()
    S = bank.skel["gen2"]
    if S["nb"] != 66:
        raise SystemExit(f"expected the 66-joint gen2 skeleton, got {S['nb']}")
    if not add_run_clips(S):
        raise SystemExit(f"no run clip under {RUN_DIR}")
    os.makedirs(args.out, exist_ok=True)
    rb = rb27_variants(bank)
    if len(rb) != N_RB27:
        raise SystemExit(f"expected {N_RB27} rb27 variants, got {len(rb)}")
    log(f"bank      : {PEDS24}")
    log(f"  rb27    : {len(rb)} variants (walker.pedestrian.{FIRST_RB27:04d}..{FIRST_RB27 + len(rb) - 1:04d}), "
        f"gen2 {S['nb']} joints, {len(bank.rb27['bodies'])} bodies")

    # ---- clips (walk + idle + run, resampled to uniform 30 fps)
    clips = [resample_clip(S, c) for c in clip_names(S)]
    clip_by = {c["name"]: c for c in clips}
    if REST_CLIP not in clip_by:
        raise SystemExit(f"rest clip {REST_CLIP} missing")
    total_frames = sum(c["frames"] for c in clips)
    offsets, o = [], 0
    for c in clips:
        offsets.append(o)
        o += c["frames"]
    log(f"clips     : {len(clips)} walk/idle/run gen2 clips -> {total_frames} frames at {FPS:g} fps "
        f"({', '.join(c['name'] for c in clips[:3])}, ...)")

    # ---- per-body geometry, soles and ground offsets
    profiles, entries = {}, {}
    grounds = np.zeros((len(rb), total_frames), np.float32)
    bodies = []
    for bi, (vi, V) in enumerate(rb):
        P = bank.profile(vi)
        B = P["body"]
        lod, groups = pu.body_geometry(bank, B, MAX_TRIS)
        soles = sole_points(groups, B)
        P["_soles"] = soles
        ibm = np.asarray(B["ibm"], np.float64).reshape(S["nb"], 4, 4).transpose(0, 2, 1)
        gs = []
        refT = np.asarray(B["refT"], np.float64).reshape(S["nb"], 3)
        refTr = pu.oriented_root(np.asarray(B["refR"], np.float64).reshape(S["nb"], 4), refT,
                                 S["parents"])[1]
        for ci, c in enumerate(clips):
            s = B["hipsH"] / c["hipsH"]
            tF = np.broadcast_to(refTr, (c["frames"], S["nb"], 3)).copy()
            tF[:, S["hips"]] = c["t"][:, S["hips"]].astype(np.float64) * s
            g = min_sole_y(c["q"].astype(np.float64), tF, S["parents"], ibm, soles)
            grounds[bi, offsets[ci]:offsets[ci] + c["frames"]] = g.astype(np.float32)
            gs.append(g)
        bodies.append({"bi": bi, "vi": vi, "V": V, "P": P, "B": B, "groups": groups, "lod": lod, "grounds": gs,
                       "hipsScale": B["hipsH"] / clip_by[REST_CLIP]["hipsH"]})
        profiles[V["name"]] = P
        log(f"  body {bi + 1:2d}/{len(rb)} {V['name']:28s} {sum(len(g['I']) for g in groups.values()):6d} tris  "
            f"ground {min(g.min() for g in gs):+.3f}..{max(g.max() for g in gs):+.3f} m")

    # ---- layers
    tex = PngTextures(bank, args.out)
    old = {}
    man_path = os.path.join(args.out, "manifest.json")
    if os.path.exists(man_path) and not args.force:
        try:
            old = json.load(open(man_path))
        except Exception:
            old = {}
    old_entries = old.get("byBody", {}) if old.get("build") == BUILD else {}
    for rec in bodies:
        P, B, V = rec["P"], rec["B"], rec["V"]
        path = os.path.join(args.out, V["name"] + ".usda")
        walk = export_clip_for(P, True, SPAWN_SPEED, clip_by)
        idle = export_clip_for(P, False, 0.0, clip_by)
        ci = [c["name"] for c in clips].index(REST_CLIP)
        g0 = float(rec["grounds"][ci][0])
        rest_q, rest_t = rest_pose(P, clip_by[REST_CLIP], g0, B["hipsH"] / clip_by[REST_CLIP]["hipsH"])
        e = old_entries.get(V["name"]) if not args.force else None
        if e is None or not os.path.exists(path):
            t1 = time.time()
            e = write_layer(bank, P, rec["groups"], rest_q, rest_t, tex, path, walk, idle)
            e.update({"build": BUILD, "secs": round(time.time() - t1, 1),
                      "restGround": g0, "walkClip": walk["name"], "idleClip": idle["name"],
                      "layer": os.path.basename(path)})
            log(f"  layer {V['name']:28s} {e['triangles']:6d} tris {e['layer_bytes'] / 1e6:5.2f} MB "
                f"{e['looks']:2d} looks ({e['secs']} s)")
        else:
            # A reused layer still needs the manifest fields write_layer would have returned; restGround is the
            # negative of the authored rest root y, and the clip names follow the current export.
            e = dict(e)
            e["restGround"] = -float(e.get("restRootY", 0.0))
            e["layer_bytes"] = int(e.get("layerBytes", 0))
            e["walkClip"], e["idleClip"] = walk["name"], idle["name"]
            log(f"  layer {V['name']:28s} reused ({e['triangles']} tris)")
        run = export_run_for(P, clip_by)
        e["runClip"] = run["name"] if run else None
        entries[V["name"]] = e

    # ---- manifest
    styles = []
    for si, (wl, il) in enumerate(pu.STYLES):
        wl = [n for n in wl if n in clip_by and clip_by[n]["kind"] == "walk"]
        il = [n for n in il if n in clip_by and clip_by[n]["kind"] == "idle"]
        styles.append({"index": si, "weight27": WS27.get(wl[0], 0) if wl else 0, "walk": wl, "idle": il})
    def class_key(V, B):
        cls = height_class(V, B)
        return f"{cls}_{V.get('gender') or 'm'}" if cls == "child" else (V.get("gender") or "m")
    groups = {}
    for vi, V in rb:
        B = bank.bodies[V["body"]]
        groups.setdefault(class_key(V, B), []).append(vi)
    by_body = {}
    for rec in bodies:
        V, B, P, e = rec["V"], rec["B"], rec["P"], entries[rec["V"]["name"]]
        by_body[V["name"]] = {
            "variantIndex": rec["vi"], "variant": V["name"], "body": B["name"], "bodyFile": B["file"],
            "layer": e["layer"], "gender": V.get("gender"), "age": V.get("age"), "build": V.get("build"),
            "uniform": V.get("uniform"), "bodyHeight": B["height"], "scale": float(P["scale"]),
            "height": float(P["height"]), "hipsH": float(B["hipsH"]), "gaitK": float(P["gaitK"]),
            "style": int(P["style"]), "walkClip": e["walkClip"], "idleClip": e["idleClip"], "runClip": e["runClip"],
            "restRootY": -float(e["restGround"]), "triangles": e["triangles"], "tris": e["tris"],
            "layerBytes": e["layer_bytes"], "lod": rec["lod"]}
    entries_by_blueprint = {}
    for bi, (vi, V) in enumerate(rb):
        bp = f"walker.pedestrian.{vi:04d}"
        entries_by_blueprint[bp] = by_body[V["name"]]
    substitutions = {}
    for i in range(FIRST_RB27):
        V = bank.variants[i]
        B = bank.bodies[V["body"]]
        key = class_key(V, B)
        grp = groups.get(key) or [rv[0] for rv in rb]
        chosen = grp[i % len(grp)]
        SV, SB = bank.variants[chosen], bank.bodies[bank.variants[chosen]["body"]]
        substitutions[f"walker.pedestrian.{i:04d}"] = {
            "carlaVariant": V["name"], "gender": V.get("gender"), "age": V.get("age"),
            "class": key, "substituteBlueprint": f"walker.pedestrian.{chosen:04d}",
            "substituteVariant": SV["name"], "body": SB["name"], "layer": SB["name"] + ".usda",
            "bodyFile": SB["file"], "height": float(profiles[SV["name"]]["height"]),
            "scale": float(profiles[SV["name"]]["scale"]), "triangles": entries[SV["name"]]["triangles"]}
    manifest = {
        "format": "valdrada-walkers/1", "build": BUILD, "source": "tools/usd/walkers_to_usd.py",
        "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "bank": {"root": PEDS24, "license": {
            "bodies": {"spdx": "MIT", "source": "Microsoft Rocketbox Avatar Library",
                       "notice": "rb27/NOTICE.md",
                       "terms": "https://github.com/microsoft/Microsoft-Rocketbox/blob/master/LICENSE.md"},
            "clips": {"spdx": "CC-BY-4.0",
                      "source": "100STYLE dataset (Mason, Starke and Komura, 2022)",
                      "terms": "https://creativecommons.org/licenses/by/4.0/",
                      "notice": "NOTICE.md"},
            "notice": "NOTICE.md",
            "excluded": ("CARLA peds24 bodies and their AS_* animation clips are not exported or drawn "
                         "(CC BY 4.0, CARLA, and Epic Games' MetaHuman terms; see peds24/NOTICE.md)")}},
        "units": {"metersPerUnit": 1.0, "upAxis": "Y", "front": "+X", "feet": "y=0 at the rest pose"},
        "skeleton": {"name": "gen2", "joints": int(S["nb"]), "rootJoint": int(np.where(np.asarray(S["parents"]) < 0)[0][0]),
                     "hipsJoint": int(S["hips"]), "jointNames": pu.joint_paths(S),
                     "restTransforms": "body reference (bind) pose; /Walker/Anim holds the standing rest pose"},
        "clips": {"file": "clips.npz", "fps": FPS, "hipsJoint": int(S["hips"]),
                  "rootJoint": int(np.where(np.asarray(S["parents"]) < 0)[0][0]),
                  "rotationOrder": "xyzw", "names": [c["name"] for c in clips],
                  "kinds": [c["kind"] for c in clips], "ages": [c["age"] for c in clips],
                  "frames": [c["frames"] for c in clips], "speeds": [c["speed"] for c in clips],
                  "hipsH": [c["hipsH"] for c in clips], "sourceFps": [c["sourceFps"] for c in clips],
                  "offsets": offsets, "totalFrames": int(total_frames),
                  "license": {"spdx": "CC-BY-4.0", "source": "100STYLE dataset",
                              "terms": "https://creativecommons.org/licenses/by/4.0/",
                              "notice": "NOTICE.md"},
                  "sources": [str(c.get("src") or "") for c in clips]},
        "styles": styles,
        "bodies": [{"body": r["V"]["name"], "blueprint": f"walker.pedestrian.{r['vi']:04d}",
                    "variantIndex": r["vi"], "layer": r["V"]["name"] + ".usda",
                    "height": float(r["P"]["height"]), "scale": float(r["P"]["scale"]),
                    "triangles": entries[r["V"]["name"]]["triangles"], "lod": r["lod"]} for r in bodies],
        "byBody": by_body,
        "blueprints": entries_by_blueprint,
        "substitutions": substitutions,
        "substitutionRule": ("A walker record whose variant is 0..36 (CARLA peds24, walker.pedestrian.0000..0036, "
                             "MetaHuman terms) is drawn as a Rocketbox body: bucket the 49 rb27 variants by gender and "
                             "height class (adult m, adult f, child m, child f) and pick bucket[variant % "
                             "bucket.length]; empty bucket -> variant % 49 over all bodies. The substitute's own "
                             "blueprint entry (body, layer, height scale, clips) is used unchanged. No CARLA body is "
                             "exported or drawn."),
        "proceduralRule": ("The procedural blueprint (core --pedestrians procedural, no variant table) sends its skin "
                           "[0, 1) as the add record's variant. Map it uniformly over all 49 Rocketbox bodies with "
                           "body_order[int(hash(variant*1e6, actor id) * 49)], never through the CARLA substitution "
                           "path (which the old int(variant*49) did for 37 of every 49 draws)."),
    }
    json.dump(manifest, open(man_path, "w"), indent=1)
    log(f"manifest  : {man_path}")
    notice_path = os.path.join(args.out, "NOTICE.md")
    with open(notice_path, "w") as f:
        f.write(notice_text())
    log(f"notice    : {notice_path}")

    # ---- clips.npz (flat [frames, joints, ...] arrays + per-body ground)
    np.savez_compressed(
        os.path.join(args.out, "clips.npz"),
        rotations=np.concatenate([c["q"] for c in clips]).astype(np.float32),
        translations=np.concatenate([c["t"] for c in clips]).astype(np.float32),
        valid=np.concatenate([c["valid"] for c in clips]).astype(np.uint8),
        ground=grounds,
        body_names=np.array([r["V"]["name"] for r in bodies]),
        body_hipsH=np.array([r["B"]["hipsH"] for r in bodies], np.float32),
        clip_names=np.array([c["name"] for c in clips]),
        clip_kind=np.array([c["kind"] for c in clips]),
        clip_age=np.array([c["age"] for c in clips]),
        clip_fps=np.array([c["fps"] for c in clips], np.float32),
        clip_speed=np.array([c["speed"] for c in clips], np.float32),
        clip_hipsH=np.array([c["hipsH"] for c in clips], np.float32),
        clip_frames=np.array([c["frames"] for c in clips], np.int32),
        clip_offsets=np.array(offsets, np.int32),
        clip_source_fps=np.array([c["sourceFps"] for c in clips], np.float32),
        clip_source_frames=np.array([c["sourceFrames"] for c in clips], np.int32),
        frame_clip=np.repeat(np.arange(len(clips), dtype=np.int32), np.array([c["frames"] for c in clips], np.int32)),
        joint_names=np.array(pu.joint_paths(S)),
        hips_joint=np.int32(S["hips"]),
        root_joint=np.int32(np.where(np.asarray(S["parents"]) < 0)[0][0]),
        fps=np.float32(FPS),
    )
    npz_bytes = os.path.getsize(os.path.join(args.out, "clips.npz"))
    log(f"clips.npz : {npz_bytes / 1e6:.2f} MB")

    # ---- README (the live-drive contract): count the textures actually on disk (a rerun may reuse every layer)
    tex_files = [os.path.join(dp, f) for dp, _, fs in os.walk(os.path.join(args.out, "textures")) for f in fs]
    tex_bytes = sum(os.path.getsize(f) for f in tex_files)
    ntex = len(tex_files)
    write_readme(args.out, bank, S, clips, bodies, entries, manifest, ntex, tex_bytes, npz_bytes)
    log(f"done      : {time.time() - t0:.1f} s; {len(bodies)} layers, {ntex} textures "
        f"({tex_bytes / 1e6:.1f} MB), clips {npz_bytes / 1e6:.2f} MB")


def write_readme(out, bank, S, clips, bodies, entries, manifest, ntex, tex_bytes, npz_bytes):
    tris = [entries[r["V"]["name"]]["triangles"] for r in bodies]
    txt = """# Rocketbox walkers for the live renderer (out/usd/walkers)

Built by `tools/usd/walkers_to_usd.py` from `client/public/models/peds24/rb27/` (Microsoft Rocketbox Avatar Library,
MIT) and the 100STYLE motion clips (CC BY 4.0, retargeted); see `NOTICE.md` for the licences and attributions. The
CARLA-converted peds24 bodies and their `AS_*` animation clips (`walker.pedestrian.0000..0036`, CC BY 4.0 and Epic's
MetaHuman terms) are never exported or drawn; a renderer substitutes a Rocketbox body with the rule below.

* @@NB@@ layers `<variant>.usda`, one per rb27 body reachable from `walker.pedestrian.0037..0085`
  (`variant index = 37 + rb27 index`), @@TMIN@@..@@TMAX@@ triangles each (budget 40 000; over-budget LOD0 bodies
  are index-only decimated with meshoptimizer as `peds_to_usd.py` does).
* `clips.npz` (@@NPZ@@ MB): @@NC@@ 100STYLE walk/idle/run clips (`s_*` sources only; the CARLA `AS_*` clips were
  removed, NOTICE.md), @@NF@@ frames at @@FPS@@ fps, plus per-body ground offsets.
* `manifest.json`: blueprint -> body/variant/layer, height and scale, hips height, style and its walk/idle clips, the
  substitution table, the clip sources/licenses and the joint order.
* `NOTICE.md`: the Rocketbox MIT text, the 100STYLE CC BY 4.0 attribution and the removed CARLA clips' attribution.
* `textures/<set>/<kind>_<L>.png`: @@NTEX@@ atlas slices (@@TEX@@ MB), PNG, max side 1024.
* This README.

## Layer contract

`/Walker` (SkelRoot, component, `xformOp:scale = (k,k,k)` = the client's blueprint-default height scale; a live
walker's root overrides it with the record's `(sxz, sy, sxz)`) contains:

| prim | contents |
|---|---|
| `/Walker/Skeleton` | `joints` (66 relative joint paths, root first, hips second), `bindTransforms` (inverse IBMs with the +X-forward turn baked in), `restTransforms` (the body's reference pose) |
| `/Walker/Anim` | SkelAnimation bound with `SkelBindingAPI` (`skel:animationSource`): `joints`, `rotations` (quatf, xyzw), `translations` (float3), `scales` (half3). Authored once, at the standing rest pose. **No time samples**; the last state tick's values stay. |
| `/Walker/Body`, `/Walker/Hair` | skinned `UsdGeom.Mesh`: `primvars:st`, `primvars:skel:jointIndices` / `jointWeights` (elementSize 4, vertex), `skel:skeleton` -> `/Walker/Skeleton`, `matrix4d primvars:skel:geomBindTransform = identity`; UsdPreviewSurface looks under `/Walker/Looks`. |

The Anim defaults are `s_neutral_idle` frame 0 retargeted to the body (hips scale + ground), a neutral stand
independent of the walker's style; the first state tick overwrites it.

Frame: Y up, metres, front **+X**, feet on y = 0 at the rest pose, origin under the feet. The sim's walker faces **+Z**
at yaw 0, so place an instance with `R_y(yaw - 90 deg)` (and `R_y(-90 deg)` when driving it outside the sim).

The layer's `xformOp:scale` is the blueprint-default client scale (`manifest.byBody.<body>.scale`, the crowd's
seed-based height scale) and is only what a bare prototype displays. A live walker's root prim authors
`xformOp:scale = (sxz, sy, sxz)` from the 44-byte record every tick; that local opinion **overrides** the layer's scale
(it is the same composed attribute), so the drawn body is exactly the core's own box: `sxz` across and `sy` in height
(peds.js writes the instance matrix scale `(build, 0.92 + (slot*29 % 10)/55, build)`;
`core/tracks/recorder.mjs` decomposes it into the record). The clip gait uses the height part only:
`gaitK = body.hipsH / 1.05008 * sy`; `manifest.byBody.<body>.gaitK` is the prototype default at the layer's scale.
Until the first record row for a walker, the layer's prototype scale is the fallback.

## Driving one walker per tick

The walker record (docs/specs/actor-tracks.md) gives `phase` [0,1), `hz`, `v`, `amp`, `pace`, `sxz`, `sy`; the add
record gives the variant, outfit and tint. Per tick, pick a walk clip (walk while `amp > 0.5`, else the idle) from
`manifest.byBody.<body>.walkClip` / `idleClip`, or from the style table; a walker above 2.6 m/s plays the body's
`runClip` instead of its walk clip (Unreal `ValdradaCrowd.cpp:184`; `runClip` is null where the body has none, and
then the walk plays). Write **only** `/Walker/Anim.rotations`
and `/Walker/Anim.translations` (66 values each); `scales` stays all ones. One rule governs the clip time: a per-slot
clip clock, exactly `client/src/sim/crowd.js`'s `st.tA`.

1. Clip clock (frames), advanced every state with the state's `dt`:
   * first sight of a slot: `t = (phase * 13.7 % 1) * clip.frames` (the record's `phase` only seeds it);
   * clip change (walk <-> idle): `t = 0` for a walk clip, `t = (variant * 97.1 % 1) * clip.frames` for an idle
     (`variant` is the add record's skin); a reused slot starts over the same way;
   * every state: `t += dt * fps * rate * (pace if walk else 1)` with `fps = 30`, `pace` = the record's `pace`
     (already / 10000), `gaitK = body.hipsH / 1.05008 * sy`, `rate = clamp(v / (clip.speed * gaitK), 0.5, 2.3)`
     for a walk or run clip and `rate = 1` for an idle (`pace` scales walk clips only);
   * sample phase `= (t % clip.frames) / clip.frames`.
   Do **not** use the record's `phase` as clip time: the core's gait cycle is one per 1.43 m walked whatever the
   speed, while the exported loops cover their own (different) stride; reading `phase` directly slides the feet.
   The core's clock makes a steady walker cover exactly `clip.speed * gaitK * clip.frames / fps` metres per clip
   loop (`check_walkers_pool_host.py` asserts the recorded distance within 10 %).
2. Interpolate (`pose_at` below with the sampled phase): `rotations[j] = nlerp(q[f0,j], q[f1,j], a)` shortest arc,
   `translations[j] = lerp(t[f0,j], t[f1,j], a)`, where `f = t % clip.frames`, `f0 = floor(f)`,
   `f1 = (f0+1) % frames`, `a = f - floor(f)`.
3. Translations: keep the layer's rest translations for every joint except the hips, and set
   `translations[hips] = clip_t[f][hips] * (body.hipsH / clip.hipsH)` (the clip's own hip height is
   `clip.hipsH` in the npz / manifest.clips.hipsH; the body's is `manifest.byBody.<body>.hipsH`). A joint with `valid == 0` keeps the rest value.
4. Ground: set the root joint translation to `(0, -ground[body, frame], 0)` (the layer's root rest translation is that
   value for the rest clip). `ground` in `clips.npz` is the per-frame vertical correction that puts the lowest skinned
   sole point exactly on y = 0; it is `[bodies, total_frames]` aligned with the concatenated `rotations`/`translations`,
   so its index is `clip_offsets[clip] + f` (with the same interpolated `f`; interpolate the two ground frames too).
   Without it feet float 2..4 cm at phase 0.25.
5. Blend walk <-> idle by `amp` (e.g. `w = clamp(amp,0,1)`; the client crossfades over 0.28 s, `crowd.js` FADE).
6. Write the whole arrays in one `Sdf.ChangeBlock` per tick. Nothing is pre-baked: the same 49 layers serve any number
   of instances, so 150 walkers are 150 instances of these prims with per-instance Anim overrides (or 150
   `SkelAnimation` prims composed under them).

Rotation order is **xyzw** (Gf.Quatf / UsdSkel), translations metres, in the skeleton's local space. The joint order is
`/Walker/Skeleton.joints` (and `manifest.skeleton.jointNames`): root `crl_root`, hips `crl_hips__C` (index 1), then the
gen2 hierarchy. The root's rotation already carries the +X-forward turn; do not add it again when writing local values.

### `pose_at` (pure Python / numpy; the reference implementation in `walkers_to_usd.py`)

```python
import numpy as np

def pose_at(clip, phase):
    \"\"\"clip: {'q':[F,J,4], 't':[F,J,3]}; phase 0..1 -> (rot[J,4], trans[J,3]) float32.\"\"\"
    F = len(clip["q"]); s = (phase % 1.0) * F
    i0 = int(s) % F; i1 = (i0 + 1) % F; a = s - int(s)
    q0, q1 = clip["q"][i0], clip["q"][i1]
    if np.dot(q0.ravel(), q1.ravel()) < 0: q1 = -q1
    q = q0 + (q1 - q0) * a
    q /= np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    t = clip["t"][i0] + (clip["t"][i1] - clip["t"][i0]) * a
    return q.astype(np.float32), t.astype(np.float32)
```

Slurp the arrays from `clips.npz`: `clip = {'q': rotations[off:off+n], 't': translations[off:off+n]}` with
`offsets = manifest.clips.offsets` / `clip_offsets` in the npz (and `frame_clip[frame]` gives each flat frame's clip
index).

## Substitution of CARLA variants

The core can still send `walker.pedestrian.0000..0036` (the 37 CARLA peds24 variants, MetaHuman terms). Those bodies are
not exported. Rule (also `manifest.substitutionRule` and the 37 `manifest.substitutions` entries):

* class = the variant's gender and height class (`adult m`, `adult f`, `child m`, `child f`; child when the CARLA
  variant's age is child or its body stands under 1.4 m);
* bucket = the rb27 variants of that class, in manifest order;
* pick `bucket[variant % bucket.length]`; if the class has no bucket, pick `variant % 49` over all rb27 bodies;
* use the substitute's own `manifest.byBody` entry (layer, height scale, clips) exactly as if that blueprint had been sent.

This is deterministic per variant, independent of the walker, and keeps gender and the child/adult height class. Police
uniforms have no Rocketbox equivalent and are substituted like any adult of their gender.

## The procedural blueprint

With no variant table (`--pedestrians procedural`) the hello's `walker_variants` is empty and the only walker
blueprint is `walker.pedestrian.procedural`. Its add record still carries a skin fraction `variant` [0, 1); read as a
blueprint index it named a CARLA variant for 37 of every 49 draws, so the renderer hashes it with the actor id:

```
body = body_order[int(hash(variant * 1e6, actor_id) * 49)]
```

which is uniform over all 49 Rocketbox bodies and never takes the CARLA substitution path
(`manifest.proceduralRule`; `check_walkers_pool_host.py` checks 4900 skins hit every body). Body choice is the only
thing the procedural mode needs: the clip, scale and semantics rules are the same as for any walker.

## Licence and clip provenance

* **Bodies and textures:** Microsoft Rocketbox Avatar Library, MIT (full text in `NOTICE.md`).
* **Motion clips:** 100STYLE dataset (Mason, Starke and Komura, 2022), CC BY 4.0 (attribution in `NOTICE.md`).
* **What the source bank held.** `client/public/models/peds24/clips.json` has 42 exported gen2 walk/idle clips: four
  with CARLA `AS_*` sources (`walk_m` = `AS_male2_WalkCicle0E`, `walk_f` = `AS_Girl_walkCicle0C`, `idle_a` =
  `AS_GEN2_idle`, `idle_b` = `AS_Girl_IdleCicle0C`) plus the CARLA child set (`walk_c` = `AS_ShortWalkingG3`, ...);
  every 100STYLE clip has an `S100_*` source. Its two run clips (`run_f`, `run_g`) are `AS_*` too, so the bank holds no
  100STYLE run: `s_rushed_run` is retargeted from `Rushed_FR.bvh` by `tools/assets/retarget_bvh.mjs ... run` and kept in
  `tools/usd/walker_clips/`, which this script appends to the gen2 clip table. Its `speed` is the planted-foot slide of
  its stance phases on the reference body (the walk clips' lower-foot test reads a run at about half its speed).
* **The doubt.** `LICENSING.md` credits "Pedestrian motion clips ... CC BY 4.0, 100STYLE" and separately flags the
  whole peds24 bank (bodies, `_MH` materials) for Epic's MetaHuman terms; `peds24/NOTICE.md` repeats the MetaHuman
  restriction on "animation curves" and the ban on using them to build/train datasets. The CARLA `AS_*` walk/idle
  clips' provenance (whether they are MetaHuman-derived animation) cannot be established from `clips.json`.
* **Decision.** Remove the CARLA `AS_*` clips and export only the `S100_` 100STYLE clips (`clips.npz` has 39 clips).
  The removed clips' walk/idle roles map to the 100STYLE neutral pair: `walk_m`/`walk_f` -> `s_neutral_walk`;
  `idle_a`/`idle_b` -> `s_neutral_idle`; `run_f`/`run_g` -> `s_rushed_run`. This is why no `walk_m`/`idle_a`/`run_f` appear in the manifest or the npz.

## Verification (host, no Kit)

```sh
cd /tmp    # uv fails on the broken /media/ubuntu_data/.venv ancestor symlink from inside the repo
~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy \\
    python tools/usd/omniverse/valdrada_omni/check_walkers_host.py
```

It opens every layer, checks 66 joints, the 4-influence weights (sum 1, indices in range), PNG textures (exist, <=1024),
the triangle budget, then writes the walk clip at phase 0.25 into `/Walker/Anim` and skins on the CPU with
`UsdSkel.Cache` / `SkelQuery` / `SkinningQuery.ComputeSkinnedPoints`: max point displacement versus the rest pose and the
lowest skinned point (feet on y = 0 within 5 cm for the sample of five bodies).

## What was not verified here

* No Kit/Isaac Sim render: shading, PNG colours, hair alpha and 150 simultaneous 66-joint instances were not rendered
  or timed on a GPU. M1 draws walkers on the host only; Kit needs spike S4 (`FabricSkelWriter`) and the Kit wiring,
  which is a later step, so this folder must not be read as "walkers in Kit". Only `usd-core` CPU skinning, file/asset
  integrity and the numbers printed by the check were verified.
* The per-instance Anim override path in Kit (one SkelAnimation per walker, or an override under an instanceable
  SkelRoot) was not exercised on a stage; it is the interface `peds_to_usd.py`'s live neighbours use, not a Kit run.
* The clips are the retained 100STYLE clips at their own authored speed; retargeting to a body is the hips scaling
  plus the ground track above. No foot IK, no walk/idle clip crossfade curve beyond `amp`, no seated poses.
* The CARLA `AS_*` walk/idle clips were removed rather than relicensed: `clips.json` names them `AS_*` (CARLA's
  export) while LICENSING.md credits only 100STYLE for the motion clips, and the peds24 bank carries Epic's MetaHuman
  terms, so their provenance could not be cleared for dataset use. `walk_m`/`walk_f` map to `s_neutral_walk`,
  `idle_a`/`idle_b` to `s_neutral_idle` (see NOTICE.md).
* `clips.npz` translation entries other than the hips are zero by design (the 100STYLE clips only animate the hips'),
  and the layer's rest translations are used for them.
"""
    for k, v in {"@@NB@@": len(bodies), "@@TMIN@@": min(tris), "@@TMAX@@": max(tris),
                 "@@NPZ@@": f"{npz_bytes / 1e6:.1f}", "@@NC@@": len(clips),
                 "@@NF@@": sum(c["frames"] for c in clips), "@@FPS@@": f"{FPS:g}",
                 "@@NTEX@@": ntex, "@@TEX@@": f"{tex_bytes / 1e6:.1f}"}.items():
        txt = txt.replace(k, str(v))
    open(os.path.join(out, "README.md"), "w").write(txt)


if __name__ == "__main__":
    main()
