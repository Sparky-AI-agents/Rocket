"""Inert header fixtures only. No programs are built or run from the test inputs."""

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from rocket_import import HEADER_BYTES, classify, describe


def elf(bits=64, cpu=62, *, dynamic=False, interpreter=False, abi=0):
    """Just ELF and program headers; no code."""
    wide = bits == 64
    size, stride = (64, 56) if wide else (52, 32)
    segments = [3, 1] if interpreter else [1]
    data = bytearray(size + stride * len(segments))
    data[:8] = b"\x7fELF" + bytes([2 if wide else 1, 1, 1, abi])
    struct.pack_into("<HHIQQQIHHHHHH" if wide else "<HHIIIIIHHHHHH", data, 16,
                     3 if dynamic else 2, cpu, 1, 0x401000, size, 0, 0, size, stride,
                     len(segments), 0, 0, 0)
    for index, segment in enumerate(segments):
        struct.pack_into("<I", data, size + index * stride, segment)
    return bytes(data)


def pe(cpu=0x8664, *, gui=False, managed=False, library=False):
    """Only MZ/PE headers with an empty section record, no executable payload."""
    wide = cpu != 0x14C
    opt = 128 + 24
    base = 112 if wide else 96
    size = base + 16 * 8
    data = bytearray(opt + size + 40)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 128)
    data[128:132] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", data, 132, cpu, 1, 0, 0, 0, size,
                     0x2002 if library else 2)
    struct.pack_into("<H", data, opt, 0x20B if wide else 0x10B)
    struct.pack_into("<H", data, opt + 68, 2 if gui else 3)
    struct.pack_into("<I", data, opt + base - 4, 16)
    if managed:
        struct.pack_into("<II", data, opt + base + 14 * 8, 0x2000, 72)
    return bytes(data)


