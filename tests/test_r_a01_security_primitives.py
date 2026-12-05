"""Focused regression checks for the R-A01 security boundaries."""

import ast
import os
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests

from app.python_sandbox_client import PythonSandboxUnavailable, _service_url
from app.remote_admin.environment_manager import make_remote_request
from app.utils.cross_env_login import build_cross_env_token, verify_cross_env_token
from app.utils.login_session import parse_login_session_user_id


REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("42:3", 42),
        ("42", 42),
        (42, 42),
        (None, None),
        ("0:1", None),
        ("bad:1", None),
        ("42:bad", None),
    ],
)
def test_login_session_user_id_supports_versioned_and_legacy_values(value, expected):
    assert parse_login_session_user_id(value) == expected


def test_cross_environment_token_is_bound_to_secret_and_audience(monkeypatch):
    monkeypatch.setattr(
        "app.utils.cross_env_login.utc_now",
        lambda: datetime.fromtimestamp(1_000, timezone.utc),
    )
    token = build_cross_env_token(17, "student-17", "shared-secret", "sandbox")

    assert verify_cross_env_token(token, "shared-secret", "sandbox") == {
        "user_id": 17,
        "username": "student-17",
        "exp": 1_060,
    }
    assert verify_cross_env_token(token, "wrong-secret", "sandbox") is None
    assert verify_cross_env_token(token, "shared-secret", "production") is None
    assert verify_cross_env_token(f"{token}x", "shared-secret", "sandbox") is None

    monkeypatch.setattr(
        "app.utils.cross_env_login.utc_now",
        lambda: datetime.fromtimestamp(1_061, timezone.utc),
    )
    assert verify_cross_env_token(token, "shared-secret", "sandbox") is None


