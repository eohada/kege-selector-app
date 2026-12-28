"""Tests for QA Sandbox infrastructure v3.32.0."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from werkzeug.security import generate_password_hash

from core.db_models import Assignment, BugReport, FamilyTie, Lesson, ReferralCode, Student, TestCase, User, db
from app.qa.sandbox_mode import (
    clear_sandbox_tg_messages,
    create_handoff_token,
    get_app_version,
    is_sandbox_god_mode,
    list_sandbox_tg_messages,
    sign_bridge_request,
    verify_bridge_signature,
    verify_handoff_token,
)
from app.qa.sandbox_scenarios import (
    create_homework_edge_cases_scenario,
    create_live_lesson_scenario,
    create_pending_and_parent_scenario,
    reset_sandbox_data,
    seed_sandbox_baseline,
    shift_sandbox_dates,
)

ROOT = Path(__file__).resolve().parents[1]


def test_version_file_and_sidebar_no_hardcoded_v324():
    assert get_app_version() == "3.32.1"
    sidebar = (ROOT / "templates" / "admin" / "layout_admin_v2.html").read_text(encoding="utf-8")
    assert "v3.24.0" not in sidebar
    assert "app_version" in sidebar
    qa_tpl = (ROOT / "templates" / "sandbox" / "admin" / "qa_dashboard.html").read_text(encoding="utf-8")
    # Ensure duplicate Quick Login block is removed and native CSS vars are used (light+dark parity)
    assert "Быстрый вход по ролям" not in qa_tpl
    assert "#0b0f19" not in qa_tpl
    assert "var(--adm-surface)" in qa_tpl
    assert "toggleImpersonationModal" in qa_tpl


def test_handoff_token_valid_expired_and_tampered():
    secret = "test-handoff-secret-3320"
    tok = create_handoff_token(
        user_id=42,
        username="qa_tester",
        role="tester",
        target_env="sandbox",
        ttl_seconds=60,
        secret=secret,
    )
    payload, err = verify_handoff_token(tok, expected_env="sandbox", secret=secret)
    assert err is None
    assert payload is not None
    assert payload["usr"] == "qa_tester"
    assert payload["tgt"] == "sandbox"

    # Wrong target env
    _, err_env = verify_handoff_token(tok, expected_env="prod", secret=secret)
    assert err_env == "wrong_target_env"

    # Tampered signature
    body, _ = tok.split(".", 1)
    _, err_sig = verify_handoff_token(f"{body}.invalid_sig", expected_env="sandbox", secret=secret)
    assert err_sig == "invalid_signature"

    # Expired token
    old_tok = create_handoff_token(
        user_id=42,
        username="qa_tester",
        role="tester",
        target_env="sandbox",
        ttl_seconds=1,
        secret=secret,
    )
    with patch("app.qa.sandbox_mode.time.time", return_value=9999999999):
        _, err_exp = verify_handoff_token(old_tok, expected_env="sandbox", secret=secret)
        assert err_exp == "token_expired"


def test_bridge_signature_verification():
    body = json.dumps({"op": "create_test_case", "title": "x"}).encode("utf-8")
    ts, sig = sign_bridge_request(body, secret="bridge-secret")
    assert verify_bridge_signature(body, ts, sig, secret="bridge-secret") is True
    assert verify_bridge_signature(body + b" ", ts, sig, secret="bridge-secret") is False
    assert verify_bridge_signature(body, ts, "bad-sig", secret="bridge-secret") is False


def test_sandbox_telegram_interception_no_real_http(monkeypatch):
    monkeypatch.setenv("SANDBOX_MODE", "1")
    clear_sandbox_tg_messages()

    with patch("app.utils.tg_notifier.requests.post") as mock_req, patch(
        "app.services.telegram_notifications.requests.post"
    ) as mock_svc, patch("app.telegram.notifications.urllib.request.build_opener") as mock_urllib:
        from app.utils.tg_notifier import send_tg_message
        from app.services.telegram_notifications import send_telegram_message
        from app.telegram.notifications import _tg_post

        assert send_tg_message(123456, "Hello tg_notifier") is True
        assert send_telegram_message(123456, "<b>Hello svc</b>") is True
        res = _tg_post("sendMessage", {"chat_id": 123456, "text": "Hello _tg_post"})
        assert res and res.get("sandbox_intercepted") is True

        mock_req.assert_not_called()
        mock_svc.assert_not_called()
        mock_urllib.assert_not_called()

    items = list_sandbox_tg_messages(limit=10)
    assert len(items) >= 3
    texts = [m["text"] for m in items]
    assert any("Hello tg_notifier" in t for t in texts)
    assert any("Hello svc" in t for t in texts)
    assert any("Hello _tg_post" in t for t in texts)


def test_sandbox_scenarios_time_travel_and_reset(tmp_path, monkeypatch):
    monkeypatch.setenv("SANDBOX_MODE", "1")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("APP_URL", "https://sandbox.boostudy.ru")
    monkeypatch.setenv("TESTING", "1")
    db_file = tmp_path / "sandbox_test.sqlite3"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")

    from app import create_app

    app = create_app()
    app.config.update(
        TESTING=True,
        SANDBOX_MODE=True,
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{db_file}",
        WTF_CSRF_ENABLED=False,
    )

    with app.app_context():
        db.create_all()
        # Verify rich baseline data: 3 students with telegram_chat_id + linked to creator/sb_teacher
        seed = seed_sandbox_baseline()
        assert "sb_teacher" in seed["accounts"]
        assert "sb_student_1" in seed["accounts"]
        assert "sb_student_2" in seed["accounts"]
        assert "sb_student_3" in seed["accounts"]
        assert Student.query.filter(Student.is_active.is_(True)).count() >= 3
        s1_user = User.query.filter_by(username="sb_student_1").first()
        assert s1_user and s1_user.telegram_chat_id is not None

        # Alt+I impersonation pool must be non-empty in SANDBOX_MODE
        from app.admin.impersonation_pool import list_impersonation_pool_grouped
        groups = list_impersonation_pool_grouped()
        total_pool = sum(len(g["items"]) for g in groups)
        assert total_pool >= 6

        # Reset must preserve baseline students/lessons while clearing extra scenarios & TG outbox
        # Create a QA TestCase & BugReport that must survive reset
        tc = TestCase(title="[KEEP] Check login", area="1. Вход", status="PASSED")
        br = BugReport(title="[KEEP] Minor typo", severity="low", status="NEW")
        db.session.add_all([tc, br])
        db.session.commit()

        # Run all 3 scenarios
        live = create_live_lesson_scenario()
        assert live["lesson_id"] > 0
        assert Lesson.query.filter_by(lesson_id=live["lesson_id"]).first() is not None

        hw = create_homework_edge_cases_scenario()
        assert hw["count"] == 5
        assert Assignment.query.filter(Assignment.title.like("[SB]%")).count() == 7

        pp = create_pending_and_parent_scenario()
        assert User.query.filter_by(username=pp["pending_username"]).first() is not None
        assert ReferralCode.query.filter_by(code=pp["referral_code"]).first() is not None

        # Time-travel overdue_now
        tt = shift_sandbox_dates("overdue_now")
        assert tt["updated_assignments"] >= 1
        a = Assignment.query.filter(Assignment.title.like("[SB]%")).first()
        dl = a.deadline if a.deadline.tzinfo else a.deadline.replace(tzinfo=timezone.utc)
        assert dl < datetime.now(timezone.utc)

        # God-Mode check for tester
        tester = User(
            username="sb_tester_god",
            email="sb_tester_god@sandbox.boostudy.local",
            password_hash=generate_password_hash("x"),
            role="tester",
            is_active=True,
        )
        db.session.add(tester)
        db.session.commit()
        assert is_sandbox_god_mode(tester) is True

        # Reset must wipe extra [SB] scenarios & TG outbox, restore clean 2 baseline assignments, and keep QA records
        reset_res = reset_sandbox_data()
        assert reset_res["deleted"]["assignments"] >= 5
        assert Assignment.query.filter(Assignment.title.like("[SB]%")).count() == 2
        assert TestCase.query.filter_by(title="[KEEP] Check login").count() == 1
        assert BugReport.query.filter_by(title="[KEEP] Minor typo").count() == 1

        # Test SSO handoff route & Bridge auth
        client = app.test_client()
        assert client.get("/internal/qa-bridge/data").status_code == 403
        assert client.get("/qa/handoff/consume?token=bad.sig").status_code == 403

        tok = create_handoff_token(
            user_id=999,
            username="sso_admin",
            role="admin",
            target_env="sandbox",
            ttl_seconds=60,
        )
        resp = client.get(f"/qa/handoff/consume?token={tok}", follow_redirects=False)
        assert resp.status_code in (301, 302)
        assert "/qa" in (resp.headers.get("Location") or "")
