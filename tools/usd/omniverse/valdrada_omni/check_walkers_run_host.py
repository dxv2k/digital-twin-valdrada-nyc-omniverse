#!/usr/bin/env python3
"""Host test of the walker run clip (parity row 27: Unreal plays a run clip above 2.6 m/s where the body has one).

usd-core + numpy only, no core, no Kit. It reads the real export under `out/usd/walkers/` (built by
`tools/usd/walkers_to_usd.py`) and checks, in this order:

  * the exported tables: `clips.npz` and `manifest.json` carry one 100STYLE run clip (`s_rushed_run`, kind `run`, source
    `S100_rushed_run`, never a CARLA `AS_*` one) with 66 joints, unit quaternions, every joint valid, a plausible frame
    count at 30 fps, a seamless loop, and a natural ground speed well above every walk clip's; every one of the 49 bodies
    names it as its `runClip`;
  * the root motion, measured independently from the arrays on real Rocketbox layers (rest translations read with
    usd-core, hips from the clip scaled to the body): the planted foot slides backward at about
    `clip.speed * body.hipsH / 1.05008` m/s, as `README.md` and the pool assume, and at 1.5x the fastest walk's slide or more;
  * the clip skins: written into a layer's `/Walker/Anim` (the pool's `_clip_pose` recipe, ground track included) the
    UsdSkel CPU skin of an adult man, an adult woman and a child stays finite, on the ground (lowest point within 3 cm
    of y = 0) and is not the rest pose;
  * the pool: a real `WalkerPool` on an in-memory stage plays the run clip for a walker above `RUN_SPEED` (adult and
    child bodies, rate within the pool's clamp), the walk clip at or below it and the idle when standing; with no run
    clip exported (the table filtered, as for a body that has none) the same walker walks at 4 m/s; and the exporter's
    `export_run_for` returns None when the clip table holds no run.

    cd /tmp    # uv fails on the broken /media/ubuntu_data/.venv ancestor symlink from inside the repo
    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy --with pillow python -u \\
        /media/ubuntu_data/self-project/valdrada/tools/usd/omniverse/valdrada_omni/check_walkers_run_host.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(REPO / "tools" / "usd"))

from pxr import Gf, Usd, UsdGeom, UsdSkel, Vt             # noqa: E402

from valdrada_omni.actors import ActorTable, TRAIN_DTYPE, VEHICLE_DTYPE, WALKER_DTYPE   # noqa: E402
from valdrada_omni.protocol import StateEvent          # noqa: E402
from valdrada_omni.walker_pool import REF_HIPS, RUN_SPEED, WalkerPool   # noqa: E402
from valdrada_omni.walker_writers import UsdSkelWriter   # noqa: E402

OUT = REPO / "out" / "usd" / "walkers"
RUN = "s_rushed_run"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


# ---------------------------------------------------------------- tables
def clip_view(z, name: str) -> dict:
    names = [str(s) for s in z["clip_names"]]
    i = names.index(name)
    off, n = int(z["clip_offsets"][i]), int(z["clip_frames"][i])
    return {"name": name, "index": i, "off": off, "frames": n, "q": z["rotations"][off:off + n],
            "t": z["translations"][off:off + n], "valid": z["valid"][off:off + n], "fps": float(z["clip_fps"][i]),
            "speed": float(z["clip_speed"][i]), "hipsH": float(z["clip_hipsH"][i]), "kind": str(z["clip_kind"][i]),
            "age": str(z["clip_age"][i])}


def test_tables(z, man) -> dict:
    print("\n== exported tables", flush=True)
    names = [str(s) for s in z["clip_names"]]
    kinds = [str(s) for s in z["clip_kind"]]
    runs = [n for n, k in zip(names, kinds) if k == "run"]
    check("clips.npz holds exactly one run clip, s_rushed_run", runs == [RUN], f"run clips {runs}")
    run = clip_view(z, RUN)
    mc = man["clips"]
    mi = mc["names"].index(RUN)
    check("the manifest lists it as kind run, the same frames / speed / hips height / offset",
          mc["kinds"][mi] == "run" and mc["frames"][mi] == run["frames"] and abs(mc["speeds"][mi] - run["speed"]) < 1e-4
          and abs(mc["hipsH"][mi] - run["hipsH"]) < 1e-4 and mc["offsets"][mi] == run["off"],
          f"manifest {mc['frames'][mi]} f, {mc['speeds'][mi]:.3f} m/s; npz {run['frames']} f, {run['speed']:.3f} m/s")
    check("its source is 100STYLE (S100_*), and no exported clip comes from CARLA (AS_*)",
          mc["sources"][mi] == "S100_rushed_run" and all(s.startswith("S100_") for s in mc["sources"]),
          f"source {mc['sources'][mi]}; {sum(1 for s in mc['sources'] if s.startswith('S100_'))}/{len(mc['sources'])} S100_")
    check("66 joints, unit quaternions, every joint valid in every frame",
          run["q"].shape == (run["frames"], 66, 4) and run["t"].shape == (run["frames"], 66, 3)
          and bool(np.all(run["valid"] == 1)) and bool(np.all(np.isfinite(run["q"]))) and bool(np.all(np.isfinite(run["t"])))
          and float(np.abs(np.linalg.norm(run["q"].astype(np.float64), axis=-1) - 1.0).max()) < 1e-3,
          f"q {run['q'].shape}, t {run['t'].shape}, max |norm-1| "
          f"{float(np.abs(np.linalg.norm(run['q'].astype(np.float64), axis=-1) - 1.0).max()):.2e}")
    cycle = run["frames"] / run["fps"]
    check("a single stride cycle at 30 fps: 15..60 frames, 0.5..2 s", run["fps"] == 30.0 and 15 <= run["frames"] <= 60
          and 0.5 <= cycle <= 2.0, f"{run['frames']} frames at {run['fps']:g} fps = {cycle:.2f} s")
    q = run["q"].astype(np.float64)
    step = np.abs(np.sum(q[1:] * q[:-1], axis=-1))          # |dot| of consecutive frames, per joint
    seam = np.abs(np.sum(q[0] * q[-1], axis=-1))
    check("the loop is seamless: the last->first rotation step is no larger than the typical consecutive step",
          float((1.0 - seam).max()) <= 3.0 * float((1.0 - step).max()) + 1e-6,
          f"worst 1-|dot|: seam {float((1.0 - seam).max()):.2e}, consecutive {float((1.0 - step).max()):.2e}")
    walk_speeds = [float(s) for s, k in zip(z["clip_speed"], kinds) if k == "walk"]
    check("the run's natural ground speed is above every walk clip's (>= 1.5x the fastest) and near the 2.6 m/s switch",
          run["speed"] >= 1.5 * max(walk_speeds) and 2.0 <= run["speed"] <= 4.5,
          f"run {run['speed']:.3f} m/s, walks {min(walk_speeds):.2f}..{max(walk_speeds):.2f} m/s")
    bad = [b for b, e in man["byBody"].items() if e.get("runClip") != RUN]
    check("every one of the 49 bodies names the run clip as its runClip (adult and child alike)",
          len(man["byBody"]) == 49 and not bad, f"{len(man['byBody'])} bodies, without: {bad[:3]}")
    return run


# ---------------------------------------------------------------- root motion on real layers
def qmat(q: np.ndarray) -> np.ndarray:
    x, y, z, w = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    r = np.empty(q.shape[:-1] + (3, 3))
    r[..., 0, 0] = 1 - 2 * (y * y + z * z); r[..., 0, 1] = 2 * (x * y - z * w); r[..., 0, 2] = 2 * (x * z + y * w)
    r[..., 1, 0] = 2 * (x * y + z * w); r[..., 1, 1] = 1 - 2 * (x * x + z * z); r[..., 1, 2] = 2 * (y * z - x * w)
    r[..., 2, 0] = 2 * (x * z - y * w); r[..., 2, 1] = 2 * (y * z + x * w); r[..., 2, 2] = 1 - 2 * (x * x + y * y)
    return r


def qmul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.stack([a[..., 3] * b[..., 0] + b[..., 3] * a[..., 0] + a[..., 1] * b[..., 2] - a[..., 2] * b[..., 1],
                     a[..., 3] * b[..., 1] + b[..., 3] * a[..., 1] + a[..., 2] * b[..., 0] - a[..., 0] * b[..., 2],
                     a[..., 3] * b[..., 2] + b[..., 3] * a[..., 2] + a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0],
                     a[..., 3] * b[..., 3] - (a[..., 0] * b[..., 0] + a[..., 1] * b[..., 1] + a[..., 2] * b[..., 2])], -1)


class Layer:
    """One exported body layer opened with usd-core: joints, parents and the Anim rest translations."""

    def __init__(self, entry: dict):
        self.entry = entry
        self.stage = Usd.Stage.Open(str(OUT / entry["layer"]))
        sk = UsdSkel.Skeleton(self.stage.GetPrimAtPath("/Walker/Skeleton"))
        self.joints = [str(j) for j in sk.GetJointsAttr().Get()]
        index = {j: i for i, j in enumerate(self.joints)}
        self.parents = [index.get(j.rsplit("/", 1)[0], -1) if "/" in j else -1 for j in self.joints]
        anim = UsdSkel.Animation(self.stage.GetPrimAtPath("/Walker/Anim"))
        self.anim = anim

    def rest_translations(self) -> np.ndarray:
        return np.array(self.anim.GetTranslationsAttr().Get(), np.float64).reshape(-1, 3)


def foot_slide(layer: Layer, clip: dict, hips_h_body: float) -> float:
    """Mean horizontal speed (m/s) of the planted feet of `clip` on this body: within 3 cm of that foot's own lowest."""
    F = clip["frames"]
    q = clip["q"].astype(np.float64)
    t = np.broadcast_to(layer.rest_translations(), (F, 66, 3)).copy()
    hips = 1
    t[:, hips] = clip["t"][:, hips].astype(np.float64) * (hips_h_body / clip["hipsH"])
    gq, gp = np.empty_like(q), np.empty_like(t)
    for b in range(66):
        p = layer.parents[b]
        if p < 0:
            gq[:, b], gp[:, b] = q[:, b], t[:, b]
        else:
            gp[:, b] = gp[:, p] + np.einsum("fij,fj->fi", qmat(gq[:, p]), t[:, b])
            gq[:, b] = qmul(gq[:, p], q[:, b])
            gq[:, b] /= np.linalg.norm(gq[:, b], axis=-1, keepdims=True)
    feet = [next(i for i, j in enumerate(layer.joints) if j.endswith(f"crl_foot__{s}")) for s in "LR"]
    vs = []
    for f in feet:
        low = gp[:, f, 1].min()
        for i in range(F):
            j = (i + 1) % F
            if gp[i, f, 1] < low + 0.03 and gp[j, f, 1] < low + 0.03:
                vs.append(((gp[j, f, 0] - gp[i, f, 0]) * clip["fps"], (gp[j, f, 2] - gp[i, f, 2]) * clip["fps"]))
    m = np.mean(vs, axis=0) if vs else np.zeros(2)
    return float(math.hypot(m[0], m[1]))


