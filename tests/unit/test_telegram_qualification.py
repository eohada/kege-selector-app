import os
import subprocess

import pytest

from scripts.qa import qualify_telegram_runtime as qualification
from scripts.qa import telegram_runtime_probe as probe


def test_schema_dump_rejects_data_and_psql_commands():
    header = b'-- PostgreSQL database dump\n'
    qualification.validate_dump(header + b'\\restrict abc123\nCREATE TABLE example (id integer);\n\\unrestrict abc123\n')
    for data in (b'COPY example FROM stdin;\n', b'INSERT INTO example VALUES (1);\n',
                 b'-- Data for Name: example\n', b'SELECT pg_catalog.setval(1);\n',
                 b'\\! echo unsafe\n', b'\\connect production\n'):
        with pytest.raises(RuntimeError, match='Data or unsupported'):
            qualification.validate_dump(header + data)


def test_schema_dump_must_be_bounded_and_identified():
    for dump in (b'', b'not a dump', b'PostgreSQL database dump' + b'x' * (32 * 1024 * 1024)):
        with pytest.raises(RuntimeError, match='bounded'):
            qualification.validate_dump(dump)


def test_probe_refuses_non_disposable_connections(monkeypatch):
    monkeypatch.setenv('ORISTERA_TELEGRAM_QUAL_TMP', '/tmp/telegram-qual-test')
    monkeypatch.setenv('ENVIRONMENT', 'local')
    monkeypatch.setenv('TELEGRAM_DELIVERY_DISABLED', '1')
    monkeypatch.setenv('BOOSTUDY_SKIP_DATABASE_BOOTSTRAP', '1')
    monkeypatch.setenv('DATABASE_URL', 'postgresql+psycopg2://user@production/boostudy_prod')
    monkeypatch.setenv('REDIS_URL', 'unix:///tmp/telegram-qual-test/redis.sock')
    with pytest.raises(RuntimeError, match='Refusing'):
        probe.isolate()


def test_export_supports_rollback_before_optional_poller(tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    repo.mkdir()
    env = {'PATH': os.environ['PATH'], 'HOME': str(tmp_path), 'LANG': 'C.UTF-8'}

    def git(*args):
        return subprocess.check_output(['git', *args], cwd=repo, env=env).decode().strip()

    git('init', '-q')
    (repo / 'app').mkdir()
    (repo / 'app' / 'module.py').write_text('pass\n')
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'base')
    base = git('rev-parse', 'HEAD')
    poller = repo / 'scripts' / 'ops' / 'sandbox_telegram_poller.py'
    poller.parent.mkdir(parents=True)
    poller.write_text('pass\n')
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'poller')
    candidate = git('rev-parse', 'HEAD')

    monkeypatch.setattr(qualification, 'ROOT', repo)
    qualification.export_source(base, tmp_path / 'rollback', env)
    qualification.export_source(candidate, tmp_path / 'candidate', env)
    assert (tmp_path / 'rollback' / 'app' / 'module.py').is_file()
    assert not (tmp_path / 'rollback' / poller.relative_to(repo)).exists()
    assert (tmp_path / 'candidate' / poller.relative_to(repo)).is_file()
