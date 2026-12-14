"""No job in these tests is executed."""

from dataclasses import FrozenInstanceError
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from rocket_manifest import (
    MAX_BYTES, LinuxSmokeJob, ManifestError, NativeJob, load_manifest, parse_manifest,
)


NATIVE = {"version": 1, "os": "linux", "arch": "x86_64", "backend": "native",
          "timeout_s": 30, "log_bytes": 8192, "argv": ["/opt/demo/app", "two words", ""]}
GUEST = {"version": 1, "os": "linux", "arch": "x86_64", "backend": "qemu-tcg",
         "timeout_s": 30, "log_bytes": 32768, "ram_mib": 2048, "fixture": "pass"}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False)


class ValidationTests(unittest.TestCase):
    def reject(self, raw, code=None):
        with self.assertRaises(ManifestError) as caught:
            parse_manifest(raw)
        if code:
            self.assertEqual(caught.exception.code, code)

    def test_valid_native_is_an_immutable_description(self):
        job = parse_manifest(encode(NATIVE))
        self.assertIsInstance(job, NativeJob)
        self.assertEqual(job.argv, tuple(NATIVE["argv"]))
        self.assertNotIn("two words", repr(job))
        self.assertFalse(hasattr(job, "trusted"))
        with self.assertRaises(FrozenInstanceError):
            job.timeout_s = 123

    def test_foreign_targets_parse_without_an_installed_runner(self):
        with patch("builtins.open", side_effect=AssertionError), \
                patch("subprocess.Popen", side_effect=AssertionError):
            for target, exe in [("windows", r"C:\Program Files\Demo\app.EXE"),
                                ("macos", "/Applications/Demo.app/Contents/MacOS/Demo")]:
                job = parse_manifest(encode(dict(NATIVE, os=target, arch="arm64", argv=[exe])))
                self.assertEqual((job.os, job.argv), (target, (exe,)))

    def test_fixed_guest_profiles(self):
        for size in (256, 512, 1024, 2048):
            for fixture in ("pass", "fail"):
                job = parse_manifest(encode(dict(GUEST, fixture=fixture, ram_mib=size)))
                self.assertEqual(job, LinuxSmokeJob(30, fixture, size))
                self.assertFalse(hasattr(job, "argv"))

    def test_every_field_is_required(self):
        for spec in (NATIVE, GUEST):
            for key in spec:
                with self.subTest(backend=spec["backend"], missing=key):
                    self.reject(encode({k: v for k, v in spec.items() if k != key}))

    def test_no_runtime_flags_or_extra_fields(self):
        for key in ("shell", "env", "tools", "working_directory", "notes"):
            self.reject(encode(dict(NATIVE, **{key: None})), "unknown_field")
        self.reject(encode(dict(GUEST, argv=NATIVE["argv"])), "unknown_field")
        self.reject(encode(dict(NATIVE, fixture="pass")), "unknown_field")

    def test_trust_does_not_come_from_a_file(self):
        for seed in (NATIVE, GUEST):
            for flag in (True, False, None):
                self.reject(encode(dict(seed, trusted=flag)), "trust_not_allowed")
        self.reject(encode(dict(NATIVE, other={"trusted": False})), "trust_not_allowed")

    def test_duplicate_decoded_keys_fail(self):
        self.reject('{"version":1,"version":1}', "duplicate_key")
        self.reject(r'{"os":"linux","\u006fs":"windows"}', "duplicate_key")

    def test_only_canonical_unsigned_integers(self):
        for value in ("1.0", "-0", "NaN", "Infinity", "-Infinity", "1e0", "7" * 5000):
            self.reject('{"version":' + value + '}', "invalid_number")
        for key in ("version", "timeout_s", "log_bytes", "ram_mib"):
            self.reject(encode(dict(GUEST, **{key: True})))

    def test_native_bounds(self):
        for seconds, logs in ((1, 0), (120, 1048576)):
            parse_manifest(encode(dict(NATIVE, timeout_s=seconds, log_bytes=logs)))
        for delta in ({"timeout_s": 0}, {"timeout_s": 121}, {"log_bytes": 1048577}):
            self.reject(encode(dict(NATIVE, **delta)), "invalid_value")

    def test_guest_is_not_native_or_arbitrary(self):
        for delta in ({"timeout_s": 121}, {"log_bytes": 128}, {"fixture": "custom"},
                      {"ram_mib": 448}, {"arch": "arm64"}, {"os": "windows"}):
            self.reject(encode(dict(GUEST, **delta)))

    def test_bad_input_types_are_not_internal_errors(self):
        for raw in (None, 17, {}):
            self.reject(raw, "invalid_input")
        for data in ([], 1, True, None):
            self.reject(encode(data), "expected_object")
        for seed in (NATIVE, GUEST):
            for key in seed:
                for bad in (None, False, [], {}):
                    self.reject(encode(dict(seed, **{key: bad})))

    def test_only_known_targets_and_versions(self):
        for delta in ({"version": 2}, {"os": "unknown"}, {"backend": "automatic"},
                      {"arch": "x64"}, {"os": "macos", "arch": "armv7"}):
            self.reject(encode(dict(NATIVE, **delta)))

    def test_target_specific_paths_are_absolute_local_spellings(self):
        for path in ("app", "./app", "/", "//example/app", "/path/../app", "/path/app.exe",
                     "/path/./app", "/path/app/", "https://example.invalid/demo"):
            self.reject(encode(dict(NATIVE, argv=[path])), "invalid_executable")
        for path in (r"\app.exe", r"server\app.exe", r"C:\Demo\app.txt",
                     r"\\server\dir\app.exe", r"C:\.\app.exe", "C:/Demo/"):
            self.reject(encode(dict(NATIVE, os="windows", argv=[path])), "invalid_executable")

    def test_literal_argv_preserves_unicode_and_whitespace(self):
        argv = ["/opt/Local App/app", "العربية", " two ", "", "a=b", "Café"]
        self.assertEqual(parse_manifest(encode(dict(NATIVE, argv=argv)).encode()).argv, tuple(argv))

    def test_argument_shape_and_invisible_characters(self):
        for argv in ([], "line", [1], ["/app", None], ["/app", "a\tb"],
                     ["/app", "\u202e"], ["/app", "\n"], ["/app", "\0"], ["/app", "\ud800"]):
            self.reject(json.dumps(dict(NATIVE, argv=argv)), "invalid_argv")

    def test_count_and_aggregate_char_bounds(self):
        parse_manifest(encode(dict(NATIVE, argv=["/app"] + [""] * 127)))
        self.reject(encode(dict(NATIVE, argv=["/app"] + [""] * 128)), "invalid_argv")
        parse_manifest(encode(dict(NATIVE, argv=["/app", "a" * 16380])))
        self.reject(encode(dict(NATIVE, argv=["/app", "a" * 16381])), "invalid_argv")

    def test_utf8_json_byte_and_nesting_limits(self):
        self.reject(b"\xff", "invalid_utf8")
        self.reject(b"\xef\xbb\xbf{}", "invalid_json")
        self.reject("[" * 2048 + "]" * 2048)
        self.reject("{}{}", "invalid_json")
        raw = encode(NATIVE).encode()
        parse_manifest(raw.ljust(MAX_BYTES))
        self.reject(raw.ljust(MAX_BYTES + 1), "too_large")
        self.reject("é" * (MAX_BYTES // 2 + 1), "too_large")


class FileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.job = self.directory / "job.json"
        self.job.write_text(encode(GUEST), encoding="utf-8")

    def test_regular_file_and_size(self):
        self.assertEqual(load_manifest(self.job), LinuxSmokeJob(30, "pass", 2048))
        self.job.write_bytes(b" " * (MAX_BYTES + 1))
        with self.assertRaisesRegex(ManifestError, "too_large"):
            load_manifest(self.job)

    def test_bad_files_and_urls(self):
        for bad in (None, b'bytes', self.directory, self.directory / "missing.json", "https://example.invalid/x",
                    "//server/test.json", r"\\server\test.json", "null\0name"):
            with self.assertRaises(ManifestError):
                load_manifest(bad)

    @unittest.skipUnless(os.name == "posix", "POSIX special files")
    def test_non_regular_files_are_rejected(self):
        link = self.directory / "link.json"
        link.symlink_to(self.job)
        fifo = self.directory / "fifo"
        os.mkfifo(fifo)
        for path in (link, fifo):
            with self.assertRaisesRegex(ManifestError, "invalid_file"):
                load_manifest(path)

    def test_cli_bad_usage_does_not_echo_private_inputs(self):
        done = subprocess.run([sys.executable, "-B", "-m", "rocket_manifest", str(self.job),
                               "extra-field"], capture_output=True, text=True, timeout=10)
        self.assertEqual(done.returncode, 2)
        self.assertEqual(json.loads(done.stderr), {"status": "invalid_arguments"})
        self.assertEqual(done.stdout, "")

    def test_real_entrypoint_discloses_no_arguments_or_paths(self):
        for obj, code, status in ((NATIVE, 0, "valid_manifest"),
                                  (dict(NATIVE, trusted=True), 2, "invalid_manifest")):
            self.job.write_text(encode(obj), encoding="utf-8")
            done = subprocess.run([sys.executable, "-B", "-m", "rocket_manifest", str(self.job)],
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(done.returncode, code, done.stderr)
            self.assertEqual(json.loads(done.stdout)["status"], status)
            self.assertNotIn("/opt/demo/app", done.stdout)
            self.assertNotIn("two words", done.stdout)
            self.assertNotIn(self.job.name, done.stdout)
            self.assertEqual(done.stderr, "")


if __name__ == "__main__":
    unittest.main()
