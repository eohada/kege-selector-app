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
