"""Identify a local app build without installing, uploading or running it."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import struct

HEADER_BYTES = 4096
# An opaque package always wins over a possible executable stub.
_PACKAGES = (
    ".msi", ".msp", ".msix", ".msixbundle", ".appx", ".appxbundle", ".cab",
    ".appinstaller", ".msu", ".dmg", ".pkg", ".mpkg", ".xip", ".deb", ".rpm",
    ".appimage", ".run", ".flatpak", ".squashfs", ".vhd", ".vhdx",
    ".flatpakref", ".snap", ".apk", ".ipa", ".jar", ".iso", ".zip", ".rar",
    ".7z", ".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz", ".zst",
)
_ELF_ARCH = {(1, 3): "x86", (2, 62): "x86_64", (2, 183): "arm64"}
_PE_ARCH = {(0x10B, 0x14C): "x86", (0x20B, 0x8664): "x86_64", (0x20B, 0xAA64): "arm64"}


def _result(status, kind, reason, arch=None):
    return {"status": status, "kind": kind, "reason": reason, "arch": arch, "launched": False}


def _unknown():
    return _result("unknown", "unknown", "inconclusive_header")


def _elf(data: bytes) -> dict:
    # Only current little-endian ELF32/ELF64. The ABI may be unspecified.
    if len(data) < 16 or data[4] not in (1, 2) or data[5:7] != b"\x01\x01":
        return _unknown()
    if data[7] not in (0, 3):
        return _result("unsupported", "elf", "other_abi")
    wide = data[4] == 2
    header = struct.Struct("<HHIQQQIHHH" if wide else "<HHIIIIIHHH")
    minimum = 64 if wide else 52
    if len(data) < minimum:
        return _unknown()
    kind, cpu, version, entry, table, _, _, size, stride, count = header.unpack_from(data, 16)
    if version != 1 or size != minimum:
        return _unknown()
    if kind not in (2, 3):  # ET_EXEC or ET_DYN
        return _result("unsupported", "elf", "not_app_image")
    if (not entry or table < size or stride != (56 if wide else 32)
            or not count or table + stride * count > len(data)):
        return _unknown()
    # ET_DYN alone is not enough: shared libraries also use this type.
    segments = {struct.unpack_from("<I", data, table + i * stride)[0] for i in range(count)}
    if 1 not in segments or (kind == 3 and 3 not in segments):  # PT_LOAD, PT_INTERP
        return _unknown()
    return _result("candidate", "linux-elf", "elf_headers", _ELF_ARCH.get((data[4], cpu)))


def _pe(data: bytes) -> dict:
    if len(data) < 64 or not data.startswith(b"MZ"):
        return _unknown()
    pe = struct.unpack_from("<I", data, 60)[0]
    opt = pe + 24
    if pe < 64 or opt + 2 > len(data) or data[pe:pe + 4] != b"PE\0\0":
        return _unknown()
    cpu, sections, size, flags = struct.unpack_from("<HH12xHH", data, pe + 4)
    magic = struct.unpack_from("<H", data, opt)[0]
    base = {0x10B: 96, 0x20B: 112}.get(magic)  # PE32, PE32+
    if not base or not sections or size < base or opt + size > len(data):
        return _unknown()
    subsystem = struct.unpack_from("<H", data, opt + 68)[0]
    if not flags & 2 or flags & 0x2000 or subsystem not in (2, 3):
        return _result("unsupported", "pe", "not_app_image")
    directories = struct.unpack_from("<I", data, opt + base - 4)[0]
    if base + directories * 8 > size:
        return _unknown()
    # A managed image can carry an x86 machine field but run as AnyCPU.
    clr = opt + base + 14 * 8
    managed = directories > 14 and any(data[clr:clr + 8])
    arch = None if managed else _PE_ARCH.get((magic, cpu))
    return _result("candidate", "windows-exe", "pe_headers", arch)


def _local(path: Path) -> bool:
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("//", "\\\\")):
        return False
    if os.name == "nt":
        if len(path.drive) != 2 or any(
            ":" in p or p.endswith((" ", ".")) for p in path.parts[1:]
        ):
            return False
        if hasattr(os.path, "isreserved"):
            return not os.path.isreserved(str(path))
        return not path.is_reserved()
    return True


def classify(path: str | os.PathLike[str]) -> dict:
    """Give an inert format hint for one static build in a trusted local directory."""
    try:
        path = Path(path)
        if not _local(path):
            return _result("unavailable", "unknown", "local_path_required")
        before = path.lstat()
        if (stat.S_ISLNK(before.st_mode)
                or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return _result("unavailable", "unknown", "link_not_allowed")
        regular = stat.S_ISREG(before.st_mode)
        if not regular and not stat.S_ISDIR(before.st_mode):
            return _result("unavailable", "unknown", "special_file")
        name = path.name.lower()
        if name.endswith(_PACKAGES):
            return _result("unsupported", "package", "opaque_package")
        if not regular:
            if name.endswith(".app") and len(name) > 4:
                return _result("candidate", "macos-app", "bundle_directory")
            return _result("unsupported", "directory", "not_app_bundle")
        if name.endswith(".app") or name == ".exe":
            return _unknown()
        if name.endswith((".dll", ".dylib", ".so", ".bat", ".cmd", ".ps1")):
            return _result("unsupported", "other", "not_app_image")
        flags = os.O_RDONLY
        for option in ("O_NOFOLLOW", "O_NONBLOCK", "O_NOCTTY", "O_BINARY"):
            flags |= getattr(os, option, 0)
        fd = os.open(path, flags)
        try:
            current = os.fstat(fd)
            if not stat.S_ISREG(current.st_mode) or not os.path.samestat(before, current):
                return _result("unavailable", "unknown", "file_changed")
            data = os.read(fd, HEADER_BYTES)
        finally:
            os.close(fd)
    except (OSError, ValueError, TypeError):
        return _result("unavailable", "unknown", "cannot_read")
    if name.endswith(".exe"):
        return _pe(data)
    return _elf(data) if data.startswith(b"\x7fELF") else _unknown()


def describe(result: dict) -> str:
    """A path-free explanation for a CLI or file picker."""
    kind = result["kind"]
    if result["status"] == "candidate":
        if kind == "macos-app":
            return ("Possible macOS .app directory. Contents not checked. "
                    "Use the macOS bundle inspector separately for architecture details.")
        label = ("Possible Linux executable (ELF)" if kind == "linux-elf"
                 else "Windows .exe candidate (PE)")
        return f"{label}, {result['arch'] or 'architecture unknown'}. Verify the target separately."
    if kind == "package":
        return "Unsupported package or installer. Select your built app instead."
    if result["status"] == "unsupported":
        return "Unsupported selection. Choose an app executable or a .app directory."
    if result["status"] == "unavailable":
        if result["reason"] == "cannot_read":
            return "Cannot read this selection. Check that it exists and is readable."
        if result["reason"] == "file_changed":
            return "The selected file changed. Wait for the build to finish and select it again."
        return "Choose an absolute local path to the actual file or bundle, not a link."
    return "Unknown format. The name or first 4 KiB did not identify an app."


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("path", help="absolute path to a trusted local build")
    parser.add_argument("--json", action="store_true", help="emit a path-free JSON result")
    args = parser.parse_args(argv)
    result = classify(args.path)
    print(json.dumps(result, sort_keys=True) if args.json else describe(result) + " Nothing launched.")
    return {"candidate": 0, "unavailable": 2}.get(result["status"], 1)


if __name__ == "__main__":
    raise SystemExit(main())
