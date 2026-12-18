#!/usr/bin/env python3
"""Emit a secret-free, read-only production telemetry snapshot as one JSON line."""

from __future__ import annotations

import json
import base64
import hashlib
import hmac
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen


DOCKER = shutil.which("docker") or "/usr/bin/docker"
BACKUP_ROOT = Path(os.environ.get("BOOSTUDY_BACKUP_ROOT", "/var/backups/boostudy/r-a09.1"))
SANDBOX_STATE = Path("/opt/boostudy/.deploy/sandbox-baseline/state.json")
LIVEKIT_CONFIG = Path(os.environ.get("ORISTERA_LIVEKIT_CONFIG", "/opt/boostudy/livekit.prod.yaml"))
LIVEKIT_ROOM_API = os.environ.get(
    "ORISTERA_LIVEKIT_ROOM_API",
    "http://127.0.0.1:7880/twirp/livekit.RoomService/ListRooms",
)
LAST_RELAY_E2E_TEST_DATE = "2026-12-14"
EXPECTED_CONTAINERS = {
    "boostudy_web_blue": "web_blue",
    "boostudy_web_green": "web_green",
    "boostudy-web_admin-1": "admin",
    "oristera-sandbox-web": "sandbox_web_slot_a",
    "oristera-sandbox-standby": "sandbox_web_slot_b",
    "oristera-sandbox-worker": "sandbox_worker",
    "oristera-sandbox-http-proxy": "sandbox_http_proxy",
    "oristera-sandbox-db-proxy": "sandbox_db_proxy",
    "oristera-sandbox-python": "sandbox_python_controller",
    "oristera-sandbox-livekit": "sandbox_livekit",
    "boostudy-a01-worker-celery-worker-1": "celery_worker",
    "boostudy-celery-beat-1": "celery_beat",
    "boostudy-telegram-poller-1": "telegram_poller",
    "boostudy_livekit": "livekit",
    "boostudy-db-1": "postgresql",
    "boostudy-redis-1": "redis",
    "boostudy-redis-admin-1": "redis_admin",
    "oristera-sandbox-redis": "redis_sandbox",
    "boostudy-python-task-sandbox-a01-1": "python_sandbox_controller",
}


def command(args: list[str], timeout: int = 8) -> str | None:
    try:
        result = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    return result.stdout.strip()


def parse_bytes(value: str | None) -> int | None:
    if not value:
        return None
    match = re.fullmatch(r"\s*([0-9.]+)\s*(B|KiB|MiB|GiB|TiB)?\s*", value)
    if not match:
        return None
    scale = {"B": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}
    return int(float(match.group(1)) * scale.get(match.group(2) or "B", 1))


