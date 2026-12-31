"""
Telegram Mini App — дашборд ученика / панель создателя (TWA + JSON API).

Проверка initData — HMAC по документации Telegram.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs

from flask import Blueprint, render_template, request, jsonify, url_for
from sqlalchemy import text
from app.telegram.config import (
    MAIN_BOT_TOKEN,
    get_main_bot_token,
    is_mini_app_enabled,
    is_mini_app_pilot_only,
    get_mini_app_allowlist_chat_ids,
    is_mini_app_permitted_for_chat_id,
)
from app.telegram.command_store import TelegramCommandReceipt  # register migration metadata
from app.telegram.digests import TelegramDigestPreference  # register migration metadata
from app.telegram.role_preferences import TelegramRolePreference  # register migration metadata

logger = logging.getLogger(__name__)

tg_app_bp = Blueprint('tg_app', __name__, url_prefix='/tg-app')


@tg_app_bp.before_request
def _guard_mini_app_request():
    if not is_mini_app_enabled():
        if request.path.startswith('/tg-app/api/'):
            return jsonify({'ok': False, 'error': 'mini_app_disabled'}), 403
        return render_template('telegram/mini_app_disabled.html'), 403
    if request.path.startswith('/tg-app/api/'):
        from app.telegram.sessions import ecosystem_enabled
        if ecosystem_enabled() and not (
            request.path.startswith('/tg-app/api/workspace/') or request.path == '/tg-app/api/workspace'
            or request.path in {'/tg-app/api/session', '/tg-app/api/session/list', '/tg-app/api/session/revoke',
                                '/tg-app/api/context', '/tg-app/api/context/switch'}
        ):
            return jsonify({'ok': False, 'error': 'not_found'}), 404


@tg_app_bp.after_request
def _private_api_response(response):
    if '/api/' in request.path:
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


def validate_init_data(init_data: str, bot_token: str) -> dict | None:
    """
    Validate Telegram WebApp ``initData`` string.

    Returns the parsed data dict on success, or ``None`` if invalid.
    """
    if not isinstance(init_data, str) or not init_data or len(init_data) > 16384 or not bot_token:
        return None

    try:
        parsed = parse_qs(init_data, keep_blank_values=True)
        if any(len(values) != 1 for values in parsed.values()):
            return None
        flat: dict[str, str] = {k: v[0] for k, v in parsed.items()}
    except Exception:
        return None

    received_hash = flat.pop('hash', None)
    if not received_hash:
        return None

    sorted_items = sorted(flat.items(), key=lambda x: x[0])
    data_check_string = '\n'.join(f'{k}={v}' for k, v in sorted_items)

    secret_key = hmac.new(
        b'WebAppData', bot_token.encode(), hashlib.sha256,
    ).digest()

    computed_hash = hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        return None

    # Telegram initData is a bearer proof; limit replay window even when the
    # HMAC itself is valid.  Keep the deployment override explicit and bounded.
    try:
        auth_date = int(flat.get('auth_date', '0'))
        max_age = max(60, min(int(os.environ.get('TELEGRAM_INIT_DATA_MAX_AGE', '86400')), 604800))
        now = int(time.time())
        if not auth_date or auth_date > now + 60 or now - auth_date > max_age:
            return None
    except (TypeError, ValueError):
        return None

    if 'user' in flat:
        try:
            flat['user'] = json.loads(flat['user'])
        except (json.JSONDecodeError, TypeError):
            pass

    flat['hash'] = received_hash
    return flat


def _get_bot_token() -> str:
    token = get_main_bot_token()
    return token.strip()
    '''
        os.environ.get('TELEGRAM_DEV_BOT_TOKEN')
        or os.environ.get('MAIN_BOT_TOKEN')
        or os.environ.get('BOT_TOKEN')
        or MAIN_BOT_TOKEN
        or ''
    '''


def _external_base_url() -> str:
    return (os.environ.get('APP_URL') or '').strip().rstrip('/')


def _lesson_room_url(lesson_id: int) -> str:
    try:
        path = url_for('lessons.lesson_interactive_room', lesson_id=lesson_id)
    except Exception:
        path = f'/lesson/{lesson_id}/classroom'
    base = _external_base_url()
    if base:
        return base + path
    try:
        return url_for('lessons.lesson_interactive_room', lesson_id=lesson_id, _external=True)
    except Exception:
        return f'/lesson/{lesson_id}/classroom'


def _profile_unlink_hint_url() -> str:
    path = url_for('main.workspace_profile')
    base = _external_base_url()
    if base:
        return base + path
    return url_for('main.workspace_profile', _external=True)


def resolve_user_from_init_data(body: dict | None, *, exchange=False) -> tuple[dict | None, tuple[Any, ...] | None, str | None]:
    """
    Валидация init_data и строка пользователя из БД.

    Возвращает (validated_flat, user_row, error_key).
    user_row: (id, username, role, first_name, last_name)
    """
    from app.telegram.sessions import (
        SessionUnavailable, ecosystem_enabled, rate_allowed, read_session,
    )
    body = body if isinstance(body, dict) else {}
    auth = request.headers.get('Authorization', '')
    session_identity = None
    if auth and not exchange:
        if not auth.startswith('Bearer '):
            return None, None, 'invalid_session'
        try:
            session_identity = read_session(auth[7:])
            if not session_identity:
                return None, None, 'invalid_session'
            if not rate_allowed('api', session_identity['session_id'], limit=180, seconds=60):
                return None, None, 'rate_limited'
        except SessionUnavailable:
            return None, None, 'session_unavailable'
        validated = {'user': {'id': session_identity['chat_id']}}
    else:
        if ecosystem_enabled() and not exchange:
            return None, None, 'session_required'
        init_data = body.get('init_data', '') or body.get('initData', '')
        validated = validate_init_data(init_data, _get_bot_token())
        if validated is None:
            return None, None, 'invalid_init_data'

    tg_user = validated.get('user')
    if not isinstance(tg_user, dict):
        return None, None, 'no_user_id'
    tg_id = tg_user.get('id')
    if isinstance(tg_id, bool) or not isinstance(tg_id, int) or not 0 < tg_id < 2**63:
        return None, None, 'no_user_id'

    allowlist_raw = (
        os.environ.get('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS')
        or os.environ.get('TELEGRAM_DEV_ALLOWLIST_CHAT_IDS')
        or ''
    ).strip()
    allowlist_enforced = (
        os.environ.get('TELEGRAM_MINI_APP_ALLOWLIST_ONLY')
        or os.environ.get('TELEGRAM_DEV_ALLOWLIST_ONLY')
        or ''
    ).strip().lower() in {'1', 'true', 'yes'}

    # Dynamic tunnel configuration fallback (only in live server mode, not during unit tests)
    is_testing = False
    try:
        from flask import current_app
        is_testing = bool(current_app and current_app.config.get('TESTING'))
    except Exception:
        pass

    if not is_testing:
        tunnel_json_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "instance", "mini_app_tunnel_env.json")
        if os.path.exists(tunnel_json_path):
            try:
                with open(tunnel_json_path, "r", encoding="utf-8-sig") as f:
                    tunnel_cfg = json.load(f)
                    if not allowlist_raw:
                        allowlist_raw = str(tunnel_cfg.get("allowlist_chat_ids") or "")
                    allowlist_enforced = True
            except Exception:
                pass

    if not is_mini_app_enabled():
        return validated, None, 'mini_app_disabled'

    if is_mini_app_pilot_only():
        permitted = is_mini_app_permitted_for_chat_id(int(tg_id))
        if not permitted and allowlist_enforced and allowlist_raw:
            allowed_ids = {int(x.strip()) for x in allowlist_raw.split(',') if x.strip().isdigit()}
            creator_chat_id = int(os.environ.get('BOOTSTRAP_CREATOR_CHAT_ID') or 0)
            if creator_chat_id > 0:
                allowed_ids.add(creator_chat_id)
            if int(tg_id) in allowed_ids:
                permitted = True
        if not permitted:
            logger.warning("Mini App initData from non-allowlisted Telegram ID: %s", tg_id)
            return validated, None, 'telegram_id_not_allowlisted'

    from app.models import db
    from core.db_models import moscow_now

    session = db.session
    try:
        synthetic_only = (os.environ.get('ENVIRONMENT', '').strip().lower() == 'sandbox' and ecosystem_enabled())
        user_row = session.execute(text("""
            SELECT u.id, u.username, u.role, up.first_name, up.last_name, u.telegram_linked_at
            FROM "Users" u
            JOIN "UserProfiles" up ON up.user_id = u.id
            WHERE up.telegram_chat_id = :chat_id AND u.is_active IS TRUE
              AND (:synthetic_only = FALSE OR (u.is_qa_pool IS TRUE AND u.username LIKE :qa_pattern))
        """), {'chat_id': int(tg_id), 'synthetic_only': synthetic_only,
                'qa_pattern': 'oristera-telegram-qa-%'}).fetchone()

        if session_identity and (not user_row or int(user_row[0]) != session_identity['user_id']
                                 or (str(user_row[5]) if user_row[5] else None) != session_identity.get('link_version')):
            return validated, None, 'invalid_session'
        if not user_row:
            return validated, None, 'not_linked'
        return validated, user_row, None
    except Exception as e:
        logger.error('resolve_user_from_init_data: %s', e, exc_info=True)
        return None, None, 'server_error'


def _is_creator_role(user_id: int) -> bool:
    from app.models import User

    from app.models import db
    u = db.session.get(User, int(user_id))
    if not u:
        return False
    return bool(u.is_creator() or u.is_chief_admin())


def _student_row_for_user(session, user_id: int) -> tuple[Any, ...] | None:
    return session.execute(text("""
        SELECT student_id, name, target_score
        FROM "Students"
        WHERE user_id = :uid AND is_active = TRUE
        LIMIT 1
    """), {'uid': user_id}).fetchone()


def _schedule_rows(session, student_id: int, since_naive):
    return session.execute(text("""
        SELECT lesson_id, lesson_date, topic, duration, lesson_type, status
        FROM "Lessons"
        WHERE student_id = :sid
          AND lesson_date >= :since
          AND status IN ('planned', 'in_progress')
        ORDER BY lesson_date ASC
        LIMIT 10
    """), {'sid': student_id, 'since': since_naive}).fetchall()


def _build_dashboard_payload(session, user_id: int, user_row: tuple) -> dict:
    from core.db_models import moscow_now

    _, username, role, first_name, last_name = user_row[:5]
    display_name = f'{first_name or ""} {last_name or ""}'.strip() or username

    now = moscow_now()
    since = (now - timedelta(hours=1)).replace(tzinfo=None) if now.tzinfo else (now - timedelta(hours=1))

    schedule = []
    pending_hw = 0
    recent_grades = []
    creator_mode = _is_creator_role(user_id)

    creator_stats = None
    if creator_mode:
        active_students = session.execute(text("""SELECT COUNT(*) FROM "Students" WHERE is_active = TRUE""")).scalar() or 0
        pending_checks = session.execute(text("""SELECT COUNT(*) FROM "Lessons" WHERE homework_status = 'submitted'""")).scalar() or 0
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_start_naive = today_start.replace(tzinfo=None) if today_start.tzinfo else today_start
        today_end_naive = today_start_naive + timedelta(days=1)
        today_lessons = session.execute(text("""
            SELECT COUNT(*) FROM "Lessons"
            WHERE lesson_date >= :tstart AND lesson_date < :tend
              AND status IN ('planned', 'in_progress')
        """), {'tstart': today_start_naive, 'tend': today_end_naive}).scalar() or 0
        creator_stats = {
            'active_students': active_students,
            'pending_checks': pending_checks,
            'today_lessons': today_lessons,
        }

    student_row = _student_row_for_user(session, user_id)

    if student_row:
        sid = student_row[0]

        lesson_rows = _schedule_rows(session, sid, since)

        for lid, ld, topic, dur, ltype, st in lesson_rows:
            schedule.append({
                'lesson_id': int(lid),
                'date': ld.isoformat() if ld else None,
                'topic': topic or 'Урок',
                'duration': dur or 60,
                'type': ltype or 'regular',
                'status': st,
                'lesson_url': _lesson_room_url(int(lid)),
            })

        pending_hw = session.execute(text("""
            SELECT COUNT(*)
            FROM "Lessons"
            WHERE student_id = :sid AND homework_status IN ('assigned', 'returned')
        """), {'sid': sid}).scalar() or 0

        grade_rows = session.execute(text("""
            SELECT topic, homework_status, updated_at
            FROM "Lessons"
            WHERE student_id = :sid AND homework_status IN ('graded', 'submitted')
            ORDER BY updated_at DESC
            LIMIT 5
        """), {'sid': sid}).fetchall()

        for title, status, updated_at in grade_rows:
            recent_grades.append({
                'title': title or '—',
                'status': status,
                'graded_at': updated_at.isoformat() if updated_at else None,
                'percentage': None,
            })

    return {
        'ok': True,
        'user': {
            'name': display_name,
            'role': role,
        },
        'creator_mode': creator_mode,
        'creator_stats': creator_stats,
        'schedule': schedule,
        'pending_homework': pending_hw,
        'recent_grades': recent_grades,
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@tg_app_bp.route('/api/session', methods=['POST'])
def mini_app_create_session():
    from app.telegram.sessions import (
        SessionUnavailable, ecosystem_enabled, issue_session, rate_allowed,
    )
    if not ecosystem_enabled():
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    try:
        if not rate_allowed('exchange', request.remote_addr or 'unknown', limit=60, seconds=60):
            return jsonify({'ok': False, 'error': 'rate_limited'}), 429
        body = request.get_json(silent=True)
        validated, row, err = resolve_user_from_init_data(body, exchange=True)
        if err or not row:
            return jsonify({'ok': False, 'error': err or 'not_linked'}), 403
        token = issue_session(int(row[0]), int(validated['user']['id']),
                              validated['hash'], int(validated['auth_date']),
                              str(row[5]) if row[5] else None)
        if not token:
            return jsonify({'ok': False, 'error': 'expired_or_reused_proof'}), 401
        from app.telegram.sessions import SESSION_TTL
        start = validated.get('start_param')
        return jsonify({'ok': True, 'token': token, 'expires_in': SESSION_TTL,
                        'start_param': start if isinstance(start, str) and len(start) <= 64 else None})
    except SessionUnavailable:
        return jsonify({'ok': False, 'error': 'session_unavailable'}), 503


@tg_app_bp.route('/api/session/list', methods=['POST'])
def mini_app_list_sessions():
    from app.telegram.sessions import SessionUnavailable, ecosystem_enabled, list_sessions
    if not ecosystem_enabled():
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    _, row, err = resolve_user_from_init_data({})
    if err or not row:
        return jsonify({'ok': False, 'error': err or 'invalid_session'}), 403
    try:
        return jsonify({'ok': True, 'sessions': list_sessions(int(row[0]))})
    except SessionUnavailable:
        return jsonify({'ok': False, 'error': 'session_unavailable'}), 503


@tg_app_bp.route('/api/session/revoke', methods=['POST'])
def mini_app_revoke_session():
    from app.telegram.sessions import SessionUnavailable, ecosystem_enabled, read_session, revoke_session
    if not ecosystem_enabled():
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    _, row, err = resolve_user_from_init_data({})
    if err or not row:
        return jsonify({'ok': False, 'error': err or 'invalid_session'}), 403
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict) or body.get('action') not in {'current', 'all', 'selected'}:
        return jsonify({'ok': False, 'error': 'invalid_action'}), 400
    try:
        current = read_session(request.headers.get('Authorization', '')[7:])
        if not current:
            return jsonify({'ok': False, 'error': 'invalid_session'}), 403
        action = body['action']
        sid = current['session_id'] if action == 'current' else body.get('session_id')
        if action == 'selected' and not isinstance(sid, str):
            return jsonify({'ok': False, 'error': 'invalid_session_id'}), 400
        revoke_session(int(row[0]), sid, all_sessions=action == 'all')
        return jsonify({'ok': True})
    except SessionUnavailable:
        return jsonify({'ok': False, 'error': 'session_unavailable'}), 503


@tg_app_bp.route('/', strict_slashes=False)
def mini_app_dashboard():
    from app.telegram.sessions import ecosystem_enabled
    if ecosystem_enabled():
        return render_template('telegram/ecosystem.html')
    return render_template('telegram/mini_app.html')


@tg_app_bp.route('/v1')
def mini_app_ecosystem():
    from app.telegram.sessions import ecosystem_enabled
    if not ecosystem_enabled():
        return render_template('telegram/mini_app_disabled.html'), 404
    return render_template('telegram/ecosystem.html')


@tg_app_bp.route('/api/workspace', methods=['POST'])
def mini_app_workspace():
    from app.telegram.sessions import ecosystem_enabled
    from app.telegram.workspace import WorkspaceError, workspace_read
    from app.telegram.application import resolve_active_context
    from app.telegram.v3.navigation import preferred_role
    from app.telegram.sessions import SessionUnavailable
    from app.models import User, db
    if not ecosystem_enabled():
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({'ok': False, 'error': 'invalid_request'}), 400
    _, row, err = resolve_user_from_init_data(body)
    if err or not row:
        return jsonify({'ok': False, 'error': err or 'invalid_session'}), 403
    try:
        user = db.session.get(User, int(row[0]), populate_existing=True)
        requested = body.get('context') or preferred_role(user.id)
        from app.telegram.application import available_contexts
        if requested and requested not in available_contexts(user):
            raise WorkspaceError('invalid_context')
        role = resolve_active_context(user, requested)
        section = str(body.get('section') or 'home')
        result = workspace_read(user, role, section, body)
        try:
            from app.telemetry.product_events import emit_telegram_event
            _SEC_LABELS = {
                'home': 'Главная',
                'schedule': 'Расписание',
                'homework': 'Домашние задания',
                'progress': 'Прогресс',
                'more': 'Ещё',
                'notifications': 'Уведомления',
                'settings': 'Настройки',
                'finance': 'Баланс',
                'materials': 'Материалы',
                'tasks': 'Личные задачи',
                'support': 'Поддержка',
            }
            emit_telegram_event(
                action=f'Открыл(а) раздел «{_SEC_LABELS.get(section, section)}»',
                actor_role=role,
                actor_id=int(user.id),
                actor_name=f'@{user.username} (#{user.id})' if getattr(user, 'username', None) else f'#{user.id}',
                section='ТГ Mini App',
                target=section,
                status='ok',
                technical={'section': section, 'context': role},
            )
        except Exception:
            pass
        return jsonify({'ok': True, **result})
    except WorkspaceError as exc:
        return jsonify({'ok': False, 'error': exc.code}), exc.status
    except SessionUnavailable:
        return jsonify({'ok': False, 'error': 'session_unavailable'}), 503
    except Exception:
        logger.exception('Telegram workspace read failed')
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/workspace/command', methods=['POST'])
def mini_app_workspace_command():
    from app.telegram.sessions import ecosystem_enabled, SessionUnavailable
    from app.telegram.workspace import WorkspaceError, workspace_command
    from app.telegram.application import available_contexts, resolve_active_context
    from app.telegram.v3.navigation import preferred_role
    from app.models import User, db
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm.exc import StaleDataError
    if not ecosystem_enabled():
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get('data', {}), dict):
        return jsonify({'ok': False, 'error': 'invalid_request'}), 400
    _, row, err = resolve_user_from_init_data(body)
    if err or not row:
        return jsonify({'ok': False, 'error': err or 'invalid_session'}), 403
    try:
        user = db.session.get(User, int(row[0]), populate_existing=True)
        requested = body.get('context') or preferred_role(user.id)
        if requested and requested not in available_contexts(user):
            raise WorkspaceError('invalid_context')
        role = resolve_active_context(user, requested)
        result = workspace_command(user, role, body.get('action'), body.get('data') or {})
        return jsonify({'ok': True, **result})
    except WorkspaceError as exc:
        db.session.rollback()
        return jsonify({'ok': False, 'error': exc.code}), exc.status
    except (IntegrityError, StaleDataError):
        db.session.rollback()
        return jsonify({'ok': False, 'error': 'conflict'}), 409
    except SessionUnavailable:
        db.session.rollback()
        return jsonify({'ok': False, 'error': 'session_unavailable'}), 503
    except Exception:
        db.session.rollback()
        logger.exception('Telegram workspace command failed')
        return jsonify({'ok': False, 'error': 'server_error'}), 500


def _workspace_file_identity(body, section='homework'):
    from app.models import User, db
    from app.telegram.application import available_contexts
    from app.telegram.sessions import ecosystem_enabled
    from app.telegram.workspace import WorkspaceError, sections_for
    if not ecosystem_enabled():
        raise WorkspaceError('not_found', 404)
    _, row, err = resolve_user_from_init_data(body)
    if err or not row:
        raise WorkspaceError(err or 'invalid_session', 403)
    user = db.session.get(User, int(row[0]))
    role = body.get('context')
    if role not in available_contexts(user) or section not in sections_for(user, role):
        raise WorkspaceError('work_forbidden')
    return user, role


@tg_app_bp.route('/api/workspace/work/<int:submission_id>/upload', methods=['POST'])
def mini_app_work_upload(submission_id):
    from app.assignments.answer_drafts import DraftError
    from app.assignments.answer_files import commit_upload
    from app.assignments.telegram_workflow import version
    from app.models import Submission, db
    from app.telegram.workspace import WorkspaceError
    try:
        user, role = _workspace_file_identity(dict(request.form))
        if role != 'student' or 'file' not in request.files:
            raise WorkspaceError('work_forbidden')
        entry = commit_upload(user, submission_id, request.form.get('task_id'), request.files['file'])
        return jsonify({'ok': True, 'file': {'name': entry['original_name'], 'filename': entry['filename']},
                        'version': version(db.session.get(Submission, submission_id))})
    except (DraftError, WorkspaceError) as exc:
        db.session.rollback()
        return jsonify({'ok': False, 'error': str(exc)}), exc.status
    except Exception:
        db.session.rollback()
        logger.exception('Telegram answer upload failed')
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/workspace/work/<int:submission_id>/file', methods=['POST'])
def mini_app_work_file(submission_id):
    from flask import send_from_directory
    from app.assignments.answer_files import attachment_root
    from app.models import Submission, db
    from app.telegram.assignment_access import authorized_assignment
    from app.telegram.workspace import WorkspaceError
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({'ok': False, 'error': 'invalid_request'}), 400
    try:
        user, role = _workspace_file_identity(body)
        if role not in {'student', 'teacher', 'tutor'}:
            raise WorkspaceError('work_forbidden')
        sub = db.session.get(Submission, submission_id)
        if not sub or not authorized_assignment(user, sub.assignment_id, submission_id=submission_id, context=role):
            raise WorkspaceError('work_not_found', 404)
        name = body.get('filename')
        if not isinstance(name, str) or not name or '/' in name or '\\' in name or '..' in name:
            raise WorkspaceError('file_not_found', 404)
        entry = next((f for a in sub.answers if isinstance(a.files, list) for f in a.files
                      if isinstance(f, dict) and f.get('filename') == name), None)
        if not entry:
            raise WorkspaceError('file_not_found', 404)
        response = send_from_directory(attachment_root() / f'submission_{submission_id}', name,
                                       as_attachment=True, download_name=entry.get('original_name') or name)
        response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
        return response
    except WorkspaceError as exc:
        return jsonify({'ok': False, 'error': exc.code}), exc.status


@tg_app_bp.route('/api/workspace/work/<int:submission_id>/task-file', methods=['POST'])
def mini_app_task_file(submission_id):
    from flask import send_file
    from app.assignments.task_attachments import local_file
    from app.assignments.telegram_workflow import detail
    from app.models import Submission, db
    from app.telegram.workspace import WorkspaceError
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({'ok': False, 'error': 'invalid_request'}), 400
    try:
        user, role = _workspace_file_identity(body)
        if role not in {'student', 'teacher', 'tutor'}:
            raise WorkspaceError('work_forbidden')
        sub = db.session.get(Submission, submission_id)
        if not sub:
            raise WorkspaceError('work_not_found', 404)
        view = detail(user, role, {'assignment_id': sub.assignment_id, 'submission_id': submission_id})
        tid = body.get('task_id')
        if not isinstance(tid, int) or isinstance(tid, bool) or not any(t['id'] == tid for t in view['tasks']):
            raise WorkspaceError('file_not_found', 404)
        task = next((t.task for t in sub.assignment.tasks if t.assignment_task_id == tid), None)
        found = local_file(task, body.get('index')) if task else None
        if not found:
            raise WorkspaceError('file_not_found', 404)
        response = send_file(found[0], as_attachment=True, download_name=found[1], mimetype='application/octet-stream')
        response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
        return response
    except WorkspaceError as exc:
        return jsonify({'ok': False, 'error': exc.code}), exc.status


@tg_app_bp.route('/api/workspace/lesson/<int:lesson_id>/file', methods=['POST'])
def mini_app_lesson_file(lesson_id):
    from flask import send_file
    from app.models import Lesson, db
    from app.telegram.entity_details import lesson_detail
    from app.telegram.lesson_materials import find_file
    from app.telegram.workspace import WorkspaceError
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({'ok': False, 'error': 'invalid_request'}), 400
    try:
        user, role = _workspace_file_identity(body, 'schedule')
        if role not in {'student', 'teacher', 'tutor'}:
            raise WorkspaceError('file_forbidden')
        lesson_detail(user, role, lesson_id)
        lesson = db.session.get(Lesson, lesson_id)
        found = find_file(lesson, body.get('id'))
        if not found:
            raise WorkspaceError('file_not_found', 404)
        response = send_file(found[0], as_attachment=True, download_name=found[1], mimetype='application/octet-stream')
        response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
        return response
    except WorkspaceError as exc:
        return jsonify({'ok': False, 'error': exc.code}), exc.status


@tg_app_bp.route('/api/workspace/material/<int:material_id>', methods=['POST'])
def mini_app_workspace_material(material_id):
    from flask import current_app, send_from_directory
    from app.models import User, db
    from app.telegram.application import available_contexts, resolve_active_context
    from app.telegram.sessions import SessionUnavailable, ecosystem_enabled
    from app.telegram.workspace import WorkspaceError, material_query, sections_for
    from app.telegram.v3.navigation import preferred_role
    if not ecosystem_enabled():
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({'ok': False, 'error': 'invalid_request'}), 400
    _, row, err = resolve_user_from_init_data(body)
    if err or not row:
        return jsonify({'ok': False, 'error': err or 'invalid_session'}), 403
    try:
        user = db.session.get(User, int(row[0]), populate_existing=True)
        requested = body.get('context') or preferred_role(user.id)
        if requested and requested not in available_contexts(user):
            raise WorkspaceError('invalid_context')
        role = resolve_active_context(user, requested)
        if 'materials' not in sections_for(user, role):
            raise WorkspaceError('section_forbidden')
        material = material_query(user, role).filter_by(id=material_id).first()
        if not material:
            raise WorkspaceError('material_not_found', 404)
        directory = current_app.config.get('LIBRARY_STORAGE_DIR') or os.path.join(
            current_app.root_path, 'static', 'uploads', 'library')
        if not os.path.isdir(directory):
            directory = os.path.join(os.path.dirname(current_app.root_path), 'uploads', 'library')
        return send_from_directory(directory, material.filename, as_attachment=True,
                                   download_name=material.original_filename or material.filename)
    except WorkspaceError as exc:
        return jsonify({'ok': False, 'error': exc.code}), exc.status
    except SessionUnavailable:
        return jsonify({'ok': False, 'error': 'session_unavailable'}), 503


@tg_app_bp.route('/api/dashboard', methods=['POST'])
def mini_app_api_dashboard():
    body = request.get_json(force=True) if request.is_json else {}
    validated, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    from app.models import db
    from core.db_models import moscow_now

    try:
        payload = _build_dashboard_payload(db.session, int(user_row[0]), user_row)
        return jsonify(payload)
    except Exception as e:
        logger.error('mini_app_api_dashboard error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


def _application_read_model_payload(view) -> dict:
    """Serialize Telegram application DTOs without leaking ORM objects."""
    from dataclasses import asdict
    from datetime import datetime

    def normalize(value):
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, tuple):
            return [normalize(item) for item in value]
        if isinstance(value, list):
            return [normalize(item) for item in value]
        if isinstance(value, dict):
            return {key: normalize(item) for key, item in value.items()}
        return value

    return normalize(asdict(view))


@tg_app_bp.route('/api/context', methods=['POST'])
def mini_app_api_context():
    """Return the verified identity's available role contexts."""
    from app.telegram.sessions import SessionUnavailable, ecosystem_enabled
    from app.telegram.v3.navigation import preferred_role

    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    try:
        from app.models import User
        from app.telegram.application import context_view

        user = User.query.get(int(user_row[0]))
        if not user:
            return jsonify({'ok': False, 'error': 'not_linked'}), 404
        requested = body.get('active_context')
        if not requested and ecosystem_enabled():
            requested = preferred_role(user.id)
        view = context_view(user, requested)
        return jsonify({'ok': True, **_application_read_model_payload(view)})
    except SessionUnavailable:
        return jsonify({'ok': False, 'error': 'session_unavailable'}), 503
    except Exception as e:
        logger.error('mini_app_api_context error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/context/switch', methods=['POST'])
