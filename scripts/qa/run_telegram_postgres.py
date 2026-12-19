"""Run Telegram qualification against a disposable, Unix-only PostgreSQL."""
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def pytest_collection_modifyitems(items):
    """Relocate legacy PG tests only into the disposable database created below."""
    if os.environ.get('TELEGRAM_QA_RELOCATE_PG') != '1':
        return
    url = os.environ.get('DATABASE_URL', '')
    parts = urlsplit(url)
    socket = parse_qs(parts.query).get('host', [''])[0]
    if parts.scheme != 'postgresql+psycopg2' or parts.netloc or parts.path != '/telegram_test' or not socket.startswith('/tmp/telegram-pg-'):
        raise RuntimeError('Refusing to relocate tests outside the disposable PostgreSQL')
    for item in items:
        if item.module.__name__.endswith('test_recurring_schedule_and_availability_sprint2_4'):
            item.module.PG_TEST_DB_URL = url


def main():
    root = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory(prefix='telegram-pg-', dir='/tmp') as tmp:
        data = str(Path(tmp) / 'data')
        report = str(Path(tmp) / 'qualification.xml')

        def run(args):
            subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)

        run(['initdb', '-D', data, '-A', 'trust', '--no-locale', '-E', 'UTF8'])
        run(['pg_ctl', '-D', data, '-l', str(Path(tmp) / 'server.log'), '-o',
             f"-c listen_addresses='' -c timezone=UTC -k {tmp}", '-w', 'start'])
        try:
            run(['createdb', '-h', tmp, 'telegram_test'])
            env = {'PATH': os.environ['PATH'], 'LANG': 'C.UTF-8',
                   'DATABASE_URL': f'postgresql+psycopg2:///telegram_test?host={tmp}',
                   'BOOSTUDY_ALLOW_TEST_POSTGRES': '1', 'BOOSTUDY_SKIP_DATABASE_BOOTSTRAP': '1',
                   'BOOSTUDY_BACKGROUND_WORKERS_ENABLED': '0', 'TELEGRAM_DELIVERY_DISABLED': '1',
                   'TELEGRAM_QA_LIVE_CELERY': '1',
                   'TELEGRAM_MOCK_MODE': '1', 'TELEGRAM_DEV_BOT_TOKEN': 'synthetic-telegram-token',
                   'TELEGRAM_BOT_TOKEN': 'synthetic-telegram-token', 'MAIN_BOT_TOKEN': 'synthetic-telegram-token',
                   'PYTHON_DOTENV_DISABLED': '1'}
            tests = ['tests/v2/test_telegram_ecosystem_access.py', 'tests/v2/test_telegram_delivery.py',
                     'tests/v2/test_telegram_sandbox_seed.py', 'tests/v2/test_telegram_sandbox_outbox.py']
            if '--worker' in sys.argv[1:]:
                tests = ['tests/v2/test_telegram_ecosystem_access.py::test_workspace_tasks_execute_on_isolated_celery_worker']
            elif '--load' in sys.argv[1:]:
                tests = ['tests/v2/test_telegram_ecosystem_access.py::test_postgresql_bounded_workspace_read_load']
            elif '--seed' in sys.argv[1:]:
                tests = ['tests/v2/test_telegram_sandbox_seed.py']
            elif '--outbox' in sys.argv[1:]:
                tests = ['tests/v2/test_telegram_sandbox_outbox.py']
            elif '--platform-pg' in sys.argv[1:]:
                tests = ['tests/v2/test_recurring_schedule_and_availability_sprint2_4.py::test_pg_concurrent_series_creation',
                         'tests/v2/test_recurring_schedule_and_availability_sprint2_4.py::test_concurrent_single_vs_series_generation',
                         'tests/v2/test_full_assignment_lifecycle.py::test_assignment_and_lesson_publication_records_one_task_exposure',
                         'tests/v2/test_full_assignment_lifecycle.py::test_unrelated_lesson_and_assignment_cannot_publish_the_same_task']
                env['TELEGRAM_QA_RELOCATE_PG'] = '1'
                tests += ['-p', 'scripts.qa.run_telegram_postgres']
            result = subprocess.run([sys.executable, '-m', 'pytest', '-q', *tests,
                '--show-capture=no', '--disable-warnings', '--tb=short', '--junitxml=' + report], cwd=root, env=env)
            if Path(report).exists():
                for case in ET.parse(report).iter('testcase'):
                    props = case.findall('./properties/property')
                    if props:
                        print(case.get('name'), ', '.join(f"{p.get('name')}={p.get('value')}" for p in props))
            return result.returncode
        finally:
            run(['pg_ctl', '-D', data, '-m', 'fast', '-w', 'stop'])


if __name__ == '__main__':
    raise SystemExit(main())
