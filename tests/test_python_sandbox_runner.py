import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from app.sandbox.routes import (
    _OUTPUT_TRUNCATION_NOTE,
    _cap_output_bytes,
    _is_safe_run_filename,
    _validate_run_python_payload,
)

ROOT = Path(__file__).resolve().parents[1]


def _run_node(js_expr: str) -> str:
    adapter = (ROOT / 'static' / 'js' / 'trainer-os' / 'code-editor-cm6.js').read_text(encoding='utf-8')
    harness = f"""
const window = {{}};
const localStorage = {{ _d: {{}}, getItem(k) {{ return this._d[k] ?? null; }}, setItem(k, v) {{ this._d[k] = String(v); }} }};
const document = {{
  readyState: 'complete',
  getElementById: () => null,
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener: () => {{}},
  createElement: () => ({{ style: {{}}, classList: {{ add() {{}}, remove() {{}}, toggle() {{}}, contains() {{ return true; }} }}, setAttribute() {{}}, appendChild() {{}}, addEventListener() {{}} }}),
}};
{adapter}
console.log(JSON.stringify(({js_expr})));
"""
    res = subprocess.run(['node', '-e', harness], capture_output=True, text=True, check=True)
    return res.stdout.strip()


def test_should_use_server_python_auto_routing():
    assert json.loads(_run_node("window.shouldUseServerPython('print(2 + 2)', {'main.py': 'print(2 + 2)'}, 'main.py')")) is False
    assert json.loads(_run_node("window.shouldUseServerPython('with open(\"24.txt\") as f: pass', {'main.py': 'x'}, 'main.py')")) is True
    assert json.loads(_run_node("window.shouldUseServerPython('from itertools import pairwise', {'main.py': 'x'}, 'main.py')")) is True
    assert json.loads(_run_node("window.shouldUseServerPython('match x:\\n    case 1: pass', {'main.py': 'x'}, 'main.py')")) is True
    assert json.loads(_run_node("window.shouldUseServerPython('print(1)', {'main.py': 'print(1)', '26.txt': '10 20'}, 'main.py')")) is True
    assert json.loads(_run_node("window.shouldUseServerPython('print(1)', {'main.py': 'print(1)', 'helper.py': 'a=1'}, 'main.py')")) is True
    assert json.loads(_run_node("window.shouldUseServerPython('print(f\"{x=}\")', {'main.py': 'x'}, 'main.py')")) is True


def test_parse_cpython_312_and_skulpt_tracebacks():
    cp_tb = (
        'Traceback (most recent call last):\n'
        '  File "/tmp/bs_run_1/work/main.py", line 12, in <module>\n'
        '    x = int(input())\n'
        'EOFError: EOF when reading a line'
    )
    parsed = json.loads(_run_node(f"window.parsePythonTracebackError({json.dumps(cp_tb)}, 'main.py')"))
    assert parsed['line'] == 12
    assert parsed['file'] == 'main.py'
    assert parsed['type'] == 'EOFError'
    assert parsed['needsStdin'] is True
    assert 'stdin' in parsed['hint'].lower()

    syn_tb = '  File "main.py", line 4\n    if x == 1\n             ^\nSyntaxError: expected \':\''
    parsed_syn = json.loads(_run_node(f"window.parsePythonTracebackError({json.dumps(syn_tb)}, 'main.py')"))
    assert parsed_syn['line'] == 4
    assert parsed_syn['type'] == 'SyntaxError'
    assert parsed_syn['needsStdin'] is False

    sk_tb = "NameError: name 'foo' is not defined on line 7"
    parsed_sk = json.loads(_run_node(f"window.parsePythonTracebackError({json.dumps(sk_tb)}, 'main.py')"))
    assert parsed_sk['line'] == 7
    assert parsed_sk['type'] == 'NameError'


def test_filename_validation_blocks_path_traversal():
    assert _is_safe_run_filename('24.txt') is True
    assert _is_safe_run_filename('helper_1.py') is True
    assert _is_safe_run_filename('main.py', require_py=True) is True
    assert _is_safe_run_filename('../etc/passwd') is False
    assert _is_safe_run_filename('/etc/passwd') is False
    assert _is_safe_run_filename('sub/file.txt') is False
    assert _is_safe_run_filename('a\\b.txt') is False
    assert _is_safe_run_filename('.hidden.txt') is False
    assert _is_safe_run_filename('bad.exe') is False


def test_validate_run_python_payload_and_truncation():
    code, entry, task_files, stdin_text, timeout_sec = _validate_run_python_payload({
        'code': 'print(open("24.txt").read())',
        'entry_file': 'main.py',
        'files': {'main.py': 'ignored', '24.txt': 'ABC'},
        'stdin': '42\n',
        'timeout_sec': 8,
    })
    assert entry == 'main.py'
    assert stdin_text == '42\n'
    assert timeout_sec == 8.0
    assert len(task_files) == 1
    assert task_files[0] == ('24.txt', b'ABC', True)

    with pytest.raises(ValueError):
        _validate_run_python_payload({'code': 'print(1)', 'files': {'../etc/passwd': 'x'}})

    huge = '1\n' * 150_000
    capped, truncated = _cap_output_bytes(huge, 200 * 1024)
    assert truncated is True
    assert capped.endswith(_OUTPUT_TRUNCATION_NOTE)


def test_run_python_route_releases_db_session_before_sandbox_call():
    src = (ROOT / 'app' / 'sandbox' / 'routes.py').read_text(encoding='utf-8')
    fn_block = src.split('def run_python_server_api():')[1]
    assert 'db.session.remove()' in fn_block
    assert fn_block.index('db.session.remove()') < fn_block.index('run_python_code(')
    assert '@login_required' in src.split('def run_python_server_api():')[0][-120:]


def test_ege_templates_present_in_header_and_adapter():
    header = (ROOT / 'templates' / 'sandbox' / 'partials' / 'trainer_os' / 'header.html').read_text(encoding='utf-8')
    assert 'boo-engine-switch-btn' in header
    assert 'Шаблоны ЕГЭ' in header
    for key in ('file', 'itertools', 'lru_cache', 'base', 'divs', 'masks_ip'):
        assert f"insertCodeTemplate?.('{key}')" in header

    runner_js = (ROOT / 'static' / 'js' / 'trainer-os' / '03-runner-theory-notes.js').read_text(encoding='utf-8')
    assert '/sandbox/api/run-python' in runner_js
    assert 'AbortController' in runner_js
    assert 'Выполнение остановлено' in runner_js