def mini_app_api_context_switch():
    """Persist an authorized role context for the current Telegram account."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None
    requested = str(body.get('active_context') or '').strip().lower()
    from app.telegram.sessions import SessionUnavailable, ecosystem_enabled
    if ecosystem_enabled():
        from app.models import User, db
        from app.telegram.application import available_contexts, context_view
        from app.telegram.v3.navigation import remember_role
        user = db.session.get(User, int(user_row[0]), populate_existing=True)
        if not user or requested not in available_contexts(user):
            return jsonify({'ok': False, 'error': 'invalid_context'}), 403
        try:
            remember_role(user.id, requested)
            return jsonify({'ok': True, **_application_read_model_payload(context_view(user, requested))})
        except SessionUnavailable:
            return jsonify({'ok': False, 'error': 'session_unavailable'}), 503
    if requested not in {'teacher', 'creator'}:
        return jsonify({'ok': False, 'error': 'invalid_context'}), 400
    try:
        from app.models import User, db
        user = User.query.get(int(user_row[0]))
        if not user or not user.is_creator():
            return jsonify({'ok': False, 'error': 'creator_context_required'}), 403
        user.creator_bot_mode = 'TEACHER' if requested == 'teacher' else 'ADMIN'
        db.session.commit()
        from app.telegram.application import context_view
        return jsonify({'ok': True, **_application_read_model_payload(context_view(user, requested))})
    except Exception as e:
        db.session.rollback()
        logger.error('mini_app_api_context_switch error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/home', methods=['POST'])
def mini_app_api_home():
    """Stable role-aware Home read model for the official Telegram surface."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    try:
        from app.models import User
        from app.telegram.application import build_today_view

        user = User.query.get(int(user_row[0]))
        if not user:
            return jsonify({'ok': False, 'error': 'not_linked'}), 404
        view = build_today_view(user, body.get('active_context'))
        return jsonify({'ok': True, **_application_read_model_payload(view)})
    except Exception as e:
        logger.error('mini_app_api_home error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/action-center', methods=['POST'])
