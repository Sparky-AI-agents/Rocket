"""Pure measurement contracts; no optional backend, network or VM required."""
import contextlib
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

import rocket_metrics as metrics


class Metrics(unittest.TestCase):
    def test_median_and_nearest_rank(self):
        result = metrics.summary([5, 1, 3, 7])
        self.assertEqual(result, {"count": 4, "min": 1, "max": 7, "p50": 4, "p95": 7})
        self.assertEqual(metrics.summary(list(range(1, 21)))["p95"], 19)
        self.assertEqual(metrics.summary(list(range(1, 22)))["p95"], 20)
        self.assertEqual(metrics.summary([1])["p50"], 1)

    def test_reject_non_measurements(self):
        for values in ([], [None], [False], [-1], [math.inf], [math.nan], ["0"]):
            with self.assertRaises(metrics.MeasurementError):
                metrics.summary(values)

    def test_exclude_warmup_without_losing_raw(self):
        calls = iter((500, 3, 7))
        result = metrics._measure(lambda: {"ms": next(calls)}, 2)
        self.assertEqual(result["warmup_excluded"], {"ms": 500})
        self.assertEqual(result["runs"], [{"ms": 3}, {"ms": 7}])
        self.assertEqual(result["summary"]["ms"]["p50"], 5)

    def test_unavailable_rss_is_not_zero_or_partial_summary(self):
        calls = iter((500, None, 3))
        value = metrics._measure(lambda: {"qemu_sampled_peak_rss_kib": next(calls)}, 2)
        self.assertIsNone(value["summary"]["qemu_sampled_peak_rss_kib"])
        self.assertIsNone(value["runs"][0]["qemu_sampled_peak_rss_kib"])

    def test_fixed_vm_budget(self):
        for args in [
            ["vm", "--tools", ".", "--sizes", "256,256"],
            ["vm", "--tools", ".", "--sizes", "0"],
            ["vm", "--tools", ".", "--runs", "10", "--sizes", "512,1024"],
            ["vm", "--tools", ".", "--runs", "0"],
            ["vm", "--tools", ".", "--tools=."],
            ["vm", "--tools", ".", "--download"],
            ["native", "--runs", "51"],
            ["native", "--runs", "1", "extra-program"],
            ["prepare-offline", "--download"], ["prepare-offline", "--pack", "."],
        ]:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
                metrics._parse(args)
            self.assertEqual(stop.exception.code, 2)
        self.assertEqual(metrics._parse(
            ["vm", "--tools", ".", "--runs", "4", "--sizes", "256,512,1024,2048"]
        ).sizes, metrics.SIZES)

    def test_bounded_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(metrics._local(tmp), Path(tmp).resolve())
            for arg in ("", "x" * 1025, "a\x00b", str(Path(tmp) / "missing")):
                with self.assertRaises(metrics.MeasurementError):
                    metrics._local(arg)

    def fake_vm(self, **changes):
        row = {"backend": "qemu-tcg", "os": "linux", "arch": "x86_64", "vcpu": 1,
               "fixture": "pass", "status": "passed", "configured_guest_mib": 256,
               "guest_ram_kib": 243456, "guest_exit_code": 0, "qemu_exit_code": 0,
               "boot_to_exit_ms": 2450.5, "qemu_sampled_peak_rss_kib": 140215,
               "serial_log": "not part of output"}
        row.update(changes)
        backend = types.SimpleNamespace(run_smoke=Mock(return_value=row))
        with patch.dict(sys.modules, rocket_linux_vm=backend), patch.object(
                metrics.time, "perf_counter_ns", side_effect=[0, 3_000_000_000]):
            result = metrics._guest(Path("."), 256)
        backend.run_smoke.assert_called_once_with(Path("."), fixture="pass", ram_mib=256,
                                                  timeout_s=30)
        return result

    def test_guest_metrics_are_distinct(self):
        self.assertEqual(self.fake_vm(), {"qemu_launch_to_exit_ms": 2450.5,
            "guest_reported_ram_kib": 243456, "qemu_sampled_peak_rss_kib": 140215,
            "fixture_call_ms": 3000.0})

    def test_guest_pass_requires_both_exit_codes_and_valid_scope(self):
        for key, value in (("guest_exit_code", 42), ("qemu_exit_code", None),
                           ("qemu_exit_code", False), ("guest_exit_code", True),
                           ("configured_guest_mib", 512), ("guest_ram_kib", 0),
                           ("status", "unavailable"), ("fixture", "fail"),
                           ("boot_to_exit_ms", math.nan), ("boot_to_exit_ms", 4000),
                           ("qemu_sampled_peak_rss_kib", 0)):
            with self.subTest(key=key, value=value), self.assertRaises(metrics.MeasurementError):
                self.fake_vm(**{key: value})

    def test_native_not_just_exit_zero(self):
        backend = types.SimpleNamespace(run_native=Mock(return_value={
            "status": "exited", "exit_code": 0, "stdout": "wrong\n", "stderr": "",
            "backend": "native", "os": "linux", "isolated": False, "streams_closed": True,
            "stdout_truncated": False, "stderr_truncated": False, "elapsed_ms": 2,
        }))
        with patch.dict(sys.modules, rocket_native=backend):
            with self.assertRaises(metrics.MeasurementError):
                metrics._native()
            backend.run_native.return_value["stdout"] = "rocket-native-ok\n"
            self.assertEqual(metrics._native(), {"native_launch_to_exit_ms": 2})
        self.assertEqual(backend.run_native.call_args.args[0][1:4], ["-I", "-S", "-c"])

    def _cli(self, *args):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = metrics.main(args)
        return code, json.loads(stream.getvalue())

    def test_no_unintended_cross_platform_execution(self):
        with patch.object(sys, "platform", "darwin"), patch.object(metrics, "_native") as launch:
            code, packet = self._cli("native")
        self.assertEqual((code, packet["reason"]), (2, "linux_required"))
        launch.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "Linux RSS semantics")
    def test_missing_optional_module(self):
        with patch.dict(sys.modules, rocket_linux_vm=None):
            code, packet = self._cli("vm", "--tools", ".")
        self.assertEqual((code, packet["reason"]), (2, "backend_missing"))

    @unittest.skipUnless(sys.platform == "linux", "Linux RSS semantics")
    def test_failure_mid_run_no_result_or_log_leak(self):
        with patch.object(metrics, "_native",
                          side_effect=[{"ms": 3}, {"ms": 4}, OSError("private location")]):
            code, packet = self._cli("native", "--runs", "2")
        self.assertEqual(code, 2)
        self.assertEqual(packet, {"schema": "rocket.metrics.v1", "status": "incomplete",
                                  "reason": "measurement_unavailable"})

    @unittest.skipUnless(sys.platform == "linux", "Linux RSS semantics")
    def test_offline_preparation_no_null_packages_or_guest_boot(self):
        fake = types.SimpleNamespace(prepare=Mock())
        with patch.dict(sys.modules, {"rocket_linux_vm.preparation": fake}), patch.object(
                metrics, "_guest") as launch:
            code, packet = self._cli("prepare-offline", "--packages", ".")
            self.assertEqual(code, 0)
            self.assertEqual(fake.prepare.call_args.args[1], Path.cwd())
            self.assertIn("offline_prepare_ms", packet)
            self.assertNotIn("guests", packet)
            fake.prepare.side_effect = subprocess.TimeoutExpired("private location", 1)
            code, packet = self._cli("prepare-offline", "--packages", ".")
            self.assertEqual(code, 2)
            self.assertNotIn("private location", str(packet))
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
