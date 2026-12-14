"""Test the fixture contract. Non-Windows hosts must never report a Windows pass."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "windows" / "smoke.py"
POWERSHELL = SCRIPT.with_name("rocket-windows.ps1")
SPEC = importlib.util.spec_from_file_location("windows_smoke", SCRIPT)
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


class WindowsSmoke(unittest.TestCase):
    def entry(self, *args):
        run = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(SCRIPT), *args],
            capture_output=True, timeout=15,
        )
        self.assertEqual(run.returncode, 2)
        self.assertEqual(run.stderr, b"")
        return json.loads(run.stdout)

    def test_default_refuses_execution(self):
        self.assertEqual(self.entry(), {"status": "refused", "reason": "consent_required"})

    def test_disallows_extra_arguments(self):
        self.assertEqual(
            self.entry("--run-trusted-fixture", "something-else")["reason"],
            "consent_required",
        )

    def test_requires_real_boolean_values(self):
        with self.assertRaises(smoke.CheckFailed):
            smoke._check({"isolated": 0}, isolated=False)

    def test_requires_positive_evidence(self):
        with self.assertRaises(smoke.CheckFailed):
            smoke._check({}, status="exited")

    @unittest.skipIf(sys.platform == "win32", "use opt-in entry point on Windows")
    def test_non_windows_never_reports_success(self):
        self.assertEqual(self.entry("--run-trusted-fixture"),
                         {"status": "unavailable", "reason": "windows_required"})

    @unittest.skipUnless(sys.platform == "linux", "Linux contract parity check")
    def test_six_cases_against_real_linux_cli(self):
        caps = smoke._cli("capabilities")
        self.assertEqual(caps["os"], "linux")
        self.assertFalse(caps["isolated"])
        self.assertEqual(smoke._exercise("linux", caps["arch"]), [
            "no_consent", "wrong_platform", "success", "failure",
            "both_streams", "timeout",
        ])

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("pwsh"),
                         "requires PowerShell on a non-Windows system")
    def test_non_windows_powershell_guard(self):
        run = subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(POWERSHELL)],
            capture_output=True, timeout=20,
        )
        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout)["reason"], "windows_required")


if __name__ == "__main__":
    unittest.main()