def mini_app_api_action_center():
    """Return curated attention items for the verified active context."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None
    try:
        from app.models import User
        from app.telegram.application import build_action_center

        user = User.query.get(int(user_row[0]))
        if not user:
            return jsonify({'ok': False, 'error': 'not_linked'}), 404
        actions = build_action_center(user, body.get('active_context'))
        return jsonify({'ok': True, 'actions': _application_read_model_payload(actions)})
    except Exception as e:
        logger.error('mini_app_api_action_center error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/teacher/review-queue', methods=['POST'])
def mini_app_api_teacher_review_queue():
    """Return a scoped teacher review queue; grading remains in BooStudy web."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None
    try:
        from app.models import User
        from app.telegram.application import build_teacher_review_queue, resolve_active_context

        user = User.query.get(int(user_row[0]))
        if not user:
            return jsonify({'ok': False, 'error': 'not_linked'}), 404
        context = resolve_active_context(user, body.get('active_context'))
        if context not in {'teacher', 'tutor'}:
            return jsonify({'ok': False, 'error': 'teacher_context_required'}), 403
        queue = build_teacher_review_queue(user, limit=body.get('limit', 50))
        return jsonify({'ok': True, 'items': _application_read_model_payload(queue)})
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid_limit'}), 400
    except Exception as e:
        logger.error('mini_app_api_teacher_review_queue error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/teacher/students', methods=['POST'])
