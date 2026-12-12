"""The static stage the M0 renderer draws: out/usd/scene.usda and the look of tools/usd/omniverse/load_scene.py.

Runs inside Kit only (it imports `omni`, `usd` and `carb` lazily, inside the functions, so the module itself is
importable anywhere). The stage is the 24-tile export composed by tools/usd/compose_scene.py (tiles, trees, street
furniture, far ring, the /Sun light). Kit's RTX renderer ignores the usd-core dome light, so the sky is a DomeLight
created by Kit with the Poly Haven EXR, exactly as `load_scene.py setup_look` does; the render settings are also that
function's (tonemap, AO, fog); the anti-aliasing and DLSS settings are `kit_host.configure_rtx`'s (`--aa`, `--dlss`).

Scene frame: metres, x east, y up, z south (the tiles' own frame, upAxis Y, metersPerUnit 1), which is the protocol's
camera frame too: a USD camera looks down its local -Z with +Y up, like the protocol's three.js camera.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

SCENE_REL = "out/usd/scene.usda"
SCENE_FULL_REL = "out/usd_full/scene_full.usda"      # the whole-city master (tools/usd/city_full_to_usd.py) --stream opens
SKY_REL = "out/usd/sky/partly_cloudy_clamped.exr"
REPO = Path(__file__).resolve().parents[4]          # tools/usd/omniverse/valdrada_omni/scene.py -> repository root


def repo_root(explicit: str | os.PathLike | None = None) -> Path:
    """The repository root: --repo, else $VALDADA_REPO, else this file's repository."""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("VALDADA_REPO")
    return Path(env).expanduser().resolve() if env else REPO


def scene_path(repo: Path, explicit: str | os.PathLike | None = None, *, stream: bool = False) -> Path:
    """The stage to open: --scene, else $VALDADA_SCENE, else <repo>/out/usd/scene.usda (--stream: out/usd_full/scene_full.usda)."""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("VALDADA_SCENE")
    return Path(env).expanduser().resolve() if env else repo / (SCENE_FULL_REL if stream else SCENE_REL)


def sky_path(repo: Path) -> Path:
    return repo / SKY_REL


def _loading(path: Path) -> str:
    if path.exists():
        return f"{path} ({path.stat().st_size / 1e6:.1f} MB)"
    return f"{path} (MISSING; run tools/usd/compose_scene.py first)"


def open_stage(ctx, simulation_app, path: Path, *, log=print, timeout: float = 1800.0, load_set=None) -> object:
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
    # load_set None is Kit's default (every payload loads: the 24-tile block); --stream passes LOAD_NONE and toggles tiles
    # (omni.usd 1.12: open_stage(url, on_finish_fn=None, load_set=...): load_set is NOT the second positional)
    ok = ctx.open_stage(str(path)) if load_set is None else ctx.open_stage(str(path), load_set=load_set)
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
    release_recorded_sim(stage, log=log)
    return stage

# ---------------------------------------------------------------- the recorded take in /Sim
SIM_PATH = "/Sim"
RECORDED_CONTAINERS = ("Vehicles", "Pedestrians", "Signals", "Prototypes", "Trains", "Boats")

