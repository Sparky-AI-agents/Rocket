"""Offline contract tests; mock host responses do NOT certify an operating system."""

from contextlib import redirect_stdout
import importlib.util
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"tools/ci/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


policy, smoke = load("policy"), load("smoke")
CONSENT = "--trusted-fixtures"


class RecipeTests(unittest.TestCase):
    def test_exact_recipe(self):
        self.assertTrue(policy.matches(ROOT / policy.EXAMPLE))
        text = policy.template().decode()
        self.assertEqual(set(policy.PROFILES), set(smoke.HOSTS))
        for clause in ("github.ref_protected", "== github.sha", "inputs.approved",
                       "persist-credentials: false", "environment: rocket-smoke",
                       "timeout-minutes: 6", "actions/checkout@" + policy.CHECKOUT):
            self.assertEqual(text.count(clause), len(smoke.HOSTS))
        self.assertNotIn("secrets.", text)
        self.assertNotIn("continue-on-error", text)
        self.assertNotIn("upload-artifact", text)
        self.assertNotIn("pull_request", text)
        self.assertNotIn("push:", text)
        for line in text.splitlines():
            if "- run:" in line:
                self.assertNotIn("${{", line)

    def test_mutations_rejected(self):
        canonical = policy.template().decode()
        with TemporaryDirectory() as temp:
            path = Path(temp) / "smoke.yml"
            self.assertFalse(policy.matches(path))
            path.write_bytes(policy.template().replace(b"\n", b"\r\n"))
            self.assertTrue(policy.matches(path))
            for old, new in (("contents: read", "contents: write"),
                             ("workflow_dispatch:", "pull_request_target:"),
                             (policy.CHECKOUT, "main"),
                             ("github.ref_protected", "true"),
                             ("github.sha", "github.head_ref"),
                             ("approved &&", "approved ||"),
                             ("persist-credentials: false", "persist-credentials: true"),
                             ("--trusted-fixtures", "${{ secrets.TEST }}"),
                             ("jobs:", "permissions: write-all\njobs:"),
                             ("jobs:", "---\njobs:")):
                with self.subTest(old=old):
                    self.assertIn(old, canonical)
                    path.write_bytes(canonical.replace(old, new, 1).encode())
                    self.assertFalse(policy.matches(path))

    def test_active_check_requires_exact_copy(self):
        with TemporaryDirectory() as temp, patch.object(policy, "ROOT", Path(temp)):
            with patch.object(policy, "ACTIVE", "active.yml"), redirect_stdout(StringIO()):
                sample = Path(temp) / policy.EXAMPLE
                sample.parent.mkdir(parents=True)
                sample.write_bytes(policy.template())
                self.assertEqual(policy.main([]), 0)
                self.assertEqual(policy.main(["--active"]), 1)
                (Path(temp) / "active.yml").write_bytes(policy.template())
                self.assertEqual(policy.main(["--active"]), 0)
                self.assertEqual(policy.main(["--skip"]), 2)


