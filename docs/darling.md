# Check a Mac app's CPU match on Linux

Run from a trusted Rocket **source checkout**, not the smaller Linux preview archive.
These commands inspect names and metadata only:

```sh
python3 -B -m rocket_darling doctor
python3 -B -m rocket_darling doctor --app "/absolute/path/My App.app" --trust-local-build
```

The second command is only for a **static local build you trust**. The flag
authorizes reading bundle metadata, **not launching**. Rocket reuses the
[Mac bundle inspector](macos.md) to compare the build's 64-bit architecture
families with this Linux host. It omits paths, bundle IDs and executable names
from the report. A matching family does not verify a signature, dependencies,
deployment target, instruction-set extensions or framework compatibility.

## Read the report

- `darling_not_found`: no launcher found in `/usr/bin` or `/usr/local/bin`.
  To check just one nonstandard location use `--runtime-dir /absolute/path/to/bin`.
  The doctor checks for a regular executable named `darling` there, not on
  `PATH`. A final symlink does not qualify. Discovery does not authenticate it.
- `matching_slice_required`: this profile considers only matching x86-64 or
  arm64 slices, even if another Darling configuration offers emulation.
- `candidate` (exit 0): a launcher name was found in a tool-only check.
  **This is not an execution pass**. Missing prerequisites return `unavailable`;
  invalid arguments or metadata return `refused` (both exit 2).
- `app_signature_not_verified`: a matching build and launcher were found, but
  this Linux check cannot validate Apple signatures. Rocket reports the
  architecture match and refuses admission (exit 2), even for your own build.

[Darling](https://www.darlinghq.org/) translates macOS programs on Linux.
[Compatibility varies](https://github.com/darlinghq/darling#introduction)
by program and framework. A translation layer is neither macOS in a VM nor
a security boundary. This doctor does not create a prefix, invoke Darling,
verify code signatures or grant any app execution. It has no `run` command.
Neither a launcher nor a header proves a CLI launch, a rendered window, or
interactive behavior. A separately authorized [native Mac window test](native-gui-proof.md)
is distinct evidence; Rocket never schedules one as a fallback.
