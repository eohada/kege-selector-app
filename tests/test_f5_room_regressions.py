from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import threading
import time
import pytest

pytestmark = pytest.mark.live_infra


REPO_ROOT = Path(__file__).resolve().parent.parent
CANVAS_DIR = REPO_ROOT / "static" / "canvas-overlay"
WIN_MGR_JS = REPO_ROOT / "static" / "js" / "trainer-os" / "02-modes-and-window-manager.js"
BOARD_INIT_JS = REPO_ROOT / "static" / "js" / "trainer-os" / "04-board-and-init.js"
ROUTES_PY = REPO_ROOT / "app" / "lessons" / "routes.py"
SOCKET_PY = REPO_ROOT / "app" / "lessons" / "lesson_socket.py"


def test_f5_js_files_parse_as_classic_browser_scripts():
    files = [
        *sorted((CANVAS_DIR / "modules").glob("*.js")),
        CANVAS_DIR / "canvas-overlay.js",
        WIN_MGR_JS,
        BOARD_INIT_JS,
    ]
    script = (
        "const fs=require('fs'),vm=require('vm');"
        f"for(const f of {repr([str(f) for f in files])}){{new vm.Script(fs.readFileSync(f,'utf8'),{{filename:f}});}}"
        "console.log('OK');"
    )
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_bootstrap_compact_and_skip_whiteboard_snapshot_contracts():
    routes_src = ROUTES_PY.read_text("utf-8")
    socket_src = SOCKET_PY.read_text("utf-8")
    board_src = BOARD_INIT_JS.read_text("utf-8")

    assert "bootstrap_mode = request.args.get('bootstrap') == '1'" in routes_src
    assert "def _compact_overlay_stroke(raw_s):" in routes_src
    assert "'overlay':" in routes_src
    assert "skip_whiteboard_snapshot = isinstance(data, dict) and data.get(\"skip_whiteboard_snapshot\") is True" in socket_src
    assert "if not skip_whiteboard_snapshot:" in socket_src
    assert "skip_whiteboard_snapshot: Boolean(state.httpBootstrapDone)" in board_src
    assert "`${boardApi}?bootstrap=1`" in board_src
    assert "window.BooCanvasOverlay.setCamera(state.panX || 0, state.panY || 0, state.scale || 1);" not in board_src


def test_no_forced_code_window_open_on_room_load():
    board_src = BOARD_INIT_JS.read_text("utf-8")
    wm_src = WIN_MGR_JS.read_text("utf-8")
    socket_src = SOCKET_PY.read_text("utf-8")
    state_src = (CANVAS_DIR / "modules" / "01-state-and-config.js").read_text("utf-8")
    ui_src = (CANVAS_DIR / "modules" / "02-ui-overlay-and-pages.js").read_text("utf-8")
    # Must NOT unconditionally call switchRoomWorkMode('code') on DOMContentLoaded!
    assert "switchRoomWorkMode('code');" not in board_src
    assert "const roomVisibilityKey = (trainerOsConfig.room_mode && !trainerOsConfig.homework_mode && this.storageKey)" in wm_src
    assert "open = typeof roomSavedOpen === 'boolean' ? roomSavedOpen : false;" in wm_src
    assert "if (!hasRestoredInitialCameraFromStorage && !hasUserCameraState) return;" in state_src
    # Teacher camera must be protected both server-side (join_lesson) and client-side (whiteboard_live_camera).
    assert 'if camera_state and role != "teacher":' in socket_src
    assert "trainerOsConfig.is_studio_teacher || trainerOsConfig.room_role === 'teacher'" in board_src
    # Fake % 2000 minimap & hardcoded reset-to-(0,0,1) fitContentToScreen must be gone.
    assert "p.x % 2000" not in ui_src
    assert "vp.style.left = '20px';" not in ui_src
    assert "function fitContentToScreen(options = {})" in ui_src
    # v3.9.4: 3-tier storage + unified URL-based key + QuotaExceededError pruning + central commitCameraState
    assert "boostudy_cam_v2_lesson_" in state_src
    assert "function readCameraState(" in state_src
    assert "function saveCameraState(" in state_src
    assert "function commitCameraState(" in state_src
    assert "sessionStorage.setItem(key, json)" in state_src
    assert "history.replaceState" in state_src
    assert "_pruneLocalStorageForCamera" in state_src
    assert "comfortable: true, minZoom: 0.75" in (CANVAS_DIR / "modules" / "06-lifecycle-and-sync.js").read_text("utf-8")


