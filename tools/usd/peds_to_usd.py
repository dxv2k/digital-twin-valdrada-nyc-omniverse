#!/usr/bin/env python3
"""The client's photoreal walkers (client/public/models/peds24, sim/crowd.js) -> UsdSkel prototypes + gait clips.

    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow --with meshoptimizer \
        python tools/usd/peds_to_usd.py --npz out/usd/sim/sim_recording.npz [--preview]

tools/usd/sim_to_usd.py --from-npz calls prepare() itself, so the stage rebuild needs no separate run.

Bank (tools/assets/build_peds.mjs, build_rocketbox.mjs, build_clips.mjs): 25 CARLA bodies (manifest.json) + 49 Rocketbox
bodies re-bound to the CARLA GEN2 skeleton (rb27/manifest.json). A body GLB holds three LODs, each an 'opaque' and a
'hair' primitive in bind space, with JOINTS_0/WEIGHTS_0 in the skeleton's canonical bone order and per-vertex _SLOT /
_CLS / _PART. Its look comes from a VARIANT: a slot -> layer table into four KTX2 2-D array atlases per set (albedo,
normal, orm, hair); _SLOT >= 100 is a fixed layer (a prop), an opaque face on UDIM tile u in [k, k+1) samples layer + k.
Clips (clips.json + clips_<skeleton>.bin) are rows of per-bone local quaternion xyzw + translation xyz + valid flag.

Blueprint -> variant (core/api/session.mjs crowdVariants, client/src/api/bridge.js blueprints/spawnWalker):
`walker.pedestrian.NNNN` is variants[NNNN] of [manifest.variants..., rb27.variants...] (bodies present), and the
walker's skin seed is (pool.indexOf(NNNN) + 0.5) / pool.length over the weighted pool. Everything per walker that
crowd.js derives from that seed is reproduced: the walk style (setAnim: STYLE_BAG with the WS27 weights, heavyset on
heavy builds), the height (_heightScale: TARGET_H by gender/age, +-4 % by seed, clamped 0.7..1.1), the clips
(_clipFor: age class, KC27 children, the style's walk list by nearest natural speed, idle by seed) and the playback
rate (rate = speed / (clip.speed * hipsH / refHips * scale), clamped 0.5..2.3), with fixLoop's hips centring.

USD per variant (out/usd/models/peds/<variant>.usda, Y-up metres, front +X, feet on y=0, origin = the client's
instance origin under the feet): SkelRoot /Ped (xformOp:scale = the client's height scale) > Skeleton (66 GEN2 joints;
bindTransforms = inverse IBMs, restTransforms = the body's reference pose) > SkelAnimation Anim (one walk loop), and
Mesh Body / Hair (LOD0 without the carried props, decimated index-only with meshoptimizer where it exceeds 40k
triangles: bind-space points, normals, st, 4 joint influences) with GeomSubsets bound to UsdPreviewSurface looks of the
variant's atlas layers (PNG/JPG <= 1024 under textures/<set>/; no garment recolour). The crowd's model frame is +Z
forward; a +90 deg turn about Y is baked into the bind transforms, the root joint and the points. Every clip frame's
root joint is lowered so the lowest skinned sole point sits on y = 0 (the clips' hips heights leave it 0-7 cm off).
Gait clips: anim/<variant>__<clip>.usda (one loop of local joint transforms, frame k at time code k) with
anim/manifest.usda; sim_to_usd.py gives each walker's Anim prim value clips (UsdClipsAPI): clipActive switches walk /
idle from the recorded speed, clipTimes integrates the playback rate tick by tick (jump discontinuities at loop
wraps), so stride follows speed and walkers start out of phase.
"""
import argparse
import json
import math
import os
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
from glb_to_usd import KTX2_JS, accessor, node_worlds, read_glb  # noqa: E402

PEDS24 = os.path.join(REPO, "client", "public", "models", "peds24")
OUT = os.path.join(REPO, "out", "usd", "models", "peds")
BUILD = 5                    # bump when prototype / clip output changes (prepare() rebuilds stale entries)
STAGE_TCPS = 20.0            # sim.usda time codes per second (one tick = one time code)
MAX_TRIS = 40000

# client/src/sim/crowd.js
TARGET_H = {"m": 1.77, "f": 1.65, "child": 1.22}
STYLES = [
    (["s_neutral_walk", "s_neutral_walk_fast", "s_neutral_walk_slow", "walk_m"], ["s_neutral_idle", "idle_a"]),
    (["s_onphoneleft_walk"], ["s_onphoneleft_idle"]),
    (["s_onphoneright_walk"], ["s_onphoneright_idle"]),
    (["s_handsinpockets_walk"], ["s_handsinpockets_idle"]),
    (["s_proud_walk"], ["s_proud_idle", "s_akimbo_idle"]),
    (["s_rushed_walk", "s_neutral_walk_fast"], ["s_rushed_idle"]),
    (["s_depressed_walk"], ["s_depressed_idle"]),
    (["s_armsbehindback_walk"], ["s_armsbehindback_idle"]),
    (["s_lookup_walk"], ["s_lookup_idle"]),
    (["s_crowdavoidance_walk"], ["s_neutral_idle"]),
    (["s_strutting_walk"], ["s_strutting_idle"]),
    (["s_pendulumhands_walk"], ["s_pendulumhands_idle"]),
    (["s_bigsteps_walk"], ["s_armsfolded_idle"]),
    (["s_armsfolded_walk"], ["s_armsfolded_idle"]),
    (["s_old_walk"], ["s_old_idle"]),
    (["s_elated_walk"], ["s_elated_idle"]),
    (["s_heavyset_walk"], ["s_heavyset_idle"]),
]
W27 = {"s_neutral_walk": 80, "s_onphoneleft_walk": 4, "s_onphoneright_walk": 4, "s_handsinpockets_walk": 6,
       "s_rushed_walk": 2, "s_crowdavoidance_walk": 1}
STYLE_BAG = [i for i, (walk, _) in enumerate(STYLES) for _ in range(W27.get(walk[0], 0))]
SPAWN_SPEED = 1.3            # bridge.js spawnWalker: attrs.speed default, setAnim(.., speed * 4.4, ..)

# the turn baked into every prototype: crowd model +Z forward -> USD prototype +X forward (R_y(+90 deg))
R_FWD = np.array([[0.0, 0.0, 1.0, 0.0], [0.0, 1.0, 0.0, 0.0], [-1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]])
Q_FWD = np.array([0.0, math.sin(math.pi / 4), 0.0, math.cos(math.pi / 4)])   # xyzw

WALK_ON, WALK_OFF, DWELL = 0.30, 0.15, 2      # m/s thresholds and ticks a state change must persist
IDLE_STEP = 3                                  # idle clips: every 3rd frame (slow motion, linear in between)


def log(*a):
    print(*a, flush=True)


# ------------------------------------------------------------------ crowd.js rules
def _u32(x):
    return x & 0xFFFFFFFF


def hash_js(a, b=0):
    """crowd.js hash(a, b) (Math.imul / >>> on 32-bit ints) -> [0, 1)."""
    h = _u32(_u32((a & 0xFFFFFFFF) ^ 0x9E3779B9) * 0x85EBCA6B) ^ _u32(_u32(b & 0xFFFFFFFF) * 0xC2B2AE35)
    h ^= h >> 15
    h = _u32(h * 0x2C1B3C6D)
    h ^= h >> 12
    return (h % 100003) / 100003.0


def f32(x):
    return float(np.float32(x))


def qmul(a, b):
    ax, ay, az, aw = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    bx, by, bz, bw = b[..., 0], b[..., 1], b[..., 2], b[..., 3]
    return np.stack([aw * bx + bw * ax + ay * bz - az * by,
                     aw * by + bw * ay + az * bx - ax * bz,
                     aw * bz + bw * az + ax * by - ay * bx,
                     aw * bw - (ax * bx + ay * by + az * bz)], -1)


def quat_mat(q):
    x, y, z, w = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    R = np.empty(q.shape[:-1] + (3, 3))
    R[..., 0, 0] = 1 - 2 * (y * y + z * z); R[..., 0, 1] = 2 * (x * y - z * w); R[..., 0, 2] = 2 * (x * z + y * w)
    R[..., 1, 0] = 2 * (x * y + z * w); R[..., 1, 1] = 1 - 2 * (x * x + z * z); R[..., 1, 2] = 2 * (y * z - x * w)
    R[..., 2, 0] = 2 * (x * z - y * w); R[..., 2, 1] = 2 * (y * z + x * w); R[..., 2, 2] = 1 - 2 * (x * x + y * y)
    return R


