"""M3 light-transport probe host (dev tool, docs/reports/README_M3.md section 2c): opens the stage like kit_host (no core, no actors) and execs /probe/cmd/*.py in order.

Run inside the renderer image with a writable probe directory mounted at /probe (this directory copied there):
  docker run -d --name m3probe --network host --runtime nvidia --ipc host --shm-size 8g -e NVIDIA_DRIVER_CAPABILITIES=all \\
    -e OMNI_KIT_ACCEPT_EULA=YES -e OMNI_KIT_ALLOW_ROOT=1 -v "$PWD":/workspace/valdrada:ro -v valdrada-omniverse_omni-cache:/opt/ov \\
    -v /tmp/m3probe:/probe:rw --entrypoint /usr/local/bin/entrypoint.sh valdrada-omniverse:4.5.0 /opt/isaac/bin/python /probe/probe_host.py
Drop numbered cmd/NN_*.py files into /probe/cmd (each runs once, output in /probe/out/NN_*.log); `touch /probe/STOP` ends it.
The stage open takes ~9 minutes cold; every later probe is seconds."""
import sys, os, time, traceback, io, contextlib, glob
sys.path.insert(0, "/workspace/valdrada/renderer")
sys.path.insert(0, "/workspace/valdrada/PythonAPI")
from pathlib import Path
def log(m): print(f"[probe] {m}", flush=True)
from isaacsim import SimulationApp
app = SimulationApp({"headless": True, "width": 1280, "height": 720, "create_new_stage": False, "extra_args": ["--/omnihydra/useFastSceneDelegate=true"]})
import carb.settings, omni.kit.app, omni.usd
from valdrada_omni import scene as scene_mod, env as env_mod, night as night_mod, capture as capture_mod
cs = carb.settings.get_settings()
cs.set("/rtx/post/aa/op", 0); cs.set("/rtx/post/dlss/execMode", 0)
ctx = omni.usd.get_context()
repo = scene_mod.repo_root(None)
stage = scene_mod.open_stage(ctx, app, scene_mod.scene_path(repo, None), log=log, timeout=300)
scene_mod.fit_semantic_budget(stage, log=log)
scene_mod.setup_look(stage, repo=repo, log=log, env=True)
applier = env_mod.EnvApplier(stage, repo, log=log)
NIGHT = os.environ.get("PROBE_NIGHT", "1") == "1"
night = None
if NIGHT:
    night = night_mod.NightLayer(stage, repo, log=log)
    applier.night_hook = night.apply_night
    night.apply_night(0.0)
applier.apply({"time_of_day": "day"}, source="init")
cap = capture_mod.Capturer(log=log, rt_subframes=2)
cap.attach_stage(stage)
cap.pose_from_scene_camera()
for _ in range(3): app.update()
cap.warmup(1280, 720)
log("READY")
open("/probe/out/READY", "w").write("1")
ns = dict(stage=stage, cap=cap, applier=applier, night=night, app=app, cs=cs, repo=repo, log=log, night_mod=night_mod, env_mod=env_mod)
exec(open("/probe/helpers.py").read(), ns)
done = set()
while not os.path.exists("/probe/STOP"):
    files = sorted(glob.glob("/probe/cmd/*.py"))
    todo = [f for f in files if f not in done]
    if not todo:
        app.update(); time.sleep(0.2); continue
    f = todo[0]; done.add(f)
    name = Path(f).stem
    buf = io.StringIO()
    t0 = time.time()
    with contextlib.redirect_stdout(buf):
        try:
            exec(compile(open(f).read(), f, "exec"), ns)
        except BaseException:
            traceback.print_exc(file=buf)
    open(f"/probe/out/{name}.log", "w").write(buf.getvalue() + f"\n[done {time.time()-t0:.1f}s]\n")
    os.rename(f, f + ".done")
os._exit(0)
