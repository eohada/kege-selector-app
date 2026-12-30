"""v3.41.0 stabilization & UX hardening tests:
- boo-motion.js & live notification bell inclusion (with prod_parity flags)
- /notifications/recent, /notifications/<id>/read, /notifications/read-all JSON contract
- qa_dashboard.html & users.html smooth-refresh regression guards & valid JS syntax
- active templates audit: 0 native alert/confirm/prompt, 0 raw emoji regressions
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from app import create_app
from core.db_models import Enrollment, Student, User, UserNotification, db
from tests.helpers.prod_parity import (
    apply_prod_feature_flags_app,
    apply_prod_feature_flags_env,
)

ROOT = Path(__file__).resolve().parent.parent

ACTIVE_CLEAN_TEMPLATES = [
    "templates/main/groups.html",
    "templates/main/teacher_analytics.html",
    "templates/reminders.html",
    "templates/billing_subscriptions.html",
    "templates/course_lesson_form.html",
    "templates/course_templates.html",
    "templates/template_form.html",
    "templates/results.html",
    "templates/user_profile.html",
    "templates/user_profile_creator_v2.html",
]

NATIVE_DIALOG_RE = re.compile(r"(?<![.\w])(alert|confirm|prompt)\s*\(")


def _make_app(tmp_path, monkeypatch):
    apply_prod_feature_flags_env(monkeypatch)
    db_file = tmp_path / "motion_v3410.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-v3410")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("SKIP_DB_INIT", "1")
    monkeypatch.setenv("SANDBOX_MODE", "0")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("APP_ENV_MODE", "local")

    app = create_app()
    apply_prod_feature_flags_app(app)
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    with app.app_context():
        db.create_all()
    return app


def _login(client, user_id: int, session_version: int = 0):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True
        sess["session_version"] = session_version


def _seed(app):
    with app.app_context():
        creator = User(username="creator_341", role="creator", email="c@341.test", full_name="Creator 341", is_active=True)
        creator.set_password("StrongPass123!")
        teacher = User(username="teacher_341", role="tutor", email="t@341.test", full_name="Teacher 341", is_active=True)
        teacher.set_password("StrongPass123!")
        student = User(username="student_341", role="student", email="s@341.test", full_name="Student 341", is_active=True)
        student.set_password("StrongPass123!")
        parent = User(username="parent_341", role="parent", email="p@341.test", full_name="Parent 341", is_active=True)
        parent.set_password("StrongPass123!")
        db.session.add_all([creator, teacher, student, parent])
        db.session.flush()

        st_row = Student(user_id=student.id, name="Student 341", mentor_id=teacher.id, lessons_balance=4, is_active=True)
        enr = Enrollment(student_id=student.id, tutor_id=teacher.id, subject="inf", status="active")
        n1 = UserNotification(user_id=student.id, kind="generic", title="Тест 1", body="Проверка", is_read=False)
        n2 = UserNotification(user_id=student.id, kind="generic", title="Тест 2", body="Второе", is_read=False)
        n3 = UserNotification(user_id=teacher.id, kind="generic", title="Чужое", body="Не должно течь", is_read=False)
        db.session.add_all([st_row, enr, n1, n2, n3])
        db.session.commit()
        return {
            "creator_id": creator.id,
            "teacher_id": teacher.id,
            "student_id": student.id,
            "parent_id": parent.id,
            "n1_id": n1.notification_id,
            "n2_id": n2.notification_id,
        }


def test_boo_motion_js_syntax_and_assets():
    js_path = ROOT / "static/js/boo-motion.js"
    css_path = ROOT / "static/css/boo-live.css"
    assets_path = ROOT / "templates/sandbox/components/_boo_live_assets.html"
    assert js_path.exists()
    res = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True)
    assert res.returncode == 0, f"node --check failed: {res.stderr}"

    css_txt = css_path.read_text(encoding="utf-8")
    assert ".boo-nav-progress" in css_txt
    assert ".boo-bell-popover" in css_txt
    assert "prefers-reduced-motion" in css_txt

    assets_txt = assets_path.read_text(encoding="utf-8")
    assert "js/boo-motion.js" in assets_txt


def test_pages_include_motion_and_bell_with_prod_parity(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    ids = _seed(app)

    # Student dashboard (light shell with bell + motion)
    sc = app.test_client()
    _login(sc, ids["student_id"])
    r = sc.get("/dashboard")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "boo-motion.js" in html
    assert "boo-notif-bell-btn" in html
    assert "data-boo-live-notif-badge" in html

    # Teacher dashboard (light shell with bell + motion)
    tc = app.test_client()
    _login(tc, ids["teacher_id"])
    r = tc.get("/dashboard")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "boo-motion.js" in html
    assert "boo-notif-bell-btn" in html

    # Parent dashboard (light shell with motion)
    pc = app.test_client()
    _login(pc, ids["parent_id"])
    r = pc.get("/parents/dashboard")
    assert r.status_code == 200
    assert "boo-motion.js" in r.get_data(as_text=True)

    # Admin users & QA dashboard (dark admin shell, motion present, JS syntax valid)
    ac = app.test_client()
    _login(ac, ids["creator_id"])
    for url in ("/admin/users", "/admin/testers"):
        ar = ac.get(url)
        assert ar.status_code == 200, f"{url} returned {ar.status_code}"
        ahtml = ar.get_data(as_text=True)
        assert "boo-motion.js" in ahtml
        # Ensure all inline script blocks parse cleanly in node
        scripts = re.findall(r"<script(?![^>]*src=)(?![^>]*type=['\"]application/json['\"])[^>]*>([\s\S]*?)</script>", ahtml)
        assert scripts, f"No inline scripts found on {url}"
        for idx, body in enumerate(scripts):
            if not body.strip():
                continue
            chk = subprocess.run(["node", "--check"], input=body, capture_output=True, text=True)
            assert chk.returncode == 0, f"Inline JS syntax error on {url} script#{idx}: {chk.stderr}"


def test_notifications_recent_and_mark_read_json(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    ids = _seed(app)
    sc = app.test_client()
    _login(sc, ids["student_id"])

    r = sc.get("/notifications/recent?limit=10")
    assert r.status_code == 200
    data = r.get_json()
    assert data["success"] is True
    assert data["unread_count"] == 2
    assert len(data["items"]) == 2
    assert all(it["title"] != "Чужое" for it in data["items"])

    r1 = sc.post(f"/notifications/{ids['n1_id']}/read", headers={"X-Requested-With": "XMLHttpRequest"})
    assert r1.status_code == 200
    assert r1.get_json()["unread_count"] == 1

    r2 = sc.post("/notifications/read-all", headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})
    assert r2.status_code == 200
    d2 = r2.get_json()
    assert d2["success"] is True
    assert d2["unread_count"] == 0
    assert d2["updated"] == 1


def test_smooth_refresh_fixes_in_admin_templates():
    qa_txt = (ROOT / "templates/sandbox/admin/qa_dashboard.html").read_text(encoding="utf-8")
    assert "if (!resp.ok || resp.redirected) return;" in qa_txt
    assert "b.dataset.queueKind === activeQueueKind" in qa_txt
    assert "querySelectorAll('.qa-kpi')" in qa_txt
    assert "querySelector('.qa-heatmap-grid')" in qa_txt

    users_txt = (ROOT / "templates/sandbox/admin/users.html").read_text(encoding="utf-8")
    assert "if (!resp.ok || resp.redirected) return;" in users_txt
    assert "dataset.roleBtn" in users_txt
    assert "dataset.role || 'all'" not in users_txt
    assert "aria-selected" in users_txt


def test_active_templates_zero_native_dialogs_and_emojis():
    for rel in ACTIVE_CLEAN_TEMPLATES:
        txt = (ROOT / rel).read_text(encoding="utf-8")
        hits = NATIVE_DIALOG_RE.findall(txt)
        assert not hits, f"Native dialog(s) left in {rel}: {hits}"

    analytics_txt = (ROOT / "templates/main/teacher_analytics.html").read_text(encoding="utf-8")
    assert "🚀" not in analytics_txt
    assert "⚠️" not in analytics_txt

    ld_txt = (ROOT / "templates/sandbox/layout_dashboard.html").read_text(encoding="utf-8")
    assert "✨" not in ld_txt
