#!/usr/bin/env python3
"""Build the four M3 sky-dome EXRs (docs/specs/omniverse-m3-env-spec.md section 5.3).

day/golden/dusk are the Poly Haven HDRIs resized to 2048x1024 and clamped at 20 (the sun disc's energy is carried by
the DistantLight, not the dome), exactly like tools/usd/hdr_to_exr.py; night is the synthetic N11 glow gradient (no
HDRI). Each file gets a `{stem}.json` sidecar with the client-frame azimuth of its brightest texel, so the renderer
can rotate the dome's warm horizon under the preset sun (env.py).

    cd /tmp
    ~/.local/bin/uv run --no-config --no-project --with "opencv-python-headless<5" --with numpy \\
        python /media/ubuntu_data/self-project/valdrada/tools/usd/sky_presets.py

Existing textures are kept unless --force. Writes under out/usd/sky/ only.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
import cv2  # noqa: E402
import numpy as np  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "out" / "usd" / "sky"
HDR = REPO / "client" / "public" / "textures" / "hdri"
SIZE = (2048, 1024)
CLAMP = 20.0

# name -> source HDRI (None = the synthetic night glow)
SOURCES = {
    "partly_cloudy_clamped": HDR / "kloofendal_48d_partly_cloudy_puresky.hdr",
    "golden_clamped": HDR / "belfast_sunset_puresky.hdr",
    "dusk_clamped": HDR / "qwantani_dusk_2_puresky.hdr",
    "night_glow": None,
}
# the page's N11 glow (client/src/world/night11.js:94-102), linear RGB
GLOW_LOW = np.array((0.062, 0.048, 0.038), np.float32)
GLOW_HIGH = np.array((0.0125, 0.0135, 0.0178), np.float32)


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def night_glow(width: int = SIZE[0], height: int = SIZE[1]) -> np.ndarray:
    """The synthetic 2048x1024 latlong N11 glow, linear RGB (spec section 5.3)."""
    y = (np.arange(height, dtype=np.float32) + 0.5) / height
    phi = (0.5 - y) * np.pi                       # +pi/2 at the top row, -pi/2 at the bottom
    elev = np.degrees(np.arcsin(np.sin(phi)))[:, None]   # IMAGE_DEPENDENT, tiled over x below
    t = _smoothstep(0.0, 25.0, elev)
    rgb = GLOW_LOW[None, None, :] * (1.0 - t[..., None]) + GLOW_HIGH[None, None, :] * t[..., None]
    below = 1.0 - 0.65 * _smoothstep(0.0, -20.0, elev)
    rgb = rgb * below[..., None]
    return np.ascontiguousarray(np.broadcast_to(rgb, (height, width, 3)))


def brightest_azimuth(im: np.ndarray) -> float:
    """Client-frame azimuth (degrees) of the brightest texel (sky.js:356-358 equirect convention).

    u = (x + 0.5) / W; theta = (u - 0.5) * 2pi; direction (cos theta, sin phi, sin theta); the client's sun direction
    is (cos el sin az, sin el, -cos el cos az), so az = theta + 90 deg.
    """
    height, width = im.shape[:2]
    lum = im[..., 0] * 0.2126 + im[..., 1] * 0.7152 + im[..., 2] * 0.0722
    x = int(np.argmax(lum)) % width
    u = (x + 0.5) / width
    return ((u - 0.5) * 360.0 + 90.0 + 180.0) % 360.0 - 180.0


def stats(im: np.ndarray) -> dict:
    lum = im[..., 0] * 0.2126 + im[..., 1] * 0.7152 + im[..., 2] * 0.0722
    return {"mean": round(float(lum.mean()), 4), "median": round(float(np.median(lum)), 4),
            "p95": round(float(np.percentile(lum, 95)), 4), "max": round(float(lum.max()), 4)}


def build(name: str, *, force: bool = False, log=print) -> dict | None:
    out = OUT / f"{name}.exr"
    src = SOURCES[name]
    sidecar = OUT / f"{name}.json"
    if out.exists() and sidecar.exists() and not force:
        log(f"keep  {out.relative_to(REPO)} ({out.stat().st_size / 1e6:.1f} MB)")
        return None
    if src is None:
        im = night_glow()                         # RGB; cv2 reads and writes BGR (the HDRIs below stay BGR end to end)
    else:
        raw = cv2.imread(str(src), cv2.IMREAD_UNCHANGED)
        if raw is None:
            raise SystemExit(f"cannot read {src} (download the textures bank first, see BUILDING.md)")
        im = np.minimum(cv2.resize(raw, SIZE, interpolation=cv2.INTER_AREA), CLAMP).astype(np.float32)
    OUT.mkdir(parents=True, exist_ok=True)
    ok = cv2.imwrite(str(out), np.ascontiguousarray(im[..., ::-1]) if src is None else im)
    if not ok:
        raise SystemExit(f"cv2.imwrite failed for {out}")
    az = brightest_azimuth(im) if src is not None else None
    sidecar.write_text(json.dumps({"azimuth_deg": az, "source": str(src) if src else "synthetic night11 glow",
                                   "clamp": CLAMP if src is not None else None, **stats(im)}, indent=1) + "\n")
    log(f"wrote {out.relative_to(REPO)} {im.shape[1]}x{im.shape[0]} azim={az if az is None else round(az, 1)} "
        f"{stats(im)}")
    return {"out": str(out), "azimuth_deg": az, **stats(im)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="rebuild textures that already exist")
    ap.add_argument("--only", action="append", choices=sorted(SOURCES), help="build only this preset (repeatable)")
    args = ap.parse_args(argv)
    names = args.only or list(SOURCES)
    for name in names:
        build(name, force=args.force)
    # every texture the renderer may ask for has a sidecar; the day one existed before this script
    for name in SOURCES:
        sidecar = OUT / f"{name}.json"
        if not sidecar.exists() and (OUT / f"{name}.exr").exists():
            im = cv2.imread(str(OUT / f"{name}.exr"), cv2.IMREAD_UNCHANGED)
            sidecar.write_text(json.dumps({"azimuth_deg": brightest_azimuth(im), "stats": stats(im)}, indent=1) + "\n")
            print(f"wrote {sidecar.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
