"""Tests for v3.22.0: colored HW pills, unified <select> canon, and Alt+I impersonation pool."""
from __future__ import annotations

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


def _login(client, user_id: int):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_sync_impersonation_pool_idempotent_and_safe():
    from app.admin.impersonation_pool import POOL_ROLES, sync_impersonation_pool
    from app.models import FamilyTie, Student, User, db

    app = _make_app()
    with app.app_context():
        db.create_all()
        real_student = User(username="real_ivan", email="ivan@real.local", password_hash="x", role="student", is_active=False)
        banned_pool = User(username="qa_pool_student_1", email="qa_pool_student_1@pool.boostudy.local", password_hash="x", role="student", is_active=False, is_qa_pool=True)
        db.session.add_all([real_student, banned_pool])
        db.session.commit()

        # First sync: creates missing accounts up to 3 per role and restores banned_pool
        stats1 = sync_impersonation_pool(per_role=3)
        assert stats1["roles_count"] == len(POOL_ROLES)
        assert stats1["total_active"] == len(POOL_ROLES) * 3
        assert stats1["restored"] == 1
        assert stats1["counts"]["student"] == 3
        assert stats1["counts"]["tutor"] == 3
        assert stats1["counts"]["parent"] == 3

        # Real user MUST remain completely untouched
        rs_after = db.session.get(User, real_student.id)
        assert rs_after.is_active is False
        assert bool(getattr(rs_after, "is_qa_pool", False)) is False

        # Student profile and parent FamilyTie created
        assert Student.query.filter_by(user_id=banned_pool.id).first() is not None
        p1 = User.query.filter_by(username="qa_pool_parent_1").first()
        assert FamilyTie.query.filter_by(parent_id=p1.id, is_confirmed=True).first() is not None

        # Second sync is strictly idempotent
        stats2 = sync_impersonation_pool(per_role=3)
        assert stats2["created"] == 0
        assert stats2["restored"] == 0
        assert stats2["total_active"] == len(POOL_ROLES) * 3


def test_impersonation_rbac_start_and_exit():
    from app.admin.impersonation_pool import sync_impersonation_pool
    from app.models import User, db

    app = _make_app()
    with app.app_context():
        db.create_all()
        creator = User(username="creator", email="c@test.local", password_hash="x", role="creator", is_active=True)
        student = User(username="real_stud", email="s@test.local", password_hash="x", role="student", is_active=True)
        db.session.add_all([creator, student])
        db.session.commit()
        sync_impersonation_pool(per_role=3)

        with app.test_client() as client:
            # 1) Regular student gets 403 on pool, sync-pool, and start
            _login(client, student.id)
            assert client.get("/admin/impersonate/pool").status_code == 403
            assert client.post("/admin/impersonate/sync-pool").status_code == 403
            assert client.post("/admin/impersonate/start", data={"username": "qa_pool_student_1"}).status_code == 403

            # 2) Creator reads pool and starts impersonation into qa_pool_student_1
            _login(client, creator.id)
            r_pool = client.get("/admin/impersonate/pool")
            assert r_pool.status_code == 200
            data_pool = r_pool.get_json()
            assert data_pool["success"] is True
            assert all(len(g["items"]) == 3 for g in data_pool["groups"])

            # Cannot impersonate real user or creator
            assert client.post("/admin/impersonate/start", data={"username": "real_stud"}).status_code == 403
            assert client.post("/admin/impersonate/start", data={"username": "creator"}).status_code == 403

            # Valid POST start
            r_start = client.post("/admin/impersonate/start", data={"username": "qa_pool_student_1", "reason": "QA check"})
            assert r_start.status_code in (302, 200)
            with client.session_transaction() as sess:
                assert sess.get("impersonator_id") == creator.id
                assert sess.get("is_impersonating") is True

            # Exit restores creator
            r_exit = client.post("/admin/impersonate/exit")
            assert r_exit.status_code in (302, 200)
            with client.session_transaction() as sess:
                assert sess.get("impersonator_id") is None
                assert int(str(sess.get("_user_id")).split(":")[0]) == creator.id

            # Bulk block protects qa_pool_* accounts
            pool_u = User.query.filter_by(username="qa_pool_student_2").first()
            r_bulk = client.post("/admin/users/bulk", json={"action": "block", "user_ids": [pool_u.id]})
            assert r_bulk.status_code == 200
            assert db.session.get(User, pool_u.id).is_active is True


