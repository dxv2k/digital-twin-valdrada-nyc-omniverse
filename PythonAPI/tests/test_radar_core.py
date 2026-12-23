"""The UWB radar in a real headless core: blueprints, needs_renderer, capture routing to fake renderer clients, the sensor
event with its ground truth, and the patient records in render.state.

Starts its own core (`python core/serve.py` on a free port, about 25 s for the world); the renderers are sockets that speak
valdrada.render/0, so no GPU is needed:

    python -m unittest discover -s PythonAPI/tests -p 'test_radar_core.py' -v
"""
import json
import math
import os
import queue
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(HERE, ".."))
import spatialtwin  # noqa: E402

PYTHON = sys.executable
KIND_JSON, KIND_BLOB = 1, 2

RADAR_DEFAULTS = {
    "frequency": 7.9872e9, "bandwidth": 499.2e6, "tx_rows": 1, "tx_cols": 1, "rx_rows": 1, "rx_cols": 2,
    "spacing": 0.5, "pattern": "iso", "taps": 64, "max_depth": 3, "sensor_tick": 0.0, "role_name": "",
}
PATIENT_DEFAULTS = {"breath_hz": 0.25, "breath_mm": 4.0, "heart_hz": 1.2, "heart_mm": 0.3, "rcs": 0.1}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _cir_blob(radar: dict) -> bytes:
    """complex64 [rx_ant, tx_ant, taps] with the flat index as the real part and its negative as the imaginary part."""
    n = radar["rx"][0] * radar["rx"][1] * radar["tx"][0] * radar["tx"][1] * radar["taps"]
    return struct.pack(f"<{2 * n}f", *(v for i in range(n) for v in (i, -i)))


