"""Inspect developer-built .app bundles, probe this Mac, or test a fixed fixture."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import stat
import struct
import subprocess
import tempfile
from xml.parsers.expat import ExpatError

from rocket_native import capabilities as native_host, run_native

_CPUS = {0x01000007: "x86_64", 0x0100000C: "arm64"}
_MAX_PLIST = 1 << 20
_ID = "dev.rocket.NativeSmoke"
_MARKER = "rocket-macos-bundle-ok"
_TOOL_ENV = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C"}


class Refusal(ValueError):
    """The requested inspection or local check could not be performed."""


def _require(ok, reason):
    if not ok:
        raise Refusal(reason)


def _architectures(stream, size):
    """Recognize modern thin and universal application headers, not code validity."""
    def thin(offset, length):
        _require(length >= 32, "short_header")
        stream.seek(offset)
        magic, cpu, _, kind = struct.unpack("<IIII", stream.read(16))
        _require(magic == 0xFEEDFACF and kind == 2, "not_64bit_executable")
        _require(cpu in _CPUS, "unsupported_cpu")
        return cpu

    _require(size >= 8, "short_header")
    magic, count = struct.unpack(">II", stream.read(8))
    if magic not in (0xCAFEBABE, 0xCAFEBABF):
        return [_CPUS[thin(0, size)]]
    record = struct.Struct(">IIIII" if magic == 0xCAFEBABE else ">IIQQII")
    header_size = 8 + record.size * count
    _require(1 <= count <= 16 and header_size <= size, "invalid_slice_table")
    table = list(record.iter_unpack(stream.read(record.size * count)))
    _require(len(table) == count, "short_slice_table")
    end = header_size
    labels = []
    for cpu, _, offset, length, *_ in sorted(table, key=lambda row: row[2]):
        _require(end <= offset and offset + length <= size, "invalid_slice_range")
        _require(cpu == thin(offset, length), "inconsistent_slice")
        end = offset + length
        if _CPUS[cpu] not in labels:
            labels.append(_CPUS[cpu])
    return sorted(labels)


def _open_part(stack, parent, name, *, folder=False):
    """Keep each parent open while walking the bundle. Never follow links inside it."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if folder:
        flags |= os.O_DIRECTORY
    try:
        fd = os.open(name, flags, dir_fd=parent)
    except OSError as exc:
        raise Refusal("missing_or_unsafe_component") from exc
    stack.callback(os.close, fd)
    if not folder:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "wrong_file_type")
    return fd


def inspect_app(path: Path) -> dict:
    """Metadata only, for a static trusted local build, never a launch token."""
    _require(os.name == "posix", "posix_inspector_required")
    _require(path.is_absolute() and path.suffix == ".app", "absolute_app_required")
    _require(".." not in path.parts, "noncanonical_path")
    with ExitStack() as stack:
        root = _open_part(stack, None, path, folder=True)
        contents = _open_part(stack, root, "Contents", folder=True)
        plist = _open_part(stack, contents, "Info.plist")
        with os.fdopen(plist, "rb", closefd=False) as stream:
            data = stream.read(_MAX_PLIST + 1)
        _require(len(data) <= _MAX_PLIST, "plist_too_large")
        ident, name = _read_info(data)
        folder = _open_part(stack, contents, "MacOS", folder=True)
        program = _open_part(stack, folder, name)
        with os.fdopen(program, "rb", closefd=False) as stream:
            info = os.fstat(program)
            _require(info.st_mode & 0o111, "missing_execute_bit")
            arches = _architectures(stream, info.st_size)
    return {"status": "inspected", "bundle_id": ident, "executable": name,
            "architectures": arches, "launched": False}


def _read_info(data):
    try:
        meta = plistlib.loads(data)
    except (plistlib.InvalidFileException, ValueError, TypeError, ExpatError,
            OverflowError, RecursionError, IndexError, KeyError, struct.error) as exc:
        raise Refusal("invalid_plist") from exc
    _require(isinstance(meta, dict) and meta.get("CFBundlePackageType") == "APPL",
             "not_application")
    ident = meta.get("CFBundleIdentifier")
    _require(isinstance(ident, str) and re.fullmatch(r"[a-zA-Z0-9.-]{1,255}", ident),
             "invalid_identifier")
    name = meta.get("CFBundleExecutable")
    _require(isinstance(name, str) and name not in ("", ".", "..")
             and name.isprintable() and not any(c in name for c in "/\\:"),
             "invalid_entrypoint")
    return ident, name


def _tool(*argv):
    # Only system tools and fixed arguments; no input from a selected .app.
    result = subprocess.run(argv, env=_TOOL_ENV, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=60, check=False)
    _require(result.returncode == 0, f"{Path(argv[0]).name}_failed")
    return result.stdout.decode("utf-8", "replace").strip()


