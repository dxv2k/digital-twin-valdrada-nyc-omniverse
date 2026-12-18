"""Kit start-up script (run by launch.sh through --exec): open the scene, set the look, play the traffic.

Why this exists: a DomeLight written by usd-core is ignored by Kit's RTX renderer (black sky, no ambient light), so the
sky, sun, exposure and cameras are set here at run time instead of in scene.usda. Environment (set by launch.sh):
VALDRADA_SCENE, VALDRADA_SKY, VALDRADA_CMD.

Live command channel: whenever the file VALDRADA_CMD changes, it is executed inside Kit and its `async def run()` is awaited
(`app` is the Kit app, `omni` the module); errors and "ok <mtime>" go to <VALDRADA_CMD>.log. Handy for camera moves and
viewport captures without restarting Kit. Cameras: /Cam (aerial, default), /Cam2 (street level along Amsterdam Ave).
"""
import asyncio
import os
import traceback

import omni.kit.app
import omni.timeline
import omni.usd
from omni.kit.viewport.utility import get_active_viewport

SCENE = os.environ.get("VALDRADA_SCENE", "")
SKY = os.environ.get("VALDRADA_SKY", "")
CMD = os.environ.get("VALDRADA_CMD", "/tmp/valdrada_kit_cmd.py")
LOG = CMD + ".log"


async def setup_look():
    import carb.settings
    import omni.kit.commands
    from pxr import Gf, Sdf, UsdGeom, UsdLux

    st = omni.usd.get_context().get_stage()
    cs = carb.settings.get_settings()
    sky = st.GetPrimAtPath("/Sky")
    if sky:
        sky.SetActive(False)  # the usd-core dome is ignored by RTX: create one inside Kit
    omni.kit.commands.execute("CreatePrim", prim_type="DomeLight", prim_path="/Env", attributes={"inputs:intensity": 1500.0})
    dome = UsdLux.DomeLight(st.GetPrimAtPath("/Env"))
    if SKY and os.path.exists(SKY):
        dome.GetTextureFileAttr().Set(Sdf.AssetPath(SKY))
        dome.GetTextureFormatAttr().Set("latlong")
    else:
        print("[valdrada] sky EXR not found (%s): plain dome light; run export/hdr_to_exr.py" % SKY)
        dome.GetIntensityAttr().Set(2.0)
    dome.GetColorAttr().Set(Gf.Vec3f(1.0, 0.93, 0.82))  # warm fill so pale walls do not read blue-grey
    sun = UsdLux.DistantLight(st.GetPrimAtPath("/Sun"))
    if sun:
        sun.GetIntensityAttr().Set(3.0)
        sun.GetExposureAttr().Set(8.3)
        sun.GetAngleAttr().Set(1.2)
        sun.GetColorAttr().Set(Gf.Vec3f(1.0, 0.92, 0.80))
    cam = UsdGeom.Camera.Define(st, "/Cam2")
    cam.GetClippingRangeAttr().Set(Gf.Vec2f(0.5, 30000))
    cam.GetFocalLengthAttr().Set(20)
    cam.AddTransformOp().Set(Gf.Matrix4d().SetLookAt(Gf.Vec3d(1075, 38, -2650), Gf.Vec3d(1080, 22, -3300), Gf.Vec3d(0, 1, 0)).GetInverse())
    cs.set("/rtx/wireframe/enabled", False)
    cs.set("/rtx/post/tonemap/op", 6)  # ACES
    cs.set("/rtx-transient/post/aa/limitedOps", False)
    cs.set("/rtx/post/dlss/execMode", 0)
    cs.set("/rtx/post/aa/op", 2)  # FXAA (DLSS/DLAA op 3/4 causes severe noise/speckle on dual-GPU activeGpu=1)
    cs.set("/rtx/post/motionBlur/enabled", False)
    cs.set("/app/viewport/defaults/fillViewport", True)
    cs.set("/rtx/ambientOcclusion/enabled", True)
    cs.set("/rtx/ambientOcclusion/rayLength", 150.0)
    cs.set("/rtx/fog/enabled", False)


async def main():
    ctx = omni.usd.get_context()
    await ctx.open_stage_async(SCENE)
    app = omni.kit.app.get_app()
    for _ in range(300):
        await app.next_update_async()
    await setup_look()
    vp = get_active_viewport()
    if vp:
        if hasattr(vp, "fill_frame"):
            vp.fill_frame = True
        vp.camera_path = "/Cam"
    tl = omni.timeline.get_timeline_interface()
    tl.set_looping(True)
    tl.set_current_time(0)
    tl.play()
    last = 0
    while True:
        await asyncio.sleep(0.5)
        try:
            m = os.path.getmtime(CMD)
        except OSError:
            continue
        if m != last:
            last = m
            g = {"asyncio": asyncio, "omni": omni, "app": app}
            try:
                exec(compile(open(CMD).read(), CMD, "exec"), g)
                if "run" in g:
                    await g["run"]()
                open(LOG, "a").write("ok %s\n" % m)
            except Exception:
                open(LOG, "a").write(traceback.format_exc() + "\n")


asyncio.ensure_future(main())
