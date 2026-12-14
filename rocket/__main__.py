"""Inspect local backends or run one trusted native program or fixed Linux VM fixture."""

from __future__ import annotations

import argparse
import json
import sys

from . import ARCHES, NATIVE, SCHEMA, TARGETS, VM, exit_code, inventory, run


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Do not echo unparsed arguments or user paths in diagnostics.
        raise ValueError("invalid_arguments")


def _parse(args):
    parser = Parser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("list", allow_abbrev=False, help="preflight, without launching")
    inspect.add_argument("--tools", help="directory of staged Linux VM tools; no downloads")
    commands.add_parser("compatibility", allow_abbrev=False, help="check local Windows and macOS compatibility prerequisites")
    task = commands.add_parser(
        "run", allow_abbrev=False, help="native: append -- /absolute/program [args]; VM: --fixture pass|fail",
        epilog="Native runs on this host, NOT in a sandbox. Use -- before the trusted application path.",
    )
    task.add_argument("--backend", choices=(NATIVE, VM), required=True)
    task.add_argument("--os", dest="target_os", choices=TARGETS, required=True)
    task.add_argument("--arch", dest="target_arch", choices=ARCHES, required=True)
    task.add_argument("--timeout", dest="timeout_s", type=int, default=30, help="1–120 seconds")
    task.add_argument("--trusted", action="store_true", help="trust the native program and arguments")
    task.add_argument("--log-bytes", type=int, help="native per-stream limit")
    task.add_argument("--tools", help="directory of staged Linux VM tools; no downloads")
    task.add_argument("--fixture", choices=("pass", "fail"), help="mandatory for a VM")
    task.add_argument("--ram-mib", type=int, choices=(256, 512, 1024, 2048), help="VM only")
    separator = args.index("--") if "--" in args else len(args)
    before = args[:separator]
    names = [s.split("=", 1)[0] for s in before if s.startswith("--")]
    if len(names) != len(set(names)):
        raise ValueError("duplicate_option")
    options = vars(parser.parse_args(before))
    app = args[separator + 1:] if separator < len(args) else None
    command = options.pop("command")
    if command == "compatibility":
        if app is not None:
            raise ValueError("unexpected_program")
        from .compatibility import readiness
        return readiness()
    if command == "list":
        if app is not None:
            raise ValueError("unexpected_program")
        return inventory(**options)
    return run(argv=app, **options)


def main(argv=None):
    try:
        result = _parse(list(sys.argv[1:] if argv is None else argv))
    except ValueError:
        result = {"schema": SCHEMA, "status": "refused", "reason": "invalid_arguments",
                  "hint": "python -m rocket run --help"}
    print(json.dumps(result, allow_nan=False, sort_keys=True))
    return exit_code(result)


if __name__ == "__main__":
    sys.exit(main())
