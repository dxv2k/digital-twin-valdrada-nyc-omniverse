"""Non-finite floats in a request: refused locally with the field named, and bad_json no longer costs a timeout.

`EncoderTest` needs nothing. `NonFiniteLiveTest` needs a running server (any backend: the check runs in the request
encoder, before the wire):

    VALDRADA_TEST_PORT=2321 python -m unittest discover -s PythonAPI/tests -p 'test_nonfinite.py' -v

`VALDRADA_TEST_HOST` defaults to 127.0.0.1. The last two tests speak the protocol directly, because the Python API now
refuses to send the frame they exercise. `test_bad_json_echoes_the_request_id` reads the live server's bad_json handler
(`core/api/server.mjs`): restart the core after changing that file, or the test measures the old process.
"""
import json
import math
import os
import socket
import struct
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import spatialtwin  # noqa: E402
from spatialtwin import Location, Rotation, Transform  # noqa: E402
from spatialtwin.transport import KIND_JSON, _first_nonfinite  # noqa: E402

PORT = os.environ.get("VALDRADA_TEST_PORT", os.environ.get("BOUNDLESS_TEST_PORT"))
HOST = os.environ.get("VALDRADA_TEST_HOST", os.environ.get("BOUNDLESS_TEST_HOST", "127.0.0.1"))


def _recv_exact(sock, n):
    buf = bytearray(n)
    got = 0
    while got < n:
        k = sock.recv_into(memoryview(buf)[got:], n - got)
        if not k:
            raise ConnectionError("the server closed the connection")
        got += k
    return bytes(buf)


def _send_json(sock, payload: bytes):
    sock.sendall(struct.pack(">IB", len(payload) + 1, KIND_JSON) + payload)


def _read_json(sock):
    n, kind = struct.unpack(">IB", _recv_exact(sock, 5))
    assert kind == KIND_JSON, f"expected a JSON frame, got kind {kind}"
    return json.loads(_recv_exact(sock, n - 1))


class EncoderTest(unittest.TestCase):
    """Offline: the encoder names the first non-finite field it finds."""

    def test_first_nonfinite_names_the_path(self):
        path, bad = _first_nonfinite({"location": {"x": float("nan"), "y": 1.0}}, "params")
        self.assertEqual(path, "params.location.x")
        self.assertTrue(math.isnan(bad))
        self.assertEqual(_first_nonfinite({"pts": [(1.0, 2.0, float("inf"))]}, "params")[0], "params.pts[0][2]")
        self.assertIsNone(_first_nonfinite({"location": {"x": 1e308, "y": -0.0}}, "params"))


@unittest.skipUnless(PORT, "set VALDRADA_TEST_PORT to the port of a running server")
class NonFiniteLiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = spatialtwin.Client(HOST, int(PORT), timeout=60.0)
        cls.client.set_timeout(60.0)
        cls.world = cls.client.get_world()

    @classmethod
    def tearDownClass(cls):
        cls.client.close()

    def assertRefused(self, call, field: str):
        started = time.monotonic()
        with self.assertRaises(ValueError) as caught:
            call()
        elapsed = time.monotonic() - started
        message = str(caught.exception)
        self.assertIn(field, message)
        self.assertIn("not a finite float", message)
        self.assertLess(elapsed, 1.0, "the client waited instead of refusing the request locally")
        return message

    def test_get_surface_nan(self):
        m = self.world.get_map()
        self.assertRefused(lambda: m.get_surface(Location(float("nan"), 0.0, 0.0)), "params.location.x")

    def test_get_surface_infinity(self):
        m = self.world.get_map()
        self.assertRefused(lambda: m.get_surface(Location(0.0, 0.0, float("-inf"))), "params.location.z")

    def test_spawn_actor_nonfinite_transform(self):
        lib = self.world.get_blueprint_library()
        car = lib.find("vehicle.taxi2")
        self.assertRefused(lambda: self.world.spawn_actor(car, Transform(Location(float("inf"), 0.0, 0.0))),
                           "params.transform.location.x")
        self.assertRefused(lambda: self.world.try_spawn_actor(car, Transform(Location(0.0, float("nan"), 0.0))),
                           "params.transform.location.y")      # only SpatialTwinError becomes None

    def test_set_transform_nonfinite(self):
        spectator = self.world.get_spectator()
        self.assertRefused(lambda: spectator.set_transform(Transform(Location(float("nan"), 0.0, 0.0))),
                           "params.transform.location.x")

    def test_camera_transform_nonfinite(self):
        lib = self.world.get_blueprint_library()
        spectator = self.world.get_spectator()
        here = spectator.get_location()
        self.assertRefused(
            lambda: self.world.spawn_actor(lib.find("sensor.camera.rgb"), Transform(Location(0.0, float("nan"), 0.0)),
                                           attach_to=spectator),
            "params.transform.location.y")
        camera = self.world.spawn_actor(lib.find("sensor.camera.rgb"), Transform(here))
        try:
            self.assertRefused(lambda: camera.set_transform(Transform(here, Rotation(yaw=float("nan")))),
                               "params.transform.rotation.yaw")
            self.assertRefused(lambda: camera.set_transform(Transform(Location(float("nan"), here.y, here.z))),
                               "params.transform.location.x")
        finally:
            camera.destroy()

    def test_the_connection_survives_a_refused_request(self):
        with self.assertRaises(ValueError):
            self.world.get_map().get_surface(Location(float("nan"), 0.0, 0.0))
        self.assertGreater(self.world.get_settings().fixed_delta_seconds, 0.0)

    def test_bad_json_echoes_the_request_id(self):
        with socket.create_connection((HOST, int(PORT)), timeout=5.0) as sock:
            started = time.monotonic()
            _send_json(sock, b'{"id":77,"method":"map.get_surface","params":{"location":{"x":NaN,"y":0,"z":0}}}')
            reply = _read_json(sock)
            elapsed = time.monotonic() - started
        self.assertEqual(reply["id"], 77)
        self.assertEqual(reply["error"]["code"], "bad_json")
        self.assertLess(elapsed, 2.0)

    def test_bad_json_without_a_readable_id(self):
        with socket.create_connection((HOST, int(PORT)), timeout=5.0) as sock:
            _send_json(sock, b'{"method":"world.get_settings","params":{"dt":Infinity}}')
            reply = _read_json(sock)
        self.assertIsNone(reply["id"])
        self.assertEqual(reply["error"]["code"], "bad_json")


if __name__ == "__main__":
    unittest.main()
