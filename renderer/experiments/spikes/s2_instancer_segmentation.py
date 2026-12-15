#!/usr/bin/env python3
"""Spike S2 (docs/specs/omniverse-renderer-proposal.md sections 4.2 and 8.1): does Replicator segment point-instanced props?

One tile (2_-6) with its roof clutter, trees and street furniture is written in four layouts and rendered headless in
Isaac Sim 4.5; the semantic and instance-id segmentation of each is compared with a geometric ground truth (the pixels whose
depth changes when the prop group is hidden) and with layout D (correct by construction).

    A  current export: PointInstancers, prototypes outside the instancer (roof: `class` prims in /Tile/_Prototypes; trees
       and furniture: `def` prims under <root>/Prototypes referencing the model layers), labels on instancer and prototypes
    B  PointInstancers with each prototype as a child prim of its instancer (Replicator's own `population._point_instance`
       layout), labels on instancer and prototype children
    C  native instancing: one Xform per instance, `instanceable = true`, referencing the model, label on the instance root
    D  plain per-instance references (no instancing), label on the instance root

Steps (from the repo root):

    # 1. write the layouts and stages under out/spikes/s2 (host, usd-core)
    ~/.local/bin/uv run --no-config --no-project --with usd-core --with numpy \
        python renderer/experiments/spikes/s2_instancer_segmentation.py build
    # 2. render each layout in its own container (host, stdlib only; samples GPU memory of the Kit process with nvidia-smi).
    #    A suffix `_fsd1` / `_fsd0` forces the Fabric Scene Delegate on / off for that run.
    python3 renderer/experiments/spikes/s2_instancer_segmentation.py run A B C D
    # 3. compare (host)
    ~/.local/bin/uv run --no-config --no-project --with numpy --with pillow \
        python renderer/experiments/spikes/s2_instancer_segmentation.py analyze

`render <layout>` is the Kit side (run by `run` inside the valdrada-omniverse:4.5.0 container).
"""
import json
import os
import sys
import time

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
OUT = os.path.join(REPO, "out", "spikes", "s2")
USD = os.path.join(REPO, "out", "usd")
TILE = "2_-6"
TILE_PRIM = "/World/Tiles/T2_n6"
ORIGIN = (1024.0, 0.0, -3072.0)
RES = (1280, 720)
GT_SUBFRAMES = 8  # ground-truth depth passes: enough subframes to average the stochastic alpha-test resolve of foliage
LAYOUTS = ("A", "B", "C", "D", "E")
LABEL_API = "SemanticsAPI:Semantics"

# segRender.js POOL_EXACT classes (proposal 4.1) for the furniture_to_usd.py instancer names
FURN_CLASS = {
    "LampCobra": "street_light", "Hydrant": "hydrant", "SignalMast": "traffic_signal", "SignalPed": "pedestrian_signal",
    "StreetSign": "street_sign", "SignPole": "street_sign", "BusShelter": "bus_shelter", "Newsstand": "bus_shelter",
    "Foodcart": "bus_shelter", "Subway": "subway_entrance", "Scaffold": "scaffold", "ViaductPier": "scaffold",
    "Awning": "building_appurtenance", "Stoop": "building_appurtenance", "FireEscape": "building_appurtenance",
    "Standpipe": "building_appurtenance",
}
# groups scored by the spike: the classes that count as right, and the prims hidden for the depth ground truth
GROUPS = {
    "roof": {"classes": ["roof_structure", "rooftop_equipment"]},
    "trees": {"classes": ["vegetation"]},
    "lamps": {"classes": ["street_light"]},
    "hydrants": {"classes": ["hydrant"]},
}


def group_paths(layout):
    roof = TILE_PRIM + ("/RoofClutter" if layout in ("A", "E") else "/RoofS2")
    return {"roof": [roof], "trees": [TILE_PRIM + "/Trees"], "lamps": [TILE_PRIM + "/Furniture/LampCobra"],
            "hydrants": [TILE_PRIM + "/Furniture/Hydrant"]}


