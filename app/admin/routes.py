"""
Маршруты администрирования
"""
import logging
import re
import sys
import csv
from io import StringIO
import io
import contextlib
import threading
import time
import json
from datetime import datetime, timedelta
import os  # Окружение (ENVIRONMENT) для безопасных ограничений.
import hmac
import requests
from flask import abort, render_template, request, redirect, url_for, flash, make_response, jsonify, current_app, session
from flask_login import login_required, current_user
from sqlalchemy import func, delete, update, or_
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from werkzeug.security import generate_password_hash  # Хешируем пароль как в scripts/create_tester_user.py. # comment

from app.admin import admin_bp
from app.models import User, AuditLog, MaintenanceMode, db, moscow_now, MOSCOW_TZ, Tasks, TaskReview, Lesson, LessonTask, Topic, Course
from app.models import UserProfile, FamilyTie, Enrollment, Student, UserRole
from app.telegram.role_management import (
    actor_can_assign_role,
    notify_relations_changed,
    notify_role_changed,
    set_single_role,
)
from app.models import Submission, Answer, UserSubscription, UserNotification, BotAdmin, SubmissionComment, Assignment
from core.db_models import Tester, task_topics, TestCase, TestStep, BugReport, PromoCode, PromoCodeUsage, TariffPlan, TariffGroup, SystemSetting
from core.audit_logger import audit_logger
from app import csrf
from app.auth.rbac_utils import require_admin, require_permission, has_permission, check_access
from app.utils.course_tasks import get_task_numbers
from app.auth.permissions import ALL_PERMISSIONS, PERMISSION_CATEGORIES
from app.utils.relationship_scope import (
    get_all_family_ties,
    get_family_tie_between,
    get_family_ties_for_parent,
    get_family_ties_for_student,
)
from app.utils.reserved_creator import is_reserved_creator

logger = logging.getLogger(__name__)

_DB_SYNC_LOCK = threading.Lock()
_DB_SYNC_STATE = {
    'running': False,
    'started_at': None,
    'finished_at': None,
    'ok': None,
    'log': '',
}


def _admin_user_relations(user: User):
    if not user:
        return [], []
    if user.is_student():
        family_ties = get_family_ties_for_student(user.id, include_pending=True)
        enrollments = Enrollment.query.filter_by(student_id=user.id).all()
    elif user.is_parent():
        family_ties = get_family_ties_for_parent(user.id, include_pending=True)
        enrollments = []
    elif user.is_tutor():
        family_ties = []
        enrollments = Enrollment.query.filter_by(tutor_id=user.id).all()
    else:
        family_ties = []
        enrollments = []
    return family_ties, enrollments


def _admin_relation_choices(user: User):
    all_parents = User.query.filter(User.role == 'parent', User.is_active == True).order_by(User.username).all() if user and user.is_student() else []
    all_students = User.query.filter(User.role == 'student', User.is_active == True).order_by(User.username).all() if user and (user.is_parent() or user.is_tutor()) else []
    all_tutors = User.query.filter(User.role.in_(['tutor', 'creator']), User.is_active == True).order_by(User.username).all()
    return all_parents, all_students, all_tutors


def _get_environment():
    return os.environ.get('ENVIRONMENT', 'local')


def _is_production(environment: str) -> bool:
    return environment == 'production'


def _is_sandbox(environment: str) -> bool:
    return environment == 'sandbox'


def _sandbox_remote_config():
    base_url = (os.environ.get('SANDBOX_ADMIN_URL') or '').strip().rstrip('/')
    token = (os.environ.get('SANDBOX_ADMIN_TOKEN') or '').strip()
    return base_url, token


def _sandbox_remote_request(method: str, path: str, payload=None):
    base_url, token = _sandbox_remote_config()
    if not base_url or not token:
        raise RuntimeError('Sandbox remote admin is not configured')

    url = f"{base_url}{path}"
    headers = {'X-Admin-Token': token, 'User-Agent': 'Prod-Admin/1.0'}
    timeout = 8

    if method.upper() == 'GET':
        return requests.get(url, headers=headers, timeout=timeout)

    return requests.post(url, headers=headers, json=(payload or {}), timeout=timeout)


def _sandbox_internal_guard():
    environment = _get_environment()
    if not _is_sandbox(environment):
        return False

    expected = (os.environ.get('SANDBOX_ADMIN_TOKEN') or '').strip()
    if not expected:
        return False

    provided = (request.headers.get('X-Admin-Token') or '').strip()
    return hmac.compare_digest(provided, expected)


def _remote_admin_redirect():
    """Редирект на удалённую админку (основная админка с платформы отключена)."""
    return redirect(url_for('admin.admin_users'))


_ADMIN_UI_GET_ENDPOINTS = {
    'admin.admin_panel', 'admin.admin_users', 'admin.admin_user_edit', 'admin.admin_users_new',
    'admin.admin_audit', 'admin.admin_testers', 'admin.admin_testers_edit',
    'admin.admin_tester_entities', 'admin.admin_tester_entities_create', 'admin.admin_tester_entities_edit',
    'admin.admin_topics', 'admin.admin_topics_create', 'admin.admin_debug_export',
    'admin.admin_task_formator', 'admin.admin_permissions', 'admin.diagnostics',
}


@admin_bp.before_request
def _redirect_admin_ui_to_remote():
    # Отключено перенаправление на удаленную админку, чтобы админка работала локально
    return None


