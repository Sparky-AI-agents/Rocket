# Rocket local dispatch

One CLI, two explicit routes. Run these commands from a trusted Rocket checkout
with Python 3.10+. No server, access token or cloud account is needed.

| Route | Scope |
| --- | --- |
| `native` | A trusted foreground executable on the current host OS and CPU. **No isolation.** |
| `qemu-tcg` | One built-in pass or fail application in a disposable Linux x86-64 VM on a Linux x86-64 host. No arbitrary app or VM flags. |

No Windows or macOS guest is included. A native host identity is not a guarantee
of app compatibility. No failed or unsupported request is sent to another backend.

## Inspect and run

```sh
python3 -m rocket list
python3 -m rocket run --backend native --os linux --arch x86_64 \
    --trusted -- /usr/bin/printf '%s\n' 'Hello Rocket'
```

The first command lists local identity and readiness. Missing modules or an
unconfigured guest appear as unavailable, not silently provisioned. The second
command is a Linux example. Replace the target with the listed native pair
and use an absolute executable path. The operator must approve the exact
program and inputs. Never derive `--trusted` from a file or remote request.
All words after `--` are literal app arguments, not Rocket options. Use
`--log-bytes N` before `--` to cap each native stream at 0–1,048,576 bytes.
See [native limits](native.md) for child process and filesystem semantics.

For the Linux guest, first stage the pinned tools as described in
[Linux VM preparation](linux-vm.md). The dispatcher only uses a local directory;
neither listing nor running downloads anything.

```sh
tools="$HOME/.rocket-linux-test-v1"
python3 -m rocket list --tools "$tools"
python3 -m rocket run --backend qemu-tcg --os linux --arch x86_64 \
    --tools "$tools" --fixture pass --ram-mib 2048
python3 -m rocket run --backend qemu-tcg --os linux --arch x86_64 \
    --tools "$tools" --fixture fail --ram-mib 256
```

The last example intentionally returns 1. A successful QEMU exit is not an
app pass. Listing checks compiler presence and stages the pinned files to
verify their bytes without launching QEMU. It is a preflight, **not** a boot
test. On launch, the backend repeats verification, compiles the fixed fixture
and checks serial evidence from the guest. Guest RAM (256, 512, 1024, or 2048
MiB, default 2048) is not a host memory cap. These are small console fixtures,
not desktop performance tests.

## Result contract

Each command prints one JSON object with `schema: "rocket.local.v1"` and a
`status`. `--help` prints text instead. Check the status as well as the exit.

| CLI exit | Status | Meaning |
| --- | --- | --- |
| 0 | listed | Inventory collected; individual backends can be unavailable. |
| 0 | passed | Native program exited zero, or the fixed VM pass fixture was verified. |
| 1 | failed | App exited nonzero; see `app_exit_code`. |
| 2 | refused, unavailable, cancelled, error | Invalid request, incompatible/unconfigured target, or no reliable app result. |
| 124 | timed_out | Runner deadline expired. An app that itself exits 124 is a failure (CLI exit 1). |

A parsed run includes `backend`, `mode`, `os`, `arch`, `reason`,
`app_exit_code` (null without a completed app), and `detail` (backend report
or null). Usage errors return `refused` with `reason: "invalid_arguments"`.
Treat output as sensitive plain text, not display markup. The `--timeout`
option is an integer from 1–120 seconds, default 30. It applies to the native
runner or QEMU itself, not guest compilation or VM preparation.

## Result evidence

A native `passed` status means **process exit zero only**. It does not prove
that a window rendered, that an app behaved correctly, or that it was isolated.
A VM completion requires integer guest and emulator exits, QEMU zero, matching
fixture and guest memory, valid guest-visible RAM and elapsed time. Missing or
conflicting evidence returns an error with no raw detail. A cancelled process
is never a completed app, even if it raced to exit zero.

The normal CLI can include sensitive logs. For metadata only, use
`python3 -m rocket_report < run.json` on one complete run record, not an
extracted `detail`. It emits validated fields without commands or logs and
labels native runs as host processes. A successful report command means the
evidence is consistent, not that the application passed.

## Tests

```sh
python3 -B -m unittest discover -s tests -p test_dispatch.py -v
ROCKET_VM_TEST_TOOLS="$tools" python3 -B -m unittest discover -s tests -p test_dispatch.py -v
```

The first command skips real VM boots unless the environment variable is set;
the second requires the prepared cache and exercises both VM outcomes. Native
process tests skip if no compatible native backend is installed.
