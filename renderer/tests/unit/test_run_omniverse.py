#!/usr/bin/env python3
"""Host tests for run_omniverse.py: no Docker, no Kit, no GPU, no real core. `docker` is a shim on PATH that records
their argv; /proc, the semaphore, the repository and the state directory are temporary stand-ins.

    python3 renderer/tests/unit/test_run_omniverse.py -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))      # renderer: run_omniverse
import run_omniverse as ro  # noqa: E402

REAL_STATE_DIR = ro.STATE_DIR       # before any test patches it
PORT = 2396

DOCKER_SHIM = """#!{py}
import json, os, sys, time
d = os.environ["SHIM_DIR"]
argv = sys.argv[1:]
with open(d + "/calls.jsonl", "a") as f:
    f.write(json.dumps(argv) + "\\n")
spec = json.load(open(d + "/spec.json"))
if argv[0] == "logs" and "-f" in argv:
    with open(d + "/follower.pid", "w") as f:
        f.write(str(os.getpid()))
    sys.stdout.write(spec.get("follow_out", "")); sys.stdout.flush()
    time.sleep(120)
    sys.exit(0)
key = {{"image": "image_inspect"}}.get(argv[0], argv[0])
if argv[0] == "logs" and "--until" in argv:
    key = "logs_until"
