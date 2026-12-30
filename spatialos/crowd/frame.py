"""The street frame of Proposal A (docs/spatialos/slides/figs/p-site.tex) and the places where people are counted."""
from __future__ import annotations

import numpy as np

from sim.shared.geo import project

_ANGLE = np.deg2rad(29.0)                                   # Manhattan's avenues, clockwise from north
_AXES = np.array([[np.cos(_ANGLE), -np.sin(_ANGLE)], [np.sin(_ANGLE), np.cos(_ANGLE)]])      # rows: u, v in ENU
_X, _Z = project(-73.9855, 40.7580)
CENTER = np.array([_X, -_Z])
HALF = 500.0
GROUND_M = 3.52                                             # height of the sidewalks in the stage
BOX = (210.0, 170.0, 770.0, 920.0)                          # 41st to 50th Street, 8th to 6th Avenue: u0, v0, u1, v1


def to_street(xy) -> np.ndarray:
    """ENU metres of the stage (..., 2) -> u across the avenues (east-south-east), v up the avenues, metres."""
    return (np.asarray(xy, float) - CENTER) @ _AXES.T + HALF


def to_enu(uv) -> np.ndarray:
    return (np.asarray(uv, float) - HALF) @ _AXES + CENTER


def yaw_enu(du, dv) -> np.ndarray:
    """Heading of a street-frame direction as an API yaw: degrees, 0 east, 90 north."""
    d = np.stack([du, dv], -1) @ _AXES
    return np.degrees(np.arctan2(d[..., 1], d[..., 0]))


# Times Square Alliance, November 2026: pixel of the published map, people per day. The pixel scale is Proposal A's.
_COUNTS = ((508, 406, 13963), (526, 495, 31779), (552, 495, 24006), (529, 583, 52221), (580, 583, 19568), (544, 670, 38884),
           (580, 669, 36297), (551, 759, 27085), (578, 759, 47594), (556, 845, 38484), (605, 837, 56257), (290, 932, 34639),
           (387, 970, 32231), (387, 990, 35295), (549, 934, 54998), (575, 951, 8148), (619, 930, 47724))
PLACES = np.array([(223 + (x - 270) * 276 / 295, 251 + (980 - y) * 561 / 613) for x, y, _ in _COUNTS])
DAILY = np.array([n for *_, n in _COUNTS], float)
NAMES = ("Broadway E, 48-49", "Broadway E, 47-48", "7th Ave W, 47-48", "Broadway plaza, 46-47", "7th Ave E, 46-47",
         "Broadway plaza, 45-46", "7th Ave E, 45-46", "7th Ave W, 44-45", "Broadway plaza, 44-45", "7th Ave W, 43-44",
         "Broadway E, 43-44", "8th Ave E, 42-43", "42nd St N, 7th-8th", "42nd St S, 7th-8th", "7th Ave W, 42-43",
         "One Times Square W, 42-43", "Broadway E, 42-43")
ALONG_U = np.array([i in (12, 13) for i in range(17)])      # 42nd Street: people walk across the avenues' axis
