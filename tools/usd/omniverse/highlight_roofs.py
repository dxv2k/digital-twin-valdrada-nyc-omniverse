"""Toggle a highlight on the semantic rooftop classes in the open Omniverse stage (run through the live command channel).

    cp tools/usd/omniverse/highlight_roofs.py /tmp/valdrada-kit/cmd.py      # container; host launch.sh: /tmp/valdrada_kit_cmd.py
    # run it again (touch the file) to switch the highlight off

Finds every prim whose Semantics class is `rooftop` (orange) or `rooftop_equipment` (cyan), as written by
tools/usd/label_semantics.py, and binds a bright emissive override material to it in the SESSION layer, so nothing is saved
into the scene files. Writes the number of prims it touched to <this file>.log through the channel.
"""
import omni.usd
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

COLORS = {"rooftop": (1.0, 0.35, 0.0), "rooftop_equipment": (0.0, 0.9, 1.0)}
SCOPE = "/Highlight"


def _class_of(prim):
    a = prim.GetAttribute("semantic:Roof:params:semanticData")
    return a.Get() if a and a.HasAuthoredValue() else None


def _material(st, name, rgb):
    m = UsdShade.Material.Define(st, f"{SCOPE}/{name}")
    sh = UsdShade.Shader.Define(st, f"{SCOPE}/{name}/Surface")
    sh.CreateIdAttr("UsdPreviewSurface")
    sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*rgb))
    sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*[c * 0.9 for c in rgb]))
    sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.6)
    m.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
    return m


async def run():
    st = omni.usd.get_context().get_stage()
    with Usd.EditContext(st, st.GetSessionLayer()):
        on = st.GetPrimAtPath(SCOPE)
        if on:  # second run: switch off
            for p in st.TraverseAll():
                if p.HasAPI(UsdShade.MaterialBindingAPI) and p.GetRelationship("material:binding"):
                    t = p.GetRelationship("material:binding").GetTargets()
                    if t and t[0].HasPrefix(Sdf.Path(SCOPE)):
                        UsdShade.MaterialBindingAPI(p).UnbindAllBindings()
            st.RemovePrim(SCOPE)
            open("/tmp/highlight.log", "w").write("highlight off\n")
            return
        UsdGeom.Scope.Define(st, SCOPE)
        mats = {k: _material(st, k, rgb) for k, rgb in COLORS.items()}
        n = {k: 0 for k in COLORS}
        targets = {}
        for p in st.TraverseAll():
            cls = _class_of(p)
            if cls not in COLORS:
                continue
            if p.IsA(UsdGeom.PointInstancer):  # bind the prototypes: the instancer itself draws nothing
                for t in UsdGeom.PointInstancer(p).GetPrototypesRel().GetTargets():
                    targets[t] = cls
            else:
                targets[p.GetPath()] = cls
        for path, cls in targets.items():
            prim = st.GetPrimAtPath(path)
            if prim:
                UsdShade.MaterialBindingAPI.Apply(prim).Bind(mats[cls], UsdShade.Tokens.strongerThanDescendants)
                n[cls] += 1
    open("/tmp/highlight.log", "w").write("highlight on: %s\n" % n)
