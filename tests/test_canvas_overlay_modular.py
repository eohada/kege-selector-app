"""Regression tests for Stage 2 modularization of static/canvas-overlay/canvas-overlay.js."""
from pathlib import Path

from jinja2 import Environment


ROOT = Path(__file__).resolve().parents[1]
MOD_DIR = ROOT / 'static' / 'canvas-overlay' / 'modules'
EXPECTED_MODULES = [
    '01-state-and-config.js',
    '02-ui-overlay-and-pages.js',
    '03-renderer-and-brushes.js',
    '04-tools-and-input.js',
    '05-history-and-camera.js',
    '06-lifecycle-and-sync.js',
]


def test_no_jinja_tags_in_canvas_overlay_js():
    files = [ROOT / 'static' / 'canvas-overlay' / 'canvas-overlay.js']
    files += sorted(MOD_DIR.glob('*.js'))
    assert len(files) >= 7
    for f in files:
        content = f.read_text(encoding='utf-8')
        assert '{{' not in content, f'Found {{ in {f}'
        assert '{%' not in content, f'Found {{% in {f}'


def test_canvas_overlay_partial_and_templates_parse_and_include_all_modules():
    partial = ROOT / 'templates' / 'sandbox' / 'partials' / 'canvas_overlay_scripts.html'
    partial_src = partial.read_text(encoding='utf-8')
    for mod in EXPECTED_MODULES:
        assert f'canvas-overlay/modules/{mod}' in partial_src
        assert f"asset_ver('canvas-overlay/modules/{mod}')" in partial_src
    assert 'canvas-overlay/canvas-overlay.js' in partial_src

    env = Environment()
    for rel in (
        'templates/sandbox/partials/canvas_overlay_scripts.html',
        'templates/sandbox/trainer.html',
        'templates/task_workspace.html',
        'templates/_partials/canvas_overlay.html',
    ):
        txt = (ROOT / rel).read_text(encoding='utf-8')
        env.parse(txt)
        if rel != 'templates/sandbox/partials/canvas_overlay_scripts.html':
            assert "sandbox/partials/canvas_overlay_scripts.html" in txt, rel


def test_canvas_overlay_critical_symbols_preserved():
    m01 = (MOD_DIR / '01-state-and-config.js').read_text(encoding='utf-8')
    assert 'pageCameraById' in m01
    assert 'function savePageCamera(' in m01
    assert 'function restorePageCamera(' in m01

    m02 = (MOD_DIR / '02-ui-overlay-and-pages.js').read_text(encoding='utf-8')
    assert 'function switchPage(' in m02
    assert 'savePageCamera(prevPageId)' in m02
    assert 'restorePageCamera(pageId)' in m02

    m05 = (MOD_DIR / '05-history-and-camera.js').read_text(encoding='utf-8')
    assert '/sandbox/api/workspaces/' in m05

    m06 = (MOD_DIR / '06-lifecycle-and-sync.js').read_text(encoding='utf-8')
    assert 'async function _booCanvasOpen(' in m06
    assert 'function _booCanvasClose(' in m06

    facade = (ROOT / 'static' / 'canvas-overlay' / 'canvas-overlay.js').read_text(encoding='utf-8')
    assert 'window.BooCanvasOverlay = {' in facade
    assert 'open: _booCanvasOpen' in facade
    assert 'close: _booCanvasClose' in facade
    assert 'openIn,' in facade
    assert 'save: saveToServer' in facade
    assert 'load: loadFromServer' in facade
    assert 'switchPage,' in facade


def test_canvas_overlay_browser_script_syntax_via_vm_script():
    import subprocess

    script = r"""
const fs = require('fs');
const vm = require('vm');
const files = [
  ...fs.readdirSync('static/canvas-overlay/modules').filter(f => f.endsWith('.js')).sort().map(f => 'static/canvas-overlay/modules/' + f),
  'static/canvas-overlay/canvas-overlay.js',
];
const chunks = [];
for (const f of files) {
  const src = fs.readFileSync(f, 'utf8');
  new vm.Script(src, { filename: f });
  chunks.push(src);
}
new vm.Script(chunks.join('\n;\n'), { filename: 'canvas-overlay.combined.js' });
"""
    res = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True, text=True)
    assert res.returncode == 0, f'vm.Script failed:\n{res.stderr}\n{res.stdout}'
