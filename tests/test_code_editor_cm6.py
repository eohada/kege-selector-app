"""Regression tests for BooStudy OS Stage 1 CodeMirror 6 editor upgrade (v3.3.0)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from jinja2 import Environment, FileSystemLoader


ROOT = Path(__file__).resolve().parents[1]


def test_cm6_local_bundle_exists_and_no_external_cdn():
    bundle = ROOT / 'static' / 'vendor' / 'cm6' / 'boo-cm6.min.js'
    br_file = ROOT / 'static' / 'vendor' / 'cm6' / 'boo-cm6.min.js.br'
    gz_file = ROOT / 'static' / 'vendor' / 'cm6' / 'boo-cm6.min.js.gz'
    adapter = ROOT / 'static' / 'js' / 'trainer-os' / 'code-editor-cm6.js'
    css = ROOT / 'static' / 'css' / 'trainer-os' / 'code-editor-cm6.css'

    for path in (bundle, adapter, css):
        assert path.exists(), f'Missing required asset: {path}'

    # Pre-compressed .br/.gz are gitignored build artifacts generated during deploy.
    if br_file.exists():
        assert br_file.stat().st_size < 160 * 1024, f'CM6 .br too large: {br_file.stat().st_size}'
    if gz_file.exists():
        assert gz_file.stat().st_size > 0

    # No external CDN URLs in CM6 bundle or adapter or trainer template
    adapter_text = adapter.read_text(encoding='utf-8')
    trainer_text = (ROOT / 'templates' / 'sandbox' / 'trainer.html').read_text(encoding='utf-8')
    for cdn in ('esm.sh', 'unpkg.com', 'cdn.jsdelivr.net'):
        assert cdn not in adapter_text, f'External CDN {cdn} found in adapter'
        assert cdn not in trainer_text, f'External CDN {cdn} found in trainer.html'

    # Trainer template loads local CM6 bundle, adapter, and CSS
    assert 'vendor/cm6/boo-cm6.min.js' in trainer_text
    assert 'js/trainer-os/code-editor-cm6.js' in trainer_text
    assert 'css/trainer-os/code-editor-cm6.css' in trainer_text

    # Reproducible build files present
    assert (ROOT / 'tools' / 'cm6-bundle' / 'package.json').exists()
    assert (ROOT / 'tools' / 'cm6-bundle' / 'entry.js').exists()
    assert (ROOT / 'tools' / 'cm6-bundle' / 'build.mjs').exists()


def test_cm6_and_modified_trainer_js_pass_browser_vm_script():
    scripts = [
        ROOT / 'static' / 'vendor' / 'cm6' / 'boo-cm6.min.js',
        ROOT / 'static' / 'js' / 'trainer-os' / 'code-editor-cm6.js',
        ROOT / 'static' / 'js' / 'trainer-os' / '01-modals-and-vfs.js',
        ROOT / 'static' / 'js' / 'trainer-os' / '02-modes-and-window-manager.js',
        ROOT / 'static' / 'js' / 'trainer-os' / '03-runner-theory-notes.js',
        ROOT / 'static' / 'js' / 'boostudy-tracer.js',
    ]
    node_code = (
        "const fs=require('fs'),vm=require('vm');"
        "const files=JSON.parse(process.argv[1]);"
        "for (const f of files) { new vm.Script(fs.readFileSync(f,'utf8'), {filename:f}); }"
        "console.log('ALL_VM_OK', files.length);"
    )
    res = subprocess.run(
        ['node', '-e', node_code, json.dumps([str(s) for s in scripts])],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f'vm.Script failed:\n{res.stderr}\n{res.stdout}'
    assert 'ALL_VM_OK' in res.stdout


def test_traceback_parser_and_stdin_queue_behavior():
    adapter = ROOT / 'static' / 'js' / 'trainer-os' / 'code-editor-cm6.js'
    js = r"""
const fs = require('fs');
const vm = require('vm');
const stdinEl = { value: '10\n20\n30' };
const termOut = { children: [], appendChild(el) { this.children.push(el); } };
const doc = {
  readyState: 'loading',
  addEventListener() {},
  getElementById(id) {
    if (id === 'boo-inline-stdin') return stdinEl;
    if (id === 'terminal-console-output') return termOut;
    return null;
  },
  createElement() { return { className: '', textContent: '' }; },
};
const ctx = {
  window: {},
  document: doc,
  localStorage: { getItem: () => null, setItem: () => {} },
  console,
  setTimeout: () => 0,
};
ctx.window = ctx;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);

const e1 = ctx.parsePythonTracebackError('SyntaxError: invalid syntax on line 7');
if (e1.line !== 7 || e1.type !== 'SyntaxError' || !e1.hint) throw new Error('bad e1: ' + JSON.stringify(e1));

