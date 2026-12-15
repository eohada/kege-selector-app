import pytest
import hashlib
import hmac
import json
import time
import asyncio
from types import SimpleNamespace
from urllib.parse import quote


def test_production_celery_rejects_non_redis(monkeypatch):
    pytest.importorskip('celery')
    monkeypatch.setenv('CELERY_BROKER_URL', 'memory://')
    monkeypatch.setenv('CELERY_RESULT_BACKEND', '')
    from celery_app import validate_celery_runtime_config

    try:
        validate_celery_runtime_config('production')
    except RuntimeError as exc:
        assert 'CELERY_BROKER_URL' in str(exc)
    else:
        raise AssertionError('production memory broker must be rejected')


def test_local_worker_can_opt_into_an_isolated_remote_broker(monkeypatch):
    pytest.importorskip('celery')
    from flask import Flask

    broker = 'redis://sandbox-test.invalid:6379/15'
    monkeypatch.setenv('ENVIRONMENT', 'local')
    monkeypatch.setenv('CELERY_FORCE_REMOTE_BROKER', '1')
    monkeypatch.setenv('CELERY_BROKER_URL', broker)
    monkeypatch.setenv('CELERY_RESULT_BACKEND', broker)
    monkeypatch.setenv('DISABLE_BACKGROUND_WORKERS', '1')

    from celery_app import make_celery

    app = Flask('celery-remote-broker-test')
    app.config.update(CELERY_BROKER_URL=broker, CELERY_RESULT_BACKEND=broker)
    celery = make_celery(app)

    assert celery.conf.broker_url == broker
    assert celery.conf.result_backend == broker
    assert celery.conf.task_always_eager is False
    assert celery.conf.task_ignore_result is True


def test_polling_preserves_pending_updates_by_default(monkeypatch):
    monkeypatch.delenv('TELEGRAM_POLLING_DROP_PENDING_UPDATES', raising=False)
    from app.telegram.polling import _drop_pending_updates

    assert _drop_pending_updates() is False
    monkeypatch.setenv('TELEGRAM_POLLING_DROP_PENDING_UPDATES', 'true')
    assert _drop_pending_updates() is True


def test_inline_telegram_dispatcher_has_one_production_owner(monkeypatch):
    from app.telegram.polling import _inline_dispatcher_enabled

    monkeypatch.delenv('TELEGRAM_INLINE_DISPATCHER_ENABLED', raising=False)
    monkeypatch.setenv('ENVIRONMENT', 'production')
    assert _inline_dispatcher_enabled() is False

    monkeypatch.setenv('ENVIRONMENT', 'local')
    assert _inline_dispatcher_enabled() is True

    monkeypatch.setenv('TELEGRAM_INLINE_DISPATCHER_ENABLED', 'true')
    assert _inline_dispatcher_enabled() is True

    monkeypatch.setenv('TELEGRAM_INLINE_DISPATCHER_ENABLED', 'false')
    assert _inline_dispatcher_enabled() is False


def test_polling_errors_do_not_log_update_payloads_or_exception_messages(caplog):
    from app.telegram.polling import _log_error

    class UpdateWithSensitivePayload:
        update_id = 42

        def __repr__(self):
            return 'Update(payload=private-chat-content)'

    context = SimpleNamespace(error=RuntimeError('bot-token=private-secret'))
    asyncio.run(_log_error(UpdateWithSensitivePayload(), context))

    assert 'update_id=42' in caplog.text
    assert 'RuntimeError' in caplog.text
    assert 'private-chat-content' not in caplog.text
    assert 'private-secret' not in caplog.text


def test_raw_tma_telegram_id_is_rejected(client):
    response = client.post('/api/tma/auth', json={'telegram_id': 12345678})
    assert response.status_code == 403


def test_legacy_webhook_requires_secret(monkeypatch, client):
    monkeypatch.setenv('FLASK_ENV', 'production')
    monkeypatch.delenv('TELEGRAM_WEBHOOK_SECRET', raising=False)
    response = client.post('/webhook/telegram', json={'update_id': 1})
    assert response.status_code == 403


