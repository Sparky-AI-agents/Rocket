"""Static preflight tests only. No Mac executable or translation runtime is run."""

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

import rocket_darling as doctor


LINUX = {"os": "linux", "arch": "x86_64"}
HERE = Path(__file__).resolve().parents[1]


def command(*args):
    run = subprocess.run([sys.executable, "-B", "-m", "rocket_darling", *args],
                         cwd=HERE, text=True, capture_output=True, timeout=10)
    return run.returncode, json.loads(run.stdout), run.stderr


def inert_bundle(root, cpu=0x01000007):
    app = root / "My private build.app"
    contents = app / "Contents"
    entry = contents / "MacOS" / "PrivateEntry"
    entry.parent.mkdir(parents=True)
    entry.write_bytes(struct.pack("<8I", 0xFEEDFACF, cpu, 0, 2, 0, 0, 0, 0))
    entry.chmod(0o755)
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundlePackageType": "APPL", "CFBundleExecutable": entry.name,
        "CFBundleIdentifier": "private.app.example",
    }))
    return app


class Doctor(unittest.TestCase):
    def assert_no_proof(self, result):
        self.assertEqual(result["mode"], "compatibility_preflight")
        for key in ("launch_allowed", "launched", "signature_verified", "isolation_verified",
                    "cli_verified", "window_verified", "vm_verified"):
            self.assertIs(result[key], False, key)

    def test_wrong_host_no_inspection_or_tool_lookup(self):
        with (patch.object(doctor, "inspect_app") as inspect,
              patch.object(doctor, "_runtime_hint") as lookup):
            for system, arch, expected in [
                ("macos", "arm64", "linux_host_required"),
                ("windows", "x86_64", "linux_host_required"),
                ("linux", "x86", "unsupported_host_arch"),
            ]:
                with patch.object(doctor, "native_host", return_value={"os": system, "arch": arch}):
                    row = doctor.capabilities(app="/Private.app", trust_local_build=True)
                    self.assertEqual(row["reason"], expected)
                    self.assert_no_proof(row)
            inspect.assert_not_called()
            lookup.assert_not_called()

    def test_bad_consent_never_opens_a_bundle(self):
        with patch.object(doctor, "inspect_app") as inspect:
            for app, trust in [("A.app", False), ("A.app", 1), ("A.app", "yes"), (None, True)]:
                row = doctor.capabilities(app=app, trust_local_build=trust)
                self.assertEqual(row["status"], "refused")
                self.assert_no_proof(row)
            inspect.assert_not_called()

    def test_no_command_or_launch_arguments_and_no_path_echo(self):
        for args in [["run", "/private-build.app"], ["doctor", "--app", "/private-build.app"],
                     ["doctor", "--trust-local-build"], ["doctor", "--trust"],
                     ["doctor", "--app", "/a", "--app=/private-build.app", "--trust-local-build"],
                     ["doctor", "--", "/private-build.app"]]:
            with self.subTest(args=args):
                code, row, err = command(*args)
                self.assertEqual((code, row["status"], err), (2, "refused", ""))
                self.assertNotIn("private-build", json.dumps(row))
                self.assert_no_proof(row)

    def test_runtime_directory_requires_an_absolute_path(self):
        with patch.object(doctor, "native_host", return_value=LINUX):
            for folder in ["bin", "", "/unrelated/../bin"]:
                row = doctor.capabilities(runtime_dir=folder)
                self.assertEqual(row["reason"], "absolute_runtime_directory_required")
                self.assert_no_proof(row)

    def test_no_matched_arch_implies_neither_translation_nor_fallback(self):
        with (patch.object(doctor, "native_host", return_value=LINUX),
              patch.object(doctor, "_runtime_hint", return_value="candidate"),
              patch.object(doctor, "inspect_app", return_value={"architectures": ["arm64"]})):
            row = doctor.capabilities(app="/App.app", trust_local_build=True)
        self.assertEqual((row["status"], row["reason"]), ("unavailable", "matching_slice_required"))
        self.assertIs(row["matching_slice"], False)
        self.assert_no_proof(row)

    def test_universal_on_arm64_still_needs_signature_verification(self):
        with (patch.object(doctor, "native_host", return_value={"os": "linux", "arch": "arm64"}),
              patch.object(doctor, "_runtime_hint", return_value="candidate"),
              patch.object(doctor, "inspect_app",
                           return_value={"architectures": ["arm64", "x86_64"]})):
            row = doctor.capabilities(app="/App.app", trust_local_build=True)
        self.assertEqual((row["status"], row["reason"]), ("refused", "app_signature_not_verified"))
        self.assertIs(row["matching_slice"], True)
        self.assert_no_proof(row)

    def test_discovery_ignores_path_and_never_spawns_a_process(self):
        with (patch.object(doctor, "native_host", return_value=LINUX),
              patch.dict(os.environ, {"PATH": "/private-search"}),
              patch.object(doctor, "_runtime_hint", return_value="not_found") as lookup,
              patch("subprocess.Popen", side_effect=AssertionError("unexpected process"))):
            row = doctor.capabilities()
            lookup.assert_called_once_with((Path("/usr/bin"), Path("/usr/local/bin")))
        self.assertEqual(row["reason"], "darling_not_found")
        self.assertIsNone(row["matching_slice"])
        self.assert_no_proof(row)

    @unittest.skipUnless(sys.platform == "linux", "Linux discovery")
    def test_cli_inert_candidate_never_executes_or_creates_a_prefix(self):
        if doctor.native_host()["arch"] not in ("x86_64", "arm64"):
            self.skipTest("unsupported profile")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            runtime = root / "darling"
            args = ["doctor", "--runtime-dir", str(root)]
            code, row, _ = command(*args)
            self.assertEqual((code, row["reason"]), (2, "darling_not_found"))
            runtime.write_text("#!/bin/sh\ntouch \"$DPREFIX\"\n")
            runtime.chmod(0o644)
            self.assertEqual(command(*args)[1]["reason"], "darling_not_regular_executable")
            runtime.chmod(0o755)
            code, row, err = command(*args)
            self.assertEqual((code, row["status"], err), (0, "candidate", ""))
            self.assertEqual(row["reason"], "translation_not_verified")
            self.assert_no_proof(row)
            arch = doctor.native_host()["arch"]
            app = inert_bundle(root, 0x01000007 if arch == "x86_64" else 0x0100000C)
            marker = root / "prefix"
            with patch.dict(os.environ, {"DPREFIX": str(marker)}):
                code, row, err = command(*args, "--app", str(app), "--trust-local-build")
            self.assertEqual((code, row["status"], err), (2, "refused", ""))
            self.assertEqual(row["reason"], "app_signature_not_verified")
            self.assertFalse(marker.exists())
            self.assertIs(row["matching_slice"], True)
            self.assertEqual(row["app_architectures"], [arch])
            for name in [tmp, app.name, "PrivateEntry", "private.app.example"]:
                self.assertNotIn(name, json.dumps(row))
            self.assert_no_proof(row)

    @unittest.skipUnless(os.name == "posix", "POSIX inspector")
    def test_no_shortcut_through_a_link(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(doctor, "native_host", return_value=LINUX):
            root = Path(tmp).resolve()
            dummy = root / "dummy"
            dummy.touch(mode=0o755)
            (root / "darling").symlink_to(dummy)
            row = doctor.capabilities(runtime_dir=root)
            self.assertEqual(row["reason"], "darling_not_regular_executable")
            app = inert_bundle(root)
            link = root / "alias.app"
            link.symlink_to(app, target_is_directory=True)
            row = doctor.capabilities(runtime_dir=root, app=link, trust_local_build=True)
            self.assertEqual(row["status"], "refused")
            self.assert_no_proof(row)


if __name__ == "__main__":
    unittest.main()
