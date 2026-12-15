#!/usr/bin/env python3
"""Read-only production topology and backup freshness doctor."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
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
    containers = json.loads(inspected.stdout)
    image_ids = sorted({str(item.get("Image", "")) for item in containers if item.get("Image")})
    image_labels: dict[str, dict[str, str]] = {}
    for image_id in image_ids:
        image_result = run_readonly(["docker", "image", "inspect", image_id], timeout=30)
        if image_result.returncode:
            continue
        for image in json.loads(image_result.stdout):
            image_labels[str(image.get("Id", ""))] = (image.get("Config") or {}).get("Labels") or {}
    for container in containers:
        image_id = str(container.get("Image", ""))
        container["ImageConfig"] = {"Labels": image_labels.get(image_id, {})}
        container["ImageMetadataAvailable"] = image_id in image_labels
    return containers


def check(condition: bool | None, name: str, detail: str, severity: str = "error") -> dict[str, str]:
    status = "pass" if condition is True else "unknown" if condition is None else severity
    return {"status": status, "name": name, "detail": detail}


def _service_matches(containers: list[dict[str, Any]], service: dict[str, Any]) -> list[dict[str, Any]]:
    selector = service.get("runtime_selector")
    if not isinstance(selector, dict) or selector.get("type") != "docker":
        return []
    names = set(selector.get("names", []))
    labels = selector.get("labels", {})
    matches = []
    for container in containers:
        name = container.get("Name", "").lstrip("/")
        actual_labels = (container.get("Config") or {}).get("Labels") or {}
        if names and name not in names:
            continue
        if any(actual_labels.get(key) != value for key, value in labels.items()):
            continue
        if not names and not labels:
            continue
        matches.append(container)
    return matches


def _running(container: dict[str, Any]) -> bool:
    return (container.get("State") or {}).get("Running") is True


def _nginx_server_blocks(config_text: str) -> list[str]:
    text = re.sub(r"(?m)^\s*#.*$", "", config_text)
    blocks: list[str] = []
    for match in re.finditer(r"\bserver\s*\{", text):
        start = match.end()
        depth = 1
        quote: str | None = None
        escaped = False
        comment = False
        for index in range(start, len(text)):
            char = text[index]
            if comment:
                if char == "\n":
                    comment = False
                continue
            if quote:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
                continue
            if char in {'"', "'"}:
                quote = char
            elif char == "#":
                comment = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    blocks.append(text[start:index])
                    break
    return blocks


def _nginx_config_sections(config_text: str) -> dict[str, str]:
    headers = list(re.finditer(r"(?m)^# configuration file (.+):\s*$", config_text))
    if not headers:
        return {"": config_text}
    sections: dict[str, str] = {}
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(config_text)
        sections[header.group(1)] = config_text[header.end():end]
    return sections


def _proxy_targets(config_text: str) -> set[str]:
    uncommented = re.sub(r"(?m)^\s*#.*$", "", config_text)
    return {
        re.sub(r"^https?://", "", value.strip().strip("\\\"'" )).split("/", 1)[0]
        for value in re.findall(r"(?m)(?:^|(?<=[;{}]))\s*proxy_pass\s+([^;]+);", uncommented)
    }


def _location_proxy_targets(server_block: str) -> dict[str, set[str]]:
    locations: dict[str, set[str]] = {}
    pattern = r"\blocation\s+(?:(?:=|\^~|~\*|~)\s+)?(?P<path>[^\s{]+)\s*\{"
    for match in re.finditer(pattern, server_block):
        depth = 1
        quote: str | None = None
        escaped = False
        comment = False
        for index in range(match.end(), len(server_block)):
            char = server_block[index]
            if comment:
                if char == "\n":
                    comment = False
                continue
            if quote:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
                continue
            if char in {'"', "'"}:
                quote = char
            elif char == "#":
                comment = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    locations.setdefault(match.group("path"), set()).update(
                        _proxy_targets(server_block[match.end():index])
                    )
                    break
    return locations


def _included_proxy_targets(pattern: str, sections: dict[str, str], seen: set[str]) -> set[str]:
    targets: set[str] = set()
    for path, content in sections.items():
        if not path or not fnmatch.fnmatch(path, pattern) or path in seen:
            continue
        seen.add(path)
        targets.update(_proxy_targets(content))
        for nested in re.findall(r"(?m)(?:^|(?<=[;{}]))\s*include\s+([^;]+);", content):
            targets.update(_included_proxy_targets(nested.strip().strip("\\\"'"), sections, seen))
    return targets


def check_nginx_routes(routes: list[dict[str, Any]], config_text: str) -> list[dict[str, str]]:
    observed: dict[str, set[str]] = {}
    observed_return_codes: dict[str, set[str]] = {}
    observed_location_targets: dict[str, dict[str, set[str]]] = {}
    sections = _nginx_config_sections(config_text)
    for section in sections.values():
        for block in _nginx_server_blocks(section):
            names = re.findall(r"(?:^|[;{}])\s*server_name\s+([^;]+);", block)
            normalized_targets = _proxy_targets(block)
            location_targets = _location_proxy_targets(block)
            return_codes = set(re.findall(r"\breturn\s+(\d{3})\b", block))
            includes = re.findall(r"(?m)(?:^|(?<=[;{}]))\s*include\s+([^;]+);", block)
            for include in includes:
                normalized_targets.update(_included_proxy_targets(include.strip().strip("\\\"'"), sections, set()))
            for name_line in names:
                for name in name_line.split():
                    observed.setdefault(name, set()).update(normalized_targets)
                    observed_return_codes.setdefault(name, set()).update(return_codes)
                    observed_locations = observed_location_targets.setdefault(name, {})
                    for location, targets in location_targets.items():
                        observed_locations.setdefault(location, set()).update(targets)

    results = []
    for route in routes:
        hostname = route.get("host", "")
        expected = route.get("target", "")
        targets = observed.get(hostname, set())
        if not hostname or not expected:
            results.append(check(None, "nginx-host-routing", "registry contains an incomplete host route", "warning"))
        elif hostname not in observed:
            results.append(check(False, f"nginx-route:{hostname}", "expected host is missing from nginx configuration"))
        elif expected == "disabled":
            expected_status = route.get("expected_http_status", "")
            returns = observed_return_codes.get(hostname, set())
            if expected_status not in returns:
                results.append(check(False, f"nginx-route:{hostname}",
                                     f"disabled host does not explicitly return HTTP {expected_status}"))
            elif targets:
                results.append(check(False, f"nginx-route:{hostname}",
                                     "disabled host still has a configured proxy target"))
            else:
                results.append(check(True, f"nginx-route:{hostname}",
                                     f"host is disabled with HTTP {expected_status}; no proxy target is configured"))
        elif not targets:
            results.append(check(None, f"nginx-route:{hostname}",
                                 "proxy target is supplied through an include and cannot be resolved from nginx -T output",
                                 "warning"))
        elif route.get("location_targets"):
            expected_locations = route["location_targets"]
            expected_targets = {expected, *expected_locations.values()}
            actual_locations = observed_location_targets.get(hostname, {})
            locations_match = all(actual_locations.get(path) == {target}
                                  for path, target in expected_locations.items())
            if targets != expected_targets or not locations_match:
                results.append(check(False, f"nginx-route:{hostname}",
                                     "host route targets or location mappings differ from the registry"))
            else:
                results.append(check(True, f"nginx-route:{hostname}",
                                     "host route targets and location mappings match the registry"))
        elif expected not in targets:
            results.append(check(False, f"nginx-route:{hostname}",
                                 "expected proxy target is missing from nginx configuration"))
        elif targets != {expected}:
            results.append(check(False, f"nginx-route:{hostname}",
                                 "host routes to an unexpected or conflicting proxy target"))
        else:
            results.append(check(True, f"nginx-route:{hostname}", "host routes to the registered proxy target"))
    return results


def evaluate_topology(
    host: dict[str, Any],
    containers: list[dict[str, Any]],
    active_color: str | None,
    upstream_text: str | None,
) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    services = host.get("services", [])
    slots = host.get("active_web_slots", {})
    if not slots and host.get("role") == "LEGACY / RECOVERY":
        pass
    elif active_color not in slots:
        results.append(check(None, "active-web-slot", "active_color is missing or has no registry mapping", "warning"))
    else:
        active_service = next((service for service in services if service.get("id") == slots[active_color]), None)
        if not active_service:
            results.append(check(None, "active-web-slot", "registry does not describe the active web slot", "warning"))
        else:
            matches = _service_matches(containers, active_service)
            running = [item for item in matches if _running(item)]
            expected = int(active_service.get("expected_instances", 1))
            results.append(check(len(matches) == expected and len(running) == expected,
                                 "active-web-slot", f"{active_color} running containers: {len(running)}; expected {expected}"))
            expected_upstream = host.get("active_upstream_by_slot", {}).get(active_color)
            if expected_upstream:
                results.append(check(expected_upstream in (upstream_text or ""), "nginx-active-upstream",
                                     f"active-upstream file matches registry slot {active_color}"))
            else:
                results.append(check(None, "nginx-active-upstream", "expected upstream is not recorded in registry", "warning"))

    classified_ids: set[str] = set()
    for service in services:
        selector = service.get("runtime_selector")
        if not isinstance(selector, dict):
            if service.get("necessity") == "required" and service.get("classification") != "UNKNOWN":
                results.append(check(None, f"inventory:{service.get('id', 'unknown')}",
                                     "runtime selector is not recorded in the infrastructure registry", "warning"))
            continue
        if selector.get("type") != "docker":
            continue
        matches = _service_matches(containers, service)
        classified_ids.update(str(item.get("Id", "")) for item in matches)
        for item in matches:
            if _running(item) and item.get("ImageMetadataAvailable") is False:
                container_name = item.get("Name", "").lstrip("/")
                results.append(check(None, f"image-metadata:{container_name}",
                                     "running container image metadata is unavailable by immutable ID; runtime stays active, but the exact image artifact must be retained or rebuilt through the release workflow",
                                     "warning"))
        desired = service.get("expected_runtime_state")
        if desired not in {"running", "stopped", "optional"}:
            results.append(check(None, f"runtime-state:{service.get('id')}",
                                 "desired runtime state is not recorded in the registry", "warning"))
            continue
        expected = int(service.get("expected_instances", 1))
        if desired == "running":
            actual = sum(_running(item) for item in matches)
            results.append(check(len(matches) == expected and actual == expected,
                                 f"singleton:{service.get('id')}",
                                 f"registered containers {len(matches)}; running {actual}; expected {expected}"))
        elif desired == "stopped":
            actual = sum(not _running(item) for item in matches)
            results.append(check(len(matches) == expected and actual == expected,
                                 f"stopped:{service.get('id')}",
                                 f"registered containers {len(matches)}; stopped {actual}; expected {expected}"))
        else:
            results.append(check(None, f"runtime-state:{service.get('id')}",
                                 f"optional service observed in {len(matches)} containers", "warning"))

        expected_revision = service.get("revision")
        if service.get("revision_policy") != "image-only":
            for item in matches:
                labels = (item.get("Config") or {}).get("Labels") or {}
                image_labels = (item.get("ImageConfig") or {}).get("Labels") or {}
                actual_revision = labels.get("org.opencontainers.image.revision")
                if actual_revision in {None, "", "unknown"}:
                    actual_revision = image_labels.get("org.opencontainers.image.revision")
                if not expected_revision or expected_revision == "unknown" or not actual_revision:
                    results.append(check(None, f"revision:{service.get('id')}",
                                         "expected or observed source revision is unknown", "warning"))
                else:
                    results.append(check(actual_revision == expected_revision, f"revision:{service.get('id')}",
                                         "container revision matches the registry"))

        expected_image = service.get("image")
        if expected_image:
            actual_images = {
                str((item.get("Config") or {}).get("Image") or "").split("@", 1)[0]
                for item in matches
            }
            matches_expected = actual_images == {expected_image}
            results.append(check(matches_expected, f"image:{service.get('id')}",
                                 "container image reference matches the registry" if matches_expected
                                 else "container image reference differs from the registry"))
        expected_image_id = service.get("image_id")
        if expected_image_id:
            actual_image_ids = {item.get("Image") for item in matches}
            matches_expected = actual_image_ids == {expected_image_id}
            results.append(check(matches_expected, f"image-id:{service.get('id')}",
                                 "immutable container image ID matches the registry" if matches_expected
                                 else "immutable container image ID differs from the registry"))

        expected_policy = service.get("restart_policy")
        if expected_policy:
            actual_policies = {(item.get("HostConfig") or {}).get("RestartPolicy", {}).get("Name") for item in matches}
            results.append(check(actual_policies == {expected_policy}, f"restart-policy:{service.get('id')}",
                                 "container restart policy matches the registry"))
        expected_memory = service.get("memory_limit_bytes")
        if expected_memory is not None:
            actual_memory = {(item.get("HostConfig") or {}).get("Memory") for item in matches}
            results.append(check(actual_memory == {expected_memory}, f"memory-limit:{service.get('id')}",
                                 "container memory limit matches the registry"))
        expected_cpus = service.get("nano_cpus")
        if expected_cpus is not None:
            actual_cpus = {(item.get("HostConfig") or {}).get("NanoCpus") for item in matches}
            results.append(check(actual_cpus == {expected_cpus}, f"cpu-limit:{service.get('id')}",
                                 "container CPU limit matches the registry"))

    for container in containers:
        if str(container.get("Id", "")) not in classified_ids:
            running = _running(container)
            name = container.get("Name", "").lstrip("/")
            results.append(check(False, f"unregistered-container:{name}",
                                 "running container is absent from the registry" if running
                                 else "stopped container is absent from the registry",
                                 "error" if running else "warning"))

    if not host.get("nginx_routes"):
        results.append(check(None, "nginx-host-routing", "expected host routes are not recorded in the registry", "warning"))
    return results


def check_ready(url: str, timeout: int = 5, name: str = "active-ready") -> dict[str, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return check(response.status == 200, name, f"{url} returned HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        return check(False, name, f"{url} returned HTTP {exc.code}")
    except (urllib.error.URLError, TimeoutError, OSError):
        return check(False, name, f"{url} is unavailable")


def inspect_latest_backup(root: Path, max_age_hours: float) -> tuple[str | None, dict[str, str]]:
    manifests = [path for path in root.glob("r-a09.1-*-SHA256SUMS")
                 if not path.is_symlink() and path.is_file()] if root.exists() else []
    candidates: list[tuple[datetime, str, Path]] = []
    for path in manifests:
        backup_id = path.name.removesuffix("-SHA256SUMS")
        try:
            stamp = datetime.strptime(backup_id, "r-a09.1-%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        candidates.append((stamp, backup_id, path))
    if not candidates:
        return None, check(False, "backup-freshness", "no valid encrypted backup checksum manifest exists")

    stamp, backup_id, manifest = max(candidates, key=lambda item: item[0])
    integrity_marker = root / f"{backup_id}-INTEGRITY-CHECKED.txt"
    expected_names = {
        f"{backup_id}-postgres.sql.gz.gpg",
        f"{backup_id}-redis.rdb.gpg",
        f"{backup_id}-persistent-files.tar.gz.gpg",
        f"{backup_id}-private-config.tar.gz.gpg",
        f"{backup_id}-release.txt",
    }
    entries: dict[str, str] = {}
    try:
        if integrity_marker.is_symlink() or not integrity_marker.is_file():
            raise ValueError("backup integrity marker is missing or unsafe")
        marker_text = integrity_marker.read_text(encoding="utf-8")
        if backup_id not in marker_text or "verified" not in marker_text.lower():
            raise ValueError("backup integrity marker does not verify this backup ID")
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            match = re.fullmatch(r"([a-fA-F0-9]{64})\s+[* ]?(.+)", line)
            if not match or Path(match.group(2)).name != match.group(2):
                raise ValueError("invalid checksum manifest")
            entries[match.group(2)] = match.group(1).lower()
        if set(entries) != expected_names:
            raise ValueError("backup artifact set is incomplete")
        for name, expected_hash in entries.items():
            artifact = root / name
            if artifact.is_symlink() or not artifact.is_file():
                raise ValueError("backup artifact is missing or unsafe")
            digest = hashlib.sha256()
            with artifact.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != expected_hash:
                raise ValueError("backup artifact checksum mismatch")
    except (OSError, UnicodeDecodeError, ValueError):
        return backup_id, check(False, "backup-freshness",
                                f"latest backup {backup_id} is incomplete or failed SHA-256 verification")

    age_hours = (datetime.now(timezone.utc) - stamp).total_seconds() / 3600
    fresh = -0.1 <= age_hours <= max_age_hours
    return backup_id, check(fresh, "backup-freshness",
                            f"latest encrypted set {backup_id} has all expected artifacts with verified SHA-256; age {age_hours:.1f}h; limit {max_age_hours:g}h")


def check_secure_file(path: Path, name: str, expected_mode: int, expected_uid: int = 0) -> dict[str, str]:
    try:
        info = path.lstat()
    except OSError:
        return check(False, name, "required protected file is unavailable")
    safe = path.is_file() and not path.is_symlink() and info.st_uid == expected_uid and info.st_mode & 0o777 == expected_mode
    return check(safe, name, "protected file owner and mode are correct" if safe
                 else "protected file must be a regular non-symlink with the required owner and mode")


def offsite_upload_result_is_verified(completed: dict[str, Any], expected_backup_id: str,
                                     max_age_hours: float) -> bool:
    backup_age_seconds = completed.get("backup_age_seconds")
    transfer_verified = (
        completed.get("uploaded_files") == completed.get("download_verified_files") == 6
        or (completed.get("already_complete") is True
            and completed.get("uploaded_files") == 0
            and completed.get("download_verified_files") == 6)
    )
    return (
        completed.get("backup_id") == expected_backup_id
        and transfer_verified
        and isinstance(backup_age_seconds, int)
        and 0 <= backup_age_seconds <= max_age_hours * 3600
    )


def check_offsite_upload(service: str, expected_backup_id: str | None,
                         max_age_hours: float) -> dict[str, str]:
    result = run_readonly(["systemctl", "show", service, "--property=Result,ExecMainStatus", "--no-pager"])
    if result.returncode:
        return check(None, "offsite-backup", "offsite upload service state is unavailable", "warning")
    properties = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if properties.get("Result") != "success" or properties.get("ExecMainStatus") != "0":
        return check(False, "offsite-backup", "last offsite upload service run did not succeed")
    journal = run_readonly(["journalctl", "-u", service, "-n", "30", "--no-pager", "-o", "cat"])
    if journal.returncode:
        return check(None, "offsite-backup", "offsite upload journal is unavailable", "warning")
    completed = None
    for line in reversed(journal.stdout.splitlines()):
        try:
            candidate = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict) and "backup_id" in candidate:
            completed = candidate
            break
    if completed is None or expected_backup_id is None:
        return check(None, "offsite-backup", "last successful upload cannot be matched to the latest local backup", "warning")
    backup_age_seconds = completed.get("backup_age_seconds")
    verified = offsite_upload_result_is_verified(completed, expected_backup_id, max_age_hours)
    return check(verified, "offsite-backup",
                 f"latest local backup matches the verified Drive copy and every artifact was readback-verified; source ID age {backup_age_seconds / 3600:.1f}h"
                 if verified else "last Drive result is stale, lacks source-age evidence, or does not match the latest complete local backup")


def parse_crontab(text: str) -> list[dict[str, str]]:
    entries = []
    for line in text.splitlines():
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        fields = value.split(maxsplit=5)
        if len(fields) < 6:
            continue
        try:
            command = shlex.split(fields[5])
        except ValueError:
            command = []
        entries.append({"schedule": " ".join(fields[:5]), "command": command[0] if command else ""})
    return entries


def check_cron_inventory(host: dict[str, Any]) -> list[dict[str, str]]:
    cron_state = run_readonly(["systemctl", "is-active", "cron.service"])
    results = [check(cron_state.returncode == 0, "cron-service",
                     "cron.service is active" if cron_state.returncode == 0 else "cron.service is not active")]
    if not shutil.which("crontab"):
        results.append(check(None, "cron-root-jobs", "crontab CLI is unavailable", "warning"))
        return results
    result = run_readonly(["crontab", "-l"])
    if result.returncode and "no crontab" not in result.stderr.lower():
        results.append(check(None, "cron-root-jobs", "root crontab could not be inspected", "warning"))
        actual = []
    else:
        actual = parse_crontab(result.stdout)
    expected = host.get("expected_cron_jobs")
    if expected is None:
        results.append(check(None, "cron-root-jobs", "expected root crontab entries are not recorded", "warning"))
    else:
        matches = actual == expected
        target_exists = all(Path(entry["command"]).is_file() and os.access(entry["command"], os.X_OK)
                            for entry in actual if entry["command"].startswith("/"))
        ok = matches and target_exists
        detail = (f"{len(actual)} root cron entries match the registry and executable targets exist"
                  if ok else "root cron entries differ from the registry or reference a missing executable")
        results.append(check(ok, "cron-root-jobs", detail))

    expected_files = set(host.get("expected_cron_files", []))
    custom_files = []
    cron_dir = Path("/etc/cron.d")
    if cron_dir.is_dir():
        for path in cron_dir.iterdir():
            if not path.is_file() or path.name in expected_files:
                continue
            if not path.name.lower().startswith(("boostudy", "oristera")):
                continue
            if parse_crontab(path.read_text(encoding="utf-8", errors="ignore")):
                custom_files.append(path.name)
    results.append(check(not custom_files, "cron-app-files",
                         "no unregistered BooStudy/ORISTERA cron.d jobs found" if not custom_files
                         else "unregistered app-specific cron.d entries exist: " + ", ".join(sorted(custom_files))))
    return results


def check_service_last_result(service: str) -> dict[str, str]:
    result = run_readonly(["systemctl", "show", service, "--property=Result,ExecMainStatus", "--no-pager"])
    if result.returncode:
        return check(None, f"service-result:{service}", "service result is unavailable", "warning")
    properties = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    succeeded = properties.get("Result") == "success" and properties.get("ExecMainStatus") == "0"
    return check(succeeded, f"service-result:{service}",
                 "last service run succeeded" if succeeded else "last service run failed or has not completed")


def check_systemd_unit(unit: str) -> dict[str, str]:
    if not shutil.which("systemctl"):
        return check(False, f"systemd:{unit}", "systemctl is unavailable", "warning")
    result = run_readonly(["systemctl", "is-active", "--quiet", unit])
    return check(result.returncode == 0, f"systemd:{unit}",
                 "unit is active" if result.returncode == 0 else "unit is not active")


def check_host_app_processes(containers: list[dict[str, Any]]) -> dict[str, str]:
    result = run_readonly(["ps", "-eo", "pid=,comm="])
    if result.returncode:
        return check(None, "host-app-processes", "host process list is unavailable", "warning")
    container_ids = [str(item.get("Id", "")) for item in containers if item.get("Id")]
    suspicious: dict[str, int] = {}
    for line in result.stdout.splitlines():
        pieces = line.strip().split(maxsplit=1)
        if len(pieces) != 2 or not pieces[0].isdigit():
            continue
        pid, command = pieces[0], pieces[1]
        command = command.rsplit("/", 1)[-1]
        cmdline = ""
        if command.startswith(("python", "pypy")):
            try:
                cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "ignore").lower()
            except OSError:
                continue
        is_app_process = command in {"gunicorn", "celery", "celeryd", "redis-server", "postgres",
                                     "livekit-server", "flower"}
        is_app_process = is_app_process or (
            command.startswith(("python", "pypy"))
            and any(token in cmdline for token in ("celery", "telegram", "gunicorn", "poller"))
        )
        if not is_app_process:
            continue
        try:
            cgroup = Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(container_id in cgroup or container_id[:12] in cgroup for container_id in container_ids):
            continue
        suspicious[command] = suspicious.get(command, 0) + 1
    if suspicious:
        summary = ", ".join(f"{name}={count}" for name, count in sorted(suspicious.items()))
        return check(False, "host-app-processes", f"application-like processes run outside registered Docker containers: {summary}")
    return check(True, "host-app-processes", "no application-like writer or worker processes found outside Docker")


def check_postgresql_activity(host: dict[str, Any], containers: list[dict[str, Any]]) -> dict[str, str]:
    service_id = host.get("postgresql_service_id", "postgresql")
    service = next((item for item in host.get("services", []) if item.get("id") == service_id), None)
    matches = _service_matches(containers, service or {})
    if len(matches) != 1 or not _running(matches[0]):
        return check(None, "postgresql-client-activity", "exactly one running registered PostgreSQL container is required", "warning")
    name = matches[0].get("Name", "").lstrip("/")
    query = (
        "SELECT json_build_object("
        "'in_recovery',pg_is_in_recovery(),"
        "'server_version_num',current_setting('server_version_num')::integer,"
        "'app_clients',(SELECT count(*) FROM pg_stat_activity WHERE backend_type='client backend' "
        "AND pid<>pg_backend_pid() AND COALESCE(application_name,'') <> 'oristera-doctor') ,"
        "'active_transactions',(SELECT count(*) FROM pg_stat_activity WHERE backend_type='client backend' "
        "AND pid<>pg_backend_pid() AND xact_start IS NOT NULL AND COALESCE(application_name,'') <> 'oristera-doctor') ,"
        "'replication_senders',(SELECT count(*) FROM pg_stat_replication))::text"
    )
    result = run_readonly([
        "docker", "exec", "-u", "postgres", "-e", "PGAPPNAME=oristera-doctor", name,
        "sh", "-c", 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -X -A -t -c "$1"',
        "oristera-doctor", query,
    ], timeout=20)
    if result.returncode:
        return check(None, "postgresql-client-activity", "read-only PostgreSQL activity query failed", "warning")
    try:
        row = json.loads(result.stdout.strip())
    except json.JSONDecodeError:
        return check(None, "postgresql-client-activity", "PostgreSQL activity query returned an invalid result", "warning")
    role = host.get("postgresql_role")
    app_clients = int(row.get("app_clients", -1))
    if role == "active-primary":
        safe = row.get("in_recovery") is False and app_clients > 0
        detail = (f"active primary has {app_clients} application client sessions, "
                  f"{row.get('active_transactions', 'unknown')} active transactions and "
                  f"{row.get('replication_senders', 'unknown')} replication senders")
        return check(safe, "postgresql-client-activity", detail)
    if role == "recovery-retained":
        safe = row.get("in_recovery") is False and app_clients == 0
        detail = (f"recovery database has {app_clients} application client sessions at this sample; "
                  "it is a standalone writable database retained for recovery")
        return check(safe, "postgresql-client-activity", detail)
    return check(None, "postgresql-client-activity", "PostgreSQL writer role is not declared in the registry", "warning")


def _actual_host() -> tuple[str, set[str]]:
    hostname = run_readonly(["hostname", "-f"]).stdout.strip()
    addresses = set(run_readonly(["hostname", "-I"]).stdout.split())
    return hostname, addresses


def _select_host(registry: dict[str, Any], args: argparse.Namespace) -> tuple[dict[str, Any] | None, str, set[str]]:
    hostname, addresses = _actual_host()
    hosts = registry.get("hosts", [])
    normalized_hostname = hostname.rstrip(".").lower()
    hostname_matches = [
        host for host in hosts
        if str(host.get("fqdn", "")).rstrip(".").lower() == normalized_hostname
    ]
    address_matches = [host for host in hosts if host.get("public_ipv4") in addresses]
    matches = {host.get("id"): host for host in (*hostname_matches, *address_matches)}
    if args.host_id:
        candidate = matches.get(args.host_id)
        if candidate is None:
            return None, hostname, addresses
    else:
        candidate = next(iter(matches.values())) if len(matches) == 1 else None
    return candidate, hostname, addresses


def summarize_status(checks: list[dict[str, str]]) -> str:
    failures = sum(item["status"] == "error" for item in checks)
    incomplete = sum(item["status"] in {"warning", "unknown"} for item in checks)
    return "FAIL" if failures else "DEGRADED" if incomplete else "PASS"


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    registry = json.loads(args.registry.read_text(encoding="utf-8"))
    if registry.get("schema_version") != 1:
        raise ValueError("unsupported infrastructure registry schema")
    host, hostname, addresses = _select_host(registry, args)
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
        if host is None:
            checks.append(check(False, "host-identity", "local hostname or public IP does not match exactly one registry host"))
        else:
            checks.append(check(True, "host-identity", f"matched registry host {host.get('id')} by hostname/IP"))
            containers = load_containers()
            checks.extend(evaluate_topology(host, containers, active_color, upstream_text))
            checks.append(check_host_app_processes(containers))
            checks.append(check_postgresql_activity(host, containers))
            routes = host.get("nginx_routes", [])
            if routes and shutil.which("nginx"):
                nginx_config = run_readonly(["nginx", "-T"], timeout=30)
                if nginx_config.returncode == 0:
                    checks.extend(check_nginx_routes(routes, nginx_config.stdout + "\n" + nginx_config.stderr))
                else:
                    checks.append(check(None, "nginx-host-routing", "nginx configuration could not be inspected", "warning"))
            elif routes:
                checks.append(check(None, "nginx-host-routing", "nginx CLI is unavailable", "warning"))
            ready_url = host.get("readiness_url")
            if ready_url:
                checks.append(check_ready(ready_url))
            elif host.get("role") != "LEGACY / RECOVERY":
                checks.append(check(None, "active-ready", "readiness URL is not recorded for this host", "warning"))
            for service in host.get("services", []):
                selector = service.get("runtime_selector") or {}
                service_ready_url = service.get("readiness_url")
                if service_ready_url:
                    checks.append(check_ready(service_ready_url, name=f"ready:{service.get('id')}"))
                if selector.get("type") == "systemd":
                    unit = selector.get("unit")
                    if unit:
                        expected_state = service.get("expected_runtime_state", "active")
                        result = run_readonly(["systemctl", "is-active", unit])
                        actual_state = result.stdout.strip()
                        checks.append(check(actual_state == expected_state,
                                            f"systemd:{service.get('id')}",
                                            f"{unit} state is {actual_state or 'unknown'}; expected {expected_state}"))
                        expected_enabled = service.get("expected_enabled_state")
                        if expected_enabled:
                            enabled_result = run_readonly(["systemctl", "is-enabled", unit])
                            actual_enabled = enabled_result.stdout.strip()
                            checks.append(check(actual_enabled == expected_enabled,
                                                f"systemd-enabled:{service.get('id')}",
                                                f"{unit} enablement is {actual_enabled or 'unknown'}; expected {expected_enabled}"))
            checks.extend(check_cron_inventory(host))
            latest_backup_id = None
            if host.get("backup_root"):
                latest_backup_id, backup_check = inspect_latest_backup(
                    Path(host["backup_root"]), args.max_backup_age_hours)
                checks.append(backup_check)
            elif host.get("role") != "LEGACY / RECOVERY":
                checks.append(check(None, "backup-freshness", "backup root is not recorded for this host", "warning"))
            if host.get("drive_oauth_config"):
                checks.append(check_secure_file(Path(host["drive_oauth_config"]), "drive-oauth-config", 0o600))
            for service in host.get("services", []):
                upload_unit = service.get("verification_service_unit")
                if upload_unit:
                    if service.get("id") == "drive-backup-upload":
                        checks.append(check_offsite_upload(upload_unit, latest_backup_id,
                                                           args.max_backup_age_hours))
                    else:
                        checks.append(check_service_last_result(upload_unit))

    return {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": summarize_status(checks),
        "registry_status": registry.get("baseline_status", "UNKNOWN"),
        "host_id": host.get("id") if host else None,
        "hostname": hostname,
        "matched_public_ipv4": host.get("public_ipv4") if host else None,
        "read_only": True,
        "checks": checks,
    }


def self_check() -> int:
    import tempfile

    assert offsite_upload_result_is_verified({
        "backup_id": "r-a09.1-20261215T022042Z", "uploaded_files": 6,
        "download_verified_files": 6, "backup_age_seconds": 3600,
    }, "r-a09.1-20261215T022042Z", 30)
    assert offsite_upload_result_is_verified({
        "backup_id": "r-a09.1-20261215T022042Z", "uploaded_files": 0,
        "already_complete": True, "download_verified_files": 6, "backup_age_seconds": 3600,
    }, "r-a09.1-20261215T022042Z", 30)
    assert not offsite_upload_result_is_verified({
        "backup_id": "r-a09.1-20261215T022042Z", "uploaded_files": 0,
        "download_verified_files": 6, "backup_age_seconds": 3600,
    }, "r-a09.1-20261215T022042Z", 30)

    assert summarize_status([]) == "PASS"
    assert summarize_status([check(None, "fixture", "missing", "warning")]) == "DEGRADED"
    assert summarize_status([check(False, "fixture", "failed")]) == "FAIL"

    def container(name: str, running: bool, labels: dict[str, str], revision: str = "rev-a") -> dict[str, Any]:
        return {"Id": name, "Name": f"/{name}", "State": {"Running": running},
                "Config": {"Labels": {**labels, "org.opencontainers.image.revision": revision}},
                "ImageConfig": {"Labels": {"org.opencontainers.image.revision": revision}},
                "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}, "Memory": 1024, "NanoCpus": 0}}

    fixture_registry = {
        "id": "fixture",
        "active_web_slots": {"green": "web-green", "blue": "web-blue"},
        "active_upstream_by_slot": {"green": "proxy_pass http://127.0.0.1:8002;",
                                     "blue": "proxy_pass http://127.0.0.1:8001;"},
        "nginx_routes": [{"host": "app.example.test", "target": "127.0.0.1:8000"}],
        "services": [
            {"id": "web-green", "runtime_selector": {"type": "docker", "names": ["web-green"]},
             "expected_runtime_state": "running", "expected_instances": 1,
             "revision": "rev-a", "restart_policy": "unless-stopped", "memory_limit_bytes": 1024},
            {"id": "web-blue", "runtime_selector": {"type": "docker", "names": ["web-blue"]},
             "expected_runtime_state": "stopped", "expected_instances": 1, "revision": "rev-b"},
            {"id": "celery-worker", "runtime_selector": {"type": "docker", "labels": {
                "com.docker.compose.project": "boostudy", "com.docker.compose.service": "celery-worker"}},
             "expected_runtime_state": "running", "expected_instances": 1, "revision": "rev-a"},
            {"id": "postgresql", "runtime_selector": {"type": "docker", "names": ["postgres"]},
             "expected_runtime_state": "running", "expected_instances": 1},
        ],
    }
    blue_image_labeled = container("web-blue", False, {}, revision="")
    blue_image_labeled["ImageConfig"]["Labels"]["org.opencontainers.image.revision"] = "rev-b"
    fixture_containers = [
        container("web-green", True, {}), blue_image_labeled,
        container("worker", True, {"com.docker.compose.project": "boostudy",
                                    "com.docker.compose.service": "celery-worker"}),
        container("postgres", True, {}),
    ]
    upstream = "proxy_pass http://127.0.0.1:8002;\n"
    checks = evaluate_topology(fixture_registry, fixture_containers, "green", upstream)
    by_name = {item["name"]: item for item in checks}
    assert by_name["active-web-slot"]["status"] == "pass", checks
    assert by_name["singleton:postgresql"]["status"] == "pass", checks
    assert by_name["revision:web-blue"]["status"] == "pass", checks
    missing_image = {**fixture_containers[0], "ImageMetadataAvailable": False}
    metadata_checks = evaluate_topology(fixture_registry, [missing_image], "green", upstream)
    assert any(item["name"] == "image-metadata:web-green" and item["status"] == "unknown"
               for item in metadata_checks), metadata_checks
    assert "postgresql-writer-count" not in by_name
    digest_registry = {"id": "fixture", "services": [{
        "id": "redis", "runtime_selector": {"type": "docker", "names": ["redis"]},
        "expected_runtime_state": "running", "expected_instances": 1,
        "image": "redis:7-alpine", "image_id": "sha256:fixture",
    }]}
    digest_container = {
        "Id": "redis-id", "Name": "/redis", "State": {"Running": True},
        "Config": {"Image": "redis:7-alpine@sha256:fixture", "Labels": {}},
        "Image": "sha256:fixture", "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}},
    }
    digest_checks = evaluate_topology(digest_registry, [digest_container], None, None)
    digest_by_name = {item["name"]: item for item in digest_checks}
    assert digest_by_name["image:redis"]["status"] == "pass", digest_checks
    assert digest_by_name["image-id:redis"]["status"] == "pass", digest_checks
    assert parse_crontab("# comment\n0 4 * * * /opt/boostudy/backup_db.sh\n") == [
        {"schedule": "0 4 * * *", "command": "/opt/boostudy/backup_db.sh"}
    ]
    route_fixture = "server {\n server_name app.example.test;\n location / { proxy_pass http://127.0.0.1:8000; }\n}\n"
    assert check_nginx_routes(fixture_registry["nginx_routes"], route_fixture)[0]["status"] == "pass"
    admin_routes = [{
        "host": "admin.example.test", "target": "127.0.0.1:7000",
        "location_targets": {"/": "127.0.0.1:7000", "/__oristera-ops/": "72.56.239.25"},
    }]
    admin_route_fixture = (
        "server {\n server_name admin.example.test;\n"
        " location / { proxy_pass http://127.0.0.1:7000; }\n"
        " location ^~ /__oristera-ops/ { proxy_pass https://72.56.239.25; }\n}\n"
    )
    assert check_nginx_routes(admin_routes, admin_route_fixture)[0]["status"] == "pass"
    conflicting_admin_fixture = admin_route_fixture.replace("72.56.239.25", "192.0.2.55")
    assert check_nginx_routes(admin_routes, conflicting_admin_fixture)[0]["status"] == "error"
    included_route = "server {\n server_name app.example.test;\n include /etc/nginx/snippets/proxy.conf;\n}\n"
    assert check_nginx_routes(fixture_registry["nginx_routes"], included_route)[0]["status"] == "unknown"
    expanded_route = (
        "# configuration file /etc/nginx/site.conf:\n" + included_route +
        "# configuration file /etc/nginx/snippets/proxy.conf:\nproxy_pass http://127.0.0.1:8000;\n"
    )
    assert check_nginx_routes(fixture_registry["nginx_routes"], expanded_route)[0]["status"] == "pass"
    disabled_route = (
        "server { server_name demo.example.test; location / { return 404; } }\n"
        "server { listen 80; server_name demo.example.test; location / { return 301 https://$host$request_uri; } }\n"
    )
    assert check_nginx_routes(
        [{"host": "demo.example.test", "target": "disabled", "expected_http_status": "404"}],
        disabled_route,
    )[0]["status"] == "pass"
    conflicting_disabled_route = "server { server_name demo.example.test; location / { return 404; proxy_pass http://127.0.0.1:8000; } }\n"
    assert check_nginx_routes(
        [{"host": "demo.example.test", "target": "disabled", "expected_http_status": "404"}],
        conflicting_disabled_route,
    )[0]["status"] == "error"
    nested_include_route = (
        "# configuration file /etc/nginx/site.conf:\n"
        "server {\n server_name app.example.test;\n"
        " include /etc/nginx/snippets/common.conf;\n"
        " include /etc/nginx/snippets/proxy-route.conf;\n}\n"
        "# configuration file /etc/nginx/snippets/common.conf:\n"
        "include /etc/nginx/snippets/security.conf;\n"
        "# configuration file /etc/nginx/snippets/security.conf:\n"
        "add_header X-Content-Type-Options nosniff;\n"
        "# configuration file /etc/nginx/snippets/proxy-route.conf:\n"
        "include /etc/nginx/snippets/upstream.conf;\n"
        "# configuration file /etc/nginx/snippets/upstream.conf:\n"
        "proxy_pass http://127.0.0.1:8000;\n"
    )
    assert check_nginx_routes(fixture_registry["nginx_routes"], nested_include_route)[0]["status"] == "pass"
    with tempfile.TemporaryDirectory() as directory:
        backup_root = Path(directory)
        backup_id = datetime.now(timezone.utc).strftime("r-a09.1-%Y%m%dT%H%M%SZ")
        artifacts = {
            f"{backup_id}-postgres.sql.gz.gpg": b"ciphertext-postgres",
            f"{backup_id}-redis.rdb.gpg": b"ciphertext-redis",
            f"{backup_id}-persistent-files.tar.gz.gpg": b"ciphertext-files",
            f"{backup_id}-private-config.tar.gz.gpg": b"ciphertext-config",
            f"{backup_id}-release.txt": b"release fixture",
        }
        rows = []
        for name, content in artifacts.items():
            (backup_root / name).write_bytes(content)
            rows.append(f"{hashlib.sha256(content).hexdigest()}  {name}")
        (backup_root / f"{backup_id}-SHA256SUMS").write_text("\n".join(rows) + "\n", encoding="utf-8")
        (backup_root / f"{backup_id}-INTEGRITY-CHECKED.txt").write_text(
            f"verified_utc: {datetime.now(timezone.utc).isoformat()}\nverification: {backup_id} verified\n",
            encoding="utf-8",
        )
        _, backup_check = inspect_latest_backup(backup_root, 24)
        assert backup_check["status"] == "pass", backup_check
        (backup_root / next(iter(artifacts))).write_bytes(b"corrupt")
        _, corrupt_check = inspect_latest_backup(backup_root, 24)
        assert corrupt_check["status"] == "error", corrupt_check
    conflicting_route = route_fixture.replace("127.0.0.1:8000", "127.0.0.1:9000")
    assert check_nginx_routes(fixture_registry["nginx_routes"], conflicting_route)[0]["status"] == "error"
    duplicate_worker = container("worker-extra", True, {"com.docker.compose.project": "boostudy",
                                                         "com.docker.compose.service": "celery-worker"})
    fixture_containers.append(duplicate_worker)
    duplicate_checks = evaluate_topology(fixture_registry, fixture_containers, "green", upstream)
    assert any(item["name"] == "singleton:celery-worker" and item["status"] == "error" for item in duplicate_checks)
    bad = evaluate_topology(fixture_registry, fixture_containers[:4], "blue", upstream)
    assert any(item["name"] == "nginx-active-upstream" and item["status"] == "error" for item in bad)
    print("Infrastructure Doctor self-check: PASS")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--active-file", type=Path, default=DEFAULT_ACTIVE_FILE)
    parser.add_argument("--upstream-file", type=Path, default=DEFAULT_UPSTREAM_FILE)
    parser.add_argument("--backup-root", type=Path, default=DEFAULT_BACKUP_ROOT)
    # Backups and Drive upload run daily; 30h allows schedule jitter while still
    # detecting a missed daily generation/upload before the next cycle.
    parser.add_argument("--max-backup-age-hours", type=float, default=30)
    parser.add_argument("--host-id", help="select a registry host explicitly; local IP is still verified")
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
