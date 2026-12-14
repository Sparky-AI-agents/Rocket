"""CLI for the fixed Linux VM smoke test."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import FIXTURES, RAM_MIB, run_smoke
from .preparation import IntegrityError, prepare


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default error output may contain private paths or arguments.
        raise ValueError("invalid_arguments")


def _prepare_reason(exc):
    # Subprocess exceptions may include complete argv and temporary paths.
    if isinstance(exc, IntegrityError):
        return "component_verification_failed"
    if isinstance(exc, FileExistsError):
        return "tools_already_exist"
    if isinstance(exc, PermissionError):
        return "permission_denied"
    if isinstance(exc, OSError):
        return "host_io_error"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "tool_timeout"
    if isinstance(exc, subprocess.SubprocessError):
        return "tool_failed"
    return "invalid_configuration"


def main():
    parser = _Parser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare", allow_abbrev=False,
                               help="stage verified Debian components without root")
    prep.add_argument("--tools", type=Path, required=True)
    choice = prep.add_mutually_exclusive_group(required=True)
    choice.add_argument("--packages", type=Path, help="directory of downloaded .deb files")
    choice.add_argument("--download", action="store_true", help="fetch pinned Debian packages")
    smoke = commands.add_parser("smoke", allow_abbrev=False,
                                help="offline disposable Linux guest")
    smoke.add_argument("--tools", type=Path, required=True)
    smoke.add_argument("--ram-mib", type=int, choices=RAM_MIB, default=2048)
    smoke.add_argument("--fixture", choices=FIXTURES, default="pass")
    smoke.add_argument("--timeout", type=int, default=30, help="QEMU deadline in seconds, 1-120")
    options = [arg.split("=", 1)[0] for arg in sys.argv[1:] if arg.startswith("--")]
    try:
        if len(options) != len(set(options)):
            raise ValueError("duplicate_option")
        args = parser.parse_args()
    except ValueError:
        print(json.dumps({"status": "refused", "reason": "invalid_arguments"}))
        return 2
    if args.command == "prepare":
        try:
            prepare(args.tools, args.packages)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            print(json.dumps({"status": "preparation_failed", "reason": _prepare_reason(exc)}))
            return 2
        print(json.dumps({"status": "prepared"}))
        return 0
    result = run_smoke(args.tools, fixture=args.fixture, ram_mib=args.ram_mib,
                       timeout_s=args.timeout)
    print(json.dumps(result, sort_keys=True))
    return {"passed": 0, "failed": 1, "timed_out": 124}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
