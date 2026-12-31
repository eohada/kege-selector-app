"""Tests for v3.18.0: TG homework notifications, honest daily digest, registration approval queue."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest


def _make_app():
    from app import create_app

    app = create_app()
    app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
    )
    return app


def test_teacher_submitted_not_invalidated_by_autograde_and_shows_summary():
    from app.models import Assignment, Student, Submission, TelegramDelivery, User, UserProfile, db
    from app.telegram.delivery import validate_delivery_freshness, enqueue_delivery
    from app.telegram.notification_templates import render_telegram_notification

    app = _make_app()
    with app.app_context():
        db.create_all()
        teacher = User(username="tch_n1", email="t@n.local", password_hash="x", role="creator", is_active=True)
        stud_u = User(username="stu_n1", email="s@n.local", password_hash="x", role="student", is_active=True)
        db.session.add_all([teacher, stud_u])
        db.session.flush()
        db.session.add(UserProfile(user_id=teacher.id, telegram_chat_id=10001, telegram_notifications_enabled=True, tg_notify_homework_submitted=True))
        student = Student(name="Яромир", user_id=stud_u.id, is_active=True)
        db.session.add(student)
        db.session.flush()
        asg = Assignment(title="ЕГЭ №6 + №10", assignment_type="homework", created_by_id=teacher.id, is_active=True)
        db.session.add(asg)
        db.session.flush()
        now = datetime.now(timezone.utc)
        sub = Submission(
            assignment_id=asg.assignment_id,
            student_id=student.student_id,
            status="GRADED",  # auto-graded on submit
            submitted_at=now.replace(tzinfo=None),
            graded_at=now.replace(tzinfo=None),
            results_published_at=None,  # NOT published by teacher yet!
        )
        db.session.add(sub)
        db.session.commit()

        meta = {
            "submission_id": sub.submission_id,
            "assignment_id": asg.assignment_id,
            "student_id": student.student_id,
            "student_user_id": stud_u.id,
            "student_name": "Яромир",
            "assignment_title": asg.title,
            "submitted_at": now.isoformat(),
            "auto_check_summary": "Автопроверка: 7/11 верно, 4 требуют внимания",
            "recipient_role": "teacher",
        }
        text, markup = render_telegram_notification(
            user_id=teacher.id,
            kind="teacher_homework_submitted",
            title="Ученик сдал работу",
            body="Яромир сдал работу",
            link_url="https://boostudy.ru/submissions/1/grade",
            meta=meta,
        )
        assert "Автопроверка: 7/11 верно, 4 требуют внимания" in text
        assert markup is not None

        row = enqueue_delivery(
            teacher.id, text, kind="teacher_homework_submitted", reply_markup=markup, meta=meta
        )
        db.session.commit()

        ok, reason = validate_delivery_freshness(row)
        assert ok is True, f"Should NOT be invalidated on auto-grade: {reason}"
        assert reason is None

        # Once teacher manually publishes results, old pending alert MAY be invalidated
        sub.results_published_at = now.replace(tzinfo=None)
        db.session.commit()
        ok2, reason2 = validate_delivery_freshness(row)
        assert ok2 is False
        assert reason2 == "submission_already_graded"


def test_student_return_for_revision_detailed_unique_and_valid():
    from app.models import Assignment, Student, Submission, TelegramDelivery, User, UserProfile, db
    from app.notifications.service import notify_user
    from app.telegram.delivery import validate_delivery_freshness

    app = _make_app()
    with app.app_context():
        db.create_all()
        teacher = User(username="tch_r1", email="tr@n.local", password_hash="x", role="tutor", is_active=True)
        stud_u = User(username="stu_r1", email="sr@n.local", password_hash="x", role="student", is_active=True)
        db.session.add_all([teacher, stud_u])
        db.session.flush()
        db.session.add(UserProfile(user_id=stud_u.id, telegram_chat_id=20002, telegram_notifications_enabled=True, tg_notify_homework_returned=True))
        student = Student(name="Вика", user_id=stud_u.id, is_active=True)
        db.session.add(student)
        db.session.flush()
        asg = Assignment(title="Разбор графов", assignment_type="homework", created_by_id=teacher.id, is_active=True)
        db.session.add(asg)
        db.session.flush()
        sub = Submission(
            assignment_id=asg.assignment_id,
            student_id=student.student_id,
            status="RETURNED",
            total_score=5,
            max_score=8,
            teacher_feedback="Перепроверь граничные условия",
        )
        db.session.add(sub)
        db.session.commit()

        meta_1 = {
            "submission_id": sub.submission_id,
            "assignment_id": asg.assignment_id,
            "assignment_title": asg.title,
            "student_user_id": stud_u.id,
            "score": 5,
            "max_score": 8,
            "teacher_comment": "Перепроверь граничные условия",
            "returned_tasks": [
                {"position": 1, "score": 0, "max_score": 1, "comment": "Неверный знак"},
                {"position": 6, "score": 0, "max_score": 1, "comment": "Забыт шаг цикла"},
            ],
            "returned_at": "2026-12-25T16:00:00+00:00",
            "status": "RETURNED",
            "recipient_role": "student",
        }
        notify_user(
            stud_u.id,
            kind="assignment_returned",
            title="Работа возвращена на доработку",
            body="Перепроверь граничные условия",
            link_url="https://boostudy.ru/submissions/1",
            meta=meta_1,
        )
        db.session.commit()

        # Repeat return with updated timestamp MUST create a second delivery (not deduped!)
        meta_2 = {**meta_1, "returned_at": "2026-12-25T16:05:00+00:00"}
        notify_user(
            stud_u.id,
            kind="assignment_returned",
            title="Работа возвращена на доработку",
            body="Перепроверь граничные условия",
            link_url="https://boostudy.ru/submissions/1",
            meta=meta_2,
        )
        db.session.commit()

        deliveries = TelegramDelivery.query.filter_by(user_id=stud_u.id).order_by(TelegramDelivery.delivery_id.asc()).all()
        assert len(deliveries) == 2
        assert deliveries[0].dedupe_key != deliveries[1].dedupe_key

        txt = deliveries[0].payload["text"]
        assert "Разбор графов" in txt
        assert "5 / 8" in txt
        assert "Задание 1 (0/1)" in txt
        assert "Неверный знак" in txt
        assert "Задание 6 (0/1)" in txt
        assert "Забыт шаг цикла" in txt
        assert "Перепроверь граничные условия" in txt

        ok, reason = validate_delivery_freshness(deliveries[0])
        assert ok is True, f"Returned notification must never be invalidated: {reason}"

        # Parent view must NOT leak private comments
        from app.telegram.notification_templates import render_telegram_notification
        parent_text, _ = render_telegram_notification(
            user_id=999,
            kind="assignment_returned",
            title="Работа возвращена на доработку",
            body=None,
            link_url="https://boostudy.ru/submissions/1",
            meta={
                "submission_id": sub.submission_id,
                "assignment_id": asg.assignment_id,
                "assignment_title": asg.title,
                "score": 5,
                "max_score": 8,
                "returned_tasks": [{"position": 1, "score": 0, "max_score": 1}],
                "recipient_role": "parent",
            },
        )
        assert "Заданий на доработку: 1" in parent_text
        assert "Неверный знак" not in parent_text
        assert "Перепроверь" not in parent_text


def test_daily_digest_uses_strict_day_window_and_real_moderation_queue():
    from app.auth.registration_approval import PENDING_MARKER
    from app.models import Assignment, Lesson, Student, Submission, TaskReview, Tasks, User, db
    from app.telegram.digests import build_digest
    from app.utils.timezone import local_day_bounds_utc, utc_now

    app = _make_app()
    with app.app_context():
        db.create_all()
        now_utc = utc_now()
        zone = "Asia/Tomsk"
        today = now_utc.astimezone(ZoneInfo(zone)).date()
        t_start, _ = local_day_bounds_utc(today, zone)
        y_start, _ = local_day_bounds_utc(today - timedelta(days=1), zone)

        creator = User(username="creator_d", email="cr@d.local", password_hash="x", role="creator", is_active=True, timezone_mode="manual", timezone_iana=zone, created_at=t_start - timedelta(days=60))
        reg_today = User(username="real_today", email="rt@d.local", password_hash="x", role="student", is_active=True, created_at=t_start + timedelta(minutes=5))
        reg_yest = User(username="real_yest", email="ry@d.local", password_hash="x", role="student", is_active=True, created_at=y_start + timedelta(hours=2))
        reg_old = User(username="real_old", email="ro@d.local", password_hash="x", role="student", is_active=True, created_at=t_start - timedelta(days=20))
        reg_qa = User(username="qa_pool_1", email="qa@d.local", password_hash="x", role="student", is_active=True, created_at=t_start + timedelta(minutes=6))
        reg_pending = User(username="pending_bot_x", email="pb@d.local", password_hash="x", role="student", is_active=False, custom_status=PENDING_MARKER, created_at=t_start + timedelta(minutes=7))
        db.session.add_all([creator, reg_today, reg_yest, reg_old, reg_qa, reg_pending])
        db.session.flush()

        st = Student(name="Уч", user_id=reg_today.id, is_active=True)
        db.session.add(st)
        db.session.flush()

        # Lessons: 1 completed today, 1 stale in_progress, 1 completed 20 days ago
        l_today = Lesson(student_id=st.student_id, teacher_id=creator.id, lesson_date=t_start + timedelta(minutes=10), duration=60, status="completed")
        l_stale = Lesson(student_id=st.student_id, teacher_id=creator.id, lesson_date=t_start - timedelta(days=1), duration=60, status="in_progress")
        l_old = Lesson(student_id=st.student_id, teacher_id=creator.id, lesson_date=t_start - timedelta(days=20), duration=60, status="completed")
        db.session.add_all([l_today, l_stale, l_old])

        # Submission submitted today
        asg = Assignment(title="HW1", assignment_type="homework", created_by_id=creator.id, is_active=True)
        db.session.add(asg)
        db.session.flush()
        db.session.add(Submission(
            assignment_id=asg.assignment_id,
            student_id=st.student_id,
            status="SUBMITTED",
            submitted_at=(t_start + timedelta(minutes=15)).replace(tzinfo=None),
        ))

        # 50 untouched tasks (NULL / 'new') + 2 real 'needs_fix' moderation tasks
        tasks = [Tasks(task_number=1, content_html=f"<p>{i}</p>", answer="1", is_active=True) for i in range(52)]
        db.session.add_all(tasks)
        db.session.flush()
        for t in tasks[:10]:
            db.session.add(TaskReview(task_id=t.task_id, status="new"))
        db.session.add(TaskReview(task_id=tasks[50].task_id, status="needs_fix"))
        db.session.add(TaskReview(task_id=tasks[51].task_id, status="fix"))
        db.session.commit()

        digest = build_digest(creator, "creator", "evening", today)
        text = digest["text"]
        assert "Регистрации: 1" in text, text
        assert "Предыдущий период: 1 регистраций" in text, text
        assert "Проведено уроков: 1" in text, text
        assert "Задач на модерации: 2" in text, text
        assert "Сдано ДЗ за день: 1 (ждут проверки: 1)" in text, text
        assert "Заявок на регистрацию: 1" in text, text


def test_registration_approval_flow_honeypot_rbac_and_bulk():
    from unittest.mock import patch

    from app.auth.registration_approval import PENDING_MARKER, is_suspicious_registration
    from app.models import User, db

    flagged, reason = is_suspicious_registration("ugsejr4gdxyiz34x2s", "x@mailinator.com")
    assert flagged is True
    assert reason
    ok_clean, _ = is_suspicious_registration("ivan_petrov", "ivan@yandex.ru")
    assert ok_clean is False

    app = _make_app()
    with app.app_context():
        db.create_all()
        creator = User(username="creator_ap", email="c@ap.local", password_hash="x", role="creator", is_active=True)
        student = User(username="normal_stud", email="ns@ap.local", password_hash="x", role="student", is_active=True)
        db.session.add_all([creator, student])
        db.session.commit()
        creator_id, student_id = creator.id, student.id

        with app.test_client() as client:
            # 1. Honeypot silently blocks bot with 0 DB rows
            r_bot = client.post("/register", data={
                "username": "spam_honeypot",
                "email": "bot@example.com",
                "password": "Password123!",
                "role": "student",
                "agree_offer": "1",
                "agree_consent": "1",
                "website": "http://evil-spam.example",
            })
            assert r_bot.status_code == 200
            assert "Заявка на регистрацию отправлена" in r_bot.get_data(as_text=True)
            assert User.query.filter_by(username="spam_honeypot").first() is None

            # 2. Normal signup goes to pending queue + notifies creator
            with patch("app.auth.registration_approval.notify_creator_new_pending_registration") as mock_alert:
                r_reg = client.post("/register", data={
                    "username": "ugsejr4gdxyiz34x2s",
                    "email": "bot2@mailinator.com",
                    "password": "Password123!",
                    "role": "student",
                    "agree_offer": "1",
                    "agree_consent": "1",
                })
                assert r_reg.status_code == 200
                assert "Заявка на регистрацию отправлена" in r_reg.get_data(as_text=True)
                mock_alert.assert_called_once()

            pending_u = User.query.filter_by(username="ugsejr4gdxyiz34x2s").first()
            assert pending_u is not None
            assert pending_u.is_active is False
            assert pending_u.custom_status == PENDING_MARKER
            pending_id = pending_u.id

            # 3. Login before approval shows soft waiting message
            r_login = client.post("/login", data={"username": "ugsejr4gdxyiz34x2s", "password": "Password123!"}, follow_redirects=True)
            assert "на рассмотрении" in r_login.get_data(as_text=True)

            # 4. RBAC: regular student blocked from admin pending endpoints
            with client.session_transaction() as sess:
                sess["_user_id"] = str(student_id)
                sess["_fresh"] = True
            assert client.post(f"/admin/users/pending/{pending_id}/approve").status_code == 403
            assert client.post(f"/admin/users/pending/{pending_id}/reject").status_code == 403
            assert client.post("/admin/users/pending/bulk", json={"action": "approve", "user_ids": [pending_id]}).status_code == 403
            assert client.post("/admin/users/settings/registration-approval", json={"enabled": False}).status_code == 403

            # 5. Creator views /admin/users?tab=pending -> sees suspicious badge
            with client.session_transaction() as sess:
                sess["_user_id"] = str(creator_id)
                sess["_fresh"] = True
            r_page = client.get("/admin/users?tab=pending")
            assert r_page.status_code == 200
            html = r_page.get_data(as_text=True)
            assert "ugsejr4gdxyiz34x2s" in html
            assert "Подозрительный" in html

            # 6. Approve activates user & allows login
            r_app = client.post(f"/admin/users/pending/{pending_id}/approve")
            assert r_app.status_code == 200
            refreshed = db.session.get(User, pending_id)
            assert refreshed.is_active is True
            assert refreshed.custom_status is None

            # 7. Reject deletes pending user
            rej_u = User(username="to_reject_bot", email="rj@mailinator.com", password_hash="x", role="student", is_active=False, custom_status=PENDING_MARKER)
            db.session.add(rej_u)
            db.session.commit()
            rej_id = rej_u.id
            r_rej = client.post(f"/admin/users/pending/{rej_id}/reject")
            assert r_rej.status_code == 200
            assert db.session.get(User, rej_id) is None

            # 8. Bulk approve
            b1 = User(username="bulk_p1", email="b1@example.com", password_hash="x", role="student", is_active=False, custom_status=PENDING_MARKER)
            b2 = User(username="bulk_p2", email="b2@example.com", password_hash="x", role="student", is_active=False, custom_status=PENDING_MARKER)
            db.session.add_all([b1, b2])
            db.session.commit()
            r_bulk = client.post("/admin/users/pending/bulk", json={"action": "approve", "user_ids": [b1.id, b2.id]})
            assert r_bulk.status_code == 200
            assert r_bulk.get_json()["count"] == 2
            db.session.expire_all()
            assert db.session.get(User, b1.id).is_active is True
            assert db.session.get(User, b2.id).is_active is True


@pytest.mark.live_infra
def test_playwright_admin_users_pending_tab_light_and_dark():
    pw = pytest.importorskip("playwright.sync_api")
    from app.auth.registration_approval import PENDING_MARKER
    from app.models import User, db

    app = _make_app()
    with app.app_context():
        db.create_all()
        creator = User(username="creator_pw", email="cpw@t.local", password_hash="x", role="creator", is_active=True)
        pending = User(username="ugsejr4gdxyiz34x2s", email="spam@mailinator.com", password_hash="x", role="student", is_active=False, custom_status=PENDING_MARKER)
        db.session.add_all([creator, pending])
        db.session.commit()
        creator_id = creator.id

        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess["_user_id"] = str(creator_id)
                sess["_fresh"] = True
            html = client.get("/admin/users?tab=pending").get_data(as_text=True)

    page_errors = []
    console_errors = []
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.set_content(html, wait_until="domcontentloaded")
        for theme in ("light", "dark"):
            page.evaluate(f"document.documentElement.setAttribute('data-theme', '{theme}')")
            overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
            assert overflow is False, f"Horizontal overflow in {theme} theme"
            visible = page.locator("#pending-registrations-section").is_visible()
            assert visible is True
            assert "ugsejr4gdxyiz34x2s" in page.content()
        browser.close()

    assert page_errors == []
    assert console_errors == []
