"""Private Wine driver. Invoked only inside Rocket's per-job namespace."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

_RECEIPT = Path("/tmp/prefix/drive_c/rocket-window-proof.txt")


def _window_receipt(token):
    try:
        with _RECEIPT.open("rb") as stream:
            evidence = stream.read(64)
        _RECEIPT.unlink()
        return evidence == (token + "\nvisible\nclosed\n").encode("ascii")
    except OSError:
        return False


def _run(count, probe):
    records = []
    for _ in range(count):
        token = secrets.token_hex(12)
        env = dict(os.environ)
        if probe:
            env["ROCKET_PROBE_TOKEN"] = token
        start = time.monotonic_ns()
        proc = subprocess.run(["/usr/lib/wine/wine64", "/rocket/app.exe"], env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, check=False)
        duration = time.monotonic_ns() - start
        receipt = probe and proc.returncode == 0 and _window_receipt(token)
        records.append([proc.returncode, duration, receipt])
        if proc.returncode or (probe and not receipt):
            break
    return records


if __name__ == "__main__":
    if (Path(__file__) != Path("/rocket/driver.py") or len(sys.argv) != 3
            or sys.argv[1] not in {str(i) for i in range(1, 11)}
            or sys.argv[2] not in ("probe", "app") or os.environ.get("WINEPREFIX") != "/tmp/prefix"):
        raise SystemExit(2)
    print(json.dumps(_run(int(sys.argv[1]), sys.argv[2] == "probe")))
