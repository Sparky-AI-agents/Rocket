# Verifying a Rocket build

Start with the [Linux quick start](../README.md). Use a local account on an already authorized machine. Record the source revision or ZIP SHA-256, host OS and CPU, Python version, and which tests actually ran. Two ZIPs with the same filename can contain different extensions.

The ZIP includes source, tests and a launcher. It does **not** provide Python, a display, a compiler, QEMU, a kernel or a prepared VM cache. The desktop and `cli list` never fetch them. The steps below use the verified extracted directory and the same shell throughout.

## 1. Prepare the optional Linux VM

The tested host is Debian 13 amd64 with GCC, static libc development files, `dpkg-deb`, an executable temporary filesystem and the needed QEMU runtime libraries. Allow at least 300 MiB of temporary storage for extraction. This backend uses software emulation with one virtual CPU. KVM is not required.

Use an existing, verified cache if you have one. Otherwise pick a **new** directory under your account. Set the variable for the rest of this guide:

```sh
tools="$HOME/.rocket-linux-test-v1"
```

For an existing cache, skip to `cli list` below. For a new cache, choose **one** method:

- **Offline:** Set the shell variable `packages` to the absolute path of a directory containing the exact Debian package filenames listed in `rocket_linux_vm/debian.json`, then run:

  ```sh
  python3 -B -m rocket_linux_vm prepare --tools "$tools" --packages "$packages"
  ```

- **Manual download:** Only if you approve fetching the pinned Debian packages over HTTPS and have `curl`, run:

  ```sh
  python3 -B -m rocket_linux_vm prepare --tools "$tools" --download
  ```

Expect `status: prepared`. Preparation verifies package sizes and hashes before extraction, checks the selected files and refuses to replace an existing directory. It does not install system packages. If a pin fails, stop and check the approved package set. Do not bypass the digest check.

```sh
python3 -I -B rocket_preview.py cli list --tools "$tools"
```

Find `qemu-tcg` with `available: true` and `tools_verified: true`. **`boot_tested: false` is expected** here. This checks prerequisites, not compilation or boot. Missing tools or a failed VM never trigger a native retry.

## 2. Check one pass and one deliberate failure

The first app writes and checks 8 MiB. Both runs boot a fresh Linux guest without a network interface, host share, persistent disk or graphical desktop. The second run intentionally returns a nonzero result.

```sh
python3 -I -B rocket_preview.py cli run --backend qemu-tcg --os linux \
  --arch x86_64 --tools "$tools" --fixture pass --ram-mib 2048
```

```sh
rc=0
python3 -I -B rocket_preview.py cli run --backend qemu-tcg --os linux \
  --arch x86_64 --tools "$tools" --fixture fail --ram-mib 256 || rc=$?
printf 'Rocket exit: %s\n' "$rc"
```

Match the JSON **and** the command exit. In both cases expect `backend: qemu-tcg` and `mode: fixture_vm`.

| `detail.fixture` | Rocket exit | `status` | `app_exit_code` and `detail.guest_exit_code` | `detail.qemu_exit_code` |
| --- | ---: | --- | ---: | ---: |
| `pass` | 0 | `passed` | 0 | 0 |
| `fail` | 1 | `failed` | 42 | 0 |

Inspect `detail.serial_log`: `ROCKET_BOOT`, `ROCKET_APP` and `ROCKET_EXIT` must carry the same run ID in that order, followed by `Power down`. A clean QEMU exit alone would wrongly pass the second test. Rocket exit 2 means a refusal, unavailable runner or no reliable result. Exit 124 means a runner timeout. Neither is the expected failure.

To check the interactive path, open Rocket Desktop, select **Linux VM → Browse**, choose the prepared cache, choose **2048** under **Guest RAM (MiB)** and press **F5**. Look for **VM check passed**, guest exit 0 and the shutdown evidence. This tests the built-in passing fixture only.

## 3. Check the optional archive app

Some builds include only `pass` and `fail`. Check the direct VM command's available fixtures:

```sh
python3 -B -m rocket_linux_vm smoke --help
```

If `archive` is absent, record **not included** and skip to step 4. To run this check, use a verified build containing the archive extension, with zlib headers and a static `libz.a` on the host. This test uses the direct VM CLI, not the desktop or the preview dispatcher.

```sh
python3 -B -m rocket_linux_vm smoke --tools "$tools" --fixture archive --ram-mib 2048
```

Read fields at the **top level** for this command. Expect exit 0, `status: passed`, `fixture: archive`, guest and QEMU exits 0, `archive_source_bytes: 2097152`, `archive_crc32: e7c8e9b5` and `archive_cleaned: true`. The app restores the gzip data, compares every byte and removes its files. Compressed size may vary. This is a memory-backed guest filesystem, not a host disk benchmark.

## 4. Decide what the evidence supports

Run the included tests with a display, Tk and a verified tool cache. The second variable opts in to archive boots only if the corresponding tests exist.

```sh
ROCKET_VM_TEST_TOOLS="$tools" ROCKET_ARCHIVE_VM_TEST_TOOLS="$tools" \
  python3 -B -m unittest discover -s tests -v
```

- Check the names and counts, not just `OK`. Require real guest boots, the intentional failure and a live desktop run for those claims. Zero tests, mocked results, missing cases or skips leave the corresponding claim unverified.
- Check native consent: repeat the trusted `printf` example **without** `--trusted`. Expect exit 2, `status: refused`, `reason: trust_required` and no app exit. A native success confirms only the foreground process and its observed behavior.
- Report `configured_guest_mib` separately from guest-visible `guest_ram_kib` and `qemu_sampled_peak_rss_kib`. The latter samples one host process and can miss peaks. Do not add those figures or infer a 2 GiB host budget. `boot_to_exit_ms` excludes tool staging and compilation.
- Keep raw output private. Record the fixture, host or guest, requested RAM, expected and actual status, exit codes, test counts, skips and unresolved gaps. Block the affected claim on contradictory evidence or a missing result. Rerun after changing the build.

### Windows and macOS remain unverified

These checks require a **separate trusted checkout** with the matching adapter and native runner. They are not part of the Linux ZIP. Use an already authorized host of the right OS. Do not provision a VM, enable features or weaken execution policy for this check.

- **Windows:** Follow `docs/windows-smoke.md`. Review `tools/windows/rocket-windows.ps1`, then run its `-RunTrustedFixture` option with `-Python` set to the full path of an approved local interpreter. Require exit 0, `status: passed`, `os: windows` and all six cases: consent refusal, wrong platform, success, failure, both streams and timeout. Host inventory alone does not count.
- **macOS:** Follow `docs/macos.md` on a Mac with Apple developer tools. Run `python3 -B -m rocket_macos smoke --trusted-fixture`. Require exit 0, `status: passed`, `scope: native_bundle_fixture` and `rocket-macos-bundle-ok` in `runner.stdout`. Bundle inspection or a positive capability probe does not count.

Even a passing native test on either host establishes neither GUI compatibility nor a VM boot. To claim a guest result, independently verify the approved guest environment and repeat the fixture inside it. To claim an interactive app works, observe its window and exercise the intended workflow.
