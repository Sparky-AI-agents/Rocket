"""Finite local Python fixtures only. No unrelated process enumeration."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from rocket_native import _collect, capabilities, run_native

HOST = capabilities()["os"]
ROOT = Path(__file__).resolve().parents[1]


def fixture(script, *args):
    return [sys.executable, "-I", "-S", "-c", script, *map(str, args)]


def run(argv, **kw):
    return run_native(argv, trusted=True, target_os=HOST, **kw)


def wait_for_file(path):
    deadline = time.monotonic() + 4
    while not path.exists():
        if time.monotonic() >= deadline:
            raise AssertionError("fixture did not start")
        time.sleep(0.01)


# Both processes own their own lock while alive. A successful lock acquisition
# after shutdown proves the processes are no longer running, even on hosts
# that take a while to collect an orphaned descendant's exit status.
HOLD = """
import fcntl, os, sys, time
with open(sys.argv[1], 'w') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    with open(sys.argv[2], 'w') as ready:
        ready.write(str(os.getpid()))
    time.sleep(8)
"""
TREE = """
import fcntl, os, subprocess, sys
with open(sys.argv[1], 'w') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    print(os.getpid(), flush=True)
    child = subprocess.Popen([sys.executable, '-I', '-S', '-c', sys.argv[2], *sys.argv[3:]])
    child.wait()
