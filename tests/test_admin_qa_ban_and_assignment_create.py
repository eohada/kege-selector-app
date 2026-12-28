"""Tests for v3.31.0: admin balance/@@, safe delete/reject, global ban, QA isolation, lesson picker & assignment options."""
from datetime import datetime, timedelta, timezone

from core.db_models import (
    Assignment,
    AssignmentTask,
    AuditLog,
    GroupStudent,
    Lesson,
    ReferralCode,
    ReferralUsage,
    SchoolGroup,
    Student,
    Submission,
    Tasks,
    User,
    UserConsent,
    UserProfile,
    UserSubscription,
    db,
)


def _make_test_app():
    from app import create_app

    app = create_app()
    app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
    )
    return app


def _login_client(client, user_id: int, qa_mode: str | None = None):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True
        if qa_mode is not None:
            sess["creator_qa_visibility_mode"] = qa_mode


def test_admin_drawer_canonical_balance_and_no_double_at():
    """Admin user inspector shows Student.lessons_balance & completed count, and never outputs @@handle."""
    app = _make_test_app()
    with app.app_context():
        db.create_all()
        admin = User(username="adm_v331", email="adm331@test.local", role="creator", is_active=True)
        admin.set_password("TestPass123!")
        stu_user = User(username="yara_v331", email="yara331@test.local", role="student", is_active=True)
        stu_user.set_password("TestPass123!")
        db.session.add_all([admin, stu_user])
        db.session.flush()

        prof = UserProfile(
            user_id=stu_user.id,
            first_name="Яромир",
            last_name="Левадский",
            telegram_chat_id=123456789,
            telegram_id="@dabtrapp",
            telegram_notifications_enabled=True,
        )
        student = Student(name="Яромир Левадский", user_id=stu_user.id, lessons_balance=3, is_active=True)
        sub = UserSubscription(user_id=stu_user.id, status="active", lessons_remaining=0)
        db.session.add_all([prof, student, sub])
        db.session.flush()

        for i in range(2):
            db.session.add(Lesson(student_id=student.student_id, teacher_id=admin.id, status="completed", topic=f"Done {i}"))
        db.session.add(Lesson(student_id=student.student_id, teacher_id=admin.id, status="planned", topic="Future"))
        db.session.commit()

        client = app.test_client()
        _login_client(client, admin.id)
        resp = client.get(f"/admin/users/{stu_user.id}/summary")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        assert data["telegram"]["username"] == "dabtrapp"
        assert "@@" not in str(data["telegram"]["username"])
        assert data["subscriptions"]["lessons_balance"] == 3
        assert data["subscriptions"]["student_lessons_balance"] == 3
        assert data["lessons_count"] == 2
        assert data["lessons_total_count"] == 3

        page_resp = client.get("/admin/users")
        assert page_resp.status_code == 200
        assert "@@dabtrapp" not in page_resp.get_data(as_text=True)
        db.session.remove()
        db.drop_all()


def test_admin_delete_user_with_referral_code_and_reject_pending():
    """Deleting a user who owns ReferralCodes (NOT NULL creator_id) and rejecting a pending user both return 200."""
    app = _make_test_app()
    with app.app_context():
        db.create_all()
        admin = User(username="adm_del_v331", email="admdel331@test.local", role="creator", is_active=True)
        admin.set_password("TestPass123!")
        victim = User(username="victim_v331", email="victim331@test.local", role="student", is_active=True)
        victim.set_password("TestPass123!")
        invitee = User(username="invitee_v331", email="invitee331@test.local", role="student", is_active=True)
        invitee.set_password("TestPass123!")
        pending = User(
            username="pending_v331",
            email="pending331@test.local",
            role="student",
            is_active=False,
            pending_approval=True,
        ) if hasattr(User, "pending_approval") else User(
            username="pending_v331",
            email="pending331@test.local",
            role="student",
            is_active=False,
        )
        pending.set_password("TestPass123!")
        db.session.add_all([admin, victim, invitee, pending])
        db.session.flush()

        ref = ReferralCode(code="REFV331", creator_id=victim.id, is_active=True)
        db.session.add(ref)
        db.session.flush()
        db.session.add(ReferralUsage(referral_code_id=ref.id, user_id=invitee.id))
        db.session.add(UserProfile(user_id=victim.id, first_name="Victim"))
        db.session.add(AuditLog(user_id=victim.id, action="login", entity="User", entity_id=victim.id, status="success"))

        # Pending user with profile, consent, and audit log (previously caused HTTP 400)
        db.session.add(UserProfile(user_id=pending.id, first_name="Pending"))
        db.session.add(UserConsent(user_id=pending.id, document_key="privacy", version="1.0"))
        db.session.add(AuditLog(user_id=pending.id, action="register", entity="User", entity_id=pending.id, status="pending"))
        db.session.commit()

        from app.auth.registration_approval import PENDING_MARKER
        pending.custom_status = PENDING_MARKER
        db.session.commit()

        client = app.test_client()
        _login_client(client, admin.id)

        del_resp = client.post(
            f"/admin/users/{victim.id}/delete",
            headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"},
        )
        assert del_resp.status_code == 200, del_resp.get_data(as_text=True)
        assert del_resp.get_json()["success"] is True
        assert db.session.get(User, victim.id) is None

        rej_resp = client.post(f"/admin/users/pending/{pending.id}/reject")
        assert rej_resp.status_code == 200, rej_resp.get_data(as_text=True)
        assert rej_resp.get_json()["ok"] is True
        assert db.session.get(User, pending.id) is None
        db.session.remove()
        db.drop_all()


