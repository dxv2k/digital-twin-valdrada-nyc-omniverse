"""Files between the live simulation (live.py) and the film: one JPEG and one compressed depth map per picture."""
from __future__ import annotations

import zlib
from pathlib import Path

import numpy as np
from PIL import Image

# depth is stored as counts of its logarithm: 0.02 % of the distance per count, from 1 m to 55 km
_PER_E = 6000.0
_SKY = 65535


def rgb_path(folder: Path, name: str) -> Path:
    return folder / f"{name}.jpg"


def depth_path(folder: Path, name: str) -> Path:
    return folder / f"{name}.z"


def save_picture(folder: Path, name: str, rgb: np.ndarray, depth: np.ndarray) -> None:
    """The depth file is written last: a picture is complete when it exists."""
    import cv2                # Kit mixes two versions of Pillow, whose JPEG writer then fails

    cv2.imwrite(str(rgb_path(folder, name)), rgb[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 95, cv2.IMWRITE_JPEG_SAMPLING_FACTOR,
                                                           cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444])
    counts = np.where(np.isfinite(depth), np.rint(np.log(np.clip(depth, 1.0, 5e4)) * _PER_E), _SKY).astype(np.uint16)
    counts[:, 1:] -= counts[:, :-1].copy()                 # differences along a row (mod 2^16) compress better
    part = depth_path(folder, name).with_suffix(".part")
    part.write_bytes(np.array(depth.shape, np.uint16).tobytes() + zlib.compress(counts.tobytes(), 1))
    part.rename(depth_path(folder, name))


def read_picture(folder: Path, name: str) -> tuple[np.ndarray, np.ndarray]:
    """(rgb uint8 (H, W, 3), depth along the view axis in metres float32 (H, W), 1e6 for the sky)."""
    raw = depth_path(folder, name).read_bytes()
    h, w = np.frombuffer(raw[:4], np.uint16).tolist()
    counts = np.cumsum(np.frombuffer(zlib.decompress(raw[4:]), np.uint16).reshape(h, w), axis=1, dtype=np.uint16)
    depth = np.exp(counts.astype(np.float32) / _PER_E)
    depth[counts == _SKY] = 1e6
    return np.asarray(Image.open(rgb_path(folder, name)).convert("RGB")), depth
