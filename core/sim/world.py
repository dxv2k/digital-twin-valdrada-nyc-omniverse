"""Headless world coordinator (mirrors `core/sim/world.mjs`)."""
from __future__ import annotations

import os
import time
from typing import Any

from core.env.runtime import fetch_log, seed_random, set_tiles_base
from core.sim.fleet import install_fleet_meta, load_fleet_meta
from core.sim.fleet_state import install_fleet_state
from core.sim.pathcam import PathCam
from core.sim.rig import HeadlessRig
from core.world.streamer import TILES_DIR, HeadlessStreamer
from sim.city.areas import areas_ready
from sim.game.control import create_replay
from sim.shared.math3d import Frustum, Mat4, Object3D, PerspectiveCamera, Sphere
from sim.sim.fleet24 import R1D_FLEET_FNS
from sim.sim.peds import Peds
from sim.sim.signals import signal_state
from sim.sim.spawn_guard import spawn_guard, view_guard
from sim.sim.traffic import PK34_TABLES, Traffic
from sim.sim.trains import init_trains
from sim.world.lotfix39 import lf39_load

NIGHT_OF: dict[str, float] = {"day": 0.0, "golden": 0.05, "dusk": 0.55, "night": 1.0}


class _ViewEngine:
    __slots__ = ("camera", "_fr", "_pv", "_sph")

    def __init__(self, camera: PerspectiveCamera) -> None:
        self.camera = camera
        self._fr = Frustum()
        self._pv = Mat4()
        self._sph = Sphere()

    def in_view(self, x: float, y: float, z: float, r: float = 1.0) -> bool:
        cam = self.camera
        cam.update_matrix_world()
        self._pv.multiply_matrices(cam.projection_matrix, cam.matrix_world_inverse)
        self._fr.set_from_projection_matrix(self._pv)
        self._sph.center.set(x, y, z)
        self._sph.radius = r
        return self._fr.intersects_sphere(self._sph)

    inView = in_view


class World:
    def __init__(
        self,
        *,
        scene: Object3D,
        streamer: HeadlessStreamer,
        traffic: Traffic,
        peds: Peds | None,
        rig: HeadlessRig | None,
        camera: PerspectiveCamera,
        cam: PathCam,
        trains: dict[str, Any] | None,
        ENV: dict[str, Any],
        kinds: dict[str, Any],
        fleet_kinds: list[str],
        seed: int,
        boot_ms: float,
    ) -> None:
        self.scene = scene
        self.streamer = streamer
        self.traffic = traffic
        self.peds = peds
        self.rig = rig
        self.camera = camera
        self.cam = cam
        self.trains = trains
        self.ENV = ENV
        self.kinds = kinds
        self.fleetKinds = fleet_kinds
        self.fleet_kinds = fleet_kinds
        self.seed = int(seed)
        self.frame = 0
        self.simTime = 0.0
        self.sim_time = 0.0
        self.controller: Any = None
        self.hooks: dict[str, Any] | None = None
        self.replay: Any = None
        self.bootMs = boot_ms
        self.boot_ms = boot_ms
        self.prof: dict[str, float] = {"stream": 0.0, "traffic": 0.0, "peds": 0.0}
        self.fetches = fetch_log
        self._view_engine: _ViewEngine | None = None

    def step(self, dt: float) -> dict[str, float] | Any:
        dt = float(dt)
        self.ENV["time"]["value"] += dt
        if self.hooks and self.hooks.get("pre"):
            self.hooks["pre"](dt)
        if self.controller is not None:
            p = self.controller.update(dt)
        elif self.cam.path is not None:
            p = self.cam.update(dt)
        else:
            p = {"x": self.camera.position.x, "z": self.camera.position.z}
        px = p["x"] if isinstance(p, dict) else p.x
        pz = p["z"] if isinstance(p, dict) else p.z
        spawn_guard.update(self.camera)
        view_guard.update(self.camera)
        a = time.perf_counter()
        self.streamer.update(px, pz)
        b = time.perf_counter()
        self.prof["stream"] += (b - a) * 1000.0
        a = b
        self.traffic.update(dt, px, pz)
        b = time.perf_counter()
        self.prof["traffic"] += (b - a) * 1000.0
        a = b
        if self.peds is not None:
            self.peds.update(dt, px, pz)
        self.prof["peds"] += (time.perf_counter() - a) * 1000.0
        if self.hooks and self.hooks.get("post"):
            self.hooks["post"](dt)
        self.frame += 1
        self.simTime += dt
        self.sim_time = self.simTime
        return p

    def set_spawn_guard(self, on: bool) -> None:
        spawn_guard.on = bool(on)
        spawn_guard.update(self.camera)

    setSpawnGuard = set_spawn_guard

    def set_path(self, P: dict[str, Any]) -> Any:
        self.cam.set_path(P)
        if P.get("takeData"):
            if self.replay is None:
                if self._view_engine is None:
                    self._view_engine = _ViewEngine(self.camera)
                self.replay = create_replay(
                    {"engine": self._view_engine, "streamer": self.streamer, "traffic": self.traffic, "peds": self.peds}
                )
            self.replay.start(P["takeData"])
            self.cam.on_take = lambda f, dt, hold=False: self.replay.place(f, dt, hold)
        elif self.replay is not None and self.replay.take is not None:
            self.replay.stop()
            self.cam.on_take = None
        return self.trains["cue"](P) if self.trains else None

    setPath = set_path

    def reset_peds(self) -> None:
        if self.peds is not None:
            self.peds.reset()

    resetPeds = reset_peds

    def signals(self) -> list[dict[str, Any]]:
        t = self.traffic.time
        ns = signal_state(t, False)
        ew = signal_state(t, True)
        out: list[dict[str, Any]] = []
        for k in self.traffic.signals.keys():
            xs, zs = k.split("_", 1)
            out.append({"key": k, "x": float(xs), "z": float(zs), "ns": ns, "ew": ew})
        return out

    def reseed(self, tag: int = 0) -> None:
        h = ((int(self.seed) * 0x9E3779B1) ^ ((int(tag) + 1) * 0x85EBCA6B)) & 0xFFFFFFFF
        seed_random(h)


