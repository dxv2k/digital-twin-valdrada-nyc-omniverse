"""UWB radar vital signs, end to end: a supine patient in the test room, a radar aimed at the chest, 30 s of simulation, and
the breathing and heart rates read back from the radar's channel impulse responses.

Needs a running core and the radio renderer (renderer/radio) attached to it: see docs/how-to/run-the-radio-renderer.md.

    python radar_vitals.py [--host 127.0.0.1] [--port 2000] [--distance 2.0] [--breath-hz 0.25] [--heart-hz 1.2]
                           [--save _out/uwb/case.npz]

--save writes the frames with the ground truth; radar_plots.py draws them. Needs numpy.
"""
import argparse
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))   # run from a source checkout
import spatialtwin  # noqa: E402
from spatialtwin import Location, Rotation, Transform  # noqa: E402
from spatialtwin.radar import vitals  # noqa: E402

DT = 0.05           # s per tick (20 Hz)
CHEST_Z = 0.8       # m above the room's floor
MOUNT_Z = 2.5       # m, the highest radar mount (the ceiling is at 2.8)
AZIMUTH = 37.0      # degrees, towards a corner of the 5 x 4 m room: 3 m from the chest still fits


def radar_transform(chest: Location, distance: float) -> Transform:
    """`distance` metres from the chest and as steeply above it as MOUNT_Z allows, looking at it. The chest moves
    vertically, and only its motion along the line of sight changes the echo's phase."""
    elevation = math.asin(min(1.0, (MOUNT_Z - CHEST_Z) / distance))
    azimuth = math.radians(AZIMUTH)
    offset = Location(math.cos(elevation) * math.cos(azimuth), math.cos(elevation) * math.sin(azimuth), math.sin(elevation))
    return Transform(chest + offset * distance, Rotation(pitch=-math.degrees(elevation), yaw=AZIMUTH - 180.0))


def solve_ms(world, sensor) -> float:
    """The renderer's own solve time in the last tick, nan when it was not reported."""
    for row in world.last_tick["timing"]["sensors"]:
        if sensor.id in row["sensors"]:
            return float((row.get("renderer") or {}).get("solve_ms", math.nan))
    return math.nan


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2000)
    ap.add_argument("--distance", type=float, default=2.0, help="radar to chest, m (about 0.5 to 3 fits in the room)")
    ap.add_argument("--breath-hz", type=float, default=0.25)
    ap.add_argument("--breath-mm", type=float, default=4.0)
    ap.add_argument("--heart-hz", type=float, default=1.2)
    ap.add_argument("--heart-mm", type=float, default=0.3)
    ap.add_argument("--rcs", type=float, default=0.1, help="chest radar cross-section, m2")
    ap.add_argument("--ticks", type=int, default=600, help="frames at 20 Hz; the rates need about 30 s")
    ap.add_argument("--origin", type=float, nargs=3, default=(0.0, 0.0, 0.0), metavar=("X", "Y", "Z"),
                    help="the room's origin in the world, as the radio renderer was started with")
    ap.add_argument("--save", default=None, help="write the frames and the ground truth to this .npz")
    a = ap.parse_args()

    client = spatialtwin.Client(a.host, a.port)
    client.set_timeout(120.0)                      # the first capture compiles the ray tracing kernels
    print(client.wait_for_renderer(timeout=300, name="sionna", progress=print))
    world = client.get_world()
    world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=DT))
    lib = world.get_blueprint_library()

    chest = Location(*a.origin) + Location(0, 0, CHEST_Z)
    patient_bp = lib.find("static.patient")
    for name in ("breath_hz", "breath_mm", "heart_hz", "heart_mm", "rcs"):
        patient_bp.set_attribute(name, getattr(a, name))
    pose = radar_transform(chest, a.distance)

    actors, frames, tick_ms, solver_ms = [], [], [], []
    try:
        actors.append(world.spawn_actor(patient_bp, Transform(chest)))
        radar = world.spawn_actor(lib.find("sensor.radar.uwb"), pose)
        actors.append(radar)
        radar.listen(frames.append)
        for _ in range(a.ticks):
            t0 = time.perf_counter()
            world.tick(raise_on_sensor_error=True)
            tick_ms.append((time.perf_counter() - t0) * 1e3)
            solver_ms.append(solve_ms(world, radar))
        radar.stop()
    finally:
        for actor in reversed(actors):
            actor.destroy()
        client.close()

    est = vitals(frames)
    truth = frames[0].truth
    warm = np.array(tick_ms[1:])                   # the first tick includes the kernel compilation
    case = f"{a.distance:g} m"
    print()
    print("case    | rr true |  rr est | rr err | hr true |  hr est | hr err | tick mean ms | tick p95 ms | solve mean ms")
    print("--------|---------|---------|--------|---------|---------|--------|--------------|-------------|--------------")
    print(f"{case:<7} | {truth['rr_bpm']:7.2f} | {est['rr_bpm']:7.2f} | {est['rr_bpm'] - truth['rr_bpm']:+6.2f} | {truth['hr_bpm']:7.2f} | "
          f"{est['hr_bpm']:7.2f} | {est['hr_bpm'] - truth['hr_bpm']:+6.2f} | {warm.mean():12.1f} | {np.percentile(warm, 95):11.1f} | "
          f"{np.mean(solver_ms[1:]):13.1f}")
    print(f"rates per minute; {len(frames)} frames at {1 / DT:g} Hz; first tick {tick_ms[0]:.0f} ms, not in the statistics")

    if a.save:
        os.makedirs(os.path.dirname(os.path.abspath(a.save)), exist_ok=True)
        np.savez_compressed(
            a.save, h=np.stack([f.to_numpy() for f in frames]), t=[f.timestamp for f in frames], fps=1 / DT,
            fc=frames[0].fc, bw=frames[0].bw, tau0=frames[0].tau0, displacement_mm=[f.truth["displacement_mm"] for f in frames],
            los=(pose.location.z - chest.z) / a.distance,       # the share of the (vertical) chest motion along the line of sight
            range_m=a.distance, rr_bpm=truth["rr_bpm"], hr_bpm=truth["hr_bpm"], step_ms=tick_ms, solve_ms=solver_ms)
        print("wrote", a.save)


if __name__ == "__main__":
    main()
