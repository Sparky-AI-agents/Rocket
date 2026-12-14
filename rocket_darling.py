"""Report Darling discovery and optional trusted Mac bundle metadata. Never launch."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import struct
import sys

from rocket_macos import Refusal, inspect_app
from rocket_native import capabilities as native_host


_SYSTEM_DIRS = (Path("/usr/bin"), Path("/usr/local/bin"))
_BASE = {
    "backend": "darling", "mode": "compatibility_preflight", "target_os": "macos",
    "compatibility_layer": True, "launch_allowed": False, "launched": False,
    "signature_verified": False, "isolation_verified": False,
    "cli_verified": False, "window_verified": False, "vm_verified": False,
}


def _runtime_hint(directories):
    """Check names only. Do not use PATH, start a prefix or invoke --version."""
    hint = "not_found"
    for folder in directories:
        path = folder / "darling"
        try:
            mode = path.lstat().st_mode
            if stat.S_ISREG(mode) and os.access(path, os.X_OK):
                return "candidate"
            hint = "not_regular_executable"
        except FileNotFoundError:
            continue
        except OSError:
            hint = "inaccessible"
    return hint


def capabilities(*, app=None, trust_local_build=False, runtime_dir=None) -> dict:
    """A matching header or launcher name never authorizes translation."""
    if type(trust_local_build) is not bool or trust_local_build != (app is not None):
        return {**_BASE, "status": "refused", "reason": "app_and_consent_required_together"}
    host = native_host()
    result = {**_BASE, "host_os": host["os"], "arch": host["arch"],
              "status": "unavailable", "runtime_hint": "not_checked",
              "app_architectures": None, "matching_slice": None}
    if host["os"] != "linux":
        return {**result, "reason": "linux_host_required"}
    if host["arch"] not in ("x86_64", "arm64"):
        return {**result, "reason": "unsupported_host_arch"}
    try:
        directories = _SYSTEM_DIRS
        if runtime_dir is not None:
            directory = Path(runtime_dir)
            if not directory.is_absolute() or ".." in directory.parts:
                raise Refusal("absolute_runtime_directory_required")
            directories = (directory,)
        if app is not None:
            # Use the same no-link walk and bounded reader as the Mac inspector.
            # Return only architecture labels, never paths, bundle IDs or names.
            info = inspect_app(Path(app))
            result["app_architectures"] = info["architectures"]
            result["matching_slice"] = host["arch"] in info["architectures"]
        result["runtime_hint"] = _runtime_hint(directories)
    except Refusal as exc:
        return {**result, "status": "refused", "reason": str(exc)}
    except (OSError, TypeError, ValueError, RuntimeError, struct.error):
        return {**result, "status": "refused", "reason": "inspection_failed"}
    if result["matching_slice"] is False:
        return {**result, "reason": "matching_slice_required"}
    if result["runtime_hint"] != "candidate":
        return {**result, "reason": "darling_" + result["runtime_hint"]}
    if app is not None:
        # Linux header inspection cannot stand in for approved signature evidence.
        return {**result, "status": "refused", "reason": "app_signature_not_verified"}
    return {**result, "status": "candidate", "reason": "translation_not_verified"}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Do not repeat supplied arguments, which can contain private paths.
        raise ValueError("invalid_arguments")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=["doctor"])
    parser.add_argument("--runtime-dir", help="only check this absolute directory for darling")
    parser.add_argument("--app", help="absolute path to your own static .app build")
    parser.add_argument("--trust-local-build", action="store_true",
                        help="I built this app and request metadata inspection only")
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        flags = [arg.partition("=")[0] for arg in args if arg.startswith("--")]
        if len(flags) != len(set(flags)):
            raise ValueError("duplicate_option")
        options = parser.parse_args(args)
        result = capabilities(app=options.app, trust_local_build=options.trust_local_build,
                              runtime_dir=options.runtime_dir)
    except ValueError:
        result = {**_BASE, "status": "refused", "reason": "invalid_arguments"}
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result["status"] == "candidate" else 2


if __name__ == "__main__":
    raise SystemExit(main())
