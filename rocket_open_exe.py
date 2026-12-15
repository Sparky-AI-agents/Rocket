"""Open one reviewed local Windows build. Inspection is never a launch receipt."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading

import rocket_import
import rocket_native
import rocket_wine


def _base():
    backend = {"win32": "native-windows", "linux": "wine-xvfb"}.get(sys.platform, "none")
    return dict(backend=backend, target_os="windows", inspected=False, launched=False,
                window_verified=False, evidence="none", interactive=backend == "native-windows")


def _windows_file(path):
    """Pin the original file through process creation. Never copy or unblock it."""
    import ctypes as ct
    from ctypes import wintypes as wt
    import msvcrt

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    if kernel.GetDriveTypeW(ct.c_wchar_p(path.anchor)) != 3:  # DRIVE_FIXED
        raise OSError
    for part in [*reversed(path.parents), path]:
        if part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError
    try:
        os.stat(str(path) + ":Zone.Identifier")
    except FileNotFoundError:
        pass
    else:
        raise OSError  # A downloaded build is not a local build. Leave the mark intact.
    create = kernel.CreateFileW
    create.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE)
    create.restype = wt.HANDLE
    # GENERIC_READ, FILE_SHARE_READ (deny writes/deletion), OPEN_EXISTING, OPEN_REPARSE_POINT.
    handle = create(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == wt.HANDLE(-1).value:
        raise OSError
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_NOINHERIT | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(wt.HANDLE(handle))
        raise
    return os.fdopen(fd, "rb")


def _read(path, backend):
    if backend == "native-windows":
        return _windows_file(path)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & (stat.S_ISUID | stat.S_ISGID | stat.S_IWGRP | stat.S_IWOTH)
            or path.resolve(strict=True) != path):
        raise OSError
    return os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb")


def _verify(stream, path, backend):
    before = os.fstat(stream.fileno())
    if not stat.S_ISREG(before.st_mode) or not os.path.samestat(before, path.lstat()):
        raise OSError
    wine = backend == "wine-xvfb"
    if not 0 < before.st_size <= (rocket_wine.MAX_BYTES if wine else 2**31):
        return dict(status="refused", reason="app_size")
    data = stream.read(before.st_size if wine else rocket_import.HEADER_BYTES)
    info = rocket_import._pe(data[:rocket_import.HEADER_BYTES])
    if info["kind"] != "windows-exe" or not info["arch"]:
        return dict(status="refused", reason="native_pe_required")
    if wine:
        try:
            rocket_wine._check_image(data)
        except rocket_wine._Refused as error:
            return dict(status="refused", reason=str(error))
    digest = hashlib.sha256(data)
    remaining = before.st_size - len(data)
    while remaining > 0:
        block = stream.read(min(remaining, 1024 * 1024))
        if not block:
            raise OSError
        digest.update(block)
        remaining -= len(block)
    for after in (path.lstat(), os.fstat(stream.fileno())):
        if (not os.path.samestat(before, after) or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns):
            return dict(status="refused", reason="app_changed")
    return dict(inspected=True, status="candidate", sha256=digest.hexdigest(),
                app_bytes=before.st_size, arch=info["arch"])


def _native(path):
    # No shell or caller arguments. Native Windows apps run as the current user.
    try:
        child = subprocess.Popen([str(path)], executable=str(path), cwd=str(path.parent),
                                 shell=False, close_fds=True, env=rocket_native._environment(),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
    except (OSError, ValueError):
        return dict(status="launch_error", reason="native_launch_failed")
    # The interactive app owns its lifetime; never terminate it on a smoke-test deadline.
    threading.Thread(target=child.wait, daemon=True).start()
    return dict(status="started", launched=True, evidence="native_process_created")


def _wine(path, sha256, timeout_s, probe):
    # The existing backend independently snapshots the pinned bytes in its own namespace.
    raw = rocket_wine.run_wine(path, sha256=sha256, trust_local_build=True,
                               timeout_s=timeout_s, expect_window_probe=probe)
    result = {k: raw[k] for k in ("status", "reason", "missing", "exit_code") if k in raw}
    if (probe and raw["status"] == "passed" and raw.get("window_receipt") is True
            and raw.get("app_sha256") == sha256 and raw.get("exit_code") == 0):
        result.update(launched=True, window_verified=True, evidence="fixture_window_receipt")
    elif raw["status"] == "exited":
        result.update(evidence="wine_exited")  # Not evidence that the app displayed a window.
    elif raw["status"] == "passed":
        return dict(status="launch_error", reason="invalid_driver_report")
    return result


def _route(app, *, launch=False, pin=None, timeout_s=60, probe=False):
    result = _base()
    backend = result["backend"]
    if backend == "none":
        return dict(result, status="unavailable", reason="unsupported_host")
    try:
        path = Path(app)
        if not rocket_import._local(path) or path.suffix.lower() != ".exe":
            return dict(result, status="refused", reason="absolute_local_exe_required")
        with _read(path, backend) as stream:
            result.update(_verify(stream, path, backend))
            if result["status"] != "candidate":
                return result
            if launch and result["sha256"] != pin:
                return dict(result, status="refused", reason="sha256_mismatch")
            if backend == "native-windows":
                if probe:
                    return dict(result, status="refused", reason="wine_probe_only")
                if result["arch"] != rocket_native.capabilities()["arch"]:
                    return dict(result, status="unavailable", reason="arch_mismatch")
                if launch:
                    result.update(_native(path))
                return result
        tools = rocket_wine.capabilities()
        if tools["status"] != "candidate":
            return dict(result, status="unavailable", reason=tools["reason"],
                        missing=tools.get("missing", []))
        if launch:
            result.update(_wine(path, pin, timeout_s, probe))
        return result
    except (OSError, TypeError, ValueError, RuntimeError):
        return dict(result, status="refused", reason="invalid_path")


def inspect_exe(app) -> dict:
    """Local file review only. A candidate still needs explicit consent to open."""
    return _route(app)


def open_exe(app, *, sha256, trust_local_build=False, timeout_s=60,
             expect_window_probe=False) -> dict:
    """Open natively on matching Windows, or test on Linux's private Wine display.

    The deadline and optional reference fixture receipt are for Wine only.
    Trust the entire local build directory, not merely the name or digest.
    """
    if trust_local_build is not True:
        return dict(_base(), status="refused", reason="trust_required")
    if type(sha256) is not str or not re.fullmatch("[a-f0-9]{64}", sha256):
        return dict(_base(), status="refused", reason="invalid_sha256")
    if type(timeout_s) is not int or not 1 <= timeout_s <= 120 or type(expect_window_probe) is not bool:
        return dict(_base(), status="refused", reason="invalid_limits")
    return _route(app, launch=True, pin=sha256, timeout_s=timeout_s, probe=expect_window_probe)
