"""Admission and driver contract tests. No test silently executes an .exe or Wine."""

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import rocket_wine as wine
from rocket_wine import _inside, __main__ as cli


def image(*, machine=0x8664, flags=0x22, subsystem=2, sections=1, entry=0x1000,
          size=0x200, raw_start=0x200, attrs=0x60000020, managed=False):
    data = bytearray(1024)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 128)
    struct.pack_into("<4sHH12xHH", data, 128, b"PE\0\0", machine, sections, 240, flags)
    struct.pack_into("<H", data, 152, 0x20B)
    struct.pack_into("<I", data, 152 + 16, entry)
    struct.pack_into("<H", data, 152 + 68, subsystem)
    struct.pack_into("<I", data, 152 + 108, 16)
    if managed:
        struct.pack_into("<II", data, 152 + 112 + 14 * 8, 100, 8)
    struct.pack_into("<III12xI", data, 152 + 240 + 12, 0x1000, size, raw_start, attrs)
    return bytes(data)


def report(records, **kwargs):
    result = dict(status="exited", exit_code=0, streams_closed=True, stdout_truncated=False,
                  stdout=json.dumps(records), stderr="not public", elapsed_ms=12.03)
    return {**result, **kwargs}


class Admission(unittest.TestCase):
    def test_missing_or_inexact_trust_never_probes_or_reads(self):
        with patch.object(wine, "capabilities") as inventory, patch.object(wine, "_snapshot") as read:
            for value in (None, 0, 1, "true", False):
                result = wine.run_wine("/private.exe", sha256="0"*64, trust_local_build=value)
                self.assertEqual(result["reason"], "trust_required")
            inventory.assert_not_called()
            read.assert_not_called()

    def test_limits_before_discovery(self):
        with patch.object(wine, "capabilities") as inventory:
            for bad in ({"sha256": "f"*63}, {"sha256": "A"*64}, {"sha256": None},
                        {"timeout_s": True}, {"timeout_s": 121}, {"timeout_s": 0},
                        {"repeats": 0}, {"repeats": 11}, {"repeats": 2.0},
                        {"expect_window_probe": 1}):
                result = wine.run_wine(None, **{"trust_local_build": True, "sha256": "0"*64, **bad})
                self.assertEqual(result["status"], "refused")
            inventory.assert_not_called()

    def test_doctor_does_not_launch_or_assume_runtime(self):
        with patch.object(wine, "_host_ok", return_value=True), patch.object(wine, "run_native") as run:
            with patch.object(Path, "is_file", return_value=False):
                state = wine.capabilities()
                self.assertIn("wine64", state["missing"])
                self.assertIn("bwrap", state["missing"])
                self.assertIn("Xvfb", state["missing"])
                self.assertEqual(state["status"], "unavailable")
            with patch.object(Path, "is_file", return_value=True), patch.object(os, "access", return_value=True):
                state = wine.capabilities()
                self.assertEqual(state["status"], "candidate")
                self.assertFalse(state["window_receipt"])
                self.assertFalse(state["namespace_verified"])
                self.assertFalse(state["vm_verified"])
            run.assert_not_called()

    def test_wrong_host_never_falls_back(self):
        with patch.object(wine, "_host_ok", return_value=False), patch.object(wine, "run_native") as run:
            result = wine.run_wine("/build.exe", sha256="0"*64, trust_local_build=True)
            self.assertEqual(result["reason"], "linux_x86_64_required")
            run.assert_not_called()

    def test_duplicate_or_unknown_options_do_not_log_paths(self):
        for tail in (["--trust-local-build", "--trust-local-build"], ["--sha256=x"],
                     ["--timeout", "abc"], ["--trust"], ["--", "argument"]):
            with self.subTest(tail=tail), patch.object(cli, "run_wine") as run:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = cli.main(["run", "--app", "/private-name.exe", "--sha256", "a"*64, *tail])
                self.assertEqual(rc, 2)
                self.assertNotIn("private-name", out.getvalue())
                self.assertEqual(json.loads(out.getvalue())["status"], "refused")
                run.assert_not_called()

    def test_real_cli_refuses_no_consent(self):
        cmd = [sys.executable, "-B", "-m", "rocket_wine", "run", "--app",
               "/not-for-logs.exe", "--sha256", "e"*64]
        p = subprocess.run(cmd, cwd=Path(__file__).resolve().parents[1], timeout=15,
                           capture_output=True, text=True, check=False)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["reason"], "trust_required")
        self.assertNotIn("not-for-logs", p.stdout + p.stderr)


