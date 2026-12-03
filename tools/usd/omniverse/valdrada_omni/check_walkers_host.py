#!/usr/bin/env python3
"""Host-side check of out/usd/walkers/ with usd-core only (no Kit, no GPU).

    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy \
        python tools/usd/omniverse/valdrada_omni/check_walkers_host.py

For every layer: 66-joint skeleton, rest-pose SkelAnimation (no time samples), 4-influence weights that sum to 1 with
in-range joint indices, PNG textures that resolve at <= 1024, triangles under 40 000. Then it writes the walk clip at
phase 0.25 from clips.npz into /Walker/Anim (the same contract a live renderer uses) and skins on the CPU with
UsdSkel.Cache / SkelQuery / SkinningQuery.ComputeSkinnedPoints: max point displacement versus the rest pose (a stride)
and the lowest skinned point (feet on y=0 within 5 cm for a sample of five bodies; all 49 are measured).
Prints one row per body.
"""
import json
import struct
import sys
from pathlib import Path

import numpy as np
from pxr import Sdf, Usd, UsdGeom, UsdSkel, UsdShade, Vt

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
OUT = REPO / "out" / "usd" / "walkers"
CLIPS = OUT / "clips.npz"
MANIFEST = OUT / "manifest.json"
SAMPLE = ["RB_Female_Adult_01", "RB_Male_Adult_01", "RB_Business_Male_05", "RB_Delivery_Male_01",
          "RB_Male_Child_01"]
MAX_TRIS = 40000


def fail(msg):
    print("FAIL " + msg)


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise ValueError("not a PNG")
    return struct.unpack(">II", head[16:24])


def clip_view(z, name):
    names = [str(s) for s in z["clip_names"]]
    i = names.index(name)
    off, n = int(z["clip_offsets"][i]), int(z["clip_frames"][i])
    return {"q": z["rotations"][off:off + n], "t": z["translations"][off:off + n],
            "valid": z["valid"][off:off + n], "frames": n, "hipsH": float(z["clip_hipsH"][i]),
            "speed": float(z["clip_speed"][i]), "off": off, "index": i}


def pose_at(clip, phase):
    """The published reference (out/usd/walkers/README.md): nlerp + lerp, phase 0..1 loops."""
    F = clip["frames"]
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
    return q.astype(np.float32), t.astype(np.float32), i0, i1, a


def skin(stage):
    """Skeleton-space skinned points of every mesh bound under /Walker at time 0, by prim name."""
    cache = UsdSkel.Cache()
    root = UsdSkel.Root(stage.GetPrimAtPath("/Walker"))
    cache.Populate(root, Usd.TraverseInstanceProxies())
    out = {}
    for binding in cache.ComputeSkelBindings(root, Usd.TraverseInstanceProxies()):
        sq = cache.GetSkelQuery(binding.GetSkeleton())
        xf = sq.ComputeSkinningTransforms(0)
        for target in binding.GetSkinningTargets():
            prim = target.GetPrim()
            pts = Vt.Vec3fArray(UsdGeom.Mesh(prim).GetPointsAttr().Get(0))
            target.ComputeSkinnedPoints(xf, pts, 0)
            out[prim.GetName()] = np.array(pts, np.float64)
    return out


