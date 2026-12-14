# Trusted native runner

Use this backend **only** for a foreground application you built or otherwise
trust, with trusted arguments. It runs as the current user, in the caller's
working directory. It is **not a VM, sandbox, or compatibility layer**.
There is no memory, disk, network, or filesystem isolation. Never map an
uploaded manifest's trust flag to the runner; ask the local operator instead.
The caller must independently select and approve the executable and arguments.

## Try it

From the repository root with Python 3.10+ (no third-party packages):

```sh
python3 -m rocket_native capabilities
python3 -m rocket_native run --os linux --trusted --timeout 5 --log-bytes 2048 -- /usr/bin/printf '%s\n' 'Hello, Rocket'
python3 -m rocket_native bench --runs 50
python3 -m unittest discover -s tests -p 'test_native*.py' -v
```

The example uses Linux's native printf if installed at that path. On macOS
or Windows, use the matching OS identifier and an absolute path to a trusted
executable on that machine. Windows supports local .exe paths, not batch files
or UNC names. For a macOS bundle, pass its actual foreground executable, not
the bundle directory. Detaching launchers are not supported. The benchmark is
Linux-only and runs a fixed, local Python print fixture, not caller-supplied code.

```python
from rocket_native import capabilities, run_native

# Obtain 'confirmed' locally. Do not inherit it from an external job.
def launch(executable, args, requested_os, requested_arch, confirmed):
    return run_native(
        [executable, *args], target_os=requested_os, target_arch=requested_arch,
        trusted=confirmed, timeout_s=45, log_bytes=65536,
    )
```

## Cancel a foreground run

For each run, create a fresh `threading.Event` in the local front end. Pass
its bound `is_set` method to the worker, not its current value. Set the event
on Cancel or orderly window shutdown, then let the non-daemon worker finish
before destroying its owner. Do not block the UI thread waiting for a result.

```python
from concurrent.futures import ThreadPoolExecutor
from threading import Event

stop = Event()
with ThreadPoolExecutor(max_workers=1) as pool:
    job = pool.submit(
        run_native, [executable, *args], target_os=requested_os,
        trusted=confirmed, cancel_requested=stop.is_set,
    )
    # A real UI sets this from its Cancel or close callback.
    stop.set()
    result = job.result()
```

The optional local predicate must be fast, non-blocking and return a bool.
It cannot come from app arguments or a job file. A set flag after validation
but before launch yields `status="cancelled", started=false, exit_code=null`
with empty logs. During execution the same status has `started=true`, the
actual child exit code, and the usual bounded streams. If cancellation races
with launch, Rocket checks again during collection. A failing predicate
produces `runner_error` with `cancel_check_failed`, without its exception text.

The first observed terminal result wins. On the same poll, an already observed
exit wins over a deadline; an expired deadline wins over cancellation. After
stopping, Rocket reaps its direct child and finishes draining the pipes. On
POSIX the foreground process group is stopped; Windows stops only the direct
child. Cancellation is a hard stop: use disposable test data. OS-level
blocking process creation, detached services, forced controller termination
and cancellation after the foreground app exits are outside this contract.

The standalone `python -m rocket_native run` front end treats Ctrl+C as a
cancel request, plus SIGTERM and SIGHUP on POSIX. If cancellation wins, the
CLI prints the JSON result and exits with 128 plus the signal number (130 for
Ctrl+C, 143 for SIGTERM, 129 for SIGHUP). A tested app that exits 130 on its
own still reports `exited`, CLI code 1. The library itself installs no signal
handlers. Other front ends must wire the event to their own shutdown lifecycle.

## Contract

- A capability response describes the **current Python host**. Supported OS
  labels: linux, macos, windows. CPU labels: x86_64, x86, arm64, armv7.
  Unknown hosts fail closed. The optional architecture must use the normalized
  spelling. Capability detection is not a binary parser or a proof of app
  compatibility. A wrong target returns a refusal, never a fallback.
- The launch API requires a list or tuple of strings and an absolute executable
  path. No shell expansion; stdin is closed. Only a small set of common platform,
  display, path, temporary-directory, and locale variables is forwarded.
  This reduces accidental variable disclosure, not the privileges of the app.
- Timeout: greater than zero and at most 86,400 seconds. It begins at admission
  but cannot interrupt a blocking OS process creation call. After a timeout the
  POSIX process group is stopped; on Windows only the direct child is stopped.
  Detached services and background descendants are outside the contract.
- Output per stream is 0–1,048,576 raw bytes retained (default 65,536). Extra
  output is drained, not buffered. JSON text uses UTF-8 replacement for invalid
  or split sequences. The observed byte counts refer to raw input. If descendants
  hold pipes open, draining stops after a 250 ms grace period and the incomplete
  streams are marked truncated. Treat all captured output as sensitive, inert
  text, never as terminal instructions or HTML.
- Every result includes backend=native, isolated=false, os, arch, status and
  elapsed_ms. An exited or timed_out result adds exit_code, stdout, stderr,
  stdout_bytes, stderr_bytes, stdout_truncated, stderr_truncated, streams_closed.
  Refusals carry a reason; launch_error and runner_error carry errno if known.
  CLI exit codes: 0 for normal zero exit, 1 for app nonzero or execution errors,
  2 for refusal or bad command syntax, 124 for timeout. Argument parser errors
  are written as usage text on stderr. A successful process exit is not proof
  that a GUI rendered or that a test passed.

## Reading the Linux measurements

A fresh bench command runs 1–100 sequential launches of an isolated-mode
Python interpreter (Python's -I option, **not** OS isolation), skips site
initialization, and checks its output. It reports median and nearest-rank
p95 launch-to-exit milliseconds, and Linux getrusage high-water RSS in KiB for
the controller and the largest waited-for child separately. These maxima may
occur at different times and share pages. Do not add them or infer a total host,
VM, or desktop memory requirement from this smoke test.