# ----------------------------------------------------------------------------------------------------------- build
def build():
    import numpy as np
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdUtils

    os.makedirs(OUT, exist_ok=True)

    def label(spec, cls):
        """Same authoring as export/label_semantics.py, on an Sdf prim spec."""
        op = spec.GetInfo("apiSchemas") if spec.HasInfo("apiSchemas") else Sdf.TokenListOp()
        items = list(op.prependedItems)
        if LABEL_API not in items:
            items.append(LABEL_API)
            op.prependedItems = items
            spec.SetInfo("apiSchemas", op)
        for name, value in (("semanticType", "class"), ("semanticData", cls)):
            n = "semantic:Semantics:params:" + name
            a = spec.attributes[n] if n in spec.attributes else Sdf.AttributeSpec(
                spec, n, Sdf.ValueTypeNames.String, Sdf.VariabilityVarying, declaresCustom=True)
            a.default = value

    def rebase(src_dir, dst_dir):
        def fn(p):
            if not p or os.path.isabs(p) or "://" in p:
                return p
            return os.path.relpath(os.path.normpath(os.path.join(src_dir, p)), dst_dir)
        return fn

    def refs_of(layer, path):
        spec = layer.GetPrimAtPath(path)
        return list(spec.referenceList.GetAddedOrExplicitItems())

    def rebased_refs(refs, src_dir, dst_dir):
        f = rebase(src_dir, dst_dir)
        return [Sdf.Reference(f(r.assetPath) if r.assetPath else "", r.primPath) for r in refs]

    def new_layer(path, root, kind="Xform"):
        if os.path.exists(path):
            os.remove(path)
        lay = Sdf.Layer.CreateNew(path)
        lay.defaultPrim = root
        lay.pseudoRoot.SetInfo("metersPerUnit", 1.0)
        lay.pseudoRoot.SetInfo("upAxis", "Y")
        Sdf.PrimSpec(lay, root, Sdf.SpecifierDef, kind)
        return lay

    def set_matrix(spec, m):
        a = Sdf.AttributeSpec(spec, "xformOp:transform", Sdf.ValueTypeNames.Matrix4d)
        a.default = m
        o = Sdf.AttributeSpec(spec, "xformOpOrder", Sdf.ValueTypeNames.TokenArray, Sdf.VariabilityUniform)
        o.default = ["xformOp:transform"]

    def instancers(stage, root):
        """[(name, PointInstancer, [prototype paths], [matrices], [protoIndices], local matrix)] in stage order."""
        out = []
        for p in stage.GetPrimAtPath(root).GetChildren():
            if not p.IsA(UsdGeom.PointInstancer):
                continue
            pi = UsdGeom.PointInstancer(p)
            t = Usd.TimeCode.Default()
            mats = pi.ComputeInstanceTransformsAtTime(t, t)
            idx = list(pi.GetProtoIndicesAttr().Get())
            out.append((p.GetName(), pi, list(pi.GetPrototypesRel().GetTargets()), list(mats), idx,
                        UsdGeom.Xformable(p).GetLocalTransformation()))
        return out

    # ---- sources: a snapshot under out/spikes/s2/src (asset paths rebased to out/usd), so that later reruns of the
    # exporters or of label_semantics.py do not change the experiment; `build --resnapshot` refreshes it
    def snapshot(sub):
        s = os.path.join(USD, sub, TILE + ".usda")
        d = os.path.join(OUT, "src", sub)
        dst = os.path.join(d, TILE + ".usda")
        if os.path.exists(dst) and "--resnapshot" not in sys.argv:
            return dst
        os.makedirs(d, exist_ok=True)
        if os.path.exists(dst):
            os.remove(dst)
        lay = Sdf.Layer.CreateNew(dst)
        lay.TransferContent(Sdf.Layer.FindOrOpen(s))
        UsdUtils.ModifyAssetPaths(lay, rebase(os.path.dirname(s), d))
        lay.Save()
        return dst

    tile_path = snapshot("city")
    trees_path = snapshot("trees")
    furn_path = snapshot("furn")
    tile_layer = Sdf.Layer.FindOrOpen(tile_path)
    tile_stage = Usd.Stage.Open(tile_path, Usd.Stage.LoadNone)
    src = {
        "trees": (Sdf.Layer.FindOrOpen(trees_path), Usd.Stage.Open(trees_path), "/Trees", os.path.dirname(trees_path)),
        "furn": (Sdf.Layer.FindOrOpen(furn_path), Usd.Stage.Open(furn_path), "/Furniture", os.path.dirname(furn_path)),
    }

    def cls_of(kind, name):
        return "vegetation" if kind == "trees" else FURN_CLASS.get(name, "street_furniture")

    # ---- roof prototype models: /Roof/P_<kind> with its own Looks (a referenced prim must contain its materials)
    models_dir = os.path.join(OUT, "models")
    os.makedirs(models_dir, exist_ok=True)
    roof_model = os.path.join(models_dir, "roof.usda")
    ml = new_layer(roof_model, "Roof")
    for p in tile_stage.GetPrimAtPath("/Tile/_Prototypes").GetAllChildren():
        dst = Sdf.Path("/Roof").AppendChild(p.GetName())
        Sdf.PrimSpec(ml.GetPrimAtPath("/Roof"), p.GetName(), Sdf.SpecifierDef, "Xform")
        Sdf.PrimSpec(ml.GetPrimAtPath(dst), "Looks", Sdf.SpecifierDef, "Scope")
        for c in p.GetAllChildren():
            Sdf.CopySpec(tile_layer, c.GetPath(), ml, dst.AppendChild(c.GetName()))
        for c in Usd.PrimRange(p, Usd.PrimAllPrimsPredicate):  # the prototypes are `class` prims: include abstract
            rel = c.GetRelationship("material:binding")
            if not rel:
                continue
            mats = []
            for t in rel.GetTargets():
                md = dst.AppendChild("Looks").AppendChild(t.name)
                if not ml.GetPrimAtPath(md):
                    Sdf.CopySpec(tile_layer, t, ml, md)
                mats.append(md)
            rs = ml.GetPrimAtPath(dst.AppendPath(c.GetPath().MakeRelativePath(p.GetPath()))).relationships["material:binding"]
            rs.targetPathList.ClearEdits()
            rs.targetPathList.explicitItems = mats
    UsdUtils.ModifyAssetPaths(ml, rebase(os.path.dirname(tile_path), models_dir))
    ml.Save()
    roof_inst = instancers(tile_stage, "/Tile/RoofClutter")
    write_cameras()

    sizes = {}
    for L in LAYOUTS:
        d = os.path.join(OUT, "layouts", L)
        os.makedirs(d, exist_ok=True)
        files = {}
        # ---- trees and furniture
        for kind, (lay, st, root, sdir) in src.items():
            path = os.path.join(d, kind + ".usda")
            files[kind] = path
            if L in ("A", "E"):  # the current export, labelled the way label_semantics.py labels the roof clutter
                if os.path.exists(path):
                    os.remove(path)
                nl = Sdf.Layer.CreateNew(path)
                nl.TransferContent(lay)
                UsdUtils.ModifyAssetPaths(nl, rebase(sdir, d))
                for name, pi, protos, *_ in instancers(st, root):
                    label(nl.GetPrimAtPath(pi.GetPath()), cls_of(kind, name))
                    for t in protos:
                        label(nl.GetPrimAtPath(t), cls_of(kind, name))
                nl.Save()
                continue
            nl = new_layer(path, root.strip("/"))
            for name, pi, protos, mats, idx, local in instancers(st, root):
                cls = cls_of(kind, name)
                ipath = pi.GetPath()
                if L == "B":
                    Sdf.CopySpec(lay, ipath, nl, ipath)
                    spec = nl.GetPrimAtPath(ipath)
                    label(spec, cls)
                    kids = []
                    for t in protos:
                        ps = Sdf.PrimSpec(spec, t.name, Sdf.SpecifierDef, "Xform")
                        ps.referenceList.prependedItems = rebased_refs(refs_of(lay, t), sdir, d)
                        label(ps, cls)
                        kids.append(ps.path)
                    r = spec.relationships["prototypes"]
                    r.targetPathList.ClearEdits()
                    r.targetPathList.explicitItems = kids
                    continue
                g = Sdf.PrimSpec(nl.GetPrimAtPath(root), name, Sdf.SpecifierDef, "Xform")
                if local != Gf.Matrix4d(1):
                    set_matrix(g, local)
                prefs = [rebased_refs(refs_of(lay, t), sdir, d) for t in protos]
                for i, (m, k) in enumerate(zip(mats, idx)):
                    s = Sdf.PrimSpec(g, "I%05d" % i, Sdf.SpecifierDef, "Xform")
                    s.referenceList.prependedItems = prefs[k]
                    set_matrix(s, m)
                    if L == "C":
                        s.instanceable = True
                    label(s, cls)
            nl.Save()
        # ---- roof clutter (A and E keep the tile's own /Tile/RoofClutter; E with its prototypes written as `def`)
        if L == "E":
            city = os.path.join(d, "city.usda")
            if os.path.exists(city):
                os.remove(city)
            nl = Sdf.Layer.CreateNew(city)
            nl.TransferContent(tile_layer)
            UsdUtils.ModifyAssetPaths(nl, rebase(os.path.dirname(tile_path), d))
            n = 0
            for ps in nl.GetPrimAtPath("/Tile/_Prototypes").GetAllChildren() if hasattr(nl.GetPrimAtPath("/Tile/_Prototypes"), "GetAllChildren") else nl.GetPrimAtPath("/Tile/_Prototypes").nameChildren.values():
                if ps.specifier == Sdf.SpecifierClass:
                    ps.specifier = Sdf.SpecifierDef
                    n += 1
            nl.Save()
            print("E: %d roof prototypes class -> def" % n)
        if L not in ("A", "E"):
            path = os.path.join(d, "roof.usda")
            files["roof"] = path
            nl = new_layer(path, "RoofS2")
            model = os.path.relpath(roof_model, d)
            for name, pi, protos, mats, idx, local in roof_inst:
                if L == "B":
                    dst = Sdf.Path("/RoofS2").AppendChild(name)
                    Sdf.CopySpec(tile_layer, pi.GetPath(), nl, dst)
                    spec = nl.GetPrimAtPath(dst)
                    label(spec, "roof_structure")
                    kids = []
                    for t in protos:
                        ps = Sdf.PrimSpec(spec, t.name, Sdf.SpecifierDef, "Xform")
                        ps.referenceList.prependedItems = [Sdf.Reference(model, Sdf.Path("/Roof").AppendChild(t.name))]
                        label(ps, "roof_structure")
                        kids.append(ps.path)
                    r = spec.relationships["prototypes"]
                    r.targetPathList.ClearEdits()
                    r.targetPathList.explicitItems = kids
                    continue
                g = Sdf.PrimSpec(nl.GetPrimAtPath("/RoofS2"), name, Sdf.SpecifierDef, "Xform")
                if local != Gf.Matrix4d(1):
                    set_matrix(g, local)
                prefs = [[Sdf.Reference(model, Sdf.Path("/Roof").AppendChild(t.name))] for t in protos]
                for i, (m, k) in enumerate(zip(mats, idx)):
                    s = Sdf.PrimSpec(g, "I%05d" % i, Sdf.SpecifierDef, "Xform")
                    s.referenceList.prependedItems = prefs[k]
                    set_matrix(s, m)
                    if L == "C":
                        s.instanceable = True
                    label(s, "roof_structure")
            nl.Save()
        # ---- file sizes: text as written, crate as usd-core writes it (size only; Kit 106.5 reads older crate versions)
        sz = {}
        for k, p in files.items():
            c = os.path.join(d, k + ".usdc")
            Sdf.Layer.FindOrOpen(p).Export(c)
            sz[k] = {"usda": os.path.getsize(p), "usdc": os.path.getsize(c)}
            os.remove(c)
        if L in ("A", "E"):  # the roof clutter of A lives in the tile layer: count the RoofClutter + _Prototypes text of it
            txt = open(tile_path).read()
            sz["roof"] = {"usda": len(txt) - txt.index('    def Scope "_Prototypes"') - (len(txt) - txt.rindex("\n}")),
                          "usdc": None, "note": "share of the tile layer text (/Tile/_Prototypes + /Tile/RoofClutter)"}
        sizes[L] = sz
        write_stage(L)
    json.dump(sizes, open(os.path.join(OUT, "sizes.json"), "w"), indent=1)
    print("layer sizes", json.dumps(sizes, indent=1))


