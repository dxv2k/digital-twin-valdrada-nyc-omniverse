"""The UWB radar channel: a test room traced with Sionna RT, and the complex taps a monostatic radar measures in it.

`RadarChannel(room).compute(position, rotation, radar, targets)` returns the channel `[rx_ant, tx_ant, taps]` of a radar whose
TX and RX arrays share one pose: the room's specular echoes (`PathSolver`) plus the echoes of the point targets, one per
patient chest (`RCSSolver`). Tap `l` is the absolute delay `l / bandwidth`, so its range is `c * l / bandwidth / 2`.

Everything on the interface is in the API world frame (metres, x east, y north, z up; degrees, yaw counter-clockwise from
east, pitch nose-up, roll right-side-down). Sionna is imported on construction, so `chest_point` works without it.
"""
from __future__ import annotations

import math
import os
import subprocess
import time
from typing import Optional

import numpy as np

# Metres. `size` is the inner x, y, z of the room; the floor is at z = 0 and the room is centred on the origin in x and y.
DEFAULT_ROOM = {
    "size": (5.0, 4.0, 2.8),
    "wall_material": "concrete",
    "wall_thickness": 0.2,
    "bed_size": (2.0, 0.9),
    "bed_z": 0.6,           # top of the metal plate
    "bed_thickness": 0.01,
}

# Rays shot per source. The room has a dozen flat faces, so all its specular chains are found with fewer than Sionna's default 1e6.
SAMPLES = 100_000
SEED = 42


def chest_point(record: dict, t: float) -> np.ndarray:
    """World position of a patient's chest at simulation time `t` (s): the patient's location moved along its local +z by
    the breathing and heartbeat displacement. `record` is the `render.state` patient record."""
    loc, rot = record["location"], record["rotation"]
    yaw, pitch, roll = (math.radians(rot[k]) for k in ("yaw", "pitch", "roll"))
    cy, sy, cp, sp, cr, sr = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch), math.cos(roll), math.sin(roll)
    normal = np.array([sr * sy - cr * sp * cy, -sr * cy - cr * sp * sy, cr * cp])
    d = 1e-3 * (record["breath_mm"] * math.sin(2 * math.pi * record["breath_hz"] * t)
                + record["heart_mm"] * math.sin(2 * math.pi * record["heart_hz"] * t))
    return np.array([loc["x"], loc["y"], loc["z"]], dtype=np.float64) + d * normal


