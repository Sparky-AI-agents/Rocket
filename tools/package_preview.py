"""Assemble a reproducible Linux source preview from a trusted Rocket checkout."""

from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZIP_STORED, ZipFile, ZipInfo

BUNDLE = "Rocket-linux-preview-v3"
ROOT = Path(__file__).resolve().parents[1]
# Explicitly opt in every path. Do not walk the checkout or a VM tool directory.
SOURCES = (
    "LICENSE",
    "docs/desktop.md",
    "docs/darling.md",
    "docs/macos.md",
    "docs/wine.md",
    "docs/dispatch.md",
    "docs/linux-preview.md",
    "docs/linux-vm.md",
    "docs/native.md",
    "rocket/__init__.py",
    "rocket/__main__.py",
    "rocket/compatibility.py",
    "rocket_darling.py",
    "rocket_import.py",
    "rocket_macos.py",
    "rocket_open_dmg.py",
    "rocket_open_exe.py",
    "rocket_wine/__init__.py",
    "rocket_wine/__main__.py",
    "rocket_wine/_inside.py",
    "rocket_desktop/__init__.py",
    "rocket_desktop/__main__.py",
    "rocket_desktop/launch.py",
    "rocket_desktop/vm.py",
    "rocket_linux_vm/__init__.py",
    "rocket_linux_vm/__main__.py",
    "rocket_linux_vm/debian.json",
    "rocket_linux_vm/fixture.c",
    "rocket_linux_vm/initramfs.py",
    "rocket_linux_vm/preparation.py",
    "rocket_linux_vm/trusted.py",
    "rocket_linux_vm/trusted_init.c",
    "rocket_native/__init__.py",
    "rocket_native/__main__.py",
    "rocket_preview.py",
    "tests/test_desktop.py",
    "tests/test_desktop_vm.py",
    "tests/test_launcher.py",
    "tests/test_open_dmg.py",
    "tests/test_open_exe.py",
    "tests/test_dispatch.py",
    "tests/test_linux_vm.py",
    "tests/test_native.py",
    "tests/test_package_preview.py",
    "tests/test_trusted_vm.py",
    "tests/test_compatibility.py",
    "tests/test_darling.py",
    "tests/test_wine.py",
    "tools/measure_native.py",
    "tools/package_preview.py",
    "tools/wine/WindowProbe.c",
    "tools/wine/build_fixture.sh",
)
OPTIONAL = (
    "rocket_report.py",
    "rocket_linux_vm/archive.c",
    "docs/result-evidence.md",
    "tests/test_report.py",
    "tests/test_archive_vm.py",
    "tests/test_native_cancellation.py",
    "tests/test_vm_preparation_cli.py",
)

README = b"""# Rocket | Linux source preview 3

Extract the entire directory to a new location. From this folder:

    sha256sum -c SHA256SUMS
    python3 -I -B rocket_preview.py

Requires Python 3.10+, Tk and a graphical Linux session. Rocket's default
screen is just a local .exe or .dmg picker. Linux can only test supported
standalone Win64 GUI builds on a private Wine display if the required
runtime is installed. It cannot open Mac apps from a .dmg. No runtime
is included, and file inspection is not proof of launch.

Run rocket_preview.py advanced or rocket_preview.py cli --help for the
previous developer tools. See docs/linux-preview.md for setup and limits.
"""


def _source(root: Path, path: str) -> bytes:
    current = root
    for part in Path(path).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Symlink not permitted: {path}")
    if not current.is_file():
        raise ValueError(f"Missing source: {path}")
    data = current.read_bytes()
    if b"\0" in data:
        raise ValueError(f"Binary content in {path}")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Not UTF-8: {path}") from exc
    return data


def build(root: Path) -> bytes:
    """Produce identical output for identical source bytes, including across mtimes."""
    payload = {name: _source(root, name) for name in SOURCES}
    for name in OPTIONAL:
        if (root / name).exists() or (root / name).is_symlink():
            payload[name] = _source(root, name)
    if "rocket_report.py" not in payload and any(
        b"import rocket_report" in data or b"from rocket_report" in data
        for name, data in payload.items() if name.startswith(("rocket/", "rocket_desktop/"))
    ):
        raise ValueError("Missing source: rocket_report.py")
    if b"archive.c" in payload["rocket_linux_vm/__init__.py"] and "rocket_linux_vm/archive.c" not in payload:
        raise ValueError("Missing source: rocket_linux_vm/archive.c")
    for companion, source in (
        ("docs/result-evidence.md", "rocket_report.py"),
        ("tests/test_report.py", "rocket_report.py"),
        ("tests/test_archive_vm.py", "rocket_linux_vm/archive.c"),
    ):
        if companion in payload and source not in payload:
            raise ValueError(f"Missing source: {source}")
    payload["README.md"] = README
    payload["SHA256SUMS"] = "".join(
        f"{sha256(data).hexdigest()}  {path}\n" for path, data in sorted(payload.items())
    ).encode("ascii")
    # Stored entries avoid compressor/version differences and need no external tool.
    out = BytesIO()
    with ZipFile(out, "w", compression=ZIP_STORED) as archive:
        for path, data in sorted(payload.items()):
            entry = ZipInfo(f"{BUNDLE}/{path}", date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)
    return out.getvalue()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out", type=Path, default=ROOT / "dist", help="destination directory")
    opts = parser.parse_args(argv)
    target = opts.out / f"{BUNDLE}.zip"
    try:
        data = build(ROOT)
        opts.out.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as file:
            file.write(data)
    except FileExistsError:
        print("Output already exists. Use a fresh output directory.", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except OSError:
        print("Could not read sources or save the preview.", file=sys.stderr)
        return 2
    print(f"{sha256(data).hexdigest()}  {target.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
