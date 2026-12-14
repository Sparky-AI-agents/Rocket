"""VM setup stays explicit; errors omit operator-supplied paths."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from rocket_linux_vm import __main__ as cli
from rocket_linux_vm.preparation import IntegrityError, prepare


class PreparationCLI(unittest.TestCase):
    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["rocket_linux_vm", *args]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main()
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(err.getvalue(), "")
        return code, json.loads(out.getvalue())

    def test_invalid_options_never_start_preparation(self):
        with patch.object(cli, "prepare") as start:
            for args in [
                ("--d",), ("--down",), ("--download", "--download"),
                ("--download", "--tools", "other-local-dir"),
                ("--packages", "local", "--packages", "other-local-dir"),
                ("--download", "--packages", "local"),
                ("--example-path=private-local-name",), (),
            ]:
                with self.subTest(args=args):
                    code, report = self.invoke("prepare", "--tools", "staged", *args)
                    self.assertEqual(code, 2)
                    self.assertEqual(report, {"status": "refused", "reason": "invalid_arguments"})
            start.assert_not_called()

    def test_exact_network_opt_in_and_offline_mode_remain_distinct(self):
        with patch.object(cli, "prepare") as start:
            code, report = self.invoke("prepare", "--tools=dest", "--download")
            self.assertEqual((code, report), (0, {"status": "prepared"}))
            start.assert_called_once_with(Path("dest"), None)
            start.reset_mock()
            code, report = self.invoke("prepare", "--tools", "dest", "--packages", "local")
            self.assertEqual((code, report), (0, {"status": "prepared"}))
            start.assert_called_once_with(Path("dest"), Path("local"))

    def test_preparation_error_codes_do_not_copy_exception_text(self):
        for error, expected in [
            (FileExistsError("private-local-name"), "tools_already_exist"),
            (PermissionError("private-local-name"), "permission_denied"),
            (IntegrityError("private-local-name"), "component_verification_failed"),
            (OSError("private-local-name"), "host_io_error"),
            (subprocess.TimeoutExpired(["tool", "private-local-name"], 10), "tool_timeout"),
            (subprocess.CalledProcessError(1, ["tool", "private-local-name"]), "tool_failed"),
            (ValueError("private-local-name"), "invalid_configuration"),
        ]:
            with self.subTest(expected=expected), patch.object(cli, "prepare", side_effect=error):
                code, report = self.invoke("prepare", "--tools", "private-local-name",
                                           "--packages", "offline")
                self.assertEqual((code, report), (2, {"status": "preparation_failed",
                                                      "reason": expected}))

    def test_tool_stdio_not_forwarded(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch("rocket_linux_vm.preparation.verified_copy") as copy, \
                patch("rocket_linux_vm.preparation.subprocess.run") as run:
            # No requests or extraction: preparation stops at the first simulated tool failure.
            run.side_effect = subprocess.CalledProcessError(1, ["tool", "private-local-name"])
            for packages in (None, Path(folder)):
                with self.subTest(network=packages is None), self.assertRaises(subprocess.CalledProcessError):
                    prepare(Path(folder) / "unused", packages)
                for name in ("stdin", "stdout", "stderr"):
                    self.assertEqual(run.call_args.kwargs[name], subprocess.DEVNULL)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(copy.call_count, 1)

    def test_real_cli_refuses_existing_cache_without_revealing_its_name(self):
        with tempfile.TemporaryDirectory(prefix="private-local-name-") as folder:
            p = subprocess.run([sys.executable, "-B", "-m", "rocket_linux_vm",
                                "prepare", "--tools", folder, "--packages", folder],
                               capture_output=True, text=True, timeout=10)
        self.assertEqual((p.returncode, p.stderr), (2, ""))
        self.assertEqual(json.loads(p.stdout), {"status": "preparation_failed",
                                                "reason": "tools_already_exist"})


if __name__ == "__main__":
    unittest.main()
