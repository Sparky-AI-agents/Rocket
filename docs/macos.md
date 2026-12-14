# Rocket on macOS: inspect first, then test a known fixture

Requires Python 3.10+ and `rocket_native`. This adapter does **not** create a
macOS VM, install apps, open arbitrary bundles, or enable cross-OS execution.

On Linux, the [Darling doctor](darling.md) separately checks for a local
translation command and a matching CPU family without starting either program.

## Inspect an app without launching it

On macOS or Linux, give the absolute path of a **trusted, static local build**:

```sh
python3 -m rocket_macos inspect "/absolute/path/My App.app"
```

The result is JSON: bundle ID, entry name, available architecture families,
and `launched: false`. The inspector uses the bundle's
[CFBundleExecutable](https://developer.apple.com/documentation/bundleresources/information-property-list/cfbundleexecutable)
rather than guessing from the folder name. The expected format is a standard
`APPL` bundle with a plist no larger than 1 MiB. The executable must be a
single file below `Contents/MacOS`. Links from the selected bundle through the
inspected paths, files with multiple hard links, missing execution bits, and
unsupported headers are rejected. Select the actual bundle, not a Finder alias.

The reader recognizes 64-bit Intel and Apple silicon executable headers and
modern universal slice tables. This is a constrained **metadata** check, not
code signature verification, dependency resolution, minimum OS detection,
or a trust decision. It does not establish that a bundle will run. For a
second check on a Mac, use Apple's
[universal binary guidance](https://developer.apple.com/documentation/apple-silicon/building-a-universal-macos-binary).
Do not use it as an uploader or a parser for untrusted packages.

## Try one native launch on a compatible Mac

Use a Mac with active Apple developer tools. An explicit flag opts in:

```sh
python3 -m rocket_macos smoke --trusted-fixture
```

Rocket builds **its own fixed** Foundation program as a temporary
`Rocket Smoke.app` for the current process architecture. It applies Apple's
[local ad hoc signature](https://developer.apple.com/documentation/xcode/embedding-a-helper-tool-in-a-sandboxed-app)
only to that generated test bundle, checks its signature and metadata, and
runs the bundle's executable through `rocket_native.run_native`. It needs no
signing certificate, developer account, signing key or password. No bundle
path is accepted by this command. The temporary directory is discarded at exit.

A pass requires both a zero exit and the expected output marker, emitted
only when Foundation sees the correct bundle ID. Native execution has the
current user's privileges. This is not a sandbox, a Gatekeeper assessment,
a distribution signature, notarization, a Launch Services test or evidence
that a GUI rendered. No translation runtime is installed or requested.
Inspect command output as data, not instructions. Exit codes: 0 for a
completed report or passing smoke, 1 for failure, 2 for refusal or bad usage.

## Check the host separately from guest support

```sh
python3 -m rocket_macos capabilities
```

The native section always describes the **current** host. A Linux result
does not mean macOS support. For the macOS guest path, use a native arm64
process on an Apple silicon Mac running macOS 12 or later. With Apple
developer tools, this command queries
[VZVirtualMachine.isSupported](https://developer.apple.com/documentation/virtualization/vzvirtualmachine/issupported)
via the Swift toolchain. Compiling the small probe may populate normal tool
caches. An unavailable probe yields JSON `null`, not a negative host claim.

Even a positive host result leaves `vm_backend: "unavailable"` and
`guest_verified: false`. A future host app must have the
[virtualization entitlement](https://developer.apple.com/documentation/virtualization/adding-the-virtualization-entitlement-to-your-project),
use [supported Apple hardware and macOS media](https://developer.apple.com/documentation/virtualization/running-macos-in-a-virtual-machine-on-apple-silicon),
and verify the [selected image's configuration requirements](https://developer.apple.com/documentation/virtualization/installing-macos-on-a-virtual-machine).
Do not promise a 2 GiB Mac guest: respect the image's
[minimum supported memory](https://developer.apple.com/documentation/virtualization/vzmacosconfigurationrequirements/minimumsupportedmemorysize)
and measure host overhead separately.

## Regression check

```sh
python3 -B -W error::ResourceWarning -m unittest discover -s tests -p test_macos.py -v
```

These unit and CLI tests use inert headers and mocks for Mac-only operations.
They never opt a Mac into a real build. To verify native execution use
the explicit smoke command above on an authorized Mac and record its OS,
architecture and JSON result separately.
