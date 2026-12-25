import datetime as dt
from types import SimpleNamespace

import pytest

from app import create_app, db
from app.models import User, TelegramDelivery
from app.sandbox.models import SandboxWorkspace, SandboxWorkspaceFolder
from app.sandbox.workspace_reminders import (
    format_lesson_option,
    is_demo_or_test_lesson,
    process_sandbox_workspace_reminders,
)


def _make_app():
    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    return app


def test_is_demo_or_test_lesson_filters_demo_and_copies():
    real_lesson = SimpleNamespace(
        lesson_id=10,
        topic="Тригонометрия",
        subject="Информатика",
        student=SimpleNamespace(
            name="Алиса",
            is_demo=False,
            is_test=False,
            user=SimpleNamespace(is_demo_user=False, is_test_user=False, role="student", username="alice"),
        ),
    )
    copy_lesson = SimpleNamespace(
        lesson_id=11,
        topic="Урок 1 (Копия)",
        subject="Информатика",
        student=real_lesson.student,
    )
    demo_lesson = SimpleNamespace(
        lesson_id=12,
        topic="Введение",
        subject="Информатика",
        student=SimpleNamespace(
            name="Демо Ученик",
            is_demo=False,
            is_test=False,
            user=SimpleNamespace(is_demo_user=True, is_test_user=False, role="student", username="demo_1"),
        ),
    )
    assert is_demo_or_test_lesson(real_lesson) is False
    assert is_demo_or_test_lesson(copy_lesson) is True
    assert is_demo_or_test_lesson(demo_lesson) is True


def test_format_lesson_option_uses_asia_tomsk_timezone():
    # 09:00 UTC == 16:00 Asia/Tomsk (UTC+7)
    lesson = SimpleNamespace(
        lesson_id=42,
        topic="Задание 27",
        subject="Информатика",
        lesson_date=dt.datetime(2026, 12, 24, 9, 0, tzinfo=dt.timezone.utc),
        student=SimpleNamespace(name="Иван Петров", subject="Информатика", user=None),
    )
    opt = format_lesson_option(lesson, "Asia/Tomsk")
    assert opt["label"] == "Иван Петров · Информатика · 24 дек, 16:00 — Задание 27"
    assert "иван петров" in opt["search_text"]
    assert "информатика" in opt["search_text"]
    assert "задание 27" in opt["search_text"]


def test_workspace_folders_and_reminder_dedupe():
    app = _make_app()
    with app.app_context():
        db.create_all()
        user = User(username="ws_teacher_test", email="ws_teacher@test.local", role="teacher")
        user.set_password("secret")
        db.session.add(user)
        db.session.commit()

        # Empty folder lifecycle
        folder = SandboxWorkspaceFolder(owner_user_id=user.id, name="ЕГЭ 2027", color="emerald")
        db.session.add(folder)
        db.session.commit()
        assert SandboxWorkspaceFolder.query.filter_by(owner_user_id=user.id, name="ЕГЭ 2027").first() is not None

        # Due reminder workspace
        due_iso = "2026-12-23T10:00:00Z"
        ws = SandboxWorkspace(
            owner_user_id=user.id,
            name="Разбор 27",
            document_state={
                "pages": [{"id": "p1", "title": "Стр 1", "objects": []}],
                "workspace_meta": {
                    "folder": "ЕГЭ 2027",
                    "color": "emerald",
                    "is_pinned": True,
                    "is_template": False,
                    "reminder_text": "Повторить префиксные суммы",
                    "reminder_due_at": due_iso,
                },
            },
            document_version=1,
        )
        db.session.add(ws)
        db.session.commit()

        now = dt.datetime(2026, 12, 23, 12, 0, tzinfo=dt.timezone.utc)
        res1 = process_sandbox_workspace_reminders(now_utc=now, limit=10)
        assert res1["enqueued"] == 1
        assert res1["errors"] == 0

        deliveries = TelegramDelivery.query.filter_by(user_id=user.id).all()
        assert len(deliveries) == 1
        assert deliveries[0].dedupe_key == f"sandbox_workspace_reminder:{ws.id}:{due_iso}"
        assert "Разбор 27" in deliveries[0].payload["text"]

        # Repeat run must NOT duplicate
        res2 = process_sandbox_workspace_reminders(now_utc=now, limit=10)
        assert res2["enqueued"] == 0
        assert TelegramDelivery.query.filter_by(user_id=user.id).count() == 1