class SmokeTests(unittest.TestCase):
    def test_closed_invocation(self):
        for args in ([], ["linux-native"], ["unknown", CONSENT],
                     ["linux-native", CONSENT, "my-app"], ["linux-guest", CONSENT],
                     ["linux-guest", CONSENT, "--tools", "relative"],
                     ["linux-guest", CONSENT, "--fixture", "my-app"],
                     ["windows-native", CONSENT, "--tools", "my-app"]):
            with self.subTest(args=args):
                self.assertEqual(smoke.run(args), "refused")

    def test_not_a_matching_host(self):
        with patch.object(sys, "platform", "linux"):
            for profile in ("windows-native", "macos-native"):
                self.assertEqual(smoke.run([profile, CONSENT]), "unavailable")

    def test_safe_output_and_codes(self):
        for status, code in (("passed", 0), ("failed", 1), ("unavailable", 2),
                             ("refused", 3)):
            with patch.object(smoke, "run", return_value=status), redirect_stdout(StringIO()) as log:
                self.assertEqual(smoke.main(["::warning::UNSAFE"]), code)
                self.assertEqual(json.loads(log.getvalue()), {"status": status, "profile": "unknown"})

    def test_no_exception_or_argument_leak(self):
        with patch.object(sys, "platform", "linux"), redirect_stdout(StringIO()) as log:
            with patch.object(smoke, "linux_native", side_effect=ValueError("PRIVATE_PATH")):
                self.assertEqual(smoke.main(["linux-native", CONSENT]), 1)
        self.assertNotIn("PRIVATE_PATH", log.getvalue())

    def test_missing_backend_not_a_pass(self):
        with patch.object(sys, "platform", "linux"), patch.dict(sys.modules, rocket_native=None):
            self.assertEqual(smoke.run(["linux-native", CONSENT]), "unavailable")

    def test_native_requires_stdout_and_arch_and_exact_exit(self):
        caps = dict(backend="native", os="linux", available=True, isolated=False, arch="arm64")
        evidence = dict(**caps, status="exited", stderr="", stdout_truncated=False,
                        stderr_truncated=False, streams_closed=True)
        success = dict(**evidence, exit_code=0, stdout="rocket-ok\n")
        failure = dict(**evidence, exit_code=17, stdout="")
        native = SimpleNamespace(capabilities=lambda: caps, run_native=Mock())
        args = ["linux-native", CONSENT]
        with patch.object(sys, "platform", "linux"), patch.dict(sys.modules, rocket_native=native):
            native.run_native.side_effect = [success, failure]
            self.assertEqual(smoke.run(args), "passed")
            for change in ({"exit_code": False}, {"arch": "x86_64"}, {"stdout": ""},
                           {"stderr": "diagnostic"}, {"streams_closed": False}):
                native.run_native.side_effect = [{**success, **change}, failure]
                self.assertEqual(smoke.run(args), "failed", change)
            native.run_native.side_effect = [success, success]
            self.assertEqual(smoke.run(args), "failed")

    def test_guest_requires_two_independent_proofs(self):
        def fixture(tools, *, fixture, ram_mib, timeout_s):
            self.assertEqual((tools, ram_mib, timeout_s), (ROOT, 2048, 45))
            return dict(status="passed" if fixture == "pass" else "failed",
                        backend="qemu-tcg", os="linux", arch="x86_64", vcpu=1,
                        guest_exit_code=0 if fixture == "pass" else 42, fixture=fixture,
                        qemu_exit_code=0, configured_guest_mib=2048,
                        guest_kernel="pinned", guest_ram_kib=2020832)

        vm = SimpleNamespace(run_smoke=Mock(side_effect=fixture))
        modules = {"rocket_linux_vm": vm,
                   "rocket_linux_vm.preparation": SimpleNamespace(KERNEL="vmlinuz-pinned")}
        args = ["linux-guest", CONSENT, "--tools", str(ROOT)]
        with patch.dict(sys.modules, modules), patch.object(sys, "platform", "linux"):
            self.assertEqual(smoke.run(args), "passed")
            self.assertEqual([c.kwargs["fixture"] for c in vm.run_smoke.call_args_list],
                             ["pass", "fail"])
            expected = [fixture(ROOT, fixture=f, ram_mib=2048, timeout_s=45)
                        for f in ("pass", "fail")]
            for variant in ({"guest_exit_code": 0}, {"guest_exit_code": 1},
                            {"qemu_exit_code": False}, {"qemu_exit_code": 1},
                            {"guest_ram_kib": 1}, {"configured_guest_mib": 4096},
                            {"status": "passed"}, {"status": "timed_out"},
                            {"os": "windows"}, {"fixture": "pass"}, {"vcpu": True}):
                vm.run_smoke.side_effect = [expected[0], {**expected[1], **variant}]
                self.assertEqual(smoke.run(args), "failed", variant)
            vm.run_smoke.side_effect = [{"status": "unavailable"}]
            self.assertEqual(smoke.run(args), "unavailable")

    def test_windows_adapter_contract_only(self):
        report = dict(status="passed", os="windows", backend="native", isolated=False,
                      arch="x86_64", cases=smoke.WINDOWS_CASES)
        process = SimpleNamespace(returncode=0, stdout=json.dumps(report).encode(), stderr=b"")
        with patch.object(sys, "platform", "win32"), patch.object(Path, "is_file", return_value=True):
            with patch.object(smoke.subprocess, "run", return_value=process) as run:
                args = ["windows-native", CONSENT]
                self.assertEqual(smoke.run(args), "passed")
                self.assertFalse(run.call_args.kwargs["shell"])
                process.stdout = json.dumps({**report, "cases": []}).encode()
                self.assertEqual(smoke.run(args), "failed")

    def test_macos_adapter_contract_only(self):
        runner = dict(status="exited", backend="native", isolated=False, os="macos",
                      exit_code=0, stdout="rocket-macos-bundle-ok\n", stderr="",
                      stdout_truncated=False, stderr_truncated=False, streams_closed=True)
        report = dict(status="passed", scope="native_bundle_fixture",
                      bundle_id="dev.rocket.NativeSmoke", runner=runner)
        mac = SimpleNamespace(Refusal=ValueError, smoke=Mock(return_value=report))
        with patch.object(sys, "platform", "darwin"), patch.dict(sys.modules, rocket_macos=mac):
            args = ["macos-native", CONSENT]
            self.assertEqual(smoke.run(args), "passed")
            runner["exit_code"] = False
            self.assertEqual(smoke.run(args), "failed")
            mac.smoke.side_effect = ValueError("developer_tools_required")
            self.assertEqual(smoke.run(args), "unavailable")


if __name__ == "__main__":
    unittest.main()