r = spec.get(key, {{}})
sys.stdout.write(r.get("out", "")); sys.stderr.write(r.get("err", ""))
sys.exit(r.get("rc", 0))
"""


def ns(**kw) -> Namespace:
    base = dict(port=None, scene=None, no_actors=False, attach=False, seed=1, timeout=30.0, force=True, clean_shm=False, kit_args=[],
                stream=False, start_lat=None, start_lon=None)
    base.update(kw)
    return Namespace(**base)


def attached(port: int = PORT) -> dict:
    return {"ready": True, "uptime": 1, "renderers": [{"renderer": "omniverse", "version": "4.5", "outputs": ["rgb"], "max_size": [64, 64], "tier": 1}]}


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="test_run_omniverse-")).resolve()
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.tmp)])
        self.shim = self.tmp / "shim"
        self.shim.mkdir()
        self.repo = self.tmp / "repo"
        (self.repo / "out/usd").mkdir(parents=True)
        (self.repo / "core").mkdir()
        (self.repo / "core/serve.py").write_text("")
        self.spec: dict = {"inspect": {"rc": 1}}
        for name, body in (("docker", DOCKER_SHIM),):
            f = self.shim / name
            f.write_text(body.format(py=sys.executable))
            f.chmod(f.stat().st_mode | stat.S_IXUSR)
        self.write_spec()
        env = {"PATH": f"{self.shim}:{os.environ['PATH']}", "SHIM_DIR": str(self.shim)}
        for ctx in (mock.patch.dict(os.environ, env),
                    mock.patch.object(ro, "REPO", self.repo),
                    mock.patch.object(ro, "STATE_DIR", self.tmp / "state"),
                    mock.patch.object(ro, "STALE_SHM", self.tmp / "sem.carbonite-sharedmemory")):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.procs: list[subprocess.Popen] = []
        self.addCleanup(self.reap)

    def reap(self) -> None:
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()

    def write_spec(self, **kw) -> None:
        self.spec.update(kw)
        (self.shim / "spec.json").write_text(json.dumps(self.spec))

    def container(self, status: str = "running", ours: bool = True, port: int | None = PORT) -> None:
        self.write_spec(inspect={"rc": 0, "out": f"{status}|{'1' if ours else ''}|{port if port else ''}\n"})

    def calls(self) -> list[list[str]]:
        f = self.shim / "calls.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def verbs(self) -> list[str]:
        return [c[0] for c in self.calls()]

    def core_process(self, port: int) -> subprocess.Popen:
        """A process whose command line is `... serve.py --port N`, standing in for a core."""
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "/x/core/serve.py", "--port", str(port)])
        self.procs.append(p)
        self.await_cmdline(p.pid)
        return p

    @staticmethod
    def await_cmdline(pid: int) -> None:
        """Popen can return while the child is still mid-exec and /proc/PID/cmdline is empty."""
        for _ in range(200):
            if b"serve.py" in Path(f"/proc/{pid}/cmdline").read_bytes():
                return
            time.sleep(0.01)
        raise AssertionError(f"pid {pid} never showed a serve.py command line")

    def adopt(self, pid: int) -> None:
        """Make reap() kill and collect a process started by start_core."""
        class Handle:
            def poll(self_inner):
                return None

            def kill(self_inner):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)

            def wait(self_inner):
                with contextlib.suppress(ChildProcessError):
                    os.waitpid(pid, 0)
        self.procs.append(Handle())
        self.await_cmdline(pid)

    def run_out(self, fn, *a, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = fn(*a, **kw)
        return rc, out.getvalue()


class PortAndContainer(Base):
    """Finding 1: the container's port is recorded; a different --port is refused; the log is followed from this run on."""

    def test_run_command_labels_the_container_with_its_port(self):
        cmd = ro.docker_run_cmd(ns(port=PORT), self.repo / "out/usd/scene.usda")
        self.assertIn(f"{ro.LABEL}=1", cmd)
        self.assertIn(f"{ro.LABEL_PORT}={PORT}", cmd)
        self.assertEqual(cmd[cmd.index("--port") + 1], str(PORT))     # the Kit side attaches to the same port

    def test_container_info_reads_label_and_port(self):
        self.container("running", True, PORT)
        self.assertEqual(ro.container_info(), {"status": "running", "ours": True, "port": PORT, "stream": False})
        self.container("exited", False, None)
        self.assertEqual(ro.container_info(), {"status": "exited", "ours": False, "port": None, "stream": False})
        self.write_spec(inspect={"rc": 1})
        self.assertIsNone(ro.container_info())

    def test_other_port_refused_while_container_runs(self):
        self.container("running", True, PORT)
        with mock.patch.object(ro, "core_status", return_value=attached()), \
                mock.patch.object(ro, "start_core", side_effect=AssertionError("a second core must not start")):
            with self.assertRaises(ro.Refuse) as cm:
                ro.cmd_start(ns(port=PORT + 1))
        msg = str(cm.exception)
        self.assertIn("--stop", msg)
        self.assertIn(str(PORT), msg)
        self.assertEqual(self.verbs().count("run"), 0)
        self.assertEqual(self.verbs().count("rm"), 0)
        self.assertFalse((self.tmp / "state/state.json").exists())    # nothing was recorded over the running core's entry

    def test_rerun_without_port_uses_the_containers_port(self):
        self.container("running", True, PORT)
        with mock.patch.object(ro, "core_status", return_value=attached()) as cs:
            rc, out = self.run_out(ro.cmd_start, ns())
        self.assertEqual(rc, 0)
        cs.assert_called_with(PORT)
        self.assertIn(f'"127.0.0.1", {PORT}', out)
        self.assertIn("already running", out)

    def test_same_port_while_running_is_fine(self):
        self.container("running", True, PORT)
        with mock.patch.object(ro, "core_status", return_value=attached()):
            rc, _ = self.run_out(ro.cmd_start, ns(port=PORT))
        self.assertEqual(rc, 0)

    def test_foreign_container_with_our_name_is_not_adopted(self):
        self.container("running", False, None)
        with self.assertRaises(ro.Refuse) as cm:
            ro.cmd_start(ns(port=PORT))
        self.assertIn(ro.LABEL, str(cm.exception))
        self.assertEqual(self.verbs().count("run"), 0)

    def test_status_reports_the_containers_port_without_flags(self):
        self.container("running", True, PORT)
        with mock.patch.object(ro, "core_status", return_value=attached()), mock.patch.object(ro, "other_kit_processes", return_value=[]):
            rc, out = self.run_out(ro.cmd_status, ns())
        self.assertEqual(rc, 0)
        self.assertIn(f"port      : {PORT}", out)
        self.assertIn(f"Kit attaches to port {PORT}", out)

    def test_logs_are_followed_from_this_run_only(self):
        # an earlier run's `renderer: ready` is in the container log; the follower must not replay it with new clock times
        self.container("running", True, PORT)
        old = ["[m0] stage    : opened", "[m0] renderer : ready, attaching to 127.0.0.1:2396"]
        self.write_spec(logs_until={"rc": 0, "out": "\n".join(old) + "\n"})
        t0 = time.time()
        with mock.patch.object(ro, "core_status", return_value=attached()):
            rc, out = self.run_out(ro.wait_for_renderer, ns(port=PORT), t0)
        self.assertTrue(rc)
        follow = next(c for c in self.calls() if c[:2] == ["logs", "-f"])
        self.assertEqual(follow[follow.index("--since") + 1], f"{t0:.3f}")
        until = next(c for c in self.calls() if "--until" in c)
        self.assertEqual(until[until.index("--until") + 1], f"{t0:.3f}")
        self.assertIn("already under way before this run", out)
        self.assertNotRegex(out, r"\[\d+:\d\d\]")                  # old lines are not re-announced as progress with a new clock

    def test_state_is_kept_per_port(self):
        with mock.patch.object(ro, "core_status", return_value={"ready": True, "renderers": [], "uptime": 1}):
            for port in (PORT, PORT + 1):
                state = ro.load_state()
                self.run_out(ro.start_core, ns(port=port), state)
                self.adopt(state["cores"][str(port)]["core_pid"])
        state = ro.load_state()
        self.assertEqual(set(state["cores"]), {str(PORT), str(PORT + 1)})
        for port in (PORT, PORT + 1):
            self.assertTrue(ro.pid_is_core(state["cores"][str(port)]["core_pid"], port))