def test_quiet_hours_uses_tg_fields():
    from app.models import UserProfile
    from app.sandbox.workspace_reminders import _in_quiet_hours

    app = _make_app()
    with app.app_context():
        db.create_all()
        user = User(username="qh_user", email="qh@test.local", role="teacher")
        user.set_password("secret")
        db.session.add(user)
        db.session.flush()
        profile = UserProfile(user_id=user.id, timezone="Asia/Tomsk", tg_quiet_hours_start=None, tg_quiet_hours_end=None)
        db.session.add(profile)
        db.session.commit()

        now = dt.datetime(2026, 12, 23, 17, 45, tzinfo=dt.timezone.utc)  # 00:45 Asia/Tomsk
        assert _in_quiet_hours(user.id, now, "Asia/Tomsk") is False

        profile.tg_quiet_hours_start = 23
        profile.tg_quiet_hours_end = 8
        db.session.commit()
        assert _in_quiet_hours(user.id, now, "Asia/Tomsk") is True


def test_api_lessons_requires_staff_and_returns_json():
    app = _make_app()
    with app.app_context():
        db.create_all()
        teacher = User(username="api_l_teacher", email="apil@test.local", role="teacher")
        teacher.set_password("secret")
        db.session.add(teacher)
        db.session.commit()

        client = app.test_client()
        # Unauthenticated redirects (302) for HTML
        r_anon = client.get("/sandbox/api/lessons")
        assert r_anon.status_code in (302, 401)

        with client.session_transaction() as sess:
            sess["_user_id"] = str(teacher.id)
        r = client.get("/sandbox/api/lessons?q=none&limit=10")
        assert r.status_code == 200
        data = r.get_json()
        assert data["success"] is True
        assert isinstance(data["lessons"], list)


def test_sandbox_canvas_save_load_and_preview_svg():
    from app.sandbox.models import SandboxWorkspace

    app = _make_app()
    with app.app_context():
        db.create_all()
        teacher = User(username="canvas_teacher", email="canvas@test.local", role="teacher")
        teacher.set_password("secret")
        db.session.add(teacher)
        db.session.commit()

        ws = SandboxWorkspace(
            owner_user_id=teacher.id,
            name="Canvas Test",
            document_state={"workspace_meta": {"is_pinned": True, "folder_name": "Алгебра"}},
        )
        db.session.add(ws)
        db.session.commit()
        ws_id = ws.id

        client = app.test_client()
        with client.session_transaction() as sess:
            sess["_user_id"] = str(teacher.id)

        strokes_payload = {
            "version": 2,
            "currentPageId": "page_1",
            "pages": [
                {
                    "id": "page_1",
                    "title": "Страница 1",
                    "background": "dots",
                    "strokes": [
                        {
                            "tool": "pen",
                            "color": "#4f46e5",
                            "width": 3,
                            "points": [{"x": 10, "y": 20}, {"x": 120, "y": 80}],
                        }
                    ],
                },
                {
                    "id": "page_2",
                    "title": "Страница 2",
                    "background": "dots",
                    "strokes": [],
                },
            ],
            "strokes": [],
        }

        r_save = client.post(
            f"/sandbox/api/workspaces/{ws_id}/canvas",
            json={"strokes": strokes_payload},
        )
        assert r_save.status_code == 200
        save_data = r_save.get_json()
        assert save_data["success"] is True
        assert save_data["preview_available"] is True
        assert save_data["document_version"] == 1

        # Verify workspace_meta preserved and preview SVG stored
        db.session.expire_all()
        ws_fresh = SandboxWorkspace.query.get(ws_id)
        assert ws_fresh.document_state["workspace_meta"]["is_pinned"] is True
        assert ws_fresh.document_state["workspace_meta"]["folder_name"] == "Алгебра"
        assert len(ws_fresh.document_state["canvas_overlay"]["pages"]) == 2
        assert ws_fresh.preview_available is True

        # Verify GET /canvas returns saved pages
        r_load = client.get(f"/sandbox/api/workspaces/{ws_id}/canvas")
        assert r_load.status_code == 200
        load_data = r_load.get_json()
        assert load_data["success"] is True
        assert len(load_data["strokes"]["pages"]) == 2
        assert len(load_data["strokes"]["pages"][0]["strokes"]) == 1

        # Verify preview.svg endpoint returns valid SVG
        r_svg = client.get(f"/sandbox/workspaces/{ws_id}/preview.svg")
        assert r_svg.status_code == 200
        assert "image/svg+xml" in r_svg.content_type
        assert b"<svg" in r_svg.data
        assert b"<path" in r_svg.data

        # Empty page 1 clears preview_available
        empty_payload = {
            "version": 2,
            "currentPageId": "page_1",
            "pages": [{"id": "page_1", "title": "Страница 1", "background": "dots", "strokes": []}],
            "strokes": [],
        }
        r_empty = client.post(
            f"/sandbox/api/workspaces/{ws_id}/canvas",
            json={"strokes": empty_payload},
        )
        assert r_empty.status_code == 200
        assert r_empty.get_json()["preview_available"] is False
        assert client.get(f"/sandbox/workspaces/{ws_id}/preview.svg").status_code == 404


