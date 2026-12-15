"""Emit only log proof for the two fixed public inputs, not billable artifacts."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import sys

kind = sys.argv[1] if len(sys.argv) == 2 else ""
if kind not in {"exe", "dmg"}:
    raise SystemExit("unexpected probe")
path = Path("artifacts") / kind
report = path / "report.json"
if not report.exists() or report.stat().st_size > 16_384 or report.is_symlink():
    print("ROCKET_PROOF: receipt missing or oversized")
    raise SystemExit(1)
raw = json.loads(report.read_bytes())
allowed = ("app", "backend", "stage", "phase", "status", "reason", "window_verified",
           "title", "pid", "pe_mapped", "macho_mapped", "exit_code", "executable_sha256",
           "screenshot_sha256", "runtime", "signature_verified")
out = {key: raw[key] for key in allowed if key in raw}
out.update(commit=os.getenv("GITHUB_SHA"), run_id=os.getenv("GITHUB_RUN_ID"))
print("ROCKET_PROOF: " + json.dumps(out, sort_keys=True))
if out.get("status") != "passed" or out.get("window_verified") is not True:
    raise SystemExit(0)  # The preceding proof step already fails the job.
from PIL import Image

window = path / "window.png"
if not window.is_file() or window.is_symlink() or window.stat().st_size > 6_000_000:
    raise SystemExit("window evidence missing")
print("ROCKET_ORIGINAL_WINDOW_SHA256: " + hashlib.sha256(window.read_bytes()).hexdigest())
with Image.open(window) as image:
    image.thumbnail((640, 400))
    encoded = io.BytesIO()
    image.convert("RGB").save(encoded, format="JPEG", quality=55, optimize=True)
data = base64.b64encode(encoded.getvalue()).decode("ascii")
if len(data) > 60_000:
    raise SystemExit("job log proof too large")
for i in range(0, len(data), 120):
    print("ROCKET_JPEG_" + str(i // 120).zfill(4) + ": " + data[i:i + 120])
