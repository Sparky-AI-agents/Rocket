"""Build and launch only the reviewed local desktop fixture. No VM or installer."""

from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import plistlib
import re
import secrets
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TARGETS = {"windows": "win32", "macos": "darwin"}
EVENTS = {"windows": ("winforms.shown", "winforms.closed"),
          "macos": ("appkit.visible", "appkit.closing")}
ARCHES = {"windows": {"x86_64"}, "macos": {"x86_64", "arm64"}}
BUNDLE_ID = "dev.rocket.WindowProbe"


class Unavailable(Exception):
    pass


class Failed(Exception):
    pass


def origin(env):
    if not any(k in env for k in ("GITHUB_ACTIONS", "ROCKET_RUNNER_KIND", "CI", "RUNNER_OS")):
        return "local"
    if env.get("GITHUB_ACTIONS") == "true":
        kind = env.get("ROCKET_RUNNER_KIND")
        if kind in ("github-hosted", "self-hosted"):
            return kind
    return "unknown"


def eligible(target, env):
    kind = origin(env)
    if kind == "local":
        return True
    # A marker, not cryptographic identity. Restrict these machines separately.
    return (kind == "self-hosted" and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and env.get("GITHUB_REF") == "refs/heads/main"
            and env.get("GITHUB_REPOSITORY") == "Sparky-AI-agents/Rocket"
            and env.get("RUNNER_OS") == {"windows": "Windows", "macos": "macOS"}[target]
            and re.fullmatch("[0-9a-f]{40}", env.get("GITHUB_SHA", "")) is not None
            and env.get("ROCKET_REVIEWED_SHA") == env.get("GITHUB_SHA"))


def tool(*args):
    allowed = {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "TMPDIR", "LANG", "HOME"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    process = subprocess.run(args, shell=False, env=env, stdin=subprocess.DEVNULL,
                             capture_output=True, timeout=75)
    if process.returncode != 0:
        raise Failed(Path(args[0]).name + "_failed")
    return process.stdout


def build_windows(directory):
    root = os.environ.get("SYSTEMROOT", "")
    if not re.fullmatch(r"[A-Za-z]:\\.+", root):
        raise Unavailable("windows_directory_required")
    framework = Path(root) / "Microsoft.NET" / "Framework64" / "v4.0.30319"
    compiler = framework / "csc.exe"
    if not compiler.is_file():
        raise Unavailable("framework64_compiler_required")
    binary = directory / "RocketWindow.exe"
    tool(str(compiler), "/nologo", "/noconfig", "/target:winexe", "/platform:x64",
         "/reference:System.dll", "/reference:System.Drawing.dll",
         "/reference:System.Windows.Forms.dll", "/out:" + str(binary),
         str(HERE / "WindowProbe.cs"))
    return binary


def build_macos(directory, arch):
    from rocket_macos import inspect_app, Refusal

    try:
        developer = Path(os.fsdecode(tool("/usr/bin/xcode-select", "-p")).strip())
    except Failed as exc:
        raise Unavailable("developer_tools_required") from exc
    if not developer.is_absolute() or not developer.is_dir():
        raise Unavailable("developer_tools_required")
    bundle = directory / "Rocket Window.app"
    binary = bundle / "Contents" / "MacOS" / "RocketWindow"
    binary.parent.mkdir(parents=True)
    info = {"CFBundleName": "Rocket Window", "CFBundleIdentifier": BUNDLE_ID,
            "CFBundleVersion": "1", "CFBundleShortVersionString": "1.0",
            "CFBundleExecutable": binary.name, "CFBundlePackageType": "APPL"}
    (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info))
    tool("/usr/bin/xcrun", "--sdk", "macosx", "swiftc", "-swift-version", "5",
         "-framework", "AppKit", str(HERE / "WindowProbe.swift"), "-o", str(binary))
    tool("/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(bundle))
    tool("/usr/bin/codesign", "--verify", "--strict", str(bundle))
    try:
        metadata = inspect_app(bundle)
    except Refusal as exc:
        raise Failed("bundle_rejected") from exc
    if (metadata["bundle_id"] != BUNDLE_ID or metadata["executable"] != binary.name
            or arch not in metadata["architectures"]):
        raise Failed("bundle_mismatch")
    return binary


def verify(result, target, arch, token):
    if target not in ARCHES or arch not in ARCHES[target]:
        raise Failed("wrong_architecture")
    expected = {"status": "exited", "exit_code": 0, "backend": "native",
                "isolated": False, "os": target, "arch": arch,
                "stdout_truncated": False, "stderr_truncated": False,
                "streams_closed": True}
    for key, value in expected.items():
        if type(result.get(key)) is not type(value) or result[key] != value:
            raise Failed("unexpected_" + key)
    if type(result.get("elapsed_ms")) not in (int, float) or not (0 < result["elapsed_ms"] < 60000):
        raise Failed("unexpected_duration")
    lines = [event + ":" + token for event in EVENTS[target]]
    if result.get("stdout", "").replace("\r\n", "\n") != "\n".join(lines) + "\n":
        raise Failed("missing_or_invalid_window_events")
    return {"status": "passed", "events": list(EVENTS[target]), "exit_code": 0,
            "evidence": "native_window_lifecycle", "nonce_matched": True,
            "elapsed_ms": result["elapsed_ms"]}


def run(args):
    record = {"runner": origin(os.environ), "backend": "native", "isolated": False,
              "vm_verified": False, "window_verified": False}
    if len(args) != 2 or args[0] not in TARGETS or args[1] != "--trusted-fixture":
        return 3, {**record, "status": "refused", "reason": "fixed_fixture_opt_in_required"}
    target = args[0]
    record["target"] = target
    if not eligible(target, os.environ):
        return 3, {**record, "status": "refused", "reason": "runner_or_revision_not_approved"}
    if record["runner"] == "self-hosted":
        record["revision"] = os.environ["GITHUB_SHA"]
    if sys.platform != TARGETS[target]:
        return 2, {**record, "status": "unavailable", "reason": "matching_host_required"}
    from rocket_native import capabilities, run_native

    host = capabilities()
    arch = host["arch"]
    record.update(os=host["os"], arch=arch, version=platform.version()
                  if target == "windows" else platform.mac_ver()[0])
    if not host["available"] or host["os"] != target or arch not in ARCHES[target]:
        return 2, {**record, "status": "unavailable", "reason": "unsupported_host"}
    try:
        with tempfile.TemporaryDirectory(prefix="rocket-window-") as work:
            directory = Path(work).resolve()
            binary = (build_windows(directory) if target == "windows"
                      else build_macos(directory, arch))
            token = secrets.token_hex(16)
            result = run_native([str(binary), token], trusted=True, target_os=target,
                                target_arch=arch, timeout_s=12, log_bytes=4096)
            record["process_status"] = result["status"]
            record["exit_code"] = result.get("exit_code")
            proof = verify(result, target, arch, token)
        return 0, {**record, **proof, "window_verified": True}
    except Unavailable as exc:
        return 2, {**record, "status": "unavailable", "reason": str(exc)}
    except Failed as exc:
        return 1, {**record, "status": "failed", "reason": str(exc)}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, {**record, "status": "failed", "reason": type(exc).__name__}


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    code, report = run(sys.argv[1:])
    print(json.dumps(report, sort_keys=True))
    sys.exit(code)
