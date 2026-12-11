"""Small internal controller that runs Python submissions in disposable containers."""
from __future__ import annotations

import base64
import hmac
import io
import json
import os
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import docker
from docker.errors import APIError, ImageNotFound
from docker.types import LogConfig


IMAGE = os.getenv("PYTHON_TASK_SANDBOX_IMAGE", "boostudy-python-task-sandbox:2026-12-a04-v1")
API_TOKEN = (os.getenv("PYTHON_TASK_SANDBOX_TOKEN") or "").strip()
MAX_BODY = 24 * 1024 * 1024
SLOTS = threading.BoundedSemaphore(4)
DOCKER = None
RESULT_BEGIN_MARKER = "__BOOSTUDY_RESULT_BEGIN__"
RESULT_END_MARKER = "__BOOSTUDY_RESULT_END__"


def _parse_container_result(raw_logs: bytes):
    text = raw_logs.decode("utf-8", errors="replace")
    begin_idx = text.rfind(RESULT_BEGIN_MARKER)
    end_idx = text.rfind(RESULT_END_MARKER)
    if begin_idx != -1 and end_idx > begin_idx:
        body = text[begin_idx + len(RESULT_BEGIN_MARKER):end_idx]
        compact = "".join(body.splitlines())
        if compact:
            return json.loads(compact)
    return json.loads(text.strip().splitlines()[-1])


def _build_sandbox_image(client):
    try:
        client.images.get(IMAGE)
        return
    except ImageNotFound:
        pass
    entrypoint = Path(__file__).with_name("python_sandbox_entry.py").read_bytes()
    runner = Path(__file__).with_name("python_runner.py").read_bytes()
    tracer = Path(__file__).with_name("code_tracer.py").read_bytes()
    dockerfile = (
        "FROM python:3.12-alpine\n"
        "COPY python_sandbox_entry.py /opt/python_sandbox_entry.py\n"
        "COPY python_runner.py /opt/python_runner.py\n"
        "COPY code_tracer.py /opt/code_tracer.py\n"
        "RUN python -I -m compileall -q /usr/local/lib/python3.12 /opt\n"
        "ENTRYPOINT [\"python\", \"-I\", \"-S\", \"/opt/python_sandbox_entry.py\"]\n"
    ).encode("utf-8")
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as bundle:
        files = (
            ("Dockerfile", dockerfile),
            ("python_sandbox_entry.py", entrypoint),
            ("python_runner.py", runner),
            ("code_tracer.py", tracer),
        )
        for filename, content in files:
            member = tarfile.TarInfo(filename)
            member.size = len(content)
            member.mode = 0o644
            bundle.addfile(member, io.BytesIO(content))
    archive.seek(0)
    client.images.build(fileobj=archive, custom_context=True, tag=IMAGE, rm=True, forcerm=True)