class SharedMemory(Base):
    """Finding 8: the semaphore is deleted only when provably unheld, else only with --clean-shm; a seen holder always refuses."""

    def proc_root(self, *, holder: bool = False, unreadable: bool = False) -> Path:
        root = self.tmp / "proc"
        (root / "100").mkdir(parents=True)
        (root / "100/maps").write_text("55d0 r-xp /usr/bin/bash\n")
        (root / "self").mkdir()                                     # non-numeric entries are ignored
        if holder:
            (root / "200").mkdir()
            (root / "200/maps").write_text(f"7f00 rw-s 00000000 00:19 12 {ro.STALE_SHM}\n")
        if unreadable:
            (root / "300/maps").mkdir(parents=True)                 # reading it raises OSError, as another user's maps do
        ro.STALE_SHM.write_text("")
        return root

    def test_holder_seen_refuses_and_keeps_file(self):
        root = self.proc_root(holder=True)
        with self.assertRaises(ro.Refuse) as cm:
            ro.clean_stale_shm(False, root)
        self.assertIn("200", str(cm.exception))
        self.assertTrue(ro.STALE_SHM.exists())

    def test_holder_seen_refuses_even_with_clean_shm(self):
        root = self.proc_root(holder=True, unreadable=True)
        with self.assertRaises(ro.Refuse):
            ro.clean_stale_shm(True, root)
        self.assertTrue(ro.STALE_SHM.exists())

    def test_every_process_readable_and_none_holds_it_removes_it(self):
        root = self.proc_root()
        self.run_out(ro.clean_stale_shm, False, root)
        self.assertFalse(ro.STALE_SHM.exists())
        self.assertNotIn("run", self.verbs())

    def test_unprovable_refuses_and_names_clean_shm(self):
        root = self.proc_root(unreadable=True)
        self.write_spec(run={"rc": 125, "err": "docker: cannot run"})       # the root scan could not run
        with self.assertRaises(ro.Refuse) as cm:
            ro.clean_stale_shm(False, root)
        self.assertIn("--clean-shm", str(cm.exception))
        self.assertTrue(ro.STALE_SHM.exists())

    def test_incomplete_root_scan_is_not_proof(self):
        root = self.proc_root(unreadable=True)
        self.write_spec(run={"rc": 0, "out": "UNREADABLE 77\nSCAN-OK\n"})
        with self.assertRaises(ro.Refuse):
            ro.clean_stale_shm(False, root)
        self.assertTrue(ro.STALE_SHM.exists())

    def test_root_scan_finding_a_holder_refuses(self):
        root = self.proc_root(unreadable=True)
        self.write_spec(run={"rc": 0, "out": "HELD 4242\nSCAN-OK\n"})
        with self.assertRaises(ro.Refuse) as cm:
            ro.clean_stale_shm(False, root)
        self.assertIn("4242", str(cm.exception))
        self.assertTrue(ro.STALE_SHM.exists())

    def test_complete_clean_root_scan_removes_it(self):
        root = self.proc_root(unreadable=True)
        self.write_spec(run={"rc": 0, "out": "SCAN-OK\n"})
        self.run_out(ro.clean_stale_shm, False, root)
        self.assertFalse(ro.STALE_SHM.exists())
        run = next(c for c in self.calls() if c[0] == "run")
        self.assertIn("--pid", run)
        self.assertEqual(run[run.index("--pid") + 1], "host")

    def test_clean_shm_flag_removes_what_cannot_be_proven(self):
        root = self.proc_root(unreadable=True)
        self.run_out(ro.clean_stale_shm, True, root)
        self.assertFalse(ro.STALE_SHM.exists())
        self.assertNotIn("run", self.verbs())                       # no scan: the user asserted it

    def test_preflight_gets_the_flag(self):
        (self.repo / "out/usd/scene.usda").write_text("")
        self.write_spec(image_inspect={"rc": 0})
        ro.STALE_SHM.write_text("")
        with mock.patch.object(ro, "other_kit_processes", return_value=[]), mock.patch.object(ro, "other_kit_containers", return_value=[]), \
                mock.patch.object(ro, "clean_stale_shm") as clean, mock.patch.object(ro.shutil, "which", return_value="/bin/x"):
            ro.preflight(ns(no_actors=True, clean_shm=True), False)
        clean.assert_called_once_with(True)