class Bank:
    """manifest + rb27 as sim/crowd.js loadCrowd and core/api/session.mjs crowdVariants build them."""

    def __init__(self, root=PEDS24):
        self.root = root
        man = json.load(open(os.path.join(root, "manifest.json")))
        rbf = os.path.join(root, "rb27", "manifest.json")
        rb = json.load(open(rbf)) if os.path.exists(rbf) else None
        self.manifest, self.rb27 = man, rb
        self.sets = {"peds24": man["arrays"]}
        if rb:
            self.sets[rb.get("set") or "rb27"] = rb["arrays"]
        self.bodies = {}
        for name, B in man["bodies"].items():
            self.bodies[name] = dict(B, name=name, set="peds24")
        if rb:
            for name, B in rb["bodies"].items():
                self.bodies[name] = dict(B, name=name, set=B.get("set") or rb.get("set") or "rb27")
        self.variants = [v for v in man["variants"] + (rb["variants"] if rb else []) if v["body"] in self.bodies]
        self.pool = []
        for i, v in enumerate(self.variants):
            w = v.get("weight")
            if w is None:
                w = 1 if v.get("uniform") == "police" else 2 if v.get("age") == "child" else 4 if v.get("build") == "heavy" else 10
            self.pool += [i] * w
        clip_idx = json.load(open(os.path.join(root, "clips.json")))
        self.skel = {}
        for k, S in man["skeletons"].items():
            if not S.get("parents"):
                continue
            nb = len(S["bones"])
            data = np.fromfile(os.path.join(root, f"clips_{k}.bin"), dtype=np.float32).reshape(-1, nb, 8).copy()
            hips = next(i for i, b in enumerate(S["bones"]) if "hips" in b.lower())
            clips = [dict(c) for c in clip_idx["clips"] if c["skeleton"] == k]
            for c in clips:            # crowd.js fixLoop: centre the hips' horizontal path (skeleton z up)
                if c.get("loop") and c["frames"] > 3:
                    rows = data[c["row"]:c["row"] + c["frames"], hips, 4:6]
                    rows -= rows.mean(axis=0)
            self.skel[k] = {"name": k, "bones": S["bones"], "parents": S["parents"], "nb": nb, "hips": hips,
                            "data": data, "clips": clips, "by": {c["name"]: c for c in clips}, "bodies": []}
        for B in self.bodies.values():
            S = self.skel.get(B["skeleton"])
            if S is not None:
                S["bodies"].append(B)
        for S in self.skel.values():
            h = S["hips"]
            for B in S["bodies"]:
                B["hipsH"] = float(np.linalg.norm(B["refT"][h * 3:h * 3 + 3]))
            ref = next((B for B in S["bodies"] if B["height"] > 1.5), S["bodies"][0] if S["bodies"] else None)
            S["refHips"] = ref["hipsH"] if ref else 1.0

    # ---- the walker blueprint table (bridge.js)
    @staticmethod
    def variant_of(blueprint):
        return int(str(blueprint).rsplit(".", 1)[1], 10)

    def profile(self, vi):
        """What crowd.js derives for a walker spawned from blueprint vi (spawnWalker's skin = its pool slot)."""
        V = self.variants[vi]
        B = self.bodies[V["body"]]
        S = self.skel[B["skeleton"]]
        pi = self.pool.index(vi)
        skin = (pi + 0.5) / len(self.pool)                  # double (setAnim's argument)
        seed32 = f32(skin)                                  # st.seed is a Float32Array
        hsd = hash_js(math.floor(skin * 1e6), 5)
        if V.get("build") == "heavy" and hsd < 0.2:
            style = len(STYLES) - 1
        elif SPAWN_SPEED > 1.62 and hsd < 0.12:
            style = 5
        else:
            style = STYLE_BAG[math.floor(hash_js(math.floor(skin * 1e6), 9) * len(STYLE_BAG))]
        key = "child" if V.get("age") == "child" else V.get("gender") or "m"
        target = TARGET_H[key] * (0.96 + 0.08 * hash_js(math.floor(seed32 * 1e6), 3))
        h = B["height"] * (V.get("scale") or 1)
        hs = max(0.7, min(1.1, target / h))
        k = (V.get("scale") or 1) * hs
        age = "child" if V.get("age") == "child" or B["height"] * (V.get("scale") or 1) < 1.4 else "adult"
        return {"vi": vi, "variant": V, "body": B, "skel": S, "skin": skin, "seed32": seed32, "style": style,
                "scale": k, "height": B["height"] * k, "age": age, "gaitK": B["hipsH"] / S["refHips"] * k}

    def clip_for(self, P, walking, speed):
        """crowd.js _clipFor (WS27 + KC27 on, no forced clip, standing pose)."""
        S, V = P["skel"], P["variant"]
        pool = [c for c in S["clips"] if c["kind"] == ("walk" if walking else "idle")]
        lst = [c for c in pool if c["age"] == P["age"]]
        if walking and P["age"] == "child":
            if S["name"] == "gen2":
                names = ["walk_f", "s_neutral_walk"] if V.get("gender") == "f" else ["s_neutral_walk", "walk_m"]
                sl = [c for c in S["clips"] if c["name"] in names]
                if sl:
                    lst = sl
            else:
                lst = [c for c in lst if c["name"] != "joy_c"]
        if P["age"] == "adult" and S["name"] == "gen2":
            names = STYLES[P["style"]][0 if walking else 1]
            sl = [c for c in S["clips"] if c["name"] in names]
            if sl:
                lst = sl
        if not lst:
            lst = pool or S["clips"]
        if not walking:
            return lst[math.floor(P["seed32"] * 7.13 * len(lst)) % len(lst)]
        best, bd = lst[0], 1e9
        for c in lst:
            d = abs(math.log(max(0.2, speed) / max(0.2, c["speed"] * P["gaitK"])))
            if d < bd:
                best, bd = c, d
        return best

    @staticmethod
    def rate(P, clip, speed):
        if clip["kind"] == "walk" and clip["speed"] > 0.1:
            return min(2.3, max(0.5, speed / (clip["speed"] * P["gaitK"])))
        return 1.0

    # ---- pose: crowd.js POSE_FS for one clip (no blend), as local joint transforms
    def locals_at(self, P, clip, frame):
        """-> (quat xyzw (nb, 4), translation (nb, 3)) local transforms at integer clip frame."""
        S, B = P["skel"], P["body"]
        D = S["data"][clip["row"] + (frame % clip["frames"])]
        nb = S["nb"]
        refT = np.asarray(B["refT"], np.float64).reshape(nb, 3)
        refR = np.asarray(B["refR"], np.float64).reshape(nb, 4)
        ok = D[:, 7] > 0.5
        q = np.where(ok[:, None], D[:, 0:4], refR).astype(np.float64)
        q /= np.linalg.norm(q, axis=1, keepdims=True)
        t = refT.copy()
        h = S["hips"]
        if ok[h]:
            t[h] = D[h, 4:7] * (B["hipsH"] / (clip.get("hipsH") or B["hipsH"]))
        return q, t


def oriented_root(q, t, parents):
    """Bake R_FWD into the root joint(s): local' = R_FWD x local."""
    q, t = q.copy(), t.copy()
    for b, p in enumerate(parents):
        if p < 0:
            q[b] = qmul(Q_FWD, q[b])
            t[b] = R_FWD[:3, :3] @ t[b]
    return q, t


def joint_paths(S):
    def ident(s):
        s = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in s)
        return s if s and not s[0].isdigit() else "_" + s
    paths = []
    for b, p in enumerate(S["parents"]):
        paths.append(ident(S["bones"][b]) if p < 0 else paths[p] + "/" + ident(S["bones"][b]))
    return paths


