"""Inspect a trusted Mac disk image, then open one explicitly selected app."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import struct
import subprocess
import tempfile

from rocket_macos import Refusal, inspect_app
from rocket_native import capabilities, run_native

_HDI = "/usr/bin/hdiutil"


def _tool(reason, *args):
    # Do not inherit a shell, answer license prompts or request elevation.
    try:
        subprocess.run(args, cwd="/", env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=60, check=True)
    except (OSError, subprocess.SubprocessError):
        raise Refusal(reason) from None


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _check_image(path, identity):
    if _identity(path.lstat()) != identity:
        raise Refusal("image_changed")


def _image(path):
    if path.suffix.lower() != ".dmg" or not stat.S_ISREG(path.lstat().st_mode):
        raise Refusal("regular_dmg_required")
    digest = hashlib.sha256()
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or not info.st_size:
            raise Refusal("regular_dmg_required")
        while block := stream.read(1 << 20):
            digest.update(block)
        identity = _identity(info)
        _check_image(path, identity)
    return digest.hexdigest(), identity


def _apps(entries):
    items = []
    for index, entry in enumerate(entries):
        path = Path(entry)
        if index >= 4096:
            raise Refusal("too_many_entries")
        if (path.suffix != ".app" or path.name.startswith(".")
                or not path.name.isprintable() or not entry.is_dir(follow_symlinks=False)):
            continue
        try:
            info = inspect_app(path)
        except (Refusal, struct.error):
            continue
        items.append({"name": path.name, "bundle_id": info["bundle_id"],
                      "architectures": info["architectures"]})
        if len(items) > 128:
            raise Refusal("too_many_apps")
    if not items:
        raise Refusal("no_supported_app")
    return sorted(items, key=lambda item: item["name"])


def _launch(bundle, timeout_s, result):
    # Use Launch Services rather than running Contents/MacOS directly.
    report = run_native(["/usr/bin/open", "-n", "-W", str(bundle)], target_os="macos",
                        trusted=True, timeout_s=timeout_s, log_bytes=0)
    result.update(timeout_scope="open_wait", launcher_exit_code=report.get("exit_code"))
    if report["status"] == "exited" and report["exit_code"] == 0:
        result.update(status="opened", launched=True)
    elif report["status"] == "timed_out":
        result.update(status="timed_out", launched=None, reason="app_may_still_be_running")
    else:
        result.update(status="launch_error", reason="launch_services_failed")


def _cleanup(volume, result):
    # Never force-eject, detach a supplied path, or recursively delete a mount.
    try:
        if os.path.ismount(volume):
            _tool("eject_failed", _HDI, "detach", str(volume))
        if volume.exists():
            volume.rmdir()
    except (OSError, Refusal):
        result["cleanup_required"] = True
        if result.get("status") == "inspected":
            result.update(status="refused", reason="eject_failed")


def open_dmg(path, *, app=None, trusted=False, expected_sha256=None, timeout_s=300):
    """List without launch. Opening requires the exact name, digest and explicit trust.

    For static local images from trusted sources only. No VM or Linux emulation.
    The time limit applies to the Launch Services wait, not the GUI process.
    """
    result = {"backend": "macos_dmg", "isolated": False, "launched": False,
              "window_verified": False, "cleanup_required": False}
    host = capabilities()
    volume = None
    try:
        if host["os"] != "macos":
            raise Refusal("mac_host_required")
        if app is not None:
            if trusted is not True:
                raise Refusal("trust_required")
            if not isinstance(expected_sha256, str) or not expected_sha256:
                raise Refusal("inspection_required")
            if type(timeout_s) not in (int, float) or not 0 < timeout_s <= 86400:
                raise Refusal("invalid_limits")
        path = Path(path).absolute()
        digest, identity = _image(path)
        if expected_sha256 is not None and expected_sha256 != digest:
            raise Refusal("image_changed")
        volume = Path(tempfile.mkdtemp(prefix="rocket-dmg-")).resolve()
        _tool("attach_failed", _HDI, "attach", "-readonly", "-nobrowse", "-noautoopen",
              "-mountpoint", str(volume), str(path))
        if not os.path.ismount(volume) or not (os.statvfs(volume).f_flag & os.ST_RDONLY):
            raise Refusal("readonly_mount_required")
        with os.scandir(volume) as entries:
            items = _apps(entries)
        _check_image(path, identity)
        if app is None:
            result.update(status="inspected", apps=items, sha256=digest)
        else:
            selected = next((item for item in items if item["name"] == app), None)
            if selected is None:
                raise Refusal("select_listed_app")
            if host["arch"] not in selected["architectures"]:
                raise Refusal("arch_mismatch")
            bundle = volume / selected["name"]
            _tool("invalid_signature", "/usr/bin/codesign", "--verify", "--deep",
                  "--strict", str(bundle))
            _tool("macos_policy_rejected", "/usr/sbin/spctl", "--assess", "--type",
                  "execute", str(bundle))
            _check_image(path, identity)
            _launch(bundle, timeout_s, result)
    except Refusal as exc:
        result.update(status="refused", reason=str(exc))
    except (OSError, ValueError, TypeError, RuntimeError):
        result.update(status="refused", reason="image_unavailable")
    finally:
        if volume is not None:
            _cleanup(volume, result)
    return result
