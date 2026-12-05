import pytest

from app import db
from app.models import User
from app.python_sandbox_client import PythonSandboxUnavailable


def _login_user(app, client, username, role):
    with app.app_context():
        user = User(username=username, role=role, is_active=True)
        db.session.add(user)
        db.session.commit()
        user_id = user.get_id()
    with client.session_transaction() as session:
        session['_user_id'] = user_id
        session['_fresh'] = True


def test_theory_run_delegates_to_isolated_worker(app, client, monkeypatch):
    _login_user(app, client, 'theory_isolation_student', 'student')
    calls = []

    def run(source, stdin, timeout_seconds):
        calls.append((source, stdin, timeout_seconds))
        return {'success': True, 'stdout': 'Введите число: 42\n', 'stderr': '', 'error': None}

    monkeypatch.setattr('app.theory.routes.run_python_raw', run)
    response = client.post('/theory/api/run-code', json={
        'lang': 'python',
        'code': 'print(input())',
        'args': '42',
    })

    assert response.status_code == 200
    assert response.get_json() == {'success': True, 'output': 'Введите число: 42'}
    assert len(calls) == 1
    source, stdin, timeout_seconds = calls[0]
    assert 'builtins.input = _th_input' in source
    assert 'print(input())' in source
    assert stdin == '42\n'
    assert timeout_seconds == 3.0


def test_theory_run_fails_closed_when_isolated_worker_is_unavailable(app, client, monkeypatch):
    _login_user(app, client, 'theory_unavailable_student', 'student')

    def unavailable(*_args, **_kwargs):
        raise PythonSandboxUnavailable('private worker configuration')

    monkeypatch.setattr('app.theory.routes.run_python_raw', unavailable)
    response = client.post('/theory/api/run-code', json={
        'lang': 'python',
        'code': 'print(1)',
    })

    assert response.status_code == 503
    assert response.get_json() == {
        'success': False,
        'error': 'Изолированный запуск Python временно недоступен.',
    }
    assert b'private worker configuration' not in response.data


def test_theory_run_preserves_timeout_error_contract(app, client, monkeypatch):
    _login_user(app, client, 'theory_timeout_student', 'student')

    def timeout(*_args, **_kwargs):
        return {
            'success': True,
            'ok': False,
            'returncode': None,
            'stdout': '',
            'stderr': 'Превышено время выполнения в изолированной песочнице.',
            'error': 'timeout',
        }

    monkeypatch.setattr('app.theory.routes.run_python_raw', timeout)
    response = client.post('/theory/api/run-code', json={
        'lang': 'python',
        'code': 'while True: pass',
    })

    assert response.status_code == 400
    assert response.get_json() == {
        'success': False,
        'error': 'Время выполнения превышено (3s)',
    }


def test_theory_run_rejects_nonstudent_without_theory_permission(app, client, monkeypatch):
    _login_user(app, client, 'theory_isolation_tester', 'tester')

    def reject_if_called(*_args, **_kwargs):
        pytest.fail('unauthorized requests must not reach the Python worker')

    monkeypatch.setattr('app.theory.routes.run_python_raw', reject_if_called)
    response = client.post('/theory/api/run-code', json={
        'lang': 'python',
        'code': 'print(1)',
    })

    assert response.status_code == 403
