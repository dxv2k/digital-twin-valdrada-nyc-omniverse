"""Client.get_renderer_info / wait_for_renderer against a real headless core: no renderer, then a fake renderer client.

Starts its own core (`node tools/core/serve.mjs` on a free port, about 10 s for the world) and attaches a minimal fake
renderer that only says render.hello, so no Kit, GPU or Docker is needed:

    python -m unittest discover -s PythonAPI/tests -p 'test_renderer_wait.py' -v

`VALDRADA_TEST_NODE` names the node binary (default: the one on PATH); the tests skip when there is none.
"""
import json
import os
import shutil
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
from spatialtwin.client import RendererInfo  # noqa: E402

NODE = os.environ.get("VALDRADA_TEST_NODE") or shutil.which("node")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeRenderer:
    """A renderer client that does nothing but identify itself (render.hello) and keep the connection open."""

    def __init__(self, port: int, renderer: str, outputs=("rgb", "depth", "semantic"), max_size=(3840, 2160), gpu="Fake GPU"):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        hello = {"id": 1, "method": "render.hello", "params": {
            "protocol": "valdrada.render/0", "renderer": renderer, "version": "test 1.0", "outputs": list(outputs),
            "max_size": list(max_size), "tier": "high", "amodal": True, "gpu": gpu}}
        body = json.dumps(hello).encode()
        self.sock.sendall(struct.pack(">IB", len(body) + 1, 1) + body)
        self.sock.settimeout(None)
        threading.Thread(target=self._drain, daemon=True).start()   # the core streams state to a renderer; read and drop it

    def _drain(self) -> None:
        try:
            while self.sock.recv(1 << 16):
                pass
        except OSError:
            pass

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


@unittest.skipUnless(NODE, "node is not on PATH")
class RendererWaitTest(unittest.TestCase):
    core = None
    port = 0

    @classmethod
    def setUpClass(cls):
        cls.port = _free_port()
        cls.log = tempfile.NamedTemporaryFile("w+", suffix=".log", prefix="valdrada-core-test-")
        env = {k: v for k, v in os.environ.items() if k != "DISPLAY"}
        cls.core = subprocess.Popen([NODE, os.path.join(REPO, "tools/core/serve.mjs"), "--port", str(cls.port), "--host", "127.0.0.1",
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
        self.client = spatialtwin.Client("127.0.0.1", self.port, timeout=10)
        self.addCleanup(self.client.close)
        self.renderers = []
        self.addCleanup(self._detach_all)

    def _attach(self, renderer: str, **kw) -> FakeRenderer:
        r = FakeRenderer(self.port, renderer, **kw)
        self.renderers.append(r)
        return r

    def _detach_all(self) -> None:
        for r in self.renderers:
            r.close()
        deadline = time.time() + 10
        while time.time() < deadline and self.client.get_renderer_info().attached:   # the core notices the closed socket
            time.sleep(0.1)

    # ---------------------------------------------------------------- no renderer
    def test_no_renderer_info(self):
        info = self.client.get_renderer_info()
        self.assertEqual((info.name, info.attached, info.outputs, info.max_size, info.gpu), ("none", False, (), None, None))
        self.assertIn(f"127.0.0.1:{self.port}", str(info))

    def test_wait_times_out_and_says_what_to_start(self):
        started = time.time()
        with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
            self.client.wait_for_renderer(timeout=2.0)
        took = time.time() - started
        self.assertGreaterEqual(took, 1.9)
        self.assertLess(took, 8.0)
        e = ctx.exception
        self.assertEqual(e.code, "needs_renderer")
        text = str(e)
        self.assertIn(f"no renderer attached to 127.0.0.1:{self.port} within 2 s", text)
        self.assertIn(f"tools/usd/omniverse/run_omniverse.py --attach --port {self.port}", text)
        self.assertIn(f"-ValdradaPort={self.port}", text)
        self.assertIn("wait_for_renderer", text)

    def test_wait_with_a_name_says_which_one(self):
        with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
            self.client.wait_for_renderer(timeout=1.0, name="unreal")
        self.assertIn("(wanted 'unreal')", str(ctx.exception))

    def test_sensor_listen_without_a_renderer_says_what_to_start(self):
        world = self.client.get_world()
        cam = world.spawn_actor(world.get_blueprint_library().find("sensor.camera.rgb"), spatialtwin.Transform(spatialtwin.Location(0, 0, 20)))
        self.addCleanup(cam.destroy)
        with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
            cam.listen(lambda image: None)
        self.assertEqual(ctx.exception.code, "needs_renderer")
        self.assertIn("run_omniverse.py", str(ctx.exception))
        self.assertIn(f"127.0.0.1:{self.port}", str(ctx.exception))

    def test_refused_connection_names_the_launcher(self):
        port = _free_port()
        with self.assertRaises(ConnectionError) as ctx:
            spatialtwin.Client("127.0.0.1", port, timeout=1.0)
        self.assertIn(f"no Valdrada server on 127.0.0.1:{port}", str(ctx.exception))
        self.assertIn("run_omniverse.py", str(ctx.exception))

    # ---------------------------------------------------------------- a fake renderer attached
    def test_wait_returns_once_a_renderer_attaches(self):
        threading.Timer(1.5, lambda: self._attach("omniverse")).start()
        notes = []
        started = time.time()
        info = self.client.wait_for_renderer(timeout=30.0, name="omniverse", progress=notes.append)
        self.assertGreaterEqual(time.time() - started, 1.0)
        self.assertIsInstance(info, RendererInfo)
        self.assertTrue(info.attached)
        self.assertEqual((info.name, info.version, info.gpu), ("omniverse", "test 1.0", "Fake GPU"))
        self.assertEqual(info.outputs, ("rgb", "depth", "semantic"))
        self.assertEqual(info.max_size, (3840, 2160))
        self.assertEqual(self.client.get_renderer_info().name, "omniverse")
        self.assertIn("serves rgb, depth, semantic", str(info))

    def test_unreal_attaches_the_same_way(self):
        self._attach("unreal", outputs=("rgb", "semantic", "instance", "depth", "labels"), max_size=(7680, 4320), gpu="RTX 5090")
        info = self.client.wait_for_renderer(timeout=15.0, name="unreal")
        self.assertEqual((info.name, info.gpu, info.max_size), ("unreal", "RTX 5090", (7680, 4320)))
        self.assertEqual(self.client.wait_for_renderer(timeout=1.0).name, "unreal")      # any name

    def test_waiting_for_the_other_renderer_times_out_and_lists_what_is_attached(self):
        self._attach("unreal")
        self.assertTrue(self.client.wait_for_renderer(timeout=15.0).attached)
        self.assertFalse(self.client.get_renderer_info(name="omniverse").attached)
        with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
            self.client.wait_for_renderer(timeout=1.5, name="omniverse")
        self.assertEqual(ctx.exception.code, "needs_renderer")
        self.assertIn("attached: unreal", str(ctx.exception))

    def test_info_goes_back_to_none_when_the_renderer_leaves(self):
        r = self._attach("omniverse")
        self.assertTrue(self.client.wait_for_renderer(timeout=15.0).attached)
        r.close()
        deadline = time.time() + 10
        while self.client.get_renderer_info().attached and time.time() < deadline:
            time.sleep(0.1)
        self.assertEqual(self.client.get_renderer_info().name, "none")


if __name__ == "__main__":
    unittest.main()
