# Rocket Desktop developer tools

For the normal .exe or .dmg picker, start python -m rocket_desktop with no
arguments. This guide explains the opt-in developer tools instead.

**Native app** runs your trusted build directly. **Linux VM** runs only the
bundled, offline test program in a fresh guest. The modes never fall back to
each other, and switching clears native permission and the visible result.

## Native app

The [trusted native runner](native.md) runs one foreground
program on this computer as the current user. It is **not an isolated VM**, a
remote command service or a way to run Windows binaries on Linux. The system
row reports the current host only. Incompatible targets are unavailable.

### Start and run a native test

From the repository root, use a desktop session and Python 3.10 or newer
with Tk installed:

```console
python -m rocket_desktop --advanced
```

1. Select **Load example**. It fills the fields with the current Python
   executable and a small print command; it does not run anything.
2. Choose **Review inputs** to inspect each exact string, including empty
   arguments. No shell expansion or command-line splitting is performed.
3. Confirm trust for this one invocation, then choose **Run test** or press
   F5. Expect `Rocket ready!` on stdout, an exit code of 0 and a duration.
4. For your own trusted build, select **Browse** or enter the full path of
   its executable. On macOS select the executable, not a .app folder.
   Windows requires a local .exe. Supply a JSON string array, for example
   `["--label", "two words", ""]`. Blank or `[]` supplies no arguments.
   Choose a whole-number limit of 1–300 seconds. The combined path and
   arguments are limited to 16,384 characters. Control characters are rejected.

Browse clears previously supplied arguments. Editing a field or starting a
run clears consent. Ctrl+O opens Browse, Ctrl+I opens Review inputs, and
Ctrl+Enter starts a confirmed run. Use Command on macOS. Tab moves between
controls, Space activates the focused button or checkbox, and Escape closes
the review dialog.

### Scope of the native result

The window remains responsive during execution. Wait for the run or its
deadline before closing Rocket. As in the [native runner](native.md), process
creation itself may block, and Windows timeouts stop the direct child, not a
detached application tree. Do not use launchers that exit and leave another
process behind.

An exit code of zero means the foreground process exited normally. It does
not prove that a GUI appeared or that a test passed. The window shows only
the latest result and retains at most 32 KiB of raw output per stream.
Truncation is marked, and control sequences are displayed as inert text.
Rocket Desktop writes no log file. Treat inputs and captured output as
sensitive: do not use secrets, untrusted programs or downloaded commands.
A native process can access local files and the network under your account.

## Linux VM

This mode requires the optional `rocket_linux_vm` package on Linux x86_64.
If the package is missing or the machine is incompatible, its button is
disabled. Native app testing stays available. No tools are downloaded or
installed from this window.

1. Follow the VM backend’s `docs/linux-vm.md` instructions to prepare a
   local tool cache, then start `python -m rocket_desktop --advanced`.
2. Select **Linux VM**, then **Browse** (Ctrl+O) and choose the already
   prepared cache. A check uses only the backend’s verified components.
3. Choose 256, 512, 1024 or 2048 MiB of guest RAM and a VM time limit of
   1–120 seconds. The limit covers QEMU, not the preceding preparation.
4. Select **Run VM check** or press F5. The app verifies the tools, builds
   the known diagnostic, boots a disposable guest and displays its result.
   Do not close the window until the run or its time limit completes.

There are no user executables, command arguments, network interfaces, or
shared directories in this guest. It is a diagnostic, not a general-purpose
sandbox. A run only passes after a verified guest result and shutdown, not
just a successful emulator exit. A missing tool, timeout, or incomplete
result is never retried on the host. The result must be for this exact Linux
fixture and requested memory profile, with integer guest and emulator exits,
a valid duration and consistent guest-visible RAM. The same evidence checks
apply to the CLI reporter. A missing or inconsistent completion is shown as an
error without a green result or a zero-exit badge.

**Guest exit** belongs to the test program, not QEMU. **Boot to exit**
excludes preparation. Configured guest RAM, guest-visible RAM and sampled
peak QEMU resident memory are different measurements. None demonstrates a
whole-host RAM limit or the performance of arbitrary GUI apps. The latest
serial text is shown in memory only.

## Verification

```console
python -m unittest discover -s tests -p "test_desktop*.py" -v
```

Without a graphical session or Tk, the widget test class is skipped; the
input contract tests and native smoke fixture still run. For full coverage
run the command in a graphical session or a configured virtual display.

Set `ROCKET_VM_TEST_TOOLS` to a prepared cache when running that test command
to exercise an actual 2048 MiB Linux guest from the window. Without that
explicit opt-in, the live VM acceptance case is skipped.