@admin_bp.route('/admin')
@login_required
def admin_panel():
    """Перенаправление на локальное управление пользователями"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Администратор" или "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    return redirect(url_for('admin.admin_users'))


@admin_bp.route('/admin/ai-lab')
@login_required
def admin_ai_lab():
    """Интерфейс лаборатории BooStudy AI, доступный администраторам и создателям."""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Администратор" или "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    sections = {'overview', 'experiments', 'instructions', 'models', 'history'}
    section = (request.args.get('section') or 'overview').strip().lower()
    if section not in sections:
        section = 'overview'

    modules = [
        {
            'icon': 'ph-map-trifold',
            'name': 'Адаптивные курсы',
            'description': 'Интеллектуальный анализ прогресса и персонализация учебных маршрутов. Система будет выявлять пробелы, подбирать повторения и предлагать корректировки программы.',
            'status': 'Первый в очереди',
            'tone': 'lilac',
        },
        {
            'icon': 'ph-notebook',
            'name': 'Проверка домашних работ',
            'description': 'Предварительная оценка решений, разбор ошибок, комментарии и рекомендации преподавателю.',
            'status': 'Открыть AI Homework Studio',
            'tone': 'sky',
            'href': url_for('ai_lab.studio'),
        },
        {
            'icon': 'ph-chart-line-up',
            'name': 'Интеллектуальная аналитика',
            'description': 'Анализ учебных показателей, выявление закономерностей, отслеживание прогресса и поиск проблемных навыков.',
            'status': 'Планируется',
            'tone': 'mint',
        },
        {
            'icon': 'ph-chalkboard-teacher',
            'name': 'Анализ уроков',
            'description': 'Расшифровка записей занятий, создание кратких конспектов и использование результатов уроков для персонализации обучения.',
            'status': 'Планируется',
            'tone': 'peach',
        },
        {
            'icon': 'ph-lightning',
            'name': 'Умная практика',
            'description': 'Подбор и генерация упражнений для блиц-вопросов, работы над ошибками и закрепления знаний.',
            'status': 'Планируется',
            'tone': 'butter',
        },
    ]
    from app.ai_lab.provider import is_local_ai_lab_enabled
    from app.ai_lab.prompts import DEFAULT_PROMPT_TEXT
    from app.ai_lab.service import (
        ensure_initial_prompt,
        get_dashboard_stats,
        get_experiments,
        get_prompt_versions,
        get_provider_card,
    )

    lab_enabled = is_local_ai_lab_enabled()
    lab_stats = get_dashboard_stats() if lab_enabled else None
    lab_prompt = None
    lab_prompt_versions = []
    lab_experiments = []
    if lab_enabled and section == 'instructions':
        lab_prompt = ensure_initial_prompt()
        lab_prompt_versions = get_prompt_versions()
    if lab_enabled and section in {'experiments', 'history'}:
        lab_experiments = get_experiments(25 if section == 'history' else 8)
    return render_template(
        'sandbox/ai_lab.html',
        ai_lab_section=section,
        ai_lab_modules=modules,
        ai_lab_enabled=lab_enabled,
        ai_lab_provider=get_provider_card(),
        ai_lab_stats=lab_stats,
        ai_lab_prompt=lab_prompt,
        ai_lab_prompt_text=lab_prompt.content if lab_prompt else DEFAULT_PROMPT_TEXT,
        ai_lab_prompt_versions=lab_prompt_versions,
        ai_lab_experiments=lab_experiments,
    )


def _start_db_sync_job(prod_db_url: str, sandbox_db_url: str):
    app = current_app._get_current_object()

    def worker():
        out = io.StringIO()
        ok = False
        started_at = time.time()
        try:
            with app.app_context():
                from scripts.sync_to_sandbox import sync_databases
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    include_users = bool(getattr(app, 'config', {}).get('DB_SYNC_INCLUDE_USERS', False))
                    ok = bool(sync_databases(prod_url=prod_db_url, sandbox_url=sandbox_db_url, include_users=include_users))
        except Exception as e:
            out.write(f"\nERROR: {e}\n")
            ok = False
        finally:
            finished_at = time.time()
            log_text = out.getvalue()
            if len(log_text) > 20000:
                log_text = log_text[-20000:]
            with _DB_SYNC_LOCK:
                _DB_SYNC_STATE['running'] = False
                _DB_SYNC_STATE['started_at'] = started_at
                _DB_SYNC_STATE['finished_at'] = finished_at
                _DB_SYNC_STATE['ok'] = ok
                _DB_SYNC_STATE['log'] = log_text

    t = threading.Thread(target=worker, daemon=True)
    t.start()


@admin_bp.route('/admin/sandbox/db-sync/run', methods=['POST'])
@login_required
def admin_sandbox_db_sync_run():
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    environment = _get_environment()
    if not _is_production(environment):
        flash('Синхронизация доступна только из production.', 'warning')
        return _remote_admin_redirect()

    sandbox_db_url = (os.environ.get('SANDBOX_DATABASE_URL') or '').strip()
    if not sandbox_db_url:
        flash('Не задан SANDBOX_DATABASE_URL в production.', 'error')
        return _remote_admin_redirect()

    prod_db_url = (current_app.config.get('SQLALCHEMY_DATABASE_URI') or '').strip()
    if not prod_db_url or 'postgres' not in prod_db_url:
        flash('Production DB не PostgreSQL или URL не определён.', 'error')
        return _remote_admin_redirect()

    if prod_db_url.replace('postgres://', 'postgresql://', 1).strip() == sandbox_db_url.replace('postgres://', 'postgresql://', 1).strip():
        flash('PROD и SANDBOX DB URL совпадают. Остановлено для безопасности.', 'danger')
        return _remote_admin_redirect()

    include_users = request.form.get('include_users') == 'on'
    current_app.config['DB_SYNC_INCLUDE_USERS'] = include_users

    with _DB_SYNC_LOCK:
        if _DB_SYNC_STATE['running']:
            flash('Синхронизация уже выполняется.', 'info')
            return _remote_admin_redirect()
        _DB_SYNC_STATE['running'] = True
        _DB_SYNC_STATE['started_at'] = time.time()
        _DB_SYNC_STATE['finished_at'] = None
        _DB_SYNC_STATE['ok'] = None
        _DB_SYNC_STATE['log'] = ''

    _start_db_sync_job(prod_db_url, sandbox_db_url)
    flash('Запущена синхронизация Production → Sandbox (в фоне).', 'success')
    return _remote_admin_redirect()


@admin_bp.route('/admin/sandbox/db-sync/status', methods=['GET'])
@login_required
def admin_sandbox_db_sync_status():
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'forbidden'}), 403

    with _DB_SYNC_LOCK:
        state = dict(_DB_SYNC_STATE)

    return jsonify({'success': True, 'state': state}), 200


@admin_bp.route('/admin/sync-reference-prototypes', methods=['POST'])
@login_required
def admin_sync_reference_prototypes():
    """Синхронизация всех эталонов (1–27) в банк заданий."""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещён.', 'danger')
        return _remote_admin_redirect()
    try:
        from app.utils.reference_import import sync_all_series_prototypes
        results = sync_all_series_prototypes(dry_run=False)
        db.session.commit()
        total_c = sum(r['created'] for r in results)
        total_u = sum(r['updated'] for r in results)
        if results:
            flash(f'Эталоны синхронизированы: обработано файлов {len(results)}, создано заданий {total_c}, обновлено {total_u}.', 'success')
        else:
            flash('Нет файлов эталонов в data/reference_prototypes.', 'info')
    except Exception as e:
        logger.exception('sync-reference-prototypes failed')
        db.session.rollback()
        flash(f'Ошибка синхронизации: {e}', 'danger')
    return _remote_admin_redirect()


@admin_bp.route('/admin-testers/create', methods=['POST'])
@login_required
def admin_testers_create():
    """Создание user-тестировщика (username + password) - только для создателя."""  # Докстринг маршрута. # comment
    if not (current_user.is_admin() or current_user.is_creator()):  # Проверяем права доступа. # comment
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')  # Сообщаем об отказе. # comment
        return redirect(url_for('main.dashboard'))  # Возвращаем в основной раздел. # comment

    username = (request.form.get('username') or '').strip()  # Имя пользователя из формы. # comment
    password = request.form.get('password') or ''  # Пароль из формы (сырой, только для хеширования). # comment
    allow_update = request.form.get('allow_update') == 'on'  # Разрешение обновлять существующего пользователя. # comment
    force_production = request.form.get('force_production') == 'on'  # Явное подтверждение для production. # comment

    if not username:  # Валидация имени. # comment
        flash('Имя пользователя обязательно.', 'error')  # Показываем ошибку. # comment
        return _remote_admin_redirect()  # Возвращаем на админ-панель. # comment

    if not password:  # Валидация пароля. # comment
        flash('Пароль обязателен.', 'error')  # Показываем ошибку. # comment
        return _remote_admin_redirect()  # Возвращаем на админ-панель. # comment

    environment = os.environ.get('ENVIRONMENT', 'local')  # Текущее окружение приложения. # comment
    is_production = _is_production(environment)
    is_sandbox = _is_sandbox(environment)

    if is_production and not is_sandbox and not force_production:  # В production блокируем без явного подтверждения. # comment
        flash('Тестировщиков нельзя создавать в production без подтверждения. Включите чекбокс "force production".', 'danger')  # Предупреждаем. # comment
        return _remote_admin_redirect()  # Возвращаем на админ-панель. # comment

    try:  # Основной блок создания/обновления. # comment
        user = User.query.filter_by(username=username).first()  # Ищем пользователя по имени. # comment

        if user and not allow_update:  # Если пользователь уже есть, но апдейт запрещён. # comment
            flash('Пользователь с таким именем уже существует. Включите "обновить существующего", если хотите перезаписать пароль.', 'warning')  # Подсказка. # comment
            return _remote_admin_redirect()  # Возвращаем на админ-панель. # comment

        if user:  # Ветка обновления существующего пользователя. # comment
            old_role = user.role  # Запоминаем старую роль для аудита. # comment
            user.password_hash = generate_password_hash(password)  # Обновляем хеш пароля. # comment
            user.role = 'tester'  # Проставляем роль тестировщика. # comment
            UserRole.query.filter_by(user_id=user.id).delete()
            db.session.add(UserRole(user_id=user.id, role='tester'))
            user.is_active = True  # Активируем пользователя. # comment
            db.session.commit()  # Фиксируем изменения. # comment

            audit_logger.log(  # Пишем событие аудита. # comment
                action='update_user_password',  # Тип действия. # comment
                entity='User',  # Сущность. # comment
                entity_id=user.id,  # Идентификатор сущности. # comment
                status='success',  # Статус операции. # comment
                metadata={'username': username, 'old_role': old_role, 'new_role': 'tester'}  # Метаданные. # comment
            )  # Конец audit_logger.log. # comment

            flash(f'Тестировщик "{username}" обновлён (пароль перезаписан).', 'success')  # Уведомляем об успехе. # comment
            return _remote_admin_redirect()  # Возвращаем на админ-панель. # comment

        user = User(  # Создаём нового пользователя. # comment
            username=username,  # Имя пользователя. # comment
            password_hash=generate_password_hash(password),  # Хеш пароля. # comment
            role='tester',  # Роль тестировщика. # comment
            is_active=True,  # Активный пользователь. # comment
            created_at=moscow_now()  # Дата создания. # comment
        )  # Конец инициализации User. # comment
        db.session.add(user)  # Добавляем в сессию. # comment
        db.session.flush()
        db.session.add(UserRole(user_id=user.id, role='tester'))
        try:
            from app.utils.numeric_id_manager import assign_numeric_id_if_needed
            assign_numeric_id_if_needed(user)
        except Exception:
            pass
        db.session.commit()  # Сохраняем в БД. # comment

        audit_logger.log(  # Пишем событие аудита. # comment
            action='create_user',  # Тип действия. # comment
            entity='User',  # Сущность. # comment
            entity_id=user.id,  # Идентификатор сущности. # comment
            status='success',  # Статус операции. # comment
            metadata={'username': username, 'role': 'tester'}  # Метаданные. # comment
        )  # Конец audit_logger.log. # comment

        flash(f'Тестировщик "{username}" создан.', 'success')  # Уведомляем об успехе. # comment
        return _remote_admin_redirect()  # Возвращаем на админ-панель. # comment
    except Exception as e:  # Обрабатываем любые ошибки. # comment
        db.session.rollback()  # Откатываем транзакцию. # comment
        logger.error(f"Error creating tester user: {e}", exc_info=True)  # Логируем ошибку. # comment
        flash(f'Ошибка при создании тестировщика: {str(e)}', 'error')  # Показываем ошибку. # comment
        return _remote_admin_redirect()  # Возвращаем на админ-панель. # comment


@admin_bp.route('/admin/sandbox/user-tester/create', methods=['POST'])
@login_required
def admin_sandbox_user_tester_create():
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    username = (request.form.get('username') or '').strip()
    password = request.form.get('password') or ''
    allow_update = request.form.get('allow_update') == 'on'

    if not username or not password:
        flash('Логин и пароль обязательны.', 'error')
        return _remote_admin_redirect()

    try:
        resp = _sandbox_remote_request('POST', '/internal/sandbox-admin/user-tester', {
            'username': username,
            'password': password,
            'allow_update': allow_update,
        })
        data = resp.json() if resp.headers.get('Content-Type', '').startswith('application/json') else {}
        if resp.status_code == 200 and data.get('success'):
            flash(f'Sandbox: тестировщик "{username}" создан/обновлён.', 'success')
        else:
            flash(f"Sandbox: ошибка создания: {data.get('error') or resp.text}", 'error')
    except Exception as e:
        flash(f'Sandbox: ошибка запроса: {str(e)}', 'error')

    return _remote_admin_redirect()


@admin_bp.route('/admin/sandbox/user/<int:user_id>/set-password', methods=['POST'])
@login_required
def admin_sandbox_user_set_password(user_id):
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    password = request.form.get('password') or ''
    if not password:
        flash('Пароль обязателен.', 'error')
        return _remote_admin_redirect()

    try:
        resp = _sandbox_remote_request('POST', f'/internal/sandbox-admin/user/{user_id}/set-password', {'password': password})
        data = resp.json() if resp.headers.get('Content-Type', '').startswith('application/json') else {}
        if resp.status_code == 200 and data.get('success'):
            flash('Sandbox: пароль обновлён.', 'success')
        else:
            flash(f"Sandbox: ошибка обновления пароля: {data.get('error') or resp.text}", 'error')
    except Exception as e:
        flash(f'Sandbox: ошибка запроса: {str(e)}', 'error')

    return _remote_admin_redirect()


@admin_bp.route('/admin/sandbox/user/<int:user_id>/toggle-active', methods=['POST'])
@login_required
def admin_sandbox_user_toggle_active(user_id):
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    try:
        resp = _sandbox_remote_request('POST', f'/internal/sandbox-admin/user/{user_id}/toggle-active', {})
        data = resp.json() if resp.headers.get('Content-Type', '').startswith('application/json') else {}
        if resp.status_code == 200 and data.get('success'):
            flash('Sandbox: статус обновлён.', 'success')
        else:
            flash(f"Sandbox: ошибка обновления статуса: {data.get('error') or resp.text}", 'error')
    except Exception as e:
        flash(f'Sandbox: ошибка запроса: {str(e)}', 'error')

    return _remote_admin_redirect()


@admin_bp.route('/admin/sandbox/user/<int:user_id>/delete', methods=['POST'])
@login_required
@require_permission('user.delete')
def admin_sandbox_user_delete(user_id):
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    base_url, token = _sandbox_remote_config()
    
    if base_url and token:
        try:
            resp = _sandbox_remote_request('POST', f'/internal/sandbox-admin/user/{user_id}/delete', {})
            data = resp.json() if resp.headers.get('Content-Type', '').startswith('application/json') else {}
            if resp.status_code == 200 and data.get('success'):
                flash('Пользователь удалён.', 'success')
            else:
                flash(f"Ошибка удаления: {data.get('error') or resp.text}", 'error')
        except Exception as e:
            flash(f'Ошибка запроса: {str(e)}', 'error')
    else:
        user = User.query.get_or_404(user_id)
        
        if user.is_creator():
            flash('Нельзя удалить создателя', 'error')
            return redirect(url_for('admin.admin_users'))
        
        username = user.username
        
        try:
            try:
                from sqlalchemy import delete
                from app.models import AuditLog
                retained_logs = db.session.execute(
                    update(AuditLog).where(AuditLog.user_id == user_id).values(user_id=None)
                ).rowcount
            except Exception as e:
                logger.warning(f"Error deleting user logs: {e}")
                db.session.rollback()
                retained_logs = 0
            
            try:
                from app.models import UserProfile
                user_profile = UserProfile.query.filter_by(user_id=user_id).first()
                if user_profile:
                    db.session.delete(user_profile)
                    logger.info(f"Deleted UserProfile for user {user_id}")
            except Exception as e:
                logger.warning(f"Error deleting user profile: {e}")
            
            db.session.delete(user)
            db.session.commit()
            
            audit_logger.log(
                action='delete_user',
                entity='User',
                entity_id=user_id,
                status='success',
                metadata={
                    'username': username,
                    'retained_logs': retained_logs
                }
            )
            
            flash(f'Пользователь "{username}" удалён; {retained_logs} записей аудита сохранены', 'success')
        except Exception as e:
            db.session.rollback()
            logger.error(f'Ошибка при удалении пользователя: {e}', exc_info=True)
            flash(f'Ошибка при удалении: {str(e)}', 'error')

    return redirect(url_for('admin.admin_users'))


@admin_bp.route('/admin/sandbox/tester-entity/create', methods=['POST'])
@login_required
def admin_sandbox_tester_entity_create():
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    name = (request.form.get('name') or '').strip()
    is_active = request.form.get('is_active') == 'on'
    if not name:
        flash('Имя обязательно.', 'error')
        return _remote_admin_redirect()

    try:
        resp = _sandbox_remote_request('POST', '/internal/sandbox-admin/tester-entity', {'name': name, 'is_active': is_active})
        data = resp.json() if resp.headers.get('Content-Type', '').startswith('application/json') else {}
        if resp.status_code == 200 and data.get('success'):
            flash('Sandbox: tester entity создан.', 'success')
        else:
            flash(f"Sandbox: ошибка создания tester entity: {data.get('error') or resp.text}", 'error')
    except Exception as e:
        flash(f'Sandbox: ошибка запроса: {str(e)}', 'error')

    return _remote_admin_redirect()


@admin_bp.route('/admin/sandbox/tester-entity/<tester_id>/toggle-active', methods=['POST'])
@login_required
def admin_sandbox_tester_entity_toggle_active(tester_id):
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    try:
        resp = _sandbox_remote_request('POST', f'/internal/sandbox-admin/tester-entity/{tester_id}/toggle-active', {})
        data = resp.json() if resp.headers.get('Content-Type', '').startswith('application/json') else {}
        if resp.status_code == 200 and data.get('success'):
            flash('Sandbox: tester entity обновлён.', 'success')
        else:
            flash(f"Sandbox: ошибка обновления tester entity: {data.get('error') or resp.text}", 'error')
    except Exception as e:
        flash(f'Sandbox: ошибка запроса: {str(e)}', 'error')

    return _remote_admin_redirect()


@admin_bp.route('/admin/sandbox/tester-entity/<tester_id>/delete', methods=['POST'])
@login_required
def admin_sandbox_tester_entity_delete(tester_id):
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    try:
        resp = _sandbox_remote_request('POST', f'/internal/sandbox-admin/tester-entity/{tester_id}/delete', {})
        data = resp.json() if resp.headers.get('Content-Type', '').startswith('application/json') else {}
        if resp.status_code == 200 and data.get('success'):
            flash('Sandbox: tester entity удалён.', 'success')
        else:
            flash(f"Sandbox: ошибка удаления tester entity: {data.get('error') or resp.text}", 'error')
    except Exception as e:
        flash(f'Sandbox: ошибка запроса: {str(e)}', 'error')

    return _remote_admin_redirect()


@admin_bp.route('/internal/sandbox-admin/summary', methods=['GET'])
def sandbox_internal_summary():
    if not _sandbox_internal_guard():
        return jsonify({'success': False, 'error': 'not found'}), 404

    users_rows = db.session.query(
        User,
        func.count(AuditLog.id).label('logs_count'),
        func.max(AuditLog.timestamp).label('last_action')
    ).outerjoin(
        AuditLog, User.id == AuditLog.user_id
    ).filter(
        User.role == 'tester'
    ).group_by(
        User.id
    ).order_by(
        User.id.desc()
    ).limit(300).all()

    testers_rows = db.session.query(
        Tester,
        func.count(AuditLog.id).label('logs_count'),
        func.max(AuditLog.timestamp).label('last_action')
    ).outerjoin(
        AuditLog, Tester.tester_id == AuditLog.tester_id
    ).group_by(
        Tester.tester_id
    ).order_by(
        Tester.last_seen.desc()
    ).limit(300).all()

    users = []
    for user, logs_count, last_action in users_rows:
        users.append({
            'id': user.id,
            'username': user.username,
            'role': user.role,
            'is_active': bool(user.is_active),
            'created_at': user.created_at.isoformat() if user.created_at else None,
            'last_login': user.last_login.isoformat() if user.last_login else None,
            'logs_count': int(logs_count or 0),
            'last_action': last_action.isoformat() if last_action else None,
        })

    tester_entities = []
    for tester, logs_count, last_action in testers_rows:
        tester_entities.append({
            'tester_id': tester.tester_id,
            'name': tester.name,
            'is_active': bool(tester.is_active),
            'first_seen': tester.first_seen.isoformat() if tester.first_seen else None,
            'last_seen': tester.last_seen.isoformat() if tester.last_seen else None,
            'logs_count': int(logs_count or 0),
            'last_action': last_action.isoformat() if last_action else None,
        })

    return jsonify({'success': True, 'users': users, 'tester_entities': tester_entities}), 200


@admin_bp.route('/internal/sandbox-admin/user-tester', methods=['POST'])
def sandbox_internal_user_tester_create():
    if not _sandbox_internal_guard():
        return jsonify({'success': False, 'error': 'not found'}), 404

    data = request.get_json(silent=True) or {}
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''
    allow_update = bool(data.get('allow_update'))

    if not username or not password:
        return jsonify({'success': False, 'error': 'username and password required'}), 400

    user = User.query.filter_by(username=username).first()
    if user and not allow_update:
        return jsonify({'success': False, 'error': 'user exists'}), 409

    try:
        if user:
            user.password_hash = generate_password_hash(password)
            user.role = 'tester'
            UserRole.query.filter_by(user_id=user.id).delete()
            db.session.add(UserRole(user_id=user.id, role='tester'))
            user.is_active = True
            db.session.commit()
            return jsonify({'success': True, 'updated': True, 'user_id': user.id}), 200

        user = User(username=username, password_hash=generate_password_hash(password), role='tester', is_active=True, created_at=moscow_now())
        db.session.add(user)
        db.session.flush()
        db.session.add(UserRole(user_id=user.id, role='tester'))
        try:
            from app.utils.numeric_id_manager import assign_numeric_id_if_needed
            assign_numeric_id_if_needed(user)
        except Exception:
            pass
        db.session.commit()
        return jsonify({'success': True, 'created': True, 'user_id': user.id}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/internal/sandbox-admin/user/<int:user_id>/set-password', methods=['POST'])
def sandbox_internal_user_set_password(user_id):
    if not _sandbox_internal_guard():
        return jsonify({'success': False, 'error': 'not found'}), 404

    data = request.get_json(silent=True) or {}
    password = data.get('password') or ''
    if not password:
        return jsonify({'success': False, 'error': 'password required'}), 400

    user = User.query.get(user_id)
    if not user:
        return jsonify({'success': False, 'error': 'user not found'}), 404

    if user.is_creator() or is_reserved_creator(user):
        return jsonify({'success': False, 'error': 'cannot change creator password'}), 403

    try:
        user.password_hash = generate_password_hash(password)
        db.session.commit()
        return jsonify({'success': True}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/internal/sandbox-admin/user/<int:user_id>/toggle-active', methods=['POST'])
def sandbox_internal_user_toggle_active(user_id):
    if not _sandbox_internal_guard():
        return jsonify({'success': False, 'error': 'not found'}), 404

    user = User.query.get(user_id)
    if not user:
        return jsonify({'success': False, 'error': 'user not found'}), 404

    if user.is_creator():
        return jsonify({'success': False, 'error': 'cannot disable creator'}), 403

    try:
        user.is_active = not bool(user.is_active)
        db.session.commit()
        return jsonify({'success': True, 'is_active': bool(user.is_active)}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/internal/sandbox-admin/user/<int:user_id>/delete', methods=['POST'])
def sandbox_internal_user_delete(user_id):
    if not _sandbox_internal_guard():
        return jsonify({'success': False, 'error': 'not found'}), 404

    user = User.query.get(user_id)
    if not user:
        return jsonify({'success': False, 'error': 'user not found'}), 404

    if user.is_creator():
        return jsonify({'success': False, 'error': 'cannot delete creator'}), 403

    try:
        db.session.delete(user)
        db.session.commit()
        return jsonify({'success': True}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/internal/sandbox-admin/tester-entity', methods=['POST'])
def sandbox_internal_tester_entity_create():
    if not _sandbox_internal_guard():
        return jsonify({'success': False, 'error': 'not found'}), 404

    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    is_active = bool(data.get('is_active', True))
    if not name:
        return jsonify({'success': False, 'error': 'name required'}), 400

    existing = Tester.query.filter_by(name=name).first()
    if existing:
        return jsonify({'success': False, 'error': 'tester entity exists'}), 409

    import uuid
    tester = Tester(tester_id=str(uuid.uuid4()), name=name, is_active=is_active)
    try:
        db.session.add(tester)
        db.session.commit()
        return jsonify({'success': True, 'tester_id': tester.tester_id}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/internal/sandbox-admin/tester-entity/<tester_id>/toggle-active', methods=['POST'])
def sandbox_internal_tester_entity_toggle_active(tester_id):
    if not _sandbox_internal_guard():
        return jsonify({'success': False, 'error': 'not found'}), 404

    tester = Tester.query.get(tester_id)
    if not tester:
        return jsonify({'success': False, 'error': 'tester entity not found'}), 404

    try:
        tester.is_active = not bool(tester.is_active)
        db.session.commit()
        return jsonify({'success': True, 'is_active': bool(tester.is_active)}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/internal/sandbox-admin/tester-entity/<tester_id>/delete', methods=['POST'])
def sandbox_internal_tester_entity_delete(tester_id):
    if not _sandbox_internal_guard():
        return jsonify({'success': False, 'error': 'not found'}), 404

    tester = Tester.query.get(tester_id)
    if not tester:
        return jsonify({'success': False, 'error': 'tester entity not found'}), 404

    try:
        db.session.delete(tester)
        db.session.commit()
        return jsonify({'success': True}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

@admin_bp.route('/admin-audit')
@login_required
def admin_audit():
    """Журнал аудита (только для создателя)"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    pass

    try:
        try:
            db.session.query(AuditLog).limit(1).all()
            audit_log_exists = True
        except (OperationalError, ProgrammingError) as e:
            logger.warning(f"AuditLog table not found or not accessible: {e}")
            db.session.rollback()
            audit_log_exists = False
        
        if not audit_log_exists:
            users = User.query.order_by(User.id).all()
            return render_template('admin_audit.html',
                                 logs=[],
                                 pagination=None,
                                 stats={
                                     'total_events': 0,
                                     'total_testers': 0,
                                     'error_count': 0,
                                     'today_events': 0
                                 },
                                 filters={},
                                 actions=[],
                                 entities=[],
                                 users=users)

        actor = request.args.get('actor', '')
        user_id = request.args.get('user_id', '')
        tester_id = request.args.get('tester_id', '')

        if not actor:
            if user_id:
                actor = f"u:{user_id}"
            elif tester_id:
                actor = f"t:{tester_id}"

        source = request.args.get('source', 'testers')  # testers | tester_users | tester_entities | creators | all
        include_creator = request.args.get('include_creator', '') in ('1', 'true', 'on', 'yes')

        action = request.args.get('action', '')
        entity = request.args.get('entity', '')
        status = request.args.get('status', '')
        date_from = request.args.get('date_from', '')
        date_to = request.args.get('date_to', '')

        query = AuditLog.query

        if source == 'testers':
            query = query.filter(or_(
                AuditLog.user.has(User.role == 'tester'),
                AuditLog.tester_id.isnot(None)
            ))
            if not include_creator:
                pass
        elif source == 'tester_users':
            query = query.filter(AuditLog.user.has(User.role == 'tester'))
        elif source == 'tester_entities':
            query = query.filter(AuditLog.tester_id.isnot(None))
        elif source == 'creators':
            query = query.filter(AuditLog.user.has(User.role == 'creator'))
        elif source == 'all':
            pass
        else:
            query = query.filter(or_(
                AuditLog.user.has(User.role == 'tester'),
                AuditLog.tester_id.isnot(None)
            ))

        if include_creator and source in ('testers', ''):
            query = query.filter(or_(
                AuditLog.user.has(User.role.in_(['tester', 'creator'])),
                AuditLog.tester_id.isnot(None)
            ))

        if actor:
            if actor.startswith('u:'):
                try:
                    user_id_int = int(actor.split(':', 1)[1])
                    query = query.filter(AuditLog.user_id == user_id_int)
                except Exception:
                    pass
            elif actor.startswith('t:'):
                tid = actor.split(':', 1)[1].strip()
                if tid:
                    query = query.filter(AuditLog.tester_id == tid)

        if action:
            query = query.filter(AuditLog.action == action)
        if entity:
            query = query.filter(AuditLog.entity == entity)
        if status:
            query = query.filter(AuditLog.status == status)
        if date_from:
            try:
                date_from_obj = datetime.strptime(date_from, '%Y-%m-%dT%H:%M')
                query = query.filter(AuditLog.timestamp >= date_from_obj)
            except:
                pass
        if date_to:
            try:
                date_to_obj = datetime.strptime(date_to, '%Y-%m-%dT%H:%M')
                query = query.filter(AuditLog.timestamp <= date_to_obj)
            except:
                pass

        try:
            total_events = query.count()
        except Exception as e:
            logger.warning(f"Error getting total_events: {e}")
            db.session.rollback()
            total_events = 0
        
        try:
            distinct_user_ids = db.session.query(AuditLog.user_id).filter(
                AuditLog.user_id.isnot(None)
            )
            distinct_tester_ids = db.session.query(AuditLog.tester_id).filter(
                AuditLog.tester_id.isnot(None)
            )
            base_for_distinct = AuditLog.query
            if source == 'testers':
                base_for_distinct = base_for_distinct.filter(or_(
                    AuditLog.user.has(User.role == 'tester'),
                    AuditLog.tester_id.isnot(None)
                ))
                if include_creator:
                    base_for_distinct = AuditLog.query.filter(or_(
                        AuditLog.user.has(User.role.in_(['tester', 'creator'])),
                        AuditLog.tester_id.isnot(None)
                    ))
            elif source == 'tester_users':
                base_for_distinct = base_for_distinct.filter(AuditLog.user.has(User.role == 'tester'))
            elif source == 'tester_entities':
                base_for_distinct = base_for_distinct.filter(AuditLog.tester_id.isnot(None))
            elif source == 'creators':
                base_for_distinct = base_for_distinct.filter(AuditLog.user.has(User.role == 'creator'))
            elif source == 'all':
                pass

            distinct_user_ids = db.session.query(AuditLog.user_id).select_from(AuditLog).filter(
                AuditLog.user_id.isnot(None)
            )
            distinct_tester_ids = db.session.query(AuditLog.tester_id).select_from(AuditLog).filter(
                AuditLog.tester_id.isnot(None)
            )
            base_subq = base_for_distinct.with_entities(AuditLog.id).subquery()
            distinct_user_ids = distinct_user_ids.filter(AuditLog.id.in_(base_subq))
            distinct_tester_ids = distinct_tester_ids.filter(AuditLog.id.in_(base_subq))

            total_testers = distinct_user_ids.distinct().count() + distinct_tester_ids.distinct().count()
        except Exception as e:
            logger.warning(f"Error getting total_testers: {e}")
            db.session.rollback()
            total_testers = 0
        
        try:
            error_count = query.filter(AuditLog.status == 'error').count()
        except Exception as e:
            logger.warning(f"Error getting error_count: {e}")
            db.session.rollback()
            error_count = 0

        today_start = datetime.now(MOSCOW_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            today_events = query.filter(AuditLog.timestamp >= today_start).count()
        except Exception as e:
            logger.warning(f"Error getting today_events: {e}")
            db.session.rollback()
            today_events = 0

        try:
            actions = db.session.query(AuditLog.action).select_from(AuditLog).filter(AuditLog.id.in_(query.with_entities(AuditLog.id).subquery())).distinct().order_by(AuditLog.action).all()
            actions = [a[0] for a in actions if a[0]]
        except Exception as e:
            logger.warning(f"Error getting actions: {e}")
            db.session.rollback()
            actions = []
        
        try:
            entities = db.session.query(AuditLog.entity).select_from(AuditLog).filter(AuditLog.id.in_(query.with_entities(AuditLog.id).subquery())).distinct().order_by(AuditLog.entity).all()
            entities = [e[0] for e in entities if e[0]]
        except Exception as e:
            logger.warning(f"Error getting entities: {e}")
            db.session.rollback()
            entities = []
        
        user_testers = User.query.filter(User.role == 'tester').order_by(User.id).all()
        creator_users = User.query.filter(User.role == 'creator').order_by(User.id).all()
        tester_entities = Tester.query.order_by(Tester.last_seen.desc()).all()

        page = request.args.get('page', 1, type=int)
        per_page = 50
        try:
            pagination = query.order_by(AuditLog.timestamp.desc()).paginate(page=page, per_page=per_page, error_out=False)
            logs = pagination.items
        except Exception as e:
            logger.warning(f"Error getting pagination: {e}")
            db.session.rollback()
            logs = []
            pagination = None

        filters = {
            'actor': actor,
            'source': source,
            'include_creator': '1' if include_creator else '',
            'action': action,
            'entity': entity,
            'status': status,
            'date_from': date_from,
            'date_to': date_to
        }

        return render_template('admin_audit.html',
                             logs=logs,
                             pagination=pagination,
                             stats={
                                 'total_events': total_events,
                                 'total_testers': total_testers,
                                 'error_count': error_count,
                                 'today_events': today_events
                             },
                             filters=filters,
                             actions=actions,
                             entities=entities,
                             user_testers=user_testers,
                             creator_users=creator_users,
                             tester_entities=tester_entities)
    except Exception as e:
        logger.error(f"Error in admin_audit route: {e}", exc_info=True)
        db.session.rollback()
        flash(f'Ошибка при загрузке журнала аудита: {str(e)}', 'error')
        try:
            user_testers = User.query.filter(User.role == 'tester').order_by(User.id).all()
            creator_users = User.query.filter(User.role == 'creator').order_by(User.id).all()
            tester_entities = Tester.query.order_by(Tester.last_seen.desc()).all()
            return render_template('admin_audit.html',
                                 logs=[],
                                 pagination=None,
                                 stats={
                                     'total_events': 0,
                                     'total_testers': 0,
                                     'error_count': 0,
                                     'today_events': 0
                                 },
                                 filters={},
                                 actions=[],
                                 entities=[],
                                 user_testers=user_testers,
                                 creator_users=creator_users,
                                 tester_entities=tester_entities)
        except Exception as e2:
            logger.error(f"Error in fallback: {e2}", exc_info=True)
            db.session.rollback()
            flash('Критическая ошибка при загрузке данных', 'error')
            return _remote_admin_redirect()

@admin_bp.route('/admin-testers')
@login_required
def admin_testers():
    """Управление пользователями (только для создателя)"""
    logger.info(f"admin_testers route called by user: {current_user.username if current_user.is_authenticated else 'anonymous'}")
    
    if not (current_user.is_admin() or current_user.is_creator()):
        logger.warning(f"Access denied to admin_testers for user: {current_user.username if current_user.is_authenticated else 'anonymous'}")
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    try:
        logger.info("Starting admin_testers query")
        
        try:
            db.session.query(AuditLog).limit(1).all()
            audit_log_exists = True
        except (OperationalError, ProgrammingError) as e:
            logger.warning(f"AuditLog table not found or not accessible: {e}")
            db.session.rollback()
            audit_log_exists = False
        
        if audit_log_exists:
            try:
                users = db.session.query(
                    User,
                    func.count(AuditLog.id).label('logs_count'),
                    func.max(AuditLog.timestamp).label('last_action')
                ).outerjoin(
                    AuditLog, User.id == AuditLog.user_id
                ).group_by(
                    User.id
                ).order_by(
                    User.id.desc()
                ).all()
            except Exception as e:
                logger.error(f"Error querying users with AuditLog: {e}", exc_info=True)
                db.session.rollback()
                users = [(user, 0, None) for user in User.query.order_by(User.id.desc()).all()]
        else:
            users = [(user, 0, None) for user in User.query.order_by(User.id.desc()).all()]
        
        logger.info(f"admin_testers: found {len(users)} users, rendering template")
        return render_template('admin_testers.html', users=users)
    except Exception as e:
        logger.error(f"Error in admin_testers route: {e}", exc_info=True)
        import traceback
        logger.error(f"Traceback: {traceback.format_exc()}")
        db.session.rollback()
        flash(f'Ошибка при загрузке данных: {str(e)}', 'error')
        try:
            users = [(user, 0, None) for user in User.query.order_by(User.id.desc()).all()]
            return render_template('admin_testers.html', users=users)
        except Exception as e2:
            db.session.rollback()
            logger.error(f"Error in fallback: {e2}", exc_info=True)
            flash('Критическая ошибка при загрузке данных', 'error')
            return _remote_admin_redirect()

@admin_bp.route('/admin-testers/<int:user_id>/edit', methods=['GET', 'POST'])
@login_required
def admin_testers_edit(user_id):
    """Редактирование пользователя (только для создателя)"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    user = User.query.get_or_404(user_id)
    
    if request.method == 'POST':
        new_username = request.form.get('username', '').strip()
        new_role = request.form.get('role', 'tester')
        
        if not new_username:
            flash('Имя пользователя не может быть пустым', 'error')
            return redirect(url_for('admin.admin_testers_edit', user_id=user_id))
        
        old_username = user.username
        old_role = user.role
        
        if user.is_creator() and new_role != 'creator':
            flash('Нельзя изменить роль создателя', 'error')
            return redirect(url_for('admin.admin_testers_edit', user_id=user_id))
        
        user.username = new_username
        user.role = new_role
        UserRole.query.filter_by(user_id=user.id).delete()
        db.session.add(UserRole(user_id=user.id, role=new_role))
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            raise
        
        audit_logger.log(
            action='edit_user',
            entity='User',
            entity_id=user_id,
            status='success',
            metadata={
                'old_username': old_username,
                'new_username': new_username,
                'old_role': old_role,
                'new_role': new_role
            }
        )
        
        flash(f'Пользователь "{new_username}" обновлен', 'success')
        return redirect(url_for('admin.admin_testers'))
    
    return render_template('admin_testers_edit.html', user=user)

@admin_bp.route('/admin-testers/<int:user_id>/delete', methods=['POST'])
@login_required
def admin_testers_delete(user_id):
    """Legacy account deletion is retired; use reversible access suspension."""
    abort(410, description='Use the audited account status operation instead of hard deletion.')

@admin_bp.route('/admin-testers/clear-all', methods=['POST'])
@login_required
def admin_testers_clear_all():
    """Audit history is append-only; bulk deletion is disabled."""
    abort(410, description='Administrative audit records are retained and cannot be bulk-deleted.')

@admin_bp.route('/admin-audit/export')
@login_required
def admin_audit_export():
    """Экспорт журнала аудита в CSV"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))

    from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

    try:
        try:
            db.session.query(AuditLog).limit(1).all()
            audit_log_exists = True
        except (OperationalError, ProgrammingError) as e:
            logger.warning(f"AuditLog table not found or not accessible: {e}")
            db.session.rollback()
            audit_log_exists = False
        
        if not audit_log_exists:
            flash('Таблица AuditLog недоступна', 'error')
            return redirect(url_for('admin.admin_audit'))
        
        query = AuditLog.query

        actor = request.args.get('actor', '')
        user_id = request.args.get('user_id', '')
        tester_id = request.args.get('tester_id', '')
        if not actor:
            if user_id:
                actor = f"u:{user_id}"
            elif tester_id:
                actor = f"t:{tester_id}"

        source = request.args.get('source', 'testers')
        include_creator = request.args.get('include_creator', '') in ('1', 'true', 'on', 'yes')

        action = request.args.get('action', '')
        entity = request.args.get('entity', '')
        status = request.args.get('status', '')

        if source == 'testers':
            query = query.filter(or_(
                AuditLog.user.has(User.role == 'tester'),
                AuditLog.tester_id.isnot(None)
            ))
            if include_creator:
                query = AuditLog.query.filter(or_(
                    AuditLog.user.has(User.role.in_(['tester', 'creator'])),
                    AuditLog.tester_id.isnot(None)
                ))
        elif source == 'tester_users':
            query = query.filter(AuditLog.user.has(User.role == 'tester'))
        elif source == 'tester_entities':
            query = query.filter(AuditLog.tester_id.isnot(None))
        elif source == 'creators':
            query = query.filter(AuditLog.user.has(User.role == 'creator'))
        elif source == 'all':
            pass

        if actor:
            if actor.startswith('u:'):
                try:
                    user_id_int = int(actor.split(':', 1)[1])
                    query = query.filter(AuditLog.user_id == user_id_int)
                except Exception:
                    pass
            elif actor.startswith('t:'):
                tid = actor.split(':', 1)[1].strip()
                if tid:
                    query = query.filter(AuditLog.tester_id == tid)

        if action:
            query = query.filter(AuditLog.action == action)
        if entity:
            query = query.filter(AuditLog.entity == entity)
        if status:
            query = query.filter(AuditLog.status == status)

        logs = query.order_by(AuditLog.timestamp.desc()).limit(10000).all()
    except Exception as e:
        logger.error(f"Error in admin_audit_export: {e}", exc_info=True)
        db.session.rollback()
        flash(f'Ошибка при экспорте: {str(e)}', 'error')
        return redirect(url_for('admin.admin_audit'))

    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(['Время', 'Исполнитель', 'Источник', 'Действие', 'Сущность', 'ID сущности', 'Статус', 'URL', 'Метод', 'IP', 'Длительность (мс)', 'Метаданные'])

    for log in logs:
        actor_label = None
        actor_source = None
        if log.user_id:
            user = User.query.get(log.user_id)
            if user:
                actor_label = user.username
                actor_source = f"user:{user.role}"
            else:
                actor_label = f'User {log.user_id}'
                actor_source = 'user:unknown'
        elif log.tester_id:
            actor_label = log.tester_name or 'Anonymous'
            actor_source = f"tester_entity:{log.tester_id}"
        else:
            actor_label = log.tester_name or 'Unknown'
            actor_source = 'unknown'
        
        writer.writerow([
            log.timestamp.strftime('%Y-%m-%d %H:%M:%S'),
            actor_label,
            actor_source,
            log.action,
            log.entity or '',
            log.entity_id or '',
            log.status,
            log.url or '',
            log.method or '',
            log.ip_address or '',
            log.duration_ms or '',
            log.meta_data or ''
        ])

    response = make_response(output.getvalue())
    response.headers['Content-Type'] = 'text/csv; charset=utf-8'
    response.headers['Content-Disposition'] = f'attachment; filename=audit_logs_{datetime.now().strftime("%Y%m%d_%H%M%S")}.csv'
    return response

@admin_bp.route('/maintenance')
def maintenance_page():
    """Страница технических работ"""
    message_from_query = request.args.get('message', '').strip()
    status = MaintenanceMode.get_status()
    
    if message_from_query:
        message = message_from_query
        logger.debug(f"Maintenance page: using message from query parameter: '{message[:50]}'")
    elif status.message:
        message = status.message
        logger.debug(f"Maintenance page: using message from DB: '{message[:50]}'")
    else:
        message = 'В настоящее время ведутся технические работы. Пожалуйста, зайдите позже.'
        logger.debug(f"Maintenance page: using default message")
    
    return render_template('maintenance.html', message=message)

@admin_bp.route('/api/maintenance-status')
def maintenance_status_api():
    """Публичный API для проверки статуса тех работ (используется песочницей) - без авторизации"""
    try:
        status = MaintenanceMode.get_status()
        response_data = {
            'enabled': status.is_enabled,
            'message': status.message or 'Ведутся технические работы. Скоро вернемся!'
        }
        logger.debug(f"Maintenance status API called: enabled={status.is_enabled}")
        return jsonify(response_data), 200
    except Exception as e:
        logger.error(f'Ошибка при получении статуса тех работ: {e}', exc_info=True)
        return jsonify({'enabled': False, 'message': ''}), 500

@admin_bp.route('/admin/maintenance/toggle', methods=['POST'])
@admin_bp.route('/admin/diagnostics/toggle-maintenance', methods=['POST'])
@require_permission('maintenance.apply')
def toggle_maintenance():
    """Переключение режима технических работ по явному разрешению."""
    import os
    environment = os.environ.get('ENVIRONMENT', 'local')
    
    try:
        status = MaintenanceMode.get_status()
        status.is_enabled = not status.is_enabled
        status.updated_by = current_user.id
        
        # Also sync to SystemSetting
        new_val = 'true' if status.is_enabled else 'false'
        try:
            from core.db_models import SystemSetting
            SystemSetting.set_value('maintenance_mode', new_val)
        except Exception:
            pass

        db.session.commit()
        try:
            from app.realtime.events import emit_admin_event
            emit_admin_event(
                'admin.maintenance_toggled',
                entity_kind='maintenance',
                entity_id=status.id,
                payload={'is_enabled': bool(status.is_enabled), 'message': status.message or ''},
                actor_id=current_user.id,
            )
        except Exception:
            pass
        
        msg = f'Режим технических работ {"включен" if status.is_enabled else "выключен"}'
        
        audit_logger.log(
            action='toggle_maintenance',
            entity='MaintenanceMode',
            entity_id=status.id,
            status='success',
            metadata={
                'is_enabled': status.is_enabled,
                'updated_by': current_user.id,
                'environment': environment
            }
        )

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json or request.accept_mimetypes.accept_json:
            return jsonify({'success': True, 'enabled': status.is_enabled, 'message': msg})

        flash(msg, 'success')
    except Exception as e:
        db.session.rollback()
        logger.error('Maintenance toggle failed (%s)', type(e).__name__)
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json or request.accept_mimetypes.accept_json:
            return jsonify({'success': False, 'message': 'Не удалось переключить режим технических работ.'}), 500
        flash('Не удалось переключить режим технических работ.', 'error')
    
    return _remote_admin_redirect()

@admin_bp.route('/admin/maintenance/update-message', methods=['POST'])
@require_permission('maintenance.apply')
def update_maintenance_message():
    """Обновление публичного сообщения обслуживания по явному разрешению."""
    try:
        message = request.form.get('message', '').strip()
        if len(message) > 500:
            return jsonify({'success': False, 'message': 'Сообщение слишком длинное.'}), 400
        status = MaintenanceMode.get_status()
        status.message = message if message else 'Ведутся технические работы. Пожалуйста, зайдите позже.'
        status.updated_by = current_user.id
        db.session.commit()
        
        audit_logger.log(
            action='update_maintenance_message',
            entity='MaintenanceMode',
            entity_id=status.id,
            status='success',
            metadata={
                'message_length': len(message),
                'updated_by': current_user.id,
            }
        )
        
        flash('Сообщение обновлено', 'success')
    except Exception as e:
        db.session.rollback()
        logger.error('Maintenance message update failed (%s)', type(e).__name__)
        flash('Не удалось обновить сообщение.', 'error')
    
    return _remote_admin_redirect()


@admin_bp.route('/admin/preparation/toggle', methods=['POST'])
@login_required
def toggle_preparation_mode():
    """Переключение режима подготовки (Launch Mode) - только для создателя / админа"""
    if not (current_user.is_admin() or current_user.is_creator()):
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json or request.accept_mimetypes.accept_json:
            return jsonify({'success': False, 'message': 'Forbidden'}), 403
        flash('Доступ запрещен. Требуется роль "Создатель" или "Администратор".', 'danger')
        return redirect(url_for('main.dashboard'))

    try:
        from core.db_models import SystemSetting
        curr_val = SystemSetting.get_value('preparation_mode_enabled', 'false')
        new_enabled = not (curr_val and curr_val.lower() == 'true')
        new_val = 'true' if new_enabled else 'false'
        SystemSetting.set_value('preparation_mode_enabled', new_val, description='Флаг режима подготовки платформы')

        msg = f'Режим подготовки (Launch Mode) {"включен" if new_enabled else "выключен"}'
        audit_logger.log(
            action='toggle_preparation_mode',
            entity='SystemSetting',
            entity_id=0,
            status='success',
            metadata={'preparation_mode_enabled': new_val, 'updated_by': current_user.username}
        )

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json or request.accept_mimetypes.accept_json:
            return jsonify({'success': True, 'enabled': new_enabled, 'message': msg})

        flash(msg, 'success')
    except Exception as e:
        logger.error(f'Ошибка при переключении режима подготовки: {e}', exc_info=True)
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json or request.accept_mimetypes.accept_json:
            return jsonify({'success': False, 'message': 'Ошибка при переключении'}), 500
        flash(f'Ошибка при переключении: {str(e)}', 'error')

    return redirect(url_for('admin.diagnostics'))


@admin_bp.route('/admin/preparation/update-settings', methods=['POST'])
@login_required
def update_preparation_mode_settings():
    """Обновление заголовка и текста режима подготовки"""
    if not (current_user.is_admin() or current_user.is_creator()):
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json or request.accept_mimetypes.accept_json:
            return jsonify({'success': False, 'message': 'Forbidden'}), 403
        flash('Доступ запрещен. Требуется роль "Создатель" или "Администратор".', 'danger')
        return redirect(url_for('main.dashboard'))

    try:
        from core.db_models import SystemSetting
        data = request.get_json(silent=True) or request.form or {}
        title = data.get('preparation_mode_title', '').strip()
        message = data.get('preparation_mode_message', '').strip()

        SystemSetting.set_value('preparation_mode_title', title, description='Заголовок заглушки режима подготовки')
        SystemSetting.set_value('preparation_mode_message', message, description='Текст сообщения заглушки режима подготовки')

        audit_logger.log(
            action='update_preparation_mode_settings',
            entity='SystemSetting',
            entity_id=0,
            status='success',
            metadata={'title': title, 'message': message, 'updated_by': current_user.username}
        )

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json or request.accept_mimetypes.accept_json:
            return jsonify({'success': True, 'message': 'Настройки режима подготовки обновлены'})

        flash('Настройки режима подготовки обновлены', 'success')
    except Exception as e:
        logger.error(f'Ошибка при обновлении настроек режима подготовки: {e}', exc_info=True)
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json or request.accept_mimetypes.accept_json:
            return jsonify({'success': False, 'message': 'Внутренняя ошибка сервера'}), 500
        flash(f'Ошибка при сохранении настроек: {str(e)}', 'error')

    return redirect(url_for('admin.diagnostics'))


@admin_bp.route('/admin/debug-export')
@login_required
def debug_export():
    """Отладочный инструмент для проверки экспорта заданий в Markdown"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    task_id = request.args.get('task_id', type=int)
    task_number = request.args.get('task_number', type=int)
    custom_html = request.args.get('custom_html', '')
    
    task_numbers = get_task_numbers(None)
    available_numbers = sorted([n for n in task_numbers if Tasks.query.filter_by(task_number=n).first()])
    
    tasks_list = []
    
    if task_id:
        task = Tasks.query.get(task_id)
        if task:
            tasks_list = [task]
            task_number = task.task_number  # Устанавливаем номер для отображения
    elif task_number:
        tasks_list = Tasks.query.filter_by(task_number=task_number).order_by(Tasks.task_id.desc()).limit(10).all()
    
    original_html = ''
    exported_markdown = ''
    task_info = None
    
    if custom_html:
        original_html = custom_html
        from app.lessons.export import html_to_text
        try:
            exported_markdown = html_to_text(custom_html)
        except Exception as e:
            exported_markdown = f"Ошибка при экспорте: {str(e)}"
    elif task_id:
        task = Tasks.query.get(task_id)
        if task:
            task_info = {
                'task_id': task.task_id,
                'task_number': task.task_number,
                'site_task_id': task.site_task_id
            }
            original_html = task.content_html or ''
            from app.lessons.export import html_to_text
            try:
                exported_markdown = html_to_text(original_html)
            except Exception as e:
                exported_markdown = f"Ошибка при экспорте: {str(e)}"
    
    return render_template('admin/debug_export.html',
                         tasks_list=tasks_list,
                         available_numbers=available_numbers,
                         task_number=task_number,
                         original_html=original_html,
                         exported_markdown=exported_markdown,
                         task_info=task_info,
                         selected_task_id=task_id)


@admin_bp.route('/admin/tester-entities')
@login_required
def admin_tester_entities():
    """Управление тестировщиками (модель Tester) - только для создателя"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    try:
        environment = _get_environment()
        is_production = _is_production(environment)
        is_sandbox = _is_sandbox(environment)
        sandbox_base_url, _ = _sandbox_remote_config()

        query = db.session.query(
            Tester,
            func.count(AuditLog.id).label('logs_count'),
            func.max(AuditLog.timestamp).label('last_action')
        ).outerjoin(
            AuditLog, Tester.tester_id == AuditLog.tester_id
        )
        
        query = query.filter(Tester.name != 'Anonymous')
        
        rows = query.group_by(
            Tester.tester_id
        ).order_by(
            Tester.last_seen.desc()
        ).all()

        testers = []
        for tester_obj, logs_cnt, last_act in rows:
            tester_obj.logs_count = int(logs_cnt or 0)
            tester_obj.last_action = last_act
            testers.append(tester_obj)
        
        anonymous_count = Tester.query.filter_by(name='Anonymous').count()
        
        return render_template('sandbox/admin/tester_entities.html', entities=testers, anonymous_count=anonymous_count)
    except Exception as e:
        logger.error(f"Error in admin_tester_entities: {e}", exc_info=True)
        db.session.rollback()
        flash('Ошибка при загрузке списка тестировщиков.', 'error')
        return _remote_admin_redirect()


@admin_bp.route('/admin/tester-entities/create', methods=['GET', 'POST'])
@login_required
def admin_tester_entities_create():
    """Создание нового тестировщика - только для создателя"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    if request.method == 'POST':
        try:
            name = request.form.get('name', '').strip()
            if not name:
                flash('Имя тестировщика обязательно.', 'error')
                return render_template('admin/tester_entities_form.html', tester=None)
            
            existing = Tester.query.filter_by(name=name).first()
            if existing:
                flash('Тестировщик с таким именем уже существует.', 'error')
                return render_template('admin/tester_entities_form.html', tester=None)
            
            import uuid
            tester = Tester(
                tester_id=str(uuid.uuid4()),
                name=name,
                ip_address=request.form.get('ip_address', '').strip() or None,
                user_agent=request.form.get('user_agent', '').strip() or None,
                session_id=request.form.get('session_id', '').strip() or None,
                is_active=request.form.get('is_active', 'on').strip().lower() in {'on', 'true', '1', 'yes'}
            )
            
            db.session.add(tester)
            db.session.commit()
            
            audit_logger.log(
                action='create',
                entity='Tester',
                entity_id=tester.tester_id,
                status='success',
                metadata={'name': tester.name}
            )
            
            flash(f'Тестировщик "{tester.name}" успешно создан.', 'success')
            return redirect(url_for('admin.admin_tester_entities'))
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error creating tester: {e}", exc_info=True)
            flash('Ошибка при создании тестировщика.', 'error')
            return render_template('admin/tester_entities_form.html', tester=None)
    
    return render_template('admin/tester_entities_form.html', tester=None)


@admin_bp.route('/admin/tester-entities/<tester_id>/edit', methods=['GET', 'POST'])
@login_required
def admin_tester_entities_edit(tester_id):
    """Редактирование тестировщика - только для создателя"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    tester = Tester.query.get_or_404(tester_id)
    
    if request.method == 'POST':
        try:
            name = request.form.get('name', '').strip()
            if not name:
                flash('Имя тестировщика обязательно.', 'error')
                return render_template('admin/tester_entities_form.html', tester=tester)
            
            existing = Tester.query.filter(Tester.name == name, Tester.tester_id != tester_id).first()
            if existing:
                flash('Тестировщик с таким именем уже существует.', 'error')
                return render_template('admin/tester_entities_form.html', tester=tester)
            
            old_name = tester.name
            tester.name = name
            tester.ip_address = request.form.get('ip_address', '').strip() or None
            tester.user_agent = request.form.get('user_agent', '').strip() or None
            tester.session_id = request.form.get('session_id', '').strip() or None
            tester.is_active = request.form.get('is_active') == 'on'
            
            db.session.commit()
            
            audit_logger.log(
                action='update',
                entity='Tester',
                entity_id=tester.tester_id,
                status='success',
                metadata={'old_name': old_name, 'new_name': tester.name}
            )
            
            flash(f'Тестировщик "{tester.name}" успешно обновлен.', 'success')
            return redirect(url_for('admin.admin_tester_entities'))
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error updating tester: {e}", exc_info=True)
            flash('Ошибка при обновлении тестировщика.', 'error')
            return render_template('admin/tester_entities_form.html', tester=tester)
    
    return render_template('admin/tester_entities_form.html', tester=tester)


@admin_bp.route('/admin/tester-entities/<tester_id>/delete', methods=['POST'])
@login_required
def admin_tester_entities_delete(tester_id):
    """Удаление тестировщика - только для создателя"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    tester = Tester.query.get_or_404(tester_id)
    tester_name = tester.name
    
    try:
        
        db.session.delete(tester)
        db.session.commit()
        
        audit_logger.log(
            action='delete',
            entity='Tester',
            entity_id=tester_id,
            status='success',
            metadata={'name': tester_name}
        )
        
        flash(f'Тестировщик "{tester_name}" успешно удален.', 'success')
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error deleting tester: {e}", exc_info=True)
        flash('Ошибка при удалении тестировщика.', 'error')
    
    return redirect(url_for('admin.admin_tester_entities'))


@admin_bp.route('/admin/tester-entities/delete-anonymous', methods=['POST'])
@login_required
def admin_tester_entities_delete_anonymous():
    """Массовое удаление всех записей Anonymous - только для создателя"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    try:
        anonymous_testers = Tester.query.filter_by(name='Anonymous').all()
        count = len(anonymous_testers)
        
        if count == 0:
            flash('Записи Anonymous не найдены.', 'info')
            return redirect(url_for('admin.admin_tester_entities'))
        
        for tester in anonymous_testers:
            db.session.delete(tester)
        
        db.session.commit()
        
        audit_logger.log(
            action='bulk_delete',
            entity='Tester',
            entity_id=None,
            status='success',
            metadata={'count': count, 'name_filter': 'Anonymous'}
        )
        
        flash(f'Удалено {count} автоматически созданных записей «Anonymous».', 'success')
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error deleting anonymous testers: {e}", exc_info=True)
        flash('Ошибка при удалении записей Anonymous.', 'error')
    
    return redirect(url_for('admin.admin_tester_entities'))

@admin_bp.route('/admin/topics')
@login_required
def admin_topics():
    """Управление темами (только для создателя)"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    topics = Topic.query.order_by(Topic.name).all()
    count_rows = (
        db.session.query(task_topics.c.topic_id, db.func.count(task_topics.c.task_id))
        .group_by(task_topics.c.topic_id)
        .all()
    )
    tasks_count_by_topic = {int(tid): int(cnt) for tid, cnt in count_rows}
    subject_titles = {}
    try:
        from core.db_models import Course
        subject_titles = {int(c.id): c.title for c in Course.query.all()}
    except Exception:
        subject_titles = {}
    for topic in topics:
        topic.tasks_count = tasks_count_by_topic.get(int(topic.topic_id), 0)
        topic.subject_label = subject_titles.get(int(topic.subject_id), '') if getattr(topic, 'subject_id', None) else ''

    return render_template(
        'sandbox/admin/topics.html',
        topics=topics,
        tasks_count_by_topic=tasks_count_by_topic,
    )

@admin_bp.route('/admin/topics/create', methods=['POST'])
@login_required
@csrf.exempt  # Исключаем из CSRF для AJAX запросов
def admin_topic_create():
    """Создание новой темы"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    
    try:
        # V2-form may submit a regular HTML form while API clients use JSON.
        # `silent=True` keeps the form flow from becoming a 415/500 response.
        data = request.get_json(silent=True) or request.form
        name = (data.get('name') or '').strip()
        description = (data.get('description') or '').strip() or None
        
        if not name:
            return jsonify({'success': False, 'error': 'Название темы обязательно'}), 400
        
        existing = Topic.query.filter_by(name=name).first()
        if existing:
            return jsonify({'success': False, 'error': 'Тема с таким названием уже существует'}), 400
        
        topic = Topic(name=name, description=description)
        db.session.add(topic)
        db.session.commit()
        
        audit_logger.log(
            action='create_topic',
            entity='Topic',
            entity_id=topic.topic_id,
            status='success',
            metadata={'name': name}
        )
        
        return jsonify({'success': True, 'topic_id': topic.topic_id, 'name': topic.name})
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error creating topic: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

@admin_bp.route('/admin/topics/<int:topic_id>/edit', methods=['POST'])
@login_required
@csrf.exempt
def admin_topic_edit(topic_id):
    """Редактирование темы"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    try:
        topic = db.session.get(Topic, topic_id)
        if not topic:
            return jsonify({'success': False, 'error': 'Тема не найдена'}), 404
        data = request.get_json(silent=True) or request.form
        name = (data.get('name') or '').strip()
        description = (data.get('description') or '').strip() or None
        if not name:
            return jsonify({'success': False, 'error': 'Название темы обязательно'}), 400
        dup = Topic.query.filter(Topic.name == name, Topic.topic_id != topic_id).first()
        if dup:
            return jsonify({'success': False, 'error': 'Тема с таким названием уже существует'}), 400
        topic.name = name
        topic.description = description
        db.session.commit()
        audit_logger.log(action='edit_topic', entity='Topic', entity_id=topic_id, status='success', metadata={'name': name})
        return jsonify({'success': True, 'topic_id': topic.topic_id, 'name': topic.name, 'description': topic.description})
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error editing topic: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

@admin_bp.route('/admin/topics/<int:topic_id>/delete', methods=['POST'])
@login_required
@csrf.exempt  # Исключаем из CSRF для AJAX запросов
def admin_topic_delete(topic_id):
    """Удаление темы"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    
    try:
        topic = Topic.query.get_or_404(topic_id)
        name = topic.name
        db.session.delete(topic)
        db.session.commit()
        
        audit_logger.log(
            action='delete_topic',
            entity='Topic',
            entity_id=topic_id,
            status='success',
            metadata={'name': name}
        )
        
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error deleting topic: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


def _normalize_tg_handle(raw_handle: str | None) -> str:
    return str(raw_handle or '').lstrip('@').strip()


def _cleanup_user_dependencies_for_delete(user_id: int) -> int:
    """Safely remove or detach FK dependencies before deleting a User (no schema changes).

    Returns the number of AuditLog rows preserved with user_id=NULL.
    """
    from sqlalchemy.exc import SQLAlchemyError
    from core import db_models as dm

    retained_logs = db.session.execute(
        update(AuditLog).where(AuditLog.user_id == user_id).values(user_id=None)
    ).rowcount or 0

    # Referral codes: delete usages referencing this user's codes FIRST, then the codes,
    # because ReferralCodes.creator_id is NOT NULL and ReferralUsage.referral_code_id is NOT NULL.
    ref_code_ids = [
        row[0]
        for row in db.session.query(dm.ReferralCode.id)
        .filter(dm.ReferralCode.creator_id == user_id)
        .all()
    ]
    if ref_code_ids:
        dm.ReferralUsage.query.filter(
            dm.ReferralUsage.referral_code_id.in_(ref_code_ids)
        ).delete(synchronize_session=False)
    dm.ReferralUsage.query.filter_by(user_id=user_id).delete(synchronize_session=False)
    if ref_code_ids:
        dm.ReferralCode.query.filter(
            dm.ReferralCode.id.in_(ref_code_ids)
        ).delete(synchronize_session=False)

    # Family / enrollment / teacher links
    FamilyTie.query.filter(
        (FamilyTie.parent_id == user_id) | (FamilyTie.student_id == user_id)
    ).delete(synchronize_session=False)
    Enrollment.query.filter(
        (Enrollment.student_id == user_id) | (Enrollment.tutor_id == user_id)
    ).delete(synchronize_session=False)
    if hasattr(dm, 'TeacherStudent'):
        dm.TeacherStudent.query.filter(
            (dm.TeacherStudent.student_id == user_id) | (dm.TeacherStudent.teacher_id == user_id)
        ).delete(synchronize_session=False)
    if hasattr(dm, 'TeacherProfile'):
        dm.TeacherProfile.query.filter_by(user_id=user_id).delete(synchronize_session=False)

    # Student record and its children
    student_rec = Student.query.filter_by(user_id=user_id).first()
    if student_rec:
        sid = student_rec.student_id
        for model_name in (
            'StudentCourseEnrollment',
            'GroupStudent',
            'StudentTaskStatistics',
            'StudentDiagnosticCheckpoint',
            'StudentExamResult',
        ):
            model = getattr(dm, model_name, None)
            if model is not None and hasattr(model, 'student_id'):
                model.query.filter_by(student_id=sid).delete(synchronize_session=False)
        for sub in Submission.query.filter_by(student_id=sid).all():
            db.session.delete(sub)
        db.session.flush()
        db.session.delete(student_rec)
        db.session.flush()

    # QA items owned/reported by this user
    if hasattr(dm, 'QATask') and hasattr(dm, 'QAComment'):
        qa_task_ids = [
            row[0]
            for row in db.session.query(dm.QATask.id)
            .filter(dm.QATask.reporter_id == user_id)
            .all()
        ]
        if qa_task_ids:
            dm.QAComment.query.filter(dm.QAComment.task_id.in_(qa_task_ids)).delete(synchronize_session=False)
            dm.QATask.query.filter(dm.QATask.id.in_(qa_task_ids)).delete(synchronize_session=False)
        dm.QAComment.query.filter_by(author_id=user_id).delete(synchronize_session=False)
        if hasattr(dm.QATask, 'assignee_id'):
            dm.QATask.query.filter_by(assignee_id=user_id).update({'assignee_id': None}, synchronize_session=False)

    # Standard per-user rows
    for model_name in (
        'UserSubscription',
        'UserNotification',
        'UserRole',
        'UserConsent',
        'BotAdmin',
        'TelegramDelivery',
        'TelegramLinkToken',
        'TelegramStartLead',
        'MiroUserToken',
        'Reminder',
        'UserMastery',
        'AnalyticsEvent',
        'UserTaskMMR',
        'RematchQueue',
        'StudentWorkspaceFile',
        'TaskCanvasDrawing',
        'PlatformBugReport',
        'TrainerSession',
        'TrainerLlmLog',
    ):
        model = getattr(dm, model_name, None)
        if model is not None and hasattr(model, 'user_id'):
            model.query.filter_by(user_id=user_id).delete(synchronize_session=False)

    # Comments and nullable references
    if hasattr(dm, 'SubmissionComment'):
        dm.SubmissionComment.query.filter_by(author_id=user_id).delete(synchronize_session=False)
    if hasattr(dm, 'LessonMessage'):
        dm.LessonMessage.query.filter_by(author_user_id=user_id).delete(synchronize_session=False)
    if hasattr(dm, 'LessonTaskTeacherComment'):
        dm.LessonTaskTeacherComment.query.filter_by(author_user_id=user_id).delete(synchronize_session=False)
    if hasattr(dm, 'CallRequest'):
        dm.CallRequest.query.filter_by(created_by_user_id=user_id).delete(synchronize_session=False)
    if hasattr(dm, 'GroupStudent') and hasattr(dm.GroupStudent, 'added_by_user_id'):
        dm.GroupStudent.query.filter_by(added_by_user_id=user_id).update({'added_by_user_id': None}, synchronize_session=False)
    if hasattr(dm, 'TheoryFeedback') and hasattr(dm.TheoryFeedback, 'user_id'):
        dm.TheoryFeedback.query.filter_by(user_id=user_id).update({'user_id': None}, synchronize_session=False)
    if hasattr(dm, 'LessonParticipantBan'):
        dm.LessonParticipantBan.query.filter_by(user_id=user_id).delete(synchronize_session=False)
        if hasattr(dm.LessonParticipantBan, 'banned_by_user_id'):
            dm.LessonParticipantBan.query.filter_by(banned_by_user_id=user_id).update(
                {'banned_by_user_id': None}, synchronize_session=False
            )
    if hasattr(dm, 'Lesson'):
        dm.Lesson.query.filter_by(teacher_id=user_id).update({'teacher_id': None}, synchronize_session=False)
    if hasattr(dm, 'UserProfile'):
        dm.UserProfile.query.filter_by(user_id=user_id).delete(synchronize_session=False)

    # Best-effort safety sweep: inspect all remaining tables referencing Users.id
    # for any forgotten nullable/NOT-NULL FK so deletions never crash with NotNullViolation.
    try:
        from sqlalchemy import inspect as sa_inspect
        from sqlalchemy.sql import delete as sa_delete
        inspector_metadata = db.Model.metadata
        for tbl in inspector_metadata.sorted_tables[::-1]:
            if tbl.name in ('Users', 'AuditLogs'):
                continue
            for fk in tbl.foreign_keys:
                if fk.column.table.name == 'Users' and fk.column.name == 'id':
                    col = fk.parent
                    try:
                        with db.session.begin_nested():
                            if col.nullable:
                                db.session.execute(
                                    update(tbl).where(col == user_id).values({col.name: None})
                                )
                            else:
                                db.session.execute(
                                    sa_delete(tbl).where(col == user_id)
                                )
                    except SQLAlchemyError:
                        # Savepoint rolled back; outer transaction remains clean.
                        pass
    except Exception:
        pass

    db.session.flush()
    return int(retained_logs)


@admin_bp.route('/admin/users/<int:user_id>/delete', methods=['POST'])
@login_required
@require_permission('user.delete')
def admin_user_delete(user_id):
    """Удаление пользователя с полным каскадом. Возвращает JSON при AJAX или 302 редирект."""
    wants_json = (
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or request.is_json
        or request.accept_mimetypes.accept_json
    )
    if not (current_user.is_admin() or current_user.is_creator()):
        if wants_json:
            return jsonify({'success': False, 'message': 'Forbidden'}), 403
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))

    user = User.query.get_or_404(user_id)
    if user.is_creator() or is_reserved_creator(user):
        if wants_json:
            return jsonify({'success': False, 'message': 'Нельзя удалить создателя.'}), 400
        flash('Нельзя удалить создателя.', 'error')
        return redirect(url_for('admin.admin_users'))

    if Assignment.query.filter_by(created_by_id=user_id).limit(1).first():
        if wants_json:
            return jsonify({'success': False, 'message': 'Нельзя удалить: у пользователя есть созданные работы.'}), 400
        flash('Нельзя удалить: у пользователя есть созданные работы. Сначала передайте или удалите их.', 'error')
        return redirect(url_for('admin.admin_users'))

    username = user.username
    try:
        from sqlalchemy.exc import IntegrityError
        retained_logs = _cleanup_user_dependencies_for_delete(user_id)
        db.session.delete(user)
        db.session.commit()

        try:
            from app.realtime.events import emit_admin_event, emit_auth_force_logout
            emit_auth_force_logout(user_id, reason='deleted', message='Аккаунт удалён', actor_id=current_user.id)
            emit_admin_event(
                'admin.user_deleted',
                entity_kind='user',
                entity_id=user_id,
                payload={'user_id': user_id, 'username': username},
                actor_id=current_user.id,
            )
        except Exception:
            pass

        audit_logger.log(
            action='delete_user',
            entity='User',
            entity_id=user_id,
            status='success',
            metadata={'username': username, 'retained_logs': retained_logs}
        )

        if wants_json:
            return jsonify({'success': True, 'message': f'Пользователь «{username}» удалён.'})

        flash(f'Пользователь «{username}» удалён; записи аудита сохранены ({retained_logs}).', 'success')
    except IntegrityError as e:
        db.session.rollback()
        logger.warning("IntegrityError deleting user %s: %s", user_id, e)
        msg = 'Нельзя удалить пользователя: существуют защищённые связанные записи. Вместо удаления можно заблокировать аккаунт.'
        if wants_json:
            return jsonify({'success': False, 'message': msg}), 409
        flash(msg, 'error')
    except Exception as e:
        db.session.rollback()
        logger.exception("Error deleting user %s: %s", user_id, e)
        msg = 'Не удалось удалить пользователя из-за внутренней ошибки сервера.'
        if wants_json:
            return jsonify({'success': False, 'message': msg}), 500
        flash(msg, 'error')

    return redirect(url_for('admin.admin_users'))


