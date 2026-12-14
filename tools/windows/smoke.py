"""Exercise the native CLI with fixed, local Python fixtures. No VM is launched."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
ARCHES = {"x86", "x86_64", "arm64", "armv7"}


class CheckFailed(Exception):
    """A mismatch whose diagnostic can be reported without echoing app output."""


def _cli(*args: str, expected: int = 0) -> dict:
    result = subprocess.run(
        [sys.executable, "-E", "-s", "-S", "-B", "-m", "rocket_native", *args],
        cwd=ROOT, shell=False, stdin=subprocess.DEVNULL,
        capture_output=True, timeout=20,
    )
    if result.returncode != expected or result.stderr:
        raise CheckFailed("cli_exit_or_stderr")
    report = json.loads(result.stdout)
    if not isinstance(report, dict):
        raise CheckFailed("invalid_report")
    return report


def _check(actual: dict, **required) -> None:
    for key, value in required.items():
        if type(actual.get(key)) is not type(value) or actual[key] != value:
            raise CheckFailed("unexpected_" + key)


def _exercise(host: str, arch: str) -> list[str]:
    # Shared fixture path also exercised on Linux. Only main certifies Windows.
    passed = []

    def case(name, source, cli_code, *, trusted=True, target=host,
             seconds="5", limit="128", **required):
        args = ["run", "--os", target, "--arch", arch, "--timeout", seconds,
                "--log-bytes", limit]
        if trusted:
            args.append("--trusted")
        args.extend(["--", sys.executable, "-I", "-S", "-B", "-c", source])
        result = _cli(*args, expected=cli_code)
        _check(result, backend="native", os=host, arch=arch, isolated=False,
               **required)
        passed.append(name)

    case("no_consent", "raise SystemExit(59)", 2, trusted=False,
         status="refused", reason="trust_required")
    case("wrong_platform", "raise SystemExit(59)", 2,
         target="linux" if host == "windows" else "windows",
         status="refused", reason="os_mismatch")
    case("success", "import sys; sys.stdout.buffer.write(b'rocket-ok:' + "
         "sys.platform.encode('ascii'))", 0, status="exited", exit_code=0,
         stdout="rocket-ok:" + ("win32" if host == "windows" else host), stderr="",
         stdout_truncated=False, stderr_truncated=False, streams_closed=True)
    case("failure", "raise SystemExit(17)", 1, status="exited", exit_code=17)
    case("both_streams", "import sys; sys.stdout.buffer.write(b'A'*256); "
         "sys.stderr.buffer.write(b'B'*256)", 0, limit="16",
         status="exited", exit_code=0, stdout="A"*16, stderr="B"*16,
         stdout_bytes=256, stderr_bytes=256, stdout_truncated=True,
         stderr_truncated=True, streams_closed=True)
    case("timeout", "import time; time.sleep(3)", 124, seconds="0.5",
         status="timed_out")
    return passed


def main(args: list[str]) -> int:
    if args != ["--run-trusted-fixture"]:
        print(json.dumps({"status": "refused", "reason": "consent_required"}))
        return 2
    if os.name != "nt" or sys.platform != "win32":
        print(json.dumps({"status": "unavailable", "reason": "windows_required"}))
        return 2
    try:
        caps = _cli("capabilities")
        _check(caps, available=True, backend="native", os="windows",
               isolated=False, timeout_scope="child")
        if caps.get("arch") not in ARCHES:
            raise CheckFailed("unexpected_arch")
        checks = _exercise("windows", caps["arch"])
    except (CheckFailed, OSError, subprocess.TimeoutExpired, ValueError, TypeError) as exc:
        reason = str(exc) if isinstance(exc, CheckFailed) else type(exc).__name__
        print(json.dumps({"status": "failed", "reason": reason}))
        return 1
    print(json.dumps({"status": "passed", "backend": "native",
                      "isolated": False, "os": "windows", "arch": caps["arch"],
                      "build": sys.getwindowsversion().build,
                      "python": sys.version.split()[0], "cases": checks}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
