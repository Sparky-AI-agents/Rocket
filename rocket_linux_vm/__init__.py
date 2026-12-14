"""Run only Rocket's built-in Linux test applications in a disposable QEMU VM."""
from __future__ import annotations

import os
import platform
import re
import secrets
import selectors
import subprocess
import tempfile
import time
from pathlib import Path

from .initramfs import initramfs
from .preparation import ENV, KERNEL, QEMU, IntegrityError, stage

RAM_MIB = (256, 512, 1024, 2048)
FIXTURES = ("pass", "fail", "archive")
_LOG_LIMIT = 32 * 1024


def _arguments(ram_mib, fixture, nonce):
    # Files come only from the runner's private checked directory.
    return [
        "./" + QEMU, "-L", ".", "-bios", "bios-256k.bin", "-nodefaults",
        "-no-user-config", "-display", "none", "-no-reboot",
        "-machine", "pc,accel=tcg", "-cpu", "max", "-m", f"{ram_mib}M",
        "-smp", "1", "-serial", "stdio", "-nic", "none", "-monitor", "none",
        "-kernel", KERNEL, "-initrd", "guest.cpio",
        "-append", f"console=ttyS0,115200 quiet panic=1 rdinit=/init -- {fixture} {nonce}",
    ]


def _evidence(log, fixture, nonce, ram_mib):
    """QEMU success alone is never evidence that the guest app worked."""
    lines = [s for s in log.splitlines() if s.startswith("ROCKET_")]
    if len(lines) != 3 or "reboot: Power down" not in log.split(lines[-1], 1)[-1]:
        return None
    boot = re.fullmatch(
        rf"ROCKET_BOOT {nonce} Linux {re.escape(KERNEL[8:])} x86_64 ram_kib=(\d{{1,9}})",
        lines[0],
    )
    exit_line = re.fullmatch(rf"ROCKET_EXIT {nonce} code=(\d{{1,3}})", lines[2])
    if not boot or not exit_line:
        return None
    kib, code = int(boot[1]), int(exit_line[1])
    if not ram_mib * 512 <= kib <= ram_mib * 1024 or code > 255:
        return None
    proof = dict(guest_ram_kib=kib, guest_exit_code=code, guest_kernel=KERNEL[8:])
    if fixture == "archive":
        if code:
            # A matching stage-specific failure is evidence of a failed app,
            # not a verified successful restore.
            if code not in range(81, 87) or lines[1] != f"ROCKET_APP {nonce} archive error={code}":
                return None
        else:
            match = re.fullmatch(
                rf"ROCKET_APP {nonce} archive bytes=2097152 gzip_bytes=([1-9][0-9]{{0,6}}) "
                r"crc32=e7c8e9b5 cleaned=1",
                lines[1],
            )
            if not match or not 18 < int(match[1]) < 2_097_152:
                return None
            proof.update(archive_source_bytes=2_097_152, archive_gzip_bytes=int(match[1]),
                         archive_crc32="e7c8e9b5", archive_cleaned=True)
    elif lines[1] != f"ROCKET_APP {nonce} {fixture} pages=2048":
        return None
    return proof


def _sample_kib(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text("ascii").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except (OSError, UnicodeError, ValueError):
        pass
    return 0


def _boot(folder, argv, timeout_s):
    started = time.monotonic()
    log = bytearray()
    peak = 0
    result = {}
    # "." is a private, freshly populated, verified directory here.
    with subprocess.Popen(
        argv, cwd=folder, env={**ENV, "LD_LIBRARY_PATH": "."},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        bufsize=0, start_new_session=True,
    ) as vm, selectors.DefaultSelector() as sel:
        try:
            sel.register(vm.stdout, selectors.EVENT_READ)
            while True:
                remaining = started + timeout_s - time.monotonic()
                if remaining <= 0:
                    result["status"] = "timed_out"
                    break
                peak = max(peak, _sample_kib(vm.pid))
                if not sel.select(min(0.025, remaining)):
                    continue
                chunk = os.read(vm.stdout.fileno(), 4096)
                if not chunk:
                    try:
                        vm.wait(timeout=max(0, started + timeout_s - time.monotonic()))
                    except subprocess.TimeoutExpired:
                        result["status"] = "timed_out"
                    break
                space = _LOG_LIMIT - len(log)
                log.extend(chunk[:space])
                if len(chunk) > space:
                    result["status"] = "log_overflow"
                    break
        finally:
            if vm.poll() is None:
                vm.kill()
            vm.wait()
        result.update(
            qemu_exit_code=vm.returncode,
            boot_to_exit_ms=round((time.monotonic() - started) * 1000, 1),
            qemu_sampled_peak_rss_kib=peak or None,
            serial_log=log.decode("utf-8", errors="replace").replace("\r", ""),
        )
    return result


def run_smoke(tools: Path, *, fixture="pass", ram_mib=2048, timeout_s=30):
    """Boot a known fixture. Never accepts user executables or arbitrary VM flags."""
    result = {"backend": "qemu-tcg", "os": "linux", "arch": "x86_64", "vcpu": 1}
    if (type(fixture) is not str or fixture not in FIXTURES
            or type(ram_mib) is not int or ram_mib not in RAM_MIB
            or type(timeout_s) is not int or not 1 <= timeout_s <= 120):
        return {**result, "status": "refused", "reason": "unsupported_profile"}
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        return {**result, "status": "unavailable", "reason": "linux_amd64_required"}
    result.update(fixture=fixture, configured_guest_mib=ram_mib)
    nonce = secrets.token_hex(12)
    try:
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            stage(Path(tools), folder)
            source = Path(__file__).resolve().with_name("fixture.c")
            subprocess.run(
                ["/usr/bin/gcc", "-static", "-Os", "-s", "-Wall", "-Wextra",
                 "-Werror", str(source), "-o", "init"],
                cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=30, check=True, env=ENV,
            )
            archive = None
            if fixture == "archive":
                try:
                    subprocess.run(
                        ["/usr/bin/gcc", "-static", "-Os", "-s", "-Wall", "-Wextra",
                         "-Werror", str(source.with_name("archive.c")), "-lz", "-o", "archive"],
                        cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=30, check=True, env=ENV,
                    )
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    return {**result, "status": "unavailable", "reason": "archive_compile_failed"}
                archive = (folder / "archive").read_bytes()
            (folder / "guest.cpio").write_bytes(
                initramfs((folder / "init").read_bytes(), archive_app=archive)
            )
            result.update(_boot(folder, _arguments(ram_mib, fixture, nonce), timeout_s))
    except IntegrityError:
        return {**result, "status": "unavailable", "reason": "missing_or_invalid_tools"}
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return {**result, "status": "unavailable", "reason": "fixture_compile_failed"}
    except OSError as exc:
        return {**result, "status": "unavailable", "reason": "host_error", "errno": exc.errno}
    if "status" in result:
        return result
    proof = _evidence(result["serial_log"], fixture, nonce, ram_mib)
    if result["qemu_exit_code"] != 0 or not proof:
        return {**result, "status": "boot_error"}
    status = "passed" if proof["guest_exit_code"] == 0 else "failed"
    if fixture == "fail" and status == "passed":
        status = "unexpected_success"
    return {**result, **proof, "status": status}