def test_zero_raw_emojis_in_impersonation_templates():
    for rel in (
        "templates/sandbox/components/_impersonation_modal.html",
        "templates/sandbox/components/_impersonation_banner.html",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"[\U0001F300-\U0001FAFF\u274C\u2705]", src), f"Raw emoji found in {rel}"


def test_playwright_pill_colors_select_canon_and_impersonation_modal():
    pw = pytest.importorskip("playwright.sync_api")
    app = _make_app()
    hw_css = (ROOT / "static" / "task-workspace" / "homework-os-room.css").read_text(encoding="utf-8")
    ds_css = (ROOT / "static" / "css" / "boostudy-design-system.css").read_text(encoding="utf-8")

    # Extract only our canonical <select> block from boostudy-design-system.css for fast test rendering
    select_css = ds_css.split("CANONICAL UNIFIED <select> CONTROL")[1]
    select_css = "/* " + select_css

    hw_ws = {
        "assignment_title": "Домашка ЕГЭ №6",
        "assignment_task_id": 2448,
        "task_count": 4,
        "completed_task_count": 4,
        "return_url": "/submissions",
        "return_to_lesson": False,
        "can_review": True,
        "can_edit": False,
        "submission_can_submit": False,
        "submission_meta": {"is_returned": False, "returned_task_count": 0},
        "answer_files": [],
        "ai_lab_review": None,
        "tasks_nav": [
            {"assignment_task_id": 2448, "position": 1, "url": "#1", "nav_status": "wrong", "score": 0, "max_score": 1, "is_completed": True},
            {"assignment_task_id": 2449, "position": 2, "url": "#2", "nav_status": "correct", "score": 1, "max_score": 1, "is_completed": True},
            {"assignment_task_id": 2450, "position": 3, "url": "#3", "nav_status": "wrong", "score": 0, "max_score": 1, "is_completed": True},
            {"assignment_task_id": 2451, "position": 4, "url": "#4", "nav_status": "partial", "score": 1, "max_score": 2, "is_completed": True},
        ],
    }

    with app.test_request_context("/"):
        header_tpl = app.jinja_env.get_template("sandbox/partials/trainer_os/header.html")
        imp_tpl = app.jinja_env.get_template("sandbox/components/_impersonation_modal.html")
        user_stub = type("U", (), {
            "is_authenticated": True,
            "username": "creator",
            "role": "creator",
            "is_creator": lambda self: True,
            "is_admin": lambda self: True,
        })()
        header_html = header_tpl.render(
            homework_mode=True, review_mode=True, sandbox_mode=False, room_mode=False,
            homework_workspace=hw_ws, current_user=user_stub,
        )
        top_html = header_html[:header_html.index("</nav>") + len("</nav>")]
        imp_html = imp_tpl.render(current_user=user_stub, csrf_token=lambda: "tok")

    shot_dir = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch")
    shot_dir.mkdir(parents=True, exist_ok=True)

    html = f"""<!doctype html>
    <html lang="ru">
    <head>
      <meta charset="utf-8">
      <meta name="csrf-token" content="tok">
      <style>
        * {{ box-sizing: border-box; }}
        body {{ margin: 0; font-family: Inter, ui-sans-serif, system-ui, sans-serif; background: #f1f5f9; color: #0f172a; }}
        html.dark body {{ background: #020617; color: #f8fafc; }}
        .lesson-os-system-bar {{ position: fixed; inset: 0 0 auto; height: 60px; display: flex; align-items: center; justify-content: space-between; padding: 0 18px; background: #fff; border-bottom: 1px solid #e2e8f0; z-index: 1200; }}
        html.dark .lesson-os-system-bar {{ background: #0f172a; border-color: #1e293b; }}
        .lesson-os-system-action {{ display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 11px; border-radius: 9px; border: 1px solid #cbd5e1; background: #fff; color: #334155; font-size: 12px; font-weight: 700; text-decoration: none; }}
        .hidden {{ display: none !important; }}
        .fixed {{ position: fixed; }} .inset-0 {{ inset: 0; }} .flex {{ display: flex; }} .items-center {{ align-items: center; }} .justify-center {{ justify-content: center; }} .p-4 {{ padding: 16px; }}
        {hw_css}
        {select_css}
      </style>
    </head>
    <body class="homework-os" id="trainer-arena-view">
      {top_html}
      <div style="margin:130px 24px">
        <select id="canon-sample-select" style="height:36px;min-width:220px;padding:0 12px">
          <option>Все теги</option>
          <option>ЕГЭ №6</option>
        </select>
      </div>
      {imp_html}
    </body>
    </html>"""

    page_errors = []
    console_errors = []
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.set_content(html)
        page.evaluate(
            """() => {
                window.fetch = async (url) => {
                    if (url.includes('/admin/impersonate/pool')) {
                        return { ok: true, json: async () => ({
                            success: true,
                            groups: [
                                { role: 'student', label: 'Ученик', icon: 'ph-student', items: [
                                    { id: 1, username: 'qa_pool_student_1', display_name: 'Тест: Ученик #1', role: 'student' },
                                    { id: 2, username: 'qa_pool_student_2', display_name: 'Тест: Ученик #2', role: 'student' },
                                    { id: 3, username: 'qa_pool_student_3', display_name: 'Тест: Ученик #3', role: 'student' },
                                ]},
                                { role: 'tutor', label: 'Репетитор', icon: 'ph-chalkboard-teacher', items: [
                                    { id: 4, username: 'qa_pool_tutor_1', display_name: 'Тест: Репетитор #1', role: 'tutor' },
                                    { id: 5, username: 'qa_pool_tutor_2', display_name: 'Тест: Репетитор #2', role: 'tutor' },
                                    { id: 6, username: 'qa_pool_tutor_3', display_name: 'Тест: Репетитор #3', role: 'tutor' },
                                ]},
                            ]
                        }) };
                    }
                    return { ok: true, json: async () => ({}) };
                };
            }"""
        )

        # Verify distinct red & green pill colors + unified <select> appearance
        checks = page.evaluate(
            """() => {
                const greenPill = document.querySelector('[data-task-id="2449"]');
                const redPill = document.querySelector('[data-task-id="2450"]');
                const sel = document.getElementById('canon-sample-select');
                const gs = getComputedStyle(greenPill);
                const rs = getComputedStyle(redPill);
                const ss = getComputedStyle(sel);
                return {
                    greenColor: gs.color,
                    redColor: rs.color,
                    selAppearance: ss.appearance,
                    selBgImg: ss.backgroundImage,
                };
            }"""
        )
        assert checks["greenColor"] == "rgb(5, 150, 105)", f"Expected emerald #059669, got {checks['greenColor']}"
        assert checks["redColor"] == "rgb(220, 38, 38)", f"Expected red #dc2626, got {checks['redColor']}"
        assert checks["selAppearance"] == "none"
        assert "data:image/svg+xml" in checks["selBgImg"]

        # Open Alt+I modal (light) & verify <select> inside modal too
        page.evaluate("() => window.toggleImpersonationModal(true)")
        page.wait_for_selector(".boo-imp-profile-btn", timeout=3000)
        assert page.locator(".boo-imp-profile-btn").count() == 6
        imp_sel_app = page.evaluate("() => getComputedStyle(document.getElementById('boo-imp-role-filter')).appearance")
        assert imp_sel_app == "none"
        page.screenshot(path=str(shot_dir / "v3220_1_imp_light.png"))

        # Dark mode screenshot
        page.evaluate("() => document.documentElement.classList.add('dark')")
        page.wait_for_timeout(120)
        page.screenshot(path=str(shot_dir / "v3220_2_imp_dark.png"))

        browser.close()
    assert page_errors == [], page_errors
    assert console_errors == [], console_errors
