"""Explicit, private-display Wine compatibility tests for trusted local Win64 builds."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import struct
import tempfile

import rocket_import
from rocket_native import run_native

MAX_BYTES = 64 * 1024 * 1024
_REQUIRED = ("bwrap", "Xvfb", "xvfb-run", "xauth", "xkbcomp", "python3")
_WINE = "/usr/lib/wine/wine64"
_BASE = dict(backend="wine-xvfb", host_os="linux", target_os="windows", arch="x86_64",
             vm_verified=False, window_receipt=False, compatibility_layer=True)


class _Refused(ValueError):
    pass


def _host_ok():
    return platform.system() == "Linux" and platform.machine() == "x86_64"


def capabilities() -> dict:
    """Inventory only: a present binary is not proof that namespaces or Wine work."""
    if not _host_ok():
        return {**_BASE, "host_os": platform.system().lower(), "status": "unavailable",
                "reason": "linux_x86_64_required"}
    tools = ["/usr/bin/" + name for name in _REQUIRED] + [_WINE]
    missing = [Path(name).name for name in tools
               if not Path(name).is_file() or not os.access(name, os.X_OK)]
    if missing:
        return {**_BASE, "status": "unavailable", "reason": "missing_tools", "missing": missing}
    return {**_BASE, "status": "candidate", "namespace_verified": False}


def _check_image(data: bytes):
    # Reuse the inert importer, then narrow to self-contained native Win64 GUI images.
    info = rocket_import._pe(data[:rocket_import.HEADER_BYTES])
    if info["kind"] != "windows-exe" or info["arch"] != "x86_64":
        raise _Refused("win64_gui_required")
    offset = struct.unpack_from("<I", data, 60)[0]
    opt = offset + 24
    sections, size, flags = struct.unpack_from("<H12xHH", data, offset + 6)
    entry = struct.unpack_from("<I", data, opt + 16)[0]
    subsystem = struct.unpack_from("<H", data, opt + 68)[0]
    table = opt + size
    if (subsystem != 2 or flags & 0x1000 or not entry or not 1 <= sections <= 96
            or table + 40 * sections > len(data)):
        raise _Refused("win64_gui_required")
    found = False
    for idx in range(sections):
        va, length, start, attrs = struct.unpack_from(
            "<III12xI", data, table + idx * 40 + 12
        )
        if length and (start < table + 40 * sections or start + length > len(data)):
            raise _Refused("invalid_sections")
        if attrs & 0x20000000 and va <= entry < va + length:
            found = True
    if not found:
        raise _Refused("invalid_entry")


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _snapshot(path: Path, digest: str) -> bytes:
    if (not path.is_absolute() or path.suffix.lower() != ".exe"
            or path.resolve(strict=True) != path):
        raise _Refused("absolute_local_exe_required")
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.geteuid()
            or before.st_mode & (stat.S_ISUID | stat.S_ISGID | stat.S_IWGRP | stat.S_IWOTH)):
        raise _Refused("ineligible_file")
    if not 0 < before.st_size <= MAX_BYTES:
        raise _Refused("app_size")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        expected = _identity(before)
        if _identity(os.fstat(fd)) != expected:
            raise _Refused("app_changed")
        data = stream.read(before.st_size + 1)
        if (len(data) != before.st_size or _identity(os.fstat(fd)) != expected
                or _identity(path.lstat()) != expected):
            raise _Refused("app_changed")
    if hashlib.sha256(data).hexdigest() != digest:
        raise _Refused("sha256_mismatch")
    _check_image(data)
    return data


def _command(folder: Path, repeats: int, probe: bool) -> list[str]:
    # Exact Linux distribution paths, not user PATH. No host display/socket, home,
    # credentials, Wine state, working tree, user arguments or networking.
    cmd = ["/usr/bin/bwrap", "--unshare-user", "--unshare-ipc", "--unshare-pid",
           "--unshare-net", "--unshare-uts", "--die-with-parent", "--new-session",
           "--cap-drop", "ALL", "--clearenv", "--proc", "/proc", "--dev", "/dev",
           "--tmpfs", "/tmp", "--dir", "/tmp/home", "--dir", "/tmp/run",
           "--dir", "/var/lib/xkb", "--dir", "/var/cache/fontconfig",
           "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
           "--symlink", "usr/lib64", "/lib64", "--chdir", "/tmp/home"]
    for path in ("/usr/bin", "/usr/lib", "/usr/lib64", "/usr/share",
                 "/etc/alternatives", "/etc/fonts"):
        cmd.extend(("--ro-bind", path, path))
    for name, dest in (("app.exe", "/rocket/app.exe"), ("driver.py", "/rocket/driver.py"),
                       ("passwd", "/etc/passwd"), ("group", "/etc/group")):
        cmd.extend(("--ro-bind", str(folder / name), dest))
    for key, value in {"PATH": "/usr/bin:/bin", "HOME": "/tmp/home", "USER": "rocket",
                       "LANG": "C.UTF-8", "WINEARCH": "win64", "WINEPREFIX": "/tmp/prefix",
                       "WINEDLLOVERRIDES": "mscoree,mshtml=", "WINEDEBUG": "-all"}.items():
        cmd.extend(("--setenv", key, value))
    return cmd + ["--", "/usr/bin/xvfb-run", "--server-args=-screen 0 1024x768x24 -nolisten tcp",
                  "/usr/bin/python3", "-I", "-S", "-B", "/rocket/driver.py", str(repeats),
                  "probe" if probe else "app"]


def _decode(report: dict, repeats: int, probe: bool) -> dict:
    if report["status"] == "timed_out":
        return {"status": "timed_out"}
    if (report["status"] != "exited" or report["exit_code"] != 0
            or not report["streams_closed"] or report["stdout_truncated"]):
        return {"status": "launch_error", "reason": "namespace_or_runtime_failed"}
    try:
        records = json.loads(report["stdout"])
    except (ValueError, RecursionError):
        records = None
    error = {"status": "launch_error", "reason": "invalid_driver_report"}
    if not isinstance(records, list) or not 1 <= len(records) <= repeats:
        return error
    for i, row in enumerate(records):
        if (not isinstance(row, list) or len(row) != 3 or type(row[0]) is not int
                or not 0 <= row[0] <= 255 or type(row[1]) is not int
                or not 0 < row[1] <= 120_000_000_000 or type(row[2]) is not bool
                or (not probe and row[2])):
            return error
        if row[0] or row[2] != probe:
            if i + 1 != len(records):
                return error
            return {"status": "failed", "reason": "wine_exit" if row[0] else "window_not_proven",
                    "run": i + 1, "exit_code": row[0]}
    if len(records) != repeats:
        return error
    milliseconds = [round(row[1] / 1_000_000, 3) for row in records]
    return {"status": "passed" if probe else "exited", "exit_code": 0,
            "window_receipt": probe, "cold_ms": milliseconds[0], "warm_ms": milliseconds[1:]}


def run_wine(app, *, sha256, trust_local_build=False, repeats=1,
             expect_window_probe=False, timeout_s=60) -> dict:
    """One single-file developer-built GUI executable; never an implicit native fallback."""
    if trust_local_build is not True:
        return {**_BASE, "status": "refused", "reason": "trust_required"}
    if type(sha256) is not str or not re.fullmatch("[0-9a-f]{64}", sha256):
        return {**_BASE, "status": "refused", "reason": "invalid_sha256"}
    if (type(repeats) is not int or not 1 <= repeats <= 10
            or type(timeout_s) is not int or not 1 <= timeout_s <= 120
            or type(expect_window_probe) is not bool):
        return {**_BASE, "status": "refused", "reason": "invalid_limits"}
    inventory = capabilities()
    if inventory["status"] != "candidate":
        return inventory
    try:
        data = _snapshot(Path(app), sha256)
    except _Refused as error:
        return {**_BASE, "status": "refused", "reason": str(error)}
    except (OSError, TypeError, ValueError, RuntimeError):
        return {**_BASE, "status": "refused", "reason": "invalid_path"}
    result = {**_BASE, "app_sha256": sha256, "app_bytes": len(data)}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            (folder / "app.exe").write_bytes(data)
            del data
            (folder / "driver.py").write_bytes(Path(__file__).with_name("_inside.py").read_bytes())
            (folder / "passwd").write_text(
                f"rocket:x:{os.getuid()}:{os.getgid()}:Rocket:/tmp/home:/bin/false\n",
                encoding="ascii")
            (folder / "group").write_text(f"rocket:x:{os.getgid()}:\n", encoding="ascii")
            report = run_native(_command(folder, repeats, expect_window_probe),
                                target_os="linux", target_arch="x86_64", trusted=True,
                                timeout_s=timeout_s, log_bytes=4096)
    except OSError:
        return {**result, "status": "launch_error", "reason": "staging_failed"}
    return {**result, "controller_elapsed_ms": report["elapsed_ms"],
            **_decode(report, repeats, expect_window_probe)}
