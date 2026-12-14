"""Run from the project root. Set ROCKET_VM_TEST_TOOLS for real VM acceptance."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import rocket


def command(*args):
    p = subprocess.run([sys.executable, "-B", "-m", "rocket", *args],
                       capture_output=True, text=True, timeout=90)
    if p.stderr:
        raise AssertionError(p.stderr)
    r = json.loads(p.stdout)
    if r["schema"] != "rocket.local.v1" or p.returncode != rocket.exit_code(r):
        raise AssertionError((p.returncode, r))
    return p.returncode, r


NATIVE = ["run", "--backend", "native", "--os", "linux", "--arch", "x86_64"]
GUEST = ["run", "--backend", "qemu-tcg", "--os", "linux", "--arch", "x86_64"]


class Routing(unittest.TestCase):
    def test_unconfigured_is_not_a_vm(self):
        code, r = command("list")
        host, vm = r["backends"]
        self.assertEqual(code, 0)
        self.assertFalse(host["isolated"])
        self.assertFalse(vm["available"])
        self.assertFalse(vm["tools_verified"])
        self.assertFalse(vm["boot_tested"])

    def test_api_stays_usable_without_backends(self):
        with patch("rocket._native", return_value=None), patch("rocket._linux_vm", return_value=None):
            self.assertFalse(any(b["available"] for b in rocket.inventory()["backends"]))
            self.assertEqual(rocket.run(backend="native", target_os="linux", target_arch="arm64",
                                        trusted=True)["status"], "unavailable")
            self.assertEqual(rocket.run(backend="qemu-tcg", target_os="linux", target_arch="x86_64",
                                        tools=".", fixture="pass")["status"], "unavailable")

    def test_wrong_vm_target_does_not_fall_back(self):
        with patch("rocket._linux_vm") as vm, patch("rocket._native") as native:
            for system, arch in [("macos", "arm64"), ("windows", "x86_64"), ("linux", "arm64")]:
                result = rocket.run(backend="qemu-tcg", target_os=system, target_arch=arch,
                                    fixture="pass", tools=".")
                self.assertEqual(result["reason"], "vm_target_unavailable")
            vm.assert_not_called()
            native.assert_not_called()

    def test_never_launches_native_without_explicit_trust(self):
        with patch("rocket._native") as native:
            for trusted in (False, "true", 1, None):
                r = rocket.run(backend="native", target_os="linux", target_arch="x86_64",
                               trusted=trusted, argv=[sys.executable])
                self.assertEqual(r["reason"], "trust_required")
            native.assert_not_called()

    def test_mixed_or_unknown_requests_stop_before_loading(self):
        with patch("rocket._native") as native, patch("rocket._linux_vm") as vm:
            for request in [{"backend": "native", "fixture": "pass"},
                            {"backend": "native", "trusted": True, "tools": "."},
                            {"backend": "native", "ram_mib": 256},
                            {"backend": "qemu-tcg", "argv": []},
                            {"backend": "qemu-tcg", "trusted": True},
                            {"backend": "qemu-tcg", "log_bytes": 0},
                            {"backend": "qemu-tcg", "tools": ".", "fixture": "other"},
                            {"backend": "qemu-tcg", "tools": ".", "fixture": "pass", "ram_mib": 2048.0},
                            {"backend": "native", "timeout_s": False},
                            {"backend": "automatic"}]:
                result = rocket.run(target_os="linux", target_arch="x86_64", **request)
                self.assertEqual(result["status"], "refused", request)
            native.assert_not_called()
            vm.assert_not_called()

    def test_no_false_success_for_incomplete_results(self):
        vm = {"backend": "qemu-tcg", "os": "linux", "arch": "x86_64", "qemu_exit_code": 0,
              "fixture": "pass", "configured_guest_mib": 2048}
        for extra in [{"status": "passed"}, {"status": "passed", "guest_exit_code": 42},
                      {"status": "boot_error"}, {"status": "unexpected_success"},
                      {"status": "passed", "guest_exit_code": 0, "qemu_exit_code": 1},
                      {"status": "passed", "guest_exit_code": 0, "backend": "native"},
                      {"status": "passed", "guest_exit_code": 0, "configured_guest_mib": 256},
                      {"status": "passed", "guest_exit_code": 0, "fixture": "fail"}]:
            with patch("rocket._linux_vm") as module:
                module.return_value.run_smoke.return_value = {**vm, **extra}
                r = rocket.run(backend="qemu-tcg", target_os="linux", target_arch="x86_64",
                               fixture="pass", tools=".")
                self.assertEqual((r["status"], rocket.exit_code(r)), ("error", 2), extra)
                self.assertIsNone(r["app_exit_code"])

    def test_reject_partial_and_mismatched_vm_evidence_before_returning_detail(self):
        raw = dict(backend="qemu-tcg", os="linux", arch="x86_64", status="passed", fixture="pass",
                   guest_exit_code=0, qemu_exit_code=0, guest_ram_kib=2_020_832,
                   configured_guest_mib=2048, boot_to_exit_ms=3100)
        with patch("rocket._linux_vm") as module:
            def launch(**changes):
                module.return_value.run_smoke.return_value = {**raw, **changes}
                return rocket.run(backend="qemu-tcg", target_os="linux", target_arch="x86_64",
                                  tools=".", fixture="pass")

            valid = launch()
            self.assertEqual(rocket.exit_code(valid), 0)
            self.assertEqual(rocket.exit_code(dict(valid, app_exit_code=False)), 2)
            self.assertEqual(rocket.exit_code(dict(valid, detail=None)), 2)
            self.assertEqual(rocket.exit_code(dict(valid, status="failed")), 2)
            for change in (dict(qemu_exit_code=False), dict(qemu_exit_code=0.0), dict(qemu_exit_code=1),
                           dict(guest_exit_code=False), dict(boot_to_exit_ms=None),
                           dict(guest_ram_kib=0), dict(boot_to_exit_ms=float("nan")),
                           dict(configured_guest_mib=256, guest_ram_kib=245_000),
                           dict(status="failed", fixture="fail", guest_exit_code=42)):
                with self.subTest(change=change):
                    result = launch(**change)
                    self.assertEqual((result["status"], result["detail"], rocket.exit_code(result)),
                                     ("error", None, 2))
                    json.dumps(result, allow_nan=False)

    def test_native_completion_must_match_the_export_contract(self):
        raw = dict(backend="native", os="linux", arch="x86_64", status="exited",
                   exit_code=0, elapsed_ms=1)
        with patch("rocket._native") as module:
            module.return_value.capabilities.return_value = dict(os="linux", arch="x86_64", available=True)
            for change in (dict(elapsed_ms=None), dict(exit_code=False), dict(isolated=True)):
                module.return_value.run_native.return_value = {**raw, **change}
                result = rocket.run(backend="native", target_os="linux", target_arch="x86_64",
                                    trusted=True, argv=[sys.executable])
                self.assertEqual((result["status"], result["detail"], rocket.exit_code(result)),
                                 ("error", None, 2))

    def test_backend_unavailable_on_originating_request_only(self):
        with patch("rocket._native") as native, patch("rocket._linux_vm") as module:
            module.return_value.run_smoke.side_effect = OSError("example detail")
            r = rocket.run(backend="qemu-tcg", target_os="linux", target_arch="x86_64",
                           fixture="pass", tools=".")
            self.assertEqual((r["status"], r["reason"]), ("error", "backend_error"))
            self.assertNotIn("example detail", json.dumps(r))
            native.assert_not_called()

    def test_empty_directory_is_not_a_verified_cache(self):
        with tempfile.TemporaryDirectory() as t:
            _, r = command("list", "--tools", t)
            self.assertFalse(r["backends"][1]["available"])
            code, r = command(*GUEST, "--tools", t, "--fixture", "pass")
            self.assertEqual((code, r["status"]), (2, "unavailable"))

    def test_cli_explicit_target_and_strict_flags(self):
        for options in [["run"], ["run", "--os", "linux", "--arch", "arm64"],
                        ["run", "--backend", "native", "--arch", "x86_64"],
                        ["run", "--backend", "native", "--os", "linux"],
                        [*NATIVE, "--arch", "arm64"],
                        [*NATIVE, "--trus"], [*GUEST, "--fixture", "other"],
                        [*NATIVE, "--trusted", "not-a-path"],
                        ["list", "--", "not-a-path"]]:
            with self.subTest(args=options):
                code, r = command(*options)
                self.assertEqual((code, r["reason"]), (2, "invalid_arguments"))
                self.assertNotIn("not-a-path", json.dumps(r))


@unittest.skipUnless(rocket._native() and rocket._native().capabilities()["available"],
                     "needs a known native host")
class Native(unittest.TestCase):
    def launch(self, script, *options, extra=()):
        host = rocket._native().capabilities()
        return command("run", "--backend", "native", "--os", host["os"], "--arch", host["arch"],
                       "--trusted", *options, "--", sys.executable, "-I", "-S", "-c", script, *extra)

    def test_literal_app_flags(self):
        code, r = self.launch("import sys;print(sys.argv[1:])", extra=["--help", "--os", "--trusted"])
        self.assertEqual((code, r["status"], r["app_exit_code"]), (0, "passed", 0))
        self.assertIn("['--help', '--os', '--trusted']", r["detail"]["stdout"])
        self.assertEqual(r["mode"], "host_process")

    def test_nonzero_app_exit_not_runner_status(self):
        code, r = self.launch("raise SystemExit(124)")
        self.assertEqual((code, r["status"], r["app_exit_code"]), (1, "failed", 124))

    def test_no_fallback_for_wrong_target(self):
        host = rocket._native().capabilities()
        target = "windows" if host["os"] == "linux" else "linux"
        code, r = command("run", "--backend", "native", "--os", target, "--arch", host["arch"],
                          "--trusted", "--", sys.executable, "-I", "-S", "-c", "print(0)")
        self.assertEqual((code, r["reason"]), (2, "native_target_unavailable"))
        self.assertIsNone(r["detail"])

    def test_timeout_is_not_an_app_exit(self):
        code, r = self.launch("import time; time.sleep(5)", "--timeout", "1")
        self.assertEqual((code, r["status"], r["app_exit_code"]), (124, "timed_out", None))

    def test_log_bound(self):
        code, r = self.launch("print('Rocket')", "--log-bytes", "3")
        self.assertEqual((code, r["detail"]["stdout"], r["detail"]["stdout_truncated"]),
                         (0, "Roc", True))


@unittest.skipUnless(os.environ.get("ROCKET_VM_TEST_TOOLS"), "manual staged VM tools required")
class RealGuest(unittest.TestCase):
    def test_preflight_and_both_real_guest_outcomes(self):
        tools = os.environ["ROCKET_VM_TEST_TOOLS"]
        _, r = command("list", "--tools", tools)
        vm = r["backends"][1]
        self.assertTrue(vm["tools_verified"])
        self.assertFalse(vm["boot_tested"])
        for fixture, mib, expected, exit_code in [("pass", 2048, 0, 0), ("fail", 256, 1, 42)]:
            code, r = command(*GUEST, "--tools", tools, "--fixture", fixture, "--ram-mib", str(mib))
            self.assertEqual(code, expected, r)
            self.assertEqual(r["mode"], "fixture_vm")
            self.assertEqual(r["detail"]["qemu_exit_code"], 0)
            self.assertEqual(r["app_exit_code"], exit_code)
            self.assertEqual(r["detail"]["configured_guest_mib"], mib)
            self.assertIn("ROCKET_APP", r["detail"]["serial_log"])


if __name__ == "__main__":
    unittest.main()
