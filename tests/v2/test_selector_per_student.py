"""Unit tests for per-student anti-repeat logic in core/selector_logic.py."""
from datetime import timedelta

from flask import Flask
from sqlalchemy import text

from core.db_models import (
    BlacklistTasks,
    SkippedTasks,
    Student,
    StudentTaskSeen,
    Tasks,
    UsageHistory,
    db,
    moscow_now,
)
from core.selector_logic import get_next_unique_task, get_unique_tasks


def _make_app():
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(app)
    with app.app_context():
        for model in (Tasks, StudentTaskSeen, BlacklistTasks, UsageHistory, SkippedTasks):
            model.__table__.create(db.engine)
        db.session.execute(text('ALTER TABLE "Tasks" ADD COLUMN is_official BOOLEAN NOT NULL DEFAULT TRUE'))
        db.session.execute(text('ALTER TABLE "Tasks" ADD COLUMN official_note VARCHAR(120)'))
        db.session.commit()
    return app


def test_per_student_isolation_and_expiry():
    app = _make_app()
    now = moscow_now().replace(tzinfo=None)
    with app.app_context():
        # Tasks: 101 (active for A), 102 (expired for A), 103 (error_review only for A),
        #        104 (in legacy UsageHistory & SkippedTasks), 105 (blacklisted), 106 (duplicate)
        db.session.execute(text("""
            INSERT INTO "Tasks" (task_id, task_number, content_html, is_active, ingest_status, course_id) VALUES
              (101, 3, 't101', 1, 'ready', 1),
              (102, 3, 't102', 1, 'ready', 1),
              (103, 3, 't103', 1, 'ready', 1),
              (104, 3, 't104', 1, 'ready', 1),
              (105, 3, 't105', 1, 'ready', 1),
              (106, 3, 't106', 1, 'duplicate', 1),
              (107, 3, 't107', 0, 'ready', 1)
        """))
        db.session.execute(text("""
            INSERT INTO "StudentTaskSeen" (student_id, task_id, created_at, expires_at, normal_use_count, error_review_count, last_seen_at) VALUES
              (1, 101, :now,  :future, 1, 0, :now),
              (1, 102, :past, :past,   1, 0, :past),
              (1, 103, :now,  NULL,    0, 1, :now)
        """), {'future': now + timedelta(days=30), 'past': now - timedelta(days=5), 'now': now})
        db.session.execute(text('INSERT INTO "BlacklistTasks" (task_fk, date_added) VALUES (105, :now)'), {'now': now})
        db.session.execute(text('INSERT INTO "UsageHistory" (task_fk, date_issued) VALUES (104, :now)'), {'now': now})
        db.session.execute(text('INSERT INTO "SkippedTasks" (task_fk, date_skipped) VALUES (104, :now)'), {'now': now})
        db.session.commit()

        # Student A (id=1): 101 blocked, 102 expired (allowed), 103 error_review (allowed),
        # 104 legacy-only (allowed), 105 blacklisted, 106 duplicate, 107 inactive
        a_ids = {t.task_id for t in get_unique_tasks(3, 20, student_id=1, course_id=1)}
        assert a_ids == {102, 103, 104}, f'Unexpected for A: {a_ids}'

        # Student B (id=2): 101 MUST be available!
        b_ids = {t.task_id for t in get_unique_tasks(3, 20, student_id=2, course_id=1)}
        assert b_ids == {101, 102, 103, 104}, f'Unexpected for B: {b_ids}'

        # recipient_ids=[1]: behaves like student 1
        r_ids = {t.task_id for t in get_unique_tasks(3, 20, recipient_ids=[1], course_id=1)}
        assert r_ids == {102, 103, 104}, f'Unexpected for recipient_ids=[1]: {r_ids}'

        # student_id=None: returns all active, non-blacklisted, non-excluded
        none_ids = {t.task_id for t in get_unique_tasks(3, 20, student_id=None, course_id=1)}
        assert none_ids == {101, 102, 103, 104}, f'Unexpected for None: {none_ids}'

        # get_next_unique_task respects per-student active block
        nxt_a = get_next_unique_task(3, student_id=1, course_id=1)
        assert nxt_a is not None and nxt_a.task_id in {102, 103, 104}
        nxt_b = get_next_unique_task(3, student_id=2, recipient_ids=[1], course_id=1)
        assert nxt_b is not None and nxt_b.task_id in {102, 103, 104}

        # official_filter check (all | official | unofficial)
        db.session.execute(text('UPDATE "Tasks" SET is_official = 0, official_note = \'Авторская\' WHERE task_id = 104'))
        db.session.commit()
        off_ids = {t.task_id for t in get_unique_tasks(3, 20, student_id=2, course_id=1, official_filter='official')}
        assert off_ids == {101, 102, 103}, f'Unexpected official: {off_ids}'
        unoff_ids = {t.task_id for t in get_unique_tasks(3, 20, student_id=2, course_id=1, official_filter='unofficial')}
        assert unoff_ids == {104}, f'Unexpected unofficial: {unoff_ids}'
        all_ids = {t.task_id for t in get_unique_tasks(3, 20, student_id=2, course_id=1, official_filter='all')}
        assert all_ids == {101, 102, 103, 104}
        nxt_unoff = get_next_unique_task(3, student_id=2, course_id=1, official_filter='unofficial')
        assert nxt_unoff is not None and nxt_unoff.task_id == 104
