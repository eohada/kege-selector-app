"""Entrypoint for short-lived, networkless Python execution containers."""
from __future__ import annotations

import base64
import json
import os
import resource
import signal
import sys
import time


sys.path.insert(0, "/opt")
from python_runner import PYTHON_RUNNER, execute_forked_sandbox, truncate_output_head_tail


MAX_SOURCE_BYTES = 24_000
MAX_IO_BYTES = 65_536
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_TASK_BYTES = 16 * 1024 * 1024
MAX_CREATED_FILE_BYTES = 2 * 1024 * 1024
MAX_RESULT_BYTES = 5_500_000
MAX_TURTLE_BYTES = 512_000
RESULT_BEGIN_MARKER = "__BOOSTUDY_RESULT_BEGIN__"
RESULT_END_MARKER = "__BOOSTUDY_RESULT_END__"


def _set_limits():
    resource.setrlimit(resource.RLIMIT_CPU, (6, 6))
    resource.setrlimit(resource.RLIMIT_FSIZE, (4 * 1024 * 1024, 4 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    resource.setrlimit(resource.RLIMIT_NPROC, (8, 8))
    resource.setrlimit(resource.RLIMIT_AS, (320 * 1024 * 1024, 320 * 1024 * 1024))


def _decode_payload():
    if len(sys.argv) == 2 and sys.argv[1] == "--stdin-line":
        line = sys.stdin.buffer.readline(24 * 1024 * 1024 + 4096)
        if not line:
            raise ValueError("missing stdin payload")
        raw = base64.urlsafe_b64decode(line.strip())
        return json.loads(raw)
    if len(sys.argv) != 2 or len(sys.argv[1]) > 120_000:
        raise ValueError("invalid payload")
    raw = base64.urlsafe_b64decode(sys.argv[1].encode("ascii"))
    return json.loads(raw)


def _validate_source(source):
    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError("invalid code")
    return source


def _write_task_files_fast(workdir: str, task_files):
    if not isinstance(task_files, list) or len(task_files) > 16:
        raise ValueError("invalid task files")
    total = 0
    readonly_names = []
    initial_snapshots = {}
    workdir_real = os.path.realpath(workdir)
    for item in task_files:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ValueError("invalid task file")
        name = item["name"]
        if (
            not name or len(name) > 180 or "\\" in name or name.startswith("/")
            or any(part in {"", ".", ".."} for part in name.split("/"))
        ):
            raise ValueError("invalid task file name")
        encoded = item.get("content")
        if not isinstance(encoded, str) or len(encoded) > MAX_FILE_BYTES * 2:
            raise ValueError("invalid task file content")
        content = base64.b64decode(encoded, validate=True)
        if len(content) > MAX_FILE_BYTES:
            raise ValueError("task file exceeds max size")
        total += len(content)
        if total > MAX_TOTAL_TASK_BYTES:
            raise ValueError("task files too large")
        target = os.path.join(workdir_real, *name.split("/"))
        parent = os.path.dirname(target)
        if parent and parent != workdir_real:
            os.makedirs(parent, exist_ok=True)
        resolved = os.path.realpath(target)
        if resolved != workdir_real and not resolved.startswith(workdir_real + os.sep):
            raise ValueError("invalid task file path")
        with open(resolved, "wb") as fh:
            fh.write(content)
        is_readonly = bool(item.get("readonly", True))
        if is_readonly:
            os.chmod(resolved, 0o444)
            readonly_names.append(name)
        else:
            os.chmod(resolved, 0o644)
        initial_snapshots[name] = content
    return readonly_names, initial_snapshots


def _collect_created_files_fast(workdir: str, initial_snapshots: dict, readonly_names: set[str]):
    created = []
    root_real = os.path.realpath(workdir)
    for walk_root, dirnames, filenames in os.walk(root_real):
        dirnames.sort()
        for fname in sorted(filenames):
            if fname.startswith(".boostudy_"):
                continue
            full = os.path.join(walk_root, fname)
            if os.path.islink(full):
                continue
            try:
                resolved = os.path.realpath(full)
                if resolved != root_real and not resolved.startswith(root_real + os.sep):
                    continue
                rel = os.path.relpath(resolved, root_real).replace(os.sep, "/")
                if rel in readonly_names:
                    continue
                size = os.path.getsize(resolved)
                if size > MAX_CREATED_FILE_BYTES:
                    continue
                with open(resolved, "rb") as fh:
                    raw = fh.read(MAX_CREATED_FILE_BYTES + 1)
                if len(raw) > MAX_CREATED_FILE_BYTES:
                    continue
                if rel in initial_snapshots and initial_snapshots[rel] == raw:
                    continue
                created.append({
                    "name": rel,
                    "size": len(raw),
                    "content_b64": base64.b64encode(raw).decode("ascii"),
                })
                if len(created) >= 8:
                    return created
            except OSError:
                continue
    return created


def _read_capped(path, limit=MAX_IO_BYTES):
    path_str = str(path)
    try:
        size = os.path.getsize(path_str)
    except OSError:
        return ""
    if size <= 0:
        return ""
    try:
        if size <= limit * 2:
            with open(path_str, "rb") as fh:
                text = fh.read().decode("utf-8", errors="replace")
            return truncate_output_head_tail(text, limit)
        half_bytes = limit
        with open(path_str, "rb") as fh:
            head_raw = fh.read(half_bytes)
            fh.seek(max(0, size - half_bytes))
            tail_raw = fh.read(half_bytes)
        head = head_raw.decode("utf-8", errors="ignore")
        tail = tail_raw.decode("utf-8", errors="ignore")
        omitted_bytes = max(1, size - len(head_raw) - len(tail_raw))
        return truncate_output_head_tail(
            f"{head}\n... [пропущено {omitted_bytes} байт] ...\n{tail}",
            limit,
        )
    except OSError:
        return ""


def _wait_forked_child(pid: int, timeout_s: float = 10.0):
    deadline = time.monotonic() + timeout_s
    delay = 0.002
    while True:
        done_pid, status = os.waitpid(pid, os.WNOHANG)
        if done_pid == pid:
            if os.WIFEXITED(status):
                return os.WEXITSTATUS(status)
            return -1
        if time.monotonic() >= deadline:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                os.waitpid(pid, 0)
            except OSError:
                pass
            return None
        time.sleep(delay)
        if delay < 0.015:
            delay = min(0.015, delay * 1.5)


def _run_python(source, input_text="", task_files=None):
    if not isinstance(input_text, str) or len(input_text.encode("utf-8")) > MAX_IO_BYTES:
        raise ValueError("invalid input")
    _tmp_base = os.environ.get("TMPDIR") or "/tmp"
    root = os.path.join(_tmp_base, f"bs_run_{os.getpid()}_{int(time.monotonic() * 1000)}")
    workdir = os.path.join(root, "work")
    os.makedirs(workdir, mode=0o700, exist_ok=True)
    readonly_names, initial_snapshots = _write_task_files_fast(workdir, task_files or [])
    task_files = None
    stdout_path = os.path.join(root, "stdout")
    stderr_path = os.path.join(root, "stderr")

    try:
        use_fork = hasattr(os, "fork") and len(sys._current_frames()) <= 1
        if use_fork:
            sys.stdout.flush()
            sys.stderr.flush()
            pid = os.fork()
            if pid == 0:
                try:
                    out_fd = os.open(stdout_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    err_fd = os.open(stderr_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    os.dup2(out_fd, 1)
                    os.dup2(err_fd, 2)
                    if out_fd > 2:
                        os.close(out_fd)
                    if err_fd > 2 and err_fd != out_fd:
                        os.close(err_fd)
                    os.closerange(3, 1024)
                    os.chdir(workdir)
                    os.environ.clear()
                    os.environ["PYTHONIOENCODING"] = "utf-8"
                    os.environ["HOME"] = workdir
                    _set_limits()
                    execute_forked_sandbox(source, input_text, readonly_names)
                    os._exit(0)
                except BaseException:
                    os._exit(1)
            return_code = _wait_forked_child(pid, timeout_s=10.0)
        else:
            import subprocess
            with open(stdout_path, "wb") as stdout_file, open(stderr_path, "wb") as stderr_file:
                try:
                    result = subprocess.run(
                        [sys.executable, "-I", "-S", "-c", PYTHON_RUNNER],
                        input=json.dumps(
                            {"code": source, "input": input_text, "readonly_files": readonly_names},
                            ensure_ascii=False,
                        ),
                        text=True,
                        stdout=stdout_file,
                        stderr=stderr_file,
                        cwd=workdir,
                        env={"PYTHONIOENCODING": "utf-8", "HOME": workdir},
                        timeout=10,
                        check=False,
                        preexec_fn=_set_limits,
                    )
                    return_code = result.returncode
                except subprocess.TimeoutExpired:
                    return_code = None

        stdout = _read_capped(stdout_path)
        stderr = _read_capped(stderr_path)
        if return_code is None:
            stderr = "Превышено время выполнения (макс. 6 с)."
        elif return_code != 0 and not stderr:
            stderr = "Выполнение остановлено лимитами изолированной песочницы."

        turtle_b64 = None
        svg_path = os.path.join(workdir, ".boostudy_turtle.svg")
        if "turtle" in source.lower() and os.path.isfile(svg_path):
            try:
                if os.path.getsize(svg_path) <= MAX_TURTLE_BYTES:
                    with open(svg_path, "rb") as sf:
                        svg_bytes = sf.read()
                    if b"<line" in svg_bytes or b"<circle" in svg_bytes or b"<path" in svg_bytes:
                        turtle_b64 = base64.b64encode(svg_bytes).decode("ascii")
            except OSError:
                pass
        if not stdout and not stderr and "turtle" in source.lower() and not turtle_b64:
            stdout = "[turtle] Код выполнен. В программе нет видимых линий или точек."
        created_files = _collect_created_files_fast(workdir, initial_snapshots, set(readonly_names))
        return {
            "success": True,
            "stdout": stdout.strip(),
            "stderr": stderr.strip(),
            "turtle_b64": turtle_b64,
            "created_files": created_files,
        }
    finally:
        for dp, dn, fn in os.walk(root, topdown=False):
            for name in fn:
                try:
                    os.unlink(os.path.join(dp, name))
                except OSError:
                    pass
            for name in dn:
                try:
                    os.rmdir(os.path.join(dp, name))
                except OSError:
                    pass
        try:
            os.rmdir(root)
        except OSError:
            pass


def _run_raw_python(source, input_text="", timeout_seconds=2.0):
    import subprocess
    import tempfile
    from pathlib import Path

    source = _validate_source(source)
    if not isinstance(input_text, str) or len(input_text.encode("utf-8")) > 20_000:
        raise ValueError("invalid input")
    timeout_seconds = max(0.5, min(float(timeout_seconds), 5.0))
    _tmp_base = os.environ.get("TMPDIR") or "/tmp"
    with tempfile.TemporaryDirectory(dir=_tmp_base) as temp_root:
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
    import subprocess
    import tempfile
    from pathlib import Path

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
        _tmp_base = os.environ.get("TMPDIR") or "/tmp"
        with tempfile.TemporaryDirectory(dir=_tmp_base) as temp_root:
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
        _emit_framed_result(output)
    except BaseException:
        _emit_framed_result(json.dumps({"success": False, "error": "Изолированный запуск не выполнен."}))


def _emit_framed_result(output: str) -> None:
    """Emit framed JSON in <=8192-char chunks so Docker log splitting never corrupts output."""
    print(RESULT_BEGIN_MARKER)
    for idx in range(0, len(output), 8192):
        print(output[idx:idx + 8192])
    print(RESULT_END_MARKER)


if __name__ == "__main__":
    main()