@admin_bp.route('/admin/users/graph_data', methods=['GET'], endpoint='admin_users_graph_data_1')
@admin_bp.route('/admin/api/user-graph', methods=['GET'], endpoint='admin_users_graph_data_2')
@login_required
def admin_users_graph_data():
    """Возвращает узлы и ребра графа пользователей для Vis.js"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'error': 'Forbidden'}), 403

    users = User.query.all()
    nodes = []
    color_map = {
        'teacher': '#8B5CF6',
        'tutor': '#8B5CF6',
        'student': '#3B82F6',
        'parent': '#F59E0B',
        'admin': '#F43F5E',
        'creator': '#1E293B',
        'tester': '#10B981'
    }

    for u in users:
        role = (u.role or 'student').lower()
        color = color_map.get(role, '#64748B')
        nodes.append({
            'id': u.id,
            'label': f"{u.full_name or u.username}\n({role.upper()})",
            'shape': 'dot',
            'color': color,
            'font': {'color': '#1E293B'}
        })

    edges = []
    try:
        from core.db_models import FamilyTie
        ties = FamilyTie.query.all()
        for t in ties:
            edges.append({
                'from': t.parent_id,
                'to': t.student_id,
                'label': 'PARENT',
                'color': {'color': '#F59E0B'}
            })
    except Exception as e:
        logger.warning(f"Error building family tie graph edges: {e}")

    try:
        from core.db_models import Enrollment
        enrollments = Enrollment.query.all()
        for e in enrollments:
            if hasattr(e, 'tutor_id') and hasattr(e, 'student_id'):
                edges.append({
                    'from': e.tutor_id,
                    'to': e.student_id,
                    'label': 'TEACHER',
                    'color': {'color': '#8B5CF6'}
                })
    except Exception as e:
        logger.warning(f"Error building enrollment graph edges: {e}")

    return jsonify({'nodes': nodes, 'edges': edges})


def _collect_existing_avatar_files() -> set[str]:
    avatar_roots = []
    av_cfg_root = current_app.config.get('AVATAR_UPLOAD_ROOT')
    if av_cfg_root:
        avatar_roots.append(av_cfg_root)
    avatar_roots.extend([
        os.path.join(os.path.dirname(current_app.root_path), 'uploads', 'avatars'),
        os.path.join(os.path.dirname(current_app.root_path), 'static', 'uploads', 'avatars'),
        os.path.join(current_app.root_path, 'static', 'uploads', 'avatars'),
        os.path.join(current_app.root_path, 'uploads', 'avatars'),
    ])
    found: set[str] = set()
    for av_root in avatar_roots:
        try:
            if av_root and os.path.isdir(av_root):
                found.update(os.listdir(av_root))
        except OSError:
            continue
    return found


def _avatar_url_exists(raw_url: str | None, existing_files: set[str] | None = None) -> bool:
    raw_av = (raw_url or '').strip()
    if not raw_av or 'default-avatar' in raw_av:
        return False
    if raw_av.startswith(('http://', 'https://')):
        return True
    base_av = os.path.basename(raw_av.split('?', 1)[0])
    if not base_av:
        return False
    pool = existing_files if existing_files is not None else _collect_existing_avatar_files()
    return base_av in pool


@admin_bp.context_processor
def _admin_avatar_context():
    def admin_avatar_url(user_obj) -> str:
        fallback = url_for('static', filename='images/default-avatar.svg')
        if not user_obj or not getattr(user_obj, 'is_authenticated', True):
            return fallback
        raw_av = (getattr(user_obj, 'avatar_url', None) or '').strip()
        if raw_av and _avatar_url_exists(raw_av):
            return raw_av
        return fallback
    return {'admin_avatar_url': admin_avatar_url}


@admin_bp.route('/admin/users')
@login_required
def admin_users():
    """Управление пользователями (RBAC) - список всех пользователей. Учитываются роли из UserRole и User.role."""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Администратор" или "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    try:
        role_filter = request.args.get('role')
        is_active_filter = request.args.get('is_active')
        
        from app.auth.registration_approval import (
            PENDING_MARKER,
            is_registration_approval_required,
            is_suspicious_registration,
            pending_users_query,
        )
        from app.utils.qa_visibility import apply_user_qa_filter
        active_tab = (request.args.get('tab') or 'users').strip().lower()
        if active_tab not in ('users', 'pending'):
            active_tab = 'users'

        pending_raw = pending_users_query().order_by(User.created_at.desc()).all()
        pending_ids = [u.id for u in pending_raw]
        pending_profiles = {}
        if pending_ids:
            from app.models import UserProfile
            for prof in UserProfile.query.filter(UserProfile.user_id.in_(pending_ids)).all():
                pending_profiles[prof.user_id] = prof
        pending_items = []
        for pu in pending_raw:
            prof = pending_profiles.get(pu.id)
            disp_name = ''
            if prof:
                disp_name = ' '.join(p for p in [getattr(prof, 'first_name', None), getattr(prof, 'last_name', None)] if p).strip()
            disp_name = disp_name or getattr(pu, 'full_name', None) or pu.username
            flagged, reason = is_suspicious_registration(pu.username, pu.email, disp_name)
            pending_items.append({
                'id': pu.id,
                'username': pu.username,
                'full_name': disp_name,
                'email': pu.email or '',
                'role': pu.role,
                'created_at': pu.created_at,
                'suspicious': flagged,
                'suspicious_reason': reason,
            })
        approval_required = is_registration_approval_required()

        non_pending_filter = or_(User.custom_status.is_(None), User.custom_status != PENDING_MARKER)
        query = apply_user_qa_filter(User.query, actor=current_user).filter(non_pending_filter)
        if role_filter:
            ids_with_role = db.session.query(UserRole.user_id).filter(UserRole.role == role_filter).distinct()
            query = query.filter(
                (User.role == role_filter) | (User.id.in_(ids_with_role))
            )
        if is_active_filter is not None:
            is_active = is_active_filter.lower() == 'true'
            query = query.filter(User.is_active == is_active)

        users = query.order_by(User.created_at.desc()).all()
        user_ids = [u.id for u in users]
        tg_map = {}
        sub_map = {}
        if user_ids:
            from app.models import UserProfile, UserSubscription
            for prof in UserProfile.query.filter(
                UserProfile.user_id.in_(user_ids),
                UserProfile.telegram_chat_id.isnot(None),
            ).all():
                tg_map[prof.user_id] = {
                    'chat_id': prof.telegram_chat_id,
                    'username': _normalize_tg_handle(prof.telegram_id),
                    'enabled': bool(prof.telegram_notifications_enabled),
                }
            student_bal_map = {
                st.user_id: int(st.lessons_balance or 0)
                for st in Student.query.filter(Student.user_id.in_(user_ids)).all()
                if st.user_id is not None
            }
            for sub in UserSubscription.query.filter(
                UserSubscription.user_id.in_(user_ids),
                UserSubscription.status == 'active',
            ).all():
                cur = sub_map.setdefault(sub.user_id, {'count': 0, 'lessons_remaining': 0})
                cur['count'] += 1
                cur['lessons_remaining'] += int(sub.lessons_remaining or 0)
            for uid, bal in student_bal_map.items():
                cur = sub_map.setdefault(uid, {'count': 0, 'lessons_remaining': 0})
                cur['lessons_remaining'] = bal

        role_stats = {}
        for role in ['creator', 'chief_admin', 'admin', 'tutor', 'student', 'parent', 'tester', 'chief_tester', 'designer', 'content_maker']:
            subq = db.session.query(UserRole.user_id).filter(UserRole.role == role).distinct()
            role_stats[role] = apply_user_qa_filter(
                db.session.query(User.id).filter((User.role == role) | (User.id.in_(subq))),
                actor=current_user,
            ).distinct().count()

        environment = os.environ.get('ENVIRONMENT', 'local')
        is_sandbox = _is_sandbox(environment)

        base_users_q = apply_user_qa_filter(User.query, actor=current_user).filter(non_pending_filter)
        role_counts = {
            'student': base_users_q.filter(User.role == 'student').count(),
            'teacher': base_users_q.filter((User.role == 'teacher') | (User.role == 'tutor')).count(),
            'parent': base_users_q.filter(User.role == 'parent').count(),
            'chief_admin': base_users_q.filter(User.role == 'chief_admin').count(),
            'admin': base_users_q.filter(User.role == 'admin').count(),
            'creator': base_users_q.filter(User.role == 'creator').count(),
            'chief_tester': base_users_q.filter(User.role == 'chief_tester').count(),
            'tester': base_users_q.filter(User.role == 'tester').count(),
            'content_maker': base_users_q.filter(User.role == 'content_maker').count(),
            'designer': base_users_q.filter(User.role == 'designer').count(),
        }
        existing_avatar_files = _collect_existing_avatar_files()
        valid_avatar_user_ids = {
            u.id for u in users
            if _avatar_url_exists(getattr(u, 'avatar_url', None), existing_avatar_files)
        }

        return render_template('sandbox/admin/users.html',
                             users=users,
                             role_counts=role_counts,
                             role_filter=role_filter,
                             is_active_filter=is_active_filter,
                             role_stats=role_stats,
                             tg_map=tg_map,
                             sub_map=sub_map,
                             valid_avatar_user_ids=valid_avatar_user_ids,
                             pending_items=pending_items,
                             pending_count=len(pending_items),
                             approval_required=approval_required,
                             active_tab=active_tab,
                             is_sandbox=is_sandbox)
    except Exception as e:
        logger.error(f"Error in admin_users: {e}", exc_info=True)
        flash(f'Ошибка при загрузке пользователей: {str(e)}', 'error')
        return _remote_admin_redirect()


@admin_bp.route('/admin/users/settings/registration-approval', methods=['POST'])
@login_required
def admin_toggle_registration_approval():
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'ok': False, 'success': False, 'message': 'Доступ запрещён'}), 403
    from app.auth.registration_approval import set_registration_approval_required
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get('enabled'))
    val = set_registration_approval_required(enabled)
    audit_logger.log(
        action='registration_approval_setting_updated',
        entity='SystemSetting',
        status='success',
        metadata={'enabled': val, 'actor_id': current_user.id},
    )
    return jsonify({
        'ok': True,
        'success': True,
        'enabled': val,
        'message': 'Одобрение регистраций включено' if val else 'Одобрение регистраций отключено',
    })


def _approve_single_pending_user(user_id: int) -> tuple[bool, str]:
    from app.auth.registration_approval import is_user_pending_approval
    u = db.session.get(User, int(user_id))
    if not u:
        return False, 'Заявка не найдена'
    if not is_user_pending_approval(u):
        return False, 'Пользователь не находится в очереди ожидания'
    u.is_active = True
    u.custom_status = None
    st = Student.query.filter_by(user_id=u.id).first()
    if st:
        st.is_active = True
    db.session.commit()
    try:
        from app.realtime.events import emit_admin_event
        emit_admin_event(
            'admin.application_updated',
            entity_kind='user',
            entity_id=u.id,
            payload={'user_id': u.id, 'username': u.username, 'role': u.role, 'decision': 'approved'},
            actor_id=current_user.id,
        )
    except Exception:
        pass
    audit_logger.log(
        action='registration_approved',
        entity='User',
        entity_id=u.id,
        status='success',
        metadata={'username': u.username, 'role': u.role, 'approved_by': current_user.id},
    )
    return True, f'Пользователь @{u.username} одобрен'


def _reject_single_pending_user(user_id: int) -> tuple[bool, str]:
    from app.auth.registration_approval import is_user_pending_approval
    u = db.session.get(User, int(user_id))
    if not u:
        return False, 'Заявка не найдена'
    if not is_user_pending_approval(u):
        return False, 'Пользователь не находится в очереди ожидания'
    uname = u.username
    uid = u.id
    role = u.role
    try:
        _cleanup_user_dependencies_for_delete(uid)
        db.session.delete(u)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.warning('Failed to delete rejected pending user %s: %s', uid, exc)
        return False, 'Не удалось удалить заявку'
    try:
        from app.realtime.events import emit_admin_event
        emit_admin_event(
            'admin.application_updated',
            entity_kind='user',
            entity_id=uid,
            payload={'user_id': uid, 'username': uname, 'role': role, 'decision': 'rejected'},
            actor_id=current_user.id,
        )
    except Exception:
        pass
    audit_logger.log(
        action='registration_rejected',
        entity='User',
        entity_id=uid,
        status='success',
        metadata={'username': uname, 'role': role, 'rejected_by': current_user.id},
    )
    return True, f'Заявка @{uname} отклонена и удалена'


@admin_bp.route('/admin/users/pending/<int:user_id>/approve', methods=['POST'])
@login_required
def admin_approve_pending_user(user_id: int):
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'ok': False, 'success': False, 'message': 'Доступ запрещён'}), 403
    ok, msg = _approve_single_pending_user(user_id)
    return jsonify({'ok': ok, 'success': ok, 'message': msg}), (200 if ok else 400)


@admin_bp.route('/admin/users/pending/<int:user_id>/reject', methods=['POST'])
@login_required
def admin_reject_pending_user(user_id: int):
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'ok': False, 'success': False, 'message': 'Доступ запрещён'}), 403
    ok, msg = _reject_single_pending_user(user_id)
    return jsonify({'ok': ok, 'success': ok, 'message': msg}), (200 if ok else 400)


@admin_bp.route('/admin/users/pending/bulk', methods=['POST'])
@login_required
def admin_bulk_pending_users():
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'ok': False, 'success': False, 'message': 'Доступ запрещён'}), 403
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or '').strip().lower()
    raw_ids = data.get('user_ids') or []
    if action not in ('approve', 'reject') or not isinstance(raw_ids, list):
        return jsonify({'ok': False, 'success': False, 'message': 'Некорректные параметры'}), 400
    done = 0
    for rid in raw_ids:
        try:
            uid = int(rid)
        except (TypeError, ValueError):
            continue
        ok, _ = (_approve_single_pending_user(uid) if action == 'approve' else _reject_single_pending_user(uid))
        if ok:
            done += 1
    label = 'Одобрено' if action == 'approve' else 'Отклонено'
    return jsonify({'ok': True, 'success': True, 'count': done, 'message': f'{label} заявок: {done}'})


@admin_bp.route('/admin/users/graph-data')
@login_required
def admin_users_graph_data():
    """JSON: граф связей (tutor->student Enrollment, parent->student FamilyTie) для админки."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'Access denied'}), 403

    try:
        include_inactive = str(request.args.get('include_inactive', 'true')).lower() == 'true'
        all_enrollments = str(request.args.get('all_enrollments', 'false')).lower() == 'true'
        roles_raw = (request.args.get('roles') or '').strip()
        roles = [r.strip() for r in roles_raw.split(',') if r.strip()] if roles_raw else ['tutor', 'student', 'parent']
        roles = [r for r in roles if r in ('creator', 'chief_admin', 'admin', 'tutor', 'student', 'parent', 'tester', 'chief_tester', 'designer', 'content_maker')]
        if not roles:
            roles = ['tutor', 'student', 'parent']

        from app.utils.qa_visibility import apply_user_qa_filter
        q = apply_user_qa_filter(User.query.filter(User.role.in_(roles)), actor=current_user)
        if not include_inactive:
            q = q.filter(User.is_active == True)  # noqa: E712
        users = q.order_by(User.username.asc()).all()
        user_ids = [u.id for u in users]

        profiles = UserProfile.query.filter(UserProfile.user_id.in_(user_ids)).all() if user_ids else []
        profiles_by_user_id = {p.user_id: p for p in profiles}

        nodes = []
        for u in users:
            p = profiles_by_user_id.get(u.id)
            display_name = (f"{(p.first_name or '').strip()} {(p.last_name or '').strip()}").strip() if p else ''
            nodes.append({
                'id': u.id,
                'username': u.username,
                'role': u.role,
                'is_active': bool(u.is_active),
                'is_qa_pool': bool(getattr(u, 'is_qa_pool', False)),
                'display_name': display_name or None,
                'timezone': (p.timezone if p else None),
            })

        def _enr_rank(status: str) -> int:
            s = (status or '').strip().lower()
            if s == 'active':
                return 2
            if s == 'paused':
                return 1
            if s == 'archived':
                return 0
            return 1

        enr_q = Enrollment.query
        try:
            enr_q = enr_q.filter(Enrollment.status != 'archived')
        except Exception:
            pass
        enrollments = enr_q.all()

        if all_enrollments:
            enrollment_edges = [{
                'enrollment_id': e.enrollment_id,
                'from_id': e.tutor_id,
                'to_id': e.student_id,
                'subject': e.subject,
                'status': getattr(e, 'status', None) or 'active',
            } for e in enrollments if (e.tutor_id in user_ids and e.student_id in user_ids)]
        else:
            best_by_pair = {}
            for e in enrollments:
                if e.tutor_id not in user_ids or e.student_id not in user_ids:
                    continue
                key = (e.tutor_id, e.student_id)
                cur = best_by_pair.get(key)
                if not cur:
                    best_by_pair[key] = e
                    continue
                e_score = (_enr_rank(getattr(e, 'status', None)), getattr(e, 'updated_at', None) or getattr(e, 'created_at', None))
                c_score = (_enr_rank(getattr(cur, 'status', None)), getattr(cur, 'updated_at', None) or getattr(cur, 'created_at', None))
                if e_score > c_score:
                    best_by_pair[key] = e
            enrollment_edges = [{
                'enrollment_id': e.enrollment_id,
                'from_id': e.tutor_id,
                'to_id': e.student_id,
                'subject': e.subject,
                'status': getattr(e, 'status', None) or 'active',
            } for e in best_by_pair.values()]

        ties = get_all_family_ties()
        family_edges = [{
            'tie_id': t.tie_id,
            'from_id': t.parent_id,
            'to_id': t.student_id,
            'access_level': t.access_level,
            'is_confirmed': bool(t.is_confirmed),
        } for t in ties if (t.parent_id in user_ids and t.student_id in user_ids)]

        return jsonify({
            'success': True,
            'nodes': nodes,
            'enrollments': enrollment_edges,
            'family_ties': family_edges,
        })
    except Exception as e:
        logger.error(f"Error in admin_users_graph_data: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/admin/api/family-ties/<int:tie_id>', methods=['POST', 'DELETE'])
@login_required
def admin_api_family_tie_manage(tie_id: int):
    """AJAX: обновить/удалить FamilyTie (для графа)."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'Access denied'}), 403

    tie = FamilyTie.query.get_or_404(tie_id)
    try:
        if request.method == 'DELETE':
            db.session.delete(tie)
            db.session.commit()
            return jsonify({'success': True})

        data = request.get_json(silent=True) or {}
        access_level = (data.get('access_level') or '').strip() or None
        is_confirmed = data.get('is_confirmed')
        if access_level is not None:
            allowed = {'full', 'financial_only', 'schedule_only'}
            if access_level not in allowed:
                return jsonify({'success': False, 'error': f'invalid access_level: {access_level}'}), 400
            tie.access_level = access_level
        if is_confirmed is not None:
            tie.is_confirmed = bool(is_confirmed)
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error in admin_api_family_tie_manage: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/admin/api/enrollments/<int:enrollment_id>', methods=['POST', 'DELETE'])
@login_required
def admin_api_enrollment_manage(enrollment_id: int):
    """AJAX: обновить/удалить Enrollment (для графа)."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'Access denied'}), 403

    enrollment = Enrollment.query.get_or_404(enrollment_id)
    try:
        if request.method == 'DELETE':
            db.session.delete(enrollment)
            db.session.commit()
            return jsonify({'success': True})

        data = request.get_json(silent=True) or {}
        status = (data.get('status') or '').strip() or None
        subject = (data.get('subject') or '').strip() or None
        if subject is not None:
            enrollment.subject = subject
        if status is not None:
            allowed = {'active', 'paused', 'archived'}
            if status not in allowed:
                return jsonify({'success': False, 'error': f'invalid status: {status}'}), 400
            enrollment.status = status
            try:
                enrollment.is_active = (status == 'active')
            except Exception:
                pass
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error in admin_api_enrollment_manage: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/admin/api/family-ties', methods=['POST'])
@login_required
def admin_api_family_tie_create():
    """AJAX: создать FamilyTie (для графа)."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'Access denied'}), 403

    try:
        data = request.get_json(silent=True) or {}
        parent_id = data.get('parent_id')
        if parent_id is not None:
            try:
                parent_id = int(parent_id)
            except (ValueError, TypeError):
                parent_id = None
        student_id = data.get('student_id')
        if student_id is not None:
            try:
                student_id = int(student_id)
            except (ValueError, TypeError):
                student_id = None
        access_level = (data.get('access_level') or 'full').strip()
        is_confirmed = data.get('is_confirmed', True)

        if not parent_id or not student_id:
            return jsonify({'success': False, 'error': 'parent_id and student_id are required'}), 400

        parent = User.query.get(parent_id)
        student = User.query.get(student_id)
        if not parent or not student:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        if not parent.is_parent():
            return jsonify({'success': False, 'error': 'User is not a parent'}), 400
        if not student.is_student():
            return jsonify({'success': False, 'error': 'User is not a student'}), 400

        existing = get_family_tie_between(parent_id, student_id)
        if existing:
            return jsonify({'success': False, 'error': 'Family tie already exists'}), 409

        allowed = {'full', 'financial_only', 'schedule_only'}
        if access_level not in allowed:
            return jsonify({'success': False, 'error': f'invalid access_level: {access_level}'}), 400

        tie = FamilyTie(
            parent_id=parent_id,
            student_id=student_id,
            access_level=access_level,
            is_confirmed=bool(is_confirmed)
        )
        db.session.add(tie)
        db.session.commit()
        return jsonify({
            'success': True,
            'tie': {
                'tie_id': tie.tie_id,
                'parent_id': tie.parent_id,
                'student_id': tie.student_id,
                'access_level': tie.access_level,
                'is_confirmed': bool(tie.is_confirmed),
            }
        })
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error in admin_api_family_tie_create: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/admin/api/enrollments', methods=['POST'])
@login_required
def admin_api_enrollment_create():
    """AJAX: создать Enrollment (для графа)."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'error': 'Access denied'}), 403

    try:
        data = request.get_json(silent=True) or {}
        tutor_id = data.get('tutor_id')
        if tutor_id is not None:
            try:
                tutor_id = int(tutor_id)
            except (ValueError, TypeError):
                tutor_id = None
        student_id = data.get('student_id')
        if student_id is not None:
            try:
                student_id = int(student_id)
            except (ValueError, TypeError):
                student_id = None
        subject = (data.get('subject') or 'GENERAL').strip()
        status = (data.get('status') or 'active').strip()

        if not tutor_id or not student_id:
            return jsonify({'success': False, 'error': 'tutor_id and student_id are required'}), 400

        tutor = User.query.get(tutor_id)
        student = User.query.get(student_id)
        if not tutor or not student:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        if not tutor.is_tutor():
            return jsonify({'success': False, 'error': 'User is not a tutor'}), 400
        if not student.is_student():
            return jsonify({'success': False, 'error': 'User is not a student'}), 400

        allowed = {'active', 'paused', 'archived'}
        if status not in allowed:
            return jsonify({'success': False, 'error': f'invalid status: {status}'}), 400

        enrollment = Enrollment(
            tutor_id=tutor_id,
            student_id=student_id,
            subject=subject,
            status=status
        )
        try:
            enrollment.is_active = (status == 'active')
        except Exception:
            pass
        db.session.add(enrollment)
        db.session.commit()
        return jsonify({
            'success': True,
            'enrollment': {
                'enrollment_id': enrollment.enrollment_id,
                'tutor_id': enrollment.tutor_id,
                'student_id': enrollment.student_id,
                'subject': enrollment.subject,
                'status': getattr(enrollment, 'status', None) or 'active',
            }
        })
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error in admin_api_enrollment_create: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@admin_bp.route('/admin/users/<int:user_id>/family-tie/add', methods=['POST'])
@login_required
def admin_user_family_tie_add(user_id):
    """Добавление семейной связи для пользователя"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('admin.admin_users'))
    
    user = User.query.get_or_404(user_id)
    
    try:
        logger.info(f"Adding family tie for user {user_id}, role: {user.role}, form data: {dict(request.form)}")
        
        if user.is_student():
            parent_id = request.form.get('parent_id', type=int)
            if not parent_id:
                flash('Выберите родителя.', 'error')
                return redirect(url_for('admin.admin_user_edit', user_id=user_id))
            
            access_level = request.form.get('access_level', 'full')
            is_confirmed = request.form.get('is_confirmed') == 'on'
            
            existing = get_family_tie_between(parent_id, user.id)
            if existing:
                flash('Связь уже существует.', 'warning')
                return redirect(url_for('admin.admin_user_edit', user_id=user_id))
            
            family_tie = FamilyTie(parent_id=parent_id, student_id=user.id, access_level=access_level, is_confirmed=is_confirmed)
            db.session.add(family_tie)
            db.session.commit()
            logger.info(f"Family tie created: parent_id={parent_id}, student_id={user.id}")
            flash('Семейная связь добавлена.', 'success')
        elif user.is_parent():
            student_id = request.form.get('student_id', type=int)
            if not student_id:
                flash('Выберите ученика.', 'error')
                return redirect(url_for('admin.admin_user_edit', user_id=user_id))
            
            access_level = request.form.get('access_level', 'full')
            is_confirmed = request.form.get('is_confirmed') == 'on'
            
            existing = get_family_tie_between(user.id, student_id)
            if existing:
                flash('Связь уже существует.', 'warning')
                return redirect(url_for('admin.admin_user_edit', user_id=user_id))
            
            family_tie = FamilyTie(parent_id=user.id, student_id=student_id, access_level=access_level, is_confirmed=is_confirmed)
            db.session.add(family_tie)
            db.session.commit()
            logger.info(f"Family tie created: parent_id={user.id}, student_id={student_id}")
            flash('Семейная связь добавлена.', 'success')
        else:
            flash('Семейные связи доступны только для учеников и родителей.', 'error')
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error adding family tie: {e}", exc_info=True)
        flash(f'Ошибка при добавлении связи: {str(e)}', 'error')
    
    return redirect(url_for('admin.admin_user_edit', user_id=user_id))


@admin_bp.route('/admin/users/<int:user_id>/enrollment/add', methods=['POST'])
@login_required
def admin_user_enrollment_add(user_id):
    """Добавление учебного контракта для пользователя"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('admin.admin_users'))
    
    user = User.query.get_or_404(user_id)
    
    try:
        logger.info(f"Adding enrollment for user {user_id}, role: {user.role}, form data: {dict(request.form)}")
        
        if user.is_student():
            tutor_id = request.form.get('tutor_id', type=int)
            subject = request.form.get('subject', '').strip()
            if not tutor_id or not subject:
                flash('Заполните все поля.', 'error')
                return redirect(url_for('admin.admin_user_edit', user_id=user_id))
            
            status = request.form.get('status', 'active')
            enrollment = Enrollment(student_id=user.id, tutor_id=tutor_id, subject=subject, status=status, is_active=(status == 'active'))
            db.session.add(enrollment)
            db.session.commit()
            logger.info(f"Enrollment created: student_id={user.id}, tutor_id={tutor_id}, subject={subject}")
            flash('Учебный контракт добавлен.', 'success')
        elif user.is_tutor():
            student_id = request.form.get('student_id', type=int)
            subject = request.form.get('subject', '').strip()
            if not student_id or not subject:
                flash('Заполните все поля.', 'error')
                return redirect(url_for('admin.admin_user_edit', user_id=user_id))
            
            status = request.form.get('status', 'active')
            enrollment = Enrollment(student_id=student_id, tutor_id=user.id, subject=subject, status=status, is_active=(status == 'active'))
            db.session.add(enrollment)
            db.session.commit()
            logger.info(f"Enrollment created: student_id={student_id}, tutor_id={user.id}, subject={subject}")
            flash('Учебный контракт добавлен.', 'success')
        else:
            flash('Учебные контракты доступны только для учеников и преподавателей.', 'error')
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error adding enrollment: {e}", exc_info=True)
        flash(f'Ошибка при добавлении контракта: {str(e)}', 'error')
    
    return redirect(url_for('admin.admin_user_edit', user_id=user_id))


@admin_bp.route('/admin/family-tie/<int:tie_id>/confirm', methods=['POST'])
@login_required
def admin_family_tie_confirm(tie_id):
    """Подтверждение семейной связи"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('admin.admin_users'))
    
    tie = FamilyTie.query.get_or_404(tie_id)
    user_id = tie.student_id if tie.student_id else tie.parent_id
    
    try:
        tie.is_confirmed = True
        db.session.commit()
        
        audit_logger.log(
            action='family_tie_confirmed',
            entity='FamilyTie',
            entity_id=tie_id,
            status='success',
            metadata={'confirmed_by': current_user.id}
        )
        
        flash('Семейная связь подтверждена.', 'success')
        logger.info(f"Family tie {tie_id} confirmed by user {current_user.id}")
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error confirming family tie: {e}", exc_info=True)
        flash(f'Ошибка при подтверждении связи: {str(e)}', 'error')
    
    return redirect(url_for('admin.admin_user_edit', user_id=user_id))


@admin_bp.route('/admin/family-tie/<int:tie_id>/delete', methods=['POST'])
@login_required
def admin_family_tie_delete(tie_id):
    """Удаление семейной связи"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('admin.admin_users'))
    
    tie = FamilyTie.query.get_or_404(tie_id)
    user_id = tie.student_id if tie.student_id else tie.parent_id
    
    try:
        parent_id = tie.parent_id
        student_id = tie.student_id
        
        logger.info(f"Deleting family tie {tie_id}: parent_id={parent_id}, student_id={student_id}")
        db.session.delete(tie)
        db.session.commit()
        logger.info(f"Family tie {tie_id} successfully deleted")
        
        audit_logger.log(
            action='family_tie_deleted',
            entity='FamilyTie',
            entity_id=tie_id,
            status='success',
            metadata={
                'parent_id': parent_id,
                'student_id': student_id,
                'deleted_by': current_user.id
            }
        )
        
        flash('Семейная связь удалена.', 'success')
        logger.info(f"Redirecting to admin_user_edit for user {user_id}")
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error deleting family tie {tie_id}: {e}", exc_info=True)
        flash(f'Ошибка при удалении связи: {str(e)}', 'error')
    
    return redirect(url_for('admin.admin_user_edit', user_id=user_id))


@admin_bp.route('/admin/enrollment/<int:enrollment_id>/delete', methods=['POST'])
@login_required
def admin_enrollment_delete(enrollment_id):
    """Удаление учебного контракта"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('admin.admin_users'))
    
    enrollment = Enrollment.query.get_or_404(enrollment_id)
    user_id = enrollment.student_id if enrollment.student_id else enrollment.tutor_id
    
    try:
        student_id = enrollment.student_id
        tutor_id = enrollment.tutor_id
        subject = enrollment.subject
        
        logger.info(f"Deleting enrollment {enrollment_id}: student_id={student_id}, tutor_id={tutor_id}, subject={subject}")
        db.session.delete(enrollment)
        db.session.commit()
        logger.info(f"Enrollment {enrollment_id} successfully deleted")
        
        audit_logger.log(
            action='enrollment_deleted',
            entity='Enrollment',
            entity_id=enrollment_id,
            status='success',
            metadata={
                'student_id': student_id,
                'tutor_id': tutor_id,
                'subject': subject,
                'deleted_by': current_user.id
            }
        )
        
        flash('Учебный контракт удален.', 'success')
        logger.info(f"Redirecting to admin_user_edit for user {user_id}")
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error deleting enrollment {enrollment_id}: {e}", exc_info=True)
        flash(f'Ошибка при удалении контракта: {str(e)}', 'error')
    
    return redirect(url_for('admin.admin_user_edit', user_id=user_id))


@admin_bp.route('/admin/users/<int:user_id>/edit', methods=['GET', 'POST'])
@login_required
def admin_user_edit(user_id):
    """Редактирование пользователя"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Администратор" или "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    user = User.query.get_or_404(user_id)

    if is_reserved_creator(user) and request.method == 'POST':
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json or request.accept_mimetypes.accept_json:
            return jsonify({'success': False, 'error': 'Системный creator защищён от редактирования.'}), 403
        flash('Системный creator защищён от редактирования.', 'error')
        return redirect(url_for('admin.admin_user_edit', user_id=user.id))
    
    if request.method == 'POST':
        logger.info("admin_user_edit POST user_id=%s form_keys=%s", user_id, list(request.form.keys()))
        try:
            wants_json = (
                request.accept_mimetypes.best == 'application/json'
                or 'application/json' in (request.headers.get('Accept') or '')
            )
            username = request.form.get('username', '').strip() or user.username
            full_name = request.form.get('full_name', '').strip()
            role = request.form.get('role', '').strip()
            is_active = request.form.get('is_active', 'on').strip().lower() in {'on', 'true', '1', 'yes'}
            
            if not username:
                flash('Имя пользователя обязательно.', 'error')
                family_ties, enrollments = _admin_user_relations(user)
                all_parents, all_students, all_tutors = _admin_relation_choices(user)
                environment = os.environ.get('ENVIRONMENT', 'local')
                is_sandbox = _is_sandbox(environment)
                
                return render_template('admin_user_edit.html',
                                     user=user,
                                     is_sandbox=is_sandbox,
                                     family_ties=family_ties,
                                     enrollments=enrollments,
                                     all_parents=all_parents,
                                     all_students=all_students,
                                     all_tutors=all_tutors)
            
            existing_user = User.query.filter_by(username=username).first()
            if existing_user and existing_user.id != user.id:
                flash('Пользователь с таким именем уже существует.', 'error')
                family_ties, enrollments = _admin_user_relations(user)
                all_parents, all_students, all_tutors = _admin_relation_choices(user)
                environment = os.environ.get('ENVIRONMENT', 'local')
                is_sandbox = _is_sandbox(environment)
                
                return render_template('admin_user_edit.html',
                                     user=user,
                                     is_sandbox=is_sandbox,
                                     family_ties=family_ties,
                                     enrollments=enrollments,
                                     all_parents=all_parents,
                                     all_students=all_students,
                                     all_tutors=all_tutors)
            
            new_password = request.form.get('password', '').strip()
            if new_password:
                user.password_hash = generate_password_hash(new_password)

            email_raw = (request.form.get('email') or '').strip()
            email = email_raw or None
            if email and not _ADMIN_EMAIL_RE.fullmatch(email):
                err_msg = 'Некорректный формат email.'
                if wants_json:
                    return jsonify({'success': False, 'error': err_msg, 'message': err_msg}), 400
                flash(err_msg, 'error')
                return redirect(url_for('admin.admin_user_edit', user_id=user.id))
            existing_email_user = User.query.filter_by(email=email).first() if email else None
            if existing_email_user and existing_email_user.id != user.id:
                err_msg = 'Пользователь с таким email уже существует.'
                if wants_json:
                    return jsonify({'success': False, 'error': err_msg, 'message': err_msg}), 400
                flash(err_msg, 'error')
                return redirect(url_for('admin.admin_user_edit', user_id=user.id))

            has_tg_chat_field = 'telegram_chat_id' in request.form
            tg_chat_id_val = None
            if has_tg_chat_field:
                tg_chat_id_val, tg_err = _parse_admin_telegram_chat_id(
                    request.form.get('telegram_chat_id'),
                    exclude_user_id=user.id,
                )
                if tg_err:
                    if wants_json:
                        return jsonify({'success': False, 'error': tg_err, 'message': tg_err}), 400
                    flash(tg_err, 'error')
                    return redirect(url_for('admin.admin_user_edit', user_id=user.id))
            
            old_role = user.role
            old_is_active = bool(user.is_active)
            if role and role != old_role:
                ok, reason = actor_can_assign_role(current_user, user, role)
                if not ok:
                    if wants_json:
                        return jsonify({'success': False, 'error': reason, 'message': reason}), 403
                    flash(reason, 'danger')
                    return redirect(url_for('admin.admin_user_edit', user_id=user.id))

            user.username = username
            user.email = email
            if full_name:
                user.full_name = full_name
            if has_tg_chat_field:
                user.telegram_chat_id = tg_chat_id_val
            if role and role != old_role:
                set_single_role(user, role)
            elif not UserRole.query.filter_by(user_id=user.id).first():
                db.session.add(UserRole(user_id=user.id, role=user.role))
            if old_is_active != bool(is_active):
                from app.utils.user_lifecycle import set_user_active_state
                set_user_active_state(
                    user,
                    bool(is_active),
                    actor_user=current_user,
                    reason='admin_edit',
                    bump_session_version=(old_is_active and not is_active),
                )
            else:
                user.is_active = is_active
            if role and role != old_role:
                user.session_version = int(getattr(user, 'session_version', 0) or 0) + 1
            
            if current_user.is_creator():
                custom_perms = {}
                for perm_key in ALL_PERMISSIONS.keys():
                    
                    
                    override = request.form.get(f"perm_override_{perm_key}") == 'on'
                    if override:
                        value = request.form.get(f"perm_value_{perm_key}") == 'on'
                        custom_perms[perm_key] = value
                
                if custom_perms:
                    user.custom_permissions = custom_perms
                else:
                    user.custom_permissions = None # Сброс на дефолт
                
                logger.info(f"Updated custom permissions for user {user.id}: {user.custom_permissions}")

            name_parts = full_name.split(maxsplit=1)
            profile_data = {
                'first_name': request.form.get('first_name', '').strip() or (name_parts[0] if name_parts else None),
                'last_name': request.form.get('last_name', '').strip() or (name_parts[1] if len(name_parts) > 1 else None),
                'middle_name': request.form.get('middle_name', '').strip() or None,
                'phone': request.form.get('phone', '').strip() or None,
                'telegram_id': request.form.get('telegram_id', '').strip() or None,
                'timezone': request.form.get('timezone', 'Europe/Moscow').strip(),
            }
            logger.info(f"POST: Profile data from form: {profile_data}")
            
            if has_tg_chat_field and tg_chat_id_val is not None:
                try:
                    from app.telegram.username_sync import fetch_telegram_username
                    ok_tg, fetched_uname = fetch_telegram_username(tg_chat_id_val, timeout=2.5)
                    if ok_tg and fetched_uname:
                        profile_data['telegram_id'] = fetched_uname
                except Exception:
                    pass
            if not user.profile:
                profile = UserProfile(user_id=user.id, **profile_data)
                if has_tg_chat_field and tg_chat_id_val is not None:
                    profile.telegram_chat_id = tg_chat_id_val
                    profile.telegram_notifications_enabled = True
                    profile.telegram_blocked_at = None
                db.session.add(profile)
                logger.info(f"POST: Created new profile for user {user.id}")
            else:
                changes_made = False
                for key, value in profile_data.items():
                    old_value = getattr(user.profile, key, None)
                    if old_value != value:
                        setattr(user.profile, key, value)
                        logger.info(f"POST: Updated profile field {key} for user {user.id}: '{old_value}' -> '{value}'")
                        changes_made = True
                if has_tg_chat_field:
                    if user.profile.telegram_chat_id != tg_chat_id_val:
                        user.profile.telegram_chat_id = tg_chat_id_val
                        changes_made = True
                    if tg_chat_id_val is not None:
                        user.profile.telegram_notifications_enabled = True
                        user.profile.telegram_blocked_at = None
                if changes_made:
                    logger.info(f"POST: Updated existing profile for user {user.id} with changes")
                else:
                    logger.info(f"POST: Profile for user {user.id} - no changes detected")
            
            relations_changed = False

            if role == 'student':
                student_record = Student.query.filter_by(user_id=user.id).first()
                profile_name = f"{profile_data.get('first_name', '')} {profile_data.get('last_name', '')}".strip()
                if not profile_name:
                    profile_name = username
                if not student_record:
                    student_record = Student(
                        name=profile_name,
                        email=None,
                        phone=profile_data.get('phone'),
                        telegram=profile_data.get('telegram_id'),
                        is_active=is_active,
                        user_id=user.id
                    )
                    db.session.add(student_record)
                    logger.info(f"Created new Student record for user {user.id}")
                else:
                    student_record.name = profile_name
                    student_record.phone = profile_data.get('phone')
                    student_record.telegram = profile_data.get('telegram_id')
                    student_record.is_active = is_active
                    logger.info(f"Updated existing Student record {student_record.student_id} for user {user.id}")

            logger.debug(f"POST: Processing new relations for user {user.id} (role: {user.role}). Form data keys: {list(request.form.keys())}")
            if role == 'student':
                new_parent_id_str = request.form.get('new_parent_id', '').strip()
                logger.debug(f"POST: new_parent_id from form: '{new_parent_id_str}'")
                if new_parent_id_str:
                    try:
                        new_parent_id = int(new_parent_id_str)
                        existing = get_family_tie_between(new_parent_id, user.id)
                        if not existing:
                            access_level = request.form.get('new_parent_access_level', 'full')
                            is_confirmed = request.form.get('new_parent_confirmed') == 'on'
                            family_tie = FamilyTie(parent_id=new_parent_id, student_id=user.id, access_level=access_level, is_confirmed=is_confirmed)
                            db.session.add(family_tie)
                            relations_changed = True
                            logger.info(f"POST: Added family tie: parent_id={new_parent_id}, student_id={user.id}, access_level={access_level}, is_confirmed={is_confirmed}")
                        else:
                            logger.warning(f"POST: Family tie already exists: parent_id={new_parent_id}, student_id={user.id}")
                    except (ValueError, TypeError) as e:
                        logger.warning(f"POST: Invalid new_parent_id value: '{new_parent_id_str}': {e}")
                
                new_tutor_id_str = request.form.get('new_tutor_id', '').strip()
                new_tutor_subject = request.form.get('new_tutor_subject', '').strip()
                logger.debug(f"POST: new_tutor_id from form: '{new_tutor_id_str}', new_tutor_subject: '{new_tutor_subject}'")
                if new_tutor_id_str and new_tutor_subject:
                    try:
                        new_tutor_id = int(new_tutor_id_str)
                        existing = Enrollment.query.filter_by(student_id=user.id, tutor_id=new_tutor_id, subject=new_tutor_subject).first()
                        if not existing:
                            status = request.form.get('new_tutor_status', 'active')
                            enrollment = Enrollment(student_id=user.id, tutor_id=new_tutor_id, subject=new_tutor_subject, status=status)
                            db.session.add(enrollment)
                            relations_changed = True
                            logger.info(f"POST: Added enrollment: student_id={user.id}, tutor_id={new_tutor_id}, subject={new_tutor_subject}, status={status}")
                        else:
                            logger.warning(f"POST: Enrollment already exists: student_id={user.id}, tutor_id={new_tutor_id}, subject={new_tutor_subject}")
                    except (ValueError, TypeError) as e:
                        logger.warning(f"POST: Invalid new_tutor_id value: '{new_tutor_id_str}': {e}")
                else:
                    logger.debug(f"POST: Enrollment not added for student: tutor_id={new_tutor_id_str}, subject={new_tutor_subject}")
            
            elif user.is_parent():
                new_student_id = request.form.get('new_student_id', type=int)
                if new_student_id:
                    existing = get_family_tie_between(user.id, new_student_id)
                    if not existing:
                        access_level = request.form.get('new_student_access_level', 'full')
                        is_confirmed = request.form.get('new_student_confirmed') == 'on'
                        family_tie = FamilyTie(parent_id=user.id, student_id=new_student_id, access_level=access_level, is_confirmed=is_confirmed)
                        db.session.add(family_tie)
                        relations_changed = True
                        logger.info(f"Added family tie: parent_id={user.id}, student_id={new_student_id}")
                    else:
                        logger.warning(f"Family tie already exists: parent_id={user.id}, student_id={new_student_id}")
                else:
                    logger.debug(f"Family tie not added: student_id={new_student_id}")
            
            elif user.is_tutor():
                new_enrollment_student_id = request.form.get('new_enrollment_student_id', type=int)
                new_enrollment_subject = request.form.get('new_enrollment_subject', '').strip()
                if new_enrollment_student_id and new_enrollment_subject:
                    existing = Enrollment.query.filter_by(student_id=new_enrollment_student_id, tutor_id=user.id, subject=new_enrollment_subject).first()
                    if not existing:
                        status = request.form.get('new_enrollment_status', 'active')
                        enrollment = Enrollment(student_id=new_enrollment_student_id, tutor_id=user.id, subject=new_enrollment_subject, status=status)
                        db.session.add(enrollment)
                        relations_changed = True
                        logger.info(f"Added enrollment: student_id={new_enrollment_student_id}, tutor_id={user.id}, subject={new_enrollment_subject}")
                    else:
                        logger.warning(f"Enrollment already exists: student_id={new_enrollment_student_id}, tutor_id={user.id}, subject={new_enrollment_subject}")
                else:
                    logger.debug(f"Enrollment not added: student_id={new_enrollment_student_id}, subject={new_enrollment_subject}")
            
            try:
                db.session.commit()
                logger.info(f"Successfully committed changes for user {user.id} and related data")
                if role != old_role:
                    notify_role_changed(user, old_role, role, actor=current_user)
                elif relations_changed:
                    notify_relations_changed(user, actor=current_user)
                try:
                    from app.realtime.events import emit_admin_event, emit_admin_user_banned_cascade, emit_auth_role_changed
                    if old_is_active != bool(is_active):
                        emit_admin_user_banned_cascade(user, is_active=bool(is_active), reason='admin_edit', actor_id=current_user.id)
                    else:
                        emit_admin_event(
                            'admin.user_updated',
                            entity_kind='user',
                            entity_id=user.id,
                            payload={'user_id': user.id, 'username': user.username, 'role': user.role, 'full_name': user.full_name, 'is_active': bool(user.is_active)},
                            actor_id=current_user.id,
                        )
                    if role and role != old_role:
                        emit_auth_role_changed(user.id, old_role=old_role, new_role=role, actor_id=current_user.id)
                except Exception:
                    pass
            except Exception as commit_error:
                db.session.rollback()
                logger.error(f"Error committing changes for user {user.id}: {commit_error}", exc_info=True)
                raise commit_error
            
            user = User.query.get(user.id)
            if user:
                profile = user.profile
                if profile:
                    logger.info(f"POST: After reload - profile data: first_name={profile.first_name}, last_name={profile.last_name}, phone={profile.phone}, telegram_id={profile.telegram_id}")
                else:
                    logger.warning(f"POST: After reload - no profile found for user {user.id}")
            
            audit_logger.log(
                action='user_updated',
                entity='User',
                entity_id=user.id,
                status='success',
                metadata={'updated_by': current_user.id}
            )
            
            flash(f'Пользователь "{username}" обновлен.', 'success')
            logger.info(f"Redirecting to admin_user_edit for user {user.id}")
            if wants_json:
                return jsonify({'success': True, 'user_id': user.id, 'message': 'Пользователь обновлён'})
            r = redirect(url_for('admin.admin_user_edit', user_id=user.id))
            r.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate'
            return r
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error updating user {user.id}: {e}", exc_info=True)
            logger.error(f"Form data: {dict(request.form)}")
            flash(f'Ошибка при обновлении пользователя: {str(e)}', 'error')
            user = User.query.get(user_id)
            if not user:
                flash('Пользователь не найден.', 'error')
                return redirect(url_for('admin.admin_users'))
            family_ties, enrollments = _admin_user_relations(user)
            all_parents, all_students, all_tutors = _admin_relation_choices(user)
            environment = os.environ.get('ENVIRONMENT', 'local')
            is_sandbox = _is_sandbox(environment)
            
            return render_template('admin_user_edit.html',
                                 user=user,
                                 family_ties=family_ties,
                                 enrollments=enrollments,
                                 all_parents=all_parents,
                                 all_students=all_students,
                                 all_tutors=all_tutors)
    
    try:
        family_ties, enrollments = _admin_user_relations(user)
        all_parents, all_students, all_tutors = _admin_relation_choices(user)
        
        resp = make_response(render_template('admin_user_edit.html',
                             user=user,
                             family_ties=family_ties,
                             enrollments=enrollments,
                             all_parents=all_parents,
                             all_students=all_students,
                             all_tutors=all_tutors,
                             all_permissions=ALL_PERMISSIONS,
                             permission_categories=PERMISSION_CATEGORIES))
        resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp
    except Exception as e:
        logger.error(f"Error in admin_user_edit GET request for user {user_id}: {e}", exc_info=True)
        flash(f'Ошибка при загрузке данных пользователя: {str(e)}', 'error')
        return redirect(url_for('admin.admin_users'))


@admin_bp.route('/admin/users/new', methods=['GET', 'POST'])
@login_required
def admin_user_new():
    """Создание нового пользователя"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Администратор" или "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    if request.method == 'POST':
        try:
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip()
            role = request.form.get('role', 'student').strip()
            is_active = request.form.get('is_active') == 'on'
            
            all_tutors = User.query.filter(User.role.in_(['tutor', 'creator']), User.is_active == True).order_by(User.username).all()
            all_parents = User.query.filter_by(role='parent', is_active=True).order_by(User.username).all()
            all_students = User.query.filter_by(role='student', is_active=True).order_by(User.username).all()
            environment = os.environ.get('ENVIRONMENT', 'local')
            is_sandbox = _is_sandbox(environment)
            
            if not username:
                flash('Имя пользователя обязательно.', 'error')
                environment = os.environ.get('ENVIRONMENT', 'local')
                is_sandbox = _is_sandbox(environment)
                
                return render_template('admin_user_edit.html', user=None, is_sandbox=is_sandbox,
                                     all_tutors=all_tutors, all_parents=all_parents, all_students=all_students,
                                     family_ties=[], enrollments=[])
            
            if not password:
                flash('Пароль обязателен.', 'error')
                environment = os.environ.get('ENVIRONMENT', 'local')
                is_sandbox = _is_sandbox(environment)
                
                return render_template('admin_user_edit.html', user=None, is_sandbox=is_sandbox,
                                     all_tutors=all_tutors, all_parents=all_parents, all_students=all_students,
                                     family_ties=[], enrollments=[])
            
            if User.query.filter_by(username=username).first():
                flash('Пользователь с таким именем уже существует.', 'error')
                environment = os.environ.get('ENVIRONMENT', 'local')
                is_sandbox = _is_sandbox(environment)
                
                return render_template('admin_user_edit.html', user=None, is_sandbox=is_sandbox,
                                     all_tutors=all_tutors, all_parents=all_parents, all_students=all_students,
                                     family_ties=[], enrollments=[])

            if current_user.role == 'chief_admin' and role in ('creator', 'chief_admin'):
                flash('Старший администратор не может создавать создателей или других старших администраторов.', 'danger')
                return render_template('admin_user_edit.html', user=None, is_sandbox=is_sandbox,
                                     all_tutors=all_tutors, all_parents=all_parents, all_students=all_students,
                                     family_ties=[], enrollments=[])
            if current_user.role == 'admin' and role in ('creator', 'chief_admin', 'admin'):
                flash('Обычный администратор не может создавать или назначать администраторов.', 'danger')
                return render_template('admin_user_edit.html', user=None, is_sandbox=is_sandbox,
                                     all_tutors=all_tutors, all_parents=all_parents, all_students=all_students,
                                     family_ties=[], enrollments=[])
            
            user = User(
                username=username,
                email=None,
                password_hash=generate_password_hash(password),
                role=role,
                is_active=is_active
            )
            db.session.add(user)
            db.session.flush()
            db.session.add(UserRole(user_id=user.id, role=role))
            
            profile_data = {
                'first_name': request.form.get('first_name', '').strip() or None,
                'last_name': request.form.get('last_name', '').strip() or None,
                'middle_name': request.form.get('middle_name', '').strip() or None,
                'phone': request.form.get('phone', '').strip() or None,
                'telegram_id': request.form.get('telegram_id', '').strip() or None,
                'timezone': request.form.get('timezone', 'Europe/Moscow').strip(),
            }
            
            profile = UserProfile(user_id=user.id, **profile_data)
            db.session.add(profile)
            db.session.flush()  # Получаем ID профиля
            
            if role == 'student':
                profile_name = f"{profile_data.get('first_name', '')} {profile_data.get('last_name', '')}".strip()
                if not profile_name:
                    profile_name = username
                student_record = Student(
                    name=profile_name,
                    email=None,
                    phone=profile_data.get('phone'),
                    telegram=profile_data.get('telegram_id'),
                    is_active=is_active,
                    user_id=user.id
                )
                db.session.add(student_record)
                logger.info(f"Created new Student record for new user {user.id}")
            
            if role == 'student':
                parent_ids = request.form.getlist('parent_ids')  # Множественный выбор
                for parent_id_str in parent_ids:
                    if parent_id_str:
                        try:
                            parent_id = int(parent_id_str)
                            access_level = request.form.get(f'parent_access_level_{parent_id}', 'full')
                            is_confirmed = request.form.get(f'parent_confirmed_{parent_id}') == 'on'
                            
                            existing = get_family_tie_between(parent_id, user.id)
                            if not existing:
                                family_tie = FamilyTie(parent_id=parent_id, student_id=user.id, access_level=access_level, is_confirmed=is_confirmed)
                                db.session.add(family_tie)
                        except (ValueError, TypeError):
                            continue
                
                tutor_ids = request.form.getlist('tutor_ids')
                for idx, tutor_id_str in enumerate(tutor_ids):
                    if tutor_id_str:
                        try:
                            tutor_id = int(tutor_id_str)
                            subject = request.form.get(f'tutor_subject_{idx}', '').strip() or request.form.get(f'tutor_subject_{tutor_id}', '').strip()
                            if subject:
                                status = request.form.get(f'tutor_status_{idx}', 'active') or request.form.get(f'tutor_status_{tutor_id}', 'active')
                                enrollment = Enrollment(student_id=user.id, tutor_id=tutor_id, subject=subject, status=status, is_active=(status == 'active'))
                                db.session.add(enrollment)
                        except (ValueError, TypeError):
                            continue
            
            elif role == 'parent':
                student_ids = request.form.getlist('student_ids')
                for student_id_str in student_ids:
                    if student_id_str:
                        try:
                            student_id = int(student_id_str)
                            access_level = request.form.get(f'student_access_level_{student_id}', 'full')
                            is_confirmed = request.form.get(f'student_confirmed_{student_id}') == 'on'
                            
                            existing = get_family_tie_between(user.id, student_id)
                            if not existing:
                                family_tie = FamilyTie(parent_id=user.id, student_id=student_id, access_level=access_level, is_confirmed=is_confirmed)
                                db.session.add(family_tie)
                        except (ValueError, TypeError):
                            continue

            elif role == 'student' or role == 'parent' or role == 'tutor':
                # role-specific relations already handled above; keep path explicit for readability
                pass
            
            elif role == 'tutor':
                student_ids = request.form.getlist('student_ids')
                for idx, student_id_str in enumerate(student_ids):
                    if student_id_str:
                        try:
                            student_id = int(student_id_str)
                            subject = request.form.get(f'student_subject_{idx}', '').strip() or request.form.get(f'student_subject_{student_id}', '').strip()
                            if subject:
                                status = request.form.get(f'student_status_{idx}', 'active') or request.form.get(f'student_status_{student_id}', 'active')
                                enrollment = Enrollment(student_id=student_id, tutor_id=user.id, subject=subject, status=status, is_active=(status == 'active'))
                                db.session.add(enrollment)
                        except (ValueError, TypeError):
                            continue
            
            db.session.commit()
            
            audit_logger.log(
                action='user_created',
                entity='User',
                entity_id=user.id,
                status='success',
                metadata={'created_by': current_user.id, 'role': role}
            )
            
            flash(f'Пользователь "{username}" создан.', 'success')
            return redirect(url_for('admin.admin_users'))
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error creating user: {e}", exc_info=True)
            flash(f'Ошибка при создании пользователя: {str(e)}', 'error')
    
    environment = os.environ.get('ENVIRONMENT', 'local')
    is_sandbox = _is_sandbox(environment)
    
    all_tutors = User.query.filter(User.role.in_(['tutor', 'creator']), User.is_active == True).order_by(User.username).all()
    all_parents = User.query.filter_by(role='parent', is_active=True).order_by(User.username).all()
    all_students = User.query.filter_by(role='student', is_active=True).order_by(User.username).all()
    
    return render_template('admin_user_edit.html', 
                         user=None, 
                         is_sandbox=is_sandbox,
                         all_tutors=all_tutors,
                         all_parents=all_parents,
                         all_students=all_students,
                         family_ties=[],
                         enrollments=[])


@admin_bp.route('/admin/tasks/<int:task_id>/topics', methods=['GET', 'POST'])
@login_required
def admin_task_topics(task_id):
    """Управление темами для конкретного задания"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен. Требуется роль "Создатель".', 'danger')
        return redirect(url_for('main.dashboard'))
    
    task = Tasks.query.get_or_404(task_id)
    
    if request.method == 'POST':
        try:
            data = request.get_json()
            topic_ids = data.get('topic_ids', [])
            
            db.session.execute(
                task_topics.delete().where(task_topics.c.task_id == task_id)
            )
            
            for topic_id in topic_ids:
                db.session.execute(
                    task_topics.insert().values(task_id=task_id, topic_id=topic_id)
                )
            
            db.session.commit()
            
            audit_logger.log(
                action='update_task_topics',
                entity='Tasks',
                entity_id=task_id,
                status='success',
                metadata={'topic_ids': topic_ids}
            )
            
            return jsonify({'success': True})
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error updating task topics: {e}", exc_info=True)
            return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500
    
    all_topics = Topic.query.order_by(Topic.name).all()
    current_topic_ids = {t.topic_id for t in task.topics} if task.topics else set()
    
    return jsonify({
        'success': True,
        'all_topics': [{'id': t.topic_id, 'name': t.name} for t in all_topics],
        'current_topic_ids': list(current_topic_ids)
    })


# ==============================================================================
# ADMIN WORKSPACE V2 ROUTES (layout_admin.html & 8 Panels)
# ==============================================================================

@admin_bp.route('/admin/mode/switch', methods=['GET'])
@login_required
def admin_mode_switch():
    """Переключение между рабочими режимами CREATOR (Администрирование ↔ Преподавание)"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))
    mode = request.args.get('mode', 'admin')
    session['work_mode'] = mode
    if mode == 'teacher':
        return redirect(url_for('main.universal_profile_view', user_id=current_user.id))
    return redirect(url_for('admin.admin_users'))



_ADMIN_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def _parse_admin_telegram_chat_id(raw_value, *, exclude_user_id: int | None = None) -> tuple[int | None, str | None]:
    """Parse optional numeric Telegram Chat ID and verify uniqueness."""
    s = str(raw_value or '').strip()
    if not s:
        return None, None
    if not s.isascii() or not s.isdigit() or len(s) > 19:
        return None, 'Telegram Chat ID должен быть положительным числом (например, из @userinfobot).'
    chat_id = int(s)
    if chat_id <= 0:
        return None, 'Telegram Chat ID должен быть больше 0.'
    prof_q = UserProfile.query.filter(UserProfile.telegram_chat_id == chat_id)
    user_q = User.query.filter(User.telegram_chat_id == chat_id)
    if exclude_user_id is not None:
        prof_q = prof_q.filter(UserProfile.user_id != int(exclude_user_id))
        user_q = user_q.filter(User.id != int(exclude_user_id))
    if prof_q.first() or user_q.first():
        return None, 'Этот Telegram Chat ID уже привязан к другому аккаунту.'
    return chat_id, None


@admin_bp.route('/admin/users/create', methods=['POST'])
@login_required
def admin_users_create():
    """Создание нового пользователя из админки"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'message': 'Forbidden'}), 403

    full_name = (request.form.get('full_name') or '').strip()
    username = (request.form.get('username') or '').strip()
    email_raw = (request.form.get('email') or '').strip()
    email = email_raw or None
    role = (request.form.get('role') or 'student').strip().lower()
    password = (request.form.get('password') or '').strip()

    if not username or not password:
        return jsonify({'success': False, 'message': 'Заполните обязательные поля (логин и пароль).'}), 400

    if email and not _ADMIN_EMAIL_RE.fullmatch(email):
        return jsonify({'success': False, 'message': 'Некорректный формат email.'}), 400

    allowed_roles = {'creator', 'chief_admin', 'admin', 'chief_tester', 'content_maker', 'tutor', 'teacher', 'designer', 'tester', 'student', 'parent'}
    if role not in allowed_roles:
        return jsonify({'success': False, 'message': 'Недопустимая роль.'}), 400

    # Strict RBAC: only creator may assign creator or chief_admin (and honor actor_can_assign_role matrix)
    if role in {'creator', 'chief_admin'} and not current_user.is_creator():
        return jsonify({'success': False, 'message': 'Только создатель может назначать роли creator и chief_admin.'}), 403
    ok, reason = actor_can_assign_role(current_user, None, role)
    if not ok:
        return jsonify({'success': False, 'message': reason or 'Недостаточно прав для назначения этой роли.'}), 403

    tg_chat_id, tg_err = _parse_admin_telegram_chat_id(request.form.get('telegram_chat_id'))
    if tg_err:
        return jsonify({'success': False, 'message': tg_err}), 400

    if User.query.filter_by(username=username).first():
        return jsonify({'success': False, 'message': 'Пользователь с таким логином уже существует.'}), 400
    if email and User.query.filter_by(email=email).first():
        return jsonify({'success': False, 'message': 'Пользователь с таким email уже существует.'}), 400

    new_user = User(
        username=username,
        email=email,
        full_name=full_name or username,
        role=role,
        password_hash=generate_password_hash(password),
        telegram_chat_id=tg_chat_id,
    )
    try:
        db.session.add(new_user)
        db.session.flush()

        name_parts = (full_name or username).split(maxsplit=1)
        profile_kwargs = {
            'user_id': new_user.id,
            'first_name': name_parts[0] if name_parts else None,
            'last_name': name_parts[1] if len(name_parts) > 1 else None,
        }
        if tg_chat_id is not None:
            profile_kwargs['telegram_chat_id'] = tg_chat_id
            profile_kwargs['telegram_notifications_enabled'] = True
            try:
                from app.telegram.username_sync import fetch_telegram_username
                ok_tg, fetched_uname = fetch_telegram_username(tg_chat_id, timeout=2.5)
                if ok_tg and fetched_uname:
                    profile_kwargs['telegram_id'] = fetched_uname
            except Exception:
                pass
        db.session.add(UserProfile(**profile_kwargs))
        db.session.add(UserRole(user_id=new_user.id, role=role))

        if role == 'student':
            st = Student(user_id=new_user.id, name=new_user.full_name, email=email)
            db.session.add(st)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'success': False, 'message': 'Конфликт уникальности (логин, email или Telegram Chat ID уже занят).'}), 400

    try:
        from app.realtime.events import emit_admin_event
        emit_admin_event(
            'admin.user_created',
            entity_kind='user',
            entity_id=new_user.id,
            payload={'user_id': new_user.id, 'username': new_user.username, 'full_name': new_user.full_name, 'role': new_user.role, 'is_active': bool(new_user.is_active)},
            actor_id=current_user.id,
        )
    except Exception:
        pass

    audit_logger.log_event(
        'create_user',
        user_id=current_user.id,
        entity=f"User #{new_user.id}",
        details={
            'created_user': new_user.username,
            'role': new_user.role,
            'has_email': bool(email),
            'has_telegram_chat_id': bool(tg_chat_id),
        },
    )

    return jsonify({
        'success': True,
        'user_id': new_user.id,
        'email': new_user.email,
        'role': new_user.role,
        'telegram_chat_id': tg_chat_id,
        'message': f'Пользователь {new_user.username} успешно создан!',
    }), 201