# ------------------------------------------------------------------ geometry
def body_geometry(bank, B, max_tris=MAX_TRIS):
    """LOD0 without carried props, in the crowd's model frame; over max_tris it is decimated (meshoptimizer, index-only:
    vertices, UV seams, slots and skin weights are kept) rather than dropped to LOD1, whose bodies are 6k triangles.
    -> (lod label, {'opaque': g, 'hair': g}) with P, N, UV, J, W, slot, cls, part, I (tri index (n, 3))."""
    doc, bins = read_glb(os.path.join(bank.root, B["file"]))
    worlds = node_worlds(doc)
    mats = [m.get("name") for m in doc.get("materials", [])]
    node = next((i for i, n in enumerate(doc["nodes"]) if n.get("name") == "LOD0" and n.get("mesh") is not None), None)
    if node is None:
        raise RuntimeError(f"{B['name']}: no LOD0 node")
    W4 = worlds[node]
    cache, groups = {}, {}
    for pr in doc["meshes"][doc["nodes"][node]["mesh"]]["primitives"]:
        a = pr["attributes"]
        kind = "hair" if mats[pr["material"]] == "hair" else "opaque"
        P = accessor(doc, bins, a["POSITION"], cache).astype(np.float64) @ W4[:3, :3].T + W4[:3, 3]
        N = accessor(doc, bins, a["NORMAL"], cache).astype(np.float64) @ np.linalg.inv(W4[:3, :3])
        N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)
        UV = accessor(doc, bins, a["TEXCOORD_0"], cache).astype(np.float64)
        J = accessor(doc, bins, a["JOINTS_0"], cache).astype(np.int32)
        Wt = accessor(doc, bins, a["WEIGHTS_0"], cache).astype(np.float64)
        slot = np.rint(accessor(doc, bins, a["_SLOT"], cache).ravel()).astype(np.int32)
        cls = np.rint(accessor(doc, bins, a["_CLS"], cache).ravel()).astype(np.int32)
        part = np.rint(accessor(doc, bins, a["_PART"], cache).ravel()).astype(np.int32)
        I = accessor(doc, bins, pr["indices"], cache).ravel().astype(np.int64).reshape(-1, 3)
        I = I[part[I[:, 0]] < 10]                        # the carried props (10 + fit id) stay off
        used = np.unique(I)
        remap = np.full(len(P), -1, np.int64)
        remap[used] = np.arange(len(used))
        groups[kind] = {"P": P[used], "N": N[used], "UV": UV[used], "J": J[used], "W": Wt[used],
                        "slot": slot[used], "cls": cls[used], "part": part[used], "I": remap[I]}
    tris = sum(len(g["I"]) for g in groups.values())
    if tris <= max_tris:
        return "LOD0", groups
    # hair cards are small islands that stop simplifying early (and show it): they get a gentle pass, the body
    # takes what is left of the budget
    budget = int(max_tris * 0.98)
    if "hair" in groups:
        groups["hair"] = decimate(groups["hair"], int(len(groups["hair"]["I"]) * budget / tris), max_err=0.02)
    left = budget - (len(groups["hair"]["I"]) if "hair" in groups else 0)
    groups["opaque"] = decimate(groups["opaque"], left)
    return "LOD0-simplified", groups


def decimate(g, target_tris, max_err=1.0):
    """meshopt_simplify towards target_tris (error bound raised up to max_err), unused vertices compacted."""
    import meshoptimizer as mo
    if len(g["I"]) <= target_tris:
        return g
    pos = np.ascontiguousarray(g["P"], np.float32)
    idx = np.ascontiguousarray(g["I"].reshape(-1), np.uint32)
    for err in [e for e in (0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0) if e <= max_err]:
        dst = np.zeros(len(idx), np.uint32)
        n = mo.simplify(dst, idx, pos, target_index_count=3 * target_tris, target_error=err)
        if n <= 3 * target_tris:
            break
    I = dst[:n].astype(np.int64).reshape(-1, 3)
    used = np.unique(I)
    remap = np.full(len(g["P"]), -1, np.int64)
    remap[used] = np.arange(len(used))
    out = {k: v[used] for k, v in g.items() if k != "I"}
    out["I"] = remap[I]
    out["simplify_error"] = err
    return out


def face_layers(g, V, kind):
    """crowd.js SKIN_VERT_POS / crowdUV: per triangle the array layer (slot table, fixed >= 100, + UDIM tile)."""
    I = g["I"]
    slot = g["slot"][I[:, 0]]
    lay = np.zeros(len(I), np.int64)
    table = V["layers"]
    for s in np.unique(slot):
        m = slot == s
        if s >= 100:
            lay[m] = s - 100
        else:
            lay[m] = max(0, table[s] if s < len(table) and table[s] is not None else 0)
    if kind == "opaque":
        tile = np.floor(g["UV"][I, 0].mean(axis=1)).astype(np.int64)
        lay += np.maximum(tile, 0)
    return lay, g["cls"][I[:, 0]]


# ------------------------------------------------------------------ textures
class Textures:
    """Atlas layers unpacked once (tools/usd/ktx2_to_rgba.mjs, the Basis transcoder three.js vendors)."""

    def __init__(self, bank, out_dir):
        self.bank, self.dir, self.bytes, self.files = bank, os.path.join(out_dir, "textures"), 0, {}
        self.tmp = tempfile.mkdtemp(prefix="peds_tex_")

    def get(self, sname, kind, layer):
        """-> path relative to the prototype layer ('./textures/<set>/<kind>_<LLL>.<ext>')."""
        ext = "png" if kind in ("hair", "normal") else "jpg"
        rel = f"textures/{sname}/{kind}_{layer:03d}.{ext}"
        if rel in self.files:
            return "./" + rel
        path = os.path.join(os.path.dirname(self.dir), rel)
        if not os.path.exists(path):
            arrays = self.bank.sets[sname]
            src = os.path.join(self.bank.root, arrays[kind]["file"])
            raw = os.path.join(self.tmp, "l.rgba")
            res = subprocess.run(["node", KTX2_JS, "--in", src, "--out", raw, "--layer", str(layer)],
                                 capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(f"{src} layer {layer}: {res.stderr.strip() or res.stdout.strip()}")
            meta = json.loads(res.stdout.strip().splitlines()[-1])
            arr = np.frombuffer(open(raw, "rb").read(), np.uint8).reshape(meta["height"], meta["width"], 4)
            im = Image.fromarray(arr, "RGBA")
            if max(im.size) > 1024:
                im = im.resize((1024, 1024), Image.LANCZOS)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if kind == "hair":
                im.save(path, optimize=True)
            elif kind == "normal":
                im.convert("RGB").save(path, optimize=True)
            else:
                im.convert("RGB").save(path, quality=92, subsampling=0)
        self.files[rel] = os.path.getsize(path)
        return "./" + rel

    def total(self):
        return sum(self.files.values())


def look(stage, path, tex, sname, layer, kind, cls):
    """UsdPreviewSurface for one atlas layer and class (crowd.js PL31 roughness ranges; no garment recolour)."""
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, path + "/PreviewSurface")
    sh.CreateIdAttr("UsdPreviewSurface")
    sh.CreateInput("useSpecularWorkflow", Sdf.ValueTypeNames.Int).Set(0)
    mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
    st = UsdShade.Shader.Define(stage, path + "/st")
    st.CreateIdAttr("UsdPrimvarReader_float2")
    st.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")
    st.CreateOutput("result", Sdf.ValueTypeNames.Float2)

    def uv_tex(name, file, cs, scale=None, bias=None):
        t = UsdShade.Shader.Define(stage, f"{path}/{name}")
        t.CreateIdAttr("UsdUVTexture")
        t.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(file)
        t.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set(cs)
        t.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
        t.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
        if scale is not None:
            t.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(*scale))
        if bias is not None:
            t.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(*bias))
        t.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(st.ConnectableAPI(), "result")
        return t

    if kind == "hair":
        t = uv_tex("hair", tex.get(sname, "hair", layer), "sRGB")
        t.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
        t.CreateOutput("a", Sdf.ValueTypeNames.Float)
        sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(t.ConnectableAPI(), "rgb")
        sh.CreateInput("opacity", Sdf.ValueTypeNames.Float).ConnectToSource(t.ConnectableAPI(), "a")
        sh.CreateInput("opacityThreshold", Sdf.ValueTypeNames.Float).Set(0.35)
        sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.6)
        sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
        return mat
    ta = uv_tex("albedo", tex.get(sname, "albedo", layer), "sRGB")
    ta.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
    sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(ta.ConnectableAPI(), "rgb")
    tn = uv_tex("normal", tex.get(sname, "normal", layer), "raw", (2, 2, 2, 1), (-1, -1, -1, 0))
    tn.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
    sh.CreateInput("normal", Sdf.ValueTypeNames.Normal3f).ConnectToSource(tn.ConnectableAPI(), "rgb")
    orm = tex.get(sname, "orm", layer)
    to = uv_tex("orm", orm, "raw")
    to.CreateOutput("r", Sdf.ValueTypeNames.Float)
    sh.CreateInput("occlusion", Sdf.ValueTypeNames.Float).ConnectToSource(to.ConnectableAPI(), "r")
    if cls == 2:            # eyes: wet
        sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.08)
        sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
        return mat
    # skin: mix(0.5, 0.68, orm.g); cloth: clamp(orm.g, 0.35, 1) ~ 0.35 + 0.65 g; cloth metal: orm.b * 0.8
    s, b = (0.18, 0.5) if cls == 0 else (0.65, 0.35)
    tr = uv_tex("rough", orm, "raw", (s, s, s, 1), (b, b, b, 0))
    tr.CreateOutput("g", Sdf.ValueTypeNames.Float)
    sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).ConnectToSource(tr.ConnectableAPI(), "g")
    if cls == 1:
        tm = uv_tex("metal", orm, "raw", (0.8, 0.8, 0.8, 1))
        tm.CreateOutput("b", Sdf.ValueTypeNames.Float)
        sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).ConnectToSource(tm.ConnectableAPI(), "b")
    else:
        sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
    return mat