class Stop(Base):
    """Finding 9: --stop touches only the labelled container and a core whose command line is `serve.py --port N` from the state."""

    def test_pid_is_core_matches_script_and_port(self):
        p = self.core_process(PORT)
        self.assertTrue(ro.pid_is_core(p.pid, PORT))
        self.assertFalse(ro.pid_is_core(p.pid, PORT + 1))           # another core's port: not ours to signal
        other = subprocess.Popen(["sleep", "60"])
        self.procs.append(other)
        self.assertFalse(ro.pid_is_core(other.pid, PORT))           # a reused pid belonging to something else
        self.assertFalse(ro.pid_is_core(None, PORT))
        self.assertFalse(ro.pid_is_core(2 ** 22 + 12345, PORT))

    def test_pid_is_core_accepts_port_equals_form(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "serve.py", f"--port={PORT}"])
        self.procs.append(p)
        self.await_cmdline(p.pid)
        self.assertTrue(ro.pid_is_core(p.pid, PORT))

    def test_stop_leaves_unlabelled_container_alone(self):
        self.container("running", False, None)
        rc, out = self.run_out(ro.cmd_stop, ns())
        self.assertEqual(rc, 0)
        self.assertEqual({"stop", "rm"} & set(self.verbs()), set())
        self.assertIn("left alone", out)

    def test_stop_container_saves_log_before_removing_it(self):
        self.container("running", True, PORT)
        self.write_spec(logs={"rc": 0, "out": "Kit says goodbye\n"})
        rc, out = self.run_out(ro.cmd_stop, ns())
        self.assertEqual(rc, 0)
        verbs = self.verbs()
        self.assertLess(verbs.index("stop"), verbs.index("logs"))
        self.assertLess(verbs.index("logs"), verbs.index("rm"))
        logs = list((self.tmp / "state").glob("renderer-*.log"))
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].read_text(), "Kit says goodbye\n")

    def test_stop_kills_only_cores_recorded_with_matching_port(self):
        mine, other, reused = self.core_process(PORT), self.core_process(PORT + 1), subprocess.Popen(["sleep", "60"])
        self.procs.append(reused)
        ro.save_state({"cores": {str(PORT): {"core_pid": mine.pid}, str(PORT + 2): {"core_pid": reused.pid}}})
        # the entry for PORT+2 points at a live process that is not `serve.py --port PORT+2`; PORT+1 is not recorded at all
        rc, out = self.run_out(ro.cmd_stop, ns())
        self.assertEqual(rc, 0)
        self.assertIsNotNone(mine.wait(timeout=5))
        self.assertIsNone(other.poll())
        self.assertIsNone(reused.poll())
        self.assertIn("not signalling it", out)
        self.assertFalse((self.tmp / "state/state.json").exists())

    def test_stop_with_port_touches_only_that_port(self):
        a, b = self.core_process(PORT), self.core_process(PORT + 1)
        ro.save_state({"cores": {str(PORT): {"core_pid": a.pid}, str(PORT + 1): {"core_pid": b.pid}}})
        self.run_out(ro.cmd_stop, ns(port=PORT))
        a.wait(timeout=5)
        self.assertIsNone(b.poll())
        self.assertEqual(set(ro.load_state()["cores"]), {str(PORT + 1)})

    def test_stop_with_port_leaves_container_of_another_port(self):
        self.container("running", True, PORT)
        rc, out = self.run_out(ro.cmd_stop, ns(port=PORT + 1))
        self.assertEqual({"stop", "rm"} & set(self.verbs()), set())
        self.assertIn("left running", out)

    def test_attached_core_is_left_running(self):
        ro.save_state({"cores": {str(PORT): {"core_pid": None, "attached_only": True}}})
        rc, out = self.run_out(ro.cmd_stop, ns())
        self.assertIn("left running", out)

    def test_state_dir_is_per_user_and_private(self):
        self.assertIn(str(os.getuid()), REAL_STATE_DIR.name)
        self.assertEqual(REAL_STATE_DIR.parent, Path(tempfile.gettempdir()))
        ro.save_state({"cores": {}})
        self.assertEqual(stat.S_IMODE((self.tmp / "state").stat().st_mode), 0o700)
        (self.tmp / "state").chmod(0o755)
        ro.ensure_state_dir()
        self.assertEqual(stat.S_IMODE((self.tmp / "state").stat().st_mode), 0o700)

    def test_state_dir_of_another_user_is_refused(self):
        (self.tmp / "state").mkdir()
        with mock.patch.object(ro.os, "getuid", return_value=os.getuid() + 1):
            with self.assertRaises(ro.Refuse):
                ro.ensure_state_dir()

    def test_state_dir_symlink_is_refused(self):
        (self.tmp / "elsewhere").mkdir()
        (self.tmp / "state").symlink_to(self.tmp / "elsewhere")
        with self.assertRaises(ro.Refuse):
            ro.ensure_state_dir()


