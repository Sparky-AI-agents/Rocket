"""Synthetic result-contract tests. No app execution or virtual machine required."""
import json
import subprocess
import sys
import unittest

from rocket_report import project, summarize


NATIVE = dict(backend="native", os="linux", arch="x86_64", status="exited",
              exit_code=0, elapsed_ms=5.0)
VM = dict(backend="qemu-tcg", os="linux", arch="x86_64", status="passed",
          fixture="pass", guest_exit_code=0, qemu_exit_code=0, configured_guest_mib=2048,
          guest_ram_kib=2_020_832, boot_to_exit_ms=3100)
ARCHIVE = dict(VM, fixture="archive", archive_source_bytes=2_097_152,
               archive_gzip_bytes=40000, archive_crc32="e7c8e9b5", archive_cleaned=True)
DISPATCH = dict(schema="rocket.local.v1", backend="qemu-tcg", os="linux",
                arch="x86_64", mode="fixture_vm", status="passed", detail=VM, app_exit_code=0)
PRIVATE = "private-value-NOT-FOR-REPORTS"


class Evidence(unittest.TestCase):
    def reject(self, raw, **changes):
        for field, values in changes.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    project({**raw, field: value})

    def test_must_have_every_completed_evidence_field(self):
        for raw in (NATIVE, VM, ARCHIVE):
            for field in raw:
                if field in VM and raw is ARCHIVE:
                    continue
                copy = raw.copy()
                del copy[field]
                with self.subTest(field=field), self.assertRaises(ValueError):
                    project(copy)

    def test_native_is_not_a_vm_or_gui_test(self):
        for code in (0, 1, -9, 2**32 - 1):
            result = project(dict(NATIVE, exit_code=code))
            self.assertEqual((result["status"], result["exit_code"]), ("exited", code))
            self.assertEqual((result["mode"], result["isolated"]), ("host_process", False))
        self.reject(NATIVE, isolated=[True, 0], status=["passed", "failed", "refused"],
                    guest_exit_code=[0], qemu_exit_code=[0], os=["unknown"], arch=["unknown"],
                    exit_code=[False, 0.0, None, "0", 2**32, -(2**31)-1])

    def test_cancelled_or_timed_out_exit_zero_is_not_completion(self):
        for started, code in ((True, -9), (True, 0), (False, None)):
            raw = dict(NATIVE, status="cancelled", started=started, exit_code=code)
            self.assertEqual(project(raw)["status"], "cancelled")
            self.reject(raw, started=[not started, int(started), None])
        self.assertEqual(project(dict(NATIVE, status="timed_out"))["status"], "timed_out")

    def test_timing_must_be_finite_and_bounded(self):
        bad = (None, "5", False, -1, 2**53 + 1, float("nan"), float("inf"))
        self.reject(NATIVE, elapsed_ms=bad)
        self.reject(VM, boot_to_exit_ms=bad)

    def test_guest_success_requires_both_integer_exits(self):
        bad = (None, False, 0.0, "0", 1, -1, 256)
        self.reject(VM, guest_exit_code=bad, qemu_exit_code=bad, exit_code=[0],
                    fixture=[None, "fail", "random", "archive"], os=["macos", "windows"],
                    arch=["arm64"], status=["failed", "unexpected_success", "timed_out"])
        self.assertEqual(project(VM)["exit_code"], 0)

    def test_guest_memory_matches_profile(self):
        self.reject(VM, guest_ram_kib=[True, 1, 2**20 - 1, 2**21 + 1, 2.0**21],
                    configured_guest_mib=[True, 2048.0, 256, 1024, 4096])
        for mib in (256, 512, 1024, 2048):
            for kib in (mib * 512, mib * 1024):
                self.assertEqual(project(dict(VM, configured_guest_mib=mib, guest_ram_kib=kib))
                                 ["configured_guest_mib"], mib)

    def test_negative_fixture_never_reports_success(self):
        failed = dict(VM, fixture="fail", status="failed", guest_exit_code=42)
        self.assertEqual(project(failed)["exit_code"], 42)
        self.reject(failed, guest_exit_code=[True, 0, 256, -1], qemu_exit_code=[1, False])
        unexpected = dict(VM, fixture="fail", status="unexpected_success")
        self.assertEqual(project(unexpected)["status"], "unexpected_success")
        self.reject(unexpected, fixture=["pass"], status=["passed", "failed"])

    def test_archive_requires_completed_roundtrip_or_known_failure_stage(self):
        self.assertEqual(project(ARCHIVE)["fixture"], "archive")
        self.reject(ARCHIVE, archive_source_bytes=[None, 2**21 + 1, 2.0**21],
                    archive_gzip_bytes=[18, 2**21, 1024.0], archive_crc32=["wrong"],
                    archive_cleaned=[False, 1, "yes"])
        failed = dict(VM, fixture="archive", status="failed", guest_exit_code=81)
        self.assertEqual(project(failed)["exit_code"], 81)
        self.reject(failed, guest_exit_code=[1, 80, 87])

    def test_preflight_unavailable_is_not_an_exit(self):
        raw = dict(backend="qemu-tcg", os="linux", arch="x86_64", status="unavailable")
        self.assertIsNone(project(raw)["exit_code"])
        self.reject(raw, status=["passed", "failed"], guest_exit_code=[0])

    def test_dispatch_and_detail_must_agree(self):
        self.assertEqual(summarize(DISPATCH), project(VM))
        for change in (dict(status="error"), dict(app_exit_code=False), dict(app_exit_code=0.0),
                       dict(os="windows"), dict(backend="native"), dict(arch="arm64"),
                       dict(mode="host_process"), dict(schema="unknown"), dict(detail=None),
                       dict(detail=dict(VM, qemu_exit_code=False))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                summarize({**DISPATCH, **change})
        for bad in (None, [], {}, project(VM), {**VM, "detail": VM}):
            with self.assertRaises(ValueError):
                summarize(bad)

    def test_enveloped_host_verdict_reduced_to_process_exit(self):
        wrapper = dict(DISPATCH, backend="native", mode="host_process", detail=NATIVE)
        self.assertEqual(summarize(wrapper)["status"], "exited")
        self.assertEqual(summarize(dict(wrapper, status="timed_out", app_exit_code=None,
                                       detail=dict(NATIVE, status="timed_out")))["status"], "timed_out")
        with self.assertRaises(ValueError):
            summarize(dict(wrapper, detail=dict(NATIVE, status="timed_out")))

    def test_free_text_never_exported(self):
        extras = dict(stdout=PRIVATE, stderr=PRIVATE, serial_log=PRIVATE, argv=[PRIVATE],
                      executable=PRIVATE, cwd=PRIVATE, reason=PRIVATE, other={"notes": PRIVATE})
        for raw in (VM, NATIVE, ARCHIVE):
            self.assertEqual(project(dict(raw, **extras)), project(raw))
        result = summarize(dict(DISPATCH, **extras, detail=dict(VM, **extras)))
        self.assertNotIn(PRIVATE, json.dumps(result))


class ReportCLI(unittest.TestCase):
    def cli(self, payload, *args, code=0):
        proc = subprocess.run([sys.executable, "-B", "-m", "rocket_report", *args],
                              input=payload, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, code)
        self.assertEqual(proc.stderr, b"")
        self.assertNotIn(PRIVATE.encode(), proc.stdout)
        return json.loads(proc.stdout)

    def test_cli_valid_report_is_not_app_success(self):
        raw = dict(VM, fixture="fail", status="failed", guest_exit_code=42, serial_log=PRIVATE)
        self.assertEqual(self.cli(json.dumps(raw).encode()), project(raw))

    def test_cli_bad_input_does_not_echo(self):
        valid = json.dumps(dict(VM, serial_log=PRIVATE)).encode()
        for bad in (b"not JSON", b"\xff", valid * 2, valid[:-1] + b',"qemu_exit_code":0}',
                    valid[:-1] + b',"extra":NaN}', valid[:-1] + b',"extra":1e999}',
                    valid[:-1] + b',"extra":1234567890123456789012}', b"[" * 2000):
            self.assertEqual(self.cli(bad, code=2), {"error": "invalid_evidence"})
        for flag in (PRIVATE, "--help=" + PRIVATE):
            self.assertEqual(self.cli(valid, flag, code=2), {"error": "invalid_evidence"})

    def test_cli_payload_bound(self):
        from rocket_report import _MAX_BYTES
        valid = json.dumps(VM).encode()
        self.assertEqual(self.cli(valid.ljust(_MAX_BYTES + 1), code=2), {"error": "invalid_evidence"})


if __name__ == "__main__":
    unittest.main()
