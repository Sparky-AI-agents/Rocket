"""Run with python -m rocket_desktop from a checked-out Rocket tree."""

import json
import sys
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, font, ttk
except ImportError:
    sys.exit("Rocket Desktop needs Python with Tk. Try python -m rocket_native capabilities.")

from queue import Empty, Queue
from threading import Thread
from time import monotonic

from rocket_native import capabilities
from . import TARGETS, checked_native, example, inspect_argv, prepare, safe_text, summary
from .vm import (RAM_CHOICES, checked_guest, guest_output, guest_summary, prepare_guest,
                 vm_available)

WHITE, PANEL = "#ffffff", "#f5f7fb"
INK, MUTED, LINE = "#161c28", "#536174", "#dce1eb"
ACCENT, TINT, RED, GREEN = "#204ed8", "#e7efff", "#a63821", "#087154"


def logo(master):
    canvas = tk.Canvas(master, width=35, height=35, highlightthickness=0, bg=WHITE)
    canvas.create_oval(1, 1, 33, 33, fill=ACCENT, outline="")
    canvas.create_polygon(8, 17, 26, 8, 19, 27, 16, 20, 22, 13, 14, 18,
                          fill=WHITE, outline="")
    canvas.create_line(9, 26, 13, 22, width=2, fill=WHITE)
    return canvas


