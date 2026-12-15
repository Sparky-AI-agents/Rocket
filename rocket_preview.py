"""Linux preview launcher. No install, network request or automatic backend selection."""

from pathlib import Path
import runpy
import sys


def main() -> int:
    args = sys.argv[1:]
    if args in (["--help"], ["-h"]):
        print("Usage: python3 -I -B rocket_preview.py [desktop | advanced | cli <command> ...]")
        return 0
    if args == ["--version"]:
        print("Rocket Linux source preview 3")
        return 0
    if sys.platform != "linux" or sys.version_info < (3, 10):
        print("Rocket preview requires Linux with Python 3.10 or newer.", file=sys.stderr)
        return 2
    if args and args[0] == "cli" and len(args) > 1:
        package, rest = "rocket", args[1:]
    elif not args or args == ["desktop"]:
        package, rest = "rocket_desktop", []
    elif args == ["advanced"]:
        package, rest = "rocket_desktop", ["--advanced"]
    else:
        print("Use desktop, advanced, or cli with a command. See --help.", file=sys.stderr)
        return 2
    root = Path(__file__).resolve().parent
    if not (root / package / "__main__.py").is_file():
        print("Rocket is incomplete. Extract the entire preview first.", file=sys.stderr)
        return 2
    # -I removes the script directory too. Load our trusted tree explicitly,
    # not the caller's working directory. Leave relative CLI paths unchanged.
    sys.path.insert(0, str(root))
    sys.argv = [package, *rest]
    runpy.run_module(package, run_name="__main__", alter_sys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
