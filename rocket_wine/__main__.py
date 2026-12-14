"""Inspect prerequisites or test a trusted, pinned Win64 GUI build in a new Wine prefix."""

import argparse
import json
import sys

from . import capabilities, run_wine


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid_arguments")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    jobs = parser.add_subparsers(dest="job", required=True)
    jobs.add_parser("doctor", help="inspect tools without launching Wine")
    run = jobs.add_parser("run", allow_abbrev=False, help="trusted foreground Win64 test")
    run.add_argument("--app", required=True, help="absolute local .exe path")
    run.add_argument("--sha256", required=True, help="SHA-256 from your trusted build")
    run.add_argument("--trust-local-build", action="store_true",
                     help="I built and trust this app. Not for untrusted code.")
    run.add_argument("--expect-window-probe", action="store_true",
                     help="require WindowProbe.c lifecycle receipt, not just a zero exit")
    run.add_argument("--repeats", type=int, default=1, help="1–10 runs in this one private prefix")
    run.add_argument("--timeout", dest="timeout_s", type=int, default=60,
                     help="1–120 seconds across all repeats and setup")
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        names = [arg.split("=", 1)[0] for arg in args if arg.startswith("--")]
        if len(names) != len(set(names)):
            raise ValueError("duplicate_option")
        options = vars(parser.parse_args(args))
        result = capabilities() if options.pop("job") == "doctor" else run_wine(**options)
    except ValueError:
        result = {"status": "refused", "reason": "invalid_arguments"}
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return {"candidate": 0, "exited": 0, "passed": 0, "failed": 1,
            "launch_error": 1, "timed_out": 124}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
