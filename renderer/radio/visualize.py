"""Draw the propagation paths and the radio map of a scene, in the style of the Sionna RT paper (arXiv 2303.11103): the scene
from above, every path as a white line, the path gain painted on a horizontal plane, a colour bar.

    python -m radio.visualize room   [--capture capture_000600_101.json] [--out room.png]
    python -m radio.visualize munich [--out munich.png]
    python -m radio.visualize xml SCENE.xml --tx X Y Z --rx X Y Z [--camera X Y Z --look-at X Y Z] [--out tile.png]

`room` draws what the radar renderer traces: the test room of `channel.py` without its ceiling, the radar (TX and RX share one
point) and the chest target. Its lines are the paths radar -> chest -> radar, direct and over the walls, the bed, the floor and
the ceiling, and the room's own echoes. `munich` and `xml` draw the paths between a transmitter and a receiver outdoors.
Paths and map have the same interactions: line of sight and specular reflections; no refraction, diffraction or scattering.

Everything runs on the CPU, in the Mitsuba variant `llvm_ad_mono_polarized` (images: `llvm_ad_rgb`). Mitsuba's path integrator
does not compile for OptiX on NVIDIA driver 555.42.06: its C++ code emits the PTX instruction `copysign`, the driver rejects it
("New backend is missing implementation for PTX intrinsic optix.ptx.copysign.f32") and the process aborts without a Python
exception. The replacement in `channel.py` reaches only Python code, so the CUDA variants cannot draw there.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time

import numpy as np

import mitsuba as mi

mi.set_variant("llvm_ad_mono_polarized")            # before the first import of sionna.rt, which selects CUDA otherwise

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.patheffects  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import sionna.rt as rt  # noqa: E402
import sionna.rt.renderer as rt_renderer  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

from .channel import SEED, RadarChannel  # noqa: E402

BLUE, GREEN, WHITE, GREY = (0.05, 0.2, 1.0), (0.1, 0.8, 0.2), (1.0, 1.0, 1.0), (0.45, 0.45, 0.45)      # linear RGB
FOV = 45.0                          # degrees, horizontal
PATH_PX, DEVICE_PX = 2.2, 32        # diameter of a line and of a device at the camera's look-at point, pixels of a 1600 px wide image
MAP_DROP = 0.02                     # m, see `Stages.radio_map`

# The default radar of `sensor.radar.uwb`, and its pose in PythonAPI/examples/radar_vitals.py at 2.0 m from the chest.
RADAR = {"tx": [1, 1], "rx": [1, 2], "spacing": 0.5, "pattern": "iso", "taps": 64}
CHEST = (0.0, 0.0, 0.8)
CHEST_RCS = 0.1
DISTANCE, MOUNT_Z, AZIMUTH = 2.0, 2.5, 37.0

MUNICH_TX, MUNICH_RX = (8.5, 21.0, 27.0), (45.0, 90.0, 1.5)
MUNICH_CAMERA, MUNICH_LOOK_AT = (-170.0, 210.0, 190.0), (10.0, 60.0, 5.0)


class Stages:
    """The steps of one figure; each prints its duration."""

    def __init__(self):
        self.start = self.last = time.perf_counter()

    def done(self, stage: str, detail: str = "") -> None:
        now = time.perf_counter()
        print(f"{stage:<10} {now - self.last:8.2f} s  {detail}".rstrip(), flush=True)
        self.last = now

    def paths_done(self, paths) -> int:
        """The number of paths. None at all is a result, not an error: the radio map is drawn without lines."""
        n = int(paths.valid.numpy().sum())
        self.done("paths", f"{n} paths")
        return n

    def radio_map(self, scene, a, centre, size, cell: float):
        # A map exactly level with a device or a scattering point would cut its sphere and the lines ending there.
        centre = (centre[0], centre[1], centre[2] - MAP_DROP)
        radio_map = rt.RadioMapSolver()(scene, center=mi.Point3f(*centre), size=mi.Point2f(*size), orientation=mi.Point3f(0, 0, 0),
                                        cell_size=mi.Point2f(cell, cell), samples_per_tx=a.rm_samples, max_depth=a.max_depth,
                                        refraction=False, seed=SEED)
        gain = radio_map.path_gain.numpy()
        reached = gain[gain > 0]
        if reached.size == 0:
            raise SystemExit(f"the transmitter reaches no cell of the radio map at z = {centre[2]:g} m: nothing to draw")
        low, mid, high = 10 * np.log10(np.percentile(reached, (5, 50, 95)))
        self.done("radio map", f"{gain.shape[-1]} x {gain.shape[-2]} cells of {cell:g} m, {reached.size} reached, "
                               f"path gain {low:.1f} / {mid:.1f} / {high:.1f} dB (5 / 50 / 95 %)")
        return radio_map


def through_map(p0, p1, camera, centre, half, top: float) -> list:
    """The part of a segment below the map that `camera` sees through the map (`centre`, half sizes `half`), as a line at
    height `top` just above it; empty when there is none."""
    p0, p1 = (camera + (p - camera) * (camera[2] - top) / (camera[2] - p[2]) for p in (p0, p1))
    step = p1 - p0
    start, end = 0.0, 1.0
    for axis in (0, 1):                             # clip to the rectangle of the map
        low, high = centre[axis] - half[axis] - p0[axis], centre[axis] + half[axis] - p0[axis]
        if abs(step[axis]) < 1e-9:
            if not low <= 0 <= high:
                return []
            continue
        first, last = sorted((low / step[axis], high / step[axis]))
        start, end = max(start, first), min(end, last)
    return [(p0 + start * step, p0 + end * step, GREY)] if end - start > 1e-6 else []


def path_lines(p0, p1, camera, centre, half, radius: float) -> list:
    """The lines (start, end, colour) of `radius` that draw the path segment `p0`-`p1`: white above the map; grey below it,
    where the camera sees the segment through the map. Points and `half` are numpy arrays, metres."""
    map_z, top = centre[2], centre[2] + 2 * radius
    if p0[2] > p1[2]:
        p0, p1 = p1, p0
    if p0[2] >= map_z or camera[2] <= top:
        return [(p0, p1, WHITE)]
    if p1[2] <= map_z:
        return through_map(p0, p1, camera, centre, half, top)
    cut = p0 + (p1 - p0) * (map_z - p0[2]) / (p1[2] - p0[2])
    return [*through_map(p0, cut, camera, centre, half, top), (cut, p1, WHITE)]


def style_paths(radius: float, camera, radio_map) -> list:
    """Make `Scene.render` draw every path as white lines of `radius` metres. Sionna 2.2.1 colours the segments by interaction,
    fixes their radius by the size of the scene, and has no option for either. A segment that several paths share is drawn
    once: it is the same line. Returns a list that receives the key of every path shape the renderer hands over.

    The map is opaque and would hide the legs below it (reflections on the floor, the bed, the ground). They are drawn in grey
    where the camera would see them through the map: moved along the line of sight to just above it, which leaves their place
    in the image unchanged. What the camera would see beside the map, through a wall of the room for one, is left out."""
    build = rt_renderer.get_overlay_scene
    camera = np.asarray(camera, dtype=np.float64)
    centre, half = radio_map.center.numpy().ravel(), radio_map.size.numpy().ravel() / 2
    styled = []

    def overlay(*args, **kwargs):
        scene, seen = {}, set()
        for key, shape in build(*args, **kwargs).items():
            if not key.startswith("path-"):
                scene[key] = shape
                continue
            styled.append(key)
            ends = [np.asarray(shape[end], dtype=np.float64) for end in ("p0", "p1")]
            segment = frozenset(tuple(np.round(end, 3).tolist()) for end in ends)
            if len(segment) < 2 or segment in seen:
                continue
            seen.add(segment)
            for i, (p0, p1, colour) in enumerate(path_lines(*ends, camera, centre, half, radius)):
                scene[f"{key}-{i}"] = {"type": "cylinder", "p0": p0, "p1": p1, "radius": radius,
                                       "light": {"type": "area", "radiance": {"type": "rgb", "value": colour}}}
        return scene

    rt_renderer.get_overlay_scene = overlay
    return styled


def draw(scene, paths, n_paths: int, radio_map, a, camera, look_at, title: str, legend: list, clip_at=None) -> None:
    """Render and write the figure: the image at `--resolution`, a title and legend above and below it, the colour bar at its right."""
    metres_per_px = 2 * math.dist(camera, look_at) * math.tan(math.radians(FOV / 2)) / 1600
    styled = style_paths(PATH_PX / 2 * metres_per_px, camera, radio_map)
    for device in (*scene.transmitters.values(), *scene.receivers.values()):
        device.display_radius = DEVICE_PX / 2 * metres_per_px

    width, height = a.resolution
    image = scene.render(camera=rt.Camera(position=mi.Point3f(*camera), look_at=mi.Point3f(*look_at)), fov=FOV, paths=paths,
                         radio_map=radio_map, rm_vmin=a.vmin, rm_vmax=a.vmax, rm_cmap="viridis", resolution=(width, height),
                         num_samples=a.spp, clip_at=clip_at, return_bitmap=True)
    if n_paths and not styled:
        raise RuntimeError(f"none of the {n_paths} paths was styled: `style_paths` was written for sionna-rt 2.2.1, whose "
                           f"`renderer.get_overlay_scene` names their shapes `path-*`; this is sionna-rt {rt.__version__}")
    pixels = np.array(image.convert(component_format=mi.Struct.Type.UInt8, srgb_gamma=True))

    dpi = width / 10.0
    top, bottom, right = (round(inches * dpi) for inches in (0.4, 0.45, 1.1))
    full_w, full_h = width + right, height + top + bottom
    fig = plt.figure(figsize=(full_w / dpi, full_h / dpi), dpi=dpi)
    ax = fig.add_axes([0, bottom / full_h, width / full_w, height / full_h])
    ax.imshow(pixels, interpolation="nearest", aspect="auto")
    ax.axis("off")
    cax = fig.add_axes([(width + 0.15 * dpi) / full_w, (bottom + 0.05 * height) / full_h, 0.2 * dpi / full_w, 0.9 * height / full_h])
    norm = matplotlib.colors.Normalize(vmin=a.vmin, vmax=a.vmax)
    fig.colorbar(matplotlib.cm.ScalarMappable(norm=norm, cmap="viridis"), cax=cax, extend="both", label="Path gain [dB]")
    fig.text(0.5 * width / full_w, (height + bottom + 0.5 * top) / full_h, title, ha="center", va="center", fontsize=11)
    path = Line2D([], [], color="white", linewidth=2, path_effects=[matplotlib.patheffects.withStroke(linewidth=3.5, foreground="0.4")],
                  label="propagation paths (grey: below the map)" if n_paths else "propagation paths: none")
    dots = [Line2D([], [], color=color, marker=marker, markersize=8, linestyle="", label=label) for color, marker, label in legend]
    fig.legend(handles=[*dots, path], loc="center", ncols=len(legend) + 1, frameon=False, fontsize=10,
               bbox_to_anchor=(0.5 * width / full_w, 0.5 * bottom / full_h))
    fig.savefig(a.out, dpi=dpi)
    plt.close(fig)


def default(value, fallback):
    return fallback if value is None else value


def room(a, stages: Stages) -> None:
    if a.capture:
        with open(a.capture) as f:
            capture = json.load(f)
        radar, targets = capture["radar"], capture["targets"]
        location, rotation = capture["transform"]["location"], capture["transform"]["rotation"]
        position = (location["x"], location["y"], location["z"])
        channel = RadarChannel(capture["room"], origin=capture["origin"])
        when = f", frame {capture['frame']} (t = {capture['timestamp']:g} s)"
    else:
        radar = {**RADAR, "frequency": a.frequency, "bandwidth": a.bandwidth, "max_depth": a.max_depth}
        targets = [{"position": CHEST, "rcs": CHEST_RCS}]
        elevation, azimuth = math.asin((MOUNT_Z - CHEST[2]) / DISTANCE), math.radians(AZIMUTH)
        position = (CHEST[0] + DISTANCE * math.cos(elevation) * math.cos(azimuth),
                    CHEST[1] + DISTANCE * math.cos(elevation) * math.sin(azimuth), MOUNT_Z)
        rotation = {"pitch": -math.degrees(elevation), "yaw": AZIMUTH - 180.0, "roll": 0.0}
        channel = RadarChannel()
        when = ""
    a.max_depth = int(radar["max_depth"])           # the map follows the paths
    stages.done("scene load", "test room")

    paths = channel.trace(position, rotation, radar, targets)
    n_paths = stages.paths_done(paths)

    scene = channel.scene
    size_x, size_y, size_z = channel.room["size"]
    a.vmin, a.vmax = default(a.vmin, -65.0), default(a.vmax, -50.0)
    radio_map = stages.radio_map(scene, a, (0.0, 0.0, default(a.rm_height, CHEST[2])), (size_x, size_y), default(a.rm_cell, 0.05))

    scene.get("tx").color = scene.get("rx").color = BLUE
    for body in scene.sensing_targets.values():
        body.radio_material.color = GREEN
        body.display_opacity = 1.0
    camera, look_at = default(a.camera, (-2.9, -5.4, 9.3)), default(a.look_at, (0.05, 0.2, 1.2))
    draw(scene, paths, n_paths, radio_map, a, camera, look_at,
         f"UWB radar in the test room{when}, {radar['frequency'] / 1e9:.4f} GHz: paths with up to {a.max_depth} interactions, the chest counting as one",
         [(BLUE, "o", "radar (TX and RX)"), (GREEN, "s", "chest target")],
         clip_at=size_z - 0.01)                     # takes the ceiling off
    stages.done("render", f"{a.resolution[0]} x {a.resolution[1]}, {a.spp} spp")


def outdoor(a, stages: Stages, filename: str, name: str, tx, rx, camera, look_at) -> None:
    scene = rt.load_scene(filename)
    scene.frequency, scene.bandwidth = a.frequency, a.bandwidth
    scene.tx_array = scene.rx_array = rt.PlanarArray(num_rows=1, num_cols=1, pattern="iso", polarization="V")
    scene.add([rt.Transmitter("tx", position=mi.Point3f(*tx), color=BLUE), rt.Receiver("rx", position=mi.Point3f(*rx), color=GREEN)])
    stages.done("scene load", filename)

    paths = rt.PathSolver()(scene, max_depth=a.max_depth, refraction=False, seed=SEED)
    n_paths = stages.paths_done(paths)

    box = scene.mi_scene.bbox()
    centre, extent = box.center(), box.extents()
    a.vmin, a.vmax = default(a.vmin, -120.0), default(a.vmax, -60.0)
    radio_map = stages.radio_map(scene, a, (centre.x, centre.y, default(a.rm_height, rx[2])), (extent.x, extent.y), default(a.rm_cell, 2.0))

    draw(scene, paths, n_paths, radio_map, a, camera, look_at,
         f"{name}, {a.frequency / 1e9:.4f} GHz: line of sight and up to {a.max_depth} reflections",
         [(BLUE, "o", "transmitter"), (GREEN, "o", "receiver")])
    stages.done("render", f"{a.resolution[0]} x {a.resolution[1]}, {a.spp} spp")


def view_from_above(tx, rx) -> tuple:
    """Camera and look-at point for a link of an unknown scene: behind the receiver and high above it, looking along the link,
    so that the buildings beside it do not hide its ends."""
    tx, rx = np.asarray(tx, dtype=np.float64), np.asarray(rx, dtype=np.float64)
    middle, along = (tx + rx) / 2, (rx - tx)[:2]
    span = max(float(np.linalg.norm(along)), 20.0)
    back = along / np.linalg.norm(along) if along.any() else np.array([0.0, -1.0])
    return (middle + span * np.array([1.5 * back[0], 1.5 * back[1], 2.2])).tolist(), middle.tolist()


def writable_output(path: str) -> str:
    """The absolute path of the PNG, with its directory created; OSError when the PNG cannot be written there."""
    out = os.path.abspath(path)
    parent = os.path.dirname(out)
    os.makedirs(parent, exist_ok=True)
    if os.path.isdir(out):
        raise IsADirectoryError(f"{out} is a directory")
    if not os.access(parent, os.W_OK) or (os.path.exists(out) and not os.access(out, os.W_OK)):
        raise PermissionError(f"{out} is not writable")
    return out


def main():
    frame = ("Frame: room: relative to the centre of the room's floor, also with --capture, whose own coordinates are world "
             "coordinates; munich and xml: the frame of the scene file")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out", default=None, help="PNG to write; default: <figure>.png")
    common.add_argument("--frequency", type=float, default=7.9872e9, help="Hz")
    common.add_argument("--bandwidth", type=float, default=499.2e6, help="Hz")
    common.add_argument("--max-depth", type=int, default=3, help="interactions per path; in the room the chest counts as one, so a chest path has at most max_depth - 1 reflections")
    common.add_argument("--resolution", type=int, nargs=2, default=(1600, 1000), metavar=("W", "H"), help="pixels of the scene image")
    common.add_argument("--spp", type=int, default=128, help="camera rays per pixel")
    common.add_argument("--rm-cell", type=float, default=None, help="cell of the radio map, m; default 0.05 in the room, else 2")
    common.add_argument("--rm-height", type=float, default=None,
                        help="z of the radio map, m; default: 0.8 (chest height) in the room, else the receiver's z. " + frame)
    common.add_argument("--rm-samples", type=int, default=50_000_000, help="rays of the radio map")
    common.add_argument("--vmin", type=float, default=None, help="dB at the lower end of the colours; default -65 in the room, else -120")
    common.add_argument("--vmax", type=float, default=None, help="dB at the upper end of the colours; default -50 in the room, else -60")
    common.add_argument("--camera", type=float, nargs=3, default=None, metavar=("X", "Y", "Z"), help="position of the camera, m. " + frame)
    common.add_argument("--look-at", type=float, nargs=3, default=None, metavar=("X", "Y", "Z"),
                        help="point in the middle of the image, m. " + frame)

    ap = argparse.ArgumentParser(prog="python -m radio.visualize", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    figures = ap.add_subparsers(dest="figure", required=True)
    p = figures.add_parser("room", parents=[common], help="the radar in the test room")
    p.add_argument("--capture", default=None, help="a capture_<frame>_<sensor>.json of the radio renderer (--save-captures): draw its room, radar and "
                                                   "targets; its radar block replaces --frequency, --bandwidth and --max-depth")
    figures.add_parser("munich", parents=[common], help="Sionna's Munich scene")
    p = figures.add_parser("xml", parents=[common], help="any Sionna scene file")
    p.add_argument("scene", metavar="SCENE.xml")
    p.add_argument("--tx", type=float, nargs=3, required=True, metavar=("X", "Y", "Z"), help="transmitter, m, in the frame of the scene file")
    p.add_argument("--rx", type=float, nargs=3, required=True, metavar=("X", "Y", "Z"), help="receiver, m, in the frame of the scene file")
    a = ap.parse_args()
    try:
        a.out = writable_output(a.out or f"{a.figure}.png")
    except OSError as e:
        ap.error(f"--out: {e}")

    stages = Stages()
    if a.figure == "room":
        room(a, stages)
    elif a.figure == "munich":
        outdoor(a, stages, rt.scene.munich, "Munich", MUNICH_TX, MUNICH_RX,
                default(a.camera, MUNICH_CAMERA), default(a.look_at, MUNICH_LOOK_AT))
    else:
        camera, look_at = view_from_above(a.tx, a.rx)
        name = os.path.basename(os.path.dirname(os.path.abspath(a.scene))) or a.scene
        outdoor(a, stages, a.scene, name, a.tx, a.rx, default(a.camera, camera), default(a.look_at, look_at))
    print(f"{'total':<10} {time.perf_counter() - stages.start:8.2f} s  {mi.variant()}")
    print(a.out)


if __name__ == "__main__":
    main()
