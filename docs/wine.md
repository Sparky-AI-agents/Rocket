# Win64 smoke tests on Linux (experimental)

This is an **opt-in compatibility test**, not Windows, a VM, an interactive
remote desktop, or a way to run untrusted programs. It starts one trusted
foreground GUI build on a disposable virtual X display. There is no default
route from a manifest, the desktop UI, or the normal native runner. Use an
unprivileged test account on a dedicated machine and a reviewed full checkout;
Linux source preview 2 includes the reviewed helper and fixture sources, but not Wine.

## What you need

The initial profile targets Debian 13 x86-64 with Python 3.10+, the distro's
[Wine64 loader](https://packages.debian.org/trixie/amd64/wine64/filelist),
[Xvfb, xvfb-run and xauth](https://manpages.debian.org/trixie/xvfb/xvfb-run.1.en.html),
xkbcomp, fonts, and [bubblewrap](https://github.com/containers/bubblewrap).
The machine must permit unprivileged user, network, IPC, UTS and PID
namespaces. Start in the checkout root:

```sh
python3 -B -m rocket_wine doctor
```

This lists missing programs without running them. A `candidate` result is an
inventory match, **not** proof that namespaces or Wine work. Nothing is
installed or downloaded. If the runner blocks these prerequisites, use an
already-equipped test machine. Do not remove the namespace requirements.

## Try the reference window

Review [WindowProbe.c](../tools/wine/WindowProbe.c) and the build helper.
The helper uses either MinGW-w64 GCC, or x86-64 GCC with GNU ld's i386pep
support and LLVM lld-link, all from a trusted local toolchain. It prints the
SHA-256 of the fresh build. It will not run it or replace an existing file.

```sh
out="$(mktemp -d)" &&
  pin="$(sh tools/wine/build_fixture.sh "$out")" &&
  python3 -B -m rocket_wine run --app "$out/WindowProbe.exe" --sha256 "$pin" \
    --trust-local-build --expect-window-probe --repeats 3 --timeout 90
```

The Win32 fixture creates a top-level window on the private display, verifies
its onscreen bounds and visibility, waits 350 ms, then checks that destruction
succeeded. Only the expected ordered receipt with a fresh per-launch token
plus a zero Wine exit counts as `passed` with `window_receipt: true`. This is
the reviewed fixture's self-report, not a screenshot or independent
attestation. A compiled PE, a mock, or a missing runtime proves no window.

## Your own test build

For a reviewed, locally built standalone x86-64 GUI executable, pass its
absolute path and the known SHA-256 from that build; omit
`--expect-window-probe`. Do not derive consent from a job or upload. A plain
zero exit is `exited`, **not** window or application success. Apps needing
manual interaction may simply time out on the invisible display. No installer,
additional DLLs, app arguments, games, drivers, managed CLR apps or unknown
downloads. File headers identify candidates and cannot rule out an installer
disguised as an app. Select only your own self-contained builds.

Rocket stages only the verified bytes (regular owner file, not a link,
no group/other writes, at most 64 MiB). The command has a fresh temporary
home, Wine prefix, display, synthetic account files and separate network
namespace. It needs read-only access to distro programs, libraries, data,
fonts and alternatives, not a personal home, host display or project tree.
No shared prefix survives the job. These precautions are not a security
guarantee, RAM cap or proof of Windows compatibility. App output is discarded;
the driver returns bounded structured results only.

The 1–120 second deadline covers launch and all 1–10 repeats together.
`controller_elapsed_ms` includes namespace and virtual display startup and
teardown, not initial input verification. `cold_ms` measures the first Wine
start to exit, including initial prefix setup. `warm_ms` gives each subsequent
start to exit in the same prefix. Both include the test app's work, including
the fixture's intentional delay. Compare equivalent workloads, never infer
a speedup from missing data. Exit codes: 0 candidate/normal exit/probe pass,
1 launch or test failure, 2 refused/unavailable, 124 timeout.

Run the non-executing contract suite with
`python3 -B -m unittest discover -s tests -p 'test_wine.py'`.
