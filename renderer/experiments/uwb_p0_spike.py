"""UWB radar feasibility run (P0): can Sionna RT produce channel impulse responses whose phase carries breathing and heartbeat?

No core and no protocol: the chest of one supine patient moves in the test room of `renderer/radio/channel.py`, a ceiling-side
1 TX / 1x2 RX radar at 7.9872 GHz / 499.2 MHz is traced for 600 steps at 20 Hz, and the breathing and heart rates are read back
from the phase of the chest tap by `spatialtwin.radar.analyze`. Prints true against estimated rates, ms per step and GPU
memory; writes the frames, the channel's metadata and the true displacement to --out (npz, the layout
`PythonAPI/examples/radar_plots.py` reads).

    CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=1 python renderer/experiments/uwb_p0_spike.py --distance 2.0

CUDA_DEVICE_ORDER matters on a host with several GPUs: CUDA numbers them fastest first by default, nvidia-smi by PCI bus.
"""
import argparse
import math
import os
import sys
import time

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path[:0] = [ROOT, os.path.join(ROOT, "PythonAPI")]
from renderer.radio.channel import RadarChannel, chest_point, gpu_memory_mb  # noqa: E402
from spatialtwin.radar import analyze  # noqa: E402

RADAR = {"frequency": 7.9872e9, "bandwidth": 499.2e6, "tx": [1, 1], "rx": [1, 2], "spacing": 0.5, "pattern": "iso",
         "taps": 64, "max_depth": 3}
CHEST = np.array([0.0, 0.0, 0.8])
MOUNT_Z = 2.5            # m, the highest radar mount (the ceiling is at 2.8)
AZIMUTH = 37.0           # degrees, towards a corner of the 5 x 4 m room: 3 m from the chest still fits


def radar_pose(distance):
    """A radar `distance` metres from the chest and as steeply above it as MOUNT_Z allows (the chest moves vertically, and
    only its motion along the line of sight changes the phase), aimed at the chest: (position, rotation)."""
    elevation = math.asin(min(1.0, (MOUNT_Z - CHEST[2]) / distance))
    azimuth = math.radians(AZIMUTH)
    out = np.array([math.cos(elevation) * math.cos(azimuth), math.cos(elevation) * math.sin(azimuth), math.sin(elevation)])
    return CHEST + distance * out, {"pitch": -math.degrees(elevation), "yaw": AZIMUTH - 180.0, "roll": 0.0}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--breath-hz", type=float, default=0.25)
    ap.add_argument("--heart-hz", type=float, default=1.2)
    ap.add_argument("--distance", type=float, default=2.0, help="radar to chest, m")
    ap.add_argument("--steps", type=int, default=600)
    ap.add_argument("--fps", type=float, default=20.0)
    ap.add_argument("--out", default=None, help="default _out/uwb/p0_rr<..>_hr<..>_<..>m.npz")
    a = ap.parse_args()

    record = {"location": dict(zip("xyz", CHEST.tolist())), "rotation": {"pitch": 0.0, "yaw": 0.0, "roll": 0.0},
              "breath_hz": a.breath_hz, "breath_mm": 4.0, "heart_hz": a.heart_hz, "heart_mm": 0.3, "rcs": 0.1}
    position, rotation = radar_pose(a.distance)

    t0 = time.perf_counter()
    channel = RadarChannel()
    build_ms = (time.perf_counter() - t0) * 1e3

    t = np.arange(a.steps) / a.fps
    chest = np.array([chest_point(record, s) for s in t])
    frames, step_ms, solve_ms, memory = [], [], [], []
    for k in range(a.steps):
        t0 = time.perf_counter()
        h, meta, timing = channel.compute(position, rotation, RADAR, [{"position": chest[k], "rcs": record["rcs"]}])
        step_ms.append((time.perf_counter() - t0) * 1e3)
        solve_ms.append(timing["solve_ms"])
        frames.append(h)
        if k % 50 == 0 or k == a.steps - 1:
            memory.append(gpu_memory_mb())       # outside the timed part
    h = np.stack(frames)
    memory = [m for m in memory if m is not None]
    peak_mb = max(memory) if memory else None

    true_rr, true_hr = 60 * a.breath_hz, 60 * a.heart_hz
    result = analyze(h, fps=a.fps, meta=meta)
    rr, hr = result["rr_bpm"], result["hr_bpm"]
    warm = np.array(step_ms[1:])
    los = float((position - CHEST)[2] / a.distance)     # the chest normal is +z: radial motion = los * displacement
    print(f"case        breath {a.breath_hz} Hz, heart {a.heart_hz} Hz, {a.distance} m, {a.steps} steps at {a.fps:g} Hz")
    print(f"radar       at {np.round(position, 3).tolist()}, line-of-sight share of the chest motion {los:.3f}")
    print(f"chest tap   {result['bin']} ({result['range_m']:.2f} m)")
    print(f"rr /min     true {true_rr:.2f}  estimated {rr:.2f}  error {rr - true_rr:+.2f}  (target 1)")
    print(f"hr /min     true {true_hr:.2f}  estimated {hr:.2f}  error {hr - true_hr:+.2f}  (target 5)")
    print(f"ms/step     mean {warm.mean():.1f}  p50 {np.percentile(warm, 50):.1f}  p95 {np.percentile(warm, 95):.1f}  (steps 2..{a.steps})")
    print(f"warm-up     scene build {build_ms:.0f} ms, first step {step_ms[0]:.0f} ms")
    print("GPU memory  " + (f"peak {peak_mb:.0f} MiB (nvidia-smi compute-apps of this pid, read every 50 steps)" if peak_mb is not None
                            else "unmeasured (nvidia-smi does not list this process)"))

    out = a.out or f"_out/uwb/p0_rr{true_rr:g}_hr{true_hr:g}_{a.distance:g}m.npz"
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    np.savez_compressed(out, h=h, t=t, fps=a.fps, fc=meta["fc"], bw=meta["bw"], tau0=meta["tau0"],
                        displacement_mm=(chest - CHEST)[:, 2] * 1e3, los=los, range_m=a.distance, rr_bpm=true_rr, hr_bpm=true_hr,
                        step_ms=step_ms, solve_ms=solve_ms, gpu_mb=np.nan if peak_mb is None else peak_mb)
    print("wrote", out)
    return 0 if abs(rr - true_rr) <= 1 and abs(hr - true_hr) <= 5 else 1


if __name__ == "__main__":
    sys.exit(main())