def mini_app_api_teacher_students():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    try:
        from app.models import User, db
        from app.telegram.application import build_teacher_students, resolve_active_context
        user = db.session.get(User, int(user_row[0]))
        if not user or resolve_active_context(user, body.get('active_context')) not in {'teacher', 'tutor'}:
            return jsonify({'ok': False, 'error': 'teacher_context_required'}), 403
        rows = build_teacher_students(user, query=body.get('query', ''), limit=body.get('limit', 50))
        return jsonify({'ok': True, 'students': _application_read_model_payload(rows)})
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid_limit'}), 400
    except Exception as e:
        logger.error('mini_app_api_teacher_students error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/parent/children-summary', methods=['POST'])
def mini_app_api_parent_children_summary():
    """Return confirmed-child summaries without private work content."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None
    try:
        from app.models import User
        from app.telegram.application import build_parent_children

        user = User.query.get(int(user_row[0]))
        if not user:
            return jsonify({'ok': False, 'error': 'not_linked'}), 404
        children = build_parent_children(user, limit=body.get('limit', 20))
        if not user.is_parent():
            return jsonify({'ok': False, 'error': 'parent_context_required'}), 403
        return jsonify({'ok': True, 'children': _application_read_model_payload(children)})
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid_limit'}), 400
    except Exception as e:
        logger.error('mini_app_api_parent_children_summary error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/parent/digest', methods=['POST'])
def mini_app_api_parent_digest():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    try:
        from app.models import User, db
        from app.telegram.application import build_parent_digest
        user = db.session.get(User, int(user_row[0]))
        digest = build_parent_digest(user, body.get('student_id'))
        if digest is None:
            return jsonify({'ok': False, 'error': 'forbidden'}), 403
        return jsonify({'ok': True, 'digest': _application_read_model_payload(digest)})
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid_student_id'}), 400
    except Exception as e:
        logger.error('mini_app_api_parent_digest error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/parent/context/switch', methods=['POST'])
def mini_app_api_parent_context_switch():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    try:
        from app.models import User, db
        from app.telegram.application import select_parent_child
        user = db.session.get(User, int(user_row[0]))
        selected = select_parent_child(user, int(body.get('student_id')))
        if selected is None:
            return jsonify({'ok': False, 'error': 'forbidden'}), 403
        return jsonify({'ok': True, 'selected_child_id': selected})
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid_student_id'}), 400
    except Exception as e:
        logger.error('mini_app_api_parent_context_switch error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/operations/summary', methods=['POST'])
def mini_app_api_operations_summary():
    """Read-only operational summary for verified admin/creator contexts."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None
    try:
        from app.models import User
        from app.telegram.application import build_operational_summary, resolve_active_context

        user = User.query.get(int(user_row[0]))
        if not user:
            return jsonify({'ok': False, 'error': 'not_linked'}), 404
        context = resolve_active_context(user, body.get('active_context'))
        if context not in {'admin', 'creator'}:
            return jsonify({'ok': False, 'error': 'admin_context_required'}), 403
        summary = build_operational_summary(user)
        if summary is None:
            return jsonify({'ok': False, 'error': 'forbidden'}), 403
        return jsonify({'ok': True, **_application_read_model_payload(summary)})
    except Exception as e:
        logger.error('mini_app_api_operations_summary error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/operations/problems', methods=['POST'])
