#!/usr/bin/env python3
"""Authenticated read-only local Operations API and mobile summary page."""

from __future__ import annotations

import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from typing import Any


STATE_FILE = Path(os.environ.get("ORISTERA_OPS_STATE_FILE", "/var/lib/oristera-ops/snapshot.json"))
DASHBOARD = Path(os.environ.get("ORISTERA_OPS_DASHBOARD", "/usr/local/share/oristera-ops/dashboard.html"))
HOST = os.environ.get("ORISTERA_OPS_BIND", "127.0.0.1")
PORT = int(os.environ.get("ORISTERA_OPS_PORT", "8765"))


def load_token() -> bytes:
    credential_dir = os.environ.get("CREDENTIALS_DIRECTORY")
    if not credential_dir:
        raise RuntimeError("systemd API credential is not available")
    token = (Path(credential_dir) / "api-token").read_bytes().strip()
    if len(token) < 32:
        raise RuntimeError("Operations API token is invalid")
    return token


def load_snapshot() -> dict[str, Any]:
    try:
        value = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def service_status(host: dict[str, Any], service: str) -> str:
    row = (host.get("services") or {}).get(service, "UNKNOWN")
    if isinstance(row, dict):
        return str(row.get("status", "UNKNOWN"))
    return str(row)


def build_payload(snapshot: dict[str, Any]) -> dict[str, Any]:
    primary = snapshot.get("primary") or {}
    recovery = snapshot.get("recovery") or {}
    primary_status = "UNAVAILABLE" if primary.get("stale") else str(primary.get("overall_status", "UNKNOWN"))
    recovery_status = str(recovery.get("overall_status", "UNKNOWN"))
    overall = str(snapshot.get("overall_status", "UNKNOWN"))
    updated = snapshot.get("updated_at")
    services = {}
    for service, value in (primary.get("services") or {}).items():
        services[service] = value if isinstance(value, dict) else {"status": value}
    for service, value in (recovery.get("services") or {}).items():
        services[f"recovery_{service}"] = {"status": value if isinstance(value, str) else "UNKNOWN"}
    environments = {
        "production": {"status": service_status(primary, "web_active"),
                       "active_slot": (primary.get("deployment") or {}).get("active_slot")},
        "admin": {"status": service_status(primary, "admin")},
        "sandbox": {"status": service_status(primary, "sandbox")},
        "demo": {"status": "MAINTENANCE", "detail": "public demo route is intentionally disabled"},
    }
    primary_services = primary.get("services") or {}
    sandbox_worker_key = "sandbox_worker" if "sandbox_worker" in primary_services else "sandbox_worker_quarantined"
    sandbox_worker_status = service_status(primary, sandbox_worker_key)
    if sandbox_worker_status == "MAINTENANCE":
        environments["sandbox"] = {
            "status": "MAINTENANCE",
            "detail": "Sandbox web is available; asynchronous tasks are paused while its background Worker is stopped.",
        }
    elif sandbox_worker_status in {"CRITICAL", "UNKNOWN", "UNAVAILABLE"}:
        environments["sandbox"] = {"status": "DEGRADED", "detail": "Sandbox background Worker state is not safe."}
    servers = [
        {"id": "production", "role": "PRIMARY_PRODUCTION", "status": primary_status,
         "stale": bool(primary.get("stale")), "observed_at": primary.get("observed_at"),
         "metrics": primary.get("server"), "resources": primary.get("resources")},
        {"id": "recovery", "role": "RECOVERY_OPERATIONS", "status": recovery_status,
         "stale": False, "observed_at": recovery.get("observed_at"),
         "metrics": recovery.get("server"), "resources": recovery.get("resources")},
    ]
    deployments = primary.get("deployment") or {"status": "UNKNOWN"}
    backups = primary.get("backups") or {"status": "UNKNOWN"}
    queues = primary.get("queues") or {"status": "UNKNOWN"}
    livekit = primary.get("livekit") or {"status": "UNKNOWN", "active_rooms": None}
    telegram = primary.get("telegram") or {"status": "UNKNOWN", "queued_updates": None}
    incidents = snapshot.get("active_incidents") or []
    history = snapshot.get("history") or []
    return {
        "schema_version": 1,
        "updated_at": updated,
        "status": overall,
        "stale": bool(primary.get("stale")) or not bool(snapshot.get("fresh_primary_sample")),
        "status_reasons": snapshot.get("status_reasons") or [],
        "servers": servers,
        "services": services,
        "incidents": incidents,
        "deployments": deployments,
        "backups": backups,
        "environments": environments,
        "queues": queues,
        "livekit": livekit,
        "telegram": telegram,
        "history": history[-100:],
    }


def response_for(path: str, payload: dict[str, Any]) -> Any | None:
    resource = urlparse(path).path.removeprefix("/api/v1/")
    views = {
        "summary": lambda: {key: payload[key] for key in
                             ("schema_version", "updated_at", "status", "stale", "status_reasons")},
        "servers": lambda: payload["servers"],
        "services": lambda: payload["services"],
        "incidents": lambda: payload["incidents"],
        "resources": lambda: [{"id": server["id"], "status": server["status"],
                                "resources": server.get("resources")} for server in payload["servers"]],
        "backups": lambda: payload["backups"],
        "deployments": lambda: payload["deployments"],
        "environments": lambda: payload["environments"],
        "queues": lambda: payload["queues"],
        "livekit": lambda: payload["livekit"],
        "telegram": lambda: payload["telegram"],
        "history": lambda: payload["history"],
    }
    view = views.get(resource)
    return view() if view else None


class Handler(BaseHTTPRequestHandler):
    server_version = "ORISTERA-Operations/1"
    sys_version = ""
    token: bytes = b""

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - standard library handler API
        path = urlparse(self.path).path
        if path == "/healthz":
            self._send(200, "application/json; charset=utf-8", b'{"status":"HEALTHY"}')
            return
        if path == "/":
            try:
                body = DASHBOARD.read_bytes()
            except OSError:
                body = b"Operations dashboard is not installed."
            self._send(200, "text/html; charset=utf-8", body)
            return
        if not path.startswith("/api/v1/"):
            self._send(404, "application/json; charset=utf-8", b'{"error":"not_found"}')
            return
        authorization = self.headers.get("Authorization", "")
        supplied = authorization[7:].encode("utf-8") if authorization.startswith("Bearer ") else b""
        if not hmac.compare_digest(supplied, self.token):
            self._send(401, "application/json; charset=utf-8", b'{"error":"unauthorized"}')
            return
        result = response_for(path, build_payload(load_snapshot()))
        if result is None:
            self._send(404, "application/json; charset=utf-8", b'{"error":"unknown_resource"}')
            return
        body = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(200, "application/json; charset=utf-8", body)

    def do_POST(self) -> None:  # noqa: N802 - standard library handler API
        self._send(405, "application/json; charset=utf-8", b'{"error":"read_only"}')

    def log_message(self, fmt: str, *args: Any) -> None:
        # Never log headers, bodies, or bearer tokens.
        super().log_message(fmt, *args)


def main() -> None:
    Handler.token = load_token()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    server.serve_forever(poll_interval=0.5)


if __name__ == "__main__":
    main()
