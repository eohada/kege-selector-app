#!/usr/bin/env python3
"""Verify and upload a complete encrypted backup set to a private Drive folder."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
BACKUP_ID_RE = re.compile(r"^r-a09\.1-\d{8}T\d{6}Z$")
ALLOWED_SUFFIXES = (".gpg", "-release.txt")
CHUNK_SIZE = 8 * 1024 * 1024
DEFAULT_MAX_BACKUP_AGE_HOURS = 12
MAX_BACKUP_CLOCK_SKEW = timedelta(minutes=5)
PROTECTED_BACKUP_IDS = {"r-a09.1-20261213T022457Z"}
SENSITIVE_METADATA_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{16,}"
    r"|\b(?:postgres(?:ql)?|redis)://[^\s:@/]+:[^\s@/]+@"
    r"|^\s*[A-Z0-9_]*(?:PASSWORD|PASSWD|CLIENT_SECRET|API_KEY|PRIVATE_KEY|AUTHORIZATION)\s*[:=]\s*\S+",
    re.IGNORECASE | re.MULTILINE,
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def md5(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup_id_timestamp(backup_id: str) -> datetime:
    if not BACKUP_ID_RE.fullmatch(backup_id):
        raise ValueError("backup manifest name does not contain a valid backup ID")
    return datetime.strptime(backup_id, "r-a09.1-%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def validate_backup_freshness(backup_id: str, max_age_hours: float,
                              now: datetime | None = None) -> int:
    if max_age_hours <= 0:
        raise ValueError("maximum backup age must be positive")
    now = now or datetime.now(timezone.utc)
    stamp = backup_id_timestamp(backup_id)
    age = now - stamp
    if age < -MAX_BACKUP_CLOCK_SKEW:
        raise ValueError("backup ID timestamp is in the future")
    if age > timedelta(hours=max_age_hours):
        raise ValueError("backup ID is older than the allowed freshness window")
    return max(0, int(age.total_seconds()))


def _assert_safe_plaintext_metadata(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise ValueError(f"plaintext backup metadata is unreadable: {path.name}") from None
    if SENSITIVE_METADATA_RE.search(text):
        raise ValueError(f"plaintext backup metadata contains a secret-like value: {path.name}")


def parse_manifest(path: Path) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        pieces = line.split(maxsplit=1)
        if len(pieces) != 2 or not re.fullmatch(r"[a-fA-F0-9]{64}", pieces[0]):
            raise ValueError(f"invalid checksum entry at line {line_number}")
        name = pieces[1].lstrip(" *")
        if Path(name).name != name or name.startswith("."):
            raise ValueError(f"unsafe backup filename at line {line_number}")
        if not name.endswith(ALLOWED_SUFFIXES):
            raise ValueError(f"refusing to upload a non-encrypted or unknown artifact: {name}")
        entries.append((pieces[0].lower(), name))
    if not entries or not any(name.endswith(".gpg") for _, name in entries):
        raise ValueError("checksum manifest has no encrypted artifacts")
    return entries


def verify_local_set(root: Path, manifest: Path) -> list[Path]:
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError("checksum manifest must be a regular file")
    paths: list[Path] = []
    for expected_hash, name in parse_manifest(manifest):
        path = root / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"backup artifact is missing or not a regular file: {name}")
        if sha256(path) != expected_hash:
            raise ValueError(f"SHA-256 mismatch for {name}")
        paths.append(path)
    backup_id = manifest.name.removesuffix("-SHA256SUMS")
    integrity_marker = root / f"{backup_id}-INTEGRITY-CHECKED.txt"
    if integrity_marker.is_symlink() or not integrity_marker.is_file():
        raise ValueError("backup integrity marker is missing or unsafe")
    marker_text = integrity_marker.read_text(encoding="utf-8")
    if backup_id not in marker_text or "verified" not in marker_text.lower():
        raise ValueError("backup integrity marker does not verify this backup ID")
    _assert_safe_plaintext_metadata(manifest)
    _assert_safe_plaintext_metadata(root / f"{backup_id}-release.txt")
    _assert_safe_plaintext_metadata(integrity_marker)
    paths.append(manifest)
    return paths


def _google_clients(config_path: Path) -> tuple[Any, Any]:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    import stat

    if config_path.is_symlink():
        raise ValueError("OAuth configuration must not be a symbolic link")
    info = config_path.stat()
    if stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != 0:
        raise ValueError("OAuth configuration must be root-owned with mode 0600")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    configured_scopes = config.get("scopes")
    if configured_scopes != [DRIVE_SCOPE]:
        raise ValueError("OAuth configuration must be limited to the approved drive.file scope")
    client = config["oauth_client"].get("installed") or config["oauth_client"].get("web")
    if not client or not config.get("refresh_token"):
        raise ValueError("OAuth configuration is incomplete")
    credentials = Credentials(
        token=None,
        refresh_token=config["refresh_token"],
        token_uri=client["token_uri"],
        client_id=client["client_id"],
        client_secret=client["client_secret"],
        scopes=[DRIVE_SCOPE],
    )
    credentials.refresh(Request())
    return build("drive", "v3", credentials=credentials, cache_discovery=False), config


class _HashSink:
    """Consume downloaded ciphertext without writing a second local backup copy."""

    def __init__(self) -> None:
        self.size = 0
        self.sha256 = hashlib.sha256()
        self.md5 = hashlib.md5(usedforsecurity=False)

    def write(self, data: bytes) -> int:
        self.size += len(data)
        self.sha256.update(data)
        self.md5.update(data)
        return len(data)


def _download_bytes(drive: Any, file_id: str) -> bytes:
    from googleapiclient.http import MediaIoBaseDownload
    import io

    stream = io.BytesIO()
    request = drive.files().get_media(fileId=file_id, supportsAllDrives=True)
    downloader = MediaIoBaseDownload(stream, request, chunksize=256 * 1024)
    done = False
    while not done:
        _, done = downloader.next_chunk(num_retries=5)
    return stream.getvalue()


def _verify_remote_download(drive: Any, remote: dict[str, Any], path: Path,
                            expected_sha256: str | None = None) -> None:
    from googleapiclient.http import MediaIoBaseDownload

    if remote.get("shared") is True:
        raise ValueError(f"refusing to verify a shared Drive object: {path.name}")
    sink = _HashSink()
    request = drive.files().get_media(fileId=remote["id"], supportsAllDrives=True)
    downloader = MediaIoBaseDownload(sink, request, chunksize=CHUNK_SIZE)
    done = False
    while not done:
        _, done = downloader.next_chunk(num_retries=5)
    expected_hash = expected_sha256 or sha256(path)
    if (sink.size != path.stat().st_size or sink.sha256.hexdigest() != expected_hash
            or sink.md5.hexdigest() != md5(path)):
        raise ValueError(f"Drive download checksum/size verification failed for {path.name}")


def _query_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _list_children(drive: Any, parent_id: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    token = None
    while True:
        page = drive.files().list(
            q=f"'{_query_escape(parent_id)}' in parents and trashed = false",
            pageSize=1000,
            pageToken=token,
            fields="nextPageToken,files(id,name,mimeType,size,md5Checksum,createdTime,shared)",
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute(num_retries=5)
        result.extend(page.get("files", []))
        token = page.get("nextPageToken")
        if not token:
            return result


def _private_folder(drive: Any, folder_id: str) -> dict[str, Any]:
    folder = drive.files().get(
        fileId=folder_id,
        fields="id,name,mimeType,shared,owners(emailAddress)",
        supportsAllDrives=True,
    ).execute(num_retries=5)
    if folder.get("mimeType") != "application/vnd.google-apps.folder":
        raise ValueError("configured Drive destination is not a folder")
    if folder.get("shared") is True:
        raise ValueError("refusing to upload: configured Drive folder is shared")
    return folder


def _get_or_create_folder(drive: Any, parent_id: str, folder_name: str) -> dict[str, Any]:
    children = _list_children(drive, parent_id)
    matches = [item for item in children if item.get("name") == folder_name
               and item.get("mimeType") == "application/vnd.google-apps.folder"]
    if len(matches) > 1:
        raise ValueError("multiple Drive backup folders have the same name")
    if matches:
        return _private_folder(drive, matches[0]["id"])
    created = drive.files().create(
        body={"name": folder_name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]},
        fields="id,name,mimeType,shared,owners(emailAddress)",
        supportsAllDrives=True,
    ).execute(num_retries=5)
    return _private_folder(drive, created["id"])


def _upload_file(drive: Any, folder_id: str, path: Path, children: list[dict[str, Any]]) -> dict[str, Any]:
    from googleapiclient.http import MediaFileUpload

    size = path.stat().st_size
    checksum = md5(path)
    matches = [item for item in children if item.get("name") == path.name]
    if len(matches) > 1:
        raise ValueError(f"duplicate Drive objects for {path.name}")
    if matches:
        existing = matches[0]
        if existing.get("shared") is True:
            raise ValueError(f"refusing to overwrite a shared Drive object: {path.name}")
        if int(existing.get("size", -1)) != size or existing.get("md5Checksum") != checksum:
            raise ValueError(f"existing Drive object differs from local backup; refusing to overwrite: {path.name}")
        return existing
    media = MediaFileUpload(str(path), mimetype="application/octet-stream", chunksize=CHUNK_SIZE, resumable=True)
    request = drive.files().create(
        body={"name": path.name, "parents": [folder_id]}, media_body=media,
        fields="id,name,size,md5Checksum,shared", supportsAllDrives=True,
    )
    response = None
    while response is None:
        _, response = request.next_chunk(num_retries=5)
    if int(response.get("size", -1)) != size or response.get("md5Checksum") != checksum:
        raise ValueError(f"Drive checksum/size verification failed for {path.name}")
    if response.get("shared") is True:
        raise ValueError(f"uploaded object became shared: {path.name}")
    return response


def _completion_marker(drive: Any, folder_id: str, payload: dict[str, Any], children: list[dict[str, Any]]) -> None:
    from googleapiclient.http import MediaFileUpload
    import tempfile

    marker = json.dumps(payload, sort_keys=True, indent=2).encode("utf-8")
    matches = [item for item in children if item.get("name") == "UPLOAD-COMPLETE.json"]
    if len(matches) > 1:
        raise ValueError("duplicate Drive completion markers")
    if matches:
        existing = matches[0]
        if existing.get("shared") is True:
            raise ValueError("existing Drive completion marker is shared")
        try:
            existing_payload = json.loads(_download_bytes(drive, existing["id"]).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("existing Drive completion marker is invalid") from None
        existing_files = existing_payload.get("files")
        payload_files = payload.get("files")
        def stable_file_rows(rows: Any) -> list[tuple[Any, Any, Any]] | None:
            if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
                return None
            return sorted((item.get("name"), item.get("size"), item.get("sha256")) for item in rows)

        if (existing_payload.get("backup_id") != payload.get("backup_id")
                or existing_payload.get("folder_id") != payload.get("folder_id")
                or existing_payload.get("privacy") != payload.get("privacy")
                or stable_file_rows(existing_files) != stable_file_rows(payload_files)):
            raise ValueError("existing Drive completion marker conflicts with the verified local set")
        return

    with tempfile.NamedTemporaryFile(prefix="boostudy-drive-marker-", suffix=".json") as stream:
        stream.write(marker)
        stream.flush()
        body = {"name": "UPLOAD-COMPLETE.json", "parents": [folder_id]}
        media = MediaFileUpload(stream.name, mimetype="application/json", chunksize=256 * 1024, resumable=True)
        request = drive.files().create(body=body, media_body=media,
                                       fields="id,name,size,md5Checksum,shared", supportsAllDrives=True)
        response = None
        while response is None:
            _, response = request.next_chunk(num_retries=5)
        expected_md5 = hashlib.md5(marker, usedforsecurity=False).hexdigest()
        if (int(response.get("size", -1)) != len(marker)
                or response.get("md5Checksum") != expected_md5
                or response.get("shared") is True):
            raise ValueError("Drive completion marker verification failed")
        if _download_bytes(drive, response["id"]) != marker:
            raise ValueError("Drive completion marker readback verification failed")


def _verified_remote_complete_sets(drive: Any, root_id: str) -> list[tuple[datetime, dict[str, Any]]]:
    folders = [item for item in _list_children(drive, root_id)
               if item.get("mimeType") == "application/vnd.google-apps.folder"
               and BACKUP_ID_RE.fullmatch(item.get("name", ""))]
    complete: list[tuple[datetime, dict[str, Any]]] = []
    for folder in folders:
        if folder.get("shared") is True:
            continue
        children = _list_children(drive, folder["id"])
        marker_matches = [child for child in children if child.get("name") == "UPLOAD-COMPLETE.json"]
        if len(marker_matches) != 1 or marker_matches[0].get("shared") is True:
            continue
        try:
            marker = json.loads(_download_bytes(drive, marker_matches[0]["id"]).decode("utf-8"))
            stamp = datetime.strptime(folder["name"], "r-a09.1-%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            continue
        expected_names = {
            f"{folder['name']}-postgres.sql.gz.gpg",
            f"{folder['name']}-redis.rdb.gpg",
            f"{folder['name']}-persistent-files.tar.gz.gpg",
            f"{folder['name']}-private-config.tar.gz.gpg",
            f"{folder['name']}-release.txt",
            f"{folder['name']}-SHA256SUMS",
        }
        marker_files = marker.get("files")
        marker_by_name = {
            item.get("name"): item for item in marker_files
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        } if isinstance(marker_files, list) else {}
        if (marker.get("backup_id") != folder["name"] or marker.get("folder_id") != folder["id"]
                or not isinstance(marker_files, list)
                or not all(isinstance(item, dict) for item in marker_files)
                or len(marker_by_name) != len(marker_files)
                or set(marker_by_name) != expected_names):
            continue
        child_by_name = {item.get("name"): item for item in children}
        if not expected_names.issubset(child_by_name):
            continue
        if any(child_by_name[name].get("shared") is True
               or int(child_by_name[name].get("size", -1)) != int(marker_by_name[name].get("size", -2))
               or not re.fullmatch(r"[a-fA-F0-9]{32}", marker_by_name[name].get("md5", ""))
               or child_by_name[name].get("md5Checksum") != marker_by_name[name].get("md5")
               for name in expected_names):
            continue
        complete.append((stamp, folder))
    return complete


def _apply_retention(drive: Any, root_id: str, retention_days: int, keep_minimum: int = 2,
                     protected_backup_ids: set[str] | None = None) -> int:
    protected_backup_ids = PROTECTED_BACKUP_IDS | (protected_backup_ids or set())
    complete = _verified_remote_complete_sets(drive, root_id)
    complete.sort(key=lambda pair: pair[0], reverse=True)
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    retained = set(item["id"] for _, item in complete[:keep_minimum])
    trashed = 0
    for created, folder in complete:
        if (created < cutoff and folder["id"] not in retained
                and folder["name"] not in protected_backup_ids):
            drive.files().update(fileId=folder["id"], body={"trashed": True}, fields="id,trashed",
                                 supportsAllDrives=True).execute(num_retries=5)
            trashed += 1
    return trashed


def _require_new_remote_backup(backup_id: str,
                               complete_sets: list[tuple[datetime, dict[str, Any]]]) -> None:
    source_stamp = backup_id_timestamp(backup_id)
    if complete_sets:
        latest_stamp = max(stamp for stamp, _ in complete_sets)
        if source_stamp <= latest_stamp:
            raise ValueError("backup ID is not newer than the latest completed Drive backup")


def upload(root: Path, config_path: Path, manifest: Path | None, retention_days: int,
           protected_backup_ids: set[str] | None = None,
           max_backup_age_hours: float = DEFAULT_MAX_BACKUP_AGE_HOURS) -> dict[str, Any]:
    candidates = [path for path in root.glob("r-a09.1-*-SHA256SUMS")
                  if path.is_file() and not path.is_symlink()]
    if not candidates:
        raise ValueError("no backup checksum manifest is available")
    newest_manifest = max(candidates, key=lambda path: backup_id_timestamp(
        path.name.removesuffix("-SHA256SUMS")))
    manifest_path = manifest or newest_manifest
    if manifest_path.resolve() != newest_manifest.resolve():
        raise ValueError("only the newest local backup set may be uploaded")
    backup_id = manifest_path.name.removesuffix("-SHA256SUMS")
    backup_age_seconds = validate_backup_freshness(backup_id, max_backup_age_hours)
    local_paths = verify_local_set(root, manifest_path)
    expected_names = {
        f"{backup_id}-postgres.sql.gz.gpg",
        f"{backup_id}-redis.rdb.gpg",
        f"{backup_id}-persistent-files.tar.gz.gpg",
        f"{backup_id}-private-config.tar.gz.gpg",
        f"{backup_id}-release.txt",
        manifest_path.name,
    }
    if {path.name for path in local_paths} != expected_names:
        raise ValueError("backup checksum manifest does not describe the complete required artifact set")
    drive, config = _google_clients(config_path)
    root_folder = _private_folder(drive, config["folder_id"])
    completed_sets = _verified_remote_complete_sets(drive, root_folder["id"])
    existing_sets = [folder for _, folder in completed_sets if folder.get("name") == backup_id]
    if len(existing_sets) > 1:
        raise ValueError("multiple completed Drive folders have the same backup ID")
    if existing_sets:
        existing_folder = existing_sets[0]
        children = _list_children(drive, existing_folder["id"])
        for path in local_paths:
            matches = [item for item in children if item.get("name") == path.name]
            if len(matches) != 1:
                raise ValueError(f"expected exactly one existing Drive object for {path.name}")
            _verify_remote_download(drive, matches[0], path)
        trashed = _apply_retention(drive, root_folder["id"], retention_days,
                                   protected_backup_ids=protected_backup_ids)
        return {"backup_id": backup_id, "uploaded_files": 0, "already_complete": True,
                "retention_days": retention_days, "download_verified_files": len(local_paths),
                "backup_age_seconds": backup_age_seconds, "old_complete_sets_trashed": trashed}
    _require_new_remote_backup(backup_id, completed_sets)
    folder = _get_or_create_folder(drive, root_folder["id"], backup_id)
    children = _list_children(drive, folder["id"])
    uploaded: list[dict[str, Any]] = []
    for path in local_paths:
        uploaded.append(_upload_file(drive, folder["id"], path, children))
        children = _list_children(drive, folder["id"])
    remote_by_name = {item.get("name"): item for item in children}
    for path in local_paths:
        remote = remote_by_name.get(path.name)
        if not remote:
            raise ValueError(f"Drive object is missing after upload: {path.name}")
        _verify_remote_download(drive, remote, path)
    completion = {
        "backup_id": backup_id,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "folder_id": folder["id"],
        "files": [{"name": path.name, "size": path.stat().st_size,
                   "sha256": sha256(path), "md5": md5(path)} for path in local_paths],
        "privacy": "unshared owner Drive folder",
    }
    _completion_marker(drive, folder["id"], completion, children)
    trashed = _apply_retention(drive, root_folder["id"], retention_days,
                               protected_backup_ids=protected_backup_ids)
    return {"backup_id": backup_id, "uploaded_files": len(uploaded), "retention_days": retention_days,
            "download_verified_files": len(local_paths), "backup_age_seconds": backup_age_seconds,
            "old_complete_sets_trashed": trashed}


def verify_auth(config_path: Path) -> dict[str, Any]:
    drive, config = _google_clients(config_path)
    folder = _private_folder(drive, config["folder_id"])
    children = _list_children(drive, folder["id"])
    return {"authorization": "PASS", "scope": "drive.file", "destination_private": True,
            "visible_direct_children": len(children)}


def self_check() -> int:
    import tempfile
    from datetime import timedelta
    from unittest.mock import patch

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        backup_id = "r-a09.1-20261213T022457Z"
        artifacts = []
        for suffix in ("postgres.sql.gz.gpg", "redis.rdb.gpg", "persistent-files.tar.gz.gpg",
                       "private-config.tar.gz.gpg", "release.txt"):
            artifact = root / f"{backup_id}-{suffix}"
            artifact.write_bytes(b"encrypted-fixture" if suffix.endswith(".gpg") else b"release=verified\n")
            artifacts.append(artifact)
        integrity = root / f"{backup_id}-INTEGRITY-CHECKED.txt"
        integrity.write_text(f"verified_utc: 2026-12-13T02:25:00Z\nverification: {backup_id} verified\n",
                             encoding="utf-8")
        manifest = root / f"{backup_id}-SHA256SUMS"
        manifest.write_text("".join(f"{sha256(path)}  {path.name}\n" for path in artifacts),
                            encoding="utf-8")
        assert verify_local_set(root, manifest) == [*artifacts, manifest]
        fixed_now = backup_id_timestamp(backup_id) + timedelta(hours=3)
        assert validate_backup_freshness(backup_id, 12, fixed_now) == 10_800
        try:
            validate_backup_freshness("r-a09.1-20261212T022457Z", 12, fixed_now)
        except ValueError as exc:
            assert "older" in str(exc)
        else:
            raise AssertionError("stale backup ID should be rejected")
        try:
            _require_new_remote_backup(backup_id, [(backup_id_timestamp(backup_id), {"id": "fixture"})])
        except ValueError as exc:
            assert "not newer" in str(exc)
        else:
            raise AssertionError("already uploaded backup ID should be rejected")
        remote_folder = {"id": "folder-fixture", "name": backup_id}
        remote_children = [
            {"id": f"file-{index}", "name": path.name,
             "size": path.stat().st_size, "md5Checksum": md5(path), "shared": False}
            for index, path in enumerate([*artifacts, manifest])
        ]
        module = sys.modules[__name__]
        with (
            patch.object(module, "_google_clients", return_value=(object(), {"folder_id": "root"})),
            patch.object(module, "_private_folder", return_value={"id": "root"}),
            patch.object(module, "_verified_remote_complete_sets",
                         return_value=[(backup_id_timestamp(backup_id), remote_folder)]),
            patch.object(module, "_list_children", return_value=remote_children),
            patch.object(module, "_verify_remote_download") as verify_remote,
            patch.object(module, "_apply_retention", return_value=0),
            patch.object(module, "_require_new_remote_backup",
                         side_effect=AssertionError("complete backup should take the no-op path")),
            patch.object(module, "_upload_file",
                         side_effect=AssertionError("complete backup must not upload again")),
            patch.object(module, "_completion_marker",
                         side_effect=AssertionError("complete marker must remain unchanged")),
            patch.object(module, "validate_backup_freshness", return_value=10_800),
        ):
            result = upload(root, Path("unused-oauth-config"), None, retention_days=30)
        assert result["already_complete"] is True
        assert result["uploaded_files"] == 0
        assert result["download_verified_files"] == 6
        assert verify_remote.call_count == 6
        artifact.write_bytes(b"changed")
        try:
            verify_local_set(root, manifest)
        except ValueError as exc:
            assert "SHA-256 mismatch" in str(exc)
        else:
            raise AssertionError("corrupt backup should be rejected")
    print("Encrypted backup uploader self-check: PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup-root", type=Path, default=Path("/var/backups/boostudy/r-a09.1"))
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--oauth-config", type=Path, default=Path("/etc/oristera-backups/google-drive-oauth.json"))
    parser.add_argument("--retention-days", type=int, default=30)
    parser.add_argument("--max-backup-age-hours", type=float, default=DEFAULT_MAX_BACKUP_AGE_HOURS,
                        help="require the backup ID timestamp to fall within this age window")
    parser.add_argument("--protect-backup-id", action="append", default=[])
    parser.add_argument("--verify-auth", action="store_true", help="refresh OAuth and verify access to the private folder")
    parser.add_argument("--self-check", action="store_true")
    args = parser.parse_args(argv)
    if args.self_check:
        return self_check()
    if any(not BACKUP_ID_RE.fullmatch(value) for value in args.protect_backup_id):
        parser.error("--protect-backup-id must be a complete backup ID")
    if args.verify_auth:
        try:
            print(json.dumps(verify_auth(args.oauth_config), sort_keys=True))
        except Exception as exc:
            print(f"Encrypted backup OAuth verification failed: {type(exc).__name__}", file=sys.stderr)
            return 1
        return 0
    if args.retention_days < 7:
        parser.error("retention must be at least seven days")
    if args.max_backup_age_hours <= 0:
        parser.error("--max-backup-age-hours must be positive")
    try:
        result = upload(args.backup_root, args.oauth_config, args.manifest, args.retention_days,
                        set(args.protect_backup_id), args.max_backup_age_hours)
    except Exception as exc:
        # Exception messages from API clients can include request metadata; report only the type.
        print(f"Encrypted backup upload failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