class Headers(unittest.TestCase):
    def test_gui_only(self):
        wine._check_image(image())
        for invalid in (image(subsystem=3), image(flags=0x2002), image(flags=0x1002),
                        image(flags=0), image(machine=0x14c), image(machine=0xaa64),
                        image(managed=True), image(sections=97), image(sections=0)):
            with self.assertRaises(wine._Refused):
                wine._check_image(invalid)

    def test_entry_and_extent(self):
        for invalid in (image(entry=0), image(entry=0x1200), image(attrs=0x40000000),
                        image(raw_start=0), image(size=0xffffffff), image(raw_start=0xffffffff)):
            with self.assertRaises(wine._Refused):
                wine._check_image(invalid)

    def test_every_truncation_rejected(self):
        data = image()
        for n in range(len(data)):
            with self.assertRaises(wine._Refused):
                wine._check_image(data[:n])


@unittest.skipUnless(sys.platform == "linux", "Linux file admission")
class Staging(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.path = self.folder / "private build.exe"
        self.path.write_bytes(image())
        self.path.chmod(0o600)
        self.digest = hashlib.sha256(image()).hexdigest()

    def test_sha_mismatch_and_symlink(self):
        self.assertEqual(wine._snapshot(self.path, self.digest), image())
        with self.assertRaisesRegex(wine._Refused, "sha256_mismatch"):
            wine._snapshot(self.path, "f"*64)
        link = self.folder / "link.exe"
        link.symlink_to(self.path)
        for p in (link, Path("relative.exe"), self.path.with_suffix(".dll")):
            with self.assertRaises(wine._Refused):
                wine._snapshot(p, self.digest)

    def test_ineligible_files_refused_before_opening(self):
        fifo = self.folder / "pipe.exe"
        os.mkfifo(fifo)
        with patch.object(wine.os, "open") as opened:
            for mode in (0o660, 0o602, 0o4700, 0o2700):
                self.path.chmod(mode)
                with self.assertRaises(wine._Refused):
                    wine._snapshot(self.path, self.digest)
            with self.assertRaises(wine._Refused):
                wine._snapshot(fifo, self.digest)
            self.path.chmod(0o600)
            self.path.write_bytes(b"")
            with self.assertRaisesRegex(wine._Refused, "app_size"):
                wine._snapshot(self.path, self.digest)
            with self.path.open("wb") as fp:
                fp.truncate(wine.MAX_BYTES + 1)
            with self.assertRaisesRegex(wine._Refused, "app_size"):
                wine._snapshot(self.path, self.digest)
            opened.assert_not_called()

    def test_snapshot_race(self):
        original = os.open

        def replaced(path, flags):
            path.rename(self.folder / "old.exe")
            path.write_bytes(image())
            return original(path, flags)

        with patch.object(wine.os, "open", side_effect=replaced):
            with self.assertRaisesRegex(wine._Refused, "app_changed"):
                wine._snapshot(self.path, self.digest)

    def test_staged_snapshot_is_the_only_app_input(self):
        staged = []

        def inspect(args, **kwargs):
            self.assertEqual(args[0], "/usr/bin/bwrap")
            for key in ("--clearenv", "--unshare-net", "--unshare-user", "--unshare-pid",
                        "--unshare-ipc", "--die-with-parent", "/usr/bin/xvfb-run"):
                self.assertIn(key, args)
            for key in ("--bind", "--share-net", "--dev-bind", "--bind-try",
                        "/tmp/.X11-unix", "/home", "/root", "/etc", str(self.path)):
                self.assertNotIn(key, args)
            self.assertNotIn("must-not-leak", " ".join(args))
            self.assertIn("/tmp/prefix", args)
            self.assertEqual(args[-2:], ["2", "probe"])
            self.assertEqual(kwargs["target_os"], "linux")
            self.assertEqual(kwargs["log_bytes"], 4096)
            self.assertTrue(kwargs["trusted"])
            self.path.write_bytes(b"replaced after snapshot")
            app = Path(args[args.index("/rocket/app.exe") - 1])
            self.assertEqual(app.read_bytes(), image())
            staged.append(app)
            return report([[0, 5_000_000, True], [0, 3_000_000, True]])

        with patch.dict(os.environ, {"DISPLAY": "must-not-leak", "WINEPREFIX": "must-not-leak"}), \
                patch.object(wine, "capabilities", return_value={"status": "candidate"}), \
                patch.object(wine, "run_native", side_effect=inspect):
            result = wine.run_wine(self.path, sha256=self.digest, trust_local_build=True,
                                   repeats=2, expect_window_probe=True)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["cold_ms"], 5.0)
        self.assertEqual(result["warm_ms"], [3.0])
        self.assertFalse(result["vm_verified"])
        self.assertFalse(staged[0].exists())
        self.assertNotIn("private build", str(result))
        self.assertNotIn("not public", str(result))

    def test_no_execution_on_failed_admission(self):
        with patch.object(wine, "capabilities", return_value={"status": "candidate"}), \
                patch.object(wine, "run_native") as run:
            self.assertEqual(wine.run_wine(self.path, sha256="0"*64, trust_local_build=True)
                             ["reason"], "sha256_mismatch")
            self.assertEqual(wine.run_wine(None, sha256="0"*64, trust_local_build=True)
                             ["reason"], "invalid_path")
            run.assert_not_called()


