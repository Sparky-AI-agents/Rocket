# Inspecting a Rocket job without running it

From the repository root, use Python 3.10 or newer:

```console
python -m rocket_manifest job.json
python -m unittest discover -s tests -p test_manifest.py -v
```

Save one of the JSON examples below to `job.json`. The validator reads only
the operator-selected job file. It does not open the target app, start a VM,
test whether a runner is installed, download anything or submit jobs. Exit 0
means valid *metadata*, not a verified app or a successful test. Invalid
manifests return 2. Results omit input paths, arbitrary key names and arguments.

## Version 1

A local foreground program with a literal argument vector:

```json
{
  "version": 1,
  "backend": "native",
  "os": "linux",
  "arch": "x86_64",
  "argv": ["/opt/demo/app", "--label", "two words", ""],
  "timeout_s": 30,
  "log_bytes": 8192
}
```

One of Rocket's two built-in Linux VM smoke cases:

```json
{
  "version": 1,
  "backend": "qemu-tcg",
  "os": "linux",
  "arch": "x86_64",
  "fixture": "pass",
  "ram_mib": 2048,
  "timeout_s": 30,
  "log_bytes": 32768
}
```

All shown fields are mandatory. There are no extra keys, trust flags, runner
paths, shell options, environment variables, URLs as executable targets or
automatic defaults. The [JSON Schema](job-v1.schema.json) is for editor hints.
The Python reader is authoritative: validation of an already-decoded JSON
object cannot catch duplicate keys, byte limits or number spellings.

- UTF-8, at most 65,536 bytes, one JSON object, no byte-order mark, no duplicate
  keys. Numbers are unsigned integer tokens only, never booleans, fractions,
  exponents or non-finite values. Property names and values are case sensitive.
- Native OS/architecture: Linux accepts x86_64, x86, arm64 or armv7; Windows
  accepts x86_64, x86 or arm64; macOS accepts x86_64 or arm64. The OS strings
  are `linux`, `windows`, `macos`. These labels do **not** guarantee support.
- Native `argv` is 1–128 strings, at most 16,384 Unicode code points combined.
  No control or formatting characters, unpaired surrogates, line or paragraph
  separators. The first string is an absolute local executable path in the
  target's notation, not a download or a command line. Windows requires a
  drive-qualified .exe. Other arguments preserve spaces and empty strings;
  there is no interpolation, splitting, quoting, or interpretation.
- Native: 1–120 seconds; 0–1,048,576 raw bytes retained per stream.
  Linux VM: 1–120 seconds for QEMU, exactly 32,768 bytes for the combined
  serial stream. Guest RAM is 256, 512, 1024 or 2048 MiB, not host usage.
  The VM accepts **only** `pass` and `fail` fixture names. The failing fixture
  intentionally exits nonzero. Neither profile authorizes a workload.

## Integration

```python
from rocket_manifest import ManifestError, NativeJob, load_manifest

try:
    job = load_manifest("job.json")  # or parse_manifest(utf8_bytes)
except ManifestError as error:
    print("invalid_manifest", error.code, error.field_name)
else:
    print("valid_manifest", job.backend, job.os, job.arch)
    if isinstance(job, NativeJob):
        print("Operator review required for", len(job.argv), "literal strings")
```

Both profiles are frozen values. A `NativeJob` has an immutable `argv` tuple;
a `LinuxSmokeJob` has `fixture` and `ram_mib`. Both expose `version`, `os`,
`arch`, `backend`, `timeout_s` and `log_bytes`. Import only through the two
validation functions, not by directly instantiating the dataclasses.

**Admission is separate.** Match the exact triple of backend, OS and architecture.
If no eligible runner exists, return unavailable rather than invalid metadata
or falling back to native execution. For a native test, display every literal
string, path and limit, and collect a fresh local trust decision for that
specific immutable job. Recheck runner availability and the actual executable
at launch. Do not trust file contents on the basis of their name, validated
shape or location. Do not use a job's arguments as shell text. The VM backend
gets its verified tools directory from local operator configuration only.

Path checks are lexical. They cannot establish file ownership, resolve bind
mounts or prove that a program or its arguments are safe. Native code can
access files and networks as the current user. Use a trusted local directory
for the job file; final symlinks are rejected, but ancestor directories are
not authenticated. Never include secrets.

For the optional local dispatcher, map `job.os` and `job.arch` to
`target_os` and `target_arch`. Both profiles provide `backend` and
`timeout_s`. Supply only `argv`, `log_bytes` and a separate current operator
decision for native mode. For the VM, supply only `fixture`, `ram_mib` and
a locally configured tool directory. Do **not** pass `log_bytes` for a
VM request: its manifest value documents a fixed backend cap, not a
configurable argument. The manifest timeout intentionally uses the 120-second
dispatcher maximum even where an individual backend permits a higher limit.
