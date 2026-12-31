"""
Инициализация Flask приложения
"""
import os
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass
import logging
import threading
import time
import uuid
import json
import sys
from flask import Flask, request, jsonify
from flask_login import LoginManager
from flask_wtf import CSRFProtect
from sqlalchemy import inspect, text
from zoneinfo import ZoneInfo  # comment
from datetime import datetime, timezone  # comment
from werkzeug.exceptions import HTTPException
from werkzeug.exceptions import RequestEntityTooLarge

from flask_migrate import Migrate
from app.models import db
from core.audit_logger import audit_logger
from app.models import User, MOSCOW_TZ  # comment
from app.family_comments import family_comments_bp
from app.logging_core import configure_logging

csrf = CSRFProtect()
login_manager = LoginManager()
migrate = Migrate()


def _should_skip_database_bootstrap(config, *, argv=None, environ=None, is_test_process=False):
    environ = os.environ if environ is None else environ
    argv = sys.argv[1:] if argv is None else argv
    flask_cli = environ.get('FLASK_RUN_FROM_CLI', '').strip().lower() in {'1', 'true', 'yes', 'on'}
    cli_is_web_server = flask_cli and 'run' in argv
    return bool(
        config.get('SKIP_DATABASE_BOOTSTRAP')
        or config.get('TESTING')
        or is_test_process
        or (flask_cli and not cli_is_web_server)
        or environ.get('BOOSTUDY_SKIP_DATABASE_BOOTSTRAP', '').strip().lower() in {'1', 'true', 'yes', 'on'}
    )