def mini_app_api_operations_problems():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    try:
        from app.models import User, db
        from app.telegram.application import build_operational_problems, resolve_active_context
        user = db.session.get(User, int(user_row[0]))
        if not user or resolve_active_context(user, body.get('active_context')) not in {'admin', 'creator'}:
            return jsonify({'ok': False, 'error': 'admin_context_required'}), 403
        rows = build_operational_problems(user, limit=body.get('limit', 50))
        return jsonify({'ok': True, 'problems': _application_read_model_payload(rows)})
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid_limit'}), 400
    except Exception as e:
        logger.error('mini_app_api_operations_problems error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/operations/users/search', methods=['POST'])
def mini_app_api_operations_user_search():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    try:
        from app.models import User, db
        from app.telegram.application import resolve_active_context, search_operational_users
        user = db.session.get(User, int(user_row[0]))
        if not user or resolve_active_context(user, body.get('active_context')) not in {'admin', 'creator'}:
            return jsonify({'ok': False, 'error': 'admin_context_required'}), 403
        rows = search_operational_users(user, body.get('query', ''), limit=body.get('limit', 20))
        return jsonify({'ok': True, 'users': _application_read_model_payload(rows)})
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid_limit'}), 400
    except Exception as e:
        logger.error('mini_app_api_operations_user_search error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/student/assignments', methods=['POST'])
