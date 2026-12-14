# Windows: inspect a host and verify the native runner

Use a trusted local checkout containing the Rocket native runner and a local
CPython 3.10+ installation. This is a read-only preflight and an optional
**native** console smoke test. It neither installs Windows features nor boots,
provisions or licenses a VM. Do not disable PowerShell execution policy or
change your Windows permissions to run it.

## 1. Read what Windows reports

From the repository root, in Windows PowerShell or PowerShell on Windows:

```powershell
.\tools\windows\rocket-windows.ps1
```

This mode does not require Python. It queries only local Windows edition,
build, architecture, physical memory, processor virtualization facts and
Sandbox/Hyper-V feature states. The DISM query's
[`-Online`](https://learn.microsoft.com/en-us/powershell/module/dism/get-windowsoptionalfeature)
means the currently running Windows installation. Missing permissions,
modules or facts may yield `unknown`, null, or an empty processor list. A
hypervisor may mask hardware flags. An enabled feature does **not** establish
VM availability or entitlement; `guestVerified` and `licenseChecked` remain
false. An exit of 0 in this mode just means the query finished.

## 2. Test the current Windows machine

Review the fixture first. Supply the full path to your trusted local Python
executable, not a launcher alias or a mapped drive. The following is an example:

```powershell
.\tools\windows\rocket-windows.ps1 -RunTrustedFixture -Python 'C:\Python312\python.exe'
$LASTEXITCODE
```

Or run the Python fixture directly from a trusted checkout and interpreter:

```powershell
& 'C:\Python312\python.exe' -I -S -B .\tools\windows\smoke.py --run-trusted-fixture
```

The test uses the current interpreter as a fixed foreground app. It checks
the real `python -m rocket_native` CLI for refusal without consent, a mismatched
OS, successful child OS identification, a nonzero child exit, both output
caps and a direct-child timeout. It accepts no app path or job manifest.
Native execution uses your account, not a security boundary. No GUI rendering,
installer compatibility, descendant process cleanup or VM memory guarantee
is tested.

A native pass requires a JSON result with `status: passed`, OS `windows`, all
six case names and exit 0. Exit 1 indicates a check or runtime failure, and
exit 2 is refusal or unsupported host. Record the tested commit and the
result's Windows build, architecture and Python version. To check a separate
guest, run this same procedure **inside** an approved, already-provisioned
guest. The native result alone cannot distinguish a guest from its host.

## Before planning an optional VM

- [Windows 11 guest requirements](https://learn.microsoft.com/en-us/windows/whats-new/windows-11-requirements#virtual-machine-support):
  a generation 2 Hyper-V guest needs at least 4 GB RAM, 64 GB disk and two
  virtual processors, plus Secure Boot and a virtual TPM. Check the host
  processor requirements too. A 2 GB guest is outside this Windows 11 target.
- [Hyper-V hosts](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/host-hardware-requirements):
  check edition, 64-bit processor, SLAT, firmware virtualization and memory
  for every guest **and** the host. A host minimum is not a guest budget.
- [Windows Sandbox eligibility](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/)
  and [prerequisites](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-install):
  Home is unsupported. Check AMD64 or supported ARM64, firmware virtualization,
  at least two cores, 4 GB host RAM and 1 GB free disk. Microsoft recommends
  8 GB host RAM. An empty Sandbox is not a provisioned Rocket runner.
- Check the deployment's actual Windows license and applicable
  [Microsoft terms](https://www.microsoft.com/licensing/terms/product/WindowsDesktopOperatingSystem/all).
  Do not assume a host license covers separate guests or remote access.
  This checkout contains no operating system, installation media or product key.
