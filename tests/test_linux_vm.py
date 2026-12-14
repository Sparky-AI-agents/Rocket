"""Offline contract tests; explicitly opt into booting the real Linux guest."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import rocket_linux_vm as vm
from rocket_linux_vm.preparation import IntegrityError, prepare, verified_copy


class RunnerContract(unittest.TestCase):
    nonce = "c0ffee"
    log = (
        "ROCKET_BOOT c0ffee Linux 6.12.117+deb13-cloud-amd64 x86_64 ram_kib=2020828\n"
        "ROCKET_APP c0ffee pass pages=2048\n"
        "ROCKET_EXIT c0ffee code=0\n"
        "[    2.1] reboot: Power down\n"
    )

    def test_success_requires_matching_evidence(self):
        result = vm._evidence(self.log, "pass", self.nonce, 2048)
        self.assertEqual(result["guest_exit_code"], 0)
        self.assertEqual(result["guest_ram_kib"], 2020828)

    def test_incomplete_or_wrong_run_cannot_pass(self):
        for bad in ("", "reboot: Power down", self.log * 2, self.log.replace("ROCKET_APP", ""),
                    self.log.replace("pages=2048", "pages=8"), self.log.replace("2020828", "1"),
                    self.log.replace("Power down", "panic"), self.log.replace("c0ffee", "c0ffef"),
                    self.log.replace("pass", "fail"), self.log.replace("amd64", "s390x"),
                    self.log.replace("code=0", "code=256")):
            with self.subTest(bad=bad):
                self.assertIsNone(vm._evidence(bad, "pass", self.nonce, 2048))
        self.assertIsNone(vm._evidence(self.log, "pass", self.nonce, 1024))

    def test_no_arbitrary_commands_or_limits(self):
        with patch.object(vm, "stage") as stage:
            for opts in ({"fixture": "other"}, {"fixture": ["pass"]}, {"ram_mib": 99999},
                         {"ram_mib": 2048.0}, {"timeout_s": True}, {"timeout_s": 0},
                         {"timeout_s": 121}, {"timeout_s": "30"}):
                with self.subTest(opts=opts):
                    self.assertEqual(vm.run_smoke(".", **opts)["status"], "refused")
            stage.assert_not_called()

    def test_unsupported_host_does_not_start(self):
        with patch.object(vm.platform, "system", return_value="Darwin"), patch.object(vm, "stage") as stage:
            self.assertEqual(vm.run_smoke(".")["reason"], "linux_amd64_required")
            stage.assert_not_called()

    def test_guest_has_no_network_storage_or_management(self):
        argv = vm._arguments(2048, "pass", self.nonce)
        for opt in ("-nic", "-monitor", "-display"):
            self.assertEqual(argv[argv.index(opt) + 1], "none")
        for opt in ("-drive", "-net", "-netdev", "-virtfs", "-fsdev", "-qmp", "-device"):
            self.assertNotIn(opt, argv)
        self.assertIn("-nodefaults", argv)
        self.assertIn("-no-user-config", argv)
        self.assertIn("pc,accel=tcg", argv)
        self.assertEqual(argv[argv.index("-m") + 1], "2048M")

    def test_initramfs_deterministic_and_minimal(self):
        blob = vm.initramfs(b"fixture")
        self.assertEqual(blob, vm.initramfs(b"fixture"))
        self.assertEqual(len(blob) % 4, 0)
        self.assertEqual(blob.count(b"070701"), 4)
        self.assertIn(b"dev/console\0", blob)
        self.assertIn(b"TRAILER!!!\0", blob)

    def test_corrupt_cache_never_runs(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)
            with patch.object(vm.platform, "system", return_value="Linux"), \
                 patch.object(vm.platform, "machine", return_value="x86_64"), \
                 patch.object(vm, "_boot") as boot:
                self.assertEqual(vm.run_smoke(p)["reason"], "missing_or_invalid_tools")
                boot.assert_not_called()
            src = p / "bad"
            src.write_bytes(b"BAD")
            with self.assertRaises(IntegrityError):
                verified_copy(src, p / "copy", 3, hashlib.sha256(b"YES").hexdigest())
            with self.assertRaises(IntegrityError):
                verified_copy(src, p / "copy2", 4, hashlib.sha256(b"BAD").hexdigest())

    def test_local_preparation_fails_closed(self):
        with tempfile.TemporaryDirectory() as t:
            folder = Path(t)
            with patch.object(subprocess, "run") as run:
                with self.assertRaises(FileExistsError):
                    prepare(folder, folder)
                with self.assertRaises(IntegrityError):
                    prepare(folder / "tools", folder)
                self.assertFalse((folder / "tools").exists())
                run.assert_not_called()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux selector and process test")
    def test_noisy_console_is_bounded_and_stopped(self):
        with tempfile.TemporaryDirectory() as t:
            result = vm._boot(t, [sys.executable, "-I", "-S", "-c",
                                  "import os; os.write(1, b'x' * 131072)"], timeout_s=10)
        self.assertEqual(result["status"], "log_overflow")
        self.assertEqual(len(result["serial_log"]), vm._LOG_LIMIT)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux selector and process test")
    def test_silent_process_is_stopped(self):
        with tempfile.TemporaryDirectory() as t:
            result = vm._boot(t, [sys.executable, "-I", "-S", "-c",
                                  "import time; time.sleep(60)"], timeout_s=0.1)
        self.assertEqual(result["status"], "timed_out")
        self.assertNotEqual(result["qemu_exit_code"], 0)

    def test_missing_tools_cli(self):
        with tempfile.TemporaryDirectory() as t:
            p = subprocess.run([sys.executable, "-B", "-m", "rocket_linux_vm", "smoke",
                                "--tools", t], text=True, capture_output=True, timeout=10)
            self.assertEqual(p.returncode, 2)
            self.assertEqual(json.loads(p.stdout)["status"], "unavailable")


@unittest.skipUnless(os.environ.get("ROCKET_VM_TEST_TOOLS"), "supply verified tools to boot a Linux guest")
class RealBoot(unittest.TestCase):
    def launch(self, *args):
        command = [sys.executable, "-B", "-m", "rocket_linux_vm", "smoke",
                   "--tools", os.environ["ROCKET_VM_TEST_TOOLS"], *args]
        p = subprocess.run(command, capture_output=True, text=True, timeout=90)
        return p.returncode, json.loads(p.stdout)

    def test_2g_boot(self):
        code, r = self.launch()
        self.assertEqual((code, r["status"]), (0, "passed"), r)
        self.assertEqual(r["configured_guest_mib"], 2048)
        self.assertEqual(r["guest_exit_code"], 0)
        self.assertEqual(r["qemu_exit_code"], 0)
        self.assertNotIn("error", r["serial_log"].lower())

    def test_256m_failure_is_not_qemu_success(self):
        code, r = self.launch("--fixture", "fail", "--ram-mib", "256")
        self.assertEqual((code, r["status"]), (1, "failed"), r)
        self.assertEqual(r["guest_exit_code"], 42)
        self.assertEqual(r["qemu_exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