def release_recorded_sim(stage, *, log=print) -> dict:
    """Remove the recorded take from the live stage, keeping /Sim (and the pools' future roots) in place.

    `out/usd/scene.usda` puts `prepend references = @./sim/sim.usda@` on /Sim: a recorded core run (vehicles and
    pedestrians with per-frame timeSamples, signal spheres, the prototype library). The windows draw their own actors
    into /Sim/Vehicles and /Sim/Walkers, so leaving that reference composed would draw the recording too — static or
    looping recorded bodies on top of the pool's, and at the same `V<id>`/`P<id>` paths where the ids coincide.

    The session layer gets an explicit empty `references` list op on /Sim. That is stronger than the root layer's
    prepend, so the whole recorded subtree (with its timeSamples) leaves the composition while /Sim stays an empty
    Xform for the pools to fill. Nothing is written to the read-only export, and no recorded prim is left to collide
    with a pool prim. Must run before the pools create /Sim/Vehicles and /Sim/Walkers.

    Returns {"recorded": {container: direct child count}, "cleared": bool, "removed": [paths that existed before]}.
    """
    from pxr import Sdf, Usd

    sim = stage.GetPrimAtPath(SIM_PATH)
    if not sim:
        log("sim        : no /Sim prim; nothing recorded to release")
        return {"recorded": {}, "cleared": False, "removed": []}
    recorded = {child.GetName(): len(child.GetChildren()) for child in sim.GetChildren()}
    removed = []
    for name in RECORDED_CONTAINERS:
        prim = stage.GetPrimAtPath(f"{SIM_PATH}/{name}")
        if prim:
            removed.append(f"{SIM_PATH}/{name}")
    if not recorded:
        log("sim        : /Sim is empty; nothing recorded to release")
        return {"recorded": {}, "cleared": False, "removed": []}

    session = stage.GetSessionLayer()
    with Usd.EditContext(stage, session):
        spec = Sdf.CreatePrimInLayer(session, SIM_PATH)
        op = Sdf.ReferenceListOp()
        op.explicit = True
        op.explicitItems = []                            # USDA: references = None
        spec.SetInfo("references", op)
        if not sim.IsActive():
            sim.SetActive(True)

    # open_stage runs before the pools, so anything still under /Sim came from the recording.
    leftovers = [f"{SIM_PATH}/{name}" for name in RECORDED_CONTAINERS
                 if stage.GetPrimAtPath(f"{SIM_PATH}/{name}")]
    if leftovers:
        raise RuntimeError("the recorded /Sim take is still composed after clearing its reference: "
                           + ", ".join(leftovers) + " — the pools would draw on top of it")
    log(f"sim        : released the recorded /Sim reference; removed {', '.join(removed) or 'nothing'}; "
        f"recorded children {recorded}; /Sim kept as the pools' root")
    return {"recorded": recorded, "cleared": True, "removed": removed}

def release_sim_payload(stage, *, log=print) -> bool:
    """--stream: end the master's payload arc on /Sim (the recorded take) so the pools' prims are composed and drawn.

    `scene_full*.usda` carries /Sim as a PAYLOAD (the 24-tile scene.usda uses a reference), and the master opens with
    nothing loaded, so /Sim stays unloaded. Prims the pools author under an unloaded payload prim exist but are not
    loaded: they are missing from a default `Traverse()` / `PrimRange`, which is what Hydra builds its scene from, so
    no vehicle or walker would be drawn or labelled. An explicit empty payload list in the SESSION layer ends the arc
    (nothing is written to the export, and the exporter's layout is not relied on): /Sim is a plain Xform that the
    pools fill. Returns False when the stage has no /Sim.
    """
    from pxr import Sdf

    if not stage.GetPrimAtPath(SIM_PATH):
        log("sim        : no /Sim prim in the stage; nothing to detach")
        return False
    spec = Sdf.CreatePrimInLayer(stage.GetSessionLayer(), SIM_PATH)
    op = Sdf.PayloadListOp()
    op.explicit = True
    op.explicitItems = []
    spec.SetInfo("payload", op)
    sim = stage.GetPrimAtPath(SIM_PATH)
    if sim.HasAuthoredPayloads() or not sim.IsLoaded():
        raise RuntimeError("/Sim still has a payload (or is not loaded) after the session layer cleared it")
    log("sim        : --stream: /Sim's payload (the recorded take) ended in the session layer; /Sim is the pools' plain root")
    return True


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
    instance list counts, not just its own prim: the 24-tile scene spends 137,774 uids that way.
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

# ---------------------------------------------------------------- the ground's classes
GROUND_LABELS_ENV = "VALDADA_RENDERER_GROUND_LABELS"
GROUND_TILES = "/World/Tiles"
# proposal section 4.3: the simulation's surface query has the classes below, not curb or paint, so the core fills
# these ground meshes and the exports keep Curb / PaintWhite / PaintYellow labelled.
GROUND_RELEASE = ("Asphalt", "Sidewalk", "Grass", "Terrain")
GROUND_KEEP = ("Curb", "PaintWhite", "PaintYellow")

def renderer_ground_labels() -> bool:
    """True when the renderer keeps its own ground classes (the very thing the default releases).

    $VALDADA_RENDERER_GROUND_LABELS (1/true/yes/on) or `--renderer-ground-labels` on the host's command line. The
    flag's hello half is `hello_with_renderer_ground_labels()`; the core then fills nothing (proposal section 4.3).
    """
    env = os.environ.get(GROUND_LABELS_ENV, "").strip().lower()
    return env in ("1", "true", "yes", "on") or "--renderer-ground-labels" in sys.argv[1:]

