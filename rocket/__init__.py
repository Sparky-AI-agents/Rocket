"""Local dispatch only. No file ingestion, automatic provisioning, or fallback."""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path

from rocket_report import project, summarize

SCHEMA = "rocket.local.v1"
NATIVE = "native"
VM = "qemu-tcg"
TARGETS = ("linux", "windows", "macos")
ARCHES = ("x86_64", "arm64", "x86", "armv7")


def _linux_vm():
    # Native-only checkouts and non-Linux hosts must still be usable.
    try:
        import rocket_linux_vm
        return rocket_linux_vm
    except (ImportError, OSError, ValueError):
        return None


def _native():
    try:
        import rocket_native
        return rocket_native
    except ImportError:
        return None


def _guest_check(tools):
    """Verify the staged files without compiling, booting, or downloading."""
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        return "linux_amd64_required"
    vm = _linux_vm()
    if vm is None:
        return "vm_backend_missing"
    if not tools:
        return "tools_not_configured"
    if not os.access("/usr/bin/gcc", os.X_OK):
        return "compiler_missing"
    if not Path(vm.__file__).with_name("fixture.c").is_file():
        return "fixture_missing"
    # VM-only dependencies stay off the native CLI startup path.
    import tempfile

    try:
        with tempfile.TemporaryDirectory() as scratch:
            vm.stage(Path(tools), Path(scratch))
    except vm.IntegrityError:
        return "missing_or_invalid_tools"
    except (OSError, ValueError, TypeError):
        return "tool_check_failed"
    return None


def inventory(tools=None) -> dict:
    """Local readiness, never a claim of a successful boot or working GUI."""
    native = _native()
    host = native.capabilities() if native else {}
    ready = bool(host.get("available"))
    host_reason = "unsupported_host" if native else "native_backend_missing"
    reason = _guest_check(tools)
    return {
        "schema": SCHEMA, "status": "listed",
        "backends": [
            {**host, "backend": NATIVE, "mode": "host_process",
             "available": ready, "isolated": False,
             "reason": None if ready else host_reason},
            {"backend": VM, "mode": "fixture_vm", "os": "linux", "arch": "x86_64",
             "available": reason is None, "reason": reason,
             "tools_verified": reason is None, "boot_tested": False,
             "fixtures": ["pass", "fail"], "guest_mib": [256, 512, 1024, 2048]},
        ],
    }


def _outcome(raw, backend, fixture, ram_mib):
    evidence = project(raw)
    status, code = evidence["status"], evidence["exit_code"]
    if status in ("refused", "unavailable", "timed_out", "cancelled"):
        return status, None, raw.get("reason")
    if backend == NATIVE and status == "exited":
        return ("passed" if code == 0 else "failed"), code, None
    if backend == VM and status in ("passed", "failed"):
        if evidence["fixture"] != fixture or evidence["configured_guest_mib"] != ram_mib:
            raise ValueError("mismatched guest request")
        return status, code, None
    return "error", None, status


def run(*, backend: str, target_os: str, target_arch: str, argv=None, trusted=False,
        timeout_s=30, log_bytes=None, tools=None, fixture=None, ram_mib=None) -> dict:
    """Dispatch a single explicit local request. Trust must come from the operator."""
    backend = backend if type(backend) is str else None
    target_os = target_os if type(target_os) is str else None
    target_arch = target_arch if type(target_arch) is str else None
    result = {
        "schema": SCHEMA, "backend": backend, "os": target_os, "arch": target_arch,
        "mode": {VM: "fixture_vm", NATIVE: "host_process"}.get(backend),
        "status": "refused", "reason": None, "app_exit_code": None, "detail": None,
    }

    def stop(reason, status="refused"):
        return {**result, "status": status, "reason": reason}

    if backend not in (NATIVE, VM):
        return stop("unknown_backend")
    if target_os not in TARGETS or target_arch not in ARCHES:
        return stop("invalid_target")
    if type(timeout_s) is not int or not 1 <= timeout_s <= 120:
        return stop("invalid_timeout")
    try:
        if backend == NATIVE:
            if any(v is not None for v in (tools, fixture, ram_mib)):
                return stop("vm_options_for_native")
            if trusted is not True:
                return stop("trust_required")
            native = _native()
            if native is None:
                return stop("native_backend_missing", "unavailable")
            host = native.capabilities()
            if not host["available"] or (target_os, target_arch) != (host["os"], host["arch"]):
                return stop("native_target_unavailable", "unavailable")
            raw = native.run_native(
                argv, target_os=target_os, target_arch=target_arch, trusted=True,
                timeout_s=timeout_s, log_bytes=65536 if log_bytes is None else log_bytes,
            )
        else:
            if argv is not None or trusted is not False or log_bytes is not None:
                return stop("native_options_for_vm")
            if (target_os, target_arch) != ("linux", "x86_64"):
                return stop("vm_target_unavailable", "unavailable")
            if not tools:
                return stop("tools_not_configured", "unavailable")
            if not isinstance(tools, (str, Path)):
                return stop("invalid_tools")
            if ram_mib is not None and (type(ram_mib) is not int or ram_mib not in (256, 512, 1024, 2048)):
                return stop("unsupported_profile")
            if type(fixture) is not str or fixture not in ("pass", "fail"):
                return stop("fixed_fixture_required")
            vm = _linux_vm()
            if vm is None:
                return stop("vm_backend_missing", "unavailable")
            # The backend stages and verifies the components again at execution.
            ram_mib = 2048 if ram_mib is None else ram_mib
            raw = vm.run_smoke(
                Path(tools), fixture=fixture, timeout_s=timeout_s,
                ram_mib=ram_mib,
            )
    except (OSError, ValueError, subprocess.SubprocessError):
        return stop("backend_error", "error")

    if not isinstance(raw, dict):
        return stop("incomplete_result", "error")
    if (raw.get("backend"), raw.get("os"), raw.get("arch")) != (backend, target_os, target_arch):
        return stop("wrong_backend_result", "error")
    try:
        status, code, reason = _outcome(raw, backend, fixture, ram_mib)
    except ValueError:
        # Never publish a rejected raw pass for another consumer to unwrap.
        return stop("incomplete_result", "error")
    return {**result, "status": status, "reason": reason, "app_exit_code": code, "detail": raw}


def exit_code(result: dict) -> int:
    """Only a verified zero exit is success. Never return a guest's exit as our own."""
    status = result.get("status")
    if status in ("passed", "failed"):
        try:
            summarize(result)
        except ValueError:
            return 2
        return 0 if status == "passed" else 1
    return {"listed": 0, "timed_out": 124}.get(status, 2)
