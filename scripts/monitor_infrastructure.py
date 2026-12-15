#!/usr/bin/env python3
"""Run the read-only infrastructure doctor and optionally notify the verified owner."""

from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def load_owner_config(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise ValueError("owner alert config must not be a symbolic link")
    info = path.stat()
    if stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != 0:
        raise ValueError("owner alert config must be root-owned with mode 0600")
    config = json.loads(path.read_text(encoding="utf-8"))
    if config.get("owner_verified") is not True:
        raise ValueError("Telegram recipient has not been explicitly verified as the owner")
    if not str(config.get("owner_chat_id", "")).isdigit():
        raise ValueError("verified owner chat ID is missing")
    username = str(config.get("owner_chat_username", "")).lstrip("@").lower()
    if not username or not config.get("bot_token"):
        raise ValueError("owner username or alert bot token is missing")
    config["owner_chat_username"] = username
    return config


def telegram_call(config: dict[str, Any], method: str, values: dict[str, str] | None = None) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{config['bot_token']}/{method}"
    data = urllib.parse.urlencode(values or {}).encode("utf-8") if values is not None else None
    request = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    with urllib.request.urlopen(request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("ok") is not True:
        raise RuntimeError("Telegram API rejected the request")
    return payload["result"]


def verify_owner(config: dict[str, Any]) -> None:
    chat = telegram_call(config, "getChat", {"chat_id": str(config["owner_chat_id"])})
    if str(chat.get("id")) != str(config["owner_chat_id"]):
        raise ValueError("Telegram chat ID does not match the verified owner ID")
    if str(chat.get("username", "")).lower() != config["owner_chat_username"]:
        raise ValueError("Telegram username does not match the verified owner username")


def send_owner_message(config: dict[str, Any], text: str) -> None:
    verify_owner(config)
    telegram_call(config, "sendMessage", {"chat_id": str(config["owner_chat_id"]), "text": text[:3500]})


def doctor_report(doctor: Path, registry: Path) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, str(doctor), "--registry", str(registry), "--json"],
        text=True,
        capture_output=True,
        timeout=90,
        check=False,
    )
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"status": "FAIL", "checks": [{"status": "error", "name": "doctor", "detail": "doctor returned invalid output"}]}
    return report


def summary_for_status(report: dict[str, Any]) -> str:
    failed = [check.get("name", "unknown") for check in report.get("checks", []) if check.get("status") == "error"]
    status = report.get("status", "FAIL")
    if status == "PASS":
        return "BooStudy production health checks recovered."
    if status == "DEGRADED":
        return "BooStudy production health checks are degraded; inventory gaps remain."
    checks = ", ".join(failed[:5]) or "doctor execution"
    return f"BooStudy production health check failed: {checks}. See the host journal for details."


def run_monitor(doctor: Path, registry: Path, state_path: Path, alert_config: Path | None) -> int:
    report = doctor_report(doctor, registry)
    current = report.get("status", "FAIL")
    previous = None
    previous_notified = None
    try:
        prior_state = json.loads(state_path.read_text(encoding="utf-8"))
        previous = prior_state.get("status")
        previous_notified = prior_state.get("notified_status")
    except (OSError, json.JSONDecodeError):
        pass

    notified_status = previous_notified
    if alert_config and alert_config.is_file() and (current != previous or current != previous_notified):
        try:
            config = load_owner_config(alert_config)
            send_owner_message(config, summary_for_status(report))
            notified_status = current
        except Exception as exc:
            # Never include token, chat payload, request URL or API response in logs.
            print(f"Owner alert suppressed or failed: {type(exc).__name__}", file=sys.stderr)
            if current == "FAIL":
                return 1
    state_path.parent.mkdir(parents=True, exist_ok=True)
    temp = state_path.with_suffix(".tmp")
    temp.write_text(json.dumps({"status": current, "notified_status": notified_status,
                                "checked_at_utc": datetime.now(timezone.utc).isoformat()},
                               sort_keys=True) + "\n", encoding="utf-8")
    temp.chmod(0o600)
    temp.replace(state_path)
    print(f"Infrastructure monitor status: {current}")
    return 1 if current == "FAIL" else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--doctor", type=Path, default=Path("/opt/boostudy-release-a09/scripts/infrastructure_doctor.py"))
    parser.add_argument("--registry", type=Path, default=Path("/opt/boostudy-release-a09/docs/operations/infrastructure-registry.json"))
    parser.add_argument("--state", type=Path, default=Path("/var/lib/boostudy-monitor/state.json"))
    parser.add_argument("--alert-config", type=Path, default=Path("/etc/boostudy-monitor/telegram-owner.json"))
    parser.add_argument("--test-telegram", action="store_true", help="send one test message only after owner identity verification")
    args = parser.parse_args(argv)
    if args.test_telegram:
        try:
            config = load_owner_config(args.alert_config)
            send_owner_message(config, "BooStudy production monitoring test: verified owner-only alert channel.")
        except Exception as exc:
            print(f"Telegram test stopped: {type(exc).__name__}", file=sys.stderr)
            return 1
        print("Owner-only Telegram test sent successfully.")
        return 0
    return run_monitor(args.doctor, args.registry, args.state, args.alert_config)


if __name__ == "__main__":
    raise SystemExit(main())