class Desktop:
    def __init__(self, root):
        self.root = root
        self.host = capabilities()
        self.target = self.host["os"]
        self.running = False
        self.messages = Queue()
        self.path = tk.StringVar(root)
        self.arguments = tk.StringVar(root, "[]")
        self.timeout = tk.StringVar(root, "30")
        self.confirmed = tk.BooleanVar(root, False)
        self.vm_mode = False
        self.can_vm = vm_available(self.host)
        self.tools = tk.StringVar(root)
        self.ram = tk.StringVar(root, "2048")
        self.vm_timeout = tk.StringVar(root, "30")

        installed = set(font.families(root))
        self.face = next((name for name in ("Inter", "Segoe UI", "Helvetica Neue", "DejaVu Sans")
                          if name in installed), font.nametofont("TkDefaultFont").actual("family"))
        self.mono = font.nametofont("TkFixedFont").actual("family")
        root.title("Rocket  |  Desktop tester")
        root.configure(bg=WHITE)
        root.minsize(880, 608)
        width, height = min(1040, root.winfo_screenwidth()), min(640, root.winfo_screenheight())
        root.geometry(f"{width}x{height}")
        self._style()
        self._header()
        container = tk.Frame(root, bg=WHITE)
        container.pack(expand=True, fill="both")
        container.columnconfigure(0, weight=6, uniform="pane")
        container.columnconfigure(1, weight=5, uniform="pane")
        container.rowconfigure(0, weight=1)
        launch = tk.Frame(container, bg=WHITE, padx=32, pady=24)
        launch.grid(row=0, column=0, sticky="nsew")
        output = tk.Frame(container, bg=PANEL, padx=28, pady=24)
        output.grid(row=0, column=1, sticky="nsew")
        self.native_panel = launch
        self.vm_panel = tk.Frame(container, bg=WHITE, padx=32, pady=24)
        self._launch(launch)
        self._guest(self.vm_panel)
        self._output(output)
        for variable in (self.tools, self.ram, self.vm_timeout):
            variable.trace_add("write", self._vm_edited)
        for variable in (self.path, self.arguments, self.timeout):
            variable.trace_add("write", self._edited)
        self.confirmed.trace_add("write", self._refresh)
        self._refresh()
        self.path_entry.focus_set()
        root.protocol("WM_DELETE_WINDOW", self.close)
        prefix = "Command" if root.tk.call("tk", "windowingsystem") == "aqua" else "Control"
        root.bind(f"<{prefix}-o>", lambda _: self.browse())
        root.bind(f"<{prefix}-i>", lambda _: self.review())
        root.bind(f"<{prefix}-Return>", lambda _: self.launch())
        root.bind("<F5>", lambda _: self.launch())

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        self.normal = (self.face, -14)
        self.bold = (self.face, -14, "bold")
        self.code = (self.mono, -14)
        style.configure("TButton", font=self.bold, padding=(9, 8), background=WHITE,
                        bordercolor=LINE, lightcolor=WHITE, darkcolor=WHITE, foreground=INK)
        style.map("TButton", background=[("active", TINT)], bordercolor=[("focus", ACCENT)])
        style.configure("Active.TButton", background=TINT, foreground=ACCENT,
                        bordercolor=ACCENT, lightcolor=TINT, darkcolor=TINT)
        style.configure("Link.TButton", font=(self.face, -12, "bold"), padding=(4, 4),
                        background=WHITE, foreground=ACCENT, bordercolor=WHITE)
        style.configure("Run.TButton", background=ACCENT, foreground=WHITE,
                        bordercolor=ACCENT, darkcolor=ACCENT, lightcolor=ACCENT, padding=(12, 11))
        style.map("Run.TButton", background=[("disabled", LINE), ("active", "#133eaf")],
                  foreground=[("disabled", MUTED)], bordercolor=[("disabled", LINE), ("focus", INK)],
                  lightcolor=[("disabled", LINE)], darkcolor=[("disabled", LINE)])
        style.configure("TCheckbutton", background=WHITE, foreground=INK, font=self.normal,
                        indicatorbackground=WHITE, indicatorforeground=ACCENT, indicatorsize=17)
        style.map("TCheckbutton", background=[("active", WHITE)])
        style.configure("TCombobox", foreground=INK, padding=(8, 5), bordercolor=LINE,
                        background=WHITE, arrowcolor=INK, lightcolor=WHITE, darkcolor=WHITE)
        style.map("TCombobox", fieldbackground=[("readonly", WHITE)],
                  bordercolor=[("focus", ACCENT)])
        style.configure("Vertical.TScrollbar", background=LINE, troughcolor=WHITE,
                        bordercolor=WHITE, lightcolor=LINE, darkcolor=LINE, arrowsize=12)
        style.configure("TEntry", padding=(8, 9), foreground=INK, bordercolor=LINE,
                        fieldbackground=WHITE, lightcolor=WHITE, darkcolor=WHITE)
        style.map("TEntry", bordercolor=[("focus", ACCENT)])

    def _label(self, parent, text, size=14, color=INK, bold=False, **kwargs):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, anchor="w",
                        font=(self.face, -size, "bold" if bold else "normal"),
                        justify="left", padx=0, pady=0, **kwargs)

    def _header(self):
        header = tk.Frame(self.root, bg=WHITE, padx=32, pady=16)
        header.pack(fill="x")
        logo(header).pack(side="left")
        self._label(header, "Rocket", 23, bold=True).pack(side="left", padx=(9, 18))
        self.native_tab = ttk.Button(header, text="Native app", command=lambda: self.switch(False),
                                     style="Active.TButton")
        self.native_tab.pack(side="left", padx=(10, 4))
        self.vm_tab = ttk.Button(header, text="Linux VM" if self.can_vm else "Linux VM unavailable",
                                 command=lambda: self.switch(True),
                                 state="normal" if self.can_vm else "disabled")
        self.vm_tab.pack(side="left")
        ttk.Button(header, text="Compatibility", command=self.compatibility).pack(side="left", padx=(5, 0))
        host = f"{TARGETS.get(self.target, 'Unknown')}  /  {self.host['arch']}"
        self._label(header, host, 13, bold=True).pack(side="right")
        self._label(header, "Local host", 13, MUTED).pack(side="right", padx=(0, 10))
        tk.Frame(self.root, bg=LINE, height=1).pack(fill="x")

    def compatibility(self):
        from rocket.compatibility import readiness, status_line

        sheet = tk.Toplevel(self.root)
        sheet.title("Rocket | Compatibility")
        sheet.transient(self.root)
        sheet.configure(bg=WHITE, padx=24, pady=20)
        sheet.resizable(False, False)
        self._label(sheet, "App compatibility", 20, bold=True).pack(anchor="w")
        self._label(sheet, "Local check only. No app was started.", color=MUTED).pack(
            anchor="w", pady=(4, 14))
        for item in readiness()["backends"]:
            title = ("Windows • Wine (experimental)" if item["target_os"] == "windows"
                     else "macOS • Darling (metadata only)")
            self._label(sheet, title, 15, bold=True).pack(anchor="w")
            self._label(sheet, status_line(item), color=MUTED, wraplength=420).pack(
                anchor="w", pady=(4, 10))
        self._label(sheet, "No native, VM, or internet fallback is started.",
                    color=MUTED, wraplength=420).pack(anchor="w", pady=(0, 10))
        close = ttk.Button(sheet, text="Close", command=sheet.destroy)
        close.pack(anchor="e")
        close.focus_set()
        sheet.bind("<Escape>", lambda _: sheet.destroy())

    def _launch(self, panel):
        top = tk.Frame(panel, bg=WHITE)
        top.pack(fill="x")
        self._label(top, "New test", 26, bold=True).pack(side="left")
        self.sample = ttk.Button(top, text="Load example", command=self.fill_example)
        self.sample.pack(side="right")
        self._label(panel, "Target system", 14, bold=True).pack(fill="x", pady=(18, 7))
        targets = tk.Frame(panel, bg=WHITE)
        targets.pack(fill="x")
        for i, (name, title) in enumerate(TARGETS.items()):
            targets.columnconfigure(i, weight=1, uniform="targets")
            available = self.host["available"] and name == self.target
            target = tk.Frame(targets, bg=TINT if available else PANEL, padx=11, pady=9)
            target.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
            self._label(target, title, 14, ACCENT if available else MUTED, True).pack(fill="x")
            self._label(target, "Native" if available else "Unavailable", 12,
                        ACCENT if available else MUTED).pack(fill="x", pady=(2, 0))
        self._label(panel, "Executable", 14, bold=True).pack(fill="x", pady=(17, 7))
        select = tk.Frame(panel, bg=WHITE)
        select.pack(fill="x")
        self.path_entry = ttk.Entry(select, textvariable=self.path, font=self.code, width=10)
        self.path_entry.pack(side="left", fill="x", expand=True)
        self.pick = ttk.Button(select, text="Browse…", command=self.browse)
        self.pick.pack(side="left", padx=(8, 0))
        options = tk.Frame(panel, bg=WHITE)
        options.pack(fill="x", pady=(17, 0))
        options.columnconfigure(0, weight=1)
        self._label(options, "Arguments", 14, bold=True).grid(row=0, column=0, sticky="w")
        self._label(options, "Limit (sec)", 14, bold=True).grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.args_entry = ttk.Entry(options, textvariable=self.arguments, font=self.code, width=8)
        self.args_entry.grid(row=1, column=0, sticky="ew", pady=(7, 0))
        self.limit_entry = ttk.Entry(options, textvariable=self.timeout, font=self.code, width=8)
        self.limit_entry.grid(row=1, column=1, sticky="ew", padx=(12, 0), pady=(7, 0))
        hints = tk.Frame(panel, bg=WHITE)
        hints.pack(fill="x", pady=(4, 0))
        self._label(hints, 'JSON list, e.g. ["--version"].', 12, MUTED).pack(side="left")
        self.inspect = ttk.Button(hints, text="Review inputs", style="Link.TButton",
                                  command=self.review)
        self.inspect.pack(side="right")
        self.notice = self._label(panel, "", 13, RED, wraplength=390)
        self.notice.pack(fill="x", pady=(5, 0))
        self.trust = ttk.Checkbutton(panel, text="I trust this app and its arguments.",
                                     variable=self.confirmed)
        self.run = ttk.Button(panel, text="Run test      F5", command=self.launch, style="Run.TButton")
        self.run.pack(side="bottom", fill="x", pady=(13, 0))
        self._label(panel, "Runs as you on this computer. No VM or isolation.", 12, MUTED).pack(
            side="bottom", fill="x", padx=(24, 0))
        self.trust.pack(side="bottom", anchor="w", pady=(4, 4))
        self.inputs = [self.sample, self.path_entry, self.pick, self.args_entry,
                       self.limit_entry, self.inspect, self.trust]

    def _guest(self, panel):
        self._label(panel, "Linux VM check", 26, bold=True).pack(fill="x")
        self._label(panel, "Run Rocket’s built-in diagnostic in a fresh Linux guest. "
                    "This mode cannot launch your own apps.", 14, MUTED, wraplength=392).pack(
            fill="x", pady=(10, 18))
        self._label(panel, "Prepared tools folder", bold=True).pack(fill="x")
        select = tk.Frame(panel, bg=WHITE)
        select.pack(fill="x", pady=(7, 4))
        self.tools_entry = ttk.Entry(select, textvariable=self.tools, font=self.code, width=8)
        self.tools_entry.pack(side="left", fill="x", expand=True)
        self.tools_pick = ttk.Button(select, text="Browse…", command=self.browse)
        self.tools_pick.pack(side="left", padx=(8, 0))
        self._label(panel, "Select a local Rocket cache. No downloads or installs.", 12, MUTED,
                    wraplength=386).pack(fill="x")
        fields = tk.Frame(panel, bg=WHITE)
        fields.pack(fill="x", pady=(17, 8))
        fields.columnconfigure(0, weight=1)
        self._label(fields, "Guest RAM (MiB)", bold=True).grid(row=0, column=0, sticky="w")
        self._label(fields, "VM limit (sec)", bold=True).grid(row=0, column=1, sticky="w")
        self.memory = ttk.Combobox(fields, textvariable=self.ram, values=RAM_CHOICES,
                                   state="readonly", font=self.code, width=7)
        self.memory.grid(row=1, column=0, sticky="nsew", padx=(0, 12), pady=(7, 0))
        self.vm_limit = ttk.Entry(fields, textvariable=self.vm_timeout, font=self.code, width=10)
        self.vm_limit.grid(row=1, column=1, sticky="ew", pady=(7, 0))
        self._label(panel, "The 1–120 second limit starts after setup. Guest RAM "
                    "is separate from host memory usage.", 12, MUTED, wraplength=386).pack(fill="x")
        self.vm_notice = self._label(panel, "", 13, RED, wraplength=386)
        self.vm_notice.pack(fill="x", pady=(10, 0))
        self.vm_run = ttk.Button(panel, text="Run VM check      F5", command=self.launch,
                                 style="Run.TButton")
        self.vm_run.pack(side="bottom", fill="x", pady=(12, 0))
        self._label(panel, "Offline  ·  1 virtual CPU  ·  No host shares", 13, MUTED).pack(
            side="bottom", fill="x")
        self.vm_inputs = [self.tools_entry, self.tools_pick, self.memory, self.vm_limit]

    def switch(self, guest):
        if self.running or guest == self.vm_mode or (guest and not self.can_vm):
            return
        self.vm_mode = guest
        self.confirmed.set(False)
        self.native_tab.configure(style="TButton" if guest else "Active.TButton")
        self.vm_tab.configure(style="Active.TButton" if guest else "TButton")
        self.notice.configure(text="")
        self.vm_notice.configure(text="")
        self.vm_panel.grid_remove()
        self.native_panel.grid_remove()
        (self.vm_panel if guest else self.native_panel).grid(row=0, column=0, sticky="nsew")
        (self.tools_entry if guest else self.path_entry).focus_set()
        self.run_label.configure(text="Run details")
        self.state.configure(text="Ready for a VM check" if guest else "Ready to test", fg=INK)
        self.detail.configure(text="Pick a prepared folder. Rocket verifies its files before boot."
                              if guest else "Choose your own app or load the local example. "
                              "Nothing runs until you confirm.")
        self.labels[0].configure(text="Guest exit" if guest else "Exit code")
        self.labels[1].configure(text="Boot to exit" if guest else "Elapsed")
        self.metrics[0].configure(text="—")
        self.metrics[1].configure(text="—")
        self.metrics[2].configure(text="QEMU TCG" if guest else "Native")
        self.output_title.configure(text="VM measurements and log" if guest else "Process output")
        self._log("No output yet.")
        self._refresh()

    def _output(self, panel):
        self.run_label = self._label(panel, "Run details", 14, MUTED, True)
        self.run_label.pack(fill="x", pady=(6, 0))
        self.state = self._label(panel, "Ready to test", 25, INK, True)
        self.state.pack(fill="x", pady=(11, 5))
        self.detail = self._label(panel, "Choose your own app or load the local example. "
                                  "Nothing runs until you confirm.", 14, MUTED, wraplength=330)
        self.detail.pack(fill="x", pady=(0, 22))
        values = tk.Frame(panel, bg=PANEL)
        values.pack(fill="x")
        self.metrics = []
        self.labels = []
        for i, label in enumerate(("Exit code", "Elapsed", "Runner")):
            values.columnconfigure(i, weight=1, uniform="metric")
            heading = self._label(values, label, 12, MUTED)
            heading.grid(row=0, column=i, sticky="w")
            self.labels.append(heading)
            widget = self._label(values, "Native" if i == 2 else "—", 16, INK, True)
            widget.grid(row=1, column=i, sticky="w", pady=(4, 0))
            self.metrics.append(widget)
        tk.Frame(panel, bg=LINE, height=1).pack(fill="x", pady=20)
        self.output_title = self._label(panel, "Process output", 14, bold=True)
        self.output_title.pack(fill="x", pady=(0, 10))
        well = tk.Frame(panel, bg=WHITE)
        well.pack(expand=True, fill="both")
        scroll = ttk.Scrollbar(well, orient="vertical", takefocus=False)
        self.logs = tk.Text(well, width=1, height=1, wrap="char", undo=False, padx=13, pady=11,
                            relief="flat", borderwidth=0, bg=WHITE, fg=INK, font=self.code,
                            yscrollcommand=scroll.set, highlightbackground=LINE,
                            highlightcolor=ACCENT, highlightthickness=1, takefocus=True)
        scroll.configure(command=self.logs.yview)
        scroll.pack(side="right", fill="y")
        self.logs.pack(expand=True, fill="both")
        self.logs.tag_configure("quiet", foreground=MUTED, font=(self.face, -12, "bold"))
        self.logs.tag_configure("warning", foreground=RED, font=(self.face, -12, "bold"))
        self.logs.bind("<Tab>", lambda _: self._traverse(1))
        self.logs.bind("<Shift-Tab>", lambda _: self._traverse(-1))
        if self.root.tk.call("tk", "windowingsystem") == "x11":
            self.logs.bind("<ISO_Left_Tab>", lambda _: self._traverse(-1))
        self._log("No output yet.")
        self._label(panel, "Only the latest run is shown. Logs stay in memory.", 12, MUTED,
                    wraplength=330).pack(fill="x", pady=(11, 0))

    def _traverse(self, direction):
        widget = self.logs.tk_focusNext() if direction == 1 else self.logs.tk_focusPrev()
        widget.focus_set()
        return "break"

    def _log(self, message="", result=None):
        self.logs.configure(state="normal")
        self.logs.delete("1.0", "end")
        if self.vm_mode and result is not None:
            self.logs.insert("end", guest_output(result), ())
        elif result is not None:
            for stream in ("stdout", "stderr"):
                if not result.get(stream) and not result.get(stream + "_truncated"):
                    continue
                self.logs.insert("end", stream.upper() + "\n",
                                 "warning" if stream == "stderr" else "quiet")
                self.logs.insert("end", safe_text(result.get(stream, "")) + "\n", ())
                if result.get(stream + "_truncated"):
                    self.logs.insert("end", "[Output truncated]\n", "warning")
                self.logs.insert("end", "\n", ())
        if self.logs.index("end-1c") == "1.0":
            self.logs.insert("end", message or "No output captured.", "quiet")
        self.logs.configure(state="disabled")
        self.logs.yview_moveto(0)

    def _edited(self, *_):
        self.confirmed.set(False)
        self.notice.configure(text="")

    def _vm_edited(self, *_):
        self.vm_notice.configure(text="")
        self._refresh()

    def _refresh(self, *_):
        enabled = self.confirmed.get() and not self.running and self.host["available"]
        self.run.configure(state="normal" if enabled and not self.vm_mode else "disabled")
        vm_enabled = self.vm_mode and self.can_vm and not self.running and self.tools.get()
        self.vm_run.configure(state="normal" if vm_enabled else "disabled")
        self.native_tab.configure(state="disabled" if self.running else "normal")
        self.vm_tab.configure(state="disabled" if self.running or not self.can_vm else "normal")

    def fill_example(self):
        if not self.running and not self.vm_mode:
            try:
                path, args = example()
                self.path.set(path)
                self.arguments.set(args)
                self.timeout.set("5")
                self.trust.focus_set()
            except ValueError as exc:
                self.notice.configure(text=str(exc))

    def browse(self):
        if not self.running and self.vm_mode:
            folder = filedialog.askdirectory(parent=self.root, mustexist=True,
                                              title="Select prepared Rocket tools")
            if folder and not self.running and self.vm_mode:
                self.tools.set(folder)
                self.memory.focus_set()
        elif not self.running:
            path = filedialog.askopenfilename(parent=self.root, title="Select trusted executable")
            if path and not self.running:
                self.path.set(path)
                self.arguments.set("[]")
                self.args_entry.focus_set()
        return "break"

    def review(self):
        if self.running or self.vm_mode:
            return "break"
        try:
            argv = inspect_argv(self.path.get(), self.arguments.get())
        except ValueError as exc:
            self.notice.configure(text=str(exc))
            return "break"
        window = tk.Toplevel(self.root)
        window.title("Review inputs")
        window.transient(self.root)
        window.geometry("610x355")
        window.configure(bg=WHITE, padx=18, pady=18)
        self._label(window, "Exact launch inputs", 19, bold=True).pack(fill="x")
        self._label(window, "One quoted string per input. No shell expansion.", 13, MUTED).pack(
            fill="x", pady=(5, 12))
        box = tk.Frame(window, bg=WHITE)
        box.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(box, orient="vertical")
        view = tk.Text(box, width=1, height=1, wrap="char", bg=PANEL, fg=INK,
                       font=self.code, borderwidth=0, padx=10, pady=10,
                       yscrollcommand=scroll.set, takefocus=True)
        scroll.configure(command=view.yview)
        scroll.pack(side="right", fill="y")
        view.pack(fill="both", expand=True)
        for index, value in enumerate(argv):
            label = f"Arg {index}" if index else "App"
            view.insert("end", f"{label:<7} {json.dumps(value, ensure_ascii=False)}\n")
        view.configure(state="disabled")
        close = ttk.Button(window, text="Done", command=window.destroy)
        close.pack(anchor="e", pady=(10, 0))

        def focus_close(_):
            close.focus_set()
            return "break"

        view.bind("<Tab>", focus_close)
        window.bind("<Escape>", lambda _: window.destroy())
        window.grab_set()
        close.focus_set()
        return "break"

    def launch(self):
        if self.running:
            return "break"
        try:
            if self.vm_mode:
                request = prepare_guest(self.host, self.tools.get(), self.ram.get(),
                                        self.vm_timeout.get())
            else:
                request = prepare(self.host, self.target, self.path.get(), self.arguments.get(),
                                  self.timeout.get(), self.confirmed.get())
        except ValueError as exc:
            (self.vm_notice if self.vm_mode else self.notice).configure(text=str(exc))
            return "break"
        self.running = True
        self.confirmed.set(False)
        self.notice.configure(text="")
        self.vm_notice.configure(text="")
        for item in self.vm_inputs if self.vm_mode else self.inputs:
            item.configure(state="disabled")
        if self.vm_mode:
            self.run_label.configure(text="Last run  /  Linux diagnostic")
            self.state.configure(text="Checking guest…", fg=ACCENT)
            self.detail.configure(text=f"Preparing the guest and running the bundled app. "
                                  f"VM limit: {request.seconds} s.")
            self.labels[1].configure(text="Total so far")
            self._log("Waiting for verified guest output.")
        else:
            name = Path(request.argv[0]).name
            self.run_label.configure(text="Last run  /  " + (name if len(name) <= 24 else "…" + name[-23:]))
            self.state.configure(text="Running…", fg=ACCENT)
            self.detail.configure(text=f"Local process with a {request.seconds} second time limit.")
            self._log("Waiting for the process to finish.")
        self.metrics[0].configure(text="—")
        self.metrics[1].configure(text="0 ms")
        self.started = monotonic()
        try:
            Thread(target=self._worker, args=(request,), name="rocket-desktop-runner").start()
        except RuntimeError:
            self.messages.put({"status": "runner_error"})
        self.root.after(40, self.poll)
        return "break"

    def _worker(self, request):
        try:
            result = request.execute()
        except Exception:
            # Keep application arguments and exception details out of the UI.
            result = {"status": "runner_error"}
        self.messages.put(result)

    def poll(self):
        try:
            result = self.messages.get_nowait()
        except Empty:
            self.metrics[1].configure(text=f"{monotonic() - self.started:.1f} s")
            self.root.after(80, self.poll)
            return
        self.running = False
        for item in self.vm_inputs if self.vm_mode else self.inputs:
            item.configure(state="readonly" if item is self.memory else "normal")
        self._refresh()
        self.notice.configure(text="")
        self.vm_notice.configure(text="")
        if self.vm_mode:
            result = checked_guest(result)
            title, detail, ok = guest_summary(result)
            self.labels[1].configure(text="Boot to exit")
            self.metrics[0].configure(text=result.get("guest_exit_code", "—"))
            ms = result.get("boot_to_exit_ms")
            self._log(result=result)
            self.vm_run.focus_set()
        else:
            result = checked_native(result)
            title, detail = summary(result)
            ok = result["status"] == "exited" and result["exit_code"] == 0
            self.metrics[0].configure(text=result.get("exit_code", "—"))
            ms = result.get("elapsed_ms")
            self._log(result=result)
            self.trust.focus_set()
        self.state.configure(text=title, fg=GREEN if ok else RED)
        self.detail.configure(text=detail)
        self.metrics[1].configure(text="—" if ms is None else (
            f"{ms:.1f} ms" if ms < 1000 else f"{ms / 1000:.2f} s"))

    def close(self):
        if self.running:
            (self.vm_notice if self.vm_mode else self.notice).configure(
                text="Wait for the current test to finish or reach its limit.")
        else:
            self.root.destroy()


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    usage = "Usage: python -m rocket_desktop [--advanced]"
    if args in (["-h"], ["--help"]):
        print(usage)
        return
    if args not in ([], ["--advanced"]):
        print(usage, file=sys.stderr)
        raise SystemExit(2)
    try:
        root = tk.Tk()
    except tk.TclError:
        sys.exit("Rocket Desktop needs a graphical session. Try python -m rocket_native capabilities.")
    if args:
        Desktop(root)
    else:
        from .launch import Launcher

        Launcher(root)
    root.mainloop()


if __name__ == "__main__":
    main()
