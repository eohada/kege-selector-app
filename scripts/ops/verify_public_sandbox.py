#!/usr/bin/env python3
"""Verify the public Sandbox artifact while the deployment holds the release lock."""
import argparse
import fcntl
import json
import os
import sys

import sandbox_release as release


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", required=True)
    parser.add_argument("--lock-fd", type=int, required=True)
    args = parser.parse_args()
    release.b.check_host()
    actual, expected = os.fstat(args.lock_fd), release.b.LOCK.stat()
    if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino):
        release.fail("invalid-release-lock")
    fcntl.flock(args.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    release.verify(release.b.load(), args.sha)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        reason = str(error) if isinstance(error, release.b.Failure) else type(error).__name__
        print(json.dumps({"status": "FAIL", "reason": reason}), file=sys.stderr)
        raise SystemExit(1) from None
