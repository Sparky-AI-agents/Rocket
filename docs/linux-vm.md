# Disposable Linux guests for developer tests

This backend boots a Debian x86-64 kernel under QEMU software emulation
(TCG, one virtual CPU). The smoke command runs fixed diagnostic apps only.
A separate [trusted build CLI](#run-your-own-trusted-static-linux-build) can test
one local static executable in a disposable guest. It does not launch arbitrary
downloads, offer a desktop, or use a Windows or macOS compatibility layer.
It does not require KVM. It is not a general security boundary for hostile
workloads.

## Run from the repository root

Use a trusted checkout on a Debian 13 amd64 host, Python 3.10+, GCC with static
libc development files, dpkg-deb, curl, and an executable temporary filesystem.
The tool cache includes the QEMU libraries missing on the tested host, not a
whole Linux distro. A minimal installation may still need host runtime libraries
normally included with Debian's qemu-system-x86. Use an unprivileged account.

```sh
# One-time: fetch pinned packages into a new, operator-owned cache.
tools="$HOME/.rocket-linux-test-v1"
python3 -m rocket_linux_vm prepare --tools "$tools" --download

# Below this point no download, host network interface or disk is needed by the guest.
python3 -m rocket_linux_vm smoke --tools "$tools" --ram-mib 2048
python3 -m rocket_linux_vm smoke --tools "$tools" --ram-mib 256 --fixture fail
```

The last command intentionally returns 1: the app exits with 42, while QEMU
exits normally with 0. To prepare offline, replace `--download` with
`--packages DIR` containing the exact .deb basenames listed in
`rocket_linux_vm/debian.json`. Existing tool directories are not overwritten.
A fresh preparation downloads about 46 MiB and retains about 49 MiB. Allow at
least 300 MiB of temporary disk for unpacking; no system package is installed.

Use each option once and spell it in full. Only the explicit
`prepare --download` mode fetches packages. Invalid arguments return exit 2
with `refused / invalid_arguments`. The setup CLI suppresses helper output and
does not copy exception details, command lines, or file paths into diagnostics.
Setup failures return exit 2 with `preparation_failed` and one reason:

- `tools_already_exist`: choose a fresh destination. Existing files are kept.
- `component_verification_failed`: check the source package names, sizes and pins.
- `permission_denied` or `host_io_error`: check local permissions, space and prerequisites.
- `tool_timeout` or `tool_failed`: check the selected source and required tools.
- `invalid_configuration`: check the supplied paths and package configuration.

For integration, call `rocket_linux_vm.run_smoke(tools, fixture="pass",
ram_mib=2048, timeout_s=30)`. Choose `pass`, `fail`, or `archive`. Guest
sizes are 256, 512, 1024 and 2048 MiB. The 1–120 second timeout covers QEMU
itself; staging and compiling happen before it. CLI exit 0 means a verified
pass, 1 means an app failure, 124 means timeout, and 2 means no valid result
(including configuration, setup, overflow or boot failures). A failure or
incomplete result is never retried on the host.

## Default memory tests

Each run copies the hash-checked components into a private scratch directory,
builds the bundled static C app and a tiny newc initramfs, and directly boots
Linux. Guest PID 1 starts a separate child with a fixed entry point. It writes
and checks an 8 MiB memory fixture, exits and powers off through PID 1. The
runner confirms a per-run nonce, kernel version, architecture, guest RAM range,
app result and shutdown evidence. Console capture stops after 32 KiB. Treat the
returned text as untrusted plain text when displaying it.

## Optional archive and restore test

The `archive` fixture needs zlib development headers and a static `libz.a`
on the build host (e.g., Debian's `zlib1g-dev`), in addition to the common
prerequisites. It does not install or download anything. A missing build
dependency yields `unavailable / archive_compile_failed`, not a host fallback.
The memory fixtures do not link zlib and are unchanged.

```sh
python3 -m rocket_linux_vm smoke --tools "$tools" --ram-mib 256 --fixture archive
python3 -m rocket_linux_vm smoke --tools "$tools" --ram-mib 2048 --fixture archive
ROCKET_ARCHIVE_VM_TEST_TOOLS="$tools" python3 -B -m unittest discover -s tests -p test_archive_vm.py -v
```

This direct VM CLI or `run_smoke(tools, fixture="archive")` boots a second
locally built static executable. Inside the guest it generates 16,384 fixed
records in a 2 MiB file, writes a gzip stream to another file, closes and
reopens the archive, restores a third file, compares every byte against the
original, checks the known CRC32 (`e7c8e9b5`) and removes the three files
and directory. The files use the guest's memory-backed filesystem, not a
mounted host directory or persistent disk. No paths, archive data or
additional commands can be supplied. This is not a general desktop test.

On success, JSON includes `archive_source_bytes`, `archive_gzip_bytes`,
`archive_crc32` and `archive_cleaned: true`. Compressed sizes may differ
between zlib versions. Exit codes inside the guest indicate failed setup
(81), generation (82), compression (83), restore (84), comparison (85), or
cleanup (86). A matching error and nonzero exit report a failed app. Missing
or inconsistent success evidence reports a boot error, not a pass.

## Run your own trusted static Linux build

Use this **separate CLI** from a trusted checkout or a verified, freshly
extracted preview. This is for a small program **you built and trust**, not a
download, third-party installer, service, unreviewed contribution or hostile
input. The hash pins the bytes; it does not establish that they are safe or
locally built. The desktop, dispatcher and smoke route still run only their
fixed guest diagnostics. No manifest, remote submission or host fallback.

Example with the prepared cache above. Put this sample in a fresh private build
directory outside Rocket. Record the digest when building; pass that **same**
digest when testing. A later rebuild requires a new explicit decision.

```sh
build="$(mktemp -d)"
cat > "$build/hello.c" <<'C'
#include <stdio.h>
#include <sys/utsname.h>
int main(void) {
    struct utsname info;
    if (uname(&info)) return 1;
    printf("Hello from %s %s\n", info.sysname, info.release);
    return 0;
}
C
gcc -static -no-pie -Os -s "$build/hello.c" -o "$build/hello"
chmod 700 "$build/hello"
sha256sum "$build/hello" > "$build/hello.sha256"

python3 -B -m rocket_linux_vm.trusted --tools "$tools" \
  --app "$build/hello" --sha256 "$(cut -d ' ' -f1 "$build/hello.sha256")" \
  --trust-local-build --ram-mib 256 --timeout 30
```

Expect JSON with `status: "passed"`, `guest_exit_code: 0` and the guest
kernel in `app_output`. Remove the sample build directory when finished.
Use each option once, in full. No trust, wrong SHA-256 or ineligible build:
exit 2, no launch. The optional tests compile their own harmless local inputs:

```sh
ROCKET_TRUSTED_VM_TEST_TOOLS="$tools" python3 -B -m unittest discover -s tests -p test_trusted_vm.py -v
```

**Eligibility.** Supply a regular, owner-executable file owned by the operator,
not a symlink, set-ID file, or group/other-writable file. Local files and
directories, cache and checkout must be trusted. Maximum file size: 16 MiB.
Rocket compares file identity, size and timestamps before and after a bounded
read, checks 64 lowercase SHA-256 digits and uses the verified in-memory copy.
It never invokes a host loader on the selected build. The compatibility screen
accepts little-endian AMD64 ELF64 Linux/System V non-PIE `ET_EXEC`, no
`PT_INTERP` or `PT_DYNAMIC`, up to 128 program headers and 64 MiB total
load-segment memory with an executable entry. This is not a full ABI verifier.
Use a self-contained, noninteractive command-line test. Scripts, static PIE,
dynamic binaries, GUI apps and builds needing external files are out of scope.

**Environment.** The VM has the same offline profile described below. PID 1
runs `/app` as UID/GID 65534, without arguments, with stdin at EOF, working
directory `/tmp` on the disposable RAM filesystem and only `LANG=C` and
`TMPDIR=/tmp`. No shell, host variables or additional files are passed.
No daemons: inherited pipes held by descendants may cause timeout. The default
guest is 256 MiB; 512, 1024 and 2048 are also supported. The 1–120 s deadline
(default 30 s) covers QEMU launch to shutdown, not local checks, staging or
the separate, 30 s bounded build of Rocket's guest supervisor.

**Results.** Only the supervisor writes the verdict. It encodes stdout and
stderr together as data, not protocol lines. JSON `app_output` is UTF-8 with
replacement for invalid bytes. Treat it as untrusted text and keep it private.
At 4,097 bytes the app is stopped and the first 4,096 bytes reported with
`log_overflow`. The outer serial cap is 32 KiB; raw serial is not returned.

- CLI 0: `passed`, normal `outcome: "exit"`, `guest_exit_code: 0` plus
  matching boot and shutdown, QEMU exit 0.
- CLI 1: `failed` with nonzero `guest_exit_code` (including 124 or 127), or
  `outcome: "signal"` with the actual `guest_signal` and null exit code.
- CLI 124: `timed_out`; there is no verified app exit code.
- CLI 2: no valid app verdict. Check `status` and `reason` when present:
  `refused`, `unavailable`, `launch_error`, `log_overflow` or `boot_error`.
  Guest setup and exec errors are not reported as app exits.

## Shared limits and measurements

The guest starts without a network interface, external disks, shared host
folders, an interactive monitor or a graphical display. No shell, user disk image or
additional QEMU flags are accepted. Temporary run state is
discarded on normal exit, reported failure and timeout. There is no OS-wide
host memory cap and no claim that QEMU, the guest and the host total 2 GiB.

- `configured_guest_mib` is QEMU's guest RAM setting.
- `guest_ram_kib` is usable RAM reported by Linux sysinfo after reservations.
- `qemu_sampled_peak_rss_kib` is the highest host RSS sample for the QEMU
  process alone (nominal 25 ms interval, null if unavailable). It may miss
  brief peaks. Guest pages are allocated as needed, so it is **not** a
  worst-case footprint, total host usage or hypervisor overhead.
- `boot_to_exit_ms` covers launching QEMU through exit, not tool preparation
  or compilation. It is a smoke-test measurement, not a desktop benchmark.

## Tests and provenance

```sh
python3 -B -m unittest discover -s tests -p test_linux_vm.py -v
ROCKET_VM_TEST_TOOLS="$tools" python3 -B -m unittest discover -s tests -p test_linux_vm.py -v
```

The first command skips real boots unless ROCKET_VM_TEST_TOOLS is set. The
second explicitly boots both the passing and intentionally failing guests.

Package pins are from Debian trixie 13.8 main amd64, InRelease dated 21 November
2026, verified with the Debian archive keyring and sqv. The authenticated
Packages.xz SHA-256 was
`be3d7d96a040eda0505c1808cccc67f183bbc05dff0842c50f88e6c396557412`.
The backend checks each downloaded .deb against its pinned size and SHA-256
before extraction, then the selected files again at preparation and launch.
No Debian binaries are vendored. A retired mirror URL or digest mismatch must
fail closed; refresh the manifest from signed indexes and rerun actual guest
tests when updating pins.

See [QEMU direct Linux boot](https://www.qemu.org/docs/master/system/linuxboot.html)
and [Linux initramfs format](https://docs.kernel.org/driver-api/early-userspace/buffer-format.html).
