"""The radio renderer's handlers for RendererClient: they answer a radar capture with the CIR of the patient records.

A capture with outputs ["cir"] places the radar at the request's transform (API world frame), one target per patient
record at the chest position of the capture's timestamp, and returns one complex64 blob [rx, tx, taps]. Any other output
is `unsupported_output`. The channel (radio/channel.py) is passed in, so this module imports neither Sionna nor Kit.
Selected captures are also written as JSON files, the input of `radio.visualize room --capture`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Container, Mapping

from valdrada_omni import protocol
from valdrada_omni.actors import ActorTable
from valdrada_omni.client import CaptureReply
from valdrada_omni.protocol import CaptureRequest, HelloResult, LoadSet


class SionnaRadio:
    """on_hello / on_load / on_state / on_capture. `channel.compute` is RadarChannel.compute; `chest_point(record, t)`
    is radio.channel's helper. With `save_dir`, each answered capture whose frame is in `save_frames` (None: every one)
    is written there as `capture_<frame>_<sensor>.json`: the group's first sensor id (the capture id if it has none), so
    two radar groups of one frame do not overwrite each other."""

    def __init__(self, channel: Any, *, chest_point: Callable[[Mapping, float], Any],
                 save_dir: Path | None = None, save_frames: Container[int] | None = None):
        self.channel = channel
        self.chest_point = chest_point
        self.save_dir = save_dir
        self.save_frames = save_frames
        self._table: ActorTable | None = None

    def _patients(self) -> list[dict]:
        if self._table is None:
            return []
        return [r for r in self._table.static.values() if r.get("type") == "patient"]

    def on_hello(self, hello: HelloResult) -> None:
        # a restarted core re-sends every actor it has; patients of the previous core would stay as ghost targets
        if self._table is not None:
            self._table.remove([r["id"] for r in self._patients()])

    def on_load(self, load: LoadSet) -> int:
        return 0

    def on_state(self, table: ActorTable) -> None:
        self._table = table

    def on_capture(self, request: CaptureRequest) -> CaptureReply:
        unknown = [o for o in request.outputs if o != "cir"]
        if unknown or not request.outputs:
            return CaptureReply(protocol.error_result_params(
                request.capture, "unsupported_output",
                f"the radio renderer serves cir only, not {', '.join(unknown) or 'an empty output list'}",
                frame=request.frame))
        location = request.transform["location"]
        rotation = request.transform["rotation"]
        targets = [{"position": tuple(float(v) for v in self.chest_point(r, request.timestamp)), "rcs": float(r["rcs"])}
                   for r in self._patients()]
        h, meta, timing = self.channel.compute(
            (float(location["x"]), float(location["y"]), float(location["z"])), rotation, request.radar, targets)
        rx_ant, tx_ant, taps = h.shape
        params = protocol.result_params(request.capture, request.frame, taps, rx_ant * tx_ant, ["cir"],
                                        timing=timing)
        params["cir"] = dict(meta)
        if self.save_dir is not None and (self.save_frames is None or request.frame in self.save_frames):
            self._save(request, targets)
        return CaptureReply(params, [h.astype("<c8", copy=False).tobytes()])

    def _save(self, request: CaptureRequest, targets: list[dict]) -> None:
        """Write one capture file through a temporary file, so a reader never sees half of it. An I/O error is logged:
        the capture is still answered."""
        sensor = request.sensors[0] if request.sensors else request.capture
        path = self.save_dir / f"capture_{request.frame:06d}_{sensor}.json"
        temp = path.with_suffix(".tmp")
        record = {"frame": request.frame, "timestamp": request.timestamp, "origin": self.channel.origin.tolist(),
                  "room": self.channel.room, "transform": request.transform, "radar": request.radar,
                  "targets": targets}
        try:
            self.save_dir.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(record))
            os.replace(temp, path)
        except OSError as exc:
            print(f"radio: capture of frame {request.frame} not saved: {exc}", flush=True)
