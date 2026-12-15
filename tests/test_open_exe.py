"""Open flow contracts. Stubs never count as actual Windows or Wine execution."""

import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import rocket_open_exe as exe


def _fixture():
    # Synthetic inert PE header + one section. No fixture file will be executed.
    data = bytearray(1024)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 128)
    struct.pack_into("<4sHH12xHH", data, 128, b"PE\0\0", 0x8664, 1, 240, 0x22)
    struct.pack_into("<H", data, 152, 0x20B)
    struct.pack_into("<I", data, 152 + 16, 0x1000)
    struct.pack_into("<H", data, 152 + 68, 2)
    struct.pack_into("<III12xI", data, 152 + 240 + 12, 0x1000, 512, 512, 0x60000020)
    return bytes(data)


class OpenExe(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).resolve() / "Private & spaces.EXE"
        self.path.write_bytes(_fixture())
        self.pin = hashlib.sha256(_fixture()).hexdigest()
        self.popen = self.mock(subprocess, "Popen", side_effect=AssertionError("must not launch"))

    def mock(self, mod, name, **kwargs):
        obj = patch.object(mod, name, **kwargs)
        self.addCleanup(obj.stop)
        return obj.start()

    def no_launch(self, row):
        self.assertIs(row["launched"], False)
        self.assertIs(row["window_verified"], False)
        self.assertNotIn("Private", str(row))

    def launch(self, **kw):
        return exe.open_exe(self.path, **{"sha256": self.pin, "trust_local_build": True, **kw})

    def test_consent_and_limits_before_file_access(self):
        read = self.mock(exe, "_read")
        for arg in (False, 1, "true", None):
            result = self.launch(trust_local_build=arg)
            self.no_launch(result)
            self.assertEqual(result["reason"], "trust_required")
        for bad in ({"sha256": "F" * 64}, {"sha256": "0" * 63}, {"sha256": 1},
                    {"timeout_s": True}, {"timeout_s": 0}, {"timeout_s": 121},
                    {"expect_window_probe": 1}):
            result = self.launch(**bad)
            self.no_launch(result)
            self.assertEqual(result["status"], "refused")
        read.assert_not_called()

    def test_no_unknown_platform_fallback(self):
        with patch.object(sys, "platform", "darwin"):
            for row in (exe.inspect_exe(self.path), self.launch()):
                self.no_launch(row)
                self.assertEqual(row["reason"], "unsupported_host")

    def test_no_file_access_on_bad_path(self):
        read = self.mock(exe, "_read")
        with patch.object(sys, "platform", "win32"):
            for path in (None, "relative.exe", self.path.with_suffix(".cmd"),
                         self.path.parent / ".." / "file.exe"):
                result = exe.inspect_exe(path)
                self.no_launch(result)
                self.assertEqual(result["status"], "refused")
        read.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "local Linux file rules")
    def test_no_eligible_runtime_no_launch(self):
        run = self.mock(exe.rocket_wine, "run_wine")
        self.mock(exe.rocket_wine, "capabilities",
                  return_value={"status": "unavailable", "reason": "missing_tools",
                                "missing": ["wine64"]})
        for result in (exe.inspect_exe(self.path), self.launch()):
            self.no_launch(result)
            self.assertEqual(result["status"], "unavailable")
            self.assertEqual(result["missing"], ["wine64"])
            self.assertEqual(result["sha256"], self.pin)
            self.assertIs(result["inspected"], True)
        run.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "local Linux file rules")
    def test_inspect_never_runs_and_launch_rechecks_changed_bytes(self):
        run = self.mock(exe.rocket_wine, "run_wine")
        self.mock(exe.rocket_wine, "capabilities", return_value={"status": "candidate"})
        row = exe.inspect_exe(self.path)
        self.no_launch(row)
        self.assertEqual(row["status"], "candidate")
        self.path.write_bytes(_fixture() + b"edited")
        result = self.launch(sha256=row["sha256"])
        self.no_launch(result)
        self.assertEqual(result["reason"], "sha256_mismatch")
        run.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "local Linux file rules")
    def test_links_pipes_malformed_and_writable_files(self):
        run = self.mock(exe.rocket_wine, "run_wine")
        link = self.path.with_name("alias.exe")
        link.symlink_to(self.path)
        fifo = self.path.with_name("pipe.exe")
        os.mkfifo(fifo)
        self.path.chmod(0o666)
        for path in (self.path, link, fifo):
            self.assertEqual(exe.inspect_exe(path)["status"], "refused")
        self.path.chmod(0o600)
        for data in (b"", b"not an executable", _fixture()[:512]):
            self.path.write_bytes(data)
            self.assertEqual(exe.inspect_exe(self.path)["status"], "refused")
        run.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "existing Wine staging")
    def test_real_wine_staging_stubbed_controller_without_window(self):
        self.mock(exe.rocket_wine, "capabilities", return_value={"status": "candidate"})
        report = dict(status="exited", elapsed_ms=1, exit_code=0, streams_closed=True,
                      stdout_truncated=False, stdout="[[0, 5000, false]]")
        run = self.mock(exe.rocket_wine, "run_native", return_value=report)
        row = self.launch(timeout_s=7)
        self.no_launch(row)
        self.assertEqual((row["status"], row["evidence"]), ("exited", "wine_exited"))
        self.assertEqual(run.call_args.kwargs["timeout_s"], 7)
        self.assertIn("--unshare-net", run.call_args.args[0])
        self.assertNotIn(str(self.path), run.call_args.args[0])
        self.assertEqual(self.launch(expect_window_probe=True)["status"], "failed")
        report["stdout"] = "[[0, 5000, true]]"
        proof = self.launch(expect_window_probe=True)
        self.assertIs(proof["window_verified"], True)
        self.assertIs(proof["interactive"], False)
        self.assertEqual(proof["evidence"], "fixture_window_receipt")

    def fake_windows(self, arch="x86_64"):
        # Exercise the launch contract on every OS without claiming Win32 execution.
        self.mock(sys, "platform", new="win32")
        self.mock(exe, "_windows_file", side_effect=lambda path: path.open("rb"))
        self.mock(exe.rocket_native, "capabilities", return_value={"arch": arch})

    def test_native_matching_host_exact_program_no_arguments(self):
        self.fake_windows()
        background = self.mock(exe.threading, "Thread")
        self.popen.side_effect = None
        self.no_launch(exe.inspect_exe(self.path))
        self.popen.assert_not_called()
        result = self.launch()
        self.assertIs(result["launched"], True)
        self.assertIs(result["window_verified"], False)
        self.assertEqual(result["evidence"], "native_process_created")
        self.assertEqual(self.popen.call_args.args[0], [str(self.path)])
        self.assertIs(self.popen.call_args.kwargs["shell"], False)
        self.assertEqual(self.popen.call_args.kwargs["executable"], str(self.path))
        background.return_value.start.assert_called_once()
        self.popen.return_value.kill.assert_not_called()

    def test_native_mismatch_and_probe_never_launch(self):
        self.fake_windows(arch="arm64")
        self.assertEqual(self.launch()["reason"], "arch_mismatch")
        self.assertEqual(self.launch(expect_window_probe=True)["reason"], "wine_probe_only")
        self.popen.assert_not_called()

    def test_native_loader_rejection_not_reported_as_a_launch(self):
        self.fake_windows()
        self.popen.side_effect = OSError("Private build path")
        row = self.launch()
        self.no_launch(row)
        self.assertEqual(row["status"], "launch_error")
