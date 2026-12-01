#!/usr/bin/env python3
"""Convert the client's Radiance .hdr sky to the clamped EXR that tools/usd/omniverse/load_scene.py puts on the dome light.

    uv run --no-config --no-project --with "opencv-python-headless<5" --with numpy python tools/usd/hdr_to_exr.py

OpenCV 5.x has no EXR writer, so the version is pinned below 5. Kit did not show the .hdr dome here, so it is converted to a 2048x1024 EXR. The sun disc of the HDR (values up to ~75,000) is clamped to
20, since the scene already has a separate sun light. Output: out/usd/sky/partly_cloudy_clamped.exr.
"""
import argparse
import os

os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
import cv2  # noqa: E402
import numpy as np  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

ap = argparse.ArgumentParser()
ap.add_argument("--src", default=os.path.join(REPO, "client/public/textures/hdri/kloofendal_48d_partly_cloudy_puresky.hdr"))
ap.add_argument("--out", default=os.path.join(REPO, "out/usd/sky/partly_cloudy_clamped.exr"))
ap.add_argument("--clamp", type=float, default=20.0)
a = ap.parse_args()

im = cv2.imread(a.src, cv2.IMREAD_UNCHANGED)
if im is None:
    raise SystemExit("cannot read %s (download the textures bank first, see BUILDING.md)" % a.src)
im = np.minimum(cv2.resize(im, (2048, 1024), interpolation=cv2.INTER_AREA), a.clamp)
os.makedirs(os.path.dirname(a.out), exist_ok=True)
cv2.imwrite(a.out, im)
print("wrote", a.out, im.shape)