def test_global_ban_and_qa_isolation_on_assignment_create():
    """Blocked users lose session access & disappear everywhere; QA users/groups/lessons are excluded in real mode."""
    app = _make_test_app()
    with app.app_context():
        db.create_all()
        creator = User(username="creator_iso", email="ciso@test.local", role="creator", is_active=True, is_qa_pool=False)
        creator.set_password("TestPass123!")
        real_u = User(username="real_stu", email="real@test.local", role="student", is_active=True, is_qa_pool=False)
        real_u.set_password("TestPass123!")
        banned_u = User(username="banned_stu", email="banned@test.local", role="student", is_active=False, is_qa_pool=False)
        banned_u.set_password("TestPass123!")
        qa_u = User(username="qa_stu", email="qa@test.local", role="student", is_active=True, is_qa_pool=True)
        qa_u.set_password("TestPass123!")
        demo_u = User(username="demo_student", email="demo@test.local", role="student", is_active=True, is_qa_pool=False, is_demo_user=False)
        demo_u.set_password("TestPass123!")
        db.session.add_all([creator, real_u, banned_u, qa_u, demo_u])
        db.session.flush()

        s_real = Student(name="Реальный Ученик", user_id=real_u.id, is_active=True)
        s_banned = Student(name="Забаненный Ученик", user_id=banned_u.id, is_active=True)
        s_qa = Student(name="Артём Соколов (QA)", user_id=qa_u.id, is_active=True)
        s_demo = Student(name="Алексей Смирнов (Демо)", user_id=demo_u.id, is_active=True)
        db.session.add_all([s_real, s_banned, s_qa, s_demo])
        db.session.flush()

        g_real = SchoolGroup(title="ЕГЭ Информатика 2026", owner_user_id=creator.id, status="active")
        g_qa = SchoolGroup(title="ЕГЭ Информатика 2026 (QA)", owner_user_id=creator.id, status="active")
        db.session.add_all([g_real, g_qa])
        db.session.flush()
        db.session.add_all([
            GroupStudent(group_id=g_real.group_id, student_id=s_real.student_id),
            GroupStudent(group_id=g_qa.group_id, student_id=s_qa.student_id),
        ])

        now = datetime.now(timezone.utc)
        l_real_done = Lesson(student_id=s_real.student_id, teacher_id=creator.id, status="completed", topic="Реальный урок", lesson_date=now - timedelta(days=1))
        l_banned = Lesson(student_id=s_banned.student_id, teacher_id=creator.id, status="completed", topic="Урок забаненного", lesson_date=now - timedelta(days=1))
        l_qa = Lesson(student_id=s_qa.student_id, teacher_id=creator.id, status="completed", topic="QA урок", lesson_date=now - timedelta(days=1))
        l_demo = Lesson(student_id=s_demo.student_id, teacher_id=None, status="completed", topic="Демо урок 630", lesson_date=now - timedelta(days=1))
        db.session.add_all([l_real_done, l_banned, l_qa, l_demo])
        db.session.commit()

        # 1. Blocked user cookie is rejected by load_user
        banned_client = app.test_client()
        _login_client(banned_client, banned_u.id)
        r_banned = banned_client.get("/assignments/create", follow_redirects=False)
        assert r_banned.status_code in (302, 401, 403)

        # 2. Real mode on /assignments/create hides QA, Demo & banned students, QA groups, QA, Demo & banned lessons
        import json as _json, re as _re
        c = app.test_client()
        _login_client(c, creator.id, qa_mode="real")
        raw_html = c.get("/assignments/create").get_data(as_text=True)
        html = _re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), raw_html)
        assert "Реальный Ученик" in html
        assert "Реальный урок" in html
        assert "Забаненный Ученик" not in html
        assert "Урок забаненного" not in html
        assert "Артём Соколов (QA)" not in html
        assert "Алексей Смирнов (Демо)" not in html
        assert "Демо урок 630" not in html
        assert "ЕГЭ Информатика 2026 (QA)" not in html
        assert "QA урок" not in html
        assert "assignment-lesson-picker-btn" in html
        assert "Проведённые" in html
        assert "Запланированные" in html
        assert "Без привязки" in html

        # 3. Admin can still see banned user under status=blocked
        adm_html = c.get("/admin/users?is_active=false").get_data(as_text=True)
        assert "banned_stu" in adm_html

        db.session.remove()
        db.drop_all()


