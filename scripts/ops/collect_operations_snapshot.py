#!/usr/bin/env python3
"""Collect a limited production snapshot over a forced-command SSH key."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


STATE_DIR = Path(os.environ.get("ORISTERA_OPS_STATE_DIR", "/var/lib/oristera-ops"))
SSH_CONFIG = Path(os.environ.get("ORISTERA_OPS_SSH_CONFIG", "/etc/oristera-ops/ssh_config"))
SSH_ALIAS = os.environ.get("ORISTERA_OPS_SSH_ALIAS", "boostudy-admin")
RETENTION_DAYS = int(os.environ.get("ORISTERA_OPS_RETENTION_DAYS", "30"))
STALE_AFTER_SECONDS = int(os.environ.get("ORISTERA_OPS_STALE_AFTER", "600"))
LEGACY_SERVICE_ALIASES = {
    "primary.sandbox_worker_quarantined": "primary.sandbox_worker",
}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def run(args: list[str], timeout: int = 20) -> str | None:
    try:
        result = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def local_snapshot(observed_at: datetime) -> dict[str, Any]:
    services = {}
    for service in ("docker.service", "nginx.service", "ssh.service", "zabbix-agent.service"):
        state = run(["/usr/bin/systemctl", "is-active", service], 3) or "unknown"
        services[service.removesuffix(".service")] = "HEALTHY" if state == "active" else "UNKNOWN"
    uptime = None
    load = None
    try:
        uptime = int(float(Path("/proc/uptime").read_text().split()[0]))
        load = [float(item) for item in Path("/proc/loadavg").read_text().split()[:3]]
    except (OSError, ValueError, IndexError):
        pass
    memory: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, raw = line.split(":", 1)
            if key in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
                memory[key] = int(raw.strip().split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    disk = shutil.disk_usage("/")
    stat = os.statvfs("/")
    docker = run(["/usr/bin/docker", "ps", "--format", "{{json .}}"], 10)
    containers = []
    if docker is not None:
        for line in docker.splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            containers.append({"name": row.get("Names"), "image": row.get("Image"), "state": row.get("Status")})
    status = "HEALTHY" if services.get("docker") == "HEALTHY" and services.get("nginx") == "HEALTHY" else "DEGRADED"
    return {
        "observed_at": iso(observed_at),
        "overall_status": status,
        "server": {"hostname": os.uname().nodename, "role": "RECOVERY_OPERATIONS", "uptime_seconds": uptime,
                   "load_1_5_15": load, "cpu_count": os.cpu_count()},
        "services": services,
        "resources": {
            "memory": {"total_bytes": memory.get("MemTotal"), "available_bytes": memory.get("MemAvailable"),
                       "swap_total_bytes": memory.get("SwapTotal"),
                       "swap_used_bytes": max(0, memory.get("SwapTotal", 0) - memory.get("SwapFree", 0))},
            "root_disk": {"total_bytes": disk.total, "available_bytes": disk.free,
                          "used_percent": round(100 * disk.used / disk.total, 2) if disk.total else None,
                          "inode_total": stat.f_files, "inode_available": stat.f_favail},
            "containers": containers,
        },
    }


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def primary_snapshot(previous: dict[str, Any], observed_at: datetime) -> tuple[dict[str, Any], bool]:
    output = run(["/usr/bin/ssh", "-F", str(SSH_CONFIG), SSH_ALIAS], 15)
    if output:
        try:
            primary = json.loads(output)
            if (primary.get("schema_version") == 1 and
                    primary.get("server", {}).get("role") == "PRIMARY_PRODUCTION" and
                    primary.get("server", {}).get("hostname")):
                primary["stale"] = False
                return primary, True
        except json.JSONDecodeError:
            pass
    last = previous.get("primary")
    if not isinstance(last, dict):
        return {"overall_status": "UNKNOWN", "stale": True, "observed_at": None,
                "server": {"role": "PRIMARY_PRODUCTION"}, "services": {}}, False
    last = dict(last)
    last_at = last.get("observed_at")
    try:
        age = max(0, int((observed_at - datetime.fromisoformat(str(last_at).replace("Z", "+00:00"))).total_seconds()))
    except (TypeError, ValueError):
        age = STALE_AFTER_SECONDS + 1
    last["age_seconds"] = age
    last["stale"] = age > STALE_AFTER_SECONDS
    if last["stale"]:
        last["overall_status"] = "UNAVAILABLE"
    else:
        last["overall_status"] = "DEGRADED"
    return last, False


def status_map(snapshot: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for side in ("primary", "recovery"):
        host = snapshot.get(side) or {}
        result[side] = str(host.get("overall_status", "UNKNOWN"))
        for name, value in (host.get("services") or {}).items():
            if isinstance(value, dict):
                value = value.get("status", "UNKNOWN")
            result[f"{side}.{name}"] = str(value)
    return result


def transition_events(snapshot: dict[str, Any], old_state: dict[str, Any], observed_at: datetime) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    current = status_map(snapshot)
    previous = old_state.get("statuses") or {}
    active = dict(old_state.get("active_incidents") or {})
    events = list(old_state.get("events") or [])
    for service, status in current.items():
        prior = previous.get(service)
        if status in {"CRITICAL", "UNAVAILABLE"} and service not in active:
            incident = {"id": f"{service}:{int(observed_at.timestamp())}", "service": service,
                        "status": status, "opened_at": iso(observed_at)}
            active[service] = incident
            events.append({"type": "opened", **incident})
        elif status == "HEALTHY" and service in active:
            incident = active.pop(service)
            try:
                duration = max(0, int((observed_at - datetime.fromisoformat(incident["opened_at"].replace("Z", "+00:00"))).total_seconds()))
            except (KeyError, ValueError):
                duration = None
            events.append({"type": "recovered", "service": service, "status": "HEALTHY",
                           "opened_at": incident.get("opened_at"), "recovered_at": iso(observed_at),
                           "duration_seconds": duration})
        elif prior in {"CRITICAL", "UNAVAILABLE"} and status == "DEGRADED" and service in active:
            active[service]["status"] = status
    for legacy_service, current_service in LEGACY_SERVICE_ALIASES.items():
        if (legacy_service not in current and current.get(current_service) == "HEALTHY"
                and legacy_service in active):
            incident = active.pop(legacy_service)
            try:
                opened_at = datetime.fromisoformat(incident["opened_at"].replace("Z", "+00:00"))
                duration = max(0, int((observed_at - opened_at).total_seconds()))
            except (KeyError, ValueError):
                duration = None
            events.append({"type": "recovered", "service": legacy_service,
                           "resolved_as": current_service, "status": "HEALTHY",
                           "opened_at": incident.get("opened_at"), "recovered_at": iso(observed_at),
                           "duration_seconds": duration})
    cutoff = observed_at - timedelta(days=RETENTION_DAYS)
    retained = []
    for event in events[-2000:]:
        timestamp = event.get("recovered_at") or event.get("opened_at")
        try:
            event_at = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if event_at >= cutoff:
            retained.append(event)
    state = {"statuses": current, "active_incidents": active, "events": retained,
             "updated_at": iso(observed_at)}
    return retained, state


def atomic_json(path: Path, payload: Any, mode: int = 0o640) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    temporary.chmod(mode)
    temporary.replace(path)


def main() -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o2750)
    observed_at = now_utc()
    current_path = STATE_DIR / "snapshot.json"
    previous = load_json(current_path, {})
    primary, fresh = primary_snapshot(previous, observed_at)
    recovery = local_snapshot(observed_at)
    overall = "CRITICAL" if "CRITICAL" in {primary.get("overall_status"), recovery.get("overall_status")} else (
        "UNAVAILABLE" if primary.get("overall_status") == "UNAVAILABLE" else
        "UNKNOWN" if primary.get("overall_status") == "UNKNOWN" else
        "DEGRADED" if primary.get("overall_status") != "HEALTHY" or recovery.get("overall_status") != "HEALTHY" else "HEALTHY")
    status_reasons = list(primary.get("status_reasons") or [])
    if not fresh:
        status_reasons.append("Primary production snapshot is stale or unavailable.")
    if recovery.get("overall_status") != "HEALTHY":
        status_reasons.append("Recovery operations host is " + str(recovery.get("overall_status", "UNKNOWN")) + ".")
    snapshot = {"schema_version": 1, "updated_at": iso(observed_at), "overall_status": overall,
                "status_reasons": status_reasons, "primary": primary, "recovery": recovery,
                "fresh_primary_sample": fresh}
    state_path = STATE_DIR / "incident-state.json"
    events, state = transition_events(snapshot, load_json(state_path, {}), observed_at)
    snapshot["active_incidents"] = list((state.get("active_incidents") or {}).values())
    snapshot["history"] = events[-100:]
    atomic_json(current_path, snapshot)
    atomic_json(state_path, state)
    history_dir = STATE_DIR / "history"
    history_dir.mkdir(mode=0o2750, exist_ok=True)
    atomic_json(history_dir / f"snapshot-{observed_at.strftime('%Y%m%dT%H%M%SZ')}.json", snapshot)
    cutoff = time.time() - RETENTION_DAYS * 86400
    for path in history_dir.glob("snapshot-*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue
    os.chmod(current_path, 0o640)
    os.chmod(state_path, 0o640)
    print(f"Operations snapshot: {overall}; primary_sample={'fresh' if fresh else 'stale/unknown'}")
    return 0 if fresh else 1


if __name__ == "__main__":
    raise SystemExit(main())
