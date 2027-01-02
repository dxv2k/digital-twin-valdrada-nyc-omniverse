"""Crowd tracks in the actor track format of the core (ATRK v1, core/tracks/format.py): one frame block per sample, with
walker records only. Written and read as arrays: `write_tracks` builds a dict per person and frame."""
from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np

from core.tracks.format import MAGIC, VERSION
from renderer.valdrada_omni.actors import WALKER_DTYPE
from spatialos.crowd.frame import yaw_enu, to_enu


def rows(ids, uv, height, heading, speed) -> np.ndarray:
    """People in the street frame -> walker records in the tiles' frame (x east, y up, z south). heading: radians, from +u to +v."""
    out = np.zeros(len(ids), WALKER_DTYPE)
    xy = to_enu(uv)
    out["id"], out["x"], out["y"], out["z"] = ids, xy[:, 0], height, -xy[:, 1]
    out["yaw"] = np.radians(yaw_enu(np.cos(heading), np.sin(heading))) + 0.5 * np.pi
    out["v"], out["hz"], out["sxz"], out["sy"] = speed, speed / 1.43, 1.0, 1.0
    out["amp"], out["pace"] = np.rint(np.clip(speed / 0.6, 0, 1) * 255), 10000
    return out


def write(path: Path, header: dict, frames: list[np.ndarray]) -> int:
    """header: `fps`, `t0` (seconds of the signal clock at the first frame). Returns the bytes written."""
    head = json.dumps(header, separators=(",", ":")).encode()
    head += b" " * (-(12 + len(head)) % 4)
    start = 12 + len(head) + 4 + 4 * len(frames)
    at = start + np.cumsum([0] + [8 + f.nbytes for f in frames])
    if at[-1] >= 2**32:
        raise ValueError("an ATRK file holds at most 4 GiB")
    with open(path, "wb") as fh:
        fh.write(struct.pack("<III", MAGIC, VERSION, len(head)) + head + struct.pack("<I", len(frames)) + at[:-1].astype("<u4").tobytes())
        for f in frames:
            fh.write(struct.pack("<HHHH", 0, len(f), 0, 0) + f.tobytes())
    return int(at[-1])


class Tracks:
    """A track file, read lazily; `at(t)` interpolates between two samples."""

    def __init__(self, path: Path) -> None:
        self.data = np.memmap(path, np.uint8, "r")
        magic, version, n = struct.unpack("<III", self.data[:12].tobytes())
        if magic != MAGIC or version != VERSION:
            raise ValueError(f"{path} is not an ATRK v{VERSION} file")
        self.header = json.loads(self.data[12 : 12 + n].tobytes())
        count = int(np.frombuffer(self.data[12 + n : 16 + n].tobytes(), "<u4")[0])
        self.offset = np.frombuffer(self.data[16 + n : 16 + n + 4 * count].tobytes(), "<u4").astype(np.int64)
        self.fps, self.t0 = float(self.header["fps"]), float(self.header["t0"])

    def __len__(self) -> int:
        return len(self.offset)

    def frame(self, i: int) -> np.ndarray:
        o = int(self.offset[i])
        n = int(np.frombuffer(self.data[o + 2 : o + 4].tobytes(), "<u2")[0])
        return np.frombuffer(self.data[o + 8 : o + 8 + n * WALKER_DTYPE.itemsize].tobytes(), WALKER_DTYPE)

    def at(self, t: float) -> np.ndarray:
        """Records at second t after the first frame. Somebody who is in only one of the two samples is left out."""
        f = min(max(t * self.fps, 0.0), len(self) - 1.0)
        i = min(int(f), len(self) - 2)
        a, b, w = self.frame(i), self.frame(i + 1), f - i
        _, ka, kb = np.intersect1d(a["id"], b["id"], assume_unique=True, return_indices=True)
        a, b = a[ka], b[kb]
        out = a.copy()
        for k in ("x", "y", "z", "v"):
            out[k] = a[k] + w * (b[k] - a[k])
        turn = np.angle(np.exp(1j * (b["yaw"].astype(float) - a["yaw"])))
        out["yaw"] = a["yaw"] + w * turn
        return out
