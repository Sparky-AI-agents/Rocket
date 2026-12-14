import concurrent.futures
from contextlib import closing
from datetime import datetime, timezone
import multiprocessing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from rocket_history import History, HistoryError

NATIVE = {"backend": "native", "os": "linux", "arch": "x86_64",
          "status": "exited", "exit_code": 0, "elapsed_ms": 9.53}
VM = {"backend": "qemu-tcg", "os": "linux", "arch": "x86_64",
      "status": "failed", "guest_exit_code": 42, "qemu_exit_code": 0,
      "fixture": "fail", "guest_ram_kib": 2_020_832,
      "boot_to_exit_ms": 3213.1, "configured_guest_mib": 2048}


def _writer(directory):
    history = History(directory, enabled=True, max_runs=12)
    saved = []
    for step in range(20):
        saved.append(history.record(NATIVE).id)
        if step % 5 == 0:
            history.prune(keep=12)
        if len(history.recent()) > 12:
            raise AssertionError("observed more than the committed cap")
    return saved


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "Run #1 ? &%" if os.name != "nt" else Path(temp.name) / "Run #1"
        self.path = self.root / "history.sqlite3"
        self.history = History(self.root, enabled=True)

    def test_disabled_does_not_touch_files(self):
        disabled = History(self.root)
        self.assertIsNone(disabled.record(NATIVE))
        self.assertEqual(disabled.recent(), [])
        self.assertIsNone(disabled.get(1))
        self.assertEqual(disabled.prune(), 0)
        self.assertFalse(self.root.exists())
        self.history.record(NATIVE)
        self.assertIsNone(disabled.get(1))
        self.assertEqual(disabled.prune(), 0)
        self.assertEqual(len(self.history.recent()), 1)

    def test_missing_store_reads_and_prune_are_noops(self):
        self.assertEqual(self.history.recent(), [])
        self.assertIsNone(self.history.get(1))
        self.assertEqual(self.history.prune(), 0)
        self.assertFalse(self.root.exists())

    def test_opt_in_bounds(self):
        for params in ({"enabled": 1}, {"enabled": "true"}, {"max_runs": False},
                       {"max_runs": 0}, {"max_runs": 10001}):
            with self.assertRaises(ValueError):
                History(self.root, **params)
        for bad in (0, 101, -3, 1.0, "1", True):
            with self.assertRaises(ValueError):
                self.history.recent(bad)
        for bad in (0, -2, 2**63, True):
            with self.assertRaises(ValueError):
                self.history.get(bad)
        for bad in (201, -1, False):
            with self.assertRaises(ValueError):
                self.history.prune(keep=bad)
        self.assertFalse(self.root.exists())

    def test_persist_reopen_and_utc_timestamp(self):
        first = self.history.record(NATIVE)
        second = self.history.record(VM)
        reopened = History(self.root, enabled=True)
        self.assertEqual(reopened.recent(), [second, first])
        self.assertEqual(reopened.get(first.id), first)
        self.assertEqual(reopened.get(second.id), second)
        self.assertIsNone(reopened.get(123))
        self.assertEqual(datetime.fromisoformat(first.recorded_at).tzinfo, timezone.utc)
        self.assertEqual(first.duration_ms, 9.53)
        self.assertIsNone(first.guest_mib)
        self.assertEqual(second.guest_mib, 2048)
        self.assertEqual(second.duration_ms, 3213.1)
        self.assertEqual(second.exit_code, 42)  # Never QEMU's zero exit.

    def test_missing_evidence_does_not_imply_pass(self):
        failed_boot = {"backend": "qemu-tcg", "os": "linux", "arch": "x86_64",
                       "status": "unavailable", "reason": "missing_or_invalid_tools"}
        row = self.history.record(failed_boot)
        self.assertIsNone(row.duration_ms)
        self.assertIsNone(row.guest_mib)
        self.assertIsNone(row.exit_code)
        self.assertEqual(row.status, "unavailable")

    def test_incomplete_guest_success_never_creates_a_store(self):
        passed = dict(VM, status="passed", guest_exit_code=0, fixture="pass")
        for field in ("fixture", "guest_exit_code", "qemu_exit_code", "guest_ram_kib"):
            copy = passed.copy()
            del copy[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.history.record(copy)
        for change in (dict(qemu_exit_code=1), dict(qemu_exit_code=False), dict(qemu_exit_code=0.0),
                       dict(guest_exit_code=False), dict(fixture="fail"), dict(fixture="archive"),
                       dict(guest_ram_kib=0), dict(schema="rocket.local.v1", detail=passed)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.history.record({**passed, **change})
        self.assertFalse(self.root.exists())
        self.assertEqual(self.history.record(passed).status, "passed")
        with self.assertRaises(ValueError):
            self.history.record(dict(VM, qemu_exit_code=1))
        self.assertEqual(len(self.history.recent()), 1)

    def test_cancelled_native_run_does_not_become_a_pass(self):
        for started, code in ((False, None), (True, -9), (True, 0)):
            result = dict(NATIVE, status="cancelled", exit_code=code, started=started)
            self.assertEqual(self.history.record(result).status, "cancelled")

    def test_native_result_is_not_converted_to_test_verdict(self):
        row = self.history.record(dict(NATIVE, exit_code=1))
        self.assertEqual(row.status, "exited")
        self.assertEqual(row.exit_code, 1)
        timeout = self.history.record(dict(NATIVE, status="timed_out", exit_code=-9))
        self.assertEqual(timeout.status, "timed_out")

    def test_projection_drops_all_free_text(self):
        sentinel = "sensitive-command-DO-NOT-STORE"
        native = dict(NATIVE, argv=[sentinel], stdout=sentinel, stderr=sentinel,
                      executable=sentinel, cwd=sentinel, token=sentinel,
                      reason=sentinel, arbitrary={"payload": sentinel})
        self.history.record(native)
        self.history.record(dict(VM, serial_log=sentinel, guest_kernel=sentinel))
        self.assertNotIn(sentinel, repr(self.history.recent()))
        for file in self.root.iterdir():
            self.assertNotIn(sentinel.encode(), file.read_bytes())

    def test_invalid_fields_not_persisted(self):
        for result in (None, {}, dict(NATIVE, status="passed"), dict(VM, arch="arm64"),
                       dict(VM, status="passed"), dict(VM, guest_exit_code=0),
                       dict(VM, guest_exit_code=500), dict(VM, configured_guest_mib=350),
                       dict(NATIVE, exit_code=None), dict(NATIVE, exit_code=True),
                       dict(NATIVE, elapsed_ms=-1), dict(NATIVE, arch="unknown"),
                       dict(NATIVE, elapsed_ms=float("inf")), dict(NATIVE, elapsed_ms=float("nan")),
                       dict(NATIVE, os="/private/user/name"), dict(NATIVE, backend="untracked"),
                       dict(NATIVE, status=[]), dict(NATIVE, elapsed_ms=10**500)):
            with self.subTest(result=result), self.assertRaises(ValueError):
                self.history.record(result)
        self.assertFalse(self.root.exists())

    def test_cap_order_prune_and_stable_identity(self):
        history = History(self.root, enabled=True, max_runs=3)
        rows = [history.record(NATIVE) for _ in range(7)]
        self.assertEqual(history.recent(2), rows[-1:-3:-1])
        self.assertIsNone(history.get(rows[3].id))
        self.assertEqual(history.prune(keep=2), 1)
        self.assertEqual(history.recent(), rows[-1:-3:-1])
        self.assertEqual(history.prune(), 2)
        self.assertEqual(history.recent(), [])
        self.assertGreater(history.record(NATIVE).id, rows[-1].id)

    @unittest.skipUnless(os.name == "posix", "POSIX ownership and modes")
    def test_private_modes_and_refusal(self):
        self.history.record(NATIVE)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.root.chmod(0o755)
        with self.assertRaises(HistoryError):
            self.history.record(NATIVE)
        self.root.chmod(0o700)
        self.path.chmod(0o644)
        with self.assertRaises(HistoryError):
            self.history.recent()

    @unittest.skipUnless(os.name == "posix", "POSIX links")
    def test_unsafe_path_is_not_followed(self):
        self.root.mkdir(mode=0o700)
        elsewhere = self.root.parent / "other"
        elsewhere.write_bytes(b"not ours")
        elsewhere.chmod(0o600)
        self.path.symlink_to(elsewhere)
        with self.assertRaises(HistoryError):
            self.history.record(VM)
        self.path.unlink()
        os.link(elsewhere, self.path)
        with self.assertRaises(HistoryError):
            self.history.record(VM)
        self.assertEqual(elsewhere.read_bytes(), b"not ours")
        link = self.root.parent / "linked"
        link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(HistoryError):
            History(link, enabled=True).record(NATIVE)

    def test_foreign_and_damaged_stores_left_intact(self):
        self.root.mkdir(mode=0o700)
        for data in (b"", b"not a database", b"SQLite format 3\x00" + b"a" * 110):
            self.path.write_bytes(data)
            self.path.chmod(0o600)
            with self.assertRaises(HistoryError):
                self.history.record(NATIVE)
            self.assertEqual(self.path.read_bytes(), data)
        self.path.unlink()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
        self.path.chmod(0o600)
        saved = self.path.read_bytes()
        with self.assertRaises(HistoryError):
            self.history.prune()
        self.assertEqual(self.path.read_bytes(), saved)

    def test_unsupported_version_and_unexpected_schema_left_intact(self):
        self.history.record(NATIVE)
        for change in ("PRAGMA user_version=999", "PRAGMA user_version=2; CREATE TABLE extra(x)"):
            with closing(sqlite3.connect(self.path)) as db:
                db.executescript(change)
            saved = self.path.read_bytes()
            with self.assertRaises(HistoryError):
                self.history.record(VM)
            self.assertEqual(self.path.read_bytes(), saved)

    def test_v1_read_then_transactional_migration(self):
        self.root.mkdir(mode=0o700)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                PRAGMA application_id=0x524B5448;
                PRAGMA user_version=1;
                CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, recorded_at TEXT NOT NULL, backend TEXT NOT NULL, os TEXT NOT NULL, arch TEXT NOT NULL, status TEXT NOT NULL, exit_code INTEGER, duration_ms REAL);
                INSERT INTO runs VALUES (1,'2026-01-01T00:00:00.000+00:00','native','linux','x86_64','exited',0,1);
            """)
        self.path.chmod(0o600)
        old_bytes = self.path.read_bytes()
        old = self.history.get(1)
        self.assertIsNone(old.guest_mib)
        self.assertEqual(self.path.read_bytes(), old_bytes)
        with patch.object(self.history, "_trim", side_effect=sqlite3.OperationalError("fault")):
            with self.assertRaises(HistoryError):
                self.history.record(VM)
        self.assertEqual(self.path.read_bytes(), old_bytes)
        added = self.history.record(VM)
        self.assertEqual(self.history.get(1), old)
        self.assertEqual(self.history.recent(), [added, old])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (2,))

    def test_concurrent_first_open_record_and_cleanup(self):
        with concurrent.futures.ProcessPoolExecutor(
            max_workers=4, mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            ids = [i for group in pool.map(_writer, [self.root] * 4) for i in group]
        self.assertEqual(len(set(ids)), 80)
        self.assertEqual([r.id for r in self.history.recent()], sorted(ids, reverse=True)[:12])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone(), ("ok",))


if __name__ == "__main__":
    unittest.main()