def check_layer(entry, z):
    name = entry["body"]
    path = OUT / entry["layer"]
    errors = []
    stage = Usd.Stage.Open(str(path))
    if stage is None:
        return None, [f"{name}: cannot open {path}"]
    if stage.GetMetadata("metersPerUnit") != 1.0:
        errors.append(f"{name}: metersPerUnit != 1")
    if UsdGeom.GetStageUpAxis(stage) != "Y":
        errors.append(f"{name}: up axis != Y")
    if stage.GetDefaultPrim().GetPath().pathString != "/Walker":
        errors.append(f"{name}: default prim is not /Walker")
    root = stage.GetPrimAtPath("/Walker")
    if not root.IsA(UsdSkel.Root):
        errors.append(f"{name}: /Walker is not a SkelRoot")
    skel = stage.GetPrimAtPath("/Walker/Skeleton")
    if not skel or not skel.IsA(UsdSkel.Skeleton):
        return None, errors + [f"{name}: no /Walker/Skeleton"]
    sk = UsdSkel.Skeleton(skel)
    joints = [str(j) for j in sk.GetJointsAttr().Get()]
    restT = sk.GetRestTransformsAttr().Get()
    bindT = sk.GetBindTransformsAttr().Get()
    if len(joints) != 66:
        errors.append(f"{name}: {len(joints)} joints (expected 66)")
    if len(restT or []) != 66 or len(bindT or []) != 66:
        errors.append(f"{name}: restTransforms/bindTransforms not 66")
    anim = stage.GetPrimAtPath("/Walker/Anim")
    if not anim or not anim.IsA(UsdSkel.Animation):
        return None, errors + [f"{name}: no /Walker/Anim"]
    an = UsdSkel.Animation(anim)
    if [str(j) for j in an.GetJointsAttr().Get()] != joints:
        errors.append(f"{name}: Anim joint order differs from Skeleton")
    for attr in (an.GetRotationsAttr(), an.GetTranslationsAttr(), an.GetScalesAttr()):
        if attr.GetNumTimeSamples() != 0:
            errors.append(f"{name}: {attr.GetName()} has time samples (must be authored once)")
        if attr.Get() is None:
            errors.append(f"{name}: {attr.GetName()} has no default value")
    src = UsdSkel.BindingAPI(skel).GetAnimationSourceRel().GetTargets()
    if [str(t) for t in src] != ["/Walker/Anim"]:
        errors.append(f"{name}: skeleton animationSource is not /Walker/Anim")
    rot = np.array(an.GetRotationsAttr().Get(), np.float64)
    trans = np.array(an.GetTranslationsAttr().Get(), np.float64)
    if rot.shape != (66, 4) or trans.shape != (66, 3):
        errors.append(f"{name}: Anim arrays are {rot.shape}/{trans.shape}")

    tris = 0
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        counts = np.array(mesh.GetFaceVertexCountsAttr().Get(), np.int64)
        if not (counts == 3).all():
            errors.append(f"{name}/{prim.GetName()}: non-triangle faces")
        tris += int(counts.sum() // 3)
        bapi = UsdSkel.BindingAPI(prim)
        if not [str(t) for t in bapi.GetSkeletonRel().GetTargets()] == ["/Walker/Skeleton"]:
            errors.append(f"{name}/{prim.GetName()}: skeleton rel is not /Walker/Skeleton")
        pv = UsdGeom.PrimvarsAPI(prim)
        ji = pv.GetPrimvar("skel:jointIndices")
        jw = pv.GetPrimvar("skel:jointWeights")
        if not ji or not jw:
            errors.append(f"{name}/{prim.GetName()}: missing skel joint primvars")
            continue
        if ji.GetElementSize() != 4 or jw.GetElementSize() != 4:
            errors.append(f"{name}/{prim.GetName()}: elementSize != 4")
        npv = len(mesh.GetPointsAttr().Get())
        J = np.array(ji.Get(), np.int64)
        W = np.array(jw.Get(), np.float64)
        if len(J) != npv * 4 or len(W) != npv * 4:
            errors.append(f"{name}/{prim.GetName()}: primvar lengths != points*4")
            continue
        if J.min() < 0 or J.max() >= 66:
            errors.append(f"{name}/{prim.GetName()}: joint index out of range {J.min()}..{J.max()}")
        W = W.reshape(-1, 4)
        if not np.isfinite(W).all() or W.min() < 0:
            errors.append(f"{name}/{prim.GetName()}: bad weights")
        s = W.sum(axis=1)
        if np.abs(s - 1.0).max() > 1e-3:
            errors.append(f"{name}/{prim.GetName()}: weights sum to {s.min():.4f}..{s.max():.4f}")
    if tris >= MAX_TRIS:
        errors.append(f"{name}: {tris} triangles (budget {MAX_TRIS})")

    # textures resolve, are PNG <= 1024
    tex, tex_bytes = set(), 0
    for prim in stage.Traverse():
        sh = UsdShade.Shader(prim)
        if not sh or sh.GetIdAttr().Get() != "UsdUVTexture":
            continue
        inp = sh.GetInput("file")
        if not inp or not inp.Get():
            continue
        ap = inp.Get()
        p = Path(ap.path)
        if not p.is_absolute():
            p = path.parent / p
        p = p.resolve()
        if p.as_posix() in tex:
            continue
        if not p.is_file():
            errors.append(f"{name}: texture missing {p}")
            continue
        try:
            w, h = png_size(p)
        except Exception as exc:
            errors.append(f"{name}: {p}: {exc}")
            continue
        if max(w, h) > 1024:
            errors.append(f"{name}: {p.name} is {w}x{h}")
        tex.add(p.as_posix())
        tex_bytes += p.stat().st_size

    rest = skin(stage)
    if not rest:
        return None, errors + [f"{name}: no skinned mesh"]
    rest_min = min(p[:, 1].min() for p in rest.values())

    # drive the shared neutral walk clip at phase 0.25 exactly as the README says (the manifest's style walkClip is
    # what a live renderer uses per walker; the phone and pockets styles move a hand far more than a foot)
    clip = clip_view(z, "s_neutral_walk")
    q, tclip, i0, i1, a = pose_at(clip, 0.25)
    bi = int(np.where(z["body_names"] == name)[0][0])
    g = float(z["ground"][bi, clip["off"] + i0] * (1 - a) + z["ground"][bi, clip["off"] + i1] * a)
    hips, rootj = int(z["hips_joint"]), int(z["root_joint"])
    tr = trans.copy()
    tr[hips] = tclip[hips].astype(np.float64) * (entry["hipsH"] / clip["hipsH"])
    tr[rootj] = (0.0, -g, 0.0)
    ok = clip["valid"][i0] > 0
    rot_w = np.where(ok[:, None], q, rot).astype(np.float32)
    an.GetRotationsAttr().Set(Vt.QuatfArray.FromNumpy(rot_w))
    an.GetTranslationsAttr().Set(Vt.Vec3fArray.FromNumpy(tr.astype(np.float32)))
    posed = skin(stage)
    if not posed:
        return None, errors + [f"{name}: no skinned mesh after driving"]
    d = max(float(np.linalg.norm(posed[k] - rest[k], axis=1).max()) for k in rest)
    low = min(p[:, 1].min() for p in posed.values())
    if not (0.20 <= d <= 0.50):
        errors.append(f"{name}: max displacement {d:.3f} m outside the 0.2..0.5 m stride range")
    if abs(low) > 0.05:
        errors.append(f"{name}: lowest skinned point {low:+.4f} m at phase 0.25 (5 cm budget)")
    return {"body": name, "bp": f"walker.pedestrian.{entry['variantIndex']:04d}", "tris": tris,
            "bytes": path.stat().st_size, "textures": len(tex), "tex_bytes": tex_bytes,
            "rest_y": rest_min, "low": low, "disp": d}, errors


def main():
    if not CLIPS.exists() or not MANIFEST.exists():
        print(f"missing {CLIPS} or {MANIFEST}; run tools/usd/walkers_to_usd.py first")
        return 2
    z = np.load(CLIPS, allow_pickle=False)
    man = json.load(open(MANIFEST))
    entries = sorted(man["blueprints"].values(), key=lambda e: e["variantIndex"])
    names = [str(s) for s in z["clip_names"]]
    sources = [str(s) for s in (man["clips"].get("sources") or [])]
    provenance_errors = []
    if not names or any(not n.startswith("s_") for n in names):
        provenance_errors.append(f"clips.npz has non-100STYLE clip names: {[n for n in names if not n.startswith('s_')]}")
    if len(sources) != len(names) or any(not s.startswith("S100_") for s in sources):
        provenance_errors.append(f"manifest.clips.sources is not the {len(names)} S100_ sources: {sources[:4]}...")
    licence = man.get("clips", {}).get("license") or {}
    if licence.get("spdx") != "CC-BY-4.0" or not (OUT / "NOTICE.md").is_file():
        provenance_errors.append("manifest.clips.license / NOTICE.md missing")
    print(f"{len(entries)} rb27 blueprints, {man['clips']['totalFrames']} clip frames, "
          f"skeleton {man['skeleton']['joints']} joints, clips {len(names)} "
          f"({sources[0] if sources else '?'}..), licence {licence.get('spdx')} "
          f"({len(provenance_errors)} provenance problem(s))")
    print(f"{'body':28s} {'blueprint':22s} {'tris':>6s} {'bytes':>9s} {'tex':>4s} {'restY':>7s} {'low':>8s} {'disp':>6s}")
    rows, errors = [], []
    errors.extend(provenance_errors)
    for entry in entries:
        row, errs = check_layer(entry, z)
        errors.extend(errs)
        if row:
            rows.append(row)
            print(f"{row['body']:28s} {row['bp']:22s} {row['tris']:6d} {row['bytes']:9d} "
                  f"{row['textures']:4d} {row['rest_y']:+7.4f} {row['low']:+8.4f} {row['disp']:6.3f}")
    if not rows:
        print("no layer passed")
        for e in errors[:20]:
            fail(e)
        return 1
    tris = [r["tris"] for r in rows]
    tex = set()
    tex_bytes = 0
    for entry in entries:
        p = OUT / entry["layer"]
        st = Usd.Stage.Open(str(p))
        for prim in st.Traverse():
            sh = UsdShade.Shader(prim)
            if sh and sh.GetIdAttr().Get() == "UsdUVTexture":
                inp = sh.GetInput("file")
                if inp and inp.Get():
                    q = Path(inp.Get().path)
                    q = (p.parent / q).resolve() if not q.is_absolute() else q
                    if q.as_posix() not in tex:
                        tex.add(q.as_posix())
                        tex_bytes += q.stat().st_size
    print(f"layers {len(rows)}  triangles {min(tris)}..{max(tris)} (budget {MAX_TRIS})  "
          f"layers {sum(r['bytes'] for r in rows) / 1e6:.1f} MB  textures {len(tex)} files {tex_bytes / 1e6:.1f} MB")
    print(f"phase 0.25: displacement {min(r['disp'] for r in rows):.3f}..{max(r['disp'] for r in rows):.3f} m "
          f"(expected 0.2..0.5); lowest point {min(r['low'] for r in rows):+.4f}..{max(r['low'] for r in rows):+.4f} m")
    sample = [r for r in rows if r["body"] in SAMPLE]
    print(f"sample of {len(sample)}: " + ", ".join(f"{r['body']} low {r['low']:+.4f}" for r in sample))
    if errors:
        print(f"{len(errors)} failure(s):")
        for e in errors:
            fail(e)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
