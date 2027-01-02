"""The shots of the film (os/film/STORYBOARD.md): cameras, and which run and which seconds they show. Positions are metres of
the traffic grid (nyc_s1k: its origin is ORIGIN in the stage), so that overlay and run need no conversion."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from tools.demo_video.camera_path import Pose, between, ease

ORIGIN = (-3200.0, -4800.0, 3.52)          # configs/nyc_s1k.yaml, city.usd.origin_m


@dataclass(frozen=True)
class Shot:
    name: str
    seconds: float
    start: Pose
    end: Pose
    run: str = ""                          # folder below the runs; "" = no UAVs
    t0: float = 0.0                        # second of the run at the start
    speed: float = 1.0                     # seconds of the run per second of film; cars and people stay at 1
    crowd: bool = False
    crowd_t0: float = 0.0                  # earliest second of the crowd's track file; the signals decide within 40 s
    still: bool = False                    # the camera does not move: one picture
    people: int = 300                      # walkers of the core where there is no crowd
    picture_of: str = ""                   # takes the pictures of another shot: same camera, UAVs smaller than a pixel

    def camera(self, s: float) -> Pose:
        return between(self.start, self.end, ease(s / self.seconds)) if self.start != self.end else self.start

    def time(self, s: float) -> float:
        return self.t0 + self.speed * s


def from_eye(eye, target, fov: float) -> Pose:
    """A pose by where the camera stands, both points in street coordinates: u, v (spatialos/crowd/frame.py), metres above the sidewalk."""
    from spatialos.crowd.frame import GROUND_M, to_enu

    at = [np.array([*to_enu(p[:2]), p[2] + GROUND_M]) - ORIGIN for p in (eye, target)]
    d = at[0] - at[1]
    return Pose(tuple(at[1].tolist()), float(np.linalg.norm(d)), float(np.degrees(np.arctan2(d[1], d[0]))), float(np.degrees(np.arctan2(d[2], np.hypot(*d[:2])))), fov)


def view_direction(p: Pose) -> np.ndarray:
    d = np.asarray(p.target) - p.eye()
    return d / np.linalg.norm(d)


def fastest_turn(shot: Shot, fps: int = 30) -> float:
    """Largest turn of the camera in the shot, degrees per second."""
    v = np.array([view_direction(shot.camera(i / fps)) for i in range(round(shot.seconds * fps) + 1)])
    return float(np.degrees(np.arccos(np.clip((v[1:] * v[:-1]).sum(axis=1), -1, 1))).max() * fps)
