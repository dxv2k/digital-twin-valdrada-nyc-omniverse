#!/usr/bin/env python3
"""Host tests for the dev session (kit_session.py, valdrada_omni/dev_session.py, tests/acceptance/kit_dev.py): no Docker, no Kit,
no GPU. The Kit side is exercised through its pure parts (reload order, layer restore, flag planning) and a fake responder
on the control directory; the layer test needs usd-core and is skipped without it.

    cd /tmp && ~/.local/bin/uv run --no-config --no-project --with numpy --with usd-core \\
        python renderer/tests/unit/test_kit_session.py -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))                 # renderer: kit_session, valdrada_omni
sys.path.insert(0, str(HERE.parent / "acceptance"))        # kit_dev
import kit_session as ks  # noqa: E402
from valdrada_omni import dev_session as ds  # noqa: E402
import kit_dev  # noqa: E402
from valdrada_omni import kit_host  # noqa: E402

try:
    from pxr import Sdf, Usd, UsdGeom
except ImportError:                                           # pragma: no cover - host without usd-core
    Sdf = None


class ReloadOrder(unittest.TestCase):
    def setUp(self):
        for name in ("capture", "pools", "walker_pool", "writers", "walker_writers", "env", "night", "scene", "client",
                     "trains", "rigid", "labels", "protocol", "actors", "link"):
            if f"valdrada_omni.{name}" not in sys.modules:
                try:
                    __import__(f"valdrada_omni.{name}")
                except ImportError:                           # pxr-importing modules on a host without usd-core
                    pass
        self.order = ds.reload_order()

    def test_leaves_first_and_package_last(self):
        pos = {name: i for i, name in enumerate(self.order)}
        self.assertEqual(self.order[-1], "valdrada_omni")
        for early, late in (("actors", "client"), ("link", "client"), ("protocol", "client"), ("client", "capture"),
                            ("labels", "capture"), ("protocol", "capture"), ("capture", "kit_host")):
            self.assertLess(pos[f"valdrada_omni.{early}"], pos[f"valdrada_omni.{late}"], (early, late))
        if "valdrada_omni.pools" in pos:
            for early, late in (("rigid", "trains"), ("trains", "pools"), ("writers", "pools"), ("pools", "walker_pool")):
                if f"valdrada_omni.{early}" in pos:
                    self.assertLess(pos[f"valdrada_omni.{early}"], pos[f"valdrada_omni.{late}"], (early, late))

    def test_the_running_controller_and_the_checks_are_not_reloaded(self):
        self.assertNotIn("valdrada_omni.dev_session", self.order)
        self.assertFalse([n for n in self.order if ".check_" in n or n.endswith("kit_parity_host") or n.endswith("kit_dev")])

    def test_lazy_function_level_imports_are_reached(self):
        self.assertIn("valdrada_omni.pools", {*self.order, *(["valdrada_omni.pools"] if "valdrada_omni.pools" not in sys.modules else [])})

    def test_exec_module_keeps_file_and_picks_up_the_overlay_source(self):
        import types
        mod = types.ModuleType("scratch")
        mod.__file__ = "/original/path.py"
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "scratch.py"
            src.write_text("from __future__ import annotations\nVALUE = 7\ndef f() -> int:\n    return VALUE\n")
            ds.exec_module(mod, src)
        self.assertEqual(mod.f(), 7)
        self.assertEqual(mod.__file__, "/original/path.py")


@unittest.skipIf(Sdf is None, "usd-core is not installed")
class LayerRestore(unittest.TestCase):
    def test_everything_authored_after_the_snapshot_is_removed_and_the_rest_kept(self):
        stage = Usd.Stage.CreateInMemory()
        root, session = stage.GetRootLayer(), stage.GetSessionLayer()
        UsdGeom.Xform.Define(stage, "/World")
        with Usd.EditContext(stage, session):
            sim = UsdGeom.Xform.Define(stage, "/Sim").GetPrim()
            sim.SetMetadata("comment", "keep")
        snap_s, snap_r = Sdf.Layer.CreateAnonymous(), Sdf.Layer.CreateAnonymous()
        snap_s.TransferContent(session)
        snap_r.TransferContent(root)
        with Usd.EditContext(stage, session):
            for path in ("/Sim/Vehicles/V1", "/Sim/Vehicles/V2", "/Env", "/Lights/Lamp_00"):
                UsdGeom.Xform.Define(stage, path)
            sim.SetMetadata("comment", "changed")
            stage.GetPrimAtPath("/World").CreateAttribute("foo", Sdf.ValueTypeNames.Int).Set(3)
        UsdGeom.Xform.Define(stage, "/Created")
        with Usd.EditContext(stage, session):
            UsdGeom.Xform.Define(stage, "/Render/PostProcess/SDGPipeline")       # omni.syntheticdata's graph: Kit's, never removed
        stage.GetPrimAtPath("/World").SetActive(False)
        before = ds.spec_count(session), ds.spec_count(root)
        s1, s2 = ds.restore_layer(session, snap_s), ds.restore_layer(root, snap_r)
        self.assertGreater(before[0], ds.spec_count(session))
        self.assertEqual(root.ExportToString(), snap_r.ExportToString())
        self.assertEqual([str(p.GetPath()) for p in stage.Traverse() if not str(p.GetPath()).startswith("/Render")], ["/World", "/Sim"])
        self.assertTrue(stage.GetPrimAtPath("/Render/PostProcess/SDGPipeline"))
        session.GetPrimAtPath("/Render")
        self.assertEqual(s1["prims_removed"], 4)

    def test_the_night_overlay_sublayer_is_kept_and_other_added_sublayers_dropped(self):
        stage = Usd.Stage.CreateInMemory()
        session = stage.GetSessionLayer()
        snap = Sdf.Layer.CreateAnonymous()
        snap.TransferContent(session)
        session.subLayerPaths.insert(0, "/x/out/usd/night/block_night.usda")
        session.subLayerPaths.append("/x/other.usda")
        stats = ds.restore_layer(session, snap)
        self.assertTrue(stats["sublayers_restored"])
        self.assertEqual(list(session.subLayerPaths), ["/x/out/usd/night/block_night.usda"])

    def test_a_second_restore_changes_nothing(self):
        stage = Usd.Stage.CreateInMemory()
        session = stage.GetSessionLayer()
        snap = Sdf.Layer.CreateAnonymous()
        snap.TransferContent(session)
        with Usd.EditContext(stage, session):
            UsdGeom.Xform.Define(stage, "/Sim/Vehicles/V1")
        ds.restore_layer(session, snap)
        again = ds.restore_layer(session, snap)
        self.assertEqual((again["prims_removed"], again["props_removed"]), (0, 0))

    def test_sublayers_added_after_the_snapshot_are_dropped(self):
        stage = Usd.Stage.CreateInMemory()
        session = stage.GetSessionLayer()
        snap = Sdf.Layer.CreateAnonymous()
        snap.TransferContent(session)
        extra = Sdf.Layer.CreateAnonymous("night.usda")
        session.subLayerPaths.insert(0, extra.identifier)
        stats = ds.restore_layer(session, snap)
        self.assertTrue(stats["sublayers_restored"])
        self.assertEqual(list(session.subLayerPaths), [])


class FakeSettings:
    def __init__(self, tree):
        self.tree = dict(tree)

    def get(self, key):
        if key in self.tree:
            return self.tree[key]
        sub = {k[len(key) + 1:].split("/")[0] for k in self.tree if k.startswith(key + "/")}
        if not sub:
            return None
        return {name: self.get(f"{key}/{name}") for name in sorted(sub)}

    def set(self, key, value):
        self.tree[key] = value

    def destroy_item(self, key):
        self.tree.pop(key, None)


class Settings(unittest.TestCase):
    def test_restore_puts_back_changed_and_destroys_created_keys(self):
        cs = FakeSettings({"/rtx/post/tonemap/op": 6, "/rtx/post/tonemap/exposureTime": 0.02, "/rtx/fog/enabled": False})
        snap = ds.flat_settings(cs, "/rtx")
        cs.set("/rtx/post/tonemap/exposureTime", 0.4)
        cs.set("/rtx/fog/distance", 120.0)
        cs.set("/rtx-transient/other", 1)
        out = ds.restore_settings(cs, snap, "/rtx")
        self.assertEqual(cs.tree["/rtx/post/tonemap/exposureTime"], 0.02)
        self.assertNotIn("/rtx/fog/distance", cs.tree)
        self.assertIn("/rtx-transient/other", cs.tree)
        self.assertEqual((out["restored"], out["destroyed"], out["failed"]), (1, 1, 0))


class Planning(unittest.TestCase):
    """DevSession._resolve / _differs without Kit: the flag logic of reload and attach --ensure."""

    def session(self, *start_flags):
        s = object.__new__(ds.DevSession)
        s.dir = Path("/tmp/ctl")
        s.start_args = kit_host.normalize_args(kit_host.parse_args(["--port", "2000", *start_flags]))
        s.args = s.start_args
        s.signature = s._signature(s.start_args, {}, None, {})
        s.code_stamp = {}
        s.closure = []
        s.overlay = {}
        s.parts = None
        s.host_module = None
        return s

    def plan(self, s, argv, **extra):
        plan = {"argv": argv, "env": {}, "overlay": {}, "host_module": None, "host": "127.0.0.1", "port": 2099, **extra}
        plan["args"] = s._resolve(kit_host.parse_args, plan)
        return plan

    def test_a_cold_start_flag_set_resolves_and_inherits_restart_only_options(self):
        s = self.session("--gpu", "0", "--width", "640")
        plan = self.plan(s, ["--aa", "off", "--amodal-cuboid"])
        self.assertEqual((plan["args"].gpu, plan["args"].width), (0, 640))        # left at their defaults: the session's own
        self.assertTrue(plan["args"].amodal_cuboid)
        self.assertEqual(plan["args"].aa, "off")
        self.assertEqual(plan["args"].port, 2099)
        self.assertEqual(plan["args"].subframes, 2)

    def test_flags_that_apply_only_at_start_say_needs_restart(self):
        s = self.session("--gpu", "0")
        for argv in (["--gpu", "1"], ["--width", "1920"], ["--no-actors"], ["--scene", "/x.usda"],
                     ["--instance-label-budget", "static"]):
            with self.assertRaisesRegex(ds.Refused, "needs restart"):
                self.plan(s, argv)

    def test_unknown_flags_are_refused_with_the_parser_message(self):
        with self.assertRaisesRegex(ds.Refused, "not accepted"):
            self.plan(self.session(), ["--no-such-flag"])

    def test_differs_names_the_flags_that_moved_and_a_matching_request_attaches_only(self):
        s = self.session()
        self.assertIsNone(s._differs(self.plan(s, [])))
        why = s._differs(self.plan(s, ["--aa", "off", "--no-cull-union"]))
        self.assertIn("aa", why)
        self.assertIn("cull_union", why)
        self.assertEqual(s._differs(self.plan(s, [], env={"A": "1"})), "env differs")
        self.assertEqual(s._differs(self.plan(s, [], host_module="valdrada_omni.kit_parity_host")), "host_module differs")

    def test_a_code_edit_since_the_last_reload_forces_a_reload(self):
        s = self.session()
        s.closure = ["valdrada_omni.protocol"]
        s.code_stamp = s._stamp()
        self.assertIsNone(s._differs(self.plan(s, [])))
        s.code_stamp["protocol"] = [0, 0]
        self.assertIn("code changed since the last reload (protocol)", s._differs(self.plan(s, [])))

    def test_a_flag_the_edited_kit_host_adds_is_parsed_from_the_new_source(self):
        s = self.session()
        old_parse = kit_host.parse_args
        with tempfile.TemporaryDirectory() as d:
            src = (HERE.parents[1] / "valdrada_omni" / "kit_host.py").read_text()
            patched = src.replace('    return ap.parse_args(argv)\n', '    ap.add_argument("--brand-new", action="store_true")\n'
                                  '    return ap.parse_args(argv)\n', 1)
            self.assertNotEqual(src, patched)
            (Path(d) / ds.OVERLAY_DIR).mkdir()
            path = Path(d) / ds.OVERLAY_DIR / "kit_host.py"
            path.write_text(patched)
            s.overlay = {}
            s.dir = Path(d)
            plan = {"argv": ["--brand-new"], "env": {}, "overlay": {"kit_host": str(path)}, "host_module": None,
                    "host": "127.0.0.1", "port": 2000}
            with self.assertRaises(ds.Refused):
                s._resolve(old_parse, plan)
            # _plan's fallback: the edited source's own parser
            with mock.patch.object(ds, "reload_order", return_value=[]), \
                    mock.patch.object(ds.DevSession, "_sources", lambda self, o, h: iter(())):
                got = s._plan({"argv": ["--brand-new"], "overlay": {"kit_host": str(path)}})
            self.assertTrue(got["args"].brand_new)

    def test_sources_that_do_not_compile_are_refused_before_anything_changes(self):
        s = self.session()
        with tempfile.TemporaryDirectory() as d:
            s.dir = Path(d)
            (Path(d) / ds.OVERLAY_DIR).mkdir()
            bad = Path(d) / ds.OVERLAY_DIR / "pools.py"
            bad.write_text("def broken(:\n")
            with self.assertRaisesRegex(ds.Refused, "does not compile"):
                s._plan({"overlay": {"pools": str(bad)}})
            stranger = Path(d) / ds.OVERLAY_DIR / "nonexistent_module.py"
            stranger.write_text("\n")
            with self.assertRaisesRegex(ds.Refused, "not a valdrada_omni module"):
                s._plan({"overlay": {"nonexistent_module": str(stranger)}})

    def test_a_request_may_only_name_snapshot_sources_and_valdrada_environment(self):
        s = self.session()
        with tempfile.TemporaryDirectory() as d:
            s.dir = Path(d)
            (Path(d) / ds.OVERLAY_DIR).mkdir()
            outside = Path(d) / "pools.py"
            outside.write_text("X = 1\n")
            with self.assertRaisesRegex(ds.Refused, "not under"):
                s._plan({"overlay": {"pools": str(outside)}})
            link = Path(d) / ds.OVERLAY_DIR / "pools.py"                 # a symlink out of the snapshot dir
            link.symlink_to(outside)
            with self.assertRaisesRegex(ds.Refused, "not under"):
                s._plan({"overlay": {"pools": str(link)}})
            with self.assertRaisesRegex(ds.Refused, "not under"):
                s._plan({"overlay": {"pools": str(Path(d) / ds.OVERLAY_DIR / ".." / "pools.py")}})
            for env in ({"LD_PRELOAD": "/tmp/x.so"}, {"PATH": "/tmp"}, {"VALDRADA_OK": "1", "PYTHONPATH": "/tmp"}, {"valdrada_x": "1"}):
                with self.assertRaisesRegex(ds.Refused, "environment key"):
                    s._plan({"env": env})
            self.assertEqual(ds.check_env({"VALDRADA_PARITY_X": "1", "VALDADA_RENDERER_GROUND_LABELS": "0"}),
                             {"VALDRADA_PARITY_X": "1", "VALDADA_RENDERER_GROUND_LABELS": "0"})


class FakeKit:
    """Answers the control directory like DevSession.poll does, from a thread."""

    def __init__(self, ctl: Path, responder):
        self.ctl, self.responder, self.seen = ctl, responder, []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(5)

    def run(self):
        while not self.stop.is_set():
            request = self.ctl / ds.REQUEST
            if request.exists():
                taken = self.ctl / ds.TAKEN
                os.replace(request, taken)
                req = json.loads(taken.read_text())
                self.seen.append(req)
                ds.write_json(self.ctl / ds.response_name(req["id"]), self.responder(req))
                taken.unlink()
            time.sleep(0.02)


class ControlChannel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctl = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(ks, "container", return_value={"status": "running", "ours": True, "ctl": str(self.ctl)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_request_and_response_round_trip(self):
        with FakeKit(self.ctl, lambda req: {"ok": True, "echo": req["argv"], "timings": {}}) as kit:
            resp = ks.call(self.ctl, "reload", argv=["--aa", "off"], port=2090)
        self.assertEqual(resp["echo"], ["--aa", "off"])
        self.assertEqual(kit.seen[0]["op"], "reload")
        self.assertEqual(kit.seen[0]["port"], 2090)
        self.assertFalse(list(self.ctl.glob("response.*")))          # the answer is consumed
        self.assertFalse((self.ctl / ds.REQUEST).exists())

    def test_a_pending_request_is_not_overwritten(self):
        (self.ctl / ds.REQUEST).write_text("{}")
        with self.assertRaisesRegex(ks.SessionError, "another request"):
            ks.call(self.ctl, "ping")

    def test_only_one_of_two_simultaneous_clients_creates_the_request_and_a_timeout_withdraws_only_its_own(self):
        results = []
        barrier = threading.Barrier(8)

        def client(i):
            barrier.wait()
            try:
                ds.create_json(self.ctl / ds.REQUEST, {"id": f"{i:012x}", "op": "ping"})
                results.append(i)
            except FileExistsError:
                pass

        threads = [threading.Thread(target=client, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 1)
        self.assertEqual(ds.read_json(self.ctl / ds.REQUEST)["id"], f"{results[0]:012x}")
        self.assertEqual([p.name for p in self.ctl.iterdir()], [ds.REQUEST])        # no temp files left behind
        ks.withdraw(self.ctl / ds.REQUEST, "feedfeedfeed")                           # not ours: stays
        self.assertTrue((self.ctl / ds.REQUEST).exists())
        ks.withdraw(self.ctl / ds.REQUEST, f"{results[0]:012x}")
        self.assertFalse((self.ctl / ds.REQUEST).exists())

    def test_a_dead_container_is_reported_not_waited_for(self):
        with mock.patch.object(ks, "container", return_value=None):
            with self.assertRaises(ks.SessionError) as caught:
                ks.call(self.ctl, "ping")
        self.assertEqual(caught.exception.code, ks.EXIT_NO_SESSION)

    def test_no_answer_times_out_and_withdraws_the_request(self):
        with self.assertRaisesRegex(ks.SessionError, "no answer"):
            ks.call(self.ctl, "ping", timeout=0.4)
        self.assertFalse((self.ctl / ds.REQUEST).exists())

    def test_refusals_and_failures_map_to_exit_codes(self):
        self.assertEqual(ks.exit_for({"ok": True}), 0)
        self.assertEqual(ks.exit_for({"ok": False, "refused": True}), ks.EXIT_REFUSED)
        self.assertEqual(ks.exit_for({"ok": False, "refused": False}), ks.EXIT_FAILED)
        self.assertIn("refused: a capture is in flight",
                      ks.describe_response({"ok": False, "refused": True, "op": "reload", "error": "a capture is in flight"}))

    def test_overlay_snapshot_copies_modules_under_the_control_dir_and_rejects_strangers(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "pools.py").write_text("X = 1\n")
            out = ks.snapshot_overlay(self.ctl, d)
            self.assertEqual(list(out), ["pools"])
            self.assertTrue(Path(out["pools"]).read_text().startswith("X = 1"))
            self.assertTrue(out["pools"].startswith(str(self.ctl)))
            (Path(d) / "pools.py").unlink()
            (Path(d) / "nothing_here.py").write_text("\n")
            with self.assertRaisesRegex(ks.SessionError, "not a valdrada_omni module"):
                ks.snapshot_overlay(self.ctl, d)

    def test_run_finds_the_checks_core_port(self):
        self.assertEqual(ks.port_of(["python3", "check_pose_change.py", "--port", "2090", "--aa", "off"]), 2090)
        self.assertEqual(ks.port_of(["x", "--port=2081"]), 2081)
        self.assertIsNone(ks.port_of(["x", "--ports", "1"]))


class KitLock(unittest.TestCase):
    def test_the_lock_excludes_the_flock_binary_and_nested_runs_do_not_deadlock(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ks, "LOCK_PATH", str(Path(d) / "lock")), \
                mock.patch.dict(os.environ):
            os.environ.pop(ks.LOCKED_ENV, None)               # a shell inside `kit_session run` has it set
            holder = subprocess.Popen(["/usr/bin/flock", str(Path(d) / "lock"), "sleep", "30"], start_new_session=True)
            time.sleep(0.4)
            try:
                with self.assertRaisesRegex(ks.SessionError, "not free"):
                    with ks.KitLock(timeout=0.5):
                        pass
            finally:
                os.killpg(holder.pid, 9)
                holder.wait()
            with ks.KitLock(timeout=2):                                    # free again
                with mock.patch.dict(os.environ, {ks.LOCKED_ENV: "1"}):
                    with ks.KitLock(timeout=0.1):                          # nested: no second lock
                        pass


class KitLockFile(unittest.TestCase):
    def test_the_lock_file_is_opened_read_only_and_created_world_writable(self):
        old = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as d, mock.patch.object(ks, "LOCK_PATH", str(Path(d) / "lock")):
                fd = ks.open_lock_file()
                try:
                    self.assertEqual(os.stat(ks.LOCK_PATH).st_mode & 0o777, 0o666)          # not the umask's 0644
                    import fcntl
                    self.assertEqual(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE, os.O_RDONLY)
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)                           # read-only is enough for flock
                finally:
                    os.close(fd)
                os.chmod(ks.LOCK_PATH, 0o444)                                                # another user's file: still opens
                os.close(ks.open_lock_file())
        finally:
            os.umask(old)

    def test_a_check_under_the_flock_binary_fails_with_the_reason_instead_of_waiting_forever(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ks, "LOCK_PATH", str(Path(d) / "lock")), \
                mock.patch.dict(os.environ, {ks.LOCK_TIMEOUT_ENV: "0.6"}), mock.patch.object(ks, "_HELD", []):
            os.environ.pop(ks.LOCKED_ENV, None)
            holder = subprocess.Popen(["/usr/bin/flock", str(Path(d) / "lock"), "sleep", "30"], start_new_session=True)
            time.sleep(0.4)
            try:
                t0 = time.monotonic()
                with self.assertRaisesRegex(ks.SessionError, r"not free after 1 s.*VALDRADA_KIT_LOCKED=1.*kit_session.py run"):
                    ks.hold_lock_for_process()
                self.assertLess(time.monotonic() - t0, 5.0)
            finally:
                os.killpg(holder.pid, 9)
                holder.wait()

    def test_status_census_takes_the_lock(self):
        from argparse import Namespace
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ks, "LOCK_PATH", str(Path(d) / "lock")), \
                mock.patch.object(ks, "container", return_value={"status": "running", "ours": True, "ctl": d}), \
                mock.patch.object(ks, "read_status", return_value=None), mock.patch.dict(os.environ):
            os.environ.pop(ks.LOCKED_ENV, None)
            holder = subprocess.Popen(["/usr/bin/flock", str(Path(d) / "lock"), "sleep", "30"], start_new_session=True)
            time.sleep(0.4)
            try:
                with mock.patch.object(ks, "call", side_effect=AssertionError("sent without the lock")):
                    with self.assertRaisesRegex(ks.SessionError, "not free"):
                        ks.cmd_status(Namespace(ctl=d, census=True, deep=False, refs=False, json=True, lock_timeout=0.5), [])
            finally:
                os.killpg(holder.pid, 9)
                holder.wait()


FAKE_BUILD = '''

# ---- appended by the test: the Kit-free build (the real build_host needs omni.replicator and a GPU)
def configure_rtx(args):
    import carb.settings
    cs = carb.settings.get_settings()
    if os.environ.get("FLOW_DROP_KEY"):      # what apply_quality("high") does to a key that was unset before the stage opened
        cs.destroy_item(os.environ["FLOW_DROP_KEY"])
    return cs, None


def build_host(args, simulation_app, stage, cs, aa_op):
    from types import SimpleNamespace
    from pxr import Usd, UsdGeom
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for i in range(3):
            UsdGeom.Xform.Define(stage, f"/Sim/Vehicles/V{i}")
        for i in range(int(os.environ.get("FLOW_SIM_PRIMS", "0"))):          # the defect's signature: a leaked pool under /Sim
            UsdGeom.Xform.Define(stage, f"/Sim/Leak/L{i}")
    if os.environ.get("FLOW_FAIL"):
        raise RuntimeError("boom in build_host")
    cs.set("/rtx/post/tonemap/exposureTime", 0.5)
    cap = capture_mod.Capturer(log=_log)
    cap.attach_stage(stage)
    parts = SimpleNamespace(args=args, stage=stage, cs=cs, aa_op=aa_op, applier=None, night=None, pool=None, writer=None,
                            walkers=None, props=None, parked=None, capturer=cap, host=None, client=None)
    parts.host, parts.client = connect_core(args, parts)
    return parts


class _Queue:
    queue: list = []


class _FakeLink:
    connected = True

    def __init__(self):
        self._pending = set()
        self._inbox = _Queue()

    def start(self):
        return self


class _FakeClient:
    def __init__(self, args):
        self.args, self.link, self.stopped = args, _FakeLink(), False

    def stop(self):
        self.stopped = True
        return 0

    def format_stats(self):
        return "fake"


def connect_core(args, parts):
    return object(), _FakeClient(args)
'''


class FakeApp:
    updates = 0

    def update(self):
        FakeApp.updates += 1


@unittest.skipIf(Sdf is None, "usd-core is not installed")
class DevSessionFlow(unittest.TestCase):
    """DevSession end to end on a real (usd-core) stage with the real module sources, the Kit-free build above and a fake
    settings tree: reload, refusals, failure, attach, all through the control directory."""

    def setUp(self):
        import types
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        tmp = Path(self.tmp.name)
        self.ctl = tmp / "ctl"
        (self.ctl / ds.OVERLAY_DIR).mkdir(parents=True, mode=0o700)          # where kit_session snapshots overlays
        self.ctl.chmod(0o700)
        self.settings = FakeSettings({"/rtx/post/tonemap/op": 6, "/rtx/post/tonemap/exposureTime": 0.02,
                                      "/rtx/post/aa/op": 3, "/rtx-transient/post/aa/limitedOps": True,
                                      "/rtx/ambientOcclusion/maxSamples": 9, "/rtx/indirectDiffuse/maxBounces": 2})
        carb = types.ModuleType("carb")
        carb.settings = types.SimpleNamespace(get_settings=lambda: self.settings)
        patcher = mock.patch.dict(sys.modules, {"carb": carb, "carb.settings": carb.settings})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("capture", "labels", "protocol", "client", "link", "actors", "env", "night", "scene", "rigid", "trains",
                     "writers", "pools", "walker_pool", "walker_writers"):
            __import__(f"valdrada_omni.{name}")
        self.overlay = self.ctl / ds.OVERLAY_DIR / "kit_host.py"
        self.overlay.write_text((HERE.parents[1] / "valdrada_omni" / "kit_host.py").read_text() + FAKE_BUILD)
        self.failing = self.ctl / ds.OVERLAY_DIR / "kit_host_fail.py"
        self.failing.write_text(self.overlay.read_text())
        ds.exec_module(sys.modules[ds.ENTRY], self.overlay)
        self.addCleanup(lambda: ds.exec_module(sys.modules[ds.ENTRY], HERE.parents[1] / "valdrada_omni" / "kit_host.py"))
        kh = sys.modules[ds.ENTRY]
        self.args = kh.normalize_args(kh.parse_args(["--port", "2000", "--aa", "off"]))
        self.stage = Usd.Stage.CreateInMemory()
        UsdGeom.Xform.Define(self.stage, "/World")
        self.session = ds.DevSession(self.ctl, self.args, FakeApp(), log=lambda m: None)
        self.probe = {"median": 38.0, "mean": 41.0, "width": 8, "height": 8}   # what the Kit-free "raster frame" measures
        self.session._render_probe = lambda parts: dict(self.probe)         # the real one needs a render product and a GPU
        self.session.stage_opened(self.stage)
        parts = kh.build_host(self.args, FakeApp(), self.stage, self.settings, None)
        self.session.built(parts, 3.0)
        import gc
        gc.collect()                                         # layers and hosts of earlier tests' sessions must not be in the baseline
        self.session.poll()                                  # the baseline census, as the first loop iteration takes it
        self.session.baseline["threads"] += 1              # the thread that issues the requests lives during a census
        self.baseline = self.session.baseline
        patcher = mock.patch.object(ks, "container", return_value={"status": "running", "ours": True, "ctl": str(self.ctl)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.environ.pop, "FLOW_FAIL", None)
        self.addCleanup(os.environ.pop, "FLOW_DROP_KEY", None)
        self.addCleanup(os.environ.pop, "VALDRADA_FLOW_X", None)

    def drive(self, op, **fields):
        """One control request, served by the session from this (the 'Kit main loop') thread."""
        out = {}
        worker = threading.Thread(target=lambda: out.update(ks.call(self.ctl, op, timeout=60, **fields)), daemon=True)
        worker.start()
        swapped = []
        while worker.is_alive():
            got = self.session.poll()
            if got is not None:
                swapped.append(got)
            time.sleep(0.005)
        out["swapped"] = swapped
        return out

    def dirty(self):
        from pxr import Usd
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            UsdGeom.Xform.Define(self.stage, "/Sim/Vehicles/V9/Wheel")
            UsdGeom.Xform.Define(self.stage, "/Lights/Lamp_00")
        UsdGeom.Xform.Define(self.stage, "/Env")                           # the root layer: setup_look's CreatePrim
        self.settings.set("/rtx/fog/distance", 99.0)
        self.settings.set("/rtx/post/tonemap/exposureTime", 0.9)

    def census_now(self):
        return self.session.census()

    def test_a_reload_returns_the_stage_and_settings_to_the_cold_start_state_and_replaces_the_host(self):
        old_client = self.session.parts.client
        self.dirty()
        self.assertNotEqual(self.census_now()["prims"], self.baseline["prims"])
        resp = self.drive("reload", argv=["--aa", "off"], overlay={"kit_host": str(self.overlay)}, port=2111)
        self.assertTrue(resp["ok"], resp)
        self.assertEqual(resp["census_diff_vs_cold"], {})
        self.assertEqual(resp["census_after"]["prims"], self.baseline["prims"])
        self.assertEqual(resp["census_after"]["instances"].get("Capturer"), 1)
        self.assertTrue(old_client.stopped)
        self.assertEqual(len(resp["swapped"]), 1)
        self.assertEqual(resp["swapped"][0].client.args.port, 2111)
        self.assertNotIn("/rtx/fog/distance", self.settings.tree)          # created since the snapshot: destroyed
        self.assertEqual(self.settings.tree["/rtx/post/tonemap/exposureTime"], 0.5)   # the new build's own write
        self.assertFalse(self.stage.GetPrimAtPath("/Env"))
        for key in ("teardown_ms", "modules_ms", "build_ms", "reload_ms", "total_ms", "census_after_ms"):
            self.assertIn(key, resp["timings"])
        status = ds.read_json(self.ctl / ds.STATUS)
        self.assertEqual((status["state"], status["reloads"], status["last_error"]), ("ready", 1, None))

    def test_ten_reloads_in_a_row_leave_the_census_at_the_cold_start_numbers(self):
        resp = None
        for i in range(10):
            resp = None                                                     # the previous answer holds the previous host
            self.dirty()
            resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
            self.assertTrue(resp["ok"], (i, resp))
            self.assertEqual(resp["census_diff_vs_cold"], {}, i)
        self.assertEqual(self.census_now()["specs"], self.baseline["specs"])
        self.assertEqual(self.census_now()["instances"], self.baseline["instances"])

    def test_env_of_a_reload_is_set_and_undone_by_the_next_one(self):
        self.drive("reload", overlay={"kit_host": str(self.overlay)}, env={"VALDRADA_FLOW_X": "1"})
        self.assertEqual(os.environ.get("VALDRADA_FLOW_X"), "1")
        self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertNotIn("VALDRADA_FLOW_X", os.environ)

    def test_refused_requests_change_nothing(self):
        parts, client = self.session.parts, self.session.parts.client
        client.link._pending = {7}
        resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertFalse(resp["ok"])
        self.assertTrue(resp["refused"])
        self.assertIn("capture is in flight", resp["error"])
        client.link._pending = set()
        resp = self.drive("reload", argv=["--gpu", "1"], overlay={"kit_host": str(self.overlay)})
        self.assertIn("needs restart", resp["error"])
        bad = self.ctl / ds.OVERLAY_DIR / "pools.py"
        bad.write_text("def broken(:\n")
        resp = self.drive("reload", overlay={"pools": str(bad)})
        self.assertIn("does not compile", resp["error"])
        self.assertIs(self.session.parts, parts)
        self.assertFalse(client.stopped)
        self.assertEqual(ds.read_json(self.ctl / ds.STATUS)["state"], "ready")
        self.assertIn("refused", ds.read_json(self.ctl / ds.STATUS)["last_error"])

    def test_a_capture_waiting_in_the_queue_also_blocks_a_reload(self):
        from types import SimpleNamespace
        self.session.parts.client.link._inbox.queue = [SimpleNamespace(json={"event": "render.state"}),
                                                       SimpleNamespace(json={"event": "render.capture"})]
        resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertIn("1 queued", resp["error"])
        self.session.parts.client.link._inbox.queue = []

    def test_a_failed_build_leaves_a_clear_error_a_clean_stage_and_a_detached_renderer_until_the_next_reload(self):
        os.environ["FLOW_FAIL"] = "1"
        resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertFalse(resp["ok"])
        self.assertFalse(resp["refused"])
        self.assertIn("boom in build_host", resp["error"])
        self.assertEqual(resp["state"], "detached")
        status = ds.read_json(self.ctl / ds.STATUS)
        self.assertEqual(status["state"], "detached")
        self.assertIn("boom in build_host", status["last_error"])
        self.assertIsInstance(resp["swapped"][0].client, ds._NoClient)        # the loop pumps a stand-in, never a half host
        self.assertFalse(self.stage.GetPrimAtPath("/Sim/Vehicles/V0"))           # the half-built host's prims are gone
        resp = self.drive("attach", port=2300)
        self.assertIn("detached", resp["error"])
        del os.environ["FLOW_FAIL"]
        resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertTrue(resp["ok"], resp)
        self.assertEqual(resp["census_diff_vs_cold"], {})
        self.assertEqual(ds.read_json(self.ctl / ds.STATUS)["state"], "ready")
        self.assertIsNone(ds.read_json(self.ctl / ds.STATUS)["last_error"])

    def test_attach_repoints_the_client_without_touching_the_stage_and_ensure_reloads_when_flags_differ(self):
        prims = self.census_now()["prims"]
        resp = self.drive("attach", port=2222, host="127.0.0.9")
        self.assertTrue(resp["ok"], resp)
        self.assertEqual((resp["action"], resp["port"]), ("attach", 2222))
        self.assertEqual(self.session.parts.client.args.port, 2222)
        self.assertEqual(self.census_now()["prims"], prims)
        self.assertEqual(len(resp["swapped"]), 1)
        same = self.drive("attach", port=2223, ensure=True, argv=["--aa", "off"])
        self.assertEqual(same["action"], "attach")
        diff = self.drive("attach", port=2224, ensure=True, argv=["--aa", "off", "--amodal-cuboid"],
                          overlay={"kit_host": str(self.overlay)})
        self.assertTrue(diff["action"].startswith("reload (flags differ (amodal_cuboid"), diff["action"])
        self.assertEqual(self.session.parts.client.args.port, 2224)

    def test_a_request_with_a_bad_id_or_a_symlink_is_dropped_unanswered(self):
        for bad_id in ("../../etc/x", "ABCDEF123456", "abc", None, 7):
            (self.ctl / ds.REQUEST).write_text(json.dumps({"id": bad_id, "op": "ping"}))
            self.session.poll()
            self.assertFalse((self.ctl / ds.REQUEST).exists())
            self.assertFalse((self.ctl / ds.TAKEN).exists())
            self.assertEqual(sorted(p.name for p in self.ctl.glob("response.*")), [], bad_id)
        target = Path(self.tmp.name) / "elsewhere.json"
        target.write_text(json.dumps({"id": "0123456789ab", "op": "ping"}))
        (self.ctl / ds.REQUEST).symlink_to(target)
        self.session.poll()
        self.assertEqual(sorted(p.name for p in self.ctl.glob("response.*")), [])
        self.assertEqual(self.drive("ping")["ok"], True)                         # a good request is still served

    def test_the_controller_source_must_be_a_snapshot(self):
        outside = Path(self.tmp.name) / "dev_session.py"
        outside.write_text((HERE.parents[1] / "valdrada_omni" / "dev_session.py").read_text())
        resp = self.drive("controller", source=str(outside))
        self.assertTrue(resp["refused"])
        self.assertIn("not under", resp["error"])
        inside = self.ctl / ds.OVERLAY_DIR / "dev_session.py"
        inside.write_text(outside.read_text())
        resp = self.drive("controller", source=str(inside))
        self.assertTrue(resp["ok"], resp)
        self.addCleanup(lambda: ds.exec_module(sys.modules["valdrada_omni.dev_session"], HERE.parents[1] / "valdrada_omni" / "dev_session.py"))

    def test_an_environment_outside_the_allow_list_is_refused_and_nothing_changes(self):
        resp = self.drive("reload", overlay={"kit_host": str(self.overlay)}, env={"LD_PRELOAD": "/tmp/x.so"})
        self.assertTrue(resp["refused"])
        self.assertIn("LD_PRELOAD", resp["error"])
        self.assertNotIn("LD_PRELOAD", os.environ)
        self.assertEqual(self.session.reloads, 0)

    def test_the_controller_can_be_reloaded_in_place(self):
        before = type(self.session)
        resp = self.drive("controller")
        self.assertTrue(resp["ok"], resp)
        self.assertIsNot(type(self.session), before)
        self.assertEqual(self.drive("ping")["ok"], True)
        self.addCleanup(lambda: ds.exec_module(sys.modules["valdrada_omni.dev_session"], HERE.parents[1] / "valdrada_omni" / "dev_session.py"))

    # ---------------------------------------------------------------- the health guard
    def status(self):
        return ds.read_json(self.ctl / ds.STATUS)

    def test_the_cold_start_is_probed_and_a_healthy_session_is_ready(self):
        status = self.status()
        self.assertEqual(status["state"], "ready")
        health = status["health"]
        self.assertFalse(health["degraded"])
        self.assertEqual((health["after"], health["probe"]["median"], health["cold_median"]), ("cold", 38.0, 38.0))
        self.assertEqual(health["sim_prims"], self.baseline["prims"]["/Sim"])
        resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertEqual((resp["state"], resp["health"]["degraded"], resp["health"]["after"]), ("ready", False, "reload"))
        self.assertEqual(resp["health"]["probe"]["vs_cold"], 1.0)

    def test_a_black_probe_after_a_reload_degrades_the_session_until_a_healthy_reload(self):
        self.probe = {"median": 0.0, "mean": 0.4, "width": 8, "height": 8}
        resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertTrue(resp["ok"], resp)                                  # the reload worked; what it built renders black
        self.assertEqual(resp["state"], ds.DEGRADED)
        self.assertTrue(resp["health"]["degraded"])
        self.assertIn("black", resp["health"]["reason"])
        self.assertEqual(self.status()["state"], ds.DEGRADED)
        self.assertEqual(self.status()["last_reload"]["health"], resp["health"]["reason"])
        self.probe = {"median": 37.0, "mean": 40.0, "width": 8, "height": 8}
        attached = self.drive("attach", port=2301)                        # a good frame on attach does not clear a reload's finding
        self.assertEqual((attached["state"], attached["health"]["degraded"]), (ds.DEGRADED, True))
        self.assertIn("black", attached["health"]["reason"])
        resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertEqual((resp["state"], resp["health"]["degraded"], resp["health"]["reason"]), ("ready", False, None))
        self.assertEqual(self.status()["state"], "ready")

    def test_a_sim_census_that_grew_after_the_second_reload_trips_the_guard_although_the_frame_is_fine(self):
        first = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertFalse(first["health"]["degraded"])
        os.environ["FLOW_SIM_PRIMS"] = "400"
        self.addCleanup(os.environ.pop, "FLOW_SIM_PRIMS", None)
        second = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertEqual(second["state"], ds.DEGRADED)
        self.assertRegex(second["health"]["reason"], r"/Sim holds 40\d prims, the cold start's census has \d")
        self.assertEqual(second["health"]["sim_prims_cold"], self.baseline["prims"]["/Sim"])
        self.assertGreater(second["health"]["sim_prims"], 400)
        self.assertEqual(second["health"]["probe"]["median"], 38.0)

    def test_a_reload_puts_back_the_rtx_keys_the_quality_tier_deleted(self):
        """The root cause of the black raster after the second reload: apply_quality("high") deletes the AO / GI / reflection
        sample keys (unset before the stage opened) and the renderer reads the deleted keys as 0. A cold start has them."""
        key = "/rtx/ambientOcclusion/maxSamples"
        os.environ["FLOW_DROP_KEY"] = key
        for i in range(3):
            resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
            self.assertTrue(resp["ok"], resp)
            self.assertEqual(self.settings.tree.get(key), 9, i)
            self.assertEqual(self.settings.tree.get("/rtx/indirectDiffuse/maxBounces"), 2, i)
            self.assertEqual(resp["census_diff_vs_cold"], {}, i)             # rtx_settings equal to the cold start's: no key lost

    def test_a_probe_frame_that_cannot_be_rendered_degrades_instead_of_passing(self):
        def broken(parts):
            raise RuntimeError("annotators returned no pixels (rgb)")

        self.session._render_probe = broken
        resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertTrue(resp["ok"], resp)
        self.assertEqual(resp["state"], ds.DEGRADED)
        self.assertIn("probe frame failed: RuntimeError: annotators returned no pixels", resp["health"]["reason"])

    def test_attach_judges_the_probe_only_in_the_day_preset_and_the_census_without_the_pools_root(self):
        from types import SimpleNamespace
        from pxr import Usd
        self.probe = {"median": 0.0, "mean": 0.0, "width": 8, "height": 8}
        self.session.parts.applier = SimpleNamespace(preset="night", night=1.0)
        resp = self.drive("attach", port=2310)                              # a dark frame is what the night preset looks like
        self.assertEqual((resp["state"], resp["health"]["probe"]["judged"]), ("ready", False))
        self.session.parts.applier = SimpleNamespace(preset="day", night=0.0)
        resp = self.drive("attach", port=2311)
        self.assertEqual(resp["state"], ds.DEGRADED)
        self.assertIn("black", resp["health"]["reason"])
        self.probe = {"median": 38.0, "mean": 40.0, "width": 8, "height": 8}
        resp = self.drive("reload", overlay={"kit_host": str(self.overlay)})
        self.assertEqual(resp["state"], "ready")
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            for i in range(300):                                            # parked pool prims: attach does not count /Sim
                UsdGeom.Xform.Define(self.stage, f"/Sim/Vehicles/P{i}")
        self.assertEqual(self.drive("attach", port=2312)["state"], "ready")
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            for i in range(30):                                             # but lights that doubled are a finding
                UsdGeom.Xform.Define(self.stage, f"/Lights/Extra{i}")
        resp = self.drive("attach", port=2313)
        self.assertEqual(resp["state"], ds.DEGRADED)
        self.assertIn("/Lights holds", resp["health"]["reason"])


class HealthGuardRules(unittest.TestCase):
    """The pure judgement behind `degraded`: numbers in, reasons out."""

    def test_luma_median_is_the_integer_rec601_luma_of_the_frame(self):
        import numpy as np
        black = np.zeros((6, 8, 4), np.uint8)
        self.assertEqual(ds.luma_median(black), (0.0, 0.0))
        grey = np.full((6, 8, 4), 100, np.uint8)
        self.assertEqual(ds.luma_median(grey)[0], (54 * 100 + 183 * 100 + 19 * 100) // 256)
        mostly_black = black.copy()
        mostly_black[:2] = 255                                              # a bright strip: the median is still black
        self.assertEqual(ds.luma_median(mostly_black)[0], 0.0)

    def test_a_black_frame_is_a_problem_only_when_judged_and_an_error_always(self):
        self.assertEqual(ds.probe_problems({"median": 38.0, "judged": True}), [])
        self.assertEqual(len(ds.probe_problems({"median": 0.4, "judged": True})), 1)
        self.assertIn("black", ds.probe_problems({"median": 0.4, "judged": True})[0])
        self.assertEqual(ds.probe_problems({"median": 0.4, "judged": False}), [])
        self.assertEqual(ds.probe_problems({"median": ds.PROBE_BLACK_MEDIAN, "judged": True}), [])
        self.assertIn("failed", ds.probe_problems({"error": "boom", "judged": False})[0])
        self.assertTrue(ds.probe_problems(None))

    def test_the_census_tolerance_and_growth_only_for_flags_that_remove_prims(self):
        base = {"/Sim": 4, "/Lights": 77, "/Env": 1}
        roots = tuple(base)
        self.assertEqual(ds.census_problems(base, dict(base), roots), [])
        self.assertEqual(ds.census_problems(base, {"/Sim": 11, "/Lights": 83, "/Env": 1}, roots), [])    # inside max(8, 10 %)
        problems = ds.census_problems(base, {"/Sim": 30185, "/Lights": 77, "/Env": 1}, roots)
        self.assertEqual(len(problems), 1)
        self.assertIn("/Sim holds 30185 prims, the cold start's census has 4", problems[0])
        gone = {"/Sim": 4, "/Lights": 0, "/Env": 0}                                                       # lights gone
        self.assertEqual(len(ds.census_problems(base, gone, roots)), 1)
        self.assertEqual(ds.census_problems(base, gone, roots, growth_only=True), [])
        self.assertEqual(ds.census_problems(None, {"/Sim": 9}, ("/Sim",)), [])

    def test_the_refusal_names_the_reason_and_the_cold_restart(self):
        self.assertIsNone(ds.health_message(None))
        self.assertIsNone(ds.health_message({"degraded": False, "reason": None}))
        text = ds.health_message({"degraded": True, "reason": "the raster RGB probe frame is black"})
        self.assertIn("cold restart needed", text)
        self.assertIn("black", text)
        self.assertIn("--allow-degraded", text)


DEGRADED_RESP = {"ok": True, "op": "reload", "state": "degraded",
                 "health": {"degraded": True, "reason": "the raster RGB probe frame is black (median luma 0.0 < 2 in the day preset)",
                            "after": "reload", "probe": {"median": 0.0}}}
HEALTHY_RESP = {"ok": True, "op": "reload", "state": "ready", "health": {"degraded": False, "reason": None, "after": "reload"}}


class DegradedRefusal(unittest.TestCase):
    """`kit_session run/reload/attach` and the checks' kit_dev helper refuse a degraded session unless told not to."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ctl = Path(self.tmp.name)

    def args(self, **over):
        from argparse import Namespace
        base = dict(ctl=str(self.ctl), port=2090, reload=False, timeout=5.0, lock_timeout=1.0, renderer_arg=[], allow_degraded=False,
                    controller=False, ensure=False, json=False)
        base.update(over)
        return Namespace(**base)

    def run_cmd(self, resp, **over):
        """`kit_session.cmd_run` against a session answering `resp`; returns (exit code, Popen calls, printed text)."""
        import contextlib
        import io
        out = io.StringIO()
        popen = mock.MagicMock()
        popen.return_value.wait.return_value = 0
        with mock.patch.object(ks, "require_session"), mock.patch.object(ks, "KitLock"), \
                mock.patch.object(ks, "call", return_value=dict(resp)), mock.patch.object(ks, "request_fields", return_value={}), \
                mock.patch.object(ks.subprocess, "Popen", popen), contextlib.redirect_stdout(out):
            rc = ks.cmd_run(self.args(**over), ["python3", "check.py", "--port", "2090"])
        return rc, popen.call_args_list, out.getvalue()

    def test_run_refuses_a_degraded_session_and_starts_no_command(self):
        rc, popens, text = self.run_cmd(DEGRADED_RESP)
        self.assertEqual(rc, ks.EXIT_DEGRADED)
        self.assertNotEqual(rc, 0)
        self.assertEqual(popens, [])
        self.assertIn("cold restart needed", text)
        self.assertIn("probe frame is black", text)

    def test_run_with_allow_degraded_warns_and_hands_the_permission_to_the_checks_helper(self):
        rc, popens, text = self.run_cmd(DEGRADED_RESP, allow_degraded=True)
        self.assertEqual(rc, 0)
        self.assertEqual(len(popens), 1)
        self.assertEqual(popens[0].kwargs["env"][ks.ALLOW_DEGRADED_ENV], "1")
        self.assertIn("WARNING (--allow-degraded)", text)

    def test_run_on_a_healthy_session_gives_no_permission_to_the_checks(self):
        with mock.patch.dict(os.environ):
            os.environ.pop(ks.ALLOW_DEGRADED_ENV, None)
            rc, popens, _text = self.run_cmd(HEALTHY_RESP)
        self.assertEqual((rc, len(popens)), (0, 1))
        self.assertNotIn(ks.ALLOW_DEGRADED_ENV, popens[0].kwargs["env"])

    def test_reload_and_attach_exit_nonzero_on_a_degraded_session_unless_allowed(self):
        import contextlib
        import io
        for cmd, op in ((ks.cmd_reload, "reload"), (ks.cmd_attach, "attach")):
            for allow, want in ((False, ks.EXIT_DEGRADED), (True, 0)):
                with mock.patch.object(ks, "require_session"), mock.patch.object(ks, "KitLock"), \
                        mock.patch.object(ks, "call", return_value=dict(DEGRADED_RESP, op=op)), \
                        mock.patch.object(ks, "request_fields", return_value={}), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cmd(self.args(allow_degraded=allow), []), want, (op, allow))

    def test_the_checks_helper_refuses_a_degraded_session_unless_the_permission_is_in_the_environment(self):
        fake_ks = mock.MagicMock()
        fake_ks.NAME = "valdrada-kit-dev"
        fake_ks.ctl_dir.return_value = self.ctl
        fake_ks.scene_for_container.side_effect = lambda flags: list(flags)
        fake_ks.call.return_value = dict(DEGRADED_RESP, op="attach")
        fake_ks.describe_response.return_value = "attach: ok"
        with mock.patch.dict(os.environ, {kit_dev.ENV: "1"}), mock.patch.object(kit_dev, "kit_session", return_value=fake_ks), \
                mock.patch.object(kit_dev.subprocess, "Popen"):
            os.environ.pop(ks.ALLOW_DEGRADED_ENV, None)
            with self.assertRaisesRegex(RuntimeError, "DEGRADED.*cold restart needed"):
                kit_dev.start_renderer(port=2090)
            os.environ[ks.ALLOW_DEGRADED_ENV] = "1"
            kit_dev.start_renderer(port=2090)                                   # the owner's explicit decision


