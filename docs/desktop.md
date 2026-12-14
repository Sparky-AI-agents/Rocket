# Rocket Desktop

A manual front end to the **trusted native runner**. It runs one foreground
program on this computer as the current user. It is **not an isolated VM**, a
remote command service or a way to run Windows binaries on Linux. The system
row reports the current host only. Incompatible targets are unavailable.

## Start and run a test

From the repository root, use a desktop session and Python 3.10 or newer
with Tk installed:

```console
python -m rocket_desktop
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

## Scope of the result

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

## Verification

```console
python -m unittest discover -s tests -p test_desktop.py -v
```

Without a graphical session or Tk, the widget test class is skipped; the
input contract tests and native smoke fixture still run. For full coverage
run the command in a graphical session or a configured virtual display.
