# Rocket fixture measurements

Use a trusted checkout on Linux with Python 3.10 or newer. These are **not**
arbitrary application benchmarks. They exercise a single native Python print
and, separately, the fixed 8 MiB memory check in a disposable Linux guest.
There is no shell input, network fetch, app path, VM image, or automatic
backend selection. VMs run sequentially; no concurrent boot is started here.

## Run

With the native runner present:

```sh
python3 -m rocket_metrics native --runs 10
```

With the [Linux guest backend](linux-vm.md) on Linux x86-64:

```sh
# Optional, separate: measure offline tool preparation from existing pinned .debs.
python3 -m rocket_metrics prepare-offline --packages "$HOME/debian-cache"

# Use an already prepared cache, not the temporary one from the previous line.
python3 -m rocket_metrics vm --tools "$HOME/.rocket-linux-test-v1" --sizes 256,2048 --runs 3
```

Supply trusted, local, existing directories (no final symlink, up to 1,024
characters). Keep them stable for the run. On the VM command, each acquisition
verifies components and creates fresh disposable guest state, regardless of
the host filesystem cache. The preparation command verifies and extracts the
pinned packages into a fresh temporary directory and discards it; it has no
download mode. Preparation requires the backend's working Debian toolkit and
temporary disk. Its duration includes verification and extraction but not
network transfer, guest boot or temporary directory cleanup.

One warm-up per selected fixture or size is recorded and excluded. The
following samples reuse the host's normal cache; this is **not** a forced
cold-cache measurement. Run each command in a fresh CLI process. Measure
native and VM on the same machine if desired but do not compare their times
as if they were the same workload. Keep the tool pins, host, background load
and size order stable when comparing revisions.

- Native: 1–50 measured launches, 5-second foreground deadline each.
- VM: 1–10 measured launches per size; 256, 512, 1024, or 2048 MiB once each
  in the requested order. At most 20 boots total including warm-ups. The
  30-second QEMU deadline excludes staging and fixture compilation.
- Exit 0: all required fixture evidence was valid. Any failure, including
  warm-up, aborts the batch rather than reporting survivor-only statistics.
  Exit 2 indicates incomplete measurements (JSON) or invalid CLI use (stderr).
  No backend is silently substituted for a missing one.

## Interpret the JSON

`schema: rocket.metrics.v1` includes raw runs and per-series count, minimum,
maximum, p50 (median; average middle pair) and nearest-rank p95. Numbers are
in the units indicated in the field names. With fewer than 20 samples, p95
is the maximum and **not a robust tail estimate**.

| Field | Scope |
| --- | --- |
| `native_launch_to_exit_ms` | Native runner admission to foreground completion and stream capture; Python startup included. |
| `qemu_launch_to_exit_ms` | QEMU launch, guest boot, fixed fixture and power-off. A zero emulator exit alone is not a pass. |
| `fixture_call_ms` | Full VM backend call: tool staging, fixture build, guest, verification and cleanup, but not offline tool preparation or initial interpreter startup. |
| `offline_prepare_ms` | One separate preparation measurement, never folded into boot timings. |
| `configured_guest_mib` | Requested guest RAM, **not** a host cap. |
| `guest_reported_ram_kib` | Guest kernel total usable memory after reservations, not memory used by the app. |
| `qemu_sampled_peak_rss_kib` | QEMU process RSS high sample from Linux procfs (nominal 25 ms); brief peaks may be missed. Missing data stays null and disables that aggregate, not the timing series. |
| `controller_high_water_rss_kib` | Linux getrusage for the controller process through the batch, including imports and warm-up, before JSON serialization. |
| `max_reaped_child_rss_kib` | Linux largest completed child high-water RSS, native command only. |

Do not add these measurements. They cover different lifetimes, different views
of memory and sometimes shared pages. This does not establish total host RAM,
worst-case memory, desktop responsiveness, hardware acceleration or support
for Windows/macOS guests.

## Test the measuring code

```sh
python3 -B -m unittest discover -s tests -p test_metrics.py -v
```

These tests use inert replies. To validate a real launch, run the commands
above with the corresponding verified backends; the unit tests never boot an OS.
