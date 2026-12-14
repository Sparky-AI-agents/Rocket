"""Trusted fixture proofs only. Never use the CLI to execute an arbitrary app."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
HOSTS = {"linux-native": "linux", "linux-guest": "linux",
         "windows-native": "win32", "macos-native": "darwin"}
WINDOWS_CASES = ["no_consent", "wrong_platform", "success", "failure",
                 "both_streams", "timeout"]
CODES = {"passed": 0, "failed": 1, "unavailable": 2, "refused": 3}


class Unavailable(Exception):
    """The selected proof has an unmet prerequisite, not a successful test."""


def require(condition):
    if not condition:
        raise ValueError("unexpected_evidence")


def check(report, **expected):
    require(type(report) is dict)
    for key, value in expected.items():
        require(type(report.get(key)) is type(value) and report[key] == value)


def linux_native():
    from rocket_native import capabilities, run_native

    host = capabilities()
    if host.get("available") is False:
        raise Unavailable
    check(host, backend="native", os="linux", available=True, isolated=False)
    require(host["arch"] in ("x86", "x86_64", "arm64", "armv7"))
    for source, code, output in (("print('rocket-ok')", 0, "rocket-ok\n"),
                                 ("raise SystemExit(17)", 17, "")):
        result = run_native(
            [sys.executable, "-I", "-S", "-B", "-c", source], trusted=True,
            target_os="linux", target_arch=host["arch"], timeout_s=5, log_bytes=64,
        )
        check(result, status="exited", backend="native", isolated=False, os="linux",
              arch=host["arch"], exit_code=code, stdout=output, stderr="",
              stdout_truncated=False, stderr_truncated=False, streams_closed=True)


def linux_guest(tools):
    from rocket_linux_vm import run_smoke
    from rocket_linux_vm.preparation import KERNEL

    if not tools.is_dir():
        raise Unavailable
    for fixture, status, code in (("pass", "passed", 0), ("fail", "failed", 42)):
        result = run_smoke(tools, fixture=fixture, ram_mib=2048, timeout_s=45)
        if result.get("status") == "unavailable":
            raise Unavailable
        check(result, status=status, backend="qemu-tcg", os="linux", arch="x86_64",
              fixture=fixture, vcpu=1, configured_guest_mib=2048,
              guest_exit_code=code, qemu_exit_code=0, guest_kernel=KERNEL[8:])
        kib = result["guest_ram_kib"]
        require(type(kib) is int and 2048 * 512 <= kib <= 2048 * 1024)


def windows_native():
    script = ROOT / "tools/windows/smoke.py"
    if not script.is_file():
        raise Unavailable
    safe = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH"}
    process = subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(script), "--run-trusted-fixture"],
        cwd=ROOT, env={k: v for k, v in os.environ.items() if k.upper() in safe},
        shell=False, stdin=subprocess.DEVNULL, capture_output=True, timeout=160,
    )
    require(not process.stderr and len(process.stdout) <= 4096)
    result = json.loads(process.stdout)
    if process.returncode == 2 and result.get("status") == "unavailable":
        raise Unavailable
    require(process.returncode == 0)
    check(result, status="passed", backend="native", isolated=False,
          os="windows", cases=WINDOWS_CASES)
    require(result["arch"] in ("x86", "x86_64", "arm64", "armv7"))


def macos_native():
    from rocket_macos import Refusal, smoke

    try:
        result = smoke(trusted_fixture=True)
    except Refusal as exc:
        if str(exc) in ("mac_host_required", "developer_tools_required"):
            raise Unavailable from exc
        raise
    check(result, status="passed", scope="native_bundle_fixture",
          bundle_id="dev.rocket.NativeSmoke")
    check(result["runner"], status="exited", backend="native", isolated=False,
          os="macos", exit_code=0, stdout="rocket-macos-bundle-ok\n", stderr="",
          stdout_truncated=False, stderr_truncated=False, streams_closed=True)


def run(args):
    if len(args) < 2 or args[0] not in HOSTS or args[1] != "--trusted-fixtures":
        return "refused"
    profile = args[0]
    if profile == "linux-guest":
        if len(args) != 4 or args[2] != "--tools" or not Path(args[3]).is_absolute():
            return "refused"
    elif len(args) != 2:
        return "refused"
    if sys.platform != HOSTS[profile] or sys.version_info < (3, 10):
        return "unavailable"
    try:
        if profile == "linux-guest":
            linux_guest(Path(args[3]))
        elif profile == "linux-native":
            linux_native()
        elif profile == "windows-native":
            windows_native()
        else:
            macos_native()
    except Unavailable:
        return "unavailable"
    except ModuleNotFoundError as exc:
        if exc.name in ("rocket_native", "rocket_linux_vm", "rocket_macos"):
            return "unavailable"
        return "failed"
    except Exception:
        # Never put application data, arbitrary paths or traceback text in CI logs.
        return "failed"
    return "passed"


def main(args):
    status = run(args)
    profile = args[0] if args and args[0] in HOSTS else "unknown"
    print(json.dumps({"profile": profile, "status": status}, sort_keys=True))
    return CODES[status]


if __name__ == "__main__":
    # Run with -I -S -B. Only append this reviewed checkout after the standard library.
    sys.path.append(str(ROOT))
    sys.exit(main(sys.argv[1:]))