"""


class Cancellation(unittest.TestCase):
    @patch("subprocess.Popen")
    def test_cancel_before_launch(self, spawn):
        event = threading.Event()
        event.set()
        result = run(fixture("pass"), cancel_requested=event.is_set)
        self.assertEqual(result["status"], "cancelled")
        self.assertIs(result["started"], False)
        self.assertIsNone(result["exit_code"])
        self.assertTrue(result["streams_closed"])
        for stream in ("stdout", "stderr"):
            self.assertEqual(result[stream], "")
            self.assertEqual(result[stream + "_bytes"], 0)
            self.assertFalse(result[stream + "_truncated"])
        spawn.assert_not_called()

    @patch("subprocess.Popen")
    def test_admission_still_required(self, spawn):
        check = unittest.mock.Mock(return_value=True)
        report = run_native(fixture("pass"), target_os=HOST, cancel_requested=check)
        self.assertEqual(report["reason"], "trust_required")
        check.assert_not_called()
        spawn.assert_not_called()

    @patch("subprocess.Popen")
    def test_invalid_cancel_check_is_not_a_permit(self, spawn):
        for bad in (True, "yes", 1):
            self.assertEqual(run(fixture("pass"), cancel_requested=bad)["reason"],
                             "invalid_cancel_check")
        for bad in (1, None, "no"):
            self.assertEqual(run(fixture("pass"), cancel_requested=lambda: bad)["reason"],
                             "cancel_check_failed")
        spawn.assert_not_called()

    def test_cancellation_during_execution_preserves_bounded_output(self):
        with tempfile.TemporaryDirectory() as folder:
            ready = Path(folder) / "ready"
            event = threading.Event()
            command = fixture(
                "import os,time,sys\n"
                "os.write(1,b'a'*2000);os.write(2,b'b'*2000)\n"
                "open(sys.argv[1],'wb').close();time.sleep(8)", ready,
            )
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(run, command, cancel_requested=event.is_set)
                wait_for_file(ready)
                event.set()
                report = future.result(timeout=4)
            self.assertEqual(report["status"], "cancelled")
            self.assertIs(report["started"], True)
            self.assertIs(type(report["exit_code"]), int)
            self.assertTrue(report["streams_closed"])
            for stream, char in (("stdout", "a"), ("stderr", "b")):
                self.assertEqual(report[stream], char * 2000)
                self.assertEqual(report[stream + "_bytes"], 2000)

            ready.unlink()
            report = run(command, log_bytes=7, cancel_requested=ready.exists)
            self.assertEqual(report["status"], "cancelled")
            self.assertEqual(report["stdout"], "a" * 7)
            self.assertEqual(report["stderr"], "b" * 7)
            self.assertTrue(report["stdout_truncated"] and report["stderr_truncated"])

    def test_closed_output_does_not_disable_cancellation(self):
        with tempfile.TemporaryDirectory() as folder:
            ready = Path(folder) / "ready"
            result = run(fixture("import os,time,sys;os.close(1);os.close(2);"
                                 "open(sys.argv[1],'wb').close();time.sleep(8)", ready),
                         timeout_s=5, cancel_requested=ready.exists)
            self.assertEqual(result["status"], "cancelled")

    def test_check_failure_reaps_without_leaking_detail(self):
        calls = []

        def gate():
            if calls:
                raise ValueError("private detail")
            calls.append(1)
            return False

        children = []
        real_popen = subprocess.Popen

        def capture(*args, **kwargs):
            children.append(real_popen(*args, **kwargs))
            return children[-1]

        with patch("subprocess.Popen", side_effect=capture):
            result = run(fixture("import time;time.sleep(8)"), cancel_requested=gate)
        self.assertEqual(result["status"], "runner_error")
        self.assertEqual(result["reason"], "cancel_check_failed")
        self.assertNotIn("private detail", str(result))
        self.assertIsNotNone(children[0].returncode)
        self.assertTrue(children[0].stdout.closed and children[0].stderr.closed)

    def test_already_expired_deadline_wins_over_cancellation(self):
        with subprocess.Popen(fixture("import time;time.sleep(5)"), bufsize=0,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              start_new_session=os.name != "nt") as child:
            report = _collect(child, time.monotonic() - 1, 20, lambda: True)
        self.assertEqual(report["status"], "timed_out")

    def test_exit_observed_before_deadline_or_cancel_wins(self):
        with subprocess.Popen(fixture("pass"), bufsize=0, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, start_new_session=os.name != "nt") as child:
            child.wait(timeout=4)
            with patch("rocket_native._stop") as stop:
                result = _collect(child, time.monotonic() - 1, 20, lambda: True)
            stop.assert_not_called()
        self.assertEqual(result["status"], "exited")
        self.assertEqual(result["exit_code"], 0)

    def test_app_exit_130_is_not_a_controller_cancellation(self):
        cli = subprocess.run(
            [sys.executable, "-B", "-m", "rocket_native", "run", "--trusted",
             "--os", HOST, "--", *fixture("raise SystemExit(130)")],
            cwd=ROOT, capture_output=True, text=True, timeout=5, check=False,
        )
        result = json.loads(cli.stdout)
        self.assertEqual(cli.returncode, 1)
        self.assertEqual(result["status"], "exited")
        self.assertEqual(result["exit_code"], 130)

    def test_runtime_timeout_with_an_unset_cancellation_event(self):
        stop = threading.Event()
        start = time.monotonic()
        result = run(fixture("import time;time.sleep(8)"),
                     timeout_s=0.12, cancel_requested=stop.is_set)
        self.assertEqual(result["status"], "timed_out")
        self.assertLess(time.monotonic() - start, 4)


@unittest.skipUnless(os.name == "posix", "POSIX foreground process groups")
class ForegroundShutdown(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.parent = root / "parent.lock"
        self.child = root / "child.lock"
        self.ready = root / "ready"
        self.command = fixture(TREE, self.parent, HOLD, self.child, self.ready)

    def assert_stopped(self):
        import fcntl
        for path in (self.parent, self.child):
            with path.open("r") as locked:
                fcntl.flock(locked, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_only_this_job_stops_and_direct_child_is_reaped(self):
        stop = threading.Event()
        with ThreadPoolExecutor(max_workers=2) as pool:
            target = pool.submit(run, self.command, cancel_requested=stop.is_set)
            wait_for_file(self.ready)
            other_ready = self.ready.with_name("other")
            other = pool.submit(run, fixture(
                "import sys,time;open(sys.argv[1],'w').close();"
                "time.sleep(0.2);print('other-ok')", other_ready))
            wait_for_file(other_ready)
            stop.set()
            result = target.result(timeout=4)
            self.assertEqual(result["status"], "cancelled")
            self.assertEqual(result["exit_code"], -signal.SIGKILL)
            with self.assertRaises(ChildProcessError):
                os.waitpid(int(result["stdout"]), os.WNOHANG)
            self.assert_stopped()
            self.assertEqual(other.result(timeout=4)["stdout"].strip(), "other-ok")

    def test_real_cli_stops_on_interrupt_close_and_termination(self):
        for sig in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            with self.subTest(signal=sig):
                self.ready.unlink(missing_ok=True)
                command = [sys.executable, "-B", "-m", "rocket_native", "run",
                           "--trusted", "--os", HOST, "--", *self.command]
                with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True) as cli:
                    wait_for_file(self.ready)
                    cli.send_signal(sig)
                    out, err = cli.communicate(timeout=4)
                self.assertEqual(cli.returncode, 128 + sig, err)
                self.assertEqual(err, "")
                result = json.loads(out)
                self.assertEqual(result["status"], "cancelled")
                self.assertTrue(result["started"] and result["streams_closed"])
                self.assert_stopped()


if __name__ == "__main__":
    unittest.main()