# ------------------------------------------------------------------ USD writers
def _layer_meta(stage, end):
    stage.SetMetadata("metersPerUnit", 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    stage.SetTimeCodesPerSecond(STAGE_TCPS)
    stage.SetFramesPerSecond(STAGE_TCPS)
    stage.SetStartTimeCode(0)
    stage.SetEndTimeCode(end)


def sole_points(bank, P):
    """The body's lowest vertices (bind y < 25 % of its height) with their skin, crowd model frame (cached)."""
    if "_soles" not in P:
        _, groups = body_geometry(bank, P["body"])
        g = groups["opaque"]
        lo = g["P"][:, 1] < 0.25 * P["body"]["height"]
        w = g["W"][lo] / np.maximum(g["W"][lo].sum(axis=1, keepdims=True), 1e-8)
        P["_soles"] = (g["P"][lo], g["J"][lo], w)
    return P["_soles"]


def ground_offset(bank, P, clip):
    """Per clip frame the lowest skinned sole point (model units, before the prototype scale) -> {frame: y}.
    The clip's hips height scaled to the body (crowd.js iC) keeps the stance foot 0-7 cm off the floor and varying
    over the cycle (the clips' leg proportions are not the body's); the clip layers lower the root joint by this per
    frame, so the lowest sole point of every sampled frame is on y = 0 (a vertical foot plant)."""
    key = ("_ground", clip["name"])
    if key in P:
        return P[key]
    V, J, W = sole_points(bank, P)
    S, B = P["skel"], P["body"]
    nb = S["nb"]
    ibm = np.asarray(B["ibm"], np.float64).reshape(nb, 4, 4).transpose(0, 2, 1)
    Vh = np.c_[V, np.ones(len(V))]
    lows = {}
    for k in clip_frames(clip)[:-1]:
        q, t = bank.locals_at(P, clip, k)
        L = np.zeros((nb, 4, 4))
        L[:, :3, :3] = quat_mat(q)
        L[:, :3, 3] = t
        L[:, 3, 3] = 1.0
        G = np.zeros_like(L)
        for b, p in enumerate(S["parents"]):
            G[b] = L[b] if p < 0 else G[p] @ L[b]
        M = G @ ibm
        y = sum(W[:, i] * np.einsum("nj,nj->n", M[J[:, i], 1, :], Vh) for i in range(4))
        lows[k] = float(y.min())
    lows[clip["frames"]] = lows[0]
    P[key] = lows
    return lows


def _anim_arrays(bank, P, clip, frame, ground=0.0):
    q, t = bank.locals_at(P, clip, frame)
    q, t = oriented_root(q, t, P["skel"]["parents"])
    for b, p in enumerate(P["skel"]["parents"]):
        if p < 0:
            t[b, 1] -= ground
    q = np.round(q, 5).astype(np.float32)
    t = np.round(t, 4).astype(np.float32)
    return Vt.Vec3fArray.FromNumpy(t), Vt.QuatfArray.FromNumpy(np.ascontiguousarray(q))


def clip_frames(clip):
    F = clip["frames"]
    step = IDLE_STEP if clip["kind"] == "idle" else 1
    return list(range(0, F, step)) + [F]


def write_clip(bank, P, clip, path):
    """One loop of the clip as a SkelAnimation at /Anim; frame k at time code k (k = F repeats frame 0)."""
    stage = Usd.Stage.CreateNew(path)
    frames = clip_frames(clip)
    _layer_meta(stage, frames[-1])
    ground = ground_offset(bank, P, clip)
    g = np.array(list(ground.values()))
    stage.GetRootLayer().customLayerData = {"clip": clip["name"], "frames": clip["frames"], "fps": clip["fps"],
                                            "variant": P["variant"]["name"], "body": P["body"]["name"],
                                            "soleLowMin": float(g.min()), "soleLowMax": float(g.max()),
                                            "source": "tools/usd/peds_to_usd.py (client/public/models/peds24)"}
    an = UsdSkel.Animation.Define(stage, "/Anim")
    stage.SetDefaultPrim(an.GetPrim())
    tr, ro = an.CreateTranslationsAttr(), an.CreateRotationsAttr()
    for k in frames:
        t, q = _anim_arrays(bank, P, clip, k % clip["frames"], ground[k])
        tr.Set(t, k)
        ro.Set(q, k)
    stage.GetRootLayer().Save()
    return float(g.min()), float(g.max())


def write_clip_manifest(path):
    layer = Sdf.Layer.CreateNew(path)
    prim = Sdf.PrimSpec(layer, "Anim", Sdf.SpecifierOver)
    Sdf.AttributeSpec(prim, "translations", Sdf.ValueTypeNames.Float3Array)
    Sdf.AttributeSpec(prim, "rotations", Sdf.ValueTypeNames.QuatfArray)
    layer.Save()


def write_prototype(bank, P, walk, tex, path, max_tris=MAX_TRIS):
    """SkelRoot /Ped: Skeleton + Anim (one walk loop) + Body / Hair meshes + looks. -> info dict."""
    V, B, S = P["variant"], P["body"], P["skel"]
    sname = B["set"]
    lod, groups = body_geometry(bank, B, max_tris)
    stage = Usd.Stage.CreateNew(path)
    walk_frames = list(range(walk["frames"] + 1))
    end = walk["frames"] * STAGE_TCPS / walk["fps"]
    _layer_meta(stage, end)
    root = UsdSkel.Root.Define(stage, "/Ped")
    stage.SetDefaultPrim(root.GetPrim())
    Usd.ModelAPI(root.GetPrim()).SetKind("component")
    k = P["scale"]
    UsdGeom.Xformable(root).AddScaleOp().Set(Gf.Vec3f(k, k, k))
    # skeleton
    paths = joint_paths(S)
    nb = S["nb"]
    ibm = np.asarray(B["ibm"], np.float64).reshape(nb, 4, 4).transpose(0, 2, 1)
    bind = R_FWD[None] @ np.linalg.inv(ibm)
    refT = np.asarray(B["refT"], np.float64).reshape(nb, 3)
    refR = np.asarray(B["refR"], np.float64).reshape(nb, 4)
    rq, rt = oriented_root(refR, refT, S["parents"])
    rest = np.zeros((nb, 4, 4))
    rest[:, :3, :3] = quat_mat(rq)
    rest[:, :3, 3] = rt
    rest[:, 3, 3] = 1.0
    sk = UsdSkel.Skeleton.Define(stage, "/Ped/Skel")
    sk.CreateJointsAttr(Vt.TokenArray(paths))
    sk.CreateBindTransformsAttr(Vt.Matrix4dArray([Gf.Matrix4d(*np.round(m, 6).T.ravel().tolist()) for m in bind]))
    sk.CreateRestTransformsAttr(Vt.Matrix4dArray([Gf.Matrix4d(*np.round(m, 6).T.ravel().tolist()) for m in rest]))
    an = UsdSkel.Animation.Define(stage, "/Ped/Skel/Anim")
    an.CreateJointsAttr(Vt.TokenArray(paths))
    an.CreateScalesAttr(Vt.Vec3hArray([Gf.Vec3h(1, 1, 1)] * nb))
    tr, ro = an.CreateTranslationsAttr(), an.CreateRotationsAttr()
    ground = ground_offset(bank, P, walk)
    for f in walk_frames:
        t, q = _anim_arrays(bank, P, walk, f % walk["frames"], ground[f % walk["frames"]])
        tc = round(f * STAGE_TCPS / walk["fps"], 4)
        tr.Set(t, tc)
        ro.Set(q, tc)
    UsdSkel.BindingAPI.Apply(sk.GetPrim()).CreateAnimationSourceRel().SetTargets([an.GetPath()])
    # meshes
    UsdGeom.Scope.Define(stage, "/Ped/Looks")
    looks, info_tris, bmin, bmax = {}, {}, np.full(3, 1e9), np.full(3, -1e9)
    for kind, g in (("opaque", groups.get("opaque")), ("hair", groups.get("hair"))):
        if g is None or not len(g["I"]):
            continue
        name = "Body" if kind == "opaque" else "Hair"
        mpath = f"/Ped/{name}"
        mesh = UsdGeom.Mesh.Define(stage, mpath)
        Pw = g["P"] @ R_FWD[:3, :3].T
        Nw = g["N"] @ R_FWD[:3, :3].T
        bmin, bmax = np.minimum(bmin, Pw.min(0)), np.maximum(bmax, Pw.max(0))
        mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(np.round(Pw, 4).astype(np.float32)))
        mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.round(Nw, 3).astype(np.float32)))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.full(len(g["I"]), 3, np.int32)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(g["I"].reshape(-1).astype(np.int32)))
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        mesh.CreateDoubleSidedAttr(kind == "hair")
        pad = 0.45
        mesh.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(*(Pw.min(0) - pad).tolist()), Gf.Vec3f(*(Pw.max(0) + pad).tolist())]))
        uv = g["UV"].copy()
        uv[:, 0] -= np.floor(uv[:, 0])        # the UDIM tile is the face's layer (+ tile)
        uv[:, 1] = 1.0 - uv[:, 1]             # glTF rows top-down; USD st origin bottom-left
        UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.vertex).Set(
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
        lay, cls = face_layers(g, V, kind)
        if kind == "hair":
            cls = np.full_like(cls, 3)
        combos = sorted({(int(a), int(c)) for a, c in zip(lay, cls)})
        for L, c in combos:
            key = (L, kind, c)
            if key not in looks:
                looks[key] = look(stage, f"/Ped/Looks/{'hair' if kind == 'hair' else 'mat'}_L{L:03d}_c{c}", tex, sname, L, kind, c)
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
        info_tris[kind] = int(len(g["I"]))
    tris = sum(info_tris.values())
    root.GetPrim().SetCustomData({
        "nyc:variant": V["name"], "nyc:variantIndex": int(P["vi"]), "nyc:body": B["name"], "nyc:set": sname,
        "nyc:lod": lod, "nyc:triangles": tris, "nyc:scale": float(k), "nyc:height": float(P["height"]),
        "nyc:style": int(P["style"]), "nyc:walkClip": walk["name"]})
    stage.GetRootLayer().customLayerData = {
        "source": "tools/usd/peds_to_usd.py (client/public/models/peds24, sim/crowd.js rules)",
        "frame": "Y-up metres, front +X, feet on y=0 at the crowd's instance origin; xformOp:scale = crowd.js height scale",
        "license": ("CARLA 0.10.0 walkers (CC-BY 4.0; contains Epic Games MetaHuman components)" if sname == "peds24"
                    else "Microsoft Rocketbox avatars (MIT)")}
    stage.GetRootLayer().Save()
    return {"file": os.path.basename(path), "lod": lod, "triangles": tris, "tris": info_tris,
            "simplify_error": {k: g["simplify_error"] for k, g in groups.items() if "simplify_error" in g},
            "looks": len(looks), "bind_min": bmin.tolist(), "bind_max": bmax.tolist(),
            "layer_bytes": os.path.getsize(path)}


# ------------------------------------------------------------------ per actor gait
def walking_states(speed):
    """Walk / stand per tick from the recorded speed, with hysteresis (WALK_ON / WALK_OFF held DWELL ticks)."""
    st = np.zeros(len(speed), bool)
    cur, run = bool(speed[0] > WALK_ON), 0
    for t, v in enumerate(speed):
        flip = (v < WALK_OFF) if cur else (v > WALK_ON)
        run = run + 1 if flip else 0
        if run >= DWELL:                      # the change began DWELL - 1 ticks ago
            cur, run = not cur, 0
            st[t - DWELL + 1:t] = cur
        st[t] = cur
    return st


def plan_actor(bank, P, speed, actor_id, dt):
    """-> walk clip, idle clip, clipActive [(t, 0 walk | 1 idle)], clipTimes [(t, clip frame)] for one walker."""
    states = walking_states(speed)
    moving = speed[states]
    vref = float(np.median(moving)) if len(moving) else SPAWN_SPEED
    walk = bank.clip_for(P, True, vref)
    idle = bank.clip_for(P, False, 0.0)
    clips = (walk, idle)
    active, times = [], []
    seed_w = hash_js(actor_id, 41)
    tau, cur = None, None
    T = len(speed)
    for t in range(T):
        s = 0 if states[t] else 1
        c = clips[s]
        F = c["frames"]
        if s != cur:
            start = seed_w * F if s == 0 else ((P["seed32"] * 97.1 + hash_js(actor_id, 43)) % 1.0) * F
            if s == 0 and cur is not None:
                start = 0.0                      # crowd.js: a walk resumes at its first frame
            active.append((float(t), s))
            tau, cur = start, s
            # the previous step already ended at (t, old clip time): this entry is the jump to the new clip
            if len(times) >= 2 and times[-1][0] == t and times[-2][0] == t:
                times[-1] = (float(t), float(tau))
            else:
                times.append((float(t), float(tau)))
        if t == T - 1:
            if times[-1][0] != t:
                times.append((float(t), float(tau)))
            break
        rate = bank.rate(P, c, float(speed[t])) if s == 0 else 1.0
        nxt = tau + dt * c["fps"] * rate
        if nxt >= F:                              # loop wrap inside (t, t + 1]: jump discontinuity F -> 0
            tw = round(t + (F - tau) / (nxt - tau), 5)
            nxt -= F
            times.append((tw, float(F)))
            times.append((tw, 0.0))
            if tw < t + 1:
                times.append((float(t + 1), float(nxt)))
        else:
            times.append((float(t + 1), float(nxt)))
        tau = nxt
    times = simplify_times(times)
    return {"walk": walk, "idle": idle, "active": active, "times": times, "states": states, "vref": vref}


def simplify_times(times, tol=0.02):
    """Drop clipTimes entries that the linear interpolation of their neighbours reproduces (jumps kept)."""
    out = [times[0]]
    for i in range(1, len(times) - 1):
        (t0, c0), (t1, c1), (t2, c2) = out[-1], times[i], times[i + 1]
        if t1 == t0 or t1 == t2 or t2 == t0:
            out.append(times[i])
            continue
        pred = c0 + (c2 - c0) * (t1 - t0) / (t2 - t0)
        if abs(pred - c1) > tol:
            out.append(times[i])
    out.append(times[-1])
    return [(round(a, 5), round(b, 4)) for a, b in out]


def author_actor(stage, actor_path, info, plan):
    """Body = reference to the variant prototype; its Anim gets value clips (walk, idle) from the gait plan."""
    body = stage.DefinePrim(f"{actor_path}/Body")
    body.GetReferences().AddReference(info["proto_rel"])
    anim = stage.OverridePrim(f"{actor_path}/Body/Skel/Anim")
    clips = Usd.ClipsAPI(anim)
    clips.SetClipAssetPaths(Sdf.AssetPathArray([info["clip_rel"][plan["walk"]["name"]], info["clip_rel"][plan["idle"]["name"]]]))
    clips.SetClipPrimPath("/Anim")
    clips.SetClipManifestAssetPath(Sdf.AssetPath(info["manifest_rel"]))
    clips.SetClipActive(Vt.Vec2dArray([Gf.Vec2d(t, i) for t, i in plan["active"]]))
    clips.SetClipTimes(Vt.Vec2dArray([Gf.Vec2d(t, c) for t, c in plan["times"]]))
    return body


# ------------------------------------------------------------------ build
def summary(bank):
    m = bank.manifest
    log(f"bank       : {PEDS24}")
    log(f"  peds24   : {len(m['bodies'])} bodies, {len(m['variants'])} variants; arrays "
        + ", ".join(f"{k} {a['size']}x{a['size']} x{a['layers']}" for k, a in m["arrays"].items()))
    if bank.rb27:
        r = bank.rb27
        log(f"  rb27     : {len(r['bodies'])} bodies, {len(r['variants'])} variants; arrays "
            + ", ".join(f"{k} {a['size']}x{a['size']} x{a['layers']}" for k, a in r["arrays"].items()))
    log(f"  total    : {len(bank.bodies)} bodies, {len(bank.variants)} walker blueprints "
        f"(walker.pedestrian.0000..{len(bank.variants) - 1:04d}), pool {len(bank.pool)}")
    for k, S in bank.skel.items():
        log(f"  skeleton {k}: {S['nb']} bones, {len(S['bodies'])} bodies, refHips {S['refHips']:.3f} m, "
            f"{len(S['clips'])} clips, {S['data'].shape[0]} rows")
        for c in S["clips"]:
            log(f"    {c['name']:24s} {c['kind']:5s} {c['age']:5s} {c['frames']:4d} frames @ {c['fps']:.2f} fps "
                f"({c['frames'] / c['fps']:5.2f} s)  natural speed {c['speed']:.3f} m/s  hipsH {c['hipsH']:.3f}")


def prepare(rec, out_dir=OUT, force=False, verbose=True):
    """Build (or reuse) the prototypes and gait clips the recording's walkers need.
    -> {'bank', 'protos': {vi: info}, 'actors': {actor index: (vi, plan)}, 'stats'}."""
    t0 = time.time()
    bank = Bank()
    os.makedirs(os.path.join(out_dir, "anim"), exist_ok=True)
    man_path = os.path.join(out_dir, "peds.json")
    old = json.load(open(man_path)) if os.path.exists(man_path) and not force else {}
    if old.get("build") != BUILD:
        old = {}
    kind = np.array([str(k) for k in rec["kind"]])
    walkers = [i for i in range(len(kind)) if kind[i] != "vehicle"]
    dt = float(rec["dt"]) if "dt" in rec else 0.05
    tex = Textures(bank, out_dir)
    clip_manifest = os.path.join(out_dir, "anim", "manifest.usda")
    if not os.path.exists(clip_manifest):
        write_clip_manifest(clip_manifest)
    protos, actors, need_clips = {}, {}, {}
    for i in walkers:
        vi = Bank.variant_of(rec["blueprint"][i])
        if vi not in protos:
            protos[vi] = {"profile": bank.profile(vi)}
        P = protos[vi]["profile"]
        plan = plan_actor(bank, P, np.asarray(rec["speed"][:, i], np.float64), int(rec["ids"][i]), dt)
        actors[i] = (vi, plan)
        for c in (plan["walk"], plan["idle"]):
            need_clips[(vi, c["name"])] = c
    entries = dict(old.get("variants", {}))
    for vi in sorted(protos):
        P = protos[vi]["profile"]
        V = P["variant"]
        name = V["name"]
        walk_default = bank.clip_for(P, True, SPAWN_SPEED)
        e = entries.get(name)
        ppath = os.path.join(out_dir, f"{name}.usda")
        if e is None or not os.path.exists(ppath):
            t1 = time.time()
            e = write_prototype(bank, P, walk_default, tex, ppath)
            e["clips"] = {}
            e["secs"] = round(time.time() - t1, 1)
            if verbose:
                log(f"  prototype {name:28s} {e['lod']} {e['triangles']:6d} tris, {e['looks']:2d} looks, "
                    f"{e['layer_bytes'] / 1e6:5.2f} MB ({e['secs']} s)")
        entries[name] = e
        protos[vi]["entry"] = e
    for (vi, cname), c in sorted(need_clips.items()):
        P = protos[vi]["profile"]
        e = protos[vi]["entry"]
        fn = f"{P['variant']['name']}__{cname}.usda"
        cpath = os.path.join(out_dir, "anim", fn)
        if cname not in e["clips"] or not os.path.exists(cpath):
            g = write_clip(bank, P, c, cpath)
            e["clips"][cname] = {"file": "anim/" + fn, "bytes": os.path.getsize(cpath), "frames": c["frames"],
                                 "fps": c["fps"], "kind": c["kind"], "sole_low": [round(v, 4) for v in g]}
    # texture accounting from what the prototypes reference
    tex_files = sorted({os.path.relpath(os.path.join(dp, f), out_dir)
                        for dp, _, fs in os.walk(os.path.join(out_dir, "textures")) for f in fs})
    tex_bytes = sum(os.path.getsize(os.path.join(out_dir, f)) for f in tex_files)
    out = {"build": BUILD, "variants": entries, "texture_files": len(tex_files), "texture_bytes": tex_bytes,
           "source": "tools/usd/peds_to_usd.py"}
    json.dump(out, open(man_path, "w"), indent=1)
    for vi, p in protos.items():
        e = p["entry"]
        p["info"] = {"proto_rel": f"../models/peds/{e['file']}",
                     "clip_rel": {k: f"../models/peds/{v['file']}" for k, v in e["clips"].items()},
                     "manifest_rel": "../models/peds/anim/manifest.usda"}
    return {"bank": bank, "protos": protos, "actors": actors, "manifest": out, "secs": time.time() - t0}


# ------------------------------------------------------------------ checks + preview
def skinned_points(stage, skel_root_path, time_code):
    """World-space skinned points of every skinned mesh under a SkelRoot at one time (UsdSkel's own skinning)."""
    cache = UsdSkel.Cache()
    root = UsdSkel.Root(stage.GetPrimAtPath(skel_root_path))
    cache.Populate(root, Usd.TraverseInstanceProxies())
    out = []
    xfc = UsdGeom.XformCache(time_code)
    for binding in cache.ComputeSkelBindings(root, Usd.TraverseInstanceProxies()):
        sq = cache.GetSkelQuery(binding.GetSkeleton())
        xf = sq.ComputeSkinningTransforms(time_code)
        for target in binding.GetSkinningTargets():
            prim = target.GetPrim()
            pts = UsdGeom.Mesh(prim).GetPointsAttr().Get(time_code)
            pts = Vt.Vec3fArray(pts)
            target.ComputeSkinnedPoints(xf, pts, time_code)
            # skinned points are in skeleton space; to world through the skeleton's local-to-world
            M = np.array(xfc.GetLocalToWorldTransform(binding.GetSkeleton().GetPrim()), np.float64)
            p = np.array(pts, np.float64)
            out.append((prim.GetName(), p @ M[:3, :3] + M[3, :3]))
    return out


def joint_world(stage, skel_path, time_code):
    sk = UsdSkel.Skeleton(stage.GetPrimAtPath(skel_path))
    cache = UsdSkel.Cache()
    sq = cache.GetSkelQuery(sk)
    xfc = UsdGeom.XformCache(time_code)
    M = np.array(xfc.GetLocalToWorldTransform(sk.GetPrim()), np.float64)
    J = np.array([np.array(m, np.float64) for m in sq.ComputeJointSkelTransforms(time_code)])
    return [str(j) for j in sq.GetJointOrder()], np.einsum("nij,jk->nik", J, M)


def report(usd_path, rec, peds, contact_actors=8, contact_frames=24):
    """Mapping, sizes and the animation / contact / heading / height checks on the composed sim stage."""
    stage = Usd.Stage.Open(usd_path)
    protos, actors, man = peds["protos"], peds["actors"], peds["manifest"]
    ids = [int(v) for v in rec["ids"]]
    pos, yaw, speed = rec["pos"], rec["yaw"], rec["speed"]
    T = pos.shape[0]
    count = {}
    for i, (vi, _) in actors.items():
        count[vi] = count.get(vi, 0) + 1
    log("pedestrians: walker.pedestrian.NNNN -> crowd variant NNNN of [peds24 manifest.variants, rb27 variants] "
        "(core/api/session.mjs crowdVariants); skin seed = (pool.indexOf(NNNN) + 0.5) / pool.length (bridge.js spawnWalker)")
    tris, lbytes, cbytes = [], 0, 0
    for vi in sorted(protos):
        P, e = protos[vi]["profile"], protos[vi]["entry"]
        tris.append(e["triangles"])
        lbytes += e["layer_bytes"]
        cbytes += sum(c["bytes"] for c in e["clips"].values())
        log(f"  {vi:04d} {P['variant']['name']:28s} body {P['body']['name']:28s} {P['body']['set']:6s} "
            f"{P['variant'].get('gender') or '-'}/{P['age']:5s} style {STYLES[P['style']][0][0]:22s} "
            f"scale {P['scale']:.3f} height {P['height']:.3f} m  {e['lod']} {e['triangles']:5d} tris "
            f"({e['tris'].get('opaque', 0)} + hair {e['tris'].get('hair', 0)}) {e['looks']:2d} looks "
            f"{e['layer_bytes'] / 1e6:4.2f} MB  walkers {count[vi]}  clips {','.join(sorted(e['clips']))}")
    log(f"  {len(protos)} prototypes: triangles {min(tris)}..{max(tris)} (sum {sum(tris)}), layers "
        f"{lbytes / 1e6:.1f} MB; gait clips {sum(len(p['entry']['clips']) for p in protos.values())} files "
        f"{cbytes / 1e6:.1f} MB; textures {man['texture_files']} files {man['texture_bytes'] / 1e6:.1f} MB; sim.usda "
        f"{os.path.getsize(usd_path) / 1e6:.1f} MB")
    walk_ticks = sum(int(p["states"].sum()) for _, p in actors.values())
    clip_use = {}
    for _, p in actors.values():
        clip_use[p["walk"]["name"]] = clip_use.get(p["walk"]["name"], 0) + 1
    log(f"  gait: {walk_ticks} walking / {len(actors) * T - walk_ticks} standing walker-ticks; walk clips "
        + ", ".join(f"{k} x{v}" for k, v in sorted(clip_use.items())))

    # --- phase: the same ticks on the two walkers of one walk clip whose start frames lie furthest apart
    by_clip = {}
    for i, (vi, p) in actors.items():
        if p["states"][:12].all():
            by_clip.setdefault(p["walk"]["name"], []).append(i)
    best, pair = -1.0, None
    for name, lst in by_clip.items():
        F = actors[lst[0]][1]["walk"]["frames"]
        for a in lst:
            for b in lst:
                d = abs(actors[a][1]["times"][0][1] - actors[b][1]["times"][0][1]) % F
                d = min(d, F - d)
                if a != b and d > best:
                    best, pair = d, [a, b]
    log("animation  : UsdSkel; value clips on each walker's SkelAnimation (clipTimes = integrated playback rate)")
    for i in pair:
        aid = ids[i]
        apath = f"/Sim/Pedestrians/P{aid}/Body"
        an = UsdSkel.Animation(stage.GetPrimAtPath(apath + "/Skel/Anim"))
        times = [tuple(v) for v in Usd.ClipsAPI(an.GetPrim()).GetClipTimes()]
        names, _ = joint_world(stage, apath + "/Skel", 0)
        jl = next(k for k, n in enumerate(names) if n.endswith("crl_foot__L"))
        vi, p = actors[i]
        log(f"  P{aid} {protos[vi]['profile']['variant']['name']} walk {p['walk']['name']} speed {speed[0, i]:.2f} m/s "
            f"rate {Bank.rate(protos[vi]['profile'], p['walk'], float(speed[0, i])):.2f}: tick, clip frame, left foot "
            f"joint height over the ground, its local rotation (w, x, y, z)")
        for t in range(10):
            _, J = joint_world(stage, apath + "/Skel", t)
            q = an.GetRotationsAttr().Get(t)[jl]
            im = q.GetImaginary()
            log(f"     t{t}: frame {_clip_time(times, t):6.2f}  footL {J[jl][3, 1] - pos[t, i, 1]:+.3f} m  "
                f"q ({q.GetReal():+.3f}, {im[0]:+.3f}, {im[1]:+.3f}, {im[2]:+.3f})")

    # --- foot contact: min y of the skinned meshes relative to the walker's ground point
    order = sorted(actors, key=lambda i: -int((~actors[i][1]["states"]).sum()))
    pick = list(dict.fromkeys(order[:3] + list(actors)[:contact_actors]))[:contact_actors]
    frames = np.linspace(0, T - 1, contact_frames).astype(int)
    lows_all = []
    log(f"foot contact: min y of the skinned Body + Hair minus the recorded ground y, {len(frames)} ticks each")
    fmt = lambda a: f"{a.min():+.3f}..{a.max():+.3f}" if len(a) else "-"
    for i in pick:
        lows = []
        for t in frames:
            pts = np.concatenate([m[1] for m in skinned_points(stage, f"/Sim/Pedestrians/P{ids[i]}/Body", float(t))])
            lows.append(pts[:, 1].min() - pos[t, i, 1])
        lows = np.array(lows)
        lows_all.append(lows)
        st = actors[i][1]["states"][frames]
        log(f"  P{ids[i]}: walking {fmt(lows[st])} m ({int(st.sum())} ticks), standing {fmt(lows[~st])} m "
            f"({int((~st).sum())} ticks)")
    la = np.concatenate(lows_all)
    log(f"  all: {la.min():+.3f}..{la.max():+.3f} m, mean {la.mean():+.4f} m, within +-5 cm: {bool(np.all(np.abs(la) <= 0.05))}")

    # --- heading: prototype +X turned by rotateY, and the feet (toe - foot joints), against the motion vector
    log("heading    : model front (+X through the composed transforms) and the toes' bearing vs the motion vector "
        "(walkers > 0.8 m/s, central difference)")
    rows = []
    wrap = lambda a: (a + 180.0) % 360.0 - 180.0
    for i in actors:
        cand = [t for t in range(10, T - 10) if speed[t, i] > 0.8]
        if not cand:
            continue
        t = cand[len(cand) // 2]
        d = pos[t + 1, i] - pos[t - 1, i]
        if math.hypot(d[0], d[2]) < 1e-4:
            continue
        bearing = math.degrees(math.atan2(-d[2], d[0]))
        apath = f"/Sim/Pedestrians/P{ids[i]}/Body"
        names, _ = joint_world(stage, apath + "/Skel", t)
        idx = {n.rsplit("/", 1)[-1]: k for k, n in enumerate(names)}
        fwd = np.zeros(3)
        for tt in range(t - 4, t + 5):        # a third of a stride, both feet
            _, J = joint_world(stage, apath + "/Skel", tt)
            for s in "LR":
                fwd += J[idx[f"crl_toe__{s}"]][3, :3] - J[idx[f"crl_foot__{s}"]][3, :3]
        toes = math.degrees(math.atan2(-fwd[2], fwd[0]))
        Mw = np.array(UsdGeom.XformCache(t).GetLocalToWorldTransform(stage.GetPrimAtPath(apath)))
        front = math.degrees(math.atan2(-Mw[0, 2], Mw[0, 0]))     # the prototype's +X row (row-vector matrices)
        rows.append((ids[i], t, float(speed[t, i]), float(yaw[t, i]), bearing, front, toes,
                     wrap(front - bearing), wrap(toes - bearing)))
    for r in rows[:8]:
        log(f"  P{r[0]} tick {r[1]:4d} speed {r[2]:.2f}  yaw {r[3]:8.2f}  motion {r[4]:8.2f}  front(+X) {r[5]:8.2f} "
            f"(err {r[7]:+6.2f})  toes {r[6]:8.2f} (err {r[8]:+6.2f}) deg")
    if rows:
        ef, et = np.abs([r[7] for r in rows]), np.abs([r[8] for r in rows])
        log(f"  {len(rows)} walkers: front err mean {ef.mean():.2f} max {ef.max():.2f} deg; toes err mean {et.mean():.2f} "
            f"max {et.max():.2f} deg")

    # --- height: the posed prototype's top vs the recorded bounding box
    rec_h = {}
    for i, (vi, _) in actors.items():
        rec_h.setdefault(vi, float(rec["size"][i][2]))
    log("height     : prototype skinned height (its walk loop, frame 0, standalone layer) vs recorded bbox height")
    for vi in sorted(protos):
        e, P = protos[vi]["entry"], protos[vi]["profile"]
        ps = Usd.Stage.Open(os.path.join(OUT, e["file"]))
        pts = np.concatenate([m[1] for m in skinned_points(ps, "/Ped", 0.0)])
        h = float(pts[:, 1].max())
        log(f"  {P['variant']['name']:28s} skinned top {h:.3f} m, sole {pts[:, 1].min():+.3f} (crowd target "
            f"{P['height']:.3f})  recorded bbox {rec_h[vi]:.2f} m  ratio {h / rec_h[vi]:.3f}")


def _clip_time(times, t):
    """The clip time USD resolves at stage time t (the later entry wins at a jump)."""
    for k in range(len(times) - 1, -1, -1):
        if times[k][0] <= t:
            if k + 1 < len(times) and times[k + 1][0] > times[k][0]:
                (t0, c0), (t1, c1) = times[k], times[k + 1]
                return c0 + (c1 - c0) * (t - t0) / (t1 - t0)
            return times[k][1]
    return times[0][1]


def render_preview(proto_path, png_path, time_code=None):
    """Numpy z-buffer rasterizer: front view (camera on +X looking -X) and side view of the posed prototype,
    per-pixel texture lookup (nearest), flat Lambert shading per face, hair alpha-tested at 0.35."""
    stage = Usd.Stage.Open(proto_path)
    if time_code is None:
        time_code = stage.GetStartTimeCode()
    meshes = skinned_points(stage, "/Ped", time_code)
    items = []
    for name, Pw in meshes:
        mesh = UsdGeom.Mesh(stage.GetPrimAtPath(f"/Ped/{name}"))
        I = np.array(mesh.GetFaceVertexIndicesAttr().Get(), np.int64).reshape(-1, 3)
        st = np.array(UsdGeom.PrimvarsAPI(mesh).GetPrimvar("st").Get(), np.float64)
        face_mat = np.full(len(I), -1, np.int64)
        files = []

        def tex_of(mat_prim):
            sh = UsdShade.Material(mat_prim).ComputeSurfaceSource()[0]
            inp = sh.GetInput("diffuseColor")
            src = inp.GetConnectedSources()[0][0].source
            f = UsdShade.Shader(src.GetPrim()).GetInput("file").Get().path
            return os.path.join(os.path.dirname(proto_path), f)
        subsets = UsdGeom.Subset.GetGeomSubsets(mesh, "face", "materialBind")
        if subsets:
            for ss in subsets:
                m = UsdShade.MaterialBindingAPI(ss.GetPrim()).ComputeBoundMaterial()[0]
                files.append(tex_of(m.GetPrim()))
                face_mat[np.array(ss.GetIndicesAttr().Get(), np.int64)] = len(files) - 1
        else:
            m = UsdShade.MaterialBindingAPI(mesh.GetPrim()).ComputeBoundMaterial()[0]
            files.append(tex_of(m.GetPrim()))
            face_mat[:] = 0
        imgs = [np.asarray(Image.open(f).convert("RGBA"), np.float32) / 255.0 for f in files]
        items.append((name, Pw, I, st, face_mat, imgs))
    H, Wd = 900, 1000
    canvas = np.ones((H, Wd, 3), np.float32) * np.array([0.86, 0.88, 0.9], np.float32)
    allp = np.concatenate([it[1] for it in items])
    top, bot = allp[:, 1].max(), allp[:, 1].min()
    scale = (H * 0.9) / (top - bot)
    light = np.array([0.55, 0.65, 0.52])
    light /= np.linalg.norm(light)
    for panel, (ax_u, sign_u, ax_d) in enumerate(((2, -1.0, 0), (0, 1.0, 2))):
        # panel 0: front (camera at +X looking -X: screen right = -Z); panel 1: side (camera at +Z: right = +X)
        zbuf = np.full((H, Wd // 2), -1e9, np.float32)
        img = canvas[:, panel * (Wd // 2):(panel + 1) * (Wd // 2)]
        cu = (allp[:, ax_u].max() + allp[:, ax_u].min()) / 2 * sign_u
        for name, Pw, I, st, face_mat, imgs in items:
            sx = (Pw[:, ax_u] * sign_u - cu) * scale + Wd / 4
            sy = (top - Pw[:, 1]) * scale + H * 0.05
            depth = Pw[:, ax_d]
            v0, v1, v2 = Pw[I[:, 0]], Pw[I[:, 1]], Pw[I[:, 2]]
            fn = np.cross(v1 - v0, v2 - v0)
            fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
            shade = 0.35 + 0.65 * np.abs(fn @ light)
            for f in range(len(I)):
                a, b, c = I[f]
                xs = np.array([sx[a], sx[b], sx[c]]); ys = np.array([sy[a], sy[b], sy[c]])
                x0, x1 = max(int(np.floor(xs.min())), 0), min(int(np.ceil(xs.max())), Wd // 2 - 1)
                y0, y1 = max(int(np.floor(ys.min())), 0), min(int(np.ceil(ys.max())), H - 1)
                if x1 < x0 or y1 < y0:
                    continue
                den = (ys[1] - ys[2]) * (xs[0] - xs[2]) + (xs[2] - xs[1]) * (ys[0] - ys[2])
                if abs(den) < 1e-9:
                    continue
                gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
                w0 = ((ys[1] - ys[2]) * (gx - xs[2]) + (xs[2] - xs[1]) * (gy - ys[2])) / den
                w1 = ((ys[2] - ys[0]) * (gx - xs[2]) + (xs[0] - xs[2]) * (gy - ys[2])) / den
                w2 = 1 - w0 - w1
                inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
                if not inside.any():
                    continue
                z = w0 * depth[a] + w1 * depth[b] + w2 * depth[c]
                zb = zbuf[y0:y1 + 1, x0:x1 + 1]
                ok = inside & (z > zb)
                if not ok.any():
                    continue
                u = w0 * st[a, 0] + w1 * st[b, 0] + w2 * st[c, 0]
                v = w0 * st[a, 1] + w1 * st[b, 1] + w2 * st[c, 1]
                tx = imgs[face_mat[f]] if face_mat[f] >= 0 else None
                if tx is None:
                    col = np.ones(ok.shape + (4,), np.float32) * 0.6
                else:
                    th, tw = tx.shape[:2]
                    px = np.clip((u % 1.0) * tw, 0, tw - 1).astype(np.int64)
                    py = np.clip((1.0 - (v % 1.0)) * th, 0, th - 1).astype(np.int64)
                    col = tx[py, px]
                if name == "Hair":
                    ok &= col[..., 3] >= 0.35
                if not ok.any():
                    continue
                zb[ok] = z[ok]
                img[y0:y1 + 1, x0:x1 + 1][ok] = col[..., :3][ok] * shade[f]
    os.makedirs(os.path.dirname(png_path), exist_ok=True)
    Image.fromarray((np.clip(canvas, 0, 1) * 255).astype(np.uint8)).save(png_path)
    return {"height_m": float(top - bot), "top": float(top), "bottom": float(bot), "triangles": int(sum(len(it[2]) for it in items))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--npz", default=os.path.join(REPO, "out", "usd", "sim", "sim_recording.npz"))
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--force", action="store_true", help="rebuild every prototype and clip")
    ap.add_argument("--preview", default="", help="variant name to render to out/usd/preview/ped_preview.png")
    a = ap.parse_args()
    bank = Bank()
    summary(bank)
    rec = np.load(a.npz, allow_pickle=False)
    res = prepare(rec, a.out, force=a.force)
    log(f"prepared   : {len(res['protos'])} prototypes, {len(res['actors'])} walkers in {res['secs']:.1f} s; "
        f"textures {res['manifest']['texture_files']} files {res['manifest']['texture_bytes'] / 1e6:.1f} MB")
    if a.preview:
        p = os.path.join(a.out, f"{a.preview}.usda")
        r = render_preview(p, os.path.join(REPO, "out", "usd", "preview", "ped_preview.png"))
        log(f"preview    : {p} -> out/usd/preview/ped_preview.png {r}")


if __name__ == "__main__":
    main()
