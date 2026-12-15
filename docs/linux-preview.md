# Rocket Linux source preview 3

This preview combines the desktop, native runner, dispatcher and optional
Linux diagnostic in a single source ZIP. It is not an installer or a standalone
binary. Python 3.10+ is required. No packages are installed and no VM tools
are downloaded when building the ZIP, opening the desktop, or listing runners.
The release name identifies the preview layout, not an OS release.

## Run the preview

Use an unprivileged Linux account. Obtain the ZIP from a trusted source,
compare its SHA-256 with the separately supplied build digest and extract
it into a fresh directory. From inside `Rocket-linux-preview-v3`:

```sh
sha256sum -c SHA256SUMS
python3 -I -B rocket_preview.py --version
python3 -I -B rocket_preview.py cli list
python3 -I -B rocket_preview.py cli compatibility
python3 -I -B rocket_preview.py desktop   # .exe/.dmg picker
python3 -I -B rocket_preview.py advanced  # legacy tester and Linux VM diagnostics
```

The checksum list detects missing or changed files, **not** malicious additions
or publisher identity. Keep the extracted tree separate from user apps. The
launcher also works via its absolute path from another directory; it preserves
the caller's working directory and passes CLI arguments literally.

- **Desktop:** Use Python with Tk and a graphical session. Choose **Load
  example**, review the arguments, confirm trust, then **Run test**. Expect
  `Rocket ready!` and exit 0. See [desktop controls](desktop.md).
- **Native CLI:** On a Linux x86-64 host with the trusted system printf
  executable at this path, try the command below. The process runs under
  your account with access to files and the network. This is not isolation.

```sh
python3 -I -B rocket_preview.py cli run --backend native --os linux \
  --arch x86_64 --trusted -- /usr/bin/printf '%s\n' 'Rocket ready!'
```

- **Linux VM:** No boot tools, disk images or guest kernel are bundled.
  Start with a prepared cache on a compatible Debian 13 x86-64 host (GCC
  and static libc development files required). See [VM setup](linux-vm.md)
  for the separate, explicit preparation step using local packages or a
  requested download. The following command does not prepare or fetch tools.

```sh
python3 -I -B rocket_preview.py cli run --backend qemu-tcg --os linux \
  --arch x86_64 --tools "$HOME/.rocket-linux-test-v1" --fixture pass --ram-mib 2048
```

In VM mode the desktop and launcher run only fixed, offline diagnostics.
The direct VM CLI can also run the fixed gzip exercise when that source and
its static zlib dependency are available. To test a trusted static executable
you built, use the [separate opt-in CLI](linux-vm.md#run-your-own-trusted-static-linux-build).
The configured guest RAM is not a whole-machine memory limit. A zero emulator
exit alone is not proof of a passing guest app. No Windows or macOS guest or
host support is claimed for this preview. See [dispatcher results](dispatch.md) and [native limits](native.md).

## Build and verify

A trusted integrated checkout needs the native runner, Linux VM diagnostic,
desktop launcher with Linux VM mode and the dispatcher, including their
source tests. The packer refuses incomplete inputs rather than silently
shipping a subset. In the checkout or in the extracted preview itself:

```sh
python3 -I -B tools/package_preview.py --out dist
python3 -B -m unittest discover -s tests -p 'test_package_preview.py' -v
```

Use a fresh output directory. The build prints the ZIP digest. It uses an
explicit source list, sorted paths, fixed timestamps, regular files and
uncompressed entries for reproducibility. It includes the root MIT license,
launcher, guides, source tests, guest C source and package hash manifest,
not built tools, downloaded packages, caches, screenshots or app data.
If present, the bundle also includes the shared result checker, its guide,
the fixed gzip fixture, and source tests for those features, native cancellation
and explicit VM preparation. Check SHA256SUMS to confirm which tests are
present before relying on a filtered test command: zero tests proves nothing.
Review allowlisted source text before distributing it: an allowlist is not
a secret scanner. The code and tests do not require new runner capacity.

## Windows and Mac prerequisites

Open **Compatibility** on the desktop or run the compatibility command above. Wine [can test fixed Windows GUI developer builds](wine.md) when local prerequisites exist; Darling here is [Mac metadata inspection only](darling.md). A detected tool is a candidate, not a passed app. The checker never launches programs or provisions resources.
