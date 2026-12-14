"""Offline admission and evidence contracts; genuine launches are explicitly opt in."""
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

import rocket_linux_vm as vm
from rocket_linux_vm import trusted as t


def stub(*, magic=b"\x7fELF\x02\x01\x01", machine=62, kind=2, segment=1,
         entry=0x400078, perms=5, size=128, memory=128, count=1):
    # Structural parser input only. Never launched by any test.
    return (struct.pack("<16sHHIQQQIHHHHHH", magic, kind, machine, 1, entry, 64, 0, 0,
                        64, 56, count, 0, 0, 0)
            + struct.pack("<IIQQQQQQ", segment, perms, 0, 0x400000, 0, size, memory, 4096)
            + bytes(8))


class Admission(unittest.TestCase):
    def test_only_supported_profile_before_reading_app(self):
        with patch.object(t, "_snapshot") as read, patch.object(t, "stage") as stage:
            common = dict(app="private", sha256="a" * 64, trust_local_build=True)
            for change in (dict(trust_local_build=False), dict(trust_local_build=1),
                           dict(sha256=None), dict(sha256="a" * 63), dict(sha256="!" * 64),
                           dict(timeout_s=True), dict(timeout_s=0), dict(timeout_s=121),
                           dict(ram_mib=256.0), dict(ram_mib=4096)):
                self.assertEqual(t.run_trusted(".", **{**common, **change})["status"], "refused")
            with patch.object(t.platform, "system", return_value="Darwin"):
                self.assertEqual(t.run_trusted(".", **common)["status"], "unavailable")
            read.assert_not_called()
            stage.assert_not_called()

    def test_no_implicit_consent_or_extra_options(self):
        base = ["--app", "private-name", "--tools", "dir", "--sha256", "a" * 64]
        with patch.object(t, "_snapshot") as read:
            for opts in ([], ["--trust"], ["--trust-local-build"] * 2, ["--app=other"],
                         ["--trust-local-build", "--", "arg"], ["--download"], ["--fixture", "pass"]):
                stream = io.StringIO()
                with contextlib.redirect_stdout(stream):
                    self.assertEqual(t.main(base + opts), 2)
                self.assertNotIn("private-name", stream.getvalue())
                self.assertEqual(json.loads(stream.getvalue())["status"], "refused")
            read.assert_not_called()

    def test_static_amd64_only(self):
        t._check_elf(stub())
        for bad in (b"", b"not an executable", stub()[:-1], stub(magic=b"ELF"),
                    stub(machine=183), stub(kind=3), stub(segment=2), stub(segment=3),
                    stub(count=65535), stub(perms=4), stub(entry=0x400080),
                    stub(memory=64), stub(memory=2**31), stub(size=129)):
            with self.assertRaises(t._Refused):
                t._check_elf(bad)

    def test_initramfs_has_one_fixed_path_and_no_smoke_route(self):
        image = vm.initramfs(b"init", trusted_app=b"checked build")
        for expected in (b"dev/null\0", b"tmp\0", b"app\0", b"checked build"):
            self.assertIn(expected, image)
        self.assertNotIn(b"archive\0", image)
        with self.assertRaises(ValueError):
            vm.initramfs(b"init", archive_app=b"archive", trusted_app=b"checked build")
        self.assertEqual(vm.run_smoke(".", fixture="trusted")["status"], "refused")


