"""Validate a Rocket job without displaying executable paths or arguments."""

import argparse
import json

from . import ManifestError, load_manifest


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, '{"status":"invalid_arguments"}\n')


def main(argv=None):
    parser = _Parser(allow_abbrev=False, description="Validate only; never run a job.")
    parser.add_argument("path", help="local Rocket JSON job")
    args = parser.parse_args(argv)
    try:
        job = load_manifest(args.path)
    except ManifestError as exc:
        print(json.dumps({"status": "invalid_manifest", "reason": exc.code,
                          "field": exc.field_name}))
        return 2
    print(json.dumps({"status": "valid_manifest", "version": job.version,
                      "backend": job.backend, "os": job.os, "arch": job.arch}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
