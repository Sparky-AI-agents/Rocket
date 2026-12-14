"""Verify the complete manual-only workflow against a closed, reviewable recipe."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = "docs/examples/rocket-smoke.yml"
ACTIVE = ".github/workflows/rocket-smoke.yml"
CHECKOUT = "3d3c42e5aac5ba805825da76410c181273ba90b1"  # actions/checkout v7.0.1
PROFILES = {
    "linux-native": "ubuntu-24.04",
    "linux-guest": "{group: rocket-disposable, labels: rocket-linux-offline-x64}",
    "windows-native": "windows-2025",
    "macos-native": "macos-15",
}


def template():
    """No user-supplied values enter runner selection, command lines or checkout."""
    body = """# INERT EXAMPLE. Review docs/ci.md before considering activation.
name: Rocket manual fixture proof
"on":
  workflow_dispatch:
    inputs:
      profile:
        description: Approved proof
        type: choice
        required: true
        options: [linux-native, linux-guest, windows-native, macos-native]
      approved:
        description: Confirm reviewed SHA, fixture trust and capacity approval
        type: boolean
        required: true
        default: false
permissions:
  contents: read
concurrency:
  group: rocket-manual-smoke
  cancel-in-progress: false
jobs:
"""
    for profile, runner in PROFILES.items():
        job = profile.replace("-", "_")
        python = "python" if profile == "windows-native" else "python3"
        tools = " --tools /opt/rocket/staged" if profile == "linux-guest" else ""
        body += f"""  {job}:
    if: >-
      github.event_name == 'workflow_dispatch' &&
      github.repository == 'Sparky-AI-agents/Rocket' && github.event.repository.private &&
      github.ref == 'refs/heads/main' && github.ref_protected &&
      inputs.approved && inputs.profile == '{profile}' &&
      vars.ROCKET_{job.upper()}_SHA == github.sha
    environment: rocket-smoke
    runs-on: {runner}
    timeout-minutes: 6
    steps:
      - uses: actions/checkout@{CHECKOUT}
        with:
          ref: ${{{{ github.sha }}}}
          persist-credentials: false
          fetch-depth: 1
          submodules: false
          lfs: false
      - run: {python} -I -S -B tools/ci/policy.py --active
      - run: {python} -I -S -B tools/ci/smoke.py {profile} --trusted-fixtures{tools}
"""
    return body.encode("ascii")


def matches(path):
    # A permissive YAML parser could ignore a duplicate key or additional document.
    expected = template()
    try:
        if path.is_symlink() or not path.is_file():
            return False
        with path.open("rb") as stream:
            data = stream.read(2 * len(expected) + 1)
        return data in (expected, expected.replace(b"\n", b"\r\n"))
    except OSError:
        return False


def main(args):
    if args not in ([], ["--active"]):
        return 2
    ok = matches(ROOT / EXAMPLE)
    if args:
        ok = ok and matches(ROOT / ACTIVE)
    print("rocket-smoke policy: " + ("matched" if ok else "rejected"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
