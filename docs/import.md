# Identify a build without running it

Use Python 3.10+ from a reviewed Rocket checkout. Select **one static build
you own** in a trusted local directory. Use the actual file, not a shortcut.

```console
python -B -m rocket_import "/absolute/path/My App.app"
python -B -m rocket_import --json "/absolute/path/example"
python -B -m rocket_import "C:\builds\Example.exe"
```

The human output explains the selection. For an ordinary Linux x86-64
executable, the second command can print:

```json
{"arch": "x86_64", "kind": "linux-elf", "launched": false, "reason": "elf_headers", "status": "candidate"}
```

| Status | Exit | What to do |
| --- | --- | --- |
| `candidate` | 0 | Review the build's real target and requirements. **Not** permission to run it. |
| `unknown` | 1 | The name or bounded header was inconclusive. Check your build output. |
| `unsupported` | 1 | Select the actual built application, not a package, library or unrelated folder. |
| `unavailable` | 2 | Check the absolute local path, its type and read access. Usage errors also exit 2. |

For a file picker, call `rocket_import.classify(path)` for the same dictionary
and `rocket_import.describe(result)` for a short explanation. Only display it;
never use these hints to set trust, pick a runner or start a job. This module
does not change the desktop or runner's admission rules.

## What the labels mean

- `linux-elf`: a possible Linux program, not an OS guarantee. A little-endian
  [ELF header](https://gabi.xinuos.com/elf/02-eheader.html) may leave the
  [ABI unspecified](https://gabi.xinuos.com/elf/b-osabi.html). This check
  accepts unspecified and GNU ABI tags and looks for an entry point and
  a loadable segment. Shared-object format also needs an
  [interpreter segment](https://gabi.xinuos.com/elf/07-pheader.html) to be
  a candidate. Static PIEs may therefore be unknown; some shared objects may
  still look like apps. No interpreter is opened.
- `windows-exe`: an `.exe` with [PE headers](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format)
  indicating a GUI or console image, not a DLL. A self-extracting installer
  can have the same headers. Rocket does not try to run it to find out.
- `macos-app`: a named `.app` **directory** only. No contents are opened.
  If you have the optional macOS adapter on Linux or macOS, use
  `python -B -m rocket_macos inspect "/absolute/path/My App.app"` separately
  to check the bundle metadata and architecture slices without launching.
- `arch` is a **header hint** (`x86`, `x86_64`, `arm64`) or JSON `null`.
  No guessing the host CPU, a particular 32-bit Arm version, a managed PE's
  runtime architecture, or a bundle's slices. No signature, permission,
  dependency or complete binary validation is performed.

The reader checks metadata first. Known installer and archive suffixes
(including MSI, MSIX, DMG, PKG, DEB, RPM, AppImage, ZIP and compressed tar)
are opaque and skipped without opening the file. Other regular files get
at most one 4,096-byte read, with no seeks past it. A renamed package may
still be read as bytes; nothing is unpacked, imported as code, installed,
launched, uploaded or modified. Very large headers can return `unknown`.

Only use local files in stable, trusted directories. The reader rejects
explicit share paths, final links and special files but cannot attest to
ancestor directories, mounted or mapped drives, aliases, or concurrent
changes. It is not a sandbox or a scanner for untrusted downloads.

```console
python -B -W error -m unittest discover -s tests -p test_rocket_import.py -v
```