REPO_SPIKES = kit_dev.REPO / "out" / "spikes"


class StartCommand(unittest.TestCase):
    def test_start_runs_one_labelled_container_with_the_control_dir_and_waits_for_ready(self):
        from argparse import Namespace
        calls = []

        def fake_sh(cmd, timeout=60.0):
            calls.append(cmd)
            out = ""
            if cmd[:2] == ["docker", "ps"]:
                out = ""
            return subprocess.CompletedProcess(cmd, 0, out, "")

        containers = iter([None, {"status": "running", "ours": True, "ctl": "x"}, {"status": "running", "ours": True, "ctl": "x"}])
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ks, "sh", fake_sh), \
                mock.patch.object(ks, "container", lambda: next(containers)), \
                mock.patch.object(ks, "read_status", return_value={"state": "ready", "cold_start_s": 612.0}), \
                mock.patch.object(ks.shutil, "which", return_value="/usr/bin/docker"), \
                mock.patch.object(ks, "PARITY_CONTROL_DIR", Path(d) / "paractors"), \
                mock.patch.dict(os.environ, {ks.LOCKED_ENV: "1"}):
            ctl = Path(d) / "ctl"
            rc = ks.cmd_start(Namespace(ctl=str(ctl), port=2090, timeout=5.0, lock_timeout=1.0, restart=False, slot_timeout=0.0,
                                        user=True), ["--aa", "off"])
            self.assertEqual(ctl.stat().st_mode & 0o777, 0o700)
        self.assertEqual(rc, 0)
        run = next(c for c in calls if c[:3] == ["docker", "run", "-d"])
        self.assertEqual(run[run.index("--user") + 1], f"{os.getuid()}:{os.getgid()}")     # not root
        self.assertEqual(run[run.index("--entrypoint") + 1], ks.ENTRYPOINT_FILE)
        prep = next(c for c in calls if "--rm" in c and "sh" in c)             # the cache volume and out/spikes handed over,
        self.assertIn(f"chown -R {os.getuid()}:{os.getgid()} /opt/ov /spikes", prep[-1])    # stale root-owned carb-* shm removed
        self.assertIn("-name 'carb-*'", prep[-1])
        self.assertEqual(prep[prep.index("--user") + 1], "0")
        self.assertIn("valdrada-kit-dev", run)
        self.assertIn("valdrada.kit-dev=1", run)
        self.assertIn(f"{ctl}:{ctl}:rw", run)
        tail = run[run.index("/opt/isaac/bin/python"):]
        self.assertEqual(tail[1].rsplit("/", 1)[-1], "kit_host.py")
        self.assertEqual(tail[2:], ["--host", "127.0.0.1", "--port", "2090", "--dev-session", str(ctl), "--aa", "off"])
        self.assertTrue(any(c[:2] == ["docker", "ps"] and "ancestor=valdrada-omniverse:4.5.0" in c for c in calls))

    def test_start_refuses_while_another_kit_container_runs_and_starts_nothing(self):
        from argparse import Namespace
        calls = []

        def fake_sh(cmd, timeout=60.0):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "kitgate\n" if cmd[:2] == ["docker", "ps"] else "", "")

        with tempfile.TemporaryDirectory() as d, mock.patch.object(ks, "sh", fake_sh), mock.patch.object(ks, "container", return_value=None), \
                mock.patch.object(ks.shutil, "which", return_value="/usr/bin/docker"), mock.patch.dict(os.environ, {ks.LOCKED_ENV: "1"}):
            with self.assertRaisesRegex(ks.SessionError, "another Kit container still runs.*kitgate"):
                ks.cmd_start(Namespace(ctl=str(Path(d) / "ctl"), port=2090, timeout=5.0, lock_timeout=1.0, restart=False, slot_timeout=0.0,
                                       user=False), [])
        self.assertFalse(any(c[:3] == ["docker", "run", "-d"] for c in calls))


