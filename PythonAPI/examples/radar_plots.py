"""Figures of UWB radar vital-sign runs, from the .npz files of radar_vitals.py --save or renderer/experiments/uwb_p0_spike.py.

    python radar_plots.py run1.npz [run2.npz ...] [--out _out/uwb]

Writes, per run, <name>_range_time.png (magnitude over range and time, the chest tap marked) and <name>_displacement.png
(chest motion from the unwrapped phase of that tap, over the true motion along the line of sight), and for all runs together
spectrum.png (one panel per run, estimated and true rates marked). Needs numpy and matplotlib.
"""
import argparse
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))   # run from a source checkout

C = 299792458.0
MAX_RANGE_M = 6.0
WINDOW_S = 30.0


def plot_range_time(run, result, title, path):
    magnitude = result["magnitude"]
    t = run["t"] - run["t"][0]
    spacing = C / float(run["bw"]) / 2
    first = C * float(run["tau0"]) / 2
    fig, ax = plt.subplots(figsize=(8, 4.5), layout="constrained")
    image = ax.imshow(20 * np.log10(np.maximum(magnitude.T, 1e-12)), origin="lower", aspect="auto", interpolation="nearest", cmap="viridis",
                      extent=(t[0], t[-1], first - spacing / 2, first + (magnitude.shape[1] - 0.5) * spacing))
    ax.axhline(result["range_m"], color="tab:red", ls="--", lw=1.2,
               label=f"chest tap {result['bin']} ({result['range_m']:.2f} m; true range {float(run['range_m']):.2f} m)")
    ax.set(xlabel="time (s)", ylabel="range (m)", title=f"{title}: channel magnitude", ylim=(first - spacing / 2, MAX_RANGE_M))
    ax.legend(loc="upper right")
    fig.colorbar(image, ax=ax, label="|h| (dB)")
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_displacement(run, result, title, path):
    t = run["t"] - run["t"][0]
    keep = t <= WINDOW_S
    true = run["displacement_mm"] * float(run["los"])
    fig, ax = plt.subplots(figsize=(9, 3.8), layout="constrained")
    ax.plot(t[keep], (true - true.mean())[keep], color="black", lw=2.5, alpha=0.35, label="true, along the line of sight")
    ax.plot(t[keep], result["displacement_mm"][keep], color="tab:blue", lw=1.0, label="from the unwrapped phase")
    ax.set(xlabel="time (s)", ylabel="displacement towards the radar (mm)", title=f"{title}: chest motion", xlim=(0, t[keep][-1]))
    ax.legend(loc="upper right")
    ax.grid(alpha=0.3)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_spectra(cases, path):
    fig, axes = plt.subplots(len(cases), 1, figsize=(9, 3.2 * len(cases)), squeeze=False, layout="constrained")
    for ax, (title, run, result) in zip(axes[:, 0], cases):
        spectrum = result["spectrum"] / result["spectrum"].max()
        ax.semilogy(result["freqs_hz"] * 60, spectrum, color="0.3", lw=1.0)
        for name, key, colour in (("breathing", "rr_bpm", "tab:blue"), ("heart", "hr_bpm", "tab:red")):
            true, estimated = float(run[key]), result[key]
            ax.axvline(true, color=colour, lw=4, alpha=0.25, label=f"{name}, true {true:.1f}/min")
            ax.axvline(estimated, color=colour, lw=1.2, ls="--", label=f"{name}, estimated {estimated:.1f}/min")
        ax.set(xlim=(0, 180), ylim=(1e-5, 2), xlabel="rate (per minute)", ylabel="amplitude (relative)", title=title)
        ax.legend(loc="upper right", fontsize="small")
        ax.grid(alpha=0.3)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", help=".npz files")
    ap.add_argument("--out", default="_out/uwb")
    a = ap.parse_args()

    from spatialtwin.radar import analyze

    os.makedirs(a.out, exist_ok=True)
    cases = []
    for file in a.runs:
        name = os.path.splitext(os.path.basename(file))[0]
        with np.load(file) as data:
            run = {k: data[k] for k in data.files}
        result = analyze(run["h"], fps=float(run["fps"]), meta={k: float(run[k]) for k in ("fc", "bw", "tau0")})
        title = f"{name} ({float(run['range_m']):g} m)"
        plot_range_time(run, result, title, os.path.join(a.out, name + "_range_time.png"))
        plot_displacement(run, result, title, os.path.join(a.out, name + "_displacement.png"))
        cases.append((title, run, result))
        print(f"{name}: rr true {float(run['rr_bpm']):.2f} estimated {result['rr_bpm']:.2f}, "
              f"hr true {float(run['hr_bpm']):.2f} estimated {result['hr_bpm']:.2f}")
    plot_spectra(cases, os.path.join(a.out, "spectrum.png"))
    print(f"wrote {2 * len(cases) + 1} figures to {a.out}")


if __name__ == "__main__":
    main()