def _ground_label_prims(stage, tiles=None):
    """The composed stage's ground prims whose labels the core fills: Tile/Ground/{Asphalt,...} and Tile/Roads/R*."""
    if tiles is None:
        tiles = stage.GetPrimAtPath(GROUND_TILES)
        if not tiles:
            return []
        tiles = tiles.GetChildren()
        class_only = False
    else:
        class_only = True                 # the whole-city export: one `road` label on the Roads group itself
    prims = []
    for tile in tiles:
        ground = tile.GetChild("Ground")
        if ground:
            for name in GROUND_RELEASE:
                prim = ground.GetChild(name)
                if prim:
                    prims.append(prim)
        roads = tile.GetChild("Roads")
        if roads:
            prims.extend(c for c in roads.GetChildren()
                         if c.GetName().startswith("R") and c.GetName()[1:].isdigit())
            if class_only and class_label(roads) == "road":
                prims.append(roads)
    return prims

def release_ground_labels(stage, *, log=print, tiles=None) -> dict:
    """Let the core class the ground: remove the ground meshes' own labels in the session layer.

    The Omniverse export labels /Tile/Ground/Asphalt `road`, Sidewalk `sidewalk`, Grass `grass`, Terrain `terrain` and
    /Tile/Roads/R#### `road` (tools/usd/label_semantics.py). Those pixels then never reach class 0, so the core's
    ground fill (core/api/render.mjs `groundClasses`) cannot run and the finer surface classes (gutter, bus_lane, plaza,
    footpath) never appear. This removes the labels of exactly those prims in the session layer, as fit_semantic_budget
    does for the overflow classes: the exported layers on disk are untouched and the geometry stays. Curb and the paint
    soups keep their classes (proposal section 4.3: the simulation's surface query has no curb or marking class).

    With --renderer-ground-labels / $VALDADA_RENDERER_GROUND_LABELS nothing is released: the renderer's own classes
    stand, and `hello_with_renderer_ground_labels()` tells the core not to add depth and not to fill.
    """
    applied = {"mode": "renderer" if renderer_ground_labels() else "core", "prims": 0, "labels": {}, "stuck": []}
    if applied["mode"] == "renderer":
        log("ground     : --renderer-ground-labels: keeping the renderer's ground classes (the core fills nothing)")
        return applied
    from pxr import Usd

    prims = _ground_label_prims(stage, tiles)
    applied["prims"] = len(prims)
    if not prims:
        log(f"ground     : no {GROUND_TILES}/T*/Ground/* or {GROUND_TILES}/T*/Roads/R* prims in the stage")
        return applied
    labels: dict[str, int] = {}
    can_remove = Usd.SchemaRegistry.IsAppliedAPISchema("SemanticsAPI")
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for prim in prims:
            label = class_label(prim)
            if not label:
                continue
            labels[label] = labels.get(label, 0) + 1
            if can_remove:
                try:
                    prim.RemoveAPI("SemanticsAPI")
                except Exception:                      # noqa: BLE001 - a reference may resist; the blocks below stand
                    pass
            for attr in list(prim.GetAttributes()):
                name = attr.GetName()
                if name.startswith("semantic:") and name.endswith((":params:semanticType", ":params:semanticData")):
                    attr.Block()
            if class_label(prim) is not None:
                applied["stuck"].append(str(prim.GetPath()))
    applied["labels"] = labels
    applied["stuck"] = applied["stuck"][:20]
    log(f"ground     : released {', '.join(f'{k} {v}' for k, v in sorted(labels.items())) or 'no labels'} "
        f"on {sum(labels.values())}/{len(prims)} ground prims (session layer); kept "
        f"{', '.join(GROUND_KEEP)} labelled; the core fills the released pixels from the simulation's surface")
    if applied["stuck"]:
        log(f"ground     : WARNING: {len(applied['stuck'])} prims still carry a label (first {applied['stuck'][:3]})")
    return applied

# ---------------------------------------------------------------- the instance-label budget
INSTANCE_BUDGET_ENV = "VALDADA_INSTANCE_LABEL_BUDGET"
INSTANCE_BUDGET_LEVELS = ("full", "instancers", "static")

def instance_label_budget() -> str:
    """The static-scenery label budget: full (as exported), instancers (c), static (class-only simulation).

    This exists to measure the M2 instance annotator's cost against the stage's labelled-uid count and to simulate
    the export change that would make that cost small. `full` is the host's default and matches the export;
    `instancers` releases the labels of the tree/furniture PointInstancers (uid_census.md variant c); `static`
    releases every class label outside /Sim, which is what a merged, class-only static export would charge for
    scenery (the actor pool roots, authored later under /Sim, keep their labels). Set it with
    `--instance-label-budget` on kit_host's command line or $VALDADA_INSTANCE_LABEL_BUDGET.
    """
    env = os.environ.get(INSTANCE_BUDGET_ENV, "").strip().lower()
    if env in INSTANCE_BUDGET_LEVELS:
        return env
    argv = sys.argv[1:]
    for i, arg in enumerate(argv):
        if arg == "--instance-label-budget" and i + 1 < len(argv):
            value = argv[i + 1].strip().lower()
            return value if value in INSTANCE_BUDGET_LEVELS else "full"
        if arg.startswith("--instance-label-budget="):
            value = arg.split("=", 1)[1].strip().lower()
            return value if value in INSTANCE_BUDGET_LEVELS else "full"
    return "full"