def test_python_sandbox_client_fails_closed_outside_internal_service(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("PYTHON_TASK_SANDBOX_TOKEN", "test-token")
    monkeypatch.setenv("PYTHON_TASK_SANDBOX_URL", "http://attacker.example:8777")

    with pytest.raises(PythonSandboxUnavailable):
        _service_url()

    monkeypatch.setenv("PYTHON_TASK_SANDBOX_URL", "http://python-task-sandbox-a01:8777")
    assert _service_url() == ("http://python-task-sandbox-a01:8777", "test-token")

    monkeypatch.delenv("PYTHON_TASK_SANDBOX_TOKEN")
    with pytest.raises(PythonSandboxUnavailable):
        _service_url()


def test_user_python_runner_fails_closed_in_production_without_isolated_endpoint(monkeypatch):
    from app.sandbox.python_runner import run_python_sandbox

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER", "1")
    monkeypatch.delenv("PYTHON_TASK_SANDBOX_URL", raising=False)
    monkeypatch.delenv("PYTHON_TASK_SANDBOX_TOKEN", raising=False)
    local_calls = []
    monkeypatch.setattr(
        "app.sandbox.python_runner.subprocess.run",
        lambda *args, **kwargs: local_calls.append((args, kwargs)),
    )

    result = run_python_sandbox("print('must not execute')")

    assert result == ("", "Изолированный запуск Python временно недоступен.", None)
    assert local_calls == []


def test_user_python_runner_does_not_fallback_when_isolated_endpoint_fails(monkeypatch):
    from app.sandbox.python_runner import run_python_sandbox

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER", "1")
    monkeypatch.setenv("PYTHON_TASK_SANDBOX_URL", "http://python-task-sandbox-a01:8777")
    monkeypatch.setenv("PYTHON_TASK_SANDBOX_TOKEN", "test-token")

    def unavailable(*_args, **_kwargs):
        raise PythonSandboxUnavailable("private worker detail")

    monkeypatch.setattr("app.python_sandbox_client.run_python_code", unavailable)
    local_calls = []
    monkeypatch.setattr(
        "app.sandbox.python_runner.subprocess.run",
        lambda *args, **kwargs: local_calls.append((args, kwargs)),
    )

    result = run_python_sandbox("print('must not execute')")

    assert result == ("", "Изолированный запуск Python временно недоступен.", None)
    assert local_calls == []


def test_assignment_grader_uses_the_authenticated_shared_client(monkeypatch):
    from app.tasks.python_sandbox import grade_python_code as assignment_grade

    calls = []

    def fake_post(path, payload):
        calls.append((path, payload))
        return {"success": True, "correct": True, "passed": 1, "total": 1}

    monkeypatch.setattr("app.python_sandbox_client._post", fake_post)
    correct, details = assignment_grade("print(1)", [{"input": "", "output": "1"}])

    assert correct is True
    assert details == {"passed": 1, "total": 1}
    assert calls == [("/grade", {"code": "print(1)", "test_cases": [{"input": "", "output": "1"}]})]


def test_celery_code_check_delegates_to_isolated_python_runner(monkeypatch):
    from app.tasks.code_check import run_code_in_isolated_sandbox

    calls = []

    def fake_run(source, *, stdin, timeout_seconds):
        calls.append((source, stdin, timeout_seconds))
        return {"success": True, "ok": True, "stdout": "42\n", "stderr": ""}

    monkeypatch.setattr("app.tasks.code_check.run_python_raw", fake_run)
    result = run_code_in_isolated_sandbox(
        "print(42)", test_input="answer", expected_output="42", time_limit=30
    )

    assert result["success"] is True
    assert result["output"] == "42"
    assert result["error"] == ""
    assert calls == [("print(42)", "answer", 5.0)]


def test_remote_admin_requires_approved_https_host_and_disables_redirects(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("REMOTE_ADMIN_ALLOWED_HOSTS", "admin.example.test")
    monkeypatch.setenv("PRODUCTION_ADMIN_TOKEN", "test-admin-token")
    monkeypatch.setenv("PRODUCTION_URL", "https://unapproved.example.test")
    calls = []

    def fake_get(*args, **kwargs):
        calls.append((args, kwargs))
        response = requests.Response()
        response.status_code = 200
        return response

    monkeypatch.setattr("app.remote_admin.environment_manager.requests.get", fake_get)
    rejected = make_remote_request("GET", "/internal/health", env="production")
    assert rejected.status_code == 403
    assert calls == []

    monkeypatch.setenv("PRODUCTION_URL", "http://admin.example.test")
    rejected = make_remote_request("GET", "/internal/health", env="production")
    assert rejected.status_code == 403
    assert calls == []

    monkeypatch.setenv("PRODUCTION_URL", "https://admin.example.test")
    approved = make_remote_request("GET", "/internal/health", env="production")
    assert approved.status_code == 200
    assert len(calls) == 1
    assert calls[0][0][0] == "https://admin.example.test/internal/health"
    assert calls[0][1]["allow_redirects"] is False

    rejected_path = make_remote_request("GET", "//attacker.example/path", env="production")
    assert rejected_path.status_code == 403
    assert len(calls) == 1


def test_admin_token_generator_writes_private_tokens_without_printing_values(tmp_path):
    output_dir = tmp_path / "private"
    output = output_dir / "tokens.env"
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/generate_admin_tokens.py"), "--output", str(output)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert stat.S_IMODE(output_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    entries = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
    assert set(entries) == {"PRODUCTION_ADMIN_TOKEN", "SANDBOX_ADMIN_TOKEN", "ADMIN_ADMIN_TOKEN"}
    assert len(set(entries.values())) == 3
    assert all(len(value) >= 48 for value in entries.values())
    assert not any(value in result.stdout + result.stderr for value in entries.values())

    second_run = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/generate_admin_tokens.py"), "--output", str(output)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert second_run.returncode != 0
    assert dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines()) == entries


def test_production_task_export_requires_separate_opt_in_without_connecting():
    script = str(REPO_ROOT / "scripts/export_tasks_from_prod.py")
    base_env = os.environ.copy()
    base_env["ALLOW_PRODUCTION_TASK_EXPORT"] = "0"

    missing_url_env = {**base_env, "DATABASE_URL": ""}
    missing_url = subprocess.run(
        [sys.executable, script], cwd=REPO_ROOT, env=missing_url_env,
        capture_output=True, text=True, check=False,
    )
    assert missing_url.returncode == 1
    assert "DATABASE_URL must be supplied" in missing_url.stdout

    gated_env = {**base_env, "DATABASE_URL": "postgresql://sentinel@127.0.0.1:1/test"}
    gated = subprocess.run(
        [sys.executable, script], cwd=REPO_ROOT, env=gated_env,
        capture_output=True, text=True, check=False,
    )
    assert gated.returncode == 1
    assert "ALLOW_PRODUCTION_TASK_EXPORT=1" in gated.stdout
    assert "sentinel" not in gated.stdout + gated.stderr


def test_tester_and_demo_seeders_refuse_production_before_prompt_or_database_access():
    base_env = os.environ.copy()
    base_env.update({
        "ENVIRONMENT": "production",
        "DATABASE_URL": "sqlite:///:memory:",
        "BOOSTUDY_SKIP_DATABASE_BOOTSTRAP": "1",
        "BOOSTUDY_BACKGROUND_WORKERS_ENABLED": "0",
    })

    tester = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/create_tester_user.py"), "qa-user"],
        cwd=REPO_ROOT, env=base_env, capture_output=True, text=True, check=False,
    )
    assert tester.returncode == 2
    assert "only be created in ENVIRONMENT=sandbox" in tester.stderr
    assert "Tester password" not in tester.stdout + tester.stderr

    demo = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/seed_demo_student.py")],
        cwd=REPO_ROOT, env=base_env, capture_output=True, text=True, check=False,
    )
    assert demo.returncode == 2
    assert "только в локальном или sandbox окружении" in demo.stderr
    assert "Пароль demo_student" not in demo.stdout + demo.stderr
    assert "--password 123" not in (REPO_ROOT / "scripts/seed_demo_student.py").read_text(encoding="utf-8")


