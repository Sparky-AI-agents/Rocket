# Rocket

Choose a trusted Windows `.exe` or macOS `.dmg`. Rocket reviews the file
before any launch. It does not install software, download a runner, or
automatically retry on another host.

```sh
python -m rocket_desktop
```

Run from this checkout in a graphical session with Python 3.10+ and Tk.
For the extracted Linux source preview, verify the supplied SHA-256 and
the included `SHA256SUMS`, then start `python3 -I -B rocket_preview.py`.

- **Windows:** Select a reviewed local, matching-architecture native
  `.exe`, review its SHA-256, then confirm trust and choose **Open app**.
  It runs as your account, not in an isolated VM. Rocket reports process
  creation, not whether a window appeared.
- **macOS:** Select a trusted disk image, confirm it before listing apps,
  then choose the specific app and confirm again. Rocket mounts read-only,
  checks the pinned image and the selected app against macOS security
  policy, and asks macOS to open it. Close the app so Rocket can eject
  the image. Package-only DMGs are not supported.
- **Linux:** The [optional Wine test](docs/wine.md) is limited to reviewed,
  standalone Win64 GUI builds. It uses a private display, not an
  interactive desktop. Linux cannot launch a Mac app from a `.dmg`.

These are limited execution paths, not a guarantee that every file will
run. Native Windows/macOS launch paths have not been verified on this
Linux cloud.

The previous [developer tools](docs/desktop.md) are still available through
`python -m rocket_desktop --advanced` (or `rocket_preview.py advanced`).
The separate `rocket_preview.py cli` interface is unchanged.
