"""Native source benchmark must measure only its fixed, verified Linux samples."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

from tools import measure_native as bench

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "measure_native.py"


def command(*args):
    return subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *args],
                          capture_output=True, timeout=30)


class MeasurementTests(unittest.TestCase):
    def test_refuses_custom_commands_and_bad_limits(self):
        for args in (("--runs", "0"), ("--runs", "51"), ("--runs=2", "--runs", "3"),
                     ("--ru", "1"), ("--runs", "1", "--", "/tmp/another-app")):
            with self.subTest(args=args):
                result = command(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")

    @unittest.skipUnless(sys.platform == "linux", "fixed Linux fixtures")
    def test_checks_complete_exact_evidence(self):
        from rocket import run
        from rocket_native import capabilities

        arch = capabilities()["arch"]
        good = run(backend="native", target_os="linux", target_arch=arch, trusted=True,
                   argv=bench.CASES["python"][0], log_bytes=257)
        bench._check(good, "python", arch)
        for key, value in (("isolated", True), ("exit_code", 1), ("streams_closed", False),
                           ("stderr_bytes", False), ("stdout_bytes", 19), ("stdout", ""),
                           ("stdout_truncated", True), ("stderr_truncated", None)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                bench._check({**good, "detail": {**good["detail"], key: value}}, "python", arch)

    @unittest.skipUnless(sys.platform == "linux" and Path("/usr/bin/printf").is_file(),
                         "fixed Linux fixtures")
    def test_real_warm_and_fresh_samples(self):
        result = command("--runs", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        stats = json.loads(result.stdout)
        self.assertEqual(stats["schema"], "rocket.native_timing.v1")
        self.assertEqual(set(stats["cases"]), {f"{mode}/{case}" for mode in ("warm_api", "fresh_cli")
                                               for case in ("printf", "python", "dual_4mib")})
        for row in stats["cases"].values():
            self.assertEqual(len(row["runs_ms"]), 1)
            self.assertGreater(row["warmup_ms"], 0)
            self.assertEqual(row["runs_ms"][0], row["summary_ms"]["p50"])
            self.assertEqual(row["summary_ms"]["count"], 1)
        self.assertGreater(stats["controller_peak_kib"], 0)
        self.assertGreater(stats["largest_waited_native_child_peak_kib"], 0)
        self.assertGreaterEqual(stats["largest_waited_child_including_cli_peak_kib"],
                                stats["largest_waited_native_child_peak_kib"])
        self.assertNotIn(str(SCRIPT.parent.parent).encode(), result.stdout)
        self.assertNotIn(b"Rocket ready!", result.stdout)
