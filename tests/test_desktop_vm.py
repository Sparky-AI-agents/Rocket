"""Desktop acceptance for the optional fixed Linux VM diagnostic."""

from pathlib import Path
import os
import sys
from threading import Event, get_ident
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from rocket_desktop.vm import (GuestCheck, RAM_CHOICES, guest_output, guest_summary,
                               prepare_guest, vm_available)
from rocket_native import capabilities


HOST = {"os": "linux", "arch": "x86_64", "available": True}
CACHE = str(Path.cwd() / "prepared-tools")
SUCCESS = dict(backend="qemu-tcg", os="linux", arch="x86_64", status="passed", fixture="pass",
               configured_guest_mib=2048, guest_ram_kib=2_020_832,
               qemu_sampled_peak_rss_kib=252_000, qemu_exit_code=0,
               guest_exit_code=0, boot_to_exit_ms=3213.1, serial_log="booted")


class TestGuestContract(unittest.TestCase):
    def test_optional_backend_and_incompatible_hosts(self):
        with patch("rocket_desktop.vm.find_spec", return_value=None):
            self.assertFalse(vm_available(HOST))
            with self.assertRaises(ValueError):
                prepare_guest(HOST, CACHE, "256", "1")
        with patch("rocket_desktop.vm.find_spec", return_value=True):
            for change in (dict(arch="arm64"), dict(os="windows"), dict(available=False)):
                self.assertFalse(vm_available({**HOST, **change}))

    @patch("rocket_desktop.vm.find_spec", return_value=True)
    def test_supported_profiles_only(self, unused):
        for size in RAM_CHOICES:
            job = prepare_guest(HOST, CACHE, size, "120")
            self.assertEqual(job, GuestCheck(Path(CACHE), int(size), 120))
        for size in ("", "0", "-256", "2GB", "4", "1025", "4096"):
            with self.assertRaises(ValueError):
                prepare_guest(HOST, CACHE, size, "30")
        for timeout in ("", "0", "-12", "1.0", "121", "٣", "9" * 5000):
            with self.assertRaises(ValueError):
                prepare_guest(HOST, CACHE, "1024", timeout)

    @patch("rocket_desktop.vm.find_spec", return_value=True)
    def test_directories_must_be_explicit(self, unused):
        for path in ("", "relative", "~", "https://example.org", CACHE + "\x00",
                     CACHE + "\n", CACHE + "\t", CACHE + "\u202e", CACHE + "x" * 5000):
            with self.assertRaises(ValueError):
                prepare_guest(HOST, path, "2048", "30")

    def test_only_fixed_fixture_and_no_native_fallback(self):
        with patch.dict(sys.modules, {"rocket_linux_vm": None}), patch("rocket_native.run_native") as native:
            report = GuestCheck(Path(CACHE), 256, 5).execute()
            self.assertEqual(report["status"], "unavailable")
            native.assert_not_called()
        from types import SimpleNamespace
        from unittest.mock import Mock
        smoke = Mock(return_value=SUCCESS)
        with patch.dict(sys.modules, {"rocket_linux_vm": SimpleNamespace(run_smoke=smoke)}):
            self.assertEqual(GuestCheck(Path(CACHE), 2048, 5).execute(), SUCCESS)
            smoke.assert_called_once_with(Path(CACHE), fixture="pass", ram_mib=2048, timeout_s=5)
            self.assertEqual(GuestCheck(Path(CACHE), 256, 5).execute(), {"status": "boot_error"})

    def test_emulator_exit_does_not_prove_success(self):
        self.assertTrue(guest_summary(SUCCESS)[2])
        for change in ({"guest_exit_code": 42}, {"fixture": "fail"}, {"qemu_exit_code": -9},
                       {"qemu_exit_code": False}, {"guest_exit_code": False}, {"guest_ram_kib": 0},
                       {"boot_to_exit_ms": None}, {"arch": "arm64"}, {"os": "windows"},
                       {"backend": "native"}, {"status": "failed"}, {"status": "timed_out"},
                       {"status": "unexpected_success"}, {"status": "log_overflow"},
                       {"status": "refused"}, {"status": "boot_error"}):
            self.assertFalse(guest_summary({**SUCCESS, **change})[2])
        self.assertFalse(guest_summary({"status": "passed", "qemu_exit_code": 0})[2])

    def test_metrics_and_inert_serial_output(self):
        text = guest_output({**SUCCESS, "serial_log": "\x1b[31m\u202e"})
        for item in ("2048 MiB", "2,020,832 KiB", "252,000 KiB", r"\x1b[31m\u202e"):
            self.assertIn(item, text)
        self.assertEqual(guest_output({}).count("Not measured"), 2)


