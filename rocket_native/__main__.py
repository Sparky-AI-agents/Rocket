"""JSON front end for Rocket's explicitly trusted local runner."""

from __future__ import annotations

import argparse
import json
import math
import signal
import statistics
import sys
import threading

from . import capabilities, run_native


def _run_command(args) -> tuple[dict, int]:
    interrupted = None

    def request_stop(signum, _frame):
        # Do not take locks, raise, or touch Popen inside a signal handler.
        nonlocal interrupted
        if interrupted is None:
            interrupted = signum

    saved = {}
    try:
        if threading.current_thread() is threading.main_thread():
            signals = [signal.SIGINT, signal.SIGTERM]
            if hasattr(signal, "SIGHUP"):
                signals.append(signal.SIGHUP)
            for sig in signals:
                saved[sig] = signal.signal(sig, request_stop)
        app = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
        result = run_native(
            app, target_os=args.os, target_arch=args.arch, trusted=args.trusted,
            timeout_s=args.timeout, log_bytes=args.log_bytes,
            cancel_requested=lambda: interrupted is not None,
        )
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)
    if result["status"] == "cancelled":
        return result, 128 + (interrupted or signal.SIGINT)
    if result["status"] == "exited" and result["exit_code"] == 0:
        return result, 0
    return result, {"timed_out": 124, "refused": 2}.get(result["status"], 1)


def benchmark(count: int) -> dict:
    """Use a fixed tiny smoke program. This does not measure a virtual machine."""
    if sys.platform != "linux":
        return {"status": "refused", "reason": "linux_benchmark_only"}
    if not 1 <= count <= 100:
        return {"status": "refused", "reason": "invalid_count"}
    import resource

    timings = []
    for _ in range(count):
        report = run_native(
            [sys.executable, "-I", "-S", "-c", "print('rocket-native-ok')"],
            target_os="linux", trusted=True, timeout_s=5, log_bytes=64,
        )
        if (report["status"] != "exited" or report["exit_code"] != 0
                or report["stdout"].strip() != "rocket-native-ok"):
            return {"status": "benchmark_failed", "report": report}
        timings.append(report["elapsed_ms"])
    return {
        **capabilities(), "status": "benchmarked", "runs": count,
        "fixture": "Python -I -S, one print, sequential; no VM or desktop",
        "median_ms": round(statistics.median(timings), 3),
        "p95_ms": sorted(timings)[math.ceil(0.95 * count) - 1],
        "runner_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "largest_child_peak_rss_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Run trusted foreground apps on this host, without isolation.",
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("capabilities")
    bench = commands.add_parser("bench", allow_abbrev=False)
    bench.add_argument("--runs", type=int, default=10)
    run = commands.add_parser("run", allow_abbrev=False)
    run.add_argument("--trusted", action="store_true",
                     help="I trust this app and its inputs to run as my user.")
    run.add_argument("--os", choices=("linux", "macos", "windows"), required=True)
    run.add_argument("--arch")
    run.add_argument("--timeout", type=float, default=30)
    run.add_argument("--log-bytes", type=int, default=65_536)
    run.add_argument("argv", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    if args.command == "capabilities":
        result = capabilities()
        code = 0 if result["available"] else 2
    elif args.command == "bench":
        result = benchmark(args.runs)
        code = 0 if result["status"] == "benchmarked" else 2
    else:
        result, code = _run_command(args)
    print(json.dumps(result, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