def _make_lesson_room_html():
    from app import create_app
    from app.models import db, User, Student, Lesson, UserRole

    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["SESSION_COOKIE_SECURE"] = False

    with app.app_context():
        db.create_all()
        teacher = User(username="f5_e2e_teacher", email="f5_e2e_t@example.com", password_hash="x", role="creator", is_active=True)
        db.session.add(teacher)
        db.session.flush()
        db.session.add(UserRole(user_id=teacher.id, role="creator"))
        stu_user = User(username="f5_e2e_student", email="f5_e2e_s@example.com", password_hash="x", role="student", is_active=True)
        db.session.add(stu_user)
        db.session.flush()
        db.session.add(UserRole(user_id=stu_user.id, role="student"))
        student = Student(name="E2E Student", user_id=stu_user.id)
        db.session.add(student)
        db.session.flush()
        lesson = Lesson(
            lesson_id=902,
            student_id=student.student_id,
            lesson_date=datetime.now(timezone.utc).replace(tzinfo=None),
            duration=60,
            status="in_progress",
        )
        db.session.add(lesson)
        db.session.commit()
        teacher_id = teacher.id
        with app.test_client() as tc:
            with tc.session_transaction() as sess:
                sess["_user_id"] = str(teacher_id)
                sess["_fresh"] = True
            resp = tc.get("/lesson/902/room")
            assert resp.status_code == 200
            return app, resp.get_data(as_text=True), teacher_id


def _build_bootstrap_payload(pages_data, strokes_data, active_page_id="page_1"):
    return json.dumps({
        "lesson_id": 902,
        "version": 100,
        "server_revision": 100,
        "server_now": int(time.time() * 1000),
        "bootstrap": True,
        "document": {
            "schema_version": 2,
            "active_page_id": active_page_id,
            "pages": [
                {"id": p["id"], "title": p["title"], "order": idx, "background": "dots", "objects": []}
                for idx, p in enumerate(pages_data)
            ],
            "presentation": {
                "mode": "free",
                "control": {
                    "windows_sync": True,
                    "windows_mode": "teacher",
                    "canvas_sync": True,
                    "student_editing": True,
                    "windows_allowed": [
                        "code-window", "task-window", "terminal-window",
                        "notes-window", "theory-window", "files-window", "tracer-window",
                    ],
                },
            },
            "settings": {"grid": True, "snap": False},
        },
        "overlay": {"strokes": strokes_data, "pages": pages_data, "active_page_id": active_page_id},
        "permissions": {
            "role": "teacher",
            "can_edit": True,
            "can_present": True,
            "can_lock": True,
            "control": {"windows_sync": True, "windows_mode": "teacher", "canvas_sync": True, "student_editing": True},
        },
    })


