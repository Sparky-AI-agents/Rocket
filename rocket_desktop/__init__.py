"""Local desktop front end for Rocket's trusted native runner."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import sys
import unicodedata

TARGETS = {"linux": "Linux", "windows": "Windows", "macos": "macOS"}
EXAMPLE_ARGS = json.dumps(["-I", "-S", "-c", "print('Rocket ready!')"], separators=(",", ":"))
LOG_LIMIT = 32_768


def safe_text(value: str) -> str:
    """Show control and direction codes as text, not terminal/format commands."""
    return "".join(
        c if c in "\n\t" or unicodedata.category(c) not in {"Cc", "Cf", "Cs"}
        else ascii(c)[1:-1]
        for c in value
    )


@dataclass(frozen=True)
class Request:
    target: str
    arch: str
    argv: tuple[str, ...]
    seconds: int

    def execute(self) -> dict:
        from rocket_native import run_native

        return run_native(
            self.argv, target_os=self.target, target_arch=self.arch,
            trusted=True, timeout_s=self.seconds, log_bytes=LOG_LIMIT,
        )


def inspect_argv(path: str, raw_args: str) -> tuple[str, ...]:
    """Resolve literal inputs without approving or executing them."""
    if not path or not Path(path).is_absolute():
        raise ValueError("Choose an absolute path to an executable file.")
    if len(raw_args) + len(path) > 16_384:
        raise ValueError("Keep the path and arguments within 16,384 characters.")
    try:
        args = json.loads(raw_args) if raw_args.strip() else []
    except (ValueError, RecursionError):
        raise ValueError('Use a JSON list of strings, such as ["--version"].') from None
    if not isinstance(args, list) or not all(isinstance(x, str) for x in args):
        raise ValueError('Each argument must be a string inside a JSON list.')
    if any(safe_text(term) != term or "\n" in term or "\t" in term for term in [path, *args]):
        raise ValueError("Remove control characters from the path and arguments.")
    return (path, *args)


def prepare(host: dict, target: str, path: str, raw_args: str, timeout: str,
            confirmed: bool) -> Request:
    """Freeze exactly one locally confirmed request. Never infer host fallback."""
    if (not host.get("available") or target not in TARGETS
            or host.get("os") != target or not host.get("arch")):
        raise ValueError("This target is not available on this computer.")
    if (not timeout.isascii() or not timeout.isdigit()
            or len(timeout) > 3 or not 1 <= int(timeout) <= 300):
        raise ValueError("Set a time limit from 1 to 300 seconds.")
    argv = inspect_argv(path, raw_args)
    if confirmed is not True:
        raise ValueError("Confirm that you trust this app and its arguments.")
    return Request(target, host["arch"], argv, int(timeout))


def example() -> tuple[str, str]:
    # A frozen application cannot safely re-invoke itself as a Python interpreter.
    if getattr(sys, "frozen", False) or not sys.executable:
        raise ValueError("The example requires a Python interpreter.")
    return sys.executable, EXAMPLE_ARGS


def summary(result: dict) -> tuple[str, str]:
    status, code = result["status"], result.get("exit_code")
    if status == "exited":
        return ("Exited normally" if code == 0 else "Nonzero exit",
                "This is the process result. Window rendering was not checked.")
    if status == "timed_out":
        return "Time limit reached", "The foreground process was stopped."
    if status == "refused":
        return "Not launched", result["reason"].replace("_", " ").capitalize() + "."
    number = result.get("errno")
    return ("Launch failed" if status == "launch_error" else "Runner error",
            f"System error {number}." if number is not None else "Check the executable and try again.")
