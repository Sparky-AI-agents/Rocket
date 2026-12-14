"""Contract tests and opt-in full guest execution for Rocket's gzip round trip."""
import binascii
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import rocket_linux_vm as vm


class ArchiveTests(unittest.TestCase):
    nonce = "123456789abcdef012345678"
    log = (
        f"ROCKET_BOOT {nonce} Linux {vm.KERNEL[8:]} x86_64 ram_kib=2020832\n"
        f"ROCKET_APP {nonce} archive bytes=2097152 gzip_bytes=119009 crc32=e7c8e9b5 cleaned=1\n"
        f"ROCKET_EXIT {nonce} code=0\n"
        "[    2.0] reboot: Power down\n"
    )

    def test_golden_crc_matches_independently_generated_records(self):
        crc = 0
        for i in range(16384):
            text = (f"record={i:05d} region={i % 5} status={200 if i % 7 else 404} "
                    f"path=/offline/fixture/{i % 256:03d}")
            crc = binascii.crc32(text.encode("ascii").ljust(127, b" ") + b"\n", crc)
        evidence = vm._evidence(self.log, "archive", self.nonce, 2048)
        self.assertEqual(evidence["archive_crc32"], f"{crc:08x}")
        self.assertEqual(evidence["archive_source_bytes"], 16384 * 128)
        self.assertEqual(evidence["archive_gzip_bytes"], 119009)
        self.assertTrue(evidence["archive_cleaned"])

    def test_fail_closed_on_invalid_archive_proof(self):
        for wrong in (
            self.log.replace("e7c8e9b5", "a0b1ccdd"),
            self.log.replace("2097152", "1048576"),
            self.log.replace("119009", "0"),
            self.log.replace("119009", "2097152"),
            self.log.replace("119009", "8"),
            self.log.replace("cleaned=1", "cleaned=0"),
            self.log.replace("code=0", "code=83"),
            self.log.replace("archive", "pass"),
            self.log.replace("Power down", "partial"),
        ):
            with self.subTest(wrong=wrong):
                self.assertIsNone(vm._evidence(wrong, "archive", self.nonce, 2048))
        self.assertIsNone(vm._evidence(self.log, "pass", self.nonce, 2048))

    def test_error_must_match_nonzero_stage(self):
        error = self.log.replace(
            "bytes=2097152 gzip_bytes=119009 crc32=e7c8e9b5 cleaned=1", "error=86"
        )
        self.assertIsNone(vm._evidence(error, "archive", self.nonce, 2048))
        error = error.replace("code=0", "code=86")
        evidence = vm._evidence(error, "archive", self.nonce, 2048)
        self.assertEqual(evidence["guest_exit_code"], 86)
        self.assertNotIn("archive_cleaned", evidence)
        self.assertIsNone(vm._evidence(error.replace("=86", "=87"), "archive", self.nonce, 2048))

    def test_separate_guest_binary_only_when_requested(self):
        minimal = vm.initramfs(b"init")
        extended = vm.initramfs(b"init", archive_app=b"zlib fixture")
        self.assertNotIn(b"archive\x00", minimal)
        self.assertIn(b"archive\x00", extended)
        self.assertIn(b"zlib fixture", extended)
        self.assertEqual(extended.count(b"070701"), 5)
        self.assertEqual(len(extended) % 4, 0)

    def test_missing_static_dependency_never_starts_guest_or_falls_back(self):
        commands = []

        def fake_compile(argv, **kwargs):
            commands.append(argv)
            if "-lz" in argv:
                raise subprocess.CalledProcessError(1, argv)
            (kwargs["cwd"] / "init").write_bytes(b"fixture")

        with patch.object(vm.platform, "system", return_value="Linux"), \
                patch.object(vm.platform, "machine", return_value="x86_64"), \
                patch.object(vm, "stage"), patch.object(vm.subprocess, "run", fake_compile), \
                patch.object(vm, "_boot") as boot:
            result = vm.run_smoke(Path("."), fixture="archive")
            self.assertEqual((result["status"], result["reason"]), ("unavailable", "archive_compile_failed"))
            self.assertEqual(len(commands), 2)
            self.assertNotIn("-lz", commands[0])
            self.assertIn("-lz", commands[1])
            boot.assert_not_called()

    def test_new_fixture_does_not_change_qemu_attachments(self):
        original = vm._arguments(256, "pass", self.nonce)
        archive = vm._arguments(256, "archive", self.nonce)
        self.assertEqual(archive[:-1], original[:-1])
        self.assertEqual(archive[-1], original[-1].replace("pass", "archive"))

    def test_unknown_archive_variants_do_not_start(self):
        with patch.object(vm, "stage") as stage:
            for value in ("archive:sample", "archive ", "Archive", "gzip"):
                self.assertEqual(vm.run_smoke(".", fixture=value)["status"], "refused")
            stage.assert_not_called()


@unittest.skipUnless(os.environ.get("ROCKET_ARCHIVE_VM_TEST_TOOLS"), "opt into guest archive tests")
class RealArchiveTests(unittest.TestCase):
    def run_fixture(self, ram):
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "rocket_linux_vm", "smoke", "--fixture", "archive",
                 "--tools", os.environ["ROCKET_ARCHIVE_VM_TEST_TOOLS"], "--ram-mib", str(ram)],
                env={**os.environ, "TMPDIR": temp}, text=True, capture_output=True, timeout=100,
            )
            self.assertEqual(list(Path(temp).iterdir()), [])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "passed")
        self.assertEqual(payload["fixture"], "archive")
        self.assertEqual(payload["configured_guest_mib"], ram)
        self.assertEqual(payload["guest_exit_code"], 0)
        self.assertEqual(payload["qemu_exit_code"], 0)
        self.assertTrue(payload["archive_cleaned"])
        self.assertEqual(payload["archive_source_bytes"], 2_097_152)
        self.assertLess(payload["archive_gzip_bytes"], payload["archive_source_bytes"])
        self.assertEqual(payload["archive_crc32"], "e7c8e9b5")

    def test_256_mib(self):
        self.run_fixture(256)

    def test_2048_mib(self):
        self.run_fixture(2048)


if __name__ == "__main__":
    unittest.main()