class TestDesktopGuest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import tkinter as tk
        except ImportError as exc:
            raise unittest.SkipTest("Tk absent") from exc
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("graphical session absent") from exc
        cls.addClassCleanup(cls.root.destroy)

    def ui(self, available=True):
        from rocket_desktop.__main__ import Desktop
        with patch("rocket_desktop.__main__.vm_available", return_value=available):
            ui = Desktop(self.root)
        self.root.update()
        for child in self.root.winfo_children():
            self.addCleanup(child.destroy)
        return ui

    def wait(self, ui, seconds=5):
        deadline = monotonic() + seconds
        while ui.running and monotonic() < deadline:
            self.root.update()
            sleep(.01)
        self.assertFalse(ui.running)

    def test_missing_module_disables_mode_without_affecting_native(self):
        ui = self.ui(False)
        self.assertTrue(ui.vm_tab.instate(["disabled"]))
        ui.vm_tab.invoke()
        ui.switch(True)
        self.assertFalse(ui.vm_mode)
        ui.sample.invoke()
        ui.trust.invoke()
        ui.run.invoke()
        self.wait(ui)
        self.assertIn("Rocket ready!", ui.logs.get("1.0", "end"))

    def test_mode_change_clears_permission_and_preserves_native_fields(self):
        ui = self.ui()
        ui.sample.invoke()
        path = ui.path.get()
        ui.trust.invoke()
        ui.vm_tab.invoke()
        self.root.update()
        self.assertTrue(ui.vm_mode)
        self.assertFalse(ui.confirmed.get())
        self.assertFalse(ui.native_panel.winfo_ismapped())
        self.assertTrue(ui.vm_run.instate(["disabled"]))
        with patch("rocket_desktop.__main__.filedialog.askdirectory", return_value=CACHE):
            ui.browse()
        self.assertEqual(ui.tools.get(), CACHE)
        self.assertFalse(ui.vm_run.instate(["disabled"]))
        self.root.geometry("880x608")
        self.root.update()
        self.assertGreaterEqual(ui.vm_run.winfo_height(), 34)
        self.assertGreaterEqual(ui.memory.winfo_height(), 18)
        ui.native_tab.invoke()
        self.assertEqual(ui.path.get(), path)
        self.assertTrue(ui.run.instate(["disabled"]))

    def test_vm_execution_off_ui_thread_and_locked_mode(self):
        ui = self.ui()
        ui.vm_tab.invoke()
        ui.tools.set(CACHE)
        started, finish = Event(), Event()
        callers = []

        def run():
            callers.append(get_ident())
            started.set()
            finish.wait(3)
            return SUCCESS

        with patch.object(GuestCheck, "execute", side_effect=run) as execute, \
                patch("rocket_desktop.vm.vm_available", return_value=True), \
                patch("rocket_native.run_native") as native:
            ui.vm_run.invoke()
            try:
                self.assertTrue(started.wait(2))
                self.assertNotEqual(callers, [get_ident()])
                ui.native_tab.invoke()
                ui.switch(False)
                ui.launch()
                self.assertTrue(ui.vm_mode)
                self.assertTrue(ui.memory.instate(["disabled"]))
                self.assertEqual(execute.call_count, 1)
                native.assert_not_called()
            finally:
                finish.set()
                self.wait(ui)
        self.assertEqual(ui.state["text"], "VM check passed")
        self.assertEqual(str(ui.metrics[0]["text"]), "0")
        self.assertEqual(ui.metrics[1]["text"], "3.21 s")
        self.assertTrue(ui.memory.instate(["readonly"]))
        self.assertIn("2,020,832 KiB", ui.logs.get("1.0", "end"))
        self.assertEqual(str(ui.logs["state"]), "disabled")

    def test_missing_vm_evidence_does_not_turn_green(self):
        from rocket_desktop.__main__ import RED
        ui = self.ui()
        ui.switch(True)
        ui.tools.set(CACHE)
        raw = dict(SUCCESS, qemu_exit_code=False, guest_ram_kib="unknown")
        with patch("rocket_desktop.vm.vm_available", return_value=True), \
                patch.object(GuestCheck, "execute", return_value=raw):
            ui.launch()
            self.wait(ui)
        self.assertEqual(ui.state["text"], "VM check incomplete")
        self.assertEqual(str(ui.state["fg"]), RED)
        self.assertEqual(str(ui.metrics[0]["text"]), "—")

    def test_invalid_cache_timeout_and_failed_app(self):
        ui = self.ui()
        ui.switch(True)
        ui.tools.set(CACHE)
        with patch("rocket_desktop.vm.vm_available", return_value=True):
            for status, label, code in (("unavailable", "VM unavailable", None),
                                        ("timed_out", "VM time limit reached", None),
                                        ("failed", "Guest app failed", 42)):
                result = dict(backend="qemu-tcg", os="linux", arch="x86_64",
                              status=status, qemu_exit_code=0)
                if code is not None:
                    result = dict(SUCCESS, status=status, guest_exit_code=code)
                with patch.object(GuestCheck, "execute", return_value=result):
                    ui.launch()
                    self.wait(ui)
                self.assertEqual(ui.state["text"], label)
                self.assertEqual(str(ui.metrics[0]["text"]), str(code) if code else "—")

    @unittest.skipUnless(os.environ.get("ROCKET_VM_TEST_TOOLS") and vm_available(capabilities()),
                         "provide a prepared cache and Linux VM backend to boot the guest")
    def test_genuine_linux_vm_from_desktop(self):
        ui = self.ui()
        ui.vm_tab.invoke()
        ui.tools.set(str(Path(os.environ["ROCKET_VM_TEST_TOOLS"]).resolve()))
        ui.ram.set("2048")
        ui.vm_run.invoke()
        self.wait(ui, seconds=65)
        self.assertEqual(ui.state["text"], "VM check passed")
        log = ui.logs.get("1.0", "end")
        for evidence in ("2048 MiB", "ROCKET_BOOT", "ROCKET_APP", "ROCKET_EXIT", "Power down"):
            self.assertIn(evidence, log)


if __name__ == "__main__":
    unittest.main()
