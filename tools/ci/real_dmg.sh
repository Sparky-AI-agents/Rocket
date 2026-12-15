#!/usr/bin/env bash
# One reviewed Mac app, one disposable GitHub-hosted Linux VM. No local install.
set -euo pipefail
[[ $# == 0 && ${GITHUB_ACTIONS:-} == true && ${ROCKET_RUNNER_KIND:-} == github-hosted &&
   ${RUNNER_OS:-} == Linux && ${RUNNER_ARCH:-} == X64 && $(uname -m) == x86_64 &&
   ${GITHUB_EVENT_NAME:-} == push && ${GITHUB_REPOSITORY:-} == Sparky-AI-agents/Rocket && ${GITHUB_REF:-} == refs/heads/dot/rocket-linux-real-apps-public && $EUID != 0 ]] || {
  echo "Requires a manually approved GitHub-hosted x64 Linux runner" >&2
  exit 2
}
out="$PWD/artifacts/dmg"
mkdir -p "$out"
fail_at() {
  printf '{"status":"failed","phase":"%s","window_verified":false}\n' "$1" > "$out/report.json"
}
fail_at ubuntu_packages
sudo -n timeout 80s apt-get -q update
sudo -n timeout 100s apt-get -qy --no-install-recommends install \
  7zip xvfb xauth python3-xlib python3-pil ca-certificates curl xz-utils \
  fonts-dejavu-core libfontconfig1 libfreetype6 libgif7 libjpeg-turbo8 \
  libgl1 libgl1-mesa-dri libgles2 libegl1 libtiff6 libpng16-16t64 \
  libx11-6 libxext6 libxcursor1 libxi6 libxrandr2 libxkbfile1 libxkbcommon0 \
  libpulse0 libpipewire-0.3-0t64 libwayland-client0 libwayland-cursor0 libwayland-egl1

fail_at stage
# Only runner-owned, read-only Rocket code enters the disposable account.
work=$(mktemp -d /tmp/rocket-dmg.XXXXXXXX)
chmod 711 "$work"
# FileFinder needs to read the staged helper directory; the parent and HOME stay isolated.
install -d -m 755 "$work/code"
install -m 644 tools/ci/real_dmg.py rocket_macos.py rocket_open_dmg.py "$work/code/"
install -D -m 644 rocket_native/__init__.py "$work/code/rocket_native/__init__.py"
sudo -n install -d -m 700 -o nobody -g nogroup "$work/session"
cd "$work"
# No checkout token, CI secrets, user's display, app-supplied commands, or sudo
# rights in the guest account. This is a trusted-app probe, not a sandbox.
run=(sudo -n -u nobody -- env -i PATH=/usr/bin:/bin LANG=C.UTF-8 USER=nobody LOGNAME=nobody
     HOME="$work/session" LIBGL_ALWAYS_SOFTWARE=1 setpriv --no-new-privs)
fail_at display_or_timeout
code=0
"${run[@]}" timeout --kill-after=5s 345s xvfb-run -a -s '-screen 0 1440x900x24 -nolisten tcp' \
  /usr/bin/python3 -IB "$work/code/real_dmg.py" || code=$?
# No bundle, user home or raw guest logs in artifacts, even on failure.
for name in report.json window.png; do
  if "${run[@]}" test -s "session/$name" && ! "${run[@]}" test -L "session/$name"; then
    "${run[@]}" head -c 6000000 "session/$name" > "$out/$name"
  fi
done
[[ $code == 0 && -s "$out/window.png" ]] || exit 1
/usr/bin/python3 -I -B -c 'import json,sys; r=json.load(open(sys.argv[1])); sys.exit(0 if r.get("window_verified") is True and r.get("status")=="passed" else 1)' "$out/report.json"
