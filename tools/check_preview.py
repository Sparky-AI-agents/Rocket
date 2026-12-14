"""Exercise the trusted, extracted Rocket Linux preview, not imports from a checkout."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time

NATIVE = ["run", "--backend", "native", "--os", "linux", "--arch", "x86_64"]
VM = ["run", "--backend", "qemu-tcg", "--os", "linux", "--arch", "x86_64"]
PY = [sys.executable, "-I", "-S", "-c"]
LIMIT = "import time; time.sleep(4)"
FAIL = "raise SystemExit(124)"
EXITS = {"listed": 0, "passed": 0, "failed": 1, "refused": 2,
         "unavailable": 2, "error": 2, "timed_out": 124}


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def fingerprint(root):
    result = {}
    for item in root.rglob("*"):
        check(not item.is_symlink() and (item.is_file() or item.is_dir()),
              "Expected a fresh, regular-file preview")
        if item.is_file():
            result[item.relative_to(root).as_posix()] = hashlib.sha256(item.read_bytes()).hexdigest()
    return result


def cli(root, args, status, code=None, reason=None):
    run = subprocess.run([sys.executable, "-I", "-B", root / "rocket_preview.py", "cli", *args],
                         capture_output=True, text=True, timeout=95, stdin=subprocess.DEVNULL)
    data = json.loads(run.stdout)
    check(not run.stderr and data["schema"] == "rocket.local.v1", "Unexpected CLI output")
    check((run.returncode, data["status"], data.get("reason")) == (EXITS[status], status, reason),
          f"Expected {status}/{reason}, got {data['status']}/{data.get('reason')} ({run.returncode})")
    if args[0] == "run" and reason != "invalid_arguments":
        backend = args[2]
        mode = "host_process" if backend == "native" else "fixture_vm"
        check((data["backend"], data["mode"]) == (backend, mode), "Unexpected backend")
        actual = data["app_exit_code"]
        check(type(actual) is type(code) and actual == code, "Wrong app exit code")
        if data["detail"]:
            check(data["detail"]["backend"] == backend, "Result from a different backend")
    route = "list" if args[0] == "list" else args[2] + ("/" + args[4] if len(args) > 4 else "")
    print(f"CLI {route}: "
          f"{status} ({run.returncode}), app={code}, reason={reason}", flush=True)
    return data


def check_cli(root, tools, vm_timeout):
    host, vm = cli(root, ["list"], "listed")["backends"]
    check(host["available"] and host["isolated"] is False
          and (host["os"], host["arch"]) == ("linux", "x86_64"), "Host advertised incorrectly")
    check(vm["available"] is False and vm["boot_tested"] is False
          and vm["reason"] == "tools_not_configured", "Unconfigured VM advertised as ready")
    cli(root, ["run", "--backend", "native"], "refused", reason="invalid_arguments")
    cmd = ["--", *PY, "print('Rocket ready!')"]
    cli(root, [*NATIVE, *cmd], "refused", reason="trust_required")
    cli(root, [*NATIVE, "--trusted"], "refused", reason="invalid_argv")
    # A real launch error is not an application failure. This empty file has no execute bit.
    not_executable = Path("plain-text").resolve()
    not_executable.touch(mode=0o600)
    cli(root, [*NATIVE, "--trusted", "--", not_executable], "error", reason="launch_error")
    for system in ("windows", "macos"):
        cli(root, [*NATIVE[:4], system, *NATIVE[5:], "--trusted", *cmd],
            "unavailable", reason="native_target_unavailable")
        cli(root, [*VM[:4], system, *VM[5:]], "unavailable", reason="vm_target_unavailable")
    out = cli(root, [*NATIVE, "--trusted", *cmd], "passed", 0)["detail"]
    check(out["stdout"] == "Rocket ready!\n" and out["isolated"] is False, "Native output")
    cli(root, [*NATIVE, "--trusted", "--", *PY, FAIL], "failed", 124)
    cli(root, [*NATIVE, "--trusted", "--timeout", "1", "--", *PY, LIMIT], "timed_out")
    cli(root, VM, "unavailable", reason="tools_not_configured")
    cli(root, [*VM, "--tools", "empty", "--fixture", "pass"],
        "unavailable", reason="missing_or_invalid_tools")
    cli(root, [*VM, *cmd], "refused", reason="native_options_for_vm")
    if not tools:
        print("SKIP prepared-cache preflight and live VM checks (supply --tools)")
        return
    vm = cli(root, ["list", "--tools", tools], "listed")["backends"][1]
    check(vm["tools_verified"] and vm["available"] and vm["boot_tested"] is False
          and vm["fixtures"] == ["pass", "fail"], "Preflight misreported")
    for fixture, ram, status, code in (("pass", "2048", "passed", 0), ("fail", "256", "failed", 42)):
        args = [*VM, "--tools", tools, "--fixture", fixture, "--ram-mib", ram]
        raw = cli(root, args, status, code)["detail"]
        check(raw["guest_exit_code"] == code and raw["qemu_exit_code"] == 0
              and raw["configured_guest_mib"] == int(ram) and raw["fixture"] == fixture
              and "reboot: Power down" in raw["serial_log"], "Missing guest evidence")
    if vm_timeout:
        cli(root, [*VM, "--tools", tools, "--fixture", "pass", "--timeout", "1"], "timed_out")


def desktop(root, tools, vm_timeout):
    import tkinter as tk
    sys.path.insert(0, str(root))
    from rocket_desktop.__main__ import Desktop

    window = tk.Tk()
    app = Desktop(window)
    window.update()
    window.focus_force()
    window.update()

    def finish(button, title, code="—", contains=""):
        button.invoke()
        check(app.running and button.instate(["disabled"]), "Run did not start or lock")
        deadline = time.monotonic() + 95
        while app.running and time.monotonic() < deadline:
            window.update()
            time.sleep(.01)
        check(not app.running and str(app.state["text"]) == title,
              f"Expected {title}, got {app.state['text']}")
        if code is not None:
            check(str(app.metrics[0]["text"]) == code, f"Wrong exit shown for {title}")
        check(contains in app.logs.get("1.0", "end"), f"Missing output for {title}")
        print(f"Desktop: {title}", flush=True)

    try:
        app.sample.invoke()
        window.event_generate("<F5>")
        window.update()
        check(not app.running and app.run.instate(["disabled"]) and "trust" in app.notice["text"],
              "F5 did not require consent")
        app.trust.invoke()
        app.timeout.set("6")
        check(not app.confirmed.get() and app.run.instate(["disabled"]), "Edited consent reused")
        app.trust.invoke()
        finish(app.run, "Exited normally", "0", "Rocket ready!")
        check("not checked" in app.detail["text"], "Process exit presented as a GUI test")
        for program, title, code in ((FAIL, "Nonzero exit", "124"), (LIMIT, "Time limit reached", None)):
            check(not app.confirmed.get(), "Consent reused after run")
            app.arguments.set(json.dumps([*PY[1:], program]))
            app.timeout.set("1")
            app.trust.invoke()
            finish(app.run, title, code)
        app.trust.invoke()
        app.vm_tab.invoke()
        check(app.vm_mode and not app.confirmed.get() and app.vm_run.instate(["disabled"])
              and app.logs.get("1.0", "end").strip() == "No output yet.", "Mode state leaked")
        app.tools.set(str(Path("empty").resolve()))
        finish(app.vm_run, "VM unavailable")
        if tools:
            app.tools.set(str(tools))
            finish(app.vm_run, "VM check passed", "0", "2048 MiB")
            check("not host total" in app.logs.get("1.0", "end"), "Misleading guest RAM")
            if vm_timeout:
                app.vm_timeout.set("1")
                finish(app.vm_run, "VM time limit reached")
                app.vm_timeout.set("30")
            incomplete(root, tools, app, finish)
        app.native_tab.invoke()
        check(not app.confirmed.get() and app.run.instate(["disabled"]), "Switch restored trust")
    finally:
        window.destroy()


def incomplete(root, tools, app=None, finish=None):
    # Test only the private copy. Keep the same fixed app and normal guest shutdown,
    # but withhold the recognized exit marker to exercise the missing-evidence path.
    source = root / "rocket_linux_vm/fixture.c"
    original = source.read_bytes()
    check(original.count(b"ROCKET_EXIT ") == 1, "Review the fixture before testing missing evidence")
    print("Negative control: private diagnostic copy, exit marker withheld", flush=True)
    try:
        source.write_bytes(original.replace(b"ROCKET_EXIT ", b"TEST_EXIT "))
        result = cli(root, [*VM, "--tools", tools, "--fixture", "pass"], "error", reason="boot_error")
        detail = result["detail"]
        check(detail["qemu_exit_code"] == 0 and "TEST_EXIT " in detail["serial_log"]
              and "reboot: Power down" in detail["serial_log"], "Did not reproduce missing evidence")
        if app:
            finish(app.vm_run, "VM check incomplete", contains="TEST_EXIT ")
    finally:
        source.write_bytes(original)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preview", type=Path, help="freshly extracted trusted preview directory")
    parser.add_argument("--tools", type=Path, help="opt in to offline boots with a prepared cache")
    parser.add_argument("--desktop", action="store_true", help="exercise Tk widgets on a live display")
    parser.add_argument("--expect-vm-timeout", action="store_true",
                        help="also test a 1s guest timeout on hosts where a boot takes longer")
    args = parser.parse_args()
    if args.expect_vm_timeout and not args.tools:
        parser.error("--expect-vm-timeout needs --tools")
    check(sys.platform == "linux" and platform.machine() == "x86_64", "Use Linux x86_64")
    source = args.preview.resolve()
    tools = args.tools.resolve() if args.tools else None
    manifest = (source / "SHA256SUMS").read_text("ascii")
    before = fingerprint(source)
    listed = {line[66:]: line[:64] for line in manifest.splitlines()}
    check({k: v for k, v in before.items() if k != "SHA256SUMS"} == listed,
          "Use an unmodified extraction matching SHA256SUMS")
    with tempfile.TemporaryDirectory(prefix="rocket-regression-") as folder:
        work = Path(folder).resolve()
        check(not work.is_relative_to(source), "Use a temporary directory outside the extraction")
        root = shutil.copytree(source, work / "preview")
        os.chdir(work)
        Path("empty").mkdir()
        Path("tmp").mkdir()
        env = {key: os.environ[key] for key in ("DISPLAY", "XAUTHORITY") if key in os.environ}
        os.environ.clear()
        os.environ.update(env, LANG="C.UTF-8", PATH="/usr/bin:/bin",
                          HOME=str(work), TMPDIR=str(work / "tmp"))
        tempfile.tempdir = str(work / "tmp")
        check_cli(root, tools, args.expect_vm_timeout)
        if args.desktop:
            desktop(root, tools, args.expect_vm_timeout)
        else:
            print("SKIP desktop checks (supply --desktop)")
            if tools:
                incomplete(root, tools)
        check(not any(Path("tmp").iterdir()), "Runner left temporary state")
        check(fingerprint(root) == before == fingerprint(source), "Preview files changed")
        os.chdir(work.parent)
    print("PASS: requested routes; no changed preview files or runner scratch left behind")


if __name__ == "__main__":
    main()