class Reports(unittest.TestCase):
    def test_no_success_by_exit_code_for_window_probe(self):
        self.assertEqual(wine._decode(report([[0, 1, False]]), 1, True)["status"], "failed")
        self.assertEqual(wine._decode(report([[0, 1, False]]), 1, False)["status"], "exited")
        self.assertEqual(wine._decode(report([[7, 1, False]]), 1, True)["exit_code"], 7)

    def test_failed_namespace_and_timeout(self):
        self.assertEqual(wine._decode({"status": "timed_out"}, 1, False)["status"], "timed_out")
        for invalid in (report([], exit_code=1), report([], streams_closed=False),
                        report([], stdout_truncated=True), {"status": "launch_error"}):
            self.assertEqual(wine._decode(invalid, 1, True)["status"], "launch_error")

    def test_fail_closed_on_malformed_records(self):
        for data in ([], {}, 1, None, [[True, 1, True]], [[0, True, True]],
                     [[0, -1, True]], [[0, 120_000_000_001, True]], [[0, 1, 1]],
                     [[0, 1, True], [0, 1, True]], [[-1, 1, False]], [[256, 1, True]]):
            self.assertEqual(wine._decode(report(data), 1, True)["status"], "launch_error")
        self.assertEqual(wine._decode(report([[0, 1, True]]), 2, True)["status"], "launch_error")
        self.assertEqual(wine._decode(report([[0, 1, True]]), 1, False)["status"], "launch_error")
        self.assertEqual(wine._decode(report([[1, 1, False], [0, 1, True]]), 2, True)
                         ["status"], "launch_error")
        self.assertEqual(wine._decode(report([], stdout="invalid"), 1, True)["status"], "launch_error")

    def test_fresh_window_evidence_only(self):
        token = "1" * 24
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "receipt"
            with patch.object(_inside, "_RECEIPT", path):
                self.assertFalse(_inside._window_receipt(token))
                for body in ("2"*24 + "\nvisible\nclosed\n", token + "\nclosed\nvisible\n",
                             token + "\nvisible\n", token + "\nvisible\nclosed\nextra"):
                    path.write_text(body, encoding="ascii", newline="")
                    self.assertFalse(_inside._window_receipt(token))
                path.write_text(token + "\nvisible\nclosed\n", encoding="ascii", newline="")
                self.assertTrue(_inside._window_receipt(token))
                self.assertFalse(path.exists())
                self.assertFalse(_inside._window_receipt(token))

    def test_driver_uses_fixed_argv_and_stops_on_failure(self):
        tokens = []

        def child(argv, **options):
            self.assertEqual(argv, ["/usr/lib/wine/wine64", "/rocket/app.exe"])
            self.assertIs(options["stdout"], subprocess.DEVNULL)
            self.assertIs(options["stderr"], subprocess.DEVNULL)
            tokens.append(options["env"]["ROCKET_PROBE_TOKEN"])
            return subprocess.CompletedProcess(argv, 0 if len(tokens) == 1 else 17)

        with patch.object(_inside.subprocess, "run", side_effect=child), \
                patch.object(_inside, "_window_receipt", return_value=True):
            rows = _inside._run(5, True)
        self.assertEqual(len(rows), 2)
        self.assertEqual([r[0] for r in rows], [0, 17])
        self.assertEqual([r[2] for r in rows], [True, False])
        self.assertNotEqual(tokens[0], tokens[1])