class StatusStopExclusive(Base):
    """Finding 10."""

    def test_status_and_stop_together_are_an_argparse_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            ro.main(["--status", "--stop"])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("not allowed with", err.getvalue())
        self.assertEqual(self.verbs(), [])                          # nothing ran, in particular no stop


class StatusOutput(Base):
    """Finding 11: a core log path only for a core this script started; exit codes 0 attached / 1 not."""

    def status(self, st, **kw):
        with mock.patch.object(ro, "core_status", return_value=st), mock.patch.object(ro, "other_kit_processes", return_value=[]), \
                mock.patch.object(ro, "gpu_table", return_value=None):
            return self.run_out(ro.cmd_status, ns(**kw))

    def test_foreign_core_has_no_log_line(self):
        rc, out = self.status(attached(), port=PORT)
        self.assertEqual(rc, 0)
        self.assertNotIn("log ", out)
        self.assertNotIn("core-", out)
        self.assertIn("not started by this script", out)
        self.assertIn("ATTACHED, exit 0", out)

    def test_own_core_shows_its_log(self):
        p = self.core_process(PORT)
        ro.save_state({"cores": {str(PORT): {"core_pid": p.pid, "core_log": "/state/core-2396-x.log"}}})
        rc, out = self.status({"ready": True, "renderers": [], "uptime": 1}, port=PORT)
        self.assertEqual(rc, 1)
        self.assertIn(f"started by this script, pid {p.pid}; log /state/core-2396-x.log", out)
        self.assertIn("NOT ATTACHED, exit 1", out)

    def test_pid_of_a_core_on_another_port_is_not_ours(self):
        p = self.core_process(PORT + 1)
        ro.save_state({"cores": {str(PORT): {"core_pid": p.pid, "core_log": "/state/x.log"}}})
        _, out = self.status(attached(), port=PORT)
        self.assertNotIn("x.log", out)

    def test_nothing_running(self):
        rc, out = self.status(None, port=PORT)
        self.assertEqual(rc, 1)
        self.assertIn("not running", out)
        self.assertIn("does not exist", out)

    def test_unlabelled_container_is_reported_as_not_ours(self):
        self.container("running", False, None)
        _, out = self.status(None, port=PORT)
        self.assertIn("not started by this script", out)

    def test_exit_codes_are_documented(self):
        for needle in ("Exit codes", "--status: 0", "--stop: 0", "143 SIGTERM"):
            self.assertIn(needle, ro.__doc__)


