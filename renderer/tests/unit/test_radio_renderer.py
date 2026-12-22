"""Host tests for the radio renderer's handlers: a fake channel, no Sionna, no GPU, no core.

    python -m pytest renderer/tests/unit/test_radio_renderer.py -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))      # renderer: radio, valdrada_omni

from radio.__main__ import _frames, main                          # noqa: E402  (Sionna is loaded inside main)
from radio.channel import chest_point                             # noqa: E402  (numpy only until a channel is built)
from radio.sionna_radio import SionnaRadio                        # noqa: E402
from valdrada_omni import protocol                                # noqa: E402
from valdrada_omni.actors import ActorTable                       # noqa: E402

RADAR = {"frequency": 7.9872e9, "bandwidth": 499.2e6, "tx": [1, 1], "rx": [1, 2], "spacing": 0.5,
         "pattern": "iso", "taps": 64, "max_depth": 3}
META = {"tau0": 0.0, "fc": 7.9872e9, "bw": 499.2e6, "rx_ant": 2, "tx_ant": 1, "taps": 64}
PATIENT = {"id": 105, "type": "patient", "api": True, "location": {"x": 1.0, "y": 0.5, "z": 0.8},
           "rotation": {"pitch": 0, "yaw": 0, "roll": 0}, "breath_hz": 0.25, "breath_mm": 4.0,
           "heart_hz": 1.2, "heart_mm": 0.3, "rcs": 0.2}


class FakeChannel:
    origin = np.array([10.0, 20.0, 0.0])
    room = {"size": (5.0, 4.0, 2.8), "wall_material": "concrete"}

    def __init__(self):
        self.calls = []
        # big-endian and Fortran-ordered: the blob must be little-endian C order whatever the channel hands back
        values = np.arange(2 * 1 * 64) * (1 + 0.5j)
        self.h = np.asfortranarray(values.reshape(2, 1, 64)).astype(">c8")

    def compute(self, position, rotation_deg, radar, targets):
        self.calls.append((position, rotation_deg, radar, targets))
        return self.h, dict(META), {"solve_ms": 1.5, "taps_ms": 0.5}


def capture(outputs=("cir",), timestamp=1.0, frame=1200, sensors=(101,)):
    return protocol.parse_capture({
        "event": "render.capture", "capture": 77, "frame": frame, "timestamp": timestamp, "sensors": list(sensors),
        "outputs": list(outputs), "width": 64, "height": 2,
        "transform": {"location": {"x": -1.0, "y": 0.0, "z": 1.5}, "rotation": {"pitch": -10, "yaw": 20, "roll": 0}},
        "radar": RADAR,
    })


@pytest.fixture
def channel():
    return FakeChannel()


@pytest.fixture
def radio(channel):
    return SionnaRadio(channel, chest_point=chest_point)


@pytest.mark.parametrize("rotation, normal", [
    ({"pitch": 0, "yaw": 0, "roll": 0}, (0, 0, 1)),        # supine
    ({"pitch": 90, "yaw": 0, "roll": 0}, (-1, 0, 0)),      # nose up: the chest faces back
    ({"pitch": 0, "yaw": 0, "roll": 90}, (0, -1, 0)),      # right side down: the chest faces right
    ({"pitch": 90, "yaw": 90, "roll": 0}, (0, -1, 0)),     # pitched, then turned to face north
])
def test_the_chest_moves_along_the_rotated_normal(rotation, normal):
    record = {**PATIENT, "rotation": rotation}
    lift = 1e-3 * (4.0 + 0.3 * np.sin(2 * np.pi * 1.2))    # d(1 s)
    moved = chest_point(record, 1.0) - np.array([1.0, 0.5, 0.8])
    np.testing.assert_allclose(moved / lift, normal, atol=1e-9)


def test_parse_capture_keeps_the_radar_block():
    assert capture().radar == RADAR


@pytest.mark.parametrize("outputs", [("rgb",), ("cir", "depth"), ()])
def test_anything_but_cir_is_unsupported(radio, channel, outputs):
    reply = radio.on_capture(capture(outputs))
    assert reply.params["error"]["code"] == "unsupported_output"
    assert reply.params["capture"] == 77 and reply.blobs == [] and channel.calls == []


def test_the_reply_carries_the_cir_as_c_order_complex64(radio, channel):
    reply = radio.on_capture(capture())
    p = reply.params
    assert (p["capture"], p["frame"], p["outputs"], p["width"], p["height"]) == (77, 1200, ["cir"], 64, 2)
    assert p["cir"] == META
    assert p["timing"] == {"solve_ms": 1.5, "taps_ms": 0.5}
    [blob] = reply.blobs
    assert len(blob) == 2 * 1 * 64 * 8
    np.testing.assert_array_equal(np.frombuffer(blob, "<c8").reshape(2, 1, 64), channel.h)
    position, rotation, radar, targets = channel.calls[0]
    assert tuple(position) == (-1.0, 0.0, 1.5)
    assert rotation == {"pitch": -10, "yaw": 20, "roll": 0} and radar == RADAR
    assert targets == []                                   # no patient: the room is still computed


def test_patients_are_targets_at_the_chest_position_of_the_capture_time(radio, channel):
    table = ActorTable()
    table.add([PATIENT, {"id": 9, "type": "parked", "x": 0.0, "y": 0.0, "z": 0.0}])
    radio.on_state(table)
    radio.on_capture(capture(timestamp=1.0))               # sin(2*pi*0.25*1) = 1: breathing at its peak
    [target] = channel.calls[-1][3]
    lift = 1e-3 * (4.0 + 0.3 * np.sin(2 * np.pi * 1.2))
    assert target["position"] == pytest.approx((1.0, 0.5, 0.8 + lift), abs=1e-9)
    assert target["rcs"] == 0.2

    table.add([{**PATIENT, "location": {"x": 2.0, "y": 0.5, "z": 0.8}}])     # a changed record: added again, same id
    radio.on_state(table)
    radio.on_capture(capture(timestamp=1.0))
    [target] = channel.calls[-1][3]
    assert target["position"][0] == 2.0

    table.remove([105])
    radio.on_state(table)
    radio.on_capture(capture())
    assert channel.calls[-1][3] == []


def test_a_selected_frame_is_saved_with_the_targets_given_to_the_channel(channel, tmp_path):
    save_dir = tmp_path / "captures"                       # made on the first save
    radio = SionnaRadio(channel, chest_point=chest_point, save_dir=save_dir, save_frames={1200})
    table = ActorTable()
    table.add([PATIENT])
    radio.on_state(table)
    radio.on_capture(capture(timestamp=1.0))
    assert [p.name for p in save_dir.iterdir()] == ["capture_001200_101.json"]
    saved = json.loads((save_dir / "capture_001200_101.json").read_text())
    [target] = channel.calls[-1][3]
    assert saved == {
        "frame": 1200, "timestamp": 1.0, "origin": [10.0, 20.0, 0.0],
        "room": {"size": [5.0, 4.0, 2.8], "wall_material": "concrete"},
        "transform": {"location": {"x": -1.0, "y": 0.0, "z": 1.5}, "rotation": {"pitch": -10, "yaw": 20, "roll": 0}},
        "radar": RADAR, "targets": [{"position": list(target["position"]), "rcs": 0.2}],
    }


def test_an_unselected_frame_is_not_saved(channel, tmp_path):
    radio = SionnaRadio(channel, chest_point=chest_point, save_dir=tmp_path, save_frames={1199})
    radio.on_capture(capture())
    assert list(tmp_path.iterdir()) == []


def test_without_a_frame_list_every_capture_is_saved(channel, tmp_path):
    radio = SionnaRadio(channel, chest_point=chest_point, save_dir=tmp_path)
    radio.on_capture(capture(frame=5))
    radio.on_capture(capture(frame=6))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["capture_000005_101.json", "capture_000006_101.json"]


def test_two_radar_groups_of_one_frame_are_saved_apart(channel, tmp_path):
    radio = SionnaRadio(channel, chest_point=chest_point, save_dir=tmp_path)
    radio.on_capture(capture(sensors=(101,)))
    radio.on_capture(capture(sensors=(102,)))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["capture_001200_101.json", "capture_001200_102.json"]


def test_a_capture_without_sensor_ids_is_named_by_its_capture_id(channel, tmp_path):
    radio = SionnaRadio(channel, chest_point=chest_point, save_dir=tmp_path)
    radio.on_capture(capture(sensors=()))
    assert [p.name for p in tmp_path.iterdir()] == ["capture_001200_77.json"]


def test_save_frames_takes_a_list_of_frames_or_all():
    assert _frames("600,200,600") == {200, 600}
    assert _frames("all") == "all"


@pytest.mark.parametrize("argv", [
    ["--save-captures", "captures"],
    ["--save-frames", "all"],
    ["--save-captures", "captures", "--save-frames", ""],
    ["--save-captures", "captures", "--save-frames", "200,x"],
])
def test_a_half_or_malformed_save_request_is_a_usage_error(argv, capsys):
    with pytest.raises(SystemExit) as stop:
        main(argv)
    assert stop.value.code == 2 and "--save-frames" in capsys.readouterr().err


def test_a_capture_that_cannot_be_saved_is_still_answered(channel, tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("")
    radio = SionnaRadio(channel, chest_point=chest_point, save_dir=blocker)        # a file, not a directory
    reply = radio.on_capture(capture())
    assert "error" not in reply.params and len(reply.blobs) == 1
    assert "not saved" in capsys.readouterr().out


def test_a_new_core_connection_drops_the_old_patients(radio, channel):
    table = ActorTable()
    table.add([PATIENT])
    radio.on_state(table)
    radio.on_hello(protocol.HelloResult())
    radio.on_state(table)                                  # the new core's first state, which has no patient
    radio.on_capture(capture())
    assert channel.calls[-1][3] == []
