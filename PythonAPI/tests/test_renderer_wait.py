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


class FakeServer:
    """A server stand-in on its own port that only speaks the protocol: server.info answers `info`, sensor.listen answers the
    core's needs_renderer error, everything else an empty result. No core, no world."""

    def __init__(self, info: dict):
        self.info = info
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.port = self.listener.getsockname()[1]
        self.conns = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            self.conns.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _recv(self, conn, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise OSError("closed")
            buf += chunk
        return buf

    def _serve(self, conn) -> None:
        try:
            while True:
                n, _kind = struct.unpack(">IB", self._recv(conn, 5))
                msg = json.loads(self._recv(conn, n - 1))
                method = msg.get("method")
                if method == "server.status":
                    out = {"result": {"ready": True, "server_version": "fake"}}
                elif method == "server.info":
                    out = {"result": self.info}
                elif method == "sensor.listen":
                    out = {"error": {"code": "needs_renderer", "message": "sensor 1: sensor data needs a renderer client; this server "
                                     "is the headless core (simulation, no pixels). See docs/specs/render-protocol.md"}}
                else:
                    out = {"result": {}}
                body = json.dumps({"id": msg["id"], **out}).encode()
                conn.sendall(struct.pack(">IB", len(body) + 1, 1) + body)
        except OSError:
            pass

    def close(self) -> None:
        self.listener.close()
        for c in self.conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()


class FakeServerTest(unittest.TestCase):
    """The error texts and the wait logic against a protocol-only fake (no node needed)."""

    def _server(self, info: dict) -> FakeServer:
        fake = FakeServer(info)
        self.addCleanup(fake.close)
        return fake

    def _client(self, fake: FakeServer) -> "spatialtwin.Client":
        client = spatialtwin.Client("127.0.0.1", fake.port, timeout=10)
        self.addCleanup(client.close)
        return client

    def test_builtin_server_is_told_by_its_engine_field(self):
        from spatialtwin.client import _is_builtin
        self.assertTrue(_is_builtin({"engine": "valdrada", "gpu": "G"}))
        self.assertFalse(_is_builtin({"engine": "valdrada-core", "renderer": None}))
        self.assertFalse(_is_builtin({"engine": "valdrada-core"}))          # the engine field wins over a missing renderer key
        self.assertTrue(_is_builtin({"gpu": "G"}))                          # a server that reports no engine: no renderer key
        self.assertFalse(_is_builtin({"renderer": []}))

    def test_wait_with_a_name_fails_at_once_against_the_builtin_renderer(self):
        client = self._client(self._server({"engine": "valdrada", "gpu": "Fake GPU"}))
        started = time.time()
        with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
            client.wait_for_renderer(timeout=60.0, name="omniverse")
        self.assertLess(time.time() - started, 5.0)
        self.assertEqual(ctx.exception.code, "needs_renderer")
        self.assertIn("Valdrada.exe", str(ctx.exception))
        self.assertIn("'omniverse'", str(ctx.exception))
        info = client.wait_for_renderer(timeout=5.0)                       # without a name it is attached at once
        self.assertEqual((info.name, info.attached, info.gpu), ("builtin", True, "Fake GPU"))
        self.assertEqual(client.wait_for_renderer(timeout=5.0, name="builtin").name, "builtin")
        self.assertIn("no 'omniverse' renderer attached", str(client.get_renderer_info(name="omniverse")))
        self.assertIn("attached: builtin", str(client.get_renderer_info(name="omniverse")))

    def test_a_core_without_a_renderer_does_not_fail_fast(self):
        client = self._client(self._server({"engine": "valdrada-core", "renderer": None}))
        started = time.time()
        with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
            client.wait_for_renderer(timeout=1.5, name="omniverse")
        self.assertGreaterEqual(time.time() - started, 1.4)
        self.assertIn("(wanted 'omniverse')", str(ctx.exception))

    def test_progress_fires_at_the_start_then_every_15_seconds(self):
        client = self._client(self._server({"engine": "valdrada-core", "renderer": None}))
        notes = []
        started = time.time()
        with self.assertRaises(spatialtwin.SpatialTwinError):
            client.wait_for_renderer(timeout=1.5, progress=lambda line: notes.append((time.time() - started, line)))
        self.assertEqual(len(notes), 1, notes)                             # the 15 s tick did not come within 1.5 s
        self.assertLess(notes[0][0], 0.5)
        self.assertIn(f"waiting for a renderer to attach to 127.0.0.1:{client.port}", notes[0][1])

    def test_the_error_names_the_port_of_its_own_connection(self):
        """Two connections open, the second made last: each error names its own core, not the most recent one."""
        first, second = self._server({"engine": "valdrada-core", "renderer": None}), self._server({"engine": "valdrada-core", "renderer": None})
        a, b = self._client(first), self._client(second)
        for client, fake, other in ((a, first, second), (b, second, first)):
            with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
                client._transport.call("sensor.listen", {"id": 1})
            text = str(ctx.exception)
            self.assertIn(f"No renderer is attached to the core at 127.0.0.1:{fake.port}.", text)
            self.assertIn(f"run_omniverse.py --attach --port {fake.port}", text)
            self.assertIn(f"ValdradaUE.sh --renderer-only --core-host 127.0.0.1 --port {fake.port}", text)
            self.assertNotIn(str(other.port), text)
            with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
                client.wait_for_renderer(timeout=1.0)
            self.assertIn(f"127.0.0.1:{fake.port}", str(ctx.exception))
            self.assertNotIn(str(other.port), str(ctx.exception))

    def test_a_remote_core_gets_remote_commands(self):
        from spatialtwin.transport import no_renderer_help
        text = no_renderer_help("10.0.0.5", 2001)
        self.assertIn("core at 10.0.0.5:2001", text)
        self.assertIn("ValdradaUE.sh --renderer-only --core-host 10.0.0.5 --port 2001", text)
        self.assertIn("on 10.0.0.5 itself", text)                          # the Omniverse launcher attaches to a local core only
        self.assertIn("Valdrada.exe", text)

    def test_no_connection_error_names_every_way_to_start_a_server(self):
        port = _free_port()
        with self.assertRaises(ConnectionError) as ctx:
            spatialtwin.Client("127.0.0.1", port, timeout=1.0)
        text = str(ctx.exception)
        self.assertIn(f"run_omniverse.py --port {port}", text)
        self.assertIn(f"ValdradaUE.sh --port {port}", text)
        self.assertIn(f"Valdrada.exe --port {port}", text)

    def test_an_error_without_a_connection_is_left_as_it_is(self):
        err = spatialtwin.SpatialTwinError("needs_renderer", "no renderer is attached")
        self.assertEqual(str(err), "needs_renderer: no renderer is attached")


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
        self.assertIn(f"ValdradaUE.sh --renderer-only --core-host 127.0.0.1 --port {self.port}", text)
        self.assertIn("Valdrada.exe", text)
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

    def test_info_for_a_name_says_what_is_attached_instead(self):
        self._attach("omniverse")
        self.assertTrue(self.client.wait_for_renderer(timeout=15.0).attached)
        info = self.client.get_renderer_info(name="unreal")
        self.assertEqual((info.name, info.attached), ("none", False))
        self.assertEqual(str(info), f"no 'unreal' renderer attached to 127.0.0.1:{self.port} (attached: omniverse)")
        self.assertIn("(no renderer is attached)", str(RendererInfo("none", False, address="a:1", wanted="unreal")))

    def test_tick_error_for_a_partly_served_group_names_the_right_core(self):
        self._attach("omniverse", outputs=("rgb", "depth", "semantic"))
        self.assertTrue(self.client.wait_for_renderer(timeout=15.0).attached)
        world = self.client.get_world()
        world.apply_settings(spatialtwin.WorldSettings(synchronous_mode=True, fixed_delta_seconds=0.05))
        self.addCleanup(world.apply_settings, spatialtwin.WorldSettings(synchronous_mode=False))
        cam = world.spawn_actor(world.get_blueprint_library().find("sensor.camera.instance_segmentation"),
                                spatialtwin.Transform(spatialtwin.Location(0, 0, 20)))
        self.addCleanup(cam.destroy)
        cam.listen(lambda image: None)
        with self.assertRaises(spatialtwin.SpatialTwinError) as ctx:
            world.tick()
        self.assertEqual(ctx.exception.code, "needs_renderer")
        self.assertIn("no attached renderer serves any of instance, labels (attached renderers serve depth, rgb, semantic)", str(ctx.exception))
        self.assertIn("client.get_renderer_info().outputs", str(ctx.exception))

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