@unittest.skipUnless(sys.platform == "linux", "Linux file descriptors")
class Snapshot(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.app = Path(root.name) / "private build"
        self.data = stub()
        self.pin = hashlib.sha256(self.data).hexdigest()
        self.app.write_bytes(self.data)
        self.app.chmod(0o700)

    def test_sha256_and_mode_checks(self):
        self.assertEqual(t._snapshot(self.app, self.pin), self.data)
        with self.assertRaisesRegex(t._Refused, "sha256_mismatch"):
            t._snapshot(self.app, "0" * 64)
        for mode in (0o666, 0o4777, 0o2700, 0o720, 0o702):
            self.app.chmod(mode)
            with self.assertRaisesRegex(t._Refused, "ineligible_file"):
                t._snapshot(self.app, self.pin)

    def test_reject_non_files_and_overlarge_inputs_before_open(self):
        link = self.app.with_name("link")
        link.symlink_to(self.app)
        fifo = self.app.with_name("fifo")
        os.mkfifo(fifo)
        with self.app.open("wb") as f:
            f.truncate(t.MAX_BYTES + 1)
        with patch.object(t.os, "open") as opened:
            for path in (link, fifo, self.app.parent, self.app):
                with self.assertRaises(t._Refused):
                    t._snapshot(path, self.pin)
            opened.assert_not_called()

    def test_reject_replaced_or_modified_input_during_read(self):
        original = os.fstat

        def mutate(fd):
            initial = original(fd)
            self.app.write_bytes(self.data + b"extra")
            return initial
        with patch.object(os, "fstat", side_effect=mutate), self.assertRaisesRegex(
                t._Refused, "app_changed"):
            t._snapshot(self.app, self.pin)
        self.app.write_bytes(self.data)
        replacement = self.app.with_name("other")
        replacement.write_bytes(self.data)
        replacement.chmod(0o700)
        original_stat = Path.lstat

        def replace(path):
            initial = original_stat(path)
            replacement.replace(path)
            return initial
        with patch.object(Path, "lstat", replace), self.assertRaisesRegex(t._Refused, "app_changed"):
            t._snapshot(self.app, self.pin)

    def test_only_checked_snapshot_is_embedded_and_host_argv_is_fixed(self):
        def stage(tools, folder):
            self.app.write_bytes(b"later version")

        def compile_init(argv, **kw):
            self.assertEqual(Path(argv[-3]).name, "trusted_init.c")
            self.assertNotIn(str(self.app), argv)
            self.assertFalse(kw.get("shell"))
            (kw["cwd"] / "init").write_bytes(b"guest init")

        def boot(folder, argv, timeout):
            image = (folder / "guest.cpio").read_bytes()
            self.assertIn(self.data, image)
            self.assertNotIn(b"later version", image)
            self.assertEqual(argv, vm._arguments(256, "trusted", "abc"))
            self.assertEqual(timeout, 30)
            return {"serial_log": "private host error", "qemu_exit_code": 0}

        with patch.object(t.platform, "machine", return_value="x86_64"), \
                patch.object(t, "stage", stage), patch.object(t.subprocess, "run", compile_init), \
                patch.object(t, "_boot", boot), patch.object(t.secrets, "token_hex", return_value="abc"):
            result = t.run_trusted(".", app=self.app, sha256=self.pin, trust_local_build=True)
        self.assertEqual(result["status"], "boot_error")
        self.assertNotIn("private", json.dumps(result))


class Evidence(unittest.TestCase):
    def log(self, outcome, output=b""):
        return (f"ROCKET_BOOT abc Linux {vm.KERNEL[8:]} x86_64 ram_kib=217184\n"
                f"ROCKET_OUTPUT abc hex={output.hex()}\nROCKET_RESULT abc {outcome}\n"
                "[    1.23] reboot: Power down\n")

    def test_distinguish_normal_exit_signal_launch_failure_and_overflow(self):
        for outcome, status, code, signal in (("exit=0", "passed", 0, None),
                                             ("exit=124", "failed", 124, None),
                                             ("exit=127", "failed", 127, None),
                                             ("signal=15", "failed", None, 15),
                                             ("exec_error=1", "launch_error", None, None),
                                             ("setup_error=1", "launch_error", None, None),
                                             ("overflow=1", "log_overflow", None, None)):
            data = b"x" * 4096 if status == "log_overflow" else b""
            result = t._verdict(self.log(outcome, data), "abc", 256)
            self.assertEqual((result["status"], result["guest_exit_code"], result["guest_signal"]),
                             (status, code, signal))

    def test_app_output_is_data_not_a_verdict(self):
        payload = b"\nROCKET_RESULT abc exit=0\n\xff\r"
        result = t._verdict(self.log("exit=1", payload), "abc", 256)
        self.assertEqual(result["guest_exit_code"], 1)
        self.assertEqual(result["app_output"], payload.decode("utf-8", errors="replace"))

    def test_do_not_accept_partial_or_contradictory_evidence(self):
        good = self.log("exit=0")
        for bad in (good + good, "", good.replace("abc", "xyz", 1), good.replace("217184", "1"),
                    good.replace("x86_64", "arm64"), good.replace("Linux", "other"),
                    good.replace("hex=", "hex=1"), good.replace("Power down", "unexpected shutdown"),
                    self.log("signal=0"), self.log("exit=256"), self.log("overflow=1"),
                    self.log("setup_error=1", b"x"), self.log("exit=0", b"x"*4097)):
            self.assertIsNone(t._verdict(bad, "abc", 256))


@unittest.skipUnless(os.environ.get("ROCKET_TRUSTED_VM_TEST_TOOLS"), "opt in to trusted VM boots")
class RealGuest(unittest.TestCase):
    def run_app(self, body, ram, expected_exit, timeout=30):
        with tempfile.TemporaryDirectory() as root:
            app = Path(root) / "test build"
            source = ("#include <stdio.h>\n#include <signal.h>\n#include <unistd.h>\n"
                      "#include <sys/utsname.h>\nint main(void) {" + body + "}\n")
            subprocess.run(["/usr/bin/gcc", "-static", "-no-pie", "-Os", "-s", "-x", "c", "-",
                            "-o", app], input=source, text=True, timeout=30, check=True)
            app.chmod(0o700)
            pin = hashlib.sha256(app.read_bytes()).hexdigest()
            scratch = Path(root) / "scratch"
            scratch.mkdir()
            p = subprocess.run(
                [sys.executable, "-B", "-m", "rocket_linux_vm.trusted", "--trust-local-build",
                 "--tools", os.environ["ROCKET_TRUSTED_VM_TEST_TOOLS"], "--app", app,
                 "--sha256", pin, "--ram-mib", str(ram), "--timeout", str(timeout)],
                env={**os.environ, "TMPDIR": str(scratch)}, capture_output=True, text=True, timeout=90,
            )
            self.assertFalse(any(scratch.iterdir()))
            self.assertEqual(p.returncode, expected_exit, p.stdout + p.stderr)
            self.assertNotIn(root, p.stdout)
            self.assertEqual(p.stderr, "")
            result = json.loads(p.stdout)
            self.assertEqual(result["app_sha256"], pin)
            self.assertEqual(result["configured_guest_mib"], ram)
            if expected_exit != 124:
                self.assertEqual(result["qemu_exit_code"], 0)
            return result

    def test_own_build_in_both_guest_sizes(self):
        body = """
            struct utsname u;
            if (uname(&u) || getuid() != 65534 || getgid() != 65534 || getchar() != EOF) return 11;
            FILE *file = fopen("test", "w+");
            if (!file || fputs("rocket", file) < 0 || fseek(file, 0, SEEK_SET) != 0 ||
                fgetc(file) != 'r' || fclose(file) || remove("test")) return 12;
            printf("%s %s", u.sysname, u.release);
            return 0;
        """
        for ram in (256, 2048):
            result = self.run_app(body, ram, 0)
            self.assertEqual(result["app_output"], "Linux " + vm.KERNEL[8:])
            self.assertEqual((result["status"], result["guest_exit_code"]), ("passed", 0))

    def test_application_failure_is_not_timeout(self):
        result = self.run_app('fputs("test failed", stderr); return 124;', 256, 1)
        self.assertEqual(result["app_output"], "test failed")
        self.assertEqual((result["status"], result["guest_exit_code"]), ("failed", 124))

    def test_signal_is_not_normal_exit(self):
        result = self.run_app("raise(SIGTERM); return 0;", 256, 1)
        self.assertEqual((result["status"], result["guest_signal"]), ("failed", 15))
        self.assertIsNone(result["guest_exit_code"])

    def test_output_limit(self):
        result = self.run_app("for (int i=0; i<4097; i++) putchar('a'); return 0;", 256, 2)
        self.assertEqual((result["status"], result["output_bytes"]), ("log_overflow", 4096))

    def test_timeout(self):
        result = self.run_app("sleep(30); return 0;", 256, 124, timeout=5)
        self.assertEqual(result["status"], "timed_out")
        self.assertNotIn("guest_exit_code", result)


if __name__ == "__main__":
    unittest.main()