@admin_bp.route('/admin/permissions', methods=['GET'])
@login_required
def admin_permissions_page():
    """Раздел 2: Матрица прав доступа RBAC"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))

    from app.auth.permissions import ALL_PERMISSIONS, PERMISSION_CATEGORIES, DEFAULT_ROLE_PERMISSIONS
    from app.models import RolePermission
    from app.utils.db_migrations import check_and_fix_rbac_schema

    roles = ['creator', 'chief_admin', 'admin', 'chief_tester', 'content_maker', 'tutor', 'designer', 'tester', 'student', 'parent']
    
    try:
        from flask import current_app
        check_and_fix_rbac_schema(current_app)
    except Exception as e:
        logger.error(f"Error checking RBAC schema: {e}")

    role_permissions = {}
    try:
        current_perms = RolePermission.query.all()
    except Exception as e:
        logger.error(f"Error loading permissions: {e}")
        current_perms = []

    for role in roles:
        role_permissions[role] = {}
        for perm in current_perms:
            if perm.role == role:
                role_permissions[role][perm.permission_name] = perm.is_enabled

        defaults = DEFAULT_ROLE_PERMISSIONS.get(role, [])
        for perm_key in ALL_PERMISSIONS.keys():
            if perm_key not in role_permissions[role]:
                role_permissions[role][perm_key] = perm_key in defaults

    return render_template('sandbox/admin/permissions.html',
                         permissions=ALL_PERMISSIONS, 
                         categories=PERMISSION_CATEGORIES,
                         roles=roles,
                         role_permissions=role_permissions)


@admin_bp.route('/admin/permissions/toggle', methods=['POST'])
@login_required
def admin_permissions_toggle():
    """AJAX переключение прав доступа"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'message': 'Forbidden'}), 403
    data = request.get_json(silent=True) or {}
    perm_key = data.get('permission_key')
    role = data.get('role')
    enabled = data.get('enabled')

    from app.auth.permissions import ALL_PERMISSIONS
    from app.models import RolePermission

    editable_roles = {
        'chief_admin', 'chief_tester', 'content_maker', 'tutor',
        'designer', 'tester', 'student', 'parent',
    }
    if perm_key not in ALL_PERMISSIONS or role not in editable_roles or not isinstance(enabled, bool):
        return jsonify({'success': False, 'message': 'Некорректные параметры права.'}), 400

    permission = RolePermission.query.filter_by(role=role, permission_name=perm_key).first()
    if permission is None:
        permission = RolePermission(role=role, permission_name=perm_key, is_enabled=enabled)
        db.session.add(permission)
    else:
        permission.is_enabled = enabled
    db.session.commit()
    try:
        from app.realtime.events import emit_admin_event
        emit_admin_event(
            'admin.permissions_updated',
            entity_kind='permission',
            entity_id=f'{role}:{perm_key}',
            payload={'role': role, 'permission_key': perm_key, 'enabled': bool(permission.is_enabled)},
            actor_id=current_user.id,
        )
    except Exception:
        pass
    
    audit_logger.log_event('toggle_permission', user_id=current_user.id, details={'perm_key': perm_key, 'role': role, 'enabled': enabled})
    return jsonify({'success': True, 'enabled': permission.is_enabled, 'message': 'Права обновлены.'})