def _execute(payload_data, timeout=16):
    payload = base64.urlsafe_b64encode(
        json.dumps(payload_data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    del payload_data
    if len(payload) > MAX_BODY:
        raise ValueError("sandbox payload exceeds size limit")
    use_stdin = len(payload) > 60_000
    container = DOCKER.containers.run(
        IMAGE,
        command=["--stdin-line"] if use_stdin else [payload],
        detach=True,
        stdin_open=use_stdin,
        network_mode="none",
        read_only=True,
        user="65534:65534",
        cap_drop=["ALL"],
        security_opt=["no-new-privileges:true"],
        mem_limit="384m",
        memswap_limit="384m",
        cpu_quota=50000,
        cpu_period=100000,
        pids_limit=16,
        tmpfs={"/tmp": "rw,noexec,nosuid,size=64m,mode=1777"},
        log_config=LogConfig(type="local", config={"max-size": "6m", "max-file": "2"}),
        auto_remove=False,
        labels={"boostudy.role": "python-task-sandbox"},
    )
    try:
        if use_stdin:
            sock = container.attach_socket(params={"stdin": 1, "stream": 1})
            try:
                raw_sock = getattr(sock, "_sock", sock)
                raw_sock.sendall((payload + "\n").encode("ascii"))
            finally:
                try:
                    sock.close()
                except Exception:
                    pass
        del payload
        exit_state = container.wait(timeout=timeout)
        if int(exit_state.get("StatusCode", 1)) != 0:
            return None
        logs = container.logs(stdout=True, stderr=False)
        if len(logs) > 6_000_000:
            return None
        return _parse_container_result(logs)
    except Exception:
        try:
            container.kill()
        except Exception:
            pass
        raise
    finally:
        try:
            container.remove(force=True)
        except APIError:
            pass


def _grade(source, cases):
    result = _execute({"mode": "grade", "code": source, "test_cases": cases})
    if not isinstance(result, dict):
        return {"success": True, "passed": 0, "total": len(cases), "correct": False}
    passed = max(0, min(len(cases), int(result.get("passed", 0))))
    return {"success": True, "passed": passed, "total": len(cases), "correct": passed == len(cases)}


def _run_code(source, input_text, task_files):
    result = _execute({
        "mode": "run", "code": source, "input": input_text, "task_files": task_files,
    }, timeout=16)
    if not isinstance(result, dict) or result.get("success") is not True:
        raise RuntimeError("isolated run failed")
    return result


def _run_raw_code(source, input_text, timeout_seconds):
    result = _execute({
        "mode": "raw-run", "code": source, "stdin": input_text,
        "timeout_seconds": timeout_seconds,
    }, timeout=7)
    if not isinstance(result, dict) or result.get("success") is not True:
        raise RuntimeError("isolated run failed")
    return result


def _trace_code(source, file_name, inputs, pause_on_input, max_steps):
    result = _execute({
        "mode": "trace", "code": source, "file_name": file_name,
        "inputs": inputs, "pause_on_input": pause_on_input, "max_steps": max_steps,
    }, timeout=5)
    if not isinstance(result, dict):
        raise RuntimeError("isolated trace failed")
    return result


class Handler(BaseHTTPRequestHandler):
    server_version = "BooStudyPythonSandbox/1"

    def log_message(self, _format, *_args):
        # Do not log student source, hidden tests, or program output.
        return

    def _reply(self, status, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path != "/health":
            self._reply(404, {"success": False})
            return
        self._reply(200, {"success": True, "ready": DOCKER is not None})

    def do_POST(self):
        if self.path not in {"/grade", "/run", "/raw-run", "/trace"}:
            self._reply(404, {"success": False})
            return
        self.connection.settimeout(24)
        provided_token = (self.headers.get("X-Python-Sandbox-Token") or "").strip()
        if not API_TOKEN or not hmac.compare_digest(provided_token, API_TOKEN):
            self._reply(403, {"success": False})
            return
        if not SLOTS.acquire(blocking=False):
            self._reply(429, {"success": False})
            return
        try:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > MAX_BODY:
                    self._reply(413, {"success": False})
                    return
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("invalid request")
                if self.path == "/run":
                    source = data.get("code")
                    input_text = data.get("input", "")
                    task_files = data.get("task_files", [])
                    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > 24_000:
                        raise ValueError("invalid code")
                    if not isinstance(input_text, str) or len(input_text.encode("utf-8")) > 65_536:
                        raise ValueError("invalid input")
                    if not isinstance(task_files, list) or len(task_files) > 16:
                        raise ValueError("invalid files")
                    action = ("run", source, input_text, task_files)
                elif self.path == "/raw-run":
                    source = data.get("code")
                    input_text = data.get("stdin", "")
                    timeout_seconds = data.get("timeout_seconds", 2.0)
                    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > 24_000:
                        raise ValueError("invalid code")
                    if not isinstance(input_text, str) or len(input_text.encode("utf-8")) > 20_000:
                        raise ValueError("invalid input")
                    if not isinstance(timeout_seconds, (int, float)) or not 0.5 <= float(timeout_seconds) <= 5.0:
                        raise ValueError("invalid timeout")
                    action = ("raw-run", source, input_text, float(timeout_seconds))
                elif self.path == "/trace":
                    source = data.get("code")
                    file_name = data.get("file_name", "main.py")
                    inputs = data.get("inputs")
                    max_steps = data.get("max_steps", 200)
                    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > 24_000:
                        raise ValueError("invalid code")
                    if not isinstance(file_name, str) or len(file_name) > 128:
                        raise ValueError("invalid filename")
                    if not isinstance(max_steps, int) or not 1 <= max_steps <= 200:
                        raise ValueError("invalid step limit")
                    if isinstance(inputs, str) and len(inputs.encode("utf-8")) > 16_384:
                        raise ValueError("invalid inputs")
                    action = (
                        "trace", source, file_name, inputs,
                        bool(data.get("pause_on_input", True)), max_steps,
                    )
                else:
                    source = data.get("code")
                    raw_cases = data.get("test_cases")
                    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > 24_000 or "\x00" in source:
                        raise ValueError("invalid code")
                    if not isinstance(raw_cases, list) or not 1 <= len(raw_cases) <= 10:
                        raise ValueError("invalid tests")
                    cases = []
                    for case in raw_cases:
                        if not isinstance(case, dict):
                            raise ValueError("invalid test case")
                        input_text = str(case.get("input", ""))
                        expected = str(case.get("output", ""))
                        if len(input_text.encode("utf-8")) > 8192 or len(expected.encode("utf-8")) > 8192:
                            raise ValueError("test case too large")
                        cases.append({"input": input_text, "output": expected})
                    action = ("grade", source, cases)
            except (ValueError, TypeError, AttributeError, json.JSONDecodeError):
                self._reply(400, {"success": False})
                return
            try:
                if action[0] == "run":
                    result = _run_code(action[1], action[2], action[3])
                elif action[0] == "raw-run":
                    result = _run_raw_code(action[1], action[2], action[3])
                elif action[0] == "trace":
                    result = _trace_code(*action[1:])
                else:
                    result = _grade(action[1], action[2])
                self._reply(200, result)
            except Exception:
                # Never expose host, container, runner, or source diagnostics.
                self._reply(503, {"success": False})
        finally:
            SLOTS.release()


def main():
    global DOCKER
    if not API_TOKEN:
        raise RuntimeError("PYTHON_TASK_SANDBOX_TOKEN must be configured")
    DOCKER = docker.from_env(timeout=8)
    DOCKER.ping()
    _build_sandbox_image(DOCKER)
    host = os.getenv("PYTHON_TASK_SANDBOX_HOST", "0.0.0.0")
    port = int(os.getenv("PYTHON_TASK_SANDBOX_PORT", "8777"))
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