def _tools_installed():
    # Skip the developer tool shims if there is no active developer directory.
    try:
        root = Path(_tool("/usr/bin/xcode-select", "-p"))
        return root.is_absolute() and root.is_dir()
    except (OSError, Refusal, subprocess.TimeoutExpired):
        return False


def probe() -> dict:
    host = native_host()
    result = {"native": host, "guest_verified": False, "vm_backend": "unavailable",
              "virtualization_supported": None}
    if host["os"] != "macos":
        return {**result, "reason": "mac_host_required"}
    if host["arch"] != "arm64":
        return {**result, "reason": "native_apple_silicon_process_required"}
    version = platform.mac_ver()[0].split(".")[0]
    if not version.isdigit() or int(version) < 12:
        return {**result, "reason": "macos_12_or_later_required"}
    if not _tools_installed():
        return {**result, "reason": "developer_tools_required_for_probe"}
    try:
        flag = _tool("/usr/bin/xcrun", "--sdk", "macosx", "swift", "-e",
                     'import Virtualization; print(VZVirtualMachine.isSupported ? "yes" : "no")')
    except (OSError, Refusal, subprocess.TimeoutExpired):
        return {**result, "reason": "framework_probe_failed"}
    if flag not in ("yes", "no"):
        return {**result, "reason": "unexpected_framework_result"}
    return {**result, "virtualization_supported": flag == "yes",
            "reason": "host_only_not_guest_validation" if flag == "yes" else "host_unsupported"}


def smoke(*, trusted_fixture=False) -> dict:
    """Run only our own temporary, locally signed Foundation executable."""
    _require(trusted_fixture is True, "fixture_consent_required")
    host = native_host()
    _require(host["os"] == "macos" and host["arch"] in _CPUS.values(), "mac_host_required")
    _require(_tools_installed(), "developer_tools_required")
    with tempfile.TemporaryDirectory(prefix="rocket-macos-") as work:
        directory = Path(work).resolve()
        bundle = directory / "Rocket Smoke.app"
        contents = bundle / "Contents"
        binary = contents / "MacOS" / "RocketSmoke"
        binary.parent.mkdir(parents=True)
        (contents / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": _ID, "CFBundleExecutable": binary.name,
            "CFBundleName": "Rocket Smoke", "CFBundlePackageType": "APPL",
            "CFBundleVersion": "1", "CFBundleShortVersionString": "1.0",
        }))
        source = directory / "main.m"
        source.write_text(
            '#import <Foundation/Foundation.h>\n#include <stdio.h>\n'
            'int main(void) { @autoreleasepool {\n'
            f'    if (![NSBundle.mainBundle.bundleIdentifier isEqualToString:@"{_ID}"]) return 7;\n'
            f'    puts("{_MARKER}"); return 0;\n'
            '} }\n', encoding="utf-8",
        )
        _tool("/usr/bin/xcrun", "--sdk", "macosx", "clang", "-arch", host["arch"],
              "-fobjc-arc", "-framework", "Foundation", str(source), "-o", str(binary))
        _tool("/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(bundle))
        _tool("/usr/bin/codesign", "--verify", "--strict", str(bundle))
        inspected = inspect_app(bundle)
        _require(inspected["bundle_id"] == _ID and inspected["executable"] == binary.name
                 and host["arch"] in inspected["architectures"], "fixture_mismatch")
        report = run_native([str(binary)], trusted=True, target_os="macos",
                            target_arch=host["arch"], timeout_s=10, log_bytes=1024)
        passed = (report["status"] == "exited" and report["exit_code"] == 0
                  and report["stdout"].strip() == _MARKER and not report["stdout_truncated"])
        return {"status": "passed" if passed else "failed", "scope": "native_bundle_fixture",
                "bundle_id": _ID, "runner": report}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("capabilities")
    inspect = commands.add_parser("inspect")
    inspect.add_argument("app", type=Path)
    fixture = commands.add_parser("smoke", allow_abbrev=False)
    fixture.add_argument("--trusted-fixture", action="store_true",
                         help="Build, ad hoc sign and run this project's own local test app.")
    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            result = inspect_app(args.app)
        elif args.command == "capabilities":
            result = probe()
        else:
            result = smoke(trusted_fixture=args.trusted_fixture)
    except Refusal as exc:
        result = {"status": "refused", "reason": str(exc)}
    except (OSError, struct.error, subprocess.TimeoutExpired, RuntimeError) as exc:
        result = {"status": "error", "reason": type(exc).__name__}
    print(json.dumps(result, sort_keys=True))
    if result.get("status") == "refused":
        return 2
    return int(result.get("status") in ("failed", "error"))


if __name__ == "__main__":
    raise SystemExit(main())
