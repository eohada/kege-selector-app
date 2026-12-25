"""Regression test for GET /theory/manage missing video_learning endpoint."""
from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader


ROOT = Path(__file__).resolve().parents[1]


def test_theory_templates_guard_optional_video_learning_endpoints():
    hub = (ROOT / 'templates' / 'sandbox' / 'theory_admin_hub.html').read_text(encoding='utf-8')
    exp = (ROOT / 'templates' / 'sandbox' / 'theory_experience.html').read_text(encoding='utf-8')

    assert "has_endpoint('video_learning.video_manage')" in hub
    assert "has_endpoint('video_learning.video_library')" in exp
    assert "has_endpoint('video_learning.video_manage')" in exp

    # Ensure templates still parse cleanly with Jinja2.
    env = Environment(loader=FileSystemLoader(str(ROOT / 'templates')))
    env.parse(hub)
    env.parse(exp)


def test_has_endpoint_registered_in_app_jinja_globals():
    source = (ROOT / 'app' / '__init__.py').read_text(encoding='utf-8')
    assert "app.jinja_env.globals['has_endpoint']" in source


def test_theory_manage_returns_200_without_video_learning_blueprint(monkeypatch):
    """Ensure authenticated creator gets HTTP 200 on GET /theory/manage without BuildError."""
    import pytest
    from app import create_app, db
    from app.models import User

    monkeypatch.setenv('ENVIRONMENT', 'testing')
    app = create_app()
    app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
        LOGIN_DISABLED=True,
    )
    if 'video_learning.video_manage' in app.view_functions:
        pytest.skip('video_learning blueprint is registered in this env')

    with app.app_context():
        db.create_all()
        creator = User(
            username='theory_creator_test',
            email='theory_creator_test@example.com',
            role='creator',
            password_hash='pbkdf2:sha256:1$x$y',
            is_active=True,
        )
        db.session.add(creator)
        db.session.commit()

        assert app.jinja_env.globals['has_endpoint']('video_learning.video_manage') is False
        app.login_manager._request_callback = lambda req: creator
        client = app.test_client()
        resp = client.get('/theory/manage')
        assert resp.status_code == 200, f'Expected 200, got {resp.status_code}'
        body = resp.get_data(as_text=True)
        assert 'video_learning.video_manage' not in body
        db.session.remove()