def test_qa_webhook_requires_secret_unless_explicit_test_bypass(monkeypatch, app, client):
    import app.bots.qa_bot as qa_bot

    monkeypatch.setenv('FLASK_ENV', 'testing')
    monkeypatch.delenv('TELEGRAM_QA_WEBHOOK_SECRET', raising=False)
    monkeypatch.delenv('TELEGRAM_WEBHOOK_SECRET', raising=False)
    app.config['ALLOW_TEST_WEBHOOK_BYPASS'] = False

    response = client.post('/api/webhooks/qa-bot', json={'update_id': 1})
    assert response.status_code == 404

    monkeypatch.setenv('TELEGRAM_QA_WEBHOOK_SECRET', 'qa-secret-for-test')
    response = client.post(
        '/api/webhooks/qa-bot',
        json={'update_id': 1},
        headers={'X-Telegram-Bot-Api-Secret-Token': 'wrong'},
    )
    assert response.status_code == 403

    processed = []
    monkeypatch.setattr(qa_bot, 'process_qa_bot_update', lambda payload: processed.append(payload))
    response = client.post(
        '/api/webhooks/qa-bot',
        json={'update_id': 2},
        headers={'X-Telegram-Bot-Api-Secret-Token': 'qa-secret-for-test'},
    )
    assert response.status_code == 200
    assert processed == [{'update_id': 2}]


def test_legacy_telegram_webhook_ignores_flask_env_testing_flag(monkeypatch, app):
    import app.telegram.webhook as telegram_webhook

    monkeypatch.setenv('FLASK_ENV', 'testing')
    monkeypatch.setattr(telegram_webhook, 'TELEGRAM_WEBHOOK_SECRET', '')
    app.config['ALLOW_TEST_WEBHOOK_BYPASS'] = False
    with app.test_request_context('/telegram', method='POST'):
        assert telegram_webhook._webhook_request_allowed() is False


def test_mini_app_rejects_expired_init_data():
    from app.telegram.mini_app import validate_init_data

    token = 'test-token'
    auth_date = int(time.time()) - 90000
    raw_user = json.dumps({'id': 7}, separators=(',', ':'))
    unsigned = f'auth_date={auth_date}&user={quote(raw_user)}'
    check = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    signature = hmac.new(check, f'auth_date={auth_date}\nuser={raw_user}'.encode(), hashlib.sha256).hexdigest()
    assert validate_init_data(f'{unsigned}&hash={signature}', token) is None


def test_linking_service_keeps_user_and_profile_consistent(app):
    from app import db
    from app.models import User, UserProfile
    from app.telegram.linking import link_telegram_identity, unlink_telegram_identity

    with app.app_context():
        user = User(username='link-hardening', email='link-hardening@example.test', role='student', is_active=True)
        db.session.add(user)
        db.session.flush()
        profile = UserProfile(user_id=user.id)
        db.session.add(profile)
        db.session.flush()
        link_telegram_identity(db.session, user=user, profile=profile, chat_id=777001, telegram_username='tester')
        db.session.commit()
        assert user.telegram_id == 777001
        assert user.telegram_chat_id == 777001
        assert user.tg_id == 777001
        assert profile.telegram_chat_id == 777001
        unlink_telegram_identity(db.session, user=user, profile=profile)
        db.session.commit()
        assert not user.telegram_id and not profile.telegram_chat_id


def test_qa_poller_fails_when_token_missing(monkeypatch):
    import app.bots.qa_polling as qa_polling
    monkeypatch.setattr(qa_polling, 'QA_BOT_TOKEN', '')
    with pytest.raises(RuntimeError) as exc_info:
        qa_polling.main()
    assert 'QA_BOT_TOKEN' in str(exc_info.value)


def test_validate_public_telegram_config_checks_tokens(monkeypatch):
    import app.telegram.config as tg_conf
    monkeypatch.setenv('ENVIRONMENT', 'production')
    monkeypatch.setattr(tg_conf, 'APP_URL', 'https://boostudy.ru')
    monkeypatch.setattr(tg_conf, 'TELEGRAM_BOT_USERNAME', 'boostudy_bot')
    monkeypatch.setattr(tg_conf, 'BOT_INTERNAL_TOKEN', 'secret123')
    monkeypatch.setattr(tg_conf, 'MAIN_BOT_TOKEN', '')
    with pytest.raises(RuntimeError) as exc_info:
        tg_conf.validate_public_telegram_config()
    assert 'MAIN_BOT_TOKEN' in str(exc_info.value)


def test_no_hardcoded_telegram_tokens_in_python_sources():
    import re
    import subprocess
    token_pattern = re.compile(r'\b[0-9]{8,11}:[A-Za-z0-9_-]{35}\b')
    res = subprocess.run(['git', 'ls-files', '*.py'], capture_output=True, text=True, check=True)
    violations = []
    for rel_path in res.stdout.splitlines():
        if not rel_path.strip():
            continue
        try:
            with open(rel_path.strip(), 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
                matches = token_pattern.findall(content)
                if matches:
                    violations.append((rel_path.strip(), len(matches)))
        except Exception:
            pass
    assert not violations, f"Hardcoded bot tokens found in: {violations}"

