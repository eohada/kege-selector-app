#!/usr/bin/env python3
"""Run the read-only infrastructure doctor and retain bounded JSON reports."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path


REPORT_NAME = re.compile(r"doctor-\d{8}T\d{6}Z-\d+\.json$")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def write_report(directory: Path, payload: dict[str, object], when: datetime) -> Path:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    name = f"doctor-{when:%Y%m%dT%H%M%SZ}-{os.getpid()}.json"
    destination = directory / name
    fd, temporary_name = tempfile.mkstemp(prefix=".doctor-", suffix=".tmp", dir=directory)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as report_file:
            json.dump(payload, report_file, ensure_ascii=False, indent=2)
            report_file.write("\n")
            report_file.flush()
            os.fsync(report_file.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def prune_reports(directory: Path, retention_days: int, now: datetime) -> int:
    cutoff = now.timestamp() - retention_days * 86400
    removed = 0
    for candidate in directory.iterdir():
        if not REPORT_NAME.fullmatch(candidate.name):
            continue
        try:
            metadata = candidate.lstat()
        except FileNotFoundError:
            continue
        if not candidate.is_symlink() and candidate.is_file() and metadata.st_mtime < cutoff:
            candidate.unlink()
            removed += 1
    return removed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--doctor", type=Path, required=True)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--retention-days", type=int, default=14)
    args = parser.parse_args()
    if args.retention_days < 1:
        parser.error("--retention-days must be at least one")
    if not args.doctor.is_file() or not args.registry.is_file():
        parser.error("doctor script and registry must exist")

    started = utc_now()
    try:
        result = subprocess.run(
            [sys.executable, str(args.doctor), "--registry", str(args.registry), "--json"],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        try:
            doctor_report = json.loads(result.stdout)
            output_valid = isinstance(doctor_report, dict)
        except json.JSONDecodeError:
            doctor_report = None
            output_valid = False
        exit_code = result.returncode or (0 if output_valid else 2)
        timed_out = False
        stderr_present = bool(result.stderr.strip())
    except subprocess.TimeoutExpired:
        doctor_report = None
        output_valid = False
        exit_code = 124
        timed_out = True
        stderr_present = False

    completed = utc_now()
    status = doctor_report.get("status") if isinstance(doctor_report, dict) else None
    payload: dict[str, object] = {
        "schema_version": 1,
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "completed_at": completed.isoformat().replace("+00:00", "Z"),
        "doctor_exit_code": exit_code,
        "doctor_status": status,
        "timed_out": timed_out,
        "output_valid": output_valid,
        "stderr_present": stderr_present,
        "report": doctor_report,
    }
    write_report(args.state_dir, payload, completed)
    removed = prune_reports(args.state_dir, args.retention_days, completed)
    print(f"Infrastructure Doctor status={status or 'INVALID'} exit={exit_code}; retained reports={len(list(args.state_dir.glob('doctor-*.json')))}; pruned={removed}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
