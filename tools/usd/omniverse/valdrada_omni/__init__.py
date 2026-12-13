"""Transport and state half of the Omniverse renderer client, without Kit or USD.

The core (docs-vitepress/specs/render-protocol.md) simulates and sends state; a renderer draws it. This package speaks the
protocol on the host and decodes the actor state, so it is testable outside Kit and importable inside it:

    link.py       framing, reader thread, serialised sends, reconnect, pending-capture bookkeeping
    protocol.py   valdrada.render/0 messages and the rgba8 / class_u8 / instance_rgba8 / depth_f32 formats
    actors.py     ATRK v1 frame-block decoding and the actor table (adds, removes, moves)
    client.py     the dispatch loop and the stub capture handler
    __main__.py   `python -m valdrada_omni --host 127.0.0.1 --port 2000`

The USD layer plugs in at RendererClient's handlers (on_load, on_state, on_capture); see README.md.
"""

from .actors import (API_IDS_BELOW, ActorDiff, ActorTable, FrameBlock, api_to_tile, decode_signal,
                     parse_frame_block, quat_yaw, signal_names, tile_to_api)
from .client import CaptureReply, RendererClient, SolidCapture
from .link import Link, Message
from .protocol import (CaptureRequest, ErrorReply, HelloResult, LoadSet, StateEvent, build_result,
                       hello_params, loaded_params, parse_capture, parse_error, parse_hello, parse_load,
                       parse_state, result_params)

__version__ = "0.1.0"

__all__ = [
    "API_IDS_BELOW", "ActorDiff", "ActorTable", "CaptureReply", "CaptureRequest", "ErrorReply", "FrameBlock",
    "HelloResult", "Link", "LoadSet", "Message", "RendererClient", "SolidCapture", "StateEvent",
    "api_to_tile", "build_result", "decode_signal", "hello_params", "loaded_params", "parse_capture",
    "parse_error", "parse_hello", "parse_load", "parse_state", "quat_yaw", "result_params", "signal_names",
    "tile_to_api", "__version__",
]
