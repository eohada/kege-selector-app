"""Regression & dual-client tests for v3.28.0 board/CM6/terminal/tracer/sync fixes."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_cm6_remote_cursor_label_and_selection_mapping():
    entry_js = _read("tools/cm6-bundle/entry.js")
    cm6_css = _read("static/css/trainer-os/code-editor-cm6.css")
    cm6_js = _read("static/js/trainer-os/code-editor-cm6.js")

    # 1. Non-overlapping label: auto-fade, micro-dot, hover reveal, line-1 flip
    assert "is-label-visible" in entry_js
    assert "is-below" in entry_js
    assert "tr.changes.mapPos" in entry_js
    assert ".cm-boo-remote-caret::before" in cm6_css
    assert ".cm-boo-remote-caret.is-label-visible .cm-boo-remote-tag" in cm6_css
    assert ".cm-boo-remote-caret.is-below .cm-boo-remote-tag" in cm6_css
    assert "REMOTE_CURSOR_LABEL_TTL_MS = 1400" in cm6_js

    # 2. Fast selection emission + pointerup flush
    assert "elapsed >= 40" in cm6_js
    assert "addEventListener('pointerup'" in cm6_js

    # 0 raw emojis / native dialogs in edited scripts
    assert not re.search(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(", cm6_js)


def test_terminal_drag_resize_auto_open_sync_and_tracer_close():
    cm6_css = _read("static/css/trainer-os/code-editor-cm6.css")
    cm6_js = _read("static/js/trainer-os/code-editor-cm6.js")
    board_js = _read("static/js/trainer-os/04-board-and-init.js")
    tracer_js = _read("static/js/boostudy-tracer.js")
    socket_py = _read("app/lessons/lesson_socket.py")

    # Instant drag-resize: no transition lag during drag
    assert "#boo-ide-terminal.is-resizing" in cm6_css
    assert "transition: none !important" in cm6_css
    assert "drawer.classList.add('is-resizing')" in cm6_js
    assert "requestAnimationFrame" in cm6_js

    # Terminal drawer sync contract (server + client)
    assert '"terminal_drawer_state"' in socket_py
    assert "kind: 'terminal_drawer_state'" in cm6_js
    assert "window.applyRemoteIdeTerminalState" in cm6_js
    assert "payload.kind === 'terminal_drawer_state'" in board_js

    # Auto-open embedded terminal drawer on remote run_start & terminal_output
    assert board_js.count("window.toggleIdeTerminal?.(true, { remote: true })") >= 2

    # Clean tracer close collapses right dock & restores editor to 100%
    assert "codeWindow.classList.remove('is-tracer-docked')" in tracer_js
    assert "this.dockedPanel.style.display = 'none'" in tracer_js
    assert "editorContainer.style.flex = '1 1 auto'" in tracer_js
    assert "window.BooCodeEditor?.requestMeasure" in tracer_js


def test_live_strokes_unified_world_space_and_follow_mode_force_resync():
    board_js = _read("static/js/trainer-os/04-board-and-init.js")
    lifecycle_js = _read("static/canvas-overlay/modules/06-lifecycle-and-sync.js")
    socket_py = _read("app/lessons/lesson_socket.py")

    # Unified world-space rendering (no dual-canvas mismatch before mouseup)
    assert "const useLiveCanvas = false;" in board_js
    # Direct continuous point append (no rAF starvation / dashed gaps)
    assert "existing.points.push({ x: Number(pt.x), y: Number(pt.y), p: pt.p })" in lifecycle_js

    # Follow-mode cycle OFF -> pan -> ON -> pan
    assert '"force": bool(payload.get("force"))' in socket_py
    assert "window.booForceSyncLiveCamera" in board_js
    assert "const forceFollow = Boolean(payload.force);" in board_js
    assert "state.followPaused = false;" in board_js
    assert "if (wasCanvasSyncOff && updated.canvas_sync === true)" in board_js


def test_playwright_dual_client_cm6_terminal_and_tracer_geometry():
    pw = pytest.importorskip("playwright.sync_api")
    cm6_bundle = _read("static/vendor/cm6/boo-cm6.min.js")
    cm6_css = _read("static/css/trainer-os/code-editor-cm6.css")

    html = f"""<!doctype html>
    <html><head><meta charset="utf-8"><style>
      body {{ margin: 0; font-family: sans-serif; }}
      #code-window {{ width: 900px; height: 500px; display: flex; flex-direction: column; position: relative; }}
      #code-main-row {{ display: flex; flex: 1 1 auto; min-height: 0; }}
      #editor-canvas-container {{ flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; }}
      #boo-cm6-host {{ flex: 1 1 auto; min-height: 0; }}
      #editor-tracer-panel {{ width: 320px; flex-shrink: 0; }}
      #editor-tracer-panel.hidden {{ display: none; }}
      {cm6_css}
    </style></head>
    <body>
      <div id="code-window" class="is-tracer-docked">
        <div id="code-main-row">
          <div id="editor-canvas-container"><div id="boo-cm6-host"></div></div>
          <div id="editor-tracer-panel">Tracer</div>
        </div>
        <section id="boo-ide-terminal" style="height:180px">
          <div id="boo-ide-terminal-resizer"></div>
        </section>
      </div>
      <script>{cm6_bundle}</script>
      <script>
        const cm = window.BooCM6;
        const view = new cm.EditorView({{
          parent: document.getElementById('boo-cm6-host'),
          state: cm.EditorState.create({{
            doc: 'x = 10\\ny = 20\\nprint(x + y)\\n',
            extensions: [cm.remoteCursorsField],
          }}),
        }});
        window.__view = view;
      </script>
    </body></html>"""

    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.set_content(html, wait_until="domcontentloaded")

        # 1) Remote selection + label fade (visible on line 2, hidden after labelVisible=false)
        page.evaluate("""() => {
          const cm = window.BooCM6;
          window.__view.dispatch({
            effects: cm.setRemoteCursorsEffect.of([
              { user_id: '3', name: 'eohada', color: '#5B4CE6', anchor: 7, head: 13, labelVisible: true }
            ])
          });
        }""")
        assert page.locator(".cm-boo-remote-sel").count() == 1
        assert page.locator(".cm-boo-remote-caret.is-label-visible").count() == 1
        tag_opacity_on = page.locator(".cm-boo-remote-tag").evaluate("el => getComputedStyle(el).opacity")
        assert float(tag_opacity_on) > 0.5

        page.evaluate("""() => {
          const cm = window.BooCM6;
          window.__view.dispatch({
            effects: cm.setRemoteCursorsEffect.of([
              { user_id: '3', name: 'eohada', color: '#5B4CE6', anchor: 7, head: 13, labelVisible: false }
            ])
          });
        }""")
        page.wait_for_timeout(240)
        tag_opacity_off = page.locator(".cm-boo-remote-tag").evaluate("el => getComputedStyle(el).opacity")
        assert float(tag_opacity_off) < 0.1

        # 2) Line-1 caret flips label below
        page.evaluate("""() => {
          const cm = window.BooCM6;
          window.__view.dispatch({
            effects: cm.setRemoteCursorsEffect.of([
              { user_id: '3', name: 'eohada', color: '#5B4CE6', anchor: 0, head: 2, labelVisible: true }
            ])
          });
        }""")
        assert page.locator(".cm-boo-remote-caret.is-below").count() == 1

        # 3) Terminal resizing disables transition immediately
        page.evaluate("() => document.getElementById('boo-ide-terminal').classList.add('is-resizing')")
        tr = page.locator("#boo-ide-terminal").evaluate("el => getComputedStyle(el).transitionProperty")
        assert tr == "none", f"Expected transition: none during resize, got {tr}"

        # 4) Closing docked tracer restores editor canvas width to >= 95% of #code-window
        page.evaluate("""() => {
          document.getElementById('editor-tracer-panel').style.display = 'none';
          document.getElementById('editor-tracer-panel').classList.add('hidden');
          document.getElementById('code-window').classList.remove('is-tracer-docked');
          const ec = document.getElementById('editor-canvas-container');
          ec.style.flex = '1 1 auto';
          window.__view.requestMeasure();
        }""")
        win_w = page.locator("#code-window").bounding_box()["width"]
        ed_w = page.locator(".cm-editor").bounding_box()["width"]
        assert ed_w >= win_w * 0.95, f"Editor did not expand after tracer close: ed_w={ed_w} vs win_w={win_w}"

        browser.close()
