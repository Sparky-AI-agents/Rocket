# Rocket

Rocket runs a trusted app on your computer and shows its output, exit code and duration. The Linux preview can also boot a disposable Linux VM for a built-in test. **Native apps run as you**, with access to your files and network. Use only programs and arguments you have reviewed.

## What works today

| Test | Where it runs | What we verified |
| --- | --- | --- |
| Native CLI | Linux x86-64 host | A trusted foreground process starts, prints the expected text and exits. No VM. |
| Rocket Desktop | Linux host with Tk and a display | The tester window opens. Its controls run the native example and a Linux VM check. A child process exiting 0 does not prove that its own window worked. |
| Memory check | Debian 13 x86-64 host → Linux guest via QEMU TCG | A console app checks 8 MiB, then the guest shuts down. The CLI also detects an intentional failure. |
| Archive check | Linux guest, direct VM CLI in builds with the archive extension | A second app compresses, restores and checks a 2 MiB file. Check the build before running it. |
| Windows and macOS | Separate native test recipes on matching hosts | **Untested on either OS.** No Windows or Mac VM in this preview. |

Rocket does not run arbitrary apps inside the guest or combine three operating systems in one VM. **2,048 MiB is a guest RAM setting**, not a limit for the host, Rocket and all running apps.

## Try the Linux preview

Use a regular Linux x86-64 account with Python 3.10+, `unzip` and `sha256sum`. Start with a trusted `Rocket-linux-preview-v2.zip` and its matching `.sha256` file in a new, otherwise empty folder. This is a **source preview**, not an installer. A checkout containing only this guide is not the runnable bundle.

Compare the digest in the checksum file with the one supplied separately by the build owner. Then run:

```sh
sha256sum -c Rocket-linux-preview-v2.zip.sha256 &&
  unzip -q Rocket-linux-preview-v2.zip &&
  cd Rocket-linux-preview-v2 &&
  sha256sum -c SHA256SUMS
```

**Stop on any error.** Checksums detect changed files, not who sent them. Stay in the extracted directory. Inspect available runners, then try the example only if you trust the system `/usr/bin/printf` and these arguments:

```sh
python3 -I -B rocket_preview.py cli list
python3 -I -B rocket_preview.py cli compatibility
python3 -I -B rocket_preview.py cli run --backend native --os linux \
  --arch x86_64 --trusted -- /usr/bin/printf '%s\n' 'Rocket ready!'
```

Expect `status: passed`, `app_exit_code: 0` and `Rocket ready!` in `detail.stdout`. The VM can say `tools_not_configured` on first use. You do not need VM tools for the native example.

### Prefer the desktop?

With Tk and a graphical session, run:

```sh
python3 -I -B rocket_preview.py desktop
```

Choose **Native app → Load example → Review inputs**. Close the review, check **I trust this app and its arguments**, then press **F5**. Look for `Rocket ready!` and exit 0. For your own trusted foreground build, use **Browse**, enter the arguments as a JSON array of strings, review and confirm again. Test the app's visible behavior yourself.

[Prepare the optional VM, check both guest apps and verify a release](docs/release-readiness.md)
