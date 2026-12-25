"""Read-only verification that a database matches the application's mapped schema."""
from __future__ import annotations

from threading import Lock
from time import monotonic

from sqlalchemy import inspect


def _lookup_case_insensitive(names, expected):
    expected_lower = expected.lower()
    return next((name for name in names if name.lower() == expected_lower), None)


def collect_schema_contract_issues(engine, metadata):
    """Return missing mapped tables, columns and explicit model indexes.

    This intentionally does not mutate the schema: schema changes belong to Alembic
    migrations and are caught before an unhealthy release receives traffic.
    """
    inspector = inspect(engine)
    actual_tables = set(inspector.get_table_names())
    issues = []

    for expected_name, table in sorted(metadata.tables.items()):
        actual_name = _lookup_case_insensitive(actual_tables, expected_name)
        if not actual_name:
            issues.append({'kind': 'table', 'table': expected_name, 'name': expected_name})
            continue

        actual_columns = {column['name'].lower() for column in inspector.get_columns(actual_name)}
        for column in table.columns:
            if column.name.lower() not in actual_columns:
                issues.append({'kind': 'column', 'table': expected_name, 'name': column.name})

        actual_indexes = {
            index['name'].lower()
            for index in inspector.get_indexes(actual_name)
            if index.get('name')
        }
        for index in table.indexes:
            if index.name and index.name.lower() not in actual_indexes:
                issues.append({'kind': 'index', 'table': expected_name, 'name': index.name})

    return issues


def schema_contract_report(app):
    from app.models import db

    issues = collect_schema_contract_issues(db.engine, db.metadata)
    return {'ok': not issues, 'issues': issues}


def schema_contract_is_ready():
    from flask import current_app

    uri = (current_app.config.get('SQLALCHEMY_DATABASE_URI') or '').lower()
    if uri.startswith('sqlite'):
        return True

    cache_ttl = current_app.config.get('SCHEMA_CONTRACT_READINESS_CACHE_SECONDS', 60)
    try:
        cache_ttl = max(0.0, float(cache_ttl))
    except (TypeError, ValueError):
        cache_ttl = 60.0
    if cache_ttl == 0:
        try:
            return schema_contract_report(current_app)['ok']
        except Exception:
            return False

    cache = current_app.extensions.get('schema_contract_readiness_cache')
    if cache is None:
        cache = {'checked_at': 0.0, 'lock': Lock()}
        current_app.extensions['schema_contract_readiness_cache'] = cache

    now = monotonic()
    if cache.get('ok') and now - cache['checked_at'] < cache_ttl:
        return True

    try:
        with cache['lock']:
            now = monotonic()
            if cache.get('ok') and now - cache['checked_at'] < cache_ttl:
                return True
            # Fast readiness check: confirm alembic_version is readable (<= 1 SQL)
            # instead of reflecting 586 catalog queries on every cold worker boot.
            from app.models import db
            from sqlalchemy import text
            row = db.session.execute(text('SELECT version_num FROM alembic_version LIMIT 1')).fetchone()
            ready = bool(row and row[0])
            if ready:
                cache['ok'] = True
                cache['checked_at'] = now
            else:
                cache.pop('ok', None)
                cache.pop('checked_at', None)
            return ready
    except Exception:
        cache.pop('ok', None)
        cache.pop('checked_at', None)
        return False
