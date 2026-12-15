"""One pinned Linux DMG experiment. No general bypass for open_dmg's Mac policy."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess as sp
import sys
import time

# The shell stages a read-only subset of Rocket next to this file, not in HOME.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from rocket_macos import Refusal, inspect_app
from rocket_open_dmg import _image, _check_image

# https://github.com/HexFiend/HexFiend/releases/tag/v2.8.0
# Independent pin: https://github.com/Homebrew/homebrew-cask/blob/335f43aa4fce00bba4a3d7072d99a47721ff068e/Casks/hex-fiend.rb
# An Intel Cocoa release before 2.9's Tcl templates. Never feed it user data.
APP_URL = "https://github.com/HexFiend/HexFiend/releases/download/v2.8.0/Hex_Fiend_2.8.dmg"
DMG = "42dab86945759333669bbe2dc01c20294ee5ec5f87530e654454cdb2853736cb"
MACHO = "c46ca9317a183c3238002b0937341363f43a2cea063ab27755b3e68729ffbd74"
BUNDLE = Path("Hex Fiend 2.8/Hex Fiend.app")
# Official published pair and SHA256SUMS: https://downloads.darlinghq.org/#/nightly/20261215/
# Never fall forward to an unreviewed nightly when downloads expire.
BUILD = "darling-20261215-fdb097292d"
BASE = ("https://objectstorage.eu-frankfurt-1.oraclecloud.com/n/frkl6trjljgg/b/"
        "darlinghq/o/nightly/20261215/" + BUILD)
ARCHIVES = {
    "host-x86_64": (6303200, "237ed674ae6924b74aefb9050e4334586b1f58f7ecd28862934e2fb7b560ac46"),
    "macho": (285747660, "12b5cdb15bc84e6715ae08a519bbdd61b592d73dad3893ec9fe3596e69047d76"),
}


def check(ok, reason):
    if not ok:
        raise Refusal(reason)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(url, dest, size, expected):
    sp.run(["/usr/bin/curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
            "--connect-timeout", "12", "--max-time", "88", "--max-filesize", str(size),
            "-o", str(dest), url], timeout=92, check=True, stdin=sp.DEVNULL)
    check(dest.stat().st_size == size and digest(dest) == expected, "download_mismatch")


def unpack_app(image: Path, root: Path):
    fingerprint, identity = _image(image)
    check(fingerprint == DMG, "wrong_image")
    archive = shutil.which("7zz") or shutil.which("7z")
    check(archive, "7zip_missing")
    # No mount, package installer or global file association. Ignore extended
    # attribute streams; preserve app-relative framework symlinks.
    root.mkdir(mode=0o700)
    sp.run([archive, "x", "-sns-", "-y", "-o" + str(root), str(image), str(BUNDLE) + "/*"],
           timeout=15, check=True, stdin=sp.DEVNULL, stdout=sp.DEVNULL)
    _check_image(image, identity)
    app = root / BUNDLE
    check(app.resolve(strict=True) == app, "linked_bundle")
    for item in app.rglob("*"):
        mode = item.lstat().st_mode
        check(stat.S_ISDIR(mode) or stat.S_ISREG(mode) or stat.S_ISLNK(mode), "unexpected_entry")
        if stat.S_ISLNK(mode):
            check(item.resolve(strict=True).is_relative_to(app), "external_link")
    check((app / "Contents/Frameworks/HexFiend.framework/HexFiend").is_file(),
          "framework_not_preserved")
    info = inspect_app(app)
    check(info["bundle_id"] == "com.ridiculousfish.HexFiend"
          and info["executable"] == "Hex Fiend" and info["architectures"] == ["x86_64"],
          "unexpected_app")
    program = app / "Contents/MacOS" / info["executable"]
    check(digest(program) == MACHO, "unexpected_executable")
    return program


def install_runtime(phase):
    # Relocatable, non-root mode supported by src/startup/launcher-mode.c.
    # No root tar, setuid, kernel module, unshare, or AppArmor changes.
    runtime = Path("runtime")
    runtime.mkdir()
    for name, (size, sha) in ARCHIVES.items():
        phase("download_verify_darling_" + name)
        part = Path(name + ".tar.xz")
        fetch(BASE + "-" + part.name, part, size, sha)
        phase("unpack_darling_" + name)
        sp.run(["/usr/bin/tar", "--no-same-owner", "--no-same-permissions", "-xJf", str(part),
                "-C", str(runtime)], timeout=75, check=True)
    launcher = runtime.absolute() / "opt/darling/bin/darling"
    check(not launcher.is_symlink() and launcher.is_file(), "missing_launcher")
    launcher.chmod(0o700)
    return launcher


def maps_app(pid, binary):
    """Demand a Linux executable mapping of this exact file, not a loader PID."""
    try:
        identity = binary.stat()
        device = (os.major(identity.st_dev), os.minor(identity.st_dev))
        proc = Path("/proc") / str(pid)
        if proc.stat().st_uid != os.getuid():
            return False
        with (proc / "maps").open(errors="replace") as lines:
            for line in lines:
                _, perm, _, dev, ino, *_ = line.split(maxsplit=5)
                if ("x" in perm and int(ino) == identity.st_ino
                        and tuple(int(n, 16) for n in dev.split(":")) == device):
                    return True
    except (OSError, ValueError):
        pass
    return False


def rendered(img):
    # Do not count frame decorations around a blank surface.
    w, h = img.size
    if w < 400 or h < 240:
        return False
    gray = img.crop((12, 34, w - 12, h - 10)).convert("L")
    histogram = gray.histogram()
    low, high = gray.getextrema()
    return (high - low >= 50 and len([p for p in histogram if p >= 4]) >= 8
            and sum(histogram) - max(histogram) > 700)


def observe(program, proc, report):
    from PIL import Image
    from Xlib import X, display, error
    from Xlib.ext import res

    conn = display.Display()
    check(conn.has_extension(res.extname), "xres_unavailable")
    conn.res_query_version()
    root = conn.screen().root
    first, key = None, None
    deadline = time.monotonic() + 90
    try:
        while time.monotonic() < deadline:
            check(proc.poll() is None, "darling_exited")
            candidate = None
            for window in reversed(root.query_tree().children):
                try:
                    if window.get_attributes().map_state != X.IsViewable:
                        continue
                    g = window.get_geometry()
                    if g.width < 400 or g.height < 240 or g.depth not in (24, 32):
                        continue
                    ids = conn.res_query_client_ids([{"client": window.id, "mask": res.LocalClientPIDMask}])
                    pid = next((n for i in ids.ids if i.spec.mask == res.LocalClientPIDMask
                                for n in i.value if n > 0), None)
                    if not pid or not maps_app(pid, program):
                        continue
                    report["window_owner_mapped_macho"] = True
                    title = window.get_wm_name() or ""
                    if not isinstance(title, str) or not re.search(r"\buntitled\b", title, re.I):
                        continue  # Not a consent/update dialog, crash reporter or splash screen.
                    pixels = window.get_image(0, 0, g.width, g.height, X.ZPixmap, 0xffffffff)
                    if not pixels:
                        continue
                    frame = Image.frombytes("RGB", (g.width, g.height), pixels.data, "raw", "BGRX")
                    if not rendered(frame):
                        continue
                    candidate = (pid, window.id)
                    now = time.monotonic()
                    if candidate != key:
                        first = now
                    elif now - first >= 5.0 and proc.poll() is None and maps_app(pid, program):
                        frame.save("window.png")
                        report.update(pid=pid, window_id=window.id, pixels=list(frame.size),
                                      document="Untitled", proof_seconds=round(now - first, 2),
                                      screenshot_sha256=digest(Path("window.png")))
                        return
                    break
                except (error.XError, error.DisplayConnectionError):
                    continue
            key = candidate
            time.sleep(.5)
        raise Refusal("no_stable_attributable_document_window")
    finally:
        conn.close()


def boot(launcher, program, report):
    env = {**os.environ, "DPREFIX": str(Path.cwd() / "prefix"), "DARLING_NONROOT": "1",
           "PATH": str(launcher.parent) + ":/usr/bin:/bin"}
    check(digest(program) == MACHO, "executable_changed")
    with Path("guest.log").open("wb") as log:
        proc = sp.Popen([str(launcher), "exec", str(program)], env=env,
                        stdin=sp.DEVNULL, stdout=log, stderr=sp.STDOUT)
        try:
            observe(program, proc, report)
        finally:
            report["launcher_exit_before_shutdown"] = proc.poll()
            try:
                sp.run([str(launcher), "shutdown"], env=env, stdin=sp.DEVNULL,
                       stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=12)
            except sp.TimeoutExpired:
                pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except sp.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def main():
    check(os.getuid() == pwd.getpwnam("nobody").pw_uid and len(sys.argv) == 1
          and os.uname().sysname == "Linux" and os.uname().machine == "x86_64",
          "invalid_runner")
    os.umask(0o077)
    os.chdir(Path.home())
    report = {"status": "failed", "window_verified": False, "app": "Hex Fiend 2.8",
              "runtime": BUILD, "backend": "darling_linux_x86_64", "signature_verified": False}

    def phase(name):
        report["phase"] = name
        Path("report.json").write_text(json.dumps(report, indent=2) + "\n")
        print(name, flush=True)

    try:
        phase("download_dmg")
        image = Path.cwd() / "HexFiend.dmg"
        fetch(APP_URL, image, 1091258, DMG)
        report["dmg_sha256"] = DMG
        phase("verify_bundle")
        program = unpack_app(image, Path.cwd() / "app")
        report["executable_sha256"] = MACHO
        report["runtime_sha256"] = {name: sha for name, (_, sha) in ARCHIVES.items()}
        launcher = install_runtime(phase)
        phase("launch_and_verify_window")
        boot(launcher, program, report)
        report.update(status="passed", window_verified=True)
        phase("complete")
        return 0
    except Exception as exc:  # Fail closed, including X protocol and decoder failures.
        reason = str(exc) if isinstance(exc, Refusal) else type(exc).__name__
        report["reason"] = reason
        if isinstance(exc, sp.CalledProcessError):
            report.update(tool=Path(exc.cmd[0]).name, exit_code=exc.returncode)
        # Only categorical diagnostics leave the disposable account.
        if Path("guest.log").is_file():
            with open("guest.log", "rb") as f:
                log = f.read(131072).lower()
            report["diagnostics"] = [s for s in ("library not loaded", "symbol not found",
                "permission denied", "operation not permitted", "cannot connect",
                "cannot open display", "unrecognized selector", "segmentation fault")
                if s.encode() in log]
            missing = re.search(rb"library not loaded: [^\r\n]*?/([a-z0-9+_.-]{2,70})(?:[\r\n]|$)", log)
            if missing:
                report["missing_library"] = missing[1].decode("ascii")
        phase(report["phase"])
        print("DMG proof failed:", reason, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
