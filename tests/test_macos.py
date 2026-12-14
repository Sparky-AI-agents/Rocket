"""The fixtures here are inert header bytes, not executable Apple programs."""

import json
import os
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import rocket_macos as mac


ARM = 0x0100000C
INTEL = 0x01000007


def thin(cpu=ARM, kind=2):
    return struct.pack("<8I", 0xFEEDFACF, cpu, 0, kind, 0, 0, 0, 0)


def fat(*, large=False, second=INTEL, offset=160):
    record = ">IIQQII" if large else ">IIIII"
    header = struct.pack(">II", 0xCAFEBABF if large else 0xCAFEBABE, 2)
    for cpu, start in ((ARM, 128), (second, offset)):
        header += struct.pack(record, cpu, 0, start, 32, 0, *([0] if large else []))
    return header.ljust(128, b"\x00") + thin() + thin(INTEL)


def cli(*args):
    p = subprocess.run([sys.executable, "-B", "-m", "rocket_macos", *args],
                       capture_output=True, text=True, timeout=15)
    return p.returncode, json.loads(p.stdout)


@unittest.skipUnless(os.name == "posix", "POSIX bundle file checks")
class Inspect(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve() / "Renamed Developer App.app"
        self.entry = self.root / "Contents" / "MacOS" / "Test App"
        self.info = self.root / "Contents" / "Info.plist"
        self.entry.parent.mkdir(parents=True)
        self.entry.write_bytes(thin())
        self.entry.chmod(0o755)
        self.put()

    def put(self, *, fmt=plistlib.FMT_XML, **updates):
        base = {"CFBundleIdentifier": "dev.rocket.example", "CFBundlePackageType": "APPL",
                "CFBundleExecutable": self.entry.name}
        self.info.write_bytes(plistlib.dumps({**base, **updates}, fmt=fmt))

    def rejects(self, msg):
        with self.assertRaisesRegex(mac.Refusal, msg):
            mac.inspect_app(self.root)

    def test_cli_uses_metadata_not_bundle_directory_name(self):
        code, result = cli("inspect", str(self.root))
        self.assertEqual(code, 0)
        self.assertEqual(result["executable"], self.entry.name)
        self.assertEqual(result["bundle_id"], "dev.rocket.example")
        self.assertFalse(result["launched"])

    def test_no_execution_for_metadata(self):
        with patch.object(mac, "run_native") as run, patch.object(mac, "_tool") as tool:
            self.put(fmt=plistlib.FMT_BINARY)
            self.assertEqual(mac.inspect_app(self.root)["architectures"], ["arm64"])
            run.assert_not_called()
            tool.assert_not_called()

    def test_intel_slice(self):
        self.entry.write_bytes(thin(INTEL))
        self.assertEqual(mac.inspect_app(self.root)["architectures"], ["x86_64"])

    def test_universal_32_and_64_bit_tables(self):
        for large in (False, True):
            with self.subTest(large=large):
                self.entry.write_bytes(fat(large=large))
                self.assertEqual(mac.inspect_app(self.root)["architectures"], ["arm64", "x86_64"])

    def test_invalid_slice_refused(self):
        self.entry.write_bytes(fat(second=ARM))
        self.rejects("inconsistent_slice")
        self.entry.write_bytes(fat(offset=150))
        self.rejects("invalid_slice_range")
        self.entry.write_bytes(fat(offset=181))
        self.rejects("invalid_slice_range")

    def test_unknown_cpu_and_file_type(self):
        for data in (b"", b"not a Mach-O image", thin(kind=6), thin(cpu=0)):
            self.entry.write_bytes(data)
            with self.assertRaises(mac.Refusal):
                mac.inspect_app(self.root)

    def test_reject_missing_execute_bit(self):
        self.entry.chmod(0o644)
        self.rejects("missing_execute_bit")

    def test_reject_bad_bundle_metadata(self):
        self.put(CFBundlePackageType="BNDL")
        self.rejects("not_application")
        self.put(CFBundleIdentifier="invalid\nidentifier")
        self.rejects("invalid_identifier")
        self.info.write_bytes(b"<plist>")
        self.rejects("invalid_plist")
        self.info.write_bytes(b"x" * (2 ** 20 + 1))
        self.rejects("plist_too_large")

    def test_reject_unexpected_entry_names(self):
        for bad in ("", ".", "..", "/tmp/no", "../no", "folder/a", "folder\\b", "a:b",
                    "bad\nname", 42, ["a"]):
            self.put(CFBundleExecutable=bad)
            self.rejects("invalid_entrypoint")

    def test_reject_relative_path_or_other_extension(self):
        for path in (Path("Relative.app"), Path("/tmp/A.dmg"), Path("/tmp/../A.app")):
            with self.assertRaises(mac.Refusal):
                mac.inspect_app(path)

    def test_reject_symlinks_at_each_boundary(self):
        for path in (self.info, self.entry, self.entry.parent, self.info.parent, self.root):
            with self.subTest(leaf=path.name):
                moved = path.with_name("displaced")
                path.rename(moved)
                try:
                    path.symlink_to(moved, target_is_directory=moved.is_dir())
                    self.rejects("missing_or_unsafe_component")
                finally:
                    if path.is_symlink():
                        path.unlink()
                    moved.rename(path)

    def test_reject_linked_executable(self):
        os.link(self.entry, self.root.parent / "other")
        self.rejects("wrong_file_type")

    def test_reject_directory_as_executable(self):
        self.entry.unlink()
        self.entry.mkdir()
        self.rejects("wrong_file_type")


class Probe(unittest.TestCase):
    def test_consent_is_mandatory(self):
        with patch.object(mac, "_tool") as tool:
            with self.assertRaisesRegex(mac.Refusal, "fixture_consent_required"):
                mac.smoke()
            tool.assert_not_called()
        self.assertEqual(cli("smoke")[0], 2)

    @unittest.skipIf(sys.platform == "darwin", "Check this rejection on a non-Mac")
    def test_non_mac_never_launches(self):
        code, report = cli("capabilities")
        self.assertEqual(code, 0)
        self.assertEqual(report["reason"], "mac_host_required")
        self.assertFalse(report["guest_verified"])
        code, report = cli("smoke", "--trusted-fixture")
        self.assertEqual((code, report["reason"]), (2, "mac_host_required"))

    def test_intel_host_does_not_offer_a_macos_vm(self):
        with patch.object(mac, "native_host", return_value={"os": "macos", "arch": "x86_64"}):
            with patch.object(mac, "_tool") as tool:
                self.assertIsNone(mac.probe()["virtualization_supported"])
                tool.assert_not_called()

    @patch.object(mac, "native_host", return_value={"os": "macos", "arch": "arm64"})
    @patch.object(mac.platform, "mac_ver", return_value=("15.1", (), ""))
    @patch.object(mac, "_tools_installed", return_value=True)
    def test_framework_support_is_not_a_guest_result(self, *mocks):
        for answer, expected in (("yes", True), ("no", False), ("", None)):
            with patch.object(mac, "_tool", return_value=answer):
                report = mac.probe()
                self.assertIs(report["virtualization_supported"], expected)
                self.assertFalse(report["guest_verified"])
                self.assertEqual(report["vm_backend"], "unavailable")

    @patch.object(mac, "native_host", return_value={"os": "macos", "arch": "arm64"})
    @patch.object(mac, "_tools_installed", return_value=True)
    @unittest.skipUnless(os.name == "posix", "POSIX bundle file checks")
    def test_fixture_build_and_signature_precede_launch(self, *mocks):
        steps = []

        def fake_tool(*args):
            steps.append(args)
            if "clang" in args:
                binary = Path(args[-1])
                binary.write_bytes(thin())
                binary.chmod(0o755)

        report = {"status": "exited", "exit_code": 0,
                  "stdout": "rocket-macos-bundle-ok\n", "stdout_truncated": False}
        with patch.object(mac, "_tool", side_effect=fake_tool):
            with patch.object(mac, "run_native", return_value=report) as native:
                self.assertEqual(mac.smoke(trusted_fixture=True)["status"], "passed")
                entry = Path(native.call_args.args[0][0])
                self.assertEqual(entry.name, "RocketSmoke")
                self.assertEqual(native.call_args.kwargs["target_os"], "macos")
                self.assertEqual(native.call_args.kwargs["target_arch"], "arm64")
                self.assertFalse(entry.exists())  # The fixture directory was removed.
                self.assertIn("--sign", steps[1])
                self.assertIn("--verify", steps[2])
                report["stdout"] = "wrong output"
                self.assertEqual(mac.smoke(trusted_fixture=True)["status"], "failed")

    def test_tool_failure_never_launches(self):
        with (patch.object(mac, "native_host", return_value={"os": "macos", "arch": "arm64"}),
              patch.object(mac, "_tools_installed", return_value=True),
              patch.object(mac, "_tool", side_effect=mac.Refusal("xcrun_failed")),
              patch.object(mac, "run_native") as native):
            with self.assertRaisesRegex(mac.Refusal, "xcrun_failed"):
                mac.smoke(trusted_fixture=True)
            native.assert_not_called()


if __name__ == "__main__":
    unittest.main()
