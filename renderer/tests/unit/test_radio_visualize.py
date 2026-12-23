"""Host tests for the path lines of radio.visualize: numpy geometry, no scene and no GPU. Skipped where Sionna RT is not installed.

    python -m pytest renderer/tests/unit/test_radio_visualize.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("mitsuba")
pytest.importorskip("sionna.rt")

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))      # renderer: radio

from radio.visualize import GREY, WHITE, path_lines               # noqa: E402

RADIUS = 0.01
CAMERA = np.array([0.0, 0.0, 11.0])
CENTRE, HALF = np.array([0.0, 0.0, 1.0]), np.array([2.0, 2.0])    # the map: 4 x 4 m at z = 1
TOP = 1.0 + 2 * RADIUS


def lines(p0, p1):
    return path_lines(np.array(p0, dtype=float), np.array(p1, dtype=float), CAMERA, CENTRE, HALF, RADIUS)


def in_image(point):
    """Where the camera, which looks straight down here, sees a point."""
    return (point[:2] - CAMERA[:2]) / (CAMERA[2] - point[2])


def test_a_segment_above_the_map_is_unchanged():
    (start, end, colour), = lines([5, 0, 2], [-1, 1, 3])          # also beside the map: only what is below it is clipped
    assert colour == WHITE
    np.testing.assert_allclose([start, end], [[5, 0, 2], [-1, 1, 3]])


@pytest.mark.parametrize("flip", [False, True])
def test_a_crossing_segment_is_split_at_the_map(flip):
    low, high = [0.0, 0.0, 0.0], [1.0, 0.5, 4.0]
    below, above = lines(high, low) if flip else lines(low, high)
    cut = np.array([0.25, 0.125, 1.0])
    assert (below[2], above[2]) == (GREY, WHITE)
    np.testing.assert_allclose(above[:2], [cut, high])
    np.testing.assert_allclose([below[0][2], below[1][2]], TOP)
    np.testing.assert_allclose([in_image(below[0]), in_image(below[1])], [in_image(np.array(low)), in_image(cut)])


def test_a_segment_below_the_map_keeps_its_place_in_the_image():
    p0, p1 = np.array([0.5, -1.0, 0.0]), np.array([1.0, 1.0, 0.5])
    (start, end, colour), = lines(p0, p1)
    assert colour == GREY
    np.testing.assert_allclose([start[2], end[2]], TOP)
    np.testing.assert_allclose([in_image(start), in_image(end)], [in_image(p0), in_image(p1)])


def test_a_segment_below_ends_at_the_edge_of_the_map():
    (start, end, _), = lines([0, 0, 0], [10, 0, 0])
    np.testing.assert_allclose([start, end], [[0, 0, TOP], [2, 0, TOP]], atol=1e-12)
    assert lines([5, -1, 0], [5, 1, 0]) == []                     # beside the map