class SceneInsideRepo(Base):
    """Finding 12."""

    def setUp(self):
        super().setUp()
        (self.repo / "stages").mkdir()
        (self.repo / "stages/a.usda").write_text("")
        (self.tmp / "outside.usda").write_text("")

    def test_default_and_relative_scene(self):
        self.assertEqual(ro.resolve_scene(ns()), self.repo / "out/usd/scene.usda")
        self.assertEqual(ro.resolve_scene(ns(scene="stages/a.usda")), self.repo / "stages/a.usda")

    def test_absolute_inside_repo_is_fine(self):
        self.assertEqual(ro.resolve_scene(ns(scene=str(self.repo / "stages/a.usda"))), self.repo / "stages/a.usda")

    def test_absolute_outside_repo_is_refused(self):
        with self.assertRaises(ro.Refuse) as cm:
            ro.resolve_scene(ns(scene=str(self.tmp / "outside.usda")))
        self.assertIn("outside the repository", str(cm.exception))

    def test_dotdot_escape_is_refused(self):
        with self.assertRaises(ro.Refuse):
            ro.resolve_scene(ns(scene="../outside.usda"))

    def test_symlink_out_of_repo_is_refused(self):
        (self.repo / "stages/link.usda").symlink_to(self.tmp / "outside.usda")
        with self.assertRaises(ro.Refuse):
            ro.resolve_scene(ns(scene="stages/link.usda"))

    def test_start_refuses_before_touching_docker(self):
        with self.assertRaises(ro.Refuse):
            ro.cmd_start(ns(port=PORT, scene="/etc/hostname"))
        self.assertEqual(self.verbs(), [])

    def test_preflight_refuses_a_missing_scene_inside_repo(self):
        self.write_spec(image_inspect={"rc": 0})
        with mock.patch.object(ro.shutil, "which", return_value="/bin/x"), self.assertRaises(ro.Refuse) as cm:
            ro.preflight(ns(scene="stages/none.usda", no_actors=True), False)
        self.assertIn("stages/none.usda", str(cm.exception))

    def test_container_gets_the_repo_relative_path(self):
        cmd = ro.docker_run_cmd(ns(port=PORT, scene=str(self.repo / "stages/a.usda")), self.repo / "stages/a.usda")
        self.assertEqual(cmd[cmd.index("--scene") + 1], "/workspace/valdrada/stages/a.usda")      # not /workspace/valdrada//abs


class LogsKept(Base):
    """Finding 13: logs get timestamped names and are saved before a container is removed."""

    def test_core_logs_do_not_overwrite_each_other(self):
        with mock.patch.object(ro, "core_status", return_value={"ready": True, "renderers": [], "uptime": 1}), \
                mock.patch.object(ro, "stamp", return_value="20260101-000000"):
            for _ in range(2):
                state = ro.load_state()
                self.run_out(ro.start_core, ns(port=PORT), state)
                self.adopt(state["cores"][str(PORT)]["core_pid"])
        logs = sorted(p.name for p in (self.tmp / "state").glob("core-*.log"))
        self.assertEqual(logs, [f"core-{PORT}-20260101-000000-1.log", f"core-{PORT}-20260101-000000.log"])

    def test_renderer_logs_do_not_overwrite_each_other(self):
        self.write_spec(logs={"rc": 0, "out": "first\n"})
        a = ro.save_container_log()
        self.write_spec(logs={"rc": 0, "out": "second\n"})
        with mock.patch.object(ro, "stamp", return_value=a.stem.split("-", 1)[1]):
            b = ro.save_container_log()
        self.assertNotEqual(a, b)
        self.assertEqual((a.read_text(), b.read_text()), ("first\n", "second\n"))

    def test_exited_container_log_is_saved_before_it_is_removed(self):
        self.container("exited", True, PORT)
        self.write_spec(logs={"rc": 0, "out": "it crashed here\n"})
        self.run_out(ro.start_container, ns(port=PORT), self.repo / "out/usd/scene.usda", ro.container_info())
        verbs = self.verbs()
        self.assertLess(verbs.index("logs"), verbs.index("rm"))
        self.assertLess(verbs.index("rm"), verbs.index("run"))
        self.assertEqual([p.read_text() for p in (self.tmp / "state").glob("renderer-*.log")], ["it crashed here\n"])

    def test_unreadable_log_keeps_the_container(self):
        self.container("exited", True, PORT)
        self.write_spec(logs={"rc": 1, "err": "Error: no such container"})
        with self.assertRaises(ro.Refuse):
            self.run_out(ro.start_container, ns(port=PORT), self.repo / "out/usd/scene.usda", ro.container_info())
        self.assertNotIn("rm", self.verbs())
        self.assertNotIn("run", self.verbs())

    def test_stop_with_unsavable_log_keeps_the_container(self):
        self.container("running", True, PORT)
        self.write_spec(logs={"rc": 1, "err": "boom"})
        with self.assertRaises(ro.Refuse):
            self.run_out(ro.cmd_stop, ns())
        self.assertNotIn("rm", self.verbs())