@admin_bp.route('/admin/audit', methods=['GET'])
@login_required
def admin_audit_page():
    """Раздел 3: Логи аудита"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))
    
    default_source = 'local' if (current_app.config.get('ENV') == 'development' or os.getenv('FLASK_ENV', 'local') in ['local', 'development', 'testing']) else 'db'
    source = request.args.get('source', default_source).lower()
    user_id_filter = request.args.get('user_id', type=int)
    status_filter = request.args.get('status')
    action_filter = request.args.get('action')

    logs_list = []
    if source == 'local':
        import json
        log_file_path = os.path.join(os.getcwd(), 'logs', 'audit_local.log')
        if os.path.exists(log_file_path):
            with open(log_file_path, 'r', encoding='utf-8') as f:
                for line in f:
                    try:
                        entry = json.loads(line.strip())
                        if user_id_filter and entry.get('user_id') != user_id_filter:
                            continue
                        if status_filter and entry.get('status') != status_filter:
                            continue
                        if action_filter and action_filter.lower() not in str(entry.get('action', '')).lower():
                            continue
                        logs_list.append(entry)
                    except Exception:
                        pass
        logs_list.reverse()
        logs_list = logs_list[:100]
    else:
        from app.admin.wave2_api import _apply_audit_filters
        query = _apply_audit_filters(AuditLog.query, request.args)
        logs_list = query.order_by(AuditLog.id.desc()).limit(100).all()

    try:
        from datetime import timedelta
        now_utc = datetime.utcnow()
        day_ago = now_utc - timedelta(hours=24)
        is_pg = db.engine.name.lower().startswith('postgres')
        if is_pg:
            est_row = db.session.execute(
                text("SELECT GREATEST(reltuples::bigint, 0) FROM pg_class WHERE relname = 'AuditLog'")
            ).scalar()
            total_events = int(est_row) if est_row is not None else AuditLog.query.count()
        else:
            total_events = AuditLog.query.count()
        today_events = AuditLog.query.filter(AuditLog.timestamp >= day_ago).count()
        error_events = AuditLog.query.filter(AuditLog.status == 'ERROR', AuditLog.timestamp >= day_ago).count()
        active_users_24h = (
            db.session.query(db.func.count(db.func.distinct(AuditLog.user_id)))
            .filter(AuditLog.timestamp >= day_ago, AuditLog.user_id.isnot(None))
            .scalar()
        ) or 0
    except Exception as exc:
        logger.warning(f"Audit stats fallback: {exc}")
        total_events = len(logs_list)
        today_events = len(logs_list)
        error_events = sum(1 for l in logs_list if (getattr(l, 'status', None) or (l.get('status') if isinstance(l, dict) else None)) == 'ERROR')
        active_users_24h = 0

    stats = {
        'total_events': total_events,
        'error_events': error_events,
        'active_sessions': active_users_24h,
        'today_events': today_events,
    }
    return render_template(
        'sandbox/admin/audit.html',
        logs=logs_list,
        audit_stats=stats,
        current_source=source,
        user_id_filter=user_id_filter,
        current_period=(request.args.get('period') or 'all').strip().lower(),
        current_role=(request.args.get('role') or '').strip().lower(),
        current_date_from=(request.args.get('date_from') or '').strip(),
        current_date_to=(request.args.get('date_to') or '').strip(),
    )


@admin_bp.route('/admin/qa', methods=['GET'])
@admin_bp.route('/admin/testers', methods=['GET'])
@login_required
def admin_testers_page():
    """Раздел 4: QA Центр & Управление Тестировщиками"""
    from app.qa.sandbox_mode import is_sandbox_god_mode
    if not (current_user.is_admin() or current_user.is_creator() or is_sandbox_god_mode(current_user)):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))

    from app.qa.sandbox_routes import build_qa_dashboard_context
    ctx = build_qa_dashboard_context()
    return render_template('sandbox/admin/qa_dashboard.html', **ctx)


@admin_bp.route('/admin/qa/test-cases/create', methods=['POST'])
@csrf.exempt
@login_required
def admin_create_test_case():
    """Создание нового тест-кейса с пошаговым чек-листом"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'message': 'Forbidden'}), 403

    data = request.get_json(silent=True) or request.form.to_dict()
    title = data.get('title', '').strip()
    area = data.get('area', 'general').strip()
    description = data.get('description', '').strip()
    assigned_to_id = data.get('assigned_to_id')
    steps_data = data.get('steps', [])

    if not title:
        return jsonify({'success': False, 'message': 'Название тест-кейса обязательно'}), 400

    if assigned_to_id:
        try:
            assigned_to_id = int(assigned_to_id)
        except (ValueError, TypeError):
            assigned_to_id = None

    try:
        tc = TestCase(
            title=title,
            description=description,
            area=area,
            priority=str(data.get('priority') or 'P2').upper()[:8],
            target_url=(str(data.get('target_url') or '').strip()[:500] or None),
            required_role=(str(data.get('required_role') or '').strip()[:32] or None),
            assigned_to_id=assigned_to_id,
            created_by_id=current_user.id,
            status='ACTIVE'
        )
        db.session.add(tc)
        db.session.flush()

        if isinstance(steps_data, str):
            try:
                steps_data = json.loads(steps_data)
            except Exception:
                steps_data = []

        if isinstance(steps_data, list):
            for idx, s in enumerate(steps_data, start=1):
                if isinstance(s, dict):
                    act = s.get('action_text', '').strip()
                    exp = s.get('expected_result', '').strip()
                else:
                    act = str(s).strip()
                    exp = ''
                if act:
                    step = TestStep(
                        test_case_id=tc.id,
                        step_number=idx,
                        action_text=act,
                        expected_result=exp
                    )
                    db.session.add(step)

        db.session.commit()
        audit_logger.log(action='create_test_case', entity='TestCase', entity_id=tc.id, status='success', metadata={'title': title, 'area': area})
        return jsonify({'success': True, 'test_case_id': tc.id, 'message': f'Тест-кейс "#{tc.id} {title}" успешно создан!'})

    except Exception as e:
        db.session.rollback()
        logger.error(f"Error creating test case: {e}")
        return jsonify({'success': False, 'message': 'Ошибка сохранения тест-кейса'}), 500


