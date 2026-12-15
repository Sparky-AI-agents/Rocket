"""Rocket's two-format, opt-in desktop launcher."""

from pathlib import Path
from queue import Empty, Queue
import re
import sys
from threading import Thread
import tkinter as tk
from tkinter import filedialog, ttk
from unicodedata import category

from rocket_native import capabilities
from rocket_open_exe import inspect_exe, open_exe
from rocket_open_dmg import open_dmg

INK, MUTED, WHITE, PANEL, GOLD = "#171717", "#5b5b56", "#fffefa", "#f5f4ee", "#ffdb60"

REASONS = {
    "absolute_local_exe_required": "Choose a Windows .exe file from a local folder.",
    "app_changed": "The file changed while Rocket was reading it. Choose it again.",
    "app_size": "This file is too large or empty.",
    "arch_mismatch": "This app does not match this computer's architecture.",
    "attach_failed": "macOS could not mount this disk image read-only.",
    "eject_failed": "macOS did not eject the disk image. Eject it in Finder before retrying.",
    "image_changed": "The disk image changed after review. Choose it again.",
    "image_unavailable": "Rocket could not read this disk image.",
    "invalid_path": "Rocket could not read this local executable. Choose a trusted local build.",
    "invalid_signature": "macOS could not verify the app’s signature.",
    "launch_services_failed": "macOS could not open the selected app.",
    "mac_host_required": "Opening a Mac app from a .dmg requires macOS.",
    "macos_policy_rejected": "macOS security checks did not approve this app.",
    "namespace_or_runtime_failed": "The required Wine runtime or its private display could not start.",
    "native_launch_failed": "Windows could not start this executable.",
    "native_pe_required": "This is not a supported native Windows executable.",
    "no_supported_app": "No supported app was found at the top level of this disk image.",
    "regular_dmg_required": "Choose a regular local .dmg file.",
    "sha256_mismatch": "The executable changed after review. Choose it again.",
    "unsupported_host": "No Windows app runner is available on this host.",
    "win64_gui_required": "The Linux Wine test needs a standalone x64 Windows GUI build.",
    "wine_exit": "Wine reported an unsuccessful exit.",
}


def display_name(value):
    return "".join(ch if category(ch)[0] != "C" else "\ufffd" for ch in value)


