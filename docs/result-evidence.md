# Share a small result, not a transcript

From a trusted Rocket checkout, pipe one raw local run or a matching
`rocket.local.v1` dispatch record into the standard-library CLI (Python 3.10+):

```sh
python3 -m rocket_report < run.json
```

Exit **0 means a valid summary**, not a successful test. Exit 2 with
`invalid_evidence` means there is no trustworthy summary. The CLI reads one
UTF-8 JSON document, up to 16 MiB. It runs no application, fetches nothing
and writes only stdout. Duplicate fields, non-finite numbers,
integer tokens over 21 characters and inconsistent envelopes are rejected. If the dispatcher rejected a result, never extract the nested detail
to get around that decision. Inventory and pre-dispatch refusals with no raw
runner evidence are not runs.

Use `rocket_report.project(raw)` for direct runner records or
`rocket_report.summarize(result)` for either input type. Both return a fresh,
allowlisted `rocket.summary.v1` dictionary or raise a generic `ValueError`.
These fields may still be sensitive. Ask the operator before retaining or
sharing them. Do not send raw results, tracebacks, commands, logs or paths.

- Common: schema, mode, backend, OS, architecture, runner status, duration in
  milliseconds and exit code if available. No free-form fields are copied.
- Native: `host_process`, `isolated: false`. A status of `exited` and code 0
  records the process exit only. It proves neither GUI behavior nor isolation.
  Cancellation or timeout can carry a process exit without implying completion.
- Guest: `fixture_vm`, configured guest MiB, fixture and QEMU code. Exit code
  refers to the **guest app**, never the emulator. A completed run requires
  real integer exits, QEMU 0, a known fixture, a consistent guest status and
  plausible guest-reported memory for the configuration. A fail fixture that
  unexpectedly exits zero is an error, not a pass. Archive success additionally
  requires the expected sizes, fixed CRC32 and cleanup evidence. An unsupported
  profile is not upgraded to a successful result.

This validates consistency, **not authenticity**. The VM runner, not this
reporter, checks guest serial markers at launch. The reporter does not replay
the run, attest a machine, prove app correctness or enforce a host memory cap.

```sh
python3 -B -m unittest discover -s tests -p test_report.py -v
```