def test_sandbox_all_seven_mini_os_fixes(monkeypatch):
    import base64
    from io import BytesIO
    from app.models import Course, TheoryBlock
    from app.sandbox.models import SandboxWorkspace
    from app.sandbox.routes import _count_python_files

    app = _make_app()
    with app.app_context():
        db.create_all()
        teacher = User(username="os7_teacher", email="os7@test.local", role="teacher")
        teacher.set_password("secret")
        course = Course(title="ЕГЭ Информатика", slug="ege-info")
        db.session.add_all([teacher, course])
        db.session.commit()

        tb = TheoryBlock(
            course_id=course.id,
            task_number=1,
            title="Графы и матрицы смежности",
            content="<h2>Основы</h2><p>Граф состоит из вершин и рёбер.</p>",
            position=1,
        )
        ws = SandboxWorkspace(
            owner_user_id=teacher.id,
            name="MiniOS 7 Fixes",
            document_state={
                "version": 1,
                "pages": [{"id": "page-uuid-1", "title": "Страница 1", "order": 0, "objects": []}],
                "active_page_id": "page-uuid-1",
                "presentation": {"page_id": "page-uuid-1", "follow": False, "mode": "edit"},
                "workspace_meta": {},
            },
        )
        db.session.add_all([tb, ws])
        db.session.commit()
        ws_id = ws.id
        tb_id = tb.id

        client = app.test_client()
        with client.session_transaction() as sess:
            sess["_user_id"] = str(teacher.id)

        # 1. GET/PUT /pages/page_1/state (overlay slug page_1 must NOT 404!) + .py count
        r_get = client.get(f"/sandbox/api/workspaces/{ws_id}/pages/page_1/state")
        assert r_get.status_code == 200
        assert r_get.get_json()["version"] == 0

        r_put = client.put(
            f"/sandbox/api/workspaces/{ws_id}/pages/page_1/state",
            json={
                "expected_version": 0,
                "state": {
                    "code": "print(42)",
                    "editor": {
                        "files": {"main.py": "print(42)", "helper.py": "def f(): return 1"},
                        "active_file": "main.py",
                        "open_tabs": ["main.py", "helper.py"],
                    },
                },
            },
        )
        assert r_put.status_code == 200
        assert r_put.get_json()["version"] == 1

        r_get2 = client.get(f"/sandbox/api/workspaces/{ws_id}/pages/page_1/state")
        assert r_get2.status_code == 200
        assert r_get2.get_json()["state"]["editor"]["files"]["helper.py"] == "def f(): return 1"

        db.session.expire_all()
        assert _count_python_files(db.session.get(SandboxWorkspace, ws_id)) == 2

        # 2. run-code accepts page_1 (no 404) & /api/v2/code/trace returns steps
        import app.sandbox.routes as sandbox_routes
        import app.python_sandbox_client as py_client

        monkeypatch.setattr(sandbox_routes, "run_python_sandbox", lambda code, timeout_sec=15: ("42\n", "", None))
        r_run = client.post(
            f"/sandbox/api/workspaces/{ws_id}/run-code",
            json={"code": "print(42)", "page_id": "page_1"},
        )
        assert r_run.status_code == 200
        assert "42" in r_run.get_json()["stdout"]

        monkeypatch.setattr(
            py_client,
            "trace_python_code",
            lambda code, file_name, inputs=None, pause_on_input=True, max_steps=200: {
                "success": True,
                "frames": [{"step": 0, "line": 1, "locals": {"x": {"type": "int", "value": 1}}}],
            },
        )
        r_trace = client.post("/api/v2/code/trace", json={"code": "x = 1\ny = x + 2\nprint(y)", "file_name": "main.py"})
        assert r_trace.status_code == 200
        assert len(r_trace.get_json()["frames"]) >= 1

        r_trace_empty = client.post("/api/v2/code/trace", json={"code": "   "})
        assert r_trace_empty.status_code == 400

        # 3. Assets list, upload & delete (for #files-window)
        tiny_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        r_up = client.post(
            f"/sandbox/api/workspaces/{ws_id}/whiteboard/assets",
            data={"file": (BytesIO(tiny_png), "shot.png")},
            content_type="multipart/form-data",
        )
        assert r_up.status_code == 201
        asset = r_up.get_json()["asset"]
        asset_id = asset["asset_id"]

        r_list = client.get(f"/sandbox/api/workspaces/{ws_id}/assets")
        assert r_list.status_code == 200
        assert any(a["asset_id"] == asset_id for a in r_list.get_json()["assets"])

        # 4. Reference canvas persists URLs and rejects huge base64 data URIs
        huge_data_url = "data:image/png;base64," + ("A" * (80 * 1024))
        r_ref_save = client.post(
            f"/sandbox/api/workspaces/{ws_id}/reference-canvas",
            json={
                "images": [
                    {"id": "img1", "asset_id": asset_id, "src": asset["url"], "x": 10, "y": 20, "width": 200},
                    {"id": "img_bad", "src": huge_data_url, "x": 0, "y": 0, "width": 100},
                ],
                "strokes": [],
                "panX": 5,
                "panY": 10,
                "scale": 1.2,
            },
        )
        assert r_ref_save.status_code == 200
        saved_imgs = r_ref_save.get_json()["reference_canvas"]["images"]
        assert len(saved_imgs) == 1
        assert saved_imgs[0]["src"] == asset["url"]

        r_ref_get = client.get(f"/sandbox/api/workspaces/{ws_id}/reference-canvas")
        assert r_ref_get.status_code == 200
        assert r_ref_get.get_json()["reference_canvas"]["images"][0]["src"] == asset["url"]

        # Delete asset works
        r_del = client.delete(f"/sandbox/api/workspaces/{ws_id}/assets/{asset_id}")
        assert r_del.status_code == 200
        assert client.get(f"/sandbox/api/workspaces/{ws_id}/assets").get_json()["assets"] == []

        # 5. Theory library endpoint
        r_th = client.get("/sandbox/api/theory-library")
        assert r_th.status_code == 200
        assert any(c["id"] == course.id for c in r_th.get_json()["courses"])
        assert any(i["id"] == tb_id for i in r_th.get_json()["items"])

        r_tb = client.get(f"/sandbox/api/theory-library?block_id={tb_id}")
        assert r_tb.status_code == 200
        assert r_tb.get_json()["title"] == "Графы и матрицы смежности"
        assert len(r_tb.get_json()["sections"]) >= 1

        # 6. Raster preview_data_url saved & served via /sandbox/workspaces/<id>/preview
        raster_url = "data:image/png;base64," + base64.b64encode(tiny_png).decode("ascii")
        r_raster = client.post(
            f"/sandbox/api/workspaces/{ws_id}/canvas",
            json={
                "strokes": {
                    "version": 2,
                    "currentPageId": "page_1",
                    "pages": [{"id": "page_1", "title": "Страница 1", "background": "dots", "strokes": [{"type": "image", "src": asset["url"]}]}],
                    "strokes": [],
                },
                "preview_data_url": raster_url,
            },
        )
        assert r_raster.status_code == 200
        assert r_raster.get_json()["preview_available"] is True

        r_prev = client.get(f"/sandbox/workspaces/{ws_id}/preview")
        assert r_prev.status_code == 200
        assert r_prev.mimetype == "image/png"
        assert r_prev.data == tiny_png

        # 7. Template check for sandbox_mode DOM guarantees
        html_src = open("templates/sandbox/trainer.html", encoding="utf-8").read()
        notes_src = open("templates/sandbox/partials/trainer_os/notes_window.html", encoding="utf-8").read()
        theory_src = open("templates/sandbox/partials/trainer_os/theory_window.html", encoding="utf-8").read()
        assert "{% if (room_mode and not homework_mode) or sandbox_mode %}" in html_src
        assert "{% if not sandbox_mode %}\n{% include 'sandbox/partials/trainer_os/notes_window.html' %}" in html_src
        assert 'id="notes-window"' in notes_src
        assert "id=\"sandbox-theory-os\"" in theory_src
        assert "asset_ver('js/boostudy-tracer.js')" in html_src
        assert "asset_ver('js/sandbox-os-workspace.js')" in html_src
        co_partial = open("templates/sandbox/partials/canvas_overlay_scripts.html", encoding="utf-8").read()
        assert "sandbox/partials/canvas_overlay_scripts.html" in html_src
        assert "asset_ver('canvas-overlay/canvas-overlay.js')" in co_partial
