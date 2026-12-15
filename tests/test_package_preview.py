"""Self-contained packer tests; no display, downloads or VM tools required."""

from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZIP_STORED, ZipFile

from tools import package_preview as preview


class SourcePreview(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name) / "trusted tree"
        for name in preview.SOURCES:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"# test input\n")

    def archive(self):
        return ZipFile(BytesIO(preview.build(self.root)))

    def test_exact_layout_and_hashes(self):
        self.assertEqual(len(set(preview.SOURCES)), len(preview.SOURCES))
        prefix = preview.BUNDLE + "/"
        with self.archive() as z:
            names = {prefix + p for p in (*preview.SOURCES, "README.md", "SHA256SUMS")}
            self.assertEqual(z.namelist(), sorted(names))
            self.assertIsNone(z.testzip())
            self.assertIn(prefix + "LICENSE", names)
            checksums = z.read(prefix + "SHA256SUMS").decode().splitlines()
            self.assertEqual(len(checksums), len(names) - 1)
            for row in checksums:
                digest, path = row.split("  ", 1)
                self.assertEqual(sha256(z.read(prefix + path)).hexdigest(), digest)
            for entry in z.infolist():
                self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(entry.compress_type, ZIP_STORED)
                self.assertEqual(entry.external_attr >> 16, 0o100644)
                self.assertNotIn("..", entry.filename.split("/"))

    def test_no_unlisted_secrets_caches_or_build_outputs(self):
        expected = preview.build(self.root)
        for name in (".env", "qa/display.auth", "tests/__pycache__/temp.pyc",
                     "build/kernel", "rocket_linux_vm/scratch.py", "dist/private.zip"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"do not bundle")
        os.utime(self.root / "LICENSE", (946684800, 946684800))
        self.assertEqual(expected, preview.build(self.root))

    def test_changed_source_changes_archive(self):
        expected = preview.build(self.root)
        (self.root / "docs/native.md").write_text("new")
        self.assertNotEqual(expected, preview.build(self.root))

    def test_missing_input_refused(self):
        (self.root / "rocket_desktop/vm.py").unlink()
        with self.assertRaisesRegex(ValueError, "Missing source"):
            preview.build(self.root)

    def test_trusted_vm_lane_is_complete_but_contains_no_local_build(self):
        paths = ("rocket_linux_vm/trusted.py", "rocket_linux_vm/trusted_init.c",
                 "tests/test_trusted_vm.py")
        (self.root / "rocket_linux_vm/app").write_bytes(b"private build")
        with self.archive() as z:
            for name in paths:
                self.assertIn(f"{preview.BUNDLE}/{name}", z.namelist())
            self.assertNotIn(f"{preview.BUNDLE}/rocket_linux_vm/app", z.namelist())
        (self.root / paths[1]).unlink()
        with self.assertRaisesRegex(ValueError, "Missing source"):
            preview.build(self.root)

    def test_unreadable_binary_input_refused(self):
        for data in (b"binary\x00", b"\xff"):
            with self.subTest(data=data):
                (self.root / "LICENSE").write_bytes(data)
                with self.assertRaises(ValueError):
                    preview.build(self.root)

    @unittest.skipUnless(sys.platform == "linux", "Linux symlink test")
    def test_file_and_parent_symlink_refused(self):
        target = self.root / "LICENSE"
        target.unlink()
        target.symlink_to("README.md")
        with self.assertRaisesRegex(ValueError, "Symlink"):
            preview.build(self.root)
        target.unlink()
        target.write_bytes(b"license")
        (self.root / "docs").rename(self.root / "original")
        (self.root / "docs").symlink_to("original", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            preview.build(self.root)

    def test_optional_dependencies_are_not_silently_dropped(self):
        for importer, code, required in (
            ("rocket/__init__.py", "from rocket_report import validate", "rocket_report.py"),
            ("rocket_linux_vm/__init__.py", 'source.with_name("archive.c")', "rocket_linux_vm/archive.c"),
        ):
            (self.root / importer).write_text(code)
            with self.assertRaisesRegex(ValueError, "Missing source"):
                preview.build(self.root)
            (self.root / required).write_text("# fixture")
            with self.archive() as z:
                self.assertIn(f"{preview.BUNDLE}/{required}", z.namelist())

    def test_integrated_preview_carries_the_checks_named_in_its_guides(self):
        for name in ("tests/test_archive_vm.py", "tests/test_report.py"):
            (self.root / name).write_text("# check")
            with self.assertRaisesRegex(ValueError, "Missing source"):
                preview.build(self.root)
            (self.root / name).unlink()
        for name in preview.OPTIONAL:
            (self.root / name).write_text("# reviewed optional source")
        with self.archive() as z:
            for name in ("tests/test_archive_vm.py", "tests/test_native_cancellation.py",
                         "tests/test_report.py", "tests/test_vm_preparation_cli.py",
                         "docs/result-evidence.md"):
                self.assertEqual(z.read(f"{preview.BUNDLE}/{name}"), b"# reviewed optional source")

    @unittest.skipUnless(sys.platform == "linux", "Linux preview launcher")
    def test_launcher_from_elsewhere_passes_literal_arguments(self):
        script = self.root / "rocket_preview.py"
        script.write_bytes((preview.ROOT / script.name).read_bytes())
        (self.root / "rocket/__main__.py").write_text(
            "import sys\nprint(repr(sys.argv[1:]))\nraise SystemExit(1)\n"
        )
        cli = [sys.executable, "-I", "-B", str(script)]
        result = subprocess.run(cli + ["cli", "run", "two words", "", "*"], check=False,
                                cwd=self.root.parent, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout.strip(), repr(["run", "two words", "", "*"]))
        self.assertFalse((self.root / "rocket/__pycache__").exists())

    @unittest.skipUnless(sys.platform == "linux", "Linux preview launcher")
    def test_preview_routes_default_and_explicit_advanced_desktop(self):
        script = self.root / "rocket_preview.py"
        script.write_bytes((preview.ROOT / script.name).read_bytes())
        (self.root / "rocket_desktop/__main__.py").write_text(
            "import sys\nprint(repr(sys.argv[1:]))\n"
        )
        cli = [sys.executable, "-I", "-B", str(script)]
        for args, expected in (([], []), (["desktop"], []), (["advanced"], ["--advanced"])):
            with self.subTest(args=args):
                result = subprocess.run(cli + args, cwd=self.root.parent, capture_output=True,
                                        text=True, timeout=10, check=True)
                self.assertEqual(result.stdout.strip(), repr(expected))
                self.assertEqual(result.stderr, "")

    @unittest.skipUnless(sys.platform == "linux", "Linux preview launcher")
    def test_launcher_missing_entry_point_fails_closed(self):
        script = self.root / "rocket_preview.py"
        script.write_bytes((preview.ROOT / script.name).read_bytes())
        (self.root / "rocket/__main__.py").unlink()
        result = subprocess.run([sys.executable, "-I", "-B", str(script), "cli", "list"],
                                cwd=self.root.parent, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn("incomplete", result.stderr)


if __name__ == "__main__":
    unittest.main()
