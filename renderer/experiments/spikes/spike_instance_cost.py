#!/usr/bin/env python3
"""M2 cost spike: the instance annotator's readout vs the stage's labelled-uid count, in one Kit session.

The M2 acceptance run measured `instance_id_segmentation_fast.get_data()` at ~365 ms per capture while rgb was
~1 ms and semantic ~2 ms. This spike asks two questions in one headless Kit process:

  1. Does that cost scale with the stage's labelled-uid count? The full stage charges 45,845 uids after the host's
     releases. Three variants are measured on the same live stage (scene.release_instance_labels):
       A `full`       the export's labels (45,845 uids after fit_semantic_budget + the ground release)
       B `instancers` also the tree/furniture PointInstancer labels (docs/reports/uid_census.md variant c)
       C `static`     every class outside /Sim, i.e. a simulated merged class-only export (~0 scenery uids); a
                      dozen labelled roots under /Sim stand in for the actor pool, as in the real host.
  2. Which readout path is cheapest and is it correct? Per capture it times Replicator's `get_data()` (the current
     call), `get_data(do_array_copy=True)`, `get_data(device="cuda")` + `.numpy()`, the internal
     `get_extra_data` (the stage-wide idToLabels dict), `AnnotatorCache.get_data` (raw uint32 buffer only), the
     node's ids/labels token arrays, a direct ctypes wrap of `outputs:dataPtr`, and the full fast path (buffer +
     uid map + present-uid lookup). It also tries omni.syntheticdata's sensor helper for the render product.

The run needs Kit and the exported stage. It starts no core and no pools. Started by hand in the renderer image:

    docker run -d --name p1c --network host --runtime nvidia --ipc host --shm-size 8g \\
      -e NVIDIA_DRIVER_CAPABILITIES=all -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 \\
      -v "$PWD":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \\
      --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 \\
      /opt/isaac/bin/python /workspace/valdrada/renderer/experiments/spikes/spike_instance_cost.py \\
      --out /tmp/spike_instance_cost.json
    docker cp p1c:/tmp/spike_instance_cost.json out/spikes/m2_labels/

Label releases are session-layer only and the process never saves the stage.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import traceback
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE.parents[2]) not in sys.path:                  # renderer: import valdrada_omni
    sys.path.insert(0, str(HERE.parents[2]))

from valdrada_omni import scene as scene_mod              # noqa: E402

DEFAULT_OUT = Path("/tmp/spike_instance_cost.json")
VARIANTS = (("A", "full"), ("B", "instancers"), ("C", "static"))


def log(msg: str) -> None:
    print(f"[spike] {msg}", flush=True)


def _pct(values, q: float) -> float:
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return float("nan")
    if len(vals) == 1:
        return vals[0]
    pos = (len(vals) - 1) * q
    lo, hi = int(pos), min(len(vals) - 1, int(pos) + 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def _summary(rows: list[dict], key: str) -> dict:
    vals = [r.get(key) for r in rows if r.get(key) is not None]
    if not vals:
        return {"n": 0}
    return {"n": len(vals), "p50": round(_pct(vals, 0.5), 2), "p95": round(_pct(vals, 0.95), 2),
            "mean": round(statistics.fmean(vals), 2)}


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scene", default=None, help="stage to open (default $VALDADA_SCENE or out/usd/scene.usda)")
    ap.add_argument("--repo", default=None, help="repository root (default this file's repository)")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--subframes", type=int, default=2)
    ap.add_argument("--captures", type=int, default=20, help="measured captures per variant")
    ap.add_argument("--warmup", type=int, default=6, help="unmeasured captures per variant (mapping rebuild)")
    ap.add_argument("--actors", type=int, default=12, help="labelled /Sim roots for variant C (pool stand-in)")
    ap.add_argument("--load-timeout", type=float, default=300.0)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    return ap.parse_args(argv)


def _node_params(node) -> dict:
    """The annotator node's output attributes, as omni.replicator's annotator_utils builds them."""
    params = {}
    for attribute in node.get_attributes():
        name = attribute.get_name()
        if not name.startswith("outputs:"):
            continue
        parts = name.split(":")
        if len(parts) == 2:
            params[parts[1]] = attribute
    log("node        : outputs " + ", ".join(
        f"{k}({getattr(v, 'get_type_name', lambda: '?')()})" for k, v in sorted(params.items())))
    return params


def _pick_buffer(raw, height: int, width: int):
    """The uint32 (H, W) plane in an AnnotatorCache result, whatever key its data output uses."""
    if not isinstance(raw, dict):
        return None, None
    for key, value in raw.items():
        try:
            arr = np.asarray(value)
        except Exception:                                  # noqa: BLE001 - a non-array output is fine
            continue
        if arr.size == height * width and arr.dtype.itemsize == 4 and arr.dtype.kind in "uif":
            return arr.reshape(height, width), key
    return None, None


def _direct_buffer(params) -> np.ndarray | None:
    """Wrap outputs:dataPtr as a (H, W) uint32 array with ctypes, without omni.replicator's helpers."""
    import ctypes
    try:
        height = int(params["height"].get())
        width = int(params["width"].get())
        buffer_size = int(params["bufferSize"].get())
        ptr = int(params["dataPtr"].get())
        device_index = int(params["cudaDeviceIndex"].get())
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if device_index >= 0:
        return None                                     # device pointer: not dereferenceable from host numpy
    if ptr <= 0 or height <= 0 or width <= 0 or buffer_size < height * width * 4:
        return None
    strides = params["strides"].get() if "strides" in params else None
    if strides is not None and np.any(np.asarray(strides) != 0):
        return None                                     # non-contiguous: not the shape this spike uses
    raw = (ctypes.c_uint32 * (height * width)).from_address(ptr)
    return np.ctypeslib.as_array(raw).reshape(height, width)


