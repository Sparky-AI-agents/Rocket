"""Desktop contract tests; live widget cases also require a graphical session."""

import json
from pathlib import Path
import sys
from threading import Event, get_ident
import time
import unittest
from unittest.mock import patch

from rocket_desktop import Request, example, prepare, safe_text, summary
from rocket_native import capabilities

HOST = capabilities()


class TestContract(unittest.TestCase):
    def request(self, **changes):
        fields = dict(host=HOST, target=HOST["os"], path=sys.executable, raw_args="[]",
                      timeout="30", confirmed=True)
        return prepare(**{**fields, **changes})

    def test_strings_survive_without_shell_splitting(self):
        args = ["", "a b", "single'quote", "$name", "--", "x.tar.gz", "مجلد"]
        self.assertEqual(self.request(raw_args=json.dumps(args)).argv, (sys.executable, *args))
        self.assertEqual(self.request(raw_args="").argv, (sys.executable,))

    def test_timeout_bounds(self):
        for timeout in ("0", "-2", "1.5", "1e2", "₂", "٣", "301", "9" * 9000, ""):
            with self.subTest(timeout=timeout[:8]), self.assertRaises(ValueError):
                self.request(timeout=timeout)
        self.assertEqual(self.request(timeout="300").seconds, 300)

    def test_wrong_host_never_falls_back(self):
        with self.assertRaises(ValueError):
            self.request(target="windows" if HOST["os"] == "linux" else "linux")
        with self.assertRaises(ValueError):
            self.request(host={**HOST, "available": False})

    def test_requires_local_confirmation(self):
        for value in (None, False, "true", 1):
            with self.assertRaises(ValueError):
                self.request(confirmed=value)

    def test_path_and_argument_limits(self):
        for path in ("", "local", "../trusted", sys.executable + "\x00"):
            with self.assertRaises(ValueError):
                self.request(path=path)
        for raw in ('{"trusted":true}', '"--foo"', '[1]', '["\\t"]', '["\\ud800"]',
                    '["\\u202e"]', '["\\u0000"]', '["\\n"]', '[' * 4000, ' ' * 17_000):
            with self.subTest(raw=raw[:16]), self.assertRaises(ValueError):
                self.request(raw_args=raw)

    def test_output_is_inert(self):
        self.assertEqual(safe_text("\x1b[1mOK\n\t\x00\u202e"), r"\x1b[1mOK" + "\n\t" + r"\x00\u202e")

    def test_result_labels_do_not_claim_gui_rendered(self):
        raw = dict(backend="native", os="linux", arch="x86_64", status="exited",
                   exit_code=0, elapsed_ms=1)
        label, note = summary(raw)
        for change in (dict(exit_code=False), dict(elapsed_ms=None), dict(isolated=True),
                       dict(status="cancelled", started=True)):
            self.assertNotEqual(summary({**raw, **change})[0], label)
        self.assertEqual(label, "Exited normally")
        self.assertIn("not checked", note)
        for status in ("refused", "launch_error", "runner_error", "timed_out", "exited"):
            self.assertNotEqual(summary({"status": status, "exit_code": 2, "reason": "x"})[0], label)

    def test_wrong_native_target_cannot_be_reported_as_exited(self):
        raw = dict(backend="native", os="linux", arch="arm64", status="exited",
                   exit_code=0, elapsed_ms=1)
        with patch("rocket_native.run_native", return_value=raw):
            request = Request("linux", "x86_64", (sys.executable,), 1)
            self.assertEqual(request.execute(), {"status": "runner_error"})

    def test_example_never_forks_a_frozen_frontend(self):
        with patch.object(sys, "frozen", True, create=True), self.assertRaises(ValueError):
            example()

    @unittest.skipUnless(HOST["available"], "no native runner")
    def test_real_local_example(self):
        path, raw = example()
        report = self.request(path=path, raw_args=raw).execute()
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["stdout"].strip(), "Rocket ready!")
        self.assertFalse(report["isolated"])


class TestDesktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import tkinter as tk
        except ImportError as exc:
            raise unittest.SkipTest("Tk unavailable") from exc
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("no graphical display") from exc
        cls.addClassCleanup(cls.root.destroy)

    def setUp(self):
        from rocket_desktop.__main__ import Desktop
        self.desktop = Desktop(self.root)
        self.root.update()
        for child in self.root.winfo_children():
            self.addCleanup(child.destroy)

    def wait(self):
        deadline = time.monotonic() + 5
        while self.desktop.running and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.005)
        self.assertFalse(self.desktop.running)

    def test_compatibility_button_is_visible_and_never_trusts_or_launches_an_app(self):
        import tkinter as tk

        header = self.root.winfo_children()[0]
        button = next(w for w in header.winfo_children()
                      if w.winfo_class() == "TButton" and w["text"] == "Compatibility")
        with patch.object(Request, "execute") as execute:
            button.invoke()
            self.root.update()
            dialog = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
            labels = [w["text"] for w in dialog.winfo_children() if isinstance(w, tk.Label)]
            self.assertIn("Local check only. No app was started.", labels)
            self.assertTrue(any("Windows" in line for line in labels))
            self.assertTrue(any("macOS" in line for line in labels))
            self.assertFalse(self.desktop.confirmed.get())
            self.assertFalse(self.desktop.running)
            execute.assert_not_called()
            next(w for w in dialog.winfo_children() if w.winfo_class() == "TButton").invoke()
            self.assertFalse(dialog.winfo_exists())

    def test_first_launch_and_reconfirmation(self):
        ui = self.desktop
        self.assertFalse(ui.running)
        self.assertFalse(ui.confirmed.get())
        self.assertTrue(ui.run.instate(["disabled"]))
        ui.sample.invoke()
        ui.launch()
        self.assertFalse(ui.running)
        self.assertIn("trust", ui.notice["text"])
        for name in ("arguments", "path", "timeout"):
            ui.trust.invoke()
            self.assertTrue(ui.confirmed.get())
            variable = getattr(ui, name)
            variable.set(variable.get() + "a")
            self.assertFalse(ui.confirmed.get())
            self.assertTrue(ui.run.instate(["disabled"]))

    def test_browse_replaces_old_args(self):
        ui = self.desktop
        ui.sample.invoke()
        ui.trust.invoke()
        with patch("rocket_desktop.__main__.filedialog.askopenfilename", return_value=sys.executable):
            ui.browse()
        self.assertFalse(ui.confirmed.get())
        self.assertEqual(ui.arguments.get(), "[]")

    def test_native_example_shows_the_last_result(self):
        ui = self.desktop
        ui.sample.invoke()
        ui.trust.invoke()
        ui.run.invoke()
        self.wait()
        self.assertIn("Rocket ready!", ui.logs.get("1.0", "end"))
        self.assertEqual(str(ui.logs["state"]), "disabled")
        self.assertIn(Path(sys.executable).name[-15:], ui.run_label["text"])
        self.assertFalse(ui.confirmed.get())
        self.assertTrue(ui.run.instate(["disabled"]))

    def test_malformed_native_completion_does_not_turn_green(self):
        from rocket_desktop.__main__ import RED
        ui = self.desktop
        raw = dict(backend="native", os="linux", arch="x86_64", status="exited",
                   exit_code=False, elapsed_ms="unknown")
        with patch.object(Request, "execute", return_value=raw):
            ui.sample.invoke()
            ui.trust.invoke()
            ui.run.invoke()
            self.wait()
        self.assertEqual(ui.state["text"], "Runner error")
        self.assertEqual(str(ui.state["fg"]), RED)
        self.assertEqual(str(ui.metrics[0]["text"]), "—")

    def test_worker_off_ui_thread_and_close_guard(self):
        ui = self.desktop
        started, finish = Event(), Event()
        callers = []

        def stand_in():
            callers.append(get_ident())
            started.set()
            finish.wait(2)
            return {"backend": "native", "os": "linux", "arch": "x86_64",
                    "status": "timed_out", "exit_code": -9, "stdout": "\x1b",
                    "stdout_truncated": True, "stderr": "details"}

        with patch.object(Request, "execute", side_effect=stand_in) as execute:
            ui.sample.invoke()
            ui.trust.invoke()
            ui.run.invoke()
            try:
                self.assertTrue(started.wait(2))
                self.assertNotEqual(callers, [get_ident()])
                ui.launch()
                ui.close()
                self.root.update()
                self.assertEqual(execute.call_count, 1)
                self.assertIn("Wait", ui.notice["text"])
                self.assertTrue(ui.path_entry.instate(["disabled"]))
            finally:
                finish.set()
                self.wait()
        self.assertEqual(ui.state["text"], "Time limit reached")
        logs = ui.logs.get("1.0", "end")
        self.assertIn(r"\x1b", logs)
        self.assertIn("[Output truncated]", logs)
        self.assertIn("details", logs)

    def test_review_is_a_read_only_preview(self):
        import tkinter as tk
        ui = self.desktop
        ui.sample.invoke()
        ui.arguments.set('["a b", ""]')
        ui.inspect.invoke()
        self.root.update()
        review = next(child for child in self.root.winfo_children() if isinstance(child, tk.Toplevel))
        try:
            view = next(widget for frame in review.winfo_children()
                        for widget in frame.winfo_children() if isinstance(widget, tk.Text))
            self.assertIn('"a b"', view.get("1.0", "end"))
            self.assertIn('""', view.get("1.0", "end"))
            self.assertEqual(str(view["state"]), "disabled")
            self.assertFalse(ui.confirmed.get())
            self.assertFalse(ui.running)
        finally:
            review.destroy()

    def test_foreground_timeout(self):
        ui = self.desktop
        ui.sample.invoke()
        ui.arguments.set(json.dumps(["-I", "-S", "-c", "import time; time.sleep(2)"]))
        ui.timeout.set("1")
        ui.trust.invoke()
        ui.run.invoke()
        self.wait()
        self.assertEqual(ui.state["text"], "Time limit reached")
        self.assertFalse(ui.confirmed.get())

    def test_nonzero_exit(self):
        ui = self.desktop
        ui.sample.invoke()
        ui.arguments.set(json.dumps(["-I", "-S", "-c", "raise SystemExit(7)"]))
        ui.trust.invoke()
        ui.run.invoke()
        self.wait()
        self.assertEqual(ui.state["text"], "Nonzero exit")
        self.assertEqual(str(ui.metrics[0]["text"]), "7")

    def test_entry_failure_is_recoverable(self):
        ui = self.desktop
        with patch.object(Request, "execute", side_effect=OSError("private failure")):
            ui.sample.invoke()
            ui.trust.invoke()
            ui.run.invoke()
            self.wait()
        self.assertEqual(ui.state["text"], "Runner error")
        self.assertNotIn("private", ui.logs.get("1.0", "end"))
        self.assertFalse(ui.sample.instate(["disabled"]))

    def test_narrow_layout_and_tab_traversal(self):
        self.root.geometry("880x608")
        self.root.update()
        ui = self.desktop
        ui.sample.invoke()
        ui.trust.invoke()
        self.root.update()
        self.assertEqual(ui.trust.tk_focusNext(), ui.run)
        self.assertGreaterEqual(ui.run.winfo_height(), 34)
        self.assertGreaterEqual(ui.trust.winfo_height(), 14)
        self.assertGreaterEqual(ui.logs.winfo_width(), 270)


if __name__ == "__main__":
    unittest.main()