def proc_memory() -> dict[str, int | None]:
    values: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            name, raw = line.split(":", 1)
            if name in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
                values[name] = int(raw.strip().split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    total = values.get("MemTotal")
    available = values.get("MemAvailable")
    swap_total = values.get("SwapTotal")
    swap_free = values.get("SwapFree")
    return {
        "total_bytes": total,
        "available_bytes": available,
        "used_bytes": max(0, total - available) if total is not None and available is not None else None,
        "swap_total_bytes": swap_total,
        "swap_used_bytes": max(0, swap_total - swap_free) if swap_total is not None and swap_free is not None else None,
    }


def disk_metrics() -> dict[str, int | float | None]:
    try:
        stat = os.statvfs("/")
        total = stat.f_blocks * stat.f_frsize
        available = stat.f_bavail * stat.f_frsize
        inode_total = stat.f_files
        inode_free = stat.f_favail
        return {
            "total_bytes": total,
            "available_bytes": available,
            "used_percent": round(100 * (total - available) / total, 2) if total else None,
            "inode_total": inode_total,
            "inode_available": inode_free,
            "inode_used_percent": round(100 * (inode_total - inode_free) / inode_total, 2) if inode_total else None,
        }
    except OSError:
        return {"total_bytes": None, "available_bytes": None, "used_percent": None,
                "inode_total": None, "inode_available": None, "inode_used_percent": None}


def container_data() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    ids = []
    for project in ("boostudy", "oristera-sandbox"):
        ids.extend((command([DOCKER, "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}"], 10) or "").split())
    inspected = command([DOCKER, "inspect", *ids], 15) if ids else "[]"
    try:
        records = json.loads(inspected or "[]")
    except json.JSONDecodeError:
        records = []

    stats_raw = command([DOCKER, "stats", "--no-stream", "--format", "{{json .}}"], 12) or ""
    stats: dict[str, dict[str, Any]] = {}
    for line in stats_raw.splitlines():
        try:
            row = json.loads(line)
            stats[str(row.get("Name", ""))] = row
        except json.JSONDecodeError:
            continue

    containers: list[dict[str, Any]] = []
    by_name: dict[str, dict[str, Any]] = {}
    for item in records:
        name = str(item.get("Name", "")).lstrip("/")
        labels = item.get("Config", {}).get("Labels") or {}
        state = item.get("State") or {}
        health = (state.get("Health") or {}).get("Status")
        stat = stats.get(name, {})
        memory_text = str(stat.get("MemUsage", "")).split("/", 1)
        memory_bytes = parse_bytes(memory_text[0]) if memory_text else None
        limit_bytes = parse_bytes(memory_text[1]) if len(memory_text) == 2 else None
        row = {
            "name": name,
            "service": labels.get("com.docker.compose.service"),
            "state": state.get("Status", "unknown"),
            "health": health,
            "image": item.get("Config", {}).get("Image"),
            "image_id": item.get("Image"),
            "revision": labels.get("org.opencontainers.image.revision"),
            "restart_policy": (item.get("HostConfig", {}).get("RestartPolicy") or {}).get("Name"),
            "restart_count": item.get("RestartCount"),
            "memory_used_bytes": memory_bytes,
            "memory_limit_bytes": limit_bytes,
            "cpu_percent": _percent(stat.get("CPUPerc")),
        }
        containers.append(row)
        by_name[name] = row

    for name in EXPECTED_CONTAINERS:
        by_name.setdefault(name, {"name": name, "service": EXPECTED_CONTAINERS[name], "state": "missing"})
    containers.sort(key=lambda row: row["name"])
    return containers, by_name


def _percent(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(str(value).strip().rstrip("%"))
    except ValueError:
        return None


def redis_command(container_name: str, *args: str) -> list[str]:
    if container_name == "oristera-sandbox-redis":
        script = ('export REDISCLI_AUTH="$(awk \'$1 == "requirepass" {print $2}\' /etc/redis/oristera.conf)"; '
                  'exec redis-cli "$@"')
        return [DOCKER, "exec", container_name, "sh", "-c", script, "sh", *args]
    return [DOCKER, "exec", container_name, "redis-cli", *args]


def redis_metrics(container_name: str = "boostudy-redis-1") -> dict[str, Any]:
    ping = command(redis_command(container_name, "ping"))
    if ping != "PONG":
        return {"status": "UNAVAILABLE", "container": container_name}
    sections: dict[str, dict[str, str]] = {}
    for section in ("memory", "stats", "keyspace", "persistence"):
        raw = command(redis_command(container_name, "info", section))
        if raw is None:
            return {"status": "UNKNOWN", "container": container_name,
                    "reason": "Redis INFO is unavailable under the configured ACL."}
        parsed: dict[str, str] = {}
        for line in raw.splitlines():
            if ":" in line and not line.startswith("#"):
                key, value = line.split(":", 1)
                parsed[key] = value
        sections[section] = parsed
    keyspace = sections["keyspace"].get("db0", "")
    pairs = dict(re.findall(r"(keys|expires|avg_ttl)=([0-9]+)", keyspace))
    return {
        "status": "HEALTHY",
        "used_memory_bytes": _int(sections["memory"].get("used_memory")),
        "peak_memory_bytes": _int(sections["memory"].get("used_memory_peak")),
        "maxmemory_bytes": _int(sections["memory"].get("maxmemory")),
        "maxmemory_policy": sections["memory"].get("maxmemory_policy"),
        "db0_keys": _int(pairs.get("keys")),
        "db0_expiring_keys": _int(pairs.get("expires")),
        "evicted_keys": _int(sections["stats"].get("evicted_keys")),
        "rejected_connections": _int(sections["stats"].get("rejected_connections")),
        "loading": sections["persistence"].get("loading"),
        "aof_enabled": sections["persistence"].get("aof_enabled"),
        "rdb_last_save_time": _int(sections["persistence"].get("rdb_last_save_time")),
        "container": container_name,
    }


def queue_metrics() -> dict[str, Any]:
    """Read Celery metadata only; never inspect task payloads or Redis values."""
    commands = {
        "ready": ["LLEN", "celery"],
        "unacked": ["HLEN", "celery:unacked"],
        "unacked_index": ["ZCARD", "celery:unacked_index"],
    }
    depths: dict[str, int] = {}
    for metric, args in commands.items():
        raw = command([DOCKER, "exec", "boostudy-redis-1", "redis-cli", *args])
        if raw is None or not raw.isdigit():
            return {"status": "UNKNOWN", "reason": "Celery queue metadata is unavailable."}
        depths[metric] = int(raw)
    return {"status": "HEALTHY", "depths": depths,
            "pending_count": depths["ready"] + depths["unacked"]}


def sandbox_queue_metrics() -> dict[str, Any]:
    depths = {}
    for metric, args in {"ready": ("LLEN", "celery"), "unacked": ("HLEN", "unacked"),
                         "unacked_index": ("ZCARD", "unacked_index")}.items():
        raw = command(redis_command("oristera-sandbox-redis", "-n", "1", *args))
        if raw is None or not raw.isdigit():
            return {"status": "UNKNOWN"}
        depths[metric] = int(raw)
    return {"status": "HEALTHY", "depths": depths, "pending_count": depths["ready"] + depths["unacked"]}


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def postgres_metrics(containers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    db = containers.get("boostudy-db-1", {})
    if db.get("state") != "running":
        return {"status": "UNAVAILABLE"}
    inspected = command([DOCKER, "inspect", "boostudy-db-1"])
    try:
        env = json.loads(inspected or "[]")[0]["Config"].get("Env") or []
        values = dict(item.split("=", 1) for item in env if item.startswith(("POSTGRES_USER=", "POSTGRES_DB=")))
    except (json.JSONDecodeError, KeyError, IndexError, ValueError):
        return {"status": "UNKNOWN"}
    user = values.get("POSTGRES_USER", "postgres")
    database = values.get("POSTGRES_DB", "postgres")
    query = "SELECT (SELECT COALESCE(sum(numbackends), 0)::int FROM pg_stat_database), " \
            "(SELECT setting::int FROM pg_settings WHERE name='max_connections'), " \
            "pg_database_size(current_database()), " \
            "(SELECT count(*) FROM pg_stat_activity WHERE state='active'), " \
            "(SELECT count(*) FROM pg_locks WHERE NOT granted);"
    raw = command([DOCKER, "exec", "-u", "postgres", "boostudy-db-1", "psql", "-XAt", "-F", "|",
                   "-U", user, "-d", database, "-c", query], 10)
    try:
        connections, max_connections, size, active, blocked = [int(value) for value in (raw or "").split("|")]
    except (ValueError, AttributeError):
        return {"status": "UNKNOWN"}
    return {"status": "HEALTHY", "connections": connections, "max_connections": max_connections,
            "database_size_bytes": size, "active_queries": active, "blocked_locks": blocked}


def telegram_delivery_metrics(containers: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    db = containers.get("boostudy-db-1", {})
    if db.get("state") != "running":
        return None
    inspected = command([DOCKER, "inspect", "boostudy-db-1"])
    try:
        env = json.loads(inspected or "[]")[0]["Config"].get("Env") or []
        user = next((item.split("=", 1)[1] for item in env if item.startswith("POSTGRES_USER=")), "postgres")
    except (json.JSONDecodeError, KeyError, IndexError, ValueError):
        return None
    query = """
        SELECT
          count(*) FILTER (WHERE status='pending'),
          count(*) FILTER (WHERE status='retry'),
          count(*) FILTER (WHERE status='processing'),
          count(*) FILTER (WHERE status='sent'),
          count(*) FILTER (WHERE status='failed'),
          count(*) FILTER (WHERE status IN ('pending','retry') AND next_attempt_at <= now()),
          count(*) FILTER (WHERE status='failed' AND COALESCE(last_attempt_at, created_at) >= now()-interval '24 hours'),
          count(*) FILTER (WHERE status='processing' AND processing_started_at < now()-interval '15 minutes'),
          COALESCE(EXTRACT(EPOCH FROM (now()-min(created_at) FILTER (WHERE status IN ('pending','retry'))))::bigint, 0)
        FROM public."TelegramDeliveries"
    """
    raw = command([DOCKER, "exec", "-u", "postgres", "boostudy-db-1", "psql", "-XAt", "-F", "|",
                   "-U", user, "-d", "boostudy_prod", "-c", query], 12)
    try:
        values = [int(value) for value in (raw or "").split("|")]
        if len(values) != 9:
            return None
    except ValueError:
        return None
    keys = ("pending", "retry", "processing", "sent", "failed", "pending_due",
            "failed_last_24h", "stale_processing", "oldest_pending_age_seconds")
    return dict(zip(keys, values, strict=True))


def telegram_dispatch_disabled() -> bool | None:
    raw = command([DOCKER, "inspect", "boostudy-celery-beat-1"])
    try:
        record = json.loads(raw or "[]")[0]
        for item in record.get("Config", {}).get("Env") or []:
            name, separator, value = item.partition("=")
            if separator and name == "TELEGRAM_DELIVERY_DISABLED":
                return value.strip().lower() in {"1", "true", "yes", "on"}
    except (json.JSONDecodeError, IndexError, TypeError):
        return None
    return False


def telegram_metrics(containers: dict[str, dict[str, Any]], poller_status: str) -> dict[str, Any]:
    deliveries = telegram_delivery_metrics(containers)
    disabled = telegram_dispatch_disabled()
    if deliveries is None or disabled is None:
        delivery_status = "UNKNOWN"
        reason = "Delivery telemetry is unavailable."
    elif disabled:
        delivery_status = "MAINTENANCE"
        reason = "Outbound delivery is intentionally disabled in the production Beat configuration."
    elif deliveries["pending_due"] or deliveries["failed_last_24h"] or deliveries["stale_processing"]:
        delivery_status = "DEGRADED"
        reason = "Due, recently failed, or stale-processing notification rows require review."
    else:
        delivery_status = "HEALTHY"
        reason = None
    return {
        "status": poller_status,
        "delivery_status": delivery_status,
        "delivery_dispatch_enabled": False if disabled is True else (True if disabled is False else None),
        "delivery_outbox": deliveries,
        "delivery_reason": reason,
        "queued_updates": None,
        "queued_updates_reason": "The poller's in-memory long-poll cursor is not queried by a second Telegram client.",
    }


def _b64url_json(value: dict[str, Any]) -> str:
    encoded = json.dumps(value, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(encoded).rstrip(b"=").decode("ascii")


def livekit_api_token(api_key: str, api_secret: str, now: int | None = None) -> str:
    issued_at = int(time.time()) if now is None else now
    header = _b64url_json({"alg": "HS256", "typ": "JWT"})
    payload = _b64url_json({"iss": api_key, "sub": "oristera-ops-readonly", "nbf": issued_at - 5,
                            "exp": issued_at + 60, "video": {"roomList": True}})
    unsigned = f"{header}.{payload}".encode("ascii")
    signature = base64.urlsafe_b64encode(
        hmac.new(api_secret.encode("utf-8"), unsigned, hashlib.sha256).digest()
    ).rstrip(b"=").decode("ascii")
    return f"{header}.{payload}.{signature}"


def livekit_credentials() -> tuple[str, str] | None:
    try:
        lines = LIVEKIT_CONFIG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    in_keys = False
    entries: list[tuple[str, str]] = []
    for line in lines:
        stripped = line.strip()
        if not line.startswith((" ", "\t")):
            in_keys = stripped == "keys:"
            continue
        if not in_keys or not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        value = value.strip()
        if value.startswith('"') and value.endswith('"'):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                return None
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1].replace("''", "'")
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        if key.strip() and value:
            entries.append((key.strip(), value))
    return entries[0] if len(entries) == 1 else None


def livekit_metrics() -> dict[str, Any]:
    credentials = livekit_credentials()
    if credentials is None:
        return {"status": "UNKNOWN", "active_rooms": None,
                "reason": "A single LiveKit read-only API credential could not be loaded."}
    api_key, api_secret = credentials
    token = livekit_api_token(api_key, api_secret)
    request = Request(LIVEKIT_ROOM_API, data=b"{}", method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json",
    })
    try:
        with urlopen(request, timeout=5) as response:
            result = json.load(response)
        rooms = result.get("rooms")
        if not isinstance(rooms, list):
            return {"status": "UNKNOWN", "active_rooms": None,
                    "reason": "LiveKit returned an unexpected room-list response."}
    except Exception as error:  # Network errors and API rejections must not leak response bodies.
        return {"status": "UNKNOWN", "active_rooms": None,
                "reason": f"LiveKit room-list probe failed ({type(error).__name__})."}
    return {"status": "HEALTHY", "active_rooms": len(rooms),
            "media_path_status": "NOT_LIVE_PROBED",
            "last_relay_e2e_test_date": LAST_RELAY_E2E_TEST_DATE}


def active_web() -> dict[str, Any]:
    path = Path("/etc/nginx/snippets/boostudy-active-upstream.conf")
    try:
        content = path.read_text()
    except OSError:
        return {"slot": None, "ready_http_status": None}
    match = re.search(r"proxy_pass\s+http://127\.0\.0\.1:(\d+)\s*;", content)
    port = int(match.group(1)) if match else None
    slot = {8001: "blue", 8002: "green"}.get(port)
    code = None
    if port:
        code = command([shutil.which("curl") or "/usr/bin/curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}",
                        "--max-time", "5", f"http://127.0.0.1:{port}/ready"], 7)
    return {"slot": slot, "ready_http_status": int(code) if code and code.isdigit() else None}


def active_sandbox(containers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    try:
        state = json.loads(SANDBOX_STATE.read_text())
        port = state["active_port"]
        name = {19000: "oristera-sandbox-web", 19001: "oristera-sandbox-standby"}[port]
        if state.get("phase") != "live":
            raise ValueError("sandbox is not live")
    except (OSError, ValueError, KeyError, TypeError):
        return {"status": "UNKNOWN", "ready_http_status": None}
    code = command([shutil.which("curl") or "/usr/bin/curl", "--noproxy", "*", "-sS", "-o", "/dev/null",
                    "-w", "%{http_code}", "--max-time", "5", "--resolve",
                    "sandbox.boostudy.ru:443:127.0.0.1", "https://sandbox.boostudy.ru/ready"], 7)
    row = containers.get(name, {})
    return {"status": "HEALTHY" if code == "200" and row.get("state") == "running" else "CRITICAL",
            "slot": port, "container": name, "revision": row.get("revision"), "image_id": row.get("image_id"),
            "ready_http_status": int(code) if code and code.isdigit() else None}


def sandbox_worker_process() -> bool:
    processes = command([DOCKER, "top", "oristera-sandbox-worker", "-eo", "pid,comm"])
    return bool(processes and any(re.search(r"\b(?:python(?:3(?:\.\d+)?)?|celery)\s*$", line)
                                  for line in processes.splitlines()[1:]))


def doctor_status() -> dict[str, Any]:
    paths = sorted(Path("/var/lib/boostudy-infra-doctor").glob("doctor-*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not paths:
        return {"status": "UNKNOWN", "completed_at": None}
    try:
        wrapper = json.loads(paths[0].read_text())
        report = wrapper.get("report") or {}
        checks = report.get("checks") or []
        backup_checks = [item for item in checks if "backup" in str(item.get("name", "")).lower()]
        return {
            "status": report.get("status", "UNKNOWN"),
            "registry_status": report.get("registry_status", "UNKNOWN"),
            "completed_at": wrapper.get("completed_at"),
            "backup_status": _overall_from_checks(backup_checks),
        }
    except (OSError, json.JSONDecodeError):
        return {"status": "UNKNOWN", "completed_at": None}


def _overall_from_checks(checks: list[dict[str, Any]]) -> str:
    if not checks:
        return "UNKNOWN"
    statuses = {str(item.get("status", "unknown")).lower() for item in checks}
    if statuses & {"error", "fail", "critical"}:
        return "CRITICAL"
    if statuses & {"warning", "unknown", "degraded"}:
        return "DEGRADED"
    if statuses <= {"ok", "pass", "healthy"}:
        return "HEALTHY"
    return "UNKNOWN"


def offsite_backup_receipt() -> dict[str, Any] | None:
    state = command(["/usr/bin/systemctl", "show", "boostudy-drive-backup-upload.service",
                     "--property=Result,ExecMainStatus", "--no-pager"])
    if not state or "Result=success" not in state or "ExecMainStatus=0" not in state:
        return None
    journal = command(["/usr/bin/journalctl", "-u", "boostudy-drive-backup-upload.service",
                       "-n", "40", "--no-pager", "-o", "cat"])
    if not journal:
        return None
    for line in reversed(journal.splitlines()):
        try:
            receipt = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(receipt, dict) and "backup_id" in receipt:
            return receipt
    return None


def backup_metrics(doctor: dict[str, Any], now: datetime) -> dict[str, Any]:
    markers = sorted(BACKUP_ROOT.glob("r-a09.1-*-INTEGRITY-CHECKED.txt"),
                     key=lambda path: path.stat().st_mtime, reverse=True)
    if not markers:
        return {"status": "UNKNOWN", "backup_check_status": doctor.get("backup_status", "UNKNOWN"),
                "last_doctor_completed_at": doctor.get("completed_at")}
    marker = markers[0]
    backup_id = marker.name.removesuffix("-INTEGRITY-CHECKED.txt")
    match = re.fullmatch(r"r-a09\.1-(\d{8}T\d{6}Z)", backup_id)
    if not match:
        return {"status": "UNKNOWN", "backup_check_status": doctor.get("backup_status", "UNKNOWN"),
                "last_doctor_completed_at": doctor.get("completed_at")}
    backup_at = datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    age = (now - backup_at).total_seconds()
    receipt = offsite_backup_receipt() or {}
    transferred = (receipt.get("uploaded_files") == receipt.get("download_verified_files") == 6
                   or (receipt.get("already_complete") is True and receipt.get("uploaded_files") == 0
                       and receipt.get("download_verified_files") == 6))
    upload_age = receipt.get("backup_age_seconds")
    offsite_verified = (receipt.get("backup_id") == backup_id and transferred
                        and isinstance(upload_age, int) and 0 <= upload_age <= 30 * 3600)
    healthy = doctor.get("backup_status") == "HEALTHY" and offsite_verified and 0 <= age <= 86400
    return {
        "status": "HEALTHY" if healthy else "DEGRADED",
        "latest_backup_id": backup_id,
        "last_backup_at": backup_at.isoformat().replace("+00:00", "Z"),
        "age_seconds": max(0, int(age)),
        "rpo_target_seconds": 86400,
        "local_integrity_marker_present": True,
        "offsite_verified": offsite_verified,
        "offsite_backup_id": receipt.get("backup_id"),
        "backup_check_status": doctor.get("backup_status", "UNKNOWN"),
        "last_doctor_completed_at": doctor.get("completed_at"),
    }


def sandbox_worker_status(worker: dict[str, Any], process_ok: bool = False) -> str:
    state = worker.get("state", "missing")
    restart_policy = worker.get("restart_policy")
    health = worker.get("health")
    if state == "exited" and restart_policy == "no":
        return "MAINTENANCE"
    if state == "running":
        if health == "unhealthy" or restart_policy != "unless-stopped":
            return "CRITICAL"
        return "HEALTHY" if health == "healthy" or (health is None and process_ok) else "UNKNOWN"
    if state in {"exited", "dead", "missing"}:
        return "CRITICAL"
    return "UNKNOWN"


def main() -> None:
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat().replace("+00:00", "Z")
    containers, by_name = container_data()
    web = active_web()
    system_services = {name: command(["/usr/bin/systemctl", "is-active", name], 3) or "unknown"
                       for name in ("docker.service", "nginx.service")}
    services: dict[str, dict[str, Any]] = {}
    for name, service in EXPECTED_CONTAINERS.items():
        row = by_name.get(name, {})
        state = row.get("state", "unknown")
        status = "HEALTHY" if state == "running" and row.get("health") != "unhealthy" else (
            "CRITICAL" if state in {"exited", "dead", "missing"} or row.get("health") == "unhealthy" else "UNKNOWN")
        services[service] = {"status": status, "container": name, "revision": row.get("revision"),
                             "image_id": row.get("image_id")}
    sandbox_worker = by_name.get("oristera-sandbox-worker", {})
    sandbox_worker_status_value = sandbox_worker_status(sandbox_worker, sandbox_worker_process())
    services["sandbox_worker"] = {
        "status": sandbox_worker_status_value,
        "container": "oristera-sandbox-worker",
        "state": sandbox_worker.get("state", "missing"),
        "health": sandbox_worker.get("health"),
        "restart_policy": sandbox_worker.get("restart_policy"),
        "image_id": sandbox_worker.get("image_id"),
        "revision": sandbox_worker.get("revision"),
    }
    services["docker"] = {"status": "HEALTHY" if system_services["docker.service"] == "active" else "CRITICAL"}
    services["nginx"] = {"status": "HEALTHY" if system_services["nginx.service"] == "active" else "CRITICAL"}
    services["web_active"] = {"status": "HEALTHY" if web["ready_http_status"] == 200 else "CRITICAL",
                              "slot": web["slot"], "ready_http_status": web["ready_http_status"]}
    sandbox_web = active_sandbox(by_name)
    services["sandbox"] = sandbox_web
    redis = redis_metrics()
    sandbox_redis = redis_metrics("oristera-sandbox-redis")
    postgres = postgres_metrics(by_name)
    services["redis"]["status"] = redis["status"]
    services["redis_sandbox"]["status"] = sandbox_redis["status"]
    services["postgresql"]["status"] = postgres["status"]
    queues = queue_metrics()
    sandbox_queues = sandbox_queue_metrics()
    livekit = livekit_metrics()
    telegram = telegram_metrics(by_name, services["telegram_poller"]["status"])
    doctor = doctor_status()
    backups = backup_metrics(doctor, now_dt)
    services["livekit"]["api_status"] = livekit["status"]
    critical_services = [name for name, value in services.items()
                         if value.get("status") in {"CRITICAL", "UNAVAILABLE"}]
    unknown_services = [name for name, value in services.items() if value.get("status") == "UNKNOWN"]
    degraded_reasons: list[str] = []
    if doctor["status"] not in {"PASS", "HEALTHY"}:
        degraded_reasons.append(
            f"Infrastructure Doctor: {doctor['status']} (registry: {doctor.get('registry_status', 'UNKNOWN')})."
        )
    if unknown_services:
        degraded_reasons.append("Unknown service state: " + ", ".join(sorted(unknown_services)) + ".")
    if queues["status"] != "HEALTHY":
        degraded_reasons.append("Celery queue telemetry is unavailable.")
    if sandbox_queues["status"] != "HEALTHY":
        degraded_reasons.append("Sandbox queue telemetry is unavailable.")
    if livekit["status"] != "HEALTHY":
        degraded_reasons.append("LiveKit room-list API is unavailable.")
    if telegram["delivery_status"] == "DEGRADED":
        degraded_reasons.append("Telegram delivery outbox requires review.")
    elif telegram["delivery_status"] == "UNKNOWN":
        degraded_reasons.append("Telegram delivery telemetry is unknown.")
    if sandbox_worker_status_value == "MAINTENANCE":
        degraded_reasons.append("Sandbox background Worker is stopped; asynchronous task execution is paused.")
    if backups["status"] != "HEALTHY":
        degraded_reasons.append("Backup freshness or off-site verification is not healthy.")
    if critical_services:
        overall = "CRITICAL"
        degraded_reasons.insert(0, "Critical services: " + ", ".join(sorted(critical_services)) + ".")
    elif degraded_reasons:
        overall = "DEGRADED"
    else:
        overall = "HEALTHY"
    try:
        uptime_seconds = int(float(Path("/proc/uptime").read_text().split()[0]))
        load = [float(item) for item in Path("/proc/loadavg").read_text().split()[:3]]
    except (OSError, ValueError, IndexError):
        uptime_seconds, load = None, None
    print(json.dumps({
        "schema_version": 1,
        "observed_at": now,
        "overall_status": overall,
        "status_reasons": degraded_reasons,
        "server": {"hostname": os.uname().nodename, "role": "PRIMARY_PRODUCTION", "uptime_seconds": uptime_seconds,
                   "load_1_5_15": load, "cpu_count": os.cpu_count()},
        "resources": {"memory": proc_memory(), "root_disk": disk_metrics(),
                      "containers": [{key: row.get(key) for key in
                                      ("name", "memory_used_bytes", "memory_limit_bytes", "cpu_percent")}
                                     for row in containers]},
        "services": services,
        "dependencies": {"postgresql": postgres, "redis": redis,
                         "redis_admin": services["redis_admin"],
                         "redis_sandbox": sandbox_redis, "sandbox_queues": sandbox_queues},
        "deployment": {"active_slot": web["slot"], "active_web_revision":
                       by_name.get(f"boostudy_web_{web['slot']}", {}).get("revision") if web["slot"] else None,
                       "ready_http_status": web["ready_http_status"],
                       "sandbox": sandbox_web,
                       "components": {service: services[service].get("revision") for service in
                                      ("celery_worker", "celery_beat", "telegram_poller")}},
        "backups": {**backups, "doctor_status": doctor["status"],
                    "registry_status": doctor.get("registry_status", "UNKNOWN")},
        "queues": queues,
        "livekit": livekit,
        "telegram": telegram,
        "blue_green": {"active_slot": web["slot"], "slots": {
            color: {"status": services[f"web_{color}"]["status"],
                    "revision": services[f"web_{color}"].get("revision")}
            for color in ("blue", "green")}},
    }, separators=(",", ":"), sort_keys=True))


if __name__ == "__main__":
    main()