def _spawn_actor_roots(stage, count: int) -> None:
    """A dozen class-labelled roots under /Sim, the way the vehicle/walker pools author actor roots."""
    from pxr import Sdf, Usd, UsdGeom
    from valdrada_omni.pools import _ensure_api

    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for i in range(count):
            path = f"/Sim/SpikeActors/A{i:02d}"
            prim = UsdGeom.Xform.Define(stage, path).GetPrim()
            prim.CreateAttribute("semantic:Semantics:params:semanticType", Sdf.ValueTypeNames.String).Set("class")
            prim.CreateAttribute("semantic:Semantics:params:semanticData", Sdf.ValueTypeNames.String).Set("car")
            _ensure_api(prim, "SemanticsAPI:Semantics")
    log(f"actors     : {count} labelled /Sim roots (pool stand-in for variant C)")


def _step(rep, subframes: int) -> float:
    t0 = time.perf_counter()
    rep.orchestrator.step(rt_subframes=subframes, pause_timeline=True, delta_time=0.0)
    return (time.perf_counter() - t0) * 1000.0


def measure_variant(*, rep, annotators, width, height, captures, warmup, subframes,
                    variant: str, level: str, uid_count: int) -> dict:
    """p50/p95 of every readout path for one label-budget variant.

    The uid -> prim-path table is built once per variant (as the adopted capture cache does after a labelled-prim
    change) and reused for every capture; each path then reads one frame's output. The fast path re-reads the node's
    uint32 plane immediately before indexing it, because the plane is a zero-copy view of OGN-owned memory and later
    annotator calls may reuse that memory.
    """
    from omni.replicator.core.scripts.utils import annotator_utils

    ann = annotators["instance"]
    sem = annotators["semantic"]
    registry_params = rep.AnnotatorRegistry._annotators.get("instance_id_segmentation_fast")
    node = ann.get_node()
    params = _node_params(node)

    for _ in range(warmup):
        _step(rep, subframes)

    # one map build per labelled-prim generation (production caches exactly this table)
    t0 = time.perf_counter()
    ids = node.get_attribute("outputs:ids").get_array(False, False, 0)
    labels = node.get_attribute("outputs:labels").get_array(False, False, 0)
    row0_token_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    t0 = time.perf_counter()
    label_values = labels.tolist() if hasattr(labels, "tolist") else list(labels)
    mapping = {int(u): str(label) for u, label in zip(np.asarray(ids).reshape(-1).tolist(), label_values)}
    map_build_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    log(f"map         : {variant}: {len(mapping)} uids from outputs:ids/labels "
        f"(read {row0_token_ms} ms, dict {map_build_ms} ms)")

    rows: list[dict] = []
    for i in range(captures):
        row: dict = {"i": i}
        try:
            row["step_ms"] = round(_step(rep, subframes), 2)

            t0 = time.perf_counter()
            legacy = ann.get_data()
            row["get_data_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            info = (legacy or {}).get("info") or {}
            row["idToLabels"] = len(info.get("idToLabels") or {})
            legacy_data = np.asarray(legacy.get("data"))

            t0 = time.perf_counter()
            raw, _ = annotator_utils.AnnotatorCache.get_data(
                str(node.get_prim_path()), params, registry_params, "cpu", do_copy=False)
            row["buffer_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            buf, buffer_key = _pick_buffer(raw, height, width)
            row["buffer_matches"] = bool(buf is not None and np.array_equal(buf, legacy_data))

            # the adopted path: fresh uint32 plane + the cached map + present-uid lookup, in one measurement
            t0 = time.perf_counter()
            fast_raw, _ = annotator_utils.AnnotatorCache.get_data(
                str(node.get_prim_path()), params, registry_params, "cpu", do_copy=False)
            fast_buf, _ = _pick_buffer(fast_raw, height, width)
            if fast_buf is None:
                raise RuntimeError(f"no uint32 plane in AnnotatorCache outputs "
                                   f"{list(fast_raw) if isinstance(fast_raw, dict) else fast_raw!r}")
            flat = np.ascontiguousarray(fast_buf).reshape(-1)
            present = np.unique(flat)
            values = np.array([mapping.get(int(u), 0) for u in present.tolist()], np.uint32)
            row["present_uids"] = int(len(present))
            row["mapped_px"] = int(np.count_nonzero(values))
            row["fast_path_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            row["fast_matches"] = bool(np.array_equal(fast_buf, legacy_data))
            if i == 0:
                log(f"fast        : plane {fast_buf.dtype} {fast_buf.shape}; present {present.dtype} "
                    f"{present[:6].tolist()}; mapped px {row['mapped_px']}; "
                    f"{row['fast_path_ms']} ms")

            t0 = time.perf_counter()
            ann.get_data(do_array_copy=True)
            row["get_data_copy_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

            t0 = time.perf_counter()
            try:
                warp = ann.get_data(device="cuda")
                row["get_data_cuda_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                row["cuda_available"] = warp is not None
                if warp is not None and hasattr(warp, "numpy"):
                    t1 = time.perf_counter()
                    warp.numpy()
                    row["cuda_numpy_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)
            except Exception as exc:                      # noqa: BLE001 - measured, not required
                row["get_data_cuda_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                row["cuda_error"] = repr(exc)

            t0 = time.perf_counter()
            try:
                extra = annotator_utils.get_extra_data(params)
                row["extra_uids"] = len(extra.get("idToLabels") or {})
            except Exception as exc:                      # noqa: BLE001 - measured, not required
                row["extra_uids"] = None
                row["extra_error"] = repr(exc)
            row["extra_data_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

            t0 = time.perf_counter()
            node.get_attribute("outputs:ids").get_array(False, False, 0)
            tokens = node.get_attribute("outputs:labels").get_array(False, False, 0)
            row["token_arrays_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            row["token_count"] = int(len(tokens)) if tokens is not None else 0

            t0 = time.perf_counter()
            direct = _direct_buffer(params)
            row["direct_ptr_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            row["direct_matches"] = bool(direct is not None and direct.shape == legacy_data.shape
                                         and np.array_equal(direct, legacy_data))

            t0 = time.perf_counter()
            semantic = sem.get_data()
            row["semantic_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            row["semantic_uids"] = len(((semantic or {}).get("info") or {}).get("idToLabels") or {})
        except Exception as exc:                          # noqa: BLE001 - keep the other paths' numbers
            row["error"] = f"{type(exc).__name__}: {exc}"
            if i == 0:
                row["error_trace"] = traceback.format_exc()
                log(f"{variant}        : capture 0 failed:\n{row['error_trace']}")
            else:
                log(f"{variant}        : capture {i} failed: {row['error']}")
        rows.append(row)
        if (i + 1) % 5 == 0:
            log(f"{variant}        : {i + 1}/{captures} step {row.get('step_ms')} ms, "
                f"get_data {row.get('get_data_ms')} ms, fast {row.get('fast_path_ms')} ms")

    keys = ("step_ms", "get_data_ms", "get_data_copy_ms", "get_data_cuda_ms", "cuda_numpy_ms",
            "extra_data_ms", "buffer_ms", "fast_path_ms", "token_arrays_ms", "direct_ptr_ms", "semantic_ms")
    out = {"variant": variant, "level": level, "uid_count": uid_count,
           "idToLabels": rows[-1].get("idToLabels") if rows else None,
           "token_count": rows[-1].get("token_count") if rows else None,
           "present_uids": rows[-1].get("present_uids") if rows else None,
           "map_build": {"entries": len(mapping), "tokens_ms": row0_token_ms, "dict_ms": map_build_ms},
           "checks": {k: all(r.get(k) for r in rows if r.get(k) is not None)
                      for k in ("fast_matches", "buffer_matches", "direct_matches")},
           "errors": [r["error"] for r in rows if r.get("error")][:5],
           "timings": {k: _summary(rows, k) for k in keys}}
    log(f"{variant}        : uids {uid_count:,}, idToLabels {out['idToLabels']}, tokens {out['token_count']}, "
        + ", ".join(f"{k.replace('_ms', '')} p50 {out['timings'][k].get('p50', float('nan')):.1f}" for k in keys))
    return out


def main(argv=None) -> int:
    args = parse_args(argv)
    import faulthandler

    faulthandler.enable()
    t_proc = time.perf_counter()
    from isaacsim import SimulationApp

    log(f"starting SimulationApp (headless {args.width}x{args.height}, create_new_stage=False)")
    simulation_app = SimulationApp({"headless": True, "width": args.width, "height": args.height,
                                    "create_new_stage": False})
    log(f"SimulationApp ready in {time.perf_counter() - t_proc:.1f} s")

    import carb.settings
    import omni.replicator.core as rep
    import omni.usd

    cs = carb.settings.get_settings()
    cs.set("/rtx/post/aa/op", 0)                           # S1: no temporal smear; M2 measures with aa off
    cs.set("/rtx/post/dlss/execMode", 0)
    repo = scene_mod.repo_root(args.repo)
    ctx = omni.usd.get_context()
    stage = scene_mod.open_stage(ctx, simulation_app, scene_mod.scene_path(repo, args.scene),
                                 log=log, timeout=args.load_timeout)
    fit = scene_mod.fit_semantic_budget(stage, log=log)
    scene_mod.setup_look(stage, repo=repo, log=log)

    from pxr import Gf, Usd, UsdGeom
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        cam = UsdGeom.Camera.Define(stage, "/SpikeCam")
        cam.CreateProjectionAttr("perspective")
        cam.GetClippingRangeAttr().Set((0.1, 20000.0))
    src = stage.GetPrimAtPath("/Cam")
    if src and src.IsA(UsdGeom.Camera):
        matrix = UsdGeom.Xformable(src).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        cam.AddTransformOp().Set(matrix)
        source_cam = UsdGeom.Camera(src)
        for getter in ("GetFocalLengthAttr", "GetHorizontalApertureAttr", "GetVerticalApertureAttr"):
            value = getattr(source_cam, getter)().Get()
            if value is not None:
                getattr(cam, getter)().Set(value)
        log("camera     : /SpikeCam copies /Cam's pose and aperture")
    else:
        cam.AddTranslateOp().Set(Gf.Vec3d(0.0, 60.0, 0.0))
        log("camera     : /SpikeCam at the stage origin (no /Cam)")

    rp = rep.create.render_product("/SpikeCam", (args.width, args.height))
    annotators = {
        "rgb": rep.AnnotatorRegistry.get_annotator("rgb"),
        "semantic": rep.AnnotatorRegistry.get_annotator(
            "semantic_segmentation", init_params={"colorize": False, "semanticTypes": ["class"]}),
        "instance": rep.AnnotatorRegistry.get_annotator("instance_id_segmentation_fast",
                                                        init_params={"colorize": False}),
    }
    for annotator in annotators.values():
        annotator.attach(rp)
    log(f"replicator : product {rp.path} {args.width}x{args.height}; annotators "
        f"{', '.join(sorted(annotators))}; instance template {annotators['instance'].template_name}")

    i = 0
    for i in range(8):
        _step(rep, args.subframes)
        data = annotators["semantic"].get_data()
        if i >= 2 and data and np.asarray(data.get("data")).size:
            break
    log(f"render     : warm-up done after {i + 1} steps")

    results = []
    try:
        for variant, level in VARIANTS:
            if level != "full":
                scene_mod.release_instance_labels(stage, level, log=log)
            if level == "static" and args.actors:
                _spawn_actor_roots(stage, args.actors)
            counts, _ = scene_mod.semantic_instances(stage)
            uid_count = int(sum(counts.values()))
            log(f"{variant}        : {level}: stage uids now {uid_count:,} "
                f"({', '.join(f'{k} {v}' for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:6])})")
            results.append(measure_variant(
                rep=rep, annotators=annotators, width=args.width, height=args.height,
                captures=args.captures, warmup=args.warmup, subframes=args.subframes,
                variant=variant, level=level, uid_count=uid_count))
    except Exception:                                     # noqa: BLE001 - always write what was measured
        log("spike failed:\n" + traceback.format_exc())
        results.append({"variant": "error", "traceback": traceback.format_exc()})

    report = {
        "protocol": "m2-instance-cost-spike/1",
        "kit": "106.5",
        "replicator": "1.11.35",
        "gpu": "RTX 3090",
        "scene": str(scene_mod.scene_path(repo, args.scene)),
        "size": [args.width, args.height],
        "subframes": args.subframes,
        "captures_per_variant": args.captures,
        "warmup_per_variant": args.warmup,
        "fit_semantic_budget": fit,
        "variants": results,
        "total_s": round(time.perf_counter() - t_proc, 1),
    }
    out = Path(args.out)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, default=str))
        log(f"written    : {out}")
    except Exception as exc:                              # noqa: BLE001 - the log is the fallback
        log(f"could not write {out}: {exc!r}")
    log("report     :\n" + json.dumps({k: v for k, v in report.items() if k != "fit_semantic_budget"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