def gpu_memory_mb() -> Optional[float]:
    """GPU memory of this process in MiB as the driver counts it (`nvidia-smi --query-compute-apps`, summed over GPUs): the
    CUDA context, OptiX and Dr.Jit's cached allocations. None where nvidia-smi is missing or does not list this process (a
    container with its own PID namespace)."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    rows = [line.split(",") for line in out.splitlines() if line.strip()]
    used = [float(mb) for pid, mb in rows if int(pid) == os.getpid() and mb.strip().isdigit()]
    return sum(used) if used else None


def _patch_shading_frame(dr, mi) -> None:
    """Replace Mitsuba's `SurfaceInteraction3f.initialize_sh_frame` by the same computation without `copysign`, for the whole
    process: every user of the active Mitsuba variant gets the replacement, not only this module.

    Seen on NVIDIA driver 555.42.06 with Dr.Jit 1.5.0 and Mitsuba 3.9.1: Dr.Jit compiles `copysign` to a PTX instruction that
    OptiX rejects ("New backend is missing implementation for PTX intrinsic optix.ptx.copysign.f32"), and the process aborts
    (SIGABRT, no Python exception) at the first trace. A sign by `select` compiles. Only CUDA variants go through OptiX."""
    def initialize_sh_frame(si) -> None:
        n = si.sh_frame.n
        sign = dr.select(n.z >= 0, mi.Float(1), mi.Float(-1))
        a = -dr.rcp(sign + n.z)
        fallback = mi.Vector3f(sign * n.x * n.x * a + 1, sign * n.x * n.y * a, -sign * n.x)   # any tangent of n
        tangent = dr.normalize(si.dp_du - n * dr.dot(n, si.dp_du))
        s = dr.select(dr.all(si.dp_du == 0), fallback, tangent)
        si.sh_frame.s = s
        si.sh_frame.t = dr.cross(n, s)

    mi.SurfaceInteraction3f.initialize_sh_frame = initialize_sh_frame


class RadarChannel:
    """A room and one monostatic radar in it. The scene, arrays and solvers live as long as the object; the arrays are
    rebuilt only when `radar` changes, and the Mitsuba scene only when the number of targets does."""

    def __init__(self, room: Optional[dict] = None, *, origin=(0, 0, 0)):
        import drjit as dr
        import mitsuba as mi
        import sionna.rt as rt                      # selects the Mitsuba variant
        from sionna.rt import rcs

        if mi.variant().startswith("cuda"):
            _patch_shading_frame(dr, mi)
        self._dr, self._mi, self._rt, self._rcs = dr, mi, rt, rcs
        self.room = {**DEFAULT_ROOM, **(room or {})}
        # Sionna computes in float32: at city coordinates (kilometres) that is coarser than a heartbeat. The scene is
        # therefore built around (0, 0, 0) and `origin` is taken off in float64.
        self.origin = np.asarray(origin, dtype=np.float64)
        self._scene = self._build_room()            # around (0, 0, 0): a world position minus `origin`
        self._tx = rt.Transmitter(name="tx", position=mi.Point3f(0, 0, 1))
        self._rx = rt.Receiver(name="rx", position=mi.Point3f(0, 0, 1))
        self._scene.add([self._tx, self._rx])
        self._room_solver = rt.PathSolver(deterministic=True)
        self._target_solver = rcs.RCSSolver(deterministic=True)
        self._bodies: list = []      # every target ever built, kept for reuse: a scene does not free a removed one's name
        self._placed = 0             # the first `_placed` bodies are in the scene
        self._radar: Optional[dict] = None

    def compute(self, position, rotation_deg: dict, radar: dict, targets: list) -> tuple:
        """`position` (x, y, z) and `rotation_deg` {pitch, yaw, roll} pose the radar; `radar` is the `render.capture` block;
        `targets` are `{"position": (x, y, z), "rcs": m2}`. Returns `(h, meta, timing)`: complex64 `[rx_ant, tx_ant,
        taps]`, the `cir` block of `render.result`, and `{"solve_ms", "taps_ms"}`."""
        t0 = time.perf_counter()
        paths = self.trace(position, rotation_deg, radar, targets)
        t1 = time.perf_counter()

        taps = int(radar["taps"])
        h = paths.taps(bandwidth=float(radar["bandwidth"]), l_min=0, l_max=taps - 1, normalize_delays=False, out_type="numpy")
        h = np.ascontiguousarray(h[0, :, 0, :, 0, :], dtype=np.complex64)
        t2 = time.perf_counter()

        meta = {"tau0": 0.0, "fc": float(radar["frequency"]), "bw": float(radar["bandwidth"]),
                "rx_ant": h.shape[0], "tx_ant": h.shape[1], "taps": taps}
        return h, meta, {"solve_ms": (t1 - t0) * 1e3, "taps_ms": (t2 - t1) * 1e3}

    @property
    def scene(self):
        """The Sionna scene as the last `trace` left it: the room centred on (0, 0, 0), i.e. without `origin`, the devices
        `tx` and `rx`, and the targets. `radio.visualize` draws it."""
        return self._scene

    def trace(self, position, rotation_deg: dict, radar: dict, targets: list):
        """The evaluated `sionna.rt.Paths` that `compute` samples; the arguments are those of `compute`."""
        dr, mi = self._dr, self._mi
        if radar != self._radar:
            self._configure(radar)
        pose = mi.Point3f(*self._local(position))
        yaw, pitch, roll = (math.radians(rotation_deg[k]) for k in ("yaw", "pitch", "roll"))
        for device in (self._tx, self._rx):
            device.position = pose
            device.orientation = mi.Point3f(yaw, -pitch, roll)
        self._place(targets)

        depth = int(radar["max_depth"])
        # los=False: TX and RX share one point, and the direct path between them has zero length (infinite gain).
        paths = self._room_solver(self._scene, max_depth=depth, samples_per_src=SAMPLES, los=False, refraction=False, seed=SEED)
        if targets:
            echoes = self._target_solver(self._scene, max_depth=depth, samples_per_sp=SAMPLES, refraction=False, seed=SEED)
            paths = paths.concat(echoes)
        dr.eval(paths.a, paths.tau)
        dr.sync_thread()
        return paths

    def _local(self, position) -> list:
        return (np.asarray(position, dtype=np.float64) - self.origin).tolist()

    def _build_room(self):
        mi, rt, room = self._mi, self._rt, self.room
        x, y, z = room["size"]
        bed_x, bed_y = room["bed_size"]
        plate = room["bed_thickness"]

        def box(name, size, centre, material):
            to_world = mi.ScalarTransform4f().translate(list(centre)).scale([s / 2 for s in size])   # Mitsuba's cube spans -1..1
            mesh = mi.load_dict({"type": "cube", "face_normals": True, "to_world": to_world})
            return rt.SceneObject(mi_mesh=mesh, name=name, radio_material=material)

        scene = rt.load_scene()
        scene.edit(add=[
            box("walls", (x, y, z), (0, 0, z / 2), rt.ITURadioMaterial("room-walls", room["wall_material"], room["wall_thickness"])),
            box("bed", (bed_x, bed_y, plate), (0, 0, room["bed_z"] - plate / 2), rt.ITURadioMaterial("room-bed", "metal", plate)),
        ])
        return scene

    def _configure(self, radar: dict) -> None:
        def array(size):
            rows, cols = size
            return self._rt.PlanarArray(num_rows=int(rows), num_cols=int(cols), vertical_spacing=float(radar["spacing"]),
                                        horizontal_spacing=float(radar["spacing"]), pattern=radar["pattern"], polarization="V")

        # Setting the frequency updates every material of the scene, and Sionna 2.2.1 fails on a target's absorber: take
        # the targets and their materials out first. `_place` puts them back.
        self._radar = None      # until every setting is in: a rejected one must not pass for the previous radar
        self._place([])
        self._scene.remove([body.radio_material.name for body in self._bodies])
        self._scene.frequency = float(radar["frequency"])
        self._scene.bandwidth = float(radar["bandwidth"])
        self._scene.tx_array = array(radar["tx"])
        self._scene.rx_array = array(radar["rx"])
        self._radar = dict(radar)

    def _place(self, targets: list) -> None:
        n = len(targets)
        self._bodies += [self._rcs.ConstantRCSSensingTarget(name=f"chest-{i}") for i in range(len(self._bodies), n)]
        if n > self._placed:
            self._scene.edit(add=self._bodies[self._placed:n])
        elif n < self._placed:
            self._scene.edit(remove=self._bodies[n:self._placed])
        self._placed = n
        for body, target in zip(self._bodies, targets):
            body.position = self._mi.Point3f(*self._local(target["position"]))
            body.sigma = float(target["rcs"])