def test_first_user_setup_endpoint_is_loopback_only_and_does_not_follow_redirects(monkeypatch):
    from scripts.create_user import _validate_local_endpoint, main

    assert _validate_local_endpoint("http://127.0.0.1:5000/") == "http://127.0.0.1:5000"
    with pytest.raises(ValueError):
        _validate_local_endpoint("http://outside.example.test")

    monkeypatch.setenv("FIRST_USER_SETUP_TOKEN", "test-setup-token")
    monkeypatch.setattr(sys, "argv", ["create_user.py", "--username", "local-owner"])
    passwords = iter(["LocalOwnerPassword123!", "LocalOwnerPassword123!"])
    monkeypatch.setattr("scripts.create_user.getpass.getpass", lambda _prompt: next(passwords))
    calls = []

    class Response:
        status_code = 201

    def fake_post(*args, **kwargs):
        calls.append((args, kwargs))
        return Response()

    monkeypatch.setattr("scripts.create_user.requests.post", fake_post)
    assert main() == 0
    assert len(calls) == 1
    assert calls[0][0][0] == "http://127.0.0.1:5000/setup/first-user"
    assert calls[0][1]["allow_redirects"] is False


def test_python_sandbox_docker_call_enforces_network_and_resource_isolation():
    source = (REPO_ROOT / "app/tasks/python_sandbox_service.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == "run"
    ]
    assert len(calls) == 1
    call = calls[0]
    kwargs = {item.arg: item.value for item in call.keywords if item.arg}

    assert ast.literal_eval(kwargs["network_mode"]) == "none"
    assert "network_disabled" not in kwargs
    assert ast.literal_eval(kwargs["read_only"]) is True
    assert ast.literal_eval(kwargs["user"]) == "65534:65534"
    assert ast.literal_eval(kwargs["mem_limit"]) == "160m"
    assert ast.literal_eval(kwargs["memswap_limit"]) == "160m"
    assert ast.literal_eval(kwargs["cpu_quota"]) == 50_000
    assert ast.literal_eval(kwargs["cpu_period"]) == 100_000
    assert ast.literal_eval(kwargs["pids_limit"]) == 16
    assert ast.literal_eval(kwargs["cap_drop"]) == ["ALL"]
    assert ast.literal_eval(kwargs["security_opt"]) == ["no-new-privileges:true"]

    log_config = kwargs["log_config"]
    log_options = next(item.value for item in log_config.keywords if item.arg == "config")
    assert ast.literal_eval(log_options) == {"max-size": "1m", "max-file": "2"}
