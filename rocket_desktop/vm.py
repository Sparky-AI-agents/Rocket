"""Small, opt-in desktop adapter for the bundled Linux diagnostic only."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path

from rocket_report import project
from . import safe_text

RAM_CHOICES = ("256", "512", "1024", "2048")


def vm_available(host: dict) -> bool:
    """Check the platform and optional module, not the user's filesystem."""
    return bool(host.get("available") and host.get("os") == "linux"
                and host.get("arch") == "x86_64" and find_spec("rocket_linux_vm"))


@dataclass(frozen=True)
class GuestCheck:
    tools: Path
    ram_mib: int
    seconds: int

    def execute(self) -> dict:
        # Import and verify tools in the worker, never on the Tk event loop.
        try:
            from rocket_linux_vm import run_smoke
        except (ImportError, OSError, ValueError):
            return {"status": "unavailable", "reason": "backend_not_ready"}
        result = run_smoke(self.tools, fixture="pass", ram_mib=self.ram_mib,
                           timeout_s=self.seconds)
        return checked_guest(result, self)


def checked_guest(result, request=None):
    """Only the requested Linux diagnostic and RAM profile can complete."""
    if result == {"status": "unavailable", "reason": "backend_not_ready"}:
        return result  # The optional backend did not load, so no runner record exists.
    try:
        evidence = project(result)
    except ValueError:
        return {"status": "boot_error"}
    if evidence["backend"] != "qemu-tcg":
        return {"status": "boot_error"}
    if evidence["status"] in ("passed", "failed"):
        if evidence["fixture"] != "pass" or (
                request and evidence["configured_guest_mib"] != request.ram_mib):
            return {"status": "boot_error"}
    return result


def prepare_guest(host: dict, tools: str, ram_mib: str, timeout: str) -> GuestCheck:
    if not vm_available(host):
        raise ValueError("Install the VM backend on a Linux x86_64 host first.")
    if (not tools or len(tools) > 4096 or safe_text(tools) != tools
            or "\n" in tools or "\t" in tools or not Path(tools).is_absolute()):
        raise ValueError("Choose the full path to a prepared tools folder.")
    if ram_mib not in RAM_CHOICES:
        raise ValueError("Choose a supported guest memory size.")
    if (not timeout.isascii() or not timeout.isdigit()
            or len(timeout) > 3 or not 1 <= int(timeout) <= 120):
        raise ValueError("Set a VM time limit from 1 to 120 seconds.")
    return GuestCheck(Path(tools), int(ram_mib), int(timeout))


def guest_summary(result: dict) -> tuple[str, str, bool]:
    """Emulator exit zero by itself never counts as an app pass."""
    result = checked_guest(result)
    status = result.get("status")
    if status == "passed":
        return "VM check passed", "Linux booted, the bundled app passed and the VM shut down.", True
    if status == "timed_out":
        return "VM time limit reached", "QEMU was stopped. The guest result is unknown.", False
    if status == "failed":
        return "Guest app failed", "The bundled test returned a nonzero exit code.", False
    if status == "log_overflow":
        return "Serial limit reached", "The VM was stopped after 32 KiB of output.", False
    if status in {"refused", "unavailable"}:
        reason = result.get("reason")
        explanation = {
            "missing_or_invalid_tools": "Select an intact, prepared Rocket tools folder.",
            "fixture_compile_failed": "The app could not be built. Check GCC and static libc.",
            "linux_amd64_required": "Use a Linux x86_64 host for this check.",
            "unsupported_profile": "Check the guest memory and VM time limit.",
            "backend_not_ready": "Check the optional VM backend installation.",
        }.get(reason if type(reason) is str else None, "Check the tools directory and host dependencies.")
        return "VM unavailable", explanation, False
    return "VM check incomplete", "No verified guest result. Nothing was retried natively.", False


def guest_output(result: dict) -> str:
    """Distinguish allocated guest RAM, guest-visible RAM and emulator RSS."""
    def kib(name):
        n = result.get(name)
        return f"{n:,} KiB" if type(n) is int and n >= 0 else "Not measured"

    ram = result.get("configured_guest_mib")
    return "\n".join([
        f"Configured RAM   {str(ram) + ' MiB' if ram is not None else '—'}",
        f"Guest-visible    {kib('guest_ram_kib')}",
        f"QEMU peak RSS*   {kib('qemu_sampled_peak_rss_kib')}",
        f"QEMU exit        {result.get('qemu_exit_code', '—')}",
        "",
        "* Sampled process only, not host total.",
        "",
        "SERIAL OUTPUT",
        safe_text(result.get("serial_log", "")) or "No serial output.",
    ])