class TestImport(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()

    def fixture(self, name, data=b""):
        path = self.root / name
        path.write_bytes(data)
        return path

    def cli(self, path, *args):
        # Only the project's reader runs. The selected path is a data argument.
        return subprocess.run(
            [sys.executable, "-B", "-m", "rocket_import", str(path), *args],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=10,
        )

    def test_elf_header_families(self):
        for bits, cpu, expected in ((32, 3, "x86"), (64, 62, "x86_64"), (64, 183, "arm64")):
            with self.subTest(bits=bits, cpu=cpu):
                result = classify(self.fixture("sample", elf(bits, cpu)))
                self.assertEqual(result, {"status": "candidate", "kind": "linux-elf",
                                          "arch": expected, "reason": "elf_headers",
                                          "launched": False})

    def test_generic_arm_does_not_imply_armv7(self):
        result = classify(self.fixture("sample", elf(32, 40)))
        self.assertIsNone(result["arch"])
        self.assertIn("architecture unknown", describe(result))

    def test_position_independent_candidate(self):
        data = elf(dynamic=True, interpreter=True, abi=3)
        self.assertEqual(classify(self.fixture("sample", data))["kind"], "linux-elf")

    def test_dynamic_object_alone_is_inconclusive(self):
        result = classify(self.fixture("sample", elf(dynamic=True)))
        self.assertEqual(result["status"], "unknown")

    def test_other_abi_not_presented_as_linux(self):
        result = classify(self.fixture("sample", elf(abi=9)))
        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(result["reason"], "other_abi")

    def test_pe_console_and_gui_families(self):
        for cpu, gui, expected in ((0x14C, False, "x86"), (0x8664, True, "x86_64"),
                                   (0xAA64, True, "arm64")):
            with self.subTest(cpu=cpu):
                result = classify(self.fixture("sample.ExE", pe(cpu, gui=gui)))
                self.assertEqual(result, {"status": "candidate", "kind": "windows-exe",
                                          "arch": expected, "reason": "pe_headers",
                                          "launched": False})

    def test_managed_image_does_not_imply_x86(self):
        result = classify(self.fixture("sample.exe", pe(0x14C, managed=True)))
        self.assertEqual(result["kind"], "windows-exe")
        self.assertIsNone(result["arch"])

    def test_library_is_not_an_application(self):
        result = classify(self.fixture("library.exe", pe(library=True)))
        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(result["reason"], "not_app_image")

    def test_suffix_does_not_prove_format(self):
        for name, data in (("empty.exe", b""), ("empty", b""), ("file.app", b""),
                           ("no_extension", pe()), ("mismatch.exe", elf())):
            with self.subTest(name=name):
                self.assertEqual(classify(self.fixture(name, data))["status"], "unknown")

    def test_bundle_hint_does_not_visit_the_directory(self):
        bundle = self.root / "Development Sample.app"
        bundle.mkdir()
        with (patch("os.open", side_effect=AssertionError),
              patch("os.scandir", side_effect=AssertionError)):
            result = classify(bundle)
        self.assertEqual(result["kind"], "macos-app")
        self.assertIsNone(result["arch"])
        self.assertIn("Contents not checked", describe(result))

    def test_non_bundle_directory(self):
        self.assertEqual(classify(self.root)["status"], "unsupported")

    def test_packages_never_opened_even_with_stub(self):
        for suffix in (".dmg", ".PKG", ".msi", ".MSIX", ".appxbundle", ".rpm", ".deb",
                       ".AppImage", ".snap", ".flatpak", ".ZIP", ".tar.gz", ".7z", ".xz"):
            with self.subTest(suffix=suffix):
                path = self.fixture("sample" + suffix, elf() if suffix == ".AppImage" else b"")
                with patch("os.open", side_effect=AssertionError):
                    result = classify(path)
                self.assertEqual(result["status"], "unsupported")
                self.assertEqual(result["kind"], "package")
                self.assertIn("built app", describe(result))

    def test_single_bounded_read_no_launch_or_modification(self):
        data = elf() + bytes(8192)
        path = self.fixture("sample", data)
        before = path.stat()
        with (patch("os.read", wraps=os.read) as read, patch("os.system", side_effect=AssertionError),
              patch("subprocess.Popen", side_effect=AssertionError)):
            result = classify(path)
        self.assertEqual(HEADER_BYTES, 4096)
        read.assert_called_once()
        self.assertEqual(read.call_args.args[1], HEADER_BYTES)
        self.assertEqual(result["status"], "candidate")
        self.assertFalse(result["launched"])
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(path.stat().st_mode, before.st_mode)

    def test_absolute_local_paths_only(self):
        with patch.object(Path, "lstat", side_effect=AssertionError):
            for path in ("local.exe", "//example.invalid/share/example", self.root / ".." / "app"):
                self.assertEqual(classify(path)["reason"], "local_path_required")

    @unittest.skipUnless(os.name == "posix", "symlink creation may require Windows privileges")
    def test_link_is_not_followed(self):
        link = self.root / "link"
        link.symlink_to(self.fixture("sample", elf()))
        with patch("os.open", side_effect=AssertionError):
            self.assertEqual(classify(link)["reason"], "link_not_allowed")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX file types only")
    def test_special_file_is_not_opened(self):
        path = self.root / "queue"
        os.mkfifo(path)
        with patch("os.open", side_effect=AssertionError):
            self.assertEqual(classify(path)["reason"], "special_file")

    def test_read_failure_closes_file_and_omits_details(self):
        path = self.fixture("example", elf())
        with (patch("os.read", side_effect=OSError("private detail")),
              patch("os.close", wraps=os.close) as close):
            result = classify(path)
        close.assert_called_once()
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("private", str(result))

    def test_changed_selection_closes_without_reading(self):
        path = self.fixture("example", elf())
        with (patch("os.path.samestat", return_value=False),
              patch("os.read", side_effect=AssertionError), patch("os.close", wraps=os.close) as close):
            result = classify(path)
        close.assert_called_once()
        self.assertEqual(result["reason"], "file_changed")
        self.assertIn("select it again", describe(result))

    def test_cli_json(self):
        path = self.fixture("internal name.exe", pe())
        process = self.cli(path, "--json")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout), classify(path))
        self.assertNotIn(path.name, process.stdout + process.stderr)

    def test_cli_human_output(self):
        path = self.fixture("internal name", elf())
        process = self.cli(path)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("Possible Linux", process.stdout)
        self.assertIn("Nothing launched.", process.stdout)
        self.assertNotIn(path.name, process.stdout + process.stderr)

    def test_cli_non_candidates(self):
        for path, status, code in ((self.fixture("empty.exe"), "unknown", 1),
                                   (self.fixture("sample.pkg"), "unsupported", 1),
                                   (self.root / "missing", "unavailable", 2)):
            with self.subTest(status=status):
                process = self.cli(path, "--json")
                self.assertEqual(process.returncode, code, process.stderr)
                self.assertEqual(json.loads(process.stdout)["status"], status)
                self.assertNotIn(path.name, process.stdout + process.stderr)


if __name__ == "__main__":
    unittest.main()