class ControlDirSafety(unittest.TestCase):
    def test_start_makes_the_control_dir_700_tightens_our_own_loose_one_and_refuses_symlinks_and_strangers(self):
        with tempfile.TemporaryDirectory() as d:
            new = Path(d) / "new"
            ks.prepare_ctl(new)
            self.assertEqual(new.stat().st_mode & 0o777, 0o700)
            loose = Path(d) / "loose"
            loose.mkdir()
            loose.chmod(0o777)
            ks.prepare_ctl(loose)                                    # ours, only too open: repaired
            self.assertEqual(loose.stat().st_mode & 0o777, 0o700)
            link = Path(d) / "link"
            link.symlink_to(new)
            with self.assertRaisesRegex(ks.SessionError, "symlink"):
                ks.prepare_ctl(link)
            with mock.patch.object(ks.os, "getuid", return_value=os.getuid() + 1):
                with self.assertRaisesRegex(ks.SessionError, "not owned by you"):
                    ks.prepare_ctl(new)

    def test_requests_are_refused_for_a_control_dir_others_can_reach_or_that_is_not_ours(self):
        with tempfile.TemporaryDirectory() as d:
            ctl = Path(d) / "ctl"
            ctl.mkdir(mode=0o700)
            with mock.patch.object(ks, "container", return_value={"status": "running", "ours": True, "ctl": str(ctl)}):
                for mode in (0o777, 0o770, 0o707, 0o755):
                    ctl.chmod(mode)
                    with self.assertRaisesRegex(ks.SessionError, "accessible to group/other"):
                        ks.call(ctl, "ping", timeout=0.2)
                    self.assertFalse((ctl / ds.REQUEST).exists())
                ctl.chmod(0o700)
                link = Path(d) / "link"
                link.symlink_to(ctl)
                with mock.patch.object(ks, "container", return_value={"status": "running", "ours": True, "ctl": str(link)}):
                    with self.assertRaisesRegex(ks.SessionError, "symlink"):
                        ks.call(link, "ping", timeout=0.2)
                with mock.patch.object(ks.os, "getuid", return_value=os.getuid() + 1):
                    with self.assertRaisesRegex(ks.SessionError, "owned by uid"):
                        ks.call(ctl, "ping", timeout=0.2)

    def test_the_kit_side_refuses_to_start_on_a_directory_others_can_write(self):
        with tempfile.TemporaryDirectory() as d:
            ctl = Path(d) / "ctl"
            ctl.mkdir()
            ctl.chmod(0o777)
            with self.assertRaisesRegex(ds.UnsafeControlDir, "group/other"):
                ds.check_ctl_dir(ctl)
            ctl.chmod(0o700)
            ds.check_ctl_dir(ctl, os.getuid())
            with self.assertRaisesRegex(ds.UnsafeControlDir, "owned by"):
                ds.check_ctl_dir(ctl, os.getuid() + 1)

    def test_the_environment_flag_of_the_cli_takes_only_valdrada_keys(self):
        self.assertEqual(ks._env_pairs(["VALDRADA_PARITY_X=1"]), {"VALDRADA_PARITY_X": "1"})
        for bad in ("LD_PRELOAD=/tmp/x.so", "PYTHONPATH=/tmp", "valdrada_x=1"):
            with self.assertRaisesRegex(ks.SessionError, "only VALDRADA_"):
                ks._env_pairs([bad])


