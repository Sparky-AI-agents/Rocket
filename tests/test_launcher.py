"""Launcher behavior, with real Tk widgets when a display is available."""

from pathlib import Path
from queue import Empty, Queue
import contextlib
import io
import sys
import time
import unittest
from unittest.mock import patch

try:
    import tkinter as tk
    from rocket_desktop import __main__ as entry
    from rocket_desktop import launch
except ImportError:
    tk = None

PIN = "e2" * 32
APP = str(Path.cwd() / "trusted Windows sample.exe")
IMAGE = str(Path.cwd() / "trusted mac sample.dmg")


@unittest.skipUnless(tk, "Tk is not installed")
class Entry(unittest.TestCase):
    def test_argument_does_not_autorun_file(self):
        with patch.object(tk, "Tk") as start, contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as err:
            entry.main([APP])
        self.assertEqual(err.exception.code, 2)
        start.assert_not_called()

    def test_default_and_explicit_legacy_entry(self):
        with patch.object(tk, "Tk"), patch.object(launch, "Launcher") as focus, \
                patch.object(entry, "Desktop") as legacy:
            entry.main([])
            focus.assert_called_once()
            legacy.assert_not_called()
            entry.main(["--advanced"])
            focus.assert_called_once()
            legacy.assert_called_once()


@unittest.skipUnless(tk, "Tk is not installed")
class Widgets(unittest.TestCase):
    def setUp(self):
        self.root = None
        try:
            self.root = tk.Tk()
        except tk.TclError as err:
            self.skipTest(str(err))
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.ui = launch.Launcher(self.root)

    def finish(self):
        until = time.monotonic() + 3
        while self.ui.running and time.monotonic() < until:
            self.root.update()
            time.sleep(.005)
        self.assertFalse(self.ui.running, "background task did not finish")

    def test_picker_only_offers_exe_and_dmg_and_cancel_does_nothing(self):
        self.assertTrue(self.ui.action.instate(["disabled"]))
        with patch.object(launch.filedialog, "askopenfilename", return_value="") as choose:
            self.ui.choose.invoke()
        filters = choose.call_args.kwargs["filetypes"]
        self.assertEqual(len(filters), 1)
        self.assertEqual(set(filters[0][1]), {"*.exe", "*.EXE", "*.dmg", "*.DMG"})
        self.assertIsNone(self.ui.path)

    def test_exe_needs_current_trust_and_the_reviewed_pin(self):
        row = {"status": "candidate", "backend": "native-windows", "sha256": PIN}
        with patch.object(launch, "inspect_exe", return_value=row) as inspect, \
                patch.object(launch, "open_exe", return_value={"status": "started",
                                                               "launched": True}) as start:
            self.ui.set_file(APP)
            self.finish()
            inspect.assert_called_once_with(Path(APP))
            self.assertIn(PIN, self.ui.digest["text"])
            self.assertTrue(self.ui.action.instate(["disabled"]))
            self.ui.activate()
            start.assert_not_called()
            self.ui.permission.invoke()
            self.ui.set_file(APP)
            self.finish()
            self.assertFalse(self.ui.trust.get())
            self.ui.permission.invoke()
            self.ui.action.invoke()
            self.finish()
            start.assert_called_once_with(Path(APP), sha256=PIN, trust_local_build=True)
            self.assertFalse(self.ui.trust.get())
            self.assertIn("did not verify", self.ui.info["text"])

    def test_linux_private_display_is_labeled_test(self):
        info = {"status": "candidate", "backend": "wine-xvfb", "sha256": PIN}
        with patch.object(launch, "inspect_exe", return_value=info), \
                patch.object(launch, "open_exe", return_value={"status": "exited"}) as test:
            self.ui.set_file(APP)
            self.finish()
            self.assertIn("not open an interactive window", self.ui.info["text"])
            self.assertEqual(self.ui.action["text"], "Test in Wine")
            self.ui.permission.invoke()
            self.ui.action.invoke()
            self.finish()
            test.assert_called_once_with(Path(APP), sha256=PIN, trust_local_build=True)
            self.assertIn("did not verify an app window", self.ui.info["text"])

    def test_unsupported_and_missing_runtimes_do_not_launch(self):
        self.ui.host = {"os": "linux", "arch": "x86_64"}
        result = {"status": "unavailable", "reason": "missing_tools", "missing": ["wine64"],
                  "sha256": PIN}
        with patch.object(launch, "open_dmg") as dmg, patch.object(launch, "open_exe") as exe, \
                patch.object(launch, "inspect_exe", return_value=result):
            self.ui.set_file(IMAGE)
            self.assertIn("requires macOS", self.ui.info["text"])
            self.ui.permission.invoke()
            self.ui.activate()
            dmg.assert_not_called()
            self.ui.set_file(APP)
            self.finish()
            self.assertIn("wine64", self.ui.info["text"])
            self.ui.permission.invoke()
            self.ui.activate()
            exe.assert_not_called()

    def test_mac_list_and_app_require_separate_consent(self):
        self.ui.host = {"os": "macos", "arch": "arm64"}
        apps = [{"name": "A.app", "architectures": ["arm64"]},
                {"name": "B.app", "architectures": ["arm64"]},
                {"name": "X.app", "architectures": ["x86_64"]}]
        reports = [{"status": "inspected", "apps": apps, "sha256": PIN},
                   {"status": "opened", "launched": True}]
        with patch.object(launch, "open_dmg", side_effect=reports) as dmg:
            self.ui.set_file(IMAGE)
            self.ui.activate()
            dmg.assert_not_called()
            self.ui.permission.invoke()
            self.ui.action.invoke()
            self.finish()
            dmg.assert_called_once_with(Path(IMAGE))
            self.assertEqual(self.ui.app_pick.current(), -1)
            self.assertFalse(self.ui.trust.get())
            self.assertTrue(self.ui.action.instate(["disabled"]))
            self.ui.app_pick.current(0)
            self.ui.choose_app()
            self.ui.permission.invoke()
            self.ui.app_pick.current(1)
            self.ui.choose_app()
            self.assertFalse(self.ui.trust.get())
            self.ui.app_pick.current(2)
            self.ui.choose_app()
            self.assertTrue(self.ui.permission.instate(["disabled"]))
            self.ui.app_pick.current(1)
            self.ui.choose_app()
            self.ui.permission.invoke()
            self.ui.action.invoke()
            self.finish()
            self.assertEqual(dmg.call_args.args, (Path(IMAGE),))
            self.assertEqual(dmg.call_args.kwargs, {"app": "B.app", "trusted": True,
                                                   "expected_sha256": PIN})
            self.assertIn("did not verify", self.ui.info["text"])

    def test_background_review_does_not_block_tk(self):
        gate = Queue()
        code = Queue()

        def inspect(_):
            code.put("worker")
            try:
                gate.get(timeout=2)
            except Empty:
                return {"status": "runner_error"}
            return {"status": "candidate", "backend": "native-windows", "sha256": PIN}

        with patch.object(launch, "inspect_exe", side_effect=inspect):
            self.ui.set_file(APP)
            self.assertEqual(code.get(timeout=1), "worker")
            self.assertTrue(self.ui.running)
            self.root.after(0, lambda: code.put("main window"))
            self.root.update()
            self.assertEqual(code.get(timeout=1), "main window")
            self.assertTrue(self.ui.choose.instate(["disabled"]))
            gate.put(True)
            self.finish()