@admin_bp.route('/admin/qa/bug-reports/<int:bug_id>/status', methods=['POST'])
@csrf.exempt
@login_required
def admin_update_bug_report_status(bug_id):
    """Смена статуса баг-репорта (NEW, IN_PROGRESS, RESOLVED, REJECTED)"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'message': 'Forbidden'}), 403

    data = request.get_json(silent=True) or {}
    new_status = data.get('status', '').upper()
    if new_status not in ('NEW', 'IN_PROGRESS', 'RESOLVED', 'REJECTED'):
        return jsonify({'success': False, 'message': 'Невалидный статус баг-репорта'}), 400

    bug = BugReport.query.get(bug_id)
    if not bug:
        return jsonify({'success': False, 'message': f'Баг-репорт #{bug_id} не найден'}), 404

    try:
        bug.status = new_status
        db.session.commit()
        audit_logger.log(action='update_bug_status', entity='BugReport', entity_id=bug.id, status='success', metadata={'new_status': new_status})
        return jsonify({'success': True, 'status': new_status, 'message': f'Статус баг-репорта #{bug_id} обновлен на [{new_status}]'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': 'Ошибка обновления'}), 500


@admin_bp.route('/admin/tester-entities/v2', methods=['GET'])
@login_required
def admin_tester_entities_page():
    """Раздел 5: Симуляторы / QA Тренажеры"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))
    entities = Tester.query.all()
    return render_template('sandbox/admin/tester_entities.html', entities=entities)


