# The Python API served by a core process: sim/api/bridge.py wired against core/sim/world.py,
# core/api/render.py, core/api/buildings.py, and core/api/roadmap.py over asyncio.

from __future__ import annotations

import asyncio
from functools import partial
import json
from pathlib import Path
import time
from typing import Any, Callable
from urllib.parse import parse_qs

from core.api.buildings import BUILDINGS_METHOD, create_building_service
from core.api.render import create_render_hub
from core.api.roadmap import ROADMAP_METHOD, create_roadmap_service
from core.env.runtime import PUBLIC, ROOT, get_query
from core.sim.world import NIGHT_OF, create_world
from sim.api.bridge import ApiError, init_api
from sim.shared.math3d import Frustum, Mat4, Sphere, Vec3

NEEDS_RENDERER = "needs_renderer"


class ApiCam:
    def __init__(self, camera: Any, x: float, y: float, z: float) -> None:
        self.camera = camera
        self.center = Vec3(x, y, z)
        self.pose: dict[str, Any] | None = None
        self.t = 0.0

    def apply(self, pose: dict[str, Any]) -> None:
        cam = self.camera
        cam.position.copy(pose["p"])
        cam.quaternion.copy(pose["q"])
        proj = False
        if pose.get("fov") and abs(cam.fov - pose["fov"]) > 1e-4:
            cam.fov = pose["fov"]
            proj = True
        if pose.get("aspect") and abs(cam.aspect - pose["aspect"]) > 1e-6:
            cam.aspect = pose["aspect"]
            proj = True
        if proj:
            cam.update_projection_matrix()
        cam.update_matrix_world()

    def update(self, dt: float) -> dict[str, float]:
        self.t += dt
        if self.pose is not None:
            self.apply(self.pose)
        return {"x": self.center.x, "y": self.center.y, "z": self.center.z}


def crowd_variants(query: str = "") -> dict[str, Any]:
    base = PUBLIC / "models" / "peds24"
    manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    rb_f = base / "rb27" / "manifest.json"
    if query:
        qs = parse_qs(query.lstrip("?"))
        rb27_off = qs.get("rb27", [""])[0] == "0"
    else:
        rb27_off = get_query("rb27") == "0"
    extra = None if (rb27_off or not rb_f.exists()) else json.loads(rb_f.read_text(encoding="utf-8"))
    bodies = set(manifest["bodies"].keys())
    if extra is not None:
        bodies.update(extra["bodies"].keys())
    raw_vars = list(manifest["variants"]) + (list(extra["variants"]) if extra is not None else [])
    variants = [v for v in raw_vars if v.get("body") in bodies]
    pool: list[int] = []
    for i, v in enumerate(variants):
        w = v.get("weight")
        if w is None:
            if v.get("uniform") == "police":
                w = 1
            elif v.get("age") == "child":
                w = 2
            elif v.get("build") == "heavy":
                w = 4
            else:
                w = 10
        pool.extend([i] * int(w))
    return {"variants": variants, "pool": pool}


crowdVariants = crowd_variants


def semantic_classes() -> list[dict[str, Any]]:
    return json.loads((ROOT / "renderer" / "semantic_classes.json").read_text(encoding="utf-8"))


semanticClasses = semantic_classes


class _Sky:
    def __init__(self, W: Any, mode: str) -> None:
        self._W = W
        self.mode = mode

    def apply(self, m: str) -> None:
        self.mode = m
        night = self._W.ENV.get("night")
        if night is not None:
            night["value"] = NIGHT_OF.get(m, 0.0)


class _Weather:
    def __init__(self) -> None:
        self.rain = 0.0

    def set(self, r: float) -> None:
        self.rain = r


class _Engine:
    def __init__(self, camera: Any, RW: int, RH: int, get_gpu: Callable[[], str | None]) -> None:
        self.camera = camera
        self.fps = 0.0
        self.taa = None
        self.skipDraw = False
        self._grab = None
        self.idle_nap = None
        self.headless = True
        self._fr = Frustum()
        self._pv = Mat4()
        self._sph = Sphere()
        self.renderer = {
            "get_drawing_buffer_size": lambda v: v.set(RW, RH, 0.0),
            "get_context": lambda: {
                "RENDERER": 0x1F01,
                "get_extension": lambda _n: None,
                "get_parameter": lambda _k: get_gpu() or "none: the headless core (sensors need a renderer client)",
            },
        }

    def wake(self) -> None:
        pass

    def in_view(self, x: float, y: float, z: float, r: float = 1.0) -> bool:
        c = self.camera
        c.update_matrix_world()
        self._pv.multiply_matrices(c.projection_matrix, c.matrix_world_inverse)
        self._fr.set_from_projection_matrix(self._pv)
        self._sph.center.set(x, y, z)
        self._sph.radius = r
        return self._fr.intersects_sphere(self._sph)


