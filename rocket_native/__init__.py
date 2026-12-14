"""Local, trusted app execution. This backend is NOT a VM or a sandbox."""

from __future__ import annotations

import math
import os
import platform
import select
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

_MAX_LOG = 1_048_576  # Raw bytes per stream. Always drain, even with a zero cap.
_ARCH = {
    "amd64": "x86_64", "x64": "x86_64", "x86_64": "x86_64",
    "aarch64": "arm64", "arm64": "arm64",
    "i386": "x86", "i686": "x86", "x86": "x86",
    "armv7l": "armv7", "armv7": "armv7",
}
_SYSTEM = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}


def capabilities() -> dict:
    """Report this Python host, not guest availability or hardware virtualization."""
    system = _SYSTEM.get(platform.system(), "unknown")
    arch = _ARCH.get(platform.machine().lower(), "unknown")
    return {
        "backend": "native", "isolated": False, "os": system, "arch": arch,
        "available": system != "unknown" and arch != "unknown",
        "max_log_bytes_per_stream": _MAX_LOG,
        "timeout_scope": "child" if os.name == "nt" else "process_group",
    }


def _environment() -> dict[str, str]:
    # Do not forward arbitrary parent variables such as provider credentials.
    allow = {
        "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR", "TERM",
        "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XAUTHORITY",
        "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
    }
    return {key: value for key, value in os.environ.items() if key in allow}


def _next_bytes(stream) -> bytes | None:
    """Bytes, b'' for EOF or None for not ready; never wait for a grandchild."""
    if os.name == "nt":
        # Windows selectors cannot watch process pipes; peek before reading.
        import ctypes
        import msvcrt
        from ctypes import wintypes

        available = wintypes.DWORD()
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
        if not ctypes.windll.kernel32.PeekNamedPipe(
            handle, None, 0, None, ctypes.byref(available), None
        ):
            code = ctypes.GetLastError()
            if code in (109, 232, 233):  # Broken, closing or disconnected.
                return b""
            raise ctypes.WinError(code)
        if not available.value:
            return None
        return stream.read(min(available.value, 65_536))
    return stream.read(65_536)  # Unbuffered, nonblocking FileIO.


def _stop(child: subprocess.Popen) -> None:
    if os.name == "nt":
        child.kill()
    else:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # Exited between our poll and signal.
    child.wait(timeout=2)


class _CancelCheckError(Exception):
    """A local UI's cancellation check failed. Never return its message."""


def _cancelled(check: Callable[[], bool] | None) -> bool:
    if check is None:
        return False
    try:
        answer = check()
    except Exception:
        raise _CancelCheckError from None
    if type(answer) is not bool:
        raise _CancelCheckError
    return answer


def _collect(
    child: subprocess.Popen, deadline: float, limit: int,
    cancel_requested: Callable[[], bool] | None,
) -> dict:
    # Linux pidfds describe this child, not a potentially reused numeric ID.
    # Readiness only: Popen.poll() remains the authority for exit.
    pidfd = None
    if hasattr(os, "pidfd_open") and child.returncode is None:
        try:
            pidfd = os.pidfd_open(child.pid)
        except OSError:
            pass  # Older kernels, denied access, descriptor pressure, or already gone.
    try:
        return _pump(child, deadline, limit, cancel_requested, pidfd)
    finally:
        if pidfd is not None:
            os.close(pidfd)


def _wait(pipes, pending, remaining, pidfd, *, periodic):
    """Wake for pipe data, EOF, or child exit without changing cancellation cadence."""
    if remaining <= 0:
        return
    if os.name == "nt" or not hasattr(select, "poll"):
        time.sleep(min(0.005, remaining))
        return
    # Rebuild only on idle turns. Reaped pidfds and EOF pipes stay readable
    # forever, so neither may be registered for the bounded post-exit drain.
    poller = select.poll()
    for name in pending:
        poller.register(pipes[name], select.POLLIN)
    if pidfd is not None:
        poller.register(pidfd, select.POLLIN)
    delay = min(remaining, 0.005) if periodic else remaining
    poller.poll(math.ceil(delay * 1000))


