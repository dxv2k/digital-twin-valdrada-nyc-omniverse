"""The static stage the M0 renderer draws: out/usd/scene.usda and the look of tools/usd/omniverse/load_scene.py.

Runs inside Kit only (it imports `omni`, `usd` and `carb` lazily, inside the functions, so the module itself is
importable anywhere). The stage is the 24-tile export composed by tools/usd/compose_scene.py (tiles, trees, street
furniture, far ring, the /Sun light). Kit's RTX renderer ignores the usd-core dome light, so the sky is a DomeLight
created by Kit with the Poly Haven EXR, exactly as `load_scene.py setup_look` does; the render settings are also that
function's, plus the S1 anti-aliasing choice (`/rtx/post/aa/op = 0`, DLSS off) that removes the temporal smear.

Scene frame: metres, x east, y up, z south (the tiles' own frame, upAxis Y, metersPerUnit 1), which is the protocol's
camera frame too: a USD camera looks down its local -Z with +Y up, like the protocol's three.js camera.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

SCENE_REL = "out/usd/scene.usda"
SKY_REL = "out/usd/sky/partly_cloudy_clamped.exr"
REPO = Path(__file__).resolve().parents[4]          # tools/usd/omniverse/valdrada_omni/scene.py -> repository root


def repo_root(explicit: str | os.PathLike | None = None) -> Path:
    """The repository root: --repo, else $VALDADA_REPO, else this file's repository."""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("VALDADA_REPO")
    return Path(env).expanduser().resolve() if env else REPO


def scene_path(repo: Path, explicit: str | os.PathLike | None = None) -> Path:
    """The stage to open: --scene, else $VALDADA_SCENE, else <repo>/out/usd/scene.usda."""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("VALDADA_SCENE")
    return Path(env).expanduser().resolve() if env else repo / SCENE_REL


def sky_path(repo: Path) -> Path:
    return repo / SKY_REL


def _loading(path: Path) -> str:
    if path.exists():
        return f"{path} ({path.stat().st_size / 1e6:.1f} MB)"
    return f"{path} (MISSING; run tools/usd/compose_scene.py first)"


def open_stage(ctx, simulation_app, path: Path, *, log=print, timeout: float = 1800.0) -> object:
    """New stage, then open `path` and wait until Kit's file loader is idle.

    create_new_stage=False leaves the context without a stage (S1 pitfall: the default True hangs headless in
    SimulationApp's viewport wait), so the new stage is made here and the scene is opened into it. The stage parses
    synchronously in `open_stage`; the file loads it starts (materials, textures, payloads) are waited for by pumping
    `simulation_app.update()` until omni.usd reports no files in flight. Returns the opened pxr stage.
    """
    t0 = time.perf_counter()
    ctx.new_stage()
    for _ in range(2):
        simulation_app.update()
    log(f"stage      : opening {_loading(Path(path))}")
    ok = ctx.open_stage(str(path))
    if not ok:
        raise RuntimeError(f"omni.usd failed to open {path}")
    stage = ctx.get_stage()
    if stage is None:
        raise RuntimeError(f"no stage after opening {path}")
    log(f"stage      : parsed in {time.perf_counter() - t0:.1f} s; waiting for file loads")

    # Two loaders report in this build: omni.usd's (status, files_loaded, total_files) and the isaacsim core helper
    # (`is_stage_loading`, which S1 used). Wait until both are quiet, with a minimum wall time so a stage whose
    # asset tasks start a few frames late is not missed (S1: the tile's loads started within the first 20 updates).
    try:
        from isaacsim.core.utils.stage import is_stage_loading as _isaac_loading       # noqa: F401
    except Exception:                                                                  # noqa: BLE001
        _isaac_loading = None
    status_fn = getattr(ctx, "get_stage_loading_status", None)
    deadline = time.monotonic() + timeout
    started = time.monotonic()
    quiet = 0
    last = None
    busy_seen = False
    while time.monotonic() < deadline:
        simulation_app.update()
        counts_busy = False
        if status_fn is not None:
            try:
                status = status_fn()
            except Exception as exc:                               # noqa: BLE001 - a missing binding is not fatal
                log(f"stage      : get_stage_loading_status failed ({exc!r}); relying on is_stage_loading")
                status_fn = None
            else:
                if status and len(status) >= 3:
                    # In this Kit build get_stage_loading_status() returns (status, files_loaded, total_files) whose
                    # last two can be *file name lists* rather than counts (Isaac's own helpers only test truthiness),
                    # so never int() them.
                    loaded, total = status[1], status[2]
                    try:
                        counts_busy = bool(int(loaded) or int(total))
                        shown = f"{int(loaded)}/{int(total)}"
                    except (TypeError, ValueError):
                        counts_busy = bool(loaded) or bool(total)
                        shown = f"{len(loaded) if hasattr(loaded, '__len__') else loaded} in flight"
                    if counts_busy != last:
                        last = counts_busy
                        log(f"stage      : loader reports {shown}")
        isaac_busy = False
        if _isaac_loading is not None:
            try:
                isaac_busy = bool(_isaac_loading())
            except Exception:                                      # noqa: BLE001
                _isaac_loading = None
                isaac_busy = False
        busy = counts_busy or isaac_busy
        if busy:
            if not busy_seen:
                log("stage      : assets loading")
            busy_seen = True
            quiet = 0
        else:
            quiet += 1
            elapsed = time.monotonic() - started
            if quiet >= 20 and elapsed >= 5.0:
                break
    else:
        log(f"stage      : loads still reported after {timeout:.0f} s; continuing")
    log(f"stage      : open after {time.perf_counter() - t0:.1f} s "
        f"(loader waited at least 5 s, {quiet} quiet updates; {time.monotonic() - started:.1f} s)")
    return stage

