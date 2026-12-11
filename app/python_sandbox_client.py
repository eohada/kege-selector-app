"""Authenticated HTTP client for the isolated Python sandbox service."""
from __future__ import annotations

import base64
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class PythonSandboxUnavailable(RuntimeError):
    """Raised when isolated execution is not available or returns no result."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _service_url() -> tuple[str, str]:
    endpoint = (os.getenv("PYTHON_TASK_SANDBOX_URL") or "").strip().rstrip("/")
    token = (os.getenv("PYTHON_TASK_SANDBOX_TOKEN") or "").strip()
    parsed = urlsplit(endpoint)
    environment = (os.getenv("ENVIRONMENT") or "local").strip().lower()
    allowed_hosts = {"python-task-sandbox-a01"}
    if environment in {"local", "development", "dev", "testing"}:
        allowed_hosts.update({"localhost", "127.0.0.1"})
    if (
        not token or parsed.scheme != "http" or parsed.hostname not in allowed_hosts
        or parsed.port != 8777 or parsed.username or parsed.password
        or parsed.query or parsed.fragment
    ):
        raise PythonSandboxUnavailable("Изолированный запуск Python пока не настроен")
    return endpoint, token


MAX_SANDBOX_FILES = 16
MAX_SINGLE_FILE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_FILE_BYTES = 16 * 1024 * 1024
MAX_JSON_PAYLOAD_BYTES = 24 * 1024 * 1024


def _post(path: str, payload: dict, timeout: int = 20, max_response: int = 6_000_000) -> dict:
    endpoint, token = _service_url()
    raw_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw_payload) > MAX_JSON_PAYLOAD_BYTES:
        raise PythonSandboxUnavailable(
            f"Запрос с файлами превышает допустимый размер ({MAX_JSON_PAYLOAD_BYTES // (1024 * 1024)} МБ)"
        )
    request = Request(
        endpoint + path,
        data=raw_payload,
        headers={
            "Content-Type": "application/json",
            "Content-Length": str(len(raw_payload)),
            "X-Python-Sandbox-Token": token,
        },
        method="POST",
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            raw_response = response.read(max_response + 1)
        if len(raw_response) > max_response:
            raise PythonSandboxUnavailable("Ответ изолированного сервиса превышает допустимый размер")
        result = json.loads(raw_response.decode("utf-8"))
    except PythonSandboxUnavailable:
        raise
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, UnicodeDecodeError) as exc:
        raise PythonSandboxUnavailable("Сервис изолированного запуска кода недоступен") from exc
    if not isinstance(result, dict):
        raise PythonSandboxUnavailable("Сервис изолированного запуска вернул некорректный ответ")
    return result


def grade_python_code(source: str, test_cases: list[dict]) -> tuple[bool, dict]:
    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > 24_000:
        return False, {"passed": 0, "total": len(test_cases or [])}
    if not isinstance(test_cases, list) or not test_cases or len(test_cases) > 10:
        raise PythonSandboxUnavailable("Для задания не настроены закрытые автотесты")
    result = _post("/grade", {"code": source, "test_cases": test_cases})
    if result.get("success") is not True:
        raise PythonSandboxUnavailable("Сервис изолированной проверки кода вернул ошибку")
    details = {
        "passed": max(0, min(len(test_cases), int(result.get("passed", 0)))),
        "total": max(0, min(len(test_cases), int(result.get("total", len(test_cases))))),
    }
    return bool(result.get("correct")), details


def run_python_code(
    source: str,
    task_files: list | None = None,
    input_text: str = "",
) -> dict:
    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > 24_000:
        raise PythonSandboxUnavailable("Код превышает допустимый размер")
    if not isinstance(input_text, str) or len(input_text.encode("utf-8")) > 65_536:
        raise PythonSandboxUnavailable("Входные данные превышают допустимый размер")
    encoded_files = []
    total_bytes = 0
    for item in task_files or []:
        if not isinstance(item, (tuple, list)) or len(item) < 2:
            raise PythonSandboxUnavailable("Файл задания имеет некорректный формат")
        name, content = item[0], item[1]
        readonly = bool(item[2]) if len(item) >= 3 else True
        if not isinstance(name, str) or not isinstance(content, (bytes, bytearray)):
            raise PythonSandboxUnavailable("Файл задания имеет некорректный формат")
        if len(content) > MAX_SINGLE_FILE_BYTES:
            raise PythonSandboxUnavailable(
                f"Файл «{name}» превышает допустимый размер ({MAX_SINGLE_FILE_BYTES // (1024 * 1024)} МБ)"
            )
        total_bytes += len(content)
        if len(encoded_files) >= MAX_SANDBOX_FILES:
            raise PythonSandboxUnavailable(f"Превышено максимальное количество файлов ({MAX_SANDBOX_FILES})")
        if total_bytes > MAX_TOTAL_FILE_BYTES:
            raise PythonSandboxUnavailable(
                f"Суммарный размер файлов превышает допустимый лимит ({MAX_TOTAL_FILE_BYTES // (1024 * 1024)} МБ)"
            )
        encoded_files.append({
            "name": name,
            "content": base64.b64encode(content).decode("ascii"),
            "readonly": readonly,
        })
    from app.sandbox.python_runner import truncate_output_head_tail
    result = _post("/run", {"code": source, "input": input_text, "task_files": encoded_files}, timeout=20)
    if result.get("success") is not True:
        raise PythonSandboxUnavailable("Изолированный запуск кода вернул ошибку")
    stdout_val = result.get("stdout", "")
    stderr_val = result.get("stderr", "")
    if not isinstance(stdout_val, str) or not isinstance(stderr_val, str):
        raise PythonSandboxUnavailable("Сервис изолированного запуска вернул некорректный вывод")
    stdout_val = truncate_output_head_tail(stdout_val, 65_536)
    stderr_val = truncate_output_head_tail(stderr_val, 65_536)
    turtle_b64 = result.get("turtle_b64")
    if turtle_b64 is not None and (not isinstance(turtle_b64, str) or len(turtle_b64) > 700_000):
        turtle_b64 = None
    created_files = result.get("created_files")
    if not isinstance(created_files, list):
        created_files = []
    return {
        "stdout": stdout_val,
        "stderr": stderr_val,
        "turtle_b64": turtle_b64,
        "created_files": created_files,
    }


def run_python_raw(source: str, stdin: str = "", timeout_seconds: float = 2.0) -> dict:
    from app.sandbox.python_runner import truncate_output_head_tail
    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > 24_000:
        raise PythonSandboxUnavailable("Код превышает допустимый размер")
    if not isinstance(stdin, str) or len(stdin.encode("utf-8")) > 20_000:
        raise PythonSandboxUnavailable("Входные данные превышают допустимый размер")
    result = _post("/raw-run", {
        "code": source,
        "stdin": stdin,
        "timeout_seconds": max(0.5, min(float(timeout_seconds), 5.0)),
    }, timeout=8)
    for key in ("stdout", "stderr"):
        value = result.get(key, "")
        if not isinstance(value, str):
            raise PythonSandboxUnavailable("Сервис изолированного запуска вернул некорректный вывод")
        result[key] = truncate_output_head_tail(value, 65_536)
    return result


def trace_python_code(source: str, file_name: str, inputs=None, pause_on_input=True, max_steps=200) -> dict:
    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > 24_000:
        raise PythonSandboxUnavailable("Код превышает допустимый размер")
    result = _post("/trace", {
        "code": source,
        "file_name": str(file_name or "main.py")[:128],
        "inputs": inputs,
        "pause_on_input": bool(pause_on_input),
        "max_steps": max(1, min(int(max_steps), 200)),
    }, timeout=7)
    if not isinstance(result.get("frames", []), list) or len(result.get("frames", [])) > 200:
        raise PythonSandboxUnavailable("Результат трассировки превышает допустимый размер")
    return result