@admin_bp.route('/admin/topics/v2', methods=['GET'])
@login_required
def admin_topics_page():
    """Раздел 6: Темы задач"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))
    topics_list = Topic.query.all()
    return render_template('sandbox/admin/topics.html', topics=topics_list)


@admin_bp.route('/admin/task-formator', methods=['GET'])
@login_required
def admin_task_formator_page():
    """Раздел 7: Формирователь задач"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))
    
    try:
        rows = (
            db.session.query(Tasks, TaskReview)
            .outerjoin(TaskReview, TaskReview.task_id == Tasks.task_id)
            .order_by(Tasks.task_id.desc())
            .limit(120)
            .all()
        )
        tasks_list = []
        for task_obj, rev in rows:
            raw_st = (rev.status if rev and rev.status else 'new').strip().lower()
            if raw_st == 'fix':
                raw_st = 'needs_fix'
            task_obj.review_status = raw_st
            task_obj.review_notes = (rev.notes if rev and rev.notes else '')
            tasks_list.append(task_obj)
        total_count = Tasks.query.count()
        ok_count = TaskReview.query.filter_by(status='ok').count()
        fix_count = TaskReview.query.filter(TaskReview.status.in_(['fix', 'needs_fix'])).count()
        skip_count = TaskReview.query.filter_by(status='skip').count()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error querying Tasks in task-formator: {e}")
        tasks_list = []
        total_count = 0
        ok_count = 0
        fix_count = 0
        skip_count = 0

    stats = {
        'total_count': total_count,
        'ok_count': ok_count,
        'fix_count': fix_count,
        'skip_count': skip_count,
    }
    return render_template('sandbox/admin/task_formator.html', tasks=tasks_list, stats=stats)


@admin_bp.route('/admin/task-formator/status', methods=['POST'])
@login_required
def admin_task_formator_status():
    """Сохранение статуса и комментария модерации задачи из Формирователя"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'success': False, 'message': 'Forbidden'}), 403
    
    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id')
    status = data.get('status')
    
    task = db.session.get(Tasks, int(task_id)) if task_id is not None and str(task_id).isdigit() else None
    if not task:
        return jsonify({'success': False, 'message': 'Задача не найдена'}), 404

    review = TaskReview.query.filter_by(task_id=task.task_id).first()
    if review is None:
        review = TaskReview(task_id=task.task_id, reviewer_user_id=current_user.id)
        db.session.add(review)

    effective_status = (status or review.status or 'new').strip().lower() or 'new'
    if effective_status == 'fix':
        effective_status = 'needs_fix'
    if effective_status not in {'new', 'ok', 'needs_fix', 'skip'}:
        return jsonify({'success': False, 'message': 'Недопустимый статус'}), 400
    review.status = effective_status
    if 'notes' in data:
        review.notes = (str(data.get('notes') or '').strip())[:4000] or None
    review.reviewer_user_id = current_user.id
    saved_notes = review.notes or ''
    saved_task_id = int(task.task_id)
    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error("Error saving task-formator status task_id=%s: %s", saved_task_id, exc)
        return jsonify({'success': False, 'message': 'Ошибка сохранения статуса'}), 500
    
    audit_logger.log(
        action='task_formator_status',
        entity='Tasks',
        entity_id=saved_task_id,
        status='success',
        metadata={'status': effective_status, 'has_notes': bool(saved_notes)},
    )
    return jsonify({
        'success': True,
        'task_id': saved_task_id,
        'status': effective_status,
        'notes': saved_notes,
        'message': f'Статус задачи #{saved_task_id} сохранён: [{effective_status.upper()}]',
    })


@admin_bp.route('/admin/diagnostics', methods=['GET'])
@login_required
def admin_diagnostics_page():
    """Раздел 8: Обслуживание и Техработы"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))
    
    try:
        db_type = db.engine.name.lower()
        if db_type == 'sqlite':
            import sqlite3
            db_version = f"SQLite {sqlite3.sqlite_version} (OK)"
        else:
            db_version = f"PostgreSQL ({db.engine.name.capitalize()}) (OK)"
    except Exception as e:
        logger.error(f"Error querying DB version in diagnostics: {e}")
        db_version = "SQLite 3.x (OK)"

    try:
        is_maint = SystemSetting.get_value('maintenance_mode', 'false') == 'true'
    except Exception:
        is_maint = False

    try:
        from pathlib import Path as _Path
        _ver = (_Path(__file__).resolve().parents[2] / 'VERSION').read_text(encoding='utf-8').strip()
        api_version = f"BooStudy v{_ver}" if _ver else "BooStudy V2"
    except Exception:
        api_version = "BooStudy V2"

    env_info = {
        'environment': os.getenv('FLASK_ENV', 'local'),
        'db_engine': db_version,
        'python_version': f"Python {sys.version.split()[0]}",
        'api_version': api_version,
    }
    return render_template('sandbox/admin/diagnostics.html', env_info=env_info, is_maint=is_maint)


@admin_bp.route('/admin/export_db_json', methods=['GET'])
@login_required
def admin_export_db_json():
    """Экспорт снимка базы данных в JSON"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'error': 'Forbidden'}), 403

    import json
    from core.db_models import SystemSetting
    data = {
        'export_schema_version': 2,
        'exported_at': datetime.utcnow().isoformat(),
        'users': [{'id': u.id, 'username': u.username, 'role': u.role, 'email': u.email} for u in User.query.all()],
        'courses': [
            {
                'id': c.id,
                'title': c.title,
                'slug': c.slug,
                'status': 'active' if c.is_active else 'archived',
            }
            for c in Course.query.all()
        ],
        'lessons': [{
            'id': lesson.lesson_id,
            'student_id': lesson.student_id,
            'topic': lesson.topic,
            'lesson_type': lesson.lesson_type,
            'lesson_date': lesson.lesson_date.isoformat() if lesson.lesson_date else None,
            'status': lesson.status,
        } for lesson in Lesson.query.all()],
        'tasks': [{
            'id': task.task_id,
            'task_number': task.task_number,
            'content_html': task.content_html,
        } for task in Tasks.query.all()],
        'system_settings': [{'key': s.setting_key, 'value': s.setting_value} for s in SystemSetting.query.all()]
    }
    res = make_response(json.dumps(data, indent=2, ensure_ascii=False))
    res.headers['Content-Type'] = 'application/json'
    res.headers['Content-Disposition'] = 'attachment; filename=boostudy_db_dump.json'
    return res


@admin_bp.route('/admin/promocodes', methods=['GET', 'POST'])
@login_required
def admin_promocodes_list():
    """Список промокодов (только для администраторов)"""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))

    if request.method == 'POST':
        return admin_promocodes_create()

    promos = PromoCode.query.order_by(PromoCode.created_at.desc()).all()
    plans = TariffPlan.query.filter_by(is_active=True).all()
    return render_template('sandbox/admin/promocodes.html', promos=promos, plans=plans)


@admin_bp.route('/admin/promocodes/create', methods=['POST'])
@login_required
def admin_promocodes_create():
    """Создание нового промокода"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'error': 'Forbidden'}), 403

    code = (request.form.get('code') or '').strip().upper()
    if not code or not re.fullmatch(r'[A-Z0-9_-]{3,50}', code):
        flash('Код промокода должен содержать 3–50 латинских букв, цифр, «-» или «_».', 'danger')
        return redirect(url_for('admin.admin_promocodes_list'))

    existing = PromoCode.query.filter_by(code=code).first()
    if existing:
        flash(f'Промокод {code} уже существует.', 'warning')
        return redirect(url_for('admin.admin_promocodes_list'))

    try:
        discount_percent = max(0, min(100, int(request.form.get('discount_percent') or 0)))
        discount_rub = max(0, int(request.form.get('discount_rub') or 0))
        usage_limit_val = request.form.get('usage_limit')
        usage_limit = max(0, int(usage_limit_val)) if usage_limit_val and usage_limit_val.strip() else None
        bonus_lessons = max(0, int(request.form.get('bonus_lessons') or 0))
        bonus_days = max(0, int(request.form.get('bonus_days') or 0))
        plan_id_val = request.form.get('plan_id')
        plan_id = int(plan_id_val) if plan_id_val and plan_id_val.strip() else None

        promo = PromoCode(
            code=code,
            discount_percent=discount_percent,
            discount_rub=discount_rub,
            usage_limit=usage_limit,
            bonus_lessons=bonus_lessons,
            bonus_days=bonus_days,
            plan_id=plan_id,
            is_active=True,
            created_at=datetime.utcnow()
        )
        db.session.add(promo)
        db.session.commit()
        try:
            from app.realtime.events import emit_admin_event
            emit_admin_event('admin.economy_updated', entity_kind='promocode', entity_id=promo.id, payload={'kind': 'promocode', 'action': 'create', 'code': code, 'is_active': True}, actor_id=current_user.id)
        except Exception:
            pass
        flash(f'Промокод {code} успешно создан!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Ошибка при создании промокода: {e}', 'danger')

    return redirect(url_for('admin.admin_promocodes_list'))


@admin_bp.route('/admin/promocodes/<int:promo_id>/toggle', methods=['POST'])
@login_required
def admin_promocodes_toggle(promo_id: int):
    """Включение / отключение промокода"""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'error': 'Forbidden'}), 403

    promo = PromoCode.query.get_or_404(promo_id)
    promo.is_active = not promo.is_active
    db.session.commit()
    try:
        from app.realtime.events import emit_admin_event
        emit_admin_event('admin.economy_updated', entity_kind='promocode', entity_id=promo.id, payload={'kind': 'promocode', 'action': 'toggle', 'code': promo.code, 'is_active': bool(promo.is_active)}, actor_id=current_user.id)
    except Exception:
        pass
    return jsonify({'success': True, 'is_active': promo.is_active})


@admin_bp.route('/admin/promocodes/<int:promo_id>', methods=['POST'])
@login_required
def admin_promocodes_update(promo_id: int):
    """Обновление параметров промокода из V2-списка."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'error': 'Forbidden'}), 403

    promo = PromoCode.query.get_or_404(promo_id)
    code = (request.form.get('code') or promo.code).strip().upper()
    duplicate = PromoCode.query.filter(PromoCode.code == code, PromoCode.id != promo.id).first()
    if not code or duplicate:
        flash('Код промокода пустой или уже занят.', 'danger')
        return redirect(url_for('admin.admin_promocodes_list'))

    try:
        promo.code = code
        for field in ('discount_percent', 'discount_rub', 'bonus_lessons', 'bonus_days'):
            raw_value = request.form.get(field)
            if raw_value is not None:
                parsed = max(0, int(raw_value)) if raw_value.strip() else 0
                if field == 'discount_percent':
                    parsed = min(100, parsed)
                setattr(promo, field, parsed)
        raw_limit = request.form.get('usage_limit')
        if raw_limit is not None:
            promo.usage_limit = max(0, int(raw_limit)) if raw_limit.strip() else None
        if 'plan_id' in request.form:
            raw_plan = request.form.get('plan_id') or ''
            promo.plan_id = int(raw_plan) if raw_plan.strip() else None
        if 'is_active' in request.form:
            promo.is_active = request.form.get('is_active', '').strip().lower() in {'on', 'true', '1', 'yes'}
        db.session.commit()
        try:
            from app.realtime.events import emit_admin_event
            emit_admin_event('admin.economy_updated', entity_kind='promocode', entity_id=promo.id, payload={'kind': 'promocode', 'action': 'update', 'code': promo.code, 'is_active': bool(promo.is_active)}, actor_id=current_user.id)
        except Exception:
            pass
        flash(f'Промокод {promo.code} обновлён.', 'success')
    except (TypeError, ValueError):
        db.session.rollback()
        flash('Числовые параметры промокода заполнены некорректно.', 'danger')
    return redirect(url_for('admin.admin_promocodes_list'))


@admin_bp.route('/admin/promocodes/<int:promo_id>/delete', methods=['POST'])
@login_required
def admin_promocodes_delete(promo_id: int):
    """Удаляет неиспользованный код или деактивирует код с историей применений."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'error': 'Forbidden'}), 403

    promo = PromoCode.query.get_or_404(promo_id)
    if PromoCodeUsage.query.filter_by(promocode_id=promo.id).first():
        promo.is_active = False
        db.session.commit()
        try:
            from app.realtime.events import emit_admin_event
            emit_admin_event('admin.economy_updated', entity_kind='promocode', entity_id=promo.id, payload={'kind': 'promocode', 'action': 'deactivate', 'code': promo.code}, actor_id=current_user.id)
        except Exception:
            pass
        flash('Использованный промокод деактивирован: история сохранена.', 'success')
    else:
        pid, pcode = promo.id, promo.code
        db.session.delete(promo)
        db.session.commit()
        try:
            from app.realtime.events import emit_admin_event
            emit_admin_event('admin.economy_updated', entity_kind='promocode', entity_id=pid, payload={'kind': 'promocode', 'action': 'delete', 'code': pcode}, actor_id=current_user.id)
        except Exception:
            pass
        flash('Промокод удалён.', 'success')
    return redirect(url_for('admin.admin_promocodes_list'))


# ==============================================================================
# УПРАВЛЕНИЕ ТАРИФАМИ И ПОДПИСКАМИ (V2)
# ==============================================================================

@admin_bp.route('/admin/tariffs', methods=['GET'])
@login_required
@require_permission('billing.view')
def admin_tariffs_list():
    """Централизованное управление тарифами и подписками учеников."""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))

    plans = TariffPlan.query.order_by(
        TariffPlan.is_active.desc(),
        TariffPlan.order_index.asc(),
        TariffPlan.plan_id.asc()
    ).all()
    groups = TariffGroup.query.order_by(TariffGroup.order_index.asc()).all()

    # Subscriptions with user and plan
    subscriptions = (
        UserSubscription.query
        .order_by(UserSubscription.created_at.desc())
        .limit(200)
        .all()
    )

    # Active students for tariff assignment
    students = (
        User.query
        .filter(User.role == 'student', User.is_active.is_(True))
        .order_by(User.username.asc())
        .all()
    )

    # Stats
    total_plans = len(plans)
    active_plans = sum(1 for p in plans if p.is_active)
    active_subscriptions = sum(1 for s in subscriptions if s.status == 'active')
    total_lessons_balance = sum((s.lessons_remaining or 0) for s in subscriptions if s.status == 'active')

    return render_template(
        'sandbox/admin/tariffs.html',
        plans=plans,
        groups=groups,
        subscriptions=subscriptions,
        students=students,
        total_plans=total_plans,
        active_plans=active_plans,
        active_subscriptions=active_subscriptions,
        total_lessons_balance=total_lessons_balance,
        now_dt=datetime.utcnow(),
    )


@admin_bp.route('/admin/tariffs/create', methods=['POST'])
@login_required
@require_permission('billing.manage')
def admin_tariffs_create():
    """Создание нового тарифа."""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))

    title = (request.form.get('title') or '').strip()
    if not title:
        flash('Название тарифа обязательно.', 'danger')
        return redirect(url_for('admin.admin_tariffs_list'))

    try:
        price_rub = max(0, int(request.form.get('price_rub') or 0))
        period_days = max(1, int(request.form.get('period_days') or 30))
        lessons_count = max(0, int(request.form.get('lessons_count') or 0))
        order_index = int(request.form.get('order_index') or 0)
        price_per_lesson_val = request.form.get('price_per_lesson_rub')
        price_per_lesson = int(price_per_lesson_val) if price_per_lesson_val and price_per_lesson_val.strip() else (
            int(price_rub / lessons_count) if lessons_count > 0 else None
        )

        features_raw = request.form.get('features') or ''
        features = [f.strip() for f in features_raw.splitlines() if f.strip()]

        plan = TariffPlan(
            title=title,
            description=(request.form.get('description') or '').strip() or None,
            exam=(request.form.get('exam') or 'ege').strip() or None,
            subject=(request.form.get('subject') or 'inf').strip() or None,
            level=(request.form.get('level') or '').strip() or None,
            format=(request.form.get('format') or 'solo').strip() or None,
            badge=(request.form.get('badge') or '').strip() or None,
            price_rub=price_rub,
            price_per_lesson_rub=price_per_lesson,
            period_days=period_days,
            lessons_count=lessons_count,
            allow_trainer=request.form.get('allow_trainer') in {'on', '1', 'true'},
            allow_lessons=request.form.get('allow_lessons') in {'on', '1', 'true'},
            allow_referral=request.form.get('allow_referral') in {'on', '1', 'true'},
            allow_promocode=request.form.get('allow_promocode') in {'on', '1', 'true'},
            order_index=order_index,
            features=features,
            is_active=request.form.get('is_active') in {'on', '1', 'true'},
        )
        db.session.add(plan)
        db.session.commit()
        try:
            from app.realtime.events import emit_admin_event
            emit_admin_event('admin.economy_updated', entity_kind='tariff', entity_id=plan.plan_id, payload={'kind': 'tariff', 'action': 'create', 'title': plan.title, 'is_active': bool(plan.is_active)}, actor_id=current_user.id)
        except Exception:
            pass
        flash(f'Тариф «{plan.title}» успешно создан.', 'success')
    except (TypeError, ValueError) as e:
        db.session.rollback()
        flash(f'Ошибка в числовых полях формы: {e}', 'danger')
    except Exception as e:
        db.session.rollback()
        flash(f'Не удалось создать тариф: {e}', 'danger')

    return redirect(url_for('admin.admin_tariffs_list'))


@admin_bp.route('/admin/tariffs/<int:plan_id>/edit', methods=['POST'])
@login_required
@require_permission('billing.manage')
def admin_tariffs_edit(plan_id: int):
    """Редактирование тарифа."""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))

    plan = TariffPlan.query.get_or_404(plan_id)
    title = (request.form.get('title') or '').strip()
    if not title:
        flash('Название тарифа не может быть пустым.', 'danger')
        return redirect(url_for('admin.admin_tariffs_list'))

    try:
        plan.title = title
        plan.description = (request.form.get('description') or '').strip() or None
        plan.exam = (request.form.get('exam') or 'ege').strip() or None
        plan.subject = (request.form.get('subject') or 'inf').strip() or None
        plan.level = (request.form.get('level') or '').strip() or None
        plan.format = (request.form.get('format') or 'solo').strip() or None
        plan.badge = (request.form.get('badge') or '').strip() or None

        plan.price_rub = max(0, int(request.form.get('price_rub') or 0))
        plan.period_days = max(1, int(request.form.get('period_days') or 30))
        plan.lessons_count = max(0, int(request.form.get('lessons_count') or 0))
        plan.order_index = int(request.form.get('order_index') or 0)

        price_per_lesson_val = request.form.get('price_per_lesson_rub')
        plan.price_per_lesson_rub = int(price_per_lesson_val) if price_per_lesson_val and price_per_lesson_val.strip() else (
            int(plan.price_rub / plan.lessons_count) if plan.lessons_count > 0 else None
        )

        features_raw = request.form.get('features') or ''
        plan.features = [f.strip() for f in features_raw.splitlines() if f.strip()]

        plan.allow_trainer = request.form.get('allow_trainer') in {'on', '1', 'true'}
        plan.allow_lessons = request.form.get('allow_lessons') in {'on', '1', 'true'}
        plan.allow_referral = request.form.get('allow_referral') in {'on', '1', 'true'}
        plan.allow_promocode = request.form.get('allow_promocode') in {'on', '1', 'true'}
        plan.is_active = request.form.get('is_active') in {'on', '1', 'true'}

        db.session.commit()
        try:
            from app.realtime.events import emit_admin_event
            emit_admin_event('admin.economy_updated', entity_kind='tariff', entity_id=plan.plan_id, payload={'kind': 'tariff', 'action': 'update', 'title': plan.title, 'is_active': bool(plan.is_active)}, actor_id=current_user.id)
        except Exception:
            pass
        flash(f'Тариф «{plan.title}» успешно обновлен.', 'success')
    except (TypeError, ValueError) as e:
        db.session.rollback()
        flash(f'Ошибка в числовых данных формы: {e}', 'danger')
    except Exception as e:
        db.session.rollback()
        flash(f'Ошибка при обновлении: {e}', 'danger')

    return redirect(url_for('admin.admin_tariffs_list'))


@admin_bp.route('/admin/tariffs/<int:plan_id>/toggle', methods=['POST'])
@login_required
@require_permission('billing.manage')
def admin_tariffs_toggle(plan_id: int):
    """Быстрое переключение активности тарифа (активен / в архиве)."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'error': 'Forbidden'}), 403

    plan = TariffPlan.query.get_or_404(plan_id)
    plan.is_active = not plan.is_active
    db.session.commit()
    try:
        from app.realtime.events import emit_admin_event
        emit_admin_event('admin.economy_updated', entity_kind='tariff', entity_id=plan.plan_id, payload={'kind': 'tariff', 'action': 'toggle', 'title': plan.title, 'is_active': bool(plan.is_active)}, actor_id=current_user.id)
    except Exception:
        pass
    status_str = 'опубликован на витрине' if plan.is_active else 'снят с витрины и скрыт в архив'
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({
            'success': True,
            'plan_id': plan.plan_id,
            'is_active': plan.is_active,
            'message': f'Тариф «{plan.title}» {status_str}.'
        })
    flash(f'Тариф «{plan.title}» {status_str}.', 'success')
    return redirect(url_for('admin.admin_tariffs_list'))


@admin_bp.route('/admin/tariffs/<int:plan_id>/delete', methods=['POST'])
@login_required
@require_permission('billing.manage')
def admin_tariffs_delete(plan_id: int):
    """Удаление тарифа или архивация при наличии связанных подписок."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'error': 'Forbidden'}), 403

    plan = TariffPlan.query.get_or_404(plan_id)
    has_subscriptions = UserSubscription.query.filter_by(plan_id=plan.plan_id).first()
    if has_subscriptions:
        plan.is_active = False
        db.session.commit()
        try:
            from app.realtime.events import emit_admin_event
            emit_admin_event('admin.economy_updated', entity_kind='tariff', entity_id=plan.plan_id, payload={'kind': 'tariff', 'action': 'archive', 'title': plan.title}, actor_id=current_user.id)
        except Exception:
            pass
        flash(f'Тариф «{plan.title}» используется в подписках учеников, поэтому он был деактивирован (перемещен в архив).', 'warning')
    else:
        pid, ptitle = plan.plan_id, plan.title
        db.session.delete(plan)
        db.session.commit()
        try:
            from app.realtime.events import emit_admin_event
            emit_admin_event('admin.economy_updated', entity_kind='tariff', entity_id=pid, payload={'kind': 'tariff', 'action': 'delete', 'title': ptitle}, actor_id=current_user.id)
        except Exception:
            pass
        flash(f'Тариф «{plan.title}» безвозвратно удален.', 'success')

    return redirect(url_for('admin.admin_tariffs_list'))


