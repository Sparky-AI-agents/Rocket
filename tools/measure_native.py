"""Compare trusted Linux fixture launches in a fresh CLI and a reused controller.

Run with python3 -I -B tools/measure_native.py --runs 20 in a trusted checkout.
No app paths or launch arguments are accepted from the command line.
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Same dual-stream fixture and limit as test_native.Execution.
DUAL = ("import sys\nfor _ in range(32):\n"
        " sys.stdout.buffer.write(b'x'*65536)\n sys.stderr.buffer.write(b'y'*65536)")
CASES = {
    "printf": (["/usr/bin/printf", "%s\\n", "Rocket ready!"], "Rocket ready!\n", "", 14, 0),
    "python": ([sys.executable, "-I", "-S", "-c", "print('rocket-native-ok')"],
               "rocket-native-ok\n", "", 17, 0),
    "dual_4mib": ([sys.executable, "-I", "-S", "-c", DUAL], "x"*257, "y"*257, 2**21, 2**21),
}


def _check(result, case, arch):
    from rocket_report import summarize

    _, out, err, nout, nerr = CASES[case]
    summary = summarize(result)
    record = result["detail"]
    if (summary["backend"] != "native" or summary["status"] != "exited"
            or summary["os"] != "linux" or summary["arch"] != arch
            or summary["exit_code"] != 0 or record.get("isolated") is not False
            or record.get("streams_closed") is not True
            or record.get("stdout") != out or record.get("stderr") != err
            or type(record.get("stdout_bytes")) is not int or record["stdout_bytes"] != nout
            or type(record.get("stderr_bytes")) is not int or record["stderr_bytes"] != nerr
            or record.get("stdout_truncated") is not (nout > 257)
            or record.get("stderr_truncated") is not (nerr > 257)):
        raise ValueError("fixture evidence failed")


def _sample(case, fresh, arch):
    from rocket import run

    argv = CASES[case][0]
    start = time.perf_counter_ns()
    if fresh:
        cli = subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "rocket_preview.py"), "cli", "run",
             "--backend", "native", "--os", "linux", "--arch", arch, "--trusted",
             "--timeout", "10", "--log-bytes", "257", "--", *argv],
            capture_output=True, timeout=15, check=True, stdin=subprocess.DEVNULL,
        )
        elapsed = time.perf_counter_ns() - start
        if cli.stderr:
            raise ValueError("unexpected CLI diagnostics")
        result = json.loads(cli.stdout)
    else:
        result = run(backend="native", target_os="linux", target_arch=arch, argv=argv,
                     trusted=True, timeout_s=10, log_bytes=257)
        elapsed = time.perf_counter_ns() - start
    _check(result, case, arch)
    return round(elapsed / 1e6, 3)


def measure(runs):
    if type(runs) is not int or not 1 <= runs <= 50:
        raise ValueError("expected 1 to 50 runs")
    if sys.platform != "linux":
        raise ValueError("Linux only")
    import resource
    import rocket_native
    from rocket_metrics import summary

    arch = rocket_native.capabilities()["arch"]
    report = {"schema": "rocket.native_timing.v1", "kernel": platform.release(),
              "arch": arch, "python": platform.python_version(), "cases": {}}
    # Before any CLI children: account only for native workers, not nested CLI jobs.
    for mode in ("warm_api", "fresh_cli"):
        for case in CASES:
            first, *timings = [_sample(case, mode == "fresh_cli", arch) for _ in range(runs + 1)]
            report["cases"][f"{mode}/{case}"] = {
                "warmup_ms": first, "runs_ms": timings, "summary_ms": summary(timings),
            }
        if mode == "warm_api":
            report["controller_peak_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            report["largest_waited_native_child_peak_kib"] = resource.getrusage(
                resource.RUSAGE_CHILDREN).ru_maxrss
    # This cumulative maximum includes CLI jobs; it is not total memory.
    report["largest_waited_child_including_cli_peak_kib"] = resource.getrusage(
        resource.RUSAGE_CHILDREN).ru_maxrss
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--runs", type=int, choices=range(1, 51), metavar="1..50", default=20)
    args = sys.argv[1:] if argv is None else argv
    if sum(arg.split("=", 1)[0] == "--runs" for arg in args) > 1:
        parser.error("provide --runs once")
    options = parser.parse_args(args)
    sys.path.insert(0, str(ROOT))
    try:
        print(json.dumps(measure(options.runs), sort_keys=True, allow_nan=False))
    except (ImportError, OSError, ValueError, KeyError, subprocess.SubprocessError):
        print("Incomplete measurement: fixture or runner failed.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