const e2 = ctx.parsePythonTracebackError('Traceback\n  File "<stdin>", line 12\nZeroDivisionError: division by zero');
if (e2.line !== 12 || e2.type !== 'ZeroDivisionError' || !e2.hint) throw new Error('bad e2: ' + JSON.stringify(e2));

ctx.resetIdeStdinQueue();
if (ctx.consumeIdeStdinLine('a=') !== '10') throw new Error('bad stdin 1');
if (ctx.consumeIdeStdinLine('b=') !== '20') throw new Error('bad stdin 2');
if (ctx.consumeIdeStdinLine('c=') !== '30') throw new Error('bad stdin 3');
if (ctx.consumeIdeStdinLine('d=') !== null) throw new Error('expected null when queue exhausted');
console.log('PARSER_AND_STDIN_OK');
"""
    res = subprocess.run(['node', '-e', js, str(adapter)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f'Node harness failed:\n{res.stderr}\n{res.stdout}'
    assert 'PARSER_AND_STDIN_OK' in res.stdout


def test_trainer_templates_parse_cleanly():
    env = Environment(loader=FileSystemLoader(str(ROOT / 'templates')))
    for rel in ('sandbox/trainer.html', 'sandbox/partials/trainer_os/header.html'):
        env.parse((ROOT / 'templates' / rel).read_text(encoding='utf-8'))


def test_legacy_autocomplete_disabled_when_cm6_active():
    legacy_ac = (ROOT / 'static' / 'js' / 'boostudy-code-autocomplete.js').read_text(encoding='utf-8')
    assert 'BooCodeEditor?.isActive?.()' in legacy_ac
    vfs_js = (ROOT / 'static' / 'js' / 'trainer-os' / '01-modals-and-vfs.js').read_text(encoding='utf-8')
    assert 'if (!window.BooCodeEditor?.isActive?.())' in vfs_js
    cm6_css = (ROOT / 'static' / 'css' / 'trainer-os' / 'code-editor-cm6.css').read_text(encoding='utf-8')
    assert '#code-autocomplete-popup' in cm6_css


def test_header_has_no_duplicate_runtime_badges_or_status():
    header = (ROOT / 'templates' / 'sandbox' / 'partials' / 'trainer_os' / 'header.html').read_text(encoding='utf-8')
    # Duplicate noisy badge inside tabs bar and duplicate execution indicator in status bar must be gone
    assert 'room-editor-runtime' not in header
    assert 'id="hw-code-save-indicator"' not in header
    assert 'id="status-bar-exec-indicator"' not in header
    assert 'id="boo-status-term-btn"' in header
    assert 'id="boo-font-size-label"' in header
    import re
    visible_html = re.sub(r'<!--.*?-->', '', header, flags=re.DOTALL)
    assert visible_html.count('Python 3.12') == 2  # one branch of if/else inside the single status bar


def test_unified_single_header_has_no_macos_traffic_lights():
    wm_js = (ROOT / 'static' / 'js' / 'trainer-os' / '02-modes-and-window-manager.js').read_text(encoding='utf-8')
    header_block = wm_js.split("header.id = 'code-window-header';")[1].split("editor.append(resize);")[0]
    assert 'lesson-os-window-dot' not in header_block
    assert 'boo-unified-code-header' in header_block
    assert 'header.appendChild(tabs)' in header_block
    assert 'boo-code-dock-btn' in header_block
    assert 'ph-arrows-out-simple' in header_block
    assert 'ph-x' in header_block


def test_v333_header_cascade_and_single_gutter_bar():
    trainer_html = (ROOT / 'templates' / 'sandbox' / 'trainer.html').read_text(encoding='utf-8')
    assert trainer_html.index('lesson-os-v2.css') < trainer_html.index('code-editor-cm6.css')
    assert trainer_html.index('sandbox-overrides.css') < trainer_html.index('code-editor-cm6.css')

    base_css = (ROOT / 'static' / 'css' / 'trainer-os' / 'base.css').read_text(encoding='utf-8')
    assert '[id$="-window-header"]:not(#code-window-header) > div:first-child > div:nth-child(1)' in base_css
    assert '[id$="-window-header"]:not(#code-window-header) > div:first-child > div:nth-child(2)' in base_css
    assert '[id$="-window-header"]:not(#code-window-header) > div:first-child > div:nth-child(n+3)' in base_css

    lesson_css = (ROOT / 'static' / 'css' / 'lesson-os-v2.css').read_text(encoding='utf-8')
    assert '[id$="-header"]:not(#code-window-header):not(#hw-single-file-header)' in lesson_css

    entry_js = (ROOT / 'tools' / 'cm6-bundle' / 'entry.js').read_text(encoding='utf-8')
    assert "'.cm-lineNumbers .cm-activeLineGutter'" in entry_js
    assert "'.cm-foldGutter .cm-activeLineGutter, .cm-boo-status-gutter .cm-activeLineGutter'" in entry_js

    cm6_js = (ROOT / 'static' / 'js' / 'trainer-os' / 'code-editor-cm6.js').read_text(encoding='utf-8')
    assert "const statusBar = document.getElementById('editor-status-bar');" in cm6_js
    assert "const centerCol = statusBar?.parentElement || codeWin;" in cm6_js

    board_js = (ROOT / 'static' / 'js' / 'trainer-os' / '04-board-and-init.js').read_text(encoding='utf-8')
    perm_fn = board_js.split('function renderCodePermission()')[1].split('function studentCanEditPage')[0]
    assert 'boo-access-chip no-drag' in perm_fn
    assert 'bg-emerald-500/10' not in perm_fn


def test_v334_dock_safe_insets_short_chips_drag_grip_and_gutter_divider():
    cm6_js = (ROOT / 'static' / 'js' / 'trainer-os' / 'code-editor-cm6.js').read_text(encoding='utf-8')
    assert 'computeSafeDockInsets' in cm6_js
    assert 'applyDockedInsets' in cm6_js
    assert '--boo-dock-top' in cm6_js
    assert '--boo-dock-bottom' in cm6_js
    assert "e.key !== 'Escape'" in cm6_js

    cm6_css = (ROOT / 'static' / 'css' / 'trainer-os' / 'code-editor-cm6.css').read_text(encoding='utf-8')
    assert 'top: var(--boo-dock-top, 68px) !important;' in cm6_css
    assert 'bottom: var(--boo-dock-bottom, 76px) !important;' in cm6_css
    assert 'border-radius: 14px !important;' in cm6_css
    assert '.boo-code-drag-grip' in cm6_css
    assert 'min-width: 48px !important;' in cm6_css
    assert 'max-width: none !important;' in cm6_css

    header_html = (ROOT / 'templates' / 'sandbox' / 'partials' / 'trainer_os' / 'header.html').read_text(encoding='utf-8')
    assert 'boo-code-drag-grip' in header_html

    board_js = (ROOT / 'static' / 'js' / 'trainer-os' / '04-board-and-init.js').read_text(encoding='utf-8')
    perm_fn = board_js.split('function renderCodePermission()')[1].split('function studentCanEditPage')[0]
    assert 'Личный' in perm_fn
    assert 'Совместный' in perm_fn
    assert 'Только показ' in perm_fn
    assert 'Ученик может писать' not in perm_fn

    entry_js = (ROOT / 'tools' / 'cm6-bundle' / 'entry.js').read_text(encoding='utf-8')
    assert "1px solid rgba(15, 23, 42, 0.08)" in entry_js
    assert "#F5F7FA" in entry_js
    assert "#151923" in entry_js
    assert "minWidth: '34px'" in entry_js
    assert "width: '14px'" in entry_js


def test_v350_stage3_ephemeral_socket_events_and_board_export():
    sock_py = (ROOT / 'app' / 'lessons' / 'lesson_socket.py').read_text(encoding='utf-8')
    cursor_fn = sock_py.split('def _on_lesson_code_cursor(data):')[1].split('@socketio.on(')[0]
    assert '_whiteboard_access' not in cursor_fn
    assert 'include_self=False' in cursor_fn
    assert 'code_sync' in cursor_fn
    assert '500_000' in cursor_fn

    ping_fn = sock_py.split('def _on_lesson_code_line_ping(data):')[1].split('@socketio.on(')[0]
    assert '_whiteboard_access' not in ping_fn
    assert 'include_self=False' in ping_fn
    assert '50_000' in ping_fn
    assert 'code_sync' in ping_fn

    assert 'lesson_code_cursor_clear' in sock_py

    canvas_facade = (ROOT / 'static' / 'canvas-overlay' / 'canvas-overlay.js').read_text(encoding='utf-8')
    assert 'insertImageDataUrl:' in canvas_facade
    assert 'recordBoardHistoryMutation' in canvas_facade
    assert 'realtimeSyncAdapter?.onStrokeCommit?.(stroke)' in canvas_facade

    entry_js = (ROOT / 'tools' / 'cm6-bundle' / 'entry.js').read_text(encoding='utf-8')
    assert 'remoteCursorsField' in entry_js
    assert 'linePingField' in entry_js
    assert 'Math.max(0, Math.min(docLen, Math.floor(rawAnchor)))' in entry_js
    assert 'Math.max(0, Math.min(docLen, Math.floor(rawHead)))' in entry_js

    board_js = (ROOT / 'static' / 'js' / 'trainer-os' / '04-board-and-init.js').read_text(encoding='utf-8')
    assert 'openCodePermissionPopover' in board_js
    assert 'boo-perm-popover' in board_js
    assert 'lesson_code_cursor_clear' in board_js
    assert 'lesson_code_line_ping' in board_js

    header = (ROOT / 'templates' / 'sandbox' / 'partials' / 'trainer_os' / 'header.html').read_text(encoding='utf-8')
    assert 'Вынести код на доску' in header
    assert 'exportCodeToBoard' in header


