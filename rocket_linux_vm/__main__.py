"""CLI for the fixed Linux VM smoke test."""
import argparse
import json
import subprocess
from pathlib import Path

from . import FIXTURES, RAM_MIB, run_smoke
from .preparation import prepare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare", help="stage verified Debian components without root")
    prep.add_argument("--tools", type=Path, required=True)
    choice = prep.add_mutually_exclusive_group(required=True)
    choice.add_argument("--packages", type=Path, help="directory of downloaded .deb files")
    choice.add_argument("--download", action="store_true", help="fetch pinned Debian packages")
    smoke = commands.add_parser("smoke", help="offline disposable Linux guest")
    smoke.add_argument("--tools", type=Path, required=True)
    smoke.add_argument("--ram-mib", type=int, choices=RAM_MIB, default=2048)
    smoke.add_argument("--fixture", choices=FIXTURES, default="pass")
    smoke.add_argument("--timeout", type=int, default=30, help="QEMU deadline in seconds, 1-120")
    args = parser.parse_args()
    if args.command == "prepare":
        try:
            prepare(args.tools, args.packages)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            print(json.dumps({"status": "preparation_failed", "reason": str(exc)}))
            return 2
        print(json.dumps({"status": "prepared"}))
        return 0
    result = run_smoke(args.tools, fixture=args.fixture, ram_mib=args.ram_mib,
                       timeout_s=args.timeout)
    print(json.dumps(result, sort_keys=True))
    return {"passed": 0, "failed": 1, "timed_out": 124}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
