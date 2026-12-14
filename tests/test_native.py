"""All subprocesses are this interpreter running fixed, local test fixtures."""

import json
import os
import select
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from rocket_native import _collect, _wait, capabilities, run_native

HERE = Path(__file__).resolve().parents[1]
HOST = capabilities()["os"]


def fixture(source, *args, **kwargs):
    return run_native(
        [sys.executable, "-I", "-S", "-c", source, *args],
        target_os=HOST, trusted=True, **kwargs,
    )


def cli(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "rocket_native", *args],
        cwd=HERE, capture_output=True, text=True, timeout=10, check=False,
    )


class Admission(unittest.TestCase):
    def test_host_and_cpu(self):
        for system, machine, os_name, arch in (
            ("Windows", "AMD64", "windows", "x86_64"),
            ("Darwin", "arm64", "macos", "arm64"),
            ("Linux", "aarch64", "linux", "arm64"),
        ):
            with self.subTest(system=system), patch("platform.system", return_value=system), \
                    patch("platform.machine", return_value=machine):
                info = capabilities()
                self.assertEqual((info["os"], info["arch"]), (os_name, arch))
                self.assertTrue(info["available"])
                self.assertIs(info["isolated"], False)

    @patch("subprocess.Popen")
    def test_trust_is_explicit(self, popen):
        for value in (False, 1, "true", None):
            info = run_native([sys.executable], target_os=HOST, trusted=value)
            self.assertEqual(info["reason"], "trust_required")
        self.assertEqual(run_native([], target_os=HOST)["reason"], "trust_required")
        popen.assert_not_called()

    @patch("subprocess.Popen")
    def test_wrong_host_and_cpu_cannot_spawn(self, popen):
        for other in {"windows", "macos", "linux", "unknown"} - {HOST}:
            info = run_native([sys.executable], target_os=other, trusted=True)
            self.assertEqual(info["reason"], "os_mismatch")
        self.assertEqual(fixture("pass", target_arch="unknown")["reason"], "arch_mismatch")
        with patch("platform.machine", return_value="bogus"):
            self.assertEqual(fixture("pass")["reason"], "unsupported_host")
        popen.assert_not_called()

    @patch("subprocess.Popen")
    def test_malformed_argv_refused(self, popen):
        for args in (None, "not a command", [], ["x\0y"], [sys.executable, 42],
                     ["python"], [str(HERE)], [str(HERE / "missing.exe")]):
            with self.subTest(args=args):
                info = run_native(args, target_os=HOST, trusted=True)
                self.assertEqual(info["status"], "refused")
        popen.assert_not_called()

    @patch("subprocess.Popen")
    def test_batch_file_rejected(self, popen):
        for ext in (".bat", ".CMD"):
            info = run_native([str(HERE / ("test" + ext))], target_os=HOST, trusted=True)
            self.assertIn(info["reason"], ("unsupported_format", "local_exe_required"))
        popen.assert_not_called()

    @patch("subprocess.Popen")
    def test_bounds(self, popen):
        for timeout in (0, -1, 86401, float("nan"), float("inf"), True, None, "30", 10**400):
            self.assertEqual(fixture("pass", timeout_s=timeout)["reason"], "invalid_limits")
        for size in (-10, 1.0, 1048577, False, None):
            self.assertEqual(fixture("pass", log_bytes=size)["reason"], "invalid_limits")
        popen.assert_not_called()

    def test_launch_error_does_not_include_command_or_environment(self):
        with patch("subprocess.Popen", side_effect=PermissionError("hidden detail")):
            report = fixture("print('private')")
        self.assertEqual(report["status"], "launch_error")
        self.assertNotIn("private", str(report))
        self.assertNotIn("hidden detail", str(report))


class Execution(unittest.TestCase):
    def test_argv_passed_literally(self):
        args = ["", "one two", "a&b", "%VAR%", "$HOME", "'", '"quoted"', "line\nbreak", "z\\"]
        report = fixture("import json,sys;print(json.dumps(sys.argv[1:]))", *args)
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(json.loads(report["stdout"]), args)
        self.assertIs(report["isolated"], False)

    def test_nonzero_exit_and_separate_streams(self):
        report = fixture("import sys;print('a');print('b',file=sys.stderr);sys.exit(7)")
        self.assertEqual(report["status"], "exited")
        self.assertEqual(report["exit_code"], 7)
        self.assertEqual(report["stdout"].strip(), "a")
        self.assertEqual(report["stderr"].strip(), "b")
        self.assertTrue(report["streams_closed"])

    def test_no_stdin_and_no_arbitrary_inherited_variable(self):
        with patch.dict(os.environ, {"ROCKET_TEST_PARENT_ONLY": "marker"}):
            report = fixture(
                "import os,sys;print('ROCKET_TEST_PARENT_ONLY' in os.environ, len(sys.stdin.read()))"
            )
        self.assertEqual(report["stdout"].strip(), "False 0")

    def test_both_streams_drained_past_limit(self):
        report = fixture(
            "import sys\nfor _ in range(32):\n"
            " sys.stdout.buffer.write(b'x'*65536)\n sys.stderr.buffer.write(b'y'*65536)",
            log_bytes=257, timeout_s=10,
        )
        self.assertEqual(report["exit_code"], 0)
        for name, letter in (("stdout", "x"), ("stderr", "y")):
            self.assertEqual(report[name], 257 * letter)
            self.assertEqual(report[name + "_bytes"], 2**21)
            self.assertIs(report[name + "_truncated"], True)

    def test_zero_capture(self):
        report = fixture("print('not saved')", log_bytes=0)
        self.assertEqual(report["stdout"], "")
        self.assertTrue(report["stdout_truncated"])
        self.assertFalse(report["stderr_truncated"])

    def test_binary_output_does_not_break_json(self):
        report = fixture(r"import sys;sys.stdout.buffer.write(b'a\xffb')")
        self.assertEqual(json.loads(json.dumps(report))["stdout"], "a\ufffdb")

    def test_deadline_and_reap(self):
        start = time.monotonic()
        report = fixture("import time;time.sleep(20)", timeout_s=0.1)
        self.assertEqual(report["status"], "timed_out")
        self.assertIsNotNone(report["exit_code"])
        self.assertLess(time.monotonic() - start, 4)

    def test_timeout_even_when_output_pipes_close(self):
        report = fixture("import os,time;os.close(1);os.close(2);time.sleep(10)", timeout_s=0.15)
        self.assertEqual(report["status"], "timed_out")


