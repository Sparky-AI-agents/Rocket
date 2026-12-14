# Platform contract

Rocket provides one interface to run and inspect trusted app smoke tests. It selects a compatible runner. It does not emulate an arbitrary OS or promise that every app will start.

| Target | First target to prove | Scope and memory |
| --- | --- | --- |
| Linux | Native CLI smoke test, then a disposable Linux VM with a known image | Benchmark a small headless guest at 2048 MiB of configured guest RAM; report host-side overhead separately. |
| Windows | Native smoke test on a compatible Windows runner, then an optional configured guest | Windows 11 alone requires at least 4 GB. GUI testing needs an interactive Windows session. |
| macOS | Native smoke test on a Mac runner, then a configured Apple Virtualization guest | Use supported Apple hardware and Apple-supplied OS images. Check Intel and Apple Silicon compatibility independently. |

## Launch contract

- Start with explicit OS and architecture plus a trusted test command. A missing or incompatible runner produces a clear result, never a silent fallback.
- Label native execution, a VM, and an unavailable backend distinctly. Native execution has normal user permissions and is not isolation.
- Keep console logs bounded and set a deadline. Capture command start, final outcome, exit code, and elapsed time without persisting credentials.
- VM testing uses disposable guest state, no host credential or home-directory passthrough, and explicit network and file-sharing controls. Verify those controls before advertising isolation.
- CLI, GUI app launch, GUI interaction, and installer support are separate evidence levels. Drivers, games, signing bypasses, and unknown executables are outside the initial scope.

## Evidence bar

Record exact OS, architecture, backend, fixture, configured guest or job memory, measurement method and repetitions. Test success, expected failure, no compatible runner and timeout. Turn prospective support into a verified claim only after a real execution in that environment; mocks count as contract checks. Never use a lower process RSS measurement to claim the whole guest or host used that amount.

References: [Microsoft Windows 11 requirements](https://learn.microsoft.com/en-us/windows/whats-new/windows-11-requirements), [Apple's macOS virtualization guide](https://developer.apple.com/documentation/virtualization/running-macos-in-a-virtual-machine-on-apple-silicon).