class Signals(Base):
    """Finding 15: SIGTERM/SIGINT terminate the `docker logs -f` follower."""

    def follower_alive(self) -> bool:
        pid = int((self.shim / "follower.pid").read_text())
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            time.sleep(0.1)
        return True

    def run_with_signal(self, signum: int):
        self.container("running", True, PORT)
        old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        self.addCleanup(lambda: [signal.signal(s, h) for s, h in old.items()])
        ro.install_signal_handlers()

        def fire() -> None:
            for _ in range(100):                                    # once the follower is up
                if (self.shim / "follower.pid").exists():
                    break
                time.sleep(0.05)
            os.kill(os.getpid(), signum)
        threading.Thread(target=fire, daemon=True).start()
        with mock.patch.object(ro, "core_status", return_value=None):
            return ro.wait_for_renderer(ns(port=PORT, timeout=60), time.time())

    def test_sigterm_ends_the_follower(self):
        with self.assertRaises(ro.Interrupted) as cm, contextlib.redirect_stdout(io.StringIO()):
            self.run_with_signal(signal.SIGTERM)
        self.assertEqual(cm.exception.signum, signal.SIGTERM)
        self.assertFalse(self.follower_alive())

    def test_sigint_ends_the_follower(self):
        with self.assertRaises(ro.Interrupted), contextlib.redirect_stdout(io.StringIO()):
            self.run_with_signal(signal.SIGINT)
        self.assertFalse(self.follower_alive())

    def test_main_exits_128_plus_signal_and_says_what_keeps_running(self):
        err = io.StringIO()
        with mock.patch.object(ro, "cmd_start", lambda a: ro.wait_for_renderer(a, time.time())), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.container("running", True, PORT)
            old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
            self.addCleanup(lambda: [signal.signal(s, h) for s, h in old.items()])
            threading.Timer(1.0, os.kill, (os.getpid(), signal.SIGTERM)).start()
            with mock.patch.object(ro, "core_status", return_value=None):
                rc = ro.main(["--port", str(PORT), "--timeout", "60"])
        self.assertEqual(rc, 143)
        self.assertIn("SIGTERM", err.getvalue())
        self.assertIn("keep running", err.getvalue())
        self.assertFalse(self.follower_alive())