@admin_bp.route('/admin/tariffs/assign-student', methods=['POST'])
@login_required
@require_permission('billing.manage')
def admin_tariffs_assign_student():
    """Назначение тарифа и баланса уроков конкретному ученику."""
    if not (current_user.is_admin() or current_user.is_creator()):
        flash('Доступ запрещен.', 'danger')
        return redirect(url_for('main.dashboard'))

    user_id_val = request.form.get('user_id')
    if not user_id_val or not user_id_val.isdigit():
        flash('Не выбран ученик для назначения тарифа.', 'danger')
        return redirect(url_for('admin.admin_tariffs_list'))

    user = User.query.get_or_404(int(user_id_val))
    plan_id_val = request.form.get('plan_id')
    if plan_id_val and not plan_id_val.isdigit():
        flash('Выбран некорректный тариф.', 'danger')
        return redirect(url_for('admin.admin_tariffs_list'))
    plan = TariffPlan.query.get(int(plan_id_val)) if plan_id_val else None
    if plan_id_val and not plan:
        flash('Выбранный тариф не найден.', 'danger')
        return redirect(url_for('admin.admin_tariffs_list'))

    try:
        lessons_count = int(request.form.get('lessons_count') or (plan.lessons_count if plan else 0))
        if not 0 <= lessons_count <= 72:
            raise ValueError('Количество уроков должно быть от 0 до 72.')
        plan_exam = (plan.exam or '').strip().lower() if plan else ''
        plan_subject = (plan.subject or '').strip().lower() if plan else ''
        plan_level = (plan.level or '').strip().lower() if plan else ''
        exam = (plan_exam if plan_exam in {'ege', 'oge'} else request.form.get('exam') or '').strip().lower() or None
        subject = (plan_subject if plan_subject in {'inf', 'math'} else request.form.get('subject') or '').strip().lower() or None
        level = (plan_level if plan_level in {'prof', 'base'} else request.form.get('level') or '').strip().lower() or None
        if exam not in {'ege', 'oge'}:
            raise ValueError('Выберите экзамен для назначения занятий.')
        if subject not in {'inf', 'math'}:
            raise ValueError('Выберите предмет для назначения занятий.')
        if level not in {None, '', 'prof', 'base'}:
            raise ValueError('Выберите корректный уровень курса.')
        note = (request.form.get('note') or '').strip() or None

        now = moscow_now().replace(tzinfo=None)
        ends_at = None

        sub = UserSubscription(
            user_id=user.id,
            plan_id=plan.plan_id if plan else None,
            status='active',
            started_at=now,
            ends_at=ends_at,
            lessons_remaining=lessons_count,
            exam=exam,
            subject=subject,
            level=level,
            note=note,
        )
        db.session.add(sub)
        db.session.commit()
        plan_name = plan.title if plan else f"Индивидуальный · {exam.upper()} · {'Информатика' if subject == 'inf' else 'Математика'}"
        flash(f'Тариф «{plan_name}» успешно назначен ученику {user.username} ({lessons_count} уроков, без срока).', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Ошибка при назначении тарифа: {e}', 'danger')

    return redirect(url_for('admin.admin_tariffs_list'))


@admin_bp.route('/admin/tariffs/subscription/<int:subscription_id>/update', methods=['POST'])
@login_required
@require_permission('billing.manage')
def admin_tariffs_subscription_update(subscription_id: int):
    """Обновление параметров подписки (уроки, статус, срок, примечание)."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'error': 'Forbidden'}), 403

    sub = UserSubscription.query.get_or_404(subscription_id)
    try:
        if 'lessons_remaining' in request.form:
            sub.lessons_remaining = int(request.form.get('lessons_remaining') or 0)
        if 'status' in request.form:
            sub.status = request.form.get('status')
        if 'note' in request.form:
            sub.note = (request.form.get('note') or '').strip() or None

        # Extend days if requested
        add_days_val = request.form.get('add_days')
        if add_days_val and add_days_val.strip():
            add_days = int(add_days_val)
            now_naive = moscow_now().replace(tzinfo=None)
            sub_ends_at = sub.ends_at.replace(tzinfo=None) if sub.ends_at else None
            base_date = sub_ends_at if (sub_ends_at and sub_ends_at > now_naive) else now_naive
            sub.ends_at = base_date + timedelta(days=add_days)

        db.session.commit()
        flash(f'Подписка #{sub.subscription_id} успешно обновлена.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Ошибка при обновлении подписки: {e}', 'danger')

    return redirect(url_for('admin.admin_tariffs_list'))


@admin_bp.route('/admin/tariffs/subscription/<int:subscription_id>/cancel', methods=['POST'])
@login_required
@require_permission('billing.manage')
def admin_tariffs_subscription_cancel(subscription_id: int):
    """Отмена подписки ученика."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'error': 'Forbidden'}), 403

    sub = UserSubscription.query.get_or_404(subscription_id)
    sub.status = 'cancelled'
    db.session.commit()
    flash(f'Подписка #{sub.subscription_id} отменена.', 'info')
    return redirect(url_for('admin.admin_tariffs_list'))


_TG_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0000FE00-\U0000FE0F"
    "\U0000200D"
    "]+",
    flags=re.UNICODE,
)

_TG_STATUS_RU = {
    'sent': 'Доставлено',
    'failed': 'Ошибка',
    'cancelled': 'Отменено',
    'pending': 'В очереди',
    'queued': 'В очереди',
    'retry': 'Повтор',
    'processing': 'Отправка',
}

_TG_KIND_RU = {
    'lesson_reminder_30': 'Напоминание об уроке',
    'lesson_reminder_60': 'Напоминание об уроке',
    'lesson_reminder': 'Напоминание об уроке',
    'lesson_scheduled': 'Новый урок',
    'lesson_batch_scheduled': 'Серия уроков',
    'lesson_rescheduled': 'Перенос урока',
    'lesson_cancelled': 'Отмена урока',
    'lesson_started': 'Урок начался',
    'lesson_started_student': 'Урок начался',
    'assignment_assigned': 'Новое ДЗ',
    'assignment_deadline': 'Дедлайн ДЗ',
    'homework_deadline': 'Дедлайн ДЗ',
    'assignment_overdue': 'Просрочка ДЗ',
    'homework_checked': 'Проверка ДЗ',
    'assignment_graded': 'Проверка ДЗ',
    'homework_returned': 'Возврат ДЗ',
    'teacher_homework_submitted': 'Сдача ДЗ',
    'teacher_hw_note_reminder': 'Итог урока',
    'workspace_digest': 'Сводка',
    'release_update': 'Обновление платформы',
    'daily_digest': 'Сводка',
    'morning_digest': 'Сводка',
    'evening_digest': 'Сводка',
    'digest': 'Сводка',
    'timespace_reminder': 'Напоминание',
    'personal_task_due': 'Личная задача',
    'operational_alert': 'Системное',
    'bug_report_reply': 'Ответ поддержки',
    'admin_direct': 'Прямое сообщение',
    'achievement': 'Достижение',
    'storage_file_shared': 'Файл в хранилище',
    'qa_bug_created': 'QA · Новый баг',
    'qa_block_created': 'QA · Новый блок',
    'qa_retest_requested': 'QA · На ретест',
    'qa_retest_verified': 'QA · Фикс подтверждён',
    'qa_retest_reopened': 'QA · Возврат в работу',
    'qa_run_created': 'QA · Новый прогон',
    'qa_ping': 'QA · Тест-пинг',
    'generic': 'Уведомление',
}

_TG_ERR_RU = {
    'invalidated: lesson_scope_changed': 'Отменено: изменился урок',
    'telegram rejected message': 'Telegram отклонил сообщение',
    'telegram chat is not linked': 'Telegram не привязан',
}


def _strip_tg_emojis(text: str) -> str:
    cleaned = re.sub(r'<[^>]+>', ' ', str(text or ''))
    cleaned = _TG_EMOJI_RE.sub('', cleaned)
    return re.sub(r'\s+', ' ', cleaned).strip()


def _tg_kind_label(kind: str | None) -> str:
    k = str(kind or 'generic').strip().lower()
    if k in _TG_KIND_RU:
        return _TG_KIND_RU[k]
    return k.replace('_', ' ').capitalize()


def _tg_error_label(err: str | None) -> str:
    raw = str(err or '').strip()
    if not raw:
        return ''
    return _TG_ERR_RU.get(raw.lower(), raw[:140])


def _fmt_admin_dt(dt, tz_name: str) -> str:
    if not dt:
        return '—'
    from zoneinfo import ZoneInfo
    from app.utils.datetime_utc import coerce_to_utc
    aware = coerce_to_utc(dt)
    if not aware:
        return '—'
    try:
        local = aware.astimezone(ZoneInfo(tz_name))
    except Exception:
        local = aware
    return local.strftime('%d.%m %H:%M:%S')


@admin_bp.route('/admin/telegram-links', methods=['GET'])
@login_required
def admin_telegram_links():
    """Список всех пользователей с привязанным Telegram + лента последних отправок."""
    if not (current_user.is_admin() or current_user.is_creator()):
        abort(403)
    from app.models import UserProfile, TelegramDelivery
    from app.utils.datetime_utc import effective_timezone_name
    admin_tz = effective_timezone_name(current_user)
    rows = (
        db.session.query(User, UserProfile)
        .join(UserProfile, UserProfile.user_id == User.id)
        .filter(UserProfile.telegram_chat_id.isnot(None))
        .order_by(User.id.asc())
        .all()
    )
    items = []
    for u, p in rows:
        items.append({
            'user_id': u.id,
            'username': u.username,
            'name': getattr(p, 'first_name', None) or getattr(u, 'username', None) or f'#{u.id}',
            'last_name': getattr(p, 'last_name', None) or '',
            'role': u.role,
            'chat_id': p.telegram_chat_id,
            'tg_username': _normalize_tg_handle(getattr(p, 'telegram_id', None)),
            'timezone': effective_timezone_name(u),
            'notifications_enabled': bool(getattr(p, 'telegram_notifications_enabled', False)),
            'link_version': getattr(p, 'telegram_link_version', None),
        })
    status_filter = (request.args.get('status') or 'all').strip().lower()
    kind_filter = (request.args.get('kind') or 'all').strip().lower()
    dq = db.session.query(TelegramDelivery, User).outerjoin(User, User.id == TelegramDelivery.user_id)
    if status_filter in {'sent', 'failed', 'pending', 'retry', 'cancelled'}:
        dq = dq.filter(TelegramDelivery.status == status_filter)
    if kind_filter and kind_filter != 'all':
        dq = dq.filter(TelegramDelivery.kind == kind_filter)
    try:
        distinct_kinds = sorted({
            str(row[0]).strip().lower()
            for row in db.session.query(TelegramDelivery.kind).distinct().all()
            if row and row[0]
        })
    except Exception:
        distinct_kinds = []
    kind_options = [(k, _tg_kind_label(k)) for k in distinct_kinds]
    deliveries_raw = dq.order_by(TelegramDelivery.delivery_id.desc()).limit(50).all()
    deliv_user_ids = list({int(d.user_id) for d, _u in deliveries_raw if d.user_id})
    tg_handle_by_uid = {}
    if deliv_user_ids:
        for prof in UserProfile.query.filter(UserProfile.user_id.in_(deliv_user_ids)).all():
            tg_handle_by_uid[int(prof.user_id)] = _normalize_tg_handle(getattr(prof, 'telegram_id', None))
    deliveries = []
    for d, u in deliveries_raw:
        payload_obj = d.payload if isinstance(d.payload, dict) else {}
        raw_html = str(payload_obj.get('text') or payload_obj.get('caption') or '')
        full_text = _strip_tg_emojis(raw_html)
        markup_obj = payload_obj.get('reply_markup') if isinstance(payload_obj.get('reply_markup'), dict) else {}
        raw_kb = markup_obj.get('inline_keyboard') if isinstance(markup_obj.get('inline_keyboard'), list) else []
        safe_buttons = []
        for row_btns in raw_kb:
            if not isinstance(row_btns, list):
                continue
            row_out = []
            for b in row_btns:
                if not isinstance(b, dict):
                    continue
                b_txt = str(b.get('text') or '').strip()
                if not b_txt:
                    continue
                btn_item = {'text': b_txt[:80]}
                b_url = str(b.get('url') or '').strip()
                if b_url.startswith(('https://', 'http://')):
                    btn_item['url'] = b_url
                elif isinstance(b.get('web_app'), dict) and str(b['web_app'].get('url') or '').startswith(('https://', 'http://')):
                    btn_item['url'] = str(b['web_app']['url']).strip()
                elif b.get('callback_data'):
                    btn_item['callback_data'] = str(b['callback_data'])[:80]
                row_out.append(btn_item)
            if row_out:
                safe_buttons.append(row_out)
        st = str(d.status or '').lower()
        deliveries.append({
            'delivery_id': d.delivery_id,
            'user_id': d.user_id,
            'username': u.username if u else f'#{d.user_id}',
            'chat_id': d.telegram_chat_id,
            'tg_username': tg_handle_by_uid.get(int(d.user_id), '') if d.user_id else '',
            'provider_message_id': payload_obj.get('provider_message_id'),
            'parse_mode': str(payload_obj.get('parse_mode') or 'HTML'),
            'raw_html_text': raw_html,
            'buttons': safe_buttons,
            'kind': d.kind,
            'kind_label': _tg_kind_label(d.kind),
            'status': st,
            'status_label': _TG_STATUS_RU.get(st, st),
            'preview': full_text[:110],
            'full_text': full_text,
            'error_raw': str(d.last_error or ''),
            'error_label': _tg_error_label(d.last_error),
            'attempts': int(d.attempt_count or 0),
            'dedupe_key': d.dedupe_key or '',
            'when_label': _fmt_admin_dt(d.sent_at or d.created_at, admin_tz),
            'created_label': _fmt_admin_dt(d.created_at, admin_tz),
            'next_attempt_label': _fmt_admin_dt(d.next_attempt_at, admin_tz) if getattr(d, 'next_attempt_at', None) else '',
            'sent_label': _fmt_admin_dt(d.sent_at, admin_tz),
        })

    release_proposals = []
    release_totals = {
        'releases': 0,
        'sent_releases': 0,
        'total_reactions': 0,
        'total_ratings': 0,
        'total_comments': 0,
        'avg_rating': None,
    }
    release_audience_counts = {'students': 0, 'tutors': 0, 'parents': 0, 'admins': 0}
    try:
        from app.telegram.release_feedback import get_all_releases_feedback_summary
        from app.telegram.release_updates import get_audience_counts
        fb_summary = get_all_releases_feedback_summary()
        release_totals = fb_summary['totals']
        release_proposals = fb_summary['items']
        release_audience_counts = get_audience_counts()
    except Exception as rp_err:
        logger.warning('Release proposals read skipped: %s', rp_err)
        try:
            db.session.rollback()
        except Exception:
            pass

    return render_template(
        'sandbox/admin/telegram_links.html',
        items=items,
        deliveries=deliveries,
        status_filter=status_filter,
        kind_filter=kind_filter,
        kind_options=kind_options,
        release_proposals=release_proposals,
        release_totals=release_totals,
        release_audience_counts=release_audience_counts,
        admin_tz=admin_tz,
    )


@admin_bp.route('/admin/telegram-links/refresh-usernames', methods=['POST'])
@login_required
def admin_telegram_refresh_usernames():
    """Обновить Telegram @username через getChat для всех привязанных профилей."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'ok': False, 'error': 'Недостаточно прав'}), 403
    from app.telegram.username_sync import refresh_all_linked_tg_usernames
    res = refresh_all_linked_tg_usernames(timeout=2.5)
    msg = (
        f"Проверено: {res['checked']}, обновлено: {res['updated']}"
        + (f", без @username: {res['no_username']}" if res['no_username'] else '')
        + (f", ошибок API: {res['errors']}" if res['errors'] else '')
    )
    return jsonify({**res, 'message': msg}), 200


@admin_bp.route('/admin/telegram-links/<int:user_id>/details', methods=['GET'])
@login_required
def admin_telegram_link_details(user_id: int):
    """JSON с настройками TG-уведомлений пользователя и его последними доставками."""
    if not (current_user.is_admin() or current_user.is_creator()):
        return jsonify({'ok': False, 'error': 'Forbidden'}), 403
    from app.models import UserProfile, TelegramDelivery
    from app.telegram.digests import TelegramDigestPreference
    from app.utils.datetime_utc import effective_timezone_name
    admin_tz = effective_timezone_name(current_user)
    user = User.query.get_or_404(user_id)
    profile = UserProfile.query.filter_by(user_id=user_id).first()
    if not profile:
        return jsonify({'ok': False, 'error': 'Профиль не найден'}), 404
    _FLAG_LABELS = (
        ('telegram_notifications_enabled', 'Уведомления в Telegram'),
        ('tg_notify_lesson_reminder', 'Напоминания об уроках'),
        ('tg_notify_lesson_scheduled', 'Назначение и перенос уроков'),
        ('tg_notify_homework_submitted', 'Сдача и назначение ДЗ'),
        ('tg_notify_homework_checked', 'Проверка ДЗ'),
        ('tg_notify_homework_returned', 'Возврат ДЗ'),
        ('tg_notify_daily_digest', 'Ежедневные сводки'),
        ('tg_notify_low_lessons', 'Баланс уроков'),
        ('tg_notify_subscription_expiring', 'Окончание подписки'),
        ('tg_notify_bug_report_reply', 'Ответы поддержки'),
        ('tg_notify_system_errors', 'Системные уведомления'),
    )
    flags = [{'key': k, 'label': lbl, 'enabled': bool(getattr(profile, k, False))} for k, lbl in _FLAG_LABELS]
    digests = [
        {'role': r.role, 'period': r.period, 'time': r.wall_time, 'weekday': r.weekday, 'enabled': bool(r.enabled)}
        for r in TelegramDigestPreference.query.filter_by(user_id=user_id).order_by(TelegramDigestPreference.role, TelegramDigestPreference.period).all()
    ]
    from core.db_models import UserNotificationPreference
    unp_rows = UserNotificationPreference.query.filter_by(user_id=user_id).all()
    unp_map = {(r.role, r.event_kind): bool(r.is_enabled) for r in unp_rows}
    lead_times = []
    for mins, ek in ((30, 'lesson_reminder_30'), (60, 'lesson_reminder_60')):
        matched = [role for (role, k), en in unp_map.items() if k == ek and en]
        if matched:
            lead_times.append({'label': f'Урок: за {mins} мин до начала', 'source': 'настроено пользователем', 'roles': matched, 'enabled': True})
        elif mins == 30 and bool(getattr(profile, 'tg_notify_lesson_reminder', False)):
            lead_times.append({'label': 'Урок: за 30 мин до начала', 'source': 'по умолчанию', 'roles': [user.role], 'enabled': True})
    dl_roles = [r for (r, k), en in unp_map.items() if k == 'assignment_deadline' and en]
    if dl_roles:
        lead_times.append({'label': 'Дедлайн ДЗ: за 24 ч и за 1 ч до срока', 'source': 'настроено пользователем', 'roles': dl_roles, 'enabled': True})
    else:
        lead_times.append({'label': 'Дедлайн ДЗ: за 24 ч и за 1 ч до срока', 'source': 'по умолчанию', 'roles': [user.role], 'enabled': bool(getattr(profile, 'tg_notify_homework_submitted', False))})
    od_roles = [r for (r, k), en in unp_map.items() if k == 'assignment_overdue' and en]
    if od_roles:
        lead_times.append({'label': 'Просрочка ДЗ: в течение 15 мин после срока', 'source': 'настроено пользователем', 'roles': od_roles, 'enabled': True})
    recent = []
    for d in TelegramDelivery.query.filter_by(user_id=user_id).order_by(TelegramDelivery.delivery_id.desc()).limit(20).all():
        full_text = _strip_tg_emojis((d.payload or {}).get('text') or '')
        st = str(d.status or '').lower()
        recent.append({
            'delivery_id': d.delivery_id,
            'kind': d.kind,
            'kind_label': _tg_kind_label(d.kind),
            'status': st,
            'status_label': _TG_STATUS_RU.get(st, st),
            'preview': full_text[:120],
            'full_text': full_text,
            'error_raw': str(d.last_error or ''),
            'error_label': _tg_error_label(d.last_error),
            'attempts': int(d.attempt_count or 0),
            'when_label': _fmt_admin_dt(d.sent_at or d.created_at, admin_tz),
            'created_label': _fmt_admin_dt(d.created_at, admin_tz),
            'next_attempt_label': _fmt_admin_dt(d.next_attempt_at, admin_tz) if getattr(d, 'next_attempt_at', None) else '',
            'sent_label': _fmt_admin_dt(d.sent_at, admin_tz),
        })
    return jsonify({
        'ok': True,
        'admin_tz': admin_tz,
        'user': {
            'user_id': user.id,
            'username': user.username,
            'role': user.role,
            'chat_id': profile.telegram_chat_id,
            'tg_username': _normalize_tg_handle(getattr(profile, 'telegram_id', None)),
            'timezone': effective_timezone_name(user),
            'notifications_enabled': bool(getattr(profile, 'telegram_notifications_enabled', False)),
            'quiet_start': getattr(profile, 'tg_quiet_hours_start', None),
            'quiet_end': getattr(profile, 'tg_quiet_hours_end', None),
        },
        'flags': flags,
        'lead_times': lead_times,
        'digests': digests,
        'deliveries': recent,
    })


@admin_bp.route('/admin/telegram-links/<int:user_id>/unlink', methods=['POST'])
@login_required
def admin_telegram_unlink(user_id: int):
    """Ручная отвязка Telegram-профиля администратором/создателем."""
    if not (current_user.is_admin() or current_user.is_creator()):
        abort(403)
    from app.models import UserProfile
    from app.telegram.sessions import revoke_session
    user = User.query.get_or_404(user_id)
    profile = UserProfile.query.filter_by(user_id=user_id).first()
    if not profile or profile.telegram_chat_id is None:
        if request.headers.get('Accept', '').startswith('application/json'):
            return jsonify({'ok': False, 'error': f'У пользователя #{user_id} Telegram не привязан.'}), 404
        flash(f'У пользователя #{user_id} Telegram не привязан.', 'info')
        return redirect(url_for('admin.admin_telegram_links'))
    old_chat_id = profile.telegram_chat_id
    profile.telegram_chat_id = None
    if hasattr(profile, 'telegram_link_version'):
        profile.telegram_link_version = int(profile.telegram_link_version or 0) + 1
    db.session.commit()
    try:
        from app.realtime.events import emit_admin_event
        emit_admin_event(
            'admin.telegram_updated',
            entity_kind='telegram_link',
            entity_id=user.id,
            payload={'user_id': user.id, 'username': user.username, 'action': 'unlink'},
            actor_id=current_user.id,
        )
    except Exception:
        pass
    try:
        revoke_session(int(user_id), all_sessions=True)
    except Exception:
        logger.warning('Failed to revoke Telegram Mini App sessions for user_id=%s', user_id)
    try:
        from app.telemetry.product_events import emit_telegram_event
        emit_telegram_event(
            action='Администратор отвязал Telegram',
            actor_role=str(getattr(current_user, 'role', 'admin')),
            actor_id=int(current_user.id),
            actor_name=f'@{current_user.username} (#{current_user.id})',
            section='Админка · Telegram-привязки',
            target=f'Пользователь #{user.id} (@{user.username}), chat #{old_chat_id}',
            status='ok',
            technical={'target_user_id': user.id, 'old_chat_id': old_chat_id},
        )
    except Exception:
        pass
    if request.headers.get('Accept', '').startswith('application/json'):
        return jsonify({'ok': True, 'user_id': user.id})
    flash(f'Telegram отвязан у пользователя #{user.id} (@{user.username}). Сессии Mini App отозваны.', 'success')
    return redirect(url_for('admin.admin_telegram_links'))


# Wave 1, Wave 2 & Wave 3 functional upgrade routes (v3.14.0 – v3.16.0)
from app.admin import wave1_api  # noqa: E402,F401
from app.admin import wave2_api  # noqa: E402,F401
from app.admin import wave3_api  # noqa: E402,F401