class FakeRenderer:
    """A renderer client that records render.state / render.capture and answers every capture."""

    def __init__(self, port: int, renderer: str, outputs):
        self.states = []
        self.captures = []
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self._hello = queue.Queue()
        self._send({"id": 1, "method": "render.hello", "params": {
            "protocol": "valdrada.render/0", "renderer": renderer, "version": "test 1.0", "outputs": list(outputs)}})
        self.sock.settimeout(None)
        threading.Thread(target=self._serve, daemon=True).start()
        self._hello.get(timeout=20)

    def _send(self, msg: dict, blobs=()) -> None:
        body = json.dumps({**msg, "blobs": len(blobs)} if blobs else msg).encode()
        out = struct.pack(">IB", len(body) + 1, KIND_JSON) + body
        for b in blobs:
            out += struct.pack(">IB", len(b) + 1, KIND_BLOB) + b
        self.sock.sendall(out)

    def _recv(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise OSError("closed")
            buf += chunk
        return bytes(buf)

    def _frame(self):
        n, kind = struct.unpack(">IB", self._recv(5))
        return kind, self._recv(n - 1)

    def _serve(self) -> None:
        try:
            while True:
                kind, payload = self._frame()
                if kind != KIND_JSON:
                    continue
                msg = json.loads(payload)
                for _ in range(msg.get("blobs") or 0):
                    self._frame()
                if msg.get("id") == 1:
                    self._hello.put(msg)
                elif msg.get("event") == "render.state":
                    self.states.append(msg)
                elif msg.get("event") == "render.capture":
                    self.captures.append(msg)
                    self._answer(msg)
        except OSError:
            pass

    def _answer(self, cap: dict) -> None:
        params = {"capture": cap["capture"], "frame": cap["frame"], "outputs": cap["outputs"]}
        if cap["outputs"] == ["cir"]:
            r = cap["radar"]
            rx, tx = r["rx"][0] * r["rx"][1], r["tx"][0] * r["tx"][1]
            params.update(width=r["taps"], height=rx * tx, cir={
                "tau0": 0.0, "fc": r["frequency"], "bw": r["bandwidth"], "rx_ant": rx, "tx_ant": tx, "taps": r["taps"]})
            blob = _cir_blob(r)
        else:
            params.update(width=4, height=2)
            blob = bytes(32)
        self._send({"id": 1000 + cap["capture"], "method": "render.result", "params": params}, [blob])

    def patient_updates(self, pid: int):
        """(added records, number of removes) of actor `pid` across the states received so far."""
        added = [a for s in list(self.states) for a in s["actors"]["add"] if a["id"] == pid]
        removed = sum(pid in s["actors"]["remove"] for s in list(self.states))
        return added, removed

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class RadarCoreTest(unittest.TestCase):
    core = None
    port = 0

    @classmethod
    def setUpClass(cls):
        cls.port = _free_port()
        cls.log = tempfile.NamedTemporaryFile("w+", suffix=".log", prefix="valdrada-core-test-")
        env = {k: v for k, v in os.environ.items() if k != "DISPLAY"}
        cls.core = subprocess.Popen([PYTHON, os.path.join(REPO, "core/serve.py"), "--port", str(cls.port), "--host", "127.0.0.1",
                                     "--seed", "1", "--idle-fps", "0", "--pedestrians", "procedural"],
                                    stdout=cls.log, stderr=subprocess.STDOUT, env=env, cwd=REPO)
        client = spatialtwin.Client("127.0.0.1", cls.port, timeout=60)
        try:
            client.wait_until_ready(120)
        except Exception:
            cls.tearDownClass()
            raise
        finally:
            client.close()

    @classmethod
    def tearDownClass(cls):
        if cls.core is not None:
            cls.core.terminate()
            try:
                cls.core.wait(10)
            except subprocess.TimeoutExpired:
                cls.core.kill()
        cls.log.close()

    def setUp(self):
        self.client = spatialtwin.Client("127.0.0.1", self.port, timeout=30)
        self.addCleanup(self.client.close)
        self.renderers = []
        self.addCleanup(self._detach_all)
        self.world = self.client.get_world()
        self.world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        self.library = self.world.get_blueprint_library()

    def _attach(self, renderer: str, outputs) -> FakeRenderer:
        r = FakeRenderer(self.port, renderer, outputs)
        self.renderers.append(r)
        return r

    def _detach_all(self) -> None:
        for r in self.renderers:
            r.close()
        deadline = time.time() + 10
        while self.client.get_renderer_info().attached and time.time() < deadline:
            time.sleep(0.1)

    def _spawn(self, blueprint_id: str, x: float, y: float, z: float, **attributes):
        bp = self.world.get_blueprint_library().find(blueprint_id)        # a fresh copy: set_attribute sticks to it
        for name, value in attributes.items():
            bp.set_attribute(name, value)
        actor = self.world.spawn_actor(bp, spatialtwin.Transform(spatialtwin.Location(x, y, z)))
        self.addCleanup(actor.destroy)
        return actor

    def _listen(self, sensor) -> list:
        """Raw (meta, blob) sensor events of `sensor`, independent of the SensorData class of the format."""
        events = []
        transport = self.client._transport
        transport.add_listener(sensor.id, lambda meta, blobs: events.append((meta, bytes(blobs[0]))))
        self.addCleanup(transport.remove_listener, sensor.id)
        transport.call("sensor.listen", {"id": sensor.id})
        return events

    def test_blueprints_carry_the_radar_and_patient_defaults(self):
        for blueprint_id, tags, defaults in (("sensor.radar.uwb", ["sensor", "radar"], RADAR_DEFAULTS),
                                             ("static.patient", ["static", "patient"], PATIENT_DEFAULTS)):
            bp = self.library.find(blueprint_id)
            self.assertEqual((bp.tags, bp.attributes), (tags, defaults))

    def test_bad_attributes_are_rejected_and_counts_clamped(self):
        for blueprint_id, name, value in (("sensor.radar.uwb", "pattern", "bogus"), ("sensor.radar.uwb", "frequency", 0),
                                          ("static.patient", "rcs", 0), ("static.patient", "breath_hz", 0),
                                          ("static.patient", "heart_hz", -1), ("static.patient", "breath_mm", -0.1),
                                          ("static.patient", "heart_mm", "inf")):
            with self.subTest(blueprint=blueprint_id, attribute=name):
                with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
                    self._spawn(blueprint_id, 0, 0, 1, **{name: value})
                self.assertEqual(ctx.exception.code, "bad_attribute")
        radar = self._spawn("sensor.radar.uwb", 0, 0, 2.8, taps=1024)
        self.assertEqual(self.world.get_actors("sensor.radar.uwb").find(radar.id).attributes["taps"], 512)

    def test_a_listening_radar_without_a_renderer_reports_needs_renderer(self):
        radar = self._spawn("sensor.radar.uwb", 0, 0, 2.8)
        with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:      # the same answer a camera gets
            self.client._transport.call("sensor.listen", {"id": radar.id})
        self.assertEqual(ctx.exception.code, "needs_renderer")

        renderer = self._attach("fake-rgb", ["rgb"])
        events = self._listen(radar)
        for attached in (True, False):                                    # no renderer serves cir; no renderer at all
            if not attached:
                renderer.close()
                deadline = time.time() + 10
                while self.client.get_renderer_info().attached and time.time() < deadline:
                    time.sleep(0.1)
            with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
                self.world.tick()
            self.assertEqual(ctx.exception.code, "needs_renderer")
            rows = self.world.last_tick["timing"]["sensors"]
            self.assertEqual([(r["sensors"], r["error"], r["outputs"]) for r in rows], [([radar.id], "needs_renderer", ["cir"])])
        self.assertEqual(events, [])
        self.assertEqual(renderer.captures, [])

    def test_camera_and_radar_on_one_mount_go_to_their_own_renderers(self):
        rgb = self._attach("fake-rgb", ["rgb"])
        cir = self._attach("fake-cir", ["cir"])
        patient = self._spawn("static.patient", 0, 0, 0.8, heart_hz=1.5)
        self._spawn("static.patient", 30, 0, 0.8, breath_hz=0.5)          # farther: not the truth of this radar
        camera = self._spawn("sensor.camera.rgb", 0, 0, 2.8)
        radar = self._spawn("sensor.radar.uwb", 0, 0, 2.8, taps=32)
        images, frames = self._listen(camera), self._listen(radar)
        self.world.tick()

        self.assertEqual([(c["outputs"], c["sensors"], "radar" in c) for c in rgb.captures], [(["rgb"], [camera.id], False)])
        self.assertEqual(len(cir.captures), 1)
        cap = cir.captures[0]
        self.assertEqual((cap["outputs"], cap["sensors"], cap["width"], cap["height"]), (["cir"], [radar.id], 32, 2))
        self.assertEqual(cap["radar"], {"frequency": 7.9872e9, "bandwidth": 499.2e6, "tx": [1, 1], "rx": [1, 2],
                                        "spacing": 0.5, "pattern": "iso", "taps": 32, "max_depth": 3})
        self.assertEqual(cap["transform"]["location"], {"x": 0.0, "y": 0.0, "z": 2.8})

        self.assertEqual(len(images), 1)
        self.assertEqual(len(frames), 1)
        meta, blob = frames[0]
        self.assertEqual((meta["format"], meta["type_id"], meta["width"], meta["height"]), ("cir_c64", "sensor.radar.uwb", 32, 2))
        self.assertNotIn("fov", meta)
        self.assertEqual(meta["cir"], {"tau0": 0.0, "fc": 7.9872e9, "bw": 499.2e6, "rx_ant": 2, "tx_ant": 1, "taps": 32})
        self.assertEqual(blob, _cir_blob(cap["radar"]))
        truth = meta["truth"]
        t = meta["timestamp"]
        self.assertEqual((truth["patient"], truth["rr_bpm"], truth["hr_bpm"]), (patient.id, 15.0, 90.0))
        self.assertAlmostEqual(truth["range_m"], 2.0, places=3)
        self.assertAlmostEqual(truth["displacement_mm"],
                               4.0 * math.sin(2 * math.pi * 0.25 * t) + 0.3 * math.sin(2 * math.pi * 1.5 * t), places=3)

    def test_the_renderer_is_told_about_a_patient_and_its_changes(self):
        cir = self._attach("fake-cir", ["cir"])
        patient = self._spawn("static.patient", 1, 0, 0.8)
        radar = self._spawn("sensor.radar.uwb", 1, 0, 2.8)
        self._listen(radar)                                               # each tick then waits for the states before it
        self.world.tick()
        self.world.tick()
        record = {"id": patient.id, "type": "patient", "api": True, "location": {"x": 1.0, "y": 0.0, "z": 0.8},
                  "rotation": {"pitch": 0.0, "yaw": 0.0, "roll": 0.0}, **PATIENT_DEFAULTS}
        self.assertEqual(cir.patient_updates(patient.id), ([record], 0))

        patient.set_transform(spatialtwin.Transform(spatialtwin.Location(1, 0.5, 0.8), spatialtwin.Rotation(0, 0, 90)))
        self.world.tick()
        moved = {**record, "location": {"x": 1.0, "y": 0.5, "z": 0.8}, "rotation": {"pitch": 0.0, "yaw": 0.0, "roll": 90.0}}
        self.assertEqual(cir.patient_updates(patient.id), ([record, moved], 0))

        patient.destroy()
        self.world.tick()
        self.assertEqual(cir.patient_updates(patient.id), ([record, moved], 1))


if __name__ == "__main__":
    unittest.main()