def create_app(config_name=None):
    """
    Фабрика приложений Flask
    Создает и настраивает экземпляр Flask приложения
    """
    base_dir = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
    template_dir = os.path.join(base_dir, 'templates')
    static_dir = os.path.join(base_dir, 'static')
    
    app = Flask(__name__, 
                template_folder=template_dir,
                static_folder=static_dir)

    from app.json_provider import BooJSONProvider
    app.json = BooJSONProvider(app)
    
    is_test_process = 'pytest' in sys.modules
    safe_ai_lab_db_mode = os.environ.get('AI_LAB_SAFE_DB_MODE', '').strip().lower() in {'1', 'true', 'yes', 'on'}
    db_path = os.environ.get('SQLITE_DB_PATH') or os.path.abspath(os.path.join(base_dir, 'instance', 'boostudy_dev.db'))
    if safe_ai_lab_db_mode and not os.environ.get('AI_LAB_SAFE_DB_PATH'):
        raise RuntimeError('AI_LAB_SAFE_DB_PATH обязателен в безопасном режиме AI Lab.')
    if not is_test_process and not safe_ai_lab_db_mode:
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
    
    database_url = os.environ.get('DATABASE_URL')
    database_url_source = None
    external_db_url = os.environ.get('DATABASE_EXTERNAL_URL')
    postgres_alt_url = os.environ.get('POSTGRES_URL')

    def _normalize_db_url(url: str | None) -> str | None:
        if not url:
            return None
        url = url.strip()
        if not url:
            return None
        if url.startswith('postgres://'):
            return url.replace('postgres://', 'postgresql://', 1)
        return url

    database_url = _normalize_db_url(database_url)
    external_db_url = _normalize_db_url(external_db_url)
    postgres_alt_url = _normalize_db_url(postgres_alt_url)

    # Priority:
    # 1. DATABASE_EXTERNAL_URL — explicit external override
    # 2. DATABASE_URL          — primary runtime DSN
    # 3. POSTGRES_URL          — legacy fallback only if DATABASE_URL is absent
    selected_database_url = None
    if external_db_url:
        selected_database_url = external_db_url
        database_url_source = 'DATABASE_EXTERNAL_URL'
    elif database_url:
        selected_database_url = database_url
        database_url_source = 'DATABASE_URL'
    elif postgres_alt_url:
        selected_database_url = postgres_alt_url
        database_url_source = 'POSTGRES_URL'
    runtime_environment = (os.environ.get('ENVIRONMENT') or 'local').strip().lower()
    is_celery_beat = os.environ.get('BOOSTUDY_CELERY_BEAT_MODE', '').strip() == '1'
    if runtime_environment in {'production', 'staging', 'sandbox'} and not is_celery_beat:
        from app.telegram.config import validate_public_telegram_config
        validate_public_telegram_config()
    if not selected_database_url and runtime_environment in {'production', 'staging', 'sandbox'}:
        raise RuntimeError(
            f"DATABASE_URL is required in '{runtime_environment}' environment. "
            "Refusing to start with local SQLite storage."
        )
    if (
        selected_database_url
        and runtime_environment in {'production', 'staging', 'sandbox'}
        and not any(token in selected_database_url.lower() for token in ('postgresql://', 'postgres://'))
    ):
        raise RuntimeError(
            f"A PostgreSQL DATABASE_URL is required in '{runtime_environment}' environment."
        )

    if selected_database_url:
        database_url = selected_database_url
        app.config['SQLALCHEMY_DATABASE_URI'] = selected_database_url
    else:
        app.config['SQLALCHEMY_DATABASE_URI'] = (
            'sqlite:///:memory:' if is_test_process and not os.environ.get('SQLITE_DB_PATH')
            else f'sqlite:///{db_path}'
        )
        database_url_source = 'sqlite'
    
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 31536000
    def _is_background_cli_process() -> bool:
        import sys as _sys
        if str(os.environ.get('SQLALCHEMY_USE_NULL_POOL', '')).strip().lower() in {'1', 'true', 'yes', 'on'}:
            return True
        argv_joined = ' '.join(_sys.argv or []).lower()
        argv0 = os.path.basename((_sys.argv or [''])[0]).lower()
        return (
            'celery' in argv0
            or 'app.telegram.polling' in argv_joined
            or 'celery_app' in argv_joined
        )

    is_bg_cli_process = _is_background_cli_process()
    if selected_database_url and ('postgresql' in selected_database_url or 'postgres' in selected_database_url):
        if is_bg_cli_process:
            from sqlalchemy.pool import NullPool
            app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
                'poolclass': NullPool,
                'pool_pre_ping': True,
            }
        else:
            app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
                'pool_pre_ping': True,
                'pool_size': int(os.environ.get('SQLALCHEMY_POOL_SIZE', '10')),
                'max_overflow': int(os.environ.get('SQLALCHEMY_MAX_OVERFLOW', '15')),
                'pool_timeout': int(os.environ.get('SQLALCHEMY_POOL_TIMEOUT', '15')),
                'pool_recycle': int(os.environ.get('SQLALCHEMY_POOL_RECYCLE', '1800')),
            }
    ENVIRONMENT = os.environ.get('ENVIRONMENT', 'local')
    secret_key = os.environ.get('SECRET_KEY')
    if not secret_key:
        if ENVIRONMENT not in ('local', 'development', 'dev'):
            raise RuntimeError(
                f"SECRET_KEY is not set! Refusing to start in '{ENVIRONMENT}' environment. "
                "Set the SECRET_KEY environment variable."
            )
        import secrets as _secrets
        secret_key = _secrets.token_hex(32)
        logging.getLogger(__name__).warning(
            "SECRET_KEY not set — generated a random key. Sessions will reset on restart."
        )
    app.config['SECRET_KEY'] = secret_key
    app.config['WTF_CSRF_ENABLED'] = True
    app.config['WTF_CSRF_TIME_LIMIT'] = None
    cookie_secure = (
        runtime_environment in {'production', 'staging', 'sandbox'}
        or os.environ.get('COOKIE_SECURE', '').strip().lower() in {'1', 'true', 'yes', 'on'}
    )
    app.config.update(
        SESSION_COOKIE_SECURE=cookie_secure,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        REMEMBER_COOKIE_SECURE=cookie_secure,
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SAMESITE='Lax',
    )
    app.config['TRAINER_URL'] = (os.environ.get('TRAINER_URL') or '').strip() or None
    app.config['TRAINER_SHARED_SECRET'] = (os.environ.get('TRAINER_SHARED_SECRET') or '').strip() or None
    # The module stays deployed but is closed until the subscription rollout is ready.
    app.config['TRAINER_ENABLED'] = (os.environ.get('TRAINER_ENABLED', 'true') or '').strip().lower() in {'1', 'true', 'yes', 'on'}
    app.config['REDIS_URL'] = (
        os.environ.get('REDIS_URL')
        or os.environ.get('CELERY_BROKER_URL')
        or os.environ.get('CELERY_RESULT_BACKEND')
        or ''
    ).strip() or None
    
    app.config['MIRO_ACCESS_TOKEN'] = (os.environ.get('MIRO_ACCESS_TOKEN') or '').strip() or None
    app.config['MIRO_CLIENT_ID'] = (os.environ.get('MIRO_CLIENT_ID') or '').strip() or None
    app.config['MIRO_CLIENT_SECRET'] = (os.environ.get('MIRO_CLIENT_SECRET') or '').strip() or None
    app.config['MIRO_REDIRECT_URI'] = (os.environ.get('MIRO_REDIRECT_URI') or '').strip() or None  # например https://boostudy.ru/auth/miro/callback
    
    app.config['DAILY_API_KEY'] = (os.environ.get('DAILY_API_KEY') or '').strip() or None
    app.config['DAILY_DOMAIN'] = (os.environ.get('DAILY_DOMAIN') or 'urep').strip()
    
    app.config['AVATAR_UPLOAD_ROOT'] = (os.environ.get('AVATAR_UPLOAD_ROOT') or '').strip() or None
    app.config['COVER_UPLOAD_ROOT'] = (os.environ.get('COVER_UPLOAD_ROOT') or '').strip() or None
    app.config['THEORY_UPLOAD_ROOT'] = (os.environ.get('THEORY_UPLOAD_ROOT') or '').strip() or None
    # Материалы уроков должны жить в persistent volume, а не внутри образа web-приложения.
    app.config['LESSON_UPLOAD_ROOT'] = (os.environ.get('LESSON_UPLOAD_ROOT') or '').strip().rstrip(os.sep) or None
    # Корень папки вложений заданий (uploads/task_attachments). На Timeweb можно задать путь к volume.
    app.config['TASK_ATTACHMENTS_ROOT'] = (os.environ.get('TASK_ATTACHMENTS_ROOT') or '').strip().rstrip(os.sep) or None
    # Корень папки вложений ответов учеников (uploads/answer_attachments).
    app.config['ANSWER_ATTACHMENTS_ROOT'] = os.environ.get('ANSWER_ATTACHMENTS_ROOT') or os.path.join(base_dir, 'uploads', 'answer_attachments')

    app.config['MAX_CONTENT_LENGTH'] = None
    # Гостю разрешены исходные файлы КЕГЭ: ограничение отдельного файла и
    # суммарного запроса остаётся конечным, но не режет типовые .xlsx/.zip.
    app.config['GUEST_MAX_FILE_BYTES'] = int(os.environ.get('GUEST_MAX_FILE_BYTES') or 25 * 1024 * 1024)
    app.config['GUEST_MAX_UPLOAD_BYTES'] = int(os.environ.get('GUEST_MAX_UPLOAD_BYTES') or 50 * 1024 * 1024)

    app.config['S3_ENDPOINT_URL'] = (os.environ.get('S3_ENDPOINT_URL') or '').strip() or None
    app.config['S3_ACCESS_KEY'] = (os.environ.get('S3_ACCESS_KEY') or '').strip() or None
    app.config['S3_SECRET_KEY'] = (os.environ.get('S3_SECRET_KEY') or '').strip() or None
    app.config['S3_BUCKET'] = (os.environ.get('S3_BUCKET') or '').strip() or 'boostudy'
    app.config['STORAGE_BACKEND'] = (os.environ.get('STORAGE_BACKEND') or '').strip().lower() or None
    app.config['GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON'] = (os.environ.get('GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON') or '').strip() or None
    app.config['GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE'] = (os.environ.get('GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE') or '').strip() or None
    app.config['GOOGLE_DRIVE_OAUTH_CLIENT_JSON'] = (os.environ.get('GOOGLE_DRIVE_OAUTH_CLIENT_JSON') or '').strip() or None
    app.config['GOOGLE_DRIVE_OAUTH_CLIENT_FILE'] = (os.environ.get('GOOGLE_DRIVE_OAUTH_CLIENT_FILE') or '').strip() or None
    app.config['GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN'] = (os.environ.get('GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN') or '').strip() or None
    app.config['GOOGLE_DRIVE_FOLDER_ID'] = (
        (os.environ.get('GOOGLE_DRIVE_FOLDER_ID') or '').strip()
        or '1YkwyCAzWBDsozXvowVF-TZvbpJ0g_jON'
    )

    app.config['ADMIN_URL'] = (os.environ.get('ADMIN_URL') or '').strip().rstrip('/') or None
    
    app.config['IS_SANDBOX'] = os.environ.get('IS_SANDBOX', 'False').lower() == 'true'
    # Для переключателя Прод ↔ Песочница в QA God Mode (автовход через подписанный токен)
    app.config['PROD_URL'] = (os.environ.get('PROD_URL') or '').strip().rstrip('/') or None
    app.config['SANDBOX_URL'] = (os.environ.get('SANDBOX_URL') or '').strip().rstrip('/') or None
    app.config['CROSS_ENV_LOGIN_SECRET'] = (os.environ.get('CROSS_ENV_LOGIN_SECRET') or '').strip() or None

    # Демо-сайт: отдельный инстанс с отдельной БД (изоляция от прода)
    # Значение: "true" / "1" / "yes" (без учёта регистра и пробелов)
    _demo = (os.environ.get('DEMO_SITE') or '').strip().lower()
    app.config['DEMO_SITE'] = _demo in ('true', '1', 'yes')
    logging.getLogger(__name__).info('DEMO_SITE=%s (env raw=%r)', app.config['DEMO_SITE'], os.environ.get('DEMO_SITE'))
    # Демо-версия сохранена как концепт (архив/исследования) и полностью отключена от маршрутов платформы.
    # Доступ запрещен (404). Включение возможно только при явном ENABLE_DEMO_CONCEPT=true в окружении.
    _demo_concept = (os.environ.get('ENABLE_DEMO_CONCEPT') or '').strip().lower()
    app.config['ENABLE_DEMO_CONCEPT'] = _demo_concept in ('true', '1', 'yes')
    app.config['DEMO_BASE_URL'] = (os.environ.get('DEMO_BASE_URL') or '').strip().rstrip('/') or None
    # Демо по хосту: если запрос на этот домен — считаем инстанс демо (для одного деплоя с двумя доменами)
    app.config['DEMO_HOST'] = (os.environ.get('DEMO_HOST') or '').strip().lower() or None  # например demo.boostudy.ru
    if app.config['DEMO_SITE']:
        app.config['DEMO_CREATOR_AVATAR_URL'] = (os.environ.get('DEMO_CREATOR_AVATAR_URL') or '').strip() or None
        app.config['DEMO_CREATOR_COVER_URL'] = (os.environ.get('DEMO_CREATOR_COVER_URL') or '').strip() or None
        demo_db_url = _normalize_db_url(os.environ.get('DEMO_DATABASE_URL') or os.environ.get('DATABASE_URL'))
        if demo_db_url:
            app.config['SQLALCHEMY_DATABASE_URI'] = demo_db_url
        # иначе оставляем уже установленный DATABASE_URL выше
    
    # Test and one-off maintenance callers may provide a mapping of overrides.
    # It must be applied before Flask-SQLAlchemy is initialised: changing the
    # database URI afterwards keeps the old engine alive and lets tests leak
    # tables between otherwise isolated application instances.
    if isinstance(config_name, dict):
        app.config.update(config_name)

    app.config['SKIP_DATABASE_BOOTSTRAP'] = _should_skip_database_bootstrap(
        app.config,
        is_test_process=is_test_process,
    )

    safe_ai_lab_database = None
    if safe_ai_lab_db_mode:
        from app.ai_lab.database_safety import validate_ai_lab_sqlite_config

        safe_ai_lab_database = validate_ai_lab_sqlite_config(
            expected_path=os.environ['AI_LAB_SAFE_DB_PATH'],
            sqlite_db_path=os.environ.get('SQLITE_DB_PATH'),
            database_url=os.environ.get('DATABASE_URL'),
            configured_database_url=app.config.get('SQLALCHEMY_DATABASE_URI'),
            skip_database_bootstrap=app.config['SKIP_DATABASE_BOOTSTRAP'],
            runtime_environment=runtime_environment,
        )
        app.config['AI_LAB_SAFE_DB_PATH'] = str(safe_ai_lab_database[0])
        app.config['AI_LAB_SAFE_DB_IDENTITY'] = safe_ai_lab_database[1]
        app.config['AI_LAB_SAFE_DB_MODE'] = True
        app.config['AI_LAB_PLATFORM_TEST_USER_IDS'] = os.environ.get('AI_LAB_PLATFORM_TEST_USER_IDS', '')

    def is_ai_lab_synthetic_platform_user(user_id):
        if not safe_ai_lab_db_mode or not app.config.get('AI_LAB_SAFE_DB_PATH'):
            return False
        allowed_ids = {
            value.strip()
            for value in os.environ.get('AI_LAB_PLATFORM_TEST_USER_IDS', '').replace(';', ',').split(',')
            if value.strip()
        }
        return str(user_id) in allowed_ids

    app.jinja_env.globals['is_ai_lab_synthetic_platform_user'] = is_ai_lab_synthetic_platform_user
    app.jinja_env.globals['has_endpoint'] = lambda ep: ep in app.view_functions

    logger = configure_logging(base_dir=base_dir, environment=ENVIRONMENT, service_name='boostudy')

    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        if runtime_environment in {'production', 'staging'} and request.is_secure:
            response.headers.setdefault(
                'Strict-Transport-Security',
                'max-age=31536000; includeSubDomains',
            )
        return response

    csrf.init_app(app)
    db.init_app(app)
    if safe_ai_lab_database:
        from app.ai_lab.database_safety import register_sqlite_identity_guard

        with app.app_context():
            register_sqlite_identity_guard(db.engine, *safe_ai_lab_database)
    from app.task_bank.exposure import register_task_exposure_listeners
    register_task_exposure_listeners()
    # Keep Alembic independent from the current working directory.  A relative
    # default can make one-off production commands discover zero revisions.
    migrate.init_app(app, db, directory=os.path.join(base_dir, 'migrations'))
    from app.commands.schema import schema_audit_command
    from app.commands.ai_review import ai_review_check_command
    from app.commands.fipi_bank_import import fipi_bank_import_command
    from app.commands.openfipi_bank_export import openfipi_bank_export_command
    from app.commands.openfipi_bank_import import openfipi_bank_import_command
    app.cli.add_command(schema_audit_command)
    app.cli.add_command(ai_review_check_command)
    app.cli.add_command(fipi_bank_import_command)
    app.cli.add_command(openfipi_bank_export_command)
    app.cli.add_command(openfipi_bank_import_command)
    audit_logger.init_app(app)

    from app.storage import storage as file_storage
    file_storage.init_app(app)

    login_manager.init_app(app)
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Для доступа к системе необходимо войти.'
    login_manager.login_message_category = 'warning'

    ratelimit_enabled = os.environ.get('RATELIMIT_ENABLED', 'true').strip().lower() == 'true'
    app.config['RATELIMIT_ENABLED'] = ratelimit_enabled
    from app.limiter import limiter
    limiter.init_app(app)
    
    @login_manager.user_loader
    def load_user(user_id):
        """Загрузка пользователя для Flask-Login"""
        try:
            raw_id, _, raw_version = str(user_id).partition(':')
            user = db.session.get(User, int(raw_id))
            session_version = int(raw_version) if raw_version else 0
            if user and bool(getattr(user, 'is_active', False)) and int(user.session_version or 0) == session_version:
                return user
        except (TypeError, ValueError):
            return None
        return None

    @app.errorhandler(RequestEntityTooLarge)
    def handle_request_entity_too_large(error):
        payload = {
            'success': False,
            'error': 'Файл не удалось передать целиком. Повторите загрузку или проверьте ограничение reverse proxy.',
        }
        try:
            accepts_json = (
                'application/json' in (request.headers.get('Accept') or '').lower()
                or request.path.startswith('/sandbox/api/')
                or request.path.startswith('/api/')
            )
        except Exception:
            accepts_json = False
        return jsonify(payload), 413

    @app.template_filter('format_dt_tz')  # comment
    def format_dt_tz(dt, tz_name='Europe/Moscow'):  # comment
        """Форматируем момент урока в выбранном IANA-поясе."""  # comment
        if not dt:  # comment
            return ''  # comment
        if isinstance(dt, datetime):  # comment
            from app.utils.lesson_time import lesson_storage_to_local
            value_local = lesson_storage_to_local(dt, tz_name)  # comment
            if value_local:
                return value_local.strftime('%d.%m.%Y %H:%M') + f" ({value_local.tzname() or ''})"  # comment
        return str(dt)  # comment

    @app.template_filter('to_tz')  # comment
    def to_tz(dt, tz_name='Europe/Moscow'):  # comment
        """
        Переводит момент урока в заданную IANA-зону.
        Legacy naive-значения сохраняют совместимое трактование старого московского времени.
        """  # comment
        if not dt:  # comment
            return None  # comment
        if isinstance(dt, datetime):  # comment
            from app.utils.lesson_time import lesson_storage_to_local
            return lesson_storage_to_local(dt, tz_name)  # comment
        return dt  # comment

    @app.template_filter('legacy_moscow_dt_label')
    def legacy_moscow_dt_label(dt, fmt='%d.%m.%Y %H:%M'):
        """Форматирует legacy naive-момент (Europe/Moscow) для таблиц аудита и дневника."""
        if not dt:
            return '—'
        if isinstance(dt, datetime):
            try:
                return dt.strftime(fmt)
            except Exception:
                return str(dt)
        return str(dt)

    @app.template_filter('user_dt')
    def user_dt(dt, format_string='%H:%M'):
        """
        Переводит момент урока в локальное время текущего пользователя и форматирует.
        """
        if not dt:
            return ''
        from flask_login import current_user
        try:
            from app.utils.datetime_utc import effective_timezone_name
            tz_name = effective_timezone_name(current_user)
        except Exception:
            tz_name = 'Europe/Moscow'
        
        if isinstance(dt, datetime):
            from app.utils.lesson_time import lesson_storage_to_local
            value_local = lesson_storage_to_local(dt, tz_name)
            if value_local:
                return value_local.strftime(format_string)
        return str(dt)

    @app.template_filter('user_dt_label')
    def user_dt_label(dt, format_string='%d.%m.%Y %H:%M'):
        """Форматирует дату/время в локальном часовом поясе пользователя."""
        return user_dt(dt, format_string)

    @app.template_filter('is_kege_triple')
    def is_kege_triple_filter(task):
        from app.utils.kege_triple import is_kege_triple_task
        return is_kege_triple_task(task)

    @app.template_filter('triple_grade')
    def triple_grade_filter(expected, submitted=''):
        from app.utils.kege_triple import grade_triple_answer
        return grade_triple_answer(expected or '', submitted or '')

    @app.before_request
    def _track_admin_return_url():
        try:
            from urllib.parse import urlparse
            from flask import request, session
            if request.method == 'GET' and request.path.startswith('/admin'):
                ref = request.referrer or ''
                if ref:
                    parsed = urlparse(ref)
                    if (not parsed.netloc or parsed.netloc == request.host) and parsed.path:
                        p = parsed.path
                        if not p.startswith(('/admin', '/api', '/static', '/internal')):
                            session['admin_return_url'] = p + (f'?{parsed.query}' if parsed.query else '')
        except Exception:
            pass

    @app.template_filter('iso_z')
    def iso_z_filter(dt):
        """Форматирует aware UTC момент как ISO-8601 строку с Z."""
        if not dt:
            return ''
        from app.utils.timezone import format_utc_iso_z
        return format_utc_iso_z(dt) or ''
    
    ENVIRONMENT = os.environ.get('ENVIRONMENT', 'local')
    logger.info(f"=== Application Initialization ===")
    logger.info(f"Environment: {ENVIRONMENT}")
    if app.config['SKIP_DATABASE_BOOTSTRAP']:
        logger.info('Database startup bootstrap skipped by safe execution mode')
    elif database_url:
        logger.info(f"Using database source: {database_url_source}")
        logger.info("Database type: PostgreSQL")
        
        try:
            with app.app_context():
                db.session.execute(text("SELECT 1"))
                logger.info("✓ Database connection: OK")
                from app.utils.db_migrations import (
                    ensure_schema_columns,
                    is_auto_db_schema_sync_enabled,
                )
                if is_auto_db_schema_sync_enabled():
                    # Только для одиночного процесса / локали. В multi-worker используйте ``flask db upgrade``.
                    from app.models import Assignment, AssignmentTask, Submission, Answer  # noqa: F401
                    from app.models import LessonWhiteboard  # noqa: F401
                    from app.models import Subject, KnowledgeNode, UserMastery, AnalyticsEvent  # noqa: F401
                    from app.models import TheoryBlock, StudentTheoryAccess  # noqa: F401
                    db.create_all()
                    try:
                        ensure_schema_columns(app)
                        logger.info("✓ Database schema migrations (AUTO_DB_SCHEMA_SYNC): OK")
                    except Exception as mig_error:
                        logger.warning("⚠ Schema migration failed: %s", mig_error)
                        logger.warning(
                            "Application will continue; fix DB with ``flask db upgrade`` "
                            "or retry with AUTO_DB_SCHEMA_SYNC=1 in a single process."
                        )
                else:
                    logger.info(
                        "Database schema auto-sync is disabled (default). "
                        "Apply migrations with ``flask db upgrade``. "
                        "For legacy auto-sync set AUTO_DB_SCHEMA_SYNC=1 (single-worker only)."
                    )
        except Exception as e:
            logger.warning(f"⚠ Database connection check failed: {str(e)}")
            logger.warning("Application will continue, but database operations may fail")
    else:
        logger.warning("DATABASE_URL not set, using SQLite")
        logger.warning("This is likely a local development environment")
        try:
            with app.app_context():
                # Локальная sqlite-сборка должна подхватывать новые таблицы автоматически,
                # иначе свежие модели вроде CodePlaybackTrace ломают workspace на старте.
                db.create_all()
                try:
                    with db.engine.connect() as conn:
                        conn.execute(db.text("ALTER TABLE Students ADD COLUMN mentor_id INTEGER REFERENCES Users(id)"))
                        conn.commit()
                except Exception:
                    pass
                try:
                    with db.engine.connect() as conn:
                        conn.execute(db.text("ALTER TABLE Assignments ADD COLUMN status VARCHAR(30) DEFAULT 'active'"))
                        conn.commit()
                except Exception:
                    pass
                # SQLite не умеет менять существующие таблицы через create_all().
                # Поэтому локальная база должна догонять expand-изменения курса без
                # ручного удаления данных или запуска production-миграций.
                schema = inspect(db.engine)
                table_names = {name.lower(): name for name in schema.get_table_names()}
                from alembic.migration import MigrationContext
                from alembic.operations import Operations

                with db.engine.begin() as conn:
                    operations = Operations(MigrationContext.configure(conn))

                    courses_table = table_names.get('courses')
                    if courses_table:
                        course_columns = {column['name'] for column in schema.get_columns(courses_table)}
                        with operations.batch_alter_table(courses_table) as batch:
                            if 'learning_goal' not in course_columns:
                                batch.add_column(db.Column('learning_goal', db.Text, nullable=True))
                            if 'expected_result' not in course_columns:
                                batch.add_column(db.Column('expected_result', db.Text, nullable=True))
                            if 'default_lesson_duration' not in course_columns:
                                batch.add_column(db.Column('default_lesson_duration', db.Integer, nullable=True))
                        conn.execute(text(f'UPDATE "{courses_table}" SET default_lesson_duration = 60 WHERE default_lesson_duration IS NULL'))

                    modules_table = table_names.get('coursemodules')
                    if modules_table:
                        module_columns = {column['name'] for column in schema.get_columns(modules_table)}
                        if 'learning_result' not in module_columns:
                            operations.add_column(modules_table, db.Column('learning_result', db.Text, nullable=True))

                    lessons_table = table_names.get('lessons')
                    if lessons_table:
                        lesson_columns = {column['name']: column for column in schema.get_columns(lessons_table)}
                        lesson_indexes = {index['name'] for index in schema.get_indexes(lessons_table)}
                        with operations.batch_alter_table(lessons_table) as batch:
                            if 'learning_trajectory_id' not in lesson_columns:
                                batch.add_column(db.Column('learning_trajectory_id', db.Integer, nullable=True))
                                if 'ix_Lessons_learning_trajectory_id' not in lesson_indexes:
                                    batch.create_index('ix_Lessons_learning_trajectory_id', ['learning_trajectory_id'], unique=False)
                            if 'course_order_index' not in lesson_columns:
                                batch.add_column(db.Column('course_order_index', db.Integer, nullable=True))
                                if 'ix_Lessons_course_order_index' not in lesson_indexes:
                                    batch.create_index('ix_Lessons_course_order_index', ['course_order_index'], unique=False)
                            if lesson_columns.get('lesson_date', {}).get('nullable') is False:
                                batch.alter_column(
                                    'lesson_date',
                                    existing_type=lesson_columns['lesson_date']['type'],
                                    nullable=True,
                                )
                        conn.execute(text(f'UPDATE "{lessons_table}" SET course_order_index = 0 WHERE course_order_index IS NULL'))
                # Локальный процесс однопоточный, поэтому здесь безопасно применить
                # общий expand-only bootstrap для существующих SQLite-таблиц.
                from app.utils.db_migrations import ensure_schema_columns
                ensure_schema_columns(app)
                logger.info("✓ Local SQLite schema ensured via db.create_all()")
        except Exception as schema_error:
            logger.warning("⚠ Local SQLite schema bootstrap failed: %s", schema_error)

    if not app.config['SKIP_DATABASE_BOOTSTRAP']:
        try:
            with app.app_context():
                from app.utils.reserved_creator import ensure_reserved_creator
                if ensure_reserved_creator():
                    logger.info("✓ Local creator bootstrap completed")

                # V2 Автоматический пересчёт уровней и опыта пользователей (однократный запуск)
                try:
                    from app.utils.db_migrations import _rebalance_v2_student_xp_and_levels
                    _rebalance_v2_student_xp_and_levels(app)
                except Exception as rebalance_err:
                    logger.warning("⚠ V2 XP rebalance bootstrap warning: %s", rebalance_err)

                if ENVIRONMENT in ('local', 'development', 'dev') and not app.config.get('TESTING'):
                    from app.utils.local_dev_profile_pool import ensure_local_dev_profile_pool
                    ensure_local_dev_profile_pool()
                    logger.info("✓ Local role-check profile pool ensured")

                if not app.config.get('TESTING'):
                    try:
                        from scripts.seed_demo_student import ensure_demo_student_bootstrap
                        ensure_demo_student_bootstrap(app)
                    except Exception as demo_bootstrap_err:
                        logger.warning("⚠ Demo student showcase bootstrap warning: %s", demo_bootstrap_err)
        except Exception as creator_error:
            logger.warning("⚠ Reserved creator bootstrap failed: %s", creator_error)

    logger.info(f"SECRET_KEY set: {'YES' if os.environ.get('SECRET_KEY') else 'NO'}")
    logger.info(f"=== Initialization Complete ===")

    app.config['_WORKSPACE_AUTOSAVE_STARTED'] = False

    @app.before_request
    def _attach_request_id():
        from flask import g, request
        g.request_started_at = time.perf_counter()
        incoming = (request.headers.get('X-Request-ID') or '').strip()
        g.request_id = incoming or uuid.uuid4().hex

    def _agent_debug_log(hypothesis_id: str, message: str, data: dict | None = None, run_id: str = 'run1') -> None:
        # region agent log
        try:
            payload = {
                'sessionId': '14a550',
                'runId': run_id,
                'hypothesisId': hypothesis_id,
                'location': 'app/__init__.py',
                'message': message,
                'data': data or {},
                'timestamp': int(time.time() * 1000),
            }
            with open('debug-14a550.log', 'a', encoding='utf-8') as f:
                f.write(json.dumps(payload, ensure_ascii=False) + '\n')
        except Exception:
            pass
        # endregion

    @app.after_request
    def _log_request(response):
        from flask import g, request
        started = getattr(g, 'request_started_at', None)
        duration_ms = None
        if started is not None:
            duration_ms = int((time.perf_counter() - started) * 1000)
        request_id = getattr(g, 'request_id', None)
        if request_id:
            response.headers['X-Request-ID'] = request_id

        logging.getLogger('http.request').info(
            'http_request',
            extra={
                'event': 'http_request',
                'status': response.status_code,
                'method': request.method,
                'url': request.path,
                'duration_ms': duration_ms,
                'request_id': request_id,
                'trace_id': request_id,
            }
        )
        if response.status_code >= 400:
            _agent_debug_log(
                'H6',
                'http_error_response',
                {
                    'status': response.status_code,
                    'method': request.method,
                    'path': request.path,
                    'duration_ms': duration_ms,
                    'request_id': request_id,
                }
            )
        return response
    
    from app.auth import auth_bp
    from app.main import main_bp
    from app.students import students_bp
    from app.lessons import lessons_bp
    from app.admin import admin_bp
    from app.admin.qa_management import qa_bp as qa_admin_bp
    from app.qa.routes import qa_tester_bp
    from app.qa.sandbox_routes import qa_sandbox_bp
    from app.qa.api import qa_api_bp
    from app.task_generator import task_generator_bp
    from app.api import api_bp
    from app.schedule import schedule_bp
    from app.timespace.routes import timespace_bp
    from app.timespace.reminder_routes import reminder_bp
    from app.schedule.prototype_routes import prototype_bp
    from app.templates_manager import templates_bp
    from app.parents import parents_bp
    from app.assignments import assignments_bp
    from app.remote_admin import remote_admin_bp
    from app.courses import courses_bp
    from app.library import library_bp
    from app.groups import groups_bp
    from app.notifications import notifications_bp
    from app.billing import billing_bp
    from app.trainer import trainer_bp
    from app.uploads import uploads_bp
    from app.storage.routes import storage_bp
    from app.chief_tester import chief_tester_bp
    from app.theory import theory_bp
    from app.reminders import reminders_bp
    from app.telegram.webhook import telegram_bp
    from app.telegram.mini_app import tg_app_bp
    from app.routes.webhooks import webhooks_bp
    from app.routes.tma import tma_bp
    from app.workspace import workspace_bp
    from app.task_workspace import task_workspace_bp
    from app.guest import guest_bp
    from app.oristera import oristera_bp
    # Демо-версия сохранена как концепт (архив/исследования) и полностью отключена от маршрутов платформы.
    # Доступ запрещен (404). Включение возможно только при явном ENABLE_DEMO_CONCEPT=true.
    if app.config.get('ENABLE_DEMO_CONCEPT', False):
        from app.demo import demo_bp
        app.register_blueprint(demo_bp, url_prefix='/demo')
    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(webhooks_bp)
    app.register_blueprint(tma_bp)
    from app.main.routes import presence_ping as _presence_ping_view
    csrf.exempt(_presence_ping_view)
    app.register_blueprint(students_bp)
    app.register_blueprint(lessons_bp)
    app.register_blueprint(admin_bp)
    from app.ai_lab.routes import ai_lab_bp
    app.register_blueprint(ai_lab_bp)
    from app.admin.impersonate import admin_impersonate_bp
    app.register_blueprint(admin_impersonate_bp)
    
    app.register_blueprint(qa_admin_bp)
    app.register_blueprint(qa_api_bp)
    app.register_blueprint(qa_tester_bp)
    app.register_blueprint(qa_sandbox_bp)

    from app.qa.routes import (
        index as qa_tester_index_view,
        get_assigned_test_cases,
        get_test_case_detail,
        get_test_case_steps,
        toggle_test_step,
        fail_test_case_with_report,
        create_bug_report_api,
        get_bug_report_comments,
        add_bug_report_comment,
        update_test_case_status
    )
    app.add_url_rule('/tester', endpoint='tester_workspace_v2', view_func=qa_tester_index_view)
    app.add_url_rule('/api/qa/assigned-test-cases', endpoint='api_qa_assigned_test_cases', view_func=get_assigned_test_cases)
    app.add_url_rule('/api/qa/test-cases/<int:tc_id>', endpoint='api_qa_test_case_detail', view_func=get_test_case_detail, methods=['GET'])
    app.add_url_rule('/api/qa/test-cases/<int:tc_id>/steps', endpoint='api_qa_test_case_steps', view_func=get_test_case_steps)
    app.add_url_rule('/api/qa/test-steps/<int:step_id>/toggle', endpoint='api_qa_test_step_toggle', view_func=toggle_test_step, methods=['POST'])
    app.add_url_rule('/api/qa/test-cases/<int:tc_id>/fail-with-report', endpoint='api_qa_test_case_fail_with_report', view_func=fail_test_case_with_report, methods=['POST'])
    app.add_url_rule('/api/qa/test-cases/<int:tc_id>/status', endpoint='api_qa_test_case_status_post', view_func=update_test_case_status, methods=['POST'])
    app.add_url_rule('/tester/test-cases/<int:tc_id>/status', endpoint='tester_test_case_status_post', view_func=update_test_case_status, methods=['POST'])
    app.add_url_rule('/api/qa/bug-reports/create', endpoint='api_qa_bug_reports_create', view_func=create_bug_report_api, methods=['POST'])
    app.add_url_rule('/api/qa/bug-reports/<int:bug_id>/comments', endpoint='api_qa_bug_report_comments_get', view_func=get_bug_report_comments, methods=['GET'])
    app.add_url_rule('/api/qa/bug-reports/<int:bug_id>/comments', endpoint='api_qa_bug_report_comments_add', view_func=add_bug_report_comment, methods=['POST'])

    # CSRF exceptions for QA AJAX APIs
    csrf.exempt(create_bug_report_api)
    csrf.exempt(add_bug_report_comment)
    csrf.exempt(update_test_case_status)
    csrf.exempt(toggle_test_step)
    csrf.exempt(fail_test_case_with_report)

    # CSRF exceptions for QA AJAX APIs
    from app.qa.routes import upload_video, upload_screenshot
    csrf.exempt(upload_video)
    csrf.exempt(upload_screenshot)

    # Исключаем десктопный API из CSRF проверки
    from app.qa.api import desktop_report
    csrf.exempt(desktop_report)
    app.register_blueprint(task_generator_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(schedule_bp)
    app.register_blueprint(timespace_bp)
    app.register_blueprint(reminder_bp)
    app.register_blueprint(prototype_bp)
    app.register_blueprint(templates_bp)
    app.register_blueprint(parents_bp)
    app.register_blueprint(assignments_bp)
    app.register_blueprint(remote_admin_bp)
    app.register_blueprint(courses_bp)
    app.register_blueprint(library_bp)
    app.register_blueprint(groups_bp)
    app.register_blueprint(notifications_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(trainer_bp)
    app.register_blueprint(uploads_bp)
    app.register_blueprint(storage_bp)
    
    app.register_blueprint(chief_tester_bp)
    app.register_blueprint(theory_bp)
    app.register_blueprint(reminders_bp)
    app.register_blueprint(telegram_bp)
    app.register_blueprint(tg_app_bp)
    csrf.exempt(tg_app_bp)
    from app.telegram.observability import telegram_observability_bp
    app.register_blueprint(telegram_observability_bp)
    csrf.exempt(telegram_observability_bp)

    from app.telegram.release_updates_api import release_updates_internal_bp
    app.register_blueprint(release_updates_internal_bp)
    csrf.exempt(release_updates_internal_bp)
    app.register_blueprint(workspace_bp)
    app.register_blueprint(family_comments_bp)
    app.register_blueprint(task_workspace_bp)
    app.register_blueprint(guest_bp)
    app.register_blueprint(oristera_bp)
    from app.sandbox.routes import sandbox_bp
    app.register_blueprint(sandbox_bp)
    from app.realtime import live_bp, register_session_hooks
    app.register_blueprint(live_bp)
    from app.onboarding import onboarding_bp
    app.register_blueprint(onboarding_bp)
    register_session_hooks(db)

    try:
        from app.utils.dev_logger import init_dev_logger
        init_dev_logger(app)
    except Exception as dev_err:
        logger.warning(f"Could not init dev_logger: {dev_err}")

    try:
        from flask_socketio import SocketIO
        
        # Select async mode dynamically: 'eventlet' only if eventlet monkey patching is active, otherwise 'threading'
        async_mode = 'threading'
        try:
            import eventlet
            if eventlet.patcher.is_monkey_patched('socket'):
                async_mode = 'eventlet'
        except ImportError:
            pass

        redis_url = None
        is_testing = bool(app.config.get('TESTING'))
        allow_queue = not is_testing or bool(app.config.get('FORCE_SOCKETIO_MESSAGE_QUEUE'))

        if allow_queue:
            raw_url = (app.config.get("SOCKETIO_MESSAGE_QUEUE") or app.config.get("REDIS_URL") or os.environ.get("REDIS_URL") or "").strip()
            if not raw_url and (os.environ.get("ENVIRONMENT") == "production" or os.path.exists("/.dockerenv")):
                raw_url = "redis://redis:6379/0"

            if raw_url and (raw_url.startswith("redis://") or raw_url.startswith("rediss://")):
                try:
                    import redis
                    test_r = redis.Redis.from_url(raw_url, socket_connect_timeout=1, socket_timeout=1)
                    test_r.ping()
                    redis_url = raw_url
                except Exception as redis_err:
                    logger.warning("Redis message queue is unavailable (%s); falling back to in-memory SocketIO.", type(redis_err).__name__)
                    redis_url = None

        env_name = os.environ.get("ENVIRONMENT", "development")
        socketio_kwargs = {
            "async_mode": async_mode,
            "cors_allowed_origins": "*",
            "max_http_buffer_size": 25 * 1024 * 1024,
            "logger": False,
            "engineio_logger": False,
        }
        if redis_url:
            socketio_kwargs["message_queue"] = redis_url
            socketio_kwargs["channel"] = f"boostudy_socketio_{env_name}"
            logger.info("SocketIO configured with Redis message queue (channel: %s)", socketio_kwargs["channel"])

        socketio = SocketIO(
            app,
            **socketio_kwargs
        )
        app.socketio = socketio
        from app.main.sandbox_socket import register_sandbox_socket
        register_sandbox_socket(socketio)
        from app.lessons.lesson_socket import register_lesson_socket
        register_lesson_socket(socketio, app=app)
        from app.task_workspace.socket import register_task_workspace_socket
        register_task_workspace_socket(socketio)
        from app.main.presence_socket import register_presence_socket
        register_presence_socket(socketio)
        from app.realtime import register_live_namespace
        register_live_namespace(socketio, app=app)
    except ImportError as e:
        app.socketio = None
        logging.getLogger(__name__).warning("Flask-SocketIO not available (install flask-socketio): %s", e)

    def _start_assignment_notification_worker() -> None:
        if app.config.get('_ASSIGNMENT_NOTIFY_WORKER_STARTED'):
            return
        poll_seconds = int(os.environ.get('ASSIGNMENT_NOTIFY_POLL_SECONDS', '60'))
        debounce_seconds = int(os.environ.get('ASSIGNMENT_NOTIFY_DEBOUNCE_SECONDS', '300'))

        def worker():
            while True:
                try:
                    with app.app_context():
                        try:
                            from app.notifications.service import process_pending_assignment_notifications
                            process_pending_assignment_notifications(debounce_seconds=debounce_seconds)
                        finally:
                            try:
                                if db.session.is_active:
                                    db.session.rollback()
                                db.session.remove()
                            except Exception:
                                pass
                except Exception as e:
                    try:
                        app.logger.warning(f"Assignment notification worker error: {e}")
                    except Exception:
                        pass
                time.sleep(poll_seconds)

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        app.config['_ASSIGNMENT_NOTIFY_WORKER_STARTED'] = True

    background_workers_enabled = (
        not app.config['SKIP_DATABASE_BOOTSTRAP']
        and not is_bg_cli_process
        and str(os.environ.get('DISABLE_BACKGROUND_WORKERS', '')).strip().lower() not in {'1', 'true', 'yes', 'on'}
    )
    if background_workers_enabled:
        _start_assignment_notification_worker()

    def _start_lesson_auto_complete_worker() -> None:
        if app.config.get('_LESSON_AUTO_COMPLETE_WORKER_STARTED'):
            return
        poll_seconds = int(os.environ.get('LESSON_AUTO_COMPLETE_POLL_SECONDS', '10'))

        def worker():
            while True:
                try:
                    with app.app_context():
                        try:
                            from app.lessons.routes import auto_complete_overdue_lessons
                            n = auto_complete_overdue_lessons()
                            if n:
                                app.logger.info(f"Recorded elapsed timer for {n} lesson(s); awaiting teacher confirmation")
                        finally:
                            try:
                                if db.session.is_active:
                                    db.session.rollback()
                                db.session.remove()
                            except Exception:
                                pass
                except Exception as e:
                    try:
                        app.logger.warning(f"Lesson auto-complete worker error: {e}")
                    except Exception:
                        pass
                time.sleep(poll_seconds)

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        app.config['_LESSON_AUTO_COMPLETE_WORKER_STARTED'] = True

    if background_workers_enabled:
        _start_lesson_auto_complete_worker()

    from app.auth.routes import logout
    csrf.exempt(logout)

    from app.admin.routes import maintenance_status_api
    csrf.exempt(maintenance_status_api)

    from app.api.routes import api_telegram_link_bot, api_internal_telegram_dispatch
    csrf.exempt(api_telegram_link_bot)
    csrf.exempt(api_internal_telegram_dispatch)

    from app.telegram.webhook import telegram_webhook, set_webhook
    csrf.exempt(telegram_webhook)
    csrf.exempt(set_webhook)
    csrf.exempt(webhooks_bp)
    csrf.exempt(tma_bp)

    from app.telegram.mini_app import (
        mini_app_api_dashboard,
        mini_app_api_context,
        mini_app_api_context_switch,
        mini_app_api_home,
        mini_app_api_action_center,
        mini_app_api_teacher_review_queue,
        mini_app_api_teacher_students,
        mini_app_api_parent_children_summary,
        mini_app_api_parent_digest,
        mini_app_api_parent_context_switch,
        mini_app_api_operations_summary,
        mini_app_api_operations_problems,
        mini_app_api_operations_user_search,
        mini_app_api_student_assignments,
        mini_app_api_schedule,
        mini_app_api_progress,
        mini_app_api_theory_index,
        mini_app_api_theory_article,
        mini_app_api_profile,
        mini_app_api_broadcast_create,
        mini_app_api_creator_students,
        mini_app_api_assignments,
        mini_app_api_profile_notifications,
        mini_app_api_creator_bug_reports,
        mini_app_api_creator_bug_reports_reply,
        mini_app_api_creator_stats,
        mini_app_api_creator_broadcasts,
    )
    for _fn in (
        mini_app_api_dashboard,
        mini_app_api_context,
        mini_app_api_context_switch,
        mini_app_api_home,
        mini_app_api_action_center,
        mini_app_api_teacher_review_queue,
        mini_app_api_teacher_students,
        mini_app_api_parent_children_summary,
        mini_app_api_parent_digest,
        mini_app_api_parent_context_switch,
        mini_app_api_operations_summary,
        mini_app_api_operations_problems,
        mini_app_api_operations_user_search,
        mini_app_api_student_assignments,
        mini_app_api_schedule,
        mini_app_api_progress,
        mini_app_api_theory_index,
        mini_app_api_theory_article,
        mini_app_api_profile,
        mini_app_api_broadcast_create,
        mini_app_api_creator_students,
        mini_app_api_assignments,
        mini_app_api_profile_notifications,
        mini_app_api_creator_bug_reports,
        mini_app_api_creator_bug_reports_reply,
        mini_app_api_creator_stats,
        mini_app_api_creator_broadcasts,
    ):
        csrf.exempt(_fn)

    @app.context_processor
    def inject_csrf_token():
        from flask_wtf.csrf import generate_csrf
        return dict(csrf_token=generate_csrf)

    @app.context_processor
    def inject_timespace_reminder_feature():
        from app.timespace.flags import reminders_enabled
        return {'timespace_reminders_enabled': reminders_enabled()}

    @app.context_processor
    def inject_dev_tools_access():
        """Expose the local role switcher consistently in every V2 layout.

        Blueprint context processors apply only to templates rendered by that
        blueprint.  The switcher is shared by the whole V2 shell, so its access
        flag must be application-wide; otherwise it silently disappears on
        pages served by courses, students, lessons and other blueprints.
        """
        from flask import session as flask_session
        from flask_login import current_user

        user_can_use_tools = False
        if current_user and getattr(current_user, 'is_authenticated', False):
            try:
                role = (getattr(current_user, 'role', '') or '').lower()
                role_flags = (
                    getattr(current_user, 'is_admin', lambda: False)()
                    or getattr(current_user, 'is_creator', lambda: False)()
                    or getattr(current_user, 'is_chief_tester', lambda: False)()
                    or getattr(current_user, 'is_tester', lambda: False)()
                )
            except Exception:
                # После commit другой endpoint может вернуть detached user в
                # Flask-Login. Не даём общей V2-обвязке превратить страницу
                # в 500: восстанавливаем минимальные данные по session id.
                role = ''
                role_flags = False
                try:
                    from core.db_models import User
                    user_id = current_user.get_id()
                    raw_user_id = str(user_id).partition(':')[0] if user_id else ''
                    fresh_user = User.query.get(int(raw_user_id)) if raw_user_id else None
                    role = (getattr(fresh_user, 'role', '') or '').lower()
                    role_flags = bool(fresh_user and (
                        fresh_user.is_admin() or fresh_user.is_creator() or fresh_user.is_chief_tester() or fresh_user.is_tester()
                    ))
                except Exception:
                    pass
            user_can_use_tools = bool(
                role_flags
                or role in {'creator', 'admin', 'chief_admin', 'chief_tester', 'tester', 'tutor', 'teacher'}
                or flask_session.get('is_impersonating', False)
                or flask_session.get('impersonator_id') is not None
            )

        return {
            'show_dev_tools': bool(
                app.config.get('DEBUG')
                or app.config.get('TESTING')
                or user_can_use_tools
            )
        }

    @app.context_processor
    def inject_oristera_switch():
        from app.utils.oristera_switch import is_oristera_next_switch_enabled
        return {
            'oristera_next_switch_enabled': is_oristera_next_switch_enabled(app)
        }

    def _build_boo_live_config():
        try:
            from flask import session as flask_session
            from flask_login import current_user
            if not getattr(current_user, 'is_authenticated', False):
                return None
            from app.realtime import get_live_env, mint_live_token
            env_name = get_live_env(app=app)
            token = mint_live_token(current_user, session_obj=flask_session, env=env_name)
            return {
                'env': env_name,
                'user_id': int(current_user.id),
                'role': str(getattr(current_user, 'role', '') or '').lower(),
                'is_impersonating': bool(flask_session.get('impersonator_id')),
                'token': token,
                'protocol': 1,
            }
        except Exception:
            return None

    @app.context_processor
    def inject_pocket_os():
        from app.utils.pocket_os import is_pocket_os_enabled
        from app.qa.sandbox_mode import get_app_version, get_env_mode, is_sandbox_mode
        sb_on = is_sandbox_mode()
        sb_pw = ''
        if sb_on:
            from app.qa.sandbox_scenarios import SANDBOX_DEFAULT_PASSWORD
            sb_pw = SANDBOX_DEFAULT_PASSWORD
        return {
            'pocket_os_enabled': is_pocket_os_enabled(app),
            'app_version': get_app_version(),
            'app_env_mode': get_env_mode(),
            'is_sandbox_mode': sb_on,
            'sandbox_default_password': sb_pw,
            'boo_live_config': _build_boo_live_config(),
        }
    
    @app.context_processor
    def inject_user_data():
        from flask_login import current_user
        from app.models import Student, User
        from app.auth.rbac_utils import has_permission
        template_user = current_user
        state = getattr(current_user, '_sa_instance_state', None)
        if state is not None and state.detached and state.identity:
            template_user = db.session.get(User, state.identity[0])

        student_data = None
        if template_user and template_user.is_authenticated and template_user.is_student():
            try:
                student = Student.query.filter_by(user_id=template_user.id).first()
                if student:
                    student_data = {'student_id': student.student_id}
            except Exception:
                try:
                    db.session.rollback()
                except Exception:
                    pass
                student_data = None
        cinema_demo_ids = None
        if template_user and template_user.is_authenticated and getattr(template_user, 'is_demo_user', False):
            from flask import session as flask_session
            cinema_demo_ids = flask_session.get('cinema_demo_ids')
        tz_eff = 'Europe/Moscow'
        if template_user and template_user.is_authenticated:
            try:
                from app.utils.datetime_utc import effective_timezone_name
                tz_eff = effective_timezone_name(template_user)
            except Exception:
                tz_eff = 'Europe/Moscow'
        from app.utils.release_notes import build_release_notes_text, RELEASE_VERSION
        
        # Передаем список зон для QA-виджета
        qa_widget_areas = [
            'Авторизация и доступ', 'Биллинг и подписки', 'Админка', 
            'Курсы и уроки', 'Генератор задач', 'Песочница (Sandbox)', 
            'Telegram', 'Библиотека', 'Workspace', 'Мобильная версия', 'Общая'
        ]

        try:
            from app.utils.timezone import get_grouped_timezones_for_ui
            available_tz_grouped = get_grouped_timezones_for_ui()
        except Exception:
            available_tz_grouped = []

        is_trainer_sys_enabled = bool(app.config.get('TRAINER_ENABLED', True))
        trainer_available = False
        if is_trainer_sys_enabled and template_user and getattr(template_user, 'is_authenticated', False):
            if (
                getattr(template_user, 'is_admin', lambda: False)()
                or getattr(template_user, 'is_creator', lambda: False)()
                or getattr(template_user, 'is_tutor', lambda: False)()
                or getattr(template_user, 'role', '') in ('admin', 'creator', 'tutor')
            ):
                trainer_available = True
            else:
                try:
                    from app.utils.subscription_access import get_effective_access_for_user
                    eff = get_effective_access_for_user(template_user.id)
                    trainer_available = bool(eff.status == 'active' and eff.allow_trainer)
                except Exception:
                    trainer_available = False

        from app.utils.qa_visibility import can_toggle_qa_visibility, get_qa_visibility_mode, QA_MODE_LABELS

        return dict(
            current_user=template_user,
            current_student=student_data,
            has_permission=has_permission,
            custom_theme_user_id=int(app.config.get('CUSTOM_THEME_USER_ID', 999)),
            cinema_demo_ids=cinema_demo_ids,
            user_timezone_effective=tz_eff,
            user_timezone_mode=(getattr(template_user, 'timezone_mode', 'auto') if template_user and template_user.is_authenticated else 'auto'),
            user_timezone_iana=(getattr(template_user, 'timezone_iana', None) if template_user and template_user.is_authenticated else None),
            available_timezones_grouped=available_tz_grouped,
            release_notes=build_release_notes_text(),
            release_version=RELEASE_VERSION,
            qa_widget_areas=qa_widget_areas,
            trainer_available=trainer_available,
            is_demo_user=bool(template_user and getattr(template_user, 'is_demo_user', False)),
            can_toggle_qa_visibility=can_toggle_qa_visibility(template_user),
            qa_visibility_mode=get_qa_visibility_mode(template_user),
            qa_visibility_labels=QA_MODE_LABELS,
        )
    
    from app.admin.routes import (
        sandbox_internal_summary,
        sandbox_internal_user_tester_create,
        sandbox_internal_user_set_password,
        sandbox_internal_user_toggle_active,
        sandbox_internal_user_delete,
        sandbox_internal_tester_entity_create,
        sandbox_internal_tester_entity_toggle_active,
        sandbox_internal_tester_entity_delete,
    )
    from app.main.routes import (
        api_parent_link_child,
        api_parent_unlink_child,
    )
    csrf.exempt(sandbox_internal_summary)
    csrf.exempt(sandbox_internal_user_tester_create)
    csrf.exempt(sandbox_internal_user_set_password)
    csrf.exempt(sandbox_internal_user_toggle_active)
    csrf.exempt(sandbox_internal_user_delete)
    csrf.exempt(sandbox_internal_tester_entity_create)
    csrf.exempt(sandbox_internal_tester_entity_toggle_active)
    csrf.exempt(sandbox_internal_tester_entity_delete)
    csrf.exempt(api_parent_link_child)
    csrf.exempt(api_parent_unlink_child)
    
    
    from app.utils.hooks import register_hooks
    register_hooks(app)
    try:
        from app.telemetry.flask_hooks import register_flask_telemetry
        register_flask_telemetry(app)
    except Exception:
        pass
    
    @app.template_filter('from_json')
    def from_json_filter(value):
        """Фильтр для преобразования JSON строки в объект Python"""
        if not value:
            return []
        try:
            import json
            import ast
            if isinstance(value, (list, dict)):
                return value
            parsed = json.loads(value)
            if isinstance(parsed, str):
                try:
                    parsed = json.loads(parsed)
                except Exception:
                    pass
            if isinstance(parsed, (list, dict)):
                return parsed
            return []
        except (json.JSONDecodeError, TypeError, ValueError):
            try:
                import ast
                parsed = ast.literal_eval(value)
                return parsed if isinstance(parsed, (list, dict)) else []
            except Exception:
                return []
    

    @app.template_filter('fromjson')
    def fromjson_filter_final(value):
        import json
        if not value: return []
        if isinstance(value, str):
            try: return json.loads(value)
            except: return []
        return value

    from app.utils.jinja_filters import init_jinja_filters
    init_jinja_filters(app)

    def _wants_json_response() -> bool:
        """True для AJAX/JSON: чтобы fetch не получал HTML-страницы ошибок."""
        try:
            from flask import request
            if request.path.startswith('/api'):
                return True
            if getattr(request, 'is_json', False):
                return True
            if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
                if request.path.endswith('/run-code') or request.path.endswith('/save-code'):
                    return True
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return True
            best = request.accept_mimetypes.best_match(['text/html', 'application/json'])
            return (
                best == 'application/json'
                and request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']
            )
        except Exception:
            return False

    def _render_error(code: int, headline: str, subtitle: str | None = None):
        from flask import render_template, jsonify

        if _wants_json_response():
            payload = {
                'success': False,
                'error': headline,
                'code': code,
                'message': subtitle or '',
            }
            return jsonify(payload), code

        return render_template(
            'errors/error.html',
            code=code,
            headline=headline,
            subtitle=subtitle,
        ), code

    @login_manager.unauthorized_handler
    def handle_login_required():
        """Сессия истекла: fetch с JSON не должен следовать за редиректом на HTML-страницу входа."""
        from flask import request, redirect, url_for

        if _wants_json_response():
            return _render_error(
                401,
                'НУЖНО ВОЙТИ',
                'Эта страница доступна только после входа в аккаунт.',
            )
        return redirect(url_for(login_manager.login_view, next=request.url))

    @app.errorhandler(400)
    def bad_request(error):
        return _render_error(
            400,
            'ПЛОХОЙ ЗАПРОС',
            'Кажется, данные отправлены в неправильном формате. Попробуй обновить страницу и повторить.',
        )

    @app.errorhandler(401)
    def unauthorized(error):
        return _render_error(
            401,
            'НУЖНО ВОЙТИ',
            'Эта страница доступна только после входа в аккаунт.',
        )

    @app.errorhandler(403)
    def forbidden(error):
        if request.path.startswith('/api/') or request.path.startswith('/sandbox/api/') or request.is_json:
            return jsonify({'error': 'Доступ запрещен'}), 403
        return _render_error(
            403,
            'ТЕБЕ СЮДА НЕЛЬЗЯ',
            'У тебя нет прав на доступ к этой странице.',
        )

    def _is_ignorable_static_404_path(path: str | None) -> bool:
        p = (path or '').lower()
        return p.endswith('.js.map') or p.endswith('.css.map') or p == '/favicon.ico'

    def _should_skip_admin_error_notify(error) -> bool:
        try:
            if _is_ignorable_static_404_path(getattr(request, 'path', '')):
                return True
        except Exception:
            pass
        if error is not None and type(error).__name__ == 'TimeoutError' and 'QueuePool' in str(error):
            return True
        return False

    @app.errorhandler(404)
    def not_found(error):
        if _is_ignorable_static_404_path(getattr(request, 'path', '')):
            from flask import Response
            return Response('', status=404, mimetype='text/plain')
        return _render_error(
            404,
            'ТУТ НИЧЕГО НЕТ',
            'Страница не найдена. Возможно, ссылка устарела или была удалена.',
        )

    @app.errorhandler(429)
    def too_many_requests(error):
        _agent_debug_log(
            'H7',
            'rate_limit_triggered',
            {'error_type': type(error).__name__}
        )
        return _render_error(
            429,
            'СЛИШКОМ ЧАСТО',
            'Ты делаешь слишком много запросов подряд. Подожди немного и попробуй ещё раз.',
        )

    @app.errorhandler(500)
    def internal_error(error):
        import traceback
        try:
            tb = ''.join(traceback.format_exception(type(error), error, getattr(error, '__traceback__', None))) if error else ''
            app.logger.error("500 Internal Server Error: %s\n%s", error, tb or traceback.format_stack())
        except Exception:
            pass
        try:
            db.session.rollback()
        except Exception:
            pass
        if not _should_skip_admin_error_notify(error):
            try:
                from app.notifications.service import notify_admins_critical_error
                notify_admins_critical_error(
                    'Критическая ошибка сервера (500)',
                    (str(error) or 'Unknown')[:500],
                    meta={'type': type(error).__name__}
                )
                db.session.commit()
            except Exception:
                try:
                    db.session.rollback()
                except Exception:
                    pass
        return _render_error(
            500,
            'СТРАНИЦА НЕ ЗАГРУЗИЛАСЬ, ОШИБКА!!',
            'Что-то пошло не так на сервере. Попробуй обновить страницу. Если повторяется — напиши в поддержку.',
        )

    try:
        from flask_wtf.csrf import CSRFError

        @app.errorhandler(CSRFError)
        def handle_csrf_error(e: CSRFError):
            _agent_debug_log(
                'H8',
                'csrf_error',
                {'error_type': type(e).__name__, 'description': str(e)[:200]}
            )
            if request.path.startswith('/lesson/') and (request.path.endswith('/kick') or request.path.endswith('/unban')):
                return jsonify({'success': False, 'error': 'CSRF token missing or invalid', 'message': str(e)}), 400
            if request.path.startswith('/api/') or request.path.startswith('/sandbox/api/') or request.is_json:
                return jsonify({'error': 'Сессия устарела или токен безопасности неверный.'}), 403
            return _render_error(
                403,
                'ТЕБЕ СЮДА НЕЛЬЗЯ',
                'Сессия устарела или токен безопасности неверный. Обнови страницу и попробуй снова.',
            )
    except Exception:
        pass

    @app.errorhandler(Exception)
    def handle_unexpected_exception(e: Exception):
        import traceback
        if isinstance(e, HTTPException):
            return e
        try:
            app.logger.exception("Unhandled exception (500): %s", e)
        except Exception:
            try:
                logging.getLogger(__name__).exception("Unhandled exception (500): %s", e)
            except Exception:
                pass
        try:
            db.session.rollback()
        except Exception:
            pass
        if not _should_skip_admin_error_notify(e):
            try:
                from app.notifications.service import notify_admins_critical_error
                notify_admins_critical_error(
                    'Необработанное исключение (500)',
                    (str(e) or 'Unknown')[:500],
                    meta={'type': type(e).__name__}
                )
                db.session.commit()
            except Exception:
                try:
                    db.session.rollback()
                except Exception:
                    pass
        return _render_error(
            500,
            'СТРАНИЦА НЕ ЗАГРУЗИЛАСЬ, ОШИБКА!!',
            'Произошла непредвиденная ошибка. Попробуй обновить страницу.',
        )
    
    @app.template_filter('markdown')
    def markdown_filter(text):
        """Фильтр для преобразования Markdown в HTML (зачёркивание ~~...~~, код с языком)."""
        if not text:
            return ''
        import re
        try:
            import markdown
            try:
                from markdown.extensions.codehilite import CodeHiliteExtension
                md = markdown.Markdown(extensions=['extra', 'nl2br', CodeHiliteExtension(use_pygments=False)])
            except (ImportError, TypeError):
                md = markdown.Markdown(extensions=['extra', 'codehilite', 'nl2br'])
            html = md.convert(text)
            html = re.sub(r'~~(.+?)~~', r'<del>\1</del>', html, flags=re.DOTALL)
            return html
        except ImportError:
            import re
            html = text
            
            html = re.sub(r'^# (.+)$', r'<h1>\1</h1>', html, flags=re.MULTILINE)
            html = re.sub(r'^## (.+)$', r'<h2>\1</h2>', html, flags=re.MULTILINE)
            html = re.sub(r'^### (.+)$', r'<h3>\1</h3>', html, flags=re.MULTILINE)
            html = re.sub(r'^#### (.+)$', r'<h4>\1</h4>', html, flags=re.MULTILINE)
            
            html = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', html)
            html = re.sub(r'\*(.+?)\*', r'<em>\1</em>', html)
            html = re.sub(r'~~(.+?)~~', r'<del>\1</del>', html, flags=re.DOTALL)
            html = re.sub(r'`(.+?)`', r'<code>\1</code>', html)
            
            html = re.sub(r'^- (.+)$', r'<li>\1</li>', html, flags=re.MULTILINE)
            html = re.sub(r'(<li>.*?</li>)', r'<ul>\1</ul>', html, flags=re.DOTALL)
            html = re.sub(r'^\d+\. (.+)$', r'<li>\1</li>', html, flags=re.MULTILINE)
            
            html = re.sub(r'\n\n', r'</p><p>', html)
            html = '<p>' + html + '</p>'
            return html
    
    @app.route('/auth/miro/callback', methods=['GET', 'POST'])
    def miro_oauth_callback():
        """Callback endpoint для Miro OAuth 2.0."""
        from flask import request, jsonify, redirect, url_for, flash, session
        from flask_login import current_user
        import requests
        from datetime import datetime, timedelta
        
        code = request.args.get('code')
        error = request.args.get('error')
        
        if not code and not error:
            return jsonify({'status': 'ok', 'message': 'Miro OAuth callback endpoint'}), 200
        
        if error:
            logger.warning(f"Miro OAuth error: {error}")
            flash(f'Ошибка авторизации Miro: {error}', 'danger')
            return redirect(url_for('main.dashboard'))
        
        if not current_user.is_authenticated:
            flash('Войдите в систему для подключения Miro', 'warning')
            return redirect(url_for('auth.login'))
        
        client_id = app.config.get('MIRO_CLIENT_ID')
        client_secret = app.config.get('MIRO_CLIENT_SECRET')
        redirect_uri = app.config.get('MIRO_REDIRECT_URI')
        if not redirect_uri:
            base_url = request.url_root.rstrip('/').replace('http://', 'https://')
            redirect_uri = base_url + '/auth/miro/callback'
        
        try:
            token_response = requests.post(
                'https://api.miro.com/v1/oauth/token',
                data={
                    'grant_type': 'authorization_code',
                    'client_id': client_id,
                    'client_secret': client_secret,
                    'code': code,
                    'redirect_uri': redirect_uri
                },
                headers={'Content-Type': 'application/x-www-form-urlencoded'}
            )
            
            if token_response.status_code != 200:
                logger.error(f"Miro token exchange failed: {token_response.text}")
                flash('Ошибка получения токена Miro', 'danger')
                return redirect(url_for('main.dashboard'))
            
            token_data = token_response.json()
            access_token = token_data.get('access_token')
            refresh_token = token_data.get('refresh_token')
            raw_expires = token_data.get('expires_in')
            try:
                expires_in = int(raw_expires) if raw_expires is not None else None
            except (TypeError, ValueError):
                expires_in = None
            if expires_in is not None and expires_in <= 0:
                expires_in = None
            
            from app.models import MiroUserToken
            
            miro_token = MiroUserToken.query.filter_by(user_id=current_user.id).first()
            if not miro_token:
                miro_token = MiroUserToken(user_id=current_user.id)
                db.session.add(miro_token)
            
            miro_token.access_token = access_token
            miro_token.refresh_token = refresh_token
            if expires_in is not None:
                miro_token.expires_at = datetime.utcnow() + timedelta(seconds=expires_in)
            else:
                miro_token.expires_at = None  # токен без срока — не требуем повторную авторизацию
            miro_token.miro_user_id = token_data.get('user_id')
            miro_token.miro_team_id = token_data.get('team_id')
            
            db.session.commit()
            
            logger.info(f"Miro OAuth successful for user {current_user.id}")
            flash('Miro успешно подключен! Теперь вы можете редактировать доски.', 'success')
            
            lesson_id = session.pop('miro_auth_lesson_id', None)
            if lesson_id:
                return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id) + '#tab=whiteboard')
            
            return redirect(url_for('main.dashboard'))
            
        except Exception as e:
            logger.error(f"Miro OAuth error: {e}", exc_info=True)
            flash(f'Ошибка подключения Miro: {str(e)}', 'danger')
            return redirect(url_for('main.dashboard'))
    
    @app.route('/auth/miro/authorize')
    def miro_oauth_authorize():
        """Начало OAuth авторизации Miro."""
        from flask import redirect, session, request
        from flask_login import current_user, login_required
        
        if not current_user.is_authenticated:
            return redirect(url_for('auth.login'))
        
        client_id = app.config.get('MIRO_CLIENT_ID')
        redirect_uri = app.config.get('MIRO_REDIRECT_URI')
        if not redirect_uri:
            base_url = request.url_root.rstrip('/').replace('http://', 'https://')
            redirect_uri = base_url + '/auth/miro/callback'
        
        lesson_id = request.args.get('lesson_id')
        if lesson_id:
            session['miro_auth_lesson_id'] = lesson_id
        
        auth_url = (
            f"https://miro.com/oauth/authorize"
            f"?response_type=code"
            f"&client_id={client_id}"
            f"&redirect_uri={redirect_uri}"
        )
        
        return redirect(auth_url)
    

    # Register QA comment parser
    from app.utils.markdown_helper import render_qa_comment
    app.jinja_env.filters['render_qa_comment'] = render_qa_comment

    
    # Safe JSON filter
    
    
    return app