def write_stage(L):
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux

    path = os.path.join(OUT, "stage_%s.usda" % L)
    if os.path.exists(path):
        os.remove(path)
    st = Usd.Stage.CreateNew(path)
    st.GetRootLayer().subLayerPaths.append("./cameras.usda")
    UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(st, 1.0)
    w = UsdGeom.Xform.Define(st, "/World")
    st.SetDefaultPrim(w.GetPrim())
    UsdGeom.Xform.Define(st, "/World/Tiles")
    t = UsdGeom.Xform.Define(st, TILE_PRIM)
    t.GetPrim().GetReferences().AddReference(("./layouts/E/city.usda" if L == "E" else "./src/city/%s.usda" % TILE))
    t.AddTranslateOp().Set(Gf.Vec3d(*ORIGIN))
    for kind, prim in (("trees", "Trees"), ("furn", "Furniture")):
        st.OverridePrim(TILE_PRIM + "/" + prim).GetReferences().AddReference("./layouts/%s/%s.usda" % (L, kind))
    if L not in ("A", "E"):
        st.OverridePrim(TILE_PRIM + "/RoofClutter").SetActive(False)
        UsdGeom.Xform.Define(st, TILE_PRIM + "/RoofS2").GetPrim().GetReferences().AddReference("./layouts/%s/roof.usda" % L)
    sun = UsdLux.DistantLight.Define(st, "/Sun")
    sun.GetIntensityAttr().Set(3.0)
    sun.GetExposureAttr().Set(8.3)
    sun.GetAngleAttr().Set(1.2)
    sun.AddRotateXYZOp().Set(Gf.Vec3f(-50, 30, 0))
    st.GetRootLayer().Save()


