"""The shots of the crowd film (docs/spatialos/crowd.md): cameras in the street frame, and which people are in them."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from spatialos.crowd.frame import GROUND_M, to_enu
from tools.demo_video.camera_path import ease


@dataclass(frozen=True)
class CrowdShot:
    name: str
    seconds: float
    eye: tuple[tuple[float, float, float], ...]       # first and last place of the camera: u, v, metres above the sidewalk
    look: tuple[tuple[float, float, float], ...]
    fov: float                                        # vertical, degrees
    crowd: str = "jupedsim"                           # or "core": the core's own walkers, as before this work
    phase: float | None = None                        # second of the 40 s signal cycle at which the shot begins

    def camera(self, s: float) -> tuple[np.ndarray, np.ndarray]:
        """Eye and target at second s, ENU metres of the stage."""
        w = ease(s / self.seconds)
        out = []
        for a, b in ((self.eye[0], self.eye[-1]), (self.look[0], self.look[-1])):
            u, v, z = (1 - w) * np.array(a, float) + w * np.array(b, float)
            out.append(np.array([*to_enu((u, v)), z + GROUND_M]))
        return out[0], out[1]


SHOTS = (
    CrowdShot("wide", 10, ((497, 545, 42), (501, 520, 30)), ((512, 400, 0), (514, 380, 4)), 42),
    CrowdShot("street", 14, ((509.5, 482, 2.4), (509.5, 464, 2.4)), ((515, 390, 4.0), (519, 360, 7.0)), 48),
    CrowdShot("crossing", 14, ((508.4, 263.4, 2.8), (507.8, 263.4, 2.6)), ((493, 262.0, 0.5), (493, 262.0, 0.8)), 58, phase=14.0),
    CrowdShot("before", 8, ((506, 500, 13), (506, 492, 13)), ((511, 430, 0), (511, 422, 0)), 45, crowd="core"),
    CrowdShot("after", 8, ((506, 500, 13), (506, 492, 13)), ((511, 430, 0), (511, 422, 0)), 45),
    CrowdShot("top", 14, ((497, 455, 520), (497, 455, 520)), ((507, 455, 0), (507, 455, 0)), 19),      # north is on the left
)
