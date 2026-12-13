#!/usr/bin/env python3
"""Read-only production topology and backup freshness doctor."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = ROOT / "docs/operations/infrastructure-registry.json"
DEFAULT_ACTIVE_FILE = Path("/opt/boostudy/.deploy/active_color")
DEFAULT_UPSTREAM_FILE = Path("/etc/nginx/snippets/boostudy-active-upstream.conf")
DEFAULT_BACKUP_ROOT = Path("/var/backups/boostudy/r-a09.1")
COLOR_PORTS = {"blue": 8001, "green": 8002}
EXPECTED_SINGLETONS = {
    "postgresql": ("boostudy-db-1",),
    "redis": ("boostudy-redis-1",),
    "celery-worker": ("boostudy-a01-worker-celery-worker-1",),
    "celery-beat": ("boostudy-celery-beat-1",),
    "telegram-poller": ("boostudy-telegram-poller-1",),
    "livekit": ("boostudy_livekit",),
    "python-sandbox-controller": ("boostudy-python-task-sandbox-a01-1",),
}
COMPOSE_SERVICE_LABELS = {
    "redis": "redis",
    "celery-worker": "celery-worker",
    "celery-beat": "celery-beat",
    "telegram-poller": "telegram-poller",
    "livekit": "livekit",
    "python-sandbox-controller": "python-task-sandbox-a01",
}
WEB_CONTAINERS = {"blue": "boostudy_web_blue", "green": "boostudy_web_green"}


def run_readonly(argv: list[str], timeout: int = 15) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, text=True, capture_output=True, timeout=timeout, check=False)


def load_containers() -> list[dict[str, Any]]:
    if not shutil.which("docker"):
        raise RuntimeError("docker CLI is unavailable")
    listed = run_readonly(["docker", "ps", "--all", "--quiet"])
    if listed.returncode:
        raise RuntimeError("docker ps failed")
    ids = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    if not ids:
        return []
    inspected = run_readonly(["docker", "inspect", *ids], timeout=30)
    if inspected.returncode:
        raise RuntimeError("docker inspect failed")
    return json.loads(inspected.stdout)


def check(condition: bool, name: str, detail: str, severity: str = "error") -> dict[str, str]:
    return {"status": "pass" if condition else severity, "name": name, "detail": detail}


def _named(containers: list[dict[str, Any]], expected: str) -> list[dict[str, Any]]:
    return [c for c in containers if c.get("Name", "").lstrip("/") == expected]


def _service_matches(containers: list[dict[str, Any]], service_id: str) -> list[dict[str, Any]]:
    names = set(EXPECTED_SINGLETONS.get(service_id, ()))
    compose_service = COMPOSE_SERVICE_LABELS.get(service_id)
    matches = []
    for container in containers:
        name = container.get("Name", "").lstrip("/")
        labels = (container.get("Config") or {}).get("Labels") or {}
        project = labels.get("com.docker.compose.project", "")
        label_match = bool(compose_service and labels.get("com.docker.compose.service") == compose_service
                           and project.startswith("boostudy"))
        image_match = service_id == "postgresql" and (container.get("Config") or {}).get("Image", "").startswith("postgres:")
        if name in names or label_match or image_match:
            matches.append(container)
    return matches


def evaluate_topology(
    registry: dict[str, Any],
    containers: list[dict[str, Any]],
    active_color: str | None,
    upstream_text: str | None,
) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    if active_color not in COLOR_PORTS:
        return [check(False, "active-slot", "active_color is missing or invalid")]

    active_container = WEB_CONTAINERS[active_color]
    active_matches = _named(containers, active_container)
    active_running = len(active_matches) == 1 and active_matches[0].get("State", {}).get("Running") is True
    results.append(check(active_running, "active-web-slot", f"{active_color} container running exactly once"))

    expected_upstream = f"proxy_pass http://127.0.0.1:{COLOR_PORTS[active_color]};"
    results.append(check(upstream_text is not None and expected_upstream in upstream_text,
                         "nginx-upstream", f"expected active upstream for {active_color}"))

    for service_id in EXPECTED_SINGLETONS:
        matches = _service_matches(containers, service_id)
        running = [c for c in matches if c.get("State", {}).get("Running") is True]
        results.append(check(len(running) == 1, f"singleton:{service_id}",
                             f"expected 1 running container, observed {len(running)}"))

    for color, name in WEB_CONTAINERS.items():
        if color == active_color:
            continue
        matches = _named(containers, name)
        if len(matches) > 1:
            results.append(check(False, f"standby-web-slot:{color}",
                                 f"expected at most one container, observed {len(matches)}"))

    postgres_instances = sum(
        1 for c in containers
        if c.get("State", {}).get("Running") is True
        and (c.get("Config") or {}).get("Image", "").startswith("postgres:")
    )
    results.append(check(postgres_instances == 1, "postgresql-writer-count",
                         f"exactly one PostgreSQL container must run on target; observed {postgres_instances}"))

    known_selectors = set(EXPECTED_SINGLETONS) | {"web-blue", "web-green"}
    for host in registry.get("hosts", []):
        for service in host.get("services", []):
            if service.get("id") in known_selectors:
                continue
            if service.get("inventory_status") == "UNKNOWN" or "exact Compose label not captured" in service.get("name", ""):
                results.append(check(False, f"inventory:{service.get('id', 'unknown')}",
                                     "runtime selector or source revision is not recorded", "warning"))
    return results


def check_ready(color: str, timeout: int = 5) -> dict[str, str]:
    url = f"http://127.0.0.1:{COLOR_PORTS[color]}/ready"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return check(response.status == 200, "active-ready", f"{url} returned HTTP {response.status}")
    except (urllib.error.URLError, TimeoutError, OSError):
        return check(False, "active-ready", f"{url} is unavailable")


def check_backup_freshness(root: Path, max_age_hours: float) -> dict[str, str]:
    manifests = sorted(root.glob("*-SHA256SUMS"), key=lambda path: path.stat().st_mtime, reverse=True) if root.exists() else []
    if not manifests:
        return check(False, "backup-freshness", "no encrypted-backup SHA256 manifest found")
    newest = manifests[0]
    age = (datetime.now(timezone.utc).timestamp() - newest.stat().st_mtime) / 3600
    ok = 0 <= age <= max_age_hours
    return check(ok, "backup-freshness", f"latest manifest age is {age:.1f}h (limit {max_age_hours:g}h)")


def check_systemd_unit(unit: str) -> dict[str, str]:
    if not shutil.which("systemctl"):
        return check(False, f"systemd:{unit}", "systemctl is unavailable", "warning")
    result = run_readonly(["systemctl", "is-active", "--quiet", unit])
    return check(result.returncode == 0, f"systemd:{unit}",
                 "unit is active" if result.returncode == 0 else "unit is not active")


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    registry = json.loads(args.registry.read_text(encoding="utf-8"))
    if registry.get("schema_version") != 1:
        raise ValueError("unsupported infrastructure registry schema")
    active_color = None
    upstream_text = None
    try:
        active_color = args.active_file.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    try:
        upstream_text = args.upstream_file.read_text(encoding="utf-8")
    except OSError:
        pass

    checks: list[dict[str, str]] = []
    if args.skip_runtime:
        checks.append(check(False, "runtime-inspection", "skipped by request", "warning"))
    else:
        checks.extend(evaluate_topology(registry, load_containers(), active_color, upstream_text))
        if active_color in COLOR_PORTS:
            checks.append(check_ready(active_color))
        checks.append(check_systemd_unit("boostudy-r-a091-backup.timer"))
        checks.append(check_backup_freshness(args.backup_root, args.max_backup_age_hours))

    failures = sum(item["status"] == "error" for item in checks)
    warnings = sum(item["status"] == "warning" for item in checks)
    status = "FAIL" if failures else "DEGRADED" if warnings or registry.get("baseline_status") != "COMPLETE" else "PASS"
    return {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": status,
        "registry_status": registry.get("baseline_status", "UNKNOWN"),
        "read_only": True,
        "checks": checks,
    }


def self_check() -> int:
    def container(name: str, running: bool) -> dict[str, Any]:
        return {"Name": f"/{name}", "State": {"Running": running}}

    fixture_registry = {"hosts": [{"services": []}], "baseline_status": "COMPLETE"}
    fixture_containers = [
        container("boostudy_web_green", True), container("boostudy_web_blue", False),
        *(container(name, True) for names in EXPECTED_SINGLETONS.values() for name in names),
    ]
    for item in fixture_containers:
        if item["Name"].lstrip("/") == "boostudy-db-1":
            item["Config"] = {"Image": "postgres:17-alpine"}
    upstream = "proxy_pass http://127.0.0.1:8002;\n"
    checks = evaluate_topology(fixture_registry, fixture_containers, "green", upstream)
    assert all(item["status"] == "pass" for item in checks), checks
    duplicate_worker = container("boostudy-worker-extra", True)
    duplicate_worker["Config"] = {"Labels": {"com.docker.compose.service": "celery-worker",
                                                 "com.docker.compose.project": "boostudy-extra"}}
    fixture_containers.append(duplicate_worker)
    duplicate_checks = evaluate_topology(fixture_registry, fixture_containers, "green", upstream)
    assert any(item["name"] == "singleton:celery-worker" and item["status"] == "error" for item in duplicate_checks)
    bad = evaluate_topology(fixture_registry, fixture_containers, "blue", upstream)
    assert any(item["name"] == "nginx-upstream" and item["status"] == "error" for item in bad)
    print("Infrastructure Doctor self-check: PASS")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--active-file", type=Path, default=DEFAULT_ACTIVE_FILE)
    parser.add_argument("--upstream-file", type=Path, default=DEFAULT_UPSTREAM_FILE)
    parser.add_argument("--backup-root", type=Path, default=DEFAULT_BACKUP_ROOT)
    parser.add_argument("--max-backup-age-hours", type=float, default=30)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--strict", action="store_true", help="return 2 for incomplete inventory or warnings")
    parser.add_argument("--skip-runtime", action="store_true", help="validate registry and CLI only")
    parser.add_argument("--self-check", action="store_true", help="run local fixture checks without system access")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if args.self_check:
        return self_check()
    try:
        report = build_report(args)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report = {"status": "FAIL", "read_only": True, "error": type(exc).__name__}
        if not args.json:
            print(f"Infrastructure Doctor failed: {type(exc).__name__}", file=sys.stderr)
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Infrastructure Doctor: {report['status']} (registry {report['registry_status']})")
        for item in report["checks"]:
            print(f"{item['status'].upper():7} {item['name']}: {item['detail']}")
    if report["status"] == "FAIL":
        return 1
    if args.strict and report["status"] == "DEGRADED":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
