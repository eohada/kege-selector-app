"""
Основные маршруты приложения
"""
import logging
import json
import shutil
from urllib.parse import urlparse
from flask import abort, render_template, request, send_from_directory, flash, redirect, url_for, make_response, current_app, jsonify, session
from flask_login import login_required, login_user, logout_user
import os
from datetime import datetime, timedelta, timezone

from app.main import main_bp
from app.models import Student, Lesson, Tasks, UsageHistory, SkippedTasks, BlacklistTasks, db, moscow_now
from app.models import User, UserProfile, Enrollment, FamilyTie, UserConsent, StudentCourseEnrollment
from app.students.forms import normalize_school_class
from app.auth.rbac_utils import get_user_scope, apply_data_scope
from app.utils.release_notes import build_release_notes_text, RELEASE_VERSION
from sqlalchemy import func, or_
from core.audit_logger import audit_logger
from flask_login import current_user
from app import csrf
from app.runtime_state import db_is_ready, migrations_are_ready, redis_ping, socketio_is_ready
from app.utils.schema_contract import schema_contract_is_ready
from app.utils.login_session import parse_login_session_user_id

def _is_dev_impersonation_allowed() -> bool:
    """Enable the development role switcher only in tests or explicit local mode."""
    env = (
        current_app.config.get('ENVIRONMENT')
        or os.environ.get('ENVIRONMENT')
        or current_app.config.get('ENV')
        or os.environ.get('FLASK_ENV')
        or ''
    ).strip().lower()
    if env == 'production':
        return False
    if current_app.config.get('TESTING'):
        return True
    if env not in {'local', 'development', 'dev', 'sandbox'}:
        return False
    flag = current_app.config.get('BOOSTUDY_DEV_IMPERSONATION', os.environ.get('BOOSTUDY_DEV_IMPERSONATION', '0'))
    return str(flag).strip().lower() in {'1', 'true', 'yes', 'on', 'enabled'}


def get_active_role():
    """
    Возвращает активную роль пользователя для отображения интерфейса:
    В режиме dev-имперсонации может отдавать session['sandbox_role'] (если задана панелью Dev Role Switcher),
    иначе возвращает current_user.role (или 'student').
    Для серверных проверок безопасности (RBAC) всегда используется current_user.role.
    """
    from flask import session, current_app
    if (
        _is_dev_impersonation_allowed()
        and current_user
        and current_user.is_authenticated
        and session.get('dev_actor_id') == str(current_user.get_id())
    ):
        sandbox_role = session.get('sandbox_role')
        if sandbox_role:
            return sandbox_role
    if current_user and current_user.is_authenticated:
        return getattr(current_user, 'role', 'student')
    return 'student'


@main_bp.context_processor
def inject_active_role():
    return {
        'get_active_role': get_active_role,
        'show_dev_tools': _is_dev_impersonation_allowed(),
    }


@main_bp.route('/landing/preview')
def landing_rebirth_preview():
    """Изолированный просмотр новой публичной сцены вне production."""
    environment = {
        (os.environ.get('ENVIRONMENT') or '').strip().lower(),
        (os.environ.get('FLASK_ENV') or '').strip().lower(),
        (current_app.config.get('ENV') or '').strip().lower(),
        (current_app.config.get('ENVIRONMENT') or '').strip().lower(),
    }
    preview_environments = {'local', 'development', 'dev', 'sandbox', 'preview', 'staging', 'test'}
    hostname = request.host.split(':', 1)[0].strip('[]').lower()
    is_loopback_host = hostname in {'localhost', '127.0.0.1'} or request.host.startswith('[::1]')
    production = bool(environment & {'production', 'prod'})
    if (production and not is_loopback_host) or not (
        current_app.debug or current_app.testing or environment & preview_environments or is_loopback_host
    ):
        abort(404)
    template = 'landing_rebirth_preview_2_3.html' if request.args.get('sprint') == '2.3' else 'landing_rebirth_preview.html'
    return render_template(template)


@main_bp.before_app_request
def track_student_section_visits():
    try:
        if not current_user or not getattr(current_user, 'is_authenticated', False):
            return
        try:
            role = getattr(current_user, 'role', None)
        except Exception:
            return
        if role != 'student':
            return
        path = request.path
        sec = None
        if path.startswith('/workspace/profile') or path.startswith('/profile') or path.startswith('/user/profile'):
            sec = 'profile'
        elif path.startswith('/assignments') or path.startswith('/task-workspace') or path.startswith('/trainer'):
            sec = 'tasks'
        elif path.startswith('/theory'):
            sec = 'theory'
        elif path.startswith('/lesson') or path.startswith('/schedule'):
            sec = 'lessons'
        elif path in ['/workspace', '/', '/dashboard']:
            sec = 'dashboard'

        if sec:
            visited = set(session.get('visited_sections', []))
            if sec not in visited:
                visited.add(sec)
                session['visited_sections'] = list(visited)
                if len(visited) >= 5:
                    from core.db_models import Student
                    from app.utils.achievement_service import process_achievement_event
                    uid = getattr(current_user, 'id', None)
                    if uid:
                        student = Student.query.filter_by(user_id=int(uid)).first()
                        if student:
                            process_achievement_event(student, 'secret_all_sections', commit=True)
    except Exception:
        pass


base_dir = os.path.abspath(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))


def _regular_student_filter():
    from app.utils.qa_visibility import QA_MODE_ALL, QA_MODE_QA, get_qa_visibility_mode
    qa_mode = get_qa_visibility_mode()
    filters = [
        or_(Student.user_id.is_(None), User.id.is_(None), User.is_demo_user.is_(False)),
    ]
    if qa_mode == QA_MODE_QA:
        filters.append(User.is_qa_pool.is_(True))
    elif qa_mode != QA_MODE_ALL:
        filters.append(or_(Student.user_id.is_(None), User.id.is_(None), User.is_qa_pool.is_(False)))
    return tuple(filters)


@main_bp.route('/api/creator/qa-visibility', methods=['GET', 'POST'])
@login_required
def api_creator_qa_visibility():
    """Получить или переключить серверный режим видимости QA-данных (real | qa | all)."""
    from app.utils.qa_visibility import (
        QA_MODE_LABELS,
        can_toggle_qa_visibility,
        get_qa_visibility_mode,
        set_qa_visibility_mode,
    )
    if not can_toggle_qa_visibility(current_user):
        return jsonify({'success': False, 'error': 'Недостаточно прав'}), 403
    if request.method == 'GET':
        mode = get_qa_visibility_mode(current_user)
        return jsonify({'success': True, 'mode': mode, 'label': QA_MODE_LABELS.get(mode, mode)})
    data = request.get_json(silent=True) or {}
    try:
        mode = set_qa_visibility_mode(str(data.get('mode') or ''), current_user)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except PermissionError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 403
    return jsonify({'success': True, 'mode': mode, 'label': QA_MODE_LABELS.get(mode, mode)})


@main_bp.route('/api/presence/ping', methods=['GET', 'POST'])
@login_required
def presence_ping():
    """Heartbeat для онлайн-статуса. GET — без CSRF (удобно для fetch из base.html)."""
    try:
        page_path = ''
        page_endpoint = ''
        if request.method == 'POST':
            payload = request.get_json(silent=True) or {}
            page_path = (payload.get('path') or '').strip()
            page_endpoint = (payload.get('endpoint') or '').strip()
        if not page_path:
            page_path = (request.args.get('path') or request.headers.get('X-Page-Path') or '').strip()
        # Пустой path или подстановка request.path давали /api/presence/ping → всегда fallback active_teacher.
        if (not page_path) or (not page_path.startswith('/')) or page_path.startswith('/api/'):
            ref = (request.headers.get('Referer') or '').strip()
            if ref:
                try:
                    cand = (urlparse(ref).path or '').strip()
                    if cand.startswith('/') and not cand.startswith('/api/'):
                        page_path = cand
                except Exception:
                    pass
        if not page_path or not page_path.startswith('/'):
            page_path = '/'
        elif page_path.startswith('/api/'):
            page_path = '/'
        if not page_endpoint:
            page_endpoint = (request.args.get('endpoint') or request.headers.get('X-Page-Endpoint') or '').strip()

        from app.utils.hooks import resolve_presence_activity

        now = moscow_now()
        new_key, new_text = resolve_presence_activity(current_user, page_endpoint, page_path)
        current_user.presence_last_seen_at = now
        current_user.presence_activity_key = new_key
        current_user.presence_activity_text = new_text
        current_user.presence_updated_at = now
        
        db.session.commit()

        try:
            sio = current_app.socketio
            if sio is not None:
                sio.emit(
                    'presence_update',
                    {'user_id': current_user.id, 'online': True, 'activity': new_text},
                    room=f'presence:{current_user.id}',
                    namespace='/presence',
                )
        except Exception:
            pass

        return jsonify({'success': True, 'online': True, 'activity': new_text})
    except Exception:
        db.session.rollback()
        return jsonify({'success': False}), 500


@main_bp.route('/api/presence/user/<int:user_id>', methods=['GET'])
@login_required
def presence_user(user_id):
    """Получить текущий статус присутствия и активность указанного пользователя."""
    import datetime as _dt
    try:
        # filter_by избегает identity-map кэша, гарантирует свежие данные из БД
        user = User.query.filter_by(id=user_id).first()
        if not user:
            return jsonify({'error': 'not_found'}), 404

        online = False
        last_seen_seconds_ago = None
        last_seen_label = ''

        seen = user.presence_last_seen_at
        if seen is not None:
            try:
                # psycopg2 сохраняет tz-aware в TIMESTAMP WITHOUT TIME ZONE как UTC naive.
                # Поэтому сравниваем: datetime.utcnow() vs seen (naive UTC).
                if getattr(seen, 'tzinfo', None) is not None:
                    now_utc = _dt.datetime.now(_dt.timezone.utc)
                    delta_sec = (now_utc - seen.astimezone(_dt.timezone.utc)).total_seconds()
                else:
                    now_utc_naive = _dt.datetime.utcnow()
                    delta_sec = (now_utc_naive - seen).total_seconds()
                delta_sec = max(0.0, delta_sec)
                online = delta_sec <= 120
                last_seen_seconds_ago = int(delta_sec)
                if delta_sec < 60:
                    last_seen_label = 'только что'
                elif delta_sec < 3600:
                    last_seen_label = f'{int(delta_sec) // 60} мин. назад'
                elif delta_sec < 86400:
                    last_seen_label = f'{int(delta_sec) // 3600} ч. назад'
                else:
                    last_seen_label = f'{int(delta_sec) // 86400} д. назад'
            except Exception:
                pass

        activity = user.get_live_activity_text() or ''
        return jsonify({
            'user_id': user_id,
            'online': online,
            'activity': activity,
            'last_seen_seconds_ago': last_seen_seconds_ago,
            'last_seen_label': last_seen_label,
        })
    except Exception:
        return jsonify({'error': 'server_error'}), 500


@main_bp.route('/legal')
def legal_hub():
    """Правовой хаб: список всех документов и реквизиты"""
    return render_template('legal_hub.html')


def _serve_legal_pdf(filename: str):
    """Отдаёт официальный PDF-документ с Content-Disposition: inline."""
    from flask import send_from_directory
    docs_dir = os.path.join(current_app.static_folder, 'documents')
    resp = send_from_directory(docs_dir, filename, mimetype='application/pdf', as_attachment=False)
    resp.headers['Content-Disposition'] = f'inline; filename="{filename}"'
    return resp


@main_bp.route('/legal/offer')
def legal_offer():
    """Публичная оферта — открытие официального PDF"""
    return _serve_legal_pdf('offer.pdf')


@main_bp.route('/legal/privacy')
def legal_privacy():
    """Политика обработки персональных данных — открытие официального PDF"""
    return _serve_legal_pdf('privacy.pdf')


@main_bp.route('/legal/consent')
def legal_consent():
    """Согласие на обработку персональных данных — открытие официального PDF"""
    return _serve_legal_pdf('consent.pdf')


@main_bp.route('/favicon.ico')
def favicon():
    # Prevent noisy 404s in console. We reuse the existing logo as a favicon.
    return redirect(url_for('static', filename='icons/BooStudyLogo1-Photoroom.png'))


@main_bp.route('/legal/accept', methods=['POST'])
@login_required
def legal_accept():
    """Зафиксировать согласие пользователя с документом."""
    doc = (request.form.get('document_key') or '').strip().lower()
    version = (request.form.get('version') or '2026-10-18').strip()
    if doc not in {'offer', 'privacy', 'consent', 'pd_consent', 'analytics'}:
        flash('Некорректный документ.', 'danger')
        return redirect(url_for('main.dashboard'))

    try:
        ip = request.headers.get('X-Forwarded-For', request.remote_addr)
        if ip and ',' in ip:
            ip = ip.split(',')[0].strip()
        consent = UserConsent(
            user_id=current_user.id,
            document_key=doc,
            version=version,
            ip_address=ip,
            user_agent=request.headers.get('User-Agent', '')[:500],
        )
        db.session.add(consent)
        db.session.commit()
    except Exception:
        db.session.rollback()

    flash('Согласие сохранено.', 'success')
    return redirect(url_for('main.dashboard'))

@main_bp.route('/health')
def health_check():
    """
    Простейший endpoint для проверки работоспособности приложения
    Не требует авторизации и не использует БД
    """
    try:
        from flask import jsonify
        return jsonify({
            'status': 'OK',
            'message': 'Application is running',
            'environment': os.environ.get('ENVIRONMENT', 'unknown'),
            'database_url_set': 'YES' if os.environ.get('DATABASE_URL') else 'NO',
            'timestamp': datetime.now().isoformat()
        }), 200
    except Exception as e:
        from flask import jsonify
        return jsonify({
            'status': 'ERROR',
            'error': str(e)
        }), 200


@main_bp.route('/ready')
def readiness_check():
    """
    Readiness probe: only returns OK when the app can accept traffic.
    """
    checks = {
        'db': db_is_ready(),
        'redis': redis_ping(),
        'migrations': migrations_are_ready(),
        'schema': schema_contract_is_ready(),
        'socketio': socketio_is_ready(),
    }
    ok = all(checks.values())
    return jsonify({
        'status': 'OK' if ok else 'NOT_READY',
        'checks': checks,
        'environment': os.environ.get('ENVIRONMENT', 'unknown'),
        'timestamp': datetime.now().isoformat(),
    }), (200 if ok else 503)


@main_bp.route('/parent/dashboard')
@main_bp.route('/parent/parent/dashboard')
@login_required
def parent_dashboard_alias():
    """
    Alias для родительского дашборда (исторические/короткие URL).
    Канонический роут живёт в blueprint `parents` (с url_prefix '/parents').
    """
    return redirect(url_for('main.parents_dashboard', **request.args.to_dict(flat=True)))

@main_bp.route('/setup/first-user', methods=['GET', 'POST'])
def setup_first_user():
    """
    Временный endpoint для создания первого пользователя в пустой базе
    Работает только если в базе нет пользователей (для безопасности)
    После создания первого пользователя этот endpoint автоматически отключается
    """
    import hmac
    import ipaddress
    from flask import abort, current_app, jsonify, request
    from werkzeug.security import generate_password_hash
    from core.db_models import moscow_now

    environment = (os.environ.get('ENVIRONMENT') or current_app.config.get('ENVIRONMENT') or 'local').strip().lower()
    setup_token = (os.environ.get('FIRST_USER_SETUP_TOKEN') or '').strip()
    try:
        is_loopback = ipaddress.ip_address(request.remote_addr or '').is_loopback
    except ValueError:
        is_loopback = False
    if environment == 'production' or not setup_token or not is_loopback:
        abort(404)

    if request.method == 'GET':
        abort(404)
    data = request.get_json(silent=True) if request.is_json else request.form
    data = data if data is not None else {}
    provided_token = (data.get('setup_token') or request.headers.get('X-First-User-Setup-Token') or '').strip()
    if not hmac.compare_digest(provided_token, setup_token):
        return jsonify({'success': False, 'error': 'Not found'}), 404
    
    try:
        try:
            user_count = User.query.count()
        except Exception as db_error:
            logger.error('First-user setup database check failed (%s)', type(db_error).__name__)
            return jsonify({
                'success': False,
                'error': 'Database check failed'
            }), 500
        
        if user_count > 0:
            return jsonify({
                'success': False,
                'error': 'Users already exist. This endpoint is disabled for security.',
                'user_count': user_count
            }), 403
        
        username = data.get('username', '').strip()
        password = data.get('password', '')
        role = 'creator'
        if not username:
            return jsonify({'success': False, 'error': 'Username is required'}), 400
        
        if not password:
            return jsonify({'success': False, 'error': 'Password is required'}), 400
        
        if len(password) < 12 or len(password) > 128:
            return jsonify({'success': False, 'error': 'Password must be between 12 and 128 characters'}), 400
        
        try:
            if User.query.filter_by(username=username).first():
                return jsonify({'success': False, 'error': 'Username already exists'}), 409
        except Exception as db_error:
            logger.error('First-user setup username check failed (%s)', type(db_error).__name__)
            return jsonify({
                'success': False,
                'error': 'Database check failed'
            }), 500
        
        try:
            user = User(
                username=username,
                email=None,
                password_hash=generate_password_hash(password),
                role=role,
                is_active=True,
                created_at=moscow_now()
            )
            db.session.add(user)
            db.session.commit()
        except Exception as db_error:
            db.session.rollback()
            logger.error('First-user setup account creation failed (%s)', type(db_error).__name__)
            return jsonify({
                'success': False,
                'error': 'Could not create first user'
            }), 500
        
        logger.warning('First-user setup completed in a non-production environment.')
        return jsonify({
            'success': True,
            'message': 'First user created successfully',
            'role': role,
            'note': 'This one-time setup route is now disabled because a user exists.'
        }), 201
        
    except Exception as e:
        db.session.rollback()
        logger.error('First-user setup failed (%s)', type(e).__name__)
        return jsonify({
            'success': False,
            'error': 'First-user setup failed'
        }), 500

@main_bp.route('/')
@main_bp.route('/landing')
def landing():
    """Гостевая страница (landing page) - доступна без авторизации"""
    is_admin_env = os.environ.get('ENVIRONMENT') == 'admin' or (request.host or '').split(':')[0].lower().startswith('admin.')
    if is_admin_env:
        return redirect(url_for('remote_admin.dashboard'))
    # На демо-сайте или при заходе на демо-хост — только если включен концепт демо
    is_demo = current_app.config.get('DEMO_SITE') and current_app.config.get('ENABLE_DEMO_CONCEPT', False)
    if not is_demo and current_app.config.get('DEMO_HOST') and current_app.config.get('ENABLE_DEMO_CONCEPT', False):
        req_host = (request.host or '').split(':')[0].lower()
        is_demo = req_host == current_app.config.get('DEMO_HOST')
    if is_demo:
        return render_template('demo_choose.html')

    # Cache rendered guest landing HTML in Redis for 90s (never cache authenticated users or query params)
    if not current_user.is_authenticated and not request.args:
        cache_key = 'boostudy:landing:guest_html:v1'
        rclient = current_app.extensions.get('redis_client') if hasattr(current_app, 'extensions') else None
        if rclient is None:
            redis_url = current_app.config.get('REDIS_URL') or os.environ.get('REDIS_URL') or ''
            if redis_url:
                try:
                    import redis as _redis_mod
                    rclient = _redis_mod.from_url(redis_url, socket_timeout=0.5, socket_connect_timeout=0.5, decode_responses=True)
                    current_app.extensions['redis_client'] = rclient
                except Exception:
                    rclient = None
        if rclient is not None:
            try:
                cached_html = rclient.get(cache_key)
                if cached_html:
                    resp = make_response(cached_html, 200)
                    resp.headers['Content-Type'] = 'text/html; charset=utf-8'
                    resp.headers['X-Guest-Cache'] = 'HIT'
                    return resp
            except Exception:
                pass
        rendered = render_template('landing.html')
        if rclient is not None:
            try:
                rclient.setex(cache_key, 90, rendered)
            except Exception:
                pass
        resp = make_response(rendered, 200)
        resp.headers['Content-Type'] = 'text/html; charset=utf-8'
        resp.headers['X-Guest-Cache'] = 'MISS'
        return resp
    return render_template('landing.html')


@main_bp.route('/index')
@main_bp.route('/home')
def index():
    """Главная страница с описанием платформы"""
    is_admin_env = os.environ.get('ENVIRONMENT') == 'admin' or (request.host or '').split(':')[0].lower().startswith('admin.')
    if is_admin_env:
        return redirect(url_for('remote_admin.dashboard'))

    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    return redirect(url_for('main.landing'))

@main_bp.route('/teacher/student/<int:student_id>')
@login_required
def main_student_profile(student_id):
    from app.students.routes import student_profile
    return student_profile(student_id)

@main_bp.route('/preparation')
@login_required
def preparation_mode_page():
    """Страница-заглушка режима подготовки платформы (Launch Mode)"""
    from core.db_models import SystemSetting
    custom_title = SystemSetting.get_value('preparation_mode_title', '')
    custom_msg = SystemSetting.get_value('preparation_mode_message', '')
    return render_template(
        'sandbox/preparation.html',
        custom_title=custom_title,
        custom_msg=custom_msg
    )


@main_bp.route('/dev/ui')
def ui_showcase():
    """Development-only visual catalog for BooStudy design primitives."""
    if not (
        current_app.config.get('DEBUG')
        or current_app.config.get('TESTING')
        or os.getenv('BOOSTUDY_UI_DEV') == '1'
    ):
        abort(404)
    return render_template('dev/ui.html')


@main_bp.route('/students', endpoint='students')
@main_bp.route('/teacher/students', endpoint='teacher_students')
@main_bp.route('/teacher/dashboard', endpoint='teacher_dashboard')
@main_bp.route('/dashboard', endpoint='dashboard')
@login_required
def dashboard():
    """Главная страница (dashboard) со списком студентов или дашбордом преподавателя"""
    active_role = get_active_role()
    if request.path == '/teacher/dashboard' and active_role == 'student':
        return redirect(url_for('main.dashboard'))

    if active_role == 'parent' or (current_user.is_parent() and active_role not in ['tutor', 'teacher', 'admin', 'creator']):
        return parents_dashboard()
    
    if active_role == 'student' or (current_user.role == 'student' and active_role not in ['tutor', 'teacher', 'admin', 'creator']):
        return student_dashboard()

    # Дашборд преподавателя при переходе на /dashboard (без параметров поиска по ученикам)
    is_dashboard_path = request.path in ['/dashboard', '/teacher/dashboard']
    has_student_filters = any(k in request.args for k in ['search', 'category', 'show_archive', 'student_scope', 'scope', 'page'])
    if is_dashboard_path and not has_student_filters:
        from app.main.teacher_dashboard_service import get_teacher_dashboard_data
        data = get_teacher_dashboard_data(current_user)
        return render_template('sandbox/dashboard_teacher.html', **data)
    
    if current_user.is_designer():
        pass  # Продолжаем выполнение, покажем пустой dashboard
    elif current_user.role == 'tester' and not current_user.is_chief_tester():
        pass  # Продолжаем выполнение, покажем пустой dashboard
    
    search_query = request.args.get('search', '').strip()
    category_filter = request.args.get('category', '')
    show_archive = request.args.get('show_archive', 'false').lower() == 'true'  # Параметр для просмотра архива
    from app.utils.qa_visibility import QA_MODE_ALL, QA_MODE_QA, apply_lesson_qa_filter, apply_user_qa_filter, get_qa_visibility_mode
    qa_mode = get_qa_visibility_mode(current_user)
    raw_student_scope = (request.args.get('student_scope') or '').strip().lower()
    if raw_student_scope in {'regular', 'test', 'demo'}:
        student_scope = raw_student_scope
    elif qa_mode == QA_MODE_QA:
        student_scope = 'test'
    else:
        student_scope = 'regular'

    view_scope = request.args.get('scope', 'my').strip().lower()

    students = []
    all_users_list = []
    student_tg_status = {}
    pagination = None
    scope = {'can_see_all': False, 'student_ids': [], 'student_user_ids': [], 'student_pk_ids': []}
    try:
        scope = get_user_scope(current_user)
    except Exception as e:
        logger.warning(f"Error in get_user_scope: {e}")
        scope = {'can_see_all': False, 'student_ids': [], 'student_user_ids': [], 'student_pk_ids': []}

    if not scope.get('can_see_all'):
        view_scope = 'my'

    try:
        if view_scope == 'users':
            all_users_list = apply_user_qa_filter(
                User.query.options(db.joinedload(User.profile)),
                actor=current_user,
            ).order_by(User.id.desc()).all()
            for u in all_users_list:
                p = getattr(u, 'profile', None)
                if p and p.telegram_chat_id:
                    student_tg_status[u.id] = {'state': 'linked', 'label': p.telegram_id or 'TG привязан'}
                elif p and p.telegram_id:
                    student_tg_status[u.id] = {'state': 'pending', 'label': f'{p.telegram_id} без бота'}
                else:
                    student_tg_status[u.id] = {'state': 'none', 'label': 'TG нет'}
        else:
            # Гарантированное авто-создание профилей Student только для АКТИВНЫХ пользователей с ролью student
            student_users = User.query.filter(User.role == 'student', User.is_active.is_(True)).all()
            existing_st_uids = {s.user_id for s in Student.query.all() if s.user_id}
            new_st_created = False
            for su in student_users:
                if su.id not in existing_st_uids:
                    st_obj = Student(
                        user_id=su.id,
                        name=su.full_name or su.username,
                        is_active=True,
                    )
                    db.session.add(st_obj)
                    new_st_created = True
            if new_st_created:
                db.session.commit()

            if show_archive:
                query = Student.query.options(db.joinedload(Student.user)).outerjoin(User, Student.user_id == User.id).filter(
                    or_(Student.is_active == False, User.is_active == False)
                )
            else:
                from app.utils.qa_visibility import apply_active_student_user_filter
                query = apply_active_student_user_filter(
                    Student.query.options(db.joinedload(Student.user)).outerjoin(User, Student.user_id == User.id)
                )

            if view_scope == 'my' or not scope.get('can_see_all'):
                visible_user_ids = scope.get('student_user_ids') or scope.get('student_ids') or []
                visible_pk_ids = scope.get('student_pk_ids') or []
                conds = [
                    Student.mentor_id == current_user.id,
                    Student.user_id == current_user.id,
                ]
                if visible_user_ids:
                    conds.append(Student.user_id.in_(visible_user_ids))
                if visible_pk_ids:
                    conds.append(Student.student_id.in_(visible_pk_ids))
                query = query.filter(or_(*conds))

            if student_scope == 'test':
                query = query.filter(User.is_qa_pool.is_(True))
            elif student_scope == 'demo':
                query = query.filter(User.is_demo_user.is_(True))
            else:
                query = query.filter(*_regular_student_filter())

            if search_query:
                search_pattern = f'%{search_query}%'
                filters = [Student.name.ilike(search_pattern)]
                query = query.filter(or_(*filters))

            page = request.args.get('page', 1, type=int) or 1
            per_page = 50
            pagination = query.order_by(Student.student_id.desc()).paginate(page=page, per_page=per_page, error_out=False)
            students = pagination.items if pagination else []

        student_user_ids = [s.user_id for s in students if getattr(s, 'user_id', None)]
        if student_user_ids:
            profiles = UserProfile.query.filter(UserProfile.user_id.in_(student_user_ids)).all()
            by_user_id = {p.user_id: p for p in profiles}
            for student in students:
                profile = by_user_id.get(student.user_id)
                if not profile:
                    student_tg_status[student.student_id] = {'state': 'none', 'label': 'TG нет'}
                elif profile.telegram_chat_id:
                    student_tg_status[student.student_id] = {
                        'state': 'linked',
                        'label': profile.telegram_id or 'TG привязан',
                    }
                elif profile.telegram_id:
                    student_tg_status[student.student_id] = {
                        'state': 'pending',
                        'label': f'{profile.telegram_id} без бота',
                    }
                else:
                    student_tg_status[student.student_id] = {'state': 'none', 'label': 'TG нет'}
    except Exception as e:
        logger.error(f"Error fetching student list in dashboard: {e}", exc_info=True)
        students = []
        student_tg_status = {}
        pagination = None

    base_is_active = not show_archive
    
    count_query = Student.query.outerjoin(User, Student.user_id == User.id).filter(Student.is_active == base_is_active)
    if student_scope == 'test':
        count_query = count_query.filter(User.is_qa_pool.is_(True))
    elif student_scope == 'demo':
        count_query = count_query.filter(User.is_demo_user.is_(True))
    elif student_scope == 'regular':
        count_query = count_query.filter(*_regular_student_filter())
    if not scope['can_see_all']:
        s_ids = scope.get('student_ids') or []
        count_query = count_query.filter(
            or_(
                Student.user_id.in_(s_ids),
                Student.student_id.in_(s_ids),
                Student.mentor_id == current_user.id
            )
        )

    try:
        total_students = count_query.count()
    except Exception as e:
        logger.warning(f"Error counting total students: {e}")
        total_students = 0

    # Category tab counters must stay global for regular active students,
    # regardless of which scope tab is currently open.
    try:
        category_stats_query = db.session.query(
            Student.category,
            func.count(Student.student_id).label('count')
        ).outerjoin(User, Student.user_id == User.id).filter(Student.is_active == base_is_active)
        category_stats_query = category_stats_query.filter(*_regular_student_filter())

        if not scope['can_see_all']:
            s_ids = scope.get('student_ids') or []
            category_stats_query = category_stats_query.filter(
                or_(
                    Student.user_id.in_(s_ids),
                    Student.student_id.in_(s_ids),
                    Student.mentor_id == current_user.id
                )
            )

        category_stats = category_stats_query.group_by(Student.category).all()
        category_dict = {cat[0]: cat[1] for cat in category_stats if cat[0]}
        ege_students = category_dict.get('ЕГЭ', 0)
        oge_students = category_dict.get('ОГЭ', 0)
        levelup_students = category_dict.get('ЛЕВЕЛАП', 0)
        programming_students = category_dict.get('ПРОГРАММИРОВАНИЕ', 0)
    except Exception as e:
        logger.warning(f"Error getting category statistics: {e}")
        ege_students = 0
        oge_students = 0
        levelup_students = 0
        programming_students = 0
    
    try:
        lesson_query = apply_lesson_qa_filter(
            db.session.query(
                Lesson.status,
                func.count(Lesson.lesson_id).label('count')
            ),
            actor=current_user,
        )
        
        if not scope['can_see_all'] and scope['student_ids']:
            from app.utils.qa_visibility import apply_active_student_user_filter
            accessible_students = apply_active_student_user_filter(
                Student.query.filter(Student.user_id.in_(scope['student_ids']))
            ).all()
            accessible_student_ids = [s.student_id for s in accessible_students]
            lesson_query = lesson_query.filter(Lesson.student_id.in_(accessible_student_ids))
        elif not scope['can_see_all']:
            accessible_student_ids = []
        else:
            accessible_student_ids = None
        
        lesson_stats = lesson_query.group_by(Lesson.status).all()
        
        lesson_stats_dict = {stat[0]: stat[1] for stat in lesson_stats}
        total_lessons = sum(lesson_stats_dict.values())
        completed_lessons = lesson_stats_dict.get('completed', 0)
        planned_lessons = lesson_stats_dict.get('planned', 0)
        in_progress_lessons = lesson_stats_dict.get('in_progress', 0)
        cancelled_lessons = lesson_stats_dict.get('cancelled', 0)
    except Exception as e:
        logger.warning(f"Error getting lesson statistics: {e}")
        accessible_student_ids = []
        total_lessons = 0
        completed_lessons = 0
        planned_lessons = 0
        in_progress_lessons = 0
        cancelled_lessons = 0
    
    try:
        archived_students_count = (
            Student.query.outerjoin(User, Student.user_id == User.id)
            .filter(Student.is_active == False)
            .filter(*_regular_student_filter())
            .count()
        )
    except Exception as e:
        logger.warning(f"Error counting archived students: {e}")
        archived_students_count = 0

    try:
        regular_students_count = (
            Student.query.outerjoin(User, Student.user_id == User.id)
            .filter(Student.is_active == True)
            .filter(*_regular_student_filter())
            .count()
        )
        test_students_count = (
            Student.query.join(User, Student.user_id == User.id)
            .filter(Student.is_active == True, User.is_qa_pool.is_(True))
            .count()
        )
        demo_students_count = (
            Student.query.join(User, Student.user_id == User.id)
            .filter(Student.is_active == True, User.is_demo_user.is_(True))
            .count()
        )
    except Exception as e:
        logger.warning(f"Error counting student scopes: {e}")
        regular_students_count = total_students if student_scope == 'regular' else 0
        test_students_count = total_students if student_scope == 'test' else 0
        demo_students_count = total_students if student_scope == 'demo' else 0
    
    try:
        if current_user.is_student() or current_user.is_parent() or current_user.is_designer() or (current_user.role == 'tester' and not current_user.is_chief_tester()):
            total_tasks = 0
            accepted_tasks_count = 0
            skipped_tasks_count = 0
            blacklisted_tasks_count = 0
        else:
            total_tasks = Tasks.query.count()
            accepted_tasks_count = db.session.query(func.count(func.distinct(UsageHistory.task_fk))).scalar() or 0
            skipped_tasks_count = db.session.query(func.count(func.distinct(SkippedTasks.task_fk))).scalar() or 0
            blacklisted_tasks_count = db.session.query(func.count(func.distinct(BlacklistTasks.task_fk))).scalar() or 0
    except Exception as e:
        logger.warning(f"Error getting task statistics: {e}")
        total_tasks = 0
        accepted_tasks_count = 0
        skipped_tasks_count = 0
        blacklisted_tasks_count = 0
    
    try:
        now = moscow_now()
        week_ago = now - timedelta(days=7)
        prev_week_start = now - timedelta(days=14)
        
        recent_completed_query = Lesson.query.filter(
            Lesson.status == 'completed',
            Lesson.lesson_date >= week_ago,
            Lesson.lesson_date <= now
        )
        if accessible_student_ids is not None:
            recent_completed_query = recent_completed_query.filter(Lesson.student_id.in_(accessible_student_ids))
        recent_completed = recent_completed_query.count()
        
        week_ahead = now + timedelta(days=7)
        recent_planned_query = Lesson.query.filter(
            Lesson.status.in_(['planned', 'in_progress']),
            Lesson.lesson_date >= now,
            Lesson.lesson_date <= week_ahead
        )
        if accessible_student_ids is not None:
            recent_planned_query = recent_planned_query.filter(Lesson.student_id.in_(accessible_student_ids))
        recent_planned = recent_planned_query.count()
        
        recent_lessons = recent_completed + recent_planned
        
        homework_query = Lesson.query.filter(
            Lesson.status == 'completed',
            Lesson.lesson_date >= week_ago,
            Lesson.lesson_date <= now,
            Lesson.homework_status.in_(['assigned_done', 'assigned_not_done'])
        )
        if accessible_student_ids is not None:
            homework_query = homework_query.filter(Lesson.student_id.in_(accessible_student_ids))
        lessons_with_homework = homework_query.count()
    except Exception as e:
        logger.warning(f"Error getting recent lessons statistics: {e}")
        recent_lessons = 0
        lessons_with_homework = 0

    # ── Deltas for dashboard KPIs (match mock “+N”) ──
    students_delta_30d = 0
    completed_lessons_delta_7d = 0
    try:
        # Students growth: created in last 30 days minus previous 30 days.
        qs_students = Student.query
        if base_is_active is not None:
            qs_students = qs_students.filter(Student.is_active == base_is_active)
        qs_students = qs_students.outerjoin(User, Student.user_id == User.id)
        if student_scope == 'test':
            qs_students = qs_students.filter(User.is_qa_pool.is_(True))
        elif student_scope == 'demo':
            qs_students = qs_students.filter(User.is_demo_user.is_(True))
        else:
            qs_students = qs_students.filter(*_regular_student_filter())
        if not scope.get('can_see_all') and scope.get('student_ids'):
            qs_students = qs_students.filter(Student.user_id.in_(scope['student_ids']))
        elif not scope.get('can_see_all'):
            qs_students = qs_students.filter(False)

        month_ago = now - timedelta(days=30)
        prev_month_start = now - timedelta(days=60)
        students_last_30 = qs_students.filter(Student.created_at >= month_ago, Student.created_at <= now).count()
        students_prev_30 = qs_students.filter(Student.created_at >= prev_month_start, Student.created_at < month_ago).count()
        students_delta_30d = max(0, int(students_last_30) - int(students_prev_30))
    except Exception as e:
        logger.warning(f"Error building students delta: {e}")
        students_delta_30d = 0

    try:
        # Completed lessons growth: completed in last 7 days minus previous 7 days.
        q_completed = Lesson.query.filter(Lesson.status == 'completed')
        if accessible_student_ids is not None:
            q_completed = q_completed.filter(Lesson.student_id.in_(accessible_student_ids))
        completed_last_7 = q_completed.filter(Lesson.lesson_date >= week_ago, Lesson.lesson_date <= now).count()
        completed_prev_7 = q_completed.filter(Lesson.lesson_date >= prev_week_start, Lesson.lesson_date < week_ago).count()
        completed_lessons_delta_7d = max(0, int(completed_last_7) - int(completed_prev_7))
    except Exception as e:
        logger.warning(f"Error building completed lessons delta: {e}")
        completed_lessons_delta_7d = 0

    review_lesson_tasks_count = 0
    review_submissions_count = 0
    groups_count = 0
    try:
        from app.models import LessonTask, Submission, Assignment, SchoolGroup

        accessible_ids = None
        if not scope.get('can_see_all'):
            accessible_ids = []
            try:
                user_ids = scope.get('student_ids') or []
                if user_ids:
                    from app.utils.qa_visibility import apply_active_student_user_filter
                    st = apply_active_student_user_filter(Student.query.filter(Student.user_id.in_(user_ids))).all()
                    accessible_ids = [s.student_id for s in st if s]
            except Exception:
                accessible_ids = []

        qlt = LessonTask.query.join(Lesson, Lesson.lesson_id == LessonTask.lesson_id).filter(LessonTask.status == 'submitted')
        if accessible_ids is not None:
            if not accessible_ids:
                qlt = qlt.filter(False)
            else:
                qlt = qlt.filter(Lesson.student_id.in_(accessible_ids))
        review_lesson_tasks_count = qlt.count()

        qs = Submission.query.join(Assignment, Assignment.assignment_id == Submission.assignment_id).filter(Submission.status.in_(['SUBMITTED', 'NEEDS_MANUAL_REVIEW']))
        if not scope.get('can_see_all'):
            qs = qs.filter(Assignment.created_by_id == current_user.id)
        if accessible_ids is not None:
            if not accessible_ids:
                qs = qs.filter(False)
            else:
                qs = qs.filter(Submission.student_id.in_(accessible_ids))
        review_submissions_count = qs.count()

        qg = SchoolGroup.query
        if not scope.get('can_see_all'):
            qg = qg.filter(SchoolGroup.owner_user_id == current_user.id)
        groups_count = qg.count()
    except Exception as e:
        logger.warning(f"Failed to build teacher overview counters: {e}")

    my_tutors = []
    if getattr(current_user, 'is_student', None) and current_user.is_student():
        try:
            enrollments = Enrollment.query.filter_by(student_id=current_user.id).options(
                db.joinedload(Enrollment.tutor)
            ).all()
            my_tutors = [e.tutor for e in enrollments if getattr(e, 'tutor', None)]
        except Exception:
            pass

    active_role = get_active_role()
    if active_role in ['teacher', 'tutor', 'admin', 'creator']:
        return render_template(
            'sandbox/students.html',
            students=students,
            all_users_list=all_users_list,
            view_scope=view_scope,
            total_students=total_students,
            student_tg_status=student_tg_status,
            search_query=search_query,
            category_filter=category_filter
        )

    return render_template(
        'sandbox/students.html',
                         release_notes=build_release_notes_text(),
                         release_version=RELEASE_VERSION,
                         students=students,
                         student_tg_status=student_tg_status,
                         pagination=pagination,
                         search_query=search_query,
                         category_filter=category_filter,
                         show_archive=show_archive,
                         student_scope=student_scope,
                         my_tutors=my_tutors,
                         total_students=total_students,
                         regular_students_count=regular_students_count,
                         test_students_count=test_students_count,
                         demo_students_count=demo_students_count,
                         students_delta_30d=students_delta_30d,
                         total_lessons=total_lessons,
                         completed_lessons=completed_lessons,
                         completed_lessons_delta_7d=completed_lessons_delta_7d,
                         planned_lessons=planned_lessons,
                         in_progress_lessons=in_progress_lessons,
                         cancelled_lessons=cancelled_lessons,
                         ege_students=ege_students,
                         oge_students=oge_students,
                         levelup_students=levelup_students,
                         programming_students=programming_students,
                         archived_students_count=archived_students_count,
                         total_tasks=total_tasks,
                         accepted_tasks_count=accepted_tasks_count,
                         skipped_tasks_count=skipped_tasks_count,
                         blacklisted_tasks_count=blacklisted_tasks_count,
                         lessons_with_homework=lessons_with_homework,
                         recent_lessons=recent_lessons,
                         review_lesson_tasks_count=review_lesson_tasks_count,
                         review_submissions_count=review_submissions_count,
                         groups_count=groups_count)


@main_bp.route('/api/teacher-dashboard/todo', methods=['POST'])
@csrf.exempt
@login_required
def api_teacher_dashboard_todo():
    """Интерактивное обновление задач в блоке 'Не забыть!' дашборда преподавателя"""
    from app.main.teacher_dashboard_service import load_teacher_todos, save_teacher_todos
    action = request.json.get('action') if request.is_json else request.form.get('action')
    todos = load_teacher_todos(current_user.id)
    if action == 'toggle':
        todo_id = request.json.get('id') if request.is_json else int(request.form.get('id', 0))
        for t in todos:
            if t['id'] == todo_id:
                t['done'] = not t.get('done', False)
                break
        save_teacher_todos(current_user.id, todos)
        return jsonify({'success': True, 'todos': todos})
    elif action == 'add':
        text = ((request.json.get('text') if request.is_json else request.form.get('text')) or '').strip()
        if text:
            new_id = int(datetime.utcnow().timestamp())
            todos.append({'id': new_id, 'text': text, 'done': False})
            save_teacher_todos(current_user.id, todos)
            return jsonify({'success': True, 'todos': todos})
    elif action == 'delete':
        todo_id = request.json.get('id') if request.is_json else int(request.form.get('id', 0))
        todos = [t for t in todos if t.get('id') != todo_id]
        save_teacher_todos(current_user.id, todos)
        return jsonify({'success': True, 'todos': todos})
    return jsonify({'success': False}), 400


@main_bp.route('/api/teacher-dashboard/quick-student', methods=['POST'])
@csrf.exempt
@login_required
def api_teacher_dashboard_quick_student():
    """Быстрое создание профиля ученика напрямую из дашборда преподавателя"""
    if not (current_user.is_tutor() or current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'message': 'Доступ запрещён'}), 403

    data = request.get_json(silent=True) or request.form or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'success': False, 'message': 'Укажите имя ученика'}), 400

    target_score = data.get('target_score')
    try:
        target_score = int(target_score) if target_score else 80
    except (ValueError, TypeError):
        target_score = 80

    telegram = (data.get('telegram') or '').strip() or None
    email = (data.get('email') or '').strip() or None
    category = (data.get('category') or 'ЕГЭ Информатика').strip()

    from core.db_models import Student, TeacherStudent, User
    from app.utils.student_id_manager import assign_platform_id_if_needed
    import secrets

    user = None
    if email:
        user = User.query.filter_by(email=email).first()
    if not user:
        st_login = f"student_{secrets.token_hex(4)}"
        st_email = email or f"{st_login}@boostudy.local"
        user = User(
            username=st_login,
            email=st_email,
            role='student',
        )
        user.set_password(secrets.token_urlsafe(10))
        db.session.add(user)
        db.session.flush()

    student = Student(
        name=name,
        target_score=target_score,
        telegram=telegram,
        email=email or user.email,
        category=category,
        mentor_id=current_user.id,
        user_id=user.id,
    )
    assign_platform_id_if_needed(student)
    db.session.add(student)
    db.session.flush()

    ts = TeacherStudent.query.filter_by(teacher_id=current_user.id, student_id=user.id).first()
    if not ts:
        ts = TeacherStudent(teacher_id=current_user.id, student_id=user.id, status='active')
        db.session.add(ts)
    db.session.commit()

    return jsonify({
        'success': True,
        'student_id': student.student_id,
        'name': student.name,
        'message': f'Ученик {student.name} успешно добавлен!'
    })


@main_bp.route('/student/dashboard')
@main_bp.route('/sandbox/student_dashboard')
@login_required
def student_dashboard():
    """Дашборд ученика V2 Sandbox: план, задания, риски по темам."""
    # Старый публичный адрес сохраняем только как совместимый переход.
    # Живой интерфейс всегда должен открывать каноничный V2-дашборд.
    if request.path in {'/student/dashboard', '/sandbox/student_dashboard'}:
        return redirect(url_for('main.dashboard'))
    active_role = get_active_role()
    if active_role not in ['student', 'parent'] and (current_user.role in ['teacher', 'tutor', 'admin', 'creator']):
        return redirect(url_for('main.dashboard'))

    student = Student.query.filter_by(user_id=current_user.id).first()
    if not student:
        candidate = Student.query.get(current_user.id)
        if candidate and candidate.user_id is None and candidate.student_id == current_user.id:
            student = candidate

    from app.students.stats_service import StatsService
    from app.models import StudentLearningPlanItem, Submission, UserNotification, GradebookEntry, Assignment, Lesson, StudentCourseEnrollment, LearningTrajectory, LearningItem, TrajectoryModule

    # Empty states are rendered explicitly; dashboard metrics never use demo data.
    from app.utils.datetime_utc import effective_timezone_name, get_timezone
    user_tz_name = effective_timezone_name(current_user)
    user_tz = get_timezone(user_tz_name)
    now_local = datetime.now(timezone.utc).astimezone(user_tz)
    now_utc = datetime.now(timezone.utc)
    dashboard_hour = now_local.hour
    dashboard_greeting = 'Доброе утро' if 5 <= dashboard_hour < 12 else ('Добрый день' if 12 <= dashboard_hour < 18 else ('Добрый вечер' if 18 <= dashboard_hour < 23 else 'Доброй ночи'))
    dashboard_showcase = bool(request.args.get('demo') == '1')
    weekday_names = ('Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс')
    week_start = now_local.date() - timedelta(days=now_local.weekday())
    schedule_days = [
        {'weekday': weekday_names[index], 'number': (week_start + timedelta(days=index)).day, 'is_today': index == now_local.weekday()}
        for index in range(7)
    ]
    ru_months = (
        'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
        'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'
    )
    today_display_date = f"Сегодня, {now_local.day} {ru_months[now_local.month - 1]}"
    def _to_user_local(dt):
        if not dt:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(user_tz)

    active_lesson = None
    upcoming_lesson = None
    lesson_candidates = []
    recent_lessons = []
    total_lessons = 0
    completed_lessons = 0
    completion_pct = 0
    overdue_debts = 0
    mentor = None
    tg_connected = False
    tg_username = None

    if student:
        try:
            from app.realtime.dashboard_state import build_student_dashboard_live_state
            _live_dash = build_student_dashboard_live_state(student, current_user)
            active_lesson = _live_dash['active_lesson']
            upcoming_lesson = _live_dash['upcoming_lesson']
            lesson_candidates = _live_dash['lesson_candidates']
            recent_lessons = _live_dash['recent_lessons']
        except Exception:
            active_lesson = None
            upcoming_lesson = None
            lesson_candidates = []
            recent_lessons = []

        try:
            total_lessons = Lesson.query.filter_by(student_id=student.student_id).count() or 0
            completed_lessons = Lesson.query.filter_by(student_id=student.student_id, status='completed').count() or 0
        except Exception:
            total_lessons = 0
            completed_lessons = 0

        if total_lessons > 0:
            completion_pct = int(round((completed_lessons / total_lessons) * 100))

        try:
            overdue_debts = Submission.query.filter(
                Submission.student_id == student.student_id,
                Submission.status.in_(['ASSIGNED', 'IN_PROGRESS', 'RETURNED'])
            ).count() or 0
        except Exception:
            overdue_debts = 0

        try:
            mentor_id = getattr(student, 'mentor_id', None) or getattr(student, 'teacher_id', None) or getattr(current_user, 'teacher_id', None)
            if not mentor_id and student:
                from app.models import Enrollment
                enr = Enrollment.query.filter(
                    (Enrollment.student_id == student.student_id) | (Enrollment.student_id == current_user.id),
                    Enrollment.status != 'archived'
                ).first()
                if enr and enr.tutor_id:
                    mentor_id = enr.tutor_id
            if mentor_id:
                mentor = User.query.get(mentor_id)
        except Exception:
            mentor = None

    try:
        tg_id = getattr(current_user, 'telegram_id', None) or (student and getattr(student, 'telegram', None))
        tg_connected = bool(tg_id)
        tg_username = getattr(current_user, 'telegram_username', None) or (student and getattr(student, 'telegram_username', None))
        if tg_username and not str(tg_username).startswith('@'):
            tg_username = '@' + str(tg_username)
    except Exception:
        tg_connected = False
        tg_username = None

    enrollments = []
    if student:
        try:
            enrollments = StudentCourseEnrollment.query.filter_by(
                student_id=student.student_id, is_active=True
            ).options(db.joinedload(StudentCourseEnrollment.course)).order_by(
                StudentCourseEnrollment.enrolled_at.asc()
            ).all()
        except Exception:
            pass

    selected_course_id = request.args.get('course_id', type=int)
    course_weekly_items = []
    selected_course = None
    course_items_all = []
    course_modules = []
    if student:
        try:
            if selected_course_id:
                selected_course = LearningTrajectory.query.filter_by(course_id=selected_course_id, student_id=student.student_id).first()
            if not selected_course:
                selected_course = LearningTrajectory.query.filter_by(student_id=student.student_id).order_by(
                    LearningTrajectory.updated_at.desc().nullslast(),
                    LearningTrajectory.course_id.asc()
                ).first()
            if not selected_course and enrollments:
                selected_course_id = enrollments[0].course_id
                selected_course = LearningTrajectory.query.filter_by(course_id=selected_course_id, student_id=student.student_id).first()
            if selected_course:
                selected_course_id = selected_course.course_id
                course_items_all = LearningItem.query.filter_by(course_id=selected_course.course_id).order_by(
                    LearningItem.order_index.asc(), LearningItem.item_id.asc()
                ).all()
                course_modules = TrajectoryModule.query.filter_by(course_id=selected_course.course_id).order_by(
                    TrajectoryModule.order_index.asc(), TrajectoryModule.module_id.asc()
                ).all()
                course_weekly_items = LearningItem.query.filter_by(course_id=selected_course.course_id).filter(
                    LearningItem.status.in_(['planned', 'in_progress', 'overdue'])
                ).order_by(LearningItem.due_at.asc().nullslast(), LearningItem.order_index.asc()).limit(5).all()
        except Exception:
            course_weekly_items = []
            course_items_all = []
            course_modules = []

    current_learning_item = next(
        (item for item in course_items_all if item.status == 'in_progress'),
        next((item for item in course_items_all if item.status in {'planned', 'overdue'}), None),
    )
    course_next_lesson = None
    if student and selected_course and current_learning_item and current_learning_item.lesson_id:
        course_next_lesson = Lesson.query.filter_by(
            lesson_id=current_learning_item.lesson_id,
            student_id=student.student_id,
            learning_trajectory_id=selected_course.course_id,
        ).first()
    learning_path = []
    for module in course_modules:
        module_items = [item for item in course_items_all if item.module_id == module.module_id]
        done_items = [item for item in module_items if item.status in {'done', 'completed'}]
        module_progress = int(round((len(done_items) / len(module_items)) * 100)) if module_items else 0
        learning_path.append({
            'module_id': module.module_id,
            'title': module.title,
            'description': module.description,
            'done': len(done_items),
            'total': len(module_items),
            'progress_pct': module_progress,
            'status': 'done' if module_items and len(done_items) == len(module_items) else ('current' if any(item.status == 'in_progress' for item in module_items) else 'planned'),
        })

    today_lessons = []
    schedule_lessons = []
    if student:
        today_lessons = [
            l for l in lesson_candidates
            if l.lesson_date and _to_user_local(l.lesson_date).date() == now_local.date()
        ]
        future_lessons = [
            item for item in lesson_candidates
            if item.lesson_date and _to_user_local(item.lesson_date) >= now_local
        ]
        schedule_lessons = future_lessons[:6] if future_lessons else list(reversed(lesson_candidates[-6:]))

    goal_title = None
    goal_target_score = None
    goal_current_score = None
    if selected_course:
        goal_title = (selected_course.exam_course.title if selected_course.exam_course else None) or selected_course.title
        goal_target_score = selected_course.target_score
        goal_current_score = selected_course.current_forecast
    elif enrollments:
        enrolled_course = enrollments[0].course
        goal_title = enrolled_course.title if enrolled_course else None

    if not goal_target_score and student:
        goal_target_score = getattr(student, 'target_score', None)
    if goal_current_score is None and student:
        goal_current_score = getattr(student, 'current_score', None)

    goal_progress = completion_pct
    if goal_target_score and goal_current_score is not None:
        try:
            goal_progress = max(0, min(100, int(round((float(goal_current_score) / float(goal_target_score)) * 100))))
        except (ValueError, ZeroDivisionError):
            goal_progress = completion_pct

    plan_items = []
    if student:
        try:
            plan_items = StudentLearningPlanItem.query.filter_by(student_id=student.student_id).order_by(
                StudentLearningPlanItem.due_date.asc().nullslast(),
                StudentLearningPlanItem.priority.desc(),
                StudentLearningPlanItem.item_id.desc(),
            ).limit(12).all()
        except Exception:
            plan_items = []

    if not learning_path:
        for item in plan_items[:5]:
            learning_path.append({
                'module_id': item.course_module_id,
                'title': item.title,
                'description': item.notes,
                'done': 1 if item.status == 'done' else 0,
                'total': 1,
                'progress_pct': 100 if item.status == 'done' else 0,
                'status': 'done' if item.status == 'done' else ('current' if item.status == 'in_progress' else 'planned'),
            })

    # Keep the path visually complete without inventing stages: when a course
    # has fewer module records, use distinct real learning-plan/course items
    # as the remaining steps.
    existing_path_titles = {
        str(step.get('title') or '').strip().casefold()
        for step in learning_path
    }
    for item in [*course_items_all, *plan_items]:
        if len(learning_path) >= 5:
            break
        item_title = str(getattr(item, 'title', None) or '').strip()
        if not item_title or item_title.casefold() in existing_path_titles:
            continue
        item_status = getattr(item, 'status', None)
        learning_path.append({
            'module_id': getattr(item, 'module_id', None) or getattr(item, 'course_module_id', None),
            'title': item_title,
            'description': getattr(item, 'description', None) or getattr(item, 'notes', None),
            'done': 1 if item_status in {'done', 'completed'} else 0,
            'total': 1,
            'progress_pct': 100 if item_status in {'done', 'completed'} else 0,
            'status': 'done' if item_status in {'done', 'completed'} else ('current' if item_status == 'in_progress' else 'planned'),
        })
        existing_path_titles.add(item_title.casefold())

    if learning_path and len(learning_path) < 5:
        learning_path.append({
            'module_id': None,
            'title': 'Следующий этап',
            'description': 'Следующий этап программы появится после назначения темы.',
            'done': 0,
            'total': 0,
            'progress_pct': 0,
            'status': 'planned',
            'placeholder': True,
        })

    if dashboard_showcase:
        showcase_lesson_id = next(
            (item.lesson_id for item in [*recent_lessons, *lesson_candidates] if getattr(item, 'lesson_id', None)),
            0,
        )
        learning_path = [
            {'module_id': None, 'title': 'Введение', 'description': '', 'done': 3, 'total': 3, 'progress_pct': 100, 'status': 'done'},
            {'module_id': None, 'title': 'Переменные', 'description': '', 'done': 2, 'total': 4, 'progress_pct': 50, 'status': 'current'},
            {'module_id': None, 'title': 'Условия', 'description': '', 'done': 1, 'total': 5, 'progress_pct': 20, 'status': 'planned'},
            {'module_id': None, 'title': 'Циклы', 'description': '', 'done': 0, 'total': 6, 'progress_pct': 0, 'status': 'planned'},
            {'module_id': None, 'title': 'Функции', 'description': '', 'done': 0, 'total': 5, 'progress_pct': 0, 'status': 'planned'},
        ]
        schedule_lessons = [
            {'lesson_id': showcase_lesson_id, 'display_time': '16:00', 'display_title': 'Самостоятельная работа', 'display_topic': 'Python • Функции'},
            {'lesson_id': showcase_lesson_id, 'display_time': '18:00', 'display_title': 'Открыть теорию', 'display_topic': 'Циклы и range'},
            {'lesson_id': showcase_lesson_id, 'display_time': '21:00', 'display_title': 'Урок с преподавателем', 'display_topic': 'Python • Условия'},
        ]
        goal_title = 'Подготовка к ЕГЭ по информатике'

    pending_submissions = []
    if student:
        try:
            sub_query = Submission.query.join(
                Assignment, Submission.assignment_id == Assignment.assignment_id
            ).filter(
                Submission.student_id == student.student_id,
                Submission.status.in_(['ASSIGNED', 'IN_PROGRESS', 'RETURNED']),
                Assignment.is_active == True,
            ).options(db.contains_eager(Submission.assignment))
            explicit_course_id = request.args.get('course_id', type=int)
            if explicit_course_id:
                sub_query = sub_query.filter(
                    db.or_(Assignment.exam_course_id == explicit_course_id, Assignment.exam_course_id.is_(None))
                )
            pending_submissions = sub_query.order_by(Submission.assigned_at.desc()).limit(12).all()
            for sub in pending_submissions:
                try:
                    tasks_cnt = len(sub.assignment.tasks) if (sub.assignment and sub.assignment.tasks) else 1
                    ans_cnt = len([a for a in sub.answers if a.value]) if sub.answers else 0
                    sub.progress_pct = int(round((ans_cnt / max(tasks_cnt, 1)) * 100)) if tasks_cnt else 0
                except Exception:
                    sub.progress_pct = 0
        except Exception:
            pending_submissions = []

    unread_notifications = 0
    try:
        unread_notifications = UserNotification.query.filter_by(user_id=current_user.id, is_read=False).count() or 0
    except Exception:
        unread_notifications = 0

    problem_topics = []
    if student:
        try:
            stats = StatsService(student.student_id)
            problem_topics = stats.get_problem_topics(threshold=60)[:6]
        except Exception:
            problem_topics = []

    recent_grades = []
    if student:
        try:
            recent_grades = (
                GradebookEntry.query
                .outerjoin(Submission, GradebookEntry.submission_id == Submission.submission_id)
                .outerjoin(Assignment, Submission.assignment_id == Assignment.assignment_id)
                .filter(
                    GradebookEntry.student_id == student.student_id,
                    db.or_(
                        GradebookEntry.submission_id.is_(None),
                        Assignment.is_active == True,
                    )
                )
                .order_by(GradebookEntry.created_at.desc(), GradebookEntry.entry_id.desc())
                .limit(8).all()
            )
        except Exception:
            recent_grades = []

    completed_tasks = 0
    if student:
        try:
            completed_tasks = Submission.query.join(
                Assignment, Submission.assignment_id == Assignment.assignment_id
            ).filter(
                Submission.student_id == student.student_id,
                Submission.status.in_(['GRADED']),
                Assignment.is_active == True,
            ).count() or 0
        except Exception:
            completed_tasks = 0

    avg_score = '—'
    if student:
        try:
            rows = (
                GradebookEntry.query
                .outerjoin(Submission, GradebookEntry.submission_id == Submission.submission_id)
                .outerjoin(Assignment, Submission.assignment_id == Assignment.assignment_id)
                .filter(
                    GradebookEntry.student_id == student.student_id,
                    GradebookEntry.score.isnot(None),
                    GradebookEntry.max_score.isnot(None),
                    GradebookEntry.max_score > 0,
                    db.or_(
                        GradebookEntry.submission_id.is_(None),
                        Assignment.is_active == True,
                    )
                )
                .order_by(GradebookEntry.created_at.desc(), GradebookEntry.entry_id.desc())
                .limit(30)
                .all()
            )
            if rows:
                pct_vals = [(float(r.score) / float(r.max_score)) * 100.0 for r in rows if r.score is not None and r.max_score]
                if pct_vals:
                    avg_score = str(int(round(sum(pct_vals) / len(pct_vals))))
            elif student:
                # Fallback to graded submissions directly
                graded_subs = Submission.query.filter(
                    Submission.student_id == student.student_id,
                    Submission.status == 'GRADED',
                    Submission.score.isnot(None),
                    Submission.max_score.isnot(None),
                    Submission.max_score > 0
                ).all()
                if graded_subs:
                    pct_vals = [(float(s.score) / float(s.max_score)) * 100.0 for s in graded_subs]
                    if pct_vals:
                        avg_score = str(int(round(sum(pct_vals) / len(pct_vals))))
        except Exception:
            avg_score = '—'

    grade_points = []
    for grade in reversed(recent_grades):
        try:
            if grade.score is not None and grade.max_score:
                grade_points.append(max(0, min(100, int(round((float(grade.score) / float(grade.max_score)) * 100)))))
        except (TypeError, ValueError, ZeroDivisionError):
            continue

    homework_total = completed_tasks + len(pending_submissions)
    homework_progress = int(round((completed_tasks / homework_total) * 100)) if homework_total else None
    dashboard_metrics = {
        'homework_progress': homework_progress,
        'average_score': avg_score,
        'completed_tasks': completed_tasks,
        'pending_tasks': len(pending_submissions),
        'grade_points': grade_points,
    }

    return render_template(
        'sandbox/student_dashboard.html',
        release_notes=build_release_notes_text(),
        release_version=RELEASE_VERSION,
        user=current_user,
        student=student,
        active_lesson=active_lesson,
        upcoming_lesson=upcoming_lesson,
        recent_lessons=recent_lessons,
        total_lessons=total_lessons,
        completed_lessons=completed_lessons,
        completion_pct=completion_pct,
        overdue_debts=overdue_debts,
        mentor=mentor,
        tg_connected=tg_connected,
        tg_username=tg_username,
        plan_items=plan_items,
        pending_submissions=pending_submissions,
        unread_notifications=unread_notifications,
        problem_topics=problem_topics,
        recent_grades=recent_grades,
        enrollments=enrollments,
        selected_course_id=selected_course_id,
        completed_tasks=completed_tasks,
        avg_score=avg_score,
        selected_course=selected_course,
        course_weekly_items=course_weekly_items,
        course_items_all=course_items_all,
        learning_path=learning_path,
        current_learning_item=current_learning_item,
        course_next_lesson=course_next_lesson,
        schedule_lessons=schedule_lessons,
        today_lessons=today_lessons,
        today_display_date=today_display_date,
        goal_title=goal_title,
        goal_target_score=goal_target_score,
        goal_current_score=goal_current_score,
        goal_progress=goal_progress,
        dashboard_greeting=dashboard_greeting,
        dashboard_showcase=dashboard_showcase,
        schedule_days=schedule_days,
        dashboard_metrics=dashboard_metrics,
    )

@main_bp.route('/font/<path:filename>')
def font_files(filename):
    """Сервим шрифты из папки static/font"""
    font_dir = os.path.join(base_dir, 'static', 'font')
    return send_from_directory(font_dir, filename, mimetype='font/otf' if filename.endswith('.otf') else 'font/ttf')

HOMEWORK_STATUS_VALUES = {'assigned_done', 'assigned_not_done', 'not_assigned'}
LEGACY_HOMEWORK_STATUS_MAP = {
    'completed': 'assigned_done',
    'pending': 'assigned_not_done',
    'not_done': 'assigned_not_done',
    'not_assigned': 'not_assigned'
}

def normalize_homework_status_value(raw_status):
    """Преобразует устаревшие статусы к актуальным"""
    if raw_status is None:
        return 'not_assigned'
    if isinstance(raw_status, str):
        normalized = raw_status.strip()
    else:
        normalized = raw_status
    normalized = LEGACY_HOMEWORK_STATUS_MAP.get(normalized, normalized)
    return normalized if normalized in HOMEWORK_STATUS_VALUES else 'not_assigned'

logger = logging.getLogger(__name__)

@main_bp.route('/export-data')
@login_required
def export_data():
    """Экспорт данных в JSON"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Экспорт доступен только администратору/создателю.', 'danger')
        return redirect(url_for('main.dashboard'))
    try:
        logger.info('Начало экспорта данных')
        # A backup must remain internally consistent: lessons of archived
        # students are still historical data and therefore need their owner
        # in the same payload.
        students = Student.query.order_by(Student.student_id).all()
        student_export_keys = {
            student.student_id: f'student:{student.student_id}'
            for student in students
        }
        export_data_dict = {
            'export_schema_version': 2,
            'students': [{
                # This is a payload-scoped key. It is deliberately not used as
                # a database ID during import: the importer maps it to the new
                # local student_id before restoring related lessons.
                'student_source_id': s.student_id,
                'student_key': student_export_keys[s.student_id],
                'name': s.name,
                'platform_id': s.platform_id,
                'category': s.category,
                'target_score': s.target_score,
                'deadline': s.deadline,
                'diagnostic_level': s.diagnostic_level,
                'description': s.description,
                'notes': s.notes,
                'strengths': s.strengths,
                'weaknesses': s.weaknesses,
                'preferences': s.preferences,
                'overall_rating': s.overall_rating,
                'school_class': s.school_class,
                'goal_text': s.goal_text,
                'programming_language': s.programming_language,
                'is_active': s.is_active,
            } for s in students],
            'lessons': [{
                # student_id remains for compatibility with existing backups;
                # new imports prefer the payload-scoped fields below.
                'student_id': l.student_id,
                'student_source_id': l.student_id,
                'student_key': student_export_keys.get(l.student_id),
                'lesson_type': l.lesson_type,
                'lesson_date': l.lesson_date.isoformat() if l.lesson_date else None,
                'duration': l.duration,
                'status': l.status,
                'topic': l.topic,
                'notes': l.notes,
                'homework': l.homework,
                'homework_status': l.homework_status,
                'homework_result_percent': l.homework_result_percent,
                'homework_result_notes': l.homework_result_notes
            } for l in Lesson.query.all()]
        }
        response = make_response(json.dumps(export_data_dict, ensure_ascii=False, indent=2))
        response.headers['Content-Type'] = 'application/json; charset=utf-8'
        response.headers['Content-Disposition'] = f'attachment; filename=export_{datetime.now().strftime("%Y%m%d_%H%M%S")}.json'
        logger.info(f'Экспорт завершен: {len(export_data_dict["students"])} учеников, {len(export_data_dict["lessons"])} уроков')
        
        audit_logger.log(
            action='export_data',
            entity='Data',
            entity_id=None,
            status='success',
            metadata={
                'students_count': len(export_data_dict["students"]),
                'lessons_count': len(export_data_dict["lessons"])
            }
        )
        
        return response
    except Exception as e:
        logger.error(f'Ошибка при экспорте данных: {e}')
        audit_logger.log_error(
            action='export_data',
            entity='Data',
            error=str(e)
        )
        flash(f'Ошибка при экспорте данных: {str(e)}', 'error')
        return redirect(url_for('main.dashboard'))

@main_bp.route('/import-data', methods=['GET', 'POST'])
@login_required
def import_data():
    """Импорт данных из JSON"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Импорт доступен только администратору/создателю.', 'danger')
        return redirect(url_for('main.dashboard'))
    if request.method == 'GET':
        return render_template('import_data.html')
    try:
        if 'file' not in request.files:
            flash('Файл не выбран', 'error')
            return redirect(url_for('main.import_data'))
        file = request.files['file']
        if file.filename == '':
            flash('Файл не выбран', 'error')
            return redirect(url_for('main.import_data'))
        if not file.filename.endswith('.json'):
            flash('Поддерживаются только JSON файлы', 'error')
            return redirect(url_for('main.import_data'))
        data = json.loads(file.read().decode('utf-8'))
        if not isinstance(data, dict):
            raise ValueError('Некорректная структура JSON-экспорта.')

        imported_students = 0
        imported_lessons = 0
        imported_student_ids = {}
        if 'students' in data:
            for student_data in data['students']:
                if not isinstance(student_data, dict):
                    continue
                existing = Student.query.filter_by(
                    name=student_data.get('name'),
                    platform_id=student_data.get('platform_id')
                ).first()
                if not existing:
                    student = Student(
                        name=student_data.get('name'),
                        platform_id=student_data.get('platform_id'),
                        category=student_data.get('category'),
                        target_score=student_data.get('target_score'),
                        deadline=student_data.get('deadline'),
                        diagnostic_level=student_data.get('diagnostic_level'),
                        description=student_data.get('description'),
                        notes=student_data.get('notes'),
                        strengths=student_data.get('strengths'),
                        weaknesses=student_data.get('weaknesses'),
                        preferences=student_data.get('preferences'),
                        overall_rating=student_data.get('overall_rating'),
                        school_class=normalize_school_class(student_data.get('school_class')),
                        goal_text=student_data.get('goal_text'),
                        programming_language=student_data.get('programming_language'),
                        # Never resurrect an archived profile just because it
                        # was restored from a backup. Existing profiles are
                        # deliberately not changed by an import.
                        is_active=bool(student_data.get('is_active', True))
                    )
                    db.session.add(student)
                    db.session.flush()
                    existing = student
                    imported_students += 1
                source_id = student_data.get('student_source_id')
                source_key = student_data.get('student_key')
                if source_id is not None:
                    imported_student_ids[f'id:{source_id}'] = existing.student_id
                if source_key:
                    imported_student_ids[f'key:{source_key}'] = existing.student_id
        if 'lessons' in data:
            for lesson_data in data['lessons']:
                if not isinstance(lesson_data, dict):
                    continue
                source_key = lesson_data.get('student_key')
                source_id = lesson_data.get('student_source_id')
                target_student_id = (
                    imported_student_ids.get(f'key:{source_key}') if source_key else None
                ) or (
                    imported_student_ids.get(f'id:{source_id}') if source_id is not None else None
                )
                # Old exports have only student_id and therefore can be
                # restored only into the same database where that ID exists.
                if target_student_id is None:
                    target_student_id = lesson_data.get('student_id')
                if Student.query.get(target_student_id):
                    imported_type = lesson_data.get('lesson_type')
                    imported_homework_status = normalize_homework_status_value(lesson_data.get('homework_status'))
                    imported_homework = lesson_data.get('homework')
                    if imported_type == 'introductory':
                        imported_homework = ''
                        imported_homework_status = 'not_assigned'
                    lesson = Lesson(
                        student_id=target_student_id,
                        lesson_type=imported_type,
                        lesson_date=datetime.fromisoformat(lesson_data['lesson_date']) if lesson_data.get('lesson_date') else moscow_now(),
                        duration=lesson_data.get('duration', 60),
                        status=lesson_data.get('status', 'planned'),
                        topic=lesson_data.get('topic'),
                        notes=lesson_data.get('notes'),
                        homework=imported_homework,
                        homework_status=imported_homework_status,
                        homework_result_percent=lesson_data.get('homework_result_percent'),
                        homework_result_notes=lesson_data.get('homework_result_notes')
                    )
                    db.session.add(lesson)
                    imported_lessons += 1
        db.session.commit()
        logger.info(f'Импорт завершен: {imported_students} учеников, {imported_lessons} уроков')
        
        audit_logger.log(
            action='import_data',
            entity='Data',
            entity_id=None,
            status='success',
            metadata={
                'students_count': imported_students,
                'lessons_count': imported_lessons,
                'filename': file.filename
            }
        )
        
        flash(f'Импорт завершен: добавлено {imported_students} учеников и {imported_lessons} уроков', 'success')
        return redirect(url_for('main.dashboard'))
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка при импорте данных: {e}')
        audit_logger.log_error(
            action='import_data',
            entity='Data',
            error=str(e)
        )
        flash(f'Ошибка при импорте данных: {str(e)}', 'error')
        return redirect(url_for('main.import_data'))

@main_bp.route('/backup-db')
@login_required
def backup_db():
    """Создание резервной копии базы данных"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Резервное копирование доступно только администратору/создателю.', 'danger')
        return redirect(url_for('main.dashboard'))
    try:
        logger.info('Попытка создания резервной копии базы данных')
        
        db_url = os.environ.get('DATABASE_URL', '')
        if 'postgresql' in db_url or 'postgres' in db_url:
            flash('Для PostgreSQL резервное копирование должно выполняться через pg_dump или панель хостинга. Используйте экспорт данных для создания резервной копии.', 'info')
            return redirect(url_for('main.export_data'))
        
        backup_dir = os.path.join(base_dir, 'backups')
        os.makedirs(backup_dir, exist_ok=True)
        backup_filename = f'keg_tasks_backup_{datetime.now().strftime("%Y%m%d_%H%M%S")}.db'
        backup_path = os.path.join(backup_dir, backup_filename)
        
        db_path = os.path.join(base_dir, 'data', 'keg_tasks.db')
        if os.path.exists(db_path):
            shutil.copy2(db_path, backup_path)
            logger.info(f'Резервная копия создана: {backup_path}')
            
            audit_logger.log(
                action='backup_database',
                entity='Database',
                entity_id=None,
                status='success',
                metadata={
                    'backup_filename': backup_filename,
                    'backup_path': backup_path
                }
            )
            flash(f'Резервная копия создана: {backup_filename}', 'success')
        else:
            flash('Файл базы данных не найден. Используется PostgreSQL.', 'info')
            return redirect(url_for('main.export_data'))
        
        return redirect(url_for('main.dashboard'))
    except Exception as e:
        logger.error(f'Ошибка при создании резервной копии: {e}')
        flash(f'Ошибка при создании резервной копии: {str(e)}', 'error')
        return redirect(url_for('main.dashboard'))


def _guidebook_sections(audience):
    common = [
        {'slug': 'start', 'icon': 'ph-rocket-launch', 'title': 'Быстрый старт', 'summary': 'Как войти, выбрать рабочую роль и не потеряться в навигации.', 'steps': [('Откройте нужный раздел', 'Используйте боковую навигацию: она меняется под роль и ведёт только на актуальные V2-экраны.'), ('Проверьте контекст', 'В шапке страницы смотрите имя ученика, курс или урок — это помогает не изменить данные не того человека.'), ('Сохраняйте результат', 'После любого действия дождитесь уведомления об успешном сохранении и только потом переходите дальше.')], 'links': [('Открыть дашборд', '/dashboard')]},
        {'slug': 'telegram', 'icon': 'ph-telegram-logo', 'title': 'Telegram и уведомления', 'summary': 'Привязка аккаунта, уведомления о занятиях и безопасное открытие Mini App.', 'steps': [('Создайте код привязки', 'В профиле откройте блок Telegram и сгенерируйте одноразовый код.'), ('Откройте бота', 'Перейдите по ссылке из профиля, нажмите Start и отправьте код без лишних пробелов.'), ('Проверьте статус', 'Вернитесь в профиль: состояние должно измениться на «Подключён».'), ('Настройте расписание', 'В Telegram Mini App откройте расписание и проверьте часовой пояс.'), ('Управляйте уведомлениями', 'Напоминания о занятиях и дедлайнах приходят в Telegram; отключить связь можно из профиля.')], 'links': [('Профиль', '/workspace/profile'), ('Расписание', '/schedule')]},
    ]
    teacher = [
        {'slug': 'students', 'icon': 'ph-users-three', 'title': 'Ученики и отношения', 'summary': 'Добавление ученика, приглашение, наставник и переход к его рабочему контексту.', 'steps': [('Откройте список учеников', 'В карточке ученика доступны дашборд, профиль и связь с наставником.'), ('Создайте приглашение', 'Нажмите «Пригласить ученика», сформируйте ссылку и отправьте её ученику.'), ('Проверьте связь', 'После регистрации убедитесь, что ученик отображается в вашем списке и имеет назначенного преподавателя.')], 'links': [('Список учеников', '/students')]},
        {'slug': 'courses', 'icon': 'ph-map-trifold', 'title': 'Курсы и маршрут', 'summary': 'Как собрать индивидуальную программу от навыков до запуска урока.', 'steps': [('Создайте курс', 'Укажите ученика, предмет, цель и ожидаемый результат.'), ('Настройте навыки', 'Добавьте проверяемые умения: именно они становятся основой диагностики и прогресса.'), ('Соберите маршрут', 'В мастере задайте цель, режим обучения и стартовый уровень, затем запустите генерацию.'), ('Запустите урок', 'В карточке запланированного занятия нажмите «Начать занятие» — откроется V2-комната урока.')], 'links': [('Курсы ученика', '/students'), ('Управление навыками', '/students')]},
        {'slug': 'lesson-room', 'icon': 'ph-video-camera', 'title': 'Комната индивидуального урока', 'summary': 'Единый процесс урока: видео, практика, теория, доска, материалы и статусы.', 'steps': [('Подключите видео', 'Откройте видео-Daily в верхней панели и проверьте камеру и микрофон.'), ('Ведите этап', 'Переключайте подготовку, практику и итог в маршруте урока; состояние сохраняется в комнате.'), ('Работайте вместе', 'Используйте доску для объяснения, практику для кода, материалы для файлов и задания для фокуса.'), ('Завершите урок', 'Зафиксируйте итог, комментарии и следующий шаг ученика.')], 'links': [('Расписание', '/schedule')]},
        {'slug': 'assignments', 'icon': 'ph-clipboard-text', 'title': 'Работы и проверка', 'summary': 'Создание, отправка на проверку, ручная оценка и возврат на доработку.', 'steps': [('Сформируйте работу', 'Выберите ученика, источник заданий и срок выполнения.'), ('Проверьте отправку', 'Откройте работу, просмотрите ответы и код по каждому заданию.'), ('Завершите проверку', 'Поставьте баллы, оставьте комментарии и выберите итоговый статус.')], 'links': [('Работы', '/assignments'), ('Очередь проверки', '/reviews/queue')]},
        {'slug': 'theory', 'icon': 'ph-book-open', 'title': 'Теория и материалы', 'summary': 'Создание теоретических блоков, публикация и связь с уроками.', 'steps': [('Создайте блок', 'Укажите тему, цель чтения и добавьте текст, формулы, код или файл.'), ('Проверьте просмотр', 'Используйте режим предпросмотра перед публикацией.'), ('Опубликуйте', 'После публикации блок становится доступен ученику в его теоретическом разделе.')], 'links': [('Библиотека', '/library')]},
        {'slug': 'analytics', 'icon': 'ph-chart-line-up', 'title': 'Аналитика ученика', 'summary': 'Как читать прогресс, слабые темы, навыки и сигналы внимания.', 'steps': [('Откройте аналитику', 'Смотрите показатели по проверенным работам, посещаемости и освоению тем.'), ('Найдите слабое место', 'Проверьте карту навыков и ошибки, затем добавьте повторение в курс.'), ('Сверьте динамику', 'Сравнивайте данные по периоду и меняйте маршрут только после фактической диагностики.')], 'links': [('Аналитика', '/analytics')]},
        {'slug': 'schedule', 'icon': 'ph-calendar-blank', 'title': 'Расписание и часовые пояса', 'summary': 'Планирование занятий, переносы и проверка времени у обеих ролей.', 'steps': [('Откройте календарь', 'Переключайте неделю и месяц, чтобы найти нужное занятие.'), ('Создайте или измените событие', 'Укажите ученика, дату, длительность, тип занятия и ссылку на комнату.'), ('Проверьте отображение', 'Сверьте время в часовом поясе преподавателя и ученика.')], 'links': [('Расписание', '/schedule')]},
        {'slug': 'profile', 'icon': 'ph-user-circle', 'title': 'Профиль и системные настройки', 'summary': 'Профиль создателя, преподавателя и персональные данные ученика.', 'steps': [('Откройте свой профиль', 'Используйте пункт профиля в текущей V2-навигации.'), ('Измените данные', 'Редактируйте только разрешённые поля и сохраните форму.'), ('Проверьте результат', 'Обновите страницу и убедитесь, что данные и изображения сохранились.')], 'links': [('Профиль', '/workspace/profile')]},
    ]
    student = [
        {'slug': 'dashboard', 'icon': 'ph-house', 'title': 'Главная и прогресс', 'summary': 'Где увидеть текущие работы, уроки, цели и ближайший шаг.', 'steps': [('Проверьте очередь', 'На главной отображаются активные работы и последние занятия.'), ('Откройте следующий шаг', 'Используйте карточку ближайшего урока или курса, чтобы продолжить обучение.'), ('Заполните профиль', 'Добавьте о себе, цели недели и аватар — данные сохраняются в вашем профиле.')], 'links': [('Моя главная', '/dashboard'), ('Профиль', '/workspace/profile')]},
        {'slug': 'courses', 'icon': 'ph-map-trifold', 'title': 'Программа обучения', 'summary': 'Как проходить курс, видеть модули и запускать назначенные уроки.', 'steps': [('Откройте программу', 'В разделе курса видны модули, уроки и текущий прогресс.'), ('Изучайте по маршруту', 'Начинайте с ближайшего элемента и отмечайте фактический статус.'), ('Войдите в урок', 'Нажмите «Войти в урок» у запланированного занятия — откроется единая комната.')], 'links': [('Главная ученика', '/dashboard')]},
        {'slug': 'lesson-room', 'icon': 'ph-video-camera', 'title': 'Комната урока', 'summary': 'Как пользоваться видео, заданием, доской, материалами и панелью урока.', 'steps': [('Подключитесь к видео', 'Нажмите кнопку видео и разрешите браузеру использовать камеру и микрофон.'), ('Следуйте этапу', 'Текущий этап и таймер видны в верхней части комнаты.'), ('Решайте задачу', 'Откройте практику, напишите код или ответ и сохраните результат.'), ('Дайте обратную связь', 'В панели урока выберите статус, уровень понимания и напишите, что повторить.')], 'links': [('Расписание', '/schedule')]},
        {'slug': 'submissions', 'icon': 'ph-clipboard-text', 'title': 'Задания и отправка', 'summary': 'Как открыть работу, сохранить ответ и отправить его преподавателю.', 'steps': [('Откройте работу', 'В списке заданий выберите нужную карточку и прочитайте условие.'), ('Сохраните решение', 'Заполните ответ или код и нажмите «Сохранить» — черновик можно продолжить позже.'), ('Отправьте на проверку', 'Когда всё готово, нажмите «Отправить». После проверки появятся баллы и комментарий преподавателя.')], 'links': [('Мои задания', '/submissions')]},
        {'slug': 'theory', 'icon': 'ph-book-open', 'title': 'Теория', 'summary': 'Как изучать опубликованные материалы и возвращаться к сложным темам.', 'steps': [('Выберите тему', 'Откройте опубликованный блок в теоретическом разделе.'), ('Работайте с материалом', 'Читайте текст, просматривайте код, формулы и прикреплённые файлы.'), ('Зафиксируйте вопрос', 'В комнате урока сообщите преподавателю, что нужно разобрать или повторить.')], 'links': [('Теория', '/theory')]},
        {'slug': 'analytics', 'icon': 'ph-chart-line-up', 'title': 'Моя аналитика', 'summary': 'Как увидеть динамику, карту навыков и прогноз подготовки.', 'steps': [('Откройте аналитику', 'Перейдите в отдельную страницу аналитики из навигации или профиля.'), ('Читайте карту навыков', 'Цвет и процент показывают фактическое освоение темы, а не случайный показатель.'), ('Выберите повторение', 'Слабые темы используйте как ориентир для следующей практики и вопросов преподавателю.')], 'links': [('Аналитика', '/analytics')]},
        {'slug': 'schedule', 'icon': 'ph-calendar-blank', 'title': 'Моё расписание', 'summary': 'Как найти занятие, проверить время и войти в комнату.', 'steps': [('Откройте календарь', 'Переключите нужную неделю или месяц.'), ('Проверьте время', 'Убедитесь, что часовой пояс профиля установлен верно.'), ('Войдите в урок', 'Откройте событие и перейдите в комнату урока.')], 'links': [('Расписание', '/schedule')]},
        {'slug': 'profile', 'icon': 'ph-user-circle', 'title': 'Мой профиль', 'summary': 'Заполнение личных данных, целей недели, часового пояса и аватара.', 'steps': [('Откройте профиль', 'Используйте пункт профиля в ученической V2-навигации.'), ('Заполните данные', 'Добавьте описание, цели и изображение без шаблонных значений.'), ('Сохраните и проверьте', 'После уведомления обновите страницу и убедитесь, что данные остались.')], 'links': [('Профиль', '/workspace/profile')]},
    ]
    items = common + (teacher if audience == 'teacher' else student)
    operational = {
        'start': {
            'before': ['Учётная запись BooStudy и активная сессия.', 'Понимание текущей роли: преподаватель или ученик.', 'Доступ к связанному ученику, курсу или уроку, если инструкция открыта из рабочего контекста.'],
            'checklist': ['Откройте нужный раздел через боковую навигацию.', 'Проверьте роль и имя контекста в шапке.', 'Выполните действие и дождитесь уведомления.', 'Обновите страницу и убедитесь, что результат сохранился.', 'Вернитесь по ссылке «Назад», а не через устаревший адрес.'],
            'result': 'После выполнения вы понимаете, где находится нужный инструмент, видите сохранённое состояние и можете продолжить сценарий с того же места.',
            'troubleshooting': ['Если раздел недоступен, проверьте активную роль и связь с учеником.', 'Если данные не обновились, повторите действие после полного ответа уведомления.', 'Если появился 403, не обходите его прямой ссылкой — вернитесь в V2-контекст, где выдан доступ.']
        },
        'students': {
            'before': ['Преподавательская роль или права создателя.', 'Связанный ученик либо готовая ссылка-приглашение.', 'Имя и контакт ученика для проверки приглашения.'],
            'checklist': ['Откройте «Ученики» и выберите нужный фильтр.', 'Создайте приглашение и скопируйте ссылку одним действием.', 'Попросите ученика открыть ссылку и завершить регистрацию.', 'Проверьте карточку: роль, связь, наставник, часовой пояс и активность.', 'Из карточки перейдите в дашборд, профиль, программу или расписание ученика.'],
            'result': 'Ученик появляется в списке с корректной связью; его карточка открывает только допустимые действия и актуальные V2-экраны.',
            'troubleshooting': ['При пустом списке проверьте фильтр «Все пользователи» и активную роль.', 'Если приглашение истекло, создайте новую ссылку, не редактируя старую запись.', 'Если карточка открывает чужой контекст, обновите сессию имперсонации и повторите переход.']
        },
        'courses': {
            'before': ['Связанный ученик.', 'Выбранная экзаменационная программа.', 'Цель, дата экзамена и исходный уровень ученика.'],
            'checklist': ['Создайте курс и заполните цель, ожидаемый результат и длительность занятия.', 'Добавьте модули и уроки в нужном порядке.', 'Откройте «Настроить навыки» и добавьте темы, номера заданий и зависимости.', 'Запустите мастер маршрута: частота, нагрузка, диагностика и дата экзамена.', 'Проверьте недельный план, предупреждения prerequisite и прогноз.', 'Запустите конкретный урок кнопкой «Начать занятие».'],
            'result': 'Курс имеет версию маршрута, навыки, модули, уроки и реальные LearningItem; запланированный урок открывается в комнате V2.',
            'troubleshooting': ['Если генератор сообщает, что навыков нет, сначала добавьте их в карте навыков.', 'Если урок не запускается, проверьте, что он принадлежит текущему курсу и имеет статус planned.', 'Если прогноз показывает диапазон, учитывайте неопределённость — это не фиксированная оценка.']
        },
        'lesson-room': {
            'before': ['Запланированный или активный урок.', 'Ученик подключён к курсу.', 'Для видео — разрешения браузера на камеру и микрофон.'],
            'checklist': ['Откройте комнату и проверьте имя ученика, название урока и статус синхронизации.', 'Запустите Daily-видео и убедитесь, что оба участника видят подключение.', 'Переключайтесь между практикой, теорией, доской, материалами и заданиями.', 'В панели урока меняйте этап, таймер, статус ученика, понимание и заметки.', 'Сохраняйте код, файлы, доску и комментарии по мере работы.', 'В конце зафиксируйте итог урока и следующий шаг.'],
            'result': 'Состояние комнаты синхронизировано у преподавателя и ученика, а результат урока сохранён в истории курса и аналитике.',
            'troubleshooting': ['Если вкладка не открывается, проверьте параметр pane и вернитесь через верхнюю панель комнаты.', 'Если Daily возвращает 500, проверьте переменные Daily на сервере и не создавайте новый room вручную.', 'Если панель уезжает вниз, используйте закреплённую боковую панель и не меняйте масштаб страницы.']
        },
        'assignments': {
            'before': ['Ученик и курс.', 'Источник задач: генератор, шаблон или ручные ID.', 'Срок и тип выдачи.'],
            'checklist': ['Создайте работу из V2-конструктора.', 'Выберите учеников и источник задач.', 'Проверьте карточки заданий перед публикацией.', 'Назначьте срок, режим проверки и дополнительные материалы.', 'Откройте отправку ученика и проверьте каждый ответ или файл.', 'Поставьте баллы, комментарии и итоговый статус; при необходимости верните на доработку.'],
            'result': 'Работа появляется у ученика, отправляется в очередь проверки, а завершённая проверка учитывается в прогрессе и аналитике.',
            'troubleshooting': ['Если генератор пуст, настройте навыки курса и проверьте программу.', 'Если отправка не видна, откройте правильный курс и фильтр статуса.', 'Не выставляйте итоговый статус до сохранения баллов и комментария.']
        },
        'theory': {
            'before': ['Преподаватель: тема и материалы; ученик: опубликованный блок.', 'Файл должен быть доступен хранилищу и соответствовать допустимому типу.'],
            'checklist': ['Создайте теоретический блок с названием, целью и временем чтения.', 'Добавьте текст, код, формулы, изображения или файл.', 'Сохраните черновик и откройте предпросмотр.', 'Свяжите блок с курсом или уроком.', 'Опубликуйте блок и проверьте его в ученической роли.', 'Используйте отметки изучения и обратную связь ученика для следующего повторения.'],
            'result': 'Ученик видит опубликованный материал в своей V2-теории, а прогресс чтения и обратная связь доступны преподавателю.',
            'troubleshooting': ['Если ученик не видит блок, проверьте статус публикации и связь с его курсом.', 'Если предпросмотр пуст, сохраните черновик и проверьте прикреплённый файл.', 'Не используйте старый маршрут библиотеки — открывайте раздел из V2-навигации.']
        },
        'analytics': {
            'before': ['Есть проверенные работы, завершённые уроки или диагностические ответы.', 'Для прогноза заполнены цель и экзаменационная программа.'],
            'checklist': ['Откройте отдельную страницу аналитики из навигации.', 'Сверьте KPI: выполнение, средний балл, пробники и посещаемость.', 'Изучите динамику по периоду и карту навыков.', 'Откройте слабую тему и проверьте ошибки или prerequisite.', 'Добавьте повторение или новый элемент в маршрут.', 'После следующей проверки сравните изменение метрик.'],
            'result': 'Метрики строятся по фактическим данным пользователя; решения по маршруту можно связать с конкретной слабой темой и источником сигнала.',
            'troubleshooting': ['Нули означают отсутствие проверенных данных, а не случайно заданный результат.', 'Если карта навыков пуста, сначала свяжите курс с навыками и завершите диагностику.', 'Прогноз всегда рассматривайте вместе с диапазоном и пояснением неопределённости.']
        },
        'dashboard': {
            'before': ['Активная ученическая сессия.', 'Связанный преподаватель или курс — если ожидаются занятия.'],
            'checklist': ['Проверьте верхнюю карточку и текущий прогресс.', 'Откройте ближайший урок или программу обучения.', 'Просмотрите очередь работ и последние занятия.', 'Добавьте личную цель недели и заполните профиль только своими данными.', 'Перейдите в аналитику, если нужен детальный разбор навыков.'],
            'result': 'Главная показывает только реальные данные текущего ученика, а каждый блок ведёт в соответствующий V2-сценарий.',
            'troubleshooting': ['Пустой список означает, что преподаватель ещё не назначил работу или урок.', 'Если отображается чужое имя, завершите имперсонацию и войдите под нужной учётной записью.', 'Случайные стрики и посещения не являются нормальным состоянием — проверьте историю активности.']
        },
        'submissions': {
            'before': ['Работа назначена преподавателем.', 'Открыт доступ к условию и редактору ответа.'],
            'checklist': ['Откройте нужную работу из дашборда или комнаты урока.', 'Выберите задание и прочитайте условие до начала решения.', 'Введите ответ, код или прикрепите файл.', 'Сохраните черновик и проверьте, что версия появилась в истории.', 'Нажмите «Отправить на проверку» только после финальной проверки.', 'После комментария преподавателя исправьте решение или подтвердите результат.'],
            'result': 'Работа имеет понятный статус: черновик, отправлена, на проверке, проверена или возвращена; баллы и комментарии сохраняются.',
            'troubleshooting': ['Если кнопка отправки недоступна, сначала сохраните ответ.', 'Если файл не открывается, проверьте размер и тип, затем повторите загрузку.', 'Возвращённую работу нельзя считать завершённой — исправьте её и отправьте снова.']
        },
        'profile': {
            'before': ['Авторизованная сессия владельца профиля.', 'Изображение и текст, которые вы действительно хотите сохранить.'],
            'checklist': ['Откройте «Профиль» из своей навигации.', 'Измените имя, описание, часовой пояс или цели.', 'Загрузите аватар и обложку; настройте кадрирование и положение.', 'Сохраните изменения и дождитесь уведомления на этом же экране.', 'Обновите страницу и проверьте, что данные не вернулись к прежним значениям.'],
            'result': 'Профиль показывает только введённые пользователем данные; системные метрики считаются из истории, а не из шаблонных чисел.',
            'troubleshooting': ['Если изображение не отображается, проверьте URL загрузки и наличие файла в хранилище.', 'Если часовой пояс не сохраняется, повторите сохранение после выбора значения из списка.', 'Создательский системный профиль нельзя менять через ученический экран.']
        },
        'schedule': {
            'before': ['Преподаватель создал занятие или ученик связан с курсом.', 'Часовой пояс профиля задан корректно.'],
            'checklist': ['Откройте календарь и переключите неделю или месяц.', 'Проверьте дату, время и часовой пояс.', 'Создайте или откройте занятие.', 'Перейдите из события прямо в комнату урока.', 'После изменения времени обновите календарь и проверьте обе роли.'],
            'result': 'Расписание отображает фактические занятия в часовом поясе пользователя, а событие ведёт в актуальную комнату без старого маршрута.',
            'troubleshooting': ['Если время смещено, сначала исправьте часовой пояс в профиле.', 'Если событие не видно ученику, проверьте его связь с курсом и статус публикации.', 'Не создавайте дубликат, пока не обновили календарь после сохранения.']
        }
        ,
        'telegram': {
            'before': ['Авторизованный профиль BooStudy.', 'Установлен Telegram на устройстве.', 'Доступ к чату нужного BooStudy-бота.'],
            'checklist': ['Сгенерируйте одноразовый код в профиле.', 'Откройте ссылку на бота и нажмите Start.', 'Передайте код боту и дождитесь подтверждения.', 'Вернитесь в BooStudy и обновите карточку интеграции.', 'Откройте Mini App и проверьте расписание или доступную роль.', 'Проверьте, что напоминание приходит в нужный чат.'],
            'result': 'Telegram связан с правильным профилем, а уведомления и Mini App используют его часовой пояс и права доступа.',
            'troubleshooting': ['Код одноразовый: при истечении срока сгенерируйте новый.', 'Если статус не изменился, убедитесь, что код отправлен тому же боту, ссылка на которого показана в профиле.', 'Если уведомление не пришло, проверьте, что чат не заблокирован и связь отображается как активная.']
        }
    }
    system_explanations = {
        'start': ('Навигация и контекст', 'Платформа строит интерфейс по активной роли и текущему контексту ученика, курса или урока. Сначала выбирается контекст, затем действие записывается в его источник данных.', 'Пользователь; активная роль; текущий объект.', 'Смена роли меняет доступные разделы, а сохранённый результат остаётся в PostgreSQL и доступен связанным экранам.'),
        'students': ('Связь «преподаватель — ученик»', 'Приглашение создаёт безопасную ссылку, регистрация создаёт пользователя, а связь наставника определяет, какие курсы, уроки и метрики видит каждая сторона.', 'Преподаватель; ученик; родитель — только в разрешённом read-only-контексте.', 'Изменение связи сразу влияет на списки учеников, доступ к курсам и видимость комнаты.'),
        'courses': ('Курс как маршрут', 'Курс состоит из версии маршрута, модулей, уроков, навыков и LearningItem. Навыки задают содержание, генератор строит последовательность, а запуск урока переводит его в Studio.', 'Преподаватель создаёт и меняет; ученик проходит; родитель читает сводку.', 'Старт, перенос и завершение уроков меняют план недели, прогресс, ошибки и прогноз.'),
        'lesson-room': ('Комната как единое рабочее пространство', 'Комната объединяет Daily-видео и синхронизированные вкладки: практика, теория, доска, материалы, задания и панель урока. Преподаватель управляет этапом, ученик отправляет состояние и ответы.', 'Преподаватель — ведущий; ученик — участник; сервер — источник синхронизации.', 'Состояния этапов, таймеры, доска, код и итог урока сохраняются в контексте Studio.'),
        'assignments': ('Жизненный цикл работы', 'Работа связывает ученика, набор заданий, срок и правила проверки. Ответ проходит состояния черновик → отправлено → проверка → проверено или доработка.', 'Преподаватель — автор и проверяющий; ученик — исполнитель.', 'Баллы и комментарии обновляют прогресс, навыки, ошибки и аналитические показатели.'),
        'theory': ('Публикация знаний', 'Теория хранится как блоки контента с черновиком, предпросмотром и публикацией. Ученик получает только опубликованные блоки, связанные с его курсом или уроком.', 'Преподаватель — редактор; ученик — читатель и источник обратной связи.', 'Изучение и вопросы влияют на обратную связь урока и будущие повторения.'),
        'analytics': ('Метрики из фактов', 'Аналитика не хранит случайные цифры: она агрегирует проверки, посещения, завершённые уроки, StudentSkill и историю ошибок.', 'Ученик видит личные метрики; преподаватель — расширенный разбор ученика.', 'Новая проверка или завершённый урок меняют KPI, карту навыков, прогноз и сигналы внимания.'),
        'dashboard': ('Операционный центр', 'Дашборд собирает ближайшие действия из курсов, работ, расписания и уведомлений. Он не создаёт фиктивную активность, а показывает состояние связанных сущностей.', 'Ученик; преподаватель видит собственные рабочие сводки.', 'Из карточек можно перейти в первоисточник: курс, урок, работу, профиль или аналитику.'),
        'submissions': ('Ответ ученика и проверка', 'Редактор хранит черновики и версии ответа, а отправка создаёт проверяемую запись. Преподаватель оценивает именно отправленную версию, а не локальное содержимое поля.', 'Ученик — автор; преподаватель — проверяющий.', 'После проверки статус и баллы становятся частью истории задания и аналитики.'),
        'profile': ('Профиль и настройки', 'Профиль хранит личные поля, изображения, часовой пояс и цели. Системные показатели — стрик, посещения, XP — рассчитываются отдельно из событий и не редактируются формой профиля.', 'Владелец профиля; создатель — защищённый системный профиль.', 'Часовой пояс влияет на расписание и Telegram, описание и цели отображаются в личных экранах.'),
        'schedule': ('Расписание как события', 'Календарь показывает события занятий в часовом поясе пользователя. Событие связывает ученика, преподавателя, курс и комнату урока.', 'Преподаватель создаёт и переносит; ученик видит и входит.', 'Изменение события меняет ближайшие занятия на дашборде и напоминания Telegram.'),
        'telegram': ('Внешний канал уведомлений', 'Профиль генерирует одноразовый код, бот связывает Telegram chat с пользователем, а уведомления используют сохранённую связь и часовой пояс.', 'Пользователь; BooStudy web; Telegram-бот; Mini App.', 'Связь не дублирует данные платформы: она доставляет события расписания, дедлайнов и доступные действия.')
    }
    component_maps = {
        'courses': [
            ('Курс', 'Корневая сущность ученика: цель, программа, ожидаемый результат, дата экзамена и статус.'),
            ('Версия маршрута', 'Неизменяемый снимок структуры курса; новая правка создаёт следующую версию и позволяет сравнить изменения.'),
            ('Модули', 'Логические блоки программы, упорядочивающие уроки и связывающие их с результатом обучения.'),
            ('Уроки', 'Запланированные или проведённые занятия с порядком, датой, длительностью, статусом и входом в Studio.'),
            ('ExamSkill', 'Атомарная тема экзамена: код, раздел, номера задач, сложность и prerequisite-зависимости.'),
            ('StudentSkill', 'Персональное освоение навыка: процент, уровень уверенности, последняя диагностика, ошибки и дата повторения.'),
            ('LearningItem', 'Конкретный элемент маршрута: теория, практика, ДЗ, контроль или повторение с дедлайном и причиной появления.'),
            ('Мастер программы', 'Форма цели, частоты, длительности, нагрузки ДЗ, режима диагностики и стартового прогноза.'),
            ('Генератор', 'Подбирает элементы по цели, навыкам, prerequisite, прогнозу и доступному времени; предупреждения объясняют спорные места.'),
            ('Недельный план и центр внимания', 'Показывают просрочки, обязательные повторения, ошибки и незавершённые уроки, чтобы менять маршрут по фактам.'),
            ('Запуск и результат', 'Старт переводит урок в Studio и переносит agenda; завершение создаёт LessonOutcome, обновляет навыки, ошибки и аналитику.')
        ],
        'students': [('Список', 'Фильтры и карточки пользователей.'), ('Приглашение', 'Одноразовая ссылка регистрации.'), ('Связь', 'Наставник и права доступа.'), ('Контекст', 'Переход к профилю, дашборду, курсу и расписанию.'), ('События', 'Изменения связи влияют на видимость данных.')],
        'lesson-room': [('Шапка', 'Ученик, урок, синхронизация и этап.'), ('Daily', 'Видео и аудио-сессия участников.'), ('Пространства', 'Практика, теория, доска, материалы и задания.'), ('Панель урока', 'Этап, таймер, маршрут, заметки, статус и понимание.'), ('Realtime', 'Серверное состояние комнаты и события синхронизации.'), ('Outcome', 'Итог урока и следующий шаг.')],
        'assignments': [('Работа', 'Ученик, тип, срок и правила.'), ('Источник', 'ID, генератор, шаблон или быстрый пробник.'), ('Submission', 'Версии ответа и вложений ученика.'), ('Review', 'Баллы, комментарии, статус и доработка.'), ('Метрики', 'Навыки, ошибки, прогресс и аналитика.')],
        'theory': [('Блок', 'Тема, цель, время чтения и статус.'), ('Редактор', 'Текст, код, формулы, изображения и файлы.'), ('Предпросмотр', 'Проверка отображения до публикации.'), ('Публикация', 'Доступ ученику через курс или урок.'), ('Learning cycle', 'Изучение, отметка, обратная связь и повторение.')],
        'analytics': [('Факты', 'Проверки, посещения, уроки и ответы.'), ('KPI', 'Выполнение, средняя оценка, пробники и посещаемость.'), ('Динамика', 'Изменение результата за период.'), ('Карта навыков', 'StudentSkill по темам и prerequisite.'), ('Прогноз', 'Диапазон результата с объяснением неопределённости.'), ('Сигналы', 'Ошибки, повторения и точки внимания.')],
        'profile': [('Identity', 'Имя, логин, роль и доступ.'), ('Контент', 'О себе, цели и личные настройки.'), ('Изображения', 'Аватар и обложка с кадрированием.'), ('Timezone', 'Часовой пояс для расписания и Telegram.'), ('Derived metrics', 'Стрик, XP и посещаемость считаются из событий.')],
        'schedule': [('Event', 'Ученик, преподаватель, курс и время.'), ('Timezone', 'Преобразование времени под пользователя.'), ('Calendar', 'Неделя, месяц и фильтры.'), ('Room link', 'Переход в конкретный урок.'), ('Reminders', 'Telegram-события по опубликованному занятию.')],
        'telegram': [('Auth code', 'Одноразовый код из профиля.'), ('Bot link', 'Привязка Telegram chat к User.'), ('Mini App', 'Расписание и доступные действия.'), ('Digest', 'Напоминания и дедлайны.'), ('Unlink', 'Безопасное отключение связи.')],
        'dashboard': [('Summary', 'Сводка текущего состояния.'), ('Queue', 'Активные работы и ближайшие действия.'), ('History', 'Последние уроки и события.'), ('Trajectory', 'Слабые темы и маршрут.'), ('Shortcuts', 'Переход к первоисточнику данных.')],
        'submissions': [('Assignment', 'Условие и критерии.'), ('Editor', 'Ответ, код или файл.'), ('Drafts', 'Сохранённые промежуточные версии.'), ('Submit', 'Фиксация версии для проверки.'), ('Feedback', 'Баллы, комментарии и повторная отправка.')],
        'start': [('Session', 'Авторизация и активная роль.'), ('Navigation', 'V2-навигация по доступным разделам.'), ('Context', 'Текущий ученик, курс или урок.'), ('Action', 'Изменение конкретной сущности.'), ('Notification', 'Подтверждение результата на том же экране.')]
    }
    deep_details = {
        'courses': {
            'workflow': [
                ('1. Контекст ученика', 'Преподаватель открывает конкретного ученика и выбирает экзаменационную программу. Курс всегда принадлежит этому ученику, поэтому все последующие метрики и уроки не смешиваются с чужими данными.'),
                ('2. Цель и ограничения', 'В мастере задаются цель/балл, дата экзамена, частота занятий, длительность урока, допустимая нагрузка домашних работ и режим диагностики. Эти параметры становятся входом генератора, а не декоративными полями.'),
                ('3. Карта навыков', 'К курсу привязываются ExamSkill с кодом, номерами заданий, сложностью и prerequisite. После диагностики у ученика появляются StudentSkill с процентом освоения, уверенностью, ошибками и датой следующего повторения.'),
                ('4. Построение версии', 'Генератор подбирает LearningItem и раскладывает их по модулям и неделям. Каждое изменение создаёт новую версию маршрута: опубликованная версия остаётся снимком для истории, черновик можно пересобрать и сравнить.'),
                ('5. Проверка перед публикацией', 'Мастер показывает предупреждения: нет навыков, разорваны prerequisite, нет времени до экзамена, перегружена неделя или отсутствуют материалы. Публикация доступна только после устранения блокирующих предупреждений.'),
                ('6. Запуск занятия', 'Урок из маршрута получает дату и статус, а кнопка запуска открывает каноничную Studio-комнату с тем же course/module/lesson-контекстом. Ученик видит только назначенные ему элементы.'),
                ('7. Факт вместо плана', 'Завершение урока создаёт LessonOutcome: фактическое время, освоенные навыки, ошибки, комментарий и следующий шаг. Эти факты обновляют недельный план, центр внимания, аналитику и прогноз.'),
                ('8. Пересборка', 'Если диагностика или проверка выявила слабую тему, преподаватель не исправляет цифру вручную: он добавляет повторение или меняет навык. Следующая версия маршрута объясняет, почему элемент появился и что именно он закрывает.')
            ],
            'states': [
                ('Курс', 'draft → active → paused → completed/archived', 'В archived нельзя создавать новые уроки, история остаётся доступной.'),
                ('Версия маршрута', 'draft → review → published → superseded', 'Одновременно для курса действует одна published-версия.'),
                ('LearningItem', 'planned → in_progress → completed → needs_review', 'Статус меняется по факту урока, проверки или отметки ученика.'),
                ('Урок', 'scheduled → live → completed → cancelled', 'live открывает Studio, completed создаёт outcome.'),
                ('Навык', 'unknown → emerging → practiced → mastered', 'Переход рассчитывается из проверенных фактов и повторений.')
            ],
            'permissions': ['Преподаватель создаёт курс, навыки, версии, модули, уроки и назначения.', 'Ученик читает опубликованный маршрут, проходит LearningItem и видит собственный прогресс.', 'Создатель и администратор видят полный контекст для поддержки, но не подменяют факты ученика.', 'Родитель получает только разрешённую сводку без редактора и внутренних комментариев.'],
            'persistence': ['Course и его версия сохраняются в PostgreSQL.', 'Модули, уроки и LearningItem имеют ссылки на курс и порядок внутри версии.', 'StudentSkill, LessonOutcome и проверки являются источниками прогресса; KPI не вводятся вручную.', 'Каждый переход статуса должен подтверждаться уведомлением и переживать обновление страницы.', 'Импорт/экспорт должен переносить идентификаторы навыков, порядок, статусы публикации и связи prerequisite.'],
            'integrations': ['Генератор использует ExamSkill, StudentSkill, prerequisite, дату экзамена и доступное время.', 'Studio получает lesson_id, course_id и активный этап; результат возвращается в курс.', 'Расписание создаёт вход в конкретный урок, а Telegram отправляет напоминание по часовому поясу пользователя.', 'Аналитика читает completed submissions, посещения, outcomes и историю навыков.'],
            'checks': ['Создать курс без навыков: интерфейс показывает блокирующее предупреждение.', 'Собрать маршрут, опубликовать версию и обновить страницу: версия остаётся опубликованной.', 'Запустить урок из карточки курса в роли преподавателя и войти учеником: открывается одна Studio-комната.', 'Завершить урок с ошибкой по навыку: в центре внимания появляется повторение.', 'Создать новую версию: старая не меняется задним числом, а ученик видит опубликованную версию.']
        },
        'lesson-room': {
            'workflow': [('Контекст', 'Урок открывается с учеником, курсом и текущим этапом.'), ('Синхронизация', 'Сервер хранит этап, таймер, активную вкладку и состояние доски.'), ('Работа', 'Участники используют Daily, практику, теорию, доску, материалы и задания.'), ('Итог', 'Панель фиксирует статус ученика, понимание, заметки и следующий шаг.')],
            'states': [('Этап', 'preparation → practice → summary', 'Переход ведущего виден ученику.'), ('Таймер', 'idle → running → paused → finished', 'Для каждого этапа хранится своё оставшееся время.'), ('Комната', 'scheduled → live → completed', 'Закрытие создаёт LessonOutcome.')],
            'permissions': ['Преподаватель управляет этапом, таймером, доской и принудительной синхронизацией.', 'Ученик меняет собственный статус и отправляет саморефлексию.', 'Оба участника видят только данные текущей комнаты.'],
            'persistence': ['Realtime-события восстанавливаются после обновления страницы.', 'Код, материалы, доска и панель используют lesson_id как ключ.', 'Финальный outcome является источником для курса и аналитики.'],
            'integrations': ['Daily для видео; Socket.IO для синхронизации; хранилище для материалов; проверка для отправки кода.'],
            'checks': ['Открыть две роли, переключить этап и обновить обе страницы.', 'Поставить паузу ученику и проверить статус у преподавателя.', 'Нарисовать, открыть материалы и вернуться на доску без потери состояния.']
        },
        'assignments': {
            'workflow': [('Конструктор', 'Автор выбирает учеников, тип работы, источник задач, дедлайн и правила проверки.'), ('Пул', 'Генератор, шаблон или ручные ID формируют карточки; до публикации их можно заменить и проверить.'), ('Выдача', 'Публикация создаёт assignment для каждого ученика и показывает работу в его очереди.'), ('Отправка', 'Ученик сохраняет версии ответа, прикладывает файлы и фиксирует одну версию отправкой.'), ('Проверка', 'Преподаватель открывает именно отправленную версию, ставит баллы по заданиям, комментарий и статус.'), ('Цикл доработки', 'Статус needs_revision возвращает работу ученику; новая отправка сохраняет историю, не затирая предыдущую.')],
            'states': [('Работа', 'draft → published → in_progress → submitted → reviewing → graded/needs_revision', 'Статус виден обеим ролям.'), ('Версия', 'draft → submitted → reviewed', 'Оценка привязана к submitted-версии.'), ('Задание', 'pending → answered → checked', 'Баллы учитываются только после проверки.')],
            'permissions': ['Преподаватель создаёт и проверяет работы связанных учеников.', 'Ученик редактирует только свой draft и не меняет итоговую оценку.', 'Создатель и администратор видят очередь для поддержки и аудита.'],
            'persistence': ['Assignment, task cards, submission versions, review rows и вложения связаны по ID.', 'Баллы и комментарии записываются до смены итогового статуса.', 'История отправок не удаляется при возврате на доработку.'],
            'integrations': ['Генератор и библиотека дают источник задач; курс даёт навыки; проверка обновляет аналитику; Telegram уведомляет о дедлайне и результате.'],
            'checks': ['Создать draft и обновить страницу.', 'Отправить работу учеником и убедиться, что она появилась в очереди преподавателя.', 'Проверить балл/комментарий, вернуть на доработку и повторно отправить без потери истории.']
        },
        'theory': {
            'workflow': [('Автор', 'Преподаватель создаёт блок, выбирает группу, время чтения и добавляет текст, код, формулы, файлы и мини-проверки.'), ('Черновик', 'Сохранение не публикует материал: его можно открыть в предпросмотре и исправить.'), ('Публикация', 'Опубликованный блок появляется только у учеников с доступом к курсу/назначению.'), ('Изучение', 'Ученик читает, отмечает прогресс, сохраняет закладку и личную заметку.'), ('Обратная связь', 'Checkpoint фиксирует попытки и правильность, feedback сообщает преподавателю уровень понимания.'), ('Повторение', 'Низкий результат или назначение преподавателя создаёт следующий учебный шаг.')],
            'states': [('Блок', 'draft → published → archived', 'Видимость ученика начинается с published.'), ('Чтение', 'unopened → in_progress → read', 'Прогресс и позиция переживают обновление.'), ('Проверка', 'unanswered → correct/incorrect', 'Попытки и объяснение сохраняются.')],
            'permissions': ['Преподаватель редактирует свои блоки и назначает их ученикам.', 'Ученик не меняет содержание, но пишет заметку, отвечает на checkpoint и оставляет feedback.', 'Администратор видит контент для аудита.'],
            'persistence': ['TheoryBlock хранит содержание и статус публикации.', 'StudentTheoryState хранит процент, позицию, bookmark и is_read.', 'CheckpointAttempt, Note и Feedback сохраняются отдельными связанными записями.'],
            'integrations': ['Курс и LearningItem определяют доступ; комната показывает теорию; аналитика читает результат; файлы идут через общее хранилище.'],
            'checks': ['Сохранить черновик и убедиться, что ученик его не видит.', 'Опубликовать, пройти блок учеником и обновить страницу.', 'Ответить на checkpoint неверно/верно и проверить попытки и feedback преподавателя.']
        },
        'analytics': {
            'workflow': [('Сбор фактов', 'Система получает проверки, отправки, посещения, уроки, StudentSkill и ошибки.'), ('Агрегация', 'KPI и карта навыков пересчитываются из фактов за выбранный период.'), ('Интерпретация', 'Слабая тема связывается с ошибкой, prerequisite и конкретным LearningItem.'), ('Действие', 'Преподаватель добавляет повторение или меняет маршрут; ученик выбирает следующий шаг.'), ('Проверка эффекта', 'Следующая работа сравнивается с предыдущей динамикой.')],
            'states': [('Метрика', 'no_data → partial → reliable', 'Нули означают отсутствие фактов.'), ('Навык', 'unknown → emerging → practiced → mastered', 'Переход основан на проверенных ответах.'), ('Прогноз', 'calculated → recalculated', 'Меняется после новых фактов.')],
            'permissions': ['Ученик видит свои KPI и прогноз.', 'Преподаватель видит детализацию связанного ученика.', 'Администратор видит агрегаты для контроля системы.'],
            'persistence': ['Первичны события и оценки; визуальные KPI строятся при запросе.', 'Период фильтра не меняет исходные факты.', 'Каждый сигнал содержит ссылку на источник, если он доступен.'],
            'integrations': ['Проверка, курс, комната, расписание и теория поставляют факты; дашборд показывает краткую выжимку.'],
            'checks': ['Проверить пустой профиль: нет случайных чисел.', 'Завершить проверку и увидеть изменение KPI.', 'Открыть слабую тему и перейти к первоисточнику задания или навыка.']
        },
        'profile': {
            'workflow': [('Identity', 'Владелец меняет разрешённые личные поля, не затрагивая роль и системный ID.'), ('Контент', 'О себе и цели недели сохраняются как личные данные.'), ('Медиа', 'Аватар/обложка проходят загрузку и кадрирование, после чего получают постоянный URL.'), ('Timezone', 'Выбранный IANA-пояс сохраняется и используется календарём и Telegram.'), ('Проверка', 'После ответа сервера экран показывает уведомление, обновление страницы подтверждает сохранение.')],
            'states': [('Профиль', 'incomplete → onboarding_done', 'Гайд показывается только до завершения первичного заполнения.'), ('Изображение', 'empty → uploading → ready', 'Ошибка не должна подменяться случайной аватаркой.'), ('Цель', 'planned → active → completed', 'Цель принадлежит текущему ученику.')],
            'permissions': ['Владелец редактирует свои данные.', 'Создательский профиль защищён от обычного редактирования.', 'Преподаватель видит только разрешённую карточку ученика.'],
            'persistence': ['User/Profile и Student хранят личные поля отдельно от derived metrics.', 'Стрик, XP и посещения считаются из событий.', 'Файлы лежат в хранилище, URL хранится в профиле.'],
            'integrations': ['Timezone используется расписанием и Telegram; цели читаются дашбордом; аватар — навигацией и карточками.'],
            'checks': ['Создать нового ученика и убедиться в пустом профиле без хардкода.', 'Изменить timezone, обновить страницу и проверить календарь.', 'Загрузить изображение и открыть профиль из другой роли.']
        },
        'schedule': {
            'workflow': [('Создание', 'Преподаватель выбирает ученика, курс, дату, длительность и тип занятия.'), ('Публикация', 'Событие появляется в календаре обеих ролей и получает ссылку в комнату.'), ('Перенос', 'Изменяется одно событие, а не создаётся дубликат.'), ('Напоминание', 'Telegram отправляет уведомление с локальным временем получателя.'), ('Вход', 'Кнопка события открывает конкретный lesson_id.')],
            'states': [('Событие', 'draft → scheduled → live → completed/cancelled', 'Статус определяет доступ к комнате.'), ('Напоминание', 'pending → sent/failed', 'Ошибка доставки не меняет событие.')],
            'permissions': ['Преподаватель создаёт и переносит занятия.', 'Ученик видит свои события и входит в комнату.', 'Родитель видит разрешённую сводку.'],
            'persistence': ['Дата хранится с timezone-aware значением; отображение преобразуется в пояс пользователя.', 'Событие связано с lesson/course/student/teacher.', 'Перенос сохраняет историю и обновляет напоминание.'],
            'integrations': ['Курс даёт урок; комната принимает lesson_id; дашборд показывает ближайшее событие; Telegram доставляет напоминание.'],
            'checks': ['Создать событие в одном поясе и сверить у ученика.', 'Перенести занятие и убедиться, что старый слот исчез.', 'Войти по ссылке из календаря и проверить тот же урок.']
        }
    }
    generic_deep = {
        'workflow': [('Открытие', 'Система загружает только доступный текущей роли контекст и показывает его в шапке.'), ('Изменение', 'Пользователь выполняет действие в форме или карточке, после чего сервер проверяет права и входные данные.'), ('Сохранение', 'Изменение записывается в PostgreSQL, а уведомление появляется на том же экране.'), ('Продолжение', 'Связанные V2-экраны читают тот же источник данных, поэтому результат виден без ручного дублирования.')],
        'states': [('Данные', 'empty → draft → active → completed', 'Пустое состояние не является хардкодом и показывает отсутствие факта.'), ('Доступ', 'allowed → denied', '403 означает отсутствие права или неверный контекст, а не повод использовать legacy-маршрут.')],
        'permissions': ['Пользователь изменяет только принадлежащие ему поля.', 'Преподаватель видит связанные данные ученика в рамках учебного контекста.', 'Создатель и администратор используют служебные операции по RBAC.'],
        'persistence': ['Источник данных и идентификатор записи сохраняются на сервере.', 'Обновление страницы не должно возвращать форму к шаблонным значениям.', 'Производные показатели пересчитываются из событий, а не вводятся вручную.'],
        'integrations': ['Связанные разделы получают изменения через каноничные V2-ссылки.', 'Telegram используется только для уведомлений, если раздел с ним связан.'],
        'checks': ['Выполнить действие и обновить страницу.', 'Проверить результат второй ролью.', 'Открыть пустое состояние и убедиться, что нет фиктивных чисел.']
    }
    for item in items:
        detail = operational.get(item['slug'], operational['start'])
        item.update(detail)
        explanation = system_explanations.get(item['slug'], system_explanations['start'])
        item['system_title'], item['architecture'], item['participants'], item['data_effect'] = explanation
        item['components'] = component_maps.get(item['slug'], component_maps['start'])
        detail = deep_details.get(item['slug'], generic_deep)
        item.update(detail)
        item['audience'] = audience
    return items


@main_bp.route('/guidebook')
@login_required
def guidebook():
    role = 'teacher' if get_active_role() in {'creator', 'admin', 'tutor', 'teacher'} else 'student'
    requested = request.args.get('role')
    if requested in {'teacher', 'student'} and (role == requested or current_user.is_creator() or current_user.is_admin()):
        role = requested
    return render_template('guidebook.html', audience=role, sections=_guidebook_sections(role))


@main_bp.route('/guidebook/<audience>/<slug>')
@login_required
def guidebook_detail(audience, slug):
    if audience not in {'teacher', 'student'}:
        abort(404)
    active_role = get_active_role()
    can_view = audience == 'student' or active_role in {'creator', 'admin', 'tutor', 'teacher'} or current_user.is_creator() or current_user.is_admin()
    if not can_view:
        abort(403)
    sections = _guidebook_sections(audience)
    section = next((item for item in sections if item['slug'] == slug), None)
    if section is None:
        abort(404)
    return render_template('guidebook_detail.html', audience=audience, section=section, sections=sections)


@main_bp.route('/faq')
def faq():
    """База знаний / FAQ для учеников и родителей."""
    return render_template('faq.html', active_page='faq')


@main_bp.route('/platform-bug-reports')
@login_required
def platform_bug_reports():
    """Страница просмотра и управления баг-репортами пользователей (создатель/администратор)."""
    if not (current_user.is_creator() or current_user.is_admin() or current_user.is_chief_admin()):
        flash('Доступ запрещен', 'error')
        return redirect(url_for('main.dashboard'))
    return redirect(url_for('admin.admin_testers_page'), code=302)


@main_bp.route('/api/student/<int:student_id>/debug-streak', methods=['POST'])
@login_required
def debug_streak(student_id):
    """Тестовый API: недоступен в рабочем окружении."""
    if not current_app.config.get('TESTING'):
        abort(404)
    if not current_user.is_creator():
        abort(403)

    from app.models import Student
    student = Student.query.get_or_404(student_id)
    payload = request.get_json(silent=True) or {}
    
    if 'streak_days' in payload:
        try:
            student.streak_days = int(payload['streak_days'])
            if 'streak_frozen' in payload:
                student.streak_frozen = bool(payload['streak_frozen'])
            db.session.commit()
            return jsonify({
                'success': True, 
                'streak_days': student.streak_days, 
                'streak_frozen': student.streak_frozen
            })
        except ValueError:
            return jsonify({'success': False, 'error': 'Invalid streak value'}), 400
            
    return jsonify({'success': False, 'error': 'Missing streak_days'}), 400


def is_godmode_user():
    role = get_active_role()
    return role == 'creator' or getattr(current_user, 'is_admin', lambda: False)() or role in ['admin', 'chief_admin']


@main_bp.route('/api/students/<int:student_id>/link_tutor', methods=['POST'])
@login_required
def link_tutor(student_id):
    """Привязывает ученика к текущему создателю/преподавателю (1-Click Link)."""
    if not is_godmode_user() and getattr(current_user, 'role', '') not in ['teacher', 'tutor', 'admin']:
        return jsonify({'status': 'error', 'message': 'Недостаточно прав (403)'}), 403

    try:
        from app.models import Student
        student = Student.query.get(student_id)
        if not student:
            student = Student.query.filter_by(user_id=student_id).first()
        if not student:
            user = User.query.get_or_404(student_id)
            student = Student.query.filter_by(user_id=user.id).first()
            if not student:
                student = Student(
                    user_id=user.id,
                    name=user.full_name or user.username,
                    is_active=True,
                )
                db.session.add(student)

        target_tutor_id = current_user.id
        student.mentor_id = target_tutor_id
        try:
            db.session.flush()
            from app.realtime.events import emit_student_event
            emit_student_event(
                'student.updated',
                student,
                actor_id=current_user.id,
                extra_payload={'action': 'link_tutor', 'tutor_id': target_tutor_id},
            )
        except Exception:
            pass
        db.session.commit()

        return jsonify({
            'status': 'success',
            'success': True,
            'message': f'Ученик {student.name} успешно привязан!',
            'student_id': student.student_id,
            'tutor_id': target_tutor_id
        }), 200
    except Exception as e:
        db.session.rollback()
        print(f"[LINK_TUTOR ERROR] EXCEPTION DURING COMMIT: {str(e)}\n")
        logger.error(f"Error in link_tutor: {e}", exc_info=True)
        return jsonify({'status': 'error', 'message': 'Внутренняя ошибка сервера'}), 500


@main_bp.route('/api/students/<int:student_id>/unlink_tutor', methods=['POST'])
@login_required
def unlink_student_tutor(student_id):
    """Отвязывает ученика от текущего преподавателя/создателя (Reset mentor_id)."""
    print(f"\n[UNLINK_TUTOR DEBUG] Triggered for student_id={student_id} by user={current_user.username}")
    try:
        if not is_godmode_user() and getattr(current_user, 'role', '') not in ['teacher', 'tutor', 'admin']:
            return jsonify({'status': 'error', 'message': 'Недостаточно прав (403)'}), 403

        from app.models import Student
        student = Student.query.get(student_id)
        if not student:
            student = Student.query.filter_by(user_id=student_id).first()

        if not student:
            return jsonify({'status': 'error', 'message': 'Ученик не найден в БД'}), 404

        prev_mentor_id = student.mentor_id
        student.mentor_id = None
        try:
            from app.realtime.events import emit_student_event
            emit_student_event(
                'student.updated',
                student,
                mentor_id=prev_mentor_id,
                actor_id=current_user.id,
                extra_payload={'action': 'unlink_tutor', 'tutor_id': None},
            )
        except Exception:
            pass
        db.session.commit()
        print(f"[UNLINK_TUTOR DEBUG] SUCCESS! student_id={student.student_id} is now unlinked (mentor_id = None)\n")

        return jsonify({
            'status': 'success',
            'success': True,
            'message': 'Привязка к ученику успешно снята!'
        }), 200

    except Exception as e:
        db.session.rollback()
        print(f"[UNLINK_TUTOR ERROR] EXCEPTION: {str(e)}\n")
        logger.error(f"Error in unlink_student_tutor: {e}", exc_info=True)
        return jsonify({'status': 'error', 'message': 'Ошибка базы данных'}), 500


@main_bp.route('/api/admin/users/<int:user_id>/update', methods=['POST'])
@login_required
def admin_update_user(user_id):
    """Быстрое редактирование имени, email, роли и статуса пользователя администратором/создателем."""
    print(f"\n[USER_UPDATE DEBUG] Updating user_id={user_id} by user={current_user.username}")
    if not is_godmode_user() and getattr(current_user, 'role', '') not in ['admin', 'chief_admin']:
        return jsonify({'status': 'error', 'message': 'Недостаточно прав (403)'}), 403

    try:
        target_user = User.query.get_or_404(user_id)
        payload = request.get_json(force=True, silent=True) or request.get_json(silent=True) or request.form
        print(f"[USER_UPDATE DEBUG] Received payload: {payload}")

        new_role = payload.get('role', target_user.role)
        new_username = payload.get('username', target_user.username)
        new_email = payload.get('email', target_user.email)
        is_active_val = payload.get('is_active')

        # ⛔ ЗАЩИТА ИММУНИТЕТА СОЗДАТЕЛЯ
        if target_user.username == 'creator' or target_user.role == 'creator':
            if new_role != 'creator':
                return jsonify({'status': 'error', 'message': '⛔ Запрещено изменять роль каноничного профиля Создателя!'}), 400

        if new_username:
            target_user.username = new_username
        if new_email:
            target_user.email = new_email
        if new_role:
            target_user.role = new_role
        if is_active_val is not None:
            target_user.is_active = bool(is_active_val)

        try:
            from app.models import Student as _LiveStudent
            from app.realtime.events import emit_student_event
            _st = _LiveStudent.query.filter_by(user_id=target_user.id).first()
            emit_student_event(
                'student.updated',
                _st,
                student_user_id=target_user.id,
                student_name=target_user.full_name or target_user.username,
                actor_id=current_user.id,
                extra_payload={
                    'action': 'admin_update_user',
                    'username': target_user.username,
                    'email': target_user.email or '',
                    'role': target_user.role or '',
                    'is_active': bool(target_user.is_active),
                },
            )
        except Exception:
            pass
        db.session.commit()
        return jsonify({
            'status': 'success',
            'success': True,
            'message': f'Пользователь {target_user.username} успешно обновлен!',
            'user': {
                'id': target_user.id,
                'username': target_user.username,
                'email': target_user.email,
                'role': target_user.role,
                'is_active': target_user.is_active
            }
        }), 200
    except Exception as e:
        db.session.rollback()
        print(f"[USER_UPDATE ERROR] {str(e)}\n")
        logger.error(f"Error in admin_update_user: {e}", exc_info=True)
        return jsonify({'status': 'error', 'message': 'Внутренняя ошибка сервера'}), 500


@main_bp.route('/api/student/<int:student_id>/debug-xp', methods=['POST'])
@login_required
def debug_xp(student_id):
    """Тестовый API: недоступен в рабочем окружении."""
    if not current_app.config.get('TESTING'):
        abort(404)
    if not current_user.is_creator():
        abort(403)

    from app.models import Student
    from app.utils.xp_service import calculate_level_from_xp
    student = Student.query.get_or_404(student_id)
    payload = request.get_json(silent=True) or {}
    
    if 'xp' in payload:
        try:
            student.xp = max(0, int(payload['xp']))
            student.level = calculate_level_from_xp(student.xp)
            db.session.commit()
            return jsonify({
                'success': True,
                'xp': student.xp,
                'level': student.level
            })
        except ValueError:
            return jsonify({'success': False, 'error': 'Invalid XP value'}), 400
            
    return jsonify({'success': False, 'error': 'Missing xp'}), 400


@main_bp.route('/api/student/<int:student_id>/debug-achievements', methods=['POST'])
@login_required
def debug_achievements(student_id):
    """Тестовый API: недоступен в рабочем окружении."""
    if not current_app.config.get('TESTING'):
        abort(404)
    if not current_user.is_creator():
        abort(403)

    from app.models import Student
    from app.utils.achievement_service import grant_achievement, revoke_achievement
    student = Student.query.get_or_404(student_id)
    payload = request.get_json(silent=True) or {}
    
    key = payload.get('achievement_key')
    action = payload.get('action')
    
    if not key:
        return jsonify({'success': False, 'error': 'Missing achievement_key'}), 400
        
    if action == 'grant':
        granted = grant_achievement(student, key, award_xp=True)
        return jsonify({'success': True, 'action': 'grant', 'status': 'granted' if granted else 'already_had'})
    elif action == 'revoke':
        revoked = revoke_achievement(student, key)
        return jsonify({'success': True, 'action': 'revoke', 'status': 'revoked' if revoked else 'did_not_have'})
        
    return jsonify({'success': False, 'error': 'Invalid action'}), 400


@main_bp.route('/student/mistakes')
@login_required
def student_mistakes():
    from app.models import Student, Answer, Submission, db
    from flask import flash, redirect, url_for, render_template
    from sqlalchemy import or_
    
    student = Student.query.filter_by(user_id=current_user.id).first()
    if not student:
        flash("Только ученики имеют доступ к работе над ошибками.", "warning")
        return redirect(url_for('main.dashboard'))
        
    mistakes_raw = Answer.query.join(Submission).filter(
        Submission.student_id == student.student_id,
        or_(
            Answer.is_correct == False,
            db.and_(Answer.score == 0, Answer.reviewed_at.isnot(None))
        )
    ).all()
    
    mistakes = [ans for ans in mistakes_raw if ans.assignment_task and ans.assignment_task.task]
    mistakes.sort(key=lambda a: getattr(a.assignment_task.task, 'task_number', 0) or 0)
    from app.task_bank.exposure import record_task_exposure
    for answer in mistakes:
        record_task_exposure(
            db.session,
            student.student_id,
            answer.assignment_task.task_id,
            context_type='error_review',
            context_id=answer.answer_id,
            error_review=True,
        )
    if mistakes:
        db.session.commit()
    unique_topics = sorted({a.assignment_task.task.task_number for a in mistakes if a.assignment_task.task.task_number})
    
    return render_template(
        'student_mistakes.html',
        student=student,
        mistakes=mistakes,
        unique_topics=unique_topics,
        mistakes_count=len(mistakes)
    )



@main_bp.route('/student/mistakes/<int:answer_id>/retry', methods=['POST'])
@login_required
def retry_mistake(answer_id):
    from app.models import Student, Answer, Submission, db
    from flask import request, jsonify
    
    student = Student.query.filter_by(user_id=current_user.id).first()
    if not student:
        return jsonify({'success': False, 'message': 'Доступ запрещен'}), 403
        
    ans = Answer.query.get_or_404(answer_id)
    if ans.submission.student_id != student.student_id:
        return jsonify({'success': False, 'message': 'Доступ запрещен'}), 403
        
    data = request.get_json() or {}
    new_answer_val = data.get('new_answer', '').strip()
    
    # Сравниваем ответ с эталонным
    correct_ans = ans.assignment_task.answer_override or ans.assignment_task.task.answer
    if correct_ans:
        correct_ans = correct_ans.strip()
        
    if correct_ans and new_answer_val == correct_ans:
        ans.is_correct = True
        ans.value = new_answer_val
        ans.score = ans.assignment_task.max_score or 1
        
        # Пересчитываем общий балл за работу
        sub = ans.submission
        all_answers = Answer.query.filter_by(submission_id=sub.submission_id).all()
        
        total_score = 0
        max_score = 0
        for a in all_answers:
            score_to_add = ans.score if a.answer_id == ans.answer_id else (a.score or 0)
            total_score += score_to_add
            max_score += a.assignment_task.max_score or 1
            
        sub.total_score = total_score
        sub.max_score = max_score
        if max_score > 0:
            sub.percentage = round((total_score / max_score) * 100, 2)
            
        try:
            db.session.commit()
            return jsonify({'success': True, 'message': 'Правильно! Ошибка исправлена!'})
        except Exception as e:
            db.session.rollback()
            return jsonify({'success': False, 'message': f'Ошибка сохранения: {str(e)}'})
    else:
        return jsonify({'success': False, 'message': 'Ответ неверный. Попробуйте еще раз!'})


@main_bp.route('/uploads/qa/<path:filename>')
def serve_qa_upload(filename):
    """Глобальная раздача скриншотов QA из папки uploads/qa."""
    import os
    from flask import send_from_directory, current_app
    upload_dir = os.path.join(current_app.config.get('UPLOAD_FOLDER', 'uploads'), 'qa')
    if not os.path.isabs(upload_dir):
        # Если путь относительный, строим от папки app
        base_dir = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
        upload_dir = os.path.join(base_dir, upload_dir)
    return send_from_directory(upload_dir, filename)



# =========================================================================
# V2 GROUPS & TEMPLATES MANAGEMENT (RBAC & DYNAMIC DB)
# =========================================================================
from core.db_models import SchoolGroup, GroupStudent, TaskTemplate, TemplateTask


@login_required
def teacher_groups():
    """Список групп и классов преподавателя."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        flash("Раздел доступен только для преподавателей", "warning")
        return redirect(url_for('main.dashboard'))

    from app.utils.qa_visibility import apply_active_student_user_filter, apply_group_qa_filter, apply_student_qa_filter
    if active_role in ['admin', 'creator']:
        groups = apply_group_qa_filter(SchoolGroup.query.filter_by(status='active'), actor=current_user).order_by(SchoolGroup.created_at.desc()).all()
        students = apply_active_student_user_filter(
            apply_student_qa_filter(Student.query, actor=current_user)
        ).order_by(Student.name.asc()).all()
    else:
        from app.utils.relationship_scope import get_student_pk_ids_for_tutor
        groups = apply_group_qa_filter(
            SchoolGroup.query.filter_by(owner_user_id=current_user.id, status='active'),
            actor=current_user,
        ).order_by(SchoolGroup.created_at.desc()).all()
        _tutor_sids = get_student_pk_ids_for_tutor(current_user.id)
        students = apply_active_student_user_filter(
            apply_student_qa_filter(Student.query.filter(Student.student_id.in_(_tutor_sids)), actor=current_user)
        ).order_by(Student.name.asc()).all() if _tutor_sids else []

    try:
        from app.models import Course
        courses = Course.query.all()
    except Exception:
        courses = []

    total_groups_count = len(groups)
    unique_student_ids = set()
    for g in groups:
        for gs in g.students:
            if gs.student_id:
                unique_student_ids.add(gs.student_id)
    total_students_count = len(unique_student_ids)

    return render_template(
        'main/groups.html',
        groups=groups,
        courses=courses,
        students=students,
        total_groups_count=total_groups_count,
        total_students_count=total_students_count
    )


@main_bp.route('/teacher/group/<int:group_id>', methods=['GET'])
@login_required
def teacher_group_detail(group_id):
    """Совместимый адрес: старый экран группы больше не должен рендериться."""
    return redirect(url_for('groups.group_view', group_id=group_id), code=302)


@main_bp.route('/api/teacher/groups', methods=['POST'])
@login_required
def api_create_group():
    """API создания новой группы."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Нет прав доступа'}), 403

    data = request.json or request.form or {}
    name = (data.get('name') or data.get('title') or '').strip()
    if not name:
        return jsonify({'status': 'error', 'message': 'Укажите название группы'}), 400

    subject = (data.get('subject') or '').strip()
    tag = (data.get('tag') or 'Мини-группа').strip()
    description = (data.get('description') or '').strip()
    telegram_chat_link = (data.get('telegram_chat_link') or '').strip()
    course_id = data.get('course_id')

    group = SchoolGroup(
        title=name,
        subject=subject,
        tag=tag,
        description=description,
        telegram_chat_link=telegram_chat_link,
        owner_user_id=current_user.id,
        status='active'
    )
    if course_id:
        try:
            group.course_id = int(course_id)
        except Exception:
            pass

    db.session.add(group)
    db.session.flush()

    student_ids = data.get('student_ids') or []
    if isinstance(student_ids, str):
        student_ids = [int(s.strip()) for s in student_ids.split(',') if s.strip().isdigit()]

    for sid in student_ids:
        try:
            sid_int = int(sid)
            gs = GroupStudent(group_id=group.group_id, student_id=sid_int, added_by_user_id=current_user.id)
            db.session.add(gs)
        except Exception as e:
            logging.error(f"Error attaching student {sid} to group: {e}")

    db.session.commit()

    return jsonify({
        'status': 'success',
        'group_id': group.group_id,
        'message': 'Группа успешно создана'
    }), 201


@main_bp.route('/api/teacher/groups/<int:group_id>', methods=['PUT', 'POST'])
@login_required
def api_update_group(group_id):
    """API обновления группы."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Нет прав доступа'}), 403

    group = SchoolGroup.query.get_or_404(group_id)
    if active_role not in ['admin', 'creator'] and group.owner_user_id != current_user.id:
        return jsonify({'status': 'error', 'message': 'Чужая группа'}), 403

    data = request.json or request.form or {}
    name = (data.get('name') or data.get('title') or '').strip()
    if name:
        group.title = name
    if 'subject' in data:
        group.subject = data.get('subject')
    if 'tag' in data:
        group.tag = data.get('tag')
    if 'description' in data:
        group.description = data.get('description')
    if 'telegram_chat_link' in data:
        group.telegram_chat_link = data.get('telegram_chat_link')
    if 'course_id' in data and data.get('course_id'):
        try:
            group.course_id = int(data.get('course_id'))
        except Exception:
            pass

    if 'student_ids' in data:
        student_ids = data.get('student_ids') or []
        if isinstance(student_ids, str):
            student_ids = [int(s.strip()) for s in student_ids.split(',') if s.strip().isdigit()]
        GroupStudent.query.filter_by(group_id=group.group_id).delete()
        for sid in student_ids:
            try:
                gs = GroupStudent(group_id=group.group_id, student_id=int(sid), added_by_user_id=current_user.id)
                db.session.add(gs)
            except Exception as e:
                logging.error(f"Error re-attaching student {sid}: {e}")

    db.session.commit()

    return jsonify({
        'status': 'success',
        'group_id': group.group_id,
        'message': 'Группа успешно обновлена'
    })


@main_bp.route('/api/teacher/groups/<int:group_id>', methods=['DELETE'])
@login_required
def api_delete_group(group_id):
    """API удаления группы (отвязка учеников)."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Нет прав доступа'}), 403

    group = SchoolGroup.query.get_or_404(group_id)
    if active_role not in ['admin', 'creator'] and group.owner_user_id != current_user.id:
        return jsonify({'status': 'error', 'message': 'Чужая группа'}), 403

    GroupStudent.query.filter_by(group_id=group.group_id).delete()
    db.session.delete(group)
    db.session.commit()

    return jsonify({
        'status': 'success',
        'message': 'Группа успешно удалена'
    })


@main_bp.route('/api/teacher/groups/<int:group_id>/students/add', methods=['POST'])
@login_required
def api_add_student_to_group(group_id):
    """API добавления ученика в группу."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Нет прав доступа'}), 403

    group = SchoolGroup.query.get_or_404(group_id)
    data = request.json or request.form or {}
    student_id = data.get('student_id')
    if not student_id:
        return jsonify({'status': 'error', 'message': 'Укажите ID ученика'}), 400

    existing = GroupStudent.query.filter_by(group_id=group.group_id, student_id=int(student_id)).first()
    if not existing:
        gs = GroupStudent(group_id=group.group_id, student_id=int(student_id), added_by_user_id=current_user.id)
        db.session.add(gs)
        db.session.commit()

    return jsonify({'status': 'success', 'message': 'Ученик добавлен в группу'})


@main_bp.route('/api/teacher/groups/<int:group_id>/students/<int:student_id>', methods=['DELETE'])
@login_required
def api_remove_student_from_group(group_id, student_id):
    """API отвязки ученика от группы."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Нет прав доступа'}), 403

    GroupStudent.query.filter_by(group_id=group_id, student_id=student_id).delete()
    db.session.commit()

    return jsonify({'status': 'success', 'message': 'Ученик отвязан от группы'})


@main_bp.route('/templates_library', methods=['GET'])
@main_bp.route('/teacher/templates', methods=['GET'])
@login_required
def teacher_templates_library():
    """Совместимые старые адреса списка шаблонов ведут в V2-контур."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        flash("Раздел доступен только для преподавателей", "warning")
        return redirect(url_for('main.dashboard'))
    return redirect(url_for('templates.templates_list'), code=302)


@main_bp.route('/api/teacher/templates/<int:template_id>/preview', methods=['GET'])
@login_required
def api_template_preview(template_id):
    """API получения данных предпросмотра шаблона (список задач)."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Нет прав доступа'}), 403

    template = TaskTemplate.query.get_or_404(template_id)
    if active_role not in ['admin', 'creator'] and template.created_by != current_user.id:
        return jsonify({'status': 'error', 'message': 'Чужой шаблон'}), 403

    tasks = []
    sorted_tt = sorted(template.template_tasks, key=lambda x: x.order if x.order is not None else 0)
    for idx, tt in enumerate(sorted_tt):
        t = tt.task
        if t:
            topic = getattr(t, 'topic_name', None) or getattr(t, 'topic', None) or getattr(t, 'subject', None) or 'Задание'
            task_num = getattr(t, 'task_number', None) or getattr(t, 'type', None) or (idx + 1)
            content = getattr(t, 'statement_html', None) or getattr(t, 'content_html', None) or getattr(t, 'question_text', None) or getattr(t, 'text', None) or getattr(t, 'description', None) or 'Текст задания'
            img = getattr(t, 'image_url', None) or None
            ans = getattr(t, 'answer', None) or None

            tasks.append({
                'task_id': t.task_id,
                'task_number': task_num,
                'topic': topic,
                'content': content,
                'image_url': img,
                'answer': ans
            })

    return jsonify({
        'status': 'success',
        'template_id': template.template_id,
        'title': template.name,
        'description': template.description or '',
        'template_type': template.template_type,
        'estimated_time': template.estimated_time or 45,
        'tasks_count': len(tasks),
        'tasks': tasks
    })


@main_bp.route('/api/teacher/templates/<int:template_id>', methods=['DELETE'])
@login_required
def api_delete_template(template_id):
    """API удаления шаблона из базы данных."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Нет прав доступа'}), 403

    template = TaskTemplate.query.get_or_404(template_id)
    if active_role not in ['admin', 'creator'] and template.created_by != current_user.id:
        return jsonify({'status': 'error', 'message': 'Чужой шаблон'}), 403

    TemplateTask.query.filter_by(template_id=template.template_id).delete()
    db.session.delete(template)
    db.session.commit()

    return jsonify({
        'status': 'success',
        'message': 'Шаблон успешно удален'
    })


@main_bp.route('/api/teacher/templates', methods=['POST'])
@main_bp.route('/api/templates/create', methods=['POST'])
@login_required
def api_create_template():
    """API создания нового шаблона заданий."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Нет прав доступа'}), 403

    data = request.json or request.form or {}
    title = (data.get('title') or data.get('name') or '').strip()
    if not title:
        return jsonify({'status': 'error', 'message': 'Укажите название шаблона'}), 400

    template_type = data.get('template_type', 'homework')
    description = (data.get('description') or '').strip()
    estimated_time = data.get('estimated_time', 45)
    category = data.get('category', 'ЕГЭ')
    task_ids = data.get('task_ids') or []

    template = TaskTemplate(
        name=title,
        description=description,
        template_type=template_type,
        category=category,
        estimated_time=int(estimated_time) if str(estimated_time).isdigit() else 45,
        created_by=current_user.id,
        is_active=True
    )
    db.session.add(template)
    db.session.flush()

    for order, tid in enumerate(task_ids):
        try:
            tt = TemplateTask(template_id=template.template_id, task_id=int(tid), order=order)
            db.session.add(tt)
        except Exception as e:
            logging.error(f"Error attaching task {tid} to template: {e}")

    db.session.commit()

    return jsonify({
        'status': 'success',
        'template_id': template.template_id,
        'message': 'Шаблон успешно создан'
    }), 201



@main_bp.route('/teacher/templates/new', methods=['GET', 'POST'], endpoint='create_template_view')
@login_required
def create_template_view():
    """Маршрут открытия конструктора для создания нового шаблона заданий."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        flash("Раздел доступен только для преподавателей", "warning")
        return redirect(url_for('main.dashboard'))

    return redirect(url_for('templates.template_new'))


@main_bp.route('/teacher/templates/<int:template_id>/edit', methods=['GET', 'POST'], endpoint='edit_template_view')
@login_required
def edit_template_view(template_id):
    """Маршрут открытия конструктора для редактирования существующего шаблона."""
    active_role = get_active_role()
    if active_role not in ['tutor', 'teacher', 'admin', 'creator']:
        flash("Раздел доступен только для преподавателей", "warning")
        return redirect(url_for('main.dashboard'))

    template = TaskTemplate.query.get_or_404(template_id)
    if active_role not in ['admin', 'creator'] and template.created_by != current_user.id:
        flash("Чужой шаблон нельзя редактировать", "warning")
        return redirect(url_for('templates.templates_list'))

    return redirect(url_for('templates.template_edit', template_id=template_id))





@main_bp.route('/sandbox/<path:page_name>', endpoint='render_sandbox_layout_page')
@login_required
def render_sandbox_layout_page(page_name):
    """Redirect retired sandbox URLs to their supported V2 destinations."""
    clean_name = page_name.rstrip('/')
    if clean_name.endswith('.html'):
        clean_name = clean_name[:-5]

    if clean_name == 'task_generator':
        return redirect(url_for('task_generator.task_generator'))

    canonical_pages = {
        'theory': 'theory.theory_index',
        'trainer': 'main.dashboard',
        'schedule': 'schedule.schedule',
        'student_schedule': 'schedule.schedule',
        'profile': 'main.workspace_profile',
        'analytics': 'main.analytics_view',
        'library': 'library.materials_library',
        'assignments': 'assignments.submissions_list',
        'create_assignment': 'assignments.assignment_create',
        'mentor_task_check': 'lessons.review_queue',
        'workspace': 'assignments.submissions_list',
        'task_detail': 'assignments.submissions_list',
        'assignment_detail': 'assignments.assignments_list',
        'assignment_details': 'assignments.assignments_list',
        'tasks': 'assignments.submissions_list',
    }
    if clean_name in canonical_pages:
        return redirect(url_for(canonical_pages[clean_name]))
    if clean_name.startswith('task_detail/'):
        target_id = clean_name.rsplit('/', 1)[-1]
        if target_id.isdigit():
            from core.db_models import Submission
            sub = db.session.get(Submission, int(target_id))
            if sub:
                return redirect(url_for('assignments.submission_view', submission_id=sub.submission_id))
            else:
                sub_by_assign = Submission.query.filter_by(assignment_id=int(target_id), student_id=getattr(current_user, 'id', None)).first()
                if sub_by_assign:
                    return redirect(url_for('assignments.submission_view', submission_id=sub_by_assign.submission_id))
            return redirect(url_for('assignments.submissions_list'))

    if clean_name.startswith('lesson_room/'):
        lesson_id = clean_name.rsplit('/', 1)[-1]
        if lesson_id.isdigit():
            return redirect(url_for('lessons.lesson_interactive_room', lesson_id=int(lesson_id)))
    if clean_name.startswith('teacher_room/'):
        return redirect(url_for('schedule.schedule'))
    abort(404)



# =========================================================================
# БИБЛИОТЕКА МАТЕРИАЛОВ V2 (Единый учебный хаб)
# =========================================================================
import uuid
from werkzeug.utils import secure_filename
from core.db_models import LibraryMaterial

def format_bytes(size_in_bytes):
    if size_in_bytes < 1024:
        return f"{size_in_bytes} Б"
    elif size_in_bytes < 1024 * 1024:
        return f"{size_in_bytes / 1024:.1f} КБ"
    elif size_in_bytes < 1024 * 1024 * 1024:
        return f"{size_in_bytes / (1024 * 1024):.1f} МБ"
    else:
        return f"{size_in_bytes / (1024 * 1024 * 1024):.1f} ГБ"


@main_bp.route('/library', methods=['GET'], endpoint='library_hub_view')
@main_bp.route('/teacher/library', methods=['GET'], endpoint='teacher_library_hub_view')
@login_required
def library_hub_view():
    """Единый учебный хаб материалов V2."""
    active_role = get_active_role()
    if active_role == 'student':
        return redirect(url_for('main.dashboard'))

    # Theory used to be a separate LibraryMaterial upload form here.  Those
    # records never reached the student theory catalogue (TheoryBlock), so the
    # same feature existed twice with incompatible data.  Keep old links safe,
    # but send them to the only canonical teacher workspace.
    if request.args.get('tab') == 'theory':
        course_id = request.args.get('course_id', type=int)
        return redirect(url_for('theory.manage_list', course_id=course_id))

    if active_role in ['admin', 'creator']:
        materials = LibraryMaterial.query.filter(LibraryMaterial.category != 'theory').order_by(LibraryMaterial.created_at.desc()).all()
        theory_materials = LibraryMaterial.query.filter_by(category='theory').order_by(LibraryMaterial.created_at.desc()).all()
        templates = TaskTemplate.query.order_by(TaskTemplate.created_at.desc()).all()
    else:
        materials = LibraryMaterial.query.filter_by(teacher_id=current_user.id).filter(LibraryMaterial.category != 'theory').order_by(LibraryMaterial.created_at.desc()).all()
        theory_materials = LibraryMaterial.query.filter_by(teacher_id=current_user.id, category='theory').order_by(LibraryMaterial.created_at.desc()).all()
        templates = TaskTemplate.query.filter_by(created_by=current_user.id).order_by(TaskTemplate.created_at.desc()).all()

    all_tags = set()
    for m in list(materials) + list(theory_materials):
        for tag in (m.tags or '').split(','):
            tag_clean = tag.strip().lstrip('#')
            if tag_clean:
                all_tags.add('#' + tag_clean)
    all_tags = sorted(list(all_tags))

    return render_template(
        'main/library.html',
        materials=materials,
        theory_materials=theory_materials,
        templates=templates,
        all_tags=all_tags
    )


@main_bp.route('/api/teacher/materials/upload', methods=['POST'], endpoint='upload_material_api')
@login_required
def upload_material_api():
    """API асинхронной загрузки файла в Библиотеку материалов V2."""
    active_role = get_active_role()
    if active_role not in ['teacher', 'tutor', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Доступ разрешен только преподавателям'}), 403

    file = request.files.get('file')
    has_file = bool(file and file.filename)
    category = request.form.get('category', 'materials').strip()
    if category not in ['materials', 'lesson_templates', 'theory']:
        category = 'materials'

    title = request.form.get('title', '').strip()
    if not has_file and category != 'theory':
        return jsonify({'status': 'error', 'message': 'Файл не выбран'}), 400

    if not has_file and not title:
        return jsonify({'status': 'error', 'message': 'Укажите тему теории'}), 400

    title = request.form.get('title', '').strip()
    description = request.form.get('description', '').strip()
    category = request.form.get('category', 'materials').strip()
    if category not in ['materials', 'lesson_templates', 'theory']:
        category = 'materials'

    raw_tags = request.form.get('tags', '').strip()
    clean_tags_list = [t.strip().lstrip('#') for t in raw_tags.replace(';', ',').split(',') if t.strip()]
    cleaned_tags_str = ', '.join(clean_tags_list)

    is_visible_raw = request.form.get('is_visible_to_students')
    is_visible = str(is_visible_raw).lower() in ['true', '1', 'on', 'yes']

    upload_folder = os.path.join(current_app.root_path, 'static', 'uploads', 'library')
    os.makedirs(upload_folder, exist_ok=True)

    unique_filename = ""
    original_filename = ""
    ext = ""
    file_size = 0
    formatted_sz = "0 Б"

    if has_file:
        original_filename = file.filename
        ext = os.path.splitext(original_filename)[1].lstrip('.').lower()
        unique_filename = f"{uuid.uuid4().hex}_{secure_filename(original_filename)}"
        dest_path = os.path.join(upload_folder, unique_filename)

        file.save(dest_path)
        file_size = os.path.getsize(dest_path)
        formatted_sz = format_bytes(file_size)

    material = LibraryMaterial(
        title=title or original_filename or "Заметка теории",
        description=description,
        filename=unique_filename,
        original_filename=original_filename,
        file_path=f"uploads/library/{unique_filename}" if unique_filename else "",
        file_size=file_size,
        formatted_size=formatted_sz,
        file_extension=ext or "txt",
        category=category,
        tags=cleaned_tags_str,
        is_visible_to_students=is_visible,
        teacher_id=current_user.id,
        created_at=moscow_now()
    )
    db.session.add(material)
    db.session.flush()
    try:
        from app.realtime.events import emit_file_event
        emit_file_event(
            'file.uploaded',
            file_id=material.id,
            title=material.title,
            category=material.category,
            teacher_id=material.teacher_id,
            is_visible_to_students=bool(material.is_visible_to_students),
            actor_id=current_user.id,
            extra_payload={
                'original_filename': material.original_filename or '',
                'formatted_size': material.formatted_size or '',
                'file_extension': material.file_extension or '',
                'tags': material.tags or '',
            },
        )
    except Exception:
        pass
    db.session.commit()

    return jsonify({
        'status': 'success',
        'message': 'Материал успешно загружен',
        'material': material.to_dict()
    }), 201


@main_bp.route('/materials/download/<int:material_id>', methods=['GET'], endpoint='download_material_view')
@login_required
def download_material_view(material_id):
    """Скачивание файла из Библиотеки материалов V2."""
    material = LibraryMaterial.query.get_or_404(material_id)
    active_role = get_active_role()

    if active_role == 'student' and not material.is_visible_to_students:
        flash("Доступ к данному файлу ограничен преподавателем", "warning")
        return redirect(url_for('main.dashboard'))

    upload_folder = os.path.join(current_app.root_path, 'static', 'uploads', 'library')
    if not os.path.exists(os.path.join(upload_folder, material.filename)):
        upload_folder = os.path.join(os.path.dirname(current_app.root_path), 'uploads', 'library')

    return send_from_directory(
        upload_folder,
        material.filename,
        download_name=material.original_filename,
        as_attachment=True
    )


@main_bp.route('/api/teacher/materials/<int:material_id>', methods=['DELETE'], endpoint='delete_material_api')
@login_required
def delete_material_api(material_id):
    """API удаления материала из Библиотеки материалов V2."""
    active_role = get_active_role()
    if active_role not in ['teacher', 'tutor', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Доступ запрещен'}), 403

    material = LibraryMaterial.query.get_or_404(material_id)
    if active_role not in ['admin', 'creator'] and material.teacher_id != current_user.id:
        return jsonify({'status': 'error', 'message': 'Чужой материал нельзя удалить'}), 403

    upload_folder = os.path.join(current_app.root_path, 'static', 'uploads', 'library')
    file_full_path = os.path.join(upload_folder, material.filename)
    if os.path.exists(file_full_path):
        try:
            os.remove(file_full_path)
        except Exception as e:
            current_app.logger.warning(f"Could not delete physical file {file_full_path}: {e}")

    mat_meta = (material.id, material.title, material.category, material.teacher_id, bool(material.is_visible_to_students))
    db.session.delete(material)
    try:
        from app.realtime.events import emit_file_event
        emit_file_event(
            'file.deleted',
            file_id=mat_meta[0],
            title=mat_meta[1],
            category=mat_meta[2],
            teacher_id=mat_meta[3],
            is_visible_to_students=False,
            was_visible_to_students=mat_meta[4],
            actor_id=current_user.id,
        )
    except Exception:
        pass
    db.session.commit()

    return jsonify({
        'status': 'success',
        'message': 'Материал успешно удален'
    })


@main_bp.route('/api/teacher/materials/<int:material_id>/visibility', methods=['PATCH'], endpoint='toggle_material_visibility_api')
@login_required
def toggle_material_visibility_api(material_id):
    """API переключения видимости материала для учеников."""
    active_role = get_active_role()
    if active_role not in ['teacher', 'tutor', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Доступ запрещен'}), 403

    material = LibraryMaterial.query.get_or_404(material_id)
    if active_role not in ['admin', 'creator'] and material.teacher_id != current_user.id:
        return jsonify({'status': 'error', 'message': 'Чужой материал нельзя редактировать'}), 403

    was_visible = bool(material.is_visible_to_students)
    data = request.get_json(silent=True) or {}
    if 'is_visible_to_students' in data:
        material.is_visible_to_students = bool(data['is_visible_to_students'])
    else:
        material.is_visible_to_students = not material.is_visible_to_students

    try:
        from app.realtime.events import emit_file_event
        emit_file_event(
            'file.updated',
            file_id=material.id,
            title=material.title,
            category=material.category,
            teacher_id=material.teacher_id,
            is_visible_to_students=bool(material.is_visible_to_students),
            was_visible_to_students=was_visible,
            actor_id=current_user.id,
            extra_payload={
                'original_filename': material.original_filename or '',
                'formatted_size': material.formatted_size or '',
                'file_extension': material.file_extension or '',
                'tags': material.tags or '',
            },
        )
    except Exception:
        pass
    db.session.commit()

    return jsonify({
        'status': 'success',
        'is_visible_to_students': material.is_visible_to_students
    })


# =========================================================================
# АНАЛИТИКА ПРЕПОДАВАТЕЛЯ V2
# =========================================================================
from core.db_models import SchoolGroup, GroupStudent, LessonTaskAttempt


def _parse_analytics_student_ids(raw_values: list[str] | str | None) -> list[int]:
    if not raw_values:
        return []
    parts: list[str] = []
    if isinstance(raw_values, str):
        parts = [p.strip() for p in raw_values.split(',') if p.strip()]
    else:
        for item in raw_values:
            parts.extend(p.strip() for p in str(item).split(',') if p.strip())
    return list(dict.fromkeys(int(p) for p in parts if p.isdigit()))


def _analytics_can_access_student_pk(user, student_id: int) -> bool:
    from app.utils.relationship_scope import get_student_pk_ids_for_tutor, is_creator_or_admin
    if is_creator_or_admin(user):
        return db.session.get(Student, int(student_id)) is not None
    return int(student_id) in set(get_student_pk_ids_for_tutor(int(user.id), include_inactive=False))


@main_bp.route('/analytics', methods=['GET'], endpoint='analytics_view')
@main_bp.route('/teacher/analytics', methods=['GET'], endpoint='teacher_analytics_view')
@login_required
def analytics_view():
    """Аналитический центр 360° (v3.50.0)."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return redirect(url_for('main.dashboard'))

    from app.analytics.teacher_analytics_360 import build_analytics_360
    mode = (request.args.get('mode') or '').strip().lower()
    raw_group = (request.args.get('group_id') or '').strip()
    raw_students = _parse_analytics_student_ids(request.args.getlist('student_ids') or request.args.get('student_id'))

    group_id = int(raw_group) if raw_group.isdigit() else None
    if not mode:
        if raw_students:
            mode = 'custom'
        elif group_id is not None:
            mode = 'group'
        else:
            mode = 'all'

    try:
        initial_data = build_analytics_360(
            current_user,
            mode=mode,
            group_id=group_id,
            student_ids_param=raw_students,
            period=request.args.get('period') or '30d',
            date_from=request.args.get('date_from'),
            date_to=request.args.get('date_to'),
            work_type_filter=request.args.get('work_type') or 'all',
            course_key_filter=request.args.get('course_key') or 'all',
        )
    except PermissionError:
        abort(403)

    return render_template(
        'main/teacher_analytics.html',
        active_page='analytics',
        initial_analytics=initial_data,
        groups=initial_data['catalog']['groups'],
        selected_group_id=str(initial_data['selected_group_id']) if initial_data['selected_group_id'] else 'all',
        avg_score=initial_data['kpi']['avg_score'],
        hw_on_time_pct=initial_data['kpi']['hw_on_time_pct'],
        problem_topics_count=initial_data['kpi']['problem_topics_count'],
        attendance_pct=initial_data['kpi']['attendance_pct'],
        active_students_count=initial_data['kpi']['selected_students_count'],
        debtors=initial_data['debtors'],
        problem_topics=initial_data['problem_topics'],
    )


@main_bp.route('/api/teacher/analytics/360', methods=['GET'])
@login_required
def api_teacher_analytics_360():
    """JSON API Аналитического центра 360° с жёстким RBAC."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    from app.analytics.teacher_analytics_360 import build_analytics_360
    mode = (request.args.get('mode') or 'all').strip().lower()
    raw_group = (request.args.get('group_id') or '').strip()
    raw_students = _parse_analytics_student_ids(request.args.getlist('student_ids') or request.args.get('student_ids'))
    group_id = int(raw_group) if raw_group.isdigit() else None

    try:
        payload = build_analytics_360(
            current_user,
            mode=mode,
            group_id=group_id,
            student_ids_param=raw_students,
            period=request.args.get('period') or '30d',
            date_from=request.args.get('date_from'),
            date_to=request.args.get('date_to'),
            work_type_filter=request.args.get('work_type') or 'all',
            course_key_filter=request.args.get('course_key') or 'all',
        )
    except PermissionError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 403

    return jsonify({'success': True, 'data': payload}), 200


@main_bp.route('/api/teacher/analytics/matrix-detail', methods=['GET'])
@login_required
def api_teacher_analytics_matrix_detail():
    """Drill-Down API по конкретной строке матрицы (course_key, task_number) с жёстким RBAC."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    raw_task_num = (request.args.get('task_number') or '').strip()
    if not raw_task_num.isdigit():
        return jsonify({'success': False, 'error': 'Некорректный номер задания'}), 400

    from app.analytics.teacher_analytics_360 import build_matrix_detail
    mode = (request.args.get('mode') or 'all').strip().lower()
    raw_group = (request.args.get('group_id') or '').strip()
    raw_students = _parse_analytics_student_ids(request.args.getlist('student_ids') or request.args.get('student_ids'))
    group_id = int(raw_group) if raw_group.isdigit() else None

    try:
        detail = build_matrix_detail(
            current_user,
            mode=mode,
            group_id=group_id,
            student_ids_param=raw_students,
            period=request.args.get('period') or '30d',
            date_from=request.args.get('date_from'),
            date_to=request.args.get('date_to'),
            work_type_filter=request.args.get('work_type') or 'all',
            course_key=request.args.get('course_key') or 'all',
            task_number=int(raw_task_num),
        )
    except PermissionError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 403

    return jsonify({'success': True, 'data': detail}), 200


@main_bp.route('/api/teacher/analytics/manual-task/<int:task_id>/number', methods=['PATCH'])
@login_required
def api_teacher_analytics_update_manual_task_number(task_id: int):
    """Быстрая правка официального номера ЕГЭ/ОГЭ (или 0=«Авторское») строго для manual:% задач."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    from app.models import Tasks
    from app.utils.relationship_scope import is_creator_or_admin

    task = db.session.get(Tasks, int(task_id))
    if not task:
        return jsonify({'success': False, 'error': 'Задача не найдена'}), 404

    sid = str(getattr(task, 'site_task_id', None) or '')
    if not sid.startswith('manual:'):
        return jsonify({'success': False, 'error': 'Изменение номера разрешено только для ручных (manual) задач'}), 403

    admin = is_creator_or_admin(current_user)
    if not admin and getattr(task, 'created_by_id', None) != current_user.id:
        return jsonify({'success': False, 'error': 'Нет прав на изменение этой ручной задачи'}), 403

    payload = request.get_json(silent=True) or {}
    raw_num = payload.get('task_number')
    if raw_num is None or raw_num == '' or isinstance(raw_num, bool):
        return jsonify({'success': False, 'error': 'Укажите task_number (0..27)'}), 400
    try:
        new_num = int(raw_num)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Некорректный task_number'}), 400
    if new_num < 0 or new_num > 27:
        return jsonify({'success': False, 'error': 'Номер задания должен быть от 0 (Авторское) до 27'}), 400

    old_num = int(task.task_number or 0)
    task.task_number = new_num
    db.session.commit()
    return jsonify({
        'success': True,
        'task_id': int(task.task_id),
        'old_task_number': old_num,
        'task_number': new_num,
        'is_author': new_num == 0,
        'label': 'Авторское' if new_num == 0 else f'№{new_num}',
    }), 200


@main_bp.route('/api/teacher/analytics/parent-report', methods=['GET'])
@login_required
def api_teacher_analytics_parent_report():
    """Генератор семейного отчёта (строго без приватных заметок преподавателя)."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    from app.analytics.teacher_analytics_360 import build_parent_report, render_parent_report_csv
    student_ids = _parse_analytics_student_ids(request.args.getlist('student_ids') or request.args.get('student_ids'))
    if not student_ids:
        return jsonify({'success': False, 'error': 'Выберите хотя бы одного ученика'}), 400

    try:
        report = build_parent_report(
            current_user,
            student_ids=student_ids,
            period=request.args.get('period') or '30d',
            date_from=request.args.get('date_from'),
            date_to=request.args.get('date_to'),
            work_type_filter=request.args.get('work_type') or 'all',
        )
    except PermissionError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 403

    if (request.args.get('format') or '').strip().lower() == 'csv':
        from flask import Response
        csv_text = render_parent_report_csv(report)
        return Response(
            csv_text,
            mimetype='text/csv; charset=utf-8',
            headers={'Content-Disposition': 'attachment; filename="boostudy_parent_report.csv"'},
        )
    return jsonify({'success': True, 'report': report}), 200


@main_bp.route('/api/teacher/analytics/checkpoints', methods=['POST'])
@login_required
def api_teacher_analytics_checkpoint_create():
    """Создать контрольную точку из Аналитики 360° с привязкой к работам/номерам и журналу оценок."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    from core.db_models import DiagnosticCheckpointLink, GradebookEntry, StudentDiagnosticCheckpoint
    data = request.get_json(silent=True) or request.form or {}
    try:
        student_id = int(data.get('student_id') or 0)
    except (TypeError, ValueError):
        student_id = 0
    if not student_id or not _analytics_can_access_student_pk(current_user, student_id):
        return jsonify({'success': False, 'error': 'Нет доступа к ученику'}), 403

    title = str(data.get('title') or '').strip()[:200] or 'Контрольная точка'
    kind = str(data.get('kind') or 'checkpoint').strip().lower()
    if kind not in {'baseline', 'checkpoint'}:
        kind = 'checkpoint'

    def _opt_float(val):
        if val in (None, ''):
            return None
        try:
            return float(str(val).replace(',', '.'))
        except (TypeError, ValueError):
            return None

    def _opt_int(val):
        if val in (None, ''):
            return None
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    score_value = _opt_float(data.get('score_value'))
    max_score = _opt_float(data.get('max_score'))
    target_score = _opt_int(data.get('target_score'))
    predicted_score = _opt_int(data.get('predicted_score'))
    course_id = _opt_int(data.get('course_id'))
    grade_text = str(data.get('grade_text') or '').strip()[:50] or None
    teacher_comment = str(data.get('teacher_comment') or data.get('note') or '').strip()[:2000] or None
    sync_gradebook = bool(data.get('sync_gradebook', True))

    created_at_val = moscow_now()
    raw_date = str(data.get('date') or '').strip()
    if raw_date:
        try:
            d = datetime.fromisoformat(raw_date[:10])
            created_at_val = d.replace(hour=12, minute=0, second=0)
        except ValueError:
            pass

    cp = StudentDiagnosticCheckpoint(
        student_id=student_id,
        created_by_user_id=current_user.id,
        kind=kind,
        course_id=course_id,
        title=title,
        target_score=target_score,
        predicted_score=predicted_score,
        score_value=score_value,
        max_score=max_score,
        grade_text=grade_text,
        teacher_comment=teacher_comment,
        note=teacher_comment,
        created_at=created_at_val,
    )
    db.session.add(cp)
    db.session.flush()

    gb_entry_id = None
    if sync_gradebook and (score_value is not None or grade_text):
        gb = GradebookEntry(
            student_id=student_id,
            kind='manual',
            category='checkpoint',
            title=title,
            comment=teacher_comment,
            score=int(round(score_value)) if score_value is not None else None,
            max_score=int(round(max_score)) if max_score is not None else None,
            grade_text=grade_text,
            checkpoint_id=cp.checkpoint_id,
            created_by_user_id=current_user.id,
        )
        db.session.add(gb)
        db.session.flush()
        gb_entry_id = gb.entry_id

    assignment_ids = _parse_analytics_student_ids(data.get('assignment_ids') or [])
    task_numbers = _parse_analytics_student_ids(data.get('task_numbers') or [])

    for aid in assignment_ids[:20]:
        db.session.add(DiagnosticCheckpointLink(
            checkpoint_id=cp.checkpoint_id,
            assignment_id=aid,
            gradebook_entry_id=gb_entry_id,
        ))
    for tnum in task_numbers[:30]:
        if 1 <= tnum <= 100:
            db.session.add(DiagnosticCheckpointLink(
                checkpoint_id=cp.checkpoint_id,
                task_number=tnum,
                gradebook_entry_id=gb_entry_id,
            ))
    if not assignment_ids and not task_numbers and gb_entry_id is not None:
        db.session.add(DiagnosticCheckpointLink(
            checkpoint_id=cp.checkpoint_id,
            gradebook_entry_id=gb_entry_id,
        ))

    from app.search.boolinks_service import sync_entity_links
    sync_entity_links(
        source_type='checkpoint',
        source_id=str(cp.checkpoint_id),
        source_title=cp.title or f'Контрольная точка #{cp.checkpoint_id}',
        source_url=f'/teacher/analytics?mode=custom&student_ids={cp.student_id}&tab=dossier',
        text=cp.teacher_comment or cp.note or '',
        actor_user=current_user,
        visibility='family_shared',
        commit=False,
    )

    db.session.commit()
    return jsonify({
        'success': True,
        'checkpoint_id': cp.checkpoint_id,
        'gradebook_entry_id': gb_entry_id,
    }), 201


@main_bp.route('/api/teacher/analytics/checkpoints/<int:checkpoint_id>', methods=['PATCH', 'DELETE'])
@login_required
def api_teacher_analytics_checkpoint_item(checkpoint_id: int):
    """Редактировать или удалить свою контрольную точку из Аналитики 360°."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    from core.db_models import GradebookEntry, StudentDiagnosticCheckpoint
    from app.utils.relationship_scope import is_creator_or_admin
    cp = db.session.get(StudentDiagnosticCheckpoint, checkpoint_id)
    if not cp:
        return jsonify({'success': False, 'error': 'Контрольная точка не найдена'}), 404
    if not is_creator_or_admin(current_user):
        if cp.created_by_user_id != current_user.id or not _analytics_can_access_student_pk(current_user, cp.student_id):
            return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    if request.method == 'DELETE':
        from app.search.boolinks_service import delete_entity_links
        delete_entity_links('checkpoint', str(cp.checkpoint_id), commit=False)
        GradebookEntry.query.filter_by(checkpoint_id=cp.checkpoint_id).delete(synchronize_session=False)
        db.session.delete(cp)
        db.session.commit()
        return jsonify({'success': True, 'deleted_id': checkpoint_id}), 200

    data = request.get_json(silent=True) or {}
    if 'title' in data and str(data.get('title') or '').strip():
        cp.title = str(data['title']).strip()[:200]
    if 'grade_text' in data:
        cp.grade_text = str(data.get('grade_text') or '').strip()[:50] or None
    if 'teacher_comment' in data:
        val = str(data.get('teacher_comment') or '').strip()[:2000] or None
        cp.teacher_comment = val
        cp.note = val
    for f_num in ('score_value', 'max_score'):
        if f_num in data:
            raw = data.get(f_num)
            setattr(cp, f_num, float(str(raw).replace(',', '.')) if raw not in (None, '') else None)
    for f_int in ('target_score', 'predicted_score'):
        if f_int in data:
            raw = data.get(f_int)
            setattr(cp, f_int, int(raw) if raw not in (None, '') else None)

    gb = GradebookEntry.query.filter_by(checkpoint_id=cp.checkpoint_id).first()
    if gb:
        gb.title = cp.title or gb.title
        gb.comment = cp.teacher_comment
        gb.grade_text = cp.grade_text
        gb.score = int(round(cp.score_value)) if cp.score_value is not None else None
        gb.max_score = int(round(cp.max_score)) if cp.max_score is not None else None

    from app.search.boolinks_service import sync_entity_links
    sync_entity_links(
        source_type='checkpoint',
        source_id=str(cp.checkpoint_id),
        source_title=cp.title or f'Контрольная точка #{cp.checkpoint_id}',
        source_url=f'/teacher/analytics?mode=custom&student_ids={cp.student_id}&tab=dossier',
        text=cp.teacher_comment or cp.note or '',
        actor_user=current_user,
        visibility='family_shared',
        commit=False,
    )

    db.session.commit()
    return jsonify({'success': True, 'checkpoint_id': cp.checkpoint_id}), 200


@main_bp.route('/api/teacher/analytics/notes/private', methods=['POST'])
@login_required
def api_teacher_analytics_private_note():
    """Создать новую отдельную приватную заметку преподавателя по ученику (НИКОГДА не уходит родителям)."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    from core.db_models import TeacherStudentNoteItem
    data = request.get_json(silent=True) or {}
    try:
        student_id = int(data.get('student_id') or 0)
    except (TypeError, ValueError):
        student_id = 0
    if not student_id or not _analytics_can_access_student_pk(current_user, student_id):
        return jsonify({'success': False, 'error': 'Нет доступа к ученику'}), 403

    text = str(data.get('body') or data.get('notes') or '').strip()[:5000]
    if not text:
        return jsonify({'success': False, 'error': 'Введите текст заметки'}), 400

    row = TeacherStudentNoteItem(teacher_id=current_user.id, student_id=student_id, body=text)
    db.session.add(row)
    db.session.flush()
    from app.search.boolinks_service import sync_entity_links
    st_obj = db.session.get(Student, student_id)
    st_name = (st_obj.name if st_obj else '') or f'#{student_id}'
    sync_entity_links(
        source_type='note_item',
        source_id=f'item-{row.id}',
        source_title=f'Заметка · {st_name}',
        source_url=f'/teacher/analytics?mode=custom&student_ids={student_id}&tab=dossier',
        text=row.body,
        actor_user=current_user,
        visibility='private_teacher',
        commit=False,
    )
    db.session.commit()
    return jsonify({'success': True, 'id': f'item-{row.id}', 'raw_id': row.id, 'student_id': student_id, 'body': row.body}), 201


@main_bp.route('/api/teacher/analytics/notes/private/<note_key>', methods=['PATCH', 'DELETE'])
@login_required
def api_teacher_analytics_private_note_item(note_key: str):
    """Редактировать или удалить приватную заметку преподавателя (поддержка item-N, pair-N, legacy-N)."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    from core.db_models import TeacherStudentNote, TeacherStudentNoteItem, utc_now
    from app.utils.relationship_scope import is_creator_or_admin
    admin = is_creator_or_admin(current_user)
    key = (note_key or '').strip()

    if key.startswith('pair-') and key[5:].isdigit():
        row = db.session.get(TeacherStudentNote, int(key[5:]))
        if not row:
            return jsonify({'success': False, 'error': 'Заметка не найдена'}), 404
        if not admin and (row.teacher_id != current_user.id or not _analytics_can_access_student_pk(current_user, int(row.student_id))):
            return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
        if request.method == 'DELETE':
            from app.search.boolinks_service import delete_entity_links
            delete_entity_links('note_item', key, commit=False)
            row.notes = ''
            db.session.commit()
            return jsonify({'success': True, 'deleted': True, 'id': key}), 200
        text = str((request.get_json(silent=True) or {}).get('body') or '').strip()[:5000]
        if not text:
            return jsonify({'success': False, 'error': 'Введите текст заметки'}), 400
        row.notes = text
        from app.search.boolinks_service import sync_entity_links
        st_obj = db.session.get(Student, row.student_id)
        sync_entity_links(
            source_type='note_item',
            source_id=key,
            source_title=f'Заметка · {st_obj.name if st_obj else row.student_id}',
            source_url=f'/teacher/analytics?mode=custom&student_ids={row.student_id}&tab=dossier',
            text=row.notes,
            actor_user=current_user,
            visibility='private_teacher',
            commit=False,
        )
        db.session.commit()
        return jsonify({'success': True, 'id': key, 'body': row.notes}), 200

    if key.startswith('legacy-') and key[7:].isdigit():
        st = db.session.get(Student, int(key[7:]))
        if not st:
            return jsonify({'success': False, 'error': 'Заметка не найдена'}), 404
        if not admin and not _analytics_can_access_student_pk(current_user, int(st.student_id)):
            return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
        if request.method == 'DELETE':
            st.notes = None
            db.session.commit()
            return jsonify({'success': True, 'deleted': True, 'id': key}), 200
        text = str((request.get_json(silent=True) or {}).get('body') or '').strip()[:5000]
        if not text:
            return jsonify({'success': False, 'error': 'Введите текст заметки'}), 400
        st.notes = text
        db.session.commit()
        return jsonify({'success': True, 'id': key, 'body': st.notes}), 200

    raw_id_str = key[5:] if key.startswith('item-') else key
    if not raw_id_str.isdigit():
        return jsonify({'success': False, 'error': 'Некорректный идентификатор заметки'}), 400
    item = db.session.get(TeacherStudentNoteItem, int(raw_id_str))
    if not item or item.deleted_at is not None:
        return jsonify({'success': False, 'error': 'Заметка не найдена'}), 404
    if not admin and (item.teacher_id != current_user.id or not _analytics_can_access_student_pk(current_user, int(item.student_id))):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    if request.method == 'DELETE':
        from app.search.boolinks_service import delete_entity_links
        delete_entity_links('note_item', f'item-{item.id}', commit=False)
        item.deleted_at = utc_now()
        db.session.commit()
        return jsonify({'success': True, 'deleted': True, 'id': f'item-{item.id}'}), 200

    text = str((request.get_json(silent=True) or {}).get('body') or '').strip()[:5000]
    if not text:
        return jsonify({'success': False, 'error': 'Введите текст заметки'}), 400
    item.body = text
    item.updated_at = utc_now()
    from app.search.boolinks_service import sync_entity_links
    st_obj = db.session.get(Student, item.student_id)
    sync_entity_links(
        source_type='note_item',
        source_id=f'item-{item.id}',
        source_title=f'Заметка · {st_obj.name if st_obj else item.student_id}',
        source_url=f'/teacher/analytics?mode=custom&student_ids={item.student_id}&tab=dossier',
        text=item.body,
        actor_user=current_user,
        visibility='private_teacher',
        commit=False,
    )
    db.session.commit()
    return jsonify({'success': True, 'id': f'item-{item.id}', 'body': item.body}), 200


@main_bp.route('/api/teacher/analytics/notes/family/<int:comment_id>', methods=['PATCH', 'DELETE'])
@login_required
def api_teacher_analytics_family_note_item(comment_id: int):
    """Редактировать или отозвать публичный комментарий семье (RBAC: только автор или admin)."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    from app.family_comments import FamilyLearningComment
    from core.db_models import utc_now
    from app.utils.relationship_scope import is_creator_or_admin

    comment = db.session.get(FamilyLearningComment, int(comment_id))
    if not comment or comment.revoked_at is not None:
        return jsonify({'success': False, 'error': 'Комментарий не найден'}), 404
    if not is_creator_or_admin(current_user):
        if comment.author_id != current_user.id or not _analytics_can_access_student_pk(current_user, int(comment.student_id)):
            return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    if request.method == 'DELETE':
        from app.search.boolinks_service import delete_entity_links
        delete_entity_links('family_comment', str(comment.id), commit=False)
        comment.revoked_at = utc_now()
        db.session.commit()
        return jsonify({'success': True, 'revoked': True, 'id': comment.id}), 200

    text = str((request.get_json(silent=True) or {}).get('body') or '').strip()[:2000]
    if not text:
        return jsonify({'success': False, 'error': 'Введите текст комментария'}), 400
    comment.body = text
    from app.search.boolinks_service import sync_entity_links
    st_obj = db.session.get(Student, comment.student_id)
    sync_entity_links(
        source_type='family_comment',
        source_id=str(comment.id),
        source_title=f'Комментарий семье · {st_obj.name if st_obj else comment.student_id}',
        source_url=f'/teacher/analytics?mode=custom&student_ids={comment.student_id}&tab=dossier',
        text=comment.body,
        actor_user=current_user,
        visibility='family_shared',
        commit=False,
    )
    db.session.commit()
    return jsonify({'success': True, 'id': comment.id, 'body': comment.body}), 200


@main_bp.route('/api/teacher/analytics/notes/family', methods=['POST'])
@login_required
def api_teacher_analytics_family_comment():
    """Добавить публичный комментарий для семьи (FamilyLearningComment)."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    import uuid
    from app.family_comments import FamilyLearningComment
    data = request.get_json(silent=True) or {}
    try:
        student_id = int(data.get('student_id') or 0)
    except (TypeError, ValueError):
        student_id = 0
    if not student_id or not _analytics_can_access_student_pk(current_user, student_id):
        return jsonify({'success': False, 'error': 'Нет доступа к ученику'}), 403

    body = str(data.get('body') or '').strip()[:2000]
    if not body:
        return jsonify({'success': False, 'error': 'Введите текст комментария'}), 400

    req_key = str(data.get('request_key') or f'analytics-{current_user.id}-{uuid.uuid4().hex[:16]}')[:80]
    comment = FamilyLearningComment(
        student_id=student_id,
        author_id=current_user.id,
        request_key=req_key,
        body=body,
    )
    db.session.add(comment)
    db.session.flush()
    from app.search.boolinks_service import sync_entity_links
    st_obj = db.session.get(Student, student_id)
    sync_entity_links(
        source_type='family_comment',
        source_id=str(comment.id),
        source_title=f'Комментарий семье · {st_obj.name if st_obj else student_id}',
        source_url=f'/teacher/analytics?mode=custom&student_ids={student_id}&tab=dossier',
        text=comment.body,
        actor_user=current_user,
        visibility='family_shared',
        commit=False,
    )
    db.session.commit()
    return jsonify({'success': True, 'id': comment.id, 'student_id': student_id, 'body': comment.body}), 201


@main_bp.route('/api/teacher/analytics/lessons/<int:lesson_id>/outcome', methods=['POST'])
@login_required
def api_teacher_analytics_lesson_outcome_save(lesson_id: int):
    """Единое расширенное сохранение итога урока из Drawer'а Аналитики 360° (синхронно с lesson_studio_finish)."""
    active_role = get_active_role()
    if active_role in ('student', 'parent'):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    from app.lessons.outcome_service import save_unified_lesson_outcome
    from app.utils.relationship_scope import is_creator_or_admin

    lesson = db.session.get(Lesson, int(lesson_id))
    if not lesson:
        return jsonify({'success': False, 'error': 'Урок не найден'}), 404
    if not is_creator_or_admin(current_user):
        if lesson.teacher_id != current_user.id or (
            lesson.student_id is not None and not _analytics_can_access_student_pk(current_user, int(lesson.student_id))
        ):
            return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    data = request.get_json(silent=True) or {}
    outcome, _st_outcome, _pub_text = save_unified_lesson_outcome(
        lesson,
        data,
        actor_user_id=current_user.id,
        save_content_snapshot=False,
        deduplicate_notes=True,
    )
    db.session.commit()
    return jsonify({
        'success': True,
        'lesson_id': lesson.lesson_id,
        'outcome_id': outcome.outcome_id,
    }), 200


@main_bp.route('/api/teacher/todos', methods=['GET', 'POST'])
@login_required
def api_teacher_todos_collection():
    """CRUD API персональных задач преподавателя (TeacherTodos в БД, v3.46.0)."""
    from core.db_models import TeacherTodo
    if current_user.is_student() or current_user.is_parent():
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    if request.method == 'GET':
        rows = (
            TeacherTodo.query.filter_by(teacher_id=current_user.id)
            .order_by(TeacherTodo.is_done.asc(), TeacherTodo.id.desc())
            .all()
        )
        return jsonify({
            'success': True,
            'todos': [
                {
                    'id': r.id,
                    'title': r.title,
                    'text': r.title,
                    'is_done': bool(r.is_done),
                    'done': bool(r.is_done),
                    'due_at': r.due_at.isoformat() if r.due_at else None,
                }
                for r in rows
            ],
        }), 200

    data = request.get_json(silent=True) or request.form or {}
    title = str(data.get('title') or data.get('text') or '').strip()[:300]
    if not title:
        return jsonify({'success': False, 'error': 'Укажите текст задачи'}), 400
    due_at = None
    if data.get('due_at'):
        try:
            due_at = datetime.fromisoformat(str(data.get('due_at')).replace('Z', '+00:00'))
        except Exception:
            due_at = None
    todo = TeacherTodo(teacher_id=current_user.id, title=title, is_done=bool(data.get('is_done', False)), due_at=due_at)
    db.session.add(todo)
    db.session.commit()
    return jsonify({
        'success': True,
        'todo': {
            'id': todo.id,
            'title': todo.title,
            'text': todo.title,
            'is_done': bool(todo.is_done),
            'done': bool(todo.is_done),
            'due_at': todo.due_at.isoformat() if todo.due_at else None,
        },
    }), 201


@main_bp.route('/api/teacher/todos/<int:todo_id>', methods=['PATCH', 'POST', 'DELETE'])
@login_required
def api_teacher_todo_item(todo_id: int):
    """Обновление или удаление персональной задачи преподавателя (строгий скоуп по teacher_id)."""
    from core.db_models import TeacherTodo
    if current_user.is_student() or current_user.is_parent():
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
    todo = TeacherTodo.query.get_or_404(todo_id)
    if todo.teacher_id != current_user.id:
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    if request.method == 'DELETE':
        db.session.delete(todo)
        db.session.commit()
        return jsonify({'success': True, 'deleted_id': todo_id}), 200

    data = request.get_json(silent=True) or request.form or {}
    if 'title' in data or 'text' in data:
        new_title = str(data.get('title') if 'title' in data else data.get('text') or '').strip()[:300]
        if new_title:
            todo.title = new_title
    if 'is_done' in data or 'done' in data:
        todo.is_done = bool(data.get('is_done') if 'is_done' in data else data.get('done'))
    db.session.commit()
    return jsonify({
        'success': True,
        'todo': {
            'id': todo.id,
            'title': todo.title,
            'text': todo.title,
            'is_done': bool(todo.is_done),
            'done': bool(todo.is_done),
        },
    }), 200


@main_bp.route('/api/teacher/students/<int:student_id>/remind', methods=['POST'], endpoint='remind_student_hw_api')
@login_required
def remind_student_hw_api(student_id):
    """API отправки асинхронного напоминания ученику о просроченном ДЗ."""
    active_role = get_active_role()
    if active_role not in ['teacher', 'tutor', 'admin', 'creator']:
        return jsonify({'status': 'error', 'message': 'Доступ разрешен только преподавателям'}), 403

    student = Student.query.get(student_id)
    if not student:
        student = Student.query.filter_by(user_id=student_id).first()

    student_name = student.name if student and hasattr(student, 'name') and student.name else "ученику"

    try:
        if student and hasattr(student, 'user_id'):
            enqueue_assignment_notification(
                user_id=student.user_id,
                title="⚠️ Напоминание о сдаче ДЗ",
                body=f"Преподаватель {getattr(current_user, 'full_name', None) or current_user.username} напоминает о необходимости сдать просроченные домашние задания."
            )
    except Exception as e:
        logging.warning(f"Notification error: {e}")

    return jsonify({
        'status': 'success',
        'message': f'Напоминание о ДЗ успешно отправлено ({student_name})'
    }), 200


# =========================================================================
# V2 MENTOR / TEACHER PROFILE CONTROLLER & API
# =========================================================================
from core.db_models import TeacherProfile, TeacherProgram, TeacherResult, TeacherWebinar, TeacherReview, CallRequest

def calculate_teacher_stats(teacher_id):
    """Рассчитывает динамические метрики преподавателя на основе таблицы TeacherResult и TeacherReview."""
    try:
        results = TeacherResult.query.filter_by(teacher_id=teacher_id).all()
    except Exception as e:
        logger.error(f"Error querying TeacherResult: {e}")
        results = []

    try:
        reviews = TeacherReview.query.filter_by(teacher_id=teacher_id).all()
    except Exception as e:
        logger.error(f"Error querying TeacherReview: {e}")
        reviews = []

    if results:
        scores = [r.score for r in results if r.score is not None]
        if scores:
            avg_score = round(sum(scores) / len(scores), 1)
            hundred_scorers = sum(1 for s in scores if s == 100)
            budget_percent = round((sum(1 for s in scores if s >= 80) / len(scores)) * 100)
        else:
            avg_score = "—"
            hundred_scorers = 0
            budget_percent = "—"
    else:
        avg_score = "—"
        hundred_scorers = 0
        budget_percent = "—"

    reviews_count = len(reviews)
    if reviews_count > 0:
        rating_avg = round(sum(r.rating for r in reviews) / reviews_count, 1)
    else:
        rating_avg = "—"

    return {
        'avg_score': avg_score,
        'budget_percent': budget_percent,
        'hundred_scorers_count': hundred_scorers,
        'total_results': len(results),
        'reviews_count': reviews_count,
        'rating': rating_avg
    }


def get_or_create_teacher_profile(teacher_user):
    """Получает профиль преподавателя или создаёт чистый профиль без мок-данных."""
    try:
        prof = TeacherProfile.query.filter_by(user_id=teacher_user.id).first()
    except Exception as e:
        logger.error(f"Error querying TeacherProfile: {e}")
        prof = None

    if not prof:
        try:
            prof = TeacherProfile(
                user_id=teacher_user.id,
                bio="",
                university="",
                experience_years=1,
                specialization="Преподаватель",
                tags=json.dumps([], ensure_ascii=False),
                methodology_highlights=json.dumps([], ensure_ascii=False)
            )
            db.session.add(prof)
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error creating TeacherProfile: {e}")

    return prof


@main_bp.route('/sandbox/mentor_profile', methods=['GET'])
@main_bp.route('/teacher/profile', methods=['GET'])
def sandbox_mentor_profile_redirect():
    """Редирект со старых роутов на единую систему профилей /profile."""
    if current_user and current_user.is_authenticated:
        return redirect(url_for('main.workspace_profile'))
    return redirect(url_for('auth.login'))


@main_bp.route('/mentor/<username>', methods=['GET'])
def mentor_username_redirect(username):
    """Редирект со старого роута /mentor/<username> на /u/<username>."""
    target_user = User.query.filter((User.username == username) | (User.email == username)).first_or_404()
    return redirect(url_for('main.universal_profile_view', user_id=target_user.id))


@main_bp.route('/teacher/<int:teacher_id>', methods=['GET'])
def teacher_id_redirect(teacher_id):
    """Редирект со старого роута /teacher/<id> на /profile/<id>."""
    return redirect(url_for('main.universal_profile_view', user_id=teacher_id))


@main_bp.route('/profile', methods=['GET'])
@main_bp.route('/profile/<int:user_id>', methods=['GET'])
@main_bp.route('/u/<username>', methods=['GET'])
def legacy_profile_redirect(user_id=None, username=None):
    """Legacy profile URLs only redirect; they never render a profile surface."""
    if user_id is not None:
        return redirect(url_for('main.universal_profile_view', user_id=user_id))
    if username is not None:
        target_user = User.query.filter((User.username == username) | (User.email == username)).first_or_404()
        return redirect(url_for('main.universal_profile_view', user_id=target_user.id))
    return redirect(url_for('main.workspace_profile' if current_user.is_authenticated else 'auth.login'))


@main_bp.route('/profile/creator', methods=['GET'])
@login_required
def creator_public_profile_view():
    """Public Snow-Cosmic Creator Edition profile accessible to all authenticated roles."""
    creator_user = User.query.filter(func.lower(User.role) == 'creator').order_by(User.id.asc()).first()
    if creator_user is None:
        abort(404)
    return universal_profile_view(user_id=creator_user.id)


@main_bp.route('/profile/<username>', methods=['GET'])
@login_required
def public_profile_by_username(username):
    """Safe username profile view for authenticated users (renders HTTP 200 directly)."""
    slug = str(username or '').strip().lstrip('@')
    if not slug:
        abort(404)
    if slug.lower() == 'creator':
        return creator_public_profile_view()
    target_user = User.query.filter(func.lower(User.username) == slug.lower()).first_or_404()
    return universal_profile_view(user_id=target_user.id)


@main_bp.route('/workspace/profile/<int:user_id>', methods=['GET'])
@login_required
def workspace_profile_by_id(user_id):
    """Safe ID-based profile view for authenticated users."""
    return universal_profile_view(user_id=user_id)


@main_bp.post('/teacher/students/<int:user_id>/adaptive-learning')
@login_required
def adaptive_learning_action(user_id: int):
    """Teacher-facing entry to the same synthetic Tutor Core decision services."""
    from app.ai_lab.tutor_core import (
        TutorCoreError,
        _require_synthetic_profile_access,
        assign_tutor_diagnostic,
        create_tutor_proposal,
        review_tutor_proposal,
        rollback_tutor_copy_decision,
    )

    target = User.query.get_or_404(user_id)
    profile_id = f'platform-student:{int(target.id)}'
    viewer_role = str(get_active_role() or '').casefold()
    if viewer_role not in {'teacher', 'tutor'}:
        abort(403)
    try:
        _require_synthetic_profile_access(int(current_user.id), profile_id)
        action = str(request.form.get('action') or '').strip().casefold()
        if action == 'preview':
            create_tutor_proposal(int(current_user.id), profile_id, include_model=False)
            flash('Предварительный просмотр Tutor Core сохранён. План не менялся.', 'success')
        elif action == 'review':
            proposal_id = int(request.form.get('proposal_id') or 0)
            decision = str(request.form.get('decision') or '').strip().casefold()
            exercise_roles = {}
            for field, value in request.form.items():
                if field.startswith('exercise_role_'):
                    task_id = field.removeprefix('exercise_role_')
                    if not task_id.isdigit():
                        raise TutorCoreError('exercise_sequence_invalid', 'В роли упражнения передан некорректный ID.', 400)
                    exercise_roles[int(task_id)] = str(value or '').strip().lower()
            stage_minutes = {}
            for field, value in request.form.items():
                if field.startswith('stage_minutes_'):
                    stage_id = field.removeprefix('stage_minutes_')
                    if not stage_id or any(char not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-' for char in stage_id):
                        raise TutorCoreError('adaptation_time_plan_invalid', 'В ID этапа передано недопустимое значение.', 400)
                    try:
                        stage_minutes[stage_id] = int(str(value).strip())
                    except (TypeError, ValueError) as exc:
                        raise TutorCoreError('adaptation_time_plan_invalid', 'Длительность этапа должна быть целым числом минут.', 400) from exc
            record = review_tutor_proposal(
                int(current_user.id), proposal_id, decision,
                teacher_focus_text=request.form.get('teacher_focus'),
                exercise_roles=exercise_roles or None,
                stage_minutes=stage_minutes or None,
                stage_purpose=request.form.get('stage_purpose'),
            )
            flash('Решение преподавателя сохранено; индивидуальная копия обновлена.' if decision == 'accepted'
                  and (record.result_json or {}).get('course_copy_mutated')
                  else 'Решение преподавателя сохранено; программа не менялась.' if decision == 'accepted'
                  else 'Предложение отклонено; программа не менялась.', 'success')
        elif action == 'assign_diagnostic':
            assign_tutor_diagnostic(int(current_user.id), int(request.form.get('proposal_id') or 0))
            flash('Диагностика назначена через штатные домашние работы; программа курса не менялась.', 'success')
        elif action == 'rollback':
            rollback_tutor_copy_decision(int(current_user.id), int(request.form.get('decision_id') or 0))
            flash('Изменение индивидуальной копии отменено; история решения сохранена.', 'success')
        else:
            raise TutorCoreError('unknown_action', 'Действие Tutor Core не распознано.', 400)
    except TutorCoreError as exc:
        if exc.status_code == 403:
            abort(403)
        flash(str(exc), 'warning')
    except (TypeError, ValueError) as exc:
        flash(str(getattr(exc, 'message', None) or exc), 'warning')
    return redirect(url_for('main.universal_profile_view', user_id=target.id, _anchor='adaptive-learning-summary'))


@main_bp.route('/workspace/people/<int:user_id>', methods=['GET'])
@login_required
def universal_profile_view(user_id=None):
    """Единый архитектурный стандарт публичных/приватных профилей V2 Sandbox."""
    target_user = User.query.get_or_404(user_id)

    viewer = current_user if (current_user and current_user.is_authenticated) else None
    viewer_role = (get_active_role() or (viewer.role if viewer else 'student')).lower()

    is_owner = bool(viewer and viewer.id == target_user.id)

    # Определение базового макета (layout) в зависимости от активной роли зрителя
    if viewer and viewer_role in ['teacher', 'tutor', 'admin', 'creator']:
        layout = 'sandbox/layout_teacher.html'
    else:
        layout = 'sandbox/layout_student.html'

    role = (target_user.role or 'student').lower()

    is_staff_viewer = bool(
        viewer and (
            viewer_role in ['creator', 'chief_admin', 'admin', 'teacher', 'tutor']
            or (hasattr(viewer, 'is_admin') and viewer.is_admin())
            or (hasattr(viewer, 'is_creator') and viewer.is_creator())
            or (hasattr(viewer, 'is_tutor') and viewer.is_tutor())
        )
    )
    can_manage_student = bool(
        not is_owner and role == 'student' and is_staff_viewer
    )
    if not is_owner and role == 'student' and viewer_role not in {'creator', 'admin', 'chief_admin'}:
        from app.utils.relationship_scope import can_user_access_student
        from core.db_models import Student

        managed_student = Student.query.filter_by(user_id=target_user.id).first()
        has_student_access = can_user_access_student(
            viewer,
            student_user_id=target_user.id,
            student_platform_id=getattr(managed_student, 'student_id', None),
        )
        if not has_student_access:
            abort(403)
        can_manage_student = bool(is_staff_viewer and has_student_access)

    # Проверка права оставлять отзыв: авторизован, не владелец профиля, у зрителя роль STUDENT, а цель — преподаватель
    can_leave_review = bool(
        viewer and viewer.is_authenticated and viewer.id != target_user.id and viewer_role == 'student' and role in ['tutor', 'teacher']
    )

    class ViewerWrapper:
        def __init__(self, user, active_role):
            self.id = user.id
            self.username = user.username
            self.full_name = getattr(user, 'full_name', user.username)
            self.role = active_role
            self.is_authenticated = bool(user and user.is_authenticated)

    viewer_obj = ViewerWrapper(viewer, viewer_role) if viewer else None

    from app.utils.xp_service import calculate_level_from_xp, get_level_info, get_all_ranks_list
    default_lvl_info = get_level_info(1, 0)
    context = {
        'target_user': target_user,
        'teacher': target_user,
        'is_owner': is_owner,
        'viewer': viewer_obj,
        'can_manage_student': can_manage_student,
        'viewer_role': viewer_role,
        'viewer_is_admin': bool(viewer and (viewer_role in ['creator', 'chief_admin', 'admin'] or (hasattr(viewer, 'is_admin') and viewer.is_admin()) or (hasattr(viewer, 'is_creator') and viewer.is_creator()))),
        'viewer_is_creator': bool(viewer and (viewer_role == 'creator' or (hasattr(viewer, 'is_creator') and viewer.is_creator()))),
        'viewer_is_teacher': bool(viewer and (viewer_role in ['teacher', 'tutor'] or (hasattr(viewer, 'is_tutor') and viewer.is_tutor()))),
        'layout_template': layout,
        'can_leave_review': can_leave_review,
        'target_role': role,
        'is_student': (role == 'student'),
        'is_tutor': (role in ['tutor', 'teacher']),
        'is_parent': (role == 'parent'),
        'profile_display_name': getattr(target_user, "full_name", "") or target_user.username,
        'profile_avatar_url': getattr(target_user, 'avatar_url', None) or (getattr(target_user.profile, 'avatar_url', None) if getattr(target_user, 'profile', None) else None),
        'profile_bio': getattr(target_user, 'about_me', None) or getattr(target_user, 'custom_status', None) or '',
        'user_handle': target_user.username,
        'user_avatar': getattr(target_user, 'avatar_url', None) or url_for('static', filename='images/default-avatar.svg'),
        'user_cover': getattr(target_user, 'cover_url', None) or (getattr(target_user.profile, 'cover_url', None) if getattr(target_user, 'profile', None) else None),
        'school_class_display': None,
        'user_level': 1,
        'user_xp': 0,
        'xp_needed': default_lvl_info['xp_to_next'],
        'xp_pct': 0,
        'user_streak': 0,
        'days_word': 'дней',
        'rank_title': default_lvl_info['title'],
        'completed_cnt': 0,
        'total_cnt': 0,
        'progress_pct': 0,
        'student_stats': {},
        'active_subjects': [],
        'all_achievements': [],
        'detailed_achievements': [],
        'unlocked_ach_cnt': 0,
        'in_progress_ach_cnt': 0,
        'locked_ach_cnt': 0,
        'ach_pct': 0,
        'student_obj': None,
        'study_time_display': '0 мин',
        'current_level_info': default_lvl_info,
        'all_ranks_list': get_all_ranks_list(1),
        'recent_activities': [],
        'all_activities': [],
        'goals': [],
        'formatted_goals': [],
        'show_profile_onboarding': False,
        'referral_code_str': None,
        'personal_referral': None,
    }

    if role in ['tutor', 'teacher']:
        prof = get_or_create_teacher_profile(target_user)
        programs = TeacherProgram.query.filter_by(teacher_id=target_user.id, is_active=True).all()
        results = TeacherResult.query.filter_by(teacher_id=target_user.id).order_by(TeacherResult.score.desc()).all()
        webinars = TeacherWebinar.query.filter_by(teacher_id=target_user.id).order_by(TeacherWebinar.scheduled_at.asc()).all()
        reviews = TeacherReview.query.filter_by(teacher_id=target_user.id).order_by(TeacherReview.created_at.desc()).all()
        stats = calculate_teacher_stats(target_user.id)

        context.update({
            'profile': prof,
            'programs': programs,
            'results': results,
            'webinars': webinars,
            'reviews': reviews,
            'stats': stats,
            'tags_list': prof.get_tags_list() if prof else [],
            'methodology_list': prof.get_methodology_list() if prof else []
        })

    elif role == 'student':
        from core.db_models import Student, Submission, Lesson, StudentLearningPlanItem
        student_obj = Student.query.filter_by(user_id=target_user.id).first()
        student_ids = [int(student_obj.student_id)] if student_obj else [int(target_user.id)]
        submissions = Submission.query.filter(Submission.student_id.in_(student_ids)).all()
        completed_submissions = [
            sub for sub in submissions
            if (sub.status or '').upper() in {'SUBMITTED', 'NEEDS_MANUAL_REVIEW', 'GRADED'}
        ]
        scored_submissions = [sub for sub in completed_submissions if sub.percentage is not None]
        from app.utils.xp_service import calculate_level_from_xp, get_rank_title, get_xp_for_level
        from app.utils.referral_service import get_or_create_personal_referral_code

        xp_points = int(getattr(student_obj, 'xp', 0) or 0)
        level = calculate_level_from_xp(xp_points)
        if student_obj and getattr(student_obj, 'level', None) != level:
            try:
                student_obj.level = level
                db.session.commit()
            except Exception:
                db.session.rollback()
        xp_next_level = get_xp_for_level(level + 1)
        personal_referral = get_or_create_personal_referral_code(target_user) if (target_user and target_user.is_authenticated) else None
        student_stats = {
            'level': level,
            'rank_title': get_rank_title(level),
            'streak_days': int(getattr(student_obj, 'streak_days', 0) or 0),
            'xp_points': xp_points,
            'xp_next_level': xp_next_level,
            'xp_progress_pct': min(100, round((xp_points / xp_next_level) * 100)) if xp_next_level else 0,
            'hw_completed': len(completed_submissions),
            'hw_total': len(submissions),
            'on_time_pct': round(sum(1 for sub in completed_submissions if not sub.is_late) / len(completed_submissions) * 100) if completed_submissions else 0,
            'tasks_solved': sum(len(sub.answers or []) for sub in completed_submissions),
            'avg_score': round(sum(sub.percentage for sub in scored_submissions) / len(scored_submissions)) if scored_submissions else 0,
            'target_score': int(getattr(student_obj, 'target_score', 0) or 0),
        }
        
        # Real DB-driven learning progress and metrics
        raw_lesson_total = Lesson.query.filter_by(student_id=student_obj.student_id).count() if student_obj else 0
        lesson_completed = Lesson.query.filter_by(student_id=student_obj.student_id, status='completed').count() if student_obj else 0
        lesson_total = max(raw_lesson_total, lesson_completed)

        from core.db_models import StudentTheoryState, TheoryBlock, UserAchievement
        read_theory_count = StudentTheoryState.query.filter(
            StudentTheoryState.student_id == student_obj.student_id,
            (StudentTheoryState.is_read == True) | (StudentTheoryState.reading_progress >= 80)
        ).count() if student_obj else 0
        
        # Count distinct theory topics available (tasks 1-27 for KEGE, etc.)
        distinct_theory_topics = db.session.query(TheoryBlock.task_number).filter(TheoryBlock.task_number.isnot(None)).distinct().count()
        total_theory_count = distinct_theory_topics if distinct_theory_topics > 0 else 27

        # Learning progress: actual curriculum stages (completed lessons + read theory topics)
        completed_steps = lesson_completed + read_theory_count
        total_steps = max(lesson_total + total_theory_count, completed_steps, 1)
        overall_progress_pct = min(100, max(0, round((completed_steps / total_steps) * 100)))

        # Real study time: lessons duration + heartbeat platform time
        tracked_study_sec = getattr(student_obj, 'study_time_seconds', 0) or 0
        completed_lessons = Lesson.query.filter_by(student_id=student_obj.student_id, status='completed').all() if student_obj else []
        lessons_study_sec = sum((l.duration or 60) * 60 for l in completed_lessons)
        total_study_sec = lessons_study_sec + tracked_study_sec

        # Module-specific lesson count
        from core.db_models import TrajectoryModule
        active_module = None
        if student_obj:
            latest_module_lesson = Lesson.query.filter(
                Lesson.student_id == student_obj.student_id,
                Lesson.course_module_id.isnot(None)
            ).order_by(Lesson.lesson_date.desc(), Lesson.lesson_id.desc()).first()
            if latest_module_lesson and latest_module_lesson.course_module:
                active_module = latest_module_lesson.course_module
            elif getattr(student_obj, 'course_id', None):
                active_module = TrajectoryModule.query.filter_by(course_id=student_obj.course_id).order_by(TrajectoryModule.order_index.asc()).first()

        if active_module:
            module_lessons = Lesson.query.filter_by(student_id=student_obj.student_id, course_module_id=active_module.module_id).all() if student_obj else []
            module_completed_cnt = sum(1 for l in module_lessons if l.status == 'completed')
            module_total_cnt = len(module_lessons)
            module_label = f"В модуле «{active_module.title}»"
        else:
            module_completed_cnt = lesson_completed
            module_total_cnt = lesson_total
            module_label = "Всего уроков"

        study_hours = total_study_sec // 3600
        study_mins = (total_study_sec % 3600) // 60
        if study_hours > 0:
            study_time_display = f"{study_hours} ч {study_mins:02d} мин" if study_mins > 0 else f"{study_hours} ч"
        elif study_mins > 0:
            study_time_display = f"{study_mins} мин"
        else:
            study_time_display = "0 мин"

        # Level data for "Текущий уровень" (50 levels progression from Python basics to 100 on KEGE)
        from app.utils.xp_service import calculate_level_from_xp, get_level_info, get_all_ranks_list
        level_xp = int(getattr(student_obj, 'xp', 0) or 0) if student_obj else 0
        level_num = calculate_level_from_xp(level_xp) if student_obj else 1
        if student_obj and student_obj.level != level_num:
            student_obj.level = level_num
            db.session.commit()

        current_level_info = get_level_info(level_num, level_xp)
        all_ranks_list = get_all_ranks_list(level_num)

        # Goals: fetch or initialize default real DB records
        weekly_goals = StudentLearningPlanItem.query.filter_by(student_id=student_obj.student_id).order_by(
            StudentLearningPlanItem.status.asc(), StudentLearningPlanItem.priority.desc(), StudentLearningPlanItem.item_id.desc()
        ).limit(12).all() if student_obj else []

        real_streak = int(getattr(student_obj, 'streak_days', 0) or 0) if student_obj else 0

        if student_obj and not weekly_goals:
            default_goals_seed = [
                ('Сформулировать личную цель на неделю', {'current': 0, 'target': 1}),
                ('Добавить свою первую цель через кнопку «+»', {'current': 0, 'target': 1}),
                ('Изучить первую тему теории или сдать работу', {'current': 0, 'target': 1}),
            ]
            for title, counts in default_goals_seed:
                db.session.add(StudentLearningPlanItem(
                    student_id=student_obj.student_id,
                    title=title,
                    notes=json.dumps(counts, ensure_ascii=False),
                    status='planned',
                    created_by_user_id=target_user.id
                ))
            db.session.commit()
            weekly_goals = StudentLearningPlanItem.query.filter_by(student_id=student_obj.student_id).order_by(
                StudentLearningPlanItem.status.asc(), StudentLearningPlanItem.priority.desc(), StudentLearningPlanItem.item_id.desc()
            ).limit(12).all()

        formatted_goals = []
        goal_event_labels = {
            'manual': 'Без автоматического отслеживания',
            'streak': 'Дни серии активности',
            'tasks': 'Решённые задания',
            'theory': 'Изученные темы',
            'lessons': 'Пройденные уроки',
        }
        for goal in weekly_goals:
            curr = 0
            target = 1
            parsed_notes = {}
            if goal.notes:
                try:
                    parsed = json.loads(goal.notes)
                    if isinstance(parsed, dict):
                        parsed_notes = parsed
                        curr = int(parsed.get('current', 0))
                        target = max(1, int(parsed.get('target', 1)))
                except Exception:
                    pass

            goal_event = parsed_notes.get('event')
            if isinstance(goal_event, str):
                goal_event = goal_event.strip().lower()
            else:
                goal_event = None
            if goal_event in goal_event_labels and goal_event != 'manual':
                if goal_event == 'streak':
                    curr = min(target, real_streak)
                elif goal_event == 'tasks':
                    curr = min(target, len(completed_submissions))
                elif goal_event == 'theory':
                    curr = min(target, read_theory_count)
                elif goal_event == 'lessons':
                    curr = min(target, lesson_completed)
            elif goal_event not in goal_event_labels:
                goal_title_lower = (goal.title or '').lower()
                if 'стрик' in goal_title_lower or 'streak' in goal_title_lower:
                    curr = min(target, real_streak)
                elif 'тем' in goal_title_lower or 'теории' in goal_title_lower:
                    curr = min(target, max(curr, read_theory_count))
                elif 'задач' in goal_title_lower:
                    curr = min(target, max(curr, len(completed_submissions)))

            if goal.status == 'done' or curr >= target:
                pct = 100
            else:
                pct = min(100, max(0, round((curr / target) * 100)))

            formatted_goals.append({
                'item_id': goal.item_id,
                'title': goal.title,
                'status': 'done' if curr >= target and goal.status != 'done' else goal.status,
                'current_count': curr,
                'target_count': target,
                'count_display': f"{curr} / {target}",
                'progress_pct': pct,
                'event': goal_event if goal_event in goal_event_labels else 'manual',
                'event_label': goal_event_labels.get(goal_event, goal_event_labels['manual']),
            })

        # Real activities & timeline (strictly real events, no fake 2024 dates)
        all_activities = []
        if student_obj:
            for l in Lesson.query.filter_by(student_id=student_obj.student_id).order_by(Lesson.lesson_date.desc(), Lesson.lesson_id.desc()).limit(10).all():
                lesson_title = getattr(l, 'topic', None) or getattr(l, 'title', None) or 'Урок'
                lesson_dt = getattr(l, 'lesson_date', None) or getattr(l, 'updated_at', None) or moscow_now()
                is_done = l.status == 'completed'
                all_activities.append({
                    'title': f"{'Завершил урок' if is_done else 'Урок'} «{lesson_title}»",
                    'date': lesson_dt.strftime('%d.%m.%Y %H:%M') if hasattr(lesson_dt, 'strftime') else str(lesson_dt),
                    'date_sort': lesson_dt,
                    'color': 'emerald' if is_done else 'blue',
                    'type': 'lesson'
                })
            for s in completed_submissions[:10]:
                sub_dt = s.submitted_at or s.created_at or moscow_now()
                task_ref = getattr(s, 'assignment_id', None) or getattr(s, 'submission_id', '')
                all_activities.append({
                    'title': f"Сдал работу #{task_ref}",
                    'date': sub_dt.strftime('%d.%m.%Y %H:%M') if hasattr(sub_dt, 'strftime') else str(sub_dt),
                    'date_sort': sub_dt,
                    'color': 'emerald',
                    'type': 'submission'
                })
            for t in StudentTheoryState.query.filter_by(student_id=student_obj.student_id).order_by(StudentTheoryState.updated_at.desc()).limit(8).all():
                t_dt = t.updated_at or t.last_opened_at or moscow_now()
                all_activities.append({
                    'title': f"Изучил тему теории #{t.task_number}",
                    'date': t_dt.strftime('%d.%m.%Y %H:%M') if hasattr(t_dt, 'strftime') else str(t_dt),
                    'date_sort': t_dt,
                    'color': 'purple',
                    'type': 'theory'
                })
            for a in UserAchievement.query.filter_by(
                student_id=student_obj.student_id
            ).order_by(UserAchievement.unlocked_at.desc()).limit(8).all():
                a_dt = a.unlocked_at or moscow_now()
                ach_title = getattr(a, 'achievement_title', None) or getattr(a, 'achievement_key', None) or 'Награда'
                all_activities.append({
                    'title': f"Получил награду «{ach_title}»",
                    'date': a_dt.strftime('%d.%m.%Y %H:%M') if hasattr(a_dt, 'strftime') else str(a_dt),
                    'date_sort': a_dt,
                    'color': 'amber',
                    'type': 'achievement'
                })
            for g in StudentLearningPlanItem.query.filter_by(student_id=student_obj.student_id, status='done').order_by(StudentLearningPlanItem.updated_at.desc()).limit(5).all():
                g_dt = g.updated_at or g.created_at or moscow_now()
                all_activities.append({
                    'title': f"Выполнил цель «{g.title}»",
                    'date': g_dt.strftime('%d.%m.%Y %H:%M') if hasattr(g_dt, 'strftime') else str(g_dt),
                    'date_sort': g_dt,
                    'color': 'emerald',
                    'type': 'goal'
                })

        try:
            all_activities.sort(key=lambda x: x.get('date_sort') or datetime.min, reverse=True)
        except Exception:
            pass

        recent_activities = all_activities[:4]

        # Real dynamic achievements catalog calculated from database
        from app.utils.achievement_service import build_student_achievement_catalog
        detailed_achievements = build_student_achievement_catalog(student_obj)

        unlocked_ach_cnt = sum(1 for a in detailed_achievements if a['unlocked'])
        in_progress_ach_cnt = sum(1 for a in detailed_achievements if a.get('status_type') == 'in_progress')
        locked_ach_cnt = sum(1 for a in detailed_achievements if a.get('status_type') in ['locked', 'secret_locked'])
        secret_ach_cnt = sum(1 for a in detailed_achievements if a.get('is_secret', False))
        secret_unlocked_cnt = sum(1 for a in detailed_achievements if a.get('is_secret', False) and a['unlocked'])
        ach_pct = round((unlocked_ach_cnt / max(1, len(detailed_achievements))) * 100)

        # Select 5 achievements for the showcase stand (rarest unlocked first, then in-progress, then rarest locked)
        rarity_rank = {'legendary': 5, 'secret': 4, 'epic': 3, 'rare': 2, 'common': 1}
        unlocked_achievements = [a for a in detailed_achievements if a.get('unlocked')]
        unlocked_achievements.sort(key=lambda a: rarity_rank.get(a.get('rarity', 'common'), 1), reverse=True)

        showcase_achievements = list(unlocked_achievements[:5])
        if len(showcase_achievements) < 5:
            in_prog = [a for a in detailed_achievements if a.get('status_type') == 'in_progress' and a not in showcase_achievements]
            in_prog.sort(key=lambda a: (a.get('progress_pct', 0), rarity_rank.get(a.get('rarity', 'common'), 1)), reverse=True)
            for a in in_prog:
                if len(showcase_achievements) < 5:
                    showcase_achievements.append(a)
        if len(showcase_achievements) < 5:
            locked = [a for a in detailed_achievements if a not in showcase_achievements]
            locked.sort(key=lambda a: rarity_rank.get(a.get('rarity', 'common'), 1), reverse=True)
            for a in locked:
                if len(showcase_achievements) < 5:
                    showcase_achievements.append(a)

        school_class_val = getattr(student_obj, 'school_class', None)
        category_val = getattr(student_obj, 'category', '') or ''
        if school_class_val == 12 or 'университет' in category_val.lower() or 'вуз' in category_val.lower():
            school_class_display = 'Университет'
        elif school_class_val and 1 <= int(school_class_val) <= 11:
            school_class_display = str(int(school_class_val))
        elif category_val and any(char.isdigit() for char in category_val):
            digits = ''.join(c for c in category_val if c.isdigit())
            school_class_display = digits if digits else None
        else:
            school_class_display = None

        from app.utils.streak_service import pluralize_days, pluralize_weeks
        context.update({
            'profile_display_name': getattr(student_obj, 'name', None) or getattr(target_user, "full_name", "") or target_user.username,
            'profile_avatar_url': getattr(target_user, 'avatar_url', None) or (getattr(target_user.profile, 'avatar_url', None) if getattr(target_user, 'profile', None) else None),
            'profile_bio': getattr(target_user, 'about_me', None) or getattr(target_user, 'custom_status', None) or '',
            'user_handle': target_user.username,
            'user_avatar': getattr(target_user, 'avatar_url', None) or url_for('static', filename='images/default-avatar.svg'),
            'user_cover': getattr(target_user, 'cover_url', None) or (getattr(target_user.profile, 'cover_url', None) if getattr(target_user, 'profile', None) else None),
            'school_class_display': school_class_display,
            'user_level': level_num,
            'user_xp': level_xp,
            'xp_needed': current_level_info['xp_to_next'],
            'xp_pct': current_level_info['progress_pct'],
            'user_streak': int(getattr(student_obj, 'streak_days', 0) or 0) if student_obj else 0,
            'days_word': pluralize_days(int(getattr(student_obj, 'streak_days', 0) or 0)).split()[-1] if student_obj else 'дней',
            'user_streak_weeks': int(getattr(student_obj, 'streak_weeks', 0) or 0) if student_obj else 0,
            'weeks_word': pluralize_weeks(int(getattr(student_obj, 'streak_weeks', 0) or 0)).split()[-1] if student_obj else 'недель',
            'rank_title': current_level_info['title'],
            'completed_cnt': lesson_completed,
            'total_cnt': lesson_total,
            'module_completed_cnt': module_completed_cnt,
            'module_total_cnt': module_total_cnt,
            'module_label': module_label,
            'read_theory_cnt': read_theory_count,
            'total_theory_cnt': total_theory_count,
            'completed_steps': completed_steps,
            'total_steps': total_steps,
            'progress_pct': overall_progress_pct,
            'student_stats': student_stats,
            'active_subjects': [],
            'all_achievements': detailed_achievements,
            'detailed_achievements': detailed_achievements,
            'showcase_achievements': showcase_achievements,
            'unlocked_ach_cnt': unlocked_ach_cnt,
            'in_progress_ach_cnt': in_progress_ach_cnt,
            'locked_ach_cnt': locked_ach_cnt,
            'secret_ach_cnt': secret_ach_cnt,
            'secret_unlocked_cnt': secret_unlocked_cnt,
            'ach_pct': ach_pct,
            'student_obj': student_obj,
            'total_study_sec': total_study_sec,
            'study_time_display': study_time_display,
            'current_level_info': current_level_info,
            'all_ranks_list': all_ranks_list,
            'recent_activities': recent_activities,
            'all_activities': all_activities,
            'goals': [
                {'item_id': goal.item_id, 'title': goal.title, 'notes': goal.notes, 'status': goal.status}
                for goal in weekly_goals
            ],
            'formatted_goals': formatted_goals,
            'show_profile_onboarding': bool(is_owner and not getattr(getattr(target_user, 'profile', None), 'profile_onboarding_completed_at', None)),
            'referral_code_str': personal_referral.code if personal_referral else None,
            'personal_referral': personal_referral,
        })

    elif role == 'parent':
        linked_children = []
        try:
            from core.db_models import Student, Submission
            ties = FamilyTie.query.filter_by(parent_id=target_user.id, is_confirmed=True).all()
            for tie in ties:
                child_user = tie.student
                child = Student.query.filter_by(user_id=tie.student_id).first()
                if not child:
                    continue
                if child_user:
                    linked_children.append(child_user)
        except Exception:
            logger.exception("Unable to build parent profile from FamilyTie records")

        parent_stats = {
            'children_count': len(linked_children),
            'active_tariffs': 0,
            'balance_lessons': 0,
        }
        context.update({
            'linked_children': linked_children,
            'parent_stats': parent_stats
        })

    else:
        generic_stats = {
            'system_role': target_user.role.upper(),
            'joined_at': target_user.created_at.strftime('%d.%m.%Y') if hasattr(target_user, 'created_at') and target_user.created_at else '2025',
            'status': 'Активный участник платформы'
        }
        context.update({
            'generic_stats': generic_stats
        })

    context['adaptive_learning_summary'] = None
    if (can_manage_student and role == 'student'
            and str(target_user.username or '').startswith(('demo_', 'synthetic_'))):
        from app.ai_lab.database_safety import has_verified_safe_ai_lab_db
        if has_verified_safe_ai_lab_db():
            try:
                from app.ai_lab.tutor_core31 import get_tutor_core31_state
                from app.models import Student

                target_student = Student.query.filter_by(user_id=target_user.id).first()
                state = get_tutor_core31_state(int(viewer.id))
                learner = next((item for item in state.get('learners', [])
                                if target_student and item.get('student_id') == target_student.student_id), None)
                if target_student:
                    from app.ai_lab.tutor_core import _platform_profile_cases
                    subject_id = f"platform-student:{int(target_user.id)}"
                    platform_cases = _platform_profile_cases(int(viewer.id))
                    platform_case = next((item for item in platform_cases
                                          if item.get('profile_id') == subject_id), None)
                    comparison = (learner.get('comparison') or {}) if learner else {}
                    decision = comparison.get('decision') or {}
                    from app.ai_lab.analytics import all_analytics_evidence
                    source_rows = [
                        ('ai_classwork', 'Классная работа'),
                        ('ai_homework', 'Домашняя работа'),
                        ('ai_practice', 'Свободная практика'),
                        ('ai_lesson_intelligence', 'Анализ урока'),
                    ]
                    subject_events = [
                        event for event in all_analytics_evidence(actor_user_id=int(viewer.id))
                        if event.get('subject_id') == subject_id
                    ]
                    source_evidence = [
                        {
                            'label': label,
                            'count': sum(1 for event in subject_events if event.get('source_module') == source),
                        }
                        for source, label in source_rows
                    ]
                    if viewer_role in {'creator', 'admin', 'chief_admin'}:
                        details_url = url_for('ai_lab.tutor_core_page')
                        details_note = None
                    elif viewer_role in {'teacher', 'tutor'} and can_manage_student:
                        details_url = None
                        details_note = (
                            'Основания текущего шага и ограничения показаны в этой сводке; '
                            'отдельная страница AI Lab недоступна роли преподавателя.'
                        )
                    else:
                        details_url = None
                        details_note = (
                            'Подробные основания и решения этого synthetic-профиля пока доступны '
                            'только в AI Lab для creator/admin.'
                        )
                    proposal_history = []
                    if viewer_role in {'teacher', 'tutor'} and can_manage_student:
                        from app.ai_lab.tutor_core import tutor_history
                        proposal_history = tutor_history(int(viewer.id), subject_id)[-5:]
                    case_proposal = (platform_case or {}).get('proposal') or {}
                    action_labels = {
                        'maintain_plan': 'Сохранить план и собрать подтверждённые результаты',
                        'diagnostic_without_mastery_claim': 'Предложить отдельную диагностику без вывода об освоении',
                        'targeted_diagnostic_and_review': 'Предложить короткую адресную проверку',
                        'extension_with_alternative_method': 'Проверить перенос навыка на другой способ',
                        'teacher_focus_overlay': 'Уточнить фокус будущего урока без изменения времени',
                        'exercise_sequence_adjustment': 'Перераспределить упражнения между занятием и домашней работой',
                    }
                    next_step_value = decision.get('title') or case_proposal.get('action')
                    next_step = action_labels.get(next_step_value, next_step_value)
                    next_lesson = (platform_case or {}).get('next_lesson') or {}
                    adaptation_target = (platform_case or {}).get('adaptation_target_lesson') or {}
                    target_lesson = adaptation_target or next_lesson
                    course_id = (platform_case or {}).get('course_copy_id')
                    evidence_context_diagnostics = []
                    current_plan = (platform_case or {}).get('current_plan') or []
                    current_course_version = int((platform_case or {}).get('course_version') or 1)
                    if course_id and next_lesson:
                        for evidence in (platform_case or {}).get('evidence') or []:
                            evidence_context = evidence.get('course_context')
                            if (evidence.get('lesson_evidence_scope') != 'another_lesson_same_version'
                                    or not isinstance(evidence_context, dict)):
                                continue
                            try:
                                context_course_id = int(evidence_context.get('course_id') or 0)
                                context_version = int(evidence_context.get('course_version') or 0)
                                context_lesson_id = int(evidence_context.get('lesson_id') or 0)
                                current_lesson_id = int(next_lesson.get('lesson_id') or 0)
                            except (TypeError, ValueError):
                                continue
                            if (context_course_id != int(course_id)
                                    or context_version != current_course_version
                                    or context_lesson_id == current_lesson_id):
                                continue
                            bound_lesson = next((item for item in current_plan
                                                 if str(item.get('lesson_id') or '') == str(context_lesson_id)), {})
                            history_use = evidence.get('skill_history_use')
                            evidence_context_diagnostics.append({
                                'bound_lesson_order': bound_lesson.get('order'),
                                'bound_lesson_title': bound_lesson.get('title') or bound_lesson.get('topic') or 'другой урок',
                                'current_lesson_order': next_lesson.get('order'),
                                'current_lesson_title': next_lesson.get('title') or next_lesson.get('topic') or 'следующий урок',
                                'history_note': (
                                    'Событие остаётся отдельным наблюдением в истории навыка.'
                                    if history_use == 'retained_as_item_observation_for_stable_skill'
                                    else 'Событие сохранено, но его использование как наблюдения навыка не подтверждено.'
                                ),
                            })
                    curriculum = None
                    trajectory_profile = None
                    if course_id and target_lesson:
                        time_plan = case_proposal.get('time_plan') or {}
                        curriculum = {
                            'status': 'linked',
                            'course_title': (platform_case or {}).get('course_title') or '',
                            'course_version': (platform_case or {}).get('course_version') or 1,
                            'module_title': target_lesson.get('module_title') or '',
                            'lesson_topic': target_lesson.get('title') or target_lesson.get('topic') or '',
                            'lesson_duration': target_lesson.get('duration_minutes') or 60,
                            'target_lesson_order': target_lesson.get('order'),
                            'target_lesson_id': target_lesson.get('lesson_id'),
                            'is_future_focus': bool((platform_case or {}).get('adaptation_target_lesson')),
                            'current_lesson_topic': next_lesson.get('title') or next_lesson.get('topic') or '',
                            'target_segment': adaptation_target.get('segment_title'),
                            'teacher_focus': case_proposal.get('teacher_focus'),
                            'target_learning_goal': adaptation_target.get('learning_goal'),
                            'target_original_content': adaptation_target.get('original_content'),
                            'criterion_coverage': case_proposal.get('criteria_coverage') or [],
                            'selected_exercise': case_proposal.get('selected_exercise'),
                            'time_impact': time_plan.get('explanation') or case_proposal.get('text') or '',
                            'separate_activity': case_proposal.get('separate_activity'),
                            'preview_available': bool((platform_case or {}).get('can_generate')),
                        }
                    if platform_case:
                        from app.ai_lab.trajectory_profile import build_teacher_trajectory_profile
                        trajectory_profile = build_teacher_trajectory_profile(platform_case)
                    cohort_comparison = None
                    if platform_case and viewer_role in {'teacher', 'tutor', 'creator', 'admin', 'chief_admin'}:
                        from app.ai_lab.trajectory_comparison import build_teacher_cohort_comparison
                        cohort_comparison = build_teacher_cohort_comparison(
                            platform_cases,
                            selected_profile_id=subject_id,
                            actor_user_id=int(viewer.id),
                        )
                        for cohort_learner in cohort_comparison.get('learners', []):
                            cohort_learner['profile_url'] = url_for(
                                'main.universal_profile_view', user_id=cohort_learner['user_id'],
                            ) + '#adaptive-learning-summary'
                            cohort_learner['plan_editor_url'] = url_for(
                                'courses.course_lesson_new',
                                course_id=cohort_learner['course_id'],
                                adaptive_v2=1,
                            )
                            cohort_learner['plan_editor_label'] = 'Персонализировать будущую программу'
                    context['adaptive_learning_summary'] = {
                        'event_count': int((learner or platform_case or {}).get('event_count') or 0),
                        'next_step': next_step or 'Пока нет основания менять следующий шаг',
                        'reason': decision.get('reason') or case_proposal.get('text') or 'Нужно собрать подтверждённые учебные события по этому профилю.',
                        'source_evidence': source_evidence,
                        'evidence_context_diagnostics': evidence_context_diagnostics,
                        'current_lesson_url': (
                            url_for('lessons.lesson_interactive_room', lesson_id=int(next_lesson['lesson_id']))
                            if next_lesson.get('lesson_id') and viewer_role in {'teacher', 'tutor'} and can_manage_student
                            else None
                        ),
                        'details_url': details_url,
                        'details_note': details_note,
                        'curriculum_status': ('linked' if curriculum else
                                              ((platform_case or {}).get('curriculum_resolution') or {}).get('status')
                                              or 'not_linked'),
                        'subject_id': subject_id,
                        'skills': ((learner.get('state_b') or {}).get('skills') or []) if learner else [],
                        'curriculum': curriculum,
                        'trajectory_profile': trajectory_profile,
                        'cohort_comparison': cohort_comparison,
                        'needs_future_lesson': bool(course_id and not next_lesson and not adaptation_target),
                        'course_plan_url': (
                            url_for('courses.course_lesson_new', course_id=int(course_id))
                            if course_id and viewer_role in {'teacher', 'tutor'} and can_manage_student
                            else None
                        ),
                        'proposal_history': proposal_history,
                    }
            except Exception:
                logger.exception('Unable to build synthetic adaptive learning profile summary')

    can_view_course_balance = role == 'student' and (is_owner or can_manage_student)
    context['can_view_course_balance'] = can_view_course_balance
    if can_view_course_balance:
        try:
            from app.utils.subscription_access import get_course_lesson_balance_summary
            context['course_balance_summary'] = get_course_lesson_balance_summary(target_user.id)
        except Exception:
            db.session.rollback()
            logger.exception('Unable to load course lesson balances for student profile %s', target_user.id)
            context['course_balance_summary'] = {
                'courses': [], 'total_lessons': 0, 'has_active_subscriptions': False, 'load_error': True,
            }

    creator_showcase = None
    app_version = None
    if role == 'creator':
        from app.profile.creator_showcase import build_creator_showcase_context
        creator_showcase = build_creator_showcase_context(target_user, viewer)
        app_version = creator_showcase.get('app_version') if creator_showcase else None
    context['creator_showcase'] = creator_showcase
    context['app_version'] = app_version

    if role == 'parent':
        from app.parents.routes import (
            PARENT_NOTIFICATION_EVENTS,
            build_parent_children_context,
        )
        from app.models import UserNotificationPreference, UserProfile, UserSubscription
        from sqlalchemy.orm import joinedload

        parent_ctx = build_parent_children_context(target_user, request.args.get('student_id', type=int))
        parent_children_ctx = parent_ctx['children']
        parent_total_balance = sum(c['lessons_balance'] for c in parent_children_ctx if c['can_finance'])

        parent_subscriptions = []
        for c in parent_children_ctx:
            if not c['can_finance']:
                continue
            subs = (
                UserSubscription.query
                .options(joinedload(UserSubscription.plan))
                .filter_by(user_id=c['user_id'])
                .order_by(UserSubscription.started_at.desc().nullslast())
                .all()
            )
            for s in subs:
                parent_subscriptions.append({'child_name': c['name'], 'sub': s})

        from app.parents.routes import format_quiet_hour_str
        prof = UserProfile.query.filter_by(user_id=target_user.id).first()
        stored_prefs = {
            r.event_kind: bool(r.is_enabled)
            for r in UserNotificationPreference.query.filter_by(user_id=target_user.id, role='parent').all()
        }
        parent_notification_prefs = []
        for kind, label, desc, group in PARENT_NOTIFICATION_EVENTS:
            default_val = True
            if prof is not None and hasattr(prof, f'tg_notify_{kind}'):
                val = getattr(prof, f'tg_notify_{kind}')
                if val is not None:
                    default_val = bool(val)
            parent_notification_prefs.append({
                'kind': kind,
                'label': label,
                'description': desc,
                'group': group,
                'enabled': stored_prefs.get(kind, default_val),
            })

        import os
        tg_bot_username = (
            os.environ.get('TELEGRAM_BOT_USERNAME')
            or current_app.config.get('TELEGRAM_BOT_USERNAME')
            or os.environ.get('TELEGRAM_DEV_BOT_USERNAME')
            or ''
        ).strip().lstrip('@')
        context['parent_children'] = parent_children_ctx
        context['parent_total_balance'] = parent_total_balance
        context['parent_subscriptions'] = parent_subscriptions
        context['parent_notification_prefs'] = parent_notification_prefs
        context['quiet_hours_start'] = format_quiet_hour_str(prof.tg_quiet_hours_start if prof else None)
        context['quiet_hours_end'] = format_quiet_hour_str(prof.tg_quiet_hours_end if prof else None)
        context['tg_connected'] = bool(prof and prof.telegram_chat_id)
        context['tg_handle'] = (prof.telegram_id if prof else '') or ''
        context['tg_bot_username'] = tg_bot_username
        return render_template('sandbox/profile_parent.html', **context)

    if is_owner and role in ('tutor', 'teacher'):
        from core.db_models import Course as ExamCourse, Subject as ExamSubject, UserProfile as _TeacherUserProfile
        from app.utils.datetime_utc import effective_timezone_name as _eff_tz
        t_prof = TeacherProfile.query.filter_by(user_id=target_user.id).first()
        u_prof = _TeacherUserProfile.query.filter_by(user_id=target_user.id).first()
        avail_subjects = []
        try:
            for c in ExamCourse.query.order_by(ExamCourse.id.asc()).all():
                if c.title and c.title not in avail_subjects:
                    avail_subjects.append(c.title)
            for s in ExamSubject.query.order_by(ExamSubject.id.asc()).all():
                if s.name and s.name not in avail_subjects:
                    avail_subjects.append(s.name)
        except Exception:
            pass
        for fallback_s in ('ЕГЭ Информатика', 'ОГЭ Информатика', 'ЕГЭ Математика (профиль)', 'ЕГЭ Математика (база)', 'ОГЭ Математика', 'ЕГЭ Физика'):
            if fallback_s not in avail_subjects:
                avail_subjects.append(fallback_s)

        selected_subjects = t_prof.get_subjects_list() if t_prof else []
        current_tz = _eff_tz(target_user)
        tz_choices = [
            ('Europe/Kaliningrad', 'Калининград (UTC+2)'),
            ('Europe/Moscow', 'Москва (UTC+3)'),
            ('Europe/Samara', 'Самара (UTC+4)'),
            ('Asia/Yekaterinburg', 'Екатеринбург (UTC+5)'),
            ('Asia/Omsk', 'Омск (UTC+6)'),
            ('Asia/Novosibirsk', 'Новосибирск (UTC+7)'),
            ('Asia/Tomsk', 'Томск (UTC+7)'),
            ('Asia/Krasnoyarsk', 'Красноярск (UTC+7)'),
            ('Asia/Irkutsk', 'Иркутск (UTC+8)'),
            ('Asia/Yakutsk', 'Якутск (UTC+9)'),
            ('Asia/Vladivostok', 'Владивосток (UTC+10)'),
        ]
        if current_tz and all(tz_v != current_tz for tz_v, _ in tz_choices):
            tz_choices.insert(0, (current_tz, current_tz))

        import os as _os
        tg_bot_username = (
            _os.environ.get('TELEGRAM_BOT_USERNAME')
            or current_app.config.get('TELEGRAM_BOT_USERNAME')
            or ''
        ).strip().lstrip('@')
        teacher_notif_prefs = {
            'tg_notify_homework_submitted': bool(getattr(u_prof, 'tg_notify_homework_submitted', True)) if u_prof else True,
            'tg_notify_lesson_reminder': bool(getattr(u_prof, 'tg_notify_lesson_reminder', True)) if u_prof else True,
            'tg_notify_parent_requests': bool(getattr(u_prof, 'tg_notify_parent_requests', True)) if u_prof else True,
            'tg_notify_daily_digest': bool(getattr(u_prof, 'tg_notify_daily_digest', True)) if u_prof else True,
        }
        def _fmt_qh(val):
            if val is None or val == '':
                return ''
            try:
                return f"{int(val):02d}:00"
            except (TypeError, ValueError):
                return str(val)
        from app.admin.teacher_control import get_teacher_self_payout_summary as _get_self_payroll
        try:
            teacher_payroll_summary = _get_self_payroll(target_user.id)
        except Exception:
            teacher_payroll_summary = {
                'month_label': '',
                'month_lessons_count': 0,
                'month_minutes_total': 0,
                'month_estimated_rub': 0,
                'default_rate_rub': 0,
                'payouts': [],
            }
        context.update({
            'teacher_profile': t_prof,
            'available_subjects': avail_subjects,
            'selected_subjects': selected_subjects,
            'current_timezone': current_tz,
            'timezone_choices': tz_choices,
            'tg_connected': bool(u_prof and u_prof.telegram_chat_id),
            'tg_bot_username': tg_bot_username,
            'teacher_notif_prefs': teacher_notif_prefs,
            'quiet_hours_start': _fmt_qh(u_prof.tg_quiet_hours_start if u_prof else None),
            'quiet_hours_end': _fmt_qh(u_prof.tg_quiet_hours_end if u_prof else None),
            'teacher_payroll_summary': teacher_payroll_summary,
        })
        return render_template('sandbox/profile_teacher.html', **context)

    return render_template('sandbox/profile.html', **context)


@main_bp.route('/workspace/profile', methods=['GET'])
@login_required
def workspace_profile():
    """Каноничный V2-профиль текущего пользователя без legacy-шаблонов."""
    return universal_profile_view(user_id=current_user.id)


@main_bp.route('/api/teacher/my-payroll', methods=['GET'])
@login_required
def api_teacher_my_payroll():
    """Read-only сводка занятий и ведомостей строго для текущего преподавателя."""
    if not (current_user.is_tutor() or current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
    req_tid = request.args.get('teacher_id', type=int)
    if req_tid and req_tid != current_user.id and not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
    target_id = req_tid if (req_tid and (current_user.is_admin() or current_user.is_creator())) else current_user.id
    from app.admin.teacher_control import get_teacher_self_payout_summary
    return jsonify({'success': True, 'payroll': get_teacher_self_payout_summary(target_id)})


@main_bp.route('/api/mentor/<int:teacher_id>/review', methods=['POST'])
def api_add_teacher_review(teacher_id):
    """AJAX API добавления отзыва учеником о преподавателе."""
    if current_user and current_user.is_authenticated and current_user.id == teacher_id:
        return jsonify({'status': 'error', 'message': 'Вы не можете оставить отзыв самому себе!'}), 403

    data = request.json or request.form or {}
    try:
        rating = float(data.get('rating', 5.0))
    except (ValueError, TypeError):
        rating = 5.0

    text = (data.get('text') or '').strip()
    student_name = (data.get('student_name') or '').strip()

    if not student_name:
        if current_user and current_user.is_authenticated:
            student_name = getattr(current_user, 'full_name', None) or current_user.username
        else:
            student_name = 'Анонимный ученик'

    if not text:
        return jsonify({'status': 'error', 'message': 'Пожалуйста, напишите текст отзыва'}), 400

    try:
        review = TeacherReview(
            teacher_id=teacher_id,
            student_id=current_user.id if (current_user and current_user.is_authenticated) else None,
            student_name=student_name,
            rating=rating,
            text=text
        )
        db.session.add(review)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error creating TeacherReview: {e}")
        return jsonify({'status': 'error', 'message': 'Не удалось сохранить отзыв'}), 500

    return jsonify({
        'status': 'success',
        'message': 'Отзыв успешно опубликован! Спасибо за вашу оценку.'
    })


@main_bp.route('/api/teacher/profile/update', methods=['POST'])
@login_required
def api_update_teacher_profile():
    """AJAX API обновления данных профиля преподавателя, программ, залов славы и вебинаров."""
    active_role = get_active_role()
    allowed_roles = ['tutor', 'teacher', 'admin', 'creator']
    if active_role not in allowed_roles and getattr(current_user, 'role', None) not in allowed_roles:
        return jsonify({'status': 'error', 'message': 'Нет прав доступа для редактирования профиля'}), 403

    data = request.json or {}
    prof = TeacherProfile.query.filter_by(user_id=current_user.id).first()
    if not prof:
        prof = TeacherProfile(user_id=current_user.id)
        db.session.add(prof)

    # 1. Обновляем основные поля профиля
    if 'bio' in data:
        prof.bio = (data.get('bio') or '').strip()
    if 'university' in data:
        prof.university = (data.get('university') or '').strip()
    if 'experience_years' in data:
        try:
            prof.experience_years = int(data.get('experience_years'))
        except (ValueError, TypeError):
            pass
    if 'specialization' in data:
        prof.specialization = (data.get('specialization') or '').strip()
    if 'subjects' in data:
        raw_subjs = data.get('subjects')
        if isinstance(raw_subjs, list):
            clean_subjs = [str(x).strip() for x in raw_subjs if str(x).strip()]
            prof.subjects_json = json.dumps(clean_subjs, ensure_ascii=False)
        elif isinstance(raw_subjs, str):
            clean_subjs = [s.strip() for s in raw_subjs.split(',') if s.strip()]
            prof.subjects_json = json.dumps(clean_subjs, ensure_ascii=False)
    if 'payout_details' in data:
        prof.payout_details = (data.get('payout_details') or '').strip() or None
    if 'default_rate_rub' in data:
        raw_rate = data.get('default_rate_rub')
        if raw_rate in (None, ''):
            prof.default_rate_rub = None
        else:
            try:
                prof.default_rate_rub = max(0, int(raw_rate))
            except (ValueError, TypeError):
                pass
    if 'full_name' in data and hasattr(current_user, 'full_name'):
        new_fn = (data.get('full_name') or '').strip()[:120]
        if new_fn:
            current_user.full_name = new_fn
    if 'timezone' in data or 'quiet_hours_start' in data or 'quiet_hours_end' in data or 'notification_prefs' in data:
        u_prof = UserProfile.query.filter_by(user_id=current_user.id).first()
        if not u_prof:
            u_prof = UserProfile(user_id=current_user.id)
            db.session.add(u_prof)
        if 'timezone' in data:
            tz_cand = (data.get('timezone') or '').strip()
            if tz_cand:
                try:
                    from zoneinfo import ZoneInfo
                    ZoneInfo(tz_cand)
                    u_prof.timezone = tz_cand
                except Exception:
                    pass
        if 'quiet_hours_start' in data:
            raw_qs = (data.get('quiet_hours_start') or '').strip()
            if raw_qs and ':' in raw_qs:
                try:
                    u_prof.tg_quiet_hours_start = int(raw_qs.split(':')[0])
                except (ValueError, TypeError):
                    pass
        if 'quiet_hours_end' in data:
            raw_qe = (data.get('quiet_hours_end') or '').strip()
            if raw_qe and ':' in raw_qe:
                try:
                    u_prof.tg_quiet_hours_end = int(raw_qe.split(':')[0])
                except (ValueError, TypeError):
                    pass
        if isinstance(data.get('notification_prefs'), dict):
            for k, v in data['notification_prefs'].items():
                if k in {'tg_notify_homework_submitted', 'tg_notify_lesson_reminder', 'tg_notify_parent_requests', 'tg_notify_daily_digest'} and hasattr(u_prof, k):
                    setattr(u_prof, k, bool(v))
    if 'tags' in data:
        tags_input = data.get('tags')
        if isinstance(tags_input, list):
            prof.tags = json.dumps(tags_input, ensure_ascii=False)
        else:
            tags_arr = [t.strip() for t in str(tags_input).split(',') if t.strip()]
            prof.tags = json.dumps(tags_arr, ensure_ascii=False)

    if 'full_name' in data and data.get('full_name'):
        current_user.full_name = data.get('full_name').strip()

    # 2. Обновляем программы (если переданы)
    if 'programs' in data and isinstance(data['programs'], list):
        TeacherProgram.query.filter_by(teacher_id=current_user.id).delete()
        for p in data['programs']:
            if p.get('title'):
                tp = TeacherProgram(
                    teacher_id=current_user.id,
                    title=p.get('title').strip(),
                    program_type=p.get('program_type', 'ГОДОВОЙ КУРС'),
                    group_size_info=p.get('group_size_info', 'Группа до 10 чел.'),
                    description=p.get('description', ''),
                    seats_left=int(p.get('seats_left', 5)),
                    is_active=bool(p.get('is_active', True))
                )
                db.session.add(tp)

    # 3. Обновляем Зал Славы (Результаты)
    if 'results' in data and isinstance(data['results'], list):
        TeacherResult.query.filter_by(teacher_id=current_user.id).delete()
        for r in data['results']:
            if r.get('student_name') and r.get('score') is not None:
                tr = TeacherResult(
                    teacher_id=current_user.id,
                    student_name=r.get('student_name').strip(),
                    score=int(r.get('score')),
                    target_university=r.get('target_university', ''),
                    subject=r.get('subject', 'Информатика'),
                    year=int(r.get('year', 2025))
                )
                db.session.add(tr)

    # 4. Обновляем Вебинары
    if 'webinars' in data and isinstance(data['webinars'], list):
        normalized_webinars = []
        for w in data['webinars']:
            title = (w.get('title') or '').strip()
            if not title:
                continue
            raw_duration = w.get('duration_minutes')
            try:
                duration_minutes = int(raw_duration) if raw_duration not in (None, '') else None
            except (TypeError, ValueError):
                return jsonify({'status': 'error', 'message': 'Длительность вебинара должна быть целым числом.'}), 400
            if duration_minutes is not None and duration_minutes < 1:
                return jsonify({'status': 'error', 'message': 'Длительность вебинара должна быть больше нуля.'}), 400
            normalized_webinars.append({
                'title': title,
                'duration_minutes': duration_minutes,
                'room_id': (w.get('room_id') or '').strip() or None,
                'is_live': bool(w.get('is_live', False)),
            })
        TeacherWebinar.query.filter_by(teacher_id=current_user.id).delete()
        for w in normalized_webinars:
            db.session.add(TeacherWebinar(teacher_id=current_user.id, **w))

    db.session.commit()

    return jsonify({
        'status': 'success',
        'message': 'Профиль преподавателя успешно сохранён!'
    })


@main_bp.route('/api/mentor/<int:teacher_id>/enroll', methods=['POST'])
def api_enroll_mentor_program(teacher_id):
    """AJAX API записи ученика на программу преподавателя."""
    data = request.json or request.form or {}
    program_id = data.get('program_id')
    student_name = (data.get('student_name') or '').strip()
    phone = (data.get('phone') or '').strip()
    notes = (data.get('notes') or '').strip()

    if not student_name or not phone:
        return jsonify({'status': 'error', 'message': 'Пожалуйста, укажите имя и телефон для связи'}), 400

    program = None
    if program_id:
        try:
            program = TeacherProgram.query.get(program_id)
            if program and program.seats_left and program.seats_left > 0:
                program.seats_left -= 1
        except Exception:
            pass

    student_obj = Student.query.filter_by(user_id=current_user.id).first() if (current_user and current_user.is_authenticated) else None
    if not student_obj:
        student_obj = Student.query.first()

    if student_obj:
        try:
            call_req = CallRequest(
                student_id=student_obj.student_id,
                created_by_user_id=current_user.id if (current_user and current_user.is_authenticated) else student_obj.student_id,
                message=f"Заявка на программу '{program.title if program else 'Общая подготовка'}'. Имя: {student_name}, Тел: {phone}. {notes}",
                status='new'
            )
            db.session.add(call_req)
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error creating CallRequest in mentor enroll: {e}")

    return jsonify({
        'status': 'success',
        'message': f'Заявка успешно отправлена! Преподаватель свяжется с вами по номеру {phone}.'
    })


# =========================================================================
# DEV ROLE SWITCHER & IMPERSONATION API
# =========================================================================
def _synthetic_role_switch_enabled():
    """Allow role switching only in isolated tests or a verified synthetic AI Lab DB."""
    if current_app.config.get('TESTING'):
        return True
    try:
        from app.ai_lab.database_safety import has_verified_safe_ai_lab_db
        from app.ai_lab.provider import is_local_ai_lab_enabled

        return has_verified_safe_ai_lab_db() and is_local_ai_lab_enabled()
    except Exception:
        return False


def _synthetic_student_user_ids():
    configured = current_app.config.get('AI_LAB_PLATFORM_TEST_USER_IDS')
    if configured is None:
        configured = os.environ.get('AI_LAB_PLATFORM_TEST_USER_IDS', '')
    values = configured if isinstance(configured, (list, tuple, set)) else str(configured or '').split(',')
    result = set()
    for value in values:
        try:
            user_id = int(str(value).strip())
        except (TypeError, ValueError):
            continue
        if user_id > 0:
            result.add(user_id)
    return result


def _safe_synthetic_student_user(user):
    """Only allow a linked, active demo learner from the verified synthetic DB."""
    if (
        not user
        or not user.is_active
        or (user.role or '').lower() != 'student'
        or not (user.username or '').startswith(('demo_', 'synthetic_'))
    ):
        return False
    if not current_app.config.get('TESTING') and (
        not _synthetic_role_switch_enabled() or int(user.id) not in _synthetic_student_user_ids()
    ):
        return False
    from app.models import Student

    return Student.query.filter_by(user_id=user.id).first() is not None


_CANONICAL_DEV_IMPERSONATION_USERS = {
    'creator', 'chief_admin', 'chief_admin_2', 'chief_admin_3',
    'demo_admin_1', 'demo_admin_2', 'demo_auditor',
    'qa_pool_teacher_1', 'demo_teacher_2', 'demo_teacher_3',
    'demo_tutor_1', 'demo_tutor_2', 'demo_tutor_3',
    'demo_student_1', 'demo_student_2', 'demo_student_3',
    'demo_parent_1', 'demo_parent_2', 'demo_parent_3',
    'qa_pool_admin_2', 'qa_pool_chief_tester_2', 'qa_pool_chief_tester_3',
    'qa_pool_student_4', 'qa_pool_tester_2', 'qa_pool_tester_3',
}


def _require_dev_tools(*, administrator_only=False):
    """Require the explicit local gate and a real administrative actor."""
    if not _is_dev_impersonation_allowed():
        abort(403)

    actor_id = session.get('impersonator_id') if session.get('is_impersonating') else session.get('_user_id')
    parsed_actor_id = parse_login_session_user_id(actor_id)
    try:
        authenticated_user = db.session.get(User, parsed_actor_id) if parsed_actor_id is not None else None
    except (TypeError, ValueError):
        authenticated_user = None

    if not authenticated_user or not authenticated_user.is_active:
        abort(403)
    user_role = (authenticated_user.role or '').lower()
    if user_role not in {'creator', 'admin', 'chief_admin'}:
        abort(403)


@main_bp.route('/api/dev/users', methods=['GET'])
@main_bp.route('/sandbox/api/impersonate/users', methods=['GET'])
@main_bp.route('/api/impersonate/users', methods=['GET'])
def dev_get_users_api():
    """Отдаёт каноничный пул: по 3 профиля каждой роли и один creator."""
    _require_dev_tools()

    # В изолированном pytest схема создаётся уже после app bootstrap, поэтому
    # системная учётная запись creator должна быть добавлена только здесь.
    # Локальный и production-контуры не выполняют запись на GET.
    if current_app.config.get('TESTING') and User.query.filter_by(username='creator').first() is None:
        from app.utils.reserved_creator import ensure_reserved_creator
        ensure_reserved_creator()

    target_pool = [
        {'username': 'creator', 'role': 'creator', 'custom_status': 'Создатель платформы', 'email': 'creator@boostudy.ru'},
        {'username': 'chief_admin', 'role': 'chief_admin', 'custom_status': 'Главный администратор', 'email': 'chief_admin@boostudy.ru'},
        {'username': 'chief_admin_2', 'role': 'chief_admin', 'custom_status': 'Главный администратор 2', 'email': 'chief_admin2@boostudy.ru'},
        {'username': 'chief_admin_3', 'role': 'chief_admin', 'custom_status': 'Главный администратор 3', 'email': 'chief_admin3@boostudy.ru'},
        {'username': 'demo_admin_1', 'role': 'admin', 'custom_status': 'Администратор 1', 'email': 'demo_admin_1@boostudy.ru'},
        {'username': 'demo_admin_2', 'role': 'admin', 'custom_status': 'Администратор 2', 'email': 'demo_admin_2@boostudy.ru'},
        {'username': 'demo_auditor', 'role': 'admin', 'custom_status': 'Администратор аудита', 'email': 'auditor@boostudy.ru'},
        {'username': 'qa_pool_teacher_1', 'role': 'teacher', 'custom_status': 'Преподаватель информатики', 'email': 'teacher1@boostudy.ru'},
        {'username': 'demo_teacher_2', 'role': 'teacher', 'custom_status': 'Преподаватель математики', 'email': 'teacher2@boostudy.ru'},
        {'username': 'demo_teacher_3', 'role': 'teacher', 'custom_status': 'Преподаватель 3', 'email': 'teacher3@boostudy.ru'},
        {'username': 'demo_tutor_1', 'role': 'tutor', 'custom_status': 'Тьютор 1', 'email': 'tutor1@boostudy.ru'},
        {'username': 'demo_tutor_2', 'role': 'tutor', 'custom_status': 'Тьютор 2', 'email': 'tutor2@boostudy.ru'},
        {'username': 'demo_tutor_3', 'role': 'tutor', 'custom_status': 'Тьютор 3', 'email': 'tutor3@boostudy.ru'},
        {'username': 'demo_student_1', 'role': 'student', 'custom_status': 'Ученик · 11 класс', 'email': 'student1@boostudy.ru'},
        {'username': 'demo_student_2', 'role': 'student', 'custom_status': 'Ученик · 10 класс', 'email': 'student2@boostudy.ru'},
        {'username': 'demo_student_3', 'role': 'student', 'custom_status': 'Ученик · 9 класс', 'email': 'student3@boostudy.ru'},
        {'username': 'demo_parent_1', 'role': 'parent', 'custom_status': 'Родитель ученика 1', 'email': 'parent1@boostudy.ru'},
        {'username': 'demo_parent_2', 'role': 'parent', 'custom_status': 'Родитель ученика 2', 'email': 'parent2@boostudy.ru'},
        {'username': 'demo_parent_3', 'role': 'parent', 'custom_status': 'Родитель ученика 3', 'email': 'parent3@boostudy.ru'},
        {'username': 'qa_pool_admin_2', 'role': 'chief_tester', 'custom_status': 'Главный тестировщик 1', 'email': 'chief_tester@boostudy.ru'},
        {'username': 'qa_pool_chief_tester_2', 'role': 'chief_tester', 'custom_status': 'Главный тестировщик 2', 'email': 'chief_tester2@boostudy.ru'},
        {'username': 'qa_pool_chief_tester_3', 'role': 'chief_tester', 'custom_status': 'Главный тестировщик 3', 'email': 'chief_tester3@boostudy.ru'},
        {'username': 'qa_pool_student_4', 'role': 'tester', 'custom_status': 'Тестировщик 1', 'email': 'tester4@boostudy.ru'},
        {'username': 'qa_pool_tester_2', 'role': 'tester', 'custom_status': 'Тестировщик 2', 'email': 'tester2@boostudy.ru'},
        {'username': 'qa_pool_tester_3', 'role': 'tester', 'custom_status': 'Тестировщик 3', 'email': 'tester3@boostudy.ru'},
    ]

    # Pytest создаёт собственные изолированные роли. В остальных окружениях
    # переключатель показывает стабильный каноничный набор уже существующих
    # аккаунтов и никогда не создаёт пользователей по GET-запросу.
    if current_app.config.get('TESTING'):
        target_pool = [
            {
                'username': user.username,
                'role': user.role,
                'custom_status': getattr(user, 'custom_status', None) or '',
                'email': user.email,
            }
            for user in User.query.filter(User.is_active.is_(True)).order_by(User.id.asc()).limit(200).all()
        ]
    target_usernames = [t['username'] for t in target_pool]

    # Загружаем только реальные активные аккаунты в заданном порядке.
    canonical_users = User.query.filter(User.username.in_(target_usernames)).all()
    users_by_name = {u.username: u for u in canonical_users}

    users_list = []
    teachers_list = []
    for t in target_pool:
        uname = t['username']
        u = users_by_name.get(uname)
        if not u:
            continue
        display_name = getattr(u, 'full_name', None) or t['custom_status'] or u.username
        u_dict = {
            'id': u.id,
            'user_id': u.id,
            'username': u.username,
            'name': display_name,
            'raw_username': u.username,
            'email': u.email,
            'role': u.role,
            'custom_status': getattr(u, 'custom_status', t['custom_status']),
            'first_name': getattr(u, 'first_name', u.username) or u.username,
            'last_name': getattr(u, 'last_name', '') or '',
            'avatar': u.avatar_url or url_for('static', filename='images/default-avatar.svg')
        }
        users_list.append(u_dict)
        if u.role in ['tutor', 'teacher']:
            teachers_list.append(u_dict)

    current_payload = None
    if current_user and current_user.is_authenticated:
        c_name = getattr(current_user, 'full_name', None) or current_user.username or current_user.email
        current_payload = {
            'id': current_user.id,
            'username': c_name,
            'role': current_user.role,
            'avatar': current_user.avatar_url or url_for('static', filename='images/default-avatar.svg')
        }

    return jsonify({
        'status': 'success',
        'success': True,
        'current_user': current_payload,
        'is_impersonating': session.get('is_impersonating', False),
        'users': users_list,
        'data': users_list,
        'teachers': teachers_list,
    })


@main_bp.route('/api/dev/switch_role', methods=['POST'])
@main_bp.route('/sandbox/api/dev/switch_role', methods=['POST'])
def dev_switch_role_api():
    """API быстрой смены активной роли в сессии."""
    _require_dev_tools()
    data = request.json or request.form or {}
    new_role = (data.get('role') or 'student').strip().lower()
    if new_role not in {'creator', 'chief_admin', 'admin', 'teacher', 'tutor', 'student', 'parent', 'auditor'}:
        return jsonify({'success': False, 'error': 'Unknown role'}), 400
    session['sandbox_role'] = new_role
    session['dev_actor_id'] = str(current_user.get_id())
    return jsonify({
        'status': 'success',
        'role': new_role,
        'redirect_url': '/dashboard'
    })


@main_bp.route('/sandbox/impersonate/<target_identifier>', methods=['GET'])
@main_bp.route('/sandbox/impersonate/<int:user_id>', methods=['GET'])
@main_bp.route('/impersonate/<target_identifier>', methods=['GET'])
@main_bp.route('/impersonate/<int:user_id>', methods=['GET'])
def dev_impersonate_user(target_identifier=None, user_id=None):
    """Быстрый вход/переключение под выбранным пользователем."""
    _require_dev_tools()
    # This legacy shortcut has no reason/audit/expiry contract. Keep it confined
    # to isolated tests; local operator flows use the controlled admin route.
    if not current_app.config.get('TESTING'):
        abort(404)
    target = user_id if user_id is not None else target_identifier

    user = None
    if isinstance(target, int) or (isinstance(target, str) and target.isdigit()):
        user = db.session.get(User, int(target))
    
    if not user and target:
        user = User.query.filter_by(username=str(target)).first()

    if not user:
        abort(404)

    if session.get('impersonator_id'):
        abort(403)

    allowed_target_ids = current_app.config.get('QA_IMPERSONATION_TARGET_IDS', ())
    try:
        allowed_target_ids = {int(value) for value in allowed_target_ids}
    except (TypeError, ValueError):
        allowed_target_ids = set()
    target_role = (user.role or '').lower()
    allowed_target = (
        user.is_active
        and target_role in {'teacher', 'tutor', 'student', 'parent', 'tester', 'chief_tester'}
        and (current_app.config.get('TESTING') or user.id in allowed_target_ids)
    )
    if not allowed_target:
        abort(403)

    if 'impersonator_id' not in session:
        original_user_id = session.get('_user_id')
        parsed_original_user_id = parse_login_session_user_id(original_user_id)
        if parsed_original_user_id is not None:
            session['impersonator_id'] = parsed_original_user_id

    session['sandbox_role'] = user.role
    session['is_impersonating'] = True

    login_user(user, remember=False)
    session['dev_actor_id'] = str(user.get_id())
    flash(f"Вы вошли под пользователем {user.username} ({user.role})", "info")
    return redirect(url_for('main.dashboard'))


@main_bp.route('/sandbox/impersonate/revert', methods=['GET'])
def dev_revert_impersonation():
    """Сброс имперсонации к исходному пользователю или выход."""
    _require_dev_tools()
    if not current_app.config.get('TESTING'):
        abort(404)
    imp_id = session.get('impersonator_id')
    parsed_impersonator_id = parse_login_session_user_id(imp_id)
    if parsed_impersonator_id is not None:
        orig_user = db.session.get(User, parsed_impersonator_id)
        if orig_user and orig_user.is_active:
            login_user(orig_user, remember=False)
        else:
            logout_user()
    else:
        logout_user()
    session.pop('impersonator_id', None)
    session.pop('is_impersonating', None)
    session.pop('sandbox_role', None)
    session.pop('dev_actor_id', None)
    
    if current_user and current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    return redirect(url_for('auth.login'))




# =========================================================================
# РОДИТЕЛЬСКИЙ КАБИНЕТ V2 & API СВЯЗЫВАНИЯ УЧЕНИКОВ
# =========================================================================

@main_bp.route('/parents/dashboard', methods=['GET'])
@login_required
def parents_dashboard():
    """Дашборд родителя (BooStudy V2 Unified Shell, v3.44.0)"""
    active_role = get_active_role()
    if active_role not in ['parent', 'admin', 'creator', 'chief_admin']:
        flash('Доступ к кабинету родителя ограничен.', 'warning')
        return redirect(url_for('main.dashboard'))

    from datetime import timedelta
    from sqlalchemy.orm import joinedload
    from core.db_models import (
        Assignment,
        BalanceTransaction,
        GradebookEntry,
        Lesson,
        LessonOutcome,
        LessonRescheduleRequest,
        Student,
        Submission,
        moscow_now,
    )
    from app.models import LearningTrajectory, LearningItem, StudentSkill
    from app.parents.routes import (
        build_parent_children_context,
        classify_lesson_badge,
        compute_effective_balance,
        get_honest_upcoming_lessons,
        is_lesson_truly_live,
    )

    requested_sid = request.args.get('student_id', type=int)
    ctx = build_parent_children_context(current_user, requested_sid)
    parent_children = ctx['children']
    selected = ctx['selected']

    total_balance = sum(c['lessons_balance'] for c in parent_children if c['can_finance'])
    now_dt = moscow_now().replace(tzinfo=None)
    empty_bal = compute_effective_balance(None, None)

    selected_data = {
        'balance_info': selected['balance_info'] if selected else empty_bal,
        'balance': selected['balance_info']['effective_balance'] if selected else 0,
        'low_balance': selected['balance_info']['low_balance'] if selected else False,
        'active_sub': selected['balance_info']['active_sub'] if selected else None,
        'next_lesson': None,
        'next_lesson_is_live': False,
        'has_upcoming_lessons': False,
        'hw_active': 0,
        'hw_overdue': 0,
        'hw_graded': 0,
        'hw_total': 0,
        'hw_on_time_pct': None,
        'hw_attention_list': [],
        'hw_graded_list': [],
        'recent_submissions': [],
        'recent_grades': [],
        'completion_pct': 0,
        'completed_lessons': 0,
        'total_lessons': 0,
        'forecast_score': None,
        'target_score': None,
        'course_mastery': 0,
        'active_course': None,
        'course_cards': [],
        'recent_lessons': [],
        'upcoming_lessons': [],
        'family_comments': [],
        'recent_transactions': [],
        'reschedule_requests': [],
        'mentor': None,
    }

    if selected and selected['student']:
        st = selected['student']
        st_user = selected['user']

        mentor_id = getattr(st, 'mentor_id', None) or getattr(st, 'teacher_id', None)
        if mentor_id:
            selected_data['mentor'] = db.session.get(User, mentor_id)

        if selected['can_finance']:
            try:
                selected_data['recent_transactions'] = (
                    BalanceTransaction.query
                    .options(joinedload(BalanceTransaction.lesson))
                    .filter_by(student_id=st.student_id)
                    .order_by(BalanceTransaction.created_at.desc(), BalanceTransaction.id.desc())
                    .limit(5)
                    .all()
                )
            except Exception:
                db.session.rollback()

        if selected['can_schedule']:
            total_less = Lesson.query.filter_by(student_id=st.student_id).count()
            completed = Lesson.query.filter_by(student_id=st.student_id, status='completed').count()
            selected_data['total_lessons'] = total_less
            selected_data['completed_lessons'] = completed
            selected_data['completion_pct'] = int(round((completed / total_less) * 100)) if total_less > 0 else 0

            upcoming = get_honest_upcoming_lessons(st.student_id, now_dt, limit=5)
            selected_data['upcoming_lessons'] = upcoming
            selected_data['has_upcoming_lessons'] = len(upcoming) > 0
            if upcoming:
                selected_data['next_lesson'] = upcoming[0]
                selected_data['next_lesson_is_live'] = is_lesson_truly_live(upcoming[0], now_dt)

            past_lessons = (
                Lesson.query
                .filter(
                    Lesson.student_id == st.student_id,
                    Lesson.status.in_(['completed', 'cancelled', 'missed']),
                )
                .order_by(Lesson.lesson_date.desc().nullslast())
                .limit(5)
                .all()
            )
            lesson_ids = [l.lesson_id for l in past_lessons]
            outcomes_by_lesson = {}
            if lesson_ids:
                try:
                    for oc in LessonOutcome.query.filter(LessonOutcome.lesson_id.in_(lesson_ids)).all():
                        outcomes_by_lesson[oc.lesson_id] = {
                            'covered': oc.covered,
                            'mastery': oc.mastery,
                            'next_action': oc.next_action,
                            'homework_assigned': oc.homework_assigned,
                        }
                except Exception:
                    db.session.rollback()
            selected_data['recent_lessons'] = [
                {'lesson': l, 'badge': classify_lesson_badge(l, now_dt), 'outcome': outcomes_by_lesson.get(l.lesson_id)}
                for l in past_lessons
            ]

            try:
                selected_data['reschedule_requests'] = (
                    LessonRescheduleRequest.query
                    .options(joinedload(LessonRescheduleRequest.lesson))
                    .filter_by(student_id=st.student_id)
                    .order_by(LessonRescheduleRequest.created_at.desc())
                    .limit(4)
                    .all()
                )
            except Exception:
                db.session.rollback()

        try:
            from core.db_models import CallRequest
            from app.main.requests_inbox import serialize_call_request
            parent_calls = (
                CallRequest.query
                .options(joinedload(CallRequest.student), joinedload(CallRequest.resolver))
                .filter(
                    CallRequest.student_id == st.student_id,
                    CallRequest.created_by_user_id == current_user.id,
                )
                .order_by(CallRequest.created_at.desc(), CallRequest.id.desc())
                .limit(5)
                .all()
            )
            selected_data['call_requests'] = [serialize_call_request(r) for r in parent_calls]
        except Exception:
            selected_data['call_requests'] = []
            db.session.rollback()

        if selected['can_learning']:
            try:
                all_subs = (
                    Submission.query
                    .join(Assignment, Assignment.assignment_id == Submission.assignment_id)
                    .options(
                        joinedload(Submission.assignment).joinedload(Assignment.tasks),
                        joinedload(Submission.answers),
                    )
                    .filter(
                        Submission.student_id == st.student_id,
                        Assignment.is_active == True,  # noqa: E712
                        func.upper(func.coalesce(Submission.status, '')) != 'REVOKED',
                    )
                    .order_by(Submission.assigned_at.desc())
                    .all()
                )
                active_cnt = 0
                overdue_cnt = 0
                graded_cnt = 0
                submitted_total = 0
                submitted_on_time = 0
                attention_list = []
                graded_list = []
                for sub in all_subs:
                    st_up = (sub.status or '').upper()
                    dl = sub.assignment.deadline if sub.assignment else None
                    dl_naive = dl.replace(tzinfo=None) if dl and getattr(dl, 'tzinfo', None) else dl
                    is_ov = bool(dl_naive and dl_naive < now_dt and st_up in {'ASSIGNED', 'IN_PROGRESS', 'RETURNED', 'NEEDS_REVISION'})
                    total_t = len(sub.assignment.tasks or []) if sub.assignment else 0
                    done_t = sum(
                        1 for a in (sub.answers or [])
                        if (a.value or '').strip() or (a.student_code or '').strip() or a.is_correct is not None
                    )
                    pct_t = int(round((done_t / total_t) * 100)) if total_t > 0 else (100 if st_up == 'GRADED' else 0)
                    row_obj = {'sub': sub, 'is_overdue': is_ov, 'done_tasks': done_t, 'total_tasks': total_t, 'progress_pct': pct_t}
                    if st_up in {'ASSIGNED', 'IN_PROGRESS', 'RETURNED', 'NEEDS_REVISION'}:
                        active_cnt += 1
                        if is_ov:
                            overdue_cnt += 1
                        if len(attention_list) < 6:
                            attention_list.append(row_obj)
                    elif st_up in {'SUBMITTED', 'GRADED', 'NEEDS_MANUAL_REVIEW'}:
                        submitted_total += 1
                        if not getattr(sub, 'is_late', False):
                            submitted_on_time += 1
                        if st_up == 'GRADED':
                            graded_cnt += 1
                            if len(graded_list) < 6:
                                graded_list.append(row_obj)
                        elif len(attention_list) < 6:
                            attention_list.append(row_obj)
                selected_data['hw_active'] = active_cnt
                selected_data['hw_overdue'] = overdue_cnt
                selected_data['hw_graded'] = graded_cnt
                selected_data['hw_total'] = len(all_subs)
                selected_data['hw_on_time_pct'] = (
                    int(round((submitted_on_time / submitted_total) * 100)) if submitted_total > 0 else None
                )
                selected_data['hw_attention_list'] = attention_list
                selected_data['hw_graded_list'] = graded_list
                selected_data['recent_submissions'] = all_subs[:6]
            except Exception as exc:
                logger.warning('Parent dashboard submissions error: %s', exc)
                db.session.rollback()

            try:
                selected_data['recent_grades'] = (
                    GradebookEntry.query
                    .filter_by(student_id=st.student_id)
                    .order_by(GradebookEntry.created_at.desc())
                    .limit(4)
                    .all()
                )
            except Exception:
                db.session.rollback()

            try:
                active_courses = (
                    LearningTrajectory.query
                    .filter_by(student_id=st.student_id, status='active')
                    .order_by(LearningTrajectory.updated_at.desc())
                    .all()
                )
                selected_data['active_course'] = active_courses[0] if active_courses else None
                selected_data['target_score'] = st.target_score or (
                    active_courses[0].target_score if active_courses else None
                )
                if active_courses and active_courses[0].current_forecast is not None:
                    selected_data['forecast_score'] = active_courses[0].current_forecast
                course_cards = []
                for course_row in active_courses:
                    course_items = LearningItem.query.filter_by(course_id=course_row.course_id).all()
                    skill_ids = [item.skill_id for item in course_items if item.skill_id]
                    skill_rows = (
                        StudentSkill.query.filter(
                            StudentSkill.student_id == st.student_id,
                            StudentSkill.skill_id.in_(skill_ids),
                        ).all()
                        if skill_ids else []
                    )
                    mastery = round(sum(int(row.mastery_percent or 0) for row in skill_rows) / max(len(skill_ids), 1)) if skill_ids else 0
                    course_cards.append({'course': course_row, 'mastery': mastery})
                selected_data['course_cards'] = course_cards
                if course_cards:
                    selected_data['course_mastery'] = course_cards[0]['mastery']
                if selected_data['forecast_score'] is None:
                    try:
                        from app.analytics.engine import AnalyticsEngine
                        pred = AnalyticsEngine.predict_exam_score(st_user.id)
                        if pred and pred > 0:
                            selected_data['forecast_score'] = round(float(pred))
                    except Exception:
                        pass
            except Exception as exc:
                logger.warning('Parent dashboard trajectory error: %s', exc)
                db.session.rollback()

            try:
                from app.family_comments import FamilyLearningComment, _record as _flc_record
                flc_rows = (
                    FamilyLearningComment.query
                    .filter(
                        FamilyLearningComment.student_id == st.student_id,
                        FamilyLearningComment.revoked_at.is_(None),
                    )
                    .order_by(FamilyLearningComment.created_at.desc())
                    .limit(5)
                    .all()
                )
                selected_data['family_comments'] = [_flc_record(r) for r in flc_rows]
            except Exception:
                db.session.rollback()

    # Unified activity feed (comments + balance movements + recent lessons) so right column is lively, never 3 empty boxes
    activity_feed = []
    for c in selected_data.get('family_comments') or []:
        activity_feed.append({
            'kind': 'comment',
            'title': c.get('author_name') or 'Преподаватель',
            'body': c.get('body') or '',
            'date_str': (c.get('created_at') or '')[:10],
            'tone': 'info',
            'icon': 'ph-chat-centered-text',
        })
    for tx in selected_data.get('recent_transactions') or []:
        activity_feed.append({
            'kind': 'balance',
            'title': tx.reason or 'Изменение баланса',
            'body': f"{'+' if tx.delta > 0 else ''}{tx.delta} занят. (остаток: {tx.balance_after})",
            'date_str': tx.created_at.strftime('%Y-%m-%d') if tx.created_at else '',
            'tone': 'success' if tx.delta > 0 else 'muted',
            'icon': 'ph-arrow-down-left' if tx.delta > 0 else 'ph-arrow-up-right',
        })
    for lr in (selected_data.get('recent_lessons') or [])[:3]:
        lobj = lr['lesson']
        b = lr['badge']
        activity_feed.append({
            'kind': 'lesson',
            'title': lobj.topic or f'Урок #{lobj.lesson_id}',
            'body': f"{b['label']} · {int(lobj.duration or 60)} мин",
            'date_str': lobj.lesson_date.strftime('%Y-%m-%d') if lobj.lesson_date else '',
            'tone': b['tone'],
            'icon': 'ph-chalkboard-teacher',
        })
    activity_feed.sort(key=lambda x: x.get('date_str') or '', reverse=True)
    selected_data['activity_feed'] = activity_feed[:6]

    if selected_data.get('forecast_score') is not None and selected_data.get('target_score'):
        readiness_pct = max(0, min(100, int(round((float(selected_data['forecast_score']) / float(selected_data['target_score'])) * 100))))
    elif selected_data.get('course_mastery'):
        readiness_pct = max(0, min(100, int(selected_data['course_mastery'])))
    else:
        readiness_pct = max(0, min(100, int(selected_data.get('completion_pct') or 0)))
    selected_data['readiness_pct'] = readiness_pct

    return render_template(
        'sandbox/parents_dashboard.html',
        parent_children=parent_children,
        selected_child=selected,
        selected_data=selected_data,
        total_balance=total_balance,
    )


@main_bp.route('/api/parent/link_child', methods=['POST'])
@login_required
def api_parent_link_child():
    """API привязки профиля ребёнка СТРОГО по уникальному коду parent_link_code (только для роли parent)."""
    if not current_user.is_parent():
        return jsonify({'success': False, 'message': 'Привязка ребёнка доступна только для аккаунта родителя.'}), 403

    data = request.get_json(silent=True) or request.form or {}
    raw_code = (data.get('student_code_or_email') or data.get('parent_link_code') or '').strip()

    if not raw_code:
        return jsonify({'success': False, 'message': 'Введите уникальный код привязки из профиля ученика.'}), 400

    # Strict security: auto-confirm ONLY via exact non-empty parent_link_code, never by arbitrary email/username
    if '@' in raw_code:
        return jsonify({
            'success': False,
            'message': 'Привязка по E-mail отключена из соображений безопасности. Попросите ребёнка скопировать код привязки в его профиле или запросите приглашение у преподавателя.',
        }), 400

    student = User.query.filter(
        User.parent_link_code.isnot(None),
        func.upper(User.parent_link_code) == raw_code.upper(),
    ).first()

    if not student or not student.is_student():
        return jsonify({
            'success': False,
            'message': 'Код привязки не найден. Проверьте код в личном кабинете ученика на странице «Профиль».',
        }), 400

    if student.id == current_user.id:
        return jsonify({'success': False, 'message': 'Нельзя привязать собственный аккаунт в качестве ребёнка.'}), 400

    from core.db_models import FamilyTie
    existing_tie = FamilyTie.query.filter_by(parent_id=current_user.id, student_id=student.id).first()
    if existing_tie:
        return jsonify({'success': False, 'message': 'Профиль этого ребёнка уже привязан к вашему аккаунту.'}), 400

    new_tie = FamilyTie(
        parent_id=current_user.id,
        student_id=student.id,
        is_confirmed=True,
        access_level='full',
    )
    db.session.add(new_tie)
    try:
        from app.realtime.events import emit_family_event
        emit_family_event(
            'family.tie_created',
            parent_id=current_user.id,
            student_user_id=student.id,
            student_name=student.full_name or student.username,
            actor_id=current_user.id,
        )
    except Exception:
        pass
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error creating FamilyTie: {e}")
        return jsonify({'success': False, 'message': 'Ошибка сохранения привязки в БД.'}), 500

    return jsonify({
        'success': True,
        'message': 'Профиль ребёнка успешно привязан!',
        'student': {
            'id': student.id,
            'name': student.full_name or student.username,
            'email': student.email or '',
        },
    }), 200


@main_bp.route('/api/parent/unlink_child/<int:student_id>', methods=['DELETE', 'POST'])
@login_required
def api_parent_unlink_child(student_id):
    """API отвязки профиля ребёнка от аккаунта родителя."""
    if not current_user.is_parent():
        return jsonify({'success': False, 'message': 'Действие доступно только родителю.'}), 403
    from core.db_models import FamilyTie
    tie = FamilyTie.query.filter_by(parent_id=current_user.id, student_id=student_id).first()
    if not tie:
        return jsonify({'success': False, 'message': 'Связь с указанным учеником не найдена.'}), 404

    db.session.delete(tie)
    try:
        from app.realtime.events import emit_family_event
        _stu_u = User.query.get(student_id)
        emit_family_event(
            'family.tie_removed',
            parent_id=current_user.id,
            student_user_id=student_id,
            student_name=(_stu_u.full_name or _stu_u.username) if _stu_u else '',
            actor_id=current_user.id,
        )
    except Exception:
        pass
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error deleting FamilyTie: {e}")
        return jsonify({'success': False, 'message': 'Ошибка удаления привязки.'}), 500

    return jsonify({'success': True, 'message': 'Профиль ребёнка успешно отвязан.'}), 200


@main_bp.route('/parents/schedule', methods=['GET'])
@main_bp.route('/parent/schedule', methods=['GET'])
@login_required
def parents_schedule():
    """Чистый родительский экран: Неделя (уроки + дедлайны ДЗ) и Список/История уроков."""
    active_role = get_active_role()
    if active_role not in ['parent', 'admin', 'creator', 'chief_admin']:
        flash('Доступ к расписанию родителя ограничен.', 'warning')
        return redirect(url_for('main.dashboard'))

    import json
    from datetime import timedelta
    from sqlalchemy.orm import joinedload
    from core.db_models import Assignment, Lesson, LessonOutcome, LessonRescheduleRequest, Submission, moscow_now
    from app.parents.routes import (
        build_parent_children_context,
        classify_lesson_badge,
        get_honest_upcoming_lessons,
    )

    requested_sid = request.args.get('student_id', type=int)
    view_mode = (request.args.get('view') or 'week').strip().lower()
    if view_mode not in {'week', 'history'}:
        view_mode = 'week'
    week_offset = max(-26, min(26, request.args.get('week', 0, type=int) or 0))

    ctx = build_parent_children_context(current_user, requested_sid)
    selected = ctx['selected']

    if selected and current_user.is_parent() and not selected['can_schedule']:
        abort(403)

    now_dt = moscow_now().replace(tzinfo=None)
    today = now_dt.date()
    monday = today - timedelta(days=today.weekday()) + timedelta(weeks=week_offset)
    sunday = monday + timedelta(days=6)
    ru_days = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
    ru_months = ['', 'янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек']
    week_label = f'{monday.day} {ru_months[monday.month]} — {sunday.day} {ru_months[sunday.month]} {sunday.year}'

    week_days = []
    for i in range(7):
        d = monday + timedelta(days=i)
        week_days.append({
            'iso': d.isoformat(),
            'day_name': ru_days[i],
            'day_num': d.day,
            'month_short': ru_months[d.month],
            'is_today': d == today,
            'lessons': [],
            'deadlines': [],
        })
    days_by_iso = {wd['iso']: wd for wd in week_days}

    upcoming_lessons = []
    past_lessons = []
    reschedule_requests = []
    attendance_stats = {'completed': 0, 'late': 0, 'missed': 0, 'cancelled': 0}
    lessons_detail_map = {}

    if selected and selected['student']:
        st = selected['student']
        upcoming_lessons = get_honest_upcoming_lessons(st.student_id, now_dt, limit=20)
        upcoming_ids = {l.lesson_id for l in upcoming_lessons}

        all_lessons = (
            Lesson.query
            .filter_by(student_id=st.student_id)
            .order_by(Lesson.lesson_date.desc().nullslast())
            .limit(120)
            .all()
        )
        lids = [l.lesson_id for l in all_lessons]
        outcomes_map = {}
        comments_by_lesson = {}
        if lids:
            try:
                for oc in LessonOutcome.query.filter(LessonOutcome.lesson_id.in_(lids)).all():
                    outcomes_map[oc.lesson_id] = {
                        'covered': oc.covered or '',
                        'mastery': oc.mastery or '',
                        'next_action': oc.next_action or '',
                        'homework_assigned': bool(oc.homework_assigned),
                    }
            except Exception:
                db.session.rollback()
            try:
                from app.family_comments import FamilyLearningComment
                flc_rows = (
                    FamilyLearningComment.query
                    .filter(
                        FamilyLearningComment.student_id == st.student_id,
                        FamilyLearningComment.lesson_id.in_(lids),
                        FamilyLearningComment.revoked_at.is_(None),
                    )
                    .order_by(FamilyLearningComment.created_at.desc())
                    .all()
                )
                for c in flc_rows:
                    if c.lesson_id and c.lesson_id not in comments_by_lesson:
                        comments_by_lesson[c.lesson_id] = c.body
            except Exception:
                db.session.rollback()

        for l in all_lessons:
            badge = classify_lesson_badge(l, now_dt)
            if badge['key'] == 'completed':
                attendance_stats['completed'] += 1
            elif badge['key'] == 'late':
                attendance_stats['late'] += 1
            elif badge['key'] == 'missed':
                attendance_stats['missed'] += 1
            elif badge['key'] == 'cancelled':
                attendance_stats['cancelled'] += 1

            ld = l.lesson_date.replace(tzinfo=None) if l.lesson_date and getattr(l.lesson_date, 'tzinfo', None) else l.lesson_date
            can_reschedule = l.lesson_id in upcoming_ids and badge['key'] in {'planned', 'live'}
            detail = {
                'lesson_id': l.lesson_id,
                'topic': l.topic or f'Урок #{l.lesson_id}',
                'subject': l.subject or selected['category'],
                'date_label': ld.strftime('%d.%m.%Y %H:%M') if ld else 'Дата уточняется',
                'time_label': ld.strftime('%H:%M') if ld else '—',
                'duration': int(l.duration or 60),
                'badge': badge,
                'can_reschedule': can_reschedule,
                'outcome': outcomes_map.get(l.lesson_id),
                'family_comment': comments_by_lesson.get(l.lesson_id) or '',
            }
            lessons_detail_map[str(l.lesson_id)] = detail

            if ld and ld.date().isoformat() in days_by_iso:
                days_by_iso[ld.date().isoformat()]['lessons'].append(detail)

            if l.lesson_id not in upcoming_ids and len(past_lessons) < 40:
                past_lessons.append({'lesson': l, 'badge': badge, 'outcome': outcomes_map.get(l.lesson_id), 'detail': detail})

        # Sort each day's lessons chronologically
        for wd in week_days:
            wd['lessons'].sort(key=lambda x: x['time_label'])

        # Add HW deadlines for the selected week (if parent has learning access)
        if selected['can_learning']:
            try:
                week_start_dt = datetime.combine(monday, datetime.min.time())
                week_end_dt = datetime.combine(sunday, datetime.max.time())
                dl_subs = (
                    Submission.query
                    .join(Assignment, Assignment.assignment_id == Submission.assignment_id)
                    .options(joinedload(Submission.assignment))
                    .filter(
                        Submission.student_id == st.student_id,
                        Assignment.is_active == True,  # noqa: E712
                        Assignment.deadline.isnot(None),
                        Assignment.deadline >= week_start_dt,
                        Assignment.deadline <= week_end_dt,
                    )
                    .all()
                )
                for s in dl_subs:
                    dl = s.assignment.deadline
                    dl_n = dl.replace(tzinfo=None) if dl and getattr(dl, 'tzinfo', None) else dl
                    if dl_n and dl_n.date().isoformat() in days_by_iso:
                        days_by_iso[dl_n.date().isoformat()]['deadlines'].append({
                            'submission_id': s.submission_id,
                            'title': s.assignment.title or 'Домашнее задание',
                            'time': dl_n.strftime('%H:%M'),
                            'status': (s.status or '').upper(),
                            'url': url_for('assignments.submission_view', submission_id=s.submission_id),
                        })
            except Exception:
                db.session.rollback()

        try:
            reschedule_requests = (
                LessonRescheduleRequest.query
                .options(joinedload(LessonRescheduleRequest.lesson))
                .filter_by(student_id=st.student_id)
                .order_by(LessonRescheduleRequest.created_at.desc())
                .limit(20)
                .all()
            )
        except Exception:
            db.session.rollback()

    return render_template(
        'sandbox/parents_schedule.html',
        parent_children=ctx['children'],
        selected_child=selected,
        view_mode=view_mode,
        week_offset=week_offset,
        week_label=week_label,
        week_days=week_days,
        upcoming_lessons=[lessons_detail_map[str(l.lesson_id)] for l in upcoming_lessons if str(l.lesson_id) in lessons_detail_map],
        past_lessons=past_lessons,
        attendance_stats=attendance_stats,
        reschedule_requests=reschedule_requests,
        lessons_detail_json=json.dumps(lessons_detail_map, ensure_ascii=False),
    )


@main_bp.route('/parents/faq', methods=['GET'])
@main_bp.route('/parent/faq', methods=['GET'])
@login_required
def parents_faq():
    """Раздел FAQ родительского кабинета"""
    active_role = get_active_role()
    if active_role not in ['parent', 'admin', 'creator', 'chief_admin']:
        flash('Доступ к разделу FAQ родителя ограничен.', 'warning')
        return redirect(url_for('main.dashboard'))

    from app.parents.routes import build_parent_children_context
    ctx = build_parent_children_context(current_user, request.args.get('student_id', type=int))
    return render_template(
        'sandbox/parents_faq.html',
        parent_children=ctx['children'],
        selected_child=ctx['selected'],
    )


def get_student_achievements(target_user, student_obj):
    """Return only achievements backed by the live achievement registry."""
    from app.utils.achievement_service import build_student_achievement_catalog
    return build_student_achievement_catalog(student_obj)


def _get_student_achievements_legacy(target_user, student_obj):
    """Возвращает список ачивок с реальным прогрессом для профиля ученика."""
    from core.db_models import UserAchievement, Submission
    
    unlocked_keys = set()
    unlocked_dates = {}
    if student_obj:
        user_ach_list = UserAchievement.query.filter_by(student_id=student_obj.student_id).all()
        for ua in user_ach_list:
            unlocked_keys.add(ua.achievement_key)
            unlocked_dates[ua.achievement_key] = ua.unlocked_at.strftime('%d.%m.%Y')

    solved_count = 0
    hw_done_pct = 0
    streak_days = int(getattr(student_obj, 'streak_days', 0) or 0) if student_obj else 0
    completed_count = 0
    best_exam_score = 0

    if student_obj:
        submissions = Submission.query.filter_by(student_id=student_obj.student_id).all()
        completed = [
            sub for sub in submissions
            if (sub.status or '').upper() in {'SUBMITTED', 'NEEDS_MANUAL_REVIEW', 'GRADED'}
        ]
        solved_count = sum(len(sub.answers or []) for sub in completed)
        completed_count = len(completed)
        hw_total = len(submissions)
        hw_completed = sum(1 for sub in completed if not sub.is_late)
        best_exam_score = max((int(sub.percentage or 0) for sub in completed), default=0)
        if hw_total > 0:
            hw_done_pct = int(round((hw_completed / hw_total) * 100))

    catalog = [
        {
            'key': 'streak_5',
            'title': '🔥 5 Дней подряд',
            'desc': 'Серия активного решения задач без пропусков',
            'condition': 'Заходить и решать задачи 5 дней подряд',
            'icon': 'ph-fire',
            'xp': 100,
            'unlocked': ('streak_5' in unlocked_keys or streak_days >= 5),
            'progress': f'{min(streak_days, 5)}/5 дней',
            'date': unlocked_dates.get('streak_5')
        },
        {
            'key': 'trainer_master',
            'title': '⚡ Мастер Алгоритмов',
            'desc': 'Решено 100+ практических задач КЕГЭ в умном тренажёре',
            'condition': 'Решить 100 задач в тренажере',
            'icon': 'ph-code-block',
            'xp': 250,
            'unlocked': ('trainer_master' in unlocked_keys or solved_count >= 100),
            'progress': f'{solved_count}/100 задач',
            'date': unlocked_dates.get('trainer_master')
        },
        {
            'key': 'hw_sniper',
            'title': '🎯 Снайпер КЕГЭ',
            'desc': '90%+ домашних заданий сдано вовремя без задержек',
            'condition': 'Поддерживать сдачу ДЗ выше 90%',
            'icon': 'ph-target',
            'xp': 200,
            'unlocked': ('hw_sniper' in unlocked_keys or hw_done_pct >= 90),
            'progress': f'{hw_done_pct}% в срок',
            'date': unlocked_dates.get('hw_sniper')
        },
        {
            'key': 'top_league',
            'title': '🏆 Топ-10 Лиги',
            'desc': 'Вход в ТОП-10 лиги учеников месяца по заработанному XP',
            'condition': 'Занять место в TOP-10 рейтинга',
            'icon': 'ph-trophy',
            'xp': 300,
            'unlocked': 'top_league' in unlocked_keys,
            'progress': 'Нет данных рейтинга',
            'date': unlocked_dates.get('top_league')
        },
        {
            'key': 'trial_pro',
            'title': '📊 Мастер Пробников',
            'desc': 'Сдан официальный пробный вариант КЕГЭ на 85+ баллов',
            'condition': 'Набрать 85+ баллов на виртуальном КЕГЭ',
            'icon': 'ph-chart-bar',
            'xp': 500,
            'unlocked': ('trial_pro' in unlocked_keys),
            'progress': f'{best_exam_score}/85 баллов',
            'date': unlocked_dates.get('trial_pro', None)
        },
        {
            'key': 'first_step',
            'title': '🚀 Первый шаг',
            'desc': 'Успешно отправлено первое решение домашней работы',
            'condition': 'Сдать первую домашку',
            'icon': 'ph-rocket-launch',
            'xp': 50,
            'unlocked': ('first_step' in unlocked_keys or completed_count > 0),
            'progress': f'{min(completed_count, 1)}/1 ДЗ',
            'date': unlocked_dates.get('first_step')
        }
    ]
    return catalog


@main_bp.route('/api/profile/edit', methods=['POST'])
@main_bp.route('/api/student/profile/update', methods=['POST'])
@main_bp.route('/api/user/profile/update', methods=['POST'])
@login_required
def api_profile_edit():
    """API сохранения изменений в профиле пользователя (BooStudy V2)"""
    data = request.form if request.form else (request.get_json(silent=True) or {})
    
    target_user_id = data.get('target_user_id') or data.get('user_id')
    user_to_update = current_user
    is_staff = (
        current_user.is_admin()
        or current_user.is_creator()
        or current_user.is_tutor()
        or current_user.role in ('admin', 'creator', 'teacher', 'tutor')
    )
    if is_staff and target_user_id:
        try:
            u = User.query.get(int(target_user_id))
            if u:
                user_to_update = u
        except (ValueError, TypeError):
            pass

    full_name = data.get('full_name') or data.get('display_name') or data.get('username')
    if full_name and full_name.strip():
        clean_name = full_name.strip()
        user_to_update.full_name = clean_name
        from core.db_models import UserProfile
        if not user_to_update.profile:
            prof = UserProfile(
                user_id=user_to_update.id,
                timezone=(user_to_update.timezone_iana or 'Europe/Moscow')[:50],
            )
            db.session.add(prof)
            db.session.flush()
            user_to_update.profile = prof
        parts = clean_name.split(None, 1)
        user_to_update.profile.first_name = parts[0][:100]
        user_to_update.profile.last_name = (parts[1][:100] if len(parts) > 1 else None)

    from werkzeug.utils import secure_filename
    import time

    allowed_profile_image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}

    avatar_file = request.files.get('avatar_file')
    if avatar_file and avatar_file.filename:
        filename = secure_filename(avatar_file.filename)
        ext = os.path.splitext(filename)[1].lower()
        if ext not in allowed_profile_image_extensions:
            return jsonify({'status': 'error', 'success': False, 'message': 'Аватар: поддерживаются JPG, PNG, GIF и WebP.'}), 400
        app_root = os.path.dirname(current_app.root_path)
        upload_folder = current_app.config.get('AVATAR_UPLOAD_ROOT') or os.path.join(app_root, 'uploads', 'avatars')
        os.makedirs(upload_folder, exist_ok=True)
        unique_filename = f"avatar_{user_to_update.id}_{time.time_ns()}{ext}"
        avatar_path = os.path.join(upload_folder, unique_filename)
        avatar_file.save(avatar_path)
        user_to_update.avatar_url = f"/avatars/{unique_filename}"
        if user_to_update.profile:
            user_to_update.profile.avatar_url = user_to_update.avatar_url
    else:
        avatar_url = (data.get('avatar_url') or '').strip()
        if avatar_url and avatar_url != url_for('static', filename='images/default-avatar.svg'):
            user_to_update.avatar_url = avatar_url

    cover_file = request.files.get('cover_file')
    if cover_file and cover_file.filename:
        filename = secure_filename(cover_file.filename)
        ext = os.path.splitext(filename)[1].lower()
        if ext not in allowed_profile_image_extensions:
            return jsonify({'status': 'error', 'success': False, 'message': 'Обложка: поддерживаются JPG, PNG, GIF и WebP.'}), 400
        app_root = os.path.dirname(current_app.root_path)
        upload_folder = current_app.config.get('COVER_UPLOAD_ROOT') or os.path.join(app_root, 'uploads', 'covers')
        os.makedirs(upload_folder, exist_ok=True)
        unique_filename = f"cover_{user_to_update.id}_{time.time_ns()}{ext}"
        cover_path = os.path.join(upload_folder, unique_filename)
        cover_file.save(cover_path)
        user_to_update.cover_url = f"/covers/{unique_filename}"
        if user_to_update.profile:
            user_to_update.profile.cover_url = user_to_update.cover_url
    else:
        cover_url = data.get('cover_url')
        if cover_url is not None and cover_url.strip():
            user_to_update.cover_url = cover_url.strip()

    about_me = data.get('about_me') or data.get('bio')
    if about_me is not None:
        user_to_update.about_me = about_me.strip()

    timezone_mode = (data.get('timezone_mode') or '').strip().lower()
    timezone_iana = (data.get('timezone_iana') or data.get('timezone') or '').strip()
    from app.utils.timezone import is_valid_timezone, canonical_timezone_name
    if timezone_iana:
        if not is_valid_timezone(timezone_iana):
            return jsonify({'status': 'error', 'success': False, 'message': 'Укажите корректный часовой пояс IANA.', 'error': 'Некорректный часовой пояс'}), 400
        norm_tz = canonical_timezone_name(timezone_iana)
        user_to_update.timezone_iana = norm_tz[:64]
        user_to_update.timezone_mode = 'manual' if timezone_mode != 'auto' else 'auto'
        if user_to_update.profile:
            user_to_update.profile.timezone = norm_tz[:50]
    elif timezone_mode == 'auto':
        user_to_update.timezone_mode = 'auto'

    telegram_link = data.get('telegram_link') or data.get('telegram_username')
    if telegram_link is not None:
        clean_tg = telegram_link.strip().lstrip('@')
        user_to_update.telegram_link = telegram_link.strip()

    password = data.get('password')
    if password and len(password.strip()) >= 4:
        from werkzeug.security import generate_password_hash
        user_to_update.password_hash = generate_password_hash(password.strip())

    from core.db_models import Student
    student_obj = Student.query.filter_by(user_id=user_to_update.id).first()
    if student_obj:
        if full_name and full_name.strip():
            student_obj.name = full_name.strip()
        if telegram_link is not None:
            clean_tg = telegram_link.strip().lstrip('@')
            student_obj.telegram_username = clean_tg
            student_obj.telegram = clean_tg
        goal_text = data.get('goal_text') or data.get('goal')
        if goal_text is not None:
            student_obj.goal_text = goal_text.strip()
        target_score_raw = data.get('target_score')
        if target_score_raw is not None:
            try:
                student_obj.target_score = max(0, min(100, int(target_score_raw)))
            except (ValueError, TypeError):
                pass
        school_class_raw = data.get('school_class') or data.get('grade')
        if school_class_raw is not None:
            val = str(school_class_raw).strip().lower()
            if val in ('university', 'вуз', 'университет'):
                student_obj.school_class = 12
                student_obj.category = 'Университет'
            elif val.isdigit() and int(val) in (9, 10, 11):
                student_obj.school_class = int(val)
                student_obj.category = f"{val} Класс"
            elif val in ('', '0', 'none'):
                student_obj.school_class = None
                student_obj.category = None

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error updating profile: {e}")
        return jsonify({'status': 'error', 'success': False, 'message': 'Ошибка сохранения профиля.'}), 500

    if student_obj:
        from app.utils.achievement_service import process_achievement_event
        if avatar_file or (data.get('avatar_url') and data.get('avatar_url') != url_for('static', filename='images/default-avatar.svg')):
            process_achievement_event(student_obj, 'profile_avatar_set')
        if data.get('about_me') or data.get('custom_status'):
            process_achievement_event(student_obj, 'profile_bio_set')

    from app.utils.datetime_utc import effective_timezone_name
    return jsonify({
        'status': 'ok',
        'success': True,
        'effective': effective_timezone_name(user_to_update),
        'timezone': user_to_update.timezone_iana or (user_to_update.profile.timezone if user_to_update.profile else 'Europe/Moscow'),
        'timezone_iana': user_to_update.timezone_iana or (user_to_update.profile.timezone if user_to_update.profile else 'Europe/Moscow'),
        'avatar_url': user_to_update.avatar_url,
        'cover_url': user_to_update.cover_url,
        'message': 'Профиль успешно обновлен!'
    }), 200


def _current_student_profile_or_404(explicit_student_id=None, explicit_user_id=None):
    from core.db_models import Student
    is_staff = (
        current_user.is_admin()
        or current_user.is_creator()
        or current_user.is_tutor()
        or current_user.role in ('admin', 'creator', 'teacher', 'tutor')
    )
    if is_staff:
        if explicit_student_id:
            student = Student.query.get(int(explicit_student_id))
            if student:
                return student
        if explicit_user_id:
            student = Student.query.filter_by(user_id=int(explicit_user_id)).first()
            if student:
                return student
    student = Student.query.filter_by(user_id=current_user.id).first()
    if not student:
        abort(404)
    return student


@main_bp.route('/api/profile/goal/add', methods=['POST'])
@login_required
def api_profile_goal_add():
    from core.db_models import StudentLearningPlanItem
    data = request.form if request.form else (request.get_json(silent=True) or {})
    title = (data.get('title') or '').strip()
    if not title or len(title) > 300:
        return jsonify({'status': 'error', 'message': 'Введите цель длиной до 300 символов.'}), 400
    try:
        target = max(1, min(100000, int(data.get('target') or 1)))
    except (TypeError, ValueError):
        return jsonify({'status': 'error', 'message': 'Укажите целое плановое количество.'}), 400
    event = (data.get('event') or 'manual').strip().lower()
    if event not in {'manual', 'streak', 'tasks', 'theory', 'lessons'}:
        return jsonify({'status': 'error', 'message': 'Выберите доступное событие для отслеживания.'}), 400
    target_sid = data.get('student_id')
    target_uid = data.get('user_id')
    student = _current_student_profile_or_404(explicit_student_id=target_sid, explicit_user_id=target_uid)
    item = StudentLearningPlanItem(
        student_id=student.student_id,
        title=title,
        notes=json.dumps({'current': 0, 'target': target, 'event': event}, ensure_ascii=False),
        status='planned',
        created_by_user_id=current_user.id,
    )
    db.session.add(item)
    db.session.commit()
    return jsonify({'status': 'ok', 'item_id': item.item_id}), 201


@main_bp.route('/api/profile/goal/toggle/<int:item_id>', methods=['POST'])
@login_required
def api_profile_goal_toggle(item_id):
    from core.db_models import StudentLearningPlanItem
    data = request.form if request.form else (request.get_json(silent=True) or {})
    target_sid = data.get('student_id')
    student = _current_student_profile_or_404(explicit_student_id=target_sid)
    item = StudentLearningPlanItem.query.filter_by(item_id=item_id, student_id=student.student_id).first_or_404()
    item.status = 'planned' if item.status == 'done' else 'done'
    db.session.commit()
    goals = StudentLearningPlanItem.query.filter_by(student_id=student.student_id).all()
    return jsonify({'status': 'ok', 'done_cnt': sum(goal.status == 'done' for goal in goals), 'total_cnt': len(goals)})


@main_bp.route('/api/profile/goal/result/<int:item_id>', methods=['POST'])
@login_required
def api_profile_goal_result(item_id):
    from core.db_models import StudentLearningPlanItem
    data = request.form if request.form else (request.get_json(silent=True) or {})
    target_sid = data.get('student_id')
    student = _current_student_profile_or_404(explicit_student_id=target_sid)
    item = StudentLearningPlanItem.query.filter_by(item_id=item_id, student_id=student.student_id).first_or_404()
    note = (data.get('result_note') or '').strip()
    if len(note) > 2000:
        return jsonify({'status': 'error', 'message': 'Комментарий слишком длинный.'}), 400
    item.notes = note or None
    db.session.commit()
    return jsonify({'status': 'ok'})


@main_bp.route('/api/profile/goal/edit/<int:item_id>', methods=['POST'])
@login_required
def api_profile_goal_edit(item_id):
    import json
    from core.db_models import StudentLearningPlanItem
    data = request.form if request.form else (request.get_json(silent=True) or {})
    target_sid = data.get('student_id')
    student = _current_student_profile_or_404(explicit_student_id=target_sid)
    item = StudentLearningPlanItem.query.filter_by(item_id=item_id, student_id=student.student_id).first_or_404()
    title = (data.get('title') or '').strip()
    if title:
        item.title = title[:300]
    
    current_val = data.get('current') if data.get('current') is not None else data.get('current_count')
    target_val = data.get('target') if data.get('target') is not None else data.get('target_count')
    if current_val is not None and target_val is not None:
        try:
            c = max(0, int(current_val))
            t = max(1, int(target_val))
            goal_notes = {}
            if item.notes:
                try:
                    saved_notes = json.loads(item.notes)
                    if isinstance(saved_notes, dict):
                        goal_notes = saved_notes
                except (TypeError, ValueError):
                    pass
            goal_notes.update({'current': c, 'target': t})
            item.notes = json.dumps(goal_notes, ensure_ascii=False)
            if c >= t:
                item.status = 'done'
            else:
                item.status = 'planned'
        except (ValueError, TypeError):
            pass

    db.session.commit()
    return jsonify({'status': 'ok', 'message': 'Цель обновлена'})


@main_bp.route('/api/profile/goal/delete/<int:item_id>', methods=['POST', 'DELETE'])
@login_required
def api_profile_goal_delete(item_id):
    from core.db_models import StudentLearningPlanItem
    data = request.form if request.form else (request.get_json(silent=True) or {})
    target_sid = data.get('student_id')
    student = _current_student_profile_or_404(explicit_student_id=target_sid)
    item = StudentLearningPlanItem.query.filter_by(item_id=item_id, student_id=student.student_id).first_or_404()
    db.session.delete(item)
    db.session.commit()
    return jsonify({'status': 'ok', 'message': 'Цель удалена'})


@main_bp.route('/api/study/heartbeat', methods=['POST'])
@main_bp.route('/sandbox/api/study/heartbeat', methods=['POST'])
@login_required
def api_study_heartbeat():
    """Реальный трекинг учебного времени ученика на платформе."""
    from core.db_models import Student, Lesson
    student = Student.query.filter_by(user_id=current_user.id).first()
    if not student and getattr(current_user, 'role', '') == 'student':
        student = Student(user_id=current_user.id, name=current_user.full_name or current_user.username)
        db.session.add(student)
        db.session.commit()
    if not student:
        return jsonify({'status': 'ignored', 'message': 'Not a student'}), 200

    data = request.form if request.form else (request.get_json(silent=True) or {})
    try:
        raw_sec = data.get('duration_seconds') if data.get('duration_seconds') is not None else data.get('seconds')
        if raw_sec is None or raw_sec == '':
            return jsonify({'status': 'ignored', 'message': 'No duration'}), 200
        sec = int(raw_sec)
    except (ValueError, TypeError):
        return jsonify({'status': 'ignored', 'message': 'Invalid duration'}), 200

    if sec <= 0:
        return jsonify({'status': 'ignored', 'message': 'Non-positive duration'}), 200

    sec = min(180, sec)
    student.study_time_seconds = (student.study_time_seconds or 0) + sec
    db.session.commit()

    completed_lessons = Lesson.query.filter_by(student_id=student.student_id, status='completed').all()
    lessons_study_sec = sum((l.duration or 60) * 60 for l in completed_lessons)
    total_study_sec = lessons_study_sec + (student.study_time_seconds or 0)

    if total_study_sec >= 3600:
        from app.utils.achievement_service import process_achievement_event
        process_achievement_event(student, 'secret_marathon_hour', commit=True)

    hours = total_study_sec // 3600
    mins = (total_study_sec % 3600) // 60
    if hours > 0:
        display = f"{hours} ч {mins:02d} мин" if mins > 0 else f"{hours} ч"
    elif mins > 0:
        display = f"{mins} мин"
    else:
        display = "1 мин"

    return jsonify({
        'status': 'ok',
        'seconds_added': sec,
        'total_seconds': total_study_sec,
        'display': display,
        'study_time_display': display
    })


@main_bp.route('/api/achievements/trigger', methods=['POST'])
@main_bp.route('/sandbox/api/achievements/trigger', methods=['POST'])
@csrf.exempt
@login_required
def api_achievements_trigger():
    """API-триггер для интерактивных достижений от действий пользователя на платформе."""
    from core.db_models import Student
    from app.utils.achievement_service import process_achievement_event

    student = Student.query.filter_by(user_id=current_user.id).first()
    if not student and getattr(current_user, 'role', '') == 'student':
        student = Student(user_id=current_user.id, name=current_user.full_name or current_user.username)
        db.session.add(student)
        db.session.commit()

    if not student:
        return jsonify({'status': 'ignored', 'message': 'Only students earn achievements'}), 200

    payload = request.get_json(silent=True) or request.form.to_dict() or {}
    event_name = payload.get('event') or payload.get('event_name') or payload.get('achievement_key')
    event_data = payload.get('data') or {}
    if isinstance(event_data, str):
        try:
            event_data = json.loads(event_data)
        except Exception:
            event_data = {}

    if not event_name:
        return jsonify({'status': 'error', 'message': 'Missing event parameter'}), 400

    result = process_achievement_event(student, event_name, event_data=event_data, commit=True)
    return jsonify({
        'status': 'ok',
        'unlocked': result.get('unlocked', False),
        'achievement': result.get('achievement')
    })


@main_bp.route('/api/profile/onboarding/complete', methods=['POST'])
@login_required
def api_profile_onboarding_complete():
    from core.db_models import UserProfile
    profile = current_user.profile or UserProfile(user_id=current_user.id)
    if profile not in db.session:
        db.session.add(profile)
    profile.profile_onboarding_completed_at = moscow_now()
    db.session.commit()
    return jsonify({'status': 'ok'})


# Compatibility endpoints only forward POST requests to the canonical V2 API.
@main_bp.route('/sandbox/api/profile/edit', methods=['POST'])
def legacy_api_profile_edit():
    return api_profile_edit()


@main_bp.route('/sandbox/api/profile/goal/add', methods=['POST'])
def legacy_api_profile_goal_add():
    return redirect(url_for('main.api_profile_goal_add'), code=307)


@main_bp.route('/sandbox/api/profile/goal/edit/<int:item_id>', methods=['POST'])
def legacy_api_profile_goal_edit(item_id):
    return api_profile_goal_edit(item_id)


@main_bp.route('/sandbox/api/profile/goal/delete/<int:item_id>', methods=['POST', 'DELETE'])
def legacy_api_profile_goal_delete(item_id):
    return api_profile_goal_delete(item_id)


@main_bp.route('/sandbox/api/profile/goal/toggle/<int:item_id>', methods=['POST'])
def legacy_api_profile_goal_toggle(item_id):
    return api_profile_goal_toggle(item_id)


@main_bp.route('/sandbox/api/profile/goal/result/<int:item_id>', methods=['POST'])
def legacy_api_profile_goal_result(item_id):
    return api_profile_goal_result(item_id)


@main_bp.route('/sandbox/api/profile/onboarding/complete', methods=['POST'])
def legacy_api_profile_onboarding_complete():
    return redirect(url_for('main.api_profile_onboarding_complete'), code=307)


@main_bp.route('/api/user/telegram-auth-code', methods=['POST'])
def api_generate_telegram_auth_code():
    """Generates a 6-digit one-time code for linking Telegram account to User."""
    if not current_user or not current_user.is_authenticated:
        return jsonify({'ok': False, 'error': 'Необходима авторизация'}), 401

    import random
    from datetime import timedelta
    from core.db_models import db, TelegramAuthCode, utc_now

    now = utc_now()
    existing = TelegramAuthCode.query.filter(
        TelegramAuthCode.user_id == current_user.id,
        TelegramAuthCode.is_used == False,
        TelegramAuthCode.expires_at > now
    ).order_by(TelegramAuthCode.id.desc()).first()

    if existing:
        code_str = existing.code
    else:
        code_int = random.randint(100000, 999999)
        code_str = str(code_int)
        auth_code = TelegramAuthCode(
            user_id=current_user.id,
            code=code_str,
            expires_at=now + timedelta(minutes=30),
            is_used=False
        )
        db.session.add(auth_code)
        db.session.commit()

    formatted_code = f"{code_str[:3]}-{code_str[3:]}" if len(code_str) == 6 else code_str
    from app.telegram.config import TELEGRAM_BOT_USERNAME
    bot_username = TELEGRAM_BOT_USERNAME or None
    deep_link = f"https://t.me/{bot_username}?start={code_str}" if bot_username else None

    return jsonify({
        'ok': True,
        'code': code_str,
        'formatted_code': formatted_code,
        'bot_username': bot_username,
        'deep_link': deep_link,
        'expires_in_minutes': 30,
        'expires_in_seconds': 1800
    })


@main_bp.route('/api/user/telegram-unlink', methods=['POST'])
def api_unlink_telegram_account():
    """Unlinks Telegram account from User."""
    if not current_user or not current_user.is_authenticated:
        return jsonify({'ok': False, 'error': 'Необходима авторизация'}), 401

    from app.telegram.linking import unlink_telegram_identity
    unlink_telegram_identity(db.session, user=current_user, profile=getattr(current_user, 'profile', None))
    db.session.commit()

    return jsonify({'ok': True, 'message': 'Telegram-аккаунт успешно отвязан'})


@main_bp.route('/api/user/telegram-status', methods=['GET'])
def api_get_telegram_status():
    """Gets Telegram link status for current user."""
    if not current_user or not current_user.is_authenticated:
        return jsonify({'ok': False, 'error': 'Необходима авторизация'}), 401

    is_linked = bool(current_user.telegram_id or current_user.telegram_chat_id)
    linked_at_str = current_user.telegram_linked_at.strftime('%d.%m.%Y %H:%M') if getattr(current_user, 'telegram_linked_at', None) else None

    return jsonify({
        'ok': True,
        'is_linked': is_linked,
        'telegram_id': current_user.telegram_id or current_user.telegram_chat_id,
        'telegram_linked_at': linked_at_str
    })
