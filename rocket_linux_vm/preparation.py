"""Prepare versioned Debian fixture files locally, with no installs or root access."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

MANIFEST = json.loads(Path(__file__).with_name("debian.json").read_text("utf-8"))
QEMU = "qemu-system-x86_64"
KERNEL = "vmlinuz-6.12.117+deb13-cloud-amd64"
ENV = {"PATH": "/usr/bin:/bin", "LANG": "C"}


class IntegrityError(ValueError):
    pass


def verified_copy(src: Path, dest: Path, size: int, digest: str) -> None:
    h = hashlib.sha256()
    if not src.is_file() or src.stat().st_size != size:
        raise IntegrityError("missing or wrong-size VM component: " + src.name)
    with src.open("rb") as incoming, dest.open("xb") as outgoing:
        remaining = size
        while remaining > 0:
            chunk = incoming.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise IntegrityError("truncated VM component: " + src.name)
            outgoing.write(chunk)
            h.update(chunk)
            remaining -= len(chunk)
        if incoming.read(1) or h.hexdigest() != digest:
            raise IntegrityError("VM component checksum mismatch: " + src.name)


def stage(source: Path, target: Path, *, extracted: bool = False) -> None:
    # Only copy verified members to an otherwise empty, private directory.
    # In particular, do not put the operator's cache itself on a library path.
    for item in MANIFEST:
        name = Path(item["member"]).name
        src = source / (item["member"] if extracted else name)
        verified_copy(src, target / name, item["size"], item["sha256"])
    (target / QEMU).chmod(0o700)


def prepare(tools: Path, packages: Path | None) -> None:
    """Use already-downloaded .debs, or fetch exact pins when explicitly requested."""
    if tools.exists() or tools.is_symlink():
        raise FileExistsError("choose a new output directory")
    # Report setup failures through the CLI's stable reason codes only.
    io = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(dir=tools.parent) as folder:
        work = Path(folder).resolve()
        extracted = work / "extracted"
        selected = work / "selected"
        selected.mkdir(mode=0o700)
        seen = set()
        for item in MANIFEST:
            if item["deb_sha256"] in seen:
                continue
            seen.add(item["deb_sha256"])
            name = Path(item["url"]).name
            if packages is not None:
                src = packages / name
            else:
                src = work / name
                # No shell, user curl config, implicit mirrors or package postinst scripts.
                # Preserve the host's normal HTTPS routing and trust store for
                # this download only. The guest and QEMU never inherit them.
                network_keys = ("https_proxy", "HTTPS_PROXY", "ALL_PROXY", "all_proxy",
                                "NO_PROXY", "no_proxy", "SSL_CERT_FILE", "CURL_CA_BUNDLE")
                download_env = {**ENV, **{k: os.environ[k] for k in network_keys if k in os.environ}}
                subprocess.run([
                    "/usr/bin/curl", "-q", "--proto", "=https", "--fail", "--silent",
                    "--show-error", "--max-time", "120", "--max-filesize",
                    str(item["deb_size"]), "--output", str(src), item["url"],
                ], check=True, timeout=130, env=download_env, **io)
            deb = work / "checked.deb"
            verified_copy(src, deb, item["deb_size"], item["deb_sha256"])
            subprocess.run(["/usr/bin/dpkg-deb", "-x", str(deb), str(extracted)],
                           check=True, timeout=60, env=ENV, **io)
            deb.unlink()
        stage(extracted, selected, extracted=True)
        # Do not replace a live toolchain. No runtime downloads under any conditions.
        tools.mkdir(mode=0o700)
        try:
            for file in selected.iterdir():
                os.rename(file, tools / file.name)
        except OSError:
            shutil.rmtree(tools)
            raise
