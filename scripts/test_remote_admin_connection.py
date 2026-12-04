"""Check configured remote-admin endpoints without exposing credentials or payloads."""

from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit

import requests


def _validate_url(raw_url: str) -> str:
    try:
        parts = urlsplit(raw_url)
        port = parts.port
    except ValueError as exc:
        raise ValueError("Invalid endpoint URL") from exc
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("URL contains disallowed components")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise ValueError("URL host is missing")

    allowed = {
        value.strip().lower().rstrip(".")
        for value in os.environ.get("REMOTE_ADMIN_ALLOWED_HOSTS", "").split(",")
        if value.strip()
    }
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = host == "localhost"

    if parts.scheme == "https" and port in (None, 443) and host in allowed:
        return raw_url.rstrip("/")
    if (
        parts.scheme == "http"
        and port in (None, 80)
        and is_loopback
        and os.environ.get("ALLOW_INSECURE_REMOTE_ADMIN_CHECK") == "1"
    ):
        return raw_url.rstrip("/")
    raise ValueError("Endpoint must use HTTPS on an allowlisted host")


def test_connection(env_name: str, url: str, token: str) -> bool:
    if not url or not token:
        print(f"{env_name}: URL or token is not configured")
        return False
    try:
        safe_base = _validate_url(url)
    except ValueError:
        print(f"{env_name}: endpoint rejected by URL policy")
        return False

    try:
        response = requests.get(
            f"{safe_base}/internal/remote-admin/status",
            headers={"X-Admin-Token": token, "Accept": "application/json"},
            timeout=(3, 8),
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        print(f"{env_name}: request failed ({type(exc).__name__})")
        return False

    if response.status_code == 200:
        print(f"{env_name}: connected (HTTP 200)")
        return True
    print(f"{env_name}: endpoint returned HTTP {response.status_code}")
    return False


def main() -> int:
    print("Проверка Remote Admin API")
    checks = []
    for label, url_var, token_var in (
        ("Production", "PRODUCTION_URL", "PRODUCTION_ADMIN_TOKEN"),
        ("Sandbox", "SANDBOX_URL", "SANDBOX_ADMIN_TOKEN"),
        ("Admin", "ADMIN_URL", "ADMIN_ADMIN_TOKEN"),
    ):
        url = os.environ.get(url_var, "").strip()
        token = os.environ.get(token_var, "").strip()
        if url or token:
            checks.append(test_connection(label, url, token))
    if not checks:
        print("No remote-admin endpoints configured")
        return 1
    return 0 if all(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