class CheckHelper(unittest.TestCase):
    """kit_dev.install: the checks' container helpers become requests to the session; off by default."""

    def check_namespace(self, style: str = "m1"):
        calls = []

        def m1(name, port, log_path, scene=None, renderer_args=None, env=None):
            calls.append("container")

        def m3(name, port, log_path, scene, renderer_args, report_dir, overlay=None):
            calls.append("container")

        def parity(name, port, log_path, env, renderer_args):
            calls.append("container")

        ns = {"_wait_kit_slot": lambda *a, **k: calls.append("wait"), "_container_status": lambda n: "absent",
              "_container_log_tail": lambda n, lines=1: "own", "calls": calls}
        if style == "parity":
            ns["start_renderer"] = parity
        else:
            ns["_start_renderer"] = {"m1": m1, "m3": m3}[style]
        return ns

    def test_without_the_variable_install_changes_nothing(self):
        ns = self.check_namespace()
        before = dict(ns)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(kit_dev.ENV, None)
            kit_dev.install(ns)
        self.assertEqual(ns, before)

    def test_with_the_variable_each_style_of_start_function_becomes_one_attach_request(self):
        seen = []
        fake_ks = mock.MagicMock()
        fake_ks.NAME = "valdrada-kit-dev"
        fake_ks.ctl_dir.return_value = Path(tempfile.mkdtemp())
        fake_ks.scene_for_container.side_effect = lambda flags: list(flags)
        fake_ks.call.side_effect = lambda ctl, op, **fields: seen.append((op, fields)) or {"ok": True, "op": op}
        fake_ks.describe_response.return_value = "ok"
        fake_ks.snapshot_overlay.return_value = {}
        spikes = REPO_SPIKES
        with mock.patch.dict(os.environ, {kit_dev.ENV: "1"}), mock.patch.object(kit_dev, "kit_session", return_value=fake_ks), \
                mock.patch.object(kit_dev.subprocess, "Popen"), tempfile.TemporaryDirectory() as d:
            log = Path(d) / "renderer.log"
            m1, m3, parity = (self.check_namespace(s) for s in ("m1", "m3", "parity"))
            for ns in (m1, m3):
                kit_dev.install(ns)
            kit_dev.install(parity, host_module="valdrada_omni.kit_parity_host")
            m1["_start_renderer"]("pc1", 2090, log, None, renderer_args=["--aa", "off", "--no-cull-union"])
            parity["start_renderer"]("paractors", 2091, log, {"VALDRADA_PARITY_NO_GLASS": "taxi"}, ["--amodal-cuboid"])
            m3["_start_renderer"]("p3", 2092, log, "/s.usda", ["--quality", "low"], spikes / "m3")
            for ns in (m1, m3, parity):
                self.assertEqual(ns["calls"], [])                              # no container was started, nothing waited for
                self.assertIsNone(ns["_wait_kit_slot"]("x"))
        self.assertEqual([op for op, _f in seen], ["attach", "attach", "attach"])
        (_, f1), (_, f2), (_, f3) = seen
        self.assertTrue(f1["ensure"])
        self.assertEqual((f1["argv"], f1["port"], f1["host_module"]), (["--aa", "off", "--no-cull-union"], 2090, None))
        self.assertEqual(f2["env"], {"VALDRADA_PARITY_NO_GLASS": "taxi"})
        self.assertEqual((f2["host_module"], f2["argv"]), ("valdrada_omni.kit_parity_host", ["--amodal-cuboid"]))
        self.assertEqual(f3["argv"][:2], ["--scene", "/s.usda"])
        self.assertEqual(f3["argv"][2], "--env-report")
        self.assertTrue(f3["argv"][3].endswith("/out/spikes/m3/env_report.json"), f3["argv"])
        self.assertEqual(f3["argv"][4:], ["--quality", "low"])

    def test_install_twice_is_idempotent(self):
        fake_ks = mock.MagicMock()
        fake_ks.NAME = "valdrada-kit-dev"
        fake_ks.ctl_dir.return_value = Path(tempfile.mkdtemp())
        fake_ks.scene_for_container.side_effect = lambda flags: list(flags)
        fake_ks.call.return_value = {"ok": True}
        fake_ks.describe_response.return_value = "ok"
        ns = self.check_namespace("m1")
        with mock.patch.dict(os.environ, {kit_dev.ENV: "1"}), mock.patch.object(kit_dev, "kit_session", return_value=fake_ks), \
                mock.patch.object(kit_dev.subprocess, "Popen"), tempfile.TemporaryDirectory() as d:
            kit_dev.install(ns)
            first = ns["_start_renderer"]
            kit_dev.install(ns)                              # a check that installs itself, run through a wrapper that does too
            self.assertIs(ns["_start_renderer"], first)
            ns["_start_renderer"]("pc1", 2090, Path(d) / "r.log", None, renderer_args=["--aa", "off"])
        self.assertEqual(fake_ks.call.call_args.kwargs["argv"], ["--aa", "off"])

    def test_a_refused_session_stops_the_check_with_the_reason(self):
        fake_ks = mock.MagicMock()
        fake_ks.NAME = "valdrada-kit-dev"
        fake_ks.ctl_dir.return_value = Path(tempfile.mkdtemp())
        fake_ks.scene_for_container.side_effect = lambda flags: list(flags)
        fake_ks.call.return_value = {"ok": False, "refused": True, "error": "needs restart: --gpu"}
        fake_ks.describe_response.return_value = "refused"
        with mock.patch.dict(os.environ, {kit_dev.ENV: "1"}), mock.patch.object(kit_dev, "kit_session", return_value=fake_ks):
            with self.assertRaisesRegex(RuntimeError, "needs restart"):
                kit_dev.start_renderer(port=2090)


if __name__ == "__main__":
    unittest.main()
