"""Load the animated quadcopter into the open Omniverse stage (run through the live command channel).

    cp tools/usd/omniverse/load_drone.py /tmp/valdrada-kit/cmd.py       # container; host launch.sh: /tmp/valdrada_kit_cmd.py
    # run it again to reload the drone

Needs out/usd/drone/drone.usda (tools/usd/drone_to_usd.py). Everything is written to the SESSION layer, so nothing is saved into
the scene files:
  - /World/Drone: a reference to drone.usda. Its flight loop (a 120 m circle around W 120th St & Amsterdam Ave, 110 m up, 60 s)
    and the propeller spin are time samples on the stage timeline, which is started and looped.
  - VIEW_MAGNIFICATION: the model is the client's 0.95 m drone, a few pixels from the aerial camera, so the frame is scaled up
    for viewing (the drone.usda file itself stays 0.95 m). Set it to 1 for the real size.
  - /World/Drone/CamDrone: a chase camera behind and above the drone (it flies with it); /CamTrack: an aerial camera hovering
    at the centre of the circle that turns to keep the drone in view (time samples), looking over the highlighted roofs;
    /CamAerial: a fixed wide aerial camera over the circle. /Cam and /Cam2 are kept. The active viewport is set to /CamTrack.
Writes a one-line summary to /tmp/load_drone.log (inside the container).
"""
import omni.timeline
import omni.usd
from omni.kit.viewport.utility import get_active_viewport
from pxr import Gf, Sdf, Usd, UsdGeom

FRAMES = 1200  # the drone's loop (drone_to_usd.py)
RADIUS = 120.0

DRONE_USD = "/workspace/valdrada/out/usd/drone/drone.usda"
DRONE_PATH = "/World/Drone"
VIEW_MAGNIFICATION = 12.0
JUNCTION = Gf.Vec3d(1024.125, 0.0, -2939.441)
BASE_SCALE = 1.4  # drone.usda's own model scale (the client's SCALE)


def _camera(st, path, eye, target, focal, parent_local=False):
    cam = UsdGeom.Camera.Define(st, path)
    cam.GetClippingRangeAttr().Set(Gf.Vec2f(0.1 if parent_local else 1.0, 30000))
    cam.GetFocalLengthAttr().Set(focal)
    ops = cam.GetOrderedXformOps()
    op = ops[0] if ops else cam.AddTransformOp()
    op.Set(Gf.Matrix4d().SetLookAt(eye, target, Gf.Vec3d(0, 1, 0)).GetInverse())
    return cam


async def run():
    app = omni.kit.app.get_app()
    ctx = omni.usd.get_context()
    st = ctx.get_stage()
    # time samples authored in the session layer are scaled by stage tps / layer tps (24 by default): match the stage's
    st.GetSessionLayer().timeCodesPerSecond = st.GetTimeCodesPerSecond()
    with Usd.EditContext(st, st.GetSessionLayer()):
        if st.GetPrimAtPath(DRONE_PATH):
            st.RemovePrim(DRONE_PATH)
        layer = Sdf.Layer.Find(DRONE_USD)
        if layer:  # a re-run picks up a regenerated drone.usda
            layer.Reload()
        drone = st.DefinePrim(DRONE_PATH, "Xform")
        drone.GetReferences().AddReference(DRONE_USD)
        for _ in range(10):
            await app.next_update_async()
        frame = st.GetPrimAtPath(DRONE_PATH + "/Frame")
        s = BASE_SCALE * VIEW_MAGNIFICATION
        frame.GetAttribute("xformOp:scale").Set(Gf.Vec3f(s, s, s))
        # chase camera in the drone's flight frame (forward is -Z): behind and above, looking a little ahead of the drone
        k = 0.95 * VIEW_MAGNIFICATION
        _camera(st, DRONE_PATH + "/CamDrone", Gf.Vec3d(0, 0.55 * k, 2.4 * k), Gf.Vec3d(0, 0.02 * k, -0.6 * k), 24, True)
        # fixed aerial camera: south of the flight circle, high, wide lens, looking north so the whole circle is in frame
        _camera(st, "/CamAerial", JUNCTION + Gf.Vec3d(0, 190, 200), JUNCTION + Gf.Vec3d(0, 45, -30), 16)
        # tracking camera: hovers over the circle's centre and turns with the drone (the drone is at heading angle th, at
        # (cos th, -sin th) from the centre), pitched down at it
        if st.GetPrimAtPath("/CamTrack"):
            st.RemovePrim("/CamTrack")
        rig = UsdGeom.Xform.Define(st, "/CamTrack")
        rig.AddTranslateOp().Set(JUNCTION + Gf.Vec3d(0, 175, 0))
        yaw = rig.AddRotateYOp()
        for f in range(0, FRAMES + 1, 4):
            yaw.Set(360.0 * f / FRAMES - 90.0, Usd.TimeCode(f))
        _camera(st, "/CamTrack/Cam", Gf.Vec3d(0, 0, 0), Gf.Vec3d(0, -0.45, -1), 26, True)
    vp = get_active_viewport()
    if vp:
        vp.camera_path = "/CamTrack/Cam"
    tl = omni.timeline.get_timeline_interface()
    tl.set_looping(True)
    tl.play()
    n = sum(1 for _ in Usd.PrimRange(st.GetPrimAtPath(DRONE_PATH)))
    open("/tmp/load_drone.log", "w").write(
        "drone loaded: %d prims, magnification %g, timeline %g-%g @ %g fps\n"
        % (n, VIEW_MAGNIFICATION, tl.get_start_time() * tl.get_time_codes_per_seconds(),
           tl.get_end_time() * tl.get_time_codes_per_seconds(), tl.get_time_codes_per_seconds())
    )