# ---------------------------------------------------------------- the semantic uid budget
SEMANTIC_UID_LIMIT = 0xFFFD      # omni.syntheticdata's SdStageSemanticInstanceMapping allocates uint16 uids up to this
SEMANTIC_UID_RESERVE = 4096      # headroom for the actors and probe prims M1 will add

def class_label(prim) -> str | None:
    """The prim's own class semantic (semanticType == "class"), or None."""
    # the apiSchemas metadata is only resolved into GetAppliedSchemas() when the Semantics schema plugin is loaded,
    # so read the authored attributes instead (works on the exported stage with plain usd-core too)
    for attr in prim.GetAttributes():
        name = attr.GetName()
        if not (name.startswith("semantic:") and name.endswith(":params:semanticType")):
            continue
        if str(attr.Get() or "") != "class":
            continue
        instance = name.split(":")[1]
        data = prim.GetAttribute(f"semantic:{instance}:params:semanticData")
        value = data.Get() if data else None
        if value:
            return str(value)
    return None

def inherited_class_label(prim) -> str | None:
    while prim:
        label = class_label(prim)
        if label:
            return label
        prim = prim.GetParent()
    return None

def semantic_instances(stage) -> tuple[dict[str, int], dict[str, list]]:
    """class name -> semantic-instance count (labelled prims plus the instances of labelled PointInstancers).

    omni.syntheticdata's stage mapping needs one uid per semantic instance, so a labelled PointInstancer's whole
    instance list counts, not just its own prim: the 24-tile scene spends 135,376 uids that way.
    """
    from pxr import UsdGeom

    counts: dict[str, int] = {}
    carriers: dict[str, list] = {}
    for prim in stage.Traverse():
        label = class_label(prim)
        if label:
            counts[label] = counts.get(label, 0) + 1
            carriers.setdefault(label, []).append(prim)
        if prim.IsA(UsdGeom.PointInstancer):
            label = inherited_class_label(prim)
            if label:
                indices = UsdGeom.PointInstancer(prim).GetProtoIndicesAttr().Get()
                counts[label] = counts.get(label, 0) + (len(indices) if indices is not None else 0)
    return counts, carriers

def fit_semantic_budget(stage, *, limit: int = SEMANTIC_UID_LIMIT, reserve: int = SEMANTIC_UID_RESERVE,
                        log=print) -> dict:
    """Release the labels of the classes that do not fit SyntheticData's uid space, biggest first.

    SdStageSemanticInstanceMapping allocates its uids in a uint16 space; when the stage needs more it logs "number of
    semantics is greater than the maximum number of uids", produces no label map, and the product's OGN graph then
    writes no annotator data at all. Rather than lose rgb, depth and semantic together, the classes that overflow the
    table lose their labels (they render as class 0, unlabelled) and keep their geometry. The 24-tile scene drops
    roof_structure (the rooftop AC/vent instances, 90,092 of 135,376). Removals are authored in the session layer, so
    the exported stage is untouched.
    """
    from pxr import Usd

    counts, carriers = semantic_instances(stage)
    total = sum(counts.values())
    budget = int(limit) - int(reserve)
    applied = {"total": total, "limit": int(limit), "budget": budget, "released": {}, "estimate": total}
    if total <= budget:
        log(f"semantic   : {total:,} semantic instances fit the {limit:,}-uid table")
        return applied
    released = {}
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for name, count in sorted(counts.items(), key=lambda kv: -kv[1]):
            if total <= budget:
                break
            prims = carriers.get(name) or []
            for prim in prims:
                try:
                    prim.RemoveAPI("SemanticsAPI")
                except Exception:                          # noqa: BLE001 - API removal is best effort
                    pass
                for attr in list(prim.GetAttributes()):
                    attr_name = attr.GetName()
                    if attr_name.startswith("semantic:") and attr_name.endswith((":params:semanticType",
                                                                                ":params:semanticData")):
                        attr.Block()
            # a carrier that still carries the label was not released by RemoveAPI (a referenced layer may resist):
            # deactivate it instead, so the uid table really shrinks.
            stuck = [prim for prim in prims if class_label(prim) is not None]
            for prim in stuck:
                prim.SetActive(False)
            released[name] = {"prims": len(prims), "instances": int(count), "deactivated": len(stuck)}
            total -= int(count)
            log(f"semantic   : releasing {name} labels ({len(prims)} prims, {count:,} instances"
                + (f", {len(stuck)} deactivated" if stuck else "") + f") to fit the {limit:,}-uid table")
    after, _ = semantic_instances(stage)
    applied["released"] = released
    applied["estimate"] = sum(after.values())
    log(f"semantic   : {applied['estimate']:,} semantic instances after releasing "
        f"{', '.join(released) or 'nothing'} (budget {budget:,})")
    return applied


