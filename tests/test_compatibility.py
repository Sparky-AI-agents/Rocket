"""Verify the compatibility report does not imply an app launch or trust."""
import json
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from rocket import compatibility


class CompatibilityReadiness(unittest.TestCase):
    def test_exact_candidate_never_claims_launch_or_isolation(self):
        def pretend(name):
            return SimpleNamespace(capabilities=lambda: {
                "status": "candidate", "window_verified": True, "launched": True,
                "isolation_verified": True, "path": "/private/secret",
            })
        with patch.object(compatibility, "import_module", side_effect=pretend):
            result = compatibility.readiness()
        self.assertTrue(result["inspection_only"])
        self.assertNotIn("/private/secret", json.dumps(result))
        for item in result["backends"]:
            self.assertEqual(item["status"], "candidate")
            for field in ("launch_verified", "window_verified", "isolation_verified"):
                self.assertFalse(item[field])
            self.assertIn("not been verified", compatibility.status_line(item))

    def test_missing_tools_are_projected_and_the_report_contains_no_private_paths(self):
        fake = SimpleNamespace(capabilities=lambda: {
            "status": "unavailable", "reason": "missing_tools", "missing":
            ["wine64", "Xvfb", "wine64", 9, "/private/user/path", "not-a-tool"],
        })
        with patch.object(compatibility, "import_module", return_value=fake):
            row = compatibility.readiness()["backends"][0]
        self.assertEqual(row["missing"], ["Xvfb", "wine64"])
        self.assertEqual(compatibility.status_line(row), "Missing local tools: Xvfb, wine64.")

    def test_old_checkout_missing_both_modules_is_safe(self):
        with patch.object(compatibility, "import_module", side_effect=ImportError):
            rows = compatibility.readiness()["backends"]
        self.assertEqual([r["reason"] for r in rows], ["backend_not_bundled"] * 2)
        self.assertEqual([x["target_os"] for x in rows], ["windows", "macos"])

    def test_probe_failure_does_not_echo_exception(self):
        module = SimpleNamespace(capabilities=lambda: (_ for _ in ()).throw(OSError("/private")))
        with patch.object(compatibility, "import_module", return_value=module):
            rows = compatibility.readiness()
        self.assertEqual(rows["backends"][0]["reason"], "probe_failed")
        self.assertNotIn("/private", json.dumps(rows))

    def test_real_cli_outputs_metadata_and_rejects_executable_argument(self):
        base = [sys.executable, "-B", "-m", "rocket", "compatibility"]
        proc = subprocess.run(base, check=True, capture_output=True, text=True)
        self.assertTrue(json.loads(proc.stdout)["inspection_only"])
        bad = subprocess.run([*base, "--", "/secret/bin"], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        self.assertNotIn("/secret", bad.stdout + bad.stderr)
        self.assertEqual(json.loads(bad.stdout)["status"], "refused")