def _release_class_label(prim, *, can_remove: bool) -> str | None:
    """Remove one prim's class label in the current edit context; returns its class name (or None)."""
    label = class_label(prim)
    if not label:
        return None
    if can_remove:
        try:
            prim.RemoveAPI("SemanticsAPI")
        except Exception:                          # noqa: BLE001 - a referenced layer may resist; attrs still block
            pass
    for attr in list(prim.GetAttributes()):
        name = attr.GetName()
        if name.startswith("semantic:") and name.endswith((":params:semanticType", ":params:semanticData")):
            attr.Block()
    return label

def release_instance_labels(stage, level: str = "full", *, log=print) -> dict:
    """Release static-scenery labels down to `level`, in the session layer (the exported layers stay untouched).

    `instancers` releases the class labels authored on the PointInstancers under a tile's Trees and Furniture
    groups (uid_census.md variant c: 137,774 -> 17,633 stage uids, before the ground release). Their geometry stays,
    so the image is unchanged; only the uid table shrinks. `static` releases every class label outside /Sim, the
    simulated class-only static export (actor pool roots are authored later under /Sim and keep their per-actor
    uids). Returns the released label histogram and the stage's remaining uid count.
    """
    from pxr import Usd, UsdGeom

    level = str(level).lower()
    applied = {"level": level, "prims": 0, "labels": {}, "stuck": [], "uids_before": None, "uids_after": None}
    if level not in INSTANCE_BUDGET_LEVELS:
        log(f"budget     : unknown instance-label budget {level!r}; keeping every label")
        return applied
    if level == "full":
        log("budget     : full: keeping the export's static labels (the host default)")
        return applied
    before, _ = semantic_instances(stage)
    applied["uids_before"] = sum(before.values())
    can_remove = Usd.SchemaRegistry.IsAppliedAPISchema("SemanticsAPI")
    targets = []
    for prim in stage.Traverse():
        path = str(prim.GetPath())
        if level == "instancers":
            if (prim.IsA(UsdGeom.PointInstancer) and ("/Trees/" in path or "/Furniture/" in path)
                    and "/Prototypes/" not in path and class_label(prim)):
                targets.append(prim)
        elif level == "static":
            if not path.startswith("/Sim") and class_label(prim) is not None:
                targets.append(prim)
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for prim in targets:
            label = _release_class_label(prim, can_remove=can_remove)
            if label is None:
                continue
            applied["labels"][label] = applied["labels"].get(label, 0) + 1
            applied["prims"] += 1
            if class_label(prim) is not None:
                applied["stuck"].append(str(prim.GetPath()))
    after, _ = semantic_instances(stage)
    applied["uids_after"] = sum(after.values())
    log(f"budget     : {level}: released {applied['prims']} static label carriers "
        f"({', '.join(f'{k} {v}' for k, v in sorted(applied['labels'].items())) or 'none'}) in the session layer; "
        f"stage uids {applied['uids_before']:,} -> {applied['uids_after']:,}"
        + (f"; WARNING {len(applied['stuck'])} still labelled (first {applied['stuck'][:3]})"
           if applied["stuck"] else ""))
    return applied

def hello_with_renderer_ground_labels(client) -> None:
    """Point `client`'s hello at `ground_classes: "renderer"` (the --renderer-ground-labels opt-out).

    The core would otherwise fill (its default for omniverse) and ask depth with every semantic capture. Call this on
    the RendererClient before `link.start()`/the pump loop, e.g. from kit_host.py:
    `if scene_mod.renderer_ground_labels(): scene_mod.hello_with_renderer_ground_labels(client)`.
    """
    from valdrada_omni import protocol

    def send_hello() -> bool:
        params = protocol.hello_params(client.outputs, renderer=client.renderer, version=client.version,
                                       max_size=client.max_size, tier=client.tier, amodal=client.amodal,
                                       load_cameras=client.load_cameras)
        params["ground_classes"] = "renderer"
        ok = client.send(protocol.METHOD_HELLO, params)
        client.log(f"renderer: render.hello -> {client.host}:{client.port} ({', '.join(client.outputs)}; "
                   f"tier {client.tier}; ground_classes renderer)")
        return ok

    client.send_hello = send_hello

