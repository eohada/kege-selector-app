"""Regression tests for v3.43.0 audit remediation (AUD-001..AUD-010, AUD-019)."""
from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

import pytest
from jinja2 import Environment, FileSystemLoader

from tests.helpers.prod_parity import load_prod_feature_flags


def _make_app():
    for k, v in load_prod_feature_flags().items():
        os.environ[k] = str(v)
    os.environ["DATABASE_URL"] = "sqlite:///:memory:"
    os.environ["BOOSTUDY_SKIP_DATABASE_BOOTSTRAP"] = "1"
    os.environ["TESTING"] = "1"
    os.environ["SECRET_KEY"] = "audit-remediation-test-key"
    from app import create_app
    from core.db_models import db

    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    with app.app_context():
        db.create_all()
    return app


def test_aud004_all_jinja_templates_parse_cleanly():
    tpl_root = Path(__file__).resolve().parent.parent / "templates"
    env = Environment(loader=FileSystemLoader(str(tpl_root)))
    errors = []
    for p in sorted(tpl_root.rglob("*.html")):
        try:
            env.parse(p.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append((str(p.relative_to(tpl_root)), str(exc)))
    assert errors == [], f"Jinja2 syntax errors: {errors}"


def test_aud005_lesson_socket_on_connect_accepts_auth_arg():
    src = (Path(__file__).resolve().parent.parent / "app/lessons/lesson_socket.py").read_text(encoding="utf-8")
    assert "def _on_connect(auth=None):" in src


def test_aud006_email_blocked_in_sandbox_mode(monkeypatch):
    from app.utils.email import send_email

    monkeypatch.setenv("SANDBOX_MODE", "1")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USER", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    with patch("app.utils.email.smtplib.SMTP") as mock_smtp, patch("app.utils.email.smtplib.SMTP_SSL") as mock_ssl:
        ok = send_email("user@example.com", "Test", "<p>Hi</p>")
        assert ok is False
        mock_smtp.assert_not_called()
        mock_ssl.assert_not_called()


def test_aud009_zero_url_map_conflicts():
    app = _make_app()
    by_pm = defaultdict(list)
    for rule in app.url_map.iter_rules():
        for method in (rule.methods - {"HEAD", "OPTIONS"}):
            by_pm[(rule.rule, method)].append(rule.endpoint)
    conflicts = {k: v for k, v in by_pm.items() if len(set(v)) > 1}
    assert conflicts == {}, f"Conflicting (path, method) rules: {conflicts}"


def test_aud008_active_sandbox_templates_have_zero_broken_url_for():
    import re

    app = _make_app()
    endpoints = {r.endpoint for r in app.url_map.iter_rules()}
    tpl_root = Path(__file__).resolve().parent.parent / "templates/sandbox"
    url_re = re.compile(r"url_for\(\s*['\"]([^'\"\s]+)['\"]")
    broken = []
    for p in sorted(tpl_root.rglob("*.html")):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for line_no, line in enumerate(txt.splitlines(), 1):
            for m in url_re.finditer(line):
                ep = m.group(1)
                if ep.startswith("video_learning."):
                    continue  # guarded by has_endpoint(...)
                if ep not in endpoints:
                    broken.append((str(p.relative_to(tpl_root)), line_no, ep))
    assert broken == [], f"Broken url_for in templates/sandbox/: {broken}"


def test_aud001_AUD002_AUD003_idor_protection():
    from werkzeug.security import generate_password_hash
    from core.db_models import Assignment, Lesson, Student, Submission, User, db

    app = _make_app()
    with app.app_context():
        tutor1 = User(username="aud_t1", email="aud_t1@t.test", role="tutor", password_hash=generate_password_hash("x"), is_active=True)
        tutor2 = User(username="aud_t2", email="aud_t2@t.test", role="tutor", password_hash=generate_password_hash("x"), is_active=True)
        stu1_u = User(username="aud_s1", email="aud_s1@t.test", role="student", password_hash=generate_password_hash("x"), is_active=True)
        stu2_u = User(username="aud_s2", email="aud_s2@t.test", role="student", password_hash=generate_password_hash("x"), is_active=True)
        db.session.add_all([tutor1, tutor2, stu1_u, stu2_u])
        db.session.flush()

        st1 = Student(user_id=stu1_u.id, name="S1", mentor_id=tutor1.id)
        db.session.add(st1)
        db.session.flush()

        lesson = Lesson(student_id=st1.student_id, topic="Private Lesson", status="planned")
        asgn = Assignment(title="HW1", assignment_type="homework", created_by_id=tutor1.id, is_active=True)
        db.session.add_all([lesson, asgn])
        db.session.flush()

        sub = Submission(assignment_id=asgn.assignment_id, student_id=st1.student_id, status="ASSIGNED")
        db.session.add(sub)
        db.session.commit()

        lesson_id = lesson.lesson_id
        sub_id = sub.submission_id
        stu2_id = stu2_u.id
        tutor2_id = tutor2.id

    client = app.test_client()

    # AUD-001: Unrelated student cannot read /oristera/lesson/<id>/prep
    with client.session_transaction() as sess:
        sess["_user_id"] = str(stu2_id)
        sess["_fresh"] = True
    r1 = client.get(f"/oristera/lesson/{lesson_id}/prep")
    assert r1.status_code == 403

    # AUD-003: Unrelated student cannot read unknown/private Google Drive file_id
    r3 = client.get("/storage/google-drive/private_secret_file_xyz")
    assert r3.status_code == 403

    # AUD-002: Unrelated tutor cannot download another student's answer file
    with client.session_transaction() as sess:
        sess["_user_id"] = str(tutor2_id)
        sess["_fresh"] = True
    r2 = client.get(f"/answer-files/{sub_id}/secret.txt")
    assert r2.status_code == 403


def test_aud019_legal_docs_serve_inline():
    app = _make_app()
    client = app.test_client()
    for path in ("/legal/offer", "/legal/privacy"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert "inline" in (resp.headers.get("Content-Disposition") or "").lower()