async def create_api_session(
    *,
    server: Any,
    seed: int = 1,
    time_of_day: str | None = None,
    start: dict[str, float] | Vec3 | None = None,
    res: tuple[int, int] | list[int] = (1280, 720),
    procedural: bool = False,
    idle_fps: float = 0.0,
    log: Callable[..., None] = print,
    **kwargs: Any,
) -> dict[str, Any]:
    if "time" in kwargs and time_of_day is None:
        time_of_day = kwargs["time"]
    if time_of_day is None:
        time_of_day = "day"
    if "idleFps" in kwargs:
        idle_fps = float(kwargs["idleFps"])
    if start is None:
        start = {"x": 0.0, "y": 60.0, "z": 0.0}
    sx = start.x if isinstance(start, Vec3) else float(start["x"])
    sy = start.y if isinstance(start, Vec3) else float(start["y"])
    sz = start.z if isinstance(start, Vec3) else float(start["z"])

    RW, RH = int(res[0]), int(res[1])
    W = create_world(seed=seed, peds=True, trains=True, night=NIGHT_OF.get(time_of_day, 0.0))
    cam = ApiCam(W.camera, sx, sy, sz)
    W.controller = cam
    if not procedural and W.rig is not None:
        cv = crowd_variants()
        W.rig.A = {"variants": cv["variants"]}
        W.rig.pool = cv["pool"]

    tl = time.perf_counter()
    W.step(0.0)
    W.reseed(1)
    rig_a = getattr(W.rig, "A", None) if W.rig is not None else None
    walk_desc = f"{len(rig_a['variants'])} walker variants" if rig_a else "procedural walkers"
    log(
        f"world: {W.streamer.stats['near']} tiles round ({sx:.1f}, {sz:.1f}) in {time.perf_counter() - tl:.1f} s; "
        f"{len(W.traffic.pools or {})} vehicle kinds, {walk_desc}"
    )

    classes = semantic_classes()
    hub: Any = None
    api_obj: Any = None

    def renderer_gpu() -> str | None:
        if hub is not None and hub.count:
            return ", ".join(
                f"{r['renderer']}{' ' + r['version'] if r.get('version') else ''}" for r in hub.info()
            )
        return None

    def perc_obj() -> dict[str, Any]:
        return {
            "classes": classes,
            "capture": lambda: (_ for _ in ()).throw(ApiError(NEEDS_RENDERER, "captures need a renderer client")),
            "group": hub.capture if (hub is not None and hub.count) else None,
        }

    def recstat() -> dict[str, Any]:
        return {
            "idle": W.streamer.idle() and (hub is None or hub.idle()),
            "near": W.streamer.stats.get("near", 0),
            "macro": 0,
            "dressQ": 0,
            "dressActive": 0,
        }

    engine = _Engine(W.camera, RW, RH, renderer_gpu)
    sky = _Sky(W, time_of_day)
    weather = _Weather()

    # ---- frame scheduler (single-threaded asyncio loop, matches session.mjs)
    pending_dt = 0.0
    running = False
    scheduled = False
    freerun_on = False
    raf_q: list[asyncio.Future[None]] = []
    loop = asyncio.get_running_loop()

    def schedule() -> None:
        nonlocal scheduled
        if not scheduled and not running:
            scheduled = True
            loop.call_soon(lambda: asyncio.create_task(run_frame()))

    async def run_frame() -> None:
        nonlocal scheduled, running, pending_dt
        scheduled = False
        running = True
        q = raf_q[:]
        raf_q.clear()
        dt = pending_dt
        pending_dt = 0.0
        try:
            W.step(dt)
        except Exception as e:
            import traceback
            log("frame failed:", str(e))
            traceback.print_exc()
        finally:
            running = False
            for fut in q:
                if not fut.done():
                    fut.set_result(None)
        if raf_q or pending_dt > 0.0:
            schedule()

    def next_frame() -> asyncio.Future[None]:
        fut: asyncio.Future[None] = loop.create_future()
        raf_q.append(fut)
        schedule()
        return fut

    def advance(dt: float = 1.0 / 30.0) -> asyncio.Future[None]:
        nonlocal pending_dt
        pending_dt += dt
        return next_frame()

    def set_free_run(on: bool) -> None:
        nonlocal freerun_on
        freerun_on = on

    async def _pump_loop() -> None:
        nonlocal pending_dt
        last_real = time.perf_counter()
        idle_at = 0.0
        try:
            while True:
                await asyncio.sleep(0.016)
                now = time.perf_counter()
                rdt = now - last_real
                last_real = now
                if freerun_on:
                    pending_dt = min(0.1, pending_dt + rdt)
                    schedule()
                elif idle_fps > 0.0 and (now - idle_at) >= (1.0 / idle_fps):
                    idle_at = now
                    schedule()
        except asyncio.CancelledError:
            pass

    pump_task = asyncio.create_task(_pump_loop())

    # ---- host wire bridge
    on_req: list[Callable[[dict[str, Any]], Any]] = [None]  # type: ignore[list-item]
    on_bye: list[Callable[[int], None] | None] = [None]
    ready_info: dict[str, Any] = {}

    boundless_host = {
        "on_request": lambda cb: on_req.__setitem__(0, cb),
        "on_disconnect": lambda cb: on_bye.__setitem__(0, cb),
        "respond": lambda msg: server.send(msg["cid"], {k: v for k, v in msg.items() if k != "cid"}),
        "emit": lambda meta, blobs=(): server.send(meta["cid"], {k: v for k, v in meta.items() if k != "cid"}, blobs or ()),
        "ready": lambda info: ready_info.update(info),
    }

    api_obj = init_api({
        "engine": engine,
        "streamer": W.streamer,
        "traffic": W.traffic,
        "peds": W.peds,
        "signals": None,
        "sky": sky,
        "weather": weather,
        "dresser": None,
        "instancer": None,
        "cam": cam,
        "spawnGuard": None,
        "boundless_host": boundless_host,
        "get_perc": perc_obj,
        "get_recstat": recstat,
        "next_frame": next_frame,
        "advance": advance,
        "set_free_run": set_free_run,
    })

    wv = [
        {"index": i, "body": v["body"], "id": v.get("id"), "age": v.get("age"), "build": v.get("build")}
        for i, v in enumerate(rig_a["variants"])
    ] if rig_a else []

    hub = create_render_hub(
        server=server,
        W=W,
        sky=sky,
        weather=weather,
        classes=classes,
        walker_variants=wv,
        api_version=ready_info.get("api_version", "0.1.0"),
        geo_origin={"lat": 40.7831, "lon": -73.9712},
        public_dir=PUBLIC,
        get_api=lambda: api_obj,
        log=log,
    )

    W.hooks = {
        "pre": api_obj.pre_step,
        "post": lambda dt: (api_obj.post_step(dt), hub.after_step(dt)),
    }
    if not ready_info or on_req[0] is None:
        raise RuntimeError("bridge.py did not start")

    buildings = create_building_service(PUBLIC / "data" / "buildings_meta", lambda: W.streamer.tiles.keys())
    try:
        log(f"building metadata: {buildings.load()} buildings indexed in {buildings.tiles()} tiles, {buildings.installed()} shards installed (read on demand)")
    except Exception as e:
        log(f"building metadata: {e}")

    roadmap = create_roadmap_service(W.traffic)

    def _on_server_info_done(cid: int, rid: Any, task: asyncio.Task[Any]) -> None:
        try:
            r = task.result()
            server.send(
                cid,
                {
                    "id": rid,
                    "result": {
                        **r,
                        "engine": "valdrada-core",
                        "gpu": renderer_gpu() or r["gpu"],
                        "renderer": hub.info() if hub.count else None,
                        "sensors": "served by the renderer client" if hub.count else "need a renderer client",
                    },
                },
            )
        except Exception as e:
            server.send(cid, {"id": rid, "error": {"code": getattr(e, "code", None) or "internal", "message": str(e)}})

    def _handle_request(cid: int, msg: dict[str, Any]) -> None:
        m = msg["method"]
        p = msg.get("params") or {}
        rid = msg.get("id")
        if m.startswith("render."):
            hub.handle(cid, msg)
            return
        if m == BUILDINGS_METHOD:
            try:
                server.send(cid, {"id": rid, "result": buildings(p)})
            except Exception as e:
                server.send(cid, {"id": rid, "error": {"code": getattr(e, "code", None) or "internal", "message": str(e)}})
            return
        if m == ROADMAP_METHOD:
            try:
                server.send(cid, {"id": rid, "result": roadmap(p)})
            except Exception as e:
                server.send(cid, {"id": rid, "error": {"code": getattr(e, "code", None) or "internal", "message": str(e)}})
            return
        if m == "sensor.listen" and not hub.count:
            pid = int(p.get("id") or 0)
            a = api_obj.actors.get(pid)
            what = f"{a['type_id']} {a['id']}" if a is not None else f"sensor {p.get('id')}"
            server.send(
                cid,
                {
                    "id": rid,
                    "error": {
                        "code": NEEDS_RENDERER,
                        "message": f"{what}: sensor data needs a renderer client; this server is the headless core (simulation, no pixels). See docs/specs/render-protocol.md",
                    },
                },
            )
            return
        if m == "server.info":
            t = asyncio.create_task(api_obj.call("server.info", p))
            t.add_done_callback(partial(_on_server_info_done, cid, rid))
            return
        asyncio.create_task(on_req[0]({"cid": cid, "id": rid, "method": m, "params": p}))

    def _handle_disconnect(cid: int) -> None:
        if hub.bye(cid):
            return
        if on_bye[0] is not None:
            on_bye[0](cid)

    server.attach(_handle_request, _handle_disconnect)
    server.set_ready()
    log(
        f"ready: bridge.py API {ready_info['api_version']} on the headless core (seed {seed}, {time_of_day}, "
        f"{RW}x{RH}{f', idle frames at {idle_fps} fps' if idle_fps else ''})"
    )

    def close() -> None:
        pump_task.cancel()
        api_obj.close()

    return {"W": W, "cam": cam, "engine": engine, "close": close}


createApiSession = create_api_session
