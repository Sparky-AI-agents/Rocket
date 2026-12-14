"""List compatibility prerequisites. No command execution or app-file inspection."""

from __future__ import annotations

from importlib import import_module


def _probe(module_name: str, backend: str, target_os: str, mode: str) -> dict:
    result = {"backend": backend, "target_os": target_os, "mode": mode,
              "status": "unavailable", "reason": "backend_not_bundled",
              "missing": [], "launch_verified": False, "window_verified": False,
              "isolation_verified": False}
    try:
        module = import_module(module_name)
    except ImportError:
        return result
    try:
        raw = module.capabilities()
    except (OSError, ValueError, TypeError, AttributeError):
        return {**result, "reason": "probe_failed"}
    if not isinstance(raw, dict) or raw.get("status") not in ("candidate", "unavailable"):
        return {**result, "reason": "probe_failed"}
    # Discovery never implies eligibility to launch. Accept only fixed, public
    # diagnostic labels and the tool names we actually look for.
    known = {"missing_tools", "linux_x86_64_required", "linux_host_required",
             "unsupported_host_arch", "translation_not_verified", "darling_not_found",
             "darling_not_regular_executable", "darling_inaccessible"}
    missing = raw.get("missing")
    allowed = {"wine64", "bwrap", "Xvfb", "xvfb-run", "xauth", "xkbcomp", "python3"}
    if not isinstance(missing, list):
        missing = []
    return {**result, "status": raw["status"],
            "reason": next((label for label in known if label == raw.get("reason")), "not_verified"),
            "missing": sorted({name for name in missing if isinstance(name, str) and name in allowed})}


def readiness() -> dict:
    return {
        "schema": "rocket.local.v1", "status": "listed", "kind": "compatibility_preflight",
        "inspection_only": True,
        "backends": [
            _probe("rocket_wine", "wine-xvfb", "windows", "experimental_test_path"),
            _probe("rocket_darling", "darling", "macos", "metadata_only"),
        ],
    }


def status_line(backend: dict) -> str:
    state, missing = backend["status"], backend["missing"]
    if state == "candidate":
        return "Tools detected. App launches have not been verified."
    if missing:
        return "Missing local tools: " + ", ".join(missing) + "."
    return {
        "backend_not_bundled": "This preview does not include the compatibility probe.",
        "darling_not_found": "Darling is not installed in the supported locations.",
        "darling_not_regular_executable": "Darling is not a regular executable.",
        "darling_inaccessible": "The Darling launcher is not readable on this host.",
        "linux_host_required": "This probe requires a Linux host.",
        "linux_x86_64_required": "This probe requires x86-64 Linux.",
        "unsupported_host_arch": "This host architecture is not supported by the probe.",
        "probe_failed": "The local check could not complete.",
    }.get(backend["reason"], "Local prerequisites have not been verified.")