# Cameras (world metres, x east, y up, z south). `air`: oblique view over roofs and street trees; `street`: along a
# street with lamps, trees and hydrants. Chosen from the preview renders of the candidates below.
CAMERAS = {
    "air": ((960.0, 140.0, -2780.0), (1100.0, 5.0, -2950.0), 18.0),  # compose_scene.py's /Cam
    "street": ((1075.0, 14.0, -2650.0), (1080.0, 4.0, -2900.0), 18.0),  # Amsterdam Ave, lower than load_scene's /Cam2
}


def write_cameras():
    from pxr import Gf, Usd, UsdGeom

    path = os.path.join(OUT, "cameras.usda")
    if os.path.exists(path):
        os.remove(path)
    st = Usd.Stage.CreateNew(path)
    UsdGeom.Scope.Define(st, "/Cams")
    for name, (eye, at, focal) in CAMERAS.items():
        c = UsdGeom.Camera.Define(st, "/Cams/" + name)
        c.GetClippingRangeAttr().Set(Gf.Vec2f(0.3, 5000))
        c.GetFocalLengthAttr().Set(focal)
        c.GetHorizontalApertureAttr().Set(20.955)
        c.GetVerticalApertureAttr().Set(20.955 * RES[1] / RES[0])
        c.AddTransformOp().Set(Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*at), Gf.Vec3d(0, 1, 0)).GetInverse())
    st.GetRootLayer().Save()


# ------------------------------------------------------------------------------------------------------------- run
# One Kit process per layout: install Xvfb (the full experience needs a window; there is no X server in the image),
# start it, then the GUI experience with this file as --exec script.
KIT_CMD = (
    "apt-get update -qq >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xvfb >/dev/null 2>&1; "
    "Xvfb :99 -screen 0 1280x720x24 -nolisten tcp >/tmp/xvfb.log 2>&1 & sleep 3; export DISPLAY=:99; "
    "mkdir -p /opt/ov/config; printf '[paths]\\ndata_root = \"/opt/ov/data\"\\ncache_root = \"/opt/ov/cache\"\\n"
    "logs_root = \"/opt/ov/logs\"\\n' > /opt/ov/config/omniverse.toml; export OMNI_CONFIG_PATH=/opt/ov/config; "
    "exec timeout 2400 /opt/isaac/bin/isaacsim isaacsim.exp.full --exec /workspace/valdrada/renderer/"
    "experiments/spikes/s2_instancer_segmentation.py")