class Stream(Base):
    """--stream: the whole-city master, the position the core starts at, and nothing changed without it."""

    def core_argv(self, **kw) -> list[str]:
        seen: list[list[str]] = []

        class FakeProc:
            pid = 4242

            def poll(self_inner):
                return None

        def fake_popen(argv, **_kw):
            seen.append(list(argv))
            return FakeProc()

        with mock.patch.object(ro.subprocess, "Popen", fake_popen), \
                mock.patch.object(ro, "core_status", return_value={"ready": True, "renderers": [], "uptime": 1}):
            self.run_out(ro.start_core, ns(port=PORT, **kw), ro.load_state())
        return seen[0]

    def test_container_stream_label_decides_the_mode_it_runs(self):
        cmd = ro.docker_run_cmd(ns(port=PORT, stream=True), self.repo / "out/usd_full/scene_full.usda")
        self.assertIn(f"{ro.LABEL_STREAM}=1", cmd)
        self.assertIn(f"{ro.LABEL_STREAM}=0", ro.docker_run_cmd(ns(port=PORT), self.repo / "out/usd/scene.usda"))

    def test_stream_against_a_running_block_container_is_refused(self):
        self.container("running", True, PORT)                       # no stream label: the 24-tile stage
        with mock.patch.object(ro, "core_status", return_value=attached()):
            with self.assertRaises(ro.Refuse) as cm:
                ro.cmd_start(ns(port=PORT, stream=True))
        self.assertIn("--stop", str(cm.exception))
        self.assertEqual(self.verbs().count("run"), 0)

    def test_no_stream_against_a_running_stream_container_is_refused(self):
        self.write_spec(inspect={"rc": 0, "out": f"running|1|{PORT}|1\n"})
        with mock.patch.object(ro, "core_status", return_value=attached()):
            with self.assertRaises(ro.Refuse) as cm:
                ro.cmd_start(ns(port=PORT))
            self.assertIn("started with --stream and this run asks without it", str(cm.exception))
            rc, _ = self.run_out(ro.cmd_start, ns(port=PORT, stream=True))
        self.assertEqual(rc, 0)                                     # the same mode is fine

    def test_start_position_is_refused_when_the_core_is_reused(self):
        self.container("running", True, PORT)
        with mock.patch.object(ro, "core_status", return_value=attached()):
            with self.assertRaises(ro.Refuse) as cm:
                ro.cmd_start(ns(port=PORT, start_lat=40.758, start_lon=-73.9855))
        self.assertIn("--start-lat", str(cm.exception))
        with mock.patch.object(ro, "core_status", return_value={"ready": True, "renderers": [], "uptime": 1}), \
                mock.patch.object(ro, "preflight"):
            with self.assertRaises(ro.Refuse) as cm:
                ro.cmd_start(ns(port=PORT, attach=True, start_lat=40.758))
        self.assertIn("--attach", str(cm.exception))

    def test_default_core_start_is_harlem_exactly_as_before(self):
        argv = self.core_argv()
        self.assertEqual(argv[argv.index("--start-lat"):argv.index("--start-lat") + 4],
                         ["--start-lat", "40.80955", "--start-lon", "-73.95905"])

    def test_stream_core_starts_where_asked(self):
        argv = self.core_argv(stream=True, start_lat=40.758, start_lon=-73.9855)
        self.assertEqual(argv[argv.index("--start-lat"):argv.index("--start-lat") + 4],
                         ["--start-lat", "40.758", "--start-lon", "-73.9855"])

    def test_stream_opens_the_whole_city_master_by_default(self):
        self.assertEqual(ro.resolve_scene(ns(stream=True)), self.repo / "out/usd_full/scene_full.usda")
        self.assertEqual(ro.resolve_scene(ns(stream=True, scene="stages/a.usda")), self.repo / "stages/a.usda")

    def test_whole_city_master_is_refused_without_stream(self):
        with self.assertRaises(ro.Refuse) as cm:
            ro.resolve_scene(ns(scene="out/usd_full/scene_full.usda"))
        self.assertIn("--stream", str(cm.exception))
        with self.assertRaises(ro.Refuse):
            ro.resolve_scene(ns(scene="out/usd_full/scene_full_night.usda"))
        self.assertEqual(ro.resolve_scene(ns(stream=True, scene="out/usd_full/scene_full.usda")),
                         self.repo / "out/usd_full/scene_full.usda")

    def test_kit_gets_the_flag_only_with_stream(self):
        scene = self.repo / "out/usd_full/scene_full.usda"
        on = ro.docker_run_cmd(ns(port=PORT, stream=True), scene)
        off = ro.docker_run_cmd(ns(port=PORT), self.repo / "out/usd/scene.usda")
        self.assertIn("--stream", on)
        self.assertNotIn("--stream", off)
        self.assertNotIn("--scene", on)            # kit_host picks the full master itself
        host_py = next(i for i, a in enumerate(off) if a.endswith("kit_host.py"))
        self.assertEqual(off[host_py + 1:], ["--host", "127.0.0.1", "--port", str(PORT)])

    def test_parser_defaults(self):
        args = ro.build_parser().parse_args([])
        self.assertFalse(args.stream)
        self.assertEqual((args.start_lat, args.start_lon), (None, None))      # None: the Harlem default, and refusable
        args = ro.build_parser().parse_args(["--stream", "--start-lat", "40.7075", "--start-lon", "-74.0113"])
        self.assertEqual((args.stream, args.start_lat, args.start_lon), (True, 40.7075, -74.0113))


if __name__ == "__main__":
    unittest.main()
