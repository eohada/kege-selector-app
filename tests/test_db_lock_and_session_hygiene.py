"""Regression tests for DB lock hygiene, Celery session cleanup, and .map 404 fast-path."""
from pathlib import Path
from unittest.mock import patch

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_auto_complete_overdue_lessons_uses_skip_locked_and_closes_tx():
    src = (ROOT / 'app' / 'lessons' / 'routes.py').read_text(encoding='utf-8')
    fn_start = src.index('def auto_complete_overdue_lessons():')
    fn_body = src[fn_start:fn_start + 1500]
    assert 'with_for_update(skip_locked=True)' in fn_body
    assert 'db.session.rollback()' in fn_body
    assert 'q.all()' not in fn_body


def test_pending_assignment_notifications_uses_skip_locked_and_rollback():
    src = (ROOT / 'app' / 'notifications' / 'service.py').read_text(encoding='utf-8')
    fn_start = src.index('def process_pending_assignment_notifications(')
    fn_body = src[fn_start:fn_start + 1200]
    assert 'with_for_update(skip_locked=True)' in fn_body
    assert 'db.session.rollback()' in fn_body


def test_celery_context_task_rolls_back_and_removes_session_on_error():
    from unittest.mock import MagicMock

    import celery_app

    fake_app = MagicMock()
    fake_app.config = {'CELERY_BROKER_URL': 'memory://', 'CELERY_RESULT_BACKEND': None}
    fake_app.app_context.return_value.__enter__ = lambda s: s
    fake_app.app_context.return_value.__exit__ = lambda s, *a: False

    c = celery_app.make_celery(app=fake_app)

    @c.task(name='test.failing_task_for_session_cleanup')
    def _failing_task():
        raise RuntimeError('boom')

    with patch('core.db_models.db') as fake_db:
        fake_db.session.is_active = True
        with pytest.raises(RuntimeError, match='boom'):
            _failing_task()
        assert fake_db.session.rollback.call_count >= 1
        fake_db.session.remove.assert_called_once()


def test_map_404_returns_plain_404_without_admin_notification():
    from app import create_app

    app = create_app()
    client = app.test_client()
    with patch('app.notifications.service.notify_admins_critical_error') as mock_notify:
        resp = client.get('/static/vendor/skulpt/skulpt.min.js.map')
    assert resp.status_code == 404
    assert resp.mimetype == 'text/plain'
    assert resp.data == b''
    mock_notify.assert_not_called()


def test_auto_complete_overdue_lessons_rolls_back_active_unexpired_lesson():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import app.lessons.routes as lesson_routes

    fake_lesson = SimpleNamespace(lesson_id=902, status='in_progress')
    fake_db = MagicMock()
    fake_db.engine.dialect.name = 'postgresql'
    fake_db.session.query.return_value.filter.return_value.all.return_value = [(902,)]

    fake_query = MagicMock()
    fake_query.filter.return_value = fake_query
    fake_query.with_for_update.return_value = fake_query
    fake_query.first.return_value = fake_lesson

    fake_lesson_cls = MagicMock()
    fake_lesson_cls.query = fake_query

    with patch.object(lesson_routes, 'db', fake_db), \
         patch.object(lesson_routes, 'Lesson', fake_lesson_cls), \
         patch.object(lesson_routes, 'record_lesson_timer_elapsed', return_value=False):
        updated = lesson_routes.auto_complete_overdue_lessons()

    assert updated == 0
    fake_query.with_for_update.assert_called_once_with(skip_locked=True)
    # 1 rollback after reading candidate IDs + 1 rollback after skipping unexpired lesson
    assert fake_db.session.rollback.call_count == 2
    fake_db.session.commit.assert_not_called()


def test_celery_registers_worker_process_init_engine_dispose():
    src = (ROOT / 'celery_app.py').read_text(encoding='utf-8')
    assert 'worker_process_init.connect' in src
    assert 'db.engine.dispose()' in src
    assert "os.environ.setdefault('SQLALCHEMY_USE_NULL_POOL', '1')" in src
    assert "os.environ.setdefault('DISABLE_BACKGROUND_WORKERS', '1')" in src


def test_app_uses_null_pool_and_disables_web_daemons_for_celery_processes():
    src = (ROOT / 'app' / '__init__.py').read_text(encoding='utf-8')
    assert 'from sqlalchemy.pool import NullPool' in src
    assert "'poolclass': NullPool" in src
    assert 'and not is_bg_cli_process' in src


def test_digest_due_day_for_asia_tomsk_morning_and_evening():
    from datetime import date, datetime, timezone
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from app.telegram import digests

    tz = ZoneInfo('Asia/Tomsk')
    profile = SimpleNamespace(tg_quiet_hours_start=None, tg_quiet_hours_end=None, timezone='Asia/Tomsk')
    user = SimpleNamespace(id=3, profile=profile, timezone='Asia/Tomsk')
    morning_pref = SimpleNamespace(period='morning', wall_time='12:00', weekday=0, enabled=True)
    evening_pref = SimpleNamespace(period='evening', wall_time='23:00', weekday=0, enabled=True)

    with patch.object(digests, 'effective_timezone_name', return_value='Asia/Tomsk'):
        morning_utc = datetime(2026, 12, 25, 12, 0, tzinfo=tz).astimezone(timezone.utc)
        evening_utc = datetime(2026, 12, 25, 23, 0, tzinfo=tz).astimezone(timezone.utc)
        assert digests.due_day(morning_pref, profile, user, morning_utc) == date(2026, 12, 25)
        assert digests.due_day(evening_pref, profile, user, morning_utc) is None
        assert digests.due_day(evening_pref, profile, user, evening_utc) == date(2026, 12, 25)
        assert digests.due_day(morning_pref, profile, user, evening_utc) is None