def create_world(
    *,
    seed: int = 1,
    peds: bool = True,
    trains: bool = True,
    ped_target: int | None = None,
    pedTarget: int | None = None,
    car_target: int | None = None,
    carTarget: int | None = None,
    aspect: float = 16.0 / 9.0,
    fov: float = 58.0,
    near_r: float | None = None,
    nearR: float | None = None,
    obstacles_dir: str | None = None,
    obstaclesDir: str | None = None,
    night: float = 0.0,
    tiles_dir: str | None = None,
    tilesDir: str | None = None,
) -> World:
    ped_target = pedTarget if pedTarget is not None else ped_target
    car_target = carTarget if carTarget is not None else car_target
    near_r = nearR if nearR is not None else near_r
    obstacles_dir = obstaclesDir if obstaclesDir is not None else obstacles_dir
    tiles_dir = tilesDir if tilesDir is not None else tiles_dir

    seed_random(seed)
    t0 = time.perf_counter()

    areas_ready()
    set_tiles_base(os.path.abspath(tiles_dir) if tiles_dir else TILES_DIR)
    lf39_load()
    PK34_TABLES["ready"]()

    scene = Object3D()
    streamer_kw: dict[str, Any] = {"obstacles_dir": obstacles_dir}
    if near_r:
        streamer_kw["near_r"] = near_r
        streamer_kw["unload_r"] = near_r + 320.0
    if tiles_dir:
        streamer_kw["tiles_dir"] = tiles_dir
    streamer = HeadlessStreamer(**streamer_kw)

    meta = load_fleet_meta()
    kinds = meta["kinds"]
    traffic_fleet = meta["trafficFleet"]
    names = meta["names"]

    traffic = Traffic(scene, streamer, traffic_fleet)
    install_fleet_meta(traffic, kinds)
    install_fleet_state(traffic, kinds, R1D_FLEET_FNS["hash"])
    if car_target:
        traffic.target = int(car_target)

    camera = PerspectiveCamera(fov, aspect, 0.4, 20000.0)
    traffic.camera = camera

    peds_obj: Peds | None = None
    rig: HeadlessRig | None = None
    if peds:
        rig = HeadlessRig(700)
        peds_obj = Peds(scene, streamer, traffic, rig)
        peds_obj.lensAt = camera.position
        if ped_target:
            peds_obj.target = int(ped_target)
        if getattr(streamer, "obs_foot", None):
            peds_obj._obsFoot = {name: F["boxes"] for name, F in streamer.obs_foot.items()}

    cam = PathCam(camera, streamer)
    trains_obj = init_trains({"scene": scene, "camera": camera}, streamer) if trains else None
    ENV = trains_obj["ENV"] if trains_obj else {"time": {"value": 0.0}, "night": {"value": 0.0}}
    ENV["time"]["value"] = 0.0
    if "night" in ENV and ENV["night"] is not None:
        ENV["night"]["value"] = float(night)

    W = World(
        scene=scene,
        streamer=streamer,
        traffic=traffic,
        peds=peds_obj,
        rig=rig,
        camera=camera,
        cam=cam,
        trains=trains_obj,
        ENV=ENV,
        kinds=kinds,
        fleet_kinds=names,
        seed=seed,
        boot_ms=(time.perf_counter() - t0) * 1000.0,
    )
    W.reseed(0)
    return W


createWorld = create_world
