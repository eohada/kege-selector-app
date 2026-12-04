"""Entrypoint for short-lived, networkless Python execution containers."""
from __future__ import annotations

import base64
import json
import os
import resource
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath


sys.path.insert(0, "/opt")
from python_runner import PYTHON_RUNNER


MAX_SOURCE_BYTES = 24_000
MAX_IO_BYTES = 16_384
MAX_FILE_BYTES = 32_768
MAX_RESULT_BYTES = 850_000
MAX_TURTLE_BYTES = 512_000


def _set_limits():
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    resource.setrlimit(resource.RLIMIT_FSIZE, (65_536, 65_536))
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    resource.setrlimit(resource.RLIMIT_NPROC, (8, 8))
    resource.setrlimit(resource.RLIMIT_AS, (128 * 1024 * 1024, 128 * 1024 * 1024))


def _decode_payload():
    if len(sys.argv) != 2 or len(sys.argv[1]) > 120_000:
        raise ValueError("invalid payload")
    raw = base64.urlsafe_b64decode(sys.argv[1].encode("ascii"))
    return json.loads(raw)


def _validate_source(source):
    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError("invalid code")
    return source


def _write_task_files(workdir: Path, task_files):
    if not isinstance(task_files, list) or len(task_files) > 8:
        raise ValueError("invalid task files")
    total = 0
    for item in task_files:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ValueError("invalid task file")
        name = item["name"]
        relative = PurePosixPath(name)
        if (
            not name or len(name) > 180 or "\\" in name or relative.is_absolute()
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            raise ValueError("invalid task file name")
        encoded = item.get("content")
        if not isinstance(encoded, str) or len(encoded) > MAX_FILE_BYTES * 2:
            raise ValueError("invalid task file content")
        content = base64.b64decode(encoded, validate=True)
        total += len(content)
        if total > MAX_FILE_BYTES:
            raise ValueError("task files too large")
        path = workdir.joinpath(*relative.parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.resolve().is_relative_to(workdir.resolve()):
            raise ValueError("invalid task file path")
        path.write_bytes(content)
        path.chmod(0o444)


def _read_capped(path: Path, limit=65_536):
    try:
        return path.read_bytes()[:limit].decode("utf-8", errors="replace")
    except OSError:
        return ""


def _run_python(source, input_text="", task_files=None):
    if not isinstance(input_text, str) or len(input_text.encode("utf-8")) > MAX_IO_BYTES:
        raise ValueError("invalid input")
    with tempfile.TemporaryDirectory(dir="/tmp") as temp_root:
        root = Path(temp_root)
        workdir = root / "work"
        workdir.mkdir(mode=0o700)
        _write_task_files(workdir, task_files or [])
        stdout_path, stderr_path = root / "stdout", root / "stderr"
        with stdout_path.open("wb") as stdout_file, stderr_path.open("wb") as stderr_file:
            try:
                result = subprocess.run(
                    [sys.executable, "-I", "-S", "-c", PYTHON_RUNNER],
                    input=json.dumps({"code": source, "input": input_text}, ensure_ascii=False),
                    text=True,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    cwd=workdir,
                    env={"PYTHONIOENCODING": "utf-8", "HOME": str(workdir)},
                    timeout=4,
                    check=False,
                    preexec_fn=_set_limits,
                )
                return_code = result.returncode
            except subprocess.TimeoutExpired:
                return_code = None
        stdout = _read_capped(stdout_path)
        stderr = _read_capped(stderr_path)
        if return_code is None:
            stderr = "Превышено время выполнения (макс. 4 с)."
        elif return_code != 0 and not stderr:
            stderr = "Выполнение остановлено лимитами изолированной песочницы."

        turtle_b64 = None
        svg_path = workdir / ".boostudy_turtle.svg"
        try:
            if svg_path.is_file() and svg_path.stat().st_size <= MAX_TURTLE_BYTES:
                turtle_b64 = base64.b64encode(svg_path.read_bytes()).decode("ascii")
        except OSError:
            pass
        if not stdout and not stderr and "turtle" in source.lower() and not turtle_b64:
            stdout = "[turtle] Код выполнен. В программе нет видимых линий или точек."
        return {"success": True, "stdout": stdout.strip(), "stderr": stderr.strip(), "turtle_b64": turtle_b64}


def _run_raw_python(source, input_text="", timeout_seconds=2.0):
    source = _validate_source(source)
    if not isinstance(input_text, str) or len(input_text.encode("utf-8")) > 20_000:
        raise ValueError("invalid input")
    timeout_seconds = max(0.5, min(float(timeout_seconds), 5.0))
    with tempfile.TemporaryDirectory(dir="/tmp") as temp_root:
        workdir = Path(temp_root) / "work"
        workdir.mkdir(mode=0o700)
        stdout_path, stderr_path = Path(temp_root) / "stdout", Path(temp_root) / "stderr"
        with stdout_path.open("wb") as stdout_file, stderr_path.open("wb") as stderr_file:
            try:
                result = subprocess.run(
                    [sys.executable, "-I", "-S", "-c", source],
                    input=input_text,
                    text=True,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    cwd=workdir,
                    env={"PYTHONIOENCODING": "utf-8", "HOME": str(workdir)},
                    timeout=timeout_seconds,
                    check=False,
                    preexec_fn=_set_limits,
                )
                return_code = result.returncode
            except subprocess.TimeoutExpired:
                return_code = None
        stderr = _read_capped(stderr_path)
        error = None if return_code == 0 else ("timeout" if return_code is None else "exec_error")
        if return_code is None:
            stderr = "Превышено время выполнения в изолированной песочнице."
        return {
            "success": True,
            "ok": return_code == 0,
            "returncode": return_code,
            "stdout": _read_capped(stdout_path),
            "stderr": stderr,
            "error": error,
        }


def _grade(source, test_cases):
    source = _validate_source(source)
    if not isinstance(test_cases, list) or not 1 <= len(test_cases) <= 10:
        raise ValueError("invalid tests")
    passed = 0
    for case in test_cases:
        if not isinstance(case, dict):
            continue
        input_text = str(case.get("input", ""))
        expected = str(case.get("output", ""))
        if len(input_text.encode("utf-8")) > 8192 or len(expected.encode("utf-8")) > 8192:
            continue
        with tempfile.TemporaryDirectory(dir="/tmp") as temp_root:
            root = Path(temp_root)
            stdout_path, stderr_path = root / "stdout", root / "stderr"
            with stdout_path.open("wb") as stdout_file, stderr_path.open("wb") as stderr_file:
                try:
                    result = subprocess.run(
                        [sys.executable, "-I", "-S", "-c", source],
                        input=input_text,
                        text=True,
                        stdout=stdout_file,
                        stderr=stderr_file,
                        cwd=root,
                        env={"PYTHONIOENCODING": "utf-8", "HOME": str(root)},
                        timeout=1.25,
                        check=False,
                        preexec_fn=_set_limits,
                    )
                except (subprocess.TimeoutExpired, OSError):
                    continue
            actual = _read_capped(stdout_path).rstrip("\r\n")
            error = _read_capped(stderr_path)
        if result.returncode == 0 and not error and actual == expected:
            passed += 1
    return {"passed": passed, "total": len(test_cases), "correct": passed == len(test_cases)}


def _trace(payload):
    from code_tracer import CodeTracer

    source = _validate_source(payload.get("code"))
    max_steps = payload.get("max_steps", 200)
    file_name = payload.get("file_name", "main.py")
    inputs = payload.get("inputs")
    if not isinstance(max_steps, int) or not 1 <= max_steps <= 200:
        raise ValueError("invalid trace limit")
    if not isinstance(file_name, str) or len(file_name) > 128:
        raise ValueError("invalid file name")
    if isinstance(inputs, str) and len(inputs.encode("utf-8")) > MAX_IO_BYTES:
        raise ValueError("invalid trace input")
    if isinstance(inputs, list) and (len(inputs) > 64 or any(len(str(value)) > 1024 for value in inputs)):
        raise ValueError("invalid trace input")
    resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
    result = CodeTracer(max_steps=max_steps, timeout_seconds=2.0).trace(
        source,
        file_name=file_name,
        inputs=inputs,
        pause_on_input=bool(payload.get("pause_on_input", True)),
    )
    raw = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_RESULT_BYTES:
        return {"success": False, "error": "Результат трассировки превышает допустимый размер.", "frames": []}
    return result


def main():
    try:
        payload = _decode_payload()
        if not isinstance(payload, dict):
            raise ValueError("invalid payload")
        mode = payload.get("mode")
        if mode == "grade":
            result = _grade(payload.get("code"), payload.get("test_cases"))
        elif mode == "run":
            result = _run_python(
                _validate_source(payload.get("code")),
                payload.get("input", ""),
                payload.get("task_files", []),
            )
        elif mode == "raw-run":
            result = _run_raw_python(
                payload.get("code"), payload.get("stdin", ""), payload.get("timeout_seconds", 2.0),
            )
        elif mode == "trace":
            result = _trace(payload)
        else:
            raise ValueError("invalid mode")
        output = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        if len(output.encode("utf-8")) > MAX_RESULT_BYTES:
            output = json.dumps({"success": False, "error": "Результат превышает допустимый размер."})
        print(output)
    except BaseException:
        print(json.dumps({"success": False, "error": "Изолированный запуск не выполнен."}))


if __name__ == "__main__":
    main()