def _pump(child, deadline, limit, cancel_requested, pidfd):
    pipes = {"stdout": child.stdout, "stderr": child.stderr}
    kept = {name: bytearray() for name in pipes}
    totals = {name: 0 for name in pipes}
    pending = set(pipes)
    status = "exited"
    drain_until = None
    if os.name != "nt":
        for pipe in pipes.values():
            os.set_blocking(pipe.fileno(), False)

    while True:
        # Observe completion first. Never signal an already reaped group:
        # its numeric ID could belong to another job by then.
        if child.poll() is None:
            if time.monotonic() >= deadline:
                status = "timed_out"
                _stop(child)
            elif _cancelled(cancel_requested):
                status = "cancelled"
                _stop(child)
        if child.returncode is not None and drain_until is None:
            drain_until = time.monotonic() + 0.25

        # One chunk per stream per turn keeps stderr and the clock responsive.
        received = False
        for name in tuple(pending):
            chunk = _next_bytes(pipes[name])
            if chunk is None:
                continue
            if not chunk:
                pending.remove(name)
                continue
            totals[name] += len(chunk)
            kept[name].extend(chunk[: limit - len(kept[name])])
            received = True

        if drain_until is not None and (not pending or time.monotonic() >= drain_until):
            break
        if not received:
            if drain_until is not None:
                _wait(pipes, pending, drain_until - time.monotonic(), None, periodic=False)
            else:
                # Without an exit notification, a grandchild holding pipes open
                # must not hide the direct child's exit. Callbacks also need ticks.
                _wait(pipes, pending, deadline - time.monotonic(), pidfd,
                      periodic=pidfd is None or cancel_requested is not None)

    info = {
        "status": status,
        "exit_code": child.returncode,
        "streams_closed": not pending,
    }
    if status == "cancelled":
        info["started"] = True
    for name in pipes:
        info[name] = kept[name].decode("utf-8", errors="replace")
        info[name + "_bytes"] = totals[name]
        info[name + "_truncated"] = totals[name] > limit or name in pending
    return info


def run_native(
    argv: list[str] | tuple[str, ...],
    *,
    target_os: str,
    trusted: bool = False,
    target_arch: str | None = None,
    timeout_s: float = 30,
    log_bytes: int = 65_536,
    cancel_requested: Callable[[], bool] | None = None,
) -> dict:
    """Run a trusted foreground app. For cancellation pass a local Event.is_set."""
    host = capabilities()
    start = time.monotonic()

    def result(status: str, **details) -> dict:
        return {
            "backend": "native", "isolated": False,
            "os": host["os"], "arch": host["arch"],
            "status": status, "elapsed_ms": round((time.monotonic() - start) * 1000, 3),
            **details,
        }

    if trusted is not True:
        return result("refused", reason="trust_required")
    if not host["available"]:
        return result("refused", reason="unsupported_host")
    if target_os != host["os"]:
        return result("refused", reason="os_mismatch")
    if target_arch is not None and target_arch != host["arch"]:
        return result("refused", reason="arch_mismatch")
    if (
        type(timeout_s) not in (int, float) or not 0 < timeout_s <= 86_400
        or not math.isfinite(timeout_s)
        or type(log_bytes) is not int or not 0 <= log_bytes <= _MAX_LOG
    ):
        return result("refused", reason="invalid_limits")
    if not isinstance(argv, (list, tuple)) or not argv:
        return result("refused", reason="invalid_argv")
    if cancel_requested is not None and not callable(cancel_requested):
        return result("refused", reason="invalid_cancel_check")
    args = tuple(argv)
    if any(not isinstance(arg, str) or "\0" in arg for arg in args):
        return result("refused", reason="invalid_argv")
    program = Path(args[0])
    if not program.is_absolute():
        return result("refused", reason="absolute_path_required")
    # Windows may execute batch files using the shell despite shell=False.
    if os.name == "nt" and (program.suffix.lower() != ".exe" or program.drive.startswith("\\\\")):
        return result("refused", reason="local_exe_required")
    if os.name != "nt" and program.suffix.lower() in {".bat", ".cmd", ".exe"}:
        return result("refused", reason="unsupported_format")
    try:
        if not program.is_file():
            return result("refused", reason="not_a_file")
        if _cancelled(cancel_requested):
            return result(
                "cancelled", started=False, exit_code=None, streams_closed=True,
                stdout="", stderr="", stdout_bytes=0, stderr_bytes=0,
                stdout_truncated=False, stderr_truncated=False,
            )
        child = subprocess.Popen(
            args, shell=False, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
            env=_environment(), start_new_session=os.name != "nt",
        )
    except _CancelCheckError:
        return result("runner_error", reason="cancel_check_failed")
    except (OSError, ValueError) as exc:
        return result("launch_error", errno=getattr(exc, "errno", None))

    try:
        return result(**_collect(child, start + timeout_s, log_bytes, cancel_requested))
    except _CancelCheckError:
        return result("runner_error", reason="cancel_check_failed")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return result("runner_error", errno=getattr(exc, "errno", None))
    finally:
        try:
            if child.poll() is None:
                _stop(child)
        finally:
            child.stdout.close()
            child.stderr.close()
