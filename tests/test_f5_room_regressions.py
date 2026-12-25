from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import threading
import time
import pytest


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
    # Must NOT unconditionally call switchRoomWorkMode('code') on DOMContentLoaded!
    assert "switchRoomWorkMode('code');" not in board_src
    assert "const roomVisibilityKey = (trainerOsConfig.room_mode && !trainerOsConfig.homework_mode && this.storageKey)" in wm_src
    assert "open = typeof roomSavedOpen === 'boolean' ? roomSavedOpen : false;" in wm_src
    assert "if (!hasRestoredInitialCameraFromStorage) return;" in (CANVAS_DIR / "modules" / "01-state-and-config.js").read_text("utf-8")


def test_real_rendered_lesson_room_f5_preserves_closed_code_window_and_camera():
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    from werkzeug.serving import make_server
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
            room_html = resp.get_data(as_text=True)

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    pages_data = [
        {"id": f"page_{i}", "title": f"Страница {i}", "background": "dots", "strokes": []}
        for i in range(1, 14)
    ]
    # Place thick indigo strokes right in the default center region of page_12 (so pixels are visible at ~63% zoom!)
    strokes_data = [
        {
            "id": f"f5_real_{k}",
            "page_id": "page_12",
            "type": "stroke",
            "layer": "student",
            "brush": "felt_tip",
            "color": "#3730a3",
            "width": 16,
            "opacity": 1,
            "style": "solid",
            "points": [
                {"x": 450 + k * 35, "y": 240},
                {"x": 490 + k * 35, "y": 380},
                {"x": 540 + k * 35, "y": 500},
            ],
        }
        for k in range(10)
    ]

    def handle_bootstrap(route):
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({
                "lesson_id": 902,
                "version": 100,
                "server_revision": 100,
                "server_now": int(time.time() * 1000),
                "bootstrap": True,
                "document": {
                    "schema_version": 2,
                    "active_page_id": "page_1",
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
                "overlay": {"strokes": strokes_data, "pages": pages_data, "active_page_id": "page_1"},
                "permissions": {
                    "role": "teacher",
                    "can_edit": True,
                    "can_present": True,
                    "can_lock": True,
                    "control": {"windows_sync": True, "windows_mode": "teacher", "canvas_sync": True, "student_editing": True},
                },
            }),
        )

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                executable_path="/usr/bin/chromium",
                args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"],
            )
            page = browser.new_page(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
            page.route(
                f"http://127.0.0.1:{port}/lesson/902/room",
                lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=room_html),
            )
            page.route("**/lesson/902/whiteboard*", handle_bootstrap)
            page.route("**/socket.io/*", lambda r: r.abort())
            page.route("**/livekit*", lambda r: r.abort())
            page.route("**/lesson/902/messages*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"success":true,"messages":[]}'))
            page.route("**/lesson/902/studio/*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"success":true,"files":{"main.py":""},"open_tabs":["main.py"],"active_file":"main.py","revision":1}'))
            page.route("**/api/me/timezone*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"ok":true}'))
            page.route("**/api/achievements/*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"ok":true}'))

            page.goto(f"http://127.0.0.1:{port}/lesson/902/room", wait_until="load")
            page.wait_for_timeout(1200)

            # 1) On a fresh room load, #code-window must NOT auto-open!
            assert page.locator("#code-window").is_visible() is False

            # 2) Open #code-window via dock/API, then close it via the REAL × button in #code-window-header
            page.evaluate("window.openWindow('code-window')")
            page.wait_for_timeout(150)
            assert page.locator("#code-window").is_visible() is True
            page.locator("#boo-code-window-controls .is-close").click()
            page.wait_for_timeout(150)
            assert page.locator("#code-window").is_visible() is False

            # 3) Switch to page_12, zoom via real mouse wheel (~0.62–0.63) and pan via real middle drag
            page.evaluate("window.BooCanvasOverlay.switchPage('page_12', true)")
            page.wait_for_timeout(150)
            page.mouse.move(400, 400)
            for _ in range(5):
                page.mouse.wheel(0, 120)
                page.wait_for_timeout(40)
            page.mouse.down(button="middle")
            page.mouse.move(520, 470, steps=6)
            page.mouse.up(button="middle")
            page.wait_for_timeout(300)

            pre = page.evaluate("""() => ({
              cam: window.BooCanvasOverlay.getCamera(),
              activePage: window.BooCanvasOverlay.getActivePageId(),
              zoomLabel: document.getElementById('boo-tb-zoom-label')?.textContent,
              lsCam: localStorage.getItem('boostudy_lesson_camera_v1_902_' + window.trainerOsConfig.viewer_id),
            })""")
            assert pre["activePage"] == "page_12"
            assert 0.55 <= pre["cam"]["scale"] <= 0.70, f"unexpected pre-F5 zoom: {pre['cam']}"
            assert abs(pre["cam"]["offsetX"]) > 5 and abs(pre["cam"]["offsetY"]) > 5
            assert pre["lsCam"] is not None

            # 4) REAL F5 reload + wait 1500ms for all room timers/bootstrap to settle!
            page.reload(wait_until="load")
            page.wait_for_timeout(1500)

            assert page.locator("#code-window").is_visible() is False

            post = page.evaluate("""() => {
              const canvas = document.querySelector('#whiteboard-canvas-viewport .boo-canvas-overlay canvas');
              let coloredPixels = 0;
              if (canvas) {
                const d = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
                for (let i = 0; i < d.length; i += 4) {
                  if (d[i + 3] > 20 && (d[i] !== 255 || d[i + 1] !== 255 || d[i + 2] !== 255)) coloredPixels++;
                }
              }
              return {
                activePage: window.BooCanvasOverlay.getActivePageId(),
                cam: window.BooCanvasOverlay.getCamera(),
                zoomLabel: document.getElementById('boo-tb-zoom-label')?.textContent,
                coloredPixels,
              };
            }""")
            assert post["activePage"] == "page_12"
            assert abs(post["cam"]["scale"] - pre["cam"]["scale"]) <= 0.02
            assert abs(post["cam"]["offsetX"] - pre["cam"]["offsetX"]) <= 1.5
            assert abs(post["cam"]["offsetY"] - pre["cam"]["offsetY"]) <= 1.5
            assert post["zoomLabel"] == pre["zoomLabel"]
            assert post["coloredPixels"] > 200, f"expected visible strokes on canvas, got {post['coloredPixels']}"
            browser.close()
    finally:
        srv.shutdown()