def mini_app_api_student_assignments():
    """Return student assignments with canonical lifecycle categories."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None
    try:
        from app.models import User
        from app.telegram.application import build_student_assignments

        user = User.query.get(int(user_row[0]))
        if not user:
            return jsonify({'ok': False, 'error': 'not_linked'}), 404
        if not user.is_student():
            return jsonify({'ok': False, 'error': 'student_context_required'}), 403
        rows = build_student_assignments(
            user,
            status_filter=body.get('status_filter'),
            limit=body.get('limit', 100),
        )
        return jsonify({'ok': True, 'assignments': _application_read_model_payload(rows)})
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid_limit'}), 400
    except Exception as e:
        logger.error('mini_app_api_student_assignments error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/schedule', methods=['POST'])
def mini_app_api_schedule():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None
    from app.models import User, db
    from app.telegram.application import build_parent_schedule, build_student_schedule
    user = db.session.get(User, int(user_row[0]))
    if not user or not (user.is_student() or user.is_parent()):
        return jsonify({'ok': False, 'error': 'student_context_required'}), 403
    try:
        lessons = (build_student_schedule(user, limit=body.get('limit', 20))
                   if user.is_student() else build_parent_schedule(user, limit=body.get('limit', 20)))
        if lessons is None:
            return jsonify({'ok': False, 'error': 'forbidden'}), 403
        return jsonify({'ok': True, 'lessons': _application_read_model_payload(lessons)})
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid_limit'}), 400


@tg_app_bp.route('/api/progress', methods=['POST'])
def mini_app_api_progress():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None
    from app.models import User, db
    from app.telegram.application import build_parent_progress, build_student_progress
    user = db.session.get(User, int(user_row[0]))
    if not user or not (user.is_student() or user.is_parent()):
        return jsonify({'ok': False, 'error': 'student_or_parent_context_required'}), 403
    try:
        progress = (build_student_progress(user, limit=body.get('limit', 25))
                    if user.is_student() else build_parent_progress(user, limit=body.get('limit', 25)))
        if progress is None:
            return jsonify({'ok': False, 'error': 'forbidden'}), 403
        return jsonify({'ok': True, **_application_read_model_payload(progress)})
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid_limit'}), 400
    except Exception as e:
        logger.error('mini_app_api_progress error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500

@tg_app_bp.route('/api/theory/index', methods=['POST'])
def mini_app_api_theory_index():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    from app.models import User, TheoryBlock
    from app.auth.rbac_utils import has_permission

    u = User.query.get(int(user_row[0]))
    if not u or not has_permission(u, 'theory.view'):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403

    blocks = (
        TheoryBlock.query.order_by(TheoryBlock.position, TheoryBlock.id)
        .limit(300)
        .all()
    )
    items = [
        {
            'id': b.id,
            'task_number': b.task_number,
            'title': b.title or f'Задание {b.task_number}',
            'read_minutes': b.read_minutes,
        }
        for b in blocks
    ]
    return jsonify({'ok': True, 'blocks': items})


@tg_app_bp.route('/api/theory/article', methods=['POST'])
def mini_app_api_theory_article():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    from app.models import User, TheoryBlock
    from app.auth.rbac_utils import has_permission
    from app.theory.routes import _render_theory_content_html

    u = User.query.get(int(user_row[0]))
    if not u or not has_permission(u, 'theory.view'):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403

    block_id = body.get('block_id') or body.get('id')
    try:
        block_id = int(block_id)
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'bad_block_id'}), 400

    block = TheoryBlock.query.get(block_id)
    if not block:
        return jsonify({'ok': False, 'error': 'not_found'}), 404

    html = _render_theory_content_html(block.content or '')
    return jsonify({
        'ok': True,
        'id': block.id,
        'task_number': block.task_number,
        'title': block.title or f'Задание {block.task_number}',
        'html': html,
    })


@tg_app_bp.route('/api/profile', methods=['POST'])
def mini_app_api_profile():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    from app.models import db
    from core.db_models import moscow_now, User, UserProfile, UserSubscription

    uid = int(user_row[0])
    u = User.query.get(uid)
    prof = UserProfile.query.filter_by(user_id=uid).first()
    student_row = _student_row_for_user(db.session, uid)

    display_name = f'{prof.first_name or ""} {prof.last_name or ""}'.strip() if prof else ''
    display_name = display_name or (u.username if u else '')

    phone, email = None, None
    if student_row:
        st = db.session.execute(text("""
            SELECT phone, email FROM "Students" WHERE student_id = :sid LIMIT 1
        """), {'sid': int(student_row[0])}).fetchone()
        if st:
            phone, email = st[0], st[1]

    sub = (
        UserSubscription.query.filter_by(user_id=uid)
        .order_by(UserSubscription.ends_at.desc().nullslast())
        .first()
    )
    sub_summary = None
    if sub:
        sub_summary = {
            'status': sub.status,
            'ends_at': sub.ends_at.isoformat() if sub.ends_at else None,
        }

    bot_username = (os.environ.get('TELEGRAM_BOT_USERNAME') or os.environ.get('BOT_USERNAME') or '').lstrip('@')

    return jsonify({
        'ok': True,
        'profile': {
            'name': display_name,
            'username': u.username if u else None,
            'role': u.role if u else None,
            'phone': phone,
            'email': email,
            'subscription': sub_summary,
            'unlink': {
                'profile_url': _profile_unlink_hint_url(),
                'bot_unlink_command': '/unlink',
                'bot_open': f'https://t.me/{bot_username}' if bot_username else None,
            },
        },
    })


@tg_app_bp.route('/api/broadcast/create', methods=['POST'])
def mini_app_api_broadcast_create():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    uid = int(user_row[0])
    if not _is_creator_role(uid):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403

    message = (body.get('message') or body.get('message_text') or '').strip()
    if not message:
        return jsonify({'ok': False, 'error': 'empty_message'}), 400
    photo_url = (body.get('photo_url') or body.get('image_url') or '').strip() or None

    from app.models import TelegramBroadcast, db
    from app.tasks.telegram_broadcast import process_telegram_broadcast_batch

    br = TelegramBroadcast(
        created_by_user_id=uid,
        message_text=message,
        photo_url=photo_url,
        status='pending',
        recipient_scope='all_linked_students',
    )
    db.session.add(br)
    db.session.commit()
    process_telegram_broadcast_batch.delay(int(br.broadcast_id))
    return jsonify({'ok': True, 'broadcast_id': br.broadcast_id, 'status': br.status})


@tg_app_bp.route('/api/assignments', methods=['POST'])
def mini_app_api_assignments():
    """Список заданий (Submissions) ученика с фильтром по статусу."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    from app.models import db
    from core.db_models import moscow_now

    uid = int(user_row[0])
    student_row = _student_row_for_user(db.session, uid)
    if not student_row:
        return jsonify({'ok': True, 'submissions': []})

    sid = int(student_row[0])
    status_filter = body.get('status_filter')  # 'pending' | 'graded' | None (all)

    if status_filter == 'pending':
        status_clause = "AND s.status IN ('ASSIGNED','IN_PROGRESS','RETURNED')"
    elif status_filter == 'graded':
        status_clause = "AND s.status IN ('GRADED')"
    else:
        status_clause = ''

    rows = db.session.execute(text(f"""
        SELECT s.submission_id, a.title, s.status, a.deadline,
               s.submitted_at, s.updated_at
        FROM "Submissions" s
        JOIN "Assignments" a ON a.assignment_id = s.assignment_id
        WHERE s.student_id = :sid {status_clause}
        ORDER BY a.deadline ASC NULLS LAST, s.updated_at DESC
        LIMIT 50
    """), {'sid': sid}).fetchall()

    base = _external_base_url()
    items = []
    for sub_id, title, status, deadline, submitted_at, updated_at in rows:
        items.append({
            'submission_id': int(sub_id),
            'title': title or '—',
            'status': status,
            'deadline': deadline.isoformat() if deadline else None,
            'submitted_at': submitted_at.isoformat() if submitted_at else None,
            'updated_at': updated_at.isoformat() if updated_at else None,
            'url': f'{base}/submissions/{sub_id}' if base else None,
        })
    return jsonify({'ok': True, 'submissions': items})


@tg_app_bp.route('/api/profile/notifications', methods=['POST'])
def mini_app_api_profile_notifications():
    """Получить и обновить настройки уведомлений из Mini App."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    from app.models import db
    from core.db_models import moscow_now, UserProfile

    uid = int(user_row[0])
    profile = UserProfile.query.filter_by(user_id=uid).first()
    if not profile:
        return jsonify({'ok': False, 'error': 'no_profile'}), 404

    _FIELDS = [
        'telegram_notifications_enabled',
        'tg_notify_homework_checked',
        'tg_notify_homework_returned',
        'tg_notify_lesson_scheduled',
        'tg_notify_lesson_reminder',
        'tg_notify_news',
        'tg_notify_daily_digest',
        'tg_notify_subscription_expiring',
        'tg_notify_bug_report_reply',
        'tg_quiet_hours_start',
        'tg_quiet_hours_end',
    ]

    # If 'updates' key present — apply changes
    updates = body.get('updates') or {}
    if updates:
        for key, val in updates.items():
            if key in _FIELDS:
                setattr(profile, key, val)
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.error('profile_notifications update: %s', e)
            return jsonify({'ok': False, 'error': 'db_error'}), 500

    result = {f: getattr(profile, f, None) for f in _FIELDS}
    return jsonify({'ok': True, 'notifications': result})


@tg_app_bp.route('/api/creator/bug-reports', methods=['POST'])
def mini_app_api_creator_bug_reports():
    """Список баг-репортов для создателя."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    uid = int(user_row[0])
    if not _is_creator_role(uid):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403

    from app.models import db
    from core.db_models import moscow_now

    status_filter = body.get('status') or 'new'  # new|answered|closed|all
    if status_filter == 'all':
        status_clause = ''
        params: dict = {}
    else:
        status_clause = "WHERE ber.status = :status"
        params = {'status': status_filter}

    rows = db.session.execute(text(f"""
        SELECT ber.report_id, ber.message, ber.status, ber.created_at,
               ber.admin_reply, ber.replied_at, ber.screenshot_file_id,
               u.username, up.first_name, up.last_name, ber.telegram_chat_id
        FROM "BotErrorReports" ber
        LEFT JOIN "Users" u ON u.id = ber.user_id
        LEFT JOIN "UserProfiles" up ON up.user_id = ber.user_id
        {status_clause}
        ORDER BY ber.created_at DESC
        LIMIT 50
    """), params).fetchall()

    items = []
    for rid, msg, status, created_at, reply, replied_at, screenshot, uname, fname, lname, tg_cid in rows:
        name = f'{fname or ""} {lname or ""}'.strip() or uname or 'Аноним'
        items.append({
            'report_id': int(rid),
            'message': msg or '',
            'status': status,
            'created_at': created_at.isoformat() if created_at else None,
            'admin_reply': reply,
            'replied_at': replied_at.isoformat() if replied_at else None,
            'has_screenshot': screenshot is not None,
            'student_name': name,
            'telegram_chat_id': tg_cid,
        })
    return jsonify({'ok': True, 'reports': items, 'total': len(items)})


