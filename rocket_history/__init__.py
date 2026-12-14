"""Opt-in, machine-local metadata for completed Rocket runs. No code execution."""
from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

__all__ = ["History", "HistoryError", "Run"]

_APP_ID = 0x524B5448  # RKTH
_V1 = (
    "CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, recorded_at TEXT NOT NULL, "
    "backend TEXT NOT NULL, os TEXT NOT NULL, arch TEXT NOT NULL, status TEXT NOT NULL, "
    "exit_code INTEGER, duration_ms REAL)"
)
_V2 = _V1[:-1] + ", guest_mib INTEGER)"
_NATIVE = {"exited", "timed_out", "refused", "launch_error", "runner_error"}
_GUEST = {"passed", "failed", "timed_out", "unavailable", "refused", "log_overflow",
          "boot_error", "unexpected_success"}


class HistoryError(Exception):
    """History could not be accessed. Do not substitute a new database."""


@dataclass(frozen=True)
class Run:
    id: int
    recorded_at: str
    backend: str
    os: str
    arch: str
    status: str
    exit_code: int | None
    duration_ms: float | None
    guest_mib: int | None


def _int(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("out of range integer")
    return value


def _choice(value, allowed):
    if type(value) is not str or value not in allowed:
        raise ValueError("unrecognized run metadata")
    return value


def _fields(result):
    """Project an explicit allowlist. Never serialize the raw result."""
    if type(result) is not dict:
        raise ValueError("expected a runner result")
    backend = _choice(result.get("backend"), {"native", "qemu-tcg"})
    guest = backend == "qemu-tcg"
    system = _choice(result.get("os"), {"linux"} if guest else
                     {"windows", "linux", "macos", "unknown"})
    arch = _choice(result.get("arch"), {"x86_64"} if guest else
                   {"x86_64", "arm64", "armv7", "x86", "unknown"})
    status = _choice(result.get("status"), _GUEST if guest else _NATIVE)
    code = result.get("guest_exit_code" if guest else "exit_code")
    if code is not None:
        _int(code, 0 if guest else -(2**31), 255 if guest else 2**32 - 1)
    duration = result.get("boot_to_exit_ms" if guest else "elapsed_ms")
    if duration is not None:
        if type(duration) not in (float, int) or not 0 <= duration <= 2**53:
            raise ValueError("invalid duration")
        duration = float(duration)
    memory = result.get("configured_guest_mib") if guest else None
    if memory is not None and _int(memory, 256, 2048) not in (256, 512, 1024, 2048):
        raise ValueError("invalid guest memory")
    if status in {"exited", "passed", "failed", "unexpected_success"}:
        if (code is None or duration is None or (guest and memory is None)
                or system == "unknown" or arch == "unknown"
                or (guest and (code == 0) != (status != "failed"))):
            raise ValueError("incomplete or conflicting result")
    return backend, system, arch, status, code, duration, memory


def _check(path, *, directory=False):
    info = path.lstat()
    # Another first writer may have just published its database and still need
    # to unlink the staging name. Don't open either path until it is unique.
    if not directory and info.st_nlink == 2:
        for _ in range(10):
            time.sleep(0.005)
            info = path.lstat()
            if info.st_nlink != 2:
                break
    if (not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (not directory and info.st_nlink != 1)):
        raise HistoryError("unsafe history path")
    if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise HistoryError("use a private history directory and file")


def _initialize(path):
    # Only publish a complete store. Two first writers must never replace one another.
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".new-history-")
    os.close(fd)
    try:
        with closing(sqlite3.connect(name)) as db:
            db.execute(_V2)
            db.execute(f"PRAGMA application_id={_APP_ID}")
            db.execute("PRAGMA user_version=2")
        try:
            os.link(name, path)
        except FileExistsError:
            pass
    finally:
        Path(name).unlink()


class History:
    """Each call uses a fresh, bounded-time SQLite transaction; safe across processes."""

    def __init__(self, directory, *, enabled=False, max_runs=200):
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        self._enabled = enabled
        self._cap = _int(max_runs, 1, 10_000)
        self._path = Path(directory).absolute() / "history.sqlite3"

    @contextmanager
    def _session(self, *, write=False, create=False):
        path = self._path
        try:
            if create:
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                _check(path.parent, directory=True)
                path.lstat()
            except FileNotFoundError:
                if not create:
                    yield None, 0
                    return
                _initialize(path)
            _check(path)
            if not path.stat().st_size:
                raise HistoryError("empty history database")
            uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro")
            with closing(sqlite3.connect(uri, timeout=3, uri=True, isolation_level=None)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                owner = db.execute("PRAGMA application_id").fetchone()[0]
                schema = db.execute(
                    "SELECT sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'"
                ).fetchall()
                if (owner != _APP_ID or version not in (1, 2)
                        or schema != [(_V1 if version == 1 else _V2,)]):
                    raise HistoryError("unsupported history database or schema")
                if write and version == 1:
                    db.execute("ALTER TABLE runs ADD COLUMN guest_mib INTEGER")
                    db.execute("PRAGMA user_version=2")
                    version = 2
                yield db, version
                db.commit()
        except (sqlite3.Error, OSError) as exc:
            raise HistoryError("cannot access local run history") from exc

    def record(self, result) -> Run | None:
        """Save only the raw native or guest result's approved metadata."""
        if not self._enabled:
            return None
        fields = _fields(result)
        with self._session(write=True, create=True) as (db, _):
            now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            row_id = db.execute(
                "INSERT INTO runs VALUES (NULL,?,?,?,?,?,?,?,?)", (now, *fields)
            ).lastrowid
            self._trim(db, self._cap)
            return Run(row_id, now, *fields)

    @staticmethod
    def _trim(db, keep):
        return db.execute(
            "DELETE FROM runs WHERE id <= (SELECT id FROM runs "
            "ORDER BY id DESC LIMIT 1 OFFSET ?)", (keep,)
        ).rowcount

    def prune(self, *, keep=0) -> int:
        """Delete all but the newest 'keep' committed records. Return count removed."""
        if not self._enabled:
            return 0
        _int(keep, 0, self._cap)
        with self._session(write=True) as (db, _):
            return 0 if db is None else self._trim(db, keep)

    def _read(self, suffix, value):
        if not self._enabled:
            return []
        with self._session() as (db, version):
            if db is None:
                return []
            columns = "*, NULL" if version == 1 else "*"
            return [Run(*row) for row in db.execute(
                f"SELECT {columns} FROM runs " + suffix, (value,)
            )]

    def get(self, run_id: int) -> Run | None:
        rows = self._read("WHERE id=?", _int(run_id, 1, 2**63 - 1))
        return rows[0] if rows else None

    def recent(self, limit=20) -> list[Run]:
        return self._read("ORDER BY id DESC LIMIT ?", _int(limit, 1, 100))