def _make_socketio_stub_js(pages_data, hostile_cam_seq=5):
    pages_json = json.dumps(pages_data)
    return f"""
(() => {{
  const handlers = new Map();
  window.__socketEmits = [];
  window.__socketHostileCamReceived = 0;
  function emitLocal(event, payload) {{
    const list = handlers.get(event) || [];
    for (const fn of list) {{
      try {{ fn(payload); }} catch (e) {{ console.error('stub socket handler error', event, e); }}
    }}
  }}
  const fakeSocket = {{
    id: 'stub-sid-902',
    connected: false,
    on(event, fn) {{
      if (!handlers.has(event)) handlers.set(event, []);
      handlers.get(event).push(fn);
      return fakeSocket;
    }},
    off(event, fn) {{
      if (!handlers.has(event)) return fakeSocket;
      if (!fn) {{ handlers.delete(event); return fakeSocket; }}
      handlers.set(event, handlers.get(event).filter((f) => f !== fn));
      return fakeSocket;
    }},
    emit(event, payload, cb) {{
      window.__socketEmits.push({{ event, payload: payload || null }});
      if (event === 'whiteboard_join' || event === 'join_lesson') {{
        setTimeout(() => {{
          emitLocal('room_ui_state', {{
            lesson_id: 902,
            revision: 10,
            windows: {{}},
            active_tab: 'board',
          }});
          emitLocal('board_pages', {{
            lesson_id: 902,
            pages: {pages_json},
            active_page_id: 'page_1',
          }});
          emitLocal('board_delta_sync', {{
            lesson_id: 902,
            server_revision: 100,
            base_revision: 100,
            ops: [],
          }});
          // Hostile zero/100% camera replay that MUST NOT hijack teacher camera!
          window.__socketHostileCamReceived += 1;
          emitLocal('whiteboard_live_camera', {{
            lesson_id: 902,
            client_id: 'stale-other-client',
            page_id: 'page_12',
            camera: {{ pan_x: 0, pan_y: 0, scale: 1 }},
            panX: 0,
            panY: 0,
            scale: 1,
            zoom: 1,
            seq: {hostile_cam_seq},
          }});
        }}, 120);
      }}
      if (typeof cb === 'function') cb({{ ok: true }});
      return fakeSocket;
    }},
    disconnect() {{ fakeSocket.connected = false; }},
    connect() {{
      fakeSocket.connected = true;
      setTimeout(() => emitLocal('connect'), 10);
      return fakeSocket;
    }},
  }};
  window.io = function() {{
    setTimeout(() => {{
      fakeSocket.connected = true;
      emitLocal('connect');
    }}, 30);
    return fakeSocket;
  }};
}})();
"""


