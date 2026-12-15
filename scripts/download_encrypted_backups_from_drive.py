#!/usr/bin/env python3
"""Download and verify encrypted ORISTERA Drive backups (newest by default)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DEFAULT_CONFIG = Path.home() / ".config/oristera-backups/google-drive-oauth.json"
DEFAULT_OUTPUT_ROOT = Path.home() / ".cache/oristera-backups/restore-drill"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
BACKUP_ID_RE = re.compile(r"^r-a09\.1-(\d{8}T\d{6}Z)$")
SHA256_RE = re.compile(r"^[a-fA-F0-9]{64}$")
MD5_RE = re.compile(r"^[a-fA-F0-9]{32}$")
SENSITIVE_METADATA_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{16,}"
    r"|\b(?:postgres(?:ql)?|redis)://[^\s:@/]+:[^\s@/]+@"
    r"|^\s*[A-Z0-9_]*(?:PASSWORD|PASSWD|CLIENT_SECRET|API_KEY|PRIVATE_KEY|AUTHORIZATION)\s*[:=]\s*\S+",
    re.IGNORECASE | re.MULTILINE,
)


class DownloadError(RuntimeError):
    pass


def _check_config(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise DownloadError("Google Drive OAuth config must be a regular, non-symlink file")
    info = path.stat()
    if stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.getuid():
        raise DownloadError("Google Drive OAuth config must belong to this user with mode 0600")
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise DownloadError("Google Drive OAuth config is unreadable or invalid") from None
    if config.get("scopes") != [DRIVE_SCOPE]:
        raise DownloadError("Google Drive OAuth config must use only the approved drive.file scope")
    client = config.get("oauth_client", {}).get("installed") or config.get("oauth_client", {}).get("web")
    if not client or not config.get("refresh_token") or not config.get("folder_id"):
        raise DownloadError("Google Drive OAuth config is incomplete")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", config["folder_id"]):
        raise DownloadError("Google Drive backup folder ID is invalid")
    return config


def _request(url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None,
             timeout: int = 60):
    for attempt in range(5):
        request = Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
        try:
            return urlopen(request, timeout=timeout)
        except HTTPError as exc:
            if exc.code in {429, 500, 502, 503, 504} and attempt < 4:
                time.sleep(min(2 ** attempt, 12))
                continue
            raise DownloadError(f"Google Drive request failed with HTTP {exc.code}") from None
        except (URLError, TimeoutError, OSError):
            if attempt < 4:
                time.sleep(min(2 ** attempt, 12))
                continue
            raise DownloadError("Google Drive request failed after retries") from None
    raise DownloadError("Google Drive request failed after retries")


def _refresh_access_token(config: dict) -> str:
    client = config["oauth_client"].get("installed") or config["oauth_client"].get("web")
    body = urlencode({
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "refresh_token": config["refresh_token"],
        "grant_type": "refresh_token",
    }).encode("ascii")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    with _request(client["token_uri"], data=body, headers=headers, timeout=30) as response:
        try:
            payload = json.loads(response.read())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise DownloadError("Google OAuth returned an invalid token response") from None
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        raise DownloadError("Google OAuth refresh did not return an access token")
    return token


def _api_json(token: str, endpoint: str, params: dict[str, str] | None = None) -> dict:
    url = f"https://www.googleapis.com/drive/v3/{endpoint}"
    if params:
        url += "?" + urlencode(params)
    with _request(url, headers={"Authorization": f"Bearer {token}"}) as response:
        try:
            return json.loads(response.read())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise DownloadError("Google Drive returned invalid JSON metadata") from None


def _media_bytes(token: str, file_id: str, limit: int) -> bytes:
    url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media&supportsAllDrives=true"
    chunks: list[bytes] = []
    size = 0
    with _request(url, headers={"Authorization": f"Bearer {token}"}) as response:
        while True:
            chunk = response.read(64 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise DownloadError("Drive completion marker exceeded its safe size limit")
            chunks.append(chunk)
    return b"".join(chunks)


def _list_children(token: str, folder_id: str) -> list[dict]:
    result: list[dict] = []
    page_token = None
    while True:
        params = {
            "q": f"'{folder_id}' in parents and trashed = false",
            "pageSize": "1000",
            "fields": "nextPageToken,files(id,name,mimeType,size,md5Checksum,shared,parents)",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if page_token:
            params["pageToken"] = page_token
        response = _api_json(token, "files", params)
        result.extend(response.get("files", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            return result


def _expected_names(backup_id: str) -> set[str]:
    return {
        f"{backup_id}-postgres.sql.gz.gpg",
        f"{backup_id}-redis.rdb.gpg",
        f"{backup_id}-persistent-files.tar.gz.gpg",
        f"{backup_id}-private-config.tar.gz.gpg",
        f"{backup_id}-release.txt",
        f"{backup_id}-SHA256SUMS",
    }


def _verified_candidate(token: str, folder: dict, root_id: str) -> tuple[dict, list[dict]] | None:
    backup_id = folder.get("name", "")
    if not BACKUP_ID_RE.fullmatch(backup_id) or folder.get("shared") is True:
        return None
    children = _list_children(token, folder["id"])
    by_name: dict[str, dict] = {}
    for item in children:
        name = item.get("name")
        if not isinstance(name, str) or Path(name).name != name or name in by_name:
            return None
        by_name[name] = item
    marker = by_name.get("UPLOAD-COMPLETE.json")
    if not marker or marker.get("shared") is True:
        return None
    expected_names = _expected_names(backup_id)
    if set(by_name) != expected_names | {"UPLOAD-COMPLETE.json"}:
        return None
    try:
        payload = json.loads(_media_bytes(token, marker["id"], 64 * 1024))
    except (DownloadError, KeyError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if payload.get("backup_id") != backup_id or payload.get("folder_id") != folder.get("id"):
        return None
    recorded = payload.get("files")
    if not isinstance(recorded, list) or len(recorded) != len(expected_names):
        return None
    recorded_by_name: dict[str, dict] = {}
    for entry in recorded:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            return None
        name = entry["name"]
        if Path(name).name != name or name in recorded_by_name:
            return None
        if not isinstance(entry.get("size"), int) or entry["size"] <= 0:
            return None
        if not SHA256_RE.fullmatch(str(entry.get("sha256", ""))):
            return None
        if not MD5_RE.fullmatch(str(entry.get("md5", ""))):
            return None
        recorded_by_name[name] = entry
    if set(recorded_by_name) != expected_names:
        return None
    files = []
    for name in sorted(expected_names):
        item = by_name[name]
        entry = recorded_by_name[name]
        if item.get("shared") is True or str(item.get("size", "")) != str(entry["size"]):
            return None
        if (item.get("md5Checksum") or "").lower() != entry["md5"].lower():
            return None
        if root_id not in folder.get("parents", []) or folder["id"] not in item.get("parents", []):
            return None
        item["_expected"] = entry
        files.append(item)
    return marker, files


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _md5(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_file(token: str, remote: dict, destination: Path) -> None:
    expected = remote["_expected"]
    if destination.exists() or destination.is_symlink():
        if (destination.is_file() and not destination.is_symlink()
                and destination.stat().st_size == expected["size"]
                and _sha256(destination) == expected["sha256"].lower()
                and _md5(destination) == expected["md5"].lower()):
            return
        raise DownloadError(f"Refusing to overwrite an existing unverified file: {destination.name}")
    url = f"https://www.googleapis.com/drive/v3/files/{remote['id']}?alt=media&supportsAllDrives=true"
    fd, temp_name = tempfile.mkstemp(prefix=f".{destination.name}.part.", dir=destination.parent)
    temp = Path(temp_name)
    size = 0
    sha = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)
    try:
        with os.fdopen(fd, "wb") as output, _request(
            url, headers={"Authorization": f"Bearer {token}"}, timeout=180
        ) as response:
            os.fchmod(output.fileno(), 0o600)
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                output.write(chunk)
                sha.update(chunk)
                md5.update(chunk)
            output.flush()
            os.fsync(output.fileno())
        if (size != expected["size"] or sha.hexdigest() != expected["sha256"].lower()
                or md5.hexdigest() != expected["md5"].lower()):
            raise DownloadError(f"Drive readback checksum/size mismatch: {destination.name}")
        os.replace(temp, destination)
        os.chmod(destination, 0o600)
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _verify_sha256_manifest(root: Path, backup_id: str, expected_names: set[str]) -> None:
    manifest_path = root / f"{backup_id}-SHA256SUMS"
    entries: dict[str, str] = {}
    try:
        lines = manifest_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        raise DownloadError("Downloaded SHA-256 manifest is unreadable") from None
    for line in lines:
        parts = line.split(maxsplit=1)
        if len(parts) != 2 or not SHA256_RE.fullmatch(parts[0]):
            raise DownloadError("Downloaded SHA-256 manifest has an invalid entry")
        name = parts[1].lstrip(" *")
        if Path(name).name != name or name in entries:
            raise DownloadError("Downloaded SHA-256 manifest has an unsafe or duplicate filename")
        entries[name] = parts[0].lower()
    required = expected_names - {manifest_path.name}
    if set(entries) != required:
        raise DownloadError("Downloaded SHA-256 manifest does not describe the complete backup set")
    for name, expected_hash in entries.items():
        if _sha256(root / name) != expected_hash:
            raise DownloadError(f"SHA-256 manifest verification failed: {name}")
    for name in (f"{backup_id}-release.txt", manifest_path.name):
        try:
            text = (root / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            raise DownloadError(f"Downloaded plaintext metadata is unreadable: {name}") from None
        if SENSITIVE_METADATA_RE.search(text):
            raise DownloadError(f"Downloaded plaintext metadata contains a secret-like value: {name}")


def download(
    config_path: Path,
    output_root: Path,
    requested_backup_id: str | None = None,
) -> tuple[str, Path, int]:
    if requested_backup_id is not None and not BACKUP_ID_RE.fullmatch(requested_backup_id):
        raise DownloadError("Requested backup ID is invalid")

    config = _check_config(config_path.expanduser())
    token = _refresh_access_token(config)
    root_id = config["folder_id"]
    root = _api_json(token, f"files/{root_id}", {
        "fields": "id,name,mimeType,shared,parents",
        "supportsAllDrives": "true",
    })
    if root.get("mimeType") != "application/vnd.google-apps.folder" or root.get("shared") is True:
        raise DownloadError("Configured Drive backup folder is not private or is not a folder")
    folders = [item for item in _list_children(token, root_id)
               if item.get("mimeType") == "application/vnd.google-apps.folder"
               and BACKUP_ID_RE.fullmatch(item.get("name", ""))]
    candidates = sorted(folders, key=lambda item: BACKUP_ID_RE.fullmatch(item["name"]).group(1), reverse=True)
    if requested_backup_id is not None:
        candidates = [item for item in candidates if item["name"] == requested_backup_id]
        if not candidates:
            raise DownloadError(f"Requested backup {requested_backup_id} is unavailable")
    selected_id = None
    selected_files = None
    for folder in candidates:
        complete = _verified_candidate(token, folder, root_id)
        if complete:
            selected_id = folder["name"]
            selected_files = complete[1]
            break
    if selected_id is None or selected_files is None:
        raise DownloadError("No complete, private, checksum-verifiable Drive backup set is available")

    output_root = output_root.expanduser()
    output_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if output_root.is_symlink() or not output_root.is_dir() or output_root.stat().st_uid != os.getuid():
        raise DownloadError("Download destination must be a user-owned, non-symlink directory")
    os.chmod(output_root, 0o700)
    destination = output_root / selected_id
    if destination.exists() or destination.is_symlink():
        if destination.is_symlink() or not destination.is_dir() or destination.stat().st_uid != os.getuid():
            raise DownloadError("Existing backup destination is not a user-owned, regular directory")
    else:
        destination.mkdir(mode=0o700)
    os.chmod(destination, 0o700)

    expected_names = _expected_names(selected_id)
    total = len(selected_files)
    for index, remote in enumerate(selected_files, 1):
        _download_file(token, remote, destination / remote["name"])
        print(f"Verified Drive artifact {index}/{total}: {remote['name']}", file=sys.stderr)
    _verify_sha256_manifest(destination, selected_id, expected_names)
    marker_path = destination / f"{selected_id}-INTEGRITY-CHECKED.txt"
    marker_text = (
        f"verified_utc: {datetime.now(timezone.utc).isoformat()}\n"
        f"verification: {selected_id} verified from private Google Drive readback\n"
    )
    if marker_path.exists() and not marker_path.is_symlink():
        if marker_path.read_text(encoding="utf-8") != marker_text:
            marker_text = marker_path.read_text(encoding="utf-8")
            if selected_id not in marker_text or "verified" not in marker_text.lower():
                raise DownloadError("Existing local integrity marker does not verify this backup")
    else:
        marker_path.write_text(marker_text, encoding="utf-8")
        os.chmod(marker_path, 0o600)
    return selected_id, destination, total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument(
        "--backup-id",
        help="download this exact complete backup instead of selecting the newest one",
    )
    args = parser.parse_args(argv)
    try:
        backup_id, path, count = download(args.config, args.output_root, args.backup_id)
    except (DownloadError, OSError, ValueError, KeyError) as exc:
        print(f"Drive restore download failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"backup_id": backup_id, "verified_files": count,
                      "directory": str(path)}, ensure_ascii=False), file=sys.stderr)
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
