# Manual fixture checks (inactive example)

**Nothing in this change enables Actions.** The [example](examples/rocket-smoke.yml)
is under `docs/`, not in the workflow directory. There are no push, pull-request,
schedule or other automatic triggers. No hosted capacity or included allowance
is assumed. Running these checks locally does not request an Actions runner.

## Reproduce locally first

Use Python 3.10+ in a trusted, reviewed Rocket checkout, not a contributor's
worktree. The policy and contract tests need only the standard library:

```sh
python3 -I -S -B tools/ci/policy.py
python3 -I -S -B tests/test_ci_smoke.py
```

The proofs below execute **only the project's known fixtures**. Passing
`--trusted-fixtures` is explicit consent to that execution. Each proof needs its
corresponding backend in the checkout. Start with the Linux native runner, then
use an already prepared, private, verified Linux VM cache (see `docs/linux-vm.md`) on a
Linux x86-64 host with static GCC support. Replace the absolute cache path for
local use. The proof never fetches dependencies or takes app/VM arguments.

```sh
python3 -I -S -B tools/ci/smoke.py linux-native --trusted-fixtures
python3 -I -S -B tools/ci/smoke.py linux-guest --trusted-fixtures --tools /opt/rocket/staged
```

| Profile | Required proof | Approval variable for later activation |
| --- | --- | --- |
| linux-native | Native runner: exact output for success and exit 17 for the negative control | `ROCKET_LINUX_NATIVE_SHA` |
| linux-guest | Two disposable QEMU TCG boots, no guest NIC, 2,048 MiB configured per boot. Backend validates boot/exit markers and power-down. QEMU exits 0 both times; the known test apps exit 0 then 42. | `ROCKET_LINUX_GUEST_SHA` |
| windows-native | Windows host, native runner and `tools/windows/smoke.py`: six fixed checks including timeout and consent refusal | `ROCKET_WINDOWS_NATIVE_SHA` |
| macos-native | Mac with developer tools, native runner and `rocket_macos.py`: build, locally sign, verify and run the Foundation fixture | `ROCKET_MACOS_NATIVE_SHA` |

On their respective approved hosts, use
`python -I -S -B tools/ci/smoke.py windows-native --trusted-fixtures` or
`python3 -I -S -B tools/ci/smoke.py macos-native --trusted-fixtures`.
A native success does **not** establish VM isolation or cross-OS support.
The guest setting is not a limit on total host RAM. The unit tests simulate
adapter results; they do not certify Windows, macOS or an Actions runner.

The proof CLI prints only a fixed profile and status. Exit **0** means
`passed`; **1** is `failed` (including malformed or contradictory proof);
**2** is `unavailable` (wrong OS or missing prerequisite); **3** is `refused`
(invalid request or missing opt-in). Only 0 passes. In Actions, nonzero exits
would fail the step; a skipped job, an all-skipped workflow or a runner that
never started is **not evidence**. No logs, worktrees, guest serial data,
binaries, credentials or reports are uploaded as artifacts. Use the individual
backend locally to diagnose a mismatch.

## Before any future activation

1. Require separate owner approval for activation and for the selected capacity
   and cost. Verify private-repo minutes, runner availability, spending controls
   and platform requirements first. A timeout is not a cost guarantee. Leave
   the recipe inert and variables unset if any prerequisite is uncertain.
2. Require a protected, reviewed `main`, an existing `rocket-smoke` environment
   restricted to that branch with independent approval and no secrets, and
   policy limiting who can change or run workflows. If these controls are
   unavailable, do not activate. A YAML condition cannot protect a modified
   workflow from an untrusted branch. No fork or PR code should run here.
3. Native labels are standard hosted OS images. The Linux guest instead needs a
   dedicated **single-use** runner in `rocket-disposable` with label
   `rocket-linux-offline-x64`, a read-only staged cache at `/opt/rocket/staged`,
   no privileged host mounts, unrelated secrets or access to private services.
   Restrict its runner group to this exact workflow at `refs/heads/main`; destroy
   it after use. Never use a workstation or a shared, persistent runner.
   Only the guest is offline; checkout and orchestration need GitHub access.
4. Review the recipe, linter, invoked code and pinned [checkout commit](https://github.com/actions/checkout/commit/3d3c42e5aac5ba805825da76410c181273ba90b1)
   together. The sole action uses read-only repository contents, the event SHA
   and no persisted credentials. No dynamic input enters a shell. Any activation
   must be reviewed separately and use an identical copy named
   `.github/workflows/rocket-smoke.yml`; `tools/ci/policy.py --active` checks
   both against the closed recipe (LF or CRLF). This is drift detection, not
   independent authorization or a replacement for review.
5. Authorize only the intended profile by setting its **repository** variable
   above to the full reviewed main SHA. Dispatch that profile on main with the
   explicit approval checkbox. Check that the selected job ran and returned
   `passed`. Clear the variable promptly, including after a skipped or failed run;
   the SHA gate is not one-use. Do not count reruns, unselected profiles or this
   example as success on another OS.

See GitHub's [workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax),
[environment controls](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
and [secure use guidance](https://docs.github.com/en/actions/reference/security/secure-use).