def test_assignment_no_deadline_and_hide_before_start():
    """no_deadline stores deadline=None; hide_before_start hides task text until student clicks Start."""
    app = _make_test_app()
    with app.app_context():
        db.create_all()
        creator = User(username="creator_opt", email="copt@test.local", role="creator", is_active=True)
        creator.set_password("TestPass123!")
        stu_u = User(username="stu_opt", email="sopt@test.local", role="student", is_active=True)
        stu_u.set_password("TestPass123!")
        db.session.add_all([creator, stu_u])
        db.session.flush()

        student = Student(name="Ученик Опций", user_id=stu_u.id, is_active=True)
        task = Tasks(
            task_number=1,
            content_html="<p>СЕКРЕТНЫЙ_ТЕКСТ_ЗАДАНИЯ_XYZ</p>",
            answer="42",
            is_active=True,
        )
        db.session.add_all([student, task])
        db.session.flush()

        asgn = Assignment(
            title="Работа с двумя опциями",
            assignment_type="homework",
            deadline=None,
            hard_deadline=False,
            hide_before_start=True,
            created_by_id=creator.id,
            is_active=True,
        )
        db.session.add(asgn)
        db.session.flush()
        at = AssignmentTask(assignment_id=asgn.assignment_id, task_id=task.task_id, order_index=0, max_score=1)
        sub = Submission(assignment_id=asgn.assignment_id, student_id=student.student_id, status="ASSIGNED")
        db.session.add_all([at, sub])
        db.session.commit()

        sc = app.test_client()
        _login_client(sc, stu_u.id)

        # Before start: secret task text is NOT in rendered HTML
        before_html = sc.get(f"/submissions/{sub.submission_id}").get_data(as_text=True)
        assert "СЕКРЕТНЫЙ_ТЕКСТ_ЗАДАНИЯ_XYZ" not in before_html
        assert "Начать выполнение работы" in before_html
        assert "🚀" not in before_html

        # Click Start -> task text appears (either inline or via redirect to canonical workspace)
        start_resp = sc.post(f"/submissions/{sub.submission_id}/start")
        assert start_resp.status_code == 200
        after_resp = sc.get(f"/submissions/{sub.submission_id}", follow_redirects=True)
        assert after_resp.status_code == 200
        assert "СЕКРЕТНЫЙ_ТЕКСТ_ЗАДАНИЯ_XYZ" in after_resp.get_data(as_text=True)

        # Direct task_workspace access before start redirects back to submission view
        sub2 = Submission(assignment_id=asgn.assignment_id, student_id=student.student_id, status="ASSIGNED")
        db.session.add(sub2)
        db.session.commit()
        ws_resp = sc.get(
            f"/task-workspace/?context_type=submission_task&context_id={sub2.submission_id}&assignment_task_id={at.assignment_task_id}",
            follow_redirects=False,
        )
        assert ws_resp.status_code == 302
        assert f"/submissions/{sub2.submission_id}" in (ws_resp.headers.get("Location") or "")

        db.session.remove()
        db.drop_all()
