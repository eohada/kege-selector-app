"""Trainer runner client; all untrusted execution stays in the isolated sandbox service."""
from __future__ import annotations

import ast
import json
import os
from typing import Any

from app.python_sandbox_client import PythonSandboxUnavailable, run_python_raw


_SAFE_IMPORTS = {
    'collections', 'fnmatch', 'functools', 'ipaddress', 'itertools', 'math', 're',
}
_BANNED_NAMES = {
    'eval', 'exec', 'compile', 'open', '__import__', 'globals', 'locals',
    'vars', 'breakpoint',
}


def is_runner_enabled() -> bool:
    requested = (os.environ.get('TRAINER_ENABLE_RUNNER') or '').strip().lower() in {'1', 'true', 'yes', 'on'}
    return bool(requested and os.environ.get('PYTHON_TASK_SANDBOX_URL') and os.environ.get('PYTHON_TASK_SANDBOX_TOKEN'))


def validate_python_code_for_runner(code: str) -> dict[str, Any]:
    """Reject obvious unsafe syntax for useful feedback; container isolation is the boundary."""
    code = code or ''
    if not code.strip():
        return {'ok': False, 'issues': [{'kind': 'empty', 'message': 'Код пустой.'}]}
    if len(code.encode('utf-8')) > 20_000:
        return {'ok': False, 'issues': [{'kind': 'too_large', 'message': 'Код слишком большой для запуска.'}]}
    try:
        tree = ast.parse(code, filename='<student_code>')
    except SyntaxError as exc:
        return {'ok': False, 'issues': [{'kind': 'syntax', 'message': f'Синтаксическая ошибка: {exc.msg}', 'line': exc.lineno}]}

    issues = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split('.')[0] not in _SAFE_IMPORTS:
                    issues.append({'kind': 'import', 'message': f'Импорт {alias.name} недоступен.', 'line': node.lineno})
        elif isinstance(node, ast.ImportFrom):
            if (node.module or '').split('.')[0] not in _SAFE_IMPORTS:
                issues.append({'kind': 'import', 'message': 'Этот импорт недоступен.', 'line': node.lineno})
        elif isinstance(node, ast.Attribute) and node.attr.startswith('_'):
            issues.append({'kind': 'attribute', 'message': 'Служебные атрибуты недоступны.', 'line': node.lineno})
        elif isinstance(node, ast.Name) and (node.id.startswith('_') or node.id in _BANNED_NAMES):
            issues.append({'kind': 'name', 'message': f'Имя {node.id} недоступно.', 'line': node.lineno})
    return {'ok': not issues, 'issues': issues, 'allowed_imports': sorted(_SAFE_IMPORTS)}


def _runner_disabled() -> dict[str, Any]:
    return {'ok': False, 'error': 'runner_disabled', 'details': 'Изолированный запуск кода не настроен.'}


def run_python_program(*, code: str, stdin: str = '', timeout_seconds: float = 2.0) -> dict[str, Any]:
    if not is_runner_enabled():
        return _runner_disabled()
    validation = validate_python_code_for_runner(code)
    if not validation.get('ok'):
        return {'ok': False, 'error': 'security_block', 'details': 'Код содержит недопустимые конструкции.', 'validation': validation}
    try:
        result = run_python_raw(code, stdin=stdin or '', timeout_seconds=timeout_seconds)
    except PythonSandboxUnavailable:
        return _runner_disabled()
    return {
        'ok': bool(result.get('ok')),
        'stdout': result.get('stdout', ''),
        'stderr': result.get('stderr', ''),
        'error': result.get('error'),
        'details': result.get('stderr') or None,
    }


def run_python_solve_tests(*, code: str, tests: list[dict[str, Any]], timeout_seconds: float = 2.0) -> dict[str, Any]:
    if not is_runner_enabled():
        return _runner_disabled()
    validation = validate_python_code_for_runner(code)
    if not validation.get('ok'):
        return {'ok': False, 'error': 'security_block', 'details': 'Код содержит недопустимые конструкции.', 'validation': validation}
    if not isinstance(tests, list) or not 1 <= len(tests) <= 10:
        return {'ok': False, 'error': 'invalid_tests', 'details': 'Допускается от 1 до 10 тестов.'}

    wrapper = (
        code
        + '\nimport json as _json\nimport sys as _sys\n'
        + '_input = _json.loads(_sys.stdin.read())\n'
        + '_result = solve(_input)\n'
        + "print('' if _result is None else str(_result))\n"
    )
    results = []
    for case in tests:
        if not isinstance(case, dict):
            return {'ok': False, 'error': 'invalid_tests', 'details': 'Некорректный формат теста.'}
        expected = '' if case.get('expected') is None else str(case.get('expected'))
        try:
            run = run_python_raw(
                wrapper,
                stdin=json.dumps(case.get('input'), ensure_ascii=False),
                timeout_seconds=timeout_seconds,
            )
            got = (run.get('stdout') or '').strip()
            ok = bool(run.get('ok')) and got == expected
            results.append({
                'name': str(case.get('name') or ''),
                'expected': expected,
                'got': got if run.get('ok') else None,
                'ok': ok,
                **({'error': run.get('error')} if not run.get('ok') else {}),
            })
        except PythonSandboxUnavailable:
            return _runner_disabled()
    return {'ok': True, 'results': results}