def fit_semantic_budget(stage, *, limit: int = SEMANTIC_UID_LIMIT, reserve: int = SEMANTIC_UID_RESERVE,
                        ground: bool = True, log=print) -> dict:
    """Release the labels of the classes that do not fit SyntheticData's uid space, biggest first, then the ground's.

    SdStageSemanticInstanceMapping allocates its uids in a uint16 space; when the stage needs more it logs "number of
    semantics is greater than the maximum number of uids", produces no label map, and the product's OGN graph then
    writes no annotator data at all. Rather than lose rgb, depth and semantic together, the classes that overflow the
    table lose their labels (they render as class 0, unlabelled) and keep their geometry. The 24-tile scene drops
    roof_structure (the rooftop AC/vent instances, 90,092 of 135,376). Removals are authored in the session layer, so
    the exported stage is untouched.

    `ground` then calls release_ground_labels(), which gives the core the ground's classes (proposal section 4.3;
    default, see renderer_ground_labels()). Returns the uid pass and, under "ground_labels", that pass's result.
    """
    from pxr import Usd

    counts, carriers = semantic_instances(stage)
    total = sum(counts.values())
    budget = int(limit) - int(reserve)
    applied = {"total": total, "limit": int(limit), "budget": budget, "released": {}, "estimate": total}
    if total <= budget:
        log(f"semantic   : {total:,} semantic instances fit the {limit:,}-uid table")
    else:
        released = {}
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            for name, count in sorted(counts.items(), key=lambda kv: -kv[1]):
                if total <= budget:
                    break
                prims = carriers.get(name) or []
                for prim in prims:
                    if Usd.SchemaRegistry.IsAppliedAPISchema("SemanticsAPI"):
                        try:
                            prim.RemoveAPI("SemanticsAPI")
                        except Exception:                  # noqa: BLE001 - API removal is best effort
                            pass
                    for attr in list(prim.GetAttributes()):
                        attr_name = attr.GetName()
                        if attr_name.startswith("semantic:") and attr_name.endswith((":params:semanticType",
                                                                                    ":params:semanticData")):
                            attr.Block()
                # a carrier that still carries the label was not released by RemoveAPI (a referenced layer may
                # resist): deactivate it instead, so the uid table really shrinks.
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
    if ground:
        applied["ground_labels"] = release_ground_labels(stage, log=log)
    return applied


def setup_look(stage, *, repo: Path | None = None, log=print, env: bool = False) -> dict:
    """The look of load_scene.py setup_look (sun, Kit-created sky dome, RTX settings; not the AA / DLSS keys, see kit_host).

    env=False is the M0-M2 look exactly (one static sun, one sky EXR). env=True leaves the sun/dome values to
    valdrada_omni.env.EnvApplier (which applies the day preset on start-up and every preset/night/look change); the
    dome prim and the ACES/AA/AO settings are still created here, and the day texture is set so the warm-up render
    compiles it.
    """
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
        log(f"look       : sky EXR not found ({sky}); plain dome light (run tools/usd/sky_presets.py)")
        dome.GetIntensityAttr().Set(2.0)
        applied["sky"] = None
    if not env:
        dome.GetColorAttr().Set(Gf.Vec3f(1.0, 0.93, 0.82))

    sun = stage.GetPrimAtPath("/Sun")
    if sun and not env:
        light = UsdLux.DistantLight(sun)
        light.GetIntensityAttr().Set(3.0)
        light.GetExposureAttr().Set(8.3)
        light.GetAngleAttr().Set(1.2)
        light.GetColorAttr().Set(Gf.Vec3f(1.0, 0.92, 0.80))
        applied["sun"] = str(sun.GetPath())
    elif not sun:
        log("look       : no /Sun prim in the stage (compose_scene.py writes one)")
    else:
        applied["sun"] = "env.py preset"

    settings = {
        "/rtx/post/tonemap/op": 6,            # ACES
        "/rtx/ambientOcclusion/enabled": True,
        "/rtx/ambientOcclusion/rayLength": 150.0,
        "/rtx/fog/enabled": False,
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
    log(f"look       : sun={applied.get('sun')} sky={applied.get('sky')} tonemap=6"
        + (" (env presets own sun/dome values)" if env else ""))
    return applied
