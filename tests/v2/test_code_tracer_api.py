"""The public trace route authenticates callers and delegates to the isolated worker."""

import pytest

from app import db
from app.models import User
from app.python_sandbox_client import PythonSandboxUnavailable


@pytest.fixture
def client(app):
    with app.test_client() as test_client:
        yield test_client


@pytest.fixture
def signed_in_client(app, client):
    with app.app_context():
        user = User(username="trace_student", role="student", is_active=True)
        db.session.add(user)
        db.session.commit()
        user_id = user.get_id()
    with client.session_transaction() as session:
        session["_user_id"] = user_id
        session["_fresh"] = True
    return client


def test_api_code_trace_requires_authentication(client, monkeypatch):
    def reject_if_called(*args, **kwargs):
        pytest.fail("unauthenticated requests must not reach the trace worker")

    monkeypatch.setattr("app.python_sandbox_client.trace_python_code", reject_if_called)
    response = client.post("/api/v2/code/trace", json={"code": "print(1)"})
    assert response.status_code == 401
    assert response.get_json()["error"] == "authentication_required"


def test_api_code_trace_delegates_to_isolated_worker(signed_in_client, monkeypatch):
    calls = []

    def trace(code, file_name, **kwargs):
        calls.append((code, file_name, kwargs))
        return {"success": True, "total_steps": 1, "frames": []}

    monkeypatch.setattr("app.python_sandbox_client.trace_python_code", trace)
    response = signed_in_client.post(
        "/api/v2/code/trace",
        json={"code": "print(1)", "file_name": "task.py", "max_steps": 8},
    )
    assert response.status_code == 200
    assert response.get_json()["success"] is True
    assert calls == [("print(1)", "task.py", {"inputs": None, "pause_on_input": True, "max_steps": 8})]


def test_api_code_trace_rejects_empty_code_before_worker(signed_in_client, monkeypatch):
    def reject_if_called(*args, **kwargs):
        pytest.fail("invalid input must not reach the trace worker")

    monkeypatch.setattr("app.python_sandbox_client.trace_python_code", reject_if_called)
    response = signed_in_client.post("/api/v2/code/trace", json={"code": "   "})
    assert response.status_code == 400
    assert response.get_json()["success"] is False


def test_api_code_trace_returns_generic_unavailable_response(signed_in_client, monkeypatch):
    def unavailable(*args, **kwargs):
        raise PythonSandboxUnavailable("private worker details")

    monkeypatch.setattr("app.python_sandbox_client.trace_python_code", unavailable)
    response = signed_in_client.post("/api/v2/code/trace", json={"code": "print(1)"})
    assert response.status_code == 503
    assert response.get_json()["error"] == "Безопасный исполнитель трассировки временно недоступен."
