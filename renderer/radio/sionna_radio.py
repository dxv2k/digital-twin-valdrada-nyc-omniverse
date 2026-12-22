"""The radio renderer's handlers for RendererClient: they answer a radar capture with the CIR of the patient records.

A capture with outputs ["cir"] places the radar at the request's transform (API world frame), one target per patient
record at the chest position of the capture's timestamp, and returns one complex64 blob [rx, tx, taps]. Any other output
is `unsupported_output`. The channel (radio/channel.py) is passed in, so this module imports neither Sionna nor Kit.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from valdrada_omni import protocol
from valdrada_omni.actors import ActorTable
from valdrada_omni.client import CaptureReply
from valdrada_omni.protocol import CaptureRequest, HelloResult, LoadSet


class SionnaRadio:
    """on_hello / on_load / on_state / on_capture. `channel.compute` is RadarChannel.compute; `chest_point(record, t)`
    is radio.channel's helper."""

    def __init__(self, channel: Any, *, chest_point: Callable[[Mapping, float], Any]):
        self.channel = channel
        self.chest_point = chest_point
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
        return CaptureReply(params, [h.astype("<c8", copy=False).tobytes()])
