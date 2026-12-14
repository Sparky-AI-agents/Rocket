"""Run one explicitly trusted, SHA-256-pinned static Linux build in an offline VM."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import stat
import struct
import subprocess
import sys
import tempfile

from . import RAM_MIB, _arguments, _boot, initramfs
from .preparation import ENV, KERNEL, IntegrityError, stage

MAX_BYTES = 16 * 1024 * 1024
OUTPUT_LIMIT = 4096
_HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
_SEGMENT = struct.Struct("<IIQQQQQQ")


class _Refused(ValueError):
    """Reasons are constants only, never user inputs or host paths."""


def _check_elf(data: bytes) -> None:
    """Narrow compatibility screen, not code validation or proof of provenance."""
    if len(data) < _HEADER.size:
        raise _Refused("unsupported_elf")
    (ident, kind, machine, version, entry, table, _, flags, header_size,
     segment_size, count, _, _, _) = _HEADER.unpack_from(data)
    # ELF64 little endian, System V or Linux ABI, AMD64 ET_EXEC (non-PIE).
    if (ident[:7] != b"\x7fELF\x02\x01\x01" or ident[7] not in (0, 3)
            or (kind, machine, version, flags) != (2, 62, 1, 0)
            or header_size != _HEADER.size or segment_size != _SEGMENT.size
            or table < header_size or not 1 <= count <= 128
            or table + segment_size * count > len(data)):
        raise _Refused("unsupported_elf")
    executable_entry = False
    mapped = 0
    for i in range(count):
        typ, perms, offset, address, _, size, memory, align = _SEGMENT.unpack_from(
            data, table + segment_size * i)
        if typ in (2, 3):  # PT_DYNAMIC or PT_INTERP
            raise _Refused("unsupported_elf")
        if typ != 1:  # PT_LOAD
            continue
        mapped += memory
        if (size > memory or offset + size > len(data) or mapped > 64 * 1024 * 1024
                or address < 65536 or address + memory > 1 << 47
                or (address - offset) % 4096 != 0
                or (align > 1 and (align & (align - 1) or (address - offset) % align))):
            raise _Refused("unsupported_elf")
        if perms & 1 and address <= entry < address + size:
            executable_entry = True
    if not executable_entry:
        raise _Refused("unsupported_elf")


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _snapshot(path: Path, digest: str) -> bytes:
    """Use exactly the checked immutable bytes. Never execute or load them here."""
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.geteuid()
            or not before.st_mode & stat.S_IXUSR
            or before.st_mode & (stat.S_ISUID | stat.S_ISGID | stat.S_IWGRP | stat.S_IWOTH)):
        raise _Refused("ineligible_file")
    if not 0 < before.st_size <= MAX_BYTES:
        raise _Refused("app_size")
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY | os.O_CLOEXEC
    fd = os.open(path, flags)
    try:
        expected = _identity(before)
        if _identity(os.fstat(fd)) != expected:
            raise _Refused("app_changed")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(before.st_size + 1)
        if (len(data) != before.st_size or _identity(os.fstat(fd)) != expected
                or _identity(path.lstat()) != expected):
            raise _Refused("app_changed")
    finally:
        os.close(fd)
    if hashlib.sha256(data).hexdigest() != digest:
        raise _Refused("sha256_mismatch")
    _check_elf(data)
    return data


def _verdict(log: str, nonce: str, ram_mib: int) -> dict | None:
    """Only PID 1 writes protocol lines. Decode child output after validation."""
    lines = log.splitlines()
    markers = [line for line in lines if line.startswith("ROCKET_")]
    if len(markers) != 3 or not any(
        re.fullmatch(r"(?:\[\s*\d+\.\d+\]\s+)?reboot: Power down", line)
        for line in lines[lines.index(markers[-1]) + 1:]
    ):
        return None
    boot = re.fullmatch(
        rf"ROCKET_BOOT {nonce} Linux {re.escape(KERNEL[8:])} x86_64 ram_kib=([0-9]{{1,9}})",
        markers[0],
    )
    output = re.fullmatch(rf"ROCKET_OUTPUT {nonce} hex=([a-f0-9]*)", markers[1])
    end = re.fullmatch(
        rf"ROCKET_RESULT {nonce} (exit|signal|overflow|setup_error|exec_error)=(0|[1-9][0-9]{{0,2}})",
        markers[2],
    )
    if (not boot or not output or not end or not ram_mib * 512 <= int(boot[1]) <= ram_mib * 1024
            or len(output[1]) > 2 * OUTPUT_LIMIT or len(output[1]) % 2):
        return None
    raw = bytes.fromhex(output[1])
    kind, value = end[1], int(end[2])
    proof = dict(guest_kernel=KERNEL[8:], guest_ram_kib=int(boot[1]),
                 app_output=raw.decode("utf-8", errors="replace"), output_bytes=len(raw),
                 guest_exit_code=None, guest_signal=None, outcome=kind)
    if kind == "exit" and 0 <= value <= 255:
        return {**proof, "status": "passed" if value == 0 else "failed", "guest_exit_code": value}
    if kind == "signal" and 1 <= value <= 64:
        return {**proof, "status": "failed", "guest_signal": value}
    if kind == "overflow" and value == 1 and len(raw) == OUTPUT_LIMIT:
        return {**proof, "status": "log_overflow", "reason": "app_output_limit"}
    if kind in ("exec_error", "setup_error") and value == 1 and not raw:
        return {**proof, "status": "launch_error", "reason": kind}
    return None


def run_trusted(tools: Path, *, app: Path, sha256: str, trust_local_build=False,
                ram_mib=256, timeout_s=30) -> dict:
    """Direct CLI lane only. Trust is per call, never derived from the file or pin."""
    result = dict(backend="qemu-tcg", os="linux", arch="x86_64", vcpu=1, mode="trusted_static")
    if trust_local_build is not True:
        return {**result, "status": "refused", "reason": "trust_required"}
    if type(sha256) is not str or not re.fullmatch("[0-9a-f]{64}", sha256):
        return {**result, "status": "refused", "reason": "invalid_sha256"}
    if (type(ram_mib) is not int or ram_mib not in RAM_MIB
            or type(timeout_s) is not int or not 1 <= timeout_s <= 120):
        return {**result, "status": "refused", "reason": "unsupported_profile"}
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        return {**result, "status": "unavailable", "reason": "linux_amd64_required"}
    try:
        tools = Path(tools)
        data = _snapshot(Path(app), sha256)
    except _Refused as exc:
        return {**result, "status": "refused", "reason": str(exc)}
    except (OSError, TypeError, ValueError):
        return {**result, "status": "refused", "reason": "invalid_path"}
    result.update(configured_guest_mib=ram_mib, app_sha256=sha256, app_bytes=len(data))
    nonce = secrets.token_hex(12)
    try:
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            stage(tools, folder)
            source = Path(__file__).resolve().with_name("trusted_init.c")
            subprocess.run(
                ["/usr/bin/gcc", "-static", "-Os", "-s", "-Wall", "-Wextra",
                 "-Werror", str(source), "-o", "init"],
                cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=30, check=True, env=ENV,
            )
            (folder / "guest.cpio").write_bytes(
                initramfs((folder / "init").read_bytes(), trusted_app=data)
            )
            del data
            boot = _boot(folder, _arguments(ram_mib, "trusted", nonce), timeout_s)
    except IntegrityError:
        return {**result, "status": "unavailable", "reason": "missing_or_invalid_tools"}
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return {**result, "status": "unavailable", "reason": "init_compile_failed"}
    except (OSError, ValueError):
        return {**result, "status": "unavailable", "reason": "host_error"}
    log = boot.pop("serial_log")
    result.update(boot)
    if "status" in result:
        return result
    proof = _verdict(log, nonce, ram_mib)
    if result["qemu_exit_code"] != 0 or proof is None:
        return {**result, "status": "boot_error"}
    return {**result, **proof}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid_arguments")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--tools", type=Path, required=True, help="prepared Rocket VM cache")
    parser.add_argument("--app", type=Path, required=True, help="local static non-PIE AMD64 ELF")
    parser.add_argument("--sha256", required=True, help="expected SHA-256 from your trusted build")
    parser.add_argument("--trust-local-build", action="store_true",
                        help="I built and trust this program; not for hostile inputs")
    parser.add_argument("--ram-mib", type=int, choices=RAM_MIB, default=256)
    parser.add_argument("--timeout", type=int, default=30, help="QEMU deadline in seconds, 1-120")
    argv = sys.argv[1:] if argv is None else argv
    options = [arg.split("=", 1)[0] for arg in argv if arg.startswith("--")]
    try:
        if len(options) != len(set(options)):
            raise ValueError("duplicate_option")
        args = parser.parse_args(argv)
    except ValueError:
        print(json.dumps({"status": "refused", "reason": "invalid_arguments"}))
        return 2
    result = run_trusted(args.tools, app=args.app, sha256=args.sha256,
                         trust_local_build=args.trust_local_build,
                         ram_mib=args.ram_mib, timeout_s=args.timeout)
    print(json.dumps(result, sort_keys=True))
    return {"passed": 0, "failed": 1, "timed_out": 124}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
