"""Tests for smart exam-number task grouping in homework notifications (v3.44.2)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.models import (
    Assignment,
    AssignmentTask,
    FamilyTie,
    Student,
    Submission,
    Tasks,
    User,
    UserNotification,
    UserProfile,
    db,
)
from app.notifications.service import (
    build_task_number_breakdown,
    build_task_number_counts,
    build_task_number_summary,
    format_assignment_tasks_summary,
    notify_student_and_parents,
)
from app.telegram.notification_templates import render_telegram_notification
from tests.helpers.prod_parity import apply_prod_feature_flags_app, apply_prod_feature_flags_env


def _mock_at(task_id: int, order_index: int, task_number):
    task = SimpleNamespace(task_id=task_id, task_number=task_number, site_task_id=f'99{task_id}')
    return SimpleNamespace(assignment_task_id=5000 + order_index, task_id=task_id, order_index=order_index, task=task)


def test_grouping_uses_exam_task_number_numeric_sort_never_ids():
    # Intentionally misleading IDs (900..910) and reverse order_index (11 before 7)
    ats = [
        *[_mock_at(900 + i, i, 11) for i in range(6)],
        *[_mock_at(910 + i, 6 + i, 7) for i in range(5)],
    ]
    multiline = format_assignment_tasks_summary(ats, compact=False)
    assert multiline == (
        "Состав работы (11 заданий):\n"
        "• Задание №7 — 5 шт.\n"
        "• Задание №11 — 6 шт."
    )
    compact = format_assignment_tasks_summary(ats, compact=True)
    assert compact == "5 заданий №7, 6 заданий №11"

    # Numeric order check: 7 must come before 11 (string sort would put '11' first)
    assert multiline.index("№7") < multiline.index("№11")
    assert compact.index("№7") < compact.index("№11")

    # Never leak DB IDs or order_index
    for bad in ("900", "910", "5000", "99900"):
        assert bad not in multiline
        assert bad not in compact


def test_declensions_and_unnumbered_tasks_last():
    # 1 task of #2, 2 tasks of #4, 5 tasks of #15, 3 unnumbered (None, 0, None)
    ats = [
        _mock_at(1001, 0, None),
        _mock_at(1002, 1, 0),
        _mock_at(1003, 2, 15),
        _mock_at(1004, 3, 15),
        _mock_at(1005, 4, 15),
        _mock_at(1006, 5, 15),
        _mock_at(1007, 6, 15),
        _mock_at(1008, 7, 4),
        _mock_at(1009, 8, 4),
        _mock_at(1010, 9, 2),
        _mock_at(1011, 10, None),
    ]
    compact = format_assignment_tasks_summary(ats, compact=True)
    assert compact == "1 задание №2, 2 задания №4, 5 заданий №15, 3 задания без номера"

    multiline = format_assignment_tasks_summary(ats, compact=False)
    lines = multiline.splitlines()
    assert lines[0] == "Состав работы (11 заданий):"
    assert lines[1] == "• Задание №2 — 1 шт."
    assert lines[2] == "• Задание №4 — 2 шт."
    assert lines[3] == "• Задание №15 — 5 шт."
    assert lines[4] == "• Без номера — 3 шт."
    assert "№0" not in multiline
    assert "1001" not in multiline

    assert format_assignment_tasks_summary([], compact=False) == "нет заданий"
    assert format_assignment_tasks_summary([], compact=True) == "нет заданий"


def test_real_student_and_parent_notifications_include_grouped_breakdown_with_deadline(tmp_path, monkeypatch):
    flags = apply_prod_feature_flags_env(monkeypatch)
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}/hw_notif_v3442.db')
    monkeypatch.setenv('FLASK_ENV', 'testing')
    monkeypatch.setenv('WTF_CSRF_ENABLED', '0')
    app = create_app()
    apply_prod_feature_flags_app(app, flags)
    app.config['TESTING'] = True

    with app.app_context():
        db.create_all()
        teacher = User(username='t_gn', email='t_gn@test.local', password_hash=generate_password_hash('Pass1234!'), role='tutor', is_active=True)
        student_u = User(username='s_gn', email='s_gn@test.local', password_hash=generate_password_hash('Pass1234!'), role='student', is_active=True)
        parent_u = User(username='p_gn', email='p_gn@test.local', password_hash=generate_password_hash('Pass1234!'), role='parent', is_active=True)
        db.session.add_all([teacher, student_u, parent_u])
        db.session.flush()

        db.session.add_all([
            UserProfile(user_id=student_u.id, first_name='Иван', last_name='Петров', telegram_chat_id=100001),
            UserProfile(user_id=parent_u.id, first_name='Ольга', last_name='Петрова', telegram_chat_id=100002),
        ])
        st = Student(user_id=student_u.id, name='Иван Петров', mentor_id=teacher.id)
        db.session.add(st)
        db.session.flush()
        db.session.add(FamilyTie(parent_id=parent_u.id, student_id=student_u.id, is_confirmed=True, access_level='full'))

        created_tasks = []
        # 5 tasks with official exam number 7, 6 tasks with official exam number 11
        for i in range(5):
            created_tasks.append(Tasks(task_number=7, content_html=f'<p>Task 7 #{i}</p>', answer='1', is_active=True, ingest_status='ready'))
        for i in range(6):
            created_tasks.append(Tasks(task_number=11, content_html=f'<p>Task 11 #{i}</p>', answer='2', is_active=True, ingest_status='ready'))
        db.session.add_all(created_tasks)
        db.session.flush()

        dl = datetime.now(timezone.utc) + timedelta(days=2)
        asgn = Assignment(title='Комбинированное ДЗ', assignment_type='homework', created_by_id=teacher.id, deadline=dl, is_active=True)
        db.session.add(asgn)
        db.session.flush()
        for idx, t in enumerate(reversed(created_tasks)):
            db.session.add(AssignmentTask(assignment_id=asgn.assignment_id, task_id=t.task_id, order_index=idx, max_score=1))
        db.session.add(Submission(assignment_id=asgn.assignment_id, student_id=st.student_id, status='ASSIGNED'))
        db.session.commit()

        task_ids = [t.task_id for t in created_tasks]
        counts, unnum = build_task_number_breakdown(task_ids)
        assert counts == {7: 5, 11: 6}
        assert unnum == 0
        assert build_task_number_counts(task_ids) == {7: 5, 11: 6}
        assert build_task_number_summary(task_ids) == "5 заданий №7, 6 заданий №11"

        notify_student_and_parents(
            st,
            kind='assignment_assigned',
            title='Новые задания — Домашняя работа',
            body='Домашняя работа: ' + format_assignment_tasks_summary(asgn.tasks, compact=True),
            link_url='https://sandbox.boostudy.ru/parents/assignments',
            meta={
                'assignment_id': asgn.assignment_id,
                'assignment_title': asgn.title,
                'assignment_type': 'homework',
                'deadline': dl.isoformat(),
                'tasks_count': len(task_ids),
                'task_numbers': counts,
                'unnumbered_tasks_count': unnum,
                'actor_user_id': teacher.id,
                'actor_role': 'teacher',
            },
        )
        db.session.commit()

        stu_n = UserNotification.query.filter_by(user_id=student_u.id, kind='assignment_assigned').first()
        par_n = UserNotification.query.filter_by(user_id=parent_u.id, kind='assignment_assigned').first()
        assert stu_n is not None and '5 заданий №7, 6 заданий №11' in (stu_n.body or '')
        assert par_n is not None and '5 заданий №7, 6 заданий №11' in (par_n.body or '')

        stu_tg, _ = render_telegram_notification(
            user_id=student_u.id, kind='assignment_assigned', title=stu_n.title,
            body=stu_n.body, link_url=stu_n.link_url, meta=stu_n.meta,
        )
        par_tg, _ = render_telegram_notification(
            user_id=parent_u.id, kind='assignment_assigned', title=par_n.title,
            body=par_n.body, link_url=par_n.link_url, meta=par_n.meta,
        )
        for rendered in (stu_tg, par_tg):
            assert 'Сдать до:' in rendered
            assert 'Состав работы (11 заданий):' in rendered
            assert '• Задание №7 — 5 шт.' in rendered
            assert '• Задание №11 — 6 шт.' in rendered
