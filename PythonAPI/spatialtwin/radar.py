"""Vital signs from a series of UWB radar channel impulse responses (sensor.radar.uwb). Needs numpy.

The chest tap is the one whose clutter-removed slow-time variance is largest. Each antenna pair's samples of that tap
lie on an arc around the static reflections; the arc's centre is fitted and removed, and the unwrapped phase around it
gives the chest displacement (positive towards the radar). Breathing is the spectral peak in 0.1-0.7 Hz; the heartbeat
is the peak in 0.8-3.0 Hz after the breathing sinusoid and its 2nd and 3rd harmonics are fitted and subtracted, so a
heart rate equal to 2 or 3 times the breathing rate cannot be measured.

    frames = []
    sensor.listen(frames.append)
    ...   # about 30 s of simulation
    spatialtwin.radar.vitals(frames)   # {"rr_bpm": ..., "hr_bpm": ...}
"""
from __future__ import annotations

import math

from .sensor_data import SPEED_OF_LIGHT, _need_numpy

__all__ = ["analyze", "vitals"]

BREATH_HZ = (0.1, 0.7)
HEART_HZ = (0.8, 3.0)
SEARCH_RANGE_M = (0.3, 6.0)


def analyze(frames, *, fps=None, meta=None) -> dict:
    """`frames`: a list of RadarCIR in time order (fps defaults to the median timestamp step), or a complex array
    [T, rx, tx, taps] with `meta` {"fc", "bw", "tau0"} and `fps`.

    Returns bin (chest tap), range_m, magnitude [T, taps] (mean over antennas), phase [T] (unwrapped, rad, zero mean),
    displacement_mm [T] (linearly detrended), freqs_hz, spectrum (of displacement_mm), rr_bpm, hr_bpm (nan when the
    band holds no peak) and fps.

    ValueError: fewer than 3 frames, a record shorter than one period of the slowest breathing rate (10 s, i.e.
    10 * fps frames), or a non-finite sample."""
    np = _need_numpy("spatialtwin.radar")
    if len(frames) < 3:
        raise ValueError(f"need at least 3 frames, got {len(frames)}")
    if isinstance(frames, np.ndarray):
        if meta is None or fps is None:
            raise ValueError("an array input needs meta={'fc', 'bw', 'tau0'} and fps")
        x = frames
        fc, bw, tau0 = float(meta["fc"]), float(meta["bw"]), float(meta.get("tau0", 0.0))
    else:
        x = np.stack([f.to_numpy() for f in frames])
        fc, bw, tau0 = frames[0].fc, frames[0].bw, frames[0].tau0
        if fps is None:
            fps = 1.0 / float(np.median(np.diff([f.timestamp for f in frames])))
    n, taps = x.shape[0], x.shape[3]
    need = math.ceil(fps / BREATH_HZ[0] - 1e-6)   # the tolerance absorbs rounding in timestamp-derived fps
    if n < need:
        raise ValueError(f"too short for the breathing band: need at least {need} frames ({1 / BREATH_HZ[0]:g} s at "
                         f"{fps:g} Hz), got {n}")
    if not np.isfinite(x).all():
        raise ValueError("the CIR frames contain non-finite samples (NaN or inf)")

    ranges = SPEED_OF_LIGHT * (tau0 + np.arange(taps) / bw) / 2.0
    motion = x.var(axis=0).sum(axis=(0, 1))   # variance about the slow-time mean: static clutter drops out
    near = (ranges >= SEARCH_RANGE_M[0]) & (ranges <= SEARCH_RANGE_M[1])
    if near.any():
        motion = np.where(near, motion, -1.0)
    k = int(np.argmax(motion))

    z = x[..., k].reshape(n, -1).astype(np.complex128)
    phase = np.unwrap(np.angle(z - _circle_centres(np, z)), axis=0)
    phase = (phase - phase.mean(axis=0)).mean(axis=1)

    t = np.arange(n) / fps
    disp = phase * SPEED_OF_LIGHT / (4.0 * np.pi * fc) * 1e3
    disp = disp - np.polyval(np.polyfit(t, disp, 1), t)

    nfft = 1 << (16 * n - 1).bit_length()
    window = np.hanning(n)
    freqs = np.fft.rfftfreq(nfft, 1.0 / fps)
    spectrum = np.abs(np.fft.rfft(disp * window, nfft))
    breath = _peak(np, freqs, spectrum, *BREATH_HZ)

    heart = float("nan")
    if breath == breath:   # not nan
        arg = 2.0 * np.pi * breath * np.outer(t, (1, 2, 3))
        basis = np.column_stack([np.ones(n), np.sin(arg), np.cos(arg)])
        rest = disp - basis @ np.linalg.lstsq(basis, disp, rcond=None)[0]
        heart = _peak(np, freqs, np.abs(np.fft.rfft(rest * window, nfft)), *HEART_HZ)

    return {"bin": k, "range_m": float(ranges[k]), "magnitude": np.abs(x).mean(axis=(1, 2)), "phase": phase,
            "displacement_mm": disp, "freqs_hz": freqs[1:], "spectrum": spectrum[1:],
            "rr_bpm": 60.0 * breath, "hr_bpm": 60.0 * heart, "fps": float(fps)}


def vitals(frames) -> dict:
    """{"rr_bpm", "hr_bpm"} of a list of RadarCIR; see analyze."""
    r = analyze(frames)
    return {"rr_bpm": r["rr_bpm"], "hr_bpm": r["hr_bpm"]}


def _circle_centres(np, z):
    """Algebraic (Kasa) circle fit of every column of complex `z` [T, n]; returns the n centres. Least squares, so a
    motionless column gives a finite centre instead of failing."""
    centres = np.empty(z.shape[1], np.complex128)
    for i in range(z.shape[1]):
        mean = z[:, i].mean()
        d = z[:, i] - mean
        scale = np.abs(d).max() or 1.0   # keeps the three columns of the system comparable
        u, v = d.real / scale, d.imag / scale
        a, b, _ = np.linalg.lstsq(np.column_stack([2 * u, 2 * v, np.ones_like(u)]), u * u + v * v, rcond=None)[0]
        centres[i] = mean + scale * complex(a, b)
    return centres


def _peak(np, freqs, mag, lo, hi) -> float:
    """Frequency of the strongest local maximum in [lo, hi] Hz, refined by a parabola through it; nan if none."""
    i = np.flatnonzero((mag[1:-1] > mag[:-2]) & (mag[1:-1] >= mag[2:])) + 1
    i = i[(freqs[i] >= lo) & (freqs[i] <= hi)]
    if not i.size:
        return float("nan")
    j = i[np.argmax(mag[i])]
    left, mid, right = mag[j - 1], mag[j], mag[j + 1]
    return float(freqs[j] + 0.5 * (left - right) / (left - 2 * mid + right) * freqs[1])