@tg_app_bp.route('/api/creator/bug-reports/reply', methods=['POST'])
def mini_app_api_creator_bug_reports_reply():
    """Ответить на баг-репорт из Mini App."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    uid = int(user_row[0])
    if not _is_creator_role(uid):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403

    report_id = body.get('report_id')
    reply_text = (body.get('reply') or '').strip()
    if not report_id or not reply_text:
        return jsonify({'ok': False, 'error': 'missing_fields'}), 400

    from app.models import db
    from core.db_models import moscow_now
    from core.db_models import BotErrorReport, moscow_now

    report = BotErrorReport.query.get(int(report_id))
    if not report:
        return jsonify({'ok': False, 'error': 'not_found'}), 404

    try:
        report.admin_reply = reply_text
        report.status = 'answered'
        report.replied_at = moscow_now()
        report.reply_sent_at = moscow_now()
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'ok': False, 'error': 'db_error'}), 500

    # Отправить студенту в TG
    if report.telegram_chat_id:
        from app.telegram.notifications import notify_bug_report_reply
        notify_bug_report_reply(
            student_chat_id=int(report.telegram_chat_id),
            report_id=int(report_id),
            reply_text=reply_text,
        )

    return jsonify({'ok': True, 'report_id': int(report_id), 'status': 'answered'})


@tg_app_bp.route('/api/creator/stats', methods=['POST'])
def mini_app_api_creator_stats():
    """Расширенная статистика платформы для создателя."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    uid = int(user_row[0])
    if not _is_creator_role(uid):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403

    from app.models import db
    from core.db_models import moscow_now

    s = db.session
    total_users = s.execute(text('SELECT COUNT(*) FROM "Users"')).scalar() or 0
    active_students = s.execute(text('SELECT COUNT(*) FROM "Students" WHERE is_active = TRUE')).scalar() or 0
    tg_linked = s.execute(text(
        'SELECT COUNT(*) FROM "UserProfiles" WHERE telegram_chat_id IS NOT NULL'
    )).scalar() or 0
    lessons_today = s.execute(text(
        "SELECT COUNT(*) FROM \"Lessons\" WHERE lesson_date >= :tstart AND lesson_date < :tend", {'tstart': (moscow_now().replace(hour=0, minute=0, second=0, microsecond=0).replace(tzinfo=None) if moscow_now().tzinfo else moscow_now().replace(hour=0, minute=0, second=0, microsecond=0)), 'tend': (moscow_now().replace(hour=0, minute=0, second=0, microsecond=0).replace(tzinfo=None) if moscow_now().tzinfo else moscow_now().replace(hour=0, minute=0, second=0, microsecond=0)) + timedelta(days=1)}
    )).scalar() or 0
    pending_sub = s.execute(text(
        "SELECT COUNT(*) FROM \"Submissions\" WHERE status IN ('SUBMITTED','NEEDS_MANUAL_REVIEW')"
    )).scalar() or 0
    active_subs = s.execute(text(
        "SELECT COUNT(*) FROM \"UserSubscriptions\" WHERE status = 'active'"
    )).scalar() or 0
    new_bug_reports = s.execute(text(
        "SELECT COUNT(*) FROM \"BotErrorReports\" WHERE status = 'new'"
    )).scalar() or 0
    broadcasts_total = s.execute(text('SELECT COUNT(*) FROM "TelegramBroadcasts"')).scalar() or 0

    return jsonify({
        'ok': True,
        'stats': {
            'total_users': total_users,
            'active_students': active_students,
            'tg_linked': tg_linked,
            'lessons_today': lessons_today,
            'pending_submissions': pending_sub,
            'active_subscriptions': active_subs,
            'new_bug_reports': new_bug_reports,
            'broadcasts_total': broadcasts_total,
        },
    })


@tg_app_bp.route('/api/creator/broadcasts', methods=['POST'])
def mini_app_api_creator_broadcasts():
    """История рассылок для создателя."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    uid = int(user_row[0])
    if not _is_creator_role(uid):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403

    from app.models import db
    from core.db_models import moscow_now

    rows = db.session.execute(text("""
        SELECT tb.broadcast_id, tb.message_text, tb.status,
               tb.total_planned, tb.sent_ok, tb.created_at, tb.completed_at,
               up.first_name
        FROM "TelegramBroadcasts" tb
        LEFT JOIN "UserProfiles" up ON up.user_id = tb.created_by_user_id
        ORDER BY tb.created_at DESC
        LIMIT 20
    """)).fetchall()

    items = []
    for bid, msg, status, total, ok_cnt, created_at, completed_at, fname in rows:
        items.append({
            'broadcast_id': int(bid),
            'message_preview': (msg or '')[:100],
            'status': status,
            'total_planned': total or 0,
            'sent_ok': ok_cnt or 0,
            'created_at': created_at.isoformat() if created_at else None,
            'completed_at': completed_at.isoformat() if completed_at else None,
            'creator_name': fname or 'Создатель',
        })
    return jsonify({'ok': True, 'broadcasts': items})


@tg_app_bp.route('/api/creator/students', methods=['POST'])
def mini_app_api_creator_students():
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    uid = int(user_row[0])
    if not _is_creator_role(uid):
        return jsonify({'ok': False, 'error': 'forbidden'}), 403

    from app.models import db
    from core.db_models import moscow_now

    rows = db.session.execute(text("""
        SELECT s.student_id, s.name, up.telegram_chat_id,
               u.last_login, up.telegram_last_interaction_at
        FROM "Students" s
        JOIN "Users" u ON u.id = s.user_id
        LEFT JOIN "UserProfiles" up ON up.user_id = u.id
        WHERE s.is_active = TRUE
        ORDER BY s.student_id DESC
        LIMIT 800
    """)).fetchall()

    items = []
    for sid, name, telegram_chat_id, last_login, tg_inter in rows:
        times = [t for t in (last_login, tg_inter) if t is not None]
        last_activity = max(times) if times else None
        items.append({
            'student_id': int(sid),
            'name': name or '—',
            'telegram_linked': telegram_chat_id is not None,
            'last_activity_at': last_activity.isoformat() if last_activity else None,
        })
    return jsonify({'ok': True, 'students': items})


# ---------------------------------------------------------------------------
# Mini App V2 Enhanced Endpoints
# ---------------------------------------------------------------------------

@tg_app_bp.route('/api/bootstrap', methods=['POST'])
def mini_app_api_bootstrap():
    """Unified fast bootstrap endpoint returning user profile, active context,
    action items, and role-specific dashboard overview in one roundtrip."""
    body = request.get_json(force=True) if request.is_json else {}
    validated, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    uid = int(user_row[0])
    try:
        from app.models import db, User, UserProfile
        from app.telegram.application import build_today_view, context_view, build_action_center

        user = db.session.get(User, uid)
        if not user:
            return jsonify({'ok': False, 'error': 'not_linked'}), 404

        req_ctx = body.get('active_context')
        from app.telegram.sessions import ecosystem_enabled
        if ecosystem_enabled() and not req_ctx:
            from app.telegram.v3.navigation import preferred_role
            req_ctx = preferred_role(uid)
        c_view = context_view(user, req_ctx)
        t_view = build_today_view(user, c_view.active_context)
        actions = build_action_center(user, c_view.active_context)

        prof = UserProfile.query.filter_by(user_id=uid).first()
        notif_settings = {
            'telegram_notifications_enabled': getattr(prof, 'telegram_notifications_enabled', True),
            'tg_notify_homework_checked': getattr(prof, 'tg_notify_homework_checked', True),
            'tg_notify_homework_returned': getattr(prof, 'tg_notify_homework_returned', True),
            'tg_notify_lesson_scheduled': getattr(prof, 'tg_notify_lesson_scheduled', True),
            'tg_notify_lesson_reminder': getattr(prof, 'tg_notify_lesson_reminder', True),
            'tg_notify_news': getattr(prof, 'tg_notify_news', True),
            'tg_notify_daily_digest': getattr(prof, 'tg_notify_daily_digest', True),
            'tg_notify_subscription_expiring': getattr(prof, 'tg_notify_subscription_expiring', True),
        }

        sub_info = None
        try:
            from app.utils.subscription_access import get_active_subscription
            sub = get_active_subscription(user)
            if sub:
                sub_info = {
                    'status': getattr(sub, 'status', 'active'),
                    'ends_at': getattr(sub, 'end_date', None).isoformat() if getattr(sub, 'end_date', None) else None,
                }
        except Exception:
            pass

        return jsonify({
            'ok': True,
            'user': {
                'id': uid,
                'username': user.username,
                'role': user.role,
                'name': f"{getattr(prof, 'first_name', '') or ''} {getattr(prof, 'last_name', '') or ''}".strip() or user.username,
                'email': getattr(user, 'email', None),
                'subscription': sub_info,
            },
            'context': _application_read_model_payload(c_view),
            'today': _application_read_model_payload(t_view),
            'actions': [_application_read_model_payload(a) for a in actions],
            'creator_mode': _is_creator_role(uid),
            'notifications': notif_settings,
        })
    except Exception as e:
        logger.error('mini_app_api_bootstrap error: %s', e, exc_info=True)
        return jsonify({'ok': False, 'error': 'server_error'}), 500


@tg_app_bp.route('/api/student/assignment/detail', methods=['POST'])
def mini_app_api_student_assignment_detail():
    """Detailed assignment and submission view for modals and drawers."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    assignment_id = body.get('assignment_id')
    if not assignment_id:
        return jsonify({'ok': False, 'error': 'missing_assignment_id'}), 400

    from app.models import db, User
    from app.telegram.assignment_access import authorized_assignment
    from app.telegram import deep_links
    uid = int(user_row[0])
    user = db.session.get(User, uid)
    access = authorized_assignment(
        user, assignment_id, submission_id=body.get('submission_id'),
        student_id=body.get('student_id'), context=body.get('active_context'),
    )
    if not access:
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    assignment, sub, role = access
    results_visible = role in {'teacher', 'tutor', 'admin', 'creator'} or bool(
        sub and sub.results_published_at
    )
    description_visible = role != 'student' or not assignment.hide_before_start or bool(sub and sub.started_at)
    return jsonify({
        'ok': True,
        'assignment': {
            'id': int(assignment.assignment_id),
            'title': assignment.title,
            'description': (assignment.description or '') if description_visible else '',
            'type': assignment.assignment_type or 'homework',
            'deadline': assignment.deadline.isoformat() if assignment.deadline else None,
            'max_score': getattr(assignment, 'max_score', 100) or 100,
            'tasks_count': len(assignment.task_ids) if getattr(assignment, 'task_ids', None) else None,
            'web_url': deep_links.assignment(assignment.assignment_id),
        },
        'submission': {
            'id': int(sub.submission_id) if sub else None,
            'status': sub.status if sub else 'ASSIGNED',
            'percentage': sub.percentage if sub and results_visible else None,
            'teacher_comment': sub.teacher_feedback if sub and results_visible and role != 'parent' else None,
            'submitted_at': sub.submitted_at.isoformat() if (sub and sub.submitted_at) else None,
            'graded_at': sub.graded_at.isoformat() if (sub and results_visible and sub.graded_at) else None,
        } if sub else None
    })