def _install_common_routes(page, port, room_html, bootstrap_body):
    page.route(
        f"http://127.0.0.1:{port}/lesson/902/room",
        lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=room_html),
    )
    page.route(
        "**/lesson/902/whiteboard*",
        lambda r: r.fulfill(status=200, content_type="application/json", body=bootstrap_body),
    )
    page.route("**/socket.io/*", lambda r: r.abort())
    page.route("**/livekit*", lambda r: r.abort())
    page.route("**/lesson/902/messages*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"success":true,"messages":[]}'))
    page.route("**/lesson/902/studio/*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"success":true,"files":{"main.py":""},"open_tabs":["main.py"],"active_file":"main.py","revision":1}'))
    page.route("**/api/me/timezone*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"ok":true}'))
    page.route("**/api/achievements/*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"ok":true}'))


def _count_colored_pixels_js():
    return """() => {
      const canvas = document.querySelector('#whiteboard-canvas-viewport .boo-canvas-overlay canvas');
      let coloredPixels = 0;
      if (canvas) {
        const d = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
        for (let i = 0; i < d.length; i += 4) {
          if (d[i + 3] > 20 && (d[i] !== 255 || d[i + 1] !== 255 || d[i + 2] !== 255)) coloredPixels++;
        }
      }
      return coloredPixels;
    }"""


def test_real_rendered_lesson_room_f5_preserves_closed_code_window_and_camera():
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    from werkzeug.serving import make_server

    app, room_html, _teacher_id = _make_lesson_room_html()
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    pages_data = [
        {"id": f"page_{i}", "title": f"Страница {i}", "background": "dots", "strokes": []}
        for i in range(1, 15)
    ]
    # Place thick indigo strokes FAR from (0, 0) so default (0, 0, 100%) viewport is provably BLANK!
    strokes_data = [
        {
            "id": f"f5_far_{k}",
            "page_id": "page_12",
            "type": "stroke",
            "layer": "student",
            "brush": "felt_tip",
            "color": "#3730a3",
            "width": 18,
            "opacity": 1,
            "style": "solid",
            "points": [
                {"x": 1850 + k * 60, "y": 1450},
                {"x": 1880 + k * 60, "y": 1750},
                {"x": 1920 + k * 60, "y": 2100},
            ],
        }
        for k in range(12)
    ]
    bootstrap_body = _build_bootstrap_payload(pages_data, strokes_data, active_page_id="page_1")
    socket_stub = _make_socketio_stub_js(pages_data, hostile_cam_seq=5)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                executable_path="/usr/bin/chromium",
                args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"],
            )
            page = browser.new_page(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
            page.add_init_script(socket_stub)
            _install_common_routes(page, port, room_html, bootstrap_body)

            page.goto(f"http://127.0.0.1:{port}/lesson/902/room", wait_until="load")
            page.wait_for_timeout(1200)

            # 1) On a fresh room load, #code-window must NOT auto-open!
            assert page.locator("#code-window").is_visible() is False

            # 2) Open #code-window via API, then close it via the REAL × button
            page.evaluate("window.openWindow('code-window')")
            page.wait_for_timeout(150)
            assert page.locator("#code-window").is_visible() is True
            page.locator("#boo-code-window-controls .is-close").click()
            page.wait_for_timeout(150)
            assert page.locator("#code-window").is_visible() is False

            # 3) Switch to page_12, zoom out with the REAL '-' zoom button (twice -> ~69%)
            page.evaluate("window.BooCanvasOverlay.switchPage('page_12', true)")
            page.wait_for_timeout(150)
            zoom_out_btn = page.locator(".boo-canvas-zoom-island .tb-zoom-btn").first
            zoom_out_btn.click()
            page.wait_for_timeout(80)
            zoom_out_btn.click()
            page.wait_for_timeout(150)

            # 4) Click minimap to jump over the far strokes (MUST NOT reset to 1/0/0!)
            mm_box = page.locator(".boo-canvas-minimap").bounding_box()
            assert mm_box is not None and mm_box["width"] > 20
            page.mouse.click(mm_box["x"] + mm_box["width"] * 0.85, mm_box["y"] + mm_box["height"] * 0.85)
            page.wait_for_timeout(200)
            after_mm = page.evaluate("() => window.BooCanvasOverlay.getCamera()")
            assert after_mm["scale"] < 0.90, f"minimap click unexpectedly reset zoom: {after_mm}"
            assert abs(after_mm["offsetX"]) > 50 and abs(after_mm["offsetY"]) > 50, f"minimap click did not pan to strokes: {after_mm}"

            # 5) Pan with the REAL hand ('pan') tool drag to frame the strokes
            page.evaluate("window.BooCanvasOverlay.setTool && window.BooCanvasOverlay.setTool('pan')")
            page.wait_for_timeout(80)
            page.mouse.move(640, 400)
            page.mouse.down(button="left")
            page.mouse.move(740, 470, steps=6)
            page.mouse.up(button="left")
            page.wait_for_timeout(250)

            # Ensure strokes are clearly visible inside the pre-F5 camera (use fit if hand drag shifted slightly off)
            if page.evaluate(_count_colored_pixels_js()) < 200:
                page.locator(".boo-canvas-zoom-island .tb-zoom-btn").nth(2).click()  # fit button
                page.wait_for_timeout(150)
                zoom_out_btn.click()
                page.wait_for_timeout(150)
                page.mouse.move(640, 400)
                page.mouse.down(button="left")
                page.mouse.move(675, 430, steps=4)
                page.mouse.up(button="left")
                page.wait_for_timeout(250)

            pre = page.evaluate("""() => ({
              cam: window.BooCanvasOverlay.getCamera(),
              activePage: window.BooCanvasOverlay.getActivePageId(),
              zoomLabel: document.getElementById('boo-tb-zoom-label')?.textContent,
              lsCam: localStorage.getItem('boostudy_cam_v2_lesson_902'),
              ssCam: sessionStorage.getItem('boostudy_cam_v2_lesson_902'),
              hsCam: window.history?.state?.booCamera || null,
            })""")
            assert pre["activePage"] == "page_12"
            assert pre["cam"]["scale"] < 0.90, f"expected zoomed-out pre-F5 camera, got {pre['cam']}"
            assert abs(pre["cam"]["offsetX"]) > 20 and abs(pre["cam"]["offsetY"]) > 20, f"expected non-zero pan, got {pre['cam']}"
            assert pre["lsCam"] is not None and pre["ssCam"] is not None and pre["hsCam"] is not None
            saved_json = json.loads(pre["lsCam"])
            assert saved_json["activePageId"] == "page_12"
            assert abs(saved_json["cameras"]["page_12"]["panX"]) > 20
            assert abs(saved_json["cameras"]["page_12"]["panY"]) > 20
            assert saved_json["cameras"]["page_12"]["zoom"] < 0.90

            # 6) REAL F5 reload + Socket.IO replay (with hostile whiteboard_live_camera {0,0,1}) + DOUBLE setAllStrokes + wait 2000ms!
            page.reload(wait_until="load")
            page.wait_for_timeout(1200)
            page.evaluate(
                "([s, p]) => window.BooCanvasOverlay.setAllStrokes(s, p, 'page_1')",
                [strokes_data, pages_data],
            )
            page.wait_for_timeout(800)

            assert page.locator("#code-window").is_visible() is False

            post = page.evaluate(f"""() => ({{
              activePage: window.BooCanvasOverlay.getActivePageId(),
              cam: window.BooCanvasOverlay.getCamera(),
              zoomLabel: document.getElementById('boo-tb-zoom-label')?.textContent,
              hostileCount: window.__socketHostileCamReceived,
              coloredPixels: ({_count_colored_pixels_js()})(),
            }})""")
            assert post["activePage"] == "page_12"
            assert post["zoomLabel"] != "100%", f"zoom label reset to 100%! {post}"
            assert post["zoomLabel"] == pre["zoomLabel"], f"zoom label mismatch: {post['zoomLabel']} vs {pre['zoomLabel']}"
            assert abs(post["cam"]["scale"] - pre["cam"]["scale"]) <= 0.02, f"scale reset: {post['cam']} vs {pre['cam']}"
            assert abs(post["cam"]["offsetX"] - pre["cam"]["offsetX"]) <= 2.0, f"panX reset: {post['cam']} vs {pre['cam']}"
            assert abs(post["cam"]["offsetY"] - pre["cam"]["offsetY"]) <= 2.0, f"panY reset: {post['cam']} vs {pre['cam']}"
            assert post["coloredPixels"] > 200, f"expected visible strokes after F5, got {post['coloredPixels']}"
            browser.close()
    finally:
        srv.shutdown()


def test_quota_exceeded_localstorage_pen_tool_uuid_page_f5():
    """Scenario 1: bloated/QuotaExceededError localStorage + active Pen tool + UUID page id."""
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    from werkzeug.serving import make_server

    app, room_html, _teacher_id = _make_lesson_room_html()
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    uuid_page = "page_de2wodf_my1cb6jx"
    pages_data = [
        {"id": f"page_{i}", "title": f"Страница {i}", "background": "dots", "strokes": []}
        for i in range(1, 12)
    ] + [{"id": uuid_page, "title": "Страница 12", "background": "dots", "strokes": []}]
    # Formulas far from (0, 0) spanning a large region (5000x4000) so fallback fit would have hit 20%!
    strokes_data = [
        {
            "id": f"uuid_far_{k}",
            "page_id": uuid_page,
            "type": "stroke",
            "layer": "student",
            "brush": "felt_tip",
            "color": "#3730a3",
            "width": 18,
            "opacity": 1,
            "style": "solid",
            "points": [
                {"x": 1900 + k * 250, "y": 1500 + (k % 3) * 700},
                {"x": 1960 + k * 250, "y": 1850 + (k % 3) * 700},
                {"x": 2020 + k * 250, "y": 2150 + (k % 3) * 700},
            ],
        }
        for k in range(14)
    ]
    bootstrap_body = _build_bootstrap_payload(pages_data, strokes_data, active_page_id=uuid_page)
    socket_stub = _make_socketio_stub_js(pages_data, hostile_cam_seq=9)
    # Force localStorage.setItem to ALWAYS throw QuotaExceededError (worst-case bloated storage!).
    quota_bomb_js = """
(() => {
  const origSet = Storage.prototype.setItem;
  Storage.prototype.setItem = function(k, v) {
    if (this === window.localStorage) {
      throw new DOMException('Quota exceeded', 'QuotaExceededError');
    }
    return origSet.call(this, k, v);
  };
})();
"""

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                executable_path="/usr/bin/chromium",
                args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"],
            )
            ctx = browser.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
            page = ctx.new_page()
            page.add_init_script(quota_bomb_js)
            page.add_init_script(socket_stub)
            _install_common_routes(page, port, room_html, bootstrap_body)

            page.goto(f"http://127.0.0.1:{port}/lesson/902/room", wait_until="load")
            page.wait_for_timeout(1200)

            # Ensure active tool is Pen (NOT hand/pan)!
            page.evaluate("window.BooCanvasOverlay.setTool && window.BooCanvasOverlay.setTool('pen')")
            page.wait_for_timeout(80)
            assert page.evaluate("() => window.BooCanvasOverlay.getActivePageId()") == uuid_page

            # Zoom with wheel to ~63% and pan with middle mouse button while Pen tool stays active!
            page.mouse.move(640, 400)
            # First jump near the content via minimap click, then move pointer BACK onto canvas
            mm_box = page.locator(".boo-canvas-minimap").bounding_box()
            assert mm_box is not None
            page.mouse.click(mm_box["x"] + mm_box["width"] * 0.55, mm_box["y"] + mm_box["height"] * 0.55)
            page.wait_for_timeout(150)
            page.mouse.move(640, 400)
            page.wait_for_timeout(50)
            # Zoom out to ~0.62 via bounded wheel steps while Pen tool stays active
            cur_s = page.evaluate("() => window.BooCanvasOverlay.getCamera().scale")
            for _ in range(15):
                if cur_s <= 0.68:
                    break
                page.mouse.wheel(0, 120)
                page.wait_for_timeout(40)
                cur_s = page.evaluate("() => window.BooCanvasOverlay.getCamera().scale")
            page.mouse.down(button="middle")
            page.mouse.move(760, 480, steps=6)
            page.mouse.up(button="middle")
            page.wait_for_timeout(300)

            pre = page.evaluate("""() => ({
              cam: window.BooCanvasOverlay.getCamera(),
              activePage: window.BooCanvasOverlay.getActivePageId(),
              zoomLabel: document.getElementById('boo-tb-zoom-label')?.textContent,
              ssCam: sessionStorage.getItem('boostudy_cam_v2_lesson_902'),
              hsCam: window.history?.state?.booCamera || null,
            })""")
            assert pre["activePage"] == uuid_page
            assert 0.50 <= pre["cam"]["scale"] <= 0.72, f"unexpected pre-F5 zoom: {pre['cam']}"
            assert pre["ssCam"] is not None, "sessionStorage fallback did not save camera!"
            assert pre["hsCam"] is not None, "history.state fallback did not save camera!"

            # REAL F5 reload under persistent QuotaExceededError!
            page.reload(wait_until="load")
            page.wait_for_timeout(2000)

            post = page.evaluate(f"""() => ({{
              activePage: window.BooCanvasOverlay.getActivePageId(),
              cam: window.BooCanvasOverlay.getCamera(),
              zoomLabel: document.getElementById('boo-tb-zoom-label')?.textContent,
              coloredPixels: ({_count_colored_pixels_js()})(),
            }})""")
            assert post["activePage"] == uuid_page
            assert post["cam"]["scale"] >= 0.45, f"camera collapsed to 20% after F5! {post}"
            assert abs(post["cam"]["scale"] - pre["cam"]["scale"]) <= 0.02, f"scale mismatch: {post['cam']} vs {pre['cam']}"
            assert abs(post["cam"]["offsetX"] - pre["cam"]["offsetX"]) <= 2.0, f"panX mismatch: {post['cam']} vs {pre['cam']}"
            assert abs(post["cam"]["offsetY"] - pre["cam"]["offsetY"]) <= 2.0, f"panY mismatch: {post['cam']} vs {pre['cam']}"
            assert post["zoomLabel"] == pre["zoomLabel"]
            browser.close()
    finally:
        srv.shutdown()


def test_clean_storage_auto_centers_offscreen_strokes():
    """Scenario 3: clean browser on giant 5000x4000 page must center at comfortable >= 0.75 zoom (NOT 20%)."""
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    from werkzeug.serving import make_server

    app, room_html, _teacher_id = _make_lesson_room_html()
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    pages_data = [
        {"id": f"page_{i}", "title": f"Страница {i}", "background": "dots", "strokes": []}
        for i in range(1, 15)
    ]
    # Giant 5000x4000 page with strokes spread far from (0, 0), latest cluster at ~(5600, 4600).
    strokes_data = [
        {
            "id": f"giant_early_{k}",
            "page_id": "page_12",
            "type": "stroke",
            "layer": "student",
            "brush": "felt_tip",
            "color": "#3730a3",
            "width": 18,
            "opacity": 1,
            "style": "solid",
            "points": [
                {"x": 1000 + k * 200, "y": 1000},
                {"x": 1060 + k * 200, "y": 1350},
            ],
        }
        for k in range(5)
    ] + [
        {
            "id": f"giant_tail_{k}",
            "page_id": "page_12",
            "type": "stroke",
            "layer": "student",
            "brush": "felt_tip",
            "color": "#3730a3",
            "width": 20,
            "opacity": 1,
            "style": "solid",
            "points": [
                {"x": 5400 + k * 55, "y": 4400},
                {"x": 5420 + k * 55, "y": 4650},
                {"x": 5450 + k * 55, "y": 4850},
            ],
        }
        for k in range(10)
    ]
    bootstrap_body = _build_bootstrap_payload(pages_data, strokes_data, active_page_id="page_12")
    socket_stub = _make_socketio_stub_js(pages_data, hostile_cam_seq=3)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                executable_path="/usr/bin/chromium",
                args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"],
            )
            ctx = browser.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
            page = ctx.new_page()
            page.add_init_script(socket_stub)
            _install_common_routes(page, port, room_html, bootstrap_body)

            page.goto(f"http://127.0.0.1:{port}/lesson/902/room", wait_until="load")
            page.wait_for_timeout(1400)

            res = page.evaluate(f"""() => ({{
              activePage: window.BooCanvasOverlay.getActivePageId(),
              cam: window.BooCanvasOverlay.getCamera(),
              coloredPixels: ({_count_colored_pixels_js()})(),
            }})""")
            assert res["activePage"] == "page_12"
            assert 0.75 <= res["cam"]["scale"] <= 1.0, f"expected comfortable >= 0.75 zoom, got {res}"
            assert abs(res["cam"]["offsetX"]) > 200 and abs(res["cam"]["offsetY"]) > 200, f"did not auto-center: {res}"
            assert res["coloredPixels"] > 200, f"blank viewport on clean storage: {res}"
            browser.close()
    finally:
        srv.shutdown()
