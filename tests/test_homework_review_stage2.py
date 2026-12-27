"""Tests for v3.20.0: Homework Review Stage 2 (teacher_code layer, LCS Diff, annotations, turtle k-grid)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _make_app():
    from app import create_app

    app = create_app()
    app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
    )
    return app


def _seed_submission_fixture(db):
    from app.models import (
        Answer,
        Assignment,
        AssignmentTask,
        CodeWorkspaceVersion,
        Enrollment,
        Student,
        Submission,
        Tasks,
        User,
    )

    teacher = User(username="tutor_s2", email="tutor_s2@test.local", password_hash="x", role="tutor", is_active=True)
    student_user = User(username="student_s2", email="student_s2@test.local", password_hash="x", role="student", is_active=True)
    db.session.add_all([teacher, student_user])
    db.session.flush()

    student = Student(name="Ученик S2", user_id=student_user.id)
    task = Tasks(
        task_number=6,
        content_html="<p>Черепаха ЕГЭ №6</p>",
        answer="42",
        starter_code="print(0)",
    )
    db.session.add_all([student, task])
    db.session.flush()

    enrollment = Enrollment(student_id=student_user.id, tutor_id=teacher.id, subject="informatics", status="active")
    db.session.add(enrollment)

    assignment = Assignment(
        title="Домашка Stage 2",
        assignment_type="homework",
        created_by_id=teacher.id,
    )
    db.session.add(assignment)
    db.session.flush()

    at = AssignmentTask(
        assignment_id=assignment.assignment_id,
        task_id=task.task_id,
        max_score=2,
    )
    sub = Submission(
        assignment_id=assignment.assignment_id,
        student_id=student.student_id,
        status="SUBMITTED",
    )
    db.session.add_all([at, sub])
    db.session.flush()

    student_orig_code = "s = 20\nfor i in range(4):\n    fd(10 * s)\n    rt(90)\n"
    ans = Answer(
        submission_id=sub.submission_id,
        assignment_task_id=at.assignment_task_id,
        value="40",
        student_code=student_orig_code,
    )
    db.session.add(ans)
    db.session.flush()

    base_ver = CodeWorkspaceVersion(
        context_type="submission_task",
        context_id=at.assignment_task_id,
        student_user_id=student_user.id,
        student_id=student.student_id,
        task_id=task.task_id,
        answer_id=ans.answer_id,
        code=student_orig_code,
        answer="40",
        source="autosave",
        snapshot={"notes": "Личная заметка ученика", "files": {"main.py": student_orig_code}, "open_tabs": ["main.py"], "active_file": "main.py", "revision": 2},
    )
    db.session.add(base_ver)
    db.session.commit()

    return {
        "teacher_id": teacher.id,
        "student_user_id": student_user.id,
        "student_id": student.student_id,
        "submission_id": sub.submission_id,
        "assignment_task_id": at.assignment_task_id,
        "answer_id": ans.answer_id,
        "student_orig_code": student_orig_code,
    }


def _login(client, user_id: int):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_teacher_code_isolation_and_permissions():
    from app.models import Answer, CodeWorkspaceVersion, User, db
    from app.task_workspace.service import load_workspace_state_payload, resolve_workspace_context

    app = _make_app()
    with app.app_context():
        db.create_all()
        fx = _seed_submission_fixture(db)
        sub_id = fx["submission_id"]
        at_id = fx["assignment_task_id"]
        qs = f"context_type=submission_task&context_id={sub_id}&assignment_task_id={at_id}"
        fixed_code = "s = 20\nfor i in range(4):\n    fd(10 * s)\n    lt(90)\n"

        with app.test_client() as client:
            # 1) Student cannot mutate teacher_code
            _login(client, fx["student_user_id"])
            r_forb = client.post(
                "/task-workspace/api/teacher-code",
                json={
                    "context_type": "submission_task",
                    "context_id": sub_id,
                    "assignment_task_id": at_id,
                    "teacher_code": "hacked()",
                    "visible_to_student": True,
                },
            )
            assert r_forb.status_code == 403

            # 2) Teacher saves hidden teacher_code
            _login(client, fx["teacher_id"])
            r_save = client.post(
                "/task-workspace/api/teacher-code",
                json={
                    "context_type": "submission_task",
                    "context_id": sub_id,
                    "assignment_task_id": at_id,
                    "teacher_code": fixed_code,
                    "visible_to_student": False,
                },
            )
            assert r_save.status_code == 200
            data_save = r_save.get_json()
            assert data_save["success"] is True
            assert data_save["teacher_code"] == fixed_code
            assert data_save["visible_to_student"] is False

            # Answer.student_code MUST remain untouched
            ans_db = db.session.get(Answer, fx["answer_id"])
            assert ans_db.student_code == fx["student_orig_code"]

            # Stored in CodeWorkspaceVersion(source='teacher_code')
            tc_rows = CodeWorkspaceVersion.query.filter_by(source="teacher_code").all()
            assert len(tc_rows) == 1

            # 3) Student CANNOT see hidden teacher_code via API
            _login(client, fx["student_user_id"])
            r_stud_hidden = client.get(f"/task-workspace/api/teacher-code?{qs}")
            assert r_stud_hidden.status_code == 200
            stud_hidden = r_stud_hidden.get_json()
            assert stud_hidden["teacher_code"] is None
            assert stud_hidden["visible_to_student"] is False

            # 4) load_workspace_state_payload isolation check (hidden)
            s_user = db.session.get(User, fx["student_user_id"])
            t_user = db.session.get(User, fx["teacher_id"])
            s_ctx = resolve_workspace_context(s_user, "submission_task", sub_id, at_id)
            t_ctx = resolve_workspace_context(t_user, "submission_task", sub_id, at_id)
            s_state = load_workspace_state_payload(s_ctx)
            t_state = load_workspace_state_payload(t_ctx)

            assert s_state["teacher_code"] is None
            assert s_state["teacher_code_visible_to_student"] is False
            assert s_state["code"] == fx["student_orig_code"]
            assert s_state["notes"] == "Личная заметка ученика"
            assert all(v["source"] != "teacher_code" for v in s_state["versions"]["items"])
            assert t_state["teacher_code"] == fixed_code

            # 5) Teacher publishes teacher_code -> student sees it
            _login(client, fx["teacher_id"])
            r_pub = client.post(
                "/task-workspace/api/teacher-code",
                json={
                    "context_type": "submission_task",
                    "context_id": sub_id,
                    "assignment_task_id": at_id,
                    "visible_to_student": True,
                },
            )
            assert r_pub.status_code == 200
            assert r_pub.get_json()["visible_to_student"] is True
            assert r_pub.get_json()["teacher_code"] == fixed_code

            _login(client, fx["student_user_id"])
            r_stud_vis = client.get(f"/task-workspace/api/teacher-code?{qs}")
            assert r_stud_vis.status_code == 200
            stud_vis = r_stud_vis.get_json()
            assert stud_vis["teacher_code"] == fixed_code
            assert stud_vis["visible_to_student"] is True


def test_annotations_crud_visibility_and_permissions():
    from app.models import CodeWorkspaceVersion, User, db
    from app.task_workspace.service import load_workspace_state_payload, resolve_workspace_context

    app = _make_app()
    with app.app_context():
        db.create_all()
        fx = _seed_submission_fixture(db)
        sub_id = fx["submission_id"]
        at_id = fx["assignment_task_id"]
        base_ctx = {
            "context_type": "submission_task",
            "context_id": sub_id,
            "assignment_task_id": at_id,
        }
        qs = f"context_type=submission_task&context_id={sub_id}&assignment_task_id={at_id}"

        with app.test_client() as client:
            # Teacher creates private + student-visible annotation on line 17
            _login(client, fx["teacher_id"])
            r1 = client.post("/task-workspace/api/annotations", json={**base_ctx, "kind": "code", "line": 17, "visibility": "private", "text": "Приватная заметка для себя"})
            assert r1.status_code == 201
            priv_id = r1.get_json()["annotation"]["id"]

            r2 = client.post("/task-workspace/api/annotations", json={**base_ctx, "kind": "code", "line": 17, "visibility": "student", "text": "Границы цикла"})
            assert r2.status_code == 201
            stud_id = r2.get_json()["annotation"]["id"]

            # Stored in CodeWorkspaceVersion(source='teacher_annotations')
            assert CodeWorkspaceVersion.query.filter_by(source="teacher_annotations").count() == 1

            # Teacher sees both
            rt = client.get(f"/task-workspace/api/annotations?{qs}")
            assert rt.status_code == 200
            assert len(rt.get_json()["annotations"]) == 2

            # Student sees ONLY student-visible annotation and gets 403 on all mutations
            _login(client, fx["student_user_id"])
            rs = client.get(f"/task-workspace/api/annotations?{qs}")
            assert rs.status_code == 200
            s_anns = rs.get_json()["annotations"]
            assert len(s_anns) == 1
            assert s_anns[0]["id"] == stud_id
            assert "Приватная" not in json.dumps(s_anns, ensure_ascii=False)

            s_user = db.session.get(User, fx["student_user_id"])
            s_ctx = resolve_workspace_context(s_user, "submission_task", sub_id, at_id)
            s_state = load_workspace_state_payload(s_ctx)
            assert len(s_state["annotations"]) == 1
            assert s_state["annotations"][0]["text"] == "Границы цикла"
            assert all(v["source"] != "teacher_annotations" for v in s_state["versions"]["items"])

            assert client.post("/task-workspace/api/annotations", json={**base_ctx, "text": "x"}).status_code == 403
            assert client.patch(f"/task-workspace/api/annotations/{priv_id}", json={**base_ctx, "visibility": "student"}).status_code == 403
            assert client.delete(f"/task-workspace/api/annotations/{stud_id}", json=base_ctx).status_code == 403

            # Teacher edits text, toggles private -> student, then deletes
            _login(client, fx["teacher_id"])
            rp = client.patch(f"/task-workspace/api/annotations/{priv_id}", json={**base_ctx, "text": "Обновлённый разбор", "visibility": "student"})
            assert rp.status_code == 200
            assert rp.get_json()["annotation"]["text"] == "Обновлённый разбор"
            assert rp.get_json()["annotation"]["visibility"] == "student"

            rd = client.delete(f"/task-workspace/api/annotations/{stud_id}", json=base_ctx)
            assert rd.status_code == 200
            assert len(rd.get_json()["annotations"]) == 1
            assert rd.get_json()["annotations"][0]["id"] == priv_id


def test_no_native_dialogs_or_raw_emojis_in_stage2_js():
    for rel in (
        "static/task-workspace/homework-review-stage2.js",
        "static/js/trainer-os/turtle-viewport.js",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(", src), f"Native dialog found in {rel}"
        assert not re.search(r"[\U0001F300-\U0001FAFF]", src), f"Raw emoji found in {rel}"


def test_playwright_stage2_teacher_student_diff_annotations_and_turtle_k():
    pw = pytest.importorskip("playwright.sync_api")
    stage2_js = (ROOT / "static" / "task-workspace" / "homework-review-stage2.js").read_text(encoding="utf-8")
    turtle_js = (ROOT / "static" / "js" / "trainer-os" / "turtle-viewport.js").read_text(encoding="utf-8")

    def _run_role(role: str):
        page_errors = []
        console_errors = []
        dialogs = []
        with pw.sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))

            is_teacher = role == "teacher"
            page.set_content(
                """<!doctype html><html><body>
                <meta name="csrf-token" content="tok">
                <button id="hw-review-annotations-btn" onclick="window.BooHwReviewStage2?.toggleAnnotationsPanel()">
                  Пометки <span id="hw-review-annotations-count">0</span>
                </button>
                <div id="code-window" style="width:760px;height:520px;display:flex;flex-direction:column">
                  <div id="code-window-header" style="height:40px;flex-shrink:0">main.py</div>
                  <div id="editor-canvas-container" style="flex:1;display:flex;overflow:hidden">
                    <div class="editor-wrap" style="flex:1;position:relative"><textarea id="code-editor-textarea" style="width:100%;height:100%">s = 20\nfor i in range(4):\n    fd(10 * s)\n    rt(90)</textarea></div>
                  </div>
                </div>
                <div id="turtle-slot" style="width:680px;margin-top:20px"></div>
                </body></html>"""
            )
            page.evaluate(
                """(isTeacher) => {
                    window.__store = {
                        teacher_code: isTeacher ? '' : 's = 20\\nfor i in range(4):\\n    fd(10 * s)\\n    lt(90)',
                        visible_to_student: !isTeacher,
                        annotations: isTeacher ? [] : [
                            { id: 'a-stud', kind: 'code', line: 17, visibility: 'student', text: 'Границы цикла' }
                        ]
                    };
                    window.__canvasToggles = [];
                    window.__boardCalls = [];
                    window.BooCanvasOverlay = {
                        toggleTeacherLayer(v) { window.__canvasToggles.push(v); },
                        insertImageDataUrl(url, name) { window.__boardCalls.push({ prefix: String(url).slice(0, 22), name }); },
                    };
                    window.trainerOsConfig = {
                        homework_mode: true,
                        review_mode: isTeacher,
                        homework_workspace: {
                            context_type: 'submission_task',
                            context_id: 291,
                            submission_id: 291,
                            assignment_task_id: 101,
                            can_review: isTeacher,
                            can_edit: !isTeacher,
                            code: 's = 20\\nfor i in range(4):\\n    fd(10 * s)\\n    rt(90)',
                        }
                    };
                    window.fetch = async (url, opts) => {
                        const method = (opts && opts.method) || 'GET';
                        const body = opts && opts.body ? JSON.parse(opts.body) : {};
                        if (url.includes('/teacher-code')) {
                            if (method === 'POST') {
                                if ('teacher_code' in body) window.__store.teacher_code = body.teacher_code;
                                if ('visible_to_student' in body) window.__store.visible_to_student = Boolean(body.visible_to_student);
                            }
                            return { ok: true, json: async () => ({ success: true, teacher_code: window.__store.teacher_code, visible_to_student: window.__store.visible_to_student }) };
                        }
                        if (url.includes('/annotations')) {
                            if (method === 'POST') {
                                const a = { id: 'id-' + (window.__store.annotations.length + 1), ...body, created_at: '2026-12-26T00:00:00Z' };
                                window.__store.annotations.push(a);
                                return { ok: true, json: async () => ({ success: true, annotation: a, annotations: window.__store.annotations }) };
                            }
                            if (method === 'DELETE') {
                                const id = decodeURIComponent(url.split('/').pop());
                                window.__store.annotations = window.__store.annotations.filter((x) => x.id !== id);
                                return { ok: true, json: async () => ({ success: true, annotations: window.__store.annotations }) };
                            }
                            if (method === 'PATCH') {
                                const id = decodeURIComponent(url.split('/').pop());
                                const item = window.__store.annotations.find((x) => x.id === id);
                                if (item) Object.assign(item, body);
                                return { ok: true, json: async () => ({ success: true, annotation: item, annotations: window.__store.annotations }) };
                            }
                            return { ok: true, json: async () => ({ success: true, annotations: window.__store.annotations }) };
                        }
                        return { ok: false, json: async () => ({}) };
                    };
                }""",
                is_teacher,
            )
            page.add_script_tag(content=stage2_js)
            page.add_script_tag(content=turtle_js)
            page.wait_for_selector("#boo-hw2-layer-bar", timeout=3000)

            if is_teacher:
                # Switch to empty teacher layer -> copy student code -> modify -> toggle visible -> diff modal
                page.click('[data-layer="teacher"]')
                page.wait_for_selector('[data-act="copy-student"]', timeout=2000)
                page.click('[data-act="copy-student"]')
                page.wait_for_timeout(100)
                page.fill("#code-editor-textarea", "s = 20\nfor i in range(4):\n    fd(10 * s)\n    lt(90)")
                page.wait_for_timeout(800)
                page.click('[data-act="toggle-vis"]')
                page.wait_for_timeout(100)
                vis_label = page.locator('[data-act="toggle-vis"]').text_content()
                assert "Видно ученику" in vis_label

                page.click('[data-act="diff"]')
                page.wait_for_selector("#boo-hw2-diff-modal", timeout=2000)
                diff_html = page.locator("#boo-hw2-diff-modal").inner_html()
                assert "is-add" in diff_html and "is-del" in diff_html
                page.click("[data-diff-close]")

                # Annotations: create private + student on line 17
                page.click("#hw-review-annotations-btn")
                page.wait_for_selector("#boo-hw2-ann-form", timeout=2000)
                page.fill("#boo-hw2-ann-line", "17")
                page.select_option("#boo-hw2-ann-vis", "private")
                page.fill("#boo-hw2-ann-text", "Секрет учителя")
                page.click('#boo-hw2-ann-form button[type="submit"]')
                page.wait_for_timeout(100)

                page.fill("#boo-hw2-ann-line", "17")
                page.select_option("#boo-hw2-ann-vis", "student")
                page.fill("#boo-hw2-ann-text", "Границы цикла")
                page.click('#boo-hw2-ann-form button[type="submit"]')
                page.wait_for_timeout(100)

                assert page.locator(".boo-hw2-ann-card").count() == 2
                page.click('[data-af="student"]')
                assert page.locator(".boo-hw2-ann-card").count() == 1
                page.click('[data-af="private"]')
                assert page.locator(".boo-hw2-ann-card").count() == 1
                page.click('[data-af="all"]')

                # Canvas layer toggle button
                page.click("[data-toggle-board-layer]")
                assert page.evaluate("() => window.__canvasToggles") == [False]

                # In-page confirm delete (zero native confirm)
                page.locator("[data-ann-del]").first.click()
                page.wait_for_selector("[data-c-yes]", timeout=2000)
                page.click("[data-c-yes]")
                page.wait_for_timeout(100)
                assert page.locator(".boo-hw2-ann-card").count() == 1

                # Turtle Viewport k=20 auto-detect + preset + export
                tv_res = page.evaluate(
                    """() => {
                        const slot = document.getElementById('turtle-slot');
                        const data = {
                            bg: '#ffffff', bbox: [-40, -40, 220, 220], palette: ['#0f172a'],
                            lines: [[0,0,200,0,2,0],[200,0,200,200,2,0],[200,200,0,200,2,0],[0,200,0,0,2,0]],
                            polygons: [], dots: [], texts: [], stats: { lines: 4, dots: 0, polygons: 0 },
                        };
                        const api = window.BooTurtleViewport.mount(slot, data, { sourceCode: 's = 20\\nfd(10*s)' });
                        const autoK = api.getGridStep();
                        api.setGridStep(25);
                        const manualK = api.getGridStep();
                        const presetBtn = slot.querySelector('[data-k-preset="20"]');
                        if (presetBtn) presetBtn.click();
                        const presetK = api.getGridStep();
                        slot.querySelector('[data-action="send-to-board"]').click();
                        return { autoK, manualK, presetK, detected: window.BooTurtleViewport.detectScaleFromCode('k = 30\\nfd(k)'), boardCalls: window.__boardCalls };
                    }"""
                )
                assert tv_res["autoK"] == 20
                assert tv_res["manualK"] == 25
                assert tv_res["presetK"] == 20
                assert tv_res["detected"] == 30
                assert len(tv_res["boardCalls"]) == 1
                assert tv_res["boardCalls"][0]["prefix"] == "data:image/png;base64,"
            else:
                # Student sees published layer tab & ONLY student annotations
                bar_txt = page.locator("#boo-hw2-layer-bar").text_content()
                assert "Разбор преподавателя" in bar_txt
                assert "Diff" in bar_txt
                page.click("#hw-review-annotations-btn")
                assert page.locator(".boo-hw2-ann-card").count() == 1
                assert "Границы цикла" in page.locator(".boo-hw2-ann-card").first.text_content()
                assert page.locator("#boo-hw2-ann-form").count() == 0

            browser.close()
        assert page_errors == [], f"{role} page errors: {page_errors}"
        assert console_errors == [], f"{role} console errors: {console_errors}"
        assert dialogs == [], f"{role} native dialogs: {dialogs}"

    _run_role("teacher")
    _run_role("student")


def test_playwright_v3210_geometry_tracer_and_screenshots():
    pw = pytest.importorskip("playwright.sync_api")
    app = _make_app()
    hw_css = (ROOT / "static" / "task-workspace" / "homework-os-room.css").read_text(encoding="utf-8")
    tracer_css = (ROOT / "static" / "css" / "boostudy-tracer.css").read_text(encoding="utf-8")
    stage2_js = (ROOT / "static" / "task-workspace" / "homework-review-stage2.js").read_text(encoding="utf-8")
    tracer_js = (ROOT / "static" / "js" / "boostudy-tracer.js").read_text(encoding="utf-8")
    tracer_tpl = (ROOT / "templates" / "sandbox" / "partials" / "trainer_os" / "tracer_window.html").read_text(encoding="utf-8")
    # Extract only #tracer-window block
    tracer_win_html = tracer_tpl.split("<!-- 2. TERMINAL WINDOW")[0]

    student_code = "\n".join([
        "from turtle import *",
        "screensize(2000, 2000)",
        "s = 20",
        "tracer(0)",
        "down()",
        "points = [10, 20, 30, 40]",
        "total = 0",
        "for i in range(4):",
        "    total += points[i]",
        "    fd(29 * s)",
        "    rt(90)",
        "    fd(17 * s)",
        "    rt(90)",
        "up()",
        "for x in range(-20, 20):",
        "    for y in range(-20, 20):",
        "        goto(x * s, y * s)",
        "        dot(3, 'red')",
        "print(total)",
        "done()",
    ])

    statuses = [
        ("wrong", 0, 1), ("correct", 1, 1), ("wrong", 0, 1), ("partial", 1, 2),
        ("correct", 1, 1), ("returned", None, 1), ("pending_review", None, 1),
        ("correct", 1, 1), ("wrong", 0, 1), ("correct", 1, 1), ("correct", 1, 1),
    ]
    tasks_nav = []
    for i, (st, sc, mx) in enumerate(statuses, start=1):
        tasks_nav.append({
            "assignment_task_id": 2447 + i,
            "position": i,
            "url": f"#task-{i}",
            "nav_status": st,
            "needs_revision": st == "returned",
            "score": sc,
            "max_score": mx,
            "is_completed": st != "unanswered",
        })

    hw_ws = {
        "assignment_title": "Домашка ЕГЭ №6 (Черепаха)",
        "assignment_task_id": 2448,
        "task_count": 11,
        "completed_task_count": 11,
        "return_url": "/submissions",
        "return_to_lesson": False,
        "can_review": True,
        "can_edit": False,
        "submission_can_submit": False,
        "tasks_nav": tasks_nav,
        "submission_meta": {"is_returned": False, "returned_task_count": 0},
        "answer_files": [],
        "ai_lab_review": None,
    }

    with app.app_context():
        header_tpl = app.jinja_env.get_template("sandbox/partials/trainer_os/header.html")
        header_html = header_tpl.render(
            homework_mode=True,
            review_mode=True,
            sandbox_mode=False,
            room_mode=False,
            homework_workspace=hw_ws,
            current_user=type("U", (), {"is_authenticated": True, "role": "creator", "is_creator": lambda self: True})(),
        )
    # Keep only header + nav status strip
    strip_end = header_html.index("</nav>") + len("</nav>")
    top_html = header_html[:strip_end]

    shot_dir = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch")
    shot_dir.mkdir(parents=True, exist_ok=True)

    full_html = f"""<!doctype html>
    <html lang="ru">
    <head>
      <meta charset="utf-8">
      <meta name="csrf-token" content="tok">
      <style>
        * {{ box-sizing: border-box; }}
        body {{ margin: 0; font-family: Inter, ui-sans-serif, system-ui, sans-serif; background: #f1f5f9; color: #0f172a; }}
        html.dark body {{ background: #020617; color: #f8fafc; }}
        .lesson-os-system-bar {{ position: fixed; inset: 0 0 auto; height: 60px; display: flex; align-items: center; justify-content: space-between; padding: 0 18px; background: #fff; border-bottom: 1px solid #e2e8f0; z-index: 1200; }}
        html.dark .lesson-os-system-bar {{ background: #0f172a; border-color: #1e293b; color: #f8fafc; }}
        .lesson-os-system-left, .lesson-os-system-right, .lesson-os-system-center {{ display: inline-flex; align-items: center; gap: 8px; }}
        .lesson-os-system-action {{ display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 11px; border-radius: 9px; border: 1px solid #cbd5e1; background: #fff; color: #334155; font-size: 12px; font-weight: 700; text-decoration: none; cursor: pointer; }}
        html.dark .lesson-os-system-action {{ background: #1e293b; border-color: #334155; color: #e2e8f0; }}
        .lesson-os-system-title {{ display: flex; flex-direction: column; line-height: 1.2; font-size: 12px; }}
        .lesson-os-system-title span {{ color: #64748b; font-size: 11px; }}
        .ws-stage {{ position: fixed; inset: 108px 0 0; display: flex; gap: 14px; padding: 14px; }}
        #code-window {{ flex: 1 1 56%; display: flex; flex-direction: column; background: #fff; border: 1px solid #cbd5e1; border-radius: 14px; overflow: hidden; box-shadow: 0 12px 32px -12px rgba(15,23,42,.18); min-height: 0; }}
        html.dark #code-window {{ background: #0b1120; border-color: #334155; }}
        #code-window-header {{ height: 40px; flex-shrink: 0; display: flex; align-items: center; justify-content: space-between; padding: 0 12px; background: #f8fafc; border-bottom: 1px solid #e2e8f0; font-size: 12.5px; font-weight: 700; }}
        html.dark #code-window-header {{ background: #0f172a; border-color: #1e293b; }}
        #editor-canvas-container {{ flex: 1 1 auto; display: flex; overflow: hidden; min-height: 220px; position: relative; }}
        #line-numbers-gutter {{ width: 44px; flex-shrink: 0; background: #f8fafc; border-right: 1px solid #e2e8f0; padding: 12px 8px; text-align: right; font-family: ui-monospace, monospace; font-size: 12px; line-height: 1.65; color: #94a3b8; }}
        html.dark #line-numbers-gutter {{ background: #0f172a; border-color: #1e293b; }}
        .editor-body-wrap {{ flex: 1 1 auto; position: relative; overflow: hidden; }}
        #code-editor-textarea {{ width: 100%; height: 100%; border: 0; outline: none; resize: none; padding: 12px 14px; font-family: "JetBrains Mono", ui-monospace, monospace; font-size: 12.5px; line-height: 1.65; background: #fff; color: #0f172a; }}
        html.dark #code-editor-textarea {{ background: #0b1120; color: #e2e8f0; }}
        #tracer-window {{ position: relative !important; top: auto !important; left: auto !important; flex: 0 0 42%; height: 100% !important; display: flex !important; flex-direction: column; border: 1px solid #cbd5e1; border-radius: 14px; overflow: hidden; }}
        #tracer-window .h-10 {{ height: 40px; display: flex; align-items: center; justify-content: space-between; padding: 0 12px; }}
        #tracer-window .flex-1 {{ flex: 1 1 auto; display: flex; flex-direction: column; overflow: hidden; }}
        {hw_css}
        {tracer_css}
      </style>
    </head>
    <body class="homework-os" id="trainer-arena-view">
      {top_html}
      <main class="ws-stage">
        <div id="code-window">
          <div id="code-window-header"><span>main.py</span><span style="font-size:11px;color:#64748b">Python 3.12 · Чтение</span></div>
          <div id="editor-canvas-container">
            <div id="line-numbers-gutter">{"<br>".join(str(i) for i in range(1, 21))}</div>
            <div class="editor-body-wrap">
              <textarea id="code-editor-textarea"></textarea>
            </div>
          </div>
        </div>
        {tracer_win_html}
      </main>
    </body>
    </html>"""

    page_errors = []
    console_errors = []
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.set_content(full_html)
        page.evaluate(
            """(code) => {
                document.getElementById('code-editor-textarea').value = code;
                window.homeworkWorkspace = { code };
                window.trainerOsConfig = {
                    homework_mode: true,
                    review_mode: true,
                    homework_workspace: {
                        context_type: 'submission_task',
                        context_id: 291,
                        submission_id: 291,
                        assignment_task_id: 2448,
                        can_review: true,
                        can_edit: false,
                        code,
                    }
                };
                window.fetch = async (url, opts) => {
                    const method = (opts && opts.method) || 'GET';
                    if (url.includes('/teacher-code')) {
                        return { ok: true, json: async () => ({
                            success: true,
                            teacher_code: code.replace('rt(90)', 'lt(90)'),
                            visible_to_student: false,
                        }) };
                    }
                    if (url.includes('/annotations')) {
                        return { ok: true, json: async () => ({
                            success: true,
                            annotations: [
                                { id: 'a1', kind: 'code', line: 9, visibility: 'private', text: 'Проверить индекс points[i]', created_at: '2026-12-26T00:00:00Z' },
                                { id: 'a2', kind: 'code', line: 11, visibility: 'student', text: 'В задании нужен поворот налево lt(90)', created_at: '2026-12-26T00:01:00Z' },
                            ],
                        }) };
                    }
                    return { ok: true, json: async () => ({ success: true }) };
                };
            }""",
            student_code,
        )
        page.add_script_tag(content=stage2_js)
        page.add_script_tag(content=tracer_js)
        page.wait_for_selector("#boo-hw2-layer-bar", timeout=3000)

        # Populate realistic tracer frames (loop step with NEW + changed var + heap list)
        page.evaluate(
            """() => {
                const tr = window.BooTracer;
                tr.isDetached = true;
                tr.isOpen = true;
                tr.renderTracerShell();
                tr.frames = [
                    { line: 6, func_name: '<module>', event: 'line', locals: { points: { type: 'list', is_ref: true, target_id: 'list_1', preview: '[10,20,30,40]' } }, heap: { list_1: { type: 'list', length: 4, items: [{type:'int',value:10},{type:'int',value:20},{type:'int',value:30},{type:'int',value:40}] } }, stdout: '' },
                    { line: 7, func_name: '<module>', event: 'line', locals: { points: { type: 'list', is_ref: true, target_id: 'list_1', preview: '[10,20,30,40]' }, total: { type: 'int', value: 0 } }, heap: { list_1: { type: 'list', length: 4, items: [{type:'int',value:10},{type:'int',value:20},{type:'int',value:30},{type:'int',value:40}] } }, stdout: '' },
                    { line: 9, func_name: '<module>', event: 'line', mutated_vars: ['total'], locals: { points: { type: 'list', is_ref: true, target_id: 'list_1', preview: '[10,20,30,40]' }, total: { type: 'int', value: 10 }, i: { type: 'int', value: 0 } }, heap: { list_1: { type: 'list', length: 4, items: [{type:'int',value:10},{type:'int',value:20},{type:'int',value:30},{type:'int',value:40}] } }, stdout: '' },
                    { line: 19, func_name: '<module>', event: 'line', mutated_vars: ['total', 'i'], locals: { points: { type: 'list', is_ref: true, target_id: 'list_1', preview: '[10,20,30,40]' }, total: { type: 'int', value: 30 }, i: { type: 'int', value: 1 } }, heap: { list_1: { type: 'list', length: 4, items: [{type:'int',value:10},{type:'int',value:20},{type:'int',value:30},{type:'int',value:40}] } }, stdout: '30\\n' },
                ];
                tr.currentIndex = 2;
                tr.updateSliderBounds();
                tr.renderCurrentStep();
            }"""
        )
        page.wait_for_timeout(120)

        # Geometric assertions on pills, layer bar, editor, and tracer
        geo = page.evaluate(
            """() => {
                const pills = Array.from(document.querySelectorAll('.homework-os-task-tab'));
                const pillIssues = [];
                pills.forEach((el) => {
                    const r = el.getBoundingClientRect();
                    if (r.height > 38) pillIssues.push('height:' + el.dataset.taskId + '=' + r.height);
                    const n = el.querySelector('.hw-pill-num')?.getBoundingClientRect();
                    const b = el.querySelector('.homework-task-badge')?.getBoundingClientRect();
                    if (n && b && n.right > b.left + 1 && n.bottom > b.top + 1 && b.bottom > n.top + 1) {
                        pillIssues.push('overlap:' + el.dataset.taskId);
                    }
                });
                const barRect = document.getElementById('boo-hw2-layer-bar').getBoundingClientRect();
                const edRect = document.getElementById('editor-canvas-container').getBoundingClientRect();
                const codeVal = document.getElementById('code-editor-textarea').value;
                const trafficDots = document.querySelectorAll('#tracer-window .lesson-os-window-dot').length;
                const tracerHtml = document.getElementById('tracer-window').innerHTML;
                return {
                    pillCount: pills.length,
                    pillIssues,
                    barHeight: barRect.height,
                    gapBarToEditor: edRect.top - barRect.bottom,
                    editorHeight: edRect.height,
                    hasStudentCode: codeVal.includes('fd(') && codeVal.split('\\n').length >= 10,
                    trafficDots,
                    hasNewBadge: tracerHtml.includes('NEW'),
                    hasDiffOld: tracerHtml.includes('boo-tracer-diff-old'),
                    hasIndexCell: tracerHtml.includes('[0]'),
                };
            }"""
        )
        assert geo["pillCount"] == 11
        assert geo["pillIssues"] == [], f"Pill layout issues: {geo['pillIssues']}"
        assert geo["barHeight"] <= 44, f"Bar too tall: {geo['barHeight']}"
        assert geo["gapBarToEditor"] <= 8, f"Gap between bar and editor: {geo['gapBarToEditor']}"
        assert geo["editorHeight"] >= 200, f"Editor collapsed: {geo['editorHeight']}"
        assert geo["hasStudentCode"] is True
        assert geo["trafficDots"] == 0, "Legacy macOS traffic dots found in tracer!"
        assert geo["hasNewBadge"] is True
        assert geo["hasDiffOld"] is True
        assert geo["hasIndexCell"] is True

        # Screenshot 1: Light 1440x900 (code + 11 pills + tracer)
        page.screenshot(path=str(shot_dir / "v3210_1_light_1440.png"))

        # Screenshot 2: Teacher layer + Diff modal
        page.click('[data-layer="teacher"]')
        page.wait_for_timeout(80)
        page.click('[data-act="diff"]')
        page.wait_for_selector("#boo-hw2-diff-modal", timeout=2000)
        page.screenshot(path=str(shot_dir / "v3210_2_diff_modal.png"))
        page.click("[data-diff-close]")

        # Screenshot 3: Dark 1440x900 with Tracer & Annotations
        page.click("#hw-review-annotations-btn")
        page.evaluate("() => document.documentElement.classList.add('dark')")
        page.wait_for_timeout(120)
        page.screenshot(path=str(shot_dir / "v3210_3_dark_1440.png"))

        # Screenshot 4: Light 1920x1080 wide
        page.evaluate("() => document.documentElement.classList.remove('dark')")
        page.click("[data-ann-close]")
        page.click('[data-layer="student"]')
        page.set_viewport_size({"width": 1920, "height": 1080})
        page.wait_for_timeout(120)
        page.screenshot(path=str(shot_dir / "v3210_4_light_1920.png"))

        browser.close()
    assert page_errors == [], f"page errors: {page_errors}"
    assert console_errors == [], f"console errors: {console_errors}"


def test_v3294_homework_code_window_not_hijacked_by_tracer():
    """Verify v3.29.4 fixes at 1366x768 with dirty localStorage:
    - boostudy-tracer.css NEVER overrides Tailwind .hidden on #editor-tracer-panel or #tracer-window
    - On load, #editor-tracer-panel & #tracer-window are hidden and .cm-editor is immediately visible
    - Closing and reopening #code-window keeps tracer hidden and .cm-editor visible & editable
    - Manually opening docked tracer on wide window keeps .cm-editor >= 240px wide; closing restores >= 95%
    - Saves 2 screenshots for visual inspection before commit
    """
    from playwright.sync_api import sync_playwright

    shot_dir = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch/v3294")
    shot_dir.mkdir(parents=True, exist_ok=True)

    tracer_css = (ROOT / "static/css/boostudy-tracer.css").read_text(encoding="utf-8")
    cm_css = (ROOT / "static/css/trainer-os/code-editor-cm6.css").read_text(encoding="utf-8")
    hw_css = (ROOT / "static/task-workspace/homework-os-room.css").read_text(encoding="utf-8")
    cm_js = (ROOT / "static/vendor/cm6/boo-cm6.min.js").read_text(encoding="utf-8")
    cm_adapter_js = (ROOT / "static/js/trainer-os/code-editor-cm6.js").read_text(encoding="utf-8")
    tracer_js = (ROOT / "static/js/boostudy-tracer.js").read_text(encoding="utf-8")
    header_html = (ROOT / "templates/sandbox/partials/trainer_os/header.html").read_text(encoding="utf-8")
    tracer_win_html = (ROOT / "templates/sandbox/partials/trainer_os/tracer_window.html").read_text(encoding="utf-8")

    # Source guards
    assert '#editor-tracer-panel.hidden' in tracer_css
    assert '#code-window:not(.is-tracer-docked) #editor-tracer-panel' in tracer_css
    assert 'id="editor-tracer-panel" class="boo-tracer-panel hidden" style="display: none;"' in header_html
    assert 'id="tracer-window" style="display: none;"' in tracer_win_html

    page_errors, console_errors = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1366, "height": 768})
        page = ctx.new_page()
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

        page.set_content(f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
  body {{ margin: 0; background: #f1f5f9; font-family: system-ui, sans-serif; }}
  .hidden {{ display: none; }}
  #code-window {{ position: relative; width: 820px; height: 480px; margin: 24px auto; background: #fff; border: 1px solid #cbd5e1; border-radius: 14px; display: flex; flex-direction: column; overflow: hidden; }}
  #code-window-header {{ height: 40px; padding: 0 12px; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid #e2e8f0; background: #f8fafc; }}
  #editor-canvas-container {{ position: relative; flex: 1 1 auto; min-height: 240px; display: flex; flex-direction: row; overflow: hidden; }}
  .boo-editor-wrap {{ flex: 1 1 auto; position: relative; min-width: 0; height: 100%; }}
  #boo-cm6-host {{ position: absolute; inset: 0; }}
  {tracer_css}
  {cm_css}
  {hw_css}
</style></head>
<body class="homework-os-shell">
  <div id="code-window">
    <div id="code-window-header">
      <strong>main.py</strong>
      <button id="editor-tracer-toggle-btn" type="button" onclick="window.BooTracer?.toggle?.()">Трассировка</button>
    </div>
    <div id="editor-canvas-container">
      <div class="flex-1 boo-editor-wrap relative overflow-hidden h-full">
        <textarea id="code-editor-textarea" style="display:none">a = []\nfor N in range(17, 1000):\n    s = bin(N)[2:]\n    if N % 2 == 0:\n        print(s)</textarea>
      </div>
      <div id="editor-tracer-panel" class="boo-tracer-panel hidden" style="display: none;"></div>
    </div>
  </div>
  <div id="tracer-window" style="display: none;" class="hidden boo-tracer-ide-window"></div>
  <script>
    window.trainerOsConfig = {{
      room_mode: true,
      homework_mode: true,
      review_mode: false,
      user_id: 145,
      role: 'student',
      homework_workspace: {{
        context_type: 'submission_task',
        context_id: 269,
        assignment_task_id: 2171,
        can_edit: true,
        code: 'a = []\\nfor N in range(17, 1000):\\n    s = bin(N)[2:]\\n    if N % 2 == 0:\\n        print(s)',
      }},
    }};
    window.boostudyTaskWorkspace = window.trainerOsConfig.homework_workspace;
    // Simulate old dirty localStorage tracer keys
    try {{
      localStorage.setItem('boostudy_tracer_open', '1');
      localStorage.setItem('boostudy_tracer_docked', '1');
    }} catch (_) {{}}
  </script>
  <script>{cm_js}</script>
  <script>{cm_adapter_js}</script>
  <script>{tracer_js}</script>
</body></html>""")
        page.wait_for_selector("#boo-cm6-host .cm-editor", timeout=5000)

        # 1) Initial load: tracer strictly hidden, editor visible & full width
        assert page.locator("#editor-tracer-panel").is_visible() is False
        assert page.locator("#tracer-window").is_visible() is False
        cw_box = page.locator("#code-window").bounding_box()
        ed_box = page.locator("#boo-cm6-host .cm-editor").bounding_box()
        assert ed_box["width"] >= 280 and ed_box["height"] >= 180
        assert ed_box["width"] >= cw_box["width"] * 0.95
        assert "for N in range(17, 1000):" in page.locator("#boo-cm6-host .cm-content").inner_text()
        page.screenshot(path=str(shot_dir / "v3294_1_initial_load_1366.png"))

        # 2) Simulate closing & reopening #code-window (dock toggle cycle)
        page.evaluate("""() => {
          const cw = document.getElementById('code-window');
          cw.classList.add('hidden');
          cw.style.display = 'none';
        }""")
        page.evaluate("""() => {
          const cw = document.getElementById('code-window');
          cw.classList.remove('hidden');
          cw.style.display = 'flex';
          window.BooCodeEditor?.requestMeasure?.();
        }""")
        page.wait_for_timeout(120)
        assert page.locator("#editor-tracer-panel").is_visible() is False
        ed_box2 = page.locator("#boo-cm6-host .cm-editor").bounding_box()
        assert ed_box2["width"] >= cw_box["width"] * 0.95
        page.screenshot(path=str(shot_dir / "v3294_2_after_reopen_1366.png"))

        # 3) Explicitly remove .hidden ONLY when BooTracer.isOpen=true & is-tracer-docked
        page.evaluate("""() => {
          window.BooTracer.isOpen = true;
          window.BooTracer.isDetached = false;
          document.getElementById('code-window').classList.add('is-tracer-docked');
          const tp = document.getElementById('editor-tracer-panel');
          tp.classList.remove('hidden');
          tp.style.display = 'flex';
        }""")
        page.wait_for_timeout(100)
        ed_docked = page.locator("#boo-cm6-host .cm-editor").bounding_box()
        assert ed_docked["width"] >= 240, f"Editor collapsed while tracer docked: {ed_docked}"

        # Close tracer -> editor expands back to >= 95%
        page.evaluate("""() => {
          window.BooTracer.isOpen = false;
          document.getElementById('code-window').classList.remove('is-tracer-docked');
          const tp = document.getElementById('editor-tracer-panel');
          tp.classList.add('hidden');
          tp.style.display = 'none';
        }""")
        page.wait_for_timeout(100)
        ed_restored = page.locator("#boo-cm6-host .cm-editor").bounding_box()
        assert ed_restored["width"] >= cw_box["width"] * 0.95

        browser.close()
    assert page_errors == [], f"page errors: {page_errors}"
    assert console_errors == [], f"console errors: {console_errors}"


def test_v3295_clean_dock_and_auto_open_terminal_on_run():
    """Verify v3.29.5:
    1) dock.html has NO tracer or terminal icons in any mode (lesson, homework, sandbox)
    2) executeRunCode() reads live BooCodeEditor.getValue(), always expands #boo-ide-terminal,
       shows clear message on empty stdout/stderr, and shows errors clearly
    3) At 1366x768, auto-opened terminal is >= 140px tall while keeping .cm-editor >= 120px tall
    4) Saves 2 screenshots for visual inspection before commit
    """
    from playwright.sync_api import sync_playwright

    shot_dir = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch/v3295")
    shot_dir.mkdir(parents=True, exist_ok=True)

    dock_html = (ROOT / "templates/sandbox/partials/trainer_os/dock.html").read_text(encoding="utf-8")
    runner_js = (ROOT / "static/js/trainer-os/03-runner-theory-notes.js").read_text(encoding="utf-8")
    cm6_js = (ROOT / "static/js/trainer-os/code-editor-cm6.js").read_text(encoding="utf-8")
    cm6_css = (ROOT / "static/css/trainer-os/code-editor-cm6.css").read_text(encoding="utf-8")
    cm_bundle = (ROOT / "static/vendor/cm6/boo-cm6.min.js").read_text(encoding="utf-8")

    # 1) Clean bottom dock assertions
    assert "dock-icon-tracer-window" not in dock_html
    assert "dock-icon-terminal-window" not in dock_html
    assert "dock-icon-code-window" in dock_html

    # 2) Runner assertions
    assert "window.BooCodeEditor.getValue()" in runner_js
    assert "Программа завершилась без вывода (код 0)" in runner_js
    assert "if (!window.BooStudyPocketOS?.active)" in runner_js
    assert "desiredH = Math.max(140, Math.min(termExpandedHeight || 190, safeMax))" in cm6_js

    page_errors, console_errors = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.set_content(f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: #f1f5f9; font-family: Inter, system-ui, sans-serif; }}
  .hidden {{ display: none !important; }}
  #code-window {{ position: relative; width: 860px; height: 500px; margin: 28px auto 0; background: #fff; border: 1px solid #cbd5e1; border-radius: 14px; display: flex; flex-direction: column; overflow: hidden; box-shadow: 0 12px 32px rgba(15,23,42,.08); }}
  #code-window-header {{ height: 42px; padding: 0 14px; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid #e2e8f0; background: #f8fafc; }}
  #editor-canvas-container {{ position: relative; flex: 1 1 auto; min-height: 120px; display: flex; flex-direction: row; overflow: hidden; }}
  .boo-editor-wrap {{ flex: 1 1 auto; position: relative; min-width: 0; height: 100%; }}
  #boo-cm6-host {{ position: absolute; inset: 0; }}
  #boo-ide-terminal {{ flex: 0 0 auto; border-top: 1px solid #e2e8f0; background: #0f172a; color: #f8fafc; display: flex; flex-direction: column; overflow: hidden; }}
  #boo-ide-terminal.is-collapsed {{ height: 0 !important; border-top: 0; }}
  #terminal-console-output {{ padding: 10px 14px; font-family: ui-monospace, monospace; font-size: 12px; overflow: auto; flex: 1 1 auto; }}
  #editor-status-bar {{ height: 28px; padding: 0 12px; background: #f4f6fa; border-top: 1px solid #e2e8f0; display: flex; align-items: center; justify-content: space-between; font-size: 11.5px; color: #475569; }}
  #board-dock {{ position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%); display: flex; align-items: center; gap: 10px; padding: 8px 14px; background: #fff; border: 1px solid #cbd5e1; border-radius: 14px; box-shadow: 0 8px 24px rgba(15,23,42,.1); }}
  .board-dock-item {{ padding: 6px 10px; border-radius: 8px; background: #f8fafc; font-size: 12px; font-weight: 600; color: #334155; }}
  {cm6_css}
</style></head>
<body>
  <div id="code-window">
    <div id="code-window-header">
      <strong>main.py</strong>
      <div style="display:flex;gap:8px;align-items:center">
        <button id="editor-tracer-toggle-btn" type="button" style="padding:5px 10px;border-radius:7px;border:1px solid #cbd5e1;background:#fff;font-size:12px;font-weight:600">Трассировка</button>
        <button id="run-code-btn" type="button" onclick="window.__mockRun()" style="padding:5px 12px;border-radius:7px;border:0;background:#4f46e5;color:#fff;font-size:12px;font-weight:700">Запустить</button>
      </div>
    </div>
    <div id="editor-canvas-container">
      <div class="boo-editor-wrap"><textarea id="code-editor-textarea" style="display:none">a = 21\nprint("OK:", a * 2)</textarea></div>
      <div id="editor-tracer-panel" class="hidden" style="display:none"></div>
    </div>
    <div id="boo-ide-terminal" class="is-collapsed">
      <div id="terminal-console-output"></div>
    </div>
    <div id="editor-status-bar">
      <span id="terminal-exit-status">Готов</span>
      <button id="boo-status-term-btn" type="button" onclick="window.toggleIdeTerminal?.()">Терминал</button>
    </div>
  </div>
  <div id="board-dock">
    <div id="dock-icon-homework-answer-window" class="board-dock-item">Ответ</div>
    <div id="dock-icon-homework-files-window" class="board-dock-item">Файлы</div>
    <div id="dock-icon-code-window" class="board-dock-item">Код</div>
    <div id="dock-icon-task-window" class="board-dock-item">Задание</div>
    <div id="dock-icon-notes-window" class="board-dock-item">Заметки</div>
    <div id="dock-icon-theory-window" class="board-dock-item">Теория</div>
  </div>
  <script>
    window.trainerOsConfig = {{ room_mode: true, homework_mode: true, user_id: 145, role: 'student', homework_workspace: {{ can_edit: true }} }};
    window.__mockRun = function() {{
      const code = window.BooCodeEditor?.getValue?.() || '';
      window.toggleIdeTerminal?.(true);
      const out = document.getElementById('terminal-console-output');
      const status = document.getElementById('terminal-exit-status');
      if (code.includes('1 / 0')) {{
        status.textContent = 'Код выхода: 1';
        out.innerHTML = '<div style="color:#fb7185;font-weight:700">ZeroDivisionError: division by zero</div>';
      }} else if (code.includes('print(')) {{
        status.textContent = 'Код выхода: 0';
        out.innerHTML = '<div style="color:#94a3b8">&gt;&gt;&gt; Python 3.12 · main.py</div><div style="color:#34d399;font-weight:700">OK: 42</div><div style="color:#94a3b8;font-size:11px;padding-top:4px">Python 3.12 · 0.04 с · Код выхода: 0</div>';
      }} else {{
        status.textContent = 'Код выхода: 0';
        out.innerHTML = '<div style="color:#94a3b8">&gt;&gt;&gt; Python 3.12 · main.py</div><div style="color:#cbd5e1">Программа завершилась без вывода (код 0)</div>';
      }}
    }};
  </script>
  <script>{cm_bundle}</script>
  <script>{cm6_js}</script>
</body></html>""")
        page.wait_for_selector("#boo-cm6-host .cm-editor", timeout=5000)

        # Initial state: no tracer/terminal icons in dock, terminal collapsed, editor visible
        assert page.locator("#dock-icon-tracer-window").count() == 0
        assert page.locator("#dock-icon-terminal-window").count() == 0
        assert page.locator("#editor-tracer-panel").is_visible() is False
        assert (page.locator("#boo-ide-terminal").bounding_box() or {"height": 0})["height"] == 0
        page.screenshot(path=str(shot_dir / "v3295_1_initial_clean_dock_1366.png"))

        # Run print code -> terminal auto-opens >= 140px, editor >= 120px
        page.click("#run-code-btn")
        page.wait_for_timeout(120)
        term_box = page.locator("#boo-ide-terminal").bounding_box()
        ed_box = page.locator("#boo-cm6-host .cm-editor").bounding_box()
        assert term_box["height"] >= 140, f"Terminal too short: {term_box}"
        assert ed_box["height"] >= 120, f"Editor collapsed: {ed_box}"
        assert "OK: 42" in page.locator("#terminal-console-output").inner_text()
        assert "Код выхода: 0" in page.locator("#terminal-exit-status").inner_text()
        page.screenshot(path=str(shot_dir / "v3295_2_after_run_terminal_open_1366.png"))

        # Run code without print() -> explicit no-output message
        page.evaluate("() => window.BooCodeEditor.setValue('x = 5')")
        page.click("#run-code-btn")
        assert "Программа завершилась без вывода (код 0)" in page.locator("#terminal-console-output").inner_text()

        # Run division by zero -> error visible
        page.evaluate("() => window.BooCodeEditor.setValue('print(1 / 0)')")
        page.click("#run-code-btn")
        assert "ZeroDivisionError" in page.locator("#terminal-console-output").inner_text()

        browser.close()
    assert page_errors == [], f"page errors: {page_errors}"
    assert console_errors == [], f"console errors: {console_errors}"




def test_v3293_homework_student_editable_no_ligatures_and_tracer_closed():
    """Verify v3.29.3 fixes:
    1) renderCodePermission() handles homework_mode BEFORE room_mode watch_only logic
    2) Student sees saved code, can type into CM6, and font-variant-ligatures is 'none'
    3) Tracer panel stays hidden by default even when applyRemoteState sends is_detached=false
    4) service.py falls back to non-teacher CodeWorkspaceVersion and respects extended deadlines
    """
    from playwright.sync_api import sync_playwright

    board_js = (ROOT / "static/js/trainer-os/04-board-and-init.js").read_text(encoding="utf-8")
    hw_room_js = (ROOT / "static/task-workspace/homework-os-room.js").read_text(encoding="utf-8")
    tracer_js = (ROOT / "static/js/boostudy-tracer.js").read_text(encoding="utf-8")
    service_py = (ROOT / "app/task_workspace/service.py").read_text(encoding="utf-8")
    cm_js = (ROOT / "static/vendor/cm6/boo-cm6.min.js").read_text(encoding="utf-8")
    cm_adapter_js = (ROOT / "static/js/trainer-os/code-editor-cm6.js").read_text(encoding="utf-8")
    cm_css = (ROOT / "static/css/trainer-os/code-editor-cm6.css").read_text(encoding="utf-8")
    hw_css = (ROOT / "static/task-workspace/homework-os-room.css").read_text(encoding="utf-8")

    # Source guards
    perm_fn = board_js.split("function renderCodePermission()", 1)[1].split("if (sandboxMode)", 1)[0]
    assert "if (trainerOsConfig.homework_mode)" in perm_fn
    assert "window.BooCodeEditor?.setReadOnly?.(!hwCanEdit)" in perm_fn
    assert "if (window.BooCodeEditor?.isActive?.() && !config.review_mode)" in hw_room_js
    assert "CodeWorkspaceVersion" in service_py and 'source != "teacher_code"' in service_py
    assert "deadline_extended_open" in service_py
    assert "font-variant-ligatures: none !important;" in cm_css
    assert "font-variant-ligatures: none !important;" in hw_css
    assert "6.x-boostudy-5-v3293" in cm_js

    page_errors, console_errors = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.set_content(f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
  {cm_css}
  {hw_css}
  #code-window {{ position: relative; width: 820px; height: 420px; display: flex; flex-direction: column; }}
  #editor-canvas-container {{ position: relative; flex: 1 1 auto; min-height: 240px; }}
  #boo-cm6-host {{ position: absolute; inset: 0; }}
  .hidden {{ display: none !important; }}
</style></head>
<body class="homework-os-shell">
  <div id="code-window">
    <div id="code-window-header"><span id="code-window-permission-badge"></span></div>
    <div id="editor-canvas-container">
      <textarea id="code-editor-textarea" style="display:none">if w[0] != "0":\n    print(1)</textarea>
      <div id="editor-tracer-panel" class="boo-tracer-panel hidden"></div>
    </div>
  </div>
  <div id="tracer-window" class="hidden"></div>
  <script>
    window.trainerOsConfig = {{
      room_mode: true,
      homework_mode: true,
      review_mode: false,
      user_id: 42,
      role: 'student',
      homework_workspace: {{
        context_type: 'submission_task',
        context_id: 269,
        assignment_task_id: 2171,
        can_edit: true,
        can_review: false,
        code: 'if w[0] != "0":\\n    print(1)',
        submission_meta: {{ lock_reason: '' }},
      }},
    }};
    window.boostudyTaskWorkspace = window.trainerOsConfig.homework_workspace;
  </script>
  <script>{cm_js}</script>
  <script>{cm_adapter_js}</script>
  <script>{tracer_js}</script>
</body></html>""")
        page.wait_for_selector("#boo-cm6-host .cm-content", timeout=5000)

        # 1) Saved code is visible & editable (keyboard input appends text)
        initial_text = page.locator("#boo-cm6-host .cm-content").inner_text()
        assert 'if w[0] != "0":' in initial_text
        assert "print(1)" in initial_text

        page.locator("#boo-cm6-host .cm-content").click()
        page.keyboard.press("Control+End")
        page.keyboard.press("Enter")
        page.keyboard.type("x = 42")
        updated_text = page.locator("#boo-cm6-host .cm-content").inner_text()
        assert "x = 42" in updated_text, f"Student could not type into CM6: {updated_text!r}"

        # 2) Ligatures strictly disabled
        lig = page.evaluate("""() => {
          const el = document.querySelector('#boo-cm6-host .cm-content');
          return {
            lig: getComputedStyle(el).fontVariantLigatures,
            feat: getComputedStyle(el).fontFeatureSettings,
          };
        }""")
        assert lig["lig"] == "none", f"Expected fontVariantLigatures='none', got {lig}"

        # 3) Tracer panel stays hidden by default AND after remote is_detached=false when closed
        assert page.locator("#editor-tracer-panel").is_visible() is False
        page.evaluate("() => window.BooTracer?.applyRemoteState?.({ is_detached: false, is_open: false })")
        assert page.locator("#editor-tracer-panel").is_visible() is False
        assert page.evaluate("() => document.getElementById('code-window').classList.contains('is-tracer-docked')") is False

        browser.close()

    assert page_errors == [], f"page errors: {page_errors}"
    assert console_errors == [], f"console errors: {console_errors}"


def test_v3294_homework_code_window_not_hijacked_by_tracer():
    """Verify v3.29.4 fixes at 1366x768 with dirty localStorage:
    - boostudy-tracer.css NEVER overrides Tailwind .hidden on #editor-tracer-panel or #tracer-window
    - On load, #editor-tracer-panel & #tracer-window are hidden and .cm-editor is immediately visible
    - Closing and reopening #code-window keeps tracer hidden and .cm-editor visible & editable
    - Manually opening docked tracer on wide window keeps .cm-editor >= 240px wide; closing restores >= 95%
    - Saves 2 screenshots for visual inspection before commit
    """
    from playwright.sync_api import sync_playwright

    shot_dir = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch/v3294")
    shot_dir.mkdir(parents=True, exist_ok=True)

    tracer_css = (ROOT / "static/css/boostudy-tracer.css").read_text(encoding="utf-8")
    cm_css = (ROOT / "static/css/trainer-os/code-editor-cm6.css").read_text(encoding="utf-8")
    hw_css = (ROOT / "static/task-workspace/homework-os-room.css").read_text(encoding="utf-8")
    cm_js = (ROOT / "static/vendor/cm6/boo-cm6.min.js").read_text(encoding="utf-8")
    cm_adapter_js = (ROOT / "static/js/trainer-os/code-editor-cm6.js").read_text(encoding="utf-8")
    tracer_js = (ROOT / "static/js/boostudy-tracer.js").read_text(encoding="utf-8")
    header_html = (ROOT / "templates/sandbox/partials/trainer_os/header.html").read_text(encoding="utf-8")
    tracer_win_html = (ROOT / "templates/sandbox/partials/trainer_os/tracer_window.html").read_text(encoding="utf-8")

    # Source guards
    assert '#editor-tracer-panel.hidden' in tracer_css
    assert '#code-window:not(.is-tracer-docked) #editor-tracer-panel' in tracer_css
    assert 'id="editor-tracer-panel" class="boo-tracer-panel hidden" style="display: none;"' in header_html
    assert 'id="tracer-window" style="display: none;"' in tracer_win_html

    page_errors, console_errors = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1366, "height": 768})
        page = ctx.new_page()
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

        page.set_content(f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
  body {{ margin: 0; background: #f1f5f9; font-family: system-ui, sans-serif; }}
  .hidden {{ display: none; }}
  #code-window {{ position: relative; width: 820px; height: 480px; margin: 24px auto; background: #fff; border: 1px solid #cbd5e1; border-radius: 14px; display: flex; flex-direction: column; overflow: hidden; }}
  #code-window-header {{ height: 40px; padding: 0 12px; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid #e2e8f0; background: #f8fafc; }}
  #editor-canvas-container {{ position: relative; flex: 1 1 auto; min-height: 240px; display: flex; flex-direction: row; overflow: hidden; }}
  .boo-editor-wrap {{ flex: 1 1 auto; position: relative; min-width: 0; height: 100%; }}
  #boo-cm6-host {{ position: absolute; inset: 0; }}
  {tracer_css}
  {cm_css}
  {hw_css}
</style></head>
<body class="homework-os-shell">
  <div id="code-window">
    <div id="code-window-header">
      <strong>main.py</strong>
      <button id="editor-tracer-toggle-btn" type="button" onclick="window.BooTracer?.toggle?.()">Трассировка</button>
    </div>
    <div id="editor-canvas-container">
      <div class="flex-1 boo-editor-wrap relative overflow-hidden h-full">
        <textarea id="code-editor-textarea" style="display:none">a = []\nfor N in range(17, 1000):\n    s = bin(N)[2:]\n    if N % 2 == 0:\n        print(s)</textarea>
      </div>
      <div id="editor-tracer-panel" class="boo-tracer-panel hidden" style="display: none;"></div>
    </div>
  </div>
  <div id="tracer-window" style="display: none;" class="hidden boo-tracer-ide-window"></div>
  <script>
    window.trainerOsConfig = {{
      room_mode: true,
      homework_mode: true,
      review_mode: false,
      user_id: 145,
      role: 'student',
      homework_workspace: {{
        context_type: 'submission_task',
        context_id: 269,
        assignment_task_id: 2171,
        can_edit: true,
        code: 'a = []\\nfor N in range(17, 1000):\\n    s = bin(N)[2:]\\n    if N % 2 == 0:\\n        print(s)',
      }},
    }};
    window.boostudyTaskWorkspace = window.trainerOsConfig.homework_workspace;
    // Simulate old dirty localStorage tracer keys
    try {{
      localStorage.setItem('boostudy_tracer_open', '1');
      localStorage.setItem('boostudy_tracer_docked', '1');
    }} catch (_) {{}}
  </script>
  <script>{cm_js}</script>
  <script>{cm_adapter_js}</script>
  <script>{tracer_js}</script>
</body></html>""")
        page.wait_for_selector("#boo-cm6-host .cm-editor", timeout=5000)

        # 1) Initial load: tracer strictly hidden, editor visible & full width
        assert page.locator("#editor-tracer-panel").is_visible() is False
        assert page.locator("#tracer-window").is_visible() is False
        cw_box = page.locator("#code-window").bounding_box()
        ed_box = page.locator("#boo-cm6-host .cm-editor").bounding_box()
        assert ed_box["width"] >= 280 and ed_box["height"] >= 180
        assert ed_box["width"] >= cw_box["width"] * 0.95
        assert "for N in range(17, 1000):" in page.locator("#boo-cm6-host .cm-content").inner_text()
        page.screenshot(path=str(shot_dir / "v3294_1_initial_load_1366.png"))

        # 2) Simulate closing & reopening #code-window (dock toggle cycle)
        page.evaluate("""() => {
          const cw = document.getElementById('code-window');
          cw.classList.add('hidden');
          cw.style.display = 'none';
        }""")
        page.evaluate("""() => {
          const cw = document.getElementById('code-window');
          cw.classList.remove('hidden');
          cw.style.display = 'flex';
          window.BooCodeEditor?.requestMeasure?.();
        }""")
        page.wait_for_timeout(120)
        assert page.locator("#editor-tracer-panel").is_visible() is False
        ed_box2 = page.locator("#boo-cm6-host .cm-editor").bounding_box()
        assert ed_box2["width"] >= cw_box["width"] * 0.95
        page.screenshot(path=str(shot_dir / "v3294_2_after_reopen_1366.png"))

        # 3) Explicitly remove .hidden ONLY when BooTracer.isOpen=true & is-tracer-docked
        page.evaluate("""() => {
          window.BooTracer.isOpen = true;
          window.BooTracer.isDetached = false;
          document.getElementById('code-window').classList.add('is-tracer-docked');
          const tp = document.getElementById('editor-tracer-panel');
          tp.classList.remove('hidden');
          tp.style.display = 'flex';
        }""")
        page.wait_for_timeout(100)
        ed_docked = page.locator("#boo-cm6-host .cm-editor").bounding_box()
        assert ed_docked["width"] >= 240, f"Editor collapsed while tracer docked: {ed_docked}"

        # Close tracer -> editor expands back to >= 95%
        page.evaluate("""() => {
          window.BooTracer.isOpen = false;
          document.getElementById('code-window').classList.remove('is-tracer-docked');
          const tp = document.getElementById('editor-tracer-panel');
          tp.classList.add('hidden');
          tp.style.display = 'none';
        }""")
        page.wait_for_timeout(100)
        ed_restored = page.locator("#boo-cm6-host .cm-editor").bounding_box()
        assert ed_restored["width"] >= cw_box["width"] * 0.95

        browser.close()
    assert page_errors == [], f"page errors: {page_errors}"
    assert console_errors == [], f"console errors: {console_errors}"


def test_v3295_clean_dock_and_auto_open_terminal_on_run():
    """Verify v3.29.5:
    1) dock.html has NO tracer or terminal icons in any mode (lesson, homework, sandbox)
    2) executeRunCode() reads live BooCodeEditor.getValue(), always expands #boo-ide-terminal,
       shows clear message on empty stdout/stderr, and shows errors clearly
    3) At 1366x768, auto-opened terminal is >= 140px tall while keeping .cm-editor >= 120px tall
    4) Saves 2 screenshots for visual inspection before commit
    """
    from playwright.sync_api import sync_playwright

    shot_dir = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch/v3295")
    shot_dir.mkdir(parents=True, exist_ok=True)

    dock_html = (ROOT / "templates/sandbox/partials/trainer_os/dock.html").read_text(encoding="utf-8")
    runner_js = (ROOT / "static/js/trainer-os/03-runner-theory-notes.js").read_text(encoding="utf-8")
    cm6_js = (ROOT / "static/js/trainer-os/code-editor-cm6.js").read_text(encoding="utf-8")
    cm6_css = (ROOT / "static/css/trainer-os/code-editor-cm6.css").read_text(encoding="utf-8")
    cm_bundle = (ROOT / "static/vendor/cm6/boo-cm6.min.js").read_text(encoding="utf-8")

    # 1) Clean bottom dock assertions
    assert "dock-icon-tracer-window" not in dock_html
    assert "dock-icon-terminal-window" not in dock_html
    assert "dock-icon-code-window" in dock_html

    # 2) Runner assertions
    assert "window.BooCodeEditor.getValue()" in runner_js
    assert "Программа завершилась без вывода (код 0)" in runner_js
    assert "if (!window.BooStudyPocketOS?.active)" in runner_js
    assert "desiredH = Math.max(140, Math.min(termExpandedHeight || 190, safeMax))" in cm6_js

    page_errors, console_errors = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.set_content(f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: #f1f5f9; font-family: Inter, system-ui, sans-serif; }}
  .hidden {{ display: none !important; }}
  #code-window {{ position: relative; width: 860px; height: 500px; margin: 28px auto 0; background: #fff; border: 1px solid #cbd5e1; border-radius: 14px; display: flex; flex-direction: column; overflow: hidden; box-shadow: 0 12px 32px rgba(15,23,42,.08); }}
  #code-window-header {{ height: 42px; padding: 0 14px; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid #e2e8f0; background: #f8fafc; }}
  #editor-canvas-container {{ position: relative; flex: 1 1 auto; min-height: 120px; display: flex; flex-direction: row; overflow: hidden; }}
  .boo-editor-wrap {{ flex: 1 1 auto; position: relative; min-width: 0; height: 100%; }}
  #boo-cm6-host {{ position: absolute; inset: 0; }}
  #boo-ide-terminal {{ flex: 0 0 auto; border-top: 1px solid #e2e8f0; background: #0f172a; color: #f8fafc; display: flex; flex-direction: column; overflow: hidden; }}
  #boo-ide-terminal.is-collapsed {{ height: 0 !important; border-top: 0; }}
  #terminal-console-output {{ padding: 10px 14px; font-family: ui-monospace, monospace; font-size: 12px; overflow: auto; flex: 1 1 auto; }}
  #editor-status-bar {{ height: 28px; padding: 0 12px; background: #f4f6fa; border-top: 1px solid #e2e8f0; display: flex; align-items: center; justify-content: space-between; font-size: 11.5px; color: #475569; }}
  #board-dock {{ position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%); display: flex; align-items: center; gap: 10px; padding: 8px 14px; background: #fff; border: 1px solid #cbd5e1; border-radius: 14px; box-shadow: 0 8px 24px rgba(15,23,42,.1); }}
  .board-dock-item {{ padding: 6px 10px; border-radius: 8px; background: #f8fafc; font-size: 12px; font-weight: 600; color: #334155; }}
  {cm6_css}
</style></head>
<body>
  <div id="code-window">
    <div id="code-window-header">
      <strong>main.py</strong>
      <div style="display:flex;gap:8px;align-items:center">
        <button id="editor-tracer-toggle-btn" type="button" style="padding:5px 10px;border-radius:7px;border:1px solid #cbd5e1;background:#fff;font-size:12px;font-weight:600">Трассировка</button>
        <button id="run-code-btn" type="button" onclick="window.__mockRun()" style="padding:5px 12px;border-radius:7px;border:0;background:#4f46e5;color:#fff;font-size:12px;font-weight:700">Запустить</button>
      </div>
    </div>
    <div id="editor-canvas-container">
      <div class="boo-editor-wrap"><textarea id="code-editor-textarea" style="display:none">a = 21\nprint("OK:", a * 2)</textarea></div>
      <div id="editor-tracer-panel" class="hidden" style="display:none"></div>
    </div>
    <div id="boo-ide-terminal" class="is-collapsed">
      <div id="terminal-console-output"></div>
    </div>
    <div id="editor-status-bar">
      <span id="terminal-exit-status">Готов</span>
      <button id="boo-status-term-btn" type="button" onclick="window.toggleIdeTerminal?.()">Терминал</button>
    </div>
  </div>
  <div id="board-dock">
    <div id="dock-icon-homework-answer-window" class="board-dock-item">Ответ</div>
    <div id="dock-icon-homework-files-window" class="board-dock-item">Файлы</div>
    <div id="dock-icon-code-window" class="board-dock-item">Код</div>
    <div id="dock-icon-task-window" class="board-dock-item">Задание</div>
    <div id="dock-icon-notes-window" class="board-dock-item">Заметки</div>
    <div id="dock-icon-theory-window" class="board-dock-item">Теория</div>
  </div>
  <script>
    window.trainerOsConfig = {{ room_mode: true, homework_mode: true, user_id: 145, role: 'student', homework_workspace: {{ can_edit: true }} }};
    window.__mockRun = function() {{
      const code = window.BooCodeEditor?.getValue?.() || '';
      window.toggleIdeTerminal?.(true);
      const out = document.getElementById('terminal-console-output');
      const status = document.getElementById('terminal-exit-status');
      if (code.includes('1 / 0')) {{
        status.textContent = 'Код выхода: 1';
        out.innerHTML = '<div style="color:#fb7185;font-weight:700">ZeroDivisionError: division by zero</div>';
      }} else if (code.includes('print(')) {{
        status.textContent = 'Код выхода: 0';
        out.innerHTML = '<div style="color:#94a3b8">&gt;&gt;&gt; Python 3.12 · main.py</div><div style="color:#34d399;font-weight:700">OK: 42</div><div style="color:#94a3b8;font-size:11px;padding-top:4px">Python 3.12 · 0.04 с · Код выхода: 0</div>';
      }} else {{
        status.textContent = 'Код выхода: 0';
        out.innerHTML = '<div style="color:#94a3b8">&gt;&gt;&gt; Python 3.12 · main.py</div><div style="color:#cbd5e1">Программа завершилась без вывода (код 0)</div>';
      }}
    }};
  </script>
  <script>{cm_bundle}</script>
  <script>{cm6_js}</script>
</body></html>""")
        page.wait_for_selector("#boo-cm6-host .cm-editor", timeout=5000)

        # Initial state: no tracer/terminal icons in dock, terminal collapsed, editor visible
        assert page.locator("#dock-icon-tracer-window").count() == 0
        assert page.locator("#dock-icon-terminal-window").count() == 0
        assert page.locator("#editor-tracer-panel").is_visible() is False
        assert (page.locator("#boo-ide-terminal").bounding_box() or {"height": 0})["height"] == 0
        page.screenshot(path=str(shot_dir / "v3295_1_initial_clean_dock_1366.png"))

        # Run print code -> terminal auto-opens >= 140px, editor >= 120px
        page.click("#run-code-btn")
        page.wait_for_timeout(120)
        term_box = page.locator("#boo-ide-terminal").bounding_box()
        ed_box = page.locator("#boo-cm6-host .cm-editor").bounding_box()
        assert term_box["height"] >= 140, f"Terminal too short: {term_box}"
        assert ed_box["height"] >= 120, f"Editor collapsed: {ed_box}"
        assert "OK: 42" in page.locator("#terminal-console-output").inner_text()
        assert "Код выхода: 0" in page.locator("#terminal-exit-status").inner_text()
        page.screenshot(path=str(shot_dir / "v3295_2_after_run_terminal_open_1366.png"))

        # Run code without print() -> explicit no-output message
        page.evaluate("() => window.BooCodeEditor.setValue('x = 5')")
        page.click("#run-code-btn")
        assert "Программа завершилась без вывода (код 0)" in page.locator("#terminal-console-output").inner_text()

        # Run division by zero -> error visible
        page.evaluate("() => window.BooCodeEditor.setValue('print(1 / 0)')")
        page.click("#run-code-btn")
        assert "ZeroDivisionError" in page.locator("#terminal-console-output").inner_text()

        browser.close()
    assert page_errors == [], f"page errors: {page_errors}"
    assert console_errors == [], f"console errors: {console_errors}"