def setup_look(stage, *, repo: Path | None = None, log=print) -> dict:
    """The look of load_scene.py setup_look (sun, Kit-created sky dome, RTX settings) and S1's capture settings."""
    import carb.settings
    import omni.kit.commands
    import omni.replicator.core as rep
    from pxr import Gf, Sdf, UsdLux

    repo = Path(repo).resolve() if repo is not None else repo_root()
    sky = sky_path(repo)
    cs = carb.settings.get_settings()
    applied = {}

    old = stage.GetPrimAtPath("/Sky")
    if old:
        old.SetActive(False)               # the usd-core dome is ignored by RTX; Kit's own dome replaces it
    omni.kit.commands.execute("CreatePrim", prim_type="DomeLight", prim_path="/Env",
                              attributes={"inputs:intensity": 1500.0})
    dome = UsdLux.DomeLight(stage.GetPrimAtPath("/Env"))
    if sky.exists():
        dome.GetTextureFileAttr().Set(Sdf.AssetPath(str(sky)))
        dome.GetTextureFormatAttr().Set("latlong")
        applied["sky"] = str(sky)
    else:
        log(f"look       : sky EXR not found ({sky}); plain dome light (run tools/usd/hdr_to_exr.py)")
        dome.GetIntensityAttr().Set(2.0)
        applied["sky"] = None
    dome.GetColorAttr().Set(Gf.Vec3f(1.0, 0.93, 0.82))

    sun = stage.GetPrimAtPath("/Sun")
    if sun:
        light = UsdLux.DistantLight(sun)
        light.GetIntensityAttr().Set(3.0)
        light.GetExposureAttr().Set(8.3)
        light.GetAngleAttr().Set(1.2)
        light.GetColorAttr().Set(Gf.Vec3f(1.0, 0.92, 0.80))
        applied["sun"] = str(sun.GetPath())
    else:
        log("look       : no /Sun prim in the stage (compose_scene.py writes one)")

    settings = {
        "/rtx/post/tonemap/op": 6,            # ACES
        "/rtx/ambientOcclusion/enabled": True,
        "/rtx/ambientOcclusion/rayLength": 150.0,
        "/rtx/fog/enabled": False,
        "/rtx/post/aa/op": 0,                 # S1: no TAA, the only mode without the temporal smear at k>=2
        "/rtx/post/dlss/execMode": 0,         # DLSS off (S1: costs time, perturbs depth)
    }
    for key, value in settings.items():
        cs.set(key, value)
    applied["settings"] = dict(settings)

    # S1: the headless app still has a viewport with its own render product; stop it rendering. A render product
    # renders on every app update, so leaving it on burns GPU time that captures need.
    try:
        from omni.kit.viewport.utility import get_active_viewport
        viewport = get_active_viewport()
        if viewport is not None:
            viewport.updates_enabled = False
            log(f"look       : viewport {getattr(viewport, 'render_product_path', None)} updates disabled")
    except Exception as exc:                                    # noqa: BLE001 - headless without a viewport is fine
        log(f"look       : no active viewport to disable ({exc!r})")

    try:
        rep.orchestrator.set_capture_on_play(False)
    except Exception as exc:                                    # noqa: BLE001 - the setting below covers it
        log(f"look       : set_capture_on_play failed ({exc!r}); setting /omni/replicator/captureOnPlay")
        cs.set("/omni/replicator/captureOnPlay", False)
    log(f"look       : sun={applied.get('sun')} sky={applied.get('sky')} aa=0 dlss=0 tonemap=6")
    return applied