@tg_app_bp.route('/api/teacher/schedule', methods=['POST'])
def mini_app_api_teacher_schedule():
    """Upcoming lessons schedule for verified teacher / tutor contexts."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    uid = int(user_row[0])
    from datetime import datetime, timezone
    from app.models import User, Lesson, Student, db
    from app.utils.datetime_utc import coerce_to_utc
    user = db.session.get(User, uid)
    if not user or not (user.is_tutor() or user.is_creator()):
        return jsonify({'ok': False, 'error': 'teacher_context_required'}), 403

    now = datetime.now(timezone.utc)
    limit = max(1, min(int(body.get('limit', 20)), 50))
    rows = (db.session.query(Lesson, Student)
            .join(Student, Lesson.student_id == Student.student_id)
            .filter(Student.mentor_id == user.id, Lesson.lesson_date.isnot(None), Lesson.lesson_date >= now)
            .order_by(Lesson.lesson_date.asc())
            .limit(limit).all())

    items = []
    for lesson, student in rows:
        items.append({
            'lesson_id': int(lesson.lesson_id),
            'topic': lesson.topic or 'Занятие',
            'student_name': student.name or 'Ученик',
            'student_id': int(student.student_id),
            'starts_at': coerce_to_utc(lesson.lesson_date).isoformat() if lesson.lesson_date else None,
            'duration': int(lesson.duration or 60),
            'status': lesson.status or 'planned',
            'lesson_url': _lesson_room_url(int(lesson.lesson_id)),
        })
    return jsonify({'ok': True, 'schedule': items})


@tg_app_bp.route('/api/parent/child/detail', methods=['POST'])
def mini_app_api_parent_child_detail():
    """Detailed summary of a confirmed child for parent context."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    uid = int(user_row[0])
    student_id = body.get('student_id')
    if not student_id:
        return jsonify({'ok': False, 'error': 'missing_student_id'}), 400

    from datetime import datetime, timezone
    from app.models import User, Student, Lesson, Submission, Assignment, db
    from app.telegram.family_access import parent_students
    from app.telegram.assignment_access import positive_id
    from app.utils.datetime_utc import coerce_to_utc
    user = db.session.get(User, uid)
    if not user or not user.is_parent():
        return jsonify({'ok': False, 'error': 'parent_context_required'}), 403

    student_id = positive_id(student_id)
    access = parent_students(user)
    if student_id not in access:
        return jsonify({'ok': False, 'error': 'foreign_child_forbidden'}), 403

    student = db.session.get(Student, student_id)
    if not student:
        return jsonify({'ok': False, 'error': 'not_found'}), 404

    now = datetime.now(timezone.utc)
    schedule_ids = parent_students(user, 'schedule')
    lessons = (db.session.query(Lesson)
               .filter(Lesson.student_id == student.student_id, Lesson.student_id.in_(schedule_ids),
                       Lesson.lesson_date.isnot(None), Lesson.lesson_date >= now)
               .order_by(Lesson.lesson_date.asc())
               .limit(5).all())

    subs = (db.session.query(Submission, Assignment)
            .join(Assignment, Submission.assignment_id == Assignment.assignment_id)
            .filter(Submission.student_id == student.student_id, access[student_id] == 'full', Assignment.is_active.is_(True))
            .order_by(Submission.updated_at.desc().nullslast())
            .limit(10).all())

    active_count = sum(1 for s, _ in subs if str(s.status).upper() in {'ASSIGNED', 'IN_PROGRESS', 'RETURNED'})
    graded_scores = [float(s.percentage) for s, _ in subs if s.percentage is not None and s.results_published_at]

    return jsonify({
        'ok': True,
        'student': {
            'student_id': int(student.student_id),
            'access_level': access[student_id],
            'name': student.name,
            'target_score': student.target_score,
            'active_assignments_count': active_count,
            'average_score': round(sum(graded_scores)/len(graded_scores), 1) if graded_scores else None,
        },
        'lessons': [{
            'lesson_id': int(l.lesson_id),
            'topic': l.topic or 'Урок',
            'starts_at': coerce_to_utc(l.lesson_date).isoformat() if l.lesson_date else None,
            'duration': int(l.duration or 60),
            'status': l.status or 'planned',
        } for l in lessons],
        'assignments': [{
            'id': int(a.assignment_id),
            'title': a.title,
            'status': s.status,
            'deadline': coerce_to_utc(a.deadline).isoformat() if a.deadline else None,
            'percentage': s.percentage if s.results_published_at else None,
        } for s, a in subs],
    })


@tg_app_bp.route('/api/operations/health', methods=['POST'])
def mini_app_api_operations_health():
    """Operational health status for admin and creator contexts."""
    body = request.get_json(force=True) if request.is_json else {}
    _, user_row, err = resolve_user_from_init_data(body)
    if err:
        code = 404 if err == 'not_linked' else 403 if err != 'server_error' else 500
        return jsonify({'ok': False, 'error': err}), code
    assert user_row is not None

    uid = int(user_row[0])
    from app.models import User, db
    user = db.session.get(User, uid)
    if not user or not (_is_creator_role(uid) or user.is_admin()):
        return jsonify({'ok': False, 'error': 'admin_context_required'}), 403

    from app.telegram.application import build_operational_summary
    from core.db_models import TelegramDelivery

    summary = build_operational_summary(user)
    stats = _application_read_model_payload(summary) if summary else {}

    deliveries_by_status = dict(db.session.query(
        TelegramDelivery.status, db.func.count(TelegramDelivery.delivery_id)
    ).group_by(TelegramDelivery.status).all())

    return jsonify({
        'ok': True,
        'summary': stats,
        'deliveries': deliveries_by_status,
        'bot_version': 'v3',
    })