class Readiness(unittest.TestCase):
    @unittest.skipUnless(hasattr(select, "poll"), "poll required")
    def test_only_register_pending_streams_and_optional_child(self):
        pipes = {"stdout": 10, "stderr": 11}
        with patch("rocket_native.select.poll") as factory:
            poller = factory.return_value
            _wait(pipes, {"stderr"}, 2, 12, periodic=False)
            self.assertEqual(poller.register.call_args_list,
                             [call(11, select.POLLIN), call(12, select.POLLIN)])
            poller.poll.assert_called_once_with(2000)
            poller.reset_mock()
            _wait(pipes, set(), 2, None, periodic=True)
            poller.register.assert_not_called()
            poller.poll.assert_called_once_with(5)
            poller.reset_mock()
            _wait(pipes, set(), 0.0005, 12, periodic=True)
            poller.poll.assert_called_once_with(1)
            poller.reset_mock()
            _wait(pipes, set(), -0.001, 12, periodic=True)
            poller.poll.assert_not_called()

    def test_windows_retains_bounded_sleep(self):
        with patch("rocket_native.os") as platform, patch("rocket_native.time.sleep") as sleep:
            platform.name = "nt"
            _wait({}, set(), 1, None, periodic=False)
            _wait({}, set(), 0.001, None, periodic=True)
            self.assertEqual(sleep.call_args_list, [call(0.005), call(0.001)])

    @unittest.skipUnless(hasattr(select, "poll"), "poll required")
    def test_pidfd_unavailable_with_early_pipe_close(self):
        with patch("rocket_native.os.pidfd_open", create=True, side_effect=PermissionError), \
                patch("rocket_native.time.sleep", side_effect=AssertionError("fixed sleep")):
            record = fixture("import os,time;os.close(1);os.close(2);time.sleep(.03)",
                             timeout_s=2)
        self.assertEqual(record["status"], "exited")
        self.assertEqual(record["exit_code"], 0)
        self.assertIs(record["streams_closed"], True)

    def test_exit_descriptor_closed_on_error(self):
        child = Mock(pid=1, returncode=None)
        with patch("rocket_native.os.pidfd_open", create=True, return_value=12), \
                patch("rocket_native.os.close") as close, \
                patch("rocket_native._pump", side_effect=OSError):
            with self.assertRaises(OSError):
                _collect(child, 0, 0, None)
            close.assert_called_once_with(12)

    @unittest.skipUnless(hasattr(select, "poll"), "poll required")
    def test_exit_with_held_open_stream_is_bounded(self):
        # Simulate a descendant holding one writer without orphaning a real process.
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb", buffering=0) as out, os.fdopen(writer, "wb"), \
                open(os.devnull, "rb") as err, \
                patch("rocket_native.os.pidfd_open", create=True) as open_pid:
            child = Mock(stdout=out, stderr=err, returncode=0)
            child.poll.return_value = 0
            start = time.monotonic()
            record = _collect(child, start + 5, 257, None)
            elapsed = time.monotonic() - start
            open_pid.assert_not_called()
        self.assertGreaterEqual(elapsed, 0.24)
        self.assertLess(elapsed, 3)
        self.assertEqual(record["status"], "exited")
        self.assertFalse(record["streams_closed"])
        self.assertTrue(record["stdout_truncated"])
        self.assertFalse(record["stderr_truncated"])


class CommandLine(unittest.TestCase):
    def test_capabilities(self):
        result = cli("capabilities")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), capabilities())

    def test_cli_requires_explicit_flag_before_delimiter(self):
        result = cli("run", "--os", HOST, "--", sys.executable, "--trusted")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["reason"], "trust_required")

    def test_shortened_trust_flag_is_not_accepted(self):
        result = cli("run", "--tru", "--os", HOST, "--", sys.executable)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")

    def test_exit_contract(self):
        cases = (
            ("print(42)", "5", "exited", 0),
            ("raise SystemExit(5)", "5", "exited", 1),
            ("import time;time.sleep(15)", "0.1", "timed_out", 124),
        )
        for source, deadline, status, code in cases:
            result = cli("run", "--trusted", "--os", HOST, "--timeout", deadline,
                         "--", sys.executable, "-I", "-S", "-c", source)
            self.assertEqual(result.returncode, code, result)
            self.assertEqual(json.loads(result.stdout)["status"], status)

    @unittest.skipUnless(sys.platform == "linux", "Linux resource accounting")
    def test_benchmark(self):
        result = cli("bench", "--runs", "3")
        self.assertEqual(result.returncode, 0)
        stats = json.loads(result.stdout)
        self.assertEqual(stats["runs"], 3)
        self.assertGreater(stats["runner_peak_rss_kib"], 0)
        self.assertGreater(stats["largest_child_peak_rss_kib"], 0)
        self.assertLessEqual(stats["median_ms"], stats["p95_ms"])
        self.assertEqual(cli("bench", "--runs", "101").returncode, 2)


if __name__ == "__main__":
    unittest.main()
