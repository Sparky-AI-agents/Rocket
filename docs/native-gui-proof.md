# Verify a real native window, not just a build

This proof accepts only two source-controlled fixtures. On the matching host
it compiles a small local app, launches the executable through Rocket's
`run_native` and requires two ordered window lifecycle markers bound to that
launch, closed output pipes, and a zero process exit. Each test briefly takes
focus on an interactive desktop. The app closes itself; Rocket also imposes a
12-second app deadline. It runs as the current user, **not in isolation**.

Use only an already-approved, signed-in test desktop with CPython 3.10+ and a
trusted checkout. Review the fixtures first. Do not run this from a service,
locked desktop, shared personal session, third-party PR, or machine with secrets.
No additional software, license or hosted runner is requested by this proof.

## Local test commands for the matching machine

- **Windows x64:** a local .NET Framework 4.x desktop installation including
  Framework64's `csc.exe` and WinForms. Run
  `python -I -S -B tools/gui/prove.py windows --trusted-fixture`. The probe is
  a Windows GUI-subsystem .exe. It rejects session 0 and noninteractive mode,
  checks the visible form and screen intersect at [Shown](https://learn.microsoft.com/en-us/dotnet/api/system.windows.forms.form.shown),
  then reports closure after the timer.
- **macOS Intel or Apple silicon:** an existing active Apple developer directory
  with Swift, the macOS SDK and signing tools. Run
  `python3 -I -S -B tools/gui/prove.py macos --trusted-fixture`.
  Rocket creates and ad hoc signs a local .app, verifies its metadata and
  architecture with `rocket_macos.inspect_app`, and starts its foreground
  executable. The [AppKit window](https://developer.apple.com/documentation/appkit/nswindow)
  must become key, onscreen and unoccluded before closing. No installer,
  Launch Services or signing bypass is involved.

The result is one JSON line. Require exit 0, `window_verified: true`,
`nonce_matched: true`, two events in order, the correct OS and architecture,
and `vm_verified: false`. Exit 1 means failed proof, 2 is unavailable, and
3 is refusal. No generated binaries, screenshots, environment dumps or raw
application output are retained. This is evidence of an actual native window
lifecycle, not pixel comparison, human observation, universal app compatibility,
a VM boot, or a 2 GB memory result. A failed or skipped job proves none of it.

## Existing self-hosted runners only

[The manual example](examples/rocket-gui-proof.yml) is outside the active
workflow directory. No dispatch happens by adding it here. Its custom labels
`rocket-windows-gui` and `rocket-macos-gui` are **proposals**, not a claim
that matching hardware is connected. Default OS labels are required too.
Never replace the self-hosted selector with a hosted fallback.

Before activation, a repository owner must verify each runner's identity,
interactive access and existing capacity, review the exact checkout action and
fixture code, restrict runner and workflow access to this private repository,
protect main and configure a protected `rocket-gui-proof` environment with
reviewers. The repository-level variable `ROCKET_GUI_REVIEWED_SHA` must name
the reviewed full main commit. One manual dispatch selects one existing
runner and requires explicit approval. No extra secrets are passed to the app.
GitHub's [runner context](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#runner-context)
is a routing check, not a cryptographic attestation. A queued job may still
wait for hardware beyond the five-minute execution cap; cancel it if the
approved runner is offline. Only accept actual proof JSON tied to that run's
revision. No window result exists until each specific system runs the test.