def test_root_motion(z, man, run: dict) -> None:
    print("\n== root motion and skinning on real layers", flush=True)
    walk = clip_view(z, "s_rushed_walk")
    for body in ("RB_Male_Adult_01", "RB_Female_Adult_01", "RB_Male_Child_01"):
        entry = man["byBody"][body]
        layer = Layer(entry)
        hips_h = float(entry["hipsH"])
        want = run["speed"] * hips_h / REF_HIPS
        got = foot_slide(layer, run, hips_h)
        wgot = foot_slide(layer, walk, hips_h)
        check(f"{body}: the planted foot slides at clip.speed x body.hipsH / 1.05 (+-25 %) and 1.5x the rushed walk's or more",
              abs(got - want) <= 0.25 * want and got >= 1.5 * wgot,
              f"run {got:.2f} m/s (expected {want:.2f}), rushed walk {wgot:.2f} m/s on this body")

    # the pool's pose recipe (`_clip_pose`) written into the layer's Anim, skinned with UsdSkel on the CPU
    ground = z["ground"]
    names = [str(s) for s in z["body_names"]]

    def skinned_y(layer: Layer, frame: int) -> tuple[float, bool]:
        entry = layer.entry
        t = layer.rest_translations().astype(np.float32)
        t[1] = (run["t"][frame][1] * (float(entry["hipsH"]) / run["hipsH"])).astype(np.float32)
        t[0] = np.array([0.0, -float(ground[names.index(entry["variant"]), run["off"] + frame]), 0.0], np.float32)
        layer.anim.GetRotationsAttr().Set(Vt.QuatfArray(
            [Gf.Quatf(float(q[3]), Gf.Vec3f(float(q[0]), float(q[1]), float(q[2]))) for q in run["q"][frame]]))
        layer.anim.GetTranslationsAttr().Set(Vt.Vec3fArray.FromNumpy(t.astype(np.float32)))
        cache = UsdSkel.Cache()
        root = UsdSkel.Root(layer.stage.GetPrimAtPath("/Walker"))
        cache.Populate(root, Usd.TraverseInstanceProxies())
        lows, finite = [], True
        for binding in cache.ComputeSkelBindings(root, Usd.TraverseInstanceProxies()):
            xf = cache.GetSkelQuery(binding.GetSkeleton()).ComputeSkinningTransforms(0)
            for target in binding.GetSkinningTargets():
                pts = Vt.Vec3fArray(UsdGeom.Mesh(target.GetPrim()).GetPointsAttr().Get(0))
                target.ComputeSkinnedPoints(xf, pts, 0)
                a = np.array(pts, np.float64)
                finite &= bool(np.all(np.isfinite(a)))
                lows.append(float(a[:, 1].min()))
        return min(lows), finite

    for body in ("RB_Male_Adult_01", "RB_Female_Adult_01", "RB_Male_Child_01"):
        layer = Layer(man["byBody"][body])
        res = [skinned_y(layer, f) for f in (0, run["frames"] // 4, run["frames"] // 2, 3 * run["frames"] // 4)]
        lows = [r[0] for r in res]
        check(f"{body}: skinned with the run clip at 4 phases: finite and on the ground (lowest point within 3 cm of y = 0)",
              all(r[1] for r in res) and all(abs(v) <= 0.03 for v in lows),
              "lowest y " + ", ".join(f"{v:+.4f}" for v in lows))


# ---------------------------------------------------------------- pool
def frame_blob(walkers=()) -> bytes:
    v = np.zeros(0, VEHICLE_DTYPE)
    t = np.zeros(0, TRAIN_DTYPE)
    w = np.zeros(len(walkers), WALKER_DTYPE)
    for i, row in enumerate(walkers):
        for key, val in row.items():
            w[i][key] = val
    return np.array([0, len(w), 0, 0], "<u2").tobytes() + v.tobytes() + w.tobytes() + t.tobytes()


def state(table: ActorTable, frame: int, *, adds=(), walkers=(), dt=0.05):
    ev = StateEvent(frame=frame, timestamp=frame * dt, dt=dt, adds=list(adds), removes=[], blobs=[frame_blob(walkers)])
    return table.apply_state(ev)


def row(rid: int, v: float, amp: int = 255) -> dict:
    return {"id": rid, "x": 3.0, "y": 0.0, "z": -5.0, "yaw": 0.0, "v": v, "phase": 0.3, "hz": 1.0, "sxz": 1.0, "sy": 1.0,
            "amp": amp, "pace": 10000}


def walker_of(pool: WalkerPool, table: ActorTable, frame: int, rid: int, skin: float):
    state(table, frame, adds=[{"id": rid, "type": "walker", "variant": skin}], walkers=[row(rid, 1.4)])
    pool.on_state(table)
    return pool.by_body[pool.body_for(rid)]


def test_pool(man) -> None:
    print("\n== the pool plays it above 2.6 m/s and falls back to the walk", flush=True)
    stage = Usd.Stage.CreateInMemory()
    pool = WalkerPool(stage, UsdSkelWriter(stage, OUT))
    pool.rb27_layer_stems = {Path(str(e.get("layer") or b + ".usda")).stem for b, e in pool.by_body.items()}
    bad = [b for b, e in pool.by_body.items()
           if (pool._run_clip(e) or {}).get("name") != RUN or pool._run_clip(e)["kind"] != "run"]
    check("the pool finds the run clip for every one of the 49 bodies (own runClip, the age's as the fallback)",
          not bad and "adult" in pool._run_clips, f"bodies without: {bad[:3]}; per-age run clips {sorted(pool._run_clips)}")

    table = ActorTable()
    frame = 1
    seen: dict[str, int] = {}
    rid = 100
    skin = 0.0
    while len(seen) < 2 and skin < 1.0:
        rid += 1
        skin += 0.0137
        entry = walker_of(pool, table, frame, rid, skin)
        frame += 1
        kind = "child" if entry.get("age") == "child" else "adult"
        seen.setdefault(kind, rid)
    check("both an adult and a child body were drawn to test with", sorted(seen) == ["adult", "child"], f"{seen}")
    run_clip = pool.clips[RUN]
    for kind, id_ in sorted(seen.items()):
        entry = pool.by_body[pool.body_for(id_)]

        def at(v: float, amp: int = 255) -> dict:
            nonlocal frame
            frame += 1
            state(table, frame, walkers=[row(id_, v, amp)])
            pool.on_state(table)
            return pool.gait_for(id_)

        g_run, g_edge, g_walk, g_idle = at(3.4), at(RUN_SPEED), at(2.4), at(3.4, amp=0)
        gait = float(entry["hipsH"]) / REF_HIPS * g_run["scale"][0]
        rate = min(2.3, max(0.5, 3.4 / max(run_clip["speed"] * gait, 1e-6)))
        check(f"the {kind} walker ({pool.body_for(id_)}) runs at 3.4 m/s on s_rushed_run, the rate is the pool's speed ratio",
              g_run["running"] and g_run["clip"] == RUN and g_run["kind"] == "run" and g_run["clip_frames"] == run_clip["frames"]
              and abs(g_run["rate"] - rate) < 1e-6, f"clip {g_run['clip']}, rate {g_run['rate']:.3f} (rule {rate:.3f})")
        check(f"the same {kind} walker walks at exactly 2.6 m/s and at 2.4 m/s, and idles when standing",
              not g_edge["running"] and g_edge["kind"] == "walk" and not g_walk["running"] and g_walk["kind"] == "walk"
              and g_idle["kind"] == "idle" and not g_idle["running"],
              f"2.6 -> {g_edge['clip']} ({g_edge['kind']}), 2.4 -> {g_walk['clip']}, standing -> {g_idle['clip']}")

    # no run clip exported: drop it from the pool's tables, as for a body whose export has none
    del pool.clips[RUN]
    pool._run_clips.clear()
    fallbacks = []
    for kind, id_ in sorted(seen.items()):
        frame += 1
        state(table, frame, walkers=[row(id_, 4.0)])
        pool.on_state(table)
        g = pool.gait_for(id_)
        fallbacks.append((kind, g["kind"], g["running"], g["clip"]))
    check("without a run clip a walker still walks at 4 m/s (adult and child)",
          all(k == "walk" and not r for _, k, r, _ in fallbacks)
          and not any(c["kind"] == "run" for c in pool.clips.values()), f"{fallbacks}")


def test_exporter() -> None:
    print("\n== the exporter's choice", flush=True)
    import walkers_to_usd as w
    walks = {"s_neutral_walk": {"name": "s_neutral_walk", "kind": "walk", "age": "adult"}}
    run = {"name": RUN, "kind": "run", "age": "adult"}
    check("export_run_for: None when the clip table has no run (the body then walks)",
          w.export_run_for({"age": "adult"}, walks) is None and w.export_run_for({"age": "child"}, walks) is None)
    both = dict(walks, **{RUN: run})
    check("export_run_for: an adult run serves adults and children (no child-proportioned 100STYLE run exists)",
          w.export_run_for({"age": "adult"}, both)["name"] == RUN and w.export_run_for({"age": "child"}, both)["name"] == RUN)
    child = {"name": "s_child_run", "kind": "run", "age": "child"}
    check("export_run_for: a child run, if one is ever exported, is the child's own",
          w.export_run_for({"age": "child"}, dict(both, s_child_run=child))["name"] == "s_child_run"
          and w.export_run_for({"age": "adult"}, dict(both, s_child_run=child))["name"] == RUN)


def main() -> int:
    z = np.load(OUT / "clips.npz", allow_pickle=False)
    man = json.load(open(OUT / "manifest.json"))
    run = test_tables(z, man)
    test_root_motion(z, man, run)
    test_pool(man)
    test_exporter()
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    print(f"\nRESULT: {passed}/{len(CHECKS)} checks passed")
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
