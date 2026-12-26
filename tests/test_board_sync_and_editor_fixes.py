"""Regression & Playwright verification tests for v3.28.1."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SHOT_DIR = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch/v3281")


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_cm6_clean_caret_presence_badge_and_selection_fix():
    entry_js = _read("tools/cm6-bundle/entry.js")
    cm6_css = _read("static/css/trainer-os/code-editor-cm6.css")
    cm6_js = _read("static/js/trainer-os/code-editor-cm6.js")

    # 1. No floating name label on caret; clean 2px caret + top-right badge
    assert "cm-boo-remote-tag" not in entry_js
    assert "display: none !important" in cm6_css
    assert ".boo-remote-presence-badge" in cm6_css
    assert "updateRemotePresenceBadge" in cm6_js

    # 2. Selection emitted on ANY selectionSet + safe color-mix/hex alpha + normalized page/file
    assert "if (update.selectionSet)" in cm6_js
    assert "normPage(entry.page_id) !== normPage(ctx.pageId)" in cm6_js
    assert "cm-remote-selection" in entry_js
    assert "booColorToRgba" in entry_js
    assert "rgba(" in entry_js
    assert "tr.changes.mapPos" in entry_js
    assert "elapsed >= 40" in cm6_js
    assert "final: Boolean(isFinal)" in cm6_js
    assert "addEventListener('pointerup'" in cm6_js
    assert not re.search(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(", cm6_js)

    # 3. Old duplicate pink badge (#code-remote-cursors / renderRemoteCodeCursor) disabled
    board_js = _read("static/js/trainer-os/04-board-and-init.js")
    assert "renderRemoteCodeCursor(payload);" not in board_js
    assert "#code-remote-cursors {\n  display: none !important;\n}" in cm6_css

    # 4. Server relay lets final=True bypass throttle without dropping selection
    socket_py = _read("app/lessons/lesson_socket.py")
    assert "is_final_or_hidden = bool((data or {}).get(\"final\")) or bool((data or {}).get(\"hidden\"))" in socket_py


def test_terminal_tracer_css_and_follow_mode_auto_resume():
    cm6_css = _read("static/css/trainer-os/code-editor-cm6.css")
    cm6_js = _read("static/js/trainer-os/code-editor-cm6.js")
    board_js = _read("static/js/trainer-os/04-board-and-init.js")
    tracer_js = _read("static/js/boostudy-tracer.js")
    tracer_css = _read("static/css/boostudy-tracer.css")
    socket_py = _read("app/lessons/lesson_socket.py")
    renderer_js = _read("static/canvas-overlay/modules/03-renderer-and-brushes.js")

    # Terminal resize & sync
    assert "#boo-ide-terminal.is-resizing" in cm6_css
    assert "transition: none !important" in cm6_css
    assert "drawer.classList.add('is-resizing')" in cm6_js
    assert '"terminal_drawer_state"' in socket_py
    assert board_js.count("window.toggleIdeTerminal?.(true, { remote: true })") >= 2

    # Docked tracer fills 100% height & right slot (no max-width: 48% bug!)
    assert "#editor-tracer-panel:not(.hidden)" in tracer_css
    assert "max-width: 100%;" in tracer_css
    assert "codeWindow.classList.remove('is-tracer-docked')" in tracer_js

    # Live strokes geometry & relay
    assert "miterLimit = 2" in renderer_js
    assert '"start_index"' in socket_py
    assert "start_index: isGeometryPreview ? 0 : sentPointCount" in board_js
    assert "const useLiveCanvas = false;" in board_js

    # Follow-mode auto-resumes after brief local glance (never permanently stuck!)
    assert "if (state.followPaused && controlState().canvas_sync !== false)" in board_js
    assert "state.followPaused = false;" in board_js
    assert '"force": bool(payload.get("force"))' in socket_py


def test_live_stroke_out_of_order_chunks_and_echo_drop_in_node():
    lifecycle_js = _read("static/canvas-overlay/modules/06-lifecycle-and-sync.js")
    # Extract applyRemoteStrokeLive function via Node vm and test out-of-order + duplicate + echo
    assert "localUid > 0 && Number(payload.user_id || payload.sender_id || 0) === localUid" in lifecycle_js
    assert "existing._indexedPts" in lifecycle_js
    assert "Math.hypot" in lifecycle_js

    script = r"""
