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
