# Regression checks for the extracted Rocket Linux preview

Run this **from the checkout**, pointing at a freshly extracted, trusted
source preview. Verify the ZIP against the separately supplied digest first.
The inner manifest checks bytes, not the publisher. Keep the checkout, tool
cache and extracted folder separate.

```sh
preview=/path/to/Rocket-linux-preview-v1
python3 -I -B tools/check_preview.py "$preview"

# Optional: exercise real Tk widgets and boot the offline fixture.
python3 -I -B tools/check_preview.py "$preview" --desktop --tools /path/to/prepared-cache
```

Use unprivileged Linux x86-64 and Python 3.10+. No test framework, network,
installer, automatic download or hosted runner is required.

- The first command checks the CLI, native runs and VM refusal paths. It
  prints explicit skips for the display and live guest.
- `--desktop` requires Tk and a working X display. For a headless machine
  with Xvfb installed, prefix the command with `xvfb-run -a`. If your
  local display uses an authority file under your home directory, set
  `XAUTHORITY` to its absolute path first. The checks use a temporary home.
- `--tools` opts in to real QEMU TCG runs. Follow the extracted preview's
  `docs/linux-vm.md` for the separate cache, compiler and host requirements.
  The test does not prepare or repair a cache.
- Add `--expect-vm-timeout` with `--tools` **only if** a normal diagnostic
  takes longer than one second on this host. It asserts a real one-second
  QEMU deadline, independent of preparation. The native timeout always runs.

## What must be true

The CLI checks start the packaged `rocket_preview.py cli` in a new
interpreter from outside the package. Exit codes here belong to this
**dispatcher**, not to `python -m rocket_native` or to QEMU.

| Case | CLI result | Desktop result when exercised |
| --- | --- | --- |
| No target / no program / no native consent | refused, 2 | F5 without consent does not start a run |
| Windows or macOS requested on this Linux host | unavailable, 2 | Not a guest compatibility test |
| Empty non-executable file | error, 2 | Not exercised |
| Native print | passed, 0; app 0 | Exited normally; GUI rendering not checked |
| Native app returns 124 itself | failed, 1; app 124 | Nonzero exit |
| Native or optional guest deadline | timed_out, 124; no app exit | Time limit reached / VM time limit reached |
| VM cache missing or empty | unavailable, 2 | No path disables the button; empty folder is unavailable |
| Native command supplied to VM | refused, 2 | No such VM control |
| Fixed pass diagnostic | passed, 0; guest 0, QEMU 0 | VM check passed |
| Fixed intentional failure | failed, 1; guest 42, QEMU 0 | No fail selector in the desktop |
| Exit marker withheld in a private copy | error, 2; no app exit, QEMU 0 | VM check incomplete |

The desktop checks instantiate the extracted `Desktop` window, invoke its
widgets, send F5 and run the real worker and Tk event loop. They also check
that edits, runs and mode changes invalidate consent and that switching
modes clears old output. They do not automate an OS file chooser.

All runs use a scratch copy of the verified file set. Only the final negative
control renames the fixed guest's serial exit marker in that copy; the
app and normal shutdown are unchanged. This deliberately simulates missing
proof, not a spontaneous failure in the shipped package. The script restores
that source, compares the file sets and hashes, and checks for leftover
runner scratch. Use the script as a separate process, not an imported helper.

A native run is an ordinary, **unisolated** foreground process with the user's
permissions. A successful guest run covers one built-in offline Linux console
diagnostic only. Preflight is not a boot. The 2,048 MiB and 256 MiB settings
are guest allocations, not total host memory measurements.
