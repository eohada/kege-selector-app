import re

import pytest

from scripts.qa.render_telegram_schema import FILES, ROOT, render


@pytest.fixture
def sources():
    return [(ROOT / 'migrations/versions' / name).read_bytes().replace(b'\r\n', b'\n') for name in FILES]


def test_schema_render_is_pinned_and_repeatable(sources):
    sql = render(sources, 'a' * 40, 12345)
    assert sql == render(sources, 'a' * 40, 12345)
    assert re.findall(r'(?m)^CREATE TABLE (\w+)', sql) == [
        'telegram_command_receipts', 'telegram_digest_preferences', 'telegram_role_preferences',
        'family_learning_comments']
    assert "current_database() <> 'boostudy_sandbox'" in sql
    assert 'SET LOCAL ROLE boostudy_sandbox_migrator' in sql
    assert 'pg_try_advisory_xact_lock' in sql
    assert 'LOCK TABLE public.alembic_version' in sql
    assert "to_regclass('public.family_learning_comments')" in sql
    assert 'GRANT SELECT, INSERT, UPDATE ON TABLE public.family_learning_comments' in sql


@pytest.mark.parametrize(('sha', 'oid'), [('a' * 39, 12345), ('a' * 40, 0), ('a' * 40, 2**32)])
def test_schema_render_rejects_invalid_identity(sources, sha, oid):
    with pytest.raises(ValueError):
        render(sources, sha, oid)


def test_schema_render_rejects_changed_migrations(sources):
    sources[0] += b'\n'
    with pytest.raises(ValueError):
        render(sources, 'a' * 40, 12345)
