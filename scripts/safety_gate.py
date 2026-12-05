"""Fail-closed target checks for one-off scripts that mutate data."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, unquote, urlsplit


_SAFE_TARGET_MARKERS = re.compile(r'(^|[-_.])(test|tests|qa|fixture|disposable)([-_.]|$)', re.IGNORECASE)
_PRODUCTION_MARKERS = re.compile(r'(^|[-_.])(prod|production|live)([-_.]|$)', re.IGNORECASE)


def database_identity(database_url: str) -> str:
    """Return a non-secret identifier for a database URL."""
    if not isinstance(database_url, str) or not database_url.strip():
        raise ValueError('Database URL is required')
    parsed = urlsplit(database_url.strip())
    scheme = parsed.scheme.lower()
    if scheme.startswith('sqlite'):
        raw_path = unquote(parsed.path or '')
        if raw_path in {'', '/:memory:'} or ':memory:' in raw_path:
            raise ValueError('In-memory databases cannot be mutation targets')
        path = Path(raw_path).expanduser().resolve()
        return f'sqlite:{path}'
    socket_path = parse_qs(parsed.query).get('host', [''])[0]
    if not parsed.hostname and not socket_path.startswith('/tmp/'):
        raise ValueError('Database host must be explicit or use a local /tmp socket')
    database_name = unquote(parsed.path.lstrip('/'))
    if not database_name:
        raise ValueError('Database name is required')
    port = parsed.port or parse_qs(parsed.query).get('port', [''])[0]
    host = parsed.hostname.lower() if parsed.hostname else 'localhost'
    identity = f'{scheme}://{host}:{port}/{database_name}'
    if socket_path:
        identity += f'?host={quote(socket_path, safe="/")}'
    return identity


def require_disposable_database(
    database_url: str,
    *,
    script_name: str,
    apply: bool,
    confirm_target: str | None = None,
) -> str:
    """Require an explicitly allowlisted local test database before writes."""
    identity = database_identity(database_url)
    if not apply:
        return identity

    environment = (os.environ.get('ENVIRONMENT') or '').strip().lower()
    if environment not in {'local', 'development', 'dev', 'test', 'testing', 'sandbox'}:
        raise RuntimeError(f'{script_name}: mutations are disabled for this environment')
    if _PRODUCTION_MARKERS.search(identity):
        raise RuntimeError(f'{script_name}: production-like database target is forbidden')

    parsed_identity = urlsplit(identity.replace('sqlite:', 'sqlite://', 1))
    if identity.startswith('sqlite:'):
        target_name = Path(identity.removeprefix('sqlite:')).name
        if not _SAFE_TARGET_MARKERS.search(target_name):
            raise RuntimeError(f'{script_name}: SQLite target name must identify a test or disposable database')
    else:
        host = parsed_identity.hostname or ''
        if host not in {'localhost', '127.0.0.1', '::1'}:
            raise RuntimeError(f'{script_name}: database host must be loopback')
        database_name = parsed_identity.path.strip('/')
        if not _SAFE_TARGET_MARKERS.search(database_name):
            raise RuntimeError(f'{script_name}: database name must identify a test or disposable database')

    allowed = {
        value.strip() for value in os.environ.get('BOOSTUDY_MUTATING_DATABASE_ALLOWLIST', '').split(';')
        if value.strip()
    }
    if identity not in allowed:
        raise RuntimeError(f'{script_name}: database target is not in BOOSTUDY_MUTATING_DATABASE_ALLOWLIST')
    if confirm_target != identity:
        raise RuntimeError(f'{script_name}: pass --confirm-target with the exact database identity: {identity}')
    if os.environ.get('BOOSTUDY_ALLOW_MUTATING_SCRIPTS') != '1':
        raise RuntimeError(f'{script_name}: set BOOSTUDY_ALLOW_MUTATING_SCRIPTS=1 for an approved one-off mutation')
    return identity


def require_configured_mutation_target(database_url: str, *, script_name: str) -> str:
    """Use explicit environment opt-ins for standalone fixture scripts."""
    return require_disposable_database(
        database_url,
        script_name=script_name,
        apply=True,
        confirm_target=os.environ.get('BOOSTUDY_CONFIRM_MUTATING_DATABASE'),
    )


def atomic_write_with_backup(path: str | Path, content: str) -> Path:
    """Atomically replace a text file after preserving its previous version."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f'Cannot back up missing file: {target}')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup = target.with_name(f'{target.name}.{stamp}.bak')
    shutil.copy2(target, backup)
    fd, temporary_name = tempfile.mkstemp(prefix=f'.{target.name}.', dir=target.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, target)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise
    return backup
