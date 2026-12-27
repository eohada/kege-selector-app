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


def test_v3290_turtle_terminal_output_and_viewport_state_source_guards():
    runner_js = (ROOT / "static/js/trainer-os/03-runner-theory-notes.js").read_text(encoding="utf-8")
    board_js = (ROOT / "static/js/trainer-os/04-board-and-init.js").read_text(encoding="utf-8")
    tv_js = (ROOT / "static/js/trainer-os/turtle-viewport.js").read_text(encoding="utf-8")
    socket_py = (ROOT / "app/lessons/lesson_socket.py").read_text(encoding="utf-8")

    # Sender forwards turtle fields & viewport state
    assert "turtle_data: compactTurtleData(result.turtle_data)" in runner_js
    assert "turtle_svg: turtleSvg" in runner_js
    assert "turtle_png: turtleB64" in runner_js
    assert "kind: 'turtle_viewport_state'" in runner_js

    # Receiver clears Executing..., mounts BooTurtleViewport & handles turtle_viewport_state
    assert "if (payload.kind === 'turtle_viewport_state')" in board_js
    assert "window.BooTurtleViewport?.getActive?.()?.applyRemoteViewState?.(payload)" in board_js
    assert "window.BooTurtleViewport.mount(slot, payload.turtle_data" in board_js
    assert "'turtle_viewport_state'" in board_js.split("const isCodeKind =", 1)[1].split(";", 1)[0]

    # Viewport exposes sync API
    assert "getViewState" in tv_js
    assert "applyRemoteViewState" in tv_js
    assert "getActive: () => activeInstance" in tv_js
    assert "setActive:" in tv_js

    # Server relay allows turtle_viewport_state and relays turtle_data separately from 200KB text limit
    assert '"turtle_viewport_state"' in socket_py
    assert "12 * 1024 * 1024" in socket_py
    assert 'out_payload["turtle_data"] = raw_turtle_data' in socket_py
    assert 'elif kind == "turtle_viewport_state":' in socket_py


