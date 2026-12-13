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


DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
BACKUP_ID_RE = re.compile(r"^r-a09\.1-\d{8}T\d{6}Z$")
ALLOWED_SUFFIXES = (".gpg", "-release.txt")
CHUNK_SIZE = 8 * 1024 * 1024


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
    media = MediaFileUpload(str(path), mimetype="application/octet-stream", chunksize=CHUNK_SIZE, resumable=True)
    if matches and int(matches[0].get("size", -1)) == size and matches[0].get("md5Checksum") == checksum:
        return matches[0]
    if matches:
        request = drive.files().update(fileId=matches[0]["id"], media_body=media,
                                       fields="id,name,size,md5Checksum,shared", supportsAllDrives=True)
    else:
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
    with tempfile.NamedTemporaryFile(prefix="boostudy-drive-marker-", suffix=".json") as stream:
        stream.write(marker)
        stream.flush()
        body = {"name": "UPLOAD-COMPLETE.json", "parents": [folder_id]}
        matches = [item for item in children if item.get("name") == "UPLOAD-COMPLETE.json"]
        media = MediaFileUpload(stream.name, mimetype="application/json", chunksize=256 * 1024, resumable=True)
        if matches:
            request = drive.files().update(fileId=matches[0]["id"], media_body=media, body={},
                                           fields="id,name,size,md5Checksum,shared", supportsAllDrives=True)
        else:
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


def _apply_retention(drive: Any, root_id: str, retention_days: int, keep_minimum: int = 2) -> int:
    folders = [item for item in _list_children(drive, root_id)
               if item.get("mimeType") == "application/vnd.google-apps.folder"
               and BACKUP_ID_RE.fullmatch(item.get("name", ""))]
    complete: list[tuple[datetime, dict[str, Any]]] = []
    for folder in folders:
        children = _list_children(drive, folder["id"])
        if any(child.get("name") == "UPLOAD-COMPLETE.json" for child in children):
            try:
                stamp = datetime.strptime(folder["name"], "r-a09.1-%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            complete.append((stamp, folder))
    complete.sort(key=lambda pair: pair[0], reverse=True)
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    retained = set(item["id"] for _, item in complete[:keep_minimum])
    trashed = 0
    for created, folder in complete:
        if created < cutoff and folder["id"] not in retained:
            drive.files().update(fileId=folder["id"], body={"trashed": True}, fields="id,trashed",
                                 supportsAllDrives=True).execute(num_retries=5)
            trashed += 1
    return trashed


def upload(root: Path, config_path: Path, manifest: Path | None, retention_days: int) -> dict[str, Any]:
    manifests = [manifest] if manifest else sorted(root.glob("*-SHA256SUMS"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not manifests or manifests[0] is None or not manifests[0].is_file():
        raise ValueError("no backup checksum manifest is available")
    manifest_path = manifests[0]
    backup_id = manifest_path.name.removesuffix("-SHA256SUMS")
    if not BACKUP_ID_RE.fullmatch(backup_id):
        raise ValueError("backup manifest name does not contain a valid backup ID")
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
    folder = _get_or_create_folder(drive, root_folder["id"], backup_id)
    children = _list_children(drive, folder["id"])
    uploaded: list[dict[str, Any]] = []
    for path in local_paths:
        uploaded.append(_upload_file(drive, folder["id"], path, children))
        children = _list_children(drive, folder["id"])
    completion = {
        "backup_id": backup_id,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "folder_id": folder["id"],
        "files": [{"name": path.name, "size": path.stat().st_size, "sha256": sha256(path)} for path in local_paths],
        "privacy": "unshared owner Drive folder",
    }
    _completion_marker(drive, folder["id"], completion, children)
    trashed = _apply_retention(drive, root_folder["id"], retention_days)
    return {"backup_id": backup_id, "uploaded_files": len(uploaded), "retention_days": retention_days,
            "old_complete_sets_trashed": trashed}


def self_check() -> int:
    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        artifact = root / "r-a09.1-20261213T022457Z-postgres.sql.gz.gpg"
        artifact.write_bytes(b"encrypted-fixture")
        manifest = root / "r-a09.1-20261213T022457Z-SHA256SUMS"
        manifest.write_text(f"{sha256(artifact)}  {artifact.name}\n", encoding="utf-8")
        assert verify_local_set(root, manifest) == [artifact, manifest]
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
    parser.add_argument("--oauth-config", type=Path, default=Path("/etc/boostudy-backups/google-drive-oauth.json"))
    parser.add_argument("--retention-days", type=int, default=30)
    parser.add_argument("--self-check", action="store_true")
    args = parser.parse_args(argv)
    if args.self_check:
        return self_check()
    if args.retention_days < 7:
        parser.error("retention must be at least seven days")
    try:
        result = upload(args.backup_root, args.oauth_config, args.manifest, args.retention_days)
    except Exception as exc:
        # Exception messages from API clients can include request metadata; report only the type.
        print(f"Encrypted backup upload failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
