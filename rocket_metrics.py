"""Offline Linux measurements of Rocket's two fixed fixtures, not arbitrary apps."""
from __future__ import annotations

import argparse
import json
import math
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SIZES = (256, 512, 1024, 2048)


class MeasurementError(Exception):
    """Fixed reason code only; do not leak app output or host paths."""


def summary(samples):
    """Median (average of the central pair), nearest-rank p95 and range."""
    if not samples or any(type(x) not in (float, int) or not math.isfinite(x) or x < 0
                          for x in samples):
        raise MeasurementError("invalid_measurement")
    values = sorted(samples)
    return {"count": len(values), "min": values[0], "max": values[-1],
            "p50": round(statistics.median(values), 3),
            "p95": values[(95 * len(values) + 99) // 100 - 1]}


def _local(path):
    if not path or len(path) > 1024 or "\0" in path:
        raise MeasurementError("invalid_directory")
    root = Path(path)
    if root.is_symlink() or not root.is_dir():
        raise MeasurementError("directory_unavailable")
    return root.resolve(strict=True)


def _zero(code):
    return type(code) is int and code == 0


def _native():
    from rocket_native import run_native

    value = run_native(
        [sys.executable, "-I", "-S", "-c", "print('rocket-native-ok')"],
        target_os="linux", trusted=True, timeout_s=5, log_bytes=64,
    )
    if (value.get("backend") != "native" or value.get("os") != "linux"
            or value.get("isolated") is not False or value.get("status") != "exited"
            or not _zero(value.get("exit_code")) or value.get("streams_closed") is not True
            or type(value.get("elapsed_ms")) not in (float, int)
            or not 0 <= value["elapsed_ms"] < math.inf
            or value.get("stdout") != "rocket-native-ok\n" or value.get("stderr") != ""
            or value.get("stdout_truncated") is not False
            or value.get("stderr_truncated") is not False):
        raise MeasurementError("native_fixture_failed")
    return {"native_launch_to_exit_ms": value.get("elapsed_ms")}


def _guest(tools, size):
    from rocket_linux_vm import run_smoke

    started = time.perf_counter_ns()
    row = run_smoke(tools, fixture="pass", ram_mib=size, timeout_s=30)
    elapsed = (time.perf_counter_ns() - started) / 1e6
    if row.get("status") == "unavailable":
        raise MeasurementError("vm_unavailable")
    kib = row.get("guest_ram_kib")
    peak = row.get("qemu_sampled_peak_rss_kib")
    duration = row.get("boot_to_exit_ms")
    if (row.get("backend") != "qemu-tcg" or row.get("status") != "passed"
            or row.get("os") != "linux" or row.get("arch") != "x86_64"
            or row.get("fixture") != "pass" or type(row.get("configured_guest_mib")) is not int
            or row.get("configured_guest_mib") != size or row.get("vcpu") != 1
            or not _zero(row.get("guest_exit_code")) or not _zero(row.get("qemu_exit_code"))
            or type(kib) is not int or not size * 512 <= kib <= size * 1024
            or type(duration) not in (float, int) or not 0 < duration <= elapsed + 1):
        raise MeasurementError("vm_fixture_failed")
    if peak is not None and (type(peak) is not int or peak <= 0):
        raise MeasurementError("invalid_qemu_rss")
    return {"guest_reported_ram_kib": kib, "qemu_sampled_peak_rss_kib": peak,
            "qemu_launch_to_exit_ms": duration, "fixture_call_ms": round(elapsed, 3)}


def _measure(sample, n):
    # Do not silently drop a failed warm-up or a failed measured run.
    warmup = sample()
    observations = [sample() for _ in range(n)]
    results = {}
    for key in warmup:
        raw = [row[key] for row in observations]
        if key == "qemu_sampled_peak_rss_kib" and None in raw:
            # Missing samples must not be reported as zero or cherry-picked.
            results[key] = None
        else:
            results[key] = summary(raw)
    return {"warmup_excluded": warmup, "runs": observations, "summary": results}


def _sizes(text):
    items = text.split(",")
    if (not 1 <= len(items) <= 4 or len(set(items)) != len(items)
            or any(x not in {str(n) for n in SIZES} for x in items)):
        raise argparse.ArgumentTypeError("choose unique sizes from 256,512,1024,2048")
    return tuple(map(int, items))


def _parse(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(required=True, dest="kind")
    native = actions.add_parser("native", allow_abbrev=False)
    native.add_argument("--runs", type=int, default=10, choices=range(1, 51), metavar="1..50")
    vm = actions.add_parser("vm", allow_abbrev=False)
    vm.add_argument("--tools", required=True)
    vm.add_argument("--runs", type=int, default=3, choices=range(1, 11), metavar="1..10")
    vm.add_argument("--sizes", type=_sizes, default=(256, 2048), metavar="MIB,MIB,...")
    prep = actions.add_parser("prepare-offline", allow_abbrev=False)
    prep.add_argument("--packages", required=True)
    tokens = sys.argv[1:] if argv is None else argv
    for option in ("--runs", "--sizes", "--tools", "--packages"):
        if sum(token.partition("=")[0] == option for token in tokens) > 1:
            parser.error(f"{option} specified more than once")
    args = parser.parse_args(tokens)
    if args.kind == "vm" and (args.runs + 1) * len(args.sizes) > 20:
        parser.error("at most 20 guest boots including one warm-up per size")
    return args


def measure(args):
    if sys.platform != "linux":
        raise MeasurementError("linux_required")
    import resource

    details = {"mode": args.kind, "host_arch": platform.machine(),
               "host_python": platform.python_version(), "host_kernel": platform.release()}
    if args.kind == "native":
        details["fixture"] = "one Python print, native"
        details["native"] = _measure(_native, args.runs)
        details["max_reaped_child_rss_kib"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    elif args.kind == "vm":
        tools = _local(args.tools)
        details["fixture"] = "QEMU TCG, 1 vCPU, fixed 8 MiB check"
        details["guests"] = [
            {"configured_guest_mib": size, **_measure(lambda: _guest(tools, size), args.runs)}
            for size in args.sizes
        ]
    else:
        from rocket_linux_vm.preparation import prepare

        packages = _local(args.packages)
        # Explicit local directory, never the backend's packages=None download mode.
        with tempfile.TemporaryDirectory() as temp:
            started = time.perf_counter_ns()
            prepare(Path(temp) / "tools", packages)
            details["offline_prepare_ms"] = round((time.perf_counter_ns() - started) / 1e6, 3)
    details["controller_high_water_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return details


def main(argv=None):
    args = _parse(argv)
    try:
        record = {"status": "measured", **measure(args)}
    except MeasurementError as error:
        record = {"status": "incomplete", "reason": str(error)}
    except ImportError:
        record = {"status": "incomplete", "reason": "backend_missing"}
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        record = {"status": "incomplete", "reason": "measurement_unavailable"}
    print(json.dumps({"schema": "rocket.metrics.v1", **record}, sort_keys=True, allow_nan=False))
    return 0 if record["status"] == "measured" else 2


if __name__ == "__main__":
    sys.exit(main())
