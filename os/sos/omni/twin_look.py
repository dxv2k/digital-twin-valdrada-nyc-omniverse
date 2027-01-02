"""The twin's side of a picture: the same camera, drawn from geometry only. The depth picture of Isaac Sim gives the surface
under every pixel; it is shaded by its direction, with lines where it breaks. Nothing of the colour picture is used."""
from __future__ import annotations

import numpy as np

from tools.demo_video.camera_path import Pose

DEEP, LIT, LINE, SKY = (np.array(c, np.float32) for c in ((16, 30, 58), (74, 112, 168), (150, 205, 255), (9, 16, 34)))
SUN = np.array([-0.45, -0.55, 0.70], np.float32)


def twin_picture(depth: np.ndarray, pose: Pose) -> np.ndarray:
    """(H, W, 3) uint8 from the depth along the view axis (H, W), 1e6 = sky."""
    h, w = depth.shape
    look = np.asarray(pose.target) - pose.eye()
    look /= np.linalg.norm(look)
    right = np.cross(look, (0.0, 0.0, 1.0))
    right /= np.linalg.norm(right)
    up = np.cross(right, look)
    k = np.tan(np.radians(pose.fov / 2)) / (h / 2)
    sky = depth > 9e5
    d = np.where(sky, 5e4, depth).astype(np.float32)
    x = ((np.arange(w) + 0.5 - w / 2) * k).astype(np.float32)
    y = ((h / 2 - np.arange(h) - 0.5) * k).astype(np.float32)
    # inverse depth is linear over a plane in the picture: its gradient gives the plane's direction, its bend the edges
    q = 1.0 / d
    qx, qy = np.zeros_like(q), np.zeros_like(q)
    qx[:, 1:-1] = 0.5 * (q[:, 2:] - q[:, :-2])
    qy[1:-1] = 0.5 * (q[:-2] - q[2:])
    nx, ny = qx / k, qy / k
    nz = q - nx * x[None] - ny * y[:, None]
    size = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-12
    n = (nx[..., None] * right.astype(np.float32) + ny[..., None] * up.astype(np.float32) + nz[..., None] * look.astype(np.float32)) / size[..., None]
    light = np.clip(0.25 + 0.30 * np.clip(-n[..., 2], 0, 1) + 0.55 * np.clip(-(n @ (SUN / np.linalg.norm(SUN))), 0, 1), 0, 1)
    bend = np.zeros_like(q)
    bend[:, 1:-1] = np.abs(q[:, 2:] - 2 * q[:, 1:-1] + q[:, :-2])
    bend[1:-1] = np.maximum(bend[1:-1], np.abs(q[2:] - 2 * q[1:-1] + q[:-2]))
    edge = np.clip(bend * d * 60.0 - 0.25, 0, 1) * 0.65
    fog = np.clip(d / 9000.0, 0, 1)[..., None]
    out = DEEP + (LIT - DEEP) * light[..., None]
    out += (LINE - out) * edge[..., None]
    out += (SKY - out) * fog
    out[sky] = SKY
    return out.astype(np.uint8)
