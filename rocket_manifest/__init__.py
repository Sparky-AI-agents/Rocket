"""Rocket v1: inert job metadata, never a launcher or a trust decision."""

from __future__ import annotations

import json
import os
import re
import stat
import unicodedata
from dataclasses import dataclass, field

MAX_BYTES = 65_536
_MAX_CHARS = 16_384
_COMMON = frozenset({"version", "os", "arch", "backend", "timeout_s", "log_bytes"})
_TARGETS = {
    "linux": ("x86_64", "arm64", "x86", "armv7"),
    "windows": ("x86_64", "arm64", "x86"),
    "macos": ("x86_64", "arm64"),
}


class ManifestError(ValueError):
    """A local input error. Never includes user-supplied keys, paths or values."""

    def __init__(self, code: str, field_name: str | None = None):
        self.code, self.field_name = code, field_name
        super().__init__(f"{code}: {field_name}" if field_name else code)


@dataclass(frozen=True, slots=True)
class NativeJob:
    os: str
    arch: str
    timeout_s: int
    log_bytes: int
    argv: tuple[str, ...] = field(repr=False)
    version: int = field(default=1, init=False)
    backend: str = field(default="native", init=False)


@dataclass(frozen=True, slots=True)
class LinuxSmokeJob:
    timeout_s: int
    fixture: str
    ram_mib: int
    version: int = field(default=1, init=False)
    backend: str = field(default="qemu-tcg", init=False)
    os: str = field(default="linux", init=False)
    arch: str = field(default="x86_64", init=False)
    log_bytes: int = field(default=32_768, init=False)


Job = NativeJob | LinuxSmokeJob


def _object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ManifestError("duplicate_key")
        if key == "trusted":
            raise ManifestError("trust_not_allowed")
        result[key] = value
    return result


def _reject_number(token: str):
    raise ManifestError("invalid_number")


def _uint(token: str) -> int:
    if not token.isdecimal() or len(token) > 7:
        raise ManifestError("invalid_number")
    return int(token)


def _uint_field(data: dict, key: str, low: int, high: int) -> int:
    n = data[key]
    if type(n) is not int or not low <= n <= high:
        raise ManifestError("invalid_value", key)
    return n


def _executable(program: str, target: str) -> bool:
    # Lexical checks for the *target*. Never resolve or open the app on this host.
    if target == "windows":
        if not re.fullmatch(r"[A-Za-z]:[\\/][^:*?\"<>|]+", program):
            return False
        parts = re.split(r"[\\/]", program[3:])
        if not parts[-1].lower().endswith(".exe") or len(parts[-1]) <= 4:
            return False
        if any(p.endswith((" ", ".")) for p in parts):
            return False
    else:
        if not program.startswith("/") or program.lower().endswith((".bat", ".cmd", ".exe")):
            return False
        parts = program[1:].split("/")
    return not any(p in ("", ".", "..") for p in parts)


def _arguments(argv, target: str) -> tuple[str, ...]:
    if not isinstance(argv, list) or not 1 <= len(argv) <= 128:
        raise ManifestError("invalid_argv", "argv")
    total = 0
    for arg in argv:
        if not isinstance(arg, str):
            raise ManifestError("invalid_argv", "argv")
        total += len(arg)
        if total > _MAX_CHARS or any(
            unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in arg
        ):
            raise ManifestError("invalid_argv", "argv")
    if not _executable(argv[0], target):
        raise ManifestError("invalid_executable", "argv")
    return tuple(argv)


def parse_manifest(raw: bytes | str) -> Job:
    """Validate UTF-8 JSON. This never selects a runner or executes a job."""
    if not isinstance(raw, (bytes, str)):
        raise ManifestError("invalid_input")
    if len(raw) > MAX_BYTES:
        raise ManifestError("too_large")
    try:
        if isinstance(raw, bytes):
            text = raw.decode("utf-8")
        else:
            if len(raw.encode("utf-8")) > MAX_BYTES:
                raise ManifestError("too_large")
            text = raw
        data = json.loads(text, object_pairs_hook=_object, parse_int=_uint,
                          parse_float=_reject_number, parse_constant=_reject_number)
    except UnicodeError:
        raise ManifestError("invalid_utf8") from None
    except (json.JSONDecodeError, RecursionError):
        raise ManifestError("invalid_json") from None
    if not isinstance(data, dict):
        raise ManifestError("expected_object")
    if type(data.get("version")) is not int or data["version"] != 1:
        raise ManifestError("unsupported_version", "version")
    backend = data.get("backend")
    if backend not in ("native", "qemu-tcg"):
        raise ManifestError("unsupported_backend", "backend")
    native = backend == "native"
    keys = _COMMON | ({"argv"} if native else {"fixture", "ram_mib"})
    if data.keys() - keys:
        raise ManifestError("unknown_field")
    if missing := keys - data.keys():
        raise ManifestError("missing_field", min(missing))
    target, arch = data["os"], data["arch"]
    if not isinstance(target, str) or target not in _TARGETS:
        raise ManifestError("unsupported_os", "os")
    if arch not in _TARGETS[target]:
        raise ManifestError("unsupported_arch", "arch")
    if native:
        return NativeJob(target, arch, _uint_field(data, "timeout_s", 1, 120),
                         _uint_field(data, "log_bytes", 0, 1_048_576),
                         _arguments(data["argv"], target))
    if (target, arch) != ("linux", "x86_64"):
        raise ManifestError("unsupported_guest")
    if data["fixture"] not in ("pass", "fail"):
        raise ManifestError("invalid_value", "fixture")
    if data["ram_mib"] not in (256, 512, 1024, 2048):
        raise ManifestError("invalid_value", "ram_mib")
    _uint_field(data, "log_bytes", 32_768, 32_768)
    return LinuxSmokeJob(_uint_field(data, "timeout_s", 1, 120),
                         data["fixture"], data["ram_mib"])


def load_manifest(path: str | os.PathLike[str]) -> Job:
    """Read a local operator-selected regular file with a fixed read cap."""
    try:
        name = os.fspath(path)
    except TypeError:
        raise ManifestError("invalid_file") from None
    if (not isinstance(name, str) or not name or "\x00" in name
            or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", name)
            or name.startswith(("//", "\\\\"))):
        raise ManifestError("invalid_file")
    flags = os.O_RDONLY
    for option in ("O_BINARY", "O_NONBLOCK", "O_NOFOLLOW", "O_NOCTTY"):
        flags |= getattr(os, option, 0)
    try:
        if not stat.S_ISREG(os.lstat(name).st_mode):
            raise ManifestError("invalid_file")
        with os.fdopen(os.open(name, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ManifestError("invalid_file")
            if info.st_size > MAX_BYTES:
                raise ManifestError("too_large")
            raw = stream.read(MAX_BYTES + 1)
    except (OSError, UnicodeError):
        raise ManifestError("unreadable_file") from None
    return parse_manifest(raw)
