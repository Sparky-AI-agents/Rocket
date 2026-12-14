"""Negative proof and recipe checks, not substitute evidence of GUI execution."""

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools/gui/prove.py"
SPEC = importlib.util.spec_from_file_location("gui_proof", SCRIPT)
proof = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(proof)


def report(target):
    return {"status": "exited", "exit_code": 0, "backend": "native",
            "isolated": False, "os": target, "arch": "x86_64",
            "stdout_truncated": False, "stderr_truncated": False,
            "streams_closed": True, "elapsed_ms": 1100,
            "stdout": "".join(name + ":abc\n" for name in proof.EVENTS[target])}


class NativeWindowContract(unittest.TestCase):
    def test_accepts_only_ordered_events_per_launch(self):
        for target in ("windows", "macos"):
            rec = report(target)
            if target == "windows":
                rec["stdout"] = rec["stdout"].replace("\n", "\r\n")
            evidence = proof.verify(rec, target, "x86_64", "abc")
            self.assertEqual(evidence["events"], list(proof.EVENTS[target]))
            self.assertTrue(evidence["nonce_matched"])

    def test_zero_exit_without_valid_events_is_not_a_pass(self):
        for target in ("windows", "macos"):
            rec = report(target)
            first, last = rec["stdout"].splitlines(keepends=True)
            for output in ("", "rocket-ok\n", first, last, last + first,
                           first + first + last, (first + last).replace("abc", "old")):
                with self.subTest(target=target, output=output):
                    with self.assertRaises(proof.Failed):
                        proof.verify({**rec, "stdout": output}, target, "x86_64", "abc")

    def test_partial_and_mismatched_results_fail(self):
        for key, bad in (("exit_code", False), ("exit_code", 3), ("backend", "vm"),
                         ("isolated", True), ("os", "linux"), ("arch", "arm64"),
                         ("status", "timed_out"), ("streams_closed", False),
                         ("stdout_truncated", True), ("stderr_truncated", True),
                         ("elapsed_ms", float("nan"))):
            with self.subTest(key=key, bad=bad), self.assertRaises(proof.Failed):
                proof.verify({**report("windows"), key: bad}, "windows", "x86_64", "abc")

    def test_wrong_platform_and_forged_runner_markers_refused(self):
        env = {"GITHUB_ACTIONS": "true", "ROCKET_RUNNER_KIND": "self-hosted",
               "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
               "GITHUB_REPOSITORY": "Sparky-AI-agents/Rocket", "RUNNER_OS": "Windows",
               "GITHUB_SHA": "a" * 40, "ROCKET_REVIEWED_SHA": "a" * 40}
        self.assertTrue(proof.eligible("windows", env))
        self.assertTrue(proof.eligible("macos", {**env, "RUNNER_OS": "macOS"}))
        self.assertFalse(proof.eligible("macos", env))
        for key, bad in (("ROCKET_RUNNER_KIND", "github-hosted"), ("ROCKET_RUNNER_KIND", ""),
                         ("GITHUB_EVENT_NAME", "push"), ("GITHUB_REF", "refs/heads/dev"),
                         ("GITHUB_REPOSITORY", "another/repo"), ("ROCKET_REVIEWED_SHA", "b"*40)):
            with self.subTest(key=key):
                self.assertFalse(proof.eligible("windows", {**env, key: bad}))
        self.assertFalse(proof.eligible("windows", {"CI": "true"}))

    def test_refuse_extra_args_and_missing_consent(self):
        for args in ([], ["windows"], ["macos", "--trusted-fixture", "other.app"],
                     ["linux", "--trusted-fixture"]):
            self.assertEqual(proof.run(args)[0], 3)

    @unittest.skipUnless(sys.platform == "linux", "Linux negative gate only")
    def test_linux_entrypoints_never_claim_execution(self):
        for target in ("windows", "macos"):
            proc = subprocess.run([sys.executable, "-I", "-S", "-B", str(SCRIPT),
                                   target, "--trusted-fixture"], env={}, timeout=10,
                                  capture_output=True, check=False)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            rec = json.loads(proc.stdout)
            self.assertEqual(rec["reason"], "matching_host_required")
            self.assertIs(rec["window_verified"], False)
            self.assertIs(rec["vm_verified"], False)

    def test_reviewed_workflow_recipe(self):
        path = ROOT / "docs/examples/rocket-gui-proof.yml"
        text = path.read_bytes().replace(b"\r\n", b"\n")
        # Review every recipe change, including triggers, runner labels and permissions.
        self.assertEqual(hashlib.sha256(text).hexdigest(),
                         "1b7f0874ecade1249e0756b603f7ccc09d4da95b3ad3e80cb48e5e5c2b024a40")
        self.assertEqual(text.count(b"runs-on: [self-hosted,"), 2)
        self.assertEqual(text.count(b"timeout-minutes: 5"), 2)
        self.assertNotIn(b"secrets.", text)
        self.assertNotIn(b"@main", text)


if __name__ == "__main__":
    unittest.main()
