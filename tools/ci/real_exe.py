"""One pinned Windows app in Rocket's private Wine backend, not a general launcher."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
import zipfile

# https://github.com/notepad-plus-plus/notepad-plus-plus/releases/tag/v8.8.6
URL = ("https://github.com/notepad-plus-plus/notepad-plus-plus/releases/download/"
       "v8.8.6/npp.8.8.6.portable.x64.zip")
PIN = "cd4a9f4162c01ef8ceb4f7cc0405d427657f87f6115eab2e1186c6f7d27e3a33"
XML = ("langs.model.xml", "stylers.model.xml")
FAIL = {"status": "failed", "window_verified": False}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def xdo(*args):
    return subprocess.check_output(
        ["/usr/bin/xdotool", *args], stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=3, text=True).strip()


def owner(proc, window, filename):
    require(proc.poll() is None, "wine_exited")
    require(xdo("getwindowpid", window) == str(proc.pid), "window_pid_mismatch")
    title = xdo("getwindowname", window)
    require(filename + " - Notepad++" in title, "wrong_window_title")
    # The title alone is not enough: require the PE in the live Linux process.
    entries = Path(f"/proc/{proc.pid}/maps").read_text().splitlines()
    require(any(line.endswith(" /rocket/app.exe") for line in entries), "pe_not_mapped")
    return title


def window_for(proc, filename):
    deadline = time.monotonic() + 70
    while time.monotonic() < deadline:
        require(proc.poll() is None, "wine_exited_before_editor")
        try:
            ids = xdo("search", "--onlyvisible", "--name", re.escape(filename)).split()
            for wid in ids:
                if wid.isdecimal() and xdo("getwindowpid", wid) == str(proc.pid):
                    owner(proc, wid, filename)
                    return wid
        except subprocess.CalledProcessError:
            pass
        time.sleep(0.25)
    raise RuntimeError("editor_window_not_found")


def screenshot(window):
    # Only the guest display exists in this network and PID namespace.
    sys.path.append("/usr/lib/python3/dist-packages")
    from PIL import ImageGrab
    info = dict(line.split("=", 1) for line in
                xdo("getwindowgeometry", "--shell", window).splitlines())
    x, y, width, height = (int(info[k]) for k in ("X", "Y", "WIDTH", "HEIGHT"))
    frame = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
    crop = frame.crop((max(0, x), max(0, y), min(frame.width, x + width),
                       min(frame.height, y + height)))
    require(crop.width >= 320 and crop.height >= 180, "window_too_small")
    pixels = crop.convert("L").histogram()
    require(sum(pixels) - max(pixels) > 2000 and
            sum(n > 0 for n in pixels) >= 8, "blank_screenshot")
    buf = io.BytesIO()
    crop.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def inside():
    """This is the isolated CI driver; there is no host display or writable bind."""
    require(sys.argv[1:] == ["1", "app"] and os.getenv("WINEPREFIX") == "/tmp/prefix",
            "bad_namespace")
    filename = "Rocket-" + secrets.token_hex(6) + ".txt"
    target = Path("/tmp/home") / filename
    text = b"Rocket / Windows application test\r\nNotepad++ 8.8.6 on Linux\r\n\r\n"
    target.write_bytes(text)
    args = ["/usr/lib/wine/wine64", "/rocket/app.exe", "-multiInst", "-noPlugin",
            "-nosession", "Z:\\tmp\\home\\" + filename]
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        wid = window_for(proc, filename)
        start = time.monotonic()
        time.sleep(1)
        owner(proc, wid, filename)
        # A startup dialog, crash, splash, or painted-but-hung window cannot pass.
        challenge = "rocket" + secrets.token_hex(8)
        xdo("windowfocus", wid)
        xdo("key", "ctrl+End")
        xdo("type", "--delay", "15", challenge)
        xdo("key", "ctrl+s")
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            if target.read_bytes() == text + challenge.encode("ascii"):
                break
            time.sleep(0.15)
        else:
            raise RuntimeError("edit_save_round_trip_failed")
        time.sleep(2)
        require(wid in xdo("search", "--onlyvisible", "--name", re.escape(filename)).split(),
                "editor_disappeared")
        png = screenshot(wid)
        title = owner(proc, wid, filename)
        elapsed = int((time.monotonic() - start) * 1000)
        xdo("key", "alt+F4")
        require(proc.wait(timeout=10) == 0, "unclean_editor_exit")
        return dict(title=title, pid=proc.pid, window_id=wid, visible_ms=elapsed,
                    edit_saved=True, pe_mapped=True, exit_code=0, png=png)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)


def unpack(folder, archive):
    data = archive.read_bytes()
    require(hashlib.sha256(data).hexdigest() == PIN, "publisher_sha256_mismatch")
    # Select fixed members; no extractall, plugins, updater, DLLs or paths from ZIP.
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in ("notepad++.exe", *XML):
            options = [name, "./" + name]
            if name.endswith(".model.xml"):
                options.append(name.replace(".model.xml", ".xml"))
            match = next((key for key in options if key in z.namelist()), None)
            require(match and z.namelist().count(match) == 1, "missing_or_duplicate_member")
            require(0 < z.getinfo(match).file_size <= 16_000_000, "invalid_member_size")
            (folder / name).write_bytes(z.read(match))
    return folder / "notepad++.exe"


def run(folder, receipt):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import rocket_open_exe
    import rocket_wine
    from rocket_native import run_native
    receipt["stage"] = "publisher download"
    archive = folder / "npp.zip"
    subprocess.run(["/usr/bin/curl", "-q", "--fail", "--silent", "--show-error",
                    "--location", "--proto", "=https", "--proto-redir", "=https",
                    "--max-redirs", "3", "--connect-timeout", "15", "--max-time", "60",
                    "--max-filesize", "16000000", "--output", str(archive), URL],
                   check=True, timeout=65)
    receipt["stage"] = "publisher verification"
    app = unpack(folder, archive)
    pin = hashlib.sha256(app.read_bytes()).hexdigest()
    receipt.update(exe_sha256=pin, stage="Rocket inspection")
    review = rocket_open_exe.inspect_exe(app)
    require(review["status"] == "candidate" and review["backend"] == "wine-xvfb"
            and review["sha256"] == pin and review["arch"] == "x86_64",
            "inspection_failed_" + review.get("reason", "wrong_backend"))
    (folder / "app.exe").write_bytes(rocket_wine._snapshot(app, pin))
    (folder / "driver.py").write_bytes(Path(__file__).read_bytes())
    (folder / "passwd").write_text(
        f"rocket:x:{os.getuid()}:{os.getgid()}:Rocket:/tmp/home:/bin/false\n")
    (folder / "group").write_text(f"rocket:x:{os.getgid()}:\n")
    cmd = rocket_wine._command(folder, 1, False)
    for name in XML:
        cmd[cmd.index("--"):cmd.index("--")] = [
            "--ro-bind", str(folder / name), "/rocket/" + name]
    receipt["stage"] = "Rocket Wine namespace"
    result = run_native(cmd, target_os="linux", target_arch="x86_64",
                        trusted=True, timeout_s=110, log_bytes=1_048_576)
    if result.get("stderr", "").startswith(("bwrap:", "xvfb-run:")):
        receipt["runtime_error"] = result["stderr"].splitlines()[0][:180]
    require(result["status"] == "exited" and result["exit_code"] == 0
            and result["streams_closed"] and not result["stdout_truncated"],
            "runtime_" + result["status"])
    proof = json.loads(result["stdout"])
    if "error" in proof:
        raise RuntimeError(proof["error"])
    receipt["stage"] = "proof validation"
    png = base64.b64decode(proof.pop("png"), validate=True)
    require(proof["visible_ms"] >= 3000 and proof["edit_saved"] is True
            and proof["pe_mapped"] is True and proof["exit_code"] == 0
            and " - Notepad++" in proof["title"] and proof["pid"] > 0
            and png.startswith(b"\x89PNG\r\n\x1a\n"), "invalid_proof")
    Path("artifacts/exe/window.png").write_bytes(png)
    receipt.update(proof, screenshot_sha256=hashlib.sha256(png).hexdigest(),
                   stage="complete", status="passed", window_verified=True)


def main():
    if Path(__file__) == Path("/rocket/driver.py"):
        try:
            print(json.dumps(inside()))
        except Exception as exc:
            print(json.dumps({"error": str(exc) if isinstance(exc, RuntimeError)
                              else type(exc).__name__}))
        return 0
    require(len(sys.argv) == 1 and os.getenv("ROCKET_RUNNER_KIND") == "github-hosted"
            and os.getenv("GITHUB_REPOSITORY") == "Sparky-AI-agents/Rocket"
            and os.getenv("GITHUB_EVENT_NAME") == "push", "manual_ci_only")
    receipt = dict(FAIL, app="Notepad++ 8.8.6 x64", source=URL, expected_archive_sha256=PIN,
                   commit=os.getenv("GITHUB_SHA"), run_id=os.getenv("GITHUB_RUN_ID"),
                   platform="Linux x86_64", backend="rocket_wine")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            run(Path(tmp).resolve(), receipt)
    except Exception as exc:
        receipt["reason"] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
    out = json.dumps(receipt, sort_keys=True)
    Path("artifacts/exe/report.json").write_text(out + "\n")
    print(out)
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