def run(layouts):
    import random
    import subprocess
    import threading

    for i, L in enumerate(layouts):
        rd = os.path.join(OUT, "runs", L)
        os.makedirs(rd, exist_ok=True)
        for f in ("phase.txt", "metrics.json", "gpu.json"):
            if os.path.exists(os.path.join(rd, f)):
                os.remove(os.path.join(rd, f))
        if i == 0 and os.environ.get("S2_STAGGER", "1") == "1":
            time.sleep(random.uniform(0, 90))  # do not compile the shared shader cache together with other Kit processes
        name = "s2-%s-%d" % (L.lower().replace("_", "-"), os.getpid())
        cmd = ["docker", "run", "-d", "--name", name, "--runtime", "nvidia", "--ipc", "host", "--shm-size", "8g",
               "-e", "NVIDIA_DRIVER_CAPABILITIES=all", "-e", "OMNI_KIT_ACCEPT_EULA=YES", "-e", "OMNI_KIT_ALLOW_ROOT=1",
               "-e", "S2_LAYOUT=" + L, "-e", "DISPLAY=:99",
               "-v", "%s:/workspace/valdrada" % REPO, "-v", "valdrada-omniverse_omni-cache:/opt/ov",
               "--entrypoint", "bash", "valdrada-omniverse:4.5.0", "-c", KIT_CMD]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
        pid = int(subprocess.run(["docker", "inspect", "-f", "{{.State.Pid}}", name], capture_output=True,
                                 text=True).stdout.strip())
        samples, stop = [], threading.Event()

        def tree(root):
            kids = {}
            for p in os.listdir("/proc"):
                if p.isdigit():
                    try:
                        pp = int(open("/proc/%s/stat" % p).read().rsplit(")", 1)[1].split()[1])
                    except (OSError, IndexError, ValueError):
                        continue
                    kids.setdefault(pp, []).append(int(p))
            out, todo = set(), [root]
            while todo:
                q = todo.pop()
                out.add(q)
                todo += kids.get(q, [])
            return out

        def sample():
            while not stop.is_set():
                try:
                    phase = open(os.path.join(rd, "phase.txt")).read().strip()
                except OSError:
                    phase = "start"
                q = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                                   capture_output=True, text=True).stdout
                pids = tree(pid)
                gpu = sum(int(l.split(",")[1]) for l in q.splitlines() if l.strip() and int(l.split(",")[0]) in pids)
                rss = 0
                for p in pids:
                    try:
                        rss += int([l for l in open("/proc/%d/status" % p) if l.startswith("VmRSS")][0].split()[1])
                    except (OSError, IndexError):
                        pass
                samples.append({"t": time.time(), "phase": phase, "gpu_mib": gpu, "rss_mib": rss // 1024})
                stop.wait(0.5)

        th = threading.Thread(target=sample, daemon=True)
        th.start()
        t0 = time.time()
        log = open(os.path.join(rd, "kit.log"), "w")
        follow = subprocess.Popen(["docker", "logs", "-f", name], stdout=log, stderr=subprocess.STDOUT)
        code = subprocess.run(["docker", "wait", name], capture_output=True, text=True).stdout.strip()
        follow.wait(30)
        log.close()
        stop.set()
        th.join()
        subprocess.run(["docker", "rm", name], stdout=subprocess.DEVNULL)
        peak = {}
        for s in samples:
            k = peak.setdefault(s["phase"], {"gpu_mib": 0, "rss_mib": 0})
            k["gpu_mib"] = max(k["gpu_mib"], s["gpu_mib"])
            k["rss_mib"] = max(k["rss_mib"], s["rss_mib"])
        json.dump({"exit": code, "wall_s": round(time.time() - t0, 1), "peak_by_phase": peak, "samples": samples},
                  open(os.path.join(rd, "gpu.json"), "w"))
        print(L, "exit", code, "wall %.0f s" % (time.time() - t0), json.dumps(peak), flush=True)


# ---------------------------------------------------------------------------------------------------------- render
def render(layout):
    """Kit side: run inside `isaacsim isaacsim.exp.full --exec <this file>` with DISPLAY on an Xvfb server.

    Why the full experience and not SimulationApp: in this image a RenderProduct created from the Python experience (no
    viewport, `--no-window`) never produces a frame — the first `rep.orchestrator.step()` blocks inside `app.update()` at
    the C level and holds the GIL (see docs/reports/s2_report.md, "Rendering pipeline"). With a viewport (the full experience under
    Xvfb) the first step returns after the material/shader compile and every later step is a normal frame.
    """
    import asyncio
    asyncio.ensure_future(_render_main(layout))


async def _render_main(layout):
    import asyncio
    import numpy as np
    import omni.kit.app
    import omni.usd
    import carb.settings
    from isaacsim.core.utils.stage import is_stage_loading
    from PIL import Image
    from pxr import Usd, UsdGeom, UsdLux

    L = layout.split("_")[0]
    rd = os.path.join(OUT, "runs", layout)
    os.makedirs(rd, exist_ok=True)
    metrics = {"layout": layout, "stage": "stage_%s.usda" % L}

    def phase(p):
        open(os.path.join(rd, "phase.txt"), "w").write(p)
        print("S2 PHASE", p, flush=True)

    def rss():
        d = {l.split(":")[0]: int(l.split()[1]) // 1024 for l in open("/proc/self/status") if l.startswith(("VmRSS", "VmHWM"))}
        return {"rss_mib": d["VmRSS"], "hwm_mib": d["VmHWM"]}

    def save():
        json.dump(metrics, open(os.path.join(rd, "metrics.json"), "w"), indent=1)

    import omni.replicator.core as rep

    app = omni.kit.app.get_app()
    t_app = time.perf_counter()
    for _ in range(20):
        await app.next_update_async()
    metrics["app_start_s"] = round(time.perf_counter() - t_app, 2)
    cs = carb.settings.get_settings()
    metrics["settings"] = {k: cs.get(k) for k in ("/app/useFabricSceneDelegate", "/syntheticdata/sensors/skipPointInstancerParsing",
                                                  "/rtx/post/aa/op", "/rtx/rendermode", "/renderer/multiGpu/enabled",
                                                  "/rtx/materialDb/syncLoads")}
    phase("empty")
    await asyncio.sleep(3)
    metrics["mem_empty"] = rss()

    ctx = omni.usd.get_context()
    t = time.perf_counter()
    ok = await ctx.open_stage_async(os.path.join(OUT, "stage_%s.usda" % L))
    metrics["open_stage_s"] = round(time.perf_counter() - t, 2)
    n = 0
    while (is_stage_loading() or n < 5) and n < 100000:
        await app.next_update_async()
        n += 1
    metrics["load_s"] = round(time.perf_counter() - t, 2)
    metrics["load_updates"] = n
    st = ctx.get_stage()
    metrics["open_ok"] = bool(ok)
    metrics["prims"] = sum(1 for _ in st.Traverse())
    metrics["prims_with_proxies"] = sum(1 for _ in Usd.PrimRange(st.GetPseudoRoot(), Usd.TraverseInstanceProxies()))
    metrics["instances"] = sum(1 for p in st.Traverse() if p.IsInstance())
    metrics["prototypes_native"] = len(st.GetPrototypes())
    UsdLux.DomeLight.Define(st, "/Env").GetIntensityAttr().Set(1000.0)
    phase("loaded")
    await asyncio.sleep(3)
    metrics["mem_loaded"] = rss()
    save()

    # viewport first (the render loop needs one, see the docstring), then one render product per camera
    from omni.kit.viewport.utility import get_active_viewport
    cams = list(CAMERAS)
    vp = get_active_viewport()
    if vp:
        vp.camera_path = "/Cams/" + cams[0]
    for _ in range(10):
        await app.next_update_async()
    t = time.perf_counter()
    rps = {c: rep.create.render_product("/Cams/" + c, RES) for c in cams}
    names = {"rgb": None, "semantic_segmentation": {"colorize": False}, "instance_id_segmentation": {"colorize": False},
             "instance_segmentation": {"colorize": False}, "distance_to_image_plane": None}
    ann = {}
    for c, rp in rps.items():
        ann[c] = {}
        for nm, ip in names.items():
            a = rep.AnnotatorRegistry.get_annotator(nm, init_params=ip) if ip else rep.AnnotatorRegistry.get_annotator(nm)
            a.attach(rp)
            ann[c][nm] = a

    def valid():
        for c in cams:
            d = np.asarray(ann[c]["semantic_segmentation"].get_data()["data"])
            if d.ndim != 2 or d.shape[0] != RES[1]:
                return False
        return True

    steps, first = 0, None
    while steps < 40:
        t = time.perf_counter()
        await rep.orchestrator.step_async(rt_subframes=1)
        steps += 1
        if first is None and valid():
            first = time.perf_counter() - t
            break
    metrics["first_frame_s"] = round(first or 0.0, 2)
    metrics["first_frame_steps"] = steps
    print("S2 first frame", metrics["first_frame_s"], "s after", steps, "step(s)", flush=True)
    for _ in range(20):  # settle textures/materials
        await app.next_update_async()
    times = []
    for _ in range(12):
        t = time.perf_counter()
        await rep.orchestrator.step_async(rt_subframes=1)
        times.append(time.perf_counter() - t)
    times = sorted(times[2:])
    metrics["frame_ms"] = {"median": round(1000 * times[len(times) // 2], 1), "max": round(1000 * times[-1], 1),
                           "n": len(times), "cameras": len(cams), "rt_subframes": 1}
    phase("rendered")
    await asyncio.sleep(3)
    metrics["mem_rendered"] = rss()
    save()

    for c in cams:
        a = ann[c]
        rgb = np.asarray(a["rgb"].get_data())
        Image.fromarray(np.ascontiguousarray(rgb[..., :3]).astype("uint8")).save(os.path.join(rd, c + "_rgb.png"))
        sem = a["semantic_segmentation"].get_data()
        iid = a["instance_id_segmentation"].get_data()
        ins = a["instance_segmentation"].get_data()
        depth = np.asarray(a["distance_to_image_plane"].get_data()).astype(np.float32).reshape(RES[1], RES[0])
        np.savez_compressed(os.path.join(rd, c + "_seg.npz"),
                            sem=np.asarray(sem["data"]).astype(np.uint32).squeeze(),
                            iid=np.asarray(iid["data"]).astype(np.uint32).squeeze(),
                            ins=np.asarray(ins["data"]).astype(np.uint32).squeeze(), depth=depth.squeeze())
        json.dump({"sem": {str(k): v for k, v in sem["info"]["idToLabels"].items()},
                   "iid": {str(k): v for k, v in iid["info"]["idToLabels"].items()},
                   "ins": {str(k): v for k, v in ins["info"]["idToLabels"].items()},
                   "ins_sem": {str(k): v for k, v in ins["info"].get("idToSemantics", {}).items()}},
                  open(os.path.join(rd, c + "_labels.json"), "w"))

    # geometric ground truth: the pixels whose depth changes when a prop group is hidden. Temporal anti-aliasing
    # (DLSS/TAA jitter) makes foliage-edge depth differ between two otherwise identical frames, which would show up as
    # hundreds of false prop pixels, so AA is switched off for this pass and the noise floor is measured explicitly.
    phase("gt")
    aa = cs.get("/rtx/post/aa/op")
    cs.set("/rtx/post/aa/op", 0)
    for _ in range(2):
        await rep.orchestrator.step_async(rt_subframes=GT_SUBFRAMES)
    gt = {c: {} for c in cams}

    def depth(c):
        return np.asarray(ann[c]["distance_to_image_plane"].get_data()).astype(np.float32).reshape(RES[1], RES[0])

    base = {c: depth(c) for c in cams}
    await rep.orchestrator.step_async(rt_subframes=GT_SUBFRAMES)  # nothing changed: this is the noise floor
    for c in cams:
        d2 = depth(c)
        fin = np.isfinite(base[c]) & np.isfinite(d2)
        changed = fin & (np.abs(d2 - base[c]) > 0.01)
        metrics.setdefault("gt_noise_px", {})[c] = int(changed.sum())
    for g, paths in group_paths(L).items():
        prims = [st.GetPrimAtPath(p) for p in paths]
        for p in prims:
            UsdGeom.Imageable(p).MakeInvisible()
        for _ in range(2):
            await rep.orchestrator.step_async(rt_subframes=GT_SUBFRAMES)
        for c in cams:
            hid, b = depth(c), base[c]
            fin_b, fin_h = np.isfinite(b) & (b > 0), np.isfinite(hid) & (hid > 0)
            gt[c][g] = (fin_b & (~fin_h | (hid - b > np.maximum(0.05, 0.002 * b))))
        for p in prims:
            UsdGeom.Imageable(p).MakeVisible()
        await rep.orchestrator.step_async(rt_subframes=GT_SUBFRAMES)
    await rep.orchestrator.step_async(rt_subframes=GT_SUBFRAMES)
    for c in cams:
        back = depth(c)
        same = np.isclose(back, base[c], atol=1e-3) | (~np.isfinite(back) & ~np.isfinite(base[c]))
        metrics.setdefault("gt_restore_equal", {})[c] = round(float(same.mean()), 6)
        np.savez_compressed(os.path.join(rd, c + "_gt.npz"), **{g: m for g, m in gt[c].items()})
    if aa is not None:
        cs.set("/rtx/post/aa/op", aa)
    metrics["mem_end"] = rss()
    metrics["total_s"] = round(time.perf_counter() - t_app, 1)
    save()
    phase("done")
    print("S2 METRICS", json.dumps(metrics), flush=True)
    import threading
    threading.Timer(15, lambda: os._exit(0)).start()  # post_quit alone has been seen to leave Kit running
    omni.kit.app.get_app().post_quit(0)


# --------------------------------------------------------------------------------------------------------- analyze
def analyze(layouts):
    import numpy as np
    from PIL import Image

    runs = layouts or sorted(d for d in os.listdir(os.path.join(OUT, "runs")) if os.path.exists(os.path.join(OUT, "runs", d, "metrics.json")))
    palette = {"roof": (255, 140, 0), "trees": (40, 200, 60), "lamps": (240, 240, 0), "hydrants": (255, 0, 0)}

    def classes_of(lbl):
        v = lbl.get("class", "") if isinstance(lbl, dict) else str(lbl)
        return {s.strip() for s in v.split(",") if s.strip()}

    def load(r, c):
        d = os.path.join(OUT, "runs", r)
        z = np.load(os.path.join(d, c + "_seg.npz"))
        lab = json.load(open(os.path.join(d, c + "_labels.json")))
        gt = np.load(os.path.join(d, c + "_gt.npz"))
        return z, lab, gt

    def group_mask(z, lab, g):
        ids = [int(k) for k, v in lab["sem"].items() if classes_of(v) & set(GROUPS[g]["classes"])]
        return np.isin(z["sem"], ids)

    def instance_key(path, g):
        """Collapse a drawn prim path to the prop it belongs to: the I##### prim (C, D) or the instancer path (A, B)."""
        parts = path.split("/")
        for i, s in enumerate(parts):
            if len(s) == 6 and s[0] == "I" and s[1:].isdigit():
                return "/".join(parts[: i + 1])
        return path

    res = {"runs": {}}
    ref = "D" if "D" in runs else None
    for r in runs:
        m = json.load(open(os.path.join(OUT, "runs", r, "metrics.json")))
        gj = os.path.join(OUT, "runs", r, "gpu.json")
        gpu = json.load(open(gj))["peak_by_phase"] if os.path.exists(gj) else {}
        out = {"metrics": m, "gpu": gpu, "cams": {}}
        for c in CAMERAS:
            z, lab, gt = load(r, c)
            vis = np.zeros(z["sem"].shape + (3,), np.uint8)
            cam = {}
            for g in GROUPS:
                pred, truth = group_mask(z, lab, g), gt[g]
                n = int(truth.sum())
                e = {"gt_px": n, "labelled_px": int(pred.sum()),
                     "recall": round(float((pred & truth).sum() / n), 4) if n else None,
                     "precision": round(float((pred & truth).sum() / max(1, pred.sum())), 4) if pred.sum() else None}
                # what the ground-truth pixels were labelled as instead
                ids, cnt = np.unique(z["sem"][truth], return_counts=True)
                e["gt_px_labels"] = {"/".join(sorted(classes_of(lab["sem"].get(str(i), {})))) or "id%d" % i: int(k)
                                     for i, k in sorted(zip(ids, cnt), key=lambda x: -x[1])[:6]}
                # instance ids: how many distinct props the instance-id annotator separates in the ground-truth pixels
                iids, icnt = np.unique(z["iid"][truth], return_counts=True)
                keys = {}
                for i, k in zip(iids, icnt):
                    p = lab["iid"].get(str(int(i)), "")
                    keys[instance_key(p, g)] = keys.get(instance_key(p, g), 0) + int(k)
                e["instance_ids"] = len(iids)
                e["instance_props"] = len([k for k, v in keys.items() if v >= 20])
                e["instance_id_examples"] = [lab["iid"].get(str(int(i)), "") for i in iids[:3]]
                e["gt_px_iid_paths"] = [("%s %d" % (lab["iid"].get(str(int(i)), "?"), int(k)))[:110]
                                        for i, k in sorted(zip(iids, icnt), key=lambda x: -x[1])[:2]]
                sids = np.unique(z["ins"][truth])
                e["semantic_instances"] = len(sids)
                cam[g] = e
                vis[pred] = palette[g]
            out["cams"][c] = cam
            Image.fromarray(vis).save(os.path.join(OUT, "runs", r, c + "_classes.png"))
        res["runs"][r] = out
    # against layout D, the reference that is correct by construction: D's classes are the truth (no depth noise),
    # and D's prop pixels also say whether the prop is drawn at all (depth equality within 0.5 m)
    if ref:
        for r in runs:
            for c in CAMERAS:
                zr, lr, _ = load(ref, c)
                z, lab, _ = load(r, c)
                for g in GROUPS:
                    dm, pm = group_mask(zr, lr, g), group_mask(z, lab, g)
                    e = res["runs"][r]["cams"][c][g]
                    inter = int((dm & pm).sum())
                    e["D_px"] = int(dm.sum())
                    e["recall_vs_D"] = round(inter / dm.sum(), 4) if dm.sum() else None
                    e["precision_vs_D"] = round(inter / pm.sum(), 4) if pm.sum() else None
                    e["depth_eq_D"] = round(float((np.abs(z["depth"] - zr["depth"]) <= 0.5)[dm].mean()), 4) if dm.sum() else None
    json.dump(res, open(os.path.join(OUT, "results.json"), "w"), indent=1)

    # ---- printed tables (pasted into docs/reports/s2_report.md)
    sizes = json.load(open(os.path.join(OUT, "sizes.json"))) if os.path.exists(os.path.join(OUT, "sizes.json")) else {}
    print("| run | group | cam | GT px | recall | precision | vs D | GT px labelled as | instance ids / props in GT px |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r, o in res["runs"].items():
        for g in GROUPS:
            for c in CAMERAS:
                e = o["cams"][c][g]
                print("| %s | %s | %s | %d | %s | %s | %s | %s | %d / %d | %s |" % (
                    r, g, c, e["gt_px"], e["recall"], e["precision"], e.get("vs_D"),
                    ", ".join("%s %d" % kv for kv in list(e["gt_px_labels"].items())[:3]), e["instance_ids"], e["instance_props"],
                    " || ".join(e["gt_px_iid_paths"])))
    print()
    print("| run | FSD | open + load s | first frame s | frame ms (2 cams) | RSS empty / loaded / rendered MiB | GPU loaded / rendered MiB | prims (with proxies) | native instances |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r, o in res["runs"].items():
        m, gp = o["metrics"], o["gpu"]
        print("| %s | %s | %s | %s | %s | %d / %d / %d | %s / %s | %d (%d) | %d |" % (
            r, m["settings"].get("/app/useFabricSceneDelegate"), m["load_s"], m["first_frame_s"], m["frame_ms"]["median"],
            m["mem_empty"]["rss_mib"], m["mem_loaded"]["rss_mib"], m["mem_rendered"]["rss_mib"],
            gp.get("loaded", {}).get("gpu_mib"), gp.get("rendered", {}).get("gpu_mib"), m["prims"], m["prims_with_proxies"],
            m["instances"]))
    print()
    print()
    print("| run | group | cam | D px | recall vs D | precision vs D | same geometry (depth within 0.5 m) |")
    print("|---|---|---|---|---|---|---|")
    for r, o in res["runs"].items():
        for g in GROUPS:
            for c in CAMERAS:
                e = o["cams"][c][g]
                print("| %s | %s | %s | %s | %s | %s | %s |" % (r, g, c, e.get("D_px"), e.get("recall_vs_D"),
                                                                e.get("precision_vs_D"), e.get("depth_eq_D")))
    print()
    print("sizes", json.dumps(sizes))


if os.environ.get("S2_LAYOUT"):  # started by `run` through `isaacsim isaacsim.exp.full --exec <this file>`
    render(os.environ["S2_LAYOUT"])
elif __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "build":
        build()
    elif cmd == "run":
        run(sys.argv[2:] or list(LAYOUTS))
    elif cmd == "render":
        render(sys.argv[2])
    elif cmd == "analyze":
        analyze(sys.argv[2:])
    else:
        sys.exit(__doc__)