class Launcher:
    def __init__(self, root):
        self.root = root
        self.host = capabilities()
        self.running = False
        self.messages = Queue()
        self.path = None
        self.kind = None
        self.pin = None
        self.mode = None
        self.apps = []
        self.trust = tk.BooleanVar(root, False)
        self.path_text = tk.StringVar(root, "No file selected")
        self.app_text = tk.StringVar(root)

        root.title("Rocket")
        root.configure(background=WHITE)
        root.geometry("600x495")
        root.minsize(550, 465)
        root.protocol("WM_DELETE_WINDOW", self.close)
        platform = "Command" if root.tk.call("tk", "windowingsystem") == "aqua" else "Control"
        root.bind(f"<{platform}-o>", self.browse)

        style = ttk.Style(root)
        style.configure("Rocket.TButton", padding=(13, 9))
        style.configure("Rocket.TCheckbutton", padding=(0, 5))
        frame = tk.Frame(root, bg=WHITE, padx=30, pady=22)
        frame.pack(fill="both", expand=True)
        brand = tk.Frame(frame, bg=WHITE)
        brand.pack(fill="x")
        mark = tk.Canvas(brand, bg=WHITE, width=30, height=30, highlightthickness=0)
        mark.create_oval(1, 1, 29, 29, fill=GOLD, outline="")
        mark.create_polygon(8, 15, 23, 7, 18, 23, 14, 17, fill=INK, outline="")
        mark.pack(side="left")
        self.label(brand, "Rocket", 13, bold=True).pack(side="left", padx=8)
        self.label(frame, "Open an app", 27, bold=True).pack(anchor="w", pady=(16, 4))
        self.label(frame, "Choose a trusted Windows .exe or Mac .dmg.", 11, MUTED).pack(anchor="w")

        row = tk.Frame(frame, bg=WHITE)
        row.pack(fill="x", pady=(18, 8))
        self.path_view = ttk.Entry(row, textvariable=self.path_text, state="readonly", width=10)
        self.path_view.pack(side="left", fill="x", expand=True, ipady=4)
        self.choose = ttk.Button(row, text="Choose file\u2026", command=self.browse,
                                 style="Rocket.TButton")
        self.choose.pack(side="right", padx=(8, 0))

        self.review = tk.Frame(frame, bg=PANEL, padx=14, pady=12)
        self.review.pack(fill="x", pady=(0, 10))
        self.info = self.label(self.review, "", 11, wraplength=452)
        self.info.pack(fill="x")
        self.digest = self.label(self.review, "", 9, MUTED, wraplength=452)
        self.digest.pack(fill="x", pady=(4, 0))
        self.app_pick = ttk.Combobox(frame, textvariable=self.app_text, state="disabled")
        self.app_pick.bind("<<ComboboxSelected>>", self.choose_app)

        bottom = tk.Frame(frame, bg=WHITE)
        bottom.pack(side="bottom", fill="x")
        self.permission = ttk.Checkbutton(bottom, variable=self.trust, command=self.refresh,
                                          style="Rocket.TCheckbutton")
        self.permission.pack(anchor="w")
        self.action = ttk.Button(bottom, text="Open app", command=self.activate,
                                 style="Rocket.TButton")
        self.action.pack(fill="x", pady=(6, 0))
        self.say("Nothing runs until you review the file and choose to open it.")
        self.refresh()
        self.choose.focus_set()

    @staticmethod
    def label(parent, text, size, color=INK, *, bold=False, **kw):
        return tk.Label(parent, text=text, foreground=color, background=parent["bg"],
                        font=("TkDefaultFont", size, "bold" if bold else "normal"),
                        anchor="w", justify="left", **kw)

    def say(self, message):
        self.info.configure(text=message)

    def selection(self):
        idx = self.app_pick.current()
        return self.apps[idx] if 0 <= idx < len(self.apps) else None

    def refresh(self):
        mode = self.mode
        item = self.selection() if mode == "mac-open" else None
        allowed = bool(mode) and (mode != "mac-open"
                                or bool(item and self.host["arch"] in item["architectures"]))
        available = not self.running and allowed
        self.choose.configure(state="disabled" if self.running else "normal")
        self.permission.configure(
            state="normal" if available else "disabled",
            text={"mac-review": "I trust this disk image and its source.",
                  "mac-open": "I trust this disk image and the selected Mac app."}.get(
                      mode, "I trust this local build and its folder."))
        self.action.configure(
            state="normal" if available and self.trust.get() else "disabled",
            text={"mac-review": "List apps", "wine": "Test in Wine"}.get(mode, "Open app"))
        self.app_pick.configure(state="readonly" if mode == "mac-open" and not self.running
                                else "disabled")

    def browse(self, _=None):
        if not self.running:
            path = filedialog.askopenfilename(parent=self.root, title="Choose an app file",
                filetypes=(("Windows .exe or Mac .dmg", ("*.exe", "*.EXE", "*.dmg", "*.DMG")),))
            if path:
                self.set_file(path)
        return "break"

    def set_file(self, value):
        if self.running:
            return
        path = Path(value)
        self.path, self.mode, self.pin = None, None, None
        self.kind = path.suffix.lower()
        self.trust.set(False)
        self.apps = []
        self.app_text.set("")
        self.app_pick.configure(values=())
        self.app_pick.pack_forget()
        self.digest.configure(text="")
        self.path_text.set(display_name(str(path)))
        if not path.is_absolute() or self.kind not in {".exe", ".dmg"}:
            self.say("Choose a local .exe or .dmg file.")
        elif any(category(ch)[0] == "C" for ch in str(path)):
            self.say("Choose a path without hidden characters.")
        elif self.kind == ".dmg":
            if self.host["os"] != "macos":
                self.say("Opening a Mac app from a .dmg requires macOS. Nothing was mounted.")
            else:
                self.path, self.mode = path, "mac-review"
                self.say("Review the local path and trust its source before listing apps. "
                         "Rocket mounts it read-only and does not open any app.")
        else:
            self.path = path
            self.start("review-exe", "Inspecting the executable. Nothing is running.",
                       inspect_exe, path)
        self.refresh()

    def choose_app(self, _=None):
        self.trust.set(False)
        item = self.selection()
        if item:
            name = display_name(item["name"])
            if self.host["arch"] not in item["architectures"]:
                self.say(f"{name} does not match this Mac’s architecture.")
            else:
                self.say(f"{name} selected. Review and trust this app before opening it.")
        self.refresh()

    def activate(self):
        if self.running or not self.trust.get() or self.path is None:
            return
        if self.mode == "mac-review":
            self.start("review-dmg", "Listing apps from a read-only image. Nothing is running.",
                       open_dmg, self.path)
        elif self.mode == "mac-open" and self.pin:
            item = self.selection()
            if item and self.host["arch"] in item["architectures"]:
                self.start("open-dmg", "Waiting for macOS Open. Close the app when finished "
                           "so Rocket can eject the image.", open_dmg, self.path,
                           app=item["name"], trusted=True, expected_sha256=self.pin)
        elif self.mode in {"native", "wine"} and self.pin:
            note = ("Testing on a private Wine display. No interactive window will open."
                    if self.mode == "wine" else "Starting the app on Windows.")
            self.start("open-exe", note, open_exe, self.path, sha256=self.pin,
                       trust_local_build=True)

    def start(self, phase, note, handler, *args, **kwargs):
        self.running = True
        self.trust.set(False)
        self.say(note)
        self.refresh()

        def work():
            try:
                result = handler(*args, **kwargs)
            except Exception:
                result = {"status": "runner_error"}
            self.messages.put((phase, result))

        try:
            Thread(target=work, name="rocket-open-worker").start()
        except RuntimeError:
            self.messages.put((phase, {"status": "runner_error"}))
        self.root.after(25, self.poll)

    def poll(self):
        try:
            phase, result = self.messages.get_nowait()
        except Empty:
            self.root.after(60, self.poll)
            return
        self.running = False
        self.finish(phase, result)
        self.refresh()

    def finish(self, phase, result):
        status = result.get("status")
        if phase in ("review-exe", "review-dmg"):
            pin = result.get("sha256", "")
            if isinstance(pin, str) and re.fullmatch("[a-f0-9]{64}", pin):
                self.pin = pin
                self.digest.configure(text=f"SHA-256: {pin}")
        if phase == "review-exe" and status == "candidate" and self.pin:
            if result.get("backend") == "native-windows":
                self.mode = "native"
                self.say("Review the file before opening. It will run as you, without isolation.")
                return
            if result.get("backend") == "wine-xvfb":
                self.mode = "wine"
                self.say("Linux can only test this build on a private Wine display. "
                         "It will not open an interactive window.")
                return
        if phase == "review-dmg" and status == "inspected" and self.pin and result.get("apps"):
            self.mode, self.apps = "mac-open", result["apps"]
            self.app_pick.configure(values=[display_name(item["name"]) for item in self.apps])
            self.app_pick.pack(fill="x", pady=(0, 8))
            self.say("Choose the Mac app you want to open. No app has been started.")
            return

        if status == "started" and result.get("launched") is True and phase == "open-exe":
            text = "Windows started the app process. Rocket did not verify its window."
        elif status == "opened" and result.get("launched") is True and phase == "open-dmg":
            text = "macOS Open completed. Rocket did not verify the app window."
        elif status == "exited" and phase == "open-exe":
            text = "The Wine test exited. It did not verify an app window."
        elif status == "timed_out":
            text = ("The macOS Open wait ended. The app may still be running."
                    if phase == "open-dmg" else "The Wine test timed out. No window was verified.")
        elif result.get("reason") == "missing_tools" and phase == "review-exe":
            known = {"Xvfb", "xvfb-run", "xauth", "xkbcomp", "wine64", "bwrap", "python3"}
            missing = sorted(known.intersection(result.get("missing", ())))
            text = "The Linux Wine test is unavailable. Nothing ran."
            if missing:
                text += " Missing: " + ", ".join(missing) + "."
        else:
            text = REASONS.get(result.get("reason"), "Rocket could not complete this request.")
            if status != "launch_error":
                text += " No app launch was verified."
        if result.get("cleanup_required"):
            text += " Close the app if it’s open, then eject the disk image in Finder."
        self.say(text)
        if (result.get("reason") in {"image_changed", "sha256_mismatch", "app_changed"}
                or result.get("cleanup_required")):
            self.mode, self.pin = None, None
            self.digest.configure(text="")
            self.app_pick.pack_forget()

    def close(self):
        if self.running:
            self.say("Rocket is still working. Wait for it to finish before closing.")
        else:
            self.root.destroy()
