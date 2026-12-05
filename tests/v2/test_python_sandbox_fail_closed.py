import pytest

from app.python_sandbox_client import PythonSandboxUnavailable
from app.sandbox import python_runner


UNAVAILABLE = 'Изолированный запуск Python временно недоступен.'


def _fail_if_local_process_is_started(*_args, **_kwargs):
    pytest.fail('untrusted Python must never run in the web process')


def test_production_without_worker_configuration_never_uses_local_runner(monkeypatch):
    monkeypatch.setenv('ENVIRONMENT', 'production')
    monkeypatch.setenv('BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER', '1')
    monkeypatch.delenv('PYTHON_TASK_SANDBOX_URL', raising=False)
    monkeypatch.delenv('PYTHON_TASK_SANDBOX_TOKEN', raising=False)
    monkeypatch.setattr(python_runner.subprocess, 'run', _fail_if_local_process_is_started)

    assert python_runner.run_python_sandbox('print("safe")') == ('', UNAVAILABLE, None)


def test_worker_failure_never_falls_back_to_local_runner(monkeypatch):
    monkeypatch.setenv('ENVIRONMENT', 'production')
    monkeypatch.setenv('PYTHON_TASK_SANDBOX_URL', 'http://python-task-sandbox-a01:8777')
    monkeypatch.setenv('PYTHON_TASK_SANDBOX_TOKEN', 'synthetic-worker-token')
    monkeypatch.setattr(python_runner.subprocess, 'run', _fail_if_local_process_is_started)

    def unavailable(*_args, **_kwargs):
        raise PythonSandboxUnavailable('synthetic worker outage')

    monkeypatch.setattr('app.python_sandbox_client.run_python_code', unavailable)

    assert python_runner.run_python_sandbox('print("safe")') == ('', UNAVAILABLE, None)


def test_local_runner_requires_explicit_opt_in(monkeypatch):
    monkeypatch.setenv('ENVIRONMENT', 'local')
    monkeypatch.delenv('PYTHON_TASK_SANDBOX_URL', raising=False)
    monkeypatch.delenv('BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER', raising=False)
    monkeypatch.setattr(python_runner.subprocess, 'run', _fail_if_local_process_is_started)

    assert python_runner.run_python_sandbox('print("safe")') == ('', UNAVAILABLE, None)


def test_background_code_check_returns_unavailable_without_local_execution(monkeypatch):
    monkeypatch.setenv('ENVIRONMENT', 'local')
    from app.tasks.code_check import run_code_in_isolated_sandbox

    monkeypatch.setenv('ENVIRONMENT', 'production')
    monkeypatch.delenv('PYTHON_TASK_SANDBOX_URL', raising=False)
    monkeypatch.delenv('PYTHON_TASK_SANDBOX_TOKEN', raising=False)
    monkeypatch.setattr(python_runner.subprocess, 'run', _fail_if_local_process_is_started)

    def unavailable(*_args, **_kwargs):
        raise PythonSandboxUnavailable('synthetic worker outage')

    monkeypatch.setattr('app.tasks.code_check.run_python_raw', unavailable)
    result = run_code_in_isolated_sandbox('print("safe")')

    assert result['success'] is False
    assert result['error'] == 'Isolated Python runner is unavailable'
