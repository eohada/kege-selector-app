"""Strict tests for QA Sandbox infrastructure v3.32.2."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from core.db_models import (
    Answer,
    Assignment,
    AssignmentTask,
    BugReport,
    Lesson,
    ReferralCode,
    Student,
    Submission,
    Tasks,
    TelegramDelivery,
    TestCase,
    User,
    db,
)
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
    expected_version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert get_app_version() == expected_version
    sidebar = (ROOT / "templates" / "admin" / "layout_admin_v2.html").read_text(encoding="utf-8")
    assert "v3.24.0" not in sidebar
    assert "app_version" in sidebar
    qa_tpl = (ROOT / "templates" / "sandbox" / "admin" / "qa_dashboard.html").read_text(encoding="utf-8")
    assert "Быстрый вход по ролям" not in qa_tpl
    assert "#0b0f19" not in qa_tpl
    assert "var(--adm-surface)" in qa_tpl
    assert "toggleImpersonationModal" in qa_tpl


def test_handoff_token_valid_expired_and_tampered():
    secret = "test-handoff-secret-3322"
    tok = create_handoff_token(
        user_id=42, username="qa_tester", role="tester",
        target_env="sandbox", ttl_seconds=60, secret=secret,
    )
    payload, err = verify_handoff_token(tok, expected_env="sandbox", secret=secret)
    assert err is None and payload is not None and payload["usr"] == "qa_tester"
    assert verify_handoff_token(tok, expected_env="prod", secret=secret)[1] == "wrong_target_env"
    body, _ = tok.split(".", 1)
    assert verify_handoff_token(f"{body}.invalid_sig", expected_env="sandbox", secret=secret)[1] == "invalid_signature"
    with patch("app.qa.sandbox_mode.time.time", return_value=9999999999):
        assert verify_handoff_token(tok, expected_env="sandbox", secret=secret)[1] == "token_expired"


def test_bridge_signature_verification():
    body = json.dumps({"op": "create_test_case", "title": "x"}).encode("utf-8")
    ts, sig = sign_bridge_request(body, secret="bridge-secret")
    assert verify_bridge_signature(body, ts, sig, secret="bridge-secret") is True
    assert verify_bridge_signature(body + b" ", ts, sig, secret="bridge-secret") is False


def test_sandbox_telegram_interception_all_direct_channels(monkeypatch):
    monkeypatch.setenv("SANDBOX_MODE", "1")
    clear_sandbox_tg_messages()
    with patch("app.utils.tg_notifier.requests.post") as m1, patch(
        "app.services.telegram_notifications.requests.post"
    ) as m2, patch("app.telegram.notifications.urllib.request.build_opener") as m3:
        from app.utils.tg_notifier import send_tg_message
        from app.services.telegram_notifications import send_telegram_message
        from app.telegram.notifications import _tg_post

        assert send_tg_message(123456, "Hello tg_notifier") is True
        assert send_telegram_message(123456, "<b>Hello svc</b>") is True
        assert _tg_post("sendMessage", {"chat_id": 123456, "text": "Hello _tg_post"}).get("sandbox_intercepted") is True
        m1.assert_not_called()
        m2.assert_not_called()
        m3.assert_not_called()


def test_sandbox_v3322_pool_queue_urls_timetravel_and_tasks(tmp_path, monkeypatch):
    monkeypatch.setenv("SANDBOX_MODE", "1")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("APP_URL", "https://sandbox.boostudy.ru")
    monkeypatch.setenv("TESTING", "1")
    db_file = tmp_path / "sandbox_v3322.sqlite3"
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
        creator = User(
            username="creator",
            email="creator@sandbox.boostudy.local",
            password_hash=generate_password_hash("CreatorPass!1"),
            role="creator",
            is_active=True,
        )
        db.session.add(creator)
        db.session.commit()

        seed = seed_sandbox_baseline()
        assert seed["count"] == 15
        assert Student.query.filter(Student.is_active.is_(True)).count() == 3

        # 1. Pool 3 x 5 = 15 with non-empty relations (meta_tags)
        from app.admin.impersonation_pool import list_impersonation_pool_grouped
        groups = list_impersonation_pool_grouped()
        assert len(groups) == 5
        for g in groups:
            assert len(g["items"]) == 3, f"Expected 3 items in {g['role']}, got {len(g['items'])}"
            for it in g["items"]:
                assert it.get("meta_tags"), f"Missing meta_tags on {it['username']}"

        # 2. Seeded homework "На проверке" has >= 3 real tasks & answers (NOT 0 из 0)
        review_assign = Assignment.query.filter_by(title="[SB] ДЗ: На проверке (для теста TG)").first()
        assert review_assign is not None
        assert AssignmentTask.query.filter_by(assignment_id=review_assign.assignment_id).count() >= 3
        review_sub = Submission.query.filter_by(assignment_id=review_assign.assignment_id).first()
        assert review_sub is not None
        assert Answer.query.filter_by(submission_id=review_sub.submission_id).count() >= 3

        # 3. Queue-level interception (enqueue_delivery -> sandbox_tg_outbox + status='sent')
        clear_sandbox_tg_messages()
        from app.telegram.delivery import enqueue_delivery
        s1 = User.query.filter_by(username="sb_student_1").first()
        row = enqueue_delivery(s1.id, "<b>ДЗ проверено (queue test)</b>", kind="homework_checked")
        db.session.commit()
        assert row.status == "sent"
        assert any("queue test" in m["text"] for m in list_sandbox_tg_messages(limit=10))

        # 4. Flexible Time-Travel (-45 min, +7 day, exact datetime)
        a = Assignment.query.filter(Assignment.title.like("[SB]%")).first()
        orig_dl = a.deadline if a.deadline.tzinfo else a.deadline.replace(tzinfo=timezone.utc)
        shift_sandbox_dates(entity_type="assignment", entity_id=a.assignment_id, amount=45, unit="min", direction=-1)
        db.session.refresh(a)
        dl1 = a.deadline if a.deadline.tzinfo else a.deadline.replace(tzinfo=timezone.utc)
        assert abs((orig_dl - dl1).total_seconds() - 45 * 60) < 5

        shift_sandbox_dates(entity_type="assignment", entity_id=a.assignment_id, amount=7, unit="day", direction=1)
        db.session.refresh(a)
        dl2 = a.deadline if a.deadline.tzinfo else a.deadline.replace(tzinfo=timezone.utc)
        assert abs((dl2 - dl1).total_seconds() - 7 * 86400) < 5

        target_dt = "2027-01-15T14:30"
        shift_sandbox_dates(entity_type="assignment", entity_id=a.assignment_id, set_iso=target_dt)
        db.session.refresh(a)
        assert a.deadline.strftime("%Y-%m-%dT%H:%M") == target_dt

        # 5. Zero broken links across ALL scenarios!
        client = app.test_client()
        tok = create_handoff_token(
            user_id=creator.id, username="creator", role="creator",
            target_env="sandbox", ttl_seconds=60,
        )
        assert client.get(f"/qa/handoff/consume?token={tok}", follow_redirects=False).status_code in (301, 302)

        clear_sandbox_tg_messages()
        for sc in (
            create_live_lesson_scenario(),
            create_homework_edge_cases_scenario(),
            create_pending_and_parent_scenario(),
        ):
            open_url = sc.get("open_url") or sc.get("url")
            assert open_url, f"Missing open_url in {sc}"
            r = client.get(open_url, follow_redirects=True)
            assert r.status_code == 200, f"Broken scenario URL {open_url}: HTTP {r.status_code}"

        # Check all button URLs from intercepted TG notifications
        for msg in list_sandbox_tg_messages(limit=20):
            kb = (msg.get("reply_markup") or {}).get("inline_keyboard") or []
            for kb_row in kb:
                for btn in kb_row:
                    u = btn.get("url")
                    if u and u.startswith("/"):
                        r = client.get(u, follow_redirects=True)
                        assert r.status_code == 200, f"Broken TG button URL {u}: HTTP {r.status_code}"

        # 6. 2x consecutive /qa/sandbox/reset -> both HTTP 200
        db.session.add(TestCase(title="[KEEP] Check login", area="1. Вход", status="PASSED"))
        db.session.add(BugReport(title="[KEEP] Minor typo", severity="low", status="NEW"))
        db.session.commit()
        for _ in range(2):
            rr = client.post("/qa/sandbox/reset")
            assert rr.status_code == 200, rr.get_data(as_text=True)
        assert TestCase.query.filter_by(title="[KEEP] Check login").count() == 1
        assert BugReport.query.filter_by(title="[KEEP] Minor typo").count() == 1
        assert Assignment.query.filter(Assignment.title.like("[SB]%")).count() == 2

        # 7. 2x consecutive each scenario -> ALL HTTP 200
        for sc_key in ("live_lesson", "homework_pack", "pending_and_parent"):
            for _ in range(2):
                rs = client.post(f"/qa/sandbox/scenarios/{sc_key}")
                assert rs.status_code == 200, f"{sc_key} failed: {rs.get_data(as_text=True)}"
                payload = rs.get_json()
                assert payload["success"] is True
                u = payload.get("open_url") or payload.get("url")
                assert client.get(u, follow_redirects=True).status_code == 200

        # 8. Force Mode: OFF blocks duplicate task exposure, ON allows it in SANDBOX_MODE
        from app.task_bank.exposure import TaskExposureConflict, record_task_exposure
        s1_st = Student.query.filter_by(user_id=User.query.filter_by(username="sb_student_1").first().id).first()
        used_task = AssignmentTask.query.filter_by(assignment_id=review_assign.assignment_id).first()
        used_task_id = used_task.task_id if used_task else 1
        # OFF -> blocked
        assert client.post("/qa/sandbox/force-mode", json={"enabled": False}).status_code == 200
        blocked_raised = False
        try:
            with client.application.test_request_context("/"):
                from flask import session as _s
                _s["sandbox_force_mode"] = False
                record_task_exposure(db.session, s1_st.student_id, used_task_id, context_type="assignment", context_id="999999")
        except TaskExposureConflict as exc:
            blocked_raised = True
            assert "Force Mode" in str(exc)
        assert blocked_raised is True
        # ON -> allowed in SANDBOX_MODE
        with client.application.test_request_context("/"):
            from flask import session as _s
            _s["sandbox_force_mode"] = True
            record_task_exposure(db.session, s1_st.student_id, used_task_id, context_type="assignment", context_id="999999")

        # 9. Reopen submission attempt -> IN_PROGRESS
        ra2 = Assignment.query.filter_by(title="[SB] ДЗ: На проверке (для теста TG)").first()
        rs2 = Submission.query.filter_by(assignment_id=ra2.assignment_id).first()
        r_reopen = client.post(f"/qa/sandbox/submissions/{rs2.submission_id}/reopen")
        assert r_reopen.status_code == 200
        db.session.refresh(rs2)
        assert rs2.status == "IN_PROGRESS"

        # 10. Targeted shift touches ONLY selected assignment
        other_a = Assignment.query.filter_by(title="[SB] ДЗ: Циклы и списки Python").first()
        other_before = other_a.deadline
        r_shift = client.post("/qa/sandbox/time-travel", json={
            "entity_type": "assignment", "entity_id": ra2.assignment_id,
            "amount": 5, "unit": "day", "direction": 1,
        })
        assert r_shift.status_code == 200
        db.session.refresh(other_a)
        assert other_a.deadline == other_before

        # 11. Security gates intact
        assert client.get("/internal/qa-bridge/data").status_code == 403
        assert client.get("/qa/handoff/consume?token=bad.sig").status_code == 403