const fs = require('fs');
const src = fs.readFileSync('static/canvas-overlay/modules/06-lifecycle-and-sync.js', 'utf8');
const start = src.indexOf('function applyRemoteStrokeLive(');
const end = src.indexOf('function scheduleRemoteLiveStrokeDrain(');
const fnSrc = src.slice(start, end);
const remoteLiveStrokes = new Map();
const remoteLiveStrokeDedicatedPreview = new WeakSet();
const remoteLiveStrokePendingQueues = new Map();
const locallyDeletedStrokeIds = new Set();
const pages = [{ id: 'page_1', strokes: [] }];
let currentPageId = 'page_1';
let showTeacherLayer = true;
const window = { trainerOsConfig: { user_id: 3 } };
const scheduleRedraw = () => {};
eval(fnSrc);

// 1) Own echo must be dropped
applyRemoteStrokeLive({ stroke_id: 's1', user_id: 3, client_id: 'c1', phase: 'start', start_index: 0, points: [{ x: 0, y: 0 }] }, { localClientId: 'c1' });
if (remoteLiveStrokes.size !== 0) throw new Error('Echo was not dropped!');

// 2) Out-of-order chunks: 0 -> 2 -> late 1 + duplicate + jitter
applyRemoteStrokeLive({ stroke_id: 's2', user_id: 99, phase: 'start', start_index: 0, points: [{ x: 0, y: 0 }] });
applyRemoteStrokeLive({ stroke_id: 's2', user_id: 99, phase: 'move', start_index: 2, points: [{ x: 100, y: 0 }] });
applyRemoteStrokeLive({ stroke_id: 's2', user_id: 99, phase: 'move', start_index: 1, points: [{ x: 50, y: 0 }, { x: 50.2, y: 0.1 }] });
const pts = remoteLiveStrokes.get('s2').points;
if (pts.length !== 3) throw new Error('Expected 3 ordered points, got ' + JSON.stringify(pts));
if (!(pts[0].x === 0 && pts[1].x === 50 && pts[2].x === 100)) throw new Error('Points not strictly ordered: ' + JSON.stringify(pts));
console.log('OOO_OK', JSON.stringify(pts));
"""
    res = subprocess.run(["node", "-e", script], cwd=str(ROOT), capture_output=True, text=True, check=True)
    assert "OOO_OK" in res.stdout


def test_playwright_tracer_layout_and_cm6_screenshots():
    pw = pytest.importorskip("playwright.sync_api")
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    cm6_bundle = _read("static/vendor/cm6/boo-cm6.min.js")
    cm6_css = _read("static/css/trainer-os/code-editor-cm6.css")
    tracer_css = _read("static/css/boostudy-tracer.css")

    html = f"""<!doctype html>
    <html><head><meta charset="utf-8"><style>
      * {{ box-sizing: border-box; }}
      body {{ margin: 0; background: #f1f5f9; font-family: Inter, system-ui, sans-serif; padding: 24px; }}
      #code-window {{ width: 980px; height: 560px; display: flex; flex-direction: column; position: relative; background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; overflow: hidden; box-shadow: 0 12px 32px rgba(15,23,42,.08); }}
      #code-header {{ height: 42px; flex-shrink: 0; border-bottom: 1px solid #e2e8f0; display: flex; align-items: center; justify-content: space-between; padding: 0 14px; font-size: 13px; font-weight: 700; color: #0f172a; background: #f8fafc; }}
      #code-main-row {{ display: flex; flex: 1 1 auto; min-height: 0; width: 100%; }}
      #editor-canvas-container {{ position: relative; flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; }}
      #boo-cm6-host {{ flex: 1 1 auto; min-height: 0; }}
      #editor-tracer-panel.hidden {{ display: none !important; }}
      .cm-editor {{ height: 100%; font-size: 14px; }}
      .cm-scroller {{ padding-top: 8px; }}
      {cm6_css}
      {tracer_css}
    </style></head>
    <body>
      <div id="code-window" class="is-tracer-docked">
        <div id="code-header"><span>main.py</span><span>Трассировка · Запустить</span></div>
        <div id="code-main-row">
          <div id="editor-canvas-container">
            <div id="boo-cm6-host"></div>
            <div id="boo-remote-presence-badge" class="boo-remote-presence-badge">
              <span class="boo-remote-presence-dot" style="background:#5B4CE6"></span>
              <span>eohada</span>
            </div>
          </div>
          <div id="editor-tracer-panel">
            <div class="boo-tracer-panel" id="boo-tracer-main-panel">
              <div class="boo-tracer-header">
                <div class="boo-tracer-title"><strong>Бу Трассировщик</strong></div>
                <div class="boo-tracer-header-actions">
                  <span class="boo-tracer-step-badge">Шаг 2 / 4</span>
                  <button class="boo-tracer-hdr-btn is-close" type="button">×</button>
                </div>
              </div>
              <div class="boo-tracer-controls" style="display:flex;align-items:center;gap:6px;padding:8px 10px;border-bottom:1px solid #e2e8f0">
                <button type="button" class="boo-tracer-hdr-btn">|&lt;</button>
                <button type="button" class="boo-tracer-hdr-btn">&lt;</button>
                <button type="button" class="boo-tracer-hdr-btn">▶</button>
                <button type="button" class="boo-tracer-hdr-btn">&gt;</button>
                <button type="button" class="boo-tracer-hdr-btn">&gt;|</button>
                <span style="margin-left:auto;font-size:11px;color:#64748b">1×</span>
              </div>
              <div style="flex:1 1 auto;min-height:0;overflow-y:auto;padding:12px">
                <div style="font-size:11px;font-weight:700;color:#64748b;margin-bottom:6px">ПЕРЕМЕННЫЕ</div>
                <div style="padding:8px 10px;border:1px solid #e2e8f0;border-radius:8px;margin-bottom:8px">s = <b>3</b></div>
                <div style="padding:8px 10px;border:1px solid #e2e8f0;border-radius:8px">i = <b>2</b></div>
              </div>
            </div>
          </div>
        </div>
      </div>
      <script>{cm6_bundle}</script>
      <script>
        const cm = window.BooCM6;
        window.__view = new cm.EditorView({{
          parent: document.getElementById('boo-cm6-host'),
          state: cm.EditorState.create({{
            doc: 's = 0\\nfor i in range(1, 5):\\n    s += i\\nprint(s)\\n',
            extensions: [cm.remoteCursorsField],
          }}),
        }});
        window.__view.dispatch({{
          effects: cm.setRemoteCursorsEffect.of([
            {{ user_id: '3', name: 'eohada', color: '#5B4CE6', anchor: 6, head: 38 }}
          ])
        }});
      </script>
    </body></html>"""

    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.set_content(html, wait_until="domcontentloaded")
        page.wait_for_timeout(100)

        # Verify docked tracer fills 100% height of #editor-canvas-container and has NO label on caret
        ec_box = page.locator("#editor-canvas-container").bounding_box()
        tp_box = page.locator("#editor-tracer-panel").bounding_box()
        inner_box = page.locator("#boo-tracer-main-panel").bounding_box()
        assert tp_box["height"] >= ec_box["height"] * 0.98
        assert inner_box["width"] >= tp_box["width"] * 0.98, f"Tracer inner did not fill panel: {inner_box} vs {tp_box}"
        assert page.locator(".cm-boo-remote-tag").count() == 0, "Caret name label MUST be removed!"
        assert page.locator(".cm-remote-selection").count() >= 1
        assert page.locator("#boo-remote-presence-badge").is_visible()
        page.screenshot(path=str(SHOT_DIR / "v3281_1_tracer_open.png"))

        # Screenshot 2: clean cursor + multi-line selection + top-right badge (tracer closed)
        page.evaluate("""() => {
          document.getElementById('editor-tracer-panel').style.display = 'none';
          document.getElementById('editor-tracer-panel').classList.add('hidden');
          document.getElementById('code-window').classList.remove('is-tracer-docked');
          window.__view.requestMeasure();
        }""")
        page.wait_for_timeout(100)
        win_w = page.locator("#code-window").bounding_box()["width"]
        ed_w = page.locator(".cm-editor").bounding_box()["width"]
        assert ed_w >= win_w * 0.95
        sel_w = page.locator(".cm-remote-selection").first.bounding_box()["width"]
        assert sel_w > 20, f"Expected visible selection width > 20, got {sel_w}"
        page.screenshot(path=str(SHOT_DIR / "v3281_2_cm6_selection_badge.png"))

        # Screenshot 3: selection cleared (anchor === head)
        page.evaluate("""() => {
          const cm = window.BooCM6;
          window.__view.dispatch({
            effects: cm.setRemoteCursorsEffect.of([
              { user_id: '3', name: 'eohada', color: '#5B4CE6', anchor: 6, head: 6 }
            ])
          });
        }""")
        assert page.locator(".cm-remote-selection").count() == 0
        page.screenshot(path=str(SHOT_DIR / "v3281_3_tracer_closed.png"))

        browser.close()
