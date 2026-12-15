#!/usr/bin/env bash
# Private, approved, disposable GitHub-hosted Linux runners only.
set -euo pipefail
[[ $# == 0 && ${GITHUB_ACTIONS:-} == true && ${ROCKET_RUNNER_KIND:-} == github-hosted &&
   ${GITHUB_REPOSITORY:-} == Sparky-AI-agents/Rocket && ${GITHUB_EVENT_NAME:-} == push &&
   ${RUNNER_OS:-} == Linux && ${RUNNER_ARCH:-} == X64 && ${GITHUB_REF:-} == refs/heads/dot/rocket-linux-real-apps-public ]] ||
  { echo 'Not an approved Rocket Linux workflow.' >&2; exit 2; }
umask 077
mkdir -p artifacts
mkdir artifacts/exe
printf '{"status":"failed","stage":"install dependencies","window_verified":false}\n' > artifacts/exe/report.json
sudo -n apt-get -o Acquire::Retries=1 -q update
sudo -n apt-get -o Acquire::Retries=1 -qy --no-install-recommends install \
  wine64 wine fonts-wine fonts-dejavu-core bubblewrap xvfb xauth x11-xkb-utils xdotool \
  python3-pil ca-certificates curl
/usr/bin/python3 -I -S -B tools/ci/real_exe.py