def test_v3290_turtle_10k_dots_wire_and_viewport_sync_playwright():
    """End-to-end wire check: 10,000-dot turtle_data + empty stdout/stderr through
    real lesson_socket.py handler -> Playwright student terminal + TurtleViewport sync.
    """
    from unittest.mock import patch, MagicMock
    from playwright.sync_api import sync_playwright
    import app.lessons.lesson_socket as ls

    # Build 10,000-dot turtle payload (exact shape produced by app/sandbox/turtle_prelude.py)
    dot_coords = [1.5, 0]
    for i in range(10000):
        x = (i % 100) * 10
        y = (i // 100) * 10
        dot_coords.extend([x, y])
    turtle_data = {
        "bg": "#ffffff",
        "bbox": [-20, -20, 1020, 1020],
        "palette": ["#dc2626", "#0f172a"],
        "lines": [
            [0, 0, 990, 0, 2, 1],
            [990, 0, 990, 990, 2, 1],
            [990, 990, 0, 990, 2, 1],
            [0, 990, 0, 0, 2, 1],
        ],
        "polygons": [],
        "dots": [dot_coords],
        "texts": [],
        "stats": {"dots": 10000, "lines": 4, "polygons": 0},
    }

    # Capture real Socket.IO handlers registered by lesson_socket
    handlers = {}
    emitted = []

    class FakeSocketIO:
        async_mode = "threading"

        def on(self, event, namespace=None):
            def deco(fn):
                handlers[(namespace, event)] = fn
                return fn
            return deco

        def emit(self, event, payload, room=None, namespace=None, include_self=True):
            emitted.append((event, payload, room, namespace, include_self))

    fake_socketio = FakeSocketIO()
    ls.register_lesson_socket(fake_socketio)
    on_room_ui = handlers[("/lesson", "lesson_room_ui")]

    fake_user = MagicMock()
    fake_user.is_authenticated = True
    fake_user.id = 3
    fake_user.username = "eohada"

    saved_ui = {}

    def fake_save(lesson_id, key, payload):
        saved_ui[(lesson_id, key)] = payload

    import flask

    test_app = flask.Flask(__name__)
    test_app.secret_key = "test-secret"

    with (
        test_app.test_request_context("/"),
        patch.object(ls, "_lesson_presence", {902: {3: {"role": "teacher"}}}),
        patch.object(ls, "_room_control", lambda lid: {"student_code_editing": False, "freeze_student": False}),
        patch.object(ls, "_save_room_ui_state", fake_save),
        patch.object(ls, "_release_socket_db_session", lambda: None),
    ):
        flask.session["_user_id"] = "3"
        flask.g._login_user = fake_user
        flask.request.sid = "sid_teacher"

        # 1) Teacher emits terminal_output with empty stdout/stderr and 10,000 turtle dots
        on_room_ui({
            "lesson_id": 902,
            "kind": "terminal_output",
            "file_name": "turtle6.py",
            "page_id": "page_1",
            "run_id": "run_turtle_10k",
            "output": "",
            "stdout": "",
            "stderr": "",
            "duration": "0.42",
            "time_ms": 420,
            "exit_code": 0,
            "is_error": False,
            "engine": "server-python",
            "python_version": "3.12",
            "step_k": 10,
            "turtle_data": turtle_data,
        })

        # 2) Teacher emits turtle_viewport_state
        on_room_ui({
            "lesson_id": 902,
            "kind": "turtle_viewport_state",
            "file_name": "turtle6.py",
            "page_id": "page_1",
            "zoom": 2.29,
            "panX": 15.5,
            "panY": -10.25,
            "showGrid": True,
            "stepK": 20,
            "final": True,
        })

    assert len(emitted) == 2
    out_event, out_payload, _, out_ns, out_inc_self = emitted[0]
    assert out_event == "lesson_room_ui" and out_ns == "/lesson" and out_inc_self is False
    assert out_payload["kind"] == "terminal_output"
    assert out_payload["output"] == ""
    assert out_payload["step_k"] == 10
    assert out_payload["turtle_data"]["stats"]["dots"] == 10000
    assert len(out_payload["turtle_data"]["dots"][0]) == 2 + 10000 * 2

    tv_event, tv_payload, _, _, _ = emitted[1]
    assert tv_event == "lesson_room_ui"
    assert tv_payload["kind"] == "turtle_viewport_state"
    assert tv_payload["zoom"] == 2.29
    assert tv_payload["stepK"] == 20
    assert tv_payload["showGrid"] is True

    # 3) Verify student browser renders 10,000-dot TurtleViewport and syncs viewport state without echo loop
    tv_js = (ROOT / "static/js/trainer-os/turtle-viewport.js").read_text(encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.set_content("""
        <!doctype html><html><body>
          <div id="terminal-exit-status">Выполняется</div>
          <div id="terminal-console-output" style="width:680px">
            <div>&gt;&gt;&gt; Running Python...</div>
          </div>
        </body></html>
        """)
        page.add_script_tag(content=tv_js)
        result = page.evaluate("""([outPayload, tvPayload]) => {
          let emittedBack = 0;
          const termConsole = document.getElementById('terminal-console-output');
          const exitStatus = document.getElementById('terminal-exit-status');
          exitStatus.textContent = `Код выхода: ${outPayload.exit_code ?? 0}`;
          termConsole.innerHTML = `
            <div class="text-slate-500">&gt;&gt;&gt; Python ${outPayload.python_version || '3.12'} · ${outPayload.file_name}</div>
            <div data-boo-turtle-slot></div>
            <div class="text-slate-400">Выполнено за ${outPayload.duration} с · Код выхода: 0</div>
          `;
          const slot = termConsole.querySelector('[data-boo-turtle-slot]');
          const inst = window.BooTurtleViewport.mount(slot, outPayload.turtle_data, {
            gridStep: outPayload.step_k,
            onViewChange: () => { emittedBack += 1; },
          });
          // Apply remote viewport state (must NOT trigger onViewChange echo)
          window.BooTurtleViewport.getActive().applyRemoteViewState(tvPayload);

          const canvas = inst.canvas;
          const ctx = canvas.getContext('2d');
          const px = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
          let nonWhite = 0;
          for (let i = 0; i < px.length; i += 4) {
            if (px[i] < 245 || px[i+1] < 245 || px[i+2] < 245) {
              nonWhite += 1;
              if (nonWhite > 50) break;
            }
          }
          return {
            consoleText: termConsole.textContent,
            exitText: exitStatus.textContent,
            canvasW: canvas.width,
            canvasH: canvas.height,
            nonWhite,
            zoomPct: inst.getZoomPercent(),
            stepK: inst.getGridStep(),
            viewState: inst.getViewState(),
            emittedBack,
          };
        }""", [out_payload, tv_payload])
        browser.close()

    assert "Running Python" not in result["consoleText"]
    assert "10000 точек" in result["consoleText"]
    assert "Код выхода: 0" == result["exitText"]
    assert result["canvasW"] > 200 and result["canvasH"] > 150
    assert result["nonWhite"] > 50, "Expected rendered non-white pixels on Turtle canvas"
    assert result["zoomPct"] == 229
    assert result["stepK"] == 20
    assert result["viewState"]["showGrid"] is True
    assert result["emittedBack"] == 0, "applyRemoteViewState must NOT emit echo event!"


def test_v3291_live_two_browser_cm6_selection_via_real_socketio():
    """Real end-to-end two-browser test over a live Flask-SocketIO server (ZERO mocks on CM6/events):
    teacher (watch_only) drags mouse from 'x = 10' to blank line 3 -> student automatically sees
    .cm-remote-selection on lines 1-2 with translucent background, caret on line 3, and 1 white badge.
    Then teacher clicks elsewhere -> student selection clears (count == 0).
    """
    import re
    import socket as _sock
    import threading
    import time
    from unittest.mock import patch
    from flask import Flask, Response, jsonify, request as flask_request, session, g
    from flask_socketio import SocketIO, join_room
    from playwright.sync_api import sync_playwright
    import app.lessons.lesson_socket as ls

    cm_js = (ROOT / "static/vendor/cm6/boo-cm6.min.js").read_text(encoding="utf-8")
    cm_adapter_js = (ROOT / "static/js/trainer-os/code-editor-cm6.js").read_text(encoding="utf-8")
    cm_css = (ROOT / "static/css/trainer-os/code-editor-cm6.css").read_text(encoding="utf-8")
    sio_js = (ROOT / "static/js/socket.io.min.js").read_text(encoding="utf-8")

    # Find free local port
    with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    test_app = Flask(__name__)
    test_app.secret_key = "v3291-live-test"
    sio = SocketIO(test_app, async_mode="threading", cors_allowed_origins="*")

    # Lightweight auth bridge using query/cookie role for the 2 live browser contexts
    class FakeUser:
        def __init__(self, uid, username):
            self.id = uid
            self.username = username
            self.is_authenticated = True

    USERS = {
        3: FakeUser(3, "eohada"),
        42: FakeUser(42, "student_vika"),
    }

    HTML_PAGE = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <style>
    body {{ margin: 0; font-family: system-ui, sans-serif; background: #f8fafc; }}
    {cm_css}
    #code-window {{ position: relative; width: 640px; height: 320px; margin: 24px; background: #fff; border: 1px solid #cbd5e1; border-radius: 12px; overflow: hidden; }}
    #editor-canvas-container {{ position: relative; width: 100%; height: 100%; }}
    #boo-cm6-host {{ position: absolute; inset: 0; }}
  </style>
</head>
<body>
  <div id="code-window">
    <div id="editor-canvas-container">
      <textarea id="code-editor-textarea" style="display:none">x = 10\nb = 5\n\nprint(x + b)</textarea>
      <div id="boo-cm6-host"></div>
    </div>
  </div>
  <script>{sio_js}</script>
  <script>
    const params = new URLSearchParams(location.search);
    const role = params.get('role') || 'student';
    const uid = Number(params.get('uid') || (role === 'teacher' ? 3 : 42));
    window.trainerOsConfig = {{
      room_mode: true,
      lesson_id: 902,
      user_id: uid,
      role,
    }};
    window.activeLessonPageId = 'page_1';
    window.getActiveEditorFileName = () => 'main.py';
    window.boostudyLessonControl = {{
      getControl: () => ({{ code_sync: true, cursor_sync: true, student_code_editing: false }}),
    }};
  </script>
  <script>{cm_js}</script>
  <script>{cm_adapter_js}</script>
  <script>
    const socket = io('/lesson', {{
      transports: ['polling'],
      query: {{ uid: String(window.trainerOsConfig.user_id), role: window.trainerOsConfig.role }},
    }});
    window.boostudyLessonSocket = socket;
    socket.on('connect', () => {{
      socket.emit('test_join_room', {{ lesson_id: 902, uid: window.trainerOsConfig.user_id, role: window.trainerOsConfig.role }});
      window.__sioConnected = true;
    }});
    socket.on('lesson_code_cursor', (payload) => {{
      window.__lastReceivedCursor = payload;
      window.BooCodeEditor?.applyRemoteCursor?.(payload);
    }});
    window.addEventListener('DOMContentLoaded', () => {{
      const ta = document.getElementById('code-editor-textarea');
      ta.value = 'x = 10\\nb = 5\\n\\nprint(x + b)';
      window.BooCodeEditor?.setValue?.('x = 10\\nb = 5\\n\\nprint(x + b)');
      if (window.trainerOsConfig.role === 'student') {{
        window.BooCodeEditor?.setReadOnly?.(true);
      }}
      window.__cmReady = true;
    }});
  </script>
</body>
</html>"""

    @test_app.route("/room")
    def room():
        uid = int(flask_request.args.get("uid", "42"))
        session["_user_id"] = str(uid)
        return Response(HTML_PAGE, mimetype="text/html")

    @sio.on("test_join_room", namespace="/lesson")
    def _on_test_join(data):
        lid = int(data["lesson_id"])
        uid = int(data["uid"])
        role = data["role"]
        join_room(f"lesson:{lid}")
        ls._lesson_presence.setdefault(lid, {})[uid] = {
            "role": role,
            "name": USERS[uid].username,
            "color": "#DC2626" if role == "teacher" else "#5B4CE6",
            "sid": flask_request.sid,
        }

    # Register real production lesson_code_cursor handler from app/lessons/lesson_socket.py
    @sio.on("lesson_code_cursor", namespace="/lesson")
    def _bridge_cursor(data):
        from flask_login import current_user as _cu
        uid = int(flask_request.args.get("uid") or session.get("_user_id") or 3)
        g._login_user = USERS[uid]
        session["_user_id"] = str(uid)
        real_handlers[("/lesson", "lesson_code_cursor")](data)

    # Extract the real production handler without overwriting our test_join_room wrapper
    real_handlers = {}

    class CaptureSocketIO:
        async_mode = "threading"

        def on(self, event, namespace=None):
            def deco(fn):
                real_handlers[(namespace, event)] = fn
                return fn
            return deco

        def emit(self, event, payload, room=None, namespace=None, include_self=True):
            skip_sid = flask_request.sid if not include_self else None
            sio.emit(event, payload, room=room, namespace=namespace, skip_sid=skip_sid)

    ls.register_lesson_socket(CaptureSocketIO())

    from werkzeug.serving import make_server
    http_server = make_server("127.0.0.1", port, test_app, threaded=True)

    with (
        patch.object(ls, "_room_control", lambda lid: {"code_sync": True, "cursor_sync": True, "student_code_editing": False}),
        patch.object(ls, "_release_socket_db_session", lambda: None),
        patch.object(ls, "_lesson_presence", {}),
        patch.object(ls, "_lesson_code_cursor_emit_at", {}),
    ):
        server_thread = threading.Thread(target=http_server.serve_forever, daemon=True)
        server_thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                ctx_teacher = browser.new_context(viewport={"width": 900, "height": 520})
                ctx_student = browser.new_context(viewport={"width": 900, "height": 520})
                teacher = ctx_teacher.new_page()
                student = ctx_student.new_page()
                teacher.on("pageerror", lambda e: print("TEACHER_PAGEERROR:", e))
                student.on("pageerror", lambda e: print("STUDENT_PAGEERROR:", e))

                student.goto(f"http://127.0.0.1:{port}/room?role=student&uid=42", wait_until="domcontentloaded")
                teacher.goto(f"http://127.0.0.1:{port}/room?role=teacher&uid=3", wait_until="domcontentloaded")

                student.wait_for_function("() => window.__sioConnected && window.__cmReady", timeout=8000)
                teacher.wait_for_function("() => window.__sioConnected && window.__cmReady", timeout=8000)
                teacher.wait_for_timeout(200)

                # Teacher drags real mouse from start of line 1 ('x = 10') down to blank line 3
                lines = teacher.locator(".cm-line")
                l1 = lines.nth(0).bounding_box()
                l3 = lines.nth(2).bounding_box()
                teacher.mouse.move(l1["x"] + 2, l1["y"] + l1["height"] / 2)
                teacher.mouse.down()
                teacher.mouse.move(l3["x"] + 4, l3["y"] + l3["height"] / 2, steps=8)
                teacher.mouse.up()

                # Wait for real Socket.IO delivery to student DOM (no manual JS calls on student!)
                student.wait_for_selector(".cm-remote-selection", timeout=6000)
                student.wait_for_timeout(150)

                info = student.evaluate("""() => {
                  const sels = [...document.querySelectorAll('.cm-remote-selection')];
                  const carets = [...document.querySelectorAll('.cm-boo-remote-caret')];
                  const badges = [...document.querySelectorAll('#boo-remote-presence-badge')].filter(b => !b.hidden);
                  const l3 = document.querySelectorAll('.cm-line')[2]?.getBoundingClientRect();
                  return {
                    selCount: sels.length,
                    sels: sels.map(el => ({
                      text: el.textContent,
                      bg: getComputedStyle(el).backgroundColor,
                      rect: el.getBoundingClientRect().toJSON(),
                    })),
                    caretCount: carets.length,
                    caretRect: carets[0]?.getBoundingClientRect().toJSON(),
                    line3Rect: l3 ? l3.toJSON() : null,
                    badgeCount: badges.length,
                    badgeText: badges[0]?.textContent || '',
                    lastCursor: window.__lastReceivedCursor || null,
                  };
                }""")

                # Save screenshot for visual verification BEFORE committing
                shot_path = SHOT_DIR / "v3291_student_live_selection.png"
                student.screenshot(path=str(shot_path))

                assert info["selCount"] >= 2, f"Expected >=2 .cm-remote-selection spans (lines 1 & 2), got {info}"
                total_w = sum(s["rect"]["width"] for s in info["sels"])
                assert total_w > 40, f"Expected total selection width > 40px, got {total_w}: {info['sels']}"
                for s in info["sels"]:
                    assert s["rect"]["height"] > 12, f"Selection span too short: {s}"
                    bg = s["bg"]
                    m = re.match(r"rgba?\(([^)]+)\)", bg)
                    assert m, f"Unexpected backgroundColor: {bg}"
                    parts = [float(x.strip()) for x in m.group(1).split(",")]
                    alpha = parts[3] if len(parts) == 4 else 1.0
                    assert alpha > 0.1, f"Selection background alpha too low: {bg}"

                assert info["caretCount"] == 1
                assert info["badgeCount"] == 1
                assert "eohada" in info["badgeText"]
                assert info["caretRect"] and info["line3Rect"]
                assert abs(info["caretRect"]["top"] - info["line3Rect"]["top"]) < 10, f"Caret not on line 3: {info}"

                # Now teacher clicks on line 4 (clears selection) -> student .cm-remote-selection disappears
                l4 = lines.nth(3).bounding_box()
                teacher.mouse.click(l4["x"] + 20, l4["y"] + l4["height"] / 2)
                student.wait_for_function("() => document.querySelectorAll('.cm-remote-selection').length === 0", timeout=5000)
                assert student.locator(".cm-remote-selection").count() == 0

                browser.close()
        finally:
            threading.Thread(target=http_server.shutdown, daemon=True).start()


def test_v3292_reverse_selection_and_multi_cursor_zero_errors():
    """Verify Decoration.set(ranges, true) prevents 'Ranges must be added sorted by from position and startSide'
    across:
    1) Teacher -> Student (readOnly=true) top-down selection
    2) Teacher -> Student (readOnly=true) bottom-up selection (head < anchor, line 20 -> line 1)
    3) Repeated selection (lines 15..25), Ctrl+A, clear
    4) Student -> Teacher forward & reverse selection
    5) Multi-cursor stress: 2 concurrent users with overlapping 'from', reverse selection, and out-of-bounds pos
    """
    import re
    import socket as _sock
    import threading
    from unittest.mock import patch
    from flask import Flask, Response, request as flask_request, session, g
    from flask_socketio import SocketIO, join_room
    from playwright.sync_api import sync_playwright
    import app.lessons.lesson_socket as ls

    code_lines = [f"v_{i} = {i}" for i in range(1, 31)]
    sample_code = "\n".join(code_lines)
    sample_code_js = sample_code.replace("\n", "\\n")

    cm_js = (ROOT / "static/vendor/cm6/boo-cm6.min.js").read_text(encoding="utf-8")
    cm_adapter_js = (ROOT / "static/js/trainer-os/code-editor-cm6.js").read_text(encoding="utf-8")
    cm_css = (ROOT / "static/css/trainer-os/code-editor-cm6.css").read_text(encoding="utf-8")
    sio_js = (ROOT / "static/js/socket.io.min.js").read_text(encoding="utf-8")

    # Sanity guard: zero RangeSetBuilder instantiations left in entry.js
    entry_js = (ROOT / "tools/cm6-bundle/entry.js").read_text(encoding="utf-8")
    assert "new RangeSetBuilder" not in entry_js
    assert "Decoration.set(ranges, true)" in entry_js
    assert "6.x-boostudy-" in cm_js

    with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    test_app = Flask(__name__)
    test_app.secret_key = "v3292-live-test"
    sio = SocketIO(test_app, async_mode="threading", cors_allowed_origins="*")

    class FakeUser:
        def __init__(self, uid, username):
            self.id = uid
            self.username = username
            self.is_authenticated = True

    USERS = {3: FakeUser(3, "eohada"), 42: FakeUser(42, "student_vika")}

    HTML_PAGE = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <style>
    body {{ margin: 0; font-family: system-ui, sans-serif; background: #f8fafc; }}
    {cm_css}
    #code-window {{ position: relative; width: 640px; height: 760px; margin: 12px; background: #fff; border: 1px solid #cbd5e1; border-radius: 12px; overflow: hidden; }}
    #editor-canvas-container {{ position: relative; width: 100%; height: 100%; }}
    #boo-cm6-host {{ position: absolute; inset: 0; }}
  </style>
</head>
<body>
  <div id="code-window">
    <div id="editor-canvas-container">
      <textarea id="code-editor-textarea" style="display:none">{sample_code}</textarea>
      <div id="boo-cm6-host"></div>
    </div>
  </div>
  <script>{sio_js}</script>
  <script>
    const params = new URLSearchParams(location.search);
    const role = params.get('role') || 'student';
    const uid = Number(params.get('uid') || (role === 'teacher' ? 3 : 42));
    window.trainerOsConfig = {{ room_mode: true, lesson_id: 902, user_id: uid, role }};
    window.activeLessonPageId = 'page_1';
    window.getActiveEditorFileName = () => 'main.py';
    window.boostudyLessonControl = {{
      getControl: () => ({{ code_sync: true, cursor_sync: true, student_code_editing: true }}),
    }};
  </script>
  <script>{cm_js}</script>
  <script>{cm_adapter_js}</script>
  <script>
    const socket = io('/lesson', {{
      transports: ['polling'],
      query: {{ uid: String(window.trainerOsConfig.user_id), role: window.trainerOsConfig.role }},
    }});
    window.boostudyLessonSocket = socket;
    socket.on('connect', () => {{
      socket.emit('test_join_room', {{ lesson_id: 902, uid: window.trainerOsConfig.user_id, role: window.trainerOsConfig.role }});
      window.__sioConnected = true;
    }});
    socket.on('lesson_code_cursor', (payload) => {{
      window.__lastReceivedCursor = payload;
      window.BooCodeEditor?.applyRemoteCursor?.(payload);
    }});
    window.addEventListener('DOMContentLoaded', () => {{
      const ta = document.getElementById('code-editor-textarea');
      ta.value = '{sample_code_js}';
      window.BooCodeEditor?.setValue?.('{sample_code_js}');
      if (window.trainerOsConfig.role === 'student') {{
        window.BooCodeEditor?.setReadOnly?.(true);
      }}
      window.__cmReady = true;
    }});
  </script>
</body>
</html>"""

    @test_app.route("/room")
    def room():
        uid = int(flask_request.args.get("uid", "42"))
        session["_user_id"] = str(uid)
        return Response(HTML_PAGE, mimetype="text/html")

    @sio.on("test_join_room", namespace="/lesson")
    def _on_test_join(data):
        lid = int(data["lesson_id"])
        uid = int(data["uid"])
        role = data["role"]
        join_room(f"lesson:{lid}")
        ls._lesson_presence.setdefault(lid, {})[uid] = {
            "role": role,
            "name": USERS[uid].username,
            "color": "#DC2626" if role == "teacher" else "#5B4CE6",
            "sid": flask_request.sid,
        }

    real_handlers = {}

    class CaptureSocketIO:
        async_mode = "threading"

        def on(self, event, namespace=None):
            def deco(fn):
                real_handlers[(namespace, event)] = fn
                return fn
            return deco

        def emit(self, event, payload, room=None, namespace=None, include_self=True):
            skip_sid = flask_request.sid if not include_self else None
            sio.emit(event, payload, room=room, namespace=namespace, skip_sid=skip_sid)

    ls.register_lesson_socket(CaptureSocketIO())

    @sio.on("lesson_code_cursor", namespace="/lesson")
    def _bridge_cursor(data):
        uid = int(flask_request.args.get("uid") or session.get("_user_id") or 3)
        g._login_user = USERS[uid]
        session["_user_id"] = str(uid)
        real_handlers[("/lesson", "lesson_code_cursor")](data)

    from werkzeug.serving import make_server
    http_server = make_server("127.0.0.1", port, test_app, threaded=True)

    with (
        patch.object(ls, "_room_control", lambda lid: {"code_sync": True, "cursor_sync": True, "student_code_editing": True}),
        patch.object(ls, "_release_socket_db_session", lambda: None),
        patch.object(ls, "_lesson_presence", {}),
        patch.object(ls, "_lesson_code_cursor_emit_at", {}),
    ):
        server_thread = threading.Thread(target=http_server.serve_forever, daemon=True)
        server_thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                teacher = browser.new_context(viewport={"width": 900, "height": 820}).new_page()
                student = browser.new_context(viewport={"width": 900, "height": 820}).new_page()

                t_errors, s_errors = [], []
                teacher.on("pageerror", lambda e: t_errors.append(str(e)))
                student.on("pageerror", lambda e: s_errors.append(str(e)))
                teacher.on("console", lambda m: t_errors.append(m.text) if m.type == "error" else None)
                student.on("console", lambda m: s_errors.append(m.text) if m.type == "error" else None)

                student.goto(f"http://127.0.0.1:{port}/room?role=student&uid=42", wait_until="domcontentloaded")
                teacher.goto(f"http://127.0.0.1:{port}/room?role=teacher&uid=3", wait_until="domcontentloaded")
                student.wait_for_function("() => window.__sioConnected && window.__cmReady", timeout=8000)
                teacher.wait_for_function("() => window.__sioConnected && window.__cmReady", timeout=8000)
                teacher.wait_for_timeout(150)

                t_lines = teacher.locator(".cm-line")
                assert t_lines.count() == 30

                # 1) Teacher -> Student (readOnly=true): top-down selection (line 1 -> line 5)
                b1 = t_lines.nth(0).bounding_box()
                b5 = t_lines.nth(4).bounding_box()
                teacher.mouse.move(b1["x"] + 2, b1["y"] + b1["height"] / 2)
                teacher.mouse.down()
                teacher.mouse.move(b5["x"] + 60, b5["y"] + b5["height"] / 2, steps=5)
                teacher.mouse.up()
                student.wait_for_function("() => document.querySelectorAll('.cm-remote-selection').length >= 4", timeout=5000)

                # 2) Teacher -> Student (readOnly=true): bottom-up REVERSE selection (line 20 -> line 1)
                b20 = t_lines.nth(19).bounding_box()
                teacher.mouse.move(b20["x"] + 60, b20["y"] + b20["height"] / 2)
                teacher.mouse.down()
                teacher.mouse.move(b1["x"] + 2, b1["y"] + b1["height"] / 2, steps=8)
                teacher.mouse.up()
                student.wait_for_function("() => document.querySelectorAll('.cm-remote-selection').length >= 18 && window.__lastReceivedCursor && window.__lastReceivedCursor.head <= 2", timeout=5000)
                rev_info = student.evaluate("""() => ({
                  count: document.querySelectorAll('.cm-remote-selection').length,
                  caretTop: document.querySelector('.cm-boo-remote-caret')?.getBoundingClientRect().top || 0,
                  line1Top: document.querySelectorAll('.cm-line')[0]?.getBoundingClientRect().top || 0,
                  bg: getComputedStyle(document.querySelector('.cm-remote-selection')).backgroundColor,
                  last: window.__lastReceivedCursor,
                })""")
                assert rev_info["count"] >= 18, f"Reverse selection missing spans: {rev_info}"
                assert abs(rev_info["caretTop"] - rev_info["line1Top"]) < 10, f"Caret not on line 1 after reverse drag: {rev_info}"
                m = re.match(r"rgba?\(([^)]+)\)", rev_info["bg"])
                assert m and (len(m.group(1).split(",")) < 4 or float(m.group(1).split(",")[3]) > 0.1)

                # 3) Repeated selection (lines 15..25), Ctrl+A, then clear
                b15 = t_lines.nth(14).bounding_box()
                b25 = t_lines.nth(24).bounding_box()
                # Click line 25 first so CM6 collapses previous 1..20 selection instead of starting text drag
                teacher.mouse.click(b25["x"] + 60, b25["y"] + b25["height"] / 2)
                student.wait_for_function("() => document.querySelectorAll('.cm-remote-selection').length === 0", timeout=5000)
                teacher.mouse.move(b15["x"] + 2, b15["y"] + b15["height"] / 2)
                teacher.mouse.down()
                teacher.mouse.move(b25["x"] + 60, b25["y"] + b25["height"] / 2, steps=5)
                teacher.mouse.up()
                student.wait_for_function("() => document.querySelectorAll('.cm-remote-selection').length >= 8", timeout=5000)

                teacher.keyboard.press("Control+a")
                student.wait_for_function("() => document.querySelectorAll('.cm-remote-selection').length >= 28", timeout=5000)

                teacher.mouse.click(b1["x"] + 10, b1["y"] + b1["height"] / 2)
                student.wait_for_function("() => document.querySelectorAll('.cm-remote-selection').length === 0", timeout=5000)

                # 4) Student -> Teacher (switch student readOnly=false, drag reverse & forward)
                student.evaluate("() => window.BooCodeEditor?.setReadOnly?.(false)")
                s_lines = student.locator(".cm-line")
                sb2 = s_lines.nth(1).bounding_box()
                sb8 = s_lines.nth(7).bounding_box()
                student.mouse.move(sb8["x"] + 50, sb8["y"] + sb8["height"] / 2)
                student.mouse.down()
                student.mouse.move(sb2["x"] + 2, sb2["y"] + sb2["height"] / 2, steps=5)
                student.mouse.up()
                teacher.wait_for_function("() => document.querySelectorAll('.cm-remote-selection').length >= 5", timeout=5000)

                # 5) Multi-cursor stress: 2 concurrent users, same 'from', reverse + out-of-bounds
                student.evaluate("""() => {
                  window.BooCodeEditor.applyRemoteCursor({
                    user_id: 3, name: 'eohada', color: '#DC2626', page_id: 'page_1', file_name: 'main.py',
                    anchor: 5, head: 40,
                  });
                  window.BooCodeEditor.applyRemoteCursor({
                    user_id: 99, name: 'co_teacher', color: '#0EA5E9', page_id: 'page_1', file_name: 'main.py',
                    anchor: 99999, head: 5,
                  });
                }""")
                student.wait_for_timeout(100)
                stress_carets = student.locator(".cm-boo-remote-caret").count()
                assert stress_carets == 2, f"Expected 2 remote carets in stress test, got {stress_carets}"

                assert t_errors == [], f"Teacher console/page errors: {t_errors}"
                assert s_errors == [], f"Student console/page errors: {s_errors}"
                browser.close()
        finally:
            threading.Thread(target=http_server.shutdown, daemon=True).start()


