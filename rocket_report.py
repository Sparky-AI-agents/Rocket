"""Validate one local Rocket result and emit fixed metadata, never logs or argv."""
from __future__ import annotations

import argparse
import json
import math
import sys

_NATIVE = ("exited", "timed_out", "cancelled", "refused", "launch_error", "runner_error")
_GUEST = ("passed", "failed", "unexpected_success", "timed_out", "refused",
          "unavailable", "log_overflow", "boot_error")
_COMPLETED = ("exited", "passed", "failed", "unexpected_success")
_MAX_BYTES = 16 * 1024 * 1024  # Two max 1 MiB streams, even if JSON-escaped.


def _require(valid):
    if not valid:
        raise ValueError("incomplete or conflicting run evidence")


def _integer(value, low, high):
    _require(type(value) is int and low <= value <= high)
    return value


def _choice(value, allowed):
    _require(type(value) is str and value in allowed)
    return value


def _archive(raw, code):
    if code:
        _require(81 <= code <= 86)
    else:
        _integer(raw.get("archive_source_bytes"), 2_097_152, 2_097_152)
        _integer(raw.get("archive_gzip_bytes"), 19, 2_097_151)
        _require(raw.get("archive_cleaned") is True and raw.get("archive_crc32") == "e7c8e9b5")


def project(raw: dict) -> dict:
    """Accept only a raw runner record, not a dispatch wrapper or old summary."""
    _require(type(raw) is dict and raw.keys().isdisjoint(("schema", "detail", "app_exit_code")))
    backend = _choice(raw.get("backend"), ("native", "qemu-tcg"))
    vm = backend == "qemu-tcg"
    _require(raw.keys().isdisjoint(("exit_code",) if vm else ("guest_exit_code", "qemu_exit_code")))
    status = _choice(raw.get("status"), _GUEST if vm else _NATIVE)
    system = _choice(raw.get("os"), ("linux",) if vm else ("windows", "macos", "linux", "unknown"))
    arch = _choice(raw.get("arch"), ("x86_64",) if vm else
                   ("x86_64", "arm64", "x86", "armv7", "unknown"))
    finished = status in _COMPLETED
    duration = raw.get("boot_to_exit_ms" if vm else "elapsed_ms")
    if duration is not None:
        _require(type(duration) in (int, float) and 0 <= duration <= 2**53)
        duration = float(duration)
    if finished:
        _require(duration is not None and system != "unknown" and arch != "unknown")

    code = raw.get("guest_exit_code" if vm else "exit_code")
    if code is not None or finished:
        _integer(code, 0 if vm else -(2**31), 255 if vm else 2**32 - 1)
    out = {"schema": "rocket.summary.v1", "backend": backend, "os": system,
           "arch": arch, "status": status, "duration_ms": duration,
           "mode": "fixture_vm" if vm else "host_process", "exit_code": code}
    if not vm:
        _require(raw.get("isolated", False) is False)
        if status not in ("exited", "timed_out", "cancelled"):
            _require(code is None)
        if status == "cancelled":
            _require(raw.get("started") is (code is not None))
        return {**out, "isolated": False}

    memory = raw.get("configured_guest_mib")
    fixture = raw.get("fixture")
    emulator = raw.get("qemu_exit_code")
    if memory is not None or finished:
        _require(type(memory) is int and memory in (256, 512, 1024, 2048))
    if fixture is not None or finished:
        _choice(fixture, ("pass", "fail", "archive"))
    if emulator is not None or finished:
        _integer(emulator, -(2**31), 2**31 - 1)
    if finished:
        _require(emulator == 0 and (code == 0) == (status != "failed"))
        _require((status == "unexpected_success") == (fixture == "fail" and code == 0))
        _integer(raw.get("guest_ram_kib"), memory * 512, memory * 1024)
        if fixture == "archive":
            _archive(raw, code)
    else:
        _require(code is None)
    return {**out, "configured_guest_mib": memory, "fixture": fixture, "qemu_exit_code": emulator}


def summarize(result: dict) -> dict:
    """Validate raw or local dispatch output. Never unwrap a disputed pass."""
    _require(type(result) is dict)
    if "schema" not in result:
        return project(result)
    _require(result["schema"] == "rocket.local.v1")
    out = project(result.get("detail"))
    _require(all(result.get(k) == out[k] for k in ("backend", "os", "arch", "mode")))
    status, code = out["status"], out["exit_code"]
    if status in ("exited", "passed", "failed"):
        _require(result.get("status") == ("passed" if code == 0 else "failed"))
        _require(type(result.get("app_exit_code")) is int and result["app_exit_code"] == code)
    else:
        expected = status if status in ("timed_out", "refused", "unavailable", "cancelled") else "error"
        _require(result.get("status") == expected and result.get("app_exit_code") is None)
    return out


def _unique(items):
    data = dict(items)
    _require(len(data) == len(items))
    return data


def _finite(token):
    value = float(token)
    _require(math.isfinite(value))
    return value


def _bounded_int(token):
    _require(len(token) <= 21)
    return int(token)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid arguments")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    try:
        parser.parse_args(argv)
        payload = sys.stdin.buffer.read(_MAX_BYTES + 1)
        _require(len(payload) <= _MAX_BYTES)
        raw = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique,
                         parse_int=_bounded_int, parse_float=_finite, parse_constant=_finite)
        report = summarize(raw)
    except (OSError, ValueError, RecursionError):
        print('{"error":"invalid_evidence"}')
        return 2
    print(json.dumps(report, allow_nan=False, sort_keys=True))
    return 0  # Valid metadata, not a successful app or test assertion.


if __name__ == "__main__":
    sys.exit(main())
