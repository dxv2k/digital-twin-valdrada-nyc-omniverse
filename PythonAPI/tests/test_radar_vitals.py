"""RadarCIR and spatialtwin.radar on channel impulse responses synthesised from the point-scatterer model (numpy only,
no server).

    python -m unittest discover -s PythonAPI/tests -p 'test_radar_vitals.py' -v
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import spatialtwin  # noqa: E402

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

C = 299792458.0
FC, BW, TAPS = 7.9872e9, 499.2e6, 64
FPS, T = 20.0, 600
BREATH_MM, HEART_MM = 4.0, 0.3
CASES = [(0.25, 1.2, 2.0), (0.2, 1.0, 1.2), (0.33, 1.5, 2.8), (0.3, 1.1, 1.5)]   # breath Hz, heart Hz, range m


def echo(r, amplitude):
    """Taps [..., TAPS] of a point reflector at range r (scalar or array of metres)."""
    tau = 2.0 * np.asarray(r)[..., None] / C
    return amplitude * np.exp(-2j * np.pi * FC * tau) * np.sinc(np.arange(TAPS) - tau * BW)


def scene(breath_hz, heart_hz, r):
    """(cir [T, 2, 1, TAPS], displacement_mm [T]): a chest at r breathing towards the radar, a much stronger wall at
    3.5 m and a static reflector at the chest's own range, seen by two RX antennas with different phases."""
    t = np.arange(T) / FPS
    d = BREATH_MM * np.sin(2 * np.pi * breath_hz * t) + HEART_MM * np.sin(2 * np.pi * heart_hz * t)
    static = echo(3.5, 10.0) + echo(r, 2.5 * np.exp(1.9j))
    h = echo(r - d * 1e-3, 1.0) + static
    rx = np.stack([h, h * np.exp(2.2j)], axis=1)
    return rx[:, :, None, :].astype(np.complex64), d


def event(arr, frame=0, tau0=0.0, truth=None):
    rx, tx, taps = arr.shape
    meta = {"event": "sensor", "sensor": 41, "type_id": "sensor.radar.uwb", "frame": frame, "timestamp": 60.0 + frame / FPS,
            "format": "cir_c64", "width": taps, "height": rx * tx, "truth": truth,
            "cir": {"tau0": tau0, "fc": FC, "bw": BW, "rx_ant": rx, "tx_ant": tx, "taps": taps}}
    return spatialtwin.sensor_data.from_event(meta, [arr.astype("<c8").tobytes()])


@unittest.skipIf(np is None, "needs numpy")
class Vitals(unittest.TestCase):
    def test_rates_chest_tap_and_displacement(self):
        for breath_hz, heart_hz, r in CASES:
            with self.subTest(breath_hz=breath_hz, heart_hz=heart_hz, r=r):
                cir, d = scene(breath_hz, heart_hz, r)
                out = spatialtwin.radar.analyze([event(a, i) for i, a in enumerate(cir)])
                t = np.arange(T) / FPS
                error = np.std(out["displacement_mm"] - (d - np.polyval(np.polyfit(t, d, 1), t)))
                self.assertAlmostEqual(out["fps"], FPS, places=6)
                self.assertLess(abs(out["range_m"] - r), C / (2 * BW), f"picked {out['range_m']:.2f} m (tap {out['bin']})")
                self.assertLess(abs(out["rr_bpm"] - 60 * breath_hz), 1.0, f"rr_bpm {out['rr_bpm']:.2f}")
                self.assertLess(abs(out["hr_bpm"] - 60 * heart_hz), 5.0, f"hr_bpm {out['hr_bpm']:.2f}")
                # sign, scale and static-offset removal: the chest motion itself comes back
                self.assertLess(error, 0.2, f"displacement rms error {error:.3f} mm")

    def test_array_input_matches_frames(self):
        cir, _ = scene(*CASES[0])
        frames = [event(a, i) for i, a in enumerate(cir)]
        out = spatialtwin.radar.analyze(cir, fps=FPS, meta={"fc": FC, "bw": BW, "tau0": 0.0})
        vit = spatialtwin.radar.vitals(frames)
        self.assertAlmostEqual(out["rr_bpm"], vit["rr_bpm"], places=6)
        self.assertAlmostEqual(out["hr_bpm"], vit["hr_bpm"], places=6)
        self.assertEqual(out["magnitude"].shape, (T, TAPS))
        self.assertEqual(out["spectrum"].shape, out["freqs_hz"].shape)

    def test_too_few_frames(self):
        cir, _ = scene(*CASES[0])
        for n in (0, 1, 2):
            with self.subTest(n=n), self.assertRaisesRegex(ValueError, "at least 3 frames"):
                spatialtwin.radar.analyze([event(a, i) for i, a in enumerate(cir[:n])])

    def test_record_shorter_than_a_breathing_period(self):
        cir, _ = scene(*CASES[0])
        frames = [event(a, i) for i, a in enumerate(cir[:200])]
        with self.assertRaisesRegex(ValueError, "at least 200 frames"):
            spatialtwin.radar.analyze(frames[:199])
        spatialtwin.radar.analyze(frames)   # exactly 10 s is enough, despite rounding in the timestamp-derived fps

    def test_non_finite_sample(self):
        cir, _ = scene(*CASES[0])
        for bad in (np.nan, np.inf):
            x = cir.copy()
            x[17, 1, 0, 40] = bad
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "non-finite"):
                spatialtwin.radar.analyze(x, fps=FPS, meta={"fc": FC, "bw": BW})


@unittest.skipIf(np is None, "needs numpy")
class CIR(unittest.TestCase):
    def test_round_trip(self):
        rng = np.random.default_rng(1)
        arr = (rng.standard_normal((2, 3, 5)) + 1j * rng.standard_normal((2, 3, 5))).astype(np.complex64)
        truth = {"rr_bpm": 15.0, "hr_bpm": 72.0, "patient": 105, "range_m": 2.01, "displacement_mm": 1.23}
        m = event(arr, 7, tau0=4e-9, truth=truth)
        self.assertIsInstance(m, spatialtwin.RadarCIR)
        np.testing.assert_array_equal(m.to_numpy(), arr)
        self.assertEqual(m.to_numpy().dtype, np.complex64)
        self.assertEqual((m.rx_ant, m.tx_ant, m.taps, m.frame, m.fc, m.bw, m.tau0), (2, 3, 5, 7, FC, BW, 4e-9))
        self.assertEqual(m.truth, truth)
        np.testing.assert_allclose(m.range_bins(), C * (4e-9 + np.arange(5) / BW) / 2)
        self.assertIsNone(event(arr).truth)
        with tempfile.TemporaryDirectory() as tmp:
            path = m.save_to_disk(os.path.join(tmp, "cir_%04d"))
            self.assertTrue(path.endswith("cir_0007.npy"), path)
            np.testing.assert_array_equal(np.load(path), arr)


if __name__ == "__main__":
    unittest.main()
