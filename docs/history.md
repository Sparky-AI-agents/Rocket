# Opt-in local run history

`rocket_history` is a Python 3.10+ standard-library module, not a background
service. It has no telemetry, does not launch jobs, and does not change the
runner or UI. No files are created by importing it or calling it when disabled.
A caller must supply the operator's opt-in explicitly. Never inherit that choice
from a job file. Use a directory reserved for this feature **inside a trusted,
local, per-user data directory**, not a checkout, network drive or synced folder.

```python
from rocket_history import History, HistoryError

def save_result(app_data, consent, result):
    history = History(app_data / "history", enabled=consent, max_runs=200)
    try:
        run = history.record(result)
    except (HistoryError, ValueError):
        # Keep displaying the original test result. Don't rerun the test.
        return "History was not saved"
    if run is None:
        return "History disabled"
    return f"Saved as local run {run.id}"
```

Call `record` with the raw dict from `rocket_native.run_native` or
`rocket_linux_vm.run_smoke`, not a CLI wrapper or job spec. Only these
fields are retained:

- Database-local integer ID and UTC insertion timestamp, not test start time.
- Validated backend, OS, architecture and status. For a native refusal, OS and
  architecture describe the host, not the incompatible target.
- Native process exit code and elapsed milliseconds, or **guest app** exit
  code, QEMU start-to-exit milliseconds and configured guest MiB. Missing
  evidence stays null. A zero emulator exit is not a successful guest app.
  Native `exited` is a process result, not a correctness verdict.

Before any file is created, `rocket_report.project` verifies new records.
Completed VM runs must supply a known fixture, consistent integer guest exit,
integer emulator exit zero, plausible guest-visible RAM for the configured
profile and a bounded duration. Never pass a rejected dispatch record's nested
detail. Native cancellation can have a zero process exit without implying a
completed run. No old records are reclassified or retroactively verified.

The database never receives raw command lines, paths, user labels, app contents,
logs, environment, error messages or serial output. It does not encrypt the
approved fields: timing and outcomes can still be sensitive. On POSIX the
leaf folder and database are created with owner-only permissions. Existing
shared or differently owned paths are rejected rather than chmodded. On
Windows use a per-user NTFS directory protected by the account's ACL; no
Windows ACL hardening is performed here. Symlink or reparse-point leaves and
multiply-linked database files are rejected. Choose a trusted parent path.
A filesystem supporting hard links is required to publish an initialized
store atomically without replacing an existing file.

## UI reads, retention and failures

- `history.get(run_id)` is a primary-key lookup: an immutable `Run` or `None`
  if the ID was removed or unknown. `history.recent(limit=20)` returns up to
  100 newest entries, newest ID first. Don't use system time to order them.
- Each record and its retention cleanup commit together. Use one consistent
  `max_runs` setting across processes (1–10,000, default 200). A different
  limit takes effect on that caller's next write. The cap applies to rows,
  not exact file size; SQLite can reuse free pages.
- With consent active, call `history.prune(keep=20)` to remove older entries,
  or `history.prune(keep=0)` to remove all. The return value counts deletions.
  This is logical deletion, not forensic erasure. Turning off the feature
  stops access through that instance; it does **not** erase prior records.
  Don't call prune automatically on opt-out. Coordinate other writers before
  clearing if it matters that the store stays empty.
- A disabled instance returns `None`, `[]` or 0 without touching the disk.
  Invalid input raises `ValueError`. A busy, damaged, unrecognized, or
  inaccessible store raises `HistoryError`; never erase or replace it
  automatically. Surface the save failure separately from the test outcome.
  Run I/O off the UI thread: SQLite's lock wait is bounded to three seconds.
- Each operation opens and closes its own SQLite connection. Schema 2 has
  app ID RKTH. The known v1 layout (without guest MiB) reads as null for
  that field and upgrades transactionally on first write. Other schema
  versions are rejected. Preserve the original for investigation if a store
  is unreadable.

```sh
python3 -B -W error::ResourceWarning -m unittest discover -s tests -p test_history.py -v
```
